"""ILBE: inflation breakevens — US (Treasury nominal vs TIPS real par curves), Brazil (B3 DI × pré vs DI × IPCA swaps and
Tesouro IPCA+ titles), with history. Euro area: no free real (linker) curve — said so.

US   Treasury daily par yield curves, nominal and real (TIPS), official CSVs (sources/ust.py). At the tenors both have
     (5, 7, 10, 20, 30 years): breakeven = nominal − real (market convention, in % points) and the Fisher breakeven
     (1 + n) / (1 + r) − 1. 5y5y forward breakeven ≈ ((1 + b10)^10 / (1 + b5)^5)^(1/5) − 1 on the Fisher breakevens
     (par yields used as if zero rates: an approximation, flagged). History of the 5, 10 and 30-year breakevens.
BR   (1) B3 "Taxas de Mercado para Swaps" (the SWAP screen's file): PRE (DI × pré) and DIC (DI × IPCA, real) at
     standard calendar-day tenors; implied inflation = Fisher of the two at the same tenor (swaps.table). History: one
     session per week/month, each session's file kept forever in the kv cache; a call downloads at most BACKFILL missing
     files (the answer says how many are still pending).
     (2) Tesouro IPCA+ titles (NTN-B with semiannual coupons and NTN-B Principal) from Tesouro Transparente (keyless):
     the latest buy rate (real), the pré swap rate at the title's maturity (calendar days, flat-forward on DU) and the
     implied inflation, plus duration from bonds.price (DU/252, % of VNA). Coupon titles are compared with a zero-coupon
     swap rate — the usual simplification; the gap is small next to the inflation-risk and liquidity premia it carries.
EU   ECB publishes nominal government curves only; inflation-linked swap and linker yields are not free → unavailable.
"""

from datetime import date, timedelta

from . import bonds, config, curves, store, swaps
from .calendar_br import business_days, is_business_day
from .net import SourceError, now_iso
from .sources import tesouro_transparente as tt
from .sources import ust

US_TENORS = (5, 7, 10, 20, 30)
HIST_TENORS = (5, 10, 30)
BACKFILL = 8
BR_HIST_TENORS = (360, 720, 1080, 1800, 3600)


# ------------------------------------------------------------------ pure

def fisher(nominal: float | None, real: float | None) -> float | None:
    if nominal is None or real is None:
        return None
    return ((1 + nominal / 100) / (1 + real / 100) - 1) * 100


def fwd_breakeven(b_short: float | None, t_short: float, b_long: float | None, t_long: float) -> float | None:
    """Forward breakeven between t_short and t_long from two (annual) breakevens in %."""
    if b_short is None or b_long is None or t_long <= t_short:
        return None
    g = (1 + b_long / 100) ** t_long / (1 + b_short / 100) ** t_short
    return (g ** (1 / (t_long - t_short)) - 1) * 100


def us_rows(nominal: dict, real: dict, day: str) -> list[dict]:
    """nominal/real: {"tenors": [[label, years]], "rows": {date: [...]}} → breakevens at the common tenors on `day`
    (the real curve on or before `day`)."""
    rdates = sorted(real["rows"])
    rday = curves.on_or_before(rdates, day)
    nidx = {y: i for i, (_, y) in enumerate(nominal["tenors"])}
    ridx = {y: i for i, (_, y) in enumerate(real["tenors"])}
    out = []
    for y in US_TENORS:
        if y not in nidx or y not in ridx:
            continue
        n = nominal["rows"][day][nidx[y]]
        r = real["rows"][rday][ridx[y]] if rday else None
        out.append({"years": y, "nominal": n, "real": r, "bei": n - r if n is not None and r is not None else None,
                    "bei_fisher": fisher(n, r)})
    return out


def us_history(nominal: dict, real: dict, cut: str) -> dict[str, list[dict]]:
    nidx = {y: i for i, (_, y) in enumerate(nominal["tenors"])}
    ridx = {y: i for i, (_, y) in enumerate(real["tenors"])}
    out: dict[str, list[dict]] = {str(y): [] for y in HIST_TENORS}
    for d in sorted(nominal["rows"]):
        if d < cut or d not in real["rows"]:
            continue
        for y in HIST_TENORS:
            if y in nidx and y in ridx:
                n, r = nominal["rows"][d][nidx[y]], real["rows"][d][ridx[y]]
                out[str(y)].append({"date": d, "value": n - r if n is not None and r is not None else None})
    return out


def week_targets(today: date, n: int, step_days: int) -> list[date]:
    return [today - timedelta(days=step_days * k) for k in range(n)]


# ------------------------------------------------------------------ US

def _ust_years(kind: str, years: int) -> dict:
    y0 = date.today().year
    parts = [curves._ust(kind, y)[0] for y in range(y0 - max(1, years), y0 + 1)]
    tenors = parts[-1]["tenors"] or parts[-2]["tenors"]
    labels = [t[0] for t in tenors]
    rows = {}
    for tbl in parts:
        idx = {t[0]: i for i, t in enumerate(tbl["tenors"])}
        for d, v in tbl["rows"].items():
            rows[d] = [v[idx[l]] if l in idx else None for l in labels]
    return {"tenors": tenors, "rows": dict(sorted(rows.items()))}


