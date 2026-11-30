// ICOMP: composition of an index approximated by its largest tracking ETF (brapi /api/v2/indexes/composition: the
// ETF's monthly CVM portfolio; weights of the invested part, summing to 100). ICOMP <INDEX> CARTEIRA adds the LEDGER
// weight and the active weight of each member, the overlap and the active share. MEMB stays B3's official portfolio
// of the day. Worker: funds2.py.
import { api, qs } from "../api";
import { register } from "../command";
import { date, sectorName, signClass, t } from "../format";
import type { View } from "../types";
import { el, fill, loading, showError, table, tableExport, type Col } from "../ui";
import { card, carteiraChip, chip, count, inPortfolio, kpi, mix, money, note, pc, spc, srcTag, status } from "./fundkit";

const INDEXES = ["IBOV", "IBXX", "IBXL", "SMLL", "IDIV", "IFNC", "IMAT", "UTIL", "ICO2", "IMOB", "ICON", "IEEX", "IFIX", "BDRX"];
const MONTH = /^\d{4}-\d{2}$/;

register({
  name: "ICOMP",
  aliases: ["IDXCOMP", "INDEXCOMP"],
  title: ["Composição de índice (pela carteira do ETF)", "Index composition (from the tracking ETF)"],
  tails: [...INDEXES, "CARTEIRA"],
  usage: "ICOMP [IBOV|SMLL|IDIV|…] [AAAA-MM] [CARTEIRA]   ex.: ICOMP SMLL · ICOMP IBOV CARTEIRA",
  examples: ["ICOMP IBOV", "ICOMP SMLL", "ICOMP IBOV CARTEIRA", "MEMB IBOV"],
  help: [
    "Ativos de um índice e o peso de cada um, com o resumo por setor e país (brapi /api/v2/indexes/composition). A B3 não licencia a carteira oficial: a composição é a carteira do maior ETF que replica o índice, da carteira mensal entregue à CVM — por isso é sempre aproximada, tem a data do mês do ETF (meses de atraso) e os pesos são da parte investida (sem caixa, compromissadas e derivativos, somando 100%). Para a carteira teórica do dia da B3 use MEMB. CARTEIRA compara com as suas posições (avaliadas como no EXPO): o peso de cada membro na carteira, o peso ativo (carteira − índice), a sobreposição (Σ mínimo dos dois pesos), o active share e as posições fora do índice.",
    "Members of an index and the weight of each, with the summary by sector and country (brapi /api/v2/indexes/composition). B3 does not license the official portfolio: the composition is the portfolio of the largest ETF tracking the index, from its monthly CVM filing — so it is always approximated, carries the ETF's month (months late) and the weights are of the invested part (no cash, repos or derivatives, summing to 100%). For B3's theoretical portfolio of the day use MEMB. CARTEIRA compares with your holdings (valued as in EXPO): each member's weight in the portfolio, the active weight (portfolio − index), the overlap (Σ of the smaller of the two weights), the active share and the holdings outside the index.",
  ],
  async render(v) {
    const tails = v.ctx.tails;
    const idx = tails.find((x) => INDEXES.includes(x)) ?? (v.ctx.security && /^[A-Z0-9]{4,5}$/.test(v.ctx.security) ? v.ctx.security : "IBOV");
    const month = tails.find((x) => MONTH.test(x));
    const port = inPortfolio(v);
    v.tool.replaceChildren(carteiraChip(v), el("span", { class: "fd-gap" }),
      ...INDEXES.slice(0, 9).map((x) => chip(x, x === idx, () => v.retail([...tails.filter((y) => !INDEXES.includes(y)), x]))),
      el("button", { class: "btn sm", onclick: () => v.run(`MEMB ${idx}`), title: t("Carteira teórica do dia (B3)", "B3 theoretical portfolio of the day") }, "MEMB"));
    loading(v, "brapi — /api/v2/indexes/composition");
    try {
      const d = await api(`/api/fundsv2/indexes/composition?${qs(port ? { scope: "portfolio", index: idx, referenceDate: month } : { symbols: idx, referenceDate: month, limit: 500 })}`,
        { signal: v.signal, timeoutMs: 120_000 });
      draw(v, d, port, idx);
    } catch (e) {
      showError(v, e);
    }
  },
});

