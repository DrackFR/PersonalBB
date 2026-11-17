// Argument hints under the command line ("CHART PETR4 3M VS …"): derived from a function's own `usage` text and `tails`
// (the metadata each registration carries), never invented. A usage this parser does not fully understand (alternative
// forms joined by "|" at the top level, no function name in it, "(interno)") yields no hint. Pure: unit-tested in
// tests/cmdline.test.ts.

export interface Slot {
  /** `[ … ]` in the usage. */
  optional: boolean;
  /** Alternatives, as written ("1MIN", "VS <TICKER>", "<ano>", "BRENT [PX|B100]"). */
  options: string[];
}

export interface Hint {
  /** Slots still open, in usage order. */
  slots: Slot[];
  /** The last typed word is a keyword that takes a value ("VS "): what may follow it. */
  expecting?: { keyword: string; options: string[] };
}

/** Words of a usage that stand for the security: the parser takes it, so no hint is needed for it. */
const SECURITY_WORD = /^[<\[]?(?:ticker|ativo|perp|índice|indice|security|id)[>\]]?$/i;
/** A literal keyword: upper case / digits (and : . – - @), no placeholder brackets. */
const LITERAL = /^[A-Z0-9@][A-Z0-9:_.\-–@]*$/;
/** Words that are placeholders although they are written in capitals. */
const PLACEHOLDER_CAPS = new Set(["TICKER", "PERP", "CAMPO", "LISTA", "SÉRIE", "ÍNDICE"]);

/** Splits `s` at `sep` outside of brackets. */
function splitTop(s: string, sep: string): string[] {
  const out: string[] = [];
  let depth = 0, cur = "";
  for (const ch of s) {
    if (ch === "[" || ch === "<") depth++;
    else if (ch === "]" || ch === ">") depth = Math.max(0, depth - 1);
    if (ch === sep && depth === 0) { out.push(cur.trim()); cur = ""; } else cur += ch;
  }
  out.push(cur.trim());
  return out.filter(Boolean);
}

/** The slots a usage declares after the function name, or [] when it cannot be read with certainty. */
export function parseUsage(usage: string, fnName: string): Slot[] {
  const form = (usage ?? "").split(/\s+·\s+|\s{2,}ex\.|\s+ex\.:/)[0].trim();
  if (!form || form.startsWith("(")) return [];
  // The function name as a whole word (words are split at spaces and brackets).
  let from = -1;
  for (let i = form.indexOf(fnName); i >= 0; i = form.indexOf(fnName, i + 1)) {
    const before = form[i - 1], after = form[i + fnName.length];
    if ((before === undefined || /[\s\]>]/.test(before)) && (after === undefined || /\s/.test(after))) { from = i + fnName.length; break; }
  }
  if (from < 0) return [];
  const rest = form.slice(from).trim();
  const slots: Slot[] = [];
  let depth = 0, cur = "", open = "";
  const flush = () => {
    const raw = cur.trim();
    cur = "";
    if (!raw) return;
    slots.push(open === "[" ? { optional: true, options: splitTop(raw, "|") } : { optional: false, options: splitTop(raw, "|") });
  };
  for (let i = 0; i < rest.length; i++) {
    const ch = rest[i];
    if (depth === 0) {
      if (ch === "[" || ch === "<") { depth = 1; open = ch; cur = ""; continue; }
      if (/\s/.test(ch)) continue;
      if (ch === "|") return [];   // alternative forms joined at the top level: not understood
      return [];                    // a bare word outside brackets: not understood
    }
    if (ch === "[" || ch === "<") depth++;
    else if (ch === "]" || ch === ">") {
      depth--;
      if (depth === 0) { flush(); continue; }
    }
    cur += ch;
  }
  if (depth !== 0) return [];
  // A lone "<…>" slot keeps its brackets (a placeholder); "<A|B|C>" lists literal choices.
  const out = slots.map((s) => (s.optional || s.options.length > 1 ? s : { ...s, options: s.options.map((o) => (/^<.*>$/.test(o) ? o : `<${o}>`)) }));
  // The security is read by the parser, not typed as an argument.
  if (out.length && !out[0].optional && out[0].options.length === 1 && SECURITY_WORD.test(out[0].options[0])) out.shift();
  return out;
}

