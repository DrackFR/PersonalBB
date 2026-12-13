// CRPR — sovereign credit ratings: every economy of the FX screens with Moody's, S&P and Fitch, and the page of one with
// each agency's history drawn as steps. The rows come from public compilations (Wikipedia's list, countryeconomy.com's
// histories), each with the date of the action and its source; the agencies' own lists are behind a sign-in.
// A country code (CRPR BR) or a ticker (CRPR PETR4) opens the action history of ESMA's European Rating Platform.
import "./crpr.css";
import { api } from "../api";
import { register } from "../command";
import { flag } from "../design/marks";
import { date, srcText, t } from "../format";
import { actBtn, boxHead, head, menuAct, numberKeys, pickField, redBar } from "../screen";
import type { View } from "../types";
import { el, fill } from "../ui";
import { ccy, isCcy, pairOf, suggestedBar } from "./frd";
import { svgBox } from "./macrokit";
import { ratingNotch, scaleLabel } from "./crpr-core";
import { renderRatingHistory } from "./esmaview";

interface R { agency: string; key: string; rating: string | null; outlook: string | null; date: string | null; ref?: string | null; source?: string | null }
interface One { ccy: string; country: string; ratings: R[]; history: Record<string, { date: string; rating: string | null; outlook: string | null }[]>; members: { country: string; ratings: R[] }[]; agencies: Record<string, string>; source: string; url: string; history_url: string | null; ingested_at: string | null; stale: boolean; errors: Record<string, string>; fetched_at: string }
const OUT: Record<string, string> = { Stable: "Estável", Positive: "Positiva", Negative: "Negativa", Watch: "Em revisão", "Under Review": "Em revisão", Developing: "Indefinida" };
const outlook = (x: string | null | undefined) => (x ? t(OUT[x] ?? x, x) : "—");
const AG: [string, string, string][] = [["MOODYS", "Moody's", "--series-3"], ["SP", "S&P", "--series-5"], ["FITCH", "Fitch", "--series-8"]];

