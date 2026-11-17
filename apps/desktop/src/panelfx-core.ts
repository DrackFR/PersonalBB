// Pure logic of the panel features (panelfx.ts, panelimage.ts, panels.ts): the layout undo history, the stack of closed
// panels, reading a figure out of a cell's text and the prompts sent to ASK. No DOM and no imports, so the unit tests
// (tests/panelfx.test.ts) load it directly.

// ------------------------------------------------------------------ layout undo history

/** A bounded undo/redo history of layout snapshots. `commit` records a new present when its signature differs from the
 *  present's (a command change inside a panel, a z-order change: same signature, the present is only refreshed);
 *  `undo` / `redo` hand back the snapshot to restore. After applying it the caller calls `rebase` with a fresh capture
 *  (panel numbers may have shifted), which replaces the present without touching either side. */
export class LayoutHistory<S> {
  private past: S[] = [];
  private future: S[] = [];
  private present: S | null = null;

  private readonly limit: number;
  private readonly sig: (s: S) => string;

  constructor(limit: number, sig: (s: S) => string) {
    this.limit = limit;
    this.sig = sig;
  }

  get canUndo(): boolean { return this.past.length > 0; }
  get canRedo(): boolean { return this.future.length > 0; }
  get depth(): number { return this.past.length; }

  /** Forget everything and start from `s` (a workspace was opened). */
  reset(s: S): void {
    this.past = [];
    this.future = [];
    this.present = s;
  }

  /** Replace the present without recording a step. */
  rebase(s: S): void {
    this.present = s;
  }

  /** The layout changed (or not): returns true when a new undo step was recorded. */
  commit(s: S): boolean {
    if (this.present === null) {
      this.present = s;
      return false;
    }
    if (this.sig(this.present) === this.sig(s)) {
      this.present = s;
      return false;
    }
    this.past.push(this.present);
    if (this.past.length > this.limit) this.past.splice(0, this.past.length - this.limit);
    this.present = s;
    this.future = [];
    return true;
  }

  undo(): S | null {
    const prev = this.past.pop();
    if (prev === undefined) return null;
    if (this.present !== null) this.future.push(this.present);
    this.present = prev;
    return prev;
  }

  redo(): S | null {
    const next = this.future.pop();
    if (next === undefined) return null;
    if (this.present !== null) this.past.push(this.present);
    this.present = next;
    return next;
  }
}

export interface Box { x: number; y: number; w: number; h: number }

/** One panel of a layout snapshot. `uid` follows the panel object while it lives (panel numbers shift when one closes),
 *  so a restore keeps the panels that still exist, recreates the closed ones and closes the ones added since. */
export interface SnapPanel<S> { uid: number; id: number; float?: Box; z?: number; state: S }
export interface LayoutSnap<S> {
  layout: string;
  tree: unknown;
  /** uid of the maximised panel. */
  maxed: number | null;
  panels: SnapPanel<S>[];
}

const r3 = (n: number | undefined) => (n === undefined ? "-" : Math.round(n * 1000) / 1000);

/** What counts as a layout change: the panel set, where each window is and the snapped tree (not stacking order, not
 *  what a panel shows). */
export function layoutSig<S>(s: LayoutSnap<S>): string {
  return JSON.stringify([s.layout, s.maxed, s.tree,
    [...s.panels].sort((a, b) => a.uid - b.uid).map((p) => [p.uid, p.id, r3(p.float?.x), r3(p.float?.y), r3(p.float?.w), r3(p.float?.h)])]);
}

export const LAYOUT_HISTORY_LIMIT = 30;

// ------------------------------------------------------------------ closed panels (Ctrl+Shift+T)

/** The last closed panels, most recent last, bounded. */
export class ClosedStack<T> {
  private items: T[] = [];

  private readonly limit: number;

  constructor(limit = 20) {
    this.limit = limit;
  }

  get size(): number { return this.items.length; }

  push(x: T): void {
    this.items.push(x);
    if (this.items.length > this.limit) this.items.splice(0, this.items.length - this.limit);
  }

  pop(): T | null {
    return this.items.pop() ?? null;
  }

  peek(): T | null {
    return this.items.at(-1) ?? null;
  }

  clear(): void {
    this.items = [];
  }
}

// ------------------------------------------------------------------ figures

export type FigureUnit = "plain" | "pct" | "money" | "mult" | "bps";
export interface Figure {
  /** The text as shown, trimmed. */
  text: string;
  /** The number as shown (no scale applied), with its sign. */
  value: number;
  /** The number with the K/M/B/mil/mi/bi scale applied. */
  scaled: number;
  unit: FigureUnit;
  /** A scale word or letter follows the number (1,2 bi · 3.4B). */
  scale: boolean;
}

const SCALES: Record<string, number> = {
  k: 1e3, mil: 1e3, m: 1e6, mi: 1e6, mm: 1e6, mn: 1e6, b: 1e9, bi: 1e9, bn: 1e9, t: 1e12, tri: 1e12, tn: 1e12,
};
const NUM_RX = /^([+\-\u2212\u2013(]?)\s*(R\$|US\$|U\$S|US\s?\$|\$|\u20ac|\u00a3|\u00a5)?\s*([+\-\u2212\u2013]?)\s*(\d[\d.,\u00a0\u202f ]*)\s*(%|x|\u00d7|bps|pp|p\.p\.|[a-zA-Z]{1,3})?\s*\)?$/;

