import { pct, t } from "../format";
import { pickField } from "../screen";
import { el, fill } from "../ui";
import { loadHist } from "./chartdata";
import { premiums, type Point } from "./rv-core";

const metrics = [["BE051", "Fwd P/E"], ["PE_RATIO", "P/E"], ["PX_TO_BOOK_RATIO", "P/B"], ["EV_TO_T12M_EBITDA", "EV/EBITDA"]];
const ranges = ["3M", "6M", "1Y", "2Y", "5Y"];
const since = (months: number) => {
  const d = new Date();
  d.setUTCMonth(d.getUTCMonth() - months);
  return d.toISOString().slice(0, 10);
};

export function rvChart(host: HTMLElement, signal: AbortSignal, sec: string) {
  let field = metrics[0], period = 2, ids: string[] = [], request: AbortController | undefined;
  let points: ReturnType<typeof premiums> | undefined;
  const plot = el("div", {class: "rv-plot"});
  const controls = el("div", {class: "rv-controls"});
  const title = el("div", {class: "rv-title"});
  fill(host, title, controls, plot);
  signal.addEventListener("abort", () => request?.abort(), {once: true});

  function draw() {
    fill(title, sec + t(" Múltiplos · Prêmio sobre pares", " Multiples - Premium to Whole Firm Comps"));
    fill(controls, t("Indicador", "Metric"), pickField(field[1], () => metrics.map(m => ({
      label: m[1], checked: field === m, run: () => { field = m; void update(ids); },
    }))), el("span", {style: {flex: "1"}}), ...ranges.map((label, i) =>
      el("button", {class: i === period ? "active" : "", onclick: () => { period = i; draw(); }}, label)));
    if (!points) return fill(plot, t("Carregando dados...", "Loading Data..."));
    const start = since([3, 6, 12, 24, 60][period]);
    const rows = points.filter(p => p.date >= start);
    if (!rows.length) return fill(plot, t("Sem histórico comparável", "No matching history"));
    const values = rows.map(p => p.premium);
    const lo = Math.min(0, ...values), hi = Math.max(0, ...values);
    const y = (v: number) => 95 - (v - lo) * 88 / (hi - lo || 1);
    const first = Date.parse(rows[0].date), span = Date.parse(rows.at(-1)!.date) - first || 1;
    const x = (d: string) => 3 + (Date.parse(d) - first) * 394 / span;
    const ns = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(ns, "svg");
    svg.setAttribute("viewBox", "0 0 400 100");
    svg.setAttribute("preserveAspectRatio", "none");
    function line(coords: string, color: string) {
      const path = document.createElementNS(ns, "polyline");
      path.setAttribute("points", coords);
      path.setAttribute("fill", "none");
      path.setAttribute("stroke", color);
      path.setAttribute("vector-effect", "non-scaling-stroke");
      svg.append(path);
    }
    line(`0,${y(0)} 400,${y(0)}`, "#666");
    line(rows.map(r => x(r.date) + "," + y(r.premium)).join(" "), "#ffa52c");
    const label = el("span");
    const show = (r: typeof rows[number]) => {
      label.textContent = r.date + "   " + pct(r.premium, 2) + "   (" + r.count + "/" + (ids.length - 1) + ")";
    };
    show(rows.at(-1)!);
    svg.onpointermove = e => {
      const rect = svg.getBoundingClientRect();
      const pos = (e.clientX - rect.left) * 400 / rect.width;
      show(rows.reduce((a, b) => Math.abs(x(a.date) - pos) < Math.abs(x(b.date) - pos) ? a : b));
    };
    svg.onpointerleave = () => show(rows.at(-1)!);
    plot.replaceChildren(svg, label);
  }

  async function update(next: string[]) {
    ids = next;
    request?.abort();
    const ctrl = request = new AbortController();
    points = undefined;
    draw();
    const series: Point[][] = next.map(() => []);
    const sources = new Set<string>();
    let cursor = 0;
    async function worker() {
      while (!ctrl.signal.aborted && cursor < next.length) {
        const i = cursor++;
        try {
          const d = await loadHist(next[i], field[0], undefined, since(60), ctrl.signal);
          series[i] = d.points ?? [];
          sources.add([d.source, d.method && t(...d.method), d.note && t(...d.note)].filter(Boolean).join(" · "));
        } catch { /* A missing series does not invalidate the other peers. */ }
      }
    }
    await Promise.all(Array.from({length: Math.min(3, next.length)}, worker));
    if (ctrl.signal.aborted) return;
    plot.title = [...sources].join("\n");
    points = premiums(series[0] ?? [], series.slice(1));
    draw();
  }
  draw();
  return update;
}
