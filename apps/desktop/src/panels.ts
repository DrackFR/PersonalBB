// Panel manager: up to four panels, colour-linked groups (A–F), pin, back-stack,
// per-panel status line, export. The command bar writes into the active panel;
// a security change is broadcast to other unpinned panels in the same group.
import { api } from "./api";
import { ctxToCommand, lookup, parse, registry } from "./command";
import { big, date, dateTime, num, t } from "./format";
import { closeMenu, menuOpen, openMenu, pickMenu, type MenuItem } from "./menus";
import { load, pushHistory, save, settings, saveSettings } from "./state";
import type { Ctx, ExportData, StatusInfo, View } from "./types";
import { downloadCsv, el, emptyState, toast, toTsv } from "./ui";

/** Display label in the terminal convention: "PETR4 BZ Equity", "AAPL US Equity", "BTC-USD Crypto". */
export const secLabel = (sec: string) =>
  sec.endsWith(".US") ? `${sec.slice(0, -3)} US Equity` : sec.endsWith(".CRYPTO") ? `${sec.slice(0, -7)} Crypto` : `${sec} BZ Equity`;
const shortLabel = (sec: string) => secLabel(sec).replace(/ (Equity|Crypto)$/, "");

interface Quote { last: number | null; chg: number | null; pct: number | null; vol: number | null; open: number | null; high: number | null; low: number | null; date: string | null }
const quoteCache = new Map<string, { at: number; q: Promise<Quote> }>();

/** Last bar + previous close from the worker's price endpoint, cached for 60 s per security. */
function quoteFor(sec: string): Promise<Quote> {
  const hit = quoteCache.get(sec);
  if (hit && Date.now() - hit.at < 60_000) return hit.q;
  const q = api(`/api/prices/${sec}`).then((d: any) => {
    const bars = d.bars.filter((b: any) => b.close != null);
    const last = bars[bars.length - 1], prev = bars[bars.length - 2];
    if (!last) throw new Error("no bars");
    const chg = prev ? last.close - prev.close : null;
    return { last: last.close, chg, pct: prev && chg != null ? (chg / prev.close) * 100 : null, vol: last.volume,
             open: last.open, high: last.high, low: last.low, date: last.date };
  });
  q.catch(() => quoteCache.delete(sec));
  quoteCache.set(sec, { at: Date.now(), q });
  return q;
}

export const GROUPS = ["A", "B", "C", "D", "E", "F"] as const;
type Group = (typeof GROUPS)[number] | null;

interface PanelState {
  id: number;
  group: Group;
  pinned: boolean;
  ctx: Ctx | null;
  back: Ctx[];
}

export interface ViewDef {
  layout: typeof settings.layout;
  panels: PanelState[];
}

const P = (id: number, group: Group, fn: string, security?: string, tails: string[] = []): PanelState =>
  ({ id, group, pinned: false, ctx: { fn, security, tails }, back: [] });

/** Built-in views (Launchpad tabs). User views are saved alongside in localStorage. */
export const VIEWS: Record<string, ViewDef> = {
  Main: { layout: "2x2", panels: [P(1, "B", "W"), P(2, "B", "CHART", "PETR4", ["3M", "VS", "VALE3"]), P(3, "B", "GD", "PETR4"), P(4, null, "NEWS")] },
  "Sec Analysis": { layout: "2x2", panels: [P(1, "B", "DESC", "PETR4"), P(2, "B", "FIN", "PETR4"), P(3, "B", "CHART", "PETR4"), P(4, "B", "CN", "PETR4")] },
  Macro: { layout: "2x2", panels: [P(1, "C", "MACRO", undefined, ["BR"]), P(2, "C", "SERIES", undefined, ["SGS:432"]), P(3, "C", "SERIES", undefined, ["SGS:1"]), P(4, null, "BOND", undefined, ["NTN-B", "2035"])] },
};

class Panel {
  root: HTMLElement;
  titleEl: HTMLElement;
  toolEl: HTMLElement;
  bodyEl: HTMLElement;
  statusEl: HTMLElement;
  gchip: HTMLElement;
  pinBtn: HTMLButtonElement;
  abort: AbortController | null = null;
  disposers: (() => void)[] = [];
  exporter: (() => ExportData) | null = null;

