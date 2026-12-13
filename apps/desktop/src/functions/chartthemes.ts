// Chart themes (96) Actions → Themes): the seven presets (the terminal's six and Gradient), the user's own (custom: created here) and the ones
// received as a file (a theme exported from another computer). A theme colours the plot, the main line or the candles, the
// volume and the deviation lines; the rest of the screen keeps the workspace theme. Stored in pbb.chart.themes; the default
// one in pbb.chart.theme; a chart's own in its THEME: tail. The preview draws the chart that is open, not a sample.
import { cssVar } from "../design/theme";
import { t } from "../format";
import { load, save } from "../state";
import type { View } from "../types";
import { el, toast } from "../ui";
import { chartDefaults } from "./chartdefaults";
import { devFactors } from "./chart-core";
import { MOUNTAIN, chartDialog, toHex } from "./charttools";
import { lcAlpha } from "./studies";

export interface ChartTheme {
  background: string; grid: string; ink: string; areaTop: string; areaBottom: string; axis: string;
  /** The plot's bottom colour: a vertical gradient from `background` (flat when absent). */
  background2?: string;
  /** Candles, volume and deviation lines: the workspace's when absent (the presets). */
  up?: string; down?: string; volume?: string; band?: string;
  /** The terminal look only: fine dots and a grey rule between panes. */
  gridStyle?: number; separator?: string;
}
const PRESETS: Record<string, ChartTheme> = {
  Charcoal: { background: "#10161d", grid: "#263442", ink: "#eef6ff", areaTop: "rgba(44, 108, 161, 0.54)", areaBottom: "rgba(12, 37, 59, 0.23)", axis: "#b0bdcb" },
  Blue: { background: "#071a31", grid: "#19314b", ink: "#cfeaff", areaTop: "rgba(28, 112, 210, 0.64)", areaBottom: "rgba(16, 52, 92, 0.25)", axis: "#acd2ef" },
  "Light Blue": { background: "#e0edf8", grid: "#bdcfde", ink: "#143b67", areaTop: "rgba(65, 138, 210, 0.52)", areaBottom: "rgba(116, 179, 231, 0.15)", axis: "#304e69" },
  Grey: { background: "#282a2d", grid: "#3f444a", ink: "#e8e9eb", areaTop: "rgba(143, 152, 164, 0.48)", areaBottom: "rgba(90, 101, 117, 0.13)", axis: "#c3c6cb" },
  White: { background: "#fafbfd", grid: "#e1e5ea", ink: "#1d3c5c", areaTop: "rgba(76, 132, 193, 0.42)", areaBottom: "rgba(125, 170, 219, 0.12)", axis: "#485b6d" },
  "Black and White": { background: "#000000", grid: "#252525", ink: "#ffffff", areaTop: "rgba(200, 200, 200, 0.24)", areaBottom: "rgba(200, 200, 200, 0.04)", axis: "#cccccc" },
  Gradient: { background: "#2b3640", background2: "#000000", grid: "#5f6873", ink: "#ffffff", areaTop: "rgba(255, 255, 255, 0.20)", areaBottom: "rgba(255, 255, 255, 0.02)", axis: "#d8dde3" },
};
interface Stored { custom: Record<string, ChartTheme>; received: Record<string, ChartTheme> }
const stored = (): Stored => ({ custom: {}, received: {}, ...load<Partial<Stored>>("pbb.chart.themes", {}) });
const all = (): Record<string, ChartTheme> => ({ ...stored().received, ...stored().custom, ...PRESETS });
const slug = (name: string) => name.toUpperCase().replace(/\s+/g, "_");

/** The theme of a chart with none chosen: the terminal's own screen, in both workspace themes. A line or area colour set in
 *  the chart defaults still wins. WORKSPACE (a choice in the dialog) is the workspace theme's own colours. */
const WORKSPACE = "WORKSPACE";
function terminal(): ChartTheme {
  const d = chartDefaults();
  return { background: "#000000", grid: "#4a505a", gridStyle: 4, separator: "#3d444a", axis: "#b8bcc4", ink: d.lineColor || "#c9d2e2",
    areaTop: d.areaColor ? lcAlpha(d.areaColor, 0.5) : "#032041", areaBottom: d.areaColor ? lcAlpha(d.areaColor, 0.12) : "#032041", volume: "#8196b2" };
}

