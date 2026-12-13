"""CRR / FMV / CPLY: commodity ranked returns, commodity index movers and the per-commodity playbook.

CRR    price returns over 1 day … 1 year of the futures GLCO quotes (Yahoo, continuous front contracts, delayed) and of
       the LME cash settlements (Westmetall), so they can be ranked.
FMV    what moved the Bloomberg Commodity Index: each component's return times its weight. The weights are BCOM's
       published 2026 target weights drifted by each price since the first close of 2026 — an estimate of the daily
       weights, which are not public. Returns are those of the continuous futures, so the roll is not in them, and
       low-sulphur gas oil has no free series (heating oil stands in). The return of DJP (an ETN on the total return index) is shown beside the sum.
CPLY   one commodity: price and returns, the average return of each calendar month over the last years (computed from
       monthly closes), who produces and exports it (commsupply: USDA PSD, USGS, OWID) and the companies exposed (the
       AGEX map is read by the screen).

Returns are decimals; a period without enough history is None, never zero. Public data only. Routes:
  GET /api/commresearch/returns
  GET /api/commresearch/movers
  GET /api/commresearch/playbook/<KEY>
Fixtures mode: synthetic prices, no network.
"""

import random
from datetime import date, timedelta

from . import commexp, commodities, config
from .kvcache import cached
from .net import SourceError, now_iso
from .sources import commsupply, yahoofut

PERIODS = {"r1d": None, "r1w": 7, "r1m": 30, "r3m": 91, "r1y": 365}  # r1d = previous observation; ytd apart
STALE_DAYS = 10
BCOM_TARGETS_2026 = [  # (component, weight %, series used, proxy?)
    ("Gold", 14.8957290, "GC=F", False), ("Brent crude", 8.3601560, "BZ=F", False), ("Natural gas", 7.1979390, "NG=F", False),
    ("WTI crude", 6.6398440, "CL=F", False), ("Copper", 6.3619800, "HG=F", False), ("Corn", 5.5282010, "ZC=F", False),
    ("Soybeans", 5.3553310, "ZS=F", False), ("Aluminium (LME)", 3.9706420, "LME_AL", False), ("Silver", 3.9436440, "SI=F", False),
    ("Live cattle", 3.8580150, "LE=F", False), ("Sugar", 2.9514230, "SB=F", False), ("Soybean meal", 2.9334730, "ZM=F", False),
    ("Coffee", 2.9145510, "KC=F", False), ("Low-sulphur gas oil", 2.8905650, "HO=F", True), ("Soybean oil", 2.8238430, "ZL=F", False),
    ("Wheat (SRW)", 2.7217050, "ZW=F", False), ("Zinc (LME)", 2.2499310, "LME_ZN", False), ("Nickel (LME)", 2.2277770, "LME_NI", False),
    ("ULS diesel", 2.1922500, "HO=F", False), ("RBOB gasoline", 2.1547210, "RB=F", False), ("Wheat (HRW)", 1.7911420, "KE=F", False),
    ("Lean hogs", 1.7786400, "HE=F", False), ("Cocoa", 1.7136990, "CC=F", False), ("Cotton", 1.5949790, "CT=F", False),
    ("Lead (LME)", 0.9498210, "LME_PB", False)]
BCOM_SOURCE = "Bloomberg Commodity Index 2026 target weights (announcement of October 2025)"
BCOM_URL = "https://www.prnewswire.com/news-releases/bloomberg-commodity-index-2026-target-weights-announced-302600263.html"
BCOM_INDEX = "DJP"  # Yahoo has no ^BCOM series: the iPath BCOM total return ETN stands beside the sum (fees, collateral yield)
BASE_DATE = "2026-01-02"
# CPLY key -> price series (None = no free daily series)
PLAYBOOK_PRICE = {"SOJA": "ZS=F", "MILHO": "ZC=F", "TRIGO": "ZW=F", "ARROZ": "ZR=F", "ALGODAO": "CT=F", "CAFE": "KC=F",
                  "ACUCAR": "SB=F", "BOI": "LE=F", "SUINO": "HE=F", "FRANGO": None, "CEVADA": None, "ETANOL": None,
                  "PETROLEO": "BZ=F", "GAS": "NG=F", "NAFTA": None, "MINERIO": None, "ACO": "HRC=F", "ALUMINIO": "LME_AL",
                  "COBRE": "HG=F", "NIQUEL": "LME_NI", "OURO": "GC=F", "PRATA": "SI=F", "ZINCO": "LME_ZN", "CHUMBO": "LME_PB",
                  "LITIO": None, "CELULOSE": None, "FERTILIZANTE": None}
EXTRA_NAMES = {"PRATA": ("Prata", "Silver"), "ZINCO": ("Zinco", "Zinc"), "CHUMBO": ("Chumbo", "Lead"), "LITIO": ("Lítio", "Lithium")}
SEASON_YEARS = 10


