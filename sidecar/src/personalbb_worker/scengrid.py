"""SCEN grid: historical and factor-shock scenarios on the LEDGER portfolio and a B3 index, by class (Port / Bmrk / Diff).

GET /api/scengrid?bench=IBOV&group=sector|asset_class|ccy&scen=<ids,…>&custom=<JSON list>

Historical scenario (an event window between two closes): each security's total return over the window — the move of
its dividend-adjusted close from the last close on or before the start to the last one on or before the end, each at
most 7 days before the date — and, without prices then, a proxy flagged as such, scaled in log space so it stays above
−100%: Brazilian assets exp(β ln(1 + Ibovespa) + β_USD ln(1 + USD/BRL)) − 1 (β = the model's 1-year beta descriptor,
else 1; β_USD = the model's USD exposure); foreign assets (1 + S&P 500)^β_SPX × (1 + USD/BRL) − 1. A class's return
= Σ w_i r_i / Σ w_i over its securities (today's weights: the portfolio's and the index's theoretical portfolio), the
total = Σ w_i r_i; Diff = Port − Bmrk.
P&L in R$ = the portfolio's value × its total return (today's holdings, static: no rebalancing, liquidity or convexity).
Factor-shock scenario (custom): factor returns in % (e.g. {"MKT": -10, "USD": 8}); with propagate, the other factors
move by their conditional mean given the shocked ones, E[f_o | f_s] = Σ_os Σ_ss⁻¹ f_s (factor covariance of PBB-BR1);
a security's return = Σ_k x_ik f_k (no specific return).
"""

import json
import math
from datetime import date, timedelta

from . import riskmodel as rm

LIBRARY = [  # id, pt, en, start close, end close, kind
    ("GFC08", "Crise de 2008 (pico → fundo)", "2008 crisis (peak → trough)", "2008-05-20", "2008-10-27", "global"),
    ("LEHMAN08", "Quebra do Lehman 2008", "Lehman collapse 2008", "2008-09-12", "2008-10-27", "global"),
    ("REBOUND09", "Rebote dos mercados 2009", "Equity markets rebound 2009", "2009-03-09", "2009-06-01", "global"),
    ("FLASH10", "Queda do petróleo / flash crash, maio 2010", "Oil price drop / flash crash, May 2010", "2010-05-03", "2010-05-25", "global"),
    ("LIBYA11", "Choque do petróleo (Líbia), fev 2011", "Libya oil shock, Feb 2011", "2011-02-18", "2011-03-16", "global"),
    ("USDOWN11", "Rebaixamento dos EUA, ago 2011", "US downgrade, Aug 2011", "2011-07-22", "2011-08-08", "global"),
    ("TAPER13", "Taper tantrum 2013", "Taper tantrum 2013", "2013-05-21", "2013-06-24", "global"),
    ("CHINA15", "Desvalorização chinesa / Grécia 2015", "China devaluation / Greece 2015", "2015-08-10", "2015-08-24", "global"),
    ("IMPEACH16", "Rali do impeachment 2016", "Impeachment rally 2016", "2016-01-26", "2016-04-18", "brazil"),
    ("JOESLEY", "Joesley Day (17→18/05/2017)", "Joesley Day (May 17→18, 2017)", "2017-05-17", "2017-05-18", "brazil"),
    ("TRUCK18", "Greve dos caminhoneiros 2018", "2018 truckers' strike", "2018-05-15", "2018-06-18", "brazil"),
    ("ELEIC18", "Rali eleitoral 2018", "2018 election rally", "2018-09-14", "2018-10-29", "brazil"),
    ("COVID", "Covid-19 (fev → mar 2020)", "Covid-19 crash (Feb → Mar 2020)", "2020-02-19", "2020-03-23", "global"),
    ("COVIDREB", "Rebote pós-Covid 2020", "Post-Covid rebound 2020", "2020-03-23", "2020-06-08", "global"),
    ("FED22", "Aperto do Fed 2022 (jan → out)", "2022 Fed tightening (Jan → Oct)", "2022-01-03", "2022-10-12", "global"),
    ("FISC24", "Estresse fiscal BR 2024 (set → dez)", "Brazil fiscal stress 2024 (Sep → Dec)", "2024-09-30", "2024-12-18", "brazil"),
    ("TARIFF25", "Tarifas dos EUA, abr 2025", "US tariffs, Apr 2025", "2025-04-02", "2025-04-08", "global"),
]
COLUMN_SETS = {
    "default": ["REBOUND09", "CHINA15", "LIBYA11", "GFC08", "FLASH10"],
    "brazil": ["IMPEACH16", "JOESLEY", "TRUCK18", "ELEIC18", "FISC24"],
    "crises": ["GFC08", "LEHMAN08", "USDOWN11", "COVID", "FED22", "TARIFF25"],
    "rallies": ["REBOUND09", "IMPEACH16", "ELEIC18", "COVIDREB"],
    "all": [s[0] for s in LIBRARY],
}
PRESET_SHOCKS = [
    {"id": "C_MKT10", "pt": "Mercado −10%", "en": "Market −10%", "shocks": {"MKT": -10}, "propagate": True},
    {"id": "C_USD10", "pt": "Dólar +10%", "en": "USD/BRL +10%", "shocks": {"USD": 10}, "propagate": True},
    {"id": "C_SPX15", "pt": "S&P 500 −15%", "en": "S&P 500 −15%", "shocks": {"SPX": -15}, "propagate": True},
    {"id": "C_MOMCR", "pt": "Reversão do momento", "en": "Momentum crash", "shocks": {"MOM": -6}, "propagate": False},
]
MAX_GAP = 7
GROUPINGS = ("sector", "asset_class", "ccy")


