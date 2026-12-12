"""CBRT: one panel per central bank and a cross-bank table (docs/cbpanel.md).

Banks: FED, ECB, BOE, BOJ, BOC, SNB, RBA, PBOC, CBR, RBI, BCB.

* Policy rate, its changes, CPI y/y and total assets come from the BIS (macrofetch.py), so the eleven banks are
  comparable. The move date is the day the new rate appears in the BIS series: the effective date, which can trail the
  announcement by some days. The Fed's rate there is the middle of the target range.
* Real policy rate (computed) = (1 + rate) / (1 + CPI y/y) − 1, ex-post, with the latest published CPI month.
* Inflation targets are the static table of countryref.py (checked date shown).
* Official reserves: IMF International Liquidity (reserves excluding gold, and gold at the IMF's valuation).
* Meeting dates: FOMC from the Fed's calendar page and Copom from the BCB's calendar notices (live); the other banks
  from their published 2026/2027 schedules (SCHEDULE, checked 2026-12-12: announcement day; each row links the page);
  the PBoC publishes no meeting calendar, so the monthly LPR announcement (the 20th, or the next weekday) is shown and
  marked approximate. When a schedule has no future date left, `exhausted` is true and no date is guessed.
* Latest releases: each bank's press feed (sources/cbfeeds.py).

A value a source does not give is null. Every block carries its own source and ingestion time; one source failing
leaves the other blocks in place with the error. Fixtures mode: synthetic, labelled FIXTURE.
"""
from __future__ import annotations

from datetime import date, timedelta

from . import config, countryref, econcal, fixtures, macrofetch
from .kvcache import cached
from .net import SourceError
from .sources import bcb_site, cbfeeds, fed, fxsurveys

# code -> (BIS area, ISO3 for reserves, pt, en, rate label pt, rate label en, total-assets currency)
BANKS: dict[str, tuple[str, str, str, str, str, str, str]] = {
    "FED": ("US", "USA", "Federal Reserve (EUA)", "Federal Reserve (US)", "Fed funds (meio da faixa)", "Fed funds (mid-range)", "USD"),
    "ECB": ("XM", "G163", "Banco Central Europeu", "European Central Bank", "Taxa de depósito", "Deposit facility rate", "EUR"),
    "BOE": ("GB", "GBR", "Banco da Inglaterra", "Bank of England", "Bank Rate", "Bank Rate", "GBP"),
    "BOJ": ("JP", "JPN", "Banco do Japão", "Bank of Japan", "Taxa de call overnight", "Overnight call rate", "JPY"),
    "BOC": ("CA", "CAN", "Banco do Canadá", "Bank of Canada", "Taxa alvo overnight", "Overnight target", "CAD"),
    "SNB": ("CH", "CHE", "Banco Nacional Suíço", "Swiss National Bank", "Taxa de política do SNB", "SNB policy rate", "CHF"),
    "RBA": ("AU", "AUS", "Banco Central da Austrália", "Reserve Bank of Australia", "Cash rate alvo", "Cash rate target", "AUD"),
    "PBOC": ("CN", "CHN", "Banco Popular da China", "People's Bank of China", "LPR 1 ano", "1-year LPR", "CNY"),
    "CBR": ("RU", "RUS", "Banco da Rússia", "Bank of Russia", "Taxa básica", "Key rate", "RUB"),
    "RBI": ("IN", "IND", "Banco Central da Índia", "Reserve Bank of India", "Repo rate", "Repo rate", "INR"),
    "BCB": ("BR", "BRA", "Banco Central do Brasil", "Banco Central do Brasil", "Selic meta", "Selic target", "BRL"),
}
ALIASES = {"US": "FED", "FOMC": "FED", "FRS": "FED", "BCE": "ECB", "EU": "ECB", "XM": "ECB", "GB": "BOE", "UK": "BOE",
           "JP": "BOJ", "CA": "BOC", "CH": "SNB", "AU": "RBA", "CN": "PBOC", "RU": "CBR", "IN": "RBI", "RBOI": "RBI",
           "BR": "BCB", "COPOM": "BCB"}

