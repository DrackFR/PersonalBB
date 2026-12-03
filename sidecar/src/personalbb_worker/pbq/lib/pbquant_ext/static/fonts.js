// The font of PBQuant Desktop: a family and a size, chosen in the settings menu (or Project → Font in a notebook).
// One choice for everything: the shell (this document), JupyterLab and published apps (their documents read the same
// two CSS variables, see pbq/theme/custom.css) and plotly figures (the kernel reads the choice from JupyterLab's theme
// settings, where saveLabFont writes it; see pbq/lib/pbqkernel.py). Only the name of a family is used: a font that is
// not installed on this computer falls through to the next one of the stack.
import { h, t, api, prefs, dialog, fieldRow, toast } from "./core.js";

export const DEFAULT_FAMILY = "Avenir Next M for BBG";
export const SIZES = [85, 90, 100, 110, 125, 140];
const FALLBACK = '"Segoe UI", Arial, Helvetica, sans-serif';
const CANDIDATES = [DEFAULT_FAMILY, "Avenir Next", "Avenir Next LT Pro", "Segoe UI", "Segoe UI Variable Text", "Inter", "Roboto", "Open Sans",
  "Source Sans 3", "IBM Plex Sans", "Helvetica Neue", "Arial", "Calibri", "Verdana", "Tahoma", "Trebuchet MS", "Georgia", "Cambria",
  "Consolas", "Cascadia Mono", "JetBrains Mono"];
const KEY_FAMILY = "pbquant.font", KEY_SIZE = "pbquant.fontsize", KEY_KNOWN = "pbquant.font.known";
const THEME_SETTINGS = "/lab/api/settings/@jupyterlab/apputils-extension:themes";

