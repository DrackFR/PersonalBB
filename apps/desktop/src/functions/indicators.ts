// Technical indicators: pure math on arrays (no DOM, no chart library), so they run under Node in the unit tests.
// Every output is aligned to its input (same length, index i = bar i) with null during the warm-up and wherever an
// input is missing. Smoothing follows the usual desk definitions: Wilder for RSI/ATR/ADX, population σ for Bollinger.

export type Num = number | null;
export type Series = Num[];

const isNum = (x: Num | undefined): x is number => x != null && Number.isFinite(x);

/** Simple moving average; null while the window is short or holds a missing value. */
export function sma(v: Series, n: number): Series {
  let sum = 0, gaps = 0;
  return v.map((x, i) => {
    if (isNum(x)) sum += x; else gaps++;
    if (i >= n) { const o = v[i - n]; if (isNum(o)) sum -= o; else gaps--; }
    return i >= n - 1 && gaps === 0 ? sum / n : null;
  });
}

/** Exponential moving average (k = 2/(n+1)), seeded with the SMA of the first n values; leading nulls are skipped
 *  (so it can smooth another indicator's output), a later null gives null and leaves the state as it was. */
export function ema(v: Series, n: number): Series {
  const k = 2 / (n + 1);
  let prev: number | null = null, seen = 0, seed = 0;
  return v.map((x) => {
    if (!isNum(x)) return null;
    if (prev === null) {
      seed += x;
      if (++seen < n) return null;
      prev = seed / n;
    } else prev = x * k + prev * (1 - k);
    return prev;
  });
}

/** Wilder's running average (α = 1/n), seeded with the SMA of the first n values; leading nulls are skipped. */
function wilder(v: Series, n: number): Series {
  let prev: number | null = null, seen = 0, seed = 0;
  return v.map((x) => {
    if (!isNum(x)) return null;
    if (prev === null) {
      seed += x;
      if (++seen < n) return null;
      prev = seed / n;
    } else prev = (prev * (n - 1) + x) / n;
    return prev;
  });
}

/** Linearly weighted moving average (weights 1..n, newest heaviest). */
export function wma(v: Series, n: number): Series {
  const den = (n * (n + 1)) / 2;
  return v.map((_, i) => {
    if (i < n - 1) return null;
    let s = 0;
    for (let j = 0; j < n; j++) {
      const x = v[i - n + 1 + j];
      if (!isNum(x)) return null;
      s += x * (j + 1);
    }
    return s / den;
  });
}

/** Rolling population standard deviation over n values (the Bollinger convention). */
export function stdev(v: Series, n: number): Series {
  const m = sma(v, n);
  return v.map((_, i) => {
    const mu = m[i];
    if (mu == null) return null;
    let s = 0;
    for (let j = i - n + 1; j <= i; j++) s += ((v[j] as number) - mu) ** 2;
    return Math.sqrt(s / n);
  });
}

/** Bollinger bands: SMA(n) ± k·σ(n). */
export function bollinger(v: Series, n = 20, k = 2): { mid: Series; upper: Series; lower: Series } {
  const mid = sma(v, n), sd = stdev(v, n);
  return {
    mid,
    upper: mid.map((m, i) => (m == null ? null : m + k * (sd[i] as number))),
    lower: mid.map((m, i) => (m == null ? null : m - k * (sd[i] as number))),
  };
}

/** Wilder's RSI: average gain/loss seeded with the mean of the first n changes, first value at index n. */
export function rsi(v: Series, n = 14): Series {
  const up: Series = v.map((x, i) => (i === 0 || !isNum(x) || !isNum(v[i - 1]) ? null : Math.max(x - (v[i - 1] as number), 0)));
  const dn: Series = v.map((x, i) => (i === 0 || !isNum(x) || !isNum(v[i - 1]) ? null : Math.max((v[i - 1] as number) - x, 0)));
  const g = wilder(up, n), l = wilder(dn, n);
  return g.map((a, i) => {
    const b = l[i];
    if (a == null || b == null) return null;
    if (b === 0) return a === 0 ? 50 : 100;  // flat window: neither side has moved
    return 100 - 100 / (1 + a / b);
  });
}

/** MACD: EMA(fast) − EMA(slow); signal = EMA(sig) of the MACD line; histogram = MACD − signal. */
export function macd(v: Series, fast = 12, slow = 26, sig = 9): { macd: Series; signal: Series; hist: Series } {
  const f = ema(v, fast), s = ema(v, slow);
  const line = f.map((a, i) => (a == null || s[i] == null ? null : a - (s[i] as number)));
  const signal = ema(line, sig);
  return { macd: line, signal, hist: line.map((m, i) => (m == null || signal[i] == null ? null : m - (signal[i] as number))) };
}

/** True range: the first bar has no previous close, so it is high − low. */
export function trueRange(high: Series, low: Series, close: Series): Series {
  return close.map((_, i) => {
    const h = high[i], l = low[i];
    if (!isNum(h) || !isNum(l)) return null;
    const pc = i > 0 ? close[i - 1] : null;
    return isNum(pc) ? Math.max(h - l, Math.abs(h - pc), Math.abs(l - pc)) : h - l;
  });
}

