"""BBT: the US Treasury bills panel (docs/bbt.md).

GET /api/bbt

* Bill curve: the Treasury's daily bill rates (bank discount and coupon equivalent) by tenor, now and one week, one month
  and one year before.
* Outstanding bills by CUSIP: Monthly Statement of the Public Debt (amount outstanding). Days to maturity counts from
  today; the yield and price of each CUSIP are interpolated on the latest bill curve by days to maturity (computed, not
  a traded price).
* Auctions: announced bill auctions and the results of the last 60 days (high and investment rate, bid-to-cover).

Sources: US Treasury (home.treasury.gov), Fiscal Data and TreasuryDirect (sources/treasury_auctions.py,
sources/rfr_feeds.py). Missing values stay null. Fixtures mode: synthetic, labelled FIXTURE.
"""
from __future__ import annotations

from datetime import date, timedelta

from . import config, fixtures
from .kvcache import cached
from .net import SourceError
from .sources import rfr_feeds, treasury_auctions as ta

SOURCE = "US Treasury"
AUCTION_DAYS = 60
BACK = (("1w", 7), ("1m", 30), ("1y", 365))


def curve_rows(data: dict, today: date) -> dict:
    """{"date", "tenors": [{weeks, discount, coupon_eq, chg_1w_bp, ...}], "compare": {label: date}}."""
    rows = data["rows"]
    days = sorted(rows)
    if not days:
        raise SourceError(SOURCE, "CSV de bills sem linhas / bills CSV without rows")
    last = days[-1]
    ref = {}
    for label, back in BACK:
        cut = (date.fromisoformat(last) - timedelta(days=back)).isoformat()
        ref[label] = next((d for d in reversed(days) if d <= cut), None)
    tenors = []
    for w in data["weeks"]:
        cell = rows[last].get(w) or rows[last].get(str(w)) or {}
        row = {"weeks": w, "discount": cell.get("discount"), "coupon_eq": cell.get("coupon_eq")}
        for label, _ in BACK:
            d = ref[label]
            old = (rows.get(d) or {}).get(w) or (rows.get(d) or {}).get(str(w)) or {} if d else {}
            a, b = row["coupon_eq"], old.get("coupon_eq")
            row[f"chg_{label}_bp"] = None if a is None or b is None else round((a - b) * 100, 1)
        tenors.append(row)
    return {"date": last, "tenors": tenors, "compare": ref}


def interpolate(tenors: list[dict], days: int, key: str) -> float | None:
    """Linear in days to maturity between the curve's tenors; flat beyond the ends."""
    pts = [(t["weeks"] * 7, t[key]) for t in tenors if t.get(key) is not None]
    if not pts:
        return None
    if days <= pts[0][0]:
        return pts[0][1]
    for (d0, v0), (d1, v1) in zip(pts, pts[1:]):
        if days <= d1:
            return v0 + (v1 - v0) * (days - d0) / (d1 - d0)
    return pts[-1][1]


def outstanding_bills(mspd: dict, curve: dict, today: date) -> list[dict]:
    out = []
    for s in mspd["securities"]:
        if not str(s["class"]).startswith("Bills"):
            continue
        days = (date.fromisoformat(s["maturity"]) - today).days
        if days <= 0:
            continue
        y = interpolate(curve["tenors"], days, "coupon_eq")
        d = interpolate(curve["tenors"], days, "discount")
        out.append({"cusip": s["cusip"], "maturity": s["maturity"], "days": days,
                    "outstanding_bn": None if s["outstanding"] is None else round(s["outstanding"] / 1000, 1),
                    "yield_interp": None if y is None else round(y, 3),
                    "price_interp": None if d is None else round(100 * (1 - d / 100 * days / 360), 4)})
    return out


def auctions(recent: list[dict], upcoming: list[dict], today: date) -> tuple[list[dict], list[dict]]:
    bill = ("Bill", "CMB")
    cut = (today - timedelta(days=AUCTION_DAYS)).isoformat()
    done = [{k: r.get(k) for k in ("auction_date", "cusip", "term", "type", "maturity_date", "high", "investment_rate",
                                    "btc", "offering")}
            for r in recent if r.get("type") in bill and r.get("has_results") and (r.get("auction_date") or "") >= cut]
    done.sort(key=lambda r: (r["auction_date"], r["term"] or ""), reverse=True)
    nxt = [{k: r.get(k) for k in ("auction_date", "cusip", "term", "type", "maturity_date", "offering", "announced")}
           for r in upcoming if r.get("type") in bill and (r.get("auction_date") or "") >= today.isoformat()]
    return done, nxt


