"""LINE: Global Commodity Flows — physical flows drawn as a node diagram, each figure from its publisher.

  European gas (regional, hubs, storage, LNG send-out)   ENTSOG daily physical flows; storage levels from Eurostat (monthly)
  European power                                         energy-charts.info (ENTSO-E) cross-border flows; Elexon for GB
  US gas and LNG                                         EIA bulk file (no key)
  US petroleum: between PADDs, crude exports             EIA dnav spreadsheets (no key)
  Brazil farm exports by destination                     Comex Stat (MDIC)
  World trade (crude, LNG, coal, ores, grain…)           UN Comtrade, importers' annual customs returns
  Chokepoints                                            IMF PortWatch transits (through krnsx)

A page is {nodes, edges}: an edge has a value, the previous value, its 30-day (or 12-period) mean, the legs it adds and the
ones that did not report. A leg that did not report is listed, never counted as zero; a missing edge is null ("n/a").
/api/line/history serves one edge's own history and /api/line/hourly the hourly gas flow where the operators publish it.
The gas edges are also securities (EGTNONWE.IDX…) when macroseries offers register_ext, so DES, HP, GP and SEAG take them."""

import hashlib
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

from . import dsetgeo, flowpages, krns, krnsx, macroseries, store
from .kvcache import cached
from .net import SourceError, now_iso
from .sources import comexdest, comtrade, eia_bulk, energycharts, entsog, estatgas

PAGE_TTL = 1800
WINDOW = 31                 # days of the daily-flow window behind a page (mean, sparkline, change)
COVER = 0.85                # share of the window's active legs a gas day needs to be the default day
CHANGE_MIN, CHANGE_PCT = 5.0, 0.10   # a flow is highlighted when it moved by both (MCM/d and share) on the day
HISTORY_YEARS, HISTORY_MAX = 6, 10
BUDGET = 16.0               # seconds a history request may spend before it answers with what it has
MCM = "MCM/d"
CBPF = (("de", "Germany"), ("fr", "France"), ("es", "Spain"), ("pl", "Poland"), ("hu", "Hungary"), ("it", "Italy"), ("dk", "Denmark"))
POWER_POS = {"United Kingdom": (0, 0.6), "Norway": (1.2, 0), "Sweden": (2.2, 0), "Denmark": (1.7, 0.85), "Netherlands": (0.75, 1.1), "Belgium": (0.6, 1.95),
             "Luxembourg": (1.1, 2.4), "Germany": (1.7, 1.8), "Poland": (2.7, 1.3), "Lithuania": (3.5, 0.6), "Czech Republic": (2.5, 2.1),
             "Slovakia": (3.2, 2.1), "Austria": (2.2, 2.85), "Hungary": (3.0, 2.85), "Switzerland": (1.4, 3.1), "France": (0.6, 2.95), "Spain": (0.1, 3.75),
             "Portugal": (0.1, 4.55), "Italy": (1.7, 3.9), "Slovenia": (2.4, 3.65), "Croatia": (2.9, 4.4), "Serbia": (3.6, 3.65), "Romania": (3.8, 2.85),
             "Ukraine": (3.9, 1.6), "Greece": (2.2, 4.6), "Malta": (1.4, 4.7), "Montenegro": (3.4, 4.5)}
PADDS = {"10": (["PADD 1 · Costa Leste", "PADD 1 · East Coast"], 3, 1), "20": (["PADD 2 · Meio-Oeste", "PADD 2 · Midwest"], 1.8, 0.5),
         "30": (["PADD 3 · Golfo", "PADD 3 · Gulf Coast"], 1.8, 2.6), "40": (["PADD 4 · Rochosas", "PADD 4 · Rocky Mountain"], 0.7, 1.3),
         "50": (["PADD 5 · Costa Oeste", "PADD 5 · West Coast"], 0, 2.4)}
PADD_PAIRS = [(a, b) for a in PADDS for b in PADDS if a != b]
# Comtrade pages: HS heading, importing reporters (M49), unit. Each tuple of reporters is one call.
TRADE = {
    "CRUDE": ("2709", ((156, 699, 842, 392, 410), (276, 528, 380, 724, 764)), "BRENT.CMD"),
    "LNG": ("271111", ((156, 392, 410, 699, 826), (251, 724, 380, 528, 56)), None),
    "REFINED": ("2710", ((702, 842, 528, 36), (251, 484, 826, 360)), None),
    "COAL": ("2701", ((156, 699, 392, 410, 704), (792, 276, 528, 458, 608)), None),
    "IRON": ("2601", ((156, 392, 410, 276), (528, 792, 704, 458)), None),
    "COPPER": ("2603", ((156, 392, 410, 699), (276, 724, 100, 608)), None),
    "SOY": ("1201", ((156, 484, 276, 528), (392, 764, 818, 360)), None),
    "CORN": ("1005", ((156, 392, 410, 484), (704, 724, 818, 170)), None),
    "WHEAT": ("1001", ((360, 818, 792, 156), (392, 380, 608, 76)), None),
    "APACLNG": ("271111", ((156, 392, 410, 699), (764, 702, 360, 608)), None),
}
TOP_SIDE = 12
BR_CROPS = {"1201": ["Soja", "Soybeans"], "1005": ["Milho", "Corn"], "1701": ["Açúcar", "Sugar"], "0901": ["Café", "Coffee"], "2304": ["Farelo", "Soybean meal"]}


def _note(pt: str, en: str) -> list[str]:
    return [pt, en]


def _round(x, n: int = 2):
    return None if x is None else round(x, n)


def _bad(pt: str, en: str) -> ValueError:
    return ValueError(f"{pt} / {en}")


# ------------------------------------------------------------------ ENTSOG edges (pure)

def split(leg: str) -> tuple[float, str]:
    return (-1.0, leg[1:]) if leg.startswith("-") else (1.0, leg)


def ids(legs) -> list[str]:
    return [split(x)[1] for x in legs]


def edge_day(legs, rows: dict, day: str) -> tuple[float | None, list[str], list[str]]:
    """(net MCM or None, legs without a value that day though they reported in the window, legs silent in the window)."""
    total, some, missing, silent = 0.0, False, [], []
    for leg in legs:
        sign, lid = split(leg)
        days = rows.get(lid)
        if not days:
            silent.append(lid)
            continue
        cell = days.get(day)
        if cell is None:
            missing.append(lid)
            continue
        total, some = total + sign * cell[0], True
    return (entsog.mcm(total) if some else None), missing, silent


def default_day(legs, rows: dict, upto: str | None = None) -> str | None:
    """Newest gas day with COVER of the active legs reported; the best-covered one when none reaches it."""
    active = [x for x in set(legs) if rows.get(x)]
    days: dict[str, int] = {}
    for x in active:
        for d in rows[x]:
            if upto is None or d <= upto:
                days[d] = days.get(d, 0) + 1
    if not days:
        return None
    good = [d for d, n in days.items() if n >= COVER * len(active)]
    return max(good) if good else max(days, key=lambda d: (days[d], d))


def changed(value, prev) -> bool:
    if value is None or prev is None:
        return False
    d = abs(value - prev)
    return d >= CHANGE_MIN and d >= CHANGE_PCT * max(abs(prev), 1e-9)


