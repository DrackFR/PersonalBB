// AI in the terminal (Claude, through the worker — the key never reaches this page):
//  * ASK — research assistant that answers from the terminal's own data, citing source and date, opens screens
//    for the user (open_panel / open_layout, with Undo) and answers questions about the platform itself from a
//    catalogue of the registered functions sent with the conversation. Layout: a quiet left rail (new thread,
//    workflows, history, settings, recent threads); a composer-first home (greeting, the question box, suggested
//    starts, recent threads); a single-column thread where each answer opens with a collapsible step timeline (one row
//    per data call, numbered like the inline citation chips) and, when the panel is wide, an output canvas at the
//    right that holds the thread's charts and tables (the answer keeps a reference chip to each);
//  * helpers used by other screens: document summary / questions with page links (DOCS viewer), news brief
//    (NEWS) and plain-language → SQL (QL).
import "./ai.css";
import { api, apiStream, post } from "../api";
import { looksLikeTicker, parse, register, registry } from "../command";
import { dateTime, num, t } from "../format";
import { openMenu } from "../menus";
import { load, save, settings as appSettings } from "../state";
import type { Ctx, View } from "../types";
import { AI_CONNECTED, aiKeyCard, openAiConnect } from "../shell/aiconnect";
import { el, toast } from "../ui";
import { measureRender } from "../aitrace";
import { planView } from "../askplan";
// aichart (show_chart/show_table cards, follow-up chips, screen awareness) loads with the first ASK render, not at
// boot: ai.ts is a boot module (launchpad, journal… import its helpers), and aichart pulls in catchart.
import type { OutSpec } from "./aichart";
import { createMascot, moodFor } from "./aimascot";
import { createOrb, type OrbState } from "./aiorb";
type AiChart = typeof import("./aichart");
// aipanel (AI panel drafts in the canvas, AF-3) loads with aichart on the first ASK render.
import type { PanelOut } from "./aipanel";
type AiPanel = typeof import("./aipanel");

// ------------------------------------------------------------------ icons (outline, 24×24, currentColor)

const ICONS: Record<string, string> = {
  newThread: '<path d="M12.5 4H4.8a1.3 1.3 0 0 0-1.3 1.3v11.4A1.3 1.3 0 0 0 4.8 18H7v3.2l3.6-3.2h8.1a1.3 1.3 0 0 0 1.3-1.3V10.5"/><path d="M18.6 3.2a1.5 1.5 0 0 1 2.2 2.2l-7.6 7.6-3 .8.8-3z"/>',
  workflows: '<circle cx="12" cy="12" r="8.6"/><circle cx="13.6" cy="10.4" r="4.4"/><path d="M18 10.4V5.6"/>',
  history: '<path d="M4.3 15.6A8.6 8.6 0 1 0 3.4 12"/><path d="M1.9 9.9l1.5 2.3 2.3-1.6"/><path d="M12 7.2V12l3.3 2"/>',
  settings: '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z"/>',
  collapse: '<path d="M11.5 17l-5-5 5-5"/><path d="M18.5 17l-5-5 5-5"/>',
  expand: '<path d="M12.5 17l5-5-5-5"/><path d="M5.5 17l5-5-5-5"/>',
  wand: '<path d="M3.5 20.5L14.6 9.4"/><path d="M13.1 7.9l3 3"/><path d="M7.5 2.8v3.4M5.8 4.5h3.4"/><path d="M18.8 13.8v3.4M17.1 15.5h3.4"/><path d="M18.5 3.5l.8 1.7 1.7.8-1.7.8-.8 1.7-.8-1.7L16 6l1.7-.8z"/>',
  clip: '<path d="M20.5 11.3l-8.4 8.4a5.2 5.2 0 0 1-7.4-7.4l8.4-8.4a3.5 3.5 0 0 1 4.9 4.9l-8.4 8.4a1.7 1.7 0 0 1-2.5-2.5l7.8-7.8"/>',
  up: '<path d="M12 19.5V5"/><path d="M5.8 11.2L12 5l6.2 6.2"/>',
  down: '<path d="M12 4.5V19"/><path d="M5.8 12.8L12 19l6.2-6.2"/>',
  stop: '<rect x="6.5" y="6.5" width="11" height="11" fill="currentColor" stroke="none"/>',
  flag: '<path d="M10 20.5V3.2l7.5 3.7L10 10.6"/><path d="M5.5 21c1.6-1.1 7.4-1.1 9 0"/>',
  megaphone: '<path d="M4 9.5h3.5L16 5v14l-8.5-4.5H4a1 1 0 0 1-1-1v-3a1 1 0 0 1 1-1z"/><path d="M7.5 14.5l1.4 5h2.6l-1-4.4"/><path d="M19 9.5a3.4 3.4 0 0 1 0 5"/>',
  spark: '<path d="M9.5 3l1.7 5.1 5.1 1.7-5.1 1.7-1.7 5.1-1.7-5.1-5.1-1.7 5.1-1.7z"/><path d="M18 14.2l.8 2.2 2.2.8-2.2.8-.8 2.2-.8-2.2-2.2-.8 2.2-.8z"/>',
  trash: '<path d="M4 7h16"/><path d="M9.5 7V4.5h5V7"/><path d="M6.5 7l1 13h9l1-13"/>',
  // thread and composer
  chat: '<path d="M4.6 5h14.8a1.1 1.1 0 0 1 1.1 1.1v9.3a1.1 1.1 0 0 1-1.1 1.1H10l-4.4 3.4v-3.4h-1a1.1 1.1 0 0 1-1.1-1.1V6.1A1.1 1.1 0 0 1 4.6 5z"/>',
  copy: '<rect x="8.5" y="8.5" width="11" height="11" rx="1.6"/><path d="M15.5 8.5V5.8a1.3 1.3 0 0 0-1.3-1.3H5.8a1.3 1.3 0 0 0-1.3 1.3v8.4a1.3 1.3 0 0 0 1.3 1.3h2.7"/>',
  check: '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
  regen: '<path d="M19.6 12.4a7.6 7.6 0 1 1-2.3-5.8"/><path d="M19.8 3.8v4.7h-4.7"/>',
  send: '<path d="M20.5 3.5L10.4 13.6"/><path d="M20.5 3.5l-6.4 17-3.7-6.9-6.9-3.7z"/>',
  more: '<circle cx="5.5" cy="12" r="1.4" fill="currentColor" stroke="none"/><circle cx="12" cy="12" r="1.4" fill="currentColor" stroke="none"/><circle cx="18.5" cy="12" r="1.4" fill="currentColor" stroke="none"/>',
  caret: '<path d="M7 10l5 5 5-5"/>',
  close: '<path d="M6.5 6.5l11 11M17.5 6.5l-11 11"/>',
  edit: '<path d="M4 20h4.2L19.4 8.8a2.1 2.1 0 0 0-3-3L5.2 17v3"/><path d="M14.6 7.6l3 3"/>',
  open: '<path d="M13.5 4.5h6v6"/><path d="M19.5 4.5L11 13"/><path d="M17.5 14v4.2a1.3 1.3 0 0 1-1.3 1.3H5.8a1.3 1.3 0 0 1-1.3-1.3V7.8a1.3 1.3 0 0 1 1.3-1.3H10"/>',
  chart: '<path d="M4 4.5v15h15.5"/><path d="M7.5 15l3.5-4.2 3 2.6 5-6"/>',
  table: '<rect x="3.5" y="5" width="17" height="14" rx="1.3"/><path d="M3.5 10h17M3.5 14.5h17M9.5 10v9"/>',
  canvas: '<rect x="3.5" y="4.5" width="17" height="15" rx="1.3"/><path d="M13.5 4.5v15"/>',
  // AI panel (AIP): a dashboard of blocks
  panel: '<rect x="3.5" y="4" width="7.5" height="6" rx="1.2"/><rect x="13" y="4" width="7.5" height="6" rx="1.2"/><rect x="3.5" y="12.5" width="17" height="7.5" rx="1.2"/>',
  // workspace (open_workspace, AF-4): a tab over a desk of panels
  workspace: '<path d="M3.5 8V5.3a1.3 1.3 0 0 1 1.3-1.3h4.6l1.6 2H19.2a1.3 1.3 0 0 1 1.3 1.3V8"/><rect x="3.5" y="8" width="17" height="12" rx="1.3"/><path d="M12 8v12M12 14h8.5"/>',
  // a panel on screen attached to the question ("Ask AI about this panel")
  screen: '<rect x="3.5" y="4.5" width="17" height="15" rx="1.3"/><path d="M3.5 8.5h17"/><path d="M7.5 15.5l2.6-3 2.2 1.8 3.7-4.3"/>',
  // ASK memory (AF-5.1): a bookmark
  memory: '<path d="M6.5 3.8h11a1 1 0 0 1 1 1v15.4l-6.5-4.1-6.5 4.1V4.8a1 1 0 0 1 1-1z"/>',
  // research report (RPT, AF-5.2): a page with a folded corner and lines of text
  report: '<path d="M6.3 3.5h7.6l4.6 4.6v11.1a1.3 1.3 0 0 1-1.3 1.3H6.3A1.3 1.3 0 0 1 5 19.2V4.8a1.3 1.3 0 0 1 1.3-1.3z"/><path d="M13.9 3.5v4.6h4.6"/><path d="M8.5 12.5h7M8.5 16h7"/>',
};
export type IconName = keyof typeof ICONS;

export function icon(name: keyof typeof ICONS, cls = "", stroke = 1.5): SVGSVGElement {
  const tpl = document.createElement("template");
  tpl.innerHTML = `<svg class="ai-ic ${cls}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="${stroke}" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICONS[name]}</svg>`;
  return tpl.content.firstElementChild as SVGSVGElement;
}

// ------------------------------------------------------------------ markdown (safe: DOM nodes only, no innerHTML)

/** A data call made by ASK; `n` is its citation number, written [Tn] in the answer. */
export interface MdTool {
  n?: number;
  id?: string;
  name?: string;
  input?: any;
  source?: string | null;
  asof?: string | null;
  ok?: boolean;
  error?: string;
  rows?: number | null;
  ms?: number;
  /** read_panel: the panel's function and the route(s) it re-ran. */
  fn?: string;
  routes?: string[];
}

export interface MdOpts {
  onPage?: (page: number) => void;
  cites?: { n: number; page?: number | null; cited_text?: string }[];
  items?: { n: number; url?: string; title?: string; source?: string }[];
  /** ASK: tool calls, so [T3] markers render as numbered citation chips (tooltip: source · id · as-of); onTool opens
   *  the call in the answer's step list. */
  tools?: MdTool[];
  onTool?: (n: number) => void;
  /** ASK: the answer is complete, so a [Tn] with no recorded call is an invalid citation, not one still loading. */
  final?: boolean;
}

const TAG = String.raw`\[T\d+(?:\s*[,;]\s*T?\d+)*\]`;
const INLINE = new RegExp(String.raw`(\*\*([^*]+)\*\*|` + "`([^`]+)`" + String.raw`|\[p\. ?(\d+)(?:–(\d+))?\]|\[§(\d+)\]|(${TAG}(?:\s*${TAG})*)|\[(\d+)\]|\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)|\*([^*\s][^*]*)\*)`, "g");

function inline(s: string, o: MdOpts): (string | Node)[] {
  const out: (string | Node)[] = [];
  const re = new RegExp(INLINE.source, "g");
  let last = 0;
  for (let m: RegExpExecArray | null; (m = re.exec(s)); ) {
    if (m.index > last) out.push(s.slice(last, m.index));
    if (m[2]) out.push(el("b", {}, ...inline(m[2], o)));
    else if (m[3]) out.push(el("code", {}, m[3]));
    else if (m[4]) {
      const p = Number(m[4]);
      out.push(el("span", { class: "ai-cite", title: t("ir para a página", "go to page"), onclick: () => o.onPage?.(p) }, `p. ${m[4]}${m[5] ? `–${m[5]}` : ""}`));
    } else if (m[6]) {
      const c = o.cites?.find((x) => x.n === Number(m[6]));
      out.push(el("span", { class: "ai-cite", title: c?.cited_text ?? "" }, `§${m[6]}`));
    } else if (m[7]) {
      out.push(...(o.tools ? toolChips(m[7], o) : [m[7]]));
    } else if (m[8]) {
      const it = o.items?.find((x) => x.n === Number(m[8]));
      out.push(it?.url ? el("a", { class: "ai-cite", href: it.url, target: "_blank", rel: "noopener noreferrer", title: `${it.source ?? ""} · ${it.title ?? ""}` }, m[8])
                       : `[${m[8]}]`);
    } else if (m[9] && m[10]) out.push(el("a", { href: m[10], target: "_blank", rel: "noopener noreferrer" }, m[9]));
    else if (m[11]) out.push(el("i", {}, ...inline(m[11], o)));
    last = m.index + m[0].length;
  }
  if (last < s.length) out.push(s.slice(last));
  return out;
}

export function md(text: string, o: MdOpts = {}): HTMLElement {
  const root = el("div", { class: "ai-bot" });
  const lines = text.replace(/\r/g, "").split("\n");
  let para: string[] = [];
  let list: HTMLElement | null = null;
  const flush = () => {
    if (para.length) root.append(el("p", {}, ...para.flatMap((l, i) => [...(i ? [el("br")] : []), ...inline(l, o)])));
    para = [];
  };
  const cells = (l: string) => l.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
  for (let i = 0; i < lines.length; i++) {
    const l = lines[i];
    if (!l.trim()) { flush(); list = null; continue; }
    const h = /^(#{1,4})\s+(.*)$/.exec(l);
    if (h) {
      flush(); list = null;
      root.append(el("div", { class: `ai-h ${h[1].length <= 2 ? "ai-h2" : "ai-h3"}` }, ...inline(h[2], o)));
      continue;
    }
    if (/^\s*\|/.test(l) && i + 1 < lines.length && /^\s*\|?\s*:?-{2,}/.test(lines[i + 1])) {
      flush(); list = null;
      const head = cells(l);
      const body: string[][] = [];
      i += 2;
      for (; i < lines.length && /^\s*\|/.test(lines[i]); i++) body.push(cells(lines[i]));
      i--;
      const isNum = (c: string) => /^[-+]?[\d.,]+\s*(%|p\.p\.|bp|x)?$/.test(c.replace(/\s*\[T[^\]]*\]/g, "").replace(/\*\*/g, "").replace(/^R\$\s*|^US\$\s*/, ""));
      root.append(el("table", { class: "ai-tbl grid" },
        el("thead", {}, el("tr", {}, ...head.map((c) => el("th", {}, ...inline(c, o))))),
        el("tbody", {}, ...body.map((r) => el("tr", {}, ...r.map((c) => el("td", { class: isNum(c) ? "n" : "" }, ...inline(c, o))))))));
      continue;
    }
    const li = /^\s*([-*•]|\d+[.)])\s+(.*)$/.exec(l);
    if (li) {
      flush();
      const ordered = /\d/.test(li[1]);
      if (!list || (list.tagName === "OL") !== ordered) { list = el(ordered ? "ol" : "ul"); root.append(list); }
      list.append(el("li", {}, ...inline(li[2], o)));
      continue;
    }
    list = null;
    para.push(l);
  }
  flush();
  return root;
}

// ------------------------------------------------------------------ source chips ([Tn] → source · id · date)

const yearNow = new Date().getFullYear();

/** Calendar day of an as-of value in the display time zone: a timestamp with an offset ('…T01:10:00+00:00', fetched
 *  at 22:10 in Brasília) is still the 29th there. A bare date, or a timestamp without an offset, keeps its own day. */
function dayOf(s: string): [number, number, number] | null {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(s);
  if (!m) return null;
  if (/^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?\s*(Z|[+-]\d{2}:?\d{2})$/i.test(s)) {
    const d = new Date(s.replace(" ", "T"));
    if (!Number.isNaN(d.getTime())) {
      try {
        const parts = new Intl.DateTimeFormat("en-CA", { timeZone: appSettings.tz || "America/Sao_Paulo", year: "numeric", month: "2-digit", day: "2-digit" })
          .formatToParts(d);
        const part = (k: string) => Number(parts.find((p) => p.type === k)?.value);
        if (part("year") && part("month") && part("day")) return [part("year"), part("month"), part("day")];
      } catch { /* unknown time zone in the settings: keep the written day */ }
    }
  }
  return [Number(m[1]), Number(m[2]), Number(m[3])];
}

export function shortDate(s: string | null | undefined): string {
  if (!s) return "";
  const d = dayOf(s);
  if (!d) return s.slice(0, 10);
  const [y, mo, da] = d;
  if (appSettings.lang === "en") {
    const mon = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"][mo - 1] ?? String(mo);
    return `${mon} ${da}${y !== yearNow ? ` ${y}` : ""}`;
  }
  const two = (n: number) => String(n).padStart(2, "0");
  return `${two(da)}/${two(mo)}${y !== yearNow ? `/${String(y).slice(2)}` : ""}`;
}

const clip = (s: string, n: number) => (s.length > n ? `${s.slice(0, n - 1)}…` : s);

/** A source as the chip shows it. When the text discloses a delay ("brapi (ranking da B3, atraso ~15 min)") the
 *  provider is kept short and the delay becomes its own suffix, so clipping can never hide it. */
function srcParts(s: string): { src: string; delay: string } {
  if (!/atras|delay|defasa/i.test(s)) return { src: clip(s, 24), delay: "" };
  const mins = /~?\s*\d+\s*min/i.exec(s)?.[0].replace(/\s+/g, " ").replace("~ ", "~");
  const base = s.replace(/\s*\([^)]*\)/g, "").trim() || s;
  return { src: clip(base, 20), delay: `${t("atraso", "delayed")}${mins ? ` ${mins}` : ""}` };
}

export interface ToolInfo { src: string; delay: string; missing: boolean; id: string; what: string }

/** What a tool call was about: the source system, the identifier (ticker, series…) and the route. A finished call
 *  whose route states no source says so ("fonte n/d") instead of passing the route off as the source. */
