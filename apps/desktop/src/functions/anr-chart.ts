import { num, t } from "../format";
import { back, type Point } from "./anr-core";

export interface Month {
  month: string | null;
  strong_buy: number;
  buy: number;
  hold: number;
  sell: number;
  strong_sell: number;
  total: number;
}

export function plot(end: string, months: number, prices: Point[], targets: Point[], trend: Month[], targetLabel: string) {
  const start = months
    ? back(end, months)
    : [prices[0]?.date, targets[0]?.date, ...trend.map((m) => m.month && m.month + "-01"), back(end, 6)]
        .filter((s): s is string => !!s)
        .sort()[0];
  const visible = (p: Point) => p.date >= start && p.date <= end;
  const px = prices.filter(visible),
    tg = targets.filter(visible);
  const before = targets.filter((p) => p.date < start && p.date >= back(start, 12)).pop();
  if (before) tg.unshift({ date: start, value: before.value });
  const first = Date.parse(start),
    span = Date.parse(end) - first;
  const x = (day: string) => 20 + (544 * (Date.parse(day) - first)) / span;
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 600 182");
  svg.setAttribute("preserveAspectRatio", "none");
  svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", t("Recomendações, preço e alvo", "Ratings, price and target"));
  function add(tag: string, attrs: Record<string, string | number>, text?: string) {
    const item = document.createElementNS(svg.namespaceURI, tag);
    for (const [k, v] of Object.entries(attrs)) item.setAttribute(k, String(v));
    if (text) item.textContent = text;
    svg.append(item);
    return item;
  }
  const label = (x: number, y: number, s: string, fill = "#ddd") => add("text", { x, y, fill, "font-size": 8 }, s);
  const line = (d: string, stroke: string, fill = "none") =>
    add("path", { d, stroke, fill, "stroke-width": 1, "vector-effect": "non-scaling-stroke" });
  const vals = [...px, ...tg].map((p) => p.value);
  const low = vals.length ? Math.min(...vals) : 0,
    high = vals.length ? Math.max(...vals) : 1;
  const y = (v: number) => 111 - (100 * (v - low)) / (high - low || 1);
  for (let i = 0; i <= 5; i++) {
    line("M20 " + (11 + i * 20) + "H564", "#252525");
    if (vals.length) label(567, 14 + i * 20, num(high - ((high - low) * i) / 5, 1));
    label(1, 14 + i * 20, String(100 - i * 20));
  }
  for (let i = 0; i <= 10; i++) {
    const xx = 20 + i * 54.4;
    line("M" + xx + " 4V168", "#191919");
    const day = new Date(first + (span * i) / 10).toISOString();
    label(xx - 10, 179, day.slice(5, 7) + "/" + day.slice(2, 4));
  }
  const width = Math.min(65, (544 * 86400000 * 24) / span);
  for (const m of trend) {
    if (!m.month || !m.total || m.month < start.slice(0, 7) || m.month > end.slice(0, 7)) continue;
    const xx = Math.max(20, Math.min(564 - width, x(m.month + "-01") + width * 0.1));
    let bottom = 111;
    const counts = [m.buy + m.strong_buy, m.hold, m.sell + m.strong_sell];
    counts.forEach((n, i) => {
      const h = (100 * n) / m.total;
      bottom -= h;
      const bar = add("rect", { x: xx, y: bottom, width, height: h, fill: ["#008229", "#baae62", "#ac1132"][i] });
      const tip = document.createElementNS(svg.namespaceURI, "title");
      tip.textContent = m.month + " · " + counts.join(" / ") + " · " + [m.strong_buy, m.buy, m.hold, m.sell, m.strong_sell].join(" / ");
      bar.append(tip);
    });
  }
  const path = (pts: Point[], fy = y) => pts.map((p, i) => (i ? "L" : "M") + x(p.date).toFixed(2) + " " + fy(p.value).toFixed(2)).join("");
  for (const [pts, color] of [
    [tg, "#eee"],
    [px, "#e4c941"],
  ] as const) {
    if (!pts.length) continue;
    if (pts === tg) {
      // A new target takes effect on its publication date.
      line(tg.map((p, i) => (i ? "H" + x(p.date) + "V" + y(p.value) : "M" + x(p.date) + " " + y(p.value))).join(""), color);
    } else line(path(pts), color);
    const last = pts[pts.length - 1];
    add("circle", { cx: x(last.date), cy: y(last.value), r: 2, fill: color });
  }
  line("M20 119H564M20 168H564", "#555");
  let j = 0;
  const spread: Point[] = [];
  for (const p of px) {
    while (j < targets.length && targets[j].date <= p.date) j++;
    if (j && targets[j - 1].date >= back(p.date, 12)) spread.push({ date: p.date, value: targets[j - 1].value - p.value });
  }
  const diff = spread.map((p) => p.value),
    mn = Math.min(0, ...diff),
    mx = Math.max(0, ...diff);
  const sy = (v: number) => 166 - (42 * (v - mn)) / (mx - mn || 1);
  if (spread.length) line(path(spread, sy) + "V" + sy(0) + "H" + x(spread[0].date) + "Z", "#239844", "#006925");
  label(24, 130, t("Spread (Alvo − Preço)", "Price Spread (Tgt − Px)") + "  " + (diff.length ? num(diff[diff.length - 1], 2) : "—"));
  add("rect", { x: 21, y: 3, width: 84, height: 46, fill: "#000", "fill-opacity": 0.73 });
  [targetLabel, t("Preço", "Price"), t("Compra", "Buy"), t("Neutro", "Hold"), t("Venda", "Sell")].forEach((s, i) => {
    const color = ["#eee", "#e4c941", "#008229", "#baae62", "#ac1132"][i];
    add("rect", { x: 24, y: 6 + i * 9, width: 5, height: 5, fill: color });
    label(31, 11 + i * 9, s);
  });
  return svg;
}
