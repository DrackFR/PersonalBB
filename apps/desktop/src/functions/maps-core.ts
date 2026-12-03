// MAPS core (functions/maps.ts): the pure parts of Global Perspectives — no DOM, no Leaflet. Coordinates are [lat, lon]
// everywhere inside the app (Leaflet's order); GeoJSON in and out is [lon, lat] and converted at the edges only.
//  - geometry: great-circle distance, path length, point in polygon / circle / box, segment vs box and segment vs
//    segment, the features a drawn zone hits, the zone's area (spherical), a circle as a polygon, great-circle arcs;
//  - data: the worker's layer payloads (plain rows or GeoJSON) normalised into one feature shape, pipeline classes,
//    table rows, search suggestions, the local impact summary of a zone;
//  - the command line's words (parseMapsTails) and the saved custom maps (SavedMapRec, shared with G <GO> through
//    localStorage "pbb.maps.saved").
// Tests: tests/maps-core.test.ts.

export type LatLon = [number, number];
export type BBox = [number, number, number, number]; // south, west, north, east

export const LAYER_KEYS = ["pipelines", "trade_flows", "chokepoints", "facilities", "climate_risk", "geopolitics", "live_vessels", "live_aircraft"] as const;
export type LayerKey = (typeof LAYER_KEYS)[number];
export const isLayerKey = (x: unknown): x is LayerKey => typeof x === "string" && (LAYER_KEYS as readonly string[]).includes(x);

export const LAYER_NAMES: Record<LayerKey, [string, string]> = {
  pipelines: ["Gasodutos e oleodutos", "Pipelines"],
  trade_flows: ["Fluxos de comércio marítimo", "Maritime trade flows"],
  chokepoints: ["Pontos de estrangulamento", "Chokepoints"],
  facilities: ["Instalações industriais", "Manufacturing facilities"],
  climate_risk: ["Risco climático e físico", "Climate & physical risk"],
  geopolitics: ["Geopolítica", "Geopolitics"],
  live_vessels: ["Navios (AIS ao vivo)", "Live vessels (AIS)"],
  live_aircraft: ["Aeronaves (ADS-B ao vivo)", "Live aircraft (ADS-B)"],
};

/** The dataset browser's categories (the worker's /api/maps/catalog may replace labels and add sources and counts). */
export interface CatalogLayer { key: LayerKey; label: [string, string]; source?: string; description?: [string, string] | string; count?: number | null }
export interface CatalogCategory { id: string; label: [string, string]; layers: CatalogLayer[] }

export const DEFAULT_CATEGORIES: CatalogCategory[] = [
  { id: "trade", label: ["Comércio e transporte marítimo", "Trade Flows & Maritime"], layers: [{ key: "trade_flows", label: LAYER_NAMES.trade_flows }, { key: "chokepoints", label: LAYER_NAMES.chokepoints }] },
  { id: "energy", label: ["Energia e dutos", "Energy & Pipelines"], layers: [{ key: "pipelines", label: LAYER_NAMES.pipelines }] },
  { id: "supply", label: ["Manufatura e cadeia de suprimentos", "Manufacturing & Supply Chain"], layers: [{ key: "facilities", label: LAYER_NAMES.facilities }] },
  { id: "climate", label: ["Clima e risco físico", "Climate & Physical Risk"], layers: [{ key: "climate_risk", label: LAYER_NAMES.climate_risk }] },
  { id: "geo", label: ["Geopolítica e tráfego ao vivo", "Geopolitics & Live Traffic"], layers: [{ key: "geopolitics", label: LAYER_NAMES.geopolitics }, { key: "live_vessels", label: LAYER_NAMES.live_vessels }, { key: "live_aircraft", label: LAYER_NAMES.live_aircraft }] },
];

/** One-click dataset presets of the browser (and of the ENERGY / TRADE / … words). */
export const PRESETS: Record<string, { label: [string, string]; layers: LayerKey[] }> = {
  ENERGY: { label: ["Segurança energética", "Energy security"], layers: ["pipelines", "chokepoints", "geopolitics"] },
  TRADE: { label: ["Comércio marítimo", "Maritime trade"], layers: ["trade_flows", "chokepoints", "live_vessels"] },
  SUPPLY: { label: ["Risco na cadeia de suprimentos", "Supply-chain risk"], layers: ["facilities", "chokepoints", "climate_risk"] },
  CLIMATE: { label: ["Exposição climática", "Climate exposure"], layers: ["climate_risk", "facilities", "pipelines"] },
  GEO: { label: ["Pontos quentes geopolíticos", "Geopolitical hot spots"], layers: ["geopolitics", "chokepoints", "trade_flows"] },
  ALL: { label: ["Tudo", "Everything"], layers: ["pipelines", "trade_flows", "chokepoints", "facilities", "climate_risk", "geopolitics"] },
};
export const DEFAULT_LAYERS: LayerKey[] = ["pipelines", "trade_flows", "chokepoints"];

export const REGIONS: Record<string, { label: [string, string]; bbox: BBox }> = {
  GLOBAL: { label: ["Global", "Global"], bbox: [-55, -170, 72, 180] },
  EUROPE: { label: ["Europa", "Europe"], bbox: [34, -12, 66, 45] },
  AMERICAS: { label: ["Américas", "Americas"], bbox: [-56, -128, 60, -30] },
  ASIA: { label: ["Ásia", "Asia"], bbox: [-11, 60, 55, 150] },
  MIDEAST: { label: ["Oriente Médio", "Middle East"], bbox: [11, 30, 42, 64] },
  BRAZIL: { label: ["Brasil", "Brazil"], bbox: [-34, -74, 6, -34] },
};
export const REGION_KEYS = Object.keys(REGIONS);

// ------------------------------------------------------------------------------------------------------- geometry

const R_KM = 6371.0088;
const rad = (d: number) => (d * Math.PI) / 180;
const degOf = (r: number) => (r * 180) / Math.PI;
export const KM_PER_NM = 1.852;
export const kmToNm = (km: number) => km / KM_PER_NM;

/** Great-circle distance in km (haversine, mean Earth radius). */
export function haversineKm(a: LatLon, b: LatLon): number {
  const dLat = rad(b[0] - a[0]), dLon = rad(b[1] - a[1]);
  const h = Math.sin(dLat / 2) ** 2 + Math.cos(rad(a[0])) * Math.cos(rad(b[0])) * Math.sin(dLon / 2) ** 2;
  return 2 * R_KM * Math.asin(Math.min(1, Math.sqrt(h)));
}

/** Length of a path (sum of its legs), km. */
export const pathKm = (pts: LatLon[]) => pts.reduce((s, p, i) => (i ? s + haversineKm(pts[i - 1], p) : 0), 0);

