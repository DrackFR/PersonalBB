"""GLCO: commodities monitor — energy, metals, grains, softs and livestock futures, B3 agricultural futures
and EIA weekly petroleum stocks.

International: brapi quotes Yahoo-style continuous futures (CL=F, GC=F …; paid token, delayed minutes). Without a token,
and for the symbols brapi does not answer, Yahoo's own quotes of the same symbols (yahoofut, no key, unofficial) fill the
rows; a symbol whose last trade is older than FRESH_DAYS is left out (TIO=F still answers its 2021 price).
The contract month is shown only when the name states it ("Crude Oil Dec 26"): the =F series rolls on
Yahoo's own schedule and neither source gives an expiry here. %1M / %YTD / %1Y and the 60-session sparkline come from
that continuous series (worldmarkets.history, cache shared with WEI) — not back-adjusted at rolls, so a
return across a roll mixes two contracts. Units are each exchange's quote units (brapi "USX" = US cents).
B3: per root the nearest contract that traded in the last session (else the nearest listed), end-of-day
settlement from the brapi Pro futures API; change vs the previous stored session; returns and sparkline
from that contract's own history (no roll). EIA: Weekly Petroleum Status Report table 4 (ir.eia.gov CSV,
no key; released Wednesdays 10:30 ET for the week ending the previous Friday), million barrels.
"""

import csv
import io
import json
import re
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

from . import config, store, worldmarkets
from .kvcache import cached
from .net import SourceError, get_bytes, get_json, now_iso
from .sources import brapi_futures, yahoofut

