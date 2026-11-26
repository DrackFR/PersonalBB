// Appearance and workspace preferences (user captures, 2026-11-12): widget style, corners, font, widget tab colour and shape,
// colour themes (built-ins + the user's custom copies with a colour editor), and the workspace options (double-click
// to fullscreen, snap windows to grid, grid size). The values live in `settings` (state.ts); applyAppearance() turns
// them into attributes / variables on <html> that appearance.css and kit.css read, so CSS restyles every widget at once.
// Every window applies them at load (main.ts imports this module) and follows a change made in another window (the
// settings window) through the "storage" event. The rows themselves are drawn by settingsdialog.ts (Geral).
import "./appearance.css";
import { THEME_SET, setTheme, type Theme } from "./design/theme";
import { FONTS_CHANGED, fontAvailable, resetFont, roleFont, useSystemFont } from "./fonts";
import { t } from "./format";
import { svgIcon } from "./shell/topbar";
import { saveSettings, settings, type Settings } from "./state";
import { el } from "./ui";

export type WidgetStyle = NonNullable<Settings["widgetStyle"]>;
export type TabShape = NonNullable<Settings["tabShape"]>;
type L = [string, string];

// ---------------------------------------------------------------------------------------------------------------- data
export const WIDGET_STYLES: [WidgetStyle, L][] = [
  ["current", ["Atual", "Current"]],
  ["quiet", ["Seções discretas", "Quiet sections"]],
  ["sheet", ["Folha única", "Single sheet"]],
];

export const TAB_SHAPES: [TabShape, L][] = [
  ["folder", ["Bloomberg — borda inclinada (padrão)", "Bloomberg — slanted edge (Default)"]],
  ["rounded", ["Segue os cantos", "Follows the corners"]],
  ["cut", ["Canto cortado", "Cut corner"]],
  ["square", ["Reto", "Square"]],
  ["pill", ["Pílula", "Pill"]],
  ["underline", ["Sublinhado", "Underline"]],
];

/** Selected-tab fills: [dark theme, light theme], white text on every one; "bloomberg" = the terminal's light grey with
 *  black text (kit.css, no override). */
export const TAB_COLORS: { id: string; label: L; fill?: [string, string] }[] = [
  { id: "bloomberg", label: ["Bloomberg — cinza-claro (padrão)", "Bloomberg — light grey (Default)"] },
  { id: "blue", label: ["Azul", "Blue"], fill: ["var(--accent-fill)", "var(--accent-fill)"] },
  { id: "green", label: ["Verde", "Green"], fill: ["#1f8a5b", "#137a4f"] },
  { id: "teal", label: ["Turquesa", "Teal"], fill: ["#13827f", "#0d7370"] },
  { id: "purple", label: ["Roxo", "Purple"], fill: ["#7448c8", "#6a3fc0"] },
  { id: "amber", label: ["Âmbar", "Amber"], fill: ["#a8690c", "#935a00"] },
  { id: "red", label: ["Vermelho", "Red"], fill: ["#b8343a", "#b3262b"] },
  { id: "grey", label: ["Cinza", "Grey"], fill: ["#4a4a4a", "#5f5f5b"] },
];

/** The editable colours of a theme and the token each one sets (the dependent tokens are derived in themeCss). */
export const COLOR_KEYS: { key: string; label: L; token: string }[] = [
  { key: "desk", label: ["Mesa (fundo)", "Desk"], token: "--bg-desk" },
  { key: "base", label: ["Janela", "Window"], token: "--bg-base" },
  { key: "panel", label: ["Painel", "Panel"], token: "--bg-panel" },
  { key: "raised", label: ["Cabeçalhos e menus", "Headers and menus"], token: "--bg-raised" },
  { key: "border", label: ["Linhas", "Lines"], token: "--border" },
  { key: "text", label: ["Texto", "Text"], token: "--text-primary" },
  { key: "muted", label: ["Texto secundário", "Muted text"], token: "--text-muted" },
  { key: "accent", label: ["Destaque", "Accent"], token: "--accent" },
  { key: "up", label: ["Alta", "Up"], token: "--up" },
  { key: "down", label: ["Baixa", "Down"], token: "--down" },
];

export interface ColorTheme { id: string; name: string; base: Theme; colors: Record<string, string>; builtin?: boolean }

/** Built-in colour themes. "default" is the plain dark / light design (follows the theme toggle); each other one is
 *  built on one base and switching it on switches the theme to that base. */
