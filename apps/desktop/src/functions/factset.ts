// FH: FactSet financial highlights — annual actuals and broker-majority consensus estimates, in the FA screen's grid.
// Display only (licence): no export, no SNAP, nothing saved; the worker keeps it in memory (factset.py).
import { register } from "../command";
import { big, num, t } from "../format";
import { type MenuItem } from "../menus";
import { head, menuAct, numberKeys, redBar } from "../screen";
import { el, emptyState, loading, showError } from "../ui";
import { fsHighlights, fsNotice, fsSupported, type FsRow } from "./factsetkit";
import "./fin.css";
import "./factset.css";

const DEF_A = 5;
const DEF_E = 3;

// Section headings, inserted before the first of these rows that the layout has (bank and company layouts differ).
const SECTIONS: [keys: string[], pt: string, en: string][] = [
  [["cash_st_inv", "total_assets"], "Balanço", "Balance sheet"],
  [["net_operating_cash_flow"], "Fluxo de caixa", "Cash flow"],
];

function shown(r: FsRow, x: number | null): string {
  if (x == null) return "";
  switch (r.unit) {
    case "money": return num(x / 1e6, 1);
    case "pct": return num(x * 100, 1);
    case "per_share": case "x": return num(x, 2);
    case "days": return num(x, 1);
    default: return big(x, 1);
  }
}

