"""EXPO: exposure of the current LEDGER portfolio by sector, currency, asset class, factor and regime / vol state.

Holdings: today's positions (risk._holdings: splits applied, accounts summed; currencies other than BRL/USD are left
out and listed) valued at the last close of the CHART price path (stats_api.closes: dividend-adjusted closes); USD
positions are converted at PTAX (sell, closing; last fixing carried forward), so every weight is of the invested value
in BRL (cash left out) — the same book as RISK.

Groupings (each holding in exactly one bucket):
  - sector: sectorgroups.group_of — B3's own classification (IBrA portfolio) for B3 stocks, IFIX → FIIs, BDRX → BDRs,
    brapi's fund/ETF and BDR lists, US equities / crypto / indices / commodities / FX by market; a B3 ticker in none of
    them falls back to brapi's sector field (labelled "brapi"), else "Sem setor".
  - asset class: Ações BR, FIIs, ETFs e fundos, BDRs, Ações EUA, Cripto, Macro (índices/commodities/câmbio).
  - currency (economic exposure, not the listing currency): BRL; USD for US-listed holdings and BDRs (a BDR trades in
    BRL but tracks a foreign share, so its value moves with USDBRL); Cripto for crypto pairs.
Market beta: OLS of the holding's daily returns on the Ibovespa's over the last year (stats.regress; dates both
traded); the portfolio beta is Σ wᵢ βᵢ over the holdings with a beta (their weight is reported).
Factor exposures: monthly OLS of excess returns over CDI on the FACT factors (MKT, SMB, VALUE, MOM, LOWVOL — VALUE
dropped with fewer than 24 months), for the portfolio (factors.exposures) and per holding (≥ 24 months). The factor
panel is FACT's (100 most traded B3 stocks today, 10 years — survivorship bias, see FACT); it is read from FACT's cache
and only computed on request (?factors=1, a cold run downloads ~100 price histories: 20–60 s).
Regime / vol state per holding: REGM's HMM (garch.py / regimes.py, 10 years of daily returns, K = 4: current state by
the filtered probability at the last bar and the length of the current Viterbi segment) and VOLS (GARCH(1,1) σ now vs
the 50th / 85th percentiles of its own history: Calmo / Transição / Estresse). Both are fitted in sample and cached per
last bar by their modules, so EXPO shares them with REGM / VOLS / RMAP.
"""

import json
import math
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date

from . import store
from .performance import carry_forward
from .stats import aligned_returns, regress, since_for

BENCH = "^BVSP"
STATE_YEARS = 10          # REGM / VOLS defaults, so their caches are shared
MAX_STATES = 40           # holdings given a regime / vol state (largest first)
FACT_N, FACT_YEARS, FACT_MODE = 100, 10, "TODAY"
MIN_MONTHS = 24
CLASSES = {  # id -> (pt, en)
    "br_eq": ("Ações BR", "Brazil equities"), "fii": ("FIIs", "Real estate funds"), "fund": ("ETFs e fundos", "ETFs and funds"),
    "bdr": ("BDRs", "BDRs"), "us_eq": ("Ações EUA", "US equities"), "crypto": ("Cripto", "Crypto"),
    "macro": ("Macro (índices, commodities, câmbio)", "Macro (indices, commodities, FX)"),
}
CURRENCIES = {"BRL": ("Real (BRL)", "Brazilian real (BRL)"), "USD": ("Dólar (USD)", "US dollar (USD)"),
              "CRYPTO": ("Cripto", "Crypto")}
VOL_STATES = {0: ("calm", "Calmo", "Calm"), 1: ("transition", "Transição", "Transition"), 2: ("stress", "Estresse", "Stress")}


# ---------------------------------------------------------------- shared book (also used by scenarios.py)