def _fixture_us(years: int) -> tuple[dict, dict]:
    tn = [["5 Yr", 5], ["7 Yr", 7], ["10 Yr", 10], ["20 Yr", 20], ["30 Yr", 30]]
    nom, real = {"tenors": tn, "rows": {}}, {"tenors": tn, "rows": {}}
    d, i = date.today() - timedelta(days=365 * years), 0
    while d <= date.today():
        if d.weekday() < 5:
            nom["rows"][d.isoformat()] = [round(4.0 + 0.05 * y ** 0.5 + 0.1 * ((i % 60) / 60), 4) for _, y in tn]
            real["rows"][d.isoformat()] = [round(1.7 + 0.04 * y ** 0.5, 4) for _, y in tn]
            i += 1
        d += timedelta(days=1)
    return nom, real


def us(years: int) -> dict:
    fixture = config.MODE == "fixtures"
    nominal, real = _fixture_us(years) if fixture else (_ust_years("nominal", years), _ust_years("real", years))
    days = sorted(d for d, v in nominal["rows"].items() if any(x is not None for x in v))
    if not days:
        raise LookupError("US: sem curva nominal / no nominal curve")
    day = days[-1]
    rows = us_rows(nominal, real, day)
    by = {r["years"]: r for r in rows}
    f5y5y = fwd_breakeven(by.get(5, {}).get("bei_fisher"), 5, by.get(10, {}).get("bei_fisher"), 10)
    # changes of the breakeven vs 1M / 1Y
    for r in rows:
        for k, n in (("1M", 30), ("1Y", 365)):
            old_day = curves.on_or_before(days, (date.fromisoformat(day) - timedelta(days=n)).isoformat())
            old = next((x for x in us_rows(nominal, real, old_day) if x["years"] == r["years"]), None) if old_day else None
            r[f"d{k}"] = (r["bei"] - old["bei"]) * 100 if old and old["bei"] is not None and r["bei"] is not None else None
    cut = (date.today() - timedelta(days=365 * years)).isoformat()
    return {"date": day, "rows": rows, "fwd5y5y": f5y5y, "history": us_history(nominal, real, cut),
            "source": "FIXTURE (sintético)" if fixture else ust.SOURCE, "url": None if fixture else ust.URL,
            "note": {"pt": "Breakeven = nominal − real (curvas par do Treasury); 5A5A aproximado a partir das curvas par.",
                     "en": "Breakeven = nominal − real (Treasury par curves); 5y5y approximated from the par curves."}}


# ------------------------------------------------------------------ BR

def _swap_file(d: date, budget: list[int]) -> dict | None:
    """The B3 swap file of the last business day on or before d: from the kv cache, or downloaded while budget lasts."""
    for _ in range(5):
        while not is_business_day(d):
            d -= timedelta(days=1)
        hit = store.kv_get(f"swap:b3:{d:%Y%m%d}")
        if hit:
            import json
            return json.loads(hit)
        if store.kv_get(f"swap:b3:{d:%Y%m%d}:miss") is None and budget[0] > 0:
            budget[0] -= 1
            try:
                f = swaps.session_file(d)
            except SourceError:
                f = None
            if f:
                return f
        elif budget[0] <= 0:
            return None
        d -= timedelta(days=1)
    return None


def br_swaps(weeks: int, step_days: int) -> dict:
    if config.MODE == "fixtures":
        return _fixture_br_swaps(weeks, step_days)
    now = swaps.latest(date.today())
    if not now:
        raise LookupError("B3: sem arquivo de swaps recente / no recent swap file")
    rows = swaps.table(now, {})
    budget = [BACKFILL]
    hist: dict[str, list[dict]] = {str(dc): [] for dc in BR_HIST_TENORS}
    pending = 0
    seen = set()
    for d in week_targets(date.fromisoformat(now["date"]), weeks, step_days):
        f = _swap_file(d, budget)
        if not f:
            pending += 1
            continue
        if f["date"] in seen:
            continue
        seen.add(f["date"])
        pre, real = f["curves"].get("PRE") or [], f["curves"].get("DIC") or []
        for dc in BR_HIST_TENORS:
            p, r = swaps.rate_at(pre, dc)[0], swaps.rate_at(real, dc)[0] if real else None
            hist[str(dc)].append({"date": f["date"], "value": fisher(p, r), "pre": p, "real": r})
    for v in hist.values():
        v.sort(key=lambda x: x["date"])
    return {"date": now["date"], "rows": rows, "history": hist, "pending": pending, "source": swaps.SOURCE, "url": swaps.PAGE,
            "ingested_at": now.get("ingested_at")}


