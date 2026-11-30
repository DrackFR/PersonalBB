// brapi v2 company screens: SEGM (revenue sources by activity: per company, compare within an activity, the activity
// tree, the portfolio's economic exposure), OWNN (ownership network graph; Carteira: who controls the held companies)
// and FDMT (fundamentals table of typed tickers or of the portfolio). Worker: company.py. Styles: companyv2.css.
import { api, qs } from "../api";
import { register } from "../command";
import { big, date, num, pct, t } from "../format";
import type { View } from "../types";
import { el, emptyState, fill, loading, showError, sourceBadge, table, tableExport, type Col } from "../ui";
import { ownBar, ownCard, ownCards, ownHead, ownSect, ownTable, segOf } from "./ownkit";
import "./ownership.css";
import "./companyv2.css";

const p1 = (x: number | null | undefined, d = 1) => (x == null ? null : pct(x, d));
const PORT_WORDS = ["PORT", "CARTEIRA"];
const isPort = (tails: string[]) => tails.some((x) => PORT_WORDS.includes(x.toUpperCase()));
const tickersOf = (tails: string[]) => tails.map((x) => x.toUpperCase()).filter((x) => /^[A-Z0-9]{4}\d{1,2}[A-Z]?$/.test(x));
const SERIES = ["var(--series-1)", "var(--series-2)", "var(--series-3)", "var(--series-4)", "var(--series-5)", "var(--series-6)", "var(--series-7)", "var(--series-8)"];

/** Which source answered: "brapi" (accent) or the original source after a fallback (warn, the reason in the tooltip). */
function srcTag(d: any): HTMLElement | null {
  if (d?.source_used === "fallback") {
    return el("span", { class: "badge warn", title: `${t("brapi indisponível; fonte original", "brapi unavailable; original source")}: ${d.brapi_error ?? ""}` }, t("fallback", "fallback"));
  }
  return el("span", { class: "badge info", title: t("Dados da brapi v2", "brapi v2 data") }, "brapi");
}

function portNote(d: any): HTMLElement | null {
  const p = d?.portfolio;
  if (!p) return null;
  const bits = [t(`Pesos da carteira do LEDGER pelo último fechamento (como EXPO), ações da B3: ${p1(p.covered_weight) ?? "—"} do valor investido`,
                  `LEDGER portfolio weights at the last close (as EXPO), B3 stocks: ${p1(p.covered_weight) ?? "—"} of the invested value`)];
  if (p.excluded?.length) bits.push(t(`fora: ${p.excluded.join(", ")}`, `left out: ${p.excluded.join(", ")}`));
  if (p.unpriced?.length) bits.push(t(`sem preço: ${p.unpriced.join(", ")}`, `no price: ${p.unpriced.join(", ")}`));
  return el("div", { class: "note" }, bits.join(" · "));
}

/** An element with CSS custom properties set (el's style object does not take `--x`). */
function vars<T extends HTMLElement>(node: T, props: Record<string, string>): T {
  for (const [k, x] of Object.entries(props)) node.style.setProperty(k, x);
  return node;
}

const errNotes = (errs: any) => {
  const list: string[] = Array.isArray(errs) ? errs : Object.entries(errs ?? {}).map(([k, x]) => `${k}: ${x}`);
  return list.map((e) => el("div", { class: "note warn" }, e));
};

// ------------------------------------------------------------------ SEGM

register({
  name: "SEGM",
  title: ["Fontes de receita", "Revenue sources"],
  tails: ["PORT", "CARTEIRA", "LIST", "ATV", "Q", "N1", "N2", "N3"],
  aliases: ["REVS"],
  usage: "SEGM <TICKER…> | SEGM PORT [N1|N2|N3] | SEGM ATV <atividade> | SEGM LIST",
  examples: ["SEGM PETR4", "SEGM PETR4 VALE3", "SEGM PORT", "SEGM ATV energy.electricity", "SEGM LIST"],
  help: [
    "Fontes de receita pela brapi v2: a receita por segmento como cada empresa publica (DFP; 10-K/20-F para BDRs), com o crescimento sobre o ano anterior e o link do documento, e a soma por atividade padronizada (parte de cada atividade na soma dos segmentos, que pode incluir vendas entre segmentos). Q mostra os trimestres (receita dos 3 meses). ATV <código> compara todos os emissores de uma atividade e das filhas pelo crescimento (os valores ficam na moeda de cada emissor; bancos e seguradoras não entram). LIST mostra a árvore de atividades (clique para comparar). PORT (Carteira) calcula a exposição econômica da carteira do LEDGER: Σ peso × parte de cada atividade na receita da empresa (fundos: pela carteira informada à CVM), com N1–N3 agregando no nível da árvore. Plano Startup/Pro da brapi (PETR4, VALE3, ITUB4 e MGLU3 são livres).",
    "Revenue sources from brapi v2: revenue by segment as each company reports it (DFP; 10-K/20-F for BDRs), with growth over the prior year and the document link, and the sum by standard activity (each activity's share of the segment sum, which may include inter-segment sales). Q shows the quarters (3-month revenue). ATV <code> compares every issuer of an activity and its children by growth (values stay in each issuer's currency; banks and insurers are left out). LIST shows the activity tree (click to compare). PORT (Portfolio) computes the LEDGER portfolio's economic exposure: Σ weight × each activity's share of the company's revenue (funds: through the portfolio filed with CVM), N1–N3 aggregating at that tree level. brapi Startup/Pro plan (PETR4, VALE3, ITUB4 and MGLU3 are free).",
  ],
  async render(v) {
    const tails = v.ctx.tails;
    const up = tails.map((x) => x.toUpperCase());
    const ai = up.indexOf("ATV");
    const activity = ai >= 0 ? (tails[ai + 1] ?? "").toLowerCase() : "";
    const mode = isPort(tails) ? "port" : ai >= 0 ? "cmp" : up.includes("LIST") ? "list" : "co";
    const tickers = tickersOf(tails.filter((_, i) => i !== ai + 1)).filter((x) => !["N1", "N2", "N3"].includes(x));
    const level = Number(up.find((x) => /^N[1-3]$/.test(x))?.slice(1) ?? 0);
    const quarterly = up.includes("Q");
    const go = (words: string[]) => v.retail(words);
    v.tool.replaceChildren(segOf([
      { label: t("Empresas", "Companies"), on: mode === "co", run: () => go(tickers.length ? tickers : ["PETR4"]) },
      { label: t("Carteira", "Portfolio"), on: mode === "port", run: () => go(["PORT"]), title: t("Exposição da carteira do LEDGER por atividade", "LEDGER portfolio exposure by activity") },
      { label: t("Comparar atividade", "Compare activity"), on: mode === "cmp", run: () => go(["ATV", activity || "energy.electricity"]) },
      { label: t("Atividades", "Activities"), on: mode === "list", run: () => go(["LIST"]) },
    ]), ...(mode === "port" ? [el("span", { class: "tb-sep" }), segOf([0, 1, 2, 3].map((n) => ({
      label: n ? `N${n}` : t("Completa", "Full"), on: level === n, run: () => go(["PORT", ...(n ? [`N${n}`] : [])]),
      title: t("Nível da árvore de atividades (N1 = setor amplo)", "Level of the activity tree (N1 = broad sector)") })))]
      : mode === "co" ? [el("span", { class: "tb-sep" }), segOf([
        { label: t("Anual", "Annual"), on: !quarterly, run: () => go(tickers) },
        { label: t("Trimestral", "Quarterly"), on: quarterly, run: () => go([...tickers, "Q"]) }])] : []));
    loading(v, "brapi v2");
    try {
      if (mode === "port") return renderExposure(v, await api(`/api/revenue-sources/exposure?${qs({ level: level || undefined })}`, { signal: v.signal }), level);
      if (mode === "cmp") {
        if (!activity) return emptyState(v, "Informe o código da atividade", "Enter the activity code", ["SEGM LIST", "SEGM ATV energy.electricity"]);
        return renderCompare(v, await api(`/api/revenue-sources/compare?${qs({ activity })}`, { signal: v.signal }));
      }
      if (mode === "list") return renderActivities(v, await api("/api/revenue-sources/activities", { signal: v.signal }));
      if (!tickers.length) return emptyState(v, "Informe um ou mais tickers", "Enter one or more tickers", ["SEGM PETR4", "SEGM PORT"]);
      return renderCompanies(v, await api(`/api/revenue-sources?${qs({ symbols: tickers.join(","), period: quarterly ? "quarterly" : undefined })}`, { signal: v.signal }), quarterly);
    } catch (e) {
      showError(v, e);
    }
  },
});

