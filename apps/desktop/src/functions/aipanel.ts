// AI panels (AF-3, docs/ai-panels.md §3): screens ASK assembles from a declarative spec, drawn here.
//  * panelView(): a resolve result (§2) as a 12-column grid of blocks — kit KPI tiles, the chart and table bodies of
//    aichart.ts, md() for text, an embedded live function (embed.ts) for function blocks. A block whose data failed
//    shows its error in place; the rest still draws. Everything from the spec or the result is untrusted text: written
//    with el() text nodes and md() only, never as markup.
//  * AIP: the Library of saved panels (AIP) and a saved panel (AIP <id> [SEC]) with security field, Refresh and
//    "Edit with ASK".
//  * draftCard(): a build_panel draft in ASK (canvas item or inline card) with Save / Save as new version / Open as
//    panel / Refresh. Which drafts were saved is remembered per conversation (PANELS_SAVED_KEY).
import "./aipanel.css";
import "./ai.css";
import { api, post, type ApiError } from "../api";
import { parse, register, withMarket } from "../command";
import { big, date, dateTime, num, t } from "../format";
import { load, save } from "../state";
import { viewRefresh } from "../refresh";
import type { ExportData, View } from "../types";
import { el, fill, loading, showError, toast } from "../ui";
import { editInAsk, icon, md } from "./ai";
import { chartBody, chartExport, tableBody, tableExportOf, type ChartSpec, type OutSource, type TableSpec } from "./aichart";
import { embedFunction, openCommand } from "./embed";
import { BLOCKED, cardRunRefusal } from "../routinerun";

// ------------------------------------------------------------------ shapes (contract §1–2)

export type BlockType = "kpi" | "chart" | "table" | "text" | "function";
export interface KpiFormat { type?: "number" | "percent" | "text" | "date"; decimals?: number; unit?: string }
export interface BlockSpec {
  id: string; type: BlockType; title?: string; w?: number; h?: "s" | "m" | "l";
  source?: unknown; label?: string; value?: string; format?: KpiFormat; delta?: string;
  markdown?: string; command?: string; [k: string]: unknown;
}
export interface PanelSpec { v: 1; title: string; description?: string; security?: string; blocks: BlockSpec[] }
export interface PanelMeta {
  id: string | null; version: number | null; saved?: boolean; title: string; security?: string | null;
  personal?: boolean; resolved_at?: string | null; refresh_cost_usd?: number; ai_redo_available?: boolean; reason?: string; error?: string; repair_hint?: { pt?: string; en?: string };
}
export interface ResolveResult { panel: PanelMeta; spec: PanelSpec; blocks: Record<string, any> }
/** A build_panel draft as the NDJSON `panel` event and the turn's `outputs` carry it. */
export interface PanelOut extends ResolveResult { kind: "panel"; draft?: string }

const DEFAULT_W: Record<BlockType, number> = { kpi: 3, chart: 6, table: 6, text: 12, function: 6 };
/** Functions a function block may not embed: what a routine may not run (RTN, ASK, SEAR) and AIP itself (recursion). */
const EMBED_BLOCKED = new Set([...BLOCKED, "AIP"]);

const applySec = (s: string | undefined, sec: string | null | undefined) => (s ?? "").split("{SEC}").join(sec ?? "");
const errMsg = (e: unknown) => String((e as Error)?.message ?? e);

// ------------------------------------------------------------------ formatting

const CURRENCY = /^(R\$|US\$|\$|€|£)$/;

function fmtValue(v: unknown, f: KpiFormat | undefined): string {
  if (v == null || v === "") return "—";
  const type = f?.type ?? (typeof v === "number" ? "number" : "text");
  const unit = (f?.unit ?? "").trim();
  if (type === "date") return /T\d/.test(String(v)) ? dateTime(String(v)) : date(String(v));
  if (type === "text" || typeof v !== "number") return unit ? `${String(v)} ${unit}` : String(v);
  if (type === "percent") return `${num(v, f?.decimals ?? 1)}${unit || "%"}`;
  // no decimals given and a large figure: compact (1,2 bi / 1.2B)
  const s = f?.decimals == null && Math.abs(v) >= 100_000 ? big(v, 1) : num(v, f?.decimals ?? 2);
  if (!unit) return s;
  return CURRENCY.test(unit) ? `${unit} ${s}` : unit === "%" ? `${s}%` : `${s} ${unit}`;
}

/** The delta of a KPI, signed, in the value's decimals; a percent value moves in percentage points. */
function fmtDelta(d: number, f: KpiFormat | undefined): string {
  const pctType = f?.type === "percent";
  const s = num(Math.abs(d), f?.decimals ?? (pctType ? 1 : 2));
  return `${d > 0 ? "+" : d < 0 ? "−" : ""}${s}${pctType ? " p.p." : ""}`;
}

const fmtAsof = (s: string | null | undefined) => (!s ? "" : /T\d/.test(s) ? dateTime(s) : date(s));

// ------------------------------------------------------------------ sub-view (dispose a drawing without the panel)

/** A View for one drawing of a panel: own signal and disposers (charts, embedded functions), so a refresh can drop
 *  the old drawing; disposed with the panel too. Export / status / subtitle stay the caller's. */