/** Average true range (Wilder): first value at index n−1 = mean of the first n true ranges. */
export function atr(high: Series, low: Series, close: Series, n = 14): Series {
  return wilder(trueRange(high, low, close), n);
}

/** VWAP of the typical price (h+l+c)/3. With `session` keys (one per bar, e.g. the trading day) it is the session
 *  VWAP, restarting whenever the key changes; without them, a rolling n-bar VWAP (daily bars). Null where there is
 *  no volume to weigh by (a series without volume gives all nulls). */
export function vwap(high: Series, low: Series, close: Series, volume: Series | undefined,
                     session: (string | number)[] | null = null, n = 20): Series {
  if (!volume || !volume.some((x) => isNum(x) && x > 0)) return close.map(() => null);
  const tp = close.map((c, i) => (isNum(c) && isNum(high[i]) && isNum(low[i]) ? ((high[i] as number) + (low[i] as number) + c) / 3 : null));
  const pv = tp.map((p, i) => (p == null || !isNum(volume[i]) ? 0 : p * (volume[i] as number)));
  const vv = tp.map((p, i) => (p == null || !isNum(volume[i]) ? 0 : (volume[i] as number)));
  if (session) {
    let sp = 0, sv = 0;
    return close.map((_, i) => {
      if (i > 0 && session[i] !== session[i - 1]) { sp = 0; sv = 0; }
      sp += pv[i]; sv += vv[i];
      return sv > 0 ? sp / sv : null;
    });
  }
  let sp = 0, sv = 0;
  return close.map((_, i) => {
    sp += pv[i]; sv += vv[i];
    if (i >= n) { sp -= pv[i - n]; sv -= vv[i - n]; }
    return i >= n - 1 && sv > 0 ? sp / sv : null;
  });
}

const highest = (v: Series, i: number, n: number) => {
  let m = -Infinity;
  for (let j = i - n + 1; j <= i; j++) { const x = v[j]; if (!isNum(x)) return null; if (x > m) m = x; }
  return m;
};
const lowest = (v: Series, i: number, n: number) => {
  let m = Infinity;
  for (let j = i - n + 1; j <= i; j++) { const x = v[j]; if (!isNum(x)) return null; if (x < m) m = x; }
  return m;
};

/** Slow stochastic: raw %K = 100·(C − LL_k)/(HH_k − LL_k), %K = SMA(raw, smooth), %D = SMA(%K, d). A window with
 *  no range (HH = LL) has no defined %K and gives null. */
export function stochastic(high: Series, low: Series, close: Series, k = 14, d = 3, smooth = 3): { k: Series; d: Series } {
  const raw: Series = close.map((c, i) => {
    if (i < k - 1 || !isNum(c)) return null;
    const hh = highest(high, i, k), ll = lowest(low, i, k);
    if (hh == null || ll == null || hh === ll) return null;
    return (100 * (c - ll)) / (hh - ll);
  });
  const kk = smooth > 1 ? smaSkip(raw, smooth) : raw;
  return { k: kk, d: smaSkip(kk, d) };
}

/** SMA that starts after the leading nulls of an indicator (positions keep their index). */
function smaSkip(v: Series, n: number): Series {
  const s = v.findIndex(isNum);
  if (s < 0) return v.map(() => null);
  return [...v.slice(0, s).map(() => null), ...sma(v.slice(s), n)];
}

/** Ichimoku: tenkan = mid of the 9-bar range, kijun = mid of 26, senkou A = (tenkan+kijun)/2, senkou B = mid of 52.
 *  senkouA/senkouB are indexed by the bar they are computed on and are drawn `shift` bars AHEAD (index i → i+shift,
 *  so the last `shift` points fall in the future); chikou is the close drawn `shift` bars BEHIND (index i → i−shift). */
export function ichimoku(high: Series, low: Series, close: Series, tenkanN = 9, kijunN = 26, senkouN = 52):
  { tenkan: Series; kijun: Series; senkouA: Series; senkouB: Series; chikou: Series; shift: number } {
  const mid = (n: number): Series => close.map((_, i) => {
    if (i < n - 1) return null;
    const h = highest(high, i, n), l = lowest(low, i, n);
    return h == null || l == null ? null : (h + l) / 2;
  });
  const tenkan = mid(tenkanN), kijun = mid(kijunN);
  return {
    tenkan, kijun,
    senkouA: tenkan.map((a, i) => (a == null || kijun[i] == null ? null : (a + (kijun[i] as number)) / 2)),
    senkouB: mid(senkouN),
    chikou: close.map((c) => (isNum(c) ? c : null)),
    shift: kijunN,
  };
}

/** On-balance volume: cumulative volume signed by the close's direction, 0 on the first bar. Nulls without volume. */
export function obv(close: Series, volume: Series | undefined): Series {
  if (!volume || !volume.some((x) => isNum(x) && x > 0)) return close.map(() => null);
  let acc = 0;
  return close.map((c, i) => {
    if (i === 0) return 0;
    const p = close[i - 1], vol = volume[i];
    if (isNum(c) && isNum(p) && isNum(vol)) acc += c > p ? vol : c < p ? -vol : 0;
    return acc;
  });
}

