// Pure logic of AGRI / CCAL, BARG, CRVP, AGEX and FXFIX / BDXY / XNDF: the words each command takes and small mappings
// the screens share. No DOM, no settings (tests/agri.test.ts).

export const CROPS: [key: string, pt: string, en: string][] = [
  ["SOJA", "Soja", "Soybeans"], ["MILHO", "Milho", "Corn"], ["TRIGO", "Trigo", "Wheat"], ["ARROZ", "Arroz", "Rice"],
  ["ALGODAO", "Algodão", "Cotton"], ["CAFE", "Café", "Coffee"], ["ACUCAR", "Açúcar e cana", "Sugar and cane"],
  ["ETANOL", "Etanol", "Ethanol"], ["BOI", "Boi", "Cattle and beef"], ["SUINO", "Suíno", "Hogs and pork"],
  ["FRANGO", "Frango", "Poultry"], ["FARELO", "Farelo de soja", "Soybean meal"], ["OLEO", "Óleo de soja", "Soybean oil"],
];
const CROP_WORDS: Record<string, string> = {
  SOY: "SOJA", SOYBEAN: "SOJA", SOYBEANS: "SOJA", CORN: "MILHO", MAIZE: "MILHO", WHEAT: "TRIGO", RICE: "ARROZ", COTTON: "ALGODAO",
  "ALGODÃO": "ALGODAO", COFFEE: "CAFE", "CAFÉ": "CAFE", SUGAR: "ACUCAR", "AÇUCAR": "ACUCAR", "AÇÚCAR": "ACUCAR", CANA: "ACUCAR",
  ETHANOL: "ETANOL", CATTLE: "BOI", BEEF: "BOI", PORK: "SUINO", HOG: "SUINO", "SUÍNO": "SUINO", POULTRY: "FRANGO", CHICKEN: "FRANGO",
  MEAL: "FARELO", OIL: "OLEO", "ÓLEO": "OLEO",
};
export type AgriTab = "BAL" | "BR" | "MKT" | "CAL";
const AGRI_TABS: Record<string, AgriTab> = {
  BAL: "BAL", BALANCO: "BAL", "BALANÇO": "BAL", BR: "BR", BRASIL: "BR", MKT: "MKT", MERCADO: "MKT", MARKET: "MKT",
  CAL: "CAL", CALENDARIO: "CAL", "CALENDÁRIO": "CAL", CALENDAR: "CAL",
};

export const cropOf = (word: string): string | null => {
  const up = word.toUpperCase();
  return CROPS.some((c) => c[0] === up) ? up : CROP_WORDS[up] ?? null;
};

/** "AGRI CAFE BR", "AGRI SOJA UNITED_STATES": crop, tab and (balance) region, in any order. "BRAZIL" (the USDA's spelling)
 *  is the balance's region; the Brazil tab is "BR" or "BRASIL". */
export function parseAgri(tails: string[]) {
  let crop: string | null = null, tab: AgriTab | null = null;
  const rest: string[] = [];
  for (const word of tails) {
    const up = word.toUpperCase();
    if (!crop && cropOf(up)) crop = cropOf(up);
    else if (!tab && AGRI_TABS[up]) tab = AGRI_TABS[up];
    else rest.push(up);
  }
  return { crop, tab, region: rest.join("_") || null };
}

export const regionTail = (region: string) => region.trim().toUpperCase().replace(/\s+/g, "_");

export function agriTails(crop: string, tab: AgriTab, region?: string | null): string[] {
  return [crop, ...(tab === "BAL" ? [] : [tab]), ...(region && tab === "BAL" && region !== "WORLD" ? [region] : [])];
}

