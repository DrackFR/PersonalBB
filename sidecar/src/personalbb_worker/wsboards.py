"""Boards behind WEI, WSL and W (BF-3).

/api/wei/breadth    advancers and decliners (and the members' market value) of each WEI index: one TradingView scanner
                    call restricted to the index's symbol set, five minutes of cache per index. TAIEX is counted over
                    every common share listed on the TWSE (the index holds them all). S&P/TSX, whose set the scanner
                    does not carry, is counted over the holdings of iShares XIC (same constituents, capped weights),
                    priced in the same scanner call; an index with no member list is reported as unavailable.
/api/wsl/members    current members of an index as PersonalBB ids, largest first, for the sample worksheets of WSL.
/api/wsl/tiles      last price and day's change of up to 400 ids in one call: the thumbnails of WSL.
/api/w/sanctions    issuer names against the OFAC lists (exact match of the normalised name): W's Sanctions column.
"""

import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from . import geqs
from .kvcache import cached
from .net import SourceError, now_iso, post_json
from .sources import ishares_ca, ofac
from .sources import tradingview_scanner as tvs

TTL = 300
MEMB_TTL = 6 * 3600
TILE_TTL = 300
COVER = 0.8                 # share of the members that must be quoted for the count to be shown
EURO = ["germany", "france", "netherlands", "italy", "spain", "belgium", "finland", "ireland"]

# WEI's Yahoo symbol -> (scanner market, symbol set or None, name, limit). Sets checked live on 2026-11-25.
INDEXES: dict[str, tuple[str, str | None, str, int]] = {
    "^DJI": ("america", "SYML:DJ;DJI", "Dow Jones", 60),
    "^GSPC": ("america", "SYML:SP;SPX", "S&P 500", 700),
    "^NDX": ("america", "SYML:NASDAQ;NDX", "Nasdaq 100", 200),
    "^IXIC": ("america", "SYML:NASDAQ;IXIC", "Nasdaq Composite", 5000),
    "^RUT": ("america", "SYML:TVC;RUT", "Russell 2000", 2500),
    "^MXX": ("mexico", "SYML:BMV;ME", "S&P/BMV IPC", 80),
    "^BVSP": ("brazil", "SYML:BMFBOVESPA;IBOV", "Ibovespa", 200),
    "^IBX50": ("brazil", "SYML:BMFBOVESPA;IBXL", "IBrX 50", 100),
    "^MERV": ("argentina", "SYML:BCBA;IMV", "Merval", 60),
    "^STOXX50E": ("euro", "SYML:TVC;SX5E", "Euro Stoxx 50", 100),
    "^FTSE": ("uk", "SYML:TVC;UKX", "FTSE 100", 200),
    "^FCHI": ("france", "SYML:EURONEXT;PX1", "CAC 40", 80),
    "^GDAXI": ("germany", "SYML:XETR;DAX", "DAX", 80),
    "^IBEX": ("spain", "SYML:BME;IBC", "IBEX 35", 80),
    "FTSEMIB.MI": ("italy", "SYML:INDEX;FTSEMIB", "FTSE MIB", 80),
    "^OMX": ("sweden", "SYML:OMXSTO;OMXS30", "OMX Stockholm 30", 60),
    "^SSMI": ("switzerland", "SYML:SIX;SMI", "SMI", 60),
    "^AEX": ("netherlands", "SYML:EURONEXT;AEX", "AEX", 60),
    "^N225": ("japan", "SYML:TVC;NI225", "Nikkei 225", 400),
    "^HSI": ("hongkong", "SYML:HSI;HSI", "Hang Seng", 200),
    "000300.SS": ("china", "SYML:SSE;000300", "CSI 300", 500),
    "000001.SS": ("china", "SYML:SSE;000001", "Shanghai Composite", 4000),
    "^AXJO": ("australia", "SYML:ASX;XJO", "S&P/ASX 200", 400),
    "^KS11": ("korea", "SYML:KRX;KOSPI", "KOSPI", 1500),
    "^BSESN": ("india", "SYML:BSE;SENSEX", "Sensex", 60),
    "^NSEI": ("india", "SYML:NSE;NIFTY", "Nifty 50", 100),
    "^GSPTSE": ("canada", None, "S&P/TSX Composite", 300),
    "^TWII": ("taiwan", None, "TAIEX", 2000),
}
# Indices whose member list comes from an ETF's holdings (scanner tickers), not from a scanner symbol set.
HOLDINGS = {"^GSPTSE": ishares_ca.tsx_composite}
_TWSE = [{"left": "exchange", "operation": "equal", "right": "TWSE"}, {"left": "type", "operation": "equal", "right": "stock"},
         {"left": "subtype", "operation": "equal", "right": "common"}]


