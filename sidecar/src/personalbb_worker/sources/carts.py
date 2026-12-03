"""Chicago Fed CARTS (Advance Retail Trade Summary): weekly and monthly nowcast of US retail and food services sales
excluding autos, keyless (checked live 2026-12-03).

The files feed chicagofed.org's own CARTS page and are undocumented: the JSON manifest at data.chicagofed.org lists
them (key retailAndFoodServicesSalesExAutoCsvCsv), so the sales CSV is found through it and guarded by a canary.
FRED's CARTS series (the same weekly values, rounded) is the documented fallback.

Sales CSV: Date (MM/DD/YYYY), "Weekly Index of Retail Trade", "MRTS & MARTS", "Projection for MARTS"; US$ millions,
seasonally adjusted, at a monthly rate. The weekly index covers the seven days ending on the 7th, 14th, 21st and 28th
of each month; its mean over a month equals the Census monthly level (MARTS/MRTS) for the months Census had published
at release time, and the CARTS projection for the month being nowcast (checked: Oct-2026 projection 610,947 = mean
of the four weeks; y/y +7.88 % as in the Chicago Fed's own chart). Inputs: Census, card-transaction panels, foot
traffic, sentiment and prices; aggregate only, no category split.

Chicago Fed copyright (FRED flags CARTS as copyrighted): personal use with citation, no redistribution.
"""

import csv
import io
import random
import re
from datetime import date, timedelta

from .. import config, fixtures, net
from ..kvcache import cached
from ..net import SourceError

SOURCE = "Chicago Fed"
MANIFEST = "https://data.chicagofed.org/cfed-drm-chicago/CARTS"
SALES_CSV = "https://api.data.chicagofed.org/CARTS/retail-and-food-services-sales-ex-auto-csv.csv"  # used when the manifest lacks the key
PAGE = "https://www.chicagofed.org/research/data/carts/current-data"
FRED_ID = "CARTS"
FRED_URL = "https://fred.stlouisfed.org/series/CARTS"
TTL = 12 * 3600
MIN_GAP = 1.0
net.MIN_INTERVAL.setdefault(SOURCE, MIN_GAP)
WEEK_DAYS = (7, 14, 21, 28)
KEY = "spend:carts:v1"


def _month_end(ym: str) -> str:
    y, m = int(ym[:4]), int(ym[5:7])
    nxt = date(y + (m == 12), m % 12 + 1, 1)
    return (nxt - timedelta(days=1)).isoformat()


def _num(s) -> float | None:
    s = str(s or "").strip()
    if s in ("", "NA", "N/A", "."):
        return None
    try:
        return float(s.replace(",", ""))
    except ValueError:
        return None


def sales_url(manifest) -> str | None:
    """Pure: the sales CSV link of the data.chicagofed.org manifest ({"data": {key: url}}), else None."""
    data = manifest.get("data") if isinstance(manifest, dict) else None
    if not isinstance(data, dict):
        return None
    for k, v in data.items():
        flat = re.sub(r"[^a-z]", "", str(k).lower())
        if isinstance(v, str) and v.startswith("https://") and "salesexauto" in flat and v.lower().endswith(".csv"):
            return v
    for v in data.values():
        if isinstance(v, str) and v.lower().endswith("sales-ex-auto-csv.csv"):
            return v
    return None


def parse_sales(text: str) -> dict:
    """Pure: the CARTS sales CSV -> {"weekly": [[YYYY-MM-DD, $M]], "census": {YYYY-MM: $M}, "projection": {YYYY-MM: $M}}.
    A changed header or an empty file is a SourceError (kvcache then serves the previous copy)."""
    rows = list(csv.reader(io.StringIO(text.lstrip("﻿"))))
    if not rows:
        raise SourceError(SOURCE, "CSV do CARTS vazio / empty CARTS CSV")
    head = [h.strip().lower() for h in rows[0]]
    try:
        i_date = head.index("date")
        i_week = next(i for i, h in enumerate(head) if h.startswith("weekly index"))
    except (ValueError, StopIteration):
        raise SourceError(SOURCE, f"cabeçalho do CARTS mudou: {rows[0][:4]} / CARTS header changed") from None
    i_census = next((i for i, h in enumerate(head) if "mrts" in h and "projection" not in h), None)
    i_proj = next((i for i, h in enumerate(head) if h.startswith("projection")), None)
    weekly, census, projection = {}, {}, {}
    for r in rows[1:]:
        if len(r) <= max(i_date, i_week):
            continue
        m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", r[i_date].strip())
        if not m:
            continue
        d = f"{m.group(3)}-{int(m.group(1)):02d}-{int(m.group(2)):02d}"
        if (w := _num(r[i_week])) is not None:
            weekly[d] = w
        if i_census is not None and len(r) > i_census and (c := _num(r[i_census])) is not None:
            census[d[:7]] = c
        if i_proj is not None and len(r) > i_proj and (p := _num(r[i_proj])) is not None:
            projection[d[:7]] = p
    if not weekly:
        raise SourceError(SOURCE, "CSV do CARTS sem semanas / CARTS CSV without weeks")
    return {"weekly": [[d, weekly[d]] for d in sorted(weekly)], "census": census, "projection": projection}


parse = parse_sales  # the pure parse() every source module offers (docs/altd.md section 0)


