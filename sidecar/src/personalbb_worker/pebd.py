"""PEBD: valuation bands (P/E, P/B, EV/EBITDA, P/S) of one B3 or US stock, point in time.

compute() is pure: daily closes and dated fundamentals in, the multiple history, its statistics and the band lines out.
gather() builds those inputs from the data the terminal already reads (app.h_prices; CVM DFP/ITR; SEC companyfacts).

A period's figures are used only from the day they were filed (CVM DT_RECEB of the stored version; SEC `filed`); a
figure without a filing date is used from its period end + ASSUMED_LAG_DAYS and counted as such. Everything is in
today's share units: closes restated for splits, filed share counts multiplied by the later splits.

Formulas, per day d with close P and the latest period (by period end) filed on or before d, TTM total V, shares N,
claims C (net debt + minorities, EV/EBITDA only):
  value = V / N;  claim = C / N;  multiple = (P + claim) / value  (null when value <= 0 or P + claim <= 0)
  band price at level m = m * value - claim
Levels: mean, mean +-1 and +-2 sample standard deviations of the daily multiples of the window.
"""

import math
import statistics
import zipfile
from datetime import date, timedelta

from . import config, fixtures

METRICS = ("PE", "PB", "EVEBITDA", "PS")
YEARS = (3, 5, 10)
ASSUMED_LAG_DAYS = 90
MAX_PERIOD_AGE_DAYS = 550      # older than this, a period no longer describes the company
SHARE_JUMP = 0.05              # split-adjusted count change between periods worth a warning
BANDS = (("m2", -2), ("m1", -1), ("mean", 0), ("p1", 1), ("p2", 2))


def msg(pt: str, en: str) -> list[str]:
    return [pt, en]


# ------------------------------------------------------------------ pure calculation

def _years_back(day: str, years: int) -> str:
    d = date.fromisoformat(day)
    try:
        return d.replace(year=d.year - years).isoformat()
    except ValueError:  # 29 February
        return d.replace(year=d.year - years, day=28).isoformat()


def prepare(points: list[dict]) -> list[dict]:
    """Adds `from` (first day the figures may be used) and `basis`; sorted by that day."""
    out = []
    for p in points:
        av = str(p.get("available") or "")[:10] or None
        start = av or (date.fromisoformat(p["period_end"]) + timedelta(days=ASSUMED_LAG_DAYS)).isoformat()
        out.append({**p, "available": av, "from": start, "basis": "filed" if av else "assumed"})
    return sorted(out, key=lambda p: (p["from"], p["period_end"]))


def _per_share(p: dict, metric: str) -> tuple[float | None, float, str | None]:
    """(value per share, claims per share, reason it has none)."""
    total, shares = (p.get("ttm") or {}).get(metric), p.get("shares")
    if total is None:
        return None, 0.0, (p.get("reasons") or {}).get(metric) or "missing"
    if not shares or shares <= 0:
        return None, 0.0, "no_shares"
    claim = 0.0
    if metric == "EVEBITDA":
        if p.get("claims") is None:
            return None, 0.0, "missing_net_debt"
        claim = p["claims"] / shares
    return total / shares, claim, None


def _day(p: dict | None, day: str, price: float, metric: str) -> dict:
    row = {"date": day, "price": price, "multiple": None, "value": None, "claim": None, "period_end": None,
           "available": None, "basis": None, "reason": None}
    if p is None:
        row["reason"] = "not_filed_yet"
        return row
    row.update(period_end=p["period_end"], available=p["available"], basis=p["basis"])
    if (date.fromisoformat(day) - date.fromisoformat(p["period_end"])).days > MAX_PERIOD_AGE_DAYS:
        row["reason"] = "stale"
        return row
    value, claim, reason = _per_share(p, metric)
    if reason:
        row["reason"] = reason
        return row
    row.update(value=value, claim=claim)
    if value <= 0:
        row["reason"] = "negative"
    elif price + claim <= 0:
        row["reason"] = "negative_ev"
    else:
        row["multiple"] = (price + claim) / value
    return row


def stats(values: list[float], current: float | None) -> dict:
    n = len(values)
    if not n:
        return {"n": 0, "mean": None, "median": None, "std": None, "min": None, "max": None, "percentile": None,
                "sigmas": None, "current": current}
    mean = statistics.fmean(values)
    std = statistics.stdev(values) if n > 1 else None
    return {"n": n, "mean": mean, "median": statistics.median(values), "std": std, "min": min(values), "max": max(values),
            "percentile": None if current is None else 100.0 * sum(v <= current for v in values) / n,
            "sigmas": (current - mean) / std if current is not None and std else None, "current": current}