def _num(x) -> float | None:
    return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) else None


def _scan(sym: str, columns: list[str], sort: str | None = None, limit: int | None = None) -> list[dict]:
    market, sset, name, cap = INDEXES[sym]
    if sym in HOLDINGS:
        symbols, filters = {"tickers": HOLDINGS[sym]()}, []
    else:
        symbols, filters = ({"symbolset": [sset]}, []) if sset else (None, _TWSE)
    n = limit or cap
    if market == "euro":  # an index of several countries: the scanner's "global" path with our list of markets
        b = {**tvs.body(columns, [], sort, True, n, "global", True, symbols), "markets": EURO}
        _, rows = tvs.parse(post_json(tvs.API.format(market="global"), b, tvs.SOURCE, timeout=30, headers=tvs.HEADERS, idempotent=True), columns)
    else:
        _, rows = tvs.scan(market, columns, filters, sort=sort, desc=True, limit=n, symbols=symbols)
    if not rows:
        raise SourceError(tvs.SOURCE, f"nenhum membro devolvido para {name} (o conjunto do índice mudou?) / no member returned for {name} (did the index set change?)")
    return rows


# ------------------------------------------------------------------ breadth

def count(rows: list[dict]) -> dict:
    """Advancers, decliners and the members' value (a company listed in two classes counts its value once)."""
    chg = [c for r in rows if (c := _num(r.get("change"))) is not None]
    caps = {round(c) for r in rows if (c := _num(r.get("market_cap_basic"))) and c > 0}
    return {"adv": sum(1 for c in chg if c > 0), "dcl": sum(1 for c in chg if c < 0), "unch": sum(1 for c in chg if c == 0),
            "n": len(chg), "members": len(rows), "mcap_usd": float(sum(caps)) or None, "ok": bool(rows) and len(chg) >= COVER * len(rows)}


def breadth(sym: str) -> dict:
    data, at, stale = cached(f"wei:adv:{sym}", TTL, lambda: count(_scan(sym, ["change", "market_cap_basic"])))
    return {**data, "at": at, "stale": stale}


def breadths(syms: list[str]) -> tuple[dict[str, dict], dict[str, str]]:
    out: dict[str, dict] = {}
    errors: dict[str, str] = {}

    def one(s: str) -> None:
        try:
            b = breadth(s)
        except SourceError as e:
            errors[s] = str(e)
            return
        if b["ok"]:
            out[s] = b
        else:
            errors[s] = f"só {b['n']} de {b['members']} membros cotados / only {b['n']} of {b['members']} members quoted"

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(one, syms))
    return out, errors


def h_breadth(q):
    ids = [x for x in re.split(r"[,\s]+", (q.get("ids") or "").upper()) if x] or list(INDEXES)
    ids = list(dict.fromkeys(ids))[:40]
    rows, errors = breadths([s for s in ids if s in INDEXES])
    for s in ids:
        if s not in INDEXES:
            errors[s] = "sem lista de membros gratuita para este índice / no free member list for this index"
    return {"rows": rows, "errors": errors, "source": "TradingView (membros dos índices, atraso ~15 min; S&P/TSX pela carteira do iShares XIC)", "fetched_at": now_iso()}


def weights() -> dict[str, float]:
    """Members' market value (US$) by WEI index, for MMAP's region weights; indices without a member list are left out."""
    rows, _ = breadths(list(INDEXES))
    return {s: r["mcap_usd"] for s, r in rows.items() if r.get("mcap_usd")}