export const BUILTIN_THEMES: ColorTheme[] = [
  { id: "default", name: "PersonalBB", base: "dark", colors: {}, builtin: true },
  { id: "midnight", name: "Midnight", base: "dark", builtin: true, colors: {
    desk: "#1a2130", base: "#0b1018", panel: "#0f1622", raised: "#162030", border: "#213048", text: "#dfe6f0", muted: "#8692a6",
    accent: "#5fa8ff", up: "#3fbf8a", down: "#f0606a" } },
  { id: "graphite", name: "Graphite", base: "dark", builtin: true, colors: {
    desk: "#383838", base: "#161616", panel: "#1d1d1d", raised: "#252525", border: "#333333", text: "#ececec", muted: "#999999",
    accent: "#e0a63c", up: "#3fb27f", down: "#ef5257" } },
  { id: "forest", name: "Forest", base: "dark", builtin: true, colors: {
    desk: "#1d2823", base: "#0d1411", panel: "#111a16", raised: "#17231d", border: "#24332c", text: "#e2ebe6", muted: "#89998f",
    accent: "#4cc38a", up: "#4cc38a", down: "#e5675f" } },
  { id: "contrast", name: "High contrast", base: "dark", builtin: true, colors: {
    desk: "#1a1a1a", base: "#000000", panel: "#000000", raised: "#121212", border: "#4d4d4d", text: "#ffffff", muted: "#bdbdbd",
    accent: "#6cb2ff", up: "#3ddc84", down: "#ff5c5c" } },
  { id: "paper", name: "Paper", base: "light", builtin: true, colors: {
    desk: "#d6d1c4", base: "#ebe7dd", panel: "#fbf9f4", raised: "#f2eee5", border: "#ddd7ca", text: "#222019", muted: "#6a6559",
    accent: "#2a5db0", up: "#17804f", down: "#c0392b" } },
];

// ---------------------------------------------------------------------------------------------------------- the state
const customs = (): ColorTheme[] => (Array.isArray(settings.customThemes) ? settings.customThemes : []);
export const allThemes = (): ColorTheme[] => [...BUILTIN_THEMES, ...customs()];
/** The active colour theme ("default" when unset or unknown). */
export function activeTheme(): ColorTheme {
  return allThemes().find((x) => x.id === settings.colorTheme) ?? BUILTIN_THEMES[0];
}
const isDefault = (th: ColorTheme) => th.id === "default";

const root = () => document.documentElement;
let styleEl: HTMLStyleElement | null = null;

type Rgba = [number, number, number, number];
/** "#rgb" / "#rrggbb" / "rgb(…)" / "rgba(…)" / "transparent" → [r, g, b, a]; null for anything else (var(), names…). */
function parseColor(s: string): Rgba | null {
  const x = s.trim().toLowerCase();
  if (x === "transparent") return [0, 0, 0, 0];
  const h = /^#([0-9a-f]{3}|[0-9a-f]{6})$/.exec(x);
  if (h) {
    const n = parseInt(h[1].length === 3 ? [...h[1]].map((d) => d + d).join("") : h[1], 16);
    return [n >> 16, (n >> 8) & 255, n & 255, 1];
  }
  const m = /^rgba?\(\s*([\d.]+)[\s,]+([\d.]+)[\s,]+([\d.]+)(?:\s*[,/]\s*([\d.]+)(%?))?\s*\)$/.exec(x);
  if (!m) return null;
  const a = m[4] === undefined ? 1 : Number(m[4]) / (m[5] ? 100 : 1);
  return [Number(m[1]), Number(m[2]), Number(m[3]), Math.min(1, Math.max(0, a))];
}

/** CSS `color-mix(in srgb, a pa%, b)` worked out to a plain colour (#rrggbb when opaque, else rgba()), with the same
 *  premultiplied-alpha arithmetic as the browser; falls back to the color-mix() string when an input is not a literal
 *  colour. Plain values are what lightweight-charts can parse (see themeCss). */
export function mixColor(a: string, pa: number, b: string): string {
  const ca = parseColor(a), cb = parseColor(b);
  if (!ca || !cb) return `color-mix(in srgb, ${a} ${pa}%, ${b})`;
  const p = pa / 100, q = 1 - p;
  const alpha = ca[3] * p + cb[3] * q;
  if (alpha <= 0) return "rgba(0, 0, 0, 0)";
  const ch = (i: number) => Math.round(Math.min(255, Math.max(0, (ca[i] * ca[3] * p + cb[i] * cb[3] * q) / alpha)));
  const [r, g, bl] = [ch(0), ch(1), ch(2)];
  if (alpha >= 0.9995) return `#${[r, g, bl].map((n) => n.toString(16).padStart(2, "0")).join("")}`;
  return `rgba(${r}, ${g}, ${bl}, ${Math.round(alpha * 1000) / 1000})`;
}

