// PERP — perpetual futures monitor: every live contract of Polymarket Perps and Hyperliquid (main DEX and the HIP-3
// DEXes), with the pre-IPO contracts (Anthropic…) in their own tab. Each row is its own security id (ANT.PERP,
// IO-ANTH.PERP, HL-BTC.PERP): clicking loads it into the group, and DES / CHART / GP / TRA / CORR / BETA / GARCH work on
// it like on any price series (daily candles from the venue).
import { api, qs } from "../api";
import { register } from "../command";
import { big, num, signClass, t } from "../format";
import { head, redBar, subsRow, tabsRow } from "../screen";
import { el, fill, loading, showError, table, tableExport, type Col } from "../ui";

const CATS: [tail: string, cat: string | null, pt: string, en: string][] = [
  ["ALL", null, "Todos", "All"], ["PREIPO", "pre_ipo", "Pré-IPO", "Pre-IPO"], ["EQUITY", "equity", "Ações", "Equities"],
  ["INDEX", "index", "Índices", "Indices"], ["COMMODITY", "commodity", "Commodities", "Commodities"], ["CRYPTO", "crypto", "Cripto", "Crypto"],
  ["HIP3", "hip3", "HIP-3 (Hyperliquid)", "HIP-3 (Hyperliquid)"],
];
const VENUES: [tail: string, id: string | null, label: string][] = [["", null, "Todas"], ["PM", "PM", "Polymarket"], ["HL", "HL", "Hyperliquid"]];
const sg = (x: number | null | undefined, d = 2) => (x == null ? "—" : `${x > 0 ? "+" : ""}${num(x, d)}%`);

