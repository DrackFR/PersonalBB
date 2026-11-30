"""brapi v2 options on B3 futures, using the derivatives snapshot cache."""

from . import brapi_options


ROUTES = {
    "expirations": ('underlying', 'includeExpired'),
    "strikes": ('underlying expirationDate', 'side'),
    "chain": ('underlying expirationDate', 'date side minStrike maxStrike'),
    "historical": ('symbol', 'startDate endDate sortOrder'),
    "analytics": ('underlying expirationDate', 'date side minStrike maxStrike limit'),
    "analytics/history": ('symbol', 'startDate endDate sortOrder'),
    "positions": ('underlying expirationDate', 'date side minStrike maxStrike'),
    "positions/history": ('symbol', 'startDate endDate sortOrder'),
}


def query(path: str, q: dict, *, future: bool = True) -> dict:
    required, optional = ROUTES[path]
    if not future and required == "symbol":
        required += " expirationDate"
        optional += " strike"
    for key in required.split():
        if not q.get(key):
            raise ValueError(f"informe {key}=")
    params = {key: q[key] for key in (required + " " + optional).split() if q.get(key) not in (None, "")}
    gate = required.split()[0]
    params[gate] = params[gate].strip().upper()
    return brapi_options.endpoint(path, params, params[gate], q.get("refresh") == "1",
                                 family="futures/options" if future else "options")
