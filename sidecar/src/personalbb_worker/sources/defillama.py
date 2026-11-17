"""DefiLlama (keyless public API): DeFi TVL, protocols, stablecoins, DEX volume, fees/revenue and yield pools.

Hosts (checked 2026-11): api.llama.fi (TVL, protocols, /overview/dexs|fees), stablecoins.llama.fi, yields.llama.fi.
bridges.llama.fi and /categories now answer 402 (Pro only), so bridges are not offered. coins.llama.fi is not needed.

Every fetch here returns the raw JSON; the parse_* functions reduce it to the small rows the DEFI screen shows (pure,
so the tests feed them fixtures). Big responses (/protocols ~10 MB, /protocol/<slug> up to ~30 MB, yields /pools
~11 MB) are requested gzipped and reduced before they are cached (defi.py), never stored raw.

TVL conventions follow DefiLlama's defaults: a protocol's TVL excludes staking of its own token, pool2, borrowed
amounts, vesting and treasury; the chain and total series (v2/historicalChainTvl) also exclude liquid staking and
double-counted TVL. Protocol TVLs are NOT additive across protocols (a liquid-staking token deposited in a lending
protocol is counted by both), so the protocol table is never summed into a total.
"""

import bisect
import json
import re
from datetime import date, datetime, timedelta, timezone
from urllib.parse import quote, urlencode

from ..net import SourceError, get_bytes

SOURCE = "DefiLlama"
API = "https://api.llama.fi"
STABLES = "https://stablecoins.llama.fi"
YIELDS = "https://yields.llama.fi"
GZIP = {"Accept-Encoding": "gzip"}

# Categories DefiLlama keeps out of its DeFi totals and default rankings (custodial balances, L1/L2 themselves).
NON_DEFI = {"CEX", "Chain"}
# Suffixes of the extra TVL buckets in chainTvls/currentChainTvls ("Ethereum-staking", "borrowed"…).
EXTRA_BUCKETS = ("staking", "pool2", "borrowed", "doublecounted", "liquidstaking", "dcAndLsOverlap", "vesting",
                 "treasury", "offers", "OwnTokens")


def _get(url: str, timeout: float = 60):
    try:
        return json.loads(get_bytes(url, SOURCE, timeout=timeout, headers=GZIP).decode("utf-8"))
    except ValueError as e:
        raise SourceError(SOURCE, f"resposta inválida ({e.__class__.__name__}) / invalid response ({e.__class__.__name__})") from None


def _num(x) -> float | None:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if v == v and v not in (float("inf"), float("-inf")) else None  # NaN / inf → None


# /protocols still keys chainTvls by DefiLlama's old internal chain names; v2/chains, the chain history and
# /protocol/<slug> use the display names. Old → display (checked against v2/chains, 2026-11).
CHAIN_ALIASES = {
    "Binance": "BSC", "Optimism": "OP Mainnet", "xDai": "Gnosis", "RSK": "Rootstock", "Ripple": "XRPL",
    "Thorchain": "THORChain", "Pulse": "PulseChain", "HydraDX": "Hydration", "Proton": "XPR Network", "EOS": "Vaulta",
    "Strato": "Strato Chain", "zkSync Era": "ZKsync Era", "Klaytn": "Kaia", "Op_Bnb": "opBNB", "Terra": "Terra Classic",
    "Elrond": "MultiversX", "Hyperliquid": "Hyperliquid L1", "Doge": "Dogecoin",
}


def chain_name(name: str) -> str:
    return CHAIN_ALIASES.get(name, name)


def day(ts) -> str:
    """Unix seconds (int or str) → 'YYYY-MM-DD' (UTC)."""
    return datetime.fromtimestamp(int(float(ts)), timezone.utc).strftime("%Y-%m-%d")


def is_extra_bucket(key: str) -> bool:
    k = key.split("-")[-1] if "-" in key else key
    return k in EXTRA_BUCKETS or key in EXTRA_BUCKETS


# ------------------------------------------------------------------ fetchers (network)

def fetch_total_history():
    return _get(f"{API}/v2/historicalChainTvl")


def fetch_chain_history(chain: str):
    return _get(f"{API}/v2/historicalChainTvl/{quote(chain)}")


def fetch_chains():
    return _get(f"{API}/v2/chains")


def fetch_protocols():
    return _get(f"{API}/protocols", timeout=120)


def fetch_protocol(slug: str):
    return _get(f"{API}/protocol/{slug}", timeout=180)


