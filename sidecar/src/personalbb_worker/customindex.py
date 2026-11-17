"""CIX: custom basket indices — members (any security ids), a weighting method, a rebalancing calendar, a base date
and value, costs; the level series is computed with the BTST engine (backtest.simulate) and compared with a
benchmark and the CDI; every statistic comes from perfstats.

Weighting at each rebalance (information up to the session BEFORE the rebalance day, trade at that day's close):
  EQUAL    1/n of the members priced on the day.
  PRICE    ∝ the previous close (Dow style; closes in BRL when fx=BRL).
  CAP      ∝ market cap. capsrc TODAY: today's brapi market cap ÷ today's close = a constant share count × the close
           of each day (B3 stocks only; share issuance/buybacks in the past ignored). capsrc PIT: CVM point-in-time
           outstanding shares × closes (pitshares; B3 stocks only, downloads CVM files the first time). Members without
           a market cap get the mean of the others (flagged).
  CAPPED   CAP, then capped at `max` per member, the excess spread pro rata over the others (modified cap weight).
  INVVOL   ∝ 1 / σ of the daily total returns over `lookback` (members without 80% of the window: median σ).
  RP       equal risk contribution over `lookback` (optimiser.risk_parity, via backtest.optimised_weights).
  MINVAR   minimum variance, long-only, cap `max` (optimiser.min_variance).
  MOM      factor score: momentum 12-1 (total return from 12 months to 1 month back); the `top` best, weights ∝ rank.
  LOWVOL   factor score: lowest σ over `lookback`; the `top` lowest, weights ∝ rank.
  FIXED    typed weights (renormalised over the members priced on the day).
  `max` < 100% caps every method's weights the same way (MINVAR inside the optimiser).
  RP/MINVAR without an answer at a rebalance (short or flat window, solver not converging — ArithmeticError) use equal
  weight of that rebalance's eligible members, BTST's fallback; each such rebalance adds a note "<day>: <reason>".
Level: basis TR (default: total return, proceeds reinvested — quantdata series) or PR (price return: plain closes);
USD members converted at PTAX when fx=BRL. Base value (default 1000) on the base date — the first rebalance on or after
`start`; the initial purchase is not charged (an index starts at its base), every later rebalance pays `cost` bps on
the traded notional. A member enters once it has a price; weights are renormalised over the priced members.
Contribution of a member = Σ over rebalance periods of (index level at the period start ÷ base) × weight × the
member's return over the period: the contributions add up to the index return plus the costs paid.
Biases: survivorship and hindsight in the choice of members; no taxes; costs are a flat bps.
Saved definitions live in the state database (namedcases, table cix_def); a saved index is a price series:
NAME.CIX through markets/prices (prices(), security(), record()) and CIX:NAME through SERIES (sources/cix.py).
"""

import math
from bisect import bisect_left, bisect_right
from datetime import date, timedelta

from . import backtest, perfstats
from .backtest import LOOKBACK, REBAL, on_calendar, schedule
from .namedcases import NamedCases

SCHEMA = 1
METHODS = [  # id, pt, en
    ("EQUAL", "Pesos iguais", "Equal weight"),
    ("PRICE", "Ponderado por preço", "Price weighted"),
    ("CAP", "Valor de mercado", "Market cap"),
    ("CAPPED", "Valor de mercado com teto", "Capped market cap"),
    ("INVVOL", "Inverso da volatilidade", "Inverse volatility"),
    ("RP", "Paridade de risco", "Risk parity"),
    ("MINVAR", "Mínima variância", "Minimum variance"),
    ("MOM", "Fator momento (12-1)", "Momentum factor (12-1)"),
    ("LOWVOL", "Fator baixa volatilidade", "Low-volatility factor"),
    ("FIXED", "Pesos fixos", "Fixed weights"),
]
METHOD_IDS = [m[0] for m in METHODS]
PERIODS = {"1Y": 1, "3Y": 3, "5Y": 5, "10Y": 10, "15Y": 15, "MAX": 40}
MAX_MEMBERS = 60
MAX_OPT = 30
NAME_RX = r"^[A-Z0-9][A-Z0-9_-]{0,23}$"
LEVEL_TTL = 6 * 3600
SOURCE = "PersonalBB CIX"

cases = NamedCases("cix_def", SCHEMA, NAME_RX, "A–Z, 0–9, _ e -, até 24 caracteres", upper=True)


