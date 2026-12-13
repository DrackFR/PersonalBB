"""RFR: global overnight / risk-free reference rate monitor and a money-market panel per country (BTMM-like).

Rates (each from its administrator or central bank, keyless; formats in sources/rfr_feeds.py):
  US   SOFR, EFFR, OBFR (NY Fed Markets API; EFFR rows also carry the FOMC target range)
  EA   €STR (ECB data portal), policy = deposit facility rate (step series of the ECB's changes)
  UK   SONIA, policy = Bank Rate (BoE IADB)
  JP   TONA (BoJ API, uncollateralized overnight call rate average); no keyless series of the policy target
  CH   SARON, policy = SNB policy rate (SNB data portal cube snbgwdzid)
  CA   CORRA, policy = target for the overnight rate (BoC Valet)
  BR   CDI (SGS 4389, annualized 252) and Selic over (SGS 1178), policy = Selic target (SGS 432)
  AU   AONIA: not available — the RBA's statistics tables refuse automated clients (HTTP 403); the row says so.

Per rate: last fixing and its date, changes in bp vs the previous fixing and the fixing on or before 1 week, 1 month,
3 months and 1 year back, the policy rate and the spread to it (US: to the top and the middle of the target range),
and compounded-in-arrears averages over 1, 3 and 6 months computed here (ratesmath.compounded_average: the N calendar
days ending the day after the latest fixing, each fixing applying until the next one, ACT/360 for SOFR/EFFR/OBFR/€STR/
SARON and ACT/365 for SONIA/TONA/CORRA; CDI and Selic: business-day product of (1 + r)^(1/252), annualized on 252).
SOFR also shows the NY Fed's published 30/90/180-day SOFR Averages (their window ends on the publication date) as a
cross-check. Every value is the published fixing; averages are computed (marked so).

Money-market panel (GET /api/rfr/mm): per country the policy rate, the overnight RFR, and 3-month / 2-year / 10-year
government rates from the curves the app already reads (US Treasury par, ECB AAA spot, MoF JGB par, BoE zero gilts,
B3 DI1 at 63/504/2520 DU, BoC benchmark bonds). Where a country has no free government 3-month or 2-year rate (UK,
Switzerland, Japan 3M, Canada 3M) the OIS rate of the same tenor from the DTCC swap prints (swapcurves.py) fills it,
marked "OIS" in `m3_src` / `y2_src`. Blank where nothing free exists.

Term rates (GET /api/rfr/term, BBAM): per currency and tenor (1W … 12M) — backward-looking compounded averages as
published (NY Fed SOFR averages 30/90/180 days, ECB compounded €STR 1W … 12M) or computed here (SONIA, TONA, SARON,
CORRA, CDI), forward-looking term OIS rates (the 1M … 12M OIS swap rates of the DTCC prints: the free equivalent of a
term RFR such as CME Term SOFR, which is licensed), EURIBOR monthly averages (ECB; daily fixings are EMMI's, not free)
and US Treasury bill coupon-equivalent yields. BSBY ceased in November 2024.
Bills (GET /api/rfr/bills, BBTI): US Treasury daily bill rates 4 … 52 weeks, bank discount and coupon-equivalent, with
changes and history. Emerging markets (GET /api/rfr/em, EMMR): BIS central-bank policy rates (daily) for 18 emerging
economies next to the OIS / swap rates of their currency from the DTCC prints (3M, 1Y, 2Y) and the spread of the 1-year
swap to the policy rate (what the market prices for the coming year, plus term premium).
Fixtures mode serves deterministic synthetic series (FIXTURE).
"""

import math
from datetime import date, timedelta

from . import config, fixtures, ratesmath
from .kvcache import cached
from .net import SourceError, now_iso
from .sources import rfr_feeds as F

TTL = 3 * 3600
COMPARE = {"1W": 7, "1M": 30, "3M": 91, "1Y": 365}
AVERAGES = {"1M": 30, "3M": 90, "6M": 180}
MAX_YEARS = 10

# id: (country, currency, pt name, en name, administrator, basis ("bd" = DU/252), policy id)
RATES = {
    "SOFR": ("US", "USD", "SOFR (financiamento com Treasuries)", "SOFR (Secured Overnight Financing Rate)", "NY Fed", 360, "FEDUP"),
    "EFFR": ("US", "USD", "Fed funds efetiva", "Effective federal funds rate", "NY Fed", 360, "FEDUP"),
    "OBFR": ("US", "USD", "OBFR (overnight bank funding)", "Overnight bank funding rate", "NY Fed", 360, "FEDUP"),
    "ESTR": ("EA", "EUR", "€STR", "€STR (euro short-term rate)", "ECB", 360, "DFR"),
    "SONIA": ("UK", "GBP", "SONIA", "SONIA (sterling overnight index average)", "Bank of England", 365, "BANKRATE"),
    "TONA": ("JP", "JPY", "TONA (call sem garantia)", "TONA (uncollateralized call rate)", "Bank of Japan", 365, None),
    "SARON": ("CH", "CHF", "SARON", "SARON (Swiss average rate overnight)", "SIX / SNB", 360, "SNB"),
    "CORRA": ("CA", "CAD", "CORRA", "CORRA (Canadian overnight repo rate average)", "Bank of Canada", 365, "BOCTARGET"),
    "CDI": ("BR", "BRL", "CDI (DI over)", "CDI (interbank deposit rate)", "B3 / BCB", "bd", "SELICMETA"),
    "SELIC": ("BR", "BRL", "Selic over", "Selic overnight rate", "BCB", "bd", "SELICMETA"),
    "AONIA": ("AU", "AUD", "AONIA (cash rate)", "AONIA (interbank overnight cash rate)", "RBA", 365, None),
}
POLICY = {"FEDUP": ("Fed funds (teto da meta)", "Fed funds (top of target)"), "DFR": ("Depósito BCE (DFR)", "ECB deposit facility"),
          "BANKRATE": ("Bank Rate", "Bank Rate"), "SNB": ("Juro básico do SNB", "SNB policy rate"),
          "BOCTARGET": ("Meta overnight BoC", "BoC overnight target"), "SELICMETA": ("Meta Selic", "Selic target")}
