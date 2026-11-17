// DCF: equity valuation — FCFF discounted at the WACC for companies; residual income + Gordon DDM for banks and insurers.
// Editable drivers (per year or as a fade), bear/base/bull shifts, sensitivity heat grids, reverse DCF and saved cases.
import { API_BASE, api, post, qs } from "../api";
import { register } from "../command";
import { big, date, dateTime, num, pct, signClass, t } from "../format";
import { el, fill, loading, showError, table, tableExport, toast, type Col } from "../ui";
import { setDcfContext } from "./dcfmc";
import { fsConfigured, fsHighlights, fsSupported, type FsHighlights } from "./factsetkit";

/** Projection label ("2026E" = year ending in December, "09/27E" = ending September 2027) -> "year-month" of its end,
 *  the key a FactSet fiscal year must match exactly (an LTM base ending in June does not line up with December years). */
const labelEnd = (l: string): string | null => {
  const a = /^(\d{4})E$/.exec(l), b = /^(\d{2})\/(\d{2})E$/.exec(l);
  return a ? `${a[1]}-12` : b ? `20${b[2]}-${b[1]}` : null;
};

/** Driver values (%) per FactSet estimate year: FCFF growth, EBIT margin, D&A and capex % revenue; RIM ROE and payout. */
function consensusDrivers(h: FsHighlights, model: string): { fy: number; end: string; drv: Record<string, number> }[] {
  const row = (k: string) => h.rows.find((r) => r.key === k)?.values ?? [];
  const [rev, ebit, ebitda, capex, ni, eq, eps, dps] =
    ["revenue", "ebit", "ebitda", "cap_ex", "net_income", "total_shareholder_equity", "eps_diluted", "dividend_per_share"].map(row);
  const out: { fy: number; end: string; drv: Record<string, number> }[] = [];
  h.periods.forEach((p, i) => {
    if (p.kind !== "estimate" || !p.fy || i === 0) return;
    const drv: Record<string, number> = {};
    const put = (k: string, x: number | null) => { if (x != null && Number.isFinite(x)) drv[k] = Math.round(x * 1e4) / 100; };
    const ok = (x: number | null | undefined): x is number => x != null;
    if (model === "rim") {
      if (ok(ni[i]) && ok(eq[i - 1]) && eq[i - 1]! > 0) put("roe", ni[i]! / eq[i - 1]!);
      if (ok(dps[i]) && ok(eps[i]) && eps[i]! > 0) put("payout", dps[i]! / eps[i]!);
    } else if (ok(rev[i]) && rev[i]! > 0) {
      if (ok(rev[i - 1]) && rev[i - 1]! > 0) put("growth", rev[i]! / rev[i - 1]! - 1);
      if (ok(ebit[i])) put("margin", ebit[i]! / rev[i]!);
      if (ok(ebitda[i]) && ok(ebit[i])) put("da", (ebitda[i]! - ebit[i]!) / rev[i]!);
      if (ok(capex[i])) put("capex", Math.abs(capex[i]!) / rev[i]!);
    }
    if (Object.keys(drv).length && p.month) out.push({ fy: p.fy, end: `${p.fy}-${String(p.month).padStart(2, "0")}`, drv });
  });
  return out;
}

// Panel-local styles (DCF has no stylesheet of its own; the kit — design/kit.css — does the rest). Tokens only, one rule
// set for both themes. Editable cells are bordered fields (reference 4): the computed default is the muted placeholder,
// a value the user typed is in the accent ink; computed figures elsewhere are plain text.
function ensureStyle() {
  if (document.getElementById("dcf-style")) return;
  document.head.append(el("style", { id: "dcf-style" },
    // editable inputs
    "input.field.dcf-in { width: 58px; height: 20px; padding: 0 5px; font-size: var(--fs-sm); text-align: right; font-variant-numeric: tabular-nums; }" +
    "input.field.dcf-in::placeholder { color: var(--text-muted); opacity: 1; }" +
    "input.field.dcf-in.dcf-ed { color: var(--accent); font-weight: 500; border-color: color-mix(in srgb, var(--accent) 55%, var(--field-border)); }" +
    "input.field.dcf-in.dcf-ed:focus { border-color: var(--focus); }" +
    ".form label.dcf-hyb { color: var(--down); }" +
    // header: KPI tiles (reference 3) and the context chips under them
    ".dcf-kpis { padding: 8px var(--pad) 4px; grid-template-columns: repeat(auto-fit, minmax(128px, 1fr)); }" +
    ".dcf-kpis .kpi-v.up { color: var(--up); } .dcf-kpis .kpi-v.down { color: var(--down); } .dcf-kpis .kpi-v.missing { color: var(--text-faint); }" +
    ".dcf-chips { padding: 4px var(--pad) 6px; }" +
    ".dcf-chips .covchip.down { background: var(--down-soft); color: var(--down); }" +
    ".dcf-chips .covchip.up { background: var(--up-soft); color: var(--up); }" +
    // driver and shift tables: compact grids sized to their content
    "table.grid.dcf-drv { width: auto; margin: 4px var(--pad) 6px; }" +
    "table.grid.dcf-drv th { text-align: right; }" +
    "table.grid.dcf-drv th:first-child { text-align: left; }" +
    "table.grid.dcf-drv td { padding: 0 3px; }" +
    "table.grid.dcf-drv td.lbl { padding: 0 10px 0 8px; color: var(--text-secondary); }" +
    "table.grid.dcf-drv td.med { padding: 0 10px; color: var(--text-muted); text-align: right; }" +
    "table.grid.dcf-drv td.gap { width: 10px; }" +
    // projection (statement table, reference 19): history muted on the sunken well, the median column on --hdr
    ".dcf-proj { overflow-x: auto; }" +
    ".dcf-proj table.grid tbody tr > td.dcf-hist { background: var(--bg-sunken); color: var(--text-muted); }" +
    ".dcf-proj table.grid tbody tr > td.dcf-med { background: var(--hdr); color: var(--text-secondary); }" +
    ".dcf-proj table.grid tbody tr.dcf-key > td { font-weight: 600; }" +
    // sensitivity: soft heat, the row header on --hdr, the current case outlined in the accent
    ".dcf-sens table.grid tbody tr > td.heat-up { background: var(--up-soft) !important; color: var(--up) !important; }" +
    ".dcf-sens table.grid tbody tr > td.heat-down { background: var(--down-soft) !important; color: var(--down) !important; }" +
    ".dcf-sens table.grid tbody tr > td:first-child { background: var(--hdr); color: var(--hdr-text); }" +
    ".dcf-sens table.grid tbody tr > td.dcf-base { outline: 2px solid var(--accent); outline-offset: -2px; font-weight: 600; }" +
    ".dcf-gt { padding: 6px 8px 4px; }" +
    // notes: warnings (red edge), the reverse-DCF line (accent edge)
    ".dcf-warn { margin: 4px var(--pad); padding: 4px 10px; border-left: 2px solid var(--down); border-radius: var(--r-xs); background: var(--down-soft); color: var(--text-primary); font-size: var(--fs-sm); }" +
    ".dcf-rev { margin: 6px var(--pad); padding: 5px 10px; border-left: 2px solid var(--accent); border-radius: var(--r-xs); background: var(--accent-soft); color: var(--text-primary); }" +
    ".dcf-rev.muted { border-left-color: var(--border-strong); background: none; color: var(--text-muted); }" +
    ".dcf-rev b { font-weight: 600; }" +
    ".kv.dcf-sum dd.up { color: var(--up); } .kv.dcf-sum dd.down { color: var(--down); } .kv.dcf-sum dd.missing { color: var(--text-faint); }" +
    ".kv.dcf-sum .dcf-tot { color: var(--text-primary); font-weight: 600; }" +
    ".dcf-split { display: grid; grid-template-columns: repeat(auto-fit, minmax(330px, 1fr)); gap: 0 12px; align-items: start; }" +
    ".dcf-legend { margin-left: 10px; color: var(--text-muted); font-size: var(--fs-xs); letter-spacing: 0; text-transform: none; font-weight: 400; }" +
    // collapsible sections: a section strip with a chevron
    "details.dcf-more { border-top: 1px solid var(--border-faint); }" +
    "details.dcf-more > summary { padding: 3px 8px; background: var(--hdr); color: var(--hdr-text); font-size: var(--fs-xs); font-weight: 500; line-height: 18px;" +
    " letter-spacing: var(--ls-caps); text-transform: uppercase; cursor: pointer; user-select: none; }" +
    "details.dcf-more > summary:hover { color: var(--text-primary); }" +
    "details.dcf-more > summary:focus-visible { outline: 1px solid var(--focus); outline-offset: -1px; }" +
    ".dcf-notes { margin: 4px 0 8px; padding: 0 var(--pad) 0 28px; }" +
    ".dcf-notes li { margin: 2px 0; color: var(--text-muted); font-size: var(--fs-sm); line-height: 1.4; }"));
}

