"""SETOR: one B3 sector at a glance — members, valuation multiples, their distribution and a ranking.

Members: the IBrA portfolio of the day (members.members, B3's own "Setor / Subsetor" classification folded into
canonical names by marketmap.sector — the same grouping as MMAP and W's "Setor"), one share class per company
(the one with the larger index weight, so a company is not counted twice in the statistics).
Multiples: the COMP pipeline (comps.metrics on brapi Pro fundamentals, cached; computed in-house when brapi has
only the inputs; non-positive valuation multiples are null). Per multiple: count, min, quartiles, median, mean
and max (the box), and each company's percentile within the sector. The ranking score averages, over the
multiples a company has (at least MIN_SCORED), its percentile oriented so that higher is better: low P/L,
EV/EBITDA and P/VP; high DY and ROE. The ROE x P/VP scatter carries an OLS fit P/VP = a + b·ROE (the
"justified P/VP" relation) and each company's residual: below the line = cheap for its ROE.
In fixtures mode the universe is COMP's fictional sector around DEMO3.

Routes are exposed via ROUTES_GET for app.py to mount.
"""

import statistics
import unicodedata

from . import comps, config, fixtures, marketmap, members
from .sources import brapi_pro

INDEX = "IBRA"
# key, higher-is-better
MULTIPLES = [("pe", False), ("ev_ebitda", False), ("pvp", False), ("dy", True), ("roe", True)]
MIN_SCORED = 3


def _fold(s: str) -> str:
    """Accent-free, lower-case, single-spaced, dots as spaces (as marketmap folds B3's labels)."""
    s = unicodedata.normalize("NFD", s or "")
    return " ".join("".join(c for c in s if not unicodedata.combining(c)).lower().replace(".", " ").split())


def _universe() -> tuple[list[dict], dict]:
    """[{ticker, name, weight, sector_id, sector, sector_en, subsector}] one class per company, and provenance."""
    if config.MODE == "fixtures":
        rows = [{"ticker": s["stock"], "name": s["name"], "weight": None, "raw_sector": s["sector"], "subsector": None}
                for s in comps.fixture_stocks()]
        meta = {"source": fixtures.SOURCE, "ingested_at": None, "stale": False}
    else:
        m = members.members(INDEX)
        rows = [{**r, "raw_sector": r["sector"]} for r in m["rows"]]
        meta = {"source": m["source"], "ingested_at": m["ingested_at"], "stale": m["stale"]}
    best: dict[str, dict] = {}
    for r in rows:
        cur = best.get(comps.root(r["ticker"]))
        if cur is None or (r["weight"] or 0) > (cur["weight"] or 0):
            best[comps.root(r["ticker"])] = r
    out = []
    for r in best.values():
        sid, pt, en = marketmap.sector(r["raw_sector"])
        sub = r.get("subsector") or marketmap.NARROW.get(_fold(r["raw_sector"] or ""))
        out.append({"ticker": r["ticker"], "name": r["name"], "weight": r["weight"], "sector_id": sid,
                    "sector": pt, "sector_en": en, "subsector": sub})
    return sorted(out, key=lambda r: r["ticker"]), meta


def sectors(universe: list[dict]) -> list[dict]:
    by: dict[str, dict] = {}
    for r in universe:
        s = by.setdefault(r["sector_id"], {"id": r["sector_id"], "pt": r["sector"], "en": r["sector_en"], "count": 0})
        s["count"] += 1
    return sorted(by.values(), key=lambda s: (-s["count"], s["pt"]))


def resolve(query: str, universe: list[dict]) -> tuple[str, str | None]:
    """(sector id, highlighted ticker) for a ticker of the universe or a sector name (id, pt or en; prefix ok)."""
    q = query.strip().upper()
    for r in universe:
        if r["ticker"] == q:
            return r["sector_id"], q
    secs = sectors(universe)
    f = _fold(query)
    exact = [s for s in secs if f in (s["id"], _fold(s["pt"]), _fold(s["en"]))]
    if exact:
        return exact[0]["id"], None
    partial = [s for s in secs if f and (f in _fold(s["pt"]) or f in _fold(s["en"]))]
    if len(partial) == 1:
        return partial[0]["id"], None
    if partial:
        raise ValueError(f"'{query}' é ambíguo: {', '.join(s['pt'] for s in partial)}"
                         f" / '{query}' is ambiguous: {', '.join(s['en'] for s in partial)}")
    raise LookupError(f"'{query}' não é ticker do {INDEX} nem setor B3 — setores: {', '.join(s['pt'] for s in secs)}"
                      f" / '{query}' is neither an {INDEX} ticker nor a B3 sector — sectors: {', '.join(s['en'] for s in secs)}")


def _records(tickers: list[str]) -> tuple[dict, list[str], list[str]]:
    if config.MODE == "fixtures":
        rows = comps.fixture_comps(fixtures.TICKER, [], 30)["rows"]
        recs = {r["ticker"]: r for r in rows}
        return recs, [t for t in tickers if t not in recs], []
    res = brapi_pro.fundamentals(tickers)
    return {t: comps.metrics(rec) for t, rec in res["records"].items()}, res["missing"], res["errors"]