# ---------------------------------------------------------------- pure pieces

def level_on(levels: dict[str, float], day: str, max_gap: int = MAX_GAP) -> float | None:
    """Last level on or before `day`, at most max_gap days earlier."""
    d = date.fromisoformat(day)
    for k in range(max_gap + 1):
        v = levels.get((d - timedelta(days=k)).isoformat())
        if v:
            return v
    return None


def window_return(levels: dict[str, float] | None, start: str, end: str) -> float | None:
    if not levels:
        return None
    a, b = level_on(levels, start), level_on(levels, end)
    return b / a - 1 if a and b else None


def _log1p(r: float) -> float:
    return math.log(max(1.0 + r, 1e-9))


def proxy_return(kind: str, beta: float | None, x_usd: float, x_spx: float, ibov: float | None, usd: float | None,
                 spx: float | None) -> float | None:
    """β-scaled move in log space: exp(β ln(1 + R)) − 1 equals β·R to first order and stays above −100% for a long
    position over a large window (a linear β × −60% with β = 2.8 would be −168%)."""
    if kind == "foreign":
        if spx is None or usd is None:
            return None
        return math.exp(x_spx * _log1p(spx)) * (1 + usd) - 1
    if ibov is None:
        return None
    g = (beta if beta is not None else 1.0) * _log1p(ibov) + (x_usd * _log1p(usd) if usd is not None else 0.0)
    return math.exp(g) - 1


def conditional_shocks(F: list[list[float]], fids: list[str], shocks: dict[str, float], propagate: bool) -> list[float]:
    """Factor returns (decimal) of a shock scenario: the given ones and, with propagate, the conditional mean of the rest."""
    K = len(fids)
    f = [0.0] * K
    s_idx = [fids.index(k) for k in shocks if k in fids]
    for k, v in shocks.items():
        if k in fids:
            f[fids.index(k)] = v / 100.0
    if propagate and s_idx:
        Sss = rm.la.sym_sub(F, s_idx)
        sol = rm.la.solve_spd(Sss, [f[i] for i in s_idx])
        for o in range(K):
            if o not in s_idx:
                f[o] = sum(F[o][s] * v for s, v in zip(s_idx, sol))
    return f


