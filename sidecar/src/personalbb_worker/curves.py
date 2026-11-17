"""CURVE (GC/YCRV/IYC) and YIELDS (WB): government and rates curves.

CURVE BR: B3 DI1 settlement rates (the pré curve, through session B's futures modules) with the change from the
B3 session right before (blank when that session's settlement is not stored nor in the contract history), Tesouro Direto prefixed (LTN/NTN-F) and IPCA+ (NTN-B / NTN-B Principal) buy rates, and the implied
inflation at each NTN-B maturity against the DI1 curve (flat-forward, DU/252). Maturities beyond the last DI1
vertex get no DI rate and no breakeven (flagged beyond_di) rather than an extrapolated one.
CURVE US: Treasury par curves, nominal and TIPS real, with breakevens; changes vs 1 week, 1 month, 1 year.
CURVE EU: ECB spot curve of AAA (or all) euro-area governments, same comparisons.
YIELDS: 2y and 10y by country from the official daily files (Treasury, ECB, MoF, BoE) and DI1 for Brazil.
"""

import bisect
from datetime import date, timedelta

from . import config, fixtures, futures
from .calendar_br import business_days
from .kvcache import cached
from .net import SourceError
from .sources import brapi_futures, brapi_tesouro, ecb, jgb_boe, ust

TTL = 6 * 3600
COMPARE = {"1W": 7, "1M": 30, "1Y": 365}


# ------------------------------------------------------------------ helpers (pure)

def on_or_before(dates: list[str], day: str) -> str | None:
    i = bisect.bisect_right(dates, day)
    return dates[i - 1] if i else None


def compare_table(tenors: list[list], rows: dict[str, list], real: dict | None = None) -> dict:
    """Latest curve of a {date: [value per tenor]} table, its changes in bp vs COMPARE and, with `real`
    (same shape), the real yield and breakeven at the tenors both curves share."""
    dates = sorted(d for d, v in rows.items() if any(x is not None for x in v))
    if not dates:
        return {"date": None, "tenors": [], "compare": {}}
    day = dates[-1]
    when = {"1D": dates[-2] if len(dates) > 1 else None,
            **{k: on_or_before(dates, (date.fromisoformat(day) - timedelta(days=n)).isoformat()) for k, n in COMPARE.items()}}
    rdates = sorted(d for d, v in (real or {}).get("rows", {}).items() if any(x is not None for x in v)) if real else []
    rday = on_or_before(rdates, day) if rdates else None
    ryears = {y: i for i, (_, y) in enumerate(real["tenors"])} if real else {}
    out = []
    for i, (label, years) in enumerate(tenors):
        now = rows[day][i]
        t = {"tenor": label, "years": years, "now": now}
        for k, d in when.items():
            old = rows[d][i] if d else None
            t[f"d{k}"] = (now - old) * 100 if now is not None and old is not None else None
            t[k] = old
        if rday and years in ryears:
            r = real["rows"][rday][ryears[years]]
            t["real"] = r
            t["bei"] = now - r if now is not None and r is not None else None
        out.append(t)
    return {"date": day, "tenors": out, "compare": when, "real_date": rday}


def breakeven(nominal: float, real: float) -> float:
    """Implied inflation (%, compounded) from nominal and real annual rates in %."""
    return ((1 + nominal / 100) / (1 + real / 100) - 1) * 100


# ------------------------------------------------------------------ BR

DI_BACKFILL = 12  # contract histories fetched per call to close a gap in the stored DI1 settlements


def _di_rows(board: dict) -> list[dict]:
    """Live DI1 vertices; chg_bp only when measured against the B3 session right before the board's session
    (futures.board compares with the latest stored bar, which is several sessions back after a gap)."""
    from . import gmm  # gmm imports curves
    fwd = {v["symbol"]: v.get("forward") for v in board["curve"]["vertices"]}
    out = []
    for r in board["rows"]:
        if not r.get("du") or r["du"] <= 0 or r.get("rate") is None or r.get("expired"):
            continue
        row = {"symbol": r["symbol"], "expiry": r["expiry"], "du": r["du"], "years": r["du"] / 252, "rate": r["rate"] * 100,
               "chg_bp": r.get("chg_bp"), "forward": fwd[r["symbol"]] * 100 if fwd.get(r["symbol"]) is not None else None,
               "date": r.get("date"), "chg_from": r.get("chg_from")}
        if not gmm.di_ok(row, board["session"]):
            row["chg_bp"] = row["chg_from"] = None
        out.append(row)
    return out


