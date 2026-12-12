// MMAP: intraday market map — a two-ring sunburst of the day's return, after the launchpad's
// "Intraday Market: All Securities" component. Sector mode: members of a B3 index (MEMB weights) grouped by
// B3 sector; region mode: the WEI equity indices grouped by region (equal weights, or the members' market value as a model). Inner ring = groups,
// outer ring = members; size = weight, colour = return. Click a group to zoom in, the centre to zoom out,
// a member to load it into the panel's group.
import "./marketmap.css";
import { api, qs } from "../api";
import { register } from "../command";
import { num, pct, t } from "../format";
import { actBtn, head, menuAct, numberKeys, redBar } from "../screen";
import type { View } from "../types";
import { el, loading, showError, table, type Col } from "../ui";

type Mode = "sector" | "region";
interface Member {
  ticker: string; name: string; name_en?: string; weight: number | null; ret: number | null; last: number | null; time: string | null;
  sub: string | null; currency?: string | null; stale?: boolean;
  /** PersonalBB id of an IMAP member (AAPL.US, SAP.DE, 7203.T…; worker geqs.to_id). */
  id?: string | null;
}
interface Group { id: string; name: string; name_en: string; ret: number | null; weight: number; weight_quoted?: number; n: number; n_quoted: number; members: Member[] }
interface Note { pt: string; en: string }
interface Data {
  mode: Mode; index: string | null; index_name: string; groups: Group[];
  total: { ret: number | null; n: number; n_quoted: number; weight: number; weight_quoted?: number };
  /** brapi update stamps (newest / oldest): its own refresh time for closed markets, not a trade time. */
  asof: string | null; asof_min?: string | null; fetched_at: string; portfolio_date: string | null; stale: boolean; source: string;
  notes: Note[]; missing: string[]; errors: string[]; limited: boolean;
  /** Members served from an older cached brapi batch after a failed refresh, and the oldest such fetch time. */
  stale_quotes?: string[]; quotes_cached_at?: string | null;
  /** IMAP indices (US, Europe, Asia-Pacific): TradingView quotes, GICS from Wikipedia (S&P 500 / Nasdaq-100 / DJIA) or
   * the nearest GICS sector of TradingView's own (classification "tv"); index_ret is the published index move. */
  market?: "us" | "world"; region?: Region; index_ret?: number | null; index_last?: number | null;
  weighting?: "cap" | "usdcap" | "price"; classification?: "wiki" | "tv"; gics_fallback?: string[];
}
/** One wedge of the inner ring (group or subsector) or of the outer ring (member). */
interface Item {
  kind: "group" | "sub" | "member"; key: string; label: string; ret: number | null; weight: number;
  n?: number; nq?: number; group?: Group; member?: Member; children?: Item[]; a0?: number; a1?: number;
}

const NS = "http://www.w3.org/2000/svg";
const MODE_TOKENS = new Set(["SECTOR", "SETOR", "REGION", "REGIAO", "REGIÃO"]);
const INDEX_CODES = ["IBOV", "IBXX", "IBXL", "IBRA", "SMLL", "MLCX", "IDIV", "IVBX", "IGCX", "IGCT", "IGNM", "ITAG", "ICO2", "ISEE",
  "IFNC", "IMAT", "INDX", "ICON", "IEEX", "UTIL", "IMOB", "IFIX", "AGFS", "BDRX"];
const TAU = Math.PI * 2;
type ViewMode = "pie" | "heat" | "table";
const VIEW_KEY = "pbb.mmap.view";
/** Index buttons at the left of the toolbar (B3, then TradingView); every other index sits in the "More…" select,
 *  grouped Brasil (B3) / US / Europe / Asia-Pacific. */
const QUICK = ["IBOV", "SMLL"];
const TV_QUICK = ["SPX", "NDX", "DJIA", "SX5E", "NI225"];
/** IMAP indices (worker marketmap_us.INDEXES, same order): code, label, region. */
type Region = "us" | "eu" | "apac";
const TV_INDEXES: { code: string; label: string; region: Region }[] = [
  { code: "SPX", label: "S&P 500", region: "us" }, { code: "NDX", label: "Nasdaq-100", region: "us" },
  { code: "DJIA", label: "DJIA", region: "us" }, { code: "RUT", label: "Russell 2000", region: "us" },
  { code: "SX5E", label: "Euro Stoxx 50", region: "eu" }, { code: "UKX", label: "FTSE 100", region: "eu" },
  { code: "DAX", label: "DAX", region: "eu" }, { code: "PX1", label: "CAC 40", region: "eu" },
  { code: "IBEX", label: "IBEX 35", region: "eu" }, { code: "FTSEMIB", label: "FTSE MIB", region: "eu" },
  { code: "AEX", label: "AEX", region: "eu" }, { code: "SMI", label: "SMI", region: "eu" },
  { code: "OMXS30", label: "OMX Stockholm 30", region: "eu" },
  { code: "NI225", label: "Nikkei 225", region: "apac" }, { code: "HSI", label: "Hang Seng", region: "apac" },
  { code: "CSI300", label: "CSI 300", region: "apac" }, { code: "KOSPI200", label: "KOSPI 200", region: "apac" },
  { code: "NIFTY", label: "Nifty 50", region: "apac" }, { code: "XJO", label: "S&P/ASX 200", region: "apac" },
];
const REGION_LABEL: Record<Region, [string, string]> = { us: ["EUA", "US"], eu: ["Europa", "Europe"], apac: ["Ásia-Pacífico", "Asia-Pacific"] };
/** Canonical code <- accepted tails (a subset of the worker's ALIASES: the codes themselves plus the common names). */
const TV_ALIASES: Record<string, string> = {
  ...Object.fromEntries(TV_INDEXES.map((x) => [x.code, x.code])),
  SP500: "SPX", "S&P500": "SPX", INX: "SPX", DJI: "DJIA", DOW: "DJIA", INDU: "DJIA", NASDAQ100: "NDX", R2000: "RUT", RTY: "RUT",
  STOXX50: "SX5E", FTSE: "UKX", FTSE100: "UKX", CAC: "PX1", CAC40: "PX1", IBEX35: "IBEX", MIB: "FTSEMIB", OMX: "OMXS30",
  NIKKEI: "NI225", N225: "NI225", NKY: "NI225", HANGSENG: "HSI", KOSPI: "KOSPI200", NIFTY50: "NIFTY", ASX200: "XJO",
};
const RAIL_KEY = "pbb.mmap.rail";
/** Region mode: "cap" = each index by its members' market value (model, TradingView), "equal" = one share each. */
const WEIGHTS_KEY = "pbb.mmap.weights";
/** PersonalBB id of an IMAP member: the worker's, else the US form ("BRK.B" -> "BRK-B.US"), as GEQS maps them. */
const tvId = (m: { ticker: string; id?: string | null }) => m.id || `${m.ticker.replace(/\./g, "-")}.US`;

// Fills come from the design tokens: --heat-up / --heat-down mixed into the panel colour, stronger with the size of
// the move (a CSS colour, so the map follows the theme without repainting). Text on top is --on-heat on strong fills.
const FLAT = "var(--bg-hover)", NOQ = "var(--bg-sunken)", PALE = "var(--bg-panel)", RIM = "var(--border-strong)";
const INK_AT = 62; // mix percentage from which the fill is dark/saturated enough for --on-heat text

/** Share (percent) of the heat token in the fill for a return, 28–100 by sqrt of |r| / cap; null = flat or no quote. */
function mix(r: number | null | undefined, cap: number): number | null {
  if (r == null || !Number.isFinite(r) || Math.abs(r) < 5e-5) return null;
  return Math.round(28 + 72 * Math.sqrt(Math.min(1, Math.abs(r) / cap)));
}
function heat(r: number | null | undefined, cap: number): string {
  if (r == null || !Number.isFinite(r)) return NOQ;
  const m = mix(r, cap);
  if (m == null) return FLAT;
  return `color-mix(in srgb, var(${r > 0 ? "--heat-up" : "--heat-down"}) ${m}%, var(--bg-panel))`;
}
/** Text colour for a fill made by heat(). */
function ink(r: number | null | undefined, cap: number): string {
  const m = mix(r, cap);
  return m != null && m >= INK_AT ? "var(--on-heat)" : "var(--text-primary)";
}

interface Rect { x: number; y: number; w: number; h: number }
/** Squarified treemap: lays `items` (value > 0) out inside `box`, largest first, keeping the cells close to square. */
function squarify<T>(items: { v: number; d: T }[], box: Rect): { d: T; r: Rect }[] {
  const xs = items.filter((i) => i.v > 0).sort((a, b) => b.v - a.v);
  const out: { d: T; r: Rect }[] = [];
  const total = xs.reduce((s, i) => s + i.v, 0);
  if (!xs.length || box.w <= 0 || box.h <= 0 || total <= 0) return out;
  const k = (box.w * box.h) / total;
  let { x, y, w, h } = box;
  const worst = (row: number[], side: number) => {
    const s = row.reduce((a, b) => a + b, 0);
    return Math.max((side * side * Math.max(...row)) / (s * s), (s * s) / (side * side * Math.min(...row)));
  };
  let i = 0;
  while (i < xs.length) {
    const side = Math.min(w, h);
    const row = [xs[i].v * k];
    let j = i + 1;
    while (j < xs.length && worst([...row, xs[j].v * k], side) <= worst(row, side)) row.push(xs[j++].v * k);
    const thick = row.reduce((a, b) => a + b, 0) / side;
    let off = 0;
    row.forEach((a, n) => {
      const len = a / thick;
      out.push({ d: xs[i + n].d, r: w >= h ? { x, y: y + off, w: thick, h: len } : { x: x + off, y, w: len, h: thick } });
      off += len;
    });
    if (w >= h) { x += thick; w -= thick; } else { y += thick; h -= thick; }
    i = j;
  }
  return out;
}