/** The literal first word of an option ("VS <TICKER>" -> "VS"), or null for a placeholder ("período", "<ano>", "N<n>"). */
export function keywordOf(option: string): string | null {
  const w = option.trim().split(/\s+/)[0] ?? "";
  if (!w || /[<>…]/.test(w) || PLACEHOLDER_CAPS.has(w.toUpperCase()) || !LITERAL.test(w)) return null;
  return w;
}

/** True when the option is a keyword followed by a value ("VS <TICKER>"). */
const takesValue = (option: string) => /^\S+\s+<[^>]+>/.test(option.trim()) && keywordOf(option) !== null;

/** The hint for a function given the words already typed after it (and after the security), or null when there is
 *  nothing to say. `tails` is the function's recognised tail tokens (FnDef.tails): a typed word in it that no slot names
 *  (a period such as 3M) fills the next slot written as a placeholder. */
export function argHint(def: { name: string; usage: string; tails?: readonly string[] }, typed: readonly string[]): Hint | null {
  const slots = parseUsage(def.usage, def.name);
  if (!slots.length) return null;
  const words = typed.map((w) => w.toUpperCase());
  const known = new Set((def.tails ?? []).map((w) => w.toUpperCase()));
  const used = new Array<boolean>(slots.length).fill(false);
  const keywords = slots.map((s) => s.options.map(keywordOf));
  let skipValue = false;
  const free: string[] = [];
  for (const w of words) {
    if (skipValue) { skipValue = false; continue; }   // the value of "VS <TICKER>" is not an option
    const k = keywords.findIndex((ks) => ks.some((x) => x?.toUpperCase() === w));
    if (k >= 0) {
      used[k] = true;
      const opt = slots[k].options.find((o) => keywordOf(o)?.toUpperCase() === w);
      if (opt && takesValue(opt)) skipValue = true;
    } else if (known.has(w)) free.push(w);
  }
  // Placeholder-only slots (a period, a year): one per typed word the function recognises but no slot names.
  for (const _ of free) {
    const i = slots.findIndex((_, j) => !used[j] && keywords[j].every((x) => x === null));
    if (i >= 0) used[i] = true;
  }
  const open = slots.filter((_, j) => !used[j]);
  let expecting: Hint["expecting"];
  const last = words[words.length - 1];
  if (last && skipValue) {
    const s = slots.find((x) => x.options.some((o) => takesValue(o) && keywordOf(o)?.toUpperCase() === last));
    const opt = s?.options.find((o) => keywordOf(o)?.toUpperCase() === last);
    if (s && opt) expecting = { keyword: last, options: [opt.slice(opt.indexOf(" ") + 1).trim(), ...s.options.filter((o) => o !== opt)] };
  }
  if (!open.length && !expecting) return null;
  return { slots: open, expecting };
}

/** "[LINE|MTN|CANDLE|…]" — at most `max` alternatives, then an ellipsis. */
export function formatSlot(s: Slot, max = 8): string {
  const shown = s.options.slice(0, max).join("|") + (s.options.length > max ? "|…" : "");
  return s.optional ? `[${shown}]` : s.options.length === 1 ? shown : `<${shown}>`;
}

/** The whole hint as one line of text. */
export function formatHint(h: Hint, max = 8): string {
  const parts: string[] = [];
  if (h.expecting) parts.push(`${h.expecting.keyword} → ${h.expecting.options.slice(0, max).join(" | ")}${h.expecting.options.length > max ? " | …" : ""}`);
  parts.push(...h.slots.map((s) => formatSlot(s, max)));
  return parts.join("  ");
}
