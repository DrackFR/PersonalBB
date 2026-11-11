// WEI (world markets by region) and MOST (B3 / crypto movers: gainers, losers, most traded).
import { api, qs } from "../api";
import { register } from "../command";
import { flagged } from "../design/marks";
import { big, num, pct, signClass, t } from "../format";
import { load, save } from "../state";
import { el, emptyState, fill, loading, showError, sparkline, table, tableExport, type Col } from "../ui";

const signed = (x: number | null | undefined, d = 2) => (x == null ? "—" : `${x > 0 ? "+" : ""}${pct(x, d)}`);
const hm = (iso?: string) => (iso ? new Intl.DateTimeFormat("pt-BR", { hour: "2-digit", minute: "2-digit", day: "2-digit", month: "2-digit" }).format(new Date(iso)) : "—");

// ------------------------------------------------------------------ WEI
/** Country of each equity index and US rate in /api/wei (worldmarkets.GROUPS), for the flag beside its name. */
const WEI_FLAGS: Record<string, string> = {
  "^BVSP": "BR", "^IBX50": "BR", "^GSPC": "US", "^DJI": "US", "^IXIC": "US", "^RUT": "US", "^GSPTSE": "CA", "^MXX": "MX",
  "^MERV": "AR", "^STOXX50E": "EU", "^GDAXI": "DE", "^FTSE": "GB", "^FCHI": "FR", "^IBEX": "ES", "^AEX": "NL", "^SSMI": "CH",
  "^N225": "JP", "^HSI": "HK", "000001.SS": "CN", "^KS11": "KR", "^TWII": "TW", "^BSESN": "IN", "^AXJO": "AU",
  "^TNX": "US", "^IRX": "US",
};

register({
  name: "WEI",
  title: ["Mercados mundiais", "World markets"],
  aliases: ["IMAP"],
  usage: "WEI",
  help: [
    "Índices de ações por região (Brasil, Américas, Europa, Ásia-Pacífico), juros e volatilidade (Treasury 10 anos, T-Bill, VIX), moedas (dólar e euro contra o real, DXY), commodities (petróleo, ouro, prata, cobre, café) e bitcoin: último, variação, %1D, %1M, %YTD, %1A e minigráfico de 60 pregões. Atualiza a cada 60 s. Fonte brapi (índices internacionais, futuros e câmbio exigem o token pago; sem ele só Ibovespa e bitcoin). Cotações com atraso. Clique num índice para ver o retorno no tempo (TRA).",
    "Equity indices by region (Brazil, Americas, Europe, Asia-Pacific), rates and volatility (10-year Treasury, T-Bill, VIX), currencies (dollar and euro vs the real, DXY), commodities (oil, gold, silver, copper, coffee) and bitcoin: last, change, %1D, %1M, %YTD, %1Y and a 60-session sparkline. Refreshes every 60 s. Source brapi (international indices, futures and FX need the paid token; without it only Ibovespa and bitcoin). Delayed quotes. Click an index to see its return over time (TRA).",
  ],
  async render(v) {
    const paint = async (first: boolean) => {
      if (first) loading(v, "brapi");
      try {
        const d = await api("/api/wei", { signal: v.signal });
        if (!d.groups.length) return emptyState(v, "Sem cotações — verifique o token brapi em SOURCES", "No quotes — check the brapi token in SOURCES", ["SOURCES"]);
        const cols: Col<any>[] = [
          { key: "name", label: t("Mercado", "Market"), title: (r) => r.symbol,
            fmt: (x, r) => (WEI_FLAGS[r.symbol] ? flagged(WEI_FLAGS[r.symbol], t(x, r.name_en)) : t(x, r.name_en)) },
          { key: "spark", label: "60d", raw: () => null,
            fmt: (s, r) => (s?.length ? sparkline(s, 70, 14, (r.pct ?? 0) >= 0 ? "var(--up)" : "var(--down)") : null) },
          { key: "last", label: t("Último", "Last"), num: true, fmt: (x, r) => (x == null ? "—" : num(x, r.last < 50 ? 4 : 2)) },
          { key: "chg", label: "Var", num: true, fmt: (x) => (x == null ? "—" : `${x > 0 ? "+" : ""}${num(x)}`), cls: (x) => signClass(x) },
          { key: "pct", label: "%1D", num: true, heat: true, fmt: (x) => signed(x) },
          { key: "r1m", label: "%1M", num: true, heat: true, fmt: (x) => signed(x, 1) },
          { key: "rytd", label: "%YTD", num: true, heat: true, fmt: (x) => signed(x, 1) },
          { key: "r1y", label: "%1A", num: true, heat: true, fmt: (x) => signed(x, 1) },
          { key: "currency", label: t("Moeda", "Ccy") },
          { key: "time", label: t("Hora", "Time"), fmt: (x) => hm(x) },
        ];
        const open = (r: any) => {
          if (!r.chart) return;
          v.run(r.symbol === "BTC-USD" ? "BTC-USD.CRYPTO CHART 1Y" : `${r.symbol} TRA 1Y`);
        };
        fill(v.body,
          d.limited ? el("div", { class: "note" }, t("Sem token brapi: só Ibovespa e bitcoin. Configure em SOURCES.", "No brapi token: Ibovespa and bitcoin only. Set it in SOURCES.")) : null,
          ...d.groups.flatMap((g: any) => [el("div", { class: "sect" }, t(g.name, g.name_en)), table(g.rows, cols, { onRow: open })]));
        v.setExport(() => tableExport("mercados_mundiais", d.groups.flatMap((g: any) => g.rows), cols.filter((c) => c.key !== "spark")));
        v.status({ source: d.source, ingested: d.fetched_at, base: t("atraso de minutos · clique = TRA", "minutes delay · click = TRA"), badge: "fresh", badgeText: "60 s" });
      } catch (e) {
        if (first) showError(v, e);
      }
    };
    await paint(true);
    const timer = setInterval(() => paint(false), 60_000);
    v.onDispose(() => clearInterval(timer));
  },
});

