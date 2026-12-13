"""TECH: the usual technical indicators of one security on several bar sizes at once, each with a mechanical reading.

Route: GET /api/techsummary/<ticker>.

Frames: 15 minutes and 1 hour (intraday.bars, the source CHART uses: delayed, short history) and daily and weekly
(the stored daily history, techscreen.load; weeks are built here from the days). A series without intraday data
(CDI, IPCA, most rates) reports the reason on those frames and keeps daily and weekly.

Readings (buy / sell / neutral) are fixed textbook rules, not advice:
- SMA 20/50/200 and EMA 9/21: price above the average = buy, below = sell.
- MACD(12,26,9): line above its signal = buy. SuperTrend(10,3): its own direction.
- ADX(14): above 25 the stronger of +DI / -DI gives the side; below, neutral.
- RSI(14) 30/70, slow stochastic(14,3) 20/80, CCI(20) -100/+100, Williams %R(14) -80/-20 and Bollinger %B 0/1:
  oversold = buy, overbought = sell, else neutral (contrarian readings, unlike the trend ones above).
ATR(14) is shown as a percentage of the price and has no reading. An indicator without enough bars, or one that needs
high and low on a close-only series, is None.
"""
from __future__ import annotations

import math
from datetime import date, datetime, timedelta, timezone

from . import config, techind
from .net import SourceError

FRAMES = (("15m", "15 min", "15 min"), ("1h", "1 hora", "1 hour"), ("D", "Diário", "Daily"), ("W", "Semanal", "Weekly"))
INTRADAY = {"15m": "1mo", "1h": "3mo"}
KEEP = 600  # bars per frame: enough for SMA200 and the smoothing seeds
INDICATORS = (("sma20", "Média móvel 20", "SMA 20", "ma"), ("sma50", "Média móvel 50", "SMA 50", "ma"),
              ("sma200", "Média móvel 200", "SMA 200", "ma"), ("ema9", "Média exponencial 9", "EMA 9", "ma"),
              ("ema21", "Média exponencial 21", "EMA 21", "ma"), ("macd", "MACD (12,26,9)", "MACD (12,26,9)", "ma"),
              ("supertrend", "SuperTrend (10,3)", "SuperTrend (10,3)", "ma"), ("adx", "ADX (14)", "ADX (14)", "ma"),
              ("rsi", "IFR (14)", "RSI (14)", "osc"), ("stoch", "Estocástico (14,3)", "Stochastic (14,3)", "osc"),
              ("cci", "CCI (20)", "CCI (20)", "osc"), ("willr", "Williams %R (14)", "Williams %R (14)", "osc"),
              ("boll", "Bollinger %B (20,2)", "Bollinger %B (20,2)", "osc"), ("atr", "ATR (14), % do preço", "ATR (14), % of price", "vol"))


def _last(series) -> float | None:
    return series[-1] if series and techind.is_num(series[-1]) else None


def stochastic(high: list, low: list, close: list, n: int = 14, smooth: int = 3) -> float | None:
    """Slow %K: the average of the last `smooth` raw %K values; None without n+smooth-1 bars or without a range."""
    if len(close) < n + smooth - 1:
        return None
    raw = []
    for i in range(len(close) - smooth, len(close)):
        hi, lo = max(high[i - n + 1:i + 1]), min(low[i - n + 1:i + 1])
        if hi == lo:
            return None
        raw.append(100 * (close[i] - lo) / (hi - lo))
    return sum(raw) / smooth


def adx(high: list, low: list, close: list, n: int = 14) -> tuple[float | None, float | None, float | None]:
    """(ADX, +DI, -DI) with Wilder's smoothing."""
    if len(close) < 2 * n + 1:
        return None, None, None
    tr, plus, minus = [], [], []
    for i in range(1, len(close)):
        up, down = high[i] - high[i - 1], low[i - 1] - low[i]
        plus.append(up if up > down and up > 0 else 0.0)
        minus.append(down if down > up and down > 0 else 0.0)
        tr.append(max(high[i] - low[i], abs(high[i] - close[i - 1]), abs(low[i] - close[i - 1])))
    st, sp, sm = techind.wilder(tr, n), techind.wilder(plus, n), techind.wilder(minus, n)
    dx, pdi, mdi = [], None, None
    for t, p, m in zip(st, sp, sm):
        if t is None:
            continue
        pdi, mdi = (100 * p / t, 100 * m / t) if t else (0.0, 0.0)
        dx.append(100 * abs(pdi - mdi) / (pdi + mdi) if pdi + mdi else 0.0)
    return _last(techind.wilder(dx, n)), pdi, mdi


def _band(value: float | None, low: float, high: float) -> str | None:
    """Oscillator reading: below `low` oversold (buy), above `high` overbought (sell)."""
    if value is None:
        return None
    return "buy" if value < low else "sell" if value > high else "neutral"


def _side(price: float, ref: float | None) -> str | None:
    if ref is None:
        return None
    return "buy" if price > ref else "sell" if price < ref else "neutral"


