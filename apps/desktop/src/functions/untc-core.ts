// Energy unit conversion (UNTC): pure, no DOM. Volume, mass and energy convert into one another through a product's
// density (t/m³) and net heating value (GJ/t); daily and yearly flows among themselves. Registers no function.

export type Kind = "volume" | "mass" | "energy";
export interface Unit {
  id: string;
  kind: Kind;
  /** Amount in the base of the kind: m³, t or GJ. */
  size: number;
  /** Flows only: how many of this unit's periods fit in a year (365 per day, 1 per year). */
  perYear?: number;
  pt: string;
  en: string;
}
export interface Product {
  id: string;
  pt: string;
  en: string;
  /** t per m³ (typical); null = sold by weight only. */
  density: number | null;
  /** Net heating value, GJ per t (typical). */
  ncv: number;
}

const BBL = 0.158987294928, GAL = 0.003785411784, FT3 = 0.028316846592;
const MMBTU = 1.055055852620; // GJ

const stock = (id: string, kind: Kind, size: number, pt: string, en = pt): Unit => ({ id, kind, size, pt, en });
const flow = (id: string, kind: Kind, size: number, perYear: number, pt: string, en = pt): Unit => ({ id, kind, size, perYear, pt, en });

export const UNITS: Unit[] = [
  stock("bbl", "volume", BBL, "barril (bbl)", "barrel (bbl)"), stock("m3", "volume", 1, "m³"), stock("L", "volume", 0.001, "litro (L)", "litre (L)"),
  stock("gal", "volume", GAL, "galão EUA", "US gallon"), stock("ft3", "volume", FT3, "pé cúbico (ft³)", "cubic foot (ft³)"),
  stock("Mcf", "volume", FT3 * 1e3, "Mcf (mil ft³)", "Mcf (thousand ft³)"), stock("MMcf", "volume", FT3 * 1e6, "MMcf (milhão ft³)", "MMcf (million ft³)"),
  stock("Bcf", "volume", FT3 * 1e9, "Bcf (bilhão ft³)", "Bcf (billion ft³)"), stock("bcm", "volume", 1e9, "bcm (bilhão m³)", "bcm (billion m³)"),
  stock("t", "mass", 1, "tonelada métrica (t)", "metric tonne (t)"), stock("kg", "mass", 0.001, "kg"), stock("Mt", "mass", 1e6, "milhão de t (Mt)", "million t (Mt)"),
  stock("st", "mass", 0.90718474, "tonelada curta (EUA)", "short ton"), stock("lt", "mass", 1.0160469088, "tonelada longa", "long ton"),
  stock("lb", "mass", 0.00045359237, "libra (lb)", "pound (lb)"),
  stock("GJ", "energy", 1, "GJ"), stock("MMBtu", "energy", MMBTU, "MMBtu"), stock("MWh", "energy", 3.6, "MWh"), stock("therm", "energy", MMBTU / 10, "therm"),
  stock("boe", "energy", 5.8 * MMBTU, "boe (barril equivalente)", "boe (barrel of oil equivalent)"),
  stock("toe", "energy", 41.868, "tep (tonelada eq. petróleo)", "toe (tonne of oil equivalent)"),
  stock("tce", "energy", 29.3076, "tec (tonelada eq. carvão)", "tce (tonne of coal equivalent)"),
  flow("bbl/d", "volume", BBL, 365, "barris por dia", "barrels per day"), flow("kbbl/d", "volume", BBL * 1e3, 365, "mil barris por dia", "thousand barrels per day"),
  flow("mb/d", "volume", BBL * 1e6, 365, "milhões de barris por dia", "million barrels per day"), flow("m3/d", "volume", 1, 365, "m³ por dia", "m³ per day"),
  flow("MMcf/d", "volume", FT3 * 1e6, 365, "MMcf por dia", "MMcf per day"), flow("MMm3/d", "volume", 1e6, 365, "milhões de m³ por dia", "million m³ per day"),
  flow("bcm/yr", "volume", 1e9, 1, "bcm por ano", "bcm per year"), flow("t/d", "mass", 1, 365, "toneladas por dia", "tonnes per day"),
  flow("t/yr", "mass", 1, 1, "toneladas por ano", "tonnes per year"), flow("Mt/yr", "mass", 1e6, 1, "milhões de t por ano (Mtpa)", "million t per year (Mtpa)"),
];

