"""HIVG: implied volatility history vs realised volatility, with percentile rank.

Index level (free, daily since 1990 for VIX): Cboe volatility-index CSVs at
cdn.cboe.com/api/global/us_indices/daily_prices/<SYM>_History.csv (DATE,OPEN,HIGH,LOW,CLOSE;
VVIX/OVX/GVZ have a single value column). Besides VIX (S&P 500, 30 days) Cboe still
publishes single-stock VIXes (VXAPL, VXAZN, VXGOG, VXGS, VXIBM) and ETF ones, including
VXEWZ — the 30-day implied vol of the iShares MSCI Brazil ETF (EWZ, in US dollars), the
only free, long Brazil-equity implied-vol series. A security mapped to one of these
(AAPL US -> VXAPL, SPY US -> VIX, EWZ US / BOVA11 / ^BVSP -> VXEWZ) shows that index.

B3 single names: no free IV archive exists. This module stores a daily ATM IV snapshot
per underlying in sqlite (ivhist_b3), computed from the brapi Pro chain with the in-house
Black-Scholes engine of options.py (T = DU/252, r = CDI): ATM IV of the front monthly
expiry (>= 5 DU) and the next one, and a 21-DU constant-maturity IV by interpolating total
variance. History accumulates from the first snapshot (start_poller() takes one per
session for the watched underlyings); it can be backfilled from brapi's past chains
(paid token; one request per sampled session), and sessions viewed in OPT (local
captures in brapi_opt_capture) are folded in.

Realised vol: close-to-close log returns, sqrt(252), on adjusted closes (stats_api.closes).
Percentile = share of observations in the window at or below the latest value;
IV rank = (latest - min) / (max - min).
"""

import csv
import io
import math
import threading
import time
from bisect import bisect_right
from datetime import date, datetime, timedelta, timezone

from . import config, markets, options, store
from .calendar_br import business_days, is_business_day
from .net import SourceError, cached_file, now_iso

CBOE = "Cboe"
CBOE_URL = "https://cdn.cboe.com/api/global/us_indices/daily_prices/{sym}_History.csv"
CBOE_TTL = 6 * 3600
# index -> (pt label, en label, ETF/stock whose realised vol it is compared with)
INDICES = {
    "VIX": ("S&P 500 (30 dias)", "S&P 500 (30 days)", "SPY.US"),
    "VIX9D": ("S&P 500 (9 dias)", "S&P 500 (9 days)", "SPY.US"),
    "VIX3M": ("S&P 500 (3 meses)", "S&P 500 (3 months)", "SPY.US"),
    "VVIX": ("Volatilidade do VIX", "Volatility of VIX", None),
    "VXN": ("Nasdaq-100", "Nasdaq-100", "QQQ.US"),
    "RVX": ("Russell 2000", "Russell 2000", "IWM.US"),
    "VXD": ("Dow Jones", "Dow Jones", "DIA.US"),
    "VXEWZ": ("ETF Brasil (EWZ, em US$)", "Brazil ETF (EWZ, USD)", "EWZ.US"),
    "VXEEM": ("ETF emergentes (EEM)", "Emerging markets ETF (EEM)", "EEM.US"),
    "VXEFA": ("ETF desenvolvidos ex-EUA (EFA)", "Developed ex-US ETF (EFA)", "EFA.US"),
    "VXFXI": ("ETF China (FXI)", "China ETF (FXI)", "FXI.US"),
    "OVX": ("Petróleo (USO)", "Crude oil (USO)", "USO.US"),
    "GVZ": ("Ouro (GLD)", "Gold (GLD)", "GLD.US"),
    "VXSLV": ("Prata (SLV)", "Silver (SLV)", "SLV.US"),
    "VXGDX": ("Mineradoras de ouro (GDX)", "Gold miners (GDX)", "GDX.US"),
    "VXAPL": ("Apple", "Apple", "AAPL.US"),
    "VXAZN": ("Amazon", "Amazon", "AMZN.US"),
    "VXGOG": ("Alphabet (Google)", "Alphabet (Google)", "GOOG.US"),
    "VXGS": ("Goldman Sachs", "Goldman Sachs", "GS.US"),
    "VXIBM": ("IBM", "IBM", "IBM.US"),
}
# security -> Cboe index (US symbols without .US; B3 ids as typed)
SECURITY_INDEX = {"SPY": "VIX", "IVV": "VIX", "VOO": "VIX", "^GSPC": "VIX", "QQQ": "VXN", "IWM": "RVX", "DIA": "VXD",
                  "EWZ": "VXEWZ", "EEM": "VXEEM", "EFA": "VXEFA", "FXI": "VXFXI", "USO": "OVX", "GLD": "GVZ", "SLV": "VXSLV",
                  "GDX": "VXGDX", "AAPL": "VXAPL", "AMZN": "VXAZN", "GOOG": "VXGOG", "GOOGL": "VXGOG", "GS": "VXGS",
                  "IBM": "VXIBM", "IVVB11": "VIX", "BOVA11": "VXEWZ", "^BVSP": "VXEWZ"}
