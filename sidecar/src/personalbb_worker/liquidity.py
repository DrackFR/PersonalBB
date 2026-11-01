"""LIQ: market liquidity (B3 and per stock), portfolio liquidation horizon and global liquidity.

Three blocks, each served by its own route so the panel can load them independently:

  /api/liq/holdings[?part=0.2&tickers=A,B]  LEDGER positions (or a typed list): ADTV 20/60 sessions of the financial
      volume, days to liquidate each position at 20% / 30% (or `part`) of ADTV20, the liquidation profile (share of the
      portfolio's value that can be sold within 1/2/5/10/20 sessions) and a liquidity score = % of value sellable in
      one session at 20% of ADTV20.
  /api/liq/stock/<ticker>                   one security: daily financial volume, ADTV20/60, percentile of today's
      ADTV20 against its own history, last-session volume relative to ADTV20.
  /api/liq/market                           B3 official totals from the Boletim Diário (BDI, free): average daily
      traded value per month (AverageChart, ~5 years assembled from yearly snapshots), the latest sessions' traded
      value (StocksOperationSummary, ~1 month window published) and the day/month/year averages (DailyAverageStocks).
  /api/liq/global                           FRED: Fed balance sheet (WALCL), reverse repo (RRPONTSYD), Treasury General
      Account (WTREGEN) → net liquidity = WALCL − RRP − TGA (weekly, Wednesday levels); US M2 (M2SL); BCB SGS Brazil
      M2 (27810) and M4 (27815), end-of-period balances.

Financial volume of a bar: COTAHIST stores the traded value in R$ already (VOLTOT); brapi, Tiingo and the crypto
exchanges store a quantity, so value = quantity × the unadjusted close (an approximation of Σ price × quantity).
Macro ids (CDI.IDX, USDBRL.FX…) have no volume and are reported as such.
"""

import json
import math
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

from . import kvcache, store
from .net import SourceError, now_iso

ADTV_SHORT = 20
ADTV_LONG = 60
PARTS = (0.2, 0.3)
HORIZONS = (1, 2, 5, 10, 20)
SCORE_PART = 0.2
CACHE_VERSION = 1
MARKET_TTL = 6 * 3600
GLOBAL_YEARS = 10

NOTE = {
    "pt": "Volume financeiro: COTAHIST já traz o valor negociado em R$; brapi/Tiingo/cripto trazem quantidade, então valor = "
          "quantidade × fechamento sem ajuste (aproximação). ADTV = média do valor negociado nos últimos 20/60 pregões com barra. "
          "Dias para liquidar = valor da posição ÷ (participação × ADTV20): supõe vender no máximo essa fração do volume médio por "
          "pregão, sem impacto de preço. Pontuação = % do valor da carteira vendável em 1 pregão a 20% do ADTV20.",
    "en": "Financial volume: COTAHIST already holds the traded value in R$; brapi/Tiingo/crypto hold a quantity, so value = "
          "quantity × unadjusted close (approximation). ADTV = mean traded value over the last 20/60 sessions with a bar. "
          "Days to liquidate = position value ÷ (participation × ADTV20): assumes selling at most that fraction of the average "
          "volume per session, with no price impact. Score = % of the portfolio's value sellable in 1 session at 20% of ADTV20.",
}


# ---------------------------------------------------------------- pure helpers

def fin_value(bar: dict) -> float | None:
    """Traded value of one bar in the bar's currency (None when the source has no volume)."""
    v = bar.get("volume")
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return None
    src = bar.get("source") or ""
    if "COTAHIST" in src:
        return float(v)
    c = bar.get("close")
    return float(v) * float(c) if c else None


def mean(xs: list[float]) -> float | None:
    return sum(xs) / len(xs) if xs else None


def median(xs: list[float]) -> float | None:
    if not xs:
        return None
    s = sorted(xs)
    n = len(s)
    return s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2


