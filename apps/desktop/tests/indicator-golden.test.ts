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
const FIXTURE = new URL("./fixtures/indicator-golden.json", import.meta.url);
const SOURCE = new URL("../src/functions/indicators.ts", import.meta.url);
/** SHA-256 of indicators.ts with LF line ends (a CRLF checkout hashes the same): test_techind.py recomputes it, so a
 *  change to indicators.ts without regenerating the fixture fails the worker tests too. */
const sourceSha = createHash("sha256").update(readFileSync(SOURCE, "utf8").replace(/\r\n/g, "\n"), "utf8").digest("hex");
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
  return out;
}

const series = { walk: walk(320, 20261110), holed: holed() };
const golden = {
  about: "Golden vectors of apps/desktop/src/functions/indicators.ts for the worker's techind.py (decision D3). "
    + "Generated by apps/desktop/tests/indicator-golden.test.ts --write; do not edit by hand.",
  tolerance: 1e-9,
  source: { file: "apps/desktop/src/functions/indicators.ts", sha256: sourceSha },
  series: Object.fromEntries(Object.entries(series).map(([k, b]) => [k, { inputs: b, cases: cases(b) }])),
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
  }
  console.log(`ok - indicator golden vectors current (${n} cases)`);
}
