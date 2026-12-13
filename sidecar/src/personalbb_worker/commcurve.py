"""COMM / CT / CCRV / CFVL: commodity products, listed contracts, futures curves and futures-based swaps.

/api/comm/roots            the curves (root, names, unit, source)
/api/comm/curve/<root>     every listed month contract of a root; ?date=YYYY-MM-DD gives the settlements of the last session
                           on or before that date
/api/comm/fairvalues       CFVL: tenor matrix of calendar swaps derived from the same strips (no model: averages of futures)
/api/comm/products         COMM: the product catalogue with facets and prices
/api/comm/energy           the energy strips side by side (NYMEX and ICE crude, products and gas): front contracts, strip
                           averages of the next 1/3/6/12 months and calendar years, and the EIA spot of each

Sources: Yahoo month contracts (yahoofut), ICE's public pages (icefut) and B3 futures from brapi Pro (brapi_futures). A
vertex is the last trade of the running session when the contract traded in it ("last"), otherwise its latest settlement
("settle"), each with its own date; a contract with neither in the last 10 days is not a vertex. Nothing is interpolated.
Yahoo drops expired contracts, so a past date shows only contracts still listed, plus what this worker had stored: the
settlements of every session it sees are kept (kv commcurve:snap:<root>:<date>), so later comparisons grow.
"""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

from . import commcatalog as cat
from . import commquotes, config, energyprices, store
from .kvcache import cached
from .net import SourceError, now_iso
from .sources import brapi_futures, icefut, yahoo, yahoofut

QUOTE_TTL = 60
LISTED_TTL = 24 * 3600
HIST_TTL = 3 * 3600
ICE_TTL = 300
ICE_HIST_TTL = 12 * 3600
FX_TTL = 300
FRESH_DAYS = 10      # a price older than this is not a vertex
ICE_HIST_MAX = 24    # contracts whose history is read (one request each; ICE answers 429 to bursts)
ICE_HIST_STEP = 12   # new ones per call: the rest joins on the next calls
SNAP = "commcurve:snap"


def _today() -> date:  # patched in tests
    return date.today()


def _sec(symbol: str | None) -> str | None:
    """Chart id of a Yahoo contract or continuous future ('CLF27.NYM' -> 'CLF27.NYM.YF')."""
    return f"{yahoo.escape(symbol)}.YF" if symbol else None


def chart_sec(spec: dict) -> str | None:
    if spec["src"] == "yahoo":
        return _sec(spec["front"])
    return {"DI1": "CDI.IDX", "DOL": "USDBRL.FX", "B": "BRENT.CMD", "T": "WTI.CMD"}.get(spec["root"])


# ------------------------------------------------------------------ Yahoo strips

def candidates(spec: dict, today: date) -> list[str]:
    out = []
    for k in range(-1, spec["yrs"] * 12 + 2):
        y, m = cat._shift(today.year, today.month, k)
        if cat.ALL[m - 1] in spec["cyc"]:
            out.append(yahoofut.symbol(spec["root"], spec["sfx"], y, m))
    return out


def pack_history(sp: dict[str, dict]) -> dict:
    """{symbol: {"bars": [(d, c)]}} -> {"dates": [...], "c": {symbol: [close | None, …]}} (half the size in kv)."""
    dates = sorted({d for x in sp.values() for d, _ in x["bars"]})
    at = {d: i for i, d in enumerate(dates)}
    out = {}
    for s, x in sp.items():
        row: list = [None] * len(dates)
        for d, c in x["bars"]:
            row[at[d]] = c
        out[s] = row
    meta = {s: {k: x.get(k) for k in ("price", "epoch", "date", "currency", "name", "high", "low", "volume")} for s, x in sp.items()}
    return {"dates": dates, "c": out, "meta": meta}


def bars_of(h: dict, symbol: str) -> list[tuple[str, float]]:
    row = (h.get("c") or {}).get(symbol) or []
    return [(d, c) for d, c in zip(h.get("dates") or [], row) if c is not None]


def yahoo_row(spec: dict, symbol: str, q: dict | None, bars: list, session: str | None) -> dict:
    """One contract: the running session's last when it traded, else the latest settlement."""
    month = yahoofut.month_of(symbol)
    row = {"symbol": symbol, "sec": _sec(symbol), "month": month, "time": f"{month}-01",
           "expiry": (q or {}).get("expiry") or cat.rule_expiry(spec["roll"], month),
           "expiry_rule": not (q or {}).get("expiry"), "value": None, "prev": None, "kind": None, "date": None,
           **{k: (q or {}).get(k) for k in ("open", "high", "low", "volume", "oi", "bid", "ask", "epoch")}}
    if q and (not bars or q["date"] >= bars[-1][0]):
        settled = session is not None and q["date"] < session
        row.update(value=q["last"], date=q["date"], kind="settle" if settled else "last",
                   prev=q["prev"] if q.get("prev") is not None else next((c for d, c in reversed(bars) if d < q["date"]), None))
    elif bars:
        row.update(value=bars[-1][1], date=bars[-1][0], kind="settle", prev=bars[-2][1] if len(bars) > 1 else None)
        row.update(open=None, high=None, low=None, volume=None)
    return row


def _yahoo_history(spec: dict, listed: list[str], long: bool = False) -> tuple[dict, str, bool]:
    rng, iv = ("5y", "1wk") if long else ("1y", "1d")
    return cached(f"commcurve:h:{spec['root']}:{rng}", HIST_TTL, lambda: pack_history(yahoofut.spark(listed, rng, iv)))


def _yahoo_listed(spec: dict, today: date) -> list[str]:
    def fetch():
        cands = candidates(spec, today)
        try:
            return sorted(yahoofut.quotes(cands))
        except SourceError:  # no session: the closes endpoint also says which contracts exist
            return sorted(yahoofut.spark(cands, "5d", "1d"))
    listed, _, _ = cached(f"commcurve:listed:{spec['root']}", LISTED_TTL, fetch)
    if not listed:
        raise SourceError(yahoo.SOURCE, f"{spec['root']}: nenhum contrato listado / no listed contract")
    return listed


def yahoo_strip(spec: dict, today: date) -> dict:
    listed = _yahoo_listed(spec, today)
    errors = []
    try:
        q, ingested, stale = cached(f"commcurve:q:{spec['root']}", QUOTE_TTL, lambda: yahoofut.quotes(listed))
    except SourceError as e:
        q, ingested, stale = {}, None, True
        errors.append(str(e))
    h, h_ing, h_stale = _yahoo_history(spec, listed)
    session = max([x["date"] for x in q.values() if x.get("date")] + h["dates"][-1:], default=None)
    rows = [yahoo_row(spec, s, q.get(s), bars_of(h, s), session) for s in listed]
    rows = sorted((r for r in rows if r["expiry"] >= today.isoformat()), key=lambda r: r["month"])
    _keep_snapshot(spec, h, today)
    return {"rows": rows, "source": yahoofut.LABEL, "delay": "Yahoo, atraso de ~10-15 min / ~10-15 min delay",
            "ingested_at": ingested or h_ing, "stale": stale or h_stale, "errors": errors}


