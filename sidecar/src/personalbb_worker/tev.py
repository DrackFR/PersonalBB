"""TEV: ex-ante active risk (tracking error) of the LEDGER portfolio — or a POPT proposal — against a B3 index, through
the PBB-BR1 factor model (riskmodel.py).

GET /api/tev?bench=IBOV&portfolio=ledger|proposal:<task>&group=sector|asset_class|ccy|size&from=<snapshot date>

Weights: the portfolio's today (exposure.load_book: positions summed across accounts at the last close, USD at PTAX, cash
left out) and the index's B3 theoretical portfolio of the day (members.weights). Holdings or members without a model
(no prices, history under 60 sessions) are left out and listed; the remaining weights are renormalised.
  TE² = a' X F X' a + Σ a_i² s_i²,  a = w_p − w_b
  CTEV (variance shares, add up to 100%): factor k  x_a,k (F x_a)_k / TE², asset i  a_i ((X F x_a)_i + a_i s_i²) / TE²,
  a group of factors or a class of assets = the sum of its members. MCTE_i = ∂TE/∂w_i = ((X F x_a)_i + a_i s_i²) / TE.
  Ex-ante beta = cov(p, b) / var(b) under the model; total risks √(w'Σw).
History: the same report at each model snapshot (refresh dates, ≈ monthly over a year) for the portfolio held then
(ledger replayed; quantities in today's share units, valued at that date's close) against the index's current
constituents carried back by price (constant quantities, as ATTR). Risk change: the report at `from` (default: the
previous snapshot) vs today, split into the change from holdings (today's model, both portfolios) and from the model.
"""

import math
from datetime import date

from . import riskmodel as rm

GROUPINGS = ("sector", "asset_class", "ccy", "size")
CLASS_NAMES = {"br_eq": ("Ações BR", "BR equities"), "fii": ("FIIs", "REITs (FII)"), "fund": ("ETFs e fundos", "ETFs and funds"),
               "bdr": ("BDRs", "BDRs"), "us_eq": ("Ações EUA", "US equities"), "crypto": ("Cripto", "Crypto"),
               "macro": ("Macro", "Macro")}
CCY_NAMES = {"BRL": ("Real", "Brazilian real"), "USD": ("Dólar", "US dollar"), "CRYPTO": ("Cripto", "Crypto")}


# ---------------------------------------------------------------- pure report pieces

def bench_weights(raw: dict[str, float], have: set[str]) -> tuple[dict[str, float], list[str]]:
    """Index weights restricted to the modelled members, renormalised; the excluded members."""
    keep = {t: w for t, w in raw.items() if t in have and w > 0}
    tot = sum(keep.values())
    return ({t: w / tot for t, w in keep.items()} if tot > 0 else {}), sorted(t for t in raw if t not in have)


def normalize(w: dict[str, float]) -> dict[str, float]:
    tot = sum(v for v in w.values() if v)
    return {t: v / tot for t, v in w.items() if v} if tot else {}


def group_rows(factors: list[dict], dec: dict, F: list[list[float]]) -> tuple[list[dict], list[dict]]:
    """(per-factor rows, per-group rows) with exposures, volatility and CTEV shares."""
    rows = []
    for k, f in enumerate(factors):
        rows.append({"id": f["id"], "pt": f["pt"], "en": f["en"], "group": f["group"],
                     "port": dec["x_port"][k], "bench": dec["x_bench"][k], "active": dec["x_active"][k],
                     "vol": math.sqrt(max(0.0, F[k][k])), "ctev": dec["by_factor"][k]})
    groups = []
    for g in rm.GROUP_ORDER:
        members = [r for r in rows if r["group"] == g]
        if members:
            groups.append({"id": g, "pt": rm.GROUPS[g][0], "en": rm.GROUPS[g][1], "ctev": sum(r["ctev"] for r in members),
                           "n": len(members)})
    return rows, groups


def class_key(meta: dict, grouping: str, size_q: dict[str, int]) -> tuple[str, str, str]:
    if grouping == "asset_class":
        c = meta.get("asset_class", "br_eq")
        return (c, *CLASS_NAMES.get(c, (c, c)))
    if grouping == "ccy":
        c = meta.get("ccy", "BRL")
        return (c, *CCY_NAMES.get(c, (c, c)))
    if grouping == "size":
        q = size_q.get(meta.get("ticker", ""))
        if q is None:
            return ("na", "Sem tamanho", "No size")
        return (f"q{q}", f"Quintil {q} de tamanho", f"Size quintile {q}")
    s = meta.get("sector") or list(rm.OTHER_SECTOR)
    return (s[0], s[1], s[2])


