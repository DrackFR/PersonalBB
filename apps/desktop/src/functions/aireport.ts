// Research reports (AF-5.2, docs/ai-reports.md §3): RPT.
//  * RPT — the library of stored reports (open, delete) and a "New report" row (security → quote).
//  * RPT <TICKER> — the quote: the sections that will be written, the models, the cost ceiling; Start runs the report.
//  * While it runs: the agents with their status and current data call, the spend against the ceiling, Stop; each
//    section appears in the document as it finishes. On `done` the panel re-runs itself as RPT <id>.
//  * RPT <id> (16 hex) — a stored report: section navigation at the left, the document at the right (md() with
//    citation chips, the aichart.ts cards), a header with status, date, cost and models, and the Sources at the end.
// Everything from the worker or the model is untrusted text: el() text nodes and md() only.
import "./aireport.css";
import "./ai.css";
import { api, apiStream, post, type ApiError } from "../api";
import { register, withMarket } from "../command";
import { dateTime, num, t } from "../format";
import { load, save, settings } from "../state";
import type { Badge, View } from "../types";
import { el, fill, loading, showError, toast } from "../ui";
import { consentLine, icon, isConsentError, md, needsConsent, shortDate, toolInfo, toolLabel, type MdTool } from "./ai";
import { outputCard, tableExportOf, type OutSpec, type TableSpec } from "./aichart";
import { openCommand } from "./embed";

// ------------------------------------------------------------------ shapes (contract §1–2)

type RStatus = "running" | "done" | "partial" | "failed";
type SStatus = "queued" | "working" | "done" | "failed" | "skipped";
interface RTool extends MdTool { section?: string }
interface Section {
  id: string; title: string; agent: string; status: SStatus;
  markdown?: string; outputs?: OutSpec[]; cost?: number; ms?: number; error?: string;
}
interface Report {
  id: string; v?: number; title: string; security: string; lang?: string; status: RStatus;
  created?: string; updated?: string; cost?: number; ceiling?: number; models?: Record<string, string>;
  note?: string; sections: Section[]; tools: RTool[];
}
interface Quote {
  security: string; title: string; sections: { id: string; title: string; agent: string }[]; calls?: number;
  worst_usd?: number; worst_uncapped_usd?: number; typical_usd?: number; ceiling_usd?: number; models?: Record<string, string>;
  options?: RunOptions; choices?: Choices; all_sections?: { id: string; title: string; agent: string }[];
}
/** RQ-1: what this report runs with (the quote screen's controls; defaults from ASK → Settings). */
interface RunOptions {
  ceiling_usd: number; specialist: string; specialist_effort: string; synthesis: string; summary_effort: string;
  sections: string[]; web?: boolean;
}
interface Choices {
  models: { id: string; label: string; input_usd: number; output_usd: number }[]; efforts: string[];
  ceiling_min: number; ceiling_max: number; defaults: RunOptions; sections: { id: string; title: string }[];
  web_uses?: number; web_search_usd?: number;
}
const OPT_KEY = "pbb.rpt.options";
/** The section a row of the plan is switched by ("debate" = bull + bear; the summary always runs). */
const optOf = (id: string) => (id === "bull" || id === "bear" ? "debate" : id === "summary" ? null : id);
const EFFORT_LABEL: Record<string, [string, string]> = {
  low: ["baixo", "low"], medium: ["médio", "medium"], high: ["alto", "high"], xhigh: ["muito alto", "extra high"], max: ["máximo", "max"],
};
interface LibItem { id: string; title: string; security: string; status: RStatus; created?: string; updated?: string; cost?: number; sections?: number }

/** A stored report's id: exactly 16 hex characters (no ticker looks like that); anything else is a security. */
const HEX16 = /^[0-9a-f]{16}$/i;
const errMsg = (e: unknown) => String((e as Error)?.message ?? e);
const usd = (x: number | null | undefined) => (x == null || !Number.isFinite(x) ? "—" : `US$ ${num(x, 2)}`);
const secs = (ms: number) => `${num(ms / 1000, ms < 10_000 ? 1 : 0)} s`;
const lang = () => (settings.lang === "en" ? "en" : "pt");

const STATUS: Record<RStatus, { cls: string; badge: Badge; label: () => string }> = {
  running: { cls: "info", badge: "stale", label: () => t("em andamento", "running") },
  done: { cls: "ok", badge: "fresh", label: () => t("concluído", "done") },
  partial: { cls: "warn", badge: "stale", label: () => t("parcial", "partial") },
  failed: { cls: "error", badge: "error", label: () => t("falhou", "failed") },
};
const stOf = (s: string | undefined) => STATUS[(s as RStatus) in STATUS ? (s as RStatus) : "partial"];
const statusBadge = (s: string | undefined, title = "") => el("span", { class: `badge ${stOf(s).cls} rpt-badge`, title }, stOf(s).label());

const SEC_STATUS: Record<SStatus, { dot: string; label: () => string }> = {
  queued: { dot: "dot", label: () => t("na fila", "queued") },
  working: { dot: "dot info ai-live", label: () => t("trabalhando", "working") },
  done: { dot: "dot ok", label: () => t("pronta", "done") },
  failed: { dot: "dot bad", label: () => t("falhou", "failed") },
  skipped: { dot: "dot rpt-dot-skip", label: () => t("pulada", "skipped") },
};
const secSt = (s: string | undefined) => SEC_STATUS[(s as SStatus) in SEC_STATUS ? (s as SStatus) : "queued"];

function modelsText(m: Record<string, string> | undefined): string {
  const name: Record<string, () => string> = { specialist: () => t("especialistas", "specialists"), synthesis: () => t("síntese", "synthesis") };
  return Object.entries(m ?? {}).filter(([, x]) => x).map(([k, x]) => `${name[k]?.() ?? k}: ${x}`).join(" · ");
}

/** What a data call is about, short ("fin WEGE3"), for the live line and the Sources table. */
function callWhat(x: MdTool): string {
  if (x.name === "web_search") return `${t("busca na web", "web search")}: ${String(x.input?.query ?? "")}`;
  const info = toolInfo(x);
  return info.what === "SQL" || !info.what ? info.id : `${info.what} ${info.id}`.trim();
}

const libraryBtn = (v: View) => el("button", { class: "ibtn", title: t("Biblioteca de relatórios (RPT)", "Report library (RPT)"), "aria-label": t("Biblioteca", "Library"),
                                               onclick: () => v.retail([]) }, icon("history", "", 1.6));
const toolHead = (v: View, title: string, ...right: (Node | null)[]) =>
  fill(v.tool, icon("report", "rpt-tic", 1.6), el("b", { class: "rpt-tt", title }, title), el("span", { class: "tb-spacer" }), ...right);

// ------------------------------------------------------------------ sections and sources (shared by the run and the report)

interface DocCtx { tools: () => RTool[]; goSource: (n: number) => void; allowPortfolio: () => boolean; final: boolean }

