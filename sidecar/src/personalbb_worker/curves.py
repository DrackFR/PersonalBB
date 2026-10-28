"""CURVE (GC/YCRV/IYC) and YIELDS (WB): government and rates curves.

CURVE BR: B3 DI1 settlement rates (the pré curve, through session B's futures modules) with the day-on-day
change, Tesouro Direto prefixed (LTN/NTN-F) and IPCA+ (NTN-B / NTN-B Principal) buy rates, and the implied
inflation at each NTN-B maturity against the DI1 curve (flat-forward, DU/252). Maturities beyond the last DI1
vertex get no DI rate and no breakeven (flagged beyond_di) rather than an extrapolated one.
CURVE US: Treasury par curves, nominal and TIPS real, with breakevens; changes vs 1 week, 1 month, 1 year.
CURVE EU: ECB spot curve of AAA (or all) euro-area governments, same comparisons.
YIELDS: 2y and 10y by country from the official daily files (Treasury, ECB, MoF, BoE) and DI1 for Brazil.
"""

import bisect
from datetime import date, timedelta

from . import config, fixtures, futures
from .calendar_br import business_days
from .kvcache import cached
from .net import SourceError
from .sources import brapi_futures, brapi_tesouro, ecb, jgb_boe, ust

TTL = 6 * 3600
COMPARE = {"1W": 7, "1M": 30, "1Y": 365}


# ------------------------------------------------------------------ helpers (pure)

def on_or_before(dates: list[str], day: str) -> str | None:
    i = bisect.bisect_right(dates, day)
    return dates[i - 1] if i else None


def compare_table(tenors: list[list], rows: dict[str, list], real: dict | None = None) -> dict:
    """Latest curve of a {date: [value per tenor]} table, its changes in bp vs COMPARE and, with `real`
    (same shape), the real yield and breakeven at the tenors both curves share."""
    dates = sorted(d for d, v in rows.items() if any(x is not None for x in v))
    if not dates:
        return {"date": None, "tenors": [], "compare": {}}
    day = dates[-1]
    when = {"1D": dates[-2] if len(dates) > 1 else None,
            **{k: on_or_before(dates, (date.fromisoformat(day) - timedelta(days=n)).isoformat()) for k, n in COMPARE.items()}}
    rdates = sorted(d for d, v in (real or {}).get("rows", {}).items() if any(x is not None for x in v)) if real else []
    rday = on_or_before(rdates, day) if rdates else None
    ryears = {y: i for i, (_, y) in enumerate(real["tenors"])} if real else {}
    out = []
    for i, (label, years) in enumerate(tenors):
        now = rows[day][i]
        t = {"tenor": label, "years": years, "now": now}
        for k, d in when.items():
            old = rows[d][i] if d else None
            t[f"d{k}"] = (now - old) * 100 if now is not None and old is not None else None
            t[k] = old
        if rday and years in ryears:
            r = real["rows"][rday][ryears[years]]
            t["real"] = r
            t["bei"] = now - r if now is not None and r is not None else None
        out.append(t)
    return {"date": day, "tenors": out, "compare": when, "real_date": rday}


def breakeven(nominal: float, real: float) -> float:
    """Implied inflation (%, compounded) from nominal and real annual rates in %."""
    return ((1 + nominal / 100) / (1 + real / 100) - 1) * 100


# ------------------------------------------------------------------ BR

