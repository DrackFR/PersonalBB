"""SEC Form 13F data sets and Fails-to-Deliver files (public domain): listing scrapers, file parsers and a
streaming downloader for the ~100 MB quarterly zips.

13F data sets — https://www.sec.gov/data-research/sec-markets-data/form-13f-data-sets. One zip per three months of
filings (names like 01jun2026-31aug2026_form13f.zip; before 2024 2023q4_form13f.zip), in folders that change over time
(/files/structureddata/..., /files/datastandardsinnovation/...), so the listing page is scraped for every href ending
in _form13f.zip. Members are tab-separated UTF-8 with a header row: INFOTABLE.tsv (the holdings, ~400 MB unzipped),
SUBMISSION.tsv, COVERPAGE.tsv, SUMMARYPAGE.tsv, OTHERMANAGER*.tsv, SIGNATURE.tsv. Dates are DD-MON-YYYY.

Ticker -> CUSIP: the SEC publishes no such table; the Fails-to-Deliver files
(https://www.sec.gov/data-research/sec-markets-data/fails-deliver-data, cnsfailsYYYYMM[a|b].zip, one pipe-delimited
latin-1 .txt each: SETTLEMENT DATE|CUSIP|SYMBOL|QUANTITY (FAILS)|DESCRIPTION|PRICE plus trailer lines) list the
symbol of every CUSIP with fails in a half month; the union of the latest files, latest symbol per CUSIP, covers
practically every listed US stock.

Requests go through net (same "SEC EDGAR" source, pacing, circuit breaker and stats as edgar.py) with the user's
SEC_USER_AGENT (edgar._headers()); nothing here runs in fixtures mode (net refuses).
"""

import contextlib
import csv
import io
import json
import os
import re
import tempfile
import time
import urllib.parse
import zipfile
from datetime import date, datetime
from pathlib import Path

from .. import net
from ..net import SourceError
from . import edgar

SOURCE = edgar.SOURCE  # "SEC EDGAR": one pacing / breaker / stats row for every SEC request
BASE = "https://www.sec.gov/"
LIST_URL = "https://www.sec.gov/data-research/sec-markets-data/form-13f-data-sets"
FTD_URL = "https://www.sec.gov/data-research/sec-markets-data/fails-deliver-data"
APPROX_ZIP_BYTES = 100 * 1024**2  # what the UI announces before the first download (the zips are ~95-110 MB)
CHUNK = 1 << 20
DAY = 86400

_MON = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}
_RANGE = re.compile(r"(\d{2})([a-z]{3})(\d{4})-(\d{2})([a-z]{3})(\d{4})_form13f\.zip$", re.I)
_QUARTER = re.compile(r"(\d{4})q([1-4])_form13f\.zip$", re.I)
_HREF = re.compile(r"""href\s*=\s*["']([^"'#?]+?\.zip)["']""", re.I)
_FTD = re.compile(r"cnsfails(\d{4})(\d{2})([ab])\.zip$", re.I)
_QEND = {1: (3, 31), 2: (6, 30), 3: (9, 30), 4: (12, 31)}


# ------------------------------------------------------------------ pure parsing

def sec_date(s: str | None) -> str | None:
    """'30-JUN-2026' (or '2026-06-30', '06/30/2026', '20260630') -> '2026-06-30'; None when empty or unreadable."""
    s = (s or "").strip()
    if not s:
        return None
    m = re.fullmatch(r"(\d{1,2})-([A-Za-z]{3})-(\d{4})", s)
    if m and m.group(2).lower() in _MON:
        try:
            return date(int(m.group(3)), _MON[m.group(2).lower()], int(m.group(1))).isoformat()
        except ValueError:
            return None
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%Y%m%d"):
        try:
            return datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def _dmy(d: str, mon: str, y: str) -> str | None:
    try:
        return date(int(y), _MON[mon.lower()], int(d)).isoformat()
    except (KeyError, ValueError):
        return None


def dataset_info(href: str) -> dict | None:
    """{url, name, start, end, label} of a 13F data-set link, or None when the name is not a 13F set."""
    url = urllib.parse.urljoin(BASE, href.strip())
    name = url.rsplit("/", 1)[-1]
    if m := _RANGE.search(name):
        start, end = _dmy(*m.group(1, 2, 3)), _dmy(*m.group(4, 5, 6))
        if not start or not end:
            return None
        return {"url": url, "name": name, "start": start, "end": end, "label": f"{start} – {end}"}
    if m := _QUARTER.search(name):
        y, q = int(m.group(1)), int(m.group(2))
        mm, dd = _QEND[q]
        return {"url": url, "name": name, "start": date(y, mm - 2, 1).isoformat(), "end": date(y, mm, dd).isoformat(),
                "label": f"{y} Q{q}"}
    return None