function sectionEl(v: View, s: Section, c: DocCtx): HTMLElement {
  const meta = [s.cost != null ? usd(s.cost) : "", s.ms != null ? secs(s.ms) : ""].filter(Boolean).join(" · ");
  const st = (s.status in SEC_STATUS ? s.status : "queued") as SStatus;
  const reason = st === "failed" ? `${t("Esta seção falhou", "This section failed")}${s.error ? `: ${s.error}` : "."}`
    : st === "skipped" ? (s.error ? `${t("Pulada", "Skipped")}: ${s.error}` : t("Pulada: o teto do relatório foi atingido antes de ela começar.", "Skipped: the report's ceiling was reached before it started."))
    : (st === "queued" || st === "working") && c.final ? t("Não escrita: o relatório parou antes de esta seção terminar.", "Not written: the report stopped before this section finished.")
    : "";
  const text = String(s.markdown ?? "").trim();
  const outs = (s.outputs ?? []).filter((o) => o && (o.kind === "chart" || o.kind === "table")).slice(0, 3);
  return el("section", { class: `rpt-sec rpt-sec-${st}`, "data-sec": s.id },
    el("div", { class: "rpt-sec-h" },
      el("h2", { class: "rpt-sec-t" }, s.title || s.id),
      el("span", { class: "rpt-agent" }, s.agent ?? ""),
      el("span", { class: "tb-spacer" }),
      meta ? el("span", { class: "rpt-sec-m" }, meta) : null),
    reason ? el("div", { class: `note${st === "failed" ? " warn" : ""} rpt-why`, role: "note" }, reason) : null,
    text ? md(text, { tools: c.tools(), onTool: c.goSource, final: c.final }) : null,
    outs.length ? el("div", { class: "rpt-outs" }, ...outs.map((o) => outputCard(v, o, { open: (cmd) => openCommand(cmd), allowPortfolio: c.allowPortfolio, onSource: c.goSource }))) : null,
    !text && !reason && st === "done" ? el("div", { class: "rpt-none" }, t("Sem texto.", "No text.")) : null);
}

/** Every data call of the report, grouped by the section that made it (plan order), numbered like the chips. */
function sourcesEl(sections: Section[], tools: RTool[]): HTMLElement {
  const order = sections.map((s) => s.id);
  const groups = new Map<string, RTool[]>();
  for (const x of [...tools].sort((a, b) => (a.n ?? 0) - (b.n ?? 0))) {
    const k = x.section && order.includes(x.section) ? x.section : "";
    groups.set(k, [...(groups.get(k) ?? []), x]);
  }
  const keys = [...order.filter((k) => groups.has(k)), ...(groups.has("") ? [""] : [])];
  const title = (k: string) => (k ? sections.find((s) => s.id === k)?.title ?? k : t("Outras", "Other"));
  const rows = keys.flatMap((k) => [
    el("tr", { class: "rpt-src-g" }, el("td", { colspan: "5" }, title(k), el("span", { class: "rpt-src-gn" }, ` · ${groups.get(k)!.length}`))),
    ...groups.get(k)!.map((x) => el("tr", { class: x.ok === false ? "rpt-src-x" : "", "data-n": x.n ?? "", title: x.name === "web_search" ? callWhat(x) : toolLabel(x) },
      el("td", { class: "rpt-src-n" }, el("span", { class: `ai-sc ai-sc-static${x.ok === false ? " ai-sc-x" : ""}` }, x.n != null ? String(x.n) : "·")),
      el("td", { class: "lbl rpt-src-s" }, x.source || (x.ok ? t("fonte n/d", "source n/a") : "")),
      el("td", { class: "rpt-src-w" }, callWhat(x)),
      el("td", { class: "lbl rpt-src-d" }, shortDate(x.asof)),
      el("td", { class: x.ok === false ? "down rpt-src-e" : "lbl rpt-src-e" }, x.ok === false ? x.error || t("falhou", "failed") : ""))),
  ]);
  return el("section", { class: "rpt-sec rpt-sources", "data-sec": "__sources" },
    el("div", { class: "rpt-sec-h" }, el("h2", { class: "rpt-sec-t" }, t("Fontes", "Sources")),
      el("span", { class: "rpt-agent" }, `${tools.length} ${tools.length === 1 ? t("consulta", "data call") : t("consultas", "data calls")}`)),
    tools.length
      ? el("table", { class: "grid rpt-src" },
          el("thead", {}, el("tr", {}, el("th", {}, "#"), el("th", {}, t("Fonte", "Source")), el("th", {}, t("Consulta", "Call")),
                                    el("th", {}, t("Data", "As of")), el("th", {}, ""))),
          el("tbody", {}, ...rows))
      : el("div", { class: "rpt-none" }, t("Nenhuma consulta de dados.", "No data calls.")));
}

/** Scroll a row of the Sources table into view and flash it. */
function flashSource(root: HTMLElement, scroller: HTMLElement, n: number) {
  const row = root.querySelector(`.rpt-src tr[data-n="${n}"]`) as HTMLElement | null;
  if (!row) return toast(t(`Consulta T${n} não encontrada nas fontes`, `Call T${n} not found in the sources`));
  const top = row.getBoundingClientRect().top - scroller.getBoundingClientRect().top + scroller.scrollTop;
  scroller.scrollTo({ top: Math.max(0, top - scroller.clientHeight / 3), behavior: "smooth" });
  row.classList.remove("rpt-flash");
  void row.offsetWidth;
  row.classList.add("rpt-flash");
  setTimeout(() => row.classList.remove("rpt-flash"), 1600);
}

/** Reading order: the summary first, then the plan order. */
const readingOrder = (xs: Section[]) => [...xs.filter((s) => s.id === "summary"), ...xs.filter((s) => s.id !== "summary")];

let aiSt: any = null;
const loadStatus = (signal: AbortSignal) => api("/api/ai/status", { signal }).then((s) => (aiSt = s)).catch(() => aiSt);

// ------------------------------------------------------------------ RPT <id>: a stored report