  actEl: HTMLElement;
  quoteEl: HTMLElement;
  secSel: HTMLElement;
  quoteSeq = 0;

  constructor(public s: PanelState, private mgr: PanelManager) {
    this.gchip = el("span", { class: "gchip", title: t("Grupo (clique para trocar)", "Group (click to change)"), onclick: (e: Event) => { e.stopPropagation(); this.cycleGroup(); } });
    this.pinBtn = el("button", { title: t("Fixar (não segue o grupo)", "Pin (ignore group)"), onclick: () => this.togglePin() }, "⊡");
    this.secSel = el("span", { class: "secsel", title: t("Funções relacionadas", "Related functions"),
                               onclick: (e: Event) => openMenu(e.currentTarget as HTMLElement, this.relatedItems()) });
    const opts = el("span", { class: "opts", onclick: (e: Event) => openMenu(e.currentTarget as HTMLElement, this.settingsItems()) }, "≡ Options");
    this.titleEl = el("div", { class: "ptitle" },
      el("span", { class: "pn" }, String(s.id)), el("span", { class: "fn" }), el("span", { class: "sub" }),
      this.secSel, this.gchip, opts,
      el("span", { class: "tools" },
        el("button", { title: t("Voltar (Alt+←)", "Back (Alt+←)"), onclick: () => this.goBack() }, "‹"),
        this.pinBtn,
        el("button", { title: t("Maximizar / restaurar", "Maximise / restore"), onclick: () => this.mgr.toggleMax(this) }, "□")));
    const bar = (n: number, label: string, items: () => MenuItem[]) =>
      el("button", { "data-menu": n, onclick: (e: Event) => openMenu(e.currentTarget as HTMLElement, items()) }, `${n}) ${label} ▾`);
    this.actEl = el("div", { class: "pact" },
      bar(90, "Actions", () => this.actionItems()),
      bar(91, "Output", () => this.outputItems()),
      bar(92, "Settings", () => this.settingsItems()),
      el("span", { class: "ptl" }));
    this.quoteEl = el("div", { class: "pquote" });
    this.toolEl = el("div", { class: "ptool" });
    this.bodyEl = el("div", { class: "pbody", tabindex: "0" });
    this.statusEl = el("div", { class: "pstatus" });
    this.root = el("section", { class: "panel", "data-id": s.id, role: "region", "aria-label": `Painel ${s.id}`,
                                onmousedown: () => this.mgr.activate(this) },
      this.titleEl, this.actEl, this.quoteEl, this.toolEl, this.bodyEl, this.statusEl);
    this.root.addEventListener("keydown", (e) => {
      if (e.ctrlKey && e.key.toLowerCase() === "c" && !window.getSelection()?.toString() && this.exporter) {
        navigator.clipboard?.writeText(toTsv(this.exporter())).then(() => toast(t("Tabela copiada (TSV)", "Table copied (TSV)")));
      }
    });
    this.paintChrome();
  }

  paintChrome() {
    const g = this.s.group;
    const color = g ? `var(--g-${g.toLowerCase()})` : "#444";
    this.gchip.textContent = g ?? "";
    this.gchip.style.background = color;
    this.pinBtn.classList.toggle("on", this.s.pinned);
    const def = this.s.ctx && registry.get(this.s.ctx.fn);
    const sec = this.s.ctx?.security;
    (this.titleEl.querySelector(".fn") as HTMLElement).textContent = this.s.ctx ? `${this.s.ctx.fn}:` : "";
    (this.titleEl.querySelector(".sub") as HTMLElement).textContent = def ? t(...def.title) + (this.s.ctx!.tails.length ? " · " + this.s.ctx!.tails.join(" ") : "") : "";
    this.secSel.textContent = sec ? secLabel(sec) : t("sem ativo", "no security");
    // Functions that take no security (BOND, MACRO, NEWS…) show no security selector.
    this.secSel.style.display = def && !def.needsSecurity ? "none" : "";
    (this.actEl.querySelector(".ptl") as HTMLElement).textContent = def ? t(...def.title) : "";
  }