/** ADX with +DI/−DI (Wilder): +DM/−DM/TR from bar 1, Wilder sums over n (first DI at index n), DX = 100·|+DI − −DI| /
 *  (+DI + −DI), ADX = Wilder average of DX (first value at index 2n−1 = mean of the first n DX). */
export function adx(high: Series, low: Series, close: Series, n = 14): { plus: Series; minus: Series; adx: Series } {
  const len = close.length;
  const plus: Series = Array(len).fill(null), minus: Series = Array(len).fill(null), dx: Series = Array(len).fill(null);
  let sTr = 0, sP = 0, sM = 0;
  for (let i = 1; i < len; i++) {
    const h = high[i], l = low[i], ph = high[i - 1], pl = low[i - 1], pc = close[i - 1];
    // A gap breaks the running sums: no partial answer.
    if (!isNum(h) || !isNum(l) || !isNum(ph) || !isNum(pl) || !isNum(pc)) {
      const none = (): Series => Array(len).fill(null);
      return { plus: none(), minus: none(), adx: none() };
    }
    const upMove = h - ph, dnMove = pl - l;
    const pdm = upMove > dnMove && upMove > 0 ? upMove : 0;
    const mdm = dnMove > upMove && dnMove > 0 ? dnMove : 0;
    const tr = Math.max(h - l, Math.abs(h - pc), Math.abs(l - pc));
    if (i <= n) { sTr += tr; sP += pdm; sM += mdm; if (i < n) continue; }
    else { sTr = sTr - sTr / n + tr; sP = sP - sP / n + pdm; sM = sM - sM / n + mdm; }
    const p = sTr > 0 ? (100 * sP) / sTr : 0, m = sTr > 0 ? (100 * sM) / sTr : 0;
    plus[i] = p; minus[i] = m;
    dx[i] = p + m > 0 ? (100 * Math.abs(p - m)) / (p + m) : 0;
  }
  return { plus, minus, adx: wilder(dx, n) };
}

export type OHLCV = { open?: number | null; high?: number | null; low?: number | null; close: number; volume?: number | null };
export type ProfileBin = { lo: number; hi: number; vol: number; upVol: number };
export type VolumeProfile = { bins: ProfileBin[]; poc: number; vaLo: number; vaHi: number; total: number };

/** Volume at price over `bars`: the price range is cut into `bins` equal rows and each bar's volume is spread evenly
 *  over its high–low range (a bar with no range puts it all on its close). upVol is the part from up bars (close ≥
 *  open; without an open, close ≥ previous close). poc = index of the busiest row; vaLo..vaHi = value area, grown
 *  from the POC one row at a time toward the busier neighbour until it holds ≥ 70% of the volume. Null without volume. */
export function volumeProfile(bars: OHLCV[], bins = 24, valueArea = 0.7): VolumeProfile | null {
  const ok = bars.filter((b) => isNum(b.close) && isNum(b.volume) && (b.volume as number) > 0);
  if (!ok.length || bins < 1) return null;
  const hiOf = (b: OHLCV) => (isNum(b.high) ? b.high : b.close), loOf = (b: OHLCV) => (isNum(b.low) ? b.low : b.close);
  let lo = Infinity, hi = -Infinity;
  for (const b of ok) { lo = Math.min(lo, loOf(b)); hi = Math.max(hi, hiOf(b)); }
  if (hi === lo) { hi = lo + Math.abs(lo || 1) * 1e-6; }  // one price only: a single thin row still has a height
  const step = (hi - lo) / bins;
  const out: ProfileBin[] = Array.from({ length: bins }, (_, i) => ({ lo: lo + i * step, hi: i === bins - 1 ? hi : lo + (i + 1) * step, vol: 0, upVol: 0 }));
  const binOf = (p: number) => Math.min(bins - 1, Math.max(0, Math.floor((p - lo) / step)));
  let prevClose: number | null = null;
  for (const b of bars) {
    const vol = b.volume;
    const up = isNum(b.open) ? b.close >= b.open : prevClose == null || b.close >= prevClose;
    if (isNum(b.close)) prevClose = b.close;
    if (!isNum(vol) || vol <= 0 || !isNum(b.close)) continue;
    const bl = loOf(b), bh = hiOf(b);
    if (bh <= bl) {
      const r = out[binOf(b.close)];
      r.vol += vol; if (up) r.upVol += vol;
      continue;
    }
    for (let i = binOf(bl); i <= binOf(bh); i++) {
      const r = out[i];
      const part = (vol * (Math.min(bh, r.hi) - Math.max(bl, r.lo))) / (bh - bl);
      if (part <= 0) continue;
      r.vol += part; if (up) r.upVol += part;
    }
  }
  const total = out.reduce((s, r) => s + r.vol, 0);
  let poc = 0;
  out.forEach((r, i) => { if (r.vol > out[poc].vol) poc = i; });
  let a = poc, z = poc, acc = out[poc].vol;
  while (acc < valueArea * total && (a > 0 || z < bins - 1)) {
    const below = a > 0 ? out[a - 1].vol : -1, above = z < bins - 1 ? out[z + 1].vol : -1;
    if (above >= below) acc += out[++z].vol; else acc += out[--a].vol;
  }
  return { bins: out, poc, vaLo: a, vaHi: z, total };
}

