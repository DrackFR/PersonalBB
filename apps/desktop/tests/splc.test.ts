// SPLC core (functions/splc-core.ts): joining links to nodes, the screen's filter, top-N per role with the rest,
// Sankey layout (columns, one dollar scale on both sides, bands stacking on the centre bar), chord angles (the company's
// arc and one arc per link, the whole circle used), role mix by sector and country, US$ text, UI security ids, the map
// projection and the 3D force layout.
// Run: node --experimental-strip-types --no-warnings tests/splc.test.ts
import assert from "node:assert/strict";
import type { Link, Node, Payload, Role } from "../src/functions/splc-core.ts";

const C = await import("../src/functions/splc-core.ts");

const node = (id: string, o: Partial<Node> = {}): Node => ({ id, name: o.name ?? id, ticker: o.ticker ?? null, sector: o.sector ?? null, industry: null,
  country: o.country ?? null, iso2: o.iso2 ?? null, mcap_usd: o.mcap_usd ?? null, revenue_usd: null, cik: null, anonymous: o.anonymous ?? false });
const link = (n: string, role: Role, value: number | null = null, o: Partial<Link> = {}): Link => ({ node: n, role, basis: o.basis ?? "xbrl", bases: o.bases,
  value_usd: value, value, ccy: "USD", pct: o.pct ?? null, pct_of: o.pct_of ?? null, scope: null, period: null, anonymous: o.anonymous ?? false,
  what: null, evidence: [] });

const p: Payload = {
  ticker: "NVDA.US", state: "ready",
  nodes: [node("AAPL.US", { ticker: "AAPL.US", sector: "Electronic Technology", iso2: "US", country: "United States", mcap_usd: 4e12 }),
          node("2330.TW", { ticker: "2330.TW", sector: "Electronic Technology", iso2: "TW", country: "Taiwan", mcap_usd: 1.7e12 }),
          node("FN.US", { ticker: "FN.US", sector: "Electronic Technology", iso2: "KY", mcap_usd: 1e10 }),
          node("n:huawei", { sector: null, iso2: "CN", country: "China" }),
          node("anon:customer-one", { anonymous: true }),
          node("AMD.US", { ticker: "AMD.US", sector: "Electronic Technology", iso2: "US", country: "United States", mcap_usd: 3e11 }),
          node("BLK.US", { ticker: "BLK.US", sector: "Finance", iso2: "US", country: "United States" })],
  links: [link("AAPL.US", "customer", 4e9), link("anon:customer-one", "customer", 4.2e10, { anonymous: true }), link("2330.TW", "supplier", null, { basis: "ai" }),
          link("FN.US", "supplier", 7.6e8, { basis: "reverse" }), link("n:huawei", "competitor", null, { basis: "ai" }),
          link("AMD.US", "competitor", null, { basis: "peer", bases: ["peer"] }), link("BLK.US", "investor", 2e10, { basis: "13f" }),
          link("ghost", "partner", null)],
};

// ---- join
const rows = C.rowsOf(p);
assert.equal(rows.length, 8);
assert.equal(rows.find((r) => r.node === "ghost")!.n.name, "ghost", "a link without its node keeps a stand-in");
assert.equal(rows.find((r) => r.node === "AAPL.US")!.n.ticker, "AAPL.US");

// ---- filter
const f = { ...C.DEFAULT_FILTER, roles: [...C.ROLES] };
assert.equal(C.applyFilter(rows, f).length, 8);
assert.equal(C.applyFilter(rows, { ...f, unnamed: false }).length, 7);
assert.equal(C.applyFilter(rows, { ...f, peers: false }).length, 7, "industry peers only");
assert.deepEqual(C.applyFilter(rows, { ...f, minValue: 1e9 }).map((r) => r.node).sort(), ["AAPL.US", "BLK.US", "anon:customer-one"]);
assert.deepEqual(C.applyFilter(rows, { ...f, roles: ["supplier"] }).map((r) => r.node).sort(), ["2330.TW", "FN.US"]);

// ---- top N per role
const g = C.groupsOf(rows, 1);
assert.deepEqual(g.map((x) => x.role), ["customer", "supplier", "partner", "competitor", "investor"], "empty roles left out, role order kept");
const cust = g[0];
assert.equal(cust.shown[0].node, "anon:customer-one", "largest value first");
assert.equal(cust.rest.length, 1);
assert.equal(cust.restValue, 4e9);
assert.equal(cust.total, 2);
const sup = g[1];
assert.equal(sup.shown[0].node, "FN.US", "valued before unvalued");
assert.equal(C.groupsOf(rows, 0)[0].rest.length, 0, "0 = all");

// ---- band widths
const bw = C.bandWidths([100, null, 300], 100, 2);
assert.equal(bw[1], 2, "unvalued at the floor");
assert.ok(Math.abs(bw.reduce((a, b) => a + b, 0) - 100) < 1e-9, "fills the room");
assert.ok(Math.abs((bw[2] - 2) / (bw[0] - 2) - 3) < 1e-9, "linear in value");

