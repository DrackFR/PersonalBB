"""Multi-country BIS series shared by the central-bank and country panels (stats.bis.org, free, no key).

One request per dataset covers every country asked for, and the trimmed result is cached in kv:

* policy rates (WS_CBPOL, daily): only the changes and the last observation are kept
* consumer prices (WS_LONG_CPI, unit 771 = year-on-year %, monthly)
* central-bank total assets (WS_CBTA, monthly, national currency and US dollars, billions)
* dollar exchange rates (WS_XRU, daily, local currency per US dollar): last value and the previous year-end

Every function returns (data, meta) with meta = {source, url, ingested_at, stale}. A country the dataset does not
carry is simply absent (blank in the panels, never zero). In fixtures mode the series are synthetic and labelled.
"""
from __future__ import annotations

import json
from datetime import date, timedelta

from . import config, fixtures
from .kvcache import cached
from .net import SourceError, get_bytes
from .sources import bis, sdmx

PAGES = {"WS_CBPOL": "https://data.bis.org/topics/CBPOL", "WS_LONG_CPI": "https://data.bis.org/topics/CPI",
         "WS_CBTA": "https://data.bis.org/topics/CBTA", "WS_XRU": "https://data.bis.org/topics/XRU",
         "WS_EER": "https://data.bis.org/topics/EER"}
TTL = {"WS_CBPOL": 6 * 3600, "WS_LONG_CPI": 12 * 3600, "WS_CBTA": 24 * 3600, "WS_XRU": 6 * 3600, "WS_EER": 24 * 3600}
RATE_YEARS = 10


def _today() -> date:
    return date.today()


def _num(x) -> float | None:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if v == v else None  # BIS publishes "NaN" for days without a value


# ------------------------------------------------------------------ parsing (pure)

def parse_rates(msg: dict) -> dict[str, dict]:
    """WS_CBPOL message → {area: {"changes": [[date, rate]] (first observation, then each change), "last": [date, rate]}}."""
    out: dict[str, dict] = {}
    for s in sdmx.sdmx_series(msg):
        area = (s["dims"].get("REF_AREA") or ("", ""))[0]
        obs = sorted((p, v) for p, raw in s["obs"] if (v := _num(raw)) is not None)
        if not area or not obs:
            continue
        changes = [list(obs[0])]
        for d, v in obs[1:]:
            if v != changes[-1][1]:
                changes.append([d, v])
        out[area] = {"changes": changes, "last": list(obs[-1])}
    return out


def parse_monthly(msg: dict) -> dict[str, dict[str, float]]:
    """A monthly message with one series per area → {area: {"YYYY-MM": value}}."""
    out: dict[str, dict[str, float]] = {}
    for s in sdmx.sdmx_series(msg):
        area = (s["dims"].get("REF_AREA") or ("", ""))[0]
        obs = {p[:7]: v for p, raw in s["obs"] if (v := _num(raw)) is not None}
        if area and obs:
            out.setdefault(area, {}).update(obs)
    return out


def parse_assets(msg: dict) -> dict[str, dict]:
    """WS_CBTA message → {area: {"XDC": {"YYYY-MM": billions}, "USD": {...}, "ccy": code}}. The break-adjusted series
    (TRANSFORMATION "B") is preferred over the unadjusted one."""
    picked: dict[tuple[str, str], tuple[str, dict, str, str]] = {}
    for s in sdmx.sdmx_series(msg):
        dim = {k: v[0] for k, v in s["dims"].items()}
        area, unit, how = dim.get("REF_AREA"), dim.get("UNIT_MEASURE"), dim.get("TRANSFORMATION") or ""
        if not area or unit not in ("XDC", "USD"):
            continue
        mult = _num((s["attrs"].get("UNIT_MULT") or ("9", ""))[0])
        scale = 10 ** ((9 if mult is None else mult) - 9)
        obs = {p[:7]: v * scale for p, raw in s["obs"] if (v := _num(raw)) is not None}
        if not obs:
            continue
        old = picked.get((area, unit))
        # prefer "B", then the series that reaches furthest
        if old is None or (how == "B", max(obs)) > (old[0] == "B", max(old[1])):
            picked[(area, unit)] = (how, obs, dim.get("CURRENCY") or "", unit)
    out: dict[str, dict] = {}
    for (area, unit), (_, obs, ccy, _u) in picked.items():
        row = out.setdefault(area, {})
        row[unit] = obs
        if unit == "XDC" and ccy:
            row["ccy"] = ccy
    return out


