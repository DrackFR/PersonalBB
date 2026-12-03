// MAPS core (functions/maps-core.ts): distances, point in polygon / circle / box, segment tests, zone hits by shape,
// areas, layer payloads (plain rows and GeoJSON) normalised, pipeline classes, filters, local impact, table rows and
// search, suggestions, GeoJSON export, command words and the saved custom maps.
// Run: node --experimental-strip-types --no-warnings --import ./tests/resolve-ts.mjs tests/maps-core.test.ts
import assert from "node:assert/strict";
import type { LatLon, MapFeature, Zone } from "../src/functions/maps-core.ts";

const M = await import("../src/functions/maps-core.ts");

let n = 0;
const ok = (name: string, f: () => void) => { f(); n++; console.log("ok -", name); };
const near = (a: number, b: number, tol: number, msg?: string) => assert.ok(Math.abs(a - b) <= tol, `${msg ?? ""} ${a} vs ${b} (±${tol})`);

ok("haversine: known city pairs, symmetric, zero on the same point", () => {
  const sp: LatLon = [-23.5505, -46.6333], rj: LatLon = [-22.9068, -43.1729];
  near(M.haversineKm(sp, rj), 357, 5, "SP–RJ");
  near(M.haversineKm([51.5074, -0.1278], [40.7128, -74.006]), 5570, 15, "London–NYC");
  assert.equal(M.haversineKm(sp, sp), 0);
  near(M.haversineKm(sp, rj), M.haversineKm(rj, sp), 1e-9);
  near(M.haversineKm([0, 0], [0, 180]), Math.PI * 6371.0088, 0.01, "half the equator");
  near(M.kmToNm(1.852), 1, 1e-12);
  near(M.pathKm([[0, 0], [0, 1], [0, 2]]), 2 * M.haversineKm([0, 0], [0, 1]), 1e-9);
  assert.equal(M.pathKm([]), 0);
});

ok("destination / circle ring: points at the radius, all around", () => {
  const c: LatLon = [10, 20];
  for (const brg of [0, 90, 180, 270, 45]) near(M.haversineKm(c, M.destination(c, brg, 500)), 500, 0.01, `bearing ${brg}`);
  const ring = M.circleRing(c, 300, 32);
  assert.equal(ring.length, 32);
  for (const p of ring) near(M.haversineKm(c, p), 300, 0.01);
  near(M.destination([0, 179.5], 90, 200)[1], -178.7, 0.05, "wraps the antimeridian");
});

ok("great circle: ends kept, continuous across the antimeridian", () => {
  const a: LatLon = [35.7, 139.7], b: LatLon = [37.6, -122.4]; // Tokyo → San Francisco
  const g = M.greatCircle(a, b, 40);
  assert.equal(g.length, 41);
  near(g[0][0], a[0], 1e-6); near(g[0][1], a[1], 1e-6);
  near(g[40][0], b[0], 1e-6);
  for (let i = 1; i < g.length; i++) assert.ok(Math.abs(g[i][1] - g[i - 1][1]) < 20, "no jump of 360°");
  assert.ok(Math.max(...g.map((p) => p[0])) > 45, "the arc bows towards the pole");
  assert.deepEqual(M.greatCircle(a, a), [a, a]);
});

ok("point in polygon: inside, outside, concave, open or closed ring", () => {
  const sq: LatLon[] = [[0, 0], [0, 10], [10, 10], [10, 0]];
  assert.equal(M.pointInPolygon([5, 5], sq), true);
  assert.equal(M.pointInPolygon([15, 5], sq), false);
  assert.equal(M.pointInPolygon([5, 5], [...sq, sq[0]]), true);
  const u: LatLon[] = [[0, 0], [10, 0], [10, 3], [3, 3], [3, 7], [10, 7], [10, 10], [0, 10]]; // a C shape open to the north
  assert.equal(M.pointInPolygon([5, 5], u), false, "in the notch");
  assert.equal(M.pointInPolygon([1, 5], u), true);
  assert.equal(M.pointInPolygon([5, 1], u), true);
});

