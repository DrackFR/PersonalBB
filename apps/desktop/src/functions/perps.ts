// PERP — perpetual futures board (layout of the user's Hyperliquid capture, 2026-11-16): category tabs on top, then
// one grouped table — token, commodities, indexes, equities, pre-IPO, rates, currencies, crypto, crypto indexes,
// other — with ticker, deployer (DPLR: Hype = Hyperliquid's main DEX, a HIP-3 DEX name, poly = Polymarket Perps),
// chart button, name, 48 h sparkline, price, 1D net / %, 2D %, the underlying's reference quote, perp vs reference and
// the reference's age (A ≤ 1 min, L 1–20 min, S > 20 min). Colours of the terminal's monitors (WEI, W): white ticker, amber
// name and prices, green / red changes, charcoal bands; columns as wide as their values. Each row is its own security id (ANT.PERP, IO-ANTH.PERP,
// HL-BTC.PERP): clicking loads it into the group, and DES / CHART / GP / TRA / CORR / BETA / GARCH work on it.
import "./perps.css";
import { api, qs } from "../api";
import { register } from "../command";
import { big, num, t } from "../format";
import { actBtn, head, menuAct, numberKeys, redBar, subsRow, tabsRow } from "../screen";
import type { ExportData } from "../types";
import { el, fill, loading, showError, sparkline } from "../ui";
import { twoDay } from "./markets";
import { barScale, barShare } from "./wgrid";

const CATS: [tail: string, group: string | null, pt: string, en: string][] = [
  ["ALL", null, "Todos", "All"], ["COMMODITY", "commodity", "Commodities", "Commodities"], ["INDEX", "index", "Índices", "Indexes"],
  ["EQUITY", "equity", "Ações", "Equities"], ["PREIPO", "pre_ipo", "Pré-IPO", "Pre-IPO"], ["RATES", "rates", "Juros", "Rates"],
  ["FX", "fx", "Moedas", "Currencies"], ["CRYPTO", "crypto", "Cripto", "Crypto"], ["CRYPTOIDX", "crypto_index", "Índices cripto", "Crypto indexes"],
  ["OTHER", "other", "Outros", "Other"],
];
const ALIASES: Record<string, string> = { HIP3: "OTHER", CURRENCY: "FX", COMMODITIES: "COMMODITY", INDEXES: "INDEX" };
const VENUES: [tail: string, id: string | null, label: string][] = [["", null, "Todas"], ["PM", "PM", "Polymarket"], ["HL", "HL", "Hyperliquid"]];
const POLL = 30_000, POLL_FILLING = 8_000;
const COLLAPSE_KEY = "pbb.perp.collapsed";

interface Ref { ticker: string; price: number | null; time: string | null; source: string }
interface Row {
  id: string | null; venue: string; dplr: string; ticker: string; group: string; name: [string, string];
  mark: number | null; prev: number | null; px2d: number | null; spark: number[] | null; ref: Ref | null;
  oracle?: number | null; vol24_usd?: number | null; oi_usd?: number | null; funding_1h?: number | null; max_leverage?: number | null;
}
interface Group { id: string; pt: string; en: string; rows: Row[]; more: number }

/** Price decimals: yields 3, FX / sub-2 prices 4 (tiny coins 6), then 2 / 1 / 0 as the figure grows (the capture). */
function dp(x: number | null, group: string, ref = false): number {
  if (x == null) return 2;
  const a = Math.abs(x);
  if (group === "rates") return ref ? 2 : 3;
  if (a < 0.01) return 6;
  if (a < 2) return 4;
  return a >= 10_000 ? 0 : a >= 1000 ? 1 : 2;
}
const netDp = (x: number | null, group: string) => (group === "rates" ? 3 : x != null && Math.abs(x) < 2 ? dp(x, group) : 1);
const sgn = (x: number | null | undefined) => (x == null || x === 0 ? "" : x > 0 ? "up" : "down");
const signed = (s: string, x: number) => (x > 0 ? `+${s}` : s);
const pctTxt = (x: number | null) => (x == null ? "—" : signed(`${num(x, 1)}%`, x));
const dash = () => el("td", { class: "n" });

