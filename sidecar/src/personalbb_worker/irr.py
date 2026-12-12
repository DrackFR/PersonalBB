"""IRR: a universe ranked by return over 1D / 1W / 1M / YTD / 1Y, with a sector filter.

Universes
  * the members of a WEI index (wsboards.INDEXES: ^BVSP, ^GSPC, ^NDX…) or a whole market (movers.WORLD: US, UK…):
    one TradingView scanner call, the source MOST and WEI already read. These are PRICE returns (no dividends).
    tr=1 adds the total return (dividends reinvested, TRA's computation) of the names listed.
  * an explicit list of tickers (a W list): total and price returns computed here from each security's history
    (totalreturn.record), so every column is comparable with TRA.
Fixtures mode ranks DEMO3 alone.

  GET /api/irr?universe=^BVSP&period=1M&sector=Finance&n=30&tr=1
  GET /api/irr?tickers=PETR4,VALE3,AAPL.US&period=YTD
"""

from __future__ import annotations

import statistics
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

from . import config, fixtures, movers, totalreturn, wsboards
from .net import SourceError, now_iso

PERIODS = ("1D", "1W", "1M", "YTD", "1Y")
# scanner column of each period, in percent
TV = {"1D": "change", "1W": "Perf.W", "1M": "Perf.1M", "YTD": "Perf.YTD", "1Y": "Perf.Y"}
TV_COLUMNS = ["name", "description", "close", "market_cap_basic", "currency", "sector", "country", *TV.values()]
TTL = 180
N_DEFAULT, N_MAX = 30, 100
TR_MAX = 20            # per side: each total return reads one security's history
LIST_MAX = 60
DEFAULT_UNIVERSE = "^BVSP"


# ------------------------------------------------------------------ pure

def period_returns(rec: dict) -> dict:
    """{period: {"tr", "pr"} or None} of one totalreturn record, measured back from its last close. 1D is the last
    two sessions; the other periods start at the last close on or before the date."""
    dates = rec["dates"]
    pr, tr = totalreturn.chain(rec["closes"], rec["divs"], rec.get("splits") or {})
    last = date.fromisoformat(dates[-1])
    starts = {"1W": (last - timedelta(days=7)).isoformat(), "1M": (last - timedelta(days=31)).isoformat(),
              "YTD": f"{last.year - 1}-12-31", "1Y": (last - timedelta(days=365)).isoformat()}
    out = {}
    for p in PERIODS:
        i = len(dates) - 2 if p == "1D" else totalreturn.base_index(dates, starts[p])
        out[p] = None if i is None or i < 0 else {"tr": tr[-1] / tr[i] - 1, "pr": pr[-1] / pr[i] - 1}
    return out


def scanner_rows(rows: list[dict], market: str) -> list[dict]:
    """TradingView rows as {ticker, name, sector, currency, last, r}; a listing with no PersonalBB id is left out."""
    out, seen = [], set()
    for x in rows:
        tid = wsboards.to_id(x, market)
        if not tid or tid in seen:
            continue
        seen.add(tid)
        r = {p: (x[c] / 100 if isinstance(x.get(c), (int, float)) else None) for p, c in TV.items()}
        out.append({"ticker": tid, "name": x.get("description") or x.get("name"), "sector": x.get("sector"),
                    "currency": x.get("currency"), "last": x.get("close"), "mcap": x.get("market_cap_basic"), "r": r})
    return out


def sector_table(rows: list[dict], period: str) -> list[dict]:
    """Each sector's number of names and median and mean return over the period, best median first."""
    groups: dict[str, list[float]] = {}
    for r in rows:
        v = r["r"].get(period)
        if v is not None:
            groups.setdefault(r.get("sector") or "—", []).append(v)
    out = [{"sector": s, "n": len(v), "median": statistics.median(v), "mean": statistics.fmean(v),
            "up": sum(x > 0 for x in v)} for s, v in groups.items()]
    return sorted(out, key=lambda x: -x["median"])


def rank(rows: list[dict], period: str, n: int, sector: str | None = None) -> dict:
    """Leaders (best first) and laggards (worst first) of the period; a name with no figure is counted, not ranked.
    The sector table is of the whole universe, whatever the filter."""
    sectors = sector_table(rows, period)
    want = (sector or "").casefold()  # a command tail arrives in capitals
    pool = [r for r in rows if not want or (r.get("sector") or "—").casefold() == want]
    have = sorted((r for r in pool if r["r"].get(period) is not None), key=lambda r: -r["r"][period])
    values = [r["r"][period] for r in have]
    return {"count": len(pool), "ranked": len(have), "missing": len(pool) - len(have), "sectors": sectors,
            "up": sum(v > 0 for v in values), "down": sum(v < 0 for v in values),
            "median": statistics.median(values) if values else None,
            "leaders": have[:n], "laggards": have[::-1][:n]}


# ------------------------------------------------------------------ data

def universes() -> list[dict]:
    out = [{"id": s, "name": v[2], "kind": "index"} for s, v in wsboards.INDEXES.items()]
    return out + [{"id": k, "name": v[1], "name_en": v[2], "kind": "market"} for k, v in movers.WORLD.items()]


def _scan_universe(uid: str) -> list[dict]:
    if uid in wsboards.INDEXES:
        return scanner_rows(wsboards._scan(uid, TV_COLUMNS), wsboards.INDEXES[uid][0])
    from .sources import tradingview_scanner as tvs
    path, _, _, mcap, traded = movers.WORLD[uid]
    filters = [{"left": "type", "operation": "in_range", "right": ["stock", "dr"]},
               {"left": "is_primary", "operation": "equal", "right": True},
               {"left": "market_cap_basic", "operation": "egreater", "right": mcap},
               {"left": "Value.Traded", "operation": "egreater", "right": traded}]
    if uid == "US":
        filters.append({"left": "exchange", "operation": "in_range", "right": movers.US_LISTINGS})
    _, rows = tvs.scan(path, TV_COLUMNS, filters, sort="market_cap_basic", desc=True, limit=3000)
    return scanner_rows(rows, path)


