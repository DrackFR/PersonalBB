"""BLRV / FIRV / CCA / TED / SS / MSM / MOSB: bond relative value, spread monitor and most-active bonds (public data).

  GET /api/bondrv/credit?market=US&ids=     US / global credit: ICE BofA option-adjusted spread indices (FRED, keyless
                                            fredgraph.csv) by rating (AAA … CCC), maturity bucket (1–3Y … 15Y+) and
                                            region (EM corporates, euro HY): level, changes, 5-year percentile and z-score,
                                            and the differentials that price relative credit (BBB−A, BB−BBB, HY−IG,
                                            CCC−B, EM−US IG, 15Y+ − 1–3Y credit curve). History of the chosen ids.
  GET /api/bondrv/credit?market=BR&index=&q= Brazilian credit: every debenture with an ANBIMA indicative rate, its
                                            spread over the matching benchmark — DI+ rows: the spread itself; IPCA+: rate −
                                            NTN-B curve (Nelson-Siegel on the ANBIMA NTN-B indicative rates) at the same
                                            duration; prefixados: rate − the LTN/NTN-F curve — and the peer residual to the
                                            family's own spread curve (pxam.deb_rows) with its z-score: rich (< 0) / cheap.
  GET /api/bondrv/money                     TED-style funding spreads (LIBOR is gone, so FRED's TEDRATE ended in 2022):
                                            US 3M AA financial CP − 3M T-bill, SOFR − 3M T-bill, EFFR − SOFR; euro 3M
                                            EURIBOR (monthly, OECD via FRED) − €STR monthly mean; Brazil CDI − Selic over.
  GET /api/bondrv/swap                      Brazil swap spreads: DI1 zero (B3 DI × pré) − Tesouro prefixado yield at each
                                            title's maturity (curves.br_curve), plus NTN-B breakevens. US: no free SOFR swap
                                            curve, so the US side shows the Treasury curve only (see notes).
  GET /api/bondrv/active?market=BR|US       MOSB: BR — most traded fixed-income instruments of the latest B3 session (BDI
                                            "ConsolidatedRecords": debentures, CRI, CRA, notes…) ranked by volume and number
                                            of trades; US — FINRA TRACE monthly volumes by category (public workbook) and,
                                            with a FINRA API key, daily corporate market breadth (advances / declines /
                                            52-week highs and lows). FINRA's per-CUSIP most-active list is not offered to
                                            automated clients.
"""

import math
import statistics
from datetime import date, timedelta

from . import config, fixtures
from .net import SourceError, now_iso

FRED_URL = "https://fred.stlouisfed.org/series/"
CREDIT = [  # id, group, label pt, label en
    ("BAMLC0A0CM", "rating", "IG EUA (todas)", "US IG (all)"),
    ("BAMLC0A1CAAA", "rating", "AAA", "AAA"),
    ("BAMLC0A2CAA", "rating", "AA", "AA"),
    ("BAMLC0A3CA", "rating", "A", "A"),
    ("BAMLC0A4CBBB", "rating", "BBB", "BBB"),
    ("BAMLH0A1HYBB", "rating", "BB", "BB"),
    ("BAMLH0A2HYB", "rating", "B", "B"),
    ("BAMLH0A3HYC", "rating", "CCC e abaixo", "CCC & lower"),
    ("BAMLH0A0HYM2", "rating", "HY EUA (todas)", "US HY (all)"),
    ("BAMLC1A0C13Y", "maturity", "IG 1–3 anos", "IG 1–3Y"),
    ("BAMLC2A0C35Y", "maturity", "IG 3–5 anos", "IG 3–5Y"),
    ("BAMLC3A0C57Y", "maturity", "IG 5–7 anos", "IG 5–7Y"),
    ("BAMLC4A0C710Y", "maturity", "IG 7–10 anos", "IG 7–10Y"),
    ("BAMLC7A0C1015Y", "maturity", "IG 10–15 anos", "IG 10–15Y"),
    ("BAMLC8A0C15PY", "maturity", "IG 15+ anos", "IG 15Y+"),
    ("BAMLEMCBPIOAS", "region", "Emergentes corporativo", "EM corporates"),
    ("BAMLEMIBHGCRPIOAS", "region", "Emergentes IG", "EM IG"),
    ("BAMLEMHBHYCRPIOAS", "region", "Emergentes HY", "EM HY"),
    ("BAMLHE00EHYIOAS", "region", "Euro HY", "Euro HY"),
]
DIFFS = [("BBB−A", "BAMLC0A4CBBB", "BAMLC0A3CA"), ("BB−BBB", "BAMLH0A1HYBB", "BAMLC0A4CBBB"),
         ("HY−IG", "BAMLH0A0HYM2", "BAMLC0A0CM"), ("CCC−B", "BAMLH0A3HYC", "BAMLH0A2HYB"),
         ("EM−US IG", "BAMLEMCBPIOAS", "BAMLC0A0CM"), ("15Y+ − 1–3Y", "BAMLC8A0C15PY", "BAMLC1A0C13Y")]
