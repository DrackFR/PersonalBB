// Company functions: DESC, FIN, DIV, DOCS (Brazilian listed companies via CVM + brapi).
import { api, qs } from "../api";
import { register } from "../command";
import { arrow, big, curSym, date, num, pct, signClass, t } from "../format";
import type { View } from "../types";
import { el, emptyState, fill, loading, showError, sourceBadge, table, tableExport, type Col } from "../ui";
import { canView, openDoc } from "./docview";

const jump = (v: View, fns: string[]) =>
  el("div", { class: "chips" }, fns.map((f) => el("button", { class: "chip", onclick: () => v.run(`${v.ctx.security} ${f}`) }, f)));

// ------------------------------------------------------------------ DESC
register({
  name: "DESC",
  title: ["Descrição", "Description"],
  needsSecurity: true,
  aliases: ["DES"],
  usage: "<TICKER> DESC",
  help: [
    "Ficha do ativo: cadastro CVM (CNPJ, código CVM, setor, situação), código ISIN quando importado do COTAHIST e última cotação (brapi ou importação manual).",
    "Security description: CVM registry (CNPJ, CVM code, sector, status), ISIN when imported from COTAHIST, and the last quote (brapi or manual import).",
  ],
  async render(v) {
    loading(v, "CVM");
    try {
      const d = await api(`/api/security/${v.ctx.security}`, { signal: v.signal });
      const s = d.security, c = d.company, q = d.quote;
      v.subtitle(s.name ?? "");
      const chg = q?.change_pct ?? null;
      fill(v.body,
        el("div", { class: "hero" },
          el("span", { class: "name" }, s.name ?? s.ticker),
          q ? el("span", { class: "px" }, `${curSym(s.currency)} ${num(q.price, q.price < 1 ? 6 : 2)}`) : null,
          chg !== null ? el("span", { class: `num ${signClass(chg)}` }, arrow(chg) + pct(chg, 2, false)) : null,
          q?.time ? el("span", { class: "muted" }, typeof q.time === "string" ? date(q.time) : "") : null),
        s.unresolved ? el("div", { class: "note" }, t("Ticker não encontrado no cadastro FCA da CVM; exibindo apenas a cotação, se houver.", "Ticker not found in CVM FCA; showing quote only, if any.")) : null,
        d.quote_error ? el("div", { class: "note" }, t("Cotação: ", "Quote: ") + d.quote_error) : null,
        el("div", { class: "cols" },
          el("dl", { class: "kv" },
            ...kv(t("Ticker", "Ticker"), `${s.ticker} · ${s.mic} · ${s.currency}`),
            ...(s.market ? [] : [...kv("ISIN", s.isin), ...kv("CNPJ", s.cnpj ?? c?.cnpj), ...kv(t("Código CVM", "CVM code"), s.cd_cvm)]),
            ...(s.market === "US" ? kv("CIK", s.cik) : []),
            ...kv(t("Classe", "Class"), s.class),
            ...kv(t("Valor de mercado", "Market cap"), q?.market_cap ? `${curSym(s.currency)} ${big(q.market_cap)}` : null),
            ...kv(t("Mín–Máx 52s", "52w low–high"), q?.low52 ? `${num(q.low52)} – ${num(q.high52)}` : null),
            ...kv(t("Volume", "Volume"), q?.volume ? big(q.volume) : null)),
          s.market === "CRYPTO" ? null : s.market === "US" ? el("dl", { class: "kv" },
            ...kv(t("Empresa", "Company"), c?.name),
            ...kv(t("Setor (SIC)", "Sector (SIC)"), c?.sector),
            ...kv(t("Indústria", "Industry"), c?.industry),
            ...kv(t("Bolsa", "Exchange"), c?.situation),
            ...kv(t("País", "Country"), c?.country),
            ...kv("IPO", c?.ipo ? date(c.ipo) : null),
            ...kv(t("Sede", "HQ"), c?.city ? `${c.city}/${c.uf}` : null),
            ...kv("Site", c?.weburl)) : el("dl", { class: "kv" },
            ...kv(t("Razão social", "Legal name"), c?.name),
            ...kv(t("Setor", "Sector"), c?.sector),
            ...kv(t("Situação", "Status"), c?.situation),
            ...kv(t("Registro CVM", "CVM registration"), c?.registered ? date(c.registered) : null),
            ...kv(t("Categoria", "Category"), c?.category),
            ...kv(t("Controle", "Control"), c?.control),
            ...kv(t("Sede", "HQ"), c?.city ? `${c.city}/${c.uf}` : null))),
        extras(d),
        d.coin?.description ? el("div", { class: "note" }, d.coin.description) : null,
        el("div", { style: { padding: "0 12px 12px" } }, jump(v, d.coin ? ["CHART", "CHART 1H", "GD", "CRYPTO"] : ["FIN", "FIN Q", "CHART", "DIV", "CN", "GD"])),
        d.attribution ? el("div", { class: "muted", style: { padding: "0 12px 6px", fontSize: "11px" } }, d.attribution) : null,
      );
      v.status({ source: [s.source, q?.source, d.coin ? "CoinGecko" : null, d.metrics ? "Finnhub" : null].filter(Boolean).join(" + "), ingested: q?.ingested_at ?? s.ingested_at,
                 ...sourceBadge(q?.source ?? s.source, q?.ingested_at, 30, q?.stale) });
    } catch (e) {
      showError(v, e);
    }
  },
});

