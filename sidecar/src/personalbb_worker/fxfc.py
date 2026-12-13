"""FXFC: FX forecasts from published sources, market forwards and labelled models, and their measured accuracy.

Contributors of a pair (nobody is invented; a source that does not cover the pair is simply absent):
  survey    EURUSD: every anonymous forecaster of the ECB SPF (latest round). USDBRL: BCB Focus median and mean and the Top 5
            (short, medium and long term). USDARS: BCRA REM median and mean.
  official  ECB staff projections (EURUSD), OECD Economic Outlook and IMF WEO (dollar pairs and their crosses). The three are
            technical assumptions, not views, and the rows say so.
  bank      publications that name their forecasts openly (sources/fxbanks.py): ING THINK "FX Talking" (1M-12M, read at
            the quarter and year ends by linear interpolation from the article's spot, `interpolated`) and Scotiabank's
            FX Outlook (quarter and year ends). Each release read is kept, so the ranking can score them from then on.
  model     random walk, mean of the last 12 months, 12-month momentum at half pace, reversion to PPP (IMF PPPEX, three-year
            half-life). Computed here, on the spot of the as-of date.
The forward (fxrates.forward_curve) is a benchmark, never a contributor. Composite = median of surveys and official sources
when there are at least three, else of every contributor; the answer says which.

Accuracy (ranking): for a target quarter, every forecast of it published in the 12 months before its end (at least 20 days
before) against what happened: the close at the end of the quarter for end-of-period forecasts, the average for forecasts
of an average (`basis`). Score = 100 x (0.6 x A + 0.4 x D): A = mean of max(0, 1 - |error| / 10%), D = share of forecasts on
the right side of the spot of the day they were published (a forecast equal to the spot counts half). At least two
forecasts to be eligible. Models are re-run at each month end with the data of that date (rates: OECD monthly; the PPP
series is today's vintage and says so).
"""

import json
import math
import statistics
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

from . import fxrates, fxvol, store
from .kvcache import cached
from .net import SourceError, now_iso
from .sources import bcb_olinda, fxbanks, fxsurveys as S

REGIONS = {
    "G10": ["EURUSD", "USDJPY", "EURJPY", "GBPUSD", "EURGBP", "USDCHF", "EURCHF", "USDCAD", "AUDUSD", "NZDUSD", "USDNOK", "USDSEK", "USDDKK", "EURNOK", "EURSEK"],
    "ASIA": ["USDCNY", "USDHKD", "USDINR", "USDKRW", "USDSGD", "USDTWD", "USDTHB", "USDIDR", "USDMYR", "USDPHP"],
    "EMEA": ["EURPLN", "USDPLN", "EURHUF", "EURCZK", "EURRON", "USDTRY", "USDZAR"],
    "LATAM": ["USDBRL", "EURBRL", "USDMXN", "USDCLP", "USDCOP", "USDARS"],
    "MIDEAST": ["USDILS", "USDSAR", "USDAED"],
}
WEO_AREA = {"EUR": "DEU", "GBP": "GBR", "AUD": "AUS", "NZD": "NZL", "CAD": "CAN", "CHF": "CHE", "DKK": "DNK", "NOK": "NOR", "SEK": "SWE", "JPY": "JPN", "CNY": "CHN",
            "HKD": "HKG", "SGD": "SGP", "INR": "IND", "KRW": "KOR", "TWD": "TWN", "THB": "THA", "IDR": "IDN", "MYR": "MYS", "PHP": "PHL", "PLN": "POL", "HUF": "HUN",
            "CZK": "CZE", "RON": "ROU", "TRY": "TUR", "ZAR": "ZAF", "ILS": "ISR", "SAR": "SAU", "AED": "ARE", "BRL": "BRA", "MXN": "MEX", "CLP": "CHL", "COP": "COL", "ARS": "ARG"}
EO_AREA = {k: v for k, v in WEO_AREA.items() if k not in ("HKD", "SGD", "TWD", "THB", "MYR", "PHP", "SAR", "AED")}
STALE_DAYS = 100
MODELS = {"RW": ("Passeio aleatório (spot)", "Random walk (spot)"), "MEAN12": ("Média de 12 meses", "12-month mean"), "MOM12": ("Momento 12M (meio ritmo)", "12M momentum (half pace)"),
          "PPP": ("Reversão à PPC (FMI)", "PPP reversion (IMF)")}
NQ, NY = 4, 4


# ------------------------------------------------------------------ periods

def quarter_end(k: str) -> date:
    y, n = int(k[:4]), int(k[5])
    return (date(y + (n == 4), n % 4 * 3 + 1, 1)) - timedelta(days=1)


def quarter_of(d: date) -> str:
    return f"{d.year}Q{(d.month - 1) // 3 + 1}"


def shift(k: str, n: int) -> str:
    i = int(k[:4]) * 4 + int(k[5]) - 1 + n
    return f"{i // 4}Q{i % 4 + 1}"


def horizons(d: date) -> list[dict]:
    """Four quarter-ends (this quarter first) and four year-ends, as in the reference."""
    qs = [shift(quarter_of(d), i) for i in range(NQ)]
    y0 = int(qs[-1][:4])
    return [{"key": k, "label": f"Q{k[5]} {k[2:4]}", "end": quarter_end(k).isoformat()} for k in qs] + \
           [{"key": str(y0 + i), "label": str(y0 + i), "end": f"{y0 + i}-12-31"} for i in range(NY)]


def focus_key(k: str) -> str:
    """'2026Q4' -> '12/2026'; a year stays."""
    return f"{int(k[5]) * 3:02d}/{k[:4]}" if "Q" in k else k


def month_key(k: str) -> str:
    return f"{k[:4]}-{int(k[5]) * 3:02d}"


