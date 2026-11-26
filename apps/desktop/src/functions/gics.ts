// GICS — the eleven GICS sectors as the SPDR funds that track them, strongest first (user capture 2026-11-16).
// One row per sector (XLK technology, XLV healthcare, XLE energy…), so the day's rotation reads top to bottom in
// eleven lines. Ranked on the change on screen: every refresh re-ranks, so the top row is the strongest sector now.
// Prices come from /api/quotes (the same path as CHART and W: Tiingo daily bars + the Finnhub live bar); a price that
// is not from the live stream carries a "*" whose tooltip says why (livequote.ts). Click a row for the sector's chart.
import "./gics.css";
import { api, qs } from "../api";
import { register } from "../command";
import { big, num, pct, signClass, t } from "../format";
import { actBtn, head, menuAct, numberKeys, redBar } from "../screen";
import { load, save } from "../state";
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

/** A B3 sector of an index portfolio (MMAP's groups): weight-averaged return, members up and down. */
export interface BrSector { id: string; name: string; name_en: string; ret: number | null; weight: number; n: number; n_quoted: number; members: { ticker: string; name: string; weight: number | null; ret: number | null; last: number | null }[] }
export const rankBr = (xs: BrSector[]): BrSector[] => xs.slice().sort((a, b) => Number(a.ret == null) - Number(b.ret == null) || (b.ret ?? 0) - (a.ret ?? 0));
const BR_INDEXES = ["IBOV", "IBXX", "IBRA", "SMLL", "IDIV"];