def key_names(key: str) -> tuple[str, str]:
    c = commexp.COMMODITIES.get(key)
    return (c[0], c[1]) if c else EXTRA_NAMES.get(key, (key, key))


def universe() -> list[dict]:
    """Every series CRR ranks: {symbol, group, group_en, pt, en, unit}."""
    out = []
    for gid, gpt, gen, specs in commodities.GROUPS:
        extra = commodities.YAHOO_ONLY.get(gid, [])
        out += [{"symbol": s, "group": gpt, "group_en": gen, "pt": pt, "en": en, "unit": unit} for s, pt, en, unit in [*specs, *extra]
                if s.endswith("=F") and s != "ALI=F"]
    out += [{"symbol": k, "group": "Metais", "group_en": "Metals", "pt": pt, "en": en, "unit": "US$/t"}
            for k, (_c, pt, en) in commsupply.LME.items()]
    return out


# ------------------------------------------------------------------ pure computations

def returns(bars: list, today: date) -> dict:
    """Returns of [[YYYY-MM-DD, close]] (oldest first). The base of a window is the last close on or before its start;
    a series that stopped more than STALE_DAYS ago has no returns."""
    clean = [(d, v) for d, v in bars if v is not None and v > 0]
    out = {k: None for k in (*PERIODS, "ytd")} | {"last": None, "date": None}
    if not clean:
        return out
    day, last = clean[-1]
    out.update(last=last, date=day)
    if (today - date.fromisoformat(day)).days > STALE_DAYS:
        return out

    def base(cut: str):
        return next((v for d, v in reversed(clean) if d <= cut), None)

    for key, days in PERIODS.items():
        b = (clean[-2][1] if len(clean) > 1 else None) if days is None else base((date.fromisoformat(day) - timedelta(days=days)).isoformat())
        out[key] = round(last / b - 1, 6) if b else None
    b = base(f"{int(day[:4]) - 1}-12-31")
    out["ytd"] = round(last / b - 1, 6) if b else None
    return out


def movers(histories: dict[str, list], period: str, today: date, weights=BCOM_TARGETS_2026) -> dict:
    """FMV rows: start-of-window weight (targets drifted by price since BASE_DATE), return and contribution. Weights are
    renormalised over the components that have data, and `coverage` says how much of the target weight that is."""
    rows, raw = [], []
    for name, target, symbol, proxy in weights:
        bars = histories.get(symbol) or []
        r = returns(bars, today)
        ret = r.get(period)
        base = next((v for d, v in bars if d >= BASE_DATE and v), None)
        start = None
        if ret is not None and r["last"] is not None:
            start = r["last"] / (1 + ret)
        drift = target * start / base if start and base else None
        rows.append({"name": name, "symbol": symbol, "proxy": proxy, "target": round(target / 100, 6), "ret": ret, "date": r["date"]})
        raw.append(drift)
    total = sum(x for x in raw if x is not None)
    for row, drift in zip(rows, raw):
        row["weight"] = round(drift / total, 6) if drift is not None and total else None
        row["contribution"] = round(row["weight"] * row["ret"], 8) if row["weight"] is not None and row["ret"] is not None else None
    have = [r for r in rows if r["contribution"] is not None]
    return {"rows": sorted(rows, key=lambda r: -(r["contribution"] if r["contribution"] is not None else float("-inf"))),
            "sum": round(sum(r["contribution"] for r in have), 8) if have else None,
            "coverage": round(sum(r["target"] for r in have), 6)}


def seasonality(monthly: list, today: date, years: int = SEASON_YEARS) -> list[dict]:
    """Average return of each calendar month over the last `years` complete observations: [{month, mean, up, n}].
    `monthly` is [[date, close]] with one close per month; the running month is left out."""
    by = {d[:7]: v for d, v in monthly if v and d[:7] < today.isoformat()[:7]}
    out = []
    for m in range(1, 13):
        got = []
        for y in range(today.year - years, today.year + 1):
            cur, prev = by.get(f"{y}-{m:02d}"), by.get(f"{y - (m == 1)}-{(m - 2) % 12 + 1:02d}")
            if cur and prev:
                got.append(cur / prev - 1)
        out.append({"month": m, "mean": round(sum(got) / len(got), 6) if got else None,
                    "up": round(sum(x > 0 for x in got) / len(got), 4) if got else None, "n": len(got)})
    return out


# ------------------------------------------------------------------ data

def _synthetic(symbol: str, today: date, n: int = 420) -> list:
    rng = random.Random(f"commresearch:{symbol}")
    price, out, day = 100.0 + rng.random() * 50, [], today - timedelta(days=int(n * 1.45))
    while day <= today:
        if day.weekday() < 5:
            price *= 1 + rng.gauss(0.0002, 0.012)
            out.append([day.isoformat(), round(price, 4)])
        day += timedelta(days=1)
    return out


