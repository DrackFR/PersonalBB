// XSCR — cross-sectional screen of US companies on SEC XBRL frames (worker: xbrlscreen.py, GET /api/xscr and
// /api/xscr/concepts): "revenue above $10 B and net margin above 20 %, sorted by ROE" for one calendar period (CY2024 or
// CY2024Q3), over every XBRL filer or a W list. Raw metrics merge synonym concepts per company (the row says which
// concept each value came from), derived ones are ratios of them; a company without a fact is left out of that
// condition and counted as missing, never read as zero. Matches become a W list.
//   XSCR [CY2024|CY2024Q3] [@<W list>|<tickers…>]
// The conditions, sort and limit are edited on the panel and remembered (pbb.xscr).
import "./xscr.css";
import { api, qs } from "../api";
import { register } from "../command";
import { big, date, num, t } from "../format";
import type { MenuItem } from "../menus";
import { actBtn, head, kvStrip, menuAct, numberKeys, pageTabs, redBar } from "../screen";
import { load, save } from "../state";
import type { View } from "../types";
import { csvSafe, parseValue, parseValueEx } from "../xscrvalue";
import { downloadCsv, el, emptyState, fill, loading, showError, sourceBadge, table, tableExport, toast, type Col } from "../ui";
import { createWatchList, mainListName, resolveListId, watchListTickers } from "./launchpad";

// ---------------------------------------------------------------- catalogue (worker)

interface MetricDef { key: string; type: "raw" | "derived"; pt: string; en: string; unit?: string; kind?: string; taxonomy?: string;
                      concepts?: string[]; formula?: string; inputs?: string[]; prior?: string[]; fmt: string }
interface Catalogue { metrics: MetricDef[]; ops: string[]; custom: { syntax: string; concept_pattern: string; units: string[]; max: number };
                      max_conditions: number; max_tickers: number; max_limit: number; default_limit: number; caveats: Bilingual[] }
interface Bilingual { pt: string; en: string }

let catalogue: Promise<Catalogue> | null = null;
const getCatalogue = () => (catalogue ??= api<Catalogue>("/api/xscr/concepts").catch((e) => { catalogue = null; throw e; }));

// ---------------------------------------------------------------- state and tails

interface Cond { metric: string; op: string; text: string }
interface Saved { conds: Cond[]; sort: string; dir: "asc" | "desc"; limit: number }
const DEFAULT_SAVED: Saved = { conds: [{ metric: "revenue", op: ">", text: "10B" }, { metric: "net_margin", op: ">", text: "20%" }],
                               sort: "roe", dir: "desc", limit: 100 };
const PERIOD = /^CY\d{4}(Q[1-4])?$/;
const TICKER = /^[A-Z0-9][A-Z0-9.\-]{0,11}$/;
const CONCEPT = /^[A-Za-z][A-Za-z0-9]{1,150}$/;

/** Last calendar year from April on (most 10-Ks are in by then), else the year before. */
const defaultPeriod = () => { const d = new Date(); return `CY${d.getFullYear() - (d.getMonth() >= 3 ? 1 : 2)}`; };

interface Parsed { period: string; list: string | null; tickers: string[] }
function parseTails(tails: string[]): Parsed {
  const tk = tails.map((x) => x.toUpperCase());
  const at = tk.find((x) => x.startsWith("@"));
  return { period: tk.find((x) => PERIOD.test(x)) ?? defaultPeriod(), list: at ? at.slice(1) : null,
           tickers: at ? [] : tk.filter((x) => !PERIOD.test(x) && TICKER.test(x)) };
}
const toTails = (p: Parsed) => [p.period, ...(p.list != null ? [`@${p.list}`] : p.tickers)];

function wLists(): string[] {
  const named = Object.keys(load<Record<string, string[]>>("pbb.lists", {}));
  return [mainListName(), ...named.filter((n) => n !== mainListName())];
}

// ---------------------------------------------------------------- formatting

interface Val { v: number; concept: string | null; end: string | null; accn: string | null; url: string | null;
                inputs?: Record<string, { v: number; concept: string | null; end: string | null; accn: string | null }> }
interface Row { cik: number; ticker: string | null; name: string | null; metrics: Record<string, Val | null> }
interface Lbl { pt: string; en: string; fmt: string }

function fmtV(v: number | null | undefined, fmt: string): string {
  if (v == null) return "—";
  switch (fmt) {
    case "pct": return `${num(v * 100, 1)}%`;
    case "x": return `${num(v, 2)}×`;
    case "usd2": return `$${num(v, 2)}`;
    case "usd": return `$${big(v, 2)}`;
    case "count": return big(v, 2);
    default: return num(v, 2);
  }
}

