// Indicator math against hand-computed values. Run: node --experimental-strip-types --no-warnings tests/indicators.test.ts
import assert from "node:assert/strict";
import {
  adx, anchorAt, asOfJoin, atr, bollinger, ema, futureTimes, ichimoku, macd, obv, rsi, sma, stdev, stochastic, trueRange, volumeProfile, vwap, wma,
  type Series,
} from "../src/functions/indicators.ts";

let n = 0;
const ok = (name: string, f: () => void) => { f(); n++; console.log("ok -", name); };
/** Compare series to 1e-9, null for null. */
const near = (got: Series, want: Series) => {
  assert.equal(got.length, want.length, `length ${got.length} != ${want.length}`);
  got.forEach((g, i) => {
    const w = want[i];
    if (w == null) assert.equal(g, null, `[${i}] expected null, got ${g}`);
    else assert.ok(g != null && Math.abs(g - w) < 1e-9, `[${i}] expected ${w}, got ${g}`);
  });
};

ok("sma 3 of 1..5", () => near(sma([1, 2, 3, 4, 5], 3), [null, null, 2, 3, 4]));
ok("sma is null while a missing value is in the window", () => near(sma([1, null, 3, 4, 5], 2), [null, null, null, 3.5, 4.5]));
ok("ema 3 seeded with the SMA, k = 0.5", () => near(ema([2, 4, 6, 8, 12], 3), [null, null, 4, 6, 9]));
ok("ema skips leading nulls (smoothing another indicator)", () => near(ema([null, null, 2, 4, 6, 8, 12], 3), [null, null, null, null, 4, 6, 9]));
ok("wma 3: weights 1,2,3", () => near(wma([1, 2, 3, 4], 3), [null, null, 14 / 6, 20 / 6]));
ok("population stdev of the classic 8 values is 2", () => near(stdev([2, 4, 4, 4, 5, 5, 7, 9], 8), [null, null, null, null, null, null, null, 2]));
ok("bollinger 8, 2σ: 5 ± 4", () => {
  const b = bollinger([2, 4, 4, 4, 5, 5, 7, 9], 8, 2);
  assert.equal(b.mid[7], 5); assert.equal(b.upper[7], 9); assert.equal(b.lower[7], 1);
  assert.equal(b.upper[6], null);
});
ok("rsi 2 (Wilder): 100, 50, 75", () => near(rsi([1, 2, 3, 2, 3], 2), [null, null, 100, 50, 75]));
ok("rsi of a flat series is 50, not 100", () => near(rsi([5, 5, 5, 5], 2), [null, null, 50, 50]));
ok("macd 2/3/2 on a straight line: constant 0.5, signal starts one bar later", () => {
  const m = macd([1, 2, 3, 4, 5, 6], 2, 3, 2);
  near(m.macd, [null, null, 0.5, 0.5, 0.5, 0.5]);
  near(m.signal, [null, null, null, 0.5, 0.5, 0.5]);
  near(m.hist, [null, null, null, 0, 0, 0]);
});
const H = [10, 11, 12], L = [8, 9, 9], Cl = [9, 10, 11];
ok("true range uses the previous close (first bar = high − low)", () => near(trueRange(H, L, Cl), [2, 2, 3]));
ok("atr 2 (Wilder): mean of the first 2 TRs, then (prev + TR)/2", () => near(atr(H, L, Cl, 2), [null, 2, 2.5]));
ok("session vwap restarts on a new day", () => {
  const p = [10, 20, 30];
  near(vwap(p, p, p, [1, 1, 2], [1, 1, 2]), [10, 15, 30]);
});
ok("rolling vwap over 2 bars (daily)", () => {
  const p = [10, 20, 30];
  near(vwap(p, p, p, [1, 1, 2], null, 2), [null, 15, 80 / 3]);
});
ok("vwap uses the typical price (h+l+c)/3", () => near(vwap([12], [6], [9], [5], [1]), [9]));
ok("vwap without volume is all null", () => {
  near(vwap([1, 2], [1, 2], [1, 2], undefined, [1, 1]), [null, null]);
  near(vwap([1, 2], [1, 2], [1, 2], [0, 0], [1, 1]), [null, null]);
});
ok("stochastic 3/2/1: raw %K 100 then 50, %D 75", () => {
  const s = stochastic([3, 4, 5, 6], [1, 2, 3, 4], [2, 4, 5, 4], 3, 2, 1);
  near(s.k, [null, null, 100, 50]);
  near(s.d, [null, null, null, 75]);
});
ok("stochastic smooths %K with an SMA", () => {
  const s = stochastic([3, 4, 5, 6], [1, 2, 3, 4], [2, 4, 5, 4], 3, 1, 2);
  near(s.k, [null, null, null, 75]);
});
ok("stochastic of a window without range is null", () => near(stochastic([5, 5, 5], [5, 5, 5], [5, 5, 5], 3, 1, 1).k, [null, null, null]));
ok("ichimoku 2/3/4: midpoints, senkou A/B and the shift", () => {
  const r = ichimoku([2, 4, 6, 8, 10], [0, 2, 4, 6, 8], [1, 3, 5, 7, 9], 2, 3, 4);
  near(r.tenkan, [null, 2, 4, 6, 8]);
  near(r.kijun, [null, null, 3, 5, 7]);
  near(r.senkouA, [null, null, 3.5, 5.5, 7.5]);
  near(r.senkouB, [null, null, null, 4, 6]);
  near(r.chikou, [1, 3, 5, 7, 9]);
  assert.equal(r.shift, 3);
});
ok("obv adds up-day volume, subtracts down-day volume, unchanged on a flat close", () =>
  near(obv([10, 11, 10, 10, 12], [5, 2, 3, 4, 1]), [0, 2, -1, -1, 0]));