/** US valuation + analyst consensus (Finnhub) or crypto profile (CoinGecko). */
function extras(d: any): HTMLElement | null {
  const m = d.metrics, c = d.consensus, coin = d.coin;
  if (coin) {
    const cur = d.security.currency;
    const supply = coin.max_supply ? `${big(coin.circulating)} / ${big(coin.max_supply)}` : big(coin.circulating);
    return el("div", { class: "cols" },
      el("dl", { class: "kv" },
        el("dt", { class: "sect", style: { gridColumn: "1 / 3" } }, t("Perfil cripto", "Crypto profile")),
        ...kv("Rank", coin.rank ? `#${coin.rank}` : null),
        ...kv(t("Valor de mercado", "Market cap"), coin.mcap ? `${cur} ${big(coin.mcap)}` : null),
        ...kv("FDV", coin.fdv ? `${cur} ${big(coin.fdv)}` : null),
        ...kv(t("Volume 24h", "24h volume"), coin.volume ? `${cur} ${big(coin.volume)}` : null),
        ...kv(t("Oferta circ. / máx.", "Circ. / max supply"), supply)),
      el("dl", { class: "kv" },
        el("dt", { class: "sect", style: { gridColumn: "1 / 3" } }, " "),
        ...kv(t("Máxima histórica", "All-time high"), coin.ath ? `${num(coin.ath)} (${date(coin.ath_date)})` : null),
        ...kv(t("Gênese", "Genesis"), coin.genesis ? date(coin.genesis) : null),
        ...kv(t("Algoritmo", "Algorithm"), coin.hashing),
        ...kv(t("Categorias", "Categories"), coin.categories?.join(", ")),
        ...kv("Site", coin.homepage)));
  }
  if (!m && !c) return null;
  const total = c ? c.strongBuy + c.buy + c.hold + c.sell + c.strongSell : 0;
  const bar = c && total ? el("div", { style: { display: "flex", height: "12px", margin: "3px 0", width: "220px" } },
    ...[[c.strongBuy, "#1e9e3a"], [c.buy, "#3ecf4c"], [c.hold, "#9a9a9a"], [c.sell, "#ff7a3b"], [c.strongSell, "#ff3b3b"]]
      .filter(([n]) => n).map(([n, col]) => el("span", { title: String(n), style: { flex: String(n), background: String(col) } }))) : null;
  return el("div", { class: "cols" },
    m ? el("dl", { class: "kv" },
      el("dt", { class: "sect", style: { gridColumn: "1 / 3" } }, t("Múltiplos (TTM)", "Valuation (TTM)")),
      ...kv("P/L", m.pe != null ? num(m.pe, 1) : null),
      ...kv("P/VP", m.pb != null ? num(m.pb, 1) : null),
      ...kv("P/Receita", m.ps != null ? num(m.ps, 1) : null),
      ...kv("EV/EBITDA", m.ev_ebitda != null ? num(m.ev_ebitda, 1) : null),
      ...kv("Beta", m.beta != null ? num(m.beta, 2) : null),
      ...kv("DY", m.div_yield != null ? `${num(m.div_yield, 2)}%` : null),
      ...kv("ROE", m.roe != null ? `${num(m.roe, 1)}%` : null),
      ...kv(t("Margem líquida", "Net margin"), m.net_margin != null ? `${num(m.net_margin, 1)}%` : null)) : null,
    c && total ? el("dl", { class: "kv" },
      el("dt", { class: "sect", style: { gridColumn: "1 / 3" } }, `${t("Consenso de analistas", "Analyst consensus")} (${c.period})`),
      el("dt", {}, t("Distribuição", "Split")), el("dd", {}, bar),
      ...kv(t("Compra forte / compra", "Strong buy / buy"), `${c.strongBuy} / ${c.buy}`),
      ...kv(t("Neutro", "Hold"), String(c.hold)),
      ...kv(t("Venda / venda forte", "Sell / strong sell"), `${c.sell} / ${c.strongSell}`),
      ...kv(t("Analistas", "Analysts"), `${total} · ${t("fonte Finnhub", "source Finnhub")}`)) : null);
}