function valTip(k: string, x: Val): string {
  const lines = [x.concept ? `${x.concept}` : "", x.end ? `${t("fim", "end")} ${x.end}` : "", x.accn ? `accn ${x.accn}` : ""];
  if (x.inputs) {
    for (const [ik, iv] of Object.entries(x.inputs)) lines.push(`${ik} = ${num(iv.v, 2)} (${iv.concept ?? ""} ${iv.end ?? ""})`);
  }
  return `${k}\n${lines.filter(Boolean).join("\n")}`;
}

const label = (cat: Catalogue, k: string): Bilingual => {
  const m = cat.metrics.find((x) => x.key === k);
  return m ? { pt: m.pt, en: m.en } : { pt: k, en: k };
};
const customKey = (concept: string) => `gaap:${concept}`;

// ---------------------------------------------------------------- actions

function saveAsList(v: View, tickers: string[], shown: number, matched: number) {
  if (!tickers.length) { toast(t("Nenhuma empresa com ticker atende às condições.", "No company with a ticker meets the conditions.")); return; }
  const note = t(`Só as ${shown} linhas mostradas (de ${matched} que atendem) entram, e ${shown - tickers.length} sem ticker ficam de fora.`,
                 `Only the ${shown} rows shown (of ${matched} matching) are saved, and ${shown - tickers.length} without a ticker are left out.`);
  const raw = prompt(t(`Nome da nova lista do W (${tickers.length} ativos). ${note}`, `Name of the new W list (${tickers.length} securities). ${note}`),
                     `XSCR${new Date().toISOString().slice(5, 10).replace("-", "")}`);
  if (raw == null) return;
  const { id: name, error } = createWatchList(raw, tickers);
  if (!name) { toast(`${error ?? ""} — ${t("escolha outro nome.", "pick another name.")}`); return; }
  const n = watchListTickers(name).length;
  toast(t(`Lista ${name} criada no W com ${n} ativo(s).`, `List ${name} created in W with ${n} security(ies).`));
  if (v.newTab) v.newTab({ fn: "W", tails: [`@${name}`] }, name);
  else v.run(`W @${name}`);
}

// ---------------------------------------------------------------- pages

function resultsPage(v: View, d: any): HTMLElement {
  const rows = d.rows as Row[];
  const lbl = d.metrics as Record<string, Lbl>;
  const keys = Object.keys(lbl);
  if (!rows.length) {
    return el("div", { class: "xscr-page" }, el("div", { class: "note" },
      d.counts.universe ? t("Nenhuma empresa atende às condições.", "No company meets the conditions.")
        : t("Sem dados: nenhum frame encontrado para este período.", "No data: no frame found for this period.")));
  }
  const cols: Col<Row>[] = [
    { key: "ticker", label: "Ticker", width: "70px", fmt: (x, r) => x ?? el("span", { class: "xscr-na", title: `CIK ${r.cik}` }, "—") },
    { key: "name", label: t("Empresa", "Company"), fmt: (x) => el("span", { class: "xscr-name" }, x ?? "") },
    ...keys.map((k): Col<Row> => ({
      key: `m_${k}`, label: t(lbl[k].pt, lbl[k].en), num: true, width: "104px", raw: (r) => r.metrics[k]?.v ?? null,
      headTitle: k === d.sort ? t("Coluna de ordenação", "Sort column") : k,
      cls: () => (k === d.sort ? "xscr-sorted" : ""),
      fmt: (_x, r) => { const x = r.metrics[k]; return x ? el("span", { title: valTip(k, x) }, fmtV(x.v, lbl[k].fmt)) : "—"; },
    })),
    { key: "src", label: t("Origem (conceito)", "Source (concept)"), width: "190px",
      raw: (r) => keys.map((k) => r.metrics[k]?.concept).find(Boolean) ?? "",
      fmt: (_x, r) => {
        const x = keys.map((k) => r.metrics[k]).find((m) => m?.concept);
        return x?.concept ? el("span", { class: "xscr-concept", title: keys.filter((k) => r.metrics[k]?.concept).map((k) => `${k}: ${r.metrics[k]!.concept}`).join("\n") }, x.concept) : "—";
      } },
    { key: "end", label: t("Fim do período", "Period end"), width: "92px",
      raw: (r) => keys.map((k) => r.metrics[k]?.end).find(Boolean) ?? "",
      headTitle: t("Data final real do fato (ano fiscal ≠ civil)", "Actual end date of the fact (fiscal ≠ calendar year)"),
      fmt: (_x, r) => { const e = keys.map((k) => r.metrics[k]?.end).find(Boolean); return e ? date(e) : "—"; } },
    { key: "link", label: "SEC", width: "44px", raw: () => null,
      fmt: (_x, r) => {
        const x = keys.map((k) => r.metrics[k]).find((m) => m?.url);
        return x?.url ? el("a", { href: x.url, target: "_blank", rel: "noopener noreferrer", title: `accn ${x.accn}` }, "↗") : "—";
      } },
  ];
  const tb = table(rows, cols, { sortable: true, numbered: true, fit: true, sec: (r) => (r.ticker ? `${r.ticker}.US` : null),
                        onRow: (r) => { if (r.ticker) (v.newTab ? v.newTab({ fn: "CHART", security: `${r.ticker}.US`, tails: [] }) : v.run(`${r.ticker}.US CHART`)); } });
  return el("div", { class: "xscr-page" }, tb);
}