WINDOW_Y = 5
LAGS = {"1w": 7, "1m": 30, "3m": 91, "1y": 365}
MONEY_FRED = ("DCPF3M", "DTB3", "IR3TIB01EZM156N", "SOFR", "EFFR", "ECBESTRVOLWGTTRMDMNRT")


# ------------------------------------------------------------------ pure

def value_at(points: list[tuple[str, float]], day: str) -> float | None:
    """Last value on or before `day` (points ascending)."""
    best = None
    for d, v in points:
        if d > day:
            break
        best = v
    return best


def stats(points: list[tuple[str, float]], scale: float = 100.0, window_y: int = WINDOW_Y) -> dict:
    """Last level (× scale), changes over LAGS, percentile and z-score of the last value in the trailing window."""
    if not points:
        return {"last": None, "date": None}
    d_last, v_last = points[-1]
    out = {"last": v_last * scale, "date": d_last}
    end = date.fromisoformat(d_last)
    for k, days in LAGS.items():
        v = value_at(points, (end - timedelta(days=days)).isoformat())
        out[f"chg_{k}"] = (v_last - v) * scale if v is not None else None
    cut = (end - timedelta(days=365 * window_y)).isoformat()
    win = [v for d, v in points if d >= cut]
    if len(win) >= 20:
        out["pct_window"] = 100 * sum(1 for v in win if v <= v_last) / len(win)
        sd = statistics.pstdev(win)
        out["z_window"] = (v_last - statistics.fmean(win)) / sd if sd else None
        out["min_window"], out["max_window"] = min(win) * scale, max(win) * scale
    else:
        out.update(pct_window=None, z_window=None, min_window=None, max_window=None)
    return out


def diff_series(a: list[tuple[str, float]], b: list[tuple[str, float]]) -> list[tuple[str, float]]:
    """a − b on the dates of a, b carried forward (monthly series against daily ones)."""
    out, j, last = [], 0, None
    for d, v in a:
        while j < len(b) and b[j][0] <= d:
            last = b[j][1]
            j += 1
        if last is not None:
            out.append((d, v - last))
    return out


def monthly_mean(points: list[tuple[str, float]]) -> list[tuple[str, float]]:
    by: dict[str, list[float]] = {}
    for d, v in points:
        by.setdefault(d[:7], []).append(v)
    return [(f"{m}-01", sum(v) / len(v)) for m, v in sorted(by.items())]


def thin(points: list[tuple[str, float]], max_points: int = 600) -> list[tuple[str, float]]:
    if len(points) <= max_points:
        return points
    step = math.ceil(len(points) / max_points)
    out = points[::step]
    return out if out[-1] == points[-1] else out + [points[-1]]


def zscores(xs: list[float | None]) -> list[float | None]:
    vals = [x for x in xs if x is not None]
    if len(vals) < 3:
        return [None] * len(xs)
    m, sd = statistics.fmean(vals), statistics.pstdev(vals)
    return [(x - m) / sd if x is not None and sd else None for x in xs]


# ------------------------------------------------------------------ data access

def _synthetic(sid: str, years: int, base: float, vol: float) -> list[tuple[str, float]]:
    import random
    rng = random.Random(sum(map(ord, sid)))
    out, v, d = [], base, date.today() - timedelta(days=365 * years)
    while d <= date.today():
        if d.weekday() < 5:
            v = max(0.01, v + rng.gauss(0, vol))
            out.append((d.isoformat(), round(v, 4)))
        d += timedelta(days=1)
    return out


