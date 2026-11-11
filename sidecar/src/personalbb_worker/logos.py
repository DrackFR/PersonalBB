"""Company logos for the UI marks (ERN, DES…): the image brapi publishes per B3 ticker, served by the worker so the UI
never calls a provider and the window's CSP needs no new host (approved by the user on 2026-11-11; nothing bundled).

GET /api/logo/<ticker> answers the image bytes (SVG, PNG or WebP) or 404 {"error", "logo": false}; the UI then shows
its initials badge.

Where the URL comes from: brapi payloads the worker already caches, never a request of its own per ticker —
`logourl` of a brapi Pro quote (brapi_pro_quote.payload_json, written by COMP / DES fundamentals) or `logo` of the asset
list (brapi_pro.quote_list: one cached call, no token, every B3 stock, LIST_TTL 6 h). brapi's OpenAPI spec
(brapi.dev/swagger/latest.json, read 2026-11-11) documents both fields with https://icons.brapi.dev/icons/<TICKER>.svg
as the example. Only https URLs on ICON_HOSTS are fetched, so the worker never becomes a general image proxy, and only
tickers shaped like B3 codes are looked up (anything else is a plain 404 without a lookup).

Cache: DATA_DIR/raw/brapi_logos/<TICKER>.logo with its .meta.json through net.cached_file (TTL 30 days; cachegc evicts
it least recently used like any raw file). The bytes are checked on every answer: type sniffed from the content (PNG,
WebP or SVG — the response header is not trusted), at most MAX_BYTES, and an SVG with script, event handlers,
foreignObject, entity declarations (a doctype with an internal subset), or references to anything outside itself
(href / url() other than #fragments and raster data: URIs) is refused (and its cached
copy deleted). Every answer carries `X-Content-Type-Options: nosniff` and
`Content-Security-Policy: default-src 'none'; style-src 'unsafe-inline'`.

Misses (no URL known, 404 at brapi, refused bytes) are remembered in memory for MISS_TTL, failed requests for FAIL_TTL.
Fixtures mode makes no request (net refuses offline; quote_list does not fetch) and serves only what is already cached.
"""

import json
import re
import threading
import time
import urllib.parse

from . import net, store
from .docviewer import Raw
from .net import SingleFlight, SourceError
from .sources import brapi_pro

SOURCE = "brapi logos"
ICON_HOSTS = frozenset({"icons.brapi.dev"})
TTL = 30 * 86400
MISS_TTL = 6 * 3600
FAIL_TTL = 600
MAX_BYTES = 256 * 1024
B3_TICKER = re.compile(r"[A-Z]{4}\d{1,2}[A-Z]?")
HEADERS = {"X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=86400",
           "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'"}

_misses: dict[str, float] = {}  # ticker -> epoch until which a miss is remembered
_lock = threading.Lock()
_list = {"urls": {}, "ingested_at": None, "failed_at": 0.0}
_list_flight = SingleFlight()

# Anything in an SVG that runs, embeds or reaches outside the file. A logo needs none of it; refusing beats rewriting.
_SVG_UNSAFE = re.compile(
    rb"<\s*script|<\s*foreignobject|<\s*iframe|<\s*embed|<\s*object|<!\s*entity|<!\s*doctype[^>]*\[|<\?xml-stylesheet"
    rb"|\son[a-z]+\s*=|javascript:|@import"
    rb"|(?:xlink:)?href\s*=\s*[\"']\s*(?!#|data:image/(?:png|jpeg|gif|webp);)"
    rb"|url\(\s*[\"']?\s*(?!#|data:image/(?:png|jpeg|gif|webp);)", re.I)


class NoLogo(LookupError):
    """404 {"error", "logo": false} through app._run (the LookupError subclass carries status and payload)."""

    def __init__(self, ticker: str, why: str):
        super().__init__(f"{ticker}: sem logo / no logo — {why}")
        self.status = 404
        self.payload = {"error": str(self), "logo": False, "ticker": ticker}