/** The point `km` away from `from` on bearing `brgDeg` (0 = north). */
export function destination(from: LatLon, brgDeg: number, km: number): LatLon {
  const d = km / R_KM, b = rad(brgDeg), la = rad(from[0]), lo = rad(from[1]);
  const la2 = Math.asin(Math.sin(la) * Math.cos(d) + Math.cos(la) * Math.sin(d) * Math.cos(b));
  const lo2 = lo + Math.atan2(Math.sin(b) * Math.sin(d) * Math.cos(la), Math.cos(d) - Math.sin(la) * Math.sin(la2));
  return [degOf(la2), ((degOf(lo2) + 540) % 360) - 180];
}

/** A circle as a closed polygon ring of `n` points (no repeated first point). */
export const circleRing = (center: LatLon, radiusKm: number, n = 64): LatLon[] =>
  Array.from({ length: n }, (_, i) => destination(center, (360 * i) / n, radiusKm));

/** Points along the great circle from a to b (both ends included), for supply-chain arcs. */
export function greatCircle(a: LatLon, b: LatLon, n = 32): LatLon[] {
  const [p1, l1, p2, l2] = [rad(a[0]), rad(a[1]), rad(b[0]), rad(b[1])];
  const d = 2 * Math.asin(Math.sqrt(Math.sin((p2 - p1) / 2) ** 2 + Math.cos(p1) * Math.cos(p2) * Math.sin((l2 - l1) / 2) ** 2));
  if (!(d > 1e-9)) return [a, b];
  const out: LatLon[] = [];
  let prevLon: number | null = null;
  for (let i = 0; i <= n; i++) {
    const f = i / n;
    const A = Math.sin((1 - f) * d) / Math.sin(d), B = Math.sin(f * d) / Math.sin(d);
    const x = A * Math.cos(p1) * Math.cos(l1) + B * Math.cos(p2) * Math.cos(l2);
    const y = A * Math.cos(p1) * Math.sin(l1) + B * Math.cos(p2) * Math.sin(l2);
    const z = A * Math.sin(p1) + B * Math.sin(p2);
    let lon = degOf(Math.atan2(y, x));
    // keep the line continuous across the antimeridian (Leaflet draws longitudes beyond ±180 fine)
    if (prevLon != null) while (lon - prevLon > 180) lon -= 360;
    if (prevLon != null) while (prevLon - lon > 180) lon += 360;
    prevLon = lon;
    out.push([degOf(Math.atan2(z, Math.sqrt(x * x + y * y))), lon]);
  }
  return out;
}

/** Ray casting on lat/lon (planar; fine for zones a person draws). The ring may or may not repeat its first point. */
export function pointInPolygon(pt: LatLon, ring: LatLon[]): boolean {
  let inside = false;
  const [y, x] = pt;
  for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
    const [yi, xi] = ring[i], [yj, xj] = ring[j];
    if ((yi > y) !== (yj > y) && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) inside = !inside;
  }
  return inside;
}

export const pointInBox = (p: LatLon, b: BBox) => p[0] >= b[0] && p[0] <= b[2] && p[1] >= b[1] && p[1] <= b[3];

/** Whether segment a–b crosses or touches box b (Liang–Barsky clipping on lat/lon). */
export function segmentIntersectsBox(a: LatLon, c: LatLon, box: BBox): boolean {
  if (pointInBox(a, box) || pointInBox(c, box)) return true;
  const [x0, y0, x1, y1] = [a[1], a[0], c[1], c[0]];
  const dx = x1 - x0, dy = y1 - y0;
  const p = [-dx, dx, -dy, dy];
  const q = [x0 - box[1], box[3] - x0, y0 - box[0], box[2] - y0];
  let t0 = 0, t1 = 1;
  for (let i = 0; i < 4; i++) {
    if (p[i] === 0) { if (q[i] < 0) return false; continue; }
    const r = q[i] / p[i];
    if (p[i] < 0) { if (r > t1) return false; if (r > t0) t0 = r; }
    else { if (r < t0) return false; if (r < t1) t1 = r; }
  }
  return t0 <= t1;
}

const orient = (a: LatLon, b: LatLon, c: LatLon) => (b[1] - a[1]) * (c[0] - a[0]) - (b[0] - a[0]) * (c[1] - a[1]);
const onSeg = (a: LatLon, b: LatLon, c: LatLon) =>
  Math.min(a[1], b[1]) <= c[1] && c[1] <= Math.max(a[1], b[1]) && Math.min(a[0], b[0]) <= c[0] && c[0] <= Math.max(a[0], b[0]);

/** Whether segments p1–p2 and p3–p4 intersect (touching counts). */
export function segmentsIntersect(p1: LatLon, p2: LatLon, p3: LatLon, p4: LatLon): boolean {
  const d1 = orient(p3, p4, p1), d2 = orient(p3, p4, p2), d3 = orient(p1, p2, p3), d4 = orient(p1, p2, p4);
  if (((d1 > 0 && d2 < 0) || (d1 < 0 && d2 > 0)) && ((d3 > 0 && d4 < 0) || (d3 < 0 && d4 > 0))) return true;
  return (d1 === 0 && onSeg(p3, p4, p1)) || (d2 === 0 && onSeg(p3, p4, p2)) || (d3 === 0 && onSeg(p1, p2, p3)) || (d4 === 0 && onSeg(p1, p2, p4));
}

/** Shortest distance from p to segment a–b, km (local equirectangular projection around p; exact enough below ~1000 km). */
export function pointSegmentKm(p: LatLon, a: LatLon, b: LatLon): number {
  const k = Math.cos(rad(p[0]));
  const ax = (a[1] - p[1]) * k, ay = a[0] - p[0], bx = (b[1] - p[1]) * k, by = b[0] - p[0];
  const dx = bx - ax, dy = by - ay;
  const len2 = dx * dx + dy * dy;
  const f = len2 ? Math.max(0, Math.min(1, -(ax * dx + ay * dy) / len2)) : 0;
  const cx = ax + f * dx, cy = ay + f * dy;
  return Math.sqrt(cx * cx + cy * cy) * (Math.PI / 180) * R_KM;
}

/** A zone the user drew. */
export type Zone =
  | { type: "polygon"; points: LatLon[] }
  | { type: "circle"; center: LatLon; radiusKm: number }
  | { type: "bbox"; bbox: BBox };

/** The zone as a ring (a circle approximated by 64 points, a box by its 4 corners). */
export function zoneRing(z: Zone): LatLon[] {
  if (z.type === "polygon") return z.points;
  if (z.type === "circle") return circleRing(z.center, z.radiusKm);
  const [s, w, n, e] = z.bbox;
  return [[s, w], [n, w], [n, e], [s, e]];
}

export function zoneBBox(z: Zone): BBox {
  if (z.type === "bbox") return z.bbox;
  return ringBBox(zoneRing(z));
}

export function ringBBox(ring: LatLon[]): BBox {
  let s = Infinity, w = Infinity, n = -Infinity, e = -Infinity;
  for (const [la, lo] of ring) { s = Math.min(s, la); n = Math.max(n, la); w = Math.min(w, lo); e = Math.max(e, lo); }
  return [s, w, n, e];
}

export function pointInZone(p: LatLon, z: Zone): boolean {
  if (z.type === "circle") return haversineKm(z.center, p) <= z.radiusKm;
  if (z.type === "bbox") return pointInBox(p, z.bbox);
  return pointInPolygon(p, z.points);
}