# (group id, pt, en, [(symbol, pt, en, unit)])
GROUPS: list[tuple[str, str, str, list[tuple[str, str, str, str]]]] = [
    ("energy", "Energia", "Energy", [
        ("CL=F", "Petróleo WTI (NYMEX)", "WTI crude (NYMEX)", "US$/bbl"),
        ("BZ=F", "Petróleo Brent (ICE)", "Brent crude (ICE)", "US$/bbl"),
        ("NG=F", "Gás natural Henry Hub", "Henry Hub natural gas", "US$/MMBtu"),
        ("RB=F", "Gasolina RBOB", "RBOB gasoline", "US$/gal"),
        ("HO=F", "Diesel / óleo de aquecimento (ULSD)", "Heating oil (ULSD)", "US$/gal")]),
    ("metals", "Metais", "Metals", [
        ("GC=F", "Ouro (COMEX)", "Gold (COMEX)", "US$/oz t"),
        ("SI=F", "Prata (COMEX)", "Silver (COMEX)", "US$/oz t"),
        ("PL=F", "Platina (NYMEX)", "Platinum (NYMEX)", "US$/oz t"),
        ("PA=F", "Paládio (NYMEX)", "Palladium (NYMEX)", "US$/oz t"),
        ("HG=F", "Cobre (COMEX)", "Copper (COMEX)", "US$/lb"),
        ("ALI=F", "Alumínio (COMEX)", "Aluminum (COMEX)", "US$/t")]),
    ("grains", "Grãos e oleaginosas", "Grains and oilseeds", [
        ("ZC=F", "Milho (CBOT)", "Corn (CBOT)", "US¢/bu"),
        ("ZS=F", "Soja (CBOT)", "Soybeans (CBOT)", "US¢/bu"),
        ("ZM=F", "Farelo de soja (CBOT)", "Soybean meal (CBOT)", "US$/short ton"),
        ("ZL=F", "Óleo de soja (CBOT)", "Soybean oil (CBOT)", "US¢/lb"),
        ("ZW=F", "Trigo SRW (CBOT)", "SRW wheat (CBOT)", "US¢/bu"),
        ("KE=F", "Trigo HRW (KC)", "HRW wheat (KC)", "US¢/bu")]),
    ("softs", "Softs", "Softs", [
        ("KC=F", "Café arábica (ICE)", "Arabica coffee (ICE)", "US¢/lb"),
        ("SB=F", "Açúcar nº 11 (ICE)", "Sugar No. 11 (ICE)", "US¢/lb"),
        ("CC=F", "Cacau (ICE)", "Cocoa (ICE)", "US$/t"),
        ("CT=F", "Algodão (ICE)", "Cotton (ICE)", "US¢/lb"),
        ("OJ=F", "Suco de laranja (ICE)", "Orange juice (ICE)", "US¢/lb")]),
    ("livestock", "Pecuária", "Livestock", [
        ("LE=F", "Boi gordo (CME)", "Live cattle (CME)", "US¢/lb"),
        ("GF=F", "Bezerro / feeder cattle (CME)", "Feeder cattle (CME)", "US¢/lb"),
        ("HE=F", "Suíno magro (CME)", "Lean hogs (CME)", "US¢/lb")]),
]
# Rows quoted by Yahoo only (GROUPS is also the symbol set GMM asks brapi for): group id -> items
YAHOO_ONLY: dict[str, list[tuple[str, str, str, str]]] = {
    "energy": [("TTF=F", "Gás natural TTF (Países Baixos)", "Dutch TTF natural gas", "EUR/MWh")],
    "metals": [("HRC=F", "Bobina de aço a quente (EUA)", "Hot-rolled coil steel (US)", "US$/short ton")],
    "grains": [("ZO=F", "Aveia (CBOT)", "Oats (CBOT)", "US¢/bu"), ("ZR=F", "Arroz (CBOT)", "Rough rice (CBOT)", "US$/cwt")],
    "softs": [("LBR=F", "Madeira (CME)", "Lumber (CME)", "US$/mbf")],
}
# B3 roots (brapi Pro futures): root, pt, en, unit, unit en
B3_ROOTS = [
    ("BGI", "Boi gordo", "Live cattle", "R$/@", "R$/arroba (15 kg)"),
    ("CCM", "Milho", "Corn", "R$/saca 60 kg", "R$/60 kg bag"),
    ("SJC", "Soja (mini CME)", "Soybeans (CME mini)", "US$/saca 60 kg", "US$/60 kg bag"),
    ("SOY", "Soja FOB Santos", "Soybeans FOB Santos", "US$/t", "US$/t"),
    ("ICF", "Café arábica 4/5", "Arabica coffee 4/5", "US$/saca 60 kg", "US$/60 kg bag"),
    ("CNL", "Café conilon", "Conilon coffee", "R$/saca 60 kg", "R$/60 kg bag"),
    ("ETH", "Etanol hidratado", "Hydrous ethanol", "R$/m³", "R$/m³"),
]
QUOTE_TTL = 60
HIST_TTL = 6 * 3600
FRESH_DAYS = 10
EIA_TTL = 6 * 3600
EIA_URL = "https://ir.eia.gov/wpsr/table4.csv"
EIA_PAGE = "https://www.eia.gov/petroleum/supply/weekly/"
# WPSR table 4 stub → pt, en (million barrels)
EIA_ROWS = [
    ("Crude Oil", "Petróleo bruto (inclui SPR)", "Crude oil (incl. SPR)"),
    ("Commercial (Excluding SPR)", "Petróleo comercial (exclui SPR)", "Commercial crude (excl. SPR)"),
    ("Cushing", "Cushing, Oklahoma (WTI)", "Cushing, Oklahoma (WTI)"),
    ("SPR", "Reserva estratégica (SPR)", "Strategic reserve (SPR)"),
    ("Total Motor Gasoline", "Gasolina", "Motor gasoline"),
    ("Distillate Fuel Oil", "Destilados (diesel)", "Distillate fuel oil"),
    ("Kerosene-Type Jet Fuel", "Querosene de aviação", "Jet fuel"),
    ("Propane/Propylene", "Propano/propileno", "Propane/propylene"),
    ("Total Stocks (Excluding SPR)", "Total de estoques (exclui SPR)", "Total stocks (excl. SPR)"),
]
_MONTHS = {m: i + 1 for i, m in enumerate(("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"))}
_CONTRACT = re.compile(r"\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)(?: |-20)(\d{2})\b")


# ------------------------------------------------------------------ pure helpers

def contract_month(name: str | None) -> str | None:
    """'Crude Oil Dec 26' → '2026-12', 'Corn Futures,Mar-2027' → '2027-03'; None when the name carries no month."""
    m = _CONTRACT.search(name or "")
    return f"20{m.group(2)}-{_MONTHS[m.group(1)]:02d}" if m else None


def parse_quote(r: dict) -> dict:
    pct = r.get("regularMarketChangePercent")
    return {"last": r.get("regularMarketPrice"), "chg": r.get("regularMarketChange"), "pct": pct / 100 if pct is not None else None,
            "prev": r.get("regularMarketPreviousClose"), "currency": r.get("currency"),
            "contract": contract_month(r.get("shortName")) or contract_month(r.get("longName")),
            "time": r.get("regularMarketTime")}  # quote time (GMM shows it as the tile's "as of")


def front(contracts: list[dict]) -> dict | None:
    """Nearest live contract that traded in the latest session, else the nearest live one."""
    if not contracts:
        return None
    session = max((c["date"] for c in contracts if c.get("date")), default=None)
    live = sorted((c for c in contracts if c.get("expiry") and (session is None or c["expiry"] > session)),
                  key=lambda c: (c["expiry"], c["symbol"]))
    traded = [c for c in live if c.get("date") == session and (c.get("volume") or 0) > 0 and c.get("settle") is not None]
    return (traded or [c for c in live if c.get("settle") is not None] or [None])[0]