def image_type(data: bytes) -> str | None:
    """Content type from the bytes themselves; None when not an accepted, safe logo."""
    if not data or len(data) > MAX_BYTES:
        return None
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    head = data[:4096].lstrip(b"\xef\xbb\xbf \t\r\n")
    if re.search(rb"<svg[\s>]", head, re.I) and head[:1] == b"<":
        try:
            data.decode("utf-8")
        except UnicodeDecodeError:
            return None
        return None if _SVG_UNSAFE.search(data) else "image/svg+xml"
    return None


def allowed_url(url) -> bool:
    if not isinstance(url, str) or not url:
        return False
    try:
        u = urllib.parse.urlsplit(url.strip())
    except ValueError:
        return False
    return u.scheme == "https" and u.hostname in ICON_HOSTS and not u.username and not u.password and u.port is None


def _from_quote(ticker: str) -> str | None:
    """`logourl` of the newest brapi Pro quote cached for the ticker (any module set)."""
    brapi_pro._db()  # its tables are created lazily
    row = store.one("SELECT payload_json FROM brapi_pro_quote WHERE ticker=? ORDER BY fetched_epoch DESC LIMIT 1",
                    (ticker,))
    if not row:
        return None
    try:
        return json.loads(row["payload_json"]).get("logourl") or None
    except (ValueError, AttributeError):
        return None


def _load_list() -> dict:
    lst = brapi_pro.quote_list()
    return {"urls": {str(s.get("stock") or "").upper(): s.get("logo") for s in lst.get("stocks") or [] if s.get("logo")},
            "ingested_at": lst.get("ingested_at")}


def _from_list(ticker: str) -> str | None:
    """`logo` of the ticker in brapi's asset list. A failed list fetch is not retried for FAIL_TTL."""
    with _lock:
        if time.time() - _list["failed_at"] < FAIL_TTL:
            return _list["urls"].get(ticker)
    try:
        got = _list_flight.do("list", _load_list)
    except SourceError:
        with _lock:
            _list["failed_at"] = time.time()
            return _list["urls"].get(ticker)
    with _lock:
        _list.update(got, failed_at=0.0)
        return _list["urls"].get(ticker)


def logo_url(ticker: str) -> str | None:
    for find in (_from_quote, _from_list):
        url = find(ticker)
        if allowed_url(url):
            return url.strip()
    return None


def _remember_miss(ticker: str, ttl: float) -> None:
    with _lock:
        _misses[ticker] = time.time() + ttl


def _drop_cached(path) -> None:
    for p in (path, path.with_name(path.name + net.META_SUFFIX)):
        try:
            p.unlink()
        except OSError:
            pass


def get_logo(ticker: str) -> tuple[bytes, str]:
    t = (ticker or "").strip().upper().removesuffix(".SA")
    if not B3_TICKER.fullmatch(t):
        raise NoLogo(t, "brapi cobre só tickers da B3 / brapi covers B3 tickers only")
    with _lock:
        until = _misses.get(t)
        if until and until > time.time():
            raise NoLogo(t, "sem logo na brapi / brapi has none")
        _misses.pop(t, None)
    url = logo_url(t)
    if not url:
        _remember_miss(t, MISS_TTL)
        raise NoLogo(t, "sem URL de logo nos dados da brapi / no logo URL in brapi's data")
    try:
        path, _meta = net.cached_file(url, SOURCE, f"{t}.logo", TTL)
        data = path.read_bytes()
    except SourceError as e:
        _remember_miss(t, MISS_TTL if e.status == 404 else FAIL_TTL)
        raise NoLogo(t, "imagem indisponível / image unavailable") from None
    except OSError:
        _remember_miss(t, FAIL_TTL)
        raise NoLogo(t, "imagem indisponível / image unavailable") from None
    ctype = image_type(data)
    if not ctype:
        _drop_cached(path)
        _remember_miss(t, MISS_TTL)
        raise NoLogo(t, "imagem recusada / image refused")
    return data, ctype


def h_logo(q, ticker):
    """Company logo of a B3 ticker (SVG/PNG/WebP bytes, 404 when brapi has none) for the UI's logo mark. Cached 30
    days in the raw cache; the URL comes from cached brapi payloads only."""
    data, ctype = get_logo(ticker)
    return Raw(data, ctype, dict(HEADERS))


ROUTES_GET = [
    (r"^/api/logo/([A-Za-z0-9.\-]+)$", h_logo),
]