  // ---- numbered menus ----
  actionItems(): MenuItem[] {
    return [
      { label: t("Voltar", "Back"), run: () => this.goBack() },
      { label: this.s.pinned ? t("Desafixar painel", "Unpin panel") : t("Fixar painel", "Pin panel"), run: () => this.togglePin() },
      { label: t("Trocar grupo de vínculo", "Change link group"), run: () => this.cycleGroup() },
      { label: t("Maximizar / restaurar", "Maximise / restore"), run: () => this.mgr.toggleMax(this) },
      { label: t("Recarregar", "Refresh"), run: () => this.s.ctx && this.show(this.s.ctx, false) },
      { label: t("Ajuda desta função", "Help on this function"), run: () => this.mgr.run(`HELP ${this.s.ctx?.fn ?? ""}`, this) },
      { label: t("Limpar painel", "Clear panel"), run: () => this.showEmpty(), sep: true },
    ];
  }

  outputItems(): MenuItem[] {
    return [
      { label: t("Excel / CSV", "Excel / CSV"), run: () => this.exportCsv() },
      { label: t("Copiar tabela (TSV)", "Copy table (TSV)"), run: () => this.copyTsv() },
      { label: t("Imprimir", "Print"), run: () => window.print() },
    ];
  }

  settingsItems(): MenuItem[] {
    return [
      { label: t("Fontes e tema…", "Fonts and theme…"), run: () => this.mgr.run("FONTS", this) },
      { label: t("Tema terminal", "Terminal theme"), run: () => this.mgr.run(":theme terminal") },
      { label: t("Tema slate", "Slate theme"), run: () => this.mgr.run(":theme slate") },
      { label: settings.lang === "en" ? "Português" : "English", run: () => this.mgr.run(`:lang ${settings.lang === "en" ? "pt" : "en"}`) },
      { label: settings.aliases ? t("Desligar aliases", "Aliases off") : t("Ligar aliases (DES, GP, FA…)", "Aliases on (DES, GP, FA…)"), run: () => this.mgr.run(`:alias ${settings.aliases ? "off" : "on"}`) },
      { label: "Layout 2×2", run: () => this.mgr.setLayout("2x2"), sep: true },
      { label: "Layout 1+2", run: () => this.mgr.setLayout("1p2") },
      { label: "Layout 3", run: () => this.mgr.setLayout("3x1") },
      { label: "Layout 1", run: () => this.mgr.setLayout("1") },
    ];
  }

  relatedItems(): MenuItem[] {
    const sec = this.s.ctx?.security;
    if (!sec) return [{ label: t("Digite um ticker na linha de comando", "Type a ticker in the command line"), run: () => document.getElementById("cmd")?.focus() }];
    const fns: [string, string, string][] = [
      ["DESC", "Descrição", "Description"], ["FIN", "Demonstrações (anual)", "Financials (annual)"], ["FIN Q", "Demonstrações (trimestral)", "Financials (quarterly)"],
      ["CHART", "Gráfico", "Chart"], ["CHART ADJ", "Gráfico ajustado", "Adjusted chart"], ["DIV", "Proventos", "Dividends"], ["DOCS", "Documentos CVM", "CVM filings"],
    ];
    return fns.map(([cmd, pt, en]) => ({ label: `${cmd.padEnd(10)} ${t(pt, en)}`, run: () => this.mgr.run(`${sec} ${cmd}`, this) }));
  }

  copyTsv() {
    if (!this.exporter) return toast(t("Nada para copiar", "Nothing to copy"));
    navigator.clipboard?.writeText(toTsv(this.exporter())).then(() => toast(t("Tabela copiada (TSV)", "Table copied (TSV)")));
  }