def parse_fx(msg: dict, year: int) -> dict[str, dict]:
    """WS_XRU daily message → {area: {"last": [date, per USD], "ye": [date, per USD] (last of `year` − 1), "ccy"}}."""
    out: dict[str, dict] = {}
    for s in sdmx.sdmx_series(msg):
        dim = {k: v[0] for k, v in s["dims"].items()}
        area = dim.get("REF_AREA")
        obs = sorted((p, v) for p, raw in s["obs"] if (v := _num(raw)) is not None and v > 0)
        if not area or not obs:
            continue
        before = [o for o in obs if o[0][:4] < str(year)]
        row = {"last": list(obs[-1]), "ye": list(before[-1]) if before else None, "ccy": dim.get("CURRENCY")}
        if area not in out or row["last"][0] > out[area]["last"][0]:
            out[area] = row
    return out


# ------------------------------------------------------------------ fetch

def _message(flow: str, key: str, start: str) -> dict:
    raw = get_bytes(f"{bis.API}/data/{flow}/{key}/all?startPeriod={start}", bis.SOURCE, timeout=90, headers=bis.DATA_ACCEPT)
    try:
        return json.loads(raw.decode("utf-8"))
    except ValueError as e:
        raise SourceError(bis.SOURCE, "resposta ilegível / unreadable answer") from e


def _get(flow: str, key: str, start: str, parse) -> tuple[dict, dict]:
    def fetch():
        data = parse(_message(flow, key, start))
        if not data:
            raise SourceError(bis.SOURCE, f"{flow}: resposta sem séries / answer without series")
        return data

    data, ingested, stale = cached(f"mfx:{flow}:{key}:{start}", TTL[flow], fetch)
    return data, {"source": bis.SOURCE, "url": PAGES[flow], "ingested_at": ingested, "stale": stale}


def _fixture_meta() -> dict:
    return {"source": fixtures.SOURCE, "url": None, "ingested_at": None, "stale": False}


def _seed(area: str) -> int:
    return sum((i + 1) * ord(ch) for i, ch in enumerate(area))


def _months(n: int, end: date) -> list[str]:
    y, m = end.year, end.month
    out = []
    for _ in range(n):
        out.append(f"{y}-{m:02d}")
        m -= 1
        if not m:
            y, m = y - 1, 12
    return out[::-1]


def policy_rates(areas: list[str]) -> tuple[dict, dict]:
    areas = sorted(set(areas))
    if config.MODE == "fixtures":
        out = {}
        for a in areas:
            s, base = _seed(a), 1.0 + _seed(a) % 40 / 4
            start = _today() - timedelta(days=1100)
            changes = [[(start + timedelta(days=120 * i)).isoformat(), base + ((s + i) % 5 - 2) * 0.25] for i in range(9)]
            changes = [c for i, c in enumerate(changes) if i == 0 or c[1] != changes[i - 1][1]]
            out[a] = {"changes": changes, "last": [(_today() - timedelta(days=2)).isoformat(), changes[-1][1]]}
        return out, _fixture_meta()
    start = f"{_today().year - RATE_YEARS}-01-01"
    return _get("WS_CBPOL", "D." + "+".join(areas), start, parse_rates)


def cpi(areas: list[str]) -> tuple[dict, dict]:
    areas = sorted(set(areas))
    if config.MODE == "fixtures":
        months = _months(36, _today() - timedelta(days=45))
        return {a: {m: round(1.5 + _seed(a) % 30 / 10 + (i % 7 - 3) * 0.1, 2) for i, m in enumerate(months)}
                for a in areas}, _fixture_meta()
    start = f"{_today().year - 4}-01-01"
    return _get("WS_LONG_CPI", "M." + "+".join(areas) + ".771", start, parse_monthly)


