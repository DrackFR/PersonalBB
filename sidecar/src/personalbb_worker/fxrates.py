"""FX core of the worker: pairs, spot history and intraday spot, rate curves per currency, market forwards.

Everything is point in time: a date argument gives what was known at that date.

Curves (`curve(ccy, day)`), one entry per family, so a pair can use the SAME kind of rate on both sides (coherent covered
parity, never a policy rate against a government yield):
  OIS   traded swap rates against the overnight (or interbank) index of the currency, median of the day's trades in the
        DTCC repository (sources/sdr_fx.py; the last three sessions, newest first); Brazil: B3 DI × pré (TaxaSwap PRE).
        Par rates are bootstrapped to zero rates on annual payments.
  GOV   US Treasury par curve, ECB AAA spot curve, MoF Japan par curve — zero rates the same way.
  MM    policy rate (BIS), 3-month interbank and 10-year government yields (OECD, monthly).
Rates are ACT/365: simple up to a year, annually compounded beyond. `basis` is the traded cross-currency basis against
the dollar (bp over the currency's floating leg), also from the repository.

Forwards (`forwards(pair, day)`): CME futures (Yahoo), NDF trades of the day (DTCC), B3 reference dollar curve (USDBRL).
NDF and B3 outrights were struck at other moments than the current spot, so they are turned into forward points with the
spot of the same hour (Yahoo intraday).
"""

import bisect
import re
import statistics
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone

from . import curves, globalseries, store, swaps
from .fxcal import is_off
from .kvcache import cached
from .net import SourceError, get_bytes, now_iso
from .sources import ecb, jgb_boe, sdr_fx, yahoo

# Market quoting order: the earlier currency is the base of a pair (same list as CCYS in functions/frd.ts).
ORDER = ["EUR", "GBP", "AUD", "NZD", "USD", "CAD", "CHF", "DKK", "NOK", "SEK", "JPY", "CNY", "HKD", "SGD", "INR", "KRW", "TWD", "THB", "IDR", "MYR",
         "PHP", "PLN", "HUF", "CZK", "RON", "TRY", "ZAR", "ILS", "SAR", "AED", "BRL", "MXN", "CLP", "COP", "ARS"]
RANK = {c: i for i, c in enumerate(ORDER)}
BIS_AREA = {"EUR": "XM", "GBP": "GB", "AUD": "AU", "NZD": "NZ", "USD": "US", "CAD": "CA", "CHF": "CH", "DKK": "DK", "NOK": "NO", "SEK": "SE", "JPY": "JP",
            "CNY": "CN", "HKD": "HK", "INR": "IN", "KRW": "KR", "THB": "TH", "IDR": "ID", "MYR": "MY", "PHP": "PH", "PLN": "PL", "HUF": "HU", "CZK": "CZ",
            "RON": "RO", "TRY": "TR", "ZAR": "ZA", "ILS": "IL", "SAR": "SA", "BRL": "BR", "MXN": "MX", "CLP": "CL", "COP": "CO", "ARS": "AR"}
OECD_AREA = {"EUR": "EA20", "GBP": "GBR", "AUD": "AUS", "NZD": "NZL", "USD": "USA", "CAD": "CAN", "CHF": "CHE", "DKK": "DNK", "NOK": "NOR", "SEK": "SWE",
             "JPY": "JPN", "CNY": "CHN", "INR": "IND", "KRW": "KOR", "IDR": "IDN", "PLN": "POL", "HUF": "HUN", "CZK": "CZE", "RON": "ROU", "TRY": "TUR",
             "ZAR": "ZAF", "ILS": "ISR", "BRL": "BRA", "MXN": "MEX", "CLP": "CHL", "COP": "COL"}
# Floating indices of the traded swaps, in order of preference (regex on the repository's underlier name).
INDEX = {"USD": ["USD-SOFR-(COMPOUND|OIS Compound)$"], "EUR": ["EUR-EuroSTR"], "GBP": ["GBP-SONIA"], "JPY": ["JPY-TONA"], "CAD": ["CAD-CORRA"],
         "CHF": ["CHF-SARON"], "AUD": ["AUD-BB", "AUD-AONIA"], "NZD": ["NZD-B"], "NOK": ["NOK-NIBOR"], "SEK": ["SEK-STIBOR"], "DKK": ["DKK-"],
         "CNY": ["CNY-"], "HKD": ["HKD-HIBOR"], "SGD": ["SGD-SORA"], "KRW": ["KRW-CD"], "TWD": ["TWD-TAIBOR"], "THB": ["THB-THOR"], "MYR": ["MYR-KLIBOR"],
         "INR": ["INR-"], "PLN": ["PLN-WIBOR", "PLN-"], "HUF": ["HUF-BUBOR"], "CZK": ["CZK-PRIBOR"], "TRY": ["TRY-TLREF"], "ZAR": ["ZAR-ZARONIA", "ZAR-JIBAR"],
         "ILS": ["ILS-SHIR", "ILS-"], "MXN": ["MXN-TIIE ON"], "CLP": ["CLP-", "CL-CLICP"], "COP": ["COP-IBR"], "SAR": ["SAR-"]}
