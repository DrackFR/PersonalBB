"""FINRA OTC Transparency: weekly ATS and non-ATS (OTC) volume per US stock (free, no key), FINRA Query API.

  POST https://api.finra.org/data/group/otcMarket/name/weeklySummary
       {"compareFilters": [{"compareType": "EQUAL", "fieldName": "issueSymbolIdentifier", "fieldValue": "AAPL"}],
        "domainFilters": [{"fieldName": "summaryTypeCode", "values": ["ATS_W_SMBL", "ATS_W_SMBL_FIRM", "OTC_W_SMBL"]}],
        "dateRangeFilters": [{"fieldName": "weekStartDate", "startDate": ..., "endDate": ...}], "limit": 5000}
  -> [{weekStartDate, issueSymbolIdentifier, issueName, tierIdentifier, tierDescription, summaryTypeCode, MPID,
       marketParticipantName, totalWeeklyShareQuantity, totalWeeklyTradeCount, totalNotionalSum,
       lastUpdateDate, initialPublishedDate, ...}, ...]

summaryTypeCode: ATS_W_SMBL = all ATSs of the week, ATS_W_SMBL_FIRM = one row per ATS venue, OTC_W_SMBL = non-ATS
off-exchange total (wholesalers, internalisers; quantities may be fractional), OTC_W_SMBL_FIRM = per firm (not asked:
hundreds of rows a week). Checked live on 2026-12-02 (latest week 2026-11-09): NMS Tier 1 is published about two weeks
after the week, Tier 2 / OTC about four. Sorting needs partition keys, so rows are ordered here. Record limit 5000
(about 33 rows a week for AAPL with the filter above). One fetch of MAX_WEEKS + 4 weeks per symbol, cached in sqlite
(kv) for 12 h; shorter views are slices of it.
"""

import json
import time
from datetime import date, timedelta

from .. import config, store
from ..net import now_iso
from ..net import post_json

SOURCE = "FINRA OTC Transparency"
URL = "https://api.finra.org/data/group/otcMarket/name/weeklySummary"
TTL = 12 * 3600
MAX_WEEKS = 26
TYPES = ("ATS_W_SMBL", "ATS_W_SMBL_FIRM", "OTC_W_SMBL")


def _num(v) -> float | None:
    if v is None or isinstance(v, bool):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _int(v: float | None):
    return int(round(v)) if v is not None and abs(v - round(v)) < 1e-6 else v


def parse(rows: list) -> list[dict]:
    """Rows of the weeklySummary dataset -> one dict per week, newest first.

    {"week", "name", "tier", "ats", "otc", "ats_trades", "otc_trades", "venues": [{"mpid", "name", "shares", "trades"}]}
    ats/otc are None when FINRA has no row of that kind for the week (Tier 2 weeks arrive later than Tier 1)."""
    weeks: dict[str, dict] = {}
    for r in rows or []:
        if not isinstance(r, dict) or not r.get("weekStartDate"):
            continue
        kind = r.get("summaryTypeCode")
        if kind not in TYPES:
            continue
        wk = str(r["weekStartDate"])[:10]
        w = weeks.setdefault(wk, {"week": wk, "name": None, "tier": None, "ats": None, "otc": None,
                                  "ats_trades": None, "otc_trades": None, "_venues": {}})
        w["name"] = w["name"] or r.get("issueName")
        w["tier"] = w["tier"] or r.get("tierIdentifier")
        shares, trades = _num(r.get("totalWeeklyShareQuantity")), _num(r.get("totalWeeklyTradeCount"))
        if kind == "ATS_W_SMBL_FIRM":
            mpid = (r.get("MPID") or "").strip() or (r.get("marketParticipantName") or "?").strip()
            v = w["_venues"].setdefault(mpid, {"mpid": r.get("MPID"), "name": (r.get("marketParticipantName") or "").strip() or None,
                                               "shares": 0.0, "trades": 0.0})
            v["shares"] += shares or 0
            v["trades"] += trades or 0
            continue
        field, tfield = ("ats", "ats_trades") if kind == "ATS_W_SMBL" else ("otc", "otc_trades")
        if shares is not None:
            w[field] = (w[field] or 0) + shares
        if trades is not None:
            w[tfield] = (w[tfield] or 0) + trades
    out = []
    for wk in sorted(weeks, reverse=True):
        w = weeks[wk]
        venues = sorted(w.pop("_venues").values(), key=lambda v: (-v["shares"], v["mpid"] or ""))
        if w["ats"] is None and venues:  # no total row: the venues add up to it
            w["ats"] = sum(v["shares"] for v in venues)
            w["ats_trades"] = sum(v["trades"] for v in venues)
        for k in ("ats", "otc", "ats_trades", "otc_trades"):
            w[k] = _int(w[k])
        w["venues"] = [{**v, "shares": _int(v["shares"]), "trades": _int(v["trades"])} for v in venues]
        out.append(w)
    return out


def _fetch(sym: str) -> list[dict]:
    body = {"limit": 5000,
            "compareFilters": [{"compareType": "EQUAL", "fieldName": "issueSymbolIdentifier", "fieldValue": sym}],
            "domainFilters": [{"fieldName": "summaryTypeCode", "values": list(TYPES)}],
            "dateRangeFilters": [{"fieldName": "weekStartDate",
                                  "startDate": (date.today() - timedelta(weeks=MAX_WEEKS + 4)).isoformat(),
                                  "endDate": date.today().isoformat()}]}
    return parse(post_json(URL, body, SOURCE, idempotent=True))


def weekly(symbol: str, weeks: int = 8, force: bool = False) -> dict:
    """The newest `weeks` published weeks of ATS / non-ATS volume for one US symbol (AAPL, BRK.B)."""
    if config.MODE == "fixtures":
        raise LookupError("ATS: modo fixtures não tem dados da FINRA (fonte online) / ATS: fixtures mode has no FINRA data (online source)")
    sym = symbol.upper()
    weeks = max(1, min(int(weeks), MAX_WEEKS))
    key = f"finra:ats:{sym}"
    hit = json.loads(store.kv_get(key) or "null")
    if hit and not force and time.time() - hit["epoch"] < TTL:
        data, stale, error = hit["data"], False, None
    else:
        try:
            rows = _fetch(sym)
        except Exception as e:  # noqa: BLE001 — serve the stale copy when there is one
            if not hit:
                raise
            data, stale, error = hit["data"], True, str(e)
        else:
            data = {"symbol": sym, "name": next((w["name"] for w in rows if w.get("name")), None), "weeks": rows,
                    "source": SOURCE, "ingested_at": now_iso()}
            store.kv_set(key, json.dumps({"epoch": time.time(), "data": data}))
            stale, error = False, None
    return {**data, "weeks": data["weeks"][:weeks], "stale": stale, "error": error}
