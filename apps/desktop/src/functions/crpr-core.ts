// Rating scales as numbers (CRPR): 21 = AAA / Aaa … 12 = BBB- / Baa3 (the last investment grade) … 0 = D. No DOM; tests/fxcore.test.ts.

const SP = ["D", "C", "CC", "CCC-", "CCC", "CCC+", "B-", "B", "B+", "BB-", "BB", "BB+", "BBB-", "BBB", "BBB+", "A-", "A", "A+", "AA-", "AA", "AA+", "AAA"];
const MOODYS: Record<string, number> = { C: 1, Ca: 2, Caa3: 3, Caa2: 4, Caa1: 5, B3: 6, B2: 7, B1: 8, Ba3: 9, Ba2: 10, Ba1: 11, Baa3: 12, Baa2: 13, Baa1: 14, A3: 15, A2: 16, A1: 17, Aa3: 18, Aa2: 19, Aa1: 20, Aaa: 21 };

/** Notch of a rating of any of the three agencies; null for a blank, a withdrawal or an unknown code. */
export function ratingNotch(x: string | null | undefined): number | null {
  if (!x) return null;
  const s = x.trim().replace("−", "-");
  if (MOODYS[s] != null && !SP.includes(s)) return MOODYS[s];
  const i = SP.indexOf(s);
  if (i >= 0) return i;
  return ["SD", "RD", "DDD", "DD"].includes(s) ? 0 : null;
}

/** What an (average) notch means. */
export const scaleLabel = (z: number): [pt: string, en: string] => (z < 0 ? ["—", "—"] : z >= 20.5 ? ["Máximo", "Prime"] : z >= 11.5 ? ["Grau de investimento", "Investment grade"] : z >= 5.5 ? ["Especulativo", "Speculative"] : z >= 0.5 ? ["Alto risco", "Substantial risk"] : ["Default", "Default"]);