async function reportScreen(v: View, id: string) {
  loading(v, "RPT");
  let r: Report;
  try {
    [r] = await Promise.all([api<Report>(`/api/ai/report/${encodeURIComponent(id)}`, { signal: v.signal }), loadStatus(v.signal)]);
  } catch (e) {
    if (v.signal.aborted) return;
    if ((e as ApiError)?.status === 404) {
      toolHead(v, t("Relatório de pesquisa", "Research report"), libraryBtn(v));
      v.subtitle(t("não encontrado", "not found"));
      v.body.replaceChildren(el("div", { class: "empty" },
        el("div", {}, t("Este relatório não existe mais (a biblioteca guarda os 100 mais recentes).", "This report no longer exists (the library keeps the 100 most recent).")),
        el("div", { class: "ex" }, el("button", { class: "btn sm", onclick: () => v.retail([]) }, icon("history", "", 1.6), t("Abrir a biblioteca", "Open the library")))));
      return;
    }
    return showError(v, e);
  }
  if (v.signal.aborted) return;
  r.sections ??= [];
  r.tools ??= [];
  const sections = readingOrder(r.sections);
  const sec = r.security ?? "";

  toolHead(v, r.title || sec,
    sec ? el("button", { class: "btn sm", title: t(`Mostra o orçamento de um relatório novo de ${sec}`, `Shows the quote for a new ${sec} report`), onclick: () => v.retail(sec.split(/\s+/)) },
      icon("regen", "", 1.6), t(`Novo relatório de ${sec}`, `New report for ${sec}`)) : null,
    libraryBtn(v));
  v.subtitle(sec);
  v.status({ source: "RPT", base: [r.created ? dateTime(r.created) : "", r.cost != null ? usd(r.cost) : ""].filter(Boolean).join(" · "),
             badge: stOf(r.status).badge, badgeText: stOf(r.status).label() });

  const scroller = el("div", { class: "rpt-scroll" });
  const root = el("div", { class: "rpt rpt-view" });
  const c: DocCtx = { tools: () => r.tools, goSource: (n) => flashSource(root, scroller, n), allowPortfolio: () => !!aiSt?.settings?.allow_portfolio, final: r.status !== "running" };

  const meta = [r.created ? dateTime(r.created) : "",
                r.cost != null ? `${usd(r.cost)}${r.ceiling != null ? ` ${t("de", "of")} ${usd(r.ceiling)} (${t("teto", "ceiling")})` : ""}` : "",
                modelsText(r.models)].filter(Boolean);
  const head = el("header", { class: "rpt-head" },
    el("h1", { class: "rpt-title" }, r.title || sec),
    el("div", { class: "rpt-meta" }, statusBadge(r.status), ...meta.map((m) => el("span", {}, m))),
    r.note && r.status !== "done" ? el("div", { class: `note${r.status === "failed" ? " warn" : ""} rpt-note`, role: "note" }, r.note) : null,
    r.status === "running"
      ? el("div", { class: "note info rpt-note", role: "status" },
          t("Este relatório ainda está sendo escrito (em outro painel). Atualize para ver as seções terminadas até agora.",
            "This report is still being written (in another panel). Refresh to see the sections finished so far."), " ",
          el("button", { class: "btn sm", onclick: () => reportScreen(v, id) }, t("Atualizar", "Refresh")))
      : null,
    el("div", { class: "rpt-disc" }, t("Escrito por IA a partir dos dados do terminal; não é recomendação de investimento. Confira as fontes.",
                                       "Written by AI from the terminal's data; not investment advice. Check the sources.")));
  const doc = el("div", { class: "rpt-doc" }, head, ...sections.map((s) => sectionEl(v, s, c)), sourcesEl(r.sections, r.tools));
  scroller.append(doc);

  // navigation: click scrolls; the section at the top of the document is marked while scrolling
  const navItems = [...sections.map((s) => ({ id: s.id, title: s.title || s.id, dot: secSt(s.status).dot, tip: `${s.agent ?? ""} · ${secSt(s.status).label()}` })),
                    { id: "__sources", title: t("Fontes", "Sources"), dot: "", tip: `${r.tools.length}` }];
  const nav = el("nav", { class: "rpt-nav", "aria-label": t("Seções", "Sections") },
    el("div", { class: "cap rpt-nav-h" }, t("Seções", "Sections")),
    ...navItems.map((x) => el("button", { class: "rpt-nav-i", type: "button", "data-sec": x.id, title: x.tip,
                                          onclick: () => goTo(x.id) },
      x.dot ? el("i", { class: x.dot.replace(" ai-live", "") }) : el("i", { class: "rpt-nav-sp" }), el("span", {}, x.title))));
  const sectionEls = () => [...doc.querySelectorAll<HTMLElement>(".rpt-sec")];
  const offsetOf = (e: HTMLElement) => e.getBoundingClientRect().top - scroller.getBoundingClientRect().top + scroller.scrollTop;
  function goTo(secId: string) {
    const e = doc.querySelector<HTMLElement>(`.rpt-sec[data-sec="${CSS.escape(secId)}"]`);
    if (e) scroller.scrollTo({ top: Math.max(0, offsetOf(e) - 6), behavior: "smooth" });
  }
  let cur = "";
  const spy = () => {
    const xs = sectionEls();
    if (!xs.length) return;
    const atEnd = scroller.scrollTop + scroller.clientHeight >= scroller.scrollHeight - 4;
    let on = xs[0].dataset.sec ?? "";
    if (atEnd) on = xs[xs.length - 1].dataset.sec ?? on;
    else for (const e of xs) if (offsetOf(e) <= scroller.scrollTop + 40) on = e.dataset.sec ?? on;
    if (on === cur) return;
    cur = on;
    nav.querySelectorAll<HTMLElement>(".rpt-nav-i").forEach((b) => {
      const yes = b.dataset.sec === on;
      b.classList.toggle("on", yes);
      if (yes) b.setAttribute("aria-current", "true"); else b.removeAttribute("aria-current");
      // narrow: the strip scrolls sideways to keep the current item in view (never the document)
      if (yes && nav.scrollWidth > nav.clientWidth + 2) {
        const l = b.offsetLeft - nav.offsetLeft, rr = l + b.offsetWidth;
        if (l < nav.scrollLeft || rr > nav.scrollLeft + nav.clientWidth) nav.scrollLeft = Math.max(0, l - 16);
      }
    });
  };
  let raf = 0;
  scroller.addEventListener("scroll", () => { if (!raf) raf = requestAnimationFrame(() => { raf = 0; spy(); }); }, { passive: true });
  root.append(el("div", { class: "rpt-main" }, nav, scroller));
  v.body.replaceChildren(root);
  requestAnimationFrame(spy);

  // export: the first table of the report (sections in reading order)
  const firstTable = sections.flatMap((s) => s.outputs ?? []).find((o) => o?.kind === "table") as (OutSpec & TableSpec) | undefined;
  if (firstTable) v.setExport(() => tableExportOf(firstTable));
}

// ------------------------------------------------------------------ RPT <TICKER>: the quote, then the run