def fred_many(ids: list[str], years: int) -> tuple[dict[str, list[tuple[str, float]]], dict]:
    if config.MODE == "fixtures":
        return ({i: _synthetic(i, years, 1.0 + (k % 7) * 0.6, 0.02) for k, i in enumerate(ids)},
                {"source": fixtures.SOURCE, "ingested_at": None, "stale": False, "fixture": True})
    from .sources import fred
    start = (date.today() - timedelta(days=365 * years + 10)).isoformat()
    data, ing, stale = fred.public_many(ids, start)
    return ({k: [tuple(p) for p in v] for k, v in data.items()},
            {"source": "FRED (ICE BofA / Fed / OECD)", "url": FRED_URL, "ingested_at": ing, "stale": stale, "fixture": False})


# ------------------------------------------------------------------ credit

def credit_us(ids: list[str] | None = None) -> dict:
    allids = [c[0] for c in CREDIT]
    data, meta = fred_many(allids, WINDOW_Y + 1)
    rows = []
    for sid, group, pt, en in CREDIT:
        pts = data.get(sid) or []
        rows.append({"id": sid, "group": group, "name": [pt, en], "unit": "bp", **stats(pts), "url": FRED_URL + sid})
    diffs = []
    for name, a, b in DIFFS:
        s = diff_series(data.get(a) or [], data.get(b) or [])
        diffs.append({"id": name, "a": a, "b": b, "unit": "bp", **stats(s)})
    want = [i for i in (ids or ["BAMLC0A0CM", "BAMLC0A4CBBB", "BAMLH0A0HYM2"]) if i in allids][:6]
    hist = {i: [(d, v * 100) for d, v in thin(data.get(i) or [])] for i in want}
    return {"market": "US", "rows": rows, "diffs": diffs, "history": hist, **meta,
            "notes": [{"pt": "Spreads ajustados por opcionalidade (OAS) dos índices ICE BofA, em bp sobre a curva de Treasuries; percentil e z-score nos últimos 5 anos.",
                       "en": "ICE BofA index option-adjusted spreads (OAS), bp over the Treasury curve; percentile and z-score over the last 5 years."},
                      {"pt": "Níveis de índice, não de emissor: spreads por papel exigem preços TRACE por CUSIP (API FINRA com chave) ou cotações pagas.",
                       "en": "Index levels, not single names: per-bond spreads need TRACE per-CUSIP prices (FINRA API with a key) or paid quotes."}]}


def _sov_fits() -> tuple[dict, dict]:
    """Nelson-Siegel fits of the ANBIMA government curves: {"ipca": NTN-B, "pre": LTN+NTN-F}."""
    from . import pxam
    from .calendar_br import business_days
    from .sources import anbima_tpf
    a = anbima_tpf.latest()
    pts: dict[str, list] = {}
    for r in a["rows"]:
        fam = {"NTN-B": "ipca", "LTN": "pre", "NTN-F": "pre"}.get(r["kind"])
        if fam and r["rate"] is not None:
            t = business_days(date.fromisoformat(r["date"]), date.fromisoformat(r["maturity"])) / 252
            pts.setdefault(fam, []).append((t, r["rate"]))
    return {f: pxam.ns_fit(p) for f, p in pts.items()}, {"source": a["source"], "date": a["date"], "url": a["url"]}