export function toolInfo(x: MdTool | undefined): ToolInfo {
  const inp = x?.input ?? {};
  if (!x) return { src: "", delay: "", missing: false, id: "", what: "" };
  const missing = x.ok === true && !x.source;
  const source = x.source ? srcParts(x.source) : { src: missing ? t("fonte n/d", "source n/a") : "", delay: "" };
  if (x.name === "api_get") {
    const path = String(inp.path ?? "");
    const [p, query] = path.split("?");
    const segs = p.replace(/^\/api\//, "").split("/").filter(Boolean).map((s) => { try { return decodeURIComponent(s); } catch { return s; } });
    const route = segs[0] ?? "api";
    let id = segs.slice(1).join("/");
    if (!id && query) {
      const q = new URLSearchParams(query);
      id = ["ticker", "tickers", "symbol", "symbols", "id", "ids", "series", "q", "code"].map((k) => q.get(k)).find(Boolean) ?? "";
    }
    return { ...source, missing, id: clip(id || route.toUpperCase(), 18), what: route };
  }
  if (x.name === "read_panel") return { ...source, missing, id: `${t("painel", "panel")} ${inp.slot ?? "?"}${x.fn ? ` ${x.fn}` : ""}`, what: t("painel", "panel") };
  if (x.name === "run_sql") return { ...(x.source ? srcParts(x.source) : { src: "QL", delay: "" }), missing: false, id: "SQL",
                                     what: x.rows != null ? `${x.rows} ${t("linhas", "rows")}` : "SQL" };
  return { ...srcParts(x.source || x.name || ""), missing: false, id: "", what: x.name ?? "" };
}

export function toolLabel(x: MdTool): string {
  const inp = x.input ?? {};
  const what = x.name === "api_get" ? inp.path : x.name === "run_sql" ? `SQL: ${String(inp.sql ?? "").replace(/\s+/g, " ").slice(0, 120)}`
    : x.name === "read_panel" ? `${t("painel", "panel")} ${inp.slot ?? "?"}${x.routes?.length ? ` (${x.routes.join(", ")})` : ""}` : x.name;
  return [x.n != null ? `T${x.n}` : null, what, x.source ? `${t("fonte", "source")} ${x.source}` : x.ok ? t("fonte n/d", "source n/a") : null,
          x.asof ? `${t("data", "as of")} ${x.asof}` : null,
          x.rows != null ? `${x.rows} ${t("linhas", "rows")}` : null, x.ms != null ? `${x.ms} ms` : null, x.error ? `${t("erro", "error")}: ${x.error}` : null]
    .filter(Boolean).join(" · ");
}

/** "source · id · as-of" of a call, the first line of its citation chip's tooltip; a disclosed delay stays in it. */
export function citeHead(x: MdTool): string {
  const info = toolInfo(x);
  return [info.src ? `${info.src}${info.delay ? ` (${info.delay})` : ""}` : "", info.id, shortDate(x.asof)].filter(Boolean).join(" · ");
}

/** [T1, T3] → one small numbered chip per call. The tooltip carries "source · id · as-of" and the full call; a failed
 *  call is drawn red, a delayed source in the warning colour, a call with no stated source with a dashed edge, a
 *  citation with no matching call (once the answer is complete) struck through. */
function toolChips(raw: string, o: MdOpts): Node[] {
  const ns = [...new Set([...raw.matchAll(/\d+/g)].map((m) => Number(m[0])))];
  return ns.map((n) => {
    const tool = o.tools?.find((x) => x.n === n);
    const info = tool ? toolInfo(tool) : null;
    // No recorded call: still loading while the answer streams, an invalid citation once it is complete.
    const state = !tool ? (o.final ? "ai-sc-bad" : "ai-sc-run") : tool.ok === undefined ? "ai-sc-run" : tool.ok ? "" : "ai-sc-x";
    const cls = ["ai-sc", state, info?.delay ? "ai-sc-dl" : "", info?.missing ? "ai-sc-nd" : ""].filter(Boolean).join(" ");
    const title = tool ? `${citeHead(tool)}\n${toolLabel(tool)}`
      : `T${n} — ${o.final ? t("citação sem consulta correspondente", "citation with no matching call") : t("consulta ainda não registrada", "call not recorded yet")}`;
    const go = () => { if (tool || !o.final) o.onTool?.(n); };
    return el("span", { class: cls, title, role: "button", tabindex: "0", "aria-label": `${t("fonte", "source")} ${n}: ${title.split("\n")[0]}`,
                        onclick: (e: Event) => { e.stopPropagation(); go(); },
                        onkeydown: (e: KeyboardEvent) => { if (e.key === "Enter") go(); } }, String(n));
  });
}

// ------------------------------------------------------------------ screen actions (ASK opens panels)

/** ASK asks the shell to open a panel through this window event: a View can only run commands in its own panel,
 *  and the panel manager lives in main.ts, which listens for it. The listener runs synchronously and fills in
 *  `handled` and `result` (null/absent result = the command did not open). No listener (a build without the wiring,
 *  or a popped-out window) leaves `handled` unset and ASK falls back to a button. */
export const ASK_OPEN_EVENT = "pbb:ask-open";
export interface AskOpenDetail {
  command: string;
  /** "active": the active panel unless it is in `avoid` (the ASK panel itself, panels this answer opened); else new. */
  where: "active" | "new";
  avoid: number[];
  handled?: boolean;
  result?: { panelId: number; undo(): void } | null;
}

/** RTN and its aliases (routines.ts register()). */
const RTN_NAMES = new Set(["RTN", "ROUTINES", "ROTINAS"]);

function hostOpen(command: string, where: "active" | "new", avoid: number[]): AskOpenDetail {
  const d: AskOpenDetail = { command, where, avoid };
  // RTN runs the user's routines: never opened from a model-proposed command (the worker refuses it too, ai.py
  // _NOT_AUTOMATION); routines.ts dispatches this event itself for its own steps, so the guard lives here.
  if (command.trim().toUpperCase().split(/\s+/).slice(0, 3).some((w) => RTN_NAMES.has(w))) {
    d.handled = true;
    d.result = null;
    return d;
  }
  window.dispatchEvent(new CustomEvent<AskOpenDetail>(ASK_OPEN_EVENT, { detail: d }));
  return d;
}

/** ASK builds a whole workspace (open_workspace, docs/ai-screens.md §1) through this window event, handled in main.ts
 *  where the workspaces live. ASK parses the commands (an unparseable one, or RTN/ASK, is left out and reported); the
 *  host stores a user workspace from the contexts under a free name and adds its tab WITHOUT switching to it (switching
 *  disposes the ASK panel, which would cut the answer). op "find": the workspace `name` already exists (a replayed
 *  answer) → the same result for it, else null. No listener (a popped-out window) leaves `handled` unset. */
export const ASK_WORKSPACE_EVENT = "pbb:ask-workspace";
export interface AskWorkspacePanel { command: string; ctx: Ctx; group: string | null }
export interface AskWorkspaceResult {
  name: string;
  /** Panels in the workspace (0 = nothing was created). */
  created: number;
  skipped: string[];
  /** Switches to the workspace (disposes the ASK panel). */
  open(): void;
  /** Removes the workspace and its tab; asks first when it changed since. false = the user kept it. */
  undo(): boolean;
  exists(): boolean;
}
export interface AskWorkspaceDetail {
  op: "create" | "find";
  name: string;
  layout: string;
  panels: AskWorkspacePanel[];
  skipped: string[];
  handled?: boolean;
  result?: AskWorkspaceResult | null;
}
/** Functions a workspace from ASK never holds (the worker refuses them too): the user's routines and ASK itself. */
const WS_REFUSED = new Set([...RTN_NAMES, "ASK", "IA", "AI"]);
/** The workspace each open_workspace action created, by tool call id (a replay finds it under its final name). */
const WS_MADE_KEY = "pbb.ask.ws.made";

function hostWorkspace(op: "create" | "find", name: string, layout: string, entries: { command: string; group: string | null }[]): AskWorkspaceDetail {
  const panels: AskWorkspacePanel[] = [];
  const skipped: string[] = [];
  for (const x of entries) {
    const p = parse(x.command);
    if (p.kind !== "fn" || WS_REFUSED.has(p.ctx.fn)) { skipped.push(x.command); continue; }
    panels.push({ command: x.command, ctx: p.ctx, group: x.group && /^[A-F]$/.test(x.group) ? x.group : null });
  }
  const d: AskWorkspaceDetail = { op, name, layout, panels, skipped };
  window.dispatchEvent(new CustomEvent<AskWorkspaceDetail>(ASK_WORKSPACE_EVENT, { detail: d }));
  return d;
}

/** Tools that drive screens or put a chart / table / follow-up chips in the answer rather than fetch data: no
 *  citation number, not listed under Sources. */
const ACTION_TOOLS = new Set(["suggest_command", "open_panel", "open_layout", "open_workspace", "show_chart", "show_table", "suggest_followups", "build_panel", "edit_workspace", "thesis_review", "propose_thesis_review"]);
const isAction = (name?: string) => !!name && ACTION_TOOLS.has(name);

/** First sentence (or clause before ':'/';') of a help text, for the platform catalogue. */
function firstLine(s: string, n = 110): string {
  const x = s.replace(/\s+/g, " ").trim();
  const m = /[.;:](\s|$)/.exec(x);
  const y = m ? x.slice(0, m.index) : x;
  return y.length > n ? `${y.slice(0, n - 1)}…` : y;
}

/** The registry as ASK's platform catalogue (mnemonic, title, one line, needs a security), in the UI language.
 *  Internal entries (FUNDO, SCREEN.OPEN…) are left out; the worker sorts and clips it to stay < 3k tokens. */
function functionCatalogue(): { name: string; title: string; line: string; sec: boolean }[] {
  return [...registry.values()]
    .filter((d) => !d.name.includes(".") && !/^\(intern/i.test(d.usage) && d.name !== "FUNDO")
    .map((d) => ({ name: d.name, title: t(...d.title), line: firstLine(t(...d.help)), sec: !!d.needsSecurity }));
}

// ------------------------------------------------------------------ step timeline (top of each ASK answer)

type Outcome = "ok" | "error" | "stopped";
const secs = (ms: number) => `${num(ms / 1000, ms < 10_000 ? 1 : 0)} s`;
const nSteps = (n: number) => `${n} ${n === 1 ? t("etapa", "step") : t("etapas", "steps")}`;

/** What a data call asked for, as its step row shows it. */
function stepWhat(x: MdTool): string {
  const inp = x.input ?? {};
  if (x.name === "api_get") return String(inp.path ?? "");
  if (x.name === "run_sql") return `SQL: ${String(inp.sql ?? "").replace(/\s+/g, " ").slice(0, 160)}`;
  if (x.name === "read_panel") return `${toolInfo(x).id}${x.routes?.length ? ` (${x.routes.join(", ")})` : ""}`;
  return toolInfo(x).what || x.name || "";
}

/** The answer's steps: while it runs, a pill (agent-state orb + what is happening now, steps so far, elapsed time);
 *  when done, one quiet line "Finished · N steps · S s" (answers from history: "N steps") with the orb at rest.
 *  Expands to one row per data call: status dot, citation number, source, what was queried, as-of date, error text.
 *  `onState` hears every orb state change (ASK's mascot follows the live answer). */
function stepsView(onState?: (s: OrbState) => void) {
  let tools: MdTool[] = [];
  let live = t("pensando…", "thinking…");
  let ms: number | null = null;
  let done: { outcome: Outcome; ms: number | null } | null = null;
  let open = false;
  const orb = createOrb("thinking", { size: 26, decorative: true });
  const label = el("span", { class: "ai-steps-t" });
  const head = el("button", { class: "ai-steps-h ai-run", type: "button", "aria-expanded": "false",
                              onclick: () => { if (data().length) { open = !open; paint(); } } },
    orb.el, label, icon("caret", "ai-steps-c", 1.8)) as HTMLButtonElement;
  const setState = (s: OrbState, tone?: Parameters<typeof orb.set>[1]) => { orb.set(s, tone); onState?.(s); };
  const list = el("div", { class: "ai-steps-l", hidden: true });
  const root = el("div", { class: "ai-steps" }, head, list);
  const data = () => tools.filter((x) => !isAction(x.name));
  function paint() {
    const xs = data();
    const n = xs.length;
    head.classList.toggle("ai-run", !done);
    if (!done) {
      label.replaceChildren(live, el("span", { class: "ai-steps-n" }, [n ? nSteps(n) : "", ms != null && ms >= 1000 ? secs(ms) : ""].filter(Boolean).map((s) => ` · ${s}`).join("")));
      head.title = t("Etapas desta resposta", "Steps of this answer");
    } else {
      const failed = xs.some((x) => x.ok === false);
      const word = done.outcome === "ok" ? t("Concluído", "Finished") : done.outcome === "stopped" ? t("Interrompido", "Stopped") : t("Com erro", "Failed");
      label.textContent = done.ms == null ? nSteps(n) : [word, ...(n ? [nSteps(n)] : []), secs(done.ms)].join(" · ");
      head.title = failed ? t("Algumas consultas falharam: abra para ver", "Some calls failed: open to see them") : n ? t("Ver as etapas", "Show the steps") : "";
    }
    root.hidden = !!done && done.ms == null && !n;  // history without data calls: nothing to show
    head.classList.toggle("ai-has", n > 0);
    head.setAttribute("aria-expanded", String(open && n > 0));
    list.hidden = !(open && n > 0);
    if (list.hidden) return;
    list.replaceChildren(...xs.map((x) => {
      const info = toolInfo(x);
      return el("div", { class: `ai-step${x.ok === false ? " ai-step-x" : ""}`, "data-n": x.n ?? "", title: toolLabel(x) },
        el("i", { class: `dot ${x.ok === undefined ? "ai-live" : x.ok ? "ok" : "bad"}` }),
        el("span", { class: `ai-sc ai-sc-static${x.ok === false ? " ai-sc-x" : ""}` }, x.n != null ? String(x.n) : "·"),
        el("span", { class: `ai-step-src${info.missing ? " ai-step-nd" : ""}` }, x.source || info.src || x.name || ""),
        el("span", { class: "ai-step-q" }, stepWhat(x)),
        el("span", { class: "ai-step-d" }, [shortDate(x.asof), x.ms != null ? `${x.ms} ms` : ""].filter(Boolean).join(" · ")),
        x.error ? el("span", { class: "ai-step-err" }, x.error) : null);
    }));
  }
  paint();
  return {
    el: root,
    live(text: string) { if (text && text !== live) { live = text; if (!done) paint(); } },
    /** What the agent is doing now (the orb's state) while the answer runs. */
    state(s: OrbState) { if (!done) setState(s); },
    tick(elapsed: number) { ms = elapsed; if (!done) paint(); },
    set(xs: MdTool[]) { tools = xs; paint(); },
    finish(outcome: Outcome, elapsed: number | null) {
      done = { outcome, ms: elapsed };
      const failed = data().some((x) => x.ok === false);
      setState(outcome === "ok" ? "done" : outcome === "stopped" ? "idle" : "error", outcome === "ok" && failed ? "attention" : undefined);
      if (elapsed == null) orb.hold();  // from history: a still frame
      paint();
    },
    /** A citation chip was clicked: open the list and flash the call's row. */
    focus(n: number) {
      open = true;
      paint();
      const row = list.querySelector(`[data-n="${n}"]`) as HTMLElement | null;
      if (!row) return;
      row.classList.add("ai-flash");
      row.scrollIntoView({ block: "nearest", behavior: "smooth" });
      setTimeout(() => row.classList.remove("ai-flash"), 1400);
    },
  };
}

// ------------------------------------------------------------------ output canvas (wide ASK panel)

/** One thing the canvas can show: a chart or table of the thread, or an AI panel draft (build_panel). `render` runs
 *  the first time the item is shown and its node is kept. */
export interface CanvasItem { id: string; title: string; icon: "chart" | "table" | "canvas" | "panel"; render: () => HTMLElement }

/** The pane at the right of a wide thread: a header with one tab per item and a close button, the selected item's
 *  node below. Self-contained: add(item), select(id), clear(), show(visible). */
function outputCanvas(cb: { onSelect: (id: string | null) => void; onClose: () => void }) {
  const items: CanvasItem[] = [];
  const nodes = new Map<string, HTMLElement>();
  let sel: string | null = null;
  let shown = false;
  const tabs = el("div", { class: "seg sm ai-cv-tabs", role: "tablist", "aria-label": t("Saídas da conversa", "Thread outputs") });
  const body = el("div", { class: "ai-cv-b", role: "tabpanel" });
  const root = el("section", { class: "ai-cv", hidden: true, "aria-label": t("Saídas da conversa", "Thread outputs") },
    el("div", { class: "ai-cv-h" }, tabs, el("span", { class: "tb-spacer" }),
      el("button", { class: "ibtn", title: t("Fechar o painel de saídas (gráficos e tabelas voltam para a conversa)", "Close the outputs pane (charts and tables go back into the thread)"),
                     "aria-label": t("Fechar o painel de saídas", "Close the outputs pane"), onclick: () => cb.onClose() }, icon("close", "", 1.7))),
    body);
  const paint = () => {
    tabs.replaceChildren(...items.map((it) => el("button", { role: "tab", "aria-selected": String(it.id === sel), title: it.title, onclick: () => canvas.select(it.id) },
      icon(it.icon, "", 1.6), el("span", {}, it.title))));
    if (!shown) return;
    const it = items.find((x) => x.id === sel);
    if (!it) { body.replaceChildren(); return; }
    let n = nodes.get(it.id);
    if (!n) { n = it.render(); nodes.set(it.id, n); }
    if (body.firstChild !== n || body.childNodes.length !== 1) body.replaceChildren(n);
    (tabs.querySelector('[aria-selected="true"]') as HTMLElement | null)?.scrollIntoView({ block: "nearest", inline: "nearest" });
  };
  const canvas = {
    el: root,
    get size() { return items.length; },
    get selected() { return sel; },
    add(it: CanvasItem, select = true) { items.push(it); if (select) canvas.select(it.id); else paint(); },
    select(id: string) { if (!items.some((x) => x.id === id)) return; sel = id; paint(); cb.onSelect(id); },
    clear() { items.length = 0; nodes.clear(); sel = null; paint(); cb.onSelect(null); },
    show(on: boolean) { shown = on; root.hidden = !on; paint(); },
  };
  return canvas;
}

// ------------------------------------------------------------------ consent (AF-5.0)

/** The consent step before any data goes to the AI provider (Anthropic or OpenAI, each with its own consent). Worker: GET /api/ai/status → consent { given, at, version,
 *  required_version }, POST /api/ai/consent { accept }, and HTTP 403 { code: "consent_required" } from every model
 *  route without it. A worker without the field (older) has no gate: needsConsent is then false. */
const CONSENT_FLAG = "pbb.ask.consent.open";
const CONSENT_EVENT = "pbb:ask-consent";
/** The worker refused a model call for want of consent (an HTTP 403 ApiError or a stream error event). */
export function isConsentError(e: unknown): boolean {
  const x = e as any;
  return x?.code === "consent_required" || x?.body?.code === "consent_required";
}
/** True when the status says consent is required and not given yet. */
export const needsConsent = (st: any): boolean => !!st?.consent && st.consent.given === false;
/** Show ASK's consent card: an ASK panel of this window takes it through an event; with none, the flag waits for the
 *  next ASK render (the same way as pbb.ask.pending) and ASK is opened. */
export function openConsent(): void {
  const d: { handled?: boolean } = {};
  window.dispatchEvent(new CustomEvent(CONSENT_EVENT, { detail: d }));
  if (d.handled) return;
  try { sessionStorage.setItem(CONSENT_FLAG, "1"); } catch { /* storage off: ASK opens without the card; Send shows it */ }
  if (!hostOpen("ASK", "new", []).handled) toast(t("Digite ASK na barra de comando", "Type ASK in the command bar"));
}
function takeConsentFlag(): boolean {
  try {
    const on = sessionStorage.getItem(CONSENT_FLAG) === "1";
    sessionStorage.removeItem(CONSENT_FLAG);
    return on;
  } catch {
    return false;
  }
}
/** The short line shown where a model call was refused for want of consent; `open` replaces the default (open ASK's card). */
export function consentLine(open?: () => void): HTMLElement {
  return el("div", { class: "note warn ai-consent-line", role: "status" },
    el("span", {}, t("A IA precisa do seu consentimento.", "AI needs your consent.")), " ",
    el("button", { class: "btn sm", onclick: () => (open ?? openConsent)() }, t("Ver e concordar", "Review and agree")));
}

/** What the consent covers, in plain words (the card and the Settings collapsible show the same text). */
const decl = (who: string, family: string): { h: [string, string]; items: [string, string][] }[] => [
  { h: [`O que é enviado à ${who}, quando você pergunta`, `What is sent to ${who} when you ask`], items: [
    ["Sua pergunta.", "Your question."],
    ["O contexto do terminal para respondê-la: a função e o ativo do painel, os comandos dos painéis na tela e os anexos que você incluir.",
     "The terminal context needed to answer it: the function and security in the panel, the commands of the panels on screen and the attachments you add."],
    ["Os dados que o assistente lê no terminal para responder: dados de mercado e públicos; sua carteira e outros dados pessoais só se você ligar “Permitir acesso à carteira” em Ajustes.",
     "The data the assistant reads from the terminal to answer: market and public data; your portfolio and other personal data only if you turn on “Allow portfolio access” in Settings."],
    ["Documentos que você pedir para resumir.", "Documents you ask it to summarise."],
    ["As notas que você salvou na memória do ASK.", "Notes you saved in ASK memory."],
    ["Manchetes e resumos de notícias, se você ligar a classificação ou a tradução por IA em NEWS: com elas ligadas, isso acontece sozinho enquanto um painel de notícias está aberto.",
     "News headlines and summaries, if you turn on AI rating or translation in NEWS: with those on, it happens by itself while a news panel is open."]] },
  { h: ["O que não é enviado", "What is not sent"], items: [
    ["Chaves de API e dados da conta.", "API keys and account data."],
    ["Nada dos painéis marcados como pessoais, a menos que você permita.", "Nothing from panels marked personal, unless you allow it."],
    ["Nada mais por conta própria: fora as notícias acima, uma chamada de IA só acontece quando você pede.",
     "Nothing else by itself: apart from the news above, an AI call happens only when you ask."]] },
  { h: ["Como", "How"], items: [
    [`Por HTTPS, com a sua própria chave da ${who}, cobrada a você. A ${who} (a empresa por trás do ${family}) trata os dados segundo os próprios termos e política de privacidade: veja os termos da ${who}.`,
     `Over HTTPS, with your own ${who} API key, billed to you. ${who} (the company behind ${family}) handles the data under its own terms and privacy policy: see ${who}’s terms.`],
    ["O consentimento vale para este provedor: ao trocar de provedor em Conectar IA, o PersonalBB pede de novo.",
     "Consent covers this provider: when you switch provider in Connect AI, PersonalBB asks again."],
    ["As conversas ficam guardadas neste computador (ASK → Histórico) e podem ser apagadas lá.",
     "Conversations are stored on this computer (ASK → History) and can be deleted there."]] },
  { h: ["Retirar o consentimento", "Withdrawing consent"], items: [
    ["Você pode retirar o consentimento em ASK → Ajustes a qualquer momento.", "You can withdraw consent in ASK → Settings at any time."]] },
];
function declaration(): HTMLElement {
  return el("div", { class: "ai-decl" }, ...decl(vendor.name, vendor.family).map((s) => el("div", { class: "ai-decl-s" },
    el("div", { class: "cap ai-decl-h" }, t(...s.h)),
    el("ul", { class: "ai-decl-l" }, ...s.items.map((i) => el("li", {}, t(...i)))))));
}

// ------------------------------------------------------------------ shared bits

const usd = (x: number | null | undefined) => (x == null ? "—" : `US$ ${num(x, x < 0.1 ? 4 : 2)}`);

/** The provider in use, as the last status read reported it (a worker without `providers`: Anthropic). */
const vendor = { id: "anthropic", name: "Anthropic", family: "Claude", label: "Anthropic (Claude)" };
const activeProvider = (st: any): any => (st?.providers ?? []).find((p: any) => p.active) ?? null;
/** The label of the model that answers (the active provider's), for the status line and the side bar. */
function mainModel(st: any): string {
  const p = activeProvider(st);
  if (p) return p.models?.find((m: any) => m.id === p.model)?.label ?? p.model;
  return st.models.find((x: any) => x.id === st.settings.model)?.label ?? st.settings.model;
}

async function aiStatus(signal?: AbortSignal): Promise<any> {
  const st = await api("/api/ai/status", { signal });
  const p = activeProvider(st);
  const own = p?.id === "openai";
  Object.assign(vendor, { id: own ? "openai" : "anthropic", name: own ? "OpenAI" : "Anthropic", family: own ? "GPT" : "Claude",
                          label: p?.label ?? "Anthropic (Claude)" });
  return st;
}

function overlay(v: View, title: string, body: Node, actions: Node[] = [], host: HTMLElement = v.body): HTMLElement {
  if (host === v.body) v.body.style.position = "relative";
  const box = el("div", { class: "ai-overlay" },
    el("div", { class: "ai-overlay-h" }, el("b", {}, title), el("span", { class: "tb-spacer" }), ...actions,
      el("button", { class: "btn", onclick: () => box.remove() }, t("Fechar", "Close"))),
    el("div", { class: "ai-overlay-b" }, body));
  host.append(box);
  return box;
}

/** The "AI is not connected" card: its button opens the Conectar IA dialog; `onDone` runs once a provider is connected. */
function noKey(onDone?: () => void): HTMLElement {
  return aiKeyCard({ onDone,
    why: t("A IA (ASK, resumos de documentos e notícias) usa a sua chave; custo por uso.", "AI (ASK, document and news summaries) uses your key; pay per use.") });
}

// ------------------------------------------------------------------ ASK

const PRESETS_SEC: [string, string, (s: string) => string][] = [
  ["Resumo da empresa", "Company primer", (s) => `Faça um resumo de ${s}: o que a empresa faz, desempenho da ação em 1 ano, múltiplos contra os pares, últimos resultados e proventos, e os principais riscos.`],
  ["Preparar resultado", "Earnings prep", (s) => `Prepare-me para o próximo resultado de ${s}: últimos trimestres (receita, EBITDA, lucro, margens), tendência, consenso se houver, proventos e o que observar.`],
  ["Pós-evento", "Post-event", (s) => `Quais foram os últimos fatos relevantes e comunicados de ${s}, e como o preço reagiu a cada um?`],
  ["Pares", "Peers", (s) => `Compare ${s} com os pares em múltiplos, rentabilidade, endividamento e retorno em 1 ano.`],
  ["Riscos", "Risks", (s) => `Quais os principais riscos de ${s} hoje (alavancagem, liquidez, volatilidade, eventos recentes, aluguel de ações)?`],
];
const PRESETS_GEN: [string, string, string][] = [
  ["O que mudou hoje", "What moved today", "O que mudou hoje no mercado brasileiro? Ibovespa, câmbio, juros (DI), maiores altas e baixas e as notícias que importam."],
  ["Juros e Copom", "Rates & Copom", "Onde estão a Selic, a curva DI e a trajetória implícita para as próximas reuniões do Copom? O que o Focus espera?"],
  ["Panorama global", "Global markets", "Resuma os mercados globais hoje: principais índices, juros dos EUA, dólar e commodities."],
  ["O que a plataforma tem", "What the platform offers", "O que o PersonalBB tem de melhor para análise de ações, volatilidade e juros? Agrupe as funções por tarefa, com o comando de cada uma, e abra a mais útil para começar."],
];

/** ASK memory (AF-5.1): notes the user dismissed, per conversation (normalised), so a replay does not offer them again. */
const MEM_DISMISSED_KEY = "pbb.ask.memory.dismissed";
const memKey = (s: string) => s.trim().replace(/\s+/g, " ").toLowerCase();

/** Changes listed under "What's New"; bump NEWS_ID when adding one so the orange dot comes back. */
const NEWS_ID = "2026-11-16.1";
const WHATS_NEW: [string, string, string][] = [
  ["2026-11-16", "Colunas por fórmula no W: em Colunas, descreva uma coluna em palavras (“dívida líquida sobre EBITDA”, “potencial até o preço-alvo”) e a IA escreve uma fórmula sobre os campos do monitor; você vê a fórmula com os nomes dos campos e uma prévia com os ativos da lista, edita se quiser (ou escreve à mão, sem IA) e só então Salva. A coluna é calculada sem nova chamada de IA, ordena, exporta e conta nas 14 colunas; o cabeçalho tem a marca fx.",
   "Formula columns in W: in Columns, describe a column in words (“net debt over EBITDA”, “upside to the target price”) and AI writes a formula over the monitor's fields; you see the formula with the fields' names and a preview on the list's securities, edit it if you like (or write it by hand, no AI) and only then Save. The column is computed with no further AI call, sorts, exports and counts toward the 14 columns; its header carries the fx mark."],
  ["2026-11-14", "Relatórios de pesquisa (RPT): RPT WEGE3 mostra o orçamento (as seções, os modelos e o custo até o teto por relatório) e nada é gasto até Iniciar. Analistas de fundamentos, valuation, notícias e mercado leem a empresa com os dados do terminal, um analista de risco junta o que acharam, otimista e pessimista debatem e um resumo fecha; você vê cada agente trabalhando e o gasto contra o teto, e Parar guarda o que estiver pronto. RPT sozinho é a biblioteca; um relatório reabre sem nova chamada de IA, com citações numeradas e a lista de fontes.",
   "Research reports (RPT): RPT WEGE3 shows the quote (the sections, the models and the cost up to the per-report ceiling) and nothing is spent until Start. Fundamentals, valuation, news and market analysts read the company from the terminal's data, a risk analyst pulls their findings together, a bull and a bear argue and a summary closes it; you watch each agent work and the spend against the ceiling, and Stop keeps what is finished. RPT alone is the library; a report reopens without another AI call, with numbered citations and the list of sources."],
  ["2026-11-12", "Memória do ASK: quando você diz uma preferência (“use sempre números dos últimos 12 meses”, “respondo em inglês”), o ASK pode propor uma nota: o chip “Lembrar: …” tem Salvar e Dispensar, e nada é guardado sem o seu clique. Notas salvas (até 40, 200 caracteres cada) vão com as próximas perguntas e não ampliam o que o ASK pode ler ou fazer. Em Ajustes → Memória: interruptor, lista (editar, desligar uma nota, excluir) e Adicionar nota.",
   "ASK memory: when you state a preference (“always use last-twelve-month figures”, “I answer in English”), ASK may propose a note: the “Remember: …” chip has Save and Dismiss, and nothing is kept without your click. Saved notes (up to 40, 200 characters each) go with your next questions and do not widen what ASK may read or do. In Settings → Memory: the switch, the list (edit, turn a note off, delete) and Add a note."],
  ["2026-11-12", "Consentimento antes de usar a IA: na primeira pergunta o ASK mostra o que é enviado à Anthropic (e o que não é) e só segue depois do seu “Concordo”; retire em Ajustes → Privacidade. Novos limites em Ajustes: IA em segundo plano (desligada; ainda nada a usa) e teto por relatório de pesquisa. Uma resposta interrompida agora conta só o que foi escrito até você parar. Conversas longas resumem os turnos antigos para gastar menos (uma nota discreta avisa).",
   "Consent before using AI: on the first question ASK shows what is sent to Anthropic (and what is not) and goes on only after your “I agree”; withdraw it in Settings → Privacy. New limits in Settings: background AI (off; nothing uses it yet) and a ceiling per research report. A stopped answer now counts only what was written before you stopped. Long threads summarise their older turns to spend less (a quiet note says so)."],
  ["2026-11-12", "Telas inteiras: peça “monte uma mesa para o resultado da PETR4” e o ASK cria um workspace numa aba nova (gráfico, demonstrações, notícias… vinculados entre si e, se preciso, o rascunho do painel de IA que ele montou), sem trocar de tela; o chip na resposta tem Abrir e Desfazer. Pergunte sobre um painel aberto pelo menu ⋮ dele → Perguntar à IA sobre este painel. Texto que não é comando na linha de comando (várias palavras) vai para o ASK com Enter.",
   "Whole screens: ask “set up a desk for PETR4's earnings” and ASK creates a workspace in a new tab (chart, financials, news… linked together and, when needed, the AI panel draft it built), without switching screens; the chip in the answer has Open and Undo. Ask about an open panel from its ⋮ menu → Ask AI about this panel. Text that is not a command on the command line (several words) goes to ASK with Enter."],
  ["2026-11-12", "Painéis de IA: peça “monte um painel com as margens da PETR4, os proventos e a curva do Brent” e o ASK monta um rascunho no painel de saídas (KPIs, gráficos, tabelas, texto e funções do terminal ao vivo). Salvar o leva à biblioteca AIP; AIP <id> o abre como tela, que se atualiza sem chamar a IA. Para mudar um painel: Editar com ASK, descreva a mudança e salve como nova versão.",
   "AI panels: ask “build me a panel with PETR4's margins, its dividends and the Brent curve” and ASK lays out a draft in the outputs pane (KPIs, charts, tables, text and live terminal functions). Save puts it in the AIP library; AIP <id> opens it as a screen that refreshes without any AI call. To change a panel: Edit with ASK, describe the change and save it as a new version."],
  ["2026-11-12", "ASK de cara nova: o início é a caixa de pergunta com sugestões e conversas recentes; cada resposta mostra as etapas (“Concluído · 4 etapas · 38 s”, clique para a lista de consultas); as fontes viram chips numerados (passe o mouse para fonte · ativo · data); com o painel largo, gráficos e tabelas ficam num painel de saídas à direita.",
   "ASK redesigned: the home is the question box with suggested starts and recent threads; each answer shows its steps (“Finished · 4 steps · 38 s”, click for the list of calls); sources become numbered chips (hover for source · id · date); in a wide panel, charts and tables sit in an outputs pane at the right."],
  ["2026-11-10", "Workflows prontos (Analisar empresa com $TICKER, Resultado e opções, Macro, Triagem técnica, Triagem EUA por XBRL) e o ASK conhece as funções novas: SCORE, FFLD, DCFMC (Monte Carlo do DCF), XSCR, CFTC, TSCR, OPTA, OSTR, ERNM, NSIG, SURP, AUCT, SDIAG.",
   "Ready-made workflows (Analyse a company with $TICKER, Earnings and options, Macro, Technical screen, US XBRL screen), and ASK knows the new functions: SCORE, FFLD, DCFMC (DCF Monte Carlo), XSCR, CFTC, TSCR, OPTA, OSTR, ERNM, NSIG, SURP, AUCT, SDIAG."],
  ["2026-11-10", "Gráficos e tabelas na resposta (com Exportar CSV e Abrir como painel), perguntas sugeridas para continuar, e o ASK enxerga os painéis abertos: “compare estes dois gráficos” lê os dados de cada painel (os pessoais só com a carteira permitida).",
   "Charts and tables in the answer (with Export CSV and Open as panel), suggested follow-up questions, and ASK sees the open panels: “compare these two charts” reads each panel's data (personal ones only with portfolio access allowed)."],
  ["2026-11-10", "Workflows seus: roteiros com parâmetros ($TICKER, $PERIOD…) e etapas, criados à mão ou com Salvar conversa (a IA resume a conversa; você revisa). Importar/exportar em JSON.",
   "Your own workflows: scripts with parameters ($TICKER, $PERIOD…) and steps, made by hand or with Save thread (AI distils the thread; you review). Import/export as JSON."],
  ["2026-10-31", "Tema Moderno: o ASK vira um chat (Histórico / Nova, VOCÊ / IA, copiar e gerar de novo em cada resposta) com modo de resposta: Normal, Rápido (modelo mais barato) ou Profundo (mais esforço).",
   "Modern theme: ASK becomes a chat (History / New, YOU / AI, copy and regenerate on each answer) with an answer mode: Normal, Fast (cheapest model) or Deep (more effort)."],
  ["2026-10-31", "O ASK abre telas de verdade: peça “abre o gráfico da VALE3 com IFR” e o painel abre ao lado, com um chip “Abriu …” e Desfazer. Vários de uma vez (até 4) também. Desligue em Ajustes → Executar ações automaticamente para voltar aos botões.",
   "ASK opens screens for real: ask “open the VALE3 chart with RSI” and the panel opens beside it, with an “Opened …” chip and Undo. Several at once (up to 4) too. Turn off Settings → Run actions automatically to get buttons instead."],
  ["2026-10-31", "Pergunte sobre a própria plataforma (“o que tem para volatilidade?”, “como comparo duas ações?”): o ASK conhece o catálogo de funções do terminal, incluindo GARCH, VOLS, REGM, COT e os indicadores, Replay e Paper do CHART.",
   "Ask about the platform itself (“what is there for volatility?”, “how do I compare two stocks?”): ASK knows the terminal's function catalogue, including GARCH, VOLS, REGM, COT and CHART's indicators, Replay and Paper."],
  ["2026-10-29", "Nova tela do ASK: barra lateral (Nova conversa, Workflows, Histórico, Ajustes), que recolhe em ícones com «, e a caixa de pergunta no centro.",
   "New ASK screen: a side bar (New Thread, Workflows, History, Settings) that collapses to icons with «, and the question box in the centre."],
  ["2026-10-29", "Fontes no texto: cada número traz um chip [fonte · ativo · data] ligado à consulta que o gerou ([T1], [T2]…). Passe o mouse para ver a chamada; “Fontes (n)” lista todas.",
   "In-text sources: each figure carries a [source · id · date] chip tied to the query behind it ([T1], [T2]…). Hover for the call; “Sources (n)” lists them all."],
  ["2026-10-29", "Otimizar reescreve a pergunta para ficar mais específica, com o modelo mais barato configurado; o custo entra no teto diário.",
   "Optimize rewrites the question to be more specific with the cheapest configured model; the cost counts toward the daily ceiling."],
  ["2026-10-29", "Anexar (clipe): inclua outro ativo ou uma lista do W como contexto da pergunta.",
   "Attach (paperclip): add another security or a W list as context for the question."],
  ["2026-10-29", "Conversa: botão ↓ para voltar à última mensagem e caixa “Pergunte mais” fixa no rodapé.",
   "Thread: a ↓ button jumps back to the latest message and the “Ask Follow Up” box stays pinned at the bottom."],
];

const GUIDE_PT = `## O que o ASK faz
Responde perguntas sobre empresas, mercados e macro consultando as funções do próprio terminal (cotações, demonstrações, proventos, curvas, séries do BCB, notícias…) e o cache local (o mesmo do QL). Também responde sobre a própria plataforma (que função faz o quê, como fazer X) a partir do catálogo de funções.

## Telas que o ASK abre
Peça “abre o gráfico da PETR4 com Bollinger” ou “monta PETR4 com gráfico, GARCH e notícias”: o painel abre na hora, num painel novo ao lado do ASK (até 4 de uma vez), e a conversa mostra um chip **Abriu …** com **Desfazer**. Em **Ajustes → Executar ações automaticamente** você desliga isso; aí as telas viram botões para clicar.

## Telas inteiras (workspaces)
Peça uma mesa de trabalho inteira (“monte uma mesa para o resultado da PETR4 com gráfico, demonstrações e notícias”): o ASK cria um **workspace** numa aba nova, com os painéis arrumados e vinculados (um ativo digitado num deles chega aos outros) e, quando nenhuma função mostra o que você pediu, o rascunho do painel de IA que ele montou na mesma resposta. A tela não troca sozinha (trocar fecharia o ASK e cortaria a resposta): o chip **Criou o workspace …** tem **Abrir** (quando a resposta termina) e **Desfazer** (exclui o workspace e a aba). Com as ações automáticas desligadas, ou numa conversa reaberta, o chip oferece **Criar workspace**. Um rascunho de painel dentro do workspace (**AIP DRAFT …**) tem **Salvar**; salvo, vira **AIP <id>** ali mesmo.

## Perguntar sobre um painel
No menu **⋮** de qualquer painel, **Perguntar à IA sobre este painel** abre o ASK com o chip “Painel 3: PETR4 CHART 1Y” na caixa (até 3 por pergunta); nada é enviado até você perguntar. O ASK lê os dados daquele painel; um painel pessoal (LEDGER, PORT, listas do W…) continua oculto sem a permissão da carteira, e o ASK diz por quê. Na linha de comando, texto que não é um comando (várias palavras, como “qual o dividend yield da VALE3”) vira **Perguntar ao ASK** e o Enter envia; perguntas terminadas em “?” continuam indo para o SEAR.

## Que dados usa
- Só os dados do PersonalBB: a API local, somente leitura, e o cache SQLite.
- Busca na web fica desligada, a menos que você ligue em Ajustes (US$ 0,01 por busca).
- **Anexar** (clipe) inclui outro ativo ou uma lista do W como contexto. Arquivos não são aceitos.

## Etapas e citações
Cada resposta começa com a linha de **etapas**: enquanto o ASK trabalha ela mostra o que está fazendo agora (“consultando cotação PETR4…”); no fim, “Concluído · N etapas · S s”. Clique para abrir a lista: uma linha por consulta, com o número, a fonte, o que foi pedido, a data dos dados e o erro quando falhou. Cada número no texto traz um chip numerado ligado à consulta que o gerou: passe o mouse para ver **fonte · ativo · data**, clique para abrir a etapa. Chip vermelho = consulta que falhou; amarelo = fonte com atraso. Se algo não estiver disponível, o ASK diz.

## Painéis de IA
Peça “monte um painel com…” e o ASK monta um rascunho de painel: blocos de KPI, gráfico, tabela, texto e funções do terminal ao vivo, todos com os dados do próprio terminal (a IA escreve só a especificação, nunca código). O rascunho aparece no painel de saídas com **Salvar**; depois, **Abrir como painel** abre **AIP <id>**, que se atualiza sem chamar a IA (AIP <id> VALE3 troca o ativo, quando o painel tem um). **AIP** sozinho é a biblioteca: abrir, renomear, apagar e **Editar com ASK**, que anexa o painel a uma pergunta — descreva a mudança (“troque o gráfico por barras”) e salve o novo rascunho como nova versão. Blocos com dados pessoais pedem a permissão da carteira.

## Relatórios de pesquisa
**RPT WEGE3** mostra o orçamento de um relatório sobre a empresa: as seções (fundamentos, valuation, notícias, mercado, riscos, otimista, pessimista e resumo), quem escreve cada uma, os modelos e o custo — “até US$ X (o teto), normalmente US$ Y”. Nada é gasto até você clicar em **Iniciar**. Enquanto roda, a coluna da esquerda mostra cada agente (na fila, trabalhando, pronto, falhou, pulado) com a consulta que está fazendo e o gasto contra o teto; as seções aparecem no documento conforme terminam. **Parar** (ou fechar o painel) interrompe e guarda o que estiver pronto como relatório parcial; o relatório também para sozinho quando a próxima chamada não caberia no teto (**Ajustes → Teto por relatório de pesquisa**). Um relatório roda por vez. **RPT** sozinho é a biblioteca (abrir, apagar); um relatório guardado reabre sem chamar a IA, com a navegação das seções à esquerda, citações numeradas (passe o mouse para fonte · consulta · data; clique para ir à linha em **Fontes**) e os gráficos e tabelas de cada seção. O ASK pode sugerir **RPT <ativo>**, mas nunca inicia um relatório sozinho. Não é recomendação de compra ou venda.

## Colunas por fórmula (W)
Em **W → Colunas → Colunas por fórmula**, descreva uma coluna (“dívida líquida sobre EBITDA”, “dividend yield menos a Selic”) e clique em **Criar**: uma chamada barata à IA escreve uma **fórmula** sobre os campos do monitor (só os nomes e tipos dos campos vão ao provedor de IA, nunca os seus ativos nem valores). Você vê o nome, a fórmula com os nomes dos campos, uma linha de explicação e uma prévia com os primeiros ativos da lista; **Editar fórmula** valida enquanto você digita e **Salvar** guarda a coluna — nada é salvo antes disso. Também dá para escrever a fórmula à mão, sem IA. A coluna é calculada pelo terminal, sem chamar a IA de novo, e se comporta como as demais (ordenar, exportar, ordem, limite de 14 colunas), com a marca **fx** no cabeçalho. As colunas por fórmula salvas são dados pessoais: o ASK só as lê com a permissão da carteira.

## Custos e teto
Cobrado por uso na sua chave de IA. O teto diário fica em **Ajustes**; o gasto do dia aparece na barra lateral e na linha de status. **Otimizar** usa o modelo mais barato e também conta no teto. O valor é uma estimativa pela tabela de preços publicada; antes de cada chamada o terminal reserva o pior caso e recusa a chamada se não couber no teto, e uma resposta interrompida conta só o que foi escrito até você parar (detalhes em **Ajustes → Política de custo**).

## Memória
Quando você conta uma preferência ou convenção duradoura (“use sempre números LTM”, “eu acompanho PETR4, VALE3 e ITUB4”, “prefiro tabelas”), o ASK pode **propor uma nota**: aparece o chip **Lembrar: …** com **Salvar** e **Dispensar**. Nada é guardado sem o seu clique; depois de salvar, o chip vira **Salvo · Desfazer**. As notas salvas (até 40, de 200 caracteres; só até 1.500 caracteres seguem a cada pergunta, as mais antigas ficam de fora) são enviadas ao provedor de IA com as próximas perguntas do ASK e valem como preferências suas: não ampliam o que ele pode ler ou fazer. Em **Ajustes → Memória** você liga ou desliga a memória, vê quanto cabe, edita (Enter salva, Esc cancela), desliga ou exclui cada nota e **adiciona notas** à mão. As notas ficam só neste computador. A memória vale para as perguntas do ASK, não para o SEAR, documentos nem workflows.

## Consentimento
Antes da primeira chamada de IA o ASK mostra o cartão **Antes de usar a IA**: o que é enviado ao provedor de IA quando você pergunta, o que não é, como, e que você pode retirar o consentimento. Enquanto você não concordar, nada é enviado: **Enviar** abre o cartão e, ao concordar, a pergunta segue. Em **Ajustes → Privacidade** você vê a data do consentimento, relê a declaração e pode retirá-lo. Resumo de documento, notícias, SQL e SEAR pedem o mesmo consentimento.

## Parar uma resposta
Uma resposta parada conta só o que foi escrito até o momento em que você parou (não mais o pior caso reservado).

## Privacidade da carteira
LEDGER, PORT, PERF, RISK, snapshots e alertas ficam de fora, a menos que você permita em Ajustes. Quando permitida, a carteira vai ao provedor de IA só nas perguntas que precisarem dela.

## Atalhos
- **PETR4 ASK** põe PETR4 no contexto; **ASK <pergunta>** pergunta direto.
- **Workflows** traz roteiros prontos (resumo da empresa, preparar resultado, juros e Copom…) e os seus: crie com parâmetros ($TICKER, $PERIOD…) e etapas, ou use **Salvar conversa** para a IA montar um a partir desta conversa (você revisa antes de salvar). Importar/Exportar em JSON.
- **Painéis na tela**: o ASK recebe a lista dos painéis abertos (função, ativo, opções — nunca os dados desenhados) e lê os dados de um painel quando você pede (“compare estes dois gráficos”). Painéis com dados pessoais (LEDGER, PORT, listas do W…) ficam ocultos sem a permissão da carteira.
- Respostas podem trazer **gráficos e tabelas** (Exportar CSV; **Abrir como painel** quando os dados vieram de uma rota conhecida) e **perguntas sugeridas** para continuar. Com o painel do ASK largo, eles ficam num **painel de saídas** à direita da conversa (uma aba por gráfico ou tabela; a resposta guarda um chip que o seleciona); feche-o para vê-los dentro da conversa e reabra pelo botão no topo da conversa.
- Enter envia, Shift+Enter quebra linha; o botão de enviar vira Parar durante a resposta.

## Conversa
O início traz a caixa de pergunta, sugestões para começar (as da empresa quando há um ativo em contexto) e as conversas recentes. A barra lateral traz **Nova conversa**, **Workflows**, **Histórico**, **Ajustes**, as últimas conversas e o gasto de hoje contra o teto. Em cada resposta, **copiar** e **gerar de novo** (pergunta outra vez, com o mesmo contexto, na mesma conversa). Na caixa: clipe (anexar), Workflows e Otimizar; o seletor ao lado de Enviar escolhe o modo da resposta: **Normal** (modelo e esforço dos Ajustes), **Rápido** (modelo mais barato, esforço baixo) e **Profundo** (modelo dos Ajustes com mais esforço, no mínimo alto). Voz e imagem ficam de fora: o ASK só lê os dados do terminal.
- Não há projetos nem armazenamento de arquivos.

Respostas de IA não são determinísticas e não são recomendação de investimento: confira as fontes.`;

const GUIDE_EN = `## What ASK does
It answers questions about companies, markets and macro by querying the terminal's own functions (quotes, financials, dividends, curves, BCB series, news…) and the local cache (the same one QL uses). It also answers questions about the platform itself (which function does what, how to do X) from the function catalogue.

## Screens ASK opens
Ask “open the PETR4 chart with Bollinger” or “set up PETR4 with chart, GARCH and news”: the panel opens at once, in a new panel beside ASK (up to 4 at a time), and the thread shows an **Opened …** chip with **Undo**. **Settings → Run actions automatically** turns this off; screens then become buttons to click.

## Whole screens (workspaces)
Ask for a whole desk (“set up a desk for PETR4's earnings with chart, financials and news”): ASK creates a **workspace** in a new tab, its panels arranged and linked (a security typed in one reaches the others) and, when no function shows what you asked for, the AI panel draft it built in the same answer. The screen does not switch by itself (switching would close ASK and cut the answer): the **Created workspace …** chip has **Open** (once the answer ends) and **Undo** (deletes the workspace and its tab). With automatic actions off, or in a reopened conversation, the chip offers **Create workspace**. A panel draft inside the workspace (**AIP DRAFT …**) has **Save**; once saved it becomes **AIP <id>** in place.

## Ask about a panel
In any panel's **⋮** menu, **Ask AI about this panel** opens ASK with a “Panel 3: PETR4 CHART 1Y” chip in the box (up to 3 per question); nothing is sent until you ask. ASK reads that panel's data; a personal panel (LEDGER, PORT, W lists…) stays hidden without portfolio access, and ASK says why. On the command line, text that is not a command (several words, such as “what is VALE3's dividend yield”) becomes **Ask ASK** and Enter sends it; questions ending in “?” still go to SEAR.

## What data it uses
- Only PersonalBB data: the local read-only API and the SQLite cache.
- Web search is off unless you turn it on in Settings (US$ 0.01 per search).
- **Attach** (paperclip) adds another security or a W list as context. Files are not accepted.

## Steps and citations
Each answer opens with its **steps** line: while ASK works it shows what it is doing now (“querying quote PETR4…”); when done, “Finished · N steps · S s”. Click it for the list: one row per call, with its number, source, what was asked, the data's as-of date and the error when it failed. Each figure in the text carries a numbered chip tied to the call behind it: hover for **source · id · date**, click to open the step. Red chip = failed call; amber = delayed source. When something is not available, ASK says so.

## AI panels
Ask “build me a panel with…” and ASK lays out a panel draft: KPI, chart, table, text and live terminal-function blocks, all on the terminal's own data (the AI writes only the spec, never code). The draft shows in the outputs pane with **Save**; then **Open as panel** opens **AIP <id>**, which refreshes without any AI call (AIP <id> VALE3 switches the security when the panel has one). **AIP** alone is the library: open, rename, delete and **Edit with ASK**, which attaches the panel to a question — describe the change (“make the chart a bar chart”) and save the new draft as a new version. Blocks with personal data need portfolio access.

## Research reports
**RPT WEGE3** shows the quote for a report on the company: the sections (fundamentals, valuation, news, market, risks, bull, bear and summary), who writes each one, the models and the cost — “up to US$ X (the ceiling), typically US$ Y”. Nothing is spent until you press **Start**. While it runs the left column shows each agent (queued, working, done, failed, skipped) with the call it is making and the spend against the ceiling; sections appear in the document as they finish. **Stop** (or closing the panel) ends it and keeps what is finished as a partial report; the report also stops by itself when the next call would not fit under the ceiling (**Settings → Ceiling per research report**). One report runs at a time. **RPT** alone is the library (open, delete); a stored report reopens without any AI call, with section navigation at the left, numbered citations (hover for source · call · date; click to jump to the row in **Sources**) and each section's charts and tables. ASK may suggest **RPT <security>**, but never starts a report by itself. Not a recommendation to buy or sell.

## Formula columns (W)
In **W → Columns → Formula columns**, describe a column (“net debt over EBITDA”, “dividend yield minus the Selic”) and click **Create**: one cheap AI call writes a **formula** over the monitor's fields (only the fields' names and kinds go to the AI provider, never your securities or values). You see the name, the formula with the fields' names, a one-line explanation and a preview on the list's first securities; **Edit formula** checks as you type and **Save** keeps the column — nothing is saved before that. You can also write the formula by hand, with no AI. The terminal computes the column without calling AI again, and it behaves like the others (sort, export, order, the 14-column limit), with the **fx** mark in its header. Saved formula columns are personal data: ASK reads them only with portfolio access.

## Cost and ceiling
Pay-per-use on your AI key. The daily ceiling is in **Settings**; today's spend shows in the side bar and the status line. **Optimize** uses the cheapest model and also counts toward the ceiling.

## Memory
When you state a lasting preference or convention (“always use LTM figures”, “I cover PETR4, VALE3 and ITUB4”, “I prefer tables”), ASK may **propose a note**: a **Remember: …** chip appears with **Save** and **Dismiss**. Nothing is kept without your click; once saved, the chip reads **Saved · Undo**. Saved notes (up to 40, 200 characters each; only up to 1,500 characters go with each question, the oldest are left out) are sent to the AI provider with your next ASK questions and count as your stated preferences: they do not widen what it may read or do. In **Settings → Memory** you turn memory on or off, see how much fits, edit (Enter saves, Esc cancels), turn off or delete each note, and **add notes** by hand. Notes stay on this computer only. Memory applies to ASK questions, not to SEAR, documents or workflows.

## Consent
Before the first AI call ASK shows the **Before you use AI** card: what is sent to the AI provider when you ask, what is not, how, and that you can withdraw consent. Until you agree nothing is sent: **Send** opens the card and, once you agree, the question goes through. **Settings → Privacy** shows the date of consent, lets you reread the declaration and withdraw it. Document summaries, news briefs, SQL and SEAR need the same consent.

## Stopping an answer
A stopped answer counts only what was written up to the moment you stopped (no longer the reserved worst case).

## Portfolio privacy
LEDGER, PORT, PERF, RISK, snapshots and alerts stay out unless you allow them in Settings. When allowed, portfolio data goes to the AI provider only for questions that need it.

## Shortcuts
- **PETR4 ASK** puts PETR4 in context; **ASK <question>** asks at once.
- **Workflows** has ready-made scripts (company primer, earnings prep, rates & Copom…) and your own: create one with parameters ($TICKER, $PERIOD…) and steps, or use **Save thread** to have AI build one from this thread (you review before saving). Import/Export as JSON.
- **Panels on screen**: ASK gets the list of open panels (function, security, options — never the drawn data) and reads a panel's data when you ask (“compare these two charts”). Panels with personal data (LEDGER, PORT, W lists…) stay hidden without portfolio access.
- Answers may carry **charts and tables** (Export CSV; **Open as panel** when the data came from a known route) and **suggested follow-up questions**. When the ASK panel is wide they sit in an **outputs pane** at the right of the thread (one tab per chart or table; the answer keeps a chip that selects it); close it to see them inside the thread, and reopen it with the button at the top of the thread.
- Enter sends, Shift+Enter adds a line; the send button becomes Stop while answering.

## Thread
The home has the question box, suggested starts (the company ones when a security is in context) and your recent threads. The side bar has **New Thread**, **Workflows**, **History**, **Settings**, the latest conversations and today's spend against the ceiling. On each answer, **copy** and **regenerate** (asks again, with the same context, in the same conversation). In the box: paperclip (attach), Workflows and Optimize; the selector next to Send picks the answer mode: **Normal** (model and effort from Settings), **Fast** (cheapest model, low effort) and **Deep** (Settings model with more effort, at least high). Voice and image are left out: ASK only reads the terminal's data.
- There are no projects and no file storage.

AI answers are not deterministic and are not investment advice: check the sources.`;

// The user's workflows as the account sync carries them (ASK keeps them in the worker; this key mirrors them, see
// loadWorkflows and the worker's aiworkflows.py). Not under pbb.ask.*, which stays on this computer.
const WF_MIRROR = "pbb.askwf";
const WF_MIRROR_MAX = 120_000; // characters of JSON; zlib + encryption keep it well under settingsync.MAX_BLOB

const DEFAULT_WATCH = ["PETR4", "VALE3", "ITUB4", "MGLU3", "DEMO3"]; // W's default main list (same as launchpad.ts)
// Display name of W's main list (launchpad.ts mainListName; read here, not imported: launchpad imports this module,
// and importing it back would make W/GD/CN/NEWS register before ASK and reorder HELP and autocomplete).
const mainListName = () => load<string>("pbb.watch.name", "") || "PRINCIPAL";

/** A saved AI panel (AIP) or a draft, attached so ASK can edit its spec (docs/ai-panels.md §2: ctx.attach). */
export interface PanelAttach { kind: "panel"; id: string | null; spec: any }
/** A panel on screen as the subject of the next question ("Ask AI about this panel", docs/ai-screens.md §2). UI only:
 *  `ref` is the panel's stable mark (data-ask-ref on its .panel root, set by panels.ts) and `label` its command; the
 *  worker gets { kind: "screen", slot } with the panel's number in ctx.panels of the question being sent. */
export interface ScreenAttach { kind: "screen"; ref: string; label: string }
export type AskAttach = PanelAttach | ScreenAttach;
type Attach = { kind: "security"; id: string } | { kind: "list"; name: string; tickers: string[] } | AskAttach;
/** Screen attachments per question (contract §2). */
const MAX_SCREEN_ATT = 3;

// "Edit with ASK" (AIP) and "Ask AI about this panel" (a panel's ⋮ menu): an ASK panel of this window takes the
// attachment through this event (the first one mounted answers and sets `handled`); with none, it waits in
// PENDING_ATTACH_KEY for the next ASK render, which starts a new thread with the chip in the box. Nothing is sent:
// the user types and sends.
export const ASK_ATTACH_EVENT = "pbb:ask-attach";
/** An attached panel's title as its chip shows it ({SEC} = the spec's own security). */
const panelLabel = (spec: any) => String(spec?.title ?? "").split("{SEC}").join(String(spec?.security ?? "")).slice(0, 80);
const PENDING_ATTACH_KEY = "pbb.ask.pending.attach";
export function editInAsk(att: AskAttach): void {
  const d: { attach: AskAttach; handled?: boolean } = { attach: att };
  window.dispatchEvent(new CustomEvent(ASK_ATTACH_EVENT, { detail: d }));
  if (d.handled) return;
  try { sessionStorage.setItem(PENDING_ATTACH_KEY, JSON.stringify(att)); } catch { /* storage off: ASK opens without the chip */ }
  if (!hostOpen("ASK", "new", []).handled) toast(t("Digite ASK na barra de comando", "Type ASK in the command bar"));
}
function takePendingAttach(): AskAttach | null {
  try {
    const raw = sessionStorage.getItem(PENDING_ATTACH_KEY);
    sessionStorage.removeItem(PENDING_ATTACH_KEY);
    const a = raw ? JSON.parse(raw) : null;
    if (a && a.kind === "screen" && typeof a.ref === "string") return { kind: "screen", ref: a.ref, label: String(a.label ?? "").slice(0, 120) };
    return a && a.kind === "panel" && a.spec && typeof a.spec === "object" ? { kind: "panel", id: typeof a.id === "string" ? a.id : null, spec: a.spec } : null;
  } catch {
    return null;
  }
}
/** The number a panel marked `ref` has now (its .panel root's data-id), null when it is gone (closed, another
 *  workspace) or hidden. */
function slotOfRef(ref: string): number | null {
  const node = [...document.querySelectorAll<HTMLElement>(".panel[data-ask-ref]")].find((n) => n.dataset.askRef === ref);
  const id = Number(node?.dataset.id);
  return node && node.isConnected && !node.hidden && id > 0 ? id : null;
}
// "Ask AI about this panel": panels.ts dispatches this from a panel's ⋮ menu with the panel's mark and command (it
// does not import this module: ai.ts registers ASK on import, and the registration order drives HELP and autocomplete).
export const ASK_ABOUT_PANEL_EVENT = "pbb:ask-about-panel";
window.addEventListener(ASK_ABOUT_PANEL_EVENT, (e) => {
  const d = (e as CustomEvent<{ ref?: string; label?: string }>).detail;
  if (d?.ref) editInAsk({ kind: "screen", ref: d.ref, label: String(d.label ?? "").slice(0, 120) });
});

// Question handed over by the top-bar search ("Perguntar ao ASK" tab, shell/search.ts writes this key): kept as
// typed, since the command parser upper-cases tails. Read once by the next ASK render, which starts a new
// conversation with it.
const PENDING_KEY = "pbb.ask.pending";
function takePending(): string {
  try {
    const q = sessionStorage.getItem(PENDING_KEY) ?? "";
    sessionStorage.removeItem(PENDING_KEY);
    return q.trim();
  } catch {
    return "";
  }
}

/** A button elsewhere (HOME's "AI summary") asks ASK a question about a panel: ASK opens in a new panel of this window,
 *  the panel attached as a chip and the question sent (the click is the user's ask; nothing is sent before it). ASK
 *  applies its own policy: consent, key, budget, and the personal-data opt-in (a personal panel such as HOME stays
 *  hidden from the model, and ASK says so, without "Allow portfolio access"). */
export function askAboutPanel(question: string, att: ScreenAttach): void {
  try {
    sessionStorage.setItem(PENDING_KEY, question);
    sessionStorage.setItem(PENDING_ATTACH_KEY, JSON.stringify(att));
  } catch { /* storage off: ASK opens without the question */ }
  if (!hostOpen("ASK", "new", []).handled) toast(t("Digite ASK na barra de comando", "Type ASK in the command bar"));
}

/** Answer modes (worker ai.py ask_mode): normal = model and ASK effort from Settings; fast = cheapest model at low
 *  effort; deep = Settings model one effort step up (at least high). Voice and image are left out: ASK reads only
 *  the terminal's data and has no audio or image input. */
type AskMode = "normal" | "fast" | "deep";
const ASK_MODES: [AskMode, string, string, string, string][] = [
  ["normal", "Chat Normal", "Normal chat", "modelo e esforço dos Ajustes", "model and effort from Settings"],
  ["fast", "Chat Rápido", "Fast chat", "modelo mais barato, esforço baixo", "cheapest model, low effort"],
  ["deep", "Chat Profundo", "Deep chat", "modelo dos Ajustes, mais esforço", "Settings model, more effort"],
];
const EFFORT_LABEL: Record<string, [string, string]> = {
  low: ["baixo", "low"], medium: ["médio", "medium"], high: ["alto", "high"], xhigh: ["muito alto", "extra high"], max: ["máximo", "max"],
};
const MODE_KEY = "pbb.ask.mode";
/** The mode button's short label (the menu keeps the full names of ASK_MODES). */
const MODE_SHORT: Record<AskMode, [string, string]> = { normal: ["Normal", "Normal"], fast: ["Rápido", "Fast"], deep: ["Profundo", "Deep"] };
/** Outputs pane: open unless the user closed it (remembered), shown when .ai-main is at least this wide. */
const CANVAS_KEY = "pbb.ask.canvas";
/** Show ASK's mascot (the penguin): a local preference, on by default; the event tells open ASK panels at once. */
const MASCOT_KEY = "pbb.ask.mascot";
const MASCOT_EVENT = "pbb:ask-mascot";
const mascotOn = () => load<boolean>(MASCOT_KEY, true) !== false;
const CANVAS_MIN = 1100;
const loadMode = (): AskMode => { const m = load<string>(MODE_KEY, "normal"); return m === "fast" || m === "deep" ? m : "normal"; };
/** "Opus 5.5 · médio" for a mode, from the worker's status (ask_modes). */
const modeModel = (st: any, m: AskMode): string => {
  const x = (st?.ask_modes ?? []).find((y: any) => y.id === m);
  return x ? `${String(x.label).replace(/^Claude /, "")} · ${t(...(EFFORT_LABEL[x.effort] ?? [x.effort, x.effort]))}` : "";
};

register({
  name: "ASK",
  title: ["Assistente de pesquisa (IA)", "Research assistant (AI)"],
  aliases: ["IA", "AI"],
  usage: "ASK [pergunta] · PETR4 ASK",
  help: [
    "Assistente de IA (Claude) que responde com os dados do próprio terminal: consulta as funções e o cache local e cita cada número com um chip numerado ligado à consulta (passe o mouse para fonte · ativo · data). Cada resposta mostra suas etapas: uma linha viva enquanto trabalha e, no fim, \u201cConcluído · N etapas · S s\u201d, que abre a lista de consultas (fonte, o que foi pedido, data, erro). Também abre telas de verdade (\u201cabre o gráfico da PETR4 com Bollinger\u201d abre um painel novo ao lado, com Desfazer; desligue em Ajustes → Executar ações automaticamente) e responde sobre a própria plataforma (\u201co que o terminal tem para volatilidade?\u201d) a partir do catálogo de funções. O início é a caixa de pergunta, com sugestões para começar e as conversas recentes. Barra lateral: Nova conversa, Workflows (resumo da empresa, preparar resultado, pós-evento, pares, riscos, o que mudou hoje…), Histórico, Ajustes e as últimas conversas; « recolhe a barra. Na caixa: clipe para anexar outro ativo ou uma lista do W como contexto, Workflows, Otimizar (reescreve a pergunta com o modelo mais barato), o modo de resposta Normal, Rápido (modelo mais barato) ou Profundo (mais esforço) e enviar. Gráficos e tabelas das respostas ficam num painel de saídas à direita quando o ASK está largo (feche-o para vê-los na conversa). Cada resposta tem copiar e gerar de novo. Sua carteira fica de fora, a menos que você permita em Ajustes. Custo por uso da sua chave de IA, com teto diário em Ajustes. Respostas de IA não são determinísticas: confira as fontes.",
    "AI assistant (Claude) that answers from the terminal's own data: it queries the functions and the local cache and cites each figure with a numbered chip tied to the query (hover for source · id · date). Each answer shows its steps: a live line while it works and, when done, \u201cFinished · N steps · S s\u201d, which opens the list of calls (source, what was asked, as-of date, error). It also opens screens for real (\u201copen the PETR4 chart with Bollinger\u201d opens a new panel beside it, with Undo; turn it off in Settings → Run actions automatically) and answers questions about the platform itself (\u201cwhat does the terminal have for volatility?\u201d) from the function catalogue. The home is the question box, with suggested starts and your recent threads. Side bar: New Thread, Workflows (company primer, earnings prep, post-event, peers, risks, what moved today…), History, Settings and the latest conversations; « collapses it. In the box: a paperclip to attach another security or a W list as context, Workflows, Optimize (rewrites the question with the cheapest model), the Normal, Fast (cheapest model) or Deep (more effort) answer mode, and send. Charts and tables from the answers sit in an outputs pane at the right when ASK is wide (close it to see them in the thread). Each answer has copy and regenerate. Your portfolio stays out unless you allow it in Settings. Pay-per-use on your AI key, with a daily ceiling in Settings. AI answers are not deterministic: check the sources.",
  ],
  async render(v) {
    // The shell (nav, home, question box) is drawn at once; the chart/panel modules and the worker's status arrive in
    // the background. Everything that renders answers (loadConv, send) awaits `mods` first.
    let AC!: AiChart, AP!: AiPanel;
    const mods = Promise.all([import("./aichart"), import("./aipanel")]).then(([a, b]) => { AC = a; AP = b; });
    const convKey = `pbb.ask.conv.${v.panelId}`;
    let convId: string | null = load<string | null>(convKey, null);
    // A question tail is asked once, on the panel's first render: re-renders (restart, workspace switch) replay the
    // stored thread and must not re-send it (a paid call that would also re-run its screen actions).
    const askedKey = `pbb.ask.asked.${v.panelId}`;
    let st: any = null;
    let busy: AbortController | null = null;
    let mode: "home" | "thread" = "home";
    let attach: Attach[] = [];
    let catalogueSent = false;
    // ASK takes no security of its own, so "PETR4 ASK" arrives as a tail: a lone ticker becomes the context and
    // only longer text counts as a question.
    const tl = v.ctx.tails.filter((x) => !/^#/.test(x));
    const tickerFirst = tl.length > 0 && looksLikeTicker(tl[0]) &&
      (tl.length === 1 || /^[A-Z]{4}\d{1,2}[A-Z]?$/.test(tl[0]) || tl[0].includes("."));  // "QUAL A SELIC" is not a ticker
    let sec: string | undefined = v.ctx.security ?? (tickerFirst ? tl[0] : undefined);
    const pending = takePending();
    // "Edit with ASK" from AIP while no ASK was open: a new thread with the panel's chip in the box
    const pendingAtt = takePendingAttach();
    if (pendingAtt) attach = [pendingAtt];
    const question = pending ? "" : (sec && tl[0] === sec ? tl.slice(1) : tl).join(" ").trim();

    // ---- skeleton, one layout in both themes: a left nav as in reference 3 (New Thread, Workflows, History, Settings,
    // the latest conversations, the model and today's spend, « to collapse it) and the main area (home or thread).
    let askMode: AskMode = loadMode();
    const root = el("div", { class: `ai-ask${load<boolean>("pbb.ask.nav.collapsed", false) ? " ai-collapsed" : ""}` });
    const main = el("div", { class: "ai-main" });
    const navItem = (ic: keyof typeof ICONS, pt: string, en: string, onclick: (e: Event) => void) =>
      el("button", { class: "ai-nav-i", title: t(pt, en), onclick }, icon(ic), el("span", {}, t(pt, en))) as HTMLButtonElement;
    const metaEl = el("div", { class: "ai-nav-meta" });
    const collBtn = el("button", { class: "ibtn ai-nav-coll" }) as HTMLButtonElement;
    const paintColl = () => {
      const c = root.classList.contains("ai-collapsed");
      collBtn.replaceChildren(icon(c ? "expand" : "collapse", "", 1.7));
      collBtn.title = (c ? t("Expandir a barra", "Expand the side bar") : t("Recolher a barra", "Collapse the side bar")) +
        (metaEl.textContent ? ` — ${metaEl.textContent}` : "");
    };
    collBtn.onclick = () => { root.classList.toggle("ai-collapsed"); save("pbb.ask.nav.collapsed", root.classList.contains("ai-collapsed")); paintColl(); };
    paintColl();
    const openSettings = () => { main.querySelector(".ai-sheet")?.remove(); settingsForm(v, () => refreshMeta(), main, () => { if (st && !st.consent) markNoConsent(); showConsent(); }); };
    const newNav = navItem("newThread", "Nova conversa", "New Thread", () => newThread());
    const wfNav = navItem("workflows", "Workflows", "Workflows", () => workflowsPop(wfNav, "right"));
    const histNav = navItem("history", "Histórico", "History", () => {
      if (main.querySelector(".ai-sheet.ai-hist-sheet")) { main.querySelector(".ai-sheet")?.remove(); paintTabs(); } else history();
    });
    // the latest conversations under the nav items (History lists them all)
    const convTabs = el("div", { class: "ai-nav-convs" });
    const nav = el("nav", { class: "ai-nav" }, newNav, wfNav, histNav,
      navItem("settings", "Ajustes", "Settings", () => openSettings()),
      convTabs, el("div", { class: "ai-nav-fill" }), metaEl, collBtn);

    // ---- thread head: the conversation's title; the outputs pane toggle (wide panel with outputs), delete it,
    // Get Started, What's New
    const headTitle = el("span", { class: "ai-head-t" });
    const headBtn = (ic: Node, title: [string, string], onclick: (e: Event) => void) =>
      el("button", { class: "ibtn", title: t(...title), "aria-label": t(...title), onclick }, ic) as HTMLButtonElement;
    const canvasBtn = headBtn(icon("canvas", "", 1.6), ["Painel de saídas (gráficos e tabelas à direita)", "Outputs pane (charts and tables at the right)"],
      () => { canvasOpen = !canvasOpen; save(CANVAS_KEY, canvasOpen); layoutOuts(); });
    canvasBtn.hidden = true;
    const head = el("div", { class: "ai-head" }, headTitle, el("span", { class: "tb-spacer" }), canvasBtn,
      headBtn(icon("trash", "", 1.6), ["Apagar esta conversa", "Delete this conversation"], () => clearConv()),
      headBtn(icon("flag", "", 1.6), ["Primeiros passos do ASK", "ASK: Get Started"], () => guide()),
      headBtn(icon("megaphone", "", 1.6), ["Novidades", "What's New"], () => whatsNew()));
    let recent: any[] = [];
    function paintTabs() {
      const cur = recent.find((c) => c.id === convId);
      headTitle.textContent = cur?.title || (convId ? "" : t("Nova conversa", "New Thread"));
      headTitle.title = headTitle.textContent ?? "";
      const items = recent.slice(0, 5);
      convTabs.replaceChildren(...(items.length ? [el("div", { class: "ai-nav-cap" }, t("Recentes", "Recent"))] : []),
        ...items.map((c) =>
          el("button", { class: `ai-nav-conv${c.id === convId ? " ai-on" : ""}`, title: c.title || c.id,
                         onclick: () => { main.querySelector(".ai-sheet")?.remove(); if (c.id !== convId) openConv(c.id); else paintTabs(); } },
            c.title || c.id)));
      // the home lists them too, with their dates
      recentEl.replaceChildren(...(items.length ? [el("div", { class: "cap ai-recent-h" }, t("Recentes", "Recent"))] : []),
        ...items.map((c) => el("button", { class: "ai-rec", title: c.title || c.id, onclick: () => { if (c.id !== convId) openConv(c.id); else paintTabs(); } },
          el("span", { class: "ai-rec-t" }, c.title || c.id), el("span", { class: "ai-rec-d" }, c.updated ? dateTime(c.updated) : ""))));
      const hist = !!main.querySelector(".ai-sheet.ai-hist-sheet");
      histNav.classList.toggle("ai-on", hist);
      newNav.classList.toggle("ai-on", !hist && !convId);
    }
    async function refreshTabs() {
      try {
        recent = (await api("/api/ai/conv", { signal: v.signal })).items ?? [];
      } catch { /* the list is a shortcut: History still lists every conversation */ }
      paintTabs();
    }
    async function clearConv() {
      if (!convId) return newThread();
      if (!confirm(t("Apagar esta conversa do histórico?", "Delete this conversation from the history?"))) return;
      const id = convId;
      busy?.abort();  // stop the answer first; the worker also refuses to save a deleted conversation again
      try {
        await post(`/api/ai/conv/${id}/delete`, {});
      } catch (e) {
        return toast(String((e as Error).message));
      }
      newThread();
    }

    root.append(nav, main);
    v.tool.replaceChildren();
    v.body.replaceChildren(root);
    v.subtitle(sec ? `${sec}` : t("pergunte qualquer coisa", "ask anything"));

    // ---- question box (one instance: centred on the home, pinned under the thread)
    const ta = el("textarea", { class: "ai-ta", rows: "2", "aria-label": t("Pergunta", "Question") }) as HTMLTextAreaElement;
    const attEl = el("div", { class: "ai-att" });
    const undoEl = el("div", { class: "ai-undo", hidden: true });
    // composer controls: icon buttons with tooltips (Optimize shows "Optimizing…" beside its icon while it runs)
    const ctl = (ic: keyof typeof ICONS, label: string, title: string, onclick: (e: Event) => void) =>
      el("button", { class: "ibtn ai-ctl", title: `${label} — ${title}`, "aria-label": label, onclick }, icon(ic, "", 1.6)) as HTMLButtonElement;
    const optBtn = ctl("wand", t("Otimizar", "Optimize"), t("reescreve a pergunta para ficar mais específica (modelo mais barato; conta no teto diário)",
                                                            "rewrites the question to be more specific (cheapest model; counts toward the daily ceiling)"), () => optimize());
    const wfBtn = ctl("workflows", "Workflows", t("roteiros prontos e os seus", "ready-made scripts and your own"), () => workflowsPop(wfBtn, "above"));
    const clipBtn = ctl("clip", t("Anexar", "Attach"), t("um ativo ou uma lista do W como contexto", "a security or a W list as context"), () => attachPop(clipBtn));
    const sendBtn = el("button", { class: "btn primary ai-send" }) as HTMLButtonElement;
    /** Repainted when an answer starts or ends (workspace chips: Open waits for the answer). */
    const busyWatch = new Set<() => void>();
    const paintSend = () => {
      for (const f of [...busyWatch]) f();
      sendBtn.replaceChildren(icon(busy ? "stop" : "send", "", busy ? 2 : 1.7));
      sendBtn.title = busy ? t("Parar a resposta", "Stop the answer")
        : t("Enviar (Enter) · Shift+Enter quebra linha", "Send (Enter) · Shift+Enter adds a line");
      sendBtn.setAttribute("aria-label", busy ? t("Parar", "Stop") : t("Enviar", "Send"));
      sendBtn.classList.toggle("primary", !busy);  // Stop is a plain button: the blue one always sends
    };
    paintSend();
    sendBtn.onclick = () => (busy ? busy.abort() : send(ta.value));
    // Answer mode (short label + caret; the menu has the full names); the worker maps each mode onto a real model and effort.
    const modeBtn = el("button", { class: "btn ghost sm ai-mode" }) as HTMLButtonElement;
    const paintMode = () => {
      const m = ASK_MODES.find((x) => x[0] === askMode)!;
      modeBtn.replaceChildren(el("span", {}, t(...MODE_SHORT[askMode])), icon("caret", "", 1.8));
      const mm = modeModel(st, askMode);
      modeBtn.title = `${t("Modo de resposta", "Answer mode")}: ${t(m[3], m[4])}${mm ? ` (${mm})` : ""}`;
      paintMeta();
    };
    modeBtn.onclick = () => openMenu(modeBtn, ASK_MODES.map(([id, pt, en, dpt, den]) => {
      const mm = modeModel(st, id);
      return { label: `${t(pt, en)} — ${mm || t(dpt, den)}`, checked: id === askMode,
               run: () => { askMode = id; save(MODE_KEY, id); paintMode(); ta.focus(); } };
    }), { plain: true });
    const box = el("div", { class: "ai-box" }, undoEl, attEl, ta,
      el("div", { class: "ai-ctrls" }, clipBtn, wfBtn, optBtn, el("span", { class: "tb-spacer" }), modeBtn, sendBtn));
    // a click on the box's empty space types in the question
    box.addEventListener("mousedown", (e) => { if (e.target === box || (e.target as HTMLElement).classList?.contains("ai-ctrls")) { e.preventDefault(); ta.focus(); } });
    const grow = () => { ta.style.height = "auto"; ta.style.height = `${Math.min(ta.scrollHeight, 220)}px`; };
    ta.addEventListener("input", () => { grow(); undoEl.hidden = true; });
    ta.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(ta.value); }
    });
    if (question && question.split(/\s+/).length < 3) ta.value = question;

    const chipX = (title: string, onclick: () => void) =>
      el("button", { class: "ai-att-x", type: "button", title, "aria-label": title, onclick }, icon("close", "", 2));
    function paintAttach() {
      attEl.replaceChildren(
        ...(sec ? [el("span", { class: "ai-att-c ai-att-ctx", title: t("Ativo em contexto", "Security in context") }, sec,
          chipX(t("Tirar do contexto", "Remove from context"), () => { sec = undefined; v.subtitle(t("pergunte qualquer coisa", "ask anything")); paintAttach(); paintStarts(); }))] : []),
        ...attach.map((a, i) => {
          // a panel on screen: its number now (it changes as panels open and close), or "closed" when it is gone
          const slot = a.kind === "screen" ? slotOfRef(a.ref) : null;
          return el("span", { class: `ai-att-c${a.kind === "panel" || a.kind === "screen" ? " ai-att-panel" : ""}${a.kind === "screen" && slot == null ? " ai-att-gone" : ""}`,
                              title: a.kind === "list" ? a.tickers.join(", ") : a.kind === "panel" ? t("Painel anexado: o ASK pode alterá-lo", "Attached panel: ASK can change it")
                                : a.kind === "screen" ? (slot == null ? t("Este painel foi fechado: o anexo será descartado", "This panel was closed: the attachment will be dropped")
                                  : t("A pergunta é sobre este painel (o ASK lê os dados dele)", "The question is about this panel (ASK reads its data)")) : "" },
            a.kind === "panel" ? icon("panel", "", 1.6) : a.kind === "screen" ? icon("screen", "", 1.6) : null,
            a.kind === "security" ? a.id : a.kind === "list" ? `W: ${a.name} (${a.tickers.length})` : a.kind === "panel" ? `${t("Painel", "Panel")}: ${panelLabel(a.spec)}`
              : `${t("Painel", "Panel")} ${slot ?? t("fechado", "closed")}: ${a.label}`,
            chipX(t("Remover", "Remove"), () => { attach.splice(i, 1); paintAttach(); }));
        }));
      paintHint();
    }
    /** With a panel attached the box suggests what to type. */
    function paintHint() {
      if (attach.some((a) => a.kind === "panel")) {
        ta.placeholder = t("O que mudar neste painel? Ex.: troque o gráfico por barras", "What should change in this panel? E.g. make the chart a bar chart");
      } else if (attach.some((a) => a.kind === "screen")) {
        ta.placeholder = t("O que você quer saber sobre este painel? Ex.: explique o que ele mostra", "What do you want to know about this panel? E.g. explain what it shows");
      } else {
        ta.placeholder = mode === "thread" ? t("Pergunte mais", "Ask Follow Up") : t("Pergunte sobre mercados, empresas ou o terminal…", "Ask about markets, companies or the terminal…");
      }
    }
    /** "Edit with ASK" while this panel is open: the panel's chip replaces any panel already attached. "Ask AI about
     *  this panel": up to MAX_SCREEN_ATT panels on screen, each once. */
    const onAttach = (e: Event) => {
      const d = (e as CustomEvent<{ attach: AskAttach; handled?: boolean }>).detail;
      if (d.handled || v.signal.aborted) return;
      d.handled = true;
      const a = d.attach;
      if (a.kind === "screen") {
        const screens = attach.filter((x): x is ScreenAttach => x.kind === "screen");
        if (screens.some((x) => x.ref === a.ref)) { /* already attached: just focus the box */ }
        else if (screens.length >= MAX_SCREEN_ATT) toast(t(`Até ${MAX_SCREEN_ATT} painéis por pergunta`, `Up to ${MAX_SCREEN_ATT} panels per question`));
        else attach = [...attach, a];  // screens do not count toward the 5 other attachments
      } else {
        const others = [...attach.filter((x) => x.kind !== "panel" && x.kind !== "screen"), a].slice(-5);
        attach = [...others, ...attach.filter((x) => x.kind === "screen")];
      }
      paintAttach();
      main.querySelector(".ai-sheet")?.remove();
      setTimeout(() => { if (!v.signal.aborted) ta.focus(); });
    };
    window.addEventListener(ASK_ATTACH_EVENT, onAttach);
    v.onDispose(() => window.removeEventListener(ASK_ATTACH_EVENT, onAttach));
    // a screen chip's panel number follows the panels opened and closed since it was attached
    ta.addEventListener("focus", () => { if (attach.some((a) => a.kind === "screen")) paintAttach(); });
    paintAttach();

    // ---- home: a muted greeting, the composer, up to 4 suggested starts, the recent threads; Get Started and What's
    // New as quiet text buttons at the bottom (the dot marks unseen news)
    const keyNote = noKey(() => void refreshMeta());
    keyNote.classList.add("ai-keynote");
    keyNote.hidden = true;
    const newsDot = el("i", { class: "dot info ai-newsdot", hidden: load<string>("pbb.ask.news.seen", "") === NEWS_ID });
    const boxSlot = el("div", { class: "ai-boxslot" });
    // ---- consent card (AF-5.0): shown above the composer while status.consent.given is false; Send opens it
    const consentSlot = el("div", { class: "ai-consent-slot", hidden: true });
    let afterConsent: (() => void) | null = null;
    let consentOrb: ReturnType<typeof createOrb> | null = null;
    function hideConsent() {
      consentSlot.hidden = true; consentSlot.replaceChildren(); afterConsent = null;
      consentOrb?.destroy(); consentOrb = null;
      if (agentNow === "waiting-approval") agentState("idle");
    }
    /** `after`: what to do once the user agrees (the question Send was holding). */
    function showConsent(after?: () => void) {
      afterConsent = after ?? null;
      const err = el("div", { class: "down ai-consent-err" });
      const agree = el("button", { class: "btn primary", onclick: async () => {
        agree.disabled = no.disabled = true;
        try {
          const c = await post("/api/ai/consent", { accept: true });
          if (st) st.consent = c;
          const go = afterConsent;
          hideConsent();
          refreshMeta();
          go?.();
        } catch (e) {
          err.textContent = String((e as Error).message);
          agree.disabled = no.disabled = false;
        }
      } }, t("Concordo e continuar", "I agree, continue")) as HTMLButtonElement;
      const no = el("button", { class: "btn", onclick: () => { hideConsent(); ta.focus(); } }, t("Agora não", "Not now")) as HTMLButtonElement;
      consentOrb?.destroy();
      consentOrb = createOrb("waiting-approval", { size: 28, decorative: true, className: "ai-consent-orb" });
      agentState("waiting-approval");
      consentSlot.replaceChildren(el("div", { class: "card ai-consent", role: "region", "aria-label": t("Antes de usar a IA", "Before you use AI") },
        el("div", { class: "card-h" }, el("b", {}, t("Antes de usar a IA", "Before you use AI")), consentOrb.el),
        el("div", { class: "ai-consent-body" },
          el("p", { class: "ai-consent-intro" }, t(`O ASK e os outros recursos de IA enviam dados à ${vendor.name}, a empresa por trás do ${vendor.family}.`,
                                                    `ASK and the other AI features send data to ${vendor.name}, the company behind ${vendor.family}.`)),
          declaration(), err),
        el("div", { class: "ai-consent-acts" }, agree, no)));
      consentSlot.hidden = false;
      consentSlot.scrollIntoView({ block: "nearest" });
    }
    /** The worker refused a call for want of consent: remember it here so Send gates from now on. */
    function markNoConsent() {
      if (st) st.consent = { given: false, at: null, version: null, required_version: st.consent?.required_version ?? 1 };
    }
    const onConsentEvent = (e: Event) => {
      const d = (e as CustomEvent<{ handled?: boolean }>).detail;
      if (d.handled || v.signal.aborted) return;
      d.handled = true;
      markNoConsent();
      showConsent();
    };
    window.addEventListener(CONSENT_EVENT, onConsentEvent);
    v.onDispose(() => window.removeEventListener(CONSENT_EVENT, onConsentEvent));
    // the provider, its key or its consent changed in Conectar IA (this panel's card or any other entry point)
    const onAiConnected = () => { if (!v.signal.aborted) void refreshMeta(); };
    window.addEventListener(AI_CONNECTED, onAiConnected);
    v.onDispose(() => window.removeEventListener(AI_CONNECTED, onAiConnected));
    const greet = el("div", { class: "ai-greet" });
    // ---- the mascot: beside the greeting on the home, perched on the composer in the thread; both follow the agent
    const mascHome = createMascot(4, { title: t("Olá!", "Hi!") });
    const mascPerch = createMascot(2, { className: "ai-perch" });
    const paintMascot = () => { mascHome.el.hidden = mascPerch.el.hidden = !mascotOn(); };
    paintMascot();
    window.addEventListener(MASCOT_EVENT, paintMascot);
    v.onDispose(() => window.removeEventListener(MASCOT_EVENT, paintMascot));
    let agentNow: OrbState = "idle";
    /** The live answer's state (null: back to rest, the draft decides between idle and listening). */
    function agentState(s: OrbState | null) {
      if (s) agentNow = s;
      const resting = !busy && agentNow !== "waiting-approval";
      const st2: OrbState = resting && ta.value.trim() ? "listening" : resting && (agentNow === "listening" || !s) ? "idle" : agentNow;
      for (const m of [mascHome, mascPerch]) m.set(moodFor(st2));
    }
    ta.addEventListener("input", () => { if (!busy && agentNow !== "waiting-approval") agentState(ta.value.trim() ? "listening" : "idle"); });
    const startsEl = el("div", { class: "ai-starts" });
    const recentEl = el("div", { class: "ai-recent" });
    function paintStarts() {
      greet.textContent = sec ? t(`O que você quer saber sobre ${sec}?`, `What do you want to know about ${sec}?`)
                              : t("O que você quer analisar hoje?", "What do you want to look into today?");
      const starts: [string, string, string][] = sec ? PRESETS_SEC.map(([pt, en, f]) => [pt, en, f(sec!)] as [string, string, string]) : PRESETS_GEN;
      startsEl.replaceChildren(...starts.slice(0, 4).map(([pt, en, q]) =>
        el("button", { class: "chip ai-start", title: q, onclick: () => send(q) }, t(pt, en))));
    }
    paintStarts();
    const home = el("div", { class: "ai-home" },
      el("div", { class: "ai-home-in" },
        el("div", { class: "ai-greet-row" }, mascHome.el, greet), boxSlot, startsEl, keyNote, recentEl,
        el("div", { class: "ai-home-foot" },
          el("button", { class: "btn ghost sm", onclick: () => guide() }, t("Primeiros passos", "Get Started")),
          el("button", { class: "btn ghost sm", onclick: () => whatsNew() }, t("Novidades", "What's New"), newsDot))));

    // ---- thread: head; the transcript with the composer pinned under it; the outputs canvas at the right (wide panel)
    const col = el("div", { class: "ai-col" });
    const log = el("div", { class: "ai-log" }, col);
    const down = el("button", { class: "ai-down", hidden: true, title: t("Ir para a última mensagem", "Jump to the latest message"),
                                "aria-label": t("Ir para a última mensagem", "Jump to the latest message"),
                                onclick: () => log.scrollTo({ top: log.scrollHeight, behavior: "smooth" }) }, icon("down", "", 2.4));
    const disc = el("div", { class: "ai-disc" }, t("As respostas são geradas por IA (Claude). Confira as fontes; não é recomendação de investimento.",
                                                   "Answers are generated by AI (Claude). Check the sources; this is not investment advice."));
    const footIn = el("div", { class: "ai-foot-in" }, down);
    // ---- outputs: each chart/table of the thread is a record; in a wide panel (≥ CANVAS_MIN px) with the canvas open
    // the answer shows a reference chip and the canvas the card, else the answer shows the card inline as before.
    // An AI panel draft (build_panel, AF-3) is an output too: its card is aipanel.ts draftCard; `base` is the saved
    // panel the question attached (the draft then offers "Save as new version").
    type AnyOut = OutSpec | PanelOut;
    interface OutRec { id: string; o: AnyOut; base: string | null; slot: HTMLElement; chip: HTMLElement; inline?: HTMLElement; shown?: "chip" | "card"; focus: (n: number) => void }
    let outRecs: OutRec[] = [];
    let outSeq = 0;
    let wide = false;
    let canvasOpen = load<boolean>(CANVAS_KEY, true) !== false;
    const outCard = (r: OutRec, fill: boolean) => (r.o.kind === "panel"
      ? AP.draftCard(v, r.o, { fill, open: openCmd, convId: () => convId, base: r.base })
      : AC.outputCard(v, r.o, { open: openCmd, allowPortfolio: () => !!st?.settings?.allow_portfolio, onSource: r.focus, fill }));
    /** The saved panel a question attached, if any. */
    const baseOf = (ctx: any): string | null => {
      const a = (ctx?.attach ?? []).find((x: any) => x?.kind === "panel" && typeof x.id === "string");
      return a ? a.id : null;
    };
    const outTitle = (o: AnyOut) => (o.kind === "panel" ? o.panel?.title || o.spec?.title || "" : o.title);
    const canvas = outputCanvas({
      onSelect: (id) => { for (const r of outRecs) r.chip.classList.toggle("on", r.id === id); },
      onClose: () => { canvasOpen = false; save(CANVAS_KEY, false); layoutOuts(); },
    });
    const tbody = el("div", { class: "ai-tbody" }, el("div", { class: "ai-tcol" }, log, el("div", { class: "ai-foot" }, footIn)), canvas.el);
    const thread = el("div", { class: "ai-thread" }, head, tbody);
    function layoutOuts() {
      const on = wide && canvasOpen && outRecs.length > 0;
      canvas.show(on);
      tbody.classList.toggle("ai-cv-on", on);
      canvasBtn.hidden = !(wide && outRecs.length > 0);
      canvasBtn.classList.toggle("on", on);
      canvasBtn.setAttribute("aria-pressed", String(on));
      for (const r of outRecs) {
        const want = on ? "chip" : "card";
        if (r.shown === want) continue;
        r.shown = want;
        r.slot.replaceChildren(on ? r.chip : (r.inline ??= outCard(r, false)));
      }
    }
    /** A chart or table of an answer: a slot in the answer (chip or inline card) and a canvas item. `select`: show it
     *  in the canvas now (a new output while streaming; history selects the latest once loaded). */
    function addOut(o: AnyOut, outs: HTMLElement, focus: (n: number) => void, select: boolean, base: string | null = null) {
      const id = `o${++outSeq}`;
      const kind = o.kind === "chart" ? t("Gráfico", "Chart") : o.kind === "panel" ? t("Painel", "Panel") : t("Tabela", "Table");
      const title = outTitle(o);
      const ic = o.kind === "chart" ? "chart" : o.kind === "panel" ? "panel" : "table";
      const chip = el("button", { class: "ai-oref", type: "button", title: `${kind}: ${title} — ${t("mostrar no painel de saídas", "show in the outputs pane")}`,
                                  onclick: () => canvas.select(id) }, icon(ic, "", 1.6), el("span", {}, title || kind));
      const r: OutRec = { id, o, base, slot: el("div", { class: "ai-oslot" }), chip, focus };
      outs.append(r.slot);
      outRecs.push(r);
      canvas.add({ id, title: title || kind, icon: ic, render: () => outCard(r, true) }, select);
      layoutOuts();
    }
    function clearOuts() { outRecs = []; canvas.clear(); layoutOuts(); }
    const gap = () => log.scrollHeight - log.scrollTop - log.clientHeight;
    const updDown = () => { down.hidden = gap() < 60; };
    log.addEventListener("scroll", updDown);
    const ro = new ResizeObserver(() => updDown());
    ro.observe(log);
    const roMain = new ResizeObserver(() => {
      const w = main.clientWidth >= CANVAS_MIN;
      if (w !== wide) { wide = w; layoutOuts(); }
    });
    roMain.observe(main);
    v.onDispose(() => { ro.disconnect(); roMain.disconnect(); busy?.abort(); closePops(); });

    function showHome() {
      mode = "home";
      ta.rows = 2;
      paintHint();
      boxSlot.replaceChildren(consentSlot, box);
      startsEl.after(keyNote);  // back from the thread's foot
      keyNote.hidden = !st || !!st.key;
      paintStarts();
      main.replaceChildren(home);
      grow();
      paintTabs();
    }
    function showThread() {
      mode = "thread";
      ta.rows = 1;
      paintHint();
      keyNote.hidden = !st || !!st.key;
      footIn.replaceChildren(down, mascPerch.el, keyNote, consentSlot, box, disc);
      main.replaceChildren(thread);
      grow();
      paintTabs();
    }

    // ---- popovers
    let pop: HTMLElement | null = null;
    let popAnchor: HTMLElement | null = null;
    // A press on the popover's own button is left to its click, which toggles the popover closed.
    const onOutside = (e: Event) => {
      if (pop && !pop.contains(e.target as Node) && !popAnchor?.contains(e.target as Node)) closePops();
    };
    const onEsc = (e: KeyboardEvent) => { if (e.key === "Escape") closePops(); };
    function closePops() {
      pop?.remove();
      pop = null;
      popAnchor = null;
      document.removeEventListener("mousedown", onOutside, true);
      document.removeEventListener("keydown", onEsc, true);
      wfNav.classList.remove("ai-on");
    }
    function openPop(anchor: HTMLElement, place: "right" | "above", ...content: Node[]) {
      // "above": left-aligned with the button (the composer's controls sit at its left), opening above the whole
      // question box (below it if no room).
      const vAnchor = place === "above" && box.contains(anchor) ? box : anchor;
      const again = pop !== null && popAnchor === anchor;
      closePops();
      if (again) return;
      pop = el("div", { class: "ai-pop" }, ...content);
      popAnchor = anchor;
      root.append(pop);
      const r = anchor.getBoundingClientRect(), R = root.getBoundingClientRect();
      const h = pop.offsetHeight, w = pop.offsetWidth;
      let top: number;
      if (place === "right") {
        pop.style.left = `${Math.min(r.right - R.left + 6, R.width - w - 4)}px`;
        top = r.top - R.top;
      } else {
        pop.style.left = `${Math.max(4, Math.min(r.left - R.left, R.width - w - 4))}px`;
        const rv = vAnchor.getBoundingClientRect();
        top = rv.top - R.top - h - 6;
        if (top < 4) top = rv.bottom - R.top + 6;
      }
      pop.style.top = `${Math.max(4, Math.min(top, R.height - h - 4))}px`;
      setTimeout(() => {
        document.addEventListener("mousedown", onOutside, true);
        document.addEventListener("keydown", onEsc, true);
      });
    }
    function workflowsPop(anchor: HTMLElement, place: "right" | "above") {
      const item = (pt: string, en: string, q: string) =>
        el("button", { class: "ai-pop-i", title: q, onclick: () => { closePops(); send(q); } }, t(pt, en), el("small", {}, q));
      const mine: any[] = userWf?.items ?? [];
      const ready = builtinWf();
      const act = (label: string, title: string, run: () => void) =>
        el("button", { class: "ai-act-b", title, onclick: () => { closePops(); run(); } }, label);
      const wfRow = (w: any) => el("div", { class: "ai-pop-i aio-wf-i", role: "button", tabindex: "0", title: w.description || w.title,
                                            onclick: () => { closePops(); runSheet(w); },
                                            onkeydown: (e: KeyboardEvent) => { if (e.key === "Enter") { closePops(); runSheet(w); } } },
        el("span", { class: "aio-wf-t" }, w.title,
          el("small", {}, `${w.steps.length} ${t("etapas", "steps")}${w.params.length ? ` · ${w.params.map((x: any) => `$${x.name}`).join(" ")}` : ""}`)),
        el("button", { class: "ibtn sm aio-wf-ed", title: w.builtin ? t("Editar uma cópia", "Edit a copy") : t("Editar", "Edit"),
                       "aria-label": w.builtin ? t("Editar uma cópia", "Edit a copy") : t("Editar", "Edit"),
                       onclick: (e: Event) => { e.stopPropagation(); closePops(); editor(w.builtin ? copyOf(w) : w); } }, icon("edit", "", 1.6)));
      openPop(anchor, place,
        el("div", { class: "ai-pop-h" }, t("Meus workflows", "My workflows")),
        ...mine.map(wfRow),
        ...(mine.length ? [] : [el("div", { class: "ai-pop-note" }, t("Crie um roteiro seu (com parâmetros como $TICKER) ou salve uma conversa como workflow.",
                                                                        "Create your own script (with parameters such as $TICKER) or save a thread as a workflow."))]),
        el("div", { class: "aio-wf-acts" },
          act(t("+ Novo", "+ New"), t("Criar um workflow à mão", "Create a workflow by hand"), () => editor()),
          ...(convId ? [act(t("Salvar conversa", "Save thread"), t("A IA resume esta conversa num workflow; você revisa antes de salvar", "AI distils this thread into a workflow; you review before saving"), () => distillConv())] : []),
          act(t("Importar", "Import"), t("Importar workflows de um arquivo JSON", "Import workflows from a JSON file"), () => importWf()),
          ...(mine.length ? [act(t("Exportar", "Export"), t("Salvar seus workflows num arquivo JSON", "Save your workflows to a JSON file"), () => exportWf())] : [])),
        ...(ready.length ? [el("div", { class: "ai-pop-h" }, t("Workflows prontos", "Ready-made workflows")), ...ready.map(wfRow)] : []),
        ...(sec ? [el("div", { class: "ai-pop-h" }, sec), ...PRESETS_SEC.map(([pt, en, f]) => item(pt, en, f(sec!)))] : []),
        el("div", { class: "ai-pop-h" }, t("Mercado", "Market")),
        ...PRESETS_GEN.map(([pt, en, q]) => item(pt, en, q)),
        ...(sec ? [] : [el("div", { class: "ai-pop-note" }, t("Com um ativo em contexto (ex.: PETR4 ASK) aparecem os roteiros da empresa.",
                                                              "With a security in context (e.g. PETR4 ASK) the company scripts appear."))]));
      if (place === "right" && pop) wfNav.classList.add("ai-on");
    }
    // ---- user workflows (OB-5.4): stored by the worker (ai_workflow), mirrored in WF_MIRROR for the account sync
    let userWf: any = null;
    // Ready-made workflows (W5-3, the worker's askflows.py) in the UI language: run like the user's, edited as a copy.
    const builtinWf = (): any[] => userWf?.builtin?.[appSettings.lang === "en" ? "en" : "pt"] ?? [];
    const copyOf = (w: any) => {
      const { id: _id, builtin: _b, ...x } = JSON.parse(JSON.stringify(w));
      return { ...x, title: `${x.title} ${t("(cópia)", "(copy)")}`.slice(0, 80) };
    };
    // Capped so one big workflow set can never exceed the account-sync item limit (settingsync.MAX_BLOB, 256 KB
    // encrypted) and block the sync of every other preference: the newest edits are kept up to WF_MIRROR_MAX
    // characters; the rest stay only in this computer's worker (a missing item is not a deletion for the merge).
    const mirrorOf = (d: any) => {
      const all = [...(d.items ?? [])].map(({ updated: _u, ...x }: any) => x);
      const deleted = d.deleted ?? {};
      let size = JSON.stringify(deleted).length + 64;
      const kept: any[] = [];
      for (const w of [...all].sort((a: any, b: any) => (b.mtime ?? 0) - (a.mtime ?? 0))) {
        const n = JSON.stringify(w).length + 1;
        if (size + n > WF_MIRROR_MAX) continue;
        size += n;
        kept.push(w);
      }
      kept.sort((a: any, b: any) => (a.id < b.id ? -1 : a.id > b.id ? 1 : 0));
      return kept.length < all.length ? { items: kept, deleted, unsynced: all.length - kept.length } : { items: kept, deleted };
    };
    const applyWf = (d: any) => { userWf = d; save(WF_MIRROR, mirrorOf(d)); };
    async function loadWorkflows() {
      try {
        let d = await api("/api/ai/workflows", { signal: v.signal });
        const m = load<any>(WF_MIRROR, null);
        // Another computer's copy arrived through the account sync: merge it (newer edit wins per workflow).
        if (m && Array.isArray(m.items) && JSON.stringify(m) !== JSON.stringify(mirrorOf(d))) d = await post("/api/ai/workflows/sync", m);
        applyWf(d);
      } catch { /* the built-in scripts still work */ }
    }
    function downloadJson(name: string, doc: unknown) {
      const a = el("a", { href: URL.createObjectURL(new Blob([JSON.stringify(doc, null, 2)], { type: "application/json" })), download: name });
      document.body.append(a);
      a.click();
      setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
    }
    function exportWf() {
      const items = (userWf?.items ?? []).map(({ id: _i, mtime: _m, updated: _u, ...x }: any) => x);
      downloadJson("personalbb-ask-workflows.json", { format: "personalbb.ask-workflows", version: 1, exported: new Date().toISOString(), items });
    }
    function importWf() {
      const inp = el("input", { type: "file", accept: ".json,application/json" }) as HTMLInputElement;
      inp.onchange = async () => {
        const f = inp.files?.[0];
        if (!f) return;
        if (f.size > 1_000_000) return toast(t("Arquivo grande demais", "File too large"));
        try {
          const d = await post("/api/ai/workflows/import", { doc: await f.text() });
          applyWf(d);
          toast(t(`${d.added} importado(s), ${d.skipped} já existia(m)`, `${d.added} imported, ${d.skipped} already there`) +
                (d.errors?.length ? ` · ${d.errors.length} ${t("com erro", "with errors")}: ${d.errors[0]}` : ""), 6000);
        } catch (e) { toast(String((e as Error).message), 6000); }
      };
      inp.click();
    }
    async function distillConv() {
      if (!convId) return toast(t("Abra uma conversa primeiro", "Open a thread first"));
      if (busy) return toast(t("Aguarde a resposta atual", "Wait for the current answer"));
      if (needsConsent(st)) return showConsent();
      const sh = sheet(t("Salvar como workflow", "Save as workflow"),
        el("div", { class: "ai-progress" }, t("a IA está resumindo a conversa num workflow…", "AI is distilling the thread into a workflow…")));
      try {
        const d = await post("/api/ai/workflows/distill", { conv_id: convId });
        refreshMeta();
        editor(d.draft, `${t("Rascunho da IA", "AI draft")} (${usd(d.cost)}) — ${t("revise e salve", "review and save")}`);
      } catch (e) {
        sh.querySelector(".ai-sheet-in")?.replaceChildren(isConsentError(e) ? consentLine(() => { sh.remove(); markNoConsent(); showConsent(); })
          : el("div", { class: "down" }, String((e as Error).message)));
      }
    }
    /** The workflow editor (new, edit, or the model's draft): title, description, parameters, ordered steps. */
    function editor(w?: any, note?: string) {
      const types: string[] = userWf?.param_types ?? ["ticker", "tickers", "period", "text", "number", "date"];
      const toolNames: string[] = (userWf?.tools ?? ["api_get", "run_sql", "read_panel", "show_chart", "show_table", "open_panel", "suggest_command"])
        .filter((x: string) => x !== "suggest_followups");
      const d: any = JSON.parse(JSON.stringify(w ?? {
        title: "", description: "",
        params: [{ name: "TICKER", type: "ticker", label: t("Ativo", "Security"), default: sec ?? "" }],
        steps: [{ prompt: t("Faça um resumo de $TICKER: ", "Summarise $TICKER: "), tools: [] }],
      }));
      const field = (label: string, node: Node) => el("label", { class: "aio-wf-f" }, el("span", {}, label), node);
      const title = el("input", { class: "field", value: d.title, maxlength: "80", oninput: () => { d.title = title.value; } }) as HTMLInputElement;
      const desc = el("textarea", { class: "field", rows: "2", maxlength: "400", oninput: () => { d.description = desc.value; } }) as HTMLTextAreaElement;
      desc.value = d.description ?? "";
      const paramsBox = el("div", { class: "aio-wf-ps" });
      const stepsBox = el("div", { class: "aio-wf-ss" });
      const paintParams = () => paramsBox.replaceChildren(...d.params.map((p: any, i: number) => {
        const name = el("input", { class: "field", value: `${p.name}`, maxlength: "17", title: t("Nome, usado nas perguntas como $NOME", "Name, used in the questions as $NAME"),
                                   oninput: () => { p.name = name.value.replace(/^\$/, "").toUpperCase(); } }) as HTMLInputElement;
        const type = el("select", { class: "field", onchange: () => { p.type = type.value; } }, ...types.map((x) => el("option", { value: x, selected: x === p.type }, x))) as HTMLSelectElement;
        const dflt = el("input", { class: "field", value: p.default ?? "", placeholder: t("padrão", "default"), oninput: () => { p.default = dflt.value; } }) as HTMLInputElement;
        const label = el("input", { class: "field", value: p.label ?? "", placeholder: t("descrição", "label"), maxlength: "40", oninput: () => { p.label = label.value; } }) as HTMLInputElement;
        return el("div", { class: "aio-wf-p" }, name, type, dflt, label,
          el("button", { class: "ibtn sm", title: t("Remover", "Remove"), "aria-label": t("Remover", "Remove"), onclick: () => { d.params.splice(i, 1); paintParams(); } }, icon("close", "", 1.8)));
      }), el("button", { class: "ai-act-b", onclick: () => { if (d.params.length < 8) { d.params.push({ name: "", type: "text", label: "", default: "" }); paintParams(); } } },
             t("+ Parâmetro", "+ Parameter")));
      const paintSteps = () => stepsBox.replaceChildren(...d.steps.map((st: any, i: number) => {
        const q = el("textarea", { class: "field", rows: "3", maxlength: "2000", oninput: () => { st.prompt = q.value; } }) as HTMLTextAreaElement;
        q.value = st.prompt ?? "";
        st.tools ??= [];
        const pins = el("details", { class: "aio-wf-pin" },
          el("summary", {}, st.tools.length ? `${t("ferramentas", "tools")}: ${st.tools.join(", ")}` : t("todas as ferramentas", "all tools")),
          ...toolNames.map((n) => {
            const cb = el("input", { type: "checkbox", checked: st.tools.includes(n),
                                     onchange: () => { st.tools = cb.checked ? [...st.tools, n] : st.tools.filter((x: string) => x !== n); } }) as HTMLInputElement;
            return el("label", {}, cb, n);
          }));
        const move = (k: number) => { const j = i + k; if (j < 0 || j >= d.steps.length) return; [d.steps[i], d.steps[j]] = [d.steps[j], d.steps[i]]; paintSteps(); };
        return el("div", { class: "aio-wf-s" },
          el("div", { class: "aio-wf-sh" }, el("b", {}, `${t("Etapa", "Step")} ${i + 1}`), el("span", { class: "tb-spacer" }),
            el("button", { class: "ibtn sm", title: t("Subir", "Up"), "aria-label": t("Subir", "Up"), onclick: () => move(-1) }, icon("up", "", 1.8)),
            el("button", { class: "ibtn sm", title: t("Descer", "Down"), "aria-label": t("Descer", "Down"), onclick: () => move(1) }, icon("down", "", 1.8)),
            el("button", { class: "ibtn sm", title: t("Remover", "Remove"), "aria-label": t("Remover", "Remove"), onclick: () => { if (d.steps.length > 1) { d.steps.splice(i, 1); paintSteps(); } } }, icon("close", "", 1.8))),
          q, pins);
      }), el("button", { class: "ai-act-b", onclick: () => { if (d.steps.length < 10) { d.steps.push({ prompt: "", tools: [] }); paintSteps(); } } }, t("+ Etapa", "+ Step")));
      paintParams();
      paintSteps();
      const err = el("div", { class: "down" });
      const sh = sheet(w?.id ? t("Editar workflow", "Edit workflow") : t("Novo workflow", "New workflow"),
        ...(note ? [el("div", { class: "ai-meta aio-wf-note" }, note)] : []),
        field(t("Título", "Title"), title), field(t("Descrição", "Description"), desc),
        el("div", { class: "sect aio-wf-h" }, t("Parâmetros", "Parameters")),
        el("div", { class: "ai-meta" }, t("Use-os nas perguntas como $TICKER, $PERIOD, $PEERS…", "Use them in the questions as $TICKER, $PERIOD, $PEERS…")), paramsBox,
        el("div", { class: "sect aio-wf-h" }, t("Etapas (enviadas em ordem, na mesma conversa)", "Steps (sent in order, in one thread)")), stepsBox,
        err,
        el("div", { class: "aio-wf-acts" },
          el("button", { class: "btn primary", onclick: async () => {
            try {
              const r = await post("/api/ai/workflows", { ...d, id: w?.id });
              applyWf(r);
              toast(t("Workflow salvo", "Workflow saved"));
              sh.remove();
              paintTabs();
            } catch (e) { err.textContent = String((e as Error).message); }
          } }, t("Salvar", "Save")),
          ...(w?.id ? [el("button", { class: "ai-act-b", onclick: async () => {
            if (!confirm(t(`Apagar o workflow “${w.title}”?`, `Delete the workflow “${w.title}”?`))) return;
            try { applyWf(await post("/api/ai/workflows/delete", { id: w.id })); sh.remove(); paintTabs(); } catch (e) { err.textContent = String((e as Error).message); }
          } }, t("Apagar", "Delete"))] : [])));
      title.focus();
    }
    /** Fill the parameters, then run the steps as questions of a new thread. */
    function runSheet(w: any) {
      const inputs = new Map<string, HTMLInputElement>();
      const rows = w.params.map((p: any, i: number) => {
        const val = p.type === "ticker" && i === 0 && sec ? sec : p.default ?? "";
        const inp = el("input", { class: "field", value: val, placeholder: p.type === "period" ? "1Y" : p.type === "date" ? "AAAA-MM-DD" : p.type === "tickers" ? "VALE3, PETR4" : "" }) as HTMLInputElement;
        inputs.set(p.name, inp);
        return el("label", { class: "aio-wf-f" }, el("span", {}, `$${p.name}${p.label ? ` — ${p.label}` : ""} (${p.type})`), inp);
      });
      const err = el("div", { class: "down" });
      const go = async () => {
        try {
          const d = await post("/api/ai/workflows/render", { id: w.id, lang: appSettings.lang === "en" ? "en" : "pt",
                                                             values: Object.fromEntries([...inputs].map(([k, x]) => [k, x.value])) });
          sh.remove();
          runSteps(d.title, d.steps);
        } catch (e) { err.textContent = String((e as Error).message); }
      };
      const sh = sheet(w.title, ...(w.description ? [el("div", { class: "ai-meta" }, w.description)] : []), ...rows,
        el("ol", { class: "aio-wf-prev" }, ...w.steps.map((x: any) => el("li", {}, x.prompt, x.tools?.length ? el("small", {}, ` [${x.tools.join(", ")}]`) : null))),
        err,
        el("div", { class: "aio-wf-acts" }, el("button", { class: "btn primary", onclick: go }, t("Executar", "Run")),
          el("button", { class: "ai-act-b", onclick: () => { sh.remove(); editor(w.builtin ? copyOf(w) : w); } },
            w.builtin ? t("Editar uma cópia", "Edit a copy") : t("Editar", "Edit"))));
      for (const x of inputs.values()) x.addEventListener("keydown", (e) => { if (e.key === "Enter") go(); });
      [...inputs.values()][0]?.focus();
    }
    async function runSteps(title: string, steps: { prompt: string; tools: string[] }[]) {
      if (busy) return toast(t("Aguarde a resposta atual", "Wait for the current answer"));
      newThread();
      for (let i = 0; i < steps.length; i++) {
        await send(steps[i].prompt, undefined, { pin: steps[i].tools, label: `${title} · ${i + 1}/${steps.length}` });
        if (lastOutcome !== "ok") {
          if (i < steps.length - 1) toast(t(`Workflow parado na etapa ${i + 1} de ${steps.length}`, `Workflow stopped at step ${i + 1} of ${steps.length}`));
          break;
        }
      }
    }
    function attachPop(anchor: HTMLElement) {
      const inp = el("input", { class: "field", placeholder: t("ticker, ex.: VALE3", "ticker, e.g. VALE3"), maxlength: "24" }) as HTMLInputElement;
      const add = () => {
        const id = inp.value.trim().toUpperCase();
        if (!id) return;
        if (!looksLikeTicker(id)) return toast(t(`"${id}" não parece um ticker`, `"${id}" does not look like a ticker`));
        if (attach.filter((a) => a.kind !== "screen").length >= 5) return toast(t("Até 5 anexos por pergunta", "Up to 5 attachments per question"));
        attach.push({ kind: "security", id });
        paintAttach();
        closePops();
        ta.focus();
      };
      inp.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); add(); } });
      // The main list under its on-screen name in W (PRINCIPAL until renamed), as ERN and CGRID show it.
      const lists: Record<string, string[]> = { [mainListName()]: load<string[]>("pbb.watch", DEFAULT_WATCH), ...load<Record<string, string[]>>("pbb.lists", {}) };
      openPop(anchor, "above",
        el("div", { class: "ai-pop-h" }, t("Anexar ativo", "Attach a security")),
        el("div", { class: "ai-pop-row" }, inp, el("button", { class: "btn primary", onclick: add }, t("Anexar", "Attach"))),
        el("div", { class: "ai-pop-h" }, t("Listas do W", "W lists")),
        ...Object.entries(lists).filter(([, xs]) => Array.isArray(xs) && xs.length).map(([name, xs]) =>
          el("button", { class: "ai-pop-i", onclick: () => {
            if (attach.filter((a) => a.kind !== "screen").length >= 5) return toast(t("Até 5 anexos por pergunta", "Up to 5 attachments per question"));
            attach.push({ kind: "list", name, tickers: xs.slice(0, 60) });
            paintAttach();
            closePops();
          } }, `${name}`, el("small", {}, `${xs.length} · ${xs.slice(0, 8).join(", ")}${xs.length > 8 ? "…" : ""}`))),
        el("div", { class: "ai-pop-note" }, t("Arquivos não podem ser anexados: o ASK só lê os dados do terminal.",
                                              "Files can't be attached: ASK only reads the terminal's data.")));
      setTimeout(() => inp.focus());
    }

    // ---- sheets (History, Get Started, What's New)
    function sheet(title: string, ...body: Node[]): HTMLElement {
      main.querySelector(".ai-sheet")?.remove();
      const s = el("div", { class: "ai-sheet" },
        el("div", { class: "ai-sheet-h" }, el("div", { class: "ai-sheet-hi" }, el("b", {}, title),
          el("button", { class: "ibtn", title: t("Fechar", "Close"), "aria-label": t("Fechar", "Close"), onclick: () => { s.remove(); paintTabs(); } }, icon("close", "", 1.7)))),
        el("div", { class: "ai-sheet-b" }, el("div", { class: "ai-sheet-in" }, ...body)));
      main.append(s);
      return s;
    }
    function guide() {
      sheet(t("Primeiros passos", "Get Started"), md(t(GUIDE_PT, GUIDE_EN)),
        el("div", { class: "ai-meta ai-guide-foot" },
          st ? `${t("Hoje", "Today")}: ${usd(st.spent_today)} ${t("de", "of")} ${usd(st.settings.budget_usd)} · ${t("carteira", "portfolio")}: ${st.settings.allow_portfolio ? t("permitida", "allowed") : t("bloqueada", "blocked")} · web: ${st.settings.allow_web ? t("ligada", "on") : t("desligada", "off")}` : ""));
    }
    function whatsNew() {
      save("pbb.ask.news.seen", NEWS_ID);
      newsDot.hidden = true;
      sheet(t("Novidades", "What's New"), ...WHATS_NEW.map(([d, pt, en]) =>
        el("div", { class: "ai-news-i" }, el("span", { class: "ai-news-d" }, shortDate(d) || d), el("span", {}, t(pt, en)))));
    }
    async function history() {
      const s = sheet(t("Histórico", "History"), el("div", { class: "ai-progress" }, t("carregando…", "loading…")));
      s.classList.add("ai-hist-sheet");
      paintTabs();
      const inner = s.querySelector(".ai-sheet-in")!;
      try {
        const d = await api("/api/ai/conv", { signal: v.signal });
        inner.replaceChildren(...(d.items.length ? d.items.map((c: any) =>
          // The current thread is already on screen (maybe still answering): just close the sheet.
          el("div", { class: `ai-hist${c.id === convId ? " ai-cur" : ""}`, onclick: () => { s.remove(); if (c.id !== convId) openConv(c.id); else paintTabs(); } },
            el("span", { class: "ai-hist-t", title: c.title || c.id }, c.title || c.id),
            el("span", { class: "ai-hist-d" }, dateTime(c.updated)),
            el("button", { class: "ibtn sm", title: t("Apagar conversa", "Delete conversation"), "aria-label": t("Apagar conversa", "Delete conversation"), onclick: async (e: Event) => {
              e.stopPropagation();
              if (c.id === convId) busy?.abort();
              try {
                await post(`/api/ai/conv/${c.id}/delete`, {});
                if (c.id === convId) newThread();
                else refreshTabs();
                history();
              } catch (err) { toast(String((err as Error).message)); }
            } }, icon("trash"))))
          : [el("div", { class: "ai-meta" }, t("Nenhuma conversa ainda.", "No conversations yet."))]));
      } catch (e) {
        inner.replaceChildren(el("div", { class: "down" }, String((e as Error).message)));
      }
    }

    function newThread() {
      busy?.abort();
      convId = null;
      save(convKey, null);
      col.replaceChildren();
      resetTools();
      attach = [];
      paintAttach();
      main.querySelector(".ai-sheet")?.remove();
      showHome();
      ta.focus();
      refreshTabs();
    }

    /** The nav's foot: the model of the chosen answer mode, then today's spend against the ceiling (in the warning
     *  colour from 80 % of it). */
    function paintMeta() {
      if (!st) return;
      const label = modeModel(st, askMode) || mainModel(st);
      const budget = Number(st.settings.budget_usd) || 0;
      metaEl.replaceChildren(el("div", { class: "ai-nav-model" }, label),
        el("div", { class: "ai-nav-use" }, el("b", {}, usd(st.spent_today)), ` / ${num(budget, 2)} · ${t("hoje", "today")}`));
      metaEl.classList.toggle("ai-warn", budget > 0 && st.spent_today >= 0.8 * budget);
      metaEl.title = t(`Gasto de IA hoje: ${usd(st.spent_today)} de ${usd(budget)} (teto diário em Ajustes)`,
                       `AI spend today: ${usd(st.spent_today)} of ${usd(budget)} (daily ceiling in Settings)`);
      paintColl();
    }

    async function refreshMeta() {
      try {
        st = await aiStatus(v.signal);
        const label = mainModel(st);
        v.status({ source: vendor.label, base: `${label} · ${t("hoje", "today")} ${usd(st.spent_today)} / ${usd(st.settings.budget_usd)}`,
                   badge: st.key ? "fresh" : "stale", badgeText: st.key ? t("IA pronta", "AI ready") : t("sem chave", "no key") });
        keyNote.hidden = !!st.key;
        paintMode();
      } catch (e) {
        // The shell stays usable (history, workflows, the box); the status line says why the AI is not ready.
        if ((e as Error)?.name === "AbortError" || v.signal.aborted) return;
        v.status({ source: vendor.label, base: String((e as Error)?.message ?? e), badge: "error", badgeText: t("IA indisponível", "AI unavailable") });
      }
    }

    // ---- thread rendering
    function userBubble(text: string, ctx?: any) {
      // ctx.attach as sent: a screen attachment is { kind: "screen", slot } (+ `label` on the live bubble only)
      const att: any[] = ctx?.attach ?? [];
      const attLine = att.length ? el("span", { class: "ai-ubub-att" }, `${t("anexos", "attached")}: ${att.map((a) => (a.kind === "security" ? a.id : a.kind === "list" ? `W ${a.name}`
        : a.kind === "screen" ? `${t("painel", "panel")} ${a.slot ?? "?"}${a.label ? `: ${a.label}` : ""}` : `${t("painel", "panel")} ${panelLabel(a.spec)}`)).join(" · ")}`)
        : typeof ctx?.wf === "string" && ctx.wf ? el("span", { class: "ai-ubub-att" }, `Workflow: ${ctx.wf}`) : null;
      col.append(el("div", { class: "ai-u", role: "group", "aria-label": t("VOCÊ", "YOU") }, el("div", { class: "ai-ubub" }, text, attLine)));
    }

    /** An answer as plain text for the clipboard: [Tn] markers become "[source · id · date]". */
    function plainAnswer(text: string): string {
      return text.replace(new RegExp(`\\s*${TAG}`, "g"), (m) => {
        const ns = [...new Set([...m.matchAll(/\d+/g)].map((x) => Number(x[0])))];
        const parts = ns.map((n) => {
          const x = convTools.find((y) => y.n === n);
          if (!x) return `T${n}`;
          const info = toolInfo(x);
          return [info.src, info.id, shortDate(x.asof)].filter(Boolean).join(" · ");
        });
        return ` [${[...new Set(parts)].join("; ")}]`;
      }).replace(/\*\*([^*]+)\*\*/g, "$1").trim();
    }

    /** One answer. q: the question it answers (Regenerate asks it again, with its context, as a new turn of the same
     *  conversation). */
    function answerBlock(q?: { text: string; ctx?: any }, live = false) {
      const steps = stepsView(live ? agentState : undefined);
      const answer = el("div", { class: "ai-ans" });
      const sug = el("div", { class: "ai-sug" });
      const outs = el("div", { class: "aio-outs" });
      const fups = el("div", { class: "aio-fupw" });
      const foot = el("div", { class: "ai-meta" });
      const raw = { text: "" };
      const copyBtn = el("button", { class: "ibtn sm", title: t("Copiar resposta", "Copy answer"), "aria-label": t("Copiar resposta", "Copy answer") },
        icon("copy", "", 1.6)) as HTMLButtonElement;
      copyBtn.onclick = async () => {
        const txt = plainAnswer(raw.text);
        if (!txt) return;
        try {
          await navigator.clipboard.writeText(txt);
          copyBtn.replaceChildren(icon("check", "", 1.9));
          setTimeout(() => copyBtn.replaceChildren(icon("copy", "", 1.6)), 1200);
        } catch {
          toast(t("Não foi possível copiar", "Could not copy"));
        }
      };
      const regen = q ? el("button", { class: "ibtn sm", title: t("Gerar de novo (pergunta outra vez nesta conversa)", "Regenerate (asks again in this conversation)"),
                                        "aria-label": t("Gerar de novo", "Regenerate"),
                                        onclick: () => (busy ? toast(t("Aguarde a resposta atual ou pare-a", "Wait for the current answer or stop it")) : send(q.text, q.ctx ?? {})) },
                              icon("regen", "", 1.6)) : null;
      const blk = el("div", { class: "ai-a", role: "group", "aria-label": t("IA", "AI") }, steps.el, outs, answer, sug, fups,
        el("div", { class: "ai-a-foot" }, el("span", { class: "ai-a-acts" }, copyBtn, regen), foot));
      col.append(blk);
      const focusTool = (n: number) => steps.focus(n);
      const addOutput = (o: AnyOut, select: boolean) => addOut(o, outs, focusTool, select, o.kind === "panel" ? baseOf(q?.ctx) : null);
      const setFollowups = (qs: string[]) => fups.replaceChildren(...(qs.length ? [AC.followupChips(qs, (q) => send(q))] : []));
      return { blk, steps, answer, sug, foot, raw, focusTool, addOutput, setFollowups };
    }

    // A screen button opens in a new panel beside ASK (the thread stays on screen); without the shell wiring it
    // runs in this panel, as before.
    const openCmd = (cmd: string) => { if (!hostOpen(cmd, "new", [v.panelId]).handled) v.run(cmd); };
    const suggestBtn = (s: any) => el("button", { class: "chip ai-sugb", title: s.why ? `${s.why} — ${t("abre num painel novo", "opens in a new panel")}` : t("Abre num painel novo", "Opens in a new panel"),
                                                   onclick: () => openCmd(s.command) }, icon("open", "", 1.6), el("span", { class: "mn" }, s.command));
    const actLabel = (cmds: string[]) => (cmds.length === 1 ? cmds[0] : `${cmds.length} ${t("painéis", "panels")}: ${cmds.join(" · ")}`);

    /** A screen action from the answer. live: just arrived, so run it now (when auto-run is on); otherwise (history,
     *  auto-run off, no shell wiring) the commands become buttons. `opened` gathers this answer's panels so a second
     *  "active" action does not replace the first one. */
    function actionChip(a: any, live: boolean, opened: number[]): HTMLElement {
      if (a.kind === "edit_workspace") {
        if (!live) return el("div", { class: "card muted" }, t("Alteração de workspace do histórico (somente leitura)", "Workspace edit from history (read-only)"));
        const box = el("div", { class: "card" }, t("Carregando alterações…", "Loading changes…"));
        void (async () => {
          try {
            const detail: { workspace?: any } = {}; window.dispatchEvent(new CustomEvent("pbb:workspace-snapshot", { detail }));
            const workspace = detail.workspace, patch = a.patch;
            if (!workspace || !patch) throw new Error(t("Workspace ou alteração indisponível", "Workspace or patch unavailable"));
            const curId = String(workspace.ws_id ?? workspace.id ?? "");
            if (a.workspace_id && curId !== String(a.workspace_id)) {
              throw new Error(t("Esta alteração pertence a outro workspace; volte à aba original antes de aplicar.", "This edit belongs to another workspace; switch back to the original tab before applying."));
            }
            const mod = await import("../wspatch");
            const preview = await post("/api/ai/workspace/preview", { workspace, patch });
            const reload = async () => {
              const views = JSON.parse(localStorage.getItem("pbb.views") || "{}");
              const fresh = views[workspace.name]; if (!fresh) throw new Error("Workspace unavailable");
              return { ...fresh, name: workspace.name };
            };
            box.replaceChildren(mod.workspacePatchCard({ name: workspace.name, workspace, patch, preview, reload,
              onApplied: (next) => window.dispatchEvent(new CustomEvent("pbb:ask-edit-workspace", { detail: { name: workspace.name, workspace: next } })) }));
          } catch (e) { box.textContent = String(e); }
        })();
        return box;
      }
      if (a.kind === "thesis_review" || a.kind === "propose_thesis_review") {
        const review = a.review ?? a; const tid = review.thesis_id ?? a.thesis_id; const rid = review.id ?? a.review_id;
        const pc = review.proposed_change;
        const hasChange = !!(pc && typeof pc === "object" && Object.keys(pc).length);
        const part = (label: string, value: unknown) => el("div", { class: "ai-review-part" }, el("b", {}, label),
          el("pre", {}, typeof value === "string" ? value : JSON.stringify(value ?? [], null, 2)));
        const renderEvidence = (evs: unknown, srcs: unknown) => {
          const items = [...(Array.isArray(evs) ? evs : []), ...(Array.isArray(srcs) ? srcs : [])];
          if (!items.length) return el("span", { class: "muted" }, "—");
          return el("ul", { class: "ai-review-srcs" }, ...items.map((item: any) => {
            const rawUrl = typeof item?.url === "string" && /^https?:\/\//i.test(item.url) ? item.url : null;
            const label = String(item?.title || item?.route || item?.source || (typeof item === "string" ? item : JSON.stringify(item)));
            const meta = [item?.kind, item?.source, item?.date || item?.asof].filter(Boolean).join(" · ");
            return el("li", {},
              rawUrl ? el("a", { href: rawUrl, target: "_blank", rel: "noopener noreferrer" }, label)
                : el("span", {}, label),
              meta ? el("span", { class: "muted" }, ` (${meta})`) : null);
          }));
        };
        const status = el("span", { class: "muted" }, String(review.status ?? "pending"));
        return el("section", { class: "card ai-review" }, status,
          part(t("Invalidação calculável", "Calculable invalidation"), review.calculable_invalidation),
          el("div", { class: "ai-review-part" }, el("b", {}, t("Evidências textuais e fontes", "Textual evidence and sources")),
            renderEvidence(review.textual_evidence, review.sources)),
          part(t("Interpretação de IA — gerado por IA", "AI interpretation — AI generated"), review.ai_interpretation),
          part(t("Alteração proposta na tese", "Proposed thesis change"), hasChange ? pc : t("Nenhuma alteração proposta.", "No change proposed.")),
          el("button", { class: "btn primary", disabled: !tid || !rid || !hasChange || review.status === "applied", onclick: async (e: Event) => {
            const button = e.currentTarget as HTMLButtonElement; button.disabled = true;
            try { await post(`/api/tese/${encodeURIComponent(tid)}/review/${encodeURIComponent(rid)}/apply`, { confirm: true }); status.textContent = t("Aplicada", "Applied"); }
            catch (error) { toast(String(error)); button.disabled = false; }
          } }, t("Confirmar e aplicar à tese", "Confirm & apply to thesis")));
      }
      if (a.kind === "open_workspace") return workspaceChip(a, live);
      const cmds: string[] = a.commands ?? [];
      const buttons = (note?: string) => el("div", { class: "ai-act ai-act-off" },
        ...cmds.map((c) => suggestBtn({ command: c, why: a.why })), note ? el("span", { class: "ai-act-why" }, note) : null);
      if (!live || !a.auto) return buttons();
      const done: { cmd: string; undo(): void }[] = [];
      const failed: string[] = [];
      let wired = true;
      for (const c of cmds) {
        const d = hostOpen(c, a.kind === "open_panel" ? a.where : "new", [v.panelId, ...opened]);
        if (!d.handled) { wired = false; break; }
        if (d.result) { done.push({ cmd: c, undo: d.result.undo }); opened.push(d.result.panelId); } else failed.push(c);
      }
      if (!wired) return buttons(t("abra pelo botão", "open with the button"));
      const chip = el("div", { class: "ai-act" });
      const paint = (undone: boolean) => chip.replaceChildren(
        el("i", { class: `dot${undone ? "" : " ok"}` }),
        el("span", { class: "ai-act-t" }, undone ? t("Desfeito", "Undone") : t("Abriu", "Opened"), " ", el("b", {}, actLabel(done.map((x) => x.cmd)))),
        ...(a.why ? [el("span", { class: "ai-act-why", title: a.why }, a.why)] : []),
        undone
          ? el("button", { class: "ai-act-b", onclick: () => chip.replaceWith(actionChip({ ...a, commands: done.map((x) => x.cmd), where: "new" }, true, [])) },
               t("Abrir de novo", "Open again"))
          : el("button", { class: "ai-act-b", title: t("Fecha os painéis abertos / volta o painel ao que era", "Closes the panels opened / restores the panel"),
                           onclick: () => { for (const x of [...done].reverse()) x.undo(); paint(true); } }, t("Desfazer", "Undo")));
      if (!done.length) return el("div", { class: "ai-act ai-act-x" }, el("i", { class: "dot bad" }), `${t("Não abriu", "Did not open")} ${failed.join(" · ")}`);
      paint(false);
      if (failed.length) chip.append(el("span", { class: "ai-act-why down" }, `${t("não abriu", "did not open")}: ${failed.join(" · ")}`));
      return chip;
    }

    /** open_workspace (docs/ai-screens.md §1). live + auto: the workspace is created now (a new tab, no switch) and the
     *  chip reads "Created workspace <name> · N panels · Open · Undo"; Open waits for the answer to end (switching
     *  disposes this panel). Auto-run off, a replayed answer or no host (popped-out window): "Create workspace" on a
     *  click (the same path); a replay whose workspace still exists shows it as created (Open · Undo). */
    function workspaceChip(a: any, live: boolean): HTMLElement {
      const entries: { command: string; group: string | null }[] = (Array.isArray(a.panels) && a.panels.length
        ? a.panels.map((p: any) => ({ command: String(p?.command ?? "").trim(), group: typeof p?.group === "string" ? p.group : null }))
        : (a.commands ?? []).map((c: any) => ({ command: String(c ?? "").trim(), group: null }))).filter((x: { command: string }) => x.command).slice(0, 8);
      const name = String(a.name ?? "").trim().slice(0, 40) || "ASK";
      const layout = typeof a.layout === "string" ? a.layout : "auto";
      const hasDraft = (a.panels ?? []).some((p: any) => p?.draft) || entries.some((x) => /^AIP\s+DRAFT\b/i.test(x.command));
      const key = a.id ? String(a.id) : `${convId ?? "-"}:${name}`;
      // panels the workspace would hold (what the host would leave out is not counted)
      const usable = entries.filter((x) => { const p = parse(x.command); return p.kind === "fn" && !WS_REFUSED.has(p.ctx.fn); }).length;
      const made = () => load<Record<string, string>>(WS_MADE_KEY, {});
      const remember = (n: string | null) => {
        const all = made();
        if (n) all[key] = n; else delete all[key];
        save(WS_MADE_KEY, Object.fromEntries(Object.entries(all).slice(-200)));
      };
      const nPanels = (n: number) => `${n} ${n === 1 ? t("painel", "panel") : t("painéis", "panels")}`;
      const chip = el("div", { class: "ai-act ai-ws" });
      let res: AskWorkspaceResult | null = null;
      let state: "made" | "found" | "undone" | "offer" | "failed" = "offer";
      let skipped: string[] = [];
      /** The workspace named `n` exists: its result (Open / Undo), else null. */
      const find = (n: string) => { const d = hostWorkspace("find", n, layout, entries); return d.handled ? d.result ?? null : null; };
      const create = (click: boolean) => {
        const d = hostWorkspace("create", name, layout, entries);
        if (!d.handled) {
          if (click) toast(t("Abra workspaces na janela principal", "Open workspaces from the main window"));
          return paint();
        }
        skipped = [...d.skipped, ...(d.result?.skipped ?? [])].filter((x, i, xs) => xs.indexOf(x) === i);
        if (!d.result || !d.result.created) { state = "failed"; return paint(); }
        res = d.result;
        remember(res.name);
        state = "made";
        paint();
      };
      const why = () => [...(a.why ? [el("span", { class: "ai-act-why", title: a.why }, a.why)] : []),
                         ...(hasDraft ? [el("span", { class: "ai-act-why", title: t("Inclui o rascunho do painel de IA desta conversa (ainda não salvo)", "Includes this conversation's AI panel draft (not saved yet)") },
                                            t("com o rascunho do painel", "with the panel draft"))] : [])];
      const skippedEl = () => (skipped.length ? [el("span", { class: "ai-act-why down", title: skipped.join("\n") }, `${t("não incluídos", "left out")}: ${skipped.join(" · ")}`)] : []);
      let shown = false;
      function paint() {
        // a chip that left the thread (new thread, another conversation) stops listening
        if (chip.isConnected) shown = true;
        else if (shown) { busyWatch.delete(paint); return; }
        const answering = !!busy;
        if ((state === "made" || state === "found") && res) {
          const r = res;
          const openB = el("button", { class: "ai-act-b", disabled: answering,
                                       title: answering ? t("Disponível quando a resposta terminar: trocar de workspace fecha este ASK e cortaria a resposta",
                                                            "Available when the answer ends: switching workspaces closes this ASK and would cut the answer")
                                                        : t(`Ir para o workspace “${r.name}”`, `Go to the workspace “${r.name}”`),
                                       onclick: () => { if (busy) return; if (!r.exists()) { toast(t("Este workspace não existe mais", "This workspace no longer exists")); remember(null); state = "undone"; return paint(); } r.open(); } },
            t("Abrir", "Open"));
          const undoB = el("button", { class: "ai-act-b", title: t("Exclui o workspace e a aba dele", "Deletes the workspace and its tab"),
                                       onclick: () => { if (r.undo()) { remember(null); state = "undone"; paint(); } } }, t("Desfazer", "Undo"));
          chip.className = "ai-act ai-ws";
          chip.replaceChildren(el("i", { class: "dot ok" }), icon("workspace", "ai-ws-ic", 1.6),
            el("span", { class: "ai-act-t", title: r.name }, state === "made" ? t("Criou o workspace", "Created workspace") : t("Workspace", "Workspace"), " ", el("b", {}, r.name),
              ` · ${nPanels(r.created)}`),
            openB, undoB, ...why(), ...skippedEl());
          return;
        }
        if (state === "failed") {
          chip.className = "ai-act ai-ws ai-act-x";
          chip.replaceChildren(el("i", { class: "dot bad" }), el("span", { class: "ai-act-t" }, t("Não criou o workspace: nenhum comando válido", "Did not create the workspace: no valid command")), ...skippedEl());
          return;
        }
        // offer / undone: create on a click; a workspace already under that name can be opened
        const existing = find(name);
        chip.className = "ai-act ai-ws ai-ws-off";
        chip.replaceChildren(el("i", { class: "dot" }), icon("workspace", "ai-ws-ic", 1.6),
          el("span", { class: "ai-act-t", title: entries.map((x) => x.command).join("\n") },
            state === "undone" ? t("Workspace removido", "Workspace removed") : t("Workspace", "Workspace"), " ", el("b", {}, name), ` · ${nPanels(usable)}`),
          el("button", { class: "ai-act-b", title: t("Cria o workspace numa aba nova (sem trocar de tela)", "Creates the workspace in a new tab (without switching)"), onclick: () => create(true) },
            state === "undone" ? t("Criar de novo", "Create again") : t("Criar workspace", "Create workspace")),
          ...(existing && existing.exists() ? [el("button", { class: "ai-act-b", disabled: answering,
                                                         title: answering ? t("Disponível quando a resposta terminar", "Available when the answer ends") : t(`Ir para o workspace “${name}”`, `Go to the workspace “${name}”`),
                                                         onclick: () => { if (!busy) existing.open(); } }, t("Abrir", "Open"))] : []),
          ...why());
      }
      busyWatch.add(paint);
      if (live && a.auto) create(false);
      else {
        const prev = made()[key];
        const found = prev ? find(prev) : null;
        if (found) { res = found; state = "found"; }
        else if (prev) remember(null);
        paint();
      }
      return chip;
    }
    /** ASK memory (docs/ai-memory.md §2): a note the model proposed, as a chip "Remember: <note> · Save · Dismiss".
     *  Save posts it (with this conversation) and the chip reads "Saved · Undo"; Dismiss removes the chip and records
     *  it per conversation so a replay does not offer it again. A replay whose note is already in memory shows as
     *  Saved. Errors (limit, memory off) stay in the chip. */
    function memoryChip(m: { id?: string; note: string; scope?: string }, live: boolean): HTMLElement {
      const note = String(m.note ?? "").trim();
      const scope = String(m.scope || "global").trim() || "global";
      const dkey = memKey(`${scope}:${note}`);
      const conv = convId;
      const chip = el("div", { class: "ai-act ai-mem", hidden: !live });
      let state: "offer" | "saved" = "offer";
      let itemId = "";
      let err = "";
      let working = false;
      const sbadge = scope !== "global" ? el("span", { class: "badge" }, scope) : null;
      const paint = () => {
        chip.className = `ai-act ai-mem${state === "offer" ? " ai-mem-off" : ""}`;
        const msg = err ? [el("span", { class: "ai-mem-err down", role: "alert" }, err)] : [];
        if (state === "saved") {
          chip.replaceChildren(el("i", { class: "dot ok" }), icon("memory", "ai-mem-ic", 1.6), ...(sbadge ? [sbadge] : []),
            el("span", { class: "ai-act-t ai-mem-t", title: note }, el("span", { class: "ai-mem-k" }, t("Salvo", "Saved")), " ", note),
            el("button", { class: "ai-act-b", disabled: working, title: t("Apaga esta nota da memória", "Deletes this note from memory"), onclick: undo }, t("Desfazer", "Undo")), ...msg);
          return;
        }
        chip.replaceChildren(el("i", { class: "dot" }), icon("memory", "ai-mem-ic", 1.6), ...(sbadge ? [sbadge] : []),
          el("span", { class: "ai-act-t ai-mem-t", title: note }, el("span", { class: "ai-mem-k" }, t("Lembrar", "Remember")), ": ", note),
          el("button", { class: "ai-act-b", disabled: working, title: t("Guarda esta nota na memória do ASK (enviada com as próximas perguntas)", "Saves this note in ASK memory (sent with your next questions)"), onclick: saveIt }, t("Salvar", "Save")),
          el("button", { class: "ai-act-b ai-act-q", disabled: working, onclick: dismiss }, t("Dispensar", "Dismiss")), ...msg);
      };
      const saveIt = async () => {
        if (working) return;
        working = true; err = ""; paint();
        try {
          const r = await post("/api/ai/memory", { note, scope, ...(conv ?? convId ? { conv_id: conv ?? convId } : {}) });
          itemId = String(r?.id ?? r?.item?.id ?? "");
          state = "saved";
          memP = null;
        } catch (e) { err = String((e as Error).message ?? e); }
        working = false; paint();
      };
      const undo = async () => {
        if (working) return;
        working = true; err = ""; paint();
        try {
          if (itemId) await post(`/api/ai/memory/${encodeURIComponent(itemId)}/delete`, {});
          state = "offer"; itemId = "";
          memP = null;
        } catch (e) { err = String((e as Error).message ?? e); }
        working = false; paint();
      };
      const dismiss = () => {
        const k = conv ?? convId;
        if (k) {
          const all = load<Record<string, string[]>>(MEM_DISMISSED_KEY, {});
          const xs = (all[k] ?? []).filter((x) => x !== dkey && x !== memKey(note));
          xs.push(dkey);
          delete all[k];
          all[k] = xs.slice(-40);  // re-inserted last: the cap below keeps the most recent conversations
          save(MEM_DISMISSED_KEY, Object.fromEntries(Object.entries(all).slice(-200)));
        }
        chip.remove();
      };
      paint();
      if (!live) {
        // replay: already in memory → Saved; dismissed in this conversation → nothing; the list is fetched once, lazily
        const dismissed = conv ? (load<Record<string, string[]>>(MEM_DISMISSED_KEY, {})[conv] ?? []) : [];
        if (conv && (dismissed.includes(dkey) || dismissed.includes(memKey(note)))) { chip.hidden = true; chip.remove(); return chip; }
        memItems().then((items) => {
          const hit = items?.find((x: any) => memKey(String(x.note ?? "")) === memKey(note) && String(x.scope || "global") === scope);
          if (hit) { state = "saved"; itemId = String(hit.id); paint(); }
          chip.hidden = false;
        });
      }
      return chip;
    }
    // The memory list, fetched once per conversation load (only when the transcript has proposals); null on failure.
    let memP: Promise<any[] | null> | null = null;
    const memItems = (): Promise<any[] | null> => (memP ??= api("/api/ai/memory", { signal: v.signal }).then((d: any) => (Array.isArray(d?.items) ? d.items : [])).catch(() => null));

    // Citation numbers run across the conversation, so a follow-up may cite a call from an earlier answer: chips
    // look tools up in convTools and a click opens the step list of the answer that made the call.
    let convTools: MdTool[] = [];
    const focusBy = new Map<number, (n: number) => void>();
    const mdOpts = (final = false): MdOpts => ({ tools: convTools, onTool: (n) => focusBy.get(n)?.(n), final });
    const addTools = (xs: MdTool[], focus: (n: number) => void) => {
      for (const x of xs) {
        if (isAction(x.name)) continue;
        convTools.push(x);
        if (x.n != null) focusBy.set(x.n, focus);
      }
    };
    /** A new or reloaded thread: no calls, no outputs (inline or in the canvas). */
    const resetTools = () => { convTools = []; focusBy.clear(); memP = null; clearOuts(); };

    function renderTurn(turn: any, q?: { text: string; ctx?: any }) {
      const b = answerBlock(q);
      const tools: MdTool[] = turn.tools ?? [];
      addTools(tools, b.focusTool);
      b.steps.set(tools);
      b.steps.finish("ok", null);  // the time it took is not stored: "N steps"
      b.raw.text = turn.text || "";
      b.answer.replaceChildren(md(turn.text || "", mdOpts(true)));
      for (const a of turn.actions ?? []) b.sug.append(actionChip(a, false, []));
      for (const s of turn.suggest ?? []) b.sug.append(suggestBtn(s));
      for (const o of turn.outputs ?? []) b.addOutput(o, false);
      if (st?.memory) for (const m of turn.memories ?? []) if (m?.note) b.sug.append(memoryChip(m, false));
      b.setFollowups(turn.followups ?? []);
      b.foot.textContent = turn.cost != null ? `${turn.model ?? ""} · ${usd(turn.cost)}` : "";
    }

    async function loadConv(id: string) {
      try {
        const c = await api(`/api/ai/conv/${id}`, { signal: v.signal });
        await mods;
        if (v.signal.aborted || convId !== id) return;
        col.replaceChildren();
        resetTools();
        if (!c.transcript?.length) return showHome();
        showThread();
        let q: { text: string; ctx?: any } | undefined;
        for (const turn of c.transcript) {
          if (turn.role === "user") { userBubble(turn.text, turn.ctx); q = { text: turn.text, ctx: turn.ctx }; }
          else renderTurn(turn, q);
        }
        const last = outRecs[outRecs.length - 1];
        if (last) canvas.select(last.id);  // the canvas opens on the thread's latest output
        log.scrollTop = log.scrollHeight;
        updDown();
      } catch (e) {
        if ((e as Error).name === "AbortError") return;
        convId = null;
        save(convKey, null);
        showHome();
      }
    }
    function openConv(id: string) {
      if (busy) busy.abort();
      convId = id;
      save(convKey, id);
      paintTabs();
      loadConv(id);
    }

    async function optimize() {
      const text = ta.value.trim();
      if (!text) { toast(t("Escreva a pergunta antes de otimizar", "Type a question before optimizing")); ta.focus(); return; }
      if (st && !st.key) { keyNote.hidden = false; return; }
      if (needsConsent(st)) { showConsent(() => optimize()); return; }
      optBtn.disabled = true;
      // the icon button widens to "✧ Optimizing…" while the rewrite runs
      const label = el("span", {}, t("Otimizando…", "Optimizing…"));
      optBtn.classList.add("ai-ctl-busy");
      optBtn.append(label);
      try {
        // panels on screen are not sent with a rewrite (no ctx.panels), so neither are screen attachments
        const att = attach.filter((a) => a.kind !== "screen");
        const d = await post("/api/ai/optimize", { text, ctx: { security: sec, fn: v.ctx.fn, attach: att.length ? att : undefined } });
        refreshMeta();
        // Sent or edited while the rewrite was on its way: keep what the user has now.
        if (busy || ta.value.trim() !== text) {
          toast(t("Pergunta otimizada descartada: a pergunta mudou enquanto era reescrita", "Optimized question discarded: the question changed while it was being rewritten"));
          return;
        }
        ta.value = d.text;
        grow();
        undoEl.replaceChildren(`${t("Pergunta otimizada", "Question optimized")} · ${usd(d.cost)} · `,
          el("a", { onclick: () => { ta.value = text; grow(); undoEl.hidden = true; ta.focus(); } }, t("desfazer", "undo")));
        undoEl.hidden = false;
      } catch (e) {
        if (isConsentError(e)) { markNoConsent(); showConsent(() => optimize()); } else toast(String((e as Error).message));
      } finally {
        optBtn.disabled = false;
        optBtn.classList.remove("ai-ctl-busy");
        label.remove();
      }
    }

    /** How the last send() ended: a workflow run stops at anything but "ok". */
    let lastOutcome: "ok" | "error" | "stopped" = "ok";

    /** Ask `text`. reuse: the context of an earlier question (Regenerate), sent as it was (with the panels on screen
     *  now); the box is left alone. step: a workflow step (its pinned tools and the label shown on the question). */
    async function send(text: string, reuse?: any, step?: { pin?: string[]; label?: string }) {
      text = text.trim();
      lastOutcome = "error";
      if (!text || busy) return;
      if (st && !st.key) { keyNote.hidden = false; return; }
      // No consent yet: nothing is sent; the card opens and, on "I agree", the question goes out (a workflow step does not wait: run it again)
      if (needsConsent(st)) { showConsent(step ? undefined : () => send(text, reuse)); return; }
      if (!AC) {
        await mods;  // the answer renderers (normally loaded long before the first question)
        if (busy || v.signal.aborted) return;
      }
      closePops();
      main.querySelector(".ai-sheet")?.remove();
      if (mode !== "thread") showThread();
      if (!reuse) {
        ta.value = "";
        undoEl.hidden = true;
        grow();
      }
      // Panels on screen (screen awareness): commands only, personal ones hidden unless the portfolio opt-in is on.
      const panels = AC.screenPanels(v.panelId, !!st?.settings?.allow_portfolio);
      // Screen attachments become { kind: "screen", slot } with the panel's number in `panels` now; a panel closed
      // (or no longer listed) since it was attached is dropped with a note. Regenerate keeps a slot still listed.
      const listed = new Set(panels.map((p) => p.slot));
      const gone: string[] = [];
      const wire = (xs: any[] | undefined, labels: boolean) => {
        const out = (xs ?? []).flatMap((a: any) => {
          if (a?.kind !== "screen") return [a];
          const slot = typeof a.ref === "string" ? slotOfRef(a.ref) : typeof a.slot === "number" ? a.slot : null;
          if (slot == null || !listed.has(slot)) { gone.push(a.label || `${t("painel", "panel")} ${a.slot ?? "?"}`); return []; }
          return [labels && a.label ? { kind: "screen", slot, label: a.label } : { kind: "screen", slot }];
        });
        return out.length ? out : undefined;
      };
      const base = reuse ? { ...reuse, attach: wire(reuse.attach, false) } : { security: sec, fn: v.ctx.fn, attach: wire(attach, false) };
      const workspaceDetail: { workspace?: any } = {};
      window.dispatchEvent(new CustomEvent("pbb:workspace-snapshot", { detail: workspaceDetail }));
      const ctx = { ...base, workspace: workspaceDetail.workspace, panels: panels.length ? panels : undefined, wf: step?.label ?? reuse?.wf,
                    lang: appSettings.lang === "en" ? "en" : "pt" };  // the worker asks for the answer in this language
      if (gone.length) toast(t(`Anexo descartado (painel fechado): ${[...new Set(gone)].join(" · ")}`, `Attachment dropped (panel closed): ${[...new Set(gone)].join(" · ")}`), 5000);
      gone.length = 0;
      // the question's bubble names the attached panels (labels stay in the UI)
      const shown = reuse ? ctx : { ...ctx, attach: wire(attach, true) };
      // A workflow step's pinned tools; Regenerate re-sends the pin its question was asked with (kept as ctx.pin).
      const pin: string[] | undefined = step?.pin ?? (Array.isArray(reuse?.pin) ? reuse.pin : undefined);
      userBubble(text, shown);
      if (!reuse) {
        attach = [];
        paintAttach();
      }
      const b = answerBlock({ text, ctx }, true);
      log.scrollTop = log.scrollHeight;
      let answer = "", progressText = "", raf = 0, runId: string | undefined;
      const tools: MdTool[] = [];
      const opened: number[] = [];
      const paint = (final = false) => {
        raf = 0;
        b.raw.text = answer;
        const stick = gap() < 60;
        b.answer.replaceChildren(md(answer, mdOpts(final)));
        if (stick) log.scrollTop = log.scrollHeight;
        updDown();
      };
      const schedule = () => { if (!raf) raf = requestAnimationFrame(() => paint()); };
      // Elapsed time, measured here from send to "done" (or to the end of the stream when it stops or fails).
      const t0 = performance.now();
      let elapsed: number | null = null;
      const tick = setInterval(() => b.steps.tick(performance.now() - t0), 1000);
      const noConsent = () => {
        markNoConsent();
        lastOutcome = "error";
        b.foot.append(consentLine(() => showConsent(step ? undefined : () => send(text, reuse))));
      };
      busy = new AbortController();
      paintSend();
      b.steps.state("thinking");
      try {
        // The function catalogue goes with a conversation's first question (and once per panel render, in case the
        // build changed); the worker keeps it with the conversation for the follow-ups.
        const body = { conv_id: convId, text, ctx, mode: askMode,
                       ...(pin?.length ? { pin_tools: pin } : {}),
                       ...(!convId || !catalogueSent ? { functions: functionCatalogue() } : {}) };
        for await (const ev of apiStream<any>("/api/ai/ask", body, { signal: busy.signal })) {
          if (ev.run_id) runId = ev.run_id;
          if (ev.type === "plan") {
            // The planner's texts are {pt, en}: planView picks the language (String() of them was "[object Object]").
            const pv = planView(ev.plan ?? ev, appSettings.lang === "en" ? "en" : "pt");
            if (pv.objective || pv.steps.length || pv.questions.length || pv.limitations.length)
              measureRender(runId, "ask", () => b.sug.append(el("details", { class: "card ai-plan" },
                el("summary", {}, t("Plano", "Plan")), pv.objective ? el("p", {}, pv.objective) : null,
                pv.steps.length ? el("ol", {}, ...pv.steps.map((s) => el("li", s.blocked ? { class: "ai-plan-blocked" } : {},
                  s.blocked ? `${s.text} — ${t("indisponível", "unavailable")}` : s.text))) : null,
                ...pv.questions.map((q) => el("p", {}, q)),
                ...pv.limitations.map((l) => el("p", { class: "ai-plan-note" }, l)))));
          }
          else if (ev.type === "conv") {
            const isNew = convId !== ev.id;
            convId = ev.id;
            save(convKey, ev.id);
            catalogueSent = true;
            if (isNew) refreshTabs();
          }
          else if (ev.type === "text") { answer += ev.delta; b.steps.live(t("escrevendo a resposta…", "writing the answer…")); b.steps.state("streaming"); schedule(); }
          else if (ev.type === "progress") { progressText += ev.delta; b.steps.live(progressText.split("\n").filter(Boolean).pop() ?? ""); b.steps.state("reasoning"); }
          else if (ev.type === "tool_start") { progressText = ""; b.steps.live(t("consultando dados…", "querying data…")); b.steps.state("tool-call"); }
          else if (ev.type === "tool" && !isAction(ev.name)) {
            const x: MdTool = { id: ev.id, n: ev.n, name: ev.name, input: ev.input };
            tools.push(x);
            addTools([x], b.focusTool);
            const info = toolInfo(x);
            b.steps.live(`${t("consultando", "querying")} ${info.what === "SQL" || !info.what ? info.id : `${info.what} ${info.id}`}…`);
            b.steps.state("tool-call");
            b.steps.set(tools);
          } else if (ev.type === "tool_result" && !isAction(ev.name)) {
            const x = tools.find((y) => y.id === ev.id);
            if (x) Object.assign(x, { ok: ev.ok, source: ev.source ?? null, asof: ev.asof ?? null, error: ev.error, rows: ev.rows, ms: ev.ms, n: ev.n ?? x.n });
            if (!tools.some((y) => y.ok === undefined)) b.steps.state("tool-result");  // every call back: reading them
            b.steps.set(tools);
            if (answer) schedule();
          } else if (ev.type === "chart" || ev.type === "table" || ev.type === "panel") {
            b.steps.state("streaming");
            b.addOutput({ ...ev, kind: ev.type }, true);  // a new output is selected in the canvas
            if (gap() < 60) log.scrollTop = log.scrollHeight;
          } else if (ev.type === "followups") b.setFollowups(ev.questions ?? []);
          else if (ev.type === "suggest") b.sug.append(suggestBtn(ev));
          else if (ev.type === "memory") { if (st?.memory && ev.note) b.sug.append(memoryChip({ id: ev.id, note: ev.note, scope: ev.scope }, true)); }
          else if (ev.type === "action") {
            b.sug.append(actionChip(ev, true, opened));
            setTimeout(() => { if (!v.signal.aborted) ta.focus({ preventScroll: true }); });  // keep typing in ASK
          }
          else if (ev.type === "note") {
            // a compacted thread is information, not a warning: one quiet line
            const quiet = ev.kind === "compacted";
            b.foot.append(el("div", { class: quiet ? "ai-note ai-note-q" : "ai-note", title: quiet ? ev.text : undefined }, ev.text));
          }
          else if (ev.type === "error" && ev.code === "consent_required") { noConsent(); }
          else if (ev.type === "error") { b.foot.append(el("div", { class: "down" }, ev.error)); lastOutcome = "error"; }
          else if (ev.type === "done") {
            elapsed = performance.now() - t0;
            b.foot.prepend(`${usd(ev.cost)} · ${t("hoje", "today")} ${usd(ev.spent_today)} / ${usd(ev.budget_usd)}`);
            if (!b.foot.querySelector(".down")) lastOutcome = "ok";
          }
        }
      } catch (e) {
        if (isConsentError(e)) noConsent();
        else if ((e as Error).name !== "AbortError") { b.foot.append(el("div", { class: "down" }, String((e as Error).message))); lastOutcome = "error"; }
        else { b.foot.append(el("div", { class: "muted" }, t("interrompido", "stopped"))); lastOutcome = "stopped"; }
      } finally {
        clearInterval(tick);
        if (raf) cancelAnimationFrame(raf);
        paint(true);
        b.steps.finish(lastOutcome, elapsed ?? performance.now() - t0);
        busy = null;
        paintSend();
        if (!v.signal.aborted) { refreshMeta(); refreshTabs(); }
      }
    }

    paintMode();
    if (pending || pendingAtt) { convId = null; save(convKey, null); }  // a question from the search / a panel to edit opens a new conversation
    // The box first (home, or the thread's foot while its transcript loads); status, tabs, workflows and the
    // conversation load in parallel behind it.
    if (convId) showThread();
    else showHome();
    const meta = refreshMeta();
    refreshTabs();
    loadWorkflows();
    if (convId) await loadConv(convId);
    await meta;
    if (v.signal.aborted) return;
    if (takeConsentFlag() && needsConsent(st)) showConsent();  // from "AI needs your consent" elsewhere
    if (pending) { ta.value = pending; grow(); send(pending); }  // without a key, send() shows the note; the text stays
    else if (!convId && question.split(/\s+/).length >= 3 && st?.key && load<string | null>(askedKey, null) !== question) {
      save(askedKey, question);
      send(question);
    }
  },
});

