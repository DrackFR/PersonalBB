// OPT: B3 options chain (brapi Pro) with in-house Black-Scholes IV/greeks on DU/252, legs and payoff chart.
import { portfolioToggle } from "./futoptions";
import { api, qs } from "../api";
import { register } from "../command";
import { date, num, pct, signClass, t } from "../format";
import { el, fill, loading, showError, sourceBadge, sparkline, table, tableExport, type Col } from "../ui";
import "./options.css";
import { withBar } from "./actbar";
import { renderOptus } from "./optionsus";

interface Opt {
  symbol: string; side: "call" | "put"; style: string | null; strike: number; expiration: string; lot: number | null;
  close: number | null; bid: number | null; ask: number | null; mid: number | null; quote_date: string | null;
  price_used: number | null; price_basis: "close" | "mid" | "close_stale" | null; stale_quote: boolean;
  volume: number | null; open_interest: number | null; du: number;
  iv: number | null; iv_reason: string | null; delta: number | null; gamma: number | null; vega_pp: number | null;
  theta_du: number | null; iv_brapi: number | null; delta_brapi: number | null; model_brapi: string | null;
  inferred: string[];
}
interface Row { strike: number; call: Opt | null; put: Opt | null }
interface Rate { annual: number; r_cont: number; source: string; series: string | null; date: string | null; override: boolean }
interface Chain {
  underlying: string; spot: number | null; spot_source: string | null; expirations: string[]; expiry: string; monthly: boolean;
  trade_date: string | null; settle: string; du: number; t: number; rate: Rate; rows: Row[]; atm_strike: number | null;
  series_count: number; duplicates: number; styles: Record<string, number>; stale_quotes: number; inferred: number;
  brapi_analytics: boolean; history: { provider_daily: boolean; first_capture: string | null };
  source: string; ingested_at: string | null; stale: boolean; errors: string[]; fixture: boolean;
}
interface Leg {
  kind: "call" | "put" | "stock"; qty: number; premium: number; symbol?: string; strike?: number; expiry?: string;
  iv?: number | null; lot: number;
}

const IV_REASON: Record<string, [string, string]> = {
  below_intrinsic: ["prêmio abaixo do intrínseco (europeu)", "premium below European intrinsic"],
  no_time_value: ["sem valor extrínseco", "no time value"],
  above_max: ["prêmio acima do máximo teórico", "premium above theoretical max"],
  expired: ["vence hoje (DU = 0)", "expires today (DU = 0)"],
  no_price: ["sem preço (sem negócio nem bid/ask)", "no price (no trade nor bid/ask)"],
  no_spot: ["sem preço do ativo-objeto", "no underlying price"],
  no_side: ["tipo da opção desconhecido", "unknown option type"],
  no_convergence: ["não convergiu", "did not converge"],
  invalid_input: ["dados inválidos", "invalid input"],
  no_rate: ["sem taxa livre de risco", "no risk-free rate"],
};
const reasonText = (r: string | null) => (r ? t(...(IV_REASON[r] ?? [r, r])) : "");
const isExpiry = (s: string) => /^\d{4}-\d{2}(-\d{2})?$/.test(s);