/** Decimal and thousands separators of a number written with "." and "," (and spaces): a mix names itself (the last
 *  one is the decimal point); a lone one is a thousands mark when it repeats or is followed by exactly three digits
 *  in Portuguese ("1.234") and a decimal comma in Portuguese / decimal point in English otherwise. */
export function parseNumberText(raw: string, lang: "pt" | "en" = "pt"): number | null {
  const s = raw.replace(/[\u00a0\u202f ]/g, "");
  if (!/^\d[\d.,]*$/.test(s) || /[.,]$/.test(s)) return null;
  const dots = (s.match(/\./g) ?? []).length, commas = (s.match(/,/g) ?? []).length;
  let norm: string;
  if (dots && commas) {
    const dec = s.lastIndexOf(".") > s.lastIndexOf(",") ? "." : ",";
    const th = dec === "." ? "," : ".";
    if (s.split(dec).length > 2) return null;
    norm = s.split(th).join("").replace(dec, ".");
  } else if (dots || commas) {
    const sep = dots ? "." : ",";
    const n = dots || commas;
    const tail = s.slice(s.lastIndexOf(sep) + 1);
    const head = s.indexOf(sep);
    if (n > 1) {
      if (tail.length !== 3 || head < 1 || head > 3 || /^0/.test(s)) return null;   // 1.234.567: groups of three
      norm = s.split(sep).join("");
    } else {
      const grouped = tail.length === 3 && head >= 1 && head <= 3 && !/^0/.test(s) && (sep === "." ? lang === "pt" : lang === "en");
      norm = grouped ? s.replace(sep, "") : s.replace(sep, ".");
    }
  } else norm = s;
  const v = Number(norm);
  return Number.isFinite(v) ? v : null;
}

/** Read a figure from the whole text of a cell ("1.234,56", "-3,2%", "R$ 12,3 mi", "(45)", "8.1x"); null when the text is
 *  anything else (a date, a time, a name, a bare year, an empty cell). */
