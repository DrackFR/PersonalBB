"""CRED: credit spreads — US corporate OAS (ICE BofA via FRED) and Brazilian debentures over DI (ANBIMA / SND).

US (FRED, daily, % → shown in bp):
  ICE BofA option-adjusted spreads over Treasuries: US High Yield (BAMLH0A0HYM2), US Corporate / IG (BAMLC0A0CM),
  rating buckets AAA BAMLC0A1CAAA · AA BAMLC0A2CAA · A BAMLC0A3CA · BBB BAMLC0A4CBBB · BB BAMLH0A1HYBB · B BAMLH0A2HYB ·
  CCC & lower BAMLH0A3HYC, and EM corporate plus (BAMLEMCBPIOAS). Since 2023 FRED serves only the last 3 years of the
  ICE series (licence), so their percentile / z-score window is at most ~3 years whatever window is asked — the
  response carries each window's real first date. Moody's seasoned Baa / Aaa corporate yield minus the 10-year Treasury
  (BAA10Y, AAA10Y; FRED, from 1986) give the long-history view. Derived: HY − IG and CCC − BB (quality decompression),
  on the dates both legs exist.
  Per series: last, Δ 1W/1M/3M/1Y (bp; value on or before the calendar date back), percentile = share of the window's
  observations ≤ today, z = (today − mean)/stdev of the window, min / max.

Brazil (only what the existing DEB data supports — debentures.py):
  * ANBIMA secondary market file (indicative "taxa indicativa"; ~1,300 liquid debentures; only the last 5 business
    days online, every file read is kept in sqlite anbima_deb so a local history accumulates): per date, DI+ issues
    (index label "DI + x%": the indicative rate IS the spread over DI, % a.a.) median / p25 / p75 / n; "% do DI"
    issues median % of DI; IPCA+ issues median indicative real yield and, where Tesouro Direto lists an NTN-B with the
    same maturity as ANBIMA's NTN-B reference, the median spread over that NTN-B buy rate (approximation: TD buy rate,
    not ANBIMA's NTN-B indicative). DI+ medians by duration bucket and the widest / tightest DI+ names (latest date).
  * SND issue characteristics: issues per year by indexer (DI+, % do DI, IPCA, pré, other), count and volume, and
    the median DI+ spread at issue per year (SND's current interest criterion — after a repricing it is the new
    spread, not the original one).
"""

import math
import statistics
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

from . import config, debentures, store
from .net import SourceError
from .sources import fred

# id, pt, en, group
US_OAS = [
    ("BAMLH0A0HYM2", "High Yield (ICE BofA)", "High Yield (ICE BofA)", "hy"),
    ("BAMLC0A0CM", "Grau de investimento (ICE BofA US Corporate)", "Investment grade (ICE BofA US Corporate)", "ig"),
    ("BAMLC0A1CAAA", "AAA", "AAA", "ig"),
    ("BAMLC0A2CAA", "AA", "AA", "ig"),
    ("BAMLC0A3CA", "A", "A", "ig"),
    ("BAMLC0A4CBBB", "BBB", "BBB", "ig"),
    ("BAMLH0A1HYBB", "BB", "BB", "hy"),
    ("BAMLH0A2HYB", "B", "B", "hy"),
    ("BAMLH0A3HYC", "CCC e abaixo", "CCC & lower", "hy"),
    ("BAMLEMCBPIOAS", "Emergentes corporativo (ICE BofA EM Corp Plus)", "Emerging corporate (ICE BofA EM Corp Plus)", "em"),
]
US_LONG = [
    ("BAA10Y", "Moody's Baa − Treasury 10A", "Moody's Baa − 10Y Treasury", "long"),
    ("AAA10Y", "Moody's Aaa − Treasury 10A", "Moody's Aaa − 10Y Treasury", "long"),
]
DERIVED = [("HY-IG", "BAMLH0A0HYM2", "BAMLC0A0CM", "HY − IG", "HY − IG"),
           ("CCC-BB", "BAMLH0A3HYC", "BAMLH0A1HYBB", "CCC − BB (descompressão)", "CCC − BB (decompression)")]
CHANGES = {"1W": 7, "1M": 30, "3M": 91, "1Y": 365}
MAX_YEARS = 40
WORKERS = 6
DUR_BUCKETS = [(0, 504, "< 2A", "< 2Y"), (504, 1008, "2–4A", "2–4Y"), (1008, 10 ** 6, "> 4A", "> 4Y")]
TOP_N = 12
ISSUE_YEARS = 8