/** Whether polyline `pts` enters zone z (a vertex inside, or a leg crossing its edge). */
export function lineHitsZone(pts: LatLon[], z: Zone): boolean {
  if (!pts.length) return false;
  if (pts.some((p) => pointInZone(p, z))) return true;
  if (z.type === "bbox") return pts.some((p, i) => i > 0 && segmentIntersectsBox(pts[i - 1], p, z.bbox));
  if (z.type === "circle") return pts.some((p, i) => i > 0 && pointSegmentKm(z.center, pts[i - 1], p) <= z.radiusKm);
  const ring = z.points;
  for (let i = 1; i < pts.length; i++) {
    for (let j = 0, k = ring.length - 1; j < ring.length; k = j++) if (segmentsIntersect(pts[i - 1], pts[i], ring[k], ring[j])) return true;
  }
  return false;
}

/** Whether polygon `ring` overlaps zone z (either contains a vertex of the other, or their edges cross). */
export function polygonHitsZone(ring: LatLon[], z: Zone): boolean {
  if (!ring.length) return false;
  if (lineHitsZone([...ring, ring[0]], z)) return true;
  const zr = zoneRing(z);
  return zr.some((p) => pointInPolygon(p, ring)) || (z.type === "circle" && pointInPolygon(z.center, ring));
}

/** Area of a ring in km² (spherical excess on the authalic sphere, the formula of d3/turf). */
export function ringAreaKm2(ring: LatLon[]): number {
  if (ring.length < 3) return 0;
  let sum = 0;
  for (let i = 0; i < ring.length; i++) {
    const [la1, lo1] = ring[i], [la2, lo2] = ring[(i + 1) % ring.length];
    sum += rad(lo2 - lo1) * (2 + Math.sin(rad(la1)) + Math.sin(rad(la2)));
  }
  return Math.abs((sum * R_KM * R_KM) / 2);
}

export function zoneAreaKm2(z: Zone): number {
  if (z.type === "circle") return 2 * Math.PI * R_KM * R_KM * (1 - Math.cos(z.radiusKm / R_KM));
  return ringAreaKm2(zoneRing(z));
}

/** A zone as the body's `geometry` of POST /api/maps/spatial: a GeoJSON Polygon ([lon, lat], closed ring) carrying the
 *  drawn shape too (shape, center and radius_km for a circle, bbox for a box), so the worker can be exact. */
export function zoneToGeoJson(z: Zone): Record<string, unknown> {
  const ring = zoneRing(z).map(([la, lo]) => [round6(lo), round6(la)]);
  if (ring.length) ring.push([...ring[0]]);
  const g: Record<string, unknown> = { type: "Polygon", coordinates: [ring], shape: z.type };
  if (z.type === "circle") { g.center = [round6(z.center[1]), round6(z.center[0])]; g.radius_km = round6(z.radiusKm); }
  if (z.type === "bbox") g.bbox = [z.bbox[1], z.bbox[0], z.bbox[3], z.bbox[2]]; // GeoJSON order: west, south, east, north
  return g;
}
const round6 = (x: number) => Math.round(x * 1e6) / 1e6;

/** The centre of a zone (circle centre, ring centroid by vertex mean). */
export function zoneCenter(z: Zone): LatLon {
  if (z.type === "circle") return z.center;
  const r = zoneRing(z);
  return [r.reduce((s, p) => s + p[0], 0) / r.length, r.reduce((s, p) => s + p[1], 0) / r.length];
}

// ------------------------------------------------------------------------------------------------------- features

export type Shape = "point" | "line" | "polygon";

/** One map feature in the app's shape, whatever the worker sent (plain row or GeoJSON Feature). */
export interface MapFeature {
  id: string;
  layer: LayerKey;
  name: string;
  shape: Shape;
  /** point: one [lat, lon]; line: the path(s); polygon: the outer ring(s). */
  point?: LatLon;
  lines?: LatLon[][];
  rings?: LatLon[][];
  /** everything else the worker said about it */
  props: Record<string, any>;
  tickers: string[];
}

const num = (x: unknown): number | null => (typeof x === "number" && Number.isFinite(x) ? x : typeof x === "string" && x.trim() !== "" && Number.isFinite(Number(x)) ? Number(x) : null);
const isLL = (p: unknown): p is LatLon => Array.isArray(p) && p.length >= 2 && num(p[0]) != null && num(p[1]) != null;
const ll = (p: any): LatLon => [Number(p[0]), Number(p[1])];
const swap = (p: any): LatLon => [Number(p[1]), Number(p[0])];
const validLL = (p: LatLon) => Math.abs(p[0]) <= 90 && Math.abs(p[1]) <= 540;

/** Tickers named by a row: `ticker`, `tickers` (array or comma list), `companies[].ticker`, `operator_ticker`, `owners[]`. */
export function tickersOf(p: Record<string, any>): string[] {
  const out: string[] = [];
  const add = (x: unknown) => {
    if (typeof x === "string") for (const s of x.split(/[,;]/)) { const v = s.trim().toUpperCase(); if (v && v.length <= 24 && !out.includes(v)) out.push(v); }
    else if (x && typeof x === "object" && typeof (x as any).ticker === "string") add((x as any).ticker);
  };
  for (const k of ["ticker", "operator_ticker", "owner_ticker"]) add(p[k]);
  for (const k of ["tickers", "companies", "owners", "exposed_tickers"]) if (Array.isArray(p[k])) p[k].forEach(add); else if (typeof p[k] === "string" && k === "tickers") add(p[k]);
  return out;
}

/** GeoJSON geometry → app shape (coordinates swapped to [lat, lon]); null for anything unusable. */
export function fromGeoJsonGeometry(g: any): Pick<MapFeature, "shape" | "point" | "lines" | "rings"> | null {
  if (!g || typeof g !== "object") return null;
  const c = g.coordinates;
  switch (g.type) {
    case "Point": return isLL(c) ? { shape: "point", point: swap(c) } : null;
    case "MultiPoint": return Array.isArray(c) && isLL(c[0]) ? { shape: "point", point: swap(c[0]) } : null;
    case "LineString": return Array.isArray(c) && c.filter(isLL).length >= 2 ? { shape: "line", lines: [c.filter(isLL).map(swap)] } : null;
    case "MultiLineString": {
      const lines = (Array.isArray(c) ? c : []).map((l: any) => (Array.isArray(l) ? l.filter(isLL).map(swap) : [])).filter((l: LatLon[]) => l.length >= 2);
      return lines.length ? { shape: "line", lines } : null;
    }
    case "Polygon": {
      const r = Array.isArray(c) && Array.isArray(c[0]) ? c[0].filter(isLL).map(swap) : [];
      return r.length >= 3 ? { shape: "polygon", rings: [r] } : null;
    }
    case "MultiPolygon": {
      const rings = (Array.isArray(c) ? c : []).map((p: any) => (Array.isArray(p) && Array.isArray(p[0]) ? p[0].filter(isLL).map(swap) : [])).filter((r: LatLon[]) => r.length >= 3);
      return rings.length ? { shape: "polygon", rings } : null;
    }
    case "GeometryCollection": return Array.isArray(g.geometries) ? g.geometries.map(fromGeoJsonGeometry).find(Boolean) ?? null : null;
    default: return null;
  }
}

