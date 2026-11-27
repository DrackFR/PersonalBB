// GMM — Global Macro Movers, a "360 of the day, month and year": the 8 largest moves up and down over 1D, 1M, YTD
// or 1Y in six columns (indices & macro, stocks & themes, commodities, FX & dollar, sovereign rates, crypto), from
// official quotes or from Hyperliquid perps (synthetic 24/7 contracts). Layout follows the Bloomberg launchpad
// component ("Most Up" / "Most Down", grey column headers with a sort arrow, tiles shaded by magnitude) with the
// reference's sparkline at the right of every tile.
import "./gmm.css";
import { api } from "../api";
import { register } from "../command";
import { big, date, num, t } from "../format";
import { menuAct, actBtn, head, numberKeys, redBar } from "../screen";
import { load, save } from "../state";
import type { View } from "../types";
import { el, fill, loading, showError, sparkDir, sparkMarks } from "../ui";

interface PerpInfo {
  dex: string; coin: string; mark: number | null; oracle: number | null; premium_pct: number | null;
  funding_1h_pct: number | null; funding_8h_pct: number | null; oi_usd: number | null; vol_usd: number | null; prev_24h: number | null;
}
interface Tile {
  id: string; name: string; name_en: string; move: number; unit: "%" | "bp";
  last: number | null; chg: number | null; chg_pct: number | null; asof: string | null;
  source: string; cmd: string | null; sec: string | null; state: string; rank: number;
  period: string; base_date: string | null; spark: number[] | null; spark_kind: string | null;
  perp: boolean; perp_info: PerpInfo | null; long_name?: string; long_name_en?: string;
  window?: string;                               // rolling window of a CoinGecko number ("30d" | "365d"), not the base date
}
interface Column {
  id: string; name: string; name_en: string; unit: string; up: Tile[]; down: Tile[]; n: number; n_up: number; n_down: number;
  source: string; asof: string | null; perp: boolean;
  pending?: number;                              // candidates still waiting for data: the column ranks a partial set
  window?: string | null;
}
/** Sovereign 10y CDS levels at Damodaran's snapshot date (annual): a level at one date, shown under the board, never ranked
 *  with the period's moves. */
interface CdsRow { country: string; rating: string | null; cds_bp: number }
interface Cds {
  as_of?: string | null; source: string; url?: string; stale?: boolean; n?: number; n_na?: number; error?: string;
  widest?: CdsRow[]; tightest?: CdsRow[]; majors?: CdsRow[];
}
interface Payload {
  period: Period; src: "official" | "perp"; start: string | null; cds?: Cds;
  columns: Column[]; fetched_at: string; sources: Record<string, string>;
  notes: { pt: string; en: string; error?: boolean }[]; errors: Record<string, string>; limited: boolean;
  perp?: { dexes: string[]; min_volume: number; funding: string };
}
type Side = "up" | "down";
type Period = "1D" | "1M" | "YTD" | "1Y";

const PERIODS: Period[] = ["1D", "1M", "YTD", "1Y"];
const SLOTS = 8;
const OPTS_KEY = "pbb.gmm.opts";
const EVERY_S = [30, 60, 120, 300];
/** `hide`: columns left out of the board; `sparks`: the mini charts; `every`: seconds between refreshes. */
interface GmmOpts { hide: string[]; sparks: boolean; every: number }
const sgn = (x: number) => (x > 0 ? "+" : x < 0 ? "-" : "");
/** Decimals for a level: yields 3, FX 4 below 100, small prices more. */
function digits(x: number, col: string, bond: boolean): number {
  const a = Math.abs(x);
  if (bond) return 3;
  if (col === "fx") return a < 100 ? 4 : 2;
  return a >= 10 ? 2 : a >= 1 ? 3 : a >= 0.01 ? 4 : 6;
}
const level = (x: number | null, col: string, bond: boolean) => (x == null ? "—" : num(x, digits(x, col, bond)));
const change = (x: number | null, last: number | null, col: string, bond: boolean) =>
  (x == null ? "—" : `${x < 0 ? "-" : ""}${num(Math.abs(x), digits(last ?? x, col, bond))}`);
