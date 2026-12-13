"""ICE's public futures pages (www.ice.com product guide): month contracts of a product, delayed, and their closes.

Unofficial: the JSON the product pages themselves load, no key, checked live on 2026-11-25; the pages are for information
only (personal use, no redistribution) and the format may change. ICE labels the prices as delayed.

contract-data?productId=&hubId= -> [{marketId, marketStrip "Jan27", endDate, lastPrice, volume, lastTime
  "11/25/2026 06:14 PM GMT", change (percent vs the previous settlement)}]. Only contracts with activity are listed, and
  strips ("Q1 27", "Cal 28", "Summer27") come mixed with months: only plain months are kept. Open interest is not given.
data/historical?marketId=&historicalSpan=3 -> {"bars": [["Wed Nov 18 00:00:00 2026", 80.735], …]}: two years of daily
  settlements of one contract.
"""

import re
import urllib.parse
from datetime import datetime, timezone

from .. import net

SOURCE = "ICE"
LABEL = "ICE (página pública, com atraso, uso pessoal)"
BASE = "https://www.ice.com/marketdata/api/productguide/charting"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36")

net.MIN_INTERVAL.setdefault(SOURCE, 0.6)  # ~70 requests in a minute answered HTTP 429 (for more than an hour on history)

_MON = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_MONTHS = {m: i + 1 for i, m in enumerate(_MON)}
_STRIP = re.compile(r"^(" + "|".join(_MON) + r")(\d{2})$")
_VINTAGE = re.compile(r"^(" + "|".join(_MON) + r")(\d{2})(?: V\d{2})?$")  # environmental: "Jul28 V28"
_DAY = re.compile(r"^\w{3} (\w{3}) (\d{1,2}) [\d:]+ (\d{4})$")
_TIME = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{4}) (\d{1,2}):(\d{2}) (AM|PM) GMT$")


def _get(path: str, params: dict):
    return net.get_json(f"{BASE}/{path}?{urllib.parse.urlencode(params)}", SOURCE, timeout=20,
                        headers={"User-Agent": UA, "Accept": "application/json"})


def parse_time(s: str | None) -> datetime | None:
    m = _TIME.match((s or "").strip())  # by hand: strptime's %p / %b follow the PC's locale
    if not m:
        return None
    mo, d, y, h, mi = (int(m.group(i)) for i in range(1, 6))
    return datetime(y, mo, d, h % 12 + (12 if m.group(6) == "PM" else 0), mi, tzinfo=timezone.utc)


def parse_strip(payload) -> list[dict]:
    out = []
    for r in payload or []:
        m = _STRIP.match(r.get("marketStrip") or "")
        last, at = r.get("lastPrice"), parse_time(r.get("lastTime"))
        if not m or last is None:
            continue
        chg = r.get("change")
        prev = last / (1 + chg / 100) if isinstance(chg, (int, float)) and chg > -100 else None
        out.append({"market_id": r.get("marketId"), "month": f"20{m.group(2)}-{_MONTHS[m.group(1)]:02d}", "last": float(last),
                    "prev": prev, "volume": r.get("volume"), "epoch": int(at.timestamp()) if at else None,
                    "date": at.date().isoformat() if at else None})
    return sorted(out, key=lambda x: x["month"])


def parse_history(payload) -> list[tuple[str, float]]:
    bars = {}
    for raw, close in (payload or {}).get("bars") or []:
        m = _DAY.match(str(raw))
        if m and m.group(1) in _MONTHS and close is not None:
            bars[f"{m.group(3)}-{_MONTHS[m.group(1)]:02d}-{int(m.group(2)):02d}"] = float(close)
    return sorted(bars.items())


def parse_contracts(payload) -> list[dict]:
    """Every contract the page lists, in its order: months ("Jan27", vintages "Jul28 V28" -> month "2027-01" / "2028-07") and
    the other strips ("Next Day", "Q1 27", "Cal 28": month None), untraded ones too (last None). end: the contract's end date
    (UTC day). Some products list only the contracts that traded, so the first one is not always the front month."""
    out = []
    for r in payload or []:
        label = str(r.get("marketStrip") or "").strip()
        m = _VINTAGE.match(label)
        last, at, chg, end = r.get("lastPrice"), parse_time(r.get("lastTime")), r.get("change"), r.get("endDate")
        last = float(last) if isinstance(last, (int, float)) else None
        prev = last / (1 + chg / 100) if last is not None and isinstance(chg, (int, float)) and chg > -100 else None
        out.append({"market_id": r.get("marketId"), "strip": label, "month": f"20{m.group(2)}-{_MONTHS[m.group(1)]:02d}" if m else None,
                    "end": datetime.fromtimestamp(end / 1000, timezone.utc).date().isoformat() if isinstance(end, (int, float)) else None,
                    "last": last, "prev": prev, "volume": r.get("volume"), "date": at.date().isoformat() if at else None})
    return out


def strip(product: int, hub: int) -> list[dict]:
    return parse_strip(_get("contract-data", {"productId": product, "hubId": hub}))


def contracts(product: int, hub: int) -> list[dict]:
    return parse_contracts(_get("contract-data", {"productId": product, "hubId": hub}))


def history(market_id: int) -> list[tuple[str, float]]:
    return parse_history(_get("data/historical", {"marketId": market_id, "historicalSpan": 3}))
