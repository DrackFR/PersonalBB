"""Perpetual futures as securities (<SYM>.PERP): Polymarket Perps and Hyperliquid (main DEX and the HIP-3 DEXes).

Ids:
  ANT.PERP              → the first venue that lists ANT: Polymarket Perps (ANT-USD), else a Hyperliquid DEX
  PM-ANT.PERP           → Polymarket only
  VNTL-ANTHROPIC.PERP   → Hyperliquid DEX "vntl", coin vntl:ANTHROPIC (any HIP-3 DEX name works as the prefix)
  HL-BTC.PERP           → Hyperliquid main DEX
Each contract is its own security: the same company on two venues is two prices (they are not merged or averaged).
Daily candles go to price_bar under the id (UTC days; today's is partial), so CHART, GP, TRA, CORR, BETA, HP, GARCH…
work unchanged. Pre-IPO contracts have no listed share behind them: the venue's oracle/index is its own reference
and the unit is the venue's (shown as such, never as a per-share price or a valuation).
"""

import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from . import store
from .net import SourceError, now_iso
from .sources import coingecko, yahoo
from .sources import hyperliquid as hl
from .sources import pmperps as pm

BARS_TTL = 120
HL_YEARS = 3
PRE_IPO_HL = {"ANTH", "ANTHROPIC", "OPENAI"}
PRE_IPO_NAMES = {"ANTH": "Anthropic", "ANTHROPIC": "Anthropic", "OPENAI": "OpenAI"}


class Contract(dict):
    """{"venue": "PM"|"HL", "symbol", "dex", "coin"|"instrument"} plus the id."""


def _hl_find(sym: str, dex: str | None) -> dict | None:
    rows, _, _ = hl.all_markets() if dex is None else (hl.markets(dex)["rows"], {}, {})
    hits = [r for r in rows if r["symbol"].upper() == sym and not r["delisted"]]
    hits.sort(key=lambda r: (r["dex"] != "", -(r.get("vol_usd") or 0)))  # main DEX first, then the most traded
    return hits[0] if hits else None


def resolve(sym: str) -> Contract:
    """'ANT' / 'PM-ANT' / 'VNTL-ANTHROPIC' / 'HL-BTC' → the contract; LookupError when no venue lists it."""
    s = sym.upper()
    head, _, rest = s.partition("-")
    if rest and head == "PM":
        i = pm.find(rest)
        if not i:
            raise LookupError(f"{rest}: não listado na Polymarket Perps / {rest}: not listed on Polymarket Perps")
        return Contract(venue="PM", symbol=i["symbol"], base=i["symbol"].split("-")[0], instrument=i)
    if rest and head == "HL":
        r = _hl_find(rest, "")
        if not r:
            raise LookupError(f"{rest}: não listado no DEX principal da Hyperliquid / {rest}: not listed on Hyperliquid's main DEX")
        return Contract(venue="HL", symbol=r["symbol"], base=r["symbol"], dex="", coin=r["coin"], market=r)
    if rest and head.lower() in hl.perp_dexs():
        r = _hl_find(rest, head.lower())
        if not r:
            raise LookupError(f"{rest}: não listado no DEX {head.lower()} da Hyperliquid / {rest}: not listed on Hyperliquid's {head.lower()} DEX")
        return Contract(venue="HL", symbol=r["symbol"], base=r["symbol"], dex=r["dex"], coin=r["coin"], market=r)
    i = None
    try:
        i = pm.find(s)
    except SourceError:
        pass
    if i:
        return Contract(venue="PM", symbol=i["symbol"], base=i["symbol"].split("-")[0], instrument=i)
    r = _hl_find(s.split("-")[0] if s.endswith("-USD") else s, None)
    if r:
        return Contract(venue="HL", symbol=r["symbol"], base=r["symbol"], dex=r["dex"], coin=r["coin"], market=r)
    raise LookupError(f"{sym}: nenhum perpétuo com esse símbolo na Polymarket Perps nem na Hyperliquid / {sym}: no perpetual with this symbol on Polymarket Perps or Hyperliquid")


def venue_label(c: Contract) -> str:
    return pm.SOURCE if c["venue"] == "PM" else f"Hyperliquid ({c['dex'] or 'principal'})"