type Pair = [string, string];
const tr = (m: Pair | string | null | undefined) => (m == null ? "" : Array.isArray(m) ? t(m[0], m[1]) : m);
const p1 = (x: number | null | undefined, d = 1) => (x == null ? null : `${num(x, d)}%`); // values already in %
const sgn = (x: number | null | undefined, d = 1) => (x == null ? null : `${x > 0 ? "+" : ""}${num(x, d)}%`);
const mult = (x: number | null | undefined) => (x == null ? null : `${num(x, 1)}x`);

/** "1234.5", "1234,5" or pt-BR "1.234,5" -> number (null when empty, NaN when invalid). */
function parseNum(raw: string): number | null {
  const s = raw.trim().replace(/\s/g, "").replace("%", "");
  if (!s) return null;
  return Number(s.includes(",") ? (s.includes(".") ? s.replace(/\./g, "") : s).replace(",", ".") : s);
}

const DRV_FCFF: [key: string, pt: string, en: string][] = [
  ["growth", "Crescimento da receita %", "Revenue growth %"],
  ["margin", "Margem EBIT %", "EBIT margin %"],
  ["da", "D&A % receita", "D&A % revenue"],
  ["capex", "Capex % receita", "Capex % revenue"],
  ["nwc", "Capital de giro % receita", "Working capital % revenue"],
  ["tax", "Alíquota IR %", "Tax rate %"],
];
const DRV_RIM: [string, string, string][] = [
  ["roe", "ROE %", "ROE %"],
  ["payout", "Payout % (div. + recompras)", "Payout % (div. + buybacks)"],
];
// Scalar inputs: key, labels, scale for entry (bi / mi), digits.
const SC_FCFF: [string, string, string, number, number][] = [
  ["wacc", "WACC %", "WACC %", 1, 2], ["g", "g perpetuidade %", "Terminal g %", 1, 2], ["exit", "Múltiplo saída (EV/EBITDA)", "Exit EV/EBITDA", 1, 1],
  ["net_debt", "Dívida líquida (bi)", "Net debt (bn)", 1e9, 2], ["minorities", "Minoritários (bi)", "Minorities (bn)", 1e9, 2],
  ["nonop", "Ativos não operac. (bi)", "Non-operating assets (bn)", 1e9, 2], ["shares", "Ações (mi)", "Shares (M)", 1e6, 1],
  ["price", "Preço", "Price", 1, 2],
];
const SC_RIM: [string, string, string, number, number][] = [
  ["ke", "Ke %", "Ke %", 1, 2], ["g", "g perpetuidade %", "Terminal g %", 1, 2], ["equity", "PL controladores (bi)", "Book equity (bn)", 1e9, 2],
  ["shares", "Ações (mi)", "Shares (M)", 1e6, 1], ["price", "Preço", "Price", 1, 2],
];
const WACC_IN: [string, string, string][] = [
  ["rf", "rf %", "rf %"], ["beta", "Beta", "Beta"], ["erp", "ERP %", "ERP %"], ["crp", "CRP %", "CRP %"],
  ["kd", "Kd antes IR %", "Pre-tax Kd %"], ["tax", "IR (WACC) %", "Tax (WACC) %"], ["e", "E (bi)", "E (bn)"], ["d", "D (bi)", "D (bn)"],
];
const SCEN: [string, string, string][] = [["bear", "Pessimista", "Bear"], ["base", "Base", "Base"], ["bull", "Otimista", "Bull"]];
// Basis of an input as of the valuation date (worker: dcf.point_in_time / wacc basis).
const BASIS: Record<string, Pair> = {
  historical: ["histórico", "historical"], current: ["atual", "current"], convention: ["convenção", "convention"],
  user: ["premissa sua", "your assumption"], missing: ["sem dado", "no data"], derived: ["calculado", "derived"],
};
const PIT_LBL: Record<string, Pair> = {
  filings: ["Demonstrações", "Filings"], net_debt: ["Dívida líquida", "Net debt"], equity: ["PL controladores", "Book equity"],
  minorities: ["Minoritários", "Minorities"], nonop: ["Ativos não operacionais", "Non-operating assets"],
  shares: ["Ações", "Shares"], price: ["Preço", "Price"], wacc: ["WACC", "WACC"], ke: ["Ke", "Ke"], rf: ["rf", "rf"], beta: ["Beta", "Beta"],
  erp: ["ERP", "ERP"], crp: ["CRP", "CRP"], kd: ["Kd", "Kd"], tax: ["IR (WACC)", "Tax (WACC)"], e: ["E", "E"], d: ["D", "D"],
  infl: ["Inflação implícita", "Implied inflation"], g: ["g perpetuidade %", "Terminal g %"], exit: ["Múltiplo de saída (x)", "Exit multiple (x)"],
};
/** Today's date in the user's time zone (toISOString is UTC: after 21:00 in Brazil it is already tomorrow). */
const localDay = () => new Date(Date.now() - new Date().getTimezoneOffset() * 60_000).toISOString().slice(0, 10);
const basisText = (b: string | null | undefined, hybrid?: boolean) =>
  `${b ? tr(BASIS[b] ?? b) : "—"}${hybrid ? t(" · HÍBRIDO", " · HYBRID") : ""}`;
const SHIFT_KEYS: Record<string, string[]> = { fcff: ["growth", "margin", "capex", "nwc", "g", "wacc", "exit"], rim: ["roe", "payout", "g", "ke"] };
const SHIFT_LBL: Record<string, Pair> = {
  growth: ["Cresc.", "Growth"], margin: ["Margem", "Margin"], capex: ["Capex", "Capex"], nwc: ["Giro", "NWC"], g: ["g", "g"],
  wacc: ["WACC", "WACC"], exit: ["Múlt. (x)", "Mult. (x)"], roe: ["ROE", "ROE"], payout: ["Payout", "Payout"], ke: ["Ke", "Ke"],
};

interface DrvSpec { from?: number; to?: number; years?: (number | null)[] }
interface St {
  scenario: string; years?: number; base?: string; tv?: string; mid?: boolean; model?: string;
  drivers: Record<string, DrvSpec>; wacc_inputs: Record<string, number>; shifts: Record<string, Record<string, number | null>>;
  [k: string]: any;
}
const fresh = (): St => ({ scenario: "base", drivers: {}, wacc_inputs: {}, shifts: {} });
const SCALAR_KEYS = ["g", "exit", "wacc", "ke", "net_debt", "minorities", "nonop", "shares", "price", "equity"];

/** The assumptions object the worker reads (a= / saved cases): only what the user set. */
function toA(st: St): Record<string, any> {
  const a: Record<string, any> = { scenario: st.scenario };
  for (const k of ["years", "base", "tv", "mid", "model", "asof", "mode", ...SCALAR_KEYS]) if (st[k] !== undefined && st[k] !== null) a[k] = st[k];
  const drivers: Record<string, any> = {};
  for (const [k, s] of Object.entries(st.drivers)) {
    const o: DrvSpec = {};
    if (s.from != null) o.from = s.from;
    if (s.to != null) o.to = s.to;
    if (s.years?.some((x) => x != null)) o.years = s.years;
    if (Object.keys(o).length) drivers[k] = o;
  }
  if (Object.keys(drivers).length) a.drivers = drivers;
  if (Object.keys(st.wacc_inputs).length) a.wacc_inputs = st.wacc_inputs;
  if (Object.keys(st.shifts).length) a.shifts = st.shifts;
  return a;
}

function fromA(a: Record<string, any>): St {
  const st = fresh();
  for (const [k, v] of Object.entries(a ?? {})) {
    if (k === "drivers" || k === "wacc_inputs" || k === "shifts") continue;
    st[k] = v;
  }
  for (const [k, v] of Object.entries(a?.drivers ?? {})) {
    st.drivers[k] = typeof v === "number" ? { from: v, to: v } : Array.isArray(v) ? { years: v } : { ...(v as DrvSpec) };
  }
  st.wacc_inputs = { ...(a?.wacc_inputs ?? {}) };
  st.shifts = JSON.parse(JSON.stringify(a?.shifts ?? {}));
  st.scenario = a?.scenario ?? "base";
  return st;
}