def parse_listing(html: str) -> list[dict]:
    """Every 13F data set linked from the data-sets page, newest (latest end date) first, one entry per file name."""
    seen, out = set(), []
    for href in _HREF.findall(html):
        info = dataset_info(href)
        if info and info["name"].lower() not in seen:
            seen.add(info["name"].lower())
            out.append(info)
    out.sort(key=lambda x: (x["end"], x["start"]), reverse=True)
    return out


def parse_ftd_listing(html: str) -> list[dict]:
    """Half-month Fails-to-Deliver zips (cnsfailsYYYYMMa/b.zip), newest first."""
    seen, out = set(), []
    for href in _HREF.findall(html):
        url = urllib.parse.urljoin(BASE, href.strip())
        name = url.rsplit("/", 1)[-1]
        m = _FTD.search(name)
        if m and name.lower() not in seen:
            seen.add(name.lower())
            out.append({"url": url, "name": name.lower(), "key": (int(m.group(1)), int(m.group(2)), m.group(3).lower())})
    out.sort(key=lambda x: x["key"], reverse=True)
    return out


def parse_ftd(text: str) -> dict[str, dict]:
    """CUSIP -> {symbol, description, date} from one FTD text file: the row with the latest settlement date wins.
    Header, trailer lines and malformed rows are skipped."""
    out: dict[str, dict] = {}
    for line in text.splitlines():
        parts = line.split("|")
        if len(parts) < 6:
            continue
        d, cusip, sym = parts[0].strip(), parts[1].strip().upper(), parts[2].strip().upper()
        if not (len(d) == 8 and d.isdigit()) or len(cusip) != 9 or not sym:
            continue
        iso = f"{d[:4]}-{d[4:6]}-{d[6:]}"
        cur = out.get(cusip)
        if cur is None or iso >= cur["date"]:
            out[cusip] = {"symbol": sym, "description": "|".join(parts[4:-1]).strip(), "date": iso}
    return out


def merge_ftd(maps: list[dict[str, dict]]) -> dict[str, dict]:
    """Union of several parse_ftd results: latest settlement date per CUSIP."""
    out: dict[str, dict] = {}
    for m in maps:
        for cusip, r in m.items():
            if cusip not in out or r["date"] >= out[cusip]["date"]:
                out[cusip] = r
    return out


def read_ftd_zip(path: Path) -> dict[str, dict]:
    with zipfile.ZipFile(path) as z:
        maps = [parse_ftd(z.read(n).decode("latin-1")) for n in z.namelist() if not n.endswith("/")]
    return merge_ftd(maps)


def symbol_key(s: str) -> str:
    """Ticker as compared with the FTD symbols: upper case, no '.US' suffix, no separators (BRK.B = BRK-B = BRKB)."""
    s = (s or "").strip().upper()
    for suf in (".US", " US"):
        if s.endswith(suf):
            s = s[: -len(suf)]
    return re.sub(r"[^A-Z0-9]", "", s)


def tsv_rows(z: zipfile.ZipFile, member: str):
    """Dict rows of a tab-separated member, streamed (never the whole member in memory). Member names are matched
    case-insensitively; a missing member yields nothing."""
    name = next((n for n in z.namelist() if n.rsplit("/", 1)[-1].upper() == member.upper()), None)
    if name is None:
        return
    with z.open(name) as raw:
        text = io.TextIOWrapper(raw, encoding="utf-8", errors="replace", newline="")
        reader = csv.reader(text, delimiter="\t", quoting=csv.QUOTE_NONE)
        header = next(reader, None)
        if not header:
            return
        header = [h.strip().upper().lstrip("﻿") for h in header]
        n = len(header)
        for row in reader:
            if not row:
                continue
            if len(row) < n:
                row = row + [""] * (n - len(row))
            yield dict(zip(header, row))


# ------------------------------------------------------------------ network

def _hdrs() -> dict:
    return {**edgar._headers(), "Accept": "*/*"}