def scan_universe(uid: str) -> tuple[list[dict], str, bool]:
    """(rows, fetched at, stale), cached TTL seconds."""
    from .kvcache import cached
    data, at, stale = cached(f"irr:{uid}", TTL, lambda: {"rows": _scan_universe(uid)})
    return data["rows"], at, stale


def list_rows(tickers: list[str]) -> tuple[list[dict], list[dict]]:
    """(rows with both return kinds, errors) of an explicit list, read four at a time."""
    def one(t):
        try:
            rec = totalreturn.record(t)
            got = period_returns(rec)
            return {"ticker": t, "name": rec.get("name"), "sector": None, "currency": rec.get("currency"),
                    "last": rec["closes"][-1], "date": rec["dates"][-1],
                    "r": {p: (v["tr"] if v else None) for p, v in got.items()},
                    "pr": {p: (v["pr"] if v else None) for p, v in got.items()}}, None
        except Exception as e:  # noqa: BLE001 — one bad name must not empty the list
            return None, {"ticker": t, "error": str(e)}
    with ThreadPoolExecutor(max_workers=4) as pool:
        got = list(pool.map(one, tickers))
    return [r for r, _ in got if r], [e for _, e in got if e]


def add_total_returns(rows: list[dict], period: str) -> list[dict]:
    """rows[*]["tr"] = the period's total return (None when its history cannot be read)."""
    def one(r):
        try:
            got = period_returns(totalreturn.record(r["ticker"]))[period]
            return got and got["tr"]
        except Exception:  # noqa: BLE001
            return None
    with ThreadPoolExecutor(max_workers=4) as pool:
        return [{**r, "tr": tr} for r, tr in zip(rows, pool.map(one, rows))]


# ------------------------------------------------------------------ view

def view(universe: str | None = None, tickers: list[str] | None = None, period: str = "1D",
         sector: str | None = None, n: int = N_DEFAULT, tr: bool = False) -> dict:
    period = (period or "1D").upper()
    if period not in PERIODS:
        raise ValueError(f"period ∈ {', '.join(PERIODS)}")
    n = max(5, min(int(n or N_DEFAULT), N_MAX))
    errors: list = []
    notes: list[list[str]] = []
    at, stale = now_iso(), False
    if tickers:
        tickers = list(dict.fromkeys(t.strip().upper() for t in tickers if t.strip()))
        if len(tickers) > LIST_MAX:
            notes.append([f"Só os {LIST_MAX} primeiros dos {len(tickers)} ativos.", f"Only the first {LIST_MAX} of {len(tickers)} names."])
        rows, errors = list_rows(tickers[:LIST_MAX])
        if not rows:
            raise LookupError(errors[0]["error"] if errors else "lista vazia / empty list")
        uid, kind, basis, sector = "list", "list", "total", None
        source = "histórico de cada ativo (TRA) / each security's history (TRA)"
    elif config.MODE == "fixtures":
        rows, errors = list_rows([fixtures.TICKER])
        uid, kind, basis, source = "fixtures", "list", "total", fixtures.SOURCE
    else:
        uid = (universe or DEFAULT_UNIVERSE).strip().upper()
        if uid not in wsboards.INDEXES and uid not in movers.WORLD:
            raise ValueError(f"universo desconhecido: {uid} / unknown universe: {uid}")
        kind = "index" if uid in wsboards.INDEXES else "market"
        rows, at, stale = scan_universe(uid)
        if not rows:
            raise SourceError("TradingView", "nenhum ativo devolvido / no security returned")
        basis, source = "price", "TradingView (atraso ~15 min) / TradingView (~15 min delay)"
        notes.append(["Retorno de preço, sem dividendos (colunas do scanner).",
                      "Price return, no dividends (the scanner's columns)."])
    out = rank(rows, period, n, sector)
    if tr and basis == "price":
        k = min(n, TR_MAX)
        out["leaders"] = add_total_returns(out["leaders"][:k], period) + out["leaders"][k:]
        out["laggards"] = add_total_returns(out["laggards"][:k], period) + out["laggards"][k:]
        notes.append([f"Retorno total (dividendos reinvestidos) dos {k} primeiros de cada lado; o ranking continua por preço.",
                      f"Total return (dividends reinvested) for the first {k} on each side; the ranking stays by price."])
    name = next((u["name"] for u in universes() if u["id"] == uid), None)
    return {"universe": uid, "name": name, "kind": kind, "period": period, "basis": basis, "sector": sector, "n": n,
            "source": source, "as_of": at, "stale": stale, "errors": errors, "notes": notes, **out}


def h_irr(q):
    """IRR: return ranking. q: universe= WEI index (^BVSP…) or market (US, UK…); tickers= explicit list (W);
    period= 1D|1W|1M|YTD|1Y; sector=; n= (5–100); tr=1 adds total return to the listed names"""
    tickers = [t for t in (q.get("tickers") or "").replace(";", ",").split(",") if t.strip()]
    n = str(q.get("n") or N_DEFAULT)
    return view(q.get("universe"), tickers or None, q.get("period") or "1D", q.get("sector") or None,
                int(n) if n.isdigit() else N_DEFAULT, str(q.get("tr") or "") in ("1", "true"))


def h_universes(q):
    return {"universes": universes(), "periods": list(PERIODS)}


ROUTES_GET = [(r"^/api/irr$", h_irr), (r"^/api/irr/universes$", h_universes)]
