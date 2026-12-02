// The Help Center's hero graphic: a ridgeline of seeded random-walk "price paths" fading towards the back, with a few
// vertical event markers and a dotted baseline. Drawn in SVG with the theme's accent colour (repaints with the theme
// because the colours are CSS variables).
const NS = "http://www.w3.org/2000/svg";
const el = (tag, attrs, style) => {
  const n = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs || {})) n.setAttribute(k, String(v));
  if (style) Object.assign(n.style, style);
  return n;
};
function rng(seed) { // mulberry32
  let a = seed >>> 0;
  return () => { a = (a + 0x6d2b79f5) >>> 0; let t = a; t = Math.imul(t ^ (t >>> 15), t | 1); t ^= t + Math.imul(t ^ (t >>> 7), t | 61); return ((t ^ (t >>> 14)) >>> 0) / 4294967296; };
}

export function heroArt({ width = 1200, height = 240, lines = 16, seed = 20261202 } = {}) {
  const r = rng(seed);
  const svg = el("svg", { viewBox: `0 0 ${width} ${height}`, preserveAspectRatio: "xMaxYMax slice", class: "hero-art", "aria-hidden": "true", focusable: "false" });
  const defs = el("defs");
  const fade = el("linearGradient", { id: "hero-fade", x1: "0", y1: "0", x2: "1", y2: "0" });
  fade.append(el("stop", { offset: "0" }, { stopColor: "var(--chart-accent)", stopOpacity: "0" }),
    el("stop", { offset: ".35" }, { stopColor: "var(--chart-accent)", stopOpacity: ".55" }),
    el("stop", { offset: "1" }, { stopColor: "var(--chart-accent)", stopOpacity: "1" }));
  defs.append(fade);
  svg.append(defs);

  // dotted baseline grid
  const grid = el("g", {}, { opacity: ".5" });
  for (let x = 0; x <= width; x += 24) for (let y = height - 60; y <= height; y += 20) {
    grid.append(el("circle", { cx: x, cy: y, r: 0.9 }, { fill: "var(--text-faint)" }));
  }
  svg.append(grid);

  const step = 8, n = Math.ceil(width / step) + 1;
  for (let k = 0; k < lines; k++) {
    const depth = k / (lines - 1);           // 0 = back, 1 = front
    const base = 40 + depth * (height - 90);  // lines further back sit higher
    const amp = 18 + depth * 46;
    let v = 0, drift = (r() - 0.45) * 0.6;
    const pts = [];
    for (let i = 0; i < n; i++) {
      const x = i * step;
      // calm on the left (where the title sits), livelier to the right
      const vol = 0.25 + 1.1 * Math.pow(x / width, 1.6);
      v += (r() - 0.5) * 2.2 * vol + drift * vol * 0.4;
      v *= 0.985;
      pts.push([x, base - Math.max(-0.6, Math.min(1.4, v / 9)) * amp]);
    }
    const d = "M" + pts.map((p) => p[0].toFixed(1) + " " + p[1].toFixed(1)).join(" L");
    // fill under the line with the page colour so nearer ridges hide farther ones
    svg.append(el("path", { d: d + ` L${width} ${height} L0 ${height} Z` }, { fill: "var(--bg-base)", opacity: String(0.55 + depth * 0.45) }));
    svg.append(el("path", { d, fill: "none", "stroke-width": (0.6 + depth * 1.1).toFixed(2), "stroke-linejoin": "round" },
      { stroke: "url(#hero-fade)", opacity: String(0.18 + depth * 0.75) }));
    if (k === lines - 1) {
      // event markers on the front line
      for (let j = 0; j < 7; j++) {
        const i = Math.floor(n * (0.45 + 0.52 * r()));
        const [x, y] = pts[Math.min(n - 1, i)];
        svg.append(el("line", { x1: x, y1: y + 4, x2: x, y2: height }, { stroke: "var(--chart-accent)", strokeWidth: "1", opacity: ".35", strokeDasharray: "2 3" }));
        svg.append(el("circle", { cx: x, cy: y, r: 2.4 }, { fill: "var(--chart-accent)" }));
      }
    }
  }
  return svg;
}
