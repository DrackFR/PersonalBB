// Panel manager: tiled panels (any number, zero = empty workspace), optional floating panels above the grid,
// colour-linked groups (A–F), pin, back-stack, per-panel status line, export. The search/command line writes into the
// active panel (or opens a panel when there is none); a security change is broadcast to other unpinned panels in the
// same group.
// Panel header (modern shell, one 28 px row): [link icon in the group colour ▾ group menu] [security ▾ related
// functions] [function ▾ picker] [title] [state pill] … [number] [gear = Options (90 Actions · 91 Output · 92 Settings)]
// [? help] [↗ pop out] [□ maximise] [× close]. The red numbered action bar (.pact) stays in the DOM but is hidden;
// "90 GO" etc. open those menus anchored to the gear.
import { api } from "./api";
import { ctxToCommand, lookup, macroId, parse, registry } from "./command";
import { big, date, dateTime, num, t } from "./format";
import { closeMenu, menuOpen, openMenu, pickMenu, type MenuItem } from "./menus";
import { svgIcon } from "./shell/topbar";
import { secPill, subscribeMarkets } from "./shell/markets";
import { load, pushHistory, save, settings, saveSettings } from "./state";
import type { Ctx, ExportData, StatusInfo, View } from "./types";
import { downloadCsv, el, emptyState, toast, toTsv } from "./ui";
import { pickFunction } from "./fnpicker";
import { saveSnapshot } from "./functions/tools";
import { WINDOW_ID, channel, closeThisWindow, openPanelWindow, post, type WinMsg } from "./windows";
import { at, ids, insert, isQuad, mapIds, moveTo, preset, reconcile, rects, remove, replace, splits, swap, transpose, type Rect, type Side, type Tile } from "./tiling";

/** Display label in the terminal convention: "PETR4 BZ Equity", "AAPL US Equity", "BTC-USD Crypto". */
const MACRO_KEY: Record<string, string> = { IDX: "Index", CMD: "Comdty", FX: "Curncy" };
export const secLabel = (sec: string) => {
  const m = /^(.+)\.(IDX|CMD|FX)$/.exec(macroId(sec) ?? "");  // CDI -> "CDI Index", BRENT.CMD -> "BRENT Comdty"
  if (m) return `${m[1]} ${MACRO_KEY[m[2]]}`;
  return sec.endsWith(".US") ? `${sec.slice(0, -3)} US Equity` : sec.endsWith(".CRYPTO") ? `${sec.slice(0, -7)} Crypto` : `${sec} BZ Equity`;
};
const shortLabel = (sec: string) => secLabel(sec).replace(/ (Equity|Crypto|Index|Comdty|Curncy)$/, "");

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
  /** Floating above the grid (left/top/width/height as fractions of #grid); floating panels are not in the tiling tree. */
  float?: { x: number; y: number; w: number; h: number };
}

/** A workspace (formerly "view"): its panels, layout preset and, once arranged by hand, its tiling tree. */
export interface ViewDef {
  layout: typeof settings.layout;
  panels: PanelState[];
  tree?: Tile | null;
}

const P = (id: number, group: Group, fn: string, security?: string, tails: string[] = []): PanelState =>
  ({ id, group, pinned: false, ctx: { fn, security, tails }, back: [] });

