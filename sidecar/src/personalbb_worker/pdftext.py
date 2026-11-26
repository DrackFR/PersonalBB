"""Positioned text from simple, machine-generated PDFs, with the standard library only.

Enough for the forms the CVM system (Empresas.NET / iTextSharp) renders — the "Calendário de Eventos
Corporativos" for instance: Flate-compressed content streams, Type0/Identity-H fonts with a ToUnicode
CMap (or simple WinAnsi fonts), text placed with Tm/Td. Returns (page, y, x, text) runs so callers can
rebuild table rows by position. Not a general PDF reader: no LZW/ASCII85 filters, no Form XObjects, no
OCR — scanned or exotic PDFs come back empty and the caller falls back to something else (the AI layer).
"""

import re
import zlib

_OBJ = re.compile(rb"(\d+)\s+(\d+)\s+obj\b")
_TOK = re.compile(rb"\s*(?:(\()|(<<|>>)|<([0-9A-Fa-f\s]*)>|(\[)|(\])|(/[^\s/\[\]()<>{}%]+)|([-+]?\d*\.?\d+)"
                  rb"|([A-Za-z'\"]+\d?\*?|\*)|(%[^\r\n]*))")
_ESC = {ord("n"): 10, ord("r"): 13, ord("t"): 9, ord("b"): 8, ord("f"): 12}


def _inflate(head: bytes, raw: bytes) -> bytes:
    if b"FlateDecode" not in head:
        return raw if b"/Filter" not in head else b""
    try:
        return zlib.decompressobj().decompress(raw)
    except zlib.error:
        return b""


def objects(data: bytes) -> dict[int, tuple[bytes, bytes | None]]:
    """{object number: (dictionary bytes, decoded stream or None)}, object streams expanded."""
    out: dict[int, tuple[bytes, bytes | None]] = {}
    for m in _OBJ.finditer(data):
        start = m.end()
        end = data.find(b"endobj", start)
        if end < 0:
            continue
        body, stream = data[start:end], None
        sm = re.search(rb"stream\r?\n", body)
        if sm and b"endstream" in body[sm.end():]:
            head = body[: sm.start()]
            raw = body[sm.end(): body.rfind(b"endstream")]
            stream = _inflate(head, raw[:-2] if raw.endswith(b"\r\n") else raw[:-1] if raw.endswith(b"\n") else raw)
            body = head
        out[int(m.group(1))] = (body, stream)
    for body, stream in list(out.values()):  # compressed object streams (PDF 1.5+)
        if stream and re.search(rb"/Type\s*/ObjStm", body):
            n = re.search(rb"/N\s+(\d+)", body)
            first = re.search(rb"/First\s+(\d+)", body)
            if not n or not first:
                continue
            nums = [int(x) for x in stream[: int(first.group(1))].split()]
            pairs = list(zip(nums[0::2], nums[1::2]))[: int(n.group(1))]
            base = int(first.group(1))
            for i, (num, off) in enumerate(pairs):
                stop = base + pairs[i + 1][1] if i + 1 < len(pairs) else len(stream)
                out.setdefault(num, (stream[base + off: stop], None))
    return out


def cmap(stream: bytes) -> dict[int, str]:
    """ToUnicode CMap: character code -> text (bfchar and bfrange, both forms)."""
    out: dict[int, str] = {}

    def text(h: bytes) -> str:
        h = h.decode("ascii")
        return bytes.fromhex(h if len(h) % 2 == 0 else "0" + h).decode("utf-16-be", "replace")

    for block in re.findall(rb"beginbfchar(.*?)endbfchar", stream, re.S):
        for a, b in re.findall(rb"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]*)>", block):
            out[int(a, 16)] = text(b)
    for block in re.findall(rb"beginbfrange(.*?)endbfrange", stream, re.S):
        for a, b, rest in re.findall(rb"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*(<[0-9A-Fa-f]+>|\[[^\]]*\])", block):
            lo, hi = int(a, 16), int(b, 16)
            if rest.startswith(b"["):
                for k, h in enumerate(re.findall(rb"<([0-9A-Fa-f]*)>", rest)):
                    out[lo + k] = text(h)
            else:
                base = text(rest[1:-1])
                if not base:
                    continue
                for k in range(lo, min(hi, lo + 65535) + 1):
                    out[k] = base[:-1] + chr(ord(base[-1]) + k - lo)
    return out


def _literal(s: bytes, i: int) -> tuple[bytes, int]:
    out, depth = bytearray(), 1
    while i < len(s):
        c = s[i]
        if c == 0x5C:  # backslash escape
            i += 1
            if i >= len(s):
                break
            c = s[i]
            if c in _ESC:
                out.append(_ESC[c])
            elif 0x30 <= c <= 0x37:
                j = i
                while j < len(s) and j < i + 3 and 0x30 <= s[j] <= 0x37:
                    j += 1
                out.append(int(s[i:j], 8) & 0xFF)
                i = j - 1
            elif c not in (10, 13):
                out.append(c)
        elif c == 0x28:
            depth += 1
            out.append(c)
        elif c == 0x29:
            depth -= 1
            if depth == 0:
                return bytes(out), i + 1
            out.append(c)
        else:
            out.append(c)
        i += 1
    return bytes(out), i