def build_edges(defs, rows: dict, day: str) -> list[dict]:
    window = sorted({d for legs in (e[3] for e in defs) for x in ids(legs) for d in rows.get(x, {}) if d <= day})
    prev_day = window[-2] if len(window) > 1 and window[-1] == day else None
    out = []
    for eid, a, b, legs, note in defs:
        value, missing, silent = edge_day(legs, rows, day)
        prev = edge_day(legs, rows, prev_day)[0] if prev_day else None
        spark = []
        for d in window:
            v, miss, _ = edge_day(legs, rows, d)
            spark.append(None if miss else _round(v))
        full = [v for v in spark if v is not None]
        detail = []
        for leg in legs:
            sign, lid = split(leg)
            cell = (rows.get(lid) or {}).get(day)
            name = cell[2] if cell else next((c[2] for c in (rows.get(lid) or {}).values()), lid.upper())
            detail.append({"id": lid, "name": name, "sign": int(sign), "dir": "entry" if lid.endswith("entry") else "exit",
                           "value": _round(entsog.mcm(cell[0])) if cell else None, "confirmed": bool(cell and cell[1]),
                           "state": "ok" if cell else "missing" if lid in missing else "silent"})
        out.append({"id": eid, "from": a, "to": b, "value": _round(value), "prev": _round(prev),
                    "chg": _round(value - prev) if value is not None and prev is not None else None,
                    "avg": _round(sum(full) / len(full)) if full else None, "changed": changed(value, prev), "partial": bool(missing),
                    "missing": missing, "silent": silent, "legs": detail, "note": note, "spark": spark[-30:], "sec": sec_id(eid)})
    return out


# ------------------------------------------------------------------ ENTSOG pages

def _parse_day(text: str | None) -> date | None:
    if not text:
        return None
    try:
        d = date.fromisoformat(text)
    except ValueError:
        raise _bad("data: AAAA-MM-DD", "date: YYYY-MM-DD") from None
    if not date(2014, 1, 1) <= d <= date.today():
        raise _bad("data fora do intervalo (2014 a hoje)", "date out of range (2014 to today)")
    return d


def _window(tag: str, legs: list[str], end: date) -> tuple[dict, str, bool]:
    start = end - timedelta(days=WINDOW)
    old = (date.today() - end).days > 6
    sig = hashlib.sha1(" ".join(sorted(legs)).encode()).hexdigest()[:10]
    return cached(f"line:entsog:{tag}:{sig}:{end.isoformat()}", 86400 if old else PAGE_TTL, lambda: entsog.flows(legs, start, end))


def _entsog_page(pid: str, defs, nodes: dict, asked: date | None, notes: list) -> dict:
    end = asked or date.today() - timedelta(days=1)
    legs = sorted({x for e in defs for x in ids(e[3])})
    rows, ing, stale = _window(pid, legs, end)
    day = default_day(legs, rows, end.isoformat())
    if asked and any(asked.isoformat() in (rows.get(x) or {}) for x in legs):
        day = asked.isoformat()
    if not day:
        raise SourceError(entsog.SOURCE, "nenhum fluxo publicado na janela / no flow published in the window")
    active = [x for x in legs if rows.get(x)]
    reported = sum(1 for x in active if day in rows[x])
    confirmed = sum(1 for x in active if day in rows[x] and rows[x][day][1])
    return {"nodes": [{"id": k, "label": [v[0], v[1]], "x": v[2], "y": v[3], "codes": v[4]} for k, v in nodes.items()],
            "edges": build_edges(defs, rows, day), "unit": MCM, "freq": "D", "date": day, "layout": "graph", "dated": True,
            "coverage": {"reported": reported, "active": len(active), "confirmed": confirmed},
            "source": "ENTSOG Transparency Platform", "url": entsog.PAGE, "ingested_at": ing, "stale": stale,
            "notes": [_note(f"kWh por dia-gás (06h–06h CET) ÷ {entsog.GCV} kWh/m³: MCM/d aproximado; valores provisórios até a confirmação dos operadores "
                            f"({confirmed} de {reported} pontos confirmados).",
                            f"kWh per gas day (06:00–06:00 CET) ÷ {entsog.GCV} kWh/m³: approximate MCM/d; provisional until the operators confirm "
                            f"({confirmed} of {reported} points confirmed)."),
                      _note(f"Setas brancas: mudança de {CHANGE_MIN:.0f} MCM/d e {CHANGE_PCT:.0%} ou mais contra o dia-gás anterior.",
                            f"White arrows: a move of at least {CHANGE_MIN:.0f} MCM/d and {CHANGE_PCT:.0%} from the previous gas day."), *notes]}


def _page_eugas(asked, q):
    return _entsog_page("EUGAS", flowpages.REGIONAL_EDGES, flowpages.REGIONAL_NODES, asked, [])


def _page_euhubs(asked, q):
    return _entsog_page("EUHUBS", flowpages.HUB_EDGES, flowpages.HUB_NODES, asked, [
        _note("Fluxo físico líquido em cada fronteira entre zonas de negociação; não é volume negociado no hub.",
              "Net physical flow across each border between trading zones; not volume traded at the hub.")])


def lng_defs():
    nodes, defs = {}, []
    order = list(flowpages.LNG_COUNTRIES)
    for lid, name in flowpages.TERMINALS.items():
        cc = lid[:2].upper()
        nodes[lid] = (name, name, 0, order.index(cc), [])
        defs.append((f"LNG{lid[:2]}{lid[15:20]}{lid[9:11]}".upper(), lid, cc, [lid], None))
    for cc in order:
        pt, en = flowpages.LNG_COUNTRIES[cc]
        nodes[cc] = (pt, en, 1, order.index(cc), [cc])
    return nodes, defs


def _page_eulng(asked, q):
    nodes, defs = lng_defs()
    p = _entsog_page("EULNG", defs, nodes, asked, [])
    p["layout"] = "pairs"
    for n in p["nodes"]:
        n["side"] = "L" if n["id"] in flowpages.TERMINALS else "R"
    return p


def storage_country(rows: list[dict]) -> dict[str, dict]:
    """Withdrawals (entry) and injections (exit) per country; near-equal twins of one site and direction count once."""
    out: dict[str, dict] = {}
    seen: dict[tuple, list[float]] = {}
    for r in sorted(rows, key=lambda r: -r["kwh"]):
        site = (r["country"], r["dir"], dsetgeo.norm(str(r["label"]))[:5])
        twins = seen.setdefault(site, [])
        if r["kwh"] and any(abs(v - r["kwh"]) <= 0.005 * v for v in twins):
            continue
        twins.append(r["kwh"])
        c = out.setdefault(r["country"], {"entry": 0.0, "exit": 0.0, "points": []})
        c[r["dir"]] += r["kwh"]
        c["points"].append({"leg": r["leg"], "name": f"{r['label']} · {r['operator']}", "dir": r["dir"], "value": _round(entsog.mcm(r["kwh"]))})
    return out


