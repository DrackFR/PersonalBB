// GICS — the eleven GICS sectors as the SPDR funds that track them, strongest first (user capture 2026-11-16).
// One row per sector (XLK technology, XLV healthcare, XLE energy…), so the day's rotation reads top to bottom in
// eleven lines. Ranked on the change on screen: every refresh re-ranks, so the top row is the strongest sector now.
// Prices come from /api/quotes (the same path as CHART and W: Tiingo daily bars + the Finnhub live bar); a price that
// is not from the live stream carries a "*" whose tooltip says why (livequote.ts). Click a row for the sector's chart.
import "./gics.css";
import { register } from "../command";
import { num, signClass, t } from "../format";
import type { View } from "../types";
import { el, fill, loading, showError, table, type Col } from "../ui";
import { fetchQuotes, marks, shortId, signedPct, type QRow } from "./livequote";

const EVERY = 30_000;

/** The Select Sector SPDR funds, one per GICS sector. */
export const SECTORS: [id: string, pt: string, en: string][] = [
  ["XLK.US", "Tecnologia", "Technology"], ["XLV.US", "Saúde", "Healthcare"], ["XLF.US", "Financeiro", "Financials"],
  ["XLY.US", "Consumo discr.", "Consumer Disc."], ["XLP.US", "Consumo básico", "Cons. Staples"], ["XLE.US", "Energia", "Energy"],
  ["XLI.US", "Industrial", "Industrials"], ["XLB.US", "Materiais", "Materials"], ["XLU.US", "Utilidades", "Utilities"],
  ["XLRE.US", "Imobiliário", "Real Estate"], ["XLC.US", "Comunicação", "Communication"],
];

interface Row { id: string; ticker: string; sector: string; q?: QRow }

/** Strongest first by % change; sectors without a price go last, in the fixed order. */
export function rank(rows: Row[]): Row[] {
  return rows.slice().sort((a, b) => {
    const x = a.q?.pct, y = b.q?.pct;
    if (x == null && y == null) return 0;
    if (x == null) return 1;
    if (y == null) return -1;
    return y - x;
  });
}

register({
  name: "GICS",
  title: ["Setores GICS", "Sectors"],
  usage: "GICS",
  help: [
    "Os onze setores GICS pelos fundos que os acompanham (SPDR: XLK tecnologia, XLV saúde, XLE energia…), do mais forte ao mais fraco. Ordenado pela variação na tela: a cada atualização (30 s) a ordem acompanha os preços, então a primeira linha é o setor mais forte agora. Um * ao lado do preço indica que ele não vem do fluxo ao vivo — passe o mouse e ele diz por quê. Preços da Tiingo com a cotação ao vivo da Finnhub (chave em SOURCES). Clique numa linha para abrir o gráfico do setor.",
    "The eleven GICS sectors as the funds that track them (SPDR: XLK technology, XLV healthcare, XLE energy…), strongest first. Ranked on the change you can see: on every refresh (30 s) the order follows the prices, so the top row is the strongest sector now. A * beside a price means it is not coming from the live stream — hover it and it says why. Prices from Tiingo with the Finnhub live quote (key in SOURCES). Click a row to open that sector's chart.",
  ],
  async render(v: View) {
    let rows: Row[] = SECTORS.map(([id, pt, en]) => ({ id, ticker: shortId(id), sector: t(pt, en) }));
    const cols: Col<Row>[] = [
      { key: "ticker", label: "Ticker", width: "64px" },
      { key: "sector", label: t("Setor", "Sector"), cls: () => "lbl" },
      { key: "last", label: t("Último", "Last"), num: true, width: "88px", raw: (r) => r.q?.last,
        cls: (_, r) => signClass(r.q?.pct),
        fmt: (_, r) => {
          if (r.q?.last == null) return "—";
          const m = marks(r.q);
          return el("span", {}, num(r.q.last, 2), m.live ? null : el("sup", { class: "gics-star", title: m.why }, "*"),
            m.stale ? el("span", { class: "gics-stale", title: m.staleWhy }, "STALE") : null);
        } },
      { key: "pct", label: t("Var %", "Chg %"), num: true, width: "72px", raw: (r) => r.q?.pct,
        cls: (_, r) => signClass(r.q?.pct), fmt: (_, r) => signedPct(r.q?.pct) },
    ];
    const paint = () => {
      const s = v.body.scrollTop;
      fill(v.body, el("div", { class: "gics-root" },
        table(rows, cols, { sortable: false, fit: true, onRow: (r) => v.run(`${r.id} CHART`), sec: (r) => r.id })));
      v.body.scrollTop = s;
    };
    let fetchedAt: string | null = null;
    const refresh = async (first = false) => {
      if (first) loading(v, "Tiingo · Finnhub");
      try {
        const q = await fetchQuotes(SECTORS.map(([id]) => id), v.signal);
        rows = rank(rows.map((r) => ({ ...r, q: q.get(r.id) })));
        fetchedAt = new Date().toISOString();
      } catch (e) {
        if (first) return showError(v, e);
      }
      paint();
      const notLive = rows.filter((r) => r.q?.last != null && !marks(r.q).live).length;
      v.status({ source: "Tiingo · Finnhub", ingested: fetchedAt,
                 base: t(`${notLive} de 11 fora do fluxo ao vivo (*) · clique = gráfico`, `${notLive} of 11 not from the live stream (*) · click = chart`),
                 badge: notLive ? "stale" : "fresh", badgeText: "30 s" });
    };
    v.setExport(() => ({ name: "gics_sectors", header: ["Rank", "Ticker", "Sector", "Last", "Change %", "Date", "Source", "Live"],
      rows: rows.map((r, i) => [i + 1, r.ticker, r.sector, r.q?.last, r.q?.pct, r.q?.date, r.q?.source, r.q && marks(r.q).live ? "yes" : "no"]) }));
    await refresh(true);
    const timer = setInterval(() => void refresh(), EVERY);
    v.onDispose(() => clearInterval(timer));
  },
});
