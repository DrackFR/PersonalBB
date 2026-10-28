"""GET/POST JSON keeping the response headers (rate-limit budgets live there).

Same rules as net.get_bytes: verified TLS, fixtures mode offline, per-provider
stats for SOURCES, and error messages that never include the URL or a token.
net.get_json drops headers, which quota-metered providers (OpenSky credits,
adsb.lol daily window) need to be polled honestly.
"""

import json
import urllib.error
import urllib.parse
import urllib.request

from ..net import _SSL, USER_AGENT, SourceError, _require_online, _stat, _throttle


def _retry_after(h) -> float | None:
    for k in ("X-Rate-Limit-Retry-After-Seconds", "Retry-After"):
        v = h.get(k) if h is not None else None
        if v:
            try:
                return float(v)
            except ValueError:
                continue
    return None


def request_json(url: str, source: str, headers: dict | None = None, data: dict | None = None,
                 timeout: float = 30) -> tuple[object, dict]:
    """(decoded JSON, lower-cased response headers). `data` = form fields for a POST.
    Raises SourceError; on HTTP errors e.retry_after holds the server's wait hint (seconds) if any."""
    _require_online(source)
    _throttle(source)
    body = urllib.parse.urlencode(data).encode() if data is not None else None
    req = urllib.request.Request(url, data=body, headers={"User-Agent": USER_AGENT, "Accept": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_SSL) as resp:
            raw = resp.read()
            hdrs = {k.lower(): v for k, v in resp.headers.items()}
    except urllib.error.HTTPError as e:
        _stat(source, False, f"HTTP {e.code}")
        err = SourceError(source, f"HTTP {e.code}", e.code)
        err.retry_after = _retry_after(e.headers)
        raise err from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        _stat(source, False, "network error")
        raise SourceError(source, f"network error: {getattr(e, 'reason', e)}") from e
    try:
        out = json.loads(raw.decode("utf-8")) if raw.strip() else None
    except ValueError as e:
        _stat(source, False, "invalid JSON")
        raise SourceError(source, "invalid JSON response") from e
    _stat(source, True)
    return out, hdrs