COUNTRIES = {"US": ("Estados Unidos", "United States"), "EA": ("Zona do euro", "Euro area"), "UK": ("Reino Unido", "United Kingdom"),
             "JP": ("Japão", "Japan"), "CH": ("Suíça", "Switzerland"), "CA": ("Canadá", "Canada"), "BR": ("Brasil", "Brazil"),
             "AU": ("Austrália", "Australia")}
SOURCE_PAGE = {"SOFR": F.NYFED_PAGE, "EFFR": F.NYFED_PAGE, "OBFR": F.NYFED_PAGE, "ESTR": F.ECB_PAGE, "SONIA": F.BOE_PAGE,
               "TONA": F.BOJ_PAGE, "SARON": F.SNB_PAGE, "CORRA": F.BOC_PAGE, "CDI": "https://www3.bcb.gov.br/sgspub/",
               "SELIC": "https://www3.bcb.gov.br/sgspub/", "AONIA": F.RBA_PAGE}
UNAVAILABLE = {"AONIA": {"pt": "Sem fonte gratuita automática: as tabelas do RBA recusam clientes automáticos (HTTP 403).",
                         "en": "No free automated source: the RBA statistics tables refuse automated clients (HTTP 403)."}}


# ------------------------------------------------------------------ pure helpers

def on_or_before(points: list[tuple[str, float]], day: str) -> tuple[str, float] | None:
    lo, hi = 0, len(points)
    while lo < hi:
        mid = (lo + hi) // 2
        if points[mid][0] <= day:
            lo = mid + 1
        else:
            hi = mid
    return points[lo - 1] if lo else None


def step_value(changes: list[tuple[str, float]], day: str) -> float | None:
    """Value of a step series (rows = dates of change) in force on `day`."""
    p = on_or_before(changes, day)
    return p[1] if p else None


def summarize(points: list[tuple[str, float]], basis, policy: list[tuple[str, float]] | None = None,
              policy_is_steps: bool = False) -> dict:
    """Last, Δ bp vs previous / COMPARE, compounded averages, policy and spread for one rate series (sorted, %)."""
    pts = [(d, v) for d, v in points if v is not None and math.isfinite(v)]
    if not pts:
        return {"date": None, "last": None}
    day, last = pts[-1]
    out = {"date": day, "last": last, "prev_date": pts[-2][0] if len(pts) > 1 else None,
           "d1D": (last - pts[-2][1]) * 100 if len(pts) > 1 else None}
    ref = date.fromisoformat(day)
    for k, n in COMPARE.items():
        old = on_or_before(pts, (ref - timedelta(days=n)).isoformat())
        out[f"d{k}"] = (last - old[1]) * 100 if old and old[0] < day else None
    end = (ref + timedelta(days=1)).isoformat()
    for k, n in AVERAGES.items():
        start = (ref + timedelta(days=1 - n)).isoformat()
        if basis == "bd":
            a = ratesmath.compounded_bd(pts, start, end) if pts[0][0] <= start else None
        else:
            a = ratesmath.compounded_average(pts, start, end, basis)
        out[f"avg{k}"] = a["rate"] if a else None
    pol = None
    if policy:
        pol = step_value(policy, day) if policy_is_steps else (on_or_before(policy, day) or (None, None))[1]
    out["policy"] = pol
    out["spread_bp"] = (last - pol) * 100 if pol is not None else None
    return out


def history_rows(points: list[tuple[str, float]], years: int) -> list[dict]:
    cut = (date.today() - timedelta(days=365 * years)).isoformat()
    return [{"date": d, "value": v} for d, v in points if d >= cut]


# ------------------------------------------------------------------ fetch

def _start(years: int) -> date:
    return date.today() - timedelta(days=365 * years + 200)  # +200 days: the 6-month average of the window's first day


def _synthetic(rid: str, years: int) -> list[tuple[str, float]]:
    base = {"SOFR": 3.95, "EFFR": 3.90, "OBFR": 3.89, "ESTR": 2.44, "SONIA": 3.98, "TONA": 1.22, "SARON": -0.04,
            "CORRA": 2.75, "CDI": 14.90, "SELIC": 15.00}.get(rid, 3.0)
    out, d = [], _start(years)
    i = 0
    while d <= date.today():
        if d.weekday() < 5:
            out.append((d.isoformat(), round(base + 0.25 * math.sin(i / 90.0), 4)))
            i += 1
        d += timedelta(days=1)
    return out


