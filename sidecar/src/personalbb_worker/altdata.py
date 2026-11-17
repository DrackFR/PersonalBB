"""ALT: Brazilian alternative activity data — foreign trade by product (Comex Stat), electric load by subsystem (ONS),
retail fuel prices (ANP) and formal employment (CAGED via BCB SGS).

Comex: monthly FOB (US$) and net weight per product and flow, implied price (US$/t = FOB ÷ kg × 1000), 12-month sums
and year-on-year changes (same month a year earlier), year-to-date vs the same months a year earlier.
ONS: daily average load (MWmed) per subsystem and SIN (their sum), averaged by week (Monday–Sunday, complete weeks only)
or by month (complete months only); y/y against the same week 52 weeks earlier / the same month a year earlier.
ANP: weekly average retail price (R$/l, GNV R$/m³) of the stations surveyed, national or per state, with the change over
1, 4 and 52 weeks. CAGED: formal-job stock, the monthly balance (its change) and the 12-month sum of balances.
Each block carries its own provenance; fixtures mode serves synthetic data in the same shapes (FIXTURE).

Also /api/td/history and /api/td/curve: Tesouro Direto prices and rates since 2002 from Tesouro Transparente (keyless),
per title or as the whole offered curve on a past date — for BOND and CURVE history.
"""

from datetime import date, timedelta

from .sources import anp, caged, comexstat, ons, tesouro_transparente as tt

MAX_YEARS = 30


def _years(q, default: int, top: int = MAX_YEARS) -> int:
    try:
        y = int(q.get("years") or default)
    except ValueError:
        raise ValueError(f"years: inteiro de 1 a {top} / years: integer from 1 to {top}") from None
    if not 1 <= y <= top:
        raise ValueError(f"years: inteiro de 1 a {top} / years: integer from 1 to {top}")
    return y


def change(new: float | None, old: float | None) -> float | None:
    """Relative change (decimal), None when either side is missing or the base is not positive."""
    return new / old - 1 if new is not None and old is not None and old > 0 else None


def month_shift(month: str, k: int) -> str:
    y, m = int(month[:4]), int(month[5:7])
    i = y * 12 + m - 1 + k
    return f"{i // 12:04d}-{i % 12 + 1:02d}"


# ---------------------------------------------------------------- Comex Stat

def comex_view(months: dict[str, list[float]]) -> dict:
    keys = sorted(months)
    fob = [months[k][0] for k in keys]
    kg = [months[k][1] for k in keys]
    by = dict(zip(keys, range(len(keys))))

    def yoy(col: list[float]) -> list[float | None]:
        return [change(col[i], col[by[p]]) if (p := month_shift(k, -12)) in by else None for i, k in enumerate(keys)]

    def sum12(col: list[float]) -> list[float | None]:
        return [sum(col[by[month_shift(k, -j)]] for j in range(12)) if all(month_shift(k, -j) in by for j in range(12)) else None
                for k in keys]

    out = {"months": keys, "fob": fob, "kg": kg, "price": [f / w * 1000 if w > 0 else None for f, w in zip(fob, kg)],
           "fob_yoy": yoy(fob), "kg_yoy": yoy(kg), "fob_12m": sum12(fob), "kg_12m": sum12(kg), "latest": None}
    if keys:
        last = keys[-1]
        ytd = [k for k in keys if k[:4] == last[:4]]
        prior = [month_shift(k, -12) for k in ytd]
        ytd_fob = sum(months[k][0] for k in ytd)
        prior_fob = sum(months[k][0] for k in prior) if all(k in months for k in prior) else None
        i = len(keys) - 1
        out["latest"] = {"month": last, "fob": fob[i], "kg": kg[i], "price": out["price"][i], "fob_yoy": out["fob_yoy"][i],
                         "kg_yoy": out["kg_yoy"][i], "ytd_fob": ytd_fob, "ytd_yoy": change(ytd_fob, prior_fob),
                         "ytd_months": len(ytd), "fob_12m": out["fob_12m"][i]}
    return out


def h_comex(q):
    """Comex Stat monthly trade of one product.

    q: product= TOTAL|MINERIO|PETROLEO|SOJA|FARELO|MILHO|BOVINA|FRANGO|CAFE|ACUCAR|CELULOSE (default TOTAL);
    flow= export|import; years= 1–30 (default 5)"""
    product = (q.get("product") or "TOTAL").upper()
    flow = (q.get("flow") or "export").lower()
    got = comexstat.monthly(product, flow, _years(q, 5))
    return {"product": product, "flow": flow, "label": list(comexstat.PRODUCTS[product][:2]),
            "products": [{"id": k, "label": [pt, en]} for k, (pt, en, _, _) in comexstat.PRODUCTS.items()],
            **comex_view(got["months"]), "fixture": got["fixture"], "meta": got["meta"]}


# ---------------------------------------------------------------- ONS

def _mean(xs: list[float | None]) -> float | None:
    v = [x for x in xs if x is not None]
    return sum(v) / len(v) if v and len(v) == len(xs) else None