/** As-of join: for each of `times` (ascending), the value of the last point at or before it (points ascending by
 *  time); null before the first point. Puts a comparison series sampled on its own calendar (another exchange's
 *  holidays, month-end IPCA, a 24 h market's bars) onto the main series' bars, so the chart's time scale holds the
 *  main bars only and a logical index stays a main-bar index. */
export function asOfJoin<T extends string | number>(times: T[], pts: { time: T; value: number }[]): Series {
  let j = -1;
  return times.map((tm) => {
    while (j + 1 < pts.length && pts[j + 1].time <= tm) j++;
    return j >= 0 ? pts[j].value : null;
  });
}

/** Base of a rebased comparison starting at `t0`: the last point at or before t0, else the first one after it. */
export function anchorAt<T extends string | number, P extends { time: T }>(pts: P[], t0: T): P | undefined {
  let a: P | undefined;
  for (const p of pts) { if (p.time <= t0) a = p; else break; }
  return a ?? pts[0];
}

/** `n` bar times after the last one, for the Ichimoku cloud that is drawn ahead: intraday seconds step by the bar size

 *  (the smallest recent gap); daily dates skip weekends; weekly / monthly dates step by a week / a month. These are
 *  only x positions for the projected cloud, not prices. */
export function futureTimes(times: (string | number)[], n: number): (string | number)[] {
  if (!times.length || n <= 0) return [];
  const last = times[times.length - 1];
  if (typeof last === "number") {
    const recent = times.slice(-30) as number[];
    let step = Infinity;
    for (let i = 1; i < recent.length; i++) { const d = recent[i] - recent[i - 1]; if (d > 0 && d < step) step = d; }
    if (!Number.isFinite(step)) step = 60;
    return Array.from({ length: n }, (_, i) => last + step * (i + 1));
  }
  if (typeof last !== "string") return [];
  const day = (s: string) => Date.parse(`${s}T00:00:00Z`);
  const prev = times.length > 1 ? String(times[times.length - 2]) : null;
  const gap = prev ? (day(last) - day(prev)) / 86_400_000 : 1;
  if (Number.isNaN(day(last))) return [];
  const d = new Date(day(last));
  const out: string[] = [];
  while (out.length < n) {
    if (gap >= 25) d.setUTCMonth(d.getUTCMonth() + 1);
    else if (gap >= 6) d.setUTCDate(d.getUTCDate() + 7);
    else { do d.setUTCDate(d.getUTCDate() + 1); while (d.getUTCDay() === 0 || d.getUTCDay() === 6); }
    out.push(d.toISOString().slice(0, 10));
  }
  return out;
}

// ------------------------------------------------------------------ study library (OB-3.1)
// One function per study of the CHART registry (studyregistry.ts), each from its original definition (cited per
// function). Same conventions as above, plus: a zero denominator (no range, no volume, no volatility) gives null, never
// 0, and a series without any positive volume gives all nulls for the volume studies (MFI, CMF, A/D, Chaikin osc.).
// techind.py ports every one of them step by step (decision D3): change both and regenerate the golden fixture.

export type Bands = { upper: Series; mid: Series; lower: Series };
type Keys = (string | number)[] | null;

const hasVolume = (volume: Series | undefined): volume is Series => !!volume && volume.some((x) => isNum(x) && x > 0);
const nulls = (len: number): Series => Array(len).fill(null);

/** Typical price (h + l + c) / 3; null where any of the three is missing. */
export function typicalPrice(high: Series, low: Series, close: Series): Series {
  return close.map((c, i) => {
    const h = high[i], l = low[i];
    return isNum(c) && isNum(h) && isNum(l) ? (h + l + c) / 3 : null;
  });
}

/** Keltner channels in the StockCharts / Raschke form: mid = EMA(close, n), bands = mid ± k·ATR(atrN) (Wilder ATR).
 *  Chester Keltner's 1960 original (10-day SMA of the typical price ± the 10-day average high − low) is not this one. */
export function keltner(high: Series, low: Series, close: Series, n = 20, atrN = 10, k = 2): Bands {
  const mid = ema(close, n), a = atr(high, low, close, atrN);
  const band = (sgn: number): Series => mid.map((m, i) => {
    const x = a[i];
    return m == null || x == null ? null : m + sgn * k * x;
  });
  return { upper: band(1), mid, lower: band(-1) };
}

/** Donchian channel: highest high and lowest low of the n bars ending at i (bar i included), mid = their average. */
export function donchian(high: Series, low: Series, n = 20): Bands {
  const upper: Series = high.map((_, i) => (i < n - 1 ? null : highest(high, i, n)));
  const lower: Series = low.map((_, i) => (i < n - 1 ? null : lowest(low, i, n)));
  return { upper, mid: upper.map((u, i) => { const l = lower[i]; return u == null || l == null ? null : (u + l) / 2; }), lower };
}

/** Moving-average envelope (Bloomberg MAE): the n-bar simple average of the close and that average ± pct %. */
export function envelope(close: Series, n = 20, pct = 2.5): Bands {
  const mid = sma(close, n), f = pct / 100;
  return { upper: mid.map((m) => (m == null ? null : m * (1 + f))), mid, lower: mid.map((m) => (m == null ? null : m * (1 - f))) };
}

