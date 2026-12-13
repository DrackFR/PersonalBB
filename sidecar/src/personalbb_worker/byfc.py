"""BYFC: bond-yield forecasts and the term premium (docs/byfc.md).

GET /api/byfc

Forecasts, as each forecaster publishes them (percent):
* US: Philadelphia Fed Survey of Professional Forecasters, median 10-year Treasury and 3-month T-bill yields by quarter
  and by year; FOMC projections of the fed funds rate (median).
* Euro area: ECB/Eurosystem staff projections' assumptions for the short and the 10-year rate (market-based).
* Brazil: BCB Focus median Selic.
Spot yields for reference: FRED DGS10 and DGS3MO.

Term premium of US Treasuries, two published model estimates:
* Adrian, Crump and Moench (NY Fed, daily, 1 to 10 years): term premium, fitted yield, risk-neutral yield.
* Kim and Wright (Federal Reserve Board, FRED THREEFYTP*, daily): term premium and fitted zero-coupon yield; the
  expected average short rate shown is fitted yield minus term premium (computed).
The difference between the two premiums is computed here: they are different models and can differ by a lot.

A source that fails leaves its block out with the error. Fixtures mode: synthetic, labelled FIXTURE.
"""
from __future__ import annotations

from datetime import date, timedelta

from . import config, fixtures, focus, fomsdiff
from .net import SourceError
from .sources import ecb_spf, fred, nyfed, spf_philly

MATURITIES = (2, 5, 10)
KW_IDS = [f"THREEFYTP{n}" for n in MATURITIES] + [f"THREEFY{n}" for n in MATURITIES]
SPOT_IDS = ["DGS10", "DGS3MO"]
NOTES = [
    "Previsões são as de cada instituição, com as suas definições. / Forecasts are each institution's own, with their definitions.",
    "Prêmio de prazo é estimativa de modelo (ACM ≠ Kim-Wright), não um preço observado. / "
    "The term premium is a model estimate (ACM ≠ Kim-Wright), not an observed price.",
]


def _safe(fn):
    try:
        return fn(), None
    except (SourceError, LookupError, ValueError, KeyError, IndexError) as e:
        return None, str(e)


def quarter_after(rnd: str, k: int) -> str:
    """Quarter k of an SPF round ('2026Q4', 1) -> '2026Q3': column 1 is the quarter before the survey."""
    y, q = int(rnd[:4]), int(rnd[5]) + k - 2
    y += (q - 1) // 4
    return f"{y}Q{(q - 1) % 4 + 1}"


def spf_yields(levels: dict) -> dict | None:
    """The latest SPF round's T-bill and 10-year medians by quarter and by calendar year."""
    rnd = spf_philly.latest_round({v: levels.get(v) or {} for v in ("TBOND", "TBILL")})
    if not rnd:
        return None
    out = {"round": rnd, "released": spf_philly.round_date(rnd), "quarters": [], "years": []}
    bond, bill = (levels.get("TBOND") or {}).get(rnd) or {}, (levels.get("TBILL") or {}).get(rnd) or {}
    for k in range(1, 7):
        if str(k) in bond or str(k) in bill:
            out["quarters"].append({"period": quarter_after(rnd, k), "y10": bond.get(str(k)), "m3": bill.get(str(k)),
                                    "actual": k == 1})
    for i, col in enumerate("ABCD"):
        if col in bond or col in bill:
            out["years"].append({"period": str(int(rnd[:4]) + i), "y10": bond.get(col), "m3": bill.get(col)})
    return out


def sep_rate(table: dict | None) -> list[dict]:
    """[{period, median}] of the federal funds rate row of a parsed SEP table."""
    if not table:
        return []
    var = next((v for v in table["variables"] if v["name"] == "Federal funds rate"), None)
    if not var:
        return []
    return [{"period": "LT" if y.lower().startswith("longer") else y, "median": m}
            for y, m in zip(table["years"], var["median"]) if m is not None]


def mpd_rates(data: dict) -> dict | None:
    ex = data.get("latest")
    items = (data.get("exercises") or {}).get(ex) or {}
    cut = str(date.today().year - 1)  # the exercise also carries the history it starts from
    years = sorted(y for y in set(items.get("STN") or {}) | set(items.get("LTN") or {}) if str(y) >= cut)
    if not years:
        return None
    return {"exercise": ex, "released": ecb_spf.mpd_date(ex),
            "years": [{"period": y, "short": (items.get("STN") or {}).get(y), "y10": (items.get("LTN") or {}).get(y)}
                      for y in years]}


def focus_selic(summary: dict) -> dict | None:
    row = next((r for r in summary.get("rows") or [] if r["key"] == "SELIC"), None)
    if not row:
        return None
    return {"date": summary.get("date"),
            "years": [{"period": y, "median": c.get("now"), "w4": c.get("w4")} for y, c in sorted(row["cells"].items())
                      if c.get("now") is not None]}


def monthly(points: list[tuple[str, float]], n: int = 240) -> list[list]:
    """Last observation of each month, the newest n months."""
    out: dict[str, list] = {}
    for d, v in points:
        if v is not None:
            out[d[:7]] = [d, v]
    return [out[m] for m in sorted(out)][-n:]


def kim_wright(series: dict[str, list]) -> dict | None:
    if not series.get("THREEFYTP10"):
        return None
    latest = []
    for n in MATURITIES:
        tp = dict(series.get(f"THREEFYTP{n}") or [])
        fit = dict(series.get(f"THREEFY{n}") or [])
        if not tp:
            continue
        day = max(tp)
        y = fit.get(day)
        latest.append({"n": n, "date": day, "tp": tp[day], "y": y, "rny": None if y is None else round(y - tp[day], 4)})
    hist = monthly(series["THREEFYTP10"])
    year_ago = (date.fromisoformat(max(d for d, _ in series["THREEFYTP10"])) - timedelta(days=365)).isoformat()
    before = [v for d, v in series["THREEFYTP10"] if d <= year_ago]
    ten = next((x for x in latest if x["n"] == 10), None)
    return {"latest": latest, "history10": hist,
            "chg_1y_bp": None if not before or not ten else round((ten["tp"] - before[-1]) * 100)}