ok("obv without volume is all null", () => near(obv([1, 2, 3], undefined), [null, null, null]));
ok("adx 2 (Wilder): +DI, −DI and ADX by hand", () => {
  const r = adx([10, 12, 13, 12, 15], [8, 9, 11, 10, 12], [9, 11, 12, 11, 14], 2);
  near(r.plus, [null, null, 60, 100 / 3, 60]);
  near(r.minus, [null, null, 0, 200 / 9, 8]);
  near(r.adx, [null, null, null, 60, (60 + 100 * 52 / 68) / 2]);
});
ok("volume profile: volume spread over each bar's range, up/down split, POC and value area", () => {
  const p = volumeProfile([{ open: 10, high: 12, low: 10, close: 11, volume: 100 }, { open: 11, high: 11, low: 10, close: 10, volume: 50 }], 2)!;
  assert.equal(p.bins.length, 2);
  assert.deepEqual(p.bins.map((b) => [b.lo, b.hi, b.vol, b.upVol]), [[10, 11, 100, 50], [11, 12, 50, 50]]);
  assert.equal(p.poc, 0);
  assert.equal(p.total, 150);
  assert.deepEqual([p.vaLo, p.vaHi], [0, 1]);  // 100/150 < 70% → takes the next row
});
ok("volume profile value area stops at 70%", () => {
  const bars = [10, 11, 12, 13, 14].map((c, i) => ({ open: c, high: c, low: c, close: c, volume: [5, 10, 70, 10, 5][i] }));
  const p = volumeProfile(bars, 5)!;
  assert.equal(p.poc, 2);
  assert.deepEqual([p.vaLo, p.vaHi], [2, 2]);  // 70 of 100 already
});
ok("volume profile without volume is null", () => assert.equal(volumeProfile([{ close: 1 }, { close: 2, volume: 0 }]), null));
ok("volume profile without an open splits up/down by the previous close (not open = close)", () => {
  // 10 → 11 is up, 11 → 10.5 is down: only the first bar's volume is buying.
  const p = volumeProfile([{ open: null, close: 10, volume: 100 }, { open: null, close: 11, volume: 40 }, { open: null, close: 10.5, volume: 60 }], 1)!;
  assert.equal(p.bins[0].vol, 200);
  assert.equal(p.bins[0].upVol, 140);   // first bar (no previous) + the up bar; the down bar's 60 is selling
});
ok("vwap resets when the session key (exchange trading day) changes", () => {
  const v = vwap([2, 4, 6], [2, 4, 6], [2, 4, 6], [1, 1, 1], ["2026-10-29", "2026-10-29", "2026-10-30"]);
  near(v, [2, 3, 6]);
});
ok("indicators warmed up on the history before the window read the same on every window", () => {
  // The chart passes warm + shown bars and draws the tail: MA3 / EMA3 at the window's first bar exist and match the
  // full-history value, which a window-only computation (seeded at the window start) does not.
  const hist = [1, 5, 2, 8, 3, 9, 4, 10, 6, 7];
  const warm = hist.slice(0, 6), shown = hist.slice(6);
  near(sma([...warm, ...shown], 3).slice(warm.length), sma(hist, 3).slice(6));
  assert.equal(sma(shown, 3)[0], null);
  const full = ema(hist, 3).slice(6), cut = ema([...warm, ...shown], 3).slice(warm.length);
  near(cut, full);
  assert.notEqual(ema(shown, 3)[2], full[2]);
});
ok("as-of join puts a comparison on the main bars' times (extra dates dropped, gaps carried)", () => {
  // Main B3 days; the comparison has a day B3 lacks (01-03) and misses 01-05: 1 value per main bar, none before its start.
  const main = ["2026-01-01", "2026-01-02", "2026-01-05", "2026-01-06"];
  const cmp = [{ time: "2026-01-02", value: 10 }, { time: "2026-01-03", value: 11 }, { time: "2026-01-06", value: 12 }];
  near(asOfJoin(main, cmp), [null, 10, 11, 12]);
  near(asOfJoin([100, 200, 300], [{ time: 50, value: 1 }, { time: 250, value: 2 }]), [1, 1, 2]);
});
ok("rebase anchor: last point at or before the start, else the first one", () => {
  const pts = [{ time: 10 }, { time: 20 }, { time: 30 }];
  assert.equal(anchorAt(pts, 25)?.time, 20);
  assert.equal(anchorAt(pts, 5)?.time, 10);
  assert.equal(anchorAt([], 5), undefined);
});

ok("future times: intraday steps by the bar size, daily skips weekends, monthly steps a month", () => {
  assert.deepEqual(futureTimes([0, 300, 600, 900], 2), [1200, 1500]);
  assert.deepEqual(futureTimes(["2026-10-29", "2026-10-30"], 2), ["2026-11-02", "2026-11-03"]);  // Fri → Mon, Tue
  assert.deepEqual(futureTimes(["2026-09-01", "2026-10-01"], 2), ["2026-11-01", "2026-12-01"]);
  assert.deepEqual(futureTimes(["2026-10-19", "2026-10-26"], 1), ["2026-11-02"]);
});

console.log(`${n} passed`);
