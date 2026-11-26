// SEAR — the terminal's search page: a solid amber search bar, the categories at the left (All Results, Functions,
// Securities, News, Intelligence, Help) and numbered amber results with their kind in cobalt at the right. Results are
// found as you type, on this computer (functions, help) and through the worker (securities, headlines), with no AI call;
// Enter opens the selected or first one. "Intelligence" is the AI answer: a page built for a question from the terminal's
// own data — tables whose rows open a command, functions to use, reference notes, FAQs, headlines — each citing its
// sources (worker: sear.py). Typing a question that ends in "?" on a command line opens SEAR too.
import { api, apiStream, qs } from "../api";
import type { PricesV1 } from "../contracts.gen";
import { hasFullHelp, loadHelp, looksLikeTicker, macroId, register, registry, secLabel } from "../command";
import { curSym, dateTime, num, t } from "../format";
import type { MenuItem } from "../menus";
import { menuAct, numberKeys } from "../screen";
import { fold, rankFunctions, rankSecurities } from "../shell/fuzzy";
import { quoteFor } from "../shell/quotecache";
import { load, save, settings } from "../state";
import type { FnDef, View } from "../types";
import { el, fill, toast } from "../ui";
import { docDialog } from "./docdialog";
import { canView, openDoc } from "./docview";
import { newsPrefs } from "./newsai";
import { openStory } from "./storyreader";
import "./sear.css";

interface Row { cells: string[]; cmd: string; score: number }
interface Item { title: string; tag: string; text: string; cmd: string; meta: { k: string; v: string }[]; kind?: Section["kind"] }
interface Section { kind: "table" | "functions" | "reference" | "faq" | "story"; title: string; fn: string; columns: { label: string; align: string }[]; rows: Row[]; items: Item[]; cites: number[] }
interface Page { q: string; answer: string; sections: Section[]; sources: { n: number; source?: string; asof?: string; what: string }[]; model?: string; cost?: number; note?: string; cached?: boolean; keptAt?: number }

/** Pages built this session, for an hour (as the worker keeps them). */
const pages = new Map<string, { at: number; page: Page }>();
const TTL = 3600_000;
/** Questions whose next render must ask the AI again (More → Search again): the worker's cache is skipped too. */
const refreshNext = new Set<string>();
/** A panel keeps its last page and the question it last asked, so restoring it (app start, reload, a workspace)
 *  shows that page instead of paying for a new AI call. Local only: these keys are not synced. */
const KEPT_KEY = "pbb.sear.pages";   // the last pages, by question and language (any panel, tab, workspace or window)
const ASKED_KEY = "pbb.sear.asked";   // questions already sent to the AI
const KEEP = 15;
/** Questions the user just asked from this screen (Enter, an example, the Search button): fetched even if asked before. */
const fetchNext = new Set<string>();
/** Thumbs-down "Search again": the reason goes with the next call of that question. */
const feedbackNext = new Map<string, string>();
type Kept = { k: string; q: string; at: number; page: Page };
const keptOf = (k: string) => load<Kept[]>(KEPT_KEY, []).find((x) => x.k === k) ?? null;
function keep(k: string, q: string, page: Page) {
  save(KEPT_KEY, [{ k, q, at: Date.now(), page }, ...load<Kept[]>(KEPT_KEY, []).filter((x) => x.k !== k)].slice(0, KEEP));
}
const wasAsked = (k: string) => load<string[]>(ASKED_KEY, []).includes(k);
const markAsked = (k: string) => save(ASKED_KEY, [k, ...load<string[]>(ASKED_KEY, []).filter((x) => x !== k)].slice(0, 100));
const FB_KEY = "pbb.sear.feedback";
type TabKey = "top" | "functions" | "reference" | "faq";