# ------------------------------------------------------------------ pure helpers

def percentile_of(values: list[float], x: float | None) -> float | None:
    """Share (%) of `values` at or below x."""
    if x is None or not values:
        return None
    return 100.0 * sum(1 for v in values if v <= x) / len(values)


def quantile(sorted_vals: list[float], q: float) -> float | None:
    """Linear-interpolated quantile of an ascending list."""
    if not sorted_vals:
        return None
    pos = (len(sorted_vals) - 1) * q
    lo = math.floor(pos)
    hi = min(lo + 1, len(sorted_vals) - 1)
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (pos - lo)


def _on_or_before(dates: list[str], day: str) -> int | None:
    import bisect
    i = bisect.bisect_right(dates, day)
    return i - 1 if i else None


def series_stats(points: list[tuple[str, float]], chg_scale: float = 1.0) -> dict:
    """Stats of an ascending [(date, value)] series (values already in display units).
    Changes are (now − then) × chg_scale (e.g. 100 to turn % into bp)."""
    pts = [(d, v) for d, v in points if v is not None]
    if not pts:
        return {"last": None, "date": None, "first": None, "n": 0, "min": None, "max": None, "mean": None, "sd": None,
                "percentile": None, "z": None, **{f"d{k}": None for k in CHANGES}}
    dates = [d for d, _ in pts]
    vals = [v for _, v in pts]
    day, last = pts[-1]
    out = {"last": last, "date": day, "first": dates[0], "n": len(vals), "min": min(vals), "max": max(vals),
           "mean": sum(vals) / len(vals), "percentile": percentile_of(vals, last)}
    sd = statistics.pstdev(vals) if len(vals) > 1 else 0.0
    out["sd"] = sd
    out["z"] = (last - out["mean"]) / sd if sd > 0 else None
    d0 = date.fromisoformat(day)
    for k, n in CHANGES.items():
        i = _on_or_before(dates, (d0 - timedelta(days=n)).isoformat())
        out[f"d{k}"] = (last - vals[i]) * chg_scale if i is not None and dates[i] < day else None
    return out


def align_diff(a: list[tuple[str, float]], b: list[tuple[str, float]]) -> list[tuple[str, float]]:
    """a − b on the dates both have."""
    bm = dict(b)
    return [(d, v - bm[d]) for d, v in a if v is not None and bm.get(d) is not None]


def fred_points(sid: str, years: int, scale: float = 1.0) -> tuple[list[tuple[str, float]], dict]:
    s = fred.series(sid, years)
    pts = [(o["date"], o["value"] * scale) for o in s["obs"] if o["value"] is not None]
    return pts, {"ingested_at": s.get("ingested_at"), "stale": s.get("stale"), "error": s.get("error")}


def fetch_many(ids: list[str], years: int, scale: float = 1.0) -> dict[str, tuple[list, dict]]:
    """FRED series in parallel (each is cached in sqlite by fred.series; connections are per thread)."""
    def one(sid):
        try:
            return sid, fred_points(sid, years, scale)
        except SourceError as e:
            return sid, ([], {"error": str(e), "stale": True, "ingested_at": None})
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        return dict(pool.map(one, ids))


def compact(points: list[tuple[str, float]]) -> list[list]:
    return [[d, round(v, 4)] for d, v in points]


# ------------------------------------------------------------------ US

def us_block(years: int) -> dict:
    specs = US_OAS + US_LONG
    data = fetch_many([s[0] for s in specs], years, 100.0)   # % → bp
    rows, hist, errors = [], {}, {}
    ing = []
    for sid, pt, en, group in specs:
        pts, meta = data[sid]
        if meta.get("error"):
            errors[sid] = meta["error"]
        if meta.get("ingested_at"):
            ing.append(meta["ingested_at"])
        st = series_stats(pts)
        rows.append({"id": sid, "name": [pt, en], "group": group, "unit": "bp", **st, "stale": bool(meta.get("stale")),
                     "cmd": f"SERIES FRED:{sid}"})
        hist[sid] = compact(pts)
    for did, a, b, pt, en in DERIVED:
        pts = align_diff(data[a][0], data[b][0])
        rows.append({"id": did, "name": [pt, en], "group": "derived", "unit": "bp", **series_stats(pts), "stale": False, "cmd": None})
        hist[did] = compact(pts)
    ice_first = min((r["first"] for r in rows if r["id"].startswith("BAML") and r.get("first")), default=None)
    return {"rows": rows, "history": hist, "errors": errors, "ingested_at": min(ing) if ing else None,
            "stale": any(r["stale"] for r in rows), "ice_first": ice_first, "years": years}