function kv(k: string, val: unknown): HTMLElement[] {
  const missing = val === null || val === undefined || val === "";
  return [el("dt", {}, k), el("dd", { class: missing ? "muted" : "", title: missing ? t("Não disponível na fonte", "Not available from the source") : undefined }, missing ? "—" : String(val))];
}

// ------------------------------------------------------------------ FIN
const STMTS: Record<string, [string, string, string]> = {
  DRE: ["DRE", "Demonstração do Resultado", "Income statement"],
  BPA: ["BPA", "Balanço — Ativo", "Balance sheet — assets"],
  BPP: ["BPP", "Balanço — Passivo e PL", "Balance sheet — liabilities & equity"],
  DFC: ["DFC_MI", "Fluxo de Caixa (indireto)", "Cash flow (indirect)"],
  RAT: ["RAT", "Indicadores", "Ratios"],
};

/** Year buttons: ITR shows quarters up to the chosen year; DFP shows fiscal years up to it.
 *  US filers are filtered by fiscal year, which can run ahead of the calendar (NVIDIA's FY2027 ends Jan 2027). */
function yearChoices(doc: string, us = false): number[] {
  const y = new Date().getFullYear();
  if (us) return doc === "ITR" ? [y + 1, y, y - 1, y - 2] : [y, y - 1, y - 2, y - 3, y - 4];
  return doc === "ITR" ? [y, y - 1, y - 2] : [y - 1, y - 2, y - 3, y - 4];
}

function colLabel(key: string) {
  const [ordem, ini, fim] = key.split("|");
  if (ordem !== "ÚLTIMO" && ordem !== "PENÚLTIMO") return ordem; // multi-period: "2T26", "4T25*", "FY 2025"
  const o = ordem === "ÚLTIMO" ? t("ÚLTIMO", "CURRENT") : t("PENÚLT.", "PRIOR");
  return ini ? `${o} ${date(ini)}–${date(fim)}` : `${o} ${date(fim)}`;
}