register({
  name: "GICS",
  title: ["Setores GICS", "Sectors"],
  tails: ["BR", "US"],
  usage: "GICS [BR|US]",
  help: [
    "Duas visões (94): EUA e B3 (GICS BR: os setores da carteira do dia do Ibovespa ou de outro índice da B3, com o retorno ponderado, o peso e quantos ativos sobem e caem; clique num setor para ver os ativos, num ativo para carregá-lo). Os onze setores GICS pelos fundos que os acompanham (SPDR: XLK tecnologia, XLV saúde, XLE energia…), do mais forte ao mais fraco. Ordenado pela variação na tela: a cada atualização (30 s) a ordem acompanha os preços, então a primeira linha é o setor mais forte agora. Um * ao lado do preço indica que ele não vem do fluxo ao vivo — passe o mouse e ele diz por quê. Preços da Tiingo com a cotação ao vivo da Finnhub (chave em SOURCES). Clique numa linha para abrir o gráfico do setor; IMAP abre o mapa do S&P 500 por setor.",
    "Two views (94): US and B3 (GICS BR: the sectors of today's Ibovespa portfolio, or of another B3 index, with the weighted return, the weight and how many stocks are up and down; click a sector for its stocks, a stock to load it). The eleven GICS sectors as the funds that track them (SPDR: XLK technology, XLV healthcare, XLE energy…), strongest first. Ranked on the change you can see: on every refresh (30 s) the order follows the prices, so the top row is the strongest sector now. A * beside a price means it is not coming from the live stream — hover it and it says why. Prices from Tiingo with the Finnhub live quote (key in SOURCES). Click a row to open that sector's chart; IMAP opens the S&P 500 map by sector.",
  ],
  async render(v: View) {
    const br = v.ctx.tails.includes("BR");
    const go = (x: "BR" | "US") => v.retail(x === "BR" ? ["BR"] : []);
    let index = load<string>("pbb.gics.index", "IBOV");
    let again: () => void = () => undefined;
    v.tool.replaceChildren(head(redBar({
      acts: [
        menuAct(94, t("Mercado", "Market"), () => [{ label: t("EUA (SPDR)", "US (SPDR)"), checked: !br, run: () => go("US") }, { label: t("B3 (carteira de índice)", "B3 (index portfolio)"), checked: br, run: () => go("BR") }]),
        ...(br ? [menuAct(95, t("Índice", "Index"), () => BR_INDEXES.map((x) => ({ label: x, checked: x === index, run: () => { index = x; save("pbb.gics.index", x); again(); } })))] : []),
        menuAct(96, t("Exportar", "Export"), () => [{ label: "Excel / CSV (.csv)", run: () => v.exportCsv?.() }]),
        actBtn(97, br ? t("Mapa | MMAP", "Map | MMAP") : t("Mapa | IMAP", "Map | IMAP"), () => v.run(br ? `MMAP${index === "IBOV" ? "" : ` ${index}`}` : "IMAP")),
      ],
      right: [br ? t("Setores da B3", "B3 Sectors") : t("Setores GICS", "GICS Sectors")],
    })));
    numberKeys(v, (n) => {
      const btn = n >= 94 && n <= 97 ? v.tool.querySelector<HTMLElement>(`.fa-bar [data-n="${n}"]`) : null;
      if (!btn) return false;
      setTimeout(() => btn.click());
      return true;
    });
    if (br) {
      const open = new Set<string>();
      let d: { groups: BrSector[]; asof: string | null; fetched_at: string; source: string; portfolio_date: string | null; stale_quotes?: string[]; errors: string[] } | null = null;
      const bcols: Col<any>[] = [
        { key: "name", label: t("Setor", "Sector"), cls: () => "lbl", fmt: (_, r) => (r.ticker ? el("span", { class: "gics-sub" }, r.ticker) : el("span", {}, el("span", { class: "gics-tog" }, open.has(r.id) ? "▾ " : "▸ "), t(r.name, r.name_en))), title: (r) => (r.ticker ? r.name : undefined) },
        { key: "ret", label: t("Var %", "Chg %"), num: true, width: "72px", fmt: (x) => (x == null ? "—" : signedPct(x)), cls: (x) => signClass(x) },
        { key: "weight", label: t("Peso", "Weight"), num: true, width: "64px", fmt: (x) => (x == null ? "—" : pct(x, 1)) },
        { key: "last", label: t("Último", "Last"), num: true, width: "76px", fmt: (x) => (x == null ? "" : num(x, 2)) },
        { key: "ad", label: t("Alta/Baixa", "Adv/Dcl"), num: true, width: "84px", raw: (r) => r.adv, fmt: (_, r) => (r.ticker ? "" : `${r.adv} / ${r.dcl}`) },
      ];
      const bpaint = () => {
        if (!d) return;
        const list = rankBr(d.groups).flatMap((g) => [{ ...g, adv: g.members.filter((m) => (m.ret ?? 0) > 0).length, dcl: g.members.filter((m) => (m.ret ?? 0) < 0).length },
          ...(open.has(g.id) ? g.members.slice().sort((a, b) => (b.ret ?? -9) - (a.ret ?? -9)).map((m) => ({ ...m, id: `${g.id}:${m.ticker}` })) : [])]);
        const s = v.body.scrollTop;
        fill(v.body, el("div", { class: "gics-root" }, table(list as any[], bcols, { sortable: false, fit: true, sec: (r: any) => r.ticker,
          onRow: (r: any) => { if (r.ticker) return v.link(r.ticker); if (!open.delete(r.id)) open.add(r.id); bpaint(); } })));
        v.body.scrollTop = s;
      };
      const bget = async (first = false) => {
        if (first) loading(v, "B3 · brapi");
        try {
          d = await api<any>(`/api/mmap?${qs({ mode: "sector", index })}`, { signal: v.signal, timeoutMs: 60_000 });
          bpaint();
          v.status({ source: d!.source, ingested: d!.fetched_at, base: t(`${index}: carteira de ${d!.portfolio_date ?? "—"} · ${big(d!.groups.reduce((n, g) => n + g.n_quoted, 0))} cotados`, `${index}: portfolio of ${d!.portfolio_date ?? "—"} · ${big(d!.groups.reduce((n, g) => n + g.n_quoted, 0))} quoted`),
            badge: d!.stale_quotes?.length || d!.errors?.length ? "stale" : "fresh", badgeText: d!.stale_quotes?.length ? "cache" : "60 s" });
        } catch (e) {
          if (v.signal.aborted) return;
          if (first || !d) showError(v, e);
          else v.status({ source: d.source, ingested: d.fetched_at, base: (e as Error).message, badge: "stale", badgeText: t("falha", "failed") });
        }
      };
      again = () => { d = null; open.clear(); void bget(true); };
      v.setExport(() => ({ name: `b3_sectors_${index}`, header: ["sector", "ticker", "name", "weight", "change", "last"],
        rows: (d?.groups ?? []).flatMap((g) => [[t(g.name, g.name_en), "", "", g.weight, g.ret, null], ...g.members.map((m) => [t(g.name, g.name_en), m.ticker, m.name, m.weight, m.ret, m.last])]) }));
      await bget(true);
      const every = setInterval(() => void bget(), 60_000);
      v.onDispose(() => clearInterval(every));
      return;
    }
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