/** The cost policy as the worker reports it (GET /api/ai/status → policy; docs/ask-cost.md): today's ceiling, spend,
 *  what running calls hold, and how an estimate differs from a bill. */
function policyBox(p: any): HTMLElement {
  const row = (label: string, value: string, cls = "") => el("div", { class: `ai-pol-r ${cls}`.trim() }, el("span", {}, label), el("b", {}, value));
  const est = p.estimated_today ?? { calls: 0, usd: 0 };
  return el("div", { class: "ai-pol" },
    el("div", { class: "sect ai-set-sect" }, t("Política de custo", "Cost policy")),
    row(t("Teto do dia", "Daily ceiling"), usd(p.budget_usd)),
    row(t("Gasto hoje (estimado)", "Spent today (estimated)"), usd(p.spent_today)),
    row(t("Reservado agora", "Reserved now"), `${usd(p.reserved_now)} · ${p.open_calls} ${t("chamada(s) em curso", "call(s) running")}`),
    row(t("Disponível", "Available"), usd(Math.max(0, p.left_usd)), p.left_usd <= 0 ? "ai-pol-warn" : ""),
    row(t("Limites", "Limits"), `${usd(p.call_usd)} ${t("por chamada", "per call")} · ${usd(p.turn_usd)} ${t("por pergunta", "per question")} · ${num(p.max_output_tokens, 0)} ${t("tokens de saída", "output tokens")}`),
    ...(est.calls ? [row(t("Interrompidas hoje", "Interrupted today"), `${est.calls} · ${usd(est.usd)} ${t("contados no pior caso", "counted at the worst case")}`, "ai-pol-warn")] : []),
    ...(p.over_reservation_today ? [row(t("Acima da reserva hoje", "Above the reservation today"), String(p.over_reservation_today), "ai-pol-warn")] : []),
    el("div", { class: "ai-pol-n" },
      t(`O custo é uma estimativa: tokens informados pela API × a tabela de preços publicada do provedor (conferida em ${p.prices_checked}); a fatura do provedor é a referência. Antes de cada chamada o terminal reserva o pior caso (entrada + máximo de saída + buscas na web + uma nova tentativa quando o modelo pode recusar) e só chama se couber no teto; ao terminar, troca a reserva pelo uso informado. Uma chamada interrompida (cancelada, conexão perdida, sem resposta) fica contada pelo pior caso reservado. O dia vira à meia-noite de Brasília (${p.clock}); cada chamada conta no dia em que começou.`,
        `Cost is an estimate: tokens reported by the API × the provider's published price table (checked ${p.prices_checked}); the provider's invoice is the reference. Before each call the terminal reserves the worst case (input + maximum output + web searches + one more attempt when the model may refuse) and only calls if it fits the ceiling; afterwards the reservation is replaced by the reported usage. An interrupted call (cancelled, connection lost, no answer) stays counted at its reserved worst case. The day turns at midnight in Brasília (${p.clock}); each call counts on the day it started.`)));
}

