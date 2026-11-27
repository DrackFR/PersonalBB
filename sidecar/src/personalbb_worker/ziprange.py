"""HTTP Range helpers for large public open-data archives (stdlib only).

Brazilian regulators often publish multi-hundred-MB or multi-GB ZIPs and chronologically sorted CSVs
(SUSEP BaseCompleta.zip 580 MB, ANATEL acessos_telefonia_movel.zip 3.27 GB, ANAC Dados_Estatisticos.csv 362 MB).
When the server advertises byte-range support, reading the ZIP Central Directory (<= 64 KB) and fetching only the
specific member file(s) — or binary-searching a sorted CSV to fetch only recent years — cuts bandwidth by 90-99%
while staying gentle on government servers.

Uses net.py's verified SSL context, User-Agent, offline/disabled-source guard, and error/stats recording.
"""

from __future__ import annotations

import struct
import urllib.error
import urllib.request
import zlib
from collections.abc import Callable

from . import net
from .net import SourceError


def _open(req: urllib.request.Request, source: str, timeout: int):
    net._require_online(source)
    try:
        return urllib.request.urlopen(req, timeout=timeout, context=net._SSL)
    except urllib.error.HTTPError as e:
        raise SourceError(source, f"HTTP {e.code} ({e.reason})", e.code) from None
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise SourceError(source, str(e)) from None


def head_info(url: str, source: str, timeout: int = 20) -> tuple[int, str | None, bool]:
    """(content_length, last_modified, accepts_ranges) from an HTTP HEAD request."""
    req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": net.USER_AGENT})
    with _open(req, source, timeout) as resp:
        size = int(resp.headers.get("Content-Length") or 0)
        lm = resp.headers.get("Last-Modified")
        ranges = (resp.headers.get("Accept-Ranges") or "").lower() == "bytes"
        return size, lm, ranges


def get_range(url: str, source: str, start: int, end: int, timeout: int = 90) -> bytes:
    """Fetch inclusive byte range [start, end] from `url`."""
    if end < start or start < 0:
        return b""
    req = urllib.request.Request(
        url,
        headers={"User-Agent": net.USER_AGENT, "Range": f"bytes={start}-{end}"},
    )
    with _open(req, source, timeout) as resp:
        return resp.read()


def parse_zip_cd(tail: bytes, tail_start: int, total_size: int,
                 fetch_span: Callable[[int, int], bytes]) -> dict[str, tuple[int, int, int, int]]:
    """Parse ZIP / ZIP64 Central Directory from `tail` bytes ending at `total_size`.

    Returns {member_name: (compression_method, compressed_size, uncompressed_size, local_header_offset)}.
    """
    eocd = tail.rfind(b"PK\x05\x06")
    if eocd < 0 or eocd + 22 > len(tail):
        raise ValueError("ZIP End-of-Central-Directory signature not found")
    cd_size, cd_off = struct.unpack_from("<II", tail, eocd + 12)
    if cd_off == 0xFFFFFFFF or cd_size == 0xFFFFFFFF:
        loc = tail.rfind(b"PK\x06\x07", 0, eocd)
        if loc < 0 or loc + 20 > len(tail):
            raise ValueError("ZIP64 EOCD locator not found")
        z64_off = struct.unpack_from("<Q", tail, loc + 8)[0]
        rel = z64_off - tail_start
        z64 = tail[rel:rel + 56] if 0 <= rel and rel + 56 <= len(tail) else fetch_span(z64_off, z64_off + 55)
        if len(z64) < 56 or z64[:4] != b"PK\x06\x06":
            raise ValueError("Invalid ZIP64 EOCD record")
        cd_size, cd_off = struct.unpack_from("<QQ", z64, 40)

    rel_cd = cd_off - tail_start
    if 0 <= rel_cd and rel_cd + cd_size <= len(tail):
        cd = tail[rel_cd:rel_cd + cd_size]
    else:
        cd = fetch_span(cd_off, cd_off + cd_size - 1)

    pos = 0
    out: dict[str, tuple[int, int, int, int]] = {}
    while pos + 46 <= len(cd) and cd[pos:pos + 4] == b"PK\x01\x02":
        method = struct.unpack_from("<H", cd, pos + 10)[0]
        comp, uncomp, fnlen, exlen, cmlen = struct.unpack_from("<IIHHH", cd, pos + 20)
        loc_off = struct.unpack_from("<I", cd, pos + 42)[0]
        raw_name = cd[pos + 46:pos + 46 + fnlen]
        try:
            name = raw_name.decode("utf-8")
        except UnicodeDecodeError:
            name = raw_name.decode("cp437", "replace")
        extra = cd[pos + 46 + fnlen:pos + 46 + fnlen + exlen]
        if comp == 0xFFFFFFFF or uncomp == 0xFFFFFFFF or loc_off == 0xFFFFFFFF:
            ep = 0
            while ep + 4 <= len(extra):
                eid, esz = struct.unpack_from("<HH", extra, ep)
                if eid == 1:
                    vals = extra[ep + 4:ep + 4 + esz]
                    vp = 0
                    if uncomp == 0xFFFFFFFF and vp + 8 <= len(vals):
                        uncomp = struct.unpack_from("<Q", vals, vp)[0]
                        vp += 8
                    if comp == 0xFFFFFFFF and vp + 8 <= len(vals):
                        comp = struct.unpack_from("<Q", vals, vp)[0]
                        vp += 8
                    if loc_off == 0xFFFFFFFF and vp + 8 <= len(vals):
                        loc_off = struct.unpack_from("<Q", vals, vp)[0]
                        vp += 8
                    break
                ep += 4 + esz
        out[name] = (method, comp, uncomp, loc_off)
        pos += 46 + fnlen + exlen + cmlen
    return out