register({
  name: "FIN",
  title: ["Demonstrações financeiras", "Financial statements"],
  needsSecurity: true,
  tails: ["A", "Q", "DRE", "BPA", "BPP", "DFC", "RAT", "D1", "D2", "D3", "D4", "FILED"],
  aliases: ["FA"],
  usage: "<TICKER> FIN [A|Q] [DRE|BPA|BPP|DFC] [ano] [D1–D4]",
  help: [
    "Demonstrações consolidadas como arquivadas na CVM (DFP anual = A, ITR trimestral = Q). A escala vem no cabeçalho (R$ mil). O chip PIT mostra a data de recebimento pela CVM (DT_RECEB), usada como data de disponibilidade; 'Reapresentado' aparece quando a versão é > 1. D1–D4 controla a profundidade das contas.",
    "Consolidated statements as filed with CVM (DFP annual = A, ITR quarterly = Q). Scale is in the header (R$ thousands). The PIT chip shows CVM's receipt date (DT_RECEB) used as availability date; 'Restated' appears when version > 1. D1–D4 sets account depth.",
  ],
  async render(v) {
    const tails = v.ctx.tails;
    const doc = tails.includes("Q") ? "ITR" : "DFP";
    const stmtKey = (Object.keys(STMTS).find((k) => tails.includes(k)) ?? "DRE") as keyof typeof STMTS;
    const year = tails.find((x) => /^\d{4}$/.test(x));
    const filed = tails.includes("FILED");
    const us = /\.US$/.test(v.ctx.security ?? "");
    const depth = Number(tails.find((x) => /^D[1-4]$/.test(x))?.slice(1) ?? 3);
    const setTail = (drop: (x: string) => boolean, add: string) => v.retail([...tails.filter((x) => !drop(x)), add]);
    v.tool.replaceChildren(
      ...[["A", "DFP"], ["Q", "ITR"]].map(([k, l]) =>
        el("button", { class: `chip ${(k === "Q") === (doc === "ITR") ? "on" : ""}`, onclick: () => setTail((x) => x === "A" || x === "Q", k) }, l)),
      el("span", { style: { width: "8px" } }),
      ...Object.keys(STMTS).map((k) =>
        el("button", { class: `chip ${k === stmtKey ? "on" : ""}`, title: t(STMTS[k][1], STMTS[k][2]), onclick: () => setTail((x) => x in STMTS, k) }, k)),
      el("span", { style: { width: "8px" } }),
      ...[1, 2, 3, 4].map((dd) =>
        el("button", { class: `chip ${dd === depth ? "on" : ""}`, title: t("Profundidade", "Depth"), onclick: () => setTail((x) => /^D[1-4]$/.test(x), `D${dd}`) }, `D${dd}`)),
      el("span", { style: { width: "8px" } }),
      ...yearChoices(doc, us).map((y) =>
        el("button", { class: `chip ${String(y) === year ? "on" : ""}`, "data-year": String(y),
                       title: doc === "ITR" ? t("Trimestres até este ano", "Quarters up to this year") : t("Exercícios até este ano", "Fiscal years up to this year"),
                       onclick: () => setTail((x) => /^\d{4}$/.test(x), String(y)) }, String(y))),
      el("span", { style: { width: "8px" } }),
      el("button", { class: `chip ${filed ? "on" : ""}`, title: t("Documento como arquivado: coluna atual × anterior", "As filed: current vs prior column"),
                     onclick: () => v.retail(filed ? tails.filter((x) => x !== "FILED") : [...tails, "FILED"]) }, t("Arquivado", "Filed")),
    );
    loading(v, t("CVM (arquivo anual pode ter dezenas de MB na 1ª vez)", "CVM (yearly file can be tens of MB the first time)"));
    try {
      const d = await api(`/api/fin/${v.ctx.security}?${qs({ doc, stmt: STMTS[stmtKey][0], year, depth, view: filed ? "filed" : undefined })}`, { signal: v.signal });
      if (!d.rows.length) {
        return emptyState(v, `Sem dados para ${v.ctx.security} neste período (${doc} ${d.year ?? ""})`,
          `No data for ${v.ctx.security} in this period (${doc} ${d.year ?? ""})`, [`${v.ctx.security} FIN ${doc === "DFP" ? "Q" : "A"}`]);
      }
      // Highlight the year actually shown: the one asked for, else the worker's default or the newest column's fiscal year.
      const fy = /FY ?(\d{2,4})/.exec(d.columns[0]?.split("|")[0] ?? "")?.[1];
      const shown = year ?? (d.year ? String(d.year) : fy ? (fy.length === 2 ? `20${fy}` : fy) : undefined);
      v.tool.querySelectorAll<HTMLElement>("[data-year]").forEach((b) => b.classList.toggle("on", b.dataset.year === shown));
      const scale = d.scale_label ?? (d.escala === "MIL" ? t("R$ mil", "R$ thousands") : d.escala === "UNIDADE" ? "R$" : d.escala);
      const cols: Col<any>[] = [
        { key: "label", label: stmtKey === "RAT" ? `${t("Indicadores", "Ratios")} (${t("valores em", "amounts in")} ${scale})` : `${t(STMTS[stmtKey][1], STMTS[stmtKey][2])} (${scale})`,
          fmt: (l, r) => (r.unit ? t(l, r.label_en ?? l) : `${r.code}  ${l}`), raw: (r) => (r.unit ? r.label : `${r.code} ${r.label}`) },
        ...d.columns.map((c: string) => ({
          key: c, label: colLabel(c), num: true,
          headTitle: d.col_meta?.[c] ? `${t("fim", "end")} ${date(c.split("|")[2])} · PIT ${date(d.col_meta[c].available_at)} · v${d.col_meta[c].versao}`
            + (d.col_meta[c].derived ? t(" · derivado: ano − 9 meses", " · derived: full year − 9 months") : "") : undefined,
          // Ratio rows carry a unit: % / multiple / amount; statement rows are amounts.
          fmt: (_: unknown, r: any) => (r.unit === "pct" ? pct(r.values[c], 1) : r.unit === "x" ? (r.values[c] == null ? "—" : `${num(r.values[c], 2)}x`) : num(r.values[c], r.decimals ?? 0)),
          cls: (_: unknown, r: any) => signClass(r.values[c] < 0 ? -1 : 0),
          title: (r: any) => (r.split_adjusted?.[c] ? t(`Ajustado por desdobramento posterior ao arquivamento (fator ${r.split_adjusted[c]})`, `Adjusted for a split after filing (factor ${r.split_adjusted[c]})`) : undefined),
          raw: (r: any) => r.values[c],
        })),
      ];
      if (d.columns.length >= 2 && stmtKey !== "RAT") {
        // Multi-quarter view compares with the same quarter a year earlier; otherwise with the next column.
        const a = d.columns[0];
        // US columns carry fiscal labels ("Q2 FY27"): match Q2 FY26; CVM columns: same month-day a year earlier.
        const fq = /^(Q\d) FY(\d\d)/.exec(a.split("|")[0]);
        const yoy = !(d.multi && doc === "ITR") ? undefined : fq
          ? d.columns.find((c: string) => c.split("|")[0].replace("*", "") === `${fq[1]} FY${String(Number(fq[2]) - 1).padStart(2, "0")}`)
          : d.columns.find((c: string) => c.split("|")[2].slice(0, 4) === String(Number(a.split("|")[2].slice(0, 4)) - 1)
            && c.split("|")[2].slice(5) === a.split("|")[2].slice(5));
        const b = yoy ?? d.columns[1];
        cols.push({ key: "delta", label: d.multi ? t("Δ% a/a", "Δ% YoY") : "Δ%", num: true, raw: (r: any) => (r.values[b] ? (r.values[a] - r.values[b]) / Math.abs(r.values[b]) : null),
                    fmt: (_: unknown, r: any) => (r.values[b] ? pct((r.values[a] - r.values[b]) / Math.abs(r.values[b]), 1) : "—"),
                    cls: (_: unknown, r: any) => signClass(r.values[b] ? r.values[a] - r.values[b] : null) });
      }
      const chips = el("div", { class: "chips", style: { padding: "6px 8px" } },
        el("span", { class: "covchip", title: t("Data de recebimento pela CVM — disponibilidade point-in-time", "CVM receipt date — point-in-time availability") },
          `PIT ✓ ${t("disponível desde", "available since")} ${date(d.available_at)}`),
        el("span", { class: "covchip" }, `${doc} ${date(d.dt_refer)} · v${d.versao}`),
        d.restated ? el("span", { class: "covchip", style: { color: "var(--editable)" } }, t("Reapresentado", "Restated")) : null,
        d.fixture ? el("span", { class: "badge fixture" }, "FIXTURE") : null);
      const ratios = stmtKey === "DRE" ? dreRatios(d) : stmtKey === "RAT"
        ? el("div", { class: "note" }, t("Calculado internamente a partir das demonstrações como arquivadas. Trimestres: ROE, ROA e Dív.líq./EBIT anualizados (×4). Múltiplos na coluna mais recente, com o valor de mercado atual e lucro/EBIT dos últimos 12 meses.",
                                         "Computed in-house from the as-filed statements. Quarters: ROE, ROA and net debt/EBIT annualised (×4). Multiples on the latest column, with today's market cap and trailing-12-month earnings/EBIT.")) : null;
      fill(v.body, chips, table(d.rows, cols, { rowClass: (r) => `d${r.depth}` }), ratios);
      v.setExport(() => tableExport(`${v.ctx.security}_${doc}_${stmtKey}_${d.dt_refer}`, d.rows, cols));
      v.status({ source: d.fixture ? "FIXTURE" : us ? `SEC EDGAR ${d.doc}` : `CVM ${doc} v${d.versao}`, event: d.dt_refer, published: d.available_at,
                 ingested: d.meta?.fetched_at, base: scale, ...sourceBadge(d.fixture ? "FIXTURE" : "CVM", d.meta?.fetched_at, 60 * 24 * 7) });
    } catch (e) {
      showError(v, e);
    }
  },
});

