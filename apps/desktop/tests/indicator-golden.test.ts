// Golden vectors of the indicator math, shared with the worker (decision D3: the worker computes indicators for
// screening, the browser for charting; sidecar/src/personalbb_worker/techind.py must match these to 1e-9, checked by
// sidecar/tests/test_techind.py).
//
//   node --experimental-strip-types --no-warnings tests/indicator-golden.test.ts           check the fixture is current
//   node --experimental-strip-types --no-warnings tests/indicator-golden.test.ts --write   regenerate it
//
// The inputs are deterministic (a fixed LCG), so the fixture only changes when indicators.ts changes. Rolling
// high/low and the volume average/z-score have no exported twin in indicators.ts: they are derived here from the
// same primitives (highest()/lowest() as written there, sma(), stdev()), which is how the worker defines them.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";
import { atr, bollinger, ema, macd, rsi, sma, stdev, trueRange, type Series } from "../src/functions/indicators.ts";
// Study library (OB-3.1) and its registry (OB-3.2): studyregistry.ts imports "./indicators" without the extension, so
// the resolver hook of resolve-ts.mjs is installed first and the registry is imported dynamically.
import {
  accDist, aroon, chaikinOsc, cci, cmf, donchian, envelope, kama, keltner, kst, mfi, pivots, ppo, psar, roc, stochRsi, supertrend, trix,
  typicalPrice, vortex, williamsR,
} from "../src/functions/indicators.ts";
await import("./resolve-ts.mjs");
const { STUDIES, pivotPeriods, runStudy, studyCatalogue } = await import("../src/functions/studyregistry.ts");
const REGISTRY = new URL("../src/functions/studyregistry.ts", import.meta.url);

const FIXTURE = new URL("./fixtures/indicator-golden.json", import.meta.url);
const SOURCE = new URL("../src/functions/indicators.ts", import.meta.url);
/** SHA-256 of indicators.ts with LF line ends (a CRLF checkout hashes the same): test_techind.py recomputes it, so a
 *  change to indicators.ts without regenerating the fixture fails the worker tests too. */
const sourceSha = createHash("sha256").update(readFileSync(SOURCE, "utf8").replace(/\r\n/g, "\n"), "utf8").digest("hex");
const registrySha = createHash("sha256").update(readFileSync(REGISTRY, "utf8").replace(/\r\n/g, "\n"), "utf8").digest("hex");
const isNum = (x: number | null | undefined): x is number => x != null && Number.isFinite(x);

/** Park–Miller LCG: the same numbers on every machine and Node version. */
function rng(seed: number) {
  let s = seed;
  return () => { s = (s * 48271) % 2147483647; return s / 2147483647; };
}

interface Bars { open: Series; high: Series; low: Series; close: Series; volume: Series }

function walk(n: number, seed: number, start = 30): Bars {
  const r = rng(seed);
  const out: Bars = { open: [], high: [], low: [], close: [], volume: [] };
  let c = start;
  for (let i = 0; i < n; i++) {
    const o = c * (1 + (r() - 0.5) * 0.02);
    c = Math.max(1, o * (1 + (r() - 0.5) * 0.05));
    const hi = Math.max(o, c) * (1 + r() * 0.015), lo = Math.min(o, c) * (1 - r() * 0.015);
    out.open.push(+o.toFixed(2)); out.close.push(+c.toFixed(2)); out.high.push(+hi.toFixed(2)); out.low.push(+lo.toFixed(2));
    out.volume.push(Math.round(1e6 * (0.4 + r() * 1.2) * (r() < 0.05 ? 4 : 1)));
  }
  return out;
}