# ------------------------------------------------------------------ Brazil (ANBIMA / SND)

def label_kind(label: str | None) -> str:
    """ANBIMA index label → 'di_plus' | 'pct_di' | 'ipca' | 'pre' | 'other'."""
    s = (label or "").strip().upper()
    if s.startswith("DI +") or s.startswith("DI+"):
        return "di_plus"
    if s.endswith("DO DI") or s.endswith("% DI"):
        return "pct_di"
    if s.startswith("IPCA"):
        return "ipca"
    if s.startswith("PRE") or s.startswith("PRÉ"):
        return "pre"
    return "other"


def snd_kind(r: dict) -> str:
    """SND record → same categories as label_kind (index DI with a spread = DI+, without = % do DI)."""
    idx = (r.get("index") or "").strip().upper()
    if idx == "DI":
        pct, rate = r.get("pct_index"), r.get("rate")
        if rate and (pct is None or abs(pct - 100) < 1e-9):
            return "di_plus"
        return "pct_di"
    if idx.startswith("IPCA"):
        return "ipca"
    if idx.startswith("PR") or idx.startswith("SEM-"):
        return "pre"
    return "other"


def _dist(vals: list[float]) -> dict:
    s = sorted(v for v in vals if v is not None)
    return {"median": quantile(s, 0.5), "p25": quantile(s, 0.25), "p75": quantile(s, 0.75), "n": len(s)}


def anbima_day_stats(rows: list[dict]) -> dict:
    di = [r["rate"] for r in rows if label_kind(r.get("index_label")) == "di_plus" and r.get("rate") is not None]
    pdi = [r["rate"] for r in rows if label_kind(r.get("index_label")) == "pct_di" and r.get("rate") is not None]
    ip = [r["rate"] for r in rows if label_kind(r.get("index_label")) == "ipca" and r.get("rate") is not None]
    return {"di_plus": _dist(di), "pct_di": _dist(pdi), "ipca": _dist(ip), "n": len(rows)}


def duration_buckets(rows: list[dict]) -> list[dict]:
    out = []
    di = [r for r in rows if label_kind(r.get("index_label")) == "di_plus" and r.get("rate") is not None and r.get("duration")]
    for lo, hi, pt, en in DUR_BUCKETS:
        out.append({"bucket": [pt, en], **_dist([r["rate"] for r in di if lo <= r["duration"] < hi])})
    return out


def ntnb_spreads(rows: list[dict], ntnb: dict[str, float]) -> list[float]:
    """IPCA+ indicative rate − Tesouro Direto NTN-B buy rate of ANBIMA's reference maturity (bp)."""
    out = []
    for r in rows:
        if label_kind(r.get("index_label")) != "ipca" or r.get("rate") is None or not r.get("ntnb_ref"):
            continue
        b = ntnb.get(r["ntnb_ref"])
        if b is not None:
            out.append((r["rate"] - b) * 100)
    return out


def issuance(records: list[dict], today: date, years: int = ISSUE_YEARS) -> dict:
    """Issues per calendar year (last `years`, the current one YTD) and last 12 months by indexer kind."""
    kinds = ["di_plus", "pct_di", "ipca", "pre", "other"]
    first = today.year - years + 1
    cut12 = (today - timedelta(days=365)).isoformat()
    per: dict[str, dict] = {str(y): {"count": {k: 0 for k in kinds}, "volume": {k: 0.0 for k in kinds}, "spreads": []}
                            for y in range(first, today.year + 1)}
    per["12M"] = {"count": {k: 0 for k in kinds}, "volume": {k: 0.0 for k in kinds}, "spreads": []}
    for r in records:
        d = r.get("issue_date")
        if not d:
            continue
        k = snd_kind(r)
        keys = [d[:4]] if d[:4] in per else []
        if cut12 < d <= today.isoformat():
            keys.append("12M")
        for key in keys:
            p = per[key]
            p["count"][k] += 1
            p["volume"][k] += r.get("issue_size") or 0.0
            if k == "di_plus" and r.get("rate"):
                p["spreads"].append(r["rate"])
    out = []
    for key, p in per.items():
        n = sum(p["count"].values())
        vol = sum(p["volume"].values())
        out.append({"period": key, "n": n, "volume": vol, "count": p["count"], "vol_by": p["volume"],
                    "share_di": 100.0 * (p["count"]["di_plus"] + p["count"]["pct_di"]) / n if n else None,
                    "share_di_vol": 100.0 * (p["volume"]["di_plus"] + p["volume"]["pct_di"]) / vol if vol else None,
                    "di_spread_median": quantile(sorted(p["spreads"]), 0.5), "di_spread_n": len(p["spreads"]),
                    "ytd": key == str(today.year)})
    return {"rows": out, "kinds": kinds}