def _sgs(code: str, years: int) -> list[tuple[str, float]]:
    from .sources import bcb
    s = bcb.series(code, years + 1)
    if s.get("error") and not s.get("obs"):
        raise SourceError("BCB SGS", s["error"])
    return [(o["date"], o["value"]) for o in s["obs"] if o.get("value") is not None]


def _fetch(rid: str, years: int) -> dict:
    """{"points": [(day, %)], "policy": [...], "policy_steps": bool, "extra": {...}} for one rate."""
    start = _start(years)
    if rid in ("SOFR", "EFFR", "OBFR"):
        rows = F.nyfed(rid, int(260 * (years + 0.6)))
        out = {"points": [(r["date"], r["rate"]) for r in rows if r["rate"] is not None], "policy": None, "policy_steps": False}
        if rid == "EFFR":
            out["policy"] = [(r["date"], r["target_to"]) for r in rows if r["target_to"] is not None]
            out["target_from"] = [(r["date"], r["target_from"]) for r in rows if r["target_from"] is not None]
        return out
    if rid == "ESTR":
        return {"points": F.ecb(F.ECB_ESTR, start), "policy": F.ecb_dfr_changes(), "policy_steps": True}
    if rid == "SONIA":
        got = F.boe(["IUDSOIA", "IUDBEDR"], start)
        return {"points": got.get("IUDSOIA", []), "policy": got.get("IUDBEDR", []), "policy_steps": False}
    if rid == "TONA":
        return {"points": F.boj("FM01", "STRDCLUCON", start), "policy": None, "policy_steps": False}
    if rid == "SARON":
        got = F.snb("snbgwdzid", start)
        return {"points": got.get("SARON", []), "policy": got.get("LZ", []), "policy_steps": False}
    if rid == "CORRA":
        return {"points": F.boc("AVG.INTWO", start), "policy": F.boc("V39079", start), "policy_steps": False}
    if rid in ("CDI", "SELIC"):
        return {"points": _sgs("4389" if rid == "CDI" else "1178", years), "policy": _sgs("432", years), "policy_steps": False}
    raise LookupError(rid)


def series(rid: str, years: int = 2) -> dict:
    """Cached fetch of one rate (lists of [day, value] after the JSON round trip become tuples here)."""
    if config.MODE == "fixtures":
        pts = _synthetic(rid, years)
        pol = {"US": 4.25, "EA": 2.5, "UK": 4.0, "CH": 0.0, "CA": 2.75, "BR": 15.0}.get(RATES[rid][0])
        return {"points": pts, "policy": [(pts[0][0], pol)] if pol is not None else None, "policy_steps": True,
                "ingested_at": None, "stale": False, "source": fixtures.SOURCE}
    data, ing, stale = cached(f"rfr:{rid}:{years}", TTL, lambda: _fetch(rid, years))
    conv = {k: [tuple(p) for p in v] if isinstance(v, list) else v for k, v in data.items()}
    return {**conv, "ingested_at": ing, "stale": stale, "source": RATES[rid][4]}


def _sofr_published() -> dict | None:
    if config.MODE == "fixtures":
        return None
    rows, _, _ = cached("rfr:SOFRAI", TTL, lambda: F.nyfed("SOFRAI", 5))
    if not rows:
        return None
    r = rows[-1]
    return {"date": r["date"], "avg1M": r["avg30"], "avg3M": r["avg90"], "avg6M": r["avg180"], "index": r["index"]}


def row(rid: str, years: int = 2) -> dict:
    country, ccy, pt, en, admin, basis, pol_id = RATES[rid]
    base = {"id": rid, "country": country, "country_name": list(COUNTRIES[country]), "currency": ccy, "name": [pt, en],
            "admin": admin, "basis": "DU/252" if basis == "bd" else f"ACT/{basis}", "url": SOURCE_PAGE[rid],
            "policy_name": list(POLICY[pol_id]) if pol_id else None}
    if rid in UNAVAILABLE:
        return {**base, "available": False, "note": UNAVAILABLE[rid], "date": None, "last": None}
    s = series(rid, years)
    out = {**base, "available": True, **summarize(s["points"], basis, s.get("policy"), s.get("policy_steps", False)),
           "ingested_at": s.get("ingested_at"), "stale": s.get("stale"), "source": s.get("source")}
    if rid == "EFFR" and s.get("target_from"):
        lo = on_or_before(s["target_from"], out["date"]) if out.get("date") else None
        out["target_from"] = lo[1] if lo else None
        out["target_to"] = out.get("policy")
    if rid in ("SOFR", "EFFR", "OBFR") and s.get("policy") is None:
        try:  # the policy range comes with EFFR
            e = series("EFFR", years)
            out["policy"] = step_value(e["policy"], out["date"]) if e.get("policy_steps") else \
                (on_or_before(e.get("policy") or [], out["date"]) or (None, None))[1]
            out["spread_bp"] = (out["last"] - out["policy"]) * 100 if out["policy"] is not None and out["last"] is not None else None
        except (SourceError, LookupError):
            pass
    if rid == "SOFR":
        try:
            out["published"] = _sofr_published()
        except SourceError:
            out["published"] = None
    if rid == "TONA":
        out["note"] = {"pt": "Sem série gratuita da meta do BoJ; spread à política em branco.",
                       "en": "No free series of the BoJ target; spread to policy left blank."}
    return out