/** CSS for a colour theme: the edited tokens and the ones that follow them, scoped to the theme's base (a page that
 *  forces the other theme, such as a tear sheet, keeps the plain tokens). Up / down yield to the colour-blind palette. */
function themeCss(th: ColorTheme): string {
  const c = th.colors;
  if (isDefault(th) || !Object.keys(c).length) return "";
  const v: string[] = [], dir: string[] = [];
  const set = (tok: string, val: string, list = v) => list.push(`${tok}: ${val};`);
  const light = th.base === "light";
  // The derived tokens are written as plain #rrggbb / rgba() whenever both inputs are known colours: lightweight-charts
  // parses every colour it is given through getComputedStyle, which turns color-mix() into "color(srgb …)" — a string
  // it rejects ("Failed to parse color"), so a theme that fed it --chart-volume-up / --text-secondary / --border-strong
  // as color-mix() left every price chart black. A colour the theme does not set stays a var() and keeps color-mix().
  const panel = c.panel ?? "var(--bg-panel)", text = c.text ?? "var(--text-primary)";
  const border = c.border ?? "var(--border)", base = c.base ?? "var(--bg-base)";
  if (c.desk) set("--bg-desk", c.desk);
  if (c.base) { set("--bg-base", c.base); set("--bg-topbar", mixColor(base, 55, panel)); }
  if (c.panel) {
    set("--bg-panel", c.panel); set("--chart-bg", c.panel); set("--field-bg", c.panel);
    set("--bg-sunken", mixColor(panel, 70, base));
  }
  if (c.panel || c.text) {
    set("--bg-hover", mixColor(panel, 93, text));
    set("--bg-active", mixColor(panel, 86, text));
    set("--btn", mixColor(panel, 92, text));
    set("--btn-hover", mixColor(panel, 85, text));
    set("--seg", mixColor(panel, 88, text));
  }
  if (c.raised) { set("--bg-raised", c.raised); set("--hdr", c.raised); }
  if (c.border) {
    set("--border", c.border); set("--chart-grid", c.border); set("--chart-dots", c.border);
    set("--border-faint", mixColor(border, 55, panel));
    const strong = mixColor(border, 78, text);
    set("--border-strong", strong);
    set("--field-border", strong); set("--switch-off", strong);
  }
  if (c.text) {
    set("--text-primary", c.text); set("--chart-line", c.text); set("--field-text", c.text);
    const secondary = mixColor(text, 74, panel);
    set("--text-secondary", secondary);
    set("--seg-text", secondary); set("--btn-text", mixColor(text, 92, panel));
  }
  if (c.muted) {
    set("--text-muted", c.muted); set("--hdr-text", c.muted); set("--chart-axis", c.muted);
    const faint = mixColor(c.muted, 60, panel);
    set("--text-faint", faint); set("--field-ph", faint);
  }
  if (c.accent) {
    set("--accent", c.accent); set("--focus", c.accent); set("--info", c.accent); set("--chart-accent", c.accent);
    const fill = light ? c.accent : mixColor(c.accent, 72, "#000");
    set("--accent-fill", fill);
    set("--accent-fill-hover", mixColor(fill, 86, light ? "#000" : "#fff"));
    set("--accent-soft", mixColor(c.accent, 14, "transparent"));
  }
  if (c.up) {
    set("--up", c.up, dir); set("--up-soft", mixColor(c.up, 16, "transparent"), dir); set("--chart-candle-up", c.up, dir);
    set("--heat-up", mixColor(c.up, 72, "#000"), dir);
  }
  if (c.down) {
    set("--down", c.down, dir); set("--down-soft", mixColor(c.down, 16, "transparent"), dir);
    set("--heat-down", mixColor(c.down, 76, "#000"), dir);
    set("--chart-candle-down", c.down, dir);
  }
  const sel = `html:root[data-theme="${th.base}"]`;
  return `${sel} { ${v.join(" ")} }\n${dir.length ? `${sel}:not([data-palette="cb"]) { ${dir.join(" ")} }` : ""}`;
}

/** The selected-tab colour as variables (both themes in one rule set; nothing for the default grey). */
function tabCss(): string {
  const c = TAB_COLORS.find((x) => x.id === settings.tabColor);
  if (!c?.fill) return "";
  const rule = (theme: Theme, fill: string) =>
    `html:root[data-theme="${theme}"] { --tab-fill: ${fill}; --tab-fill-hover: color-mix(in srgb, ${fill} 88%, #fff); --on-tab: #ffffff; }`;
  return `${rule("dark", c.fill[0])}\n${rule("light", c.fill[1])}`;
}

