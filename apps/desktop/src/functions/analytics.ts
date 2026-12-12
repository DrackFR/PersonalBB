// BOND (Tesouro DU/252 engine) and SCREEN (CVM fundamentals screener).
import { listOf } from "../listdrag";
import { api, qs } from "../api";
import { register } from "../command";
import { date, big, num, pct, t } from "../format";
import { load, save } from "../state";
import type { View } from "../types";
import { el, emptyState, loading, showError, table, tableExport, type Col } from "../ui";

// ------------------------------------------------------------------ BOND
const KINDS = ["LTN", "NTN-F", "NTN-B", "NTN-B-P", "LFT"];

function defaultMaturity(kind: string, year: string | undefined): string {
  const y = year && /^\d{4}$/.test(year) ? Number(year) : new Date().getFullYear() + 5;
  if (kind === "NTN-B" || kind === "NTN-B-P") return `${y}-${y % 2 ? "05" : "08"}-15`;
  if (kind === "LFT") return `${y}-03-01`;
  return `${y}-01-01`;
}

register({
  name: "BOND",
  title: ["Título público (DU/252)", "Government bond (DU/252)"],
  aliases: ["YAS"],
  usage: "BOND <LTN|NTN-F|NTN-B|NTN-B-P|LFT> <ano>",
  help: [
    "Precificação de títulos do Tesouro (LTN, NTN-F, NTN-B, NTN-B Principal, LFT) em DU/252: fluxo de caixa com dias úteis (calendário nacional), duração Macaulay/modificada, DV01 e cenários ±25/50/100 bp. A rota /api/bond usa por padrão method=stn, a tabela de regras da STN em Decimal (taxa truncada em 6 casas, expoente DU/252 em 14, PU em 6, cotação em 4): reproduz dígito a dígito os exemplos oficiais da STN (LTN, NTN-F, NTN-B, LFT) e os PUs publicados do Tesouro Direto ao centavo para LTN, NTN-F, NTN-B e NTN-B Principal. A LFT é conferida pela taxa implícita, não pelo PU. NTN-B e LFT precisam do VNA para o PU: sem VNA digitado, usa-se o do worker (IPCA do SIDRA/Selic encadeados), e o VNA do dia ainda não divulgado é uma projeção (IPCA projetado ou Meta Selic), marcada como premissa — o PU herda essa incerteza. Duração, DV01 e cenários vêm do motor em ponto flutuante, não da tabela da STN. O modo legado method=simple (arredondamento em ponto flutuante, cupom da NTN-B 2,9563) só existe na API: pode diferir alguns centavos nas NTN-B longas. Informe taxa ou preço (PU / cotação %) para resolver a outra; liquidação padrão D+1.",
    "Treasury bond pricing (LTN, NTN-F, NTN-B, NTN-B Principal, LFT) under DU/252: business-day cash flows (national calendar), Macaulay/modified duration, DV01 and ±25/50/100 bp scenarios. The /api/bond route defaults to method=stn, the STN rule table in Decimal arithmetic (rate truncated to 6 dp, DU/252 exponent to 14, PU to 6, quote to 4): it reproduces the official STN worked examples (LTN, NTN-F, NTN-B, LFT) digit for digit and the published Tesouro Direto PUs to the cent for LTN, NTN-F, NTN-B and NTN-B Principal. The LFT is checked through its implied rate, not its PU. NTN-B and LFT need the VNA for the PU: with none typed, the worker's VNA is used (SIDRA IPCA / chained Selic), and the VNA of a day not yet published is a projection (projected IPCA or Meta Selic), labelled as an assumption — the PU inherits that uncertainty. Duration, DV01 and scenarios come from the floating-point engine, not from the STN table. The legacy method=simple (floating-point rounding, NTN-B coupon 2.9563) exists only in the API: it can differ by a few cents on long NTN-Bs. Enter a rate or a price (PU / quote %) to solve the other; settlement defaults to T+1.",
  ],
  render(v) {
    const kind = KINDS.find((k) => v.ctx.tails.includes(k)) ?? "LTN";
    const year = v.ctx.tails.find((x) => /^\d{4}$/.test(x));
    const kindSel = el("select", { class: "field" }, KINDS.map((k) => el("option", { value: k, selected: k === kind }, k))) as HTMLSelectElement;
    const mat = el("input", { type: "date", class: "field", value: defaultMaturity(kind, year) }) as HTMLInputElement;
    const rate = el("input", { type: "number", class: "field num", step: "0.0001", value: kind.startsWith("NTN-B") ? "7.20" : kind === "LFT" ? "0.10" : "13.50", style: { width: "90px" } }) as HTMLInputElement;
    const price = el("input", { type: "number", class: "field num", step: "0.000001", placeholder: t("opcional", "optional"), style: { width: "120px" } }) as HTMLInputElement;
    const settle = el("input", { type: "date", class: "field" }) as HTMLInputElement;
    const vna = el("input", { type: "number", class: "field num", step: "0.000001", placeholder: t("VNA do dia", "VNA of the day"), style: { width: "120px" } }) as HTMLInputElement;
    const out = el("div");
    // DG-7: a second engine, QuantLib (pack "pricing"): the theoretical value on the DI1 curve and the Z-spread over it.
    const ENGINE_KEY = "pbb.bond.engine";
    let engine = load<string>(ENGINE_KEY, "internal");
    const engSel = el("select", { class: "field", title: t("Motor interno (tabela STN) ou QuantLib (valor teórico na curva DI1, Z-spread)", "In-house engine (STN table) or QuantLib (theoretical value on the DI1 curve, Z-spread)") },
      el("option", { value: "internal", selected: engine === "internal" }, t("interno (STN)", "in-house (STN)")),
      el("option", { value: "quantlib", selected: engine === "quantlib" }, "QuantLib")) as HTMLSelectElement;
    const engLab = el("label", { style: { display: "none" } }, t("Motor", "Engine"), engSel);
    engSel.addEventListener("change", () => { engine = engSel.value; save(ENGINE_KEY, engine); calc(); });
    void import("../packs").then(({ missingFor }) => missingFor(["pricing"])).then((miss) => {
      if (!miss.length) engLab.style.display = "";
      else if (engine === "quantlib") { engine = "internal"; engSel.value = "internal"; }
    });
    kindSel.addEventListener("change", () => { mat.value = defaultMaturity(kindSel.value, mat.value.slice(0, 4)); calc(); });
    const form = el("div", { class: "form" },
      el("label", {}, t("Título", "Bond"), kindSel),
      el("label", {}, t("Vencimento", "Maturity"), mat),
      el("label", {}, t("Taxa % a.a.", "Rate % p.a."), rate),
      el("label", {}, t("ou preço (PU / cotação %)", "or price (PU / quote %)"), price),
      el("label", {}, t("Liquidação (padrão D+1)", "Settlement (default T+1)"), settle),
      el("label", {}, "VNA (NTN-B/LFT)", vna),
      engLab,
      el("button", { class: "btn primary", onclick: () => calc() }, t("Calcular", "Price")));
    v.body.replaceChildren(form, out);
    form.addEventListener("keydown", (e) => e.key === "Enter" && calc());

    async function calc() {
      out.replaceChildren(el("div", { class: "skeleton" }, el("div"), el("div")));
      if (engine === "quantlib") {
        try {
          const r = await api(`/api/qlbond?${qs({ market: "br", kind: kindSel.value, maturity: mat.value, rate: price.value ? undefined : rate.value,
                                                pu: price.value || undefined, settle: settle.value || undefined, vna: vna.value || undefined,
                                                real_rate: kindSel.value.startsWith("NTN-B") ? rate.value : undefined, curve: "di" })}`, { signal: v.signal });
          const { renderQlBond } = await import("./pricing");
          renderQlBond(v, out, r);
          v.status({ source: "QuantLib", event: r.curve?.date, base: t("valor teórico na curva DI1 — não é BVAL", "theoretical value on the DI1 curve — not BVAL"),
                     badge: "manual", badgeText: t("cálculo", "calc") });
        } catch (e) {
          out.replaceChildren(el("div", { class: "err" }, String((e as Error).message)));
        }
        return;
      }
      try {
        // NTN-B/LFT: with no VNA typed, use the worker's VNA (IPCA/Selic chained, projection labelled).
        const vi = ["NTN-B", "NTN-B-P", "LFT"].includes(kindSel.value) && !vna.value
          ? await api(`/api/vna?${qs({ kind: kindSel.value, settle: settle.value || undefined })}`, { signal: v.signal }).catch(() => null) : null;
        if (vi?.vna != null) vna.placeholder = `${vi.vna} (${vi.projection?.label ?? vi.index_source})`;
        const r = await api(`/api/bond?${qs({ kind: kindSel.value, maturity: mat.value, rate: price.value ? undefined : Number(rate.value) / 100,
                                             price: price.value || undefined, settle: settle.value || undefined,
                                             vna: vna.value || vi?.vna || undefined })}`, { signal: v.signal });
        renderBond(v, out, r);
        if (price.value) rate.value = (r.rate * 100).toFixed(4);
      } catch (e) {
        out.replaceChildren(el("div", { class: "err" }, String((e as Error).message)));
      }
    }
    calc();
  },
});