def h_rfr(q):
    want = [x.strip().upper() for x in (q.get("ids") or "").split(",") if x.strip()] or list(RATES)
    bad = [x for x in want if x not in RATES]
    if bad:
        raise ValueError(f"ids: {', '.join(RATES)}")
    rows, errors = [], {}
    for rid in want:
        try:
            rows.append(row(rid))
        except (SourceError, LookupError, ValueError, KeyError, TypeError) as e:
            country, ccy, pt, en, admin, basis, _ = RATES[rid]
            errors[rid] = str(e)
            rows.append({"id": rid, "country": country, "country_name": list(COUNTRIES[country]), "currency": ccy,
                         "name": [pt, en], "admin": admin, "available": False, "error": str(e), "date": None, "last": None})
    return {"rows": rows, "errors": errors, "fetched_at": now_iso(), "fixture": config.MODE == "fixtures",
            "method": {"pt": "Médias compostas calculadas aqui (in arrears, janela de N dias corridos até o dia seguinte ao último fixing).",
                       "en": "Compounded averages computed here (in arrears, N calendar days ending the day after the latest fixing)."}}


def h_rfr_history(q):
    rid = (q.get("id") or "SOFR").upper()
    if rid not in RATES or rid in UNAVAILABLE:
        raise ValueError(f"id: {', '.join(r for r in RATES if r not in UNAVAILABLE)}")
    try:
        years = max(1, min(MAX_YEARS, int(q.get("years") or 2)))
    except ValueError:
        raise ValueError("years: inteiro de 1 a 10 / years: integer from 1 to 10") from None
    s = series(rid, years)
    pol = s.get("policy") or []
    pts = history_rows(s["points"], years)
    policy_line = [{"date": p["date"], "value": step_value(pol, p["date"]) if s.get("policy_steps") else
                    (on_or_before(pol, p["date"]) or (None, None))[1]} for p in pts] if pol else []
    return {"id": rid, "name": list(RATES[rid][2:4]), "years": years, "points": pts, "policy": policy_line,
            "source": s.get("source"), "url": SOURCE_PAGE[rid], "ingested_at": s.get("ingested_at"), "stale": s.get("stale"),
            "fixture": config.MODE == "fixtures"}


# ------------------------------------------------------------------ money-market panel

def _tenor(t: dict, years: float) -> float | None:
    p = next((x for x in t.get("tenors") or [] if x.get("years") == years), None)
    return p["now"] if p else None


