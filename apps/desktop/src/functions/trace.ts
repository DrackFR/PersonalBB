import { api, qs } from "../api";
import { register } from "../command";
import { date, num, t } from "../format";
import { el, loading, showError, sourceBadge, table, type Col } from "../ui";
import { withBar } from "./actbar";
import { seg } from "./macrokit";
import { datedSource, noRows } from "./ratescredit";

const finra = "https://www.finra.org/finra-data/fixed-income";
const groups = [["monthly", "Volume mensal", "Monthly volume"], ["corporate", "Corporativos", "Corporate"],
  ["agency", "Agências", "Agency"], ["144a", "144A", "144A"], ["treasury", "Treasuries", "Treasuries"]] as const;
type Group = typeof groups[number][0];
interface Row { date: string; [key: string]: number | string | null }
interface Data {
  rows: Row[]; source: string; asof: string | null; url: string; status?: string; ingested_at?: string; stale?: boolean;
}
const disclaimer = () => t("Dados FINRA para uso pessoal não comercial. Redistribuição vedada.",
  "FINRA data for personal, non-commercial use. No redistribution.");

function columns(group: Group): Col<Row>[] {
  const n = (key: string, label: string, digits = 0): Col<Row> => ({ key, label, num: true, fmt: (x) => x == null ? "\u2014" : num(x, digits) });
  const base: Col<Row>[] = [{ key: "date", label: t("Data-base", "As of"), fmt: (d) => date(d) },
    { key: "category", label: t("Categoria", "Category") }];
  if (group === "monthly") return [...base,
    n("trades", t("Negócios", "Trades")), n("par_mn", t("Valor de face (US$ mi)", "Par value (USD mn)"), 1),
    n("avg_trades", t("Negócios/dia", "Trades/day"), 1),
    n("avg_par_mn", t("Valor de face/dia (US$ mi)", "Daily par value (USD mn)"), 1)];
  if (group === "treasury") return [...base,
    { key: "maturity", label: t("Prazo", "Maturity") }, { key: "benchmark", label: "Benchmark" },
    n("dealer_bn", t("Dealer–cliente (US$ bi)", "Dealer–customer (USD bn)"), 1),
    n("interdealer_bn", t("ATS/entre dealers (US$ bi)", "ATS/interdealer (USD bn)"), 1),
    n("dealer_count", t("Negócios dealer–cliente", "Dealer–customer trades")),
    n("interdealer_count", t("Negócios ATS/entre dealers", "ATS/interdealer trades")), n("vwap", "VWAP", 3)];
  return [...base, n("volume_mn", t("Volume (US$ mi)", "Volume (USD mn)"), 1),
    n("securities", t("Títulos negociados", "Securities traded")), n("advances", t("Altas", "Advances")),
    n("declines", t("Baixas", "Declines")), n("unchanged", t("Estáveis", "Unchanged")),
    n("high", t("Máximas 52s", "52w highs")), n("low", t("Mínimas 52s", "52w lows"))];
}

register({
  name: "TRACE",
  title: ["FINRA TRACE · mercado de títulos", "FINRA TRACE · Bond Market"],
  usage: "TRACE [MONTHLY [YYYY-MM]|CORPORATE|AGENCY|144A|TREASURY]",
  tails: ["MONTHLY", "CORPORATE", "AGENCY", "144A", "TREASURY"],
  help: [
    "Volumes mensais públicos de crédito. Amplitude diária de títulos corporativos, agências, 144A e volumes de Treasuries pelo Query API, com credenciais FINRA em SOURCES. O site FINRA oferece o ranking e a busca por título sob seu acordo de uso.",
    "Public monthly credit volumes. Daily breadth for corporates, agencies and 144A and Treasury volumes via the Query API with FINRA credentials in SOURCES. FINRA's website offers the ranking and security lookup under its user agreement.",
  ],
  async render(v) {
    const group = groups.find(([id]) => id.toUpperCase() === v.ctx.tails[0])?.[0] ?? "monthly";
    const month = v.ctx.tails.find((tail) => /^\d{4}-\d{2}$/.test(tail));
    v.tool.replaceChildren(withBar(v, { title: "FINRA TRACE", cmds: [["SOURCES", t("Fontes", "Sources")]] },
      el("div", { class: "toolbar" }, seg(groups.map(([id, pt, en]) =>
        ({ label: t(pt, en), on: id === group, run: () => v.run(`TRACE ${id.toUpperCase()}`) }))))));
    const links = el("div", { class: "ratescredit-links" },
      el("a", { href: `${finra}/market-corp`, target: "_blank", rel: "noreferrer" }, t("Mais negociados · FINRA", "Most active · FINRA")),
      el("a", { href: finra, target: "_blank", rel: "noreferrer" }, t("Buscar por título ou CUSIP · FINRA", "Security or CUSIP lookup · FINRA")),
      el("a", { href: `${finra}/user-agreement`, target: "_blank", rel: "noreferrer" }, t("Acordo de uso FINRA", "FINRA user agreement")));
    loading(v, "FINRA TRACE");
    try {
      const d: Data = await api(`/api/trace?${qs({ group, month })}`, { signal: v.signal, timeoutMs: 60_000 });
      const missing = d.status?.startsWith("sem chave");
      const message = missing ? el("div", { class: "empty" },
        `${d.status === "sem chave de teste" ? t("Sem chave de teste", "No test key") : t("Sem chave", "No key")}. `,
        t("Cadastre o identificador e o segredo do cliente FINRA em SOURCES.", "Add your FINRA client ID and secret in SOURCES."))
        : noRows();
      v.body.replaceChildren(datedSource(d.source, d.asof, d.url), links,
        el("div", { class: "ratescredit-note" }, disclaimer()),
        d.rows.length ? el("div", { class: "ratescredit-grid" }, table(d.rows, columns(group), { kit: false, sortable: true })) : message);
      v.status({ source: d.source, event: d.asof ?? undefined, ingested: d.ingested_at, base: disclaimer(),
        ...sourceBadge(d.source, d.ingested_at, 720, d.stale) });
    } catch (e) {
      showError(v, e);
      if (!v.signal.aborted) v.body.append(links);
    }
  },
});