def credit_br(q: str = "", family: str | None = None) -> dict:
    from . import pxam
    base = pxam.deb(q, family)
    try:
        fits, sov = _sov_fits()
    except (SourceError, LookupError) as e:
        fits, sov = {}, {"error": str(e)}
    rows = base["rows"]
    for r in rows:
        fam, d = r["family"], r["duration"]
        if fam == "di_spread":
            r["spread_bp"], r["benchmark"] = r["rate"] * 100, "CDI"
        elif fam in ("ipca", "pre") and fits.get(fam) and d:
            gov = pxam.ns_eval(fits[fam], d)
            r["benchmark_rate"] = gov
            r["spread_bp"] = (r["rate"] - gov) * 100 if gov is not None else None
            r["benchmark"] = "NTN-B" if fam == "ipca" else "LTN/NTN-F"
        else:
            r["spread_bp"], r["benchmark"] = None, None
    by: dict[str, list[dict]] = {}
    for r in rows:
        by.setdefault(r["family"], []).append(r)
    summary = []
    for fam, rs in by.items():
        for r, z in zip(rs, zscores([x.get("residual_bp") for x in rs])):
            r["residual_z"] = z
        sp = [x["spread_bp"] for x in rs if x.get("spread_bp") is not None]
        summary.append({"family": fam, "count": len(rs), "median_spread_bp": statistics.median(sp) if sp else None,
                        "p25_spread_bp": _q(sp, 0.25), "p75_spread_bp": _q(sp, 0.75)})
    return {"market": "BR", "date": base["date"], "rows": rows, "count": len(rows), "summary": summary,
            "benchmark": sov, "models": base["models"], "source": f"{base['source']} (debêntures + títulos públicos)",
            "url": base.get("url"), "fixture": base.get("fixture"), "errors": base.get("errors"),
            "notes": [{"pt": "Spread DI+ = a própria taxa indicativa; IPCA+ e prefixados: taxa − curva soberana (Nelson-Siegel nas taxas indicativas ANBIMA de NTN-B ou LTN/NTN-F) na mesma duration.",
                       "en": "DI+ spread = the indicative rate itself; IPCA+ and fixed-rate: rate − sovereign curve (Nelson-Siegel on ANBIMA NTN-B or LTN/NTN-F indicative rates) at the same duration."},
                      {"pt": "Resíduo = taxa − curva da própria família (pares de mesmo indexador); z-score dentro da família. Negativo = caro, positivo = barato.",
                       "en": "Residual = rate − the family's own curve (same-index peers); z-score within the family. Negative = rich, positive = cheap."},
                      {"pt": "Rating de crédito não tem fonte gratuita estruturada no Brasil: a comparação é por indexador e duration.",
                       "en": "Brazilian credit ratings have no free structured source: peers are grouped by index and duration."}]}


def _q(xs: list[float], p: float) -> float | None:
    if not xs:
        return None
    s = sorted(xs)
    k = (len(s) - 1) * p
    lo, hi = math.floor(k), math.ceil(k)
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


# ------------------------------------------------------------------ money (TED-style)

def _rfr(rid: str, years: int) -> tuple[list[tuple[str, float]], dict]:
    from . import rfr
    s = rfr.series(rid, years)
    return [tuple(p) for p in s.get("points") or []], {"source": s.get("source"), "ingested_at": s.get("ingested_at"), "stale": s.get("stale")}


def money(years: int = 5) -> dict:
    fred_data, fmeta = fred_many(list(MONEY_FRED), years)
    errors, metas = {}, {"FRED": fmeta}
    rates = {"SOFR": fred_data.get("SOFR") or [], "EFFR": fred_data.get("EFFR") or [],
             "ESTR": fred_data.get("ECBESTRVOLWGTTRMDMNRT") or []}
    for rid in ("CDI", "SELIC"):
        try:
            rates[rid], metas[rid] = _rfr(rid, years)
        except (SourceError, LookupError, KeyError) as e:
            rates[rid], errors[rid] = [], str(e)
    defs = [
        ("CP_TBILL", "US", ["CP financeiro AA 3M − T-bill 3M", "3M AA financial CP − 3M T-bill"], fred_data.get("DCPF3M") or [], fred_data.get("DTB3") or [],
         ["Substituto do TED (LIBOR 3M − T-bill) com dados gratuitos: risco bancário de curto prazo.", "Free stand-in for the TED spread (3M LIBOR − T-bill): short-term bank credit risk."]),
        ("SOFR_TBILL", "US", ["SOFR − T-bill 3M", "SOFR − 3M T-bill"], rates["SOFR"], fred_data.get("DTB3") or [],
         ["Repo com garantia de Treasuries contra o T-bill: escassez de colateral e oferta de bills.", "Treasury repo against bills: collateral scarcity and bill supply."]),
        ("EFFR_SOFR", "US", ["Fed funds efetiva − SOFR", "EFFR − SOFR"], rates["EFFR"], rates["SOFR"],
         ["Sem garantia contra com garantia no overnight.", "Unsecured versus secured overnight."]),
        ("EURIBOR_ESTR", "EA", ["EURIBOR 3M − €STR (média mensal)", "3M EURIBOR − €STR (monthly mean)"], fred_data.get("IR3TIB01EZM156N") or [], monthly_mean(rates["ESTR"]),
         ["Equivalente europeu do TED/FRA-OIS (mensal, OECD via FRED).", "Euro analogue of TED / FRA-OIS (monthly, OECD via FRED)."]),
        ("CDI_SELIC", "BR", ["CDI − Selic over", "CDI − Selic overnight"], rates["CDI"], rates["SELIC"],
         ["Interbancário sem garantia contra compromissadas com títulos públicos.", "Unsecured interbank versus government-bond repo."]),
    ]
    out = []
    for sid, region, name, a, b, desc in defs:
        s = diff_series(a, b)
        out.append({"id": sid, "region": region, "name": name, "desc": desc, "unit": "bp", **stats(s),
                    "points": [(d, v * 100) for d, v in thin(s, 500)]})
    return {"series": out, "errors": errors, "sources": metas, "source": "FRED + NY Fed + ECB + BCB",
            "fixture": config.MODE == "fixtures", "url": FRED_URL + "DCPF3M",
            "notes": [{"pt": "O TED clássico (LIBOR 3M − T-bill 3M) acabou com a LIBOR em 2023; o FRED encerrou o TEDRATE em 2022.",
                       "en": "The classic TED spread (3M LIBOR − 3M T-bill) ended with LIBOR in 2023; FRED discontinued TEDRATE in 2022."}]}