# ------------------------------------------------------------------ published sources (cached; None when one fails)

def _safe(name: str, fn, errors: dict):
    try:
        return fn()
    except (SourceError, LookupError, ValueError, KeyError) as e:
        errors[name] = str(e)
        return None


def spf_rounds() -> dict:
    return cached("fxfc:spf", 86400, S.spf)[0]


def mpd_exercises() -> dict:
    return cached("fxfc:mpd", 86400, S.mpd)[0]


def rem_history() -> dict:
    return cached("fxfc:rem", 86400, S.rem)[0]


def _vintage(source: str, tag: str | None, data: dict) -> None:
    """Keep each release of a source that does not archive its own: the ranking can use them from then on."""
    if not tag:
        return
    key = "fxfc:vintages"
    idx = json.loads(store.kv_get(key) or "{}")
    if tag not in idx.get(source, {}):
        idx.setdefault(source, {})[tag] = {"first_seen": date.today().isoformat()}
        store.kv_set(f"fxfc:vint:{source}:{tag}", json.dumps(data))
        store.kv_set(key, json.dumps(idx))


def bank_issues(errors: dict | None = None) -> list[dict]:
    """The latest bank publications, each release kept for the ranking."""
    notes: list[str] = []
    issues = fxbanks.all_issues(notes)
    if notes and errors is not None:
        errors["Banks"] = "; ".join(notes)
    for x in issues:
        _vintage(f"BANK:{x['source']}:{x['region']}", x["published"], x)
    return issues


def bank_value(issue: dict, row: dict, key: str, end: str) -> float | None:
    """A bank row read at a horizon: Scotiabank's own quarter / year end, else ING's points interpolated in days from
    the article's spot (None before the article or past its 12-month point)."""
    if issue["source"] == fxbanks.SCOTIA:
        return row["quarters"].get(key) if "Q" in key else row["annual"].get(key)
    base, at = date.fromisoformat(issue["published"]), date.fromisoformat(end)
    pts = [(0, row.get("spot"))] + sorted((fxbanks.HORIZONS[h], v) for h, v in row["values"].items())
    pts = [(n, v) for n, v in pts if v]
    days = (at - base).days
    if days < 20 or not pts or days > pts[-1][0] + 10:
        return None
    for (n0, v0), (n1, v1) in zip(pts, pts[1:]):
        if days <= n1:
            return v0 + (v1 - v0) * (days - n0) / (n1 - n0)
    return pts[-1][1]


BANK_ID = {fxbanks.ING: "BANK_ING", fxbanks.SCOTIA: "BANK_SCOTIA"}


def eo_latest() -> dict:
    data, ing, _ = cached("fxfc:eo", 86400, lambda: S.eo(sorted(set(EO_AREA.values())), date.today().year - 1))
    _vintage("EO", data.get("edition"), data)
    return {**data, "seen": ing[:10]}


def weo_latest() -> dict:
    y = date.today().year
    data, ing, _ = cached(f"fxfc:weo2:{y}", 3 * 86400, lambda: S.weo(sorted(set(WEO_AREA.values()) | {"FRA", "ITA", "ESP"}), y - 12, y + 6))
    _vintage("WEO", data.get("published"), {"published": data.get("published"), "areas": {a: {k: v for k, v in x.items() if k != "PPPEX"} for a, x in data["areas"].items()}})
    return {**data, "seen": ing[:10]}


def stored_vintages(source: str) -> list[tuple[str, dict]]:
    """[(date known, data)] of the releases kept so far."""
    idx = json.loads(store.kv_get("fxfc:vintages") or "{}").get(source, {})
    out = []
    for tag, meta in idx.items():
        blob = store.kv_get(f"fxfc:vint:{source}:{tag}")
        if blob:
            d = json.loads(blob)
            out.append((d.get("published") or meta["first_seen"], d))
    return sorted(out, key=lambda x: x[0])


_FOCUS_SEL = "Data,DataReferencia,Media,Mediana,Minimo,Maximo,numeroRespondentes"


def _focus_month(ref: str) -> list[list]:
    """Every daily statistic of a month's rate: [[date, mean, median, lo, hi, n]]."""
    rows = bcb_olinda.focus("ExpectativaMercadoMensais", f"Indicador eq 'Câmbio' and DataReferencia eq '{ref}' and baseCalculo eq 0", _FOCUS_SEL, "Data asc")
    return [[r["Data"], r["Media"], r["Mediana"], r["Minimo"], r["Maximo"], r["numeroRespondentes"]] for r in rows]


def _focus_year(ref: str) -> list[list]:
    rows = bcb_olinda.focus("ExpectativasMercadoAnuais", f"Indicador eq 'Câmbio' and DataReferencia eq '{ref}' and baseCalculo eq 0 and Data ge '{date.today().year - 3}-01-01'",
                            _FOCUS_SEL, "Data asc")
    return [[r["Data"], r["Media"], r["Mediana"], r["Minimo"], r["Maximo"], r["numeroRespondentes"]] for r in rows]


def _focus_top5(ref: str) -> list[list]:
    ent = "ExpectativasMercadoTop5Anuais" if "/" not in ref else "ExpectativasMercadoTop5Mensais"
    rows = bcb_olinda.focus(ent, f"Indicador eq 'Câmbio' and DataReferencia eq '{ref}' and Data ge '{date.today().year - 3}-01-01'", "Data,tipoCalculo,Media,Mediana", "Data asc")
    return [[r["Data"], r["tipoCalculo"], r["Media"], r["Mediana"]] for r in rows]


