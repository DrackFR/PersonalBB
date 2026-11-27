"""SEC Form N-PORT quarterly bulk archives, streamed with an HTTP Range checkpoint."""

import json
import re
from pathlib import Path
from urllib.parse import urljoin, urlsplit
import zipfile

from .. import net
from . import edgar, edgar13f

SOURCE = edgar.SOURCE
LIST_URL = "https://www.sec.gov/data-research/sec-markets-data/form-n-port-data-sets"
TTL = 12 * 3600
CHUNK = 1 << 20
MEMBERS = ("SUBMISSION", "REGISTRANT", "FUND_REPORTED_INFO", "FUND_REPORTED_HOLDING", "IDENTIFIERS")
FILE = re.compile(r"(\d{4}q[1-4])_nport\.zip$", re.I)


def parse_listing(html: str) -> dict[str, str]:
    out = {}
    for href in edgar13f._HREF.findall(html):
        url = urljoin(LIST_URL, href)
        parsed = urlsplit(url)
        match = FILE.fullmatch(parsed.path.rsplit("/", 1)[-1])
        if match and parsed.scheme == "https" and parsed.netloc == "www.sec.gov":
            out[match[1].upper()] = url
    return dict(sorted(out.items(), reverse=True))


def listing() -> dict[str, str]:
    path, _ = net.cached_file(LIST_URL, SOURCE, "nport_datasets.html", TTL, headers=edgar._headers())
    found = parse_listing(path.read_text(encoding="utf-8"))
    if not found:
        raise net.SourceError(SOURCE, "lista N-PORT vazia / no N-PORT releases in the SEC index")
    return found


def _archive_valid(path: Path) -> bool:
    try:
        with zipfile.ZipFile(path) as archive:
            names = {Path(n).name.upper() for n in archive.namelist()}
            return all(f"{name}.TSV" in names for name in MEMBERS)
    except zipfile.BadZipFile:
        return False


def download(url: str, dest: Path, progress) -> None:
    if dest.is_file() and _archive_valid(dest):
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(".zip.part")
    marker = part.with_suffix(".json")
    try:
        meta = json.loads(marker.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        meta = {}
    size = part.stat().st_size if part.is_file() and meta.get("url") == url else 0
    if size and meta.get("total") == size and _archive_valid(part):
        part.replace(dest)
        marker.unlink(missing_ok=True)
        return
    headers = {**edgar._headers(), "Accept": "application/zip, */*"}
    if size:
        headers["Range"] = f"bytes={size}-"
        if meta.get("validator"):
            headers["If-Range"] = meta["validator"]
    try:
        response = net.open_stream(url, SOURCE, headers=headers, timeout=120)
    except net.SourceError as exc:
        if size and exc.status == 416:
            part.unlink(missing_ok=True)
            marker.unlink(missing_ok=True)
        raise
    with response:
        status = response.status
        total = int(response.headers.get("Content-Length") or 0)
        validator = response.headers.get("ETag") or response.headers.get("Last-Modified")
        if status == 206:
            match = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", response.headers.get("Content-Range", ""))
            if not size or not match or int(match[1]) != size or (meta.get("validator") and validator
                                                                  and meta["validator"] != validator):
                part.unlink(missing_ok=True)
                marker.unlink(missing_ok=True)
                raise net.SourceError(SOURCE, "intervalo N-PORT inválido / invalid N-PORT response range")
            total = int(match[3])
        elif status == 200:
            size = 0  # The server ignored Range or the remote archive changed.
        else:
            raise net.SourceError(SOURCE, f"HTTP {status}", status)
        # Truncate the previous download before recording the new validator.
        with part.open("ab" if size else "wb") as output:
            net._atomic_write(marker, json.dumps({"url": url, "validator": validator or meta.get("validator"),
                                                  "total": total}).encode("utf-8"))
            progress(size, total)
            while chunk := response.read(CHUNK):
                output.write(chunk)
                size += len(chunk)
                progress(size, total)
    if total and total != size:
        raise net.SourceError(SOURCE, "download N-PORT incompleto / incomplete N-PORT download")
    if not _archive_valid(part):
        part.unlink(missing_ok=True)
        marker.unlink(missing_ok=True)
        raise net.SourceError(SOURCE, "ZIP N-PORT inválido / invalid N-PORT ZIP")
    part.replace(dest)
    marker.unlink(missing_ok=True)


def fixture(dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(dest, "w") as archive:
        archive.writestr("SUBMISSION.tsv", "ACCESSION_NUMBER\tFILING_DATE\tREPORT_DATE\tSUB_TYPE\n"
                         "0000000042-26-000001\t15-AUG-2026\t30-JUN-2026\tNPORT-P\n"
                         "0000000042-26-000002\t16-AUG-2026\t30-JUN-2026\tNPORT-P/A\n")
        archive.writestr("REGISTRANT.tsv", "ACCESSION_NUMBER\tCIK\tREGISTRANT_NAME\n"
                         "0000000042-26-000001\t42\tDemo Trust\n0000000042-26-000002\t42\tDemo Trust\n")
        archive.writestr("FUND_REPORTED_INFO.tsv", "ACCESSION_NUMBER\tSERIES_ID\tSERIES_NAME\n"
                         "0000000042-26-000001\tS00042\tDemo Fund\n0000000042-26-000002\tS00042\tDemo Fund\n")
        archive.writestr("FUND_REPORTED_HOLDING.tsv", "ACCESSION_NUMBER\tHOLDING_ID\tISSUER_NAME\tISSUER_CUSIP\t"
                         "BALANCE\tUNIT\tCURRENCY_VALUE\tPERCENTAGE\tPAYOFF_PROFILE\n"
                         "0000000042-26-000001\t100\tApple Inc\t037833100\t99\tNS\t9999\t1.25\tLong\n"
                         "0000000042-26-000002\t200\tApple Inc\t037833100\t100\tNS\t10000\t1.5\tLong\n"
                         "0000000042-26-000002\t300\tApple Inc\t037833100\t50\tNS\t5000\t0.75\tLong\n"
                         "0000000042-26-000002\t400\tApple Inc\t037833100\t20\tNS\t2000\t0.3\tShort\n"
                         "0000000042-26-000002\t500\tUnrelated security\t000000000\t3\tNS\t300\t0.01\tLong\n")
        archive.writestr("IDENTIFIERS.tsv", "HOLDING_ID\tIDENTIFIER_ISIN\tIDENTIFIER_TICKER\n"
                         "200\tUS0378331005\t\n200\tUS0378331005\tAAPL\n400\tUS0378331005\t\n")