async function quoteScreen(v: View, sec: string) {
  loading(v, "RPT");
  toolHead(v, `${t("Relatório de pesquisa", "Research report")} · ${sec}`, libraryBtn(v));
  v.subtitle(sec);
  const saved = load<Partial<RunOptions> | null>(OPT_KEY, null);
  const ask = (options?: Partial<RunOptions> | null) =>
    post<Quote>("/api/ai/report/quote", { security: sec, lang: lang(), ...(options ? { options } : {}) }, {}, { signal: v.signal });
  let q: Quote;
  try {
    // Choices remembered from an earlier report; when they no longer fit (a model left the table) the defaults.
    [q] = await Promise.all([ask(saved).catch((e) => (saved && !isConsentError(e) && !v.signal.aborted ? ask(null) : Promise.reject(e))),
                             loadStatus(v.signal)]);
  } catch (e) {
    if (v.signal.aborted) return;
    if (isConsentError(e)) return void v.body.replaceChildren(el("div", { class: "rpt-q-wrap" }, consentLine()));
    v.body.replaceChildren(el("div", { class: "empty" },
      el("div", {}, t(`Não foi possível orçar um relatório de ${sec}.`, `Could not quote a report for ${sec}.`)),
      el("div", { class: "rpt-empty-t down" }, errMsg(e)),
      el("div", { class: "ex" }, el("button", { class: "btn sm", onclick: () => v.retail([]) }, icon("history", "", 1.6), t("Abrir a biblioteca", "Open the library")))));
    return;
  }
  if (v.signal.aborted) return;
  v.status({ source: "RPT", base: t("orçamento · nada foi gasto", "quote · nothing spent"), badge: "manual", badgeText: t("orçamento", "quote") });
  const ch = q.choices;
  // Every section of the plan, so a switched-off row can be switched back on (the quote lists only the chosen ones).
  const allRows = (q.all_sections ?? q.sections).slice();
  const blocked = needsConsent(aiSt);
  const err = el("div", { class: "rpt-q-err", role: "status" });
  const start = el("button", { class: "btn primary rpt-start", disabled: blocked }, icon("spark", "", 1.5), t("Iniciar", "Start")) as HTMLButtonElement;
  const cancel = el("button", { class: "btn", onclick: () => v.retail([]) }, t("Cancelar", "Cancel")) as HTMLButtonElement;
  const head = el("span", { class: "rpt-q-n" });
  const cost = el("div", { class: "rpt-q-cost" });
  const opts: RunOptions | null = q.options ? { ...q.options, sections: [...q.options.sections] } : null;

  // The plan with a switch per optional section (bull and bear share one).
  const rowsBody = el("tbody");
  const boxes = new Map<string, HTMLInputElement[]>();
  const sectionRows = () => {
    if (!opts) return (q.sections ?? []).map((s) => el("tr", {}, el("td", {}, s.title || s.id), el("td", { class: "lbl" }, s.agent ?? "")));
    return allRows.map((s) => {
      const k = optOf(s.id);
      const on = k == null || opts.sections.includes(k);
      const box = el("input", { type: "checkbox", checked: on, disabled: k == null,
                                title: k == null ? t("O resumo sempre é escrito", "The summary is always written")
                                  : k === "debate" ? t("Otimista e pessimista vão juntos", "Bull and bear go together") : "",
                                "aria-label": s.title }) as HTMLInputElement;
      if (k) {
        boxes.set(k, [...(boxes.get(k) ?? []), box]);
        box.onchange = () => {
          const want = box.checked;
          for (const b of boxes.get(k) ?? []) b.checked = want;
          opts.sections = want ? [...new Set([...opts.sections, k])] : opts.sections.filter((x) => x !== k);
          changed();
        };
      }
      return el("tr", { class: on ? "" : "rpt-q-off" },
        el("td", { class: "rpt-q-ck" }, box), el("td", {}, s.title || s.id), el("td", { class: "lbl" }, s.agent ?? ""));
    });
  };
  fill(rowsBody, ...sectionRows());

  // Models, efforts and the ceiling.
  const modelSel = (key: "specialist" | "synthesis") => {
    const sel = el("select", { class: "field sm", "aria-label": key === "specialist" ? t("Modelo dos especialistas", "Specialists' model") : t("Modelo do resumo", "Summary model") },
      ...(ch?.models ?? []).map((m) => el("option", { value: m.id, selected: opts?.[key] === m.id },
        `${m.label} · $${num(m.input_usd, 2)} / $${num(m.output_usd, 2)}`))) as HTMLSelectElement;
    sel.title = t("Preço por milhão de tokens: entrada / saída", "Price per million tokens: input / output");
    sel.onchange = () => { if (opts) { opts[key] = sel.value; changed(); } };
    return sel;
  };
  const effortSel = (key: "specialist_effort" | "summary_effort") => {
    const sel = el("select", { class: "field sm", "aria-label": t("Esforço", "Effort") },
      ...(ch?.efforts ?? []).map((x) => el("option", { value: x, selected: opts?.[key] === x }, t(...(EFFORT_LABEL[x] ?? [x, x]))))) as HTMLSelectElement;
    sel.title = t("Esforço de raciocínio: mais alto pensa mais e custa mais", "Reasoning effort: higher thinks longer and costs more");
    sel.onchange = () => { if (opts) { opts[key] = sel.value; changed(); } };
    return sel;
  };
  const ceilIn = el("input", { class: "field sm num rpt-q-ceil", type: "number", inputmode: "decimal", step: "0.5",
                               min: String(ch?.ceiling_min ?? 0.1), max: String(ch?.ceiling_max ?? 100), value: String(opts?.ceiling_usd ?? q.ceiling_usd ?? ""),
                               "aria-label": t("Teto deste relatório (US$)", "This report's ceiling (US$)") }) as HTMLInputElement;
  ceilIn.addEventListener("keydown", (e) => e.stopPropagation());  // digits are not panel number keys here
  ceilIn.oninput = () => {
    const x = Number(ceilIn.value);
    if (opts && Number.isFinite(x) && ch && x >= ch.ceiling_min && x <= ch.ceiling_max) { opts.ceiling_usd = x; ceilIn.classList.remove("bad"); changed(); }
    else { ceilIn.classList.add("bad"); setBlocked(t(`O teto vai de US$ ${num(ch?.ceiling_min ?? 0.1, 2)} a US$ ${num(ch?.ceiling_max ?? 100, 0)}.`,
                                                      `The ceiling goes from US$ ${num(ch?.ceiling_min ?? 0.1, 2)} to US$ ${num(ch?.ceiling_max ?? 100, 0)}.`)); }
  };
  const reset = el("button", { class: "btn ghost sm", title: t("Volta aos padrões de ASK → Ajustes", "Back to the defaults from ASK → Settings"),
                               onclick: () => { save(OPT_KEY, null); v.retail(v.ctx.tails); } }, t("Restaurar padrões", "Reset to defaults"));
  const settingsBox = opts && ch ? el("div", { class: "rpt-q-set" },
    el("span", { class: "cap" }, t("Especialistas", "Specialists")), modelSel("specialist"), effortSel("specialist_effort"),
    el("span", { class: "cap" }, t("Resumo", "Summary")), modelSel("synthesis"), effortSel("summary_effort"),
    el("span", { class: "cap" }, t("Teto", "Ceiling")), el("span", { class: "rpt-q-ceilw" }, "US$", ceilIn), reset)
    : (q.models && modelsText(q.models) ? el("div", { class: "rpt-q-row" }, el("span", { class: "cap" }, t("Modelos", "Models")), el("span", {}, modelsText(q.models))) : null);

  // RQ-2: web research (off by default; the warning says what it costs)
  const webBox = el("input", { type: "checkbox", checked: !!opts?.web, "aria-label": t("Pesquisa na web", "Web research") }) as HTMLInputElement;
  webBox.onchange = () => { if (opts) { opts.web = webBox.checked; changed(); } };
  const webRow = opts && ch ? el("label", { class: "rpt-q-web" }, webBox,
    el("span", {}, el("b", {}, t("Pesquisa na web", "Web research")), " — ",
      t("os analistas também buscam na internet a história da empresa, gestão, concorrentes e notícias recentes, com link para cada página citada.",
        "the analysts also search the web for the company's history, management, competitors and recent news, with a link to every page they cite.")))
    : null;
  const warn = el("div", { class: "rpt-q-warn" });
  const raiseTo = (x: number) => {
    if (!opts || !ch) return;
    const v2 = Math.min(ch.ceiling_max, Math.ceil(x * 2) / 2);
    ceilIn.value = String(v2);
    ceilIn.dispatchEvent(new Event("input"));
  };

  function drawWarn() {
    const kids: HTMLElement[] = [];
    if (opts?.web) {
      const per = ch?.web_search_usd ?? 0.01, uses = ch?.web_uses ?? 3;
      kids.push(el("div", { class: "note warn" }, t(
        `A pesquisa na web exige um teto maior: cada etapa de cada seção de dados pode fazer até ${uses} buscas (US$ ${num(per, 2)} cada) e as páginas lidas entram como texto do modelo, então o relatório custa bem mais que um só com dados do terminal.`,
        `Web research needs a higher spending limit: each step of each data section may run up to ${uses} searches (US$ ${num(per, 2)} each) and the pages read are sent to the model as text, so the report costs much more than one on the terminal's data alone.`)));
    }
    // The worst case is always far above the ceiling (every call at its cap); warn when the typical cost gets close.
    const typ = q.typical_usd, ceil = q.ceiling_usd;
    if (typ != null && ceil != null && typ >= ceil * 0.6) {
      const want = Math.min(ch?.ceiling_max ?? 100, Math.max(ceil + 0.5, Math.ceil(typ * 2 * 2) / 2));
      kids.push(el("div", { class: "note rpt-q-short" },
        el("span", {}, t(`Este relatório costuma custar cerca de ${usd(typ)}, perto do teto de ${usd(ceil)}: ele pode parar antes de escrever todas as seções.`,
                          `This report typically costs about ${usd(typ)}, close to the ceiling of ${usd(ceil)}: it may stop before every section is written.`)),
        opts && want > ceil ? el("button", { class: "btn sm", onclick: () => raiseTo(want) }, t(`Subir o teto para ${usd(want)}`, `Raise the ceiling to ${usd(want)}`)) : null));
    }
    fill(warn, ...kids);
  }

  function drawQuote() {
    drawWarn();
    const n = q.sections?.length ?? 0;
    head.textContent = [`${n} ${n === 1 ? t("seção", "section") : t("seções", "sections")}`,
                        q.calls != null ? `≈ ${q.calls} ${t("consultas de dados", "data calls")}` : ""].filter(Boolean).join(" · ");
    const ceiling = q.ceiling_usd ?? null;
    const upTo = q.worst_usd != null && ceiling != null ? Math.min(q.worst_usd, ceiling) : (ceiling ?? q.worst_usd ?? null);
    const atCeiling = ceiling != null && upTo === ceiling;
    fill(cost,
      el("span", { class: "rpt-q-big" }, `${t("Até", "Up to")} ${usd(upTo)}`),
      atCeiling ? el("span", { class: "rpt-q-sub" }, `(${t("o teto", "the ceiling")})`) : null,
      q.typical_usd != null ? el("span", { class: "rpt-q-sub" }, `· ${t("normalmente", "typically")} ${usd(q.typical_usd)}`) : null);
  }
  drawQuote();

  let pending = 0, timer = 0, bad = false;
  function setBlocked(msg: string | null) {
    bad = !!msg;
    start.disabled = blocked || bad || pending > 0;
    err.replaceChildren(...(msg ? [el("div", { class: "note warn" }, msg)] : []));
  }
  /** A control changed: re-price after a short pause, remember the choices, and keep Start off until the new quote. */
  function changed() {
    if (!opts) return;
    for (const tr of rowsBody.querySelectorAll("tr")) {
      const box = tr.querySelector("input");
      tr.classList.toggle("rpt-q-off", !!box && !box.checked);
    }
    if (!opts.sections.some((x) => ["fundamentals", "valuation", "news", "market"].includes(x))) {
      return setBlocked(t("Escolha ao menos uma seção de dados: fundamentos, valuation, notícias ou mercado.",
                          "Choose at least one data section: fundamentals, valuation, news or market."));
    }
    save(OPT_KEY, opts);
    pending++;
    setBlocked(null);
    cost.classList.add("rpt-q-busy");
    clearTimeout(timer);
    timer = window.setTimeout(async () => {
      const mine = { ...opts, sections: [...opts.sections] };
      try {
        const nq = await ask(mine);
        if (v.signal.aborted) return;
        q = { ...nq, sections: nq.sections };
        drawQuote();
        pending = 0;
        setBlocked(null);
      } catch (e) {
        if (v.signal.aborted) return;
        pending = 0;
        setBlocked(errMsg(e));
      } finally {
        cost.classList.remove("rpt-q-busy");
      }
    }, 250);
  }

  const card = el("div", { class: "card rpt-quote" },
    el("div", { class: "rpt-q-h" }, el("b", { class: "rpt-q-t" }, q.title || sec), head),
    el("table", { class: "grid rpt-q-secs" },
      el("thead", {}, el("tr", {}, ...(opts ? [el("th", { class: "rpt-q-ck" })] : []), el("th", {}, t("Seção", "Section")), el("th", {}, t("Quem escreve", "Written by")))),
      rowsBody),
    settingsBox,
    webRow,
    cost,
    warn,
    el("p", { class: "rpt-q-p" }, opts
      ? t("O relatório para no teto e entrega o que já escreveu. Os padrões vêm de ASK → Ajustes; o que você muda aqui vale para este relatório e fica lembrado nesta tela.",
          "The report stops at the ceiling and delivers what it has written. Defaults come from ASK → Settings; what you change here applies to this report and is remembered on this screen.")
      : t("O relatório para no teto e entrega o que já escreveu. O teto se ajusta em ASK → Ajustes (Teto por relatório de pesquisa).",
          "The report stops at the ceiling and delivers what it has written. The ceiling is set in ASK → Settings (Ceiling per research report).")),
    el("p", { class: "rpt-q-p" }, t("Nada é gasto até você clicar em Iniciar. As seções aparecem conforme terminam; fechar o painel ou clicar em Parar interrompe o relatório e guarda o que já foi escrito.",
                                    "Nothing is spent until you press Start. Sections appear as they finish; closing the panel or pressing Stop ends the report and keeps what is written.")),
    blocked ? consentLine() : null,
    err,
    el("div", { class: "rpt-q-acts" }, start, cancel));
  v.body.replaceChildren(el("div", { class: "rpt-q-wrap" }, card));
  start.onclick = async () => {
    if (pending || bad) return;
    start.disabled = true;
    err.replaceChildren();
    start.replaceChildren(icon("spark", "ai-live", 1.5), t("Iniciando…", "Starting…"));
    const ctl = new AbortController();
    const stopAll = () => ctl.abort();
    v.signal.addEventListener("abort", stopAll, { once: true });
    cancel.onclick = () => { ctl.abort(); v.retail([]); };
    const body = { security: q.security || sec, lang: lang(), ...(opts ? { options: opts } : {}) };
    const it = apiStream<any>("/api/ai/report", body, { signal: ctl.signal })[Symbol.asyncIterator]();
    let first: IteratorResult<any>;
    try {
      first = await it.next();
    } catch (e) {
      v.signal.removeEventListener("abort", stopAll);
      if (v.signal.aborted || ctl.signal.aborted) return;
      start.disabled = false;
      start.replaceChildren(icon("spark", "", 1.5), t("Iniciar", "Start"));
      cancel.onclick = () => v.retail([]);
      if (isConsentError(e)) return void err.replaceChildren(consentLine());
      err.replaceChildren(el("div", { class: "note warn" }, (e as ApiError)?.status === 409
        ? t("Outro relatório está sendo escrito agora. Só um relatório roda por vez: espere ele terminar (ou pare-o no painel dele) e tente de novo.",
            "Another report is being written right now. One report runs at a time: wait for it to finish (or stop it in its panel) and try again.")
        : errMsg(e)));
      return;
    }
    runView(v, q, sec, ctl, it, first, () => v.signal.removeEventListener("abort", stopAll));
  };
}