export type BargTab = "RATES" | "BASIS" | "BR";
export const BARG_COMMODITIES: [word: string, value: string, pt: string, en: string][] = [
  ["SOJA", "Soybeans", "Soja", "Soybeans"], ["MILHO", "Corn", "Milho", "Corn"], ["SRW", "Soft Red Winter Wheat", "Trigo SRW", "SRW wheat"],
  ["HRW", "Hard Red Winter Wheat", "Trigo HRW", "HRW wheat"], ["HRS", "Hard Red Spring Wheat", "Trigo HRS", "HRS wheat"],
  ["SORGO", "Sorghum", "Sorgo", "Sorghum"],
];

export function parseBarg(tails: string[]) {
  const up = tails.map((x) => x.toUpperCase());
  const tab: BargTab = up.some((x) => x === "BASE" || x === "BASIS") ? "BASIS" : up.some((x) => x === "BRASIL" || x === "BR" || x === "BRAZIL") ? "BR" : "RATES";
  const y = up.map((x) => /^(\d{1,2})Y$/.exec(x)).find(Boolean);
  const commodity = BARG_COMMODITIES.find((c) => up.includes(c[0]) || up.includes(cropWordOf(c[0])))?.[0] ?? "SOJA";
  return { tab, years: y ? Math.max(1, Math.min(10, Number(y[1]))) : null, commodity };
}
const cropWordOf = (c: string) => (c === "SOJA" ? "SOYBEANS" : c === "MILHO" ? "CORN" : c === "SORGO" ? "SORGHUM" : c);

export type FxTab = "MATRIX" | "PAIR" | "INDEX" | "NDF";
export const BASKETS = ["BROAD", "G6", "EQUAL"] as const;

export function parseFxfix(tails: string[]) {
  const up = tails.map((x) => x.toUpperCase().replace("/", ""));
  const basket = BASKETS.find((b) => up.includes(b)) ?? "BROAD";
  const y = up.map((x) => /^(\d{1,2})Y$/.exec(x)).find(Boolean);
  const d = up.map((x) => /^(\d{1,3})D$/.exec(x)).find(Boolean);
  const pair = up.find((x) => /^[A-Z]{6}$/.test(x) && !["MATRIZ", "MATRIX"].includes(x)) ?? null;
  const quote: "USD" | "BRL" = up.includes("BRL") ? "BRL" : "USD";
  const tab: FxTab = up.includes("NDF") ? "NDF"
    : up.some((x) => x === "INDEX" || x === "INDICE" || x === "ÍNDICE" || (BASKETS as readonly string[]).includes(x)) ? "INDEX"
    : pair ? "PAIR" : "MATRIX";
  return { tab, pair, quote, basket, years: y ? Math.max(1, Math.min(20, Number(y[1]))) : 5, days: d ? Math.max(7, Math.min(365, Number(d[1]))) : 90 };
}

/** Decimals a rate is quoted with: more for small numbers (JPYBRL 0.0356). */
export const rateDigits = (v: number) => (v >= 100 ? 2 : v >= 10 ? 3 : v >= 0.1 ? 4 : 6);

/** A WASDE-style marketing-year label for the screen: "2026/27 (proj.)". */
export const myLabel = (my: string, flag?: string) => (flag ? `${my} (${flag.replace(/\.$/, "").toLowerCase()}.)` : my);

/** Months since `ym` ("2026-02"), seen from `today` (ISO date): old prices are flagged. */
export function monthsOld(ym: string, today: string): number {
  return (Number(today.slice(0, 4)) - Number(ym.slice(0, 4))) * 12 + Number(today.slice(5, 7)) - Number(ym.slice(5, 7));
}

/** "plant", "harvest", "both" or "" for a month of a crop-calendar window. */
export function phaseOf(w: { plant: number[]; harvest: number[] }, month: number): "plant" | "harvest" | "both" | "" {
  const p = w.plant.includes(month), h = w.harvest.includes(month);
  return p && h ? "both" : p ? "plant" : h ? "harvest" : "";
}

export type RatioKind = "pct" | "num";
export const ratioKind = (unit: string): RatioKind => (unit === "%" ? "pct" : "num");
