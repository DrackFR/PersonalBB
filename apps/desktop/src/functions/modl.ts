// MODL — estimates model in the terminal's MODL layout: red bar (Interactive Calculator · Sources · Export ·
// Settings), the company line with Currency, the peer and earnings links, Single Period / Multiple Periods / Single
// Measure tabs, the Period / Compare / Sort fields, and the Metric · Consensus · n · Low · Distribution · High grid.
// The figures are the estimates kept in EST — the user's own and named houses' (no market consensus feed): the
// consensus is their mean per metric and period, low and high their range, and the dot shows where the mean sits.
import { api } from "../api";
import { register } from "../command";
import { date, num, t } from "../format";
import type { MenuItem } from "../menus";
import { actBtn, head, menuAct, pickField, redBar, tabsRow } from "../screen";
import { downloadCsv, el, loading, showError } from "../ui";
import "./modl.css";

type Mode = "S1" | "S2" | "S3";

interface Est { metric: string; period: string; source: string; value: number; as_of: string; currency?: string; revisions?: number }

const stats = (xs: number[]) => {
  const n = xs.length;
  const mean = xs.reduce((a, x) => a + x, 0) / n;
  return { n, mean, lo: Math.min(...xs), hi: Math.max(...xs) };
};

/** The low–high line with the consensus dot (and a tick per source). */
function dist(lo: number, hi: number, mean: number, xs: number[]) {
  const pos = (x: number) => (hi > lo ? ((x - lo) / (hi - lo)) * 100 : 50);
  return el("span", { class: "md-dist" }, el("span", { class: "md-line" }),
    ...xs.map((x) => el("span", { class: "md-tick", style: { left: `${pos(x)}%` } })),
    el("span", { class: "md-dot", style: { left: `${pos(mean)}%` } }));
}