/** The Settings "Privacy" block: consent state, withdraw / review-and-agree, and the declaration as a collapsible.
 *  review: opens ASK's consent card (the caller closes Settings). */
function privacyBlock(consent: any, review: () => void, changed: (c: any) => void): HTMLElement {
  const host = el("div", { class: "ai-priv" });
  const paint = (c: any) => {
    const given = !!c.given;
    const act = given
      ? el("button", { class: "btn", onclick: async () => {
          if (!confirm(t(`Retirar o consentimento? A IA deixa de enviar dados à ${vendor.name} até você concordar de novo.`,
                         `Withdraw consent? AI stops sending data to ${vendor.name} until you agree again.`))) return;
          try { const r = await post("/api/ai/consent", { accept: false }); paint(r); changed(r); } catch (e) { toast(String((e as Error).message)); }
        } }, t("Retirar", "Withdraw"))
      : el("button", { class: "btn primary", onclick: review }, t("Revisar e concordar", "Review and agree"));
    host.replaceChildren(
      el("div", { class: "ai-set-row" },
        el("span", { class: "ai-set-l" }, el("span", { class: "ai-set-t" }, t(`Consentimento para enviar dados à ${vendor.name}`, `Consent to send data to ${vendor.name}`)),
          el("span", { class: "ai-set-d ai-priv-state" }, given ? `${t("Consentimento dado em", "Consent given on")} ${c.at ? dateTime(c.at) : "—"}`
            : t("Não dado: nenhuma pergunta é enviada até você concordar.", "Not given: no question is sent until you agree."))),
        el("span", { class: "ai-set-c" }, act)),
      el("details", { class: "ai-decl-d" }, el("summary", {}, t("Ver a declaração completa", "Show the full declaration")), declaration()));
  };
  paint(consent);
  return host;
}