def histories(symbols: list[str], errors: list, today: date) -> dict[str, list]:
    """{symbol: daily closes} from Yahoo (futures, the index) and Westmetall (LME_*)."""
    if config.MODE == "fixtures":
        return {s: _synthetic(s, today) for s in symbols}
    out: dict[str, list] = {}
    fut = [s for s in dict.fromkeys(symbols) if not s.startswith("LME_")]
    try:
        out.update({s: [list(b) for b in bars] for s, bars in commodities.yahoo_history(fut).items()})
    except SourceError as e:
        errors.append(f"Yahoo: {e}")
    for s in dict.fromkeys(s for s in symbols if s.startswith("LME_")):
        try:
            out[s] = commsupply.lme(s)[0]
        except SourceError as e:
            errors.append(f"LME ({s[4:]}): {e}")
    return out


def h_returns(q):
    """GET /api/commresearch/returns -> {rows: [{symbol, group, pt, en, unit, last, date, r1d…r1y, ytd}]}."""
    today, errors = date.today(), []
    specs = universe()
    h = histories([s["symbol"] for s in specs], errors, today)
    rows = [{**s, **returns(h.get(s["symbol"]) or [], today), "source": "LME (Westmetall)" if s["symbol"].startswith("LME_") else "Yahoo"}
            for s in specs]
    return {"rows": rows, "errors": errors, "as_of": now_iso(), "fixture": config.MODE == "fixtures",
            "source": "Yahoo futures (delayed); LME cash settlement via Westmetall"}


def h_movers(q):
    """GET /api/commresearch/movers -> {periods: {r1d|r1w|r1m|r3m|ytd|r1y: {rows, sum, coverage, index}}}."""
    today, errors = date.today(), []
    h = histories([s for _, _, s, _ in BCOM_TARGETS_2026] + [BCOM_INDEX], errors, today)
    index = returns(h.get(BCOM_INDEX) or [], today)
    periods = {p: {**movers(h, p, today), "index": index.get(p)} for p in (*PERIODS, "ytd")}
    return {"periods": periods, "index_date": index["date"], "errors": errors, "as_of": now_iso(), "fixture": config.MODE == "fixtures",
            "weights_source": BCOM_SOURCE, "weights_url": BCOM_URL, "base_date": BASE_DATE,
            "source": "Yahoo futures (delayed); LME cash settlement via Westmetall"}


def _monthly(symbol: str, errors: list, today: date) -> list:
    if config.MODE == "fixtures":
        return [[d, v] for d, v in _synthetic(symbol, today, 2600)]
    try:
        data, _at, _stale = cached(f"commresearch:monthly:{symbol}:v1", 86400,
                                   lambda: yahoofut.spark([symbol], "10y", "1mo").get(symbol, {}).get("bars") or [])
        return [list(b) for b in data]
    except SourceError as e:
        errors.append(f"Yahoo: {e}")
        return []


def h_playbook(q, key):
    """GET /api/commresearch/playbook/<KEY> -> {key, price, returns, seasonality, supply}."""
    key = key.upper()
    if key not in PLAYBOOK_PRICE:
        raise LookupError(f"commodity: {' '.join(PLAYBOOK_PRICE)}")
    today, errors = date.today(), []
    pt, en = key_names(key)
    symbol = PLAYBOOK_PRICE[key]
    price = season = None
    bars: list = []
    if symbol:
        bars = histories([symbol], errors, today).get(symbol) or []
        price = {"symbol": symbol, **returns(bars, today)}
        if symbol.startswith("LME_"):
            monthly = list({d[:7]: [d, v] for d, v in bars}.values())  # last close of each month
        else:
            monthly = _monthly(symbol, errors, today)
        season = seasonality(monthly, today)
    supply = None
    if config.MODE == "fixtures":
        supply = {"tables": [{"pt": "Produção", "en": "Production", "year": "2025", "unit": "kt", "world": 100.0,
                              "rows": [{"country": "Brazil", "value": 40.0, "share": 0.4}]}], "source": "FIXTURE", "url": None,
                  "ingested_at": now_iso(), "stale": False}
    else:
        try:
            got = commsupply.supply(key)
            if got:
                supply = {"tables": got[0], **got[1]}
        except SourceError as e:
            errors.append(str(e))
    return {"key": key, "pt": pt, "en": en, "price": price, "history": bars[-260:], "seasonality": season, "supply": supply,
            "keys": [{"key": k, "pt": key_names(k)[0], "en": key_names(k)[1]} for k in PLAYBOOK_PRICE],
            "errors": errors, "as_of": now_iso(), "fixture": config.MODE == "fixtures"}


ROUTES_GET = [(r"^/api/commresearch/returns$", h_returns), (r"^/api/commresearch/movers$", h_movers),
              (r"^/api/commresearch/playbook/([A-Za-z]{3,14})$", h_playbook)]
ROUTES_POST: list = []
