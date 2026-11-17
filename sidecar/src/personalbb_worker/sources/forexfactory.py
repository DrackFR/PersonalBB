"""ForexFactory weekly economic calendar (Fair Economy feed; unofficial — personal use only, never redistributed).

nfs.faireconomy.media publishes this week's calendar (Sunday–Saturday, New York) as XML, with times in GMT and a
link per event, and as JSON, with times carrying the New York offset. Neither has the actual value; there is no
past week, and next week's file only exists near the weekend (404 otherwise). The host rate-limits hard: callers
cache it for at least an hour (econcal: kvcache, 1 h) and nothing polls it.

Rows: {id, at (UTC ISO or None), date, time_known, currency, country, title, impact, importance, forecast,
previous, url} — forecast/previous as {"value", "scale", "unit", "text"} or None.
"""

import hashlib
import json
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

from ..net import SourceError, get_bytes

SOURCE = "ForexFactory"
URL = "https://www.forexfactory.com/calendar"
FEED = "https://nfs.faireconomy.media/ff_calendar_{week}.{ext}"
WEEKS = ("thisweek", "nextweek")
IMPACT = {"High": 3, "Medium": 2, "Low": 1, "Holiday": 1, "Non-Economic": 1}
CURRENCY_COUNTRY = {"USD": "US", "EUR": "EU", "GBP": "GB", "JPY": "JP", "CNY": "CN", "AUD": "AU", "CAD": "CA", "NZD": "NZ",
                    "CHF": "CH", "All": "WLD"}
# Euro-area rows name the member state in the title ("German Trade Balance"): their own country code.
EUR_MEMBERS = {"German": "DE", "French": "FR", "Italian": "IT", "Spanish": "ES"}
_NUM = re.compile(r"^\s*(-?\d+(?:\.\d+)?)\s*([%KMBT]?)\s*$")


def value(text: str | None) -> dict | None:
    """'0.3%' -> {value 0.3, unit '%'}; '19.2B' -> {value 19.2, scale 'B'}; text kept for anything else ('5.30|2.8')."""
    s = (text or "").strip()
    if not s:
        return None
    m = _NUM.match(s.replace(",", ""))
    if not m:
        return {"value": None, "scale": None, "unit": None, "text": s}
    suffix = m.group(2)
    return {"value": float(m.group(1)), "scale": suffix if suffix in ("K", "M", "B", "T") else None,
            "unit": "%" if suffix == "%" else None, "text": s}


def country_of(currency: str, title: str) -> str:
    if currency == "EUR":
        first = title.split(" ", 1)[0]
        if first in EUR_MEMBERS:
            return EUR_MEMBERS[first]
    return CURRENCY_COUNTRY.get(currency, currency[:2].upper())


def _row(title: str, currency: str, at: str | None, day: str, impact: str, forecast: str | None, previous: str | None,
         url: str | None) -> dict:
    if impact == "Holiday":
        at = None  # holidays carry a placeholder time (7:01am…)
    key =f"{day}|{currency}|{title}|{at or ''}"
    return {"id": "ff:" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:12], "at": at, "date": day, "time_known": at is not None,
            "currency": currency, "country": country_of(currency, title), "title": title, "impact": impact,
            "importance": IMPACT.get(impact, 1), "holiday": impact == "Holiday", "forecast": value(forecast),
            "previous": value(previous), "url": url or URL}


def _gmt(day: str, clock: str) -> tuple[str, str | None]:
    """('11-08-2026', '10:30pm') -> ('2026-11-08', '2026-11-08T22:30:00Z'); 'All Day', 'Tentative', 'Day 2'… have no time."""
    d = datetime.strptime(day.strip(), "%m-%d-%Y").date()
    m = re.fullmatch(r"(\d{1,2}):(\d{2})\s*([ap]m)", (clock or "").strip().lower())
    if not m:
        return d.isoformat(), None
    h = int(m.group(1)) % 12 + (12 if m.group(3) == "pm" else 0)
    return d.isoformat(), f"{d.isoformat()}T{h:02d}:{m.group(2)}:00Z"


def parse_xml(data: bytes | str) -> list[dict]:
    """The XML feed (dates MM-DD-YYYY and 12-hour times, both GMT)."""
    try:
        root = ET.fromstring(data)
    except ET.ParseError as e:
        raise ValueError(f"ForexFactory: XML ilegível ({e}) / unreadable XML ({e})") from e
    if root.tag != "weeklyevents":
        raise ValueError("ForexFactory: formato do feed mudou (sem <weeklyevents>) / feed format changed (no <weeklyevents>)")
    out = []
    for ev in root.iter("event"):
        g = lambda tag: (ev.findtext(tag) or "").strip()  # noqa: E731
        if not g("title") or not g("date"):
            continue
        day, at = _gmt(g("date"), g("time"))
        out.append(_row(g("title"), g("country"), at, day, g("impact"), g("forecast"), g("previous"), g("url")))
    return out


def parse_json(rows) -> list[dict]:
    """The JSON feed (ISO dates with the New York offset)."""
    if not isinstance(rows, list):
        raise ValueError("ForexFactory: formato do feed mudou (JSON não é lista) / feed format changed (JSON is not a list)")
    out = []
    for r in rows:
        if not isinstance(r, dict) or not r.get("title") or not r.get("date"):
            continue
        dt = datetime.fromisoformat(str(r["date"])).astimezone(timezone.utc)
        # The JSON has no time field: an all-day item sits at local midnight.
        local = datetime.fromisoformat(str(r["date"]))
        timed = not (local.hour == 0 and local.minute == 0)
        at = dt.strftime("%Y-%m-%dT%H:%M:%SZ") if timed else None
        day = dt.date().isoformat() if timed else local.date().isoformat()
        out.append(_row(r["title"], r.get("country") or "", at, day, r.get("impact") or "", r.get("forecast"), r.get("previous"),
                        r.get("url")))
    return out


def week(name: str = "thisweek") -> list[dict]:
    """One weekly file: XML first (event links), the JSON when the XML cannot be read. A missing file (next week
    before it is published) is an empty list."""
    if name not in WEEKS:
        raise ValueError(f"semana desconhecida: {name} / unknown week: {name}")
    try:
        return parse_xml(get_bytes(FEED.format(week=name, ext="xml"), SOURCE))
    except SourceError as e:
        if e.status == 404:
            return []
        raise
    except ValueError:
        raw = get_bytes(FEED.format(week=name, ext="json"), SOURCE)
        try:
            return parse_json(json.loads(raw.decode("utf-8")))
        except ValueError as e:
            raise SourceError(SOURCE, f"feed ilegível: {e} / unreadable feed: {e}") from e
