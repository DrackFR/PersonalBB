"""HTTP fetching with an on-disk raw cache and provenance metadata.

Every downloaded file is stored once under DATA_DIR/raw/<source>/ next to a
.meta.json recording the URL and fetch time, so panels can show
"fonte · ingerido" honestly and repeated requests do not hit providers.
"""

import gzip
import json
import os
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from . import config

USER_AGENT = "PersonalBB/0.1 (private single-user research terminal)"


def _ssl_context() -> ssl.SSLContext:
    """Verification always on. Trust = the Windows store (what Python loads by default) plus the
    Mozilla CA list when one is available (SSL_CERT_FILE, or the bundle shipped with Git for Windows).
    Windows installs some newer roots only on first use, so e.g. the ECB's Sectigo E46 root would
    otherwise fail with "unable to get local issuer certificate"."""
    ctx = ssl.create_default_context()
    for path in (os.environ.get("SSL_CERT_FILE"), r"C:\Program Files\Git\mingw64\etc\ssl\certs\ca-bundle.crt",
                 r"C:\Program Files\Git\usr\ssl\certs\ca-bundle.crt"):
        if path and os.path.isfile(path):
            try:
                ctx.load_verify_locations(cafile=path)
                break
            except (ssl.SSLError, OSError):
                continue
    return ctx


_SSL = _ssl_context()


class SourceError(Exception):
    """A provider could not be reached or returned an error."""

    def __init__(self, source: str, message: str, status: int | None = None):
        super().__init__(f"{source}: {message}")
        self.source = source
        self.status = status


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _require_online(source: str) -> None:
    if config.MODE == "fixtures":
        raise SourceError(source, "offline (fixtures mode)")


# Per-provider call statistics for the SOURCES panel (in memory; reset on restart).
STATS: dict[str, dict] = {}
# Minimum seconds between requests per provider (politeness / documented limits).
MIN_INTERVAL = {"SEC EDGAR": 0.12, "Tiingo": 0.2, "Coinbase": 0.12, "Binance": 0.05, "Finnhub": 0.25, "CoinGecko": 1.0}
_last_call: dict[str, float] = {}
_lock = threading.Lock()


def _stat(source: str, ok: bool, error: str | None = None) -> None:
    with _lock:
        s = STATS.setdefault(source, {"calls": 0, "errors": 0, "last_ok": None, "last_error": None, "last_error_at": None})
        s["calls"] += 1
        if ok:
            s["last_ok"] = now_iso()
        else:
            s["errors"] += 1
            s["last_error"], s["last_error_at"] = error, now_iso()


def _throttle(source: str) -> None:
    gap = MIN_INTERVAL.get(source)
    if not gap:
        return
    with _lock:
        wait = _last_call.get(source, 0) + gap - time.time()
        _last_call[source] = time.time() + max(0.0, wait)
    if wait > 0:
        time.sleep(wait)


def get_bytes(url: str, source: str, timeout: float = 60, headers: dict | None = None) -> bytes:
    """GET with provider stats. Error messages never include the URL (it may carry a token)."""
    _require_online(source)
    _throttle(source)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "*/*", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_SSL) as resp:
            data = resp.read()
    except urllib.error.HTTPError as e:
        _stat(source, False, f"HTTP {e.code}")
        raise SourceError(source, f"HTTP {e.code}", e.code) from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        _stat(source, False, "network error")
        raise SourceError(source, f"network error: {getattr(e, 'reason', e)}") from e
    _stat(source, True)
    # Some servers (IBGE API, g1 RSS) send gzip even when it was not requested.
    if data[:2] == b"\x1f\x8b":
        data = gzip.decompress(data)
    return data