// ------------------------------------------------------------------ MOST
const KINDS: [string, string, string][] = [["stock", "Ações", "Stocks"], ["fund", "Fundos (FII/ETF)", "Funds (REIT/ETF)"], ["bdr", "BDRs", "BDRs"]];
/** The list shown: all three side by side (default) or one at full width with the name column. */
const VIEWS: [string, string, string][] = [["all", "Todos", "All"], ["gainers", "Altas", "Gainers"], ["losers", "Baixas", "Losers"], ["active", "Mais negociados", "Most traded"]];
const VIEW_KEY = "pbb.most.view";

register({
  name: "MOST",
  title: ["Maiores altas, baixas e mais negociados", "Movers and most active"],
  aliases: ["MOV", "MRR"],
  tails: ["B3", "CRYPTO", "STOCK", "FUND", "BDR", "IBOV"],
  usage: "MOST [B3|CRYPTO] [STOCK|FUND|BDR] [IBOV]",
  help: [
    "Maiores altas, maiores baixas e mais negociados do dia. B3: ranking da brapi (atraso ~15 min) só entre papéis líquidos — sem lotes fracionários (…F), com volume financeiro mínimo (ações R$ 5 mi, fundos R$ 1 mi, BDRs R$ 0,5 mi) e valor de mercado mínimo de R$ 300 mi para ações. IBOV restringe à carteira do Ibovespa. Cripto: top 100 da CoinGecko por valor de mercado, variação em 24 h. Clique no ticker para carregá-lo no grupo.",
    "Top gainers, top losers and most traded of the day. B3: brapi ranking (~15 min delay) among liquid names only — no fractional lots (…F), a minimum traded value (stocks R$ 5 mn, funds R$ 1 mn, BDRs R$ 0.5 mn) and a R$ 300 mn minimum market cap for stocks. IBOV restricts to the Ibovespa portfolio. Crypto: CoinGecko top 100 by market cap, 24 h change. Click a ticker to load it into the group.",
  ],
  async render(v) {
    const tails = v.ctx.tails;
    const crypto = tails.includes("CRYPTO");
    const kind = (["STOCK", "FUND", "BDR"].find((x) => tails.includes(x)) ?? "STOCK").toLowerCase();
    const ibov = tails.includes("IBOV");
    const go = (o: { crypto?: boolean; kind?: string; ibov?: boolean }) => {
      const c = o.crypto ?? crypto, k = o.kind ?? kind, i = o.ibov ?? ibov;
      v.retail(c ? ["CRYPTO"] : [k.toUpperCase(), ...(i && k === "stock" ? ["IBOV"] : [])]);
    };
    // Segmented controls as on the reference (Active | Gainers | Losers …): the list shown (all three side by side, or
    // one at full width, kept per user), the market, the kind of security; Ibovespa is a toggle.
    let view = VIEWS.some(([k]) => k === load<string>(VIEW_KEY, "all")) ? load<string>(VIEW_KEY, "all") : "all";
    let last: any = null;
    const segBtn = (on: boolean, label: string, click: () => void, title?: string) =>
      el("button", { type: "button", class: on ? "on" : "", "aria-pressed": String(on), title, onclick: click }, label);
    const viewSeg = el("span", { class: "seg", role: "group", "aria-label": t("Lista exibida", "List shown") });
    const paintViewSeg = () => viewSeg.replaceChildren(...VIEWS.map(([k, pt, en]) => segBtn(view === k, t(pt, en), () => {
      view = k;
      save(VIEW_KEY, k);
      paintViewSeg();
      if (last) draw(last);
    })));
    paintViewSeg();
    v.tool.replaceChildren(...[
      viewSeg,
      el("span", { class: "tb-sep" }),
      el("span", { class: "seg", role: "group" }, segBtn(!crypto, "B3", () => go({ crypto: false })), segBtn(crypto, t("Cripto", "Crypto"), () => go({ crypto: true }))),
      ...(crypto ? [] : [
        el("span", { class: "seg", role: "group" }, ...KINDS.map(([k, pt, en]) => segBtn(kind === k, t(pt, en), () => go({ kind: k, ibov: false })))),
        kind === "stock" ? el("button", { type: "button", class: `chip ${ibov ? "on" : ""}`, "aria-pressed": String(ibov), onclick: () => go({ ibov: !ibov }),
                                          title: t("Só papéis da carteira do Ibovespa", "Ibovespa members only") }, "Ibovespa") : null,
      ])].filter((x): x is HTMLElement => x !== null));
    const draw = (d: any) => {
      const cur = d.currency === "USD" ? "US$" : "R$";
      const one = view !== "all";
      const cols = (main: "change_pct" | "traded"): Col<any>[] => [
        { key: "ticker", label: "Ticker", width: "96px", fmt: (x) => x.replace(/\.CRYPTO$/, ""), title: (r) => r.name ?? undefined },
        ...(one ? [{ key: "name", label: t("Nome", "Name"), cls: () => "lbl", fmt: (x: any) => x ?? "—" } as Col<any>] : []),
        { key: "close", label: t("Último", "Last"), num: true, width: "78px", fmt: (x) => num(x, x < 1 ? 4 : 2) },
        { key: "change_pct", label: "%", num: true, width: "64px", heat: main === "change_pct", fmt: (x) => signed(x), cls: (x) => (main === "change_pct" ? "" : signClass(x)) },
        { key: "traded", label: t(`Vol. ${cur}`, `Value ${cur}`), num: true, width: one ? "110px" : undefined, fmt: (x) => (x == null ? "—" : big(x)) },
      ];
      const block = (title: string, rows: any[], main: "change_pct" | "traded") => el("div", {},
        el("div", { class: "sect" }, title),
        rows.length ? table(rows, cols(main), { fit: true, numbered: true, onRow: (r) => v.link(r.ticker) }) : el("div", { class: "empty" }, "—"));
      const blocks: Record<string, () => HTMLElement> = {
        gainers: () => block(t("Maiores altas", "Top gainers"), d.gainers, "change_pct"),
        losers: () => block(t("Maiores baixas", "Top losers"), d.losers, "change_pct"),
        active: () => block(t("Mais negociados", "Most traded"), d.active, "traded"),
      };
      const s = v.body.scrollTop;
      fill(v.body, one ? blocks[view]() : el("div", { class: "cols" }, blocks.gainers(), blocks.losers(), blocks.active()),
        el("div", { class: "note" }, crypto
          ? t("Variação em 24 h entre as 100 maiores criptos por valor de mercado.", "24 h change among the 100 largest coins by market cap.")
          : t(`${d.universe} papéis líquidos de ${d.listed} listados (volume ≥ R$ ${big(d.filter.min_traded)}${d.filter.min_mcap ? `, valor de mercado ≥ R$ ${big(d.filter.min_mcap)}` : ""}).`,
              `${d.universe} liquid names out of ${d.listed} listed (traded ≥ R$ ${big(d.filter.min_traded)}${d.filter.min_mcap ? `, market cap ≥ R$ ${big(d.filter.min_mcap)}` : ""}).`)));
      v.body.scrollTop = s;
      v.setExport(() => tableExport("movers", [...d.gainers, ...d.losers, ...d.active], cols("change_pct").filter((c) => c.key !== "name")));
    };
    const paint = async (first: boolean) => {
      if (first) loading(v, crypto ? "CoinGecko" : "brapi");
      try {
        const d = await api(`/api/movers?${qs({ market: crypto ? "CRYPTO" : "B3", type: crypto ? undefined : kind, universe: ibov ? "IBOV" : undefined })}`, { signal: v.signal });
        last = d;
        draw(d);
        v.status({ source: d.source, ingested: d.as_of, base: t("clique = carregar no grupo", "click = load into group"), badge: "fresh", badgeText: "3 min" });
      } catch (e) {
        if (first) showError(v, e);
      }
    };
    await paint(true);
    const timer = setInterval(() => paint(false), 180_000);
    v.onDispose(() => clearInterval(timer));
  },
});
