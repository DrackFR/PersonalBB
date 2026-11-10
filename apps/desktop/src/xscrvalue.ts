// XSCR value input: "10B", "500M", "2k", "1.5T", "20%", "0,2", "1.234,5" -> a plain number for the worker (USD in dollars,
// ratios as decimals). Pure (no DOM) so node tests can import it. Never changes a magnitude silently: an ambiguous
// text such as "1,234" (1.234 or 1234?) is refused with a reason the panel shows.

export interface ParsedValue { value: number | null; error?: { pt: string; en: string } }

const BAD: ParsedValue = { value: null, error: { pt: "valor inválido", en: "invalid value" } };
const AMBIGUOUS: ParsedValue = { value: null, error: { pt: "ambíguo: escreva 1234 ou 1.234 (decimal)", en: "ambiguous: write 1234 or 1.234 (decimal)" } };
const EXP: Record<string, number> = { "": 0, k: 3, m: 6, b: 9, t: 12, "%": -2 };

/** The digits of a number text as "123.45" (dot decimal), or an error. A dot alone is a decimal point (1.5, 1.234); a comma
 *  alone is a decimal comma unless it has exactly three digits after it (1,234: ambiguous); with both, the right-most one
 *  is the decimal separator and the other must group the integer part by three (1.234,5 / 1,234.5). */
function plain(raw: string): string | ParsedValue {
  const dots = (raw.match(/\./g) ?? []).length;
  const commas = (raw.match(/,/g) ?? []).length;
  if (!dots && !commas) return raw;
  const grouped = (s: string, sep: string) => new RegExp(`^\\d{1,3}(\\${sep}\\d{3})+$`).test(s);
  if (dots && commas) {
    const dec = raw.lastIndexOf(",") > raw.lastIndexOf(".") ? "," : ".";
    const thou = dec === "," ? "." : ",";
    const [int, frac, ...rest] = raw.split(dec);
    if (rest.length || frac === undefined || !/^\d+$/.test(frac) || !grouped(int, thou)) return BAD;
    return `${int.split(thou).join("")}.${frac}`;
  }
  const sep = dots ? "." : ",";
  const n = dots + commas;
  if (n === 1) {
    const [int, frac] = raw.split(sep);
    if (sep === "," && /^\d{3}$/.test(frac) && /^\d{1,3}$/.test(int)) return AMBIGUOUS;
    if (!/^\d*$/.test(int) || !/^\d+$/.test(frac)) return BAD;
    return `${int || "0"}.${frac}`;
  }
  if (grouped(raw, sep)) return raw.split(sep).join("");
  return BAD;
}

export function parseValueEx(text: string): ParsedValue {
  const m = /^\s*([+-]?)([0-9][0-9.,]*|[.,][0-9]+)(?:e([+-]?\d{1,3}))?\s*([kmbt%]?)\s*$/i.exec(text);
  if (!m) return BAD;
  const digits = plain(m[2]);
  if (typeof digits !== "string") return digits;
  const exp = (m[3] ? Number(m[3]) : 0) + EXP[m[4].toLowerCase()];
  const x = Number(`${m[1]}${digits}e${exp}`); // decimal exponent: 57% = 57e-2 = 0.57 exactly, 4.1B = 4.1e9 exactly
  return Number.isFinite(x) ? { value: x } : BAD;
}

export const parseValue = (text: string): number | null => parseValueEx(text).value;

/** A CSV cell that a spreadsheet would run as a formula (starts with = + - @, tab or CR) gets a leading apostrophe. */
export function csvSafe(v: unknown): unknown {
  return typeof v === "string" && /^[=+\-@\t\r]/.test(v) ? `'${v}` : v;
}
