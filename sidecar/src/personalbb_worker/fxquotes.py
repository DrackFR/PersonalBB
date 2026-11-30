"""ALLQ / FRD: every real source of a spot quote, with its own time (GET /api/fx/quotes/<pair>[?at=ISO instant]).

Rows: broker feeds (TradingView scanner), Swissquote's public bid/offer by spread profile, the Kraken order book, Yahoo's
last price, the official fixings (ECB, PTAX bulletins, NBP table C, Federal Reserve H.10, US Treasury reporting rate)
and the NDF trades of the last repository session. Nothing is modelled: a source without a bid and an ask shows only its
last or its single rate.

`composite` is the median bid and the median ask of the live feeds that quote the spot. A feed is left out of it, and
marked, when its spread is wider than 0.5%, or its mid is more than 0.35% away from the reference (Yahoo's last, else the
median of the feeds): for non-deliverable currencies many broker feeds are CFDs on the forward.

With ?at= nothing live is asked: the spot of that moment (Yahoo intraday, else the close) and the fixings of that day.
"""

import statistics
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone

from . import fx, fxrates
from .kvcache import cached
from .net import SourceError, now_iso
from .sources import fxfeeds, sdr_fx, yahoo

LIVE_TTL = 8            # seconds a live answer is shared between panels
LIVE_BUDGET, FIX_BUDGET = 7.0, 5.0  # seconds the panel waits for the live feeds and for the fixings
AWAY, WIDE = 0.0035, 0.005
_mem: dict[str, tuple[float, dict]] = {}
_lock = threading.Lock()


def gather(jobs: dict, budget: float) -> dict[str, tuple[list, str | None]]:
    """Run the sources side by side for at most `budget` seconds: one that is slower goes on in the background (its answer
    is cached for the next call) and is reported as still loading, so it never holds the others back."""
    pool = ThreadPoolExecutor(max_workers=len(jobs))
    t0 = time.time()
    fs = {name: pool.submit(fn) for name, fn in jobs.items()}
    out: dict[str, tuple[list, str | None]] = {}
    for name, f in fs.items():
        try:
            out[name] = (f.result(timeout=max(0.05, budget - (time.time() - t0))), None)
        except TimeoutError:
            out[name] = ([], "ainda carregando — tente de novo em instantes / still loading — try again in a moment")
        except (SourceError, LookupError, ValueError, KeyError) as e:
            out[name] = ([], str(e))
    pool.shutdown(wait=False)
    return out


def _iso(epoch: float | None) -> str | None:
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat(timespec="seconds") if epoch else None


def _flip(r: dict) -> dict:
    """A row quoted the other way round, in the pair's own order."""
    bid, ask = r.get("bid"), r.get("ask")
    return {**r, "bid": 1 / ask if ask else None, "ask": 1 / bid if bid else None, "last": 1 / r["last"] if r.get("last") else None}


def live_rows(b: str, q: str) -> tuple[list[dict], dict[str, str]]:
    """Rows of the live feeds for a market-order pair, and the errors by source."""
    pair, errors, rows = b + q, {}, []

    def tv():
        at = now_iso()
        return [{**r, "kind": "broker", "time": at, "time_kind": "query", "source": fxfeeds.TV} for r in fxfeeds.tradingview(pair)]

    def swq():
        ps = fxfeeds.swissquote(b, q)
        if not ps:
            return []
        top = ps[-1]
        base = {"kind": "broker", "source": fxfeeds.SWQ, "url": fxfeeds.SWQ_PAGE, "last": None, "time_kind": "quote"}
        out = [{**base, "code": "SWQ", "name": "Swissquote Bank", "bid": top["bid"], "ask": top["ask"], "time": _iso((top["ts"] or 0) / 1000), "children": len(ps) > 1}]
        return out + [{**base, "code": f"SWQ.{p['profile']}", "name": f"Swissquote {p['profile'].title()} ({p['platform']})", "parent": "SWQ", "bid": p["bid"], "ask": p["ask"],
                       "time": _iso((p["ts"] or 0) / 1000)} for p in (ps if len(ps) > 1 else [])]

    def kr():
        k = fxfeeds.kraken(pair)
        return [{"code": "KRAK", "name": "Kraken (order book)", "kind": "exchange", "bid": k["bid"], "ask": k["ask"], "last": k["last"], "time": now_iso(), "time_kind": "query",
                 "source": fxfeeds.KRAKEN, "url": "https://pro.kraken.com/app/trade/" + f"{b.lower()}-{q.lower()}", "bid_size": k["bid_size"], "ask_size": k["ask_size"]}] if k else []

    def yh():
        x = yahoo.live_quote(f"{pair}=X", 20)
        return [{"code": "YHOO", "name": "Yahoo Finance", "kind": "last", "bid": None, "ask": None, "last": x["price"], "time": x["time"], "time_kind": "quote", "source": yahoo.LABEL,
                 "url": f"https://finance.yahoo.com/quote/{pair}=X", "stale": x["stale"]}] if x.get("price") else []

    for name, (got, err) in gather({fxfeeds.TV: tv, fxfeeds.SWQ: swq, fxfeeds.KRAKEN: kr, "Yahoo Finance": yh}, LIVE_BUDGET).items():
        rows += got
        if err:
            errors[name] = err
    return rows, errors


