"""TradingView economic calendar (economic-calendar.tradingview.com/events; unofficial — personal use only, never
redistributed).

GET /events?from=<ISO>&to=<ISO>&countries=US,EU,… with the www.tradingview.com Origin answers
{"status": "ok", "result": [...]}: per event title, country (ISO-2; EU = euro area), currency, date (UTC), period,
importance (-1 low, 0 medium, 1 high), actual / forecast / previous with unit ("%", "$"…) and scale (K, M, B, T),
the publishing agency (source, source_url) and an ECONOMICS: ticker. The long `comment` text is dropped.
"""

from datetime import date, timedelta

from ..net import SourceError, get_json

SOURCE = "TradingView"
URL = "https://www.tradingview.com/economic-calendar/"
API = "https://economic-calendar.tradingview.com/events"
HEADERS = {"Origin": "https://www.tradingview.com", "Referer": "https://www.tradingview.com/"}
# Countries the calendar covers that CAL offers (ISO-2; EU = euro area as a whole).
COUNTRIES = ("US", "EU", "DE", "FR", "IT", "ES", "NL", "GB", "CH", "SE", "NO", "JP", "CN", "HK", "IN", "KR", "SG", "AU", "NZ",
             "CA", "MX", "BR", "AR", "CL", "CO", "ZA", "TR")
SCALES = {"K": 1e3, "M": 1e6, "B": 1e9, "T": 1e12}


def _val(raw, unit: str | None, scale: str | None) -> dict | None:
    if raw is None:
        return None
    try:
        v = float(raw)
    except (TypeError, ValueError):
        return None
    return {"value": v, "unit": unit or None, "scale": scale if scale in SCALES else None}


def _utc(s: str) -> str:
    """'2026-11-10T13:30:00.000Z' -> '2026-11-10T13:30:00Z'."""
    s = str(s)
    return (s[:19] + "Z") if len(s) >= 19 else s


def parse(payload) -> list[dict]:
    if not isinstance(payload, dict) or not isinstance(payload.get("result"), list):
        raise SourceError(SOURCE, "formato da resposta do calendário mudou (sem 'result') / calendar response format changed (no 'result')")
    if payload.get("status") not in (None, "ok"):
        raise SourceError(SOURCE, f"calendário respondeu status {payload.get('status')!r} / calendar responded with status {payload.get('status')!r}")
    out = []
    for r in payload["result"]:
        if not isinstance(r, dict) or not r.get("date") or not r.get("title") or not r.get("country"):
            continue
        unit, scale = r.get("unit"), r.get("scale")
        ticker = r.get("ticker") or None
        imp = r.get("importance")
        out.append({
            "id": f"tv:{r.get('id')}", "at": _utc(r["date"]), "date": str(r["date"])[:10], "country": str(r["country"]).upper(),
            "currency": r.get("currency"), "title": str(r["title"]).strip(), "indicator": r.get("indicator"), "ticker": ticker,
            "category": r.get("category"), "period": r.get("referencePeriod") or r.get("period"),
            "importance": max(1, min(3, int(imp) + 2)) if isinstance(imp, (int, float)) else 1,
            "actual": _val(r.get("actual"), unit, scale), "forecast": _val(r.get("forecast"), unit, scale),
            "previous": _val(r.get("previous"), unit, scale), "unit": unit, "scale": scale,
            "agency": r.get("source"), "agency_url": r.get("source_url"),
            "url": f"https://www.tradingview.com/symbols/{ticker.replace(':', '-')}/" if ticker else URL,
        })
    return out


def events(start: date, end: date, countries) -> list[dict]:
    """Events from 00:00 UTC of start to 23:59:59 UTC of end, for the given ISO-2 codes."""
    cs = ",".join(c for c in countries if c in COUNTRIES)
    if not cs:
        return []
    q = f"from={start.isoformat()}T00:00:00.000Z&to={end.isoformat()}T23:59:59.000Z&countries={cs}"
    return parse(get_json(f"{API}?{q}", SOURCE, headers=HEADERS))


def weeks(start: date, end: date) -> list[tuple[date, date]]:
    """Monday–Sunday chunks covering [start, end] (each cached on its own)."""
    out, mon = [], start - timedelta(days=start.weekday())
    while mon <= end:
        out.append((mon, mon + timedelta(days=6)))
        mon += timedelta(days=7)
    return out
