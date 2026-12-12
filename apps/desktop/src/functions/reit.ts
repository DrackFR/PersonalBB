// REITP <TICKER> — the real-estate profile of one security: a Brazilian FII (fiireit.py, with the AI facts of its
// management report from fiidocs.py) or a US REIT (reitus.py), on the same metric contract. Also the body of the FII
// screen's REIT tab: renderReitProfile touches only body, subtitle, status and export, never the tool row.
//   GET /api/fiireit/<SYM> · GET /api/fiireit/universe · GET /api/reitus/<SYM> · GET /api/reitus/universe
//   GET /api/fiidocs/<SYM> · POST /api/fiidocs/<SYM>/read (on a click only)
import "./reit.css";
import { api, ApiError, post, qs } from "../api";
import { register } from "../command";
import { bilingual, date, dateTime, num, t } from "../format";
import type { ExportData, View } from "../types";
import { el, emptyState, fill, loading, showError, table, type Col } from "../ui";
import { kpiTile, ownHead } from "./ownkit";
import { C1, C2, groupedBars } from "./reit-charts";
import { ffoBars, formatMetric, isApprox, marketOf, medians, methodTip, metricLabel, MORTGAGE, OPERATIONS, PEER_KEYS, peerRows,
  pendingText, percentiles, quarterLabel, readBlock, shouldContinue, VALUATION, type Method, type Row } from "./reit-core";

const BASIS: Record<string, [string, string]> = {
  segment: ["classe pelo segmento", "class from the segment"], assets: ["classe pela carteira do fundo", "class from the fund's holdings"],
  type: ["classe pelo tipo do fundo", "class from the fund type"],
};
/** The XBRL inputs of a US REIT, in statement order. */
const INPUTS: [string, string, string, "money" | "shares" | "dps"][] = [
  ["net_income", "Lucro líquido 12m", "Net income 12m", "money"], ["da", "Depreciação e amortização", "Depreciation and amortisation", "money"],
  ["gains", "Ganho na venda de imóveis", "Gain on property sales", "money"], ["impairment", "Impairment", "Impairment", "money"],
  ["ffo", "FFO 12m", "FFO 12m", "money"], ["rent", "Receita de aluguel 12m", "Rental revenue 12m", "money"],
  ["opex", "Despesas operacionais dos imóveis", "Property operating expenses", "money"], ["noi", "NOI 12m", "NOI 12m", "money"],
  ["equity", "Patrimônio líquido", "Equity", "money"], ["assets", "Ativo total", "Total assets", "money"], ["cash", "Caixa", "Cash", "money"],
  ["debt", "Dívida", "Debt", "money"], ["diluted_shares", "Ações diluídas", "Diluted shares", "shares"], ["dps", "Dividendo/ação 12m", "Dividend/share 12m", "dps"],
];

interface Src { url: string | null; title: string | null; date: string | null }
interface Docs {
  documents: { url: string | null; date: string | null; title: string | null; kind: string | null; read: boolean; at?: string | null }[];
  kpis: { label: string; scope: string | null; value: number; unit: string | null; period: string | null; quote: string; source: Src }[];
  guidance: { metric: string; period: string | null; low: number | null; high: number | null; unit: string | null; status: string; quote: string; source: Src }[];
  events: { what: string; where: string | null; when: string | null; quote: string; source: Src }[];
  takeaways: { text: string; quote: string; source: Src }[];
  readings: number; ai: { state: string; reason?: string; error?: string; at?: string | null };
  note: string | [string, string] | null; source?: string; fixture?: boolean;
}

/** Funds whose report this window is reading (the POST outlives the view). */
const reading = new Set<string>();

const sect = (title: string) => el("div", { class: "sect" }, title);
const note = (text: string, cls = "") => el("div", { class: `note ${cls}`.trim() }, text);
const link = (url: string | null | undefined, text: string) =>
  url && /^https?:\/\//i.test(url) ? el("a", { href: url, target: "_blank", rel: "noopener" }, `${text} ↗`) : el("span", {}, text);