def _di_board(ts: dict, fixture: bool) -> tuple[dict, list[dict]]:
    """DI1 board and vertices. Settlements are stored only for the sessions the app has seen: vertices of the
    latest session without the previous session's bar get their contract history (brapi Pro, 6 h snapshot; the
    ones GMM/YIELDS interpolate first) and the board is rebuilt."""
    from . import gmm
    board = futures.board("DI1", ts["contracts"], prev=None if fixture else brapi_futures.previous_bar)
    di = _di_rows(board)
    if fixture or not config.BRAPI_TOKEN:
        return board, di
    gaps = [r for r in di if r["chg_bp"] is None and r.get("date") == board["session"]]
    first = {r["symbol"] for y in gmm.DI_YEARS for r in gmm.bracket(di, 252 * y)}
    need = [r["symbol"] for r in sorted(gaps, key=lambda r: (r["symbol"] not in first, r["du"]))][:DI_BACKFILL]
    if not need:
        return board, di
    for sym in need:
        try:
            brapi_futures.history(sym)
        except (SourceError, LookupError):
            continue
    board = futures.board("DI1", ts["contracts"], prev=brapi_futures.previous_bar)
    return board, _di_rows(board)


def br_curve() -> dict:
    today = date.today()
    fixture = config.MODE == "fixtures"
    ts = brapi_futures.term_structure("DI1")
    board, di = _di_board(ts, fixture)
    blank = [r["symbol"] for r in di if r["chg_bp"] is None]
    vertices = [(v["du"], v["rate"]) for v in board["curve"]["vertices"]]
    last_du = vertices[-1][0] if vertices else 0
    td = brapi_tesouro.titles()
    base = date.fromisoformat(td["base_date"]) if td.get("base_date") else today
    titles = []
    for t in td.get("titles") or []:
        if t.get("kind") not in ("LTN", "NTN-F", "NTN-B", "NTN-B-P") or t.get("buy_rate") is None or not t.get("maturity"):
            continue
        du = business_days(base, date.fromisoformat(t["maturity"]))
        if du <= 0:
            continue
        di_rate = futures.interp_flat_forward(vertices, du) if du <= last_du else None
        row = {"symbol": t["symbol"], "name": t["name"], "kind": t["kind"], "maturity": t["maturity"], "du": du, "years": du / 252,
               "rate": t["buy_rate"], "sell_rate": t.get("sell_rate"), "di": di_rate * 100 if di_rate is not None else None,
               "beyond_di": du > last_du}
        if t["kind"] in ("NTN-B", "NTN-B-P"):
            row["bei"] = breakeven(row["di"], t["buy_rate"]) if row["di"] is not None else None
        else:
            row["spread_bp"] = (t["buy_rate"] - row["di"]) * 100 if row["di"] is not None else None
        titles.append(row)
    titles.sort(key=lambda r: (r["kind"] in ("NTN-B", "NTN-B-P"), r["du"]))
    note = None
    if blank and not fixture:
        note = {"pt": f"Δ bp em branco em {len(blank)} de {len(di)} vértices: sem o ajuste do pregão imediatamente anterior a "
                      f"{board['session']} (nunca uma variação de vários pregões mostrada como de 1 dia).",
                "en": f"Δ bp blank on {len(blank)} of {len(di)} vertices: no settlement from the session right before "
                      f"{board['session']} (never a multi-session move shown as a 1-day one)."}
    return {"region": "BR", "date": max((r["date"] for r in di if r.get("date")), default=None), "td_date": td.get("base_date"),
            "di": di, "titles": titles, "last_di_du": last_du, "session": board["session"], "chg_note": note,
            "sources": {"DI1": {"source": ts["source"], "ingested_at": ts.get("ingested_at"), "stale": ts.get("stale")},
                        "Tesouro Direto": {"source": td.get("source"), "ingested_at": td.get("ingested_at"), "stale": td.get("stale"),
                                           "error": td.get("error")}},
            "fixture": fixture}


# ------------------------------------------------------------------ US / EU

def _ust(kind: str, y: int) -> dict:
    return cached(f"curve:ust:{kind}:{y}", TTL if y >= date.today().year else 30 * 86400, lambda: ust.year(kind, y))


def _ust_merged(kind: str) -> tuple[dict, str | None, bool]:
    y = date.today().year
    cur, ing, stale = _ust(kind, y)
    prev, _, stale2 = _ust(kind, y - 1)
    tenors = cur["tenors"] or prev["tenors"]
    labels = [t[0] for t in tenors]

    def align(tbl):  # tenor sets change across years (the 1.5-month bill appeared in 2025)
        idx = {t[0]: i for i, t in enumerate(tbl["tenors"])}
        return {d: [v[idx[l]] if l in idx else None for l in labels] for d, v in tbl["rows"].items()}

    return {"tenors": tenors, "rows": {**align(prev), **align(cur)}}, ing, stale or stale2


