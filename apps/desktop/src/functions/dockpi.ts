// KPI · GUID · COV · LITI — what the AI read in a company's own releases and reports, one screen opened on four tabs.
// Worker dockpi.py: GET /api/dockpi/<ticker> (never spends: documents, checked facts with quote and source, AI state)
// and POST /api/dockpi/read (one model call per document, the user's key). The screen starts one reading by itself only
// when a company has nothing read at all (ai.state "missing", readings 0); every other reading is a click.
// POST /api/dockpi/figures reads the charts and maps of one PDF, always on a click and after the cost ceiling is shown.
//   KPI <TICKER> · GUID <TICKER> · COV <TICKER> · LITI <TICKER>
import "./dockpi.css";
import { api, post } from "../api";
import { looksLikeTicker, register } from "../command";
import { bilingual, date, dateTime, num, t } from "../format";
import { numberKeys, tabsRow } from "../screen";
import type { ExportData, View } from "../types";
import { el, fill } from "../ui";

type Pair = [string, string];
interface Src { url: string | null; title: string | null; date: string | null; kind: string | null }
interface Doc {
  url: string | null; date: string | null; reference?: string | null; title: string | null; kind: string | null; source: string | null;
  read: boolean; kept?: number; dropped?: number; at?: string | null; model?: string | null; cost?: number | null;
  figures?: { at: string | null; kept: number; dropped: number; checked: number; pages: number; model: string | null; cost: number | null } | null;
}
type Via = "text" | "figure";
type Checked = "page_text" | "figure";
interface Point { period: string | null; value: number; date: string | null; via?: Via; page?: number; checked?: Checked }
interface Fig {
  page: number; figure: string; kind: "kpi" | "guidance" | "observation"; key: string; label: string; value: number | null; unit: string | null;
  period: string | null; basis: string; scope: string | null; text: string | null; checked: Checked; title_found: boolean; source: Src;
}
interface Estimate { pages: number; model: string; usd_max: number; allowed: boolean; reason: string | null }
/** The figure pass of one document, on this screen: asking the estimate, waiting for the confirmation, reading. */
interface FigJob { step: "estimating" | "confirm" | "reading" | "error"; est?: Estimate; error?: string; again: boolean }
interface Kpi {
  key: string; label: string; scope: string | null; basis: "stock" | "flow" | "change"; unit: string | null; value: number; period: string | null;
  quote: string; source: Src; previous: { value: number; period: string | null } | null; change: number | null; series: Point[];
  via?: Via; page?: number; figure?: string; checked?: Checked;
}
interface Guid { metric: string; period: string | null; low: number | null; high: number | null; unit: string | null; status: string; quote: string; source: Src }
interface Ev { kind: string; what: string; where: string | null; when: string | null; quote: string; source: Src }
interface Cov { metric: string; limit: number | null; actual: number | null; comparison: "max" | "min" | "unknown"; test_date: string | null; quote: string; source: Src }
interface Lit { matter: string; amount: number | null; unit: string | null; likelihood: string; quote: string; source: Src }
interface Take { text: string; quote: string; source: Src }
interface Country { name: string; new?: boolean; units?: number; units_opened?: number; members?: number; period?: string | null; quote?: string; source?: Src }
interface Ai { state: "disabled" | "empty" | "missing" | "running" | "ready" | "error"; reason?: string; error?: string; model?: string | null; cost?: number | null; kept?: number; dropped?: number; at?: string | null }
interface Payload {
  ticker: string; security: { ticker?: string; name?: string | null } | null; documents: Doc[]; kpis: Kpi[]; guidance: Guid[]; events: Ev[];
  covenants: Cov[]; litigation: Lit[]; takeaways: Take[]; countries: Country[]; figures?: Fig[]; readings: number; ai: Ai; keys: Record<string, Pair>;
  note: string | Pair | null; errors?: string[]; fixture?: boolean;
}

const TABS = ["resumo", "kpis", "guidance", "events", "covenants", "litigation", "documents", "figures"] as const;
type Tab = (typeof TABS)[number];
const TAB_LABEL: Record<Tab, Pair> = {
  resumo: ["Resumo", "Summary"], kpis: ["KPIs", "KPIs"], guidance: ["Guidance", "Guidance"], events: ["Eventos", "Events"],
  covenants: ["Covenants", "Covenants"], litigation: ["Contingências", "Contingencies"], documents: ["Documentos", "Documents"],
  figures: ["Figuras", "Figures"],
};
const BASIS: Record<string, Pair> = { stock: ["estoque", "stock"], flow: ["fluxo", "flow"], change: ["variação", "change"] };
const GUID_STATUS: Record<string, [Pair, string]> = {
  new: [["novo", "new"], "info"], reiterated: [["reiterado", "reiterated"], ""], revised: [["revisado", "revised"], "warn"],
  withdrawn: [["retirado", "withdrawn"], "error"],
};
const EVENT_KIND: Record<string, Pair> = {
  new_country: ["Novo país", "New country"], opening: ["Abertura", "Opening"], closure: ["Fechamento", "Closure"],
  acquisition: ["Aquisição", "Acquisition"], divestiture: ["Venda de ativo", "Divestiture"], new_product: ["Novo produto", "New product"],
  contract: ["Contrato", "Contract"], capacity: ["Capacidade", "Capacity"], management: ["Administração", "Management"],
  financing: ["Financiamento", "Financing"], other: ["Outro", "Other"],
};
const LIKELIHOOD: Record<string, [Pair, string]> = {
  probable: [["provável", "probable"], "error"], possible: [["possível", "possible"], "warn"], remote: [["remota", "remote"], ""],
  unknown: [["não classificada", "not classified"], "manual"],
};
const DOC_KIND: Record<string, Pair> = {
  release: ["Release de resultados", "Earnings release"], report: ["Relatório trimestral/anual", "Quarterly/annual report"],
  presentation: ["Apresentação", "Presentation"], event: ["Fato relevante / evento", "Material fact / event"],
};
/** KPI keys where a higher number is not good news: the change is shown without a direction colour. */
const NEUTRAL = new Set(["units_closed", "churn", "npl"]);