def bucket(dates: list[str], cols: dict[str, list], freq: str) -> tuple[list[str], dict[str, list]]:
    """Average daily values by complete week (key = Monday) or complete month (key = YYYY-MM)."""
    groups: dict[str, list[int]] = {}
    for i, d in enumerate(dates):
        day = date.fromisoformat(d)
        key = (day - timedelta(days=day.weekday())).isoformat() if freq == "W" else d[:7]
        groups.setdefault(key, []).append(i)
    keys = []
    for k, idx in groups.items():
        if freq == "W":
            full = len(idx) == 7
        else:
            first = date.fromisoformat(k + "-01")
            nxt = date(first.year + first.month // 12, first.month % 12 + 1, 1)
            full = len(idx) == (nxt - first).days
        if full:
            keys.append(k)
    return keys, {s: [_mean([col[i] for i in groups[k]]) for k in keys] for s, col in cols.items()}


def ons_view(t: dict, freq: str) -> dict:
    subs = [*ons.SUBSYSTEMS, ons.SIN]
    cols = {s: t[s] for s in subs}
    if freq == "D":
        keys, vals = t["dates"], cols
        lag = {k: (date.fromisoformat(k) - timedelta(days=364)).isoformat() for k in keys}  # same weekday a year back
    else:
        keys, vals = bucket(t["dates"], cols, freq)
        lag = {k: (date.fromisoformat(k) - timedelta(days=364)).isoformat() if freq == "W" else month_shift(k, -12) for k in keys}
    at = {k: i for i, k in enumerate(keys)}
    yoy = {s: [change(vals[s][i], vals[s][at[lag[k]]]) if lag[k] in at else None for i, k in enumerate(keys)] for s in subs}
    latest = {}
    for s in subs:
        i = next((j for j in range(len(keys) - 1, -1, -1) if vals[s][j] is not None), None)
        latest[s] = None if i is None else {"date": keys[i], "value": vals[s][i], "yoy": yoy[s][i]}
    return {"dates": keys, "series": vals, "yoy": yoy, "latest": latest}


def h_ons(q):
    """ONS electric load by subsystem and SIN. q: freq= D|W|M (default W); years= 1–25 (default 3)"""
    freq = (q.get("freq") or "W").upper()
    if freq not in ("D", "W", "M"):
        raise ValueError("freq: D | W | M")
    t = ons.load(_years(q, 3, 25))
    return {"freq": freq, "subsystems": [{"id": k, "label": list(v)} for k, v in ons.SUBSYSTEMS.items()]
            + [{"id": ons.SIN, "label": ["SIN (total)", "SIN (total)"]}],
            **ons_view(t, freq), "unit": "MWmed", "fixture": t["fixture"], "meta": t["meta"]}


# ---------------------------------------------------------------- ANP

def anp_view(cells: dict, uf: str) -> dict:
    weeks = sorted({w for weeks in cells.values() for w in weeks})
    at = {w: j for j, w in enumerate(weeks)}
    prices, counts, latest = {}, {}, {}
    for p in anp.PRODUCTS:
        col = cells.get(p, {})
        prices[p] = [round(col[w][uf][0] / col[w][uf][1], 4) if w in col and uf in col[w] and col[w][uf][1] else None
                     for w in weeks]
        counts[p] = [col[w][uf][1] if w in col and uf in col[w] else 0 for w in weeks]
        i = next((j for j in range(len(weeks) - 1, -1, -1) if prices[p][j] is not None), None)
        if i is None:
            latest[p] = None
            continue

        def back(n: int, i=i, p=p):
            w = (date.fromisoformat(weeks[i]) - timedelta(days=7 * n)).isoformat()
            return change(prices[p][i], prices[p][at[w]]) if w in at else None

        latest[p] = {"week": weeks[i], "price": prices[p][i], "n": counts[p][i], "chg_1w": back(1), "chg_4w": back(4), "chg_52w": back(52)}
    return {"weeks": weeks, "prices": {p: v for p, v in prices.items() if any(x is not None for x in v)},
            "counts": counts, "latest": {p: v for p, v in latest.items() if v}}


def h_anp(q):
    """ANP weekly retail fuel prices. q: uf= BR or a state (default BR); years= 1–20 (default 2)"""
    uf = (q.get("uf") or anp.BR).upper()
    if uf != anp.BR and uf not in anp.UFS:
        raise ValueError(f"uf: BR ou {' '.join(anp.UFS)} / uf: BR or {' '.join(anp.UFS)}")
    got = anp.weekly(_years(q, 2, 20))
    view = anp_view(got["cells"], uf)
    return {"uf": uf, "ufs": [anp.BR, *anp.UFS], "products": [{"id": k, "label": list(v)} for k, v in anp.PRODUCTS.items()
                                                               if k in view["prices"]],
            **view, "errors": got["errors"], "fixture": got["fixture"], "meta": got["meta"]}


# ---------------------------------------------------------------- CAGED

def caged_view(obs: list[tuple[str, float]]) -> dict:
    months = [d[:7] for d, _ in obs]
    stock = [v for _, v in obs]
    at = {m: i for i, m in enumerate(months)}
    net = [stock[i] - stock[at[p]] if (p := month_shift(m, -1)) in at else None for i, m in enumerate(months)]
    net12 = [sum(net[at[month_shift(m, -j)]] for j in range(12))
             if all(month_shift(m, -j) in at and net[at[month_shift(m, -j)]] is not None for j in range(12)) else None
             for m in months]
    yoy = [change(stock[i], stock[at[p]]) if (p := month_shift(m, -12)) in at else None for i, m in enumerate(months)]
    latest = None
    if months:
        i = len(months) - 1
        latest = {"month": months[i], "stock": stock[i], "net": net[i], "net_12m": net12[i], "yoy": yoy[i]}
    return {"months": months, "stock": stock, "net": net, "net_12m": net12, "yoy": yoy, "latest": latest}


def h_caged(q):
    """Formal employment (CAGED via BCB SGS 28763): stock, monthly balance, 12-month sum. q: years= 1–30 (default 5)"""
    got = caged.stock(_years(q, 5))
    if not got["obs"] and got.get("error"):
        raise LookupError(f"CAGED (SGS {caged.CODE}) indisponível: {got['error']} / CAGED (SGS {caged.CODE}) unavailable: {got['error']}")
    return {"label": list(caged.LABEL), "note": caged.NOTE, "code": caged.CODE, **caged_view(got["obs"]),
            "fixture": got["fixture"], "meta": got["meta"]}


# ---------------------------------------------------------------- Tesouro Direto history (Tesouro Transparente)

def _row(base: str, r: list) -> dict:
    return {"date": base, **dict(zip(tt.FIELDS, r))}


def td_history(titles: dict, slug: str | None, start: str | None, end: str | None) -> dict:
    """One title's daily rows in [start, end], or the catalogue of titles when no slug is given."""
    if not slug:
        cat = [{"symbol": k, "name": v["name"], "kind": v["kind"], "maturity": v["maturity"], "first": min(v["rows"]),
                "last": max(v["rows"]), "n": len(v["rows"])} for k, v in titles.items() if v["rows"]]
        return {"titles": sorted(cat, key=lambda x: (x["name"], x["maturity"]))}
    key = slug.strip().lower()
    if key not in titles:
        raise LookupError(f"título não encontrado no histórico do Tesouro Direto: {slug} / bond not found in the Tesouro Direto history: {slug}")
    t = titles[key]
    lo, hi = start or "0000", end or "9999"
    rows = [_row(d, t["rows"][d]) for d in sorted(t["rows"]) if lo <= d <= hi]
    return {"symbol": key, "name": t["name"], "kind": t["kind"], "maturity": t["maturity"], "points": rows}


def td_curve(titles: dict, day: str) -> dict:
    """Every title offered on the latest base date on or before `day` (the TD curve as it stood then)."""
    base = max((d for t in titles.values() for d in t["rows"] if d <= day), default=None)
    if base is None:
        raise LookupError(f"sem preços do Tesouro Direto até {day} / no Tesouro Direto prices up to {day}")
    rows = [{"symbol": k, "name": t["name"], "kind": t["kind"], "maturity": t["maturity"],
             "years": (date.fromisoformat(t["maturity"]) - date.fromisoformat(base)).days / 365.25, **_row(base, t["rows"][base])}
            for k, t in titles.items() if base in t["rows"] and t["maturity"] > base]
    return {"base_date": base, "titles": sorted(rows, key=lambda r: (r["kind"] or "", r["maturity"]))}


def _iso(q, k: str) -> str | None:
    v = q.get(k)
    if not v:
        return None
    try:
        return date.fromisoformat(v).isoformat()
    except ValueError:
        raise ValueError(f"{k}: data AAAA-MM-DD / {k}: date YYYY-MM-DD") from None


def h_td_history(q):
    """Tesouro Direto history since 2002 (Tesouro Transparente): one title, or the catalogue without title.

    q: title= slug (tesouro-prefixado-01012029); start=, end= AAAA-MM-DD"""
    got = tt.titles()
    return {**td_history(got["titles"], q.get("title"), _iso(q, "start"), _iso(q, "end")),
            "fixture": got["fixture"], "meta": got["meta"]}


def h_td_curve(q):
    """Every Tesouro Direto title offered on the latest base date on or before a day. q: date= AAAA-MM-DD (default today)"""
    got = tt.titles()
    return {**td_curve(got["titles"], _iso(q, "date") or date.today().isoformat()), "fixture": got["fixture"], "meta": got["meta"]}


ROUTES_GET = [
    (r"^/api/alt/comex$", h_comex),
    (r"^/api/alt/ons$", h_ons),
    (r"^/api/alt/anp$", h_anp),
    (r"^/api/alt/caged$", h_caged),
    (r"^/api/td/history$", h_td_history),
    (r"^/api/td/curve$", h_td_curve),
]
