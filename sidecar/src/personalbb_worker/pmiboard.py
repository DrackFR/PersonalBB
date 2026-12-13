"""PMI board: the purchasing managers' surveys of every country the FXStreet calendar lists (docs/pmiboard.md).

Sources: the FXStreet economic calendar (sources/fxstreet_calendar.py; personal use only) publishes, for each release,
the value, the consensus and the previous value of S&P Global, HCOB, RatingDog (formerly Caixin), HSBC, Jibun Bank and
other private surveys, of China's NBS and of the US ISM. One call covers the last 190 days and the next 45.

Computed here: change from the previous release, surprise (actual − consensus), side of the neutral line (50, or 0 for
the Australian Ai Group indices) and, per kind of survey, how many economies are above the line. Missing values stay
null. Fixtures mode: synthetic, labelled FIXTURE.

Routes: GET /api/pmi, GET /api/pmi/history?id=<FXStreet event id>.
"""
from __future__ import annotations

from datetime import date, timedelta

from . import config, fixtures
from .kvcache import cached
from .net import SourceError, get_json
from .sources import fxstreet_calendar as fxs

TTL = 3 * 3600
BACK, AHEAD = 190, 45
ACTIVITY_CATEGORY = "24127f3b-edce-4dc4-afdf-0b3bd8a964be"  # "Economic Activity"
KINDS = ("manufacturing", "services", "composite", "non-manufacturing", "construction", "headline")
# surveys whose neutral line is 0 instead of 50
ZERO_BASED = ("Ai Group",)
NOTES = [
    "Acima de 50 = expansão, abaixo = contração (Ai Group: linha em 0). Variação e surpresa são calculadas. / "
    "Above 50 = expansion, below = contraction (Ai Group: line at 0). Change and surprise are computed.",
    "Pesquisas privadas (S&P Global, HCOB, RatingDog etc.) como divulgadas no calendário FXStreet; uso pessoal. / "
    "Private surveys (S&P Global, HCOB, RatingDog and others) as released in the FXStreet calendar; personal use.",
]


def is_pmi(title: str) -> bool:
    return "PMI" in title or "Purchasing Managers" in title


def kind_of(title: str) -> str:
    low = title.lower()
    if "composite" in low:
        return "composite"
    if "non-manufacturing" in low:
        return "non-manufacturing"
    if "manufacturing" in low:
        return "manufacturing"
    if "services" in low:
        return "services"
    if "construction" in low:
        return "construction"
    return "headline"


def publisher(title: str) -> str:
    """'S&P Global Manufacturing PMI' -> 'S&P Global'; 'ISM Services PMI' -> 'ISM'."""
    for name in ("S&P Global", "HCOB", "RatingDog", "HSBC", "Jibun Bank", "ISM", "NBS", "AIB", "Nevi", "UniCredit",
                 "Ai Group", "Ivey", "SVME", "HALPIM", "Business NZ", "Riyad Bank", "Chicago"):
        if name in title:
            return name
    return title.split(" PMI")[0]


def _value(cell) -> float | None:
    return None if not cell else cell.get("value")


def _diff(a, b) -> float | None:
    return None if a is None or b is None else round(a - b, 2)


def series_row(rows: list[dict], today: str) -> dict | None:
    """One board row from every calendar row of one indicator (None when it has neither a release nor a date ahead)."""
    rows = sorted(rows, key=lambda r: r["date"])
    released = [r for r in rows if _value(r.get("actual")) is not None]
    ahead = [r for r in rows if r["date"] >= today and _value(r.get("actual")) is None]
    if not released and not ahead:
        return None
    head = released[-1] if released else ahead[0]
    title = head["title"]
    base = 0 if any(z in title for z in ZERO_BASED) else 50
    last = released[-1] if released else None
    actual = _value(last["actual"]) if last else None
    previous = _value((last or {}).get("revised")) if last else None
    if previous is None and last:
        previous = _value(last.get("previous"))
    consensus = _value(last.get("consensus")) if last else None
    return {
        "id": head["event_id"], "country": head["country"], "title": title, "kind": kind_of(title),
        "publisher": publisher(title), "baseline": base,
        "date": last["date"] if last else None, "period": last.get("period_label") if last else None,
        "preliminary": bool(last and last.get("preliminary")), "actual": actual, "previous": previous,
        "consensus": consensus, "change": _diff(actual, previous), "surprise": _diff(actual, consensus),
        "expanding": None if actual is None else actual > base,
        "next_date": ahead[0]["date"] if ahead else None, "next_consensus": _value(ahead[0].get("consensus")) if ahead else None,
        "trend": [[r["date"], _value(r["actual"])] for r in released[-8:]],
    }


def board(rows: list[dict], today: date) -> list[dict]:
    groups: dict[str, list[dict]] = {}
    for r in rows:
        if r.get("event_id") and is_pmi(r["title"]):
            groups.setdefault(r["event_id"], []).append(r)
    out = [x for x in (series_row(g, today.isoformat()) for g in groups.values()) if x]
    out.sort(key=lambda x: (KINDS.index(x["kind"]), x["country"], x["title"]))
    return out