def focus_series(key: str) -> list[list]:
    """Focus history of a target ('2026Q4' = its last month, '2027' = the year)."""
    ref = focus_key(key)
    end = quarter_end(key) if "Q" in key else date(int(key), 12, 31)
    ttl = 400 * 86400 if end < date.today() - timedelta(days=40) else 6 * 3600
    return cached(f"fxfc:focus:{ref}", ttl, lambda: _focus_month(ref) if "/" in ref else _focus_year(ref))[0]


def top5_series(key: str) -> list[list]:
    ref = focus_key(key)
    end = quarter_end(key) if "Q" in key else date(int(key), 12, 31)
    ttl = 400 * 86400 if end < date.today() - timedelta(days=40) else 6 * 3600
    return cached(f"fxfc:top5:{ref}", ttl, lambda: _focus_top5(ref))[0]


def last_before(rows: list[list], d: str, back: int = 45) -> list | None:
    hit = None
    for r in rows:
        if r[0] > d:
            break
        hit = r
    return hit if hit and (date.fromisoformat(d) - date.fromisoformat(hit[0])).days <= back else None


# ------------------------------------------------------------------ official sources as currency units per dollar

def _eo_units(data: dict, c: str, key: str) -> float | None:
    if c == "USD":
        return 1.0
    return (data["areas"].get(EO_AREA.get(c, "")) or {}).get(key)


def _weo_units(data: dict, c: str, key: str) -> float | None:
    if c == "USD":
        return 1.0
    a = data["areas"].get(WEO_AREA.get(c, "")) or {}
    n, d = (a.get("NGDP") or {}).get(key), (a.get("NGDPD") or {}).get(key)
    return n / d if n and d else None


def ppp_units(data: dict, c: str, year: int) -> float | None:
    """Units of a currency per international dollar (the euro: the four largest members, GDP-weighted)."""
    if c == "USD":
        return 1.0
    k = str(year)
    if c == "EUR":
        tot = acc = 0.0
        for a in ("DEU", "FRA", "ITA", "ESP"):
            x = data["areas"].get(a) or {}
            p, w = (x.get("PPPEX") or {}).get(k), (x.get("NGDPD") or {}).get(k)
            if p and w:
                tot, acc = tot + w, acc + p * w
        return acc / tot if tot else None
    return ((data["areas"].get(WEO_AREA.get(c, "")) or {}).get("PPPEX") or {}).get(k)


def cross_units(units, b: str, q: str, key: str) -> float | None:
    """Quote per base from 'units per dollar' of both sides."""
    ub, uq = units(b, key), units(q, key)
    return uq / ub if ub and uq else None


# ------------------------------------------------------------------ models (pure)

def model_value(mid: str, spot: float, closes: list[float], years: float, ppp: float | None) -> float | None:
    """closes: daily closes up to the date (oldest first)."""
    if mid == "RW":
        return spot
    if mid == "MEAN12":
        x = closes[-260:]
        return sum(x) / len(x) if len(x) >= 200 else None
    if mid == "MOM12":
        if len(closes) < 262:
            return None
        g = math.log(spot / closes[-261])
        return spot * math.exp(0.5 * g * min(years, 1.0))
    if mid == "PPP":
        if not ppp:
            return None
        w = 0.5 ** (years / 3.0)
        return ppp * (spot / ppp) ** w
    return None


# ------------------------------------------------------------------ contributors at a date