ok("segment vs box: crossing, touching, inside, parallel outside", () => {
  const box: [number, number, number, number] = [0, 0, 10, 10];
  assert.equal(M.segmentIntersectsBox([-5, 5], [15, 5], box), true, "crosses north-south");
  assert.equal(M.segmentIntersectsBox([5, -5], [5, 15], box), true, "crosses east-west");
  assert.equal(M.segmentIntersectsBox([2, 2], [3, 3], box), true, "inside");
  assert.equal(M.segmentIntersectsBox([-5, -5], [-1, 20], box), false, "beside it");
  assert.equal(M.segmentIntersectsBox([11, -5], [11, 15], box), false, "parallel above");
  assert.equal(M.segmentIntersectsBox([-5, 5], [5, -5], box), true, "touches the corner");
  assert.equal(M.segmentIntersectsBox([-10, -5], [20, 25], box), true, "diagonal through");
  assert.equal(M.segmentIntersectsBox([-10, 0], [0, 25], box), false, "diagonal that misses");
});

ok("segments intersect: crossing, T, collinear overlap, apart", () => {
  assert.equal(M.segmentsIntersect([0, 0], [10, 10], [0, 10], [10, 0]), true);
  assert.equal(M.segmentsIntersect([0, 0], [10, 0], [0, 5], [5, 0]), true, "end on the other");
  assert.equal(M.segmentsIntersect([0, 0], [0, 10], [0, 5], [0, 15]), true, "collinear overlap");
  assert.equal(M.segmentsIntersect([0, 0], [0, 4], [0, 5], [0, 15]), false, "collinear apart");
  assert.equal(M.segmentsIntersect([0, 0], [1, 1], [5, 5], [6, 0]), false);
});

ok("distance from a point to a segment", () => {
  near(M.pointSegmentKm([1, 0], [0, -5], [0, 5]), M.haversineKm([1, 0], [0, 0]), 1);
  near(M.pointSegmentKm([0, 10], [0, -5], [0, 5]), M.haversineKm([0, 10], [0, 5]), 1, "beyond the end");
});

// a small world
const row = (o: any) => o;
const payload = {
  pipelines: [
    row({ id: "nord", name: "Nord Stream", status: "not operational", diameter_in: 48, commodity: "gas", path: [[60.5, 28.5], [54.1, 13.6]], tickers: ["GAZP"] }),
    row({ id: "tap", name: "TAP", status: "operating", diameter_in: 42, commodity: "gas", path: [[40.9, 26.3], [40.6, 19.5], [40.4, 18.0]], operator_ticker: "SRG IM" }),
    row({ id: "small", name: "Feeder", diameter_mm: 508, commodity: "oil", coords: [[30, 30], [31, 31]] }),
    row({ id: "eastmed", name: "EastMed", status: "Proposed", commodity: "gas", path: [[33, 34], [35, 25]] }),
  ],
  trade_flows: { type: "FeatureCollection", features: [
    { type: "Feature", id: "lng-qa-jp", geometry: { type: "LineString", coordinates: [[51.5, 25.9], [56.5, 26.6], [139.7, 35.4]] }, properties: { name: "Qatar → Japan LNG", commodity: "lng", volume: 12, unit: "Mt/y" } },
    { type: "Feature", geometry: null, properties: { name: "broken" } },
  ] },
  chokepoints: [
    row({ id: "hormuz", name: "Strait of Hormuz", lat: 26.57, lon: 56.25, share_pct: 20, risk: "high" }),
    row({ id: "malacca", name: "Strait of Malacca", latitude: 2.5, longitude: 101.0, share_pct: 23 }),
    row({ id: "bad", name: "no position" }),
  ],
  facilities: [row({ id: "tsmc-f18", name: "TSMC Fab 18", ticker: "2330 TT", type: "semiconductor", lat: 23.1, lon: 120.3, country: "Taiwan" }),
               row({ id: "vale-it", name: "Itabira", ticker: "VALE3", type: "mining", lat: -19.6, lon: -43.2, country: "Brazil" })],
  climate_risk: [row({ id: "typh", name: "Typhoon belt", hazard: "cyclone", severity: 0.9, polygon: [[15, 115], [30, 115], [30, 130], [15, 130]] }),
                 row({ id: "fl", name: "Flood", hazard: "flood", severity: "moderate", lat: -19.5, lon: -43.5, radius_km: 50 })],
  geopolitics: [{ type: "Feature", id: "rs", geometry: { type: "Point", coordinates: [43, 15] }, properties: { name: "Red Sea attacks", kind: "conflict", severity: 4 } }],
  unknown_layer: [row({ id: "x", lat: 1, lon: 1 })],
};
const fs: MapFeature[] = M.normalizeLayers(payload);
const byId = (id: string) => fs.find((f) => f.id === id)!;