/** The Settings "Memory" block (AF-5.1, docs/ai-memory.md §2): usage line, the notes (enable switch, edit in place with
 *  Enter / Esc, delete with confirm) and "Add a note". Every change goes through the memory routes at once (not the
 *  Save button of the form); only the global switch `memOn` is saved with the other settings. */
const MEM_NOTE_MAX = 200;
function memoryBlock(memOn: HTMLInputElement): HTMLElement {
  let data: any = null;
  let editing: string | null = null;
  const usage = el("div", { class: "ai-set-d ai-mem-use" });
  const list = el("div", { class: "ai-mem-list" });
  const err = el("div", { class: "ai-mem-err down", role: "alert", hidden: true });
  const fail = (e: unknown) => { err.textContent = String((e as Error).message ?? e); err.hidden = false; };
  const add = el("input", { class: "field ai-mem-in", type: "text", maxlength: String(MEM_NOTE_MAX), autocomplete: "off",
                            placeholder: t("Ex.: use sempre números dos últimos 12 meses", "E.g. always use last-twelve-month figures"),
                            "aria-label": t("Nova nota de memória", "New memory note") }) as HTMLInputElement;
  const scopeKind = el("select", { class: "field ai-mem-scope", "aria-label": t("Escopo da nota", "Note scope") },
    el("option", { value: "global" }, t("Global", "Global")),
    el("option", { value: "company" }, t("Empresa", "Company")),
    el("option", { value: "workspace" }, t("Workspace", "Workspace")),
    el("option", { value: "portfolio" }, t("Carteira", "Portfolio"))) as HTMLSelectElement;
  const scopeTarget = el("input", { class: "field ai-mem-target", type: "text", maxlength: "64", hidden: true,
                                    "aria-label": t("Alvo do escopo", "Scope target") }) as HTMLInputElement;
  const paintScope = () => {
    const k = scopeKind.value;
    scopeTarget.hidden = k !== "company" && k !== "workspace";
    scopeTarget.placeholder = k === "company" ? "PETR4" : t("id do workspace", "workspace id");
  };
  scopeKind.addEventListener("change", paintScope);
  const resolvedScope = (): string | null => {
    const k = scopeKind.value;
    if (k === "global" || k === "portfolio") return k;
    const raw = scopeTarget.value.trim();
    if (!raw) return null;
    return k === "company" ? `company:${raw.toUpperCase()}` : `workspace:${raw}`;
  };
  const count = el("span", { class: "ai-mem-ct" });
  const addBtn = el("button", { class: "btn", type: "button" }, t("Adicionar nota", "Add a note")) as HTMLButtonElement;
  const paintAdd = () => {
    count.textContent = add.value.length >= MEM_NOTE_MAX - 40 ? `${add.value.length}/${MEM_NOTE_MAX}` : "";
    addBtn.disabled = !add.value.trim();
  };
  async function write(body: Record<string, unknown>): Promise<boolean> {
    err.hidden = true;
    try { await post("/api/ai/memory", body); await reload(); return true; } catch (e) { fail(e); return false; }
  }
  async function reload() {
    try { data = await api("/api/ai/memory"); paint(); } catch (e) { fail(e); }
  }
  async function submitAdd() {
    const note = add.value.trim();
    if (!note) return;
    const scope = resolvedScope();
    if (!scope) { fail(t("Informe o ativo ou id do workspace para este escopo.", "Enter the ticker or workspace id for this scope.")); return; }
    addBtn.disabled = true;
    if (await write({ note, scope })) { add.value = ""; scopeTarget.value = ""; }
    paintAdd();
  }
  addBtn.onclick = submitAdd;
  add.addEventListener("input", paintAdd);
  add.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); submitAdd(); } });

  function row(it: any): HTMLElement {
    const scope = String(it.scope || "global");
    const on = el("input", { class: "switch", type: "checkbox", checked: !!it.enabled,
                             "aria-label": t("Enviar esta nota", "Send this note") }) as HTMLInputElement;
    on.addEventListener("change", async () => { if (!(await write({ id: it.id, note: it.note, enabled: on.checked, scope }))) on.checked = !on.checked; });
    let text: HTMLElement;
    if (editing === it.id) {
      let closed = false;
      const inp = el("input", { class: "field ai-mem-in ai-mem-ed", type: "text", maxlength: String(MEM_NOTE_MAX), value: it.note,
                                "aria-label": t("Editar a nota (Enter salva, Esc cancela)", "Edit the note (Enter saves, Esc cancels)") }) as HTMLInputElement;
      const close = () => { if (closed) return; closed = true; editing = null; paint(); };
      inp.addEventListener("keydown", async (e) => {
        if (e.key === "Escape") { e.preventDefault(); close(); }
        else if (e.key === "Enter") {
          e.preventDefault();
          const v = inp.value.trim();
          if (!v || v === it.note) return close();
          closed = true;  // the blur that follows the repaint must not cancel
          inp.disabled = true;
          if (await write({ id: it.id, note: v, enabled: !!it.enabled, scope })) editing = null;
          else { closed = false; inp.disabled = false; inp.focus(); }
        }
      });
      inp.addEventListener("blur", () => setTimeout(close, 0));
      text = inp;
      setTimeout(() => { inp.focus(); inp.select(); });
    } else {
      text = el("span", { class: "ai-mem-n", title: it.note }, it.note);
    }
    const over = it.enabled && it.sent === false;
    return el("div", { class: `ai-mem-row${it.enabled ? "" : " ai-mem-dis"}` }, on,
      el("span", { class: "ai-mem-b" }, scope !== "global" ? el("span", { class: "badge" }, scope) : null, scope !== "global" ? " " : null, text,
        over ? el("span", { class: "ai-mem-over", title: t("Esta nota não cabe nos caracteres enviados e fica de fora das perguntas.", "This note does not fit in the characters sent and is left out of your questions.") },
                 t("não enviada: acima do limite", "not sent: over the limit")) : null),
      el("button", { class: "ibtn", type: "button", title: t("Editar", "Edit"), "aria-label": t("Editar a nota", "Edit the note"),
                     onclick: () => { editing = it.id; paint(); } }, icon("edit", "", 1.6)),
      el("button", { class: "ibtn", type: "button", title: t("Excluir", "Delete"), "aria-label": t("Excluir a nota", "Delete the note"),
                     onclick: async () => {
                       if (!confirm(t(`Excluir esta nota da memória?\n\n${it.note}`, `Delete this note from memory?\n\n${it.note}`))) return;
                       err.hidden = true;
                       try { await post(`/api/ai/memory/${encodeURIComponent(it.id)}/delete`, {}); await reload(); } catch (e) { fail(e); }
                     } }, icon("trash", "", 1.6)));
  }

  function paint() {
    const items: any[] = data?.items ?? [];
    const max = data?.max_chars ?? 1500;
    usage.textContent = [`${items.length} ${items.length === 1 ? t("nota", "note") : t("notas", "notes")}`,
      `${num(data?.sent_chars ?? 0, 0)} ${t("de", "of")} ${num(max, 0)} ${t("caracteres enviados", "characters sent")}`,
      ...(memOn.checked ? [] : [t("memória desligada: nada é enviado", "memory is off: nothing is sent")])].join(" · ");
    list.replaceChildren(...(items.length ? items.map(row)
      : [el("div", { class: "ai-mem-empty" }, t("Nenhuma nota ainda. O ASK pode propor notas durante uma conversa; você decide se salva.", "No notes yet. ASK may propose notes during a conversation; you decide whether to save them."))]));
    list.classList.toggle("ai-mem-off", !memOn.checked);
  }
  memOn.addEventListener("change", paint);
  paintScope();
  paintAdd();
  reload();
  return el("div", { class: "ai-mem-set" }, usage, list, err,
    el("div", { class: "ai-mem-addrow" }, scopeKind, scopeTarget, add, count, addBtn));
}

