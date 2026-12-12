// FCI (financial conditions) and CLI (leading indicators and business surveys) (worker fcicli.py, docs/fcicli.md).
import { api } from "../api";
import { register } from "../command";
import { bilingual, date, num, signClass, t } from "../format";
import type { View } from "../types";
import { el, fill, loading, showError, sparkline, table, tableExport, type Col } from "../ui";
import { PHASES, signed } from "./macrosurv-core";
import { chart, seg, sect, sourceList, statusOf, type Src } from "./macrosurv";

const spark = (obs: [string, number][] | undefined) => (obs && obs.length > 1 ? sparkline(obs.slice(-60).map((o) => o[1]), 90, 18) : null);

const seriesSources = (rows: any[]): Record<string, Src> =>
  Object.fromEntries(rows.map((r) => [r.id, { source: `${r.source ?? ""} ${r.id}`.trim(), url: r.url, ingested_at: r.ingested_at, stale: r.stale, error: r.error }]));

function seriesTable(rows: any[], extra: Col<any>[] = []): { cols: Col<any>[]; node: HTMLTableElement } {
  const cols: Col<any>[] = [
    { key: "name", label: t("Indicador", "Indicator"), fmt: (_, r) => t(r.name_pt, r.name_en), raw: (r) => t(r.name_pt, r.name_en), title: (r) => (r.read_pt ? t(r.read_pt, r.read_en) : undefined) },
    { key: "last", label: t("Último", "Last"), num: true, fmt: (x) => (x === null ? null : num(x, 2)) },
    { key: "last_date", label: t("Data", "Date"), fmt: (x) => date(x) },
    { key: "chg_3m", label: t("Var. 3m", "3m change"), num: true, fmt: (x) => signed(x, 2), cls: (x) => signClass(x) },
    { key: "percentile", label: t("Percentil", "Percentile"), num: true, fmt: (x) => (x === null || x === undefined ? null : el("span", { class: "ms-calc" }, num(x, 0))) },
    ...extra,
    { key: "obs", label: t("Histórico", "History"), fmt: (x) => spark(x), raw: () => null },
  ];
  return { cols, node: table(rows, cols) };
}

async function fci(v: View) {
  loading(v, "FRED, ECB");
  try {
    const d = await api("/api/fci", { signal: v.signal, timeoutMs: 90_000 });
    v.subtitle(t("Condições financeiras e estresse", "Financial conditions and stress"));
    const { cols, node } = seriesTable(d.series);
    fill(v.body, el("div", { class: "ms" },
      el("div", { class: "ms-scroll" }, node),
      el("div", { class: "note" }, t(
        `Percentil do último valor nos últimos ${d.window_years} anos (calculado). Passe o mouse sobre o nome para saber como ler cada índice.`,
        `Percentile of the latest value over the last ${d.window_years} years (computed). Hover a name to see how to read each index.`)),
      el("div", { class: "ms-charts" }, d.series.map((r: any) => chart(t(r.name_pt, r.name_en), r.obs ?? [], (x) => num(x, 2)))),
      sourceList(seriesSources(d.series))));
    v.setExport(() => tableExport("condicoes_financeiras", d.series, cols.filter((c) => c.key !== "obs")));
    statusOf(v, "FRED · ECB", seriesSources(d.series), d.fixture, 24 * 60);
  } catch (e) {
    showError(v, e);
  }
}

