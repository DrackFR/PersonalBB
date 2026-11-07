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

import time
from datetime import datetime, timezone

from . import store
from .net import SourceError, now_iso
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
            raise LookupError(f"{rest}: não listado na Polymarket Perps")
        return Contract(venue="PM", symbol=i["symbol"], base=i["symbol"].split("-")[0], instrument=i)
    if rest and head == "HL":
        r = _hl_find(rest, "")
        if not r:
            raise LookupError(f"{rest}: não listado no DEX principal da Hyperliquid")
        return Contract(venue="HL", symbol=r["symbol"], base=r["symbol"], dex="", coin=r["coin"], market=r)
    if rest and head.lower() in hl.perp_dexs():
        r = _hl_find(rest, head.lower())
        if not r:
            raise LookupError(f"{rest}: não listado no DEX {head.lower()} da Hyperliquid")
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
    raise LookupError(f"{sym}: nenhum perpétuo com esse símbolo na Polymarket Perps nem na Hyperliquid")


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


def h_perps(q):
    venue = (q.get("venue") or "").upper() or None
    cat = (q.get("category") or "").lower() or None
    if venue not in (None, "PM", "HL"):
        raise ValueError("venue deve ser PM ou HL")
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