def _mm_rows(rfr_rows: dict) -> tuple[list[dict], dict]:
    from . import curves, futures
    from .sources import jgb_boe
    errors: dict[str, str] = {}
    out = []

    def base(country, on_id):
        r = rfr_rows.get(on_id) or {}
        return {"country": country, "country_name": list(COUNTRIES[country]), "overnight_id": on_id,
                "overnight": r.get("last"), "overnight_date": r.get("date"), "policy": r.get("policy"),
                "policy_name": r.get("policy_name"), "m3": None, "y2": None, "y10": None, "curve": None, "curve_date": None}

    def guard(name, fn):
        try:
            fn()
        except (SourceError, LookupError, ValueError, KeyError, TypeError) as e:
            errors[name] = str(e)

    us, ea, uk, jp, br, ca, ch = (base("US", "SOFR"), base("EA", "ESTR"), base("UK", "SONIA"), base("JP", "TONA"),
                                  base("BR", "CDI"), base("CA", "CORRA"), base("CH", "SARON"))

    def f_us():
        c = curves.h_curve({}, "US")
        us.update(m3=_tenor(c, 0.25), y2=_tenor(c, 2), y10=_tenor(c, 10), curve="Treasury par", curve_date=c.get("date"))

    def f_ea():
        c = curves.h_curve({"issuers": "A"}, "EU")
        ea.update(m3=_tenor(c, 0.25), y2=_tenor(c, 2), y10=_tenor(c, 10), curve="ECB AAA spot", curve_date=c.get("date"))

    def f_jp():
        if config.MODE == "fixtures":
            return
        data, _, _ = cached("curve:jgb", curves.TTL, jgb_boe.jgb)
        t = curves.compare_table(data["tenors"], data["rows"])
        jp.update(y2=_tenor(t, 2), y10=_tenor(t, 10), curve="MoF JGB par", curve_date=t.get("date"))

    def f_uk():
        if config.MODE == "fixtures":
            return
        data, _, _ = cached("curve:boe", curves.TTL, jgb_boe.gilts)
        t = curves.compare_table(data["tenors"], data["rows"])
        uk.update(y10=_tenor(t, 10), curve="BoE zero gilts", curve_date=t.get("date"))

    def f_br():
        c = curves.br_curve()
        vs = [(r["du"], r["rate"] / 100) for r in c["di"]]

        def at(du):
            v = futures.interp_flat_forward(vs, du)
            return v * 100 if v is not None else None
        br.update(m3=at(63), y2=at(504), y10=at(2520), curve="B3 DI1 (63/504/2520 DU)", curve_date=c.get("date"))

    def f_ca():
        if config.MODE == "fixtures":
            return
        start = date.today() - timedelta(days=20)
        two, _, _ = cached("rfr:boc:2y", TTL, lambda: F.boc("BD.CDN.2YR.DQ.YLD", start))
        ten, _, _ = cached("rfr:boc:10y", TTL, lambda: F.boc("BD.CDN.10YR.DQ.YLD", start))
        ca.update(y2=two[-1][1] if two else None, y10=ten[-1][1] if ten else None, curve="BoC benchmark (CanDeal, referência)",
                  curve_date=two[-1][0] if two else None)

    for name, fn in (("US", f_us), ("EA", f_ea), ("JP", f_jp), ("UK", f_uk), ("BR", f_br), ("CA", f_ca)):
        guard(name, fn)
    out = [us, ea, uk, jp, ch, ca, br]

    def f_ois():
        from . import swapcurves
        s = swapcurves.latest()
        for r, cid in ((uk, "GBP-SONIA"), (ch, "CHF-SARON"), (jp, "JPY-TONA"), (ca, "CAD-CORRA"), (ea, "EUR-ESTR"), (us, "USD-SOFR")):
            cur = (s.get("curves") or {}).get(cid) or {}
            for key, ten in (("m3", "3M"), ("y2", "2Y")):
                if r[key] is None and (cur.get(ten) or {}).get("rate") is not None:
                    r[key], r[f"{key}_src"] = cur[ten]["rate"], f"OIS {cid} (DTCC {s['date']})"
    guard("OIS", f_ois)
    for r in (ch, ca, jp, uk):  # no 3M OIS print: the compounded overnight rate of the last 3 months (backward, calc)
        o = rfr_rows.get(r["overnight_id"]) or {}
        if r["m3"] is None and o.get("avg3M") is not None:
            r["m3"], r["m3_src"] = o["avg3M"], f"{r['overnight_id']} composta 3M, passado / compounded 3M, backward (calc)"
    for r in out:
        r["slope_2s10s_bp"] = (r["y10"] - r["y2"]) * 100 if r["y10"] is not None and r["y2"] is not None else None
        r["on_vs_policy_bp"] = (r["overnight"] - r["policy"]) * 100 if r["overnight"] is not None and r["policy"] is not None else None
    return out, errors


def h_mm(q):
    r = h_rfr({})
    by_id = {x["id"]: x for x in r["rows"]}
    rows, errors = _mm_rows(by_id)
    return {"rows": rows, "errors": {**r["errors"], **errors}, "fetched_at": now_iso(), "fixture": config.MODE == "fixtures",
            "note": {"pt": "3M/2A/10A: curvas soberanas que o app já lê (par, spot ou DI1, conforme a coluna 'curva'); sem série soberana gratuita, "
                           "o 3M/2A vem da curva OIS dos negócios DTCC (marcado OIS); em branco sem nada gratuito.",
                     "en": "3M/2Y/10Y: sovereign curves the app already reads (par, spot or DI1, per the 'curve' column); without a free sovereign "
                           "series the 3M/2Y comes from the OIS curve of the DTCC prints (marked OIS); blank when nothing free exists."}}


# ------------------------------------------------------------------ term rates (BBAM)

TERMS = ["1W", "1M", "3M", "6M", "12M"]
OIS_TERM = {"1W": "1W", "1M": "1M", "3M": "3M", "6M": "6M", "12M": "1Y"}
OIS_OF = {"SOFR": "USD-SOFR", "EFFR": "USD-FF", "ESTR": "EUR-ESTR", "SONIA": "GBP-SONIA", "TONA": "JPY-TONA", "SARON": "CHF-SARON",
          "CORRA": "CAD-CORRA", "CDI": "BRL-CDI"}


def _term_fixture() -> list[dict]:
    today = date.today().isoformat()
    out = []
    for rid in ("SOFR", "ESTR", "SONIA"):
        base = {"SOFR": 3.95, "ESTR": 2.44, "SONIA": 3.98}[rid]
        out.append({"ccy": RATES[rid][1], "index": rid, "kind": "backward_published" if rid != "SONIA" else "backward_computed",
                    "date": today, "rates": {k: round(base + 0.01 * i, 4) for i, k in enumerate(TERMS)}, "source": fixtures.SOURCE})
        out.append({"ccy": RATES[rid][1], "index": rid, "kind": "forward_ois", "date": today,
                    "rates": {k: round(base + 0.05 * i, 4) for i, k in enumerate(TERMS)}, "source": fixtures.SOURCE})
    out.append({"ccy": "EUR", "index": "EURIBOR", "kind": "ibor_monthly", "date": today[:7],
                "rates": {"1M": 2.47, "3M": 2.79, "6M": 3.03, "12M": 3.31}, "source": fixtures.SOURCE})
    out.append({"ccy": "USD", "index": "T-BILL", "kind": "bill", "date": today,
                "rates": {"1M": 4.18, "3M": 4.36, "6M": 4.56, "12M": 4.68}, "source": fixtures.SOURCE})
    return out


