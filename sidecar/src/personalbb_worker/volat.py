"""VAT / VBAR: volume at time and volume by interval, from intraday bars (ibars.load).

A session is a trading day on the exchange's clock (crypto: the UTC day); "today" is the latest session with bars.

view=vat  Each time of day (bar start): today's volume, the average of the previous `days` sessions at that time, and
          both cumulated. A previous session counts in a time's average only when it traded before and after it (0 if
          it had no bar there), so a half day or a late open does not pull the average down. RVOL = cumulative today /
          cumulative average at today's last bar; projected day = average full day × RVOL.
view=vbar Every bar's volume, open and close over the range, the session VWAP (typical price), the average bar, the
          largest bars and the totals of each session.
"""

from __future__ import annotations

from . import ibars
from .net import SourceError, now_iso

DAYS_DEFAULT, DAYS_MAX = 20, 60
TOP_BARS = 10


def split_sessions(sec: str, bars: list[dict], step: int) -> list[tuple[str, list[dict]]]:
    """[(date, bars)] oldest first. A bar closer than `step` to the previous one of the same day (a live stub the source
    appends) is merged into it."""
    out: list[tuple[str, list[dict]]] = []
    for b in bars:
        at = ibars.local(sec, int(b["time"]))
        day = at.date().isoformat()
        row = {"time": int(b["time"]), "minute": at.hour * 60 + at.minute, "open": b.get("open"), "high": b.get("high"),
               "low": b.get("low"), "close": b["close"], "volume": b.get("volume") or 0}
        if not out or out[-1][0] != day:
            out.append((day, [row]))
            continue
        prev = out[-1][1][-1]
        if row["time"] - prev["time"] < step:
            prev["volume"] += row["volume"]
            prev["close"] = row["close"]
            if row["high"] is not None:
                prev["high"] = max(prev["high"], row["high"]) if prev["high"] is not None else row["high"]
            if row["low"] is not None:
                prev["low"] = min(prev["low"], row["low"]) if prev["low"] is not None else row["low"]
        else:
            out[-1][1].append(row)
    return out


def volume_at_time(sessions: list[tuple[str, list[dict]]], days: int) -> dict:
    day, today = sessions[-1]
    prior = sessions[-1 - days:-1]
    if not prior:
        raise ValueError("só há uma sessão: não há média para comparar / only one session: nothing to average")
    prior_vol = [{b["minute"]: b["volume"] for b in bars} for _, bars in prior]
    spans = [(bars[0]["minute"], bars[-1]["minute"]) for _, bars in prior]
    now_vol = {b["minute"]: b["volume"] for b in today}
    last = today[-1]["minute"]
    rows, cum_today, cum_avg, avg_at_last = [], 0.0, 0.0, 0.0
    for m in sorted(set(now_vol).union(*prior_vol)):
        got = [v.get(m, 0) for v, (lo, hi) in zip(prior_vol, spans) if lo <= m <= hi]
        avg = sum(got) / len(got) if got else 0.0
        cum_avg += avg
        x = now_vol.get(m, 0) if m <= last else None
        if x is not None:
            cum_today += x
            avg_at_last = cum_avg
        rows.append({"time": f"{m // 60:02d}:{m % 60:02d}", "minute": m, "today": x, "avg": avg, "samples": len(got),
                     "ratio": x / avg if x is not None and avg else None,
                     "cum_today": cum_today if x is not None else None, "cum_avg": cum_avg})
    rvol = cum_today / avg_at_last if avg_at_last else None
    return {"date": day, "sessions": len(prior), "from": prior[0][0], "to": prior[-1][0], "rows": rows,
            "last_time": f"{last // 60:02d}:{last % 60:02d}", "today_total": cum_today, "avg_to_time": avg_at_last,
            "avg_day": cum_avg, "rvol": rvol, "projected": cum_avg * rvol if rvol is not None else None}


