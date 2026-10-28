"""JSON POST with the same SSL trust, throttling and provider stats as net.get_bytes.

net.py only has GET helpers, but two free sources answer data queries on POST only:
  * B3 "Boletim Diário do Mercado" (arquivos.b3.com.br/bdi/table/...): the paged,
    filtered table endpoint used by B3's own page (no login, no key);
  * FINRA Query API (api.finra.org/data/...): filters by symbol / date range need a
    POST body (GET ignores them).
This mirrors net.get_bytes (same SSL context, User-Agent, _throttle, _stat and
fixtures-mode guard) so the SOURCES panel counts these calls like any other.
Error messages never include the URL.
"""

import gzip
import json
import urllib.error
import urllib.request

from .. import net
from ..net import SourceError


def post_json(url: str, body: dict | None, source: str, timeout: float = 90, headers: dict | None = None):
    net._require_online(source)
    net._throttle(source)
    data = json.dumps(body or {}).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST", headers={
        "User-Agent": net.USER_AGENT, "Accept": "application/json", "Content-Type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=net._SSL) as resp:
            raw = resp.read()
    except urllib.error.HTTPError as e:
        net._stat(source, False, f"HTTP {e.code}")
        raise SourceError(source, f"HTTP {e.code}", e.code) from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        net._stat(source, False, "network error")
        raise SourceError(source, f"network error: {getattr(e, 'reason', e)}") from e
    if raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    try:
        out = json.loads(raw.decode("utf-8") or "null")
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        net._stat(source, False, "invalid JSON")
        raise SourceError(source, "resposta não é JSON") from e
    net._stat(source, True)
    return out