function renderBond(v: View, out: HTMLElement, r: any) {
  const perVna = r.kind !== "LTN" && r.kind !== "NTN-F";
  const flowCols: Col<any>[] = [
    { key: "date", label: t("Data", "Date"), fmt: date },
    { key: "du", label: "DU", num: true },
    { key: "t", label: "DU/252", num: true, fmt: (x) => num(x, 6) },
    { key: "cf", label: perVna ? t("Fluxo (% VNA)", "Flow (% VNA)") : t("Fluxo (R$)", "Flow (R$)"), num: true, fmt: (x) => num(x, 6) },
    { key: "pv", label: t("Valor presente", "Present value"), num: true, fmt: (x) => num(x, 6) },
  ];
  const base = r.scenarios.find((s: any) => s.bp === 0).value;
  const scen: Col<any>[] = [
    { key: "bp", label: "Δ bp", num: true, fmt: (x) => (x > 0 ? `+${x}` : String(x)) },
    { key: "rate", label: t("Taxa", "Rate"), num: true, raw: (s) => r.rate + s.bp / 1e4, fmt: (_, s) => pct(r.rate + s.bp / 1e4, 4) },
    { key: "value", label: perVna ? t("Cotação %", "Quote %") : "PU", num: true, fmt: (x) => num(x, 6) },
    { key: "chg", label: "Δ%", num: true, raw: (s) => s.value / base - 1, fmt: (_, s) => pct(s.value / base - 1, 3) },
  ];
  out.replaceChildren(
    el("div", { class: "cols" },
      el("dl", { class: "kv" },
        el("dt", {}, t("Taxa", "Rate")), el("dd", {}, pct(r.rate, 4)),
        el("dt", {}, "PU"), el("dd", { style: { color: "var(--accent)", fontSize: "var(--fs-md)" } }, r.pu != null ? `R$ ${num(r.pu, 6)}` : t("— (informe o VNA)", "— (enter VNA)")),
        el("dt", {}, t("Cotação", "Quote")), el("dd", {}, r.quote != null ? `${num(r.quote, 4)}%` : "—"),
        el("dt", {}, "DU"), el("dd", {}, String(r.du)),
        el("dt", {}, t("Liquidação", "Settlement")), el("dd", {}, date(r.settle))),
      el("dl", { class: "kv" },
        el("dt", {}, t("Duration Macaulay", "Macaulay duration")), el("dd", {}, `${num(r.macaulay, 4)} ${t("anos", "yrs")}`),
        el("dt", {}, t("Duration modificada", "Modified duration")), el("dd", {}, num(r.modified, 4)),
        el("dt", {}, "DV01"), el("dd", {}, perVna && r.pu == null ? `${num(r.dv01, 6)} (% VNA)` : `R$ ${num(r.dv01, 6)}`),
        el("dt", {}, t("Truncamento", "Truncation")), el("dd", { class: "muted" }, t("PU 6 casas · cotação 4 casas", "PU 6 dp · quote 4 dp")))),
    el("div", { class: "cols cols-wide" }, el("div", { class: "cols-cell" }, table(r.flows, flowCols)), el("div", { class: "cols-cell" }, table(r.scenarios, scen))),
  );
  v.setExport(() => tableExport(`${r.kind}_${r.maturity}_fluxos`, r.flows, flowCols));
  v.status({ source: t("motor interno DU/252 (calendário nacional)", "in-house DU/252 engine (national calendar)"), event: r.settle,
             base: r.method === "simple"
               ? t("método legado (simple): não é a tabela STN, pode diferir centavos do Tesouro Direto", "legacy method (simple): not the STN table, can differ by cents from Tesouro Direto")
               : t("método STN: bate com exemplos da STN e PUs do Tesouro Direto (LTN/NTN-F/NTN-B/NTN-B-P); LFT pela taxa implícita; VNA pode ser projeção",
                   "STN method: matches STN examples and Tesouro Direto PUs (LTN/NTN-F/NTN-B/NTN-B-P); LFT via implied rate; VNA may be a projection"),
             badge: "manual", badgeText: t("cálculo", "calc") });
}

