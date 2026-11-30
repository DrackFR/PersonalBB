import { api, qs } from "../api";
import { register } from "../command";
import { num, pct, t } from "../format";
import type { View } from "../types";
import { el, fill, loading, showError, table, type Col } from "../ui";

interface Series {
  symbol: string;
  expirationDate?: string;
  optionType?: string;
  side?: string;
  strike?: number;
  close?: number;
  impliedVolatility?: number;
  delta?: number;
  gamma?: number;
  theta?: number;
  vega?: number;
  openInterest?: number;
  openInterestChange?: number;
  openInterestDate?: string;
  reportDate?: string;
}
interface Envelope {
  source: string;
  error?: string;
}
interface Portfolio extends Envelope {
  options: Series[];
  futures: { symbol: string; expiry: string; close: number | null }[];
  expirations: { underlying: string; expirations: string[] }[];
  errors: { underlying?: string; error: string }[];
  unresolved: string[];
}
const cols: Col<Series>[] = [
  { key: "symbol", label: "Série" },
  { key: "expirationDate", label: "Vencimento" },
  { key: "side", label: "Tipo", fmt: (_x, r) => r.side ?? r.optionType ?? "—" },
  { key: "strike", label: "Strike", fmt: (x) => num(x) },
  { key: "close", label: "Fechamento", fmt: (x) => num(x) },
  { key: "impliedVolatility", label: "IV", fmt: (x) => pct(x) },
  { key: "delta", label: "Delta", fmt: (x) => num(x, 4) },
  { key: "gamma", label: "Gamma", fmt: (x) => num(x, 4) },
  { key: "theta", label: "Theta", fmt: (x) => num(x, 4) },
  { key: "vega", label: "Vega", fmt: (x) => num(x, 4) },
  { key: "openInterest", label: "OI", fmt: (x) => num(x, 0) },
  { key: "openInterestChange", label: "Δ OI", fmt: (x) => num(x, 0) },
  { key: "openInterestDate", label: "Data do OI" },
];

async function renderDerivativesPortfolio(v: View, active: () => boolean) {
  loading(v, t("Carteira", "Portfolio"));
  try {
    const d = await api<Portfolio>("/api/derivatives/portfolio?scope=portfolio", { signal: v.signal, timeoutMs: 180_000 });
    if (!active() || v.signal.aborted) return;
    fill(v.body,
      el("div", { class: "sect" }, t("Opções em carteira", "Held options")),
      table(d.options, cols, { sortable: true }),
      el("div", { class: "sect" }, t("Futuros em carteira", "Held futures")),
      table(d.futures, [{ key: "symbol", label: "Contrato" }, { key: "expiry", label: "Vencimento" },
        { key: "close", label: "Fechamento", fmt: (x) => num(x) }]),
      el("div", { class: "sect" }, t("Próximos vencimentos", "Upcoming expiries")),
      ...d.expirations.map((r) => el("div", { class: "note" }, [r.underlying, ...r.expirations].join(" · "))),
      d.unresolved.length ? el("div", { class: "note" }, `Séries sem correspondência: ${d.unresolved.join(", ")}`) : null,
      ...d.errors.map((r) => el("div", { class: "note" }, [r.underlying, r.error].filter(Boolean).join(" · "))));
    v.status({ source: d.source });
  } catch (error) {
    if (active() && !v.signal.aborted) showError(v, error);
  }
}

export function portfolioToggle(v: View, restore: () => void) {
  let active = false;
  const button = el("button", { class: "btn", "aria-pressed": "false", onclick: () => {
    active = !active;
    button.setAttribute("aria-pressed", String(active));
    if (active) {
      void renderDerivativesPortfolio(v, () => active);
    } else {
      restore();
    }
  } }, t("Carteira", "Portfolio"));
  return button;
}

function keyed(rows: Series[] = []) {
  return new Map(rows.map((row) => [`${row.symbol}|${row.strike}`, row]));
}