def b3_row(spec: tuple, contracts: list[dict], bars: list[dict], today: date) -> dict | None:
    root, pt, en, unit, unit_en = spec
    c = front(contracts)
    if not c:
        return None
    hist = [(b["date"], b["settle"]) for b in bars if b.get("date") and b.get("settle") is not None and b["date"] <= c["date"]]
    prior = [s for d, s in hist if d < c["date"]]
    prev = prior[-1] if prior else None
    last = c["settle"]
    return {"symbol": c["symbol"], "root": root, "name": pt, "name_en": en, "unit": unit, "unit_en": unit_en, "currency": c.get("currency"),
            "contract": c["symbol"], "expiry": c.get("expiry"), "date": c.get("date"), "last": last, "prev": prev,
            "chg": last - prev if prev is not None else None, "pct": last / prev - 1 if prev else None,
            "volume": c.get("volume"), **worldmarkets.returns(hist, last, today), "spark": [s for _, s in hist[-60:]]}


def _num(s: str) -> float | None:
    try:
        return float(s.replace(",", ""))
    except (ValueError, AttributeError):
        return None


def _mdy(s: str) -> str | None:
    m = re.match(r"\s*(\d{1,2})/(\d{1,2})/(\d{2,4})\s*$", s or "")
    if not m:
        return None
    y = int(m.group(3))
    return date(y + 2000 if y < 100 else y, int(m.group(1)), int(m.group(2))).isoformat()


def parse_eia(text: str) -> dict:
    """WPSR table 4 CSV → week dates and the EIA_ROWS lines (now, previous week, year ago, changes)."""
    rows = list(csv.reader(io.StringIO(text)))
    if not rows or len(rows[0]) < 5:
        raise LookupError("EIA: tabela 4 do WPSR em formato inesperado / WPSR table 4 in an unexpected format")
    head = rows[0]
    week, prev_week, year_ago = _mdy(head[1]), _mdy(head[2]), _mdy(head[4])
    by = {r[0].strip(): r for r in rows[1:] if r}
    out = []
    for stub, pt, en in EIA_ROWS:
        r = by.get(stub)
        if not r:
            continue
        now, prev, ya = _num(r[1]), _num(r[2]), _num(r[4])
        out.append({"key": stub, "name": pt, "name_en": en, "now": now, "prev": prev, "year_ago": ya,
                    "chg": now - prev if now is not None and prev is not None else None,
                    "chg_pct": now / prev - 1 if now is not None and prev else None,
                    "yoy": now / ya - 1 if now is not None and ya else None})
    return {"week": week, "prev_week": prev_week, "year_ago": year_ago, "unit": "mi bbl", "rows": out}


# ------------------------------------------------------------------ loading

def quotes(symbols: list[str]) -> dict[str, dict]:
    """Batch brapi quotes (20 per call), cached QUOTE_TTL under this panel's own key."""
    key = "glco:quotes"
    hit = json.loads(store.kv_get(key) or "null")
    if hit and time.time() - hit["epoch"] < QUOTE_TTL and set(symbols) <= set(hit["q"]):
        return hit["q"]
    tok = {"token": config.BRAPI_TOKEN} if config.BRAPI_TOKEN else {}
    out: dict[str, dict] = {}
    for i in range(0, len(symbols), 20):
        batch = ",".join(symbols[i:i + 20])
        d = get_json(f"https://brapi.dev/api/quote/{urllib.parse.quote(batch, safe=',')}?{urllib.parse.urlencode(tok)}", "brapi")
        for r in d.get("results") or []:
            out[r.get("symbol")] = parse_quote(r)
    store.kv_set(key, json.dumps({"epoch": time.time(), "q": out}))
    return out


def yahoo_quote(x: dict) -> dict:
    """A yahoofut quote in the shape of parse_quote."""
    last, prev = x["last"], x.get("prev")
    return {"last": last, "chg": last - prev if prev is not None else None, "pct": last / prev - 1 if prev else None, "prev": prev,
            "currency": x.get("currency"), "contract": contract_month(x.get("name")), "time": x.get("epoch"), "date": x.get("date"),
            "open": x.get("open"), "high": x.get("high"), "low": x.get("low"), "volume": x.get("volume"), "oi": x.get("oi"),
            "source": yahoofut.LABEL}


