"""Read-only screens for bank peers, New York Fed markets and FINRA TRACE."""

from .sources import finra_trace, ifdata, nyfed


def h_banks(q):
    return ifdata.board((q.get("ticker") or "").upper(), q.get("period") or "")


def h_fedm(q):
    return nyfed.markets((q.get("group") or "rates").lower())


def h_trace(q):
    group = (q.get("group") or "monthly").lower()
    return finra_trace.monthly(q.get("month") or "") if group == "monthly" else finra_trace.aggregate(group)


ROUTES_GET = [
    (r"^/api/banks$", h_banks),
    (r"^/api/fedm$", h_fedm),
    (r"^/api/trace$", h_trace),
]