def ops(s: bytes):
    """(operator, operands) from a content stream."""
    i, stack, arrays = 0, [], []

    def push(v):
        (arrays[-1] if arrays else stack).append(v)

    while i < len(s):
        m = _TOK.match(s, i)
        if not m or m.end() == i:
            i += 1
            continue
        i = m.end()
        if m.group(1):
            v, i = _literal(s, i)
            push(v)
        elif m.group(3) is not None:
            h = re.sub(rb"\s", b"", m.group(3))
            push(bytes.fromhex((h + b"0" if len(h) % 2 else h).decode()))
        elif m.group(4):
            arrays.append([])
        elif m.group(5):
            if arrays:
                closed = arrays.pop()
                push(closed)  # into the enclosing array, or onto the operand stack
        elif m.group(6):
            push(m.group(6).decode("latin-1"))
        elif m.group(7):
            push(float(m.group(7)))
        elif m.group(8):
            op = m.group(8).decode("latin-1")
            if op == "BI":  # inline image: skip its data
                j = s.find(b"EI", i)
                i, stack = (j + 2 if j > 0 else len(s)), []
                continue
            if op in ("true", "false", "null"):
                push(op)
                continue
            yield op, stack
            stack = []


def _ref(body: bytes, key: bytes) -> int | None:
    m = re.search(rb"/" + key + rb"\s+(\d+)\s+\d+\s+R", body)
    return int(m.group(1)) if m else None


def _font_map(objs: dict, page_body: bytes) -> dict[str, int]:
    src = page_body
    if not re.search(rb"/Font\s*<<", src):
        rr = _ref(src, b"Resources")
        if rr is not None:
            src = objs.get(rr, (b"", None))[0]  # else the resources are inline and may name the font dictionary (/Font 96 0 R)
    m = re.search(rb"/Font\s*<<(.*?)>>", src, re.S)
    if not m:
        fr = _ref(src, b"Font")
        m = re.search(rb"<<(.*?)>>", objs.get(fr, (b"", None))[0], re.S) if fr is not None else None
    if not m:
        return {}
    return {"/" + n.decode("latin-1"): int(num) for n, num in re.findall(rb"/([^\s/<>\[\]]+)\s+(\d+)\s+\d+\s+R", m.group(1))}


def _decode(b: bytes, font: tuple[int, dict]) -> str:
    width, cm = font
    if width == 2:
        return "".join(cm.get((b[i] << 8) | b[i + 1], "") for i in range(0, len(b) - 1, 2))
    if cm:
        return "".join(cm.get(c) or bytes([c]).decode("cp1252", "replace") for c in b)
    return b.decode("cp1252", "replace")


def extract(data: bytes) -> list[tuple[int, float, float, str]]:
    """Text runs as (page number from 1, y, x, text), in content order. y grows upwards (PDF space)."""
    if not data.startswith(b"%PDF"):
        return []
    objs = objects(data)
    fonts: dict[int, tuple[int, dict]] = {}

    def font(num: int | None) -> tuple[int, dict]:
        if num is None:
            return (1, {})
        if num not in fonts:
            body = objs.get(num, (b"", None))[0]
            two = b"Identity-H" in body or b"Identity-V" in body or b"/Type0" in body
            tu = _ref(body, b"ToUnicode")
            fonts[num] = (2 if two else 1, cmap(objs[tu][1] or b"") if tu in objs and objs[tu][1] else {})
        return fonts[num]

    pages = [n for n, (b, _) in sorted(objs.items()) if re.search(rb"/Type\s*/Page(?![s\w])", b)]
    items: list[tuple[int, float, float, str]] = []
    for page_no, pn in enumerate(pages, 1):
        body = objs[pn][0]
        fmap = _font_map(objs, body)
        cm = re.search(rb"/Contents\s*(\[[^\]]*\]|\d+\s+\d+\s+R)", body)
        nums = [int(x) for x in re.findall(rb"(\d+)\s+\d+\s+R", cm.group(1))] if cm else []
        content = b"\n".join(objs[n][1] or b"" for n in nums if n in objs)
        cur = (1, {})
        lx = ly = tx = ty = lead = 0.0
        for op, a in ops(content):
            if op == "BT":
                lx = ly = tx = ty = 0.0
            elif op == "Tf" and a and isinstance(a[0], str):
                cur = font(fmap.get(a[0]))
            elif op == "Tm" and len(a) >= 6 and all(isinstance(x, float) for x in a[-6:]):
                lx, ly = a[-2], a[-1]
                tx, ty = lx, ly
            elif op in ("Td", "TD") and len(a) >= 2 and all(isinstance(x, float) for x in a[-2:]):
                lx, ly = lx + a[-2], ly + a[-1]
                tx, ty = lx, ly
                if op == "TD":
                    lead = -a[-1]
            elif op == "TL" and a and isinstance(a[-1], float):
                lead = a[-1]
            elif op in ("T*", "'", '"'):
                ly -= lead
                tx, ty = lx, ly
            if op in ("Tj", "'", '"', "TJ") and a:
                seq = a[-1] if isinstance(a[-1], list) else [a[-1]]
                txt = "".join(_decode(p, cur) if isinstance(p, (bytes, bytearray)) else (" " if isinstance(p, float) and p < -200 else "")
                              for p in seq)
                if txt.strip():
                    items.append((page_no, round(ty, 1), round(tx, 1), txt))
    return items


def lines(items: list[tuple[int, float, float, str]], tol: float = 2.0) -> list[str]:
    """Runs grouped into text lines (same page, y within `tol`), top to bottom, left to right."""
    rows: list[tuple[int, float, list]] = []
    for p, y, x, t in sorted(items, key=lambda r: (r[0], -r[1], r[2])):
        if rows and rows[-1][0] == p and abs(rows[-1][1] - y) <= tol:
            rows[-1][2].append((x, t))
        else:
            rows.append((p, y, [(x, t)]))
    return [" ".join(t.strip() for _, t in sorted(parts)) for _, _, parts in rows]