export function parseFigure(text: string, lang: "pt" | "en" = "pt"): Figure | null {
  const raw = text.replace(/[\u00a0\u202f]/g, " ").trim();
  if (!raw || raw.length > 32) return null;
  const m = NUM_RX.exec(raw);
  if (!m) return null;
  const [, s1, cur, s2, body, suf] = m;
  const neg = /[-\u2212\u2013(]/.test(s1) || /[-\u2212\u2013]/.test(s2);
  if ((s1 === "(" && !raw.endsWith(")")) || (s1 !== "(" && raw.endsWith(")"))) return null;
  const n = parseNumberText(body.trim(), lang);
  if (n === null) return null;
  let unit: FigureUnit = cur ? "money" : "plain";
  let scale = 1;
  let scaled = false;
  if (suf) {
    const k = suf.toLowerCase().replace(/\./g, "");
    if (suf === "%") unit = "pct";
    else if (k === "x" || suf === "\u00d7") unit = "mult";
    else if (k === "bps") unit = "bps";
    else if (k === "pp") unit = "pct";
    else if (SCALES[k] !== undefined) { scale = SCALES[k]; scaled = true; }
    else return null;   // a word, a ticker suffix, a unit we do not know
  }
  // A bare year is a label, not a figure.
  if (unit === "plain" && !scaled && !cur && !/[.,]/.test(body) && body.trim().length === 4 && n >= 1900 && n <= 2100 && !neg) return null;
  const value = neg ? -n : n;
  return { text: raw, value, scaled: value * scale, unit, scale: scaled };
}

// ------------------------------------------------------------------ alert prefill (SALT)

/** What the figure turns into in the SALT form: a percentage becomes "day move ≥ X%", anything else a price level to
 *  cross (the user changes the kind in the form when it is another quantity). Scaled and multiple-type figures offer
 *  no alert. */
export interface AlertPrefill { ticker: string; kind: "above" | "move"; value: number; dir?: "any" }

export function alertFromFigure(ticker: string | undefined, f: Figure): AlertPrefill | null {
  const tk = (ticker ?? "").trim().toUpperCase();
  if (!/^[A-Z0-9][A-Z0-9.\-^]{0,24}$/.test(tk) || f.scale || f.unit === "mult" || f.unit === "bps") return null;
  if (f.unit === "pct") return { ticker: tk, kind: "move", value: Math.abs(f.value), dir: "any" };
  return f.value > 0 ? { ticker: tk, kind: "above", value: f.value } : null;
}

export const ALERT_PREFILL_KEY = "pbb.salt.prefill";
/** A prefill nobody picked up (the SALT panel never opened) expires, so it cannot fill a later, unrelated SALT. */
export const ALERT_PREFILL_TTL = 30_000;

/** Parse the stored prefill; anything off the shape, or older than the TTL, is dropped. */
export function readAlertPrefill(raw: string | null, now = Date.now()): AlertPrefill | null {
  if (!raw) return null;
  try {
    const a = JSON.parse(raw) as Partial<AlertPrefill> & { at?: unknown };
    if (typeof a.ticker !== "string" || !Number.isFinite(a.value) || (a.kind !== "above" && a.kind !== "move")) return null;
    if (typeof a.at === "number" && now - a.at > ALERT_PREFILL_TTL) return null;
    return { ticker: a.ticker.slice(0, 25), kind: a.kind, value: Number(a.value), ...(a.kind === "move" ? { dir: "any" as const } : {}) };
  } catch {
    return null;
  }
}

/** Leave the prefill for the SALT panel about to open (sessionStorage; false when storage is unavailable). */
export function storeAlertPrefill(store: Pick<Storage, "setItem"> | null, a: AlertPrefill, now = Date.now()): boolean {
  try {
    store?.setItem(ALERT_PREFILL_KEY, JSON.stringify({ ...a, at: now }));
    return !!store;
  } catch {
    return false;
  }
}

/** SALT's render reads it once: it is removed whether or not it is still valid. */
export function takeAlertPrefill(store: Pick<Storage, "getItem" | "removeItem"> | null, now = Date.now()): AlertPrefill | null {
  try {
    const raw = store?.getItem(ALERT_PREFILL_KEY) ?? null;
    store?.removeItem(ALERT_PREFILL_KEY);
    return readAlertPrefill(raw, now);
  } catch {
    return null;
  }
}

// ------------------------------------------------------------------ prompts for ASK

/** Text from the screen goes into a prompt as one short plain line. */
export const oneLine = (s: string | null | undefined, max: number): string =>
  String(s ?? "").replace(/[\u0000-\u001f\u007f\u2028\u2029]+/g, " ").replace(/\s+/g, " ").replace(/"/g, "'").trim().slice(0, max);

/** "Explain this panel": only the panel's command goes (ASK reads the data itself, under its own policy). */
export function explainPrompt(command: string, lang: "pt" | "en"): string {
  const c = oneLine(command, 120);
  return lang === "en"
    ? `Explain what the panel "${c}" shows and what matters in it: how to read each block, what deserves attention now and what could mislead.`
    : `Explique o que o painel "${c}" mostra e o que importa nele: como ler cada bloco, o que merece atenção agora e o que pode enganar.`;
}

export interface FigureAsk { command: string; figure: string; row?: string; col?: string }

/** "Ask about this" on a figure: the panel's command, the row and column labels when they could be derived, and the value. */
export function figurePrompt(a: FigureAsk, lang: "pt" | "en"): string {
  const c = oneLine(a.command, 120), f = oneLine(a.figure, 40), row = oneLine(a.row, 60), col = oneLine(a.col, 60);
  if (lang === "en") {
    return `In the panel "${c}"${row ? `, row "${row}"` : ""}${col ? `, column "${col}"` : ""}, the figure shows ${f}. `
      + "What does this number mean, how is it computed, and is it high, low or normal for this security and its history?";
  }
  return `No painel "${c}"${row ? `, linha "${row}"` : ""}${col ? `, coluna "${col}"` : ""}, o valor mostrado é ${f}. `
    + "O que esse número significa, como é calculado e ele está alto, baixo ou normal para esse ativo e seu histórico?";
}

/** Panels that show the user's own data (aichart.ts PERSONAL_FNS, '@LIST' of W, CIX): their figures stay on this
 *  computer unless ASK → Settings allows portfolio access. */
export function isPersonalPanel(fn: string, words: string, personalFns: ReadonlySet<string>): boolean {
  return personalFns.has(fn.toUpperCase()) || /\.CIX\b|\bCIX:/i.test(words) || /(^|\s)@/.test(words);
}

// ------------------------------------------------------------------ panel image

/** An SVG document with the panel's markup in a foreignObject (the browser rasterises it into a canvas). */
export function svgDocument(width: number, height: number, xhtml: string): string {
  const w = Math.max(1, Math.round(width)), h = Math.max(1, Math.round(height));
  return `<svg xmlns="http://www.w3.org/2000/svg" width="${w}" height="${h}" viewBox="0 0 ${w} ${h}">`
    + `<foreignObject x="0" y="0" width="${w}" height="${h}">${xhtml}</foreignObject></svg>`;
}

/** Characters XML 1.0 cannot carry (control characters other than tab, line feed and carriage return) are dropped. */
export const xmlSafe = (s: string): string => s.replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f\ufffe\uffff]/g, "");

/** File name of a saved image: "PETR4-CHART-2026-11-17-1503.png". */
export function pngName(command: string, now: Date): string {
  const p = (n: number) => String(n).padStart(2, "0");
  const stem = oneLine(command, 60).normalize("NFD").replace(/[\u0300-\u036f]/g, "").replace(/[^A-Za-z0-9]+/g, "-").replace(/^-+|-+$/g, "") || "painel";
  return `${stem}-${now.getFullYear()}-${p(now.getMonth() + 1)}-${p(now.getDate())}-${p(now.getHours())}${p(now.getMinutes())}.png`;
}
