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