def security(sec_id: str, sym: str) -> dict:
    c = resolve(sym)
    if c["venue"] == "PM":
        i = c["instrument"]
        cat = i.get("category")
        name = pm.NAMES.get(c["base"])
        return {"id": f"PERP:PM:{c['symbol']}", "ticker": sec_id, "name": f"{name or c['base']} · perpétuo" if name else f"{i['display']} perpétuo",
                "class": "PERP", "currency": "USD", "mic": "Polymarket", "market": "PERP", "days_per_year": 365,
                "source": pm.SOURCE, "venue": "Polymarket Perps", "category": cat, "category_label": list(pm.CATEGORY.get(cat, (cat, cat))),
                "contract": i["symbol"], "underlying": name, "max_leverage": i.get("max_leverage"),
                "funding_interval": i.get("funding_interval"), "collateral": i.get("quote"),
                "live_since": datetime.fromtimestamp(i["live_since"] / 1000, timezone.utc).date().isoformat() if i.get("live_since") else None,
                "unit": "pUSD por contrato" if cat == "pre_ipo" else None}
    under = pm.NAMES.get(c["symbol"]) or PRE_IPO_NAMES.get(c["symbol"]) if c["dex"] else None
    pre = bool(c["dex"]) and (c["symbol"] in PRE_IPO_HL or c["symbol"] in pm.NAMES)
    return {"id": f"PERP:HL:{c['coin']}", "ticker": sec_id, "name": f"{under} · perpétuo {c['coin']}" if under else f"{c['coin']} perpétuo",
            "class": "PERP", "currency": "USD", "underlying": under, "category": "pre_ipo" if pre else "crypto" if c["dex"] == "" else "hip3",
            "category_label": ["Pré-IPO", "Pre-IPO"] if pre else ["Cripto", "Crypto"] if c["dex"] == "" else [f"HIP-3 · {c['dex']}", f"HIP-3 · {c['dex']}"],
            "mic": "Hyperliquid", "market": "PERP", "days_per_year": 365, "source": venue_label(c), "venue": venue_label(c),
            "contract": c["coin"],
            "max_leverage": c["market"].get("max_leverage"), "funding_interval": "1h", "collateral": "USDC", "unit": None}


def refresh(sec_id: str, sym: str) -> list[str]:
    """Daily candles into price_bar; returns errors (empty when fine)."""
    key = f"perp:bars:{sec_id}"
    raw = store.kv_get(key)
    if raw and time.time() - float(raw) < BARS_TTL:
        return []
    try:
        c = resolve(sym)
        if c["venue"] == "PM":
            pm.refresh_daily(sec_id, c["instrument"])
        else:
            last = store.one("SELECT MAX(date) AS d FROM price_bar WHERE ticker=?", (sec_id,))["d"]
            start = int((datetime.fromisoformat(last).replace(tzinfo=timezone.utc).timestamp() - 3 * 86400) * 1000) if last \
                else int((time.time() - HL_YEARS * 365 * 86400) * 1000)
            rows = hl.ohlc(c["coin"], "1d", start)
            at, src = now_iso(), venue_label(c)
            conn = store.db()
            conn.executemany("INSERT OR REPLACE INTO price_bar VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                             [(sec_id, datetime.fromtimestamp(t / 1000, timezone.utc).date().isoformat(), o, h, lo, cl, v, None, None, src, at)
                              for t, o, h, lo, cl, v in rows])
            conn.commit()
    except (SourceError, hl.Busy, LookupError) as e:
        return [str(e)]
    store.kv_set(key, str(time.time()))
    return []


def live(sym: str) -> dict | None:
    """Mark / oracle / funding / open interest / 24 h volume of the contract now."""
    c = resolve(sym)
    if c["venue"] == "PM":
        tk, at = pm.tickers()
        x = tk.get(c["symbol"])
        if not x:
            return None
        chg = (x["mark"] / x["open24"] - 1) * 100 if x.get("mark") and x.get("open24") else None
        return {"venue": "Polymarket Perps", "contract": c["symbol"], "mark": x["mark"], "oracle": x["index"], "last": x["last"],
                "change24_pct": chg, "funding": x["funding"], "funding_interval": c["instrument"].get("funding_interval") or "1h",
                "next_funding": x["next_funding"], "oi": x["oi"], "oi_usd": x["oi"] * x["mark"] if x.get("oi") and x.get("mark") else None,
                "vol24_usd": x["vol_usd"], "longs": x["longs"], "shorts": x["shorts"], "max_leverage": c["instrument"].get("max_leverage"),
                "ingested_at": at, "time": x["time"]}
    m = hl.markets(c["dex"])
    x = next((r for r in m["rows"] if r["coin"] == c["coin"]), None)
    if not x:
        return None
    chg = (x["mark"] / x["prev"] - 1) * 100 if x.get("mark") and x.get("prev") else None
    return {"venue": venue_label(c), "contract": c["coin"], "mark": x["mark"], "oracle": x["oracle"], "last": x.get("mid"),
            "change24_pct": chg, "funding": x["funding_1h"], "funding_interval": "1h", "next_funding": None, "oi": x["oi"],
            "oi_usd": x["oi_usd"], "vol24_usd": x["vol_usd"], "longs": None, "shorts": None, "max_leverage": x.get("max_leverage"),
            "ingested_at": m["ingested_at"], "time": None, "stale": m.get("stale")}