/** A walk with holes (missing bars), a flat stretch (RSI's 50 branch) and a one-way run (RSI 100). */
function holed(): Bars {
  const b = walk(140, 7, 12);
  for (const i of [3, 41, 42, 97]) { b.open[i] = null; b.high[i] = null; b.low[i] = null; b.close[i] = null; b.volume[i] = null; }
  for (let i = 60; i < 80; i++) { b.open[i] = 13; b.high[i] = 13; b.low[i] = 13; b.close[i] = 13; b.volume[i] = 500_000; }
  for (let i = 80; i < 100; i++) if (i !== 97) { const x = 13 + (i - 79) * 0.1; b.open[i] = x; b.high[i] = x; b.low[i] = x; b.close[i] = +x.toFixed(2); }
  return b;
}

// highest()/lowest() of indicators.ts (module-private there), applied at every bar.
const rollMax = (v: Series, n: number): Series => v.map((_, i) => {
  if (i < n - 1) return null;
  let m = -Infinity;
  for (let j = i - n + 1; j <= i; j++) { const x = v[j]; if (!isNum(x)) return null; if (x > m) m = x; }
  return m;
});
const rollMin = (v: Series, n: number): Series => v.map((_, i) => {
  if (i < n - 1) return null;
  let m = Infinity;
  for (let j = i - n + 1; j <= i; j++) { const x = v[j]; if (!isNum(x)) return null; if (x < m) m = x; }
  return m;
});
const prev = (v: Series): Series => [null, ...v.slice(0, -1)];
const volAvgPrev = (v: Series, n: number) => prev(sma(v, n));
const volRatio = (v: Series, n: number): Series => {
  const a = volAvgPrev(v, n);
  return v.map((x, i) => (!isNum(x) || a[i] == null || (a[i] as number) <= 0 ? null : x / (a[i] as number)));
};
const volZ = (v: Series, n: number): Series => {
  const a = volAvgPrev(v, n), s = prev(stdev(v, n));
  return v.map((x, i) => (!isNum(x) || a[i] == null || s[i] == null || s[i] === 0 ? null : (x - (a[i] as number)) / (s[i] as number)));
};

interface Case { fn: string; args: Record<string, number>; out: Record<string, Series> }