/** Applies every appearance / workspace setting to this window. */
export function applyAppearance() {
  const r = root();
  const ws = settings.widgetStyle ?? "current";
  if (ws === "current") delete r.dataset.widgetStyle; else r.dataset.widgetStyle = ws;
  const shape = settings.tabShape ?? "folder";
  if (shape === "folder") delete r.dataset.tabShape; else r.dataset.tabShape = shape;
  r.dataset.corners = settings.corners === "rounded" ? "rounded" : "square"; // square unless the user chose rounded
  if (settings.density === "compact" || settings.density === "comfortable") r.dataset.density = settings.density; else delete r.dataset.density;
  if (settings.proseFont === false) r.dataset.prose = "mono"; else delete r.dataset.prose;
  if (settings.tickFlash === false) r.dataset.tickFlash = "off"; else delete r.dataset.tickFlash;
  const css = [tabCss(), themeCss(activeTheme())].filter(Boolean).join("\n");
  if (css) {
    if (!styleEl) { styleEl = el("style", { id: "pbb-appearance" }); document.head.append(styleEl); }
    if (styleEl.textContent !== css) styleEl.textContent = css;
  } else styleEl?.remove(), (styleEl = null);
  const grid = gridSize();
  r.style.setProperty("--grid-size", `${grid}px`);
  const fs = fontScale();
  if (fs === 100) r.style.removeProperty("--fs-scale"); else r.style.setProperty("--fs-scale", String(fs / 100));
  // The dots only show where they are far enough apart to read as a grid.
  document.body?.classList.toggle("grid-snap", !!settings.gridSnap && grid >= 6);
}

export const gridSize = () => Math.min(GRID_MAX, Math.max(GRID_MIN, Math.round(Number(settings.gridSize) || 5)));
export const GRID_MIN = 2, GRID_MAX = 50;
/** Overall font size, percent of the design sizes (Settings → Geral). */
export const FONT_SCALES = [80, 90, 100, 110, 120, 135, 150];
export const fontScale = () => { const n = Math.round(Number(settings.fontScale) || 100); return Math.min(150, Math.max(80, n)); };

/** Save + apply (the rows call this after changing `settings`). */
function commit() {
  saveSettings();
  applyAppearance();
}

// Theme toggled (top bar, :theme, Geral): a colour theme built on the other base gives way to the default.
window.addEventListener(THEME_SET, (e) => {
  const th = (e as CustomEvent<Theme>).detail;
  const cur = activeTheme();
  if (!isDefault(cur) && cur.base !== th) settings.colorTheme = "default";
  applyAppearance();
});

// Another window (the settings window, a popped-out panel) changed them: follow it, so this window's next save of its
// settings does not write the old values back.
const KEYS = ["widgetStyle", "tabColor", "tabShape", "corners", "colorTheme", "customThemes", "dblFull", "startOn", "gridSnap", "gridSize", "fontScale",
              "density", "proseFont", "tickFlash"] as const;
window.addEventListener("storage", (e) => {
  if (e.key !== "pbb.settings" || !e.newValue) return;
  let next: Partial<Settings>;
  try { next = JSON.parse(e.newValue) ?? {}; } catch { return; }
  let changed = false;
  for (const k of KEYS) {
    const v = next[k] ?? (k === "corners" ? "square" : undefined); // the default is not stored
    if (JSON.stringify(v) === JSON.stringify(settings[k])) continue;
    (settings as unknown as Record<string, unknown>)[k] = v;
    changed = true;
  }
  if (changed) applyAppearance();
});

applyAppearance();
if (!document.body) addEventListener("DOMContentLoaded", applyAppearance, { once: true });

// ----------------------------------------------------------------------------------------------- the settings rows
type Row = (label: string, desc: string, control: HTMLElement) => HTMLElement;

function select<T extends string>(value: T, options: [T, string][], pick: (v: T) => void, label: string): HTMLSelectElement {
  const s = el("select", { class: "field ap-sel", "aria-label": label,
                           onchange: () => pick(s.value as T) },
    ...options.map(([v, text]) => el("option", { value: v, selected: v === value }, text)));
  s.value = value;
  return s;
}

function toggle(on: boolean, pick: (v: boolean) => void, label: string): HTMLInputElement {
  const i = el("input", { type: "checkbox", class: "switch", role: "switch", "aria-label": label, checked: on,
                          onchange: () => pick(i.checked) });
  return i;
}

