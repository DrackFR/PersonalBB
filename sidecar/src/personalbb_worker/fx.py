"""CROSS (FXC): cross-rate matrix and daily fixings from one official source at a time.

PTAX = BCB closing bulletin (≈13:10 BRT, BRL per unit of currency); ECB = euro reference rates
(≈14:10 CET, units of currency per EUR). A matrix never mixes the two (blueprint "FX alignment"): every
cell is value(row) / value(column) on the same fixing date, i.e. how many units of the column currency
one unit of the row currency buys.
"""

import math
import random
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

from . import config, fixtures, store
from .calendar_br import is_business_day
from .kvcache import cached
from .net import SourceError, now_iso
from .sources import bcb_olinda, ecb

ECB_CCYS = ["AUD", "BRL", "CAD", "CHF", "CNY", "CZK", "DKK", "GBP", "HKD", "HUF", "IDR", "ILS", "INR", "ISK", "JPY",
            "KRW", "MXN", "MYR", "NOK", "NZD", "PHP", "PLN", "RON", "SEK", "SGD", "THB", "TRY", "USD", "ZAR"]
SOURCES = {
    "PTAX": {"pivot": "BRL", "label": "BCB PTAX", "fixing": "PTAX fechamento ≈13:10 BRT", "url": bcb_olinda.URL_PTAX,
             "ccys": ["BRL", *bcb_olinda.PTAX_CCYS]},
    "ECB": {"pivot": "EUR", "label": "ECB", "fixing": "BCE referência ≈14:10 CET", "url": ecb.URL, "ccys": ["EUR", *ECB_CCYS]},
}
DEFAULT = {"PTAX": ["BRL", "USD", "EUR", "GBP", "JPY", "CHF", "CAD", "AUD"],
           "ECB": ["EUR", "USD", "BRL", "GBP", "JPY", "CHF", "CNY", "MXN", "CAD", "AUD"]}
SIDES = ("ask", "bid", "mid")
TTL = 15 * 60
HIST_TTL = 6 * 3600
WINDOW = 14  # calendar days fetched to find the last two fixing dates

# Fixture levels: BRL per unit (synthetic, labelled FIXTURE).
_FIX_BRL = {"USD": 5.30, "EUR": 5.90, "GBP": 6.80, "JPY": 0.035, "CHF": 6.40, "CAD": 3.80, "AUD": 3.45, "DKK": 0.79,
            "NOK": 0.50, "SEK": 0.55, "CNY": 0.74, "MXN": 0.29}


def side_value(b: dict, side: str) -> float | None:
    if side == "mid":
        return (b["bid"] + b["ask"]) / 2 if b.get("bid") is not None and b.get("ask") is not None else None
    return b.get(side)


def cross(values: dict[str, float], ccys: list[str]) -> list[list[float | None]]:
    """values[c] = price of one unit of c in the pivot currency (pivot = 1)."""
    return [[values[a] / values[b] if values.get(a) and values.get(b) else None for b in ccys] for a in ccys]


def fixing_dates(by_date: dict[str, dict[str, float]], n: int) -> list[str]:
    """Dates whose fixings cover at least 80% of the requested currencies, newest first."""
    need = max(1, math.ceil(0.8 * n))
    return sorted((d for d, v in by_date.items() if len(v) >= need), reverse=True)


# ------------------------------------------------------------------ sources → {date: {ccy: value in pivot}}

def _ptax(ccys: list[str], end: date, side: str) -> dict:
    start = end - timedelta(days=WINDOW)
    today = end >= date.today()

    def one(c):
        key = f"ptax:{c}:recent" if today else f"ptax:{c}:{end.isoformat()}"
        try:
            return c, cached(key, TTL if today else 30 * 86400, lambda: bcb_olinda.ptax(c, start, end)), None
        except SourceError as e:
            return c, None, str(e)

    out = {"by_date": {}, "bulletins": {}, "names": dict(bcb_olinda.PTAX_CCYS), "errors": {}, "stale": False, "ingested_at": None}
    stamps = []
    store.db()  # a fresh database switches to WAL here, not in four threads at once
    with ThreadPoolExecutor(max_workers=4) as pool:
        for c, hit, err in pool.map(one, [c for c in ccys if c != "BRL"]):
            if err:
                out["errors"][c] = err
                continue
            rows, ingested, stale = hit
            stamps.append(ingested)
            out["stale"] |= stale
            out["bulletins"][c] = rows
            for b in rows:
                if b["type"] == "CLOSE" and (v := side_value(b, side)) is not None:
                    out["by_date"].setdefault(b["date"], {})[c] = v
    for v in out["by_date"].values():
        v["BRL"] = 1.0
    out["ingested_at"] = min(stamps, default=None)
    return out