ok("layers: plain rows and GeoJSON normalised, unusable rows and unknown layers dropped", () => {
  assert.equal(fs.filter((f) => f.layer === "pipelines").length, 4);
  assert.equal(fs.filter((f) => f.layer === "trade_flows").length, 1, "the null geometry is dropped");
  assert.equal(fs.filter((f) => f.layer === "chokepoints").length, 2, "the row without a position is dropped");
  assert.ok(!fs.some((f) => f.id === "x"));
  const lng = byId("lng-qa-jp");
  assert.equal(lng.shape, "line");
  assert.deepEqual(lng.lines![0][0], [25.9, 51.5], "GeoJSON is swapped to [lat, lon]");
  assert.deepEqual(byId("malacca").point, [2.5, 101.0], "latitude / longitude spelt out");
  assert.equal(byId("small").shape, "line", "coords as a path");
  assert.equal(byId("typh").shape, "polygon");
  assert.equal(byId("fl").shape, "polygon", "a radius makes a circle polygon");
  assert.ok(!("path" in byId("nord").props), "geometry keys leave the props");
  assert.deepEqual(byId("rs").point, [15, 43]);
  assert.deepEqual(M.normalizeLayer("chokepoints", null), []);
  assert.deepEqual(M.normalizeLayers(undefined), []);
  const dup = M.normalizeLayer("facilities", [{ id: "a", lat: 0, lon: 0 }, { id: "a", lat: 1, lon: 1 }]);
  assert.notEqual(dup[0].id, dup[1].id, "ids stay unique");
  assert.equal(M.normalizeLayer("facilities", [{ lat: 95, lon: 0 }]).length, 0, "latitude beyond 90 dropped");
});

ok("tickers: single, list, comma text, operator, companies[]", () => {
  assert.deepEqual(byId("nord").tickers, ["GAZP"]);
  assert.deepEqual(byId("tap").tickers, ["SRG IM"]);
  assert.deepEqual(M.tickersOf({ tickers: "xom, cvx;XOM" }), ["XOM", "CVX"]);
  assert.deepEqual(M.tickersOf({ companies: [{ ticker: "SHEL" }, { name: "no ticker" }], ticker: "BP" }), ["BP", "SHEL"]);
});

ok("pipeline classes: status first, then diameter (inches or mm)", () => {
  assert.equal(M.pipelineClass(byId("nord").props), "down");
  assert.equal(M.pipelineClass(byId("tap").props), "big");
  assert.equal(M.pipelineClass(byId("small").props), "small", "508 mm = 20 in");
  assert.equal(M.pipelineClass(byId("eastmed").props), "planned");
  assert.equal(M.pipelineClass({ diameter_in: 30 }), "mid");
  assert.equal(M.pipelineClass({ diameter_in: 36 }), "big");
  assert.equal(M.pipelineClass({ diameter_in: 24 }), "mid");
  assert.equal(M.pipelineClass({ status: "under construction", diameter_in: 56 }), "planned");
  assert.equal(M.pipelineClass({}), "mid");
});

ok("severity: words and numbers on 0–1, 0–5, 0–100", () => {
  assert.equal(M.severityOf({ severity: 0.9 }), 3);
  assert.equal(M.severityOf({ severity: "moderate" }), 1);
  assert.equal(M.severityOf({ risk: "high" }), 2);
  assert.equal(M.severityOf({ severity: 4 }), 3);
  assert.equal(M.severityOf({ score: 30 }), 1);
  assert.equal(M.severityOf({}), 1);
});