/** Reference age class: A ≤ 1 min, L 1–20 min, S > 20 min (or no time). */
function recency(time: string | null): "A" | "L" | "S" | null {
  if (!time) return null;
  const age = (Date.now() - Date.parse(time)) / 1000;
  if (!Number.isFinite(age)) return null;
  return age <= 60 ? "A" : age <= 1200 ? "L" : "S";
}
/** Ref update cell: the time of day while today's (local), the day/month once older. */
function refTime(time: string): string {
  const d = new Date(time), now = new Date();
  const p = (n: number) => String(n).padStart(2, "0");
  return d.toDateString() === now.toDateString() ? `${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}` : `${p(d.getDate())}/${p(d.getMonth() + 1)}`;
}

function chartIcon(): SVGSVGElement {
  const ns = "http://www.w3.org/2000/svg";
  const s = document.createElementNS(ns, "svg");
  s.setAttribute("viewBox", "0 0 14 14");
  s.setAttribute("width", "13");
  s.setAttribute("height", "13");
  s.setAttribute("aria-hidden", "true");
  for (const [x, h] of [[2, 4], [5, 7], [8, 5], [11, 9]]) {
    const r = document.createElementNS(ns, "rect");
    r.setAttribute("x", String(x - 0.75)); r.setAttribute("y", String(12.5 - h));
    r.setAttribute("width", "1.5"); r.setAttribute("height", String(h));
    s.append(r);
  }
  const p = document.createElementNS(ns, "polyline");
  p.setAttribute("points", "1.5,6.5 5,3 8,5.5 12.5,1.5");
  p.setAttribute("class", "pb-ic-line");
  s.append(p);
  return s;
}

function loadCollapsed(): Set<string> {
  try { return new Set(JSON.parse(localStorage.getItem(COLLAPSE_KEY) ?? "[]")); } catch { return new Set(); }
}
function saveCollapsed(s: Set<string>) {
  try { localStorage.setItem(COLLAPSE_KEY, JSON.stringify([...s])); } catch { /* storage blocked: per-session only */ }
}