def _ecb(ccys: list[str], end: date) -> dict:
    start = end - timedelta(days=WINDOW)
    want = sorted(c for c in ccys if c != "EUR")
    today = end >= date.today()
    key = f"ecb:{'+'.join(want)}:{'recent' if today else end.isoformat()}"
    (rates, names), ingested, stale = cached(key, TTL if today else 30 * 86400, lambda: ecb.rates(want, start, end))
    by_date: dict[str, dict[str, float]] = {}
    for c, obs in rates.items():
        for d, r in obs.items():
            if r:
                by_date.setdefault(d, {})[c] = 1 / r  # EUR per unit
    for v in by_date.values():
        v["EUR"] = 1.0
    return {"by_date": by_date, "bulletins": {}, "names": names, "ingested_at": ingested, "stale": stale,
            "errors": {c: "sem taxa de referência no período" for c in want if c not in rates}}


def _fixture(src: str, ccys: list[str], end: date) -> dict:
    pivot = SOURCES[src]["pivot"]
    by_date: dict[str, dict[str, float]] = {}
    d = end - timedelta(days=WINDOW)
    while d <= end:
        if is_business_day(d):
            rng = random.Random(d.isoformat())
            brl = {c: v * math.exp(rng.gauss(0, 0.006)) for c, v in _FIX_BRL.items()}
            brl["BRL"] = 1.0
            by_date[d.isoformat()] = {c: brl[c] / brl[pivot] for c in ccys if c in brl}
        d += timedelta(days=1)
    return {"by_date": by_date, "bulletins": {}, "names": {}, "ingested_at": None, "stale": False, "errors": {}}


# ------------------------------------------------------------------ handler

def matrix(src: str, ccys: list[str], end: date, side: str = "ask") -> dict:
    spec = SOURCES[src]
    fixture = config.MODE == "fixtures"
    got = _fixture(src, ccys, end) if fixture else _ptax(ccys, end, side) if src == "PTAX" else _ecb(ccys, end)
    by_date, errors = got["by_date"], got["errors"]
    dates = fixing_dates(by_date, len(ccys))
    if not dates:
        if errors and len(errors) >= len(ccys) - 1:
            raise SourceError(spec["label"], "; ".join(sorted(set(errors.values()))))
        raise LookupError(f"sem fixings {src} até {end.isoformat()} / no {src} fixings up to {end.isoformat()}")
    day, prev = dates[0], (dates[1] if len(dates) > 1 else None)
    now, before = by_date[day], (by_date[prev] if prev else {})
    names = {**got["names"], **bcb_olinda.PTAX_CCYS, "BRL": "Real", "EUR": "Euro"}
    fix = []
    for c in ccys:
        if c == spec["pivot"]:
            continue
        row = {"ccy": c, "name": names.get(c, c), "date": day if c in now else None,
               "value": now.get(c), "prev": before.get(c),
               "chg": now[c] / before[c] - 1 if c in now and before.get(c) else None}
        if src == "PTAX":
            bulls = [b for b in got["bulletins"].get(c, []) if b["date"] == day]
            close = next((b for b in reversed(bulls) if b["type"] == "CLOSE"), None)
            row.update(bulletins=[{k: b[k] for k in ("type", "time", "bid", "ask")} for b in bulls])
            if close:
                row.update(time=close["time"], bid=close["bid"], ask=close["ask"], par_bid=close["par_bid"], par_ask=close["par_ask"])
        elif c in now:
            row.update(rate=1 / now[c], rate_prev=1 / before[c] if before.get(c) else None)
        fix.append(row)
    return {
        "source": src, "source_label": fixtures.SOURCE if fixture else spec["label"], "pivot": spec["pivot"], "side": side,
        "fixing": spec["fixing"], "url": spec["url"], "ccys": ccys, "names": {c: names.get(c, c) for c in ccys},
        "date": day, "prev_date": prev, "matrix": cross(now, ccys), "prev_matrix": cross(before, ccys) if prev else None,
        "missing": [c for c in ccys if c not in now], "fixings": fix, "ingested_at": got["ingested_at"], "stale": got["stale"],
        "errors": errors, "fixture": fixture,
    }