function dreRatios(d: any): HTMLElement | null {
  const cur: string = d.columns[0]; // worker sorts ÚLTIMO columns first
  const val = (code: string) => d.rows.find((r: any) => r.code === code)?.values[cur] ?? null;
  const rev = val("3.01");
  if (!rev) return null;
  const m = (code: string) => (val(code) !== null ? val(code) / rev : null);
  return el("dl", { class: "kv" },
    el("dt", {}, t("Margem bruta", "Gross margin")), el("dd", {}, pct(m("3.03"))),
    el("dt", {}, t("Margem EBIT", "EBIT margin")), el("dd", {}, pct(m("3.05"))),
    el("dt", {}, t("Margem líquida", "Net margin")), el("dd", {}, pct(m("3.11"))),
    el("dt", { class: "muted" }, t("Calculado", "Computed")), el("dd", { class: "muted" }, t("internamente sobre a coluna ", "in-house on column ") + colLabel(cur)));
}

// ------------------------------------------------------------------ DIV
register({
  name: "DIV",
  title: ["Proventos", "Dividends"],
  needsSecurity: true,
  aliases: ["DVD"],
  usage: "<TICKER> DIV",
  help: [
    "Dividendos e JCP com data-com (último dia com direito), pagamento e aprovação, e os eventos em ações: desdobramentos, grupamentos e bonificações com o fator. Fontes: brapi (B3) e Tiingo (EUA). JCP mostrado bruto.",
    "Cash dividends and JCP with last-cum date, payment and approval dates, plus stock events: splits, reverse splits and bonus shares with their factor. Sources: brapi (B3) and Tiingo (US). JCP shown gross.",
  ],
  async render(v) {
    loading(v, "brapi");
    try {
      const [d, ev] = await Promise.all([
        api(`/api/div/${v.ctx.security}`, { signal: v.signal }),
        api(`/api/events/${v.ctx.security}`, { signal: v.signal }).catch(() => ({ items: [] })),
      ]);
      if (!d.items.length && !ev.items.length) return emptyState(v, "Nenhum provento retornado pela fonte", "No dividends returned by the source");
      const evLabel: Record<string, [string, string]> = { DESDOBRAMENTO: ["Desdobramento", "Split"], GRUPAMENTO: ["Grupamento", "Reverse split"],
                                                        BONIFICACAO: ["Bonificação", "Bonus shares"] };
      const evCols: Col<any>[] = [
        { key: "date", label: t("Data-com", "Last cum date"), fmt: date },
        { key: "label", label: t("Evento", "Event"), fmt: (x) => (evLabel[x] ? t(...evLabel[x]) : x) },
        { key: "text", label: t("Proporção", "Ratio") },
        { key: "factor", label: t("Fator", "Factor"), num: true, fmt: (x) => num(x, 4) },
        { key: "approved", label: t("Aprovação", "Approved"), fmt: date },
      ];
      const events = ev.items.length ? [el("div", { class: "sect" }, t("Eventos em ações (desdobramento, grupamento, bonificação)", "Stock events (splits, reverse splits, bonus shares)")),
                                        table(ev.items, evCols, { sortable: true })] : [];
      const yearAgo = new Date(Date.now() - 365 * 864e5).toISOString().slice(0, 10);
      const ttm = d.items.filter((x: any) => x.ex_date >= yearAgo).reduce((s: number, x: any) => s + (x.rate ?? 0), 0);
      const cols: Col<any>[] = [
        { key: "ex_date", label: t("Data-com", "Last cum date"), fmt: date },
        { key: "pay_date", label: t("Pagamento", "Payment"), fmt: date },
        { key: "label", label: t("Tipo", "Type") },
        { key: "rate", label: `${curSym(d.security?.currency)}/${t("ação", "share")}`, num: true, fmt: (x) => num(x, 6),
          title: () => t("Por ação atual (reexpresso por desdobramentos/grupamentos/bonificações posteriores)", "Per current share (restated for later splits, reverse splits and bonus shares)") },
        ...(d.items.some((x: any) => x.rate_declared != null)
          ? [{ key: "rate_declared", label: t("Declarado", "As declared"), num: true, fmt: (x: any, r: any) => num(x ?? r.rate, 6),
               raw: (r: any) => r.rate_declared ?? r.rate,
               title: (r: any) => (r.share_factor ? `${t("fator", "factor")} ${num(r.share_factor, 4)}` : t("sem evento posterior", "no later share event")) } as Col<any>]
          : []),
        { key: "related", label: t("Referente a", "Related to") },
        { key: "approved", label: t("Aprovação", "Approved"), fmt: date },
      ];
      v.body.replaceChildren(
        el("div", { class: "chips", style: { padding: "6px 8px" } },
          el("span", { class: "covchip" }, `${t("Soma 12m (data-com)", "TTM sum (cum date)")}: ${curSym(d.security?.currency)} ${num(ttm, 4)}`),
          el("span", { class: "covchip" }, `${d.items.length} ${t("proventos", "dividends")}`),
          el("span", { class: "covchip" }, `${ev.items.length} ${t("eventos em ações", "stock events")}`)),
        ...events,
        el("div", { class: "sect" }, t("Proventos em dinheiro", "Cash dividends")),
        d.items.length ? table(d.items, cols, { sortable: true }) : el("div", { class: "empty" }, t("Nenhum provento em dinheiro", "No cash dividends")));
      v.setExport(() => tableExport(`${v.ctx.security}_proventos`, d.items, cols));
      v.status({ source: [d.source, ev.source].filter((x, i, a) => x && x !== "—" && a.indexOf(x) === i).join(" + "), ingested: d.ingested_at, base: t("JCP bruto", "JCP gross"), ...sourceBadge(d.source, d.ingested_at, 60 * 24, d.stale) });
    } catch (e) {
      showError(v, e);
    }
  },
});