# ------------------------------------------------------------------ swap spreads (BR)

def swap() -> dict:
    from . import curves
    c = curves.br_curve()
    rows = []
    for t in c.get("titles") or []:
        if t.get("di") is None or t.get("rate") is None:
            continue
        nominal = t["kind"] in ("LTN", "NTN-F")
        rows.append({"symbol": t["symbol"], "name": t["name"], "kind": t["kind"], "maturity": t["maturity"], "du": t["du"],
                     "years": t["years"], "bond_rate": t["rate"], "di": t["di"],
                     "swap_spread_bp": (t["di"] - t["rate"]) * 100 if nominal else None,
                     "breakeven": t.get("bei") if not nominal else None})
    return {"market": "BR", "date": c.get("date"), "td_date": c.get("td_date"), "rows": rows, "sources": c.get("sources"),
            "source": "B3 DI1 + Tesouro Direto", "fixture": c.get("fixture", False),
            "notes": [{"pt": "Swap spread = DI1 zero (swap DI × pré) − taxa do título prefixado no mesmo prazo (DU/252). Positivo = título rende menos que o swap.",
                       "en": "Swap spread = DI1 zero (DI × fixed swap) − the fixed-rate bond's yield at the same tenor (DU/252). Positive = bond yields less than the swap."},
                      {"pt": "EUA: não há curva gratuita de swaps SOFR (ICE e CME não publicam para clientes automáticos), então não há swap spread americano.",
                       "en": "US: there is no free SOFR swap curve (ICE and CME do not publish to automated clients), so there is no US swap spread."}]}


# ------------------------------------------------------------------ most active (MOSB)

def rank_active(rows: list[dict], anbima: dict[str, dict] | None = None, top: int = 50) -> tuple[list[dict], dict]:
    """SND trade rows -> (debentures ranked by volume, totals); the ANBIMA indicative rate joined by code."""
    anbima = anbima or {}
    items = []
    for r in rows:
        a = anbima.get(r["code"]) or {}
        items.append({**r, "index_label": a.get("index_label"), "rate": a.get("rate"), "maturity": a.get("maturity"),
                      "spread_pu_pct": (r["pu_max"] - r["pu_min"]) / r["pu_avg"] * 100 if r.get("pu_avg") and r.get("pu_max") is not None
                      and r.get("pu_min") is not None else None})
    items.sort(key=lambda x: (-(x["volume"] or 0), -(x["trades"] or 0)))
    for i, x in enumerate(sorted(items, key=lambda x: -(x["trades"] or 0)), 1):
        x["rank_trades"] = i
    totals = {"instruments": len(items), "volume": sum(x["volume"] or 0 for x in items),
              "trades": sum(x["trades"] or 0 for x in items),
              "top10_share": (sum(x["volume"] or 0 for x in items[:10]) / sum(x["volume"] or 0 for x in items) * 100)
              if items and sum(x["volume"] or 0 for x in items) else None}
    return items[:top], totals


