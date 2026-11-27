import { api, qs } from "../api";
import { register } from "../command";
import { date, num, t } from "../format";
import { el, fill, loading, showError, sourceBadge, table, type Col } from "../ui";
import { withBar } from "./actbar";
import { seg } from "./macrokit";
import { datedSource, dollars, historyLine, noRows, percent } from "./ratescredit";

const groups = [["rates", "Taxas", "Rates"], ["rrp", "Reverse repo", "Reverse repo"],
  ["soma", "SOMA", "SOMA"], ["dealers", "Dealers primários", "Primary dealers"]] as const;
type Group = typeof groups[number][0];
interface Row { date: string; [key: string]: number | string | null }
interface Data {
  group: Group; rows: Row[]; history?: (Row & { rate: number | null })[]; source: string; url: string;
  asof: string | null; ingested_at: string | null; stale: boolean;
}
function columns(group: Group): Col<Row>[] {
  const cash = (key: string, pt: string, en: string): Col<Row> => ({ key, label: t(pt, en), num: true, fmt: dollars });
  const pc = (key: string, label: string): Col<Row> => ({ key, label, num: true, fmt: percent });
  const dated: Col<Row> = { key: "date", label: t("Data-base", "As of"), fmt: (v) => date(v) };
  if (group === "rates") return [
    { key: "name", label: t("Taxa", "Rate") }, dated, pc("rate", "% a.a."),
    ...["1", "25", "75", "99"].map((p) => pc(`p${p}`, `P${p}`)),
    { key: "volume_bn", label: t("Volume (US$ bi)", "Volume (USD bn)"), num: true, fmt: (v) => v == null ? "\u2014" : num(v, 0) },
  ];
  if (group === "rrp") return [
    dated, { key: "id", label: t("Operação", "Operation") }, { key: "term", label: t("Prazo", "Term") },
    { key: "maturity", label: t("Vencimento", "Maturity"), fmt: (v) => date(v) },
    pc("award_rate", t("Taxa aceita", "Award rate")), cash("submitted", "Ofertado (US$ bi)", "Submitted (USD bn)"),
    cash("accepted", "Aceito (US$ bi)", "Accepted (USD bn)"),
    { key: "counterparties", label: t("Contrapartes", "Counterparties"), num: true },
  ];
  if (group === "soma") return [dated, cash("total", "Total (US$ bi)", "Total (USD bn)"),
    cash("bills", "T-bills", "T-bills"), cash("notesbonds", "Notes e bonds", "Notes & bonds"),
    cash("tips", "TIPS", "TIPS"), cash("frn", "FRN", "FRN"), cash("agencies", "Agências", "Agencies"),
    cash("mbs", "MBS", "MBS"), cash("cmbs", "CMBS", "CMBS"), cash("tipsInflationCompensation", "Correção TIPS", "TIPS inflation adj.")];
  return [
    dated, { key: "code", label: t("Série", "Series") },
    { key: "name", label: t("Descrição", "Description"), fmt: (_, row) => t(String(row.name_pt), String(row.name)) },
    { key: "value_mn", label: "US$ mn", num: true, fmt: (v) => v == null ? "\u2014" : num(v, 0) },
  ];
}

register({
  name: "FEDM",
  title: ["Mercados do Fed de Nova York", "New York Fed Markets"],
  usage: "FEDM [RATES|RRP|SOMA|DEALERS]",
  tails: ["RATES", "RRP", "SOMA", "DEALERS"],
  help: [
    "SOFR, EFFR, OBFR, TGCR e BGCR com percentis e volume, operações de reverse repo, posições da SOMA e estatísticas de dealers primários.",
    "SOFR, EFFR, OBFR, TGCR and BGCR with percentiles and volume, reverse repos, SOMA holdings, and primary dealer statistics.",
  ],
  async render(v) {
    const group = groups.find(([id]) => id.toUpperCase() === v.ctx.tails[0])?.[0] ?? "rates";
    v.tool.replaceChildren(withBar(v, { title: t("Mercados do Fed de Nova York", "New York Fed Markets") },
      el("div", { class: "toolbar" }, seg(groups.map(([id, pt, en]) =>
        ({ label: t(pt, en), on: id === group, run: () => v.run(`FEDM ${id.toUpperCase()}`) }))))));
    loading(v, "NY Fed");
    try {
      const d: Data = await api(`/api/fedm?${qs({ group })}`, { signal: v.signal, timeoutMs: 60_000 });
      const chartBox = el("div", { class: "ratescredit-chart", role: "img" });
      fill(v.body, datedSource(d.source, d.asof, d.url), d.rows.length ?
        el("div", { class: "ratescredit-grid" }, table(d.rows, columns(group), { kit: false })) : noRows(),
      d.history?.length ? el("div", { class: "sect" }, t("SOFR · últimos 35 pregões · % a.a.", "SOFR · last 35 sessions · % p.a.")) : null,
      d.history?.length ? chartBox : null);
      if (d.history?.length) historyLine(v, chartBox)(d.history.map((r) => ({ date: r.date, value: r.rate })), `SOFR · ${d.source}`);
      v.status({ source: d.source, event: d.asof ?? undefined, ingested: d.ingested_at ?? undefined,
        ...sourceBadge(d.source, d.ingested_at, 60, d.stale) });
    } catch (e) { showError(v, e); }
  },
});