# ---------------------------------------------------------------- definition

def _ids(raw) -> list[str]:
    if isinstance(raw, list):
        toks = [str(x) for x in raw]
    else:
        toks = str(raw or "").replace(";", ",").replace(" ", ",").split(",")
    out = []
    for x in toks:
        x = x.strip().upper()
        if x and x not in out:
            out.append(x)
    return out


def parse_def(body: dict) -> dict:
    """Validated definition: {name?, members, method, weights, rebal, start|period, base, cost, lookback, max, top,
    basis, bench, fx, capsrc}."""
    method = str(body.get("method") or "EQUAL").upper()
    if method not in METHOD_IDS:
        raise ValueError(f"method ∈ {METHOD_IDS}")
    weights: dict[str, float] = {}
    if method == "FIXED":
        w = body.get("weights")
        if isinstance(w, dict):
            w = ",".join(f"{k}:{v}" for k, v in w.items())
        weights = backtest.parse_weights(w)
        if not weights:
            raise ValueError("FIXED: informe weights=TICKER:peso,… / FIXED: provide weights=TICKER:weight,…")
    members = _ids(body.get("members")) or list(weights)
    for t in weights:
        if t not in members:
            members.append(t)
    if not members:
        raise ValueError("informe os membros do índice / provide the index members")
    if len(members) > MAX_MEMBERS:
        raise ValueError(f"no máximo {MAX_MEMBERS} membros / at most {MAX_MEMBERS} members")
    if method in ("RP", "MINVAR") and len(members) > MAX_OPT:
        raise ValueError(f"no máximo {MAX_OPT} membros para {method} / at most {MAX_OPT} members for {method}")
    for t in members:
        if t.endswith(".CIX") or t.startswith("CIX:"):
            raise ValueError("um CIX não pode conter outro CIX / a CIX cannot contain another CIX")
    rebal = str(body.get("rebal") or "Q").upper()
    if rebal not in REBAL:
        raise ValueError("rebal ∈ M, Q, A")
    period = str(body.get("period") or "5Y").upper()
    if period not in PERIODS:
        raise ValueError(f"period ∈ {list(PERIODS)}")
    start = str(body.get("start") or "").strip()[:10]
    if start:
        try:
            date.fromisoformat(start)
        except ValueError:
            raise ValueError("start deve ser AAAA-MM-DD / start must be YYYY-MM-DD")
    lb = str(body.get("lookback") or "1Y").upper()
    if lb not in LOOKBACK:
        raise ValueError(f"lookback ∈ {list(LOOKBACK)}")
    basis = str(body.get("basis") or "TR").upper()
    if basis not in ("TR", "PR"):
        raise ValueError("basis ∈ TR, PR")
    fx = str(body.get("fx") or "BRL").upper()
    if fx not in ("BRL", "LOCAL"):
        raise ValueError("fx ∈ BRL, LOCAL")
    capsrc = str(body.get("capsrc") or "TODAY").upper()
    if capsrc not in ("TODAY", "PIT"):
        raise ValueError("capsrc ∈ TODAY, PIT")

    def num(key, default, lo, hi, label):
        raw = body.get(key)
        if raw in (None, ""):
            return default
        try:
            x = float(str(raw).replace(",", ".").replace("%", ""))
        except ValueError:
            raise ValueError(f"{label}: número inválido / {label}: invalid number")
        if not lo <= x <= hi:
            raise ValueError(f"{label} entre {lo} e {hi} / {label} must be between {lo} and {hi}")
        return x
    max_default = 20.0 if method == "CAPPED" else 100.0
    out = {"members": members, "method": method, "weights": weights, "rebal": rebal, "period": period, "start": start or None,
           "base": num("base", 1000.0, 1e-6, 1e9, "valor-base"), "cost": num("cost", 5.0, 0, 500, "custo (bps)"),
           "lookback": lb, "max": num("max", max_default, 1, 100, "peso máximo (%)") / 100,
           "top": int(num("top", 0, 0, MAX_MEMBERS, "top N")), "basis": basis,
           "bench": str(body.get("bench") or "^BVSP").strip().upper() or "^BVSP", "fx": fx, "capsrc": capsrc}
    if body.get("name"):
        out["name"] = cases.name(body["name"])
    if body.get("note"):
        out["note"] = str(body["note"])[:300]
    return out


