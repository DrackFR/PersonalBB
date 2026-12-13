"""Sovereign CDS monitor and sovereign default risk (docs/sovrisk.md).

GET /api/sovcds?days=10                  WCDM (E = emerging): 5-year spread of each sovereign implied by the trades
        reported on the DTCC public tape, its change over the window, volume, implied default probability, with
        Damodaran's CDS snapshot and the agencies' rating beside it
GET /api/sovcds/history?country=BR&days=60     the daily implied 5-year spread of one sovereign and its trades
GET /api/sovrisk?set=all|dm|em           SRSK / CSDR: CDS, bond spread over the US, rating, rating-based default
        spread, debt, fiscal balance, current account, inflation, implied default probabilities and a ranking score

Method (computed here, not a dealer quote):
* The tape carries the upfront amount of each trade, not who paid it. The par spread s solves
  upfront = (s − coupon) × risky annuity(s), flat hazard s / (1 − R), quarterly, discounted at DISCOUNT; R = 25 % for
  emerging and 40 % for developed sovereigns. Both signs are solved and the one closer to the prior (Damodaran's CDS,
  else the rating's default spread, else the 10-year spread over the US) is kept: a wrong prior picks the wrong side,
  and the row says which prior was used.
* The median trade of the 4–6 year bucket is the day's 5-year spread; a day without trades has no value.
* Implied cumulative default probability = 1 − exp(−s / (1 − R) × years). Risk neutral, not a forecast.
* Score: mean cross-sectional rank of CDS (or bond) spread, rating, debt, fiscal balance, current account and
  inflation; 0 = safest of the list, 100 = riskiest.
Fixtures mode: synthetic, labelled FIXTURE.
"""
from __future__ import annotations

import math
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

from . import config, countrypanel, countryref, eqrp, fixtures, worldmkts
from .net import SourceError, now_iso
from .sources import sdr_sovcds as sdr

DISCOUNT = 0.045
TENOR5 = (4.0, 6.0)
# names of the CDS sovereigns that have no yield or index screen
CDS_NAMES = {"EC": ("Equador", "Ecuador"), "BH": ("Bahrein", "Bahrain"), "DO": ("Rep. Dominicana", "Dominican Republic"),
             "PA": ("Panamá", "Panama"), "UY": ("Uruguai", "Uruguay"), "CR": ("Costa Rica", "Costa Rica"),
             "OM": ("Omã", "Oman"), "UA": ("Ucrânia", "Ukraine"), "KZ": ("Cazaquistão", "Kazakhstan"),
             "RS": ("Sérvia", "Serbia"), "BG": ("Bulgária", "Bulgaria"), "VE": ("Venezuela", "Venezuela"),
             "SK": ("Eslováquia", "Slovakia"), "SI": ("Eslovênia", "Slovenia"), "HR": ("Croácia", "Croatia"),
             "LV": ("Letônia", "Latvia"), "LT": ("Lituânia", "Lithuania"), "EE": ("Estônia", "Estonia")}


def recovery(em: bool) -> float:
    return 0.25 if em else 0.40


def annuity(spread: float, years: float, rec: float, rate: float = DISCOUNT) -> float:
    """Risky annuity (per 1 of running spread) under a flat hazard rate; `spread` as a fraction."""
    hazard = max(spread, 0.0) / (1 - rec)
    n = max(1, int(round(years * 4)))
    dt = years / n
    return sum(dt * math.exp(-(rate + hazard) * dt * (i + 1)) for i in range(n))


def _solve(target: float, coupon: float, years: float, rec: float) -> float | None:
    """The spread s ≥ 0 with (s − coupon) · annuity(s) = target, or None when there is none."""
    f = lambda s: (s - coupon) * annuity(s, years, rec) - target
    lo, hi = 0.0, 0.5
    while f(hi) < 0 and hi < 8:
        hi *= 2
    if f(lo) > 0 or f(hi) < 0:
        return None
    for _ in range(60):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if f(mid) < 0 else (lo, mid)
    return (lo + hi) / 2


def candidates(upfront: float, coupon: float, years: float, rec: float) -> list[float]:
    """Par spreads in basis points consistent with an upfront of unknown direction."""
    got = [_solve(sign * abs(upfront), coupon, years, rec) for sign in (1, -1)]
    return sorted({round(s * 10000, 1) for s in got if s is not None})


