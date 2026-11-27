// TAS — time & sales (reference: the "Time & Sales" panel): a header line with the symbol, the last price and the
// number of prints received, and the live/paused stream toggle at the right; then the tape TIME (UTC) | PRICE | SIZE |
// EXCHANGE | SIDE, newest on top, the price coloured by the aggressor (buy green, sell red), the side in muted text.
// Data: the worker's /api/tas/<symbol> (orderbook.py → Hyperliquid's public recentTrades, which carries only the last
// 10 prints: the worker keeps a rolling tape per contract while something polls it and marks where prints may be
// missing). B3 symbols (PETR4, WIN, WINZ26…) come from the user's own MetaTrader 5 when it is open and logged in
// (mt5feed.py: the terminal's trade ticks, the aggressor side from the tick flags — a print without one shows "—").
// DEMO3 = a synthetic FIXTURE tape. Shares the poll loop and controls of DOM (dom.ts).
import { api, qs } from "../api";
import { register } from "../command";
import { dateTime, num, t } from "../format";
import { el, loading, showError } from "../ui";
import { contractTitle, EVERY_TAILS, everyOf, everySeg, feed, links, refused, staleNote, statusOf, trim, unsupported, type Feed } from "./dom";

const LIMITS = [100, 200, 500];
const utc = (ms: number) => new Date(ms).toISOString().slice(11, 19);
const key = (x: any) => `${x.tid ?? ""}|${x.time}|${x.px}|${x.sz}|${x.side}`;