def box(xs: list[float]) -> dict:
    xs = sorted(xs)
    if not xs:
        return {"n": 0}
    q1, med, q3 = statistics.quantiles(xs, n=4, method="inclusive") if len(xs) > 1 else (xs[0], xs[0], xs[0])
    return {"n": len(xs), "min": xs[0], "q1": q1, "median": med, "q3": q3, "max": xs[-1], "mean": statistics.fmean(xs)}


def percentile(x: float, xs: list[float]) -> float:
    """Mid-rank percentile in [0, 1] (ties share the midpoint; a sector of one sits at 0.5)."""
    below = sum(1 for v in xs if v < x)
    equal = sum(1 for v in xs if v == x)
    return (below + 0.5 * equal) / len(xs)


def fit(points: list[tuple[float, float]]) -> dict | None:
    """OLS y = a + b·x with r²; None under three points or with no spread in x."""
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    if len(points) < 3 or min(xs) == max(xs):
        return None
    mx, my = statistics.fmean(xs), statistics.fmean(ys)
    sxx = sum((x - mx) ** 2 for x in xs)
    b = sum((x - mx) * (y - my) for x, y in points) / sxx
    a = my - b * mx
    sst = sum((y - my) ** 2 for y in ys)
    sse = sum((y - a - b * x) ** 2 for x, y in points)
    return {"intercept": a, "slope": b, "r2": 1 - sse / sst if sst else None, "n": len(points)}


def analyse(rows: list[dict]) -> dict:
    """Adds pct_<key>, score and rank to rows; returns boxes and the ROE x P/VP fit."""
    boxes = {}
    for key, higher in MULTIPLES:
        xs = [r[key] for r in rows if r.get(key) is not None]
        boxes[key] = box(xs)
        for r in rows:
            r[f"pct_{key}"] = percentile(r[key], xs) if r.get(key) is not None else None
    for r in rows:
        oriented = [r[f"pct_{k}"] if higher else 1 - r[f"pct_{k}"] for k, higher in MULTIPLES if r[f"pct_{k}"] is not None]
        r["score"] = statistics.fmean(oriented) if len(oriented) >= MIN_SCORED else None
    ranked = sorted((r for r in rows if r["score"] is not None), key=lambda r: -r["score"])
    for i, r in enumerate(ranked, 1):
        r["rank"] = i
    line = fit([(r["roe"], r["pvp"]) for r in rows if r.get("roe") is not None and r.get("pvp") is not None])
    for r in rows:
        r.setdefault("rank", None)
        has = line and r.get("roe") is not None and r.get("pvp") is not None
        r["pvp_residual"] = r["pvp"] - (line["intercept"] + line["slope"] * r["roe"]) if has else None
    return {"boxes": boxes, "fit": line}


def panel(query: str | None) -> dict:
    universe, meta = _universe()
    secs = sectors(universe)
    if not query:
        return {"sectors": secs, "index": INDEX, **meta}
    sid, highlight = resolve(query, universe)
    mem = [r for r in universe if r["sector_id"] == sid]
    recs, missing, errors = _records([r["ticker"] for r in mem])
    keep = ("price", "market_cap", "ev", *(k for k, _ in MULTIPLES), "net_margin", "net_debt_ebitda",
            "basis", "notes", "stale", "ingested_at")
    rows = [{"ticker": r["ticker"], "weight": r["weight"], "subsector": r["subsector"],
             **{k: recs.get(r["ticker"], {}).get(k) for k in keep}, "name": recs.get(r["ticker"], {}).get("name") or r["name"],
             "has_data": r["ticker"] in recs} for r in mem]
    stats = analyse(rows)
    ingested = [r["ingested_at"] for r in rows if r.get("ingested_at")]
    sec = next(s for s in secs if s["id"] == sid)
    return {"sector": sec, "sectors": secs, "highlight": highlight, "index": INDEX, "rows": rows, **stats,
            "multiples": [{"key": k, "higher_is_better": h, **next({"pt": pt, "en": en, "kind": kind}
                          for mk, pt, en, kind in comps.METRICS if mk == k)} for k, h in MULTIPLES],
            "missing": missing, "errors": errors, "members_source": meta["source"],
            "members_ingested_at": meta["ingested_at"],
            "source": fixtures.SOURCE if config.MODE == "fixtures" else brapi_pro.SOURCE,
            "ingested_at": min(ingested) if ingested else meta["ingested_at"],
            "stale": meta["stale"] or any(r.get("stale") for r in rows)}


def h_sector(q):
    """SETOR sector panel: members, multiples, boxes, ranking and ROE x P/VP fit (no q: the list of sectors).

    q: q= sector name (pt/en, prefix ok) or a ticker of the IBrA"""
    return panel(q.get("q"))


ROUTES_GET = [(r"^/api/sectorpanel$", h_sector)]
