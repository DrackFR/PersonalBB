// Study library (OB-3.1) and registry (OB-3.2): every formula against hand-computed values (worked through in the
// comments), cross-checks against a second, definition-literal implementation on a random walk, the edge cases
// (warm-up → null, zero range / no deviation → null, missing volume → null, never 0) and the registry's own rules
// (ids, bounds, warm-up lengths, persisted ids). Parity with the worker is tests/indicator-golden.test.ts.
// Run: node --experimental-strip-types --no-warnings --import ./tests/resolve-ts.mjs tests/studies.test.ts
import assert from "node:assert/strict";
import {
  accDist, aroon, chaikinOsc, cci, cmf, donchian, ema, kama, keltner, kst, mfi, pivots, ppo, psar, roc, rsi, sma, stochRsi,
  supertrend, trix, typicalPrice, vortex, williamsR, atr, type Series,
} from "../src/functions/indicators.ts";
import {
  REGISTRY_STUDY_DEFS, STUDIES, legSegments, pivotKeys, pivotPeriods, runStudy, studyById, studyCatalogue, studyParams,
} from "../src/functions/studyregistry.ts";

let count = 0;
const ok = (name: string, f: () => void) => { f(); count++; console.log("ok -", name); };
/** Compare series to 1e-9 (relative above 1), null for null. */
const near = (got: Series, want: Series, what = "") => {
  assert.equal(got.length, want.length, `${what} length ${got.length} != ${want.length}`);
  got.forEach((g, i) => {
    const w = want[i];
    if (w == null) assert.equal(g, null, `${what}[${i}] expected null, got ${g}`);
    else assert.ok(g != null && Math.abs(g - w) <= 1e-9 * Math.max(1, Math.abs(w)), `${what}[${i}] expected ${w}, got ${g}`);
  });
};
const allNull = (s: Series, what = "") => s.forEach((x, i) => assert.equal(x, null, `${what}[${i}] expected null, got ${x}`));
const firstValue = (s: Series) => s.findIndex((x) => x != null);

/** Park–Miller walk with OHLCV (the golden generator's shape). */
function walk(n: number, seed: number) {
  let s = seed;
  const r = () => { s = (s * 48271) % 2147483647; return s / 2147483647; };
  const o: { high: Series; low: Series; close: Series; volume: Series } = { high: [], low: [], close: [], volume: [] };
  let c = 50;
  for (let i = 0; i < n; i++) {
    const op = c * (1 + (r() - 0.5) * 0.02);
    c = Math.max(1, op * (1 + (r() - 0.5) * 0.05));
    o.high.push(Math.max(op, c) * (1 + r() * 0.015)); o.low.push(Math.min(op, c) * (1 - r() * 0.015)); o.close.push(c);
    o.volume.push(Math.round(1e5 * (0.5 + r())));
  }
  return o;
}
const W = walk(400, 424242);

// ------------------------------------------------------------------ hand-computed values

ok("typical price (h + l + c)/3, null with a missing input", () => near(typicalPrice([10, 12], [8, null], [9, 11]), [9, null]));

ok("donchian 2: highest high / lowest low including the bar, mid = average", () => {
  const d = donchian([3, 5, 4, 6], [1, 2, 1, 3], 2);
  near(d.upper, [null, 5, 5, 6]); near(d.lower, [null, 1, 1, 1]); near(d.mid, [null, 3, 3, 3.5]);
});

ok("keltner 3/2/2 on a flat bar (EMA 10, true range 2): 10 ± 4, upper waits for the EMA", () => {
  const k = keltner([11, 11, 11, 11], [9, 9, 9, 9], [10, 10, 10, 10], 3, 2, 2);
  near(k.mid, [null, null, 10, 10]); near(k.upper, [null, null, 14, 14]); near(k.lower, [null, null, 6, 6]);
});

ok("williams %R 3: −100·(12 − 10)/(12 − 8) = −50; a window with no range is null", () => {
  near(williamsR([10, 12, 11], [8, 9, 9], [9, 11, 10], 3), [null, null, -50]);
  near(williamsR([5, 5, 5], [5, 5, 5], [5, 5, 5], 2), [null, null, null]);
});

ok("cci 3 on 1,2,3,4 (h = l = c): (3 − 2)/(0.015 · 2/3) = 100; no deviation is null", () => {
  const x = [1, 2, 3, 4];
  near(cci(x, x, x, 3), [null, null, 100, 100]);
  const f = [7, 7, 7, 7];
  near(cci(f, f, f, 3), [null, null, null, null]);
  const g = [0.1, 0.1, 0.1, 0.1, 0.1];  // 0.1 is not exact in binary: the SMA drifts by ~1e-17, still no deviation
  near(cci(g, g, g, 3), [null, null, null, null, null]);
});

ok("mfi 2: flows +2200, −3150, +4800 → 100·2200/5350, 100·4800/7950", () => {
  const c = [10, 11, 10.5, 12];
  near(mfi(c, c, c, [100, 200, 300, 400], 2), [null, null, (100 * 2200) / 5350, (100 * 4800) / 7950]);
});