def _keep_snapshot(spec: dict, h: dict, today: date) -> None:
    """Keep the settlements of the last complete session, so contracts stay comparable after they expire."""
    done = [d for d in h.get("dates") or [] if d < today.isoformat()]
    if not done:
        return
    day, i = done[-1], h["dates"].index(done[-1])
    snap = {s: row[i] for s, row in h["c"].items() if row[i] is not None}
    key = f"{SNAP}:{spec['root']}:{day}"
    if len(snap) > 1 and store.kv_get(key) is None:
        store.kv_set(key, json.dumps(snap))


def stored_snapshot(root: str, day: str, back: int = 7) -> tuple[str, dict] | None:
    d = date.fromisoformat(day)
    for k in range(back + 1):
        key = (d - timedelta(days=k)).isoformat()
        raw = store.kv_get(f"{SNAP}:{root}:{key}")
        if raw:
            return key, json.loads(raw)
    return None


def closes_at(h: dict, day: str, weekly: bool = False, tolerance: int = 7) -> tuple[str | None, dict[str, tuple[str, float]]]:
    """(session, {symbol: (date, close)}): each contract's last close on or before `day`, within `tolerance` days.
    Weekly bars are stamped on the Monday and hold the week's last close: dated Friday, and only complete weeks count."""
    out: dict[str, tuple[str, float]] = {}
    floor = (date.fromisoformat(day) - timedelta(days=tolerance)).isoformat()
    dates = [((date.fromisoformat(d) + timedelta(days=4)).isoformat() if weekly else d) for d in h.get("dates") or []]
    for s, row in (h.get("c") or {}).items():
        for d, c in zip(reversed(dates), reversed(row)):
            if d < floor:
                break
            if d <= day and c is not None:
                out[s] = (d, c)
                break
    return max((d for d, _ in out.values()), default=None), out


def yahoo_at(spec: dict, day: date, today: date) -> dict:
    listed = _yahoo_listed(spec, today)
    long = (today - day).days > 355
    h, ing, stale = _yahoo_history(spec, listed, long)
    session, closes = closes_at(h, day.isoformat(), weekly=long)
    snap = stored_snapshot(spec["root"], session or day.isoformat())
    if snap:
        session = session or snap[0]
        for s, c in snap[1].items():
            closes.setdefault(s, (snap[0], c))
    rows = []
    for s, (d, c) in closes.items():
        month = yahoofut.month_of(s)
        bars = [] if long else bars_of(h, s)
        rows.append({"symbol": s, "sec": _sec(s), "month": month, "time": f"{month}-01", "expiry": cat.rule_expiry(spec["roll"], month),
                     "expiry_rule": True, "value": c, "date": d, "kind": "settle",
                     "prev": next((x for dd, x in reversed(bars) if dd < d), None)})
    rows.sort(key=lambda r: r["month"])
    return {"rows": rows, "source": yahoofut.LABEL, "delay": "", "ingested_at": ing, "stale": stale, "errors": [],
            "only_listed": True, "session": session}


# ------------------------------------------------------------------ ICE strips

def _ice_rows(spec: dict) -> tuple[list, str, bool]:
    return cached(f"commcurve:ice:{spec['root']}", ICE_TTL, lambda: icefut.strip(spec["pid"], spec["hub"]))


def ice_strip(spec: dict, today: date) -> dict:
    raw, ing, stale = _ice_rows(spec)
    rows = []
    for r in raw:
        exp = cat.rule_expiry(spec["roll"], r["month"])
        if exp < today.isoformat():
            continue
        rows.append({"symbol": f"{spec['root']} {r['month']}", "sec": None, "market_id": r["market_id"], "month": r["month"],
                     "time": f"{r['month']}-01", "expiry": exp, "expiry_rule": True, "value": r["last"], "prev": r["prev"],
                     "kind": "last", "date": r["date"], "epoch": r["epoch"], "volume": r["volume"], "open": None, "high": None,
                     "low": None, "oi": None, "bid": None, "ask": None})
    if not rows:
        raise SourceError(icefut.SOURCE, f"{spec['root']}: nenhum contrato com negócio na página / no traded contract on the page")
    return {"rows": rows, "source": icefut.LABEL, "delay": "ICE, com atraso / delayed", "ingested_at": ing, "stale": stale, "errors": []}


def ice_at(spec: dict, day: date, today: date) -> dict:
    raw, _, _ = _ice_rows(spec)

    sp, errors, ings, stale, fresh = {}, [], [], False, 0
    for r in [r for r in raw if r.get("market_id")][:ICE_HIST_MAX]:
        mid = r["market_id"]
        if store.kv_get(f"commcurve:iceh:{mid}") is None:
            fresh += 1
            if fresh > ICE_HIST_STEP:
                errors.append("ICE: mais vencimentos na próxima atualização (limite de pedidos) / more maturities on the next refresh (request limit)")
                break
        try:  # cached per contract: a refusal half way keeps what was fetched, and the next call goes on from there
            bars, ing, old = cached(f"commcurve:iceh:{mid}", ICE_HIST_TTL, lambda: icefut.history(mid))
        except SourceError as e:
            wait = f" — {round(e.retry_after / 60)} min" if e.retry_after else ""
            errors.append(f"{e}{wait} ({len(sp)} vencimentos / maturities)")
            break
        sp[r["month"]] = {"bars": [tuple(b) for b in bars]}
        ings.append(ing)
        stale = stale or old
    if not sp:
        raise SourceError(icefut.SOURCE, errors[0] if errors else "histórico indisponível / history unavailable")
    h, ing = pack_history(sp), min(ings)
    session, closes = closes_at(h, day.isoformat())
    rows = [{"symbol": f"{spec['root']} {m}", "sec": None, "month": m, "time": f"{m}-01", "expiry": cat.rule_expiry(spec["roll"], m),
             "expiry_rule": True, "value": c, "date": d, "kind": "settle",
             "prev": next((x for dd, x in reversed(bars_of(h, m)) if dd < d), None)} for m, (d, c) in sorted(closes.items())]
    return {"rows": rows, "source": icefut.LABEL, "delay": "", "ingested_at": ing, "stale": stale, "errors": errors,
            "only_listed": True, "session": session}


def _safe(fn, *a):
    try:
        return fn(*a)
    except (SourceError, LookupError, ValueError):
        return None


# ------------------------------------------------------------------ B3 strips

def b3_rows(spec: dict, contracts: list[dict], prev=None) -> list[dict]:
    rate, out = spec.get("rate"), []
    session = max((c["date"] for c in contracts if c.get("date")), default=None)
    for c in contracts:
        val = c.get("settle_rate") if rate else c.get("settle")
        if val is None or not c.get("expiry") or (session and c["expiry"] <= session):
            continue
        p = prev(c["symbol"], c["date"]) if prev and c.get("date") else None
        pv = p and (p.get("settle_rate") if rate else p.get("settle"))
        k = 100 if rate else 1
        out.append({"symbol": c["symbol"], "sec": None, "month": c["expiry"][:7], "time": c["expiry"], "expiry": c["expiry"],
                    "expiry_rule": False, "value": val * k, "prev": pv * k if pv is not None else None,
                    "prev_date": p.get("date") if pv is not None else None, "kind": "settle", "date": c.get("date"), "epoch": None,
                    "open": None, "high": c["high"] * k if c.get("high") is not None else None,
                    "low": c["low"] * k if c.get("low") is not None else None, "volume": c.get("volume"), "oi": None, "bid": None, "ask": None})
    return sorted(out, key=lambda r: r["expiry"])