def compute(prices: list[tuple[str, float]], points: list[dict], metric: str = "PE", years: int = 5) -> dict:
    """prices: (date, close) in today's share units. points: {period_end, available|None, shares, ttm: {metric: total},
    claims, reasons?}."""
    if metric not in METRICS:
        raise ValueError(f"múltiplo deve ser um de {', '.join(METRICS)} / multiple must be one of {', '.join(METRICS)}")
    prices = sorted((d, float(c)) for d, c in prices if c is not None and math.isfinite(float(c)) and c > 0)
    if not prices:
        raise LookupError("sem histórico de preços / no price history")
    pts = prepare(points)
    cut = _years_back(prices[-1][0], years)
    series, i, known = [], 0, None
    for day, price in prices:
        while i < len(pts) and pts[i]["from"] <= day:
            # a late (restated) filing of an older period never replaces a newer one
            if known is None or pts[i]["period_end"] >= known["period_end"]:
                known = pts[i]
            i += 1
        if day >= cut:
            series.append(_day(known, day, price, metric))
    last = series[-1]
    s = stats([r["multiple"] for r in series if r["multiple"] is not None], last["multiple"])

    levels, today = {}, {}
    for key, k in BANDS:
        level = None if s["mean"] is None or (k and s["std"] is None) else s["mean"] + k * (s["std"] or 0.0)
        levels[key] = level if level is not None and level > 0 else None
    lines = {key: [None if levels[key] is None or r["value"] is None or r["value"] <= 0
                   else levels[key] * r["value"] - r["claim"] for r in series] for key, _ in BANDS}
    for key, level in [*levels.items(), ("median", s["median"]), ("min", s["min"]), ("max", s["max"])]:
        ok = level is not None and last["value"] is not None and last["value"] > 0
        price = level * last["value"] - last["claim"] if ok else None
        today[key] = {"level": level, "price": price,
                      "upside": price / last["price"] - 1 if price is not None and price > 0 else None}

    reasons: dict[str, int] = {}
    for r in series:
        if r["reason"]:
            reasons[r["reason"]] = reasons.get(r["reason"], 0) + 1
    warnings = []
    span = (date.fromisoformat(series[-1]["date"]) - date.fromisoformat(series[0]["date"])).days
    valid = [r["date"] for r in series if r["multiple"] is not None]
    if span < years * 365 - 45:
        warnings.append(msg(f"Histórico de preços curto: {series[0]['date']} em diante, não os {years} anos pedidos.",
                            f"Short price history: from {series[0]['date']}, not the {years} years asked for."))
    if valid and len(valid) < 0.8 * len(series):
        warnings.append(msg(f"Só {len(valid)} de {len(series)} dias têm múltiplo (desde {valid[0]}).",
                            f"Only {len(valid)} of {len(series)} days have a multiple (from {valid[0]})."))
    if len(valid) < 60:
        warnings.append(msg("Menos de 60 observações: estatísticas pouco confiáveis.",
                            "Fewer than 60 observations: statistics are unreliable."))
    if reasons.get("negative") or reasons.get("negative_ev"):
        n = reasons.get("negative", 0) + reasons.get("negative_ev", 0)
        warnings.append(msg(f"{n} dias sem múltiplo por denominador zero ou negativo (ou EV negativo): ficam vazios e fora das estatísticas.",
                            f"{n} days with no multiple (zero or negative denominator, or negative EV): left empty and out of the statistics."))
    used = {r["period_end"] for r in series if r["period_end"]}
    assumed = sum(1 for p in pts if p["basis"] == "assumed" and p["period_end"] in used)
    if assumed:
        warnings.append(msg(f"{assumed} período(s) sem data de entrega: usados a partir do fim do período + {ASSUMED_LAG_DAYS} dias.",
                            f"{assumed} period(s) without a filing date: used from period end + {ASSUMED_LAG_DAYS} days."))
    counts = sorted((p["period_end"], p["shares"]) for p in pts if p.get("shares") and p["period_end"] in used)
    jumps = [b[0] for a, b in zip(counts, counts[1:]) if abs(b[1] / a[1] - 1) > SHARE_JUMP]
    if jumps:
        warnings.append(msg(f"Quantidade de ações mudou mais de {SHARE_JUMP:.0%} (já ajustada por desdobramentos) em: {', '.join(jumps)}.",
                            f"Share count changed more than {SHARE_JUMP:.0%} (splits already adjusted) at: {', '.join(jumps)}."))
    return {"metric": metric, "years": years, "from": series[0]["date"], "to": series[-1]["date"], "series": series,
            "stats": s, "levels": levels, "lines": lines, "today": today, "current": last, "null_days": reasons,
            "warnings": warnings}