ok("mfi: missing volume gives null (never zero); no volume at all gives nulls; no money flow is null", () => {
  const c = [10, 11, 10.5, 12, 13];
  near(mfi(c, c, c, [100, 200, null, 400, 500], 2), [null, null, null, null, 100]);
  allNull(mfi(c, c, c, undefined, 2), "no volume");
  allNull(mfi(c, c, c, [0, 0, 0, 0, 0], 2), "zero volume");
  const f = [5, 5, 5, 5];
  near(mfi(f, f, f, [1, 1, 1, 1], 2), [null, null, null, null]);
});

ok("cmf 2 and A/D: multipliers +1, −1 → (100 − 300)/400 = −0.5; A/D 100, −200", () => {
  const h = [12, 12], l = [10, 10], c = [12, 10], v = [100, 300];
  near(cmf(h, l, c, v, 2), [null, -0.5]);
  near(accDist(h, l, c, v), [100, -200]);
});

ok("cmf / A/D: a bar without range has multiplier 0 (its volume still counts); missing volume is null", () => {
  near(cmf([12, 11], [10, 11], [12, 11], [100, 300], 2), [null, 0.25]);
  near(accDist([12, 11, 13], [10, 11, 11], [12, 11, 11], [100, null, 50]), [100, null, 50]);
  allNull(cmf([12, 11], [10, 11], [12, 11], undefined, 2), "cmf without volume");
  allNull(accDist([12, 11], [10, 11], [12, 11], [null, null]), "A/D without volume");
  allNull(chaikinOsc([12, 11], [10, 11], [12, 11], undefined, 1, 2), "chaikin without volume");
});

ok("chaikin osc 1/2 on A/D 100, −200, −50: EMA1 − EMA2 = −150, 0", () => {
  // Bar 2: multiplier ((12 − 10) − (12 − 12))/2 = 1 → +150 → A/D −50. EMA2: seed (100 − 200)/2 = −50, then −50.
  near(chaikinOsc([12, 12, 12], [10, 10, 10], [12, 10, 12], [100, 300, 150], 1, 2), [null, -150, 0]);
});

ok("aroon 2: window of 3 bars, up = 100·(2 − bars since high)/2, ties to the most recent bar", () => {
  const a = aroon([1, 3, 2, 4], [1, 0, 1, 2], 2);
  near(a.up, [null, null, 50, 100]); near(a.down, [null, null, 50, 0]); near(a.osc, [null, null, 0, 100]);
  near(aroon([2, 2, 2], [1, 1, 1], 2).up, [null, null, 100]);
  near(aroon([2, 2, 2], [1, 1, 1], 2).down, [null, null, 100]);
});

ok("vortex 2: VM+ 4, 2; VM− 1, 3; TR 3, 2 → VI+ 6/5, VI− 4/5", () => {
  const v = vortex([10, 12, 11], [8, 9, 9], [9, 11, 10], 2);
  near(v.plus, [null, null, 1.2]); near(v.minus, [null, null, 0.8]);
  const f = [5, 5, 5];
  near(vortex(f, f, f, 2).plus, [null, null, null]);  // no true range
});

ok("roc 1: +10%, −10%; a zero base is null", () => {
  near(roc([100, 110, 99], 1), [null, 10, -10]);
  near(roc([0, 5, 6], 1), [null, null, 20]);
});

ok("trix 1/1 (EMA 1 = the close): 1-bar % change, signal equal", () => {
  const t = trix([100, 110, 99], 1, 1);
  near(t.trix, [null, 10, -10]); near(t.signal, [null, 10, -10]);
});

ok("kst with every period 1: (1 + 2 + 3 + 4) × ROC", () => {
  const k = kst([100, 110, 99], 1, 1, 1, 1, 1, 1, 1, 1, 1);
  near(k.kst, [null, 100, -100]); near(k.signal, [null, 100, -100]);
});

ok("stoch RSI 2/2/1/1 on RSI 100, 50, 75: 0 then 100; RSI with no move in the window is null", () => {
  const s = stochRsi([1, 2, 3, 2, 3], 2, 2, 1, 1);
  near(s.k, [null, null, null, 0, 100]); near(s.d, [null, null, null, 0, 100]);
  near(stochRsi([1, 2, 3, 4, 5, 6], 2, 2, 1, 1).k, [null, null, null, null, null, null]);  // RSI pinned at 100
});

ok("kama 2 (2/30) on 10, 11, 12, 12: ER 1 → SC 4/9; 11 + 4/9 = 103/9, then 947/81", () => {
  near(kama([10, 11, 12, 12], 2, 2, 30), [null, null, 103 / 9, 947 / 81]);
  // 10, 12, 10: no net move (ER 0) → the slowest constant (2/31)² from the previous close 12.
  near(kama([10, 12, 10], 2, 2, 30), [null, null, 12 - (2 * 4) / 961]);
  near(kama([10, 10, 10, 10], 2, 2, 30), [null, null, 10, 10]);  // a window that did not move at all: ER 0, no NaN
});