/** Supertrend (Olivier Seban; the common TradingView form): bands (h + l)/2 ± mult·ATR(n) (Wilder), the upper band
 *  only falls and the lower only rises while the previous close stays inside them; the trend turns up when the close
 *  crosses above the upper band and down when it crosses below the lower one; the first bar counts as a down trend.
 *  line = the active band, up / down = the line on up / down bars only (null on the others), trend = +1 / −1. A bar
 *  with a missing input is null and the state carries over to the next complete bar. */
export function supertrend(high: Series, low: Series, close: Series, n = 10, mult = 3):
  { line: Series; up: Series; down: Series; trend: Series } {
  const a = atr(high, low, close, n);
  const len = close.length;
  const line = nulls(len), up = nulls(len), down = nulls(len), trend = nulls(len);
  let fu = 0, fl = 0, pc = 0, dir = 0;  // dir 0: not started; 1 up; −1 down
  for (let i = 0; i < len; i++) {
    const h = high[i], l = low[i], c = close[i], x = a[i];
    if (!isNum(h) || !isNum(l) || !isNum(c) || x == null) continue;
    const hl2 = (h + l) / 2;
    const bu = hl2 + mult * x, bl = hl2 - mult * x;
    if (dir === 0) { fu = bu; fl = bl; dir = -1; }
    else {
      fu = bu < fu || pc > fu ? bu : fu;
      fl = bl > fl || pc < fl ? bl : fl;
      dir = dir === -1 ? (c > fu ? 1 : -1) : (c < fl ? -1 : 1);
    }
    pc = c;
    const v = dir === 1 ? fl : fu;
    line[i] = v; trend[i] = dir;
    if (dir === 1) up[i] = v; else down[i] = v;
  }
  return { line, up, down, trend };
}

/** Parabolic SAR (Wilder 1978) with TA-Lib's start: on the first bar with a previous one the trend is short when that
 *  bar's −DM is positive and beats its +DM, else long; the SAR starts at the previous bar's low (long) / high (short) and
 *  the extreme point at this bar's high / low. Each bar: a low at or below the SAR (long) or a high at or above it
 *  (short) reverses — the SAR becomes the old extreme point, kept outside this and the previous bar's range, and the
 *  acceleration resets to `step`; otherwise a new extreme adds `step` to the acceleration (up to `max`). The next SAR
 *  = SAR + af·(EP − SAR), never inside this or the previous bar's range. sar[i] is the stop for bar i, trend[i] = +1
 *  long / −1 short after bar i. A missing bar restarts the indicator. A step above the maximum is cut to the maximum
 *  (TA-Lib's SAR: both the starting acceleration and the increment). */
export function psar(high: Series, low: Series, step = 0.02, max = 0.2): { sar: Series; trend: Series } {
  const len = high.length;
  const sar = nulls(len), trend = nulls(len);
  const st = Math.min(step, max);
  let isLong = true, live = false, s = 0, ep = 0, af = st, nh = 0, nl = 0;
  for (let i = 0; i < len; i++) {
    const h = high[i], l = low[i];
    if (!isNum(h) || !isNum(l)) { live = false; continue; }
    if (!live) {
      const ph = i > 0 ? high[i - 1] : null, pl = i > 0 ? low[i - 1] : null;
      if (!isNum(ph) || !isNum(pl)) continue;
      const upMove = h - ph, dnMove = pl - l;
      isLong = !(dnMove > 0 && dnMove > upMove);
      if (isLong) { ep = h; s = pl; } else { ep = l; s = ph; }
      af = st; live = true; nh = h; nl = l;
    }
    const pl = nl, ph = nh;
    nl = l; nh = h;
    if (isLong) {
      if (nl <= s) {
        isLong = false; s = ep;
        if (s < ph) s = ph;
        if (s < nh) s = nh;
        sar[i] = s;
        af = st; ep = nl;
        s = s + af * (ep - s);
        if (s < ph) s = ph;
        if (s < nh) s = nh;
      } else {
        sar[i] = s;
        if (nh > ep) { ep = nh; af += st; if (af > max) af = max; }
        s = s + af * (ep - s);
        if (s > pl) s = pl;
        if (s > nl) s = nl;
      }
    } else if (nh >= s) {
      isLong = true; s = ep;
      if (s > pl) s = pl;
      if (s > nl) s = nl;
      sar[i] = s;
      af = st; ep = nh;
      s = s + af * (ep - s);
      if (s > pl) s = pl;
      if (s > nl) s = nl;
    } else {
      sar[i] = s;
      if (nl < ep) { ep = nl; af += st; if (af > max) af = max; }
      s = s + af * (ep - s);
      if (s < ph) s = ph;
      if (s < nh) s = nh;
    }
    trend[i] = isLong ? 1 : -1;
  }
  return { sar, trend };
}

/** Commodity Channel Index (Lambert 1980): (TP − SMA(TP, n)) / (c · mean absolute deviation of TP from that SMA),
 *  c = 0.015. A window without deviation (all typical prices equal, to 1e-12 relative) gives null. */