def yahoo_quotes(symbols: list[str], today: date) -> dict[str, dict]:
    """Yahoo quotes of the symbols that traded in the last FRESH_DAYS, cached QUOTE_TTL."""
    if not symbols:
        return {}
    q, _, _ = cached("glco:yahoo:q:" + ",".join(sorted(symbols)), QUOTE_TTL, lambda: yahoofut.quotes(symbols))
    floor = (today - timedelta(days=FRESH_DAYS)).isoformat()
    return {s: yahoo_quote(x) for s, x in q.items() if (x.get("date") or "") >= floor}


def yahoo_history(symbols: list[str]) -> dict[str, list[tuple[str, float]]]:
    """Two years of closes of the continuous futures, for the returns and the sparkline (one call per 20 symbols)."""
    if not symbols:
        return {}
    h, _, _ = cached("glco:yahoo:h:" + ",".join(sorted(symbols)), HIST_TTL,
                     lambda: {s: x["bars"] for s, x in yahoofut.spark(symbols, "2y", "1d").items()})
    return {s: [tuple(b) for b in bars] for s, bars in h.items()}


def _b3(spec: tuple, today: date) -> dict | None:
    ts = brapi_futures.term_structure(spec[0])
    c = front(ts["contracts"])
    bars = brapi_futures.history(c["symbol"])["bars"] if c else []
    row = b3_row(spec, ts["contracts"], bars, today)
    return row and {**row, "stale": ts.get("stale")}


def eia() -> dict:
    data, ingested, stale = cached("glco:eia", EIA_TTL, lambda: parse_eia(get_bytes(EIA_URL, "EIA").decode("utf-8-sig", "replace")))
    return {**data, "source": "EIA (WPSR, tabela 4)", "url": EIA_PAGE, "ingested_at": ingested, "stale": stale}


def h_glco(q):
    today = date.today()
    errors: dict[str, str] = {}
    groups = []
    syms = [s for _, _, _, items in GROUPS for s, *_ in items]
    qs: dict[str, dict] = {}
    hist: dict[str, list] = {}
    b3: list = []
    if config.BRAPI_TOKEN:
        try:
            qs = {s: {**x, "source": "brapi"} for s, x in quotes(syms).items() if x.get("last") is not None}
        except SourceError as e:
            errors["brapi"] = str(e)
        with ThreadPoolExecutor(max_workers=4) as pool:
            hist = dict(zip(qs, pool.map(lambda s: _safe(worldmarkets.history, s), qs)))
            b3 = list(pool.map(lambda spec: _try(errors, f"B3 {spec[0]}", _b3, spec, today), B3_ROOTS))
    syms += [s for items in YAHOO_ONLY.values() for s, *_ in items]
    yq = _try(errors, "Yahoo", yahoo_quotes, [s for s in syms if s not in qs], today) or {}
    qs.update(yq)
    # Yahoo's closes also stand in when brapi quoted a symbol but gave no history
    hist = {**hist, **(_try(errors, "Yahoo", yahoo_history, [s for s in syms if s in qs and not hist.get(s)]) or {})}
    for gid, pt, en, items in GROUPS:
        rows = []
        for sym, lpt, len_, unit in [*items, *YAHOO_ONLY.get(gid, [])]:
            qq, h = qs.get(sym), hist.get(sym) or []
            if not qq:
                continue
            rows.append({"symbol": sym, "name": lpt, "name_en": len_, "unit": unit, **qq,
                         **worldmarkets.returns(h, qq.get("last"), today), "spark": [c for _, c in h[-60:]]})
        if rows:
            groups.append({"id": gid, "name": pt, "name_en": en, "rows": rows})
    b3_rows = [r for r in b3 if r]
    if b3_rows:
        groups.append({"id": "b3", "name": "B3 — agropecuária (ajuste, fim do dia)", "name_en": "B3 — agriculture (settlement, end of day)",
                       "rows": b3_rows, "b3": True})
    stocks = _try(errors, "EIA", eia)
    return {"groups": groups, "eia": stocks, "errors": errors, "limited": not groups, "keyless": not config.BRAPI_TOKEN,
            "fetched_at": now_iso(),
            "source": " · ".join([*(["brapi (CME/ICE com atraso; B3 ajuste EOD)"] if config.BRAPI_TOKEN else []),
                                  *([yahoofut.LABEL] if yq else []), "EIA"])}


def _safe(fn, *a):
    try:
        return fn(*a)
    except Exception:
        return []


def _try(errors: dict, name: str, fn, *a):
    try:
        return fn(*a)
    except (SourceError, LookupError, ValueError, KeyError) as e:
        errors[name] = str(e)
        return None


ROUTES_GET = [(r"^/api/glco$", h_glco)]