  /** Quote line: large "Last / Chg / %Chg / Vol / Op / Hi / Lo" strip for security functions. */
  async paintQuote(sec: string | undefined) {
    const seq = ++this.quoteSeq;
    if (!sec) {
      this.quoteEl.classList.remove("on");
      return;
    }
    this.quoteEl.classList.add("on");
    this.quoteEl.replaceChildren(el("span", { class: "tk" }, secLabel(sec)));
    try {
      const q = await quoteFor(sec);
      if (seq !== this.quoteSeq) return;
      const chg = q.chg, pctv = q.pct;
      const cls = chg == null ? "" : chg > 0 ? "up" : chg < 0 ? "down" : "";
      const item = (l: string, v: string, c = "") => el("span", {}, el("span", { class: "l" }, l), el("span", { class: `v ${c}` }, v));
      this.quoteEl.replaceChildren(
        el("span", { class: "tk" }, shortLabel(sec)),
        item("Last", num(q.last)),
        item("Chg", chg == null ? "—" : `${chg > 0 ? "+" : ""}${num(chg)}`, cls),
        item("%Chg", pctv == null ? "—" : `${pctv > 0 ? "+" : ""}${num(pctv)}%`, cls),
        item("Vol", q.vol != null ? big(q.vol) : "—"),
        item("Op", num(q.open)), item("Hi", num(q.high)), item("Lo", num(q.low)),
        item("At", q.date ? date(q.date) : "—"));
    } catch {
      if (seq === this.quoteSeq) this.quoteEl.append(el("span", { class: "l muted" }, t(" sem cotação", " no quote")));
    }
  }

  cycleGroup() {
    const i = this.s.group ? GROUPS.indexOf(this.s.group) : -1;
    this.s.group = i === GROUPS.length - 1 ? null : GROUPS[i + 1];
    this.paintChrome();
    this.mgr.persist();
  }

  togglePin() {
    this.s.pinned = !this.s.pinned;
    this.paintChrome();
    this.mgr.persist();
  }

  goBack() {
    const prev = this.s.back.pop();
    if (prev) this.show(prev, false);
  }

  exportCsv() {
    if (!this.exporter) return toast(t("Nada para exportar neste painel", "Nothing to export in this panel"));
    const c = this.s.ctx!;
    downloadCsv(this.exporter(), [`PersonalBB ${ctxToCommand(c)}`, `exportado ${new Date().toISOString()}`]);
  }

  setStatus(s: StatusInfo) {
    const parts: (string | Node)[] = [];
    if (s.source) parts.push(`${t("fonte", "source")} ${s.source}`);
    if (s.event) parts.push(`${t("evento", "event")} ${date(s.event)}`);
    if (s.published) parts.push(`${t("publicado", "published")} ${date(s.published)}`);
    if (s.ingested) parts.push(`${t("ingerido", "ingested")} ${dateTime(s.ingested)}`);
    if (s.base) parts.push(s.base);
    const nodes: Node[] = [];
    parts.forEach((p, i) => {
      if (i) nodes.push(document.createTextNode(" · "));
      nodes.push(typeof p === "string" ? document.createTextNode(p) : p);
    });
    if (s.badge) nodes.push(el("span", { class: `badge ${s.badge}` }, s.badgeText ?? s.badge));
    this.statusEl.replaceChildren(...nodes);
  }

  dispose() {
    this.abort?.abort();
    this.disposers.forEach((d) => { try { d(); } catch { /* ignore */ } });
    this.disposers = [];
    this.exporter = null;
  }

  show(ctx: Ctx, pushBack = true) {
    if (pushBack && this.s.ctx) {
      this.s.back.push(this.s.ctx);
      if (this.s.back.length > 20) this.s.back.shift();
    }
    this.dispose();
    this.s.ctx = ctx;
    this.paintChrome();
    this.mgr.persist();
    const def = registry.get(ctx.fn);
    // Tab row: orange security field first, then the function's own tabs/inputs.
    const inner = el("span", { style: { display: "contents" } });
    this.toolEl.replaceChildren(...(def?.needsSecurity && ctx.security ? [el("span", { class: "secfield" }, secLabel(ctx.security))] : []), inner);
    this.statusEl.replaceChildren();
    this.paintQuote(def?.needsSecurity ? ctx.security : undefined);
    this.abort = new AbortController();
    const view: View = {
      panelId: this.s.id,
      ctx,
      body: this.bodyEl,
      tool: inner,
      signal: this.abort.signal,
      status: (s) => this.setStatus(s),
      subtitle: (s) => { (this.titleEl.querySelector(".sub") as HTMLElement).textContent = s; },
      run: (cmd) => this.mgr.run(cmd, this),
      retail: (tails) => this.show({ ...ctx, tails }, false),
      link: (security) => {
        if (this.s.group) this.mgr.broadcast(this, security);
        else toast(t("Painel sem grupo — defina um grupo (A–F) para vincular", "Panel has no group — set one (A–F) to link"));
      },
      setExport: (fn) => { this.exporter = fn; },
      onDispose: (fn) => { this.disposers.push(fn); },
    };
    if (!def) return emptyState(view, `Função desconhecida: ${ctx.fn}`, `Unknown function: ${ctx.fn}`, ["HELP"]);
    if (def.needsSecurity && !ctx.security) {
      return emptyState(view, "Nenhum ativo carregado — digite um ticker e Enter", "No security loaded — type a ticker and press Enter",
        def.examples ?? [`PETR4 ${def.name}`, `DEMO3 ${def.name}`]);
    }
    Promise.resolve(def.render(view)).catch((e) => {
      if (e?.name !== "AbortError") {
        console.error(e);
        this.bodyEl.replaceChildren(el("div", { class: "err" }, String(e?.message ?? e)));
      }
    });
  }