register({
  name: "PERP",
  title: ["Perpétuos (Polymarket, Hyperliquid)", "Perpetuals (Polymarket, Hyperliquid)"],
  aliases: ["PERPS", "PREIPO"],
  tails: ["ALL", "PREIPO", "EQUITY", "INDEX", "COMMODITY", "CRYPTO", "HIP3", "PM", "HL"],
  usage: "PERP [PREIPO|EQUITY|INDEX|COMMODITY|CRYPTO|HIP3] [PM|HL]",
  examples: ["PERP PREIPO", "ANT PERP DES", "ANT.PERP CHART", "PERP HL"],
  help: [
    "Contratos perpétuos da Polymarket Perps e da Hyperliquid (DEX principal e DEXes HIP-3): preço mark, oráculo, prêmio sobre o oráculo, variação 24 h, volume 24 h, contratos em aberto em US$, funding por hora e alavancagem máxima. A aba Pré-IPO traz empresas sem ação listada (ex.: Anthropic, ANT.PERP). Cada contrato é um ativo próprio: ANT.PERP (Polymarket), IO-ANTH.PERP (Hyperliquid, DEX io), HL-BTC.PERP (Hyperliquid principal); 'ANT PERP' na linha de comando resolve pela Polymarket primeiro. Clique carrega no grupo (DES, CHART, GP, TRA, CORR, GARCH funcionam). Preço e unidade são os do contrato na plataforma — num pré-IPO não há ação por trás, e contratos da mesma empresa em plataformas diferentes podem ter unidades diferentes. Atualiza a cada 30 s.",
    "Perpetual contracts from Polymarket Perps and Hyperliquid (main DEX and the HIP-3 DEXes): mark price, oracle, premium to oracle, 24 h change, 24 h volume, open interest in US$, hourly funding and max leverage. The Pre-IPO tab lists companies without a listed share (e.g. Anthropic, ANT.PERP). Each contract is its own security: ANT.PERP (Polymarket), IO-ANTH.PERP (Hyperliquid, io DEX), HL-BTC.PERP (Hyperliquid main); 'ANT PERP' on the command line resolves through Polymarket first. Click loads it into the group (DES, CHART, GP, TRA, CORR, GARCH work). Price and unit are the venue's contract — a pre-IPO has no share behind it, and contracts on the same company on different venues may use different units. Refreshes every 30 s.",
  ],
  async render(v) {
    const tails = v.ctx.tails.map((x) => x.toUpperCase());
    const cat = CATS.find((c) => c[0] !== "ALL" && tails.includes(c[0])) ?? CATS[0];
    const venue = VENUES.find((x) => x[0] && tails.includes(x[0])) ?? VENUES[0];
    const go = (c = cat, vn = venue) => v.retail([c[0], ...(vn[0] ? [vn[0]] : [])].filter((x) => x !== "ALL"));
    v.tool.replaceChildren(head(
      redBar({ acts: [], right: [t("Perpétuos — Polymarket e Hyperliquid", "Perpetuals — Polymarket and Hyperliquid")] }),
      tabsRow(CATS.map((c, i) => ({ label: t(c[2], c[3]), n: i + 1, on: c === cat, run: () => go(c, venue) }))),
      subsRow(VENUES.map((x) => ({ label: x[0] ? x[2] : t("Todas as plataformas", "All venues"), on: x === venue, run: () => go(cat, x) })))));
    const paint = async (first: boolean) => {
      if (first) loading(v, "Polymarket Perps · Hyperliquid");
      try {
        const d = await api(`/api/perps?${qs({ venue: venue[1] ?? undefined, category: cat[1] ?? undefined })}`, { signal: v.signal });
        const rows = d.rows.map((r: any) => ({ ...r, premium: r.mark != null && r.oracle ? (r.mark / r.oracle - 1) * 100 : null }));
        // open interest as a proportional bar behind the figure (references 2 / 14)
        const maxOi = Math.max(1, ...rows.map((r: any) => r.oi_usd ?? 0));
        const oiBar = (x: number | null) => (x == null ? "—"
          : el("span", { class: "bar-fill l", style: `display: block; --fill: ${((x / maxOi) * 100).toFixed(1)}%` }, big(x)));
        const cols: Col<any>[] = [
          { key: "symbol", label: t("Contrato", "Contract"), title: (r) => r.id },
          { key: "name", label: t("Nome", "Name"), fmt: (x) => x ?? "" },
          { key: "venue", label: t("Plataforma", "Venue"), fmt: (x, r) => (r.dex && r.dex !== "principal" ? `${x} · ${r.dex}` : x) },
          { key: "mark", label: "Mark", num: true, fmt: (x) => (x == null ? "—" : num(x, x < 1 ? 5 : 2)) },
          { key: "change24_pct", label: "%24H", num: true, fmt: (x) => sg(x), heat: true },
          { key: "premium", label: t("Prêmio", "Premium"), num: true, fmt: (x) => sg(x, 3), cls: (x) => signClass(x),
            headTitle: t("Mark ÷ oráculo − 1", "Mark ÷ oracle − 1") },
          { key: "vol24_usd", label: "Vol 24h US$", num: true, fmt: (x) => big(x) },
          { key: "oi_usd", label: t("Em aberto US$", "OI US$"), num: true, fmt: (x) => oiBar(x), headTitle: t("Contratos em aberto × mark", "Open interest × mark") },
          { key: "funding_1h", label: "Funding 1h", num: true, fmt: (x) => (x == null ? "—" : `${x > 0 ? "+" : ""}${num(x * 100, 4)}%`), cls: (x) => signClass(x) },
          { key: "max_leverage", label: t("Alav.", "Lev."), num: true, fmt: (x) => (x ? `${x}x` : "—") },
        ];
        const errs = Object.entries(d.errors ?? {});
        fill(v.body,
          rows.length ? table(rows, cols, { sortable: true, numbered: true, onRow: (r) => v.link(r.id) })
            : el("div", { class: "empty" }, t("Nenhum contrato disponível agora.", "No contracts available right now.")),
          errs.length ? el("div", { class: "note" }, errs.map(([k, e]) => `${k}: ${e}`).join(" · ")) : null,
          cat[1] === "pre_ipo" ? el("div", { class: "note" }, t(
            "Pré-IPO: não há ação listada; o oráculo é a referência da própria plataforma e a unidade do contrato é definida por ela (não é preço por ação nem valuation).",
            "Pre-IPO: there is no listed share; the oracle is the venue's own reference and the contract unit is set by the venue (not a per-share price or a valuation).")) : null);
        v.setExport(() => tableExport(`perps_${cat[0].toLowerCase()}${venue[0] ? `_${venue[0]}` : ""}`, rows, cols));
        v.status({ source: "Polymarket Perps · Hyperliquid (API pública)", base: `${rows.length} ${t("contratos", "contracts")}`, badge: "fresh", badgeText: "30 s" });
      } catch (e) {
        if (first) showError(v, e);
      }
    };
    await paint(true);
    const timer = setInterval(() => paint(false), 30_000);
    v.onDispose(() => clearInterval(timer));
  },
});
