// ALLQ — every source of an FX quote (reference: the terminal's ALLQ screen): the two quote rows, the crimson bar, the
// Contributor / Best Bid-Ask views, the stack of sources with bid, ask, spread and time, and at the right the forward
// points and the volatility.
//
// Every row is a real source with its own figures (/api/fx/quotes): broker feeds, Swissquote by spread profile (the
// tiers), Kraken's order book, Yahoo's last, the official fixings (ECB, PTAX bulletins, NBP, Federal Reserve H.10, US
// Treasury) and the NDF trades of the last repository session. Nothing is modelled here. A feed away from the reference
// (most CFDs on non-deliverable currencies are priced off the forward), too wide or locked is greyed and left out of the
// composite. The time of a broker feed is the moment it was read: the scanner does not publish the quote's own.
import "./allq.css";
import { register } from "../command";
import { date, num, srcText, t } from "../format";
import { openMenu } from "../menus";
import { actBtn, head, menuAct, numberKeys, pickField, redBar } from "../screen";
import { stillMatches } from "../shell/marks";
import { secBox, type SecChoice } from "../shell/secbox";
import { load, save, settings } from "../state";
import type { View } from "../types";
import { el, fill } from "../ui";
import {
  autoSource, buildForwards, ccy, CCYS, ccyInput, ccyMenu, clock, CIP_NOTE, forgetPair, fromIso, fxQuoteHead, iso, loadCal, loadForwards, loadPair, loadQuotes, loadVol, MARKET, modelBadge, pairCmd, pairCurves, pairFromTails,
  pairOf, pairScale, realizedVol, suggestedBar, tenorDate, VOLSRC, zonedIso, type Cal, type Family, type FwdSet, type FxForwards, type FxQuote, type FxQuotes, type FxVol, type PairData, type RateCurve, type VolKey,
} from "./frd";

type SrcPick = "all" | "broker" | "exchange" | "fixing" | "sdr";
const TENOR_PICK = ["SP", "ON", "1W", "1M", "2M", "3M", "6M", "9M", "1Y"];
const FWD_ROWS = ["TOD", "ON", "TOM", "TN", "SN", "1W", "2W", "3W", "1M", "2M", "3M", "4M", "5M", "6M", "9M", "1Y", "18M", "2Y"];
const VOL_ROWS = ["24H", "1H", "1W", "2W", "3W", "1M", "2M", "3M", "4M", "6M", "9M", "1Y"];
type FwdPick = "AUTO" | "CIP" | "CME" | "SDR" | "B3";
/** Every pair of the list, for the amber box: the dollar's first, then in the currencies' own order. */
const pairChoices = (typed: string): SecChoice[] => {
  const usd = (x: string) => Number(x.includes("USD"));
  const all = CCYS.flatMap((x) => CCYS.filter((y) => y.c !== x.c).map((y) => ({ id: `${x.c}${y.c}`, label: `${x.c}${y.c} Curncy`, name: `${t(...x.name)} / ${t(...y.name)}` })))
    .sort((p, q) => usd(q.id) - usd(p.id));
  return typed ? all.filter((x) => stillMatches(typed, x)) : all.filter((x) => x.id.endsWith("USD") || x.id.startsWith("USD"));
};
const KEY = "pbb.allq";
interface Saved { view?: "contrib" | "best"; open?: boolean; src?: SrcPick; every?: number; maxAge?: number; hide?: string[]; center?: boolean; more?: boolean; fwd?: FwdPick; vol?: VolKey; volMode?: "one" | "spread" }