register({
  name: "OPT",
  title: ["Opções listadas (B3)", "Listed options (B3)"],
  needsSecurity: true,
  aliases: ["OMON"],
  usage: "<TICKER> OPT [vencimento AAAA-MM-DD | AAAA-MM]",
  examples: ["PETR4 OPT", "AAPL.US OPT"],
  help: [
    "Para um papel dos EUA (AAPL.US) mostra a cadeia do OPTUS (sem chave). Cadeia de opções da B3 pela brapi Pro (requer BRAPI_TOKEN; sem token só PETR4): calls à esquerda, strike no centro, puts à direita, com o strike no dinheiro (ATM) destacado e centralizado. IV e gregas são calculadas aqui por Black-Scholes europeu com T = dias úteis/252 (calendário nacional) e r = ln(1 + CDI) (SGS 4389; Selic 432 se faltar; altere em r). O prêmio usado é o fechamento quando a série negociou no pregão da cadeia; senão o meio do bid/ask de fechamento (itálico); senão o último negócio antigo (âmbar). Clique numa opção para adicionar uma perna comprada (Shift+clique: vendida); a tabela de pernas aceita edição de quantidade, prêmio e IV, e o gráfico mostra o P&L no vencimento e hoje. 'Hist.' abre o histórico diário da série (brapi Pro) com a IV recalculada a cada pregão. A IV da brapi (dias corridos/365, binomial nas americanas) aparece só como conferência. Calls americanas sem dividendos valem o mesmo que europeias; puts americanas e calls antes de dividendos têm prêmio de exercício antecipado que o modelo ignora.",
    "For a US security (AAPL.US) it shows the OPTUS chain (no key). B3 options chain from brapi Pro (needs BRAPI_TOKEN; without it only PETR4): calls on the left, strike in the middle, puts on the right, with the at-the-money strike highlighted and centred. IV and greeks are computed here with European Black-Scholes, T = business days/252 (national calendar) and r = ln(1 + CDI) (SGS 4389; Selic 432 as fallback; override in r). The premium used is the close when the series traded in the chain's session; else the closing bid/ask mid (italic); else the older last trade (amber). Click an option to add a long leg (Shift+click: short); the legs table lets you edit quantity, premium and IV, and the chart shows P&L at expiry and today. 'Hist.' opens the series' daily history (brapi Pro) with IV recomputed for each session. brapi's own IV (calendar days/365, binomial for American series) is shown only as a cross-check. American calls without dividends are worth the same as European ones; American puts and calls ahead of dividends carry an early-exercise premium the model ignores.",
  ],
  async render(v) {
    const sec = v.ctx.security!;
    if (/\.US$/.test(sec)) return renderOptus(v);  // US listed chain (Cboe / Yahoo / Nasdaq)
    let expiry = v.ctx.tails.find(isExpiry);
    let chain: Chain | null = null;
    const legs: Leg[] = [];

    const expSel = el("select", { title: t("Vencimento", "Expiry") }) as HTMLSelectElement;
    const basisSel = el("select", { title: t("Prêmio usado na IV", "Premium used for IV") },
      el("option", { value: "auto" }, t("prêmio: auto", "premium: auto")),
      el("option", { value: "close" }, t("prêmio: fechamento", "premium: close")),
      el("option", { value: "mid" }, t("prêmio: meio bid/ask", "premium: bid/ask mid"))) as HTMLSelectElement;
    const rIn = el("input", { type: "number", step: "0.01", placeholder: "CDI", class: "field num", style: { width: "76px" },
                              title: t("Taxa livre de risco % a.a. (vazio = CDI)", "Risk-free rate % p.a. (empty = CDI)") }) as HTMLInputElement;
    const side = el("select", { "aria-label": t("Tipo de opção", "Option side") },
      el("option", { value: "" }, t("Calls e puts", "Calls and puts")),
      el("option", { value: "call" }, "Calls"),
      el("option", { value: "put" }, "Puts")) as HTMLSelectElement;
    const strikeInput = (label: string) => el("input", { class: "field sm num", type: "number",
      min: "0", step: "any", placeholder: label, "aria-label": label }) as HTMLInputElement;
    const minStrike = strikeInput(t("Strike mín.", "Min strike"));
    const maxStrike = strikeInput(t("Strike máx.", "Max strike"));
    side.addEventListener("change", () => load());
    for (const input of [minStrike, maxStrike]) {
      input.addEventListener("change", () => load());
    }
    expSel.addEventListener("change", () => { expiry = expSel.value; load(); });
    basisSel.addEventListener("change", () => load());
    rIn.addEventListener("keydown", (e) => e.key === "Enter" && load());
    v.tool.replaceChildren(withBar(v, { sec, title: t("Monitor de opções", "Option Monitor"), refresh: () => void load(true), fns: [["IVS", t("Superfície de volatilidade", "Volatility surface")], ["OPTA", t("Análise agregada", "Aggregated analysis")], ["OSTR", t("Estratégias", "Strategies")], ["HIVG", t("Volatilidade implícita histórica", "Historical implied volatility")], ["OBT", t("Back-test de opções", "Options back-test")]] },
      portfolioToggle(v, () => void load()),
      expSel, side, minStrike, maxStrike, basisSel, el("span", { class: "cap" }, "r %"), rIn, el("span", { class: "tb-sep" }),
      el("button", { class: "btn", onclick: () => load(true), title: t("Ignorar cache e consultar a brapi", "Bypass cache and query brapi") },
        t("Atualizar", "Refresh")),
      el("span", { class: "tb-spacer" }),
      el("button", { class: "btn", onclick: () => v.run(`${sec} IVS`), title: t("Superfície de volatilidade implícita (IVS)", "Implied volatility surface (IVS)") },
        t("Superfície", "Surface")),
      el("button", { class: "btn", onclick: () => v.run(`${sec} OPTA`), title: t("Análise agregada: put/call, OI por strike, max pain, GEX (OPTA)", "Aggregated analysis: put/call, OI by strike, max pain, GEX (OPTA)") },
        "OPTA"),
      el("button", { class: "btn", onclick: () => v.run(`${sec} OSTR`), title: t("Construtor de estratégias: modelos, curvas, prob. de lucro (OSTR)", "Strategy builder: templates, curves, prob. of profit (OSTR)") },
        "OSTR"),
      el("button", { class: "btn", onclick: () => v.run("OPTUS"), title: t("Opções listadas nos EUA, sem chave (Cboe, Yahoo ou Nasdaq): OPTUS <símbolo>", "US listed options, no key (Cboe, Yahoo or Nasdaq): OPTUS <symbol>") },
        "OPTUS")));

    const head = el("div");
    const grid = el("div", { class: "opt-chain" });
    const legsBox = el("div");
    const payoffBox = el("div");
    const histBox = el("div");

    async function load(refresh = false) {
      if (!chain) loading(v, "brapi Pro");
      try {
        const d: Chain = await api(`/api/opt/${sec}?${qs({ expiry, side: side.value || undefined, minStrike: minStrike.value || undefined,
          maxStrike: maxStrike.value || undefined, r: rIn.value || undefined, price: basisSel.value, refresh: refresh ? 1 : undefined })}`,
                                   { signal: v.signal });
        chain = d;
        expiry = d.expiry;
        renderChain(d);
      } catch (e) {
        showError(v, e);
        chain = null;
      }
    }

    function renderChain(d: Chain) {
      expSel.replaceChildren(...d.expirations.map((x) => el("option", { value: x, selected: x === d.expiry }, date(x))));
      if (!rIn.value && d.rate) rIn.placeholder = num(d.rate.annual * 100, 2);
      const r = d.rate;
      fill(head,
        el("div", { class: "chips", style: { padding: "8px 8px 4px" } },
          el("span", { class: "covchip", title: d.spot_source ?? "" }, `${t("Ativo", "Spot")} ${num(d.spot, 2)}`),
          el("span", { class: "covchip" }, `${t("Venc.", "Exp.")} ${date(d.expiry)} · ${d.monthly ? t("mensal", "monthly") : t("semanal", "weekly")}`),
          el("span", { class: "covchip", title: t("Dias úteis da data-base ao vencimento (calendário nacional)", "Business days from settle to expiry (national calendar)") },
            `DU ${d.du} · T ${num(d.t, 4)} · ${t("base", "settle")} ${date(d.settle)}`),
          el("span", { class: "covchip", title: `${r.source}${r.series ? " " + r.series : ""}${r.date ? " · " + date(r.date) : ""}` },
            `r ${pct(r.annual, 2)} a.a. (${t("contínua", "cont.")} ${pct(r.r_cont, 2)}) · ${r.override ? t("informada", "override") : r.series ?? r.source}`),
          el("span", { class: "covchip" }, `${d.series_count} ${t("séries", "series")} · ${Object.entries(d.styles).map(([k, n]) => `${k} ${n}`).join(" · ")}`),
          d.stale_quotes ? el("span", { class: "covchip", title: t("Último negócio anterior ao pregão da cadeia", "Last trade before the chain's session") },
            `${d.stale_quotes} ${t("cotações antigas", "stale quotes")}`) : null,
          d.inferred ? el("span", { class: "covchip" }, `${d.inferred} ${t("com tipo/vencimento inferido pelo código B3", "with type/expiry inferred from the B3 code")}`) : null,
          d.duplicates ? el("span", { class: "covchip" }, `${d.duplicates} ${t("séries duplicadas ocultas", "duplicate series hidden")}`) : null,
          ...d.errors.map((e) => el("span", { class: "covchip down" }, e))),
        d.fixture ? el("div", { class: "note warn" }, t("Dados FICTÍCIOS (modo fixtures) — apenas para testar a interface.", "FICTIONAL data (fixtures mode) — UI testing only.")) : null,
        el("div", { class: "note" }, d.history.provider_daily
          ? t(`A brapi Pro tem histórico diário por série (só pregões com negócio): use "Hist." numa perna para a IV histórica. Capturas locais da cadeia (bid/ask, OI, IV) acumulam desde ${d.history.first_capture ? date(d.history.first_capture) : "hoje"}.`,
              `brapi Pro has daily history per series (sessions with trades only): use "Hist." on a leg for historical IV. Local chain captures (bid/ask, OI, IV) accumulate from ${d.history.first_capture ? date(d.history.first_capture) : "today"}.`)
          : t("Histórico sintético (fixtures).", "Synthetic history (fixtures).")),
        el("div", { class: "note" }, t(
          `Fim de dia (pregão ${date(d.trade_date)}); só séries com negócio nos últimos 10 pregões; bid/ask = livro no fechamento. IV/gregas: Black-Scholes europeu, T = DU/252, r = ln(1+CDI). Itálico = meio bid/ask; âmbar = último negócio antigo. IV brapi (dias corridos/365; binomial nas americanas) só como conferência no tooltip.`,
          `End of day (session ${date(d.trade_date)}); only series traded in the last 10 sessions; bid/ask = closing book. IV/greeks: European Black-Scholes, T = DU/252, r = ln(1+CDI). Italic = bid/ask mid; amber = older last trade. brapi IV (calendar days/365; binomial for American) only as a tooltip cross-check.`)));
      grid.replaceChildren(chainTable(d));
      fill(v.body, head, grid, el("div", { class: "sect" }, t("Estratégia", "Strategy")), legsBox, payoffBox, histBox);
      requestAnimationFrame(() => {
        const atm = grid.querySelector("tr.atm") as HTMLElement | null;
        if (atm) grid.scrollTop = atm.offsetTop - grid.clientHeight / 2 + atm.clientHeight / 2;
      });
      renderLegs();
      v.subtitle(`${d.underlying} · ${date(d.expiry)}`);
      v.setExport(() => chainExport(d));
      v.status({ source: d.source, event: d.trade_date, ingested: d.ingested_at,
                 base: t("T = DU/252 · r = CDI contínuo · BS europeu", "T = DU/252 · r = continuous CDI · European BS"),
                 ...sourceBadge(d.source, d.ingested_at, 60 * 12, d.stale) });
    }

    // ---------------------------------------------------------------- chain grid
    function chainTable(d: Chain): HTMLTableElement {
      // [label, tooltip, value, kind]: kind "oi" draws the open-interest bar, "bid"/"ask" colour the quote (reference 2).
      const sideCols: [string, string, (o: Opt) => Node | string | null, string][] = [
        ["OI", t("Contratos em aberto", "Open interest"), (o) => o.open_interest == null ? null : num(o.open_interest, 0), "oi"],
        ["Vol", t("Volume (contratos)", "Volume (contracts)"), (o) => o.volume == null ? null : num(o.volume, 0), ""],
        ["Bid", t("Melhor compra no fechamento", "Best bid at close"), (o) => o.bid == null ? null : num(o.bid, 2), "bid"],
        ["Ask", t("Melhor venda no fechamento", "Best ask at close"), (o) => o.ask == null ? null : num(o.ask, 2), "ask"],
        [t("Prêmio", "Prem."), t("Prêmio usado na IV", "Premium used for IV"), (o) => o.price_used == null ? null : num(o.price_used, 2), "prem"],
        ["IV", t("Volatilidade implícita (BS, DU/252)", "Implied vol (BS, DU/252)"), (o) => o.iv == null ? null : pct(o.iv, 1), ""],
        ["Δ", "Delta", (o) => o.delta == null ? null : num(o.delta, 2), ""],
      ];
      const callCols = sideCols;
      const putCols = sideCols.slice().reverse();
      const spot = d.spot ?? NaN;
      const maxOi = Math.max(1, ...d.rows.flatMap((r) => [r.call?.open_interest ?? 0, r.put?.open_interest ?? 0]));
      const cell = (o: Opt | null, c: (typeof sideCols)[number], itm: boolean, side: "c" | "p") => {
        const shown = o ? c[2](o) : null;
        const kind = c[3];
        const oi = kind === "oi" && o?.open_interest ? o.open_interest : 0;
        const cls = ["n", kind, o ? "opt-click" : "", itm ? "itm" : "", shown == null ? "missing" : "",
          oi ? `oi ${side} bar-fill${side === "p" ? " l" : ""}` : "",
          kind === "prem" && o?.price_basis === "mid" ? "opt-mid" : "", kind === "prem" && o?.price_basis === "close_stale" ? "opt-stale" : ""].join(" ");
        return el("td", {
          class: cls, title: o ? optTitle(o) : undefined, style: oi ? `--fill: ${((oi / maxOi) * 100).toFixed(1)}%` : undefined,
          onclick: o ? (e: MouseEvent) => addLeg(o, e.shiftKey ? -1 : 1) : undefined,
        }, shown ?? "—");
      };
      const tbl = el("table", { class: "grid lined opt-ladder", role: "grid" },
        el("thead", {},
          el("tr", {}, el("th", { class: "grp c", colspan: callCols.length }, "CALLS"), el("th", { class: "k" }, ""),
            el("th", { class: "grp p", colspan: putCols.length }, "PUTS")),
          el("tr", {}, callCols.map((c) => el("th", { class: "n", title: c[1] }, c[0])), el("th", { class: "k" }, "Strike"),
            putCols.map((c) => el("th", { class: "n", title: c[1] }, c[0])))),
        el("tbody", {}, d.rows.map((r) =>
          el("tr", { class: r.strike === d.atm_strike ? "atm" : "" },
            callCols.map((c) => cell(r.call, c, r.strike < spot, "c")),
            el("td", { class: "k" }, num(r.strike, 2)),
            putCols.map((c) => cell(r.put, c, r.strike > spot, "p"))))));
      return tbl;
    }

    function optTitle(o: Opt): string {
      const lines = [
        `${o.symbol} · ${o.side}${o.style ? " " + o.style : ""} · K ${num(o.strike, 2)} · ${t("lote", "lot")} ${o.lot ?? "—"}`,
        `${t("Último", "Last")} ${num(o.close, 2)} (${date(o.quote_date)}) · bid ${num(o.bid, 2)} · ask ${num(o.ask, 2)} · mid ${num(o.mid, 3)}`,
        `${t("Prêmio usado", "Premium used")}: ${o.price_basis ?? "—"}`,
        o.iv != null ? `IV ${pct(o.iv, 2)} · Δ ${num(o.delta, 3)} · Γ ${num(o.gamma, 4)} · Vega(1pp) ${num(o.vega_pp, 4)} · Θ/DU ${num(o.theta_du, 4)}`
          : `IV — ${reasonText(o.iv_reason)}`,
        o.iv_brapi != null ? `${t("Conferência brapi", "brapi cross-check")}: IV ${pct(o.iv_brapi, 2)} · Δ ${num(o.delta_brapi, 3)} (${o.model_brapi ?? "?"})` : "",
        o.style === "american" && o.side === "put" ? t("Put americana: BS ignora o exercício antecipado", "American put: BS ignores early exercise") : "",
        o.inferred.length ? `${t("Inferido pelo código B3", "Inferred from B3 code")}: ${o.inferred.join(", ")}` : "",
        t("Clique: comprar · Shift+clique: vender", "Click: buy · Shift+click: sell"),
      ];
      return lines.filter(Boolean).join("\n");
    }

    // ---------------------------------------------------------------- legs
    function addLeg(o: Opt, sign: number) {
      const lot = o.lot ?? 100;
      legs.push({ kind: o.side, qty: sign * lot, lot, premium: o.price_used ?? o.mid ?? o.close ?? 0, symbol: o.symbol,
                  strike: o.strike, expiry: o.expiration, iv: o.iv });
      renderLegs();
    }

    function renderLegs() {
      if (!chain) return;
      const spot = chain.spot;
      const numIn = (val: number | null | undefined, step: string, on: (x: number) => void, title?: string) => {
        const i = el("input", { type: "number", class: "field sm num", step, value: val == null ? "" : String(val), title }) as HTMLInputElement;
        i.addEventListener("change", () => { const x = Number(i.value); if (Number.isFinite(x)) { on(x); renderLegs(); } });
        return i;
      };
      const rows = legs.map((g, i) => el("tr", {},
        el("td", {}, el("button", { class: `btn ${g.qty > 0 ? "up" : "down"}`, title: t("Inverter compra/venda", "Flip buy/sell"),
          onclick: () => { g.qty = -g.qty; renderLegs(); } }, g.qty > 0 ? t("Compra", "Buy") : t("Venda", "Sell"))),
        el("td", {}, numIn(Math.abs(g.qty), "1", (x) => { g.qty = Math.sign(g.qty || 1) * Math.abs(x); },
          t("Quantidade (unidades; lote padrão 100)", "Quantity (units; standard lot 100)"))),
        el("td", {}, g.kind.toUpperCase()),
        el("td", {}, g.symbol ?? (g.kind === "stock" ? chain!.underlying : "—")),
        el("td", { class: "n" }, g.strike != null ? num(g.strike, 2) : "—"),
        el("td", {}, g.expiry ? date(g.expiry) : "—"),
        el("td", {}, numIn(g.premium, "0.01", (x) => { g.premium = x; }, t("Preço de entrada", "Entry price"))),
        el("td", {}, g.kind === "stock" ? "—" : numIn(g.iv != null ? Math.round(g.iv * 10000) / 100 : null, "0.1",
          (x) => { g.iv = x > 0 ? x / 100 : null; }, t("IV % (vazio = 30% assumido)", "IV % (empty = 30% assumed)"))),
        el("td", { class: "act" },
          g.symbol && g.expiry ? el("button", { class: "btn", onclick: () => showHistory(g) }, "Hist.") : null,
          el("button", { class: "btn ghost", title: t("Remover", "Remove"), onclick: () => { legs.splice(i, 1); renderLegs(); } }, "×"))));
      fill(legsBox,
        el("div", { class: "chips opt-legs-bar" },
          el("button", { class: "btn", disabled: !spot, onclick: () => { legs.push({ kind: "stock", qty: 100, lot: 100, premium: spot ?? 0 }); renderLegs(); } },
            t("+ ação (100)", "+ stock (100)")),
          legs.length ? el("button", { class: "btn", onclick: () => { legs.length = 0; renderLegs(); } }, t("Limpar pernas", "Clear legs")) : null,
          !legs.length ? el("span", { class: "muted" }, t("Clique numa opção da cadeia para montar uma estratégia.", "Click an option in the chain to build a strategy.")) : null),
        legs.length ? el("div", { class: "opt-legs-wrap" }, el("table", { class: "grid lined opt-legs" },
          el("thead", {}, el("tr", {}, [t("Lado", "Side"), t("Qtd", "Qty"), t("Tipo", "Type"), t("Série", "Series"), "Strike",
            t("Venc.", "Exp."), t("Prêmio", "Premium"), "IV %", ""].map((h) => el("th", { class: h === "Strike" ? "n" : "" }, h)))),
          el("tbody", {}, rows))) : null);
      updatePayoff();
    }

    let payoffSeq = 0;
    async function updatePayoff() {
      const seq = ++payoffSeq;
      if (!legs.length || !chain?.spot) return payoffBox.replaceChildren();
      try {
        const st = await api(`/api/opt-strategy?${qs({
          legs: JSON.stringify(legs.map((g) => ({ kind: g.kind, qty: g.qty, premium: g.premium, strike: g.strike, expiry: g.expiry, iv: g.iv }))),
          spot: chain.spot, r: chain.rate.annual, settle: chain.settle })}`, { signal: v.signal });
        if (seq === payoffSeq) renderPayoff(st);
      } catch (e) {
        if ((e as Error)?.name !== "AbortError") payoffBox.replaceChildren(el("div", { class: "err" }, (e as Error).message));
      }
    }

    function renderPayoff(st: any) {
      const money = (x: number | null, unb: boolean) => (unb ? t("ilimitado", "unlimited") : x == null ? "—" : `R$ ${num(x, 2)}`);
      const assumed = st.legs.filter((g: any) => g.iv_assumed).length;
      payoffBox.replaceChildren(
        el("div", { class: "cols opt-res" },
          payoffChart(st),
          el("dl", { class: "kv" },
            el("dt", {}, st.net_premium >= 0 ? t("Débito líquido", "Net debit") : t("Crédito líquido", "Net credit")),
            el("dd", {}, `R$ ${num(Math.abs(st.net_premium), 2)}`),
            el("dt", {}, t("Lucro máx. (no venc.)", "Max profit (at exp.)")), el("dd", { class: "up" }, money(st.max_profit, st.unbounded_profit)),
            el("dt", {}, t("Perda máx. (no venc.)", "Max loss (at exp.)")), el("dd", { class: "down" }, money(st.max_loss, st.unbounded_loss)),
            el("dt", {}, "Breakeven"), el("dd", {}, st.breakevens.length ? st.breakevens.map((b: number) => num(b, 2)).join(" · ") : "—"),
            el("dt", {}, t("Horizonte", "Horizon")), el("dd", {}, `${date(st.horizon)} (${t("1º vencimento", "first expiry")})`),
            el("dt", {}, "Δ"), el("dd", { class: signClass(st.greeks.delta) }, num(st.greeks.delta, 2)),
            el("dt", {}, "Γ"), el("dd", {}, num(st.greeks.gamma, 4)),
            el("dt", {}, "Vega (1 p.p.)"), el("dd", {}, `R$ ${num(st.greeks.vega_pp, 2)}`),
            el("dt", {}, "Θ / DU"), el("dd", { class: signClass(st.greeks.theta_du) }, `R$ ${num(st.greeks.theta_du, 2)}`),
            assumed ? el("dt", {}, t("IV assumida", "Assumed IV")) : null,
            assumed ? el("dd", { class: "muted" }, `${assumed} ${t("perna(s) a", "leg(s) at")} ${pct(st.sigma_default, 0)}`) : null)),
        el("div", { class: "note" }, t(
          "Linha cheia: P&L no primeiro vencimento (pernas mais longas a BS). Tracejada: P&L hoje (BS, IV de cada perna). Valores em R$ pela quantidade de unidades; sem custos, margem ou exercício antecipado.",
          "Solid: P&L at the first expiry (longer legs at BS). Dashed: P&L today (BS, each leg's IV). R$ for the unit quantity; no costs, margin or early exercise.")));
    }

    // ---------------------------------------------------------------- history
    async function showHistory(g: Leg) {
      histBox.replaceChildren(el("div", { class: "sect" }, `${t("Histórico", "History")} ${g.symbol}`), el("div", { class: "skeleton" }, el("div"), el("div")));
      try {
        const h = await api(`/api/opt/${g.symbol}/history?${qs({ positions: 1, expiry: g.expiry, strike: g.strike, r: rIn.value || undefined })}`, { signal: v.signal });
        const bars = h.bars as any[];
        const cols: Col<any>[] = [
          { key: "date", label: t("Data", "Date"), fmt: date },
          { key: "close", label: t("Fech.", "Close"), num: true, fmt: (x) => num(x, 2) },
          { key: "bid", label: "Bid", num: true, fmt: (x) => (x == null ? null : num(x, 2)) },
          { key: "ask", label: "Ask", num: true, fmt: (x) => (x == null ? null : num(x, 2)) },
          { key: "volume", label: "Vol", num: true, fmt: (x) => (x == null ? null : num(x, 0)) },
          { key: "underlying_price", label: t("Ativo", "Spot"), num: true, fmt: (x) => (x == null ? null : num(x, 2)) },
          { key: "du", label: "DU", num: true },
          { key: "iv", label: "IV", num: true, fmt: (x) => (x == null ? null : pct(x, 1)), title: (r) => reasonText(r.iv_reason) || undefined },
          { key: "iv_brapi", label: t("IV brapi", "brapi IV"), num: true, fmt: (x) => (x == null ? null : pct(x, 1)),
            headTitle: t("Conferência: dias corridos/365, binomial nas americanas", "Cross-check: calendar days/365, binomial for American") },
        ];
        const ivs = bars.map((b) => b.iv as number | null);
        histBox.replaceChildren(
          el("div", { class: "sect" }, `${t("Histórico", "History")} ${h.symbol} · ${date(h.expiry)}`),
          el("div", { class: "chips opt-legs-bar" },
            el("span", { class: "covchip" }, `${bars.length} ${t("pregões com negócio", "sessions with trades")}${h.first_bar ? ` ${t("desde", "since")} ${date(h.first_bar)}` : ""}`),
            el("span", { class: "covchip" }, t("Prêmio", "Premium"), " ", sparkline(bars.map((b) => b.close), 90, 14)),
            el("span", { class: "covchip" }, "IV ", sparkline(ivs, 90, 14, "var(--series-2)")),
            h.captures?.length ? el("span", { class: "covchip" }, `${h.captures.length} ${t("capturas locais", "local captures")}`) : null,
            h.inferred?.length ? el("span", { class: "covchip" }, `${t("inferido", "inferred")}: ${h.inferred.join(", ")}`) : null,
            ...(h.errors ?? []).map((e: string) => el("span", { class: "covchip down" }, e))),
          table(bars.slice().reverse(), cols, { sortable: true }));
        if (h.positions?.length) {
          histBox.append(el("div", { class: "sect" }, `OI · ${h.positions_source}`),
            table(h.positions, [{ key: "reportDate", label: t("Data da apuração", "Report date") },
              { key: "openInterest", label: "OI", fmt: (x) => num(x, 0) },
              { key: "openInterestChange", label: "Δ OI", fmt: (x) => num(x, 0) }], { sortable: true }));
        }
      } catch (e) {
        if ((e as Error)?.name !== "AbortError") histBox.replaceChildren(el("div", { class: "err" }, (e as Error).message));
      }
    }

    await load();
  },
});