ok("zones: polygon, circle and box hit points, lines and polygons", () => {
  const gulf: Zone = { type: "polygon", points: [[24, 54], [28, 54], [28, 58], [24, 58]] };
  const hits = M.filterFeaturesByGeometry(fs, gulf).map((f) => f.id);
  assert.ok(hits.includes("hormuz"), "point inside");
  assert.ok(hits.includes("lng-qa-jp"), "a flow vertex inside");
  assert.ok(!hits.includes("malacca"));
  // a line that crosses the zone without a vertex inside
  const cross: Zone = { type: "bbox", bbox: [40, 21, 41.5, 24] };
  assert.deepEqual(M.filterFeaturesByGeometry(fs, cross).map((f) => f.id), ["tap"]);
  const thin: Zone = { type: "polygon", points: [[39, 22], [42, 22], [42, 23], [39, 23]] };
  assert.ok(M.filterFeaturesByGeometry(fs, thin).some((f) => f.id === "tap"), "polygon crossed by a leg");
  const ring: Zone = { type: "circle", center: [41, 22.5], radiusKm: 30 };
  assert.ok(M.filterFeaturesByGeometry(fs, ring).some((f) => f.id === "tap"), "circle near a leg");
  assert.ok(!M.filterFeaturesByGeometry(fs, { type: "circle", center: [45, 22.5], radiusKm: 30 }).some((f) => f.id === "tap"));
  // zone inside a big polygon (no vertex of either inside the other's edges)
  const inTyphoon: Zone = { type: "circle", center: [22, 122], radiusKm: 100 };
  assert.ok(M.filterFeaturesByGeometry(fs, inTyphoon).some((f) => f.id === "typh"), "zone fully inside a hazard polygon");
  const brazil: Zone = { type: "circle", center: [-19.6, -43.2], radiusKm: 20 };
  assert.deepEqual(M.filterFeaturesByGeometry(fs, brazil).map((f) => f.id).sort(), ["fl", "vale-it"]);
});

ok("zone areas: box, polygon and circle against the sphere", () => {
  const eq: Zone = { type: "bbox", bbox: [0, 0, 1, 1] };
  near(M.zoneAreaKm2(eq), 12364, 60, "1°×1° at the equator");
  near(M.zoneAreaKm2({ type: "polygon", points: M.zoneRing(eq) }), M.zoneAreaKm2(eq), 1e-6, "same ring, same area");
  near(M.zoneAreaKm2({ type: "circle", center: [0, 0], radiusKm: 100 }), Math.PI * 100 * 100, 30);
  near(M.ringAreaKm2([[0, 0], [0, 1], [1, 1], [1, 0]]), M.ringAreaKm2([[1, 0], [1, 1], [0, 1], [0, 0]]), 1e-6, "orientation-free");
  assert.equal(M.ringAreaKm2([[0, 0], [1, 1]]), 0);
  assert.deepEqual(M.zoneBBox({ type: "polygon", points: [[1, 2], [3, -4], [-5, 6]] }), [-5, -4, 3, 6]);
  assert.deepEqual(M.zoneCenter({ type: "bbox", bbox: [0, 0, 10, 20] }), [5, 10]);
});

ok("zone as GeoJSON for the worker: closed [lon, lat] ring plus the drawn shape", () => {
  const g: any = M.zoneToGeoJson({ type: "bbox", bbox: [-10, -20, 10, 20] });
  assert.equal(g.type, "Polygon");
  assert.equal(g.shape, "bbox");
  assert.deepEqual(g.coordinates[0][0], [-20, -10]);
  assert.deepEqual(g.coordinates[0].at(-1), g.coordinates[0][0], "closed");
  assert.deepEqual(g.bbox, [-20, -10, 20, 10]);
  const c: any = M.zoneToGeoJson({ type: "circle", center: [5, 6], radiusKm: 50 });
  assert.deepEqual(c.center, [6, 5]);
  assert.equal(c.radius_km, 50);
  assert.equal(c.coordinates[0].length, 65);
});

ok("filters: commodity on pipelines and flows, hazard on climate, facility type; others untouched", () => {
  const gas = M.applyFilter(fs, { commodity: "GAS" });
  assert.ok(!gas.some((f) => f.id === "small" || f.id === "lng-qa-jp"));
  assert.ok(gas.some((f) => f.id === "hormuz"), "chokepoints stay");
  assert.deepEqual(M.applyFilter(fs, { hazard: "flood" }).filter((f) => f.layer === "climate_risk").map((f) => f.id), ["fl"]);
  assert.deepEqual(M.applyFilter(fs, { facility: "mining" }).filter((f) => f.layer === "facilities").map((f) => f.id), ["vale-it"]);
  assert.equal(M.applyFilter(fs, {}).length, fs.length);
  assert.deepEqual(M.categoriesIn(fs, ["pipelines", "trade_flows"]), ["gas", "lng", "oil"]);
});