const nameOf = (tails: string[]): string => {
  const local = tails.find((x) => x.startsWith("THEME:"))?.slice(6);
  if (local === "BASE") return "";
  if (local === WORKSPACE) return WORKSPACE;
  const own = local ? Object.keys(all()).find((k) => slug(k) === local) : undefined;
  return own ?? load<string>("pbb.chart.theme", "");
};
/** Save As keeps the current chart palette unless the user requests the default. */
export const chartThemeTail = (tails: string[]) => "THEME:" + (slug(nameOf(tails)) || "BASE");
export const chartTheme = (tails: string[]): ChartTheme | undefined => {
  const name = nameOf(tails);
  return name === WORKSPACE ? undefined : all()[name] ?? terminal();
};

const FIELDS: [key: keyof ChartTheme, pt: string, en: string][] = [["background", "Fundo", "Background"], ["background2", "Fundo (embaixo)", "Background (bottom)"], ["grid", "Grade", "Grid"], ["axis", "Texto dos eixos", "Axis text"],
  ["ink", "Linha principal", "Main line"], ["up", "Candle de alta", "Up candle"], ["down", "Candle de baixa", "Down candle"], ["volume", "Volume", "Volume"], ["band", "Linhas de desvio", "Deviation lines"]];
const HEX = /^#[0-9a-f]{6}$/i;
/** A theme read from a file: what is not a colour is refused. */
function readTheme(x: any): ChartTheme | null {
  if (!x || !["background", "grid", "ink", "axis"].every((k) => HEX.test(x[k]))) return null;
  const opt = (k: string) => (HEX.test(x[k] ?? "") ? { [k]: x[k] } : {});
  return { background: x.background, grid: x.grid, ink: x.ink, axis: x.axis, areaTop: lcAlpha(x.ink, 0.4), areaBottom: lcAlpha(x.ink, 0.08),
    ...(x.background2 !== x.background ? opt("background2") : {}), ...opt("up"), ...opt("down"), ...opt("volume"), ...opt("band") };
}

export interface ThemePreview { label: string; points: number[]; color?: string; pane?: number }