// ---- Sankey
const L = C.sankeyLayout(C.groupsOf(rows, 5, [...C.LEFT, ...C.RIGHT]), 1000, 600);
const left = L.nodes.filter((n) => n.side === "L"), right = L.nodes.filter((n) => n.side === "R");
assert.deepEqual(new Set(left.map((n) => n.group.role)), new Set(["supplier", "investor"]));
assert.ok(left.every((n) => n.x === 250) && right.every((n) => n.x === 750), "two columns");
assert.ok(left.every((n, i) => i === 0 || n.y > left[i - 1].y), "top to bottom");
const bandOf = (id: string) => L.bands.find((b) => b.node.row?.node === id)!;
assert.ok(bandOf("BLK.US").w > bandOf("FN.US").w, "$20B thicker than $0.76B");
assert.ok(Math.abs((bandOf("AAPL.US").w - 2) / (bandOf("FN.US").w - 2) - 4e9 / 7.6e8) < 1e-6, "one dollar scale for flows on both sides");
const maxFlowW = Math.max(...L.bands.filter((b) => !C.STAKE.includes(b.node.group.role)).map((b) => b.w));
assert.ok(bandOf("BLK.US").w <= maxFlowW + 1e-9, "a stake is never thicker than the largest flow (own scale)");
const rb = L.bands.filter((b) => b.node.side === "R");
assert.ok(rb.every((b, i) => i === 0 || b.y2 > rb[i - 1].y2), "bands stack on the bar in node order");
assert.ok(L.center.h >= rb.reduce((s, b) => s + b.w, 0) - 1e-9, "the bar holds every band");
assert.match(C.ribbon(0, 10, 100, 50, 4), /^M0\.0,8\.0 C50\.0,8\.0 50\.0,48\.0 100\.0,48\.0 L100\.0,52\.0 C50\.0,52\.0 50\.0,12\.0 0\.0,12\.0 Z$/);

// ---- chord
const CL = C.chordLayout(C.groupsOf(rows, 5));
assert.ok(Math.abs(CL.target.a1 - CL.target.a0 - Math.PI * 2 * 0.3) < 1e-9, "the company takes 30% of the circle");
assert.equal(CL.arcs.length, 8);
assert.ok(CL.arcs.every((a, i) => a.a1 > a.a0 && (i === 0 || a.a0 > CL.arcs[i - 1].a1)), "arcs in order, no overlap");
assert.ok(CL.arcs[CL.arcs.length - 1].a1 <= CL.target.a0 + Math.PI * 2 + 1e-9, "the arcs fit the rest of the circle");
const rsum = CL.ribbons.reduce((s, r) => s + (r.t1 - r.t0), 0);
assert.ok(Math.abs(rsum - (CL.target.a1 - CL.target.a0)) < 1e-9, "ribbons split the company's arc");
const big = CL.arcs.find((a) => a.row?.node === "anon:customer-one")!, small = CL.arcs.find((a) => a.row?.node === "n:huawei")!;
assert.ok(big.a1 - big.a0 > small.a1 - small.a0, "value widens an arc, unvalued keep a floor");
assert.ok(small.a1 - small.a0 > 0);

// ---- sector / country mix
const sm = C.sectorMix(rows, "Unclassified");
assert.equal(sm[0].label, "Electronic Technology");
assert.equal(sm[0].n, 4);
assert.equal(sm[0].roles.customer, 1);
assert.equal(sm.find((m) => m.label === "Unclassified")!.n, 3);
const cm = C.countryMix(rows);
assert.equal(cm[0].key, "US");
assert.equal(cm[0].n, 3);
assert.equal(cm.reduce((s, m) => s + m.n, 0), 6, "links without a country are left out");
const shares = C.roleShares(cm[0]);
assert.ok(Math.abs(shares.reduce((s, x) => s + x[1], 0) - 1) < 1e-9);
assert.equal(shares[0][1] >= shares[shares.length - 1][1], true, "largest share first");

// ---- text and ids
assert.equal(C.usd(6e10), "$60.0B");
assert.equal(C.usd(8.12e8), "$812M");
assert.equal(C.usd(4.1e12), "$4.1T");
assert.equal(C.usd(950), "$950");
assert.equal(C.usd(null), "—");
assert.equal(C.uiSec("NVDA.US"), "NVDA.US");
assert.equal(C.uiSec("PETR4"), "PETR4");
assert.equal(C.uiSec("2330.TW"), "2330.TW.YF");
assert.equal(C.uiSec("000660.KS"), "000660.KS.YF");
assert.equal(C.uiSec(null), null);
assert.equal(C.uiSec("n:huawei"), null);

// ---- map
assert.deepEqual(C.project(-1800, 840, 1000, 400), [0, 0]);
assert.deepEqual(C.project(1800, -580, 1000, 400), [1000, 400]);
const sq = [[0, 0, 100, 0, 100, 100, 0, 100]];
assert.match(C.ringsPath(sq, 360, 142), /^M180\.0,.*Z$/);
assert.equal((C.ringsPath([[1790, 0, -1790, 0, -1790, 10]], 1000, 400).match(/M/g) ?? []).length, 2, "a ring crossing the antimeridian is split");
const bb = C.ringsBox(sq, 360, 142);
assert.ok(bb.w > 9.9 && bb.w < 10.1, "10° wide");

// ---- force layout
const pos = C.forceLayout(5, [[0, 1, 100], [0, 2, 100], [0, 3, 100], [0, 4, 100]], 200);
assert.deepEqual(pos[0], [0, 0, 0], "the company stays at the centre");
const dist = pos.slice(1).map((q) => Math.hypot(...q));
assert.ok(dist.every((d) => d > 40 && d < 400), `counterparties around it: ${dist.map((d) => d.toFixed(0))}`);
assert.deepEqual(C.forceLayout(5, [[0, 1, 100]], 50, 3), C.forceLayout(5, [[0, 1, 100]], 50, 3), "deterministic");

console.log("splc.test.ts ok");