export function cci(high: Series, low: Series, close: Series, n = 20, c = 0.015): Series {
  const tp = typicalPrice(high, low, close), m = sma(tp, n);
  return tp.map((x, i) => {
    const mu = m[i];
    if (mu == null || x == null) return null;
    let d = 0;
    for (let j = i - n + 1; j <= i; j++) d += Math.abs((tp[j] as number) - mu);
    d = d / n;
    return d <= 1e-12 * Math.max(1, Math.abs(mu)) ? null : (x - mu) / (c * d);
  });
}

/** Williams %R: −100 · (HH − C) / (HH − LL) over n bars (0 at the top of the range, −100 at the bottom); null when the
 *  window has no range. */
export function williamsR(high: Series, low: Series, close: Series, n = 14): Series {
  return close.map((c, i) => {
    if (i < n - 1 || !isNum(c)) return null;
    const hh = highest(high, i, n), ll = lowest(low, i, n);
    if (hh == null || ll == null || hh === ll) return null;
    return (-100 * (hh - c)) / (hh - ll);
  });
}

/** Money Flow Index (Quong & Soudack 1989): raw money flow = TP · volume, positive when TP rose from the previous bar,
 *  negative when it fell (unchanged: neither); MFI = 100 · positive / (positive + negative) over n bars (the same as
 *  100 − 100/(1 + money ratio)). First value at index n. Null where volume is missing and when no money flowed. */
export function mfi(high: Series, low: Series, close: Series, volume: Series | undefined, n = 14): Series {
  if (!hasVolume(volume)) return nulls(close.length);
  const tp = typicalPrice(high, low, close);
  const flow = (sgn: number): Series => tp.map((x, i) => {
    const p = i > 0 ? tp[i - 1] : null, v = volume[i];
    if (x == null || p == null || !isNum(v)) return null;
    return (sgn > 0 ? x > p : x < p) ? x * v : 0;
  });
  const pos = flow(1), neg = flow(-1);
  return close.map((_, i) => {
    if (i < n) return null;
    let p = 0, q = 0;
    for (let j = i - n + 1; j <= i; j++) {
      const a = pos[j], b = neg[j];
      if (a == null || b == null) return null;
      p += a; q += b;
    }
    return p + q === 0 ? null : (100 * p) / (p + q);
  });
}

/** Chaikin money flow volume of each bar: ((C − L) − (H − C)) / (H − L) · volume; a bar without range has multiplier
 *  0 (its volume still counts in CMF's denominator). Null where an input or the volume is missing. */
function moneyFlowVolume(high: Series, low: Series, close: Series, volume: Series): Series {
  return close.map((c, i) => {
    const h = high[i], l = low[i], v = volume[i];
    if (!isNum(c) || !isNum(h) || !isNum(l) || !isNum(v)) return null;
    const r = h - l;
    return (r === 0 ? 0 : ((c - l) - (h - c)) / r) * v;
  });
}

/** Chaikin Money Flow: sum of money flow volume / sum of volume over n bars. */
export function cmf(high: Series, low: Series, close: Series, volume: Series | undefined, n = 20): Series {
  if (!hasVolume(volume)) return nulls(close.length);
  const mf = moneyFlowVolume(high, low, close, volume);
  return close.map((_, i) => {
    if (i < n - 1) return null;
    let f = 0, vs = 0;
    for (let j = i - n + 1; j <= i; j++) {
      const x = mf[j], v = volume[j];
      if (x == null || !isNum(v)) return null;
      f += x; vs += v;
    }
    return vs === 0 ? null : f / vs;
  });
}

/** Accumulation/distribution line (Chaikin): running sum of the money flow volume from the first bar. A missing bar
 *  is null and adds nothing. */
export function accDist(high: Series, low: Series, close: Series, volume: Series | undefined): Series {
  if (!hasVolume(volume)) return nulls(close.length);
  let acc = 0;
  return moneyFlowVolume(high, low, close, volume).map((x) => {
    if (x == null) return null;
    acc += x;
    return acc;
  });
}

/** Chaikin oscillator: EMA(fast) − EMA(slow) of the A/D line (3 / 10). */
export function chaikinOsc(high: Series, low: Series, close: Series, volume: Series | undefined, fast = 3, slow = 10): Series {
  const ad = accDist(high, low, close, volume);
  const f = ema(ad, fast), s = ema(ad, slow);
  return f.map((a, i) => { const b = s[i]; return a == null || b == null ? null : a - b; });
}

/** Aroon (Chande 1995) over n periods (a window of n + 1 bars, so the values run 0..100): up = 100·(n − bars since the
 *  highest high)/n, down = the same with the lowest low (ties: the most recent bar), osc = up − down. */