def monthly_from(weekly: list, census: dict | None = None, projection: dict | None = None) -> tuple[list, str | None]:
    """Pure: monthly points [[month end, $M]] and the first nowcast month end.

    A month's value is the Census level when CARTS carries it, else the CARTS projection, else the mean of its four
    weekly values (7th/14th/21st/28th); a month with fewer weeks and no published value is left out. Without Census
    information (FRED fallback) only the last month counts as nowcast."""
    by: dict[str, list[float]] = {}
    for d, v in weekly:
        if v is not None:
            by.setdefault(d[:7], []).append(v)
    out, nowcast = [], []
    for ym in sorted(set(by) | set(census or {}) | set(projection or {})):
        if census and ym in census:
            v = census[ym]
        elif projection and ym in projection:
            v = projection[ym]
            nowcast.append(ym)
        elif len(by.get(ym, ())) >= len(WEEK_DAYS):
            v = sum(by[ym]) / len(by[ym])
            if census:
                nowcast.append(ym)
        else:
            continue
        out.append([_month_end(ym), round(v, 3)])
    if not census and out:
        nowcast = [out[-1][0][:7]]
    first = min(nowcast) if nowcast else None
    return out, (_month_end(first) if first else None)


def synthetic() -> dict:
    """Deterministic CARTS-shaped data (fixtures mode): four weeks a month from 2018 to the last complete month."""
    rng = random.Random("carts:synthetic")
    today = date.today()
    last = date(today.year, today.month, 1) - timedelta(days=1)
    level, weekly, y, m = 380000.0, [], 2018, 1
    while (y, m) <= (last.year, last.month):
        level *= 1 + rng.gauss(0.004, 0.006)
        weekly += [[f"{y:04d}-{m:02d}-{d:02d}", round(level * (1 + rng.gauss(0, 0.003)), 1)] for d in WEEK_DAYS]
        y, m = y + (m == 12), m % 12 + 1
    monthly, nowcast_from = monthly_from(weekly)
    return {"weekly": weekly, "monthly": monthly, "nowcast_from": nowcast_from, "origin": "fixture", "url": None,
            "fetched_at": None, "stale": False, "fixture": True, "source": fixtures.SOURCE}


def _primary() -> dict:
    """Manifest -> sales CSV -> parsed weekly + monthly (raises SourceError on any failure)."""
    try:
        url = sales_url(net.get_json(MANIFEST, SOURCE)) or SALES_CSV
    except (SourceError, ValueError):
        url = SALES_CSV  # the manifest is a convenience: the file's own URL has been stable
    got = parse_sales(net.get_bytes(url, SOURCE).decode("utf-8", "replace"))
    monthly, nowcast_from = monthly_from(got["weekly"], got["census"], got["projection"])
    return {"weekly": got["weekly"], "monthly": monthly, "nowcast_from": nowcast_from, "origin": "chicagofed", "url": url}


def _fred() -> dict:
    """Documented fallback: FRED's CARTS weekly series (same values, one decimal)."""
    from . import fred
    got = fred.series(FRED_ID, 10)
    if got.get("stale"):
        # FRED failed too and fred.series fell back on its own old copy: returned from here, kvcache would store it as
        # a fresh CARTS record over a newer one. Failing lets kvcache serve our previous record as stale instead.
        raise SourceError(SOURCE, f"FRED {FRED_ID} indisponível, só uma cópia antiga / unavailable, only an old copy"
                          + (f" ({got['error']})" if got.get("error") else ""))
    weekly = [[o["date"], float(o["value"])] for o in got.get("obs") or [] if o.get("value") is not None]
    if not weekly:
        raise SourceError(SOURCE, f"FRED {FRED_ID} sem observações / without observations: {got.get('error') or ''}".strip())
    monthly, nowcast_from = monthly_from(weekly)
    return {"weekly": weekly, "monthly": monthly, "nowcast_from": nowcast_from, "origin": "fred", "url": FRED_URL}


def _fetch() -> dict:
    try:
        return _primary()
    except SourceError as first:
        try:
            out = _fred()
        except SourceError as e:
            raise SourceError(SOURCE, f"{first}; fallback FRED: {e}") from None
        out["fallback_reason"] = str(first)[:200]
        return out


def data(force: bool = False) -> dict:
    """{"weekly", "monthly", "nowcast_from", "origin": "chicagofed"|"fred"|"fixture", "url", "fetched_at", "stale",
    "fixture", "source"}; cached 12 h in kv spend:carts:v1."""
    if config.MODE == "fixtures":  # first: every net call raises SourceError in fixtures mode
        return synthetic()
    got, fetched_at, stale = cached(KEY, 0 if force else TTL, _fetch)
    return {**got, "fetched_at": fetched_at, "stale": stale, "fixture": False,
            "source": "Chicago Fed CARTS" if got.get("origin") == "chicagofed" else "FRED (Chicago Fed CARTS)"}


def check(got: dict) -> str:
    """Pure canary check of the Chicago Fed file: weeks end on the 7th/14th/21st/28th, ascending, positive."""
    weekly = got.get("weekly") if isinstance(got, dict) else None
    if not isinstance(weekly, list) or len(weekly) < 52:
        raise AssertionError(f"CARTS com só {len(weekly) if isinstance(weekly, list) else 0} semanas")
    dates = [d for d, _ in weekly]
    if dates != sorted(set(dates)):
        raise AssertionError("semanas do CARTS fora de ordem ou repetidas")
    if any(int(d[8:10]) not in WEEK_DAYS for d in dates[-8:]):
        raise AssertionError(f"semanas do CARTS não terminam mais em 7/14/21/28: {dates[-4:]}")
    last = weekly[-1]
    if not (isinstance(last[1], float) and last[1] > 0):
        raise AssertionError(f"última semana inválida: {last}")
    if not got.get("monthly"):
        raise AssertionError("CARTS sem meses")
    return f"{len(weekly)} semanas, última {last[0]} (US$ {last[1]:,.0f} mi/mês); mensal até {got['monthly'][-1][0][:7]}"


def test() -> str:
    """One live read of the Chicago Fed file (no FRED fallback: the canary watches the unofficial file)."""
    return check(_primary())