def contributors(b: str, q: str, d: date, hz: list[dict], bars: list[tuple], errors: dict, models: bool = True) -> list[dict]:
    pair, day = b + q, d.isoformat()
    keys = [h["key"] for h in hz]
    out: list[dict] = []

    def add(cid, name, kind, published, values, **kw):
        if any(v is not None for v in values):
            out.append({"id": cid, "name": name, "kind": kind, "date": published, "values": values,
                        "stale": bool(published) and (d - date.fromisoformat(published)).days > STALE_DAYS, **kw})

    if pair == "EURUSD":
        r = _safe("ECB SPF", spf_rounds, errors)
        rounds = sorted(k for k in (r or {}) if S.spf_date(k) <= day)
        if rounds:
            rd = rounds[-1]
            for fid, vals in sorted(r[rd].items(), key=lambda x: int(x[0]) if x[0].isdigit() else 999):
                add(f"SPF{fid}", f"ECB SPF #{fid}", "survey", S.spf_date(rd), [vals.get(k) for k in keys], source="ECB SPF", url=S.SPF_PAGE, basis="avg", release=rd, group="SPF")
        m = _safe("ECB MPD", mpd_exercises, errors)
        ex = sorted((S.mpd_date(k), k) for k in (m or {}) if S.mpd_date(k) <= day)
        if ex:
            dt, code = ex[-1]
            add("ECBSTAFF", "ECB staff projections", "official", dt, [m[code].get(k) for k in keys], source="ECB MPD", url=S.MPD_PAGE, basis="avg", release=code, technical=True)
    if pair == "USDBRL":
        fs = {k: _safe("BCB Focus", lambda k=k: focus_series(k), errors) or [] for k in keys}
        hit = {k: last_before(v, day) for k, v in fs.items()}
        dates = [h[0] for h in hit.values() if h]
        if dates:
            n = max((h[5] or 0) for h in hit.values() if h)
            for cid, name, col in (("FOCUSMED", "BCB Focus — mediana / median", 2), ("FOCUSAVG", "BCB Focus — média / mean", 1)):
                add(cid, name, "survey", max(dates), [hit[k][col] if hit[k] else None for k in keys], source="BCB Focus", url=bcb_olinda.URL_FOCUS, basis="month", respondents=n, group="FOCUS",
                    lo=[hit[k][3] if hit[k] else None for k in keys], hi=[hit[k][4] if hit[k] else None for k in keys])
        ts = {k: _safe("BCB Focus Top 5", lambda k=k: top5_series(k), errors) or [] for k in keys}
        for kind, label in (("C", "curto prazo / short term"), ("M", "médio prazo / medium term"), ("L", "longo prazo / long term")):
            h2 = {k: last_before([r for r in v if r[1] == kind], day) for k, v in ts.items()}
            dates = [h[0] for h in h2.values() if h]
            if dates:
                add(f"TOP5{kind}", f"BCB Focus Top 5 — {label}", "survey", max(dates), [h2[k][3] if h2[k] else None for k in keys], source="BCB Focus", url=bcb_olinda.URL_FOCUS, basis="month", group="TOP5")
    if pair == "USDARS":
        r = _safe("BCRA REM", rem_history, errors)
        pubs = sorted(p for p in (r or {}) if p <= day)
        if pubs:
            x = r[pubs[-1]]
            get = lambda k, f: (x.get(month_key(k) if "Q" in k else k) or {}).get(f)  # noqa: E731
            n = max((v.get("n") or 0) for v in x.values())
            for cid, name, f in (("REMMED", "BCRA REM — mediana / median", "median"), ("REMAVG", "BCRA REM — promedio / mean", "mean")):
                add(cid, name, "survey", pubs[-1], [get(k, f) for k in keys], source="BCRA REM", url=S.REM_PAGE, basis="month", respondents=n, group="REM",
                    lo=[get(k, "lo") for k in keys], hi=[get(k, "hi") for k in keys])
    if pair == "EURBRL":
        e: dict = {}
        l1 = {c["id"]: c for c in contributors("EUR", "USD", d, hz, [], e, models=False)}
        l2 = {c["id"]: c for c in contributors("USD", "BRL", d, hz, [], e, models=False)}
        errors.update(e)
        spfs = [c for c in l1.values() if c.get("group") == "SPF"]
        fm = l2.get("FOCUSMED")
        if spfs and fm:
            vals = []
            for i in range(len(keys)):
                x = [c["values"][i] for c in spfs if c["values"][i]]
                vals.append(statistics.median(x) * fm["values"][i] if x and fm["values"][i] else None)
            add("SPFxFOCUS", "ECB SPF × BCB Focus", "survey", min(spfs[0]["date"], fm["date"]), vals, source="ECB SPF × BCB Focus", url=bcb_olinda.URL_FOCUS, basis="avg")
    for issue in _safe("Banks", lambda: bank_issues(errors), errors) or []:
        if issue["published"] > day:
            continue
        row = next((r for r in issue["rows"] if r["pair"] == pair), None)
        if row:
            add(BANK_ID[issue["source"]], issue["source"], "bank", issue["published"],
                [bank_value(issue, row, h["key"], h["end"]) for h in hz], source=issue["source"], url=issue.get("url") or None,
                basis="eop", interpolated=issue["source"] == fxbanks.ING, issue=issue.get("issue"))
    eo = _safe("OECD", eo_latest, errors)
    if eo and eo["seen"] <= day or eo and d >= date.today() - timedelta(days=1):
        add("OECD", f"OECD Economic Outlook {eo['edition'] or ''}".strip(), "official", min(eo["seen"], day), [cross_units(lambda c, k: _eo_units(eo, c, k), b, q, k) for k in keys], source="OECD EO",
            url=S.EO_PAGE, basis="avg", technical=True, date_note="first read here")
    weo = _safe("IMF WEO", weo_latest, errors)
    if weo and (weo["published"] or weo["seen"]) <= day:
        add("IMF", "IMF World Economic Outlook", "official", weo["published"], [cross_units(lambda c, k: _weo_units(weo, c, k), b, q, k) if "Q" not in k else None for k in keys], source="IMF WEO",
            url=S.WEO_PAGE, basis="avg", technical=True)
    if models and bars:
        cl = [x[1] for x in bars]
        spot = cl[-1]
        ppp = None
        if weo:
            pb, pq = ppp_units(weo, b, d.year), ppp_units(weo, q, d.year)
            ppp = pq / pb if pb and pq else None
        for mid, (pt, en) in MODELS.items():
            vals = [model_value(mid, spot, cl, max(0.0, (date.fromisoformat(h["end"]) - d).days / 365), ppp) for h in hz]
            add(mid, f"{pt} / {en}", "model", bars[-1][0], vals, source="model", url=None, basis="eop", ppp=ppp if mid == "PPP" else None)
    return out


def med(v: list) -> float | None:
    x = [a for a in v if a is not None]
    return statistics.median(x) if x else None


def composite(cs: list[dict], n: int) -> tuple[list, list, str]:
    """(median per horizon, how many values, which contributors)."""
    real = [c for c in cs if c["kind"] != "model"]
    use, kind = (real, "published") if len(real) >= 3 else (cs, "all")
    vals = [[c["values"][i] for c in use if c["values"][i] is not None] for i in range(n)]
    return [statistics.median(v) if v else None for v in vals], [len(v) for v in vals], kind


def summary(cs: list[dict], n: int) -> dict:
    cols = [[c["values"][i] for c in cs if c["values"][i] is not None] for i in range(n)]
    return {"median": [statistics.median(v) if v else None for v in cols], "mean": [sum(v) / len(v) if v else None for v in cols],
            "high": [max(v) if v else None for v in cols], "low": [min(v) if v else None for v in cols], "n": [len(v) for v in cols]}


# ------------------------------------------------------------------ one pair