register({
  name: "ALLQ",
  title: ["Todas as cotações de um par de moedas", "All quotes of a currency pair"],
  tails: ["SP", "BEST"],
  usage: "ALLQ [EURUSD] [SP|1W|1M|3M|6M|1Y] [BEST]",
  help: [
    "Fontes de cotação de um par (EURUSD por padrão): compra, venda, spread e hora por fonte, na visão por contribuidor (Swissquote abre por perfil de spread) ou na de melhor compra/venda; à direita, pontos a termo e volatilidade. Só fontes reais: corretoras (scanner do TradingView), Swissquote, livro da Kraken, Yahoo (último), fixings oficiais (BCE, boletins PTAX, NBP, H.10 do Fed, Tesouro dos EUA) e os NDFs do último pregão do repositório DTCC. Fontes longe da referência, com spread largo ou travadas ficam cinza e fora do composto. Com uma data (e hora) o painel mostra o spot e os fixings daquele momento. O prazo (1W…1Y) mostra o termo das fontes de mercado. Pontos a termo: futuros da CME, NDFs, B3 ou paridade coberta; volatilidade: realizada, implícita das opções (DTCC), ETF ou EWMA.",
    "Quote sources of a pair (EURUSD by default): bid, ask, spread and time per source, in the contributor view (Swissquote opens by spread profile) or the best bid/ask view; at the right, forward points and volatility. Real sources only: brokers (TradingView scanner), Swissquote, Kraken's book, Yahoo (last), official fixings (ECB, PTAX bulletins, NBP, Fed H.10, US Treasury) and the NDFs of the last DTCC repository session. Feeds away from the reference, too wide or locked are grey and left out of the composite. With a date (and time) the panel shows the spot and the fixings of that moment. The tenor (1W…1Y) shows the market sources' forwards. Forward points: CME futures, NDFs, B3 or covered parity; volatility: realized, implied from options (DTCC), ETF or EWMA.",
  ],
  async render(v: View) {
    const tails = v.ctx.tails.map((x) => x.toUpperCase());
    const [a, b] = pairFromTails(tails) ?? ["EUR", "USD"];
    const [mb, mq] = pairOf(a, b);
    const tenor = tails.find((x) => TENOR_PICK.includes(x)) ?? "SP";
    const st: Saved = load<Saved>(KEY, {});
    let view: "contrib" | "best" = tails.includes("BEST") ? "best" : st.view ?? "contrib", open = st.open !== false, src: SrcPick = st.src ?? "all", every = st.every ?? 20, maxAge = st.maxAge ?? 0, center = !!st.center, more = !!st.more;
    let fwdPick: FwdPick = st.fwd ?? "AUTO", volPick: VolKey = st.vol ?? "real", volMode: "one" | "spread" = st.volMode ?? "one", fwdMode: "points" | "outright" = "points", fwd2: FwdPick = "CME", vol2: VolKey = "sdr";
    const hide = new Set(st.hide ?? []);
    const keep = () => save(KEY, { view, open, src, every, maxAge, hide: [...hide], center, more, fwd: fwdPick, vol: volPick, volMode } satisfies Saved);
    const go = (o: { a?: string; b?: string; tenor?: string }) => {
      const x = o.a ?? a, y = o.b ?? b, tn = o.tenor ?? tenor;
      if (x !== y) v.retail([x, y, ...(tn !== "SP" ? [tn] : []), ...(view === "best" ? ["BEST"] : [])]);
    };
    let pair: PairData | null = null, q: FxQuotes | null = null, vol: FxVol | null = null, fwds: FxForwards | null = null, cal: Cal = null;
    let cb: RateCurve | null = null, cq: RateCurve | null = null, family: Family | null = null;
    let day: string | null = null, time = "", sideErr = "", qErr = "";
    const instant = () => (day ? zonedIso(day, time || "23:59", time ? settings.tz : "UTC") : null);

    const quoteBox = el("div", { class: "allq-q" });
    const bar = redBar({
      box: secBox({ label: `${a}${b} Curncy`, cls: "allq-sec", choices: pairChoices, pick: (x) => go({ a: x.slice(0, 3), b: x.slice(3) }) }),
      acts: [
        menuAct(1, t("Configurações", "Settings"), () => [
          ...[10, 20, 60, 0].map((n, i) => ({ label: n ? t(`A cada ${n} s`, `Every ${n} s`) : t("Só manual (↻)", "Manual only (↻)"), checked: every === n, head: i ? undefined : t("Atualização", "Refresh"), run: () => { every = n; keep(); schedule(); } })),
          ...[0, 2, 15, 60].map((n, i) => ({ label: n ? t(`Esconder com mais de ${n} min`, `Hide older than ${n} min`) : t("Mostrar qualquer idade", "Show any age"), checked: maxAge === n, head: i ? undefined : t("Idade das cotações ao vivo", "Age of live quotes"), sep: !i, run: () => { maxAge = n; keep(); paint(); } })),
          { label: t("Abrir perfis da Swissquote", "Expand Swissquote profiles"), checked: open, sep: true, run: () => { open = !open; keep(); paint(); } },
          { label: t(`Mostrar fontes escondidas (${hide.size})`, `Show hidden feeds (${hide.size})`), disabled: !hide.size, run: () => { hide.clear(); keep(); paint(); } },
          { label: t("Exportar (CSV)", "Export (CSV)"), run: () => v.exportCsv?.() }]),
        actBtn(2, t("Cotação | RFQ", "Quote | RFQ"), () => undefined, { disabled: true, title: t("Este terminal não executa ordens", "This terminal does not execute orders") }),
        actBtn(null, t("Confirmação | CNF", "Trade Affirmation | CNF"), () => undefined, { disabled: true, title: t("Este terminal não executa ordens", "This terminal does not execute orders") }),
        menuAct(3, t("Mais moedas | FXDS", "More Currencies | FXDS"), () => [
          { label: t("Matriz ao vivo (WCR)", "Live matrix (WCR)"), run: () => v.run(`WCR ${b}`) },
          { label: t("Fixings do BCE (CROSS)", "ECB fixings (CROSS)"), run: () => v.run(`CROSS ECB ${[...new Set([a, b, "EUR", "USD", "GBP", "JPY"])].join(" ")}`) },
          ...CCYS.filter((x) => x.c !== b && x.c !== a).map((x, i) => ({ label: `${pairOf(x.c, b).join("")}  ${t(...x.name)}`, sep: !i, head: i ? undefined : t(`Contra ${b}`, `Against ${b}`), run: () => { const [p, r] = pairOf(x.c, b); go({ a: p, b: r }); } }))]),
      ],
      right: [t("Todas as cotações", "All Quotes")],
    });
    const ctl = el("div", { class: "allq-ctl" });
    v.tool.replaceChildren(head(quoteBox, bar, ctl));

    const SRC: [SrcPick, string, string][] = [["all", "Todas", "All"], ["broker", "Corretoras", "Brokers"], ["exchange", "Livros de ofertas", "Order books"], ["fixing", "Fixings oficiais", "Official fixings"], ["sdr", "Negócios (DTCC)", "Trades (DTCC)"]];
    function controls() {
      const radio = (k: "contrib" | "best", label: string) => {
        const i = el("input", { type: "radio", name: `allq${v.panelId}`, checked: view === k }) as HTMLInputElement;
        i.addEventListener("change", () => { view = k; keep(); paint(); });
        return el("label", { class: "bb-opt" }, i, label);
      };
      const box = (on: boolean, label: string, set: (x: boolean) => void, title: string) => {
        const i = el("input", { type: "checkbox", checked: on }) as HTMLInputElement;
        i.addEventListener("change", () => { set(i.checked); keep(); paint(); });
        return el("label", { class: "bb-opt", title }, i, label);
      };
      const dIn = el("input", { type: "date", class: "bb-amber-input allq-date", value: day ?? iso(new Date()), max: iso(new Date()), "aria-label": t("Data", "Date") }) as HTMLInputElement;
      dIn.addEventListener("keydown", (e) => e.stopPropagation());
      dIn.addEventListener("change", () => { if (!dIn.value) return; day = dIn.value < iso(new Date()) || time ? dIn.value : null; controls(); void refresh(false); });
      const tIn = el("input", { class: "bb-amber-input allq-time", value: time, placeholder: "__:__:__", spellcheck: "false", "aria-label": t("Hora (HH:MM)", "Time (HH:MM)"), title: t(`Hora no fuso ${settings.tz}`, `Time in ${settings.tz}`) }) as HTMLInputElement;
      tIn.addEventListener("keydown", (e) => { e.stopPropagation(); if (e.key === "Enter") tIn.blur(); });
      tIn.addEventListener("change", () => { const x = tIn.value.trim(); if (x && !zonedIso("2026-01-01", x, "UTC")) { tIn.classList.add("bad"); return; } time = x; day = x ? day ?? iso(new Date()) : day === iso(new Date()) ? null : day; controls(); void refresh(false); });
      const live = () => { day = null; time = ""; controls(); void refresh(false); };
      const cur = SRC.find((x) => x[0] === src) ?? SRC[0];
      const pick: HTMLElement = el("button", { type: "button", class: "allq-ar", title: t("Escolher moeda", "Pick a currency"),
                                               onclick: () => openMenu(pick, ccyMenu(a, (c) => go({ a: c })), { plain: true }) }, "▾");
      fill(ctl,
        el("div", { class: "allq-row" },
          el("span", { class: "allq-l" }, t("Par", "Pair")), ccyInput(a, (c) => go({ a: c }), t("Moeda base", "Base currency")), pick,
          ccyInput(b, (c) => go({ b: c }), t("Moeda cotada", "Quote currency")),
          el("button", { type: "button", class: "allq-ar cy", title: t("Inverter", "Swap"), onclick: () => go({ a: b, b: a }) }, "↔"),
          el("span", { class: "allq-l" }, t("Prazo", "Tenor")), pickField(tenor, () => TENOR_PICK.map((x) => ({ label: x, checked: x === tenor, run: () => go({ tenor: x }) }))),
          dIn, tIn, el("button", { type: "button", class: "allq-ar red", title: t("Limpar data e hora", "Clear date and time"), "aria-label": t("Limpar data e hora", "Clear date and time"), onclick: live }, "⊗"),
          el("button", { type: "button", class: "btn sm", disabled: !day, onclick: live }, t("Ao vivo", "Live")),
          el("button", { type: "button", class: "allq-ar cy", title: t("Atualizar agora", "Refresh now"), "aria-label": t("Atualizar agora", "Refresh now"), onclick: () => { forgetPair(a, b); void refresh(false); } }, "↻")),
        el("div", { class: "allq-row" }, radio("contrib", t("Visão por contribuidor", "Contributor View")), radio("best", t("Visão melhor compra/venda", "Best Bid/Ask View")),
          el("span", { class: "fa-gap" }), box(center, t("Centrar no composto", "Center BBO"), (x) => { center = x; }, t("Mostra a linha do composto no meio, com as compras acima e as vendas abaixo", "Shows the composite line in the middle of the best bid/ask stack")),
          box(more, t("Mais curvas", "More Curves"), (x) => { more = x; }, t("Uma segunda fonte ao lado, nos painéis da direita", "A second source beside, in the right panes")),
          el("span", { class: "allq-l" }, t("Fontes", "Sources")),
          pickField(t(cur[1], cur[2]), () => SRC.map(([k, pt, en]) => ({ label: t(pt, en), checked: k === src, run: () => { src = k; keep(); controls(); paint(); } })), "allq-src")));
    }

    /** Spot used by the forward pane: the composite, else the last (or the spot of the past instant). */
    const spotMid = (): number | null => (day ? q?.rows.find((r) => r.kind === "last" && r.last != null)?.last ?? null
      : q?.composite ? (q.composite.bid + q.composite.ask) / 2 : pair?.last ?? null);
    function setOf(k: FwdPick): { set: FwdSet; used: string } | null {
      const mid = spotMid();
      if (mid == null) return null;
      const pickKey = k === "AUTO" ? autoSource(fwds, cb, cq) : k;
      const market = pickKey === "CIP" ? null : fwds?.sources[pickKey] ?? null;
      if (pickKey !== "CIP" && !market) return null;
      if (!market && (!cb || !cq)) return null;
      return { used: market ? pickKey : "CIP", set: buildForwards({ base: a, quote: b, mid, bid: day ? null : q?.composite?.bid, ask: day ? null : q?.composite?.ask, cb, cq, today: fromIso(day ?? iso(new Date())), cal, market, marketName: market ? pickKey : undefined, extend: k === "AUTO" }) };
    }

    const ageMin = (r: FxQuote) => { const x = r.time && r.time_kind !== "date" ? Date.parse(r.time) : NaN; return Number.isNaN(x) ? null : (Date.now() - x) / 60_000; };
    const isStale = (r: FxQuote) => !day && r.kind !== "fixing" && r.kind !== "sdr" && (ageMin(r) ?? 0) > 2;
    /** The rows of the stack at the chosen tenor: spot sources, or the market's own quotes near that delivery date. */
    function rows(): FxQuote[] {
      let list = q?.rows ?? [];
      if (tenor !== "SP") {
        const sp = setOf("CIP")?.set ?? setOf("AUTO")?.set;
        if (!sp) return [];
        const d = tenorDate(tenor, sp.spot, sp.today, cal).getTime();
        list = list.filter((r) => r.kind === "sdr" && r.expiry && Math.abs(fromIso(r.expiry).getTime() - d) <= 4 * 864e5);
        for (const k of ["CME", "B3", "SDR"] as const) {
          const s = fwds?.sources[k] ? setOf(k)?.set : null, r = s?.rows.find((x) => x.tenor === tenor);
          if (r) list = [...list, { code: k, name: `${t(...MARKET[k])} (${t("interpolado", "interpolated")})`, kind: "exchange", bid: null, ask: null, last: r.mid, time: fwds!.sources[k]!.date, time_kind: "date", source: fwds!.sources[k]!.source, url: fwds!.sources[k]!.url }];
        }
        const c = setOf("CIP")?.set.rows.find((x) => x.tenor === tenor);
        if (c) list = [...list, { code: "CIP", name: t("Paridade coberta (modelo)", "Covered parity (model)"), kind: "last", bid: null, ask: null, last: c.mid, time: cb?.asof ?? null, time_kind: "date", source: [cb?.source, cq?.source].filter(Boolean).join(" · "), note: CIP_NOTE(family) }];
      }
      return list.filter((r) => (src === "all" || r.kind === src || (src === "exchange" && r.kind === "last" && tenor !== "SP")) && !hide.has(r.code) && (!maxAge || r.kind === "fixing" || r.kind === "sdr" || (ageMin(r) ?? 0) <= maxAge));
    }
    const FLAG: Record<string, [string, string]> = { away: ["longe da referência (provável CFD sobre o termo): fora do composto", "away from the reference (probably a CFD on the forward): left out of the composite"],
      wide: ["spread acima de 0,5%: fora do composto", "spread above 0.5%: left out of the composite"], locked: ["compra = venda: fora do composto", "bid = ask: left out of the composite"] };
    const tip = (r: FxQuote) => [r.name, srcText(r.source), r.time ? `${r.time_kind === "query" ? t("lido em", "read at") : t("hora da fonte", "source's time")} ${r.time}` : null, r.note, r.flag ? t(...FLAG[r.flag]) : null, isStale(r) ? t("mais de 2 min", "older than 2 min") : null].filter(Boolean).join(" · ");
    const hcell = (x: string, cls = "") => el("th", { class: cls }, x);
    const pop = (r: FxQuote) => (r.url ? el("button", { type: "button", class: "allq-pop", title: t(`Abrir a página de ${r.name}`, `Open the page of ${r.name}`), "aria-label": r.name, onclick: (e: Event) => { e.stopPropagation(); window.open(r.url!, "_blank", "noopener"); } }, "↗") : el("span", {}));
    const rowMenu = (r: FxQuote) => (e: MouseEvent) => {
      e.preventDefault(); e.stopPropagation();
      openMenu(e.currentTarget as HTMLElement, [
        { label: t("Abrir a página da fonte", "Open the source's page"), disabled: !r.url, run: () => window.open(r.url!, "_blank", "noopener") },
        { label: t("Esconder esta fonte", "Hide this feed"), run: () => { hide.add(r.code); keep(); paint(); } },
        { label: t(`Usar no FRD (${r.code})`, `Use in FRD (${r.code})`), disabled: r.kind === "sdr", run: () => { save("pbb.frd", { ...load<object>("pbb.frd", {}), spot: r.code }); v.run(`FRD ${a}${b}`); } },
        { label: t("Gráfico do par", "Chart of the pair"), run: () => v.run(`${pairCmd(mb, mq)} CHART`) }], { plain: true });
    };

    function bestTable(list: FxQuote[], f: (x: number | null) => string): HTMLElement {
      const two = list.filter((r) => r.bid != null && r.ask != null && !r.parent && !r.flag && r.kind !== "fixing" && !isStale(r));
      const bids = [...two].sort((x, y) => y.bid! - x.bid!), asks = [...two].sort((x, y) => x.ask! - y.ask!);
      const line = (bid: FxQuote | undefined, ask: FxQuote | undefined, i: number) => el("tr", {},
        el("td", { class: "allq-c", title: bid ? tip(bid) : undefined }, bid?.code ?? ""), el("td", { class: "n" }, bid ? clock(bid.time) : ""), el("td", { class: `n ${i === 0 ? "allq-best" : ""}` }, bid ? f(bid.bid) : ""),
        el("td", { class: `n ${i === 0 ? "allq-best" : ""}` }, ask ? f(ask.ask) : ""), el("td", { class: "n" }, ask ? clock(ask.time) : ""), el("td", { class: "allq-c", title: ask ? tip(ask) : undefined }, ask?.code ?? ""));
      const comp = q?.composite && tenor === "SP" ? el("tr", { class: "allq-comp" }, el("td", { class: "allq-c" }, "COMP"), el("td", { class: "n" }, clock(q.fetched_at)), el("td", { class: "n" }, f(q.composite.bid)), el("td", { class: "n" }, f(q.composite.ask)), el("td", { class: "n" }, `n ${q.composite.n}`), el("td", { class: "allq-c" }, t("mediana", "median"))) : null;
      const body = bids.map((x, i) => line(x, asks[i], i));
      if (center && comp) {
        // the composite in the middle: bids better than it above, the rest below
        const at = Math.ceil(body.length / 2);
        body.splice(at, 0, comp);
      }
      return el("table", { class: "grid allq-tbl" },
        el("thead", {}, el("tr", {}, hcell(t("Fonte", "Source")), hcell(t("Hora", "Time"), "n"), hcell(t("Compra", "Bid"), "n"), hcell(t("Venda", "Ask"), "n"), hcell(t("Hora", "Time"), "n"), hcell(t("Fonte", "Source")))),
        el("tbody", {}, ...(center || !comp ? [] : [comp]), ...body));
    }
    function contribTable(list: FxQuote[], f: (x: number | null) => string, pip: number): HTMLElement {
      const good = list.filter((r) => r.bid != null && r.ask != null && !r.flag && !r.parent && (r.kind === "broker" || r.kind === "exchange") && !isStale(r));
      const bestBid = Math.max(...good.map((r) => r.bid!)), bestAsk = Math.min(...good.map((r) => r.ask!));
      const line = (r: FxQuote, cls = "") => {
        const mid = r.bid == null || r.ask == null, dim = r.flag || isStale(r);
        return el("tr", { class: `${cls} ${dim ? "allq-dim" : r.kind === "fixing" ? "allq-rl" : r.kind === "sdr" ? "allq-sdr" : ""}`.trim(), title: tip(r), oncontextmenu: rowMenu(r) },
          el("td", { class: "allq-c" }, r.children
            ? el("button", { type: "button", class: "allq-tw", "aria-expanded": String(open), "aria-label": t("Perfis de spread", "Spread profiles"), onclick: () => { open = !open; keep(); paint(); } }, open ? "▾" : "▸")
            : el("span", { class: "allq-tw" }), r.parent ? "" : r.code),
          el("td", { class: `allq-nm${r.parent ? " sub" : ""}` }, r.name), el("td", {}, pop(r)),
          mid ? el("td", { class: "n" }, f(r.last)) : el("td", { class: `n ${r.bid === bestBid && !dim && !r.parent ? "allq-best" : ""}` }, f(r.bid)), el("td", { class: "allq-sl" }, mid ? "" : "/"),
          mid ? el("td", { class: "missing" }, "") : el("td", { class: r.ask === bestAsk && !dim && !r.parent ? "allq-best" : "" }, f(r.ask)),
          el("td", { class: `n ${mid ? "missing" : ""}` }, mid ? "—" : num((r.ask! - r.bid!) * pip, 2)), el("td", { class: "n" }, clock(r.time)));
      };
      const comp: FxQuote[] = tenor === "SP" && q?.composite && (src === "all" || src === "broker") ? [{ code: "COMP", name: t(`Composto (mediana de ${q.composite.n} fontes)`, `Composite (median of ${q.composite.n} feeds)`), kind: "exchange", bid: q.composite.bid, ask: q.composite.ask, last: null, time: q.fetched_at, time_kind: "query", source: t("mediana das fontes ao vivo", "median of the live feeds") }] : [];
      // LAST = the newest price of any live feed, named
      const newest = tenor === "SP" ? [...list].filter((r) => (r.kind === "last" || r.kind === "broker" || r.kind === "exchange") && !r.flag && !r.parent && r.time && r.last != null).sort((x, y) => (y.time! > x.time! ? 1 : -1))[0] : undefined;
      const lastRow: FxQuote[] = newest ? [{ ...newest, code: "LAST", name: t(`Última atualização (${newest.code})`, `Last update (${newest.code})`), bid: null, ask: null, kind: "last", children: false }] : [];
      const shown = list.filter((r) => open || !r.parent);
      return el("table", { class: "grid allq-tbl" },
        el("thead", {}, el("tr", {}, hcell(t("Fonte", "Source")), hcell(t("Nome da fonte", "Firm Name")), hcell(""), hcell(t("Compra", "Bid"), "n"), hcell("/", "allq-sl"), hcell(t("Venda", "Ask")),
          hcell(t("Spread (pts)", "Spread (pts)"), "n"), hcell(t("Hora", "Time"), "n"))),
        el("tbody", {}, ...comp.map((r) => line(r, "allq-ex")), ...lastRow.map((r) => line(r)), ...shown.map((r) => line(r, r.code.startsWith("SWQ") ? "allq-ex" : ""))));
    }
    const fwdName = (k: FwdPick, used?: string) => (k === "AUTO" ? `Auto${used ? ` (${used})` : ""}` : k === "CIP" ? "CIP" : t(...MARKET[k]));
    const fwdItems = (cur: FwdPick, set: (k: FwdPick) => void) => () => (["AUTO", "CIP", "CME", "SDR", "B3"] as FwdPick[]).map((k) => ({ label: fwdName(k), checked: k === cur, disabled: k !== "AUTO" && k !== "CIP" && !fwds?.sources[k as "CME"], run: () => { set(k); keep(); paint(); } }));
    function fwdPane(): HTMLElement {
      const one = setOf(fwdPick), two = more ? setOf(fwd2) : null;
      const s = one?.set;
      const pts = (x: number) => num(x, Math.abs(x) < 1 ? 3 : 2);
      // TOD and TOM are one-day swaps before spot like ON and TN; a tenor the source does not reach reads "—"
      const at = (fs: FwdSet | undefined, x: string): string => {
        if (!fs) return "—";
        const r = fs.rows.find((y) => y.tenor === (x === "TOM" ? "TN" : x));
        if (x === "TOD") { const on = fs.rows.find((y) => y.tenor === "ON"), tn = fs.rows.find((y) => y.tenor === "TN"); if (!on) return "—"; const p = -(on.pts + (tn?.pts ?? 0)); return fwdMode === "points" ? pts(p) : num(fs.spotMid + p / fs.pip, fs.fdp); }
        if (x === "TOM") { if (!r) return "—"; return fwdMode === "points" ? pts(-r.pts) : num(r.mid, fs.fdp); }
        return r ? (fwdMode === "points" ? pts(r.pts) : num(r.mid, fs.fdp)) : "—";
      };
      const when = one ? (one.used === "CIP" ? cb?.asof ?? null : fwds?.sources[one.used as "CME"]?.date ?? null) : null;
      const c = (x: string) => el("td", { class: `n${x === "—" ? " missing" : ""}` }, x);
      const dt = (x: string) => (s ? date(iso(tenorDate(x, s.spot, s.today, cal))) : "");
      return el("div", { class: "allq-pane" },
        el("div", { class: "allq-ph" }, pickField(fwdMode === "points" ? t("Pontos a termo", "Forward Points") : t("Taxas a termo", "Forward Outrights"), () => [
          { label: t("Pontos a termo", "Forward Points"), checked: fwdMode === "points", run: () => { fwdMode = "points"; paint(); } },
          { label: t("Taxas a termo", "Forward Outrights"), checked: fwdMode === "outright", run: () => { fwdMode = "outright"; paint(); } }], "grow"),
          pickField(fwdName(fwdPick, one?.used), fwdItems(fwdPick, (k) => { fwdPick = k; })), more ? pickField(fwdName(fwd2, two?.used), fwdItems(fwd2, (k) => { fwd2 = k; })) : null),
        el("div", { class: "allq-scroll", title: one?.used === "CIP" ? CIP_NOTE(family) : undefined }, s ? el("table", { class: "grid allq-tbl" },
          el("thead", {}, el("tr", {}, hcell("", "rn"), hcell(t("Prazo", "Tenor")), hcell(t("Médio", "Mid"), "n"), more ? hcell(fwdName(fwd2), "n") : null, hcell(t("Vencimento", "Value date"), "n"), hcell(t("Em", "As of"), "n"))),
          el("tbody", {}, ...FWD_ROWS.map((x, i) => el("tr", { class: "allq-go", title: "FRD", onclick: () => v.run(`FRD ${a}${b}`) }, el("td", { class: "rn" }, `${101 + i})`), el("td", { class: "lbl" }, x), c(at(s, x)), more ? c(at(two?.set, x)) : null, el("td", { class: "n" }, dt(x)), el("td", { class: "n" }, clock(when))))))
          : el("div", { class: "empty" }, sideErr || (fwdPick !== "AUTO" && fwdPick !== "CIP" ? t("Esta fonte não tem o par", "This source does not have the pair") : t("Sem curvas de juros para o par nesta data", "No rate curves for the pair on this date")))));
    }
    const openVol = () => v.run(`${pairCmd(mb, mq)} GARCH`);
    function volPane(): HTMLElement {
      const row = (k: VolKey, x: string) => vol?.sources[k]?.rows.find((r) => r.tenor === x) ?? null;
      const second: VolKey | null = volMode === "spread" ? vol2 : more ? vol2 : null;
      const name = (k: VolKey) => t(...VOLSRC[k]);
      const items = (cur: VolKey, set: (k: VolKey) => void) => () => (["real", "sdr", "etf", "ewma"] as VolKey[]).map((k) => ({ label: name(k), checked: cur === k, disabled: !vol?.sources[k], run: () => { set(k); keep(); paint(); } }));
      const list = volPick === "etf" ? vol?.sources.etf?.rows.map((r) => r.tenor) ?? [] : VOL_ROWS;
      const closes = pair?.bars.map((x) => x.close) ?? [];
      return el("div", { class: "allq-pane" },
        el("div", { class: "allq-ph" }, pickField(volMode === "one" ? (volPick === "real" ? t("Vol realizada", "Realized Vol") : name(volPick)) : t(`${VOLSRC[volPick][0]} − ${VOLSRC[vol2][0]}`, `${VOLSRC[volPick][1]} − ${VOLSRC[vol2][1]}`), () => [
          ...items(volPick, (k) => { volPick = k; volMode = "one"; })(),
          { label: t("Diferença (implícita − realizada)", "Spread (implied − realized)"), checked: volMode === "spread", sep: true, run: () => { volMode = "spread"; volPick = vol?.sources.sdr ? "sdr" : vol?.sources.etf ? "etf" : "ewma"; vol2 = "real"; keep(); paint(); } }], "grow"),
          more && volMode === "one" ? pickField(name(vol2), items(vol2, (k) => { vol2 = k; })) : null, volPick === "ewma" ? modelBadge("EWMA", t("Modelo: EWMA(0,94) revertendo à média do histórico", "Model: EWMA(0.94) reverting to the history's average")) : volPick === "etf" ? modelBadge("ETF", t("Proxy: opções do ETF da moeda", "Proxy: options on the currency's ETF")) : null),
        el("div", { class: "allq-scroll" }, vol && list.length ? el("table", { class: "grid allq-tbl" },
          el("thead", {}, el("tr", {}, hcell("", "rn"), hcell(t("Prazo", "Tenor")), hcell(volMode === "spread" ? "Δ" : t("Vol %", "Vol %"), "n"), second && volMode === "one" ? hcell(name(second), "n") : null, hcell(t("Faixa", "Range"), "n"), hcell("n", "n"), hcell(t("Em", "As of"), "n"))),
          el("tbody", {}, ...list.map((x, i) => {
            const r = row(volPick, x), r2 = second ? row(second, x) : null;
            const val = volMode === "spread" ? (r && r2 ? r.atm - r2.atm : null) : r?.atm ?? null;
            return el("tr", { class: "allq-go", title: volPick === "real" ? t("Volatilidade do par (GARCH)", "The pair's volatility (GARCH)") : [vol!.sources[volPick]?.source, r?.trades ? t(`${r.trades} negócios`, `${r.trades} trades`) : null, r?.session].filter(Boolean).join(" · "), onclick: openVol }, el("td", { class: "rn" }, `${201 + i})`),
              el("td", { class: "lbl" }, x), el("td", { class: `n ${val == null ? "missing" : volMode === "spread" ? (val > 0 ? "up" : "down") : ""}` }, val == null ? "—" : `${volMode === "spread" && val > 0 ? "+" : ""}${num(val, 4)}`),
              second && volMode === "one" ? el("td", { class: `n ${r2 ? "" : "missing"}` }, r2 ? num(r2.atm, 4) : "—") : null,
              el("td", { class: "n" }, r?.lo != null && r.hi != null && r.lo !== r.hi ? `${num(r.lo, 2)}–${num(r.hi, 2)}` : ""), el("td", { class: "n" }, r?.n ? String(r.n) : ""), el("td", { class: "n" }, r ? clock(r.intraday ? r.date : r.date.slice(0, 10)) : "—"));
          }))) : el("div", { class: "empty" }, vol ? t("Sem volatilidade desta fonte para o par", "No volatility from this source for the pair") : closes.length > 60 && realizedVol(closes, 21) != null ? t("Carregando volatilidades…", "Loading volatilities…") : sideErr || "…")));
    }

    function paint() {
      if (!pair) return;
      const p = pair, mid = spotMid() ?? p.last;
      const { dp, pip } = pairScale(b, mid);
      const f = (x: number | null) => (x == null ? "—" : num(x, dp + 1));
      const all = rows();
      const sp0 = setOf("AUTO")?.set.spot;
      fill(quoteBox, fxQuoteHead(p, { valueDate: sp0 ? iso(sp0) : undefined }));
      const left = el("div", { class: "allq-scroll allq-left" }, qErr && !q ? el("div", { class: "err", role: "alert" }, el("div", {}, qErr), el("button", { type: "button", class: "btn sm", onclick: () => void refresh(false) }, t("Tentar de novo", "Retry")))
        : !q ? el("div", { class: "skeleton", "aria-busy": "true" }, el("div"), el("div", { style: { width: "80%" } }))
        : !all.length ? el("div", { class: "empty" }, t("Nenhuma fonte para este prazo com os filtros atuais.", "No source for this tenor with the current filters."))
        : view === "best" && !day ? bestTable(all, f) : contribTable(all, f, pip),
        q && Object.keys(q.errors).length ? el("div", { class: "allq-err" }, Object.entries(q.errors).map(([k, x]) => `${k}: ${x}`).join(" · ")) : null);
      fill(v.body, el("div", { class: "allq" },
        el("div", { class: "allq-title" }, el("span", { class: "allq-nm2" }, `${t(...ccy(a).name)} ${tenor === "SP" ? t("à vista", "Spot") : tenor}`),
          day ? el("span", { class: "allq-l" }, `${t("em", "at")} ${date(day)}${time ? ` ${time} (${settings.tz})` : ` · ${t("último do dia", "end of day")}`} · ${t("as corretoras não publicam histórico", "brokers publish no history")}`) : null,
          q?.note ? el("span", { class: "allq-l" }, t(...(q.note.split(" / ") as [string, string]))) : null),
        el("div", { class: "allq-main" }, left, el("div", { class: "allq-right" }, fwdPane(), volPane())),
        suggestedBar([{ fn: "FRD", text: ["Calcular taxas e pontos a termo", "Calculate forward rates and points"], run: () => v.run(`FRD ${a}${b}`) },
                      { fn: "FXIP", text: ["Portal de informações de câmbio", "FX information portal"], run: () => v.run(`FXIP ${a === "USD" ? b : a}`) },
                      { fn: "OVML", text: ["Precificar opções de câmbio", "Price currency options"], run: () => v.run(`OVML ${mb}${mq}`) }])));
      v.setExport(() => ({ name: `allq_${a}${b}_${tenor}${day ? `_${day}` : ""}`, header: ["source", "name", "kind", "bid", "ask", "last", "time", "time_kind", "flag", "publisher", "url"], rows: all.map((r) => [r.code, r.name, r.kind, r.bid, r.ask, r.last, r.time, r.time_kind, r.flag, r.source, r.url]) }));
    }

    numberKeys(v, (n) => {
      if (n > 100 && n <= 100 + FWD_ROWS.length) { v.run(`FRD ${a}${b}`); return true; }
      if (n > 200 && n <= 200 + VOL_ROWS.length) { openVol(); return true; }
      const btn = v.tool.querySelector<HTMLButtonElement>(`.fa-bar [data-n="${n}"]`);
      if (btn && !btn.disabled) { setTimeout(() => btn.click()); return true; }
      return false;
    });
    controls();
    v.body.replaceChildren(el("div", { class: "skeleton", "aria-busy": "true" }, el("div"), el("div", { style: { width: "80%" } }), el("div", { style: { width: "60%" } })));
    let seq = 0, sideAt = "";
    /** The slower panes (curves, market forwards, volatilities): once per date, then every five minutes with the memo. */
    async function side() {
      const d = day, key = `${d ?? ""}|${Math.floor(Date.now() / 300_000)}`;
      if (sideAt === key) return;
      sideAt = key;
      sideErr = "";
      const fail = (e: unknown) => { if ((e as Error)?.name !== "AbortError") sideErr = (e as Error).message; return null; };
      const [cv, h] = await Promise.all([pairCurves(a, b, d), loadCal(a, b)]);
      if (v.signal.aborted || d !== day) return;
      cb = cv.cb; cq = cv.cq; family = cv.family; cal = h.cal;
      paint();
      const [f, vv] = await Promise.all([mb === a ? loadForwards(mb, mq, d).catch(fail) : Promise.resolve(null), loadVol(mb, mq, d).catch(fail)]);
      if (v.signal.aborted || d !== day) return;
      fwds = f; vol = vv;
      paint();
    }
    const refresh = async (first: boolean) => {
      const my = ++seq;
      try {
        const at = instant() ?? undefined;
        const [p, qq] = await Promise.all([loadPair(a, b), loadQuotes(a, b, at).catch((e) => { qErr = (e as Error).message; return null; })]);
        if (v.signal.aborted || my !== seq) return;
        pair = p;
        if (qq) { q = qq; qErr = ""; }
        if (first) v.subtitle(`${a}${b}`);
        paint();
        v.status({ source: srcText([...new Set((q?.rows ?? []).map((r) => r.source))].slice(0, 6).join(" · ") || p.source), event: day ?? p.date, ingested: q?.fetched_at ?? p.ingested, base: t("só fontes reais; corretoras: hora da leitura", "real sources only; brokers: time read"),
                   badge: p.fixture ? "fixture" : qErr ? "stale" : "fresh", badgeText: p.fixture ? "FIXTURE" : day ? t("histórico", "historic") : qErr ? t("desatualizado", "stale") : t("ao vivo", "live") });
        const slowerPanes = side().catch(() => undefined);
        if (!first) await slowerPanes;
      } catch (e) {
        if ((e as Error)?.name === "AbortError" || v.signal.aborted || my !== seq || !first) return;
        fill(v.body, el("div", { class: "err", role: "alert" }, el("strong", {}, t(`Sem cotação para ${a}${b}`, `No price for ${a}${b}`)), el("div", {}, (e as Error).message), el("button", { type: "button", class: "btn sm", onclick: () => void refresh(true) }, t("Tentar de novo", "Retry"))));
        v.status({ badge: "error", badgeText: t("erro", "error") });
      }
    };
    let stopRefresh: (() => void) | undefined;
    let activeRefresh: Promise<void> | undefined;
    const refreshLive = () => activeRefresh ??= refresh(false).finally(() => { activeRefresh = undefined; });
    function schedule() {
      stopRefresh?.();
      stopRefresh = every ? v.every(every * 1000, refreshLive, { when: () => !day }) : undefined;
    }
    schedule();
    await refresh(true);
  },
});