def term_rows(errors: dict) -> list[dict]:
    if config.MODE == "fixtures":
        return _term_fixture()
    from . import swapcurves
    out = []
    by_id = {}
    for rid in ("SOFR", "ESTR", "SONIA", "TONA", "SARON", "CORRA", "CDI"):
        try:
            by_id[rid] = row(rid)
        except (SourceError, LookupError, ValueError, KeyError, TypeError) as e:
            errors[rid] = str(e)
    # backward-looking: published where the administrator publishes, else computed here (avg1M/3M/6M)
    pub = (by_id.get("SOFR") or {}).get("published")
    if pub:
        out.append({"ccy": "USD", "index": "SOFR", "kind": "backward_published", "date": pub["date"],
                    "rates": {"1M": pub["avg1M"], "3M": pub["avg3M"], "6M": pub["avg6M"]}, "source": "NY Fed (SOFR Averages)",
                    "url": F.NYFED_PAGE})
    try:
        e, _, _ = cached("rfr:estr_avg", TTL, lambda: F.ecb_estr_averages(date.today() - timedelta(days=20)))
        last = {k: v[-1] for k, v in e.items() if v}
        if last:
            out.append({"ccy": "EUR", "index": "ESTR", "kind": "backward_published", "date": max(d for d, _ in last.values()),
                        "rates": {k: v[1] for k, v in last.items()}, "source": "ECB (compounded €STR average rates)", "url": F.ECB_PAGE})
    except SourceError as ex:
        errors["ESTR avg"] = str(ex)
    for rid in ("SONIA", "TONA", "SARON", "CORRA", "CDI"):
        r = by_id.get(rid)
        if r and r.get("date"):
            out.append({"ccy": RATES[rid][1], "index": rid, "kind": "backward_computed", "date": r["date"],
                        "rates": {"1M": r.get("avg1M"), "3M": r.get("avg3M"), "6M": r.get("avg6M")}, "source": f"{RATES[rid][4]} (calculado / computed)",
                        "url": SOURCE_PAGE[rid]})
    # forward-looking: term OIS from the DTCC prints
    try:
        s = swapcurves.latest()
        for rid, cid in OIS_OF.items():
            cur = (s.get("curves") or {}).get(cid) or {}
            rates = {k: (cur.get(t) or {}).get("rate") for k, t in OIS_TERM.items()}
            if any(v is not None for v in rates.values()):
                out.append({"ccy": swapcurves.CURVES[cid][2], "index": rid, "kind": "forward_ois", "date": s["date"], "rates": rates,
                            "n": {k: (cur.get(t) or {}).get("n") for k, t in OIS_TERM.items()}, "source": swapcurves.SOURCE, "url": swapcurves.URL})
    except (SourceError, LookupError) as ex:
        errors["OIS"] = str(ex)
    try:
        eb, _, _ = cached("rfr:euribor_m", TTL * 4, lambda: F.ecb_euribor_monthly(date.today() - timedelta(days=120)))
        last = {k: v[-1] for k, v in eb.items() if v}
        if last:
            out.append({"ccy": "EUR", "index": "EURIBOR", "kind": "ibor_monthly", "date": max(d for d, _ in last.values()),
                        "rates": {k: v[1] for k, v in last.items()}, "source": "ECB (EMMI EURIBOR, média mensal / monthly average)", "url": F.ECB_PAGE})
    except SourceError as ex:
        errors["EURIBOR"] = str(ex)
    try:
        b = bills_table(1)
        day = list(b["rows"])[-1]
        rec = b["rows"][day]
        out.append({"ccy": "USD", "index": "T-BILL", "kind": "bill", "date": day,
                    "rates": {"1M": (rec.get(4) or {}).get("coupon_eq"), "3M": (rec.get(13) or {}).get("coupon_eq"),
                              "6M": (rec.get(26) or {}).get("coupon_eq"), "12M": (rec.get(52) or {}).get("coupon_eq")},
                    "source": "US Treasury (coupon equivalent)", "url": F.UST_BILLS_PAGE})
    except (SourceError, LookupError, IndexError) as ex:
        errors["T-BILL"] = str(ex)
    return out


TERM_KINDS = {"backward_published": ("Média composta publicada (passado)", "Published compounded average (backward)"),
              "backward_computed": ("Média composta calculada (passado)", "Computed compounded average (backward)"),
              "forward_ois": ("OIS a termo (futuro, negócios DTCC)", "Term OIS (forward-looking, DTCC prints)"),
              "ibor_monthly": ("IBOR, média mensal", "IBOR, monthly average"),
              "bill": ("T-bill (rendimento equivalente)", "T-bill (coupon equivalent)")}