def breadth(rows: list[dict]) -> list[dict]:
    """Per kind, one economy once (its first series of that kind): how many are above the neutral line, how many rose."""
    out = []
    for kind in ("manufacturing", "services", "composite"):
        seen: dict[str, dict] = {}
        for r in rows:
            if r["kind"] == kind and r["actual"] is not None and r["baseline"] == 50 and r["publisher"] not in ("ISM", "NBS"):
                seen.setdefault(r["country"], r)
        if not seen:
            continue
        vals = list(seen.values())
        out.append({"kind": kind, "economies": len(vals), "expanding": sum(1 for r in vals if r["expanding"]),
                    "rising": sum(1 for r in vals if (r["change"] or 0) > 0),
                    "mean": round(sum(r["actual"] for r in vals) / len(vals), 2)})
    return out


def _fixture_rows(today: date) -> list[dict]:
    out = []
    for i, (cc, name) in enumerate((("US", "ISM Manufacturing PMI"), ("US", "S&P Global Services PMI"),
                                    ("EU", "HCOB Manufacturing PMI"), ("CN", "RatingDog Manufacturing PMI"),
                                    ("BR", "S&P Global Manufacturing PMI"))):
        for k in range(3, -1, -1):
            day = today - timedelta(days=30 * k + 5) if k else today + timedelta(days=20)
            value = None if not k else 49.0 + i + (3 - k) * 0.4
            out.append({"event_id": f"00000000-0000-0000-0000-00000000000{i}", "country": cc, "title": name,
                        "date": day.isoformat(), "period_label": None, "preliminary": False,
                        "actual": None if value is None else {"value": round(value, 1)},
                        "consensus": {"value": 49.5 + i}, "previous": {"value": 48.8 + i}, "revised": None})
    return out


def _calendar(today: date) -> tuple[list[dict], dict]:
    if config.MODE == "fixtures":
        return board(_fixture_rows(today), today), {"source": fixtures.SOURCE, "url": None, "ingested_at": None,
                                                    "stale": False}

    def fetch():
        levels = "&".join(f"volatilities={v}" for v in fxs.VOLATILITIES)
        url = (f"{fxs.API}/eventDates/{today - timedelta(days=BACK)}T00:00:00Z/{today + timedelta(days=AHEAD)}T23:59:59Z?"
               f"{levels}&categories={ACTIVITY_CATEGORY}")
        rows = board(fxs.parse(get_json(url, fxs.SOURCE, headers=fxs.HEADERS, timeout=45)), today)
        if not rows:
            raise SourceError(fxs.SOURCE, "calendário sem PMIs / calendar without PMI releases")
        return rows

    rows, ingested, stale = cached(f"pmi:board:{today}", TTL, fetch)
    return rows, {"source": fxs.SOURCE, "url": fxs.URL, "ingested_at": ingested, "stale": stale}


def _today() -> date:
    return date.today()


def h_board(q):
    today = _today()
    rows, meta = _calendar(today)
    return {"as_of": today.isoformat(), "rows": rows, "breadth": breadth(rows), "notes": NOTES, **meta,
            "fixture": config.MODE == "fixtures"}


def h_history(q):
    event_id = str(q.get("id") or "").strip().lower()
    if not event_id:
        raise ValueError("informe id=<indicador> / pass id=<indicator>")
    if config.MODE == "fixtures":
        rows = [r for r in _fixture_rows(_today()) if r["event_id"] == event_id and r["actual"]]
        return {"id": event_id, "title": rows[0]["title"] if rows else None, "country": rows[0]["country"] if rows else None,
                "rows": [{"date": r["date"], "actual": r["actual"]["value"], "consensus": r["consensus"]["value"],
                          "previous": r["previous"]["value"], "preliminary": False} for r in rows],
                "source": fixtures.SOURCE, "url": None, "ingested_at": None, "stale": False, "fixture": True}
    fxs._check_id(event_id)

    def fetch():
        meta = fxs.meta(event_id)
        rows = [{k: r[k] for k in ("date", "actual", "consensus", "previous", "preliminary")}
                for r in fxs.history(event_id) if r["actual"] is not None]
        return {"title": meta["title"], "country": meta["country"], "agency": meta["agency"],
                "agency_url": meta["agency_url"], "description": meta["description"], "rows": rows[-240:]}

    data, ingested, stale = cached(f"pmi:hist:{event_id}", TTL * 2, fetch)
    return {"id": event_id, **data, "source": fxs.SOURCE, "url": fxs.URL, "ingested_at": ingested, "stale": stale,
            "fixture": False}


ROUTES_GET = [(r"^/api/pmi$", h_board), (r"^/api/pmi/history$", h_history)]
