// MODL — estimates model in the terminal's MODL layout: toolbar (Interactive Calculator · Sources · Export ·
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
import { loadRates, type RateSet } from "./fxconv";
import { CONV_CCYS, estimatePeriod, factor, isoDay, type Rate } from "./fxconv-core";
import "./modl.css";

type Mode = "S1" | "S2" | "S3";
type Cmp = "CONS" | "SRC" | "STAT";
type Sort = "DETAIL" | "SRC" | "DATE";
const COMPARE: [Cmp, string, string][] = [["CONS", "Fontes × consenso", "Sources vs. Consensus"], ["SRC", "Por fonte", "By Source"], ["STAT", "Média, mediana, alta e baixa", "Mean, Median, High, Low"]];
const SORTS: [Sort, string, string][] = [["DETAIL", "Detalhe", "Detail"], ["SRC", "Por fonte", "By Source"], ["DATE", "Por data-base", "By As-Of Date"]];
const median = (xs: number[]) => { const s = [...xs].sort((a, b) => a - b), m = s.length >> 1; return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2; };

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
  tails: ["S1", "S2", "S3", "CMP=SRC", "CMP=STAT", "SORT=SRC", "SORT=DATE", "CUR=USD", "CUR=EUR", "CUR=BRL"],
  usage: "<TICKER> MODL [S1|S2|S3] [período] [métrica] [CMP=SRC|STAT] [SORT=SRC|DATE] [CUR=<moeda>]",
  help: [
    "Modelo de estimativas no leiaute do terminal: por métrica e período, o consenso (média) das estimativas cadastradas no EST — suas e de casas nomeadas —, quantas são, a mínima, a máxima e a distribuição (o ponto mostra a média entre mínima e máxima; os traços, cada fonte). Período único, Vários períodos (consenso por período) e Medida única (fontes × períodos). Comparar mostra as fontes lado a lado ou média, mediana, alta e baixa; Ordenar segue a ordem das métricas, as fontes ou a data-base; Moeda converte pela PTAX (média do período já encerrado; taxa de hoje nos períodos futuros; preço por ação idem). Não há feed de consenso de mercado: cadastre as estimativas em EST (Calculadora interativa).",
    "Estimates model in the terminal's layout: per metric and period, the consensus (mean) of the estimates kept in EST — yours and named houses' —, how many, the low, the high and the distribution (the dot is the mean between low and high; ticks are each source). Single Period, Multiple Periods (consensus per period) and Single Measure (sources × periods). Compare shows the sources side by side or mean, median, high and low; Sort follows the metric order, the sources or the as-of date; Currency converts at PTAX (mean of a period already over; today's rate for future periods; per-share figures too). There is no market consensus feed: add estimates in EST (Interactive Calculator).",
  ],
  async render(v) {
    const sec = v.ctx.security ?? "";
    const tails = v.ctx.tails;
    const mode = (["S1", "S2", "S3"].find((x) => tails.includes(x)) ?? "S1") as Mode;
    const periodTail = tails.find((x) => /^\d{4}(T[1-4]|Q[1-4])?$/.test(x));
    loading(v, "EST");
    try {
      const [d, desc] = await Promise.all([api(`/api/estimates/${sec}`, { signal: v.signal }), api(`/api/security/${sec}`, { signal: v.signal }).catch(() => null)]);
      const raw: Est[] = d.current ?? [];
      const cmp = (COMPARE.find(([k]) => tails.includes(`CMP=${k}`))?.[0] ?? "CONS") as Cmp;
      const sort = (SORTS.find(([k]) => tails.includes(`SORT=${k}`))?.[0] ?? "DETAIL") as Sort;
      const metricList: { key: string; label: [string, string]; per_share: boolean }[] = d.metrics ?? [];
      // By as-of date: the metric with the newest estimate first; by source: the metrics of the first source first.
      const native = desc?.security?.currency ?? (/\.US$/.test(sec) ? "USD" : "BRL");
      const ccyTail = tails.find((x) => /^CUR=[A-Z]{3}$/.test(x))?.slice(4);
      const ccy = ccyTail && CONV_CCYS.includes(ccyTail) && CONV_CCYS.includes(native) ? ccyTail : native;
      // Estimates are positions in time like the statements: a period that is over converts at its mean rate, one still
      // ahead at today's (a constant-rate convention, said in the note); a missing rate leaves the figure out.
      let fx: RateSet | null = null;
      const rateFor = new Map<string, Rate | null>();
      if (ccy !== native && raw.length) {
        const spans = raw.map((e) => estimatePeriod(e.period)).filter((x): x is [string, string] => !!x);
        const today = isoDay(Date.now());
        fx = await loadRates([ccy, native], spans.map((s) => s[0]).filter((s) => s < today).sort()[0] ?? today, v.signal);
        for (const p of new Set(raw.map((e) => e.period))) {
          const span = estimatePeriod(p);
          rateFor.set(p, !span ? null : span[1] < today ? factor(fx.rates, native, ccy, span[0], span[1]) : factor(fx.rates, native, ccy, null, today));
        }
      }
      const dropped = new Set<string>();
      const order = (e: Est) => (sort === "SRC" ? e.source : sort === "DATE" ? `${String(9e15 - Date.parse(e.as_of)).padStart(16, "0")}` : "");
      const cur: Est[] = raw.flatMap((e) => {
        if (ccy === native) return [e];
        const k = rateFor.get(e.period);
        if (!k) { dropped.add(e.period); return []; }
        return [{ ...e, value: e.value * k.rate }];
      }).sort((a, b) => order(a).localeCompare(order(b)));
      const rankOf = (k: string) => { const i = cur.findIndex((e) => e.metric === k); return i < 0 ? 1e9 : i; };
      const metrics = sort === "DETAIL" ? metricList : [...metricList].sort((a, b) => rankOf(a.key) - rankOf(b.key));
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
      const fmt = (k: string, x: number | null | undefined) => (x == null ? "" : num(x, metrics.find((m) => m.key === k)?.per_share ? 2 : 1));
      const sources = [...new Set(cur.map((e) => e.source))];
      const exportRows = (): (string | number | null)[][] => cur.map((e) => [e.metric, e.period, e.source, e.value, e.as_of]);
      const pickTail = (pre: string, k: string, none: string) => set((x) => x.startsWith(`${pre}=`), ...(k === none ? [] : [`${pre}=${k}`]));
      const sortMenu = (): MenuItem[] => SORTS.map(([k, pt, en]) => ({ label: t(pt, en), checked: k === sort, run: () => pickTail("SORT", k, "DETAIL") }));
      const cmpMenu = (): MenuItem[] => COMPARE.map(([k, pt, en]) => ({ label: t(pt, en), checked: k === cmp, run: () => pickTail("CMP", k, "CONS") }));
      const ccyMenu = (): MenuItem[] => [...new Set([native, ...CONV_CCYS])].map((c, i): MenuItem => ({
        label: c === native ? t(`${c} — moeda das estimativas`, `${c} — estimates currency`) : c, checked: c === ccy, sep: i === 1,
        disabled: c !== native && !CONV_CCYS.includes(native), run: () => pickTail("CUR", c, native) }));
      const settings = (): MenuItem[] => [
        ...sortMenu().map((m, i): MenuItem => ({ ...m, head: i === 0 ? t("Ordenar", "Sort") : undefined })),
        { label: t("Abrir EST (editar estimativas)", "Open EST (edit estimates)"), sep: true, run: () => v.run(`${sec} EST`) },
      ];
      const sourcesMenu = (): MenuItem[] => (sources.length ? sources : [t("nenhuma fonte", "no source")]).map((s) => ({ label: s, run: () => v.run(`${sec} EST`) }));
      v.tool.replaceChildren(head(
        redBar({ sec, acts: [actBtn(null, t("Calculadora interativa", "Interactive Calculator"), () => v.run(`${sec} EST`)),
                             menuAct(null, t("Fontes", "Sources"), sourcesMenu, false),
                             actBtn(null, t("Exportar", "Export"), () => downloadCsv({ name: `${sec}_MODL`, header: ["metrica", "periodo", "fonte", "valor", "data"], rows: exportRows() }), { disabled: !cur.length }),
                             menuAct(null, t("Configurações", "Settings"), settings, false)] }),
        el("div", { class: "fa-line" }, el("span", { class: "fa-name" }, name), el("label", { class: "fa-lbl" }, t("Moeda", "Currency")),
          pickField(ccy, ccyMenu)),
        el("div", { class: "md-links" },
          el("span", { class: "md-k" }, t("Comparação de pares: ", "Peer Comparison: ")), desc?.company?.sector ?? desc?.company?.industry ?? "—",
          el("span", { class: "md-fn", role: "button", onclick: () => v.run(`${sec} COMP`) }, " COMP »"),
          el("span", { class: "md-k md-gap" }, t("Resultados: ", "Earnings: ")), d.surprise?.at(-1)?.period ?? "—",
          el("span", { class: "md-fn", role: "button", onclick: () => v.run(`${sec} ERN`) }, " ERN »")),
        tabsRow([["S1", t("Período único", "Single Period")], ["S2", t("Vários períodos", "Multiple Periods")], ["S3", t("Medida única", "Single Measure")]]
          .map(([k, label]) => ({ label, on: k === mode, run: () => set((x) => /^S[1-3]$/.test(x), k) }))),
        el("div", { class: "md-fields" },
          mode !== "S2" && periods.length ? [el("label", { class: "fa-lbl" }, t("Período", "Period")),
            pickField(period ?? "—", () => periods.map((p) => ({ label: p, checked: p === period, run: () => set((x) => /^\d{4}/.test(x), p) })))] : [],
          mode === "S3" ? [el("label", { class: "fa-lbl" }, t("Medida", "Measure")),
            pickField(labelOf(metric ?? ""), () => metrics.map((m) => ({ label: t(...m.label), checked: m.key === metric, run: () => set((x) => metrics.some((mm) => mm.key.toUpperCase() === x), m.key.toUpperCase()) })))] : [],
          el("label", { class: "fa-lbl" }, t("Comparar", "Compare")), pickField(t(...(COMPARE.find(([k]) => k === cmp)!.slice(1) as [string, string])), cmpMenu),
          el("label", { class: "fa-lbl" }, t("Ordenar", "Sort")), pickField(t(...(SORTS.find(([k]) => k === sort)!.slice(1) as [string, string])), sortMenu))));

      if (!cur.length) {
        v.body.replaceChildren(el("div", { class: "md-page" },
          el("div", { class: "md-empty" }, t(`Nenhuma estimativa cadastrada para ${sec}. O MODL mostra o consenso das estimativas do EST (suas e de casas nomeadas); não há feed de consenso de mercado.`,
                                             `No estimates kept for ${sec}. MODL shows the consensus of the estimates in EST (yours and named houses'); there is no market consensus feed.`),
            el("div", {}, el("button", { class: "btn sm", onclick: () => v.run(`${sec} EST`) }, t("Abrir EST e cadastrar", "Open EST and add some"))))));
        v.status({ source: "EST", base: d.note });
        return;
      }
      const latest = cur.reduce((a, e) => (e.as_of > a ? e.as_of : a), "");
      const srcCols = cmp === "SRC" ? [...new Set(cur.filter((e) => e.period === period).map((e) => e.source))] : [];
      const span = cmp === "SRC" ? 1 + srcCols.length : 5;
      const headRows = [
        el("tr", { class: "md-meta" }, el("td", { class: "md-lb" }, t("Fontes", "Sources")), el("td", { colspan: String(span) }, sources.join(", "))),
        el("tr", { class: "md-meta" }, el("td", { class: "md-lb" }, t("Data da tabela", "Table Data Date")), el("td", { colspan: String(span), class: "md-c" }, date(latest))),
      ];
      let table: HTMLElement;
      if (mode === "S1") {
        const rows = metrics.map((m) => {
          const xs = cur.filter((e) => e.metric === m.key && e.period === period).map((e) => e.value);
          if (!xs.length) return null;
          const s = stats(xs);
          const label = el("td", { class: "md-lb" }, t(...m.label));
          if (cmp === "SRC") return el("tr", {}, label, el("td", { class: "md-cons" }, fmt(m.key, s.mean)), ...srcCols.map((src) => {
            const e = cur.find((x) => x.metric === m.key && x.period === period && x.source === src);
            return el("td", { class: "md-v", title: e ? date(e.as_of) : undefined }, e ? fmt(m.key, e.value) : "—");
          }));
          if (cmp === "STAT") return el("tr", {}, label, el("td", { class: "md-cons" }, fmt(m.key, s.mean)), el("td", { class: "md-n" }, String(s.n)),
            el("td", { class: "md-v" }, fmt(m.key, median(xs))), el("td", { class: "md-v" }, fmt(m.key, s.hi)), el("td", { class: "md-v" }, fmt(m.key, s.lo)));
          return el("tr", {}, label, el("td", { class: "md-cons" }, fmt(m.key, s.mean)), el("td", { class: "md-n" }, String(s.n)), el("td", { class: "md-v" }, fmt(m.key, s.lo)),
            el("td", { class: "md-dc" }, dist(s.lo, s.hi, s.mean, xs)), el("td", { class: "md-v" }, fmt(m.key, s.hi)));
        });
        const heads = cmp === "SRC" ? [el("th", {}, t("Consenso", "Consensus")), ...srcCols.map((x) => el("th", { class: "md-src" }, x))]
          : cmp === "STAT" ? [el("th", {}, t("Média", "Mean")), el("th", { class: "md-n" }, "n"), el("th", {}, t("Mediana", "Median")), el("th", {}, t("Alta", "High")), el("th", {}, t("Baixa", "Low"))]
          : [el("th", {}, t("Consenso", "Consensus")), el("th", { class: "md-n" }), el("th", {}, t("Mín", "Low")), el("th", { class: "md-dh" }, t("Distribuição", "Distribution")), el("th", {}, t("Máx", "High"))];
        table = el("table", { class: "md-grid" },
          el("thead", {}, el("tr", {}, el("th", { class: "md-lb" }, t("Métrica", "Metric")), ...heads)),
          el("tbody", {}, ...headRows, el("tr", { class: "md-gap" }, el("td", { colspan: String(span + 1) })),
            el("tr", { class: "md-sec" }, el("td", { colspan: String(span + 1) }, t("Destaques", "Highlights"))), ...rows.filter(Boolean) as HTMLElement[]));
      } else if (mode === "S2") {
        const ps = [...periods].sort();
        table = el("table", { class: "md-grid" },
          el("thead", {}, el("tr", {}, el("th", { class: "md-lb" }, t("Métrica", "Metric")), ...ps.map((p) => el("th", {}, p)))),
          el("tbody", {}, ...metrics.filter((m) => cur.some((e) => e.metric === m.key)).map((m) =>
            el("tr", {}, el("td", { class: "md-lb" }, t(...m.label)), ...ps.map((p) => {
              const xs = cur.filter((e) => e.metric === m.key && e.period === p).map((e) => e.value);
              const s = xs.length ? stats(xs) : null;
              const text = !s ? "" : cmp === "STAT" ? `${fmt(m.key, median(xs))} (${fmt(m.key, s.lo)} – ${fmt(m.key, s.hi)})` : cmp === "SRC" ? xs.map((x) => fmt(m.key, x)).join(" / ") : fmt(m.key, s.mean);
              return el("td", { class: "md-cons", title: s ? `n=${s.n} · ${cur.filter((e) => e.metric === m.key && e.period === p).map((e) => `${e.source} ${fmt(m.key, e.value)}`).join(" · ")}` : undefined }, text);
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
            ...srcs.map((s) => el("tr", {}, el("td", { class: "md-lb" }, s), ...ps.map((p) => el("td", { class: "md-v" }, fmt(metric!, val(s, p))))))));
      }
      v.body.replaceChildren(el("div", { class: "md-page" }, table, el("div", { class: "md-note" }, d.note),
        fx ? el("div", { class: "md-note" }, t(`Convertido de ${native} para ${ccy} pela ${fx.source}: períodos encerrados pela média do período, futuros pela taxa de hoje.`,
                                               `Converted from ${native} to ${ccy} at ${fx.source}: periods already over at their mean rate, future ones at today's.`),
          dropped.size ? ` ${t("Sem taxa, fora da tabela", "No rate, left out")}: ${[...dropped].join(", ")}.` : "", fx.errors.length ? ` ${fx.errors.join("; ")}` : "") : null as any));
      v.setExport(() => ({ name: `${sec}_MODL`, header: ["metrica", "periodo", "fonte", "valor", "data"], rows: exportRows() }));
      v.status({ source: `EST · ${d.actuals_source ?? ""}`, event: latest, base: `${cur.length} ${t("estimativas", "estimates")} · ${sources.length} ${t("fontes", "sources")}` });
    } catch (e) {
      showError(v, e);
    }
  },
});