def mark(rows: list[dict], ref: float | None) -> tuple[list[dict], dict | None]:
    """Flag the rows that are not a usable spot quote and build the composite of the others."""
    two = [r for r in rows if r.get("bid") and r.get("ask") and not r.get("parent") and r["kind"] in ("broker", "exchange")]
    mids = [(r["bid"] + r["ask"]) / 2 for r in two]
    ref = ref or (statistics.median(mids) if mids else None)
    out = []
    for r in rows:
        flag = None
        if ref and r["kind"] in ("broker", "exchange", "last"):
            mid = (r["bid"] + r["ask"]) / 2 if r.get("bid") and r.get("ask") else r.get("last")
            if mid and abs(mid / ref - 1) > AWAY:
                flag = "away"
            elif r.get("bid") and r.get("ask") and (r["ask"] - r["bid"]) / ref > WIDE:
                flag = "wide"
            elif r.get("bid") and r["bid"] == r.get("ask"):
                flag = "locked"
        out.append({**r, "flag": flag})
    good = [r for r in out if r["flag"] is None and r.get("bid") and r.get("ask") and not r.get("parent") and r["kind"] in ("broker", "exchange")]
    if not good:
        return out, None
    bid, ask = statistics.median(r["bid"] for r in good), statistics.median(r["ask"] for r in good)
    if ask <= bid:  # medians of two sides can touch on a one-pip market: the widest honest quote is the middle two
        bid, ask = min(bid, ask), max(bid, ask)
        if bid == ask:
            s = statistics.median((r["ask"] - r["bid"]) for r in good)
            bid, ask = bid - s / 2, ask + s / 2
    return out, {"bid": bid, "ask": ask, "n": len(good), "ref": ref}