# ------------------------------------------------------------------ data: Brazil (CVM)

def _br_counts(cnpj: str | None, years: range) -> dict[tuple[str, str, int], float]:
    """{(doc, period end, version): total - treasury} from the composição do capital files (2020 on)."""
    from . import dcf
    from .sources import cvm
    out: dict = {}
    for doc in ("DFP", "ITR"):
        for y in years:
            if not cnpj or y < 2020:
                continue
            try:
                path, _ = cvm._doc_zip(doc, y)
                with zipfile.ZipFile(path) as z:
                    member = next((n for n in z.namelist() if "composicao_capital" in n), None)
                    if not member:
                        continue
                    with z.open(member) as fh:
                        for r in cvm._reader(fh):
                            if (r.get("CNPJ_CIA") or "").strip() != cnpj:
                                continue
                            tot = dcf._num(r.get("QT_ACAO_TOTAL_CAP_INTEGR"))
                            if tot:
                                n = tot - (dcf._num(r.get("QT_ACAO_TOTAL_TESOURO")) or 0.0)
                                out[(doc, r.get("DT_REFER") or "", int(r.get("VERSAO") or 1))] = n
            except Exception:
                continue
    return out


def _totals(f: dict) -> tuple[dict, float | None, dict]:
    """(TTM totals per multiple, claims, reasons) of one dcf field set (br_fields / _us_fields)."""
    bank = bool(f.get("bank_layout"))
    ebitda = f["ebit"] + f["da"] if not bank and f.get("ebit") is not None and f.get("da") is not None else None
    claims = f["net_debt"] + (f.get("minorities") or 0.0) if f.get("net_debt") is not None else None
    ttm = {"PE": f.get("ni"), "PB": f.get("equity"), "EVEBITDA": ebitda, "PS": f.get("revenue")}
    reasons = {"EVEBITDA": "financial" if bank else "missing_da" if f.get("da") is None else "missing"}
    return ttm, claims, reasons


def _br_points(sec: dict, years: int, events, price_on, errors: dict) -> list[dict]:
    from . import dcf
    from .sources import cvm
    cd = cvm._norm_cvm(sec["cd_cvm"])
    y1 = date.today().year
    span = range(y1 - years - 1, y1 + 1)
    for doc in ("DFP", "ITR"):
        for y in span:
            try:
                cvm.load_facts(cd, doc, y)
            except Exception as e:
                errors[f"{doc} {y}"] = str(e)
    counts = _br_counts(sec.get("cnpj") or (cvm.company(cd) or {}).get("cnpj"), span)

    def point(doc, v, rows, fields, available):
        end, ver = v["dt_refer"], int(v["versao"])
        ttm, claims, reasons = _totals(fields)
        eps = dcf.eps_shares(rows)
        factor = dcf.event_factor(events or [], end)
        n, basis = counts.get((doc, end, ver)), "composicao_capital"
        if n:
            k, status = dcf.eps_scale(n, eps)  # many filers report thousands: the filing's own EPS says which
            if status is None and available:
                k = dcf.verify_share_scale(n * factor, price_on(available[:10]), fields.get("equity"))[0]
            n *= k
        elif eps:
            n, basis = (eps["low"] + eps["high"]) / 2, "implied_eps"
        return {"period_end": end, "available": available, "shares": n * factor if n else None, "ttm": ttm,
                "claims": claims, "reasons": reasons, "shares_basis": basis if n else None, "doc": doc, "version": ver}

    annual, out = [], []
    for v in dcf._pit_versions(cd, "DFP", None, None):
        rows = dcf._br_rows(cd, "DFP", v["dt_refer"], v["versao"])
        f = dcf.br_fields(dcf.fact_set(rows, "ÚLTIMO"))
        av = dcf._meta(rows)["available_at"]
        annual.append((v["dt_refer"], av, f))
        out.append(point("DFP", v, rows, f, av))
    for v in dcf._pit_versions(cd, "ITR", None, None):
        rows = dcf._br_rows(cd, "ITR", v["dt_refer"], v["versao"])
        end = v["dt_refer"]
        prior_end = max((r["dt_fim"] for r in rows if r["ordem"] == "PENÚLTIMO" and r["statement"] == "DRE" and r.get("dt_fim")), default=None)
        fy = next((a for a in reversed(annual) if prior_end and prior_end < a[0] < end), None)
        if not fy:
            continue
        cur, prior = dcf.br_fields(dcf.fact_set(rows, "ÚLTIMO")), dcf.br_fields(dcf.fact_set(rows, "PENÚLTIMO"))
        av = dcf._meta(rows)["available_at"]
        # the 12 months need the last annual report too: known once both were filed
        known = max(av[:10], fy[1][:10]) if av and fy[1] else None
        out.append(point("ITR", v, rows, dcf.ltm_combine(cur, fy[2], prior), known))
    return out


