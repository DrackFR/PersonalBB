"""FXStreet economic calendar (calendar-api.fxstreet.com; unofficial — personal use only, never redistributed).

Keyless JSON API used by the fxstreet.com calendar page; it answers only with the www.fxstreet.com Origin/Referer
(401 without them). Three calls:

* GET /en/api/v1/eventDates/<fromZ>/<toZ>?volatilities=NONE&…=HIGH[&countries=US&countries=EMU…] — one row per
  release: dateUtc, periodDateUtc + periodType (MONTH | QUARTER | DAY | YEAR…; null for speeches and auctions),
  actual, consensus, previous, **revised** (the prior as revised by this release), isPreliminary, volatility (four
  levels NONE / LOW / MEDIUM / HIGH), unit ("%", "$", "€", "£", "¥"… or null), potency (scale: ZERO, K, M, B, T),
  countryCode (ISO-2 except EMU = euro area and UK = United Kingdom), currencyCode, categoryId, isTentative,
  isAllDay (holidays: dateUtc is the local midnight), isSpeech, isReport, eventId (the indicator) and id (this date).
  Past and future weeks both answer (checked 2025-01 … 2027-01).
* GET /en/api/v1/events/<eventId>/historical — every past release of one indicator (newest first, back to ~2013):
  dateUtc, periodDateUtc, actual, consensus, previous, revised, ratioDeviation (FXStreet's own standardised
  surprise), isPreliminary, isBetterThanExpected.
* GET /en/api/v1/events/<eventId> — the indicator: name, country, category, unit, potency, periodType, rise
  (POSITIVE = a higher value is better), source (publishing agency), officialSourceUrl, description (HTML).

Known quirks: a few quarterly rows carry the wrong year in periodDateUtc (AU / EMU Q3 2026 as 2025-07-01) — only the
quarter is used for the label; monthly rows of surveys may carry a day (Michigan 2026-12-05 = December).
"""

import html
import re
from datetime import date, datetime, timedelta, timezone

from ..net import SourceError, get_json

SOURCE = "FXStreet"
URL = "https://www.fxstreet.com/economic-calendar"
API = "https://calendar-api.fxstreet.com/en/api/v1"
HEADERS = {"Origin": "https://www.fxstreet.com", "Referer": "https://www.fxstreet.com/", "Accept": "application/json"}
TTL_META = 7 * 86400   # an indicator's description, category and unit
TTL_HISTORY = 6 * 3600  # the release history of one indicator (a new release adds a row)
VOLATILITIES = ("NONE", "LOW", "MEDIUM", "HIGH")
RELEVANCE = {"NONE": 1, "LOW": 2, "MEDIUM": 3, "HIGH": 4}   # 1–4 bars
IMPORTANCE = {"NONE": 1, "LOW": 1, "MEDIUM": 2, "HIGH": 3}  # CAL's 1–3 scale
SCALES = {"K": "K", "M": "M", "B": "B", "T": "T"}           # potency ZERO / null = no scale
# FXStreet country codes that are not ISO-2 -> CAL's codes (EU = euro area as a whole, GB = United Kingdom).
TO_CAL = {"EMU": "EU", "UK": "GB"}
FROM_CAL = {v: k for k, v in TO_CAL.items()}
# Countries FXStreet lists (ISO-2 as CAL writes them), checked on the weeks of 2026-11-30 and 2026-12-07.
COUNTRIES = ("US", "EU", "DE", "FR", "IT", "ES", "NL", "GB", "CH", "SE", "NO", "JP", "CN", "HK", "IN", "KR", "SG", "AU", "NZ",
             "CA", "MX", "BR", "AR", "CL", "CO", "ZA", "TR", "AT", "BE", "CZ", "DK", "FI", "GR", "HU", "ID", "IE", "IL", "IS",
             "KW", "PL", "PT", "RO", "RU", "SA", "SK", "TH", "VN", "AE", "EG")
# /en/api/v1/categories (12 ids, stable): id -> FXStreet's name.
CATEGORIES = {
    "c94405b5-5f85-4397-ab11-002a481c4b92": "Central Banks",
    "fa6570f6-e494-4563-a363-00d0f2abec37": "Capital Flows",
    "24127f3b-edce-4dc4-afdf-0b3bd8a964be": "Economic Activity",
    "dd332fd3-6996-41be-8c41-33f277074fa7": "Energy",
    "7dfaef86-c3fe-4e76-9421-8958cc2f9a0d": "Holidays",
    "8896aa26-a50c-4f8b-aa11-8b3fccda1dfd": "Bond Auctions",
    "1e06a304-fac6-440c-9ced-9225a6277a55": "Housing Market",
    "33303f5e-1e3c-4016-ab2d-ac87e98f57ca": "Inflation",
    "e229c890-80fc-40f3-b6f4-b658f3a02635": "Consumption",
    "91da97bd-d94a-4ce8-a02b-b96ee2944e4c": "Labor Market",
    "9c4a731a-d993-4d55-89f3-dc707cc1d596": "Interest Rates",
    "e9e957ec-2927-4a77-ae0c-f5e4b5807c16": "Politics",
}
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