def load_book(fetch_closes=None, ptax_series=None) -> dict:
    """Today's priced holdings with BRL closes: {priced: [{ticker, currency, qty, price, price_date, mv, weight}],
    closes: {ticker: {date: BRL close}}, value, unpriced, errors, excluded, fx_note, empty}."""
    from . import risk
    holdings, excluded = risk._holdings()
    if not holdings:
        return {"empty": True, "priced": [], "closes": {}, "value": 0.0, "unpriced": [], "errors": {}, "excluded": excluded,
                "fx_note": None}
    if fetch_closes is None:
        from .stats_api import closes as fetch_closes   # lazy: stats_api imports app
    errors: dict[str, str] = {}

    def one(t):
        try:
            return t, fetch_closes(t)[0]
        except Exception as e:
            return t, e
    with ThreadPoolExecutor(max_workers=4) as pool:
        got = dict(pool.map(one, sorted({h["ticker"] for h in holdings})))
    closes = {}
    for t, v in got.items():
        if isinstance(v, Exception):
            errors[t] = str(v)
        elif v:
            closes[t] = v
    fx_note = None
    usd = [h["ticker"] for h in holdings if h["currency"] == "USD" and h["ticker"] in closes]
    if usd:
        try:
            if ptax_series is None:
                from . import fx
                first = min(min(closes[t]) for t in usd)
                years = min(20, max(1, date.today().year - int(first[:4]) + 1))
                ptax_series = {o["date"]: o["value"] for o in fx.series("PTAX", "USD", years)["obs"] if o["value"]}
            on = carry_forward(ptax_series)
            for t in usd:
                closes[t] = {d: c * r for d, c in closes[t].items() if (r := on(date.fromisoformat(d)))}
            fx_note = "USD convertido pela PTAX de venda (fechamento)"
        except Exception as e:
            for t in usd:
                errors[t] = f"sem PTAX para converter: {e}"
                closes.pop(t, None)
    priced, unpriced = [], []
    for h in holdings:
        c = closes.get(h["ticker"])
        if c:
            last = max(c)
            priced.append({**h, "price": c[last], "price_date": last, "mv": h["qty"] * c[last]})
        else:
            unpriced.append(h["ticker"])
    value = sum(h["mv"] for h in priced)
    for h in priced:
        h["weight"] = h["mv"] / value if value else None
    priced.sort(key=lambda h: -h["mv"])
    return {"empty": False, "priced": priced, "closes": closes, "value": value, "unpriced": unpriced, "errors": errors,
            "excluded": excluded, "fx_note": fx_note}


# ---------------------------------------------------------------- pure classification and aggregation

def classify(ticker: str, currency: str, group: dict, market: str | None) -> dict:
    """Asset class and economic currency of a holding. group: sectorgroups' {id, pt, en}; market: markets.route()'s
    market (None for B3 tickers)."""
    gid = group.get("id")
    if market == "US":
        cls = "us_eq"
    elif market == "CRYPTO":
        cls = "crypto"
    elif market in ("INDEX", "CMDTY", "FX"):
        cls = "macro"
    elif gid == "fii":
        cls = "fii"
    elif gid == "fund":
        cls = "fund"
    elif gid == "bdr":
        cls = "bdr"
    else:
        cls = "br_eq"
    ccy = "CRYPTO" if cls == "crypto" else "USD" if cls in ("us_eq", "bdr") or currency == "USD" else "BRL"
    return {"asset_class": cls, "ccy": ccy}


def aggregate(rows: list[dict], key, label) -> list[dict]:
    """Buckets {id, pt, en, mv, weight, n, tickers} by key(row), largest first; label(id, row) -> (pt, en)."""
    out: dict[str, dict] = {}
    total = sum(r["mv"] for r in rows)
    for r in rows:
        k = key(r)
        if k is None:
            continue
        b = out.get(k)
        if b is None:
            pt, en = label(k, r)
            b = out[k] = {"id": k, "pt": pt, "en": en, "mv": 0.0, "n": 0, "tickers": []}
        b["mv"] += r["mv"]
        b["n"] += 1
        b["tickers"].append(r["ticker"])
    for b in out.values():
        b["weight"] = b["mv"] / total if total else None
    return sorted(out.values(), key=lambda b: -b["mv"])


def concentration(weights: list[float]) -> dict:
    """Herfindahl index Σw², effective number of holdings 1/HHI, largest weight and top-5 share."""
    ws = sorted((w for w in weights if w and w > 0), reverse=True)
    hhi = sum(w * w for w in ws)
    return {"hhi": hhi, "effective_n": 1 / hhi if hhi else None, "top1": ws[0] if ws else None, "top5": sum(ws[:5])}


def weighted(items: list[tuple[float, float | None]]) -> tuple[float | None, float]:
    """(Σ w x / Σ w over items with x, Σ w covered)."""
    cov = sum(w for w, x in items if x is not None)
    return (sum(w * x for w, x in items if x is not None) / cov if cov else None), cov


# ---------------------------------------------------------------- per-holding analytics