def fixings(b: str, q: str, d: date) -> tuple[list[dict], dict[str, str]]:
    """Official rates of the pair on (or last before) a date."""
    rows, errors = [], {}

    def ecb():
        ccys = list(dict.fromkeys(["EUR", b, q]))
        if any(c not in fx.SOURCES["ECB"]["ccys"] for c in ccys):
            return []
        m = fx.matrix("ECB", ccys, d)
        x = m["matrix"][m["ccys"].index(b)][m["ccys"].index(q)]
        return [{"code": "ECB", "name": "ECB reference rate", "bid": None, "ask": None, "last": x, "time": m["date"], "time_kind": "date", "source": m["source_label"], "url": m["url"],
                 "note": m["fixing"]}] if x else []

    def ptax():
        if "BRL" not in (b, q):
            return []
        other = b if q == "BRL" else q
        if other not in fx.SOURCES["PTAX"]["ccys"]:
            return []
        m = fx.matrix("PTAX", ["BRL", other], d)
        row = next((r for r in m["fixings"] if r["ccy"] == other), None)
        out = []
        for x in (row or {}).get("bulletins") or []:
            if x.get("bid") and x.get("ask"):
                r = {"code": "PTAX", "name": f"BCB PTAX {({'OPEN': 'abertura', 'MID': 'intermediário', 'CLOSE': 'fechamento'}).get(x['type'], x['type'])} / {x['type'].title()}",
                     "bid": x["bid"], "ask": x["ask"], "last": None, "time": f"{row['date']}T{x['time']}:00-03:00", "time_kind": "quote", "source": m["source_label"], "url": m["url"],
                     "main": x["type"] == "CLOSE"}
                out.append(r if q == "BRL" else _flip(r))
        return out[::-1]

    def nbp():
        if "PLN" not in (b, q):
            return []
        other = b if q == "PLN" else q
        t = None
        for k in range(7):
            t, _, _ = cached(f"fxq:nbp:{(d - timedelta(days=k)).isoformat()}", 1800 if d >= date.today() else 300 * 86400, lambda k=k: fxfeeds.nbp(None if d >= date.today() and not k else d - timedelta(days=k)))
            if t:
                break
        x = (t or {}).get("rates", {}).get(other)
        if not x:
            return []
        r = {"code": "NBP", "name": f"NBP table C {t['no']}", "bid": x[0], "ask": x[1], "last": None, "time": t["date"], "time_kind": "date", "source": fxfeeds.NBP,
             "url": "https://nbp.pl/en/statistic-and-financial-reporting/rates/table-c/"}
        return [r if q == "PLN" else _flip(r)]

    def h10():
        vals = {}
        for c in (b, q):
            if c == "USD":
                vals[c] = (1.0, None)
                continue
            x, _, _ = cached(f"fxq:h10:{c}:{d.isoformat()}", 3 * 3600 if d >= date.today() - timedelta(days=8) else 300 * 86400, lambda c=c: fxfeeds.h10(c, d))
            if not x:
                return []
            vals[c] = (x["usd"], x["date"])
        days = [x[1] for x in vals.values() if x[1]]
        if len(set(days)) > 1:
            return []
        return [{"code": "H.10", "name": "Federal Reserve H.10 (noon buying rate)", "bid": None, "ask": None, "last": vals[b][0] / vals[q][0], "time": days[0], "time_kind": "date",
                 "source": "Federal Reserve H.10 (FRED)", "url": "https://www.federalreserve.gov/releases/h10/current/"}]

    def ust():
        t, _, _ = cached(f"fxq:ust:{d:%Y-%m}", 86400 if d >= date.today() - timedelta(days=40) else 300 * 86400, lambda: fxfeeds.treasury(d))
        vals = {"USD": {"rate": 1.0, "date": None}, **t}
        if b not in vals or q not in vals:
            return []
        days = [x["date"] for x in (vals[b], vals[q]) if x["date"]]
        return [{"code": "UST", "name": "US Treasury reporting rate (quarterly)", "bid": None, "ask": None, "last": vals[q]["rate"] / vals[b]["rate"], "time": min(days), "time_kind": "date",
                 "source": "US Treasury (Fiscal Data)", "url": "https://fiscaldata.treasury.gov/datasets/treasury-reporting-rates-exchange/"}]

    for name, (got, err) in gather({"ECB": ecb, "PTAX": ptax, "NBP": nbp, "H.10": h10, "UST": ust}, FIX_BUDGET).items():
        rows += [{**r, "kind": "fixing", "flag": None} for r in got]
        if err:
            errors[name] = err
    return rows, errors


def ndf_rows(b: str, q: str, d: date) -> list[dict]:
    """Last NDF trade per venue and expiry of the last repository session (not a live quote)."""
    if not {b, q} & fxrates.NDF_CCYS:
        return []
    try:
        got = sdr_fx.latest("FOREX", d, sessions=1, back=6)
    except SourceError:
        return []
    exps, flip = (got[0]["ndf"].get(b + q), False) if got else (None, False)
    if got and not exps:
        exps, flip = got[0]["ndf"].get(q + b), True
    out = []
    for en, v in sorted((exps or {}).items(), key=lambda x: -x[1]["n"])[:6]:
        for venue, at, x in v["last"][:4]:
            out.append({"code": f"SDR {venue}", "name": f"NDF {en} ({v['n']} trades)", "kind": "sdr", "bid": None, "ask": None, "last": 1 / x if flip else x, "time": at, "time_kind": "quote",
                        "source": sdr_fx.SOURCE, "url": sdr_fx.PAGE, "expiry": en, "n": v["n"], "flag": None})
    return out