# ------------------------------------------------------------------ members, as ids

def to_id(row: dict, market: str) -> str | None:
    """PersonalBB id of a scanner row: 'PETR4', 'AAPL.US', 'SAP.DE.YF'."""
    tid = geqs.to_id(row.get("symbol") or "", None if market == "euro" else market, row.get("country"))
    if not tid:
        return None
    return tid if tid.endswith(".US") or "." not in tid else f"{tid}.YF"


def members(sym: str) -> dict:
    market = INDEXES[sym][0]

    def fetch():
        rows = _scan(sym, ["name", "description", "market_cap_basic", "country"], sort="market_cap_basic", limit=min(INDEXES[sym][3], 600))
        out, seen = [], set()
        for r in rows:
            tid = to_id(r, market)
            if tid and tid not in seen:
                seen.add(tid)
                out.append({"id": tid, "name": r.get("description") or r.get("name"), "mcap_usd": _num(r.get("market_cap_basic"))})
        return {"rows": out, "total": len(rows)}

    data, at, stale = cached(f"wei:memb:{sym}", MEMB_TTL, fetch)
    return {**data, "at": at, "stale": stale}


def h_members(q):
    sym = (q.get("index") or "").upper()
    if sym not in INDEXES:
        raise LookupError(f"sem lista de membros para {sym or '?'} / no member list for {sym or '?'}")
    n = max(1, min(int(q.get("n") or 60), 300))
    d = members(sym)
    return {"index": sym, "name": INDEXES[sym][2], "rows": d["rows"][:n], "total": d["total"], "as_of": d["at"], "stale": d["stale"],
            "source": "TradingView (membros do índice)"}


# ------------------------------------------------------------------ tiles: last and day's change of many ids

_SUFFIX = {v: k for k, v in geqs.EXCHANGE_SUFFIX.items()}
_SUFFIX.update({"PA": "EURONEXT", "AS": "EURONEXT", "BR": "EURONEXT", "LS": "EURONEXT", "KQ": "KRX"})
_FUT = {r: x for x, roots in {"NYMEX": "CL NG RB HO PL PA BZ", "COMEX": "GC SI HG", "CME_MINI": "ES NQ RTY", "CBOT_MINI": "YM", "CBOT": "ZC ZW ZS ZL ZM ZN ZF ZT ZB",
                              "ICEUS": "KC SB CC CT OJ", "CME": "LE HE GF NKD"}.items() for r in roots.split()}
_IDX = {"GSPC": ["SP:SPX"], "DJI": ["DJ:DJI"], "IXIC": ["NASDAQ:IXIC"], "NDX": ["NASDAQ:NDX"], "RUT": ["TVC:RUT"], "BVSP": ["BMFBOVESPA:IBOV"], "VIX": ["CBOE:VIX", "TVC:VIX"],
        "TNX": ["TVC:US10Y"], "FVX": ["TVC:US05Y"], "TYX": ["TVC:US30Y"], "FTSE": ["TVC:UKX"], "GDAXI": ["XETR:DAX"], "FCHI": ["EURONEXT:PX1"], "IBEX": ["BME:IBC"],
        "N225": ["TVC:NI225"], "HSI": ["HSI:HSI"], "AXJO": ["ASX:XJO"], "KS11": ["KRX:KOSPI"], "BSESN": ["BSE:SENSEX"], "SSMI": ["SIX:SMI"], "STOXX50E": ["TVC:SX5E"],
        "AEX": ["EURONEXT:AEX"], "GSPTSE": ["TSX:TSX"], "MXX": ["BMV:ME"], "MERV": ["BCBA:IMV"], "TWII": ["TWSE:TAIEX"], "OMX": ["OMXSTO:OMXS30"]}
_B3 = re.compile(r"^[A-Z][A-Z0-9]{3}\d{1,2}$")