function cases(b: Bars): Case[] {
  const { high: h, low: l, close: c, volume: v } = b;
  const out: Case[] = [];
  for (const n of [5, 20, 50, 200]) out.push({ fn: "sma", args: { n }, out: { v: sma(c, n) } });
  for (const n of [9, 21, 200]) out.push({ fn: "ema", args: { n }, out: { v: ema(c, n) } });
  for (const n of [2, 14]) out.push({ fn: "rsi", args: { n }, out: { v: rsi(c, n) } });
  out.push({ fn: "stdev", args: { n: 20 }, out: { v: stdev(c, 20) } });
  const bb = bollinger(c, 20, 2);
  out.push({ fn: "bollinger", args: { n: 20, k: 2 }, out: { mid: bb.mid, upper: bb.upper, lower: bb.lower } });
  const m = macd(c, 12, 26, 9);
  out.push({ fn: "macd", args: { fast: 12, slow: 26, sig: 9 }, out: { macd: m.macd, signal: m.signal, hist: m.hist } });
  out.push({ fn: "true_range", args: {}, out: { v: trueRange(h, l, c) } });
  out.push({ fn: "atr", args: { n: 14 }, out: { v: atr(h, l, c, 14) } });
  for (const n of [20, 252]) {
    out.push({ fn: "rolling_max", args: { n }, out: { close: rollMax(c, n), high: rollMax(h, n) } });
    out.push({ fn: "rolling_min", args: { n }, out: { close: rollMin(c, n), low: rollMin(l, n) } });
  }
  out.push({ fn: "vol_avg_prev", args: { n: 20 }, out: { v: volAvgPrev(v, 20) } });
  out.push({ fn: "vol_ratio", args: { n: 20 }, out: { v: volRatio(v, 20) } });
  out.push({ fn: "vol_zscore", args: { n: 20 }, out: { v: volZ(v, 20) } });
  // ---- study library (OB-3.1); appended after the original cases so their order and values do not change
  out.push({ fn: "typical_price", args: {}, out: { v: typicalPrice(h, l, c) } });
  out.push({ fn: "keltner", args: { n: 20, atrN: 10, k: 2 }, out: { ...keltner(h, l, c, 20, 10, 2) } });
  out.push({ fn: "donchian", args: { n: 20 }, out: { ...donchian(h, l, 20) } });
  for (const [n, mult] of [[10, 3], [7, 1.5]]) out.push({ fn: "supertrend", args: { n, mult }, out: { ...supertrend(h, l, c, n, mult) } });
  for (const [step, max] of [[0.02, 0.2], [0.01, 0.1]]) out.push({ fn: "psar", args: { step, max }, out: { ...psar(h, l, step, max) } });
  out.push({ fn: "cci", args: { n: 20, c: 0.015 }, out: { v: cci(h, l, c, 20, 0.015) } });
  out.push({ fn: "williams_r", args: { n: 14 }, out: { v: williamsR(h, l, c, 14) } });
  out.push({ fn: "mfi", args: { n: 14 }, out: { v: mfi(h, l, c, v, 14) } });
  out.push({ fn: "cmf", args: { n: 20 }, out: { v: cmf(h, l, c, v, 20) } });
  out.push({ fn: "acc_dist", args: {}, out: { v: accDist(h, l, c, v) } });
  out.push({ fn: "chaikin_osc", args: { fast: 3, slow: 10 }, out: { v: chaikinOsc(h, l, c, v, 3, 10) } });
  for (const n of [25, 14]) out.push({ fn: "aroon", args: { n }, out: { ...aroon(h, l, n) } });
  out.push({ fn: "vortex", args: { n: 14 }, out: { ...vortex(h, l, c, 14) } });
  for (const n of [12, 1]) out.push({ fn: "roc", args: { n }, out: { v: roc(c, n) } });
  out.push({ fn: "trix", args: { n: 15, sig: 9 }, out: { ...trix(c, 15, 9) } });
  out.push({ fn: "kst", args: { r1: 10, r2: 15, r3: 20, r4: 30, s1: 10, s2: 10, s3: 10, s4: 15, sig: 9 }, out: { ...kst(c) } });
  for (const k of [3, 1]) out.push({ fn: "stoch_rsi", args: { rsiN: 14, n: 14, k, d: 3 }, out: { ...stochRsi(c, 14, 14, k, 3) } });
  out.push({ fn: "kama", args: { n: 10, fast: 2, slow: 30 }, out: { v: kama(c, 10, 2, 30) } });
  out.push({ fn: "ppo", args: { fast: 12, slow: 26, sig: 9 }, out: { ...ppo(c, 12, 26, 9) } });
  // Pivot periods: keys = floor(i / group) (group 0: every bar its own period, keys = null).
  for (const [group, fib] of [[5, 0], [5, 1], [0, 0]]) {
    const keys = group ? c.map((_, i) => Math.floor(i / group)) : null;
    out.push({ fn: "pivots", args: { group, fib }, out: { ...pivots(h, l, c, keys, !!fib) } });
  }
  // ---- review fixes (appended): a PSAR step above the maximum (cut to it, as TA-Lib) and pivots with a known start
  // (first = 1: the first period is complete; first = 2: the previous period's H/L/C is given).
  out.push({ fn: "psar", args: { step: 0.3, max: 0.05 }, out: { ...psar(h, l, 0.3, 0.05) } });
  for (const [group, fib, first] of [[5, 0, 1], [5, 1, 2], [0, 0, 1]]) {
    const keys = group ? c.map((_, i) => Math.floor(i / group)) : null;
    out.push({ fn: "pivots", args: { group, fib, first }, out: { ...pivots(h, l, c, keys, !!fib, pivotStart(first)) } });
  }
  // ---- MAE (appended): moving-average envelope
  for (const [n, pct] of [[20, 2.5], [5, 10]]) out.push({ fn: "envelope", args: { n, pct }, out: { ...envelope(c, n, pct) } });
  return out;
}