ok("kama: a window with a missing close is null; the state carries over", () => {
  const k = kama([10, 11, 12, null, 13, 14, 15], 2, 2, 30);
  assert.equal(k[3], null); assert.equal(k[4], null); assert.equal(k[5], null);
  assert.ok(k[6] != null);
});

ok("ppo 2/3/2 on 1..6: 100·(EMA2 − EMA3)/EMA3 = 25, 16.67, 12.5, 10", () => {
  const p = ppo([1, 2, 3, 4, 5, 6], 2, 3, 2);
  near(p.ppo, [null, null, 25, 50 / 3, 12.5, 10]);
  // Signal = EMA2 of the PPO: seed (25 + 50/3)/2 = 125/6, then k = 2/3: 275/18, 635/54.
  near(p.signal, [null, null, null, 125 / 6, 275 / 18, 635 / 54]);
  near(p.hist, p.ppo.map((m, i) => (m == null || p.signal[i] == null ? null : m - (p.signal[i] as number))));
});

ok("supertrend 1 × 1: down 11, up 8, up 10, down 13.5 (worked bar by bar in the comment)", () => {
  // TR 2, 3, 2, 4; hl2 9, 11, 12, 9.5. Bar 0 starts down at 9 + 2 = 11. Bar 1: close 11.5 > 11 → up, lower band
  // max(11 − 3, 7) = 8. Bar 2: lower band 12 − 2 = 10 > 8 → 10; close 12 stays above. Bar 3: close 8.5 < 10 → down; the
  // upper band was reset to 14 at bar 2 (previous close 11.5 above 11) and 13.5 < 14 → 13.5.
  const s = supertrend([10, 12, 13, 11], [8, 10, 11, 8], [9, 11.5, 12, 8.5], 1, 1);
  near(s.line, [11, 8, 10, 13.5]); near(s.trend, [-1, 1, 1, -1]);
  near(s.up, [null, 8, 10, null]); near(s.down, [11, null, null, 13.5]);
});

ok("supertrend: warm-up null until the ATR, a missing bar is null and the state carries over", () => {
  const s = supertrend(W.high, W.low, W.close, 10, 3);
  assert.equal(firstValue(s.line), 9);
  const h = [...W.high], l = [...W.low], c = [...W.close];
  c[50] = null;
  const g = supertrend(h, l, c, 10, 3);
  assert.equal(g.line[50], null);
  assert.ok(g.line[51] != null);
});

ok("psar 0.02/0.2 (worked): 9, 9.04, reversal at 12, 12; the stop stays outside the previous two bars", () => {
  // Start long (−DM −0.5 ≤ 0): SAR 9 (bar 0 low), EP 11. Bar 2: new high 12 → af 0.04, next SAR 9.04 + 0.04·(12 − 9.04)
  // = 9.1584. Bar 3: low 9 ≤ 9.1584 → short at the old EP 12, af 0.02, EP 9; next 12 + 0.02·(9 − 12) = 11.94, lifted to
  // the previous high 12. Bar 4: high 11 < 12 → SAR 12.
  const p = psar([10, 11, 12, 11.5, 11], [9, 9.5, 10.5, 9, 10]);
  near(p.sar, [null, 9, 9.04, 12, 12]); near(p.trend, [null, 1, 1, -1, -1]);
});

ok("psar starts short when the first bar's −DM wins; a missing bar restarts it", () => {
  const p = psar([10, 9.5, 9], [9, 8, 7.5]);
  near(p.trend, [null, -1, -1]); assert.equal(p.sar[1], 10);
  const q = psar([10, 11, null, 12, 13], [9, 10, null, 11, 12]);
  near(q.sar, [null, 9, null, null, 11]);
});

ok("psar never puts the stop inside the bar it applies to (random walk)", () => {
  const p = psar(W.high, W.low);
  p.sar.forEach((s, i) => {
    if (s == null) return;
    const t = p.trend[i];
    // After a reversal the stop is the old extreme, outside the bar on the new side.
    if (t === 1) assert.ok(s <= (W.low[i] as number) + 1e-12, `bar ${i}: long stop ${s} above low ${W.low[i]}`);
    else assert.ok(s >= (W.high[i] as number) - 1e-12, `bar ${i}: short stop ${s} below high ${W.high[i]}`);
  });
});

ok("pivots: group 1 (H 13, L 9, C 12) gives P 34/3, R1 41/3, S1 29/3, R2 46/3, S2 22/3, R3 53/3, S3 17/3", () => {
  const h = [10, 12, 11, 13, 14, 15], l = [8, 9, 9, 10, 12, 13], c = [9, 11, 10, 12, 13, 14];
  const k = [0, 0, 1, 1, 2, 2];
  const p = pivots(h, l, c, k);
  near(p.p, [null, null, null, null, 34 / 3, 34 / 3]);
  near(p.r1, [null, null, null, null, 41 / 3, 41 / 3]); near(p.s1, [null, null, null, null, 29 / 3, 29 / 3]);
  near(p.r2, [null, null, null, null, 46 / 3, 46 / 3]); near(p.s2, [null, null, null, null, 22 / 3, 22 / 3]);
  near(p.r3, [null, null, null, null, 53 / 3, 53 / 3]); near(p.s3, [null, null, null, null, 17 / 3, 17 / 3]);
  const f = pivots(h, l, c, k, true);
  near(f.r1.slice(4), [34 / 3 + 0.382 * 4, 34 / 3 + 0.382 * 4]); near(f.s2.slice(4), [34 / 3 - 0.618 * 4, 34 / 3 - 0.618 * 4]);
  near(f.r3.slice(4), [34 / 3 + 4, 34 / 3 + 4]);
});