/** A plain row's geometry: lat/lon (or latitude/longitude, or a [lat, lon] `coords`/`location`) for a point; `path`,
 *  `line`, `coords` or `route` ([[lat, lon], …]) for a line; `polygon`/`ring`/`area` for a polygon; a circle as
 *  lat/lon + `radius_km`; or a GeoJSON `geometry`. */
function rowGeometry(r: Record<string, any>): Pick<MapFeature, "shape" | "point" | "lines" | "rings"> | null {
  if (r.geometry) {
    const g = fromGeoJsonGeometry(r.geometry);
    if (g) return g;
  }
  for (const k of ["polygon", "ring", "area"]) {
    const v = r[k];
    if (Array.isArray(v) && v.length >= 3 && v.every(isLL)) return { shape: "polygon", rings: [v.map(ll)] };
    if (Array.isArray(v) && v.length && Array.isArray(v[0]) && Array.isArray(v[0][0])) {
      const rings = v.map((x: any) => (Array.isArray(x) ? x.filter(isLL).map(ll) : [])).filter((x: LatLon[]) => x.length >= 3);
      if (rings.length) return { shape: "polygon", rings };
    }
  }
  for (const k of ["path", "line", "route", "coords", "points"]) {
    const v = r[k];
    if (Array.isArray(v) && v.length >= 2 && v.every(isLL)) return { shape: "line", lines: [v.map(ll)] };
    if (Array.isArray(v) && v.length && Array.isArray(v[0]) && Array.isArray(v[0][0])) {
      const lines = v.map((x: any) => (Array.isArray(x) ? x.filter(isLL).map(ll) : [])).filter((x: LatLon[]) => x.length >= 2);
      if (lines.length) return { shape: "line", lines };
    }
  }
  const lat = num(r.lat ?? r.latitude), lon = num(r.lon ?? r.lng ?? r.longitude);
  let p: LatLon | null = lat != null && lon != null ? [lat, lon] : null;
  for (const k of ["location", "coords", "position"]) if (!p && isLL(r[k])) p = ll(r[k]);
  if (!p) return null;
  const rk = num(r.radius_km);
  if (rk != null && rk > 0) return { shape: "polygon", rings: [circleRing(p, rk, 48)], point: p };
  return { shape: "point", point: p };
}

/** One layer of /api/maps/layers (an array of rows or GeoJSON Features, or a FeatureCollection) → features. Rows
 *  without a usable geometry are dropped; ids are kept or made unique ("<layer>:<n>"). */
export function normalizeLayer(layer: LayerKey, raw: unknown): MapFeature[] {
  const list: any[] = Array.isArray(raw) ? raw : raw && typeof raw === "object" && Array.isArray((raw as any).features) ? (raw as any).features
    : raw && typeof raw === "object" && Array.isArray((raw as any).items) ? (raw as any).items : [];
  const out: MapFeature[] = [];
  const seen = new Set<string>();
  list.forEach((x, i) => {
    if (!x || typeof x !== "object") return;
    const isGeo = x.type === "Feature";
    const props: Record<string, any> = isGeo ? { ...(x.properties ?? {}) } : { ...x };
    const g = isGeo ? fromGeoJsonGeometry(x.geometry) : rowGeometry(x);
    if (!g) return;
    if (g.point && !validLL(g.point)) return;
    for (const k of ["geometry", "path", "line", "route", "coords", "points", "polygon", "ring", "area"]) delete props[k];
    let id = String(x.id ?? props.id ?? `${layer}:${i}`);
    if (seen.has(id)) id = `${id}#${i}`;
    seen.add(id);
    const name = String(props.name ?? props.title ?? props.label ?? props.callsign ?? props.mmsi ?? id);
    out.push({ id, layer, name, ...g, props, tickers: tickersOf(props) });
  });
  return out;
}

/** The `layers` object of /api/maps/layers → one flat list (unknown layer names ignored). */
export function normalizeLayers(layers: unknown): MapFeature[] {
  if (!layers || typeof layers !== "object") return [];
  return LAYER_KEYS.flatMap((k) => normalizeLayer(k, (layers as any)[k]));
}

/** Every vertex of a feature (for bounds and centring). */
export function featureVertices(f: MapFeature): LatLon[] {
  if (f.shape === "point") return f.point ? [f.point] : [];
  if (f.shape === "line") return (f.lines ?? []).flat();
  return (f.rings ?? []).flat();
}

/** The point to fly to / anchor a card on. */
export function featureAnchor(f: MapFeature): LatLon | null {
  if (f.point) return f.point;
  const v = featureVertices(f);
  if (!v.length) return null;
  if (f.shape === "line") { const l = f.lines![0]; return l[Math.floor(l.length / 2)]; }
  return [v.reduce((s, p) => s + p[0], 0) / v.length, v.reduce((s, p) => s + p[1], 0) / v.length];
}

export function featureHitsZone(f: MapFeature, z: Zone): boolean {
  if (f.shape === "point") return !!f.point && pointInZone(f.point, z);
  if (f.shape === "line") return (f.lines ?? []).some((l) => lineHitsZone(l, z));
  return (f.rings ?? []).some((r) => polygonHitsZone(r, z));
}

/** The features a zone hits, in their original order. */
export const filterFeaturesByGeometry = (features: MapFeature[], z: Zone) => features.filter((f) => featureHitsZone(f, z));

// ------------------------------------------------------------------------------------------------------- classes

export type PipeClass = "big" | "mid" | "small" | "planned" | "down";
export const PIPE_CLASSES: PipeClass[] = ["big", "mid", "small", "planned", "down"];
export const PIPE_NAMES: Record<PipeClass, [string, string]> = {
  big: ['36" ou mais', '36" and over'], mid: ['24" a 36"', '24" to 36"'], small: ['Menos de 24"', 'Under 24"'],
  planned: ["Planejado / proposto", "Planned / Proposed"], down: ["Fora de operação", "Not operational"],
};

/** A pipeline's legend class: status first (planned, proposed or under construction; idle, shut or damaged), then the
 *  diameter in inches (diameter_in, or diameter_mm / 25.4). Unknown diameter reads as the middle class. */
export function pipelineClass(p: Record<string, any>): PipeClass {
  const st = String(p.status ?? "").toLowerCase();
  if (/plan|propos|construct|announc|fid|develop/.test(st)) return "planned";
  if (/not.?oper|idle|shut|suspend|damag|inactive|halt|offline|mothball|abandon|retired|cancel/.test(st)) return "down";
  const inch = num(p.diameter_in) ?? (num(p.diameter_mm) != null ? num(p.diameter_mm)! / 25.4 : null) ?? num(p.diameter);
  if (inch == null) return "mid";
  return inch >= 36 ? "big" : inch >= 24 ? "mid" : "small";
}