def rolling_mean(xs: list[float | None], window: int) -> list[float | None]:
    """Trailing mean over `window` values (None until the window is full; None inputs are skipped, not zero)."""
    out: list[float | None] = []
    for i in range(len(xs)):
        w = [x for x in xs[max(0, i - window + 1): i + 1] if x is not None]
        out.append(sum(w) / len(w) if i + 1 >= window and len(w) >= window * 0.75 else None)
    return out


def percentile_rank(xs: list[float], x: float) -> float | None:
    """Share of xs at or below x (0–1)."""
    xs = [v for v in xs if v is not None]
    return sum(1 for v in xs if v <= x) / len(xs) if xs else None


def adtv_stats(bars: list[dict]) -> dict:
    """ADTV numbers from bars sorted by date."""
    vals = [(b["date"], fin_value(b)) for b in bars if b.get("close")]
    vals = [(d, v) for d, v in vals if v is not None]
    if not vals:
        return {"n": 0}
    xs = [v for _, v in vals]
    a20 = mean(xs[-ADTV_SHORT:]) if len(xs) >= 5 else None
    a60 = mean(xs[-ADTV_LONG:]) if len(xs) >= 5 else None
    last_d, last_v = vals[-1]
    prev20 = xs[-ADTV_SHORT - 1:-1]
    return {"n": len(xs), "adtv20": a20, "adtv60": a60, "median20": median(xs[-ADTV_SHORT:]),
            "sessions20": min(len(xs), ADTV_SHORT), "sessions60": min(len(xs), ADTV_LONG),
            "last_date": last_d, "last_value": last_v,
            "rvol": last_v / mean(prev20) if len(prev20) >= 5 and mean(prev20) else None,
            "zero_days20": sum(1 for v in xs[-ADTV_SHORT:] if v <= 0)}


def days_to_liquidate(value: float, adtv: float | None, part: float) -> float | None:
    if not adtv or adtv <= 0 or part <= 0 or value is None:
        return None
    return abs(value) / (part * adtv)


def profile(positions: list[dict], part: float, horizons=HORIZONS) -> list[dict]:
    """Share of the total value sellable within each horizon (positions without ADTV count as unsellable)."""
    tot = sum(abs(p["value"]) for p in positions if p.get("value"))
    out = []
    for h in horizons:
        sold = 0.0
        for p in positions:
            v = abs(p.get("value") or 0.0)
            a = p.get("adtv20")
            sold += min(v, part * a * h) if a and a > 0 else 0.0
        out.append({"sessions": h, "share": sold / tot if tot else None, "value": sold})
    return out


def yoy(obs: list[tuple[str, float]], lag: int) -> list[tuple[str, float]]:
    """Change vs `lag` observations earlier, as a ratio (monthly series → lag 12)."""
    return [(obs[i][0], obs[i][1] / obs[i - lag][1] - 1) for i in range(lag, len(obs)) if obs[i - lag][1]]


def asof_join(dates: list[str], obs: list[tuple[str, float]], max_gap_days: int = 7) -> list[float | None]:
    """Value of `obs` on or before each date (None when the last observation is older than max_gap_days)."""
    out, j, cur, cur_d = [], 0, None, None
    for d in dates:
        while j < len(obs) and obs[j][0] <= d:
            cur_d, cur = obs[j]
            j += 1
        ok = cur_d is not None and (date.fromisoformat(d) - date.fromisoformat(cur_d)).days <= max_gap_days
        out.append(cur if ok else None)
    return out


def net_liquidity(walcl: list[tuple[str, float]], tga: list[tuple[str, float]], rrp_bn: list[tuple[str, float]]) -> list[dict]:
    """Weekly net liquidity on the WALCL (Wednesday) dates, US$ bn: WALCL (mn) − TGA (mn) − RRP (bn)."""
    ds = [d for d, _ in walcl]
    t = asof_join(ds, tga)
    r = asof_join(ds, rrp_bn)
    out = []
    for (d, w), tv, rv in zip(walcl, t, r):
        if tv is None or rv is None:
            continue
        out.append({"date": d, "walcl": w / 1000, "tga": tv / 1000, "rrp": rv, "net": w / 1000 - tv / 1000 - rv})
    return out