def size_quintiles(X: dict[str, list[float]], col: int) -> dict[str, int]:
    """1 (smallest) … 5 (largest) by the SIZE exposure."""
    items = sorted((x[col], t) for t, x in X.items())
    n = len(items)
    return {t: min(5, 1 + (i * 5) // max(1, n)) for i, (_, t) in enumerate(items)}


def class_rows(dec: dict, meta: dict[str, dict], grouping: str, size_q: dict[str, int]) -> list[dict]:
    out: dict[str, dict] = {}
    for t, a in dec["assets"].items():
        key, pt, en = class_key({**meta.get(t, {}), "ticker": t}, grouping, size_q)
        r = out.setdefault(key, {"id": key, "pt": pt, "en": en, "port": 0.0, "bench": 0.0, "active": 0.0, "ctev": 0.0,
                                 "ctev_factor": 0.0, "ctev_spec": 0.0, "n": 0})
        for k in ("port", "bench", "active", "ctev", "ctev_factor", "ctev_spec"):
            r[k] += a[k]
        r["n"] += 1
    return sorted(out.values(), key=lambda r: -r["ctev"])


def report(wp: dict[str, float], wb: dict[str, float], X: dict, F: list, spec: dict, factors: list[dict]) -> dict:
    dec = rm.decompose(wp, wb, X, F, spec)
    frows, groups = group_rows(factors, dec, F)
    return {"dec": dec, "factors": frows, "groups": groups}


def summary(dec: dict) -> dict:
    return {"te": dec["te"], "factor_share": dec["factor_share"], "spec_share": dec["spec_share"], "beta": dec["beta"],
            "port_vol": dec["port_vol"], "bench_vol": dec["bench_vol"], "corr": dec["corr"]}


def change(old: dict, new: dict, mixed_te: float, factors: list[dict]) -> dict:
    """Risk change between two reports: TE, holdings vs model effect, and contribution changes (in TE points: share × TE)."""
    do, dn = old["dec"], new["dec"]
    te0, te1 = do["te"], dn["te"]
    groups = []
    for g0 in old["groups"]:
        g1 = next((g for g in new["groups"] if g["id"] == g0["id"]), {"ctev": 0.0})
        groups.append({"id": g0["id"], "pt": g0["pt"], "en": g0["en"], "from": g0["ctev"] * te0, "to": g1["ctev"] * te1,
                       "delta": g1["ctev"] * te1 - g0["ctev"] * te0})
    fac = []
    for k, f in enumerate(factors):
        a0 = do["by_factor"][k] * te0 if k < len(do["by_factor"]) else 0.0
        a1 = dn["by_factor"][k] * te1
        fac.append({"id": f["id"], "pt": f["pt"], "en": f["en"], "group": f["group"], "from": a0, "to": a1, "delta": a1 - a0,
                    "active_from": do["x_active"][k] if k < len(do["x_active"]) else 0.0, "active_to": dn["x_active"][k]})
    sec = []
    for t in sorted(set(do["assets"]) | set(dn["assets"])):
        a0, a1 = do["assets"].get(t), dn["assets"].get(t)
        sec.append({"ticker": t, "active_from": a0["active"] if a0 else 0.0, "active_to": a1["active"] if a1 else 0.0,
                    "from": (a0["ctev"] * te0) if a0 else 0.0, "to": (a1["ctev"] * te1) if a1 else 0.0})
        sec[-1]["delta"] = sec[-1]["to"] - sec[-1]["from"]
    sec.sort(key=lambda r: -abs(r["delta"]))
    return {"te_from": te0, "te_to": te1, "delta": te1 - te0, "holdings_effect": mixed_te - te0, "model_effect": te1 - mixed_te,
            "groups": groups, "factors": sorted(fac, key=lambda r: -abs(r["delta"])), "securities": sec}


# ---------------------------------------------------------------- data

def _names() -> dict[str, str]:
    try:
        from .sources import brapi_pro
        return {s["stock"].upper(): s.get("name") or s["stock"] for s in brapi_pro.quote_list()["stocks"] if s.get("stock")}
    except Exception:  # noqa: BLE001
        return {}


def _portfolio(spec: str) -> dict:
    """{"weights", "value", "label", "currency", "closes", "unpriced", "excluded", "errors", "fx_note", "kind"}."""
    if spec.startswith("proposal:"):
        from . import optask
        p = optask.proposal(spec.split(":", 1)[1])
        return {"weights": normalize(p["weights"]), "value": p.get("value"), "label": p["label"], "currency": {},
                "closes": None, "unpriced": [], "excluded": [], "errors": {}, "fx_note": None, "kind": "proposal"}
    from .exposure import load_book
    book = load_book()
    if book["empty"]:
        return {"empty": True, "excluded": book["excluded"]}
    return {"weights": {h["ticker"]: h["weight"] for h in book["priced"] if h.get("weight")}, "value": book["value"],
            "label": "LEDGER", "currency": {h["ticker"]: h["currency"] for h in book["priced"]}, "closes": book["closes"],
            "unpriced": book["unpriced"], "excluded": book["excluded"], "errors": book["errors"], "fx_note": book["fx_note"],
            "qty": {h["ticker"]: h["qty"] for h in book["priced"]}, "kind": "ledger"}


def _bench(code: str) -> tuple[dict[str, float], str, str]:
    from . import members
    c = members.code(code)
    w = members.weights(c)
    if not w:
        raise LookupError(f"carteira teórica de {c} indisponível / {c} theoretical portfolio unavailable")
    return normalize({t.upper(): x for t, x in w.items()}), c, members.INDEXES.get(c, c)


def _past_holdings(snap_dates: list[str]) -> tuple[dict[str, dict[str, float]], dict[str, str]]:
    """({date: {ticker: qty at that close}} in today's share units, {ticker: currency}) from the ledger."""
    from . import ledger
    from .attribution import holdings_by_day
    entries = ledger._active()
    if not entries or not snap_dates:
        return {}, {}
    ccy = {e["ticker"]: (e.get("currency") or "BRL").upper() for e in entries if e.get("ticker")}
    return dict(zip(snap_dates, holdings_by_day(entries, snap_dates))), ccy


def _value_weights(hold: dict[str, float], closes: dict[str, dict[str, float]], d: str) -> dict[str, float]:
    vals = {}
    for t, q in hold.items():
        c = closes.get(t)
        if not c:
            continue
        ds = [x for x in c if x <= d]
        if ds:
            vals[t] = q * c[max(ds)]
    return normalize(vals)


def h_tev(q):
    bench_code = (q.get("bench") or "IBOV").upper()
    grouping = (q.get("group") or "sector").lower()
    if grouping not in GROUPINGS:
        raise ValueError(f"group ∈ {list(GROUPINGS)}")
    pf = _portfolio(q.get("portfolio") or "ledger")
    if pf.get("empty"):
        return {"empty": True, "excluded": pf.get("excluded", [])}
    m = rm.model(force=q.get("refresh") == "1")
    bw_raw, bcode, bname = _bench(bench_code)
    snap_dates = [s["date"] for s in m["snapshots"] if s["date"] < m["as_of"]]
    past, past_ccy = _past_holdings(snap_dates) if pf["kind"] == "ledger" else ({}, {})
    past_t = sorted({t for h in past.values() for t in h} - set(pf["weights"]))
    closes = dict(pf["closes"] or {})
    if past_t:
        brl = [t for t in past_t if past_ccy.get(t, "BRL") == "BRL"]
        got, _, _ = rm.fetch_prices(brl)
        closes.update(got)
    tickers = sorted(set(pf["weights"]) | set(bw_raw) | {t for t in past_t if t in closes})
    view = rm.universe_view(m, tickers, {**past_ccy, **pf["currency"]}, closes if pf["kind"] == "ledger" else None)
    X, spec, meta = view["X"], view["spec"], view["meta"]
    have = set(X)
    wb, b_excl = bench_weights(bw_raw, have)
    wp_raw = pf["weights"]
    p_excl = sorted(t for t in wp_raw if t not in have)
    wp = normalize({t: w for t, w in wp_raw.items() if t in have})
    if not wp:
        raise LookupError("nenhuma posição com dados para o modelo / no holding with model data")
    factors = m["factors"]
    F = m["cov"]
    rep = report(wp, wb, X, F, spec, factors)
    dec = rep["dec"]
    col = {f["id"]: i for i, f in enumerate(factors)}
    sq = size_quintiles(X, col["SIZE"])
    names = _names()
    secs = []
    for t, a in dec["assets"].items():
        x = X[t]
        tot = math.sqrt(max(0.0, rm.la.quad(x, F) + spec[t]))
        bvar = rep["dec"]["bench_vol"] ** 2
        cov_tb = rm.la.quad(x, F, rep["dec"]["x_bench"]) + wb.get(t, 0.0) * spec[t]
        mt = meta.get(t, {})
        secs.append({"ticker": t, "name": names.get(t, t), "sector": mt.get("sector"), "asset_class": mt.get("asset_class"),
                     "ccy": mt.get("ccy"), "kind": mt.get("kind"), "in_model": mt.get("in_model"),
                     **a, "total_vol": tot, "beta": cov_tb / bvar if bvar > 0 else None,
                     "exposures": {f["id"]: x[k] for k, f in enumerate(factors) if f["group"] == "STYLE"}})
    secs.sort(key=lambda r: -r["ctev"])
    classes = class_rows(dec, {t: meta.get(t, {}) for t in dec["assets"]}, grouping, sq)

    # ---- history and risk change from the snapshots
    snaps = [s for s in m["snapshots"] if s["date"] < m["as_of"]] + [{"date": m["as_of"], "cov": F, "now": True}]
    vs = view["snapshots"]
    hist, reps = [], {}
    for s in snaps:
        d = s["date"]
        if s.get("now"):
            Xd, Sd, wpd, wbd = X, spec, wp, wb
        else:
            Xd, Sd = vs.get(d, {}).get("x", {}), vs.get(d, {}).get("spec", {})
            prel = vs.get(d, {}).get("prel", {})
            wpd = _value_weights(past.get(d, {}), closes, d) if pf["kind"] == "ledger" else wp
            wpd = normalize({t: w for t, w in (wpd or {}).items() if t in Xd})
            wbd = normalize({t: w * prel[t] for t, w in wb.items() if t in Xd and t in prel})
        if not wpd or not wbd:
            continue
        r = report(wpd, wbd, Xd, s["cov"], Sd, factors)
        reps[d] = (r, Xd, Sd, wpd, wbd, s["cov"])
        hist.append({"date": d, **summary(r["dec"]), "n": len(wpd),
                     "groups": {g["id"]: g["ctev"] for g in r["groups"]}})
    chg = None
    dates_avail = [h["date"] for h in hist]
    if len(dates_avail) >= 2:
        frm = q.get("from") if q.get("from") in reps and q.get("from") != m["as_of"] else dates_avail[-2]
        r0, X0, S0, wp0, wb0, F0 = reps[frm]
        mixed = rm.decompose(wp, wb, X0, F0, S0)["te"] if all(t in X0 for t in wp) else None
        if mixed is None:
            mixed = rm.decompose({t: w for t, w in wp.items() if t in X0}, wb0, X0, F0, S0)["te"]
        chg = {"from": frm, "to": m["as_of"], **change(r0, rep, mixed, factors)}
    return {
        "as_of": m["as_of"], "grouping": grouping,
        "model": {"id": m["id"], "as_of": m["as_of"], "built_at": m.get("built_at"), "n_universe": m["n_universe"],
                  "universe_mode": m.get("universe_mode", "today"), "fundamentals": m.get("fundamentals"),
                  "n_delisted": m.get("n_delisted", 0),
                  "sources": m.get("sources"), "notes": m.get("notes", []), "half_life": rm.HL_COV, "spec_half_life": rm.HL_SPEC,
                  "history_days": len(m["fret"]), "snapshots": dates_avail},
        "bench": {"code": bcode, "name": bname, "n": len(bw_raw), "included": len(wb), "excluded": b_excl},
        "portfolio": {"label": pf["label"], "kind": pf["kind"], "value": pf.get("value"), "n": len(wp_raw), "included": len(wp),
                      "excluded": p_excl, "unpriced": pf["unpriced"], "excluded_ccy": pf["excluded"], "fx_note": pf["fx_note"],
                      "errors": pf["errors"], "missing": view["missing"]},
        "summary": summary(dec), "groups": rep["groups"], "factors": rep["factors"], "classes": classes,
        "securities": secs, "history": hist, "change": chg,
    }


def h_riskmodel(q):
    """Model description: factors with their volatility and cumulative returns (1M, 3M, 1Y, 2Y), correlations."""
    m = rm.model(force=q.get("refresh") == "1")
    F = m["cov"]
    out = []
    fr = m["fret"]
    for k, f in enumerate(m["factors"]):
        cum = lambda n: math.prod(1 + r[k] for r in fr[-n:]) - 1 if len(fr) >= n else None
        out.append({**f, "vol": math.sqrt(max(0.0, F[k][k])), "r1m": cum(21), "r3m": cum(63), "r1y": cum(252), "r2y": cum(504)})
    K = len(F)
    corr = [[F[i][j] / math.sqrt(F[i][i] * F[j][j]) if F[i][i] > 0 and F[j][j] > 0 else 0.0 for j in range(K)] for i in range(K)]
    want = (q.get("series") or "").upper().split(",") if q.get("series") else []
    series = {}
    for fid in want:
        if fid in [f["id"] for f in m["factors"]]:
            k = [f["id"] for f in m["factors"]].index(fid)
            lv, s = [], 1.0
            for r in fr:
                s *= 1 + r[k]
                lv.append(s)
            series[fid] = {"dates": m["fdates"], "values": lv}
    return {"id": m["id"], "as_of": m["as_of"], "built_at": m.get("built_at"), "n_universe": m["n_universe"],
            "universe_mode": m.get("universe_mode", "today"), "fundamentals": m.get("fundamentals"),
            "n_delisted": m.get("n_delisted", 0), "groups": m["groups"], "factors": out, "corr": corr, "series": series, "sources": m.get("sources"),
            "notes": m.get("notes", []), "universe": m["universe"]}


ROUTES_GET = [(r"^/api/tev$", h_tev), (r"^/api/riskmodel$", h_riskmodel)]