/** The running report: agents + spend + Stop at the left, the document filling in at the right. */
async function runView(v: View, q: Quote, sec: string, ctl: AbortController, it: AsyncIterator<any>, first: IteratorResult<any>, release: () => void) {
  let id: string | null = null;
  let title = q.title || sec;
  let ceiling = q.ceiling_usd ?? null;
  let spent = 0;
  let models = q.models;
  let plan: Section[] = (q.sections ?? []).map((s) => ({ ...s, status: "queued" as SStatus }));
  const tools: RTool[] = [];
  const live = new Map<string, string>();       // section → current data call
  const started = new Map<string, number>();    // section → start time
  const drawn = new Map<string, HTMLElement>(); // section → its node in the document
  let stopped = false, fatal: any = null, finished: any = null;

  v.status({ source: "RPT", base: t("escrevendo…", "writing…"), badge: "stale", badgeText: t("em andamento", "running") });
  const scroller = el("div", { class: "rpt-scroll" });
  const root = el("div", { class: "rpt rpt-run" });
  const c: DocCtx = { tools: () => tools, goSource: () => toast(t("As fontes aparecem quando o relatório termina.", "Sources show when the report is finished.")),
                      allowPortfolio: () => !!aiSt?.settings?.allow_portfolio, final: false };
  const agents = el("div", { class: "rpt-ags" });
  const spendT = el("div", { class: "rpt-spend-t" });
  const bar = el("div", { class: "rpt-bar bar-fill l", role: "progressbar", "aria-label": t("Gasto contra o teto", "Spend against the ceiling") });
  const stopBtn = el("button", { class: "btn sm rpt-stop", title: t("Para o relatório; as seções prontas ficam guardadas", "Stops the report; finished sections are kept") },
    icon("stop", "", 1.5), t("Parar", "Stop")) as HTMLButtonElement;
  const sideMsg = el("div", { class: "rpt-side-msg" });
  const side = el("aside", { class: "rpt-side" },
    el("div", { class: "cap rpt-nav-h" }, t("Agentes", "Agents")), agents,
    el("div", { class: "rpt-spend" }, spendT, bar),
    stopBtn, sideMsg,
    el("div", { class: "rpt-side-p" }, t("Fechar este painel também para o relatório.", "Closing this panel also stops the report.")));
  const headTitle = el("h1", { class: "rpt-title" }, title);
  const headMeta = el("div", { class: "rpt-meta" });
  const notes = el("div", { class: "rpt-notes" });
  const slot = el("div", { class: "rpt-slot" });
  const pending = el("div", { class: "rpt-pending" });
  scroller.append(el("div", { class: "rpt-doc" },
    el("header", { class: "rpt-head" }, headTitle, headMeta, notes), slot, pending));
  root.append(el("div", { class: "rpt-main" }, side, scroller));
  v.body.replaceChildren(root);
  toolHead(v, title, libraryBtn(v));

  const paintHead = () => {
    headTitle.textContent = title;
    headMeta.replaceChildren(statusBadge("running"), el("span", {}, sec), ...(modelsText(models) ? [el("span", {}, modelsText(models))] : []));
  };
  const paintSpend = () => {
    const pct = ceiling ? Math.max(0, Math.min(100, (spent / ceiling) * 100)) : 0;
    spendT.replaceChildren(el("span", {}, t("Gasto", "Spent")), el("b", {}, usd(spent)), el("span", {}, `${t("de", "of")} ${usd(ceiling)}`));
    bar.style.setProperty("--fill", `${pct.toFixed(1)}%`);
    bar.setAttribute("aria-valuenow", pct.toFixed(0));
    bar.classList.toggle("rpt-bar-hi", pct >= 85);
  };
  const paintAgents = () => {
    const now = Date.now();
    agents.replaceChildren(...plan.map((s) => {
      const st = secSt(s.status);
      const working = s.status === "working";
      // the row's right column stays short (the agent's name needs the width): elapsed while working, time when done
      const m = working ? (started.has(s.id) ? secs(now - started.get(s.id)!) : "")
        : s.status === "done" ? (s.ms != null ? secs(s.ms) : st.label())
        : st.label();
      const tip = [s.title, st.label(), s.cost != null ? usd(s.cost) : "", s.error ?? ""].filter(Boolean).join(" · ");
      return el("div", { class: `rpt-ag rpt-ag-${s.status}`, title: tip },
        el("i", { class: st.dot }),
        el("span", { class: "rpt-ag-n" }, s.agent || s.title || s.id),
        el("span", { class: "rpt-ag-m" }, m),
        working ? el("span", { class: "rpt-ag-c" }, live.get(s.id) ?? t("lendo…", "reading…")) : null);
    }));
    const left = plan.filter((s) => s.status === "queued" || s.status === "working").length;
    pending.replaceChildren(...(left && !stopped && !finished
      ? [el("i", { class: "dot info ai-live" }), `${left} ${left === 1 ? t("seção por vir", "section to come") : t("seções por vir", "sections to come")}`]
      : []));
  };
  const place = (s: Section) => {
    const node = sectionEl(v, s, c);
    const old = drawn.get(s.id);
    if (old) { old.replaceWith(node); drawn.set(s.id, node); return; }
    drawn.set(s.id, node);
    if (s.id === "summary") return void slot.prepend(node);
    // plan order among the sections already drawn (the summary stays first)
    const pos = (k: string | undefined) => plan.findIndex((x) => x.id === k);
    const after = [...slot.children].find((e) => (e as HTMLElement).dataset.sec !== "summary" && pos((e as HTMLElement).dataset.sec) > pos(s.id));
    if (after) slot.insertBefore(node, after); else slot.append(node);
  };
  const setSec = (sid: string, patch: Partial<Section>) => {
    const i = plan.findIndex((x) => x.id === sid);
    if (i >= 0) plan[i] = { ...plan[i], ...patch };
    else plan.push({ id: sid, title: patch.title ?? sid, agent: patch.agent ?? "", status: "queued", ...patch });
  };

  const handle = (ev: any) => {
    if (!ev || typeof ev !== "object") return;
    switch (ev.type) {
      case "report":
        id = typeof ev.id === "string" ? ev.id : id;
        title = ev.title || title;
        if (typeof ev.ceiling === "number") ceiling = ev.ceiling;
        if (ev.models) models = ev.models;
        if (Array.isArray(ev.sections) && ev.sections.length) plan = ev.sections.map((s: any) => ({ ...s, status: (s.status ?? "queued") as SStatus }));
        toolHead(v, title, libraryBtn(v));
        paintHead();
        break;
      case "section_start":
        setSec(ev.id, { status: "working" });
        started.set(ev.id, Date.now());
        break;
      case "tool": {
        const x: RTool = { n: ev.n, name: ev.name, input: ev.input, section: ev.section };
        tools.push(x);
        if (ev.section) {
          live.set(ev.section, `${t("consultando", "querying")} ${callWhat(x)}…`);
          if (plan.find((s) => s.id === ev.section)?.status === "queued") setSec(ev.section, { status: "working" });
        }
        break;
      }
      case "tool_result": {
        const x = tools.find((y) => y.n === ev.n && (!ev.section || !y.section || y.section === ev.section));
        if (x) Object.assign(x, { ok: ev.ok, source: ev.source ?? null, asof: ev.asof ?? null, error: ev.error, rows: ev.rows, ms: ev.ms });
        break;
      }
      case "section": {
        const s = ev.section as Section;
        if (!s?.id) break;
        setSec(s.id, s);
        live.delete(s.id);
        place(plan.find((x) => x.id === s.id)!);
        break;
      }
      case "cost":
        if (typeof ev.spent === "number") spent = ev.spent;
        if (typeof ev.ceiling === "number") ceiling = ev.ceiling;
        paintSpend();
        break;
      case "note":
        if (ev.text) notes.append(el("div", { class: "note rpt-note", role: "status" }, String(ev.text)));
        break;
      case "error":
        fatal = ev;
        break;
      case "done":
        finished = ev;
        if (typeof ev.cost === "number") spent = ev.cost;
        if (typeof ev.id === "string") id = ev.id;
        break;
      default:
        break; // unknown event types are ignored
    }
  };

  paintHead();
  paintSpend();
  paintAgents();
  const tick = setInterval(() => { if (!v.signal.aborted) paintAgents(); }, 1000);
  v.onDispose(() => clearInterval(tick));
  stopBtn.onclick = () => {
    stopped = true;
    stopBtn.disabled = true;
    sideMsg.textContent = t("Parando… as seções prontas ficam guardadas.", "Stopping… finished sections are kept.");
    ctl.abort();
  };

  let streamErr: unknown = null;
  try {
    if (!first.done) { handle(first.value); paintAgents(); }
    for (let r = first; !r.done; ) {
      r = await it.next();
      if (r.done) break;
      handle(r.value);
      paintAgents();
    }
  } catch (e) {
    if (!(e as Error)?.name?.includes("Abort")) streamErr = e;
  } finally {
    clearInterval(tick);
    release();
  }
  if (v.signal.aborted) return;  // the panel moved on: closing the stream stopped the run

  if (finished && id) return v.retail([id]);
  if (stopped) {
    v.status({ source: "RPT", base: t("parado", "stopped"), badge: "stale", badgeText: t("parcial", "partial") });
    if (id) { const go = id; setTimeout(() => { if (!v.signal.aborted) v.retail([go]); }, 800); return; }
    sideMsg.textContent = t("Parado antes de o relatório ser criado: nada foi guardado.", "Stopped before the report was created: nothing was kept.");
    paintAgents();
    return;
  }
  // a fatal error, or the stream ended without `done`
  stopBtn.disabled = true;
  paintAgents();
  const e = fatal ?? streamErr;
  const consent = isConsentError(e);
  v.status({ source: "RPT", base: t("interrompido", "interrupted"), badge: "error", badgeText: t("erro", "error") });
  notes.append(consent ? consentLine()
    : el("div", { class: "note warn rpt-note", role: "alert" },
        e ? `${t("O relatório parou com um erro", "The report stopped with an error")}: ${fatal ? String(fatal.error ?? fatal.code ?? "") : errMsg(e)}`
          : t("A conexão com o worker terminou antes do fim do relatório.", "The connection to the worker ended before the report finished.")));
  fill(sideMsg,
    id ? el("button", { class: "btn sm", onclick: () => v.retail([id!]) }, t("Abrir o que foi guardado", "Open what was kept")) : null,
    el("button", { class: "btn sm", onclick: () => v.retail([]) }, icon("history", "", 1.6), t("Biblioteca", "Library")));
}