def _fixture_br_swaps(weeks: int, step_days: int) -> dict:
    today = date.today()
    pre = [[dc, round(dc * 252 / 365), 14.0 + 0.0002 * dc] for dc, *_ in swaps.TENORS]
    dic = [[dc, round(dc * 252 / 365), 7.5 + 0.0001 * dc] for dc, *_ in swaps.TENORS]
    f = {"date": today.isoformat(), "curves": {"PRE": pre, "DIC": dic}}
    hist = {str(dc): [{"date": (today - timedelta(days=step_days * k)).isoformat(),
                       "value": fisher(14.0 + 0.0002 * dc + 0.01 * k, 7.5 + 0.0001 * dc)} for k in range(weeks)][::-1]
            for dc in BR_HIST_TENORS}
    return {"date": today.isoformat(), "rows": swaps.table(f, {}), "history": hist, "pending": 0,
            "source": "FIXTURE (sintético)", "url": None, "ingested_at": None, "fixture": True}


def br_titles(pre_curve: list, swap_date: str | None) -> dict:
    """Tesouro IPCA+ titles of the latest Tesouro Transparente session vs the pré swap curve."""
    data = tt.titles()
    titles = data["titles"]
    last = max((d for t in titles.values() if t["kind"] in ("NTN-B", "NTN-B-P") for d in t["rows"]), default=None)
    if not last:
        return {"date": None, "rows": [], "source": data["meta"]["source"]}
    base = date.fromisoformat(last)
    out = []
    for slug, t in titles.items():
        if t["kind"] not in ("NTN-B", "NTN-B-P") or t["maturity"] <= last or last not in t["rows"]:
            continue
        rate = t["rows"][last][0]
        if rate is None:
            continue
        mat = date.fromisoformat(t["maturity"])
        dc = (mat - base).days
        pre = swaps.rate_at(pre_curve, dc)[0] if pre_curve else None
        try:
            p = bonds.price(t["kind"], mat, rate / 100, settle=base)
            mod, mac = p["modified"], p["macaulay"]
        except (ValueError, ZeroDivisionError):
            mod = mac = None
        out.append({"symbol": slug, "name": t["name"], "kind": t["kind"], "maturity": t["maturity"], "dc": dc,
                    "du": business_days(base, mat), "real": rate, "pre": pre, "bei": fisher(pre, rate),
                    "macaulay": mac, "modified": mod})
    out.sort(key=lambda r: r["maturity"])
    return {"date": last, "rows": out, "swap_date": swap_date, "source": data["meta"]["source"], "url": data["meta"].get("url"),
            "fixture": data.get("fixture", False)}


# ------------------------------------------------------------------ routes

def _int(q, key, default, lo, hi) -> int:
    try:
        return max(lo, min(hi, int(q.get(key) or default)))
    except ValueError:
        raise ValueError(f"{key}: inteiro de {lo} a {hi} / integer from {lo} to {hi}") from None


def h_ilbe(q):
    region = (q.get("region") or "US").upper()
    if region == "US":
        years = _int(q, "years", 2, 1, 10)
        return {"region": "US", **us(years), "years": years, "fixture": config.MODE == "fixtures", "fetched_at": now_iso()}
    if region == "BR":
        step = (q.get("step") or "W").upper()
        if step not in ("W", "M"):
            raise ValueError("step: W ou M / step: W or M")
        n = _int(q, "points", 26 if step == "W" else 12, 2, 104)
        out = {"region": "BR", "errors": {}, "fixture": config.MODE == "fixtures", "fetched_at": now_iso(), "step": step}
        pre_curve, swap_date = [], None
        try:
            sw = br_swaps(n, 7 if step == "W" else 30)
            out["swaps"] = sw
            swap_date = sw["date"]
            if config.MODE != "fixtures":
                f = swaps.latest(date.fromisoformat(sw["date"]))
                pre_curve = (f or {}).get("curves", {}).get("PRE") or []
            else:
                pre_curve = [[r["dc"], r["du"], r["pre"]] for r in sw["rows"]]
        except (SourceError, LookupError, ValueError) as e:
            out["swaps"], out["errors"]["swaps"] = None, str(e)
        try:
            out["titles"] = br_titles(pre_curve, swap_date)
        except (SourceError, LookupError, ValueError) as e:
            out["titles"], out["errors"]["titles"] = None, str(e)
        out["note"] = {"pt": "Inflação implícita = (1 + pré) / (1 + real) − 1, mesmo prazo. Inclui prêmios de risco inflacionário e de "
                             "liquidez — não é expectativa pura.",
                       "en": "Implied inflation = (1 + nominal) / (1 + real) − 1 at the same tenor. Includes inflation-risk and "
                             "liquidity premia — not a pure expectation."}
        return out
    if region == "EU":
        return {"region": "EU", "available": False,
                "note": {"pt": "Sem fonte gratuita de curva real do euro: o BCE publica só curvas nominais; swaps de inflação e "
                               "linkers (OATi, BTP€i, Bund€i) não têm dados abertos.",
                         "en": "No free euro real curve: the ECB publishes nominal curves only; inflation swaps and linkers "
                               "(OATi, BTP€i, Bund€i) have no open data."}}
    raise ValueError("region: US, BR, EU")


ROUTES_GET = [(r"^/api/ilbe$", h_ilbe)]