def tv_symbols(sid: str) -> list[str]:
    """Scanner symbols that may be a PersonalBB id (a US share is asked on each exchange; one answers). [] = not mapped."""
    s = (sid or "").upper()
    if s.endswith(".US"):
        base = s[:-3].replace("-", ".")
        return [f"{x}:{base}" for x in ("NASDAQ", "NYSE", "AMEX", "CBOE")]
    if s.endswith(".CRYPTO"):
        return [f"CRYPTO:{s[:-7].replace('-', '')}"]
    if s == "IBOV.IDX":
        return _IDX["BVSP"]
    if s.endswith(".YF"):
        y = s[:-3]
        if y == "DX-Y.NYB":
            return ["TVC:DXY"]
        if y.startswith("IDX_"):
            return _IDX.get(y[4:], [])
        if y.endswith("_X"):
            p = y[:-2]
            return [f"FX_IDC:{p if len(p) == 6 else 'USD' + p}"]
        if y.endswith("_F"):
            return [f"{_FUT[y[:-2]]}:{y[:-2]}1!"] if y[:-2] in _FUT else []
        base, _, sfx = y.rpartition(".")
        exch = _SUFFIX.get(sfx)
        if not exch or not base or sfx == "MX":
            return []
        if exch == "HKEX":
            base = base.lstrip("0")
        return [f"{exch}:{base.replace('-', '_' if exch in ('OMXSTO', 'OMXCOP', 'OMXHEX') else '.')}"]
    return [f"BMFBOVESPA:{s}"] if _B3.match(s) else []


_tiles: dict[str, tuple[float, dict]] = {}
_tl = threading.Lock()


def tiles(ids: list[str]) -> dict[str, dict]:
    now = time.time()
    with _tl:
        out = {i: h[1] for i in ids if (h := _tiles.get(i)) and now - h[0] < TILE_TTL}
    ask = {i: syms for i in ids if i not in out and (syms := tv_symbols(i))}
    if ask:
        want = list(dict.fromkeys(s for syms in ask.values() for s in syms))
        cols = ["close", "change"]
        b = tvs.body(cols, [], None, True, len(want) + 10, "global", False, {"tickers": want})
        del b["markets"]  # the tickers decide: currencies, futures, crypto and indices answer too
        _, rows = tvs.parse(post_json(tvs.API.format(market="global"), b, tvs.SOURCE, timeout=30, headers=tvs.HEADERS, idempotent=True), cols)
        by = {r["symbol"]: r for r in rows}
        with _tl:
            if len(_tiles) > 4000:
                _tiles.clear()
            for i, syms in ask.items():
                r = next((by[s] for s in syms if s in by), None) or {}
                c = _num(r.get("change"))
                _tiles[i] = (now, {"last": _num(r.get("close")), "r1d": None if c is None else c / 100})
                out[i] = _tiles[i][1]
    return out


def h_tiles(q):
    ids = [x for x in dict.fromkeys(re.split(r"[,\s]+", (q.get("ids") or "").upper())) if x and len(x) <= 32][:400]
    return {"rows": tiles(ids), "source": "TradingView (atraso ~15 min)", "fetched_at": now_iso()}


# ------------------------------------------------------------------ sanctions

def h_sanctions(q):
    names = list(dict.fromkeys(n.strip()[:120] for n in (q.get("names") or "").split("|") if n.strip()))[:80]
    hits, info, known = ofac.match(names)
    return {"hits": hits, "lists": info, "entities": known, "source": "OFAC (SDN + Consolidated)", "url": ofac.URL, "fetched_at": now_iso(),
            "note": {"pt": "Coincidência exata do nome normalizado do emissor com uma entidade das listas da OFAC; confirme em sanctionssearch.ofac.treas.gov. Ausência não é prova: controladas e a regra dos 50% não estão nas listas.",
                     "en": "Exact match of the issuer's normalised name with an entity on the OFAC lists; confirm at sanctionssearch.ofac.treas.gov. No match is not proof: subsidiaries and the 50% rule are not on the lists."}}


ROUTES_GET: list = [
    (r"^/api/wei/breadth$", h_breadth),
    (r"^/api/wsl/members$", h_members),
    (r"^/api/wsl/tiles$", h_tiles),
    (r"^/api/w/sanctions$", h_sanctions),
]
ROUTES_POST: list = []