PERIODS = {"1Y": 365, "2Y": 730, "5Y": 1826, "10Y": 3652, "MAX": None}
TARGET_DU = 21
MIN_DU = 5
WATCH_DEFAULT = ("PETR4", "VALE3", "BOVA11")
POLL_SECONDS = 3 * 3600

SCHEMA = """
CREATE TABLE IF NOT EXISTS ivhist_b3 (
  underlying TEXT NOT NULL, trade_date TEXT NOT NULL, spot REAL,
  iv_front REAL, exp_front TEXT, du_front INTEGER, iv_next REAL, exp_next TEXT, du_next INTEGER,
  iv_cm REAL, method TEXT NOT NULL, source TEXT NOT NULL, ingested_at TEXT NOT NULL,
  PRIMARY KEY (underlying, trade_date)
);
CREATE TABLE IF NOT EXISTS ivhist_watch (underlying TEXT PRIMARY KEY, added_at TEXT NOT NULL);
"""
_local = threading.local()
_state = {"poller": False, "last_run": None, "last_error": None}


def _db():
    conn = store.db()
    if getattr(_local, "ready", None) is not conn:
        conn.executescript(SCHEMA)
        _local.ready = conn
    return conn


# ------------------------------------------------------------------ pure maths

def parse_cboe(text: str) -> list[tuple[str, float]]:
    """Cboe CSV -> [(YYYY-MM-DD, close in vol points)] ascending. Single-column files use that column."""
    out = []
    rd = csv.reader(io.StringIO(text))
    head = next(rd, None) or []
    col = head.index("CLOSE") if "CLOSE" in head else len(head) - 1
    for r in rd:
        if len(r) <= col or not r[0].strip():
            continue
        try:
            m, d, y = r[0].strip().split("/")
            v = float(r[col])
        except ValueError:
            continue
        if v > 0:
            out.append((f"{int(y):04d}-{int(m):02d}-{int(d):02d}", v))
    out.sort()
    return out


def realised(closes: list[tuple[str, float]], n: int = 21, per_year: int = 252) -> dict[str, float]:
    """{date: annualised close-to-close vol of the n log returns ending that day}."""
    out = {}
    rets = []
    for i in range(1, len(closes)):
        a, b = closes[i - 1][1], closes[i][1]
        rets.append(math.log(b / a) if a and b and a > 0 and b > 0 else 0.0)
        if len(rets) >= n:
            w = rets[-n:]
            m = sum(w) / n
            out[closes[i][0]] = math.sqrt(sum((x - m) ** 2 for x in w) / (n - 1) * per_year)
    return out