/** Font row: the bundled faces, then the installed fonts worth offering that this PC has (the FONTS screen sets each
 *  kind of text apart and takes font files). Sets the default-text role; the other roles follow it unless set. */
const FONT_CANDIDATES = ["Cascadia Mono", "Cascadia Code", "Consolas", "Fira Code", "Fira Mono", "IBM Plex Mono", "Source Code Pro",
  "Roboto Mono", "Ubuntu Mono", "Oxygen Mono", "Hack", "Menlo", "SF Mono", "Courier New", "Lucida Console",
  "Segoe UI", "Arial", "Verdana", "Tahoma", "Calibri", "Helvetica"];
function fontRow(row: Row): HTMLElement {
  const cur = roleFont("body");
  const DEFAULT = "", INTER = "Inter PBB", JETBRAINS = "JetBrains Mono PBB";
  const opts: [string, string][] = [[DEFAULT, t("Inter (padrão)", "Inter (Default)")], [JETBRAINS, "JetBrains Mono"]];
  for (const f of FONT_CANDIDATES) if (fontAvailable(f)) opts.push([f, f]);
  let value = DEFAULT;
  if (cur.source === "system") {
    value = cur.name === INTER ? DEFAULT : cur.name;   // Inter was a choice of its own; it is the default face now
    if (!opts.some(([v]) => v === value)) opts.push([value, value]);
  } else if (cur.source === "file") {
    value = "\u0000file";
    opts.push([value, t(`Arquivo: ${cur.name}`, `File: ${cur.name}`)]);
  }
  const s = select(value, opts, (v) => {
    if (v === "\u0000file") return;
    void (v === DEFAULT ? resetFont("body") : useSystemFont("body", v));
  }, t("Fonte", "Font"));
  // FONTS in another window changed it: show the new choice.
  const sync = () => { if (!s.isConnected) return removeEventListener(FONTS_CHANGED, sync); const c = roleFont("body"); s.value = c.source === "system" ? (c.name === INTER ? DEFAULT : c.name) : c.source === "file" ? "\u0000file" : DEFAULT; };
  addEventListener(FONTS_CHANGED, sync);
  return row(t("Fonte", "Font"), t("A fonte de todos os widgets, tabelas e menus. Fonte por tipo de texto e arquivos de fonte: Aparência.",
                                   "The face every widget, table and menu is set in. Per kind of text and font files: Appearance."), s);
}

/** Font size row: one select of percentages; applies at once (every --fs-* token and the row / control heights). */
function fontSizeRow(row: Row): HTMLElement {
  const cur = fontScale();
  const opts: [string, string][] = FONT_SCALES.map((n) => [String(n), n === 100 ? t("100% (padrão)", "100% (Default)") : `${n}%`]);
  if (!FONT_SCALES.includes(cur)) opts.push([String(cur), `${cur}%`]);
  return row(t("Tamanho da fonte", "Font size"),
             t("O tamanho do texto em todos os widgets, tabelas e menus; linhas e controles crescem junto.",
               "The text size in every widget, table and menu; rows and controls grow with it."),
             select(String(cur), opts, (v) => { settings.fontScale = Number(v); commit(); }, t("Tamanho da fonte", "Font size")));
}

/** Reading font row: the face of news headlines, company descriptions and ASK answers. Proportional (the bundled Inter,
 *  then the system UI stack) by default; an installed font by name; or "same as the rest" (monospaced). */
const PROSE_CANDIDATES = ["Segoe UI", "Calibri", "Arial", "Verdana", "Tahoma", "Helvetica", "Georgia", "Cambria"];
function proseRow(row: Row): HTMLElement {
  const DEFAULT = "", MONO = "\u0000mono";
  const cur = roleFont("prose");
  const opts: [string, string][] = [[DEFAULT, t("Proporcional — Inter (padrão)", "Proportional — Inter (Default)")]];
  for (const f of PROSE_CANDIDATES) if (fontAvailable(f)) opts.push([f, f]);
  opts.push([MONO, t("Monoespaçada", "Monospaced")]);
  let value = DEFAULT;
  if (settings.proseFont === false) value = MONO;
  else if (cur.source === "system") {
    value = cur.name;
    if (!opts.some(([v]) => v === cur.name)) opts.splice(opts.length - 1, 0, [cur.name, cur.name]);
  } else if (cur.source === "file") {
    value = "\u0000file";
    opts.splice(opts.length - 1, 0, [value, t(`Arquivo: ${cur.name}`, `File: ${cur.name}`)]);
  }
  const s = select(value, opts, (v) => {
    if (v === "\u0000file") return;
    if (v === MONO) { settings.proseFont = false; commit(); return; }
    delete settings.proseFont; // back to the default (on)
    commit();
    void (v === DEFAULT ? resetFont("prose") : useSystemFont("prose", v));
  }, t("Fonte de leitura", "Reading font"));
  return row(t("Fonte de leitura", "Reading font"),
             t("A fonte das manchetes de notícias, da descrição das empresas (DESC) e das respostas do ASK. Tabelas e números seguem a fonte geral.",
               "The face of news headlines, company descriptions (DESC) and ASK answers. Tables and figures follow the general font."), s);
}