const srcLink = (s: Src | null | undefined) => (s ? link(s.url, date(s.date)) : el("span", { class: "reit-m" }, "—"));
const badge = (text: string, cls = "", title?: string) => el("span", { class: `badge ${cls}`.trim(), title }, text);
const skeleton = () => el("div", { class: "skeleton", "aria-busy": "true" }, el("div"), el("div", { style: { width: "80%" } }), el("div", { style: { width: "60%" } }));
const amount = (x: number | null | undefined, unit: string | null | undefined) =>
  x == null ? "—" : `${num(x, Number.isInteger(x) ? 0 : 2)}${unit ? ` ${unit}` : ""}`;

/** A table of facts, each row followed by its quoted sentence, so no AI fact shows without it. */
function facts(head: string[], rows: { cells: (Node | string)[]; quote: string }[]): HTMLElement {
  return el("div", { class: "reit-scroll" }, el("table", { class: "grid" },
    el("thead", {}, el("tr", {}, ...head.map((h) => el("th", {}, h)))),
    el("tbody", {}, ...rows.flatMap((r) => [el("tr", {}, ...r.cells.map((c) => el("td", {}, c))),
      el("tr", { class: "reit-qrow" }, el("td", { colspan: String(head.length) }, el("q", { class: "reit-q" }, r.quote)))]))));
}