# ------------------------------------------------------------------ data: United States (SEC)

US_CONCEPTS_EXTRA = ["WeightedAverageNumberOfDilutedSharesOutstanding", "WeightedAverageNumberOfSharesOutstandingBasic"]


def us_points(facts: dict, splits: list[tuple[str, float]], since: str) -> list[dict]:
    """One point per period end >= since, with what its FIRST filing (and earlier ones) said. Pure.
    splits: (ex-date, new shares per old)."""
    from . import dcf, wacc
    from .sources import edgar
    everything = (facts.get("facts") or {}).get("us-gaap") or {}
    names = [c for group in (*dcf.US_FLOW.values(), *dcf.US_INST.values(), US_CONCEPTS_EXTRA) for c in group]
    gaap = {c: everything[c] for c in names if c in everything}
    dei = (((facts.get("facts") or {}).get("dei") or {}).get("EntityCommonStockSharesOutstanding") or {}).get("units", {}).get("shares") or []
    forms = edgar.ANNUAL_FORMS + edgar.QUARTER_FORMS

    def usd(g, c, unit="USD"):
        return ((g.get(c) or {}).get("units") or {}).get(unit) or []

    first: dict[str, str] = {}
    for key, group in (("revenue", dcf.US_FLOW["revenue"]), ("ni", dcf.US_FLOW["ni"]), ("equity", dcf.US_INST["equity"])):
        for c in group:
            for f in usd(gaap, c):
                if f.get("form") in forms and f.get("filed") and f["end"] >= since:
                    first[f["end"]] = min(first.get(f["end"], f["filed"]), f["filed"])

    out = []
    for end, filed in sorted(first.items()):
        g = wacc.filed_by(gaap, filed)
        annual_ends = set()
        for c in (*dcf.US_FLOW["revenue"], *dcf.US_FLOW["ni"]):
            annual_ends |= {f["end"] for f in usd(g, c) if f.get("form") in edgar.ANNUAL_FORMS and f.get("start")
                            and 350 <= dcf._span(f) <= 380}
        flows = {}
        for k, group in dcf.US_FLOW.items():
            flows[k] = None
            for c in group:
                hit = [f for f in usd(g, c) if f.get("form") in edgar.ANNUAL_FORMS and f["end"] == end and f.get("start")
                       and 350 <= dcf._span(f) <= 380]
                if hit:
                    flows[k] = float(max(hit, key=lambda f: f["filed"])["val"])
                    break
            if flows[k] is None and end not in annual_ends:
                before = [e for e in annual_ends if e < end and (date.fromisoformat(end) - date.fromisoformat(e)).days < 340]
                got = dcf.us_ltm(g, group, max(before)) if before else None
                flows[k] = got[0] if got and got[1] == end else None
        inst = {}
        for k, group in dcf.US_INST.items():
            inst[k] = None
            for c in group:
                hit = [f for f in usd(g, c) if f.get("form") in forms and f["end"] == end and not f.get("start")]
                if hit:
                    inst[k] = float(max(hit, key=lambda f: f["filed"])["val"])
                    break
        fields = dcf._us_fields(flows, inst)
        ttm, claims, reasons = _totals(fields)
        # shares: the cover-page count known then (in the units of its own day), else the diluted weighted average
        n = counted = basis = None
        cover = [p for p in dei if p.get("filed") and p["filed"] <= filed and p.get("val")]
        if cover:
            p = max(cover, key=lambda x: (x.get("end") or "", x["filed"]))
            if (date.fromisoformat(end) - date.fromisoformat(p["end"])).days <= 200:
                n, counted, basis = float(p["val"]), p["end"], "dei_cover"
        if n is None:
            for c in US_CONCEPTS_EXTRA:
                hit = [f for f in usd(g, c, "shares") if f["end"] == end and f.get("val")]
                if hit:
                    n, counted, basis = float(min(hit, key=lambda f: dcf._span(f) or 0)["val"]), filed, "weighted_average"
                    break
        if n:
            n *= math.prod([k for d, k in splits if d > counted])
        out.append({"period_end": end, "available": filed, "shares": n, "ttm": ttm, "claims": claims,
                    "reasons": reasons, "shares_basis": basis, "doc": "SEC", "version": 1})
    return out