def change_at(obs: list[tuple[str, float]], days: int) -> tuple[float | None, float | None]:
    """(absolute, relative) change of the last value vs the last observation at least `days` calendar days earlier."""
    if not obs:
        return None, None
    d1, v1 = obs[-1]
    cut = (date.fromisoformat(d1) - timedelta(days=days)).isoformat()
    base = next((v for d, v in reversed(obs) if d <= cut), None)
    if base is None:
        return None, None
    return v1 - base, (v1 / base - 1) if base else None


# ---------------------------------------------------------------- per-security volume

def _bars(ticker: str) -> tuple[dict, list[dict]]:
    from .app import h_prices  # lazy: app imports this module's routes
    d = h_prices({}, ticker)
    return d, [b for b in d.get("bars") or [] if b.get("close")]


def _security_info(ticker: str, d: dict) -> dict:
    sec = d.get("security") or {}
    return {"ticker": sec.get("ticker") or ticker.upper(), "name": sec.get("name"), "currency": sec.get("currency") or "BRL",
            "market": sec.get("market") or "BR", "sources": d.get("sources") or []}


def _is_macro(ticker: str) -> bool:
    from . import markets
    return markets.is_macro(markets.route(ticker))


def h_stock(q, ticker):
    t = ticker.upper()
    if _is_macro(t):
        raise LookupError(f"{t}: série macro sem volume / macro series has no volume")
    d, bars = _bars(t)
    if not bars:
        raise LookupError(f"{t}: sem preços / no prices")
    years = int(q.get("years") or 2) if str(q.get("years") or "2").isdigit() else 2
    since = (date.fromisoformat(bars[-1]["date"]) - timedelta(days=round(365.25 * max(1, min(years, 20))))).isoformat()
    bars = [b for b in bars if b["date"] >= since]
    vals = [fin_value(b) for b in bars]
    if not any(v is not None for v in vals):
        raise LookupError(f"{t}: a fonte de preços não traz volume / the price source has no volume")
    r20, r60 = rolling_mean(vals, ADTV_SHORT), rolling_mean(vals, ADTV_LONG)
    st = adtv_stats(bars)
    hist20 = [x for x in r20 if x is not None]
    srcs = sorted({b.get("source") or "" for b in bars})
    return {**_security_info(t, d), **st,
            "series": [[b["date"], v, a, c] for b, v, a, c in zip(bars, vals, r20, r60)],
            "pct_adtv20": percentile_rank(hist20, st["adtv20"]) if st.get("adtv20") else None,
            "bar_sources": srcs, "mixed_sources": len(srcs) > 1,
            "years": years, "note": NOTE, "computed_at": now_iso()}


def _one_position(t: str) -> dict:
    if _is_macro(t):
        return {"ticker": t, "error": "série macro sem volume / macro series has no volume"}
    try:
        d, bars = _bars(t)
    except Exception as e:  # one bad ticker never fails the table
        return {"ticker": t, "error": str(e)}
    if not bars:
        return {"ticker": t, "error": "sem preços / no prices"}
    return {**_security_info(t, d), "last": bars[-1]["close"], "last_date": bars[-1]["date"], **adtv_stats(bars)}


def _part(q) -> float:
    try:
        p = float(q.get("part") or 0.2)
    except ValueError:
        raise ValueError("part entre 0,01 e 1 / part between 0.01 and 1") from None
    if not 0.01 <= p <= 1:
        raise ValueError("part entre 0,01 e 1 / part between 0.01 and 1")
    return p