def start_of(d: dict, today: date | None = None) -> str:
    if d.get("start"):
        return d["start"]
    today = today or date.today()
    return (today - timedelta(days=round(365.25 * PERIODS[d["period"]]))).isoformat()


# ---------------------------------------------------------------- weights

def cap_weights(w: dict[str, float], cap: float) -> dict[str, float]:
    """Cap every weight at `cap`, spreading the excess pro rata over the uncapped ones (iterated until none exceeds).
    Infeasible caps (n × cap < 1) give equal weights."""
    s = sum(w.values())
    if not w or s <= 0:
        return {}
    w = {k: v / s for k, v in w.items()}
    if cap >= 1:
        return w
    n = len(w)
    if n * cap < 1 - 1e-12:
        return {k: 1 / n for k in w}
    fixed: set[str] = set()
    for _ in range(n):
        over = [k for k, v in w.items() if k not in fixed and v > cap + 1e-12]
        if not over:
            break
        fixed.update(over)
        free = [k for k in w if k not in fixed]
        rest = 1 - cap * len(fixed)
        sf = sum(w[k] for k in free)
        w = {k: cap if k in fixed else (w[k] / sf * rest if sf > 0 else rest / len(free)) for k in w}
    return w


def rank_weights(scores: dict[str, float], top: int) -> dict[str, float]:
    """The `top` highest scores (all when top is 0), weights ∝ rank (best = n, worst = 1)."""
    order = sorted(scores, key=lambda k: (-scores[k], k))
    if top:
        order = order[:top]
    n = len(order)
    tot = n * (n + 1) / 2
    return {k: (n - r) / tot for r, k in enumerate(order)} if n else {}


def _window_rets(s: dict, day: str, lookback_days: int) -> list[float]:
    since = (date.fromisoformat(day) - timedelta(days=lookback_days)).isoformat()
    a, b = bisect_left(s["dates"], since), bisect_left(s["dates"], day)
    tr = s["tr"][a:b]
    return [y / x - 1 for x, y in zip(tr, tr[1:]) if x]


def _vol(s: dict, day: str, lookback_days: int) -> float | None:
    r = _window_rets(s, day, lookback_days)
    need = int(0.8 * lookback_days * 252 / 365)
    if len(r) < max(need, 20):
        return None
    m = sum(r) / len(r)
    v = math.sqrt(sum((x - m) ** 2 for x in r) / (len(r) - 1))
    return v if v > 0 else None


def _momentum(s: dict, day: str) -> float | None:
    d0 = date.fromisoformat(day)
    ds = s["dates"]
    a = bisect_right(ds, (d0 - timedelta(days=365)).isoformat()) - 1
    b = bisect_right(ds, (d0 - timedelta(days=30)).isoformat()) - 1
    if a < 0 or b <= a or not s["tr"][a] or ds[0] > (d0 - timedelta(days=365)).isoformat():
        return None
    return s["tr"][b] / s["tr"][a] - 1