register({
  name: "CRPR",
  title: ["Ratings de crédito soberano", "Sovereign credit ratings"],
  usage: "CRPR [BRL|USD|…|BR|US|…|PETR4]",
  tails: [],
  examples: ["CRPR", "CRPR BRL", "CRPR BR", "CRPR PETR4"],
  help: [
    "Ratings de longo prazo em moeda estrangeira de Moody's, S&P e Fitch das economias das telas de câmbio, com perspectiva e a data de cada ação. Clique numa linha para ver o histórico por agência em degraus e em tabela. Fontes públicas (a lista da Wikipedia e os históricos do countryeconomy.com), com a fonte e a data em cada linha; as listas das próprias agências exigem cadastro. Com um código de país (CRPR BR) ou um ticker (CRPR PETR4) mostra as ações e documentos arquivados na plataforma de ratings da ESMA desde 2015.",
    "Long-term foreign-currency ratings by Moody's, S&P and Fitch for the economies of the FX screens, with the outlook and the date of each action. Click a row for the history by agency as steps and as a table. Public sources (Wikipedia's list and countryeconomy.com's histories), with the source and date on every row; the agencies' own lists require a sign-in. With a country code (CRPR BR) or a ticker (CRPR PETR4) it shows the actions and documents filed with ESMA's European Rating Platform since 2015.",
  ],
  async render(v: View) {
    const words = v.ctx.tails.map((x) => x.toUpperCase());
    const tail = words.find((x) => isCcy(x)) ?? null;
    const other = tail ? null : words.find((x) => x.length >= 2) ?? null;
    if (other) {
      v.tool.replaceChildren(el("div", { class: "crpr-ctl" }, el("button", { type: "button", class: "btn sm ghost", onclick: () => v.retail([]) }, t("← Todas", "← All")),
        el("button", { type: "button", class: "btn sm ghost", onclick: () => v.run("RATC") }, "RATC")));
      const box = el("div", { class: "crpr-main" });
      v.body.replaceChildren(box);
      return renderRatingHistory(v, box, other);
    }
    const ctl = el("div", { class: "crpr-ctl" }), main = el("div", { class: "crpr-main" });
    v.tool.replaceChildren(head(redBar({ acts: [
      actBtn(1, t("Todas as economias", "All economies"), () => v.retail([])), actBtn(97, t("Exportar", "Export"), () => v.exportCsv?.(), { title: "CSV" }),
      menuAct(98, t("Fontes", "Sources"), () => [{ label: "Wikipedia", run: () => window.open("https://en.wikipedia.org/wiki/List_of_countries_by_credit_rating", "_blank", "noopener") }, { label: "countryeconomy.com", run: () => window.open("https://countryeconomy.com/ratings", "_blank", "noopener") }])],
      right: [t("Ratings de crédito", "Credit Ratings")] }), ctl));
    v.body.replaceChildren(el("div", { class: "crpr" }, main, suggestedBar([
      { fn: "FXIP", text: ["Portal de câmbio", "FX information portal"], run: () => v.run(tail ? `FXIP ${tail}` : "FXIP") },
      { fn: "ECON", text: ["Indicadores da economia", "Economic indicators"], run: () => v.run(tail ? `ECON ${ccy(tail).iso3}` : "ECON") },
      ...(tail && tail !== "USD" ? [{ fn: "FXFC", text: ["Previsões de câmbio", "FX forecasts"] as [string, string], run: () => v.run(`FXFC ${pairOf(tail, "USD").join("")}`) }] : [])])));
    const keys = new Map<number, () => void>();
    numberKeys(v, (n) => {
      const k = keys.get(n);
      if (k) { k(); return true; }
      const b = v.tool.querySelector<HTMLButtonElement>(`.fa-bar [data-n="${n}"]`);
      if (b && !b.disabled) { setTimeout(() => b.click()); return true; }
      return false;
    });
    const busy = () => fill(main, el("div", { class: "skeleton", "aria-busy": "true" }, el("div"), el("div", { style: { width: "80%" } })));
    const fail = (e: unknown, again: () => void) => {
      if ((e as Error)?.name === "AbortError" || v.signal.aborted) return;
      fill(main, el("div", { class: "err", role: "alert" }, el("strong", {}, t("Ratings indisponíveis", "Ratings unavailable")), el("div", {}, (e as Error).message), el("button", { type: "button", class: "btn sm", onclick: again }, t("Tentar de novo", "Retry"))));
      v.status({ badge: "error", badgeText: t("erro", "error") });
    };
    const cell = (r: R | undefined) => [el("td", { class: `am${r?.rating ? "" : " missing"}`, title: r?.date ? `${date(r.date)}${r.source ? ` · ${r.source}` : ""}` : undefined }, r?.rating ?? "—"), el("td", { class: r?.outlook === "Positive" ? "up" : r?.outlook === "Negative" ? "down" : "" }, outlook(r?.outlook)), el("td", { class: "n" }, r?.date ? date(r.date) : "—")];

    async function all() {
      busy();
      let sort: "ccy" | "rating" = "ccy";
      try {
        const d = await api("/api/sovereign/ratings", { signal: v.signal, timeoutMs: 60_000 });
        if (v.signal.aborted) return;
        const draw = () => {
          const avg = (x: any) => { const z = x.ratings.map((r: R) => ratingNotch(r.rating)).filter((k: number | null): k is number => k != null); return z.length ? z.reduce((p: number, q: number) => p + q, 0) / z.length : -1; };
          const rows: any[] = sort === "ccy" ? d.rows : [...d.rows].sort((x, y) => avg(y) - avg(x));
          fill(ctl, el("span", { class: "crpr-l" }, t("Ordem", "Order")), pickField(sort === "ccy" ? t("Moeda", "Currency") : t("Rating médio", "Average rating"), () => [{ label: t("Moeda", "Currency"), checked: sort === "ccy", run: () => { sort = "ccy"; draw(); } }, { label: t("Rating médio", "Average rating"), checked: sort === "rating", run: () => { sort = "rating"; draw(); } }]));
          keys.clear();
          rows.forEach((r, i) => keys.set(11 + i, () => v.retail([r.ccy])));
          fill(main, el("table", { class: "grid crpr-tbl" }, el("thead", {}, el("tr", {}, el("th", {}), el("th", {}, t("Economia", "Economy")), ...AG.map(([, n]) => el("th", { colspan: "3" }, n)), el("th", {}, t("Faixa", "Grade")))),
            el("tbody", {}, ...rows.map((r, i) => { const f = flag(ccy(r.ccy).flag); f.classList.add("crpr-flag"); return el("tr", { class: "crpr-go", title: `${11 + i} <GO>`, onclick: () => v.retail([r.ccy]) }, el("td", { class: "rn" }, `${11 + i})`), el("td", {}, f, `${r.ccy} · ${r.country}`), ...AG.flatMap(([k]) => cell(r.ratings.find((x: R) => x.key === k))), el("td", {}, t(...scaleLabel(avg(r))))); }))),
            el("div", { class: "crpr-note" }, t("Data = ação mais recente registrada na lista da Wikipedia, que pode atrasar: abra a economia para comparar com o histórico.", "Date = latest action recorded in Wikipedia's list, which may lag: open the economy to compare with the history.")));
          v.setExport(() => ({ name: "crpr", header: ["ccy", "country", ...AG.flatMap(([, n]) => [n, `${n}_outlook`, `${n}_date`])], rows: rows.map((r) => [r.ccy, r.country, ...AG.flatMap(([k]) => { const x = r.ratings.find((y: R) => y.key === k); return [x?.rating, x?.outlook, x?.date]; })]) }));
        };
        draw();
        v.status({ source: d.source, ingested: d.ingested_at, base: t("a lista é de voluntários; cada linha tem a sua data", "the list is by volunteers; each row has its date"), badge: d.stale ? "stale" : "fresh", badgeText: d.stale ? t("desatualizado", "stale") : t("atual", "fresh") });
      } catch (e) { fail(e, () => void all()); }
    }

    /** Rating steps of the three agencies on one scale (21 notches). */
    function stepPlot(d: One): HTMLElement {
      const W = 700, H = 220, L = 44, Rr = 10, T = 8, B = 20;
      const series = AG.map(([k, n, token]) => ({ n, token, pts: [...(d.history[k] ?? [])].reverse().flatMap((x) => { const z = ratingNotch(x.rating); return z == null ? [] : [{ d: x.date, z, r: x.rating! }]; }) })).filter((s) => s.pts.length);
      if (!series.length) return el("div", { class: "empty" }, d.ccy === "EUR" ? t("Sem histórico da área do euro: veja os membros abaixo.", "No history for the euro area: see the members below.") : t("Sem histórico na fonte.", "No history in the source."));
      const { s, add } = svgBox(W, H, { cls: "crpr-plot" });
      const all = series.flatMap((x) => x.pts), t0 = Math.min(...all.map((p) => Date.parse(p.d))), t1 = Date.now();
      const lo = Math.min(...all.map((p) => p.z)) - 1, hi = Math.max(...all.map((p) => p.z)) + 1;
      const x = (k: string | number) => L + (((typeof k === "number" ? k : Date.parse(k)) - t0) / Math.max(1, t1 - t0)) * (W - L - Rr), y = (z: number) => T + ((hi - z) / (hi - lo)) * (H - T - B);
      const S = ["D", "C", "CC", "CCC-", "CCC", "CCC+", "B-", "B", "B+", "BB-", "BB", "BB+", "BBB-", "BBB", "BBB+", "A-", "A", "A+", "AA-", "AA", "AA+", "AAA"];
      for (let z = Math.max(0, Math.ceil(lo)); z <= Math.min(21, hi); z += hi - lo > 10 ? 2 : 1) { add("line", { x1: L, x2: W - Rr, y1: y(z), y2: y(z), stroke: z === 12 ? "var(--chart-axis)" : "var(--chart-grid)", "stroke-dasharray": z === 12 ? "4 3" : null }); add("text", { x: L - 5, y: y(z) + 3, "text-anchor": "end", fill: "var(--chart-axis)" }, S[z] ?? ""); }
      for (let yr = new Date(t0).getFullYear() + 1; yr <= new Date().getFullYear(); yr += Math.max(1, Math.ceil((new Date().getFullYear() - new Date(t0).getFullYear()) / 8))) add("text", { x: x(Date.UTC(yr, 0, 1)), y: H - 6, "text-anchor": "middle", fill: "var(--chart-axis)" }, String(yr));
      for (const z of series) {
        let p = "";
        z.pts.forEach((q, i) => { p += i ? `H${x(q.d).toFixed(1)}V${y(q.z).toFixed(1)}` : `M${x(q.d).toFixed(1)} ${y(q.z).toFixed(1)}`; });
        add("path", { d: `${p}H${x(t1).toFixed(1)}`, fill: "none", stroke: `var(${z.token})`, "stroke-width": 1.8 });
        z.pts.forEach((q) => { const c = add("circle", { cx: x(q.d), cy: y(q.z), r: 2.5, fill: `var(${z.token})` }); add("title", {}, `${z.n} ${q.r} · ${date(q.d)}`, c); });
      }
      return el("div", {}, s as unknown as HTMLElement, el("div", { class: "crpr-ctl" }, ...series.map((z) => el("span", { style: { color: `var(${z.token})` } }, `■ ${z.n}`)), el("span", { class: "crpr-note" }, t("linha tracejada = grau de investimento (BBB-)", "dashed line = investment grade (BBB-)"))));
    }
    async function one(c: string) {
      busy();
      v.subtitle(c);
      try {
        const d: One = await api(`/api/sovereign/ratings/${c}`, { signal: v.signal, timeoutMs: 60_000 });
        if (v.signal.aborted) return;
        const f = flag(ccy(c).flag);
        f.classList.add("crpr-flag");
        fill(ctl, f, el("span", {}, `${d.country} (${c})`), el("button", { type: "button", class: "btn sm ghost", onclick: () => v.retail([]) }, t("← Todas", "← All")));
        const hist = (k: string, n: string) => {
          const h = d.history[k] ?? [];
          return el("section", {}, boxHead(null, n), h.length ? el("table", { class: "grid crpr-tbl" }, el("thead", {}, el("tr", {}, el("th", {}, t("Data", "Date")), el("th", {}, "Rating"), el("th", {}, t("Perspectiva", "Outlook")))),
            el("tbody", {}, ...h.map((x, i) => { const z = ratingNotch(x.rating), p = h.slice(i + 1).map((y) => ratingNotch(y.rating)).find((y) => y != null) ?? null; return el("tr", {}, el("td", {}, date(x.date)), el("td", { class: z != null && p != null && z !== p ? (z > p ? "up" : "down") : "am" }, x.rating ?? "—", z != null && p != null && z !== p ? (z > p ? " ▲" : " ▼") : ""), el("td", {}, outlook(x.outlook))); }))) : el("div", { class: "crpr-note" }, t("sem histórico na fonte", "no history in the source")));
        };
        fill(main, el("table", { class: "grid crpr-tbl" }, el("thead", {}, el("tr", {}, el("th", {}, t("Agência", "Agency")), el("th", {}, "Rating"), el("th", {}, t("Perspectiva", "Outlook")), el("th", { class: "n" }, t("Data da ação", "Action date")), el("th", {}, t("Fonte", "Source")))),
          el("tbody", {}, ...d.ratings.map((r) => el("tr", { class: r.ref ? "crpr-go" : "", title: r.ref ?? undefined, onclick: r.ref ? () => window.open(r.ref!, "_blank", "noopener") : undefined }, el("td", {}, r.agency), ...cell(r), el("td", {}, r.source ? srcText(r.source) : "—", r.ref ? " ↗" : ""))))),
          boxHead(null, t("Histórico (longo prazo, moeda estrangeira)", "History (long term, foreign currency)"), d.history_url ? { label: "countryeconomy", run: () => window.open(d.history_url!, "_blank", "noopener") } : undefined), stepPlot(d),
          d.members.length ? el("section", {}, boxHead(null, t("Membros da área do euro", "Euro-area members")), el("table", { class: "grid crpr-tbl" }, el("thead", {}, el("tr", {}, el("th", {}, t("País", "Country")), ...AG.map(([, n]) => el("th", { colspan: "3" }, n)))), el("tbody", {}, ...d.members.map((m) => el("tr", {}, el("td", {}, m.country), ...AG.flatMap(([k]) => cell(m.ratings.find((x) => x.key === k)))))))) : null,
          el("div", { class: "crpr-cols" }, ...AG.map(([k, n]) => hist(k, n))),
          ...Object.entries(d.errors).map(([k, x]) => el("div", { class: "err" }, `${k}: ${x}`)));
        v.setExport(() => ({ name: `crpr_${c}`, header: ["agency", "date", "rating", "outlook", "source"], rows: [...d.ratings.map((r) => [r.agency, r.date, r.rating, r.outlook, r.source]), ...AG.flatMap(([k, n]) => (d.history[k] ?? []).map((x) => [n, x.date, x.rating, x.outlook, "countryeconomy.com"]))] }));
        v.status({ source: d.source, event: d.ratings.map((r) => r.date ?? "").sort().pop() || null, ingested: d.ingested_at ?? d.fetched_at, base: t("compilações públicas, não as agências", "public compilations, not the agencies"), badge: d.stale || Object.keys(d.errors).length ? "stale" : "fresh", badgeText: Object.keys(d.errors).length ? t("parcial", "partial") : t("atual", "fresh") });
      } catch (e) { fail(e, () => void one(c)); }
    }
    await (tail ? one(tail) : all());
  },
});