def intraday(sym: str, interval: str, seconds: int) -> tuple[list[dict], str]:
    c = resolve(sym)
    start = int((time.time() - seconds) * 1000)
    rows = pm.klines(c["instrument"]["id"], interval, start) if c["venue"] == "PM" else hl.ohlc(c["coin"], interval, start)
    return ([{"time": t // 1000, "open": o, "high": h, "low": lo, "close": cl, "volume": v} for t, o, h, lo, cl, v in rows],
            venue_label(c))


def listing(venue: str | None = None, category: str | None = None) -> dict:
    """Every perp of both venues for the PERP monitor: one row per contract, with its own .PERP id."""
    rows, errors = [], {}
    if venue in (None, "PM"):
        try:
            tk, at = pm.tickers()
            for i in pm.instruments():
                x = tk.get(i["symbol"]) or {}
                # plain ids resolve to Polymarket first
                rows.append({"id": f"{i['symbol'].split('-')[0]}.PERP", "venue": "Polymarket", "dex": None, "symbol": i["display"],
                             "category": i["category"], "name": pm.NAMES.get(i["base"]), "mark": x.get("mark"), "oracle": x.get("index"),
                             "change24_pct": (x["mark"] / x["open24"] - 1) * 100 if x.get("mark") and x.get("open24") else None,
                             "vol24_usd": x.get("vol_usd"), "oi_usd": x["oi"] * x["mark"] if x.get("oi") and x.get("mark") else None,
                             "funding_1h": x.get("funding") if (i.get("funding_interval") or "1h") == "1h" else None,
                             "max_leverage": i.get("max_leverage"), "close_only": i.get("close_only"), "ingested_at": at})
        except SourceError as e:
            errors["Polymarket"] = str(e)
    # Hyperliquid has no category field: a HIP-3 contract counts as pre-IPO when its symbol is the base of a Polymarket
    # pre-IPO contract (ANT) or the company's own short name (ANTH, ANTHROPIC, OPENAI — companies without a listed share).
    try:
        pre_ipo = {i["base"] for i in pm.instruments() if i["category"] == "pre_ipo"} | PRE_IPO_HL
    except SourceError:
        pre_ipo = set(PRE_IPO_HL)
    if venue in (None, "HL"):
        try:
            hrows, herr, _ = hl.all_markets()
            errors.update({f"Hyperliquid {k}": v for k, v in herr.items()})
            for r in hrows:
                if r["delisted"]:
                    continue
                pre = (f"{r['dex'].upper()}-" if r["dex"] else "HL-")
                rows.append({"id": f"{pre}{r['symbol']}.PERP", "venue": "Hyperliquid", "dex": r["dex"] or "principal",
                             "symbol": r["coin"], "category": "crypto" if not r["dex"] else "pre_ipo" if r["symbol"] in pre_ipo else "hip3",
                             "name": pm.NAMES.get(r["symbol"]) or PRE_IPO_NAMES.get(r["symbol"]), "mark": r["mark"],
                             "oracle": r["oracle"], "change24_pct": (r["mark"] / r["prev"] - 1) * 100 if r.get("mark") and r.get("prev") else None,
                             "vol24_usd": r["vol_usd"], "oi_usd": r["oi_usd"], "funding_1h": r["funding_1h"],
                             "max_leverage": r.get("max_leverage"), "close_only": False, "ingested_at": None})
        except (SourceError, hl.Busy) as e:
            errors["Hyperliquid"] = str(e)
    if category:
        rows = [r for r in rows if r["category"] == category]
    rows.sort(key=lambda r: -(r["vol24_usd"] or 0))
    return {"rows": rows, "errors": errors, "categories": {k: list(v) for k, v in pm.CATEGORY.items()}}


# ------------------------------------------------------------------ PERP board (grouped monitor, user capture 2026-11-16)
# One row per contract in groups (token, commodities, indexes, equities, pre-IPO, rates, currencies, crypto, crypto
# indexes, other): price, 24 h net and %, 48 h %, a 48 h sparkline of 1 h candles, and a reference quote of the
# underlying where one exists in the same unit (Yahoo for futures / indices / US-listed shares / FX / yields, CoinGecko
# for coins, the HYPE/USDC spot pair for the HYPE perp). Candles and quotes are fetched a few per call, in display
# order, inside each source's budget: the rest arrive on the next poll ("pending").
BOARD_GROUPS = [
    ("token", "Hyperliquid (HYPE) — token", "Hyperliquid (HYPE) Token"), ("commodity", "Commodities", "Commodities"),
    ("index", "Índices", "Indexes"), ("equity", "Ações", "Equities"), ("pre_ipo", "Pré-IPO", "Pre-IPO"),
    ("rates", "Juros", "Rates"), ("fx", "Moedas", "Currencies"), ("crypto", "Cripto", "Cryptos"),
    ("crypto_index", "Índices cripto", "Crypto Indexes"), ("other", "Outros", "Other"),
]
SPARK_SPAN = 50 * 3600        # 1 h candles fetched per contract: the 48 h sparkline and the 2-day change
SPARK_HOURS = 48
SPARK_GAP = 6 * 3600          # a bar this much older than 48 h is not "the price 48 h ago"
SPARK_STALE_MAX = 3 * 3600    # cached candles this old are not drawn (a two-point line, a wrong 2-day change): refetched first
PM_KLINES_TTL = 600           # Polymarket 1 h candles for the board
REF_TTL = 90                  # seconds a Yahoo reference quote is reused
REF_RETRY = 3600              # a reference Yahoo failed on is retried after an hour
BOARD_FETCH_MAX = 18          # new candle / quote requests per board call
BOARD_WORKERS = 6
BOARD_CAP = {"equity": 30, "crypto": 12, "other": 15}  # rows per group on the "all" board (largest 24 h volume first)
# Symbol → (group, pt, en, reference ticker or None). A reference is set only when it quotes the same thing in the
# same unit as the perp (US-listed shares and ETFs, front-month futures, the index itself, the FX pair, the yield):
# shares listed in Seoul / Tokyo / Hong Kong / Shanghai quote in their own currency, and xyz's index perps (XYZ100,
# JP225, KR200) use their own scale, so they have none.
BOARD_CAT = {
    "BRENTOIL": ("commodity", "Petróleo Brent", "Brent", "BZ=F"), "CL": ("commodity", "Petróleo WTI", "WTI", "CL=F"),
    "WTIOIL": ("commodity", "Petróleo WTI", "WTI", "CL=F"), "NATGAS": ("commodity", "Gás natural", "NatGas", "NG=F"),
    "HO": ("commodity", "Diesel (heating oil)", "Heating Oil", "HO=F"), "GOLD": ("commodity", "Ouro", "Gold", "GC=F"),
    "SILVER": ("commodity", "Prata", "Silver", "SI=F"), "COPPER": ("commodity", "Cobre", "Copper", "HG=F"),
    "PLATINUM": ("commodity", "Platina", "Platinum", "PL=F"), "PALLADIUM": ("commodity", "Paládio", "Palladium", "PA=F"),
    "ALUMINIUM": ("commodity", "Alumínio", "Aluminium", "ALI=F"), "CORN": ("commodity", "Milho", "Corn", "ZC=F"),
    "SP500": ("index", "S&P 500", "S&P 500", "^GSPC"), "NAS100": ("index", "Nasdaq 100", "Nasdaq 100", "^NDX"),
    "XYZ100": ("index", "XYZ 100", "XYZ 100", None), "JP225": ("index", "Japão 225", "Japan 225", None),
    "KR200": ("index", "Coreia 200", "Korea 200", None), "NIFTY": ("index", "Índia Nifty 50", "India Nifty 50", None),
    "SPCX": ("equity", "SpaceX", "SpaceX", "SPCX"), "GOOG": ("equity", "Alphabet", "Alphabet", "GOOGL"),
    "SKHY": ("equity", "SK Hynix ADS", "SK Hynix ADS", None), "SKHX": ("equity", "SK Hynix ord. US$", "SK Hynix Ord USD", None),
    "SKHYNIX": ("equity", "SK Hynix", "SK Hynix", None), "SAMSUNG": ("equity", "Samsung Electronics", "Samsung Electronics", None),
    "SOXL": ("equity", "ETF semicondutores 3x (SOXL)", "Semis 3x ETF (SOXL)", "SOXL"),
    "KORU": ("equity", "ETF Coreia 3x (KORU)", "Korea 3x ETF (KORU)", "KORU"),
    "STRC": ("equity", "Strategy pref. (STRC)", "Strategy Pref (STRC)", "STRC"), "CIFR": ("equity", "Cipher Mining", "Cipher Mining", "CIFR"),
    "TER": ("equity", "Teradyne", "Teradyne", "TER"), "CIEN": ("equity", "Ciena", "Ciena", "CIEN"), "IONQ": ("equity", "IonQ", "IonQ", "IONQ"),
    "GPRO": ("equity", "GoPro", "GoPro", "GPRO"), "BMNR": ("equity", "BitMine", "BitMine", "BMNR"),
    "USAR": ("equity", "USA Rare Earth", "USA Rare Earth", "USAR"), "UMC": ("equity", "UMC (ADR)", "UMC (ADR)", "UMC"),
    "BB": ("equity", "BlackBerry", "BlackBerry", "BB"), "TWST": ("equity", "Twist Bioscience", "Twist Bioscience", "TWST"),
    "CAMBRICON": ("equity", "Cambricon (Xangai)", "Cambricon (Shanghai)", None),
    "GIGADEV": ("equity", "GigaDevice (Xangai)", "GigaDevice (Shanghai)", None),
    "RELIANCE": ("equity", "Reliance (Índia)", "Reliance (India)", None),
    "ZHIPU": ("equity", "Zhipu AI (Hong Kong)", "Zhipu AI (Hong Kong)", None),
    "MINIMAX": ("equity", "MiniMax (Hong Kong)", "MiniMax (Hong Kong)", None),
    "ANT": ("pre_ipo", "Anthropic", "Anthropic", None), "ANTH": ("pre_ipo", "Anthropic", "Anthropic", None),
    "ANTHROPIC": ("pre_ipo", "Anthropic", "Anthropic", None), "OAI": ("pre_ipo", "OpenAI", "OpenAI", None),
    "OPENAI": ("pre_ipo", "OpenAI", "OpenAI", None), "OURA": ("pre_ipo", "Oura", "Oura", None),
    "UNITREE": ("pre_ipo", "Unitree", "Unitree", None), "CXMT": ("pre_ipo", "CXMT", "CXMT", None),
    "SHEIN": ("pre_ipo", "Shein", "Shein", None), "JIO": ("pre_ipo", "Jio Platforms", "Jio Platforms", None),
    "2Y": ("rates", "EUA juro 2A", "US 2Y Yield", "2YY=F"), "10Y": ("rates", "EUA juro 10A", "US 10Y Yield", "^TNX"),
    "30Y": ("rates", "EUA juro 30A", "US 30Y Yield", "^TYX"),
    "EUR": ("fx", "EURUSD", "EURUSD", "EURUSD=X"), "GBP": ("fx", "GBPUSD", "GBPUSD", "GBPUSD=X"),
    "JPY": ("fx", "USDJPY", "USDJPY", "JPY=X"), "DXY": ("fx", "Índice do dólar (DXY)", "Dollar Index (DXY)", "DX-Y.NYB"),
    "TOTAL2": ("crypto_index", "Cripto total ex-BTC (TOTAL2)", "Crypto Total ex-BTC (TOTAL2)", None),
    "OTHERS": ("crypto_index", "Altcoins fora do top 10 (OTHERS)", "Altcoins ex Top 10 (OTHERS)", None),
    "BTCD": ("crypto_index", "Dominância do BTC", "BTC Dominance", None),
    "BVIV": ("crypto_index", "Volatilidade implícita do BTC (BVIV)", "BTC Implied Vol (BVIV)", None),
}
BOARD_ORDER = {  # fixed order inside a group (the rest by 24 h volume)
    "commodity": ["BRENTOIL", "CL", "WTIOIL", "NATGAS", "HO", "GOLD", "SILVER", "COPPER", "PLATINUM", "PALLADIUM", "ALUMINIUM", "CORN"],
    "index": ["SP500", "XYZ100", "NAS100", "JP225", "KR200", "NIFTY"], "rates": ["2Y", "10Y", "30Y"],
    "fx": ["EUR", "GBP", "JPY", "DXY"], "crypto": ["BTC", "ETH", "HYPE"], "crypto_index": ["BTCD", "TOTAL2", "OTHERS", "BVIV"],
}
PM_GROUP = {"crypto": "crypto", "equity": "equity", "index": "index", "commodity": "commodity", "pre_ipo": "pre_ipo"}
_KILO = re.compile(r"^[kK](PEPE|SHIB|BONK|FLOKI|LUNC|DOGS|NEIRO)$")  # 1000-unit contracts: no per-coin reference
_cat: dict = {}
_refs: dict = {}              # Yahoo ticker -> (epoch, quote); memory only
_ref_fail: dict = {}          # Yahoo ticker -> epoch of the last failure
_refs_lock = threading.Lock()


def board_catalogue() -> dict:
    """BOARD_CAT plus GMM's stock / ETF catalogue (US-listed names quote under their own ticker)."""
    if not _cat:
        from . import gmm
        cat = {s: ("equity", pt, en, s if cmd and cmd.endswith(" US CHART") else None) for s, (pt, en, cmd) in gmm.PERP_STOCKS.items()}
        for s in ("EWZ", "EWJ", "EWY", "EWT", "TLT"):
            pt, en, _ = gmm.PERP_INDEX[s]
            cat[s] = ("equity", pt, en, s)
        cat.update(BOARD_CAT)
        _cat.update(cat)
    return _cat


def board_group(symbol: str, dex: str | None, pm_category: str | None = None) -> str:
    """Board group of a contract: Hyperliquid's main DEX is crypto; HIP-3 and Polymarket by the catalogue, then
    Polymarket's own category; anything else is "other"."""
    if dex == "":
        return "crypto"
    hit = board_catalogue().get(symbol.upper())
    if hit:
        return hit[0]
    return PM_GROUP.get(pm_category or "", "other")


def board_name(symbol: str) -> list[str]:
    hit = board_catalogue().get(symbol.upper())
    return [hit[1], hit[2]] if hit else [symbol, symbol]


def spark_stats(bars: list | None, mark: float | None, now_ms: int) -> tuple[list[float] | None, float | None]:
    """(sparkline, price 48 h ago) from ascending [[open ms, close]] bars. The price 48 h ago is the close of the last
    1 h bar that ended at or before then (None when that bar is more than SPARK_GAP older); the sparkline starts there,
    runs through the later hourly closes and ends at the mark — so its own move is the 2D change. With fewer than two
    closes inside the window there is nothing to draw: the old price and the mark alone would be a straight line."""
    if not bars:
        return None, None
    target = now_ms - SPARK_HOURS * 3600_000
    before = [(t + 3600_000, c) for t, c in bars if t + 3600_000 <= target]
    px2d = before[-1][1] if before and target - before[-1][0] <= SPARK_GAP * 1000 else None
    inside = [c for t, c in bars if t + 3600_000 > target]
    if len(inside) < 2:
        return None, px2d
    return ([px2d] if px2d is not None else []) + inside + ([mark] if mark is not None else []), px2d


def _pm_bars(inst_id: int, fetch: bool) -> dict | None:
    """{"bars", "stale", "age" (seconds)} of a Polymarket contract, like hl.candles."""
    key = f"pmp:board:k1h:{inst_id}"
    raw = store.kv_get(key)
    hit = json.loads(raw) if raw else None
    if hit and time.time() - hit["epoch"] < PM_KLINES_TTL:
        return {"bars": hit["data"], "stale": False, "age": time.time() - hit["epoch"]}
    if fetch:
        try:
            rows = pm.klines(inst_id, "1h", int((time.time() - SPARK_SPAN) * 1000))
            data = [[t, c] for t, _o, _h, _l, c, _v in rows]
            store.kv_set(key, json.dumps({"epoch": time.time(), "data": data}))
            return {"bars": data, "stale": False, "age": 0}
        except (SourceError, ValueError):
            pass
    return {"bars": hit["data"], "stale": True, "age": time.time() - hit["epoch"]} if hit else None


def _age(iso: str | None) -> float:
    """Seconds since an ingested_at stamp (a very old one when it cannot be read)."""
    try:
        at = datetime.fromisoformat(iso or "")
    except ValueError:
        return 1e9
    return time.time() - (at if at.tzinfo else at.replace(tzinfo=timezone.utc)).timestamp()


_tried: dict = {}             # contract -> epoch of the last candle request that failed: the others go first


def _ref_state(ticker: str) -> tuple[dict | None, bool, bool]:
    """(last quote in memory, fresh, failed recently)."""
    now = time.time()
    with _refs_lock:
        hit, failed = _refs.get(ticker), _ref_fail.get(ticker)
    return (hit[1] if hit else None, bool(hit) and now - hit[0] < REF_TTL, bool(failed) and now - failed < REF_RETRY)


def _ref_fetch(ticker: str) -> dict | None:
    try:
        q = yahoo.live_quote(ticker, REF_TTL)
        if q.get("price") is not None:
            with _refs_lock:
                _refs[ticker] = (time.time(), q)
                _ref_fail.pop(ticker, None)
            return q
    except SourceError:
        pass
    with _refs_lock:
        _ref_fail[ticker] = time.time()
    return _ref_state(ticker)[0]


def _board_rows(venue: str | None) -> tuple[list[dict], dict]:
    rows, errors = [], {}
    if venue in (None, "HL"):
        try:
            sp = hl.spot_pair("HYPE", "USDC")
            if sp and sp.get("mark") is not None:
                rows.append({"id": None, "venue": "Hyperliquid", "dplr": "Hype", "ticker": "HYPE/USDC", "group": "token",
                             "name": ["HYPE/USDC à vista", "HYPE/USDC Spot Rate"], "mark": sp["mark"], "prev": sp["prev"],
                             "vol24_usd": None, "_hl": sp["coin"]})
        except (SourceError, hl.Busy) as e:
            errors["Hyperliquid spot"] = str(e)
        try:
            hrows, herr, _ = hl.all_markets()
            errors.update({f"Hyperliquid {k}": v for k, v in herr.items()})
            for r in hrows:
                if r["delisted"]:
                    continue
                g = board_group(r["symbol"], r["dex"])
                rows.append({"id": f"{(r['dex'].upper() + '-') if r['dex'] else 'HL-'}{r['symbol']}.PERP", "venue": "Hyperliquid",
                             "dplr": r["dex"] or "Hype", "ticker": r["symbol"], "group": g,
                             "name": [r["symbol"], r["symbol"]] if g == "crypto" else board_name(r["symbol"]),
                             "mark": r["mark"], "prev": r["prev"], "oracle": r["oracle"], "vol24_usd": r["vol_usd"],
                             "oi_usd": r["oi_usd"], "funding_1h": r["funding_1h"], "max_leverage": r.get("max_leverage"), "_hl": r["coin"]})
        except (SourceError, hl.Busy) as e:
            errors["Hyperliquid"] = str(e)
    if venue in (None, "PM"):
        try:
            tk, _ = pm.tickers()
            for i in pm.instruments():
                x = tk.get(i["symbol"]) or {}
                base = (i["base"] or i["symbol"].split("-")[0]).upper()
                g = board_group(base, None, i["category"])
                rows.append({"id": f"{i['symbol'].split('-')[0]}.PERP", "venue": "Polymarket", "dplr": "poly",
                             "ticker": (i["display"] or i["symbol"]).removesuffix("-USD"), "group": g,
                             "name": [base, base] if g == "crypto" else board_name(base), "mark": x.get("mark"),
                             "prev": x.get("open24"), "oracle": x.get("index"), "vol24_usd": x.get("vol_usd"),
                             "oi_usd": x["oi"] * x["mark"] if x.get("oi") and x.get("mark") else None,
                             "funding_1h": x.get("funding") if (i.get("funding_interval") or "1h") == "1h" else None,
                             "max_leverage": i.get("max_leverage"), "_pm": i["id"], "_base": base})
        except SourceError as e:
            errors["Polymarket"] = str(e)
    return rows, errors


def board(venue: str | None = None, group: str | None = None) -> dict:
    """The PERP board: {"groups": [{id, pt, en, rows, more}], "pending", "errors", "asof"}. `group` limits it to one
    group with every row; without it the large groups keep their BOARD_CAP most traded rows ("more" = how many left).
    Each row: id (security id, None for the spot pair), venue, dplr (deployer: Hype, a HIP-3 DEX, poly), ticker,
    group, name [pt, en], mark, prev (24 h ago), px2d (48 h ago), spark, ref {ticker, price, time, source} | None,
    plus oracle / vol24_usd / oi_usd / funding_1h / max_leverage for the tooltip."""
    rows, errors = _board_rows(venue)
    order = {g: i for i, (g, _, _) in enumerate(BOARD_GROUPS)}
    rows = [r for r in rows if not group or r["group"] == group]

    def rank(r):
        fixed = BOARD_ORDER.get(r["group"], [])
        sym = (r.get("_base") or r["ticker"]).upper()
        return (order[r["group"]], fixed.index(sym) if sym in fixed else len(fixed), -(r.get("vol24_usd") or 0))
    rows.sort(key=rank)
    shown, more, count = [], {}, {}
    for r in rows:
        cap = None if group else BOARD_CAP.get(r["group"])
        if cap is not None and count.get(r["group"], 0) >= cap:
            more[r["group"]] = more.get(r["group"], 0) + 1
            continue
        count[r["group"]] = count.get(r["group"], 0) + 1
        shown.append(r)

    # references: the spot pair for HYPE, CoinGecko for coins, Yahoo for the catalogue's tickers
    cat = board_catalogue()
    spot = next((r for r in shown if r["group"] == "token"), None)
    cg: dict = {}
    if any(r["group"] == "crypto" for r in shown):
        try:
            for c in coingecko.markets("usd", 100):
                cg.setdefault(c["symbol"], c)  # largest market cap first: a symbol collision keeps the bigger coin
        except SourceError as e:
            errors["CoinGecko"] = str(e)
    for r in shown:
        sym = (r.get("_base") or r["ticker"]).upper()
        r["ref"] = None
        if r["group"] == "crypto":
            if sym == "HYPE" and spot:
                r["ref"] = {"ticker": "HYPE/USDC", "price": spot["mark"], "time": now_iso(), "source": "Hyperliquid spot"}
            elif not _KILO.match(r.get("_base") or r["ticker"]) and sym in cg and cg[sym].get("price"):
                c = cg[sym]
                r["ref"] = {"ticker": f"{sym}-USD", "price": c["price"], "time": c.get("updated"), "source": "CoinGecko"}
        elif r["group"] != "token" and cat.get(sym) and cat[sym][3]:
            r["_ref"] = cat[sym][3]

    # candles and Yahoo quotes: what is cached first, then up to BOARD_FETCH_MAX new requests in display order
    now_ms = int(time.time() * 1000)

    def bars_of(r, fetch):
        """(bars | None, stale): cached candles too old to draw count as missing."""
        if r.get("_hl"):
            hit = hl.candles(r["_hl"], "1h", fetch=fetch, span=SPARK_SPAN)
            age = _age(hit["ingested_at"]) if hit and hit["stale"] else 0
        else:
            hit = _pm_bars(r["_pm"], fetch) if r.get("_pm") is not None else None
            age = hit["age"] if hit and hit["stale"] else 0
        if not hit or age > SPARK_STALE_MAX:
            return None, bool(hit)
        return hit["bars"], hit["stale"]

    def contract(r):
        return r.get("_hl") or f"pm:{r.get('_pm')}"

    def set_ref(r, q):
        r["ref"] = {"ticker": r["_ref"], "price": q["price"] if q else None, "time": q["time"] if q else None, "source": "Yahoo"}

    todo, again = [], []  # what has nothing to show, then the candles that only need refreshing
    for r in shown:
        b, stale = bars_of(r, False)
        r["spark"], r["px2d"] = spark_stats(b, r.get("mark"), now_ms)
        if r.get("_hl") or r.get("_pm") is not None:
            if b is None:
                todo.append(("bars", r))
            elif stale:
                again.append(("bars", r))
        if r.get("_ref"):
            q, fresh, failed = _ref_state(r["_ref"])
            set_ref(r, q)
            if not fresh and not failed:
                todo.append(("ref", r))
    # A contract whose candles were just refused (budget spent) waits behind the others, so it never holds up a whole call.
    todo.sort(key=lambda j: _tried.get(contract(j[1]), 0) if j[0] == "bars" else 0)
    again.sort(key=lambda j: _tried.get(contract(j[1]), 0))
    batch = (todo + again)[:BOARD_FETCH_MAX]

    def run(job):
        kind, r = job
        if kind == "bars":
            b, stale = bars_of(r, True)
            r["_missing"] = b is None  # budget spent or request failed: retried on the next poll
            if b is None or stale:
                _tried[contract(r)] = time.time()
            else:
                _tried.pop(contract(r), None)
            r["spark"], r["px2d"] = spark_stats(b, r.get("mark"), now_ms)
        else:
            set_ref(r, _ref_fetch(r["_ref"]))
    if batch:
        with ThreadPoolExecutor(max_workers=BOARD_WORKERS) as pool:
            list(pool.map(run, batch))
    # still missing: never fetched (beyond this call's share) or refused for budget; quotes that failed wait REF_RETRY
    pending = max(0, len(todo) - len(batch)) + sum(1 for k, r in batch if k == "bars" and r.get("_missing"))

    groups = []
    for g, pt, en in BOARD_GROUPS:
        gr = [{k: v for k, v in r.items() if not k.startswith("_")} for r in shown if r["group"] == g]
        if gr or more.get(g):
            groups.append({"id": g, "pt": pt, "en": en, "rows": gr, "more": more.get(g, 0)})
    return {"groups": groups, "pending": pending, "errors": errors, "asof": now_iso()}


def h_perps(q):
    venue = (q.get("venue") or "").upper() or None
    cat = (q.get("category") or "").lower() or None
    if venue not in (None, "PM", "HL"):
        raise ValueError("venue deve ser PM ou HL / venue must be PM or HL")
    if (q.get("view") or "") == "board":
        if cat and cat not in {g for g, _, _ in BOARD_GROUPS}:
            raise ValueError("category: " + ", ".join(g for g, _, _ in BOARD_GROUPS))
        out = board(venue, cat)
        out["sources"] = ["Hyperliquid (api.hyperliquid.xyz: DEX principal, HIP-3 e par à vista HYPE/USDC)",
                          "Polymarket Perps (api.perpetuals.polymarket.com)",
                          "Referências: Yahoo Finance (não oficial, uso pessoal) e CoinGecko"]
        return out
    out = listing(venue, cat)
    out["sources"] = ["Polymarket Perps (api.perpetuals.polymarket.com)", "Hyperliquid (api.hyperliquid.xyz, DEX principal e HIP-3)"]
    return out


def search(term: str) -> list[dict]:
    """Perps whose symbol starts with the term (for the security search box), from the cached lists only."""
    t = term.upper()
    out = []
    try:
        for i in pm.instruments():
            b = i["symbol"].split("-")[0]
            if b.startswith(t) or (pm.NAMES.get(b) or "").upper().startswith(t):
                out.append({"ticker": f"{b}.PERP", "name": f"{pm.NAMES.get(b) or i['display']} (perpétuo Polymarket{' · pré-IPO' if i['category'] == 'pre_ipo' else ''})"})
    except SourceError:
        pass
    return out[:6]


ROUTES_GET = [(r"^/api/perps$", h_perps)]