def h_term(q):
    errors: dict[str, str] = {}
    rows = term_rows(errors)
    return {"tenors": TERMS, "rows": rows, "kinds": {k: list(v) for k, v in TERM_KINDS.items()}, "errors": errors,
            "fetched_at": now_iso(), "fixture": config.MODE == "fixtures",
            "note": {"pt": "Taxas a termo gratuitas: médias compostas (para trás) e swaps OIS negociados (para frente). Term SOFR (CME) é "
                           "licenciado e BSBY foi descontinuado (nov/2024); o OIS de 1M/3M/6M/12M é o equivalente aberto.",
                     "en": "Free term rates: compounded averages (backward-looking) and traded OIS swaps (forward-looking). CME Term SOFR is "
                           "licensed and BSBY ceased (Nov 2024); the 1M/3M/6M/12M OIS is the open equivalent."}}


# ------------------------------------------------------------------ T-bills (BBTI)

def _bills_fixture(years: int) -> dict:
    rows, d, i = {}, date.today() - timedelta(days=365 * years), 0
    while d <= date.today():
        if d.weekday() < 5:
            rows[d.isoformat()] = {w: {"discount": round(4.0 + 0.004 * w + 0.05 * math.sin(i / 40), 2),
                                       "coupon_eq": round(4.08 + 0.006 * w + 0.05 * math.sin(i / 40), 2)} for w in (4, 6, 8, 13, 17, 26, 52)}
            i += 1
        d += timedelta(days=1)
    return {"weeks": [4, 6, 8, 13, 17, 26, 52], "rows": rows}


def bills_table(years: int) -> dict:
    if config.MODE == "fixtures":
        return _bills_fixture(years)
    y0 = date.today().year
    weeks, rows = set(), {}
    for y in range(y0 - years, y0 + 1):  # one calendar year more than asked: the 1-year change needs it
        data, _, _ = cached(f"rfr:bills:{y}", TTL if y == y0 else 30 * 86400, lambda y=y: F.ust_bills(y))
        weeks |= set(data["weeks"])
        rows.update({d: {int(k): v for k, v in rec.items()} for d, rec in data["rows"].items()})
    if not rows:
        raise LookupError("US Treasury: sem taxas de bills / no bill rates")
    return {"weeks": sorted(weeks), "rows": dict(sorted(rows.items()))}


def h_bills(q):
    try:
        years = max(1, min(5, int(q.get("years") or 1)))
    except ValueError:
        raise ValueError("years: inteiro de 1 a 5 / years: integer from 1 to 5") from None
    t = bills_table(years)
    days = list(t["rows"])
    day = days[-1]
    now = t["rows"][day]
    out = []
    for w in t["weeks"]:
        cur = now.get(w) or {}
        r = {"weeks": w, "discount": cur.get("discount"), "coupon_eq": cur.get("coupon_eq")}
        pts = [(d, (t["rows"][d].get(w) or {}).get("coupon_eq")) for d in days]
        pts = [(d, v) for d, v in pts if v is not None]
        for k, nd in (("d1D", 1), ("d1W", 7), ("d1M", 30), ("d1Y", 365)):
            old = on_or_before(pts, (date.fromisoformat(day) - timedelta(days=nd)).isoformat()) if nd > 1 else (pts[-2] if len(pts) > 1 else None)
            r[k] = (r["coupon_eq"] - old[1]) * 100 if old and r["coupon_eq"] is not None and old[0] < day else None
        out.append(r)
    cut = (date.today() - timedelta(days=365 * years)).isoformat()
    hist = {str(w): [{"date": d, "value": (t["rows"][d].get(w) or {}).get("coupon_eq")} for d in days if d >= cut] for w in (4, 13, 26, 52)}
    return {"date": day, "rows": out, "history": hist, "years": years, "source": "US Treasury" if config.MODE != "fixtures" else fixtures.SOURCE,
            "url": F.UST_BILLS_PAGE, "fixture": config.MODE == "fixtures", "fetched_at": now_iso(),
            "note": {"pt": "Taxas de fechamento (bids) do Treasury; desconto bancário (ACT/360) e rendimento equivalente (base de cupom). "
                           "Leilões e resultados em AUCT.",
                     "en": "Treasury closing (bid) rates; bank discount (ACT/360) and coupon-equivalent yield. Auctions and results in AUCT."}}


# ------------------------------------------------------------------ emerging markets (EMMR)

EM = [("MX", "MXN-TIIE"), ("BR", "BRL-CDI"), ("CL", "CLP-CAMARA"), ("CO", "COP-IBR"), ("PE", None), ("ZA", "ZAR-ZARONIA"),
      ("IN", "INR-MIBOR"), ("KR", "KRW-CD"), ("TH", "THB-THOR"), ("MY", "MYR-KLIBOR"), ("ID", None), ("PH", None),
      ("CN", "CNY-REPO"), ("HK", "HKD-HIBOR"), ("PL", "PLN-WIBOR"), ("CZ", "CZK-PRIBOR"), ("HU", "HUF-BUBOR"), ("IL", "ILS-SHIR"),
      ("TR", None)]