function actBar(acts: any[], title: string, note: string | null): HTMLElement | null {
  return ownBar(title, note, acts.slice(0, 8).map((a, i) => ({ label: a.activityLabel ?? a.label ?? a.activity, value: a.share ?? a.weight, color: SERIES[i % SERIES.length] })),
    (x) => p1(x) ?? "—");
}

function renderCompanies(v: View, d: any, quarterly: boolean) {
  const res: any[] = d.results ?? [];
  if (!res.length) return emptyState(v, "A brapi não tem fontes de receita para estes tickers", "brapi has no revenue sources for these tickers", ["SEGM PETR4"]);
  v.subtitle(res.map((r) => r.symbol).join(", "));
  const segCols: Col<any>[] = [
    { key: "member", label: t("Segmento (como publicado)", "Segment (as reported)"), title: (r) => `${r.member}\n${r.activityLabel ?? ""} (${r.activity}) · ${r.scope ?? ""}` },
    { key: "activityLabel", label: t("Atividade", "Activity"), title: (r) => r.activity },
    { key: "value", label: t("Receita", "Revenue"), num: true, width: "92px", fmt: (x) => (x == null ? null : big(x)) },
    { key: "quarterValue", label: t("3 meses", "3 months"), num: true, width: "92px", fmt: (x) => (x == null ? null : big(x)) },
    { key: "growth", label: t("Cresc.", "Growth"), num: true, width: "72px", fmt: (x) => p1(x), heat: true },
    { key: "growthExConstruction", label: t("Cresc. s/ constr.", "Growth ex-constr."), num: true, width: "88px", fmt: (x) => p1(x),
      headTitle: t("Crescimento sem a receita de construção de concessões", "Growth without concession construction revenue") },
    { key: "flags", label: "", width: "60px", fmt: (x) => (x?.length ? x.join(" ") : null) },
    { key: "src", label: "", width: "28px", fmt: (_, r) => (r.source?.url ? el("a", { href: r.source.url, target: "_blank", rel: "noopener noreferrer",
      title: `${r.source.form ?? ""} ${r.source.page ? `p. ${r.source.page}` : ""}` }, "↗") : null) },
  ];
  const blocks: (HTMLElement | null)[] = [];
  const exportRows: any[] = [];
  for (const r of res) {
    const periods: any[] = quarterly ? (r.quarters ?? []) : (r.years ?? []);
    const cur = periods[0];
    const facts: [string, string | null][] = [[t("Tipo", "Type"), r.type ?? null],
      [quarterly ? t("Período", "Period") : t("Exercício", "Fiscal year"), cur ? (quarterly ? `${cur.quarter}T${String(cur.fiscalYear).slice(2)} (${cur.months}m)` : String(cur.fiscalYear)) : null],
      [t("Soma dos segmentos", "Segment sum"), cur?.segmentsTotal == null ? null : `${cur.currency ?? ""} ${big(cur.segmentsTotal)}`],
      [t("Conferência", "Check"), cur?.totalCheck ? (cur.totalCheck.verified ? t("confere com a receita total", "matches total revenue") : t("não confere", "does not match")) : null]];
    blocks.push(ownHead(r.symbol, r.name, facts));
    if (!cur) {
      blocks.push(el("div", { class: "empty" }, r.lookThrough ? t("Fundo: veja a exposição pela carteira abaixo", "Fund: see the look-through exposure below") : t("Sem segmentos publicados", "No reported segments")));
    } else {
      if (cur.status && cur.status !== "ok") blocks.push(el("div", { class: "note warn" }, `status: ${cur.status}`));
      if (!quarterly) blocks.push(actBar(cur.activities ?? [], t("Receita por atividade", "Revenue by activity"), t("parte da soma dos segmentos", "share of the segment sum")));
      blocks.push(ownTable(table(cur.segments ?? [], segCols, { fit: true })));
      for (const s of cur.segments ?? []) exportRows.push({ symbol: r.symbol, period: quarterly ? cur.periodEnd : cur.fiscalYear, ...s });
      if (!quarterly && periods.length > 1) {
        const hist = periods.slice(0, 6).map((y: any) => ({ year: y.fiscalYear, total: y.segmentsTotal, ...Object.fromEntries((y.activities ?? []).map((a: any) => [a.activity, a.share])) }));
        const acts = [...new Set(periods.slice(0, 6).flatMap((y: any) => (y.activities ?? []).map((a: any) => a.activity)))].slice(0, 6) as string[];
        const label = (code: string) => periods.flatMap((y: any) => y.activities ?? []).find((a: any) => a.activity === code)?.activityLabel ?? code;
        blocks.push(ownSect(t("Histórico (parte de cada atividade)", "History (share of each activity)")),
          ownTable(table(hist, [{ key: "year", label: t("Exercício", "Year"), width: "70px" },
            { key: "total", label: t("Soma", "Sum"), num: true, width: "90px", fmt: (x) => (x == null ? null : big(x)) },
            ...acts.map((a): Col<any> => ({ key: a, label: label(a), num: true, fmt: (x) => p1(x) }))], { fit: true, kit: false })));
      }
    }
    if (r.lookThrough?.activities?.length) {
      const lt = r.lookThrough;
      blocks.push(actBar(lt.activities, t("Exposição pela carteira do fundo", "Exposure through the fund's portfolio"),
        t(`carteira de ${date(lt.referenceDate)} · cobertura ${p1(lt.coverage) ?? "—"}`, `portfolio of ${date(lt.referenceDate)} · coverage ${p1(lt.coverage) ?? "—"}`)));
    }
  }
  fill(v.body, el("div", { class: "own-src" }, srcTag(d)), ...errNotes(d.errors),
    d.missing?.length ? el("div", { class: "note warn" }, t(`Sem dados: ${d.missing.join(", ")}`, `No data: ${d.missing.join(", ")}`)) : null,
    ...blocks, el("div", { class: "note" }, t("Valores na moeda de cada emissor. Atividades: código padronizado da brapi (SEGM LIST).", "Values in each issuer's currency. Activities: brapi's standard code (SEGM LIST).")));
  v.setExport(() => tableExport("fontes_receita", exportRows, [{ key: "symbol", label: "Ticker" }, { key: "period", label: t("Período", "Period") }, ...segCols.filter((c) => c.key !== "src")]));
  v.status({ source: d.source ?? "brapi v2", ingested: d.ingested_at, base: t("receita por segmento, moeda do emissor", "revenue by segment, issuer currency"),
             ...sourceBadge(d.source, d.ingested_at, 60 * 24 * 2, d.stale) });
}