// ------------------------------------------------------------------ SCREEN
// Column headers for the screen's metric identifiers: [label pt, label en, definition pt, definition en].
const SCREEN_LABELS: Record<string, [string, string, string, string]> = {
  receita: ["Receita", "Revenue", "receita líquida", "net revenue"],
  lucro_bruto: ["Lucro bruto", "Gross profit", "lucro bruto", "gross profit"],
  ebit: ["EBIT", "EBIT", "resultado antes do resultado financeiro e dos tributos", "earnings before financial result and taxes"],
  lucro_liq: ["Lucro líq.", "Net income", "lucro líquido consolidado", "consolidated net income"],
  ativo: ["Ativo", "Assets", "ativo total", "total assets"],
  pl: ["PL", "Equity", "patrimônio líquido", "shareholders' equity"],
  caixa: ["Caixa", "Cash", "caixa e equivalentes", "cash and equivalents"],
  divida_liq: ["Dív. líq.", "Net debt", "empréstimos CP+LP − caixa − aplicações (negativo = caixa líquido)", "ST+LT borrowings − cash − investments (negative = net cash)"],
  margem_bruta: ["Margem bruta", "Gross margin", "lucro bruto / receita", "gross profit / revenue"],
  margem_ebit: ["Margem EBIT", "EBIT margin", "EBIT / receita", "EBIT / revenue"],
  margem_liq: ["Margem líq.", "Net margin", "lucro líquido / receita", "net income / revenue"],
  roe: ["ROE", "ROE", "lucro líquido / PL", "net income / equity"],
  roa: ["ROA", "ROA", "lucro líquido / ativo", "net income / assets"],
  dl_pl: ["Dív. líq./PL", "Net debt/Equity", "dívida líquida / PL (negativo = caixa líquido)", "net debt / equity (negative = net cash)"],
  dl_ebit: ["Dív. líq./EBIT", "Net debt/EBIT", "dívida líquida / EBIT (negativo = caixa líquido ou EBIT negativo)", "net debt / EBIT (negative = net cash or negative EBIT)"],
  // SCORE metrics (fscores.screen_metrics, same numbers as SCORE; financials and missing inputs stay empty)
  piotroski: ["Piotroski F", "Piotroski F", "testes aprovados entre os calculáveis (ver piotroski_max; abra SCORE para os componentes)", "tests passed among the computable ones (see piotroski_max; open SCORE for the components)"],
  piotroski_max: ["F calc.", "F comp.", "testes Piotroski calculáveis (9 com a DFP do ano anterior)", "computable Piotroski tests (9 with the previous year's DFP)"],
  altman_z: ["Altman Z''-EMS", "Altman Z''-EMS", "3,25 + Z'' (PL contábil); seguro > 5,85, aflição < 4,35", "3.25 + Z'' (book equity); safe > 5.85, distress < 4.35"],
  beneish_m: ["Beneish M", "Beneish M", "modelo de 8 variáveis; M > −1,78 = sinal de manipulação", "8-variable model; M > −1.78 = manipulation flag"],
  beneish_flag: ["Beneish ⚑", "Beneish ⚑", "1 = M > −1,78 (sinal), 0 = abaixo", "1 = M > −1.78 (flag), 0 = below"],
};

