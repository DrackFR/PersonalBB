"""Public Kenneth French factor series."""

from .sources import fama_french


def h_fama_french(q):
    data = fama_french.series((q.get("region") or "US").upper(), (q.get("freq") or "D").upper(),
                              (q.get("model") or "5F").upper())
    limit = max(1, min(int(q.get("limit") or 250), 30000))
    return {**data, "rows": data["rows"][-limit:]}


ROUTES_GET = [(r"^/api/fama-french$", h_fama_french)]