const plain = (x: number | null | undefined) => (x == null ? "—" : pct(x, 2)); // the reference prints "0.47%" (no plus)
const signed = (x: number | null | undefined) => (x == null ? "—" : `${x > 0 ? "+" : ""}${pct(x, 2)}`);
const dir = (x: number | null | undefined) => (x == null ? "" : x > 0 ? "up" : x < 0 ? "down" : "");
const hm = (iso?: string | null) =>
  iso ? new Intl.DateTimeFormat(t("pt-BR", "en-US"), { hour: "2-digit", minute: "2-digit", day: "2-digit", month: "2-digit" }).format(new Date(iso)) : "—";
const hhmm = (iso: string) => new Intl.DateTimeFormat(t("pt-BR", "en-US"), { hour: "2-digit", minute: "2-digit" }).format(new Date(iso));
/** "29/10, 06:30–14:47" for the oldest..newest brapi stamps (one time when they agree). */
function span(a?: string | null, b?: string | null): string {
  if (!a || !b) return hm(b ?? a);
  if (hm(a) === hm(b)) return hm(b);
  return new Date(a).toDateString() === new Date(b).toDateString() ? `${hm(a)}–${hhmm(b)}` : `${hm(a)} – ${hm(b)}`;
}
/** Share of the weight that has a quote (the basis of the averages); null without weights. */
const coverage = (w: number, wq: number | undefined) => (w > 0 && wq != null ? wq / w : null);
const PARTIAL = 0.95; // below this quoted share the averages (and the centre figure) are flagged as partial

/** Point at angle a (radians clockwise from 12 o'clock) on radius r. */
const at = (cx: number, cy: number, r: number, a: number): [number, number] => [cx + r * Math.sin(a), cy - r * Math.cos(a)];

function arcPath(cx: number, cy: number, r0: number, r1: number, a0: number, a1: number): string {
  const f = (n: number) => n.toFixed(2);
  if (a1 - a0 >= TAU - 1e-6) {
    const ring = (r: number, sweep: number) => `M${f(cx)},${f(cy - r)} A${f(r)},${f(r)} 0 1 ${sweep} ${f(cx)},${f(cy + r)} A${f(r)},${f(r)} 0 1 ${sweep} ${f(cx)},${f(cy - r)} Z`;
    return ring(r1, 1) + (r0 > 0 ? " " + ring(r0, 0) : "");
  }
  const large = a1 - a0 > Math.PI ? 1 : 0;
  const [x0, y0] = at(cx, cy, r1, a0), [x1, y1] = at(cx, cy, r1, a1), [x2, y2] = at(cx, cy, r0, a1), [x3, y3] = at(cx, cy, r0, a0);
  return `M${f(x0)},${f(y0)} A${f(r1)},${f(r1)} 0 ${large} 1 ${f(x1)},${f(y1)} L${f(x2)},${f(y2)} A${f(r0)},${f(r0)} 0 ${large} 0 ${f(x3)},${f(y3)} Z`;
}

function svgEl<K extends keyof SVGElementTagNameMap>(tag: K, attrs: Record<string, string | number>): SVGElementTagNameMap[K] {
  const e = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, String(v));
  return e;
}

let canvas: CanvasRenderingContext2D | null = null;
function textWidth(s: string, px: number): number {
  canvas ??= document.createElement("canvas").getContext("2d");
  if (!canvas) return s.length * px * 0.6;
  canvas.font = `${px}px ${getComputedStyle(document.body).fontFamily}`;
  return canvas.measureText(s).width;
}

/** Index list for the selector (MEMB's codes; local call, cached for the session). */
let indexList: Promise<{ code: string; name: string }[]> | null = null;
const indexes = () => (indexList ??= api<{ items: { code: string; name: string }[] }>("/api/members").then((d) => d.items).catch(() => { indexList = null; return INDEX_CODES.map((c) => ({ code: c, name: c })); }));

/** Shorter forms of a group name for in-wedge text, longest first ("Consumo não Cíclico" -> "Cons. não Cíclico" -> "Cons. ñ Cícl."). */
function shortNames(s: string): string[] {
  const steps: [RegExp, string][] = [
    [/Petróleo, Gás e Biocombustíveis/, "Petróleo e Gás"], [/Oil, Gas & Biofuels/, "Oil & Gas"],
    [/Tecnologia da Informação|Information Technology/, "TI"], [/Consumo/, "Cons."], [/Consumer/, "Cons."],
    [/Materiais|Basic Materials/, "Mat."], [/Industriais/, "Ind."], [/Utilidade Pública/, "Util. Púb."],
    [/Comunicações|Communications/, "Comun."], [/não Cíclico/, "ñ Cícl."], [/Cíclico|Cyclical/, "Cícl."], [/Non-Cyclical/, "Non-Cycl."],
  ];
  const out: string[] = [];
  let cur = s;
  for (const [re, rep] of steps) {
    const next = cur.replace(re, rep);
    if (next !== cur) out.push((cur = next));
  }
  return out;
}

const memberLabel = (m: Member, mode: Mode) => (mode === "region" ? t(m.name, m.name_en ?? m.name).split(" (")[0] : m.ticker);

// MMAP and IMAP are one map: the same toolbar, indices and Global view; only the index they open on differs.
const MAP_TAILS = [...MODE_TOKENS, ...INDEX_CODES, ...Object.keys(TV_ALIASES)];
const MAP_HELP: [string, string] = [
  'Mapa intradiário em anéis (sunburst) de um índice por setor, ou dos índices mundiais por região. O tamanho é o peso e a cor o retorno do dia (verde = alta, vermelho = baixa, mais intensa quanto maior o movimento; cinza = sem variação, cinza-escuro = sem cotação). Pizza, Heatmap (todos os membros em blocos por setor e faixas por subsetor, área pelo peso) ou Tabela (ordenável); à direita, as maiores altas e baixas. Clique num setor para ampliar (o centro volta), num ativo para carregá-lo no grupo do painel. Índices: Brasil (IBOV, SMLL e os demais da B3 em Outros…: carteira do dia da B3 (MEMB) agrupada pelo setor B3, peso no índice, cotações brapi com atraso; se a brapi falhar num lote, o mapa usa a última cópia em cache e o selo indica cotações em cache/parciais), EUA (S&P 500, Nasdaq-100, DJIA, Russell 2000), Europa (Euro Stoxx 50, FTSE 100, DAX, CAC 40, IBEX 35, FTSE MIB, AEX, SMI, OMXS30) e Ásia-Pacífico (Nikkei 225, Hang Seng, CSI 300, KOSPI 200, Nifty 50, S&P/ASX 200): membros, cotações com atraso e ações pelo TradingView, o índice publicado no centro. Tamanho: S&P 500, Nasdaq-100 e Russell 2000 = valor de mercado ajustado ao free float (último × ações em circulação livre de cada classe); fora dos EUA = valor de mercado em US$ × fração em free float, sem os tetos por ativo; DJIA = peso por preço, como o índice; o Nikkei 225 é ponderado por preço, então ali os pesos diferem dos oficiais. Setor GICS pela tabela do S&P 500 na Wikipédia (S&P 500, Nasdaq-100, DJIA); nos demais, o setor GICS mais próximo do setor do TradingView. Global: os índices de ações do WEI por região, com pesos iguais ou, em Configurações, pelo valor de mercado somado dos membros (modelo). MMAP abre no Ibovespa e IMAP no S&P 500; fora isso são o mesmo mapa. Atualiza a cada 60 s.',
  "Intraday sunburst map of an index by sector, or of the world indices by region. Size is the weight and colour the day's return (green = up, red = down, deeper for bigger moves; grey = unchanged, dark grey = no quote). Pie, Heatmap (every member in sector blocks and sub-sector strips, area by weight) or Table (sortable); on the right, the day's largest gainers and losers. Click a sector to zoom in (the centre zooms out), a member to load it into the panel's group. Indices: Brazil (IBOV, SMLL and the other B3 indices under More…: the B3 portfolio of the day (MEMB) grouped by B3 sector, index weight, delayed brapi quotes; if brapi fails on a batch, the map uses its last cached copy and the badge says cached/partial quotes), US (S&P 500, Nasdaq-100, DJIA, Russell 2000), Europe (Euro Stoxx 50, FTSE 100, DAX, CAC 40, IBEX 35, FTSE MIB, AEX, SMI, OMXS30) and Asia-Pacific (Nikkei 225, Hang Seng, CSI 300, KOSPI 200, Nifty 50, S&P/ASX 200): members, delayed quotes and share counts from TradingView, the published index in the centre. Size: S&P 500, Nasdaq-100 and Russell 2000 = float-adjusted market cap (last × float shares of each class); outside the US = market cap in US$ × float fraction, without per-stock caps; DJIA = price weight, as the index; the Nikkei 225 is price-weighted, so its weights differ from the official ones. GICS sector from Wikipedia's S&P 500 table (S&P 500, Nasdaq-100, DJIA); elsewhere the nearest GICS sector to TradingView's. Global: the WEI equity indices by region, equal-weighted or, in Settings, by the members' summed market value (model). MMAP opens on the Ibovespa and IMAP on the S&P 500; otherwise they are the same map. Refreshes every 60 s.",
];