SCHEDULE_AS_OF = "2026-12-12"
SCHEDULE: dict[str, tuple[str, tuple[str, ...]]] = {
    "ECB": ("https://www.ecb.europa.eu/press/calendars/mgcgc/html/index.en.html", (
        "2026-12-17", "2027-02-04", "2027-03-18", "2027-04-29", "2027-06-10", "2027-07-22", "2027-09-09",
        "2027-10-28", "2027-12-16")),
    "BOE": ("https://www.bankofengland.co.uk/monetary-policy/upcoming-mpc-dates", (
        "2026-11-05", "2026-12-17", "2027-02-04", "2027-03-18", "2027-04-29", "2027-06-17", "2027-07-29",
        "2027-09-16", "2027-11-04", "2027-12-16")),
    "BOJ": ("https://www.boj.or.jp/en/mopo/mpmsche_minu/index.htm", (
        "2026-10-30", "2026-12-18", "2027-01-22", "2027-03-18", "2027-04-28", "2027-06-11", "2027-07-22",
        "2027-09-22", "2027-10-29", "2027-12-17")),
    "BOC": ("https://www.bankofcanada.ca/2026/07/bank-canada-publishes-2027-schedule-policy-interest-rate-"
            "announcements-other-major-publications/", (
        "2026-09-02", "2026-10-28", "2026-12-09", "2027-01-27", "2027-03-03", "2027-04-28", "2027-06-02",
        "2027-07-21", "2027-09-08", "2027-10-27", "2027-12-08")),
    "SNB": ("https://www.snb.ch/en/services-events/digital-services/event-schedule", (
        "2026-03-19", "2026-06-18", "2026-09-24", "2026-12-10", "2027-03-18", "2027-06-24", "2027-09-23",
        "2027-12-16")),
    "RBA": ("https://www.rba.gov.au/schedules-events/board-meeting-schedules.html", (
        "2026-02-03", "2026-03-17", "2026-05-05", "2026-06-16", "2026-08-11", "2026-09-29", "2026-11-03",
        "2026-12-08", "2027-02-09", "2027-03-23", "2027-05-04", "2027-06-22", "2027-08-10", "2027-09-28",
        "2027-11-02", "2027-12-14")),
    "CBR": ("https://www.cbr.ru/eng/dkp/cal_mp/", (
        "2026-10-23", "2026-12-18", "2027-02-12", "2027-03-19", "2027-04-30", "2027-06-11", "2027-07-30",
        "2027-09-10", "2027-10-22", "2027-12-17")),
    "RBI": ("https://m.rbi.org.in/scripts/BS_PressReleaseDisplay.aspx?prid=64116", ("2026-12-04", "2027-02-05")),
}
NOTES = [
    "Taxa real = (1 + taxa) / (1 + IPC a/a) − 1, ex post, com o último mês de IPC publicado (calculado). / "
    "Real rate = (1 + rate) / (1 + CPI y/y) − 1, ex post, with the latest published CPI month (computed).",
    "Data da decisão = dia em que a nova taxa aparece na série do BIS (vigência). / "
    "Move date = day the new rate appears in the BIS series (effective date).",
]


def resolve(word: str) -> str | None:
    w = (word or "").strip().upper()
    w = ALIASES.get(w, w)
    return w if w in BANKS else None


def _safe(fn):
    """(data, meta) of a source block, or (None, {"error"}) when it fails."""
    try:
        return fn()
    except (SourceError, LookupError, ValueError, KeyError) as e:
        return None, {"source": getattr(e, "source", None), "url": None, "ingested_at": None, "stale": True, "error": str(e)}


# ------------------------------------------------------------------ meetings

def _lpr_dates(today: date) -> list[str]:
    out = []
    y, m = today.year, today.month - 2
    if m < 1:
        y, m = y - 1, m + 12
    for _ in range(9):
        d = date(y, m, 20)
        while d.weekday() >= 5:
            d += timedelta(days=1)
        out.append(d.isoformat())
        m += 1
        if m > 12:
            y, m = y + 1, 1
    return out