function scope(v: View): { view: View; dispose(): void } {
  const ctl = new AbortController();
  let ds: (() => void)[] = [];
  const stop = () => ctl.abort();
  v.signal.addEventListener("abort", stop, { once: true });
  const view: View = { ...v, signal: ctl.signal, every: viewRefresh(v.body, ctl.signal),
    onDispose: (fn) => { ds.push(fn); }, setExport: () => {}, status: () => {}, subtitle: () => {} };
  const dispose = () => {
    if (ctl.signal.aborted && !ds.length) return;
    ctl.abort();
    v.signal.removeEventListener("abort", stop);
    ds.forEach((d) => { try { d(); } catch { /* ignore */ } });
    ds = [];
  };
  v.onDispose(dispose);
  return { view, dispose };
}

// ------------------------------------------------------------------ blocks

export interface PanelViewOpts {
  /** Opens a command in a new panel (a source's "open" button, a click inside a function block). Default: the
   *  shell's open-panel event (embed.ts openCommand). */
  open?: (cmd: string) => void;
  /** Inline preview in a narrow ASK: kept short (the panel scrolls inside its card). */
  compact?: boolean;
}

/** The source mark of a data block: label (or the route's first segment) and as-of; the route in the tooltip. */
function sourceMark(src: OutSource | null | undefined, asof: string | null | undefined): HTMLElement | null {
  if (!src && !asof) return null;
  const route = src?.route ?? "";
  const label = src?.label || (route ? route.replace(/^\/api\//, "").split(/[/?]/)[0] : "");
  const text = [label, fmtAsof(asof)].filter(Boolean).join(" · ");
  if (!text) return null;
  return el("span", { class: "aip-src", title: [route && `${t("fonte", "source")}: ${route}`, src?.personal ? t("dados pessoais", "personal data") : ""].filter(Boolean).join(" · ") },
    text);
}

function openBtn(src: OutSource | null | undefined, open: (cmd: string) => void): HTMLElement | null {
  const cmd = src?.command;
  if (!cmd) return null;
  const why = cardRunRefusal(cmd, false, true);
  if (why) return null;
  return el("button", { class: "ibtn sm aip-open", title: `${t("Abrir num painel novo", "Open in a new panel")}: ${cmd}`,
                        "aria-label": t("Abrir num painel novo", "Open in a new panel"), onclick: () => open(cmd) }, icon("open", "", 1.6));
}

function qualityBadges(data: any): HTMLElement[] {
  const q = data?.quality ?? {}; const out: HTMLElement[] = [];
  const add = (label: string, title = label) => out.push(el("span", { class: "badge", title }, label));
  if (q.fixture || data?.fixture) add("fixture");
  if (q.partial) add(t("parcial", "partial"), q.partial_reason || "partial");
  if (q.stale) add(t("desatualizado", "stale"), q.stale_reason || "stale");
  if (q.missing_values > 0) add(t("faltantes", "missing") + ": " + q.missing_values);
  if (data?.reason === "contract_removed") add(t("contrato removido", "contract removed"));
  return out;
}
function errorNote(data: any, repair?: () => void): HTMLElement {
  return el("div", { class: "note aip-err", role: "note" },
    el("div", {}, String(data?.error ?? t("sem dados", "no data"))),
    data?.repair_hint ? el("div", { class: "aip-err-hint" }, t(data.repair_hint.pt ?? "", data.repair_hint.en ?? "")) : null,
    repair && ["contract_removed", "incompatible_version"].includes(data?.reason) ? el("button", { class: "btn sm", onclick: repair }, t("Pedir à IA para reparar", "Ask AI to repair")) : null,
    data?.reason === "personal"
      ? el("div", { class: "aip-err-hint" }, t("Precisa da permissão da carteira: ASK → Ajustes → Permitir acesso à carteira.",
                                                 "Needs portfolio access: ASK → Settings → Allow portfolio access."))
      : null);
}

function kpiBlock(b: BlockSpec, data: any, sec: string | null | undefined, open: (cmd: string) => void, repair: () => void): HTMLElement {
  const label = applySec(b.label || b.title || b.id, sec);
  const head = el("div", { class: "aip-kh" }, el("span", { class: "kpi-l", title: label }, label), ...qualityBadges(data), data?.error ? null : openBtn(data?.source, open));
  if (!data || data.error) return el("div", { class: "kpi sm aip-b aip-kpi" }, head, errorNote(data, repair));
  const delta = typeof data.delta === "number" ? data.delta : null;
  const foot = [fmtAsof(data.asof), data.source?.label ?? ""].filter(Boolean).join(" · ");
  return el("div", { class: "kpi sm aip-b aip-kpi" }, head,
    el("div", { class: "kpi-v", title: String(data.value ?? "") }, fmtValue(data.value, b.format)),
    el("div", { class: "kpi-f" },
      delta != null ? el("span", { class: delta > 0 ? "up" : delta < 0 ? "down" : "" }, fmtDelta(delta, b.format)) : null,
      delta != null && foot ? " · " : null, foot,
      !foot && delta == null ? " " : null));
}

function cardHead(title: string, ...right: (Node | null)[]): HTMLElement {
  return el("div", { class: "card-h aip-h" }, el("span", { class: "aip-t", title }, title),
    el("span", { class: "aip-hr" }, ...right));
}

function functionBlock(v: View, data: any, title: string, open: (cmd: string) => void): { el: HTMLElement; mount?: () => void } {
  const cmd = String(data?.command ?? "").trim();
  const p = cmd ? parse(cmd) : null;
  const refusal = !cmd ? t("sem comando", "no command")
    : !p || p.kind !== "fn" ? (p?.kind === "error" && p.message) || t("comando inválido", "invalid command")
    : EMBED_BLOCKED.has(p.ctx.fn) ? t(`${p.ctx.fn} não roda dentro de um painel de IA`, `${p.ctx.fn} does not run inside an AI panel`)
    : null;
  const mn = cmd ? el("span", { class: "mn aip-mn", title: cmd }, cmd) : null;
  const go = cmd && !refusal ? el("button", { class: "ibtn sm aip-open", title: `${t("Abrir num painel novo", "Open in a new panel")}: ${cmd}`,
                                              "aria-label": t("Abrir num painel novo", "Open in a new panel"), onclick: () => open(cmd) }, icon("open", "", 1.6)) : null;
  const sub = el("span", { class: "aip-fsub" });
  const head = cardHead(title || cmd, sub, mn, go);
  if (refusal || p?.kind !== "fn") return { el: el("section", { class: "card aip-b aip-fn" }, head, errorNote({ error: refusal })) };
  const tool = el("div", { class: "ptool aip-ftool" });
  const body = el("div", { class: "pbody aip-fbody" });
  const box = el("section", { class: "card aip-b aip-fn" }, head, el("div", { class: "aip-body aip-fwrap" }, tool, body));
  const emb = embedFunction({
    panelId: v.panelId, body, tool,
    status: (s) => { box.title = [s.source && `${t("fonte", "source")} ${s.source}`, s.base, s.badgeText].filter(Boolean).join(" · "); },
    subtitle: (s) => { sub.textContent = s; },
    // a click inside the embedded function opens a new panel, never while nothing was clicked
    run: (x) => {
      const ua = (navigator as Navigator & { userActivation?: { isActive: boolean } }).userActivation;
      const why = cardRunRefusal(x, false, ua ? ua.isActive : true);
      if (why) return toast(why, 5000);
      open(x);
    },
  });
  v.onDispose(() => emb.dispose());
  const ctx = p.ctx;
  return {
    el: box,
    mount: () => { emb.mount(ctx).catch((e) => { if ((e as Error)?.name !== "AbortError") body.replaceChildren(el("div", { class: "err" }, errMsg(e))); }); },
  };
}

/** Draws a resolve result. Returns the node and a dispose() for its charts and embedded functions (also run when the
 *  panel `v` is disposed). */
export function panelView(v: View, r: ResolveResult, opts: PanelViewOpts = {}): { el: HTMLElement; dispose(): void } {
  const sc = scope(v);
  const sv = sc.view;
  const open = opts.open ?? ((cmd: string) => openCommand(cmd));
  const sec = r.panel?.security ?? r.spec?.security ?? null;
  const grid = el("div", { class: "aip-grid" });
  const repair = () => editInAsk({ kind: "panel", id: r.panel?.id ?? null, spec: r.spec });
  if (r.panel?.reason === "incompatible_version") {
    grid.append(errorNote(r.panel, repair));
    return { el: el("div", { class: "aip" }, grid), dispose: sc.dispose };
  }
  const mounts: (() => void)[] = [];
  for (const b of r.spec?.blocks ?? []) {
    const type: BlockType = (["kpi", "chart", "table", "text", "function"] as const).includes(b.type) ? b.type : "text";
    const data = r.blocks?.[b.id];
    const w = Math.max(2, Math.min(12, Math.round(Number(b.w) || DEFAULT_W[type])));
    const h = type === "kpi" || type === "text" ? null : (["s", "m", "l"].includes(b.h as string) ? b.h : "m");
    let node: HTMLElement;
    if (type === "kpi") node = kpiBlock(b, data, sec, open, repair);
    else if (type === "text") {
      const text = String(data?.markdown ?? b.markdown ?? "");
      node = el("section", { class: "card aip-b aip-text" },
        b.title || data?.narrative_stale ? cardHead(applySec(b.title || b.id, sec), ...(data?.narrative_stale ? [el("span", { class: "badge" }, t("análise desatualizada", "stale narrative"))] : [])) : null,
        data?.error ? errorNote(data, repair) : md(text),
        data?.narrative_note ? el("div", { class: "aip-err-hint" }, (() => { const [pt, en] = String(data.narrative_note).split(" / "); return t(pt, en || pt); })()) : null,
        data?.generated_at || data?.based_on_asof ? el("div", { class: "aip-narrative-date" }, [data.generated_at && t("Gerado: ", "Generated: ") + fmtAsof(data.generated_at), data.based_on_asof && t("Base: ", "Based on: ") + fmtAsof(data.based_on_asof)].filter(Boolean).join(" · ")) : null);
    } else if (type === "function") {
      const f = functionBlock(sv, data, applySec(b.title, sec), open);
      node = f.el;
      if (f.mount) mounts.push(f.mount);
    } else {
      const title = applySec(b.title || data?.title || b.id, sec);
      const isErr = !data || data.error;
      const rows = isErr ? [] : type === "chart" ? (data.data ?? []) : (data.rows ?? []);
      const n = rows.length;
      const count = isErr ? null : el("span", { class: "aip-n" }, `${n} ${type === "chart" ? t("pontos", "points") : t("linhas", "rows")}`);
      const body = isErr ? errorNote(data, repair)
        : !n ? el("div", { class: "aip-none" }, t("Sem dados", "No data"))
        : type === "chart" ? chartBody(sv, { ...data, title } as ChartSpec, true)
        : tableBody({ ...data, title } as TableSpec);
      node = el("section", { class: `card aip-b aip-${type}` },
        cardHead(title, ...qualityBadges(data), count, isErr ? null : sourceMark(data.source, data.asof ?? null), isErr ? null : openBtn(data.source, open)),
        el("div", { class: "aip-body" }, body));
    }
    node.classList.add(`aip-w${w}`);
    if (h) node.classList.add(`aip-h-${h}`);
    node.style.setProperty("--w", String(w));
    node.style.setProperty("--w6", String(w >= 5 ? 6 : 3));
    node.dataset.block = b.id;
    grid.append(node);
  }
  const root = el("div", { class: `aip${opts.compact ? " aip-compact" : ""}` }, grid);
  // function blocks render once their box is in the document (functions measure their body)
  requestAnimationFrame(() => { if (!sv.signal.aborted) mounts.forEach((m) => m()); });
  return { el: root, dispose: sc.dispose };
}

/** First table block (else first chart) of a result, for the panel's CSV export. */
function firstExport(r: ResolveResult): (() => ExportData) | null {
  for (const kind of ["table", "chart"] as const) {
    const b = r.spec?.blocks?.find((x) => x.type === kind && r.blocks?.[x.id] && !r.blocks[x.id].error);
    if (!b) continue;
    const d = { ...r.blocks[b.id], title: applySec(b.title || r.blocks[b.id].title || b.id, r.panel?.security) };
    return kind === "table" ? () => tableExportOf(d as TableSpec) : () => chartExport(d as ChartSpec);
  }
  return null;
}

const blockErrors = (r: ResolveResult) => Object.values(r.blocks ?? {}).filter((x: any) => x && x.error).length;

// ------------------------------------------------------------------ drafts in ASK

const PANELS_SAVED_KEY = "pbb.ask.panels.saved";
type SavedMap = Record<string, Record<string, { id: string; version: number; at: number }>>;
const savedOf = (conv: string | null, draft: string | undefined) => (draft ? load<SavedMap>(PANELS_SAVED_KEY, {})[conv ?? "-"]?.[draft] ?? null : null);
/** The panel most recently saved from another draft of this conversation: a later draft of the same thread is
 *  taken as an edit of it (the user asked "change that panel…" without attaching it). */
function lastSavedIn(conv: string | null, draft: string | undefined): string | null {
  const xs = Object.entries(load<SavedMap>(PANELS_SAVED_KEY, {})[conv ?? "-"] ?? {}).filter(([d]) => d !== draft).map(([, x]) => x);
  return xs.length ? xs.sort((a, b) => b.at - a.at)[0].id : null;
}
function rememberSaved(conv: string | null, draft: string | undefined, id: string, version: number) {
  if (!draft) return;
  const all = load<SavedMap>(PANELS_SAVED_KEY, {});
  const k = conv ?? "-";
  all[k] = { ...(all[k] ?? {}), [draft]: { id, version, at: Date.now() } };
  // keep the 60 most recent conversations
  const keep = Object.entries(all).sort((a, b) => Math.max(...Object.values(b[1]).map((x) => x.at)) - Math.max(...Object.values(a[1]).map((x) => x.at))).slice(0, 60);
  save(PANELS_SAVED_KEY, Object.fromEntries(keep));
}

export interface DraftOpts {
  /** The card fills the ASK canvas (else: inline in the answer, compact). */
  fill: boolean;
  open: (cmd: string) => void;
  /** The conversation the draft belongs to (saved drafts are remembered per conversation). */
  convId: () => string | null;
  /** The saved panel this draft edits (attached to the question), if any: offers "Save as new version". */
  base: string | null;
}

/** A build_panel draft: header (title, blocks, Save / Save as new version / Save as new, then Open as panel; Refresh)
 *  and the panel itself. */
export function draftCard(v: View, out: PanelOut, o: DraftOpts): HTMLElement {
  let cur: ResolveResult = out;
  let drawn: { el: HTMLElement; dispose(): void } | null = null;
  const fixedBase = o.base ?? out.panel?.id ?? null;
  const slot = el("div", { class: "aip-dslot" });
  const acts = el("span", { class: "aip-dacts" });
  const info = el("span", { class: "aio-n" });
  const err = el("span", { class: "down aip-derr" });
  const draw = () => {
    drawn?.dispose();
    drawn = panelView(v, cur, { open: o.open, compact: !o.fill });
    slot.replaceChildren(drawn.el);
    const nb = cur.spec?.blocks?.length ?? 0, ne = blockErrors(cur);
    info.textContent = `${nb} ${nb === 1 ? t("bloco", "block") : t("blocos", "blocks")}${ne ? ` · ${ne} ${t("com erro", "with errors")}` : ""}${cur.panel?.security ? ` · ${cur.panel.security}` : ""}`;
  };
  const doSave = async (id: string | null, btn: HTMLButtonElement) => {
    btn.disabled = true;
    err.textContent = "";
    try {
      const conv = o.convId();
      // the conversation it came from is kept on the panel (worker: conv_id, 16 hex)
      const r = await post<{ id: string; version: number }>("/api/aipanel", { spec: cur.spec, ...(id ? { id } : {}), ...(conv && /^[0-9a-f]{16}$/.test(conv) ? { conv_id: conv } : {}) });
      rememberSaved(o.convId(), out.draft, r.id, r.version);
      toast(id ? t(`Painel salvo (versão ${r.version})`, `Panel saved (version ${r.version})`) : t("Painel salvo", "Panel saved"));
      paintActs();
    } catch (e) {
      err.textContent = errMsg(e);
      btn.disabled = false;
    }
  };
  const refreshBtn = el("button", { class: "ibtn sm", title: t("Atualizar os dados do rascunho (sem chamar a IA)", "Refresh the draft's data (no AI call)"),
                                    "aria-label": t("Atualizar ($0)", "Refresh ($0)") }, icon("regen", "", 1.6)) as HTMLButtonElement;
  refreshBtn.onclick = async () => {
    refreshBtn.disabled = true;
    err.textContent = "";
    try {
      cur = await post<ResolveResult>("/api/aipanel/render", { spec: cur.spec, ...(cur.panel?.security ? { security: cur.panel.security } : {}) });
      draw();
    } catch (e) { err.textContent = errMsg(e); }
    finally { refreshBtn.disabled = false; }
  };
  function paintActs() {
    const saved = savedOf(o.convId(), out.draft);
    if (saved) {
      acts.replaceChildren(el("span", { class: "aip-saved" }, icon("check", "", 1.9), `${t("Salvo", "Saved")} · v${saved.version}`),
        el("button", { class: "ai-act-b", title: `AIP ${saved.id}`, onclick: () => o.open(`AIP ${saved.id}`) }, t("Abrir como painel", "Open as panel")));
      return;
    }
    const b = (label: string, title: string, id: string | null, primary = false) => {
      const x = el("button", { class: primary ? "btn sm primary" : "ai-act-b", title }, label) as HTMLButtonElement;
      x.onclick = () => doSave(id, x);
      return x;
    };
    const base = fixedBase ?? lastSavedIn(o.convId(), out.draft);
    acts.replaceChildren(...(base
      ? [b(t("Salvar como nova versão", "Save as new version"), t("Substitui o painel salvo (a versão anterior fica guardada)", "Replaces the saved panel (the previous version is kept)"), base, true),
         b(t("Salvar como novo", "Save as new"), t("Salva como outro painel", "Saves as another panel"), null)]
      : [b(t("Salvar", "Save"), t("Salva o painel na biblioteca (AIP); ele se atualiza sem chamar a IA", "Saves the panel to the library (AIP); it refreshes without any AI call"), null, true)]));
  }
  paintActs();
  draw();
  return el("div", { class: `aio-card aip-draft${o.fill ? " aio-fill" : ""}` },
    el("div", { class: "aio-h" }, icon("panel", "aip-dic", 1.6), el("b", { title: cur.panel?.title ?? "" }, cur.panel?.title || cur.spec?.title || t("Painel", "Panel")),
      el("span", { class: "pill aip-pill" }, t("rascunho", "draft")), info, el("span", { class: "tb-spacer" }), err, acts, cur.panel?.ai_redo_available ? el("button", { class: "btn sm", onclick: () => editInAsk({ kind: "panel", id: fixedBase, spec: cur.spec }) }, t("Refazer análise IA", "Redo AI Analysis")) : null, refreshBtn),
    slot);
}

// ------------------------------------------------------------------ AIP

interface LibItem { id: string; title: string; description?: string; blocks: number; version: number; updated: string; security?: string | null }

/** What AIP draws: a saved panel (AIP <id>) or a build_panel draft straight from its conversation
 *  (AIP DRAFT <conv> <draft>, docs/ai-screens.md §1: a workspace from ASK can hold a panel not saved yet). */
type PanelSrc = { kind: "saved"; id: string } | { kind: "draft"; conv: string; draft: string };
const HEX16 = /^[0-9a-f]{16}$/;

/** A draft whose conversation (or the draft itself) is gone: say so and offer the Library. */
function draftGone(v: View, msg: string) {
  v.subtitle(t("rascunho indisponível", "draft unavailable"));
  v.status({ source: "AIP", base: t("rascunho", "draft"), badge: "stale", badgeText: t("indisponível", "unavailable") });
  v.tool.replaceChildren(icon("panel", "aip-tic", 1.6), el("b", { class: "aip-tt" }, t("Rascunho de painel", "Panel draft")),
    el("span", { class: "pill aip-pill" }, t("rascunho", "draft")));
  v.body.replaceChildren(el("div", { class: "empty aip-empty" },
    el("div", {}, t("Este rascunho não está mais disponível: a conversa do ASK que o criou foi apagada.",
                    "This draft is no longer available: the ASK conversation that built it was deleted.")),
    msg ? el("div", { class: "aip-empty-t" }, msg) : null,
    el("div", { class: "ex" },
      el("button", { class: "btn sm", onclick: () => v.run("AIP") }, icon("history", "", 1.6), t("Abrir a biblioteca (AIP)", "Open the library (AIP)")),
      el("button", { class: "btn sm", onclick: () => openCommand("ASK") }, icon("spark", "", 1.5), t("Abrir o ASK", "Open ASK")))));
}

async function panelScreen(v: View, src: PanelSrc, sec: string | undefined) {
  loading(v, "AIP");
  const id = src.kind === "saved" ? src.id : null;
  if (src.kind === "draft" && (!HEX16.test(src.conv) || !HEX16.test(src.draft))) {
    return draftGone(v, t("Referência de rascunho inválida: use AIP DRAFT <conversa> <rascunho> (16 hex cada).", "Invalid draft reference: use AIP DRAFT <conversation> <draft> (16 hex each)."));
  }
  const q = sec ? `?sec=${encodeURIComponent(sec)}` : "";
  const url = src.kind === "saved" ? `/api/aipanel/${encodeURIComponent(src.id)}/data${q}` : `/api/aipanel/draft/${src.conv}/${src.draft}/data${q}`;
  let r: ResolveResult;
  try {
    r = await api<ResolveResult>(url, { signal: v.signal });
  } catch (e) {
    if (src.kind === "draft" && (e as ApiError)?.status === 404) return draftGone(v, "");
    return showError(v, e);
  }
  if (v.signal.aborted) return;
  let drawn: { el: HTMLElement; dispose(): void } | null = null;
  const status = () => {
    const ne = blockErrors(r);
    v.status({ source: "AIP", base: [src.kind === "draft" ? t("rascunho não salvo", "unsaved draft") : "", r.panel.version != null ? `v${r.panel.version}` : "",
                                     r.panel.resolved_at ? `${t("dados de", "data as of")} ${dateTime(r.panel.resolved_at)}` : ""].filter(Boolean).join(" · "),
               badge: ne ? "stale" : "fresh", badgeText: ne ? t(`${ne} bloco(s) com erro`, `${ne} block(s) with errors`) : t("atual", "fresh") });
  };
  const draw = () => {
    drawn?.dispose();
    drawn = panelView(v, r);
    v.body.replaceChildren(drawn.el);
    v.subtitle(r.panel.title || r.spec.title);
    status();
    const ex = firstExport(r);
    if (ex) v.setExport(ex);
  };
  const refresh = async () => {
    refreshBtn.disabled = true;
    try {
      r = await api<ResolveResult>(url, { signal: v.signal });
      draw();
    } catch (e) {
      if ((e as Error).name !== "AbortError") toast(errMsg(e), 5000);
    } finally { refreshBtn.disabled = false; }
  };
  const refreshBtn = el("button", { class: "btn sm", title: t("Atualizar os dados (sem chamar a IA)", "Refresh the data (no AI call)"), onclick: () => refresh() },
    icon("regen", "", 1.6), t("Atualizar ($0)", "Refresh ($0)")) as HTMLButtonElement;
  const secField = r.spec.security
    ? el("input", { class: "field sm aip-sec", value: r.panel.security ?? r.spec.security, maxlength: "24", spellcheck: "false",
                    "aria-label": t("Ativo do painel", "Panel security"), title: t("Ativo do painel: Enter abre o painel para este ativo", "Panel security: Enter opens the panel for this security") }) as HTMLInputElement
    : null;
  secField?.addEventListener("keydown", (e) => {
    if (e.key !== "Enter") return;
    const s = secField.value.trim().toUpperCase();
    if (!s || s === (r.panel.security ?? "")) return;
    v.retail([...(src.kind === "saved" ? [src.id] : ["DRAFT", src.conv, src.draft]), ...s.split(/\s+/)]);
  });
  // A draft: a "draft" badge and Save (POST /api/aipanel with the conversation), after which the panel re-runs itself
  // as AIP <id> in place, so the workspace holds the saved panel; the ASK draft card shows "Saved" (same saved map).
  // A draft already saved from ASK offers its saved panel instead.
  const draftActs: (HTMLElement | null)[] = [];
  if (src.kind === "draft") {
    const asSaved = (savedId: string) => v.retail([savedId, ...(sec ? [sec] : [])]);
    const err = el("span", { class: "down aip-derr" });
    const prior = savedOf(src.conv, src.draft);
    const saveBtn = el("button", { class: "btn sm primary", title: t("Salva o painel na biblioteca (AIP); ele passa a se atualizar sem chamar a IA", "Saves the panel to the library (AIP); it then refreshes without any AI call") },
      t("Salvar", "Save")) as HTMLButtonElement;
    saveBtn.onclick = async () => {
      saveBtn.disabled = true;
      err.textContent = "";
      try {
        const res = await post<{ id: string; version: number }>("/api/aipanel", { spec: r.spec, conv_id: src.conv });
        rememberSaved(src.conv, src.draft, res.id, res.version);
        toast(t("Painel salvo", "Panel saved"));
        asSaved(res.id);
      } catch (e) {
        err.textContent = errMsg(e);
        saveBtn.disabled = false;
      }
    };
    draftActs.push(el("span", { class: "pill aip-pill", title: t("Rascunho do ASK, ainda não salvo", "ASK draft, not saved yet") }, t("rascunho", "draft")), err,
      prior ? el("button", { class: "btn sm", title: `AIP ${prior.id}`, onclick: () => asSaved(prior.id) }, icon("check", "", 1.9), `${t("Salvo", "Saved")} · v${prior.version} — ${t("abrir", "open")}`)
            : saveBtn);
  }
  fill(v.tool,
    icon("panel", "aip-tic", 1.6), el("b", { class: "aip-tt", title: r.spec.description ?? "" }, r.panel.title || r.spec.title),
    ...draftActs,
    secField ? el("span", { class: "tb-gap" }) : null, secField,
    el("span", { class: "tb-spacer" }),
    refreshBtn,
    r.panel.ai_redo_available ? el("button", { class: "btn sm", onclick: () => editInAsk({ kind: "panel", id: r.panel.id ?? id, spec: r.spec }) }, t("Refazer análise IA", "Redo AI Analysis")) : null,
    id ? el("details", { class: "aip-versions", ontoggle: async (e: Event) => {
      const details = e.currentTarget as HTMLDetailsElement; if (!details.open) return;
      const list = details.querySelector(".aip-version-list") as HTMLElement;
      list.replaceChildren(el("div", {}, t("Carregando...", "Loading...")));
      try {
        const result = await api<{ items: { version: number; saved: string }[] }>(`/api/aipanel/${encodeURIComponent(id)}/versions`, { signal: v.signal });
        list.replaceChildren(...(result.items.length ? result.items.map(item => el("div", { class: "aip-version-row" }, el("span", {}, `v${item.version} · ${dateTime(item.saved)}`), el("button", { class: "btn sm", onclick: async () => {
          try { await post(`/api/aipanel/${encodeURIComponent(id)}/restore`, { version: item.version }); details.open = false; await refresh(); toast(t("Versão restaurada", "Version restored")); } catch (err) { toast(errMsg(err), 5000); }
        } }, t("Restaurar", "Restore")))) : [el("div", {}, t("Sem versões anteriores", "No previous versions"))]));
      } catch (err) { list.replaceChildren(el("div", { class: "down" }, errMsg(err))); }
    } }, el("summary", { class: "btn sm" }, t("Versões", "Versions")), el("div", { class: "card aip-version-list" })) : null,
    el("button", { class: "btn sm", title: t("Abre o ASK com este painel anexado: descreva a mudança e envie", "Opens ASK with this panel attached: describe the change and send"),
                   onclick: () => editInAsk({ kind: "panel", id: r.panel.id ?? id, spec: r.spec }) }, icon("spark", "", 1.5), t("Editar com ASK", "Edit with ASK")),
    el("button", { class: "ibtn", title: t("Biblioteca de painéis (AIP)", "Panel library (AIP)"), "aria-label": t("Biblioteca", "Library"), onclick: () => v.run("AIP") }, icon("history", "", 1.6)));
  draw();
}

async function library(v: View) {
  loading(v, "AIP");
  let items: LibItem[];
  try {
    items = (await api<{ items: LibItem[] }>("/api/aipanel", { signal: v.signal })).items ?? [];
  } catch (e) {
    return showError(v, e);
  }
  if (v.signal.aborted) return;
  v.subtitle(t("biblioteca", "library"));
  v.status({ source: "AIP", base: `${items.length} ${items.length === 1 ? t("painel", "panel") : t("painéis", "panels")}`, badge: "fresh", badgeText: t("local", "local") });
  const askBtn = (label: string) => el("button", { class: "btn sm", title: t("Abre o ASK: peça, por exemplo, “monte um painel com as margens da PETR4, os proventos e a curva do Brent”",
                                                                            "Opens ASK: ask, for example, “build me a panel with PETR4's margins, its dividends and the Brent curve”"),
                                                   onclick: () => openCommand("ASK") }, icon("spark", "", 1.5), label);
  v.tool.replaceChildren(icon("panel", "aip-tic", 1.6), el("b", { class: "aip-tt" }, t("Painéis de IA", "AI panels")), el("span", { class: "tb-spacer" }),
    askBtn(t("Criar com ASK", "Create with ASK")));
  if (!items.length) {
    v.body.replaceChildren(el("div", { class: "empty aip-empty" },
      el("div", {}, t("Nenhum painel salvo ainda.", "No saved panels yet.")),
      el("div", { class: "aip-empty-t" }, t("Peça ao ASK para montar um painel — por exemplo, “monte um painel com as margens da PETR4, os proventos e a curva do Brent”. O rascunho aparece na conversa; Salvar o traz para cá, e ele se atualiza sem chamar a IA.",
                                             "Ask ASK to build a panel — for example, “build me a panel with PETR4's margins, its dividends and the Brent curve”. The draft shows in the thread; Save brings it here, and it refreshes without any AI call.")),
      el("div", { class: "ex" }, askBtn(t("Abrir o ASK", "Open ASK")))));
    return;
  }
  const fetchSpec = async (id: string) => (await api<{ spec: PanelSpec }>(`/api/aipanel/${encodeURIComponent(id)}`, { signal: v.signal })).spec;
  const act = (ic: Parameters<typeof icon>[0], title: string, run: (e: Event) => void, cls = "") =>
    el("button", { class: `ibtn sm ${cls}`.trim(), title, "aria-label": title, onclick: (e: Event) => { e.stopPropagation(); run(e); } }, icon(ic, "", 1.6));
  const row = (it: LibItem): HTMLElement => {
    const titleCell = el("td", { class: "aip-lt" }, el("span", { title: it.title }, applySec(it.title, it.security)));
    const rename = () => {
      const inp = el("input", { class: "field sm", value: it.title, maxlength: "80", "aria-label": t("Novo título", "New title") }) as HTMLInputElement;
      const done = async (ok: boolean) => {
        const title = inp.value.trim();
        if (!ok || !title || title === it.title) return titleCell.replaceChildren(el("span", { title: it.title }, applySec(it.title, it.security)));
        inp.disabled = true;
        try {
          const spec = await fetchSpec(it.id);
          const res = await post<{ id: string; version: number }>("/api/aipanel", { spec: { ...spec, title }, id: it.id });
          Object.assign(it, { title, version: res.version, updated: new Date().toISOString() });
          tr.replaceWith(row(it));
        } catch (e) { toast(errMsg(e), 5000); inp.disabled = false; inp.focus(); }
      };
      inp.addEventListener("keydown", (e) => { e.stopPropagation(); if (e.key === "Enter") done(true); else if (e.key === "Escape") done(false); });
      inp.addEventListener("click", (e) => e.stopPropagation());
      inp.addEventListener("blur", () => { if (!inp.disabled) done(false); });
      titleCell.replaceChildren(inp);
      inp.focus();
      inp.select();
    };
    const tr = el("tr", { class: "aip-lrow", tabindex: "0", title: `AIP ${it.id}`, onclick: () => v.run(`AIP ${it.id}`),
                          onkeydown: (e: KeyboardEvent) => { if (e.key === "Enter" && e.target === tr) v.run(`AIP ${it.id}`); } },
      titleCell,
      el("td", { class: "lbl aip-ld" }, el("span", { title: it.description ?? "" }, it.description ?? "")),
      el("td", { class: "n" }, String(it.blocks ?? "")),
      el("td", {}, it.security ?? ""),
      el("td", { class: "lbl" }, it.updated ? dateTime(it.updated) : ""),
      el("td", { class: "n" }, it.version != null ? `v${it.version}` : ""),
      el("td", { class: "aip-lacts" },
        act("edit", t("Renomear", "Rename"), rename),
        act("spark", t("Editar com ASK", "Edit with ASK"), async () => {
          try { editInAsk({ kind: "panel", id: it.id, spec: await fetchSpec(it.id) }); } catch (e) { toast(errMsg(e), 5000); }
        }),
        act("trash", t("Apagar", "Delete"), async () => {
          if (!confirm(t(`Apagar o painel “${it.title}”? As versões anteriores também são apagadas.`, `Delete the panel “${it.title}”? Its earlier versions are deleted too.`))) return;
          try {
            await post(`/api/aipanel/${encodeURIComponent(it.id)}/delete`, {});
            items = items.filter((x) => x.id !== it.id);
            if (!items.length) return library(v);
            tr.remove();
            v.status({ source: "AIP", base: `${items.length} ${items.length === 1 ? t("painel", "panel") : t("painéis", "panels")}`, badge: "fresh", badgeText: t("local", "local") });
          } catch (e) { toast(errMsg(e), 5000); }
        }, "aip-del")));
    return tr;
  };
  const th = (label: string, cls = "") => el("th", { class: cls }, label);
  v.body.replaceChildren(el("div", { class: "aip-lib" },
    el("table", { class: "grid aip-ltbl" },
      el("thead", {}, el("tr", {}, th(t("Título", "Title")), th(t("Descrição", "Description")), th(t("Blocos", "Blocks"), "n"),
        th(t("Ativo", "Security")), th(t("Atualizado", "Updated")), th(t("Versão", "Version"), "n"), th(""))),
      el("tbody", {}, ...items.map(row)))));
  v.setExport(() => ({ name: "ai_panels", header: ["id", "title", "description", "blocks", "security", "updated", "version"],
                       rows: items.map((x) => [x.id, x.title, x.description ?? "", x.blocks, x.security ?? "", x.updated, x.version]) }));
}

register({
  name: "AIP",
  title: ["Painéis de IA", "AI panels"],
  usage: "AIP · AIP <id> [ativo] · AIP DRAFT <conversa> <rascunho>",
  help: [
    "Painéis montados pelo ASK a partir de uma especificação (blocos de KPI, gráfico, tabela, texto e funções do terminal), com os dados do próprio terminal. AIP sozinho abre a biblioteca dos painéis salvos (abrir, renomear, apagar, editar com ASK); AIP <id> abre um painel, e AIP <id> VALE3 o abre para outro ativo quando o painel tem um ativo. Atualizar relê os dados sem chamar a IA; Editar com ASK abre o ASK com o painel anexado — descreva a mudança (“troque o gráfico por barras”) e salve o novo rascunho como nova versão. Para criar um, peça ao ASK: “monte um painel com…”. Dados pessoais só aparecem com a permissão da carteira (ASK → Ajustes). AIP DRAFT <conversa> <rascunho> mostra um rascunho ainda não salvo direto da conversa do ASK (é o que os workspaces montados pelo ASK usam), com Salvar: salvo, o painel vira AIP <id> no mesmo lugar.",
    "Panels ASK builds from a spec (KPI, chart, table, text and terminal-function blocks), with the terminal's own data. AIP alone opens the library of saved panels (open, rename, delete, edit with ASK); AIP <id> opens a panel, and AIP <id> VALE3 opens it for another security when the panel has one. Refresh re-reads the data without any AI call; Edit with ASK opens ASK with the panel attached — describe the change (“make the chart a bar chart”) and save the new draft as a new version. To create one, ask ASK: “build me a panel with…”. Personal data shows only with portfolio access allowed (ASK → Settings). AIP DRAFT <conversation> <draft> shows a draft not saved yet straight from its ASK conversation (what workspaces built by ASK use), with Save: once saved, the panel becomes AIP <id> in place.",
  ],
  async render(v) {
    const [rawId, ...rest] = v.ctx.tails;
    if (!rawId) return library(v);
    // AIP DRAFT <conv> <draft> [SEC]: a draft straight from its conversation (a workspace built by ASK)
    if (rawId.toUpperCase() === "DRAFT") {
      const [conv = "", draft = "", ...more] = rest;
      let dsec: string | undefined;
      if (more.length) [dsec] = withMarket(more[0], more[1]);
      return panelScreen(v, { kind: "draft", conv: conv.toLowerCase(), draft: draft.toLowerCase() }, dsec);
    }
    const id = rawId.toLowerCase();
    let sec: string | undefined;
    if (rest.length) [sec] = withMarket(rest[0], rest[1]);
    return panelScreen(v, { kind: "saved", id }, sec);
  },
});