register({
  name: "PERP",
  title: ["Perpétuos (Hyperliquid, Polymarket)", "Perpetuals (Hyperliquid, Polymarket)"],
  aliases: ["PERPS", "PREIPO"],
  tails: [...CATS.map((c) => c[0]), ...Object.keys(ALIASES), "PM", "HL"],
  usage: "PERP [COMMODITY|INDEX|EQUITY|PREIPO|RATES|FX|CRYPTO|CRYPTOIDX|OTHER] [PM|HL]",
  examples: ["PERP", "PERP PREIPO", "PERP HL", "ANT PERP DES", "ANT.PERP CHART"],
  help: [
    "Quadro de contratos perpétuos da Hyperliquid (DEX principal, DEXes HIP-3 e o par à vista HYPE/USDC) e da Polymarket Perps, agrupados: token HYPE, commodities, índices, ações, pré-IPO, juros, moedas, cripto, índices cripto e outros. As abas no topo mostram um grupo inteiro; 'Todos' mostra todos os grupos, com os 30 mais negociados em ações, 12 em cripto e 15 em outros (a linha '+N' abre a aba). '▾' recolhe um grupo e '▸' expande (lembrado entre sessões). "
    + "Colunas: ticker do perp; DPLR = quem implantou o mercado (Hype = DEX principal da Hyperliquid, xyz / para / io / mkts = DEXes HIP-3, poly = Polymarket); ícone de gráfico (abre CHART); nome; minigráfico de 48 h (candles de 1 h + o preço atual; linha neutra, final verde se subiu e vermelho se caiu nas 48 h); preço (mark), variação líquida e % contra o preço de 24 h atrás, % contra 48 h atrás; Ref = o ativo de referência na mesma unidade (futuro do primeiro vencimento, o índice, a ação ou ETF listado nos EUA, o par de moedas, o juro — Yahoo; moedas cripto pela CoinGecko; HYPE pelo par à vista HYPE/USDC), seu preço, o prêmio do perp sobre a referência (%), a hora da cotação de referência (hora do dia se de hoje, dia/mês se mais antiga) e a recência: A ≤ 1 min, L 1–20 min, S > 20 min (mercado fechado ou cotação atrasada). Sem referência: ações listadas fora dos EUA (outra moeda), índices em escala própria (XYZ100, JP225, KR200), pré-IPO e índices cripto. "
    + "Passe o mouse numa linha para ver oráculo, prêmio sobre o oráculo, funding por hora, contratos em aberto, volume de 24 h e alavancagem máxima. Clique carrega o contrato no grupo (DES, CHART, GP, TRA, CORR, GARCH funcionam). Os minigráficos e as referências chegam aos poucos na primeira carga (limite de requisições da Hyperliquid e do Yahoo): enquanto faltam, o quadro atualiza a cada 8 s; depois, a cada 30 s. São contratos sintéticos 24/7: fora do pregão do ativo o preço é formado pelos traders do perp. Num pré-IPO não há ação por trás, e contratos da mesma empresa em plataformas diferentes podem ter unidades diferentes.",
    "Board of Hyperliquid perpetual contracts (main DEX, HIP-3 DEXes and the HYPE/USDC spot pair) and Polymarket Perps, grouped: HYPE token, commodities, indexes, equities, pre-IPO, rates, currencies, crypto, crypto indexes and other. The tabs on top show one whole group; 'All' shows every group, keeping the 30 most traded equities, 12 cryptos and 15 others (the '+N' row opens the tab). '▾' collapses a group and '▸' expands it (remembered across sessions). "
    + "Columns: perp ticker; DPLR = who deployed the market (Hype = Hyperliquid's main DEX, xyz / para / io / mkts = HIP-3 DEXes, poly = Polymarket); chart icon (opens CHART); name; 2Day graph (48 h of 1 h candles + the current price: the first 24 h in white, the last 24 h green above and red below the price 24 h ago; blank while fresh candles are being fetched); price (mark), net and % change vs the price 24 h ago, % vs 48 h ago; Ref = the reference instrument in the same unit (front-month future, the index, the US-listed share or ETF, the FX pair, the yield — Yahoo; coins from CoinGecko; HYPE from the HYPE/USDC spot pair), its price, the perp's premium over it (%), the reference quote's time (time of day when today's, day/month when older) and its recency: A ≤ 1 min, L 1–20 min, S > 20 min (market closed or delayed quote). No reference: shares listed outside the US (another currency), indexes on their own scale (XYZ100, JP225, KR200), pre-IPO and crypto indexes. "
    + "Hover a row for the oracle, premium to oracle, hourly funding, open interest, 24 h volume and max leverage. Click loads the contract into the group (DES, CHART, GP, TRA, CORR, GARCH work). Sparklines and references arrive a few at a time on the first load (Hyperliquid's and Yahoo's request limits): while some are missing the board refreshes every 8 s, then every 30 s. These are synthetic 24/7 contracts: outside the underlying's session the price is set by perp traders. A pre-IPO has no share behind it, and contracts on the same company on different venues may use different units.",
  ],
  async render(v) {
    const tails = v.ctx.tails.map((x) => ALIASES[x.toUpperCase()] ?? x.toUpperCase());
    const cat = CATS.find((c) => c[0] !== "ALL" && tails.includes(c[0])) ?? CATS[0];
    const venue = VENUES.find((x) => x[0] && tails.includes(x[0])) ?? VENUES[0];
    const go = (c = cat, vn = venue) => v.retail([c[0], ...(vn[0] ? [vn[0]] : [])].filter((x) => x !== "ALL"));
    const collapsed = loadCollapsed();
    const foldAll = (shut: boolean) => { for (const g of groups) { if (shut) collapsed.add(g.id); else collapsed.delete(g.id); } saveCollapsed(collapsed); draw(); };
    v.tool.replaceChildren(head(
      redBar({
        acts: [menuAct(96, t("Ações", "Actions"), () => [
          { label: t("Atualizar agora", "Refresh Now"), run: () => void paint(false) },
          { label: t("Expandir todos os grupos", "Expand All Groups"), sep: true, run: () => foldAll(false) },
          { label: t("Recolher todos os grupos", "Collapse All Groups"), run: () => foldAll(true) }]),
          actBtn(97, t("Exportar", "Export"), () => v.exportCsv?.())],
        right: [t("Perpétuos: Hyperliquid e Polymarket", "Perpetuals: Hyperliquid and Polymarket")],
      }),
      tabsRow(CATS.map((c, i) => ({ label: t(c[2], c[3]), n: i + 1, on: c === cat, run: () => go(c, venue) }))),
      subsRow(VENUES.map((x) => ({ label: x[0] ? x[2] : t("Todas as plataformas", "All venues"), on: x === venue, run: () => go(cat, x) })))));
    numberKeys(v, (n) => {
      if (n >= 1 && n <= CATS.length) go(CATS[n - 1], venue);
      else if (n === 96) setTimeout(() => v.tool.querySelector<HTMLElement>('.fa-bar [data-n="96"]')?.click());
      else if (n === 97) v.exportCsv?.();
      else return false;
      return true;
    });
    let groups: Group[] = [];
    let errs: [string, string][] = [];

    const rowTip = (r: Row) => [
      `${r.id ?? r.ticker} — ${r.venue}${r.dplr && r.dplr !== "poly" ? ` (${r.dplr})` : ""}`,
      r.oracle != null ? `${t("Oráculo", "Oracle")} ${num(r.oracle, dp(r.oracle, r.group))}` : "",
      r.oracle && r.mark != null ? `${t("Prêmio s/ oráculo", "Premium to oracle")} ${signed(num((r.mark / r.oracle - 1) * 100, 3), r.mark - r.oracle)}%` : "",
      r.funding_1h != null ? `Funding 1h ${signed(num(r.funding_1h * 100, 4), r.funding_1h)}%` : "",
      r.oi_usd != null ? `${t("Em aberto", "Open interest")} US$ ${big(r.oi_usd)}` : "",
      r.vol24_usd != null ? `${t("Volume 24h", "24h volume")} US$ ${big(r.vol24_usd)}` : "",
      r.max_leverage ? `${t("Alavancagem máx.", "Max leverage")} ${r.max_leverage}x` : "",
      r.ref ? `Ref ${r.ref.ticker}: ${r.ref.source}` : "",
    ].filter(Boolean).join("\n");

    /** 48 h of hourly closes as the terminal's two-day graph: the last 24 h (and the price now) at the right. */
    const graph = (r: Row) => {
      const s = r.spark ?? [];
      return s.length < 2 ? null : s.length < 30 ? sparkline(s, 70, 18) : twoDay(s.slice(0, -25), s.slice(-25), 70, 18, 25);
    };
    let scale = 1;
    const rowEl = (r: Row): HTMLElement => {
      const net = r.mark != null && r.prev ? r.mark - r.prev : null;
      const p1 = net != null && r.prev ? (net / r.prev) * 100 : null;
      const p2 = r.mark != null && r.px2d ? (r.mark / r.px2d - 1) * 100 : null;
      const ref = r.ref;
      const vsRef = r.mark != null && ref?.price ? (r.mark / ref.price - 1) * 100 : null;
      const rec = ref?.price != null ? recency(ref.time) : null;
      const name = r.id ? `${t(r.name[0], r.name[1])} ${t("Perpétuo", "Perpetual")}` : t(r.name[0], r.name[1]);
      return el("tr", { class: r.id ? "pb-row" : "pb-row pb-nolink", title: rowTip(r), "data-sec": r.id ?? undefined, onclick: r.id ? () => v.link(r.id!) : undefined },
        el("td", { class: "pb-tk" }, r.ticker),
        el("td", { class: "pb-dplr" }, r.dplr),
        el("td", { class: "pb-ic" }, r.id ? el("button", {
          type: "button", class: "pb-chart", title: t(`Gráfico de ${r.id}`, `Chart ${r.id}`), "aria-label": t(`Gráfico de ${r.id}`, `Chart ${r.id}`),
          onclick: (e: Event) => { e.stopPropagation(); v.run(`${r.id} CHART`); },
        }, chartIcon()) : null),
        el("td", { class: "pb-name" }, el("span", { class: "ellip" }, name)),
        el("td", { class: "pb-sp" }, graph(r)),
        r.mark == null ? dash() : el("td", { class: "n pb-px" }, num(r.mark, dp(r.mark, r.group))),
        net == null ? dash() : el("td", { class: `n ${sgn(net)}` }, signed(num(net, netDp(r.mark, r.group)), net)),
        p1 == null ? dash() : el("td", { class: `n pb-bar ${sgn(p1)}` }, el("i", { class: p1 >= 0 ? "up" : "dn", style: { width: `${(barShare(p1, scale).pct * 0.6).toFixed(1)}%` } }), pctTxt(p1)),
        p2 == null ? dash() : el("td", { class: `n ${sgn(p2)}` }, pctTxt(p2)),
        el("td", { class: "pb-ref pb-rule" }, ref ? ref.ticker : ""),
        ref?.price == null ? dash() : el("td", { class: "n pb-px" }, num(ref.price, dp(ref.price, r.group, true))),
        vsRef == null ? dash() : el("td", { class: `n ${sgn(vsRef)}` }, pctTxt(vsRef)),
        el("td", { class: `pb-upd pb-rule${rec === "S" ? " pb-s" : ""}` }, ref?.price != null && ref.time ? refTime(ref.time) : ""),
        el("td", { class: `pb-rec${rec ? ` pb-${rec.toLowerCase()}` : ""}` }, rec ?? ""), el("td", { class: "pb-fill" }));
    };

    const draw = () => {
      const scroll = v.body.scrollTop;
      scale = barScale(groups.flatMap((g) => g.rows.map((r) => (r.mark != null && r.prev ? (r.mark / r.prev - 1) * 100 : null))), 1);
      const head = el("thead", {}, el("tr", {},
        el("th", { class: "pb-tk" }, t("Ticker perp", "Perp ticker")),
        el("th", { class: "pb-dplr", title: t("Quem implantou o mercado: Hype = DEX principal da Hyperliquid; xyz, para, io, mkts = DEXes HIP-3; poly = Polymarket Perps",
          "Market deployer: Hype = Hyperliquid's main DEX; xyz, para, io, mkts = HIP-3 DEXes; poly = Polymarket Perps") }, "DPLR"),
        el("th", { class: "pb-ic" }),
        el("th", { class: "pb-name" }, t("Nome do perp", "Perp name")),
        el("th", { class: "pb-sp", title: t("48 h de candles de 1 h: 24 h anteriores em branco, últimas 24 h em verde acima e vermelho abaixo do preço de 24 h atrás", "48 h of 1 h candles: the previous 24 h in white, the last 24 h green above and red below the price 24 h ago") }, t("2 dias", "2Day")),
        el("th", { class: "n" }, t("Preço perp", "Perp px")),
        el("th", { class: "n", title: t("Contra o preço de 24 h atrás", "Vs the price 24 h ago") }, t("Var. 1D", "1D net")),
        el("th", { class: "n" }, "1D%"),
        el("th", { class: "n", title: t("Contra o preço de 48 h atrás", "Vs the price 48 h ago") }, "2D%"),
        el("th", { class: "pb-ref pb-rule" }, "Ref"),
        el("th", { class: "n" }, t("Preço ref", "Ref px")),
        el("th", { class: "n", title: t("Preço do perp ÷ preço de referência − 1", "Perp price ÷ reference price − 1") }, t("vs Ref %", "vs Ref %")),
        el("th", { class: "pb-upd pb-rule" }, t("Atualiz. ref", "Ref update")),
        el("th", { class: "pb-rec", title: t("Recência da referência: A ≤ 1 min · L 1–20 min · S > 20 min", "Reference recency: A ≤ 1 min · L 1–20 min · S > 20 min") }), el("th", { class: "pb-fill" })));
      const body = el("tbody");
      for (const g of groups) {
        const shut = collapsed.has(g.id);
        const n = g.rows.length + g.more;
        body.append(el("tr", {
          class: "pb-grp", tabIndex: 0, "aria-expanded": String(!shut),
          onclick: () => { if (shut) collapsed.delete(g.id); else collapsed.add(g.id); saveCollapsed(collapsed); draw(); },
          onkeydown: (e: KeyboardEvent) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); (e.currentTarget as HTMLElement).click(); } },
        }, el("td", { colSpan: 15 }, el("span", { class: "pb-tw" }, el("i", { class: shut ? "shut" : "" }), `${t(g.pt, g.en)} (${n})`))));
        if (shut) continue;
        for (const r of g.rows) body.append(rowEl(r));
        if (g.more) {
          const c = CATS.find((x) => x[1] === g.id);
          body.append(el("tr", { class: "pb-more", onclick: c ? () => go(c, venue) : undefined },
            el("td", { colSpan: 15 }, t(`+${g.more} mais: abrir a aba ${c ? c[2] : ""} »`, `+${g.more} more: open the ${c ? c[3] : ""} tab »`))));
        }
      }
      fill(v.body, el("div", { class: "pb" },
        el("div", { class: "pb-legend" }, el("span", {}, t("Recência da ref", "Ref recency")),
          el("b", { class: "pb-a" }, "A"), "≤1 min", el("b", { class: "pb-l" }, "L"), "1–20 min", el("b", { class: "pb-s" }, "S"), ">20 min"),
        groups.length ? el("table", { class: "grid pb-tab" }, head, body)
          : el("div", { class: "empty" }, t("Nenhum contrato disponível agora.", "No contracts available right now.")),
        errs.length ? el("div", { class: "note" }, errs.map(([k, e]) => `${k}: ${e}`).join(" · ")) : null,
        cat[1] === "pre_ipo" ? el("div", { class: "note" }, t(
          "Pré-IPO: não há ação listada; o oráculo é a referência da própria plataforma e a unidade do contrato é definida por ela (não é preço por ação nem valuation).",
          "Pre-IPO: there is no listed share; the oracle is the venue's own reference and the contract unit is set by the venue (not a per-share price or a valuation).")) : null));
      v.body.scrollTop = scroll;
    };

    const exportData = (): ExportData => ({
      name: `perps_${cat[0].toLowerCase()}${venue[0] ? `_${venue[0]}` : ""}`,
      header: ["group", "id", "ticker", "dplr", "venue", "name", "perp_px", "px_24h_ago", "px_48h_ago", "net_1d", "pct_1d", "pct_2d",
               "ref", "ref_px", "ref_time", "ref_source", "perp_v_ref_pct", "oracle", "funding_1h", "oi_usd", "vol24_usd"],
      rows: groups.flatMap((g) => g.rows.map((r) => [g.en, r.id, r.ticker, r.dplr, r.venue, r.name[1], r.mark, r.prev, r.px2d,
        r.mark != null && r.prev ? r.mark - r.prev : null, r.mark != null && r.prev ? (r.mark / r.prev - 1) * 100 : null,
        r.mark != null && r.px2d ? (r.mark / r.px2d - 1) * 100 : null, r.ref?.ticker, r.ref?.price, r.ref?.time, r.ref?.source,
        r.mark != null && r.ref?.price ? (r.mark / r.ref.price - 1) * 100 : null, r.oracle, r.funding_1h, r.oi_usd, r.vol24_usd])),
    });

    let timer: ReturnType<typeof setTimeout> | undefined;
    let disposed = false;
    v.onDispose(() => { disposed = true; clearTimeout(timer); });
    const paint = async (first: boolean) => {
      if (first) loading(v, "Hyperliquid · Polymarket Perps");
      let pending = 0;
      try {
        const d = await api(`/api/perps?${qs({ view: "board", venue: venue[1] ?? undefined, category: cat[1] ?? undefined })}`, { signal: v.signal });
        groups = d.groups ?? [];
        errs = Object.entries(d.errors ?? {}) as [string, string][];
        pending = d.pending ?? 0;
        draw();
        v.setExport(exportData);
        const n = groups.reduce((s, g) => s + g.rows.length, 0);
        v.status({ source: "Hyperliquid · Polymarket Perps · Ref: Yahoo, CoinGecko", base: `${n} ${t("contratos", "contracts")}`,
                   badge: "fresh", badgeText: pending ? t("carregando…", "filling…") : "30 s" });
      } catch (e) {
        if (first) showError(v, e);
      }
      if (!disposed) timer = setTimeout(() => paint(false), pending ? POLL_FILLING : POLL);
    };
    await paint(true);
  },
});