function renderCompare(v: View, d: any) {
  const a = d.activity ?? {};
  v.subtitle(a.label ?? a.code);
  const rows: any[] = (d.issuers ?? []).map((x: any) => ({ ...x, basis: x.years?.[0]?.basis, flags: x.years?.[0]?.flags, segments: x.years?.[0]?.segments }));
  const years = [...new Set((d.issuers ?? []).flatMap((x: any) => (x.years ?? []).map((y: any) => y.fiscalYear)))].sort().reverse().slice(1, 4) as number[];
  const cols: Col<any>[] = [
    { key: "issuerCode", label: t("Emissor", "Issuer"), width: "70px", title: (r) => `${r.name} (${r.type})` },
    { key: "name", label: t("Nome", "Name") },
    { key: "latestYear", label: t("Exercício", "Year"), width: "64px" },
    { key: "latestValue", label: t("Receita", "Revenue"), num: true, width: "96px", fmt: (x, r) => (x == null ? null : `${r.currency === "BRL" ? "" : `${r.currency} `}${big(x)}`) },
    { key: "latestGrowth", label: t("Cresc.", "Growth"), num: true, width: "72px", fmt: (x) => p1(x), heat: true },
    ...years.map((y): Col<any> => ({ key: `g${y}`, label: `${t("Cresc.", "Growth")} ${y}`, num: true, width: "84px",
      raw: (r) => r.years?.find((z: any) => z.fiscalYear === y)?.growth, fmt: (_, r) => p1(r.years?.find((z: any) => z.fiscalYear === y)?.growth) })),
    { key: "basis", label: t("Base", "Basis"), width: "84px", fmt: (x) => (x === "exConstruction" ? t("s/ construção", "ex-constr.") : x ?? null) },
    { key: "flags", label: "", width: "70px", fmt: (x) => (x?.length ? x.join(" ") : null) },
  ];
  fill(v.body,
    ownHead(a.code ?? "", a.label, [["CNAE", a.cnae ?? null], [t("Emissores", "Issuers"), String(rows.length)],
      a.constructionRevenue ? [t("Receita de construção", "Construction revenue"), t("sim (crescimento sem ela)", "yes (growth without it)")] : null]),
    el("div", { class: "own-src" }, srcTag(d)),
    rows.length ? ownTable(table(rows, cols, { fit: true })) : el("div", { class: "empty" }, t("Nenhum emissor nesta atividade", "No issuer in this activity")),
    el("div", { class: "note" }, t("Ordenado pelo crescimento do último exercício. Compare o crescimento: os valores ficam na moeda de cada emissor. Receitas já contadas numa controlada listada ficam de fora.",
      "Ordered by the latest year's growth. Compare growth: values stay in each issuer's currency. Revenue already counted in a listed subsidiary is left out.")));
  v.setExport(() => tableExport(`atividade_${a.code}`, rows, cols));
  v.status({ source: d.source ?? "brapi v2", ingested: d.ingested_at, base: t("crescimento a/a por emissor", "YoY growth by issuer"), ...sourceBadge(d.source, d.ingested_at, 60 * 24 * 2, d.stale) });
}

