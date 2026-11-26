"""ENTSOG Transparency Platform — daily (and hourly) physical gas flows at the European interconnection points, LNG
terminals, production and storage entries. Keyless REST API, checked live 2026-11-25:

  https://transparency.entsog.eu/api/v1/operationalData.json?indicator=Physical Flow&periodType=day&from=&to=
      &pointDirection=<operatorKey><pointKey><direction>,…   (a comma-separated list is accepted)

A *leg* here is that lower-case id ("it-tso-0001itp-00093entry" = Snam, Mazara del Vallo, entry). Values are kWh per gas
day (06:00-06:00 CET), published from ~D+1 and provisional until confirmed; a missing value stays missing (None), never 0.
MCM/d = kWh / 1e6 / 10.55 (a single gross calorific value of 10.55 kWh/m3: an approximation, said wherever it is shown).

Several operators publish the same physical flow (Dornum appears under three, virtual points repeat their members): the
pages of gasflows.py name the legs they add, one per physical flow, instead of summing everything.
"""

import re
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

from .. import store
from ..net import SourceError, get_json

SOURCE = "ENTSOG"
API = "https://transparency.entsog.eu/api/v1/operationalData.json"
PAGE = "https://transparency.entsog.eu/"
GCV = 10.55          # kWh per m3 (gross calorific value) used for MCM/d
CHUNK = 45           # legs per request (the URL stays under ~2 kB)
WORKERS = 3
LEG = re.compile(r"^[a-z]{2}-tso-\d{4}[a-z]{3}-\d{5}(?:entry|exit)$")


def mcm(kwh: float | None) -> float | None:
    return None if kwh is None else kwh / 1e6 / GCV


def _url(legs: list[str], start: str, end: str, period: str) -> str:
    q = {"limit": "-1", "indicator": "Physical Flow", "periodType": period, "from": start, "to": end, "timezone": "CET",
         "pointDirection": ",".join(legs)}
    return f"{API}?{urllib.parse.urlencode(q, quote_via=urllib.parse.quote)}"


def parse(d, period: str = "day") -> dict[str, dict[str, list]]:
    """operationalData → {leg: {period: [kWh, confirmed?, label]}}; a repeated row keeps the latest update."""
    rows = d.get("operationalData") if isinstance(d, dict) else None
    if rows is None:
        raise SourceError(SOURCE, "resposta sem operationalData / response without operationalData")
    out: dict[str, dict[str, list]] = {}
    stamp: dict[tuple, str] = {}
    for r in rows:
        leg = f"{r.get('operatorKey')}{r.get('pointKey')}{r.get('directionKey')}".lower()
        when = str(r.get("periodFrom") or "")[: 10 if period == "day" else 16]
        v = r.get("value")
        if not when or not isinstance(v, (int, float)) or isinstance(v, bool):
            continue
        upd = str(r.get("lastUpdateDateTime") or "")
        if stamp.get((leg, when), "") > upd:
            continue
        stamp[(leg, when)] = upd
        out.setdefault(leg, {})[when] = [float(v), str(r.get("flowStatus") or "").lower() == "confirmed",
                                         f"{r.get('pointLabel') or r.get('pointKey')} · {r.get('operatorLabel') or r.get('operatorKey')}"]
    return out


def _get(legs: list[str], start: str, end: str, period: str) -> dict:
    try:  # a pool thread: its own store connection, closed when done
        try:
            return parse(get_json(_url(legs, start, end, period), SOURCE, timeout=60, headers={"Accept-Encoding": "gzip"}), period)
        except SourceError as e:
            if e.status == 404:  # "No result found": the platform's answer when no row matches
                return {}
            raise
    finally:
        store.close()


def flows(legs, start: date, end: date, period: str = "day") -> dict[str, dict[str, list]]:
    """Rows of the legs between two dates (inclusive). One failed chunk fails the call: a partial sum would be wrong."""
    ids = sorted(set(legs))
    bad = [x for x in ids if not LEG.match(x)]
    if bad:
        raise ValueError(f"ponto ENTSOG inválido: {bad[0]} / invalid ENTSOG point: {bad[0]}")
    chunks = [ids[i:i + CHUNK] for i in range(0, len(ids), CHUNK)]
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        parts = list(pool.map(lambda c: _get(c, start.isoformat(), end.isoformat(), period), chunks))
    out: dict = {}
    for p in parts:
        out.update(p)
    return out


def storage_rows(d) -> list[dict]:
    """Storage points of a full day's answer: [{country, point, label, operator, dir, kwh}] (non-null only)."""
    out = []
    for r in (d.get("operationalData") or []) if isinstance(d, dict) else []:
        v = r.get("value")
        if not str(r.get("pointKey") or "").startswith("UGS") or not isinstance(v, (int, float)):
            continue
        out.append({"country": str(r.get("operatorKey"))[:2], "point": r["pointKey"], "label": r.get("pointLabel"), "leg":
                    f"{r['operatorKey']}{r['pointKey']}{r['directionKey']}".lower(), "operator": r.get("operatorLabel"),
                    "dir": r.get("directionKey"), "kwh": float(v)})
    return out


def whole_day(day: date) -> dict:
    """Every point of one gas day (~1 MB)."""
    q = {"limit": "-1", "indicator": "Physical Flow", "periodType": "day", "from": day.isoformat(), "to": day.isoformat(), "timezone": "CET"}
    return get_json(f"{API}?{urllib.parse.urlencode(q, quote_via=urllib.parse.quote)}", SOURCE, timeout=60,
                    headers={"Accept-Encoding": "gzip"})


def test() -> str:
    end = date.today() - timedelta(days=2)
    got = flows(["it-tso-0001itp-00093entry"], end - timedelta(days=3), end)
    days = got.get("it-tso-0001itp-00093entry") or {}
    if not days:
        raise SourceError(SOURCE, "sem dados / no data")
    d = max(days)
    return f"Mazara del Vallo {mcm(days[d][0]):.1f} MCM/d em {d}"
