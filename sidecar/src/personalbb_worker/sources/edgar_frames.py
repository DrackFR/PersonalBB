"""SEC EDGAR XBRL "frames" (public domain): one fact per filer for one concept, unit and calendar period.

    https://data.sec.gov/api/xbrl/frames/{taxonomy}/{concept}/{unit}/{period}.json

Period codes: CY2024 = a calendar-year duration (~365 days), CY2024Q3 = a calendar-quarter duration (~91 days),
CY2024Q3I = an instant (balance-sheet concepts, the quarter-end date). For every filer the SEC returns the fact whose
period best fits the calendar period (within about 30 days), so a fiscal year ending in June or September is returned
for the calendar year it mostly overlaps: each row carries its real `end` date and the accession number `accn`.
Units: USD, USD/shares, shares, pure.

Requests go through net.get_json with source "SEC EDGAR": the same 0.11 s pacing (net._throttle), circuit breaker and
stats as every other SEC call, and the user's SEC_USER_AGENT (edgar._headers()). A frame is ~1-5 MB of JSON; the rows
are kept on disk in compact form under config.DATA_DIR/sec_frames/ with a TTL (a period that closed more than
CLOSED_AFTER_DAYS days ago is final enough for LONG_TTL, a recent one is re-read after SHORT_TTL; a 404 "no frame" is
remembered for the same TTL as a frame of that period) and the folder is trimmed to MAX_BYTES (oldest first). File names
carry a hash of the exact concept spelling (NTFS and macOS compare names case-insensitively, the SEC concepts are
case-sensitive) and each file repeats its taxonomy/concept/unit/period, checked on read.
"""

import hashlib
import json
import os
import re
import tempfile
import threading
import time
from datetime import date

from .. import config, net
from ..net import SourceError
from . import edgar

SOURCE = edgar.SOURCE
BASE = "https://data.sec.gov/api/xbrl/frames"
TAXONOMIES = ("us-gaap", "dei", "ifrs-full", "srt")
UNITS = {"USD": "USD", "USD/shares": "USD/shares", "shares": "shares", "pure": "pure"}
CONCEPT_RE = re.compile(r"^[A-Za-z][A-Za-z0-9]{1,150}$")
PERIOD_RE = re.compile(r"^CY(\d{4})(?:Q([1-4]))?(I?)$")
SHORT_TTL = 86400
LONG_TTL = 30 * 86400
CLOSED_AFTER_DAYS = 120
MAX_BYTES = 400 * 1024**2
TIMEOUT = 180

_lock = threading.Lock()
_flights: dict[str, threading.Lock] = {}


class FramesError(ValueError):
    """A request the worker refuses before any network call (bad concept, unit, period)."""


def check(taxonomy: str, concept: str, unit: str, period: str) -> tuple[str, str, str, str]:
    if taxonomy not in TAXONOMIES:
        raise FramesError(f"taxonomia inválida / invalid taxonomy: {taxonomy!r}")
    if not CONCEPT_RE.fullmatch(concept or ""):
        raise FramesError(f"conceito inválido / invalid concept name: {concept!r}")
    if unit not in UNITS:
        raise FramesError(f"unidade inválida / invalid unit {unit!r} (USD, USD/shares, shares, pure)")
    if not PERIOD_RE.fullmatch(period or ""):
        raise FramesError(f"período inválido / invalid period {period!r} (CY2024, CY2024Q3, CY2024Q3I)")
    return taxonomy, concept, unit, period


def period_end(period: str) -> date:
    """The last calendar day of a frame period (CY2024 -> 2024-12-31, CY2024Q3 -> 2024-09-30)."""
    m = PERIOD_RE.fullmatch(period)
    if not m:
        raise FramesError(f"período inválido / invalid period: {period!r}")
    y, q = int(m.group(1)), m.group(2)
    if q is None:
        return date(y, 12, 31)
    month, day = {"1": (3, 31), "2": (6, 30), "3": (9, 30), "4": (12, 31)}[q]
    return date(y, month, day)


def ttl_for(period: str, today: date | None = None) -> int:
    today = today or date.fromtimestamp(time.time())
    return LONG_TTL if (today - period_end(period)).days > CLOSED_AFTER_DAYS else SHORT_TTL


def url_for(taxonomy: str, concept: str, unit: str, period: str) -> str:
    return f"{BASE}/{taxonomy}/{concept}/{unit.replace('/', '-per-')}/{period}.json"  # the SEC spells USD/shares USD-per-shares


def _folder():
    p = config.DATA_DIR / "sec_frames"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _name(taxonomy: str, concept: str, unit: str, period: str) -> str:
    h = hashlib.sha1(f"{taxonomy}|{concept}|{unit}|{period}".encode()).hexdigest()[:8]  # case-safe: see the module docstring
    return f"{taxonomy}__{concept.lower()}__{unit.replace('/', '-')}__{period}__{h}.json"