function renderActivities(v: View, d: any) {
  const acts: any[] = d.activities ?? [];
  const depthOf = (c: string) => c.split(".").length - 1;
  const ordered = [...acts].sort((x, y) => (x.code < y.code ? -1 : 1));
  const cols: Col<any>[] = [
    { key: "label", label: t("Atividade", "Activity"), fmt: (x, r) => el("span", { class: r.comparable ? "own-name" : "",
      onclick: r.comparable ? () => v.run(`SEGM ATV ${r.code}`) : undefined }, `${"  ".repeat(depthOf(r.code))}${depthOf(r.code) ? "└ " : ""}${x}`),
      title: (r) => (r.comparable ? t("Clique para comparar os emissores", "Click to compare the issuers") : t("Bancos e seguradoras: sem comparação", "Banks and insurers: not compared")) },
    { key: "code", label: t("Código", "Code"), width: "220px" },
    { key: "cnae", label: "CNAE", width: "80px" },
    { key: "constructionRevenue", label: t("Constr.", "Constr."), width: "60px", fmt: (x) => (x ? "✓" : null),
      headTitle: t("Concessões que registram receita de construção", "Concessions that book construction revenue") },
  ];
  fill(v.body, el("div", { class: "own-src" }, srcTag(d)), ownTable(table(ordered, cols, { fit: true, kit: false })));
  v.setExport(() => tableExport("atividades_receita", ordered, cols));
  v.status({ source: d.source ?? "brapi v2", ingested: d.ingested_at, base: `${acts.length} ${t("atividades", "activities")}`, ...sourceBadge(d.source, d.ingested_at, 60 * 24 * 7, d.stale) });
}

function renderExposure(v: View, d: any, level: number) {
  v.subtitle(t("Carteira", "Portfolio"));
  const acts: any[] = d.activities ?? [];
  if (!acts.length) {
    fill(v.body, portNote(d), ...errNotes(d.errors));
    return v.body.append(el("div", { class: "empty" }, t("Nenhuma posição com fontes de receita na brapi", "No holding with revenue sources at brapi")));
  }
  const cols: Col<any>[] = [
    { key: "label", label: t("Atividade", "Activity"), title: (r) => r.activity,
      fmt: (x, r) => el("span", { class: "own-name", onclick: () => v.run(`SEGM ATV ${r.activity}`) }, x) },
    { key: "weight", label: t("Exposição", "Exposure"), num: true, width: "84px", fmt: (x) => p1(x) },
    { key: "bar", label: "", width: "140px", fmt: (_, r) => vars(el("span", { class: "cv2-bar" }), { "--w": `${Math.min(100, (r.weight / acts[0].weight) * 100)}%` }) },
    { key: "holdings", label: t("Principais posições", "Top holdings"), fmt: (x) => (x ?? []).slice(0, 4).map((h: any) => `${h.ticker} ${p1(h.weight)}`).join(" · ") },
  ];
  const hcols: Col<any>[] = [
    { key: "ticker", label: "Ticker", width: "70px", fmt: (x) => el("span", { class: "own-name", onclick: () => v.run(`SEGM ${x}`) }, x) },
    { key: "name", label: t("Nome", "Name") },
    { key: "weight", label: t("Peso", "Weight"), num: true, width: "70px", fmt: (x) => p1(x) },
    { key: "basis", label: t("Base", "Basis"), width: "150px", fmt: (x, r) => (!r.covered ? t("sem fontes de receita", "no revenue sources")
      : x?.kind === "look_through" ? t(`carteira ${date(x.date)} (${p1(x.coverage)})`, `portfolio ${date(x.date)} (${p1(x.coverage)})`) : `${t("exercício", "FY")} ${x?.year ?? "—"}`) },
    { key: "split", label: t("Atividades", "Activities"), fmt: (x) => (x ?? []).slice(0, 4).map((s: any) => `${s.activity} ${p1(s.share)}`).join(" · ") },
  ];
  const shares = [...acts.slice(0, 7).map((a, i) => ({ label: a.label, value: a.weight, color: SERIES[i % SERIES.length] })),
    { label: t("Não coberto", "Not covered"), value: d.uncovered_weight, color: "var(--border-strong)" }];
  fill(v.body,
    ownHead(t("Carteira", "Portfolio"), t("exposição econômica por atividade", "economic exposure by activity"), [
      [t("Coberto", "Covered"), p1(d.covered_weight)], [t("Nível", "Level"), level ? `N${level}` : t("completo", "full")],
      [t("Fonte", "Source"), srcTag(d)]]),
    portNote(d), ...errNotes(d.errors),
    ownBar(t("Exposição", "Exposure"), t("Σ peso × parte da atividade na receita", "Σ weight × activity share of revenue"), shares, (x) => p1(x) ?? "—"),
    ownTable(table(acts, cols, { fit: true })),
    ownSect(t("Posições", "Holdings")),
    ownTable(table(d.holdings ?? [], hcols, { fit: true, rowClass: (r) => (r.covered ? "" : "own-rest") })),
    el("div", { class: "note" }, (d.notes ?? []).join(" ")));
  v.setExport(() => tableExport("carteira_exposicao_atividade", acts.map((a) => ({ ...a, holdings: (a.holdings ?? []).map((h: any) => `${h.ticker} ${p1(h.weight)}`).join("; ") })),
    cols.filter((c) => c.key !== "bar")));
  v.status({ source: d.source ?? "brapi v2", ingested: d.ingested_at, base: t("peso da carteira (B3)", "portfolio weight (B3)"), ...sourceBadge(d.source, d.ingested_at, 60 * 24 * 2, d.stale) });
}

// ------------------------------------------------------------------ OWNN

const KIND: Record<string, [string, string, string]> = {
  company: ["Empresa", "Company", "var(--series-1)"], government: ["Governo", "Government", "var(--series-3)"],
  foreign: ["Estrangeiro", "Foreign", "var(--series-4)"], fund: ["Fundo", "Fund", "var(--series-2)"], person: ["Pessoa física", "Individual", "var(--series-6)"],
};

