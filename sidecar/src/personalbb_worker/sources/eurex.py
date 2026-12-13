"""Eurex government bond futures: daily settlement, open/high/low/last, volume and open interest per contract month.

The JSON each Eurex product page loads for its "Prices/Quotes" table (checked live 2026-12-12, no key):
  https://www.eurex.com/api/v1/overallstatistics/<productId>?filtertype=overview
  -> {"header": {"tradingDates": ["11-12-2026 12:00", …]}, "meta": {"productCode": "FGBL", "isin": …},
      "dataRows": [{"date": "20270308", "open", "high", "low", "last", "dSettle", "volume", "openInt", "contractType"}]}
The answer is the last trading day (end of day, not live). `date` is the contract's expiry day; open/high/low/last are 0
when the month did not trade.

Terms and politeness: eurex.com's robots.txt allows the site with "Crawl-delay: 30", so requests are at least 30 s apart
(net.MIN_INTERVAL); the website's terms allow a copy on the user's computer for personal, non-commercial use only (no
redistribution). One product per request, cached 6 h; `snapshot` returns what is cached at once and fills the other
products in a background thread, so a screen never waits for the whole set."""

import json
import threading
import time
from datetime import datetime

from .. import kvcache, net, store
from ..net import SourceError, now_iso

SOURCE = "Eurex"
LABEL = "Eurex (fim do dia, uso pessoal / end of day, personal use)"
API = "https://www.eurex.com/api/v1/overallstatistics/{pid}?filtertype=overview"
PAGE = "https://www.eurex.com/ex-en/markets/int/long-term-interest-rates"
TTL = 6 * 3600
GAP = 30.0
UA = {"User-Agent": "PersonalBB/1.0 (desktop research app)"}
# product code -> Eurex product id, in the order they are filled
PRODUCTS = {"FGBL": 34656, "FGBM": 34670, "FGBS": 34678, "FBTP": 34680, "FOAT": 34684, "FGBX": 42066, "FBTS": 42076}

net.MIN_INTERVAL.setdefault(SOURCE, GAP)

_lock = threading.Lock()
_thread: threading.Thread | None = None
errors: dict[str, str] = {}


def _num(x) -> float | None:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return round(v, 4)


def _day(text: str) -> str | None:
    """"11-12-2026 12:00" (day-month-year) -> "2026-12-11"."""
    try:
        return datetime.strptime(str(text)[:10], "%d-%m-%Y").date().isoformat()
    except ValueError:
        return None


def parse(payload, root: str) -> dict:
    """{root, date, isin, months: [{month, expiry, settle, open, high, low, last, volume, oi}]}, months oldest first."""
    if not isinstance(payload, dict) or (payload.get("meta") or {}).get("productCode") != root:
        raise SourceError(SOURCE, f"{root}: resposta inesperada / unexpected answer")
    days = (payload.get("header") or {}).get("tradingDates") or []
    day = _day(days[0]) if days else None
    months = []
    for r in payload.get("dataRows") or []:
        d, settle = str(r.get("date") or ""), _num(r.get("dSettle"))
        if len(d) != 8 or not d.isdigit() or r.get("contractType") != "M" or not settle:
            continue
        months.append({"month": f"{d[:4]}-{d[4:6]}", "expiry": f"{d[:4]}-{d[4:6]}-{d[6:]}", "settle": settle,
                       **{k: _num(r.get(k)) or None for k in ("open", "high", "low", "last")},
                       "volume": _num(r.get("volume")), "oi": _num(r.get("openInt"))})
    if not day or not months:
        raise SourceError(SOURCE, f"{root}: sem ajustes / no settlement prices")
    return {"root": root, "date": day, "isin": payload["meta"].get("isin"), "months": sorted(months, key=lambda m: m["month"])}


def merge(old: dict | None, new: dict) -> dict:
    """`new` with `prev`: the settlement of each month on the last earlier day seen (kept from the previous record)."""
    if old and old.get("date") and old["date"] < new["date"]:
        prev = {"date": old["date"], "settle": {m["month"]: m["settle"] for m in old.get("months") or []}}
    else:
        prev = (old or {}).get("prev")
    return {**new, "prev": prev}


def _key(root: str) -> str:
    return f"eurex:{root}"


def load(root: str) -> dict | None:
    hit = store.kv_get(_key(root))
    try:
        rec = json.loads(hit) if hit else None
    except ValueError:
        return None
    if not isinstance(rec, dict) or "epoch" not in rec:
        return None
    kvcache.touch(_key(root))
    return rec


def fetch(root: str) -> dict:
    """One product from Eurex (waits its 30-second slot), stored in kv."""
    payload = net.get_json(API.format(pid=PRODUCTS[root]), SOURCE, timeout=30, headers=UA)
    rec = {**merge(load(root), parse(payload, root)), "epoch": time.time(), "ingested_at": now_iso()}
    store.kv_set(_key(root), json.dumps(rec, ensure_ascii=False))
    kvcache.touch(_key(root))
    errors.pop(root, None)
    return rec


def _fill(roots: list[str]) -> None:
    for root in roots:
        try:
            fetch(root)
        except (SourceError, OSError, ValueError) as exc:
            errors[root] = str(exc)


def _start(roots: list[str]) -> None:
    global _thread
    with _lock:
        if _thread is not None and _thread.is_alive():
            return
        _thread = threading.Thread(target=_fill, args=(roots,), daemon=True, name="eurex-fill")
        _thread.start()


def snapshot(roots=tuple(PRODUCTS)) -> tuple[dict[str, dict], list[str]]:
    """({root: record} of what is cached, roots still to come). With nothing cached the first product is read now."""
    records = {r: rec for r in roots if (rec := load(r))}
    stale = [r for r in roots if r not in records or time.time() - records[r]["epoch"] >= TTL]
    if stale and not records:
        first, stale = stale[0], stale[1:]
        try:
            records[first] = fetch(first)
        except (SourceError, OSError, ValueError) as exc:
            errors[first] = str(exc)
    if stale:
        _start(stale)
    return records, [r for r in roots if r not in records]


def test() -> str:
    rec = fetch("FGBL")
    return f"Bund {rec['months'][0]['month']}: {rec['months'][0]['settle']} em {rec['date']}"