function missingPage(d: any, cat: Catalogue): HTMLElement {
  const miss = d.counts.missing as Record<string, number>;
  const inv = d.counts.invalid as Record<string, number>;
  const mis = d.counts.misaligned as Record<string, number>;
  return el("div", { class: "xscr-defs" },
    el("div", { class: "xscr-dh" }, t("Faltantes por métrica (fora da condição, nunca zero)", "Missing per metric (left out of the condition, never zero)")),
    ...Object.keys(miss).map((k) => el("p", {}, el("b", {}, `${t(label(cat, k).pt, label(cat, k).en)} `), el("code", {}, k),
      ` — ${miss[k]} ${t("sem o dado", "without the fact")} · ${inv[k] ?? 0} ${t("inválido (denominador ≤ 0, base ≤ 0, capex < 0)", "invalid (denominator ≤ 0, base ≤ 0, capex < 0)")} · `,
      `${mis[k] ?? 0} ${t("datas/conceitos incompatíveis (> 45 dias entre insumos, ou conceito diferente entre os anos)", "misaligned (inputs > 45 days apart, or a different concept across years)")}`)),
    el("div", { class: "xscr-dh" }, t("Frames consultados", "Frames queried")),
    el("table", { class: "xscr-ft" }, el("tbody", {}, ...(d.frames as any[]).map((f) => el("tr", { class: f.status !== "ok" ? "xscr-bad" : "" },
      el("td", {}, f.concept), el("td", {}, f.period), el("td", {}, f.unit),
      el("td", {}, f.status === "ok" ? `${f.rows} ${t("empresas", "companies")}` : f.status === "none" ? t("sem frame (404)", "no frame (404)") : t("erro (rede/resposta)", "error (network/response)")),
      el("td", {}, f.cache === "hit" ? t("cache", "cache") : f.cache === "stale" ? t("cache vencido", "stale cache") : f.cache ? t("baixado", "downloaded") : ""))))));
}

function methodPage(d: any, cat: Catalogue): HTMLElement {
  const raw = cat.metrics.filter((m) => m.type === "raw");
  const der = cat.metrics.filter((m) => m.type === "derived");
  return el("div", { class: "xscr-defs" },
    el("div", { class: "xscr-dh" }, t("Como funciona", "How it works")),
    el("p", {}, t("Fonte: frames XBRL da SEC (data.sec.gov/api/xbrl/frames): um fato por empresa, por conceito e período. CY2024 = ano civil (duração), CY2024Q3 = trimestre civil, e os conceitos de balanço usam o instante no fim do período (CY2024Q4I, CY2024Q3I). Unidades: dólares inteiros, razões como decimais (20% = 0,2), LPA em US$/ação.",
                  "Source: SEC XBRL frames (data.sec.gov/api/xbrl/frames): one fact per company, concept and period. CY2024 = calendar-year duration, CY2024Q3 = calendar quarter, and balance-sheet concepts use the instant at the period end (CY2024Q4I, CY2024Q3I). Units: whole dollars, ratios as decimals (20% = 0.2), EPS in USD per share.")),
    el("div", { class: "xscr-dh" }, t("Premissas e limitações", "Assumptions and limitations")),
    ...cat.caveats.map((c) => el("p", {}, t(c.pt, c.en))),
    ...((d.notes ?? []) as Bilingual[]).map((c) => el("p", { class: "xscr-note" }, t(c.pt, c.en))),
    el("div", { class: "xscr-dh" }, t("Métricas brutas (conceitos em ordem de prioridade)", "Raw metrics (concepts in priority order)")),
    ...raw.map((m) => el("p", {}, el("b", {}, `${t(m.pt, m.en)} `), el("code", {}, m.key),
      ` — ${(m.concepts ?? []).join(" › ")} · ${m.unit} · ${m.kind === "instant" ? t("instante", "instant") : t("duração", "duration")}${m.taxonomy === "dei" ? " · dei" : ""}`)),
    el("div", { class: "xscr-dh" }, t("Métricas derivadas", "Derived metrics")),
    ...der.map((m) => el("p", {}, el("b", {}, `${t(m.pt, m.en)} `), el("code", {}, m.key), ` = ${m.formula}`)),
    el("p", {}, t(`Conceito livre: ${cat.custom.syntax} (ex.: gaap:Goodwill:USD:i, até ${cat.custom.max} por consulta).`,
                  `Free concept: ${cat.custom.syntax} (e.g. gaap:Goodwill:USD:i, up to ${cat.custom.max} per query).`)),
    el("div", { class: "xscr-dh" }, t("Dados", "Data")),
    el("p", {}, `${d.source}. ${t("Calculado em", "Computed at")} ${d.ingested_at}.`));
}