def fetch_stablecoins():
    return _get(f"{STABLES}/stablecoins?includePrices=true")


def fetch_stablecoin_chart(stablecoin_id: str | None = None):
    return _get(f"{STABLES}/stablecoincharts/all" + (f"?stablecoin={stablecoin_id}" if stablecoin_id else ""))


def fetch_overview(kind: str, chain: str | None = None, data_type: str | None = None):
    """kind 'dexs' or 'fees'; data_type 'dailyFees' (default) or 'dailyRevenue' for fees."""
    params = {"excludeTotalDataChart": "true", "excludeTotalDataChartBreakdown": "true"}
    if data_type:
        params["dataType"] = data_type
    path = f"/overview/{kind}" + (f"/{quote(chain)}" if chain else "")
    return _get(f"{API}{path}?{urlencode(params)}", timeout=90)


def fetch_pools():
    return _get(f"{YIELDS}/pools", timeout=120)


# ------------------------------------------------------------------ parsers (pure)

def parse_history(raw) -> list[list]:
    """[{date, tvl}] → [[YYYY-MM-DD, tvl]] sorted, one point per day (the last one of the day wins)."""
    out: dict[str, float] = {}
    for p in raw or []:
        v = _num(p.get("tvl") if "tvl" in p else p.get("totalLiquidityUSD"))
        if v is None or p.get("date") is None:
            continue
        out[day(p["date"])] = v
    return [[d, out[d]] for d in sorted(out)]


def changes(hist: list[list]) -> dict:
    """1d / 7d / 30d / 1y % change of the last point against the value on (or just before) that many days back."""
    if not hist:
        return {"tvl": None, "as_of": None, "chg_1d": None, "chg_7d": None, "chg_30d": None, "chg_1y": None}
    last_d, last_v = hist[-1]
    ld = date.fromisoformat(last_d)
    dates = [h[0] for h in hist]

    def back(n):
        target = (ld - timedelta(days=n)).isoformat()
        i = bisect.bisect_right(dates, target) - 1
        if i < 0:
            return None
        v = hist[i][1]
        return (last_v / v - 1) * 100 if v else None

    return {"tvl": last_v, "as_of": last_d, "chg_1d": back(1), "chg_7d": back(7), "chg_30d": back(30), "chg_1y": back(365)}


def parse_chains(raw) -> list[dict]:
    rows = []
    for c in raw or []:
        tvl = _num(c.get("tvl"))
        if not c.get("name") or not tvl or tvl <= 0:  # old names (Binance, Optimism) linger with TVL 0
            continue
        rows.append({"name": c["name"], "tvl": tvl, "token": c.get("tokenSymbol"), "gecko_id": c.get("gecko_id"),
                     "chain_id": c.get("chainId")})
    rows.sort(key=lambda r: -r["tvl"])
    total = sum(r["tvl"] for r in rows) or None
    for r in rows:
        r["share"] = r["tvl"] / total * 100 if total else None
    return rows


def _plain_chain_tvls(ct: dict | None) -> dict:
    """chainTvls without the extra buckets, zeros dropped: {'Ethereum': 1.2e9, …}."""
    out = {}
    for k, v in (ct or {}).items():
        if is_extra_bucket(k):
            continue
        x = _num(v if not isinstance(v, dict) else v.get("tvl"))
        if x:
            k = chain_name(k)
            out[k] = out.get(k, 0.0) + x
    return out


def parse_protocols(raw) -> list[dict]:
    """/protocols → compact rows (every listed protocol; TVL may be 0). chain_tvls only for TVL ≥ US$ 1 mi."""
    rows = []
    for p in raw or []:
        if not p.get("slug") or not p.get("name"):
            continue
        tvl = _num(p.get("tvl")) or 0.0
        mcap = _num(p.get("mcap"))
        row = {"slug": p["slug"], "name": p["name"], "symbol": (p.get("symbol") if p.get("symbol") not in ("-", "") else None),
               "category": p.get("category") or "—", "chains": [chain_name(c) for c in p.get("chains") or []], "tvl": tvl,
               "chg_1h": _num(p.get("change_1h")), "chg_1d": _num(p.get("change_1d")), "chg_7d": _num(p.get("change_7d")),
               "mcap": mcap if mcap else None, "mcap_tvl": (mcap / tvl) if mcap and tvl > 0 else None,
               "parent": p.get("parentProtocolSlug") or (p.get("parentProtocol") or "").replace("parent#", "") or None,
               "listed": day(p["listedAt"]) if p.get("listedAt") else None,
               "deprecated": bool(p.get("deprecated")) or bool(p.get("rugged")),
               "url": p.get("url")}
        if tvl >= 1e6:
            row["chain_tvls"] = _plain_chain_tvls(p.get("chainTvls"))
        rows.append(row)
    rows.sort(key=lambda r: -r["tvl"])
    return rows