register({
  name: "MMAP",
  title: ["Mapa intradiário do mercado", "Intraday market map"],
  tails: MAP_TAILS,
  usage: "MMAP [IBOV|SMLL|…|SPX|NDX|DJIA|RUT|SX5E|UKX|DAX|PX1|IBEX|FTSEMIB|AEX|SMI|OMXS30|NI225|HSI|CSI300|KOSPI200|NIFTY|XJO] [SETOR|REGIAO]",
  help: MAP_HELP,
  render: (v: View) => renderMap(v, "IBOV"),
});

register({
  name: "IMAP",
  title: ["Mapa intradiário do mercado (abre no S&P 500)", "Intraday Market Map (opens on the S&P 500)"],
  tails: MAP_TAILS,
  usage: "IMAP [IBOV|SMLL|…|SPX|NDX|DJIA|RUT|SX5E|UKX|DAX|PX1|IBEX|FTSEMIB|AEX|SMI|OMXS30|NI225|HSI|CSI300|KOSPI200|NIFTY|XJO] [SETOR|REGIAO]",
  help: MAP_HELP,
  render: (v: View) => renderMap(v, "SPX"),
});

/** MMAP (home = IBOV) and IMAP (home = SPX): one map; the home index is the one the bare function opens on. */
async function renderMap(v: View, home: string) {
  const tails = v.ctx.tails.map((x) => x.toUpperCase());
  const mode: Mode = tails.some((x) => x.startsWith("REGI")) ? "region" : "sector";
  const tail = tails.find((x) => !MODE_TOKENS.has(x));
  const index = (tail && TV_ALIASES[tail]) ?? tail ?? home;
  /** IMAP indices: TradingView + GICS (Wikipedia or nearest), one ring of sectors at the root, the index move in the centre. */
  const tv = mode === "sector" && TV_INDEXES.some((x) => x.code === index);
  const noRegion = tv;
  const go = (m: Mode, idx: string) => v.retail([...(m === "region" ? ["REGIAO"] : []), ...(idx !== home ? [idx] : [])]);

  // ---- tool row: index buttons at the left; Pie | Heatmap | Table and the member count at the right
  // The tail may be an alias (MMAP IBRX, SMALL…): the worker answers with the canonical code (IBXX, SMLL…), which
  // is what the buttons mark once known, whichever of the two requests comes back first.
  let canon = index;
  let viewMode: ViewMode = "heat";
  try { const s = localStorage.getItem(VIEW_KEY); if (s === "pie" || s === "heat" || s === "table") viewMode = s; } catch { /* storage off */ }
  const idxBox = el("div", { class: "mmap-idx-box" });
  const more = el("select", { class: "field sm mmap-more", title: t("Outros índices (Brasil, EUA, Europa, Ásia-Pacífico)", "Other indices (Brazil, US, Europe, Asia-Pacific)"),
    onchange: () => { if (more.value) go("sector", more.value); } }) as HTMLSelectElement;
  const paintIdx = (list: { code: string; name: string }[]) => {
    const quick = QUICK.filter((c) => list.some((x) => x.code === c));
    const rest = list.filter((x) => !quick.includes(x.code));
    const name = (x: { code: string; name: string }) => (x.name.includes(x.code) ? x.name : x.name.includes("(") ? `${x.code} — ${x.name}` : `${x.name} (${x.code})`);
    const btn = (label: string, on: boolean, title: string, click: () => void) =>
      el("button", { class: `mmap-idx${on ? " on" : ""}`, "aria-pressed": String(on), title, onclick: click }, label);
    const tvBtns = TV_INDEXES.filter((x) => TV_QUICK.includes(x.code)).map((x) => btn(x.label, mode === "sector" && canon === x.code,
      t(`${x.label}: setores GICS (TradingView)`, `${x.label}: GICS sectors (TradingView)`), () => go("sector", x.code)));
    // More…: the other B3 indices first, then the other TradingView ones by region
    const tvRest = (Object.keys(REGION_LABEL) as Region[]).map((r) => [r, TV_INDEXES.filter((x) => x.region === r && !TV_QUICK.includes(x.code))] as const)
      .filter(([, xs]) => xs.length)
      .map(([r, xs]) => el("optgroup", { label: t(...REGION_LABEL[r]) }, ...xs.map((x) => el("option", { value: x.code }, `${x.label} (${x.code})`))));
    idxBox.replaceChildren(
      ...quick.map((c) => btn(c === "IBOV" ? "Ibovespa" : c, mode === "sector" && canon === c, name(list.find((x) => x.code === c)!), () => go("sector", c))),
      ...tvBtns,
      btn("Global", mode === "region", t("Índices de ações do WEI por região (pesos em Configurações)", "WEI equity indices by region (weights in Settings)"), () => go("region", index)));
    more.replaceChildren(el("option", { value: "" }, t("Outros…", "More…")),
      el("optgroup", { label: t("Brasil (B3)", "Brazil (B3)") }, ...rest.map((x) => el("option", { value: x.code }, name(x)))), ...tvRest);
    const inRest = mode === "sector" && (rest.some((x) => x.code === canon) || (tv && !TV_QUICK.includes(canon)));
    more.value = inRest ? canon : "";
    more.classList.toggle("on", inRest);
  };
  let list0: { code: string; name: string }[] = INDEX_CODES.map((c) => ({ code: c, name: c }));
  paintIdx(list0);
  indexes().then((list) => { list0 = list; paintIdx(list0); });
  const markSel = () => paintIdx(list0);
  const count = el("span", { class: "mmap-count" });
  const viewBtn = (m: ViewMode, label: string) => el("button", { class: m === viewMode ? "on" : "", "aria-pressed": String(m === viewMode), "data-view": m,
    "data-mmap-view": m, onclick: () => { if (m === viewMode) return; viewMode = m; try { localStorage.setItem(VIEW_KEY, m); } catch { /* storage off */ } syncView(); redraw(); } }, label);
  const views = el("div", { class: "seg sm mmap-views", role: "group", "aria-label": t("Visualização", "View") },
    viewBtn("pie", t("Pizza", "Pie")), viewBtn("heat", "Heatmap"), viewBtn("table", t("Tabela", "Table")));
  // Crimson bar (94–97), then the amber control line: index buttons, views and the member count.
  v.tool.replaceChildren(head(redBar({
    acts: [
      menuAct(94, t("Visualização", "View"), () => (["pie", "heat", "table"] as ViewMode[]).map((m) => ({ label: m === "pie" ? t("Pizza", "Pie") : m === "heat" ? "Heatmap" : t("Tabela", "Table"), checked: viewMode === m,
        run: () => (views.querySelector(`[data-view="${m}"]`) as HTMLElement | null)?.click() }))),
      ...(noRegion ? [] : [menuAct(95, t("Agrupar por", "Group by"), () => [
        { label: t("Região", "Region"), checked: mode === "region", run: () => go("region", index) }, { label: t("Setor", "Sector"), checked: mode === "sector", run: () => go("sector", index) }])]),
      menuAct(96, t("Configurações", "Settings"), () => [
        { label: t("Maiores altas e baixas ao lado", "Top gainers and losers rail"), checked: !railOff, run: () => setRail(!railOff) },
        ...(mode === "region" ? [
          { label: t("Pesos iguais por índice", "Equal weight per index"), checked: weights === "equal", sep: true, head: t("PESOS (GLOBAL)", "WEIGHTS (GLOBAL)"), run: () => setWeights("equal") },
          { label: t("Valor de mercado dos membros (modelo)", "Members' market value (model)"), checked: weights === "cap", run: () => setWeights("cap") }] : []),
        { label: t("Atualizar agora", "Refresh now"), sep: true, run: () => void paint(false) }]),
      actBtn(97, t("Índices mundiais | WEI", "World indices | WEI"), () => v.run("WEI")),
    ],
    right: [t("Mapa intradiário do mercado", "Intraday Market Map")],
  }), el("div", { class: "fa-line mmap-ctl" }, idxBox, more, el("span", { class: "tb-spacer" }), views, count)));
  numberKeys(v, (n) => {
    const btn = n >= 94 && n <= 97 ? v.tool.querySelector<HTMLElement>(`.fa-bar [data-n="${n}"]`) : null;
    if (!btn) return false;
    setTimeout(() => btn.click());
    return true;
  });

  // ---- body skeleton (built once; repainted on data, zoom, view and resize)
  const crumbs = el("span", { class: "mmap-crumbs" });
  const titleEl = el("div", { class: "mmap-l2" });
  const svg = document.createElementNS(NS, "svg");
  svg.setAttribute("class", "mmap-svg");
  const layer = el("div", { class: "mmap-layer" });
  const tip = el("div", { class: "mmap-tip", role: "tooltip" });
  tip.hidden = true;
  const chart = el("div", { class: "mmap-chart" }, svg, layer);
  const heatBox = el("div", { class: "mmap-heat" });
  const tblBox = el("div", { class: "mmap-tbl" });
  const stage = el("div", { class: "mmap-stage" }, chart, heatBox, tblBox, tip);
  const side = el("div", { class: "mmap-side" });
  const sideList = el("div", { class: "mmap-sidelist" });
  let railOff = false;
  try { railOff = localStorage.getItem(RAIL_KEY) === "off"; } catch { /* storage off */ }
  let weights: "equal" | "cap" = "equal";
  try { weights = localStorage.getItem(WEIGHTS_KEY) === "cap" ? "cap" : "equal"; } catch { /* storage off */ }
  const setWeights = (w: "equal" | "cap") => {
    if (w === weights) return;
    weights = w;
    try { localStorage.setItem(WEIGHTS_KEY, w); } catch { /* storage off */ }
    void paint(true);
  };
  const railBtn = el("button", { class: "mmap-railbtn", type: "button" }, t("Ocultar ›", "Hide ›"));
  const showBtn = el("button", { class: "mmap-railshow", type: "button", title: t("Mostrar maiores altas e baixas", "Show top gainers and losers") }, "‹");
  const setRail = (off: boolean) => {
    railOff = off;
    try { localStorage.setItem(RAIL_KEY, off ? "off" : "on"); } catch { /* storage off */ }
    syncView();
    redraw();
  };
  railBtn.addEventListener("click", () => setRail(true));
  showBtn.addEventListener("click", () => setRail(false));
  side.append(sideList, el("div", { class: "mmap-railfoot" }, railBtn));
  const radio = (m: Mode, label: string) => el("button", { class: m === mode ? "on" : "", "aria-pressed": String(mode === m),
    onclick: () => { if (m !== mode) go(m, index); } }, label);
  const info = el("span", { class: "mmap-info", tabindex: "0" }, "ⓘ");
  const legend = el("div", { class: "mmap-legend" });
  const foot = el("div", { class: "mmap-foot" },
    el("span", { class: "mmap-gb" }, el("span", {}, t("Agrupar por", "Group by")),
      el("div", { class: "seg sm", role: "group", "aria-label": t("Agrupar por", "Group by") }, radio("region", t("Região", "Region")), radio("sector", t("Setor", "Sector")))),
    legend);
  const suggest = (fn: string, text: string, cmd: string) => el("button", { type: "button", title: text, onclick: () => v.run(cmd) }, el("b", {}, fn), el("span", {}, text));
  const root = el("div", { class: "mmap" }, el("div", { class: "mmap-head" }, crumbs, titleEl),
    el("div", { class: "mmap-main" }, stage, side, showBtn), foot,
    el("div", { class: "bb-suggested-bar", role: "navigation", "aria-label": t("Funções sugeridas", "Suggested functions") }, el("span", { class: "lbl" }, t("Funções sugeridas", "Suggested Functions")),
      suggest("WEI", t("Índices de ações mundiais", "World equity indices"), "WEI"), suggest("MOST", t("Maiores oscilações", "Most active securities"), "MOST"), suggest("RRG", t("Rotação de setores", "Sector rotation"), "RRG")));
  const syncView = () => {
    for (const b of views.children) { const on = (b as HTMLElement).dataset.view === viewMode; b.classList.toggle("on", on); b.setAttribute("aria-pressed", String(on)); }
    chart.hidden = viewMode !== "pie";
    heatBox.hidden = viewMode !== "heat";
    tblBox.hidden = viewMode !== "table";
    side.hidden = viewMode === "table" || railOff;
    showBtn.hidden = viewMode === "table" || !railOff;
    (foot.querySelector(".mmap-gb") as HTMLElement).hidden = noRegion;
  };
  syncView();

  let data: Data | null = null;
  let zoom: string | null = null;
  const cap = mode === "region" ? 0.02 : 0.03;
  const capTxt = `${num(cap * 100, 0)}%`;
  const low = el("span", {});
  const high = el("span", {});
  const noData = el("span", {});
  legend.replaceChildren(
    low,
    el("span", { class: "mmap-scale", style: { background: `linear-gradient(to right, ${heat(-cap, cap)}, ${heat(-cap / 4, cap)}, ${heat(-1e-4, cap)} 49%, ${FLAT} 49%, ${FLAT} 51%, ${heat(1e-4, cap)} 51%, ${heat(cap / 4, cap)}, ${heat(cap, cap)})` } }),
    high, el("span", { class: "mmap-noq" }), noData, info);

  const act = (m: Member) => {
    if (tv) return v.link(tvId(m));
    if (mode === "sector") return v.link(m.ticker);
    if (m.ticker.startsWith("^")) v.run(`${m.ticker} TRA 1Y`);
  };

  const memberItem = (m: Member): Item => ({ kind: "member", key: m.ticker, label: memberLabel(m, mode), ret: m.ret, weight: m.weight ?? 0, member: m });
  const groupName = (g: Group) => t(g.name, g.name_en);
  const rootName = () => (data && mode === "sector" ? (tv || data.index_name.length <= 12 ? data.index_name : data.index ?? data.index_name) : "Global");

  /** Rings for the current zoom: [inner items (with children), twoRings, centre label, centre return, focused group]. */
  const view = (d: Data): { ring: Item[]; two: boolean; centre: string; ret: number | null; g: Group | null } => {
    const g = zoom ? d.groups.find((x) => x.id === zoom) ?? null : null;
    if (!g) {
      zoom = null;
      if (tv) return {
        ring: d.groups.map((x): Item => ({ kind: "group", key: x.id, label: groupName(x), ret: x.ret, weight: x.weight, n: x.n, nq: x.n_quoted, group: x })),
        two: false, centre: rootName(), ret: d.index_ret ?? d.total.ret, g: null,
      };
      return {
        ring: d.groups.map((x) => ({ kind: "group", key: x.id, label: groupName(x), ret: x.ret, weight: x.weight, n: x.n, nq: x.n_quoted, group: x,
                                     children: x.members.map(memberItem) })),
        two: true, centre: `${rootName()} ${mode === "sector" ? t("por setor", "by sector") : t("por região", "by region")}`, ret: d.total.ret, g: null,
      };
    }
    const subs = new Map<string, Member[]>();
    for (const m of g.members) {
      const k = m.sub ?? g.name;
      subs.set(k, [...(subs.get(k) ?? []), m]);
    }
    if (mode === "sector" && subs.size > 1) {
      const ring: Item[] = [...subs.entries()].map(([k, ms]): Item => {
        const w = ms.reduce((s, m) => s + (m.weight ?? 0), 0);
        const q = ms.filter((m) => m.ret != null && (m.weight ?? 0) > 0);
        const qw = q.reduce((s, m) => s + (m.weight ?? 0), 0);
        return { kind: "sub", key: k, label: k, weight: w, n: ms.length, nq: q.length, group: g,
                 ret: qw > 0 ? q.reduce((s, m) => s + (m.weight ?? 0) * (m.ret ?? 0), 0) / qw : null, children: ms.map(memberItem) };
      }).sort((a, b) => b.weight - a.weight);
      return { ring, two: true, centre: groupName(g), ret: g.ret, g };
    }
    return { ring: g.members.map(memberItem), two: false, centre: groupName(g), ret: g.ret, g };
  };

  const showTip = (e: MouseEvent, it: Item) => {
    const d = data!;
    const lines: (HTMLElement | null)[] = [];
    if (it.kind === "member") {
      const m = it.member!;
      lines.push(el("b", {}, mode === "sector" ? `${m.ticker} · ${m.name}` : `${t(m.name, m.name_en ?? m.name)} (${m.ticker})`));
      const g = d.groups.find((x) => x.members.includes(m));
      if (mode === "sector" && g) lines.push(el("div", {}, `${groupName(g)}${m.sub && m.sub !== g.name ? ` › ${m.sub}` : ""}`));
      lines.push(el("div", {}, `${mode === "sector" ? t("Peso no índice", "Index weight") : t("Peso (igual)", "Weight (equal)")}: ${m.weight == null ? "—" : pct(m.weight, 2)}`));
      lines.push(el("div", {}, `${t("Retorno do dia", "Day return")}: `, el("span", { class: dir(m.ret) }, m.ret == null ? t("sem cotação", "no quote") : signed(m.ret))));
      if (m.last != null) lines.push(el("div", {}, `${t("Último", "Last")}: ${num(m.last, 2)}${m.currency ? ` ${m.currency}` : ""}`));
      // brapi's stamp is its own refresh time (a closed Nikkei shows the last update, not its close), so say so
      if (m.time) lines.push(el("div", { class: "mmap-hint" }, `${t("atualizado brapi", "brapi updated")} ${hm(m.time)}`));
      if (m.stale) lines.push(el("div", { class: "mmap-stale" }, t("cotação antiga do cache (falha na brapi)", "old cached quote (brapi failed)")));
      lines.push(el("div", { class: "mmap-hint" }, mode === "sector" ? t("clique = carregar no grupo", "click = load into group")
        : m.ticker.startsWith("^") ? t("clique = TRA", "click = TRA") : ""));
    } else {
      lines.push(el("b", {}, it.label));
      const miss = (it.n ?? 0) - (it.nq ?? 0);
      lines.push(el("div", {}, `${it.n} ${mode === "sector" ? t("ativos", "securities") : t("índices", "indices")}${miss ? t(` (${miss} sem cotação)`, ` (${miss} without quote)`) : ""}`));
      lines.push(el("div", {}, `${mode === "sector" ? t("Peso no índice", "Index weight") : t("Peso (igual por índice)", "Weight (equal per index)")}: ${pct(it.weight, 2)}`));
      lines.push(el("div", {}, `${mode === "sector" ? t("Retorno (média pelo peso)", "Return (weight-averaged)") : t("Retorno (média simples)", "Return (simple average)")}: `,
        el("span", { class: dir(it.ret) }, signed(it.ret))));
      if (it.kind === "group") lines.push(el("div", { class: "mmap-hint" }, t("clique = ampliar", "click = zoom in")));
    }
    tip.replaceChildren(...lines.filter((x): x is HTMLElement => x !== null));
    tip.hidden = false;
    moveTip(e);
  };
  const moveTip = (e: MouseEvent) => {
    const b = stage.getBoundingClientRect();
    const x = e.clientX - b.left, y = e.clientY - b.top;
    const w = tip.offsetWidth, h = tip.offsetHeight;
    tip.style.left = `${Math.max(2, x + 14 + w > b.width ? x - w - 10 : x + 14)}px`;
    tip.style.top = `${Math.max(2, Math.min(b.height - h - 2, y + 12))}px`;
  };
  const hideTip = () => { tip.hidden = true; };

  /** Breadcrumb, title line and member count of the current zoom (shared by the three views). */
  const header = (d: Data, vw: ReturnType<typeof view>, mem: number) => {
    const crumb = (label: string, onclick?: () => void) => el("span", { class: `mmap-crumb${onclick ? " link" : ""}`, onclick }, label);
    const sep = () => el("span", { class: "mmap-sep" }, ">");
    const parts: HTMLElement[] = [];
    if (noRegion) parts.push(crumb(rootName(), vw.g ? () => { zoom = null; redraw(); } : undefined));
    else if (mode === "sector") parts.push(crumb("Global", () => go("region", index)), sep(), crumb(rootName(), vw.g ? () => { zoom = null; redraw(); } : undefined));
    else parts.push(crumb("Global", vw.g ? () => { zoom = null; redraw(); } : undefined));
    if (vw.g) parts.push(sep(), crumb(groupName(vw.g)));
    crumbs.replaceChildren(...parts);
    count.textContent = `${mem} ${tv ? t("membros", "members") : mode === "sector" ? t("ativos", "Securities") : t("índices", "Indices")}`;
    const name = mode === "sector" ? d.index_name : "";
    titleEl.textContent = vw.g
      ? (mode === "sector"
        ? (vw.two ? t(`${groupName(vw.g)}: retorno intradiário por subsetor`, `${groupName(vw.g)} Intraday Return by Subsector`)
               : t(`${groupName(vw.g)}: retorno intradiário por ativo`, `${groupName(vw.g)} Intraday Return by Security`))
        : t(`${groupName(vw.g)}: retorno intradiário por índice`, `${groupName(vw.g)} Intraday Return by Index`))
      : tv ? (d.classification === "tv" ? t(`Retorno intradiário do ${name} por setor (≈ GICS)`, `${name} Intraday Return by Sector (≈ GICS)`)
        : t(`Retorno intradiário do ${name} por setor GICS`, `${name} Intraday Return by GICS Sector`))
      : (mode === "sector" ? t(`Retorno intradiário do ${name} por setor B3`, `${name} Intraday Return by B3 Sector`)
        : t("Retorno intradiário dos índices de ações por região", "Global Equity Indices Intraday Return by Region"));

  };

  const drawPie = () => {
    const d = data;
    if (!d || !chart.isConnected) return;
    const W = chart.clientWidth, H = chart.clientHeight;
    svg.replaceChildren();
    layer.replaceChildren();
    hideTip();
    if (W < 80 || H < 80) return;
    svg.setAttribute("width", String(W));
    svg.setAttribute("height", String(H));
    svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
    const gutter = Math.max(72, Math.min(180, W * 0.2));
    // the US sector ring leaves room above and below for the outside labels and their leader lines, as in the reference
    const R = Math.max(36, Math.min(H / 2 - (tv && !zoom ? Math.max(8, H * 0.07) : 8), (W - 2 * gutter) / 2));
    const usRoot = tv && !zoom;
    const cx = W / 2, cy = H / 2, r0 = R * (usRoot ? 0.42 : 0.31), r1 = R * 0.655;
    const fs = Math.max(10.5, Math.min(13, R / 11));
    const vw = view(d);
    const { ring, two } = vw;
    header(d, vw, vw.g ? vw.g.n : d.total.n);

    // angles: inner items by weight, children inside their parent's span
    const tot = ring.reduce((s, x) => s + x.weight, 0) || 1;
    let a = 0;
    for (const it of ring) {
      it.a0 = a;
      it.a1 = a = a + (TAU * it.weight) / tot;
      let b = it.a0;
      for (const c of it.children ?? []) {
        c.a0 = b;
        c.a1 = b = b + (it.weight > 0 ? ((it.a1 - it.a0) * c.weight) / it.weight : 0);
      }
    }

    const wedge = (it: Item, rin: number, rout: number, cls: string) => {
      if ((it.a1 ?? 0) - (it.a0 ?? 0) <= 1e-6) return;
      const p = svgEl("path", { d: arcPath(cx, cy, rin, rout, it.a0!, it.a1!), fill: heat(it.ret, cap), class: `mmap-wedge ${cls}`, "fill-rule": "evenodd" });
      p.addEventListener("mouseenter", (e) => showTip(e, it));
      p.addEventListener("mousemove", moveTip);
      p.addEventListener("mouseleave", hideTip);
      p.addEventListener("click", () => {
        if (it.kind === "group") { zoom = it.key; redraw(); }
        else if (it.kind === "member") act(it.member!);
      });
      svg.append(p);
    };
    const outerA = two ? r1 : R;
    for (const it of ring) wedge(it, r0, outerA, it.kind === "member" ? "m" : "g");
    if (two) for (const it of ring) for (const c of it.children ?? []) wedge(c, r1, R, "m");
    // pale group dividers through both rings, as in the reference
    if (ring.filter((x) => x.weight > 0).length > 1 && ring[0].kind !== "member") {
      for (const it of ring) {
        const [x0, y0] = at(cx, cy, r0, it.a0!), [x1, y1] = at(cx, cy, R, it.a0!);
        svg.append(svgEl("line", { x1: x0, y1: y0, x2: x1, y2: y1, class: "mmap-div", stroke: PALE }));
      }
    }
    if (!usRoot) svg.append(svgEl("circle", { cx, cy, r: R + 3, fill: "none", stroke: RIM, "stroke-width": 1.4, class: "mmap-rim" }));
    const centre = svgEl("circle", { cx, cy, r: r0, fill: usRoot ? "var(--bg-sunken)" : heat(vw.ret, cap), stroke: PALE, "stroke-width": 1.8, class: `mmap-centre${vw.g ? " back" : ""}` });
    centre.addEventListener("click", () => { if (zoom) { zoom = null; redraw(); } });
    if (vw.g) {
      const ti = svgEl("title", {});
      ti.textContent = t("Clique para voltar", "Click to go back");
      centre.append(ti);
    }
    svg.append(centre);

    // centre text (HTML so it wraps like the reference: "Global by / region (•) / 0.47%")
    const cfs = Math.max(10, Math.min(13, r0 / 3.4));
    // a word wider than the disc ("Biocombustíveis" in a quarter panel) switches to the short form instead of breaking mid-word
    const wordsFit = (s: string) => s.split(/\s+/).every((w) => textWidth(w, cfs) <= r0 * 1.6 - 6);
    const ctext = [vw.centre, ...shortNames(vw.centre)].find(wordsFit) ?? vw.centre;
    // a centre figure averaged over only part of the weight (brapi failures, missing quotes) says how much
    const cov = vw.g ? coverage(vw.g.weight, vw.g.weight_quoted) : coverage(d.total.weight, d.total.weight_quoted);
    const covTxt = vw.ret != null && cov != null && cov < PARTIAL ? `${pct(cov, 0)} ${t("do peso cotado", "of weight quoted")}` : "";
    const box = { left: `${cx - r0 * 0.86}px`, top: `${cy - r0 * 0.86}px`, width: `${r0 * 1.72}px`, height: `${r0 * 1.72}px` };
    if (usRoot) {
      // the index itself, as in the reference: name, then its published move in the up/down colour
      const ufs = Math.max(11, Math.min(15, r0 / 4.2));
      layer.append(el("div", { class: "mmap-ctext mmap-cidx", style: { ...box, fontSize: `${ufs}px` } },
        el("span", {}, ctext), el("span", { class: `mmap-cret ${dir(vw.ret)}`, style: { fontSize: `${(ufs * 1.35).toFixed(1)}px` } }, signed(vw.ret)),
        covTxt ? el("span", { class: "mmap-cov" }, covTxt) : null));
    } else layer.append(el("div", { class: "mmap-ctext", style: { ...box, fontSize: `${cfs}px`, color: ink(vw.ret, cap) } },
      el("span", {}, `${ctext} (•)`), el("span", {}, (tv ? signed : plain)(vw.ret)), covTxt ? el("span", { class: "mmap-cov" }, covTxt) : null));

    // outside labels for the inner ring (largest first; dropped where they would collide)
    interface L { it: Item; side: 1 | -1; div: HTMLElement; h: number; w: number; want: number; top: number; am: number }
    const ext = (y0: number, y1: number) => {
      const rr = R + 7;
      const dy = y0 <= cy && y1 >= cy ? 0 : Math.min(Math.abs(y0 - cy), Math.abs(y1 - cy));
      return dy >= rr ? 0 : Math.sqrt(rr * rr - dy * dy);
    };
    const labelled = new Set<Item>();
    const cands: L[] = [];
    for (const it of ring) {
      const share = it.weight / tot;
      if (share < 0.008 || ring.length > 40) continue;
      const am = (it.a0! + it.a1!) / 2;
      const side: 1 | -1 = Math.sin(am) >= 0 ? 1 : -1;
      const [, ay] = at(cx, cy, R + 7, am);
      const div = tv
        ? el("div", { class: "mmap-lbl", style: { fontSize: `${fs}px`, visibility: "hidden" } },
          el("span", { class: "mmap-ln" }, it.label, " ", el("span", { class: `mmap-lri ${dir(it.ret)}` }, signed(it.ret))))
        : el("div", { class: "mmap-lbl", style: { fontSize: `${fs}px`, visibility: "hidden" } },
          el("span", { class: "mmap-ln" }, it.kind === "group" ? `${it.label} (•)` : it.label),
          el("span", { class: `mmap-lr ${dir(it.ret)}` }, plain(it.ret)));
      const free = Math.max(64, W / 2 - ext(ay - 20, ay + 20) - 12);
      div.style.maxWidth = `${free}px`;
      layer.append(div);
      const h = div.offsetHeight, w = div.offsetWidth;
      cands.push({ it, side, div, h, w, am, want: ay - h * (0.5 + 0.5 * Math.cos(am)), top: 0 });
    }
    const maxShift = Math.max(40, R * 0.55);
    const fit = (items: L[]): L[] => {
      let keep = items.slice();
      while (keep.length) {
        const s = keep.slice().sort((p, q) => p.want - q.want);
        let y = 2;
        for (const l of s) { l.top = Math.max(l.want, y); y = l.top + l.h + 3; }
        let lim = H - 2;
        for (let i = s.length - 1; i >= 0; i--) { if (s[i].top + s[i].h > lim) s[i].top = lim - s[i].h; lim = s[i].top - 3; }
        if (s.every((l) => l.top >= 2 && Math.abs(l.top - l.want) <= maxShift)) return s;
        const worst = keep.reduce((p, q) => (q.it.weight < p.it.weight ? q : p));
        keep = keep.filter((l) => l !== worst);
      }
      return [];
    };
    const shown = [...fit(cands.filter((l) => l.side === 1)), ...fit(cands.filter((l) => l.side === -1))];
    for (const l of cands) {
      if (!shown.includes(l)) { l.div.remove(); continue; }
      const e = ext(l.top, l.top + l.h);
      const avail = l.side === 1 ? W - (cx + e + 6) - 4 : cx - e - 6 - 4;
      if (l.w > avail) l.div.style.maxWidth = `${Math.max(48, avail)}px`;
      const w = Math.min(l.div.offsetWidth, Math.max(48, avail));
      l.div.style.left = `${l.side === 1 ? cx + e + 6 : cx - e - 6 - w}px`;
      l.div.style.top = `${l.top}px`;
      l.div.style.visibility = "";
      if (usRoot) {
        // leader line: wedge rim -> the label's near edge, at the height of its first line
        const left = parseFloat(l.div.style.left), lw = l.div.offsetWidth;
        const ax = l.side === 1 ? left - 3 : left + lw + 3, ay = l.top + fs * 0.65;
        const [rx, ry] = at(cx, cy, R + 2, l.am);
        svg.append(svgEl("polyline", { points: `${rx.toFixed(1)},${ry.toFixed(1)} ${(rx + l.side * 6).toFixed(1)},${ay.toFixed(1)} ${ax.toFixed(1)},${ay.toFixed(1)}`, class: "mmap-lead" }));
      }
      labelled.add(l.it);
      l.div.addEventListener("mouseenter", (ev) => showTip(ev, l.it));
      l.div.addEventListener("mousemove", moveTip);
      l.div.addEventListener("mouseleave", hideTip);
      l.div.addEventListener("click", () => {
        if (l.it.kind === "group") { zoom = l.it.key; redraw(); }
        else if (l.it.kind === "member") act(l.it.member!);
      });
      if (l.it.kind === "sub") l.div.style.cursor = "default";
    }

    // in-wedge text: members (ticker) and unlabelled groups, horizontal when it fits, else radial
    const mfs = Math.max(9.5, Math.min(11.5, R / 15));
    const inside = (it: Item, rin: number, rout: number, texts: string[], px: number) => {
      const span = it.a1! - it.a0!;
      if (span <= 0) return;
      const am = (it.a0! + it.a1!) / 2, th = rout - rin, rm = (rin + rout) / 2;
      const arcIn = (rin + th * 0.3) * span, arcMid = rm * span;
      const c = Math.abs(Math.cos(am)), s = Math.abs(Math.sin(am));
      const [x, y] = at(cx, cy, rm, am);
      for (const text of texts) {
        const tw = textWidth(text, px), hgt = px + 1;
        let rot: number | null = null;
        if (span < Math.PI && (tw / 2) * c + (hgt / 2) * s <= arcIn / 2 - 2 && (tw / 2) * s + (hgt / 2) * c <= th / 2 - 2) rot = 0;
        else if (tw <= th - 8 && hgt <= arcMid - 3) {
          const deg = (am * 180) / Math.PI;
          rot = am <= Math.PI ? deg - 90 : deg + 90;
        } else if (span >= TAU - 1e-6 && tw <= th - 8) rot = 0;
        if (rot === null) continue;
        const tx = svgEl("text", { x, y, class: "mmap-wt", fill: ink(it.ret, cap), "font-size": px, "text-anchor": "middle", "dominant-baseline": "central",
                                   transform: rot ? `rotate(${rot.toFixed(1)} ${x.toFixed(1)} ${y.toFixed(1)})` : "" });
        tx.textContent = text;
        svg.append(tx);
        return;
      }
    };
    for (const it of ring) {
      if (labelled.has(it)) continue; // already named outside, with its return
      if (it.kind === "member") inside(it, r0, outerA, [it.label], mfs);
      else inside(it, r0, outerA, [it.label, ...shortNames(it.label)], mfs);
    }
    if (two) for (const it of ring) for (const c of it.children ?? []) inside(c, r1, R, [c.label], mfs);
  };

  // ---- heatmap: a treemap of group blocks (header with the caps name and the coloured return), sub-industry strips
  // and member tiles, areas by weight, fills from the heat tokens
  /** The group in focus (zoom) alone, or all of them. */
  const shown = (d: Data): Group[] => {
    const g = zoom ? d.groups.find((x) => x.id === zoom) ?? null : null;
    if (!g) zoom = null;
    return g ? [g] : d.groups;
  };
  const weightOf = (ms: Member[]) => ms.reduce((s, m) => s + Math.max(0, m.weight ?? 0), 0);
  const meanRet = (ms: Member[]) => {
    const q = ms.filter((m) => m.ret != null && (m.weight ?? 0) > 0);
    const qw = weightOf(q);
    return qw > 0 ? q.reduce((s, m) => s + (m.weight ?? 0) * (m.ret ?? 0), 0) / qw : null;
  };
  const hook = (n: HTMLElement, it: Item, click?: () => void) => {
    n.addEventListener("mouseenter", (e) => showTip(e, it));
    n.addEventListener("mousemove", moveTip);
    n.addEventListener("mouseleave", hideTip);
    if (click) {
      n.addEventListener("click", click);
      n.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); click(); } });
    }
  };

  type Listed = { stock: string; sector?: string; subsector?: string; subType?: string; market_cap?: number };
  const listed = new Map<string, Listed>();
  const metrics = new Map<string, Record<string, number | null>>();
  const held = new Set<string>();
  const select = (label: string, values: [string, string][]) =>
    el("select", { class: "field sm", "aria-label": label }, ...values.map(([value, text]) => el("option", { value }, text)));
  const subtype = select(t("Tipo", "Type"), [["", t("Todos os tipos", "All types")], ["stock", t("Ações", "Stocks")],
    ["unit", "Units"], ["bdr", "BDR"], ["etf", "ETF"], ["fii", "FII"]]);
  const sector = select(t("Setor", "Sector"), [["", t("Todos os setores", "All sectors")]]);
  const subsector = select(t("Subsetor", "Subsector"), [["", t("Todos os subsetores", "All subsectors")]]);
  const color = select(t("Cor", "Color"), [["", t("Retorno do dia", "Day return")], ["trailingPE", "P/L"], ["dividendYield", "DY"],
    ["returnOnEquity", "ROE"], ["enterpriseToEbitda", "EV/EBITDA"], ["fiftyTwoWeekChange", t("Variação 12m", "12m change")]]);
  const size = select(t("Tamanho", "Size"), [["", t("Peso no índice", "Index weight")], ["cap", t("Valor de mercado", "Market cap")]]);
  const portfolio = el("input", { type: "checkbox" });
  const note = el("span", { class: "note", "aria-live": "polite" });
  const controls = el("div", { hidden: true }, el("div", { class: "chips" }, subtype, sector, subsector, color, size,
    el("label", {}, portfolio, t("Carteira", "Portfolio")), note));
  function updateOptions(field: HTMLSelectElement, key: "sector" | "subsector", rows: Listed[]) {
    const options = [...new Set(rows.map((r) => r[key]).filter((x): x is string => !!x))].sort();
    field.replaceChildren(field.options[0], ...options.map((value) => el("option", { value }, value)));
  }
  let universeLoaded = false;
  let screenLoaded: Promise<void> | undefined;
  if (!tv && mode === "sector") {
    const toggle = el("button", { class: "chip", type: "button", "aria-expanded": "false", onclick: async () => {
      controls.hidden = !controls.hidden;
      toggle.setAttribute("aria-expanded", String(!controls.hidden));
      if (!controls.hidden) {
        v.tool.querySelector<HTMLButtonElement>('[data-mmap-view="heat"]')?.click();
        if (!universeLoaded) {
          universeLoaded = true;
          try {
            const d = await api("/api/brapi/tickers?limit=2000", { signal: v.signal });
            for (const row of d.rows as Listed[]) listed.set(row.stock, row);
            const rows = [...listed.values()];
            updateOptions(sector, "sector", rows);
            updateOptions(subsector, "subsector", rows);
            note.textContent = d.source;
          } catch {
            universeLoaded = false;
            note.textContent = t("Cadastro brapi indisponível.", "brapi ticker list unavailable.");
          }
        }
      }
      redraw();
    } }, t("Métricas e filtros (brapi)", "Metrics and filters (brapi)"));
    v.tool.append(toggle, controls);
  }
  sector.addEventListener("change", () => {
    updateOptions(subsector, "subsector", [...listed.values()].filter((r) => !sector.value || r.sector === sector.value));
  });
  for (const field of [sector, subsector, subtype, size]) field.addEventListener("change", () => redraw());
  color.addEventListener("change", async () => {
    if (color.value) {
      try {
        screenLoaded ??= (async () => {
          for (let page = 1; page <= 20; page++) {
            const d = await api("/api/stocks/screener?" + qs({ page, limit: 100 }), { signal: v.signal });
            for (const row of d.results) metrics.set(row.symbol, row.metrics ?? {});
            if (!d.pagination?.hasMore || data?.groups.every((g) => g.members.every((m) => metrics.has(m.ticker)))) break;
          }
        })();
        note.textContent = t("Carregando screener brapi...", "Loading brapi screener...");
        await screenLoaded;
        note.textContent = t("brapi | Cor por valor relativo: vermelho = menor, verde = maior", "brapi | Relative color: red = lower, green = higher");
      } catch {
        screenLoaded = undefined;
        color.value = "";
        note.textContent = t("Screener brapi indisponível.", "brapi screener unavailable.");
      }
    }
    redraw();
  });
  portfolio.addEventListener("change", async () => {
    if (portfolio.checked && !held.size) {
      try {
        const d = await api("/api/ledger", { signal: v.signal });
        const positions = new Map<string, number>();
        for (const p of d.positions) positions.set(p.ticker, (positions.get(p.ticker) ?? 0) + p.qty);
        for (const [ticker, qty] of positions) if (qty > 1e-9) held.add(ticker);
        if (!held.size) note.textContent = t("Carteira sem posições abertas.", "No open positions.");
      } catch {
        portfolio.checked = false;
        note.textContent = t("Carteira indisponível.", "Portfolio unavailable.");
      }
    }
    redraw();
  });
  const heatGroups = (d: Data) => {
    if (controls.hidden) return shown(d);
    const groups = shown(d).map((group) => ({
      ...group, members: group.members.filter((m) => {
        const row = listed.get(m.ticker);
        return (!subtype.value || row?.subType === subtype.value) && (!sector.value || row?.sector === sector.value)
          && (!subsector.value || row?.subsector === subsector.value);
      }).map((m) => size.value ? { ...m, weight: listed.get(m.ticker)?.market_cap ?? 0 } : m),
    }));
    return groups.filter((g) => g.members.length);
  };

  const drawHeat = () => {
    const d = data;
    if (!d || !heatBox.isConnected) return;
    const W = heatBox.clientWidth, H = heatBox.clientHeight;
    heatBox.replaceChildren();
    hideTip();
    const vw = view(d);
    const groups = heatGroups(d);
    header(d, vw, groups.reduce((n, g) => n + g.members.length, 0));
    if (W < 60 || H < 60) return;
    const abs = (cls: string, r: Rect, ...kids: (HTMLElement | null)[]) => {
      const n = el("div", { class: cls }, ...kids.filter((k): k is HTMLElement => k !== null));
      n.style.cssText = `left:${r.x.toFixed(1)}px;top:${r.y.toFixed(1)}px;width:${Math.max(0, r.w).toFixed(1)}px;height:${Math.max(0, r.h).toFixed(1)}px`;
      return n;
    };
    const strip = (cls: string, r: Rect, label: string, ret: number | null) =>
      abs(cls, r, el("span", { class: "mmap-hn" }, label), el("span", { class: `mmap-hr ${dir(ret)}` }, plain(ret)));
    const frag = document.createDocumentFragment();
    const metric = controls.hidden ? "" : color.value;
    const metricValue = (m: Member) => metrics.get(m.ticker)?.[metric] ?? null;
    const values = [...new Set(groups.flatMap((g) => g.members.map(metricValue)).filter((x): x is number => x != null))].sort((a, b) => a - b);
    const ranks = new Map(values.map((x, i) => [x, values.length > 1 ? cap * (2 * i / (values.length - 1) - 1) : 0]));
    const blocks = squarify(groups.map((g) => ({ v: weightOf(g.members), d: g })), { x: 0, y: 0, w: W, h: H });
    for (const { d: g, r } of blocks) {
      const hh = r.w > 56 && r.h > 34 ? 20 : 0;
      const inner: Rect = { x: r.x, y: r.y + hh, w: r.w, h: r.h - hh };
      if (hh) {
        const gh = strip("mmap-sh", { x: r.x, y: r.y, w: r.w, h: hh }, groupName(g), g.ret);
        const git: Item = { kind: "group", key: g.id, label: groupName(g), ret: g.ret, weight: g.weight, n: g.n, nq: g.n_quoted, group: g };
        hook(gh, git, vw.g ? undefined : () => { zoom = g.id; redraw(); });
        if (!vw.g) { gh.classList.add("link"); gh.setAttribute("role", "button"); gh.tabIndex = 0; }
        frag.append(gh);
      }
      const subs = new Map<string, Member[]>();
      for (const m of g.members) if ((m.weight ?? 0) > 0) subs.set(m.sub ?? g.name, [...(subs.get(m.sub ?? g.name) ?? []), m]);
      const split = mode === "sector" && subs.size > 1 && inner.w > 70 && inner.h > 50;
      const cells = split
        ? squarify([...subs.entries()].map(([k, ms]) => ({ v: weightOf(ms), d: { k: k as string | null, ms } })), inner)
        : [{ d: { k: null as string | null, ms: g.members.filter((m) => (m.weight ?? 0) > 0) }, r: inner }];
      for (const { d: sub, r: cr } of cells) {
        const sh = split && cr.w > 50 && cr.h > 30 ? 16 : 0;
        if (sh && sub.k) {
          const ret = meanRet(sub.ms);
          const sn = strip("mmap-ssh", { x: cr.x, y: cr.y, w: cr.w, h: sh }, sub.k, ret);
          hook(sn, { kind: "sub", key: sub.k, label: sub.k, ret, weight: weightOf(sub.ms), n: sub.ms.length, nq: sub.ms.filter((m) => m.ret != null).length, group: g });
          frag.append(sn);
        }
        const area: Rect = { x: cr.x, y: cr.y + sh, w: cr.w, h: cr.h - sh };
        for (const { d: m, r: tr } of squarify(sub.ms.map((x) => ({ v: x.weight ?? 0, d: x })), area)) {
          const inPortfolio = !controls.hidden && portfolio.checked && held.has(m.ticker);
          const label = memberLabel(m, mode) + (inPortfolio ? " *" : "");
          const value = metricValue(m);
          const display = !metric ? signed(m.ret) : value == null ? "\u2014" :
            ["trailingPE", "enterpriseToEbitda"].includes(metric) ? num(value, 2) + "x" : pct(value, 2);
          const tint = metric ? ranks.get(value ?? NaN) ?? null : m.ret;
          const base = Math.min(tr.w / Math.max(3, label.length * 0.64), tr.h * 0.4, 22);
          const kids: HTMLElement[] = [];
          if (tr.w >= 24 && tr.h >= 14 && base >= 8) {
            kids.push(el("b", { style: { fontSize: `${base.toFixed(1)}px` } }, label));
            if (tr.h >= base * 2.3 && tr.w >= 38) kids.push(el("span", { class: "mmap-tp", style: { fontSize: `${Math.max(8, base * 0.62).toFixed(1)}px` } }, display));
          }
          const tile = abs("mmap-tile", tr, ...kids);
          tile.style.background = heat(tint, cap);
          tile.style.color = ink(tint, cap);
          if (inPortfolio) tile.style.boxShadow = "inset 0 0 0 2px var(--text-primary)";
          if (metric) tile.title = color.selectedOptions[0].text + " " + display;
          tile.setAttribute("role", "button");
          tile.tabIndex = 0;
          tile.setAttribute("aria-label", `${label} ${display}`);
          hook(tile, memberItem(m), () => act(m));
          frag.append(tile);
        }
      }
    }
    heatBox.append(blocks.length ? frag : el("div", { class: "empty" }, t("Sem ativos com estes filtros e pesos.", "No members with these filters and weights.")));
  };

  // ---- table: every member of the map (or of the focused group), sortable
  const drawTable = () => {
    const d = data;
    if (!d) return;
    const vw = view(d);
    header(d, vw, vw.g ? vw.g.n : d.total.n);
    const rows = shown(d).flatMap((g) => g.members.map((m) => ({ ...m, group: groupName(g), subgroup: m.sub ?? "", nm: t(m.name, m.name_en ?? m.name) })));
    const cols: Col<any>[] = [
      { key: "ticker", label: mode === "sector" ? "Ticker" : t("Código", "Code") },
      { key: "nm", label: t("Nome", "Name") },
      { key: "group", label: mode === "sector" ? t("Setor", "Sector") : t("Região", "Region") },
      ...(mode === "sector" ? [{ key: "subgroup", label: t("Subsetor", "Subsector") } as Col<any>] : []),
      { key: "weight", label: t("Peso", "Weight"), num: true, fmt: (x) => (x == null ? "—" : pct(x, 2)) },
      { key: "last", label: t("Último", "Last"), num: true, fmt: (x) => (x == null ? "—" : num(x, 2)) },
      { key: "ret", label: t("Retorno do dia", "Day return"), num: true, heat: true, fmt: (x) => (x == null ? "—" : signed(x)) },
    ];
    tblBox.replaceChildren(table(rows, cols, { sortable: true, fit: false, onRow: (r) => act(r as Member), sec: (r) => (tv ? tvId(r as Member) : mode === "sector" ? r.ticker : null) }));
  };

  // ---- side list: the day's top gainers and losers (of the focused group when zoomed)
  const drawSide = () => {
    const d = data;
    if (!d) return;
    const ms = shown(d).flatMap((g) => g.members).filter((m) => m.ret != null);
    const up = ms.filter((m) => (m.ret ?? 0) > 0).sort((a, b) => (b.ret ?? 0) - (a.ret ?? 0)).slice(0, tv ? 5 : 10);
    const dn = ms.filter((m) => (m.ret ?? 0) < 0).sort((a, b) => (a.ret ?? 0) - (b.ret ?? 0)).slice(0, tv ? 5 : 10);
    const list = (title: string, arr: Member[]) => el("section", { class: "mmap-lst" }, el("div", { class: "sect" }, title),
      ...(arr.length ? arr.map((m) => el("div", { class: "mmap-row", role: "button", tabindex: "0", title: `${memberLabel(m, mode)} · ${t(m.name, m.name_en ?? m.name)}`,
        onclick: () => act(m), onkeydown: (e: KeyboardEvent) => { if (e.key === "Enter") { e.preventDefault(); act(m); } } },
        el("b", {}, memberLabel(m, mode)), el("span", { class: "mmap-rn" }, t(m.name, m.name_en ?? m.name)),
        el("span", { class: `mmap-rr ${dir(m.ret)}` }, signed(m.ret)))) : [el("div", { class: "mmap-none" }, "—")]));
    sideList.replaceChildren(list(t("MAIORES ALTAS", "TOP GAINERS"), up), list(t("MAIORES BAIXAS", "TOP LOSERS"), dn));
  };

  /** Repaints the active view; a resize leaves the table (its sort order) and the side list alone. */
  const redraw = (resize = false) => {
    if (!data) return;
    const metric = viewMode === "heat" && !controls.hidden && color.value;
    low.textContent = metric ? t("Menor", "Lower") : `−${capTxt}`;
    high.textContent = metric ? t("Maior", "Higher") : `+${capTxt}`;
    noData.textContent = metric ? t("Sem indicador", "No metric") : t("sem cotação", "no quote");
    if (viewMode === "pie") drawPie();
    else if (viewMode === "heat") drawHeat();
    else if (!resize || !tblBox.firstChild) drawTable();
    if (!resize && viewMode !== "table") drawSide();
  };

  const paint = async (first: boolean) => {
    if (first) loading(v, tv ? "TradingView" : mode === "sector" ? "B3 + brapi" : "brapi");
    try {
      const d: Data = await api(`/api/mmap?${qs({ mode, index: mode === "sector" ? index : undefined, weights: mode === "region" && weights === "cap" ? "cap" : undefined })}`, { signal: v.signal });
      data = d;
      if (!d.groups.length) {
        v.body.replaceChildren(el("div", { class: "empty" }, t("Sem dados para o mapa — verifique o token brapi em SOURCES", "No data for the map — check the brapi token in SOURCES")));
        return;
      }
      if (first || !root.isConnected) v.body.replaceChildren(root);
      info.title = d.notes.map((x) => t(x.pt, x.en)).join("\n") + (d.errors.length ? `\n${t("Falhas", "Failures")}: ${d.errors.join("; ")}` : "");
      v.subtitle(mode === "sector" ? d.index_name : t("Índices de ações mundiais", "World equity indices"));
      if (mode === "sector" && d.index) { canon = d.index; markSel(); }
      redraw();
      const miss = d.total.n - d.total.n_quoted;
      const cov = coverage(d.total.weight, d.total.weight_quoted);
      const nStale = d.stale_quotes?.length ?? 0;
      // brapi errors, quotes from an old cached batch or a thin quoted share: the averages are partial, so no green badge
      const partial = d.errors.length > 0 || nStale > 0 || (cov != null && cov < PARTIAL);
      v.status({
        source: d.source, ingested: d.fetched_at,
        base: tv ? [
          d.weighting === "price" ? t("tamanho = peso por preço (como o índice)", "size = price weight (as the index)")
            : d.weighting === "usdcap" ? t("tamanho = valor de mercado em US$ × free float", "size = US$ market cap × float")
            : t("tamanho = valor de mercado free float", "size = float-adjusted market cap"),
          `TradingView ${hm(d.asof)} (${d.market === "us" ? t("atraso ~15 min", "~15 min delay") : t("com atraso", "delayed")})`,
          d.classification === "tv" ? t("setor ≈ GICS (TradingView)", "sector ≈ GICS (TradingView)") : "",
          miss ? t(`${miss} sem cotação`, `${miss} without quote`) : "",
          nStale ? t(`cache de ${hm(d.quotes_cached_at)}`, `cached at ${hm(d.quotes_cached_at)}`) : "",
          d.gics_fallback?.length ? t(`${d.gics_fallback.length} sem GICS (ⓘ)`, `${d.gics_fallback.length} without GICS (ⓘ)`) : "",
          d.errors.length ? t(`${d.errors.length} falha(s) (ⓘ)`, `${d.errors.length} failure(s) (ⓘ)`) : "",
        ].filter(Boolean).join(" · ") : [
          mode === "sector" ? t("tamanho = peso no índice (proxy de valor de mercado free float)", "size = index weight (free-float market-cap proxy)")
            : (d as any).region_weights === "cap" ? t("modelo: tamanho = valor de mercado dos membros (TradingView, US$)", "model: size = members' market value (TradingView, US$)")
            : t("pesos iguais (Configurações → pesos)", "equal weights (Settings → weights)"),
          `${t("atualizado brapi", "brapi updated")} ${span(d.asof_min, d.asof)}`,
          miss ? t(`${miss} sem cotação`, `${miss} without quote`) : "",
          cov != null && cov < 0.995 ? `${t("peso cotado", "quoted weight")} ${pct(cov, 0)}` : "",
          nStale ? t(`${nStale} do cache de ${hm(d.quotes_cached_at)}`, `${nStale} from the ${hm(d.quotes_cached_at)} cache`) : "",
          d.errors.length ? t(`${d.errors.length} falha(s) na brapi (ⓘ)`, `${d.errors.length} brapi failure(s) (ⓘ)`) : "",
          d.portfolio_date ? `${t("carteira", "portfolio")} ${d.portfolio_date.split("-").reverse().join("/")}` : "",
        ].filter(Boolean).join(" · "),
        badge: d.stale || partial ? "stale" : "fresh",
        badgeText: d.stale ? t("carteira desatualizada", "stale portfolio")
          : nStale ? t("cotações em cache", "cached quotes") : partial ? t("cotações parciais", "partial quotes") : "60 s",
      });
      v.setExport(() => ({
        name: `mmap_${mode}_${d.index ?? "global"}`,
        header: [t("Grupo", "Group"), "Ticker", t("Nome", "Name"), t("Subgrupo", "Subgroup"), t("Peso", "Weight"), t("Retorno do dia", "Day return"),
          t("Atualizado brapi", "brapi updated"), t("Cache antigo", "Old cache")],
        rows: d.groups.flatMap((g) => g.members.map((m) => [groupName(g), m.ticker, t(m.name, m.name_en ?? m.name), m.sub ?? "", m.weight, m.ret,
          m.time, m.stale ? t("sim", "yes") : ""])),
      }));
    } catch (e) {
      if (first) showError(v, e);
    }
  };

  let raf = 0;
  const ro = new ResizeObserver(() => {
    cancelAnimationFrame(raf);
    raf = requestAnimationFrame(() => redraw(true));
  });
  ro.observe(stage);
  await paint(true);
  v.every(60_000, () => paint(false));
  v.onDispose(() => { ro.disconnect(); cancelAnimationFrame(raf); });
}