const SVGNS = "http://www.w3.org/2000/svg";
const fold = (s: string | null | undefined) => (s ?? "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase().trim();
const safeUrl = (u: string | null | undefined) => (u && /^https?:\/\//i.test(u) ? u : null);
const lbl = (m: Record<string, Pair>, k: string | null | undefined) => (k && m[k] ? t(...m[k]) : k || "—");
/** The decimals a number was stated with (up to 3), so 1743 reads "1.743" and 5.2 reads "5,2". */
const decimals = (v: number) => (Number.isInteger(v) ? 0 : Math.min(3, /\.(\d+)$/.exec(String(Math.abs(v)))?.[1].length ?? 2));
const val = (v: number | null | undefined, digits?: number) => (v == null ? "—" : num(v, digits ?? decimals(v)));
const withUnit = (v: number | null | undefined, unit: string | null | undefined) => (v == null ? "—" : unit ? `${val(v)} ${unit}` : val(v));
const signed = (v: number, digits: number) => `${v > 0 ? "+" : ""}${num(v, digits)}`;
const usd = (v: number | null | undefined) => (v == null ? "—" : `US$ ${num(v, 3)}`);

/** "2026-Q3" → "3T26" / "Q3 2026"; halves, years, months and dates alike; "—" without a period. */
function period(p: string | null | undefined): string {
  if (!p) return "—";
  let m = /^(\d{4})-Q([1-4])$/.exec(p);
  if (m) return t(`${m[2]}T${m[1].slice(2)}`, `Q${m[2]} ${m[1]}`);
  m = /^(\d{4})-H([12])$/.exec(p);
  if (m) return t(`${m[2]}S${m[1].slice(2)}`, `H${m[2]} ${m[1]}`);
  m = /^(\d{4})-(\d{2})$/.exec(p);
  if (m) return t(`${m[2]}/${m[1]}`, p);
  return /^\d{4}-\d{2}-\d{2}$/.test(p) ? date(p) : p;
}

/** The change of a stock KPI, in its own unit (percentage points when the unit is "%"). */
function changeText(k: Kpi): string {
  if (k.change == null || !k.previous) return "—";
  const d = Math.max(decimals(k.value), decimals(k.previous.value));
  return `${signed(k.change, d)}${k.unit === "%" ? " pp" : ""}`;
}
const changeDir = (k: Kpi) => (!k.change || NEUTRAL.has(k.key) ? "" : k.change > 0 ? "up" : "down");

/** Headroom of a covenant: only with both numbers and a known direction. */
function headroom(c: Cov): { value: number; ok: boolean; digits: number } | null {
  if (c.limit == null || c.actual == null || (c.comparison !== "max" && c.comparison !== "min")) return null;
  const digits = Math.max(decimals(c.limit), decimals(c.actual));
  const value = Number((c.comparison === "max" ? c.limit - c.actual : c.actual - c.limit).toFixed(digits));
  return { value, ok: value >= 0, digits };
}
const limitText = (c: Cov) => (c.limit == null ? "—" : `${c.comparison === "max" ? "≤ " : c.comparison === "min" ? "≥ " : ""}${val(c.limit)}`);
const rangeText = (g: Guid) => {
  if (g.low == null && g.high == null) return "—";
  const r = g.low === g.high || g.high == null ? val(g.low ?? g.high) : g.low == null ? val(g.high) : `${val(g.low)} – ${val(g.high)}`;
  return g.unit ? `${r} ${g.unit}` : r;
};

function sparkline(points: Point[]): SVGElement {
  const W = 64, H = 16, P = 2;
  const ys = points.map((p) => p.value);
  const lo = Math.min(...ys), hi = Math.max(...ys);
  const X = (i: number) => P + (i / (points.length - 1)) * (W - 2 * P);
  const Y = (v: number) => (hi === lo ? H / 2 : P + (1 - (v - lo) / (hi - lo)) * (H - 2 * P));
  const make = (tag: string, attrs: Record<string, string | number>) => {
    const e = document.createElementNS(SVGNS, tag);
    for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, String(v));
    return e;
  };
  const mark = (p: Point) => (p.via === "figure" ? ` (${t("fig. p.", "fig. p.")} ${p.page}, ${p.checked === "page_text" ? t("conferido", "checked") : t("não conferido", "not checked")})` : "");
  const text = points.map((p) => `${period(p.period)}: ${val(p.value)}${mark(p)}`).join(" · ");
  const svg = make("svg", { class: "dkp-spark", width: W, height: H, viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": text });
  const title = make("title", {});
  title.textContent = text;
  svg.append(title, make("polyline", { points: points.map((p, i) => `${X(i).toFixed(1)},${Y(p.value).toFixed(1)}`).join(" ") }));
  // text points: only the last is drawn (filled); figure points are all drawn, hollow
  points.forEach((p, i) => {
    const hollow = p.via === "figure";
    if (hollow || i === points.length - 1) {
      svg.append(make("circle", { class: hollow ? "dkp-hollow" : "", cx: X(i).toFixed(1), cy: Y(p.value).toFixed(1), r: 1.8 }));
    }
  });
  return svg;
}

/** The document a fact came from: its date and a link to it. */
function srcLink(s: Src | null | undefined): HTMLElement {
  if (!s) return el("span", { class: "dkp-m" }, "—");
  const u = safeUrl(s.url);
  const text = date(s.date);
  return el("span", { class: "dkp-src", title: s.title ?? "" },
    u ? el("a", { href: u, target: "_blank", rel: "noopener", "aria-label": `${s.title ?? t("documento", "document")} ${text}` }, `${text} ↗`) : text);
}
/** Where a figure number came from, in words (it has no quoted sentence). */
const figureText = (k: { figure?: string; page?: number; checked?: Checked }) => t(
  `lido do gráfico «${k.figure}» na p. ${k.page} — ${k.checked === "page_text" ? "conferido no texto da página" : "não conferido"}`,
  `read from the chart «${k.figure}» on p. ${k.page} — ${k.checked === "page_text" ? "checked against the page's text" : "not checked"}`);
/** The source PDF opened at a page (DOCV takes no page number, so the browser's viewer is used). */
const atPage = (u: string | null | undefined, page: number) => { const s = safeUrl(u); return s ? `${s.split("#")[0]}#page=${page}` : null; };
const quoteEl = (q: string | null | undefined) => (q ? el("q", { class: "dkp-q" }, q) : el("span", { class: "dkp-m" }, "—"));
const badge = (text: string, cls = "") => el("span", { class: `badge ${cls}`.trim() }, text);
const empty = (pt: string, en: string) => el("div", { class: "empty" }, t(pt, en));
const sect = (title: string) => el("div", { class: "sect" }, title);

/** A grid of facts: each row followed by a row with its quoted sentence, so no fact is shown without its quote. */
function factGrid(head: [string, string?][], rows: { cells: (Node | string)[]; quote: string | string[] | null | undefined; classes?: string[] }[]): HTMLElement {
  return el("div", { class: "dkp-scroll" }, el("table", { class: "grid dkp-facts" },
    el("thead", {}, el("tr", {}, ...head.map(([h, cls]) => el("th", { class: cls ?? "" }, h)))),
    el("tbody", {}, ...rows.flatMap((r) => [
      el("tr", { class: "dkp-fact" }, ...r.cells.map((c, i) => el("td", { class: `${head[i][1] ?? ""} ${r.classes?.[i] ?? ""}`.trim() }, c))),
      el("tr", { class: "dkp-qrow" }, el("td", { colspan: String(head.length) },
        ...(Array.isArray(r.quote) && r.quote.length ? r.quote.flatMap((q) => [quoteEl(q), " "]) : [quoteEl(Array.isArray(r.quote) ? null : r.quote)]))),
    ]))));
}

/** Companies whose first reading this window already asked for (never asked twice by itself), and those in flight. */
const autoTried = new Set<string>();
const inFlight = new Set<string>();

async function render(v: View, fn: string, first: Tab) {
  v.subtitle(t("Leitura por IA dos documentos", "AI reading of the documents"));
  v.tool.replaceChildren();
  const sig = v.signal;
  const start = (v.ctx.security ?? v.ctx.tails[0] ?? "").toUpperCase();
  const field = el("input", { class: "field dkp-tk", value: start, placeholder: "SMFT3 · AAPL.US", "aria-label": "Ticker", spellcheck: "false" }) as HTMLInputElement;
  const go = () => {
    const tk = field.value.trim().toUpperCase();
    if (!looksLikeTicker(tk)) { field.focus(); field.select(); return; }
    // function first: "LITI <TICKER>" must not be read the other way round when the ticker is itself a mnemonic
    v.run(`${fn} ${tk}`);
  };
  field.addEventListener("keydown", (e) => { if (e.key === "Enter") go(); });
  const info = el("div", { class: "dkp-info" });
  const tabsHost = el("div", { class: "dkp-tabs" });
  const out = el("div", { class: "dkp-out", role: "tabpanel" });
  const st = {
    d: null as Payload | null, tab: first, open: new Set<string>(),
    reading: null as string | null,   // url of the document being read by this screen ("" = the latest)
    readErr: "", readOff: "",         // the last POST's error, and its {disabled: reason}
    fig: new Map<string, FigJob>(),   // the figure pass, by document url
  };
  let seq = 0;
  let stopPoll: (() => void) | null = null;

  const openFn = (name: string) => {
    const security = st.d?.ticker ?? start;
    if (v.newTab) v.newTab({ fn: name, tails: [], security });
    else v.run(`${security} ${name}`);
  };
  const refresh = () => { st.readErr = ""; st.readOff = ""; void load(); };
  const refreshBtn = el("button", { type: "button", class: "btn sm ghost", onclick: refresh }, t("Atualizar", "Refresh")) as HTMLButtonElement;
  const bar = el("div", { class: "dkp-bar" }, el("span", { class: "dkp-lbl" }, "Ticker"), field,
    el("button", { type: "button", class: "btn primary", onclick: go }, t("▶ Abrir", "▶ Open")), refreshBtn, el("span", { class: "dkp-fill" }),
    ...["DOCS", "CLIO", "FIN"].map((name) => el("button", { type: "button", class: "btn sm ghost", onclick: () => openFn(name) }, `${name} ›`)));
  v.body.replaceChildren(el("div", { class: "dkp" }, bar, info, tabsHost, out));

  if (!start) {
    fill(out, empty("Digite um ticker da B3 ou dos EUA (ex.: SMFT3, AAPL.US).", "Type a B3 or US ticker (e.g. SMFT3, AAPL.US)."));
    return;
  }

  const skeleton = () => el("div", { class: "skeleton", "aria-busy": "true" }, el("div"), el("div", { style: { width: "80%" } }), el("div", { style: { width: "60%" } }));

  // ------------------------------------------------------------------ data

  const load = async (silent = false): Promise<void> => {
    const my = ++seq;
    if (!silent || !st.d) {
      fill(out, el("div", { class: "note info" }, t("Buscando os documentos da empresa… (a 1ª vez pode levar um minuto)", "Fetching the company's documents… (the first time can take a minute)")), skeleton());
    }
    refreshBtn.disabled = true;
    try {
      const d = await api<Payload>(`/api/dockpi/${encodeURIComponent(start)}`, { signal: sig, timeoutMs: 180_000 });
      if (my !== seq) return;
      st.d = d;
      paint();
      status(d);
      // the first open of a company with nothing read: one reading of the latest release, without a click
      if (d.ai.state === "missing" && d.readings === 0 && !d.fixture && !autoTried.has(d.ticker)) {
        autoTried.add(d.ticker);
        void read();
      }
    } catch (e) {
      if (my !== seq || (e as any)?.name === "AbortError") return;
      const msg = e instanceof Error ? e.message : String(e);
      v.status({ badge: "error", badgeText: t("erro", "error") });
      if (silent && st.d) { st.readErr = msg; paint(); return; }
      fill(out, el("div", { class: "err", role: "alert" }, el("strong", {}, t("Falha ao consultar os documentos", "Could not load the documents")), msg,
        el("div", { class: "dkp-acts" }, el("button", { type: "button", class: "btn sm primary", onclick: () => load() }, t("Tentar de novo", "Retry")))));
    } finally {
      if (my === seq) refreshBtn.disabled = false;
    }
  };

  const read = async (url?: string, again = false): Promise<void> => {
    const d = st.d;
    if (!d || st.reading !== null || inFlight.has(d.ticker)) return;
    st.reading = url ?? "";
    st.readErr = ""; st.readOff = "";
    inFlight.add(d.ticker);
    paint();
    try {
      // no view signal: the worker goes on anyway, and the window keeps knowing when the reading ends
      const r = await post<{ disabled?: string }>("/api/dockpi/read", { ticker: d.ticker, url, refresh: again }, {}, { timeoutMs: 400_000 });
      if (r.disabled) st.readOff = bilingual(r.disabled);
    } catch (e) {
      st.readErr = e instanceof Error ? e.message : String(e);
    } finally {
      inFlight.delete(d.ticker);
      st.reading = null;
    }
    if (sig.aborted) return;
    await load(true);
  };

  // figures: the estimate first (no model call), then the reading only on Confirm
  const figBusy = () => [...st.fig.values()].some((j) => j.step === "estimating" || j.step === "reading");
  const estimate = async (url: string, again: boolean): Promise<void> => {
    const d = st.d;
    if (!d || figBusy()) return;
    st.readOff = "";
    st.fig.set(url, { step: "estimating", again });
    paint();
    try {
      const r = await post<Estimate & { disabled?: string }>("/api/dockpi/figures", { ticker: d.ticker, url, estimate: 1 }, {}, { timeoutMs: 200_000 });
      if (r.disabled) { st.readOff = bilingual(r.disabled); st.fig.delete(url); }
      else st.fig.set(url, { step: "confirm", est: r, again });
    } catch (e) {
      st.fig.set(url, { step: "error", again, error: bilingual(e instanceof Error ? e.message : String(e)) });
    }
    if (!sig.aborted) paint();
  };
  const readFigures = async (url: string, again: boolean): Promise<void> => {
    const d = st.d;
    if (!d || figBusy()) return;
    st.fig.set(url, { step: "reading", again });
    paint();
    try {
      // no view signal, like the text reading: the worker goes on anyway
      const r = await post<{ disabled?: string }>("/api/dockpi/figures", { ticker: d.ticker, url, refresh: again || undefined }, {}, { timeoutMs: 400_000 });
      if (r.disabled) st.readOff = bilingual(r.disabled);
      st.fig.delete(url);
    } catch (e) {
      st.fig.set(url, { step: "error", again, error: bilingual(e instanceof Error ? e.message : String(e)) });
    }
    if (sig.aborted) return;
    await load(true);
  };
  const cancelFig = (url: string) => { st.fig.delete(url); paint(); };

  /** The figure controls of one read document: the button for its cell, and what goes in the row under it (read state,
   *  confirmation, progress, error). */
  const figParts = (d: Payload, x: Doc): { button: HTMLElement | null; below: Node[] } => {
    const url = x.url!;
    const f = x.figures;
    const job = st.fig.get(url);
    const why = d.fixture ? t("modo fixtures", "fixtures mode")
      : d.ai.state === "disabled" ? bilingual(d.ai.reason ?? "")
      : figBusy() ? t("há uma leitura de figuras em andamento", "a figure reading is running") : "";
    const below: Node[] = [];
    let button: HTMLElement | null = null;
    if (f) {
      below.push(el("span", { class: "dkp-m" }, t(
        `figuras: ${f.kept} itens (${f.checked} conferidos no texto) · ${usd(f.cost)} · ${f.at ? date(f.at.slice(0, 10)) : "—"}`,
        `figures: ${f.kept} items (${f.checked} checked in the text) · ${usd(f.cost)} · ${f.at ? date(f.at.slice(0, 10)) : "—"}`)));
    }
    if (job?.step === "estimating") {
      below.push(el("span", { class: "dkp-m", role: "status" }, t("Calculando o custo…", "Estimating the cost…")));
    } else if (job?.step === "reading") {
      below.push(el("span", { role: "status" }, t("Lendo as figuras… (leva de 1 a 3 minutos)", "Reading the figures… (takes 1 to 3 minutes)")), skeleton());
    } else if (job?.step === "confirm" && job.est) {
      const e = job.est;
      below.push(el("div", { class: "note info dkp-confirm", role: "status" },
        e.allowed
          ? t(`Envia o PDF inteiro (${e.pages} páginas) ao modelo ${e.model}; custo máximo ≈ ${usd(e.usd_max)}. Os números lidos de gráficos que não aparecem no texto da página ficam marcados como não conferidos.`,
              `Sends the whole PDF (${e.pages} pages) to the model ${e.model}; maximum cost ≈ ${usd(e.usd_max)}. Numbers read from charts that are not in the page's text are marked as not checked.`)
          : bilingual(e.reason ?? ""),
        el("div", { class: "dkp-acts" },
          e.allowed ? el("button", { type: "button", class: "btn sm ai", disabled: figBusy(), onclick: () => readFigures(url, job.again) }, t("Confirmar", "Confirm")) : null,
          el("button", { type: "button", class: "btn sm ghost", onclick: () => cancelFig(url) }, t("Cancelar", "Cancel")))));
    } else {
      if (job?.step === "error") below.push(el("div", { class: "err", role: "alert" }, el("strong", {}, t("A leitura das figuras falhou", "The figure reading failed")), job.error ?? ""));
      button = el("button", { type: "button", class: "btn sm ai", disabled: !!why, title: why, onclick: () => estimate(url, !!f) },
        f ? t("Reler figuras", "Read figures again") : t("✦ Ler figuras", "✦ Read figures"));
    }
    return { button, below };
  };

  const status = (d: Payload) => {
    const sources = [...new Set(d.documents.map((x) => x.source).filter(Boolean))].join(" · ") || "CVM / SEC";
    const readAt = d.documents.map((x) => x.at).filter((x): x is string => !!x).sort().pop();
    v.status({ source: sources, published: d.documents.find((x) => x.read)?.date ?? null, ingested: readAt ?? d.ai.at ?? null,
               badge: d.fixture ? "fixture" : d.readings ? "fresh" : undefined, badgeText: d.fixture ? "FIXTURE" : d.readings ? t("lido", "read") : undefined });
    v.subtitle(`${d.security?.name ?? d.ticker} · ${t("leitura por IA dos documentos", "AI reading of the documents")}`);
  };

  // ------------------------------------------------------------------ AI layer

  const busy = () => st.reading !== null || (!!st.d && inFlight.has(st.d.ticker)) || st.d?.ai.state === "running";

  /** Why a reading cannot be asked for now ("" = it can). */
  const blocked = (d: Payload) => d.fixture ? t("modo fixtures", "fixtures mode")
    : st.readOff ? st.readOff
    : d.ai.state === "disabled" ? bilingual(d.ai.reason ?? "")
    : busy() ? t("há uma leitura em andamento", "a reading is running") : "";

  const readBtn = (d: Payload, label: string, url?: string, again = false) => {
    const why = blocked(d);
    return el("button", { type: "button", class: "btn sm ai", disabled: !!why, title: why, onclick: () => read(url, again) }, label);
  };

  const banners = (d: Payload): (Node | null)[] => {
    const a = d.ai;
    const how = () => el("div", { class: "note warn", role: "status" },
      el("b", {}, t("Leitura por IA desligada: ", "AI reading is off: ")), st.readOff || bilingual(a.reason ?? ""), el("br"),
      t("Para ligar: chave Anthropic em SOURCES e consentimento de IA em ASK → Ajustes.", "To turn it on: the Anthropic key in SOURCES and the AI consent in ASK → Settings."),
      el("div", { class: "dkp-acts" },
        el("button", { type: "button", class: "btn sm", onclick: () => v.run("SOURCES") }, "SOURCES ›"),
        el("button", { type: "button", class: "btn sm", onclick: () => openFn("ASK") }, "ASK ›")));
    if (busy()) {
      return [el("div", { class: "note info", role: "status" },
        t("Lendo o release com IA… (leva de 1 a 3 minutos; pode sair da tela, a leitura continua)", "Reading the release with AI… (takes 1 to 3 minutes; you can leave the screen, it keeps running)")), skeleton()];
    }
    const failed = a.state === "error" ? bilingual(a.error ?? "") : "";
    return [
      a.state === "disabled" || st.readOff ? how() : null,
      st.readErr && st.readErr !== failed ? el("div", { class: "err", role: "alert" }, el("strong", {}, t("A leitura falhou", "The reading failed")), st.readErr) : null,
      a.state === "error" ? el("div", { class: "err", role: "alert" },
        el("strong", {}, t("A leitura do documento mais recente falhou", "Reading the latest document failed")), failed,
        a.at ? el("span", { class: "dkp-m" }, ` · ${dateTime(a.at)}`) : null,
        el("div", { class: "dkp-acts" }, readBtn(d, t("✦ Tentar de novo", "✦ Try again")))) : null,
      a.state === "empty" && !d.readings ? empty("Nenhum release ou relatório encontrado para ler.", "No release or report found to read.") : null,
      a.state === "missing" ? el("div", { class: "note info" },
        d.readings ? t("O documento mais recente ainda não foi lido. ", "The latest document has not been read yet. ")
                   : t("Nada lido ainda. ", "Nothing read yet. "),
        readBtn(d, t("✦ Ler com IA", "✦ Read with AI"))) : null,
    ];
  };

  // ------------------------------------------------------------------ tabs

  const keyLabel = (d: Payload, key: string) => (d.keys[key] ? t(...d.keys[key]) : key);
  const nameOf = (d: Payload, k: Kpi) => (k.key === "other" ? k.label : keyLabel(d, k.key));
  const headline = (d: Payload) => {
    const whole = d.kpis.filter((k) => !k.scope && k.basis !== "change");
    return (whole.length ? whole : d.kpis).slice(0, 8);
  };

  const summary = (d: Payload): HTMLElement[] => {
    if (!d.takeaways.length && !d.kpis.length && !d.countries.length) return [empty("A leitura não trouxe destaques.", "The reading found no highlights.")];
    const tiles = headline(d).map((k) => el("div", { class: "kpi dkp-tile" },
      el("div", { class: "kpi-l", title: k.label }, `${nameOf(d, k)}${k.scope ? ` · ${k.scope}` : ""}`),
      el("div", { class: "kpi-v", title: withUnit(k.value, k.unit) }, val(k.value), k.unit ? el("small", {}, ` ${k.unit}`) : null),
      el("div", { class: "kpi-f" }, `${period(k.period)} · ${lbl(BASIS, k.basis)}`,
        k.change != null ? el("span", { class: changeDir(k) }, ` · ${changeText(k)}`)
          : k.previous ? ` · ${t("antes", "before")} ${val(k.previous.value)} (${period(k.previous.period)})` : ""),
      k.via === "figure" ? el("div", { class: "dkp-clamp", title: figureText(k) }, badge("fig.", k.checked === "page_text" ? "info" : "warn"), " ", el("span", { class: "dkp-m" }, figureText(k)))
        : el("div", { class: "dkp-clamp", title: k.quote }, quoteEl(k.quote)),
      el("div", { class: "kpi-f" }, srcLink(k.source))));
    const countryRows = d.countries.map((c) => {
      // the sentences behind the row: the new-country event and each count of that scope, with their documents
      const facts = d.kpis.filter((k) => fold(k.scope) === fold(c.name) && k.basis !== "change" && (k.key === "units" || k.key === "units_opened" || k.key === "members"));
      const sources = [c.source, ...facts.map((k) => k.source)].filter((x): x is Src => !!x);
      const unique = [...new Map(sources.map((x) => [x.url ?? x.date, x])).values()];
      return {
        cells: [el("span", {}, c.name, c.new ? el("span", {}, " ", badge(t("novo", "new"), "info")) : null),
          val(c.units), val(c.units_opened), val(c.members), period(c.period),
          unique.length ? el("span", {}, ...unique.flatMap((x) => [srcLink(x), " "])) : srcLink(null)],
        quote: [...new Set([c.quote, ...facts.filter((k) => k.via !== "figure").map((k) => k.quote)].filter((x): x is string => !!x))],
      };
    });
    return [
      tiles.length ? el("div", { class: "kpis" }, ...tiles) : null,
      d.takeaways.length ? sect(t("Destaques", "Takeaways")) : null,
      d.takeaways.length ? el("ul", { class: "dkp-takes" }, ...d.takeaways.map((x) =>
        el("li", {}, el("div", {}, x.text), el("div", { class: "dkp-cite" }, quoteEl(x.quote), " ", srcLink(x.source))))) : null,
      d.countries.length ? sect(t("Onde opera (países e recortes citados)", "Where it operates (countries and scopes cited)")) : null,
      d.countries.length ? factGrid([[t("País / recorte", "Country / scope")], [t("Unidades", "Units"), "n"], [t("Aberturas", "Openings"), "n"],
        [t("Clientes", "Members"), "n"], [t("Período", "Period")], [t("Documento", "Document")]], countryRows) : null,
    ].filter(Boolean) as HTMLElement[];
  };

  const kpiTable = (d: Payload): HTMLElement[] => {
    if (!d.kpis.length) return [empty("Nenhum indicador operacional nos documentos lidos.", "No operating indicator in the documents read.")];
    const head: [string, string?][] = [[""], [t("Indicador", "Indicator")], [t("Recorte", "Scope")], [t("Base", "Basis")], [t("Valor", "Value"), "n"],
      [t("Período", "Period")], [t("Anterior", "Previous"), "n"], [t("Variação", "Change"), "n"], [t("Histórico", "History")]];
    const rows: HTMLElement[] = [];
    let group = "";
    for (const k of d.kpis) {
      const g = keyLabel(d, k.key);
      if (g !== group) {
        group = g;
        rows.push(el("tr", { class: "dkp-group" }, el("td", { colspan: String(head.length) }, g)));
      }
      const id = [k.key, k.label, k.scope, k.basis, k.unit].join("|");
      const fig = k.via === "figure";
      const detail = el("tr", { class: "dkp-qrow" }, el("td", { colspan: String(head.length) },
        fig ? el("span", { class: k.checked === "page_text" ? "dkp-m" : "dkp-warn" }, figureText(k)) : quoteEl(k.quote), " ",
        el("span", { class: "dkp-m" }, k.source.title ? `${k.source.title} · ` : ""), srcLink(k.source)));
      detail.hidden = !st.open.has(id);
      const btn = el("button", { type: "button", class: "btn sm ghost dkp-exp", "aria-expanded": String(!detail.hidden),
        "aria-label": `${fig ? t("Origem na figura", "Figure source") : t("Trecho citado", "Quoted sentence")}: ${k.label}`,
        onclick: () => {
          detail.hidden = !detail.hidden;
          if (detail.hidden) st.open.delete(id); else st.open.add(id);
          btn.setAttribute("aria-expanded", String(!detail.hidden));
          btn.textContent = detail.hidden ? "▸" : "▾";
        } }, detail.hidden ? "▸" : "▾");
      rows.push(el("tr", { title: fig ? figureText(k) : `“${k.quote}”` },
        el("td", {}, btn), el("td", {}, k.label, fig ? el("span", {}, " ", badge("fig.", k.checked === "page_text" ? "info" : "warn")) : null), el("td", {}, k.scope ?? t("Consolidado", "Whole company")),
        el("td", { class: "dkp-m" }, lbl(BASIS, k.basis)),
        el("td", { class: "n" }, withUnit(k.value, k.unit)), el("td", {}, period(k.period)),
        el("td", { class: "n" }, k.previous ? `${val(k.previous.value)} (${period(k.previous.period)})` : "—"),
        el("td", { class: `n ${changeDir(k)}`.trim() }, changeText(k)),
        el("td", {}, k.series.length > 1 ? sparkline(k.series) : el("span", { class: "dkp-m" }, "—"))), detail);
    }
    return [el("div", { class: "dkp-scroll" }, el("table", { class: "grid dkp-kpis" },
      el("thead", {}, el("tr", {}, ...head.map(([h, cls]) => el("th", { class: cls ?? "" }, h)))), el("tbody", {}, ...rows))),
      el("div", { class: "note" }, t("▸ mostra o trecho citado e o documento. “fig.” = valor lido de um gráfico (pontos vazados no histórico). Variação só para estoques (diferença contra o período anterior lido).",
                                     "▸ shows the quoted sentence and the document. “fig.” = value read from a chart (hollow points in the history). Change only for stocks (difference against the previous period read)."))];
  };

  const guidance = (d: Payload): HTMLElement[] => d.guidance.length
    ? [factGrid([[t("Meta / projeção", "Metric")], [t("Período", "Period")], [t("Faixa ou valor", "Range or value"), "n"], [t("Situação", "Status")], [t("Documento", "Document")]],
        d.guidance.map((g) => {
          const s = GUID_STATUS[g.status];
          return { cells: [g.metric, period(g.period), rangeText(g), badge(s ? t(...s[0]) : g.status, s?.[1]), srcLink(g.source)], quote: g.quote };
        }))]
    : [empty("Nenhuma projeção ou meta nos documentos lidos.", "No guidance or target in the documents read.")];

  const events = (d: Payload): HTMLElement[] => d.events.length
    ? [factGrid([[t("Tipo", "Kind")], [t("O que", "What")], [t("Onde", "Where")], [t("Quando", "When")], [t("Documento", "Document")]],
        d.events.map((e) => ({ cells: [badge(lbl(EVENT_KIND, e.kind), e.kind === "new_country" ? "info" : ""), el("span", { class: "dkp-wrap" }, e.what),
          e.where ?? "—", period(e.when), srcLink(e.source)], quote: e.quote })))]
    : [empty("Nenhum evento nos documentos lidos.", "No event in the documents read.")];

  const covenants = (d: Payload): HTMLElement[] => d.covenants.length
    ? [factGrid([[t("Covenant", "Covenant")], [t("Limite", "Limit"), "n"], [t("Apurado", "Reported"), "n"], [t("Folga", "Headroom"), "n"], [t("Situação", "Status")],
        [t("Data do teste", "Test date")], [t("Documento", "Document")]],
        d.covenants.map((c) => {
          const h = headroom(c);
          return { cells: [el("span", { class: "dkp-wrap" }, c.metric), limitText(c), val(c.actual), h ? signed(h.value, h.digits) : "—",
            h ? badge(h.ok ? "ok" : t("atenção", "watch"), h.ok ? "ok" : "warn") : "—", period(c.test_date), srcLink(c.source)],
            classes: ["", "", "", h && !h.ok ? "down" : ""], quote: c.quote };
        })),
      el("div", { class: "note" }, t("Folga calculada na tela só com limite e apurado citados: máximo → limite − apurado; mínimo → apurado − limite. “atenção” = fora do limite.",
                                     "Headroom is computed on screen only when both limit and reported level are quoted: maximum → limit − reported; minimum → reported − limit. “watch” = outside the limit."))]
    : [empty("Nenhum covenant nos documentos lidos.", "No covenant in the documents read.")];

  const litigation = (d: Payload): HTMLElement[] => d.litigation.length
    ? [factGrid([[t("Matéria", "Matter")], [t("Valor", "Amount"), "n"], [t("Chance de perda", "Likelihood of loss")], [t("Documento", "Document")]],
        d.litigation.map((x) => {
          const l = LIKELIHOOD[x.likelihood];
          return { cells: [el("span", { class: "dkp-wrap" }, x.matter), withUnit(x.amount, x.unit), badge(l ? t(...l[0]) : x.likelihood, l?.[1]), srcLink(x.source)], quote: x.quote };
        }))]
    : [empty("Nenhuma contingência ou processo nos documentos lidos.", "No contingency or legal matter in the documents read.")];

  const documents = (d: Payload): HTMLElement[] => {
    if (!d.documents.length) return [empty("Nenhum release ou relatório encontrado para ler.", "No release or report found to read.")];
    return [el("div", { class: "dkp-scroll" }, el("table", { class: "grid dkp-docs" },
      el("thead", {}, el("tr", {}, ...([[t("Data", "Date")], [t("Tipo", "Kind")], [t("Documento", "Document")], [t("Fonte", "Source")], [t("Leitura", "Reading")],
        [t("Itens", "Kept"), "n"], [t("Descartados", "Dropped"), "n"], [t("Custo", "Cost"), "n"], [""], [t("Figuras", "Figures")]] as [string, string?][]).map(([h, cls]) => el("th", { class: cls ?? "" }, h)))),
      el("tbody", {}, ...d.documents.flatMap((x) => {
        const u = safeUrl(x.url);
        const name = x.title || t("documento", "document");
        const unreadable = x.read && !x.kept && !x.model && !d.fixture;
        const figs = x.url && x.read ? figParts(d, x) : null;
        const row = el("tr", {},
          el("td", {}, date(x.date)), el("td", {}, lbl(DOC_KIND, x.kind)),
          el("td", { class: "dkp-title", title: name }, u ? el("a", { href: u, target: "_blank", rel: "noopener" }, name) : name),
          el("td", { class: "dkp-m" }, x.source ?? "—"),
          el("td", {}, st.reading !== null && st.reading === x.url ? badge(t("lendo…", "reading…"), "info")
            : unreadable ? badge(t("sem texto legível", "no readable text"), "warn")
            : x.read ? badge(t("lido", "read"), "ok") : el("span", { class: "dkp-m" }, t("não lido", "not read")),
            x.read && x.at ? el("span", { class: "dkp-m" }, ` ${dateTime(x.at)}`) : null),
          el("td", { class: "n" }, val(x.kept)), el("td", { class: "n" }, val(x.dropped)), el("td", { class: "n" }, usd(x.cost)),
          el("td", {}, x.url ? readBtn(d, x.read ? t("Reler", "Read again") : t("✦ Ler com IA", "✦ Read with AI"), x.url, x.read) : "—"),
          el("td", {}, figs ? figs.button ?? "" : el("span", { class: "dkp-m" }, "—")));
        if (!figs?.below.length) return [row];
        return [row, el("tr", { class: "dkp-qrow" }, el("td", { colspan: "10" }, el("div", { class: "dkp-figs" }, ...figs.below)))];
      }))))];
  };

  const figures = (d: Payload): HTMLElement[] => {
    const all = d.figures ?? [];
    const passes = d.documents.filter((x) => x.figures);
    const dropped = passes.reduce((s, x) => s + (x.figures?.dropped ?? 0), 0);
    const out_: HTMLElement[] = [];
    if (!all.length) {
      out_.push(empty("Nenhum número lido de figuras. Peça em Documentos → ✦ Ler figuras, num documento já lido.",
                      "No number read from figures. Ask in Documents → ✦ Read figures, on a document already read."));
    } else {
      out_.push(el("div", { class: "note" }, t(
        "Lido de figuras: um número marcado “não conferido” não está no texto da página; confira a página citada.",
        "Read from figures: a number marked “not checked” is not in the page's text; check the page cited.")));
    }
    if (passes.length || dropped) {
      out_.push(el("div", { class: dropped ? "note dkp-warn" : "note" }, t(
        `${dropped} itens descartados: número estimado pelo eixo, página inexistente ou item incompleto.`,
        `${dropped} items discarded: number estimated from an axis, page not in the file, or incomplete item.`)));
    }
    const groups = <T,>(rows: T[], key: (r: T) => string) => {
      const m = new Map<string, T[]>();
      for (const r of rows) { const k = key(r); (m.get(k) ?? m.set(k, []).get(k)!).push(r); }
      return [...m.values()];
    };
    for (const doc of groups(all, (f) => f.source.url ?? `${f.source.title}|${f.source.date}`)) {
      const src = doc[0].source;
      out_.push(sect(`${src.title ?? t("documento", "document")} · ${date(src.date)}`));
      const head: [string, string?][] = [[t("Indicador", "Indicator")], [t("Valor", "Value"), "n"], [t("Período", "Period")], [t("Recorte", "Scope")], [t("Conferência", "Check")]];
      const rows: HTMLElement[] = [];
      for (const page of groups([...doc].sort((a, b) => a.page - b.page), (f) => String(f.page))) {
        for (const fg of groups(page, (f) => f.figure)) {
          const n = fg[0].page;
          const u = atPage(src.url, n);
          rows.push(el("tr", { class: "dkp-group" }, el("td", { colspan: String(head.length) }, `p. ${n} · ${fg[0].figure} `,
            u ? el("a", { href: u, target: "_blank", rel: "noopener", "aria-label": `${t("Abrir o PDF na página", "Open the PDF at page")} ${n}` }, t("abrir PDF ↗", "open PDF ↗")) : null)));
          for (const f of fg) {
            rows.push(el("tr", {},
              el("td", {}, el("span", { class: "dkp-wrap" }, f.label, f.kind === "guidance" ? el("span", {}, " ", badge("guidance", "info")) : null,
                f.text ? el("span", { class: "dkp-figtext" }, f.text) : null)),
              el("td", { class: "n" }, withUnit(f.value, f.unit)), el("td", {}, period(f.period)),
              el("td", {}, f.value == null ? "—" : f.scope ?? t("Consolidado", "Whole company")),
              el("td", {}, f.checked === "page_text" ? badge(t(`conferido no texto da p. ${f.page}`, `checked in the text of p. ${f.page}`), "ok")
                : badge(t("lido de figura, não conferido", "read from figure, not checked"), "warn"))));
          }
        }
      }
      out_.push(el("div", { class: "dkp-scroll" }, el("table", { class: "grid dkp-figtable" },
        el("thead", {}, el("tr", {}, ...head.map(([h, cls]) => el("th", { class: cls ?? "" }, h)))), el("tbody", {}, ...rows))));
    }
    return out_;
  };

  const PAGES: Record<Tab, (d: Payload) => HTMLElement[]> = { resumo: summary, kpis: kpiTable, guidance, events, covenants, litigation, documents, figures };

  /** The note, models, cost and the discarded items of the readings, on every tab. */
  const foot = (d: Payload): HTMLElement => {
    const done = d.documents.filter((x) => x.read);
    const dropped = done.reduce((s, x) => s + (x.dropped ?? 0), 0);
    const models = [...new Set(done.map((x) => x.model).filter(Boolean))];
    const costs = done.flatMap((x) => [x.cost, x.figures?.cost]).filter((x): x is number => x != null);
    const note = Array.isArray(d.note) ? t(...d.note)
      : d.note ? t(d.note, "AI-generated (not deterministic): check the quoted sources before use.") : "";
    return el("footer", { class: "dkp-foot" },
      d.readings ? el("div", {},
        t(`${d.readings} documento(s) lido(s)`, `${d.readings} document(s) read`),
        models.length ? ` · ${models.join(", ")}` : "",
        costs.length ? ` · ${usd(costs.reduce((a, b) => a + b, 0))}` : "") : null,
      d.readings ? el("div", { class: dropped ? "dkp-warn" : "" },
        t(`${dropped} item(ns) descartado(s) por não baterem com o texto.`, `${dropped} item(s) discarded for not matching the text.`)) : null,
      note ? el("div", {}, note) : null,
      ...(d.errors ?? []).map((e) => el("div", { class: "dkp-warn" }, bilingual(e))),
      el("div", {}, t("Não é recomendação.", "Not a recommendation.")));
  };

  const count = (d: Payload, tab: Tab) => tab === "resumo" ? 0 : tab === "kpis" ? d.kpis.length : (d[tab] ?? []).length;
  const setTab = (tab: Tab) => { st.tab = tab; paint(); };

  const paint = () => {
    const d = st.d;
    if (!d) return;
    fill(info, el("b", {}, d.ticker), d.security?.name ? el("span", {}, d.security.name) : null, d.fixture ? badge("FIXTURE", "fixture") : null);
    fill(tabsHost, tabsRow(TABS.map((id, i) => {
      const n = count(d, id);
      return { n: i + 1, label: `${t(...TAB_LABEL[id])}${n ? ` (${n})` : ""}`, on: st.tab === id, run: () => setTab(id) };
    })));
    // with nothing read, the banner says why; only the document list has something to show
    fill(out, ...banners(d), ...(d.readings || st.tab === "documents" ? PAGES[st.tab](d) : []), foot(d));
    // a reading started elsewhere (or before the screen was left): ask again until it ends; a GET never spends
    if ((d.ai.state === "running" || (st.reading === null && inFlight.has(d.ticker))) && !stopPoll) {
      stopPoll = v.every(8000, () => { stopPoll?.(); stopPoll = null; return load(true); });
    }
  };

  // ------------------------------------------------------------------ export

  const src = (s: Src | null | undefined) => [s?.date ?? null, s?.url ?? null];
  const srcHead = () => [t("Trecho", "Quote"), t("Data do documento", "Document date"), "URL"];
  v.setExport((): ExportData => {
    const d = st.d;
    const tk = d?.ticker ?? start;
    const out_ = (name: string, header: string[], rows: ExportData["rows"]) => ({ name: `${name}_${tk}`, header, rows });
    if (!d) return out_(fn.toLowerCase(), [], []);
    switch (st.tab) {
      case "resumo":
        return out_("resumo", [t("Tipo", "Type"), "Item", t("Valor", "Value"), t("Unidade", "Unit"), t("Período", "Period"), ...srcHead()], [
          ...headline(d).map((k) => ["KPI", `${nameOf(d, k)}${k.scope ? ` · ${k.scope}` : ""}`, k.value, k.unit, k.period, k.via === "figure" ? figureText(k) : k.quote, ...src(k.source)]),
          ...d.takeaways.map((x) => [t("Destaque", "Takeaway"), x.text, null, null, null, x.quote, ...src(x.source)]),
          ...d.countries.map((c) => [c.new ? t("País novo", "New country") : t("País / recorte", "Country / scope"), c.name, c.units, null, c.period, c.quote, ...src(c.source)]),
        ]);
      case "kpis":
        return out_("kpis", [t("Indicador", "Indicator"), t("Nome", "Label"), t("Recorte", "Scope"), t("Base", "Basis"), t("Valor", "Value"), t("Unidade", "Unit"),
          t("Período", "Period"), t("Anterior", "Previous"), t("Período anterior", "Previous period"), t("Variação", "Change"), ...srcHead()],
          d.kpis.map((k) => [keyLabel(d, k.key), k.label, k.scope, lbl(BASIS, k.basis), k.value, k.unit, k.period,
            k.previous?.value, k.previous?.period, k.change, k.via === "figure" ? figureText(k) : k.quote, ...src(k.source)]));
      case "guidance":
        return out_("guidance", [t("Meta", "Metric"), t("Período", "Period"), t("Mínimo", "Low"), t("Máximo", "High"), t("Unidade", "Unit"), t("Situação", "Status"), ...srcHead()],
          d.guidance.map((g) => [g.metric, g.period, g.low, g.high, g.unit, g.status, g.quote, ...src(g.source)]));
      case "events":
        return out_("eventos", [t("Tipo", "Kind"), t("O que", "What"), t("Onde", "Where"), t("Quando", "When"), ...srcHead()],
          d.events.map((e) => [lbl(EVENT_KIND, e.kind), e.what, e.where, e.when, e.quote, ...src(e.source)]));
      case "covenants":
        return out_("covenants", ["Covenant", t("Comparação", "Comparison"), t("Limite", "Limit"), t("Apurado", "Reported"), t("Folga", "Headroom"), t("Data do teste", "Test date"), ...srcHead()],
          d.covenants.map((c) => [c.metric, c.comparison, c.limit, c.actual, headroom(c)?.value, c.test_date, c.quote, ...src(c.source)]));
      case "litigation":
        return out_("contingencias", [t("Matéria", "Matter"), t("Valor", "Amount"), t("Unidade", "Unit"), t("Chance de perda", "Likelihood"), ...srcHead()],
          d.litigation.map((x) => [x.matter, x.amount, x.unit, x.likelihood, x.quote, ...src(x.source)]));
      case "figures":
        return out_("figuras", [t("Figura", "Figure"), t("Página", "Page"), t("Tipo", "Kind"), t("Indicador", "Indicator"), t("Valor", "Value"), t("Unidade", "Unit"),
          t("Período", "Period"), t("Recorte", "Scope"), t("Texto", "Text"), t("Conferência", "Check"), t("Data do documento", "Document date"), "URL"],
          (d.figures ?? []).map((f) => [f.figure, f.page, f.kind, f.label, f.value, f.unit, f.period, f.scope, f.text, f.checked, ...src(f.source)]));
      default:
        return out_("documentos", [t("Data", "Date"), t("Tipo", "Kind"), t("Documento", "Document"), t("Fonte", "Source"), t("Lido", "Read"), t("Itens", "Kept"),
          t("Descartados", "Dropped"), t("Custo US$", "Cost US$"), "URL"],
          d.documents.map((x) => [x.date, x.kind, x.title, x.source, x.read ? t("sim", "yes") : t("não", "no"), x.kept, x.dropped, x.cost, x.url]));
    }
  });
  numberKeys(v, (n) => {
    const tab = TABS[n - 1];
    if (!tab || !st.d) return false;
    setTab(tab);
    return true;
  });

  await load();
}

register({
  name: "KPI",
  needsSecurity: true,
  title: ["KPIs operacionais lidos pela IA", "Operating KPIs read by AI"],
  usage: "KPI <TICKER>",
  examples: ["KPI SMFT3", "KPI RADL3", "KPI AAPL.US"],
  help: [
    "Indicadores operacionais (unidades, aberturas, fechamentos, países, clientes, capacidade, vendas mesmas lojas…) que a IA leu no release e nos relatórios da própria empresa (CVM IPE para a B3; 10-Q, 10-K e 8-K da SEC para os EUA), com histórico entre os documentos lidos, guidance, eventos, covenants e contingências. Cada item traz o trecho citado e o link do documento. Todo item é conferido com o texto do documento, palavra por palavra; o que não bate é descartado e contado, e um número que não está escrito no trecho citado também é descartado. Custo: uma chamada ao modelo por documento, no modelo mais barato, com a sua chave Anthropic, dentro do teto diário. Na primeira abertura de uma empresa sem nada lido, o último release é lido sozinho; depois disso, só no clique (aba Documentos). Precisa da chave em SOURCES e do consentimento de IA em ASK → Ajustes. A pedido (Documentos → ✦ Ler figuras) a IA lê também os gráficos e mapas do PDF: o custo máximo aparece antes de enviar (cerca de 2.600 tokens por página, no modelo mais barato) e cada número fica marcado como conferido no texto da página ou lido de figura, não conferido; números estimados pelo eixo são descartados. Não é recomendação.",
    "Operating indicators (units, openings, closures, countries, customers, capacity, same-store sales…) the AI read in the company's own release and reports (CVM IPE for B3; SEC 10-Q, 10-K and 8-K for the US), with their history across the documents read, guidance, events, covenants and contingencies. Each item carries its quoted sentence and a link to the document. Every item is checked against the document's text word for word; what does not match is discarded and counted, and so is a number the quoted sentence does not state. Cost: one model call per document, on the cheapest model, with your Anthropic key, within the daily ceiling. On the first open of a company with nothing read, the latest release is read by itself; after that only on click (Documents tab). Needs the key in SOURCES and the AI consent in ASK → Settings. On request (Documents → ✦ Read figures) the AI also reads the PDF's charts and maps: the maximum cost is shown before anything is sent (about 2,600 tokens a page, on the cheapest model) and each number is marked as checked against the page's text or read from a figure, not checked; numbers estimated from an axis are discarded. Not a recommendation.",
  ],
  render: (v: View) => render(v, "KPI", "kpis"),
});

register({
  name: "GUID",
  needsSecurity: true,
  title: ["Guidance e metas da administração", "Management guidance and targets"],
  usage: "GUID <TICKER>",
  examples: ["GUID SMFT3", "GUID WEGE3", "GUID AAPL.US"],
  help: [
    "Projeções e metas que a administração declarou no release e nos relatórios da empresa: métrica, período, faixa e situação (nova, reiterada, revisada ou retirada), com o trecho citado, a data e o link do documento. A IA lê cada documento uma vez; todo item é conferido com o texto palavra por palavra e número não escrito no trecho é descartado. Custo: uma chamada ao modelo por documento, no modelo mais barato, com a sua chave, dentro do teto diário. Na primeira abertura de uma empresa sem nada lido, o último release é lido sozinho; depois, só no clique. A tela também tem os KPIs, eventos, covenants, contingências e a lista de documentos. Não é recomendação.",
    "Projections and targets management stated in the company's release and reports: metric, period, range and status (new, reiterated, revised or withdrawn), with the quoted sentence, the date and a link to the document. The AI reads each document once; every item is checked against the text word for word and a number the quote does not state is discarded. Cost: one model call per document, on the cheapest model, with your key, within the daily ceiling. On the first open of a company with nothing read, the latest release is read by itself; after that only on click. The screen also has the KPIs, events, covenants, contingencies and the document list. Not a recommendation.",
  ],
  render: (v: View) => render(v, "GUID", "guidance"),
});

register({
  name: "COV",
  needsSecurity: true,
  title: ["Covenants de dívida", "Debt covenants"],
  usage: "COV <TICKER>",
  examples: ["COV SMFT3", "COV SIMH3", "COV AAPL.US"],
  help: [
    "Covenants financeiros da dívida como o release e os relatórios os escrevem: métrica, limite (máximo ou mínimo), nível apurado e data do teste, com o trecho citado e o link do documento. A folga e a marca ok/atenção só aparecem quando o limite e o apurado estão citados. A IA lê cada documento uma vez; todo item é conferido com o texto palavra por palavra e número não escrito no trecho é descartado. Custo: uma chamada ao modelo por documento, no modelo mais barato, com a sua chave, dentro do teto diário. Na primeira abertura de uma empresa sem nada lido, o último release é lido sozinho; depois, só no clique. Um covenant que o documento não menciona não aparece. Não é recomendação.",
    "The debt's financial covenants as the release and reports write them: metric, limit (maximum or minimum), reported level and test date, with the quoted sentence and a link to the document. Headroom and the ok/watch mark show only when both the limit and the reported level are quoted. The AI reads each document once; every item is checked against the text word for word and a number the quote does not state is discarded. Cost: one model call per document, on the cheapest model, with your key, within the daily ceiling. On the first open of a company with nothing read, the latest release is read by itself; after that only on click. A covenant the document does not mention does not show. Not a recommendation.",
  ],
  render: (v: View) => render(v, "COV", "covenants"),
});

register({
  name: "LITI",
  needsSecurity: true,
  title: ["Contingências e processos", "Contingencies and litigation"],
  usage: "LITI <TICKER>",
  examples: ["LITI SMFT3", "LITI PETR4", "LITI AAPL.US"],
  help: [
    "Contingências, processos, autuações, arbitragens e investigações citados no release e nos relatórios da empresa: matéria, valor e chance de perda (provável, possível ou remota) como o documento classifica, com o trecho citado e o link. A IA lê cada documento uma vez; todo item é conferido com o texto palavra por palavra e número não escrito no trecho é descartado. Custo: uma chamada ao modelo por documento, no modelo mais barato, com a sua chave, dentro do teto diário. Na primeira abertura de uma empresa sem nada lido, o último release é lido sozinho; depois, só no clique. Só o que está nos documentos lidos aparece: não é a lista completa de processos da empresa. Não é recomendação.",
    "Contingencies, lawsuits, tax assessments, arbitration and investigations cited in the company's release and reports: matter, amount and likelihood of loss (probable, possible or remote) as the document classifies it, with the quoted sentence and a link. The AI reads each document once; every item is checked against the text word for word and a number the quote does not state is discarded. Cost: one model call per document, on the cheapest model, with your key, within the daily ceiling. On the first open of a company with nothing read, the latest release is read by itself; after that only on click. Only what is in the documents read shows: it is not the company's full list of cases. Not a recommendation.",
  ],
  render: (v: View) => render(v, "LITI", "litigation"),
});