def forward_realised(closes: list[tuple[str, float]], n: int = 21, per_year: int = 252) -> dict[str, float]:
    """{date: vol realised over the NEXT n returns} — what an option priced that day actually faced."""
    back = realised(closes, n, per_year)
    ds = [d for d, _ in closes]
    out = {}
    for i, d in enumerate(ds):
        j = i + n
        if j < len(ds) and ds[j] in back:
            out[d] = back[ds[j]]
    return out


def percentile(values: list[float], x: float) -> float | None:
    if not values or x is None:
        return None
    return sum(1 for v in values if v <= x) / len(values)


def rank(values: list[float], x: float) -> float | None:
    if not values or x is None:
        return None
    lo, hi = min(values), max(values)
    return (x - lo) / (hi - lo) if hi > lo else None


def atm_iv(rows: list[dict], spot: float) -> dict | None:
    """ATM IV from chain rows [{strike, call: {iv}, put: {iv}}]: strike-interpolate the call/put mean at spot."""
    pts = []
    for r in rows:
        ivs = [s["iv"] for s in (r.get("call"), r.get("put")) if s and s.get("iv")]
        if ivs and r.get("strike"):
            pts.append((r["strike"], sum(ivs) / len(ivs), len(ivs)))
    if not pts or not spot:
        return None
    pts.sort()
    below = [p for p in pts if p[0] <= spot]
    above = [p for p in pts if p[0] >= spot]
    if below and above:
        (k1, v1, n1), (k2, v2, n2) = below[-1], above[0]
        iv = v1 if k2 == k1 else v1 + (v2 - v1) * (spot - k1) / (k2 - k1)
        return {"iv": iv, "strikes": sorted({k1, k2}), "quotes": n1 + (n2 if k2 != k1 else 0), "extrapolated": False}
    k, v, n = min(pts, key=lambda p: abs(p[0] - spot))
    if abs(k / spot - 1) > 0.05:
        return None  # nothing within 5% of spot: not an ATM reading
    return {"iv": v, "strikes": [k], "quotes": n, "extrapolated": True}


def constant_maturity(iv1: float | None, du1: int | None, iv2: float | None, du2: int | None,
                      target: int = TARGET_DU) -> float | None:
    """Interpolate total variance (iv² · DU) to `target` DU; outside the bracket use the nearer expiry."""
    if iv1 is None and iv2 is None:
        return None
    if iv2 is None or not du2:
        return iv1
    if iv1 is None or not du1:
        return iv2
    if du1 <= target <= du2 and du2 > du1:
        w1, w2 = iv1 * iv1 * du1, iv2 * iv2 * du2
        w = w1 + (w2 - w1) * (target - du1) / (du2 - du1)
        return math.sqrt(w / target) if w > 0 else None
    return iv1 if abs(du1 - target) <= abs(du2 - target) else iv2


# ------------------------------------------------------------------ Cboe indices

def cboe_series(sym: str) -> dict:
    sym = sym.upper()
    if sym not in INDICES:
        raise LookupError(f"índice {sym} não suportado; disponíveis: {', '.join(INDICES)} / index {sym} not supported; available: {', '.join(INDICES)}")
    if config.MODE == "fixtures":
        raise LookupError("HIVG: modo fixtures não tem séries da Cboe (fonte online) / HIVG: fixtures mode has no Cboe series (online source)")
    path, meta = cached_file(CBOE_URL.format(sym=sym), CBOE, f"{sym}_History.csv", CBOE_TTL)
    pts = parse_cboe(path.read_text("utf-8", errors="replace"))
    return {"symbol": sym, "points": [(d, v / 100) for d, v in pts], "source": f"Cboe ({sym})",
            "ingested_at": meta.get("fetched_at"), "stale": bool(meta.get("stale"))}


# ------------------------------------------------------------------ B3 snapshots

def watch(underlying: str) -> None:
    _db().execute("INSERT OR IGNORE INTO ivhist_watch VALUES (?,?)", (underlying.upper(), now_iso()))
    _db().commit()