def get_json(url: str, source: str, timeout: float = 30, headers: dict | None = None):
    return json.loads(get_bytes(url, source, timeout, headers).decode("utf-8"))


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
                 timeout: float = 30, json_body: object = None) -> tuple[object, dict]:
    """(decoded JSON, lower-cased response headers) — for providers whose quotas live in the headers.

    GET by default; POST with `data` (form fields) or `json_body` (sent as JSON). Same rules as get_bytes:
    verified TLS, offline in fixtures mode, provider stats and throttling, no URL in error messages. On HTTP
    errors the SourceError carries .retry_after (the server's wait hint, seconds) and .detail (the API's own
    error message when the body is JSON with one)."""
    _require_online(source)
    _throttle(source)
    hdrs = {"User-Agent": USER_AGENT, "Accept": "application/json", **(headers or {})}
    body = None
    if json_body is not None:
        body = json.dumps(json_body).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    elif data is not None:
        body = urllib.parse.urlencode(data).encode()
    req = urllib.request.Request(url, data=body, headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_SSL) as resp:
            raw = resp.read()
            out_h = {k.lower(): v for k, v in resp.headers.items()}
    except urllib.error.HTTPError as e:
        _stat(source, False, f"HTTP {e.code}")
        err = SourceError(source, f"HTTP {e.code}", e.code)
        err.retry_after = _retry_after(e.headers)
        try:
            j = json.loads(e.read(4096).decode("utf-8"))
            msg = (j.get("error") or {}).get("message") if isinstance(j.get("error"), dict) else j.get("message") or j.get("error")
            err.detail = str(msg)[:300] if msg else None
        except Exception:
            err.detail = None
        raise err from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        _stat(source, False, "network error")
        raise SourceError(source, f"network error: {getattr(e, 'reason', e)}") from e
    if raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    try:
        out = json.loads(raw.decode("utf-8")) if raw.strip() else None
    except (UnicodeDecodeError, ValueError) as e:
        _stat(source, False, "invalid JSON")
        raise SourceError(source, "resposta não é JSON") from e
    _stat(source, True)
    return out, out_h


def open_stream(url: str, source: str, headers: dict | None = None, json_body: object = None, timeout: float = 600):
    """POST (or GET) and return the open response for line-by-line reading (server-sent events). The caller
    closes it and records success with record_ok(source). HTTP errors raise SourceError like request_json."""
    _require_online(source)
    _throttle(source)
    hdrs = {"User-Agent": USER_AGENT, "Accept": "text/event-stream", **(headers or {})}
    body = None
    if json_body is not None:
        body = json.dumps(json_body).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=body, headers=hdrs)
    try:
        return urllib.request.urlopen(req, timeout=timeout, context=_SSL)
    except urllib.error.HTTPError as e:
        _stat(source, False, f"HTTP {e.code}")
        err = SourceError(source, f"HTTP {e.code}", e.code)
        err.retry_after = _retry_after(e.headers)
        try:
            j = json.loads(e.read(4096).decode("utf-8"))
            msg = (j.get("error") or {}).get("message") if isinstance(j.get("error"), dict) else j.get("message")
            err.detail = str(msg)[:300] if msg else None
        except Exception:
            err.detail = None
        raise err from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        _stat(source, False, "network error")
        raise SourceError(source, f"network error: {getattr(e, 'reason', e)}") from e


def record_ok(source: str, ok: bool = True, error: str | None = None) -> None:
    """Provider stats for calls made with open_stream (their outcome is known only after reading)."""
    _stat(source, ok, error)


def post_json(url: str, body: dict | None, source: str, timeout: float = 90, headers: dict | None = None):
    """JSON POST (B3 Boletim Diário and FINRA answer filtered queries on POST only)."""
    return request_json(url, source, headers=headers, timeout=timeout, json_body=body or {})[0]


def cached_file(url: str, source: str, name: str, ttl_seconds: float, headers: dict | None = None) -> tuple[Path, dict]:
    """Return (path, meta) for a raw file, downloading if missing or older than ttl.

    If the refresh fails but a previous copy exists, the stale copy is returned
    with meta["stale"] = True rather than failing the panel.
    """
    folder = config.DATA_DIR / "raw" / source.lower().replace(" ", "_")
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    meta_path = folder / (name + ".meta.json")
    meta = json.loads(meta_path.read_text("utf-8")) if meta_path.exists() else None
    fresh = path.exists() and meta and (time.time() - meta.get("fetched_epoch", 0)) < ttl_seconds
    if fresh:
        return path, meta
    try:
        data = get_bytes(url, source, timeout=300, headers=headers)
    except SourceError:
        if path.exists() and meta:
            return path, {**meta, "stale": True}
        raise
    tmp = path.with_suffix(path.suffix + ".part")
    tmp.write_bytes(data)
    tmp.replace(path)
    meta = {"url": url, "source": source, "fetched_at": now_iso(), "fetched_epoch": time.time(), "bytes": len(data)}
    meta_path.write_text(json.dumps(meta), "utf-8")
    return path, meta


def raw_cache_usage() -> dict:
    root = config.DATA_DIR / "raw"
    total = 0
    files = 0
    if root.exists():
        for p in root.rglob("*"):
            if p.is_file():
                total += p.stat().st_size
                files += 1
    return {"bytes": total, "files": files, "limit_bytes": config.RAW_CACHE_MAX_BYTES}
