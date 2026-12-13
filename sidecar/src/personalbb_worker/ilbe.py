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
US   (2) also the CPI-U zero-coupon inflation swap curve from the public DTCC swap prints (swapcurves.py), with the
     swap − TIPS breakeven basis at 5/10/30 years.
EU   No free linker yields (OATi, BTP€i, Bund€i), but the zero-coupon inflation swaps (HICPxT and French CPI ex-tobacco)
     are traded on DTCC's public repository: the curve at 1–30 years, 5y5y forward, Δ vs 1D/1W/1M and the history of the
     stored sessions (swapcurves.py keeps one compact reduction per session forever). A synthetic real curve follows from
     the ECB AAA nominal spot curve: real = (1 + nominal) / (1 + swap breakeven) − 1 (computed; swaps carry a small
     premium over bond breakevens).
UK   Bank of England IADB daily zero-coupon curves (gilts, Anderson-Sleath spline): nominal, real (index-linked gilts) and
     implied RPI inflation at 5, 10 and 20 years, with history; plus the RPI inflation swap curve from DTCC.
ILBI Linker indices: ANBIMA's IMA family (IMA-B, IMA-B 5, IMA-B 5+ — NTN-B — next to IRF-M, IMA-S, IMA-Geral) from the
     daily ima_completo.txt (keyless): level, returns, duration, yield, weight. One file per day; each day's totals are
     kept forever in kv ("ilbe:ima:<date>") to build the history. Global linker indices (Bloomberg, ICE, FTSE) are
     licensed — not shown.