def _stored_anbima_days() -> dict[str, list[dict]]:
    debentures._db()
    rows = store.rows("SELECT code, date, index_label, rate, duration, ntnb_ref, name FROM anbima_deb ORDER BY date")
    out: dict[str, list[dict]] = {}
    for r in rows:
        out.setdefault(r["date"], []).append(r)
    return out


def _td_ntnb() -> tuple[dict[str, float], str | None]:
    from .sources import brapi_tesouro
    try:
        td = brapi_tesouro.titles()
    except (SourceError, LookupError, ValueError):
        return {}, None
    m = {t["maturity"]: t["buy_rate"] for t in td.get("titles") or []
         if t.get("kind") in ("NTN-B", "NTN-B-P") and t.get("buy_rate") is not None and t.get("maturity")}
    return m, td.get("base_date")


def br_block() -> dict:
    if config.MODE == "fixtures":
        return {"available": False, "note": {"pt": "Modo fixtures: sem dados de debêntures (ANBIMA/SND são fontes online).",
                                             "en": "Fixtures mode: no debenture data (ANBIMA/SND are online sources)."}}
    errors: list[str] = []
    try:
        _, errs = debentures.anbima_days(5)   # also stores the files read into anbima_deb
        errors += errs
    except SourceError as e:
        errors.append(str(e))
    days = _stored_anbima_days()
    hist = [{"date": d, **anbima_day_stats(rows)} for d, rows in sorted(days.items())]
    latest = max(days) if days else None
    rows = days.get(latest, [])
    ntnb, td_date = _td_ntnb()
    spreads = ntnb_spreads(rows, ntnb)
    di_rows = sorted((r for r in rows if label_kind(r.get("index_label")) == "di_plus" and r.get("rate") is not None),
                     key=lambda r: r["rate"])
    pick = lambda r: {"code": r["code"], "name": r.get("name"), "label": r.get("index_label"), "rate": r["rate"],  # noqa: E731
                      "duration": r.get("duration"), "cmd": f"DEB {r['code']}"}
    out = {"available": bool(days), "date": latest, "days_stored": len(days), "history": hist,
           "latest": anbima_day_stats(rows) if rows else None, "buckets": duration_buckets(rows),
           "ntnb_spread": {**_dist(spreads), "td_date": td_date},
           "widest": [pick(r) for r in di_rows[::-1][:TOP_N]], "tightest": [pick(r) for r in di_rows[:TOP_N]],
           "errors": errors}
    try:
        catalog = debentures.issue_catalog()
        meta = catalog.get("meta", {})
        out["issuance"] = {**issuance(catalog["rows"], date.today()), "ingested_at": meta.get("fetched_at"),
                           "stale": bool(meta.get("stale")),
                           **{k: catalog[k] for k in ("source_used", "brapi_error") if k in catalog}}
        out["fields_from"] = {"issuance": "brapi" if catalog["source_used"] == "brapi" else "SND",
                              "indicative_rates": "ANBIMA", "duration": "ANBIMA"}
    except (SourceError, LookupError, ValueError) as e:
        out["issuance"] = None
        errors.append(f"SND: {e}")
    return out


# ------------------------------------------------------------------ route

def credit(years: int = 10) -> dict:
    years = max(1, min(MAX_YEARS, years))
    errors = {}
    try:
        us = us_block(years)
    except SourceError as e:
        us, errors["US"] = None, str(e)
    try:
        br = br_block()
    except (SourceError, LookupError, ValueError) as e:
        br, errors["BR"] = None, str(e)
    return {"us": us, "br": br, "errors": errors, "years": years, "fixture": config.MODE == "fixtures",
            "source": "FRED (ICE BofA, Moody's) · ANBIMA · SND (debentures.com.br)"}


def h_credit(q):
    """q: years= window for percentiles / z / history (1–40, default 10; ICE series on FRED: last 3 years only)."""
    try:
        years = int(q.get("years") or 10)
    except ValueError:
        raise ValueError("years: inteiro de 1 a 40 / years: integer from 1 to 40")
    return credit(years)


ROUTES_GET = [(r"^/api/credit$", h_credit)]