async function cli(v: View, surveys: boolean) {
  v.tool.replaceChildren(seg([
    { label: t("Antecedentes (OCDE)", "Leading (OECD)"), on: !surveys, run: () => v.run("CLI") },
    { label: t("Sondagens", "Surveys"), on: surveys, run: () => v.run("CLI SURVEYS") },
  ]));
  loading(v, surveys ? "FRED, ifo, DBnomics" : "OECD");
  try {
    if (surveys) {
      const d = await api("/api/bizsurvey", { signal: v.signal, timeoutMs: 120_000 });
      v.subtitle(t("Sondagens de atividade", "Activity surveys"));
      const { cols, node } = seriesTable(d.rows, [
        { key: "chg", label: t("Var. mês", "1m change"), num: true, fmt: (x) => signed(x, 2), cls: (x) => signClass(x) },
        { key: "zero", label: t("Neutro", "Neutral"), num: true, fmt: (x) => (x === null || x === undefined ? null : num(x, 0)) },
      ]);
      fill(v.body, el("div", { class: "ms" }, el("div", { class: "ms-scroll" }, node), el("div", { class: "note" }, bilingual(d.note)), sourceList(seriesSources(d.rows))));
      v.setExport(() => tableExport("sondagens", d.rows, cols.filter((c) => c.key !== "obs")));
      statusOf(v, "FRED · ifo · DBnomics", seriesSources(d.rows), d.fixture, 24 * 60);
      return;
    }
    const d = await api("/api/cli", { signal: v.signal, timeoutMs: 90_000 });
    v.subtitle(t("Indicadores antecedentes compostos", "Composite leading indicators"));
    const phase = (p: string | null) => (p && PHASES[p] ? t(...PHASES[p]) : null);
    const cols: Col<any>[] = [
      { key: "name", label: t("País", "Country"), fmt: (_, r) => t(r.name_pt, r.name_en), raw: (r) => t(r.name_pt, r.name_en) },
      { key: "cli", label: "CLI", num: true, fmt: (x) => (x === null ? null : num(x, 2)), title: (r) => r.cli_month },
      { key: "cli_chg_3m", label: t("3m", "3m"), num: true, fmt: (x) => signed(x, 2), cls: (x) => signClass(x) },
      { key: "phase", label: t("Fase", "Phase"), fmt: (x) => phase(x), headTitle: t("acima/abaixo de 100 e subindo/caindo (calculado)", "above/below 100 and rising/falling (computed)") },
      { key: "cli_month", label: t("Mês", "Month") },
      { key: "obs", label: t("Histórico", "History"), fmt: (x) => spark(x), raw: () => null },
      { key: "business", label: t("Confiança empresarial", "Business confidence"), num: true, fmt: (x) => (x === null || x === undefined ? null : num(x, 2)), title: (r) => r.business_month },
      { key: "business_chg_3m", label: t("3m", "3m"), num: true, fmt: (x) => signed(x, 2), cls: (x) => signClass(x) },
      { key: "consumer", label: t("Confiança do consumidor", "Consumer confidence"), num: true, fmt: (x) => (x === null || x === undefined ? null : num(x, 2)), title: (r) => r.consumer_month },
      { key: "consumer_chg_3m", label: t("3m", "3m"), num: true, fmt: (x) => signed(x, 2), cls: (x) => signClass(x) },
    ];
    fill(v.body, el("div", { class: "ms" }, el("div", { class: "ms-scroll" }, table(d.rows, cols)),
      el("div", { class: "note" }, t("100 = tendência de longo prazo. Fonte: OCDE (CLI e sondagens harmonizadas). ", "100 = long-term trend. Source: OECD (CLI and harmonised surveys). "), bilingual(d.note)),
      sect(t("Fontes", "Sources")), sourceList(d.sources)));
    v.setExport(() => tableExport("cli_ocde", d.rows, cols.filter((c) => c.key !== "obs")));
    statusOf(v, "OECD", d.sources, d.fixture, 7 * 24 * 60);
  } catch (e) {
    showError(v, e);
  }
}

register({
  name: "FCI",
  title: ["Condições financeiras", "Financial conditions"],
  examples: ["FCI"],
  usage: "FCI",
  help: [
    "Índices de condições financeiras e de estresse: Chicago Fed NFCI e ANFCI, St. Louis STLFSI, Kansas City KCFSI (via FRED, sem chave) e o indicador CISS do BCE, com variação de 3 meses, percentil (calculado) e histórico.",
    "Financial conditions and stress indices: Chicago Fed NFCI and ANFCI, St. Louis STLFSI, Kansas City KCFSI (FRED, no key) and the ECB's CISS, with the 3-month change, percentile (computed) and history.",
  ],
  render: (v) => fci(v),
});

register({
  name: "CLI",
  title: ["Indicadores antecedentes e sondagens", "Leading indicators and surveys"],
  examples: ["CLI", "CLI SURVEYS"],
  usage: "CLI [SURVEYS]",
  help: [
    "Indicadores antecedentes compostos da OCDE por país (com a fase do ciclo calculada) e a confiança de empresas e consumidores; SURVEYS: sondagens dos Feds regionais (Empire, Filadélfia, Dallas), CFNAI, Michigan, ifo (Alemanha) e PMI oficial da China (NBS via DBnomics). Os PMIs da S&P Global e Caixin são licenciados e não aparecem.",
    "OECD composite leading indicators by country (with the computed cycle phase) and business and consumer confidence; SURVEYS: regional Fed surveys (Empire, Philadelphia, Dallas), CFNAI, Michigan, ifo (Germany) and China's official PMI (NBS via DBnomics). S&P Global and Caixin PMIs are licensed and not shown.",
  ],
  aliases: ["LEAD"],
  tails: ["SURVEYS", "SONDAGENS"],
  render: (v) => cli(v, v.ctx.tails.some((x) => x === "SURVEYS" || x === "SONDAGENS")),
});

register({
  name: "IFMO",
  title: ["ifo e sondagens de atividade", "ifo and activity surveys"],
  usage: "IFMO",
  help: [
    "Clima de negócios do ifo (Alemanha), com situação atual e expectativas, ao lado das outras sondagens de atividade (o mesmo que CLI SURVEYS).",
    "The ifo Business Climate (Germany), with current situation and expectations, beside the other activity surveys (same as CLI SURVEYS).",
  ],
  render: (v) => cli(v, true),
});