/** Density row: Standard (the default look), Compact or Comfortable row height for tables and lists. */
function densityRow(row: Row): HTMLElement {
  return row(t("Densidade", "Density"),
             t("A altura das linhas de tabelas e listas. Padrão é o visual atual; Compacta mostra mais linhas; Confortável dá mais espaço.",
               "Row height of tables and lists. Standard is the current look; Compact fits more rows; Comfortable gives them room."),
             select(settings.density ?? "standard", [["standard", t("Padrão", "Standard")], ["compact", t("Compacta", "Compact")], ["comfortable", t("Confortável", "Comfortable")]] as [string, string][],
                    (v) => { if (v === "compact" || v === "comfortable") settings.density = v; else delete settings.density; commit(); }, t("Densidade", "Density")));
}

/** Appearance rows (after Theme and the colour-blind palette): widget style, font, tab colour, tab shape, colour theme. */
export function appearanceRows(row: Row, repaint: () => void): HTMLElement[] {
  return [
    row(t("Estilo dos widgets", "Widget style"),
        t("Atual mantém os divisores. Seções discretas remove as linhas decorativas. Folha única também remove as linhas das tabelas e funde os cabeçalhos. As bordas dos painéis e controles continuam visíveis.",
          "Current keeps existing dividers. Quiet sections removes decorative rules. Single sheet also removes table gridlines and blends headers. Pane and control boundaries stay visible."),
        select(settings.widgetStyle ?? "current", WIDGET_STYLES.map(([v, l]) => [v, t(...l)]),
               (v) => { settings.widgetStyle = v; commit(); }, t("Estilo dos widgets", "Widget style"))),
    row(t("Cantos", "Corners"),
        t("Retos remove o arredondamento de painéis, dos cartões e painéis dentro deles, botões, campos, menus e diálogos. Pontos de status e marcadores redondos continuam redondos.",
          "Square removes the rounding of panels, the cards and panels inside them, buttons, fields, menus and dialogs. Status dots and round markers stay round."),
        select(settings.corners === "rounded" ? "rounded" : "square", [["square", t("Retos (padrão)", "Square (Default)")], ["rounded", t("Arredondados", "Rounded")]],
               (v) => { settings.corners = v; commit(); }, t("Cantos", "Corners"))),
    fontRow(row),
    fontSizeRow(row),
    proseRow(row),
    densityRow(row),
    row(t("Piscar nos ticks de preço", "Flash on price ticks"),
        t("Um clarão breve verde ou vermelho na célula quando o preço sobe ou desce (monitor W, cotações). Desligado também se o sistema pede menos movimento.",
          "A brief green or red flash on a cell when its price ticks up or down (Watchlist, quotes). Also off when the system asks for reduced motion."),
        toggle(settings.tickFlash !== false, (v) => { if (v) delete settings.tickFlash; else settings.tickFlash = false; commit(); }, t("Piscar nos ticks de preço", "Flash on price ticks"))),
    row(t("Cor da aba nos widgets", "Widget tab colour"),
        t("A aba selecionada dentro dos widgets — Market Movers, W, notícias, demonstrativos, documentos, acionistas. As abas de área de trabalho na barra superior não mudam.",
          "The selected tab inside widgets — Market Movers, Watchlist, News, Financials, Filings, Ownership. The workspace tabs in the top bar are not affected."),
        select(settings.tabColor ?? "bloomberg", TAB_COLORS.map((c) => [c.id, t(...c.label)]),
               (v) => { settings.tabColor = v; commit(); }, t("Cor da aba", "Tab colour"))),
    row(t("Forma da aba nos widgets", "Widget tab shape"),
        t("Forma dos botões dentro dos widgets, incluindo Market Movers e W.", "Button shape inside widgets, including Market Movers and Watchlist."),
        select(settings.tabShape ?? "folder", TAB_SHAPES.map(([v, l]) => [v, t(...l)]),
               (v) => { settings.tabShape = v; commit(); }, t("Forma da aba", "Tab shape"))),
    themeCard(repaint),
  ];
}