def aggregate(rows: list[dict], sids: list[str], key) -> tuple[dict, list[dict]]:
    """(total, classes): Port / Bmrk / Diff returns per scenario. rows: {wp, wb, cells: {sid: {"ret"}}, class keys}."""
    def cell(members, sid):
        out = {}
        for side, wk in (("port", "wp"), ("bench", "wb")):
            ws = [(r[wk], r["cells"][sid]["ret"]) for r in members if r[wk] and r["cells"].get(sid, {}).get("ret") is not None]
            tw = sum(w for w, _ in ws)
            out[side] = sum(w * x for w, x in ws) / tw if tw > 0 else None
        out["diff"] = out["port"] - out["bench"] if out["port"] is not None and out["bench"] is not None else None
        return out
    total = {"wp": sum(r["wp"] for r in rows), "wb": sum(r["wb"] for r in rows), "cells": {s: cell(rows, s) for s in sids}}
    groups: dict[str, list[dict]] = {}
    names: dict[str, tuple[str, str]] = {}
    for r in rows:
        k, pt, en = key(r)
        groups.setdefault(k, []).append(r)
        names[k] = (pt, en)
    classes = [{"id": k, "pt": names[k][0], "en": names[k][1], "wp": sum(r["wp"] for r in m), "wb": sum(r["wb"] for r in m),
                "n": len(m), "cells": {s: cell(m, s) for s in sids}} for k, m in groups.items()]
    classes.sort(key=lambda c: -(c["wp"] + c["wb"]))
    return total, classes


# ---------------------------------------------------------------- handler

def _series_long() -> dict[str, dict[str, float]]:
    from . import fx, stats_api
    out = {}
    try:
        out["ibov"] = stats_api.closes("^BVSP")[0]
    except Exception:  # noqa: BLE001
        out["ibov"] = {}
    try:
        out["usd"] = {o["date"]: o["value"] for o in fx.series("PTAX", "USD", 20)["obs"] if o.get("value")}
    except Exception:  # noqa: BLE001
        out["usd"] = {}
    try:
        out["spx"] = stats_api.closes("^GSPC")[0]
    except Exception:  # noqa: BLE001
        out["spx"] = {}
    return out


def _parse_custom(raw: str | None) -> list[dict]:
    if not raw:
        return []
    try:
        items = json.loads(raw)
    except ValueError:
        raise ValueError("custom: JSON inválido / invalid JSON") from None
    out = []
    for i, c in enumerate(items if isinstance(items, list) else []):
        sh = {str(k).upper(): float(v) for k, v in (c.get("shocks") or {}).items() if v not in (None, "")}
        if not sh:
            continue
        out.append({"id": str(c.get("id") or f"C{i + 1}")[:20], "pt": str(c.get("name") or c.get("pt") or f"Personalizado {i + 1}")[:80],
                    "en": str(c.get("name") or c.get("en") or f"Custom {i + 1}")[:80], "shocks": sh, "propagate": bool(c.get("propagate", True))})
    return out