// Densities: typical values. Heating values: IPCC 2006 default net calorific values (ethanol and biodiesel: typical).
export const PRODUCTS: Product[] = [
  { id: "crude", pt: "Petróleo (por grau API)", en: "Crude oil (by API gravity)", density: 0.858, ncv: 42.3 },
  { id: "gasoline", pt: "Gasolina", en: "Gasoline", density: 0.745, ncv: 44.3 },
  { id: "diesel", pt: "Diesel", en: "Diesel", density: 0.84, ncv: 43.0 },
  { id: "jet", pt: "Querosene de aviação", en: "Jet fuel", density: 0.8, ncv: 44.1 },
  { id: "fueloil", pt: "Óleo combustível", en: "Residual fuel oil", density: 0.98, ncv: 40.4 },
  { id: "lpg", pt: "GLP", en: "LPG", density: 0.54, ncv: 47.3 },
  { id: "ethanol", pt: "Etanol", en: "Ethanol", density: 0.789, ncv: 26.8 },
  { id: "biodiesel", pt: "Biodiesel", en: "Biodiesel", density: 0.88, ncv: 37.0 },
  { id: "gas", pt: "Gás natural (gasoso)", en: "Natural gas (gaseous)", density: 0.00075, ncv: 48.0 },
  { id: "lng", pt: "GNL (líquido)", en: "LNG (liquid)", density: 0.45, ncv: 48.0 },
  { id: "coal", pt: "Carvão betuminoso", en: "Bituminous coal", density: null, ncv: 25.8 },
];

/** t/m³ of a crude of the given API gravity; null outside the physical range. */
export function densityFromApi(api: number): number | null {
  if (!Number.isFinite(api) || api <= 0 || api >= 100) return null;
  return (141.5 / (api + 131.5)) * 0.999016;
}

/** The base amount of a unit expressed in tonnes, and back; null when the product lacks the factor. */
function toTonnes(x: number, kind: Kind, density: number | null, ncv: number): number | null {
  if (kind === "mass") return x;
  if (kind === "volume") return density ? x * density : null;
  return x / ncv;
}
function fromTonnes(x: number, kind: Kind, density: number | null, ncv: number): number | null {
  if (kind === "mass") return x;
  if (kind === "volume") return density ? x / density : null;
  return x * ncv;
}

/** `value` of `from` in `to`; null when the two cannot be converted (stock against flow, or no density). */
export function convert(value: number, from: Unit, to: Unit, product: { density: number | null; ncv: number }): number | null {
  if (!Number.isFinite(value) || (from.perYear == null) !== (to.perYear == null)) return null;
  let base = value * from.size * (from.perYear ?? 1);
  if (from.kind !== to.kind) {
    const tonnes = toTonnes(base, from.kind, product.density, product.ncv);
    const other = tonnes == null ? null : fromTonnes(tonnes, to.kind, product.density, product.ncv);
    if (other == null) return null;
    base = other;
  }
  return base / (to.size * (to.perYear ?? 1));
}

/** A price per `from` unit expressed per `to` unit (US$/MMBtu -> US$/MWh); null when they cannot be converted. */
export function convertPrice(price: number, from: Unit, to: Unit, product: { density: number | null; ncv: number }): number | null {
  const perOne = convert(1, from, to, product); // how many `to` units one `from` unit holds
  return perOne ? price / perOne : null;
}

/** Significant digits that keep both 0.000159 and 6,290,000 readable. */
export function digitsFor(x: number): number {
  const a = Math.abs(x);
  if (a === 0 || a >= 1000) return 0;
  if (a >= 1) return 3;
  return Math.min(10, Math.ceil(-Math.log10(a)) + 3);
}