function present<T extends object>(row: T | undefined): Partial<T> {
  return Object.fromEntries(Object.entries(row ?? {}).filter(([, value]) => value != null)) as Partial<T>;
}

async function showPositions(v: View, box: HTMLElement, symbol: string) {
  fill(box, el("div", { class: "note" }, `OI · ${symbol}`));
  try {
    const args = qs({ symbol, sortOrder: "desc" });
    const d = await api<Envelope & { option?: { positions: Series[] } }>(
      `/api/fut-options/positions/history?${args}`, { signal: v.signal });
    fill(box, el("div", { class: "sect" }, `OI · ${symbol} · ${d.source}`),
      table(d.option?.positions ?? [], [{ key: "reportDate", label: "Data da apuração" },
        { key: "openInterest", label: "OI" }, { key: "openInterestChange", label: "Δ OI" }], { sortable: true }),
      d.error ? el("div", { class: "note" }, d.error) : null);
  } catch (error) {
    fill(box, el("div", { class: "note" }, String(error)));
  }
}

register({
  name: "FUTOPT",
  title: ["Opções sobre futuros B3", "B3 futures options"],
  usage: "FUTOPT <DI1|DOL|IND>",
  examples: ["FUTOPT DI1", "FUTOPT DOL", "FUTOPT IND"],
  help: ["Cadeia, gregas, volatilidade implícita e contratos em aberto das opções sobre futuros B3.",
    "Chain, Greeks, implied volatility and open interest for B3 futures options."],
  async render(v) {
    const root = v.ctx.tails[0] || "DI1";
    const expiry = el("select", { "aria-label": "Vencimento" }) as HTMLSelectElement;
    let revision = 0;
    const chain = async () => {
      const current = ++revision;
      const selected = expiry.value;
      if (!selected) return;
      loading(v, "brapi");
      try {
        const query = qs({ underlying: root, expirationDate: selected });
        const base = "/api/fut-options";
        const d = await api<Envelope & { series: Series[]; date?: string }>(`${base}/chain?${query}`, { signal: v.signal });
        const dated = qs({ underlying: root, expirationDate: selected, date: d.date });
        const [a, p] = await Promise.allSettled([
          api<Envelope & { analytics: Series[] }>(`${base}/analytics?${dated}`, { signal: v.signal }),
          api<Envelope & { positions: Series[] }>(`${base}/positions?${dated}`, { signal: v.signal }),
        ]);
        if (current !== revision) return;
        const analytics = keyed(a.status === "fulfilled" ? a.value.analytics : []);
        const positions = keyed(p.status === "fulfilled" ? p.value.positions : []);
        const rows = d.series.map((row) => {
          const key = `${row.symbol}|${row.strike}`;
          return { ...row, ...present(analytics.get(key)), ...present(positions.get(key)) };
        });
        const history = el("div");
        fill(v.body, table(rows, cols, { sortable: true, onRow: (row) => void showPositions(v, history, row.symbol) }), history,
          ...[d.error, ...[a, p].map((r) => r.status === "fulfilled" ? r.value.error : String(r.reason))]
            .filter(Boolean).map((msg) => el("div", { class: "note" }, msg)));
        v.status({ source: d.source, event: d.date });
      } catch (error) {
        if (current === revision) showError(v, error);
      }
    };
    expiry.addEventListener("change", () => void chain());
    v.tool.replaceChildren(...["DI1", "DOL", "IND"].map((name) =>
      el("button", { class: "btn", onclick: () => v.retail([name]) }, name)),
      expiry, portfolioToggle(v, () => void chain()));
    try {
      const data = await api<Envelope & { expirations: string[] }>(
        `/api/fut-options/expirations?${qs({ underlying: root })}`, { signal: v.signal });
      expiry.replaceChildren(...data.expirations.sort().map((d) => el("option", { value: d }, d)));
      if (expiry.value) await chain();
      else fill(v.body, el("div", { class: "note" }, "Sem vencimentos disponíveis."));
    } catch (error) {
      showError(v, error);
    }
  },
});