/** A family name as the user may type it: no quotes, commas or CSS punctuation, at most 80 characters. */
export const cleanFamily = (s) => String(s || "").replace(/["'\\;{}<>,]/g, "").replace(/\s+/g, " ").trim().slice(0, 80);
/** {family: "" (the default family) | "system" | a family name, size: percent} */
export function fontPref() {
  const raw = prefs.get(KEY_FAMILY) || "";
  const size = Number(prefs.get(KEY_SIZE));
  return { family: raw === "system" ? "system" : cleanFamily(raw), size: SIZES.includes(size) ? size : 100 };
}
/** The CSS font-family value of a choice. */
export function stackOf(family) {
  if (family === "system") return FALLBACK;
  return `"${cleanFamily(family) || DEFAULT_FAMILY}", ${FALLBACK}`;
}
/** Apply the choice to a document: this one, or the document of the JupyterLab / app iframe. */
export function applyFont(doc = document, pref = fontPref()) {
  let root;
  try { root = doc && doc.documentElement; } catch { root = null; } // a frame that is not (yet) same-origin
  if (!root) return;
  const lead = pref.family === "system" ? " " : `"${cleanFamily(pref.family) || DEFAULT_FAMILY}",`;
  if (doc === document) { // the shell's tokens: --sans and --font-prose start with these
    root.style.setProperty("--font-body", lead);
    root.style.setProperty("--font-prose-user", lead);
    root.style.setProperty("--fs-scale", String(pref.size / 100));
  }
  root.style.setProperty("--pbq-ui-font", stackOf(pref.family));
  root.style.setProperty("--pbq-font-scale", String(pref.size / 100));
}
/** The choice a saved `overrides` object stands for (what saveLabFont wrote), or null when it has none. */
export function prefOf(overrides) {
  const ov = overrides && typeof overrides === "object" ? overrides : {};
  const stack = typeof ov["ui-font-family"] === "string" ? ov["ui-font-family"] : "";
  if (!stack) return null;
  const first = cleanFamily(stack.split(",")[0]);
  const px = parseFloat(ov["ui-font-size1"]);
  const size = SIZES.find((s) => Math.abs((12 * s) / 100 - px) < 0.01) || 100;
  return { family: stack === FALLBACK ? "system" : first === DEFAULT_FAMILY ? "" : first, size };
}
/**
 * The page's storage belongs to the server's address, and the port changes with every start of the server: read the
 * choice back from JupyterLab's settings (kept on disk) when this address has not seen it yet. Runs once per page load.
 */
export async function loadFont() {
  if (prefs.get(KEY_KNOWN) === "1") return;
  const cur = await api(THEME_SETTINGS);
  let raw = {};
  try { raw = JSON.parse((cur && cur.raw) || "{}") || {}; } catch { raw = {}; }
  const p = prefOf(raw.overrides);
  if (p) { prefs.set(KEY_FAMILY, p.family); prefs.set(KEY_SIZE, String(p.size)); applyFont(); }
  prefs.set(KEY_KNOWN, "1");
}
/** Keep the choice where it lasts and where the kernel can read it (JupyterLab's theme settings: overrides). Other
 *  keys are kept. Does nothing until the saved choice was read (loadFont), so a failed read never overwrites it. */
export async function saveLabFont(pref = fontPref()) {
  if (prefs.get(KEY_KNOWN) !== "1") return;
  let raw = {};
  try {
    const cur = await api(THEME_SETTINGS);
    const r = JSON.parse((cur && cur.raw) || "{}");
    if (r && typeof r === "object" && !Array.isArray(r)) raw = r;
  } catch { raw = {}; }
  const ov = raw.overrides && typeof raw.overrides === "object" && !Array.isArray(raw.overrides) ? { ...raw.overrides } : {};
  const want = { "ui-font-family": stackOf(pref.family), "content-font-family": stackOf(pref.family), "ui-font-size1": `${Math.round(12 * pref.size) / 100}px` };
  if (Object.keys(want).every((k) => ov[k] === want[k])) return;
  raw.overrides = { ...ov, ...want };
  await api(THEME_SETTINGS, { method: "PUT", body: { raw: JSON.stringify(raw, null, 4) } });
}

/** Is a family installed? A text set in "<family>, <generic>" is as wide as in the generic alone when it is not. */
export function installed(family) {
  const c = document.createElement("canvas").getContext("2d");
  if (!c) return true;
  const text = "mmmmmmmmmmlli10WQ@";
  return ["monospace", "serif"].some((g) => {
    c.font = `72px ${g}`;
    const base = c.measureText(text).width;
    c.font = `72px "${family}", ${g}`;
    return c.measureText(text).width !== base;
  });
}

/** The dialog. onApply() runs after a change was saved (the caller repaints its frames). Resolves true when changed. */
export async function fontDlg(onApply) {
  const cur = fontPref();
  const have = CANDIDATES.filter(installed);
  const OTHER = "\u0000other";
  const sel = h("select.field.lg.wide");
  const opt = (value, label) => { const o = h("option", { value }, label); sel.append(o); return o; };
  opt("", have.includes(DEFAULT_FAMILY) ? t("font.default", { name: DEFAULT_FAMILY }) : t("font.default_missing", { name: DEFAULT_FAMILY }));
  opt("system", t("font.system"));
  for (const f of have) if (f !== DEFAULT_FAMILY) opt(f, f);
  opt(OTHER, t("font.other"));
  const other = h("input.field.lg.wide", { type: "text", maxlength: "80", placeholder: t("font.other_ph"), autocomplete: "off", spellcheck: "false" });
  const otherRow = fieldRow(t("font.other_label"), other, t("font.other_hint"));
  if (cur.family && cur.family !== "system" && !have.includes(cur.family)) { sel.value = OTHER; other.value = cur.family; }
  else sel.value = cur.family;
  const size = h("select.field.lg", SIZES.map((s) => h("option", { value: String(s), selected: s === cur.size }, s + "%")));
  const sample = h("div.font-sample", h("div.fs-h", t("font.sample_head")), h("div", t("font.sample_text")), h("div.fs-n", "1.234.567,89   +2,35%   PETR4   AAPL.US   0123456789"));
  const note = h("p.hint");
  const chosen = () => (sel.value === OTHER ? cleanFamily(other.value) : sel.value);
  function paint() {
    otherRow.hidden = sel.value !== OTHER;
    const fam = chosen();
    sample.style.fontFamily = stackOf(fam);
    sample.style.fontSize = `calc(13px * ${Number(size.value) / 100})`;
    const name = fam === "system" ? "" : fam || DEFAULT_FAMILY;
    note.textContent = name && !installed(name) ? t("font.missing", { name }) : t("font.note");
  }
  sel.addEventListener("change", () => { paint(); if (sel.value === OTHER) other.focus(); });
  other.addEventListener("input", paint);
  size.addEventListener("change", paint);
  paint();
  const save = async (family, pct) => {
    prefs.set(KEY_FAMILY, family);
    prefs.set(KEY_SIZE, String(pct));
    prefs.set(KEY_KNOWN, "1");
    applyFont();
    try { await saveLabFont(); } catch (e) { console.warn("PBQuant: could not save the font for charts:", e && e.message); }
    if (onApply) onApply();
    return true;
  };
  const r = await dialog({ title: t("font.title"), wide: true, initial: "select",
    body: [fieldRow(t("font.family"), sel), otherRow, fieldRow(t("font.size"), size), sample, note],
    actions: [
      { label: t("act.apply"), kind: "primary", default: true, run: () => {
        if (sel.value === OTHER && !cleanFamily(other.value)) { other.focus(); throw new Error(t("font.other_empty")); }
        return save(chosen(), Number(size.value));
      } },
      { label: t("font.reset"), run: () => save("", 100) },
    ] });
  if (r) toast(t("font.saved"), "ok", 6000);
  return !!r;
}