/** Built-in workspaces (templates). User workspaces, and edited built-ins (same name), are saved in localStorage. */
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
  pill: HTMLElement;
  maxBtn: HTMLButtonElement | null;
  abort: AbortController | null = null;
  disposers: (() => void)[] = [];
  exporter: (() => ExportData) | null = null;
  lastStatus: StatusInfo | null = null;

  actEl: HTMLElement;
  quoteEl: HTMLElement;
  secSel: HTMLElement;
  quoteSeq = 0;

  constructor(public s: PanelState, private mgr: PanelManager) {
    this.gchip = el("button", { type: "button", class: "gchip",
                                onclick: (e: Event) => { e.stopPropagation(); openMenu(e.currentTarget as HTMLElement, this.groupItems(), { plain: true }); } });
    this.secSel = el("span", { class: "secsel", role: "button",
                               onclick: (e: Event) => openMenu(e.currentTarget as HTMLElement, this.relatedItems()) });
    this.pill = el("span", { class: "spill", hidden: true });
    // Titles and aria-labels are set in paintChrome(), so a language switch (which re-shows panels) updates them.
    const iconBtn = (name: string, run: (b: HTMLElement) => void, cls = "") =>
      el("button", { type: "button", class: `pib ${cls}`,
                     onclick: (e: Event) => { e.stopPropagation(); run(e.currentTarget as HTMLElement); } }, svgIcon(name));
    this.maxBtn = mgr.solo ? null : iconBtn("max", () => this.mgr.toggleMax(this), "pmax");
    const opts = iconBtn("gear", (b) => openMenu(b, this.optionItems()), "opts");
    this.titleEl = el("div", { class: "ptitle" },
      this.gchip,
      this.secSel,
      el("span", { class: "fn pick", role: "button",
                   onclick: (e: Event) => { e.stopPropagation(); this.pickFn(e.currentTarget as HTMLElement); } }),
      el("span", { class: "sub" }),
      this.pill,
      el("span", { class: "pn" }, String(s.id)),
      el("span", { class: "tools" },
        opts,
        iconBtn("help", () => this.mgr.run(`HELP ${this.s.ctx?.fn ?? ""}`.trim(), this), "phelp"),
        mgr.solo ? null : iconBtn("popout", () => this.mgr.detach(this), "ppop"),
        this.maxBtn,
        iconBtn("close", () => (mgr.solo ? closeThisWindow() : this.mgr.closePanel(this)), "pclose")));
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
    // Bottom-right grip of a floating panel (hidden while the panel is tiled).
    const grip = el("div", { class: "fresize",
                             onpointerdown: (e: PointerEvent) => this.mgr.resizeFloat(this, e) });
    this.root = el("section", { class: "panel", "data-id": s.id, role: "region", "aria-label": t(`Painel ${s.id}`, `Panel ${s.id}`),
                                onmousedown: () => this.mgr.activate(this) },
      this.titleEl, this.actEl, this.quoteEl, this.toolEl, this.bodyEl, this.statusEl, grip);
    const control = (e: Event) => (e.target as HTMLElement).closest("button, .fn, .secsel, .opts, .gchip, .spill, input, select");
    this.titleEl.addEventListener("dblclick", (e) => { if (!control(e) && !mgr.solo) this.mgr.toggleMax(this); });
    this.titleEl.addEventListener("pointerdown", (e) => {
      if (e.button === 0 && !control(e)) this.mgr.beginDrag(this, e);
    });
    this.root.addEventListener("keydown", (e) => {
      if (e.ctrlKey && e.key.toLowerCase() === "c" && !window.getSelection()?.toString() && this.exporter) {
        navigator.clipboard?.writeText(toTsv(this.exporter())).then(() => toast(t("Tabela copiada (TSV)", "Table copied (TSV)")));
      }
    });
    this.paintChrome();
  }

  paintChrome() {
    const g = this.s.group;
    this.gchip.replaceChildren(svgIcon(this.s.pinned ? "pin" : "link", 14), ...(g ? [el("b", {}, g)] : []));
    this.gchip.style.color = g ? `var(--g-${g.toLowerCase()})` : "";
    this.gchip.classList.toggle("on", !!g);
    this.gchip.classList.toggle("pinned", this.s.pinned);
    this.gchip.title = `${g ? t(`Grupo ${g}`, `Group ${g}`) : t("Sem grupo", "No group")}${this.s.pinned ? t(" · fixado", " · pinned") : ""}` +
      t(" — clique para trocar o grupo ou fixar", " — click to change the group or pin");
    const def = this.s.ctx && registry.get(this.s.ctx.fn);
    const sec = this.s.ctx?.security;
    (this.titleEl.querySelector(".fn") as HTMLElement).textContent = this.s.ctx ? this.s.ctx.fn : t("Função", "Function");
    (this.titleEl.querySelector(".sub") as HTMLElement).textContent = def ? t(...def.title) + (this.s.ctx!.tails.length ? " · " + this.s.ctx!.tails.join(" ") : "") : "";
    this.secSel.textContent = sec ? shortLabel(sec) : t("sem ativo", "no security");
    this.secSel.title = `${sec ? `${secLabel(sec)} · ` : ""}${t("funções relacionadas", "related functions")}`;
    // Functions that take no security (BOND, MACRO, NEWS…) show no security selector.
    this.secSel.style.display = def && !def.needsSecurity ? "none" : "";
    (this.actEl.querySelector(".ptl") as HTMLElement).textContent = def ? t(...def.title) : "";
    this.paintTips();
    this.paintPill();
    this.paintMaxIcon();
  }

  /** Header tooltips / aria-labels in the current language (repainted on every show, so :lang reaches them). */
  paintTips() {
    const q = (sel: string) => this.root.querySelector<HTMLElement>(sel);
    const tip = (n: HTMLElement | null, s: string, aria = true) => {
      if (!n) return;
      n.title = s;
      if (aria) n.setAttribute("aria-label", s);
    };
    tip(q(".ptitle .opts"), t("Opções — 90 Ações · 91 Saída · 92 Configurações", "Options — 90 Actions · 91 Output · 92 Settings"));
    tip(q(".ptitle .phelp"), t("Ajuda desta função (F1)", "Help on this function (F1)"));
    tip(q(".ptitle .ppop"), t("Destacar em uma nova janela (este espaço fica com um painel vazio)", "Pop out into a new window (this slot becomes an empty panel)"));
    tip(this.maxBtn, t("Maximizar / restaurar (duplo clique no cabeçalho)", "Maximise / restore (double-click the header)"));
    tip(q(".ptitle .pclose"), this.mgr.solo ? t("Fechar esta janela", "Close this window") : t("Fechar painel", "Close panel"));
    tip(q(".ptitle .fn"), t("Escolher a função deste painel", "Choose this panel's function"), false);
    tip(q(".ptitle .pn"), t("Número do painel (Ctrl+número ativa)", "Panel number (Ctrl+number activates)"), false);
    tip(q(".fresize"), t("Arraste para redimensionar", "Drag to resize"), false);
    this.root.setAttribute("aria-label", t(`Painel ${this.s.id}`, `Panel ${this.s.id}`));
  }

  /** AO VIVO / ATRASO / FECHADO for security functions (market of the security; shell/markets.ts). */
  paintPill() {
    const def = this.s.ctx && registry.get(this.s.ctx.fn);
    const p = def?.needsSecurity ? secPill(this.s.ctx?.security) : null;
    this.pill.hidden = !p;
    this.pill.className = `spill ${p?.kind ?? ""}`;
    this.pill.textContent = p?.text ?? "";
    this.pill.title = p?.title ?? "";
  }

  paintMaxIcon() {
    if (!this.maxBtn) return;
    const on = this.mgr.maxed === this;
    this.maxBtn.replaceChildren(svgIcon(on ? "restore" : "max"));
    this.maxBtn.classList.toggle("on", on);
  }

  // ---- numbered menus ----
  /** Gear menu: the three numbered menus in one, with section titles (numbers run on across the sections). */
  optionItems(): MenuItem[] {
    const part = (head: string, items: MenuItem[], first = false) => items.map((it, i) => (i ? it : { ...it, head, sep: !first }));
    return [
      ...part(t("90 · AÇÕES", "90 · ACTIONS"), this.actionItems(), true),
      ...part(t("91 · SAÍDA", "91 · OUTPUT"), this.outputItems()),
      ...part(t("92 · CONFIGURAÇÕES", "92 · SETTINGS"), this.settingsItems()),
    ];
  }

  /** Link icon menu: group A–F / none, pin. */
  groupItems(): MenuItem[] {
    return [
      ...GROUPS.map((g) => ({ label: t(`Grupo ${g}`, `Group ${g}`), swatch: `var(--g-${g.toLowerCase()})`, checked: this.s.group === g,
                              run: () => this.setGroup(g) })),
      { label: t("Sem grupo (não vinculado)", "No group (not linked)"), checked: this.s.group === null, run: () => this.setGroup(null) },
      { label: t("Fixar (não segue o grupo)", "Pin (ignore the group)"), checked: this.s.pinned, sep: true, run: () => this.togglePin() },
    ];
  }

  actionItems(): MenuItem[] {
    return [
      { label: t("Voltar", "Back"), run: () => this.goBack() },
      { label: this.s.pinned ? t("Desafixar painel", "Unpin panel") : t("Fixar painel", "Pin panel"), run: () => this.togglePin() },
      { label: t("Trocar grupo de vínculo", "Change link group"), run: () => this.cycleGroup() },
      { label: t("Maximizar / restaurar", "Maximise / restore"), run: () => this.mgr.toggleMax(this) },
      { label: t("Escolher função…", "Choose function…"), run: () => this.pickFn(this.titleEl.querySelector(".fn") as HTMLElement) },
      ...(this.mgr.solo ? [{ label: t("Anexar à janela principal", "Attach to the main window"), run: () => this.mgr.adoptIntoMain() }]
        : [{ label: this.s.float ? t("Voltar para a grade", "Back to the grid") : t("Flutuar sobre a grade", "Float over the grid"),
             run: () => this.mgr.toggleFloat(this) },
           { label: t("Destacar em nova janela", "Pop out into a new window"), run: () => this.mgr.detach(this) },
           { label: t("Fechar painel", "Close panel"), run: () => this.mgr.closePanel(this) }]),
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
      { label: t("Snapshot reproduzível (SNAP)", "Reproducible snapshot (SNAP)"), run: () => (this.exporter && this.s.ctx
          ? void saveSnapshot({ ctx: this.s.ctx }, { data: this.exporter(), status: this.lastStatus ?? undefined })
          : toast(t("Nada para salvar neste painel", "Nothing to snapshot in this panel"))) },
    ];
  }

  settingsItems(): MenuItem[] {
    return [
      { label: t("Fontes e tema…", "Fonts and theme…"), run: () => this.mgr.run("FONTS", this) },
      { label: t("Tema moderno", "Modern theme"), run: () => this.mgr.run(":theme modern") },
      { label: t("Tema moderno claro", "Modern light theme"), run: () => this.mgr.run(":theme modern-light") },
      { label: t("Tema terminal", "Terminal theme"), run: () => this.mgr.run(":theme terminal") },
      { label: t("Tema marinho", "Navy theme"), run: () => this.mgr.run(":theme navy") },
      { label: t("Tema escuro", "Dark theme"), run: () => this.mgr.run(":theme dark") },
      { label: settings.lang === "en" ? "Português" : "English", run: () => this.mgr.run(`:lang ${settings.lang === "en" ? "pt" : "en"}`) },
      { label: settings.aliases ? t("Desligar aliases", "Aliases off") : t("Ligar aliases (DES, GP, FA…)", "Aliases on (DES, GP, FA…)"), run: () => this.mgr.run(`:alias ${settings.aliases ? "off" : "on"}`) },
      { label: "Layout 2×2", run: () => this.mgr.setLayout("2x2"), sep: true },
      { label: "Layout 1+2", run: () => this.mgr.setLayout("1p2") },
      { label: "Layout 3", run: () => this.mgr.setLayout("3x1") },
      { label: "Layout 1", run: () => this.mgr.setLayout("1") },
      { label: "Layout Auto", run: () => this.mgr.setLayout("auto") },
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
    this.setGroup(i === GROUPS.length - 1 ? null : GROUPS[i + 1]);
  }

  setGroup(g: Group) {
    this.s.group = g;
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
    this.lastStatus = s; // kept for SNAP: the snapshot records the source/ingested stamp shown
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
    this.lastStatus = null;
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
  /** Active panel; null in an empty workspace. */
  active: Panel | null = null;
  maxed: Panel | null = null;
  /** Builds the empty-workspace screen shown in #grid when there are no panels (set by main.ts). */
  emptyView: (() => HTMLElement) | null = null;
  private storeKey: string;
  /** Stacking order of floating panels (the last activated one is on top). */
  private zTop = 0;

  /** solo: token of a popped-out window, which holds just that one panel under its own storage key. */
  constructor(private gridEl: HTMLElement, private onChange: () => void, readonly solo: string | null = null) {
    this.storeKey = solo ? `pbb.solo.${solo}` : "pbb.panels";
    const saved = load<PanelState[] | null>(this.storeKey, null);
    // An empty saved list is an empty workspace (kept as such); nothing saved yet starts with the Main workspace.
    const states = solo ? (saved?.length ? saved.slice(0, 1) : [P(1, null, "HELP")]) : Array.isArray(saved) ? saved : VIEWS.Main.panels;
    for (const s of states) {
      const p = new Panel({ ...s, back: s.back ?? [], ...(solo ? { detached: undefined } : {}) }, this);
      this.panels.push(p);
      gridEl.append(p.root);
    }
    if (!solo) {
      const saved = load<Tile | null>("pbb.tree", null);
      const list = this.tiledIds();
      this.tree = !list.length ? null : saved && ids(saved).length ? reconcile(saved, list) : preset(settings.layout, list);
      this.renumber();
    }
    this.applyLayout();
    if (this.panels[0]) this.activate(this.panels[0]);
    for (const p of this.panels) (p.s.detached ? p.showDetached() : p.s.ctx ? p.show(p.s.ctx, false) : p.showEmpty());
    if (solo && !this.panels[0].s.ctx) setTimeout(() => this.panels[0].pickFn(this.panels[0].titleEl.querySelector(".fn") as HTMLElement), 50);
    channel?.addEventListener("message", (e: MessageEvent<WinMsg>) => this.onMessage(e.data));
    subscribeMarkets(() => this.panels.forEach((p) => p.paintPill()));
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
      try { localStorage.removeItem(`pbb.solo.${token}`); } catch { /* storage unavailable */ }
      return toast(t("Não foi possível abrir a janela (pop-ups bloqueados?)", "Could not open the window (pop-ups blocked?)"));
    }
    // The panel now lives in its window; its slot here starts over as an empty panel (same place and group),
    // so popping out never costs a slot. Closing the window ends that panel; "Attach" brings it back as a new one.
    if (this.maxed === p) this.toggleMax(p);
    p.s.back = [];
    p.showEmpty();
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
      // A panel created directly in a window just goes away with it.
      else try { localStorage.removeItem(`pbb.solo.${m.token}`); } catch { /* storage unavailable */ }
    } else if (m.type === "adopt" && !this.solo) {
      const p = this.panels.find((x) => x.s.detached === m.token);
      if (p) return this.reattach(p, false);
      const s = m.state as PanelState;
      this.addPanel("grid", { ...s, id: this.nextId(), back: [], detached: undefined });
    }
  }

  // ---------------------------------------------------------------- adding and closing panels
  nextId() {
    return this.panels.length + 1;
  }

  /** Ids of the panels in the tiling tree (every panel that is not floating). */
  tiledIds() {
    return this.panels.filter((p) => !p.s.float).map((p) => p.s.id);
  }

  /** New panel: halves the active panel (no other panel moves), or opens straight into its own window. */
  async addPanel(where: "grid" | "window", from?: PanelState) {
    if (this.solo) return;
    const s: PanelState = from ?? this.blank();
    if (where === "window") {
      const token = `${Date.now().toString(36)}w${s.id}`;
      save(`pbb.solo.${token}`, [s]);
      if (!(await openPanelWindow(token, "PersonalBB"))) {
        try { localStorage.removeItem(`pbb.solo.${token}`); } catch { /* storage unavailable */ }
        toast(t("Não foi possível abrir a janela (pop-ups bloqueados?)", "Could not open the window (pop-ups blocked?)"));
      }
      return;
    }
    const p = this.createPanel(s);
    if (!s.ctx) setTimeout(() => p.pickFn(p.titleEl.querySelector(".fn") as HTMLElement), 50);
  }

  private blank(): PanelState {
    return { id: this.nextId(), group: this.active?.s.group ?? null, pinned: false, ctx: null, back: [] };
  }

  /** Add a panel to the grid at once: it takes half of the active tiled panel (or starts the grid when empty). */
  createPanel(s: PanelState): Panel {
    s.id = this.nextId();
    s.float = undefined;
    const target = [this.active, ...[...this.panels].reverse()].find((q): q is Panel => !!q && !q.s.float);
    const r = target && this.tree ? rects(this.tree).get(target.s.id) : undefined;
    const g = this.gridEl.getBoundingClientRect();
    const wide = r ? (r.x1 - r.x0) * g.width >= (r.y1 - r.y0) * g.height : true;
    const p = new Panel(s, this);
    this.panels.push(p);
    this.gridEl.append(p.root);
    this.tree = this.tree && target ? insert(this.tree, target.s.id, s.id, wide ? "row" : "col") : preset("auto", [s.id]);
    this.maxed = null;
    if (settings.layout === "1") settings.layout = "auto";
    this.renumber();
    this.applyLayout();
    s.ctx ? p.show(s.ctx, false) : p.showEmpty();
    this.activate(p);
    this.persist();
    return p;
  }

  /** Run a command in a new panel (function gallery: Shift/Ctrl click or "+"). */
  runInNewPanel(cmd: string) {
    if (this.solo) return this.run(cmd);
    this.run(cmd, this.createPanel(this.blank()));
  }

  /** Close a panel; its neighbour takes the space (the panel above, when the layout allows) and panels renumber 1…n.
   *  Closing the last panel leaves the empty workspace. */
  closePanel(p: Panel) {
    if (p.s.detached) {
      post({ type: "close", token: p.s.detached });
      try { localStorage.removeItem(`pbb.solo.${p.s.detached}`); } catch { /* storage unavailable */ }
    }
    p.dispose();
    p.root.remove();
    this.panels.splice(this.panels.indexOf(p), 1);
    this.tree = reconcile(this.tree && !p.s.float ? remove(this.tree, p.s.id) : this.tree, this.tiledIds());
    if (this.maxed === p) this.maxed = null;
    if (this.active === p) {
      this.active = null;
      if (this.panels[0]) this.activate(this.panels[0]);
    }
    this.renumber();
    this.applyLayout();
    this.persist();
  }

  // ---------------------------------------------------------------- floating panels
  /** Float a panel above the grid (it leaves the tiling tree; its neighbour fills the space) or put it back. */
  toggleFloat(p: Panel) {
    if (this.solo) return;
    this.maxed = null;
    if (p.s.float) {
      p.s.float = undefined;
      p.root.style.removeProperty("z-index");
    } else {
      const n = this.panels.filter((q) => q.s.float).length;
      p.s.float = { x: Math.min(0.22 + n * 0.03, 0.5), y: Math.min(0.12 + n * 0.04, 0.4), w: 0.46, h: 0.56 };
    }
    this.tree = reconcile(this.tree, this.tiledIds());
    if (settings.layout === "1") settings.layout = "auto";
    this.renumber();
    this.applyLayout();
    this.activate(p);
    this.raise(p);
    this.persist();
  }

  private raise(p: Panel) {
    if (p.s.float) p.root.style.zIndex = String(60 + ++this.zTop);
  }

  private placeFloat(p: Panel) {
    const f = p.s.float!;
    const pc = (v: number) => `${(v * 100).toFixed(3)}%`;
    Object.assign(p.root.style, { position: "absolute", left: pc(f.x), top: pc(f.y), width: pc(f.w), height: pc(f.h) });
    if (!p.root.style.zIndex) this.raise(p);
  }

  /** Move a floating panel by its header (kept inside the grid). */
  private dragFloat(p: Panel, e: PointerEvent) {
    const f = p.s.float!;
    const g = this.gridEl.getBoundingClientRect();
    const x0 = e.clientX, y0 = e.clientY, fx = f.x, fy = f.y;
    let moved = false;
    const clamp = (v: number, a: number, b: number) => Math.min(Math.max(v, a), b);
    const move = (ev: PointerEvent) => {
      if (!moved && Math.hypot(ev.clientX - x0, ev.clientY - y0) < 4) return;
      if (!moved) document.body.classList.add("dragging-panel");
      moved = true;
      f.x = clamp(fx + (ev.clientX - x0) / g.width, 0, 1 - f.w);
      f.y = clamp(fy + (ev.clientY - y0) / g.height, 0, 1 - f.h);
      this.placeFloat(p);
    };
    const end = () => {
      document.removeEventListener("pointermove", move);
      document.removeEventListener("pointerup", end);
      document.removeEventListener("pointercancel", end);
      document.body.classList.remove("dragging-panel");
      if (moved) this.persist();
    };
    document.addEventListener("pointermove", move);
    document.addEventListener("pointerup", end);
    document.addEventListener("pointercancel", end);
  }

  /** Resize a floating panel from its bottom-right grip. */
  resizeFloat(p: Panel, e: PointerEvent) {
    const f = p.s.float;
    if (!f || e.button !== 0) return;
    e.preventDefault();
    e.stopPropagation();
    const g = this.gridEl.getBoundingClientRect();
    const x0 = e.clientX, y0 = e.clientY, fw = f.w, fh = f.h;
    const h = e.currentTarget as HTMLElement;
    h.setPointerCapture(e.pointerId);
    document.body.classList.add("resizing");
    const move = (ev: PointerEvent) => {
      f.w = Math.min(Math.max(fw + (ev.clientX - x0) / g.width, 0.15), 1 - f.x);
      f.h = Math.min(Math.max(fh + (ev.clientY - y0) / g.height, 0.12), 1 - f.y);
      this.placeFloat(p);
    };
    const up = () => {
      h.removeEventListener("pointermove", move);
      document.body.classList.remove("resizing");
      this.persist();
      window.dispatchEvent(new Event("resize"));
    };
    h.addEventListener("pointermove", move);
    h.addEventListener("pointerup", up, { once: true });
    h.addEventListener("lostpointercapture", up, { once: true });
  }

  /** Panel numbers follow reading order (top to bottom, then left to right) and always run 1…n. */
  private renumber() {
    if (this.solo) return;
    const r = this.tree ? rects(this.tree) : new Map<number, Rect>();
    const pos = (p: Panel) => r.get(p.s.id) ?? { x0: 1, x1: 1, y0: 1, y1: 1 };
    const order = [...this.panels].sort((a, b) => {
      const A = pos(a), B = pos(b);
      return Math.abs(A.y0 - B.y0) > 1e-6 ? A.y0 - B.y0 : A.x0 - B.x0;
    });
    const map = new Map(order.map((p, i) => [p.s.id, i + 1]));
    this.tree = this.tree && mapIds(this.tree, map);
    for (const p of order) {
      p.s.id = map.get(p.s.id)!;
      p.root.dataset.id = String(p.s.id);
      p.root.setAttribute("aria-label", t(`Painel ${p.s.id}`, `Panel ${p.s.id}`));
      (p.titleEl.querySelector(".pn") as HTMLElement).textContent = String(p.s.id);
      this.gridEl.append(p.root); // DOM order = number order (tab order, Ctrl+1…9)
    }
    this.panels = order;
  }

  // ---------------------------------------------------------------- drag and drop
  /** Drag a panel by its title: drop on another panel's edge to place it beside that panel (the space it
   *  leaves is filled by its neighbour), or in the middle to swap the two. Panels renumber afterwards. */
  beginDrag(p: Panel, e: PointerEvent) {
    if (this.solo || this.maxed || settings.layout === "1") return;
    if (p.s.float) return this.dragFloat(p, e);
    if (!this.tree || this.tiledIds().length < 2) return;
    const x0 = e.clientX, y0 = e.clientY;
    let dragging = false;
    let drop: { target: Panel; side: Side | "center" } | null = null;
    const hint = el("div", { class: "drop-hint" });
    const zoneOf = (ev: PointerEvent) => {
      const target = this.panels.find((q) => {
        const r = q.root.getBoundingClientRect();
        return q !== p && !q.s.float && ev.clientX >= r.left && ev.clientX <= r.right && ev.clientY >= r.top && ev.clientY <= r.bottom;
      });
      if (!target) return null;
      const r = target.root.getBoundingClientRect();
      const fx = (ev.clientX - r.left) / r.width, fy = (ev.clientY - r.top) / r.height;
      // Outer quarter of each side = place beside; the middle = swap.
      const edge = Math.min(fx, 1 - fx, fy, 1 - fy);
      const side: Side | "center" = edge > 0.25 ? "center" : edge === fx ? "left" : edge === 1 - fx ? "right" : edge === fy ? "top" : "bottom";
      return { target, side };
    };
    const showHint = () => {
      if (!drop) return hint.remove();
      const g = this.gridEl.getBoundingClientRect(), r = drop.target.root.getBoundingClientRect();
      const box = { left: r.left - g.left, top: r.top - g.top, width: r.width, height: r.height };
      if (drop.side === "right") box.left += r.width / 2;
      if (drop.side === "bottom") box.top += r.height / 2;
      if (drop.side === "left" || drop.side === "right") box.width /= 2;
      if (drop.side === "top" || drop.side === "bottom") box.height /= 2;
      Object.assign(hint.style, Object.fromEntries(Object.entries(box).map(([k, v]) => [k, `${v}px`])));
      hint.textContent = drop.side === "center" ? t("trocar", "swap") : "";
      if (!hint.isConnected) this.gridEl.append(hint);
    };
    const move = (ev: PointerEvent) => {
      if (!dragging && Math.hypot(ev.clientX - x0, ev.clientY - y0) < 6) return;
      if (!dragging) {
        dragging = true;
        document.body.classList.add("dragging-panel");
        p.root.classList.add("dragged");
      }
      drop = zoneOf(ev);
      showHint();
    };
    const end = () => {
      document.removeEventListener("pointermove", move);
      document.removeEventListener("pointerup", end);
      document.removeEventListener("pointercancel", end);
      hint.remove();
      document.body.classList.remove("dragging-panel");
      p.root.classList.remove("dragged");
      if (!dragging || !drop || !this.tree) return;
      this.tree = drop.side === "center" ? swap(this.tree, p.s.id, drop.target.s.id) : moveTo(this.tree, p.s.id, drop.target.s.id, drop.side);
      this.renumber();
      this.applyLayout();
      this.persist();
      this.activate(p);
    };
    document.addEventListener("pointermove", move);
    document.addEventListener("pointerup", end);
    document.addEventListener("pointercancel", end);
  }

  /** In a panel window: hand the panel to the main window's grid and close this window. */
  adoptIntoMain() {
    if (!this.solo) return;
    post({ type: "adopt", token: this.solo, state: { ...this.panels[0].s, back: [], float: undefined } });
    closeThisWindow();
  }

  // ---------------------------------------------------------------- tiling layout
  // Panels are leaves of a split tree (tiling.ts). Each border belongs to one split, so dragging it only
  // resizes the panels on its two sides. A 2×2 block's middle border is drawn as two segments; dragging one
  // turns the block the other way first, so only that pair moves (Shift drags the whole line).
  private tree: Tile | null = null;

  private saveTree() {
    if (!this.solo) save("pbb.tree", this.tree);
  }

  /** Absolute position from a fractional rectangle: 3px outer margin, 3px gap shared by both sides. */
  private place(el: HTMLElement, r: Rect | null) {
    if (!r) return ["position", "left", "top", "width", "height"].forEach((k) => el.style.removeProperty(k));
    const start = (v: number) => `calc(3px + (100% - 6px) * ${v}${v > 0 ? " + 1.5px" : ""})`;
    const size = (a: number, b: number) => `calc((100% - 6px) * ${b - a}${a > 0 ? " - 1.5px" : ""}${b < 1 ? " - 1.5px" : ""})`;
    Object.assign(el.style, { position: "absolute", left: start(r.x0), top: start(r.y0), width: size(r.x0, r.x1), height: size(r.y0, r.y1) });
  }

  /** The panel shown alone (pop-out window, maximised panel, layout "1"), or null when the grid shows all. */
  private single(): Panel | null {
    return this.solo ? this.panels[0] ?? null : this.maxed ?? (settings.layout === "1" ? this.active ?? this.panels[0] ?? null : null);
  }

  private placeAll() {
    const single = this.single();
    const r = single || !this.tree ? null : rects(this.tree);
    for (const p of this.panels) {
      const floating = !single && !!p.s.float;
      p.root.classList.toggle("floating", floating);
      if (floating) this.placeFloat(p);
      else {
        p.root.style.removeProperty("z-index");
        this.place(p.root, r?.get(p.s.id) ?? null);
      }
    }
  }

  /** Border handles: one per split (two segments for a 2×2 block), placed with the same formulas as the panels. */
  paintSplitters() {
    this.gridEl.querySelectorAll(".split").forEach((x) => x.remove());
    if (this.single() || this.solo || !this.tree) return;
    const pos = (v: number) => `calc(3px + (100% - 6px) * ${v})`;
    const len = (a: number, b: number) => `calc((100% - 6px) * ${b - a})`;
    for (const { node, box, path } of splits(this.tree)) {
      const row = node.dir === "row";
      const line = row ? box.x0 + (box.x1 - box.x0) * node.r : box.y0 + (box.y1 - box.y0) * node.r;
      const [p0, p1] = row ? [box.y0, box.y1] : [box.x0, box.x1];
      const seg = (a: number, b: number): Record<string, string> => (row ? { left: pos(line), top: pos(a), height: len(a, b) } : { top: pos(line), left: pos(a), width: len(a, b) });
      if (isQuad(node)) {
        const k = (r: number) => p0 + (p1 - p0) * r;
        this.borderHandle(path, 0, seg(p0, k(Math.min(node.a.r, node.b.r))));
        this.borderHandle(path, 1, seg(k(Math.max(node.a.r, node.b.r)), p1));
      } else this.borderHandle(path, null, seg(p0, p1));
    }
  }

  /** Double-click a border: arrange the panels in the current preset again (equal sizes). */
  private resetSizes() {
    const list = this.tiledIds();
    this.tree = list.length ? preset(settings.layout === "1" ? "auto" : settings.layout, list) : null;
    this.renumber();
    this.applyLayout();
    this.persist();
  }

  private borderHandle(path: string, seg: 0 | 1 | null, pos: Record<string, string>) {
    const node = at(this.tree!, path) as Tile & { t: "split" };
    const dir = node.dir === "row" ? "v" : "h";
    const h = el("div", { class: `split ${dir}`, title: seg === null
      ? t("Arraste para redimensionar os painéis vizinhos · duplo clique reorganiza", "Drag to resize the neighbouring panels · double-click re-arranges")
      : t("Arraste para redimensionar só este par · Shift: a linha inteira · duplo clique reorganiza", "Drag to resize just this pair · Shift: the whole line · double-click re-arranges") });
    Object.assign(h.style, pos);
    let target = path;
    let box: Rect = { x0: 0, x1: 1, y0: 0, y1: 1 };
    this.dragHandle(h, dir, (shift) => {
      target = path;
      if (seg !== null && !shift) {
        // Turn the 2×2 block so this segment's pair is a split of its own, then move only that pair.
        this.tree = replace(this.tree!, path, transpose(at(this.tree!, path)));
        target = path + (seg === 0 ? "a" : "b");
      }
      box = splits(this.tree!).find((x) => x.path === target)?.box ?? box;
    }, (f) => {
      const n = at(this.tree!, target);
      if (n.t !== "split") return;
      const [p0, p1] = n.dir === "row" ? [box.x0, box.x1] : [box.y0, box.y1];
      const min = Math.min(0.45, 0.06 / (p1 - p0)); // keep every panel at least ~6% of the screen
      const r = Math.min(Math.max((f - p0) / (p1 - p0), min), 1 - min);
      this.tree = replace(this.tree!, target, { ...n, r });
      this.placeAll();
    });
  }

  /** Drag plumbing: pointer capture, live update, save and redraw the handles when released. */
  private dragHandle(h: HTMLElement, dir: "v" | "h", onStart: (shift: boolean) => void, onMove: (f: number) => void) {
    h.addEventListener("dblclick", () => this.resetSizes());
    h.addEventListener("pointerdown", (e) => {
      e.preventDefault();
      h.setPointerCapture(e.pointerId);
      document.body.classList.add("resizing");
      onStart(e.shiftKey);
      const g = this.gridEl.getBoundingClientRect();
      const move = (ev: PointerEvent) => {
        onMove(dir === "v" ? (ev.clientX - g.left - 3) / (g.width - 6) : (ev.clientY - g.top - 3) / (g.height - 6));
        // Move only the held handle: rebuilding the handles here would drop the pointer capture and end the drag.
        if (dir === "v") h.style.left = `${ev.clientX - g.left}px`;
        else h.style.top = `${ev.clientY - g.top}px`;
      };
      const up = () => {
        h.removeEventListener("pointermove", move);
        document.body.classList.remove("resizing");
        this.saveTree();
        window.dispatchEvent(new Event("resize"));
        setTimeout(() => this.paintSplitters(), 0);
      };
      h.addEventListener("pointermove", move);
      h.addEventListener("pointerup", up, { once: true });
      h.addEventListener("lostpointercapture", up, { once: true });
    });
    this.gridEl.append(h);
  }

  /** Replace the panels with a workspace (any number of panels, zero included). Panels popped out into their own
   *  windows keep running there as independent windows. */
  applyView(view: ViewDef) {
    if (this.solo) return;
    this.maxed = null;
    for (const p of this.panels) {
      p.dispose();
      p.root.remove();
    }
    this.panels = [];
    this.active = null;
    view.panels.forEach((s, i) => {
      const p = new Panel({ ...s, id: i + 1, back: [], detached: undefined, ...(s.float ? { float: { ...s.float } } : {}) }, this);
      this.panels.push(p);
      this.gridEl.append(p.root);
    });
    settings.layout = view.layout;
    saveSettings();
    const list = this.tiledIds();
    const tree = view.tree ? structuredClone(view.tree) : null;
    this.tree = !list.length ? null : tree && ids(tree).length ? reconcile(tree, list) : preset(view.layout === "1" ? "auto" : view.layout, list);
    this.renumber();
    this.applyLayout();
    if (this.panels[0]) this.activate(this.panels[0]);
    for (const p of this.panels) p.s.ctx ? p.show(p.s.ctx, false) : p.showEmpty();
    this.persist();
  }

  snapshot(): ViewDef {
    return { layout: settings.layout, tree: this.tree ? structuredClone(this.tree) : null,
             panels: this.panels.map((p) => ({ ...p.s, back: [], detached: undefined, ...(p.s.float ? { float: { ...p.s.float } } : {}) })) };
  }

  persist() {
    save(this.storeKey, this.panels.map((p) => p.s));
    this.saveTree();
    this.onChange();
  }

  activate(p: Panel) {
    if (p.s.float && p.root.style.zIndex !== String(60 + this.zTop)) this.raise(p);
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
    }
    this.activate(p);
    p.bodyEl.focus();
  }

  applyLayout() {
    const single = this.single();
    this.gridEl.className = single ? "l-1" : "tiled";
    this.placeAll();
    this.panels.forEach((p) => {
      p.root.hidden = !!single && p !== single;
      // Full-screen function look only when a panel fills the screen.
      p.root.classList.toggle("full", p === single);
      p.paintMaxIcon();
    });
    this.paintEmpty();
    window.dispatchEvent(new Event("resize"));
    setTimeout(() => this.paintSplitters(), 0);
  }

  /** Empty workspace screen (main window, zero panels); rebuild = repaint its texts (language change). */
  paintEmpty(rebuild = false) {
    const cur = this.gridEl.querySelector(":scope > .ws-empty");
    if (rebuild || this.panels.length || this.solo) cur?.remove();
    if (!this.panels.length && !this.solo && this.emptyView && !this.gridEl.querySelector(":scope > .ws-empty")) this.gridEl.append(this.emptyView());
  }

  /** Presets arrange all panels (2×2 and 3 need their panel count; otherwise Auto); "1" shows the active panel alone. */
  setLayout(l: typeof settings.layout) {
    if (this.solo) return;
    const need: Record<string, number> = { "2x2": 4, "1p2": 3, "3x1": 3 };
    const list = this.tiledIds();
    if (need[l] && need[l] !== list.length) {
      toast(t(`Este layout é para ${need[l]} painéis — usando Auto com ${list.length}`, `This layout is for ${need[l]} panels — using Auto with ${list.length}`));
      l = "auto";
    }
    settings.layout = l;
    this.maxed = null;
    saveSettings();
    if (l !== "1") {
      this.tree = list.length ? preset(l, list) : null;
      this.renumber();
      this.saveTree();
    }
    this.applyLayout();
    this.onChange();
  }

  toggleMax(p: Panel) {
    if (this.solo) return;
    this.maxed = this.maxed === p ? null : p;
    this.activate(p);
    this.applyLayout();
  }

  /** Execute a command line in a panel (default: active; a function with no panel open creates one). */
  run(input: string, target: Panel | null = this.active) {
    const n = /^\s*(\d{1,3})\s*$/.exec(input)?.[1];
    if (n) return this.pickNumber(Number(n), target);
    closeMenu();
    // FLOAT: float the panel above the grid / put it back (shell-only command, handled before the parser)
    if (/^\s*(FLOAT|FLUTUAR)\s*$/i.test(input)) return target ? this.toggleFloat(target) : toast(t("Nenhum painel aberto", "No panel open"));
    const p = parse(input, target?.s.ctx ?? undefined);
    switch (p.kind) {
      case "error":
        if (p.message) toast(p.message);
        return;
      case "setting":
        return this.setting(p.key, p.value);
      case "shell":
        return this.shell(p.name, p.args, target);
      case "fn": {
        if (!target) {
          if (this.solo) return;
          target = this.createPanel(this.blank());
        }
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
  pickNumber(n: number, target: Panel | null) {
    if (menuOpen() && pickMenu(n)) return;
    closeMenu();
    if (!target) return toast(t("Nenhum painel aberto", "No panel open"));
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

  shell(name: string, args: string[], target: Panel | null) {
    if (name === "NEW") return this.addPanel(/^(WIN|WINDOW|JANELA)$/.test(args[0] ?? "") ? "window" : "grid");
    if (name === "LAYOUT") {
      const map: Record<string, typeof settings.layout> = { "2X2": "2x2", "1+2": "1p2", "1P2": "1p2", "3": "3x1", "3X1": "3x1", "1": "1", AUTO: "auto" };
      const l = map[args[0] ?? ""];
      return l ? this.setLayout(l) : toast("LAYOUT 2x2 | 1+2 | 3x1 | 1 | AUTO");
    }
    if (!target) return toast(t("Nenhum painel aberto", "No panel open"));
    if (name === "GROUP") {
      const g = (args[0] ?? "").toUpperCase();
      target.s.group = (GROUPS as readonly string[]).includes(g) ? (g as Group) : null;
      target.paintChrome();
      return this.persist();
    }
    if (name === "PIN") return target.togglePin();
    if (name === "BACK") return target.goBack();
    if (name === "CLEAR") return target.showEmpty();
    if (name === "CLOSE") return this.closePanel(target);
  }

  setting(key: string, value: string) {
    const v = value.toLowerCase();
    if (key === "lang" && (v === "pt" || v === "en")) settings.lang = v;
    else if (key === "tz") settings.tz = value === "market" || !value ? "America/Sao_Paulo" : value;
    else if (key === "alias") settings.aliases = v === "on";
    else if (key === "theme" && (v === "modern" || v === "moderno" || v === "modern-light" || v === "moderno-claro" || v === "light" ||
                                 v === "terminal" || v === "classic" || v === "classico" || v === "navy" || v === "dark" || v === "slate")) {
      // "slate" was replaced by "navy": still accepted, quietly, as an alias; "light" / "moderno-claro" = "modern-light"
      const th = v === "modern" || v === "moderno" ? "modern" : v === "modern-light" || v === "moderno-claro" || v === "light" ? "modern-light"
        : v === "terminal" ? "terminal" : v === "classic" || v === "classico" ? "classic" : v === "dark" ? "dark" : "navy";
      settings.theme = th;
      document.documentElement.dataset.theme = th;
    } else return toast(":lang pt|en · :tz <IANA> · :alias on|off · :theme modern|modern-light|terminal|classic|navy|dark");
    saveSettings();
    toast(`:${key} ${key === "theme" ? settings.theme : value}`);
    for (const p of this.panels) (p.s.ctx ? p.show(p.s.ctx, false) : p.showEmpty());
    this.paintEmpty(true);
    this.onChange();
  }
}