# ------------------------------------------------------------------ data: fixtures

FIXTURE_SHARES = 10_000_000.0  # DEMO3 is fictitious and its fixture has no share count


def fixture_points() -> list[dict]:
    st = {s: fixtures.statement(s) for s in ("DRE", "BPA", "BPP")}
    out = []
    for i, col in enumerate(st["DRE"]["columns"]):
        end = col.split("|")[-1]

        def val(stmt, code):
            own = next((c for c in st[stmt]["columns"] if c.split("|")[-1] == end), None)
            row = next((r for r in st[stmt]["rows"] if r["code"] == code), None)
            v = row["values"].get(own) if row and own else None
            return None if v is None else v * 1000.0

        out.append({"period_end": end, "available": st["DRE"]["available_at"] if i == 0 else None,
                    "shares": FIXTURE_SHARES, "claims": None, "doc": "DFP", "version": 1, "shares_basis": "fixture",
                    "ttm": {"PE": val("DRE", "3.11"), "PB": val("BPP", "2.03"), "PS": val("DRE", "3.01"), "EVEBITDA": None},
                    "reasons": {"EVEBITDA": "missing_da"}})
    return out


# ------------------------------------------------------------------ inputs and route

def _unit_ratio(ticker: str, price: float, shares: float | None) -> float | None:
    """Shares per traded unit of a B3 "11" ticker, from the quote's market cap: total shares ÷ (cap ÷ price), when it
    is close to a whole number. None when it cannot be told."""
    from . import app
    try:
        cap = (app.h_security({}, ticker).get("quote") or {}).get("market_cap")
    except Exception:
        return None
    if not cap or not shares or not price:
        return None
    r = shares / (cap / price)
    k = round(r)
    return float(k) if 1 <= k <= 10 and abs(r - k) <= 0.12 * k ** 0.5 else None


