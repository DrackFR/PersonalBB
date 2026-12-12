"""HTTP transport to the PersonalBB worker (standard library only)."""

from __future__ import annotations

import json
import os
import socket
import urllib.error
import urllib.parse
import urllib.request

from .errors import PQLError, WorkerNotRunning

DEFAULT_PORT = 18100
TIMEOUT = 60.0


def base_url() -> str:
    """PERSONALBB_URL, else PERSONALBB_WORKER_URL, else http://127.0.0.1:$PERSONALBB_PORT (default 18100)."""
    url = os.environ.get("PERSONALBB_URL") or os.environ.get("PERSONALBB_WORKER_URL")
    if url:
        return url.rstrip("/")
    return f"http://127.0.0.1:{os.environ.get('PERSONALBB_PORT') or DEFAULT_PORT}"


def _clean(q: dict | None) -> dict:
    out = {}
    for k, v in (q or {}).items():
        if v is None or v == "":
            continue
        if isinstance(v, bool):
            v = "1" if v else "0"
        elif isinstance(v, (list, tuple)):
            v = ",".join(str(x) for x in v)
        out[k] = str(v)
    return out


class HttpTransport:
    """GET JSON from the worker. Any object with the same `get(path, query, timeout)` method can replace it
    (tests use a fake one)."""

    def __init__(self, url: str | None = None, timeout: float | None = None):
        self.url = (url or base_url()).rstrip("/")
        self.timeout = TIMEOUT if timeout is None else float(timeout)

    def __repr__(self):
        return f"HttpTransport({self.url!r})"

    def get(self, path: str, query: dict | None = None, timeout: float | None = None):
        query_s = urllib.parse.urlencode(_clean(query))
        url = f"{self.url}{path}" + (f"?{query_s}" if query_s else "")
        req = urllib.request.Request(url, headers={"Accept": "application/json",
                                                   "User-Agent": "pql/1 (PersonalBB notebook library)"})
        return self._request(path, req, timeout)

    def post(self, path, body, timeout=None):
        req = urllib.request.Request(self.url + path, data=json.dumps(body, allow_nan=False).encode(),
                                     headers={"Content-Type": "application/json"})
        return self._request(path, req, timeout)

    def _request(self, path, req, timeout):
        t = self.timeout if timeout is None else timeout
        try:
            with urllib.request.urlopen(req, timeout=t) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as e:
            body = e.read(65536)
            e.close()
            try:
                payload = json.loads(body.decode("utf-8"))
                msg = payload.get("error") if isinstance(payload, dict) else None
            except (ValueError, UnicodeDecodeError):
                payload, msg = None, body.decode("utf-8", "replace")[:300]
            raise PQLError(f"HTTP {e.code} on {path}: {msg or e.reason}", e.code, path, payload) from None
        except urllib.error.URLError as e:
            reason = getattr(e, "reason", e)
            if isinstance(reason, (TimeoutError, socket.timeout)):
                raise PQLError(f"timed out after {t:g} s on {path} (Service(timeout=...) raises the limit)",
                               None, path) from None
            if isinstance(reason, ConnectionRefusedError) or "refused" in str(reason).lower() or "10061" in str(reason):
                raise WorkerNotRunning(f"the PersonalBB worker is not running at {self.url} (open the terminal, or "
                                       f"set PERSONALBB_URL / pql.Service(url=...))", None, path) from None
            raise PQLError(f"network error on {path}: {reason}", None, path) from None
        except (TimeoutError, socket.timeout):
            raise PQLError(f"timed out after {t:g} s on {path} (Service(timeout=...) raises the limit)",
                           None, path) from None
        try:
            return json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise PQLError(f"{path} did not answer JSON: {raw[:120]!r}", None, path) from None