DAYS360 = {"USD", "EUR", "CHF", "MXN", "CLP", "COP"}  # ACT/360 fixed legs: turned into ACT/365
TENOR_DAYS = {t: n for n, t in sdr_fx.TENORS}
MOF_ALL = "https://www.mof.go.jp/english/policy/jgbs/reference/interest_rate/historical/jgbcme_all.csv"
OECD_FINMARK = "https://sdmx.oecd.org/public/rest/data/OECD.SDD.STES,DSD_STES@DF_FINMARK,/{areas}.M.IR3TIB+IRLT.PA.....?startPeriod={start}&format=csvfile"
DAY = 86400


def check_ccy(c: str) -> str:
    c = (c or "").upper()
    if c not in RANK:
        raise ValueError(f"moeda desconhecida: {c} / unknown currency: {c}")
    return c


def check_pair(p: str) -> tuple[str, str]:
    p = (p or "").upper()
    if len(p) != 6:
        raise ValueError(f"par inválido: {p} / invalid pair: {p}")
    b, q = check_ccy(p[:3]), check_ccy(p[3:])
    if b == q:
        raise ValueError("o par precisa de duas moedas diferentes / the pair needs two different currencies")
    return b, q


def market_pair(b: str, q: str) -> tuple[str, str]:
    return (b, q) if RANK[b] < RANK[q] else (q, b)


def as_day(x: str | None) -> date:
    """?date= / ?asof= as a date, never in the future."""
    if not x:
        return date.today()
    return min(date.fromisoformat(x), date.today())


# ------------------------------------------------------------------ spot

def history(b: str, q: str, years: int = 3) -> dict:
    """Daily closes in the pair's own orientation: {"bars": [(date, close, high, low)], "source", "ingested_at", "stale"}."""
    mb, mq = market_pair(b, q)
    h = yahoo.history(f"{mb}{mq}=X", date.today() - timedelta(days=366 * years))
    bars = []
    for d, _, hi, lo, c, *_ in h["bars"]:
        if c and c > 0 and date.fromisoformat(d).weekday() < 5:
            hi, lo = max(hi or c, c), min(lo or c, c) if (lo or c) > 0 else c
            bars.append((d, c, hi, lo) if (mb, mq) == (b, q) else (d, 1 / c, 1 / lo, 1 / hi))
    if not bars:
        raise LookupError(f"sem histórico de {b}{q} / no history of {b}{q}")
    return {"bars": _despike(bars), "source": h["source"], "ingested_at": h["ingested_at"], "stale": h["stale"]}


def _despike(bars: list[tuple]) -> list[tuple]:
    """Drop closes that jump more than 8% and come back the next day: bad ticks of the source, not moves."""
    out = []
    for i, b in enumerate(bars):
        if 0 < i < len(bars) - 1:
            p, n = bars[i - 1][1], bars[i + 1][1]
            if abs(b[1] / p - 1) > 0.08 and abs(b[1] / n - 1) > 0.08 and abs(n / p - 1) < 0.04:
                continue
        out.append(b)
    return out


def close_at(bars: list[tuple], day: str) -> tuple | None:
    """Last bar on or before a date."""
    i = bisect.bisect_right([b[0] for b in bars], day)
    return bars[i - 1] if i else None


def intraday(b: str, q: str, d: date) -> list[tuple[int, float]]:
    """[(epoch, close)] of one UTC day: 5-minute bars while the source keeps them (about 55 days), hourly for two years."""
    age = (date.today() - d).days
    if age < 0 or age > 720:
        return []
    mb, mq = market_pair(b, q)
    iv = "5m" if age <= 55 else "60m"
    start = int(datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp())

    def fetch():
        sym = f"{mb}{mq}=X"
        raw = yahoo._get(f"/v8/finance/chart/{sym.replace('=', '%3D')}", {"period1": start, "period2": start + DAY, "interval": iv}, sym)
        return [[x["time"], x["close"]] for x in yahoo.parse_intraday(raw, sym) if x.get("close")]

    rows, _, _ = cached(f"fxi:{mb}{mq}:{d.isoformat()}", 120 if age <= 1 else 300 * DAY, fetch)
    return [(int(t), c if (mb, mq) == (b, q) else 1 / c) for t, c in rows]


def spot_at(rows: list[tuple[int, float]], epoch: float, within: float = 5400) -> float | None:
    """Close of the last bar that started at or before an instant (or the nearest one within `within` seconds)."""
    if not rows:
        return None
    i = bisect.bisect_right([r[0] for r in rows], epoch)
    cand = rows[i - 1] if i else rows[0]
    return cand[1] if abs(cand[0] - epoch) <= within else None


# ------------------------------------------------------------------ curves

def to365(rate: float, ccy: str) -> float:
    return rate * 365 / 360 if ccy in DAYS360 else rate