def h_scengrid(q):
    from .tev import CCY_NAMES, CLASS_NAMES, _bench, _portfolio
    grouping = (q.get("group") or "sector").lower()
    if grouping not in GROUPINGS:
        raise ValueError(f"group ∈ {list(GROUPINGS)}")
    lib = {s[0]: s for s in LIBRARY}
    want = [x for x in (q.get("scen") or ",".join(COLUMN_SETS["default"])).upper().split(",") if x]
    want = [x for x in want if x in lib][:12]
    custom = _parse_custom(q.get("custom"))
    presets = [p for p in PRESET_SHOCKS if p["id"] in (q.get("scen") or "").upper().split(",")]
    shocks = custom + [p for p in presets if p["id"] not in {c["id"] for c in custom}]
    pf = _portfolio("ledger")
    if pf.get("empty"):
        return {"empty": True, "excluded": pf.get("excluded", [])}
    bw, bcode, bname = _bench(q.get("bench") or "IBOV")
    m = rm.model()
    tickers = sorted(set(pf["weights"]) | set(bw))
    view = rm.universe_view(m, tickers, pf["currency"], pf["closes"])
    closes = dict(pf["closes"] or {})
    need = [t for t in tickers if t not in closes]
    got, _, errs = rm.fetch_prices(need)
    closes.update(got)
    longs = _series_long()
    fids = [f["id"] for f in m["factors"]]
    col = {f: i for i, f in enumerate(fids)}
    scen_meta = []
    for sid in want:
        _, pt, en, a, b, kind = lib[sid]
        scen_meta.append({"id": sid, "pt": pt, "en": en, "start": a, "end": b, "kind": kind, "type": "historical",
                          "ibov": window_return(longs["ibov"], a, b), "usd": window_return(longs["usd"], a, b),
                          "spx": window_return(longs["spx"], a, b)})
    shock_f = {}
    for c in shocks:
        shock_f[c["id"]] = conditional_shocks(m["cov"], fids, c["shocks"], c["propagate"])
        scen_meta.append({"id": c["id"], "pt": c["pt"], "en": c["en"], "type": "shock", "shocks": c["shocks"],
                          "propagate": c["propagate"], "factor_moves": {fids[k]: v for k, v in enumerate(shock_f[c["id"]]) if abs(v) > 1e-9}})
    sids = [s["id"] for s in scen_meta]
    rows = []
    for t in tickers:
        wp, wb = pf["weights"].get(t, 0.0), bw.get(t, 0.0)
        meta = view["meta"].get(t) or {"kind": "br_eq", "sector": list(rm.OTHER_SECTOR), "asset_class": "br_eq", "ccy": "BRL"}
        x = view["X"].get(t)
        raw = m.get("raw", {}).get(t, {})
        cells = {}
        for s in scen_meta:
            if s["type"] == "historical":
                r = window_return(closes.get(t), s["start"], s["end"])
                if r is not None:
                    cells[s["id"]] = {"ret": r, "proxy": False}
                else:
                    pr = proxy_return(meta["kind"], raw.get("BETA"), x[col["USD"]] if x else 0.0, x[col["SPX"]] if x else 1.0,
                                      s["ibov"], s["usd"], s["spx"])
                    cells[s["id"]] = {"ret": pr, "proxy": pr is not None}
            else:
                cells[s["id"]] = {"ret": sum(a * b for a, b in zip(x, shock_f[s["id"]])) if x else None, "proxy": False}
        rows.append({"ticker": t, "wp": wp, "wb": wb, "kind": meta["kind"], "sector": meta["sector"],
                     "asset_class": meta.get("asset_class"), "ccy": meta.get("ccy"), "cells": cells})

    def key(r):
        if grouping == "asset_class":
            c = r.get("asset_class") or "br_eq"
            return (c, *CLASS_NAMES.get(c, (c, c)))
        if grouping == "ccy":
            c = r.get("ccy") or "BRL"
            return (c, *CCY_NAMES.get(c, (c, c)))
        s = r.get("sector") or list(rm.OTHER_SECTOR)
        return (s[0], s[1], s[2])
    total, classes = aggregate(rows, sids, key)
    value = pf.get("value") or 0.0
    pnl = {s: (total["cells"][s]["port"] * value if total["cells"][s]["port"] is not None else None) for s in sids}
    for c in classes:
        c["members"] = [r["ticker"] for r in sorted((r for r in rows if key(r)[0] == c["id"]), key=lambda r: -(r["wp"] + r["wb"]))]
    proxied = sorted({r["ticker"] for r in rows if r["wp"] > 0 and any(v.get("proxy") for v in r["cells"].values())})
    return {"as_of": m["as_of"], "grouping": grouping, "bench": {"code": bcode, "name": bname, "n": len(bw)},
            "portfolio": {"value": value, "n": len(pf["weights"]), "unpriced": pf["unpriced"], "excluded": pf["excluded"]},
            "scenarios": scen_meta, "total": total, "classes": classes, "securities": rows, "pnl": pnl, "proxied": proxied,
            "library": [{"id": s[0], "pt": s[1], "en": s[2], "start": s[3], "end": s[4], "kind": s[5]} for s in LIBRARY],
            "column_sets": COLUMN_SETS, "presets": PRESET_SHOCKS, "factors": [{k: f[k] for k in ("id", "pt", "en", "group")} for f in m["factors"]],
            "errors": {**pf["errors"], **{t: e for t, e in errs.items() if pf["weights"].get(t)}}}


ROUTES_GET = [(r"^/api/scengrid$", h_scengrid)]
