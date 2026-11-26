// SDRV — SDR derivatives volumes (reference: the terminal's SDRV): red bar 97) Export 98) Settings, folder tabs 1) Credit
// 2) Rates 3) FX 4) Trades, sub-tabs 11)…, the instrument table (Total first, 21)…), Historical Volumes and 41) AVAT Chart.
//
// Source: DTCC Data Repository public price dissemination (CFTC / SEC), reduced by the worker (sdr.py) to a local base.
// Nothing downloads by itself: the user loads sessions (or turns on "load when the panel opens"); a job reports progress.
// Volumes are what was publicly reported: capped ("+") notionals count at the cap, so a volume with them is a lower bound.
import { api, ApiError, post, qs } from "../api";
import { register, registry } from "../command";
import { big, date, dateTime, num, pct, signClass, srcText, t } from "../format";
import { openMenu, type MenuItem } from "../menus";
import { actBtn, boxHead, menuAct, numberKeys, pickField, redBar } from "../screen";
import { load, save } from "../state";
import type { ExportData, View } from "../types";
import { downloadCsv, el, fill, sourceBadge, toast } from "../ui";
import { chartDialog } from "./charttools";
import { folderTabs, suggestedBar, type Suggestion } from "./frd";
import { svgBox } from "./macrokit";
import {
  ASSETS, DEFAULT_SETTINGS, NO_FILTERS, SUBS, dailySeries, fromTails, hours, megabytes, missingSessions, query, slicePeriod, slotSeries, slotTotal, sortRows, ticks, zoomRange,
  type Asset, type Filters, type Obs, type Period, type Pt, type Settings, type Slot, type SortKey, type Tri,
} from "./sdrv-core";
import "./sdrv.css";

type L = readonly [pt: string, en: string];
const tl = (x: L) => t(x[0], x[1]);
const ASSET_NAMES: Record<Asset, L> = { credit: ["Crédito", "Credit"], rates: ["Juros", "Rates"], fx: ["Câmbio", "FX"] };
const SUB_NAMES: Record<string, L> = {
  swaps: ["Swaps", "Swaps"], mortgage: ["Hipotecas", "Mortgage"], single: ["Nome único", "Single Name"], options: ["Opções", "Options"], other: ["Outros", "Other"],
  ois: ["OIS", "OIS"], inflation: ["Inflação", "Inflation"], basis: ["Base / X-ccy", "Basis / X-ccy"], fra: ["FRA", "FRA"], forwards: ["Termo / NDF", "Forwards / NDF"],
};
const subName = (asset: Asset, sub: string): string =>
  (asset === "credit" && sub === "options" ? t("Opções e tranches", "Options / Tranches") : asset === "rates" && sub === "options" ? t("Swaptions / caps", "Swaptions / Caps")
    : asset === "fx" && sub === "swaps" ? t("Swaps / NDS", "Swaps / NDS") : tl(SUB_NAMES[sub]));
const nameHead = (asset: Asset, sub: string) => (asset === "fx" ? t("Par", "Pair") : asset === "rates" ? t("Índice / curva", "Index / Curve")
  : sub === "single" ? t("Entidade de referência", "Reference Entity") : sub === "swaps" || sub === "mortgage" ? t("Índice Markit", "Markit Index") : t("Instrumento", "Instrument"));
const VENUES: [string, L][] = [["all", ["Todos", "All"]], ["on", ["Em plataforma", "On facility"]], ["sef", ["SEF", "SEF"]], ["mtf", ["MTF / OTF", "MTF / OTF"]], ["off", ["Fora de plataforma", "Off facility"]],
  ["other", ["Outras plataformas", "Other platforms"]]];
const PERIODS: [Period, L][] = [["TD", ["TD", "TD"]], ["PD", ["PD", "PD"]], ["1W", ["1S", "1W"]], ["1M", ["1M", "1M"]], ["3M", ["3M", "3M"]], ["CUSTOM", ["Datas", "Custom"]]];
const KEY = "pbb.sdrv", NOTES = "pbb.sdrv.notes";
const POLL = 1500, AUTO_EVERY = 10 * 60_000;

interface Saved { asset?: Asset; subs?: Partial<Record<Asset, string>>; filters?: Partial<Record<string, Filters>>; period?: Period; from?: string; to?: string; norm?: boolean; cumul?: boolean; avat?: "row" | "hour"; set?: Partial<Settings>; sort?: SortKey }
interface Note { k: string; x: string; y: number; text: string }

register({
  name: "SDRV",
  title: ["Volumes de derivativos SDR", "SDR Derivatives Volumes"],
  usage: "SDRV [CREDIT|RATES|FX] [SWAPS|OIS|FORWARDS|OPTIONS…] [TAPE]",
  tails: ["CREDIT", "RATES", "FX", "SWAPS", "MORTGAGE", "SINGLE", "OPTIONS", "OTHER", "OIS", "INFLATION", "BASIS", "FRA", "FORWARDS", "TAPE"],
  examples: ["SDRV CREDIT", "SDRV RATES OIS", "SDRV FX FORWARDS"],
  help: ["Volumes de derivativos de balcão divulgados publicamente pelo repositório da DTCC (CFTC e SEC): crédito (índices CDX/iTraxx, CMBX, nomes únicos, opções), juros (swaps, OIS, inflação, base, swaptions) e câmbio (NDF, opções), com negócios, participação, AVAT (volume até o horário contra a média das sessões anteriores), histórico, local de execução e a lista de negócios. Nada é baixado sozinho: carregue as sessões em Carregar (≈5 MB por sessão para as três classes) ou ligue a carga automática em Ajustes. Nocionais com teto (\"+\") contam pelo teto: o volume é um mínimo. Termos e swaps de câmbio com entrega não são de divulgação obrigatória nos EUA, por isso câmbio é sobretudo NDF e opções.",
    "Volumes of OTC derivatives publicly disseminated by DTCC's data repository (CFTC and SEC): credit (CDX/iTraxx indices, CMBX, single names, options), rates (swaps, OIS, inflation, basis, swaptions) and FX (NDFs, options), with trades, share, AVAT (volume up to the time of day against the mean of the previous sessions), history, execution venue and the trade tape. Nothing downloads by itself: load sessions with Load (≈5 MB per session for the three classes) or turn on automatic loading in Settings. Capped notionals (\"+\") count at the cap: the volume is a lower bound. Deliverable FX forwards and swaps are exempt from US public reporting, so FX is mostly NDFs and options."],
  render(v) {
    return renderVolumes(v);
  },
});

const saved = (): Saved => load<Saved>(KEY, {});
const keep = (patch: Partial<Saved>) => save(KEY, { ...saved(), ...patch });
const mbs = (bytes: number) => { const x = Number(megabytes(bytes)); return num(x, x < 10 ? 1 : 0); };
/** The instrument and session a row's trades are opened with (the panel is shown again with the TAPE tail). */
let handoff: { name: string; day: string } | null = null;
const mm = (x: number | null | undefined, dp = 0) => (x == null ? "—" : num(x / 1e6, dp));

// ------------------------------------------------------------------ a small SVG chart with Track / Annotate / Zoom

interface Ctx { add: ReturnType<typeof svgBox>["add"]; x(i: number): number; y(v: number): number; step: number; from: number; to: number; W: number; left: number; right: number; top: number; bottom: number }
interface PlotOpts { key: string; n: number; band: boolean; max(from: number, to: number): number; fmt(v: number): string; xOf(i: number): string; label(i: number): string; paint(c: Ctx): void; read(i: number): string; legend: HTMLElement }

