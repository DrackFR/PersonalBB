import "./posfactor.css";
import { api, qs } from "../api";
import { bilingual, date, num, pct, t } from "../format";
import { isPackMissing, packOf, showPackCard } from "../packs";
import type { View } from "../types";
import { el, fill, loading, showError, table, tableExport, type Col } from "../ui";

interface Inputs { tickers: string; window: string; cov: string; max?: string; min?: string }
interface Optimum {
  empty?: boolean; status: string; weights: Record<string, number>; sectors: Record<string, string>;
  ret: number; net_ret: number; vol: number; sharpe: number | null; tracking_error: number | null;
  turnover: number | null; cost: number | null; outside_weight: number | null; benchmark: string;
  min_weight: number; max_weight: number; bounds: Record<string, [number | null, number | null]>;
  since: string; until: string; n_obs: number; excluded: Record<string, string>;
}

const withPercent = (x?: string) => x ? `${x.replace(/%$/, "")}%` : undefined;

function mappings(raw: string, n: number): [string, string[]][] {
  return raw.split(/[,;\n]+/).map((s) => s.trim()).filter(Boolean).map((item) => {
    const [name, ...values] = item.split(":").map((s) => s.trim());
    if (!name || values.length !== n || values.some((v) => !v)) {
      throw new Error(t(`Formato inválido: ${item}`, `Invalid format: ${item}`));
    }
    return [name, values];
  });
}