def us_curve() -> dict:
    nominal, ing, stale = _ust_merged("nominal")
    real, _, stale_r = _ust_merged("real")
    t = compare_table(nominal["tenors"], nominal["rows"], real)
    return {"region": "US", **t, "source": ust.SOURCE, "url": ust.URL, "ingested_at": ing, "stale": stale or stale_r,
            "kind": "par", "note": "Par yields (constant maturity). Breakeven = nominal − real (TIPS) no mesmo prazo."}


def eu_curve(issuers: str = "A") -> dict:
    start = date.today() - timedelta(days=400)
    data, ing, stale = cached(f"curve:ecb:{issuers}", TTL, lambda: ecb.yield_curve(start, issuers))
    tenors = [[k, v] for k, v in ecb.YC_TENORS.items() if k in data]
    dates = sorted({d for s in data.values() for d in s})
    rows = {d: [data[k].get(d) for k, _ in tenors] for d in dates}
    t = compare_table(tenors, rows)
    return {"region": "EU", **t, "source": ecb.SOURCE, "url": ecb.YC_URL, "ingested_at": ing, "stale": stale,
            "issuers": issuers, "note": "Spot (zero-coupon), Svensson, " + ("emissores AAA" if issuers == "A" else "todos os governos da zona do euro")}


def _fixture_table(region: str) -> dict:
    tenors = [["3M", 0.25], ["1Y", 1], ["2Y", 2], ["5Y", 5], ["10Y", 10], ["30Y", 30]]
    base = {"US": 4.0, "EU": 2.5}[region]
    today = date.today()
    rows = {(today - timedelta(days=n)).isoformat(): [base + 0.08 * y ** 0.5 + n / 1000 for _, y in tenors] for n in (0, 7, 30, 365)}
    return {"region": region, **compare_table(tenors, rows), "source": fixtures.SOURCE, "ingested_at": None, "stale": False, "fixture": True}


def h_curve(q, region):
    region = region.upper()
    if region not in ("BR", "US", "EU"):
        raise ValueError("região: BR, US ou EU / region: BR, US or EU")
    if region == "BR":
        return br_curve()
    if config.MODE == "fixtures":
        return _fixture_table(region)
    if region == "US":
        return us_curve()
    issuers = (q.get("issuers") or "A").upper()
    if issuers not in ("A", "C"):
        raise ValueError("issuers: A (AAA) ou C (todos) / issuers: A (AAA) or C (all)")
    return eu_curve(issuers)


# ------------------------------------------------------------------ YIELDS (2y / 10y by country)

def _point(t: dict, years: float) -> dict | None:
    return next((x for x in t["tenors"] if x["years"] == years), None)


def _row(country: str, name: list[str], t: dict, src: str, kind: str, y2: float | None = 2, y10: float = 10, note: str = "") -> dict:
    two = _point(t, y2) if y2 else None
    ten = _point(t, y10)
    return {"country": country, "name": name, "date": t.get("date"), "y2": two and two["now"], "y10": ten and ten["now"],
            "s2s10": (ten["now"] - two["now"]) * 100 if two and ten and two["now"] is not None and ten["now"] is not None else None,
            "d10_1d": ten and ten.get("d1D"), "d2_1d": two and two.get("d1D"),
            "d10_1w": ten and ten.get("d1W"), "d10_1m": ten and ten.get("d1M"), "d10_1y": ten and ten.get("d1Y"),
            "d2_1m": two and two.get("d1M"), "source": src, "kind": kind, "note": note, "cmd": None}


def _di_change(di: list[dict], du: int) -> float | None:
    """1-session Δ (bp) of the DI1 rate interpolated at `du`: today's and the previous session's curves on the
    same vertices (those with a Δ from the session right before, as in GMM), which must bracket `du`."""
    from . import gmm
    ok = [r for r in di if r.get("chg_bp") is not None]
    if len(gmm.bracket(ok, du)) < 2:
        return None
    a = gmm.interp([(r["du"], r["rate"]) for r in ok], du)
    b = gmm.interp([(r["du"], r["rate"] - r["chg_bp"] / 100) for r in ok], du)
    return (a - b) * 100 if a is not None and b is not None else None