def weights_at(d: dict, data: dict[str, dict], priced: list[str], i: int, cal: list[str], close: dict[str, list],
               cap_of=None) -> tuple[dict[str, float], list[str]]:
    """Target weights at calendar index i (signal on cal[i - 1]); returns (weights, notes)."""
    m, prev, day = d["method"], cal[i - 1], cal[i]
    lb = LOOKBACK[d["lookback"]]
    notes: list[str] = []
    if not priced:
        return {}, notes
    if m == "EQUAL":
        w = {t: 1.0 for t in priced}
    elif m == "FIXED":
        w = {t: d["weights"].get(t, 0.0) for t in priced if d["weights"].get(t, 0.0) > 0}
    elif m == "PRICE":
        w = {t: close[t][i - 1] for t in priced if close[t][i - 1]}
    elif m in ("CAP", "CAPPED"):
        caps = {t: (cap_of(t, prev) if cap_of else None) for t in priced}
        known = [v for v in caps.values() if v and v > 0]
        if not known:
            notes.append(f"{day}: nenhum valor de mercado — pesos iguais")
            w = {t: 1.0 for t in priced}
        else:
            mean = sum(known) / len(known)
            miss = [t for t, v in caps.items() if not v or v <= 0]
            if miss:
                notes.append(f"{day}: sem valor de mercado (média dos demais): {', '.join(miss)}")
            w = {t: (v if v and v > 0 else mean) for t, v in caps.items()}
    elif m in ("INVVOL", "LOWVOL"):
        vols = {t: _vol(data[t], day, lb) for t in priced}
        known = sorted(v for v in vols.values() if v)
        if not known:
            notes.append(f"{day}: sem histórico para volatilidade — pesos iguais")
            w = {t: 1.0 for t in priced}
        elif m == "INVVOL":
            med = known[len(known) // 2]
            miss = [t for t, v in vols.items() if not v]
            if miss:
                notes.append(f"{day}: histórico curto (σ mediana): {', '.join(miss)}")
            w = {t: 1 / (v or med) for t, v in vols.items()}
        else:
            w = rank_weights({t: -v for t, v in vols.items() if v}, d["top"])
    elif m == "MOM":
        sc = {t: _momentum(data[t], day) for t in priced}
        sc = {t: v for t, v in sc.items() if v is not None}
        if not sc:
            notes.append(f"{day}: nenhum membro com 12 meses de histórico — pesos iguais")
            w = {t: 1.0 for t in priced}
        else:
            w = rank_weights(sc, d["top"])
    else:  # RP, MINVAR
        w, why = backtest.optimised_weights(m, data, priced, day, lb, {}, max(d["max"], 1 / len(priced)), 0.0, "SAMPLE")
        if why:
            notes.append(f"{day}: {why}")
        if not w:
            w = {t: 1.0 for t in priced}
    cap = d["max"] if m != "MINVAR" else 1.0
    return cap_weights(w, cap), notes


# ---------------------------------------------------------------- the index (pure: data passed in)

def compute(d: dict, data: dict[str, dict], cdi_rates: dict[str, float] | None = None,
            bench: dict | None = None, cap_of=None, today: date | None = None) -> dict:
    """d: parse_def output. data: {id: {dates, tr, close, name?}}. cdi_rates: {day: daily rate}. bench: {id, label,
    dates, values} (or None). cap_of(id, day) -> market cap. Returns the full result body."""
    from .quantdata import cdi_index
    members = [t for t in d["members"] if t in data]
    if not members:
        raise LookupError("nenhum membro com histórico de preços / no member with price history")
    cal = sorted({x for t in members for x in data[t]["dates"]})
    start = start_of(d, today)
    i0 = max(1, bisect_left(cal, start))
    if i0 >= len(cal) - 5:
        raise LookupError("histórico curto demais a partir da data-base / history too short from the base date")
    key = "tr" if d["basis"] == "TR" else "close"
    px = {t: on_calendar(cal, data[t]["dates"], data[t][key]) for t in members}
    close = {t: on_calendar(cal, data[t]["dates"], data[t]["close"]) for t in members}
    sched = schedule(cal, i0, d["rebal"])
    targets: dict[int, dict[str, float]] = {}
    notes: list[str] = []
    for i in sched:
        priced = [t for t in members if px[t][i] is not None and px[t][i - 1] is not None]
        w, nn = weights_at(d, data, priced, i, cal, close, cap_of)
        notes += nn
        targets[i] = w
    while sched and not targets[sched[0]]:
        targets.pop(sched.pop(0))
    if not sched:
        raise LookupError("nenhum rebalanceamento com membros precificados no período / no rebalance with priced members in the period")
    sim = backtest.simulate(cal, px, targets, d["cost"], d["base"])
    dates, raw = sim["dates"], sim["values"]
    k = d["base"] / raw[0]
    levels = [v * k for v in raw]
    log = sim["log"]
    first = log[0]["index"]

    # benchmark and CDI on the index dates
    cdi = cdi_index(dates, cdi_rates) if cdi_rates else None
    b_levels, b_label, b_err = None, None, None
    if bench and bench.get("id") == "CDI":
        b_levels, b_label = ([x * d["base"] for x in cdi] if cdi else None), "CDI"
    elif bench and bench.get("dates"):
        braw = on_calendar(dates, bench["dates"], bench["values"])
        b0 = braw[0]
        if b0:
            b_levels = [(v or b0) / b0 * d["base"] for v in braw]
            b_label = bench.get("label") or bench.get("id")
        else:
            b_err = f"{bench.get('id')}: sem histórico na data-base"
    elif bench and bench.get("error"):
        b_err = bench["error"]
    stats = perfstats.summary(dates, levels, rf_index=cdi, bench=b_levels)
    bstats = perfstats.summary(dates, b_levels, rf_index=cdi) if b_levels else None
    cstats = perfstats.summary(dates, cdi) if cdi else None

    # weights over time, contribution, turnover
    reb_ix = [r["index"] for r in log] + [len(cal) - 1]
    contrib: dict[str, float] = {t: 0.0 for t in members}
    hist = []
    for n, r in enumerate(log):
        a, b = reb_ix[n], reb_ix[n + 1]
        lvl = levels[a - first] / d["base"]
        for t, w in r["weights"].items():
            if px[t][a] and px[t][b]:
                contrib[t] += lvl * w * (px[t][b] / px[t][a] - 1)
        hist.append({"date": r["date"], "weights": r["weights"], "turnover": r["turnover"] if n else None, "n": r["n"],
                     "cost": r["cost"] * k / d["base"] if n else 0.0})
    last_w = log[-1]["weights"]
    drift = {t: w * (px[t][-1] / px[t][log[-1]["index"]]) for t, w in last_w.items() if px[t][log[-1]["index"]]}
    sd = sum(drift.values())
    final = {t: v / sd for t, v in drift.items()} if sd else {}
    years = max((date.fromisoformat(dates[-1]) - date.fromisoformat(dates[0])).days / 365.25, 1e-9)
    turn = sum(r["turnover"] for r in log[1:])
    costs = sum(r["cost"] for r in log[1:]) * k / d["base"]
    avg_w: dict[str, float] = {}
    for r in log:
        for t, w in r["weights"].items():
            avg_w[t] = avg_w.get(t, 0.0) + w / len(log)
    rows = []
    for t in members:
        a = next((x for x in px[t][first:] if x), None)
        ret = px[t][-1] / a - 1 if a and px[t][-1] else None
        rows.append({"id": t, "name": data[t].get("name"), "first_date": data[t]["dates"][0], "avg_weight": avg_w.get(t, 0.0),
                     "last_target": last_w.get(t), "final_weight": final.get(t), "return": ret, "contribution": contrib[t],
                     "currency": data[t].get("currency")})
    rows.sort(key=lambda r: -(r["final_weight"] or 0))
    late = [t for t in members if data[t]["dates"][0] > dates[0]]
    if late:
        notes.append(f"entraram depois da data-base (sem preço antes): {', '.join(late)}")
    if len(notes) > 40:
        notes = notes[:40] + [f"… e mais {len(notes) - 40} avisos"]
    return {
        "definition": d, "dates": dates, "levels": levels, "bench": b_levels, "bench_label": b_label,
        "cdi": [x * d["base"] for x in cdi] if cdi else None, "base_date": dates[0],
        "stats": stats, "bench_stats": bstats, "cdi_stats": cstats,
        "drawdowns": perfstats.drawdowns(dates, levels, top=5),
        "monthly": perfstats.monthly(dates, levels),
        "bench_monthly": perfstats.monthly(dates, b_levels) if b_levels else None,
        "rolling": perfstats.rolling(dates, levels, window=126, bench=b_levels),
        "members": rows, "weights_history": hist, "final_weights": final,
        "turnover": {"annual": turn / years, "total": turn, "rebalances": len(log), "costs": costs, "cost_drag": costs / years},
        "notes": notes + ([b_err] if b_err else []),
    }


# ---------------------------------------------------------------- loading (network)

def _cap_today(data: dict[str, dict]):
    from . import movers
    try:
        rows = {r["ticker"]: r for r in movers.universe("stock") if r.get("ticker")}
    except Exception:
        rows = {}
    shares = {}
    for t in data:
        r = rows.get(t)
        if r and r.get("market_cap") and r.get("close"):
            shares[t] = r["market_cap"] / r["close"]

    def cap_of(t: str, day: str):
        if t not in shares:
            return None
        s = data[t]
        j = bisect_right(s["dates"], day) - 1
        return shares[t] * s["close"][j] if j >= 0 else None
    return cap_of


def _cap_pit(data: dict[str, dict], start: str):
    from . import pitshares
    from .factors import _events
    notes = pitshares.ensure(pitshares.years_for(start), fundamentals=False)
    book = pitshares.pit()
    b3 = [t for t in data if book.cd_of(t)]
    events = _events(b3)

    def cap_of(t: str, day: str):
        cd = book.cd_of(t)
        if not cd:
            return None

        def price_of(x):
            s = data.get(x)
            if not s:
                return None
            j = bisect_right(s["dates"], day) - 1
            return (s["close"][j], events.get(x), False) if j >= 0 else None
        mc = book.market_cap(cd, day, day, price_of)
        return mc["value"] if mc else None
    return cap_of, notes


def load_bench(bench_id: str, fx: str, since: str) -> dict:
    from . import quantdata
    if bench_id == "CDI":
        return {"id": "CDI"}
    try:
        b = quantdata.series(bench_id)
        if b["currency"] == "USD" and fx == "BRL":
            b = quantdata.to_brl(b, quantdata.ptax(date.today().year - int(since[:4]) + 1))
        from . import stats_api
        try:
            label = stats_api.label(bench_id)
        except Exception:
            label = b.get("name") or bench_id
        return {"id": bench_id, "label": label, "dates": b["dates"], "values": b["tr"]}
    except Exception as e:
        return {"id": bench_id, "error": f"{bench_id}: {e}"}


def run(d: dict) -> dict:
    from . import quantdata
    data, errors, notes = quantdata.load(d["members"], d["fx"])
    if not data:
        raise LookupError("nenhum membro com histórico: " + "; ".join(f"{k}: {v}" for k, v in errors.items()))
    start = start_of(d)
    cap_of = None
    if d["method"] in ("CAP", "CAPPED"):
        if d["capsrc"] == "PIT":
            cap_of, cn = _cap_pit(data, start)
            notes += cn
        else:
            cap_of = _cap_today(data)
            notes.append("valor de mercado: ações de hoje (brapi) × fechamento de cada dia — emissões e recompras "
                         "passadas ignoradas; use capsrc=PIT para as ações em circulação da CVM na data")
    since = (date.fromisoformat(start) - timedelta(days=LOOKBACK[d["lookback"]] + 400)).isoformat()
    try:
        cdi = quantdata.cdi_rates(since)
    except Exception as e:
        cdi, notes = None, notes + [f"CDI indisponível: {e}"]
    out = compute(d, data, cdi, load_bench(d["bench"], d["fx"], start), cap_of)
    out["errors"] = errors
    out["notes"] = notes + out["notes"]
    out["methods"] = [{"id": m, "pt": pt, "en": en} for m, pt, en in METHODS]
    out["biases"] = [
        "Viés de sobrevivência e retrospectiva: os membros são escolhidos hoje; empresas que saíram da bolsa não aparecem.",
        "Sem impostos; custos = bps fixos sobre o valor negociado em cada rebalanceamento (a compra inicial não é cobrada).",
        "Sinais (preço, valor de mercado, volatilidade, momento) com dados até o pregão anterior; negociação no "
        "fechamento do dia do rebalanceamento.",
    ]
    return out


# ---------------------------------------------------------------- saved indices as price series

def levels(name: str) -> dict:
    """{name, version, dates, levels, label, ingested_at, stale} of a saved index (computed, cached LEVEL_TTL s)."""
    from . import kvcache
    c = cases.get(name)
    d = parse_def({**c["payload"], "name": c["name"]})

    def fetch():
        r = run(d)
        return {"dates": r["dates"], "levels": r["levels"], "base_date": r["base_date"]}
    got, ingested, stale = kvcache.cached(f"cix:levels:{c['name']}:{c['version']}", LEVEL_TTL, fetch)
    return {"name": c["name"], "version": c["version"], "label": f"{c['name']} (CIX {d['method']})", **got,
            "ingested_at": ingested, "stale": stale}


def security(name: str) -> dict:
    n = cases.name(name)
    return {"id": f"CIX:{n}", "ticker": f"{n}.CIX", "name": f"{n} (índice customizado)", "name_en": f"{n} (custom index)",
            "class": "INDEX", "currency": "BRL", "market": "CIX", "mic": "—", "days_per_year": 252, "unit": "pts",
            "base100": False, "source": SOURCE}


def prices(name: str, years: int | None = None) -> dict:
    """markets.prices / app.h_prices shape for NAME.CIX: one bar per day, open = high = low = close = the level."""
    lv = levels(name)
    start = (date.today() - timedelta(days=int(365.25 * years))).isoformat() if years else ""
    bars = [{"date": d_, "open": v, "high": v, "low": v, "close": v, "adj_close": v, "volume": None, "source": SOURCE,
             "ingested_at": lv["ingested_at"]} for d_, v in zip(lv["dates"], lv["levels"]) if d_ >= start]
    return {"security": security(name), "bars": bars, "sources": [SOURCE], "dividends": [], "errors": [],
            "ingested_at": lv["ingested_at"], "notes": [f"índice customizado salvo no CIX (versão {lv['version']})"]}


def record(name: str) -> dict:
    """totalreturn.record shape for NAME.CIX (the level already is the index's return basis)."""
    lv = levels(name)
    return {"dates": lv["dates"], "closes": lv["levels"], "divs": {}, "splits": {}, "sources": [SOURCE], "notes": [],
            "name": lv["label"], "kind": "index", "per_year": 252, "currency": "BRL",
            "basis": "índice customizado (CIX) como calculado"}


# ---------------------------------------------------------------- HTTP handlers

def h_run(body):
    """CIX compute an index from a definition (JSON body).

    q: members= ids; method= EQUAL|PRICE|CAP|CAPPED|INVVOL|RP|MINVAR|MOM|LOWVOL|FIXED; weights= TICKER:peso (FIXED);
    rebal= M|Q|A; start= AAAA-MM-DD or period= 1Y|3Y|5Y|10Y|15Y|MAX; base= value; cost= bps; lookback= 6M|1Y|2Y|3Y;
    max= % cap; top= N (MOM/LOWVOL); basis= TR|PR; bench= id or CDI; fx= BRL|LOCAL; capsrc= TODAY|PIT"""
    return run(parse_def(body or {}))


def h_calc(q, name):
    """CIX compute a saved index.

    q: version= (default the latest); period= or start= override the saved base date"""
    c = cases.get(name, q.get("version"))
    payload = dict(c["payload"])
    for k in ("period", "start", "bench"):
        if q.get(k):
            payload[k] = q[k]
            if k == "period":
                payload["start"] = None
    out = run(parse_def({**payload, "name": c["name"]}))
    out["saved"] = {"name": c["name"], "version": c["version"], "created_at": c["created_at"]}
    return out


def h_levels(q, name):
    """CIX level series of a saved index (cached 6 h): {dates, levels}."""
    return levels(name)


def h_saved(q):
    """CIX saved indices: the list, or one definition.

    q: name= (latest version or version=; versions=1 for its history)"""
    if q.get("name"):
        if q.get("versions"):
            return {"name": cases.name(q["name"]), "versions": cases.versions(q["name"])}
        return {"index": cases.get(q["name"], q.get("version"))}
    return {"indices": [{k: r[k] for k in ("name", "version", "versions", "summary", "note", "created_at")} | {"definition": r["payload"]}
                        for r in cases.list()],
            "methods": [{"id": m, "pt": pt, "en": en} for m, pt, en in METHODS]}


def _summary(raw) -> dict | None:
    if not isinstance(raw, dict):
        return None
    return {k: (float(v) if isinstance(v, (int, float)) and math.isfinite(v) else None)
            for k, v in list(raw.items())[:20] if isinstance(k, str) and len(k) <= 40}


def h_save(body):
    """CIX save a definition under a name: {name, definition, summary?, base_version?, note?} (new version each time)."""
    body = body or {}
    raw = body.get("definition")
    if not isinstance(raw, dict):
        raise ValueError("definition deve ser um objeto / definition must be an object")
    d = parse_def({**raw, "name": body.get("name")})
    payload = {k: v for k, v in d.items() if k != "name"}
    return cases.save(d["name"], payload, _summary(body.get("summary")), body.get("base_version"), body.get("note"))


def h_delete(body):
    """CIX delete a saved index (every version): {name}."""
    return cases.delete((body or {}).get("name"))


ROUTES_GET = [
    (r"^/api/cix/saved$", h_saved),
    (r"^/api/cix/calc/([A-Za-z0-9_\-]+)$", h_calc),
    (r"^/api/cix/levels/([A-Za-z0-9_\-]+)$", h_levels),
]
ROUTES_POST = [
    (r"^/api/cix/run$", h_run),
    (r"^/api/cix/save$", h_save),
    (r"^/api/cix/delete$", h_delete),
]