EM_NAMES = {"MX": ("México", "Mexico"), "BR": ("Brasil", "Brazil"), "CL": ("Chile", "Chile"), "CO": ("Colômbia", "Colombia"),
            "PE": ("Peru", "Peru"), "ZA": ("África do Sul", "South Africa"), "IN": ("Índia", "India"), "KR": ("Coreia do Sul", "South Korea"),
            "TH": ("Tailândia", "Thailand"), "MY": ("Malásia", "Malaysia"), "ID": ("Indonésia", "Indonesia"), "PH": ("Filipinas", "Philippines"),
            "CN": ("China", "China"), "HK": ("Hong Kong", "Hong Kong"), "PL": ("Polônia", "Poland"), "CZ": ("Tchéquia", "Czechia"),
            "HU": ("Hungria", "Hungary"), "IL": ("Israel", "Israel"), "TR": ("Turquia", "Türkiye")}


def _policy_bis(iso: str) -> tuple[str | None, float | None, float | None]:
    """(date, last, change in bp over the last 12 months) of the BIS daily policy rate."""
    from .sources import bis
    s = bis.series(f"WS_CBPOL.D.{iso}", 2)
    obs = [(o["date"], o["value"]) for o in s.get("obs") or [] if o.get("value") is not None]
    if not obs:
        return None, None, None
    day, last = obs[-1]
    old = on_or_before(obs, (date.fromisoformat(day) - timedelta(days=365)).isoformat())
    return day, last, (last - old[1]) * 100 if old else None


def _em_policies(errors: dict) -> dict:
    """{iso: (date, rate, 1y change bp)} for the EM list, fetched in parallel and cached for TTL."""
    from concurrent.futures import ThreadPoolExecutor
    from . import admission

    def one(iso):
        try:
            return iso, _policy_bis(iso), None
        except (SourceError, LookupError, ValueError, KeyError, TypeError) as e:
            return iso, None, str(e)

    def load():
        with ThreadPoolExecutor(max_workers=6) as pool:
            res = list(pool.map(admission.carry(one), [iso for iso, _ in EM]))
        got = {iso: list(v) for iso, v, _ in res if v}
        errs = {iso: e for iso, _, e in res if e}
        if not got:
            raise SourceError("BIS", "; ".join(errs.values())[:300] or "sem dados / no data")
        return {"rates": got, "errors": errs}
    try:
        data, _, _ = cached("rfr:em_policy", TTL, load)
    except SourceError as e:
        errors["BIS"] = str(e)
        return {}
    errors.update(data.get("errors") or {})
    return {k: tuple(v) for k, v in data["rates"].items()}


def h_em(q):
    errors: dict[str, str] = {}
    sess = None
    if config.MODE == "fixtures":
        from . import swapcurves
        sess = swapcurves.latest()
    else:
        try:
            from . import swapcurves
            sess = swapcurves.latest()
        except (SourceError, LookupError) as e:
            errors["DTCC"] = str(e)
    policies = {} if config.MODE == "fixtures" else _em_policies(errors)
    out = []
    for iso, cid in EM:
        r = {"country": iso, "name": list(EM_NAMES[iso]), "curve": cid, "policy": None, "policy_date": None, "policy_chg_1y_bp": None,
             "m3": None, "y1": None, "y2": None, "n": {}}
        if config.MODE == "fixtures":
            r.update(policy=6.0 + len(iso) * 0.1, policy_date=date.today().isoformat(), policy_chg_1y_bp=-50.0)
        elif iso in policies:
            r["policy_date"], r["policy"], r["policy_chg_1y_bp"] = policies[iso]
        cur = ((sess or {}).get("curves") or {}).get(cid) or {} if cid else {}
        for key, ten in (("m3", "3M"), ("y1", "1Y"), ("y2", "2Y")):
            v = cur.get(ten) or {}
            r[key], r["n"][key] = v.get("rate"), v.get("n")
        r["y1_vs_policy_bp"] = (r["y1"] - r["policy"]) * 100 if r["y1"] is not None and r["policy"] is not None else None
        r["slope_2y_3m_bp"] = (r["y2"] - r["m3"]) * 100 if r["y2"] is not None and r["m3"] is not None else None
        out.append(r)
    return {"rows": out, "errors": errors, "swap_date": (sess or {}).get("date"), "fetched_at": now_iso(), "fixture": config.MODE == "fixtures",
            "source": "BIS (policy rates) · DTCC SDR (swaps)",
            "note": {"pt": "Juro de política: BIS (diário, último disponível). 3M/1A/2A: swaps OIS ou IBOR da moeda negociados no repositório "
                           "DTCC (mediana dos últimos negócios; sem negócio = em branco). 1A − política ≈ altas (+) ou cortes (−) precificados em 12 meses, "
                           "mais prêmio de prazo e base IBOR quando o índice não é overnight.",
                     "en": "Policy rate: BIS (daily, latest available). 3M/1Y/2Y: the currency's OIS or IBOR swaps traded on the DTCC "
                           "repository (median of the last prints; no print = blank). 1Y − policy ≈ hikes (+) or cuts (−) priced over 12 months, "
                           "plus term premium and IBOR basis when the index is not overnight."}}


ROUTES_GET = [
    (r"^/api/rfr/term$", h_term),
    (r"^/api/rfr/bills$", h_bills),
    (r"^/api/rfr/em$", h_em),
    (r"^/api/rfr$", h_rfr),
    (r"^/api/rfr/history$", h_rfr_history),
    (r"^/api/rfr/mm$", h_mm),
]