ok("local impact: counts by layer, tickers, a bounded risk score; the worker's answer merged over it", () => {
  const z: Zone = { type: "circle", center: [-19.6, -43.2], radiusKm: 20 };
  const imp = M.localImpact(z, M.filterFeaturesByGeometry(fs, z));
  assert.equal(imp.total_hits, 2);
  assert.deepEqual(imp.by_layer, { facilities: 1, climate_risk: 1 });
  assert.deepEqual(imp.exposed_tickers, ["VALE3"]);
  assert.ok(imp.risk_score > 0 && imp.risk_score < 100);
  assert.equal(imp.local, true);
  assert.equal(M.localImpact(z, []).risk_score, 0);
  const big = M.localImpact(z, Array.from({ length: 50 }, () => byId("hormuz")));
  assert.ok(big.risk_score <= 100 && big.risk_score > 90);
  const merged = M.mergeImpact(imp, { total_hits: 7, by_layer: { facilities: 5, nope: 3 }, exposed_tickers: ["vale3", "BHP"], risk_score: 61, summary_en: "srv" });
  assert.equal(merged.total_hits, 7);
  assert.deepEqual(merged.by_layer, { facilities: 5 });
  assert.deepEqual(merged.exposed_tickers, ["VALE3", "BHP"]);
  assert.equal(merged.risk_score, 61);
  assert.equal(merged.area_km2, imp.area_km2, "missing numbers keep the local ones");
  assert.equal(merged.summary_en, "srv");
  assert.equal(merged.local, false);
  assert.equal(M.mergeImpact(imp, null), imp);
  assert.equal(M.topCountry(fs), "Taiwan", "a tie keeps the first seen");
  assert.equal(M.topCountry([byId("vale-it"), byId("vale-it"), byId("tsmc-f18")]), "Brazil");
  assert.equal(M.topCountry([]), null);
});

ok("table rows: anchor, metric, length, tickers; search folds accents and needs every word", () => {
  const rows = M.featureRows(fs);
  const tap = rows.find((r) => r.id === "tap")!;
  assert.equal(tap.category, "gas");
  assert.ok(tap.length_km! > 500 && tap.length_km! < 800, String(tap.length_km));
  assert.deepEqual([tap.lat, tap.lon], [40.6, 19.5], "the middle vertex of a line");
  const lng = rows.find((r) => r.id === "lng-qa-jp")!;
  assert.deepEqual([lng.value, lng.unit], [12, "Mt/y"]);
  const hz = rows.find((r) => r.id === "hormuz")!;
  assert.deepEqual([hz.value, hz.unit], [20, "%"]);
  assert.deepEqual(M.searchRows(rows, "strait hormuz").map((r) => r.id), ["hormuz"]);
  assert.deepEqual(M.searchRows(rows, "BRAZIL vale").map((r) => r.id), ["vale-it"]);
  assert.equal(M.searchRows(rows, "  ").length, rows.length);
  assert.equal(M.fold("Ásia São"), "asia sao");
});

ok("suggestions: regions, places, features by prefix, then a ticker", () => {
  const places = [{ name: "Port of Santos", kind: "port", point: [-23.98, -46.3] as LatLon }, { name: "Singapore", kind: "port", point: [1.26, 103.8] as LatLon }];
  const s = M.suggest("str", fs, places);
  assert.deepEqual(s.filter((x) => x.kind === "feature").map((x) => x.featureId), ["hormuz", "malacca", "nord"], "name prefix before a word inside the name");
  const eu = M.suggest("euro", fs, places);
  assert.equal(eu[0].kind, "region");
  assert.equal(eu[0].region, "EUROPE");
  assert.equal(M.suggest("ásia", fs)[0].region, "ASIA", "accents folded");
  assert.equal(M.suggest("santos", fs, places)[0].place!.name, "Port of Santos", "a word inside the name");
  const t = M.suggest("vale3", fs, places);
  assert.equal(t[0].featureId, "vale-it", "a feature's ticker");
  assert.equal(t.at(-1)!.kind, "ticker");
  assert.deepEqual(M.suggest("", fs), []);
  assert.ok(M.suggest("s", fs, places, 3).length <= 3);
  assert.equal(M.tickerLike("PETR4"), true);
  assert.equal(M.tickerLike("XOM US"), true);
  assert.equal(M.tickerLike("BRK.B"), true);
  assert.equal(M.tickerLike("2330 TT"), true);
  assert.equal(M.tickerLike("1234"), false, "digits only");
  assert.equal(M.tickerLike("strait of hormuz"), false);
});