def br_curve() -> dict:
    today = date.today()
    fixture = config.MODE == "fixtures"
    ts = brapi_futures.term_structure("DI1")
    board = futures.board("DI1", ts["contracts"], prev=None if fixture else brapi_futures.previous_bar)
    fwd = {v["symbol"]: v.get("forward") for v in board["curve"]["vertices"]}
    di = [{"symbol": r["symbol"], "expiry": r["expiry"], "du": r["du"], "years": r["du"] / 252, "rate": r["rate"] * 100,
           "chg_bp": r.get("chg_bp"), "forward": fwd[r["symbol"]] * 100 if fwd.get(r["symbol"]) is not None else None,
           "date": r.get("date")}
          for r in board["rows"] if r.get("du") and r["du"] > 0 and r.get("rate") is not None and not r.get("expired")]
    vertices = [(v["du"], v["rate"]) for v in board["curve"]["vertices"]]
    last_du = vertices[-1][0] if vertices else 0
    td = brapi_tesouro.titles()
    base = date.fromisoformat(td["base_date"]) if td.get("base_date") else today
    titles = []
    for t in td.get("titles") or []:
        if t.get("kind") not in ("LTN", "NTN-F", "NTN-B", "NTN-B-P") or t.get("buy_rate") is None or not t.get("maturity"):
            continue
        du = business_days(base, date.fromisoformat(t["maturity"]))
        if du <= 0:
            continue
        di_rate = futures.interp_flat_forward(vertices, du) if du <= last_du else None
        row = {"symbol": t["symbol"], "name": t["name"], "kind": t["kind"], "maturity": t["maturity"], "du": du, "years": du / 252,
               "rate": t["buy_rate"], "sell_rate": t.get("sell_rate"), "di": di_rate * 100 if di_rate is not None else None,
               "beyond_di": du > last_du}
        if t["kind"] in ("NTN-B", "NTN-B-P"):
            row["bei"] = breakeven(row["di"], t["buy_rate"]) if row["di"] is not None else None
        else:
            row["spread_bp"] = (t["buy_rate"] - row["di"]) * 100 if row["di"] is not None else None
        titles.append(row)
    titles.sort(key=lambda r: (r["kind"] in ("NTN-B", "NTN-B-P"), r["du"]))
    return {"region": "BR", "date": max((r["date"] for r in di if r.get("date")), default=None), "td_date": td.get("base_date"),
            "di": di, "titles": titles, "last_di_du": last_du,
            "sources": {"DI1": {"source": ts["source"], "ingested_at": ts.get("ingested_at"), "stale": ts.get("stale")},
                        "Tesouro Direto": {"source": td.get("source"), "ingested_at": td.get("ingested_at"), "stale": td.get("stale"),
                                           "error": td.get("error")}},
            "fixture": fixture}


# ------------------------------------------------------------------ US / EU

def _ust(kind: str, y: int) -> dict:
    return cached(f"curve:ust:{kind}:{y}", TTL if y >= date.today().year else 30 * 86400, lambda: ust.year(kind, y))


def _ust_merged(kind: str) -> tuple[dict, str | None, bool]:
    y = date.today().year
    cur, ing, stale = _ust(kind, y)
    prev, _, stale2 = _ust(kind, y - 1)
    tenors = cur["tenors"] or prev["tenors"]
    labels = [t[0] for t in tenors]

    def align(tbl):  # tenor sets change across years (the 1.5-month bill appeared in 2025)
        idx = {t[0]: i for i, t in enumerate(tbl["tenors"])}
        return {d: [v[idx[l]] if l in idx else None for l in labels] for d, v in tbl["rows"].items()}

    return {"tenors": tenors, "rows": {**align(prev), **align(cur)}}, ing, stale or stale2


def us_curve() -> dict:
    nominal, ing, stale = _ust_merged("nominal")
    real, _, stale_r = _ust_merged("real")
    t = compare_table(nominal["tenors"], nominal["rows"], real)
    return {"region": "US", **t, "source": ust.SOURCE, "url": ust.URL, "ingested_at": ing, "stale": stale or stale_r,
            "kind": "par", "note": "Par yields (constant maturity). Breakeven = nominal − real (TIPS) no mesmo prazo."}


def eu_curve(issuers: str = "A") -> dict:
    start = date.today() - timedelta(days=400)
    data, ing, stale = cached(f"curve:ecb:{issuers}", TTL, lambda: ecb.yield_curve(start, issuers))
    tenors = [[k, v] for k, v in ecb.YC_TENORS.items() if k in data]
    dates = sorted({d for s in data.values() for d in s})
    rows = {d: [data[k].get(d) for k, _ in tenors] for d in dates}
    t = compare_table(tenors, rows)
    return {"region": "EU", **t, "source": ecb.SOURCE, "url": ecb.YC_URL, "ingested_at": ing, "stale": stale,
            "issuers": issuers, "note": "Spot (zero-coupon), Svensson, " + ("emissores AAA" if issuers == "A" else "todos os governos da zona do euro")}


def _fixture_table(region: str) -> dict:
    tenors = [["3M", 0.25], ["1Y", 1], ["2Y", 2], ["5Y", 5], ["10Y", 10], ["30Y", 30]]
    base = {"US": 4.0, "EU": 2.5}[region]
    today = date.today()
    rows = {(today - timedelta(days=n)).isoformat(): [base + 0.08 * y ** 0.5 + n / 1000 for _, y in tenors] for n in (0, 7, 30, 365)}
    return {"region": region, **compare_table(tenors, rows), "source": fixtures.SOURCE, "ingested_at": None, "stale": False, "fixture": True}


def h_curve(q, region):
    region = region.upper()
    if region not in ("BR", "US", "EU"):
        raise ValueError("região: BR, US ou EU")
    if region == "BR":
        return br_curve()
    if config.MODE == "fixtures":
        return _fixture_table(region)
    if region == "US":
        return us_curve()
    issuers = (q.get("issuers") or "A").upper()
    if issuers not in ("A", "C"):
        raise ValueError("issuers: A (AAA) ou C (todos)")
    return eu_curve(issuers)