ok("pivots: the first (cut) period is never a reference; a period with a missing bar gives none", () => {
  const h = [10, 12, null, 13, 14, 15, 16], l = [8, 9, null, 10, 12, 13, 14], c = [9, 11, null, 12, 13, 14, 15];
  const p = pivots(h, l, c, [0, 0, 1, 1, 2, 2, 3]);
  near(p.p, [null, null, null, null, null, null, (15 + 12 + 14) / 3]);
  near(pivots([1, 2, 3], [1, 2, 3], [1, 2, 3]).p, [null, null, 2]);  // keys null: every bar its own period
});

ok("pivotKeys: intraday = session, daily = month, monthly bars = year, epoch seconds = UTC day", () => {
  assert.deepEqual(pivotKeys(["2026-01-30", "2026-02-02", "2026-02-03"]), ["2026-01", "2026-02", "2026-02"]);
  assert.deepEqual(pivotKeys(["2025-11-28", "2025-12-31", "2026-01-30"]), ["2025", "2025", "2026"]);
  assert.deepEqual(pivotKeys([1, 2], ["a", "b"]), ["a", "b"]);
  // 5-minute bars across midnight UTC (23:55, 00:00, 00:05 of days 3 / 4).
  assert.deepEqual(pivotKeys([0, 1, 2].map((k) => 86400 * 3 + 86100 + 300 * k)), [3, 4, 4]);
});

// ------------------------------------------------------------------ cross-checks against a definition-literal version

ok("cci = Lambert's formula computed window by window", () => {
  const n = 20, tp = W.close.map((c, i) => ((W.high[i] as number) + (W.low[i] as number) + (c as number)) / 3);
  const got = cci(W.high, W.low, W.close, n);
  for (let i = n - 1; i < tp.length; i++) {
    const win = tp.slice(i - n + 1, i + 1), m = win.reduce((a, b) => a + b, 0) / n;
    const md = win.reduce((a, b) => a + Math.abs(b - m), 0) / n;
    const want = (tp[i] - m) / (0.015 * md);
    assert.ok(Math.abs((got[i] as number) - want) < 1e-7 * Math.max(1, Math.abs(want)), `cci[${i}] ${got[i]} != ${want}`);
  }
});

ok("mfi = 100 − 100/(1 + money ratio) (Quong & Soudack's form)", () => {
  const n = 14, tp = typicalPrice(W.high, W.low, W.close) as number[];
  const got = mfi(W.high, W.low, W.close, W.volume, n);
  for (let i = n; i < tp.length; i++) {
    let pos = 0, neg = 0;
    for (let j = i - n + 1; j <= i; j++) {
      const f = tp[j] * (W.volume[j] as number);
      if (tp[j] > tp[j - 1]) pos += f; else if (tp[j] < tp[j - 1]) neg += f;
    }
    const want = 100 - 100 / (1 + pos / neg);
    assert.ok(Math.abs((got[i] as number) - want) < 1e-9, `mfi[${i}] ${got[i]} != ${want}`);
  }
});

ok("williams %R = stochastic %K − 100; aroon = index of the extreme in the window", () => {
  const n = 14, wr = williamsR(W.high, W.low, W.close, n);
  for (let i = n - 1; i < W.close.length; i++) {
    const hh = Math.max(...(W.high.slice(i - n + 1, i + 1) as number[])), ll = Math.min(...(W.low.slice(i - n + 1, i + 1) as number[]));
    const k = (100 * ((W.close[i] as number) - ll)) / (hh - ll);
    assert.ok(Math.abs((wr[i] as number) - (k - 100)) < 1e-9);
  }
  const a = aroon(W.high, W.low, 25);
  for (let i = 25; i < W.high.length; i++) {
    const win = W.high.slice(i - 25, i + 1) as number[];
    const at = win.lastIndexOf(Math.max(...win));
    assert.ok(Math.abs((a.up[i] as number) - (100 * at) / 25) < 1e-9);
  }
});

ok("kst = Σ weight × SMA(ROC); keltner = EMA ± k·ATR; trix = % change of EMA³", () => {
  const k = kst(W.close);
  const parts = [[10, 10, 1], [15, 10, 2], [20, 10, 3], [30, 15, 4]].map(([r, s, w]) => sma(roc(W.close, r), s).map((x) => (x == null ? null : w * x)));
  k.kst.forEach((x, i) => {
    const ps = parts.map((p) => p[i]);
    if (ps.some((p) => p == null)) assert.equal(x, null);
    else assert.ok(Math.abs((x as number) - (ps as number[]).reduce((a, b) => a + b, 0)) < 1e-9);
  });
  const kc = keltner(W.high, W.low, W.close, 20, 10, 2), e = ema(W.close, 20), a = atr(W.high, W.low, W.close, 10);
  kc.upper.forEach((u, i) => { if (u != null) assert.ok(Math.abs(u - ((e[i] as number) + 2 * (a[i] as number))) < 1e-9); });
  const e3 = ema(ema(ema(W.close, 15), 15), 15), t = trix(W.close, 15, 9);
  t.trix.forEach((x, i) => { if (x != null) assert.ok(Math.abs(x - 100 * ((e3[i] as number) / (e3[i - 1] as number) - 1)) < 1e-9); });
});