def _schedule(code: str, today: date) -> tuple[list[str], dict]:
    """(sorted announcement dates, {source_url, approx, note, as_of, error}) of one bank."""
    if config.MODE == "fixtures" and code in ("FED", "BCB"):
        return [(today + timedelta(days=45 * i)).isoformat() for i in range(-4, 7)], {"source_url": None, "approx": False,
                                                                                      "source": fixtures.SOURCE}
    if code == "PBOC":
        return _lpr_dates(today), {"source_url": cbfeeds.FEEDS["PBOC"][3], "approx": True, "source": "PBoC (LPR)",
                                   "note": "LPR no dia 20 (ou próximo dia útil), aproximado / LPR on the 20th (or next weekday), approximate"}
    if code == "FED":
        rows, ingested, stale = cached("cal:fomc", econcal.WEEK, fed.meetings)
        return sorted(r["end"] for r in rows), {"source_url": fed.URL, "approx": False, "source": fed.SOURCE,
                                               "ingested_at": ingested, "stale": stale}
    if code == "BCB":
        rows, ingested, stale = cached("cal:copom", econcal.WEEK, econcal._copom_calendars)
        days = sorted(b for n in rows for _, b in n["meetings"])
        return days, {"source_url": bcb_site.URL, "approx": False, "source": "BCB", "ingested_at": ingested, "stale": stale}
    url, days = SCHEDULE[code]
    return list(days), {"source_url": url, "approx": False, "source": "calendário publicado / published schedule",
                        "as_of": SCHEDULE_AS_OF}


def meetings(code: str, today: date) -> dict:
    try:
        days, meta = _schedule(code, today)
    except (SourceError, LookupError, ValueError, KeyError) as e:
        return {"past": [], "next": [], "exhausted": False, "error": str(e)}
    iso = today.isoformat()
    nxt = [d for d in days if d >= iso]
    return {**meta, "past": [d for d in days if d < iso][-4:], "next": nxt[:6], "exhausted": not nxt}


# ------------------------------------------------------------------ rows

def _assets_block(row: dict | None) -> dict | None:
    if not row or not row.get("XDC"):
        return None
    month, value = macrofetch.latest(row["XDC"])
    return {"value_bn": round(value, 1), "month": month, "ccy": row.get("ccy"), "yoy_pct": macrofetch.yoy(row["XDC"]),
            "usd_bn": round(row["USD"][month], 1) if row.get("USD", {}).get(month) is not None else None}


def bank_row(code: str, today: date, rates: dict | None, prices: dict | None, assets: dict | None) -> dict:
    area, _, pt, en, label_pt, label_en, ccy = BANKS[code]
    r = (rates or {}).get(area)
    rate_date, rate = (r["last"][0], r["last"][1]) if r else (None, None)
    month, cpi = macrofetch.latest((prices or {}).get(area))
    target = countryref.COUNTRIES[area]["target"]
    mid = target["mid"] if target else None
    block = _assets_block((assets or {}).get(area))
    if block and not block["ccy"]:
        block["ccy"] = ccy
    mt = meetings(code, today)
    last = mt["past"][-1] if mt["past"] else None
    return {"code": code, "area": area, "name_pt": pt, "name_en": en, "rate_label_pt": label_pt, "rate_label_en": label_en,
            "rate": rate, "rate_date": rate_date, "last_move": macrofetch.last_move(r),
            "chg_12m_bp": macrofetch.change_bp(r, 365),
            "cpi": None if cpi is None else round(cpi, 2), "cpi_month": month, "target": target,
            "gap_pp": None if cpi is None or mid is None else round(cpi - mid, 2),
            "real_rate": macrofetch.real_rate(rate, cpi), "assets": block,
            "next_meeting": mt["next"][0] if mt["next"] else None, "next_approx": bool(mt.get("approx")),
            "last_meeting": last, "meetings_error": mt.get("error"),
            # the BIS series ends before the latest decision: the rate shown may be the one from before it
            "pending_decision": last if last and rate_date and last >= rate_date else None,
            "page": cbfeeds.FEEDS[code][3]}


def _blocks(areas: list[str]):
    rates, m_rates = _safe(lambda: macrofetch.policy_rates(areas))
    prices, m_cpi = _safe(lambda: macrofetch.cpi(areas))
    assets, m_assets = _safe(lambda: macrofetch.assets(areas))
    return (rates, prices, assets), {"rates": m_rates, "cpi": m_cpi, "assets": m_assets}