function plot(v: View, o: PlotOpts): HTMLElement {
  let mode: "" | "track" | "annotate" | "zoom" = "";
  let range: [number, number] = [0, o.n - 1];
  const readout = el("span", { class: "sdrv-read" });
  const host = el("div", { class: "sdrv-plot" });
  const layer = el("div", { class: "sdrv-notes" });
  const wrap = el("div", { class: "sdrv-pw" }, host, layer);
  let geo: { W: number; H: number; left: number; right: number; top: number; bottom: number; hi: number } | null = null;
  let mark: SVGElement | null = null;
  const btn = (m: "track" | "annotate" | "zoom", text: string, title: string) => {
    const b = el("button", { type: "button", class: "sdrv-mb", "aria-pressed": "false", title, onclick: () => {
      if (m === "zoom" && mode === "zoom") range = [0, o.n - 1];
      mode = mode === m ? "" : m;
      btns.forEach(([k, x]) => x.setAttribute("aria-pressed", String(k === mode)));
      wrap.dataset.mode = mode;
      if (mode !== "track") { mark?.remove(); mark = null; readout.textContent = ""; }
      draw();
    } }, text);
    return [m, b] as const;
  };
  const btns = [
    btn("track", t("＋ Rastrear", "＋ Track"), t("Lê o valor sob o cursor", "Read the value under the pointer")),
    btn("annotate", t("∕ Anotar", "∕ Annotate"), t("Clique no gráfico para deixar uma nota (fica neste computador)", "Click the chart to leave a note (kept on this computer)")),
    btn("zoom", "⌕ Zoom", t("Arraste para ampliar; clique de novo no botão para voltar", "Drag to zoom in; press the button again to reset")),
  ];
  const idx = (clientX: number) => {
    const r = host.getBoundingClientRect();
    if (!geo || !r.width) return 0;
    const f = ((clientX - r.left) * (geo.W / r.width) - geo.left) / (geo.right - geo.left);
    const span = range[1] - range[0];
    return o.band ? Math.min(range[1], Math.max(range[0], range[0] + Math.floor(f * (span + 1)))) : Math.min(range[1], Math.max(range[0], range[0] + Math.round(f * span)));
  };
  const xAt = (i: number) => {
    const g = geo!, span = range[1] - range[0];
    return o.band ? g.left + ((i - range[0] + 0.5) / (span + 1)) * (g.right - g.left) : span ? g.left + ((i - range[0]) / span) * (g.right - g.left) : (g.left + g.right) / 2;
  };
  const draw = () => {
    const W = host.clientWidth, H = host.clientHeight;
    if (W < 80 || H < 60 || !o.n) return;
    const hi0 = Math.max(0, o.max(range[0], range[1]));
    const tk = ticks(hi0 || 1);
    const hi = tk[tk.length - 1];
    geo = { W, H, left: 8, right: W - 58, top: 20, bottom: H - 18, hi };
    const g = geo;
    const { s, add } = svgBox(W, H, { cls: "sdrv-chart" });
    const y = (x: number) => g.bottom - (x / hi) * (g.bottom - g.top);
    for (const k of tk) {
      add("line", { x1: g.left, x2: g.right, y1: y(k), y2: y(k), stroke: "var(--chart-grid)" });
      add("text", { x: g.right + 5, y: y(k) + 3, fill: "var(--chart-axis)" }, o.fmt(k));
    }
    const span = range[1] - range[0] + 1;
    const every = Math.max(1, Math.ceil(span / Math.max(2, Math.floor((g.right - g.left) / (o.band ? 66 : 46)))));
    for (let i = range[0]; i <= range[1]; i += every) add("text", { x: xAt(i), y: H - 5, "text-anchor": "middle", fill: "var(--chart-axis)" }, o.label(i));
    o.paint({ add, x: xAt, y, step: (g.right - g.left) / span, from: range[0], to: range[1], W, left: g.left, right: g.right, top: g.top, bottom: g.bottom });
    host.replaceChildren(s);
    paintNotes();
  };
  const paintNotes = () => {
    layer.replaceChildren();
    if (!geo) return;
    const g = geo, all = load<Note[]>(NOTES, []);
    for (const nt of all.filter((x) => x.k === o.key)) {
      let i = -1;
      for (let k = range[0]; k <= range[1]; k++) if (o.xOf(k) === nt.x) i = k;
      if (i < 0) continue;
      const top = Math.max(g.top, Math.min(g.bottom - 14, g.bottom - (nt.y / g.hi) * (g.bottom - g.top)));
      layer.append(el("span", { class: "sdrv-note", style: { left: `${Math.min(xAt(i), g.right - 60)}px`, top: `${top}px` } }, nt.text,
        el("button", { type: "button", title: t("Apagar a nota", "Delete the note"), "aria-label": t("Apagar a nota", "Delete the note"), onclick: () => {
          save(NOTES, load<Note[]>(NOTES, []).filter((x) => !(x.k === nt.k && x.x === nt.x && x.y === nt.y && x.text === nt.text)));
          paintNotes();
        } }, "×")));
    }
  };
  let downAt: number | null = null;
  host.addEventListener("pointermove", (e) => {
    if (!geo || (mode !== "track" && mode !== "zoom")) return;
    const i = idx(e.clientX);
    const svg = host.querySelector("svg");
    if (!svg) return;
    if (mode === "track") {
      readout.textContent = o.read(i);
      mark ??= document.createElementNS("http://www.w3.org/2000/svg", "line");
      mark.setAttribute("class", "sdrv-cross");
      for (const [k, x] of [["x1", xAt(i)], ["x2", xAt(i)], ["y1", geo.top], ["y2", geo.bottom]] as const) mark.setAttribute(k, String(x));
      svg.append(mark);
    } else if (downAt != null) {
      const [a, b] = [xAt(downAt), xAt(i)];
      if (!mark || mark.tagName !== "rect") { mark?.remove(); mark = document.createElementNS("http://www.w3.org/2000/svg", "rect"); }
      mark.setAttribute("class", "sdrv-sel");
      for (const [k, x] of [["x", Math.min(a, b)], ["width", Math.abs(b - a)], ["y", geo.top], ["height", geo.bottom - geo.top]] as const) mark.setAttribute(k, String(x));
      svg.append(mark);
    }
  });
  host.addEventListener("pointerdown", (e) => { if (mode === "zoom") { downAt = idx(e.clientX); try { host.setPointerCapture(e.pointerId); } catch { /* pointer gone */ } } });
  host.addEventListener("pointerup", (e) => {
    if (mode !== "zoom" || downAt == null) return;
    const z = zoomRange(downAt, idx(e.clientX), o.n);
    downAt = null;
    mark?.remove();
    mark = null;
    if (z) { range = z; draw(); }
  });
  host.addEventListener("pointerleave", () => { if (mode === "track") { mark?.remove(); mark = null; readout.textContent = ""; } });
  host.addEventListener("click", (e) => {
    if (mode !== "annotate" || !geo) return;
    const i = idx(e.clientX), r = host.getBoundingClientRect(), g = geo;
    const y = Math.max(0, ((g.bottom - (e.clientY - r.top) * (g.H / r.height)) / (g.bottom - g.top)) * g.hi);
    const inp = el("input", { class: "bb-amber-input sdrv-noteinp", maxlength: "80", placeholder: t("nota + Enter", "note + Enter"), "aria-label": t("Nota", "Note"),
                              style: { left: `${Math.min(xAt(i), g.right - 120)}px`, top: `${Math.max(g.top, Math.min(g.bottom - 18, (e.clientY - r.top)))}px` } }) as HTMLInputElement;
    inp.addEventListener("keydown", (k) => {
      k.stopPropagation();
      if (k.key === "Escape") inp.remove();
      if (k.key === "Enter") {
        const text = inp.value.trim();
        if (text) save(NOTES, [...load<Note[]>(NOTES, []), { k: o.key, x: o.xOf(i), y, text }].slice(-200));
        inp.remove();
        paintNotes();
      }
    });
    inp.addEventListener("blur", () => inp.remove());
    layer.append(inp);
    inp.focus();
  });
  let seen = false;
  const ro = new ResizeObserver(() => requestAnimationFrame(() => {
    if (host.isConnected) { seen = true; draw(); } else if (seen) ro.disconnect();  // replaced by the next paint
  }));
  ro.observe(host);
  v.onDispose(() => ro.disconnect());
  wrap.append(el("div", { class: "sdrv-mini" }, ...btns.map(([, b]) => b), readout), o.legend);
  return wrap;
}

const legendRow = (items: [cls: string, text: string][]) => el("div", { class: "sdrv-lg" }, ...items.map(([cls, text]) => el("span", {}, el("i", { class: cls }), text)));

// ------------------------------------------------------------------ the screen

