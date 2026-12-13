// Pure part of the themed TOP pages: which TOP tail opens which theme of /api/newsthemes/top/<theme>.
export type Theme = "eco" | "bon" | "em" | "cm" | "nrg";

export const THEME_TAILS: Readonly<Record<string, Theme>> = {
  ECO: "eco", BON: "bon", EM: "em", CM: "cm", CMD: "cm", NRG: "nrg", ENERGY: "nrg",
};

/** The theme a TOP command's words ask for (the first one wins), or null for the general Top News page. */
export function themeOfTails(tails: string[]): Theme | null {
  for (const w of tails) {
    const theme = THEME_TAILS[w.toUpperCase()];
    if (theme) return theme;
  }
  return null;
}