def _page_eustor(asked, q):
    day = asked or date.today() - timedelta(days=2)
    got, ing, stale = cached(f"line:entsog:stor:{day.isoformat()}", PAGE_TTL if (date.today() - day).days < 7 else 7 * 86400,
                             lambda: entsog.storage_rows(entsog.whole_day(day)))
    by = storage_country(got)
    if not by:
        raise SourceError(entsog.SOURCE, f"sem movimentos de armazenagem em {day} / no storage flows on {day}")
    notes, level = [], {}
    try:
        stk, s_ing, _ = estatgas.stocks()
        level = {("UK" if k == "GB" else k): v for k, v in stk["geo"].items()}
    except (SourceError, LookupError) as e:
        notes.append(_note(f"Níveis (Eurostat) indisponíveis: {e}", f"Levels (Eurostat) unavailable: {e}"))
    nodes, order = [], sorted(by, key=lambda c: -(by[c]["entry"] + by[c]["exit"]))
    for i, cc in enumerate(order):
        c = by[cc]
        s = level.get(cc) or {}
        last = max(s) if s else None
        ago = f"{int(last[:4]) - 1}{last[4:]}" if last else None
        net = entsog.mcm(c["entry"] - c["exit"])
        sub = [f"{s[last] / 3600:.1f} TWh · {last}"] if last else []
        nodes.append({"id": cc, "label": dsetgeo.label("GB" if cc == "UK" else "GR" if cc == "EL" else cc), "x": i % 5, "y": i // 5, "codes": [cc], "value": _round(net),
                      "sub": sub, "edge": f"UGS{cc}", "withdrawal": _round(entsog.mcm(c["entry"])), "injection": _round(entsog.mcm(c["exit"])),
                      "stock": _round(s[last] / 3600, 2) if last else None, "stock_month": last,
                      "stock_yoy": _round(s[last] / s[ago] - 1, 4) if last and ago in s and s[ago] else None, "legs": c["points"]})
    return {"nodes": nodes, "edges": [], "unit": MCM, "freq": "D", "date": day.isoformat(), "layout": "grid", "dated": True,
            "source": "ENTSOG · Eurostat nrg_stk_gasm", "url": entsog.PAGE, "ingested_at": ing, "stale": stale,
            "notes": [_note("Caixa: retirada (+) ou injeção (−) líquida do dia, somada pelos operadores de transporte; abaixo, estoque mensal em território nacional (Eurostat, TWh PCS).",
                            "Box: net withdrawal (+) or injection (−) of the day, as the transmission operators report it; below, monthly stock on national territory (Eurostat, TWh GCV)."),
                      _note("O percentual de enchimento diário é publicado pela GIE AGSI, que exige chave gratuita (não ligada aqui).",
                            "The daily fill percentage is published by GIE AGSI, which needs a free key (not connected here)."), *notes]}


# ------------------------------------------------------------------ power

def _page_eupower(asked, q):
    edges, missing, ings, stale = {}, [], [], False
    today = date.today().isoformat()
    for code, me in CBPF:
        try:
            d, ing, st = energycharts.cbpf(code)
        except SourceError as e:
            missing.append(f"{me}: {e}")
            continue
        ings.append(ing)
        stale = stale or st
        for other, s in d.items():
            key = tuple(sorted((me, other)))
            if key in edges:
                continue
            days = sorted(x for x in s["daily"] if x < today)
            if asked:
                days = [x for x in days if x <= asked.isoformat()]
            if not days:
                continue
            vals = [s["daily"][x] for x in days]  # + = import into `me`
            v = vals[-1]
            prev = vals[-2] if len(vals) > 1 else None
            edges[key] = {"id": f"PWR:{code}:{other}", "from": other, "to": me, "value": _round(v, 3), "prev": _round(prev, 3), "date": days[-1],
                          "chg": _round(v - prev, 3) if prev is not None else None, "avg": _round(sum(vals[-30:]) / len(vals[-30:]), 3),
                          "changed": prev is not None and abs(v - prev) >= 0.5, "partial": False, "missing": [], "legs": [], "note": None,
                          "spark": [_round(x, 3) for x in vals[-30:]], "sec": None}
    if not edges:
        raise SourceError(energycharts.SOURCE, "; ".join(missing)[:200] or "sem fluxos / no flows")
    names = sorted({n for e in edges.values() for n in (e["from"], e["to"])})
    nodes = [{"id": n, "label": dsetgeo.label(dsetgeo.find(n), n), "x": POWER_POS.get(n, (4.2, i % 5))[0], "y": POWER_POS.get(n, (4.2, i % 5))[1], "codes": []}
             for i, n in enumerate(names)]
    dates = sorted({e["date"] for e in edges.values()})
    notes = [_note("Média do dia (UTC) do fluxo físico em cada fronteira, GW; o sentido é o da seta. Setas brancas: mudança de 0,5 GW ou mais contra a véspera.",
                   "Daily mean (UTC) of the physical flow on each border, GW; the arrow gives the direction. White arrows: a move of 0.5 GW or more from the day before.")]
    if missing:
        notes.append(_note("Sem resposta: " + "; ".join(missing), "No answer: " + "; ".join(missing)))
    return {"nodes": nodes, "edges": list(edges.values()), "unit": "GW", "freq": "D", "date": dates[-1], "layout": "graph", "dated": True, "small": True,
            "source": "energy-charts.info (ENTSO-E, CC BY 4.0)", "url": energycharts.PAGE, "ingested_at": min(ings), "stale": stale, "notes": notes}


GB_FAR = {"Belgium (Nemolink)": "BE", "Denmark (Viking link)": "DK", "Eleclink (INTELEC)": "FR", "France(IFA)": "FR", "IFA2 (INTIFA2)": "FR",
          "Ireland (Greenlink)": "IE", "Ireland(East-West)": "IE", "Netherlands(BritNed)": "NL", "North Sea Link (INTNSL)": "NO", "Northern Ireland(Moyle)": "NIR"}


def _page_gbpower(asked, q):
    d, ing, stale = energycharts.interconnectors()
    nodes = [{"id": "GB", "label": dsetgeo.label("GB"), "x": 1, "y": 0, "codes": [], "side": "R"}]
    edges = []
    for i, (name, s) in enumerate(sorted(d.items())):
        days = sorted(s["daily"])
        prev = s["daily"][days[-2]] if len(days) > 1 else None
        far = GB_FAR.get(name)
        lab = dsetgeo.label(far) if far in dsetgeo.COUNTRIES else ["Irlanda do Norte", "Northern Ireland"] if far == "NIR" else [name, name]
        nodes.append({"id": name, "label": [f"{name} · {lab[0]}", f"{name} · {lab[1]}"] if lab[0] not in name else [name, name], "x": 0, "y": i, "codes": [], "side": "L"})
        edges.append({"id": f"GBI:{name}", "from": name, "to": "GB", "value": _round(s["last"], 1), "prev": _round(prev, 1), "date": s["at"], "chg": None,
                      "avg": _round(sum(s["daily"].values()) / len(days), 1), "changed": False, "partial": False, "missing": [], "legs": [], "note": None,
                      "spark": [s["daily"][x] for x in days], "sec": None, "prev_is": "day_mean"})
    return {"nodes": nodes, "edges": edges, "unit": "MW", "freq": "H", "date": max(e["date"] for e in edges), "layout": "pairs", "dated": False,
            "source": "Elexon BMRS (INTOUTHH)", "url": energycharts.ELEXON_PAGE, "ingested_at": ing, "stale": stale,
            "notes": [_note("Última meia hora publicada; + = importação da Grã-Bretanha. Média = dias da janela de 6 dias.",
                            "Last published half hour; + = import into Great Britain. Mean = the days of the 6-day window.")]}


# ------------------------------------------------------------------ EIA

