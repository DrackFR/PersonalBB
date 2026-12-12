"""Intraday bars for the intraday screens (hsxi.py: HSE / SGIP / ISGP; volat.py: VAT / VBAR).

load() is intraday.bars (the CHART intraday path: MetaTrader 5, brapi, Yahoo, Tiingo, exchanges) with the bars cleaned
and sorted; in fixtures mode it answers with a FICTIONAL, deterministic series for DEMO3, DEMO4 and DEMO.US only.
offset() is the exchange's UTC offset on a date (the worker ships no tz database): B3 −3, US −4/−5, crypto and every
other exchange UTC.
"""

from __future__ import annotations

import math
import random
import time
from datetime import date, datetime, timedelta, timezone

from . import config, fixtures, intraday
from .calendar_br import is_business_day
from .monitorflags import _us_dst

SECONDS = {"1m": 60, "2m": 120, "5m": 300, "15m": 900, "30m": 1800, "1h": 3600, "90m": 5400}
RANGE_SESSIONS = {"1d": 1, "5d": 5, "1mo": 22, "3mo": 64}
FIXTURE_IDS = ("DEMO3", "DEMO4", "DEMO.US")


def zone_of(sec: str) -> str:
    """"B3", "US" or "UTC": the clock the time-of-day buckets and sessions are read in."""
    s = sec.upper()
    if s.endswith(".US"):
        return "US"
    if "." in s or s.startswith("^") or "-" in s:  # .PERP, .CRYPTO, .YF, .IDX, .FX, .CMD
        return "B3" if s in ("IBOV.IDX",) else "UTC"
    return "B3"


def offset(sec: str, day: date) -> int:
    """Seconds to add to UTC to get the exchange's local time on `day`."""
    z = zone_of(sec)
    if z == "US":
        return -4 * 3600 if _us_dst(day) else -5 * 3600
    return -3 * 3600 if z == "B3" else 0


def local(sec: str, ts: int) -> datetime:
    """The bar's wall-clock time on its exchange (naive)."""
    utc = datetime.fromtimestamp(ts, timezone.utc)
    return (utc + timedelta(seconds=offset(sec, utc.date()))).replace(tzinfo=None)


def parse_interval(q, default: str) -> str:
    iv = (q.get("interval") or default).lower()
    if iv not in SECONDS:
        raise ValueError(f"interval ∈ {', '.join(SECONDS)}")
    return iv


def parse_range(q, default: str) -> str:
    r = (q.get("range") or default).lower()
    if r not in RANGE_SESSIONS:
        raise ValueError(f"range ∈ {', '.join(RANGE_SESSIONS)}")
    return r


def fixture_bars(sec: str, interval: str, range_: str) -> list[dict]:
    """FICTIONAL bars: B3 session 10:00–17:00 (13:00–20:00 UTC), U-shaped volume, a common factor so that two demo
    tickers move together."""
    g = SECONDS[interval]
    days, d = [], date.today()
    while len(days) < RANGE_SESSIONS[range_]:
        d -= timedelta(days=1)
        if is_business_day(d):
            days.append(d)
    level = {"DEMO3": 20.0, "DEMO4": 18.0, "DEMO.US": 50.0}[sec]
    out = []
    for d in reversed(days):
        start = int(datetime(d.year, d.month, d.day, 13, tzinfo=timezone.utc).timestamp())
        n = 7 * 3600 // g
        common, own = random.Random(f"m:{d.toordinal()}"), random.Random(f"{sec}:{d.toordinal()}")
        px = level * math.exp(0.02 * math.sin(d.toordinal() / 5))
        for i in range(n):
            o = px
            c = o * math.exp(common.gauss(0, 0.0015) + own.gauss(0, 0.0008))
            u = 1 + 2.5 * (2 * i / max(n - 1, 1) - 1) ** 2
            out.append({"time": start + i * g, "open": round(o, 4), "high": round(max(o, c) * 1.0007, 4),
                        "low": round(min(o, c) * 0.9993, 4), "close": round(c, 4),
                        "volume": round(u * own.uniform(0.6, 1.4) * g * 100)})
            px = c
    return out


def load(sec: str, interval: str, range_: str) -> dict:
    """{"bars": [...], "source", "note", "fetched_at"}: bars sorted by time, without the ones lacking a close."""
    sec = sec.upper()
    if config.MODE == "fixtures":
        if sec not in FIXTURE_IDS:
            raise LookupError(f"{sec}: modo fixtures tem só {', '.join(FIXTURE_IDS)} / fixtures mode only has {', '.join(FIXTURE_IDS)}")
        return {"bars": fixture_bars(sec, interval, range_), "source": fixtures.SOURCE, "note": None,
                "fetched_at": time.time()}
    out = intraday.bars(sec, interval, range_)
    bars = sorted((b for b in out.get("bars") or [] if b.get("close") is not None and b.get("time") is not None),
                  key=lambda b: b["time"])
    return {"bars": bars, "source": out.get("source"), "note": out.get("note"), "fetched_at": out.get("fetched_at")}