// ---------------------------------------------------------------- function

register({
  name: "XSCR",
  title: ["Screen fundamentalista EUA (XBRL)", "US fundamentals screen (XBRL)"],
  aliases: ["FRAMES", "XBRLSCREEN"],
  tails: ["@"],
  usage: "XSCR [CY2024|CY2024Q3] [@<lista W>|<tickers…>]",
  examples: ["XSCR", "XSCR CY2024", "XSCR CY2024Q3 @PRINCIPAL", "XSCR CY2023 AAPL MSFT NVDA"],
  help: [
    "Screen transversal das empresas dos EUA nos frames XBRL da SEC: 'receita > US$ 10 bi e margem líquida > 20%, ordenado por ROE' para um ano civil (CY2024) ou trimestre (CY2024Q3). "
    + "Métricas brutas (receita, lucro líquido, ativo, PL, dívida, caixa operacional, capex, LPA, ações) fundem conceitos sinônimos por empresa em ordem de prioridade e a linha diz de qual conceito veio cada valor; "
    + "as derivadas (margens, ROE, ROA, dívida/PL, FCF, crescimento a/a) são razões delas. Valores: B/M/K/T e % são aceitos (10B, 500M, 20%). Empresa sem o dado fica fora da condição e é contada em 'sem dado' — nunca vira zero; razão com denominador ausente, zero ou negativo é nula e vai para o fim da ordenação. "
    + "Ano fiscal ≠ civil: cada linha mostra a data final real do fato e o link do documento na SEC. Universo: todas as empresas XBRL ou uma lista W (só os tickers com CIK na SEC). Requer SEC_USER_AGENT em SOURCES. 'Salvar como lista W' cria uma lista com as empresas encontradas.",
    "Cross-sectional screen of US companies on SEC XBRL frames: 'revenue > $10 B and net margin > 20%, sorted by ROE' for a calendar year (CY2024) or quarter (CY2024Q3). "
    + "Raw metrics (revenue, net income, assets, equity, debt, operating cash flow, capex, EPS, shares) merge synonym concepts per company in a stated priority and every row says which concept each value came from; "
    + "derived ones (margins, ROE, ROA, debt/equity, FCF, YoY growth) are ratios of them. Values accept B/M/K/T and % (10B, 500M, 20%). A company without the fact is left out of the condition and counted as missing — never read as zero; a ratio with a missing, zero or negative denominator is null and sorts last. "
    + "Fiscal year ≠ calendar year: each row shows the fact's real end date and the filing's link at the SEC. Universe: every XBRL filer or a W list (only tickers with a SEC CIK). Needs SEC_USER_AGENT in SOURCES. 'Save as W list' creates a list of the companies found.",
  ],
  async render(v) {
    const p = parseTails(v.ctx.tails);
    const go = (q: Partial<Parsed>) => v.retail(toTails({ ...p, ...q }));
    if (p.list != null && !resolveListId(p.list)) {
      return emptyState(v, `Lista @${p.list} não existe no W — crie-a no W ou escolha outro universo.`,
        `List @${p.list} does not exist in W — create it in W or pick another universe.`, ["W", "XSCR"]);
    }
    const listTickers = p.list != null ? watchListTickers(p.list) : [];
    if (p.list != null && !listTickers.length) {
      return emptyState(v, `Lista @${p.list} vazia.`, `List @${p.list} is empty.`, [`W @${p.list}`, "XSCR"]);
    }
    // The toolbar and the results frame are drawn at once; the filter rail needs the metric catalogue (kept from the
    // last visit in pbb.xscr.cat, refreshed in the background), and Run / Refresh wait for it.
    const st: Saved = { ...DEFAULT_SAVED, ...load<Partial<Saved>>("pbb.xscr", {}) };
    st.conds = (st.conds ?? []).map((c) => ({ ...c }));
    let refreshNow = false;
    let lastData: any = null;
    const persist = () => save("pbb.xscr", st);
    let paint: () => Promise<void> = async () => {}; // the screen, once the catalogue is in

    const uniTitle = p.list != null ? `@${p.list}` : p.tickers.length ? p.tickers.slice(0, 4).join(" ") + (p.tickers.length > 4 ? "…" : "") : t("todas (XBRL)", "all (XBRL)");
    const periods = (): MenuItem[] => {
      const now = new Date();
      const y = now.getFullYear();
      const out: MenuItem[] = [];
      // only periods that have ended: a future frame does not exist
      for (let yy = y - 1; yy >= y - 7; yy--) out.push({ label: `CY${yy} — ${t("ano", "year")} ${yy}`, head: yy === y - 1 ? t("Anos", "Years") : undefined, checked: p.period === `CY${yy}`, run: () => go({ period: `CY${yy}` }) });
      let first = true;
      for (let yy = y; yy >= y - 2; yy--) for (let q = 4; q >= 1; q--) {
        if (new Date(yy, q * 3, 0) >= now) continue;
        out.push({ label: `CY${yy}Q${q}`, head: first ? t("Trimestres (recentes: universo incompleto)", "Quarters (recent: incomplete universe)") : undefined, sep: first,
                   checked: p.period === `CY${yy}Q${q}`, run: () => go({ period: `CY${yy}Q${q}` }) });
        first = false;
      }
      return out;
    };
    const uniItems = (): MenuItem[] => [
      { label: t("Todas as empresas XBRL", "All XBRL companies"), head: t("Universo", "Universe"), checked: p.list == null && !p.tickers.length, run: () => go({ list: null, tickers: [] }) },
      ...wLists().map((n, i): MenuItem => ({ label: `@${n}`, sep: i === 0, head: i === 0 ? t("Listas do W", "W lists") : undefined,
                                             checked: p.list != null && resolveListId(p.list) === resolveListId(n), run: () => go({ list: n, tickers: [] }) })),
    ];
    const matchedTickers = () => ((lastData?.rows ?? []) as Row[]).map((r) => r.ticker).filter((x): x is string => !!x);
    const bPer = menuAct(95, t("Período", "Period"), periods);
    const bUni = menuAct(96, t("Universo", "Universe"), uniItems);
    const bList = actBtn(97, t("Salvar como lista W", "Save as W list"), () => saveAsList(v, matchedTickers(), (lastData?.rows ?? []).length, lastData?.counts?.matched ?? 0),
      { title: t("Salva só as linhas mostradas (limite) que têm ticker", "Saves only the rows shown (limit) that have a ticker") });
    const bCsv = actBtn(98, "CSV", () => { if (lastData) downloadCsv(exportData(lastData)); });
    const bRef = actBtn(99, t("Atualizar", "Refresh"), () => { refreshNow = true; void paint(); },
      { title: t("Baixa os frames de novo da SEC, ignorando o cache", "Downloads the frames again from the SEC, skipping the cache") });
    const right = el("span", {}, t(`Screen XBRL — ${p.period} — ${uniTitle}`, `XBRL screen — ${p.period} — ${uniTitle}`));

    // ---- results side: header (count + refresh), summary strip, results, bottom bar (count + export)
    const countEl = el("span", { class: "cap" }, "");
    const refreshIcon = el("button", { class: "ibtn", title: t("Baixa os frames de novo da SEC, ignorando o cache", "Downloads the frames again from the SEC, skipping the cache"),
                                       "aria-label": t("Atualizar", "Refresh"), onclick: () => { refreshNow = true; void paint(); } }, "↻");
    const root = el("div", { class: "scn" });
    const showRail = el("button", { class: "scn-link scn-show", onclick: () => root.classList.remove("min") }, t("Filtros", "Filters"));
    const strip = el("div", { class: "scn-strip xscr-strip" });
    const res = el("div", { class: "scn-res" });
    const pageEl = el("span", { class: "dim" }, "");
    const bar = el("div", { class: "scn-bar" }, pageEl, el("span", { class: "scn-sp" }), bCsv);
    const railWait = el("aside", { class: "scn-rail" },
      el("div", { class: "scn-rh" }, el("span", { class: "cap" }, t("Filtros", "Filters"))),
      el("div", { class: "skeleton", "aria-busy": "true" }, el("div"), el("div", { style: { width: "70%" } }), el("div", { style: { width: "50%" } })));
    root.append(railWait, el("div", { class: "scn-main" }, el("div", { class: "scn-mh" }, showRail, el("span", { class: "scn-sp" }), countEl, refreshIcon), strip, res, bar));
    v.body.replaceChildren(root);
    const vm = { ...v, body: res } as View;
    v.tool.replaceChildren(head(redBar({ acts: [bPer, bUni, bList, bRef], right: [right] })));
    numberKeys(v, (n) => {
      const b = ({ 95: bPer, 96: bUni, 97: bList, 98: bCsv, 99: bRef } as Record<number, HTMLElement>)[n];
      if (b) { b.click(); return true; }
      return false;
    });

    let cat: Catalogue;
    const savedCat = load<Catalogue | null>("pbb.xscr.cat", null);
    const freshCat = getCatalogue().then((c) => { save("pbb.xscr.cat", c); return c; });
    if (savedCat?.metrics?.length) {
      cat = savedCat;
      freshCat.catch(() => { /* the kept catalogue serves; the next visit tries again */ });
    } else {
      loading(vm, t("catálogo de métricas XBRL", "XBRL metric catalogue"));
      try {
        cat = await freshCat;
      } catch (e) {
        railWait.querySelector(".skeleton")?.remove();
        return showError(vm, e);
      }
    }
    if (v.signal.aborted) return;

    // ---- the filter rail (reference 12): header, "Add filter", the conditions as rows, options, Clear + Run
    const metricOptions = () => [
      el("optgroup", { label: t("Brutas", "Raw") }, ...cat.metrics.filter((m) => m.type === "raw").map((m) => el("option", { value: m.key }, `${t(m.pt, m.en)} (${m.key})`))),
      el("optgroup", { label: t("Derivadas", "Derived") }, ...cat.metrics.filter((m) => m.type === "derived").map((m) => el("option", { value: m.key }, `${t(m.pt, m.en)} (${m.key})`))),
      el("option", { value: "gaap:" }, t("Conceito us-gaap livre…", "Free us-gaap concept…")),
    ];
    const isCustom = (k: string) => k.startsWith("gaap:");
    const metricPick = (cur: string, onchange: (k: string) => void, withNone = false): HTMLElement => {
      const wrap = el("span", { class: "scn-mp" });
      const sel = el("select", { class: "field", title: t("Métrica", "Metric") }, ...(withNone ? [el("option", { value: "" }, "—")] : []), ...metricOptions()) as HTMLSelectElement;
      const custom = el("input", { class: "field xscr-concept-in", placeholder: t("Conceito (ex.: Goodwill)", "Concept (e.g. Goodwill)"), spellcheck: "false",
                                   title: t("Nome do conceito us-gaap (letras e dígitos); unidade USD, duração: sufixos :USD|USDps|shares|pure e :d|:i, ex. Goodwill:USD:i",
                                            "us-gaap concept name (letters and digits); suffixes :USD|USDps|shares|pure and :d|:i, e.g. Goodwill:USD:i") }) as HTMLInputElement;
      const known = cat.metrics.some((m) => m.key === cur);
      sel.value = cur === "" ? "" : known ? cur : "gaap:";
      custom.value = isCustom(cur) ? cur.slice(5) : "";
      custom.hidden = sel.value !== "gaap:";
      sel.onchange = () => { custom.hidden = sel.value !== "gaap:"; if (sel.value !== "gaap:") onchange(sel.value); else if (custom.value) onchange(customKey(custom.value.trim())); };
      custom.onchange = () => onchange(custom.value.trim() ? customKey(custom.value.trim()) : "gaap:");
      wrap.append(sel, custom);
      return wrap;
    };
    const condsHost = el("div", { class: "scn-fl" });
    const addSel = el("select", { class: "field scn-add", title: t("Adicionar filtro", "Add filter") },
      el("option", { value: "" }, `+ ${t("Adicionar filtro", "Add filter")}`), ...metricOptions()) as HTMLSelectElement;
    const valueOk = (k: string) => (k === "" ? true : isCustom(k) ? CONCEPT.test(k.slice(5).split(":")[0]) : cat.metrics.some((m) => m.key === k));
    const renderConds = () => {
      addSel.disabled = st.conds.length >= cat.max_conditions;
      addSel.value = "";
      condsHost.replaceChildren(...(st.conds.length ? st.conds.map((c, i) => {
        const hintOf = (x: string) => { const r = parseValueEx(x); return r.value == null ? t(r.error!.pt, r.error!.en) : `= ${r.value}`; };
        const hint = el("span", { class: `scn-hint${parseValue(c.text) == null ? " bad" : ""}` }, hintOf(c.text));
        const text = el("input", { class: `field xscr-val${parseValue(c.text) == null ? " bad" : ""}`, value: c.text, spellcheck: "false",
          title: t("Número com B/M/K/T ou %: 10B, 500M, 20% (razões como decimal: 20% = 0,2); vírgula decimal aceita (0,2); «1,234» é ambíguo e recusado", "Number with B/M/K/T or %: 10B, 500M, 20% (ratios as decimals: 20% = 0.2); a decimal comma works (0,2); «1,234» is ambiguous and refused"),
          oninput: () => { c.text = text.value; hint.textContent = hintOf(c.text); const bad = parseValue(c.text) == null; text.classList.toggle("bad", bad); hint.classList.toggle("bad", bad); } }) as HTMLInputElement;
        const op = el("select", { class: "field xscr-op", onchange: () => { c.op = op.value; } }, ...cat.ops.map((o) => el("option", { value: o, selected: o === c.op }, o))) as HTMLSelectElement;
        return el("div", { class: "scn-f" },
          el("div", { class: "scn-fh" }, el("span", { class: "cap" }, `C${i + 1}`), hint,
            el("button", { class: "ibtn sm", title: t("Remover filtro", "Remove filter"), "aria-label": t("Remover filtro", "Remove filter"),
                           onclick: () => { st.conds.splice(i, 1); renderConds(); } }, "✕")),
          metricPick(c.metric, (k) => { c.metric = k; }),
          el("div", { class: "scn-f2" }, op, text));
      }) : [el("div", { class: "scn-none" }, t("Escolha um filtro acima.", "Select a filter above."))]));
    };
    addSel.onchange = () => {
      const k = addSel.value;
      if (!k || st.conds.length >= cat.max_conditions) { addSel.value = ""; return; }
      const m = cat.metrics.find((x) => x.key === k);
      st.conds.push({ metric: k, op: ">", text: m?.fmt === "usd" ? "1B" : "0" });
      renderConds();
    };
    renderConds();
    const sortPick = metricPick(st.sort, (k) => { st.sort = k; });
    const dirSel = el("select", { class: "field", onchange: () => { st.dir = dirSel.value as "asc" | "desc"; } },
      el("option", { value: "desc", selected: st.dir === "desc" }, t("maior → menor", "high → low")),
      el("option", { value: "asc", selected: st.dir === "asc" }, t("menor → maior", "low → high"))) as HTMLSelectElement;
    dirSel.value = st.dir === "asc" ? "asc" : "desc";
    const limitIn = el("input", { class: "field xscr-num", type: "number", min: 1, max: cat.max_limit, value: String(st.limit),
                                  onchange: () => { st.limit = Math.max(1, Math.min(cat.max_limit, Number(limitIn.value) || cat.default_limit)); } }) as HTMLInputElement;
    const runBtn = el("button", { class: "btn primary", onclick: () => { persist(); void paint(); } }, t("Rodar", "Run"));
    const clearBtn = el("button", { class: "btn", onclick: () => { st.conds = []; renderConds(); },
                                    title: t("Remove todos os filtros (a ordenação e o limite ficam)", "Removes every filter (sort and limit stay)") }, t("Limpar", "Clear"));
    const rail = el("aside", { class: "scn-rail" },
      el("div", { class: "scn-rh" }, el("span", { class: "cap" }, t("Filtros", "Filters")),
        el("button", { class: "scn-link", onclick: () => root.classList.add("min") }, t("Ocultar", "Hide"))),
      addSel, condsHost,
      el("div", { class: "scn-opts" },
        el("div", { class: "scn-opt" }, el("span", { class: "cap" }, t("Ordenar por", "Sort by")), sortPick, dirSel),
        el("div", { class: "scn-opt" }, el("span", { class: "cap" }, t("Limite", "Limit")), limitIn)),
      el("div", { class: "scn-act" }, clearBtn, runBtn));
    rail.addEventListener("keydown", (e) => { if ((e as KeyboardEvent).key === "Enter" && (e.target as HTMLElement).tagName === "INPUT") { persist(); void paint(); } });

    railWait.replaceWith(rail);

    function exportData(d: any) {
      const lbl = d.metrics as Record<string, Lbl>;
      const keys = Object.keys(lbl);
      const rows = d.rows as Row[];
      const txt = (f: (r: Row) => string | null | undefined) => (r: Row) => csvSafe(f(r) ?? "") as string;
      return tableExport(`xscr_${d.period}`, rows, [
        { key: "ticker", label: "ticker", raw: txt((r) => r.ticker) }, { key: "cik", label: "cik" }, { key: "name", label: "name", raw: txt((r) => r.name) },
        ...keys.flatMap((k): Col<Row>[] => [
          { key: `v_${k}`, label: k, raw: (r) => r.metrics[k]?.v ?? null },
          { key: `c_${k}`, label: `${k}_concept`, raw: txt((r) => r.metrics[k]?.concept) },
          { key: `e_${k}`, label: `${k}_end`, raw: txt((r) => r.metrics[k]?.end) },
          { key: `a_${k}`, label: `${k}_accn`, raw: txt((r) => r.metrics[k]?.accn) },
        ]),
      ]);
    }

    // ---- the screen
    paint = async () => {
      const refresh = refreshNow;
      refreshNow = false;
      const bad = st.conds.findIndex((c) => parseValue(c.text) == null || !valueOk(c.metric) || c.metric === "gaap:");
      if (bad >= 0) { toast(t(`Condição C${bad + 1} incompleta ou inválida.`, `Condition C${bad + 1} is incomplete or invalid.`)); return; }
      if (!valueOk(st.sort) || st.sort === "gaap:") { toast(t("Ordenação inválida.", "Invalid sort.")); return; }
      loading(vm, t("frames XBRL da SEC (primeira vez pode levar alguns segundos)", "SEC XBRL frames (the first time can take a few seconds)"));
      try {
        const tickers = p.list != null ? listTickers : p.tickers;
        const q = qs({ period: p.period, where: st.conds.map((c) => `${c.metric}${c.op}${parseValue(c.text)}`).join(";"), sort: st.sort || undefined,
                       dir: st.dir, limit: st.limit, tickers: tickers.length ? tickers.join(",") : undefined, refresh: refresh ? 1 : undefined });
        const d = await api(`/api/xscr?${q}`, { signal: v.signal, timeoutMs: 300_000 });
        if (v.signal.aborted) return;
        lastData = d;
        const c = d.counts;
        const missing = Object.entries(c.missing as Record<string, number>).filter(([, n]) => n > 0);
        const add = (a: Record<string, number>, b: Record<string, number>) => Object.fromEntries(Object.keys(a).map((k) => [k, a[k] + (b[k] ?? 0)]));
        const bad = Object.entries(add(c.invalid, c.misaligned)).filter(([, n]) => n > 0);
        fill(strip, kvStrip([
          [t("Período", "Period"), d.period + (d.prior_period ? ` (${t("vs", "vs")} ${d.prior_period})` : "")],
          [t("Universo", "Universe"), `${c.universe}${d.universe.kind === "tickers" ? t(" (lista)", " (list)") : ""}${d.universe.probably_partial ? t(" — provavelmente incompleto", " — probably incomplete") : ""}`,
           d.universe.probably_partial ? "scr-down" : ""],
          [t("Atendem", "Match"), String(c.matched), c.matched ? "scr-up" : ""],
          [t("Mostradas", "Shown"), String(c.returned)],
          missing.length ? [t("Sem dado", "Missing"), missing.map(([k, n]) => `${k} ${n}`).join(" · "), "scr-down"] : null,
          bad.length ? [t("Inválido / datas", "Invalid / dates"), bad.map(([k, n]) => `${k} ${n}`).join(" · "), "scr-down"] : null,
          d.universe.unresolved.length ? [t("Sem CIK", "No CIK"), d.universe.unresolved.slice(0, 6).join(" "), "scr-down"] : null,
        ], t("Fiscal ≠ civil: veja a data final de cada linha", "Fiscal ≠ calendar: see each row's end date")),
          d.notes.length ? el("div", { class: "xscr-notes" }, ...(d.notes as Bilingual[]).map((n) => el("span", {}, t(n.pt, n.en)))) : null);
        bList.disabled = !matchedTickers().length;
        const tabs = pageTabs(v, [
          { label: t("Resultados", "Results"), build: () => resultsPage(v, d) },
          { label: t("Faltantes e frames", "Missing & frames"), build: () => missingPage(d, cat) },
          { label: t("Método e limitações", "Method & limitations"), build: () => methodPage(d, cat) },
        ], { key: "xscr" });
        fill(res, tabs.el);
        countEl.textContent = `${c.matched} ${t("RESULTADOS", "RESULTS")}`;
        pageEl.textContent = c.returned ? `1-${c.returned} ${t("de", "of")} ${c.matched}` : "";
        v.setExport(() => exportData(d));
        v.status({
          source: d.source,
          base: t(`${c.matched} atendem de ${c.universe} · ${d.period}`, `${c.matched} match of ${c.universe} · ${d.period}`),
          event: d.rows[0]?.metrics?.[Object.keys(d.metrics)[0]]?.end ?? undefined,
          ingested: d.ingested_at,
          ...sourceBadge(d.source, d.ingested_at, 24 * 60, d.stale),
        });
      } catch (e) {
        showError(vm, e);
        countEl.textContent = "";
        pageEl.textContent = "";
      }
    };
    await paint();
  },
});

