// REG command parsing and the p-value format, kept free of DOM / registry imports so node can test them
// (tests/reg.test.ts). functions/reg.ts supplies `asId` (ticker → market id through withMarket).

export const TRS = ["LEVEL", "DIFF", "RET", "LOGRET", "PCT"];
export const COVS = ["HC0", "HC1", "HC3", "HAC"];
export const FREQS = ["D", "W", "M"];
/** Same shape as the worker's ID_RE: ids may carry `_` and `=` (IDX_BVSP.YF, USDBRL=X). */
export const ID_RE = /^(\^?[A-Z0-9._=\-]+|[A-Z]+:[A-Z0-9_.]+)$/;

export interface Spec {
  y?: string; x: string[]; tr?: string; freq?: string; years?: string; cov?: string; lags?: string; method?: string;
  roll?: string; bg?: string; noconst?: boolean;
}

/** Split on commas outside parentheses (ACC(SGS:433,12) stays whole). */
export function splitTop(s: string): string[] {
  const out: string[] = [];
  let depth = 0, cur = "";
  for (const ch of s) {
    if (ch === "(") depth++;
    else if (ch === ")") depth = Math.max(0, depth - 1);
    if (ch === "," && depth === 0) { out.push(cur.trim()); cur = ""; } else cur += ch;
  }
  out.push(cur.trim());
  return out.filter(Boolean);
}

/** Tails: [y…] ON [x…] plus option tokens in any position. Tokens before ON form y, after ON the regressor list. */
export function parseReg(tails: string[], asId: (s: string) => string = (s) => s.trim()): Spec {
  const s: Spec = { x: [] };
  const ys: string[] = [], xs: string[] = [];
  let side: string[] = ys;
  for (const raw of tails) {
    const tok = raw.trim();
    const u = tok.toUpperCase();
    let m: RegExpMatchArray | null;
    if (u === "ON" || u === "VS" || u === "~") side = xs;
    else if (TRS.includes(u)) s.tr = u === "LOGRET" ? "RET" : u;
    else if (FREQS.includes(u) && side === xs && xs.length) s.freq = u;
    else if (/^\d+Y$/.test(u)) s.years = u.slice(0, -1);
    else if (u === "HC0" || u === "HC1" || u === "HC3") s.cov = u;
    else if ((m = u.match(/^HAC(\d+)?$/))) { s.cov = "HAC"; if (m[1]) s.lags = m[1]; }
    else if (u === "AR1" || u === "GLSAR") s.method = "GLSAR";
    else if (u === "NOCONST") s.noconst = true;
    else if ((m = u.match(/^ROLL=?(\d+)$/))) s.roll = m[1];
    else if ((m = tok.match(/^(tr|freq|cov|lags|years|roll|bg|method)=(.+)$/i))) {
      const k = m[1].toLowerCase(), val = m[2];
      if (k === "tr") s.tr = val.toUpperCase();
      else if (k === "freq") s.freq = val.toUpperCase();
      else if (k === "cov") s.cov = val.toUpperCase() === "NONROBUST" ? undefined : val.toUpperCase();
      else if (k === "method") s.method = val.toUpperCase() === "OLS" ? undefined : "GLSAR";
      else (s as any)[k] = val;
    } else side.push(tok);
  }
  if (ys.length) s.y = asId(ys.join(" "));
  s.x = splitTop(xs.join(" ")).map(asId);
  return s;
}

/** The command tail that parseReg turns back into the same Spec (a per-variable TR list travels as TR=…). */
export function toTails(p: Spec): string[] {
  const out: string[] = [];
  if (p.y) out.push(p.y);
  out.push("ON", p.x.join(","));
  if (p.tr) out.push(p.tr.includes(",") ? `TR=${p.tr}` : p.tr);
  if (p.freq) out.push(p.freq);
  if (p.years) out.push(`${p.years}Y`);
  if (p.cov) out.push(p.cov === "HAC" && p.lags ? `HAC${p.lags}` : p.cov);
  if (p.lags && p.cov !== "HAC") out.push(`LAGS=${p.lags}`);
  if (p.bg) out.push(`BG=${p.bg}`);
  if (p.method === "GLSAR") out.push("AR1");
  if (p.roll) out.push(`ROLL${p.roll}`);
  if (p.noconst) out.push("NOCONST");
  return out;
}

/** p-values: < 0.0001 shown as such, otherwise 4 significant digits → number of decimals. */
export const pDecimals = (p: number) => Math.max(0, 3 - Math.floor(Math.log10(p)));