const pivotStart = (first: number) => (first === 2 ? { prev: PREV } : first === 1 ? { firstComplete: true } : {});
const PREV = { high: 31.5, low: 28.25, close: 30 };

/** A walk where some bars lack volume but have prices, and some lack high/low but have a close (the volume studies
 *  must give null there, never 0; the high-low studies must not see a zero range). */
function volgap(): Bars {
  const b = walk(160, 99, 20);
  for (const i of [5, 30, 31, 77, 120]) b.volume[i] = null;
  for (const i of [50, 90]) { b.high[i] = null; b.low[i] = null; }
  return b;
}

/** runStudy() of every registry study the worker computes (py set), at its defaults, on pivot periods of 5 bars;
 *  then a few with other parameters and pivot starts. The worker's techind.run_study must give the same outputs. */
interface Run { id: string; params: Record<string, number>; group: number; first: number; out: Record<string, Series> }
function runs(b: Bars): Run[] {
  const keys = b.close.map((_, i) => Math.floor(i / 5));
  const x = { high: b.high, low: b.low, close: b.close, volume: b.volume, keys };
  const out: Run[] = STUDIES.filter((s) => s.py && s.compute).map((s) => ({ id: s.id, params: {}, group: 5, first: 0, out: runStudy(s, x)! }));
  const extra: [string, Record<string, number>, number][] = [
    ["PSAR", { step: 0.3, max: 0.05 }, 0], ["MA", { n1: 5, n2: 10, n3: 30 }, 0], ["CCI", { n: 10, c: 0.02 }, 0],
    ["KC", { n: 10, atrN: 5, k: 1.5 }, 0], ["STOCHRSI", { rsiN: 7, n: 9, k: 1, d: 2 }, 0],
    ["PIVOT", {}, 1], ["FIBPIV", {}, 2], ["MAE", { n: 7, pct: 4 }, 0],
  ];
  for (const [id, params, first] of extra) {
    const s = STUDIES.find((e) => e.id === id)!;
    out.push({ id, params, group: 5, first, out: runStudy(s, { ...x, pivotStart: pivotStart(first) }, params)! });
  }
  return out;
}

/** pivotPeriods() on dated / intraday time lists (the worker's pivot_periods must give the same unit and keys). */
function pivotPeriodCases() {
  const days = (from: string, n: number, step: number, weekdays = false) => {
    const out: string[] = [];
    const d = new Date(`${from}T00:00:00Z`);
    while (out.length < n) {
      if (!weekdays || (d.getUTCDay() % 6 !== 0)) out.push(d.toISOString().slice(0, 10));
      d.setUTCDate(d.getUTCDate() + step);
    }
    return out;
  };
  const secs = (from: number, n: number, step: number, perDay: number) =>
    Array.from({ length: n }, (_, i) => from + Math.floor(i / perDay) * 86400 + (i % perDay) * step);
  const t30 = secs(1767621600, 60, 1800, 14);  // 2026-01-05 14:00 UTC, 14 half-hours a day
  const list: { times: (string | number)[]; session: (string | number)[] | null }[] = [
    { times: [], session: null },
    { times: days("2025-12-22", 40, 1, true), session: null },          // daily -> month
    { times: days("2025-11-03", 30, 7), session: null },                // weekly Mondays -> year of the Thursday
    { times: days("2024-01-01", 30, 30), session: null },               // ~monthly -> year
    { times: secs(1767621600, 200, 300, 80), session: null },           // 5-minute, no session -> UTC day
    { times: t30, session: t30.map((x) => new Date((x - 10800) * 1000).toISOString().slice(0, 10)) },  // 30-minute -> week
    { times: secs(1767621600, 50, 3600, 7), session: secs(1767621600, 50, 3600, 7).map((x) => Math.floor((x - 10800) / 86400)) },
    { times: secs(1767621600, 50, 900, 26), session: secs(1767621600, 50, 900, 26).map((x) => `S${Math.floor(x / 86400)}`) },
  ];
  return list.map((c) => ({ ...c, ...pivotPeriods(c.times, c.session) }));
}