ok("stoch RSI with k = d = 1 is Chande–Kroll's (RSI − min)/(max − min) × 100", () => {
  const r = rsi(W.close, 14), s = stochRsi(W.close, 14, 14, 1, 1);
  for (let i = 27; i < r.length; i++) {
    const win = r.slice(i - 13, i + 1) as number[];
    const want = (100 * ((r[i] as number) - Math.min(...win))) / (Math.max(...win) - Math.min(...win));
    assert.ok(Math.abs((s.k[i] as number) - want) < 1e-9);
  }
});

// ------------------------------------------------------------------ registry

const ORIGINAL = ["MA", "EMA", "BB", "VWAP", "ICHI", "VAP", "GARCH", "RSI", "MACD", "STOCH", "ADX", "ATR", "OBV"];
/** Other CHART tails (periods, chart types, bar sizes, modes): a study id must never collide with one. */
const OTHER_TAILS = ["1D", "5D", "1M", "3M", "6M", "YTD", "1Y", "2Y", "5Y", "MAX", "ADJ", "RAW", "LINE", "MTN", "CANDLE", "BARS", "HA",
  "VS", "PX", "B100", "MTF", "1MIN", "2MIN", "5MIN", "15MIN", "30MIN", "1H", "90MIN", "DAILY", "WEEKLY", "MONTHLY"];

ok("registry: unique upper-case ids; the 13 persisted ids are builtin and unchanged; no clash with other CHART tails", () => {
  const ids = STUDIES.map((s) => s.id);
  assert.equal(new Set(ids).size, ids.length);
  ids.forEach((id) => assert.match(id, /^[A-Z][A-Z0-9]*$/));
  assert.deepEqual(STUDIES.filter((s) => s.builtin).map((s) => s.id), ORIGINAL);
  ids.forEach((id) => assert.ok(!OTHER_TAILS.includes(id), `${id} clashes with a CHART tail`));
  assert.ok(STUDIES.length - ORIGINAL.length >= 20, `only ${STUDIES.length - ORIGINAL.length} new studies`);
});

ok("registry: popover defs = the non-builtin entries with their default params", () => {
  const extra = STUDIES.filter((s) => !s.builtin);
  assert.deepEqual(Object.keys(REGISTRY_STUDY_DEFS), extra.map((s) => s.id));
  for (const s of extra) {
    const d = REGISTRY_STUDY_DEFS[s.id];
    assert.equal(d.tail, s.id); assert.equal(d.group, s.group); assert.equal(d.pane, s.pane);
    assert.deepEqual(d.params, Object.fromEntries(s.params.map((p) => [p.key, p.def])));
    assert.ok(s.compute, `${s.id} has no computation`);
    assert.ok(s.outputs.some((o) => o.style !== "none"), `${s.id} draws nothing`);
    assert.equal(s.group === "osc", s.pane === "own", `${s.id}: oscillators get a pane of their own`);
  }
});

ok("registry: every default lies within its bounds; studyParams clamps, rounds periods and drops unknown keys", () => {
  for (const s of STUDIES) for (const p of s.params) {
    assert.ok(p.min <= p.def && p.def <= p.max, `${s.id}.${p.key}`);
    if (p.int) assert.equal(Math.round(p.def), p.def);
  }
  const cciE = studyById("CCI")!;
  assert.deepEqual(studyParams(cciE, { n: 0, c: 5, x: 3 }), { n: 2, c: 1 });
  assert.deepEqual(studyParams(cciE, { n: 20.6 }), { n: 21, c: 0.015 });
  assert.deepEqual(studyParams(cciE, { n: Number.NaN }), { n: 20, c: 0.015 });
});

ok("registry: warm-up = the first index where every non-sparse output has a value (default params, no gaps)", () => {
  const x = { ...W, keys: null };
  for (const s of STUDIES) {
    const out = runStudy(s, x);
    const w = s.warmup(studyParams(s));
    if (!out) { assert.ok(s.id === "VAP" || s.id === "GARCH", `${s.id} has no computation`); continue; }
    for (const o of s.outputs) assert.ok(out[o.key], `${s.id} lacks output ${o.key}`);
    if (w == null) continue;
    const firsts = s.outputs.filter((o) => !o.sparse).map((o) => firstValue(out[o.key]));
    firsts.forEach((f, j) => assert.ok(f >= 0 && f <= w, `${s.id}.${s.outputs[j].key} starts at ${f}, warm-up ${w}`));
    assert.equal(Math.max(...firsts), w, `${s.id}: warm-up ${w}, last output starts at ${Math.max(...firsts)}`);
  }
});