def gather(ticker: str, years: int) -> dict:
    from . import app, markets
    t = ticker.upper()
    route = markets.route(t)
    if route is not None and route.market != "US":
        raise ValueError(f"{t}: PEBD cobre ações brasileiras e americanas / {t}: PEBD covers Brazilian and US stocks")
    errors: dict = {}
    warnings: list = []
    sec = app.resolve(t) if route is None else None
    fixture = bool(sec and sec.get("source") == fixtures.SOURCE)
    if config.MODE == "fixtures" and not fixture:
        raise LookupError("modo fixtures: só DEMO3 / fixtures mode: DEMO3 only")
    px = app.h_prices({}, t)
    bars = [b for b in px["bars"] if b.get("close")]
    if not bars:
        raise LookupError("sem histórico de preços / no price history")
    errors.update({f"price.{i}": e for i, e in enumerate(px.get("errors") or [])})
    prices = [(b["date"], b["close"] / (b.get("split_adj") or 1.0)) for b in bars]  # today's share units

    def price_on(day: str) -> float:
        return next((c for d, c in reversed(prices) if d <= day), prices[0][1])

    out = {"ticker": t, "name": (px.get("security") or {}).get("name"), "prices": prices, "warnings": warnings,
           "errors": errors, "price_sources": px.get("sources") or []}
    if fixture:
        warnings.append(msg("Dados fictícios (FIXTURE), com quantidade de ações sintética.",
                            "Fictitious data (FIXTURE), with a synthetic share count."))
        return {**out, "market": "BR", "currency": "BRL", "points": fixture_points(), "sources": [fixtures.SOURCE]}
    if route is None:
        from . import dcf
        app._need_cvm(sec)
        if px.get("cotahist_units") == "raw":
            events = None
        else:
            events = dcf._share_events(t)[0]
        if events is None:
            warnings.append(msg("Eventos de ações (desdobramentos/grupamentos) indisponíveis: as quantidades não foram ajustadas; um evento no período distorce o múltiplo.",
                                "Share events (splits/reverse splits) unavailable: counts not adjusted; an event inside the window distorts the multiple."))
        points = _br_points(sec, years, events, price_on, errors)
        if t.endswith("11") and points:
            latest = max((p for p in points if p["shares"]), key=lambda p: p["period_end"], default=None)
            k = _unit_ratio(t, prices[-1][1], latest and latest["shares"])
            if k is None:
                points = [{**p, "shares": None} for p in points]
                warnings.append(msg("Unit (final 11): não foi possível saber quantas ações ela reúne, então não há múltiplo.",
                                    "Unit (ending 11): the number of shares in it could not be determined, so there is no multiple."))
            elif k != 1:
                points = [{**p, "shares": p["shares"] / k if p["shares"] else None} for p in points]
                warnings.append(msg(f"Unit: {k:g} ações por unit, inferido do valor de mercado da cotação de hoje e aplicado a todo o período.",
                                    f"Unit: {k:g} shares per unit, inferred from today's quoted market cap and applied to the whole window."))
        if any(p["shares_basis"] == "implied_eps" for p in points):
            warnings.append(msg("Períodos sem composição do capital (antes de 2020): ações implícitas no lucro ÷ LPA do documento (aproximação).",
                                "Periods without the capital table (before 2020): shares implied by the filing's net income ÷ EPS (approximation)."))
        warnings.append(msg("A CVM guarda só os números da última versão: um documento reapresentado só conta a partir da reapresentação.",
                            "CVM keeps only the last version's numbers: a restated filing counts only from its resubmission."))
        return {**out, "market": "BR", "currency": "BRL", "points": points,
                "sources": ["CVM DFP/ITR (DT_RECEB)", "CVM composição do capital"]}
    from .sources import edgar
    row = edgar.lookup(route.symbol)
    if not row:
        raise LookupError(f"{route.symbol}: CIK não encontrado (defina SEC_USER_AGENT em SOURCES) / {route.symbol}: CIK not found (set SEC_USER_AGENT in SOURCES)")
    facts, _ = edgar.companyfacts(int(row["cik"]))
    splits = []
    for a, b in zip(bars, bars[1:]):
        x, y = a.get("split_adj") or 1.0, b.get("split_adj") or 1.0
        if abs(x / y - 1) > 1e-9:
            splits.append((b["date"], x / y))
    since = (date.today() - timedelta(days=366 * (years + 2))).isoformat()
    points = us_points(facts, splits, since)
    if not points:
        warnings.append(msg("Sem dados us-gaap na SEC (emissor estrangeiro em IFRS?).",
                            "No us-gaap data at the SEC (foreign IFRS filer?)."))
    elif any(f.get("form") in ("20-F", "40-F") for c in (facts["facts"].get("us-gaap") or {}).values()
             for u in c.get("units", {}).values() for f in u[-1:]):
        warnings.append(msg("Emissor estrangeiro: a razão ADR/ação não é aplicada; o múltiplo pode estar em outra escala.",
                            "Foreign filer: the ADR/share ratio is not applied; the multiple may be off by that factor."))
    out["name"] = out["name"] or row.get("name")
    return {**out, "market": "US", "currency": "USD", "points": points,
            "sources": ["SEC EDGAR companyfacts (filed)", "SEC dei"]}


def pebd(ticker: str, metric: str = "PE", years: int = 5) -> dict:
    metric = metric.upper()
    if metric not in METRICS:
        raise ValueError(f"múltiplo deve ser um de {', '.join(METRICS)} / multiple must be one of {', '.join(METRICS)}")
    if years not in YEARS:
        raise ValueError("janela deve ser 3, 5 ou 10 anos / window must be 3, 5 or 10 years")
    g = gather(ticker, years)
    out = compute(g["prices"], g["points"], metric, years)
    out["warnings"] = g["warnings"] + out["warnings"]
    end = out["current"]["period_end"]
    used = next((p for p in g["points"] if p["period_end"] == end and p["shares"]), None)
    out.update({k: g[k] for k in ("ticker", "name", "market", "currency", "sources", "price_sources", "errors")})
    out["shares_basis"] = used and used.get("shares_basis")
    return out


def h_pebd(q, ticker):
    """PEBD: P/E, P/B, EV/EBITDA or P/S bands, each fundamental used from its filing date.

    q: metric= PE|PB|EVEBITDA|PS (default PE); years= 3|5|10 (default 5)"""
    years = str(q.get("years") or "5").upper().rstrip("Y")
    return pebd(ticker, str(q.get("metric") or "PE"), int(years) if years.isdigit() else 0)


ROUTES_GET = [(r"^/api/pebd/([A-Za-z0-9._^=\-]+)$", h_pebd)]