def watched() -> list[str]:
    rows = [r["underlying"] for r in _db().execute("SELECT underlying FROM ivhist_watch ORDER BY underlying").fetchall()]
    return sorted(set(rows) | set(WATCH_DEFAULT))


def _save(row: dict) -> None:
    cols = ("underlying", "trade_date", "spot", "iv_front", "exp_front", "du_front", "iv_next", "exp_next", "du_next",
            "iv_cm", "method", "source", "ingested_at")
    _db().execute(f"INSERT OR REPLACE INTO ivhist_b3 ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                  tuple(row.get(c) for c in cols))
    _db().commit()


def snapshot(underlying: str) -> dict:
    """Today's ATM IV (front + next monthly, 21-DU interpolation) from the live brapi chain."""
    u = underlying.upper()
    v1 = options.chain_view(u, None, {})
    monthly = [e for e in v1["expirations"] if options.is_monthly(e) and e >= (v1["trade_date"] or "")]
    if v1["du"] < MIN_DU:
        later = [e for e in monthly if e > v1["expiry"]]
        if not later:
            raise LookupError(f"{u}: sem vencimento mensal com {MIN_DU}+ DU / {u}: no monthly expiry with {MIN_DU}+ business days")
        v1 = options.chain_view(u, later[0], {})
    nxt = [e for e in monthly if e > v1["expiry"]]
    v2 = options.chain_view(u, nxt[0], {}) if nxt else None
    a1 = atm_iv(v1["rows"], v1["spot"]) if v1.get("spot") else None
    a2 = atm_iv(v2["rows"], v2["spot"]) if v2 and v2.get("spot") else None
    if not a1 and not a2:
        raise LookupError(f"{u}: sem IV no dinheiro (nenhuma série ATM com prêmio) / {u}: no at-the-money IV (no ATM series with a premium)")
    row = {"underlying": u, "trade_date": v1["trade_date"], "spot": v1["spot"],
           "iv_front": a1 and a1["iv"], "exp_front": v1["expiry"], "du_front": v1["du"],
           "iv_next": a2 and a2["iv"], "exp_next": v2 and v2["expiry"], "du_next": v2 and v2["du"],
           "method": "snapshot", "source": v1["source"], "ingested_at": v1["ingested_at"] or now_iso()}
    row["iv_cm"] = constant_maturity(row["iv_front"], row["du_front"], row["iv_next"], row["du_next"])
    if not v1.get("fixture"):
        _save(row)
    return row


def _monthly_after(d: date, n: int = 2, min_du: int = MIN_DU) -> list[date]:
    out, y, m = [], d.year, d.month
    while len(out) < n:
        e = options.b3_expiry(y, m)
        if e > d and business_days(d, e) >= min_du:
            out.append(e)
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def _past_chain_iv(u: str, exp: date, on: str, spot: float, rate: float) -> tuple[float | None, int, str | None]:
    """ATM IV of one past chain (brapi `date=`), our BS IV per series near the money."""
    from .sources import brapi_options as src
    ch = src.chain(u, exp.isoformat(), on)
    td = ch.get("date") or on
    du, T = options.year_fraction(date.fromisoformat(td), exp)
    rows: dict[float, dict] = {}
    for s in ch["series"]:
        k = s.get("strike")
        if not k or s.get("side") not in ("call", "put") or abs(k / spot - 1) > 0.12:
            continue
        price, _ = options.pick_price(s, td, "auto")
        iv, _ = options.implied_vol(price, spot, k, T, rate, s["side"]) if price else (None, None)
        if iv:
            rows.setdefault(k, {"strike": k, "call": None, "put": None})[s["side"]] = {"iv": iv}
    a = atm_iv(list(rows.values()), spot)
    return (a["iv"] if a else None), du, td


def backfill(underlying: str, weeks: int = 26) -> dict:
    """Rebuild weekly ATM IV points from brapi past chains (paid token; cached 30 days per chain)."""
    from .app import h_prices  # lazy: app imports this module's routes
    u = underlying.upper()
    weeks = max(1, min(int(weeks), 104))
    # spot as traded, like the past chains' strikes (h_prices restates COTAHIST; close_raw keeps the traded close)
    raw = {b["date"]: b.get("close_raw") or b["close"] for b in h_prices({}, u)["bars"] if b.get("close")}
    if not raw:
        raise LookupError(f"{u}: sem preços para o backfill / {u}: no prices for the backfill")
    curve = options.rate_curve()
    have = {r["trade_date"] for r in _db().execute("SELECT trade_date FROM ivhist_b3 WHERE underlying=?", (u,)).fetchall()}
    d = date.today()
    while not is_business_day(d) or d.isoformat() not in raw:
        d -= timedelta(days=1)
        if (date.today() - d).days > 15:
            break
    done, skipped, errors = 0, 0, []
    dates = sorted(raw)
    for i in range(weeks):
        day_ = d - timedelta(days=7 * (i + 1))
        j = bisect_right(dates, day_.isoformat()) - 1
        if j < 0:
            break
        on = dates[j]
        if on in have:
            skipped += 1
            continue
        try:
            rate = options.risk_free(None, on, curve)["r_cont"]
            e1, e2 = _monthly_after(date.fromisoformat(on))
            iv1, du1, td = _past_chain_iv(u, e1, on, raw[on], rate)
            iv2, du2, _ = _past_chain_iv(u, e2, on, raw[on], rate)
        except (SourceError, LookupError, ValueError) as e:
            errors.append(f"{on}: {e}")
            if len(errors) >= 3 and not done:
                break
            continue
        if iv1 is None and iv2 is None:
            errors.append(f"{on}: sem IV ATM / {on}: no ATM IV")
            continue
        _save({"underlying": u, "trade_date": td if td == on else on, "spot": raw[on], "iv_front": iv1,
               "exp_front": e1.isoformat(), "du_front": du1, "iv_next": iv2, "exp_next": e2.isoformat(), "du_next": du2,
               "iv_cm": constant_maturity(iv1, du1, iv2, du2), "method": "backfill",
               "source": "brapi Pro (cadeia histórica) + BS próprio", "ingested_at": now_iso()})
        done += 1
    return {"underlying": u, "added": done, "skipped": skipped, "errors": errors[:10]}


def _from_captures(u: str) -> dict[str, dict]:
    """ATM IV per session from OPT's local chain captures (read-only; table may not exist yet)."""
    try:
        rows = store.rows("SELECT trade_date, expiration, strike, side, iv, spot, du FROM brapi_opt_capture "
                          "WHERE underlying=? AND iv IS NOT NULL", (u,))
    except Exception:  # noqa: BLE001 — OPT never ran: no table
        return {}
    by: dict[tuple, dict] = {}
    for r in rows:
        g = by.setdefault((r["trade_date"], r["expiration"]), {"spot": r["spot"], "du": r["du"], "rows": {}})
        g["rows"].setdefault(r["strike"], {"strike": r["strike"], "call": None, "put": None})[r["side"]] = {"iv": r["iv"]}
    out: dict[str, dict] = {}
    for (td, exp), g in by.items():
        if not g["spot"] or (g["du"] or 0) < MIN_DU:
            continue
        a = atm_iv(list(g["rows"].values()), g["spot"])
        if not a:
            continue
        cur = out.get(td)
        if cur is None or abs(g["du"] - TARGET_DU) < abs(cur["du_front"] - TARGET_DU):
            out[td] = {"trade_date": td, "spot": g["spot"], "iv_cm": a["iv"], "iv_front": a["iv"], "exp_front": exp,
                       "du_front": g["du"], "method": "captura OPT"}
    return out


def b3_points(u: str) -> list[dict]:
    snaps = {r["trade_date"]: dict(r) for r in
             _db().execute("SELECT * FROM ivhist_b3 WHERE underlying=? ORDER BY trade_date", (u,)).fetchall()}
    for td, r in _from_captures(u).items():
        snaps.setdefault(td, r)
    return [snaps[d] for d in sorted(snaps) if snaps[d].get("iv_cm") or snaps[d].get("iv_front")]


# ------------------------------------------------------------------ assembled view

def _closes(ticker: str) -> tuple[list[tuple[str, float]], str | None, str | None]:
    from . import stats_api
    try:
        c, src = stats_api.closes(ticker)
        return sorted((d, v) for d, v in c.items() if v), src, None
    except Exception as e:  # noqa: BLE001 — realised vol is optional context
        return [], None, f"{ticker}: {e}"


def view(iv_pts: list[tuple[str, float]], closes: list[tuple[str, float]], period: str, rv_n: int = 21,
         full_rv: bool = False) -> dict:
    """Series + stats for one IV history against one price history.

    full_rv adds the daily realised series of the whole window (rv_dates / rv_all) for sparse IV histories."""
    rv = realised(closes, rv_n) if closes else {}
    fwd = forward_realised(closes, rv_n) if closes else {}
    days = PERIODS.get(period)
    cut = (date.today() - timedelta(days=days)).isoformat() if days else "0000"
    pts = [(d, v) for d, v in iv_pts if d >= cut]
    extra = {}
    if full_rv:
        ds = [d for d in sorted(rv) if d >= cut]
        extra = {"rv_dates": ds, "rv_all": [rv[d] for d in ds]}
    if not pts:
        return {"dates": [], "iv": [], "rv": [], "stats": {"rv": extra["rv_all"][-1] if extra.get("rv_all") else None,
                                                             "date": extra["rv_dates"][-1] if extra.get("rv_dates") else None},
                **extra}
    rv_dates = sorted(rv)
    rv_on = lambda d: rv[rv_dates[bisect_right(rv_dates, d) - 1]] if rv_dates and bisect_right(rv_dates, d) else None
    ivs = [v for _, v in pts]
    cur_d, cur = pts[-1]
    rv_cur = rv_on(cur_d)
    spreads = [v - fwd[d] for d, v in pts if d in fwd]
    year_cut = (date.fromisoformat(cur_d) - timedelta(days=365)).isoformat()
    last_year = [v for d, v in pts if d >= year_cut]
    stats = {
        "date": cur_d, "iv": cur, "rv": rv_cur, "iv_minus_rv": cur - rv_cur if rv_cur is not None else None,
        "percentile": percentile(ivs, cur), "rank": rank(ivs, cur), "mean": sum(ivs) / len(ivs),
        "min": min(ivs), "max": max(ivs), "n": len(ivs), "first": pts[0][0],
        "high_1y": max(last_year) if last_year else None, "low_1y": min(last_year) if last_year else None,
        "chg_1m": None, "vrp_mean": sum(spreads) / len(spreads) if spreads else None, "vrp_n": len(spreads),
        "vrp_hit": sum(1 for s in spreads if s > 0) / len(spreads) if spreads else None,
    }
    m_cut = (date.fromisoformat(cur_d) - timedelta(days=30)).isoformat()
    base = next((v for d, v in reversed(pts) if d <= m_cut), None)
    stats["chg_1m"] = cur - base if base is not None else None
    return {"dates": [d for d, _ in pts], "iv": ivs, "rv": [rv.get(d) for d, _ in pts], "stats": stats, **extra}


def index_view(sym: str, period: str = "5Y", rv_n: int = 21) -> dict:
    s = cboe_series(sym)
    pt, en, under = INDICES[s["symbol"]]
    closes, csrc, err = _closes(under) if under else ([], None, None)
    v = view(s["points"], closes, period, rv_n)
    return {"kind": "index", "index": s["symbol"], "label": pt, "label_en": en, "underlying": under, "period": period,
            "rv_window": rv_n, **v, "source": s["source"], "price_source": csrc, "ingested_at": s["ingested_at"],
            "stale": s["stale"], "errors": [err] if err else [],
            "notes": ["Índices de volatilidade da Cboe (30 dias, metodologia VIX sobre a cadeia de opções listadas); "
                      "fechamento diário. Realizada = desvio-padrão dos retornos logarítmicos diários × √252 do ativo "
                      "de referência (preços ajustados)."]}


def security_view(ticker: str, period: str = "1Y", rv_n: int = 21, watch_b3: bool = True) -> dict:
    """watch_b3=False reads a B3 name's history without adding it to the watch list (GD's IV tile: opening a
    dashboard must not start daily paid chain snapshots; HIVG itself keeps watching)."""
    t = ticker.upper()
    r = markets.route(t)
    sym = r.symbol if r is not None and r.market == "US" else t
    idx = SECURITY_INDEX.get(sym)
    if r is not None and r.market == "US":
        if not idx:
            raise LookupError(f"{t}: sem índice de volatilidade gratuito (Cboe publica VIX por ação só para "
                              f"AAPL, AMZN, GOOG, GS e IBM); ETFs mapeados: SPY, QQQ, IWM, DIA, EWZ, EEM, EFA, FXI, USO, GLD, SLV, GDX / {t}: no free volatility index (Cboe publishes per-stock VIX only for AAPL, AMZN, GOOG, GS and IBM); mapped ETFs: SPY, QQQ, IWM, DIA, EWZ, EEM, EFA, FXI, USO, GLD, SLV, GDX")
        out = index_view(idx, period, rv_n)
        if out["underlying"] != t:  # e.g. GOOGL -> VXGOG (GOOG): compare with the security itself
            closes, csrc, err = _closes(t)
            out.update(view(cboe_series(idx)["points"], closes, period, rv_n), price_source=csrc,
                       errors=[err] if err else [], underlying=t)
        return {**out, "kind": "security", "ticker": t}
    if r is not None:
        raise LookupError("HIVG: disponível para ações/ETFs da B3 e dos EUA / HIVG: available for B3 and US stocks/ETFs")
    # B3: local snapshots (+ backfill / OPT captures); VXEWZ as the index-level Brazil proxy
    if config.MODE != "fixtures" and watch_b3:
        watch(t)
    pts = b3_points(t)
    iv_pts = [(p["trade_date"], p.get("iv_cm") or p.get("iv_front")) for p in pts]
    closes, csrc, err = _closes(t)
    errors = [err] if err else []
    v = view(iv_pts, closes, period, rv_n, full_rv=True)  # realised vol shows from day one, IV as snapshots accrue
    proxy = None
    try:  # index-level reference: VXEWZ for Brazil (or the security's own Cboe index, e.g. IVVB11 -> VIX)
        pv = cboe_series(idx or "VXEWZ")
        days = PERIODS.get(period)
        cut = (date.today() - timedelta(days=days)).isoformat() if days else "0000"
        proxy = {"index": pv["symbol"], "label": INDICES[pv["symbol"]][0], "label_en": INDICES[pv["symbol"]][1],
                 "points": [(d, x) for d, x in pv["points"] if d >= cut], "source": pv["source"]}
    except (SourceError, LookupError, OSError) as e:
        errors.append(f"{idx or 'VXEWZ'}: {e}")
    return {"kind": "b3", "ticker": t, "period": period, "rv_window": rv_n, **v,
            "points": pts[-400:], "proxy": proxy, "first_snapshot": pts[0]["trade_date"] if pts else None,
            "methods": sorted({p.get("method") for p in pts if p.get("method")}),
            "source": "brapi Pro (cadeia) + Black-Scholes próprio (DU/252, CDI)", "price_source": csrc,
            "ingested_at": pts[-1].get("ingested_at") if pts else None, "stale": False, "errors": errors,
            "poller": {**_state, "watched": watched()},
            "notes": ["Não existe arquivo gratuito de IV histórica para ações da B3: a série é construída aqui — "
                      "um retrato diário da IV no dinheiro (vencimento mensal mais próximo com 5+ DU e o seguinte, "
                      "interpolados para 21 DU pela variância total) gravado no banco local a partir do primeiro uso.",
                      "Backfill: reconstrói pontos semanais a partir das cadeias passadas da brapi Pro (token pago; "
                      "1 requisição por pregão amostrado). Sessões abertas no OPT também entram.",
                      "VXEWZ (Cboe) é a IV de 30 dias do ETF EWZ em dólares — referência de nível para o Brasil, "
                      "não a IV de uma ação da B3."]}


# ------------------------------------------------------------------ poller

def _due(u: str) -> bool:
    r = _db().execute("SELECT MAX(ingested_at) AS t FROM ivhist_b3 WHERE underlying=? AND method='snapshot'", (u,)).fetchone()
    if not r or not r["t"]:
        return True
    try:
        last = datetime.fromisoformat(r["t"])
    except ValueError:
        return True
    return (datetime.now(timezone.utc) - last).total_seconds() > 20 * 3600


def poll_once() -> list[str]:
    done = []
    for u in watched():
        if not _due(u):
            continue
        try:
            snapshot(u)
            done.append(u)
        except Exception as e:  # noqa: BLE001 — one bad underlying must not stop the others
            _state["last_error"] = f"{u}: {e}"
    _state["last_run"] = now_iso()
    return done  # snapshots are keyed by session, so a weekend run just rewrites the last one


def start_poller(interval: float = POLL_SECONDS) -> None:
    """Daily ATM IV snapshots for the watched B3 underlyings (idempotent; no-op in fixtures mode)."""
    if config.MODE == "fixtures" or _state["poller"]:
        return
    _state["poller"] = True

    def loop():
        time.sleep(90)  # let the worker warm up first
        while True:
            try:
                poll_once()
            except Exception as e:  # noqa: BLE001
                _state["last_error"] = str(e)
            time.sleep(interval)

    threading.Thread(target=loop, daemon=True, name="ivhist-poller").start()


# ------------------------------------------------------------------ routes

def h_hivg_index(q):
    """Index-level IV. q: index= (default VIX), period=1Y|2Y|5Y|10Y|MAX, rv=21."""
    period = (q.get("period") or "5Y").upper()
    if period not in PERIODS:
        raise ValueError(f"period ∈ {list(PERIODS)}")
    out = index_view(q.get("index") or "VIX", period, int(q.get("rv") or 21))
    return {**out, "indices": [{"symbol": k, "label": v[0], "label_en": v[1], "underlying": v[2]} for k, v in INDICES.items()]}


def h_hivg(q, ticker):
    """IV history for a security. q: period=, rv=21, snapshot=1 (take today's B3 snapshot first), watch=0 (read a B3
    name without adding it to the daily-snapshot watch list)."""
    period = (q.get("period") or "1Y").upper()
    if period not in PERIODS:
        raise ValueError(f"period ∈ {list(PERIODS)}")
    errors = []
    if q.get("snapshot") == "1" and markets.route(ticker) is None:
        try:
            snapshot(ticker)
        except (SourceError, LookupError, ValueError) as e:
            errors.append(f"snapshot: {e}")
    out = security_view(ticker, period, int(q.get("rv") or 21), watch_b3=q.get("watch") != "0")
    out["errors"] = errors + out.get("errors", [])
    return out


def h_hivg_backfill(q, ticker):
    """Backfill weekly B3 ATM IV from brapi past chains. q: weeks=26 (max 104)."""
    if markets.route(ticker) is not None:
        raise LookupError("backfill só para opções da B3 / backfill only for B3 options")
    return backfill(ticker, int(q.get("weeks") or 26))


ROUTES_GET = [
    (r"^/api/hivg$", h_hivg_index),
    (r"^/api/hivg/([A-Za-z0-9._^=\-]+)$", h_hivg),
    (r"^/api/hivg/([A-Za-z0-9._^=\-]+)/backfill$", h_hivg_backfill),
]