def h_cross(q):
    src = (q.get("source") or "PTAX").upper()
    if src not in SOURCES:
        raise ValueError("source must be PTAX or ECB")
    side = (q.get("side") or "ask").lower()
    if side not in SIDES:
        raise ValueError(f"side must be one of {SIDES}")
    ccys = list(dict.fromkeys(c.strip().upper() for c in (q.get("ccys") or "").split(",") if c.strip())) or DEFAULT[src]
    bad = [c for c in ccys if c not in SOURCES[src]["ccys"]]
    if bad:
        raise ValueError(f"{', '.join(bad)}: sem fixing {src}. Disponíveis: {' '.join(SOURCES[src]['ccys'])} / {', '.join(bad)}: no {src} fixing. Available: {' '.join(SOURCES[src]['ccys'])}")
    if len(ccys) < 2:
        raise ValueError("informe pelo menos 2 moedas / provide at least 2 currencies")
    end = date.fromisoformat(q["date"]) if q.get("date") else date.today()
    return matrix(src, ccys, min(end, date.today()), side)


# ------------------------------------------------------------------ history for SERIES PTAX:<CCY> / ECB:<CCY>

def series(src: str, ccy: str, years: int) -> dict:
    ccy = ccy.upper()
    sid = f"{src}:{ccy}"
    if src == "PTAX" and ccy not in bcb_olinda.PTAX_CCYS:
        raise ValueError(f"PTAX: {ccy} sem fixing. Disponíveis: {' '.join(bcb_olinda.PTAX_CCYS)} / PTAX: {ccy} has no fixing. Available: {' '.join(bcb_olinda.PTAX_CCYS)}")
    if src == "ECB" and ccy not in ECB_CCYS:
        raise ValueError(f"ECB: {ccy} sem taxa de referência. Disponíveis: {' '.join(ECB_CCYS)} / ECB: {ccy} has no reference rate. Available: {' '.join(ECB_CCYS)}")
    key = store.kv_get(f"fxh:{sid}")  # "epoch|ingested|years"
    parts = key.split("|") if key else None
    stale, error = False, None
    if not parts or time.time() - float(parts[0]) > HIST_TTL or int(parts[2]) < years:
        start = date.today() - timedelta(days=365 * years)
        try:
            if src == "PTAX":
                obs = [(b["date"], b["ask"]) for b in bcb_olinda.ptax(ccy, start, date.today(), closing_only=True)]
            else:
                obs = list(ecb.rates([ccy], start)[0].get(ccy, {}).items())
            ingested = now_iso()
            conn = store.db()
            conn.executemany("INSERT OR REPLACE INTO macro_obs VALUES (?,?,?,?,?)",
                             [(sid, d, v, SOURCES[src]["label"], ingested) for d, v in obs])
            conn.commit()
            store.kv_set(f"fxh:{sid}", f"{time.time()}|{ingested}|{max(years, int(parts[2]) if parts else 0)}")
        except SourceError as e:
            stale, error = True, str(e)
    key = store.kv_get(f"fxh:{sid}")
    rows = store.rows("SELECT date, value FROM macro_obs WHERE series=? AND date>=? ORDER BY date",
                      (sid, (date.today() - timedelta(days=365 * years)).isoformat()))
    if src == "PTAX":
        label, unit = f"PTAX {ccy} venda (fechamento)", f"R$/{ccy}"
    else:
        label, unit = f"BCE: {ccy} por EUR (referência)", f"{ccy}/EUR"
    return {"id": sid, "label": label, "unit": unit, "freq": "D", "obs": rows, "source": SOURCES[src]["label"],
            "url": SOURCES[src]["url"], "ingested_at": key.split("|")[1] if key else None, "stale": stale, "error": error}


ROUTES_GET = [
    (r"^/api/fx/cross$", h_cross),
]