/** Workspace rows: double-click to fullscreen, Windows-style snapping (:snap), snap to grid, grid size. */
export function workspaceRows(row: Row, apply: (cmd: string) => void): HTMLElement[] {
  const out = el("output", {}, `${gridSize()}px`);
  const range = el("input", { type: "range", min: GRID_MIN, max: GRID_MAX, step: 1, value: gridSize(), "aria-label": t("Tamanho da grade", "Grid size"),
                              oninput: () => { out.textContent = `${range.value}px`; settings.gridSize = Number(range.value); applyAppearance(); },
                              onchange: () => { settings.gridSize = Number(range.value); commit(); } });
  const sizeRow = row(t("Tamanho da grade", "Grid size"), t("Espaçamento usado para encaixar os widgets.", "Spacing used for widget snapping."),
                      el("div", { class: "ap-range" }, out, range));
  const showSize = () => { range.disabled = !settings.gridSnap; sizeRow.style.opacity = settings.gridSnap ? "" : ".6"; };
  showSize();
  return [
    row(t("Abrir ao iniciar", "Open at startup"),
        t("Início (HOME) abre o resumo do dia como primeira aba; Último workspace reabre o que estava aberto ao fechar o app.",
          "Home (HOME) opens the start-of-day summary as the first tab; Last workspace reopens the one that was open when the app closed."),
        select(settings.startOn === "last" ? "last" : "home", [["home", t("Início (HOME)", "Home (HOME)")], ["last", t("Último workspace", "Last workspace")]],
               (v) => { settings.startOn = v; commit(); }, t("Abrir ao iniciar", "Open at startup"))),
    row(t("Duplo clique para tela cheia", "Double-click to fullscreen"),
        t("Duplo clique na barra de título de um widget para ocupar a área de trabalho; outro duplo clique volta ao tamanho anterior.",
          "Double-click a widget topbar to fill the workspace, then double-click again to restore its size."),
        toggle(settings.dblFull !== false, (v) => { settings.dblFull = v; commit(); }, t("Duplo clique para tela cheia", "Double-click to fullscreen"))),
    row(t("Encaixe nas bordas e cantos", "Snap to sides and corners"),
        t("Como no Windows: arrastar uma janela até uma borda ou canto a encaixa ali, e as encaixadas se reorganizam juntas.",
          "Like Windows: drag a window to a side or corner to snap it there; snapped windows re-arrange together."),
        toggle(!!settings.snap, (v) => { settings.snap = v; apply(`:snap ${v ? "on" : "off"}`); }, t("Encaixe nas bordas", "Snap to sides"))),
    row(t("Encaixar janelas na grade", "Snap windows to grid"),
        t("Alinha os widgets à grade da área de trabalho ao mover e redimensionar.", "Align widgets to the workspace grid while moving and resizing."),
        toggle(!!settings.gridSnap, (v) => { settings.gridSnap = v; commit(); showSize(); }, t("Encaixar na grade", "Snap to grid"))),
    sizeRow,
  ];
}

// ---------------------------------------------------------------------------------------------- colour theme card
let cardOpen = false;