function draw(v: View, d: any, port: boolean, idx: string) {
  const ix = (d.data?.indexes ?? [])[0];
  if (!ix) return fill(v.body, el("div", { class: "empty" }, t(`Sem composição para ${idx}`, `No composition for ${idx}`)));
  const rows: any[] = ix.holdings ?? [];
  const tf = ix.tracking_fund ?? {};
  v.subtitle(`${ix.name ?? idx} · ${t("via", "via")} ${tf.symbol ?? "ETF"} · ${date(ix.reference_date)}`);
  const p = d.portfolio;
  const cols: Col<any>[] = [
    { key: "rank", label: "#", num: true },
    { key: "symbol", label: "Ticker" },
    { key: "name", label: t("Nome", "Name") },
    { key: "sector", label: t("Setor", "Sector"), fmt: (x) => (x ? sectorName(x) : "—") },
    { key: "country", label: t("País", "Country"), fmt: (x) => x ?? "—" },
    { key: "weight", label: t("Peso no índice", "Index weight"), num: true, fmt: (x) => pc(x, 2) },
    ...(port ? [
      { key: "portfolio_weight", label: t("Na carteira", "In portfolio"), num: true, fmt: (x: any) => (x ? pc(x, 2) : "—") } as Col<any>,
      { key: "active_weight", label: t("Ativo", "Active"), num: true, fmt: (x: any) => spc(x, 2), cls: (x: any) => signClass(x) } as Col<any>,
    ] : []),
  ];
  const s = ix.summary ?? {};
  fill(v.body, el("div", { class: "fd-root" },
    el("div", { class: "fk-head" }, el("span", {}, t("Fonte", "Source"), srcTag(d)),
      el("span", {}, t("ETF de referência: ", "Tracking ETF: "), el("b", {}, `${tf.symbol ?? "—"}`), ` ${tf.name ?? ""}`)),
    note("Composição aproximada: carteira mensal do ETF que replica o índice (CVM), não a carteira teórica da B3 (use MEMB para a do dia). Pesos da parte investida, somando 100%.",
      "Approximated composition: the monthly portfolio of the ETF tracking the index (CVM), not B3's theoretical portfolio (use MEMB for today's). Weights of the invested part, summing to 100%.", true),
    el("div", { class: "kpis sm fd-kpis" },
      kpi(t("Ativos", "Members"), count(ix.holdings_count ?? rows.length)),
      kpi(t("Top 10", "Top 10"), pc(rows.slice(0, 10).reduce((a, r) => a + (r.weight ?? 0), 0), 1)),
      kpi(t("Carteira de", "Portfolio as of"), date(ix.reference_date)),
      p ? kpi(t("Sobreposição", "Overlap"), pc(p.overlap, 1), t("Σ mínimo (carteira, índice)", "Σ min (portfolio, index)")) : null,
      p ? kpi("Active share", pc(p.active_share, 1), t("½ Σ |carteira − índice|", "½ Σ |portfolio − index|")) : null,
      p ? kpi(t("Valor da carteira", "Portfolio value"), money(p.value)) : null),
    card(t("Membros", "Members"), table(rows, cols, { sortable: true, sec: (r) => r.symbol ?? null })),
    el("div", { class: "fd-cols" },
      (s.sectors ?? []).length ? card(t("Setor", "Sector"), mix((s.sectors as any[]).slice(0, 14).map((r) => ({ label: sectorName(r.sector), value: r.weight })))) : null,
      (s.countries ?? []).length > 1 ? card(t("País", "Country"), mix((s.countries as any[]).slice(0, 10).map((r) => ({ label: r.country_name ?? r.country, value: r.weight })))) : null,
      p && (p.outside_index ?? []).length ? card(t("Posições fora do índice", "Holdings outside the index"), table(p.outside_index, [
        { key: "symbol", label: "Ticker" }, { key: "portfolio_weight", label: t("Peso na carteira", "Portfolio weight"), num: true, fmt: (x) => pc(x, 2) }])) : null)));
  v.setExport(() => tableExport(`icomp_${idx}_${ix.reference_date}`, rows, cols));
  status(v, d, `${t("via", "via")} ${tf.symbol ?? "ETF"} ${ix.reference_date ?? ""}`, ix.reference_date);
}