def parse_protocol(raw: dict) -> dict:
    """/protocol/<slug> (child or parent) → header, TVL history, current TVL by chain, extra buckets, hacks, hallmarks."""
    cur = raw.get("currentChainTvls") or {}
    by_chain = sorted(([k, v] for k, v in _plain_chain_tvls(cur).items()), key=lambda x: -x[1])
    extras = {k: _num(v) for k, v in cur.items() if "-" not in k and k in EXTRA_BUCKETS and _num(v)}
    hist = parse_history(raw.get("tvl") or [])
    hacks = [{"date": day(h["date"]) if h.get("date") else None, "name": h.get("name"),
              "classification": h.get("classification"), "technique": h.get("technique"), "amount_musd": _num(h.get("amount")),
              "returned_musd": _num(h.get("returnedFunds"))} for h in (raw.get("hacks") or []) if isinstance(h, dict)]
    hallmarks = [[day(h[0]), str(h[1])] for h in (raw.get("hallmarks") or [])
                 if isinstance(h, (list, tuple)) and len(h) == 2 and isinstance(h[0], (int, float))]
    mcap = _num(raw.get("mcap"))
    head = changes(hist)
    return {
        "kind": "protocol", "slug": raw.get("slug") or None, "id": raw.get("id"), "name": raw.get("name"),
        "symbol": raw.get("symbol") if raw.get("symbol") not in ("-", "") else None,
        "category": raw.get("category") or ("Pai (vários produtos)" if raw.get("isParentProtocol") else None),
        "chains": raw.get("chains") or [k for k, _ in by_chain], "url": raw.get("url"),
        "description": (raw.get("description") or "")[:600] or None, "twitter": raw.get("twitter"),
        "parent": bool(raw.get("isParentProtocol")), "other_protocols": raw.get("otherProtocols") or [],
        "mcap": mcap if mcap else None, "mcap_tvl": (mcap / head["tvl"]) if mcap and head["tvl"] else None,
        "methodology": (raw.get("methodology") or "")[:400] or None,
        "history": hist, **head, "by_chain": by_chain, "extras": extras, "hacks": hacks, "hallmarks": hallmarks[-30:],
    }


def _peg_value(d: dict | None, peg: str) -> float | None:
    return _num((d or {}).get(peg)) if d else None


BRL_PEGS = {"peggedREAL", "peggedBRL"}


def parse_stablecoins(raw: dict) -> list[dict]:
    """/stablecoins?includePrices=true → one row per coin, supply converted to USD with the coin's price for non-USD
    pegs (circulating is in peg units). USD-pegged coins without a price count at 1.0."""
    rows = []
    for a in (raw or {}).get("peggedAssets") or []:
        peg = a.get("pegType") or "peggedUSD"
        units = _peg_value(a.get("circulating"), peg)
        if units is None:
            continue
        price = _num(a.get("price"))
        fx = price if price else (1.0 if peg == "peggedUSD" else None)
        usd = units * fx if fx is not None else None

        def chg(k):
            prev = _peg_value(a.get(k), peg)
            return (units / prev - 1) * 100 if prev else None

        chains = []
        for name, c in (a.get("chainCirculating") or {}).items():
            v = _peg_value((c or {}).get("current"), peg)
            if v:
                chains.append([name, v * fx if fx is not None else None])
        chains.sort(key=lambda x: -(x[1] or 0))
        dev = None
        if price and peg == "peggedUSD":
            dev = (price - 1) * 100
        rows.append({"id": str(a.get("id")), "symbol": a.get("symbol"), "name": a.get("name"), "peg": peg.replace("pegged", ""),
                     "mechanism": (a.get("pegMechanism") or "").replace("crytpo", "crypto") or None,
                     "price": price, "peg_dev_pct": dev, "supply_units": units, "supply_usd": usd,
                     "chg_1d": chg("circulatingPrevDay"), "chg_7d": chg("circulatingPrevWeek"), "chg_30d": chg("circulatingPrevMonth"),
                     "n_chains": len(chains), "top_chains": chains[:5], "brl": peg in BRL_PEGS, "gecko_id": a.get("gecko_id")})
    rows.sort(key=lambda r: -(r["supply_usd"] or 0))
    return rows