def _betas(priced: list[dict], closes: dict, bench: dict | None) -> dict[str, dict]:
    out = {}
    if not bench:
        return out
    since = since_for("1Y")
    for h in priced:
        try:
            r = regress(aligned_returns(closes[h["ticker"]], bench, "D", since), 252)
            out[h["ticker"]] = {"beta": r["beta_raw"], "r2": r["r2"], "n": r["n"], "vol": r["vol_sec"]}
        except (ValueError, KeyError):
            continue
    return out


def _state_one(t: str) -> dict:
    from . import garch, regimes
    row: dict = {"ticker": t}
    try:
        g = garch.garch_for(t, STATE_YEARS)
        vs = garch.vol_state(g["dates"], g["vol"])
        sid, pt, en = VOL_STATES[vs["current"]]
        row.update(vol_state=sid, vol_state_pt=pt, vol_state_en=en, garch_vol=g["vol"][-1], vol_pct=g.get("percentile"),
                   vol_spell=vs["current_spell"], vol_as_of=g.get("as_of"))
    except Exception as e:
        row["vol_error"] = str(e)
    try:
        r = regimes.h_regm({"years": str(STATE_YEARS)}, t)
        cur = r["current"]
        st = r["states"][cur["state"]]
        vit = r["states"][cur["viterbi_state"]]
        row.update(regime=st["key"], regime_pt=st["label"], regime_en=st["label_en"], regime_prob=cur["prob"],
                   regime_viterbi_pt=vit["label"], regime_viterbi_en=vit["label_en"], regime_since=cur["since"],
                   regime_days=cur["days"], regime_as_of=cur["date"])
    except Exception as e:
        row["regime_error"] = str(e)
    return row


def states(tickers: list[str]) -> dict[str, dict]:
    with ThreadPoolExecutor(max_workers=3) as pool:
        return {r["ticker"]: r for r in pool.map(_state_one, tickers)}


def _fact_panel(compute: bool) -> dict | None:
    from . import factors
    key = f"fact:panel2:{FACT_MODE}:{FACT_N}:{FACT_YEARS}:{date.today().isoformat()[:7]}"
    hit = store.kv_get(key)
    if hit:
        return json.loads(hit)["data"]
    return factors.panel(FACT_N, FACT_YEARS, FACT_MODE) if compute else None


def holding_factor_betas(rows: list[dict], month_end: dict[str, str], tickers: list[str]) -> dict[str, dict]:
    """Per-holding monthly excess-return OLS on the FACT factors (same regressors rule as factors.exposures)."""
    from . import factors, quantdata
    data, _, _ = quantdata.load(sorted(tickers), "BRL")
    months = [r["month"] for r in rows]
    keep = set(months) | {factors.month_add(m, -1) for m in months}
    out = {}
    for t, s in data.items():
        pts = factors.month_points(s, month_end, keep)
        y_of = {}
        for m in months:
            prev = factors.month_add(m, -1)
            if m in pts and prev in pts and pts[prev]["tr"]:
                y_of[m] = pts[m]["tr"] / pts[prev]["tr"] - 1
        base = [r for r in rows if r["month"] in y_of and r.get("CDI") is not None]
        regs = list(factors.REGRESSORS)
        if sum(1 for r in base if all(r.get(f) is not None for f in regs)) < MIN_MONTHS:
            regs.remove("VALUE")
        use = [r for r in base if all(r.get(f) is not None for f in regs)]
        if len(use) < MIN_MONTHS:
            continue
        reg = factors.ols([y_of[r["month"]] - r["CDI"] for r in use], [[1.0] + [r[f] for f in regs] for r in use])
        if reg:
            out[t] = {"n_months": len(use), "r2": reg["r2"],
                      "coef": {f: {"beta": b, "t": tt} for f, b, tt in zip(["ALPHA"] + regs, reg["beta"], reg["t"])}}
            out[t]["coef"]["ALPHA"]["beta"] *= 12
    return out


def factor_block(compute: bool, tickers: list[str]) -> dict:
    from . import factors
    try:
        p = _fact_panel(compute)
    except Exception as e:
        return {"available": False, "error": str(e)}
    if not p:
        return {"available": False,
                "note": {"pt": "Painel de fatores do FACT ainda não calculado neste mês — clique em “Calcular fatores” "
                               "(baixa ~100 históricos; 20–60 s na primeira vez) ou abra FACT.",
                         "en": "FACT's factor panel has not been computed this month — click “Compute factors” "
                               "(downloads ~100 price histories; 20–60 s the first time) or open FACT."}}
    rows = [r for r in p["rows"] if any(r.get(f) is not None for f in factors.LS)]
    try:
        port = factors.exposures(rows, p["month_end"])
    except Exception as e:
        port = {"error": str(e)}
    try:
        per = holding_factor_betas(rows, p["month_end"], tickers)
    except Exception as e:
        per = {}
        port = {**port, "holding_error": str(e)}
    return {"available": True, "portfolio": port, "holdings": per, "computed_at": p.get("computed_at"),
            "factors": [{"id": f, "pt": pt, "en": en} for f, pt, en in factors.FACTORS],
            "panel": {"n": FACT_N, "years": FACT_YEARS, "mode": FACT_MODE, "months": len(rows),
                      "since": rows[0]["month"] if rows else None, "until": rows[-1]["month"] if rows else None}}