def compact(raw: dict) -> list[list]:
    """SEC frame JSON -> [[cik, val, end, accn, entityName], …]; rows without a numeric value or a CIK are dropped
    (a missing fact is never turned into 0)."""
    out = []
    for r in raw.get("data") or []:
        try:
            cik, val = int(r["cik"]), r["val"]
        except (KeyError, TypeError, ValueError):
            continue
        if isinstance(val, bool) or not isinstance(val, (int, float)) or val != val:
            continue
        out.append([cik, val, r.get("end"), r.get("accn"), r.get("entityName")])
    return out


def _write(path, doc: dict) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".part")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(doc, fh, separators=(",", ":"))
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _read(path, key: tuple | None = None) -> dict | None:
    """The cached document, or None when missing, unreadable or (with key) written for another frame."""
    try:
        doc = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return None
    if not (isinstance(doc, dict) and isinstance(doc.get("fetched_epoch"), (int, float))):
        return None
    if key is not None and (doc.get("taxonomy"), doc.get("concept"), doc.get("unit"), doc.get("period")) != key:
        return None
    return doc


def trim(max_bytes: int | None = None) -> int:
    """Delete the oldest cached frames until the folder is under max_bytes; returns how many were deleted."""
    limit = MAX_BYTES if max_bytes is None else max_bytes
    files = []
    for p in _folder().glob("*.json"):
        try:
            st = p.stat()
        except OSError:
            continue
        files.append((st.st_mtime, st.st_size, p))
    total = sum(f[1] for f in files)
    n = 0
    for _, size, p in sorted(files, key=lambda f: f[0]):
        if total <= limit:
            break
        try:
            p.unlink()
            total -= size
            n += 1
        except OSError:
            pass
    return n


def _http_message(e: SourceError) -> str:
    if e.status == 403:
        return ("HTTP 403: a SEC recusou o pedido — SEC_USER_AGENT ausente, inválido ou bloqueado (defina 'Nome email' em SOURCES) / "
                "the SEC refused the request — SEC_USER_AGENT missing, invalid or blocked (set 'Name email' in SOURCES)")
    return str(e)


def _hit(doc: dict, cache: str) -> dict:
    return {"status": doc.get("status", "ok"), "rows": doc.get("rows", []), "fetched_at": doc.get("fetched_at"),
            "cache": cache, "bytes": doc.get("bytes", 0)}


def frame(taxonomy: str, concept: str, unit: str, period: str, refresh: bool = False) -> dict:
    """One frame: {"status": "ok" | "none", "rows": [[cik, val, end, accn, name], …], "fetched_at", "cache": "hit" |
    "miss" | "stale", "bytes"}. "none" = the SEC has no such frame (404): empty, said, not an error. Any failure of the
    refresh (403 included, whose message is bilingual) falls back to the stale copy when there is one; without one a 403
    raises SourceError, and so does any other failure. A missing SEC_USER_AGENT raises the edgar._headers() error with
    .fatal = True (never swallowed per frame)."""
    check(taxonomy, concept, unit, period)
    key = (taxonomy, concept, unit, period)
    path = _folder() / _name(*key)
    ttl = ttl_for(period)
    doc = _read(path, key)
    if doc and not refresh and time.time() - doc["fetched_epoch"] < ttl:
        return _hit(doc, "hit")
    with _lock:
        gate = _flights.setdefault(str(path), threading.Lock())
    with gate:  # one download per frame; a waiting caller re-reads what the first one stored
        doc = _read(path, key)
        if doc and not refresh and time.time() - doc["fetched_epoch"] < ttl:
            return _hit(doc, "hit")
        try:
            headers = edgar._headers()
        except SourceError as e:
            e.fatal = True
            raise
        try:
            raw = net.get_json(url_for(*key), SOURCE, timeout=TIMEOUT, headers=headers)
            if not isinstance(raw, dict):
                raise SourceError(SOURCE, "resposta inesperada / unexpected response")
            status, rows = "ok", compact(raw)
        except ValueError as e:  # a body that is not JSON (an HTML error page)
            if doc:
                return _hit(doc, "stale")
            raise SourceError(SOURCE, "resposta inválida (não é JSON) / invalid response (not JSON)") from e
        except SourceError as e:
            if e.status == 404:
                status, rows = "none", []
            elif doc:  # net already counted the failure once
                return _hit(doc, "stale")
            elif e.status == 403:
                raise SourceError(SOURCE, _http_message(e), 403) from e
            else:
                raise
        now = time.time()
        fetched_at = net.now_iso()
        size = 0
        try:
            _write(path, {"taxonomy": taxonomy, "concept": concept, "unit": unit, "period": period, "status": status,
                          "fetched_at": fetched_at, "fetched_epoch": now, "bytes": 0, "rows": rows})
            size = path.stat().st_size
            trim()
        except OSError:
            pass  # a cache that cannot be written only costs a re-download
        return {"status": status, "rows": rows, "fetched_at": fetched_at, "cache": "miss", "bytes": size}
