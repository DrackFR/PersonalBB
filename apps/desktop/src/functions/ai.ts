// AI in the terminal (Claude, through the worker — the key never reaches this page):
//  * ASK — research assistant that answers from the terminal's own data, citing source and date, opens screens
//    for the user (open_panel / open_layout, with Undo) and answers questions about the platform itself from a
//    catalogue of the registered functions sent with the conversation. Its layout follows Bloomberg's ASKB (references/ui-2026-10-29/2-askb-home-titlebar.png and
//    3-askb-thread.png): a left nav, a centred home with the question box, and a thread with source chips;
//  * helpers used by other screens: document summary / questions with page links (DOCS viewer), news brief
//    (NEWS) and plain-language → SQL (QL).
import "./ai.css";
import { API_BASE, api, post } from "../api";
import { looksLikeTicker, register, registry } from "../command";
import { dateTime, num, t } from "../format";
import { openMenu } from "../menus";
import { svgIcon } from "../shell/topbar";
import { load, save, settings as appSettings } from "../state";
import type { View } from "../types";
import { el, showError, toast } from "../ui";
// aichart (show_chart/show_table cards, follow-up chips, screen awareness) loads with the first ASK render, not at
// boot: ai.ts is a boot module (launchpad, journal… import its helpers), and aichart pulls in catchart.
import type { OutSpec } from "./aichart";
type AiChart = typeof import("./aichart");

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
  // chat layout (modern themes)
  chat: '<path d="M4.6 5h14.8a1.1 1.1 0 0 1 1.1 1.1v9.3a1.1 1.1 0 0 1-1.1 1.1H10l-4.4 3.4v-3.4h-1a1.1 1.1 0 0 1-1.1-1.1V6.1A1.1 1.1 0 0 1 4.6 5z"/>',
  copy: '<rect x="8.5" y="8.5" width="11" height="11" rx="1.6"/><path d="M15.5 8.5V5.8a1.3 1.3 0 0 0-1.3-1.3H5.8a1.3 1.3 0 0 0-1.3 1.3v8.4a1.3 1.3 0 0 0 1.3 1.3h2.7"/>',
  check: '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
  regen: '<path d="M19.6 12.4a7.6 7.6 0 1 1-2.3-5.8"/><path d="M19.8 3.8v4.7h-4.7"/>',
  send: '<path d="M20.5 3.5L10.4 13.6"/><path d="M20.5 3.5l-6.4 17-3.7-6.9-6.9-3.7z"/>',
  more: '<circle cx="5.5" cy="12" r="1.4" fill="currentColor" stroke="none"/><circle cx="12" cy="12" r="1.4" fill="currentColor" stroke="none"/><circle cx="18.5" cy="12" r="1.4" fill="currentColor" stroke="none"/>',
  caret: '<path d="M7 10l5 5 5-5"/>',
};

function icon(name: keyof typeof ICONS, cls = "", stroke = 1.5): SVGSVGElement {
  const tpl = document.createElement("template");
  tpl.innerHTML = `<svg class="ai-ic ${cls}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="${stroke}" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICONS[name]}</svg>`;
  return tpl.content.firstElementChild as SVGSVGElement;
}