def volume_bars(sessions: list[tuple[str, list[dict]]]) -> dict:
    bars, days = [], []
    for day, rows in sessions:
        pv = vol = 0.0
        for b in rows:
            hi, lo = b["high"] if b["high"] is not None else b["close"], b["low"] if b["low"] is not None else b["close"]
            pv += (hi + lo + b["close"]) / 3 * b["volume"]
            vol += b["volume"]
            open_ = b["open"] if b["open"] is not None else b["close"]
            bars.append({"time": b["time"], "date": day, "minute": b["minute"], "open": open_, "close": b["close"],
                         "volume": b["volume"], "vwap": pv / vol if vol else None, "up": b["close"] >= open_})
        first = rows[0]["open"] if rows[0]["open"] is not None else rows[0]["close"]
        days.append({"date": day, "volume": vol, "bars": len(rows), "vwap": pv / vol if vol else None, "open": first,
                     "close": rows[-1]["close"], "change_pct": (rows[-1]["close"] / first - 1) * 100 if first else None,
                     "up_volume": sum(b["volume"] for b in bars[-len(rows):] if b["up"])})
    mean = sum(b["volume"] for b in bars) / len(bars)
    top = sorted(bars, key=lambda b: -b["volume"])[:TOP_BARS]
    return {"bars": bars, "days": days, "mean": mean,
            "top": [{**b, "multiple": b["volume"] / mean if mean else None} for b in top]}


def ranges_for(days: int, interval: str) -> list[str]:
    """Ranges to ask, widest useful first; a source that keeps less (Yahoo: 1 m for 7 days, under 1 h for 60) refuses
    the wide one and the next is tried."""
    all_ = ["5d"] if interval == "1m" else ["3mo", "1mo", "5d"]
    want = "5d" if days <= 4 else "1mo" if days <= 20 else "3mo"
    return all_[all_.index(want):] if want in all_ else all_


def load_first(sec: str, interval: str, ranges: list[str]) -> tuple[dict, str]:
    for i, r in enumerate(ranges):
        try:
            return ibars.load(sec, interval, r), r
        except (ValueError, SourceError):
            if i == len(ranges) - 1:
                raise
    raise ValueError("sem período / no range")  # ranges is never empty


def h_volat(q, sec):
    """Volume at time (VAT: today against the average of the previous sessions at each time of day, cumulative and
    RVOL) or volume bars by interval (VBAR).

    GET /api/volat/PETR4?view=vat|vbar&interval=1m|2m|5m|15m|30m|1h|90m&days=20 (vat)&range=1d|5d|1mo|3mo (vbar)"""
    sec = sec.upper()
    view = (q.get("view") or "vat").lower()
    if view not in ("vat", "vbar"):
        raise ValueError("view ∈ vat, vbar")
    interval = ibars.parse_interval(q, "15m" if view == "vat" else "5m")
    raw = (q.get("days") or "").strip()
    if raw and not (raw.isdigit() and 1 <= int(raw) <= DAYS_MAX):
        raise ValueError(f"days entre 1 e {DAYS_MAX} / days between 1 and {DAYS_MAX}")
    days = int(raw) if raw else DAYS_DEFAULT
    ranges = ranges_for(days, interval) if view == "vat" else [ibars.parse_range(q, "5d")]
    d, used = load_first(sec, interval, ranges)
    if not d["bars"]:
        raise LookupError(f"{sec}: sem barras intradiárias no período / no intraday bars in the range")
    if not any(b.get("volume") for b in d["bars"]):
        raise LookupError(f"{sec}: a fonte não traz volume (índice ou câmbio?) / the source has no volume (an index or FX?)")
    sessions = split_sessions(sec, d["bars"], ibars.SECONDS[interval])
    res = volume_at_time(sessions, days) if view == "vat" else volume_bars(sessions)
    return {"security": sec, "view": view, "interval": interval, "range": used, "days": days, "zone": ibars.zone_of(sec),
            "source": d["source"], "note": d["note"], "computed_at": now_iso(), **res}


ROUTES_GET = [
    (r"^/api/volat/([A-Za-z0-9._^=\-]+)$", h_volat),
]