/** Severity 0..3 of a climate / geopolitics row: `severity` or `risk` as a word or a number (0–1, 0–5 or 0–100). */
export function severityOf(p: Record<string, any>): 0 | 1 | 2 | 3 {
  const v = p.severity ?? p.risk ?? p.level ?? p.intensity ?? p.score;
  if (typeof v === "string" && num(v) == null) {
    const s = v.toLowerCase();
    return /extreme|severe|critical|very.?high|alto|crít/.test(s) ? 3 : /high|elev/.test(s) ? 2 : /med|moder/.test(s) ? 1 : 0;
  }
  const n = num(v);
  if (n == null) return 1;
  const x = n <= 1 ? n : n <= 5 ? n / 5 : n / 100;
  return x >= 0.75 ? 3 : x >= 0.5 ? 2 : x >= 0.25 ? 1 : 0;
}

/** The main category word of a feature (commodity, hazard, facility type, event kind) for filters and the table. */
export function categoryOf(f: MapFeature): string {
  const p = f.props;
  const v = f.layer === "climate_risk" ? p.hazard ?? p.kind ?? p.type
    : f.layer === "facilities" ? p.type ?? p.kind ?? p.sector ?? p.industry
    : f.layer === "geopolitics" ? p.kind ?? p.type ?? p.category
    : p.commodity ?? p.cargo ?? p.product ?? p.type ?? p.kind;
  return v == null ? "" : String(v);
}

/** The headline number of a feature and its unit: capacity, volume, share, value… */
export function metricOf(f: MapFeature): { value: number | null; unit: string } {
  const p = f.props;
  for (const [k, u] of [["capacity", p.capacity_unit ?? p.unit], ["volume", p.unit ?? p.volume_unit], ["flow", p.unit], ["share_pct", "%"], ["transits", p.unit ?? "/day"],
                        ["value_usd", "US$"], ["value", p.unit], ["exposure_usd", "US$"], ["speed_kn", "kn"]] as [string, unknown][]) {
    const n = num(p[k]);
    if (n != null) return { value: n, unit: u == null ? "" : String(u) };
  }
  return { value: null, unit: "" };
}

export const countryOf = (f: MapFeature): string => String(f.props.country ?? (Array.isArray(f.props.countries) ? f.props.countries.join(", ") : f.props.countries ?? "") ?? "");

export interface FeatureFilter { commodity?: string; hazard?: string; facility?: string }

/** The sidebar's filters: commodity applies to pipelines and trade flows, hazard to climate, facility to facilities. */
export function applyFilter(fs: MapFeature[], f: FeatureFilter): MapFeature[] {
  const eq = (a: string, b?: string) => !b || a.toLowerCase() === b.toLowerCase();
  return fs.filter((x) =>
    (x.layer === "pipelines" || x.layer === "trade_flows" ? eq(categoryOf(x), f.commodity)
      : x.layer === "climate_risk" ? eq(categoryOf(x), f.hazard)
      : x.layer === "facilities" ? eq(categoryOf(x), f.facility) : true));
}

/** Distinct non-empty category words of the given layers, sorted. */
export function categoriesIn(fs: MapFeature[], layers: LayerKey[]): string[] {
  return [...new Set(fs.filter((f) => layers.includes(f.layer)).map(categoryOf).filter(Boolean))].sort((a, b) => a.localeCompare(b));
}

// ------------------------------------------------------------------------------------------------------- impact

export interface Impact {
  area_km2: number;
  total_hits: number;
  by_layer: Partial<Record<LayerKey, number>>;
  exposed_tickers: string[];
  risk_score: number;
  summary_pt?: string;
  summary_en?: string;
  local: boolean;
}

const RISK_W: Record<LayerKey, number> = { pipelines: 8, trade_flows: 6, chokepoints: 14, facilities: 5, climate_risk: 10, geopolitics: 12, live_vessels: 0.5, live_aircraft: 0.2 };

/** The local reading of a zone, shown at once while the worker computes its own (POST /api/maps/spatial). The risk score
 *  (0–100) weighs what is inside by layer and by severity; it is a screen aid, not a model. */
export function localImpact(z: Zone, hits: MapFeature[]): Impact {
  const by: Partial<Record<LayerKey, number>> = {};
  const tick: string[] = [];
  let raw = 0;
  for (const f of hits) {
    by[f.layer] = (by[f.layer] ?? 0) + 1;
    for (const x of f.tickers) if (!tick.includes(x)) tick.push(x);
    const sev = f.layer === "climate_risk" || f.layer === "geopolitics" ? 0.5 + severityOf(f.props) / 2 : 1;
    raw += RISK_W[f.layer] * sev;
  }
  const area = zoneAreaKm2(z);
  const risk = Math.round(100 * (1 - Math.exp(-raw / 60)));
  return {
    area_km2: area, total_hits: hits.length, by_layer: by, exposed_tickers: tick, risk_score: risk, local: true,
    summary_pt: `${hits.length} elementos na zona (${Math.round(area).toLocaleString("pt-BR")} km²); ${tick.length} tickers expostos.`,
    summary_en: `${hits.length} features in the zone (${Math.round(area).toLocaleString("en-US")} km²); ${tick.length} exposed tickers.`,
  };
}

/** The worker's answer read defensively (numbers may be missing), local values filling the gaps. */
export function mergeImpact(local: Impact, srv: any): Impact {
  if (!srv || typeof srv !== "object") return local;
  const by: Partial<Record<LayerKey, number>> = {};
  if (srv.by_layer && typeof srv.by_layer === "object") for (const [k, v] of Object.entries(srv.by_layer)) {
    const cnt = Array.isArray(v) ? v.length : num(v);
    if (isLayerKey(k) && cnt != null) by[k] = cnt;
  }
  return {
    area_km2: num(srv.area_km2) ?? local.area_km2,
    total_hits: num(srv.total_hits) ?? local.total_hits,
    by_layer: Object.keys(by).length ? by : local.by_layer,
    exposed_tickers: Array.isArray(srv.exposed_tickers) ? tickersOf({ tickers: srv.exposed_tickers }) : local.exposed_tickers,
    risk_score: num(srv.risk_score) ?? local.risk_score,
    summary_pt: typeof srv.summary_pt === "string" ? srv.summary_pt : local.summary_pt,
    summary_en: typeof srv.summary_en === "string" ? srv.summary_en : local.summary_en,
    local: false,
  };
}

/** The most frequent country among features (zone-scoped news). */
export function topCountry(fs: MapFeature[]): string | null {
  const n = new Map<string, number>();
  for (const f of fs) { const c = String(f.props.country ?? "").trim(); if (c) n.set(c, (n.get(c) ?? 0) + 1); }
  let best: string | null = null, bn = 0;
  for (const [c, k] of n) if (k > bn) { best = c; bn = k; }
  return best;
}

// ------------------------------------------------------------------------------------------------------- table