// ------------------------------------------------------------------ RPT: the library

function parseSecurity(raw: string): string | null {
  const toks = raw.trim().toUpperCase().split(/\s+/).filter(Boolean);
  if (!toks.length) return null;
  return withMarket(toks[0], toks[1])[0];
}

async function library(v: View) {
  loading(v, "RPT");
  let items: LibItem[];
  try {
    items = (await api<{ items: LibItem[] }>("/api/ai/report", { signal: v.signal })).items ?? [];
  } catch (e) {
    return showError(v, e);
  }
  if (v.signal.aborted) return;
  v.subtitle(t("biblioteca", "library"));
  const status = () => v.status({ source: "RPT", base: `${items.length} ${items.length === 1 ? t("relatório", "report") : t("relatórios", "reports")}`, badge: "fresh", badgeText: t("local", "local") });
  status();
  toolHead(v, t("Relatórios de pesquisa", "Research reports"));

  const field = el("input", { class: "field sm rpt-new-f", maxlength: "24", spellcheck: "false", placeholder: t("ativo — ex.: WEGE3, AAPL US", "security — e.g. WEGE3, AAPL US"),
                              "aria-label": t("Ativo do novo relatório", "Security for the new report") }) as HTMLInputElement;
  const go = () => {
    const raw = field.value.trim();
    if (HEX16.test(raw)) return v.retail([raw.toLowerCase()]);
    const s = parseSecurity(raw);
    if (!s) { field.focus(); return toast(t("Digite um ativo, como WEGE3", "Type a security, such as WEGE3")); }
    v.retail([s]);
  };
  field.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); e.stopPropagation(); go(); } });
  const newRow = el("div", { class: "rpt-new" },
    el("span", { class: "cap" }, t("Novo relatório", "New report")), field,
    el("button", { class: "btn sm primary", onclick: go }, t("Ver orçamento", "See the quote")),
    el("span", { class: "rpt-new-p" }, t("Mostra as seções, os modelos e o custo antes; nada é gasto até você clicar em Iniciar.",
                                         "Shows the sections, models and cost first; nothing is spent until you press Start.")));

  const explain = () => el("div", { class: "empty rpt-empty" },
    el("div", {}, t("Nenhum relatório ainda.", "No reports yet.")),
    el("div", { class: "rpt-empty-t" }, t("Um relatório de pesquisa é um estudo de uma empresa escrito em partes pela IA com os dados do próprio terminal: analistas de fundamentos, valuation, notícias e mercado leem cada um o seu lado, um analista de risco junta o que acharam, um otimista e um pessimista debatem, e um resumo final fecha. Cada número traz a fonte; o relatório fica guardado aqui e reabre sem nova chamada de IA.",
                                          "A research report is a company study AI writes in parts from the terminal's own data: fundamentals, valuation, news and market analysts each read one side, a risk analyst pulls together what they found, a bull and a bear argue it out, and a final summary closes it. Every figure carries its source; the report is kept here and reopens without another AI call.")),
    el("div", { class: "rpt-empty-t" }, t("Digite um ativo acima (ou RPT WEGE3 na linha de comando) para ver o orçamento.", "Type a security above (or RPT WEGE3 on the command line) to see the quote.")));

  const body = el("div", { class: "rpt-lib" }, newRow);
  v.body.replaceChildren(body);
  if (!items.length) { body.append(explain()); field.focus(); return; }

  const row = (it: LibItem): HTMLElement => {
    const open = () => v.retail([it.id]);
    const del = el("button", { class: "ibtn sm rpt-del", title: t("Apagar", "Delete"), "aria-label": t("Apagar", "Delete") }, icon("trash", "", 1.6));
    const tr = el("tr", { class: "rpt-lrow", tabindex: "0", title: `RPT ${it.id}`, onclick: open,
                          onkeydown: (e: KeyboardEvent) => { if (e.key === "Enter" && e.target === tr) open(); } },
      el("td", { class: "rpt-lt" }, el("span", { title: it.title }, it.title || it.security)),
      el("td", {}, it.security ?? ""),
      el("td", {}, statusBadge(it.status)),
      el("td", { class: "lbl" }, it.created ? dateTime(it.created) : ""),
      el("td", { class: "n" }, it.cost != null ? usd(it.cost) : ""),
      el("td", { class: "n" }, it.sections != null ? String(it.sections) : ""),
      el("td", { class: "rpt-lacts" }, del));
    del.onclick = async (e) => {
      e.stopPropagation();
      if (!confirm(t(`Apagar o relatório “${it.title || it.security}”? Não dá para desfazer.`, `Delete the report “${it.title || it.security}”? This cannot be undone.`))) return;
      try {
        await post(`/api/ai/report/${encodeURIComponent(it.id)}/delete`, {});
        items = items.filter((x) => x.id !== it.id);
        tr.remove();
        status();
        if (!items.length) { body.querySelector(".rpt-ltbl")?.remove(); body.append(explain()); }
      } catch (err) { toast(errMsg(err), 5000); }
    };
    return tr;
  };
  const th = (label: string, cls = "") => el("th", { class: cls }, label);
  body.append(el("table", { class: "grid rpt-ltbl" },
    el("thead", {}, el("tr", {}, th(t("Título", "Title")), th(t("Ativo", "Security")), th(t("Situação", "Status")), th(t("Criado", "Created")),
      th(t("Custo", "Cost"), "n"), th(t("Seções", "Sections"), "n"), th(""))),
    el("tbody", {}, ...items.map(row))));
  v.setExport(() => ({ name: "research_reports", header: ["id", "title", "security", "status", "created", "cost_usd", "sections"],
                       rows: items.map((x) => [x.id, x.title, x.security, x.status, x.created ?? "", x.cost ?? "", x.sections ?? ""]) }));
}