export async function renderReitProfile(v: View, security: string): Promise<void> {
  const who = marketOf(security);
  if (!who) {
    return emptyState(v, "O perfil imobiliário cobre FIIs (ex.: HGLG11) e REITs dos EUA (ex.: PLD).",
      "The real estate profile covers Brazilian FIIs (e.g. HGLG11) and US REITs (e.g. PLD).", ["HGLG11 REITP", "PLD REITP", "REITBR", "REITUS"]);
  }
  const { market, symbol } = who;
  const sig = v.signal;
  v.subtitle(market === "br" ? t("Perfil imobiliário · FII", "Real estate profile · FII") : t("Perfil imobiliário · REIT dos EUA", "Real estate profile · US REIT"));
  loading(v, market === "br" ? "brapi · CVM" : "TradingView · SEC");
  let d: any;
  try {
    d = await api(`/api/${market === "br" ? "fiireit" : "reitus"}/${encodeURIComponent(symbol)}`, { signal: sig, timeoutMs: 300_000 });
  } catch (e) {
    if (e instanceof ApiError && e.status === 404) {
      const msg = bilingual(e.message);
      return emptyState(v, msg, msg, [market === "br" ? "REITBR UNIVERSO" : "REITUS UNIVERSO"]);
    }
    return showError(v, e);
  }
  const row: Row = market === "br" ? d.metrics : d;
  const method: Record<string, Method> | undefined = d.method;
  let all: Row[] = [];          // the whole class, for the medians and percentiles
  let progress = "";            // the US SEC loop
  let peerError = "";

  const head = el("div"), tiles = el("div"), history = el("div"), peers = el("div"), factsBox = el("div", { class: "reit-facts" }), foot = el("div");
  v.body.replaceChildren(el("div", { class: "reit" }, head, tiles, history, peers, factsBox, foot));

  // ------------------------------------------------------------------ head + tiles

  const stats = () => (all.length > 1 ? { med: medians(all, PEER_KEYS.concat("ffo_yield")), pct: percentiles(row, all, PEER_KEYS.concat("ffo_yield")) } : null);

  const tileRow = (keys: string[], s: ReturnType<typeof stats>) => el("div", { class: "kpis" }, keys.map((k) => {
    const value = formatMetric(k, row[k], market);
    const med = s?.med[k], p = s?.pct[k];
    const under = med != null ? `${t("classe", "class")} ${formatMetric(k, med, market)}${p != null ? ` · P${num(p, 0)}` : ""}` : null;
    return kpiTile(metricLabel(k, market), value, under, { calc: value != null && isApprox(method, k), title: methodTip(method, k), missing: value == null });
  }));

  const paintHead = () => {
    const cls = t(row.cls_label_pt ?? row.cls, row.cls_label ?? row.cls);
    fill(head,
      ownHead(symbol, row.name, [[t("Dados de", "Data as of"), row.as_of ? date(row.as_of) : null],
        market === "br" ? [t("Segmento", "Segment"), row.segment] : [t("Sub-indústria", "Sub-industry"), row.gics_sub],
        market === "br" ? [t("Tipo", "Type"), row.segment_type] : null]),
      el("div", { class: "reit-chips" }, badge(`${cls} · ${row.cls}`, "info"), row.gics ? badge(row.gics, "", "GICS") : null,
        row.cls_basis && BASIS[row.cls_basis] ? el("span", { class: "reit-m" }, t(...BASIS[row.cls_basis])) : null,
        d.fixture ? badge("FIXTURE", "fixture") : null,
        d.stale || row.periods?.stale ? badge(t("desatualizado", "stale"), "warn") : null,
        el("span", { class: "tb-spacer" }),
        el("button", { type: "button", class: "btn sm ghost", onclick: () => v.run(`${market === "br" ? "REITBR" : "REITUS"} UNIVERSO ${row.cls}`) }, t("Ver a classe ›", "See the class ›")),
        market === "br" ? el("button", { type: "button", class: "btn sm ghost", onclick: () => v.run(`${symbol} FII`) }, "FII ›") : null));
  };

  const paintTiles = () => {
    const s = stats();
    const p = row.periods;
    const periods = market === "br" && p ? [
      p.market ? `${t("mercado", "market")} ${date(p.market)}` : null,
      p.ttm ? `12m ${quarterLabel(p.ttm[0])}–${quarterLabel(p.ttm[1])} (${p.quarters ?? "?"} ${t("trimestres", "quarters")})` : null,
      p.balance ? `${t("informe mensal", "monthly report")} ${p.balance}` : null,
    ].filter(Boolean).join(" · ") : "";
    const inBy: string[] = Array.isArray(p?.quality) ? p.quality : p?.quality ? [String(p.quality)] : [];
    fill(tiles,
      sect(t("Avaliação", "Valuation")), tileRow(VALUATION, s),
      periods ? el("div", { class: "reit-foot" }, periods) : null,
      sect(t("Operação", "Operations")),
      market === "br" ? tileRow(OPERATIONS, s)
        : note(t("Vacância, inadimplência, área, aluguel por m², concentração e número de ativos não são publicados na XBRL da SEC.",
          "Vacancy, delinquency, area, rent per m², concentration and number of assets are not published in SEC XBRL.")),
      row.cls === "MTG" && market === "br" ? sect(t("Carteira de crédito", "Mortgage portfolio")) : null,
      row.cls === "MTG" && market === "br" ? tileRow(MORTGAGE, s) : null,
      ...inBy.map((x) => note(bilingual(x), "warn")),
      market === "us" && d.sec_error ? note(bilingual(d.sec_error), "warn") : null);
  };

  // ------------------------------------------------------------------ FFO history (FII) / XBRL inputs (US)

  const paintHistory = () => {
    if (market === "br") {
      const bars = ffoBars(d.ffo_history);
      if (!bars.length) {
        return fill(history, sect(t("FFO por trimestre", "Quarterly FFO")),
          note(t("Nenhum informe trimestral da CVM com resultado para este fundo.", "No CVM quarterly report with results for this fund.")));
      }
      const money = (x: number) => `R$ ${num(x, 2)}`;
      const chart = groupedBars(t("FFO e rendimento por cota, por trimestre", "FFO and distribution per unit, by quarter"), bars.map((b) => b.label),
        [{ name: t("FFO/cota", "FFO/unit"), values: bars.map((b) => b.ffo), color: C1 },
         { name: t("Rendimento/cota", "Distribution/unit"), values: bars.map((b) => b.dist), color: C2 }], money);
      const per = (key: string, label: string): Col<any> => ({ key, label, num: true, fmt: (x) => formatMetric("dist_ps_ttm", x, "br") });
      const cash = (key: string, label: string): Col<any> => ({ key, label, num: true, fmt: (x) => formatMetric("mcap", x, "br") });
      return fill(history, sect(t("FFO por trimestre", "Quarterly FFO")), chart,
        el("div", { class: "reit-scroll" }, table([...(d.ffo_history as any[])].reverse(), [
          { key: "quarter", label: t("Trimestre", "Quarter"), fmt: (x) => quarterLabel(x) },
          per("ffo_ps", t("FFO/cota", "FFO/unit")), per("affo_ps", t("AFFO/cota", "AFFO/unit")), per("dist_ps", t("Rend./cota", "Dist./unit")),
          { key: "payout", label: "Payout", num: true, fmt: (x) => formatMetric("payout", x, "br") },
          cash("net_income", t("Lucro líquido", "Net income")), cash("fair_value", t("Valor justo", "Fair value")),
          cash("sale_gain", t("Ganho na venda", "Sale gain")), cash("ffo", "FFO"),
          { key: "delivered", label: t("Entregue", "Filed"), fmt: (x) => date(x) },
        ], { sortable: true, kit: false })),
        el("div", { class: "reit-foot" }, t("FFO = lucro líquido menos valor justo e ganho na venda de imóveis (calculado a partir do informe trimestral da CVM).",
          "FFO = net income less fair value changes and gains on property sales (computed from the CVM quarterly report).")));
    }
    const inp = d.inputs;
    if (!inp) return fill(history);
    const rows = INPUTS.filter(([k]) => inp[k] != null).map(([k, pt, en, kind]) => {
      const c = inp.concepts?.[k];
      return { symbol: k, cls: row.cls, item: t(pt, en), kind, value: inp[k] as number,
        concept: c?.concept ?? (k === "ffo" || k === "noi" ? t("calculado", "computed") : k === "debt" ? inp.debt_how ?? null : null),
        end: c?.end ?? inp.period_end ?? null, computed: k === "ffo" || k === "noi" };
    });
    fill(history, sect(t("Insumos contábeis (SEC XBRL)", "Accounting inputs (SEC XBRL)")),
      el("div", { class: "reit-scroll" }, table(rows, [
        { key: "item", label: t("Linha", "Line") },
        { key: "value", label: t("Valor", "Value"), num: true, cls: (_x, r) => (r.computed ? "reit-calc" : ""),
          fmt: (x, r) => (r.kind === "money" ? formatMetric("mcap", x, "us") : r.kind === "dps" ? formatMetric("dist_ps_ttm", x, "us") : formatMetric("n_assets", x, "us")) },
        { key: "concept", label: t("Conceito / origem", "Concept / source") },
        { key: "end", label: t("Período até", "Period to"), fmt: (x) => date(x) },
      ], { kit: false })),
      el("div", { class: "reit-foot" }, t("FFO = lucro líquido + depreciação − ganho na venda + impairment (calculado; o FFO divulgado pela empresa pode diferir).",
        "FFO = net income + depreciation − gains on sales + impairment (computed; the company's own FFO may differ).")));
  };

  // ------------------------------------------------------------------ class peers

  const paintPeers = () => {
    const rows = all.length ? peerRows(row, all, 15) : d.peers ? peerRows(row, d.peers.rows, 15) : [];
    const cols: Col<any>[] = [
      { key: "symbol", label: "Ticker" }, { key: "name", label: t("Nome", "Name") },
      ...PEER_KEYS.map((k): Col<any> => ({ key: k, label: metricLabel(k, market), num: true,
        fmt: (x) => formatMetric(k, x, market), cls: () => (isApprox(method, k) ? "reit-calc" : "") })),
    ];
    const footer = [];
    if (all.length > 1) {
      footer.push({ rows: [{ symbol: t("Mediana da classe", "Class median"), name: `n = ${all.length}`, ...medians(all, PEER_KEYS) }], rowClass: () => "reit-agg" });
      footer.push({ rows: [{ symbol: `${t("Percentil", "Percentile")} ${symbol}`, name: "", ...percentiles(row, all, PEER_KEYS) }],
        cols: cols.map((c) => (PEER_KEYS.includes(c.key) ? { ...c, fmt: (x: unknown) => (x == null ? null : `P${num(x as number, 0)}`), cls: undefined } : c)),
        rowClass: () => "reit-agg" });
    }
    fill(peers, sect(`${t("Pares da classe", "Class peers")} · ${t(row.cls_label_pt ?? row.cls, row.cls_label ?? row.cls)}`),
      progress ? el("div", { class: "note info", role: "status" }, progress) : null,
      peerError ? note(peerError, "warn") : null,
      rows.length > 1
        ? el("div", { class: "reit-scroll" }, table(rows, cols, { sortable: true, rowClass: (r) => (r.role === "target" ? "reit-target" : ""),
          onRow: (r) => { if (r.symbol !== symbol) v.run(`${r.symbol} REITP`); }, sec: (r) => (market === "us" ? `${r.symbol}.US` : r.symbol), footer }))
        : progress ? skeleton() : note(t("Nenhum outro ativo nesta classe.", "No other security in this class.")),
      el("div", { class: "reit-foot" }, t("Percentil: parte da classe com valor menor ou igual (P100 = o maior). Não diz se é melhor ou pior.",
        "Percentile: share of the class at or below the value (P100 = the highest). It does not say better or worse.")));
  };

  const loadPeers = async () => {
    try {
      if (market === "br") {
        const u = await api<any>(`/api/fiireit/universe?${qs({ cls: row.cls, limit: 2000 })}`, { signal: sig, timeoutMs: 300_000 });
        all = u.rows ?? [];
      } else {
        const ask = (budget: number) => api<any>(`/api/reitus/universe?${qs({ cls: row.cls, budget })}`, { signal: sig, timeoutMs: 300_000 });
        let u = await ask(0);
        all = u.rows ?? [];
        let previous: number | null = null;
        for (let round = 0; !sig.aborted && shouldContinue(u.pending, previous, round); round++) {
          previous = u.pending;
          progress = pendingText(u.computed, u.pending, u.failed);
          paintPeers();
          u = await ask(8);
          all = u.rows ?? [];
        }
        progress = u.pending ? pendingText(u.computed, u.pending, u.failed) : "";
        peerError = (u.errors ?? []).slice(0, 3).map((e: string) => bilingual(e)).join(" · ");
      }
    } catch (e) {
      if ((e as any)?.name === "AbortError") return;
      progress = "";
      peerError = bilingual(e instanceof Error ? e.message : String(e));
    }
    if (sig.aborted) return;
    paintTiles();
    paintPeers();
  };

  // ------------------------------------------------------------------ AI facts of the management report (FII)

  let docs: Docs | null = null;
  let docsError = "", readError = "", readOff = "";
  let stopPoll: (() => void) | null = null;

  const openFn = (name: string) => v.run(`${market === "us" ? `${symbol}.US` : symbol} ${name}`);

  const read = async (again: boolean) => {
    if (!docs || reading.has(symbol)) return;
    reading.add(symbol);
    readError = ""; readOff = "";
    paintFacts();
    try {
      // no view signal: the worker goes on anyway, and the window keeps knowing when the reading ends
      const r = await post<{ disabled?: string }>(`/api/fiidocs/${encodeURIComponent(symbol)}/read`, { refresh: again || undefined }, {}, { timeoutMs: 400_000 });
      if (r.disabled) readOff = bilingual(r.disabled);
    } catch (e) {
      readError = bilingual(e instanceof Error ? e.message : String(e));
    } finally {
      reading.delete(symbol);
    }
    if (!sig.aborted) await loadDocs();
  };

  const paintFacts = () => {
    if (market === "us") {
      return fill(factsBox, sect(t("Divulgações da empresa", "Company disclosures")),
        el("div", { class: "reit-chips" }, el("button", { type: "button", class: "btn sm", onclick: () => openFn("KPI") }, "KPI ›"),
          el("button", { type: "button", class: "btn sm", onclick: () => openFn("GUID") }, "GUID ›"),
          el("span", { class: "reit-m" }, t("indicadores e guidance lidos pela IA nos relatórios da SEC", "indicators and guidance the AI read in the SEC reports"))));
    }
    const title = sect(t("Relatório gerencial (leitura por IA)", "Management report (AI reading)"));
    if (docsError) return fill(factsBox, title, el("div", { class: "err", role: "alert" }, el("strong", {}, t("Falha ao consultar os documentos", "Could not load the documents")), docsError,
      el("div", { class: "reit-acts" }, el("button", { type: "button", class: "btn sm", onclick: () => loadDocs() }, t("Tentar de novo", "Retry")))));
    if (!docs) return fill(factsBox, title, note(t("Buscando os documentos no Fundos.NET…", "Fetching the documents from Fundos.NET…"), "info"), skeleton());
    const x = docs;
    const busy = reading.has(symbol) || x.ai.state === "running";
    const why = readBlock(x, reading.has(symbol), readOff);
    const release = x.documents.find((doc) => doc.kind === "release");
    const again = !!release?.read;
    const off = x.ai.state === "disabled" || readOff;
    fill(factsBox, title,
      busy ? el("div", { class: "note info", role: "status" }, t("Lendo o relatório com IA… (leva de 1 a 3 minutos; pode sair da tela, a leitura continua)",
        "Reading the report with AI… (takes 1 to 3 minutes; you can leave the screen, it keeps running)")) : null,
      busy ? skeleton() : null,
      off ? el("div", { class: "note warn", role: "status" }, el("b", {}, t("Leitura por IA desligada: ", "AI reading is off: ")), readOff || bilingual(x.ai.reason ?? ""),
        el("br"), t("Para ligar: chave Anthropic em SOURCES e consentimento de IA em ASK → Ajustes.", "To turn it on: the Anthropic key in SOURCES and the AI consent in ASK → Settings."),
        el("div", { class: "reit-acts" }, el("button", { type: "button", class: "btn sm", onclick: () => v.run("SOURCES") }, "SOURCES ›"),
          el("button", { type: "button", class: "btn sm", onclick: () => openFn("ASK") }, "ASK ›"))) : null,
      readError ? el("div", { class: "err", role: "alert" }, el("strong", {}, t("A leitura falhou", "The reading failed")), readError) : null,
      x.ai.state === "error" && !readError ? el("div", { class: "err", role: "alert" }, el("strong", {}, t("A leitura do relatório mais recente falhou", "Reading the latest report failed")),
        bilingual(x.ai.error ?? ""), x.ai.at ? el("span", { class: "reit-m" }, ` · ${dateTime(x.ai.at)}`) : null) : null,
      !x.readings && !busy && !off ? note(t("Nada lido ainda. A leitura só começa no clique e usa a sua chave Anthropic, dentro do teto diário.",
        "Nothing read yet. Reading starts only on a click and uses your Anthropic key, within the daily ceiling."), "info") : null,
      el("div", { class: "reit-chips" },
        el("button", { type: "button", class: "btn sm ai", disabled: !!why, title: why, onclick: () => read(again) },
          again ? t("Reler relatório gerencial", "Read the management report again") : t("✦ Ler relatório gerencial", "✦ Read the management report")),
        el("button", { type: "button", class: "btn sm ghost", onclick: () => openFn("KPI") }, "KPI ›"),
        el("button", { type: "button", class: "btn sm ghost", onclick: () => openFn("GUID") }, "GUID ›"),
        release ? el("span", { class: "reit-m" }, `${t("mais recente", "latest")}: `, link(release.url, `${release.title ?? t("relatório", "report")} · ${date(release.date)}`),
          release.read ? ` · ${t("lido", "read")}` : ` · ${t("não lido", "not read")}`) : null),
      x.takeaways.length ? el("ul", {}, ...x.takeaways.map((k) => el("li", {}, el("div", {}, k.text), el("q", { class: "reit-q" }, k.quote), " ", srcLink(k.source)))) : null,
      x.guidance.length ? facts([t("Meta / guidance", "Guidance"), t("Período", "Period"), t("Faixa ou valor", "Range or value"), t("Situação", "Status"), t("Documento", "Document")],
        x.guidance.map((g) => ({ cells: [g.metric, g.period ?? "—",
          g.low != null && g.high != null && g.low !== g.high ? `${amount(g.low, null)} – ${amount(g.high, g.unit)}` : amount(g.low ?? g.high, g.unit),
          g.status, srcLink(g.source)], quote: g.quote }))) : null,
      x.kpis.length ? facts([t("Indicador", "Indicator"), t("Recorte", "Scope"), t("Valor", "Value"), t("Período", "Period"), t("Documento", "Document")],
        x.kpis.map((k) => ({ cells: [k.label, k.scope ?? t("Fundo todo", "Whole fund"), amount(k.value, k.unit), k.period ?? "—", srcLink(k.source)], quote: k.quote }))) : null,
      x.events.length ? facts([t("Evento", "Event"), t("Onde", "Where"), t("Quando", "When"), t("Documento", "Document")],
        x.events.map((e) => ({ cells: [e.what, e.where ?? "—", e.when ?? "—", srcLink(e.source)], quote: e.quote }))) : null,
      x.readings ? el("div", { class: "reit-foot" }, x.note ? (Array.isArray(x.note) ? t(...x.note) : bilingual(x.note)) + " · " : "",
        t("Não é recomendação.", "Not a recommendation.")) : null);
    if (busy && !stopPoll) stopPoll = v.every(8000, () => { stopPoll?.(); stopPoll = null; return loadDocs(); });
  };

  const loadDocs = async () => {
    if (market !== "br") return;
    try {
      docs = await api<Docs>(`/api/fiidocs/${encodeURIComponent(symbol)}`, { signal: sig, timeoutMs: 180_000 });
      docsError = "";
    } catch (e) {
      if ((e as any)?.name === "AbortError") return;
      docsError = bilingual(e instanceof Error ? e.message : String(e));
    }
    if (!sig.aborted) paintFacts();
  };

  // ------------------------------------------------------------------ foot, status, export

  const sources: { source?: string; ingested_at?: string | null } = market === "br" ? d.sources?.list ?? {} : { source: d.source, ingested_at: d.quote_fetched_at };
  fill(foot,
    ...((d.errors ?? []) as string[]).map((e) => note(bilingual(e), "warn")),
    el("div", { class: "reit-foot" }, t("Itálico: calculado ou aproximado (passe o mouse para ver a origem). Valor em branco: a fonte não publica. ",
      "Italic: computed or approximate (hover for the source). Blank: the source does not publish it. "),
      `${t("Fontes", "Sources")}: ${market === "br" ? `${sources.source ?? "brapi"} · CVM (informe mensal e trimestral)` : d.source}.`));
  v.status({ source: sources.source ?? d.source, ingested: sources.ingested_at ?? null, base: row.as_of ? `${t("dados de", "as of")} ${date(row.as_of)}` : undefined,
    badge: d.fixture ? "fixture" : d.stale ? "stale" : "fresh", badgeText: d.fixture ? "FIXTURE" : d.stale ? t("desatualizado", "stale") : t("atual", "fresh") });
  v.setExport((): ExportData => {
    const s = stats();
    const keys = [...VALUATION, ...(market === "br" ? OPERATIONS : []), ...(row.cls === "MTG" && market === "br" ? MORTGAGE : [])];
    return {
      name: `reit_${symbol}`,
      header: [t("Métrica", "Metric"), t("Valor", "Value"), t("Mediana da classe", "Class median"), t("Percentil", "Percentile"), t("Calculado", "Computed"),
        t("Fonte", "Source"), t("Nota", "Note")],
      rows: keys.map((k) => [metricLabel(k, market), row[k] ?? null, s?.med[k] ?? null, s?.pct[k] ?? null,
        isApprox(method, k) ? t("sim", "yes") : t("não", "no"), method?.[k]?.source ?? null, method?.[k]?.note ?? null]),
    };
  });

  paintHead();
  paintTiles();
  paintHistory();
  paintPeers();
  paintFacts();
  await Promise.all([loadPeers(), loadDocs()]);
}