ok("GeoJSON export: [lon, lat], closed rings, zone and pins", () => {
  const gj = M.toGeoJson([byId("hormuz"), byId("tap"), byId("typh")], { zone: { type: "bbox", bbox: [0, 0, 1, 1] }, pins: [{ lat: 1, lon: 2, text: "note" }] });
  assert.equal(gj.type, "FeatureCollection");
  assert.equal(gj.features.length, 5);
  assert.deepEqual(gj.features[0].geometry, { type: "Point", coordinates: [56.25, 26.57] });
  assert.equal(gj.features[1].geometry.type, "LineString");
  assert.deepEqual(gj.features[1].geometry.coordinates[0], [26.3, 40.9]);
  const poly = gj.features[2].geometry.coordinates[0];
  assert.deepEqual(poly[0], poly.at(-1), "ring closed");
  assert.equal(gj.features[2].properties.layer, "climate_risk");
  assert.equal(gj.features[3].properties.layer, "zone");
  assert.equal(gj.features[3].geometry.type, "Polygon");
  assert.ok(!("shape" in gj.features[3].geometry), "geometry stays plain GeoJSON");
  assert.deepEqual(gj.features[4].geometry.coordinates, [2, 1]);
  assert.equal(gj.features[4].properties.text, "note");
  const round = M.normalizeLayer("trade_flows", gj.features.slice(1, 2));
  assert.deepEqual(round[0].lines, byId("tap").lines, "export → import round trip");
  const multi = M.toGeoJson([{ ...byId("tap"), lines: [byId("tap").lines![0], [[0, 0], [1, 1]]] }]);
  assert.equal(multi.features[0].geometry.type, "MultiLineString");
});

ok("command words: region, view, preset, layers, saved map, ticker, the rest", () => {
  const a = M.parseMapsTails(["EUROPE", "TABLE", "ENERGY"]);
  assert.equal(a.region, "EUROPE");
  assert.equal(a.view, "TABLE");
  assert.equal(a.preset, "ENERGY");
  assert.deepEqual(a.layers, M.PRESETS.ENERGY.layers);
  const b = M.parseMapsTails(["brasil", "noticias", "pipelines", "facilities", "pipelines"]);
  assert.equal(b.region, "BRAZIL");
  assert.equal(b.view, "NEWS");
  assert.deepEqual(b.layers, ["pipelines", "facilities"]);
  const c = M.parseMapsTails(["ENERGY", "FACILITIES"]);
  assert.deepEqual(c.layers, ["facilities"], "explicit layers replace a preset");
  assert.equal(c.preset, null);
  assert.equal(M.parseMapsTails(["PETR4"]).ticker, "PETR4");
  assert.equal(M.parseMapsTails(["CHART"], "vale3").ticker, "VALE3", "the panel's security");
  assert.equal(M.parseMapsTails(["SAVED:energia-europa"]).saved, "energia-europa");
  assert.deepEqual(M.parseMapsTails(["ME", "??"]).rest, ["??"]);
  assert.equal(M.parseMapsTails(["ME"]).region, "MIDEAST");
  const none = M.parseMapsTails([]);
  assert.deepEqual([none.region, none.view, none.layers, none.ticker], [null, null, null, null]);
});