// ------------------------------------------------------------------ DOCS
register({
  name: "DOCS",
  title: ["Documentos (IPE/CVM)", "Filings (CVM IPE)"],
  needsSecurity: true,
  tails: [],
  aliases: ["CF"],
  usage: "<TICKER> DOCS [ano]",
  help: [
    "Fatos relevantes, comunicados, avisos aos acionistas e demais documentos periódicos/eventuais (IPE) com data de entrega na CVM. 'ver' abre o documento dentro do terminal com o selo COMO ARQUIVADO (fonte, entrega, versão, hora da obtenção e SHA-256 dos bytes exibidos); ↗ abre no site da CVM.",
    "Material facts, notices and other periodic/event filings (IPE) with CVM delivery date. 'view' opens the document inside the terminal with the AS FILED stamp (source, filing date, version, fetch time and SHA-256 of the bytes shown); ↗ opens it on CVM's site.",
  ],
  async render(v) {
    const year = v.ctx.tails.find((x) => /^\d{4}$/.test(x));
    loading(v, "CVM IPE");
    try {
      const d = await api(`/api/docs/${v.ctx.security}?${qs({ year })}`, { signal: v.signal });
      if (!d.items.length) return emptyState(v, "Nenhum documento no período", "No filings in this period");
      const filter = el("input", { placeholder: t("filtrar assunto/categoria…", "filter subject/category…"), class: "wide" }) as HTMLInputElement;
      const cols: Col<any>[] = [
        { key: "delivered", label: t("Entrega", "Delivered"), fmt: date },
        { key: "category", label: t("Categoria", "Category"), fmt: (x) => el("span", { class: "ellip", title: x }, x) },
        // Long subjects end in "…" (full text on hover) so the view link stays on screen.
        { key: "subject", label: t("Assunto", "Subject"), raw: (r) => r.subject || r.type,
          fmt: (s, r) => el("span", { class: "ellip", title: s || r.type }, s || r.type) },
        { key: "link", label: "", raw: () => null, fmt: (l, r) => (!l ? null : el("span", {},
            canView(l) ? el("a", { href: "#", title: t("Ver no terminal, com selo de como arquivado", "View in the terminal, with the as-filed stamp"),
                                   onclick: (e: Event) => { e.preventDefault(); openDoc(v, r, () => v.retail(v.ctx.tails)); } }, t("ver", "view")) : null, " ",
            el("a", { href: l, target: "_blank", rel: "noopener noreferrer", title: t("Abrir na fonte", "Open at source") }, "↗"))) },
      ];
      const holder = el("div");
      const paint = () => {
        const f = filter.value.toLowerCase();
        const tbl = table(d.items.filter((x: any) => !f || `${x.category} ${x.subject} ${x.type}`.toLowerCase().includes(f)), cols, { sortable: true });
        tbl.classList.add("fit-docs"); // fits the panel: the view link never scrolls out of sight
        holder.replaceChildren(tbl);
      };
      filter.addEventListener("input", paint);
      v.tool.replaceChildren(filter, el("span", { class: "covchip" }, `${d.items.length} docs · ${d.year ?? ""}`));
      paint();
      v.body.replaceChildren(holder);
      v.setExport(() => tableExport(`${v.ctx.security}_docs`, d.items, cols));
      v.status({ source: d.meta?.source === "FIXTURE (sintético)" ? "FIXTURE" : "CVM IPE", ingested: d.meta?.fetched_at,
                 ...sourceBadge(d.meta?.source, d.meta?.fetched_at, 60 * 24) });
    } catch (e) {
      showError(v, e);
    }
  },
});