export function showChartThemes(v: View, series: () => ThemePreview[]) {
  let chosen = nameOf(v.ctx.tails);
  if (chosen && chosen !== WORKSPACE && !all()[chosen]) chosen = "";
  const list = el("nav", { "aria-label": t("Temas do gráfico", "Chart themes") });
  const preview = el("canvas", { width: 480, height: 280, "aria-label": t("Prévia do tema", "Theme preview"), role: "img" });
  const editor = el("div", { class: "gp-theme-edit", hidden: true });
  const base = (): ChartTheme => ({ background: cssVar("--chart-bg"), grid: cssVar("--chart-grid") || cssVar("--chart-dots"), ink: cssVar("--chart-line"), axis: cssVar("--chart-axis"),
    areaTop: MOUNTAIN.topColor, areaBottom: MOUNTAIN.bottomColor });
  const draw = (c: ChartTheme) => {
    const ctx = preview.getContext("2d");
    if (!ctx) return;
    const W = preview.width, H = preview.height, axisW = 44;
    const bg = ctx.createLinearGradient(0, 0, 0, H);
    bg.addColorStop(0, c.background);
    bg.addColorStop(1, c.background2 ?? c.background);
    ctx.fillStyle = bg;
    ctx.fillRect(0, 0, W, H);
    const items = series().filter((s) => s.points.length > 1);
    const panes = [...new Set(items.map((s) => s.pane ?? 0))].sort();
    const heights = panes.length > 1 ? [H * 0.62, H * 0.38] : [H];
    if (!items.length) {
      ctx.fillStyle = c.axis;
      ctx.fillText(t("Abra um gráfico para ver a prévia", "Open a chart to see the preview"), 16, 24);
      return;
    }
    let top = 0;
    panes.slice(0, 2).forEach((pane, p) => {
      const h = heights[p], rows = items.filter((s) => (s.pane ?? 0) === pane);
      const vals = rows.flatMap((s) => s.points), lo = Math.min(...vals), hi = Math.max(...vals), span = hi - lo || 1;
      const X = (i: number, n: number) => 4 + (i / (n - 1)) * (W - axisW - 8), Y = (x: number) => top + 14 + (1 - (x - lo) / span) * (h - 28);
      ctx.strokeStyle = c.grid;
      ctx.lineWidth = 1;
      ctx.setLineDash([1, 3]);
      ctx.beginPath();
      for (let x = 48; x < W - axisW; x += 58) { ctx.moveTo(x, top); ctx.lineTo(x, top + h); }
      for (let k = 0; k < 4; k++) { const y = top + 14 + (k / 3) * (h - 28); ctx.moveTo(0, y); ctx.lineTo(W - axisW, y); }
      ctx.stroke();
      ctx.setLineDash([]);
      ctx.fillStyle = c.axis;
      ctx.font = "10px sans-serif";
      for (let k = 0; k < 4; k++) ctx.fillText((hi - (k / 3) * span).toPrecision(5).replace(/\.?0+$/, ""), W - axisW + 4, top + 17 + (k / 3) * (h - 28));
      rows.forEach((s, j) => {
        const n = s.points.length;
        const trace = () => s.points.forEach((x, i) => (i ? ctx.lineTo(X(i, n), Y(x)) : ctx.moveTo(X(0, n), Y(x))));
        if (!p && !j) {
          const g = ctx.createLinearGradient(0, top, 0, top + h);
          g.addColorStop(0, c.areaTop);
          g.addColorStop(1, c.areaBottom);
          ctx.beginPath();
          trace();
          ctx.lineTo(X(n - 1, n), top + h);
          ctx.lineTo(X(0, n), top + h);
          ctx.closePath();
          ctx.fillStyle = g;
          ctx.fill();
        }
        ctx.beginPath();
        trace();
        ctx.strokeStyle = !p && !j ? c.ink : s.color ?? c.axis;
        ctx.lineWidth = 1.3;
        ctx.stroke();
        ctx.fillStyle = !p && !j ? c.ink : s.color ?? c.axis;
        ctx.fillRect(8, top + 8 + j * 13, 7, 7);
        ctx.fillStyle = c.axis;
        ctx.fillText(s.label, 20, top + 15 + j * 13);
        // The deviation lines of the chart, in the theme's own band colour.
        if (!p && !j && v.ctx.tails.some((x) => x.startsWith("DEV:"))) {
          const mean = s.points.reduce((a, b) => a + b, 0) / n, sd = Math.sqrt(s.points.reduce((a, b) => a + (b - mean) ** 2, 0) / n);
          ctx.strokeStyle = c.band ?? chartDefaults().bandColor;
          for (const f of [0, ...devFactors(v.ctx.tails, [1, 2]).flatMap((x) => [x, -x])]) {
            const y = Y(mean + f * sd);
            ctx.setLineDash(f ? [4, 3] : []);
            ctx.beginPath();
            ctx.moveTo(0, y);
            ctx.lineTo(W - axisW, y);
            ctx.stroke();
          }
          ctx.setLineDash([]);
        }
      });
      top += h;
    });
  };
  const themeNow = () => (chosen === WORKSPACE ? base() : all()[chosen] ?? terminal());
  const pick = (name: string) => { chosen = name; editor.hidden = true; render(); };
  const item = (name: string, label = name) => el("button", { type: "button", "aria-pressed": String(chosen === name), onclick: () => pick(name) }, label);
  const group = (title: string, open: boolean, kids: (HTMLElement | null)[]) => el("details", { open }, el("summary", {}, title), ...kids);
  const render = () => {
    const s = stored();
    const custom = Object.keys(s.custom), got = Object.keys(s.received);
    list.replaceChildren(
      group(t("Predefinidos", "Preset"), true, [item("", t("Terminal (padrão)", "Terminal (default)")), item(WORKSPACE, t("Tema da área de trabalho", "Workspace theme")), ...Object.keys(PRESETS).map((x) => item(x))]),
      group(t("Personalizados", "Custom"), custom.length > 0, custom.length ? custom.map((x) => item(x)) : [el("p", {}, t("Nenhum: use Novo tema.", "None: use New theme."))]),
      group(t("Recebidos", "Received"), got.length > 0, got.length ? got.map((x) => item(x)) : [el("p", {}, t("Nenhum: use Importar.", "None: use Import."))]));
    draw(themeNow());
    const own = custom.includes(chosen) || got.includes(chosen);
    for (const b of [delBtn, expBtn]) b.disabled = !own;
    edBtn.disabled = !custom.includes(chosen);
  };
  /** Editor of a custom theme: name and one colour per element, seen at once in the preview. */
  const edit = (name?: string) => {
    const from = name ? stored().custom[name] : themeNow();
    const hex = (c: string | undefined, dflt: string) => toHex(c || dflt);
    const start: Record<string, string> = { background: hex(from.background, cssVar("--chart-bg")), background2: hex(from.background2 ?? from.background, cssVar("--chart-bg")), grid: hex(from.grid, cssVar("--chart-dots")), axis: hex(from.axis, cssVar("--chart-axis")),
      ink: hex(from.ink, cssVar("--chart-line")), up: hex(from.up, cssVar("--chart-candle-up")), down: hex(from.down, cssVar("--chart-candle-down")),
      volume: hex(from.volume, cssVar("--chart-volume")), band: hex(from.band, chartDefaults().bandColor) };
    const title = el("input", { class: "gp-field", maxlength: 24, value: name ?? "", placeholder: t("Nome do tema", "Theme name"), "aria-label": t("Nome do tema", "Theme name") });
    const inputs = FIELDS.map(([k, pt, en]) => {
      const i = el("input", { type: "color", value: start[k], "aria-label": t(pt, en), oninput: () => { const x = readTheme(value()); if (x) draw(x); } });
      return { k, i, row: el("label", {}, i, el("span", {}, t(pt, en))) };
    });
    const value = () => Object.fromEntries(inputs.map((x) => [x.k, x.i.value]));
    // A flat background stays flat while its colour is picked: the bottom follows the top until it is set apart.
    const [topIn, bottomIn] = ["background", "background2"].map((k) => inputs.find((x) => x.k === k)!.i);
    let last = topIn.value;
    topIn.addEventListener("input", () => {
      if (bottomIn.value === last) bottomIn.value = topIn.value;
      last = topIn.value;
      const x = readTheme(value());
      if (x) draw(x);
    });
    const note = el("span", { role: "status" });
    editor.replaceChildren(title, ...inputs.map((x) => x.row), el("button", { type: "button", onclick: () => {
      const n = title.value.trim(), th = readTheme(value());
      if (!n || Object.keys(PRESETS).some((p) => slug(p) === slug(n))) { note.textContent = t("Dê um nome que não seja de um tema predefinido.", "Give a name that is not a preset's."); return; }
      if (!th) return;
      const s = stored();
      if (name && name !== n) delete s.custom[name];
      save("pbb.chart.themes", { ...s, custom: { ...s.custom, [n]: th } });
      pick(n);
    } }, t("Salvar tema", "Save theme")), note);
    editor.hidden = false;
    title.focus();
  };
  const small = (label: string, run: () => void) => el("button", { type: "button", class: "gp-mini", onclick: run }, label);
  const file = el("input", { type: "file", accept: "application/json,.json", hidden: true, onchange: async () => {
    const f = file.files?.[0];
    file.value = "";
    if (!f) return;
    try {
      const x = JSON.parse(await f.text()), th = readTheme(x.theme ?? x);
      if (!th) throw new Error();
      const n = String(x.name ?? f.name.replace(/\.json$/i, "")).slice(0, 24);
      const s = stored();
      save("pbb.chart.themes", { ...s, received: { ...s.received, [n]: th } });
      pick(n);
    } catch { toast(t("O arquivo não é um tema de gráfico", "The file is not a chart theme")); }
  } });
  const edBtn = small(t("Editar", "Edit"), () => edit(chosen));
  const delBtn = small(t("Excluir", "Delete"), () => {
    const s = stored();
    delete s.custom[chosen];
    delete s.received[chosen];
    save("pbb.chart.themes", s);
    if (load("pbb.chart.theme", "") === chosen) save("pbb.chart.theme", "");
    pick("");
  });
  const expBtn = small(t("Exportar", "Export"), () => {
    const a = el("a", { href: URL.createObjectURL(new Blob([JSON.stringify({ name: chosen, theme: all()[chosen] }, null, 1)], { type: "application/json" })), download: `theme-${slug(chosen).toLowerCase()}.json` });
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  });
  render();
  const apply = () => {
    close();
    const tail = `THEME:${chosen ? slug(chosen) : "BASE"}`;
    v.retail([...v.ctx.tails.filter((x) => !x.startsWith("THEME:")), tail]);
  };
  const left = el("div", { class: "gp-theme-left" }, list, el("div", { class: "gp-minis" }, small(t("Novo tema", "New theme"), () => edit()), edBtn, delBtn, expBtn, small(t("Importar", "Import"), () => file.click()), file));
  const close = chartDialog(v, t("Selecione um tema", "Select a theme"), el("div", { class: "gp-dialog-grid gp-themes" }, left,
    el("div", { class: "gp-preview" }, el("h3", {}, t("Prévia do tema", "Theme Preview")), preview, editor)), [
    el("button", { type: "button", onclick: () => { save("pbb.chart.theme", chosen); apply(); } }, t("Definir como padrão", "Set As Default")),
    el("button", { type: "button", onclick: apply }, t("Aplicar", "Apply")),
  ]);
}