def b3_strip(spec: dict, today: date) -> dict:
    ts = brapi_futures.term_structure(spec["root"])
    fx = bool(ts.get("fixture"))
    rows = b3_rows(spec, ts["contracts"], None if fx else brapi_futures.previous_bar)
    return {"rows": rows, "source": ts["source"], "delay": "B3, ajuste de fim do dia / end-of-day settlement", "fixture": fx,
            "ingested_at": ts.get("ingested_at"), "stale": ts.get("stale"), "errors": ts.get("errors") or []}


def b3_at(spec: dict, day: date, today: date) -> dict:
    """Settlements of about 14 of the listed maturities (one history request each), all from the same session."""
    live = b3_strip(spec, today)
    rows = live["rows"]
    step = max(1, -(-len(rows) // 14))
    pick = [r for i, r in enumerate(rows) if i % step == 0 or i == len(rows) - 1]
    floor = (day - timedelta(days=7)).isoformat()
    sessions: dict[str, list] = {}
    k = 100 if spec.get("rate") else 1
    with ThreadPoolExecutor(max_workers=4) as pool:
        hist = list(pool.map(lambda r: (r, _safe(brapi_futures.history, r["symbol"])), pick))
    for r, h in hist:
        for b in (h or {}).get("bars") or []:
            val = (b.get("settle_rate") if b.get("settle_rate") is not None else b.get("close")) if spec.get("rate") else b.get("settle")
            if val is not None and floor <= b["date"] <= day.isoformat():
                sessions.setdefault(b["date"], []).append({**r, "value": val * k, "prev": None, "date": b["date"], "kind": "settle"})
    full = [s for s, x in sessions.items() if len(x) >= 2]
    session = max(full, default=None)
    return {"rows": sessions.get(session, []), "source": live["source"], "delay": "", "ingested_at": live["ingested_at"],
            "stale": live["stale"], "errors": [], "only_listed": True, "session": session, "fixture": live.get("fixture"),
            "sampled": len(pick) < len(rows)}


# ------------------------------------------------------------------ curve

def strip(root: str, day: date | None = None) -> dict:
    spec, today = cat.CURVES[root], _today()
    if day is None or day >= today:
        return {"yahoo": yahoo_strip, "ice": ice_strip, "b3": b3_strip}[spec["src"]](spec, today)
    return {"yahoo": yahoo_at, "ice": ice_at, "b3": b3_at}[spec["src"]](spec, day, today)


def vertices(rows: list[dict], as_of: str | None) -> list[dict]:
    """Contracts that make the curve: a value no older than FRESH_DAYS before the session."""
    if not as_of:
        return []
    floor = (date.fromisoformat(as_of) - timedelta(days=FRESH_DAYS)).isoformat()
    return [r for r in rows if r.get("value") is not None and (r.get("date") or "") >= floor]


def _day(q) -> date | None:
    raw = q.get("date")
    if not raw:
        return None
    try:
        d = date.fromisoformat(raw)
    except ValueError as e:
        raise ValueError("data no formato AAAA-MM-DD / date as YYYY-MM-DD") from e
    if d > _today():
        raise ValueError("a data não pode ser futura / the date cannot be in the future")
    return d


def spec_out(spec: dict) -> dict:
    ex = cat.SOURCES.get(spec["ex"], (spec["ex"], spec["ex"]))
    cls = cat.CLASSES.get(spec["cls"]) or {"RATES": ("Juros", "Rates"), "FX": ("Moedas", "Currencies")}.get(spec["cls"], ("", ""))
    return {"root": spec["root"], "pt": spec["pt"], "en": spec["en"], "unit": spec["unit"], "currency": spec["cur"], "src": spec["src"],
            "exchange": ex[1], "cls": spec["cls"], "cls_pt": cls[0], "cls_en": cls[1], "size": spec["size"], "tick": spec["tick"],
            "settle": spec["settle"], "sec": chart_sec(spec), "front": spec["front"], "cot": spec["cot"], "alias": list(spec["alias"]),
            "rate": bool(spec.get("rate")), "cyc": spec.get("cyc")}


def curve(root: str, day: date | None = None) -> dict:
    spec = cat.CURVES[root]
    s = strip(root, day)
    rows = s["rows"]
    as_of = s.get("session") or max((r["date"] for r in rows if r.get("date")), default=None)
    pts = vertices(rows, as_of)
    epoch = max((r["epoch"] for r in pts if r.get("epoch")), default=None)
    return {**spec_out(spec), "requested": day.isoformat() if day else None, "asOf": as_of, "epoch": epoch, "points": pts,
            "contracts": rows, "unpriced": len(rows) - len(pts), "only_listed": bool(s.get("only_listed")),
            "sampled": bool(s.get("sampled")), "source": s["source"], "delay": s["delay"], "fixture": bool(s.get("fixture")),
            "ingested_at": s["ingested_at"], "stale": bool(s["stale"]), "errors": s["errors"]}


def h_curve(q, raw):
    """Every listed month contract of a commodity root (or DI1 / DOL): last or settlement, change, volume, open interest, expiry.

    q: date= YYYY-MM-DD, the settlements of the last session on or before it (default: now)."""
    root = cat.root_of(raw)
    if not root:
        raise LookupError(f"{raw}: sem curva de vencimentos nas fontes gratuitas / {raw}: no listed strip in the free sources")
    return curve(root, _day(q))


def h_roots(q):
    """The commodity roots that have a listed strip: names, unit, exchange, source and aliases."""
    return {"roots": [spec_out(s) for s in cat.CURVES.values()],
            "source": f"{yahoofut.LABEL} · {icefut.LABEL} · {brapi_futures.SOURCE}"}


# ------------------------------------------------------------------ futures-based swaps (CFVL)

GAL = cat.GAL_BBL
T_GAL = cat.BBL_T_GASOIL * GAL  # gallons of gasoil per tonne

# column: id, pt/en label, unit, currency of the value, decimals, terms [(root, weight, fx)] (fx "EURUSD": the leg is in EUR and the
# column in USD), kind "sum" | "ratio"
FAMILIES: dict[str, dict] = {
    "OIL": {"pt": "Petróleo e derivados", "en": "Crude & Products", "cols": [
        ("WTI", "WTI", "USD/bbl", "USD", 2, [("CL", 1)]), ("BRENT", "Brent", "USD/bbl", "USD", 2, [("BZ", 1)]),
        ("BRENT-WTI", "Brent-WTI", "USD/bbl", "USD", 2, [("BZ", 1), ("CL", -1)]), ("HO", "HO", "US¢/gal", "USX", 2, [("HO", 100)]),
        ("HO-WTI", "HO-WTI", "USD/bbl", "USD", 2, [("HO", GAL), ("CL", -1)]), ("HO-BRENT", "HO-Brent", "USD/bbl", "USD", 2, [("HO", GAL), ("BZ", -1)]),
        ("RBOB", "RBOB", "US¢/gal", "USX", 2, [("RB", 100)]), ("RBOB-WTI", "RBOB-WTI", "USD/bbl", "USD", 2, [("RB", GAL), ("CL", -1)]),
        ("RBOB-BRENT", "RBOB-Brent", "USD/bbl", "USD", 2, [("RB", GAL), ("BZ", -1)]),
        ("RBOB-HO", "RBOB-HO", "US¢/gal", "USX", 2, [("RB", 100), ("HO", -100)]), ("GASOIL", "Gasoil", "USD/t", "USD", 2, [("G", 1)]),
        ("HOGO", "HOGO", "US¢/gal", "USX", 2, [("HO", 100), ("G", -100 / T_GAL)]),
        ("CRACK321", "3-2-1", "USD/bbl", "USD", 2, [("RB", 2 * GAL / 3), ("HO", GAL / 3), ("CL", -1)]),
        ("GO-BRENT", "Gasoil-Brent", "USD/bbl", "USD", 2, [("G", 1 / cat.BBL_T_GASOIL), ("BZ", -1)])]},
    "GAS": {"pt": "Gás natural", "en": "Natural Gas", "cols": [
        ("HH", "Henry Hub", "USD/MMBtu", "USD", 3, [("NG", 1)]), ("TTF", "TTF", "EUR/MWh", "EUR", 3, [("TTF", 1)]),
        ("TTF-USD", "TTF US$", "USD/MMBtu", "USD", 3, [("TTF", 1 / cat.MWH_MMBTU, "EURUSD")]),
        ("TTF-HH", "TTF-HH", "USD/MMBtu", "USD", 3, [("TTF", 1 / cat.MWH_MMBTU, "EURUSD"), ("NG", -1)]),
        ("EUA", "EUA", "EUR/t CO2", "EUR", 2, [("EUA", 1)])]},
    "METALS": {"pt": "Metais", "en": "Metals", "cols": [
        ("GOLD", "Gold", "USD/t oz", "USD", 1, [("GC", 1)]), ("SILVER", "Silver", "USD/t oz", "USD", 3, [("SI", 1)]),
        ("AU/AG", "Au/Ag", "x", None, 2, [("GC", 1), ("SI", 1)], "ratio"), ("PLAT", "Platinum", "USD/t oz", "USD", 1, [("PL", 1)]),
        ("PALL", "Palladium", "USD/t oz", "USD", 1, [("PA", 1)]), ("COPPER", "Copper", "US¢/lb", "USX", 2, [("HG", 100)]),
        ("ALUM", "Aluminum", "USD/t", "USD", 1, [("ALI", 1)]), ("HRC", "HRC", "USD/st", "USD", 0, [("HRC", 1)])]},
    "GRAINS": {"pt": "Grãos e oleaginosas", "en": "Grains & Oilseeds", "cols": [
        ("CORN", "Corn", "US¢/bu", "USX", 2, [("ZC", 1)]), ("WHEAT", "Wheat SRW", "US¢/bu", "USX", 2, [("ZW", 1)]),
        ("HRW", "Wheat HRW", "US¢/bu", "USX", 2, [("KE", 1)]), ("HRW-SRW", "HRW-SRW", "US¢/bu", "USX", 2, [("KE", 1), ("ZW", -1)]),
        ("WHEAT-CORN", "Wheat-Corn", "US¢/bu", "USX", 2, [("ZW", 1), ("ZC", -1)]), ("SOY", "Soybeans", "US¢/bu", "USX", 2, [("ZS", 1)]),
        ("MEAL", "Meal", "USD/st", "USD", 1, [("ZM", 1)]), ("SOYOIL", "Soy oil", "US¢/lb", "USX", 2, [("ZL", 1)]),
        ("CRUSH", "Crush", "US¢/bu", "USX", 2, [("ZM", 2.2), ("ZL", 11), ("ZS", -1)]),
        ("SOY/CORN", "Soy/Corn", "x", None, 3, [("ZS", 1), ("ZC", 1)], "ratio")]},
    "SOFTS": {"pt": "Softs", "en": "Softs", "cols": [
        ("COFFEE", "Coffee", "US¢/lb", "USX", 2, [("KC", 1)]), ("SUGAR", "Sugar 11", "US¢/lb", "USX", 2, [("SB", 1)]),
        ("COCOA", "Cocoa", "USD/t", "USD", 0, [("CC", 1)]), ("COTTON", "Cotton", "US¢/lb", "USX", 2, [("CT", 1)]),
        ("OJ", "OJ", "US¢/lb", "USX", 2, [("OJ", 1)])]},
    "LIVESTOCK": {"pt": "Pecuária e laticínios", "en": "Livestock & Dairy", "cols": [
        ("CATTLE", "Live cattle", "US¢/lb", "USX", 3, [("LE", 1)]), ("FEEDER", "Feeder", "US¢/lb", "USX", 3, [("GF", 1)]),
        ("FC-LC", "Feeder-Live", "US¢/lb", "USX", 3, [("GF", 1), ("LE", -1)]), ("HOGS", "Lean hogs", "US¢/lb", "USX", 3, [("HE", 1)]),
        ("MILK3", "Milk III", "USD/cwt", "USD", 2, [("DC", 1)]), ("MILK4", "Milk IV", "USD/cwt", "USD", 2, [("GDK", 1)]),
        ("BUTTER", "Butter", "US¢/lb", "USX", 2, [("CB", 1)]), ("CHEESE", "Cheese", "USD/lb", "USD", 3, [("CSC", 1)])]},
    "B3": {"pt": "Agrícolas B3", "en": "B3 Agriculture", "cols": [
        ("BGI", "Boi gordo", "BRL/@", "BRL", 2, [("BGI", 1)]), ("CCM", "Milho", "BRL/60 kg", "BRL", 2, [("CCM", 1)]),
        ("SJC", "Soja", "USD/60 kg", "USD", 2, [("SJC", 1)]), ("ICF", "Café 4/5", "USD/60 kg", "USD", 2, [("ICF", 1)]),
        ("CNL", "Conilon", "BRL/60 kg", "BRL", 2, [("CNL", 1)]), ("ETH", "Etanol", "BRL/m³", "BRL", 2, [("ETH", 1)])]},
}
_CLASS_FAMILY = {"CRUDE": "OIL", "PRODUCTS": "OIL", "GAS": "GAS", "CARBON": "GAS", "PRECIOUS": "METALS", "BASE": "METALS", "FERROUS": "METALS",
                 "GRAINS": "GRAINS", "OILSEEDS": "GRAINS", "SOFTS": "SOFTS", "FIBER": "SOFTS", "LIVESTOCK": "LIVESTOCK", "DAIRY": "LIVESTOCK"}
FAMILY_OF = {t[0]: fam for fam, f in reversed(FAMILIES.items()) for c in f["cols"] for t in c[5]}


def pricing_days(start: date, end: date) -> list[date]:
    """Weekdays of [start, end], without New Year's Day and Christmas (exchange holidays move the average by one day)."""
    out, d = [], start
    while d <= end:
        if cat._bd(d):
            out.append(d)
        d += timedelta(days=1)
    return out


class Pricer:
    """Prices a pricing day with the contract that is the reference of that day (see commcatalog: conv, gap)."""

    def __init__(self, spec: dict, pts: list[dict]):
        self.spec = spec
        self.pts = sorted(pts, key=lambda p: (p["expiry"], p["month"]))
        self.by_month = {p["month"]: p for p in pts}
        self.floor = ""  # last trading day of the contract before the first one we have: earlier days belong to it
        if pts and spec["src"] != "b3" and spec["conv"] == "nearby":
            mm = cat.add_months(min(self.by_month), -1)
            while cat.ALL[int(mm[5:7]) - 1] not in spec.get("cyc", cat.ALL):
                mm = cat.add_months(mm, -1)
            self.floor = cat.rule_expiry(spec["roll"], mm)

    def contract(self, d: date) -> dict | None:
        if d.isoformat() <= self.floor:
            return None
        if self.spec["conv"] == "month":
            return self.by_month.get(f"{d:%Y-%m}")
        p = next((p for p in self.pts if p["expiry"] >= d.isoformat()), None)
        if not p:
            return None
        ahead = (int(p["month"][:4]) - d.year) * 12 + int(p["month"][5:7]) - d.month
        return p if ahead <= self.spec["gap"] else None

    def average(self, days: list[date]) -> dict | None:
        """{value, prev, main} of a set of pricing days; None when a day has no reference contract."""
        tot = pre = 0.0
        ok_prev, weight = True, {}
        for d in days:
            c = self.contract(d)
            if not c:
                return None
            tot += c["value"]
            if c.get("prev") is None:
                ok_prev = False
            else:
                pre += c["prev"]
            weight[c["symbol"]] = weight.get(c["symbol"], 0) + 1
        if not days:
            return None
        return {"value": tot / len(days), "prev": pre / len(days) if ok_prev else None, "main": max(weight, key=weight.get),
                "legs": [[s, round(n / len(days), 4)] for s, n in weight.items()]}


def _mean(cells: list[dict | None]) -> dict | None:
    if not cells or any(c is None for c in cells):
        return None
    n = len(cells)
    return {"value": sum(c["value"] for c in cells) / n, "main": cells[0]["main"],
            "prev": sum(c["prev"] for c in cells) / n if all(c["prev"] is not None for c in cells) else None, "legs": []}


_MON_EN = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_MON_PT = ("Jan", "Fev", "Mar", "Abr", "Mai", "Jun", "Jul", "Ago", "Set", "Out", "Nov", "Dez")


def _month_days(month: str) -> list[date]:
    y, m = int(month[:4]), int(month[5:7])
    return pricing_days(date(y, m, 1), date(*cat._shift(y, m, 1), 1) - timedelta(days=1))


def _plus_months(d: date, k: int) -> date:
    y, m = cat._shift(d.year, d.month, k)
    last = (date(*cat._shift(y, m, 1), 1) - timedelta(days=1)).day
    return date(y, m, min(d.day, last))


def tenor_rows(as_of: date, kind: str, months: int, quarters: int, years: int) -> list[dict]:
    """The tenors: {sec: M|Q|Y, pt, en, months: [...]} for calendar periods or {days: [...]} for rolling windows. A quarter
    that has already started holds its remaining months (as the terminal shows it: Q2-24 = Jun-24)."""
    first = f"{as_of.year}-{as_of.month:02d}"
    first = cat.add_months(first, 1)
    out: list[dict] = []

    def rolling(sec: str, n: int, width: int, unit_pt: str, unit_en: str):
        for k in range(n):
            a = _plus_months(as_of, k * width) + timedelta(days=1)
            b = _plus_months(as_of, (k + 1) * width)
            out.append({"sec": sec, "pt": f"{k + 1}{unit_pt}", "en": f"{k + 1}{unit_en}", "days": pricing_days(a, b)})

    if kind == "rolling":
        rolling("M", months, 1, "M", "M")
    else:
        for k in range(months):
            mm = cat.add_months(first, k)
            y, m = mm[2:4], int(mm[5:7])
            out.append({"sec": "M", "pt": f"{_MON_PT[m - 1]}-{y}", "en": f"{_MON_EN[m - 1]}-{y}", "months": [mm]})
    if kind == "specific":
        mm, seen = first, 0
        while seen < quarters:
            qn = (int(mm[5:7]) - 1) // 3 + 1
            members = [mm]
            while (int(members[-1][5:7]) - 1) % 3 != 2:
                members.append(cat.add_months(members[-1], 1))
            out.append({"sec": "Q", "pt": f"T{qn}-{mm[2:4]}", "en": f"Q{qn}-{mm[2:4]}", "months": members, "partial": len(members) < 3})
            mm, seen = cat.add_months(members[-1], 1), seen + 1
        y0 = int(first[:4]) + (0 if first[5:] == "01" else 1)
        for k in range(years):
            y = y0 + k
            out.append({"sec": "Y", "pt": f"Cal-{y % 100:02d}", "en": f"Cal-{y % 100:02d}", "months": [f"{y}-{m:02d}" for m in range(1, 13)]})
    else:
        rolling("Q", quarters, 3, "T", "Q")
        rolling("Y", years, 12, "A", "Y")
    return out


def column_value(col: tuple, cells: dict[str, dict | None], fx: dict) -> dict | None:
    """One matrix cell from the averages of its legs."""
    kind = col[6] if len(col) > 6 else "sum"
    legs = []
    for term in col[5]:
        c = cells.get(term[0])
        if c is None:
            return None
        k = term[1]
        if len(term) > 2:
            rate = fx.get(term[2])
            if not rate:
                return None
            k *= rate
        legs.append((c, k))
    if kind == "ratio":
        (a, _), (b, _) = legs
        val = a["value"] / b["value"] if b["value"] else None
        prev = a["prev"] / b["prev"] if a["prev"] is not None and b["prev"] else None
        if val is None:
            return None
    else:
        val = sum(c["value"] * k for c, k in legs)
        prev = sum(c["prev"] * k for c, k in legs) if all(c["prev"] is not None for c, _ in legs) else None
    out = {"v": val, "p": prev, "main": legs[0][0]["main"], "legs": legs[0][0]["legs"]}
    return out


def insights(cols: list[dict], rows: list[dict], n: int = 5) -> dict:
    """The largest percent moves since the previous settlement, over every cell of the matrix."""
    items = []
    for r in rows:
        for c in cols:
            x = r["cells"].get(c["id"])
            if x and x.get("p") not in (None, 0) and x["v"] != x["p"]:
                items.append({"col": c["id"], "label": c["label"], "pt": r["pt"], "en": r["en"], "ticker": x["main"], "sec": x.get("sec"),
                              "pct": (x["v"] - x["p"]) / abs(x["p"]), "prev": x["p"], "cur": x["v"], "unit": c["unit"]})
    up = sorted((i for i in items if i["pct"] > 0), key=lambda i: -i["pct"])[:n]
    down = sorted((i for i in items if i["pct"] < 0), key=lambda i: i["pct"])[:n]
    return {"up": up, "down": down}


def _fx_quotes() -> dict:
    q, ing, stale = cached("commcurve:fx", FX_TTL, lambda: yahoofut.quotes(["EURUSD=X", "BRL=X"]))
    return {"EURUSD": (q.get("EURUSD=X") or {}).get("last"), "USDBRL": (q.get("BRL=X") or {}).get("last"),
            "date": (q.get("EURUSD=X") or q.get("BRL=X") or {}).get("date"), "ingested_at": ing, "stale": stale}


def fx_factor(cur: str | None, target: str, fx: dict) -> float | None:
    """Multiplier from a column's currency (USX = US cents) into the target one; None without a rate."""
    if target == "DEFAULT" or cur is None:
        return 1.0
    usd = {"USD": 1.0, "USX": 0.01, "EUR": fx.get("EURUSD"), "BRL": 1 / fx["USDBRL"] if fx.get("USDBRL") else None}.get(cur)
    out = {"USD": 1.0, "EUR": 1 / fx["EURUSD"] if fx.get("EURUSD") else None, "BRL": fx.get("USDBRL")}.get(target)
    return usd * out if usd and out else None


def _int(q, k: str, default: int, hi: int) -> int:
    raw = q.get(k)
    if raw in (None, ""):
        return default
    if not str(raw).isdigit() or not 0 <= int(raw) <= hi:
        raise ValueError(f"{k}: 0 a {hi} / 0 to {hi}")
    return int(raw)


def fairvalues(family: str, kind: str, target: str, day: date | None, months: int, quarters: int, years: int) -> dict:
    fam = FAMILIES[family]
    roots = list(dict.fromkeys(t[0] for c in fam["cols"] for t in c[5]))
    errors, strips = {}, {}

    def load(r):
        try:
            return r, curve(r, day)
        except (SourceError, LookupError, ValueError) as e:
            return r, e

    with ThreadPoolExecutor(max_workers=4) as pool:
        for r, got in pool.map(load, roots):
            if isinstance(got, Exception):
                errors[r] = str(got)
            else:
                strips[r] = got
    if not strips:
        raise SourceError("COMM", "; ".join(f"{k}: {v}" for k, v in errors.items()) or "sem curvas / no strips")
    fx: dict = {}
    if target != "DEFAULT" or any(len(t) > 2 for c in fam["cols"] for t in c[5]):
        try:
            fx = _fx_quotes()
        except SourceError as e:
            errors["FX"] = str(e)
    as_of = date.fromisoformat(max((s["asOf"] for s in strips.values() if s["asOf"]), default=(day or _today()).isoformat()))
    pricers = {r: Pricer(cat.CURVES[r], s["points"]) for r, s in strips.items()}
    secs = {p["symbol"]: p.get("sec") for s in strips.values() for p in s["points"]}
    cols = [{"id": c[0], "label": c[1], "unit": c[2], "cur": c[3], "dec": c[4], "roots": [t[0] for t in c[5]]} for c in fam["cols"]]
    rows = []
    for tn in tenor_rows(day or as_of, kind, months, quarters, years):
        legs = {r: (p.average(tn["days"]) if "days" in tn else _mean([p.average(_month_days(m)) for m in tn["months"]])
                    if len(tn["months"]) > 1 else p.average(_month_days(tn["months"][0]))) for r, p in pricers.items()}
        cells = {}
        for c, out in zip(fam["cols"], cols):
            x = column_value(c, legs, fx)
            k = fx_factor(c[3], target, fx)
            if x is None or k is None:
                continue
            cells[c[0]] = {"v": x["v"] * k, "p": x["p"] * k if x["p"] is not None else None, "main": x["main"], "sec": secs.get(x["main"]),
                           "legs": x["legs"]}
        rows.append({"sec": tn["sec"], "pt": tn["pt"], "en": tn["en"], "partial": bool(tn.get("partial")), "cells": cells})
    if target != "DEFAULT":
        for c in cols:
            if c["cur"]:
                c["unit"] = f"{target}/{c['unit'].partition('/')[2]}"
    used = [c for c in cols if any(c["id"] in r["cells"] for r in rows)]
    return {"family": family, "pt": fam["pt"], "en": fam["en"], "tenor": kind, "fx": target, "fx_rates": fx, "asOf": as_of.isoformat(),
            "requested": day.isoformat() if day else None, "cols": cols, "rows": rows, "empty": [c["id"] for c in cols if c not in used],
            "insights": insights(cols, rows), "errors": errors,
            "families": [{"id": k, "pt": f["pt"], "en": f["en"]} for k, f in FAMILIES.items()],
            "strips": [{"root": r, "asOf": s["asOf"], "source": s["source"], "pt": s["pt"], "en": s["en"]} for r, s in strips.items()],
            "source": " · ".join(sorted({s["source"] for s in strips.values()})), "fixture": any(s["fixture"] for s in strips.values()),
            "ingested_at": max((s["ingested_at"] for s in strips.values() if s["ingested_at"]), default=None),
            "stale": any(s["stale"] for s in strips.values()),
            "method": {"pt": "Implícito nos futuros, sem modelo: média, nos dias úteis do período, do contrato de referência de cada dia "
                             "(o primeiro ainda não vencido; gás: o contrato do mês). Trimestre e ano = média dos meses. HO/RBOB ×42 = "
                             "US$/bbl; gasóleo 7,45 bbl/t. Vazio = falta contrato listado em algum dia.",
                       "en": "Futures-implied, no model: the average, over the period's business days, of each day's reference contract "
                             "(the first not expired; gas: the month's own). Quarter and year = mean of months. HO/RBOB ×42 = USD/bbl; "
                             "gasoil 7.45 bbl/t. Blank = a day has no listed contract."}}


def h_fairvalues(q):
    """CFVL: futures-based swap matrix (tenor averages of listed futures), spreads, cracks and the day's largest moves.

    q: family= OIL GAS METALS GRAINS SOFTS LIVESTOCK B3 or a root; tenor= specific rolling hybrid; fx= default USD EUR BRL;
    date= pricing date; months= quarters= years= how many tenors."""
    family = (q.get("family") or "OIL").upper()
    if family not in FAMILIES:
        root = cat.root_of(family) or ""
        family = FAMILY_OF.get(root) or _CLASS_FAMILY.get((cat.ROOTS.get(root) or {}).get("cls", ""), "")
        if not family:
            raise ValueError(f"{q.get('family')}: sem matriz de swaps / no swap matrix ({', '.join(FAMILIES)})")
    kind = (q.get("tenor") or "specific").lower()
    if kind not in ("specific", "rolling", "hybrid"):
        raise ValueError("tenor: specific | rolling | hybrid")
    target = (q.get("fx") or "DEFAULT").upper()
    if target not in ("DEFAULT", "USD", "EUR", "BRL"):
        raise ValueError("fx: default | USD | EUR | BRL")
    return fairvalues(family, kind, target, _day(q), _int(q, "months", 12, 36), _int(q, "quarters", 6, 12), _int(q, "years", 3, 6))


# ------------------------------------------------------------------ products (COMM)

def spread_symbols(today: date) -> tuple[list[str], list[tuple]]:
    """The Yahoo legs of every computed spread and, per spread, its month and legs ((root, weight, month, symbol | None))."""
    syms, out = [], []
    for spec in cat.SPREAD_SPECS:
        month = cat.next_month(spec[7], today, cat.skip_of(r for r, *_ in spec[8]))
        legs = []
        for root, k, off in spec[8]:
            r = cat.ROOTS[root]
            mm = month
            if off:
                mm = cat.add_months(month, 1)
                while r["src"] == "yahoo" and cat.ALL[int(mm[5:7]) - 1] not in spec[7] and spec[7] != "H":
                    mm = cat.add_months(mm, 1)
            sym = yahoofut.symbol(root, r["sfx"], int(mm[:4]), int(mm[5:7])) if r["src"] == "yahoo" else None
            legs.append((root, k, mm, sym))
            if sym:
                syms.append(sym)
        out.append((spec, month, legs))
    return list(dict.fromkeys(syms)), out


def spread_value(how: str, legs: list[tuple], price, field: str) -> float | None:
    vals = []
    for root, k, mm, sym in legs:
        x = price(root, mm, sym)
        v = x.get(field) if x else None
        if v is None:
            return None
        vals.append((v, k))
    if how == "ratio":
        return vals[0][0] / vals[1][0] if vals[1][0] else None
    return sum(v * k for v, k in vals)


def _fresh(d: str | None, today: date) -> bool:
    return bool(d) and d >= (today - timedelta(days=FRESH_DAYS)).isoformat()


def product_quotes(today: date) -> tuple[dict, dict, str | None]:
    """({symbol: quote}, {ice root: [rows]}, errors…) for the catalogue, one Yahoo call per 100 symbols."""
    syms, _ = spread_symbols(today)
    extra_fronts, extra_months = commquotes.yahoo_symbols(today)
    fronts = [s["front"] for s in cat.ROOTS.values() if s["front"]] + [i[0] for i in cat.INDICES] + extra_fronts
    errors: dict[str, str] = {}
    try:
        q, ing, _ = cached("commcurve:products:q", QUOTE_TTL, lambda: yahoofut.quotes(fronts + syms))
    except SourceError as e:
        q, ing = {}, None
        errors["Yahoo"] = str(e)
    try:  # month contracts of the thin CFTC-only products: their daily settlement, also without a trade
        spark, _, _ = cached("commcurve:products:spark", HIST_TTL, lambda: yahoofut.spark(extra_months, "1mo", "1d"))
    except SourceError as e:
        spark = {}
        errors["Yahoo"] = str(e)
    ice = {}
    for r, s in cat.ROOTS.items():
        if s["src"] == "ice":
            try:
                ice[r] = _ice_rows(s)[0]
            except SourceError as e:
                errors["ICE"] = str(e)
    return q, ice, {"errors": errors, "ingested_at": ing, "spark": spark}


def _b3_quote(root: str):
    from . import commodities  # the GLCO module holds the front-contract rule
    ts = brapi_futures.term_structure(root)
    if ts.get("fixture"):
        return None
    c = commodities.front(ts["contracts"])
    if not c:
        return None
    p = brapi_futures.previous_bar(c["symbol"], c["date"])
    return {"last": c["settle"], "prev": p["settle"] if p else None, "date": c["date"], "name": c["symbol"]}


def base_product(spec: dict) -> dict:
    return {"id": spec["root"], "pt": spec["pt"], "en": spec["en"], "cls": spec["cls"], "type": "OUTRIGHT", "spread": None, "src": spec["ex"],
            "exchange": cat.SOURCES[spec["ex"]][1], "loc": spec["loc"], "unit": spec["unit"], "size": spec["size"], "tick": spec["tick"],
            "settle": spec["settle"], "curve": spec["root"], "sec": chart_sec(spec) if spec["src"] == "yahoo" else None,
            "cot": spec["cot"], "words": " ".join([spec["root"], *spec["alias"], spec["words"]]), "oi": None, "last": None, "chg": None, "pct": None,
            "date": None, "contract": None, "source": None, "cyc": spec.get("cyc")}


def _apply(p: dict, last, prev, day, contract, source) -> dict:
    p.update(last=last, chg=last - prev if prev is not None else None, pct=(last - prev) / abs(prev) if prev else None, date=day, contract=contract,
             source=source)
    return p


def build_products(today: date, q: dict, ice: dict, b3: dict, cot_rows: list[dict], labels: dict, extra: dict | None = None) -> list[dict]:
    """extra: {CFTC code: commquotes.extra row} prices (or the reason there is none) of the CFTC-only contracts."""
    out = []
    oi = {str(r.get("cftc_contract_market_code") or "").upper(): r for r in cot_rows}
    for spec in cat.ROOTS.values():
        p = base_product(spec)
        if spec["src"] == "yahoo":
            x = q.get(spec["front"])
            if x and _fresh(x.get("date"), today):
                _apply(p, x["last"], x.get("prev"), x["date"], x.get("name"), yahoofut.LABEL)
        elif spec["src"] == "ice":
            rows = [r for r in ice.get(spec["root"]) or [] if cat.rule_expiry(spec["roll"], r["month"]) >= today.isoformat()]
            if rows:
                _apply(p, rows[0]["last"], rows[0]["prev"], rows[0]["date"], rows[0]["month"], icefut.LABEL)
        else:
            x = b3.get(spec["root"])
            if x and x.get("last") is not None:
                _apply(p, x["last"], x.get("prev"), x["date"], x["name"], brapi_futures.SOURCE)
        row = oi.get(spec["cot"] or "")
        if row:
            p["oi"] = int(float(row.get("open_interest_all") or 0))
        p["active"] = p["last"] is not None or bool(p["oi"])
        out.append(p)
    for sid, pt, en, unit in cat.INDICES:
        x = q.get(sid)
        p = {"id": sid.replace("^", "").replace("=F", ""), "pt": pt, "en": en, "cls": "INDEX", "type": "OUTRIGHT", "spread": None,
             "src": "CME" if sid.endswith("=F") else "EXCH", "exchange": (x or {}).get("exchange"), "loc": "GL", "unit": unit, "size": None, "tick": None,
             "settle": None, "curve": None, "sec": _sec(sid), "cot": None, "words": sid, "oi": None, "last": None, "chg": None, "pct": None,
             "date": None, "contract": None, "source": None}
        if x and _fresh(x.get("date"), today):
            _apply(p, x["last"], x.get("prev"), x["date"], x.get("name"), yahoofut.LABEL)
        p["active"] = p["last"] is not None
        out.append(p)
    _, spreads = spread_symbols(today)

    def price(root, mm, sym):
        if sym:
            x = q.get(sym)
            return x if x and _fresh(x.get("date"), today) else None
        return next((r for r in ice.get(root) or [] if r["month"] == mm), None)

    for spec, month, legs in spreads:
        sid, pt, en, cls, kind, unit, loc, _, _, how = spec
        last, prev = (spread_value(how, legs, price, f) for f in ("last", "prev"))
        dates = [x["date"] for x in (price(r, m, s) for r, _, m, s in legs) if x and x.get("date")]
        names = list(dict.fromkeys(s.partition(".")[0] if s else f"{r} {m}" for r, _, m, s in legs))
        p = {"id": sid, "pt": pt, "en": en, "cls": cls, "type": "SPREAD", "spread": kind, "src": "CALC", "exchange": "PersonalBB", "loc": loc,
             "unit": unit, "size": None, "tick": None, "settle": None, "curve": None, "sec": None, "cot": None, "words": " ".join(r for r, *_ in legs),
             "oi": None, "last": None, "chg": None, "pct": None, "date": None, "contract": " · ".join(names), "source": None,
             "legs": [{"root": r, "weight": k, "month": m, "sec": _sec(s)} for r, k, m, s in legs]}
        if last is not None:
            _apply(p, last, prev, min(dates) if dates else None, p["contract"], f"{yahoofut.LABEL} (calculado / computed)")
        p["active"] = last is not None
        out.append(p)
    mapped = {s["cot"] for s in cat.ROOTS.values() if s["cot"]}
    for r in cot_rows:
        code = str(r.get("cftc_contract_market_code") or "").upper()
        if code in mapped:
            continue
        p = cat.cftc_product(r, labels.get(code))
        if not p:
            continue
        item = {**p, "tick": None, "settle": None, "curve": None, "sec": None, "words": code, "last": None, "chg": None, "pct": None,
                "date": None, "contract": None, "source": None}
        x = (extra or {}).get(code) or {}
        if x.get("value") is not None:
            _apply(item, x["value"], x.get("prev"), x["date"], x.get("contract"), x["source"])
            item.update(unit=x.get("unit") or item["unit"], size=x.get("size") or item["size"], kind=x.get("kind"),
                        stale=not _fresh(x["date"], today))
        else:
            item["note"] = x.get("note") or list(commquotes.no_free(code, p["src"]))
        out.append(item)
    return out


def h_products(q):
    """COMM: the commodity product catalogue (Yahoo / ICE / B3 futures, CFTC commodity contracts, computed spreads) with facets."""
    from . import config, cotscreen
    today = _today()
    quotes, ice, info = product_quotes(today)
    errors = info["errors"]
    b3 = {}
    if config.BRAPI_TOKEN:
        for s in cat.ROOTS.values():
            if s["src"] == "b3":
                try:
                    b3[s["root"]] = _b3_quote(s["root"])
                except (SourceError, LookupError, ValueError) as e:
                    errors[f"B3 {s['root']}"] = str(e)
    cot_rows, cot_date = [], None
    try:
        data, _, _ = cotscreen._cot_cached(f"cftc:cot:v{cotscreen.CACHE_VERSION}:list", cotscreen._cot_fetch_list)
        cot_rows, cot_date = data.get("rows") or [], data.get("last")
    except SourceError as e:
        errors["CFTC"] = str(e)
    got, due = commquotes.stored()
    commquotes.kick(due)
    st = commquotes.status()
    if st["error"]:
        errors["ICE"] = st["error"]
    extra = commquotes.extra(today, quotes, info["spark"], got, loading=bool(due))
    items = build_products(today, quotes, ice, b3, cot_rows, cotscreen.COT_LABELS, extra)
    return {"items": items, "facets": cat.facet_labels(), "cot_date": cot_date, "b3": bool(config.BRAPI_TOKEN), "errors": errors,
            "loading": {"ice": st["loading"] or (len(due) if due and not st["error"] else 0)},
            "source": f"{yahoofut.LABEL} · {icefut.LABEL} · CFTC" + (f" · {brapi_futures.SOURCE}" if b3 else ""),
            "ingested_at": info["ingested_at"] or now_iso(), "asOf": max((i["date"] for i in items if i.get("date")), default=None)}


# ------------------------------------------------------------------ energy strips (NRGF / NRGS / CLOP / SWPP / CMBQ)

# (root, group, EIA spot id or None)
ENERGY_ROOTS = (("CL", "crude", "WTI"), ("BZ", "crude", "BRENT"), ("B", "crude", "BRENT"), ("HO", "products", "HO_NY"),
                ("RB", "products", "GAS_NY"), ("G", "products", None), ("NG", "gas", "HENRYHUB"), ("TTF", "gas", None))
STRIPS = (("m1", 1), ("m3", 3), ("m6", 6), ("m12", 12))


def strip_average(points: list[dict]) -> dict | None:
    """{value, prev, months, from, to} of consecutive listed contracts (simple mean); prev only when every leg has one."""
    if not points:
        return None
    n = len(points)
    return {"value": sum(p["value"] for p in points) / n,
            "prev": sum(p["prev"] for p in points) / n if all(p.get("prev") is not None for p in points) else None,
            "months": n, "from": points[0]["month"], "to": points[-1]["month"]}


def energy_strips(points: list[dict]) -> dict:
    """Strip averages of one curve: the next 1, 3, 6 and 12 listed months (only when all are there) and each calendar
    year with its listed months."""
    pts = sorted(points, key=lambda p: p["month"])
    out = {key: strip_average(pts[:n]) if len(pts) >= n else None for key, n in STRIPS}
    years: dict = {}
    for p in pts:
        years.setdefault(p["month"][:4], []).append(p)
    out["years"] = {y: strip_average(v) for y, v in years.items()}
    return out


def _fixture_points(root: str, today: date) -> list[dict]:
    base = {"CL": 80.0, "BZ": 84.0, "B": 84.1, "HO": 2.6, "RB": 2.4, "G": 780.0, "NG": 3.2, "TTF": 30.0}[root]
    out = []
    for k in range(24):
        month = cat.add_months(f"{today.year}-{today.month:02d}", k + 1)
        value = round(base * (1 - k / 400), 4)
        out.append({"symbol": f"{root} {month}", "sec": None, "month": month, "value": value, "prev": round(value * 0.996, 4),
                    "volume": max(0, 90000 - k * 4000), "date": today.isoformat(), "kind": "settle"})
    return out


def h_energy(q):
    """NRGF / NRGS / CLOP / SWPP / CMBQ: the energy curves side by side, with strip averages and the physical spot."""
    today, errors, rows = _today(), [], []
    fixtures_on = config.MODE == "fixtures"

    def load(item):
        root = item[0]
        if fixtures_on:
            return item, {"points": _fixture_points(root, today), "asOf": today.isoformat(), "source": "FIXTURE", "stale": False,
                          "ingested_at": now_iso()}
        try:
            return item, curve(root)
        except (SourceError, LookupError, ValueError) as e:
            return item, e

    spot: dict = {}
    try:
        spot, _, _ = energyprices._spot(errors)
    except SourceError as e:
        errors.append(str(e))
    with ThreadPoolExecutor(max_workers=4) as pool:
        for (root, group, spot_id), got in pool.map(load, ENERGY_ROOTS):
            if isinstance(got, Exception):
                errors.append(f"{root}: {got}")
                continue
            spec = cat.CURVES[root]
            pts = sorted(got["points"], key=lambda p: p["month"])
            physical = None
            if spot.get(spot_id):
                day = max(spot[spot_id])
                physical = {"id": spot_id, "date": day, "value": spot[spot_id][day]}
            rows.append({"root": root, "group": group, "name_pt": spec["pt"], "name_en": spec["en"], "unit": spec["unit"],
                         "exchange": cat.SOURCES.get(spec["ex"], (spec["ex"], spec["ex"]))[1], "asOf": got["asOf"], "source": got["source"],
                         "stale": bool(got["stale"]), "ingested_at": got.get("ingested_at"),
                         "points": [{k: p.get(k) for k in ("month", "value", "prev", "volume", "date", "kind", "sec")} for p in pts[:36]],
                         "strips": energy_strips(pts), "spot": physical})
    if not rows:
        raise SourceError("COMM", "; ".join(errors) or "sem curvas / no strips")
    ingested = min((r["ingested_at"] for r in rows if r["ingested_at"]), default=None)
    return {"rows": rows, "errors": errors, "computed": True, "fixture": fixtures_on, "url": None,
            "source": " · ".join(sorted({r["source"] for r in rows})) + " · EIA", "ingested_at": ingested, "stale": any(r["stale"] for r in rows)}


ROUTES_GET: list = [
    (r"^/api/comm/energy$", h_energy),
    (r"^/api/comm/roots$", h_roots),
    (r"^/api/comm/products$", h_products),
    (r"^/api/comm/fairvalues$", h_fairvalues),
    (r"^/api/comm/curve/([A-Za-z0-9.=_\-]+)$", h_curve),
]
ROUTES_POST: list = []