ok("saved maps: ids, records, validation, upsert and merge", () => {
  assert.equal(M.savedId("Energia — Europa!"), "energia-europa");
  assert.equal(M.savedId("Energia Europa", ["energia-europa", "energia-europa-2"]), "energia-europa-3");
  assert.equal(M.savedId("!!!"), "map");
  const now = new Date("2026-12-03T12:00:00Z");
  const rec = M.makeSavedMap({ name: " Energia Europa ", center: [50.123456, 10.987654], zoom: 4.3, region: "EUROPE", view: "MAP", layers: ["pipelines"],
                               opacity: { pipelines: 0.7 }, filters: { commodity: "gas" }, zone: { type: "circle", center: [50, 10], radiusKm: 200 }, pins: [], ticker: null }, now);
  assert.equal(rec.id, "energia-europa");
  assert.equal(rec.name, "Energia Europa");
  assert.equal(rec.saved_at, "2026-12-03T12:00:00.000Z");
  assert.deepEqual(rec.center, [50.1235, 10.9877]);
  assert.equal(rec.zoom, 4.5);
  assert.equal(rec.cmd, "MAPS SAVED:energia-europa");
  const back = M.parseSaved(JSON.parse(JSON.stringify(rec)));
  assert.deepEqual(back, rec, "survives JSON");
  assert.equal(M.parseSaved({ id: "x" }), null, "no centre");
  assert.equal(M.parseSaved(null), null);
  const odd = M.parseSaved({ id: "odd", center: [1, 2], layers: ["pipelines", "nope"], opacity: { pipelines: 3, nope: 1 }, view: "WAT", region: "MARS", zone: { type: "circle", center: [0, 0], radiusKm: -1 },
                             pins: [{ lat: 1, lon: 2 }, { lat: "x" }] })!;
  assert.deepEqual(odd.layers, ["pipelines"]);
  assert.deepEqual(odd.opacity, { pipelines: 1 });
  assert.equal(odd.view, "MAP");
  assert.equal(odd.region, null);
  assert.equal(odd.zone, null);
  assert.deepEqual(odd.pins, [{ lat: 1, lon: 2, text: "" }]);
  assert.deepEqual(M.parseSavedList("not json"), []);
  const old = { ...rec, id: "old", saved_at: "2026-01-01T00:00:00.000Z" };
  const list = M.parseSavedList(JSON.stringify([old, rec, rec, { bad: 1 }]));
  assert.deepEqual(list.map((r) => r.id), ["energia-europa", "old"], "newest first, unique, invalid dropped");
  assert.deepEqual(M.parseSavedList({ items: [rec] }).map((r) => r.id), ["energia-europa"], "the worker's { items }");
  const up = M.upsertSaved(list, { ...old, name: "renamed", saved_at: "2026-12-04T00:00:00.000Z" });
  assert.deepEqual(up.map((r) => r.id), ["old", "energia-europa"]);
  assert.equal(up[0].name, "renamed");
  const many = Array.from({ length: 60 }, (_, i) => ({ ...rec, id: `m${i}` }));
  assert.equal(many.reduce((l, r) => M.upsertSaved(l, r), [] as typeof many).length, M.SAVED_MAX);
  const merged = M.mergeSavedLists([old], [{ ...old, name: "newer", saved_at: "2026-06-01T00:00:00.000Z" }, rec]);
  assert.deepEqual(merged.map((r) => [r.id, r.name]), [["energia-europa", "Energia Europa"], ["old", "newer"]]);
});

ok("series: paired, sorted, deduplicated, average computed when missing; layer kinds", () => {
  const s = M.parseSeries({ id: "hormuz", title: "Hormuz transits", unit: "ships/day", dates: ["2026-01-03", "2026-01-01", "bad", "2026-01-02", "2026-01-02"], values: [30, 10, 5, "x", 20] });
  assert.deepEqual(s.dates, ["2026-01-01", "2026-01-02", "2026-01-03"]);
  assert.deepEqual(s.values, [10, 20, 30]);
  assert.equal(s.avg, 20);
  assert.equal(M.parseSeries({ dates: ["2026-01-01"], values: [1], avg: 7 }).avg, 7);
  assert.deepEqual(M.parseSeries(null).dates, []);
  assert.equal(M.parseSeries(null).avg, null);
  assert.equal(M.seriesKind("chokepoints"), "chokepoint");
  assert.equal(M.seriesKind("facilities"), null);
});

ok("news tone: numbers on either scale and words", () => {
  assert.equal(M.toneOf(0.4), "pos");
  assert.equal(M.toneOf(-3.2), "neg");
  assert.equal(M.toneOf(0.01), "neu");
  assert.equal(M.toneOf(0.3), "pos", "0.3 on a −10..10 scale reads as 0.3 on −1..1: positive only above 0.05");
  assert.equal(M.toneOf("negative"), "neg");
  assert.equal(M.toneOf("Bullish"), "pos");
  assert.equal(M.toneOf(undefined), "neu");
});