register({
  name: "REITP",
  needsSecurity: true,
  title: ["Perfil imobiliário (FII ou REIT)", "Real estate profile (FII or REIT)"],
  usage: "<TICKER> REITP",
  examples: ["HGLG11 REITP", "KNCR11 REITP", "PLD REITP"],
  help: [
    "Indicadores imobiliários de um ativo, com o mesmo conjunto para FIIs do Brasil e REITs dos EUA: classe (rótulo e sub-indústria no estilo GICS), P/VP, DY 12m, P/FFO, FFO yield, payout, EV, LTV e cap rate; vacância, inadimplência, área, aluguel por m², concentração, número de ativos e cotistas (FIIs); carteira de crédito nos FIIs de papel; FFO e rendimento por cota por trimestre; pares da classe com mediana e percentil. Nos FIIs há também os fatos que a IA leu no relatório gerencial, sempre com o trecho citado; a leitura só começa no clique, com a sua chave. Itálico é calculado ou aproximado, com a origem no tooltip; o que a fonte não publica fica em branco. Atenção: o P/VP do FII usa o patrimônio da CVM (imóveis a valor justo) e o do REIT usa o contábil a custo. Não é recomendação.",
    "Real estate indicators of one security, the same set for Brazilian FIIs and US REITs: class (label and GICS-style sub-industry), P/NAV, 12m yield, P/FFO, FFO yield, payout, EV, LTV and cap rate; vacancy, delinquency, area, rent per m², concentration, number of assets and unitholders (FIIs); the credit portfolio of mortgage FIIs; FFO and distribution per unit by quarter; class peers with median and percentile. FIIs also show what the AI read in the management report, always with the quoted sentence; reading starts only on a click, with your key. Italic is computed or approximate, with the source in the tooltip; what the source does not publish is blank. Note: a FII's P/NAV uses the CVM equity (buildings at fair value) and a REIT's uses book value at cost. Not a recommendation.",
  ],
  render: (v: View) => renderReitProfile(v, v.ctx.security!),
});