function renderVolumes(v: View) {
  const sv = saved();
  const want = fromTails(v.ctx.tails);
  const asset: Asset = want.asset ?? sv.asset ?? "credit";
  const sub0 = want.sub ?? sv.subs?.[asset] ?? SUBS[asset][0];
  const sub = SUBS[asset].includes(sub0) ? sub0 : SUBS[asset][0];
  const tape = want.tape;
  keep({ asset, subs: { ...sv.subs, [asset]: sub } });
  const fkey = `${asset}.${sub}`;
  let f: Filters = { ...NO_FILTERS, ...sv.filters?.[fkey] };
  let set: Settings = { ...DEFAULT_SETTINGS, ...sv.set };
  let period: Period = sv.period ?? "1M";
  let from = sv.from ?? "", to = sv.to ?? "";
  let norm = sv.norm ?? false, cumul = sv.cumul ?? false;
  let avatMode: "row" | "hour" = sv.avat ?? "row";
  let sort: SortKey = sv.sort ?? { key: "usd", dir: -1 };
  let day = "";          // "" = Current: the newest stored session
  let sel = "";          // selected row ("" = Total)
  let tapeName = "";     // the instrument of the trade tab, when it was opened from a row
  if (tape && handoff) { tapeName = handoff.name; day = handoff.day; }
  handoff = null;
  let big41 = false;
  let vol: any = null, hist: any = null, stat: any = null;
  let intra: any = null;   // the TD / PD line
  let today: any = null;   // the half hours of the session shown (AVAT by hour)
  let seq = 0, polling = false, tapeRows: any[] = [], tapeInfo: any = null;

  const tabsHost = el("div"), subsHost = el("div"), filterHost = el("div"), jobHost = el("div");
  const body = el("div", { class: "sdrv-workspace" });
  const exportBtn = menuAct(97, t("Exportar para Excel", "Export to Excel"), exportItems);
  const settingsBtn = actBtn(98, t("Ajustes", "Settings"), settingsDialog);
  v.tool.replaceChildren(el("div", { class: "sdrv-controls" },
    redBar({ acts: [exportBtn, settingsBtn], right: [t("Volumes de derivativos SDR", "SDR Derivatives Volumes")] }), tabsHost, subsHost, filterHost, jobHost));
  v.body.replaceChildren(body);
  v.setExport(() => tableExport() ?? { name: "sdrv", header: [], rows: [] });
  numberKeys(v, (n) => {
    if (n >= 1 && n <= 3) { open(ASSETS[n - 1]); return true; }
    if (n === 4) { open(asset, sub, !tape); return true; }
    if (n >= 11 && n < 11 + SUBS[asset].length) { open(asset, SUBS[asset][n - 11], tape); return true; }
    if (n === 41 && !tape) { big41 = !big41; paint(); return true; }
    if (n === 97) { exportBtn.click(); return true; }
    if (n === 98) { settingsBtn.click(); return true; }
    if (n > 20 && n < 97 && !tape && vol?.rows) {
      const r = sortRows(vol.rows as any[], sort)[n - 21];
      if (r) { pick(r.name); return true; }
    }
    return false;
  });
  // ---------------------------------------------------------------- navigation and state

  function open(a: Asset, s?: string, asTape = false) {
    const next = s ?? saved().subs?.[a] ?? SUBS[a][0];
    keep({ asset: a, subs: { ...saved().subs, [a]: next } });
    v.retail([a.toUpperCase(), next.toUpperCase(), ...(asTape ? ["TAPE"] : [])]);
  }

  function setFilters(patch: Partial<Filters>) {
    f = { ...f, ...patch };
    keep({ filters: { ...saved().filters, [fkey]: f } });
    sel = "";
    void refresh();
  }

  function setSettings(patch: Partial<Settings>) {
    set = { ...set, ...patch };
    keep({ set });
    void refresh();
  }

  function pick(name: string) {
    sel = sel === name ? "" : name;
    void refreshCharts();
  }

  async function start() {
    try {
      stat = await api("/api/sdr/status", { signal: v.signal });
    } catch (e) { return fail(e); }
    if (stat.state === "loading") void poll();
    else void autoLoad();
    await refresh();
  }

  /** The remembered setting: new end-of-day files (and today's slices) are loaded when the panel opens. */
  async function autoLoad() {
    if (set.auto === "off" || polling || !stat || stat.fixture || stat.job?.state === "running") return;
    const info = stat.assets?.[asset];
    const stored: string[] = (info?.days ?? []).filter((d: any) => d.kind === "eod").map((d: any) => d.day);
    const missing = missingSessions(stored, stat.last_published, 5).length;
    if (missing || set.auto === "intraday") await startLoad({ asset, sessions: missing ? 5 : 0, intraday: set.auto === "intraday" }, true);
  }

  function fail(e: unknown) {
    if ((e as any)?.name === "AbortError" || v.signal.aborted) return;
    const msg = e instanceof Error ? e.message : String(e);
    fill(body, el("div", { class: "err", role: "alert" }, el("strong", {}, t("Falha ao ler a base SDR", "Could not read the SDR base")), el("div", {}, msg),
      el("div", { style: { marginTop: "8px" } }, el("button", { type: "button", class: "btn sm primary", onclick: () => void start() }, t("Tentar de novo", "Retry")))));
    v.status({ source: "DTCC SDR", badge: "error", badgeText: t("erro", "error") });
  }

  function baseQuery(extra: Record<string, string | number | undefined> = {}) {
    return qs({ ...query(asset, sub, day, f, set), ...extra });
  }

  async function refresh(): Promise<void> {
    const my = ++seq;
    if (tape) return refreshTape(my, 0);
    try {
      const d = await api(`/api/sdr/volumes?${baseQuery()}`, { signal: v.signal });
      if (my !== seq) return;
      vol = d;
      if (d.state !== "ready") { stat = d; hist = intra = today = null; return paint(); }
      await refreshCharts(my);
    } catch (e) {
      if (my !== seq) return;
      if (day && e instanceof ApiError && e.status === 404) { day = ""; return refresh(); }
      fail(e);
    }
  }

  async function refreshCharts(my = ++seq) {
    const name = sel || f.name || undefined;
    const half = (d: string | undefined) => (d ? api(`/api/sdr/intraday?${baseQuery({ name, day: d })}`, { signal: v.signal }) : Promise.resolve(null));
    try {
      const [h, i, p] = await Promise.all([
        api(`/api/sdr/history?${baseQuery({ name })}`, { signal: v.signal }),
        half(period === "TD" || avatMode === "hour" ? vol?.day : undefined),
        half(period === "PD" ? prevDay() : undefined),
      ]);
      if (my !== seq) return;
      hist = h;
      today = i;
      intra = period === "PD" ? p : period === "TD" ? i : null;
      paint();
    } catch (e) { if (my === seq) fail(e); }
  }

  function prevDay(): string | undefined {
    const days: any[] = vol?.days ?? [];
    const i = days.findIndex((d) => d.day === vol?.day);
    return i >= 0 ? days[i + 1]?.day : undefined;
  }

  async function refreshTape(my: number, offset: number): Promise<void> {
    try {
      const d = await api(`/api/sdr/trades?${baseQuery({ name: tapeName || f.name || undefined, n: undefined, limit: 200, offset })}`, { signal: v.signal });
      if (my !== seq) return;
      tapeInfo = d;
      tapeRows = offset ? [...tapeRows, ...d.rows] : d.rows ?? [];
      // the table's facets and the list of sessions come from the volumes of the same session
      const vq = await api(`/api/sdr/volumes?${baseQuery()}`, { signal: v.signal });
      if (my !== seq) return;
      vol = vq;
      paint();
    } catch (e) {
      if (my !== seq) return;
      if (day && e instanceof ApiError && e.status === 404) { day = ""; return refresh(); }
      fail(e);
    }
  }

  // ---------------------------------------------------------------- loading

  async function startLoad(req: Record<string, unknown>, quiet = false) {
    try {
      const d = await post("/api/sdr/load", req, {}, { signal: v.signal });
      stat = d;
      if (d.started === false && !quiet) toast(t("Já existe uma carga em andamento", "A load is already running"));
      void poll();
    } catch (e) {
      if ((e as any)?.name === "AbortError" || v.signal.aborted) return;
      fill(jobHost, el("div", { class: "sdrv-job err", role: "alert" }, e instanceof Error ? e.message : String(e),
        el("button", { type: "button", class: "btn sm", onclick: () => void startLoad(req) }, t("Tentar de novo", "Retry"))));
    }
  }

  async function poll() {
    if (polling) return;
    polling = true;
    let files = -1;
    try {
      for (;;) {
        paintJob();
        await new Promise((r) => setTimeout(r, POLL));
        if (v.signal.aborted) return;
        stat = await api("/api/sdr/status", { signal: v.signal });
        if (stat.job?.state !== "running") break;
        // the first files of a first load: show what is already there
        if (files >= 0 && stat.job.files_done > files && vol?.state !== "ready" && !tape) void refresh();
        files = stat.job.files_done ?? 0;
      }
      paintJob();
      await refresh();
    } catch (e) {
      if ((e as any)?.name === "AbortError" || v.signal.aborted) return;
      fill(jobHost, el("div", { class: "sdrv-job err", role: "alert" }, e instanceof Error ? e.message : String(e),
        el("button", { type: "button", class: "btn sm", onclick: () => { polling = false; void poll(); } }, t("Tentar de novo", "Retry"))));
    } finally { polling = false; }
  }

  function paintJob() {
    const j = stat?.job;
    if (!j || j.state === "idle") { fill(jobHost); return; }
    if (j.state === "done") {
      // a run reads at most a part of a long day: say so, and go on from there
      const more = Object.values((j.result?.slices ?? {}) as Record<string, { complete: boolean; last?: number }>).some((x) => !x.complete);
      fill(jobHost, more ? el("div", { class: "sdrv-job", role: "status" }, el("span", {}, t("Ainda há fatias de hoje por ler.", "There are more of today's slices to read.")),
        el("button", { type: "button", class: "btn sm", onclick: () => void startLoad({ asset, intraday: true }) }, t("Continuar", "Continue")),
        el("button", { type: "button", class: "btn sm ghost", onclick: () => fill(jobHost) }, t("Fechar", "Dismiss"))) : null);
      return;
    }
    if (j.state === "error" || j.state === "cancelled") {
      fill(jobHost, el("div", { class: `sdrv-job${j.state === "error" ? " err" : ""}`, role: "status" },
        j.state === "error" ? srcText(j.error) : t("Carga cancelada: o que já foi gravado fica.", "Load cancelled: what was stored stays."),
        j.state === "error" ? el("button", { type: "button", class: "btn sm", onclick: () => void startLoad({ asset, sessions: 5 }) }, t("Tentar de novo", "Retry")) : null,
        el("button", { type: "button", class: "btn sm ghost", onclick: () => fill(jobHost) }, t("Fechar", "Dismiss"))));
      return;
    }
    const ds = ({ credit: t("crédito", "credit"), sec: t("crédito SEC", "SEC credit"), rates: t("juros", "rates"), fx: t("câmbio", "FX") } as Record<string, string>)[j.dataset] ?? "";
    const phase = ({ starting: t("Iniciando", "Starting"), download: t("Baixando", "Downloading"), parse: t("Lendo", "Reading"), store: t("Gravando", "Storing"), slices: t("Fatias de hoje", "Today's slices"), retention: t("Limpando", "Trimming") } as Record<string, string>)[j.phase] ?? j.phase;
    const frac = j.phase === "slices" ? (j.slices_done ?? 0) / (j.slices_max || 1) : j.files_total ? (j.files_done ?? 0) / j.files_total : 0;
    fill(jobHost, el("div", { class: "sdrv-job", role: "status" },
      el("progress", { max: "1", value: String(frac) }),
      el("span", {}, [phase, ds, j.day ? date(j.day) : "", j.phase === "slices" ? t(`fatia ${num(j.slice ?? 0, 0)} (${num(j.slices_done ?? 0, 0)} novas)`, `slice ${num(j.slice ?? 0, 0)} (${num(j.slices_done ?? 0, 0)} new)`)
        : j.files_total ? t(`${j.files_done}/${j.files_total} arquivos`, `${j.files_done}/${j.files_total} files`) : "", j.bytes_done ? `${mbs(j.bytes_done)} MB` : ""].filter(Boolean).join(" · ")),
      el("button", { type: "button", class: "btn sm ghost", onclick: () => void post("/api/sdr/cancel", {}).catch(() => undefined) }, t("Cancelar", "Cancel"))));
  }

  function bytesFor(a: Asset | "all", n: number): number {
    const list = a === "all" ? ASSETS : [a];
    return list.reduce((s, x) => {
      const info = stat?.assets?.[x];
      const days: string[] = (info?.days ?? []).filter((d: any) => d.kind === "eod").map((d: any) => d.day);
      return s + missingSessions(days, stat?.last_published ?? "", n).length * (info?.approx_bytes ?? 0);
    }, 0);
  }

  function loadItems(): MenuItem[] {
    const cur = tl(ASSET_NAMES[asset]);
    const one = (a: Asset | "all", n: number, head?: string): MenuItem => {
      const b = bytesFor(a, n);
      return { label: b ? t(`Últimas ${n} sessões (~${mbs(b)} MB)`, `Last ${n} sessions (~${mbs(b)} MB)`) : t(`Últimas ${n} sessões — já carregadas`, `Last ${n} sessions — already loaded`),
               run: () => void startLoad({ asset: a, sessions: n }), disabled: !b, head };
    };
    const running = stat?.job?.state === "running";
    return [
      one(asset, 5, cur), one(asset, 20), one(asset, 65), one(asset, 130),
      { ...one("all", 5, t("As três classes", "All three classes")), sep: true }, one("all", 20), one("all", 65),
      { label: t(`Hoje até agora — ${cur} (milhares de fatias de ~1 kB)`, `Today so far — ${cur} (thousands of ~1 kB slices)`), run: () => void startLoad({ asset, intraday: true }), sep: true, head: t("Sessão aberta", "Open session") },
      { label: t("Baixar de novo a última sessão", "Download the last session again"), run: () => void startLoad({ asset, sessions: 1, refresh: true }) },
      { label: t("Cancelar a carga", "Cancel the load"), run: () => void post("/api/sdr/cancel", {}).catch(() => undefined), disabled: !running, sep: true },
    ];
  }

  /** The first screen: nothing stored for this class yet. */
  function paintEmpty() {
    v.setExport(() => ({ name: "sdrv", header: [], rows: [] }));
    const all = el("input", { type: "checkbox", "aria-label": t("As três classes", "All three classes") }) as HTMLInputElement;
    const btns = [5, 20, 65].map((n) => el("button", { type: "button", class: n === 5 ? "btn primary" : "btn" }) as HTMLButtonElement);
    const paintBtns = () => [5, 20, 65].forEach((n, i) => {
      const a: Asset | "all" = all.checked ? "all" : asset;
      btns[i].textContent = t(`Carregar as últimas ${n} sessões, ~${mbs(bytesFor(a, n))} MB`, `Load last ${n} sessions, ~${mbs(bytesFor(a, n))} MB`);
      btns[i].disabled = !!stat?.fixture || stat?.job?.state === "running";
      btns[i].onclick = () => void startLoad({ asset: a, sessions: n });
    });
    all.addEventListener("change", paintBtns);
    paintBtns();
    fill(body, el("div", { class: "sdrv-empty" },
      el("p", {}, t(`Nenhuma sessão de ${tl(ASSET_NAMES[asset]).toLowerCase()} neste computador.`, `No ${tl(ASSET_NAMES[asset])} session on this computer yet.`)),
      el("p", { class: "dim" }, t("Os volumes vêm dos arquivos públicos diários da DTCC (CFTC / SEC): cada negócio de derivativo de balcão reportado nos EUA. Os arquivos são baixados, resumidos e apagados; só os totais por instrumento, prazo, local e meia hora ficam (mais a lista de negócios das últimas sessões).",
        "Volumes come from DTCC's public daily files (CFTC / SEC): every OTC derivative trade reported in the US. Files are downloaded, reduced and deleted; only totals by instrument, tenor, venue and half hour stay (plus the trade tape of the last sessions).")),
      stat?.fixture ? el("p", { class: "dim" }, t("Modo fixtures: sem rede.", "Fixtures mode: no network.")) : null,
      el("label", {}, all, " ", t("As três classes (crédito, juros e câmbio)", "All three classes (credit, rates and FX)")),
      el("div", { class: "sdrv-emptybtns" }, ...btns),
      el("p", { class: "dim" }, t(`Último arquivo publicado: ${date(stat?.last_published)} (saem por volta de 00:15 UTC do dia seguinte). `, `Last file published: ${date(stat?.last_published)} (they come out about 00:15 UTC of the next day). `),
        el("a", { href: stat?.url ?? "https://pddata.dtcc.com/ppd/", target: "_blank", rel: "noopener noreferrer" }, "DTCC PPD ↗"))),
      suggestions());
    v.status({ source: stat?.source ?? "DTCC SDR", badge: "stale", badgeText: t("sem dados locais", "no local data") });
  }

  // ---------------------------------------------------------------- painting

  function paint() {
    if (v.signal.aborted) return;
    paintTabs();
    paintFilters();
    if (vol?.state !== "ready") return paintEmpty();
    v.setExport(() => (tape ? tapeExport() : tableExport()) ?? { name: "sdrv", header: [], rows: [] });
    const newest = stat?.last_published && vol.day < stat.last_published && !vol.partial;
    v.status({ source: vol.source, event: vol.day, ingested: vol.ingested_at, base: t("sessão UTC · nocional em US$ mi", "UTC session · notional in USD m"),
               ...(newest ? { badge: "stale" as const, badgeText: t(`há sessão de ${date(stat.last_published)}`, `${date(stat.last_published)} is out`) }
                 : vol.partial ? { badge: "fresh" as const, badgeText: t(`aberta até ${vol.at_label} UTC`, `open, to ${vol.at_label} UTC`) } : sourceBadge(vol.source, vol.ingested_at, 60 * 24 * 7)) });
    if (tape) return paintTape();
    fill(body,
      el("div", { class: `sdrv-top${big41 ? " hide" : ""}` }, grid(), historyBox()),
      avatBox(), notes(), suggestions());
  }

  function paintTabs() {
    fill(tabsHost, folderTabs([
      ...ASSETS.map((a, i) => ({ n: i + 1, label: tl(ASSET_NAMES[a]), on: !tape && asset === a, run: () => open(a) })),
      { n: 4, label: t("Negócios", "Trades"), on: tape, run: () => open(asset, sub, true) },
    ]));
    const present: string[] | null = vol?.state === "ready" ? vol.subs : null;
    const subs = SUBS[asset].filter((s) => s === sub || !present || present.includes(s) || s === SUBS[asset][0]);
    fill(subsHost, el("div", { class: "sdrv-subtabs" }, ...subs.map((s) => {
      const n = 11 + SUBS[asset].indexOf(s);
      return el("button", { type: "button", class: `sdrv-subtab${sub === s ? " on" : ""}`, title: `${n} <GO>`, "aria-current": sub === s ? "page" : undefined, onclick: () => open(asset, s, tape) },
        el("span", { class: "n" }, `${n})`), subName(asset, s));
    })));
  }

  function selectOf(label: string, value: string, options: [string, string][], change: (x: string) => void, title?: string) {
    const s = el("select", { class: "bb-amber-input", "aria-label": label, title }, ...options.map(([k, text]) => el("option", { value: k, selected: k === value ? true : undefined }, text))) as HTMLSelectElement;
    s.addEventListener("change", () => change(s.value));
    return el("label", {}, label, s);
  }
  const check = (label: string, on: boolean, change: (x: boolean) => void, title?: string) => {
    const c = el("input", { type: "checkbox", checked: on ? true : undefined, "aria-label": label }) as HTMLInputElement;
    c.addEventListener("change", () => change(c.checked));
    return el("label", { title }, c, label);
  };
  const radio = (label: string, on: boolean, pickIt: () => void) => {
    const c = el("input", { type: "radio", checked: on ? true : undefined, "aria-label": label }) as HTMLInputElement;
    c.addEventListener("change", pickIt);
    return el("label", {}, c, label);
  };

  function paintFilters() {
    const ready = vol?.state === "ready";
    const fc = ready ? vol.facets : { ccy: [], name: [], kind: [], tenor: [], venue: [] };
    const all = t("Todos", "ALL");
    const withCur = (list: string[], cur: string): [string, string][] => [["", all], ...(cur && !list.includes(cur) ? [cur, ...list] : list).map((x): [string, string] => [x, x])];
    const days: any[] = ready ? vol.days : [];
    const sessionLabel = !day ? t("Atual", "Current") : date(day);
    const sessions = pickField(sessionLabel, () => [
      { label: days[0] ? t(`Atual (${date(days[0].day)}${days[0].kind === "slice" ? ", aberta" : ""})`, `Current (${date(days[0].day)}${days[0].kind === "slice" ? ", open" : ""})`) : t("Atual", "Current"), checked: !day, run: () => { day = ""; sel = ""; void refresh(); } },
      ...days.slice(0, 60).map((d, i): MenuItem => ({ label: `${date(d.day)}${d.kind === "slice" ? t(" · aberta", " · open") : ""}${d.tape ? t(" · com negócios", " · with tape") : ""}`, checked: day === d.day, sep: i === 0, run: () => { day = d.day; sel = ""; void refresh(); } })),
    ]);
    const custom: [string, string][] = ready ? (vol.facets.venue as any[]).map((x) => [`mic:${x.mic}`, `${x.mic} ${x.name} (${x.trades})`]) : [];
    const vopts: [string, string][] = [...VENUES.map(([k, l]): [string, string] => [k, tl(l)]), ...custom];
    if (!vopts.some(([k]) => k === f.venue)) vopts.push([f.venue, f.venue.replace("mic:", "")]);
    fill(filterHost, el("div", { class: "sdrv-filters" },
      check(t("On the run", "On the run"), f.onrun, (x) => setFilters({ onrun: x }), asset === "credit" ? t("Só o vencimento da série corrente (20/jun ou 20/dez) em 1, 2, 3, 5, 7 e 10 anos. O arquivo não traz a série: deduzida do vencimento.", "Only the expiry of the series in force (20-Jun or 20-Dec) at 1, 2, 3, 5, 7 and 10 years. The file has no series number: deduced from the expiry.")
        : asset === "rates" ? t("Só prazos-padrão com início à vista ou em data IMM", "Only standard terms with a spot or IMM start") : t("Só prazos-padrão a partir da data do negócio", "Only standard tenors from the trade date")),
      selectOf(t("Prazo", "Tenor"), f.tenor, withCur(fc.tenor, f.tenor), (x) => setFilters({ tenor: x })),
      tape ? null : check("Norm", norm, (x) => { norm = x; keep({ norm }); paint(); }, t("Histórico como % da média das 20 sessões carregadas anteriores", "History as % of the mean of the 20 loaded sessions before each one")),
      tape ? null : el("span", { class: "sdrv-radios", role: "radiogroup" }, el("span", { class: "lbl" }, "Volume"),
        radio(t("Diário", "Daily"), !cumul, () => { cumul = false; keep({ cumul }); paint(); }), radio(t("Acumulado", "Cumulative"), cumul, () => { cumul = true; keep({ cumul }); paint(); })),
      sessions,
      selectOf(t("Moeda", "Currency"), f.ccy, withCur(fc.ccy, f.ccy), (x) => setFilters({ ccy: x })),
      selectOf(nameHead(asset, sub), f.name, withCur(fc.name, f.name), (x) => setFilters({ name: x })),
      selectOf(t("Produto", "Product"), f.kind, withCur(fc.kind, f.kind), (x) => setFilters({ kind: x })),
      selectOf(t("Execução", "Venue"), f.venue, vopts, (x) => setFilters({ venue: x }), t("Local pelo MIC do negócio (ISO 10383)", "Venue by the trade's MIC (ISO 10383)")),
      Object.entries(f).some(([k, x]) => x !== (NO_FILTERS as any)[k]) ? el("button", { type: "button", class: "btn sm ghost", onclick: () => setFilters({ ...NO_FILTERS }) }, t("Limpar filtros", "Clear filters")) : null,
      el("span", { class: "grow" }),
      (() => { const b = actBtn(null, t("Carregar", "Load"), (a) => openMenu(a, loadItems(), { plain: true, cls: "fa-menu", alignRight: true }), { arrow: true, title: t("Baixar sessões do repositório", "Download sessions from the repository") }); b.classList.add("sdrv-load"); return b; })()));
  }

  function icon(run: (e: Event) => void, title: string) {
    const { s, add } = svgBox(14, 14, { fixed: true });
    add("circle", { cx: 7, cy: 7, r: 6, fill: "var(--bg-raised, var(--bg-hover))", stroke: "var(--border-strong)" });
    add("path", { d: "M3 9.2 5.6 6l2.2 2.2L11 4.6", fill: "none", stroke: "var(--text-primary)", "stroke-width": 1.2 });
    return el("button", { type: "button", class: "sdrv-ic", title, "aria-label": title, onclick: (e: Event) => { e.stopPropagation(); run(e); } }, s);
  }

  const volCell = (r: any): (string | HTMLElement)[] => {
    const local = set.unit === "local";
    const x = local ? r.local : r.usd;
    const out: (string | HTMLElement)[] = [x == null ? "—" : mm(x)];
    if (r.capped_trades) out.push(el("sup", { class: "sdrv-cap", title: t(`Mínimo: ${num(r.capped_trades, 0)} negócios no teto ("+"), ${mm(r.capped_usd)} US$ mi`, `Lower bound: ${num(r.capped_trades, 0)} capped ("+") trades, USD ${mm(r.capped_usd)} m`) }, "+"));
    return out;
  };

  function grid() {
    const rows = sortRows(vol.rows as any[], sort);
    const T = vol.total;
    const head = (key: string, label: string, n = true, title?: string) => el("th", { class: `${n ? "n " : ""}sortable${sort.key === key ? " on" : ""}`, title, "aria-sort": sort.key === key ? (sort.dir > 0 ? "ascending" : "descending") : "none", onclick: () => {
      sort = { key, dir: sort.key === key ? (sort.dir > 0 ? -1 : 1) : key === "name" || key === "ccy" ? 1 : -1 };
      keep({ sort });
      paint();
    } }, label, sort.key === key ? el("span", { class: "ar" }, sort.dir < 0 ? "↓" : "↑") : null);
    const unit = set.unit === "local" ? t("moeda local, mi", "local ccy, m") : t("US$ mi", "USD m");
    const avatTip = vol.n_avg ? t(`Volume até ${vol.at_label} UTC contra a média das ${vol.n_avg} sessões anteriores até o mesmo horário (${date(vol.avg_days?.[0])}–${date(vol.avg_days?.[1])})`, `Volume to ${vol.at_label} UTC against the mean of the ${vol.n_avg} previous sessions to the same time (${date(vol.avg_days?.[0])}–${date(vol.avg_days?.[1])})`)
      : t("Carregue sessões anteriores para ter a média", "Load earlier sessions to have the mean");
    const tr = (r: any, i: number | null) => {
      const name = i == null ? "" : r.name;
      return el("tr", { class: [i == null ? "sdrv-total" : "", (i == null ? !sel : sel === name) ? "sdrv-on" : ""].join(" ").trim(), onclick: () => (i == null ? (sel = "", void refreshCharts()) : pick(name)),
                        tabindex: "0", onkeydown: (e: KeyboardEvent) => { if (e.key === "Enter" && e.target === e.currentTarget) { e.preventDefault(); (e.currentTarget as HTMLElement).click(); } },
                        title: t("Clique: gráficos desta linha", "Click: charts of this row") },
        el("td", { class: "nm" }, i == null ? null : el("span", { class: "rn" }, `${21 + i})`), i == null ? "Total" : name),
        el("td", { class: "ic" }, icon(() => dialog(name), i == null ? t("Gráfico e negócios do total", "Chart and trades of the total") : t(`Gráfico e negócios: ${name}`, `Chart and trades: ${name}`))),
        el("td", { class: "cc" }, i == null ? "" : set.unit === "local" ? r.ccy : "USD", i != null && set.unit === "usd" && r.converted_usd > 0 ? el("span", { class: "star", title: t(`Convertido de ${r.ccy}: taxa de referência do BCE da sessão (ou Yahoo quando o BCE não tem)`, `Converted from ${r.ccy}: ECB reference rate of the session (or Yahoo where the ECB has none)`) }, "*") : null),
        el("td", { class: "n" }, ...(i == null && set.unit === "local" ? ["—"] : volCell(r))),
        el("td", { class: "n" }, pct(r.share, 2)),
        el("td", { class: "n" }, el("button", { type: "button", class: "sdrv-tl", title: t("Abrir a lista de negócios", "Open the trade tape"), onclick: (e: Event) => { e.stopPropagation(); openTape(name); } }, num(r.trades, 0))),
        el("td", { class: `n ${signClass(r.avat)}`, title: avatTip }, r.avat == null ? "—" : `${r.avat > 0 ? "+" : ""}${pct(r.avat, 1)}`));
    };
    return el("section", { class: "sdrv-grid" }, el("div", { class: "sdrv-scroll" }, el("table", { class: "grid" },
      el("thead", {}, el("tr", {}, head("name", nameHead(asset, sub), false), el("th", {}, ""), head("ccy", t("Moeda", "Curr"), false), head(set.unit === "local" ? "local" : "usd", t("Volume", "Volume"), true, unit), head("share", "Vol%"), head("trades", t("Negócios", "Trades")),
        head("avat", "AVAT%", true, avatTip))),
      el("tbody", {}, tr(T, null), ...rows.map((r, i) => tr(r, i)),
        rows.length ? null : el("tr", {}, el("td", { class: "empty", colspan: "7" }, t("Nenhum negócio com estes filtros nesta sessão.", "No trades match these filters in this session.")))))));
  }

  const seriesTitle = () => sel || f.name || "Total";
  const noteKey = (what: string) => [what, asset, sub, sel || f.name || "Total"].join("|");

  function histPoints(): { pts: Pt[]; intradayLine: boolean; empty: string } {
    if (period === "TD" || period === "PD") {
      if (!intra || intra.state !== "ready") return { pts: [], intradayLine: true, empty: period === "PD" && !prevDay() ? t("Não há sessão anterior carregada.", "No previous session loaded.") : t("Sem negócios na sessão.", "No trades in the session.") };
      return { pts: slotSeries(intra.slots as Slot[], { norm, cumul, partial: intra.partial }), intradayLine: true, empty: "" };
    }
    const all = (hist?.obs ?? []) as Obs[];
    const local = set.unit === "local";
    return { pts: dailySeries(all, slicePeriod(all, period, from, to), { norm, cumul, pick: local ? (o) => o.local ?? 0 : undefined }), intradayLine: false,
             empty: t("Nenhuma sessão carregada no período.", "No loaded session in the period.") };
  }

  function historyBox() {
    const { pts, intradayLine, empty } = histPoints();
    const need = period === "1M" ? 21 : period === "3M" ? 63 : period === "1W" ? 5 : 0;
    const bytes = need ? bytesFor(asset, need) : 0;
    const dates = period !== "CUSTOM" ? null : el("span", { class: "sdrv-dates" }, ...([["from", from], ["to", to]] as const).map(([k, val]) => {
      const i = el("input", { type: "date", class: "bb-amber-input", value: val, "aria-label": k === "from" ? t("De", "From") : t("Até", "To") }) as HTMLInputElement;
      i.addEventListener("change", () => { if (k === "from") from = i.value; else to = i.value; keep({ from, to }); paint(); });
      i.addEventListener("keydown", (e) => e.stopPropagation());
      return i;
    }), el("button", { type: "button", class: "btn sm", disabled: !from, title: t("Baixa as sessões do intervalo que faltam", "Downloads the missing sessions of the range"), onclick: () => void startLoad({ asset, from, to: to || undefined }) }, t("Carregar intervalo", "Load range")));
    const f1 = (x: number) => (norm ? `${num(x, 0)}%` : big(x, 1));
    const last = pts[pts.length - 1];
    const legend = legendRow([["h", last ? `${seriesTitle()} ${last.value == null ? "—" : norm ? `${num(last.value, 1)}%` : big(last.value, 3)}` : seriesTitle()]]);
    const max = (a: number, b: number) => Math.max(0, ...pts.slice(a, b + 1).map((p) => p.value ?? 0));
    const chart = pts.length ? plot(v, {
      key: noteKey(intradayLine ? `intra-${intra?.day}` : "hist"), n: pts.length, band: false, max, fmt: f1, xOf: (i) => pts[i].x, label: (i) => (intradayLine ? pts[i].label : `${pts[i].x.slice(8)}/${pts[i].x.slice(5, 7)}`), legend,
      read: (i) => `${intradayLine ? `${pts[i].x} UTC` : date(pts[i].x)}  ${pts[i].value == null ? "—" : norm ? `${num(pts[i].value, 1)}%` : `${set.unit === "local" ? "" : "US$ "}${big(pts[i].value, 2)}`}  ${num(pts[i].trades, 0)} ${t("negócios", "trades")}${pts[i].partial ? t(" (aberta)", " (open)") : ""}`,
      paint: (c) => {
        let d = "", pen = false;
        for (let i = c.from; i <= c.to; i++) {
          const p = pts[i];
          if (p.value == null) { pen = false; continue; }
          d += `${pen ? "L" : "M"}${c.x(i).toFixed(1)} ${c.y(p.value).toFixed(1)}`;
          pen = true;
        }
        c.add("path", { d, fill: "none", stroke: "var(--bb-amber-text)", "stroke-width": 1.2 });
        if (c.to - c.from < 25) for (let i = c.from; i <= c.to; i++) if (pts[i].value != null) c.add("circle", { cx: c.x(i), cy: c.y(pts[i].value!), r: pts[i].partial ? 3 : 1.6, fill: pts[i].partial ? "none" : "var(--bb-amber-text)", stroke: "var(--bb-amber-text)" });
      },
    }) : el("div", { class: "sdrv-pw" }, el("div", { class: "empty" }, empty));
    return el("section", { class: "sdrv-history" }, boxHead(null, t("Volumes históricos", "Historical Volumes")),
      el("div", { class: "sdrv-pbar" }, ...PERIODS.map(([k, l]) => el("button", { type: "button", class: `sdrv-pbtn${k === period ? " on" : ""}`, "aria-pressed": String(k === period),
        title: k === "TD" ? t("Sessão mostrada, por meia hora", "The session shown, by half hour") : k === "PD" ? t("Sessão anterior, por meia hora", "The previous session, by half hour") : undefined,
        onclick: () => { period = k; keep({ period }); void refreshCharts(); } }, tl(l))),
        dates,
        bytes > 0 ? el("button", { type: "button", class: "sdrv-more", onclick: () => void startLoad({ asset, sessions: need === 63 ? 65 : need }) }, t(`${pts.length} sessões · carregar ${tl(PERIODS.find(([k]) => k === period)![1])} (~${mbs(bytes)} MB)`, `${pts.length} sessions · load ${period} (~${mbs(bytes)} MB)`)) : null,
        sel ? el("button", { type: "button", class: "sdrv-more", onclick: () => pick(sel) }, t("× voltar ao total", "× back to total")) : null),
      chart);
  }

  function avatBox() {
    const toggle = el("span", { class: "sdrv-avmode" }, ...([["row", t("Por instrumento", "By instrument")], ["hour", t("Por hora", "By hour")]] as const).map(([k, label]) =>
      el("button", { type: "button", class: `sdrv-pbtn${avatMode === k ? " on" : ""}`, "aria-pressed": String(avatMode === k), onclick: () => { avatMode = k; keep({ avat: k }); void refreshCharts(); } }, label)));
    const hd = boxHead(41, t("Gráfico AVAT", "AVAT Chart"));
    hd.append(toggle, el("button", { type: "button", class: "sdrv-more", title: "41 <GO>", onclick: () => { big41 = !big41; paint(); } }, big41 ? t("Reduzir", "Restore") : t("Ampliar", "Enlarge")));
    let content: HTMLElement;
    if (avatMode === "hour") content = today?.state === "ready" ? hourChart(hours(today.slots as Slot[])) : el("div", { class: "sdrv-pw" }, el("div", { class: "empty" }, t("Sem negócios na sessão.", "No trades in the session.")));
    else if (!vol.n_avg) content = el("div", { class: "sdrv-pw" }, el("div", { class: "empty" }, t("A média precisa de pelo menos uma sessão anterior: carregue mais sessões.", "The mean needs at least one earlier session: load more sessions.")));
    else content = rowChart();
    return el("section", { class: `sdrv-avat${big41 ? " tall" : ""}` }, hd, content);
  }

  function rowChart() {
    const rows = (sel ? (vol.rows as any[]).filter((r) => r.name === sel) : sortRows(vol.rows as any[], { key: "usd", dir: -1 })).filter((r) => r.avg_daily || r.at_usd).slice(0, 40);
    if (!rows.length) return el("div", { class: "sdrv-pw" }, el("div", { class: "empty" }, t("Sem volume médio para estes filtros.", "No average volume for these filters.")));
    const per = Math.max(3, Math.min(rows.length, Math.floor(Math.max(500, v.body.clientWidth - 90) / 72)));
    const shown = rows.slice(0, per);
    const hi = (a: number, b: number) => Math.max(0, ...shown.slice(a, b + 1).flatMap((r) => [r.avg_daily ?? 0, r.at_usd]));
    return plot(v, {
      key: noteKey("avat"), n: shown.length, band: true, max: hi, fmt: (x) => big(x, 1), xOf: (i) => shown[i].name, label: (i) => (shown[i].name as string).slice(0, 12),
      legend: legendRow([["d", t("Volume diário médio", "Avg Daily Volume")], ["a", t("Volume médio até o horário", "Avg Volume at Time")], ["c", t("Volume atual", "Current Volume")]]),
      read: (i) => { const r = shown[i]; return `${r.name}  ${t("atual", "current")} ${big(r.at_usd, 2)} · ${t("média até", "avg to")} ${vol.at_label} ${big(r.avg_at, 2)} · ${t("média diária", "avg daily")} ${big(r.avg_daily, 2)} · AVAT ${r.avat == null ? "—" : pct(r.avat, 1)}`; },
      paint: (c) => {
        const w = Math.min(54, c.step * 0.68);
        for (let i = c.from; i <= c.to; i++) {
          const r = shown[i], x = c.x(i) - w / 2;
          const day1 = r.avg_daily ?? 0, at = r.avg_at ?? 0;
          const under = r.at_usd < at;
          c.add("rect", { x, y: c.y(day1), width: w, height: Math.max(0, c.bottom - c.y(day1)), fill: "var(--sdrv-day)", stroke: "var(--bb-amber)", "stroke-width": 1 });
          c.add("rect", { x, y: c.y(at), width: w, height: Math.max(0, c.bottom - c.y(at)), fill: "var(--sdrv-at)", stroke: under ? "var(--down)" : "var(--bb-amber)", "stroke-width": 1 });
          const ln = c.add("line", { x1: x - 5, x2: x + w + 5, y1: c.y(r.at_usd), y2: c.y(r.at_usd), stroke: "var(--text-primary)", "stroke-width": 1.6 });
          c.add("title", {}, `${r.name} · AVAT ${r.avat == null ? "—" : pct(r.avat, 1)}`, ln);
        }
      },
    });
  }

  function hourChart(hs: Slot[]) {
    const hi = (a: number, b: number) => Math.max(0, ...hs.slice(a, b + 1).flatMap((h) => [slotTotal(h), h.avg ?? 0]));
    return plot(v, {
      key: noteKey(`hours-${today.day}`), n: hs.length, band: true, max: hi, fmt: (x) => big(x, 1), xOf: (i) => hs[i].time, label: (i) => hs[i].time.slice(0, 2),
      legend: legendRow([["s", "SEF"], ["o", t("Fora de plataforma", "Off facility")], ["m", t("MTF / outras", "MTF / other")], ["c", t(`Média de ${today.n_avg} sessões · hora UTC`, `Mean of ${today.n_avg} sessions · UTC hour`)]]),
      read: (i) => `${hs[i].time} UTC  ${big(slotTotal(hs[i]), 2)} · ${num(hs[i].trades, 0)} ${t("negócios", "trades")} · ${t("média", "avg")} ${big(hs[i].avg, 2)}`,
      paint: (c) => {
        const w = Math.min(40, c.step * 0.66);
        for (let i = c.from; i <= c.to; i++) {
          const h = hs[i], x = c.x(i) - w / 2;
          let base = 0;
          for (const [k, fillc] of [["sef", "var(--sdrv-at)"], ["off", "var(--sdrv-day)"], ["other", "var(--series-7)"]] as const) {
            const val = h[k];
            if (!val) continue;
            c.add("rect", { x, y: c.y(base + val), width: w, height: Math.max(0, c.y(base) - c.y(base + val)), fill: fillc, stroke: "var(--bb-amber)", "stroke-width": 0.6 });
            base += val;
          }
          if (h.avg != null && h.avg > 0) c.add("line", { x1: x - 3, x2: x + w + 3, y1: c.y(h.avg), y2: c.y(h.avg), stroke: "var(--text-primary)", "stroke-width": 1.6 });
        }
      },
    });
  }

  function notes() {
    const T = vol.total, lo = vol.left_out ?? {};
    const bits: string[] = [
      vol.partial ? t(`Sessão de ${date(vol.day)} aberta: fatias até a nº ${num(Math.max(0, ...vol.files.map((x: any) => x.last_slice ?? 0)), 0)}, gravadas ${dateTime(vol.ingested_at)}.`, `Session of ${date(vol.day)} open: slices to no. ${num(Math.max(0, ...vol.files.map((x: any) => x.last_slice ?? 0)), 0)}, stored ${dateTime(vol.ingested_at)}.`)
        : t(`Sessão UTC de ${date(vol.day)}, arquivo de fim de dia.`, `UTC session of ${date(vol.day)}, end-of-day file.`),
      T.capped_trades ? t(`"+" = nocional com teto: ${num(T.capped_trades, 0)} negócios (${pct(T.usd ? T.capped_usd / T.usd : null, 1)} do volume) contam pelo teto; os volumes são mínimos.`, `"+" = capped notional: ${num(T.capped_trades, 0)} trades (${pct(T.usd ? T.capped_usd / T.usd : null, 1)} of volume) count at the cap; volumes are lower bounds.`) : "",
      T.converted_usd ? t(`"*" = convertido em dólar (${pct(T.usd ? T.converted_usd / T.usd : null, 1)} do volume), taxas do BCE (Yahoo onde não há).`, `"*" = converted to dollars (${pct(T.usd ? T.converted_usd / T.usd : null, 1)} of volume), ECB rates (Yahoo where there are none).`) : "",
      T.unconverted ? t(`${num(T.unconverted, 0)} negócios em moeda sem taxa: contados sem volume.`, `${num(T.unconverted, 0)} trades in a currency with no rate: counted without volume.`) : "",
      [!set.late && lo.late ? t(`${num(lo.late, 0)} executados em dia anterior`, `${num(lo.late, 0)} executed on an earlier day`) : "", !set.events && lo.events ? t(`${num(lo.events, 0)} eventos sem formação de preço (novação, compressão, exercício)`, `${num(lo.events, 0)} non-price-forming events (novation, compression, exercise)`) : "",
        set.pb === "no" && lo.pb ? t(`${num(lo.pb, 0)} de prime brokerage`, `${num(lo.pb, 0)} prime brokerage`) : ""].filter(Boolean).join(", "),
      asset === "fx" && set.pb === "all" && lo.pb ? t(`${num(lo.pb, 0)} pernas de prime brokerage incluídas (um mesmo negócio pode aparecer mais de uma vez; tire em Ajustes).`, `${num(lo.pb, 0)} prime-brokerage legs included (one trade can appear more than once; leave them out in Settings).`) : "",
      asset === "fx" && sub === "forwards" ? t("Termos e swaps com entrega são isentos de divulgação nos EUA: o que aparece é NDF e poucos termos reportados.", "Deliverable forwards and swaps are exempt from US dissemination: what shows is NDFs and the few forwards reported.") : "",
      sub === "single" ? t("Nome único: arquivo da SEC (teto de US$ 5 mi na maioria dos negócios); sem o nome da entidade mostra o ISIN ou UPI.", "Single name: the SEC's file (most trades capped at USD 5m); with no entity name the ISIN or UPI shows.") : "",
      sub === "mortgage" ? t("ABX, IOS e PrimeX não aparecem mais nos arquivos: só CMBX.", "ABX, IOS and PrimeX no longer appear in the files: CMBX only.") : "",
    ];
    const outText = bits[4] ? t(`Fora do volume: ${bits[4]}.`, `Left out: ${bits[4]}.`) : "";
    bits[4] = outText;
    return el("p", { class: "sdrv-foot" }, bits.filter(Boolean).join(" "), " ", el("a", { href: vol.url, target: "_blank", rel: "noopener noreferrer" }, "DTCC PPD ↗"));
  }

  function suggestions() {
    const items: Suggestion[] = [];
    const pair = asset === "fx" ? (/^[A-Z]{6}$/.test(sel) ? sel : "") : "";
    items.push({ fn: "FRD", text: ["Preço de termos de câmbio", "Price FX forwards"], run: () => v.run(pair ? `FRD ${pair}` : "FRD") });
    if (asset === "rates" && registry.has("SWAP")) items.push({ fn: "SWAP", text: ["Curvas de swap", "Swap curves"], run: () => v.run("SWAP") });
    if (asset === "credit" && registry.has("CRED")) items.push({ fn: "CRED", text: ["Spreads de crédito", "Credit spreads"], run: () => v.run("CRED") });
    if (asset === "fx") items.push({ fn: "FXIP", text: ["Portal de câmbio", "FX portal"], run: () => v.run(pair ? `FXIP ${pair.slice(0, 3) === "USD" ? pair.slice(3) : pair.slice(0, 3)}` : "FXIP") });
    const corr = registry.has("PC") ? "PC" : "CORR";
    items.push({ fn: corr, text: ["Correlaciona pares numa matriz", "Correlate peers in a matrix"], run: () => v.run(corr) });
    return suggestedBar(items);
  }

  // ---------------------------------------------------------------- the trade tape

  function openTape(name: string) {
    handoff = { name: name || f.name, day };
    open(asset, sub, true);
  }

  function priceText(r: any): string {
    if (r.price == null) return "—";
    switch (r.price_kind) {
      case "bp": return `${num(r.price, 2)} bp`;
      case "%": return `${num(r.price, 4)}%`;
      case "strike %": return `K ${num(r.price, 3)}%`;
      case "strike": return `K ${num(r.price, 4)}`;
      default: return num(r.price, Math.abs(r.price) >= 1000 ? 2 : Math.abs(r.price) >= 100 ? 3 : 4);
    }
  }

  const FLAGS: [string, L, L][] = [["cleared", ["C", "C"], ["Compensado em câmara", "Cleared"]], ["block", ["B", "B"], ["Bloco / nocional grande fora de plataforma", "Block / large notional off facility"]],
    ["package", ["P", "P"], ["Parte de um pacote", "Part of a package"]], ["pb", ["PB", "PB"], ["Prime brokerage", "Prime brokerage"]], ["onrun", ["OTR", "OTR"], ["On the run / prazo-padrão", "On the run / standard tenor"]], ["late", ["L", "L"], ["Executado em dia anterior", "Executed on an earlier day"]]];

  function tapeTable(rows: any[]) {
    const opt = rows.some((r) => r.premium != null), upf = rows.some((r) => r.upfront != null);
    return el("table", { class: "grid sdrv-tape" }, el("thead", {}, el("tr", {}, ...[t("Hora (UTC)", "Time (UTC)"), nameHead(asset, sub), t("Produto", "Product"), t("Prazo", "Tenor"), t("Vencimento", "Expiry")].map((x) => el("th", {}, x)),
      ...[t("Nocional (mi)", "Notional (m)")].map((x) => el("th", { class: "n" }, x)), el("th", {}, t("Moeda", "Curr")), el("th", { class: "n" }, "USD (m)"), el("th", { class: "n" }, t("Preço", "Price")), opt ? el("th", { class: "n" }, t("Prêmio", "Premium")) : null,
      upf ? el("th", { class: "n" }, t("À vista %", "Upfront %")) : null, el("th", {}, t("Execução", "Venue")), el("th", {}, t("Marcas", "Flags")))),
      el("tbody", {}, ...rows.map((r) => el("tr", {},
        el("td", { title: `${dateTime(r.time)} · id ${r.id}` }, `${r.late ? `${date(r.time.slice(0, 10))} ` : ""}${r.time.slice(11, 19)}`),
        el("td", { class: "nm" }, r.name), el("td", {}, `${r.kind}${r.option ? ` ${r.option}` : ""}`), el("td", {}, r.tenor ?? "—"), el("td", { title: r.effective ? t(`início ${date(r.effective)}`, `effective ${date(r.effective)}`) : undefined }, date(r.expiry)),
        el("td", { class: "n" }, num(r.notional / 1e6, r.notional < 1e6 ? 3 : 1), r.capped ? el("sup", { class: "sdrv-cap", title: t("Nocional com teto: o tamanho real é pelo menos este", "Capped notional: the true size is at least this") }, "+") : null),
        el("td", {}, r.ccy), el("td", { class: "n" }, r.usd == null ? "—" : num(r.usd / 1e6, 1), r.converted ? el("span", { class: "star" }, "*") : null),
        el("td", { class: "n" }, priceText(r)), opt ? el("td", { class: "n" }, r.premium == null ? "—" : `${big(r.premium, 1)} ${r.premium_ccy ?? ""}`) : null, upf ? el("td", { class: "n" }, r.upfront == null ? "—" : num(r.upfront, 3)) : null,
        el("td", { title: r.venue }, r.mic || "—"),
        el("td", { class: "fl" }, ...FLAGS.filter(([k]) => r[k]).map(([, a, b]) => el("span", { title: tl(b) }, tl(a))), r.event && r.event !== "TRAD" ? el("span", { title: t("Evento", "Event") }, r.event) : null)))));
  }

  function paintTape() {
    const d = tapeInfo;
    const name = tapeName || f.name;
    const hd = boxHead(null, `${t("Negócios", "Trades")} — ${name || subName(asset, sub)} · ${date(d?.day)}${d?.partial ? t(" (aberta)", " (open)") : ""}`);
    if (tapeName) hd.append(el("button", { type: "button", class: "sdrv-more", onclick: () => { tapeName = ""; void refresh(); } }, t("× todos os instrumentos", "× all instruments")));
    if (d?.state === "no_tape") {
      const b = el("button", { type: "button", class: "btn primary", onclick: () => void startLoad({ asset, tape_day: d.day }) }, t(`Carregar os negócios de ${date(d.day)}, ~${mbs(d.approx_bytes)} MB`, `Load the trades of ${date(d.day)}, ~${mbs(d.approx_bytes)} MB`));
      fill(body, hd, el("div", { class: "sdrv-empty" }, el("p", {}, t(`A lista de negócios fica guardada para as últimas ${stat?.settings?.tape_days ?? 5} sessões (Ajustes).`, `The trade tape is kept for the last ${stat?.settings?.tape_days ?? 5} sessions (Settings).`)), b), suggestions());
      return;
    }
    const more = d && tapeRows.length < d.total ? el("button", { type: "button", class: "btn sm", onclick: () => { void refreshTape(++seq, tapeRows.length); } }, t(`Mais (${num(tapeRows.length, 0)} de ${num(d.total, 0)})`, `More (${num(tapeRows.length, 0)} of ${num(d.total, 0)})`)) : null;
    fill(body, hd,
      el("div", { class: "sdrv-tapewrap" }, tapeRows.length ? tapeTable(tapeRows) : el("div", { class: "empty" }, t("Nenhum negócio com estes filtros nesta sessão.", "No trades match these filters in this session."))),
      el("div", { class: "sdrv-tapefoot" }, el("span", {}, t(`${num(d?.total ?? 0, 0)} negócios`, `${num(d?.total ?? 0, 0)} trades`)), more,
        el("span", { class: "dim" }, t("C compensado · B bloco · P pacote · PB prime brokerage · OTR on the run · L executado em dia anterior · + teto · * convertido", "C cleared · B block · P package · PB prime brokerage · OTR on the run · L executed earlier · + capped · * converted"))),
      suggestions());
  }

  /** The row's icon: its volume history and latest trades in a dialog. */
  function dialog(name: string) {
    const content = el("div", { class: "sdrv-dlg" }, el("div", { class: "skeleton", "aria-busy": "true" }, el("div"), el("div")));
    const title = `${name || "Total"} · ${tl(ASSET_NAMES[asset])} ${subName(asset, sub)}`;
    const close = chartDialog(v, title, content, [el("button", { type: "button", onclick: () => { close(); openTape(name); } }, t("Abrir em Negócios", "Open in Trades"))]);
    void (async () => {
      try {
        const [h, tr] = await Promise.all([
          api(`/api/sdr/history?${baseQuery({ name: name || f.name || undefined })}`, { signal: v.signal }),
          api(`/api/sdr/trades?${baseQuery({ name: name || f.name || undefined, n: undefined, limit: 50 })}`, { signal: v.signal }),
        ]);
        const obs = ((h.obs ?? []) as Obs[]).slice(-63);
        const chart = obs.length ? plot(v, {
          key: ["hist", asset, sub, name || f.name || "Total"].join("|"), n: obs.length, band: true, max: (a, b) => Math.max(0, ...obs.slice(a, b + 1).map((o) => o.usd)), fmt: (x) => big(x, 1), xOf: (i) => obs[i].day,
          label: (i) => `${obs[i].day.slice(8)}/${obs[i].day.slice(5, 7)}`, legend: legendRow([["s", "SEF"], ["o", t("Fora de plataforma", "Off facility")], ["m", t("MTF / outras", "MTF / other")]]),
          read: (i) => `${date(obs[i].day)}  US$ ${big(obs[i].usd, 2)} · ${num(obs[i].trades, 0)} ${t("negócios", "trades")}`,
          paint: (c) => {
            const w = Math.min(34, c.step * 0.66);
            for (let i = c.from; i <= c.to; i++) {
              let base = 0;
              for (const [k, fillc] of [["sef", "var(--sdrv-at)"], ["off", "var(--sdrv-day)"], ["other", "var(--series-7)"]] as const) {
                const val = obs[i][k] ?? 0;
                if (!val) continue;
                c.add("rect", { x: c.x(i) - w / 2, y: c.y(base + val), width: w, height: Math.max(0, c.y(base) - c.y(base + val)), fill: fillc, stroke: "var(--bb-amber)", "stroke-width": 0.6 });
                base += val;
              }
            }
          },
        }) : el("div", { class: "empty" }, t("Sem histórico carregado.", "No history loaded."));
        fill(content, boxHead(null, t("Volume por sessão (US$)", "Volume per session (USD)")), chart,
          boxHead(null, tr.state === "no_tape" ? t("Negócios: lista desta sessão não está guardada", "Trades: the tape of this session is not kept") : t(`Negócios de ${date(tr.day)} (${num(Math.min(50, tr.total), 0)} de ${num(tr.total, 0)})`, `Trades of ${date(tr.day)} (${num(Math.min(50, tr.total), 0)} of ${num(tr.total, 0)})`)),
          tr.rows?.length ? el("div", { class: "sdrv-tapewrap" }, tapeTable(tr.rows)) : null,
          el("p", { class: "sdrv-foot" }, `${srcText(tr.source)} · ${dateTime(tr.ingested_at)}`));
      } catch (e) {
        if ((e as any)?.name === "AbortError") return;
        fill(content, el("div", { class: "err", role: "alert" }, e instanceof Error ? e.message : String(e)));
      }
    })();
  }

  // ---------------------------------------------------------------- 97) export, 98) settings

  function meta(): string[] {
    const files = (vol?.files ?? []).map((x: any) => x.url).filter(Boolean);
    return [`${vol?.source ?? "DTCC SDR"}`, ...files, `${t("sessão", "session")} ${vol?.day ?? ""}${vol?.partial ? ` (${t("aberta até", "open to")} ${vol.at_label} UTC)` : ""} · ${t("lido", "loaded")} ${vol?.ingested_at ?? ""}`,
      `${asset} / ${sub} · ${Object.entries({ ...f, ...set }).map(([k, x]) => `${k}=${x}`).join(" ")}`,
      t("nocionais com teto contam pelo teto (mínimo)", "capped notionals count at the cap (lower bound)")];
  }

  function tableExport(): ExportData | null {
    if (vol?.state !== "ready") return null;
    const rows = [{ ...vol.total, name: "Total", ccy: "USD" }, ...sortRows(vol.rows as any[], sort)];
    return { name: `sdrv_${asset}_${sub}_${vol.day}`,
      header: [nameHead(asset, sub), t("Moeda", "Curr"), "USD", t("Moeda local", "Local"), "Vol %", t("Negócios", "Trades"), "AVAT", t("Média diária USD", "Avg daily USD"), t("Média até o horário USD", "Avg at time USD"), t("USD até o horário", "USD to time"), t("USD com teto", "Capped USD"), t("Negócios com teto", "Capped trades"), t("USD convertido", "Converted USD"), "SEF USD", t("Fora de plataforma USD", "Off facility USD")],
      rows: rows.map((r: any) => [r.name, r.ccy, r.usd, r.local ?? null, r.share, r.trades, r.avat, r.avg_daily, r.avg_at, r.at_usd, r.capped_usd, r.capped_trades, r.converted_usd, r.sef_usd, r.off_usd]) };
  }
  function histExport(): ExportData {
    const all = (hist?.obs ?? []) as Obs[];
    return { name: `sdrv_${asset}_${sub}_${(sel || f.name || "total").replace(/\W+/g, "_")}_history`, header: [t("Sessão", "Session"), "USD", t("Negócios", "Trades"), t("USD com teto", "Capped USD"), "SEF", t("Fora", "Off"), t("Outras", "Other"), t("Aberta", "Open")],
      rows: all.map((o) => [o.day, o.usd, o.trades, o.capped_usd ?? null, o.sef ?? null, o.off ?? null, o.other ?? null, o.partial ? 1 : 0]) };
  }
  function tapeExport(): ExportData {
    return { name: `sdrv_${asset}_${sub}_${tapeInfo?.day ?? ""}_trades`, header: ["id", "time_utc", "name", "product", "tenor", "effective", "expiry", "notional", "ccy", "usd", "capped", "price", "price_kind", "premium", "premium_ccy", "upfront_pct", "mic", "venue", "cleared", "block", "package", "prime_brokerage", "event"],
      rows: tapeRows.map((r) => [r.id, r.time, r.name, r.kind, r.tenor, r.effective, r.expiry, r.notional, r.ccy, r.usd, r.capped ? 1 : 0, r.price, r.price_kind, r.premium, r.premium_ccy, r.upfront, r.mic, r.venue, r.cleared ? 1 : 0, r.block ? 1 : 0, r.package ? 1 : 0, r.pb ? 1 : 0, r.event]) };
  }
  function avatExport(): ExportData {
    return { name: `sdrv_${asset}_${sub}_${(today ?? intra)?.day ?? vol?.day}_hours`, header: [t("Hora UTC", "UTC time"), "SEF", t("Fora", "Off"), t("Outras", "Other"), t("Negócios", "Trades"), t("Média", "Mean")],
      rows: (((today ?? intra)?.slots ?? []) as Slot[]).map((s) => [s.time, s.sef, s.off, s.other, s.trades, s.avg]) };
  }

  function exportItems(): MenuItem[] {
    const ready = vol?.state === "ready";
    const out = (d: ExportData | null) => { if (d) downloadCsv(d, meta()); };
    return [
      { label: t("Tabela de instrumentos (CSV)", "Instrument table (CSV)"), run: () => out(tableExport()), disabled: !ready },
      { label: t("Volumes históricos (CSV)", "Historical volumes (CSV)"), run: () => out(histExport()), disabled: !hist?.obs?.length },
      { label: t("Meias horas da sessão (CSV)", "Half hours of the session (CSV)"), run: () => out(avatExport()), disabled: !(today ?? intra)?.slots },
      { label: t("Negócios na tela (CSV)", "Trades on screen (CSV)"), run: () => out(tapeExport()), disabled: !tape || !tapeRows.length },
    ];
  }

  function settingsDialog() {
    const pickOne = <T extends string>(label: string, value: T, options: [T, string][], change: (x: T) => void) => {
      const s = el("select", { class: "bb-amber-input", "aria-label": label }, ...options.map(([k, text]) => el("option", { value: k, selected: k === value ? true : undefined }, text))) as HTMLSelectElement;
      s.addEventListener("change", () => change(s.value as T));
      return el("label", { class: "sdrv-set" }, el("span", {}, label), s);
    };
    const tick = (label: string, on: boolean, change: (x: boolean) => void) => el("label", { class: "sdrv-set" }, el("span", {}, label), (() => {
      const c = el("input", { type: "checkbox", checked: on ? true : undefined, "aria-label": label }) as HTMLInputElement;
      c.addEventListener("change", () => change(c.checked));
      return c;
    })());
    const three = (key: "cleared" | "block" | "package" | "pb", label: string, no: string, only: string) => pickOne<Tri>(label, set[key], [["all", t("Incluir", "Include")], ["no", no], ["only", only]], (x) => setSettings({ [key]: x } as Partial<Settings>));
    const keepDays = stat?.settings?.keep_days ?? 130, tapeDays = stat?.settings?.tape_days ?? 5;
    const retention = async (body1: Record<string, number>) => {
      try { stat = await post("/api/sdr/settings", body1); void refresh(); } catch (e) { toast(e instanceof Error ? e.message : String(e)); }
    };
    const days = (label: string, cur: number, list: number[], key: string) => pickOne(label, String(cur), [...new Set([...list, cur])].sort((x, y) => x - y).map((n): [string, string] => [String(n), t(`${n} sessões`, `${n} sessions`)]), (x) => void retention({ [key]: Number(x) }));
    const content = el("div", { class: "sdrv-dlg sdrv-sets" },
      boxHead(null, t("O que conta no volume", "What counts in the volume")),
      pickOne(t("Moeda dos volumes", "Currency of the volumes"), set.unit, [["usd", t("Dólar", "USD")], ["local", t("Moeda local", "Local currency")]], (x) => setSettings({ unit: x })),
      three("cleared", t("Compensação em câmara", "Clearing"), t("Só bilaterais", "Bilateral only"), t("Só compensados", "Cleared only")),
      three("block", t("Blocos", "Blocks"), t("Sem blocos", "Leave out"), t("Só blocos", "Only blocks")),
      three("package", t("Pacotes", "Packages"), t("Sem pacotes", "Leave out"), t("Só pacotes", "Only packages")),
      three("pb", "Prime brokerage", t("Sem prime brokerage", "Leave out"), t("Só prime brokerage", "Only prime brokerage")),
      tick(t("Incluir executados em dia anterior (reportados depois)", "Include trades executed on an earlier day (reported late)"), set.late, (x) => setSettings({ late: x })),
      tick(t("Incluir novação, compressão e exercício", "Include novation, compression and exercise"), set.events, (x) => setSettings({ events: x })),
      pickOne(t("Média do AVAT", "AVAT average"), String(set.n), [5, 10, 20, 60].map((n): [string, string] => [String(n), t(`${n} sessões anteriores`, `${n} previous sessions`)]), (x) => setSettings({ n: Number(x) })),
      boxHead(null, t("Carga e disco", "Loading and disk")),
      pickOne<Settings["auto"]>(t("Ao abrir o painel", "When the panel opens"), set.auto, [["off", t("Não carregar sozinho", "Do not load by itself")], ["eod", t("Carregar novas sessões", "Load new sessions")], ["intraday", t("Novas sessões e hoje (a cada 10 min)", "New sessions and today (every 10 min)")]],
        (x) => { set = { ...set, auto: x }; keep({ set }); if (x !== "off") void autoLoad(); }),
      days(t("Totais guardados", "Totals kept"), keepDays, [65, 130, 260, 520], "keep_days"),
      days(t("Negócios guardados", "Trade tape kept"), tapeDays, [1, 5, 10, 20], "tape_days"),
      el("p", { class: "sdrv-foot" }, t(`Base local: ${mbs(stat?.db_bytes ?? 0)} MB (dados públicos da DTCC). "+" marca nocional com teto: conta pelo teto, então o volume é um mínimo.`, `Local base: ${mbs(stat?.db_bytes ?? 0)} MB (public DTCC data). "+" marks a capped notional: it counts at the cap, so the volume is a lower bound.`)));
    const close = chartDialog(v, t("Ajustes do SDRV", "SDRV settings"), content, [
      el("button", { type: "button", onclick: () => { close(); reset(); } }, t("Restaurar", "Reset")),
      el("button", { type: "button", onclick: () => { close(); confirmClear(); } }, t("Apagar os dados locais…", "Delete the local data…")),
    ]);
  }

  function reset() {
    set = { ...DEFAULT_SETTINGS };
    norm = cumul = false;
    period = "1M";
    avatMode = "row";
    sort = { key: "usd", dir: -1 };
    f = { ...NO_FILTERS };
    day = sel = from = to = "";
    save(KEY, { asset, subs: { [asset]: sub } });
    void refresh();
  }

  function confirmClear() {
    const close = chartDialog(v, t("Apagar os dados locais", "Delete the local data"), el("div", { class: "sdrv-dlg" }, el("p", {}, t(`Apaga os ${mbs(stat?.db_bytes ?? 0)} MB de volumes guardados (dados públicos, podem ser baixados de novo).`, `Deletes the ${mbs(stat?.db_bytes ?? 0)} MB of stored volumes (public data, can be downloaded again).`))),
      [el("button", { type: "button", onclick: async () => { close(); try { stat = await post("/api/sdr/clear", {}); vol = hist = intra = today = null; tapeRows = []; void refresh(); } catch (e) { toast(e instanceof Error ? e.message : String(e)); } } }, t("Apagar", "Delete"))]);
  }

  // every const above is set: paint and load
  fill(body, el("div", { class: "skeleton", "aria-busy": "true" }, el("div"), el("div", { style: { width: "70%" } })));
  paintTabs();
  const timer = window.setInterval(() => { if (!document.hidden && set.auto === "intraday") void autoLoad(); }, AUTO_EVERY);
  v.onDispose(() => window.clearInterval(timer));
  return start();
}
