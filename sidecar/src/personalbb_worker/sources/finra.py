"""FINRA consolidated short interest (free, no key) via the FINRA Query API.

  POST https://api.finra.org/data/group/otcMarket/name/consolidatedShortInterest
       {"compareFilters": [{"compareType": "EQUAL", "fieldName": "symbolCode", "fieldValue": "AAPL"}],
        "dateRangeFilters": [{"fieldName": "settlementDate", "startDate": ..., "endDate": ...}], "limit": n}
  -> [{settlementDate, symbolCode, issueName, marketClassCode, currentShortPositionQuantity,
       previousShortPositionQuantity, changePreviousNumber, changePercent,
       averageDailyVolumeQuantity, daysToCoverQuantity, revisionFlag, stockSplitFlag}, ...]

Checked live on 2026-10-28 (latest settlement 2026-10-15). Despite the group name the
dataset covers exchange-listed stocks too (one consolidated view of member firms' short
positions, FINRA Rule 4560). Twice a month (mid-month and month-end settlement dates),
published about 7 business days after settlement; GET requests ignore filters, hence POST.
Cached in sqlite (kv) for 12 h per symbol.
"""

import json
import time
from datetime import date, timedelta

from .. import store
from ..net import now_iso
from .httppost import post_json

SOURCE = "FINRA"
URL = "https://api.finra.org/data/group/otcMarket/name/consolidatedShortInterest"
TTL = 12 * 3600


def parse(rows: list) -> list[dict]:
    out = []
    for r in rows or []:
        if not isinstance(r, dict) or not r.get("settlementDate"):
            continue
        out.append({"date": r["settlementDate"][:10], "symbol": r.get("symbolCode"), "name": r.get("issueName"),
                    "market": r.get("marketClassCode"), "short_qty": r.get("currentShortPositionQuantity"),
                    "prev_qty": r.get("previousShortPositionQuantity"), "change_qty": r.get("changePreviousNumber"),
                    "change_pct": (r["changePercent"] / 100) if isinstance(r.get("changePercent"), (int, float)) else None,
                    "adv": r.get("averageDailyVolumeQuantity"), "days_to_cover": r.get("daysToCoverQuantity"),
                    "revised": bool(r.get("revisionFlag")), "split": bool(r.get("stockSplitFlag"))})
    out.sort(key=lambda x: x["date"])
    return out


def short_interest(symbol: str, years: int = 2, force: bool = False) -> dict:
    sym = symbol.upper()
    key = f"finra:si:{sym}:{years}"
    hit = json.loads(store.kv_get(key) or "null")
    if hit and not force and time.time() - hit["epoch"] < TTL:
        return {**hit["data"], "stale": False, "error": None}
    body = {"limit": 1000,
            "compareFilters": [{"compareType": "EQUAL", "fieldName": "symbolCode", "fieldValue": sym}],
            "dateRangeFilters": [{"fieldName": "settlementDate",
                                  "startDate": (date.today() - timedelta(days=365 * years + 20)).isoformat(),
                                  "endDate": date.today().isoformat()}]}
    try:
        rows = parse(post_json(URL, body, SOURCE))
    except Exception as e:  # noqa: BLE001 — serve the stale copy when there is one
        if hit:
            return {**hit["data"], "stale": True, "error": str(e)}
        raise
    data = {"symbol": sym, "rows": rows, "source": SOURCE, "ingested_at": now_iso()}
    store.kv_set(key, json.dumps({"epoch": time.time(), "data": data}))
    return {**data, "stale": False, "error": None}