def bootstrap(par: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """Par rates [(years, %)] (annual payments beyond a year, simple up to it) -> zero rates (%, same maturities)."""
    par = sorted(par)
    if not par:
        return []

    def interp(y):
        if y <= par[0][0]:
            return par[0][1]
        for (x0, r0), (x1, r1) in zip(par, par[1:]):
            if y <= x1:
                return r0 + (r1 - r0) * (y - x0) / (x1 - x0)
        return par[-1][1]

    dfs: dict[int, float] = {}
    out = []
    for n in range(1, int(par[-1][0]) + 1):
        c = interp(n) / 100
        dfs[n] = 1 / (1 + c) if n == 1 else (1 - c * sum(dfs[i] for i in range(1, n))) / (1 + c)
    for y, r in par:
        if y <= 1:
            out.append((y, r))
            continue
        n = int(y)
        if abs(y - n) < 1e-6 or n + 1 not in dfs:
            df = dfs[n]
            out.append((y, 100 * (df ** (-1 / n) - 1)))
        else:  # between two annual nodes: linear in the zero rate
            z0, z1 = dfs[n] ** (-1 / n) - 1, dfs[n + 1] ** (-1 / (n + 1)) - 1
            out.append((y, 100 * (z0 + (z1 - z0) * (y - n))))
    return out


def drop_outliers(pts: list[list]) -> list[list]:
    """[[years, rate, n, day]]: an inside point far from the line between its neighbours, with fewer trades than they
    have, is a bad report (a forward-starting or amortising trade without its flag)."""
    out = sorted(pts)
    i = 1
    while 0 < i < len(out) - 1:
        (y0, r0, n0, *_), (y, r, n, *_), (y1, r1, n1, *_) = out[i - 1], out[i], out[i + 1]
        line = r0 + (r1 - r0) * (y - y0) / (y1 - y0)
        if abs(r - line) > max(0.35, 0.08 * abs(line)) and n <= max(n0, n1):
            out.pop(i)
            i = max(1, i - 1)
        else:
            i += 1
    return out


def ois_points(days: list[dict], ccy: str) -> tuple[list[list], str | None]:
    """[[years, par rate % as quoted, trades, session]] of a currency from the repository sessions (newest first)."""
    for rx in INDEX.get(ccy, []):
        got: dict[str, list] = {}
        names: dict[str, int] = {}
        for s in days:
            by: dict[str, list] = {}
            for name, ts in (s["ois"].get(ccy) or {}).items():
                if re.match(rx, name):
                    for t, v in ts.items():
                        by.setdefault(t, []).append(v)
                        names[name] = names.get(name, 0) + v["n"]
            for t, vs in by.items():
                if t not in got:  # the newest session that traded this maturity
                    n = sum(v["n"] for v in vs)
                    got[t] = [TENOR_DAYS[t] / 365, statistics.median([v["mid"] for v in vs for _ in range(v["n"])]), n, s["date"]]
        if len(got) >= 3:
            return drop_outliers(list(got.values())), max(names, key=names.get)
    return [], None


def basis_points(days: list[dict], ccy: str) -> list[list]:
    """[[years, bp over the currency's leg against SOFR, trades, session]]."""
    got: dict[str, list] = {}
    for s in days:
        for t, v in (s["xccy"].get(ccy) or {}).items():
            got.setdefault(t, [TENOR_DAYS[t] / 365, v["mid"], v["n"], s["date"]])
    return drop_outliers_bp(list(got.values()))


def drop_outliers_bp(pts: list[list]) -> list[list]:
    if len(pts) < 3:
        return sorted(pts)
    med = statistics.median(p[1] for p in pts)
    return sorted(p for p in pts if abs(p[1] - med) <= max(25.0, 1.5 * abs(med)))


def _family(ccy: str, pts: list[list], source: str, index: str | None, par: bool = True, conv: bool = True) -> dict | None:
    """pts [[years, quoted %, n, day]] -> {"pts": [[years, zero % ACT/365, quoted %, n, day]], …}."""
    if not pts:
        return None
    pts = sorted(pts)
    q365 = [(p[0], to365(p[1], ccy) if conv else p[1]) for p in pts]
    z = bootstrap(q365) if par else q365
    return {"pts": [[round(p[0], 5), round(zz[1], 5), round(p[1], 5), p[2], p[3]] for p, zz in zip(pts, z)], "source": source, "index": index,
            "asof": max(p[3] for p in pts)}


def _row_at(table: dict, d: date, back: int = 12) -> tuple[str, list] | None:
    day = curves.on_or_before(sorted(table["rows"]), d.isoformat())
    if not day or (d - date.fromisoformat(day)).days > back:
        return None
    return day, table["rows"][day]


def gov_points(ccy: str, d: date) -> dict | None:
    try:
        if ccy == "USD":
            t, _, _ = curves._ust("nominal", d.year)
            hit = _row_at(t, d) if t.get("rows") else None
            if not hit:
                t, _, _ = curves._ust("nominal", d.year - 1)
                hit = _row_at(t, d)
            if not hit:
                return None
            # a coupon-equivalent yield, semi-annual: the annual equivalent beyond a year
            pts = [[y, v if y <= 1 else 100 * ((1 + v / 200) ** 2 - 1), None, hit[0]] for (_, y), v in zip(t["tenors"], hit[1]) if v is not None and y <= 10]
            return _family(ccy, pts, "US Treasury", None, conv=False)
        if ccy == "EUR":
            old = (date.today() - d).days > 380
            key, start = (f"fxr:ecb:{d:%Y%m}", date(d.year, d.month, 1) - timedelta(days=10)) if old else ("fxr:ecb:recent", date.today() - timedelta(days=400))
            data, _, _ = cached(key, 30 * DAY if old else 6 * 3600, lambda: {k: {dd: v for dd, v in s.items() if not old or dd <= d.isoformat()[:8] + "31"}
                                                                             for k, s in ecb.yield_curve(start).items()})
            ten = [(k, y) for k, y in ecb.YC_TENORS.items() if k in data and y <= 10]
            day = curves.on_or_before(sorted({x for k, _ in ten for x in data[k]}), d.isoformat())
            if not day or (d - date.fromisoformat(day)).days > 12:
                return None
            return _family(ccy, [[y, data[k][day], None, day] for k, y in ten if day in data[k]], "ECB", None, par=False, conv=False)
        if ccy == "JPY":
            cur, _, _ = cached("fxr:mof:cur", 6 * 3600, jgb_boe.jgb)
            hit = _row_at(cur, d)
            t = cur
            if not hit:
                t, _, _ = cached("fxr:mof:all", 7 * DAY, _mof_all)
                hit = _row_at(t, d)
            if not hit:
                return None
            return _family(ccy, [[y, v, None, hit[0]] for (_, y), v in zip(t["tenors"], hit[1]) if v is not None and y <= 10], "MoF Japan", None, conv=False)
    except (SourceError, LookupError, KeyError, StopIteration, ValueError):
        return None
    return None


def _mof_all() -> dict:
    t = jgb_boe.parse_mof(get_bytes(MOF_ALL, jgb_boe.MOF, timeout=60).decode("utf-8", "replace"))
    floor = (date.today() - timedelta(days=365 * 4)).isoformat()
    return {"tenors": t["tenors"], "rows": {k: v for k, v in t["rows"].items() if k >= floor}}


def parse_finmark(text: str) -> dict:
    """OECD csv -> {area: {"IR3TIB": {"2026-10": %}, "IRLT": {…}}}."""
    import csv
    import io
    out: dict = {}
    for r in csv.DictReader(io.StringIO(text)):
        try:
            v = float(r["OBS_VALUE"])
        except (KeyError, TypeError, ValueError):
            continue
        out.setdefault(r["REF_AREA"], {}).setdefault(r["MEASURE"], {})[r["TIME_PERIOD"]] = v
    return out


def finmark() -> dict:
    """3-month interbank and 10-year government yields, monthly, every country of the list (OECD, one request a day)."""
    areas = "+".join(sorted(set(OECD_AREA.values()) | {"EA19"}))
    url = OECD_FINMARK.format(areas=areas, start=f"{date.today().year - 11}-01")
    data, _, _ = cached("fxr:finmark2", DAY, lambda: parse_finmark(get_bytes(url, "OECD", timeout=90).decode("utf-8", "replace")))
    return data


def month_value(obs: dict[str, float] | None, d: date, lag: int = 0, back: int = 4) -> tuple[str, float] | None:
    """Last monthly observation known at a date: a month's average is known once the month is over (lag months more)."""
    if not obs:
        return None
    y, m = d.year, d.month - 1 - lag
    if d == date.today():
        m += 1 + lag  # today: whatever is published
    for _ in range(back + 1):
        while m < 1:
            y, m = y - 1, m + 12
        k = f"{y:04d}-{m:02d}"
        if k in obs:
            return k, obs[k]
        m -= 1
    return None


def oecd_obs(ccy: str, measure: str) -> dict[str, float]:
    f = finmark()
    for a in (OECD_AREA.get(ccy), "EA19" if ccy == "EUR" else None):
        if a and (f.get(a) or {}).get(measure):
            return f[a][measure]
    return {}


def policy(ccy: str, d: date) -> dict | None:
    """BIS policy rate at a date: {"value", "date", "prev", "changed"}."""
    area = BIS_AREA.get(ccy)
    if not area:
        return None
    try:
        s = globalseries.series("BIS", f"WS_CBPOL.D.{area}", 6)
    except (SourceError, LookupError, ValueError):
        return None
    obs = [o for o in s["obs"] if o["value"] is not None and o["date"] <= d.isoformat()]
    if not obs:
        return None
    last, prev, changed = obs[-1], None, None
    for i in range(len(obs) - 2, -1, -1):
        if obs[i]["value"] != last["value"]:
            prev, changed = obs[i]["value"], obs[i + 1]["date"]
            break
    return {"value": last["value"], "date": last["date"], "prev": prev, "changed": changed, "source": "BIS", "series": f"BIS:WS_CBPOL.D.{area}"}


def b3_curves(d: date) -> dict | None:
    """B3 reference curves of the last session on or before a date: {"date", "PRE": [[DC, DU, %]], "DOC": …, "PTX": …}."""
    x = d
    for _ in range(8):
        if swaps.is_business_day(x) and x <= date.today():
            def fetch(x=x):
                text = swaps.unzip_taxaswap(get_bytes(swaps.URL.format(d=x), "B3", timeout=45))
                if not text:
                    return {"miss": True}
                p = swaps.parse_taxaswap(text, ("PRE", "DOC", "PTX"))
                # the standard points are enough (every vertex would be 280 per curve)
                keep = {c: [v for v in vs if v[0] <= 4200] for c, vs in p["curves"].items()}
                return {"date": p["date"], **keep}
            try:
                hit, _, _ = cached(f"fxr:b3:{x.isoformat()}", 300 * DAY, fetch)
                if hit.get("miss") and x >= date.today() - timedelta(days=3):
                    hit, _, _ = cached(f"fxr:b3:{x.isoformat()}", 3600, fetch)
            except (SourceError, OSError, ValueError):
                hit = {"miss": True}
            if not hit.get("miss") and hit.get("PRE"):
                return hit
        x -= timedelta(days=1)
    return None


def brl_points(b3: dict) -> list[list]:
    """DI × pré as ACT/365: simple up to a year, annual beyond (the file's own rate compounds on business days)."""
    want = [1, 7, 14, 30, 60, 90, 120, 150, 180, 270, 365, 540, 730, 1095, 1460, 1825, 2555, 3650]
    out = []
    for n in want:
        near = min(b3["PRE"], key=lambda v: abs(v[0] - n))
        dc, du, r = near
        if abs(dc - n) > max(3, 0.06 * n) or du <= 0 or any(abs(o[0] * 365 - dc) < 0.5 for o in out):
            continue
        g = (1 + r / 100) ** (du / 252)
        y = dc / 365
        out.append([y, 100 * ((g - 1) / y if y <= 1 else g ** (1 / y) - 1), r, b3["date"]])
    return out


def brl_basis(fwd: dict | None, brl: list[list], usd: dict) -> list[list]:
    """The onshore dollar rate (clean coupon) as a basis over DI: what B3's forward curve pays over SOFR × DI parity, bp."""
    f = usd["families"].get("OIS")
    if not fwd or not f or not brl:
        return []
    out = []
    for r in fwd["rows"]:
        y = r["days"] / 365
        if y < 0.07:
            continue
        g = (r["mid"] / fwd["spot"]) * growth(lin(f["pts"], y), y)
        implied = 100 * ((g - 1) / y if y <= 1 else g ** (1 / y) - 1)
        out.append([round(y, 5), round(100 * (implied - lin(brl, y)), 2), None, fwd["date"]])
    return out


def _quiet(fn):
    """A prefetch: its error is seen (and reported) by the call that needs the answer."""
    try:
        return fn()
    except (SourceError, ValueError):
        return None


_curve_mem: dict[tuple, tuple[float, dict]] = {}


def sessions(d: date) -> list[dict]:
    try:
        return sdr_fx.latest("RATES", d, sessions=3, back=8)
    except SourceError:
        return []


def curve(ccy: str, d: date) -> dict:
    key = (ccy, d, store._DB_PATH)
    hit = _curve_mem.get(key)
    if hit and time.time() - hit[0] < 600:
        return hit[1]
    errors: dict[str, str] = {}
    fam: dict[str, dict] = {}
    # the sources side by side: each is cached on its own, so only the first call of the day waits for them
    with ThreadPoolExecutor(max_workers=4) as pool:
        f_days, f_pol, f_gov, f_oecd = pool.submit(sessions, d), pool.submit(policy, ccy, d), pool.submit(gov_points, ccy, d), pool.submit(_quiet, finmark)
        days, pol, gov, _ = f_days.result(), f_pol.result(), f_gov.result(), f_oecd.result()
    basis = [] if ccy == "USD" else basis_points(days, ccy)
    if ccy == "BRL":
        b3 = b3_curves(d)
        if b3:
            raw = brl_points(b3)
            f = _family(ccy, [[y, z, None, day] for y, z, _, day in raw], swaps.SOURCE, "DI × pré", par=False, conv=False)
            if f:
                for p, x in zip(f["pts"], raw):
                    p[2] = x[2]  # as quoted: % a year on 252 business days
                fam["OIS"] = f
                try:
                    basis = brl_basis(b3_forwards(d), f["pts"], curve("USD", d))
                except (SourceError, LookupError):
                    basis = []
        else:
            errors["B3"] = "sem arquivo de taxas na data / no rate file on the date"
    else:
        pts, index = ois_points(days, ccy)
        if pts:
            if pol and pts[0][0] > 0.045:  # nothing traded below three weeks: the policy rate anchors the overnight end
                pts = [[0.0027, pol["value"], None, pol["date"]], *pts]
            f = _family(ccy, pts, sdr_fx.SOURCE, index)
            if f:
                fam["OIS"] = f
    if gov:
        if pol and gov["pts"][0][0] > 0.1:
            gov["pts"].insert(0, [0.0027, pol["value"], pol["value"], None, pol["date"]])
        fam["GOV"] = gov
    m3 = m10 = None
    try:
        m3, m10 = month_value(oecd_obs(ccy, "IR3TIB"), d), month_value(oecd_obs(ccy, "IRLT"), d, back=6)
    except (SourceError, ValueError) as e:
        errors["OECD"] = str(e)
    mm = []
    if pol:
        mm.append([0.0027, pol["value"], None, pol["date"]])
    if m3:
        mm.append([0.25, m3[1], None, m3[0]])
    elif pol:
        mm.append([0.25, pol["value"], None, pol["date"]])
    if m10:
        mm.append([10.0, m10[1], None, m10[0]])
    if mm:
        fam["MM"] = _family(ccy, mm, " + ".join(x for x in ("BIS" if pol else "", "OECD" if m3 or m10 else "") if x), None, par=False, conv=False)
    out = {"ccy": ccy, "date": d.isoformat(), "policy": pol, "families": fam, "basis": basis,
           "three": _three(fam, m3), "ten": _ten(ccy, d, fam, m10), "sessions": [s["date"] for s in days], "errors": errors, "fetched_at": now_iso()}
    _curve_mem[key] = (time.time(), out)
    if len(_curve_mem) > 400:
        _curve_mem.clear()
    return out


def _point(f: dict | None, y: float, tol: float) -> list | None:
    if not f:
        return None
    p = min(f["pts"], key=lambda x: abs(x[0] - y))
    return p if abs(p[0] - y) <= tol else None


def _three(fam: dict, m3) -> dict | None:
    p = _point(fam.get("OIS"), 0.25, 0.02)
    if p:
        return {"value": p[2], "date": p[4], "source": fam["OIS"]["source"], "kind": fam["OIS"]["index"], "n": p[3]}
    if m3:
        return {"value": m3[1], "date": m3[0], "source": "OECD", "kind": "IR3TIB", "n": None}
    p = _point(fam.get("GOV"), 0.25, 0.02)
    return {"value": p[2], "date": p[4], "source": fam["GOV"]["source"], "kind": "gov", "n": None} if p else None


def _ten(ccy: str, d: date, fam: dict, m10) -> dict | None:
    p = _point(fam.get("GOV"), 10, 0.05)
    if p:
        return {"value": p[2], "date": p[4], "source": fam["GOV"]["source"], "kind": "gov"}
    if ccy == "GBP":
        try:
            t, _, _ = cached("fxr:gilts", 6 * 3600, lambda: jgb_boe.gilts(60))
            hit = _row_at(t, d)
            i = next((i for i, (_, y) in enumerate(t["tenors"]) if y == 10.0), None)
            if hit and i is not None and hit[1][i] is not None:
                return {"value": hit[1][i], "date": hit[0], "source": jgb_boe.BOE, "kind": "gov"}
        except (SourceError, ValueError, KeyError, IndexError):
            pass
    if m10 and ccy != "BRL":
        return {"value": m10[1], "date": m10[0], "source": "OECD", "kind": "gov"}
    p = _point(fam.get("OIS"), 10, 0.4)
    return {"value": p[2], "date": p[4], "source": fam["OIS"]["source"], "kind": fam["OIS"]["index"]} if p else None


# ------------------------------------------------------------------ market forwards

CME_ROOT = {"EUR": ("6E", False), "GBP": ("6B", False), "AUD": ("6A", False), "NZD": ("6N", False), "JPY": ("6J", True), "CAD": ("6C", True),
            "CHF": ("6S", True), "MXN": ("6M", True), "BRL": ("6L", True), "ZAR": ("6Z", True)}  # True = dollars per unit of a quote currency
CME_CODE = "FGHJKMNQUVXZ"
NDF_CCYS = {"BRL", "KRW", "TWD", "INR", "IDR", "PHP", "MYR", "CLP", "COP", "CNY", "ARS"}


def third_wednesday(y: int, m: int) -> date:
    first = date(y, m, 1)
    return first + timedelta(days=(2 - first.weekday()) % 7 + 14)


def cme_contracts(root: str, d: date, n: int = 5) -> list[tuple[str, date]]:
    """[(Yahoo symbol, delivery date)] of the next quarterly contracts (6L: the first business day of its month)."""
    out, y, m = [], d.year, d.month
    while len(out) < n:
        if m % 3 == 0 or root == "6L":
            dl = third_wednesday(y, m)
            if root == "6L":
                dl = date(y, m, 1)
                while is_off(dl, ("USD", "BRL")):
                    dl += timedelta(days=1)
            if dl > d + timedelta(days=4):
                out.append((f"{root}{CME_CODE[m - 1]}{y % 100:02d}.CME", dl))
        m += 1
        if m > 12:
            y, m = y + 1, 1
    return out


def cme(b: str, q: str, d: date) -> list[dict]:
    """Futures as outrights of the pair; only dollar pairs whose future exists."""
    other = q if b == "USD" else b if q == "USD" else None
    if not other or other not in CME_ROOT:
        return []
    root, inv = CME_ROOT[other]
    want = cme_contracts(root, d, 6 if root == "6L" else 5)

    def one(x):
        sym, dl = x
        try:
            h = yahoo.history(sym, d - timedelta(days=20))
        except (SourceError, LookupError, ValueError):
            return None
        bars = [r for r in h["bars"] if r[0] <= d.isoformat() and r[4]]
        if not bars or (d - date.fromisoformat(bars[-1][0])).days > 5:
            return None
        px = bars[-1][4]
        usd_per = px  # dollars per unit of the other currency
        out = usd_per if b == other else 1 / usd_per
        return {"label": sym.split(".")[0], "date": dl.isoformat(), "mid": out, "asof": bars[-1][0], "time": (h["meta"] or {}).get("price_time") if d == date.today() else None,
                "volume": bars[-1][5]}

    with ThreadPoolExecutor(max_workers=3) as pool:
        rows = [r for r in pool.map(one, want) if r]
    newest = max((r["asof"] for r in rows), default=None)
    return [r for r in rows if r["asof"] == newest]


def sdr_ndf(b: str, q: str, d: date) -> dict | None:
    """NDF trades of the last session: forward points per expiry from outrights minus the spot of the same hour."""
    try:
        got = sdr_fx.latest("FOREX", d, sessions=1, back=6)
    except SourceError:
        return None
    if not got:
        return None
    s = got[0]
    if not {b, q} & NDF_CCYS:  # the deliverable currencies' few "NDF" trades are something else
        return None
    exps = s["ndf"].get(b + q)
    flip = False
    if not exps:
        exps, flip = s["ndf"].get(q + b), True
    if not exps:
        return None
    sess = date.fromisoformat(s["date"])
    bars = intraday(b, q, sess)
    hourly = {}
    for t, c in bars:
        hourly.setdefault(datetime.fromtimestamp(t, timezone.utc).strftime("%H"), []).append(c)
    rows = []
    for en, v in sorted(exps.items()):
        if en <= s["date"]:
            continue
        pts, w = [], []
        for h, (x, n) in (v.get("hours") or {}).items():
            if h in hourly:
                o = 1 / x if flip else x
                pts.append(o - statistics.median(hourly[h]))
                w.append(n)
        if len(pts) < 3 or v["n"] < 30:
            continue
        mid = weighted_median(pts, w)
        lo, hi = (1 / v["hi"], 1 / v["lo"]) if flip else (v["lo"], v["hi"])
        rows.append({"label": "NDF", "date": en, "points": mid, "mid": 1 / v["mid"] if flip else v["mid"], "lo": lo, "hi": hi, "n": v["n"], "usd": v["usd"],
                     "asof": s["date"], "last": [[k, t, 1 / x if flip else x] for k, t, x in v["last"]]})
    rows = smooth(rows, statistics.median(c for _, c in bars) if bars else 1.0)
    return {"rows": rows, "date": s["date"], "source": s["source"], "url": s["url"]} if rows else None


def smooth(rows: list[dict], spot: float) -> list[dict]:
    """Drop expiries whose points are far from the line between their neighbours (few trades, at a moment when the
    reference spot was off)."""
    out = list(rows)
    i = 0
    while i < len(out):
        a, b = out[i - 1] if i else None, out[i + 1] if i + 1 < len(out) else None
        if a and b:
            x0, x, x1 = (date.fromisoformat(r["date"]).toordinal() for r in (a, out[i], b))
            line = a["points"] + (b["points"] - a["points"]) * (x - x0) / (x1 - x0)
            if abs(out[i]["points"] - line) > 0.0025 * spot and out[i]["n"] < max(a["n"], b["n"]):
                out.pop(i)
                i = max(0, i - 1)
                continue
        i += 1
    return out


def weighted_median(x: list[float], w: list[float]) -> float:
    tot, acc = sum(w), 0.0
    for v, k in sorted(zip(x, w)):
        acc += k
        if acc >= tot / 2:
            return v
    return sorted(x)[-1]


def b3_forwards(d: date) -> dict | None:
    """USDBRL from B3's reference dollar curve (PTX): outright minus the spot in the futures' settlement window
    (15:50-16:00 in Brasília, 18:50-19:00 UTC)."""
    c = b3_curves(d)
    if not c or not c.get("PTX"):
        return None
    sess = date.fromisoformat(c["date"])
    bars = [x for t, x in intraday("USD", "BRL", sess) if 18 * 3600 + 1800 <= t % DAY <= 19 * 3600 + 1800]
    if not bars:
        return None
    s = statistics.median(bars)
    rows = []
    for n in (14, 30, 60, 90, 120, 180, 270, 365, 540, 730, 1095, 1825, 3650):
        dc, _, x = min(c["PTX"], key=lambda v: abs(v[0] - n))
        if abs(dc - n) <= max(4, 0.06 * n) and not any(r["days"] == dc for r in rows):
            rows.append({"label": f"{dc}d", "days": dc, "date": (sess + timedelta(days=dc)).isoformat(), "mid": x, "points": x - s, "asof": c["date"]})
    return {"rows": rows, "date": c["date"], "spot": s, "source": swaps.SOURCE, "url": swaps.PAGE}


def forwards(b: str, q: str, d: date) -> dict:
    """Every market forward source of a pair (its own orientation must be the market's)."""
    out: dict[str, dict] = {}
    h = history(b, q, max(3, (date.today() - d).days // 365 + 2))
    bar = close_at(h["bars"], d.isoformat())
    spot = bar[1] if bar else None
    cm = cme(b, q, d)
    if cm and spot:
        # futures and spot are read together (same delayed source): points against the spot close of the same day
        out["CME"] = {"rows": [{**r, "points": r["mid"] - (close_at(h["bars"], r["asof"]) or bar)[1]} for r in cm], "date": cm[0]["asof"], "source": "CME (Yahoo Finance)",
                      "url": "https://www.cmegroup.com/markets/fx.html"}
    nd = sdr_ndf(b, q, d)
    if nd:
        out["SDR"] = nd
    if (b, q) == ("USD", "BRL"):
        x = b3_forwards(d)
        if x:
            out["B3"] = x
    return {"pair": b + q, "date": d.isoformat(), "spot": spot, "spot_date": bar[0] if bar else None, "spot_source": h["source"], "sources": out, "fetched_at": now_iso()}


# ------------------------------------------------------------------ one forward for the other modules

def pair_curves(b: str, q: str, d: date) -> tuple[dict, dict]:
    with ThreadPoolExecutor(max_workers=2) as pool:
        x, y = pool.submit(curve, b, d), pool.submit(curve, q, d)
        return x.result(), y.result()


def pick_family(cb: dict, cq: dict) -> str | None:
    """The family both currencies have, the deepest first."""
    for f in ("OIS", "GOV", "MM"):
        if f in cb["families"] and f in cq["families"]:
            a, b = cb["families"][f]["pts"], cq["families"][f]["pts"]
            if f == "MM" or (len(a) >= 3 and len(b) >= 3):
                return f
    return None


def lin(pts: list, y: float, col: int = 1) -> float | None:
    """Linear between points, flat beyond the ends."""
    if not pts:
        return None
    if y <= pts[0][0]:
        return pts[0][col]
    for p, n in zip(pts, pts[1:]):
        if y <= n[0]:
            return p[col] + (n[col] - p[col]) * (y - p[0]) / (n[0] - p[0])
    return pts[-1][col]


def growth(rate_pct: float, years: float) -> float:
    r = rate_pct / 100
    return 1 + r * years if years <= 1 else (1 + r) ** years


def cip(spot: float, cb: dict, cq: dict, years: float, fam: str | None = None) -> float | None:
    """Covered-parity forward with the currencies' curves and their traded basis."""
    fam = fam or pick_family(cb, cq)
    if not fam or years < 0:
        return None
    rb, rq = lin(cb["families"][fam]["pts"], years), lin(cq["families"][fam]["pts"], years)
    if rb is None or rq is None:
        return None
    if fam == "OIS":
        rb += (lin(cb["basis"], years) or 0) / 100
        rq += (lin(cq["basis"], years) or 0) / 100
    return spot * growth(rq, years) / growth(rb, years)


KNOTS = (7, 14, 30, 61, 91, 122, 183, 274, 365, 548, 730, 1096, 1461, 1826, 2557, 3652)


def forward_curve(b: str, q: str, d: date, spot: float) -> dict:
    """{"knots": [[days, forward, "CIP" | "SDR" | "SDR+CIP"]], "family", "note"}: covered parity on the pair's coherent
    curves (with the traded basis); non-deliverable currencies without a traded basis use the day's NDF points, extended
    with the parity's own shape beyond the last expiry traded."""
    cb, cq = pair_curves(b, q, d)
    fam = pick_family(cb, cq)
    if not fam:
        return {"knots": [], "family": None, "sources": [], "asof": None}
    knots = [[n, f, "CIP"] for n in KNOTS if (f := cip(spot, cb, cq, n / 365, fam)) is not None]
    src = [x["families"][fam]["source"] for x in (cb, cq)]
    if {b, q} & NDF_CCYS and not (cb["basis"] if b in NDF_CCYS else cq["basis"]):
        nd = sdr_ndf(b, q, d)
        rows = [((date.fromisoformat(r["date"]) - d).days, spot + r["points"]) for r in (nd or {}).get("rows", [])]
        rows = [r for r in rows if r[0] >= 5]
        if len(rows) >= 3:
            last_n, last_f = rows[-1]
            base = cip(spot, cb, cq, last_n / 365, fam)
            tail = [[n, last_f * f / base, "SDR+CIP"] for n, f, _ in knots if n > last_n + 20] if base else []
            knots = [[n, f, "SDR"] for n, f in rows] + tail
            src.append(sdr_fx.SOURCE)
    return {"knots": knots, "family": fam, "sources": list(dict.fromkeys(src)), "asof": max((x["families"][fam]["asof"] for x in (cb, cq)), default=None)}


def forward_at(fc: dict, spot: float, days: float) -> float | None:
    """Forward at a number of days: points linear in days between the knots; None beyond the last one."""
    k = fc["knots"]
    if not k or days < 0 or days > k[-1][0] + 40:
        return None
    prev = [0, spot, ""]
    for x in k:
        if days <= x[0]:
            return prev[1] + (x[1] - prev[1]) * (days - prev[0]) / (x[0] - prev[0])
        prev = x
    return prev[1]


# ------------------------------------------------------------------ routes

def h_curve(q, ccy):
    return curve(check_ccy(ccy), as_day(q.get("date")))


def h_forwards(q, pair):
    b, c = check_pair(pair)
    if market_pair(b, c) != (b, c):
        raise ValueError(f"use o par na convenção do mercado: {''.join(market_pair(b, c))} / use the market's own order: {''.join(market_pair(b, c))}")
    return forwards(b, c, as_day(q.get("date")))


ROUTES = [
    (r"^/api/fx/curve/([A-Za-z]{3})$", h_curve),
    (r"^/api/fx/forwards/([A-Za-z]{6})$", h_forwards),
]