register({
  name: "OWNN",
  title: ["Rede de participações", "Ownership network"],
  tails: ["PORT", "CARTEIRA", "MKT", "PF", "D1", "D2", "D3", "D4"],
  aliases: ["REDE"],
  usage: "OWNN <TICKER> [D1–D4] [MIN=<%>] [PF] | OWNN MKT | OWNN PORT",
  examples: ["OWNN PETR4", "OWNN ITUB4 D3", "OWNN PORT"],
  help: [
    "Rede de participações pela brapi v2 (Formulário de Referência da CVM): quem detém a empresa (acima) e o que ela detém (abaixo), andando D1–D4 passos, ligações com pelo menos MIN=% do total ou do voto (padrão 5%; controladores entram sempre), pessoas físicas só com PF. Linhas grossas = controle. MKT mostra os maiores controladores do mercado (empresas listadas). PORT (Carteira) resume o controle das empresas da carteira do LEDGER — controlador, voto e total do controle, free float, tipo de controle (estatal, estrangeiro, pessoa física/família, empresa, fundo, difuso) e o peso da carteira em cada tipo; brapi primeiro, FRE da CVM se a brapi falhar. Plano Pro da brapi (PETR4, VALE3, ITUB4 e MGLU3 são livres).",
    "Ownership network from brapi v2 (CVM Reference Form): who holds the company (above) and what it holds (below), walking D1–D4 steps, links of at least MIN=% of the total or the vote (default 5%; controllers always in), individuals only with PF. Thick lines = control. MKT shows the market's largest controllers (listed companies). PORT (Portfolio) summarises control of the LEDGER portfolio's companies — controller, voting and total stake, free float, control type (state, foreign, individual/family, company, fund, dispersed) and the portfolio weight in each type; brapi first, CVM FRE when brapi fails. brapi Pro plan (PETR4, VALE3, ITUB4 and MGLU3 are free).",
  ],
  async render(v) {
    const tails = v.ctx.tails;
    const up = tails.map((x) => x.toUpperCase());
    const port = isPort(tails);
    const mkt = up.includes("MKT");
    const sym = tickersOf(tails)[0] ?? (v.ctx.security && !/\./.test(v.ctx.security) ? v.ctx.security : undefined);
    const depth = Number(up.find((x) => /^D[1-4]$/.test(x))?.slice(1) ?? 2);
    const min = up.find((x) => x.startsWith("MIN="))?.slice(4).replace(",", ".");
    const persons = up.includes("PF");
    const keep = (drop: (x: string) => boolean, ...add: string[]) => v.retail([...tails.filter((x) => !drop(x.toUpperCase())), ...add]);
    v.tool.replaceChildren(segOf([
      { label: sym ?? t("Empresa", "Company"), on: !port && !mkt, run: () => v.retail(sym ? [sym] : ["PETR4"]) },
      { label: t("Carteira", "Portfolio"), on: port, run: () => v.retail(["PORT"]), title: t("Controle das empresas da carteira", "Control of the portfolio's companies") },
      { label: t("Mercado", "Market"), on: mkt, run: () => v.retail(["MKT"]) },
    ]), ...(!port && !mkt ? [el("span", { class: "tb-sep" }),
      segOf([1, 2, 3, 4].map((n) => ({ label: `D${n}`, on: depth === n, run: () => keep((x) => /^D[1-4]$/.test(x), `D${n}`), title: t(`${n} passo(s)`, `${n} step(s)`) }))),
      segOf([{ label: t("Pessoas físicas", "Individuals"), on: persons, run: () => keep((x) => x === "PF", ...(persons ? [] : ["PF"])) }])] : []));
    loading(v, port ? t("brapi v2 / CVM (acionistas)", "brapi v2 / CVM (shareholders)") : "brapi v2");
    try {
      if (port) return renderControl(v, await api(`/api/company/control?${qs({ scope: "portfolio" })}`, { signal: v.signal }));
      if (mkt) return renderMarket(v, await api(`/api/company/ownership-network?${qs({ listedOnly: "true", limit: 400 })}`, { signal: v.signal }));
      if (!sym) return emptyState(v, "Informe um ticker", "Enter a ticker", ["OWNN PETR4", "OWNN PORT"]);
      const d = await api(`/api/company/ownership-network?${qs({ symbol: sym, depth, minPercent: min, includePersons: persons ? "true" : "false", limit: 300 })}`, { signal: v.signal });
      renderNetwork(v, d);
    } catch (e) {
      showError(v, e);
    }
  },
});

/** Levels from the root: holders above (negative), holdings below (positive), BFS over the edges. */
function netLevels(rootId: string, edges: { from: string; to: string }[]): Map<string, number> {
  const lv = new Map<string, number>([[rootId, 0]]);
  for (const dir of [-1, 1]) {
    let front = [rootId];
    while (front.length) {
      const next: string[] = [];
      for (const id of front) {
        for (const e of edges) {
          const other = dir < 0 ? (e.to === id ? e.from : null) : (e.from === id ? e.to : null);
          if (other && !lv.has(other)) { lv.set(other, lv.get(id)! + dir); next.push(other); }
        }
      }
      front = next;
    }
  }
  return lv;
}