def _fixture(today: date):
    days = [(today - timedelta(days=i)).isoformat() for i in range(400, 0, -1) if (today - timedelta(days=i)).weekday() < 5]
    weeks = [4, 8, 13, 26, 52]
    curve = {"weeks": weeks, "rows": {d: {w: {"discount": round(4.0 + w / 200 + i / 2000, 2),
                                               "coupon_eq": round(4.1 + w / 180 + i / 2000, 2)} for w in weeks}
                                      for i, d in enumerate(days)}}
    mspd = {"record_date": days[-1], "securities": [
        {"cusip": f"912797XX{i}", "class": "Bills Maturity Value", "maturity": (today + timedelta(days=20 * i + 7)).isoformat(),
         "outstanding": 80000.0 + 1000 * i, "rate": None} for i in range(12)]}
    recent = [{"auction_date": days[-3], "cusip": "912797XX1", "term": "13-Week", "type": "Bill",
               "maturity_date": (today + timedelta(days=90)).isoformat(), "high": 4.1, "investment_rate": 4.22,
               "btc": 2.8, "offering": 7.0e10, "has_results": True}]
    upcoming = [{"auction_date": (today + timedelta(days=2)).isoformat(), "cusip": None, "term": "4-Week", "type": "Bill",
                 "maturity_date": None, "offering": 9.0e10, "announced": True}]
    return curve, mspd, recent, upcoming


def _safe(fn):
    try:
        return fn(), None
    except (SourceError, LookupError, ValueError, KeyError) as e:
        return None, str(e)


def h_bbt(q):
    today = date.today()
    sources: dict = {}

    def meta(key, source, url, ingested, stale, error):
        sources[key] = {"source": source, "url": url, "ingested_at": ingested, "stale": stale, "error": error}

    if config.MODE == "fixtures":
        data, mspd, recent, upcoming = _fixture(today)
        curve = curve_rows(data, today)
        for key in ("curve", "mspd", "auctions"):
            meta(key, fixtures.SOURCE, None, None, False, None)
    else:
        def load_curve():
            rows, weeks = {}, set()
            for year in (today.year - 2, today.year - 1, today.year):
                got = rfr_feeds.ust_bills(year)
                rows.update(got["rows"])
                weeks.update(got["weeks"])
            return {"weeks": sorted(weeks), "rows": rows}

        res, err = _safe(lambda: cached("bbt:curve", 6 * 3600, load_curve))
        curve = curve_rows(res[0], today) if res else None
        meta("curve", SOURCE, rfr_feeds.UST_BILLS_PAGE, res[1] if res else None, res[2] if res else True, err)
        res, err = _safe(ta.maturities)
        mspd = res[0] if res else None
        meta("mspd", ta.SOURCE, ta.PAGE_MSPD, res[1] if res else None, res[2] if res else True, err)
        rec, err_a = _safe(lambda: ta.recent(AUCTION_DAYS))
        up, err_b = _safe(ta.upcoming)
        recent, upcoming = rec[0] if rec else [], up[0] if up else []
        meta("auctions", ta.SOURCE_TD, ta.PAGE_TD, rec[1] if rec else None, rec[2] if rec else True, err_a or err_b)
    if not curve and not mspd and not recent:
        raise SourceError(SOURCE, "; ".join(s["error"] for s in sources.values() if s.get("error")) or "sem dados / no data")
    bills = outstanding_bills(mspd, curve or {"tenors": []}, today) if mspd else []
    done, nxt = auctions(recent, upcoming, today)
    return {"as_of": today.isoformat(), "curve": curve, "bills": bills,
            "mspd_date": mspd.get("record_date") if mspd else None,
            "total_bn": round(sum(b["outstanding_bn"] or 0 for b in bills), 1) if bills else None,
            "results": done, "upcoming": nxt, "sources": sources, "fixture": config.MODE == "fixtures"}


ROUTES_GET = [(r"^/api/bbt$", h_bbt)]
