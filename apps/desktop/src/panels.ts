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
import { pickFunction } from "./fnpicker";
import { WINDOW_ID, channel, closeThisWindow, openPanelWindow, post, type WinMsg } from "./windows";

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
  /** Token of the separate window this panel was popped out to (its slot here shows a placeholder). */
  detached?: string;
}

/** 2×2 border positions as fractions: cT = 1|2, cB = 3|4, rL = 1/3, rR = 2/4. */
interface Quad { cT: number; cB: number; rL: number; rR: number }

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
      el("span", { class: "pn" }, String(s.id)),
      el("span", { class: "fn pick", title: t("Escolher a função deste painel", "Choose this panel's function"),
                   onclick: (e: Event) => { e.stopPropagation(); this.pickFn(e.currentTarget as HTMLElement); } }),
      el("span", { class: "sub" }),
      this.secSel, this.gchip, opts,
      el("span", { class: "tools" },
        el("button", { title: t("Voltar (Alt+←)", "Back (Alt+←)"), onclick: () => this.goBack() }, "‹"),
        this.pinBtn,
        mgr.solo ? null : el("button", { title: t("Destacar em uma nova janela", "Pop out into a new window"), onclick: () => this.mgr.detach(this) }, "⧉"),
        mgr.solo ? null : el("button", { title: t("Maximizar / restaurar", "Maximise / restore"), onclick: () => this.mgr.toggleMax(this) }, "□")));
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
    (this.titleEl.querySelector(".fn") as HTMLElement).textContent = this.s.ctx ? `${this.s.ctx.fn}:` : t("Função:", "Function:");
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
      { label: t("Escolher função…", "Choose function…"), run: () => this.pickFn(this.titleEl.querySelector(".fn") as HTMLElement) },
      ...(this.mgr.solo ? [] : [{ label: t("Destacar em nova janela", "Pop out into a new window"), run: () => this.mgr.detach(this) }]),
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

  /** Pick the function by hand; security functions keep this panel's current security. */
  pickFn(anchor: HTMLElement) {
    pickFunction(anchor, this.s.ctx?.fn, (d) => {
      const sec = this.s.ctx?.security;
      this.mgr.run(d.needsSecurity && sec ? `${sec} ${d.name}` : d.name, this);
    });
  }

  /** Placeholder while the panel lives in another window. */
  showDetached() {
    this.dispose();
    this.paintChrome();
    this.paintQuote(undefined);
    this.toolEl.replaceChildren();
    this.statusEl.replaceChildren();
    const what = this.s.ctx ? ctxToCommand(this.s.ctx) : "";
    this.bodyEl.replaceChildren(el("div", { class: "empty" },
      el("div", {}, t("Painel destacado em outra janela", "Panel popped out into another window"), what ? ` (${what})` : ""),
      el("div", { class: "ex" },
        el("button", { class: "chip", onclick: () => this.mgr.reattach(this) }, t("Trazer de volta", "Bring back")))));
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
  private storeKey: string;

  /** solo: token of a popped-out window, which holds just that one panel under its own storage key. */
  constructor(private gridEl: HTMLElement, private onChange: () => void, readonly solo: string | null = null) {
    this.storeKey = solo ? `pbb.solo.${solo}` : "pbb.panels";
    const saved = load<PanelState[] | null>(this.storeKey, null);
    const states = solo ? (saved?.length ? saved.slice(0, 1) : [P(1, null, "HELP")]) : saved && saved.length === 4 ? saved : VIEWS.Main.panels;
    for (const s of states) {
      const p = new Panel({ ...s, back: s.back ?? [], ...(solo ? { detached: undefined } : {}) }, this);
      this.panels.push(p);
      gridEl.append(p.root);
    }
    this.applyLayout();
    this.activate(this.panels[0]);
    for (const p of this.panels) (p.s.detached ? p.showDetached() : p.s.ctx ? p.show(p.s.ctx, false) : p.showEmpty());
    channel?.addEventListener("message", (e: MessageEvent<WinMsg>) => this.onMessage(e.data));
    if (solo) window.addEventListener("pagehide", () => post({ type: "closed", token: solo }));
    else {
      window.addEventListener("resize", () => setTimeout(() => this.paintSplitters(), 0));
    }
  }

  // ---------------------------------------------------------------- separate windows
  async detach(p: Panel) {
    if (this.solo || p.s.detached) return;
    const token = `${Date.now().toString(36)}${p.s.id}`;
    save(`pbb.solo.${token}`, [{ ...p.s, back: [], detached: undefined }]);
    const title = p.s.ctx ? `${ctxToCommand(p.s.ctx)} — PersonalBB` : "PersonalBB";
    if (!(await openPanelWindow(token, title))) {
      return toast(t("Não foi possível abrir a janela (pop-ups bloqueados?)", "Could not open the window (pop-ups blocked?)"));
    }
    p.s.detached = token;
    if (this.maxed === p) this.toggleMax(p);
    p.showDetached();
    this.persist();
  }

  /** Bring a popped-out panel back with whatever it was showing in its window, and close that window. */
  reattach(p: Panel, closeWindow = true) {
    const token = p.s.detached;
    if (!token) return;
    const latest = load<PanelState[] | null>(`pbb.solo.${token}`, null)?.[0];
    if (closeWindow) post({ type: "close", token });
    try { localStorage.removeItem(`pbb.solo.${token}`); } catch { /* storage unavailable */ }
    p.s.detached = undefined;
    if (latest) {
      p.s.group = latest.group;
      p.s.pinned = latest.pinned;
    }
    const ctx = latest?.ctx ?? p.s.ctx;
    ctx ? p.show(ctx, false) : p.showEmpty();
    this.persist();
  }

  private onMessage(m: WinMsg) {
    if (m.type === "link") {
      if (m.from === WINDOW_ID) return;
      this.followLink(m.group, m.security, null);
    } else if (m.type === "close" && this.solo === m.token) {
      closeThisWindow();
    } else if (m.type === "closed" && !this.solo) {
      const p = this.panels.find((x) => x.s.detached === m.token);
      if (p) this.reattach(p, false);
    }
  }

  // ---------------------------------------------------------------- resizable layout
  // 1+2 and 3 use grid tracks (every border there already touches only its two panels).
  // 2×2 places panels absolutely so each border segment moves on its own: 1|2, 3|4, 1/3, 2/4.
  // Four rectangles can tile the area only if the two vertical segments line up or the two horizontal
  // ones do, so moving a segment of one axis first straightens the other axis if both were offset.
  private static DEFAULT_SPLITS: Record<string, { c: number[]; r?: number[] }> = {
    "1p2": { c: [1.3, 1], r: [1, 1] }, "3x1": { c: [1, 1, 1] },
  };

  private splits(): Record<string, { c: number[]; r?: number[] }> {
    return { ...PanelManager.DEFAULT_SPLITS, ...load<Record<string, { c: number[]; r?: number[] }>>("pbb.splits", {}) };
  }

  /** 2×2 fractions: cT = 1|2, cB = 3|4, rL = 1/3, rR = 2/4 (older saved {c, r} sizes are converted). */
  private quad(): Quad {
    const sp: any = load<Record<string, any>>("pbb.splits", {})["2x2"];
    if (sp && typeof sp.cT === "number") return sp;
    const c = sp?.c ? sp.c[0] / (sp.c[0] + sp.c[1]) : 0.5, r = sp?.r ? sp.r[0] / (sp.r[0] + sp.r[1]) : 0.5;
    return { cT: c, cB: c, rL: r, rR: r };
  }

  private saveQuad(q: Quad) {
    const all = load<Record<string, any>>("pbb.splits", {});
    all["2x2"] = Object.fromEntries(Object.entries(q).map(([k, x]) => [k, Math.round(x * 1000) / 1000]));
    save("pbb.splits", all);
  }

  private placeQuad(q: Quad | null) {
    this.gridEl.classList.toggle("free", !!q);
    if (!q) return this.panels.forEach((p) => ["position", "left", "top", "width", "height"].forEach((k) => p.root.style.removeProperty(k)));
    // Fractions of the area inside the 3px padding and the 3px gap.
    const at = (f: number) => `calc(3px + (100% - 9px) * ${f}${f > 0 ? " + 3px" : ""})`;
    const len = (a: number, b: number) => `calc((100% - 9px) * ${b - a})`;
    const box = (x0: number, x1: number, y0: number, y1: number) => ({ position: "absolute", left: at(x0), top: at(y0), width: len(x0, x1), height: len(y0, y1) });
    const rects = [box(0, q.cT, 0, q.rL), box(q.cT, 1, 0, q.rR), box(0, q.cB, q.rL, 1), box(q.cB, 1, q.rR, 1)];
    this.panels.forEach((p, i) => Object.assign(p.root.style, rects[i]));
  }

  private applySplits(single: boolean) {
    const quad = !single && !this.solo && settings.layout === "2x2";
    this.placeQuad(quad ? this.quad() : null);
    const sp = this.splits()[settings.layout];
    if (single || !sp || this.solo || quad) {
      this.gridEl.style.gridTemplateColumns = this.gridEl.style.gridTemplateRows = "";
      return;
    }
    this.gridEl.style.gridTemplateColumns = sp.c.map((x) => `minmax(0, ${x}fr)`).join(" ");
    this.gridEl.style.gridTemplateRows = sp.r ? sp.r.map((x) => `minmax(0, ${x}fr)`).join(" ") : "";
  }

  /** Drag handles in the gaps between panels; sizes are remembered per layout (double-click resets).
   *  Placed with the same CSS formulas as the panels, so they stay on the gaps at any window size. */
  paintSplitters() {
    this.gridEl.querySelectorAll(".split").forEach((x) => x.remove());
    const single = this.maxed ?? (settings.layout === "1" ? this.active : null);
    if (single || this.solo || !["2x2", "1p2", "3x1"].includes(settings.layout)) return;
    // Fraction f of the area inside the 3px padding and 3px gaps; "gap" = the middle of the gap after f.
    const at = (f: number) => `calc(3px + (100% - 9px) * ${f})`;
    const gap = (f: number) => `calc(3px + (100% - 9px) * ${f} + 1.5px)`;
    const len = (a: number, b: number) => `calc((100% - 9px) * ${b - a} + 3px)`;
    const v = (f: number, y0: number, y1: number) => ({ left: gap(f), top: at(y0), height: len(y0, y1) });
    const h = (f: number, x0: number, x1: number) => ({ top: gap(f), left: at(x0), width: len(x0, x1) });
    if (settings.layout === "2x2") {
      const q = this.quad();
      this.quadHandle("cT", v(q.cT, 0, Math.min(q.rL, q.rR)));
      this.quadHandle("cB", v(q.cB, Math.max(q.rL, q.rR), 1));
      this.quadHandle("rL", h(q.rL, 0, Math.min(q.cT, q.cB)));
      this.quadHandle("rR", h(q.rR, Math.max(q.cT, q.cB), 1));
      return;
    }
    const sp = this.splits()[settings.layout];
    const fr = (a: number[]) => a.map((x) => x / a.reduce((p, c) => p + c, 0));
    const c = fr(sp.c);
    if (settings.layout === "3x1") {
      this.handle("v", 0, v(c[0], 0, 1));
      this.handle("v", 1, v(c[0] + c[1], 0, 1));
    } else {
      this.handle("v", 0, v(c[0], 0, 1));
      this.handle("h", 0, h(fr(sp.r ?? [1, 1])[0], c[0], 1));
    }
  }

  private resetSizes() {
    const all = load<Record<string, any>>("pbb.splits", {});
    delete all[settings.layout];
    save("pbb.splits", all);
    this.applyLayout();
  }

  /** Common drag plumbing: pointer capture, live update, repaint the handles when released. */
  private dragHandle(h: HTMLElement, dir: "v" | "h", onStart: (shift: boolean) => void, onMove: (f: number) => void) {
    h.addEventListener("dblclick", () => this.resetSizes());
    h.addEventListener("pointerdown", (e) => {
      e.preventDefault();
      h.setPointerCapture(e.pointerId);
      document.body.classList.add("resizing");
      onStart(e.shiftKey);
      const g = this.gridEl.getBoundingClientRect();
      const move = (ev: PointerEvent) => {
        const f = dir === "v" ? (ev.clientX - g.left - 3) / (g.width - 9) : (ev.clientY - g.top - 3) / (g.height - 9);
        onMove(Math.min(Math.max(f, 0.12), 0.88));
        // Move only the held handle: rebuilding the handles here would drop the pointer capture and end the drag.
        if (dir === "v") h.style.left = `${ev.clientX - g.left}px`;
        else h.style.top = `${ev.clientY - g.top}px`;
      };
      const up = () => {
        h.removeEventListener("pointermove", move);
        document.body.classList.remove("resizing");
        window.dispatchEvent(new Event("resize"));
        setTimeout(() => this.paintSplitters(), 0);
      };
      h.addEventListener("pointermove", move);
      h.addEventListener("pointerup", up, { once: true });
      h.addEventListener("lostpointercapture", up, { once: true });
    });
    this.gridEl.append(h);
  }

  /** 2×2 border segment: only the two panels on either side resize (Shift moves the whole line). */
  private quadHandle(key: keyof Quad, pos: Record<string, string>) {
    const dir = key[0] === "c" ? "v" : "h";
    const h = el("div", { class: `split ${dir}`, title: t("Arraste para redimensionar só os dois painéis vizinhos · Shift: a linha inteira · duplo clique restaura",
                                                       "Drag to resize just the two neighbouring panels · Shift: the whole line · double-click resets") });
    Object.assign(h.style, pos);
    let q = this.quad();
    let whole = false;
    this.dragHandle(h, dir, (shift) => {
      q = this.quad();
      whole = shift;
      // A vertical segment of its own needs the horizontal line straight (and vice versa).
      if (dir === "v" && q.rL !== q.rR) q.rL = q.rR = (q.rL + q.rR) / 2;
      if (dir === "h" && q.cT !== q.cB) q.cT = q.cB = (q.cT + q.cB) / 2;
    }, (f) => {
      if (whole) {
        if (dir === "v") q.cT = q.cB = f;
        else q.rL = q.rR = f;
      } else q[key] = f;
      this.saveQuad(q);
      this.placeQuad(q);
    });
  }

  private handle(dir: "v" | "h", i: number, pos: Record<string, string>) {
    const h = el("div", { class: `split ${dir}`, title: t("Arraste para redimensionar · duplo clique restaura", "Drag to resize · double-click resets") });
    Object.assign(h.style, pos);
    const key = dir === "v" ? "c" : "r";
    let frac: number[] = [];
    let sp: { c: number[]; r?: number[] };
    this.dragHandle(h, dir, () => {
      sp = this.splits()[settings.layout];
      const arr = [...(sp[key] ?? [1, 1])];
      const sum = arr.reduce((a, b) => a + b, 0);
      frac = arr.map((x) => x / sum);
    }, (f) => {
      const before = frac.slice(0, i).reduce((a, b) => a + b, 0);
      const pair = frac[i] + frac[i + 1];
      const left = Math.min(Math.max(f - before, 0.12), pair - 0.12);
      frac[i] = left;
      frac[i + 1] = pair - left;
      const all = load<Record<string, any>>("pbb.splits", {});
      all[settings.layout] = { ...sp, [key]: frac.map((x) => Math.round(x * 1000) / 10) };
      save("pbb.splits", all);
      this.applySplits(false);
    });
  }

  /** Replace all four panels with a saved view (Launchpad "views"). */
  applyView(view: ViewDef) {
    if (this.solo) return;
    this.maxed = null;
    this.panels.forEach((p, i) => {
      const s = view.panels[i];
      if (p.s.detached) return; // a popped-out panel keeps its window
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
    save(this.storeKey, this.panels.map((p) => p.s));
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
    const single = this.solo ? this.panels[0] : this.maxed ?? (settings.layout === "1" ? this.active ?? this.panels[0] : null);
    const n = this.visibleCount();
    this.gridEl.className = `l-${single ? "1" : settings.layout}`;
    this.applySplits(!!single);
    this.panels.forEach((p, i) => {
      p.root.hidden = single ? p !== single : i >= n;
      // Full-screen function look (red numbered action bar) only when a panel fills the screen.
      p.root.classList.toggle("full", p === single);
    });
    window.dispatchEvent(new Event("resize"));
    setTimeout(() => this.paintSplitters(), 0);
  }

  setLayout(l: typeof settings.layout) {
    if (this.solo) return;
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
        if (target.s.detached) return toast(t("Este painel está em outra janela — use “Trazer de volta”", "This panel is in another window — use “Bring back”"));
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
    this.followLink(from.s.group!, security, from);
    post({ type: "link", from: WINDOW_ID, group: from.s.group!, security }); // panels in other windows follow too
  }

  private followLink(group: string, security: string, from: Panel | null) {
    for (const q of this.panels) {
      if (q === from || q.s.group !== group || q.s.pinned || q.s.detached || !q.s.ctx) continue;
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