function renderNetwork(v: View, d: any) {
  const nodes: any[] = d.nodes ?? [];
  const edges: any[] = d.edges ?? [];
  const rootId: string = d.root?.id;
  const root = nodes.find((n) => n.id === rootId);
  v.subtitle(root?.name ?? d.root?.symbol ?? "");
  if (!nodes.length) return emptyState(v, "A brapi não tem a rede desta empresa", "brapi has no network for this company");
  const byId = new Map(nodes.map((n) => [n.id, n]));
  const lv = netLevels(rootId, edges);
  const MAXROW = 9;
  const rows = new Map<number, any[]>();
  for (const n of nodes) if (lv.has(n.id)) (rows.get(lv.get(n.id)!) ?? rows.set(lv.get(n.id)!, []).get(lv.get(n.id)!)!).push(n);
  const weight = (id: string) => Math.max(0, ...edges.filter((e) => e.from === id || e.to === id).map((e) => e.totalPercent ?? e.votingPercent ?? 0));
  const levels = [...rows.keys()].sort((a, b) => a - b);
  // Nodes reached only sideways (a holder's other holdings, depth ≥ 2) stay in the table, off the up/down chart.
  let hidden = nodes.filter((n) => !lv.has(n.id)).length;
  for (const k of levels) {
    const xs = rows.get(k)!.sort((a, b) => (a.id === rootId ? -1 : b.id === rootId ? 1 : weight(b.id) - weight(a.id)));
    if (xs.length > MAXROW) { hidden += xs.length - MAXROW; rows.set(k, xs.slice(0, MAXROW)); }
  }
  // ---- SVG layout: one row per level, nodes spread evenly
  const W = 1000, NW = 104, NH = 34, RH = 86, top = 14;
  const pos = new Map<string, [number, number]>();
  levels.forEach((k, i) => {
    const xs = rows.get(k)!;
    xs.forEach((n, j) => pos.set(n.id, [((j + 0.5) / xs.length) * W, top + i * RH]));
  });
  const H = top + levels.length * RH;
  const ns = "http://www.w3.org/2000/svg";
  const mk = (tag: string, attrs: Record<string, string | number>, text?: string) => {
    const x = document.createElementNS(ns, tag);
    for (const [k, val] of Object.entries(attrs)) x.setAttribute(k, String(val));
    if (text != null) x.textContent = text;
    return x;
  };
  const svg = mk("svg", { viewBox: `0 0 ${W} ${H}`, class: "cv2-net", role: "img", "aria-label": t("Rede de participações", "Ownership network") });
  for (const e of edges) {
    const a = pos.get(e.from), b = pos.get(e.to);
    if (!a || !b) continue;
    const line = mk("line", { x1: a[0], y1: a[1] + NH, x2: b[0], y2: b[1], class: e.isController ? "cv2-e ctrl" : "cv2-e" });
    line.append(mk("title", {}, `${byId.get(e.from)?.name} → ${byId.get(e.to)?.name}: ${num(e.totalPercent, 2)}% ${t("total", "total")} · ${num(e.votingPercent, 2)}% ${t("voto", "vote")}${e.isController ? ` · ${t("controle", "control")}` : ""}${e.date ? ` · ${date(e.date)}` : ""}`));
    svg.append(line);
    const pct2 = e.totalPercent ?? e.votingPercent;
    if (pct2 != null) svg.append(mk("text", { x: (a[0] + b[0]) / 2, y: (a[1] + NH + b[1]) / 2, class: "cv2-el" }, `${num(pct2, pct2 >= 10 ? 0 : 1)}%`));
  }
  for (const [id, [x, y]] of pos) {
    const n = byId.get(id);
    const g = mk("g", { class: `cv2-n${id === rootId ? " root" : ""}${n.symbol ? " link" : ""}`, transform: `translate(${x - NW / 2},${y})` });
    g.append(mk("rect", { width: NW, height: NH, rx: 4, style: `--c:${KIND[n.kind]?.[2] ?? "var(--text-faint)"}` }));
    const label = (n.symbol ?? n.name ?? "?") as string;
    g.append(mk("text", { x: NW / 2, y: 14, class: "cv2-nt" }, label.length > 16 ? `${label.slice(0, 15)}…` : label));
    g.append(mk("text", { x: NW / 2, y: 27, class: "cv2-ns" }, n.symbol ? (n.name ?? "").slice(0, 18) : (KIND[n.kind] ? t(KIND[n.kind][0], KIND[n.kind][1]) : n.kind ?? "")));
    g.append(mk("title", {}, `${n.name}${n.cnpj ? ` · CNPJ ${n.cnpj}` : ""}${n.symbol ? ` · ${n.symbol}` : ""}`));
    if (n.symbol && id !== rootId) g.addEventListener("click", () => v.run(`OWNN ${n.symbol}`));
    svg.append(g);
  }
  const ecols: Col<any>[] = [
    { key: "fromName", label: t("Detentor", "Holder"), fmt: (x, r) => el("span", { class: r.fromSym ? "own-name" : "", onclick: r.fromSym ? () => v.run(`OWNN ${r.fromSym}`) : undefined }, x) },
    { key: "toName", label: t("Empresa detida", "Held company"), fmt: (x, r) => el("span", { class: r.toSym ? "own-name" : "", onclick: r.toSym ? () => v.run(`OWNN ${r.toSym}`) : undefined }, x) },
    { key: "totalPercent", label: t("Total %", "Total %"), num: true, width: "70px", fmt: (x) => (x == null ? null : `${num(x, 2)}%`) },
    { key: "votingPercent", label: t("Voto %", "Vote %"), num: true, width: "70px", fmt: (x) => (x == null ? null : `${num(x, 2)}%`) },
    { key: "isController", label: "C", width: "30px", fmt: (x) => (x ? "C" : null), headTitle: t("Controlador", "Controller") },
    { key: "date", label: t("Data", "Date"), width: "84px", fmt: (x) => (x ? date(x) : null) },
  ];
  const erows = edges.map((e) => ({ ...e, fromName: byId.get(e.from)?.name ?? e.from, toName: byId.get(e.to)?.name ?? e.to,
    fromSym: byId.get(e.from)?.symbol, toSym: byId.get(e.to)?.symbol })).sort((a, b) => (b.totalPercent ?? 0) - (a.totalPercent ?? 0));
  fill(v.body,
    ownHead(d.root?.symbol ?? "", root?.name, [[t("Participantes", "Participants"), String(nodes.length)], [t("Ligações", "Links"), String(edges.length)],
      [t("Passos", "Depth"), String(d.depth ?? "")], [t("Mínimo", "Minimum"), d.minPercent == null ? null : `${num(d.minPercent, 1)}%`],
      [t("Fonte", "Source"), srcTag(d)]]),
    d.truncated ? el("div", { class: "note warn" }, t("A rede passou do limite e foi cortada pela brapi", "The network exceeded the limit and was cut by brapi")) : null,
    d.stale ? el("div", { class: "note warn" }, `${t("Cópia em cache", "Cached copy")}: ${d.stale_error ?? ""}`) : null,
    el("div", { class: "cv2-leg" }, Object.entries(KIND).map(([, [pt_, en, c]]) => el("span", {}, vars(el("i"), { "--c": c }), t(pt_, en))),
      el("span", {}, el("b", { class: "cv2-ctrlk" }), t("controle", "control")),
      hidden ? el("span", { class: "muted" }, t(`+${hidden} fora do gráfico (na tabela)`, `+${hidden} off the chart (in the table)`)) : null),
    el("div", { class: "cv2-netbox" }, svg),
    (d.cycles ?? []).length ? el("div", { class: "note" }, t(`Participações cruzadas: ${d.cycles.length}`, `Cross-holdings: ${d.cycles.length}`)) : null,
    ownSect(t("Ligações", "Links")), ownTable(table(erows, ecols, { fit: true })));
  v.setExport(() => tableExport(`rede_${d.root?.symbol ?? ""}`, erows, ecols));
  v.status({ source: d.source ?? "brapi v2", ingested: d.ingested_at, base: t("% do total / do voto (FRE)", "% of total / of vote (FRE)"), ...sourceBadge(d.source, d.ingested_at, 60 * 24 * 2, d.stale) });
}

