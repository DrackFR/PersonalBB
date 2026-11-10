// PORT (positions/performance) and LEDGER (append-only manual ledger).
import { apiContract, post } from "../api";
import { register } from "../command";
import { date, num, pct, signClass, t } from "../format";
import { el, loading, showError, table, tableExport, toast, type Col } from "../ui";

register({
  name: "PORT",
  title: ["Carteira", "Portfolio"],
  usage: "PORT",
  help: [
    "Posições reconstruídas a partir do LEDGER: quantidade, preço médio ponderado (visão fiscal, IN RFB 1585 art. 58), resultado realizado, proventos, último preço disponível (com fonte e data) e MWR (XIRR). Sem preço = fora do valor de mercado.",
    "Positions rebuilt from the LEDGER: quantity, weighted average cost (Brazilian tax view), realised P&L, income, last available price (with source and date) and MWR (XIRR). No price = excluded from market value.",
  ],
  async render(v) {
    loading(v, "ledger");
    try {
      const d: any = await apiContract("ledger.v1", "/api/ledger", { signal: v.signal });
      const cols: Col<any>[] = [
        { key: "account", label: t("Conta", "Account") },
        { key: "ticker", label: "Ticker", fmt: (x) => el("a", { href: "#", onclick: (e: Event) => { e.preventDefault(); v.run(`${x} DESC`); } }, x) , raw: (r) => r.ticker },
        { key: "qty", label: t("Qtde", "Qty"), num: true, fmt: (x) => num(x, 0) },
        { key: "avg", label: t("PM", "Avg cost"), num: true, fmt: (x) => num(x, 4) },
        { key: "cost", label: t("Custo", "Cost"), num: true, fmt: (x) => num(x) },
        { key: "last", label: t("Último", "Last"), num: true, fmt: (x) => num(x), title: (r) => r.price_source ? `${r.price_source} · ${r.last_date}` : undefined },
        { key: "mv", label: t("Valor merc.", "Mkt value"), num: true, fmt: (x) => num(x) },
        { key: "unrealized", label: t("Não realiz.", "Unrealised"), num: true, fmt: (x) => num(x), cls: (x) => signClass(x) },
        { key: "realized", label: t("Realizado", "Realised"), num: true, fmt: (x) => num(x), cls: (x) => signClass(x) },
        { key: "income", label: t("Proventos", "Income"), num: true, fmt: (x) => num(x) },
      ];
      // Time-weighted return comes from PERF (daily valuation); filled in when it arrives.
      const perfCell = el("dd", {}, el("a", { href: "#", onclick: (e: Event) => { e.preventDefault(); v.run("PERF"); } }, t("calculando… · PERF »", "computing… · PERF »")));
      apiContract("perf.v1", "/api/perf?period=ALL", { signal: v.signal }).then((p: any) => {
        if (p.empty || !p.metrics) return;
        const m = p.metrics;
        perfCell.firstElementChild!.textContent = `${pct(m.twr, 2)} · ${m.pct_cdi != null ? `${num(m.pct_cdi * 100, 0)}% ${t("do CDI", "of CDI")}` : "CDI —"} · PERF »`;
        perfCell.className = signClass(m.twr);
      }).catch(() => { perfCell.firstElementChild!.textContent = "PERF »"; });
      const open = d.positions.filter((p: any) => Math.abs(p.qty) > 1e-9 || p.realized || p.income);
      v.body.replaceChildren(
        el("dl", { class: "kv" },
          // BRL total at PTAX (C08); with several currencies the local sums follow; no rate = "—" with the reason.
          el("dt", {}, t("Valor de mercado", "Market value")), el("dd", { title: d.market_value_reason ?? "" },
            d.market_value != null ? `R$ ${num(d.market_value)}` : "—",
            Object.keys(d.market_value_by_currency ?? {}).length > 1
              ? el("span", { class: "muted" }, ` (${Object.entries(d.market_value_by_currency as Record<string, number>)
                  .map(([c, x]) => `${c} ${num(x)}`).join(" · ")})`) : "",
            // the PTAX rate(s) used for the BRL total (fx block), so the conversion is visible
            Object.keys(d.fx ?? {}).length
              ? el("span", { class: "muted" }, ` · ${Object.entries(d.fx as Record<string, { rate: number; date: string }>)
                  .map(([c, f]) => `${c} ${num(f.rate, 4)} ${t("em", "on")} ${String(f.date).split("-").reverse().join("/")}`)
                  .join(" · ")} (PTAX)`) : ""),
          el("dt", {}, t("Proventos recebidos", "Income received")), el("dd", { title: d.income_reason ?? "" },
            d.income != null ? `R$ ${num(d.income)}` : "—",
            d.income == null && d.income_reason ? el("span", { class: "muted" }, ` (${d.income_reason})`) : ""),
          el("dt", {}, "MWR (XIRR)"), el("dd", { class: signClass(d.mwr), title: d.mwr_reason ?? "" },
            d.mwr != null ? pct(d.mwr, 2) + t(" a.a.", " p.a.") : "—",
            d.mwr == null && d.mwr_reason ? el("span", { class: "muted" }, ` (${d.mwr_reason})`) : ""),
          el("dt", {}, t("TWR desde o início", "TWR since inception")), perfCell,
          el("dt", {}, t("Base de custo", "Cost basis")), el("dd", { class: "muted" }, d.basis),
          ...d.cash.flatMap((c: any) => [el("dt", {}, `${t("Caixa", "Cash")} ${c.account} ${c.currency}`), el("dd", { class: signClass(c.balance) }, num(c.balance))])),
        open.length ? table(open, cols, { sortable: true })
          : el("div", { class: "empty" }, t("Sem posições — registre operações em LEDGER", "No positions — record trades in LEDGER"),
              el("div", { class: "ex" }, el("button", { class: "chip", onclick: () => v.run("LEDGER") }, "LEDGER"))),
        el("div", { class: "note" }, d.note,
          d.metadata?.portfolio?.missing_prices?.length
            ? ` ${t("Sem preço (fora do valor de mercado)", "No price (left out of the market value)")}: ${d.metadata.portfolio.missing_prices.join(", ")}.` : "",
          d.market_value == null && d.market_value_reason
            ? ` ${t("Sem cotação PTAX para converter o valor de mercado para R$.", "No PTAX rate to convert the market value to BRL.")}` : "",
          d.metadata?.stale ? ` ${t("Há preços desatualizados.", "Some prices are stale.")}` : ""));
      v.setExport(() => tableExport("carteira", open, cols), { manifests: [d.manifest] });  // the ledger answer only
      v.status({ source: "ledger manual", base: "BRL", badge: "manual", badgeText: "Manual" });
    } catch (e) {
      showError(v, e);
    }
  },
});