register({
  name: "SCREEN",
  title: ["Screening de companhias", "Company screen"],
  aliases: ["EQS"],
  usage: "SCREEN <expressão>   ex.: SCREEN roe > 15% and dl_ebit < 2",
  help: [
    "Filtra todas as companhias abertas com DFP consolidada no ano (CVM). Métricas: receita, lucro_bruto, ebit, lucro_liq, ativo, pl, caixa, divida_liq, margem_bruta, margem_ebit, margem_liq, roe, roa, dl_pl, dl_ebit; scores do SCORE: piotroski (testes aprovados), piotroski_max (testes calculáveis), altman_z (Z''-EMS), beneish_m, beneish_flag (1 = M > −1,78) — vazios para financeiras. Operadores: < <= > >= = != and or not + - * / e %. Cada critério mostra a cobertura; a política para dados ausentes é explícita (excluir ou reprovar). Ordene com 'roe' (crescente) ou '-roe' (decrescente).",
    "Screens every listed company with a consolidated DFP for the year (CVM). Metrics: receita, lucro_bruto, ebit, lucro_liq, ativo, pl, caixa, divida_liq, margem_bruta, margem_ebit, margem_liq, roe, roa, dl_pl, dl_ebit; SCORE scores: piotroski (tests passed), piotroski_max (computable tests), altman_z (Z''-EMS), beneish_m, beneish_flag (1 = M > −1.78) — empty for financials. Operators: < <= > >= = != and or not + - * / and %. Each criterion shows coverage; missing-data policy is explicit (exclude or fail). Sort with 'roe' (asc) or '-roe' (desc).",
  ],
  render(v) {
    const expr = el("input", { class: "field wide", value: v.ctx.tails.join(" ").toLowerCase() || "roe > 15% and margem_liq > 10% and dl_ebit < 2",
                               "aria-label": t("Expressão", "Expression") }) as HTMLInputElement;
    const thisYear = new Date().getFullYear();
    const year = el("select", { class: "field" }, [1, 2, 3].map((k) => el("option", { value: thisYear - k }, String(thisYear - k)))) as HTMLSelectElement;
    const policy = el("select", { class: "field", title: t("Dados ausentes", "Missing data") },
      el("option", { value: "exclude" }, t("ausente: excluir", "missing: exclude")),
      el("option", { value: "fail" }, t("ausente: reprovar", "missing: fail"))) as HTMLSelectElement;
    const sort = el("input", { class: "field", value: "-roe", style: { width: "90px" }, title: t("Ordenação", "Sort") }) as HTMLInputElement;
    const go = el("button", { class: "btn primary", onclick: () => runScreen() }, t("Executar", "Run"));
    const portfolio = v.ctx.tails.includes("PORT");
    const ranges = [["marketCap", t("Valor de mercado", "Market cap")], ["trailingPE", "P/L"],
      ["dividendYield", "DY"], ["returnOnEquity", "ROE"], ["lastPrice", t("Preço", "Price")]];
    const fields = ranges.flatMap(([key, label]) => ["Min", "Max"].map((bound) => {
      const name = `${label} ${bound.toLowerCase()}`;
      return [key + bound, el("input", { class: "field", type: "number", step: "any",
        placeholder: name, "aria-label": name }) as HTMLInputElement] as const;
    }));
    v.tool.replaceChildren(...(portfolio ? [] : [expr, year, policy, sort, go]),
      el("button", { class: "chip", "aria-pressed": String(portfolio),
        onclick: () => v.retail(portfolio ? [] : ["PORT"]) }, t("Carteira", "Portfolio")),
      ...fields.map(([, field]) => field),
      el("button", { class: "btn", onclick: () => void marketScreen() }, t("Triar mercado", "Screen market")));

    async function marketScreen() {
      loading(v, "brapi");
      try {
        const ranges = Object.fromEntries(fields.filter(([, field]) => field.value).map(([key, field]) => [key, field.value]));
        const d = await api(`/api/stocks/screener?${qs({ ...ranges, scope: portfolio ? "portfolio" : undefined })}`, { signal: v.signal });
        const cols: Col<any>[] = [{ key: "symbol", label: t("Ativo", "Security") },
          { key: "name", label: t("Companhia", "Company") }, ...fields.filter(([key]) => key.endsWith("Min"))
            .map(([key, field]) => ({ key: key.slice(0, -3), label: field.placeholder.replace(/ min$/, ""), num: true }))];
        const rows = d.results.map((r: any) => ({ ...r, ...r.metrics, lastPrice: r.quote?.lastPrice, marketCap: r.quote?.marketCap }));
        v.body.replaceChildren(el("div", { class: "note" }, `${rows.length} / ${d.pagination.total} | brapi`),
          table(rows, cols, { sortable: true, onRow: (r) => v.run(`${r.symbol} DESC`) }));
        v.setList?.(() => listOf("EQS", t("EQS — triagem de mercado", "EQS — market screen"), rows, (r: any) => r.symbol, "equity", (r: any) => r.name));
      } catch (e) {
        showError(v, e);
      }
    }
    expr.addEventListener("keydown", (e) => e.key === "Enter" && runScreen());

    async function runScreen() {
      loading(v, t("CVM DFP (download único do ano)", "CVM DFP (one-off yearly download)"));
      try {
        const d = await api(`/api/screen?${qs({ expr: expr.value, year: year.value, policy: policy.value, sort: sort.value })}`, { signal: v.signal });
        if (!d.universe) return emptyState(v, "Universo vazio para o ano", "Empty universe for the year");
        const used = d.metrics.filter((m: string) => expr.value.toLowerCase().includes(m));
        const show = [...new Set([...used, ...(used.includes("piotroski") ? ["piotroski_max"] : []), "receita", "lucro_liq", "roe", "margem_liq", "dl_ebit"])];
        const ratio = (m: string) => /margem|roe|roa/.test(m);
        const cols: Col<any>[] = [
          { key: "name", label: t("Companhia", "Company") },
          { key: "ticker", label: "Ticker", fmt: (x: string | null) => x ?? "—" },
          { key: "cd_cvm", label: "CVM", num: true },
          ...show.map((m) => ({ key: m, label: SCREEN_LABELS[m] ? t(SCREEN_LABELS[m][0], SCREEN_LABELS[m][1]) : m,
            headTitle: SCREEN_LABELS[m] ? `${m}: ${t(SCREEN_LABELS[m][2], SCREEN_LABELS[m][3])}` : m, num: true, fmt: (x: number) => (ratio(m) ? pct(x) : /dl_|altman_z|beneish_m/.test(m) ? num(x, 2) : /piotroski|beneish_flag/.test(m) ? num(x, 0) : big(x)) })),
          { key: "available_at", label: t("Disponível", "Available"), fmt: date },
        ];
        v.body.replaceChildren(
          el("div", { class: "chips", style: { padding: "6px 8px" } },
            el("span", { class: "covchip" }, `${d.matches} / ${d.universe} ${t("companhias", "companies")} · DFP ${d.year}`),
            ...d.coverage.map((c: any) => el("span", { class: "covchip", title: t("Cobertura do critério", "Criterion coverage") },
              `${c.criterion}: ${c.available}/${c.total}`)),
            d.excluded_missing ? el("span", { class: "covchip" }, `${d.excluded_missing} ${t("excluídas por dado ausente", "excluded for missing data")}`) : null),
          table(d.results, cols, { sortable: true, onRow: (r) => v.run(`SCREEN.OPEN ${r.cd_cvm}`) }));
        v.setExport(() => tableExport(`screen_${d.year}`, d.results, cols));
        // The list handle drags the companies' main tickers (the worker adds them from the security table).
        v.setList?.(() => d.results.some((r: any) => r.ticker)
          ? listOf("EQS", `EQS ${expr.value} · DFP ${d.year}`, d.results, (r: any) => r.ticker, "equity", (r: any) => r.name) : null);
        v.status({ source: "CVM DFP (consolidado)", event: `${d.year}-12-31`, base: `${t("política", "policy")}: ${d.policy}`,
                   badge: "fresh", badgeText: t("PIT por DT_RECEB", "PIT via DT_RECEB") });
      } catch (e) {
        showError(v, e);
      }
    }
    if (portfolio) void marketScreen();
    else runScreen();
  },
});

// Opening a screen row: find a ticker for the CVM code and show DESC.
register({
  name: "SCREEN.OPEN",
  title: ["Abrir companhia", "Open company"],
  usage: "(interno)",
  help: ["Abre a companhia selecionada no screening.", "Opens the company selected in the screen."],
  async render(v) {
    const cd = v.ctx.tails[0];
    try {
      const d = await api(`/api/search?q=${encodeURIComponent(cd)}`);
      const hit = d.items?.[0];
      if (hit) v.run(`${hit.ticker} DESC`);
      else emptyState(v, `Sem ticker negociado para CVM ${cd}`, `No traded ticker for CVM ${cd}`);
    } catch (e) {
      showError(v, e);
    }
  },
});