function telemetryBlock(): HTMLElement {
  const out = el("pre", { class: "ai-telemetry-out" });
  const refresh = async () => { try { const result = await api("/api/ai/telemetry"); out.textContent = JSON.stringify(result.summary, null, 2); } catch (e) { out.textContent = String(e); } };
  void refresh();
  return el("div", { class: "card ai-telemetry" },
    el("p", {}, t("Dados locais, sem conteúdo das conversas.", "Local data, without conversation content.")), out,
    el("button", { class: "btn sm", onclick: async () => { try { const data = await api("/api/ai/telemetry/export"); const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" }); const url = URL.createObjectURL(blob); const a = document.createElement("a"); a.href = url; a.download = "personalbb-telemetry.json"; a.click(); setTimeout(() => URL.revokeObjectURL(url), 1000); } catch (e) { toast(String(e)); } } }, t("Exportar JSON", "Export JSON")), " ",
    el("button", { class: "btn sm", onclick: async () => { if (!confirm(t("Apagar telemetria local?", "Clear local telemetry?"))) return; try { await post("/api/ai/telemetry/clear", {}); await refresh(); } catch (e) { toast(String(e)); } } }, t("Apagar", "Clear")));
}

function settingsForm(v: View, done: () => void, host?: HTMLElement, review: () => void = () => {}) {
  aiStatus().then((st) => {
    const s = st.settings;
    const prov = activeProvider(st);
    const own = prov?.id === "openai";  // OpenAI keeps its own model settings; web search is Anthropic-only
    const model = el("select", { class: "field" }, ...(prov?.models ?? st.models).map((m: any) =>
      el("option", { value: m.id, selected: m.id === (prov?.model ?? s.model) }, `${m.label} — US$ ${m.price[0]}/${m.price[1]} ${t("por M tokens", "per M tokens")}`))) as HTMLSelectElement;
    const swap = el("button", { type: "button", class: "btn", onclick: () => openAiConnect({ onDone: () => { box.remove(); done(); } }) }, t("Trocar…", "Change…"));
    const budget = el("input", { class: "field num ai-set-n", type: "number", min: "0", max: "500", step: "0.5", value: String(s.budget_usd) }) as HTMLInputElement;
    // Cost policy (C14, docs/ask-cost.md): per-call / per-question limits next to the daily ceiling, and what is reserved now.
    const pol = st.policy ?? {};
    const limit = (k: string, step: string) => {
      const [lo, hi] = pol.ranges?.[k] ?? [0, 500];
      return el("input", { class: "field num ai-set-n", type: "number", min: String(lo), max: String(hi), step, value: String(s[k] ?? pol[k] ?? "") }) as HTMLInputElement;
    };
    const callUsd = limit("call_usd", "0.5"), turnUsd = limit("turn_usd", "0.5"), maxOut = limit("max_output_tokens", "1024");
    const effort = (k: string) => el("select", { class: "field", "data-k": k }, ...st.efforts.map((e: string) => el("option", { value: e, selected: s.effort[k] === e }, e))) as HTMLSelectElement;
    const efforts = Object.keys(s.effort).map(effort);
    const port = el("input", { class: "switch", type: "checkbox", checked: s.allow_portfolio }) as HTMLInputElement;
    const web = el("input", { class: "switch", type: "checkbox", checked: s.allow_web && !own, disabled: own }) as HTMLInputElement;
    const auto = el("input", { class: "switch", type: "checkbox", checked: s.auto_actions !== false }) as HTMLInputElement;
    // the mascot is a local preference: applied and saved at once, not on Save
    const masc = el("input", { class: "switch", type: "checkbox", checked: mascotOn(), "aria-label": t("Mostrar o mascote", "Show the mascot"),
                               onchange: () => { save(MASCOT_KEY, masc.checked); window.dispatchEvent(new Event(MASCOT_EVENT)); } }) as HTMLInputElement;
    // Cost allowances (AF-5.0): background AI (off; nothing uses it yet) and the ceiling per research report
    // ASK memory (AF-5.1): only a worker that reports status.memory has it; the switch is saved with the rest
    const hasMem = !!st.memory;
    const memOn = el("input", { class: "switch", type: "checkbox", checked: !!(s.memory_enabled ?? st.memory?.enabled ?? true),
                                "aria-label": t("Memória do ASK", "ASK memory") }) as HTMLInputElement;
    const al = pol.allowances;
    const hasAllow = !!al || s.background_enabled !== undefined;
    const bgOn = el("input", { class: "switch", type: "checkbox", checked: !!(s.background_enabled ?? al?.background?.enabled), "aria-label": t("IA em segundo plano", "Background AI") }) as HTMLInputElement;
    const bgUsd = el("input", { class: "field num ai-set-n", type: "number", min: "0.01", max: "100", step: "0.5", value: String(s.background_usd ?? al?.background?.cap_usd ?? 1),
                                "aria-label": t("Reserva diária da IA em segundo plano (US$)", "Daily background AI allowance (US$)") }) as HTMLInputElement;
    const reportUsd = el("input", { class: "field num ai-set-n", type: "number", min: "0.1", max: "100", step: "0.5", value: String(s.report_usd ?? al?.report_usd ?? 2) }) as HTMLInputElement;
    const bgSpent = el("span", { class: "ai-set-d ai-bg-spent" }, al?.background ? `${t("hoje", "today")} ${usd(al.background.spent_today)} / ${usd(al.background.cap_usd)}${al.background.reserved_now ? ` · ${t("reservado", "reserved")} ${usd(al.background.reserved_now)}` : ""}` : "");
    const paintBg = () => { bgUsd.disabled = !bgOn.checked; bgSpent.hidden = !bgOn.checked || !al?.background; };
    bgOn.addEventListener("change", paintBg);
    paintBg();
    const labels: Record<string, [string, string]> = { ask: ["ASK", "ASK"], summary: ["Resumo de documento", "Document summary"], doc_qa: ["Pergunta a documento", "Document question"],
                                                       news: ["Resumo de notícias", "News brief"], sql: ["SQL em linguagem natural", "Plain-language SQL"] };
    // reference 8: label and muted description at the left, the control at the right
    const row = (label: string, desc: string | Node | null, ...ctl: (Node | string)[]) => el("label", { class: "ai-set-row" },
      el("span", { class: "ai-set-l" }, el("span", { class: "ai-set-t" }, label), desc ? el("span", { class: "ai-set-d" }, desc) : null),
      el("span", { class: "ai-set-c" }, ...ctl));
    const rowD = (label: string, desc: Node | string | null, ...ctl: Node[]) => el("div", { class: "ai-set-row" },
      el("span", { class: "ai-set-l" }, el("span", { class: "ai-set-t" }, label), desc ? el("span", { class: "ai-set-d" }, desc) : null),
      el("span", { class: "ai-set-c" }, ...ctl));
    const form = el("div", { class: "ai-set" },
      ...(st.consent ? [el("div", { class: "sect ai-set-sect" }, t("Privacidade", "Privacy")),
        privacyBlock(st.consent, () => { box.remove(); review(); }, () => done())] : []),
      ...(hasMem ? [el("div", { class: "sect ai-set-sect" }, t("Memória", "Memory")),
        row(t("Memória do ASK", "ASK memory"),
            t("Notas curtas que você salvou (preferências e convenções) vão ao provedor de IA com cada pergunta do ASK. Só você as cria: o ASK apenas propõe. Elas não ampliam o que ele pode ler ou fazer. Mudanças nas notas valem na hora; o interruptor vale ao Salvar.",
              "Short notes you saved (preferences and conventions) go to the AI provider with every ASK question. Only you create them: ASK only proposes. They do not widen what it may read or do. Changes to notes apply at once; the switch applies on Save."), memOn),
        memoryBlock(memOn)] : []),
      el("div", { class: "sect ai-set-sect" }, t("Telemetria local", "Local telemetry")),
      telemetryBlock(),
      el("div", { class: "sect ai-set-sect" }, t("Modelo e custo", "Model and cost")),
      ...(prov ? [rowD(t("Provedor de IA", "AI provider"),
        t(`${prov.label}. A chave, o provedor e o consentimento ficam em Conectar IA.`, `${prov.label}. The key, the provider and the consent are in Connect AI.`), swap)] : []),
      row(t("Modelo", "Model"), null, model),
      row(t("Teto de gasto por dia (US$)", "Daily spend ceiling (US$)"), `${t("hoje", "today")} ${usd(st.spent_today)}`, budget),
      row(t("Limite por chamada (US$, pior caso)", "Per-call limit (US$, worst case)"),
          t("Nenhuma chamada ao modelo pode reservar mais que isto no pior caso; a saída é reduzida para caber, ou a chamada é recusada.",
            "No model call may reserve more than this in the worst case; its output is lowered to fit, or the call is refused."), callUsd),
      row(t("Limite por pergunta (US$)", "Per-question limit (US$)"), t("O que uma pergunta do ASK (todas as etapas) pode gastar.", "What one ASK question (all its steps) may spend."), turnUsd),
      row(t("Máx. de tokens de saída por chamada", "Max output tokens per call"),
          [t("Teto de tokens de saída (raciocínio incluído) de cada chamada.", "Output-token cap (thinking included) of each call."),
           pol.output_reserve_usd != null ? ` ${t("reserva", "reserves")} ${usd(pol.output_reserve_usd)} + ${t("entrada", "input")}` : ""].join(""), maxOut),
      ...(hasAllow ? [
        el("div", { class: "sect ai-set-sect" }, t("Limites de custo", "Cost limits")),
        rowD(t("IA em segundo plano", "Background AI"),
             el("span", { class: "ai-set-bgd" },
               t("Reserva diária (US$) para resumos e vigias agendados. Ainda nada a usa: quando existirem, eles pedirão permissão à parte.",
                 "Daily allowance (US$) for scheduled digests and watchers. Nothing uses it yet: when they exist, they will ask separately."), bgSpent),
             bgOn, bgUsd),
        row(t("Teto por relatório de pesquisa (US$)", "Ceiling per research report (US$)"),
            t("O máximo que um relatório de pesquisa (todas as etapas) pode gastar.", "The most one research report (all its steps) may spend."), reportUsd)] : []),
      el("div", { class: "sect ai-set-sect" }, t("Esforço", "Effort")),
      ...efforts.map((sel) => row(`${t("Esforço", "Effort")}: ${t(...(labels[sel.dataset.k!] ?? [sel.dataset.k!, sel.dataset.k!]))}`, null, sel)),
      el("div", { class: "sect ai-set-sect" }, t("Dados e ações", "Data and actions")),
      row(t("Permitir acesso à carteira (LEDGER, PORT, PERF, RISK…)", "Allow portfolio access (LEDGER, PORT, PERF, RISK…)"),
          t("A carteira, quando permitida, é enviada ao provedor de IA só nas perguntas que precisarem dela.", "When allowed, portfolio data is sent to the AI provider only for questions that need it."), port),
      row(t("Permitir busca na web (US$ 0,01 por busca)", "Allow web search (US$ 0.01 per search)"),
          own ? t("Indisponível com a OpenAI: a busca na web usa a ferramenta da Anthropic.", "Not available with OpenAI: web search uses Anthropic's tool.") : null, web),
      row(t("Executar ações automaticamente (abrir painéis)", "Run actions automatically (open panels)"),
          t("Ligado: o ASK abre os painéis que pedir (com Desfazer). Desligado: mostra um botão para você abrir.",
            "On: ASK opens the panels it asks for (with Undo). Off: it shows a button for you to open."), auto),
      el("div", { class: "ai-set-note" },
        t("Esforço maior = respostas mais cuidadosas e mais tokens. A carteira, quando permitida, é enviada ao provedor de IA só nas perguntas que precisarem dela. Otimizar usa sempre o modelo mais barato, com esforço baixo.",
          "Higher effort = more careful answers and more tokens. When allowed, portfolio data is sent to the AI provider only for questions that need it. Optimize always uses the cheapest model at low effort.")),
      el("div", { class: "sect ai-set-sect" }, t("Aparência", "Appearance")),
      row(t("Mostrar o mascote", "Show the mascot"),
          t("O pinguim ao lado da saudação e sobre a caixa de pergunta, que reage ao que o ASK está fazendo. Vale na hora, só neste computador.",
            "The penguin beside the greeting and above the question box, reacting to what ASK is doing. Applies at once, on this computer only."), masc),
      el("div", { class: "sect ai-set-sect" }, t("Uso hoje", "Usage today")),
      el("div", { class: "ai-set-use" }, ...(st.by_feature.length ? st.by_feature.map((f: any) => el("div", { class: "kvt" }, el("span", {}, f.feature), el("span", {}, `${f.calls} ${t("chamadas", "calls")} · ${usd(f.cost)}`)))
                                             : [el("span", { class: "muted" }, "—")])),
      ...(st.policy ? [policyBox(st.policy)] : []));
    const box = overlay(v, t("Ajustes da IA", "AI settings"), form, [el("button", { class: "btn primary", onclick: async () => {
      try {
        await post("/api/ai/settings", { ...(own ? { openai_model: model.value } : { model: model.value, allow_web: web.checked }),
                                         budget_usd: Number(budget.value), allow_portfolio: port.checked, auto_actions: auto.checked,
                                         ...(st.policy ? { call_usd: Number(callUsd.value), turn_usd: Number(turnUsd.value), max_output_tokens: Number(maxOut.value) } : {}),
                                         ...(hasMem ? { memory_enabled: memOn.checked } : {}),
                                         ...(hasAllow ? { background_enabled: bgOn.checked, background_usd: Number(bgUsd.value), report_usd: Number(reportUsd.value) } : {}),
                                         effort: Object.fromEntries(efforts.map((e) => [e.dataset.k!, e.value])) });
        toast(t("Ajustes salvos", "Settings saved"));
        box.remove();
        done();
      } catch (e) {
        toast(String((e as Error).message));
      }
    } }, t("Salvar", "Save"))], host);
  }).catch((e) => toast(String(e.message ?? e)));
}

// ------------------------------------------------------------------ document summary / questions (DOCS viewer)

/** Buttons for the document viewer: "Resumo IA" and "Perguntar" (spark icon). The answers open in a side pane next to
 *  the document; page links move the PDF viewer to that page. */
export function docAiButtons(stamp: { sha256: string; kind: string }, title: string, side: HTMLElement, goPage: (p: number) => void): HTMLElement[] {
  if (!["pdf", "html", "txt", "xml"].includes(stamp.kind)) return [];
  const show = (...nodes: (Node | string)[]) => {
    side.hidden = false;
    side.replaceChildren(el("div", { class: "ai-overlay-h" }, icon("spark", "ai-ov-ic", 1.5), el("b", {}, "IA"), el("span", { class: "tb-spacer" }),
      el("button", { class: "ibtn", title: t("Fechar", "Close"), "aria-label": t("Fechar", "Close"), onclick: () => { side.hidden = true; } }, icon("close", "", 1.7))),
      el("div", { class: "ai-overlay-b" }, ...nodes));
  };
  const base = { sha: stamp.sha256, kind: stamp.kind, title };
  const result = (d: any) => [md(d.markdown || "", { onPage: goPage, cites: d.citations }),
    el("div", { class: "ai-meta" }, `${d.model ?? ""} · ${d.cached ? t("do cache", "cached") : usd(d.cost)}${d.pages ? ` · ${d.pages} ${t("páginas", "pages")}` : ""} · ${d.note ?? ""}`)];
  const summary = async (refresh = false) => {
    show(el("div", { class: "ai-progress" }, t("estimando custo…", "estimating cost…")));
    try {
      const st = await aiStatus();
      if (!st.key) return show(noKey(() => void summary(refresh)));
      if (needsConsent(st)) return show(consentLine());
      if (!refresh) {
        const est = await api(`/api/ai/doc/estimate?sha=${stamp.sha256}&kind=${stamp.kind}&title=${encodeURIComponent(title)}`);
        if (!est.cached && est.est_usd > 0.25 &&
            !confirm(t(`Resumir este documento (${num(est.tokens, 0)} tokens) custa cerca de US$ ${num(est.est_usd, 2)}. Continuar?`,
                       `Summarising this document (${num(est.tokens, 0)} tokens) costs about US$ ${num(est.est_usd, 2)}. Continue?`))) return show(el("div", { class: "muted" }, t("cancelado", "cancelled")));
      }
      show(el("div", { class: "ai-progress" }, t("lendo o documento e resumindo… (documentos longos levam até 1–2 min)", "reading and summarising… (long documents take up to 1–2 min)")));
      const d = await post("/api/ai/doc/summary", { ...base, refresh });
      show(...result(d), el("div", { class: "ai-doc-acts" },
        el("button", { class: "chip", onclick: () => summary(true) }, t("Gerar de novo", "Regenerate")), " ", ask));
    } catch (e) {
      show(isConsentError(e) ? consentLine() : el("div", { class: "down" }, String((e as Error).message)));
    }
  };
  const askBox = () => {
    const q = el("textarea", { class: "field ai-docq", placeholder: t("Pergunte sobre este documento…", "Ask about this document…") }) as HTMLTextAreaElement;
    const out = el("div");
    const go = async () => {
      if (!q.value.trim()) return;
      out.replaceChildren(el("div", { class: "ai-progress" }, t("procurando no documento…", "searching the document…")));
      try {
        const d = await post("/api/ai/doc/ask", { ...base, question: q.value });
        out.replaceChildren(...result(d));
      } catch (e) {
        out.replaceChildren(isConsentError(e) ? consentLine() : el("div", { class: "down" }, String((e as Error).message)));
      }
    };
    q.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); go(); } });
    show(q, el("button", { class: "btn primary", onclick: go }, t("Perguntar", "Ask")), out);
    q.focus();
  };
  const askChip = () => el("button", { class: "chip", title: t("Perguntar sobre este documento", "Ask about this document"), onclick: askBox }, icon("spark", "", 1.5), t("Perguntar", "Ask"));
  const ask = askChip();
  return [el("button", { class: "chip", title: t("Resumo por IA com citações de página", "AI summary with page citations"), onclick: () => summary() }, icon("spark", "", 1.5), t("Resumo IA", "AI summary")),
          askChip()];
}