def implied_spread(t: dict, rec: float, prior: float | None) -> float | None:
    """Basis points of one trade: the reported spread, else price, else the upfront solved against the prior."""
    coupon = t.get("coupon") or 0.01
    if t.get("spread_bp") is not None and 0 < t["spread_bp"] < 50000 and not t.get("index"):
        # a reported "spread" equal to the coupon is the running rate, not the market level
        if abs(t["spread_bp"] - coupon * 10000) > 0.5:
            return round(t["spread_bp"], 1)
    price = t.get("price")
    if price is not None and 20 < price < 200:
        s = _solve((100 - price) / 100, coupon, t["years"], rec)
        return None if s is None else round(s * 10000, 1)
    if t.get("upfront") is None or abs(t["upfront"]) > 0.8:
        return None
    got = candidates(t["upfront"], coupon, t["years"], rec)
    if not got:
        return None
    if len(got) == 1:
        return got[0]
    return None if prior is None else min(got, key=lambda s: abs(s - prior))


def default_probability(spread_bp: float | None, years: float, rec: float) -> float | None:
    if spread_bp is None or spread_bp < 0:
        return None
    return round((1 - math.exp(-spread_bp / 10000 / (1 - rec) * years)) * 100, 2)


def median(values: list[float]) -> float | None:
    v = sorted(values)
    n = len(v)
    return None if not n else v[n // 2] if n % 2 else (v[n // 2 - 1] + v[n // 2]) / 2


def daily_spreads(trades: list[dict], rec: float, prior: float | None) -> list[dict]:
    """[{day, spread_bp, trades, notional}] of the 5-year bucket, one row per day with a solvable trade."""
    days: dict[str, list] = {}
    for t in trades:
        if t["seniority"] != "senior" or not TENOR5[0] <= t["years"] <= TENOR5[1]:
            continue
        s = implied_spread(t, rec, prior)
        if s is not None:
            days.setdefault(t["day"], []).append((s, t["notional"]))
    return [{"day": d, "spread_bp": round(median([s for s, _ in v]), 1), "trades": len(v),
             "notional": sum(n for _, n in v)} for d, v in sorted(days.items())]


def risk_score(rows: list[dict]) -> None:
    keys = (("spread_bp", 1), ("rating_score", 1), ("debt_gdp", 1), ("fiscal_balance", -1), ("current_account", -1),
            ("inflation", 1))
    ranks: dict[str, list[float]] = {}
    for key, sign in keys:
        have = sorted((r for r in rows if r.get(key) is not None), key=lambda r: r[key] * sign)
        for i, r in enumerate(have if len(have) > 2 else []):
            ranks.setdefault(r["code"], []).append(i / (len(have) - 1))
    for r in rows:
        v = ranks.get(r["code"], [])
        r["score"] = round(100 * sum(v) / len(v), 0) if len(v) >= 3 else None


# ------------------------------------------------------------------ data

def _fixture_trades(days: list[date]) -> list[dict]:
    out = []
    for n, (iso, coupon) in enumerate((("BR", 0.01), ("MX", 0.01), ("TR", 0.01), ("ZA", 0.01), ("CO", 0.01), ("IT", 0.01))):
        for k, d in enumerate(days):
            out.append({"day": d.isoformat(), "index": False, "ids": [], "text": iso, "seniority": "senior", "years": 5.0,
                        "coupon": coupon, "upfront": 0.004 * (n + 1) + 0.0002 * (k % 3), "spread_bp": None, "price": None,
                        "notional": 5e6, "capped": False, "ccy": "USD", "country": iso})
    return out


def _window(n: int) -> list[date]:
    return sdr.business_days(date.today() - timedelta(days=1), n)


def load(days: list[date]) -> tuple[list[dict], int, dict]:
    """(trades with a country, unmatched rows, errors by day)."""
    if config.MODE == "fixtures":
        return _fixture_trades(days), 0, {}
    errors: dict[str, str] = {}
    jobs = {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        for d in days:
            jobs[("sec", d)] = pool.submit(sdr.day_trades, "sec", d)
            jobs[("credit", d)] = pool.submit(sdr.day_trades, "credit", d)
    trades = []
    for (ds, d), job in jobs.items():
        try:
            trades += job.result()
        except SourceError as e:
            errors[f"{ds}:{d}"] = str(e)
    matched, unmatched = sdr.assign(trades)
    if not matched and errors:
        raise SourceError(sdr.SOURCE, next(iter(errors.values())))
    return matched, unmatched, errors


def _country_info(premium: dict | None) -> dict[str, dict]:
    """Damodaran row by ISO-2, also for the countries outside countryref."""
    out = {}
    names = {c["name"][1].lower(): k for k, c in worldmkts.countries().items()}
    for r in (premium or {}).get("rows", []):
        iso = r.get("iso2") or names.get(str(r.get("country", "")).lower())
        if iso:
            out[iso] = r
    return out


def _priors(info: dict[str, dict], bond: dict[str, float]) -> dict[str, tuple[float, str]]:
    out = {}
    for iso in set(info) | set(bond):
        d = info.get(iso) or {}
        if d.get("cds") is not None:
            out[iso] = (d["cds"] * 100, "Damodaran CDS")
        elif d.get("default_spread") is not None:
            out[iso] = (d["default_spread"] * 100, "rating")
        elif bond.get(iso) is not None and bond[iso] > 0:
            out[iso] = (bond[iso], "bond spread")
    return out


def _bond_spreads(errors: dict) -> dict[str, float]:
    try:
        rows, _, _ = worldmkts.world_yields("all")
    except SourceError as e:
        errors["yields"] = str(e)
        return {}
    return {r["code"]: r["vs_us_bp"] for r in rows if r.get("vs_us_bp") is not None}


def _names(iso: str) -> tuple[list, bool]:
    c = worldmkts.countries().get(iso)
    if c:
        return c["name"], c["em"]
    if iso == "EM":
        return ["CDX.EM (índice)", "CDX.EM (index)"], True
    return list(CDS_NAMES.get(iso, (iso, iso))), True


def cds_board(days: int) -> dict:
    errors: dict[str, str] = {}
    window = _window(days)
    trades, unmatched, errs = load(window)
    errors.update(errs)
    premium, meta = eqrp.countries_table()
    if meta.get("error"):
        errors["premium"] = meta["error"]
    info = _country_info(premium)
    priors = _priors(info, _bond_spreads(errors))
    by: dict[str, list] = {}
    for t in trades:
        by.setdefault(t["country"], []).append(t)
    rows = []
    for iso, ts in by.items():
        name, em = _names(iso)
        rec = recovery(em)
        prior = priors.get(iso, (None, None))
        series = daily_spreads(ts, rec, prior[0])
        last = series[-1] if series else None
        first = series[0] if len(series) > 1 else None
        snap = info.get(iso) or {}
        s = last["spread_bp"] if last else None
        rows.append({"code": iso, "name": name, "em": em, "spread_bp": s, "date": last["day"] if last else None,
                     "chg_bp": round(s - first["spread_bp"], 1) if first else None, "since": first["day"] if first else None,
                     "trades": len(ts), "notional": sum(t["notional"] for t in ts), "capped": any(t["capped"] for t in ts),
                     "pd5": default_probability(s, 5, rec), "recovery": rec, "prior": prior[1],
                     "cds_damodaran_bp": None if snap.get("cds") is None else round(snap["cds"] * 100, 1),
                     "rating": snap.get("rating")})
    rows.sort(key=lambda r: (r["spread_bp"] is None, -(r["spread_bp"] or 0)))
    return {"rows": rows, "from": window[0].isoformat(), "to": window[-1].isoformat(), "unmatched": unmatched, "errors": errors}


def _envelope() -> dict:
    fix = config.MODE == "fixtures"
    return {"source": fixtures.SOURCE if fix else sdr.SOURCE,
            "url": None if fix else sdr.URL, "fixture": fix, "fetched_at": now_iso(), "ingested_at": None, "stale": False}


def _days(q, default: int, hi: int) -> int:
    v = q.get("days")
    v = v[0] if isinstance(v, list) else v
    try:
        return max(1, min(hi, int(v or default)))
    except ValueError:
        raise ValueError(f"days: inteiro de 1 a {hi} / integer from 1 to {hi}") from None


def h_sovcds(q):
    return {**cds_board(_days(q, 10, 40)), **_envelope()}


def h_history(q):
    v = q.get("country") or "BR"
    word = (v[0] if isinstance(v, list) else v).upper()
    iso = countryref.resolve(word) or word[:2]
    window = _window(_days(q, 60, 250))
    trades, unmatched, errors = load(window)
    mine = [t for t in trades if t["country"] == iso]
    if not mine:
        raise LookupError(f"nenhum CDS de {iso} no período / no {iso} CDS trade in the window")
    premium, meta = eqrp.countries_table()
    if meta.get("error"):
        errors["premium"] = meta["error"]
    prior = _priors(_country_info(premium), _bond_spreads(errors)).get(iso, (None, None))
    name, em = _names(iso)
    rec = recovery(em)
    recent = sorted(mine, key=lambda t: (t["day"], t["notional"]), reverse=True)[:80]
    return {"country": iso, "name": name, "series": daily_spreads(mine, rec, prior[0]), "prior": prior[1], "recovery": rec,
            "trades": [{"day": t["day"], "years": t["years"], "notional": t["notional"], "capped": t["capped"],
                        "ccy": t["ccy"], "coupon_bp": None if t["coupon"] is None else t["coupon"] * 10000,
                        "upfront_pct": None if t["upfront"] is None else round(t["upfront"] * 100, 3),
                        "spread_bp": implied_spread(t, rec, prior[0])} for t in recent],
            "errors": errors, **_envelope()}


def h_risk(q):
    v = q.get("set") or "all"
    which = (v[0] if isinstance(v, list) else v).lower()
    which = {"e": "em"}.get(which, which)
    if which not in worldmkts.SETS:
        raise ValueError(f"set: {', '.join(worldmkts.SETS)}")
    errors: dict[str, str] = {}
    premium, meta = eqrp.countries_table()
    if meta.get("error"):
        errors["premium"] = meta["error"]
    info = _country_info(premium)
    bond = _bond_spreads(errors)
    try:
        board = cds_board(10)
        errors.update(board["errors"])
    except SourceError as e:
        board = {"rows": []}
        errors["cds"] = str(e)
    cds = {r["code"]: r for r in board["rows"]}
    weo = {}
    for ind in ("GGXWDG_NGDP", "GGXCNL_NGDP", "BCA_NGDPD", "PCPIPCH"):
        weo[ind], m = countrypanel.weo(ind)
        if m.get("error"):
            errors["weo"] = m["error"]
    year = str(date.today().year)
    iso3 = {k: c["iso3"] for k, c in countryref.COUNTRIES.items()}
    iso3.update({"PT": "PRT", "NL": "NLD", "BE": "BEL", "AT": "AUT", "IE": "IRL", "GR": "GRC", "FI": "FIN", "DK": "DNK",
                 "VN": "VNM", "EG": "EGY", "NG": "NGA", "KE": "KEN", "PK": "PAK", "BD": "BGD", "QA": "QAT", "AE": "ARE"})
    from .sovm import rating_score
    rows = []
    for iso, c in worldmkts.countries(which).items():
        if iso == "XM":
            continue
        snap, market, spread_bond = info.get(iso) or {}, cds.get(iso) or {}, bond.get(iso)
        rec = recovery(c["em"])
        traded = market.get("spread_bp")
        snap_bp = None if snap.get("cds") is None else round(snap["cds"] * 100, 1)
        spread, basis = (traded, "DTCC") if traded is not None else (snap_bp, "Damodaran CDS") if snap_bp is not None \
            else (spread_bond, "bond") if spread_bond is not None else (None, None)
        macro = {k: (weo[ind].get(iso3.get(iso)) or {}).get(year) for k, ind in
                 (("debt_gdp", "GGXWDG_NGDP"), ("fiscal_balance", "GGXCNL_NGDP"), ("current_account", "BCA_NGDPD"),
                  ("inflation", "PCPIPCH"))}
        if spread is None and not snap:
            continue
        rows.append({"code": iso, "name": c["name"], "em": c["em"], "spread_bp": spread, "basis": basis, "cds_bp": traded,
                     "cds_date": market.get("date"), "bond_vs_us_bp": spread_bond, "rating": snap.get("rating"),
                     "rating_score": rating_score(snap.get("rating")),
                     "default_spread_bp": None if snap.get("default_spread") is None else round(snap["default_spread"] * 100, 1),
                     "pd5": default_probability(spread if basis != "bond" else None, 5, rec),
                     "pd5_rating": default_probability(None if snap.get("default_spread") is None else snap["default_spread"] * 100, 5, rec),
                     **{k: (None if v is None else round(v, 1)) for k, v in macro.items()}})
    risk_score(rows)
    rows.sort(key=lambda r: (r["score"] is None, -(r["score"] or 0)))
    return {"set": which, "rows": rows, "year": int(year), "errors": errors, **_envelope()}


ROUTES_GET = [(r"^/api/sovcds$", h_sovcds), (r"^/api/sovcds/history$", h_history), (r"^/api/sovrisk$", h_risk)]