export function aroon(high: Series, low: Series, n = 25): { up: Series; down: Series; osc: Series } {
  const len = high.length;
  const up = nulls(len), down = nulls(len), osc = nulls(len);
  for (let i = n; i < len; i++) {
    let hi = -Infinity, lo = Infinity, hiAt = -1, loAt = -1, ok = true;
    for (let j = i - n; j <= i; j++) {
      const h = high[j], l = low[j];
      if (!isNum(h) || !isNum(l)) { ok = false; break; }
      if (h >= hi) { hi = h; hiAt = j; }
      if (l <= lo) { lo = l; loAt = j; }
    }
    if (!ok) continue;
    const u = (100 * (n - (i - hiAt))) / n, d = (100 * (n - (i - loAt))) / n;
    up[i] = u; down[i] = d; osc[i] = u - d;
  }
  return { up, down, osc };
}

/** Vortex indicator (Botes & Siepman 2010): VM+ = |H − previous L|, VM− = |L − previous H|, VI± = ΣVM± / ΣTR over n
 *  bars (TR with the previous close). First value at index n; null when the window has no true range. */
export function vortex(high: Series, low: Series, close: Series, n = 14): { plus: Series; minus: Series } {
  const len = close.length;
  const vp = nulls(len), vm = nulls(len), tr = nulls(len);
  for (let i = 1; i < len; i++) {
    const h = high[i], l = low[i], ph = high[i - 1], pl = low[i - 1], pc = close[i - 1];
    if (!isNum(h) || !isNum(l) || !isNum(ph) || !isNum(pl) || !isNum(pc)) continue;
    vp[i] = Math.abs(h - pl); vm[i] = Math.abs(l - ph);
    tr[i] = Math.max(h - l, Math.abs(h - pc), Math.abs(l - pc));
  }
  const plus = nulls(len), minus = nulls(len);
  for (let i = n; i < len; i++) {
    let sp = 0, sm = 0, st = 0, ok = true;
    for (let j = i - n + 1; j <= i; j++) {
      const a = vp[j], b = vm[j], c = tr[j];
      if (a == null || b == null || c == null) { ok = false; break; }
      sp += a; sm += b; st += c;
    }
    if (!ok || st === 0) continue;
    plus[i] = sp / st; minus[i] = sm / st;
  }
  return { plus, minus };
}

/** Rate of change in %: 100 · (x − x[n bars ago]) / x[n bars ago]; null when the old value is 0 or missing. */
export function roc(v: Series, n = 12): Series {
  return v.map((x, i) => {
    if (i < n) return null;
    const p = v[i - n];
    return !isNum(x) || !isNum(p) || p === 0 ? null : (100 * (x - p)) / p;
  });
}

/** TRIX (Hutson 1983): 1-bar % change of the triple EMA(n) of the close; signal = EMA(sig) of TRIX. */
export function trix(close: Series, n = 15, sig = 9): { trix: Series; signal: Series } {
  const e3 = ema(ema(ema(close, n), n), n);
  const tx: Series = e3.map((x, i) => {
    const p = i > 0 ? e3[i - 1] : null;
    return x == null || p == null || p === 0 ? null : (100 * (x - p)) / p;
  });
  return { trix: tx, signal: ema(tx, sig) };
}

/** Know Sure Thing (Pring), daily form: KST = 1·SMA(ROC r1, s1) + 2·SMA(ROC r2, s2) + 3·SMA(ROC r3, s3) +
 *  4·SMA(ROC r4, s4) with 10/15/20/30 and 10/10/10/15; signal = SMA(sig) of KST. */
export function kst(close: Series, r1 = 10, r2 = 15, r3 = 20, r4 = 30, s1 = 10, s2 = 10, s3 = 10, s4 = 15, sig = 9):
  { kst: Series; signal: Series } {
  const a = sma(roc(close, r1), s1), b = sma(roc(close, r2), s2), c = sma(roc(close, r3), s3), d = sma(roc(close, r4), s4);
  const k: Series = a.map((x, i) => {
    const y = b[i], z = c[i], w = d[i];
    return x == null || y == null || z == null || w == null ? null : x + 2 * y + 3 * z + 4 * w;
  });
  return { kst: k, signal: sma(k, sig) };
}

/** Stochastic RSI (Chande & Kroll 1994) on a 0–100 scale: 100 · (RSI − lowest RSI) / (highest − lowest) over n bars of
 *  RSI(rsiN) (Wilder); %K = SMA(k) of it (k = 1: the raw Chande–Kroll value × 100), %D = SMA(d) of %K. Null when the
 *  RSI did not move in the window. */
export function stochRsi(close: Series, rsiN = 14, n = 14, k = 3, d = 3): { k: Series; d: Series } {
  const r = rsi(close, rsiN);
  const raw: Series = r.map((x, i) => {
    if (x == null || i < n - 1) return null;
    const hh = highest(r, i, n), ll = lowest(r, i, n);
    if (hh == null || ll == null || hh === ll) return null;
    return (100 * (x - ll)) / (hh - ll);
  });
  const kk = k > 1 ? sma(raw, k) : raw;
  return { k: kk, d: sma(kk, d) };
}

/** Kaufman's adaptive moving average (Kaufman 1995): ER = |C − C[n]| / Σ|ΔC| over n bars (0 when the window did not
 *  move), SC = (ER·(2/(fast+1) − 2/(slow+1)) + 2/(slow+1))², KAMA = KAMA[−1] + SC·(C − KAMA[−1]), seeded with the
 *  previous close (TA-Lib) so the first value is at index n. A window with a missing close gives null; the state
 *  carries over. The flat window (0/0, which Kaufman leaves undefined) takes ER 0, the slowest constant: no trend, so
 *  KAMA keeps drifting slowly towards the price. TA-Lib takes ER 1 there (KAMA snaps to the price); the two differ only
 *  after a window with no move at all. */