// ------------------------------------------------------------------ news brief (NEWS) and plain-language SQL (QL)

/** `q`: the NEWS search terms ("dólar|câmbio;copom"), so a feed's summary covers that feed's headlines. */
export async function newsBrief(v: View, ticker?: string, refresh = false, q?: string) {
  const body = el("div", {}, el("div", { class: "ai-progress" }, t("lendo as manchetes…", "reading the headlines…")));
  const box = overlay(v, `${t("Resumo das notícias", "News brief")}${ticker ? ` — ${ticker}` : ""}${q ? ` — ${q.replace(/_/g, " ").replace(/;/g, ", ")}` : ""}`, body,
    [el("button", { class: "chip", onclick: () => { box.remove(); newsBrief(v, ticker, true, q); } }, t("Atualizar", "Refresh"))]);
  try {
    const st = await aiStatus();
    if (!st.key) return body.replaceChildren(noKey(() => { box.remove(); void newsBrief(v, ticker, refresh, q); }));
    if (needsConsent(st)) return body.replaceChildren(consentLine());
    const d = await post("/api/ai/news", { ticker, hours: 24, refresh, q });
    body.replaceChildren(md(d.markdown, { items: d.items }),
      el("div", { class: "ai-meta" }, `${d.items.length} ${t("manchetes", "headlines")} · ${d.model} · ${d.cached ? t("do cache", "cached") : usd(d.cost)} · ${dateTime(d.generated_at)} · ${d.note}`));
  } catch (e) {
    body.replaceChildren(isConsentError(e) ? consentLine() : el("div", { class: "down" }, String((e as Error).message)));
  }
}

export async function nlSql(question: string): Promise<{ sql: string; explanation: string; invalid: string | null; outside_schema?: { table: string; class: string }[]; cost: number }> {
  try {
    return await post("/api/ai/sql", { question });
  } catch (e) {
    // the caller shows the message as an error line: say where to agree
    if (isConsentError(e)) throw Object.assign(new Error(t("A IA precisa do seu consentimento: abra ASK → Ajustes → Privacidade.", "AI needs your consent: open ASK → Settings → Privacy.")), { code: "consent_required" });
    throw e;
  }
}