register({
  name: "MODL",
  title: ["Modelo de estimativas", "Estimates model"],
  needsSecurity: true,
  tails: ["S1", "S2", "S3"],
  usage: "<TICKER> MODL [S1|S2|S3] [período] [métrica]",
  help: [
    "Modelo de estimativas no leiaute do terminal: por métrica e período, o consenso (média) das estimativas cadastradas no EST — suas e de casas nomeadas —, quantas são, a mínima, a máxima e a distribuição (o ponto mostra a média entre mínima e máxima; os traços, cada fonte). Período único, Vários períodos (consenso por período) e Medida única (fontes × períodos). Não há feed de consenso de mercado: cadastre as estimativas em EST (Calculadora interativa).",
    "Estimates model in the terminal's layout: per metric and period, the consensus (mean) of the estimates kept in EST — yours and named houses' —, how many, the low, the high and the distribution (the dot is the mean between low and high; ticks are each source). Single Period, Multiple Periods (consensus per period) and Single Measure (sources × periods). There is no market consensus feed: add estimates in EST (Interactive Calculator).",
  ],
  async render(v) {
    const sec = v.ctx.security ?? "";
    const tails = v.ctx.tails;
    const mode = (["S1", "S2", "S3"].find((x) => tails.includes(x)) ?? "S1") as Mode;
    const periodTail = tails.find((x) => /^\d{4}(T[1-4]|Q[1-4])?$/.test(x));
    loading(v, "EST");
    try {
      const [d, desc] = await Promise.all([api(`/api/estimates/${sec}`, { signal: v.signal }), api(`/api/security/${sec}`, { signal: v.signal }).catch(() => null)]);
      const cur: Est[] = d.current ?? [];
      const metrics: { key: string; label: [string, string]; per_share: boolean }[] = d.metrics ?? [];
      const labelOf = (k: string) => { const m = metrics.find((x) => x.key === k); return m ? t(...m.label) : k; };
      const periods = [...new Set(cur.map((e) => e.period))];
      // The worker lists periods oldest first: open on the first one not reported yet, else the latest.
      const lastReported: string | undefined = d.surprise?.at(-1)?.period;
      const after = lastReported ? periods.findIndex((p) => p === lastReported) : -1;
      const thisYear = String(new Date().getFullYear());
      const period = periodTail && periods.includes(periodTail) ? periodTail
        : (after >= 0 ? periods[after + 1] : undefined) ?? periods.find((p) => p.slice(0, 4) >= thisYear) ?? periods[periods.length - 1];
      const metricTail = tails.find((x) => metrics.some((m) => m.key.toUpperCase() === x));
      const metric = metricTail?.toLowerCase() ?? metrics.find((m) => cur.some((e) => e.metric === m.key))?.key ?? metrics[0]?.key;
      const set = (drop: (x: string) => boolean, ...add: string[]) => v.retail([...tails.filter((x) => !drop(x)), ...add]);
      const name = desc?.company?.name ?? desc?.security?.name ?? sec;
      const ccy = desc?.security?.currency ?? (/\.US$/.test(sec) ? "USD" : "BRL");
      const fmt = (k: string, x: number | null | undefined) => (x == null ? "" : num(x, metrics.find((m) => m.key === k)?.per_share ? 2 : 1));
      const sources = [...new Set(cur.map((e) => e.source))];
      const exportRows = (): (string | number | null)[][] => cur.map((e) => [e.metric, e.period, e.source, e.value, e.as_of]);
      const settings = (): MenuItem[] => [
        { label: t("Ordenar: detalhe (ordem das métricas)", "Sort: detail (metric order)"), checked: true, run: () => {} },
        { label: t("Abrir EST (editar estimativas)", "Open EST (edit estimates)"), sep: true, run: () => v.run(`${sec} EST`) },
      ];
      const sourcesMenu = (): MenuItem[] => (sources.length ? sources : [t("nenhuma fonte", "no source")]).map((s) => ({ label: s, run: () => v.run(`${sec} EST`) }));
      v.tool.replaceChildren(head(
        redBar({ sec, acts: [actBtn(null, t("Calculadora interativa", "Interactive Calculator"), () => v.run(`${sec} EST`)),
                             menuAct(null, t("Fontes", "Sources"), sourcesMenu, false),
                             actBtn(null, t("Exportar", "Export"), () => downloadCsv({ name: `${sec}_MODL`, header: ["metrica", "periodo", "fonte", "valor", "data"], rows: exportRows() }), { disabled: !cur.length }),
                             menuAct(null, t("Configurações", "Settings"), settings, false)] }),
        el("div", { class: "fa-line" }, el("span", { class: "fa-name" }, name), el("label", { class: "fa-lbl" }, t("Moeda", "Currency")),
          pickField(ccy, () => [{ label: t(`${ccy} — moeda das estimativas`, `${ccy} — estimates currency`), checked: true, run: () => {} }])),
        el("div", { class: "md-links" },
          el("span", { class: "scr-amber" }, t("Comparação de pares: ", "Peer Comparison: ")), desc?.company?.sector ?? desc?.company?.industry ?? "—",
          el("span", { class: "md-fn", role: "button", onclick: () => v.run(`${sec} COMP`) }, " | COMP »"),
          el("span", { class: "scr-amber md-gap" }, t("Resultados: ", "Earnings: ")), d.surprise?.at(-1)?.period ?? "—",
          el("span", { class: "md-fn", role: "button", onclick: () => v.run(`${sec} EVTS`) }, " | EVTS »")),
        tabsRow([["S1", t("Período único", "Single Period")], ["S2", t("Vários períodos", "Multiple Periods")], ["S3", t("Medida única", "Single Measure")]]
          .map(([k, label]) => ({ label, on: k === mode, run: () => set((x) => /^S[1-3]$/.test(x), k) }))),
        el("div", { class: "md-fields" },
          mode !== "S2" && periods.length ? [el("label", { class: "fa-lbl" }, t("Período", "Period")),
            pickField(period ?? "—", () => periods.map((p) => ({ label: p, checked: p === period, run: () => set((x) => /^\d{4}/.test(x), p) })))] : [],
          mode === "S3" ? [el("label", { class: "fa-lbl" }, t("Medida", "Measure")),
            pickField(labelOf(metric ?? ""), () => metrics.map((m) => ({ label: t(...m.label), checked: m.key === metric, run: () => set((x) => metrics.some((mm) => mm.key.toUpperCase() === x), m.key.toUpperCase()) })))] : [],
          el("label", { class: "fa-lbl" }, t("Comparar", "Compare")), pickField(t("Fontes × consenso", "Sources vs. Consensus"), () => [{ label: t("Fontes × consenso", "Sources vs. Consensus"), checked: true, run: () => {} }]),
          el("label", { class: "fa-lbl" }, t("Ordenar", "Sort")), pickField(t("Detalhe", "Detail"), settings))));

      if (!cur.length) {
        v.body.replaceChildren(el("div", { class: "md-page" },
          el("div", { class: "md-empty" }, t(`Nenhuma estimativa cadastrada para ${sec}. O MODL mostra o consenso das estimativas do EST (suas e de casas nomeadas); não há feed de consenso de mercado.`,
                                             `No estimates kept for ${sec}. MODL shows the consensus of the estimates in EST (yours and named houses'); there is no market consensus feed.`),
            el("div", {}, el("button", { class: "chip", onclick: () => v.run(`${sec} EST`) }, t("Abrir EST e cadastrar", "Open EST and add some"))))));
        v.status({ source: "EST", base: d.note });
        return;
      }
      const latest = cur.reduce((a, e) => (e.as_of > a ? e.as_of : a), "");
      const icon = () => el("span", { class: "md-ic" }, "📈");
      const headRows = [
        el("tr", { class: "md-meta" }, el("td", { class: "md-lb" }, t("Fontes", "Sources")), el("td", { colspan: "6" }, sources.join(", "))),
        el("tr", { class: "md-meta" }, el("td", { class: "md-lb" }, t("Data da tabela", "Table Data Date")), el("td", { colspan: "6", class: "md-c" }, date(latest))),
      ];
      let table: HTMLElement;
      if (mode === "S1") {
        const rows = metrics.map((m) => {
          const xs = cur.filter((e) => e.metric === m.key && e.period === period).map((e) => e.value);
          if (!xs.length) return null;
          const s = stats(xs);
          return el("tr", {}, el("td", { class: "md-lb" }, icon(), t(...m.label)), el("td", { class: "md-bulb" }),
            el("td", { class: "md-cons" }, fmt(m.key, s.mean)), el("td", { class: "md-n" }, String(s.n)), el("td", { class: "md-v" }, fmt(m.key, s.lo)),
            el("td", { class: "md-dc" }, dist(s.lo, s.hi, s.mean, xs)), el("td", { class: "md-v" }, fmt(m.key, s.hi)));
        });
        table = el("table", { class: "md-grid" },
          el("thead", {}, el("tr", {}, el("th", { class: "md-lb" }, t("Métrica", "Metric")), el("th", { class: "md-bulb" }, "💡"), el("th", {}, t("Consenso", "Consensus")),
            el("th", { class: "md-n" }), el("th", {}, t("Mín", "Low")), el("th", { class: "md-dh" }, t("Distribuição", "Distribution")), el("th", {}, t("Máx", "High")))),
          el("tbody", {}, ...headRows, el("tr", { class: "md-gap" }, el("td", { colspan: "7" })),
            el("tr", { class: "md-sec" }, el("td", { colspan: "7" }, t("Destaques", "Highlights"))), ...rows.filter(Boolean) as HTMLElement[]));
      } else if (mode === "S2") {
        const ps = [...periods].sort();
        table = el("table", { class: "md-grid" },
          el("thead", {}, el("tr", {}, el("th", { class: "md-lb" }, t("Métrica", "Metric")), ...ps.map((p) => el("th", {}, p)))),
          el("tbody", {}, ...metrics.filter((m) => cur.some((e) => e.metric === m.key)).map((m) =>
            el("tr", {}, el("td", { class: "md-lb" }, icon(), t(...m.label)), ...ps.map((p) => {
              const xs = cur.filter((e) => e.metric === m.key && e.period === p).map((e) => e.value);
              return el("td", { class: "md-cons", title: xs.length ? `n=${xs.length}` : undefined }, xs.length ? fmt(m.key, stats(xs).mean) : "");
            })))));
      } else {
        const ps = [...new Set(cur.filter((e) => e.metric === metric).map((e) => e.period))].sort();
        const srcs = [...new Set(cur.filter((e) => e.metric === metric).map((e) => e.source))];
        const val = (s: string, p: string) => cur.find((e) => e.metric === metric && e.source === s && e.period === p)?.value;
        table = el("table", { class: "md-grid" },
          el("thead", {}, el("tr", {}, el("th", { class: "md-lb" }, `${labelOf(metric ?? "")} — ${t("fonte", "source")}`), ...ps.map((p) => el("th", {}, p)))),
          el("tbody", {},
            el("tr", { class: "md-sec" }, el("td", { class: "md-lb" }, t("Consenso", "Consensus")), ...ps.map((p) => {
              const xs = srcs.map((s) => val(s, p)).filter((x): x is number => x != null);
              return el("td", { class: "md-cons" }, xs.length ? fmt(metric!, stats(xs).mean) : "");
            })),
            ...srcs.map((s) => el("tr", {}, el("td", { class: "md-lb" }, icon(), s), ...ps.map((p) => el("td", { class: "md-v" }, fmt(metric!, val(s, p))))))));
      }
      v.body.replaceChildren(el("div", { class: "md-page" }, table, el("div", { class: "md-note" }, d.note)));
      v.setExport(() => ({ name: `${sec}_MODL`, header: ["metrica", "periodo", "fonte", "valor", "data"], rows: exportRows() }));
      v.status({ source: `EST · ${d.actuals_source ?? ""}`, event: latest, base: `${cur.length} ${t("estimativas", "estimates")} · ${sources.length} ${t("fontes", "sources")}` });
    } catch (e) {
      showError(v, e);
    }
  },
});