register({
  name: "DCF",
  title: ["Avaliação por fluxo de caixa descontado", "Discounted cash flow valuation"],
  needsSecurity: true,
  tails: ["BEAR", "BASE", "BULL", "EXIT", "GORDON", "FY", "LTM"],
  usage: "<TICKER> DCF [BEAR|BASE|BULL] [EXIT|GORDON] [FY|LTM]",
  examples: ["PETR4 DCF", "WEGE3 DCF", "ITUB4 DCF", "AAPL US DCF"],
  help: [
    "Modelo de avaliação por fluxo de caixa descontado. Empresas: FCFF = EBIT × (1 − t) + D&A − capex − Δ capital de giro, projetado por 5 a 10 anos a partir dos 12 meses mais recentes (ITR/10-Q; FY usa o último exercício) e descontado ao WACC (padrão do WACC, cada componente editável). Histórico de até 8 exercícios das demonstrações da CVM (DFP/ITR, convertidas pela ESCALA_MOEDA, com a data de recebimento DT_RECEB de cada uma) ou da SEC (XBRL). Premissas por ano ou em transição (de → até): crescimento, margem EBIT, D&A, capex e capital de giro em % da receita e alíquota; o padrão é a mediana dos últimos 5 anos, mostrada ao lado do histórico, com o crescimento convergindo para o g da perpetuidade. Valor terminal por Gordon (g padrão = inflação implícita, crescimento real zero) ou múltiplo de saída EV/EBITDA (padrão = múltiplo atual); convenção de meio do ano opcional. EV − dívida líquida (com arrendamentos) − minoritários + aplicações de longo prazo = patrimônio ÷ ações = valor por ação, potencial vs preço, múltiplos implícitos e peso da perpetuidade (alerta acima de 75%). Bancos e seguradoras usam lucro residual (ROE − Ke sobre o patrimônio) e DDM de Gordon, porque dívida é matéria-prima. Cenários pessimista/base/otimista como choques editáveis nas premissas; grades de sensibilidade WACC × g e WACC × múltiplo; DCF reverso (crescimento ou margem — ROE nos bancos — implícitos no preço). Casos salvos por ticker com versão; nada é sobrescrito. Data-base (asof): avaliação histórica integral — demonstrações recebidas até a data, fechamento, curva, beta, estrutura de capital e Kd daquele dia; cada entrada mostra valor, data, fonte e base (histórico, convenção, premissa sua). Sem dado na data: cobertura incompleta (sem número) até você informar a premissa; Híbrido usa o valor atual nas lacunas, marcado. O caso salvo guarda a data-base, o modo e as datas das entradas.",
    "Discounted cash flow valuation. Companies: FCFF = EBIT × (1 − t) + D&A − capex − Δ working capital, projected 5 to 10 years from the latest twelve months (ITR/10-Q; FY uses the last fiscal year) and discounted at the WACC (WACC defaults, every component editable). Up to 8 fiscal years of history from CVM filings (DFP/ITR, converted by ESCALA_MOEDA, each with its CVM receipt date DT_RECEB) or SEC XBRL. Drivers per year or as a fade (from → to): growth, EBIT margin, D&A, capex and working capital as % of revenue, tax rate; defaults are the last 5 years' medians, shown next to the history, with growth converging to the terminal g. Terminal value by Gordon (default g = implied inflation, zero real growth) or an exit EV/EBITDA multiple (default = current multiple); optional mid-year convention. EV − net debt (incl. leases) − minorities + long-term investments = equity ÷ shares = value per share, upside vs price, implied multiples and the terminal value's weight (warning above 75%). Banks and insurers use residual income (ROE − Ke on book equity) and a Gordon DDM, since debt is raw material. Bear/base/bull scenarios as editable driver shifts; WACC × g and WACC × multiple sensitivity grids; reverse DCF (growth or margin — ROE for banks — implied by the price). Cases saved per ticker with versions; nothing is overwritten. As of (asof): fully historical valuation — filings received by that date, the close, curve, beta, capital structure and Kd of that day; every input shows value, date, source and basis (historical, convention, your assumption). No data on the date: incomplete coverage (no number) until you enter the assumption; Hybrid fills the gaps with current values, marked. A saved case keeps the as-of date, the mode and the input dates.",
  ],
  async render(v) {
    ensureStyle();
    const sec = v.ctx.security!;
    let st: St = fresh();
    const tails = v.ctx.tails;
    st.scenario = tails.includes("BEAR") ? "bear" : tails.includes("BULL") ? "bull" : "base";
    if (tails.includes("EXIT")) st.tv = "exit";
    if (tails.includes("FY")) st.base = "fy";
    let loaded: { name: string; version: number } | null = null;
    let d: any = null;
    let shape = "";
    let timer: ReturnType<typeof setTimeout> | undefined;
    let ctl: AbortController | null = null;
    v.onDispose(() => { if (timer) clearTimeout(timer); ctl?.abort(); });

    const assumptions = el("div");
    const results = el("div");
    const head = el("div");
    const placeholders: (() => void)[] = [];

    // ---------------------------------------------------------------- toolbar: scenarios, cases
    const scenBtns = SCEN.map(([k, pt, en]) => el("button", { type: "button", onclick: () => { st.scenario = k; paintScen(); schedule(0); } }, t(pt, en)));
    const paintScen = () => scenBtns.forEach((b, i) => {
      const on = SCEN[i][0] === st.scenario;
      b.classList.toggle("on", on);
      b.setAttribute("aria-pressed", String(on));
    });
    const caseName = el("input", { class: "field", value: "Base", style: { width: "110px" }, title: t("Nome do caso", "Case name") }) as HTMLInputElement;
    const caseSel = el("select", { class: "field", style: { maxWidth: "260px" }, title: t("Casos salvos (versões mais recentes)", "Saved cases (latest versions)") }) as HTMLSelectElement;
    const refreshCases = async () => {
      try {
        const r = await api(`/api/dcf/${sec}/cases`, { signal: v.signal });
        caseSel.replaceChildren(el("option", { value: "" }, t(`Casos (${r.cases.length})`, `Cases (${r.cases.length})`)),
          ...r.cases.map((c: any) => el("option", { value: String(c.id) },
            `${c.name} v${c.version} · ${dateTime(c.created_at)}${c.summary?.per_share != null ? ` · ${num(c.summary.per_share, 2)}` : ""}` +
            `${c.summary?.asof ? ` · @${date(c.summary.asof)}${c.summary.mode === "hybrid" ? t(" híbrido", " hybrid") : ""}` : ""}` +
            `${c.summary?.coverage === "incomplete" ? t(" · incompleto", " · incomplete") : ""}`)));
      } catch { /* list is optional */ }
    };
    caseSel.addEventListener("change", async () => {
      if (!caseSel.value) return;
      try {
        const r = await api(`/api/dcf/${sec}/cases?${qs({ id: caseSel.value })}`, { signal: v.signal });
        st = fromA(r.case.assumptions);
        loaded = { name: r.case.name, version: r.case.version };
        caseName.value = r.case.name;
        paintScen();
        paintAsof();
        shape = "";
        const s = r.case.summary ?? {};
        // A case saved without a date was valued on that day's data: reopening it recomputes on today's data; setting
        // the date to the one it was saved on (summary.restore.asof) only approximates it (point-in-time data of that
        // day, not the live quote it used). Older cases have no restore record: only their computed_at is known.
        const was = st.asof ? "" : s.restore?.asof
          ? t(` — valorado com dados de ${date(s.restore.asof)}; recalculado com dados de hoje (Data-base = ${date(s.restore.asof)} aproxima aquele dia)`,
              ` — valued on ${date(s.restore.asof)} data; recomputed on today's data (As of = ${date(s.restore.asof)} approximates that day)`)
          : t(` — caso antigo, sem data-base: recalculado com dados de hoje (calculado originalmente em ${s.computed_at ? dateTime(s.computed_at) : "data desconhecida"})`,
              ` — older case without an as-of date: recomputed on today's data (originally computed ${s.computed_at ? dateTime(s.computed_at) : "on an unknown date"})`);
        toast(t(`Caso carregado: ${r.case.name} v${r.case.version}${was}`, `Case loaded: ${r.case.name} v${r.case.version}${was}`), was ? 9000 : undefined);
        schedule(0);
      } catch (e) { toast(String((e as Error).message)); }
    });
    const save = async () => {
      const name = caseName.value.trim();
      if (!name) return toast(t("Informe um nome para o caso", "Enter a case name"));
      try {
        const body: any = { name, assumptions: toA(st) };
        if (loaded && loaded.name === name) body.base_version = loaded.version;
        const r = await post(`/api/dcf/${sec}/case`, body);
        loaded = { name: r.name, version: r.version };
        toast(t(`Salvo: ${r.name} v${r.version}${r.previous_versions ? ` (versões anteriores mantidas)` : ""}`,
                `Saved: ${r.name} v${r.version}${r.previous_versions ? " (earlier versions kept)" : ""}`));
        void refreshCases();
      } catch (e) { toast(String((e as Error).message), 6000); }
    };
    // FactSet consensus seed: fills the per-year driver cells of the forecast years FactSet covers; the values become
    // the user's own assumptions (editable, saved with a case only if the user saves). Shown when a key is saved.
    const seedBtn = el("button", { class: "btn fs-cons", hidden: true,
      title: t("Preenche crescimento, margem EBIT, D&A e capex (bancos: ROE e payout) dos anos cobertos pelo consenso FactSet",
               "Fills growth, EBIT margin, D&A and capex (banks: ROE and payout) for the years the FactSet consensus covers"),
      onclick: async () => {
        if (!d) return;
        try {
          const h = await fsHighlights(sec, 1, 5, v.signal);
          // Consensus is per fiscal year: an FCFF projected from the LTM runs on other year ends, so seeding first
          // moves the base to the last fiscal year (the projection then ends where FactSet's years end).
          let moved = false;
          if (d.model !== "rim" && d.settings.base !== "fy") {
            st.base = "fy";
            moved = true;
            await recalc();
          }
          const seeds = consensusDrivers(h, d.model);
          const n: number = d.settings.years;
          const ends: (string | null)[] = (d.projection ?? []).map((r: any) => labelEnd(r.label));
          let used = 0;
          for (const s of seeds) {
            const i = ends.indexOf(s.end);
            if (i < 0 || i >= n) continue;
            used++;
            for (const [k, x] of Object.entries(s.drv)) {
              const sp = (st.drivers[k] ??= {});
              sp.years = Array.from({ length: n }, (_, j) => sp.years?.[j] ?? null);
              sp.years[i] = x;
            }
          }
          if (!used) {
            return toast(t("Os anos da projeção não terminam nas mesmas datas dos exercícios do consenso FactSet (ex.: base no balanço de junho)",
                           "The projection years do not end on the FactSet consensus fiscal-year ends (e.g. a June balance base)"), 6000);
          }
          shape = "";
          schedule(0);
          toast(t(`Consenso FactSet aplicado a ${used} ano(s)${moved ? " (base: último exercício)" : ""}: agora são premissas suas (editáveis)`,
                  `FactSet consensus applied to ${used} year(s)${moved ? " (base: last fiscal year)" : ""}: they are now your own assumptions (editable)`), 6000);
        } catch (e) {
          if ((e as any)?.name !== "AbortError") toast(`FactSet: ${(e as Error).message}`, 6000);
        }
      } }, t("Consenso ᶠ", "Consensus ᶠ")) as HTMLButtonElement;
    if (fsSupported(sec)) void fsConfigured().then((ok) => { seedBtn.hidden = !ok; });
    // Valuation date: empty = today's data; a past date = every input as of that day (historical), hybrid only when ticked.
    const asofIn = el("input", { type: "date", class: "date-in", max: localDay(), style: { width: "124px" },
      title: t("Data-base: todas as entradas como eram nesse dia (demonstrações recebidas, fechamento, curva, beta, estrutura de capital). Vazio = dados de hoje.",
               "Valuation date: every input as it was that day (filings received, close, curve, beta, capital structure). Empty = today's data.") }) as HTMLInputElement;
    const hybridIn = el("input", { type: "checkbox", class: "switch",
      title: t("Híbrido: o que não tiver dado na data usa o valor atual, marcado. Desligado = só dados históricos (lacunas ficam como cobertura incompleta).",
               "Hybrid: inputs with no data on the date use today's value, marked. Off = historical data only (gaps show as incomplete coverage).") }) as HTMLInputElement;
    const paintAsof = () => { asofIn.value = st.asof ?? ""; hybridIn.checked = st.mode === "hybrid"; hybridIn.disabled = !st.asof; };
    asofIn.addEventListener("change", () => { st.asof = asofIn.value || undefined; if (!st.asof) st.mode = undefined; paintAsof(); shape = ""; schedule(0); });
    hybridIn.addEventListener("change", () => { st.mode = hybridIn.checked ? "hybrid" : undefined; schedule(0); });
    paintAsof();
    // Excel model: the same inputs as on screen, as a workbook with live formulas (GET /api/dcf/<ticker>/xlsx, dcfxlsx.py).
    const xlsxBtn = el("button", { class: "btn",
      title: t("Baixa o modelo em Excel (.xlsx) com fórmulas vivas: premissas, FCF, avaliação, sensibilidade e notas, com as premissas da tela",
               "Downloads the model as an Excel workbook (.xlsx) with live formulas: assumptions, FCF, valuation, sensitivity and notes, with the inputs on screen"),
      onclick: async () => {
        xlsxBtn.disabled = true;
        try {
          const res = await fetch(`${API_BASE}/api/dcf/${sec}/xlsx?${qs({ a: JSON.stringify(toA(st)), lang: t("pt", "en") })}`, { signal: v.signal });
          if (!res.ok) {
            const err = await res.json().catch(() => ({}));
            throw new Error(err?.error ?? `HTTP ${res.status}`);
          }
          const a = el("a", { href: URL.createObjectURL(await res.blob()), download: `dcf_model_${sec.toUpperCase().replace(/[^A-Z0-9.-]+/g, "_")}.xlsx` });
          document.body.append(a);
          a.click();
          setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
          toast(t("Modelo Excel baixado", "Excel model downloaded"));
        } catch (e) {
          if ((e as any)?.name !== "AbortError") toast(t(`Modelo Excel: ${(e as Error).message}`, `Excel model: ${(e as Error).message}`), 6000);
        } finally {
          xlsxBtn.disabled = false;
        }
      } }, t("Modelo Excel", "Excel model")) as HTMLButtonElement;
    v.tool.replaceChildren(
      el("div", { class: "seg", role: "group", "aria-label": t("Cenário", "Scenario") }, ...scenBtns),
      el("span", { class: "tb-sep" }),
      el("label", {}, t("Data-base", "As of"), asofIn),
      el("label", {}, hybridIn, t("Híbrido", "Hybrid")),
      el("span", { class: "tb-sep" }),
      el("label", {}, t("Caso", "Case"), caseName),
      el("button", { class: "btn primary", onclick: save, title: t("Grava uma nova versão (nunca sobrescreve)", "Saves a new version (never overwrites)") }, t("Salvar", "Save")),
      caseSel,
      el("button", { class: "btn", onclick: () => { st = fresh(); loaded = null; paintScen(); paintAsof(); shape = ""; schedule(0); } }, t("Padrões", "Defaults")),
      seedBtn,
      el("button", { class: "btn", onclick: () => void first(true), title: t("Recarregar demonstrações, preço e WACC", "Reload filings, price and WACC") }, t("Atualizar", "Refresh")),
      xlsxBtn,
      el("span", { class: "tb-spacer" }),
      el("button", { class: "btn ghost", onclick: () => v.run(`${sec} FFLD`),
                     title: t("Football field: faixas de valor por ação do DCF, múltiplos de pares, P/L próprio, analistas e preço (FFLD)",
                              "Football field: value-per-share ranges from DCF, peer multiples, own P/E, analysts and price (FFLD)") }, el("span", { class: "mn" }, "FFLD")),
      el("button", { class: "btn ghost", onclick: () => { setDcfContext(sec, JSON.stringify(toA(st))); v.run(`${sec} DCFMC`); },
                     title: t("Monte Carlo do DCF: distribuição do valor por ação e tornado das premissas (DCFMC)",
                              "DCF Monte Carlo: per-share value distribution and tornado of the drivers (DCFMC)") }, el("span", { class: "mn" }, "DCFMC")));
    paintScen();

    // ---------------------------------------------------------------- recompute (debounced, stateless calc route)
    function schedule(ms = 450) {
      if (timer) clearTimeout(timer);
      timer = setTimeout(() => void recalc(), ms);
    }
    async function recalc() {
      ctl?.abort();
      ctl = new AbortController();
      const signal = ctl.signal;
      try {
        const r = await api(`/api/dcf/${sec}/calc?${qs({ a: JSON.stringify(toA(st)) })}`, { signal });
        d = r;
        paint();
      } catch (e) {
        if ((e as any)?.name === "AbortError") return;
        fill(results, el("div", { class: "err", role: "alert" }, String((e as Error).message)));
      }
    }
    async function first(refresh = false) {
      loading(v, t("CVM/SEC, cotação e WACC", "CVM/SEC, quote and WACC"));
      try {
        const r = await api(`/api/dcf/${sec}/calc?${qs({ a: JSON.stringify(toA(st)), refresh: refresh ? 1 : undefined })}`, { signal: v.signal });
        d = r;
        shape = "";
        fill(v.body, head, assumptions, results);
        paint();
        void refreshCases();
      } catch (e) {
        showError(v, e);
      }
    }

    function paint() {
      const sig = `${d.model}|${d.settings.years}|${d.settings.base}|${(d.projection ?? []).map((r: any) => r.label).join(",")}|${d.missing.join(",")}`;
      if (sig !== shape) {
        shape = sig;
        placeholders.length = 0;
        fill(assumptions, ...buildAssumptions());
      } else {
        placeholders.forEach((f) => f());
      }
      fill(head, ...buildHead());
      fill(results, ...buildResults());
      v.subtitle(`${d.name ?? d.ticker} · ${d.model === "rim" ? t("lucro residual", "residual income") : "FCFF"}`);
      setExport();
      const avail = (d.basis?.filings ?? []).map((f: any) => f.available_at).filter(Boolean).sort().pop();
      v.status({ source: (d.basis?.sources ?? []).join(" · "), published: avail, ingested: d.built_at,
                 base: d.model === "rim" ? t("lucro residual + DDM · Ke", "residual income + DDM · Ke") : t("FCFF · WACC", "FCFF · WACC"),
                 badge: Object.keys(d.errors ?? {}).length ? "stale" : "fresh", badgeText: t("calculado", "computed") });
    }

    // ---------------------------------------------------------------- inputs
    const box = (val: number | null | undefined, ph: () => string, onSet: (n: number | null) => void, title?: string, width?: string) => {
      const inp = el("input", { class: `field num dcf-in${val != null ? " dcf-ed" : ""}`, value: val == null ? "" : String(val), title, inputmode: "decimal",
                                style: width ? { width } : undefined }) as HTMLInputElement;
      const upd = () => { inp.placeholder = ph(); };
      upd();
      placeholders.push(upd);
      // Every keystroke updates the assumptions and recomputes after a pause; Enter recomputes at once.
      const apply = (ms: number) => {
        const n = parseNum(inp.value);
        if (n !== null && !Number.isFinite(n)) { inp.setCustomValidity(t("número inválido", "invalid number")); inp.reportValidity(); return; }
        inp.setCustomValidity("");
        inp.classList.toggle("dcf-ed", n !== null);
        onSet(n);
        schedule(ms);
      };
      inp.addEventListener("input", () => apply(600));
      inp.addEventListener("keydown", (e) => { if (e.key === "Enter") apply(0); });
      return inp;
    };
    const fmtIn = (x: number | null | undefined, scale = 1, dg = 2) => (x == null ? "" : num(x / scale, dg));

    function buildAssumptions(): (Node | null)[] {
      const rim = d.model === "rim";
      const n: number = d.settings.years;
      const labels: string[] = (d.projection ?? []).length
        ? d.projection.map((r: any) => r.label) : Array.from({ length: n }, (_, i) => `${t("Ano", "Year")} ${i + 1}`);
      const sel = (opts: [string, string][], cur: string, onChange: (x: string) => void) =>
        el("select", { onchange: (e: Event) => onChange((e.target as HTMLSelectElement).value) },
          ...opts.map(([val, lab]) => el("option", { value: val, selected: val === cur }, lab)));
      const scalars = (rim ? SC_RIM : SC_FCFF).map(([k, pt, en, scale, dg]) => {
        const x = d.inputs[k];
        return el("label", { title: x ? [x.source, x.date ? date(x.date) : null, x.note].filter(Boolean).join(" · ") : undefined },
          t(pt, en), box(st[k] != null ? Number((st[k] / scale).toFixed(6)) : null, () => fmtIn(d.inputs[k]?.default, scale, dg),
            (v2) => { st[k] = v2 == null ? undefined : v2 * scale; }, undefined, "84px"));
      });
      const settings = el("div", { class: "form" },
        el("label", {}, t("Anos", "Years"), sel(["5", "6", "7", "8", "9", "10"].map((x) => [x, x]), String(n), (x) => { st.years = Number(x); schedule(0); })),
        !rim ? el("label", { title: t("Ponto de partida das projeções", "Projection starting point") }, t("Base", "Base"),
          sel([["ltm", t("12 meses (LTM)", "Last 12 months")], ["fy", t("Último exercício", "Last fiscal year")]], d.settings.base, (x) => { st.base = x; schedule(0); })) : null,
        !rim ? el("label", {}, t("Perpetuidade", "Terminal value"),
          sel([["gordon", "Gordon (g)"], ["exit", t("Múltiplo de saída", "Exit multiple")]], d.settings.tv, (x) => { st.tv = x; schedule(0); })) : null,
        !rim ? el("label", {}, t("Meio do ano", "Mid-year"),
          el("input", { type: "checkbox", class: "switch", checked: d.settings.mid, onchange: (e: Event) => { st.mid = (e.target as HTMLInputElement).checked; schedule(0); } })) : null,
        el("label", {}, t("Modelo", "Model"),
          sel([["auto", t("automático", "automatic")], ["fcff", "FCFF"], ["rim", t("lucro residual", "residual income")]], st.model ?? "auto",
            (x) => { st.model = x === "auto" ? undefined : x; schedule(0); })),
        ...scalars);

      // Drivers: historical median | from | to | per-year cells (fade first, then per-year overrides).
      const drvDefs = rim ? DRV_RIM : DRV_FCFF;
      const spec = (k: string) => (st.drivers[k] ??= {});
      const drvRows = drvDefs.map(([k, pt, en]) => {
        const dd = () => d.drivers[k] ?? {};
        return el("tr", {},
          el("td", { class: "lbl", title: dd().source }, t(pt, en)),
          el("td", { class: "med", title: t("Mediana histórica (padrão)", "Historical median (default)") }, p1(dd().median, 1) ?? "—"),
          el("td", {}, box(st.drivers[k]?.from, () => fmtIn(dd().default?.[0], 1, 2), (x) => { spec(k).from = x ?? undefined; }, t("De (ano 1) — transição linear até 'Até'", "From (year 1) — linear fade to 'To'"))),
          el("td", {}, box(st.drivers[k]?.to, () => fmtIn(dd().default?.[n - 1], 1, 2), (x) => { spec(k).to = x ?? undefined; }, t("Até (último ano)", "To (last year)"))),
          el("td", { class: "gap" }),
          ...Array.from({ length: n }, (_, i) => el("td", {}, box(st.drivers[k]?.years?.[i], () => fmtIn(dd().values?.[i], 1, 2), (x) => {
            const s = spec(k);
            s.years = Array.from({ length: n }, (_, j) => s.years?.[j] ?? null);
            s.years[i] = x;
          }, `${labels[i]}`))));
      });
      const drv = el("table", { class: "grid dcf-drv" },
        el("thead", {}, el("tr", {}, el("th", {}, t("Premissa", "Driver")), el("th", {}, t("Mediana", "Median")), el("th", {}, t("De", "From")),
          el("th", {}, t("Até", "To")), el("th", {}), ...labels.map((l) => el("th", {}, l)))),
        el("tbody", {}, ...drvRows));

      // Cost of capital components (pass-through to WACC) and scenario shifts.
      const w = d.wacc?.inputs ?? {};
      const wbox = el("div", { class: "form" }, ...WACC_IN.filter(([k]) => !rim || ["rf", "beta", "erp", "crp"].includes(k)).map(([k, pt, en]) => {
        const scale = k === "e" || k === "d" ? 1e9 : 1;
        const wt = w[k] ? [w[k].source, w[k].date ? date(w[k].date) : null, basisText(w[k].basis, w[k].hybrid), w[k].note] : [];
        return el("label", { title: wt.filter(Boolean).join(" · ") || undefined, class: w[k]?.hybrid ? "down dcf-hyb" : undefined }, t(pt, en),
          box(st.wacc_inputs[k] != null ? st.wacc_inputs[k] / scale : null, () => fmtIn(w[k]?.default, scale, 2),
            (x) => { if (x == null) delete st.wacc_inputs[k]; else st.wacc_inputs[k] = x * scale; }, undefined, "70px"));
      }));
      const keys = SHIFT_KEYS[d.model] ?? [];
      const shiftTbl = el("table", { class: "grid dcf-drv" },
        el("thead", {}, el("tr", {}, el("th", {}, t("Choques (p.p.)", "Shifts (pp)")), ...keys.map((k) => el("th", {}, t(SHIFT_LBL[k][0], SHIFT_LBL[k][1]))))),
        el("tbody", {}, ...SCEN.filter(([s]) => s !== "base").map(([s, pt, en]) => el("tr", {},
          el("td", { class: "lbl" }, t(pt, en)),
          ...keys.map((k) => el("td", {}, box(st.shifts[s]?.[k] ?? null, () => fmtIn(d.shifts?.[s]?.[k] ?? 0, 1, 1),
            (x) => { (st.shifts[s] ??= {})[k] = x; if (x == null) delete st.shifts[s][k]; }, undefined, "52px")))))));
      return [
        el("div", { class: "sect" }, t("Premissas", "Assumptions"),
          el("span", { class: "dcf-legend" },
            t("campo com borda = editável · azul = valor seu · vazio = padrão (dica) · Enter recalcula",
              "bordered field = editable · blue = your value · empty = default (hint) · Enter recalculates"))),
        settings, drv,
        el("details", { class: "dcf-more" }, el("summary", {}, rim ? t("Componentes do Ke (CAPM)", "Ke components (CAPM)") : t("Componentes do WACC", "WACC components")),
          wbox, d.wacc ? el("div", { class: "note info" },
            rim ? `Ke = ${p1(d.wacc.ke, 2) ?? "—"}` : `WACC = ${p1(d.wacc.wacc, 2) ?? "—"} · Ke ${p1(d.wacc.ke, 2) ?? "—"} · Kd' ${p1(d.wacc.kd_after_tax, 2) ?? "—"} · E/(D+E) ${d.wacc.we == null ? "—" : pct(d.wacc.we, 1)}`,
            t(" — o campo WACC/Ke acima, se preenchido, prevalece.", " — the WACC/Ke field above, when filled, wins.")) : null),
        el("details", { class: "dcf-more" }, el("summary", {}, t("Cenários: choques sobre a base", "Scenarios: shifts on the base case")), shiftTbl),
      ];
    }

    // ---------------------------------------------------------------- results
    const cur = () => (d.currency === "USD" ? "US$" : "R$");
    /** Historical (as of a date), HYBRID (current data filled in, marked) or current-data valuation. */
    function pitChip(): HTMLElement | null {
      const p = d.pit;
      if (!p) return null;
      if (p.mode === "current") {
        return el("span", { class: "covchip", title: t("Sem data-base: entradas atuais, cada uma com sua data (detalhes em Base de dados)", "No as-of date: current inputs, each with its date (details under Data basis)") },
          `${t("Dados atuais", "Current data")} · ${date(p.valuation_date)}`);
      }
      if (p.mode === "hybrid") {
        return el("span", { class: "covchip down", title: t(`Dados atuais em: ${p.hybrid.join(", ")}`, `Current data in: ${p.hybrid.join(", ")}`) },
          `${t("HÍBRIDO", "HYBRID")} @ ${date(p.asof)} · ${t("atuais", "current")}: ${p.hybrid.join(", ")}`);
      }
      return el("span", { class: "covchip", title: t("Todas as entradas como eram na data-base", "Every input as it was on the as-of date") },
        `${t("Histórico", "Historical")} @ ${date(p.asof)}`);
    }
    /** One KPI tile (reference 3): caption, figure, foot; `cls` colours the figure (up / down). */
    const kpi = (label: string, value: string | null | undefined, foot?: string | null, cls?: string, title?: string) =>
      el("div", { class: "kpi", title },
        el("div", { class: "kpi-l" }, label),
        el("div", { class: `kpi-v${cls ? ` ${cls}` : ""}${value == null ? " missing" : ""}` }, value ?? "—"),
        foot ? el("div", { class: "kpi-f" }, foot) : null);
    function buildHead(): (Node | null)[] {
      const val = d.valuation;
      const scen = SCEN.find((s) => s[0] === d.settings.scenario);
      const rim = d.model === "rim";
      // Headline figures as KPI tiles; the same figures stay in the summary below with every step of the bridge.
      const kpis = val ? el("div", { class: "kpis sm dcf-kpis" },
        kpi(t("Valor por ação", "Value per share"), val.per_share == null ? null : `${cur()} ${num(val.per_share, 2)}`,
          scen ? `${t("Cenário", "Scenario")}: ${t(scen[1], scen[2])}` : null),
        kpi(t("Preço", "Price"), val.price == null ? null : `${cur()} ${num(val.price, 2)}`),
        kpi(t("Potencial", "Upside"), sgn(val.upside), t("vs preço", "vs price"), val.upside == null ? "" : signClass(val.upside)),
        kpi(rim ? "Ke" : "WACC", p1(rim ? val.ke : val.wacc, 2), `g ${p1(val.g, 2) ?? "—"}`),
        kpi(t("Perpetuidade", "Terminal"), p1(val.tv_pct, 0), rim ? t("do valor", "of value") : t("do EV", "of EV"),
          (val.tv_pct ?? 0) > 75 ? "down" : "",
          (val.tv_pct ?? 0) > 75 ? t("Peso da perpetuidade acima de 75%", "Terminal value weight above 75%") : undefined)) : null;
      const chips = el("div", { class: "chips dcf-chips" },
        // As of a date the model is not taken from today's sector: with no dated evidence the worker values nothing
        // and asks for the choice (the Modelo selector in the toolbar; pit.classification.basis "missing").
        d.pit?.classification?.basis === "missing"
          ? el("span", { class: "covchip down", role: "status", title: tr(d.model_reason) },
              t("Modelo: escolha FCFF ou lucro residual", "Model: choose FCFF or residual income"))
          : el("span", { class: "covchip", title: tr(d.model_reason) }, d.model === "rim" ? t("Lucro residual + DDM", "Residual income + DDM") : "FCFF · WACC"),
        d.sector ? el("span", { class: "covchip" }, d.sector) : null,
        // value, price, upside, terminal weight and scenario are the KPI tiles above when there is a valuation
        !val && scen ? el("span", { class: "covchip" }, `${t("Cenário", "Scenario")}: ${t(scen[1], scen[2])}`) : null,
        pitChip(),
        d.pit?.coverage === "incomplete" ? el("span", { class: "covchip down", role: "status",
          title: t("Sem dado em ou antes da data-base; informe como premissa (fica marcada como sua) ou marque Híbrido", "No data on or before the as-of date; enter it as an assumption (labelled yours) or tick Hybrid") },
          `${t("Cobertura incompleta", "Incomplete coverage")}: ${d.pit.missing.join(", ")}`) : null,
        d.missing?.length ? el("span", { class: "covchip down" }, `${t("Faltam", "Missing")}: ${d.missing.join(", ")}`) : null,
        ...Object.entries(d.errors ?? {}).map(([k, e]) => el("span", { class: "covchip down", title: String(e) }, `${k}: ${t("falhou", "failed")}`)));
      return [kpis, chips, el("div", { class: "note info" }, tr(d.model_reason))];
    }

    function buildResults(): (Node | null)[] {
      const out: (Node | null)[] = [];
      for (const w of d.warnings ?? []) out.push(el("div", { class: "dcf-warn", role: "alert" }, tr(w)));
      if (!d.valuation) {
        out.push(el("div", { class: "empty" }, t("Preencha as premissas que faltam (campos com borda, em Premissas) para avaliar.", "Fill in the missing inputs (the bordered fields under Assumptions) to value the company.")));
        out.push(...basisSection());
        return out;
      }
      out.push(el("div", { class: "dcf-split" }, summary(), scenarios()));
      out.push(reverseLine());
      out.push(el("div", { class: "sect" }, d.model === "rim" ? t("Projeção (histórico em cinza)", "Projection (history in grey)") : t("Projeção do FCFF (histórico em cinza)", "FCFF projection (history in grey)")));
      const pg = projection().grid;
      pg.classList.add("stmt");
      out.push(el("div", { class: "dcf-proj" }, pg));
      out.push(el("div", { class: "sect" }, t("Sensibilidade do valor por ação (verde = acima do preço; contorno = caso atual)", "Value-per-share sensitivity (green = above price; outline = current case)")));
      out.push(el("div", { class: "dcf-split" }, ...grids()));
      out.push(...basisSection());
      return out;
    }

    function kv(rows: [string, string | null, string?][]) {
      // the bridge: "= …" lines (EV, equity, value per share) are its totals
      return el("dl", { class: "kv r dcf-sum" }, ...rows.flatMap(([k, val, cls]) => {
        const tot = k.startsWith("=") ? " dcf-tot" : "";
        return [el("dt", { class: tot.trim() }, k), el("dd", { class: `${cls ?? ""}${val == null ? " missing" : ""}${tot}`.trim() }, val ?? "—")];
      }));
    }

    function summary(): HTMLElement {
      const v0 = d.valuation;
      const c = cur();
      if (d.model === "rim") {
        return el("div", {}, el("div", { class: "sect" }, t("Valor (lucro residual)", "Value (residual income)")), kv([
          [t("PL dos controladores (BV0)", "Book equity (BV0)"), `${c} ${big(v0.bv0)}`],
          [t("+ Σ VP lucro residual", "+ Σ PV residual income"), `${c} ${big(v0.sum_pv_ri)}`],
          [t("+ VP perpetuidade", "+ PV terminal"), `${c} ${big(v0.pv_tv)} (${p1(v0.tv_pct, 0) ?? "—"})`],
          [t("= Valor do patrimônio", "= Equity value"), `${c} ${big(v0.value)}`],
          [t("÷ Ações", "÷ Shares"), big(v0.shares)],
          [t("= Valor por ação", "= Value per share"), `${c} ${num(v0.per_share, 2)}`],
          [t("Potencial vs preço", "Upside vs price"), sgn(v0.upside), signClass(v0.upside)],
          [t("DDM de Gordon por ação", "Gordon DDM per share"), v0.ddm_per_share == null ? null : `${c} ${num(v0.ddm_per_share, 2)} (${sgn(v0.ddm_upside) ?? "—"})`],
          [t("Ke · g · g sustentável", "Ke · g · sustainable g"), `${p1(v0.ke, 2)} · ${p1(v0.g, 2)} · ${p1(v0.sustainable_g, 1)}`],
          [t("P/VP implícito vs mercado", "Implied vs market P/B"), `${mult(v0.implied_pb) ?? "—"} vs ${mult(v0.market_pb) ?? "—"}`],
          [t(`P/L implícito vs mercado (${v0.ref_label})`, `Implied vs market P/E (${v0.ref_label})`), `${mult(v0.implied_pe) ?? "—"} vs ${mult(v0.market_pe) ?? "—"}`],
        ]));
      }
      return el("div", {}, el("div", { class: "sect" }, t("Valor (FCFF)", "Value (FCFF)")), kv([
        [t("Σ VP do FCFF", "Σ PV of FCFF"), `${c} ${big(v0.sum_pv)}`],
        [t("+ VP da perpetuidade", "+ PV of terminal value"), `${c} ${big(v0.pv_tv)} (${p1(v0.tv_pct, 0) ?? "—"} ${t("do EV", "of EV")})`, (v0.tv_pct ?? 0) > 75 ? "down" : ""],
        [t("= EV", "= EV"), `${c} ${big(v0.ev)}`],
        [t("− Dívida líquida", "− Net debt"), `${c} ${big(v0.net_debt)}`],
        [t("− Minoritários", "− Minorities"), `${c} ${big(v0.minorities)}`],
        [t("+ Ativos não operacionais", "+ Non-operating assets"), `${c} ${big(v0.nonop)}`],
        [t("= Patrimônio", "= Equity"), `${c} ${big(v0.equity)}`],
        [t("÷ Ações", "÷ Shares"), big(v0.shares)],
        [t("= Valor por ação", "= Value per share"), `${c} ${num(v0.per_share, 2)}`],
        [t("Potencial vs preço", "Upside vs price"), sgn(v0.upside), signClass(v0.upside)],
        [t("WACC · g · múltiplo", "WACC · g · multiple"), `${p1(v0.wacc, 2)} · ${p1(v0.g, 2)} · ${mult(v0.exit) ?? "—"} (${v0.method === "exit" ? t("saída", "exit") : "Gordon"})`],
        [t(`EV/EBITDA implícito vs mercado (${v0.ref_label})`, `Implied vs market EV/EBITDA (${v0.ref_label})`), `${mult(v0.implied_ev_ebitda) ?? "—"} vs ${mult(v0.market_ev_ebitda) ?? "—"}`],
        [t("EV/EBITDA implícito (ano 1)", "Implied EV/EBITDA (year 1)"), mult(v0.implied_ev_ebitda_fwd)],
        [t(`P/L implícito vs mercado (${v0.ref_label})`, `Implied vs market P/E (${v0.ref_label})`), `${mult(v0.implied_pe) ?? "—"} vs ${mult(v0.market_pe) ?? "—"}`],
        [t("Múltiplo implícito no Gordon · g implícito no múltiplo", "Gordon-implied multiple · multiple-implied g"),
          `${mult(v0.gordon_implied_exit) ?? "—"} · ${p1(v0.exit_implied_g, 2) ?? "—"}`],
      ]));
    }

    function scenarios(): HTMLElement {
      const rows = SCEN.map(([k, pt, en]) => {
        const s = d.scenarios?.[k] ?? {};
        const sh = Object.entries(s.shift ?? {}).map(([sk, x]) => {
          const lb = SHIFT_LBL[sk];
          return `${lb ? t(lb[0], lb[1]) : sk} ${Number(x) > 0 ? "+" : ""}${num(Number(x), 1)}`;
        }).join(" · ");
        return { key: k, name: t(pt, en), per_share: s.per_share, upside: s.upside, ddm: s.ddm_per_share, shift: sh || "—" };
      });
      const cols: Col<any>[] = [
        { key: "name", label: t("Cenário", "Scenario") },
        { key: "per_share", label: `${t("Valor/ação", "Value/share")} (${cur()})`, num: true, fmt: (x) => num(x, 2) },
        { key: "upside", label: t("Potencial", "Upside"), num: true, fmt: (x) => sgn(x), cls: (x) => signClass(x) },
        ...(d.model === "rim" ? [{ key: "ddm", label: t("DDM/ação", "DDM/share"), num: true, fmt: (x: any) => num(x, 2) } as Col<any>] : []),
        { key: "shift", label: t("Choques (p.p.)", "Shifts (pp)") },
      ];
      return el("div", {}, el("div", { class: "sect" }, t("Cenários (clique para usar)", "Scenarios (click to use)")),
        table(rows, cols, { rowClass: (r) => (r.key === d.settings.scenario ? "sel dcf-cur" : ""),
                            onRow: (r) => { st.scenario = r.key; paintScen(); schedule(0); } }));
    }

    function reverseLine(): HTMLElement {
      const r = d.reverse ?? {};
      const c = cur();
      if (r.price == null) return el("div", { class: "dcf-rev muted" }, t("DCF reverso: sem preço ou número de ações.", "Reverse DCF: no price or share count."));
      const val = (x: any) => (x?.value == null ? t(`sem solução entre ${num(x?.range?.[0], 0)}% e ${num(x?.range?.[1], 0)}%`, `no solution between ${num(x?.range?.[0], 0)}% and ${num(x?.range?.[1], 0)}%`) : p1(x.value, 1));
      if (d.model === "rim") {
        return el("div", { class: "dcf-rev" }, el("b", {}, t("DCF reverso: ", "Reverse DCF: ")),
          t(`o preço de ${c} ${num(r.price, 2)} implica ROE de `, `the ${c} ${num(r.price, 2)} price implies an ROE of `), el("b", {}, val(r.roe)),
          t(" em todos os anos (payout, Ke e g mantidos).", " in every year (payout, Ke and g held)."));
      }
      return el("div", { class: "dcf-rev" }, el("b", {}, t("DCF reverso: ", "Reverse DCF: ")),
        t(`o preço de ${c} ${num(r.price, 2)} implica crescimento da receita de `, `the ${c} ${num(r.price, 2)} price implies revenue growth of `),
        el("b", {}, val(r.growth)), t(" a.a. em todos os anos (margem mantida) — ou margem EBIT de ", " a year in every year (margin held) — or an EBIT margin of "),
        el("b", {}, val(r.margin)), t(" (crescimento mantido).", " (growth held)."));
    }

    // Projection table: history (grey) | median | forecast.
    function projection() {
      const rim = d.model === "rim";
      const hist: any[] = d.history ?? [];
      const proj: any[] = d.projection ?? [];
      type Item = [key: string, pt: string, en: string, kind: "m" | "p" | "x" | "f", hkey?: string | null, med?: string | null, key?: boolean];
      const items: Item[] = rim ? [
        ["bv_begin", "PL inicial", "Opening book equity", "m", null],
        ["ni", "Lucro (controladores)", "Net income (shareholders)", "m", "ni"],
        ["roe", "ROE %", "ROE %", "p", "roe", "roe", true],
        ["div", "Dividendos + recompras", "Dividends + buybacks", "m", "_paid"],
        ["payout", "Payout %", "Payout %", "p", "payout", "payout"],
        ["bv_end", "PL final", "Closing book equity", "m", "equity"],
        ["ri", "Lucro residual (ROE − Ke) × PL", "Residual income (ROE − Ke) × BV", "m", null, null, true],
        ["df", "Fator de desconto", "Discount factor", "f", null],
        ["pv_ri", "VP do lucro residual", "PV of residual income", "m", null],
      ] : [
        ["revenue", "Receita", "Revenue", "m", "revenue", null, true],
        ["growth", "Crescimento %", "Growth %", "p", "growth", "growth"],
        ["ebit", "EBIT", "EBIT", "m", "ebit"],
        ["margin", "Margem EBIT %", "EBIT margin %", "p", "margin", "margin"],
        ["da", "D&A", "D&A", "m", "da"],
        ["da_pct", "D&A % receita", "D&A % revenue", "p", "da_pct", "da"],
        ["ebitda", "EBITDA", "EBITDA", "m", "ebitda"],
        ["tax_rate", "Alíquota %", "Tax rate %", "p", "tax_rate", "tax"],
        ["nopat", "NOPAT = EBIT × (1 − t)", "NOPAT = EBIT × (1 − t)", "m", "nopat"],
        ["capex", "Capex", "Capex", "m", "capex"],
        ["capex_pct", "Capex % receita", "Capex % revenue", "p", "capex_pct", "capex"],
        ["nwc", "Capital de giro operacional", "Operating working capital", "m", "nwc"],
        ["nwc_pct", "Capital de giro % receita", "Working capital % revenue", "p", "nwc_pct", "nwc"],
        ["dnwc", "Δ capital de giro", "Δ working capital", "m", "dnwc"],
        ["fcff", "FCFF", "FCFF", "m", "fcff", null, true],
        ["frac", "Fração do período", "Share of period", "x", null],
        ["df", "Fator de desconto", "Discount factor", "f", null],
        ["pv", "VP do FCFF", "PV of FCFF", "m", null],
      ];
      const fmt = (x: any, kind: string) => (x == null ? null : kind === "m" ? big(x) : kind === "p" ? num(x, 1) : kind === "x" ? pct(x, 0) : num(x, 4));
      const rows = items.map(([k, pt, en, kind, hk, mk, isKey]) => {
        const r: Record<string, any> = { item: t(pt, en), kind, key: isKey };
        hist.forEach((h, i) => { r[`h${i}`] = hk === "_paid" ? ((h.dividends ?? 0) + (h.buybacks ?? 0) || null) : hk ? h[hk] : null; });
        r.med = mk ? d.medians?.[mk] : null;
        proj.forEach((p, i) => { r[`f${i}`] = p[k]; });
        return r;
      });
      const cols: Col<any>[] = [
        { key: "item", label: cur(), width: "190px" },
        ...hist.map((h, i): Col<any> => ({ key: `h${i}`, label: h.label, num: true, fmt: (x, r) => fmt(x, r.kind), cls: () => "dcf-hist",
                                           headTitle: t(`${h.doc} ${h.end}${h.available_at ? ` · disponível em ${h.available_at}` : ""}`, `${h.doc} ${h.end}${h.available_at ? ` · available ${h.available_at}` : ""}`) })),
        { key: "med", label: t("Mediana", "Median"), num: true, fmt: (x) => (x == null ? null : num(x, 1)), cls: () => "dcf-med",
          headTitle: t("Mediana dos últimos 5 exercícios (padrão das premissas)", "Median of the last 5 fiscal years (driver default)") },
        ...proj.map((p, i): Col<any> => ({ key: `f${i}`, label: p.label, num: true, fmt: (x, r) => fmt(x, r.kind), headTitle: p.end })),
      ];
      // statement look (reference 19): money lines are blocks, ratios and factors hang under them as detail rows
      return { grid: table(rows, cols, { rowClass: (r) => (r.key ? "dcf-key tot" : r.kind === "m" ? "" : "det") }), rows, cols };
    }

    function grids(): HTMLElement[] {
      const s = d.sensitivity ?? {};
      const price = s.price;
      const c = cur();
      const mk = (g: any, title: string, rowLbl: string, colFmt: (x: number) => string) => {
        if (!g?.rows?.length || !g?.cols?.length) return el("div");
        const rows = g.rows.map((rv: number, i: number) => {
          const r: Record<string, any> = { _row: rv, _i: i };
          g.cols.forEach((_: number, j: number) => { r[`c${j}`] = g.values[i][j]; });
          return r;
        });
        const cols: Col<any>[] = [
          { key: "_row", label: rowLbl, num: true, fmt: (x) => p1(x, 2) },
          ...g.cols.map((cv: number, j: number): Col<any> => ({
            key: `c${j}`, label: colFmt(cv), num: true, fmt: (x) => num(x, 2), heat: price != null,
            raw: (r) => (r[`c${j}`] == null || price == null ? null : r[`c${j}`] / price - 1),
            cls: (_, r) => (r._i === 2 && j === 2 ? "dcf-base" : ""),
            title: (r) => (r[`c${j}`] == null || price == null ? undefined : t(`${c} ${num(r[`c${j}`], 2)} · potencial ${sgn((r[`c${j}`] / price - 1) * 100)}`,
                                                                                `${c} ${num(r[`c${j}`], 2)} · upside ${sgn((r[`c${j}`] / price - 1) * 100)}`)),
          })),
        ];
        return el("div", { class: "dcf-sens" }, el("div", { class: "cap dcf-gt" }, title), table(rows, cols));
      };
      if (d.model === "rim") {
        return [mk(s.ke_g, t("Ke (linhas) × g (colunas)", "Ke (rows) × g (columns)"), "Ke \\ g", (x) => p1(x, 2) ?? ""),
                mk(s.ke_roe, t("Ke × ROE médio (choque uniforme)", "Ke × average ROE (uniform shift)"), "Ke \\ ROE", (x) => p1(x, 1) ?? "")];
      }
      return [mk(s.wacc_g, t("WACC (linhas) × g (colunas) — Gordon", "WACC (rows) × g (columns) — Gordon"), "WACC \\ g", (x) => p1(x, 2) ?? ""),
              mk(s.wacc_exit, t("WACC × múltiplo de saída (EV/EBITDA)", "WACC × exit multiple (EV/EBITDA)"), "WACC \\ x", (x) => mult(x) ?? "")];
    }

    function basisSection(): (Node | null)[] {
      const b = d.basis ?? {};
      const fcols: Col<any>[] = [
        { key: "label", label: t("Período", "Period") },
        { key: "doc", label: t("Documento", "Filing") },
        { key: "versao", label: t("Versão", "Version"), num: true },
        { key: "dt_refer", label: t("Data-base", "Period end"), fmt: (x) => date(x) },
        { key: "available_at", label: d.market === "BR" ? t("Recebido pela CVM (DT_RECEB)", "Received by CVM (DT_RECEB)") : t("Arquivado na SEC", "Filed with the SEC"), fmt: (x) => date(x) },
        { key: "escala", label: t("Escala", "Scale") },
      ];
      const bal = b.balance ?? {};
      const sh = b.shares ?? {};
      const px = b.price ?? {};
      const notes = [...(d.notes ?? []).map(tr), tr(b.units)];
      const p = d.pit ?? {};
      const scale = (k: string) => (["net_debt", "equity", "e", "d"].includes(k) ? "m" : ["shares"].includes(k) ? "n" : "r");
      const pitRows = Object.entries(p.components ?? {}).map(([k, c]: [string, any]) => ({
        key: k, item: PIT_LBL[k] ? t(PIT_LBL[k][0], PIT_LBL[k][1]) : k, value: c.value, date: c.date,
        // share events the as-traded conversion used (date, type, factor): a suspicious brapi event shows here
        source: [c.source, ...(c.events ?? []).map((e: any) => `${t("evento", "event")} ${date(e.date)} ${e.type ?? ""} ×${num(e.factor, 4)}`)].filter(Boolean).join(" · "),
        basis: basisText(c.basis, c.hybrid), hybrid: c.hybrid, missing: c.basis === "missing",
      }));
      const pitCols: Col<any>[] = [
        { key: "item", label: t("Entrada", "Input"), width: "150px" },
        { key: "value", label: t("Valor", "Value"), num: true,
          fmt: (x, r) => (x == null ? null : typeof x === "string" ? x : scale(r.key) === "m" ? `${cur()} ${big(x)}` : scale(r.key) === "n" ? big(x) : num(x, 2)) },
        { key: "date", label: t("Data", "Date"), width: "84px", fmt: (x) => (x ? date(x) : null) },
        { key: "basis", label: t("Base", "Basis"), cls: (_, r) => (r.hybrid || r.missing ? "down" : "") },
        { key: "source", label: t("Fonte", "Source") },
      ];
      const pitHead = p.mode === "current"
        ? t(`Entradas: dados atuais (${date(p.valuation_date)}), data e fonte de cada uma`, `Inputs: current data (${date(p.valuation_date)}), date and source of each`)
        : t(`Entradas em ${date(p.asof)} (${p.mode === "hybrid" ? "HÍBRIDO" : "histórico"}; cobertura ${p.coverage === "complete" ? "completa" : "incompleta"})`,
            `Inputs as of ${date(p.asof)} (${p.mode === "hybrid" ? "HYBRID" : "historical"}; coverage ${p.coverage})`);
      return [
        pitRows.length ? el("details", { class: "dcf-more", open: p.mode === "hybrid" || p.coverage === "incomplete" },
          el("summary", {}, pitHead), table(pitRows, pitCols, { fit: true }),
          p.future_refused?.length ? el("div", { class: "note" }, t(`Recusados por terem data posterior à data-base: ${p.future_refused.join(", ")}`,
                                                                    `Refused for being dated after the as-of date: ${p.future_refused.join(", ")}`)) : null) : null,
        el("details", { class: "dcf-more", open: false },
          el("summary", {}, t(`Base de dados: ${b.filings?.length ?? 0} demonstrações, unidades e fontes`, `Data basis: ${b.filings?.length ?? 0} filings, units and sources`)),
          table(b.filings ?? [], fcols),
          el("dl", { class: "kv" },
            el("dt", {}, t("Balanço usado", "Balance sheet used")), el("dd", {}, `${bal.label ?? "—"} (${date(bal.date)})${bal.available_at ? ` · ${t("disponível em", "available")} ${date(bal.available_at)}` : ""}`),
            el("dt", {}, t("Ações", "Shares")), el("dd", {}, sh.source ?? "—"),
            el("dt", {}, t("Preço", "Price")), el("dd", {}, `${px.source ?? "—"} ${px.date ? `· ${date(px.date)}` : ""}`),
            el("dt", {}, t("Data da avaliação", "Valuation date")), el("dd", {}, date(b.valuation_date)),
            el("dt", {}, t("Fontes", "Sources")), el("dd", {}, (b.sources ?? []).join(" · ")),
            el("dt", {}, t("Identificador", "Identifier")), el("dd", {}, b.id ?? "—")),
          el("ul", { class: "dcf-notes" }, ...notes.filter(Boolean).map((n) => el("li", {}, n)))),
      ];
    }

    function setExport() {
      v.setExport(() => {
        if (!d.valuation) return { name: `${d.ticker}_dcf`, header: [t("Aviso", "Note")], rows: (d.warnings ?? []).map((w: any) => [tr(w)]) };
        const { rows, cols } = projection();
        const main = tableExport(`${d.ticker}_dcf_${d.settings.scenario}`, rows, cols);
        const val = d.valuation;
        const extra = Object.entries(val).filter(([, x]) => typeof x === "number" || typeof x === "string").map(([k, x]) => [k, x as any]);
        const p = d.pit ?? {};
        const pit = [["asof", p.asof ?? ""], ["mode", p.mode ?? ""], ["coverage", p.coverage ?? ""], ["missing", (p.missing ?? []).join(" ")],
          ...Object.entries(p.components ?? {}).map(([k, c]: [string, any]) => [`input.${k}`, c.value ?? "", c.date ?? "", c.basis ?? "", c.source ?? ""])];
        return { ...main, rows: [...main.rows, [], [t("Resumo", "Summary")], ...extra, ["model", d.model], ...pit, ["assumptions", JSON.stringify(toA(st))]] };
      }, { manifests: [d.manifest] });  // set on every paint: the answer shown
    }

    await first();
  },
});