def h_holdings(q):
    """LEDGER positions (accounts summed) or ?tickers=A,B (quantity 1 each, for a liquidity comparison only)."""
    part = _part(q)
    typed = [x.strip().upper() for x in (q.get("tickers") or "").split(",") if x.strip()][:60]
    from . import ledger
    if typed:
        held = [{"ticker": x, "qty": None, "currency": None} for x in dict.fromkeys(typed)]
        mode = "list"
    else:
        agg: dict[str, dict] = {}
        for p in ledger.positions()["positions"]:
            if p["qty"] > 1e-9:
                h = agg.setdefault(p["ticker"], {"ticker": p["ticker"], "qty": 0.0, "currency": p.get("currency")})
                h["qty"] += p["qty"]
        held = list(agg.values())
        mode = "ledger"
    if not held:
        return {"mode": mode, "empty": True, "positions": [], "note": NOTE}
    with ThreadPoolExecutor(max_workers=4) as pool:
        info = dict(zip([h["ticker"] for h in held], pool.map(lambda h: _one_position(h["ticker"]), held)))
    rows = []
    for h in held:
        r = {**info[h["ticker"]], "qty": h["qty"]}
        if h.get("currency") and not r.get("currency"):
            r["currency"] = h["currency"]
        if r.get("last") and h["qty"]:
            r["value"] = h["qty"] * r["last"]
            for p in PARTS + ((part,) if part not in PARTS else ()):
                r[f"days_{round(p * 100)}"] = days_to_liquidate(r["value"], r.get("adtv20"), p)
            r["pct_adtv20"] = r["value"] / r["adtv20"] if r.get("adtv20") else None
        rows.append(r)
    out = {"mode": mode, "part": part, "positions": sorted(rows, key=lambda r: -(r.get("value") or 0)),
           "note": NOTE, "computed_at": now_iso()}
    if mode == "ledger":
        # profile and score per currency: BRL and USD values are not summed without FX (shown side by side)
        by_cur: dict[str, list[dict]] = {}
        for r in rows:
            if r.get("value"):
                by_cur.setdefault(r.get("currency") or "BRL", []).append(r)
        out["by_currency"] = {}
        for cur, rs in by_cur.items():
            prof = profile(rs, part)
            score = profile(rs, SCORE_PART, (1,))[0]["share"]
            days = [r.get(f"days_{round(part * 100)}") for r in rs]
            out["by_currency"][cur] = {
                "value": sum(r["value"] for r in rs), "profile": prof,
                "score": score * 100 if score is not None else None,
                "max_days": max((x for x in days if x is not None), default=None),
                "no_volume": [r["ticker"] for r in rs if not r.get("adtv20")]}
    return out


# ---------------------------------------------------------------- B3 market totals (BDI)

def parse_average_chart(rows: list[dict]) -> tuple[list[tuple[str, float]], tuple[str, float] | None]:
    """AverageChart rows → (complete months [(YYYY-MM, R$ mn/day)], month-to-date (date, value) or None)."""
    months, mtd = {}, None
    for r in rows:
        d = (r.get("RptDt") or "")[:10]
        v = r.get("LastPric")
        if len(d) < 10 or v is None:
            continue
        if d.endswith("-01"):
            months[d[:7]] = float(v)
        else:
            mtd = (d, float(v))
    if mtd and mtd[0][:7] in months:
        mtd = None
    return sorted(months.items()), mtd


def parse_op_summary(rows: list[dict]) -> dict:
    """StocksOperationSummary rows → {label: {"trades", "value" (R$), "share"}} for the TOTAL lines and the indices."""
    out = {}
    for r in rows:
        lab = " ".join(str(r.get("TckrSymb") or "").split())
        if not lab:
            continue
        val = r.get("ValueInThousand")
        out[lab] = {"trades": r.get("NmbrTradesDay"), "value": float(val) * 1000 if val is not None else None,
                    "share": r.get("Part2")}
    return out