export interface FeatureRow { id: string; layer: LayerKey; name: string; category: string; country: string; status: string; value: number | null; unit: string;
                              tickers: string; lat: number | null; lon: number | null; length_km: number | null }

export function featureRows(fs: MapFeature[]): FeatureRow[] {
  return fs.map((f) => {
    const a = featureAnchor(f);
    const m = metricOf(f);
    const len = num(f.props.length_km) ?? (f.shape === "line" ? Math.round((f.lines ?? []).reduce((s, l) => s + pathKm(l), 0)) : null);
    return { id: f.id, layer: f.layer, name: f.name, category: categoryOf(f), country: countryOf(f), status: String(f.props.status ?? f.props.severity ?? f.props.risk ?? ""),
             value: m.value, unit: m.unit, tickers: f.tickers.join(", "), lat: a ? round4(a[0]) : null, lon: a ? round4(a[1]) : null, length_km: len };
  });
}
const round4 = (x: number) => Math.round(x * 1e4) / 1e4;

/** Rows that contain every word of `q` (case- and accent-insensitive) in any text column. */
export function searchRows(rows: FeatureRow[], q: string): FeatureRow[] {
  const words = fold(q).split(/\s+/).filter(Boolean);
  if (!words.length) return rows;
  return rows.filter((r) => { const hay = fold([r.name, r.category, r.country, r.status, r.tickers, r.layer].join(" ")); return words.every((w) => hay.includes(w)); });
}

export const fold = (s: string) => s.normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();

// ------------------------------------------------------------------------------------------------------- search

export interface Place { name: string; bbox?: BBox; point?: LatLon; kind: string }
export interface Suggestion { kind: "feature" | "place" | "region" | "ticker"; label: string; detail: string; featureId?: string; region?: string; place?: Place; ticker?: string }

/** Looks like a ticker: PETR4, VALE3, XOM, XOM US, 2330 TT, BRK.B. Plain words of 4+ letters that are common names are
 *  still offered (after the matches), never auto-picked. */
export const tickerLike = (q: string) => /^[A-Z0-9]{1,6}(?:[.\-][A-Z0-9]{1,3})?(?: [A-Z]{2})?$/.test(q.trim().toUpperCase()) && /[A-Za-z]/.test(q);

/** Suggestions for the search box: regions first, then places (catalog regions, countries, ports), then features by name
 *  (prefix matches before substring ones), then "load <ticker>" when the text could be a ticker. */
export function suggest(q: string, features: MapFeature[], places: Place[] = [], limit = 10): Suggestion[] {
  const s = fold(q.trim());
  if (!s) return [];
  const out: Suggestion[] = [];
  for (const [k, r] of Object.entries(REGIONS)) {
    if (fold(r.label[0]).startsWith(s) || fold(r.label[1]).startsWith(s) || fold(k).startsWith(s)) out.push({ kind: "region", label: r.label[1], detail: k, region: k });
  }
  const score = (name: string) => { const n = fold(name); return n.startsWith(s) ? 0 : n.split(/[\s\-–/(),]+/).some((w) => w.startsWith(s)) ? 1 : n.includes(s) ? 2 : -1; };
  const pl = places.map((p) => ({ p, sc: score(p.name) })).filter((x) => x.sc >= 0).sort((a, b) => a.sc - b.sc || a.p.name.localeCompare(b.p.name));
  for (const { p } of pl) out.push({ kind: "place", label: p.name, detail: p.kind, place: p });
  const best = (f: MapFeature) => { const a = score(f.name), b = f.tickers.some((x) => fold(x).startsWith(s)) ? 0 : -1; return a < 0 ? b : b < 0 ? a : Math.min(a, b); };
  const fs = features.map((f) => ({ f, sc: best(f) })).filter((x) => x.sc >= 0)
    .sort((a, b) => a.sc - b.sc || a.f.name.localeCompare(b.f.name));
  for (const { f } of fs) out.push({ kind: "feature", label: f.name, detail: f.layer, featureId: f.id });
  if (tickerLike(q)) out.push({ kind: "ticker", label: q.trim().toUpperCase(), detail: "company", ticker: q.trim().toUpperCase() });
  return out.slice(0, limit);
}

// ------------------------------------------------------------------------------------------------------- GeoJSON out

const gjCoord = (p: LatLon) => [round6(p[1]), round6(p[0])];

/** Features (and optionally the drawn zone and the pins) as a GeoJSON FeatureCollection ([lon, lat]). */
export function toGeoJson(features: MapFeature[], extra: { zone?: Zone | null; pins?: Pin[] } = {}): { type: "FeatureCollection"; features: any[] } {
  const out: any[] = features.map((f) => {
    let geometry: any = null;
    if (f.shape === "point" && f.point) geometry = { type: "Point", coordinates: gjCoord(f.point) };
    else if (f.shape === "line") {
      const ls = (f.lines ?? []).map((l) => l.map(gjCoord));
      geometry = ls.length === 1 ? { type: "LineString", coordinates: ls[0] } : { type: "MultiLineString", coordinates: ls };
    } else {
      const ps = (f.rings ?? []).map((r) => { const c = r.map(gjCoord); if (c.length && (c[0][0] !== c[c.length - 1][0] || c[0][1] !== c[c.length - 1][1])) c.push([...c[0]]); return [c]; });
      geometry = ps.length === 1 ? { type: "Polygon", coordinates: ps[0] } : { type: "MultiPolygon", coordinates: ps };
    }
    return { type: "Feature", id: f.id, geometry, properties: { ...f.props, id: f.id, name: f.name, layer: f.layer, tickers: f.tickers } };
  });
  if (extra.zone) {
    const g = zoneToGeoJson(extra.zone);
    const { shape, center, radius_km, bbox, ...geometry } = g as any;
    out.push({ type: "Feature", id: "zone", geometry, properties: { layer: "zone", shape, center, radius_km, bbox, area_km2: Math.round(zoneAreaKm2(extra.zone)) } });
  }
  for (const [i, p] of (extra.pins ?? []).entries()) out.push({ type: "Feature", id: `pin:${i}`, geometry: { type: "Point", coordinates: gjCoord([p.lat, p.lon]) }, properties: { layer: "pin", text: p.text } });
  return { type: "FeatureCollection", features: out };
}

// ------------------------------------------------------------------------------------------------------- command words

export type MapsView = "MAP" | "TABLE" | "CHART" | "NEWS";
export const VIEWS: MapsView[] = ["MAP", "TABLE", "CHART", "NEWS"];
const VIEW_ALIAS: Record<string, MapsView> = { MAP: "MAP", MAPA: "MAP", TABLE: "TABLE", TABELA: "TABLE", CHART: "CHART", GRAFICO: "CHART", "GRÁFICO": "CHART", NEWS: "NEWS", NOTICIAS: "NEWS", "NOTÍCIAS": "NEWS" };
const REGION_ALIAS: Record<string, string> = { WORLD: "GLOBAL", MUNDO: "GLOBAL", EUROPA: "EUROPE", AMERICAS: "AMERICAS", "AMÉRICAS": "AMERICAS", ASIA: "ASIA", "ÁSIA": "ASIA",
                                               MIDEAST: "MIDEAST", ME: "MIDEAST", MIDDLEEAST: "MIDEAST", BRASIL: "BRAZIL", BR: "BRAZIL" };