export function kama(close: Series, n = 10, fast = 2, slow = 30): Series {
  const fsc = 2 / (fast + 1), ssc = 2 / (slow + 1);
  let prev: number | null = null;
  return close.map((c, i) => {
    if (i < n || !isNum(c)) return null;
    const p0 = close[i - n];
    if (!isNum(p0)) return null;
    let vol = 0;
    for (let j = i - n + 1; j <= i; j++) {
      const a = close[j], b = close[j - 1];
      if (!isNum(a) || !isNum(b)) return null;
      vol += Math.abs(a - b);
    }
    const er = vol === 0 ? 0 : Math.abs(c - p0) / vol;
    const s = er * (fsc - ssc) + ssc;
    const base: number = prev ?? (close[i - 1] as number);
    prev = base + s * s * (c - base);
    return prev;
  });
}

/** Percentage price oscillator (Appel): 100 · (EMA(fast) − EMA(slow)) / EMA(slow); signal = EMA(sig); hist = PPO −
 *  signal. */
export function ppo(v: Series, fast = 12, slow = 26, sig = 9): { ppo: Series; signal: Series; hist: Series } {
  const f = ema(v, fast), s = ema(v, slow);
  const line: Series = f.map((a, i) => { const b = s[i]; return a == null || b == null || b === 0 ? null : (100 * (a - b)) / b; });
  const signal = ema(line, sig);
  return { ppo: line, signal, hist: line.map((m, i) => { const g = signal[i]; return m == null || g == null ? null : m - g; }) };
}

export type Pivots = { p: Series; r1: Series; r2: Series; r3: Series; s1: Series; s2: Series; s3: Series };
/** How the data starts for the pivots: `prev` = high / low / close of the period before the first bar (intraday: the
 *  previous trading day's daily bar), which gives the first period its levels; `firstComplete` = the first bar opens
 *  its period (intraday data that starts at a session open), so the first period is a reference for the second. A
 *  given `prev` implies `firstComplete` (it is the period right before bar 0). */
export type PivotStart = { prev?: { high: number; low: number; close: number } | null; firstComplete?: boolean };

/** Floor pivots from the previous period's high, low and close. `keys` give each bar's period (trading day for
 *  intraday bars, month for daily bars…; null: every bar is its own period); the levels of a period come from the one
 *  before it, so they are null through the first two periods (the first one may be cut by the start of the data) and
 *  after a period with a missing bar — unless `start` says otherwise: with `start.firstComplete` the first period is a
 *  reference for the second, and `start.prev` gives the first period its levels too. Classic: P = (H + L + C)/3, R1 = 2P − L, S1 = 2P − H, R2 = P + (H − L), S2 = P −
 *  (H − L), R3 = H + 2(P − L), S3 = L − 2(H − P). Fibonacci: P ± 0.382 / 0.618 / 1.000 × (H − L). */
export function pivots(high: Series, low: Series, close: Series, keys: Keys = null, fib = false, start: PivotStart = {}): Pivots {
  const len = close.length;
  const out: Pivots = { p: nulls(len), r1: nulls(len), r2: nulls(len), r3: nulls(len), s1: nulls(len), s2: nulls(len), s3: nulls(len) };
  let key: string | number | null = null, groups = 0, ok = true, ch = -Infinity, cl = Infinity, cc = 0;
  const pr = start.prev;
  let ref: { h: number; l: number; c: number } | null =
    pr && isNum(pr.high) && isNum(pr.low) && isNum(pr.close) ? { h: pr.high, l: pr.low, c: pr.close } : null;
  const complete0 = !!start.firstComplete || ref != null;
  for (let i = 0; i < len; i++) {
    const k = keys ? keys[i] : i;
    if (i > 0 && k !== key) {
      groups++;
      ref = (groups > 1 || complete0) && ok ? { h: ch, l: cl, c: cc } : null;
      ok = true; ch = -Infinity; cl = Infinity;
    }
    key = k;
    const h = high[i], l = low[i], c = close[i];
    if (isNum(h) && isNum(l) && isNum(c)) {
      if (h > ch) ch = h;
      if (l < cl) cl = l;
      cc = c;
    } else ok = false;
    if (!ref) continue;
    const { h: H, l: L, c: C } = ref;
    const P = (H + L + C) / 3, R = H - L;
    out.p[i] = P;
    if (fib) {
      out.r1[i] = P + 0.382 * R; out.r2[i] = P + 0.618 * R; out.r3[i] = P + R;
      out.s1[i] = P - 0.382 * R; out.s2[i] = P - 0.618 * R; out.s3[i] = P - R;
    } else {
      out.r1[i] = 2 * P - L; out.s1[i] = 2 * P - H;
      out.r2[i] = P + R; out.s2[i] = P - R;
      out.r3[i] = H + 2 * (P - L); out.s3[i] = L - 2 * (H - P);
    }
  }
  return out;
}