register({
  name: "TAS",
  title: ["Negócios (time & sales)", "Time & Sales"],
  needsSecurity: true,
  aliases: ["TAPE", "QR"],
  tails: [...EVERY_TAILS, "N100", "N200", "N500"],
  usage: "<PERP> TAS [1S|2S|5S] [N100|N200|N500]",
  examples: ["HL-BTC.PERP TAS", "XYZ-NVDA.PERP TAS", "ETH CRYPTO TAS", "PETR4 TAS", "WIN TAS", "DEMO3 TAS"],
  help: [
    "A fita de negócios de um contrato perpétuo da Hyperliquid (API pública, sem conta): horário (UTC, ao segundo), preço, tamanho, mercado e o lado agressor — compra (levantou a oferta, preço em verde) ou venda (bateu na compra, preço em vermelho) —, o mais recente no alto. No alto, o último preço e quantos negócios a fita já recebeu (passe o mouse: compras × vendas nas linhas exibidas). A Hyperliquid entrega só os 10 últimos negócios por consulta: o worker monta a fita enquanto algum painel a consulta (no máximo uma consulta a cada 4 s por contrato) e, quando uma consulta não encosta na anterior, marca a linha onde pode haver negócios faltando — num contrato muito líquido a fita é uma amostra, não o registro completo. Ações e futuros da B3 (PETR4, WIN, WINZ26, DOL) vêm do MetaTrader 5 da sua corretora quando ele está aberto e logado (pacote “realtime”; só leitura): os negócios que o terminal recebe, com o lado agressor quando a corretora o informa (sem ele, “—”). Mesmos símbolos do DOM (HL-BTC.PERP, BTC, XYZ-NVDA.PERP, ETH CRYPTO, PETR4, WIN; DEMO3 = fita sintética FIXTURE), então livro e fita podem ficar lado a lado. Atualiza a cada 1, 2 ou 5 s; o ícone de transmissão pausa e retoma. N100/N200/N500 = linhas exibidas. Linhas novas piscam na cor do lado. Exporta (CSV) as linhas exibidas.",
    "The tape of a Hyperliquid perpetual (public API, no account): time (UTC, to the second), price, size, venue and the aggressor side — buy (lifted the offer, price green) or sell (hit the bid, price red) — newest on top. Across the top, the last price and how many prints the tape has received (hover: buys vs sells over the rows shown). Hyperliquid returns only the last 10 prints per request: the worker builds the tape while some panel polls it (at most one request every 4 s per contract) and, when a request does not reach back to the previous one, marks the row where prints may be missing — on a very liquid contract the tape is a sample, not the complete record. B3 stocks and futures (PETR4, WIN, WINZ26, DOL) come from your broker's MetaTrader 5 while it is open and logged in (“realtime” pack; read-only): the prints the terminal receives, with the aggressor side when the broker sends it (without it, “—”). Same symbols as DOM (HL-BTC.PERP, BTC, XYZ-NVDA.PERP, ETH CRYPTO, PETR4, WIN; DEMO3 = synthetic FIXTURE tape), so the book and the tape can sit side by side. Refreshes every 1, 2 or 5 s; the stream icon pauses and resumes. N100/N200/N500 = rows shown. New rows flash in their side's colour. Exports (CSV) the rows shown.",
  ],
  async render(v) {
    const sec = v.ctx.security!;
    const tails = v.ctx.tails.map((x) => x.toUpperCase());
    const every = everyOf(tails, "pbb.tas.every", 2);
    const limit = LIMITS.find((n) => tails.includes(`N${n}`)) ?? 200;
    const evTail = tails.find((x) => EVERY_TAILS.includes(x) && x !== "PAUSE") ?? "";
    const tailsOf = (o: { limit?: number; ev?: string }) => {
      const n = o.limit ?? limit, ev = o.ev ?? evTail;
      return [...(ev ? [ev] : []), ...(n !== 200 ? [`N${n}`] : [])];
    };
    let perpId: string | null = null;
    v.tool.replaceChildren(
      everySeg(v, every, "pbb.tas.every", tailsOf({ ev: "" })),
      el("span", { class: "tb-sep" }),
      el("div", { class: "seg sm", role: "group", title: t("Linhas exibidas", "Rows shown") },
        ...LIMITS.map((n) => el("button", { type: "button", class: n === limit ? "on" : "", "aria-pressed": String(n === limit),
          onclick: () => v.retail(tailsOf({ limit: n })) }, t(`${n} linhas`, `${n} rows`)))),
      ...links(v, [
        ["DOM", () => `${sec} DOM`, t("Livro de ofertas do mesmo contrato", "Order book of the same contract")],
        ["CHART", () => `${perpId ?? sec} CHART`, t("Gráfico do contrato", "Chart of the contract")],
        ["PERP", () => "PERP", t("Monitor de perpétuos", "Perpetuals monitor")],
      ]));

    const sym = el("span", { class: "lb-sym" }, sec);
    const lastV = el("span", { class: "lb-v" }, "—");
    const prints = el("span", { class: "lb-v" }, "—");
    const noteBox = el("div");
    const tbody = el("tbody");
    const grid = el("table", { class: "grid lined lb-grid tas-tape" },
      el("thead", {}, el("tr", {},
        el("th", {}, t("Horário (UTC)", "Time (UTC)")), el("th", { class: "n" }, t("Preço", "Price")), el("th", { class: "n" }, t("Tam.", "Size")),
        el("th", {}, t("Mercado", "Exchange")), el("th", { class: "n" }, t("Lado", "Side")))),
      tbody);
    let st: Feed | null = null;
    let built = false;
    let seen: Set<string> | null = null;
    let lastPx: number | null = null;
    let last: any = null;

    const paint = (d: any) => {
      last = d;
      perpId = d.perp_id ?? null;
      sym.title = contractTitle(d);
      lastV.textContent = d.last == null ? "—" : num(d.last, d.px_decimals);
      lastV.className = "lb-v";
      if (lastPx != null && d.last != null && d.last !== lastPx) {
        void lastV.offsetWidth; // restart the animation when the price moves twice the same way
        lastV.classList.add(d.last > lastPx ? "flash-up" : "flash-down");
      }
      lastPx = d.last;
      prints.textContent = num(d.prints, 0);
      prints.title = `${t("Compras", "Buys")} ${d.buys} (${trim(d.buy_size, d.sz_decimals)}) · ${t("vendas", "sells")} ${d.sells} (${trim(d.sell_size, d.sz_decimals)})`
        + (d.since ? ` · ${t("fita desde", "tape since")} ${dateTime(d.since)}` : "")
        + (d.prints >= 500 ? ` · ${t("máx. 500 guardados", "500 kept at most")}` : "");
      noteBox.replaceChildren(...[staleNote(d), d.gaps ? el("div", { class: "note lb-note" }, t(
        "A Hyperliquid entrega só os 10 últimos negócios por consulta: nas linhas marcadas pode haver negócios faltando (mercado rápido). Use 1 s para reduzir as lacunas.",
        "Hyperliquid returns only the last 10 prints per request: prints may be missing at the marked rows (fast market). Use 1 s to narrow the gaps.")) : null,
        d.unknown_side ? el("div", { class: "note lb-note" }, t(`${d.unknown_side} negócios sem lado agressor informado pela corretora (—).`,
          `${d.unknown_side} prints without an aggressor side from the broker (—).`)) : null]
        .filter(Boolean) as HTMLElement[]);
      const rows: HTMLElement[] = [];
      for (const x of d.trades) {
        const fresh = seen != null && !seen.has(key(x));
        const fl = fresh && x.side ? (x.side === "buy" ? " flash-up" : " flash-down") : "";
        const cls = x.side === "buy" ? "up" : x.side === "sell" ? "down" : "";
        rows.push(el("tr", { class: x.gap_before ? "tas-gapb" : "" },
          el("td", { class: `tas-time${fl}`, title: new Date(x.time).toISOString() }, utc(x.time)),
          el("td", { class: `n ${cls}${fl}` }, num(x.px, d.px_decimals)),
          el("td", { class: `n tas-sz${fl}` }, trim(x.sz, d.sz_decimals)),
          el("td", { class: `lb-venue${fl}` }, x.venue),
          el("td", { class: `n lb-venue${fl}` }, x.side === "buy" ? t("Compra", "Buy") : x.side === "sell" ? t("Venda", "Sell") : "—")));
        if (x.gap_before) {
          rows.push(el("tr", { class: "tas-gap" }, el("td", { colspan: 5 },
            t("··· podem faltar negócios aqui ···", "··· prints may be missing here ···"))));
        }
      }
      tbody.replaceChildren(...(rows.length ? rows : [el("tr", {}, el("td", { colspan: 5, class: "lb-empty" },
        t("Nenhum negócio recebido ainda.", "No prints received yet.")))]));
      seen = new Set(d.trades.map(key));
      statusOf(v, d, every, `${d.shown} ${t("negócios", "prints")}`);
    };

    v.setExport(() => ({
      name: `tas_${sec.toLowerCase()}`,
      header: [t("Horário (UTC)", "Time (UTC)"), t("Preço", "Price"), t("Tamanho", "Size"), t("Mercado", "Exchange"), t("Lado", "Side"),
        t("Lacuna antes", "Gap before")],
      rows: last ? last.trades.map((x: any) => [new Date(x.time).toISOString(), x.px, x.sz, x.venue, x.side, x.gap_before ? 1 : ""]) : [],
    }));

    st = feed(v, every, tails.includes("PAUSE"), async (first) => {
      if (first) loading(v, t("Negócios (Hyperliquid / MT5)", "Prints (Hyperliquid / MT5)"));
      try {
        const d = await api(`/api/tas/${encodeURIComponent(sec)}?${qs({ limit })}`, { signal: v.signal });
        if (!built) {
          built = true;
          v.body.replaceChildren(el("div", { class: "lb" },
            el("div", { class: "lb-head" }, sym,
              el("span", { class: "cap" }, t("Último", "Last")), lastV, el("span", { class: "cap" }, t("Negócios", "Prints")), prints,
              el("span", { class: "tb-spacer" }), el("span", { class: "cap lb-paused" }, t("pausado", "paused")), st!.button),
            noteBox, el("div", { class: "lb-wrap" }, grid)));
        }
        paint(d);
        return true;
      } catch (e) {
        if ((e as any)?.name === "AbortError") return false;
        if (refused(e)) { unsupported(v, "TAS", e); return false; }
        if (!built) { showError(v, e); return true; }
        noteBox.replaceChildren(el("div", { class: "note lb-note" }, (e as Error).message));
        return true;
      }
    });
    await st.start();
  },
});