export function renderConstrained(v: View, inputs: Inputs) {
  const objective = el("select", { class: "field" },
    el("option", { value: "MEANVAR" }, t("Média–variância", "Mean–variance")),
    el("option", { value: "MINVAR" }, t("Variância mínima", "Minimum variance")),
    el("option", { value: "MAXSHARPE" }, t("Sharpe máximo", "Maximum Sharpe"))) as HTMLSelectElement;
  const field = (placeholder: string) => el("input", { class: "field", placeholder }) as HTMLInputElement;
  const aversion = field("5"), cap = field("30"), caps = field("fin:30,tech:45"), sectors = field("AAPL.US:tech");
  const bounds = field("AAPL.US:0:30"), turnover = field("20"), benchmark = field("BOVA11 / SPY.US");
  const te = field("8"), costs = field("5");
  const wrap = (label: string, value: HTMLElement) => el("label", {}, el("span", { class: "cap" }, label), value);
  const result = el("div");
  const sink = { ...v, body: result };
  const submit = el("button", { type: "submit", class: "btn sm primary" }, t("Otimizar", "Optimize")) as HTMLButtonElement;
  const form = el("form", { class: "posfactor-form", onsubmit: (event: Event) => { event.preventDefault(); void run(); } },
    wrap(t("Objetivo", "Objective"), objective), wrap(t("Aversão ao risco", "Risk aversion"), aversion),
    wrap(t("Teto geral por setor %", "Default sector cap %"), cap), wrap(t("Tetos por setor %", "Sector caps %"), caps),
    wrap(t("Setor por ativo", "Sector by asset"), sectors), wrap(t("Piso e teto por ativo %", "Asset floor and cap %"), bounds),
    wrap(t("Limite de giro %", "Turnover cap %"), turnover), wrap(t("Benchmark", "Benchmark"), benchmark),
    wrap(t("Tracking error anual %", "Annual tracking error %"), te), wrap(t("Custo por valor negociado (bps)", "Cost per traded value (bps)"), costs),
    submit);
  fill(v.body, el("div", { class: "pf-page" }, form,
    el("div", { class: "note" }, t(
      "Carteira comprada e totalmente investida. Giro é metade das compras e vendas em relação ao LEDGER. O custo incide sobre todo o valor negociado.",
      "Long-only, fully invested portfolio. Turnover is half of buys plus sells against LEDGER. The cost applies to all traded value.")), result));

  async function run() {
    submit.disabled = true;
    try {
      const sectorCaps = Object.fromEntries(mappings(caps.value, 1).map(([k, [value]]) => [k, withPercent(value)]));
      const groups = Object.fromEntries(mappings(sectors.value, 1).map(([k, [value]]) => [k, value]));
      const boundsByAsset = Object.fromEntries(mappings(bounds.value, 2).map(([k, values]) => [k, values.map(withPercent)]));
      const params = {
        ...inputs, min: withPercent(inputs.min), max: withPercent(inputs.max),
        objective: objective.value, aversion: aversion.value.trim(), sector_max: withPercent(cap.value.trim()),
        sector_caps: JSON.stringify(sectorCaps), sectors: JSON.stringify(groups), bounds: JSON.stringify(boundsByAsset),
        turnover: withPercent(turnover.value.trim()), benchmark: benchmark.value.trim(),
        tracking_error: withPercent(te.value.trim()), cost_bps: costs.value.trim(),
      };
      loading(sink, t("Retornos totais · CVXPY", "Total returns · CVXPY"));
      const d = await api<Optimum>(`/api/portopt/constrained?${qs(params)}`, { signal: v.signal, timeoutMs: 90_000 });
      if (v.signal.aborted) return;
      if (d.empty) {
        result.replaceChildren(el("div", { class: "empty" }, t("Informe ativos ou registre posições no LEDGER.",
          "Enter tickers or record positions in LEDGER.")));
        return;
      }
      const rows = Object.entries(d.weights).map(([ticker, weight]) => ({
        ticker, weight, sector: d.sectors[ticker], lower: Math.max(d.min_weight, d.bounds[ticker][0] ?? 0),
        upper: Math.min(d.max_weight, d.bounds[ticker][1] ?? 1),
      })).sort((a, b) => b.weight - a.weight);
      const cols: Col<(typeof rows)[number]>[] = [
        { key: "ticker", label: t("Ativo", "Asset") }, { key: "sector", label: t("Setor", "Sector") },
        { key: "weight", label: t("Peso", "Weight"), num: true, fmt: (x) => pct(x, 2) },
        { key: "lower", label: t("Piso", "Floor"), num: true, fmt: (x) => pct(x, 2) },
        { key: "upper", label: t("Teto", "Cap"), num: true, fmt: (x) => pct(x, 2) },
      ];
      const chip = (label: string, value: string) => el("span", { class: "chip" }, `${label} ${value}`);
      const minvar = objective.value === "MINVAR";
      fill(result,
        el("div", { class: "chips" },
          chip(t("Ret. bruto a.a.", "Gross return p.a."), pct(d.ret, 2)),
          chip(t("Ret. líquido", "Net return"), pct(d.net_ret, 2)),
          chip(t("Vol. anual", "Annual vol."), pct(d.vol, 2)), chip("Sharpe", num(d.sharpe, 2)),
          chip(t("Giro", "Turnover"), pct(d.turnover, 2)), chip(t("Custos", "Costs"), pct(d.cost, 2)),
          d.benchmark ? chip(`TE · ${d.benchmark}`, pct(d.tracking_error, 2)) : null,
          d.outside_weight ? chip(t("Peso atual fora", "Current weight outside"), pct(d.outside_weight, 2)) : null),
        d.status === "optimal_inaccurate" ? el("div", { class: "note", role: "status" },
          t("O solver reportou precisão reduzida.", "The solver reported reduced accuracy.")) : null,
        table(rows, cols, { sortable: true }),
        el("div", { class: "note" }, minvar ? t(
          "O objetivo minimiza variância anual mais custo da operação.", "The objective minimizes annual variance plus trading cost.") : t(
          "O custo inicial é deduzido uma vez do retorno anual esperado.", "Upfront cost is deducted once from expected annual return.")),
        ...Object.entries(d.excluded).map(([ticker, error]) => el("div", { class: "note" }, `${ticker} · ${bilingual(error)}`)));
      v.setExport(() => tableExport("portopt_cvx", rows, cols));
      v.status({ source: "CVXPY · CLARABEL · TRA · CDI", event: d.until,
        base: `${date(d.since)} – ${date(d.until)} · ${d.n_obs}d`, badge: "fresh" });
    } catch (e) {
      if (v.signal.aborted) return;
      if (isPackMissing(e)) {
        await showPackCard(sink, packOf(e) ?? "optim", () => { void run(); });
      } else {
        showError({ ...sink, reload: () => { void run(); } }, e);
      }
    } finally {
      submit.disabled = false;
    }
  }
}