# ---------------------------------------------------------------- handler

def h_expo(q):
    from . import markets, sectorgroups, stats_api
    from .attribution import sector_map
    t0 = time.time()
    book = load_book()
    if book["empty"]:
        return {"empty": True, "excluded": book["excluded"]}
    priced, closes = book["priced"], book["closes"]
    if not priced:
        raise LookupError("nenhuma posição com preço / no position with a price")
    tickers = [h["ticker"] for h in priced]
    try:
        groups = sectorgroups.group_of(tickers)
    except Exception:
        groups = {t: {"id": "na", "pt": "Sem setor", "en": "No sector"} for t in tickers}
    brapi_sec: dict[str, str] | None = None
    rows = []
    for h in priced:
        g = dict(groups.get(h["ticker"]) or {"id": "na", "pt": "Sem setor", "en": "No sector"})
        if g["id"] == "na":
            if brapi_sec is None:
                brapi_sec = sector_map()[0]
            if s := brapi_sec.get(h["ticker"]):
                g = {"id": f"brapi:{s}", "pt": s, "en": s, "source": "brapi"}
        r = markets.route(h["ticker"])
        c = classify(h["ticker"], h["currency"], g, r.market if r else None)
        rows.append({**h, "sector_id": g["id"], "sector_pt": g["pt"], "sector_en": g["en"],
                     "sector_source": g.get("source", "B3/brapi"), **c})

    bench = None
    try:
        bench = stats_api.closes(BENCH)[0]
    except Exception as e:
        book["errors"][BENCH] = str(e)
    betas = _betas(priced, closes, bench)
    # opt-in: up to MAX_STATES HMM K=4 + GARCH fits (~1.3 s each, GIL-bound) — the UI asks for them in a second request
    want_states = q.get("states") == "1"
    st = states(tickers[:MAX_STATES]) if want_states else {}
    for r in rows:
        r.update({k: v for k, v in (betas.get(r["ticker"]) or {}).items()})
        r.update({k: v for k, v in (st.get(r["ticker"]) or {}).items() if k != "ticker"})
    beta_p, beta_cov = weighted([(r["weight"], r.get("beta")) for r in rows])
    fac = factor_block(q.get("factors") == "1", tickers)
    if fac.get("available"):
        for r in rows:
            r["factor"] = fac["holdings"].get(r["ticker"])

    by_sector = aggregate(rows, lambda r: r["sector_id"], lambda k, r: (r["sector_pt"], r["sector_en"]))
    by_class = aggregate(rows, lambda r: r["asset_class"], lambda k, r: CLASSES[k])
    by_ccy = aggregate(rows, lambda r: r["ccy"], lambda k, r: CURRENCIES[k])
    from .regimes import NAMES
    by_regime = aggregate(rows, lambda r: r.get("regime"), lambda k, r: NAMES.get(k, (r["regime_pt"], r["regime_en"]))) if want_states else []
    by_vol = aggregate(rows, lambda r: r.get("vol_state"), lambda k, r: (r["vol_state_pt"], r["vol_state_en"])) if want_states else []
    return {
        "as_of": date.today().isoformat(), "value": book["value"], "n": len(rows), "holdings": rows,
        "by_sector": by_sector, "by_class": by_class, "by_currency": by_ccy, "by_regime": by_regime, "by_vol_state": by_vol,
        "concentration": concentration([r["weight"] for r in rows]),
        "beta": {"portfolio": beta_p, "coverage": beta_cov, "bench": BENCH, "window": "1Y", "freq": "D"},
        "factors": fac, "states_for": len(st), "states_requested": want_states, "states_years": STATE_YEARS,
        "unpriced": book["unpriced"], "errors": book["errors"], "excluded": book["excluded"], "fx_note": book["fx_note"],
        "seconds": round(time.time() - t0, 1),
    }


ROUTES_GET = [(r"^/api/expo$", h_expo)]