def quotes(b: str, q: str) -> dict:
    """Live answer, shared for LIVE_TTL seconds."""
    key = b + q
    with _lock:
        hit = _mem.get(key)
    if hit and time.time() - hit[0] < LIVE_TTL:
        return hit[1]
    mb, mq = fxrates.market_pair(b, q)
    flip = (mb, mq) != (b, q)
    from . import brapifirst
    from .sources import brapi_mfx

    spot = brapifirst.prefer(lambda: brapi_mfx.fx_quote(b, q), lambda: {}, what=key) if "BRL" in (b, q) else {}
    rows, errors = live_rows(mb, mq)
    if flip:
        rows = [_flip(r) for r in rows]
    ref = next((r["last"] for r in rows if r["kind"] == "last" and r.get("last")), None)
    rows, comp = mark(rows, ref)
    if spot.get("source_used") == "brapi":
        bid, ask = spot["bid"], spot["ask"]
        rows.insert(0, {"code": "BRAPI", "name": "brapi", "kind": "exchange",
                        "bid": bid, "ask": ask, "last": spot["price"],
                        "time": _iso(spot["time"]), "time_kind": "quote", "source": "brapi"})
    elif "brapi_error" in spot:
        errors["brapi"] = spot["brapi_error"]
    fix, ferr = fixings(b, q, date.today())
    rows += fix + ndf_rows(b, q, date.today())
    out = {"pair": key, "live": True, "rows": rows, "composite": comp, "errors": {**errors, **ferr}, "fetched_at": now_iso(), "source_used": spot.get("source_used", "feeds"),
           **({"brapi_error": spot["brapi_error"]} if "brapi_error" in spot else {})}
    with _lock:
        _mem[key] = (time.time(), out)
        for k in [k for k, v in _mem.items() if time.time() - v[0] > 120]:
            del _mem[k]
    return out


def at_time(b: str, q: str, at: datetime) -> dict:
    """Quotes of a past moment: intraday spot (or the day's close) and the fixings of that day."""
    # Intraday lookups and official fixings use their original time-aware sources.
    d = at.astimezone(timezone.utc).date()
    rows, errors = [], {}
    note = None
    try:
        bars = fxrates.intraday(b, q, d)
        x = fxrates.spot_at(bars, at.timestamp())
        if x:
            t = max((t for t, _ in bars if t <= at.timestamp()), default=bars[0][0])
            rows.append({"code": "YHOO", "name": "Yahoo Finance (intraday)", "kind": "last", "bid": None, "ask": None, "last": x, "time": _iso(t), "time_kind": "quote",
                         "source": yahoo.LABEL, "flag": None, "url": f"https://finance.yahoo.com/quote/{''.join(fxrates.market_pair(b, q))}=X"})
    except (SourceError, LookupError, ValueError) as e:
        errors["Yahoo Finance"] = str(e)
    source = {"source_used": "historical feeds"}
    if not rows and "BRL" in (b, q) and d < date.today():
        from . import brapifirst
        from .sources import brapi_mfx

        # Only completed UTC days can supply a daily close to an intraday lookup.
        close = brapifirst.prefer(lambda: brapi_mfx.fx_close(b, q, d - timedelta(days=1)),
                                 lambda: {}, what=b + q)
        source = {k: close[k] for k in ("source_used", "brapi_error") if k in close}
        if close.get("price"):
            rows.append({"code": "BRAPI", "name": "brapi (fechamento anterior)", "kind": "last",
                         "last": close["price"], "bid": None, "ask": None, "time": close["date"],
                         "time_kind": "date", "source": "brapi", "flag": None})
    if not rows:
        try:
            bar = fxrates.close_at(fxrates.history(b, q, max(3, (date.today() - d).days // 365 + 2))["bars"], d.isoformat())
            if bar:
                rows.append({"code": "YHOO", "name": "Yahoo Finance (close)", "kind": "last", "bid": None, "ask": None, "last": bar[1], "time": bar[0], "time_kind": "date",
                             "source": yahoo.LABEL, "flag": None, "url": f"https://finance.yahoo.com/quote/{''.join(fxrates.market_pair(b, q))}=X"})
                note = "fechamento do dia: a fonte não tem mais o intradiário / day's close: the source no longer has the intraday bars"
        except (SourceError, LookupError) as e:
            errors.setdefault("Yahoo Finance", str(e))
    fix, ferr = fixings(b, q, d)
    return {"pair": b + q, "live": False, "at": at.isoformat(timespec="seconds"), "rows": rows + fix + [r for r in ndf_rows(b, q, d) if r["time"] <= at.astimezone(timezone.utc).isoformat()[:19]], "composite": None, "errors": {**errors, **ferr}, "note": note,
            "fetched_at": now_iso(), **source}


def h_quotes(q, pair):
    b, c = fxrates.check_pair(pair)
    if q.get("at"):
        at = datetime.fromisoformat(q["at"].replace("Z", "+00:00"))
        if at.tzinfo is None:
            at = at.replace(tzinfo=timezone.utc)
        if at < datetime.now(timezone.utc) - timedelta(minutes=3):
            return at_time(b, c, at)
    return quotes(b, c)


ROUTES = [(r"^/api/fx/quotes/([A-Za-z]{6})$", h_quotes)]