const series = { walk: walk(320, 20261110), holed: holed(), volgap: volgap() };
const golden = {
  about: "Golden vectors of apps/desktop/src/functions/indicators.ts for the worker's techind.py (decision D3). "
    + "Generated by apps/desktop/tests/indicator-golden.test.ts --write; do not edit by hand.",
  tolerance: 1e-9,
  source: { file: "apps/desktop/src/functions/indicators.ts", sha256: sourceSha },
  series: Object.fromEntries(Object.entries(series).map(([k, b]) => [k, { inputs: b, cases: cases(b), runs: runs(b) }])),
  pivot_periods: pivotPeriodCases(),
  // The study registry as plain JSON (studyCatalogue()): test_techind checks techind.STUDIES against it.
  studies_source: { file: "apps/desktop/src/functions/studyregistry.ts", sha256: registrySha },
  studies: studyCatalogue(),
};

if (process.argv.includes("--write")) {
  writeFileSync(FIXTURE, `${JSON.stringify(golden)}\n`);
  console.log("wrote", FIXTURE.pathname);
} else {
  const stored = JSON.parse(readFileSync(FIXTURE, "utf8"));
  assert.equal(stored.source?.sha256, sourceSha, "indicators.ts changed since the fixture was generated — run with --write and re-run test_techind");
  let n = 0;
  for (const [name, s] of Object.entries(golden.series)) {
    const want = stored.series[name];
    assert.ok(want, `fixture lacks series ${name}: run with --write`);
    assert.deepEqual(want.inputs, JSON.parse(JSON.stringify(s.inputs)), `${name}: inputs changed — run with --write`);
    assert.equal(want.cases.length, s.cases.length, `${name}: case list changed — run with --write`);
    s.cases.forEach((c, ci) => {
      const w = want.cases[ci];
      assert.equal(w.fn, c.fn);
      for (const [k, got] of Object.entries(c.out)) {
        got.forEach((g, i) => {
          const e = w.out[k][i];
          if (e == null) assert.equal(g, null, `${name} ${c.fn}.${k}[${i}]: expected null, got ${g}`);
          else assert.ok(g != null && Math.abs(g - e) <= 1e-9 * Math.max(1, Math.abs(e)), `${name} ${c.fn}.${k}[${i}]: ${e} != ${g} — indicators.ts changed: run with --write and re-run test_techind`);
        });
      }
      n++;
    });
    assert.equal(want.runs?.length, s.runs.length, `${name}: study runs changed — run with --write`);
    s.runs.forEach((r, ri) => {
      const w = want.runs[ri];
      assert.equal(w.id, r.id);
      assert.deepEqual(Object.keys(w.out), Object.keys(r.out), `${name} run ${r.id}: outputs changed — run with --write`);
      for (const [k, got] of Object.entries(r.out)) got.forEach((g, i) => {
        const e = w.out[k][i];
        if (e == null) assert.equal(g, null, `${name} run ${r.id}.${k}[${i}]: expected null, got ${g}`);
        else assert.ok(g != null && Math.abs(g - e) <= 1e-9 * Math.max(1, Math.abs(e)), `${name} run ${r.id}.${k}[${i}]: ${e} != ${g} — run with --write`);
      });
      n++;
    });
  }
  assert.deepEqual(stored.pivot_periods, JSON.parse(JSON.stringify(golden.pivot_periods)), "pivotPeriods changed — run with --write and re-run test_techind");
  assert.equal(stored.studies_source?.sha256, registrySha, "studyregistry.ts changed since the fixture was generated — run with --write and re-run test_techind");
  assert.deepEqual(stored.studies, JSON.parse(JSON.stringify(golden.studies)), "study registry changed — run with --write and re-run test_techind");
  console.log(`ok - indicator golden vectors current (${n} cases, ${golden.studies.length} registry studies)`);
}