const asof = (s: string | null) => (!s ? "—" : s.length > 10 ? new Date(s).toLocaleString(t("pt-BR", "en-US"), { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" }) : date(s));
const moveText = (tl: Tile) => {
  const a = Math.abs(tl.move);
  return `${sgn(tl.move)}${num(a, tl.unit === "bp" ? (a >= 100 ? 0 : 1) : a >= 100 ? 1 : 2)}`;
};
/** A CoinGecko rolling window ("30d" / "365d"): the number does not use the board's base date. */
const windowText = (w: string | null | undefined) => (!w ? "" : w === "30d" ? t("30 dias corridos (CoinGecko)", "rolling 30 days (CoinGecko)")
  : w === "365d" ? t("365 dias corridos (CoinGecko)", "rolling 365 days (CoinGecko)") : w);
const periodName = (p: Period) => ({ "1D": t("dia", "day"), "1M": t("mês", "month"), YTD: t("no ano", "year to date"), "1Y": t("12 meses", "12 months") })[p];
const sparkText = (k: string | null) => (k === "d30" ? t("últimos ~30 fechamentos diários (sem intraday)", "last ~30 daily closes (no intraday)")
  : k === "d" ? t("fechamentos diários desde a data-base", "daily closes since the base date")
  : k === "1h" ? t("candles de 1 h do perp nas últimas 24 h", "perp 1 h candles over the last 24 h")
  : k === "cg1h" ? t("série horária de 24 h da CoinGecko", "CoinGecko hourly series over 24 h")
  : k === "hl1d" ? t("forma: fechamentos diários do perp da moeda na Hyperliquid na mesma janela (preço de perp, não spot)", "shape: daily closes of the coin's Hyperliquid perp over the same window (perp price, not spot)")
  : t("sem gráfico (sem histórico)", "no chart (no history)"));

/** Sparkline that stretches with the tile (viewBox + non-scaling stroke): the app's sparkline look — neutral line,
 *  red/green tail by the line's own move (ui.sparkMarks). */
function spark(values: number[] | null): SVGSVGElement | null {
  if (!values || values.length < 2) return null;
  const ns = "http://www.w3.org/2000/svg";
  const W = 100, H = 40;
  const min = Math.min(...values), max = Math.max(...values), span = max - min || 1;
  const pts = values.map((v, i) => [(i / (values.length - 1)) * W, H - 2 - ((v - min) / span) * (H - 4)] as [number, number]);
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  svg.setAttribute("preserveAspectRatio", "none");
  svg.setAttribute("class", "gmm-spark");
  svg.setAttribute("aria-hidden", "true");
  sparkMarks(svg, pts, sparkDir(values), true);
  return svg;
}

register({
  name: "GMM",
  title: ["Global Macro Movers", "Global Macro Movers"],
  tails: [...PERIODS, "PERP"],
  usage: "GMM [1D|1M|YTD|1Y] [PERP]",
  help: [
    "Global Macro Movers — um 360 do dia, do mês e do ano: as 8 maiores altas e as 8 maiores baixas em seis colunas — Índices e macro, Ações e temas (ações dos EUA, ETFs setoriais/temáticos/fator e as maiores da B3 com BOVA11, SMAL11, IVVB11, DIVO11, HASH11, GOLD11), Commodities, Câmbio e dólar, Juros soberanos e Cripto. "
    + "PERÍODO (botões ou GMM 1M / GMM YTD / GMM 1Y): 1D = variação do dia; 1M, YTD e 1Y = do último fechamento até 31 dias atrás, até 31/12 do ano passado ou até 365 dias atrás ao último preço — a mesma data-base em todas as colunas; cada coluna reordena pelo período escolhido e o número grande, a variação e o gráfico se referem a ele. Um ativo sem dado para o período fica de fora (com nota), nunca aparece com outra janela. Cripto 1M/1Y usa as variações de 30 / 365 dias corridos da CoinGecko — janela própria, indicada no cabeçalho da coluna e na dica, e o gráfico é o do perp da moeda na Hyperliquid na mesma janela;cripto YTD vem dos candles diários do perp da moeda na Hyperliquid (marcado P). "
    + "Juros seguem a convenção do Bloomberg: 'Maiores altas' = preço sobe = juro cai, por isso mostram bp negativo; são fechamentos oficiais — Treasury 2/5/10/30 anos, zona do euro AAA (BCE), JGB (MoF), gilts 5/10 anos (BoE), DI1 1/2/5/10 anos (ajuste da B3, flat-forward) e Tesouro IPCA+. Em 1D a comparação é com o pregão imediatamente anterior; nos outros períodos, com o fechamento na data-base ou até 7 dias antes — um prazo sem esse dado fica de fora, com nota. "
    + "Câmbio mostra a moeda contra o dólar (alta = a moeda valorizou; cotações USDxxx são invertidas), mantendo o último valor e a variação na cotação usual; DXY é o próprio dólar. "
    + "GRÁFICO à direita de cada bloco: 1D = últimos ~30 fechamentos diários no modo oficial (sem intraday) ou candles de 1 h nos perps; 1M/YTD/1Y = fechamentos diários desde a data-base. A linha é neutra; o trecho final fica verde se a própria linha subiu no período e vermelho se caiu. "
    + "PERP 24/7 (botão ou GMM PERP): todas as colunas passam a vir dos perps da Hyperliquid onde existem — cripto do DEX principal e perps sintéticos HIP-3 (xyz, para, io…) de índices, ETFs de países, ações, ETFs temáticos, energia, metais, EUR/GBP/JPY e taxas dos EUA. São contratos sintéticos 24/7: fora do pregão do ativo o preço é formado pelos traders do perp, não pela bolsa. Só entram mercados com volume de 24 h de pelo menos US$ 250 mil; mercados pré-IPO/privados (SpaceX, OpenAI, Anthropic…) e ETFs alavancados ficam de fora. Os nomes seguem o padrão 'NVDA-Perp' e a dica traz o DEX, a marcação, o preço do oráculo, o prêmio (marcação contra oráculo, %), o funding (taxa por hora da Hyperliquid e o equivalente em 8 h), o open interest e o volume de 24 h. 1D = marcação contra o preço de 24 h atrás; 1M/YTD/1Y = candles diários (UTC). Juros usa os juros oficiais do mesmo período quando há menos de 2 perps de taxa com o volume mínimo ou quando algum ainda não tem dado do período (a nota diz o motivo); a B3 só tem o perp do EWZ. Perps do catálogo com pouco volume e perps líquidos que a API não permite identificar com certeza são listados em nota, fora do ranking. Os candles respeitam o limite de requisições da Hyperliquid (≈15–20 perps por minuto): na primeira carga de 1M/YTD/1Y as colunas ainda incompletas ficam marcadas 'parcial' no cabeçalho e se completam em alguns minutos. Se a atualização de um DEX falhar, o último instantâneo (de até 10 min) é usado e o aviso aparece em vermelho."
    + "Quanto mais forte a cor, maior o movimento dentro da coluna; casas vazias ficam escuras (nunca são preenchidas com movimentos do lado oposto). Sufixo d = cotação com atraso (brapi), c = fechamento, P = perp. A seta é a direção da última mudança entre atualizações; um valor que mudou pisca. Clique seleciona o bloco e, quando é um ativo oficial (Ibovespa, Brent, WTI, ouro, dólar, ações, cripto com par em dólar), carrega-o no grupo; duplo clique ou Enter abre o gráfico, TRA, a curva ou o monitor — num perp, a tela do ativo oficial quando existe (NVDA → NVDA US CHART, SP500 → ^GSPC TRA 1Y, CL → WTI.CMD CHART). Clique no cabeçalho inverte a ordem da coluna. O painel consulta a cada 60 s; uma fonte fora do ar deixa as demais colunas funcionando. A exportação (CSV) traz período, fonte, se é perp e a data de cada valor.",
    "Global Macro Movers — a 360 of the day, month and year: the 8 largest moves up and the 8 largest down in six columns — Indices & macro, Stocks & themes (US stocks, sector/thematic/factor ETFs and the largest B3 names with BOVA11, SMAL11, IVVB11, DIVO11, HASH11, GOLD11), Commodities, FX & dollar, Sovereign rates and Crypto. "
    + "PERIOD (buttons or GMM 1M / GMM YTD / GMM 1Y): 1D = the day's change; 1M, YTD and 1Y = from the last close on or before 31 days ago, Dec 31 of last year or 365 days ago to the latest price — the same base date in every column; every column re-ranks by the chosen period and the big number, the change and the chart refer to it. An instrument without data for the period is left out (with a note), never shown with another window. Crypto 1M/1Y uses CoinGecko's rolling 30 / 365-day changes — its own window, shown in the column header and the tooltip, and the chart is the coin's Hyperliquid perp over the same window;crypto YTD comes from the daily candles of the coin's Hyperliquid perp (marked P). "
    + "Rates follow Bloomberg's convention: 'Most Up' = price up = yield down, hence negative bp; they are official closes — Treasury 2/5/10/30Y, euro-area AAA (ECB), JGB (MoF), gilts 5/10Y (BoE), DI1 1/2/5/10Y (B3 settlement, flat-forward) and Tesouro IPCA+. 1D compares with the immediately previous session; other periods with the close on the base date or up to 7 days before — a tenor without it is left out, with a note. "
    + "FX shows each currency against the dollar (up = the currency appreciated; USDxxx quotes are inverted), keeping the last value and change in the usual quote; DXY is the dollar itself. "
    + "CHART at the right of each tile: 1D = last ~30 daily closes in official mode (no intraday) or 1 h candles for perps; 1M/YTD/1Y = daily closes since the base date. The line is neutral; its last stretch is green when the line itself rose over the period and red when it fell. "
    + "PERP 24/7 (button or GMM PERP): every column comes from Hyperliquid perps where they exist — crypto from the main DEX and HIP-3 synthetic perps (xyz, para, io…) on indices, country ETFs, stocks, thematic ETFs, energy, metals, EUR/GBP/JPY and US rates. These are synthetic 24/7 contracts: outside the underlying's session the price is set by perp traders, not by the exchange. Only markets with at least US$ 250k of 24 h volume are shown; pre-IPO/private markets (SpaceX, OpenAI, Anthropic…) and leveraged ETFs are left out. Names read 'NVDA-Perp' and the tooltip gives the DEX, the mark, the oracle price, the premium (mark vs oracle, %), the funding (Hyperliquid's hourly rate and its 8 h equivalent), open interest and 24 h volume. 1D = mark vs the price 24 h ago; 1M/YTD/1Y = daily candles (UTC). Rates shows official yields for the same period when fewer than 2 rate perps reach the minimum volume or one still lacks data for the period (the note gives the reason); B3 only has the EWZ perp. Catalogued perps with too little volume and liquid perps the API does not let us identify for sure are listed in a note, outside the ranking. Candles respect Hyperliquid's request limit (≈15–20 perps a minute): on the first 1M/YTD/1Y load the columns still incomplete are marked 'partial' in the header and fill in within a few minutes. If a DEX refresh fails, its last snapshot (up to 10 min old) is used and the warning shows in red."
    + "Stronger colour = bigger move within the column; empty slots stay dark (never padded with opposite-direction moves). Suffix d = delayed quote (brapi), c = close, P = perp. The arrow is the direction of the last change between refreshes; a changed value flashes. Click selects a tile and, for an official security (Ibovespa, Brent, WTI, gold, dollar, stocks, crypto with a dollar pair), loads it into the group; double-click or Enter opens the chart, TRA, curve or monitor — on a perp, the official instrument's screen when there is one (NVDA → NVDA US CHART, SP500 → ^GSPC TRA 1Y, CL → WTI.CMD CHART). Click a column header to reverse its order. The panel polls every 60 s; a source that is down leaves the other columns working. The export (CSV) carries the period, source, perp flag and each value's date.",
  ],
  async render(v: View) {
    const tails = v.ctx.tails;
    const period: Period = (PERIODS.find((p) => tails.includes(p)) ?? "1D");
    const perpMode = tails.includes("PERP");
    const go = (p: Period, perp: boolean) => v.retail([...(p !== "1D" ? [p] : []), ...(perp ? ["PERP"] : [])]);
    const chip = (on: boolean, label: string, click: () => void, title?: string) =>
      el("button", { class: `chip ${on ? "on" : ""}`, title, onclick: click }, label);
    const opts: GmmOpts = { hide: [], sparks: true, every: 60, ...load<Partial<GmmOpts>>(OPTS_KEY, {}) };
    const keep = (p: Partial<GmmOpts>) => { Object.assign(opts, p); save(OPTS_KEY, opts); paintBoard(); };
    const shownCols = () => { const all = data?.columns ?? [], on = all.filter((c) => !opts.hide.includes(c.id)); return on.length ? on : all; };
    const bar = redBar({
      acts: [
        menuAct(94, t("Opções", "Options"), () => [
          ...PERIODS.map((p, i) => ({ label: `${p} · ${periodName(p)}`, checked: p === period, head: i ? undefined : t("PERÍODO", "PERIOD"), run: () => go(p, perpMode) })),
          { label: t("Oficial", "Official"), checked: !perpMode, sep: true, head: t("FONTE", "SOURCE"), run: () => go(period, false) }, { label: "Perp 24/7", checked: perpMode, run: () => go(period, true) },
          { label: t("Desfazer inversões de ordem", "Undo reversed orders"), sep: true, disabled: !reversed.size, run: () => { reversed.clear(); paintBoard(); } },
          { label: t("Abrir no Launchpad", "Open in Launchpad"), run: () => v.run(`LP GMM${period !== "1D" ? ` ${period}` : ""}${perpMode ? " PERP" : ""}`) }]),
        menuAct(95, t("Exportar", "Export"), () => [{ label: "Excel / CSV (.csv)", run: () => v.exportCsv?.() }]),
        menuAct(96, t("Configurações", "Settings"), () => [
          ...(data?.columns ?? []).map((c, i) => ({ label: t(c.name, c.name_en), checked: !opts.hide.includes(c.id), head: i ? undefined : t("COLUNAS", "COLUMNS"),
            disabled: !opts.hide.includes(c.id) && shownCols().length === 1, run: () => keep({ hide: opts.hide.includes(c.id) ? opts.hide.filter((x) => x !== c.id) : [...opts.hide, c.id] }) })),
          { label: t("Minigráficos", "Mini charts"), checked: opts.sparks, sep: true, head: t("EXIBIÇÃO", "DISPLAY"), run: () => keep({ sparks: !opts.sparks }) },
          ...EVERY_S.map((x, i) => ({ label: t(`A cada ${x} s`, `Every ${x} s`), checked: x === opts.every, sep: i === 0, head: i ? undefined : t("ATUALIZAR", "REFRESH"), run: () => { keep({ every: x }); arm(); } })),
          { label: t("Atualizar agora", "Refresh now"), run: () => void paint(false) },
          { label: t("Restaurar padrão", "Restore defaults"), sep: true, run: () => { keep({ hide: [], sparks: true, every: 60 }); arm(); } }]),
        actBtn(97, t("Índices mundiais | WEI", "World indices | WEI"), () => v.run("WEI")),
      ],
      right: ["Global Macro Movers"],
    });
    numberKeys(v, (n) => {
      const btn = n >= 94 && n <= 97 ? v.tool.querySelector<HTMLElement>(`.fa-bar [data-n="${n}"]`) : null;
      if (!btn) return false;
      setTimeout(() => btn.click());
      return true;
    });
    v.tool.replaceChildren(head(bar, el("div", { class: "fa-line gmm-ctl" },
      ...PERIODS.map((p) => chip(p === period, p, () => go(p, perpMode), t(`Período: ${periodName(p)}`, `Period: ${periodName(p)}`))),
      el("span", { style: { width: "10px" } }),
      chip(!perpMode, t("Oficial", "Official"), () => go(period, false), t("Cotações e fechamentos oficiais (brapi, Treasury, BCE, MoF, BoE, B3, CoinGecko)", "Official quotes and closes (brapi, Treasury, ECB, MoF, BoE, B3, CoinGecko)")),
      chip(perpMode, "Perp 24/7", () => go(period, true), t("Perps da Hyperliquid: contratos sintéticos 24/7 — fora do pregão o preço vem do mercado de perp, não da bolsa", "Hyperliquid perps: synthetic 24/7 contracts — outside the session the price comes from the perp market, not the exchange")))));

    let data: Payload | null = null;
    let selected: string | null = null;            // `${side}:${tile id}`
    const reversed = new Set<string>();           // `${side}:${column id}`
    const prevLast = new Map<string, number>();   // tile id -> last value at the previous refresh
    const tick = new Map<string, number>();       // tile id -> direction of its last change (+1 / -1)
    let flashing = new Set<string>();

    const root = el("div", { class: "gmm-root" });

    const tileEl = (tl: Tile | undefined, side: Side, col: Column, maxAbs: number, emptyText: string) => {
      if (!tl) return el("div", { class: "gmm-tile gmm-empty", "aria-hidden": "true" }, el("div", { class: "gmm-name" }, emptyText));
      const ratio = maxAbs ? Math.abs(tl.move) / maxAbs : 0;
      const lvl = ratio >= 2 / 3 ? 3 : ratio >= 1 / 3 ? 2 : 1;
      const key = `${side}:${tl.id}`;
      const dir = tick.get(tl.id) ?? Math.sign(tl.chg ?? 0);
      const bond = tl.unit === "bp";
      // Tick arrow colour: green when the price went up (for a yield, when it went down).
      const good = bond ? dir < 0 : dir > 0;
      const right = bond ? (tl.chg_pct == null ? "—" : `${sgn(tl.chg_pct)}${num(Math.abs(tl.chg_pct), 2)}%`) : change(tl.chg, tl.last, col.id, bond);
      const name = t(tl.name, tl.name_en);
      const long = tl.long_name ? t(tl.long_name, tl.long_name_en ?? tl.long_name) : null;
      const p = tl.perp_info;
      const since = tl.base_date ? t(` desde ${date(tl.base_date)}`, ` since ${date(tl.base_date)}`)
        : tl.window ? ` (${windowText(tl.window)})` : tl.period === "1D" && tl.perp ? t(" em 24 h", " over 24 h") : "";
      const hint = [
        `${name}${long && long !== name ? ` — ${long}` : ""} · ${tl.id}`,
        `${t("Variação", "Move")} ${tl.period}${since}: ${moveText(tl)} ${tl.unit}${bond ? t(" na taxa (preço no sentido oposto)", " in yield (price moves the other way)") : ""}`,
        `${t("Último", "Last")}: ${level(tl.last, col.id, bond)}${bond ? " %" : ""} · ${t("variação", "change")} ${bond ? change(tl.chg, tl.last, col.id, bond) + " p.p." : change(tl.chg, tl.last, col.id, bond)}${tl.chg_pct != null ? ` (${sgn(tl.chg_pct)}${num(Math.abs(tl.chg_pct), 2)}%)` : ""}`,
        ...(p ? [
          t("Perp — contrato sintético 24/7: fora do pregão do ativo o preço vem do mercado de perp, não da bolsa.", "Perp — synthetic 24/7 contract: outside the underlying's session the price comes from the perp market, not the exchange."),
          `${t("Venue", "Venue")}: Hyperliquid ${p.dex ? `(DEX ${p.dex})` : t("(DEX principal)", "(main DEX)")} · ${p.coin}`,
          `${t("Marcação", "Mark")} ${level(p.mark, col.id, bond)} · ${t("oráculo", "oracle")} ${level(p.oracle, col.id, bond)} · ${t("prêmio", "premium")} ${p.premium_pct == null ? "—" : `${sgn(p.premium_pct)}${num(Math.abs(p.premium_pct), 3)}%`}`,
          `Funding: ${p.funding_1h_pct == null ? "—" : `${sgn(p.funding_1h_pct)}${num(Math.abs(p.funding_1h_pct), 4)}% ${t("por hora", "per hour")} (≈ ${sgn(p.funding_8h_pct ?? 0)}${num(Math.abs(p.funding_8h_pct ?? 0), 4)}% ${t("em 8 h", "per 8 h")})`}`,
          `Open interest: US$ ${big(p.oi_usd)} · ${t("volume 24 h", "24 h volume")}: US$ ${big(p.vol_usd)}`,
        ] : []),
        `${t("Gráfico", "Chart")}: ${sparkText(tl.spark ? tl.spark_kind : null)}`,
        `${t("Fonte", "Source")}: ${tl.source} · ${t("data", "as of")} ${asof(tl.asof)}${tl.state === "d" ? t(" · com atraso", " · delayed") : tl.state === "c" ? t(" · fechamento", " · close") : tl.state === "p" ? t(" · instantâneo do mercado de perp", " · perp market snapshot") : ""}`,
        [tl.sec ? t(`Clique: carregar ${tl.sec} no grupo`, `Click: load ${tl.sec} into the group`) : t("Clique: selecionar", "Click: select"),
         tl.cmd ? t(`duplo clique: ${tl.cmd}`, `double-click: ${tl.cmd}`) : (tl.perp ? t("sem tela oficial para este ativo", "no official screen for this asset") : "")].filter(Boolean).join(" · "),
      ].join("\n");
      const node = el("div", {
        class: `gmm-tile gmm-l${lvl}${selected === key ? " gmm-sel" : ""}${flashing.has(tl.id) ? " gmm-flash" : ""}`,
        tabindex: "0", role: "button", title: hint, "data-key": key,
        "aria-label": `${name} ${moveText(tl)} ${tl.unit}`,
        onclick: () => pick(node, key, tl),
        ondblclick: () => { if (tl.cmd) v.run(tl.cmd); },
        onkeydown: (e: KeyboardEvent) => {
          if (e.key === "Enter" && tl.cmd) { e.preventDefault(); v.run(tl.cmd); }
          else if (e.key === " ") { e.preventDefault(); pick(node, key, tl); }
        },
      },
        el("div", { class: "gmm-name" }, el("span", { class: "gmm-nm" }, name), tl.perp ? el("span", { class: "gmm-p", title: "Perp" }, "P") : null),
        el("div", { class: "gmm-box" },
          el("div", { class: "gmm-txt" },
            el("div", { class: "gmm-big" },
              el("span", { class: "gmm-num" }, moveText(tl)),
              el("span", { class: "gmm-unit" }, tl.unit)),
            el("div", { class: "gmm-foot" },
              el("span", { class: "gmm-last" },
                dir ? el("span", { class: `gmm-arr ${good ? "gmm-tick-up" : "gmm-tick-down"}` }, dir > 0 ? "↑" : "↓") : null,
                level(tl.last, col.id, bond),
                tl.state && tl.state !== "p" ? el("span", { class: "gmm-st" }, tl.state) : null),
              el("span", { class: "gmm-right" }, right))),
          opts.sparks ? el("div", { class: "gmm-sp" }, spark(tl.spark)) : null));
      return node;
    };

    function pick(node: HTMLElement, key: string, tl: Tile) {
      root.querySelectorAll(".gmm-sel").forEach((x) => x.classList.remove("gmm-sel"));
      node.classList.add("gmm-sel");
      selected = key;
      if (tl.sec) v.link(tl.sec);
    }

    const section = (side: Side) => {
      const cells: HTMLElement[] = [];
      const columns = shownCols();
      for (const col of columns) {
        const rkey = `${side}:${col.id}`;
        const rev = reversed.has(rkey);
        const list = rev ? [...col[side]].reverse() : col[side];
        const maxAbs = Math.max(0, ...col[side].map((x) => Math.abs(x.move)));
        // Most Up is sorted descending (↓), Most Down ascending (↑); the header click reverses it.
        const arrow = (side === "up") !== rev ? "↓" : "↑";
        const toggle = () => { rev ? reversed.delete(rkey) : reversed.add(rkey); paintBoard(); };
        cells.push(el("div", {
          class: "gmm-head", role: "button", tabindex: "0",
          title: [t(`${col.name} — ${col.n} instrumentos no período ${data!.period}: ${col.n_up} em alta, ${col.n_down} em baixa`, `${col.name_en} — ${col.n} instruments over ${data!.period}: ${col.n_up} up, ${col.n_down} down`),
                  `${t("Fonte", "Source")}: ${col.source}${col.perp ? t(" (perps: contratos sintéticos 24/7)", " (perps: synthetic 24/7 contracts)") : ""}`,
                  col.id === "crypto" && !col.perp ? t("Substitui a coluna Sovereign CDS do original (sem CDS diário gratuito; os níveis anuais estão na faixa abaixo).", "Replaces the original's Sovereign CDS column (no free daily CDS; the annual levels are in the strip below).") : "",
                  col.id === "bonds" ? t("Maiores altas = juro cai (preço sobe).", "Most Up = yield down (price up).") : "",
                  col.window ? t(`Janela: ${windowText(col.window)} — não a data-base das outras colunas.`, `Window: ${windowText(col.window)} — not the other columns' base date.`) : "",
                  col.pending ? t(`Parcial: ${col.pending} candidatos ainda sem dados do período (limite de requisições da Hyperliquid); o ranking pode mudar nas próximas atualizações.`,
                                  `Partial: ${col.pending} candidates still without data for the period (Hyperliquid request limit); the ranking may change on the next refreshes.`) : "",
                  t("Clique: inverter a ordem", "Click: reverse the order")].filter(Boolean).join("\n"),
          onclick: toggle,
          onkeydown: (e: KeyboardEvent) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); toggle(); } },
        }, el("span", { class: "gmm-hname" }, t(col.name, col.name_en)),
           el("span", { class: "gmm-hcount" }, side === "up" ? `${col.n_up}/${col.n}` : `${col.n_down}/${col.n}`,
             col.pending ? el("span", { class: "gmm-partial" }, t(" · parcial", " · partial")) : null,
             col.window ? el("span", { class: "gmm-partial" }, ` · ${col.window}`) : null),
           el("span", { class: "gmm-sort", "aria-hidden": "true" }, arrow)));
        const emptyText = col.n === 0 ? (col.pending ? t("aguardando candles", "waiting for candles") : t("sem dados", "no data")) : side === "up" ? t("nenhuma alta", "none up") : t("nenhuma baixa", "none down");
        for (let i = 0; i < SLOTS; i++) cells.push(tileEl(list[i], side, col, maxAbs, i === 0 && !list.length ? emptyText : ""));
      }
      return el("div", { class: `gmm-grid gmm-${side}`, style: { gridTemplateColumns: `repeat(${columns.length}, minmax(0, 1fr))` } }, cells);
    };

    const sectTitle = (side: Side) => {
      const d = data!;
      const label = side === "up" ? t("Maiores altas", "Most Up") : t("Maiores baixas", "Most Down");
      const per = d.period === "1D" ? (d.src === "perp" ? t("24 h", "24 h") : t("dia", "day")) : d.start ? `${d.period} ${t("desde", "since")} ${date(d.start)}` : d.period;
      return el("div", { class: "gmm-sect" }, label, el("span", { class: "gmm-sper" }, ` · ${per}`),
        d.src === "perp" ? el("span", { class: "gmm-sperp" }, " · Perp 24/7") : null);
    };

    /** The CDS line: the major economies in one line (title, date and source in front); the toggle adds the widest and the
     *  tightest. Each "Country bp" carries the rating in its tooltip. */
    let cdsOpen = false;
    function cdsStrip(c: Cds | undefined): HTMLElement | null {
      if (!c) return null;
      const when = c.as_of ? date(c.as_of) : "";
      const title = el("span", { class: "gmm-cds-t", title: t("Foto anual (nível na data, não variação). Fonte: ", "Annual snapshot (level at that date, not a move). Source: ") + c.source },
        t("CDS soberano 10a", "Sovereign CDS 10y"), when ? el("span", { class: "gmm-sper" }, ` · ${when}`) : null,
        c.stale ? el("span", { class: "gmm-partial" }, t(" · cópia antiga", " · stale copy")) : null);
      if (c.error) return el("div", { class: "gmm-cds" }, el("div", { class: "gmm-cds-l" }, title, el("span", { class: "gmm-note-err" }, `${t("Indisponível", "Unavailable")}: ${c.error}`)));
      const chip = (r: CdsRow) => el("span", {
        class: "gmm-cds-c",
        title: `${r.country}${r.rating ? ` · Moody's ${r.rating}` : ""} · ${num(r.cds_bp, 0)} bp${when ? ` (${when})` : ""}`,
      }, el("span", { class: "gmm-cds-n" }, r.country), ` ${num(r.cds_bp, 0)}`);
      const line = (head: HTMLElement, rows: CdsRow[] | undefined, tail?: HTMLElement | null) =>
        el("div", { class: "gmm-cds-l" }, head, ...(rows ?? []).map(chip), tail ?? null);
      const more = el("button", { type: "button", class: "gmm-cds-more", "aria-expanded": String(cdsOpen),
        onclick: () => { cdsOpen = !cdsOpen; paintBoard(); } },
        cdsOpen ? t("▾ menos", "▾ less") : t("▸ maiores / menores", "▸ widest / tightest"));
      const key = (pt: string, en: string) => el("span", { class: "gmm-cds-k" }, t(pt, en));
      return el("div", { class: "gmm-cds", title: t(`${c.n ?? "?"} países com CDS; ${c.n_na ?? "?"} sem cotação na planilha. Valores em bp.`, `${c.n ?? "?"} countries with a CDS spread; ${c.n_na ?? "?"} without one in the file. Values in bp.`) },
        line(title, c.majors, more),
        cdsOpen ? line(key("Maiores", "Widest"), c.widest) : null,
        cdsOpen ? line(key("Menores", "Tightest"), c.tightest, el("span", { class: "gmm-cds-src" }, c.source)) : null);
    }

    function paintBoard() {
      if (!data) return;
      const scroll = root.scrollTop;
      const hid = data.columns.length - shownCols().length;
      const notes = data.notes.map((n) => el("div", { class: n.error ? "gmm-note-err" : "" }, t(n.pt, n.en)));
      const cg = data.columns.some((c) => c.id === "crypto" && !c.perp) || data.src === "official";
      fill(root, el("div", { class: "gmm-board" },
        sectTitle("up"),
        section("up"),
        el("div", { class: "gmm-rule" }),
        sectTitle("down"),
        section("down"),
        cdsStrip(data.cds),
        el("div", { class: "gmm-cds" }, el("button", { class: "gmm-cds-more",
          onclick: () => v.run("SERIES IPEA:JPM366_EMBI366 MAX") },
          t("EMBI+ Brasil · histórico até 2024 · Ipeadata / J.P. Morgan",
            "Brazil EMBI+ · history through 2024 · Ipeadata / J.P. Morgan"))),
        el("div", { class: "gmm-note" }, ...notes,
          hid ? el("div", {}, t(`${hid} coluna(s) oculta(s) em Configurações.`, `${hid} column(s) hidden in Settings.`)) : null, cg ? el("div", {}, "Data by CoinGecko") : null)));
      root.scrollTop = scroll;
    }

    const paint = async (first: boolean) => {
      if (first) loading(v, perpMode ? "Hyperliquid (perps) · Treasury · ECB · MoF · BoE · B3" : "brapi · Treasury · ECB · MoF · BoE · B3 · CoinGecko");
      try {
        const d = await api<Payload>(`/api/gmm?period=${period}&src=${perpMode ? "perp" : "official"}`, { signal: v.signal });
        // Tick direction and flash: compare every tile's last value with the previous refresh.
        flashing = new Set();
        for (const c of d.columns) for (const tl of [...c.up, ...c.down]) {
          const p = prevLast.get(tl.id);
          if (tl.last == null) continue;
          if (p != null && p !== tl.last) { tick.set(tl.id, Math.sign(tl.last - p)); flashing.add(tl.id); }
          prevLast.set(tl.id, tl.last);
        }
        data = d;
        if (first || !root.isConnected) fill(v.body, root);
        paintBoard();
        const bonds = d.columns.find((c) => c.id === "bonds");
        const errs = Object.keys(d.errors ?? {});
        const sources = [...new Set(d.columns.map((c) => c.source).filter((s) => s && s !== "—"))].join(" · ");
        const dexes = d.perp?.dexes?.length ? d.perp.dexes.join("/") : "xyz/para/io";
        v.status({
          source: d.src === "perp"
            ? t(`Hyperliquid perps (${dexes}/…) — contratos sintéticos 24/7; fora do pregão o preço vem do mercado de perp, não da bolsa`,
                `Hyperliquid perps (${dexes}/…) — synthetic 24/7 contracts; outside the session the price comes from the perp market, not the exchange`)
            : sources,
          ingested: d.fetched_at,
          base: [`${t("período", "period")} ${d.period}${d.start ? t(` desde ${date(d.start)}`, ` since ${date(d.start)}`) : ""}`,
                 d.src === "perp" ? "" : t("brapi com atraso", "brapi delayed"),
                 bonds?.asof ? t(`juros: fechamento ${date(bonds.asof)}`, `rates: close ${date(bonds.asof)}`) : "",
                 t("clique = selecionar · duplo clique = abrir", "click = select · double-click = open")].filter(Boolean).join(" · "),
          badge: errs.length ? "stale" : "fresh",
          badgeText: errs.length ? t(`parcial: ${errs.join(", ")}`, `partial: ${errs.join(", ")}`) : `${opts.every} s`,
        });
        v.setExport(() => ({
          name: `global_macro_movers_${d.period}_${d.src}`,
          header: [t("Período", "Period"), t("Data-base", "Base date"), t("Seção", "Section"), t("Coluna", "Column"), "#", t("Nome", "Name"), "Id",
                   t("Variação", "Move"), t("Unidade", "Unit"), t("Último", "Last"), t("Var.", "Chg"), t("Var. %", "Chg %"), t("Data", "As of"),
                   t("Fonte", "Source"), "Perp", t("Marcação", "Mark"), t("Oráculo", "Oracle"), t("Prêmio %", "Premium %"),
                   t("Funding %/h", "Funding %/h"), "Open interest US$", t("Volume 24 h US$", "24 h volume US$")],
          rows: d.columns.flatMap((c) => (["up", "down"] as Side[]).flatMap((s) => c[s].map((x, i) => [
            x.period, x.base_date ?? (x.window ? windowText(x.window) : d.start ?? ""), s === "up" ? t("Maiores altas", "Most Up") : t("Maiores baixas", "Most Down"), t(c.name, c.name_en), i + 1,
            t(x.name, x.name_en), x.id, x.move, x.unit, x.last, x.chg, x.chg_pct, x.asof, x.source, x.perp ? t("sim", "yes") : t("não", "no"),
            x.perp_info?.mark, x.perp_info?.oracle, x.perp_info?.premium_pct, x.perp_info?.funding_1h_pct, x.perp_info?.oi_usd, x.perp_info?.vol_usd]))),
        }));
      } catch (e) {
        if (first) showError(v, e);
        else if ((e as any)?.name !== "AbortError") v.status({ source: "GMM", badge: "error", badgeText: t("falha na atualização", "refresh failed") });
      }
    };
    let stopRefresh: (() => void) | undefined;
    let activeRefresh: Promise<void> | undefined;
    const refreshLive = () => activeRefresh ??= paint(false).finally(() => { activeRefresh = undefined; });
    function arm() {
      stopRefresh?.();
      stopRefresh = v.every(opts.every * 1000, refreshLive);
    }
    await paint(true);
    arm();
  },
});