function renderMarket(v: View, d: any) {
  v.subtitle(t("Mercado", "Market"));
  const rows: any[] = d.topControllers ?? [];
  const cols: Col<any>[] = [
    { key: "name", label: t("Controlador", "Controller") },
    { key: "kind", label: t("Tipo", "Type"), width: "100px", fmt: (x) => (KIND[x] ? t(KIND[x][0], KIND[x][1]) : x) },
    { key: "marketValueControlled", label: t("Valor controlado", "Value controlled"), num: true, width: "110px", fmt: (x) => (x ? big(x) : null) },
    { key: "companies", label: t("Empresas listadas", "Listed companies"), fmt: (x) => el("span", {}, (x ?? []).map((s: string, i: number) =>
      [i ? " " : "", el("span", { class: "own-name", onclick: () => v.run(`OWNN ${s}`) }, s)]).flat()) },
  ];
  fill(v.body, ownHead(t("Mercado", "Market"), t("maiores controladores de empresas listadas", "largest controllers of listed companies"),
    [[t("Ligações", "Links"), String((d.edges ?? []).length)], [t("Fonte", "Source"), srcTag(d)]]),
    rows.length ? ownTable(table(rows, cols, { fit: true })) : el("div", { class: "empty" }, t("Sem controladores na resposta", "No controllers in the answer")));
  v.setExport(() => tableExport("controladores_mercado", rows.map((r) => ({ ...r, companies: (r.companies ?? []).join(" ") })), cols));
  v.status({ source: d.source ?? "brapi v2", ingested: d.ingested_at, ...sourceBadge(d.source, d.ingested_at, 60 * 24 * 2, d.stale) });
}

const CTYPE_COLOR: Record<string, string> = { state: "var(--series-3)", foreign: "var(--series-4)", person: "var(--series-6)", company: "var(--series-1)",
  fund: "var(--series-2)", dispersed: "var(--series-5)" };

function renderControl(v: View, d: any) {
  v.subtitle(t("Carteira — controle", "Portfolio — control"));
  const rows: any[] = d.rows ?? [];
  const cols: Col<any>[] = [
    { key: "ticker", label: "Ticker", width: "70px", fmt: (x) => el("span", { class: "own-name", onclick: () => v.run(`${x} HDS`), title: t("Abrir HDS", "Open HDS") }, x) },
    { key: "weight", label: t("Peso", "Weight"), num: true, width: "64px", fmt: (x) => p1(x) },
    { key: "control_type", label: t("Controle", "Control"), width: "150px", fmt: (x, r) => {
      const b = (d.by_type ?? []).find((y: any) => y.type === x);
      return el("span", { title: r.state_heuristic ? t("Estatal pelo nome do controlador (dados da CVM sem tipo)", "State by the controller's name (CVM data has no type)") : undefined },
        b ? t(b.pt, b.en) : x, r.state_heuristic ? "*" : "");
    } },
    { key: "controllers", label: t("Controlador(es)", "Controller(s)"), fmt: (x, r) => (x?.length ? x.join(", ") : r.largest ? `${t("maior", "largest")}: ${r.largest}` : null),
      title: (r) => (r.ultimate?.length ? `${t("Controle final", "Ultimate control")}: ${r.ultimate.join(", ")}` : undefined) },
    { key: "controllers_on_pct", label: t("Voto (ON)", "Vote (ON)"), num: true, width: "74px", fmt: (x) => p1(x) },
    { key: "controllers_total_pct", label: t("Total", "Total"), num: true, width: "64px", fmt: (x) => p1(x) },
    { key: "free_float_pct", label: "Free float", num: true, width: "74px", fmt: (x) => p1(x) },
    { key: "source_used", label: t("Fonte", "Source"), width: "64px", fmt: (x, r) => el("span", { class: `badge ${x === "fallback" ? "warn" : "info"}`, title: r.brapi_error ?? r.source },
      x === "fallback" ? "CVM" : "brapi") },
    { key: "received", label: t("FRE entregue", "FRE filed"), width: "90px", fmt: (x) => (x ? date(x) : null),
      headTitle: t("Data de entrega do Formulário de Referência usado", "Filing date of the Reference Form used") },
  ];
  const byType: any[] = d.by_type ?? [];
  fill(v.body,
    ownHead(t("Carteira", "Portfolio"), t("controle das empresas", "control of the companies"), [[t("Empresas", "Companies"), String(rows.length)]]),
    portNote(d), ...errNotes(d.errors),
    ownBar(t("Peso da carteira por tipo de controle", "Portfolio weight by control type"), null,
      byType.map((b) => ({ label: t(b.pt, b.en), value: b.weight, color: CTYPE_COLOR[b.type] ?? "var(--text-faint)" })), (x) => p1(x) ?? "—"),
    ownCards(...byType.slice(0, 3).map((b) => ownCard(t(b.pt, b.en), [[t("Peso", "Weight"), p1(b.weight)], [t("Empresas", "Companies"), String(b.count)]]))),
    ownTable(table(rows, cols, { fit: true })),
    el("div", { class: "note" }, t("Formulário de Referência (item 15): brapi v2 primeiro, dados abertos da CVM se a brapi falhar. * = estatal pelo nome (a CVM não traz o tipo do acionista).",
      "Reference Form (item 15): brapi v2 first, CVM open data when brapi fails. * = state by name (CVM does not carry the holder type).")));
  v.setExport(() => tableExport("carteira_controle", rows.map((r) => ({ ...r, controllers: (r.controllers ?? []).join("; ") })), cols));
  v.status({ source: d.source, ingested: d.generated_at, base: t("peso da carteira (B3)", "portfolio weight (B3)") });
}

// ------------------------------------------------------------------ FDMT