/** The registry as the AI's function catalogue (mnemonic, title, first line of help). */
const catalogue = () => [...registry.values()]
  .filter((d) => !d.name.includes(".") && !/^\(intern/i.test(d.usage) && d.name !== "FUNDO")
  .map((d) => ({ name: d.name, title: t(...d.title), line: t(...d.help).split(/[.;:](\s|$)/)[0].slice(0, 120), sec: !!d.needsSecurity }));

// ------------------------------------------------------------------ results found without the AI

type Cat = "all" | "functions" | "securities" | "news" | "docs" | "ai" | "help";
const CATS: [Cat, string, string][] = [["all", "Todos os resultados", "All Results"], ["functions", "Funções", "Functions"], ["securities", "Ativos", "Securities"], ["news", "Notícias", "News"],
  ["docs", "Documentos", "Documents"], ["ai", "Inteligência", "Intelligence"], ["help", "Ajuda", "Help"]];
/** The kind shown at the right of a result. */
const TAG: Record<Exclude<Cat, "all">, [string, string]> = { functions: ["Função", "Function"], securities: ["Ativo", "Security"], news: ["Notícia", "News"], docs: ["Documento", "Document"],
  ai: ["Inteligência", "Intelligence"], help: ["Ajuda", "Help"] };
interface Hit { cat: Exclude<Cat, "all">; head: (string | HTMLElement)[]; text?: string; meta?: string; run: () => void }
interface Local { fns: FnDef[]; secs: { ticker: string; name?: string | null; line?: string | null; market?: string | null }[]; news: any[]; docs: any[]; help: FnDef[] }
const plainHl = (s: string | null | undefined) => (s ?? "").replace(/[\u0002\u0003]/g, "");
const errOf = (e: unknown) => { const s = String((e as Error)?.message ?? e); const i = s.indexOf(" / "); return i < 0 ? s : t(s.slice(0, i), s.slice(i + 3)); };

const visibleFn = (d: FnDef) => !d.name.includes(".") && !/^\(intern/i.test(d.usage) && d.name !== "FUNDO";
/** Functions for the text typed; several words that match nothing together are ranked word by word (short ones skipped). */
function rankedFns(q: string): FnDef[] {
  const rank = (x: string, limit: number) => rankFunctions(x, registry.values(), { limit, skip: (d) => !visibleFn(d) });
  const whole = rank(q, 24);
  const words = q.split(/\s+/).filter((w) => w.length >= 4);
  if (whole.length || words.length < 2) return whole.map((r) => r.item);
  const best = new Map<FnDef, number>();
  for (const w of words) for (const r of rank(w, 12)) if (r.why !== "letters" && r.why !== "title-letters" && r.why !== "typo") best.set(r.item, (best.get(r.item) ?? 0) + r.score);
  return [...best].sort((a, b) => b[1] - a[1]).slice(0, 12).map(([d]) => d);
}
/** Functions whose help text (not code or title) carries every word typed. */
function helpHits(q: string, skip: Set<string>): FnDef[] {
  const words = fold(q).split(/[^A-Z0-9]+/).filter((w) => w.length >= 3);
  if (!words.length) return [];
  return [...registry.values()].filter((d) => visibleFn(d) && !skip.has(d.name) && (() => { const h = fold(t(...d.help)); return words.every((w) => h.includes(w)); })()).slice(0, 12);
}
/** The sentence of a help text that carries the first word typed. */
function helpLine(d: FnDef, q: string): string {
  const w = fold(q).split(/[^A-Z0-9]+/).find((x) => x.length >= 3) ?? "";
  const ss = t(...d.help).split(/(?<=[.;])\s+/);
  return (ss.find((x) => fold(x).includes(w)) ?? ss[0] ?? "").slice(0, 220);
}

const SVG_NS = "http://www.w3.org/2000/svg";
/** The answer card's price chart: an area under a thin line, the scale at the right, months below (tokens, sear.css). */
function heroChart(pts: { date: string; close: number }[]): SVGSVGElement {
  const W = 460, H = 150, R = 38, B = 14, T = 6;
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  svg.setAttribute("class", "sr-hc");
  svg.setAttribute("aria-hidden", "true");
  const add = (tag: string, a: Record<string, string | number>, text?: string) => {
    const n = document.createElementNS(SVG_NS, tag);
    for (const [k, x] of Object.entries(a)) n.setAttribute(k, String(x));
    if (text != null) n.textContent = text;
    svg.append(n);
    return n;
  };
  const v = pts.map((p) => p.close), lo = Math.min(...v), hi = Math.max(...v), span = hi - lo || 1;
  const x = (i: number) => (i / Math.max(1, pts.length - 1)) * (W - R), y = (p: number) => T + ((hi - p) / span) * (H - T - B);
  const id = `srg${Math.random().toString(36).slice(2, 8)}`;
  const g = add("linearGradient", { id, x1: 0, x2: 0, y1: 0, y2: 1 });
  for (const [o, c] of [["0", "sr-g0"], ["1", "sr-g1"]]) { const st = document.createElementNS(SVG_NS, "stop"); st.setAttribute("offset", o); st.setAttribute("class", c); g.append(st); }
  for (let k = 0; k <= 4; k++) { const p = lo + (span * k) / 4; add("line", { x1: 0, x2: W - R, y1: y(p), y2: y(p), class: "g" }); add("text", { x: W - R + 4, y: y(p) + 3, class: "ax" }, num(p, hi < 10 ? 2 : hi < 1000 ? 1 : 0)); }
  const line = pts.map((p, i) => `${x(i).toFixed(1)},${y(p.close).toFixed(1)}`).join(" ");
  add("polygon", { points: `0,${H - B} ${line} ${(W - R).toFixed(1)},${H - B}`, fill: `url(#${id})` });
  add("polyline", { points: line, class: "ln" });
  let m = "", at = -60;
  pts.forEach((p, i) => {
    const mm = p.date.slice(0, 7);
    if (mm !== m && i > 0 && x(i) >= 14 && x(i) - at > 44) { /* a label centred under x < 14 is clipped at the left edge */ add("text", { x: x(i), y: H - 3, class: "ax", "text-anchor": "middle" }, new Date(`${mm}-15T12:00:00`).toLocaleDateString(t("pt-BR", "en-US"), { month: "short" }).replace(".", "")); at = x(i); }
    m = mm;
  });
  return svg;
}

/** The answer card of a security ("WTI" → its last price, what it is, the functions to go on with and its chart). */
function heroCard(v: View, sec: string): HTMLElement {
  const price = el("span", { class: "sr-hp" }, "—"), name = el("div", { class: "sr-hn" }, secLabel(sec)), kv = el("div", { class: "sr-hkv" }), chart = el("div", { class: "sr-hch" });
  const fnLine = (label: string, fn: string, cmd: string) => el("button", { type: "button", class: "sr-hl", onclick: () => v.run(cmd) }, label, el("span", {}, ` | ${fn} »`));
  const card = el("section", { class: "sr-hero" },
    el("div", { class: "sr-h0" }, el("button", { type: "button", class: "sr-ht", title: "DES", onclick: () => v.run(`${sec} DESC`) }, price, el("span", { class: "sr-hmore" }, " »")), name, kv,
      el("div", { class: "sr-hls" }, fnLine(t("Descrição", "Description"), "DES", `${sec} DESC`), sec.endsWith(".CMD") ? fnLine(t("Curva de commodities", "Commodity Curve Analysis"), "CCRV", `${sec} CCRV`) : null, fnLine(t("Gráfico de linha", "Line Chart"), "GP", `${sec} CHART 1Y`))),
    el("div", { class: "sr-h1" }, el("div", { class: "sr-hh" }, fnLine(t("Ver gráfico", "View Chart"), "GP", `${sec} CHART 1Y`)), chart));
  quoteFor(sec).then((q) => {
    if (v.signal.aborted) return;
    const up = q.chg == null || q.chg === 0 ? "" : q.chg > 0 ? "up" : "down";
    fill(price, q.currency ? `${curSym(q.currency)} ` : "", el("span", { class: up }, `${up === "up" ? "↑" : up === "down" ? "↓" : ""}${num(q.last, q.last != null && Math.abs(q.last) < 10 ? 4 : 2)}`));
    const row = (k: string, x: string | null) => (x ? el("div", {}, el("span", { class: "sr-mk" }, k), el("span", { class: "sr-mv" }, x)) : null);
    fill(kv, row("Ticker", secLabel(sec)), row(t("Variação", "Change"), q.pct == null ? null : `${q.pct > 0 ? "+" : ""}${num(q.pct, 2)}%`), row(t("Fonte", "Source"), q.source));
  }).catch(() => { if (!v.signal.aborted) card.remove(); });
  api<PricesV1>(`/api/prices/${encodeURIComponent(sec)}?${qs({ years: 1 })}`, { signal: v.signal }).then((d) => {
    const pts = d.bars.filter((b) => b.close != null).map((b) => ({ date: b.date, close: b.close as number }));
    if (d.security?.name) name.textContent = String(d.security.name);
    if (pts.length > 5) fill(chart, heroChart(pts));
  }).catch(() => undefined);
  return card;
}

/** Functions offered under a commodity's card, when registered (mnemonic, tail). */
const COMM_FNS: [fn: string, cmd: (root: string, cls: string, sec: string) => string][] = [
  ["CT", (r) => `CT ${r}`], ["CCRV", (r) => `CCRV ${r}`], ["SEAS", (_r, _c, s) => `${s} SEAS`], ["COMM", (_r, c) => `COMM CLS:${c}`]];

/** The answer card of a commodity (references #25, #26): last price in its unit, what it is (generic 1st contract, its
 *  exchange), ticker / expiration / exchange, the links to CT, CCRV and GP, a Line Chart / Fwd. Curve switch (prices of
 *  the year; the listed strip from /api/comm/curve), the Product Catalog of its class (/api/comm/products), the
 *  commodity functions and the headlines found for the query. Everything shown comes from those calls; a call that fails
 *  says so in its own block. */
function commCard(v: View, sec: string, q: string, news: any[]): HTMLElement {
  const price = el("span", { class: "sr-hp" }, "—"), unitEl = el("span", { class: "sr-hu" }), name = el("div", { class: "sr-hn" }, secLabel(sec)), kv = el("div", { class: "sr-hkv" });
  const chart = el("div", { class: "sr-hch" }), foot = el("div", { class: "sr-cfoot" }), modes = el("span", { class: "sr-cmodes" });
  const links = el("div", { class: "sr-hls" }), catalog = el("div", { class: "sr-ccat" }, el("div", { class: "sr-none" }, t("Carregando o catálogo…", "Loading the catalog…")));
  const fns = el("div", { class: "sr-cfns" }), newsEl = el("div", { class: "sr-cnews" });
  let mode: "line" | "curve" = "line", spec: any = null, specErr = "";
  let line: { date: string; close: number }[] | null = null, lineErr = "";
  const fnLine = (label: string, fn: string, cmd: string) => el("button", { type: "button", class: "sr-hl", onclick: () => v.run(cmd) }, label, el("span", {}, ` | ${fn} »`));
  const paintChart = () => {
    const btn = (k: typeof mode, label: string) => el("button", { type: "button", class: `sr-cmode${mode === k ? " on" : ""}`, "aria-pressed": String(mode === k), onclick: () => { mode = k; paintChart(); } }, label);
    fill(modes, btn("line", t("Gráfico de linha", "Line Chart")), btn("curve", t("Curva a termo", "Fwd. Curve")));
    if (mode === "line") {
      fill(chart, line && line.length > 5 ? heroChart(line) : el("div", { class: "sr-none" }, lineErr || (line ? t("Sem histórico para o gráfico.", "No history for the chart.") : t("Carregando…", "Loading…"))));
      fill(foot, line?.length ? `${secLabel(sec)} · ${t("1 ano", "1 year")} · ${line[line.length - 1].date}` : "");
    } else {
      const pts = (spec?.points ?? []).filter((p: any) => p.value != null && p.month).map((p: any) => ({ date: `${p.month}-15`, close: Number(p.value) }));
      fill(chart, pts.length > 1 ? heroChart(pts) : el("div", { class: "sr-none" }, specErr || (spec ? t("Sem contratos cotados na curva.", "No priced contract on the curve.") : t("Carregando…", "Loading…"))));
      fill(foot, spec ? `${t("Contratos listados", "Listed contracts")}: ${pts.length} · ${spec.source ?? "—"} · ${spec.asOf ?? "—"}` : "");
    }
  };
  const card = el("div", { class: "sr-comm" },
    el("section", { class: "sr-hero" },
      el("div", { class: "sr-h0" }, el("button", { type: "button", class: "sr-ht", title: "DES", onclick: () => v.run(`${sec} DESC`) }, price, unitEl, el("span", { class: "sr-hmore" }, " »")), name, kv, links),
      el("div", { class: "sr-h1" }, el("div", { class: "sr-hh" }, fnLine(t("Ver gráfico", "View Chart"), "GP", `${sec} CHART 1Y`), el("span", { class: "sr-gap" }), modes), chart, foot)),
    catalog, fns, newsEl);
  quoteFor(sec).then((x) => {
    if (v.signal.aborted) return;
    const up = x.chg == null || x.chg === 0 ? "" : x.chg > 0 ? "up" : "down";
    fill(price, x.currency ? `${curSym(x.currency)}` : "", el("span", { class: up }, `${up === "up" ? "↑" : up === "down" ? "↓" : ""}${num(x.last, 2)}`));
  }).catch((e) => { if (!v.signal.aborted) fill(price, el("span", { class: "down", title: errOf(e) }, "—")); });
  api<PricesV1>(`/api/prices/${encodeURIComponent(sec)}?${qs({ years: 1 })}`, { signal: v.signal }).then((d) => {
    line = d.bars.filter((b) => b.close != null).map((b) => ({ date: b.date, close: b.close as number }));
    paintChart();
  }).catch((e) => { if (!v.signal.aborted) { line = []; lineErr = errOf(e); paintChart(); } });
  const row = (k: string, x: string | null | undefined) => el("div", {}, el("span", { class: "sr-mk" }, k), el("span", { class: "sr-mv" }, x || "—"));
  api<any>(`/api/comm/curve/${encodeURIComponent(sec)}`, { signal: v.signal, timeoutMs: 60_000 }).then((d) => {
    spec = d;
    const front = (d.points ?? [])[0] ?? (d.contracts ?? [])[0];
    const exp = front?.month ? new Date(`${front.month}-15T12:00:00Z`).toLocaleDateString(t("pt-BR", "en-US"), { month: "short", year: "2-digit", timeZone: "UTC" }).replace(".", "").toUpperCase() : null;
    unitEl.textContent = ` ${d.unit ?? ""}`;
    fill(name, t(`Último preço do 1º vencimento genérico de ${d.pt} (${d.exchange})`, `The Last Price of Generic 1st ${d.en} (${d.exchange})`));
    fill(kv, row("Ticker", `${d.root}1 ${t("Commodity", "Comdty")} · ${secLabel(sec)}`), row(t("Vencimento", "Expiration"), exp ? `${exp}${front?.expiry ? ` (${front.expiry})` : ""}` : null), row(t("Bolsa", "Exchange"), d.exchange));
    fill(links, fnLine(t("Tabela de contratos futuros", "Futures Contract Table"), "CT", `CT ${d.root}`), fnLine(t("Análise da curva", "Commodity Curve Analysis"), "CCRV", `CCRV ${d.root}`),
      fnLine(t("Gráfico de linha", "Line Chart"), "GP", `${sec} CHART 1Y`));
    paintChart();
    void loadCatalog(d.root, d.cls);
    fill(fns, ...COMM_FNS.filter(([fn]) => registry.has(fn)).map(([fn, cmd]) => {
      const def = registry.get(fn)!, c = cmd(d.root, d.cls, sec);
      return el("button", { type: "button", class: "sr-cfn", onclick: () => v.run(c) }, el("span", { class: "sr-code" }, `${c} <GO>`), ` - ${t(...def.title)} `, el("span", { class: "sr-kind" }, t("Função", "Function")),
        el("span", { class: "sr-rx" }, t(...def.help).split(/(?<=[.;])\s/)[0].slice(0, 220)));
    }));
  }).catch((e) => {
    if (v.signal.aborted) return;
    specErr = errOf(e);
    fill(kv, el("div", { class: "down" }, specErr));
    fill(links, fnLine(t("Gráfico de linha", "Line Chart"), "GP", `${sec} CHART 1Y`));
    fill(catalog);
    paintChart();
  });
  async function loadCatalog(root: string, cls: string) {
    try {
      const d = await api<any>("/api/comm/products", { signal: v.signal, timeoutMs: 90_000 });
      const same = (d.items as any[]).filter((p) => p.cls === cls).sort((a, b) => (a.id === root ? -1 : b.id === root ? 1 : (b.oi ?? -1) - (a.oi ?? -1)));
      const shown = same.slice(0, 6);
      fill(catalog, el("div", { class: "sr-csh" }, el("span", {}, t("Catálogo de produtos", "Commodity Product Catalog")), el("span", { class: "sr-pipe" }, " | "),
        el("button", { type: "button", class: "sr-hl", onclick: () => v.run(`COMM CLS:${cls}`) }, el("span", {}, `COMM (${Math.max(0, d.items.length - shown.length)} ${t("mais", "more")}) »`))),
        el("div", { class: "sr-cth" }, t("Produto", "Product")),
        ...shown.map((p) => el("button", { type: "button", class: "sr-cprod", title: [p.contract, p.exchange, p.unit, p.last != null ? `${num(p.last, 2)} · ${p.date ?? ""}` : "", p.source].filter(Boolean).join(" · "),
          onclick: () => v.run(p.sec ? `${p.sec} CHART 1Y` : `COMM Q:${p.id}`) }, t(p.pt, p.en))),
        shown.length ? null : el("div", { class: "sr-none" }, t("Nenhum produto desta classe no catálogo.", "No product of this class in the catalog.")));
    } catch (e) {
      if (!v.signal.aborted) fill(catalog, el("div", { class: "sr-none down" }, `COMM: ${errOf(e)}`));
    }
  }
  const nw = news.slice(0, 4);
  fill(newsEl, el("div", { class: "sr-csh" }, el("span", {}, t("Notícias selecionadas", "Selected News Articles")), el("span", { class: "sr-pipe" }, " | "),
    el("button", { type: "button", class: "sr-hl", onclick: () => v.run(`NSE ${q}`) }, el("span", {}, `${t("Mais", "More")} »`))),
    ...(nw.length ? nw.map((g, i) => el("button", { type: "button", class: "sr-cprod sr-cnw", title: g.publisher ?? "", onclick: () => openStory(v, nw, i, newsPrefs()) },
      el("span", {}, g.title), el("span", { class: "sr-rm" }, g.publisher ?? ""), el("span", { class: "sr-rm" }, g.latest ? dateTime(g.latest) : "")))
      : [el("div", { class: "sr-none" }, t("Nenhuma manchete recente com este termo.", "No recent headline with this term."))]));
  paintChart();
  return card;
}

/** Text with [Tn] tags turned into small source chips. */
function cited(text: string, page: Page): (string | HTMLElement)[] {
  const out: (string | HTMLElement)[] = [];
  let last = 0;
  for (const m of text.matchAll(/\[T(\d+)\]/g)) {
    out.push(text.slice(last, m.index));
    const s = page.sources.find((x) => x.n === Number(m[1]));
    out.push(el("sup", { class: "sr-cite", title: s ? `${s.source ?? "—"} · ${s.asof ?? "—"}\n${s.what}` : "" }, `T${m[1]}`));
    last = (m.index ?? 0) + m[0].length;
  }
  out.push(text.slice(last));
  return out;
}

const bars = (score: number) => el("span", { class: "sr-bars", title: t(`Relevância ${score}/5`, `Relevance ${score}/5`) },
  ...[1, 2, 3, 4, 5].map((i) => el("i", { class: i <= score ? "on" : "", style: { height: `${3 + i * 2}px` } })));

/** Small stroke icon button (thumbs up / down), drawn here so it follows the text colour. */
function thumb(up: boolean, on: boolean, disabled: boolean, run: () => void): HTMLElement {
  const b = el("button", { class: `ibtn${on ? " on" : ""}`, title: up ? t("Útil", "Helpful") : t("Não ajudou", "Not helpful"), "aria-pressed": String(on), disabled, onclick: run });
  b.innerHTML = `<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"><g transform="${up ? "" : "translate(0 16) scale(1 -1)"}"><path d="M5 7.5V14H2.5V7.5H5ZM5 7.5L7.5 2.5C8.6 2.5 9.2 3.3 9 4.5L8.6 6.5H12.6C13.5 6.5 14.1 7.3 13.9 8.1L13 12.6C12.8 13.4 12.2 14 11.4 14H5"/></g></svg>`;
  return b;
}

register({
  name: "SEAR",
  title: ["Pesquisa com IA", "AI search"],
  usage: "SEAR <pergunta>  ·  ou digite uma pergunta terminada em ?",
  help: [
    "Página de pesquisa do terminal: digite no campo âmbar e os resultados aparecem numerados — funções, ativos, notícias e ajuda —, com as categorias à esquerda; Enter (ou as setas e Enter, ou o número) abre. Um ativo exato (WTI, PETR4) mostra o cartão com preço e gráfico. Inteligência: faça uma pergunta e a IA monta uma página de busca para ela, no leiaute do terminal: resposta curta, tabelas com os ativos ou números que respondem (cada linha numerada abre o comando), as funções do terminal para aprofundar, notas de referência, perguntas frequentes e manchetes relacionadas — tudo a partir dos dados do próprio terminal, com as fontes citadas. Digite em qualquer linha de comando uma pergunta terminada em '?' ou 'SEAR <pergunta>'. As últimas 15 páginas ficam guardadas neste computador: reabrir uma delas não faz nova consulta (Mais → Refazer a busca consulta de novo). Requer ANTHROPIC_API_KEY.",
    "The terminal's search page: type in the amber field and numbered results appear — functions, securities, news and help — with the categories at the left; Enter (or arrows and Enter, or the number) opens one. An exact security (WTI, PETR4) shows a card with its price and chart. Intelligence: ask a question and the AI builds a search page for it in the terminal's layout: a short answer, tables of the securities or figures that answer it (each numbered row opens its command), the terminal functions to go further, reference notes, FAQs and related headlines — all from the terminal's own data, with sources cited. Type a question ending in '?' on any command line, or 'SEAR <question>'. The last 15 pages are kept on this computer: reopening one makes no new call (More → Search again asks anew). Needs ANTHROPIC_API_KEY.",
  ],
  async render(v) {
    const q = v.ctx.tails.join(" ").trim();
    let tab: TabKey = "top";
    const key = q.toLowerCase();
    const hit = q ? pages.get(key) : undefined;
    let page: Page | null = hit && Date.now() - hit.at < TTL ? { ...hit.page, cached: true } : null;
    const lk = `${settings.lang}:${key}`;  // kept pages are per question and language
    const kept = q && !page ? keptOf(lk) : null;
    if (kept && !refreshNext.has(key)) page = { ...kept.page, cached: true, keptAt: kept.at };
    const input = el("input", { class: "bb-amber-input sr-q", value: q, spellcheck: "false", "aria-label": t("Pesquisar", "Search"),
      placeholder: t("Pesquise uma função, um ativo, uma notícia — ou faça uma pergunta", "Search a function, a security, a headline — or ask a question") }) as HTMLInputElement;
    const ask = (raw: string) => { const x = raw.trim(); if (x) { fetchNext.add(x.toLowerCase()); v.retail([x]); } };

    // ---- categories at the left, answer card + numbered results + the AI page at the right
    let cat: Cat = "all", local: Local = { fns: [], secs: [], news: [], docs: [], help: [] }, hits: Hit[] = [], sel = -1, run0 = 0;
    /** A category whose call failed says so (worker offline, source error) instead of "no results". */
    let errs: Partial<Record<Exclude<Cat, "all">, string>> = {};
    const catsEl = el("nav", { class: "sr-cats", "aria-label": t("Categorias", "Categories") });
    const heroBox = el("div", { class: "sr-herob" }), hitsBox = el("div", { class: "sr-hits" }), aiBox = el("div", { class: "sr-ai" });
    v.body.replaceChildren(el("div", { class: "sr-wrap" }, catsEl, el("div", { class: "sr-main" }, heroBox, hitsBox, aiBox)));
    const text = () => input.value.trim();
    const isQuestion = (x: string) => /\?$/.test(x) || x.split(/\s+/).length >= 4;
    const fnHit = (d: FnDef): Hit => ({ cat: "functions", head: [el("span", { class: "sr-code" }, `${d.name} <GO>`), ` - ${t(...d.title)}`], text: t(...d.help).split(/[.;](\s|$)/)[0].slice(0, 200), run: () => v.run(d.name) });
    const build = (): Record<Exclude<Cat, "all">, Hit[]> => ({
      functions: local.fns.map(fnHit),
      securities: local.secs.map((x): Hit => ({ cat: "securities", head: [el("span", { class: "sr-code" }, x.ticker), x.name ? ` - ${x.name}` : ""], text: x.line ?? undefined, meta: x.market ?? undefined, run: () => v.run(`${x.ticker} DESC`) })),
      news: local.news.map((g, i): Hit => ({ cat: "news", head: [g.title], meta: g.publisher, run: () => openStory(v, local.news, i, newsPrefs()) })),
      docs: [...local.docs.map((d): Hit => ({ cat: "docs", head: [plainHl(d.title)], text: plainHl(d.snippet).slice(0, 200) || undefined, meta: [String(d.source ?? "").toUpperCase(), d.date ? String(d.date).slice(0, 10) : ""].filter(Boolean).join(" · "),
        run: () => (canView(d.link) ? openDoc(v, { link: d.link, subject: plainHl(d.title), delivered: /^\d{4}-\d{2}-\d{2}$/.test(d.date ?? "") ? d.date : undefined }, () => v.retail(v.ctx.tails))
          : d.link ? void window.open(d.link, "_blank", "noopener") : v.run(`NSE ${text()}`)) })),
        ...(text().length > 2 ? [{ cat: "docs", head: [el("span", { class: "sr-code" }, `DS ${text()}`), t(" - Buscar em documentos (SEC, CVM, bancos centrais)", " - Search documents (SEC, CVM, central banks)")], run: () => v.run(`DS ${text()}`) } as Hit] : [])],
      ai: text().length > 2 ? [{ cat: "ai", head: [t(`Perguntar à IA: “${text()}”`, `Ask the AI: “${text()}”`)], text: t("Monta uma página com os dados do terminal e as fontes (nova consulta à IA).", "Builds a page from the terminal's data, with sources (a new AI call)."), run: () => ask(text()) }] : [],
      help: local.help.map((d): Hit => ({ cat: "help", head: [el("span", { class: "sr-code" }, `HELP ${d.name}`), ` - ${t(...d.title)}`], text: helpLine(d, text()), run: () => v.run(`HELP ${d.name}`) })),
    });
    const paintHits = () => {
      const by = build();
      const order: Exclude<Cat, "all">[] = isQuestion(text()) ? ["ai", "functions", "securities", "news", "docs", "help"] : ["functions", "securities", "news", "docs", "ai", "help"];
      const CAP: Record<Exclude<Cat, "all">, number> = { functions: 6, securities: 6, news: 5, docs: 4, ai: 1, help: 4 };
      hits = cat === "all" ? order.flatMap((c) => by[c].slice(0, CAP[c])) : by[cat];
      sel = Math.min(sel, hits.length - 1);
      const aiN = page ? page.sections.length : 0;
      fill(catsEl, ...CATS.map(([k, pt, en]) => {
        const n = k === "all" ? order.reduce((a, c) => a + by[c].length, 0) : k === "ai" ? aiN : k === "docs" ? local.docs.length : by[k].length;
        return el("button", { type: "button", class: `sr-cat${cat === k ? " on" : ""}`, "aria-current": cat === k ? "true" : undefined, onclick: () => { cat = k; sel = -1; paintHits(); } }, el("span", {}, t(pt, en)), n ? el("span", { class: "sr-cn" }, String(n)) : null);
      }));
      heroBox.hidden = cat !== "all" && cat !== "securities";
      aiBox.hidden = cat !== "all" && cat !== "ai";
      tabsEl.hidden = !page || aiBox.hidden;
      const errLines = (Object.entries(errs) as [Exclude<Cat, "all">, string][]).filter(([c]) => cat === "all" || cat === c)
        .map(([c, e]) => el("div", { class: "sr-none down", role: "alert" }, `${t(...TAG[c])}: ${e} `, el("button", { type: "button", class: "sr-hl", onclick: () => void search() }, t("Tentar de novo", "Retry"))));
      fill(hitsBox, ...errLines, hits.length ? el("div", { class: "sr-top" }, t("Principais resultados", "Top Results")) : text() && cat !== "ai" && !(cat !== "all" && errs[cat]) ? el("div", { class: "sr-none" }, t("Nenhum resultado nesta categoria.", "No results in this category.")) : null,
        ...hits.map((h, i) => el("button", { type: "button", class: `sr-row${i === sel ? " sel" : ""}`, title: `${i + 1} <GO>`, onclick: h.run },
          el("span", { class: "sr-rn" }, `${i + 1})`),
          el("span", { class: "sr-rb" }, el("span", { class: "sr-rt" }, ...h.head), h.text ? el("span", { class: "sr-rx" }, h.text) : null),
          h.meta ? el("span", { class: "sr-rm" }, h.meta) : null, el("span", { class: "sr-kind" }, t(...TAG[h.cat])))));
    };
    /** The security an exact query names ("WTI", "PETR4", "AAPL.US"): it gets the answer card. */
    const heroSec = (x: string): string | null => {
      const up = x.toUpperCase();
      if (/\s/.test(up) || !up) return null;
      return macroId(up) ?? (local.secs.some((r) => r.ticker.toUpperCase() === up) && looksLikeTicker(up) ? up : null);
    };
    let heroFor = "";
    const search = async () => {
      const x = text(), id = ++run0;
      const stale = () => id !== run0 || v.signal.aborted;
      const fns = x ? rankedFns(x) : [];
      local = { ...local, fns, help: x ? helpHits(x, new Set(fns.map((d) => d.name))) : [], ...(x ? {} : { secs: [], news: [], docs: [] }) };
      errs = {};
      paintHits();
      if (!x) { heroFor = ""; heroBox.replaceChildren(); return; }
      const word = x.length <= 40 ? x : x.slice(0, 40);
      await Promise.all([
        isQuestion(x) ? Promise.resolve() : api(`/api/search?${qs({ q: word })}`, { signal: v.signal }).then((d) => {
          if (!stale()) { local.secs = rankSecurities(word, (d.items ?? []).map((r: any) => ({ ticker: String(r.ticker), name: r.name, line: t(r.desc ?? "", r.desc_en ?? r.desc ?? "") || null, market: r.market || null }))).slice(0, 20); paintHits(); }
        }).catch((e) => { if (!stale() && e?.name !== "AbortError") { local.secs = []; errs.securities = errOf(e); paintHits(); } }),
        // the news store keeps 60 days: search all of it (the feed's default is the last 72 h)
        x.length < 3 ? Promise.resolve() : api(`/api/news?${qs({ q: x, limit: 20, hours: 1440 })}`, { signal: v.signal }).then((d) => { if (!stale()) { local.news = d.groups ?? []; paintHits(); } })
          .catch((e) => { if (!stale() && e?.name !== "AbortError") { local.news = []; errs.news = errOf(e); paintHits(); } }),
        // documents of the local index (CVM filings, the SEC alerts and documents opened here): NSE, nothing downloaded
        x.length < 3 ? Promise.resolve() : api(`/api/nse?${qs({ q: x, source: "cvm,sec,doc", limit: 8, personal: 1 })}`, { signal: v.signal }).then((d) => {
          if (!stale()) { local.docs = [...(d.personal?.items ?? []), ...(d.items ?? [])].slice(0, 8); paintHits(); }
        }).catch((e) => { if (!stale() && e?.name !== "AbortError") { local.docs = []; errs.docs = errOf(e); paintHits(); } }),
        hasFullHelp() ? Promise.resolve() : loadHelp().then(() => { if (!stale()) { local.help = helpHits(x, new Set(fns.map((d) => d.name))); paintHits(); } }).catch(() => undefined),
      ]);
      if (stale()) return;
      const hs = heroSec(x);
      if ((hs ?? "") !== heroFor) { heroFor = hs ?? ""; fill(heroBox, hs ? (hs.endsWith(".CMD") ? commCard(v, hs, x, local.news) : heroCard(v, hs)) : null); }
    };
    let deb = 0;
    input.addEventListener("input", () => { sel = -1; clearTimeout(deb); deb = window.setTimeout(() => void search(), 160); });
    v.onDispose(() => clearTimeout(deb));
    input.addEventListener("keydown", (e) => {
      e.stopPropagation();
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        sel = Math.max(-1, Math.min(hits.length - 1, sel + (e.key === "ArrowDown" ? 1 : -1)));
        paintHits();
        hitsBox.querySelector(".sr-row.sel")?.scrollIntoView({ block: "nearest" });
      } else if (e.key === "Enter" && text()) {
        e.preventDefault();
        // the arrow-picked row; a question goes to the AI; anything else opens its first result (the AI when there is none)
        if (sel >= 0 && hits[sel]) hits[sel].run();
        else if (isQuestion(text())) ask(text());
        else void (async () => {
          const x = text();
          clearTimeout(deb);
          const direct = registry.get(x.toUpperCase());
          if (direct && visibleFn(direct)) return v.run(direct.name);
          await search();
          if (text() === x && !v.signal.aborted) { const h = hits.find((y) => y.cat !== "ai"); if (h) h.run(); else ask(x); }
        })();
      }
    });
    const tabsEl = el("div", { class: "tabs sr-tabs", role: "tablist" });
    const fbOf = (): number => { try { return Number(JSON.parse(localStorage.getItem(FB_KEY) || "{}")[q]) || 0; } catch { return 0; } };
    const fb = (up: boolean) => {
      if (!q) return;
      try { const all = JSON.parse(localStorage.getItem(FB_KEY) || "{}"); all[q] = up ? 1 : -1; localStorage.setItem(FB_KEY, JSON.stringify(all)); } catch { /* storage off */ }
      paintTabs();
      if (up) { toast(t("Marcada como útil (guardado neste computador)", "Marked helpful (kept on this computer)")); return; }
      // not helpful: say why and build the page again (a new AI call that reads the reason); the kept page is dropped
      const why = el("textarea", { class: "field dd-in sr-why", rows: "3", maxlength: "300", placeholder: t("O que faltou ou estava errado? (opcional)", "What was missing or wrong? (optional)") }) as HTMLTextAreaElement;
      why.addEventListener("keydown", (e) => e.stopPropagation());
      docDialog(v, t("Resposta não ajudou", "Not helpful"), [why, el("div", { class: "dd-note" }, t("Refazer a busca faz uma nova consulta à IA com o seu comentário.", "Search again makes a new AI call with your comment."))],
        [{ label: t("Refazer a busca", "Search again"), primary: true, run: () => {
          pages.delete(key);
          save(KEPT_KEY, load<Kept[]>(KEPT_KEY, []).filter((x) => x.k !== lk));
          feedbackNext.set(key, why.value.trim() || "not helpful");
          refreshNext.add(key);
          v.retail([q]);
        } }, { label: t("Só marcar", "Just mark it"), run: () => toast(t("Marcada como não útil (guardado neste computador)", "Marked not helpful (kept on this computer)")) }]);
    };
    const more = (): MenuItem[] => [
      { label: t("Refazer a busca (nova consulta à IA)", "Search again (new AI call)"), disabled: !q, run: () => { pages.delete(key); refreshNext.add(key); v.retail([q]); } },
      // The question goes to ASK the way the top bar hands one over (read once by ASK's next render), not re-parsed.
      { label: t("Abrir no ASK (conversa)", "Open in ASK (chat)"), disabled: !q, run: () => {
        try { sessionStorage.setItem("pbb.ask.pending", q); } catch { /* storage blocked: ASK opens without it */ }
        v.run("ASK");
      } },
      { label: t("Copiar a página (texto)", "Copy the page (text)"), disabled: !page, run: () => navigator.clipboard?.writeText(v.body.innerText).then(() => toast(t("Copiado", "Copied"))) },
    ];
    const paintTabs = () => {
      const n = (k: Section["kind"][]) => page ? page.sections.filter((s) => k.includes(s.kind)).reduce((a, s) => a + (s.kind === "table" ? s.rows.length : s.items.length), 0) : 0;
      const tb = (k: TabKey, label: string, count?: number) =>
        el("button", { class: `tab${tab === k ? " on" : ""}`, role: "tab", "aria-selected": String(tab === k), disabled: !page, onclick: () => { tab = k; paintTabs(); paintBody(); } },
          count == null ? label : `${label} (${count})`);
      tabsEl.replaceChildren(
        tb("top", t("Principais resultados", "Top Results")), tb("functions", t("Funções", "Functions"), n(["functions"])),
        tb("reference", t("Referência", "Reference"), n(["reference", "story"])), tb("faq", "FAQ", n(["faq"])),
        menuAct(null, t("Mais", "More"), more), el("span", { class: "sr-gap" }),
        thumb(true, fbOf() === 1, !page, () => fb(true)), thumb(false, fbOf() === -1, !page, () => fb(false)));
    };
    v.tool.replaceChildren(el("div", { class: "fa-head sr-head" },
      el("div", { class: "sr-qbar" }, input,
        el("button", { type: "button", class: "btn sr-go", title: t("Perguntar à IA", "Ask the AI"), onclick: () => ask(input.value) }, t("Perguntar à IA", "Ask AI"))),
      tabsEl));
    tabsEl.hidden = !page;
    paintTabs();
    v.body.addEventListener("keydown", (e) => {
      if (e.key === "PageDown" || e.key === "PageUp") { e.preventDefault(); v.body.scrollBy({ top: (e.key === "PageDown" ? 1 : -1) * v.body.clientHeight * 0.9 }); }
    }, { signal: v.signal });  // the body outlives this render
    // "<n> <GO>": the results carry 1, 2, 3…; the rows of the AI page with a command carry 51, 52… (named in their tooltip).
    let numbered: string[] = [];
    numberKeys(v, (n) => (n > 50 ? (numbered[n - 51] ? (v.run(numbered[n - 51]), true) : false) : hits[n - 1] ? (hits[n - 1].run(), true) : false));

    const paintBody = () => {
      if (!page) return;
      const p = page;
      numbered = [];
      const show = (s: Section) => tab === "top" || (tab === "functions" && s.kind === "functions") || (tab === "reference" && (s.kind === "reference" || s.kind === "story")) || (tab === "faq" && s.kind === "faq");
      const fnLink = (s: Section) => (s.fn ? el("button", { class: "btn ghost sm mn", title: s.fn, onclick: () => v.run(s.fn) }, `${s.fn} »`) : null);
      /** Function rows: the mnemonic part of the title ("PETR4 GARCH — GARCH volatility") goes in .mn. */
      const titleOf = (it: Item): (string | HTMLElement)[] => {
        const i = it.kind === "functions" ? it.title.indexOf(" — ") : -1;
        return i > 0 ? [el("span", { class: "mn" }, it.title.slice(0, i)), it.title.slice(i)] : [it.title];
      };
      const item = (it: Item) => el("div", { class: `sr-item${it.cmd ? " link" : ""}`, onclick: it.cmd ? () => v.run(it.cmd) : undefined, title: it.cmd || undefined },
        el("div", { class: "sr-t" }, ...titleOf(it), it.tag && it.kind !== "functions" ? el("span", { class: "sr-tag" }, ` ${it.tag}`) : null),
        it.text ? el("div", { class: "sr-x" }, ...cited(it.text, p)) : null,
        it.meta.length ? el("div", { class: "sr-meta" }, ...it.meta.flatMap((m) => [el("span", { class: "sr-mk" }, m.k), el("span", { class: "sr-mv" }, m.v)])) : null);
      const section = (s: Section) => {
        if (s.kind === "table") {
          const tbl = el("table", { class: "grid sr-tbl" },
            el("thead", {}, el("tr", {}, el("th", { class: "sr-r", title: t("Relevância", "Relevance") }, t("Rel.", "Rel.")), ...s.columns.map((c) => el("th", { class: c.align === "right" ? "n" : "" }, c.label)))),
            el("tbody", {}, ...s.rows.map((r) => {
              let tip: string | undefined;
              if (r.cmd) { numbered.push(r.cmd); tip = `${r.cmd}  ·  ${t("tecla", "key")} ${50 + numbered.length}`; }
              return el("tr", { class: r.cmd ? "link" : "", title: tip, onclick: r.cmd ? () => v.run(r.cmd) : undefined },
                el("td", { class: "sr-r" }, bars(r.score)),
                ...s.columns.map((c, i) => el("td", { class: c.align === "right" ? "n" : "" }, r.cells[i] ?? "")));
            })));
          return el("section", { class: "sr-sec" }, el("div", { class: "sect sr-sh" }, el("span", {}, s.title), fnLink(s)), tbl);
        }
        const tag = s.kind === "faq" ? "FAQ" : "";
        return el("section", { class: "sr-sec" },
          s.title ? el("div", { class: "sect sr-sh" }, el("span", {}, s.title), fnLink(s)) : null,
          ...s.items.map((it) => item({ ...it, tag: it.tag || tag, kind: s.kind })));
      };
      fill(aiBox, el("div", { class: "sr-page" },
        tab === "top" && p.answer ? el("div", { class: "sr-item sr-ans" }, el("div", { class: "sr-t" }, t("Resposta", "Answer"), el("span", { class: "sr-tag" }, " IA")),
          el("div", { class: "sr-x" }, ...cited(p.answer, p))) : null,
        ...p.sections.filter(show).map(section),
        el("div", { class: "sr-src" },
          p.sources.length ? `${t("Fontes", "Sources")}: ` : "",
          ...p.sources.flatMap((s) => [el("span", { class: "sr-cite", title: s.what }, `T${s.n}`), ` ${s.source ?? "—"} · ${s.asof ?? "—"}   `]),
          el("div", {}, `${p.note ?? ""} ${p.model ?? ""}${p.keptAt ? t(` · página de ${dateTime(new Date(p.keptAt).toISOString())}`, ` · page from ${dateTime(new Date(p.keptAt).toISOString())}`)
            : p.cached ? t(" · guardada", " · cached") : p.cost ? ` · US$ ${p.cost.toFixed(4)}` : ""}`))));
      v.setExport(() => ({ name: `SEAR_${q.slice(0, 30)}`, header: [t("Seção", "Section"), t("Item", "Item"), t("Texto", "Text")],
        rows: p.sections.flatMap((s) => (s.kind === "table" ? s.rows.map((r) => [s.title, r.cells.join(" · "), r.cmd]) : s.items.map((i) => [s.title, i.title, i.text]))) }));
    };

    void search();
    if (!q) {
      fill(aiBox, el("div", { class: "sr-page" }, el("div", { class: "empty sr-empty" },
        t("Digite o que procura; Enter abre o primeiro resultado. Perguntas (terminadas em ?) vão para a IA.", "Type what you are looking for; Enter opens the first result. Questions (ending in ?) go to the AI."),
        el("div", { class: "ex" }, ...[t("quais ações do Ibovespa pagam mais dividendos?", "which Ibovespa stocks pay the most dividends?"),
                                          t("como está a curva de juros hoje?", "how does the yield curve look today?"),
                                          t("qual a margem líquida da Petrobras nos últimos anos?", "what is Petrobras' net margin over the last years?")]
          .map((x) => el("button", { class: "chip", onclick: () => { fetchNext.add(x.toLowerCase()); v.retail([x]); } }, x))))));
      input.focus();
      return;
    }
    if (page) { paintTabs(); paintBody(); paintHits(); return; }
    // Asked before in this panel but no page kept (the call failed or was stopped): ask again only on request.
    const refresh = refreshNext.delete(key);
    const asked = fetchNext.delete(key);
    const feedback = feedbackNext.get(key);
    feedbackNext.delete(key);
    // "SEAR corn" (a word, from the palette or a command line) is a terminal search: the local results, no AI call. The AI
    // answers a question (ending in "?" or several words), the Ask AI button, Enter on the "Ask the AI" row, or Search again.
    if (!refresh && !asked && !isQuestion(q)) {
      fill(aiBox);
      v.status({ source: t("terminal (funções, ativos, notícias, documentos)", "terminal (functions, securities, news, documents)"), base: t("sem IA", "no AI"), badge: "fresh", badgeText: t("local", "local") });
      return;
    }
    // A question restored from a saved panel (app start, workspace, tab) that was asked before but has no kept page
    // (the call failed or was stopped) waits for the user instead of paying again on its own.
    if (!refresh && !asked && wasAsked(lk)) {
      fill(aiBox, el("div", { class: "sr-page" }, el("div", { class: "empty sr-empty" },
        t("Esta pergunta não tem página guardada neste painel.", "This question has no page kept in this panel."),
        el("div", { class: "ex" }, el("button", { class: "chip", onclick: () => { fetchNext.add(key); v.retail([q]); } }, t("Pesquisar (nova consulta à IA)", "Search (new AI call)"))))));
      return;
    }
    markAsked(lk);
    const log = el("div", { class: "sr-log" });
    fill(aiBox, el("div", { class: "sr-page" }, el("div", { class: "sr-wait" }, t("Montando a página para a sua pergunta…", "Building the page for your question…")), log));
    try {
      const body = { q, lang: settings.lang === "en" ? "en" : "pt", functions: catalogue(), ...(refresh ? { refresh: true } : {}), ...(feedback ? { feedback } : {}) };
      for await (const ev of apiStream("/api/ai/sear", body, { signal: v.signal })) {
        if (ev.type === "status") log.append(el("div", {}, ev.n ? el("span", { class: "sr-cite" }, `T${ev.n}`) : null, ` ${ev.text}`));
        else if (ev.type === "page") {
          page = ev as Page;
          pages.set(key, { at: Date.now(), page });
          keep(lk, q, page);
        }
        else if (ev.type === "error") throw Object.assign(new Error(ev.error), { code: (ev as any).code });
      }
      if (!page) throw new Error(t("a IA não devolveu a página", "the AI returned no page"));
      paintTabs();
      paintBody();
      paintHits();
      v.status({ source: `IA · ${page.model ?? ""}`, base: t("dados do terminal", "terminal data"), badge: "manual", badgeText: "IA" });
    } catch (e) {
      if ((e as any)?.name === "AbortError") return;
      if ((e as any)?.code === "consent_required" || (e as any)?.body?.code === "consent_required") {
        // no consent yet: say so (the question is kept; after agreeing, search again)
        const { consentLine } = await import("./ai");
        fill(aiBox, el("div", { class: "sr-page" }, el("div", { class: "empty sr-empty" }, consentLine(),
          el("div", { class: "ex" }, el("button", { class: "chip", onclick: () => { fetchNext.add(key); v.retail([q]); } }, t("Pesquisar de novo", "Search again"))))));
        return;
      }
      fill(aiBox, el("div", { class: "err", role: "alert" }, el("strong", {}, t("Falha na pesquisa", "Search failed")), el("div", {}, (e as Error).message)));
    }
  },
});