def h_overview(q):
    today = macrofetch._today()
    areas = [b[0] for b in BANKS.values()]
    (rates, prices, assets), sources = _blocks(areas)
    return {"as_of": today.isoformat(), "banks": [bank_row(c, today, rates, prices, assets) for c in BANKS],
            "sources": sources, "targets_as_of": countryref.TARGETS_AS_OF, "notes": NOTES,
            "fixture": config.MODE == "fixtures"}


def _reserves(iso3: str, year: int) -> tuple[list[dict], dict]:
    if config.MODE == "fixtures":
        months = macrofetch._months(24, macrofetch._today() - timedelta(days=60))
        return [{"month": m, "fx_usd_bn": 100.0 + i, "gold_usd_bn": 20.0 + i / 2} for i, m in enumerate(months)], {
            "source": fixtures.SOURCE, "url": None, "ingested_at": None, "stale": False}
    data, ingested, stale = cached(f"cbrt:res:{iso3}:{year - 3}", 24 * 3600, lambda: fxsurveys.reserves(iso3, year - 3))
    fx, gold = data.get("RXF11_REVS") or {}, data.get("RGOLDNV_REVS") or {}
    rows = [{"month": m, "fx_usd_bn": None if m not in fx else round(fx[m] / 1e9, 1),
             "gold_usd_bn": None if m not in gold else round(gold[m] / 1e9, 1)} for m in sorted(set(fx) | set(gold))]
    return rows[-36:], {"source": fxsurveys.IMF, "url": fxsurveys.IL_PAGE, "ingested_at": ingested, "stale": stale}


def _releases(code: str, today: date) -> tuple[list[dict], dict]:
    page = cbfeeds.FEEDS[code][3]
    if config.MODE == "fixtures":
        return [{"title": f"{code} decisão de política monetária (exemplo) / monetary policy decision (sample)",
                 "url": page, "date": (today - timedelta(days=20 + 45 * i)).isoformat()} for i in range(3)], {
            "source": fixtures.SOURCE, "url": page, "ingested_at": None, "stale": False}
    if code == "BCB":
        rows, ingested, stale = cached("cal:copom-st", 6 * 3600, lambda: bcb_site.statements(12))
        items = [{"title": r["title"], "url": bcb_site.URL, "date": r["date"]} for r in rows[:6]]
        return items, {"source": "BCB", "url": page, "ingested_at": ingested, "stale": stale}
    items, ingested, stale = cbfeeds.releases(code)
    return items, {"source": cbfeeds.FEEDS[code][0], "url": page, "ingested_at": ingested, "stale": stale}


def h_bank(q, word):
    code = resolve(word)
    if not code:
        raise ValueError(f"banco central desconhecido: {word} (use {', '.join(BANKS)}) / unknown central bank: {word}")
    today = macrofetch._today()
    area, iso3 = BANKS[code][0], BANKS[code][1]
    areas = [b[0] for b in BANKS.values()]  # the same request as the overview, so one cache entry serves both
    (rates, prices, assets), sources = _blocks(areas)
    reserves, sources["reserves"] = _safe(lambda: _reserves(iso3, today.year))
    releases, sources["releases"] = _safe(lambda: _releases(code, today))
    r = (rates or {}).get(area)
    series = (prices or {}).get(area) or {}
    total = (assets or {}).get(area) or {}
    return {"as_of": today.isoformat(), "bank": bank_row(code, today, rates, prices, assets),
            "history": (r["changes"] + [r["last"]]) if r else [],
            "cpi_series": [[m, round(series[m], 2)] for m in sorted(series)[-36:]],
            "assets_series": [[m, round(total["XDC"][m], 1)] for m in sorted(total.get("XDC") or {})[-60:]],
            "reserves": reserves or [], "meetings": meetings(code, today), "releases": releases or [],
            "sources": sources, "targets_as_of": countryref.TARGETS_AS_OF, "notes": NOTES,
            "fixture": config.MODE == "fixtures"}


ROUTES_GET = [(r"^/api/cbrt$", h_overview), (r"^/api/cbrt/([A-Za-z]+)$", h_bank)]