def bars_to(b: str, q: str, d: date) -> dict:
    h = fxrates.history(b, q, max(3, (date.today() - d).days // 365 + 3))
    return {**h, "first": h["bars"][0][0], "bars": [x for x in h["bars"] if x[0] <= d.isoformat()]}


def actual(bars: list[tuple], key: str, basis: str, upto: date | None = None) -> float | None:
    """What happened: close at the end of the period, its average, or the average of its last month."""
    end = quarter_end(key) if "Q" in key else date(int(key), 12, 31)
    if end > (upto or date.today()):
        return None
    if basis == "eop":
        c = fxrates.close_at(bars, end.isoformat())
        return c[1] if c and (end - date.fromisoformat(c[0])).days <= 7 else None
    if basis == "month":
        start = date(end.year, end.month, 1)
    else:
        start = date(end.year, end.month - 2, 1) if "Q" in key else date(end.year, 1, 1)
    x = [r[1] for r in bars if start.isoformat() <= r[0] <= end.isoformat()]
    return sum(x) / len(x) if len(x) >= 10 else None


_pair_mem: dict = {}


def detail(b: str, q: str, d: date) -> dict:
    key = (b, q, d, store._DB_PATH)
    hit = _pair_mem.get(key)
    if hit and time.time() - hit[0] < 240:
        return hit[1]
    errors: dict[str, str] = {}
    h = bars_to(b, q, d)
    if not h["bars"]:
        raise LookupError(f"sem histórico de {b}{q} até {d} / no history of {b}{q} up to {d}")
    spot_d, spot, *_ = h["bars"][-1]
    hz = horizons(d)
    cs = contributors(b, q, d, hz, h["bars"], errors)
    fc = _safe("forward", lambda: fxrates.forward_curve(b, q, d, spot), errors) or {"knots": [], "family": None, "sources": [], "asof": None}
    fwd = [fxrates.forward_at(fc, spot, (date.fromisoformat(x["end"]) - d).days) for x in hz]
    comp, n, kind = composite(cs, len(hz))
    prev = shift(quarter_of(d), -1)
    lastq = None
    try:
        pend = quarter_end(prev)
        # what was said of that quarter's end 60 days before it
        before = pend - timedelta(days=60)
        pcs = contributors(b, q, before, [{"key": prev, "end": pend.isoformat()}], [x for x in h["bars"] if x[0] <= before.isoformat()], {}, models=True)
        pv, pn, _ = composite(pcs, 1)
        lastq = {"key": prev, "actual": actual(h["bars"], prev, "eop"), "forecast": pv[0], "n": pn[0], "asof": before.isoformat()}
    except (SourceError, LookupError, ValueError):
        pass
    out = {"pair": b + q, "asof": d.isoformat(), "spot": spot, "spot_date": spot_d, "spot_source": h["source"], "first_date": h["first"], "horizons": hz, "forward": fwd,
           "forward_info": {k: fc[k] for k in ("family", "sources", "asof")}, "composite": {"values": comp, "n": n, "kind": kind}, "summary": summary(cs, len(hz)), "contributors": cs,
           "last_quarter": lastq, "errors": errors, "fetched_at": now_iso()}
    _pair_mem[key] = (time.time(), out)
    if len(_pair_mem) > 200:
        _pair_mem.clear()
    return out


def region_pairs(region: str) -> list[str]:
    r = (region or "G10").upper()
    if r not in REGIONS:
        raise ValueError(f"região: {', '.join(REGIONS)} / region: {', '.join(REGIONS)}")
    return REGIONS[r]


def h_overview(q):
    region = (q.get("region") or "G10").upper()
    pairs, d = region_pairs(region), fxrates.as_day(q.get("asof"))
    t0 = time.time()

    def one(p):
        try:
            x = detail(p[:3], p[3:], d)
            # a contributor's own values, for the Contributor box; the individual SPF answers go as one line
            groups: dict[str, dict] = {}
            spf = [c for c in x["contributors"] if c.get("group") == "SPF"]
            if spf:
                groups["SPF"] = {"name": "ECB SPF (median)", "kind": "survey", "date": spf[0]["date"],
                                 "values": [med([c["values"][i] for c in spf]) for i in range(len(x["horizons"]))]}
            for c in x["contributors"]:
                if c.get("group") != "SPF":
                    groups[c["id"]] = {"name": c["name"], "kind": c["kind"], "date": c["date"], "values": c["values"]}
            return {k: x[k] for k in ("pair", "spot", "spot_date", "spot_source", "forward", "forward_info", "composite", "summary", "errors", "first_date")} | {"by": groups, "count": len(x["contributors"])}
        except (SourceError, LookupError, ValueError) as e:
            return {"pair": p, "error": str(e)}

    # the first pair fills the shared caches (surveys, rate files); the others then run side by side
    rows = [one(pairs[0])]
    pool = ThreadPoolExecutor(max_workers=4)
    fs = [pool.submit(one, p) for p in pairs[1:]]
    for p, f in zip(pairs[1:], fs):
        try:
            rows.append(f.result(timeout=max(0.05, 19 - (time.time() - t0))))
        except TimeoutError:
            rows.append({"pair": p, "pending": True})  # still loading: the panel asks again
    pool.shutdown(wait=False)
    return {"region": region, "asof": d.isoformat(), "horizons": horizons(d), "rows": rows, "pending": [r["pair"] for r in rows if r.get("pending")], "fetched_at": now_iso()}


def h_detail(q, pair):
    b, c = fxrates.check_pair(pair)
    if fxrates.market_pair(b, c) != (b, c):
        b, c = c, b
    return detail(b, c, fxrates.as_day(q.get("asof")))


# ------------------------------------------------------------------ accuracy

def month_ends(end: date, months: int) -> list[date]:
    out, y, m = [], end.year, end.month
    for _ in range(months + 1):
        last = (date(y + (m == 12), m % 12 + 1, 1)) - timedelta(days=1)
        if last < end:
            out.append(last)
        m -= 1
        if m < 1:
            y, m = y - 1, 12
    return sorted(out)


def vintages(b: str, q: str, key: str, bars: list[tuple], errors: dict, months: int = 12) -> dict[str, dict]:
    """Every forecast of a target quarter with its publication date: {id: {"name","kind","basis","points": [[date, value]]}}."""
    pair, end = b + q, quarter_end(key)
    lo, hi = (end - timedelta(days=int(30.5 * months))).isoformat(), end.isoformat()
    out: dict[str, dict] = {}

    def put(cid, name, kind, basis, dt, v, **kw):
        if v and lo <= dt <= hi:
            out.setdefault(cid, {"name": name, "kind": kind, "basis": basis, "points": [], **kw})["points"].append([dt, v])

    if pair == "EURUSD":
        for rd, answers in (_safe("ECB SPF", spf_rounds, errors) or {}).items():
            dt = S.spf_date(rd)
            if lo <= dt <= hi:
                for fid, vals in answers.items():
                    put(f"SPF{fid}", f"ECB SPF #{fid}", "survey", "avg", dt, vals.get(key), group="SPF")
        for code, vals in (_safe("ECB MPD", mpd_exercises, errors) or {}).items():
            put("ECBSTAFF", "ECB staff projections", "official", "avg", S.mpd_date(code), vals.get(key), technical=True)
    if pair == "USDBRL":
        weekly = None
        for r in _safe("BCB Focus", lambda: focus_series(key), errors) or []:
            wk = date.fromisoformat(r[0]).isocalendar()[:2]
            if wk == weekly:
                continue  # one point a week is enough to score and draw
            weekly = wk
            put("FOCUSMED", "BCB Focus — mediana / median", "survey", "month", r[0], r[2])
            put("FOCUSAVG", "BCB Focus — média / mean", "survey", "month", r[0], r[1])
        seen = set()
        for r in _safe("BCB Focus Top 5", lambda: top5_series(key), errors) or []:
            wk = (r[1], date.fromisoformat(r[0]).isocalendar()[:2])
            if wk not in seen:
                seen.add(wk)
                put(f"TOP5{r[1]}", f"BCB Focus Top 5 — {dict(C='curto prazo / short term', M='médio prazo / medium term', L='longo prazo / long term').get(r[1], r[1])}", "survey", "month", r[0], r[3])
    if pair == "USDARS":
        for pub, x in (_safe("BCRA REM", rem_history, errors) or {}).items():
            v = x.get(month_key(key)) or (x.get(key[:4]) if key.endswith("Q4") else None)
            if v:
                put("REMMED", "BCRA REM — mediana / median", "survey", "month", pub, v["median"])
                put("REMAVG", "BCRA REM — promedio / mean", "survey", "month", pub, v["mean"])
    for source in (f"BANK:{fxbanks.ING}:{r}" for r in fxbanks.ING_REGIONS):
        _bank_vintages(source, pair, key, end, put)
    _bank_vintages(f"BANK:{fxbanks.SCOTIA}:majors", pair, key, end, put)
    for known, data in stored_vintages("EO"):
        put("OECD", f"OECD Economic Outlook {data.get('edition') or ''}".strip(), "official", "avg", known, cross_units(lambda c, k, data=data: _eo_units(data, c, k), b, q, key), technical=True)
    weo = _safe("IMF WEO", weo_latest, errors)
    days = [x[0] for x in bars]
    for d in month_ends(end, months):
        i = _upto(days, d.isoformat())
        if i < 260:
            continue
        cl = [x[1] for x in bars[:i]]
        spot, years = cl[-1], (end - d).days / 365
        ppp = None
        if weo:
            pb, pq = ppp_units(weo, b, d.year), ppp_units(weo, q, d.year)
            ppp = pq / pb if pb and pq else None
        for mid, (pt, en) in MODELS.items():
            put(mid, f"{pt} / {en}", "model", "eop", d.isoformat(), model_value(mid, spot, cl, years, ppp))
        f = forward_then(b, q, d, years, spot)
        put("FWD", "A termo / Forward", "benchmark", "eop", d.isoformat(), f)
    for x in out.values():
        x["points"].sort()
    return out


def _bank_vintages(source: str, pair: str, key: str, end: date, put) -> None:
    for known, data in stored_vintages(source):
        row = next((r for r in data.get("rows", []) if r["pair"] == pair), None)
        if row:
            put(BANK_ID[data["source"]], data["source"], "bank", "eop", known, bank_value(data, row, key, end.isoformat()))


def _upto(days: list[str], d: str) -> int:
    import bisect
    return bisect.bisect_right(days, d)


def forward_then(b: str, q: str, d: date, years: float, spot: float) -> float | None:
    """Parity forward with the 3-month interbank and 10-year rates (or policy rates) known at a past date."""
    rates = []
    for c in (b, q):
        try:
            m3 = fxrates.month_value(fxrates.oecd_obs(c, "IR3TIB"), d, lag=0)
            m10 = fxrates.month_value(fxrates.oecd_obs(c, "IRLT"), d, lag=0, back=6)
        except (SourceError, ValueError):
            m3 = m10 = None
        short = m3[1] if m3 else None
        if short is None or c == "BRL":
            p = fxrates.policy(c, d)
            short = p["value"] if p else short
        if short is None:
            return None
        rates.append(short if years <= 0.5 or not m10 or c == "BRL" else short + (m10[1] - short) * min(1.0, (years - 0.25) / 9.75))
    return spot * fxrates.growth(rates[1], years) / fxrates.growth(rates[0], years)


def score(points: list[list], real: float, spot_at) -> dict | None:
    """Accuracy of a list of [date, forecast] against what happened (see the module text)."""
    if len(points) < 2 or not real:
        return None
    acc, hits, errs = [], [], []
    for d, v in points:
        s0 = spot_at(d)
        if not s0:
            continue
        e = abs(v / real - 1)
        errs.append(e)
        acc.append(max(0.0, 1 - e / 0.10))
        fd, rd = v - s0, real - s0
        hits.append(0.5 if abs(fd) < 1e-6 * s0 or abs(rd) < 1e-6 * s0 else 1.0 if (fd > 0) == (rd > 0) else 0.0)
    if len(errs) < 2:
        return None
    a, h = sum(acc) / len(acc), sum(hits) / len(hits)
    return {"score": round(100 * (0.6 * a + 0.4 * h), 2), "mape": sum(errs) / len(errs), "hit": h, "n": len(errs)}


def consensus_points(v: dict[str, dict], end: date, months: int) -> list[list]:
    """At each month end, the median of the last forecast of every published contributor (models when nothing else)."""
    real = {k: x for k, x in v.items() if x["kind"] in ("survey", "official")}
    use = real if len(real) >= 1 else {k: x for k, x in v.items() if x["kind"] == "model"}
    out = []
    for d in month_ends(end, months):
        vals = []
        for x in use.values():
            last = [p for p in x["points"] if p[0] <= d.isoformat()]
            if last and (d - date.fromisoformat(last[-1][0])).days <= 130:
                vals.append(last[-1][1])
        if vals:
            out.append([d.isoformat(), statistics.median(vals)])
    return out


def period_list(n: int = 12) -> list[str]:
    k = shift(quarter_of(date.today()), -1)
    return [shift(k, -i) for i in range(n)]


_rank_mem: dict = {}


def rank_one(b: str, q: str, key: str) -> dict:
    """Scores of one pair and target quarter; the past does not change, so it is kept."""
    mk = (b, q, key, store._DB_PATH)
    hit = _rank_mem.get(mk)
    if hit and time.time() - hit[0] < 6 * 3600:
        return hit[1]
    errors: dict[str, str] = {}
    h = fxrates.history(b, q, 6)
    bars, days = h["bars"], [x[0] for x in h["bars"]]
    end = quarter_end(key)

    def spot_at(d):
        i = _upto(days, d)
        return bars[i - 1][1] if i else None

    v = vintages(b, q, key, bars, errors)
    v["CONS"] = {"name": "Consenso / Consensus", "kind": "benchmark", "basis": "avg" if any(x["kind"] in ("survey", "official") and x["basis"] == "avg" for x in v.values())
                 else "month" if any(x["basis"] == "month" for x in v.values()) else "eop", "points": consensus_points(v, end, 12)}
    cut = (end - timedelta(days=20)).isoformat()
    rows = []
    for cid, x in v.items():
        real = actual(bars, key, x["basis"])
        s = score([p for p in x["points"] if p[0] <= cut], real, spot_at) if real else None
        rows.append({"id": cid, "name": x["name"], "kind": x["kind"], "basis": x["basis"], "technical": bool(x.get("technical")), "points": x["points"], "actual": real, **(s or {"score": None, "mape": None, "hit": None, "n": len(x["points"])})})
    ranked = sorted((r for r in rows if r["kind"] != "benchmark" and r["score"] is not None), key=lambda r: -r["score"])
    for i, r in enumerate(ranked):
        r["rank"] = i + 1
    out = {"pair": b + q, "period": key, "end": end.isoformat(), "rows": ranked + [r for r in rows if r["kind"] == "benchmark" or r["score"] is None], "actual": actual(bars, key, "eop"),
           "eligible": len(ranked), "source": h["source"], "errors": errors}
    if not errors:
        _rank_mem[mk] = (time.time(), out)
    if len(_rank_mem) > 600:
        _rank_mem.clear()
    return out


def h_ranking(q, pair):
    """Ranking of one pair: the chosen quarter, the last ones for the history tab and the spot for the chart."""
    b, c = fxrates.check_pair(pair)
    if fxrates.market_pair(b, c) != (b, c):
        b, c = c, b
    periods = period_list()
    key = q.get("period") if q.get("period") in periods else periods[0]
    r = rank_one(b, c, key)
    end = quarter_end(key)
    lo = q.get("from") or (end - timedelta(days=430)).isoformat()
    hi = q.get("to") or min(date.today(), end + timedelta(days=10)).isoformat()
    h = fxrates.history(b, c, 6)
    spot = [[x[0], x[1]] for x in h["bars"] if lo <= x[0] <= hi]
    hist = []
    if q.get("history") == "1":
        def one(k):
            try:
                x = rank_one(b, c, k)
                return {"period": k, "actual": x["actual"], "eligible": x["eligible"], "rows": [{f: y.get(f) for f in ("id", "name", "kind", "score", "rank", "mape", "hit", "n")} for y in x["rows"]]}
            except (SourceError, LookupError, ValueError) as e:
                return {"period": k, "error": str(e), "rows": []}
        with ThreadPoolExecutor(max_workers=4) as pool:
            hist = list(pool.map(one, periods[:8]))
    return {**r, "periods": periods, "spot": spot, "from": lo, "to": hi, "history": hist, "fetched_at": now_iso()}


def h_region(q):
    """Average score of each contributor over the pairs of a region (at least two pairs)."""
    pairs = region_pairs(q.get("region"))
    periods = period_list()
    key = q.get("period") if q.get("period") in periods else periods[0]
    t0, acc, done, pending, errors = time.time(), {}, [], [], {}

    def one(p):
        return rank_one(p[:3], p[3:], key)

    pool = ThreadPoolExecutor(max_workers=3)
    fs = {p: pool.submit(one, p) for p in pairs}
    for p, f in fs.items():
        try:
            x = f.result(timeout=max(0.05, 19 - (time.time() - t0)))
        except TimeoutError:
            pending.append(p)
            continue
        except (SourceError, LookupError, ValueError) as e:
            errors[p] = str(e)
            continue
        done.append(p)
        for r in x["rows"]:
            if r["score"] is not None:
                a = acc.setdefault(r["id"], {"id": r["id"], "name": r["name"], "kind": r["kind"], "s": [], "m": [], "h": [], "n": 0})
                a["s"].append(r["score"])
                a["m"].append(r["mape"])
                a["h"].append(r["hit"])
                a["n"] += r["n"]
    pool.shutdown(wait=False)
    rows = [{"id": a["id"], "name": a["name"], "kind": a["kind"], "score": round(sum(a["s"]) / len(a["s"]), 2), "mape": sum(a["m"]) / len(a["m"]), "hit": sum(a["h"]) / len(a["h"]), "n": a["n"], "pairs": len(a["s"])}
            for a in acc.values()]
    ranked = sorted((r for r in rows if r["kind"] != "benchmark" and r["pairs"] >= min(2, len(done))), key=lambda r: -r["score"])
    for i, r in enumerate(ranked):
        r["rank"] = i + 1
    return {"region": (q.get("region") or "G10").upper(), "period": key, "periods": periods, "pairs": done, "pending": pending, "rows": ranked + [r for r in rows if r["kind"] == "benchmark"], "errors": errors,
            "fetched_at": now_iso()}


# ------------------------------------------------------------------ FXFM: everything its two screens need of a pair

def h_fxfm(q, pair):
    b, c = fxrates.check_pair(pair)
    if fxrates.market_pair(b, c) != (b, c):
        b, c = c, b
    d = fxrates.as_day(q.get("asof"))
    h = bars_to(b, c, d)
    if not h["bars"]:
        raise LookupError(f"sem histórico de {b}{c} até {d} / no history of {b}{c} up to {d}")
    spot_d, spot, *_ = h["bars"][-1]
    errors: dict[str, str] = {}
    fc = _safe("forward", lambda: fxrates.forward_curve(b, c, d, spot), errors) or {"knots": [], "family": None, "sources": [], "asof": None}
    vol = _safe("vol", lambda: fxvol.fxvol(b, c, d), errors) or {"sources": {}, "errors": {}}
    x: dict = {"contributors": [], "horizons": []}
    if q.get("analysts") != "0":
        x = _safe("forecasts", lambda: detail(b, c, d), errors) or x
    return {"pair": b + c, "asof": d.isoformat(), "spot": spot, "spot_date": spot_d, "spot_source": h["source"], "first_date": h["first"], "forward": fc, "vol": vol, "horizons": x["horizons"],
            "contributors": [{k: y.get(k) for k in ("id", "name", "kind", "date", "values", "stale")} for y in x["contributors"]],
            "extremes": [[r[0], r[2], r[3]] for r in h["bars"][-520:]], "errors": {**errors, **(vol.get("errors") or {})}, "fetched_at": now_iso()}


# ------------------------------------------------------------------ FXIP: key data of an economy

def h_keydata(q, ccy):
    """Monthly reserves (IMF), PPP rate (IMF WEO) and the traded 3-month (or nearest) cross-currency basis."""
    c = fxrates.check_ccy(ccy)
    errors: dict[str, str] = {}
    out: dict = {"ccy": c, "reserves": None, "ppp": None, "basis": None}
    area = {"USD": "USA", "EUR": "G163"}.get(c) or WEO_AREA.get(c)

    def res():
        r = cached(f"fxfc:il:{area}", 86400, lambda: S.reserves(area, date.today().year - 2))[0].get("RXF11_REVS") or {}
        ks = sorted(r)
        if not ks:
            return None
        y = f"{int(ks[-1][:4]) - 1}{ks[-1][4:]}"
        return {"value": r[ks[-1]], "date": ks[-1], "prev": r[ks[-2]] if len(ks) > 1 else None, "prev_date": ks[-2] if len(ks) > 1 else None, "yoy": r[ks[-1]] / r[y] - 1 if r.get(y) else None,
                "source": "IMF IL", "url": S.IL_PAGE}

    out["reserves"] = _safe("IMF IL", res, errors)
    weo = _safe("IMF WEO", weo_latest, errors)
    if weo and c != "USD":
        y = date.today().year
        v, p = ppp_units(weo, c, y), ppp_units(weo, c, y - 1)
        if v:
            out["ppp"] = {"units_per_usd": v, "prev": p, "year": y, "published": weo["published"], "source": "IMF WEO", "url": S.WEO_PAGE, "note": "GDP-weighted DE FR IT ES" if c == "EUR" else None}
    cv = _safe("curve", lambda: fxrates.curve(c, date.today()), errors)
    if cv and cv["basis"]:
        x = min(cv["basis"], key=lambda z: abs(z[0] - 0.25))
        out["basis"] = {"bp": x[1], "years": x[0], "n": x[2], "date": x[3], "source": cv["families"]["OIS"]["source"] if c == "BRL" and "OIS" in cv["families"] else "DTCC SDR"}
    return {**out, "errors": errors, "fetched_at": now_iso()}


ROUTES_GET: list = [
    (r"^/api/fx/keydata/([A-Za-z]{3})$", h_keydata),
    (r"^/api/fxfc$", h_overview),
    (r"^/api/fxfc/ranking$", h_region),
    (r"^/api/fxfc/([A-Za-z]{6})$", h_detail),
    (r"^/api/fxfc/([A-Za-z]{6})/ranking$", h_ranking),
    (r"^/api/fxfm/([A-Za-z]{6})$", h_fxfm),
]
ROUTES_POST: list = []