/** Our own mark (not Bloomberg's): an orange outline bulb with a white spark inside. */
function logo(): SVGSVGElement {
  const tpl = document.createElement("template");
  tpl.innerHTML = '<svg class="ai-logo" viewBox="0 0 26 36" fill="none" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
    '<path d="M13 1.8a10.4 10.4 0 0 0-6.1 18.8c1.1.8 1.7 2 1.7 3.3v2.3h8.8v-2.3c0-1.3.6-2.5 1.7-3.3A10.4 10.4 0 0 0 13 1.8z" stroke="currentColor" stroke-width="1.7"/>' +
    '<path d="M8.9 29.6h8.2M10 33.2h6" stroke="currentColor" stroke-width="1.7"/>' +
    '<path d="M13 6.4l1.6 4.4 4.4 1.6-4.4 1.6L13 18.4l-1.6-4.4L7 12.4l4.4-1.6z" fill="#fff" stroke="#fff" stroke-width=".6"/></svg>';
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
  /** ASK: tool calls, so [T3] markers render as source chips; onTool opens the call in the sources list. */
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
      root.append(el("table", { class: "ai-tbl" },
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

function shortDate(s: string | null | undefined): string {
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

interface ToolInfo { src: string; delay: string; missing: boolean; id: string; what: string }

/** What a tool call was about: the source system, the identifier (ticker, series…) and the route. A finished call
 *  whose route states no source says so ("fonte n/d") instead of passing the route off as the source. */
function toolInfo(x: MdTool | undefined): ToolInfo {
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

function toolLabel(x: MdTool): string {
  const inp = x.input ?? {};
  const what = x.name === "api_get" ? inp.path : x.name === "run_sql" ? `SQL: ${String(inp.sql ?? "").replace(/\s+/g, " ").slice(0, 120)}`
    : x.name === "read_panel" ? `${t("painel", "panel")} ${inp.slot ?? "?"}${x.routes?.length ? ` (${x.routes.join(", ")})` : ""}` : x.name;
  return [x.n != null ? `T${x.n}` : null, what, x.source ? `${t("fonte", "source")} ${x.source}` : x.ok ? t("fonte n/d", "source n/a") : null,
          x.asof ? `${t("data", "as of")} ${x.asof}` : null,
          x.rows != null ? `${x.rows} ${t("linhas", "rows")}` : null, x.ms != null ? `${x.ms} ms` : null, x.error ? `${t("erro", "error")}: ${x.error}` : null]
    .filter(Boolean).join(" · ");
}

function toolChips(raw: string, o: MdOpts): Node[] {
  const ns = [...new Set([...raw.matchAll(/\d+/g)].map((m) => Number(m[0])))];
  const groups = new Map<string, { info: ToolInfo; ns: number[]; tools: (MdTool | undefined)[] }>();
  for (const n of ns) {
    const tool = o.tools?.find((x) => x.n === n);
    const info = tool ? toolInfo(tool) : { src: "", delay: "", missing: false, id: `T${n}`, what: "" };
    const key = tool ? `${info.src}|${info.delay}|${info.id}|${tool.ok === false ? "x" : ""}` : `?${n}`;
    const g = groups.get(key) ?? { info, ns: [], tools: [] };
    g.ns.push(n);
    g.tools.push(tool);
    groups.set(key, g);
  }
  return [...groups.values()].map((g) => {
    const first = g.tools.find(Boolean);
    const dates = [...new Set(g.tools.map((x) => shortDate(x?.asof)).filter(Boolean))];
    // No recorded call: still loading while the answer streams, an invalid citation once it is complete.
    const state = !first ? (o.final ? "ai-sc-bad" : "ai-sc-run") : first.ok === undefined ? "ai-sc-run" : first.ok ? "" : "ai-sc-x";
    const title = g.tools.map((x, i) => (x ? toolLabel(x) : `T${g.ns[i]} — ${o.final ? t("citação sem consulta correspondente", "citation with no matching call")
                                                                                        : t("consulta ainda não registrada", "call not recorded yet")}`)).join("\n");
    return el("span", { class: `ai-sc ${state}`, title, role: "button", tabindex: "0",
                        onclick: (e: Event) => { e.stopPropagation(); o.onTool?.(g.ns[0]); },
                        onkeydown: (e: KeyboardEvent) => { if (e.key === "Enter") o.onTool?.(g.ns[0]); } },
      el("span", { class: "ai-sc-b" },
        g.info.src ? el("span", { class: `ai-sc-src${g.info.missing ? " ai-sc-nd" : ""}` }, g.info.src,
                        g.info.delay ? el("span", { class: "ai-sc-dl" }, ` · ${g.info.delay}`) : null) : null,
        el("i", { class: "ai-sc-dot" }),
        el("b", { class: "ai-sc-id" }, g.info.id),
        dates.length ? el("span", { class: "ai-sc-dt" }, dates.length > 1 ? `${dates[0]}–${dates[dates.length - 1]}` : dates[0]) : null),
      g.ns.length > 1 ? el("span", { class: "ai-sc-n" }, String(g.ns.length)) : null);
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

/** Tools that drive screens or put a chart / table / follow-up chips in the answer rather than fetch data: no
 *  citation number, not listed under Sources. */
const ACTION_TOOLS = new Set(["suggest_command", "open_panel", "open_layout", "show_chart", "show_table", "suggest_followups"]);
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

// ------------------------------------------------------------------ shared bits

const usd = (x: number | null | undefined) => (x == null ? "—" : `US$ ${num(x, x < 0.1 ? 4 : 2)}`);

async function aiStatus(signal?: AbortSignal): Promise<any> {
  return api("/api/ai/status", { signal });
}

function overlay(v: View, title: string, body: Node, actions: Node[] = [], host: HTMLElement = v.body): HTMLElement {
  if (host === v.body) v.body.style.position = "relative";
  const box = el("div", { class: "ai-overlay" },
    el("div", { class: "ai-overlay-h" }, el("b", {}, title), el("span", { style: { flex: "1" } }), ...actions,
      el("button", { class: "chip", onclick: () => box.remove() }, t("Fechar", "Close"))),
    el("div", { class: "ai-overlay-b" }, body));
  host.append(box);
  return box;
}

function noKey(): HTMLElement {
  return el("div", { class: "empty" }, noKeyText());
}

const noKeyText = () => t("A IA precisa de uma chave da Anthropic: abra SOURCES → Global → Anthropic (Claude), cole a chave e Salvar.",
                          "AI needs an Anthropic key: open SOURCES → Global → Anthropic (Claude), paste the key and Save.");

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

/** Changes listed under "What's New"; bump NEWS_ID when adding one so the orange dot comes back. */
const NEWS_ID = "2026-11-10b";
const WHATS_NEW: [string, string, string][] = [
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
  ["2026-10-29", "Nova tela do ASK no estilo ASKB: barra lateral (Nova conversa, Workflows, Histórico, Ajustes), que recolhe em ícones com «, e a caixa de pergunta no centro.",
   "New ASKB-style ASK screen: a side bar (New Thread, Workflows, History, Settings) that collapses to icons with «, and the question box in the centre."],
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

## Que dados usa
- Só os dados do PersonalBB: a API local, somente leitura, e o cache SQLite.
- Busca na web fica desligada, a menos que você ligue em Ajustes (US$ 0,01 por busca).
- **Anexar** (clipe) inclui outro ativo ou uma lista do W como contexto. Arquivos não são aceitos.

## Citações
Cada número vem com um chip **fonte · ativo · data** ligado à consulta que o gerou (T1, T2…). Passe o mouse para ver a chamada completa; **Fontes (n)**, abaixo da resposta, lista todas. Se algo não estiver disponível, o ASK diz.

## Custos e teto
Cobrado por uso na sua chave Anthropic. O teto diário fica em **Ajustes**; o gasto do dia aparece na barra lateral e na linha de status. **Otimizar** usa o modelo mais barato e também conta no teto. O valor é uma estimativa pela tabela de preços publicada; antes de cada chamada o terminal reserva o pior caso e recusa a chamada se não couber no teto, e uma resposta interrompida fica contada por esse pior caso (detalhes em **Ajustes → Política de custo**).

## Privacidade da carteira
LEDGER, PORT, PERF, RISK, snapshots e alertas ficam de fora, a menos que você permita em Ajustes. Quando permitida, a carteira vai à Anthropic só nas perguntas que precisarem dela.

## Atalhos
- **PETR4 ASK** põe PETR4 no contexto; **ASK <pergunta>** pergunta direto.
- **Workflows** traz roteiros prontos (resumo da empresa, preparar resultado, juros e Copom…) e os seus: crie com parâmetros ($TICKER, $PERIOD…) e etapas, ou use **Salvar conversa** para a IA montar um a partir desta conversa (você revisa antes de salvar). Importar/Exportar em JSON.
- **Painéis na tela**: o ASK recebe a lista dos painéis abertos (função, ativo, opções — nunca os dados desenhados) e lê os dados de um painel quando você pede (“compare estes dois gráficos”). Painéis com dados pessoais (LEDGER, PORT, listas do W…) ficam ocultos sem a permissão da carteira.
- Respostas podem trazer **gráficos e tabelas** (Exportar CSV; **Abrir como painel** quando os dados vieram de uma rota conhecida) e **perguntas sugeridas** para continuar.
- Enter envia, Shift+Enter quebra linha; o botão de enviar vira Parar durante a resposta.

## Tema Moderno: chat
No tema Moderno (escuro ou claro) o ASK vira um chat: abas **Histórico** e **Nova**, as últimas conversas, o gasto de hoje contra o teto, e em cada resposta **copiar** e **gerar de novo** (pergunta outra vez, com o mesmo contexto, na mesma conversa). O seletor **Chat Normal ▾** escolhe o modo da resposta: **Normal** (modelo e esforço dos Ajustes), **Rápido** (modelo mais barato, esforço baixo) e **Profundo** (modelo dos Ajustes com mais esforço, no mínimo alto). Voz e imagem ficam de fora: o ASK só lê os dados do terminal. Workflows, Otimizar, Novidades e Ajustes ficam no menu ⋯.
- Projetos e Drive do ASKB não existem aqui: não há onde guardar arquivos.

Respostas de IA não são determinísticas e não são recomendação de investimento: confira as fontes.`;

const GUIDE_EN = `## What ASK does
It answers questions about companies, markets and macro by querying the terminal's own functions (quotes, financials, dividends, curves, BCB series, news…) and the local cache (the same one QL uses). It also answers questions about the platform itself (which function does what, how to do X) from the function catalogue.

## Screens ASK opens
Ask “open the PETR4 chart with Bollinger” or “set up PETR4 with chart, GARCH and news”: the panel opens at once, in a new panel beside ASK (up to 4 at a time), and the thread shows an **Opened …** chip with **Undo**. **Settings → Run actions automatically** turns this off; screens then become buttons to click.

## What data it uses
- Only PersonalBB data: the local read-only API and the SQLite cache.
- Web search is off unless you turn it on in Settings (US$ 0.01 per search).
- **Attach** (paperclip) adds another security or a W list as context. Files are not accepted.

## Citations
Each figure carries a **source · id · date** chip tied to the query behind it (T1, T2…). Hover for the full call; **Sources (n)** under the answer lists them all. When something is not available, ASK says so.

## Cost and ceiling
Pay-per-use on your Anthropic key. The daily ceiling is in **Settings**; today's spend shows in the side bar and the status line. **Optimize** uses the cheapest model and also counts toward the ceiling.

## Portfolio privacy
LEDGER, PORT, PERF, RISK, snapshots and alerts stay out unless you allow them in Settings. When allowed, portfolio data goes to Anthropic only for questions that need it.

## Shortcuts
- **PETR4 ASK** puts PETR4 in context; **ASK <question>** asks at once.
- **Workflows** has ready-made scripts (company primer, earnings prep, rates & Copom…) and your own: create one with parameters ($TICKER, $PERIOD…) and steps, or use **Save thread** to have AI build one from this thread (you review before saving). Import/Export as JSON.
- **Panels on screen**: ASK gets the list of open panels (function, security, options — never the drawn data) and reads a panel's data when you ask (“compare these two charts”). Panels with personal data (LEDGER, PORT, W lists…) stay hidden without portfolio access.
- Answers may carry **charts and tables** (Export CSV; **Open as panel** when the data came from a known route) and **suggested follow-up questions**.
- Enter sends, Shift+Enter adds a line; the send button becomes Stop while answering.

## Modern theme: chat
In the Modern theme (dark or light) ASK becomes a chat: **History** and **New** tabs, the latest conversations, today's spend against the ceiling, and on each answer **copy** and **regenerate** (asks again, with the same context, in the same conversation). The **Normal chat ▾** selector picks the answer mode: **Normal** (model and effort from Settings), **Fast** (cheapest model, low effort) and **Deep** (Settings model with more effort, at least high). Voice and image are left out: ASK only reads the terminal's data. Workflows, Optimize, What's New and Settings are in the ⋯ menu.
- ASKB's Projects and Drive don't exist here: there is nowhere to keep files.

AI answers are not deterministic and are not investment advice: check the sources.`;

// The user's workflows as the account sync carries them (ASK keeps them in the worker; this key mirrors them, see
// loadWorkflows and the worker's aiworkflows.py). Not under pbb.ask.*, which stays on this computer.
const WF_MIRROR = "pbb.askwf";
const WF_MIRROR_MAX = 120_000; // characters of JSON; zlib + encryption keep it well under settingsync.MAX_BLOB

const DEFAULT_WATCH = ["PETR4", "VALE3", "ITUB4", "MGLU3", "DEMO3"]; // W's default main list (same as launchpad.ts)
// Display name of W's main list (launchpad.ts mainListName; read here, not imported: launchpad imports this module,
// and importing it back would make W/GD/CN/NEWS register before ASK and reorder HELP and autocomplete).
const mainListName = () => load<string>("pbb.watch.name", "") || "PRINCIPAL";

type Attach = { kind: "security"; id: string } | { kind: "list"; name: string; tickers: string[] };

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

// Chat layout of the modern themes (Etapa 1b, after references/nofiting-2026-10-31/17, 18 and 20): a header row
// (Chat IA · Histórico · Nova · recent conversations · usage today · clear / help / more), messages labelled VOCÊ / IA
// with copy and regenerate, and a composer with attach, the Enter hint, the answer mode and Enviar. The terminal,
// navy and dark themes keep the ASKB layout above (left nav, centred home); the layout follows the theme live.
const isChatTheme = () => (document.documentElement.dataset.theme ?? "").startsWith("modern");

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
    "Assistente de IA (Claude) no estilo do ASKB, que responde com os dados do próprio terminal: consulta as funções e o cache local e cita cada número com um chip de fonte e data ligado à consulta. Também abre telas de verdade (\u201cabre o gráfico da PETR4 com Bollinger\u201d abre um painel novo ao lado, com Desfazer; desligue em Ajustes → Executar ações automaticamente) e responde sobre a própria plataforma (\u201co que o terminal tem para volatilidade?\u201d) a partir do catálogo de funções. Barra lateral: Nova conversa, Workflows (resumo da empresa, preparar resultado, pós-evento, pares, riscos, o que mudou hoje…), Histórico e Ajustes; « recolhe a barra. Na caixa: Otimizar (reescreve a pergunta com o modelo mais barato), Workflows, clipe para anexar outro ativo ou uma lista do W como contexto, e enviar. Projetos e Drive do ASKB ficam de fora (não há armazenamento de arquivos). No tema Moderno a tela vira um chat (Histórico / Nova, copiar e gerar de novo por resposta) com modo de resposta Normal, Rápido (modelo mais barato) ou Profundo (mais esforço). Sua carteira fica de fora, a menos que você permita em Ajustes. Custo por uso da sua chave Anthropic, com teto diário em Ajustes. Respostas de IA não são determinísticas: confira as fontes.",
    "ASKB-style AI assistant (Claude) that answers from the terminal's own data: it queries the functions and the local cache and cites each figure with a source-and-date chip tied to the query. It also opens screens for real (\u201copen the PETR4 chart with Bollinger\u201d opens a new panel beside it, with Undo; turn it off in Settings → Run actions automatically) and answers questions about the platform itself (\u201cwhat does the terminal have for volatility?\u201d) from the function catalogue. Side bar: New Thread, Workflows (company primer, earnings prep, post-event, peers, risks, what moved today…), History and Settings; « collapses it. In the box: Optimize (rewrites the question with the cheapest model), Workflows, a paperclip to attach another security or a W list as context, and send. ASKB's Projects and Drive are left out (there is no file storage). In the Modern theme the screen becomes a chat (History / New, copy and regenerate per answer) with a Normal, Fast (cheapest model) or Deep (more effort) answer mode. Your portfolio stays out unless you allow it in Settings. Pay-per-use on your Anthropic key, with a daily ceiling in Settings. AI answers are not deterministic: check the sources.",
  ],
  async render(v) {
    const AC: AiChart = await import("./aichart");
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
    const question = pending ? "" : (sec && tl[0] === sec ? tl.slice(1) : tl).join(" ").trim();

    // ---- skeleton: nav | main (ASKB layout) or header / main (chat layout of the modern themes)
    const chat = isChatTheme();
    let askMode: AskMode = loadMode();
    const root = el("div", { class: `ai-ask${chat ? " ai-chat" : load<boolean>("pbb.ask.nav.collapsed", false) ? " ai-collapsed" : ""}` });
    const main = el("div", { class: "ai-main" });
    const navItem = (ic: keyof typeof ICONS, pt: string, en: string, onclick: (e: Event) => void) =>
      el("button", { class: "ai-nav-i", title: t(pt, en), onclick }, icon(ic), el("span", {}, t(pt, en)));
    const metaEl = el("div", { class: "ai-nav-meta" });
    const collBtn = el("button", { class: "ai-nav-coll" }) as HTMLButtonElement;
    const paintColl = () => {
      const c = root.classList.contains("ai-collapsed");
      collBtn.replaceChildren(icon(c ? "expand" : "collapse", "", 1.7));
      collBtn.title = (c ? t("Expandir a barra", "Expand the side bar") : t("Recolher a barra", "Collapse the side bar")) +
        (metaEl.textContent ? ` — ${metaEl.textContent}` : "");
    };
    collBtn.onclick = () => { root.classList.toggle("ai-collapsed"); save("pbb.ask.nav.collapsed", root.classList.contains("ai-collapsed")); paintColl(); };
    paintColl();
    const wfNav = navItem("workflows", "Workflows", "Workflows", () => workflowsPop(wfNav, "right"));
    const histNav = navItem("history", "Histórico", "History", () => history());
    const nav = el("nav", { class: "ai-nav" },
      navItem("newThread", "Nova conversa", "New Thread", () => newThread()),
      wfNav, histNav,
      navItem("settings", "Ajustes", "Settings", () => { main.querySelector(".ai-sheet")?.remove(); settingsForm(v, () => refreshMeta(), main); }),
      el("div", { class: "ai-nav-fill" }), metaEl, collBtn);

    // ---- chat header: Chat IA · Histórico | Nova · recent conversations · usage today · clear, help, more
    const chTab = (ic: Node, pt: string, en: string, title: [string, string], onclick: () => void) =>
      el("button", { class: "ai-ch-tab", title: t(...title), onclick }, ic, el("span", {}, t(pt, en))) as HTMLButtonElement;
    const histTab = chTab(svgIcon("clock", 13), "Histórico", "History", ["Conversas anteriores", "Earlier conversations"], () => {
      if (main.querySelector(".ai-sheet.ai-hist-sheet")) { main.querySelector(".ai-sheet")?.remove(); paintTabs(); } else history();
    });
    const newTab = chTab(svgIcon("plus", 13), "Nova", "New", ["Nova conversa (a atual fica no Histórico)", "New conversation (the current one stays in History)"], () => newThread());
    const convTabs = el("div", { class: "ai-ch-convs" });
    const usageEl = el("span", { class: "ai-ch-use" });
    const modelEl = el("span", { class: "ai-ch-model" });
    const chIcon = (ic: Node, title: [string, string], onclick: (e: Event) => void) =>
      el("button", { class: "ai-ch-ib", title: t(...title), "aria-label": t(...title), onclick }, ic) as HTMLButtonElement;
    const moreBtn = chIcon(icon("more", "", 1.5), ["Mais: Workflows, Otimizar, Novidades, Ajustes", "More: Workflows, Optimize, What's New, Settings"],
                           () => openMenu(moreBtn, moreItems(), { plain: true, alignRight: true }));
    const header = el("div", { class: "ai-ch" },
      el("span", { class: "ai-ch-t" }, icon("chat", "", 1.6), el("b", {}, t("Chat IA", "AI Chat"))),
      histTab, newTab, convTabs, el("span", { class: "ai-ch-fill" }), usageEl, modelEl,
      chIcon(icon("trash", "", 1.6), ["Apagar esta conversa", "Delete this conversation"], () => clearConv()),
      chIcon(svgIcon("help", 14), ["Primeiros passos do ASK", "ASK: Get Started"], () => guide()),
      moreBtn);
    let recent: any[] = [];
    function paintTabs() {
      if (!chat) return;
      convTabs.replaceChildren(...recent.slice(0, 3).map((c) =>
        el("button", { class: `ai-ch-conv${c.id === convId ? " ai-on" : ""}`, title: c.title || c.id,
                       onclick: () => { main.querySelector(".ai-sheet")?.remove(); if (c.id !== convId) openConv(c.id); else paintTabs(); } },
          c.title || c.id)));
      const hist = !!main.querySelector(".ai-sheet.ai-hist-sheet");
      histTab.classList.toggle("ai-on", hist);
      newTab.classList.toggle("ai-on", !hist && !convId);
    }
    async function refreshTabs() {
      if (!chat) return;
      try {
        recent = (await api("/api/ai/conv", { signal: v.signal })).items ?? [];
      } catch { /* the tabs are a shortcut: History still lists every conversation */ }
      paintTabs();
    }
    function moreItems() {
      return [
        { label: "Workflows", run: () => workflowsPop(moreBtn, "above") },
        { label: t("Otimizar a pergunta", "Optimize the question"), run: () => optimize() },
        { label: t("Anexar ativo ou lista do W", "Attach a security or W list"), run: () => attachPop(clipBtn) },
        { label: t("Novidades", "What's New"), run: () => whatsNew(), sep: true },
        { label: t("Ajustes da IA", "AI settings"), run: () => { main.querySelector(".ai-sheet")?.remove(); settingsForm(v, () => refreshMeta(), main); } },
      ];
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

    if (chat) root.append(header, main);
    else root.append(nav, main);
    v.tool.replaceChildren();
    v.body.replaceChildren(root);
    v.subtitle(sec ? `${sec}` : t("pergunte qualquer coisa", "ask anything"));

    // ---- question box (one instance: centred on the home, pinned under the thread)
    const ta = el("textarea", { class: "ai-ta", rows: "2", "aria-label": t("Pergunta", "Question") }) as HTMLTextAreaElement;
    const attEl = el("div", { class: "ai-att" });
    const undoEl = el("div", { class: "ai-undo", hidden: true });
    const ctl = (ic: keyof typeof ICONS, label: string, title: string, onclick: (e: Event) => void) =>
      el("button", { class: "ai-ctl", title, onclick }, icon(ic), label ? el("span", {}, label) : null) as HTMLButtonElement;
    const optBtn = ctl("wand", t("Otimizar", "Optimize"), t("Reescreve a pergunta para ficar mais específica (modelo mais barato; conta no teto diário)",
                                                            "Rewrites the question to be more specific (cheapest model; counts toward the daily ceiling)"), () => optimize());
    const wfBtn = ctl("workflows", "Workflows", t("Roteiros prontos", "Ready-made scripts"), () => workflowsPop(wfBtn, "above"));
    const clipBtn = ctl("clip", "", t("Anexar um ativo ou uma lista do W como contexto", "Attach a security or a W list as context"), () => attachPop(clipBtn));
    const sendBtn = el("button", { class: "ai-send" }) as HTMLButtonElement;
    const paintSend = () => {
      sendBtn.replaceChildren(...(chat ? [icon(busy ? "stop" : "send", "", busy ? 2 : 1.7), el("span", {}, busy ? t("Parar", "Stop") : t("Enviar", "Send"))]
                                      : [icon(busy ? "stop" : "up", "", 2.2)]));
      sendBtn.title = busy ? t("Parar", "Stop") : t("Enviar (Enter)", "Send (Enter)");
    };
    paintSend();
    sendBtn.onclick = () => (busy ? busy.abort() : send(ta.value));
    // Chat composer: answer mode ("Chat Normal ▾"); the worker maps each mode onto a real model and effort.
    const modeBtn = el("button", { class: "ai-mode" }) as HTMLButtonElement;
    const paintMode = () => {
      const m = ASK_MODES.find((x) => x[0] === askMode)!;
      modeBtn.replaceChildren(icon("chat", "", 1.6), el("span", {}, t(m[1], m[2])), icon("caret", "", 1.8));
      const mm = modeModel(st, askMode);
      modeBtn.title = `${t("Modo de resposta", "Answer mode")}: ${t(m[3], m[4])}${mm ? ` (${mm})` : ""}`;
      modelEl.textContent = mm;
      modelEl.title = t("Modelo e esforço do modo de resposta escolhido", "Model and effort of the chosen answer mode");
    };
    modeBtn.onclick = () => openMenu(modeBtn, ASK_MODES.map(([id, pt, en, dpt, den]) => {
      const mm = modeModel(st, id);
      return { label: `${t(pt, en)} — ${mm || t(dpt, den)}`, checked: id === askMode,
               run: () => { askMode = id; save(MODE_KEY, id); paintMode(); ta.focus(); } };
    }), { plain: true });
    const box = chat
      ? el("div", { class: "ai-box" }, undoEl, attEl, ta,
          el("div", { class: "ai-ctrls" }, clipBtn,
            el("span", { class: "ai-hint" }, t("Enter envia · Shift+Enter quebra linha", "Enter sends · Shift+Enter adds a line")),
            el("span", { class: "ai-ch-fill" }), modeBtn, sendBtn))
      : el("div", { class: "ai-box" }, undoEl, ta, el("div", { class: "ai-ctrls" }, attEl, optBtn, wfBtn, clipBtn, sendBtn));
    const grow = () => { ta.style.height = "auto"; ta.style.height = `${Math.min(ta.scrollHeight, 220)}px`; };
    ta.addEventListener("input", () => { grow(); undoEl.hidden = true; });
    ta.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(ta.value); }
    });
    if (question && question.split(/\s+/).length < 3) ta.value = question;

    function paintAttach() {
      attEl.replaceChildren(
        ...(sec ? [el("span", { class: "ai-att-c ai-att-ctx", title: t("Ativo em contexto", "Security in context") }, `◆ ${sec}`,
          el("button", { title: t("Tirar do contexto", "Remove from context"), onclick: () => { sec = undefined; v.subtitle(t("pergunte qualquer coisa", "ask anything")); paintAttach(); } }, "×"))] : []),
        ...attach.map((a, i) => el("span", { class: "ai-att-c", title: a.kind === "list" ? a.tickers.join(", ") : "" },
          a.kind === "security" ? a.id : `W: ${a.name} (${a.tickers.length})`,
          el("button", { title: t("Remover", "Remove"), onclick: () => { attach.splice(i, 1); paintAttach(); } }, "×"))));
    }
    paintAttach();

    // ---- home
    const keyNote = el("div", { class: "ai-keynote", hidden: true }, noKeyText());
    const newsDot = el("i", { class: "ai-dot", hidden: load<string>("pbb.ask.news.seen", "") === NEWS_ID });
    const boxSlot = el("div", { class: "ai-boxslot" });
    const home = el("div", { class: "ai-home" },
      logo(),
      el("div", { class: "ai-word" }, "ASK"),
      el("div", { class: "ai-subl" }, t("IA sobre os dados do PersonalBB", "AI built on PersonalBB data")),
      el("div", { class: "ai-tag" }, t("Analise mercados. Descubra insights. Acelere fluxos.", "Analyze markets. Uncover insights. Accelerate workflows.")),
      boxSlot,
      el("div", { class: "ai-btns" },
        el("button", { class: "ai-obtn", onclick: () => guide() }, icon("flag"), el("span", {}, t("Primeiros passos", "Get Started"))),
        el("button", { class: "ai-obtn", onclick: () => whatsNew() }, icon("megaphone"), el("span", {}, t("Novidades", "What's New")), newsDot)),
      keyNote);

    // ---- thread
    const col = el("div", { class: "ai-col" });
    const log = el("div", { class: "ai-log" }, col);
    const down = el("button", { class: "ai-down", hidden: true, title: t("Ir para a última mensagem", "Jump to the latest message"),
                                onclick: () => log.scrollTo({ top: log.scrollHeight, behavior: "smooth" }) }, icon("down", "", 2.4));
    const disc = el("div", { class: "ai-disc" }, t("As respostas são geradas por IA (Claude). Confira as fontes; não é recomendação de investimento.",
                                                   "Answers are generated by AI (Claude). Check the sources; this is not investment advice."));
    const footIn = el("div", { class: "ai-foot-in" }, down);
    const thread = el("div", { class: "ai-thread" }, log, el("div", { class: "ai-foot" }, footIn));
    // Chat layout: the empty thread says what to do (reference 17); the disclaimer goes with it.
    const emptyEl = el("div", { class: "ai-cempty", hidden: true },
      el("div", {}, t("Envie uma mensagem e acompanhe a resposta em tempo real.", "Send a message and follow the answer as it is written.")), disc);
    if (chat) log.prepend(emptyEl);
    const gap = () => log.scrollHeight - log.scrollTop - log.clientHeight;
    const updDown = () => { down.hidden = gap() < 60; };
    log.addEventListener("scroll", updDown);
    const ro = new ResizeObserver(() => updDown());
    ro.observe(log);
    v.onDispose(() => { ro.disconnect(); busy?.abort(); closePops(); });

    function showHome() {
      if (chat) {
        mode = "home";
        emptyEl.hidden = false;
        emptyEl.append(disc);  // the disclaimer sits with the empty state, then under the box once a thread shows
        showChat();
        return;
      }
      mode = "home";
      optBtn.hidden = false;
      ta.rows = 2;
      ta.placeholder = t("Pergunte qualquer coisa...", "Ask anything...");
      boxSlot.replaceChildren(box);
      main.replaceChildren(home);
      keyNote.hidden = !st || !!st.key;
      grow();
    }
    function showChat() {
      ta.rows = 2;
      ta.placeholder = t("Digite sua mensagem…", "Type your message…");
      keyNote.hidden = !st || !!st.key;
      footIn.replaceChildren(down, keyNote, box, ...(mode === "thread" ? [disc] : []));
      main.replaceChildren(thread);
      grow();
      paintTabs();
    }
    function showThread() {
      if (chat) {
        mode = "thread";
        emptyEl.hidden = true;
        showChat();
        return;
      }
      mode = "thread";
      optBtn.hidden = true;  // the reference's follow-up box has Workflows, attach and send only
      ta.rows = 1;
      ta.placeholder = t("Pergunte mais", "Ask Follow Up");
      footIn.replaceChildren(down, box, disc);
      main.replaceChildren(thread);
      grow();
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
      // "above": right-aligned with the button, opening above the whole question box (below it if no room).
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
        pop.style.left = `${Math.max(4, r.right - R.left - w)}px`;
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
        el("button", { class: "aio-wf-ed", title: w.builtin ? t("Editar uma cópia", "Edit a copy") : t("Editar", "Edit"),
                       onclick: (e: Event) => { e.stopPropagation(); closePops(); editor(w.builtin ? copyOf(w) : w); } }, "✎"));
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
      const sh = sheet(t("Salvar como workflow", "Save as workflow"),
        el("div", { class: "ai-progress" }, t("a IA está resumindo a conversa num workflow…", "AI is distilling the thread into a workflow…")));
      try {
        const d = await post("/api/ai/workflows/distill", { conv_id: convId });
        refreshMeta();
        editor(d.draft, `${t("Rascunho da IA", "AI draft")} (${usd(d.cost)}) — ${t("revise e salve", "review and save")}`);
      } catch (e) {
        sh.querySelector(".ai-sheet-in")?.replaceChildren(el("div", { class: "down" }, String((e as Error).message)));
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
      const title = el("input", { value: d.title, maxlength: "80", oninput: () => { d.title = title.value; } }) as HTMLInputElement;
      const desc = el("textarea", { rows: "2", maxlength: "400", oninput: () => { d.description = desc.value; } }) as HTMLTextAreaElement;
      desc.value = d.description ?? "";
      const paramsBox = el("div", { class: "aio-wf-ps" });
      const stepsBox = el("div", { class: "aio-wf-ss" });
      const paintParams = () => paramsBox.replaceChildren(...d.params.map((p: any, i: number) => {
        const name = el("input", { value: `$${p.name}`, maxlength: "17", title: t("Nome, usado nas perguntas como $NOME", "Name, used in the questions as $NAME"),
                                   oninput: () => { p.name = name.value.replace(/^\$/, "").toUpperCase(); } }) as HTMLInputElement;
        const type = el("select", { onchange: () => { p.type = type.value; } }, ...types.map((x) => el("option", { value: x, selected: x === p.type }, x))) as HTMLSelectElement;
        const dflt = el("input", { value: p.default ?? "", placeholder: t("padrão", "default"), oninput: () => { p.default = dflt.value; } }) as HTMLInputElement;
        const label = el("input", { value: p.label ?? "", placeholder: t("descrição", "label"), maxlength: "40", oninput: () => { p.label = label.value; } }) as HTMLInputElement;
        return el("div", { class: "aio-wf-p" }, name, type, dflt, label,
          el("button", { class: "ai-act-b", title: t("Remover", "Remove"), onclick: () => { d.params.splice(i, 1); paintParams(); } }, "×"));
      }), el("button", { class: "ai-act-b", onclick: () => { if (d.params.length < 8) { d.params.push({ name: "", type: "text", label: "", default: "" }); paintParams(); } } },
             t("+ Parâmetro", "+ Parameter")));
      const paintSteps = () => stepsBox.replaceChildren(...d.steps.map((st: any, i: number) => {
        const q = el("textarea", { rows: "3", maxlength: "2000", oninput: () => { st.prompt = q.value; } }) as HTMLTextAreaElement;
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
          el("div", { class: "aio-wf-sh" }, el("b", {}, `${t("Etapa", "Step")} ${i + 1}`), el("span", { style: { flex: "1" } }),
            el("button", { class: "ai-act-b", title: t("Subir", "Up"), onclick: () => move(-1) }, "↑"),
            el("button", { class: "ai-act-b", title: t("Descer", "Down"), onclick: () => move(1) }, "↓"),
            el("button", { class: "ai-act-b", title: t("Remover", "Remove"), onclick: () => { if (d.steps.length > 1) { d.steps.splice(i, 1); paintSteps(); } } }, "×")),
          q, pins);
      }), el("button", { class: "ai-act-b", onclick: () => { if (d.steps.length < 10) { d.steps.push({ prompt: "", tools: [] }); paintSteps(); } } }, t("+ Etapa", "+ Step")));
      paintParams();
      paintSteps();
      const err = el("div", { class: "down" });
      const sh = sheet(w?.id ? t("Editar workflow", "Edit workflow") : t("Novo workflow", "New workflow"),
        ...(note ? [el("div", { class: "ai-meta aio-wf-note" }, note)] : []),
        field(t("Título", "Title"), title), field(t("Descrição", "Description"), desc),
        el("div", { class: "ai-h" }, t("Parâmetros", "Parameters")),
        el("div", { class: "ai-meta" }, t("Use-os nas perguntas como $TICKER, $PERIOD, $PEERS…", "Use them in the questions as $TICKER, $PERIOD, $PEERS…")), paramsBox,
        el("div", { class: "ai-h" }, t("Etapas (enviadas em ordem, na mesma conversa)", "Steps (sent in order, in one thread)")), stepsBox,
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
        const inp = el("input", { value: val, placeholder: p.type === "period" ? "1Y" : p.type === "date" ? "AAAA-MM-DD" : p.type === "tickers" ? "VALE3, PETR4" : "" }) as HTMLInputElement;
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
      const inp = el("input", { placeholder: t("ticker, ex.: VALE3", "ticker, e.g. VALE3"), maxlength: "24" }) as HTMLInputElement;
      const add = () => {
        const id = inp.value.trim().toUpperCase();
        if (!id) return;
        if (!looksLikeTicker(id)) return toast(t(`"${id}" não parece um ticker`, `"${id}" does not look like a ticker`));
        if (attach.length >= 5) return toast(t("Até 5 anexos por pergunta", "Up to 5 attachments per question"));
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
            if (attach.length >= 5) return toast(t("Até 5 anexos por pergunta", "Up to 5 attachments per question"));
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
          el("button", { title: t("Fechar", "Close"), onclick: () => { s.remove(); paintTabs(); } }, "×"))),
        el("div", { class: "ai-sheet-b" }, el("div", { class: "ai-sheet-in" }, ...body)));
      main.append(s);
      return s;
    }
    function guide() {
      sheet(t("Primeiros passos", "Get Started"), md(t(GUIDE_PT, GUIDE_EN)),
        el("div", { class: "ai-meta", style: { marginTop: "12px" } },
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
            el("button", { title: t("Apagar conversa", "Delete conversation"), onclick: async (e: Event) => {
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

    async function refreshMeta() {
      try {
        st = await aiStatus(v.signal);
        const m = st.models.find((x: any) => x.id === st.settings.model);
        const label = m?.label ?? st.settings.model;
        metaEl.textContent = `${label} · ${t("hoje", "today")} ${usd(st.spent_today)} / ${usd(st.settings.budget_usd)}`;
        paintColl();
        v.status({ source: "Anthropic (Claude)", base: `${label} · ${t("hoje", "today")} ${usd(st.spent_today)} / ${usd(st.settings.budget_usd)}`,
                   badge: st.key ? "fresh" : "stale", badgeText: st.key ? t("IA pronta", "AI ready") : t("sem chave", "no key") });
        keyNote.hidden = !!st.key;
        if (!chat && !st.key && mode === "thread" && !disc.previousElementSibling?.classList.contains("ai-keynote")) disc.before(el("div", { class: "ai-keynote" }, noKeyText()));
        if (chat) {
          const budget = Number(st.settings.budget_usd) || 0;
          usageEl.replaceChildren(el("b", {}, usd(st.spent_today)), ` / ${num(budget, 2)}`, el("span", { class: "ai-ch-use-l" }, ` · ${t("hoje", "today")}`));
          usageEl.classList.toggle("ai-warn", budget > 0 && st.spent_today >= 0.8 * budget);
          usageEl.title = t(`Gasto de IA hoje: ${usd(st.spent_today)} de ${usd(budget)} (teto diário em Ajustes)`,
                            `AI spend today: ${usd(st.spent_today)} of ${usd(budget)} (daily ceiling in Settings)`);
          paintMode();
        }
      } catch (e) {
        showError(v, e);
      }
    }

    // ---- thread rendering
    function userBubble(text: string, ctx?: any) {
      const att: Attach[] = ctx?.attach ?? [];
      const attLine = att.length ? el("span", { class: "ai-ubub-att" }, `${t("anexos", "attached")}: ${att.map((a) => (a.kind === "security" ? a.id : `W ${a.name}`)).join(" · ")}`)
        : typeof ctx?.wf === "string" && ctx.wf ? el("span", { class: "ai-ubub-att" }, `Workflow: ${ctx.wf}`) : null;
      if (chat) {
        col.append(el("div", { class: "ai-msg ai-msg-u" }, el("span", { class: "ai-who" }, t("VOCÊ", "YOU")), el("div", { class: "ai-msg-b" }, text, attLine)));
        return;
      }
      col.append(el("div", { class: "ai-u" }, el("div", { class: "ai-ubub" }, text, attLine)));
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

    /** One answer. q: the question it answers (chat layout: Regenerate asks it again, with its context, as a new
     *  turn of the same conversation). */
    function answerBlock(q?: { text: string; ctx?: any }) {
      const progress = el("div", { class: "ai-progress" });
      const answer = el("div", { class: "ai-ans" });
      const srcList = el("div", { class: "ai-srcs-l" });
      const srcSum = el("summary");
      const srcs = el("details", { class: "ai-srcs", hidden: true }, srcSum, srcList) as HTMLDetailsElement;
      const sug = el("div", { class: "ai-sug" });
      const outs = el("div", { class: "aio-outs" });
      const fups = el("div", { class: "aio-fupw" });
      const foot = el("div", { class: "ai-meta" });
      const raw = { text: "" };
      let blk: HTMLElement;
      if (chat) {
        const copyBtn = el("button", { class: "ai-msg-ib", title: t("Copiar resposta", "Copy answer"), "aria-label": t("Copiar resposta", "Copy answer") },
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
        const regen = q ? el("button", { class: "ai-msg-ib", title: t("Gerar de novo (pergunta outra vez nesta conversa)", "Regenerate (asks again in this conversation)"),
                                          "aria-label": t("Gerar de novo", "Regenerate"),
                                          onclick: () => (busy ? toast(t("Aguarde a resposta atual ou pare-a", "Wait for the current answer or stop it")) : send(q.text, q.ctx ?? {})) },
                                icon("regen", "", 1.6)) : null;
        blk = el("div", { class: "ai-a ai-msg ai-msg-a" }, el("span", { class: "ai-who" }, t("IA", "AI")),
          el("div", { class: "ai-msg-b" }, progress, outs, answer, srcs, sug, fups, foot), el("div", { class: "ai-msg-acts" }, copyBtn, regen));
      } else {
        blk = el("div", { class: "ai-a" }, icon("spark", "ai-spark", 1.4), progress, outs, answer, srcs, sug, fups, foot);
      }
      col.append(blk);
      const focusTool = (n: number) => {
        srcs.open = true;
        const row = srcList.querySelector(`[data-n="${n}"]`) as HTMLElement | null;
        if (!row) return;
        row.classList.add("ai-flash");
        row.scrollIntoView({ block: "nearest", behavior: "smooth" });
        setTimeout(() => row.classList.remove("ai-flash"), 1400);
      };
      const paintSources = (tools: MdTool[]) => {
        const data = tools.filter((x) => !isAction(x.name));
        srcs.hidden = !data.length;
        srcSum.textContent = `${t("Fontes", "Sources")} (${data.length})`;
        srcList.replaceChildren(...data.map((x) => {
          const info = toolInfo(x);
          return el("div", { class: "ai-srcs-r", "data-n": x.n ?? "", title: toolLabel(x) },
            el("span", { class: "ai-srcs-k" }, x.n != null ? `T${x.n}` : "·"),
            el("span", { class: x.ok === undefined ? "ai-srcs-run" : x.ok ? "ai-srcs-ok" : "ai-srcs-x" }, x.ok === undefined ? "…" : x.ok ? "✓" : "✕"),
            el("span", { class: "ai-srcs-w" }, [x.source || info.src, x.name === "api_get" ? String(x.input?.path ?? "") : info.what, shortDate(x.asof), x.error ?? ""].filter(Boolean).join(" · ")));
        }));
      };
      const addOutput = (o: OutSpec) => outs.append(AC.outputCard(v, o, { open: openCmd, allowPortfolio: () => !!st?.settings?.allow_portfolio, onSource: focusTool }));
      const setFollowups = (qs: string[]) => fups.replaceChildren(...(qs.length ? [AC.followupChips(qs, (q) => send(q))] : []));
      return { blk, progress, answer, srcs, sug, foot, raw, focusTool, paintSources, addOutput, setFollowups };
    }

    // A screen button opens in a new panel beside ASK (the thread stays on screen); without the shell wiring it
    // runs in this panel, as before.
    const openCmd = (cmd: string) => { if (!hostOpen(cmd, "new", [v.panelId]).handled) v.run(cmd); };
    const suggestBtn = (s: any) => el("button", { class: "ai-sugb", title: s.why, onclick: () => openCmd(s.command) }, `▸ ${s.command}`);
    const actLabel = (cmds: string[]) => (cmds.length === 1 ? cmds[0] : `${cmds.length} ${t("painéis", "panels")}: ${cmds.join(" · ")}`);

    /** A screen action from the answer. live: just arrived, so run it now (when auto-run is on); otherwise (history,
     *  auto-run off, no shell wiring) the commands become buttons. `opened` gathers this answer's panels so a second
     *  "active" action does not replace the first one. */
    function actionChip(a: any, live: boolean, opened: number[]): HTMLElement {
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
        el("span", { class: `ai-act-ic${undone ? " ai-act-ic-off" : ""}` }, undone ? "↺" : "✓"),
        el("span", { class: "ai-act-t" }, undone ? t("Desfeito", "Undone") : t("Abriu", "Opened"), " ", el("b", {}, actLabel(done.map((x) => x.cmd)))),
        ...(a.why ? [el("span", { class: "ai-act-why", title: a.why }, a.why)] : []),
        undone
          ? el("button", { class: "ai-act-b", onclick: () => chip.replaceWith(actionChip({ ...a, commands: done.map((x) => x.cmd), where: "new" }, true, [])) },
               t("Abrir de novo", "Open again"))
          : el("button", { class: "ai-act-b", title: t("Fecha os painéis abertos / volta o painel ao que era", "Closes the panels opened / restores the panel"),
                           onclick: () => { for (const x of [...done].reverse()) x.undo(); paint(true); } }, t("Desfazer", "Undo")));
      if (!done.length) return el("div", { class: "ai-act ai-act-x" }, `✕ ${t("Não abriu", "Did not open")} ${failed.join(" · ")}`);
      paint(false);
      if (failed.length) chip.append(el("span", { class: "ai-act-why down" }, `${t("não abriu", "did not open")}: ${failed.join(" · ")}`));
      return chip;
    }
    // Citation numbers run across the conversation, so a follow-up may cite a call from an earlier answer: chips
    // look tools up in convTools and a click opens the sources list of the answer that made the call.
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
    const resetTools = () => { convTools = []; focusBy.clear(); };

    function renderTurn(turn: any, q?: { text: string; ctx?: any }) {
      const b = answerBlock(q);
      const tools: MdTool[] = turn.tools ?? [];
      addTools(tools, b.focusTool);
      b.paintSources(tools);
      b.raw.text = turn.text || "";
      b.answer.replaceChildren(md(turn.text || "", mdOpts(true)));
      for (const a of turn.actions ?? []) b.sug.append(actionChip(a, false, []));
      for (const s of turn.suggest ?? []) b.sug.append(suggestBtn(s));
      for (const o of turn.outputs ?? []) b.addOutput(o);
      b.setFollowups(turn.followups ?? []);
      b.foot.textContent = turn.cost != null ? `${turn.model ?? ""} · ${usd(turn.cost)}` : "";
    }

    async function loadConv(id: string) {
      try {
        const c = await api(`/api/ai/conv/${id}`, { signal: v.signal });
        col.replaceChildren();
        resetTools();
        if (!c.transcript?.length) return showHome();
        showThread();
        let q: { text: string; ctx?: any } | undefined;
        for (const turn of c.transcript) {
          if (turn.role === "user") { userBubble(turn.text, turn.ctx); q = { text: turn.text, ctx: turn.ctx }; }
          else renderTurn(turn, q);
        }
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
      optBtn.disabled = true;
      const label = optBtn.querySelector("span");
      if (label) label.textContent = t("Otimizando…", "Optimizing…");
      try {
        const d = await post("/api/ai/optimize", { text, ctx: { security: sec, fn: v.ctx.fn, attach: attach.length ? attach : undefined } });
        refreshMeta();
        // Sent or edited while the rewrite was on its way: keep what the user has now.
        if ((!chat && mode !== "home") || busy || ta.value.trim() !== text) {
          toast(t("Pergunta otimizada descartada: a pergunta mudou enquanto era reescrita", "Optimized question discarded: the question changed while it was being rewritten"));
          return;
        }
        ta.value = d.text;
        grow();
        undoEl.replaceChildren(`${t("Pergunta otimizada", "Question optimized")} · ${usd(d.cost)} · `,
          el("a", { onclick: () => { ta.value = text; grow(); undoEl.hidden = true; ta.focus(); } }, t("desfazer", "undo")));
        undoEl.hidden = false;
      } catch (e) {
        toast(String((e as Error).message));
      } finally {
        optBtn.disabled = false;
        if (label) label.textContent = t("Otimizar", "Optimize");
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
      const ctx = { ...(reuse ?? { security: sec, fn: v.ctx.fn, attach: attach.length ? attach : undefined }),
                    panels: panels.length ? panels : undefined, wf: step?.label ?? reuse?.wf };
      // A workflow step's pinned tools; Regenerate re-sends the pin its question was asked with (kept as ctx.pin).
      const pin: string[] | undefined = step?.pin ?? (Array.isArray(reuse?.pin) ? reuse.pin : undefined);
      userBubble(text, ctx);
      if (!reuse) {
        attach = [];
        paintAttach();
      }
      const b = answerBlock({ text, ctx });
      log.scrollTop = log.scrollHeight;
      b.progress.textContent = t("pensando…", "thinking…");
      let answer = "", progressText = "", raf = 0;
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
      busy = new AbortController();
      paintSend();
      try {
        const res = await fetch(`${API_BASE}/api/ai/ask`, {
          method: "POST", headers: { "Content-Type": "application/json" }, signal: busy.signal,
          // The function catalogue goes with a conversation's first question (and once per panel render, in case
          // the build changed); the worker keeps it with the conversation for the follow-ups.
          body: JSON.stringify({ conv_id: convId, text, ctx, ...(chat ? { mode: askMode } : {}),
                                 ...(pin?.length ? { pin_tools: pin } : {}),
                                 ...(!convId || !catalogueSent ? { functions: functionCatalogue() } : {}) }),
        });
        if (!res.ok || !res.body) {
          const err = await res.json().catch(() => ({}));
          throw new Error(err.error ?? `HTTP ${res.status}`);
        }
        const reader = res.body.getReader();
        const dec = new TextDecoder();
        let buf = "";
        for (;;) {
          const { value, done } = await reader.read();
          if (done) break;
          buf += dec.decode(value, { stream: true });
          for (let i; (i = buf.indexOf("\n")) >= 0; ) {
            const line = buf.slice(0, i);
            buf = buf.slice(i + 1);
            if (!line.trim()) continue;
            const ev = JSON.parse(line);
            if (ev.type === "conv") {
              const isNew = convId !== ev.id;
              convId = ev.id;
              save(convKey, ev.id);
              catalogueSent = true;
              if (isNew) refreshTabs();
            }
            else if (ev.type === "text") { answer += ev.delta; b.progress.textContent = ""; schedule(); }
            else if (ev.type === "progress") { progressText += ev.delta; b.progress.textContent = progressText.split("\n").filter(Boolean).pop() ?? ""; }
            else if (ev.type === "tool_start") { progressText = ""; b.progress.textContent = t("consultando dados…", "querying data…"); }
            else if (ev.type === "tool" && !isAction(ev.name)) {
              const x: MdTool = { id: ev.id, n: ev.n, name: ev.name, input: ev.input };
              tools.push(x);
              addTools([x], b.focusTool);
              const info = toolInfo(x);
              b.progress.textContent = `${t("consultando", "querying")} ${info.what === "SQL" || !info.what ? info.id : `${info.what} ${info.id}`}…`;
              b.paintSources(tools);
            } else if (ev.type === "tool_result" && !isAction(ev.name)) {
              const x = tools.find((y) => y.id === ev.id);
              if (x) Object.assign(x, { ok: ev.ok, source: ev.source ?? null, asof: ev.asof ?? null, error: ev.error, rows: ev.rows, ms: ev.ms, n: ev.n ?? x.n });
              b.paintSources(tools);
              if (answer) schedule();
            } else if (ev.type === "chart" || ev.type === "table") {
              b.addOutput({ ...ev, kind: ev.type });
              if (gap() < 60) log.scrollTop = log.scrollHeight;
            } else if (ev.type === "followups") b.setFollowups(ev.questions ?? []);
            else if (ev.type === "suggest") b.sug.append(suggestBtn(ev));
            else if (ev.type === "action") {
              b.sug.append(actionChip(ev, true, opened));
              setTimeout(() => { if (!v.signal.aborted) ta.focus({ preventScroll: true }); });  // keep typing in ASK
            }
            else if (ev.type === "note") b.foot.append(el("div", {}, `⚠ ${ev.text}`));
            else if (ev.type === "error") { b.foot.append(el("div", { class: "down" }, ev.error)); lastOutcome = "error"; }
            else if (ev.type === "done") {
              b.foot.prepend(`${usd(ev.cost)} · ${t("hoje", "today")} ${usd(ev.spent_today)} / ${usd(ev.budget_usd)}`);
              if (!b.foot.querySelector(".down")) lastOutcome = "ok";
            }
          }
        }
      } catch (e) {
        if ((e as Error).name !== "AbortError") { b.foot.append(el("div", { class: "down" }, String((e as Error).message))); lastOutcome = "error"; }
        else { b.foot.append(el("div", { class: "muted" }, t("interrompido", "stopped"))); lastOutcome = "stopped"; }
      } finally {
        if (raf) cancelAnimationFrame(raf);
        paint(true);
        b.progress.textContent = "";
        busy = null;
        paintSend();
        if (!v.signal.aborted) { refreshMeta(); refreshTabs(); }
      }
    }

    // The layout follows the theme: switching between a modern theme and terminal/navy/dark re-renders the panel
    // (the conversation is reloaded from the worker; a question tail is not asked again).
    if (chat) paintMode();
    const themeObs = new MutationObserver(() => { if (isChatTheme() !== chat) v.retail(v.ctx.tails); });
    themeObs.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
    v.onDispose(() => themeObs.disconnect());

    await refreshMeta();
    refreshTabs();
    loadWorkflows();
    if (pending) { convId = null; save(convKey, null); }  // a question from the search opens a new conversation
    if (convId) await loadConv(convId);
    else showHome();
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
    el("div", { class: "ai-h" }, t("Política de custo", "Cost policy")),
    row(t("Teto do dia", "Daily ceiling"), usd(p.budget_usd)),
    row(t("Gasto hoje (estimado)", "Spent today (estimated)"), usd(p.spent_today)),
    row(t("Reservado agora", "Reserved now"), `${usd(p.reserved_now)} · ${p.open_calls} ${t("chamada(s) em curso", "call(s) running")}`),
    row(t("Disponível", "Available"), usd(Math.max(0, p.left_usd)), p.left_usd <= 0 ? "ai-pol-warn" : ""),
    row(t("Limites", "Limits"), `${usd(p.call_usd)} ${t("por chamada", "per call")} · ${usd(p.turn_usd)} ${t("por pergunta", "per question")} · ${num(p.max_output_tokens, 0)} ${t("tokens de saída", "output tokens")}`),
    ...(est.calls ? [row(t("Interrompidas hoje", "Interrupted today"), `${est.calls} · ${usd(est.usd)} ${t("contados no pior caso", "counted at the worst case")}`, "ai-pol-warn")] : []),
    ...(p.over_reservation_today ? [row(t("Acima da reserva hoje", "Above the reservation today"), String(p.over_reservation_today), "ai-pol-warn")] : []),
    el("div", { class: "ai-pol-n" },
      t(`O custo é uma estimativa: tokens informados pela API × a tabela de preços publicada da Anthropic (conferida em ${p.prices_checked}); a fatura da Anthropic é a referência. Antes de cada chamada o terminal reserva o pior caso (entrada + máximo de saída + buscas na web + uma nova tentativa quando o modelo pode recusar) e só chama se couber no teto; ao terminar, troca a reserva pelo uso informado. Uma chamada interrompida (cancelada, conexão perdida, sem resposta) fica contada pelo pior caso reservado. O dia vira à meia-noite de Brasília (${p.clock}); cada chamada conta no dia em que começou.`,
        `Cost is an estimate: tokens reported by the API × Anthropic's published price table (checked ${p.prices_checked}); Anthropic's invoice is the reference. Before each call the terminal reserves the worst case (input + maximum output + web searches + one more attempt when the model may refuse) and only calls if it fits the ceiling; afterwards the reservation is replaced by the reported usage. An interrupted call (cancelled, connection lost, no answer) stays counted at its reserved worst case. The day turns at midnight in Brasília (${p.clock}); each call counts on the day it started.`)));
}

function settingsForm(v: View, done: () => void, host?: HTMLElement) {
  aiStatus().then((st) => {
    const s = st.settings;
    const model = el("select", {}, ...st.models.map((m: any) =>
      el("option", { value: m.id, selected: m.id === s.model }, `${m.label} — US$ ${m.price[0]}/${m.price[1]} por M tokens`))) as HTMLSelectElement;
    const budget = el("input", { type: "number", min: "0", max: "500", step: "0.5", value: String(s.budget_usd), style: { width: "80px" } }) as HTMLInputElement;
    // Cost policy (C14, docs/ask-cost.md): per-call / per-question limits next to the daily ceiling, and what is reserved now.
    const pol = st.policy ?? {};
    const limit = (k: string, step: string) => {
      const [lo, hi] = pol.ranges?.[k] ?? [0, 500];
      return el("input", { type: "number", min: String(lo), max: String(hi), step, value: String(s[k] ?? pol[k] ?? ""), style: { width: "80px" } }) as HTMLInputElement;
    };
    const callUsd = limit("call_usd", "0.5"), turnUsd = limit("turn_usd", "0.5"), maxOut = limit("max_output_tokens", "1024");
    const effort =(k: string) => el("select", { "data-k": k }, ...st.efforts.map((e: string) => el("option", { value: e, selected: s.effort[k] === e }, e))) as HTMLSelectElement;
    const efforts = Object.keys(s.effort).map(effort);
    const port = el("input", { type: "checkbox", checked: s.allow_portfolio }) as HTMLInputElement;
    const web = el("input", { type: "checkbox", checked: s.allow_web }) as HTMLInputElement;
    const auto = el("input", { type: "checkbox", checked: s.auto_actions !== false }) as HTMLInputElement;
    const labels: Record<string, [string, string]> = { ask: ["ASK", "ASK"], summary: ["Resumo de documento", "Document summary"], doc_qa: ["Pergunta a documento", "Document question"],
                                                       news: ["Resumo de notícias", "News brief"], sql: ["SQL em linguagem natural", "Plain-language SQL"] };
    const form = el("div", { class: "ai-form" },
      el("label", {}, el("span", {}, t("Modelo", "Model")), model),
      el("label", {}, el("span", {}, t("Teto de gasto por dia (US$)", "Daily spend ceiling (US$)")), budget,
        el("span", { class: "muted" }, `${t("hoje", "today")} ${usd(st.spent_today)}`)),
      el("label", { title: t("Nenhuma chamada ao modelo pode reservar mais que isto no pior caso; a saída é reduzida para caber, ou a chamada é recusada.",
                             "No model call may reserve more than this in the worst case; its output is lowered to fit, or the call is refused.") },
        el("span", {}, t("Limite por chamada (US$, pior caso)", "Per-call limit (US$, worst case)")), callUsd),
      el("label", { title: t("O que uma pergunta do ASK (todas as etapas) pode gastar.", "What one ASK question (all its steps) may spend.") },
        el("span", {}, t("Limite por pergunta (US$)", "Per-question limit (US$)")), turnUsd),
      el("label", { title: t("Teto de tokens de saída (raciocínio incluído) de cada chamada.", "Output-token cap (thinking included) of each call.") },
        el("span", {}, t("Máx. de tokens de saída por chamada", "Max output tokens per call")), maxOut,
        pol.output_reserve_usd != null ? el("span", { class: "muted" }, `${t("reserva", "reserves")} ${usd(pol.output_reserve_usd)} + ${t("entrada", "input")}`) : ""),
      ...efforts.map((sel) => el("label", {}, el("span", {}, `${t("Esforço", "Effort")}: ${t(...(labels[sel.dataset.k!] ?? [sel.dataset.k!, sel.dataset.k!]))}`), sel)),
      el("label", {}, el("span", {}, t("Permitir acesso à carteira (LEDGER, PORT, PERF, RISK…)", "Allow portfolio access (LEDGER, PORT, PERF, RISK…)")), port),
      el("label", {}, el("span", {}, t("Permitir busca na web (US$ 0,01 por busca)", "Allow web search (US$ 0.01 per search)")), web),
      el("label", { title: t("Ligado: o ASK abre os painéis que pedir (com Desfazer). Desligado: mostra um botão para você abrir.",
                             "On: ASK opens the panels it asks for (with Undo). Off: it shows a button for you to open.") },
        el("span", {}, t("Executar ações automaticamente (abrir painéis)", "Run actions automatically (open panels)")), auto),
      el("div", { class: "muted", style: { marginTop: "8px" } },
        t("Esforço maior = respostas mais cuidadosas e mais tokens. A carteira, quando permitida, é enviada à Anthropic só nas perguntas que precisarem dela. Otimizar usa sempre o modelo mais barato, com esforço baixo.",
          "Higher effort = more careful answers and more tokens. When allowed, portfolio data is sent to Anthropic only for questions that need it. Optimize always uses the cheapest model at low effort.")),
      el("div", { class: "ai-h" }, t("Uso hoje", "Usage today")),
      el("div", {}, ...(st.by_feature.length ? st.by_feature.map((f: any) => el("div", {}, `${f.feature}: ${f.calls} ${t("chamadas", "calls")} · ${usd(f.cost)}`))
                                             : [el("span", { class: "muted" }, "—")])),
      ...(st.policy ? [policyBox(st.policy)] : []));
    const box = overlay(v, t("Ajustes da IA", "AI settings"), form, [el("button", { class: "btn primary", onclick: async () => {
      try {
        await post("/api/ai/settings", { model: model.value, budget_usd: Number(budget.value), allow_portfolio: port.checked, allow_web: web.checked, auto_actions: auto.checked,
                                         ...(st.policy ? { call_usd: Number(callUsd.value), turn_usd: Number(turnUsd.value), max_output_tokens: Number(maxOut.value) } : {}),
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

/** Buttons for the document viewer: "✦ Resumo IA" and "✦ Perguntar". The answers open in a side pane next to
 *  the document; page links move the PDF viewer to that page. */
export function docAiButtons(stamp: { sha256: string; kind: string }, title: string, side: HTMLElement, goPage: (p: number) => void): HTMLElement[] {
  if (!["pdf", "html", "txt", "xml"].includes(stamp.kind)) return [];
  const show = (...nodes: (Node | string)[]) => {
    side.hidden = false;
    side.replaceChildren(el("div", { class: "ai-overlay-h" }, el("b", {}, "✦ IA"), el("span", { style: { flex: "1" } }),
      el("button", { class: "chip", onclick: () => { side.hidden = true; } }, "×")),
      el("div", { class: "ai-overlay-b" }, ...nodes));
  };
  const base = { sha: stamp.sha256, kind: stamp.kind, title };
  const result = (d: any) => [md(d.markdown || "", { onPage: goPage, cites: d.citations }),
    el("div", { class: "ai-meta" }, `${d.model ?? ""} · ${d.cached ? t("do cache", "cached") : usd(d.cost)}${d.pages ? ` · ${d.pages} ${t("páginas", "pages")}` : ""} · ${d.note ?? ""}`)];
  const summary = async (refresh = false) => {
    show(el("div", { class: "ai-progress" }, t("estimando custo…", "estimating cost…")));
    try {
      const st = await aiStatus();
      if (!st.key) return show(noKey());
      if (!refresh) {
        const est = await api(`/api/ai/doc/estimate?sha=${stamp.sha256}&kind=${stamp.kind}&title=${encodeURIComponent(title)}`);
        if (!est.cached && est.est_usd > 0.25 &&
            !confirm(t(`Resumir este documento (${num(est.tokens, 0)} tokens) custa cerca de US$ ${num(est.est_usd, 2)}. Continuar?`,
                       `Summarising this document (${num(est.tokens, 0)} tokens) costs about US$ ${num(est.est_usd, 2)}. Continue?`))) return show(el("div", { class: "muted" }, t("cancelado", "cancelled")));
      }
      show(el("div", { class: "ai-progress" }, t("lendo o documento e resumindo… (documentos longos levam até 1–2 min)", "reading and summarising… (long documents take up to 1–2 min)")));
      const d = await post("/api/ai/doc/summary", { ...base, refresh });
      show(...result(d), el("div", { style: { marginTop: "6px" } },
        el("button", { class: "chip", onclick: () => summary(true) }, t("Gerar de novo", "Regenerate")), " ", ask));
    } catch (e) {
      show(el("div", { class: "down" }, String((e as Error).message)));
    }
  };
  const askBox = () => {
    const q = el("textarea", { placeholder: t("Pergunte sobre este documento…", "Ask about this document…"), style: { width: "100%", minHeight: "48px" } }) as HTMLTextAreaElement;
    const out = el("div");
    const go = async () => {
      if (!q.value.trim()) return;
      out.replaceChildren(el("div", { class: "ai-progress" }, t("procurando no documento…", "searching the document…")));
      try {
        const d = await post("/api/ai/doc/ask", { ...base, question: q.value });
        out.replaceChildren(...result(d));
      } catch (e) {
        out.replaceChildren(el("div", { class: "down" }, String((e as Error).message)));
      }
    };
    q.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); go(); } });
    show(q, el("button", { class: "btn primary", onclick: go }, t("Perguntar", "Ask")), out);
    q.focus();
  };
  const ask = el("button", { class: "chip", onclick: askBox }, t("✦ Perguntar", "✦ Ask"));
  return [el("button", { class: "chip", title: t("Resumo por IA com citações de página", "AI summary with page citations"), onclick: () => summary() }, t("✦ Resumo IA", "✦ AI summary")),
          el("button", { class: "chip", onclick: askBox }, t("✦ Perguntar", "✦ Ask"))];
}

// ------------------------------------------------------------------ news brief (NEWS) and plain-language SQL (QL)

/** `q`: the NEWS search terms ("dólar|câmbio;copom"), so a feed's summary covers that feed's headlines. */
export async function newsBrief(v: View, ticker?: string, refresh = false, q?: string) {
  const body = el("div", {}, el("div", { class: "ai-progress" }, t("lendo as manchetes…", "reading the headlines…")));
  const box = overlay(v, `✦ ${t("Resumo das notícias", "News brief")}${ticker ? ` — ${ticker}` : ""}${q ? ` — ${q.replace(/_/g, " ").replace(/;/g, ", ")}` : ""}`, body,
    [el("button", { class: "chip", onclick: () => { box.remove(); newsBrief(v, ticker, true, q); } }, t("Atualizar", "Refresh"))]);
  try {
    const st = await aiStatus();
    if (!st.key) return body.replaceChildren(noKey());
    const d = await post("/api/ai/news", { ticker, hours: 24, refresh, q });
    body.replaceChildren(md(d.markdown, { items: d.items }),
      el("div", { class: "ai-meta" }, `${d.items.length} ${t("manchetes", "headlines")} · ${d.model} · ${d.cached ? t("do cache", "cached") : usd(d.cost)} · ${dateTime(d.generated_at)} · ${d.note}`));
  } catch (e) {
    body.replaceChildren(el("div", { class: "down" }, String((e as Error).message)));
  }
}

export async function nlSql(question: string): Promise<{ sql: string; explanation: string; invalid: string | null; outside_schema?: { table: string; class: string }[]; cost: number }> {
  return post("/api/ai/sql", { question });
}