ok("registry: volume studies give nulls without volume, never zeros", () => {
  const x = { high: W.high, low: W.low, close: W.close };
  for (const s of STUDIES.filter((e) => e.needs.volume && e.compute)) {
    const out = runStudy(s, x)!;
    for (const o of s.outputs) allNull(out[o.key], `${s.id}.${o.key}`);
  }
});

ok("catalogue: plain JSON (no functions), warm-up resolved, one entry per study", () => {
  const c = studyCatalogue();
  assert.equal(c.length, STUDIES.length);
  assert.deepEqual(JSON.parse(JSON.stringify(c)), c);
  const kstE = c.find((e) => e.id === "KST")!;
  assert.equal(kstE.warmup, 52); assert.equal(kstE.params.length, 9);
  assert.equal(c.find((e) => e.id === "PIVOT")!.warmup, null);
});

// ------------------------------------------------------------------ review fixes

ok("psar: a step above the maximum is cut to the maximum (TA-Lib), from the first bar on", () => {
  near(psar(W.high, W.low, 0.3, 0.05).sar, psar(W.high, W.low, 0.05, 0.05).sar, "psar 0.3/0.05");
  // Bar 1 of the worked case: SAR 9, EP 11 → next 9 + 0.05·(11 − 9) = 9.1 (not 9 + 0.3·2 = 9.6, inside bar 2's range).
  near(psar([10, 11, 12, 11.5, 11], [9, 9.5, 10.5, 9, 10], 0.3, 0.05).sar.slice(0, 3), [null, 9, 9.1]);
  near(studyById("PSAR")!.compute!({ high: W.high, low: W.low, close: W.close }, { step: 0.3, max: 0.05 }).sar,
       psar(W.high, W.low, 0.05, 0.05).sar, "registry");
});

ok("psar on a steady rise: af 0.02, 0.04 … capped at 0.20 from the 10th new high (Wilder's schedule)", () => {
  // H = 10 + i, L = 9 + i: every bar a new high, never a reversal, and the stop stays well under the previous low, so
  // SAR[i+1] = SAR[i] + af_i·(H_i − SAR[i]) with af_i = min(0.02·i, 0.2) from SAR[1] = L[0] = 9.
  const n = 30, h = Array.from({ length: n }, (_, i) => 10 + i), l = h.map((x) => x - 1);
  const want: Series = [null, 9];
  for (let i = 1; i < n - 1; i++) want.push((want[i] as number) + Math.min(0.02 * i, 0.2) * (h[i] - (want[i] as number)));
  const p = psar(h, l);
  near(p.sar, want, "sar");
  p.trend.slice(1).forEach((t) => assert.equal(t, 1));
  // The step reached the cap: the last increments use af 0.2 exactly.
  const i = n - 2;
  assert.ok(Math.abs(((p.sar[i + 1] as number) - (p.sar[i] as number)) / (h[i] - (p.sar[i] as number)) - 0.2) < 1e-12);
});

ok("pivots: a complete first period is a reference; a given previous period gives the first one levels", () => {
  const h = [10, 12, 11, 13, 14, 15], l = [8, 9, 9, 10, 12, 13], c = [9, 11, 10, 12, 13, 14];
  const k = [0, 0, 1, 1, 2, 2];
  // Period 0: H 12, L 8, C 11 → P 31/3.
  near(pivots(h, l, c, k, false, { firstComplete: true }).p, [null, null, 31 / 3, 31 / 3, 34 / 3, 34 / 3]);
  const g = pivots(h, l, c, k, false, { prev: { high: 9, low: 7, close: 8 } });
  near(g.p, [8, 8, 31 / 3, 31 / 3, 34 / 3, 34 / 3]);
  near(g.r1, [9, 9, 2 * 31 / 3 - 8, 2 * 31 / 3 - 8, 41 / 3, 41 / 3]);
  // A previous period with a missing value is ignored, and so is what it implied: the first period counts as cut.
  near(pivots(h, l, c, k, false, { prev: { high: 9, low: Number.NaN, close: 8 } }).p, [null, null, null, null, 34 / 3, 34 / 3]);
});

ok("pivots on intraday bars: 2 sessions from the open give levels on session 2 (the 1D / 5D chart case)", () => {
  // Two sessions of 5-minute bars: session 1 H 105, L 95, C 100 → P 100, R1 105, S1 95.
  const t0 = 1767621600, times = Array.from({ length: 12 }, (_, i) => t0 + (i < 6 ? 0 : 86400) + (i % 6) * 300);
  const session = times.map((x) => (x < t0 + 86400 ? "2026-01-05" : "2026-01-06"));
  const high = [101, 105, 102, 103, 104, 101, 100, 101, 102, 103, 104, 105];
  const low = [99, 98, 95, 97, 98, 99, 98, 99, 100, 101, 102, 103];
  const close = [100, 102, 96, 99, 103, 100, 99, 100, 101, 102, 103, 104];
  const piv = studyById("PIVOT")!;
  const keys = pivotKeys(times, session);
  assert.deepEqual(keys, session);
  const out = runStudy(piv, { high, low, close, keys, pivotStart: { firstComplete: true } })!;
  near(out.p, [...Array(6).fill(null), ...Array(6).fill(100)]);
  near(out.r1, [...Array(6).fill(null), ...Array(6).fill(105)]);
  near(out.s1, [...Array(6).fill(null), ...Array(6).fill(95)]);
  // Without saying the first session is complete it is treated as cut: nothing (the old behaviour).
  allNull(runStudy(piv, { high, low, close, keys })!.p, "cut");
  // 1D: one session, the previous day's daily bar as the reference.
  const one = runStudy(piv, { high: high.slice(6), low: low.slice(6), close: close.slice(6), keys: keys.slice(6),
                              pivotStart: { prev: { high: 105, low: 95, close: 100 } } })!;
  near(one.p, Array(6).fill(100));
});