"""

from datetime import date, timedelta

import json

from . import bonds, config, curves, store, swaps
from . import swapcurves as SW
from .kvcache import cached
from .calendar_br import business_days, is_business_day
from .net import SourceError, now_iso
from .sources import rfr_feeds as F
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


# ------------------------------------------------------------------ inflation swaps (DTCC SDR)

SWAP_HIST_TENORS = ("2Y", "5Y", "10Y")


def swap_history(sess: list[dict], cid: str) -> dict[str, list[dict]]:
    """{tenor: [{date, value}]} plus "5y5y" from compact sessions (pure)."""
    out: dict[str, list[dict]] = {t: [] for t in (*SWAP_HIST_TENORS, "5y5y")}
    for s in sess:
        cells = (s.get("inflation") or {}).get(cid) or {}
        vals = {t: (cells.get(t) or {}).get("rate") for t in ("2Y", "5Y", "10Y")}
        for t in SWAP_HIST_TENORS:
            if vals[t] is not None:
                out[t].append({"date": s["date"], "value": vals[t]})
        f = fwd_breakeven(vals["5Y"], 5, vals["10Y"], 10)
        if f is not None:
            out["5y5y"].append({"date": s["date"], "value": f})
    return out


def swap_view(ids: list[str], n_hist: int = 60) -> dict:
    """Inflation-swap rows of `ids` (latest DTCC session, Δ vs 1D/1W/1M) and their history over the stored sessions."""
    now = SW.latest()
    comp = SW._compare_sessions(now, SW._history_for_compare(now))
    view = SW.inflation_view(now, comp)
    rows = [r for r in view["rows"] if r["id"] in ids]
    sess, pending = SW.sessions(date.fromisoformat(now["date"]), n_hist, budget=2)
    return {"date": now["date"], "tenors": view["tenors"], "rows": rows, "history": {cid: swap_history(sess, cid) for cid in ids},
            "pending": pending, "compare_dates": {k: (x or {}).get("date") for k, x in comp.items()},
            "source": "FIXTURE (sintético)" if now.get("fixture") else SW.SOURCE, "url": None if now.get("fixture") else SW.URL}


def _swap_at(view: dict | None, cid: str, tenor: str) -> float | None:
    if not view:
        return None
    r = next((x for x in view["rows"] if x["id"] == cid), None)
    return dict(zip(view["tenors"], r["rates"])).get(tenor) if r else None


# ------------------------------------------------------------------ UK (BoE zero curves)

BOE_CODES = {"nominal": {5: "IUDSNZC", 10: "IUDMNZC", 20: "IUDLNZC"}, "real": {5: "IUDSRZC", 10: "IUDMRZC", 20: "IUDLRZC"},
             "implied": {5: "IUDSIZC", 10: "IUDMIZC", 20: "IUDLIZC"}}
BOE_YC_PAGE = "https://www.bankofengland.co.uk/statistics/yield-curves"


def _fixture_boe(years: int) -> dict[str, list[tuple[str, float]]]:
    out: dict[str, list] = {}
    d0 = date.today() - timedelta(days=365 * years)
    for kind, codes in BOE_CODES.items():
        for y, code in codes.items():
            base = {"nominal": 4.2, "real": 0.9, "implied": 3.3}[kind] + 0.02 * y
            pts, d, i = [], d0, 0
            while d <= date.today():
                if d.weekday() < 5:
                    pts.append((d.isoformat(), round(base + 0.05 * ((i % 40) / 40), 4)))
                    i += 1
                d += timedelta(days=1)
            out[code] = pts
    return out


def uk_table(series: dict[str, list], years: int) -> dict:
    """Pure: BoE zero-curve series {code: [(day, value)]} → latest rows per maturity, changes and history."""
    def idx(code):
        return {d: v for d, v in series.get(code) or []}
    nom = {y: idx(c) for y, c in BOE_CODES["nominal"].items()}
    days = sorted(set().union(*[set(v) for v in nom.values()]))
    if not days:
        raise LookupError("Bank of England: sem curva nominal / no nominal curve")
    day = days[-1]
    real = {y: idx(c) for y, c in BOE_CODES["real"].items()}
    impl = {y: idx(c) for y, c in BOE_CODES["implied"].items()}
    rows = []
    for y in (5, 10, 20):
        n, r, i = nom[y].get(day), real[y].get(day), impl[y].get(day)
        row = {"years": y, "nominal": n, "real": r, "implied": i, "bei": n - r if n is not None and r is not None else None}
        for k, nd in (("1M", 30), ("1Y", 365)):
            od = curves.on_or_before(days, (date.fromisoformat(day) - timedelta(days=nd)).isoformat())
            o = impl[y].get(od) if od else None
            row[f"d{k}"] = (i - o) * 100 if i is not None and o is not None else None
        rows.append(row)
    by = {r["years"]: r for r in rows}
    cut = (date.today() - timedelta(days=365 * years)).isoformat()
    hist = {str(y): [{"date": d, "value": impl[y].get(d)} for d in days if d >= cut and impl[y].get(d) is not None] for y in (5, 10, 20)}
    return {"date": day, "rows": rows, "fwd5y5y": fwd_breakeven(by[5]["implied"], 5, by[10]["implied"], 10), "history": hist}


def uk(years: int) -> dict:
    if config.MODE == "fixtures":
        series = _fixture_boe(years)
    else:
        codes = [c for m in BOE_CODES.values() for c in m.values()]
        series, _, _ = cached(f"ilbe:boe:{years}", 6 * 3600, lambda: F.boe(codes, date.today() - timedelta(days=365 * years + 40)))
    out = uk_table(series, years)
    return {**out, "source": "FIXTURE (sintético)" if config.MODE == "fixtures" else "Bank of England (yield curves, IADB)",
            "url": BOE_YC_PAGE}


# ------------------------------------------------------------------ EU (swaps + synthetic real)

def eu_real(view: dict | None) -> list[dict]:
    """Synthetic euro real rates: ECB AAA nominal spot (5/10/20/30y) deflated by the HICPxT swap rate."""
    c = curves.h_curve({"issuers": "A"}, "EU")
    from .rfr import _tenor
    out = []
    for y in (2, 5, 10, 20, 30):
        n = _tenor(c, y)
        b = _swap_at(view, "EUR-HICPX", f"{y}Y")
        r = ((1 + n / 100) / (1 + b / 100) - 1) * 100 if n is not None and b is not None else None
        out.append({"years": y, "nominal": n, "swap_bei": b, "real": r})
    return out


# ------------------------------------------------------------------ ILBI (ANBIMA IMA family)

KV_IMA = "ilbe:ima:"
IMA_ORDER = ["IMA-B", "IMA-B 5", "IMA-B 5+", "IMA-B 5 P2", "IRF-M", "IRF-M 1", "IRF-M 1+", "IMA-S", "IMA-GERAL", "IMA-GERAL ex-C"]


def _fixture_ima() -> dict:
    today = date.today().isoformat()
    return {"date": today, "rows": [
        {"name": "IMA-B", "level": 12000.0, "d1": 0.04, "mtd": 0.3, "ytd": 9.0, "m12": 10.0, "m24": 18.0, "duration_du": 1660, "weight": 20.0,
         "yield": 7.0, "redemption_yield": 7.0},
        {"name": "IMA-B 5", "level": 10000.0, "d1": 0.02, "mtd": 0.4, "ytd": 10.0, "m12": 11.0, "m24": 19.0, "duration_du": 560, "weight": 8.0,
         "yield": 7.4, "redemption_yield": 7.4},
        {"name": "IRF-M", "level": 20000.0, "d1": 0.05, "mtd": 0.6, "ytd": 13.0, "m12": 14.0, "m24": 25.0, "duration_du": 400, "weight": 25.0,
         "yield": 13.6, "redemption_yield": 13.6}]}


def ima_today() -> dict:
    if config.MODE == "fixtures":
        return _fixture_ima()
    data, _, _ = cached("ilbe:ima_latest", 3 * 3600, F.anbima_ima)
    if data.get("date") and store.kv_get(KV_IMA + data["date"]) is None:
        store.kv_set(KV_IMA + data["date"], json.dumps({"date": data["date"], "rows": [
            {k: r.get(k) for k in ("name", "level", "yield", "duration_du")} for r in data["rows"]]}))
    return data


def ima_history(names: list[str]) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {n: [] for n in names}
    if config.MODE == "fixtures":
        return out
    for row in store.rows("SELECT v FROM kv WHERE k LIKE ? ORDER BY k", (KV_IMA + "%",)):
        try:
            rec = json.loads(row["v"] or "{}")
        except ValueError:
            continue
        for r in rec.get("rows") or []:
            if r.get("name") in out:
                out[r["name"]].append({"date": rec["date"], "level": r.get("level"), "yield": r.get("yield")})
    return out


def h_indices(q):
    """GET /api/ilbe/indices — ANBIMA IMA family (Brazilian linker and fixed-rate government bond indices)."""
    d = ima_today()
    rank = {n: i for i, n in enumerate(IMA_ORDER)}
    rows = sorted(d["rows"], key=lambda r: rank.get(r["name"], 99))
    for r in rows:
        r["linker"] = r["name"].startswith("IMA-B")
        r["duration_years"] = r["duration_du"] / 252 if r.get("duration_du") is not None else None
    return {"date": d["date"], "rows": rows, "history": ima_history([r["name"] for r in rows if r["linker"]]),
            "source": "FIXTURE (sintético)" if config.MODE == "fixtures" else "ANBIMA (IMA)", "url": F.ANBIMA_IMA_PAGE,
            "fixture": config.MODE == "fixtures", "fetched_at": now_iso(),
            "note": {"pt": "Índices de mercado ANBIMA: IMA-B (NTN-B, inflação), IRF-M (prefixados), IMA-S (LFT). Histórico: um ponto por dia "
                           "em que o app leu o arquivo (o ANBIMA publica só o dia corrente sem chave). Índices globais de linkers "
                           "(Bloomberg, ICE, FTSE) são licenciados.",
                     "en": "ANBIMA market indices: IMA-B (NTN-B, inflation-linked), IRF-M (fixed rate), IMA-S (LFT). History: one point per "
                           "day the app read the file (ANBIMA serves only the current day keyless). Global linker indices (Bloomberg, "
                           "ICE, FTSE) are licensed."}}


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
        out = {"region": "US", **us(years), "years": years, "fixture": config.MODE == "fixtures", "fetched_at": now_iso(), "errors": {}}
        try:
            out["swaps"] = swap_view(["USD-CPI"])
            for r in out["rows"]:
                sw = _swap_at(out["swaps"], "USD-CPI", f"{r['years']}Y")
                r["swap"] = sw
                r["swap_basis_bp"] = (sw - r["bei_fisher"]) * 100 if sw is not None and r["bei_fisher"] is not None else None
        except (SourceError, LookupError) as e:
            out["swaps"], out["errors"]["swaps"] = None, str(e)
        return out
    if region == "UK":
        years = _int(q, "years", 2, 1, 10)
        out = {"region": "UK", "years": years, "fixture": config.MODE == "fixtures", "fetched_at": now_iso(), "errors": {}}
        try:
            out["gilts"] = uk(years)
        except (SourceError, LookupError) as e:
            out["gilts"], out["errors"]["gilts"] = None, str(e)
        try:
            out["swaps"] = swap_view(["GBP-RPI"])
        except (SourceError, LookupError) as e:
            out["swaps"], out["errors"]["swaps"] = None, str(e)
        out["note"] = {"pt": "Curvas zero do BoE (gilts e index-linked gilts): inflação implícita RPI = nominal vs real (Fisher). Swaps RPI "
                             "zero cupom dos negócios DTCC. O RPI fica acima do CPI (~0,8–1 pp, efeito fórmula).",
                       "en": "BoE zero curves (gilts and index-linked gilts): implied RPI inflation = nominal vs real (Fisher). RPI "
                             "zero-coupon swaps from the DTCC prints. RPI runs above CPI (~0.8–1 pp, formula effect)."}
        if out["gilts"] is None and out["swaps"] is None:
            raise SourceError("ILBE UK", "; ".join(out["errors"].values()))
        return out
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
        out = {"region": "EU", "fixture": config.MODE == "fixtures", "fetched_at": now_iso(), "errors": {}}
        out["swaps"] = swap_view(["EUR-HICPX", "EUR-FRCPI"])
        try:
            out["real"] = eu_real(out["swaps"]) if config.MODE != "fixtures" else [
                {"years": y, "nominal": 2.3 + 0.03 * y, "swap_bei": _swap_at(out["swaps"], "EUR-HICPX", f"{y}Y"), "real": None} for y in (2, 5, 10, 20, 30)]
        except (SourceError, LookupError, ValueError) as e:
            out["real"], out["errors"]["real"] = None, str(e)
        out["note"] = {"pt": "Swaps de inflação zero cupom (HICP ex-tabaco do euro e CPI ex-tabaco da França) negociados no repositório "
                             "público DTCC. Taxa real sintética = curva nominal AAA do BCE deflacionada pelo swap (calculada). Rendimentos "
                             "de linkers (OATi, BTP€i, Bund€i) não têm fonte aberta.",
                       "en": "Zero-coupon inflation swaps (euro HICP ex-tobacco and French CPI ex-tobacco) traded on DTCC's public "
                             "repository. Synthetic real rate = ECB AAA nominal curve deflated by the swap (computed). Linker yields "
                             "(OATi, BTP€i, Bund€i) have no open source."}
        return out
    raise ValueError("region: US, BR, EU, UK")


ROUTES_GET = [(r"^/api/ilbe$", h_ilbe), (r"^/api/ilbe/indices$", h_indices)]