register({
  name: "LEDGER",
  title: ["Livro de operações", "Transaction ledger"],
  usage: "LEDGER",
  help: [
    "Livro manual somente-acréscimo: compras, vendas, dividendos, JCP, taxas, aportes, retiradas e desdobramentos. Correções são feitas por ESTORNO (linha REVERSAL) + novo lançamento; nada é apagado.",
    "Append-only manual ledger: buys, sells, dividends, JCP, fees, deposits, withdrawals and splits. Corrections are a REVERSAL line plus a new entry; nothing is deleted.",
  ],
  async render(v) {
    const kind = el("select", {}, ["BUY", "SELL", "DIVIDEND", "JCP", "FEE", "DEPOSIT", "WITHDRAW", "SPLIT"].map((k) => el("option", { value: k }, k))) as HTMLSelectElement;
    const f = {
      trade_date: el("input", { type: "date", value: new Date().toISOString().slice(0, 10) }) as HTMLInputElement,
      account: el("input", { value: "PRINCIPAL", style: { width: "110px" } }) as HTMLInputElement,
      ticker: el("input", { placeholder: "PETR4", style: { width: "80px", textTransform: "uppercase" } }) as HTMLInputElement,
      qty: el("input", { type: "number", step: "any", style: { width: "90px" } }) as HTMLInputElement,
      price: el("input", { type: "number", step: "any", style: { width: "90px" }, title: t("SPLIT: razão (ex.: 2)", "SPLIT: ratio (e.g. 2)") }) as HTMLInputElement,
      amount: el("input", { type: "number", step: "any", style: { width: "100px" }, title: t("Valor para proventos/taxas/aportes", "Amount for income/fees/deposits") }) as HTMLInputElement,
      note: el("input", { style: { width: "160px" } }) as HTMLInputElement,
    };
    const add = async () => {
      try {
        await post("/api/ledger", { kind: kind.value, trade_date: f.trade_date.value, account: f.account.value, ticker: f.ticker.value,
                                    qty: f.qty.value, price: f.price.value, amount: f.amount.value, note: f.note.value });
        toast(t("Lançamento registrado", "Entry recorded"));
        v.retail(v.ctx.tails);
      } catch (e) {
        toast(String((e as Error).message));
      }
    };
    const form = el("div", { class: "form" },
      el("label", {}, t("Tipo", "Kind"), kind), el("label", {}, t("Data", "Date"), f.trade_date), el("label", {}, t("Conta", "Account"), f.account),
      el("label", {}, "Ticker", f.ticker), el("label", {}, t("Qtde", "Qty"), f.qty), el("label", {}, t("Preço", "Price"), f.price),
      el("label", {}, t("Valor", "Amount"), f.amount), el("label", {}, t("Nota", "Note"), f.note),
      el("button", { class: "btn primary", onclick: add }, t("Lançar", "Add")));
    form.addEventListener("keydown", (e) => e.key === "Enter" && add());
    const list = el("div");
    v.body.replaceChildren(form, list);
    try {
      const d: any = await apiContract("ledger.v1", "/api/ledger", { signal: v.signal });
      const reversed = new Set(d.entries.filter((e: any) => e.reverses_id).map((e: any) => e.reverses_id));
      const cols: Col<any>[] = [
        { key: "id", label: "#", num: true },
        { key: "trade_date", label: t("Data", "Date"), fmt: date },
        { key: "account", label: t("Conta", "Account") },
        { key: "kind", label: t("Tipo", "Kind") },
        { key: "ticker", label: "Ticker" },
        { key: "qty", label: t("Qtde", "Qty"), num: true, fmt: (x) => (x ? num(x, 0) : "") },
        { key: "price", label: t("Preço", "Price"), num: true, fmt: (x) => (x ? num(x, 4) : "") },
        { key: "amount", label: t("Caixa", "Cash"), num: true, fmt: (x) => num(x), cls: (x) => signClass(x) },
        { key: "note", label: t("Nota", "Note") },
        { key: "act", label: "", fmt: (_, r) => r.kind === "REVERSAL" ? t(`estorna #${r.reverses_id}`, `reverses #${r.reverses_id}`)
            : reversed.has(r.id) ? t("estornado", "reversed")
            : el("button", { class: "chip", onclick: async () => {
                if (!confirm(t(`Estornar lançamento #${r.id}?`, `Reverse entry #${r.id}?`))) return;
                try { await post(`/api/ledger/${r.id}/reverse`, {}); v.retail(v.ctx.tails); } catch (e) { toast(String((e as Error).message)); }
              } }, t("estornar", "reverse")) },
      ];
      list.replaceChildren(d.entries.length ? table(d.entries.slice().reverse(), cols)
        : el("div", { class: "empty" }, t("Nenhum lançamento ainda", "No entries yet")));
      v.setExport(() => tableExport("ledger", d.entries, cols.slice(0, -1)), { manifests: [d.manifest] });
      v.status({ source: "ledger manual (append-only)", badge: "manual", badgeText: "Manual" });
    } catch (e) {
      showError(v, e);
    }
  },
});