# ------------------------------------------------------------------ YIELDS (2y / 10y by country)

def _point(t: dict, years: float) -> dict | None:
    return next((x for x in t["tenors"] if x["years"] == years), None)


def _row(country: str, name: list[str], t: dict, src: str, kind: str, y2: float | None = 2, y10: float = 10, note: str = "") -> dict:
    two = _point(t, y2) if y2 else None
    ten = _point(t, y10)
    return {"country": country, "name": name, "date": t.get("date"), "y2": two and two["now"], "y10": ten and ten["now"],
            "s2s10": (ten["now"] - two["now"]) * 100 if two and ten and two["now"] is not None and ten["now"] is not None else None,
            "d10_1d": ten and ten.get("d1D"), "d2_1d": two and two.get("d1D"),
            "d10_1w": ten and ten.get("d1W"), "d10_1m": ten and ten.get("d1M"), "d10_1y": ten and ten.get("d1Y"),
            "d2_1m": two and two.get("d1M"), "source": src, "kind": kind, "note": note, "cmd": None}


def _br_row() -> dict:
    c = br_curve()
    di = c["di"]
    vertices = [(r["du"], r["rate"]) for r in di]
    prev = [(r["du"], r["rate"] - r["chg_bp"] / 100) for r in di if r.get("chg_bp") is not None]

    def at(v, du):
        return futures.interp_flat_forward(v, du) if v else None

    y2, y10 = at(vertices, 504), at(vertices, 2520)
    p2, p10 = (at(prev, 504), at(prev, 2520)) if len(prev) == len(vertices) else (None, None)  # same vertices or no Δ
    return {"country": "BR", "name": ["Brasil (DI1, pré)", "Brazil (DI1 futures)"], "date": c["date"], "y2": y2, "y10": y10,
            "s2s10": (y10 - y2) * 100 if y2 is not None and y10 is not None else None,
            "d10_1d": (y10 - p10) * 100 if y10 is not None and p10 is not None else None,
            "d2_1d": (y2 - p2) * 100 if y2 is not None and p2 is not None else None, "d10_1w": None, "d10_1m": None, "d10_1y": None, "d2_1m": None,
            "source": c["sources"]["DI1"]["source"], "kind": "DI1 interpolado (504/2520 DU)",
            "note": "" if c["last_di_du"] >= 2520 else "sem vértice DI1 até 10 anos", "cmd": "CURVE BR"}


def h_yields(q):
    rows, errors = [], {}

    def add(name, fn):
        try:
            rows.append(fn())
        except (SourceError, ValueError, KeyError, LookupError, StopIteration) as e:
            errors[name] = str(e)

    if config.MODE == "fixtures":
        add("US", lambda: _row("US", ["Estados Unidos", "United States"], _fixture_table("US"), fixtures.SOURCE, "par"))
        add("EU", lambda: _row("EU", ["Zona do euro AAA", "Euro area AAA"], _fixture_table("EU"), fixtures.SOURCE, "spot"))
    else:
        add("US", lambda: {**_row("US", ["Estados Unidos (Treasury)", "United States (Treasury)"], us_curve(), ust.SOURCE, "par"), "cmd": "CURVE US"})
        add("EU", lambda: {**_row("EU", ["Zona do euro AAA (BCE)", "Euro area AAA (ECB)"], eu_curve("A"), ecb.SOURCE, "spot zero"), "cmd": "CURVE EU"})
        add("EU all", lambda: {**_row("EU", ["Zona do euro, todos (BCE)", "Euro area, all (ECB)"], eu_curve("C"), ecb.SOURCE, "spot zero"),
                               "cmd": "CURVE EU ALL"})

        def jp():
            data, ing, stale = cached("curve:jgb", TTL, jgb_boe.jgb)
            return _row("JP", ["Japão (JGB)", "Japan (JGB)"], compare_table(data["tenors"], data["rows"]), jgb_boe.MOF, "par",
                        note="1 mês/1 ano: só dentro do mês corrente (arquivo mensal do MoF)")

        def uk():
            data, ing, stale = cached("curve:boe", TTL, jgb_boe.gilts)
            return _row("UK", ["Reino Unido (gilts)", "United Kingdom (gilts)"], compare_table(data["tenors"], data["rows"]), jgb_boe.BOE,
                        "zero", y2=5, note="curto = 5 anos (série cupom zero do BoE)")

        add("JP", jp)
        add("UK", uk)
    add("BR", _br_row)
    return {"rows": rows, "errors": errors, "fixture": config.MODE == "fixtures"}


ROUTES_GET = [
    (r"^/api/curve/([A-Za-z]{2})$", h_curve),
    (r"^/api/yields$", h_yields),
]