ok("catalog and regions: every layer in one default category, every preset layer known", () => {
  const all = M.DEFAULT_CATEGORIES.flatMap((c) => c.layers.map((l) => l.key));
  assert.deepEqual([...all].sort(), [...M.LAYER_KEYS].sort());
  for (const p of Object.values(M.PRESETS)) for (const l of p.layers) assert.ok(M.isLayerKey(l), l);
  for (const r of Object.values(M.REGIONS)) assert.ok(r.bbox[0] < r.bbox[2] && r.bbox[1] < r.bbox[3]);
  assert.equal(M.featureAnchor({ id: "e", layer: "facilities", name: "e", shape: "point", props: {}, tickers: [] }), null);
  assert.deepEqual(M.featureVertices(byId("typh")).length, 4);
});


ok("catalog: the worker's categories kept, defaults fill the rest; regions and places read in either box order", () => {
  const c = M.parseCatalog({
    categories: [
      { id: "energy", label: { pt: "Energia", en: "Energy" }, layers: [{ key: "pipelines", source: "GEM", count: 412, description: "Global Energy Monitor" }, { key: "nope" }] },
      { id: "extra", name: "Shipping", datasets: ["trade_flows", "pipelines"] },
    ],
    regions: [{ id: "NSEA", name: "North Sea", bbox: [51, -4, 62, 9] }, { name: "Gulf", bbox: [100, -5, 120, 20] }, { name: "nowhere" }],
    places: { santos: { name: "Santos", lat: -23.98, lon: -46.3, kind: "port" } },
  });
  const keys = c.categories.flatMap((x) => x.layers.map((l) => l.key));
  assert.deepEqual([...keys].sort(), [...M.LAYER_KEYS].sort(), "every layer once");
  const energy = c.categories.find((x) => x.id === "energy")!;
  assert.deepEqual(energy.label, ["Energia", "Energy"]);
  assert.equal(energy.layers[0].count, 412);
  assert.equal(energy.layers[0].source, "GEM");
  assert.deepEqual(c.categories.find((x) => x.id === "extra")!.layers.map((l) => l.key), ["trade_flows"], "a layer already placed is not repeated");
  assert.deepEqual(c.places.map((p) => p.name), ["North Sea", "Gulf", "Santos"]);
  assert.deepEqual(c.places[0].bbox, [51, -4, 62, 9]);
  assert.deepEqual(c.places[1].bbox, [-5, 100, 20, 120], "GeoJSON order recognised when a longitude is beyond 90");
  assert.deepEqual(c.places[2].point, [-23.98, -46.3]);
  const empty = M.parseCatalog(null);
  assert.equal(empty.categories.length, M.DEFAULT_CATEGORIES.length);
  assert.deepEqual(empty.places, []);
  assert.deepEqual(M.labelOf(["a", "b"], ["x", "y"]), ["a", "b"]);
  assert.deepEqual(M.labelOf(7, ["x", "y"]), ["x", "y"]);
  assert.equal(M.normBBox([1, 2, 3]), null);
});

ok("mergeImpact counts worker by_layer arrays and parseSaved falls back to updated_at", () => {
  const z: Zone = { type: "bbox", bbox: [0, 0, 5, 5] };
  const local = M.localImpact(z, []);
  const m = M.mergeImpact(local, {
    total_hits: 3,
    by_layer: { pipelines: [{ id: "p1" }, { id: "p2" }], chokepoints: [{ id: "c1" }], unknown: [{ id: "x" }] },
  });
  assert.deepEqual(m.by_layer, { pipelines: 2, chokepoints: 1 });
  const rec = M.parseSaved({
    id: "eu-gas",
    name: "EU Gas",
    center: [50, 10],
    layers: ["pipelines"],
    updated_at: "2026-12-03T01:00:00Z",
    view: "CHART",
    opacity: { pipelines: 0.7 },
    filters: { commodity: "gas" },
    pins: [{ lat: 51, lon: 11, text: "Hub" }],
    ticker: "EQNR",
  });
  assert.ok(rec);
  assert.equal(rec!.saved_at, "2026-12-03T01:00:00Z");
  assert.equal(rec!.view, "CHART");
  assert.deepEqual(rec!.opacity, { pipelines: 0.7 });
  assert.deepEqual(rec!.filters, { commodity: "gas" });
  assert.equal(rec!.pins.length, 1);
  assert.equal(rec!.ticker, "EQNR");
});

console.log(`\n${n} passed`);