def cal_country(code) -> str:
    c = str(code or "").upper()
    return TO_CAL.get(c, c)


def _num(x) -> float | None:
    if x is None or isinstance(x, bool):
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if v == v and v not in (float("inf"), float("-inf")) else None


def _val(raw, unit, scale) -> dict | None:
    v = _num(raw)
    return None if v is None else {"value": v, "unit": unit or None, "scale": scale}


def _utc(s) -> datetime | None:
    """ISO text -> aware UTC datetime (a date or a naive time is taken as UTC)."""
    try:
        dt = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def period_label(period_date: str | None, period_type: str | None) -> str | None:
    """'2026-04-01', MONTH -> 'Apr'; QUARTER -> 'Q2'; DAY -> 'Nov 27'; YEAR -> '2026'; HALF/SEMESTER -> 'H1'."""
    d = _utc(period_date) if period_date else None
    t = str(period_type or "").upper()
    if d is None or not t:
        return None
    if t == "MONTH":
        return MONTHS[d.month - 1]
    if t == "QUARTER":
        return f"Q{(d.month - 1) // 3 + 1}"
    if t in ("DAY", "WEEK"):
        return f"{MONTHS[d.month - 1]} {d.day}"
    if t == "YEAR":
        return str(d.year)
    if t in ("HALF", "SEMESTER", "HALFYEAR"):
        return f"H{1 if d.month <= 6 else 2}"
    return None


def fix_period_year(period_date: str | None, period_type: str | None, release_day: date) -> str | None:
    """A MONTH / QUARTER period starts at most ~2 months after its release (surveys that name the coming month, e.g. a
    December business survey released on 24 Nov): the latest such year (FXStreet sends some quarterly rows a year
    off, e.g. AU Q3 2026 as 2025-07-01)."""
    if not period_date or str(period_type or "").upper() not in ("MONTH", "QUARTER"):
        return str(period_date)[:10] if period_date else None
    try:
        d = date.fromisoformat(str(period_date)[:10])
    except ValueError:
        return None
    for y in (release_day.year + 1, release_day.year):
        first = date(y, d.month, 1)
        if (first - release_day).days <= 62:
            return first.isoformat()
    return date(release_day.year - 1, d.month, 1).isoformat()


def row(r: dict) -> dict | None:
    """One eventDates item -> calendar row (None when it lacks a date, a name or a country)."""
    if not isinstance(r, dict) or not r.get("dateUtc") or not r.get("name") or not r.get("countryCode"):
        return None
    dt = _utc(r["dateUtc"])
    if dt is None:
        return None
    unit = r.get("unit") or None
    scale = SCALES.get(str(r.get("potency") or "").upper())
    all_day = bool(r.get("isAllDay"))
    # An all-day item (holiday) sits at the local midnight in UTC: +13 h lands on the local day from UTC-11 to UTC+13.
    day = (dt + timedelta(hours=13)).date() if all_day else dt.date()
    vol = str(r.get("volatility") or "").upper()
    ptype = r.get("periodType") or None
    pdate = fix_period_year(r.get("periodDateUtc"), ptype, day)
    cat = CATEGORIES.get(str(r.get("categoryId") or ""))
    return {
        "id": f"fxs:{r.get('id')}", "event_id": r.get("eventId"), "at": None if all_day else dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "date": day.isoformat(), "time_known": not all_day, "tentative": bool(r.get("isTentative")),
        "country": cal_country(r["countryCode"]), "currency": r.get("currencyCode") or None, "title": str(r["name"]).strip(),
        "category": cat, "period_type": ptype, "period_date": pdate,
        "period_label": period_label(pdate, ptype), "preliminary": bool(r.get("isPreliminary")),
        "volatility": vol or None, "relevance": RELEVANCE.get(vol), "importance": IMPORTANCE.get(vol, 1),
        "unit": unit, "scale": scale, "speech": bool(r.get("isSpeech")), "report": bool(r.get("isReport")),
        "holiday": cat == "Holidays", "actual": _val(r.get("actual"), unit, scale),
        "consensus": _val(r.get("consensus"), unit, scale), "previous": _val(r.get("previous"), unit, scale),
        "revised": _val(r.get("revised"), unit, scale), "ratio_deviation": _num(r.get("ratioDeviation")),
        "better": r.get("isBetterThanExpected"), "url": URL,
    }