def parse_daily_avg(rows: list[dict]) -> list[dict]:
    keys = {"Dia": ("day", "Dia", "Day"), "Mês": ("month", "Mês", "Month"), "Mês anterior": ("prev_month", "Mês anterior", "Previous month"),
            "Trimestre": ("quarter", "Trimestre", "Quarter"), "Trimestre anterior": ("prev_quarter", "Trimestre anterior", "Previous quarter"),
            "Semestre": ("half", "Semestre", "Half-year"), "Semestre anterior": ("prev_half", "Semestre anterior", "Previous half-year"),
            "Ano": ("year", "Ano", "Year"), "Ano anterior": ("prev_year", "Ano anterior", "Previous year")}
    out = []
    for r in rows:
        lab = str(r.get("TckrSymb") or "").strip()
        k = next((v for kk, v in keys.items() if _fold(kk) == _fold(lab)), None)
        if k and r.get("VlmTradedDay") is not None:
            out.append({"key": k[0], "label": k[1], "label_en": k[2], "value": float(r["VlmTradedDay"]) * 1e6,
                        "trades": r.get("NmbrTradesDay")})
    return out


def _fold(s: str) -> str:
    """Key that ignores accented letters altogether ("Mês" and a mis-encoded "M�s" both give "ms"), so labels match
    whether B3 serves them in UTF-8 or with replacement characters."""
    return "".join(ch for ch in (s or "").lower() if ch.isascii() and ch.isalnum())


def _sessions_back(start: date, n: int) -> list[date]:
    from .sources.b3_bdi import previous_session
    from .calendar_br import is_business_day
    d = start if is_business_day(start) else previous_session(start)
    out = [d]
    while len(out) < n:
        d = previous_session(d)
        out.append(d)
    return out


def market() -> dict:
    from .sources import b3_bdi
    wd = date.fromisoformat(b3_bdi.workday())
    errors: dict[str, str] = {}
    ingested: list[str] = []

    # monthly ADTV: one AverageChart snapshot per year (each holds the 12 previous complete months + month-to-date)
    months: dict[str, float] = {}
    mtd = None
    snaps = [wd] + [_sessions_back(date(wd.year - k, wd.month, min(wd.day, 28)), 1)[0] for k in range(1, 6)]

    def avg_snap(d: date):
        try:
            return d, b3_bdi.table("AverageChart", d.isoformat(), max_pages=1)
        except SourceError as e:
            return d, e
    with ThreadPoolExecutor(max_workers=3) as pool:
        for d, res in pool.map(avg_snap, snaps):
            if isinstance(res, Exception):
                errors[f"AverageChart {d}"] = str(res)
                continue
            ingested.append(res.get("ingested_at") or "")
            ms, m = parse_average_chart(res.get("rows") or [])
            for k, v in ms:
                months.setdefault(k, v)
            if d == wd and m:
                mtd = m

    # daily traded value for the sessions B3 still publishes (~1 month), kept in kv so the history grows over time
    hist_key = "liq:b3:daily"
    hist = json.loads(store.kv_get(hist_key) or "{}")

    def op_day(d: date):
        try:
            return d, b3_bdi.table("StocksOperationSummary", d.isoformat(), max_pages=1)
        except SourceError as e:
            return d, e
    days = _sessions_back(wd, 23)
    with ThreadPoolExecutor(max_workers=4) as pool:
        res_days = list(pool.map(op_day, days))
    latest = None
    for d, res in res_days:
        if isinstance(res, Exception):
            errors[f"StocksOperationSummary {d}"] = str(res)
            continue
        p = parse_op_summary(res.get("rows") or [])
        cash = next((v for k, v in p.items() if _fold(k) == "totalavista"), None)
        total = next((v for k, v in p.items() if _fold(k) == "totalgeral"), None)
        if cash and cash.get("value"):
            hist[d.isoformat()] = {"cash": cash["value"], "total": (total or {}).get("value"), "trades": cash.get("trades")}
            if latest is None or d.isoformat() > latest[0]:
                latest = (d.isoformat(), p)
    store.kv_set(hist_key, json.dumps(hist))

    try:
        da = b3_bdi.table("DailyAverageStocks", wd.isoformat(), max_pages=1)
        averages = parse_daily_avg(da.get("rows") or [])
    except SourceError as e:
        errors["DailyAverageStocks"] = str(e)
        averages = []

    daily = [{"date": d, **v} for d, v in sorted(hist.items())]
    cash_vals = [x["cash"] for x in daily]
    breakdown = []
    if latest:
        for k, v in latest[1].items():
            breakdown.append({"label": k, **v})
    return {"workday": wd.isoformat(), "monthly": [{"month": k, "adtv": v * 1e6} for k, v in sorted(months.items())],
            "mtd": {"date": mtd[0], "adtv": mtd[1] * 1e6} if mtd else None,
            "daily": daily, "daily_mean20": mean(cash_vals[-20:]) if cash_vals else None,
            "latest": {"date": latest[0], "rows": breakdown} if latest else None,
            "averages": averages, "errors": errors, "source": "B3 BDI",
            "url": "https://arquivos.b3.com.br/bdi/", "ingested_at": max(ingested, default=None),
            "note": {"pt": "Totais oficiais do Boletim Diário da B3 (BDI): média diária do volume financeiro por mês (ações), "
                           "valor negociado por pregão no mercado à vista (lote padrão + fracionário + demais ativos). A B3 publica "
                           "cerca de 1 mês de boletins; o histórico diário cresce a cada consulta.",
                     "en": "Official totals from the B3 daily bulletin (BDI): average daily traded value per month (equities), "
                           "value traded per session in the cash market (round lot + odd lot + other assets). B3 publishes about "
                           "one month of bulletins; the daily history grows with each visit."}}