ok("pivotPeriods: weekly bars = year of the week's Thursday, 30-minute+ bars = week, under 30 minutes = day", () => {
  assert.deepEqual(pivotPeriods(["2025-12-15", "2025-12-22", "2025-12-29", "2026-01-05"]),
                   { unit: "year", keys: ["2025", "2025", "2026", "2026"] });
  const t30 = [0, 1, 2, 3].map((i) => 1767621600 + i * 1800);  // Mon 5 Jan 2026, 14:00 UTC on
  assert.deepEqual(pivotPeriods(t30, ["2026-01-07", "2026-01-07", "2026-01-11", "2026-01-12"]),
                   { unit: "week", keys: ["2026-01-05", "2026-01-05", "2026-01-05", "2026-01-12"] });
  assert.deepEqual(pivotPeriods(t30).keys, Array(4).fill(20458));  // 1970-01-01 + 20458 days = Monday 5 Jan 2026
  assert.equal(pivotPeriods(t30.map((x, i) => x - i * 900)).unit, "day");  // 15-minute bars
  assert.deepEqual(pivotPeriods(t30, ["a", "a", "b", "b"]).keys, ["a", "a", "b", "b"]);  // a key that is not a date
  assert.deepEqual(pivotPeriods([]), { unit: "bar", keys: [] });
});

ok("legSegments: the point before a flip is hidden; one-bar legs and a just-flipped last bar are markers", () => {
  assert.deepEqual(legSegments([1, 1, -1, 1, 1]), { hide: [false, true, true, false, false], dot: [false, false, true, false, false] });
  assert.deepEqual(legSegments([1, 1, -1]), { hide: [false, true, false], dot: [false, false, true] });
  assert.deepEqual(legSegments([-1, 1, 1]), { hide: [true, false, false], dot: [true, false, false] });
  assert.deepEqual(legSegments([1]), { hide: [false], dot: [true] });
  // Every point is either on a drawn segment or a marker.
  const sides = supertrend(W.high, W.low, W.close, 3, 0.5).trend.filter((x) => x != null) as number[];
  const { hide, dot } = legSegments(sides);
  sides.forEach((_, k) => assert.ok(dot[k] || !hide[k] || (k > 0 && !hide[k - 1]), `point ${k} invisible`));
  assert.ok(dot.some(Boolean), "a tight supertrend on the walk has one-bar legs");
});

ok("cci / mfi / cmf with distinct H, L, C (typical price ≠ close), worked by hand", () => {
  // TP 11, 12, 38/3, 34/3. CCI 3 at bar 2: SMA 107/9, MAD (8 + 1 + 7)/27 = 16/27 → (7/9)/(0.015·16/27) = 87.5;
  // bar 3: SMA 12, MAD 4/9 → (−2/3)/(0.015·4/9) = −100.
  const h = [12, 13, 14, 13], l = [10, 11, 11, 10], c = [11, 12, 13, 11], v = [100, 200, 300, 400];
  near(cci(h, l, c, 3), [null, null, 87.5, -100]);
  // MFI 2: flows +12·200 = 2400, +38/3·300 = 3800, −34/3·400 = −13600/3 → 100, 100·3800/(3800 + 13600/3) = 45.6.
  near(mfi(h, l, c, v, 2), [null, null, 100, 45.6]);
  // CMF 2: multipliers 0, 0, (2 − 1)/3, (1 − 2)/3 → money flow 0, 0, 100, −400/3 → 0, 100/500, (100 − 400/3)/700.
  near(cmf(h, l, c, v, 2), [null, 0, 0.2, -1 / 21]);
  // The close alone would give other numbers: the high/low path is exercised.
  assert.notEqual(cci(c, c, c, 3)[2], 87.5);
});