// ------------------------------------------------------------------ payoff chart (inline SVG)
const NS = "http://www.w3.org/2000/svg";
function svg<K extends keyof SVGElementTagNameMap>(tag: K, attrs: Record<string, string | number>, text?: string): SVGElementTagNameMap[K] {
  const e = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, String(v));
  if (text !== undefined) e.textContent = text;
  return e;
}

function payoffChart(st: any): SVGSVGElement {
  const W = 640, H = 230, L = 52, R = 10, T = 10, B = 22;
  const xs: number[] = st.grid, ye: number[] = st.pnl_expiry, yt: number[] = st.pnl_today;
  const x0 = xs[0], x1 = xs[xs.length - 1];
  let y0 = Math.min(0, ...ye, ...yt), y1 = Math.max(0, ...ye, ...yt);
  if (y1 - y0 < 1e-9) { y0 -= 1; y1 += 1; }
  const pad = (y1 - y0) * 0.06;
  y0 -= pad; y1 += pad;
  const px = (x: number) => L + ((x - x0) / (x1 - x0)) * (W - L - R);
  const py = (y: number) => T + (1 - (y - y0) / (y1 - y0)) * (H - T - B);
  const path = (ys: number[]) => ys.map((y, i) => `${i ? "L" : "M"}${px(xs[i]).toFixed(1)},${py(y).toFixed(1)}`).join("");
  const root = svg("svg", { class: "opt-payoff", viewBox: `0 0 ${W} ${H}`, preserveAspectRatio: "none", role: "img",
                            "aria-label": t("Gráfico de P&L da estratégia", "Strategy P&L chart") });
  const font = { "font-size": 10, fill: "var(--chart-axis)" };
  for (let i = 0; i <= 4; i++) {  // horizontal grid + P&L labels
    const y = y0 + ((y1 - y0) * i) / 4;
    root.append(svg("line", { x1: L, x2: W - R, y1: py(y), y2: py(y), stroke: "var(--chart-grid)", "stroke-width": 1 }),
                svg("text", { x: L - 4, y: py(y) + 3, "text-anchor": "end", ...font }, num(y, 0)));
  }
  for (let i = 0; i <= 4; i++) {  // underlying price labels
    const x = x0 + ((x1 - x0) * i) / 4;
    root.append(svg("text", { x: px(x), y: H - 6, "text-anchor": "middle", ...font }, num(x, 2)));
  }
  root.append(
    svg("line", { x1: L, x2: W - R, y1: py(0), y2: py(0), stroke: "var(--chart-axis)", "stroke-width": 1 }),
    svg("line", { x1: px(st.spot), x2: px(st.spot), y1: T, y2: H - B, stroke: "var(--warn)", "stroke-dasharray": "2 3" }),
    svg("path", { d: path(yt), fill: "none", stroke: "var(--text-secondary)", "stroke-width": 1.2, "stroke-dasharray": "5 3" }),
    svg("path", { d: path(ye), fill: "none", stroke: "var(--chart-accent)", "stroke-width": 1.8 }));
  for (const b of st.breakevens as number[]) {
    if (b >= x0 && b <= x1) root.append(svg("circle", { cx: px(b), cy: py(0), r: 3, fill: "var(--chart-accent)" }));
  }
  // Hover readout: nearest grid point.
  const cursor = svg("line", { x1: 0, x2: 0, y1: T, y2: H - B, stroke: "var(--text-muted)", visibility: "hidden" });
  const label = svg("text", { x: L + 6, y: T + 10, ...font, fill: "var(--text-primary)" }, "");
  root.append(cursor, label);
  root.addEventListener("mousemove", (e: MouseEvent) => {
    const box = root.getBoundingClientRect();
    const sx = ((e.clientX - box.left) / box.width) * W;
    const x = x0 + ((sx - L) / (W - L - R)) * (x1 - x0);
    let i = 0;
    for (let k = 1; k < xs.length; k++) if (Math.abs(xs[k] - x) < Math.abs(xs[i] - x)) i = k;
    cursor.setAttribute("x1", String(px(xs[i])));
    cursor.setAttribute("x2", String(px(xs[i])));
    cursor.setAttribute("visibility", "visible");
    label.textContent = `S ${num(xs[i], 2)} · ${t("venc.", "exp.")} ${num(ye[i], 2)} · ${t("hoje", "today")} ${num(yt[i], 2)}`;
  });
  root.addEventListener("mouseleave", () => { cursor.setAttribute("visibility", "hidden"); label.textContent = ""; });
  return root;
}

// ------------------------------------------------------------------ export
function chainExport(d: Chain) {
  const flat = d.rows.map((r) => ({
    strike: r.strike,
    call_symbol: r.call?.symbol, call_bid: r.call?.bid, call_ask: r.call?.ask, call_prem: r.call?.price_used,
    call_basis: r.call?.price_basis, call_iv: r.call?.iv, call_delta: r.call?.delta, call_oi: r.call?.open_interest,
    put_symbol: r.put?.symbol, put_bid: r.put?.bid, put_ask: r.put?.ask, put_prem: r.put?.price_used,
    put_basis: r.put?.price_basis, put_iv: r.put?.iv, put_delta: r.put?.delta, put_oi: r.put?.open_interest,
  }));
  const cols: Col<any>[] = Object.keys(flat[0] ?? { strike: 0 }).map((k) => ({ key: k, label: k }));
  return tableExport(`${d.underlying}_opcoes_${d.expiry}`, flat, cols);
}