def reer(areas: list[str], years: int = 10) -> tuple[dict, dict]:
    """Broad real effective exchange rate (BIS WS_EER, monthly index; higher = currency stronger in real terms)."""
    areas = sorted(set(areas))
    if config.MODE == "fixtures":
        months = _months(12 * years, _today() - timedelta(days=60))
        return {a: {m: round(100 + (_seed(a) % 9 - 4) * i / len(months) * 3 + (i % 11 - 5) / 2, 2)
                    for i, m in enumerate(months)} for a in areas}, _fixture_meta()
    return _get("WS_EER", "M.R.B." + "+".join(areas), f"{_today().year - years}-01", parse_monthly)


def assets(areas: list[str]) -> tuple[dict, dict]:
    areas = sorted(set(areas))
    if config.MODE == "fixtures":
        months = _months(36, _today() - timedelta(days=60))
        out = {}
        for a in areas:
            base = 500.0 + _seed(a) % 90 * 100
            out[a] = {"XDC": {m: base + i * 3 for i, m in enumerate(months)},
                      "USD": {m: (base + i * 3) / 2 for i, m in enumerate(months)}, "ccy": "XXX"}
        return out, _fixture_meta()
    start = f"{_today().year - 6}-01-01"
    return _get("WS_CBTA", "M." + "+".join(areas) + "..XDC+USD..", start, parse_assets)


def fx(areas: list[str]) -> tuple[dict, dict]:
    areas = sorted(set(areas) - {"US"})
    year = _today().year
    if config.MODE == "fixtures":
        out = {}
        for a in areas:
            v = 1.0 + _seed(a) % 50 / 5
            out[a] = {"last": [(_today() - timedelta(days=3)).isoformat(), round(v * (1 + (_seed(a) % 11 - 5) / 100), 4)],
                      "ye": [f"{year - 1}-12-31", round(v, 4)], "ccy": "XXX"}
        return out, _fixture_meta()
    return _get("WS_XRU", "D." + "+".join(areas) + "..A", f"{year - 1}-12-01", lambda m: parse_fx(m, year))


# ------------------------------------------------------------------ derived values (pure)

def last_move(rates: dict | None) -> dict | None:
    """The latest change of a policy-rate record: {date, from, to, bp}; None when the window holds no change."""
    ch = (rates or {}).get("changes") or []
    if len(ch) < 2:
        return None
    (_, a), (d, b) = ch[-2], ch[-1]
    return {"date": d, "from": a, "to": b, "bp": round((b - a) * 100, 1)}


def rate_on(rates: dict | None, day: str) -> float | None:
    """The policy rate in force on `day`, None before the window starts."""
    value = None
    for d, v in (rates or {}).get("changes") or []:
        if d > day:
            break
        value = v
    return value


def change_bp(rates: dict | None, days: int) -> float | None:
    """Policy-rate change over the last `days` days, in basis points (None when the window does not reach back)."""
    if not rates or not rates.get("last"):
        return None
    end, now = rates["last"]
    before = rate_on(rates, (date.fromisoformat(end) - timedelta(days=days)).isoformat())
    return None if before is None else round((now - before) * 100, 1)


def latest(series: dict[str, float] | None) -> tuple[str | None, float | None]:
    if not series:
        return None, None
    k = max(series)
    return k, series[k]


def real_rate(rate: float | None, inflation: float | None) -> float | None:
    """Ex-post real policy rate, by the Fisher ratio: (1 + rate) / (1 + CPI y/y) − 1, in percent."""
    if rate is None or inflation is None or inflation <= -100:
        return None
    return round(((1 + rate / 100) / (1 + inflation / 100) - 1) * 100, 2)


def yoy(series: dict[str, float] | None) -> float | None:
    """Percent change of the latest monthly value on the same month a year earlier."""
    month, value = latest(series)
    if not month:
        return None
    prior = series.get(f"{int(month[:4]) - 1}{month[4:]}")
    return None if not prior else round((value / prior - 1) * 100, 2)


def fx_ytd(row: dict | None) -> float | None:
    """Currency appreciation against the dollar since the previous year-end, percent (positive = stronger)."""
    if not row or not row.get("ye") or not row.get("last"):
        return None
    return round((row["ye"][1] / row["last"][1] - 1) * 100, 2)