register({
  name: "FDMT",
  title: ["Fundamentos (brapi v2)", "Fundamentals (brapi v2)"],
  tails: ["PORT", "CARTEIRA"],
  usage: "FDMT <TICKER…> | FDMT PORT",
  examples: ["FDMT PETR4 VALE3 ITUB4", "FDMT PORT"],
  help: [
    "Tabela de fundamentos das ações digitadas ou da carteira do LEDGER (PORT): preço, valor de mercado, P/L, P/VP, EV/EBITDA, dividend yield, ROE, ROIC, margens, dívida líquida/EBITDA, beta, dívida/PL, liquidez corrente e crescimento — as métricas do COMP sobre a brapi v2 (statistics, financial-data e demonstrações; a rota v1 de módulos se a v2 falhar). Na carteira: pesos do LEDGER pelo último fechamento (como EXPO) e a linha agregada — múltiplos pela média harmônica ponderada dos valores positivos, o resto pela média ponderada, com o peso coberto em cada coluna.",
    "Fundamentals table of typed stocks or of the LEDGER portfolio (PORT): price, market cap, P/E, P/B, EV/EBITDA, dividend yield, ROE, ROIC, margins, net debt/EBITDA, beta, debt/equity, current ratio and growth — COMP's metrics on brapi v2 (statistics, financial-data and statements; the v1 modules route when v2 fails). For the portfolio: LEDGER weights at the last close (as EXPO) and the aggregate row — multiples as weighted harmonic means of the positive values, the rest as weighted means, with the covered weight per column.",
  ],
  async render(v) {
    const tails = v.ctx.tails;
    const port = isPort(tails);
    const tickers = tickersOf(tails);
    v.tool.replaceChildren(segOf([
      { label: t("Tickers", "Tickers"), on: !port, run: () => v.retail(tickers.length ? tickers : ["PETR4", "VALE3", "ITUB4"]) },
      { label: t("Carteira", "Portfolio"), on: port, run: () => v.retail(["PORT"]) }]));
    if (!port && !tickers.length) return emptyState(v, "Informe tickers ou PORT", "Enter tickers or PORT", ["FDMT PETR4 VALE3", "FDMT PORT"]);
    loading(v, "brapi v2");
    try {
      const d = await api(`/api/company/fundamentals?${qs(port ? { scope: "portfolio" } : { tickers: tickers.join(",") })}`, { signal: v.signal });
      renderFund(v, d);
    } catch (e) {
      showError(v, e);
    }
  },
});

function renderFund(v: View, d: any) {
  const port = d.scope === "portfolio";
  v.subtitle(port ? t("Carteira", "Portfolio") : (d.rows ?? []).map((r: any) => r.ticker).join(", "));
  const x2 = (x: number | null | undefined) => (x == null ? null : `${num(x, 2)}x`);
  const cols: Col<any>[] = [
    { key: "ticker", label: "Ticker", width: "70px", fmt: (x) => el("span", { class: "own-name", onclick: () => v.run(`${x} DESC`) }, x), title: (r) => r.name },
    ...(port ? [{ key: "weight", label: t("Peso", "Weight"), num: true, width: "60px", fmt: (x: any) => p1(x) } as Col<any>] : []),
    { key: "price", label: t("Preço", "Price"), num: true, width: "70px", fmt: (x) => (x == null ? null : num(x, 2)) },
    { key: "market_cap", label: t("Valor merc.", "Mkt cap"), num: true, width: "80px", fmt: (x) => (x == null ? null : big(x)) },
    { key: "pe", label: "P/L", num: true, width: "60px", fmt: x2 },
    { key: "pvp", label: "P/VP", num: true, width: "60px", fmt: x2 },
    { key: "ev_ebitda", label: "EV/EBITDA", num: true, width: "74px", fmt: x2 },
    { key: "dy", label: "DY", num: true, width: "60px", fmt: (x) => p1(x) },
    { key: "roe", label: "ROE", num: true, width: "60px", fmt: (x) => p1(x) },
    { key: "roic", label: "ROIC", num: true, width: "60px", fmt: (x) => p1(x) },
    { key: "net_margin", label: t("Mg. líq.", "Net mg."), num: true, width: "64px", fmt: (x) => p1(x) },
    { key: "net_debt_ebitda", label: t("DL/EBITDA", "ND/EBITDA"), num: true, width: "74px", fmt: x2 },
    { key: "beta", label: "Beta", num: true, width: "52px", fmt: (x) => (x == null ? null : num(x, 2)) },
    { key: "debt_to_equity", label: t("Dív./PL", "D/E"), num: true, width: "60px", fmt: x2 },
    { key: "current_ratio", label: t("Liq. corr.", "Curr."), num: true, width: "64px", fmt: x2 },
    { key: "revenue_growth", label: t("Cresc. rec.", "Rev. gr."), num: true, width: "70px", fmt: (x) => p1(x), heat: true },
    { key: "api", label: "API", width: "44px", fmt: (x) => el("span", { class: `badge ${x === "v1" ? "warn" : "info"}`, title: x === "v1" ? `${t("v2 falhou; rota v1 de módulos", "v2 failed; v1 modules route")}: ${d.v2_error ?? ""}` : "brapi v2" }, x ?? "—") },
  ];
  const agg = d.aggregate;
  const footer = agg ? [{ rows: [{ ticker: t("Carteira", "Portfolio"), weight: 1, ...Object.fromEntries(Object.entries(agg).map(([k, x]: [string, any]) => [k, x.value])) }],
    rowClass: () => "own-total" }] : undefined;
  fill(v.body, portNote(d), ...errNotes(d.errors),
    d.missing?.length ? el("div", { class: "note warn" }, t(`Sem dados: ${d.missing.join(", ")}`, `No data: ${d.missing.join(", ")}`)) : null,
    ownTable(table(d.rows ?? [], cols, { fit: true, sec: (r) => r.ticker, footer })),
    agg ? el("div", { class: "note" }, t("Carteira: múltiplos pela média harmônica ponderada (só valores positivos), demais pela média ponderada sobre as empresas com o dado.",
      "Portfolio: multiples as weighted harmonic means (positive values only), the rest as weighted means over the companies with the figure.")) : null);
  v.setExport(() => tableExport(port ? "carteira_fundamentos" : "fundamentos", d.rows ?? [], cols.filter((c) => c.key !== "api")));
  v.status({ source: d.source ?? "brapi v2", ingested: d.ingested_at, base: t("TTM e último balanço", "TTM and latest balance sheet"), ...sourceBadge(d.source, d.ingested_at, 60 * 12, d.stale) });
}