def h_market(q):
    data, ing, stale = kvcache.cached(f"liq:market:v{CACHE_VERSION}", 0 if q.get("refresh") else MARKET_TTL, market)
    return {**data, "cache_ingested_at": ing, "stale": stale}


# ---------------------------------------------------------------- global liquidity (FRED + SGS)

def _obs(d: dict) -> list[tuple[str, float]]:
    return [(o["date"], o["value"]) for o in d.get("obs") or [] if o.get("value") is not None]


def _latest_row(key: str, label: str, label_en: str, unit: str, obs: list[tuple[str, float]], source: str, freq: str) -> dict:
    row = {"key": key, "label": label, "label_en": label_en, "unit": unit, "source": source, "freq": freq,
           "last": obs[-1][1] if obs else None, "date": obs[-1][0] if obs else None}
    for name, days in (("1m", 30), ("3m", 91), ("12m", 365)):
        a, r = change_at(obs, days)
        row[f"chg_{name}"], row[f"pct_{name}"] = a, r
    return row


def global_liquidity(years: int = GLOBAL_YEARS) -> dict:
    from .sources import bcb, fred
    errors: dict[str, str] = {}
    ingested: dict[str, str | None] = {}
    ids_fred = ("WALCL", "RRPONTSYD", "WTREGEN", "M2SL")
    ids_sgs = ("27810", "27815")

    def get(kind_id):
        kind, sid = kind_id
        try:
            return kind_id, (fred.series(sid, years) if kind == "fred" else bcb.series(sid, years))
        except SourceError as e:
            return kind_id, e
    with ThreadPoolExecutor(max_workers=4) as pool:
        res = dict(pool.map(get, [("fred", s) for s in ids_fred] + [("sgs", s) for s in ids_sgs]))
    obs: dict[str, list[tuple[str, float]]] = {}
    for (kind, sid), d in res.items():
        if isinstance(d, Exception):
            errors[sid] = str(d)
            obs[sid] = []
            continue
        if d.get("error"):
            errors[sid] = d["error"]
        ingested[sid] = d.get("ingested_at")
        obs[sid] = _obs(d)
    net = net_liquidity(obs["WALCL"], obs["WTREGEN"], obs["RRPONTSYD"])
    m2us = [(d, v) for d, v in obs["M2SL"]]                         # US$ bn
    m2br = [(d, v / 1e6) for d, v in obs["27810"]]                  # R$ thousand → R$ bn
    m4br = [(d, v / 1e6) for d, v in obs["27815"]]
    net_obs = [(r["date"], r["net"]) for r in net]
    table = [
        _latest_row("net", "Liquidez líquida (WALCL − RRP − TGA)", "Net liquidity (WALCL − RRP − TGA)", "US$ bi", net_obs, "FRED", "W"),
        _latest_row("walcl", "Balanço do Fed (WALCL)", "Fed balance sheet (WALCL)", "US$ bi", [(d, v / 1000) for d, v in obs["WALCL"]], "FRED WALCL", "W"),
        _latest_row("rrp", "Reverse repo overnight (RRPONTSYD)", "Overnight reverse repo (RRPONTSYD)", "US$ bi", obs["RRPONTSYD"], "FRED RRPONTSYD", "D"),
        _latest_row("tga", "Conta do Tesouro no Fed (WTREGEN)", "Treasury General Account (WTREGEN)", "US$ bi", [(d, v / 1000) for d, v in obs["WTREGEN"]], "FRED WTREGEN", "W"),
        _latest_row("m2us", "M2 EUA (M2SL, dessaz.)", "US M2 (M2SL, SA)", "US$ bi", m2us, "FRED M2SL", "M"),
        _latest_row("m2br", "M2 Brasil (fim de período)", "Brazil M2 (end of period)", "R$ bi", m2br, "BCB SGS 27810", "M"),
        _latest_row("m4br", "M4 Brasil (fim de período)", "Brazil M4 (end of period)", "R$ bi", m4br, "BCB SGS 27815", "M"),
    ]
    return {"net": net, "rrp": obs["RRPONTSYD"],
            "m2us": m2us, "m2br": m2br, "m4br": m4br,
            "yoy": {"m2us": yoy(m2us, 12), "m2br": yoy(m2br, 12), "m4br": yoy(m4br, 12),
                    "net": yoy(net_obs, 52)},
            "table": table, "errors": errors, "ingested": ingested, "years": years,
            "note": {"pt": "Liquidez líquida = balanço do Fed (WALCL, quarta-feira) − conta do Tesouro (WTREGEN, quarta) − reverse "
                           "repo overnight (RRPONTSYD, último dia útil até a quarta), em US$ bi. M2 EUA dessazonalizado (FRED M2SL); "
                           "M2 e M4 Brasil = saldos de fim de período do BCB (SGS 27810 / 27815, 'Novo'). Variação 12m: mesmo mês do "
                           "ano anterior (52 semanas para a liquidez líquida).",
                     "en": "Net liquidity = Fed balance sheet (WALCL, Wednesday) − Treasury General Account (WTREGEN, Wednesday) − "
                           "overnight reverse repo (RRPONTSYD, last business day up to the Wednesday), US$ bn. US M2 seasonally "
                           "adjusted (FRED M2SL); Brazil M2 and M4 = BCB end-of-period balances (SGS 27810 / 27815, 'Novo'). 12m "
                           "change: same month a year earlier (52 weeks for net liquidity)."},
            "computed_at": now_iso()}


def h_global(q):
    y = q.get("years") or str(GLOBAL_YEARS)
    if not str(y).isdigit() or not 1 <= int(y) <= 30:
        raise ValueError("years entre 1 e 30")
    t0 = time.time()
    out = global_liquidity(int(y))
    return out | {"elapsed_s": round(time.time() - t0, 2)}


ROUTES_GET = [
    (r"^/api/liq/holdings$", h_holdings),
    (r"^/api/liq/market$", h_market),
    (r"^/api/liq/global$", h_global),
    (r"^/api/liq/stock/([A-Za-z0-9.\-^]+)$", h_stock),
]