def parse(payload) -> list[dict]:
    if not isinstance(payload, list):
        raise SourceError(SOURCE, "formato da resposta do calendário mudou (não é lista) / calendar response format changed (not a list)")
    return [x for x in (row(r) for r in payload) if x]


def _q(start: date, end: date, countries) -> str:
    q = "&".join(f"volatilities={v}" for v in VOLATILITIES)
    if countries:
        q += "".join(f"&countries={FROM_CAL.get(c, c)}" for c in countries)
    return f"{API}/eventDates/{start.isoformat()}T00:00:00Z/{end.isoformat()}T23:59:59Z?{q}"


def events(start: date, end: date, countries=None) -> list[dict]:
    """Releases from 00:00 UTC of start to 23:59:59 UTC of end; countries = CAL codes (None = every country)."""
    cs = [c for c in (countries or ()) if c in COUNTRIES]
    if countries and not cs:
        return []
    return parse(get_json(_q(start, end, cs), SOURCE, headers=HEADERS))


def _check_id(event_id: str) -> str:
    e = str(event_id or "").strip().lower()
    if not _UUID.match(e):
        raise ValueError(f"id de indicador FXStreet inválido: {event_id!r} / invalid FXStreet indicator id: {event_id!r}")
    return e


def parse_history(payload) -> list[dict]:
    """/events/<id>/historical -> releases, OLDEST first: {id, at, date, period_date, actual, consensus, previous,
    revised, ratio_deviation, preliminary, better} with plain float values (None when missing)."""
    if not isinstance(payload, list):
        raise SourceError(SOURCE, "formato do histórico mudou (não é lista) / history format changed (not a list)")
    out = []
    for r in payload:
        if not isinstance(r, dict):
            continue
        dt = _utc(r.get("dateUtc"))
        if dt is None:
            continue
        p = r.get("periodDateUtc")
        out.append({"id": r.get("id"), "at": dt.strftime("%Y-%m-%dT%H:%M:%SZ"), "date": dt.date().isoformat(),
                    "period_date": str(p)[:10] if p else None, "actual": _num(r.get("actual")),
                    "consensus": _num(r.get("consensus")), "previous": _num(r.get("previous")), "revised": _num(r.get("revised")),
                    "ratio_deviation": _num(r.get("ratioDeviation")), "preliminary": bool(r.get("isPreliminary")),
                    "better": r.get("isBetterThanExpected")})
    out.sort(key=lambda x: x["at"])
    return out


def history(event_id: str) -> list[dict]:
    return parse_history(get_json(f"{API}/events/{_check_id(event_id)}/historical", SOURCE, headers=HEADERS))


def _text(s) -> str | None:
    if not s:
        return None
    t = html.unescape(re.sub(r"<[^>]+>", "", str(s)))
    return re.sub(r"\s+", " ", t).strip() or None


def parse_meta(payload) -> dict:
    if not isinstance(payload, dict) or not payload.get("id") or not payload.get("name"):
        raise SourceError(SOURCE, "formato do indicador mudou / indicator format changed")
    cat = payload.get("category") if isinstance(payload.get("category"), dict) else {}
    return {"event_id": payload["id"], "title": str(payload["name"]).strip(), "country": cal_country(payload.get("countryCode")),
            "currency": payload.get("currencyCode") or None, "category": cat.get("name") or CATEGORIES.get(str(cat.get("id") or "")),
            "unit": payload.get("unit") or None, "scale": SCALES.get(str(payload.get("potency") or "").upper()),
            "period_type": payload.get("periodType") or None, "rise": payload.get("rise") or None,
            "agency": payload.get("source") or None, "agency_url": payload.get("officialSourceUrl") or None,
            "description": _text(payload.get("description")), "speech": bool(payload.get("isSpeech")),
            "report": bool(payload.get("isReport"))}


def meta(event_id: str) -> dict:
    return parse_meta(get_json(f"{API}/events/{_check_id(event_id)}", SOURCE, headers=HEADERS))


def weeks(start: date, end: date) -> list[tuple[date, date]]:
    """Monday–Sunday chunks covering [start, end] (each cached on its own, like TradingView's)."""
    out, mon = [], start - timedelta(days=start.weekday())
    while mon <= end:
        out.append((mon, mon + timedelta(days=6)))
        mon += timedelta(days=7)
    return out


def test() -> str:
    today = date.today()
    rows = events(today, today + timedelta(days=1), ["US"])
    with_c = sum(1 for r in rows if r.get("consensus"))
    return f"{len(rows)} eventos EUA hoje/amanhã ({with_c} com consenso) / {len(rows)} US events today/tomorrow ({with_c} with consensus)"