export interface MapsTails { region: string | null; view: MapsView | null; layers: LayerKey[] | null; preset: string | null; ticker: string | null; saved: string | null; rest: string[] }

/** MAPS words: a region (GLOBAL, EUROPE, AMERICAS, ASIA, MIDEAST, BRAZIL and PT spellings), a view (MAP TABLE CHART NEWS),
 *  a preset (ENERGY TRADE SUPPLY CLIMATE GEO ALL), layer keys (PIPELINES, TRADE_FLOWS, …), SAVED:<id> and a ticker
 *  (the first other word that looks like one). Unknown words stay in `rest`. */
export function parseMapsTails(tails: string[], security?: string | null): MapsTails {
  const r: MapsTails = { region: null, view: null, layers: null, preset: null, ticker: security ? security.toUpperCase() : null, saved: null, rest: [] };
  for (const raw of tails) {
    const w = raw.trim().toUpperCase();
    if (!w) continue;
    const reg = REGIONS[w] ? w : REGION_ALIAS[w];
    if (reg && !r.region) { r.region = reg; continue; }
    if (VIEW_ALIAS[w] && !r.view) { r.view = VIEW_ALIAS[w]; continue; }
    if (PRESETS[w] && !r.preset) { r.preset = w; r.layers = [...PRESETS[w].layers]; continue; }
    const lk = w.toLowerCase();
    if (isLayerKey(lk)) { if (!r.layers || r.preset) { r.layers = []; r.preset = null; } if (!r.layers.includes(lk)) r.layers.push(lk); continue; }
    if (w.startsWith("SAVED:") && w.length > 6) { r.saved = raw.trim().slice(6); continue; }
    if (!r.ticker && tickerLike(w)) { r.ticker = w; continue; }
    r.rest.push(w);
  }
  return r;
}

// ------------------------------------------------------------------------------------------------------- saved maps

export interface Pin { lat: number; lon: number; text: string }

/** A saved custom map, in the worker (/api/maps/saved) and in localStorage "pbb.maps.saved" (read by G <GO>). */
export interface SavedMapRec {
  id: string;
  name: string;
  /** ISO time of the last save */
  saved_at: string;
  center: LatLon;
  zoom: number;
  region: string | null;
  view: MapsView;
  layers: LayerKey[];
  opacity: Partial<Record<LayerKey, number>>;
  filters: FeatureFilter;
  zone: Zone | null;
  pins: Pin[];
  ticker: string | null;
  /** the command that reopens it */
  cmd: string;
}

export const SAVED_KEY = "pbb.maps.saved";
export const SAVED_MAX = 50;

/** A stable id from a name ("Energia Europa" → "energia-europa"); `taken` ids get "-2", "-3"… */
export function savedId(name: string, taken: string[] = []): string {
  const base = fold(name).replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 40) || "map";
  let id = base, n = 2;
  while (taken.includes(id)) id = `${base}-${n++}`;
  return id;
}

export function makeSavedMap(o: Omit<SavedMapRec, "id" | "saved_at" | "cmd"> & { id?: string }, now = new Date(), taken: string[] = []): SavedMapRec {
  const id = o.id ?? savedId(o.name, taken);
  return { ...o, id, name: o.name.trim().slice(0, 80) || id, saved_at: now.toISOString(), center: [round4(o.center[0]), round4(o.center[1])], zoom: Math.round(o.zoom * 2) / 2,
           cmd: `MAPS SAVED:${id}` };
}

const isZone = (z: any): z is Zone =>
  !!z && ((z.type === "polygon" && Array.isArray(z.points) && z.points.length >= 3 && z.points.every(isLL))
    || (z.type === "circle" && isLL(z.center) && num(z.radiusKm) != null && z.radiusKm > 0)
    || (z.type === "bbox" && Array.isArray(z.bbox) && z.bbox.length === 4 && z.bbox.every((x: unknown) => num(x) != null)));

/** One stored record checked field by field (localStorage is user-editable); null when it cannot be used. */
export function parseSaved(x: any): SavedMapRec | null {
  if (!x || typeof x !== "object" || typeof x.id !== "string" || !x.id || !isLL(x.center)) return null;
  const layers = Array.isArray(x.layers) ? x.layers.filter(isLayerKey) : [];
  const opacity: Partial<Record<LayerKey, number>> = {};
  if (x.opacity && typeof x.opacity === "object") for (const [k, v] of Object.entries(x.opacity)) if (isLayerKey(k) && num(v) != null) opacity[k] = Math.max(0, Math.min(1, num(v)!));
  const f = x.filters && typeof x.filters === "object" ? x.filters : {};
  const filters: FeatureFilter = {};
  for (const k of ["commodity", "hazard", "facility"] as const) if (typeof f[k] === "string" && f[k]) filters[k] = f[k];
  return {
    id: x.id, name: typeof x.name === "string" && x.name ? x.name : x.id,
    saved_at: typeof x.saved_at === "string" && x.saved_at ? x.saved_at : typeof x.updated_at === "string" ? x.updated_at : "",
    center: ll(x.center), zoom: num(x.zoom) ?? 2, region: typeof x.region === "string" && REGIONS[x.region] ? x.region : null,
    view: VIEWS.includes(x.view) ? x.view : "MAP", layers, opacity, filters,
    zone: isZone(x.zone) ? x.zone : null,
    pins: Array.isArray(x.pins) ? x.pins.filter((p: any) => p && num(p.lat) != null && num(p.lon) != null).map((p: any) => ({ lat: Number(p.lat), lon: Number(p.lon), text: String(p.text ?? "") })) : [],
    ticker: typeof x.ticker === "string" && x.ticker ? x.ticker : null, cmd: `MAPS SAVED:${x.id}`,
  };
}

/** A stored list (JSON text or parsed) → valid records, newest first, unique by id. */
export function parseSavedList(raw: unknown): SavedMapRec[] {
  let v: unknown = raw;
  if (typeof raw === "string") { try { v = JSON.parse(raw); } catch { return []; } }
  const items = Array.isArray(v) ? v : v && typeof v === "object" && Array.isArray((v as any).items) ? (v as any).items : [];
  const seen = new Set<string>();
  return items.map(parseSaved).filter((r: SavedMapRec | null): r is SavedMapRec => !!r && !seen.has(r.id) && !!seen.add(r.id))
    .sort((a: SavedMapRec, b: SavedMapRec) => b.saved_at.localeCompare(a.saved_at));
}

/** Insert or replace by id, newest first, at most SAVED_MAX. */
export const upsertSaved = (list: SavedMapRec[], rec: SavedMapRec) => [rec, ...list.filter((r) => r.id !== rec.id)].slice(0, SAVED_MAX);