def fetch_listing(ttl: float = 12 * 3600) -> list[dict]:
    path, _ = net.cached_file(LIST_URL, SOURCE, "13f_datasets.html", ttl, headers=_hdrs())
    sets = parse_listing(path.read_bytes().decode("utf-8", "replace"))
    if not sets:
        raise SourceError(SOURCE, "nenhum conjunto 13F encontrado na página de dados da SEC (layout mudou?) / no 13F dataset found on the SEC data page (layout changed?)")
    return sets


def fetch_ftd_map(folder: Path, files: int = 12, ttl_listing: float = 12 * 3600) -> tuple[dict[str, dict], list[str]]:
    """CUSIP -> latest symbol over the newest `files` half-month FTD files (cached under folder, ~1.6 MB each)."""
    path, _ = net.cached_file(FTD_URL, SOURCE, "ftd_index.html", ttl_listing, headers=_hdrs())
    items = parse_ftd_listing(path.read_bytes().decode("utf-8", "replace"))[:files]
    if not items:
        raise SourceError(SOURCE, "nenhum arquivo de fails-to-deliver encontrado na página da SEC / no fails-to-deliver file found on the SEC page")
    folder.mkdir(parents=True, exist_ok=True)
    rel = folder.relative_to(net.raw_root() / SOURCE.lower().replace(" ", "_")).as_posix()
    maps, used = [], []
    for it in items:
        p, _ = net.cached_file(it["url"], SOURCE, f"{rel}/{it['name']}", 200 * DAY, headers=_hdrs())  # never changes
        try:
            maps.append(read_ftd_zip(p))
            used.append(it["name"])
        except (zipfile.BadZipFile, OSError, UnicodeDecodeError):
            continue
    keep = {it["name"] for it in items}
    for old in folder.glob("cnsfails*.zip"):  # older half months: no longer used
        if old.name.lower() not in keep:
            with contextlib.suppress(OSError):
                old.unlink()
                old.with_name(old.name + net.META_SUFFIX).unlink()
    return merge_ftd(maps), used


def write_meta(path: Path, url: str, nbytes: int, ttl: float) -> None:
    """Provenance record in net.cached_file's format, so cachegc treats the file like any cached download."""
    meta = {"url": url, "source": SOURCE, "fetched_at": net.now_iso(), "fetched_epoch": time.time(), "bytes": nbytes,
            "ttl": ttl}
    net._atomic_write(path.with_name(path.name + net.META_SUFFIX), json.dumps(meta).encode("utf-8"))


def download(url: str, dest: Path, progress=None, ttl: float = 120 * DAY) -> int:
    """Stream `url` into dest through a temp file in the same folder (renamed into place only when complete);
    never holds the file in memory. progress(bytes_done, bytes_total_or_0) is called per chunk; raising from it
    aborts. Returns the size."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    resp = net.open_stream(url, SOURCE, headers=_hdrs(), timeout=120)
    total = int(resp.headers.get("Content-Length") or 0)
    fd, tmp = tempfile.mkstemp(dir=dest.parent, prefix=f".{dest.name}.", suffix=net.PART_SUFFIX)
    done = 0
    try:
        with resp, os.fdopen(fd, "wb") as fh:
            while True:
                try:
                    chunk = resp.read(CHUNK)
                except (OSError, ValueError, Exception) as e:  # noqa: BLE001 — IncompleteRead, reset, timeout
                    raise SourceError(SOURCE, f"download interrompido após {done:,} bytes ({type(e).__name__}) / download interrupted after {done:,} bytes ({type(e).__name__})") from e
                if not chunk:
                    break
                fh.write(chunk)
                done += len(chunk)
                if progress:
                    progress(done, total)
        if total and done != total:
            raise SourceError(SOURCE, f"download incompleto: {done:,} de {total:,} bytes / incomplete download: {done:,} of {total:,} bytes")
        try:
            with zipfile.ZipFile(tmp) as z:
                z.namelist()
        except zipfile.BadZipFile as e:
            raise SourceError(SOURCE, "o arquivo baixado não é um zip válido / the downloaded file is not a valid zip") from e
        try:
            os.replace(tmp, dest)
        except OSError as e:  # e.g. the old zip locked by antivirus; no paths in the text (/api/13f/status is public)
            raise SourceError(SOURCE, f"não foi possível gravar o zip baixado ({type(e).__name__}) / could not write the downloaded zip ({type(e).__name__})") from e
    except BaseException as e:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        net.record_ok(SOURCE, False, "download error" if isinstance(e, SourceError) else type(e).__name__)
        raise
    net.record_ok(SOURCE)
    write_meta(dest, url, done, ttl)
    return done