def _br_row() -> dict:
    c = br_curve()
    di = c["di"]
    vertices = [(r["du"], r["rate"]) for r in di]

    def at(v, du):
        return futures.interp_flat_forward(v, du) if v else None

    y2, y10 = at(vertices, 504), at(vertices, 2520)
    d2, d10 = _di_change(di, 504), _di_change(di, 2520)
    notes = [] if c["last_di_du"] >= 2520 else ["sem vértice DI1 até 10 anos"]
    if (d2 is None and y2 is not None or d10 is None and y10 is not None) and not c.get("fixture"):
        notes.append(f"Δ 1D em branco: sem ajuste do pregão imediatamente anterior a {c['session']} em volta do prazo")
    return {"country": "BR", "name": ["Brasil (DI1, pré)", "Brazil (DI1 futures)"], "date": c["date"], "y2": y2, "y10": y10,
            "s2s10": (y10 - y2) * 100 if y2 is not None and y10 is not None else None,
            "d10_1d": d10, "d2_1d": d2, "d10_1w": None, "d10_1m": None, "d10_1y": None, "d2_1m": None,
            "source": c["sources"]["DI1"]["source"], "kind": "DI1 interpolado (504/2520 DU)",
            "note": "; ".join(notes), "cmd": "CURVE BR"}


def h_yields(q):
    rows, errors = [], {}

    def add(name, fn):
        try:
            rows.append(fn())
        except (SourceError, ValueError, KeyError, LookupError, StopIteration) as e:
            errors[name] = str(e)

    if config.MODE == "fixtures":
        add("US", lambda: _row("US", ["Estados Unidos", "United States"], _fixture_table("US"), fixtures.SOURCE, "par"))
        add("EU", lambda: _row("EU", ["Zona do euro AAA", "Euro area AAA"], _fixture_table("EU"), fixtures.SOURCE, "spot"))
    else:
        add("US", lambda: {**_row("US", ["Estados Unidos (Treasury)", "United States (Treasury)"], us_curve(), ust.SOURCE, "par"), "cmd": "CURVE US"})
        add("EU", lambda: {**_row("EU", ["Zona do euro AAA (BCE)", "Euro area AAA (ECB)"], eu_curve("A"), ecb.SOURCE, "spot zero"), "cmd": "CURVE EU"})
        add("EU all", lambda: {**_row("EU", ["Zona do euro, todos (BCE)", "Euro area, all (ECB)"], eu_curve("C"), ecb.SOURCE, "spot zero"),
                               "cmd": "CURVE EU ALL"})

        def jp():
            from . import gmm  # gmm imports curves
            data, _, _ = cached("curve:jgb", TTL, jgb_boe.jgb)
            notes = []  # first business day of a month: the previous date comes from MoF's historical file (as in GMM)
            try:
                t = gmm._jgb_table(notes)
            except SourceError as e:
                t = compare_table(data["tenors"], data["rows"])
                if t["compare"].get("1D") is None:
                    notes.append({"pt": f"Δ 1D em branco: arquivo histórico do MoF indisponível ({e})"})
            return _row("JP", ["Japão (JGB)", "Japan (JGB)"], t, jgb_boe.MOF, "par",
                        note="; ".join(["1 mês/1 ano: só dentro do mês corrente (arquivo mensal do MoF)"] + [n["pt"] for n in notes]))

        def uk():
            data, ing, stale = cached("curve:boe", TTL, jgb_boe.gilts)
            return _row("UK", ["Reino Unido (gilts)", "United Kingdom (gilts)"], compare_table(data["tenors"], data["rows"]), jgb_boe.BOE,
                        "zero", y2=5, note="curto = 5 anos (série cupom zero do BoE)")

        add("JP", jp)
        add("UK", uk)
    add("BR", _br_row)
    return {"rows": rows, "errors": errors, "fixture": config.MODE == "fixtures"}


# ------------------------------------------------------------------ YIELDS spreads block (Etapa 4)
# US slope (FRED, constant-maturity Treasury): T10Y2Y = 10y − 2y, T10Y3M = 10y − 3m (bp); TIPS real yields DFII5 / DFII10
# and market breakevens T5YIE / T10YIE plus the 5y5y forward T5YIFR (%). Brazil analogue: DI1 5A − 1A and 10A − 2A (bp)
# from curveanalytics' local history of stored DI1 settlements (flat-forward at fixed DU vertices, no extrapolation; only
# the sessions the app has stored — CURVE BR backfills ~1 year). Percentile = share of the window ≤ today; z over the
# window; Δ in bp vs the value on or before 1W / 1M / 3M / 1Y back (credit.series_stats).