def zip_entries(url: str, source: str, timeout: int = 25) -> tuple[int, str | None, dict[str, tuple[int, int, int, int]]]:
    """Inspect a remote ZIP's Central Directory via HTTP Range requests."""
    size, lm, _ = head_info(url, source, timeout=timeout)
    if size <= 22:
        raise SourceError(source, "arquivo ZIP vazio ou sem Content-Length / empty ZIP or missing Content-Length")
    tail_len = min(size, 65536)
    tail_start = size - tail_len
    tail = get_range(url, source, tail_start, size - 1, timeout=timeout)
    try:
        entries = parse_zip_cd(tail, tail_start, size, lambda a, b: get_range(url, source, a, b, timeout=timeout))
    except ValueError as e:
        raise SourceError(source, str(e)) from None
    return size, lm, entries


def zip_member_bytes(url: str, source: str, entry: tuple[int, int, int, int], timeout: int = 120) -> bytes:
    """Download and decompress a single member from a remote ZIP via one HTTP Range request."""
    method, comp_size, _uncomp_size, loc_off = entry
    # Local file header is 30 bytes + filename + extra field; allocate 512 bytes slack for header
    buf = get_range(url, source, loc_off, loc_off + 30 + 512 + comp_size, timeout=timeout)
    if len(buf) < 30 or buf[:4] != b"PK\x03\x04":
        raise SourceError(source, "cabeçalho local ZIP inválido / invalid ZIP local header")
    fnlen, exlen = struct.unpack_from("<HH", buf, 26)
    data_start = 30 + fnlen + exlen
    comp = buf[data_start:data_start + comp_size]
    if len(comp) < comp_size:
        # Rare: extra field > 512 bytes; fetch exact span
        comp = get_range(url, source, loc_off + data_start, loc_off + data_start + comp_size - 1, timeout=timeout)
    if method == 0:
        return comp
    if method == 8:
        try:
            return zlib.decompress(comp, -15)
        except zlib.error as e:
            raise SourceError(source, f"erro ao descompactar membro ZIP: {e}") from None
    raise SourceError(source, f"método ZIP não suportado ({method}) / unsupported ZIP method")


def find_sorted_csv_offset(
    url: str,
    source: str,
    file_size: int,
    target_key: str,
    extract_key: Callable[[str], str | None],
    start_offset: int = 0,
    timeout: int = 20,
) -> int:
    """Binary-search a sorted CSV over HTTP Range requests to find a byte offset <= first line with key >= target_key."""
    lo, hi = max(0, start_offset), file_size
    for _ in range(14):
        if hi - lo <= 65536:
            break
        mid = (lo + hi) // 2
        chunk = get_range(url, source, mid, min(file_size - 1, mid + 8191), timeout=timeout)
        text = chunk.decode("utf-8", "replace")
        lines = text.splitlines()
        key = None
        for ln in lines[1:]:
            k = extract_key(ln)
            if k is not None:
                key = k
                break
        if key is None:
            break
        if key < target_key:
            lo = mid
        else:
            hi = mid
    return max(start_offset, lo - 4096)