  showEmpty() {
    this.dispose();
    this.s.ctx = null;
    this.paintChrome();
    this.paintQuote(undefined);
    this.toolEl.replaceChildren();
    this.statusEl.replaceChildren();
    this.bodyEl.replaceChildren(el("div", { class: "empty" },
      t("Painel vazio — digite um comando (ex.: ", "Empty panel — type a command (e.g. "),
      el("code", {}, "PETR4 DESC"), ")"));
  }
}

export class PanelManager {
  panels: Panel[] = [];
  active!: Panel;
  maxed: Panel | null = null;

  constructor(private gridEl: HTMLElement, private onChange: () => void) {
    const saved = load<PanelState[] | null>("pbb.panels", null);
    const states = saved && saved.length === 4 ? saved : VIEWS.Main.panels;
    for (const s of states) {
      const p = new Panel({ ...s, back: s.back ?? [] }, this);
      this.panels.push(p);
      gridEl.append(p.root);
    }
    this.applyLayout();
    this.activate(this.panels[0]);
    for (const p of this.panels) (p.s.ctx ? p.show(p.s.ctx, false) : p.showEmpty());
  }

  /** Replace all four panels with a saved view (Launchpad "views"). */
  applyView(view: ViewDef) {
    this.maxed = null;
    this.panels.forEach((p, i) => {
      const s = view.panels[i];
      p.s.group = s.group;
      p.s.pinned = s.pinned;
      p.s.back = [];
      p.paintChrome();
      s.ctx ? p.show(s.ctx, false) : p.showEmpty();
    });
    this.setLayout(view.layout);
  }

  snapshot(): ViewDef {
    return { layout: settings.layout, panels: this.panels.map((p) => ({ ...p.s, back: [] })) };
  }

  persist() {
    save("pbb.panels", this.panels.map((p) => p.s));
    this.onChange();
  }

  activate(p: Panel) {
    if (this.active === p) return;
    this.active?.root.classList.remove("active");
    this.active = p;
    p.root.classList.add("active");
    this.onChange();
  }

  activateIndex(i: number) {
    const p = this.panels[i];
    if (!p) return;
    if (settings.layout === "1" || this.maxed) {
      this.maxed = this.maxed ? p : null;
      this.activate(p);
      this.applyLayout();
    } else if (p.root.hidden) return;
    this.activate(p);
    p.bodyEl.focus();
  }

  visibleCount() {
    return { "2x2": 4, "1p2": 3, "3x1": 3, "1": 1 }[settings.layout];
  }

  applyLayout() {
    const single = this.maxed ?? (settings.layout === "1" ? this.active ?? this.panels[0] : null);
    const n = this.visibleCount();
    this.gridEl.className = `l-${single ? "1" : settings.layout}`;
    this.panels.forEach((p, i) => {
      p.root.hidden = single ? p !== single : i >= n;
      // Full-screen function look (red numbered action bar) only when a panel fills the screen.
      p.root.classList.toggle("full", p === single);
    });
    window.dispatchEvent(new Event("resize"));
  }