register({
  name: "FH",
  title: ["FactSet: destaques financeiros e consenso", "FactSet: financial highlights & consensus"],
  needsSecurity: true,
  aliases: ["FSET"],
  usage: "<TICKER> FH [N<anos realizados>] [E<anos estimados>]",
  examples: ["PETR4 FH", "BBAS3 FH N10", "AAPL.US FH E3"],
  help: [
    "Destaques financeiros da FactSet (Overview Report Builder, sua licença): receita, lucro bruto, EBITDA, EBIT, lucro líquido e margens, LPA, DPA, caixa, ativos, passivos, PL, FCO, capex, FCL, ROE, liquidez, endividamento, giro e prazos — no leiaute de bancos, margem financeira, PDD, depósitos e Basileia. Colunas anuais do realizado (N, padrão 5, até 15) e do CONSENSO de estimativas (E, padrão 3; maioria dos analistas), padronizadas em GAAP/IFRS pela FactSet, na moeda da empresa. Ações B3 (PETR4) e EUA (AAPL.US). Só exibição: os dados ficam na memória do worker por até 15 min, não são gravados, não entram em exportações, SNAP nem no ASK. Requer FACTSET_USERNAME_SERIAL e FACTSET_API_KEY em SOURCES.",
    "FactSet financial highlights (Overview Report Builder, your licence): revenue, gross income, EBITDA, EBIT, net income and margins, EPS, DPS, cash, assets, liabilities, equity, operating cash flow, capex, FCF, ROE, liquidity, leverage, turnover and days — in the bank layout, net interest income, loan loss provisions, deposits and capital ratios. Annual actual columns (N, default 5, up to 15) and CONSENSUS estimate columns (E, default 3; broker majority), standardised to GAAP/IFRS by FactSet, in the company's currency. B3 (PETR4) and US (AAPL.US) stocks. Display only: the data stays in the worker's memory for up to 15 min, is never stored, and stays out of exports, SNAP and ASK. Needs FACTSET_USERNAME_SERIAL and FACTSET_API_KEY in SOURCES.",
  ],
  async render(v) {
    const sec = v.ctx.security ?? "";
    const tails = v.ctx.tails;
    const nA = Math.min(15, Math.max(0, Number(tails.find((x) => /^N\d{1,2}$/.test(x))?.slice(1) ?? DEF_A)));
    const nE = Math.min(5, Math.max(0, Number(tails.find((x) => /^E\d$/.test(x))?.slice(1) ?? DEF_E)));
    const set = (re: RegExp, tok: string) => v.retail([...tails.filter((x) => !re.test(x)), tok]);
    const go = (fn: string) => () => v.run(`${sec} ${fn}`);
    const links = (): MenuItem[] => [
      { label: t("Análise financeira CVM/SEC (FA)", "Financial analysis CVM/SEC (FA)"), run: go("FA") },
      { label: t("Comparáveis com múltiplos futuros (COMP)", "Comparables with forward multiples (COMP)"), run: go("COMP") },
      { label: t("Suas estimativas vs consenso (EST)", "Your estimates vs consensus (EST)"), run: go("EST") },
      { label: t("DCF com semente do consenso (DCF)", "DCF seeded from consensus (DCF)"), run: go("DCF") },
    ];
    const periods = (): MenuItem[] => [
      ...[3, 5, 10, 15].map((n, i): MenuItem => ({ label: t(`${n} anos realizados`, `${n} actual years`), checked: n === nA,
        head: i === 0 ? t("Realizado", "Actuals") : undefined, run: () => set(/^N\d{1,2}$/, `N${n}`) })),
      ...[0, 1, 2, 3].map((n, i): MenuItem => ({ label: n ? t(`${n} anos de consenso`, `${n} consensus years`) : t("Sem estimativas", "No estimates"),
        checked: n === nE, sep: i === 0, head: i === 0 ? t("Consenso", "Consensus") : undefined, run: () => set(/^E\d$/, `E${n}`) })),
    ];
    const acts = [menuAct(96, t("Ações", "Actions"), links), menuAct(98, t("Períodos", "Periods"), periods, false)];
    numberKeys(v, (n) => (n === 96 || n === 98 ? (acts[n === 96 ? 0 : 1].click(), true) : false));
    const nameEl = el("span", { class: "fa-name" });
    const noteEl = el("span", { class: "fa-note fh-notice" }, fsNotice());
    v.tool.replaceChildren(head(
      redBar({ sec, acts, right: [t("FactSet · Destaques", "FactSet · Highlights")] }),
      el("div", { class: "fa-line" }, el("span", { class: "fa-adj" }, "FactSet"), nameEl, el("span", { class: "fa-gap" }), noteEl)));

    if (!fsSupported(sec)) {
      return emptyState(v, `FH aceita ações B3 (PETR4) e dos EUA (AAPL.US); ${sec} não é uma delas`,
        `FH takes B3 (PETR4) and US (AAPL.US) stocks; ${sec} is neither`, ["PETR4 FH", "AAPL.US FH"]);
    }
    loading(v, "FactSet");
    try {
      const d = await fsHighlights(sec, nA, nE, v.signal);
      if (d.no_coverage || !d.rows.length) {
        return emptyState(v, `FactSet sem dados para ${d.fs_id}${d.message ? ` (${d.message})` : ""}`,
          `FactSet has no data for ${d.fs_id}${d.message ? ` (${d.message})` : ""}`);
      }
      nameEl.textContent = [d.fs_id, d.industry ? `${t("setor", "industry")} ${d.industry}` : "", d.entity_type === "PUBLIC_COMPANY" ? "" : d.entity_type ?? ""]
        .filter(Boolean).join(" · ");
      const cur = d.currency ?? "";
      const isEst = d.periods.map((p) => p.kind === "estimate");
      const firstEst = isEst.indexOf(true);
      const cls = (i: number) => [isEst[i] ? "fh-est" : "", i === firstEst ? "fh-e1" : "", !isEst[i] && (i === firstEst - 1 || (firstEst < 0 && i === d.periods.length - 1)) ? "fa-cur" : ""]
        .filter(Boolean).join(" ");
      const head1 = el("tr", {},
        el("th", { class: "fa-lc", colspan: "2" }, t(`Em milhões de ${cur} exceto por ação, %, x e dias`, `In Millions of ${cur} except Per Share, %, x and days`)),
        ...d.periods.map((p, i) => el("th", { class: cls(i) }, p.fy ? `FY ${p.fy}${isEst[i] ? "E" : ""}` : p.label)));
      const head2 = el("tr", {},
        el("th", { class: "fa-lc", colspan: "2" }, t("Exercício encerrado em", "12 Months Ending")),
        ...d.periods.map((p, i) => el("th", { class: cls(i), title: isEst[i] ? t("Consenso (maioria dos analistas)", "Consensus (broker majority)") : undefined },
          `${p.label}${isEst[i] ? ` · ${t("est.", "est.")}` : ""}`)));
      const done = new Set<number>();
      let ratios = false;
      let balance = false;
      const trs: HTMLElement[] = [el("tr", { class: "fa-s" }, el("td", { class: "fa-ic" }), el("td", { class: "fa-lb" }, t("Resultado", "Income statement")),
        ...d.periods.map((_, i) => el("td", { class: cls(i) })))];
      for (const r of d.rows) {
        SECTIONS.forEach(([keys, pt, en], si) => {
          if (!done.has(si) && keys.includes(r.key)) {
            done.add(si);
            if (si === 0) balance = true;
            trs.push(el("tr", { class: "fa-s" }, el("td", { class: "fa-ic" }), el("td", { class: "fa-lb" }, t(pt, en)), ...d.periods.map((_, i) => el("td", { class: cls(i) }))));
          }
        });
        if (!ratios && balance && (r.unit === "pct" || r.unit === "x" || r.unit === "days")) {
          ratios = true;
          trs.push(el("tr", { class: "fa-s" }, el("td", { class: "fa-ic" }), el("td", { class: "fa-lb" }, t("Indicadores", "Ratios")), ...d.periods.map((_, i) => el("td", { class: cls(i) }))));
        }
        const unitNote = r.unit === "pct" ? "%" : r.unit === "x" ? "x" : r.unit === "days" ? t("dias", "days") : r.unit === "per_share" ? `${cur}/${t("ação", "sh")}` : r.unit === "money_unit" ? cur : "";
        trs.push(el("tr", { class: r.unit === "pct" ? "fa-g" : "fa-a" },
          el("td", { class: "fa-ic" }),
          el("td", { class: "fa-lb", title: unitNote ? `${r.label} (${unitNote})` : r.label }, r.label),
          ...r.values.map((x, i) => el("td", { class: cls(i) }, shown(r, x)))));
      }
      const tbl = el("table", { class: "fa-grid fh-grid" }, el("thead", {}, head1, head2), el("tbody", {}, ...trs));
      v.body.replaceChildren(el("div", { class: "fa-wrap" },
        el("div", { class: "fa-scroll" }, el("div", { class: "fa-zoomed" }, tbl)),
        el("div", { class: "fa-foot fh-foot" },
          el("span", {}, [...(d.notes ?? []), (d.sources ?? []).join(", ")].filter(Boolean).join(" · ")))));
      v.subtitle(`${d.fs_id} · ${cur}`);
      // No v.setExport: FactSet data is display-only (no CSV/TSV/SNAP).
      v.status({ source: "FactSet", ingested: d.fetched_at, base: t(`${cur} milhões · anual · consenso = maioria`, `${cur} millions · annual · consensus = broker majority`),
                 badge: "fresh", badgeText: t("não gravado", "not stored") });
    } catch (e) {
      showError(v, e);
    }
  },
});