def peg_summary(rows: list[dict]) -> list[dict]:
    agg: dict[str, dict] = {}
    for r in rows:
        g = agg.setdefault(r["peg"], {"peg": r["peg"], "supply_usd": 0.0, "n": 0})
        g["supply_usd"] += r["supply_usd"] or 0
        g["n"] += 1
    total = sum(g["supply_usd"] for g in agg.values()) or None
    out = sorted(agg.values(), key=lambda g: -g["supply_usd"])
    for g in out:
        g["share"] = g["supply_usd"] / total * 100 if total else None
    return out


def parse_stable_chart(raw) -> list[list]:
    """/stablecoincharts/all → [[date, total_usd, usd_pegged_usd]] (sum over peg types of totalCirculatingUSD)."""
    out = []
    for p in raw or []:
        tc = p.get("totalCirculatingUSD") or {}
        vals = [_num(v) for v in tc.values()]
        tot = sum(v for v in vals if v)
        if not p.get("date") or not tot:
            continue
        out.append([day(p["date"]), tot, _num(tc.get("peggedUSD"))])
    out.sort(key=lambda x: x[0])
    return out


def parse_overview(raw: dict) -> dict:
    """/overview/dexs|fees → totals and one row per protocol (24h, 7d, 30d, changes). Rows without 24h data dropped."""
    raw = raw or {}
    rows = []
    for p in raw.get("protocols") or []:
        v24 = _num(p.get("total24h"))
        v30 = _num(p.get("total30d"))
        if not v24 and not v30:
            continue
        rows.append({"name": p.get("displayName") or p.get("name"), "slug": p.get("slug"), "category": p.get("category"),
                     "chains": list(p.get("chains") or []), "v24h": v24, "v7d": _num(p.get("total7d")), "v30d": v30,
                     "v1y": _num(p.get("total1y")), "chg_1d": _num(p.get("change_1d")), "chg_7d": _num(p.get("change_7d")),
                     "chg_1m": _num(p.get("change_1m")), "chg_7dover7d": _num(p.get("change_7dover7d")),
                     "parent": (p.get("parentProtocol") or "").replace("parent#", "") or None})
    rows.sort(key=lambda r: -(r["v24h"] or 0))
    return {"total24h": _num(raw.get("total24h")), "total7d": _num(raw.get("total7d")), "total30d": _num(raw.get("total30d")),
            "total1y": _num(raw.get("total1y")), "chg_1d": _num(raw.get("change_1d")), "chg_7d": _num(raw.get("change_7d")),
            "chg_1m": _num(raw.get("change_1m")), "chg_7dover7d": _num(raw.get("change_7dover7d")),
            "chg_30dover30d": _num(raw.get("change_30dover30d")), "chains": list(raw.get("allChains") or []), "rows": rows}


POOL_TVL_FLOOR = 250_000  # pools below this are dropped before caching (thin pools carry the noisiest APYs)


def parse_pools(raw: dict, floor: float = POOL_TVL_FLOOR) -> list[dict]:
    rows = []
    for p in (raw or {}).get("data") or []:
        tvl = _num(p.get("tvlUsd"))
        if tvl is None or tvl < floor:
            continue
        pred = p.get("predictions") or {}
        rows.append({"pool": p.get("pool"), "project": p.get("project"), "symbol": p.get("symbol"), "chain": p.get("chain"),
                     "tvl": tvl, "apy": _num(p.get("apy")), "apy_base": _num(p.get("apyBase")), "apy_reward": _num(p.get("apyReward")),
                     "chg_1d": _num(p.get("apyPct1D")), "chg_7d": _num(p.get("apyPct7D")), "chg_30d": _num(p.get("apyPct30D")),
                     "mean_30d": _num(p.get("apyMean30d")), "stable": bool(p.get("stablecoin")), "il_risk": p.get("ilRisk") == "yes",
                     "exposure": p.get("exposure"), "outlier": bool(p.get("outlier")), "meta": p.get("poolMeta"),
                     "prediction": pred.get("predictedClass"), "pred_prob": _num(pred.get("predictedProbability"))})
    rows.sort(key=lambda r: -r["tvl"])
    return rows


def norm(s: str) -> str:
    """Comparison key for names typed on the command line: 'OP MAINNET', 'op_mainnet', 'Op-Mainnet' → 'opmainnet'."""
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())