SPREAD_SERIES = [
    ("T10Y2Y", "2s10s EUA (10A − 2A)", "US 2s10s (10Y − 2Y)", "slope", 100.0),
    ("T10Y3M", "3m10y EUA (10A − 3M)", "US 3m10y (10Y − 3M)", "slope", 100.0),
    ("DFII5", "Juro real TIPS 5A", "TIPS real yield 5Y", "real", 1.0),
    ("DFII10", "Juro real TIPS 10A", "TIPS real yield 10Y", "real", 1.0),
    ("T5YIE", "Breakeven 5A", "5Y breakeven", "bei", 1.0),
    ("T10YIE", "Breakeven 10A", "10Y breakeven", "bei", 1.0),
    ("T5YIFR", "Inflação implícita 5A5A (forward)", "5Y5Y forward inflation", "bei", 1.0),
]
DI_SPREADS = [("DI1Y5Y", "DI 5A − 1A (Brasil)", "DI 5Y − 1Y (Brazil)", "1A", "5A"),
              ("DI2Y10Y", "DI 10A − 2A (Brasil)", "DI 10Y − 2Y (Brazil)", "2A", "10A")]


def di_spread_points(hist: list[dict], short: str, long: str) -> list[tuple[str, float]]:
    """(date, (long − short) × 100 bp) from curveanalytics history rows (rates in % at its VERTICES)."""
    from . import curveanalytics as ca
    labels = [lbl for _, lbl in ca.VERTICES]
    i, j = labels.index(short), labels.index(long)
    return [(h["date"], (h["rates"][j] - h["rates"][i]) * 100) for h in hist
            if h["rates"][i] is not None and h["rates"][j] is not None]


def yield_spreads(years: int = 10) -> dict:
    from . import credit, curveanalytics as ca
    years = max(1, min(40, years))
    rows, hist, errors = [], {}, {}
    data = credit.fetch_many([s[0] for s in SPREAD_SERIES], years)
    ing = []
    for sid, pt, en, kind, scale in SPREAD_SERIES:
        pts, meta = data[sid]
        pts = [(d, v * scale) for d, v in pts]
        if meta.get("error"):
            errors[sid] = meta["error"]
        if meta.get("ingested_at"):
            ing.append(meta["ingested_at"])
        unit = "bp" if kind == "slope" else "%"
        rows.append({"id": sid, "name": [pt, en], "kind": kind, "unit": unit, "region": "US",
                     **credit.series_stats(pts, 1.0 if unit == "bp" else 100.0), "stale": bool(meta.get("stale")),
                     "source": "FRED", "cmd": f"SERIES FRED:{sid}"})
        hist[sid] = credit.compact(pts)
    di_note = None
    try:
        fixture = config.MODE == "fixtures"
        if fixture:
            bars = ca._fixture_bars(brapi_futures.term_structure("DI1")["contracts"])
        else:
            bars = ca._stored_di_bars()
        dh = ca.history(bars, use_cache=not fixture)
        cut = (date.today() - timedelta(days=365 * years)).isoformat()
        dh = [h for h in dh if h["date"] >= cut]
        for sid, pt, en, a, b in DI_SPREADS:
            pts = di_spread_points(dh, a, b)
            rows.append({"id": sid, "name": [pt, en], "kind": "slope", "unit": "bp", "region": "BR",
                         **credit.series_stats(pts), "stale": False, "source": "B3 DI1 (brapi Pro)", "cmd": "CURVE BR"})
            hist[sid] = credit.compact(pts)
        di_note = {"pt": f"DI: histórico local de {len(dh)} pregões guardados (ajustes DI1); percentil e z só sobre eles. "
                         "CURVE BR (aba Regime, atualizar) completa ~1 ano de contratos.",
                   "en": f"DI: local history of {len(dh)} stored sessions (DI1 settlements); percentile and z over those only. "
                         "CURVE BR (Regime tab, refresh) backfills ~1 year of contracts."}
    except (SourceError, LookupError, ValueError) as e:
        errors["DI1"] = str(e)
    return {"rows": rows, "history": hist, "errors": errors, "years": years, "di_note": di_note,
            "ingested_at": min(ing) if ing else None, "fixture": config.MODE == "fixtures"}


def h_yield_spreads(q):
    """q: years= window for history, percentile and z (1–40, default 10)."""
    try:
        years = int(q.get("years") or 10)
    except ValueError:
        raise ValueError("years: inteiro de 1 a 40 / years: integer from 1 to 40")
    return yield_spreads(years)


ROUTES_GET = [
    (r"^/api/curve/([A-Za-z]{2})$", h_curve),
    (r"^/api/yields$", h_yields),
    (r"^/api/yields/spreads$", h_yield_spreads),
]