register({
  name: "RPT",
  title: ["Relatórios de pesquisa", "Research reports"],
  aliases: ["REPORT"],
  usage: "RPT · RPT <ativo> · RPT <id>",
  examples: ["RPT", "RPT WEGE3"],
  help: [
    "Relatórios de pesquisa escritos pela IA com os dados do próprio terminal: analistas de fundamentos, valuation, notícias e mercado leem cada um o seu lado da empresa, um analista de risco junta o que acharam, um otimista e um pessimista debatem a partir das seções, e um resumo final fecha (nunca uma recomendação de compra ou venda). RPT sozinho abre a biblioteca (abrir, apagar) e a linha Novo relatório; RPT WEGE3 mostra o orçamento: as seções, os modelos e o custo — até o teto por relatório (ASK → Ajustes), normalmente menos. Nada é gasto até você clicar em Iniciar. Enquanto roda, cada agente mostra o que está consultando, o gasto aparece contra o teto e Parar (ou fechar o painel) interrompe guardando as seções prontas. RPT <id> reabre um relatório guardado sem chamar a IA: navegação das seções à esquerda, citações numeradas (passe o mouse para fonte · consulta · data, clique para ir à linha em Fontes), gráficos e tabelas com Exportar CSV. Um relatório roda por vez. REPORT com :alias on.",
    "Research reports AI writes from the terminal's own data: fundamentals, valuation, news and market analysts each read one side of the company, a risk analyst pulls together what they found, a bull and a bear argue from the sections, and a final summary closes it (never a recommendation to buy or sell). RPT alone opens the library (open, delete) and the New report row; RPT WEGE3 shows the quote: the sections, the models and the cost — up to the per-report ceiling (ASK → Settings), typically less. Nothing is spent until you press Start. While it runs each agent shows what it is querying, the spend shows against the ceiling, and Stop (or closing the panel) ends it keeping the finished sections. RPT <id> reopens a stored report without any AI call: section navigation at the left, numbered citations (hover for source · call · date, click to jump to the row in Sources), charts and tables with Export CSV. One report runs at a time. REPORT with :alias on.",
  ],
  async render(v) {
    const tails = v.ctx.tails ?? [];
    const [a, b] = tails;
    const raw = a ?? v.ctx.security;
    if (!raw) return library(v);
    if (HEX16.test(raw)) return reportScreen(v, raw.toLowerCase());
    const sec = a ? withMarket(a, b)[0] : raw;
    return quoteScreen(v, sec);
  },
});
