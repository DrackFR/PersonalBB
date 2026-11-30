"""brapi v2 debenture terms. Secondary-market observations come from ANBIMA."""
import json

from .. import brapifirst, kvcache
from .brapi_pro import _get

SOURCE = "brapi Pro (debentures)"
FILTERS = ("symbols", "cnpjs", "search", "status", "index", "incentivized",
           "maturityFrom", "maturityTo", "sortBy", "sortOrder", "page", "limit")


def request(endpoint, q):
    keys = FILTERS if endpoint == "list" else ("symbols",)
    params = {k: q[k] for k in keys if q.get(k) not in (None, "")}
    def fetch():
        return {**_get(f"v2/debentures/{endpoint}", params, SOURCE), "source": SOURCE}

    def primary():
        key = f"brapi:debentures:{endpoint}:" + json.dumps(params, sort_keys=True)
        out, ingested, stale = kvcache.cached(key, 0 if q.get("refresh") == "1" else 6 * 3600, fetch)
        return {**out, "ingested_at": ingested, "stale": stale}

    return brapifirst.prefer(primary, None)


def terms(row):
    issued, outstanding = row.get("quantityIssued"), row.get("quantityOutstanding")
    nominal, vna = row.get("nominalValueAtIssue"), row.get("nominalValue")
    index, pct, rate = (row.get("index") or "").upper(), row.get("indexPercent"), row.get("interestRate")
    from ..debentures import indexer_label
    interest, agents = row.get("interest") or {}, row.get("agents") or {}
    every, unit = interest.get("every"), interest.get("unit")
    coupon = f"{every} {'meses' if unit == 'month' else 'dias'}" if every and unit else None

    return {
        "code": row["symbol"], "cnpj": row.get("issuerCnpj"), "issuer": row.get("issuerName"),
        "isin": row.get("isin"), "active": row.get("status") == "active",
        "series": row.get("series"), "issue_no": row.get("issueNumber"),
        "issue_date": row.get("issueDate"), "maturity": row.get("maturityDate"),
        "index": index, "pct_index": pct, "rate": rate, "indexer": indexer_label(index, pct, rate),
        "qty_market": outstanding, "qty_issued": issued, "vne": nominal,
        "outstanding": outstanding * vna if outstanding is not None and vna is not None else None,
        "issue_size": issued * nominal if issued is not None and nominal is not None else None,
        "vna": vna, "vna_date": row.get("nominalValueDate"), "guarantee": row.get("guarantee"),
        "exit_date": row.get("removedDate"), "exit_reason": row.get("removedReason"),
        "coupon_every": coupon, "amort": (row.get("amortization") or {}).get("method"),
        "trustee": agents.get("trustee"), "lead": agents.get("leadUnderwriter"),
        "cvm_reg": row.get("cvmRegistration"), "early_redemption": row.get("earlyRedemptionAllowed"),
        "incentivized": row.get("incentivized"),
    }