def acm_block(t: dict) -> dict:
    i = len(t["dates"]) - 1
    latest = [{"n": n, "date": t["dates"][i], "tp": t["TP"][n][i], "y": t["Y"][n][i], "rny": t["RNY"][n][i]}
              for n in MATURITIES]
    year_ago = (date.fromisoformat(t["dates"][i]) - timedelta(days=365)).isoformat()
    j = max((k for k, d in enumerate(t["dates"]) if d <= year_ago), default=None)
    now, then = t["TP"][10][i], None if j is None else t["TP"][10][j]
    return {"latest": latest, "history10": monthly(list(zip(t["dates"], t["TP"][10]))),
            "chg_1y_bp": None if now is None or then is None else round((now - then) * 100)}


def _spot(series: dict) -> dict:
    out = {}
    for sid, key in (("DGS10", "y10"), ("DGS3MO", "m3")):
        pts = [(d, v) for d, v in series.get(sid) or [] if v is not None]
        out[key] = {"date": pts[-1][0], "value": pts[-1][1]} if pts else None
    return out


def _fixture() -> dict:
    today = date.today()
    days = [(today - timedelta(days=30 * i)).isoformat() for i in range(36, 0, -1)]
    tp = [[d, round(0.3 + i / 100, 2)] for i, d in enumerate(days)]
    model = {"latest": [{"n": n, "date": days[-1], "tp": 0.5, "y": 4.2, "rny": 3.7} for n in MATURITIES],
             "history10": tp, "chg_1y_bp": 12}
    q = [{"period": quarter_after(f"{today.year}Q{(today.month - 1) // 3 + 1}", k), "y10": 4.2, "m3": 3.6,
          "actual": k == 1} for k in range(1, 7)]
    return {"spot": {"y10": {"date": days[-1], "value": 4.2}, "m3": {"date": days[-1], "value": 3.8}},
            "spf": {"round": q[1]["period"], "released": days[-2], "quarters": q,
                    "years": [{"period": str(today.year + i), "y10": 4.1, "m3": 3.4} for i in range(4)]},
            "sep": [{"period": str(today.year + i), "median": 3.5} for i in range(3)], "ecb": None, "focus": None,
            "acm": model, "kw": model}


def h_byfc(q):
    sources: dict = {}
    if config.MODE == "fixtures":
        data = _fixture()
        sources["fixture"] = {"source": fixtures.SOURCE, "url": None, "ingested_at": None, "stale": False, "error": None}
    else:
        data = {}

        def block(key: str, name: str, url: str, fn):
            res, error = _safe(fn)
            data[key] = res[0] if res else None
            sources[key] = {"source": name, "url": url, "ingested_at": res[1] if res else None,
                            "stale": res[2] if res else True, "error": error}

        def spf():
            levels, ingested, stale = spf_philly.spf_levels()
            return spf_yields(levels), ingested, stale

        def sep():
            parsed, meta = fomsdiff.latest_projections()
            return sep_rate(parsed.get("table")), meta["ingested_at"], meta["stale"]

        def ecb():
            mpd, ingested, stale = ecb_spf.mpd()
            return mpd_rates(mpd), ingested, stale

        def br():
            s = focus.h_summary({})
            return focus_selic(s), s.get("ingested_at"), bool(s.get("stale"))

        def acm():
            t = nyfed.acm()
            return acm_block(t), t["meta"]["fetched_at"], t["meta"]["stale"]

        def fred_series():
            start = (date.today() - timedelta(days=365 * 20)).isoformat()
            return fred.public_many(KW_IDS + SPOT_IDS, start)

        block("spf", spf_philly.SOURCE, spf_philly.SPF_PAGE, spf)
        block("sep", "FOMC (SEP)", "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm", sep)
        block("ecb", "ECB (MPD)", "https://data.ecb.europa.eu/data/datasets/MPD", ecb)
        block("focus", "BCB Focus", "https://www.bcb.gov.br/publicacoes/focus", br)
        block("acm", nyfed.SOURCE, nyfed.PAGE, acm)
        res, error = _safe(fred_series)
        series = res[0] if res else {}
        data["kw"] = kim_wright(series) if series else None
        data["spot"] = _spot(series)
        sources["kw"] = {"source": "Federal Reserve (Kim-Wright) / FRED", "url": "https://fred.stlouisfed.org/series/THREEFYTP10",
                         "ingested_at": res[1] if res else None, "stale": res[2] if res else True, "error": error}
        if not any(data.get(k) for k in ("spf", "sep", "ecb", "focus", "acm", "kw")):
            raise SourceError("BYFC", next((s["error"] for s in sources.values() if s.get("error")), "sem dados / no data"))

    acm10 = next((x for x in (data.get("acm") or {}).get("latest") or [] if x["n"] == 10), None)
    kw10 = next((x for x in (data.get("kw") or {}).get("latest") or [] if x["n"] == 10), None)
    diff = None
    if acm10 and kw10 and acm10["tp"] is not None and kw10["tp"] is not None:
        diff = round((acm10["tp"] - kw10["tp"]) * 100)
    return {**data, "tp_diff_bp": diff, "sources": sources, "notes": NOTES, "fixture": config.MODE == "fixtures"}


ROUTES_GET = [(r"^/api/byfc$", h_byfc)]