/** Definition-literal references (plain loops, no code from indicators.ts) for the cross-checks below. */
const refEma = (v: number[], n: number): Series => {
  const out: Series = v.map(() => null);
  let e = v.slice(0, n).reduce((a, b) => a + b, 0) / n;
  out[n - 1] = e;
  for (let i = n; i < v.length; i++) { e = v[i] * (2 / (n + 1)) + e * (1 - 2 / (n + 1)); out[i] = e; }
  return out;
};
const refAtr = (h: number[], l: number[], c: number[], n: number): Series => {
  const tr = h.map((x, i) => (i === 0 ? x - l[i] : Math.max(x - l[i], Math.abs(x - c[i - 1]), Math.abs(l[i] - c[i - 1]))));
  const out: Series = h.map(() => null);
  let a = tr.slice(0, n).reduce((p, q) => p + q, 0) / n;
  out[n - 1] = a;
  for (let i = n; i < tr.length; i++) { a = (a * (n - 1) + tr[i]) / n; out[i] = a; }
  return out;
};
const refRsi = (c: number[], n: number): Series => {
  const out: Series = c.map(() => null);
  let g = 0, d = 0;
  for (let i = 1; i <= n; i++) { const x = c[i] - c[i - 1]; if (x > 0) g += x; else d -= x; }
  g /= n; d /= n;
  const val = () => (g + d === 0 ? 50 : d === 0 ? 100 : 100 - 100 / (1 + g / d));
  out[n] = val();
  for (let i = n + 1; i < c.length; i++) {
    const x = c[i] - c[i - 1];
    g = (g * (n - 1) + Math.max(x, 0)) / n; d = (d * (n - 1) + Math.max(-x, 0)) / n;
    out[i] = val();
  }
  return out;
};
const close = (x: Series, y: Series, tol: number, what: string) => x.forEach((a, i) => {
  const b = y[i];
  if (b == null) assert.equal(a, null, `${what}[${i}] expected null`);
  else assert.ok(a != null && Math.abs(a - b) <= tol * Math.max(1, Math.abs(b)), `${what}[${i}] ${a} != ${b}`);
});

ok("keltner / trix / stoch RSI against definition-literal EMA, Wilder ATR and Wilder RSI written here", () => {
  const H = W.high as number[], L = W.low as number[], Cl = W.close as number[];
  const e = refEma(Cl, 20), a = refAtr(H, L, Cl, 10);
  const kc = keltner(W.high, W.low, W.close, 20, 10, 2);
  close(kc.upper, e.map((m, i) => (m == null || a[i] == null ? null : m + 2 * (a[i] as number))), 1e-9, "kc.upper");
  close(kc.lower, e.map((m, i) => (m == null || a[i] == null ? null : m - 2 * (a[i] as number))), 1e-9, "kc.lower");
  // TRIX 15: EMA of EMA of EMA (each seeded with the SMA of its own first 15 values), 1-bar % change.
  const e1 = refEma(Cl, 15), s1 = e1.findIndex((x) => x != null);
  const e2 = [...Array(s1).fill(null), ...refEma(e1.slice(s1) as number[], 15)], s2 = e2.findIndex((x) => x != null);
  const e3 = [...Array(s2).fill(null), ...refEma(e2.slice(s2) as number[], 15)];
  close(trix(W.close, 15, 9).trix, e3.map((x, i) => (x == null || i === 0 || e3[i - 1] == null ? null : 100 * (x / (e3[i - 1] as number) - 1))), 1e-9, "trix");
  // Stoch RSI 14/14, k = d = 1: Chande–Kroll on the reference RSI.
  const r = refRsi(Cl, 14);
  const raw: Series = r.map((x, i) => {
    if (x == null || i < 27) return null;
    const win = r.slice(i - 13, i + 1) as number[];
    return (100 * (x - Math.min(...win))) / (Math.max(...win) - Math.min(...win));
  });
  close(stochRsi(W.close, 14, 14, 1, 1).k, raw, 1e-9, "stochRsi");
});

ok("kama: a flat window takes ER 0 (slowest constant), not TA-Lib's 1 — documented in the registry", () => {
  // 10, 12, 12, 12 (n 2): bar 2 ER 2/2 = 1 from the previous close 12 → 12; bar 3's window 12, 12, 12 (0/0) → ER 0 → 12.
  near(kama([10, 12, 12, 12], 2, 2, 30), [null, null, 12, 12]);
  // 10, 11, 13, 13, 13: KAMA at bar 2 = 11 + (4/9)·2 = 107/9 (ER 1); bar 4's window 13, 13, 13 did not move → the
  // slowest constant: 13 − (13 − K3)·(1 − (2/31)²) … with TA-Lib's ER 1 it would be K3 + (4/9)(13 − K3) instead.
  const k = kama([10, 11, 13, 13, 13], 2, 2, 30);
  const k3 = 107 / 9 + (4 / 9) * (13 - 107 / 9);  // bar 3: window 11, 13, 13 → ER 2/2 = 1 → SC (2/3)² = 4/9
  near([k[2], k[3]], [107 / 9, k3]);
  near([k[4]], [k3 + (2 / 31) ** 2 * (13 - k3)]);
  assert.match(studyById("KAMA")!.ref, /TA-Lib takes ER 1/);
});

ok("registry: CMF (histogram only) carries its zero level; every level-carrying study draws something", () => {
  const e = studyById("CMF")!;
  assert.deepEqual(e.levels, [0]);
  assert.ok(e.outputs.every((o) => o.style === "histogram"));
  for (const s of STUDIES.filter((x) => !x.builtin && x.levels?.length)) assert.ok(s.outputs.some((o) => o.style !== "none"), s.id);
});

console.log(`${count} passed`);