def panel(bars: list[dict]) -> dict:
    """{values: {id: {value, signal}}, last, bars, groups: {ma|osc: {buy, sell, neutral}}} for one frame.
    bars: oldest first, {close, high, low}; high/low missing anywhere in the window = the indicators needing them
    are None."""
    bars = [b for b in bars if techind.is_num(b.get("close"))][-KEEP:]
    out: dict = {k: {"value": None, "signal": None} for k, *_ in INDICATORS}
    res = {"values": out, "last": None, "bars": len(bars), "groups": {}}
    if not bars:
        return res
    close = [float(b["close"]) for b in bars]
    last = res["last"] = close[-1]

    def put(key, value, signal):
        out[key] = {"value": value, "signal": signal if value is not None else None}

    for key, n, fn in (("sma20", 20, techind.sma), ("sma50", 50, techind.sma), ("sma200", 200, techind.sma),
                       ("ema9", 9, techind.ema), ("ema21", 21, techind.ema)):
        value = _last(fn(close, n)) if len(close) >= n else None
        put(key, value, _side(last, value))
    if len(close) >= 35:
        m = techind.macd(close)
        line, sig = _last(m["macd"]), _last(m["signal"])
        put("macd", line, None if sig is None or line is None else _side(line, sig))
    if len(close) >= 15:
        r = _last(techind.rsi(close, 14))
        put("rsi", r, _band(r, 30, 70))
    if len(close) >= 20:
        b = techind.bollinger(close, 20, 2)
        up, lo = _last(b["upper"]), _last(b["lower"])
        pb = (last - lo) / (up - lo) if up is not None and lo is not None and up > lo else None
        put("boll", pb, _band(pb, 0, 1))
    if all(techind.is_num(b.get("high")) and techind.is_num(b.get("low")) for b in bars):
        high, low = [float(b["high"]) for b in bars], [float(b["low"]) for b in bars]
        k = stochastic(high, low, close)
        put("stoch", k, _band(k, 20, 80))
        value, pdi, mdi = adx(high, low, close)
        put("adx", value, None if value is None else "neutral" if value <= 25 else _side(pdi, mdi))
        if len(close) >= 20:
            c = _last(techind.cci(high, low, close, 20))
            put("cci", c, _band(c, -100, 100))
        if len(close) >= 14:
            w = _last(techind.williams_r(high, low, close, 14))
            put("willr", w, _band(w, -80, -20))
        if len(close) >= 15:
            a = _last(techind.atr(high, low, close, 14))
            put("atr", a / last if a is not None and last else None, None)
        if len(close) >= 11:
            st = techind.supertrend(high, low, close, 10, 3)
            line = _last(st["line"])
            put("supertrend", line, _side(last, line))
    for group in ("ma", "osc"):
        signals = [out[k]["signal"] for k, _, _, g in INDICATORS if g == group]
        res["groups"][group] = {s: signals.count(s) for s in ("buy", "sell", "neutral")}
    return res


def weekly(daily: list[dict]) -> list[dict]:
    """ISO weeks from daily bars: high = max, low = min, close = the week's last close."""
    out: list[dict] = []
    key = None
    for b in daily:
        k = date.fromisoformat(str(b["date"])[:10]).isocalendar()[:2]
        if k != key:
            out.append(dict(b))
            key = k
            continue
        w = out[-1]
        w["date"], w["close"] = b["date"], b["close"]
        for field, pick in (("high", max), ("low", min)):
            w[field] = pick(w[field], b[field]) if techind.is_num(w.get(field)) and techind.is_num(b.get(field)) else None
    return out


def _synthetic(n: int, step: float) -> list[dict]:
    out = []
    for i in range(n):
        c = 30 + 6 * math.sin(i / 17) + i * 0.01
        out.append({"date": (date(2026, 12, 11) - timedelta(days=int((n - 1 - i) * step))).isoformat(), "close": round(c, 4),
                    "high": round(c + 0.4, 4), "low": round(c - 0.4, 4)})
    return out


def _daily(ticker: str) -> tuple[list[dict], list[str]]:
    if config.MODE == "fixtures":
        return _synthetic(520, 1), []
    from . import techscreen
    d = techscreen.load(ticker)
    f = d["bars"].frame()
    return ([{"date": f.dates[i], "close": f.close[i], "high": f.high[i], "low": f.low[i]} for i in range(len(f))],
            list(d.get("errors") or []))


def _intraday(ticker: str, interval: str) -> tuple[list[dict], str]:
    if config.MODE == "fixtures":
        return _synthetic(300, 0.04), "fixtures"
    from . import intraday
    d = intraday.bars(ticker, interval, INTRADAY[interval])
    return d["bars"], d.get("source") or ""


def _when(bar: dict) -> str | None:
    if bar.get("date"):
        return str(bar["date"])[:10]
    t = bar.get("time")
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if isinstance(t, (int, float)) else None


def h_tech(q, ticker: str) -> dict:
    ticker = ticker.upper().strip()
    frames, errors, daily = [], [], None
    for key, pt, en in FRAMES:
        frame = {"key": key, "pt": pt, "en": en, "reason": None, "date": None, "source": None}
        bars: list[dict] = []
        try:
            if key in INTRADAY:
                bars, frame["source"] = _intraday(ticker, key)
            else:
                if daily is None:
                    daily, warn = _daily(ticker)
                    errors += warn
                bars = daily if key == "D" else weekly(daily)
                frame["source"] = "histórico diário do CHART / CHART daily history"
        except (SourceError, LookupError, ValueError) as e:
            frame["reason"] = str(e)
        if not bars and not frame["reason"]:
            frame["reason"] = "sem barras / no bars"
        frame["date"] = _when(bars[-1]) if bars else None
        frames.append({**frame, **panel(bars)})
    if all(f["last"] is None for f in frames):
        raise LookupError(f"sem preços para {ticker} / no prices for {ticker}: {frames[2]['reason']}")
    return {"ticker": ticker, "frames": frames,
            "indicators": [{"id": k, "pt": pt, "en": en, "group": g} for k, pt, en, g in INDICATORS],
            "errors": errors, "fixture": config.MODE == "fixtures"}


ROUTES_GET = [(r"^/api/techsummary/([A-Za-z0-9.\-^=]{1,20})$", h_tech)]