def _days_in(p: str) -> int:
    y, m = int(p[:4]), int(p[4:6])
    return ((date(y + m // 12, m % 12 + 1, 1)) - date(y, m, 1)).days


def month_edge(eid: str, a: str, b: str, obs: dict[str, float], to_unit, period: str | None, note=None, name: str | None = None) -> dict | None:
    """Edge from a monthly series {YYYYMM: volume}; to_unit(volume, period) converts. None when it never traded."""
    ps = sorted(p for p in obs if period is None or p <= period)
    if not ps or all(not obs[p] for p in ps[-12:]):
        return None
    want = period or ps[-1]
    v = to_unit(obs[want], want) if want in obs else None
    before = [p for p in ps if p < want]
    prev = to_unit(obs[before[-1]], before[-1]) if before else None
    last12 = [to_unit(obs[p], p) for p in ps[-12:]]
    return {"id": eid, "from": a, "to": b, "value": _round(v, 3), "prev": _round(prev, 3), "chg": _round(v - prev, 3) if v is not None and prev is not None else None,
            "avg": _round(sum(last12) / len(last12), 3), "changed": v is not None and prev is not None and abs(v - prev) >= 0.1 * max(abs(prev), 1e-9),
            "partial": v is None, "missing": [], "legs": [], "note": note, "spark": [_round(x, 3) for x in [to_unit(obs[p], p) for p in ps[-24:]]], "sec": None,
            "date": f"{want[:4]}-{want[4:6]}", "name": name}


def bcfd(v: float, p: str) -> float:
    return v / _days_in(p) / 1000


def _month_arg(q) -> str | None:
    d = q.get("date")
    if not d:
        return None
    if not (len(d) >= 7 and d[4] == "-" and d[:4].isdigit() and d[5:7].isdigit() and 1 <= int(d[5:7]) <= 12):
        raise _bad("data: AAAA-MM", "date: YYYY-MM")
    return d[:4] + d[5:7]


def _page_usgas(asked, q):
    d, ing, stale = eia_bulk.natural_gas()
    t = d["totals"]
    nodes = [{"id": "PRODUS", "label": ["Produção seca", "Dry production"], "x": 0, "y": 1}, {"id": "US", "label": ["Estados Unidos", "United States"], "x": 1.3, "y": 1},
             {"id": "CA", "label": dsetgeo.label("CA"), "x": 1.3, "y": 0}, {"id": "MX", "label": dsetgeo.label("MX"), "x": 1.3, "y": 2},
             {"id": "LNGW", "label": ["GNL · mundo", "LNG · world"], "x": 2.6, "y": 0.5}, {"id": "CONS", "label": ["Consumo", "Consumption"], "x": 2.6, "y": 1.5}]
    defs = [("USG:dry_production", "PRODUS", "US"), ("USG:pipe_imports_CA", "CA", "US"), ("USG:pipe_exports_CA", "US", "CA"), ("USG:pipe_exports_MX", "US", "MX"),
            ("USG:pipe_imports_MX", "MX", "US"), ("USG:lng_exports", "US", "LNGW"), ("USG:lng_imports", "LNGW", "US"), ("USG:consumption", "US", "CONS")]
    want = _month_arg(q) or max(t["lng_exports"])
    edges = [e for e in (month_edge(i, a, b, t.get(i[4:]) or {}, bcfd, want) for i, a, b in defs) if e]
    for e in edges:
        e["series"] = d["ids"].get(e["id"][4:])
    return {"nodes": nodes, "edges": edges, "unit": "Bcf/d", "freq": "M", "date": _ym(want), "layout": "graph", "dated": True,
            "source": "EIA (NG bulk)", "url": eia_bulk.NG_PAGE, "ingested_at": ing, "stale": stale, "published": d.get("updated"),
            "notes": [_note("Média diária do mês (Bcf/d). Setas brancas: mudança de 10% ou mais contra o mês anterior.",
                            "Daily average of the month (Bcf/d). White arrows: a move of 10% or more from the month before.")]}


def _ym(p: str) -> str:
    return f"{p[:4]}-{p[4:6]}"


def _page_uslng(asked, q):
    d, ing, stale = eia_bulk.natural_gas()
    want = _month_arg(q) or max(d["totals"]["lng_exports"])
    vals: dict[tuple, tuple] = {}
    for t, v in d["terms"].items():
        for cc, obs in v["dest"].items():
            e = month_edge(f"USL:{t}:{cc}", t, cc, obs, bcfd, want)
            if e and e["value"]:
                vals[(t, cc)] = (e, v["name"] or t)
    terms = sorted({k[0] for k in vals}, key=lambda t: -sum(e["value"] for (a, _), (e, _) in vals.items() if a == t))
    dest: dict[str, float] = {}
    for (_, cc), (e, _) in vals.items():
        dest[cc] = dest.get(cc, 0) + e["value"]
    order = sorted(dest, key=lambda c: -dest[c])
    names = {cc: d["dest"].get(cc, {}).get("name") or cc for cc in dest}
    nodes = [{"id": t, "label": [next(n for (a, _), (_, n) in vals.items() if a == t)] * 2, "x": 0, "y": i, "side": "L"} for i, t in enumerate(terms)]
    nodes += [{"id": cc, "label": dsetgeo.label(dsetgeo.find(names[cc]), names[cc]), "x": 1, "y": i, "side": "R", "value": _round(dest[cc], 3)} for i, cc in enumerate(order)]
    return {"nodes": nodes, "edges": [e for e, _ in vals.values()], "unit": "Bcf/d", "freq": "M", "date": _ym(want), "layout": "pairs", "dated": True,
            "source": "EIA (NG bulk)", "url": eia_bulk.NG_PAGE, "ingested_at": ing, "stale": stale, "published": d.get("updated"),
            "dset": "DSET LNGJ", "notes": [_note("Exportação de GNL por terminal e destino, média diária do mês.", "LNG exports by terminal and destination, daily average of the month.")]}


def _padd_series(table: dict, kind: str) -> tuple[str, dict] | None:
    want = {"ALL": "of crude oil and petroleum products (", "CRU": "of crude oil (", "PRO": "of total petroleum products ("}[kind]
    for key, s in table.items():
        if want in s["label"].lower():
            return key, s["obs"]
    return None


def _padd(pair: tuple[str, str]):
    try:
        return eia_bulk.xls(f"PET_MOVE_PTB_DC_R{pair[0]}-R{pair[1]}_MBBL_M", "2015")
    except SourceError as e:
        return e
    finally:
        store.close()


def kbd(v: float, p: str) -> float:
    return v / _days_in(p)


def _page_padd(asked, q):
    kind = (q.get("product") or "ALL").upper()
    if kind not in ("ALL", "CRU", "PRO"):
        raise _bad("produto: ALL, CRU ou PRO", "product: ALL, CRU or PRO")
    with ThreadPoolExecutor(max_workers=5) as pool:
        got = dict(zip(PADD_PAIRS, pool.map(_padd, PADD_PAIRS)))
    edges, errors, ings, stale = [], [], [], False
    series = {}
    for (to, frm), r in got.items():  # R20-R30 = PADD 2 receipts from PADD 3
        if isinstance(r, SourceError):
            errors.append(f"R{to}-R{frm}: {r}")
            continue
        ings.append(r[1])
        stale = stale or r[2]
        s = _padd_series(r[0], kind)
        if s:
            series[(frm, to)] = (s[0], {f"{d[:4]}{d[5:7]}": v for d, v in s[1].items()})
    if not series:
        raise SourceError(eia_bulk.SOURCE, (errors or ["sem séries / no series"])[0])
    want = _month_arg(q) or max(max(o) for _, o in series.values())
    for (frm, to), (key, obs) in series.items():
        e = month_edge(f"PAD:{kind}:{frm}:{to}", frm, to, obs, kbd, want)
        if e and e["value"]:
            e["series"] = key
            edges.append(e)
    nodes = [{"id": k, "label": v[0], "x": v[1], "y": v[2]} for k, v in PADDS.items()]
    return {"nodes": nodes, "edges": edges, "unit": "kb/d", "freq": "M", "date": _ym(want), "layout": "graph", "dated": True,
            "products": [["ALL", "Petróleo e derivados", "Crude and products"], ["CRU", "Petróleo bruto", "Crude oil"], ["PRO", "Derivados", "Products"]], "product": kind,
            "source": "EIA (PET_MOVE_PTB)", "url": "https://www.eia.gov/dnav/pet/pet_move_ptb_dc_R20-R30_mbbl_m.htm", "ingested_at": min(ings), "stale": stale,
            "notes": [_note("Movimentos por duto, navio-tanque, barcaça e trem entre os distritos; mil barris por dia (média do mês).",
                            "Movements by pipeline, tanker, barge and rail between districts; thousand barrels a day (month average)."),
                      *([_note("Sem resposta: " + "; ".join(errors), "No answer: " + "; ".join(errors))] if errors else [])]}


CRUDE_XLS = {"X": "PET_MOVE_EXPC_A_EPC0_EEX_MBBL_M", "M": "PET_MOVE_IMPCUS_A2_NUS_EPC0_IM0_MBBL_M"}
_GROUPS = ("persian gulf", "opec", "non-opec", "all countries", "other non")


def crude_partners(table: dict) -> dict[str, dict]:
    """{partner name: {key, obs {YYYYMM: kb}}} from an EIA crude trade table (group rows left out)."""
    out = {}
    for key, s in table.items():
        low = s["label"]
        for words in ("U.S. Exports to ", "U.S. Imports from "):
            if low.startswith(words):
                name = low[len(words):].split(" of Crude Oil")[0].strip()
                if not any(g in name.lower() for g in _GROUPS):
                    out[name] = {"key": key, "obs": {f"{d[:4]}{d[5:7]}": v for d, v in s["obs"].items()}}
    return out


def _page_uscrude(asked, q):
    exp, ing, stale = eia_bulk.xls(CRUDE_XLS["X"], "2015")
    imp, ing2, st2 = eia_bulk.xls(CRUDE_XLS["M"], "2015")
    xs, ms = crude_partners(exp), crude_partners(imp)
    want = _month_arg(q) or max(max(s["obs"]) for s in xs.values())
    nodes, edges = [{"id": "US", "label": dsetgeo.label("US"), "x": 1, "y": 0, "side": "C"}], []
    for flow, data, side in (("M", ms, "L"), ("X", xs, "R")):
        rows = []
        for name, s in data.items():
            e = month_edge(f"USC:{flow}:{name}", f"{flow}{name}" if flow == "M" else "US", "US" if flow == "M" else f"{flow}{name}", s["obs"], kbd, want)
            if e and e["value"]:
                e["series"] = s["key"]
                rows.append((name, e))
        rows.sort(key=lambda r: -r[1]["value"])
        for i, (name, e) in enumerate(rows[:18]):
            nodes.append({"id": f"{flow}{name}", "label": dsetgeo.label(dsetgeo.find(name), name), "x": 0 if side == "L" else 2, "y": i, "side": side})
            edges.append(e)
    return {"nodes": nodes, "edges": edges, "unit": "kb/d", "freq": "M", "date": _ym(want), "layout": "pairs", "dated": True, "dset": "DSET CRDF",
            "source": "EIA (dnav)", "url": "https://www.eia.gov/dnav/pet/pet_move_expc_a_EPC0_EEX_mbbl_m.htm", "ingested_at": min(ing, ing2), "stale": stale or st2,
            "notes": [_note("Importação (à esquerda) e exportação (à direita) de petróleo bruto, 18 maiores de cada lado; mil barris por dia (média do mês).",
                            "Crude imports (left) and exports (right), 18 largest on each side; thousand barrels a day (month average).")]}


# ------------------------------------------------------------------ customs trade

def _page_brag(asked, q):
    heading = q.get("product") or "1201"
    if heading not in BR_CROPS:
        raise _bad(f"produto: {', '.join(BR_CROPS)}", f"product: {', '.join(BR_CROPS)}")
    rows, ing, stale = comexdest.by_country(heading, "export", date.today().year - 2)
    months = sorted({m for r in rows.values() for m in r})
    want = _month_arg(q)
    want = _ym(want) if want else months[-1]
    if want not in months:
        raise LookupError(f"Comex Stat: sem dados para {want} / Comex Stat: no data for {want}")
    edges = []
    for name, by in rows.items():
        obs = {m.replace("-", ""): v[1] / 1e9 for m, v in by.items()}  # kg → Mt
        e = month_edge(f"BRA:{heading}:{name}", "BR", name, obs, lambda v, p: v, want.replace("-", ""))
        if e and e["value"]:
            edges.append(e)
    edges.sort(key=lambda e: -e["value"])
    total = sum(e["value"] for e in edges)
    edges = edges[:24]
    nodes = [{"id": "BR", "label": dsetgeo.label("BR"), "x": 0, "y": 0, "side": "L", "value": _round(total, 3)}]
    nodes += [{"id": e["to"], "label": dsetgeo.label(dsetgeo.find(e["to"]), e["to"]), "x": 1, "y": i, "side": "R"} for i, e in enumerate(edges)]
    return {"nodes": nodes, "edges": edges, "unit": "Mt", "freq": "M", "date": want, "layout": "pairs", "dated": True, "dset": "DSET COMEX",
            "products": [[k, *v] for k, v in BR_CROPS.items()], "product": heading, "source": "Comex Stat (MDIC/SECEX)", "url": comexdest.PAGE,
            "ingested_at": ing, "stale": stale, "notes": [_note(f"SH4 {heading}: peso líquido exportado no mês, 24 maiores destinos (total {total:.2f} Mt).",
                                                               f"HS {heading}: net weight exported in the month, 24 largest destinations (total {total:.2f} Mt).")]}


def trade_rows(rows: list[dict]) -> dict[tuple[str, str], dict]:
    """{(partner iso2 or code, reporter iso2 or code): {kg, usd, est}}: partner 0 (World) is the reporter's own total."""
    out = {}
    for r in rows:
        rep = dsetgeo.BY_M49.get(r["reporter"], str(r["reporter"]))
        par = "W00" if r["partner"] == 0 else dsetgeo.BY_M49.get(r["partner"], f"#{r['partner']}")
        out[(par, rep)] = {"kg": r["kg"], "usd": r["usd"], "est": r["est"]}
    return out


def _trade_year(pid: str, year: int):
    hs, groups, _ = TRADE[pid]
    rows, ings, stale, errors = {}, [], False, []
    for g in groups:
        try:
            got, ing, st = comtrade.trade(hs, "M", str(year), g)
        except SourceError as e:
            errors.append(str(e))
            continue
        rows.update(trade_rows(got))
        ings.append(ing)
        stale = stale or st
    return rows, ings, stale, errors


def _page_trade(pid: str, q):
    hs, groups, _ = TRADE[pid]
    today = date.today().year
    try:
        year = int((q.get("date") or "")[:4] or today - 1)
    except ValueError:
        raise _bad("data: AAAA", "date: YYYY") from None
    if not 2000 <= year <= today:
        raise _bad("ano fora do intervalo", "year out of range")
    rows, ings, stale, errors = _trade_year(pid, year)
    if not rows and not q.get("date"):
        year -= 1
        rows, ings, stale, errors = _trade_year(pid, year)
    if not rows:
        raise SourceError(comtrade.SOURCE, (errors or [f"sem dados em {year} / no data in {year}"])[0])
    silent = [dsetgeo.label(dsetgeo.BY_M49.get(m, ""), str(m)) for g in groups for m in g if not any(k[1] == dsetgeo.BY_M49.get(m, str(m)) for k in rows)]
    edges, exp, imp = [], {}, {}
    for (par, rep), v in rows.items():
        if par == "W00" or v["kg"] is None:
            continue
        exp[par] = exp.get(par, 0) + v["kg"]
        imp[rep] = imp.get(rep, 0) + v["kg"]
    top = sorted(exp, key=lambda k: -exp[k])[:TOP_SIDE]
    for (par, rep), v in rows.items():
        if par in top and v["kg"] and par != rep:
            edges.append({"id": f"CT:{pid}:{par}:{rep}", "from": f"L{par}", "to": f"R{rep}", "value": _round(v["kg"] / 1e9, 3), "prev": None, "chg": None, "avg": None,
                          "changed": False, "partial": False, "missing": [], "legs": [], "spark": [], "sec": None, "usd": v["usd"],
                          "note": _note("Peso estimado pela ONU.", "Weight estimated by the UN.") if v["est"] else None})
    edges = [e for e in edges if e["value"] >= 0.02]
    order = sorted(imp, key=lambda k: -imp[k])
    nodes = [{"id": f"L{k}", "label": dsetgeo.label(k, f"Comtrade {k}"), "x": 0, "y": i, "side": "L", "value": _round(exp[k] / 1e9, 2)} for i, k in enumerate(top)]
    nodes += [{"id": f"R{k}", "label": dsetgeo.label(k, k), "x": 1, "y": i, "side": "R", "value": _round(imp[k] / 1e9, 2)} for i, k in enumerate(order)]
    notes = [_note(f"Comércio anual declarado pelos importadores (HS {hs}), {year}; {TOP_SIDE} maiores origens, fluxos a partir de 0,02 Mt. A caixa soma só os importadores listados.",
                   f"Annual trade as the importers declare it (HS {hs}), {year}; {TOP_SIDE} largest origins, flows from 0.02 Mt. A box adds only the importers listed.")]
    if silent:
        notes.append(_note("Sem declaração no ano: " + ", ".join(s[0] for s in silent), "No return for the year: " + ", ".join(s[1] for s in silent)))
    if errors:
        notes.append(_note("Falhas: " + "; ".join(errors), "Failures: " + "; ".join(errors)))
    return {"nodes": nodes, "edges": edges, "unit": "Mt", "freq": "A", "date": str(year), "layout": "pairs", "dated": True, "dset": "DSET COMTR",
            "source": "UN Comtrade", "url": comtrade.PAGE, "ingested_at": min(ings) if ings else None, "stale": stale, "notes": notes}


def _page_choke(asked, q):
    d = krnsx.h_chokepoints({})
    nodes = []
    for i, c in enumerate(d["chokepoints"]):
        s = c["summary"]["total"]
        nodes.append({"id": c["id"], "label": [c["name"], c["name"]], "x": i % 4, "y": i // 4, "codes": [], "value": s["last7"], "chg_pct": s["chg_pct"], "edge": f"CHK:{c['id']}",
                      "sub": [f"{s['chg_pct']:+.1f}% vs 28d" if s["chg_pct"] is not None else "—"],
                      "legs": [{"name": k, "value": c["summary"][k]["last7"], "base": c["summary"][k]["base28"]} for k in ("total", "containers", "tankers", "bulkers")]})
    return {"nodes": nodes, "edges": [], "unit": t_unit("travessias/dia", "transits/day"), "freq": "D", "date": d["latest"], "layout": "grid", "dated": False, "dset": "DSET CHOKE",
            "source": krns.PW_SOURCE, "url": krns.PW_URL, "ingested_at": d["ingested_at"], "stale": d["stale"],
            "notes": [_note("Média dos últimos 7 dias publicados e variação contra os 28 anteriores; o PortWatch roda cerca de uma semana atrás.",
                            "Mean of the last 7 published days and change against the 28 before; PortWatch runs about a week behind.")]}


def t_unit(pt: str, en: str) -> list[str]:
    return [pt, en]


BUILD = {"EUGAS": _page_eugas, "EUHUBS": _page_euhubs, "EULNG": _page_eulng, "EUSTOR": _page_eustor, "EUPOWER": _page_eupower, "GBPOWER": _page_gbpower,
         "USGAS": _page_usgas, "USLNG": _page_uslng, "PADD": _page_padd, "USCRUDE": _page_uscrude, "BRAG": _page_brag, "CHOKE": _page_choke}


def _where(pid: str) -> list[list[str]]:
    for reg in flowpages.TREE:
        for g in reg["groups"]:
            if pid in g["pages"]:
                return [[reg["pt"], reg["en"]], [g["pt"], g["en"]]]
    return []


def h_pages(q):
    """The Select Page tree of LINE: region > group > pages, every page with a real source."""
    tree = [{"label": [r["pt"], r["en"]], "groups": [{"label": [g["pt"], g["en"]], "pages": [{"id": p, "label": list(flowpages.PAGES[p])} for p in g["pages"]]}
                                                     for g in r["groups"]]} for r in flowpages.TREE]
    return {"tree": tree, "pages": sorted(flowpages.PAGES)}


def h_page(q, pid):
    """One flow page. date: gas day / month (YYYY-MM) / year (YYYY), optional; product: for PADD (ALL, CRU, PRO) and BRAG (HS4)."""
    pid = pid.upper()
    if pid not in flowpages.PAGES:
        raise LookupError(f"LINE: página {pid} não existe / LINE: page {pid} does not exist")
    if pid in TRADE:
        p = _page_trade(pid, q)
    else:
        asked = _parse_day(q.get("date")) if pid in ("EUGAS", "EUHUBS", "EULNG", "EUSTOR", "EUPOWER") else None
        p = BUILD[pid](asked, q)
    return {"id": pid, "title": list(flowpages.PAGES[pid]), "where": _where(pid), "fetched_at": now_iso(), **p}


# ------------------------------------------------------------------ history

def _edge_legs(eid: str) -> tuple[list[str], list | None] | None:
    for defs in (flowpages.REGIONAL_EDGES, flowpages.HUB_EDGES, lng_defs()[1]):
        for e in defs:
            if e[0] == eid:
                return e[3], e[4]
    return None


def _year_chunk(tag: str, legs: list[str], year: int) -> tuple[dict, str, bool]:
    """{leg: {day: kWh}} of one calendar year, reduced and cached (closed years for a month)."""
    today = date.today()
    closed = (today - date(year, 12, 31)).days > 60
    sig = hashlib.sha1(" ".join(sorted(legs)).encode()).hexdigest()[:10]

    def fetch():
        got = entsog.flows(legs, date(year, 1, 1), min(date(year, 12, 31), today))
        return {k: {d: c[0] for d, c in v.items()} for k, v in got.items()}
    return cached(f"line:hist:v1:{tag}:{sig}:{year}", 30 * 86400 if closed else 3 * 3600, fetch)


def net_series(legs, days: dict, before: str | None = None, tolerance: float = 0.0) -> tuple[list[str], list[float], int, int]:
    """(dates, MCM/d, days dropped, days kept though partial). A leg is active from its first to its last reported day — to the
    newest day of the edge when it reported in the last 10 — and a day is dropped when an active leg is missing (`tolerance`:
    when more than that share of them is). `before`: only earlier days (the running gas day is never drawn)."""
    span = {}
    newest = max((max(v) for v in (days.get(x) for x in ids(legs)) if v), default=None)
    if newest is None:
        return [], [], 0, 0
    recent = (date.fromisoformat(newest) - timedelta(days=10)).isoformat()
    for x in ids(legs):
        ds = days.get(x)
        if ds:
            last = max(ds)
            span[x] = (min(ds), newest if last >= recent else last)
    alldays = sorted({d for x in span for d in days[x] if before is None or d < before})
    dates, vals, dropped, partial = [], [], 0, 0
    for d in alldays:
        total, active, miss = 0.0, 0, 0
        for leg in legs:
            sign, lid = split(leg)
            if lid not in span or not span[lid][0] <= d <= span[lid][1]:
                continue
            active += 1
            v = days[lid].get(d)
            if v is None:
                miss += 1
            else:
                total += sign * v
        if miss > tolerance * active:
            dropped += 1
            continue
        partial += miss > 0
        dates.append(d)
        vals.append(round(entsog.mcm(total), 3))
    return dates, vals, dropped, partial


_warming: set[str] = set()
_warm_lock = threading.Lock()


def _warm(tag: str, legs: list[str], years: list[int]) -> None:
    """Keep loading the years a request had no time for (public cache only), one thread per edge."""
    with _warm_lock:
        if tag in _warming:
            return
        _warming.add(tag)

    def run():
        try:
            for y in years:
                _year_chunk(tag, legs, y)
        except Exception:  # noqa: BLE001 — the next request reports it
            pass
        finally:
            store.close()
            with _warm_lock:
                _warming.discard(tag)
    threading.Thread(target=run, name=f"line-hist-{tag}", daemon=True).start()


def gas_history(eid: str, years: int, budget: float = BUDGET) -> dict:
    """Daily history of a gas edge. Years are read newest first; what did not fit in the budget comes back in `pending`."""
    if eid.startswith("UGS"):
        page, _, _ = cached(f"line:ugs:{date.today().isoformat()}", 86400, lambda: {k: [p["leg"] for p in v["points"]] for k, v in storage_country(
            entsog.storage_rows(entsog.whole_day(date.today() - timedelta(days=2)))).items()})
        legs = [("-" if x.endswith("exit") else "") + x for x in page.get(eid[3:]) or []]
        note = None
    else:
        hit = _edge_legs(eid)
        legs, note = hit if hit else ([], None)
    if not legs:
        raise LookupError(f"LINE: fluxo {eid} desconhecido / LINE: unknown flow {eid}")
    only = sorted(set(ids(legs)))
    this = date.today().year
    todo = list(range(this, this - years, -1))
    started, days, pending, errors, ings, stale = time.monotonic(), {}, [], [], [], False
    def one(y):
        try:  # a pool thread: its own store connection, closed when done
            return _year_chunk(eid, only, y)
        except SourceError as e:
            return e
        finally:
            store.close()
    for i in range(0, len(todo), 3):
        if i and time.monotonic() - started > budget / 3:
            pending = todo[i:]
            break
        with ThreadPoolExecutor(max_workers=3) as pool:
            for y, r in zip(todo[i:i + 3], pool.map(one, todo[i:i + 3])):
                if isinstance(r, SourceError):
                    errors.append(f"{y}: {r}")
                    continue
                ings.append(r[1])
                stale = stale or r[2]
                for k, v in r[0].items():
                    days.setdefault(k, {}).update(v)
    if pending:
        _warm(eid, only, pending)
    dates, vals, dropped, partial = net_series(legs, days, date.today().isoformat(), 0.1 if eid.startswith("UGS") else 0.0)
    if not dates and errors:
        raise SourceError(entsog.SOURCE, errors[0])
    return {"dates": dates, "values": vals, "unit": MCM, "freq": "D", "source": "ENTSOG Transparency Platform", "url": entsog.PAGE,
            "ingested_at": min(ings) if ings else None, "stale": stale, "errors": errors, "pending": pending, "dropped": dropped, "partial": partial, "legs": only, "note": note}


def _months_hist(obs: dict[str, float], conv, unit: str, source: str, url: str, ing, stale, series=None) -> dict:
    ps = sorted(obs)
    return {"dates": [f"{p[:4]}-{p[4:6]}-01" for p in ps], "values": [_round(conv(obs[p], p), 4) for p in ps], "unit": unit, "freq": "M", "source": source, "url": url,
            "ingested_at": ing, "stale": stale, "errors": [], "pending": [], "dropped": 0, "legs": [series] if series else [], "note": None}


def history(eid: str, years: int) -> dict:
    head, _, rest = eid.partition(":")
    if head == "PWR":
        code, _, other = rest.partition(":")
        if code not in dict(CBPF):
            raise LookupError(f"LINE: fluxo {eid} desconhecido / LINE: unknown flow {eid}")
        d, ing, stale = energycharts.cbpf(code, 365)
        s = d.get(other)
        if not s:
            raise LookupError(f"LINE: {other} sem fluxo / LINE: {other} has no flow")
        ds = sorted(x for x in s["daily"] if x < date.today().isoformat())
        return {"dates": ds, "values": [s["daily"][x] for x in ds], "unit": "GW", "freq": "D", "source": "energy-charts.info (ENTSO-E, CC BY 4.0)", "url": energycharts.PAGE,
                "ingested_at": ing, "stale": stale, "errors": [], "pending": [], "dropped": 0, "legs": [], "note": None}
    if head == "GBI":
        d, ing, stale = energycharts.interconnectors()
        s = d.get(rest)
        if not s:
            raise LookupError(f"LINE: {rest} sem dados / LINE: {rest} has no data")
        ds = sorted(s["daily"])
        return {"dates": ds, "values": [s["daily"][x] for x in ds], "unit": "MW", "freq": "D", "source": "Elexon BMRS", "url": energycharts.ELEXON_PAGE,
                "ingested_at": ing, "stale": stale, "errors": [], "pending": [], "dropped": 0, "legs": [], "note": None}
    if head in ("USG", "USL"):
        d, ing, stale = eia_bulk.natural_gas()
        if head == "USG":
            obs, sid = d["totals"].get(rest), d["ids"].get(rest)
        else:
            t, _, cc = rest.partition(":")
            obs, sid = (d["terms"].get(t) or {}).get("dest", {}).get(cc), None
        if not obs:
            raise LookupError(f"LINE: fluxo {eid} desconhecido / LINE: unknown flow {eid}")
        return _months_hist(obs, bcfd, "Bcf/d", "EIA (NG bulk)", eia_bulk.NG_PAGE, ing, stale, sid)
    if head == "PAD":
        kind, frm, to = (rest.split(":") + ["", ""])[:3]
        if frm not in PADDS or to not in PADDS or kind not in ("ALL", "CRU", "PRO"):
            raise LookupError(f"LINE: fluxo {eid} desconhecido / LINE: unknown flow {eid}")
        table, ing, stale = eia_bulk.xls(f"PET_MOVE_PTB_DC_R{to}-R{frm}_MBBL_M", "2015")
        s = _padd_series(table, kind)
        if not s:
            raise LookupError(f"LINE: {eid} sem série / LINE: {eid} has no series")
        return _months_hist({f"{d[:4]}{d[5:7]}": v for d, v in s[1].items()}, kbd, "kb/d", "EIA (PET_MOVE_PTB)", eia_bulk.XLS_PAGE, ing, stale, s[0])
    if head == "USC":
        flow, _, name = rest.partition(":")
        if flow not in CRUDE_XLS:
            raise LookupError(f"LINE: fluxo {eid} desconhecido / LINE: unknown flow {eid}")
        table, ing, stale = eia_bulk.xls(CRUDE_XLS[flow], "2015")
        s = crude_partners(table).get(name)
        if not s:
            raise LookupError(f"LINE: {name} sem série / LINE: {name} has no series")
        return _months_hist(s["obs"], kbd, "kb/d", "EIA (dnav)", eia_bulk.XLS_PAGE, ing, stale, s["key"])
    if head == "BRA":
        heading, _, name = rest.partition(":")
        if heading not in BR_CROPS:
            raise LookupError(f"LINE: fluxo {eid} desconhecido / LINE: unknown flow {eid}")
        rows, ing, stale = comexdest.by_country(heading, "export", date.today().year - min(years, 8))
        if name not in rows:
            raise LookupError(f"LINE: {name} sem dados / LINE: {name} has no data")
        return _months_hist({m.replace("-", ""): v[1] / 1e9 for m, v in rows[name].items()}, lambda v, p: v, "Mt", "Comex Stat (MDIC/SECEX)", comexdest.PAGE, ing, stale)
    if head == "CT":
        pid, par, rep = (rest.split(":") + ["", ""])[:3]
        if pid not in TRADE:
            raise LookupError(f"LINE: fluxo {eid} desconhecido / LINE: unknown flow {eid}")
        hs, groups, _ = TRADE[pid]
        group = next((g for g in groups if any(dsetgeo.BY_M49.get(m, str(m)) == rep for m in g)), None)
        if not group:
            raise LookupError(f"LINE: fluxo {eid} desconhecido / LINE: unknown flow {eid}")
        this, out, errors, ings, stale, started = date.today().year, {}, [], [], False, time.monotonic()
        pending = []
        for i, y in enumerate(range(this - 1, this - 1 - min(years, 6), -1)):
            if i and time.monotonic() - started > BUDGET:
                pending = list(range(y, this - 1 - min(years, 6), -1))
                break
            try:
                got, ing, st = comtrade.trade(hs, "M", str(y), group)
            except SourceError as e:
                errors.append(f"{y}: {e}")
                continue
            ings.append(ing)
            stale = stale or st
            v = trade_rows(got).get((par, rep))
            if v and v["kg"] is not None:
                out[f"{y}-12-31"] = round(v["kg"] / 1e9, 4)
        if not out and errors:
            raise SourceError(comtrade.SOURCE, errors[0])
        ds = sorted(out)
        return {"dates": ds, "values": [out[d] for d in ds], "unit": "Mt", "freq": "A", "source": "UN Comtrade", "url": comtrade.PAGE,
                "ingested_at": min(ings) if ings else None, "stale": stale, "errors": errors, "pending": pending, "dropped": 0, "legs": [f"HS {hs}"], "note": None}
    if head == "CHK":
        d = krnsx.h_chokepoints({})
        c = next((x for x in d["chokepoints"] if x["id"] == rest), None)
        if not c:
            raise LookupError(f"LINE: {rest} desconhecido / LINE: unknown {rest}")
        pts = [(a, b) for a, b in zip(c["dates"], c["total"]) if b is not None]
        return {"dates": [a for a, _ in pts], "values": [b for _, b in pts], "unit": t_unit("travessias/dia", "transits/day"), "freq": "D", "source": krns.PW_SOURCE, "url": krns.PW_URL,
                "ingested_at": d["ingested_at"], "stale": d["stale"], "errors": [], "pending": [], "dropped": 0, "legs": [], "note": None}
    return gas_history(eid, years)


def h_history(q):
    """History of one flow. edge: the id a page gives (EGTNONWE, HUBTTFTHE, USG:…, PAD:…, CT:…); years 1-10 (default 6).
    Gas flows are read year by year: `pending` lists the years still being downloaded (ask again)."""
    eid = (q.get("edge") or "").strip()
    if not eid or len(eid) > 80:
        raise _bad("informe edge", "give edge")
    try:
        years = int(q.get("years") or HISTORY_YEARS)
    except ValueError:
        raise _bad("years: 1 a 10", "years: 1 to 10") from None
    if not 1 <= years <= HISTORY_MAX:
        raise _bad("years: 1 a 10", "years: 1 to 10")
    return {"edge": eid, "sec": sec_id(eid), **history(eid, years)}


def h_hourly(q):
    """Hourly physical flow of a gas edge over the last 3 gas days, MCM/h as a daily rate, where every leg's operator
    publishes it; `missing` lists the legs that do not (the sum is then not drawn)."""
    eid = (q.get("edge") or "").strip()
    hit = _edge_legs(eid)
    if not hit:
        raise LookupError(f"LINE: fluxo {eid} sem dado horário / LINE: {eid} has no hourly data")
    legs = hit[0]
    end = date.today()
    start = end - timedelta(days=3)
    rows, ing, stale = cached(f"line:hourly:{eid}:{end.isoformat()}", PAGE_TTL, lambda: {k: {h: c[0] for h, c in v.items()} for k, v in
                                                                                        entsog.flows(ids(legs), start, end, "hour").items()})
    act = {x: rows[x] for x in ids(legs) if rows.get(x)}
    missing = [x for x in ids(legs) if x not in act]
    daily, _, _ = _window("H" + eid, ids(legs), end - timedelta(days=1))
    missing = [x for x in missing if any((c[0] or 0) != 0 for c in (daily.get(x) or {}).values())]  # a leg that never flows is not missing
    hours = sorted(set.intersection(*(set(v) for v in act.values()))) if act else []
    values = []
    for h in hours:
        s = sum(split(leg)[0] * act[split(leg)[1]][h] for leg in legs if split(leg)[1] in act)
        values.append(round(entsog.mcm(s) * 24, 3))
    if missing:
        hours, values = [], []
    return {"edge": eid, "times": hours, "values": values, "unit": MCM, "missing": missing, "source": "ENTSOG (horário / hourly)", "url": entsog.PAGE,
            "ingested_at": ing, "stale": stale}


# ------------------------------------------------------------------ securities (EGT*.IDX)

REGISTERED: set[str] = set()


def sec_id(eid: str) -> str | None:
    return f"{eid}.IDX" if eid in REGISTERED else None


def _flow_bars(eid: str):
    def load(start: str, errors: list, stale: list | None = None) -> list[dict]:
        years = max(1, min(HISTORY_MAX, date.today().year - int(start[:4]) + 1))
        d = gas_history(eid, years)
        errors.extend(d["errors"])
        if d["pending"]:
            errors.append(f"ENTSOG: anos {min(d['pending'])}–{max(d['pending'])} ainda baixando; abra de novo em instantes")
        if d["stale"] and stale is not None:
            stale.append("ENTSOG indisponível: servindo cache")
        return [macroseries._bar(a, v, "ENTSOG", d["ingested_at"]) for a, v in zip(d["dates"], d["values"]) if a >= start]
    return load


def register_securities() -> int:
    """Offer the regional gas flows as macro securities, when macroseries accepts external series."""
    reg = getattr(macroseries, "register_ext", None)
    if reg is None:
        return 0
    names = {k: (v[0], v[1]) for k, v in flowpages.REGIONAL_NODES.items()}
    for eid, a, b, legs, note in flowpages.REGIONAL_EDGES:
        reg(f"{eid}.IDX", {"name": f"Gás: {names[a][0]} > {names[b][0]}", "name_en": f"Gas: {names[a][1]} > {names[b][1]}", "unit": MCM, "currency": None,
                           "days_per_year": 365, "keywords": ("GAS", "ENTSOG", "LNG" if a.startswith("LNG") else names[a][1].upper()),
                           "source": "ENTSOG", "load": _flow_bars(eid),
                           "notes": ["Fluxo físico líquido diário (ENTSOG), kWh ÷ 10,55 kWh/m³; provisório até a confirmação dos operadores.", *([note[0]] if note else [])]},
            (eid,))
        REGISTERED.add(eid)
    return len(REGISTERED)


register_securities()

ROUTES_GET = [
    (r"^/api/line/pages$", h_pages),
    (r"^/api/line/page/([A-Za-z0-9]{2,12})$", h_page),
    (r"^/api/line/history$", h_history),
    (r"^/api/line/hourly$", h_hourly),
]
ROUTES_POST: list = []