/** The worker's list and the local one together: by id, the newer save wins. */
export function mergeSavedLists(a: SavedMapRec[], b: SavedMapRec[]): SavedMapRec[] {
  const by = new Map<string, SavedMapRec>();
  for (const r of [...a, ...b]) { const cur = by.get(r.id); if (!cur || r.saved_at > cur.saved_at) by.set(r.id, r); }
  return [...by.values()].sort((x, y) => y.saved_at.localeCompare(x.saved_at)).slice(0, SAVED_MAX);
}

// ------------------------------------------------------------------------------------------------------- series

/** The /api/maps/series `kind` of a feature's layer (null: no time series for it). */
export const seriesKind = (l: LayerKey): string | null =>
  ({ chokepoints: "chokepoint", pipelines: "pipeline", trade_flows: "trade_flow", climate_risk: "climate" } as Partial<Record<LayerKey, string>>)[l] ?? null;

export interface Series { id: string; title: string; unit: string; dates: string[]; values: (number | null)[]; avg: number | null; source: string; note: string }

/** The answer read defensively: dates and values paired, sorted by date, duplicates and non-numbers dropped. */
export function parseSeries(x: any): Series {
  const dates: string[] = Array.isArray(x?.dates) ? x.dates.map(String) : [];
  const values: unknown[] = Array.isArray(x?.values) ? x.values : [];
  const pairs = dates.map((d, i) => [d.slice(0, 10), num(values[i])] as [string, number | null]).filter(([d, v]) => /^\d{4}-\d{2}-\d{2}$/.test(d) && v != null)
    .sort((a, b) => a[0].localeCompare(b[0]));
  const uniq = pairs.filter((p, i) => i === pairs.length - 1 || p[0] !== pairs[i + 1][0]);
  const vs = uniq.map((p) => p[1] as number);
  return { id: String(x?.id ?? ""), title: String(x?.title ?? x?.id ?? ""), unit: String(x?.unit ?? ""), dates: uniq.map((p) => p[0]), values: vs,
           avg: num(x?.avg) ?? (vs.length ? vs.reduce((s, v) => s + v, 0) / vs.length : null), source: String(x?.source ?? ""), note: String(x?.note ?? "") };
}

/** News tone as a class: a number (−1..1 or −10..10) or a word. */
export function toneOf(x: unknown): "pos" | "neg" | "neu" {
  const n = num(x);
  if (n != null) return n > 0.05 * (Math.abs(n) > 1 ? 10 : 1) ? "pos" : n < -0.05 * (Math.abs(n) > 1 ? 10 : 1) ? "neg" : "neu";
  const s = String(x ?? "").toLowerCase();
  return /pos|bull|good|up/.test(s) ? "pos" : /neg|bear|bad|down|risk/.test(s) ? "neg" : "neu";
}

// ------------------------------------------------------------------------------------------------------- catalog

export interface Catalog { categories: CatalogCategory[]; places: Place[] }

/** A label as [pt, en]: a pair, one string for both, or { pt, en }. */
export function labelOf(x: unknown, fallback: [string, string]): [string, string] {
  if (Array.isArray(x) && typeof x[0] === "string") return [x[0], typeof x[1] === "string" ? x[1] : x[0]];
  if (typeof x === "string" && x) return [x, x];
  if (x && typeof x === "object" && (typeof (x as any).pt === "string" || typeof (x as any).en === "string")) {
    const pt = (x as any).pt ?? (x as any).en, en = (x as any).en ?? (x as any).pt;
    return [String(pt), String(en)];
  }
  return fallback;
}

/** A box as [south, west, north, east] from either that order or GeoJSON's [west, south, east, north]. */
export function normBBox(b: unknown): BBox | null {
  if (!Array.isArray(b) || b.length !== 4 || b.some((x) => num(x) == null)) return null;
  const [a, c, d, e] = b.map(Number);
  if (Math.abs(a) <= 90 && Math.abs(d) <= 90 && a <= d && c <= e) return [a, c, d, e];
  if (Math.abs(c) <= 90 && Math.abs(e) <= 90 && c <= e && a <= d) return [c, a, e, d];
  return null;
}

const asList = (x: unknown): [string | null, any][] =>
  Array.isArray(x) ? x.map((v) => [null, v]) : x && typeof x === "object" ? Object.entries(x as object) : [];

/** /api/maps/catalog → the browser's categories (every layer key in exactly one, the defaults filling what the worker left
 *  out) and the search's places (the worker's regions, then its places / ports / countries when it sends them). */
export function parseCatalog(raw: any): Catalog {
  const cats: CatalogCategory[] = [];
  const used = new Set<LayerKey>();
  for (const [key, c] of asList(raw?.categories)) {
    if (!c || typeof c !== "object") continue;
    const id = String(c.id ?? c.key ?? key ?? `cat${cats.length}`);
    const def = DEFAULT_CATEGORIES.find((d) => d.id === id);
    const layers: CatalogLayer[] = [];
    for (const [lk, l] of asList(c.layers ?? c.datasets)) {
      const k = typeof l === "string" ? l : l?.key ?? l?.id ?? l?.layer ?? lk;
      if (!isLayerKey(k) || used.has(k)) continue;
      used.add(k);
      const o = l && typeof l === "object" ? l : {};
      layers.push({ key: k, label: labelOf(o.label ?? o.name ?? o.title, LAYER_NAMES[k]), source: typeof o.source === "string" ? o.source : undefined,
                    description: o.description == null ? undefined : labelOf(o.description, ["", ""]), count: num(o.count) });
    }
    if (layers.length) cats.push({ id, label: labelOf(c.label ?? c.name ?? c.title, def?.label ?? [id, id]), layers });
  }
  for (const d of DEFAULT_CATEGORIES) {
    const missing = d.layers.filter((l) => !used.has(l.key));
    if (!missing.length) continue;
    const into = cats.find((c) => c.id === d.id);
    if (into) into.layers.push(...missing.map((l) => ({ ...l })));
    else cats.push({ ...d, layers: missing.map((l) => ({ ...l })) });
    missing.forEach((l) => used.add(l.key));
  }
  const places: Place[] = [];
  const addPlaces = (x: unknown, kind: string) => {
    for (const [key, r] of asList(x)) {
      if (!r || typeof r !== "object") continue;
      const name = labelOf(r.label ?? r.name ?? r.title ?? key, ["", ""]);
      if (!name[0]) continue;
      const bbox = normBBox(r.bbox);
      const lat = num(r.lat ?? r.latitude), lon = num(r.lon ?? r.lng ?? r.longitude);
      const point: LatLon | undefined = lat != null && lon != null ? [lat, lon] : isLL(r.center) ? ll(r.center) : undefined;
      if (!bbox && !point) continue;
      places.push({ name: name[1] === name[0] ? name[0] : `${name[1]} / ${name[0]}`, bbox: bbox ?? undefined, point, kind: String(r.kind ?? r.type ?? kind) });
    }
  };
  addPlaces(raw?.regions, "region");
  addPlaces(raw?.places, "place");
  addPlaces(raw?.ports, "port");
  addPlaces(raw?.countries, "country");
  return { categories: cats, places };
}