/** Current value of each editable colour: the theme's own, else the token as the page has it now. */
function resolved(th: ColorTheme): Record<string, string> {
  const cs = getComputedStyle(root());
  const out: Record<string, string> = {};
  for (const k of COLOR_KEYS) out[k.key] = th.colors[k.key] ?? hex(cs.getPropertyValue(k.token).trim());
  return out;
}
/** #rrggbb for an <input type=color> (tokens are hex already; anything else becomes black). */
function hex(v: string): string {
  if (/^#[0-9a-f]{6}$/i.test(v)) return v.toLowerCase();
  const m = /^#([0-9a-f])([0-9a-f])([0-9a-f])$/i.exec(v);
  if (m) return `#${m[1]}${m[1]}${m[2]}${m[2]}${m[3]}${m[3]}`.toLowerCase();
  const rgb = /rgba?\(\s*(\d+)[,\s]+(\d+)[,\s]+(\d+)/i.exec(v);
  return rgb ? `#${rgb.slice(1, 4).map((n) => Number(n).toString(16).padStart(2, "0")).join("")}` : "#000000";
}

const nameOf = (th: ColorTheme) => (isDefault(th) ? t("PersonalBB (padrão)", "PersonalBB (Default)") : th.name);

/** A custom copy of `from` (all its colours resolved), made active; returns it. */
function copyOf(from: ColorTheme, name?: string): ColorTheme {
  const base = isDefault(from) ? (settings.theme === "light" ? "light" : "dark") : from.base;
  const taken = new Set(allThemes().map((x) => x.name));
  let n = name ?? `${isDefault(from) ? "PersonalBB" : from.name} ${t("(cópia)", "(custom)")}`;
  for (let i = 2; taken.has(n); i++) n = `${name ?? from.name} ${i}`;
  const th: ColorTheme = { id: `c${Date.now().toString(36)}`, name: n, base, colors: resolved(from) };
  settings.customThemes = [...customs(), th];
  settings.colorTheme = th.id;
  return th;
}

function themeCard(repaint: () => void): HTMLElement {
  const card = el("div", { class: `ap-card${cardOpen ? " open" : ""}` });
  const draw = () => {
    const th = activeTheme();
    const sel = select(th.id, allThemes().map((x) => [x.id, nameOf(x)] as [string, string]), (id) => {
      const next = allThemes().find((x) => x.id === id) ?? BUILTIN_THEMES[0];
      settings.colorTheme = next.id;
      const base = isDefault(next) ? settings.theme : next.base;
      if (base !== settings.theme) { setTheme(base); applyAppearance(); repaint(); return; } // the Theme row changes too
      commit();
      draw();
    }, t("Tema de cores", "Colour theme"));
    const add = el("button", { type: "button", class: "ibtn", title: t("Novo tema a partir deste", "New theme from this one"),
                               "aria-label": t("Novo tema", "New theme"),
                               onclick: () => { copyOf(th, t("Personalizado", "Custom")); cardOpen = true; card.classList.add("open"); commit(); draw(); } },
                    svgIcon("plus"));
    const chev = el("button", { type: "button", class: "ibtn", title: t("Editar cores", "Edit colours"), "aria-expanded": String(cardOpen),
                                "aria-label": t("Editar cores", "Edit colours"),
                                onclick: () => { cardOpen = !cardOpen; card.classList.toggle("open", cardOpen); chev.setAttribute("aria-expanded", String(cardOpen)); } },
                     el("span", { class: "ap-chev" }, svgIcon("chevron")));
    const desc = th.builtin
      ? t("Embutido. Mudar uma cor salva uma cópia personalizada.", "Built-in. Changing a colour saves a custom copy.")
      : t(`Personalizado (base ${th.base === "light" ? "clara" : "escura"}). As mudanças são salvas na hora.`,
          `Custom (${th.base} base). Changes save at once.`);
    const head = el("div", { class: "ap-card-h" }, el("div", { class: "ap-card-t" }, t("Tema de cores", "Colour theme")), sel, add,
                    el("div", { class: "ap-card-d" }, desc), chev);
    card.replaceChildren(head, el("div", { class: "ap-card-b" }, ...editor(th, draw)));
  };
  draw();
  return card;
}

/** The fold-out editor: name + delete for a custom theme, one colour picker per editable colour. */
function editor(th: ColorTheme, redraw: () => void): HTMLElement[] {
  const vals = resolved(th);
  let target = th; // a built-in forks into a custom copy on the first change
  const fork = () => {
    if (target.builtin) target = copyOf(target);
    return target;
  };
  const colors = el("div", { class: "ap-colors" }, ...COLOR_KEYS.map((k) => {
    const code = el("code", {}, vals[k.key]);
    const pick = el("input", { type: "color", value: vals[k.key], "aria-label": t(...k.label),
      oninput: () => { const x = fork(); x.colors = { ...x.colors, [k.key]: pick.value }; code.textContent = pick.value; applyAppearance(); },
      onchange: () => { const x = fork(); x.colors = { ...x.colors, [k.key]: pick.value }; settings.customThemes = [...customs()]; commit(); redraw(); } });
    return el("label", { class: "ap-color" }, pick, el("span", {}, t(...k.label)), code);
  }));
  if (th.builtin) return [colors];
  const name = el("input", { class: "field", value: th.name, maxlength: 40, "aria-label": t("Nome do tema", "Theme name"),
    onchange: () => { const n = name.value.trim(); if (n) { th.name = n; commit(); redraw(); } else name.value = th.name; } });
  const del = el("button", { type: "button", class: "btn", onclick: () => {
    settings.customThemes = customs().filter((x) => x.id !== th.id);
    settings.colorTheme = "default";
    commit();
    redraw();
  } }, t("Excluir tema", "Delete theme"));
  return [el("div", { class: "ap-name" }, t("Nome", "Name"), name, del), colors];
}