def active(market: str, top: int = 50) -> dict:
    if market == "BR":
        from .sources import snd_trades
        t = snd_trades.latest()
        anb = {}
        if not t["fixture"]:
            try:
                from . import debentures
                anb, _, _ = debentures.anbima_latest()
            except (SourceError, LookupError, OSError):
                anb = {}
        items, totals = rank_active(t["rows"], anb, top)
        return {"market": "BR", "date": t["date"], "items": items, "totals": totals, "source": t["source"], "url": t["url"],
                "ingested_at": t["ingested_at"], "stale": t["stale"], "fixture": t["fixture"],
                "notes": [{"pt": "Negócios do mercado secundário de debêntures registrados na B3 (SND), por papel, no último dia útil com negócios; volume = quantidade × PU médio. Taxa = indicativa ANBIMA do mesmo papel.",
                           "en": "Secondary-market debenture trades registered at B3 (SND), per bond, on the latest business day with trades; volume = quantity × average PU. Rate = ANBIMA indicative rate of the same bond."}]}
    if market == "US":
        from .sources import finra_trace as ft
        out = {"market": "US", "errors": {}}
        try:
            m = ft.monthly()
            out.update(monthly=m["rows"], asof=m.get("asof"), source=m.get("source"), url=m.get("url"),
                       ingested_at=m.get("ingested_at"), stale=m.get("stale"))
        except (SourceError, ValueError) as e:
            out["monthly"], out["errors"]["monthly"] = [], str(e)
        try:
            out["breadth"] = ft.aggregate("corporate")
        except (SourceError, ValueError) as e:
            out["breadth"], out["errors"]["breadth"] = None, str(e)
        out["fixture"] = config.MODE == "fixtures"
        out.setdefault("source", ft.SOURCE)
        out["notes"] = [{"pt": "A lista de títulos mais negociados por CUSIP da FINRA fica no site (Morningstar) e não é oferecida a clientes automáticos; aqui: volumes TRACE por categoria e, com chave FINRA, amplitude diária (altas, baixas, máximas e mínimas de 52 semanas).",
                         "en": "FINRA's per-CUSIP most-active list lives on its website (Morningstar) and is not offered to automated clients; here: TRACE volumes by category and, with a FINRA key, daily breadth (advances, declines, 52-week highs and lows)."}]
        return out
    raise ValueError("market: BR ou US / market: BR or US")


# ------------------------------------------------------------------ routes

def h_credit(q):
    market = (q.get("market") or "US").upper()
    if market == "US":
        ids = [i.strip().upper() for i in (q.get("ids") or "").split(",") if i.strip()] or None
        out = credit_us(ids)
    elif market == "BR":
        fam = (q.get("index") or "").lower() or None
        if fam and fam not in ("di_spread", "di_pct", "ipca", "pre", "igpm"):
            raise ValueError("index: di_spread, di_pct, ipca, pre ou igpm / index: di_spread, di_pct, ipca, pre or igpm")
        out = credit_br(q.get("q") or "", fam)
    else:
        raise ValueError("market: US ou BR / market: US or BR")
    out["fetched_at"] = now_iso()
    return out


def h_money(q):
    try:
        years = max(1, min(20, int(q.get("years") or 5)))
    except ValueError:
        raise ValueError("years: 1 a 20 / years: 1 to 20") from None
    return {**money(years), "fetched_at": now_iso()}


def h_swap(q):
    return {**swap(), "fetched_at": now_iso()}


def h_active(q):
    try:
        top = max(5, min(200, int(q.get("top") or 50)))
    except ValueError:
        raise ValueError("top: 5 a 200 / top: 5 to 200") from None
    return {**active((q.get("market") or "BR").upper(), top), "fetched_at": now_iso()}


ROUTES_GET = [
    (r"^/api/bondrv/credit$", h_credit),
    (r"^/api/bondrv/money$", h_money),
    (r"^/api/bondrv/swap$", h_swap),
    (r"^/api/bondrv/active$", h_active),
]