  setLayout(l: typeof settings.layout) {
    settings.layout = l;
    this.maxed = null;
    saveSettings();
    this.applyLayout();
    if (this.active.root.hidden) this.activate(this.panels[0]);
    this.onChange();
  }

  toggleMax(p: Panel) {
    this.maxed = this.maxed === p ? null : p;
    this.activate(p);
    this.applyLayout();
  }

  /** Execute a command line in a panel (default: active). */
  run(input: string, target: Panel = this.active) {
    const n = /^\s*(\d{1,3})\s*$/.exec(input)?.[1];
    if (n) return this.pickNumber(Number(n), target);
    closeMenu();
    const p = parse(input, target.s.ctx ?? undefined);
    switch (p.kind) {
      case "error":
        if (p.message) toast(p.message);
        return;
      case "setting":
        return this.setting(p.key, p.value);
      case "shell":
        return this.shell(p.name, p.args, target);
      case "fn": {
        pushHistory(ctxToCommand(p.ctx));
        target.show(p.ctx);
        this.activate(target);
        if (p.explicitSecurity && p.ctx.security && target.s.group) this.broadcast(target, p.ctx.security);
        this.onChange();
      }
    }
  }

  /** "<number> <GO>": 90/91/92 open the panel menus; otherwise pick an item of the open
   *  menu, a numbered row in the active panel, or a numbered news line (400+). */
  pickNumber(n: number, target: Panel) {
    if (menuOpen() && pickMenu(n)) return;
    closeMenu();
    if (n >= 90 && n <= 92) {
      const btn = target.actEl.querySelector<HTMLElement>(`[data-menu="${n}"]`)!;
      const anchor = btn.offsetParent ? btn : (target.titleEl.querySelector(".opts") as HTMLElement);
      const items = n === 90 ? target.actionItems() : n === 91 ? target.outputItems() : target.settingsItems();
      return openMenu(anchor, items);
    }
    for (const tbl of target.bodyEl.querySelectorAll<HTMLTableElement>("table[data-numbered]")) {
      if ((tbl as any).pick?.(n)) return;
    }
    if (window.dispatchEvent(new CustomEvent("pbb:number", { detail: n, cancelable: true }))) toast(`${n}) —`);
  }

  /** Linked groups: other unpinned panels in the same group follow the new security. */
  broadcast(from: Panel, security: string) {
    for (const q of this.panels) {
      if (q === from || q.s.group !== from.s.group || q.s.pinned || !q.s.ctx) continue;
      const def = lookup(q.s.ctx.fn);
      if (def?.needsSecurity && q.s.ctx.security !== security) q.show({ ...q.s.ctx, security });
    }
  }

  shell(name: string, args: string[], target: Panel) {
    if (name === "LAYOUT") {
      const map: Record<string, typeof settings.layout> = { "2X2": "2x2", "1+2": "1p2", "1P2": "1p2", "3": "3x1", "3X1": "3x1", "1": "1" };
      const l = map[args[0] ?? ""];
      return l ? this.setLayout(l) : toast("LAYOUT 2x2 | 1+2 | 3x1 | 1");
    }
    if (name === "GROUP") {
      const g = (args[0] ?? "").toUpperCase();
      target.s.group = (GROUPS as readonly string[]).includes(g) ? (g as Group) : null;
      target.paintChrome();
      return this.persist();
    }
    if (name === "PIN") return target.togglePin();
    if (name === "BACK") return target.goBack();
    if (name === "CLEAR") return target.showEmpty();
  }

  setting(key: string, value: string) {
    const v = value.toLowerCase();
    if (key === "lang" && (v === "pt" || v === "en")) settings.lang = v;
    else if (key === "tz") settings.tz = value === "market" || !value ? "America/Sao_Paulo" : value;
    else if (key === "alias") settings.aliases = v === "on";
    else if (key === "theme" && (v === "terminal" || v === "slate")) {
      settings.theme = v;
      document.documentElement.dataset.theme = v;
    } else return toast(":lang pt|en · :tz <IANA> · :alias on|off · :theme terminal|slate");
    saveSettings();
    toast(`:${key} ${value}`);
    for (const p of this.panels) (p.s.ctx ? p.show(p.s.ctx, false) : p.showEmpty());
    this.onChange();
  }
}
