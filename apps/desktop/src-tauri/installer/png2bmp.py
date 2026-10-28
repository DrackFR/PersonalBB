"""Convert an 8-bit RGB/RGBA PNG (as Chrome's headless screenshots produce) into a 24-bit BMP for the NSIS
installer (header 150x57, sidebar 164x314). Standard library only; alpha is composited over black."""

import struct
import sys
import zlib


def read_png(path: str) -> tuple[int, int, list[bytes]]:
    data = open(path, "rb").read()
    assert data[:8] == b"\x89PNG\r\n\x1a\n", "not a PNG"
    pos, idat, w = 8, b"", 0
    while pos < len(data):
        n = struct.unpack(">I", data[pos:pos + 4])[0]
        kind, body = data[pos + 4:pos + 8], data[pos + 8:pos + 8 + n]
        pos += 12 + n
        if kind == b"IHDR":
            w, h, depth, ctype, _, _, interlace = struct.unpack(">IIBBBBB", body)
            assert depth == 8 and ctype in (2, 6) and interlace == 0, "unsupported PNG"
            bpp = 4 if ctype == 6 else 3
        elif kind == b"IDAT":
            idat += body
    raw = zlib.decompress(idat)
    stride = w * bpp
    rows, prev, i = [], bytearray(stride), 0
    for _ in range(h):
        f = raw[i]
        line = bytearray(raw[i + 1:i + 1 + stride])
        i += 1 + stride
        for x in range(stride):
            a = line[x - bpp] if x >= bpp else 0
            b = prev[x]
            c = prev[x - bpp] if x >= bpp else 0
            if f == 1:
                line[x] = (line[x] + a) & 255
            elif f == 2:
                line[x] = (line[x] + b) & 255
            elif f == 3:
                line[x] = (line[x] + (a + b) // 2) & 255
            elif f == 4:
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                line[x] = (line[x] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        rows.append(bytes(line))
        prev = line
    out = []
    for r in rows:
        px = bytearray()
        for x in range(w):
            p = r[x * bpp:(x + 1) * bpp]
            al = p[3] / 255 if bpp == 4 else 1
            px += bytes(int(ch * al) for ch in p[:3])
        out.append(bytes(px))
    return w, h, out


def write_bmp(path: str, w: int, h: int, rows: list[bytes]) -> None:
    pad = (4 - (w * 3) % 4) % 4
    body = b"".join(bytes(v for x in range(w) for v in (r[x * 3 + 2], r[x * 3 + 1], r[x * 3])) + b"\0" * pad for r in reversed(rows))
    header = struct.pack("<2sIHHI", b"BM", 54 + len(body), 0, 0, 54)
    info = struct.pack("<IiiHHIIiiII", 40, w, h, 1, 24, 0, len(body), 2835, 2835, 0, 0)
    open(path, "wb").write(header + info + body)


if __name__ == "__main__":
    w, h, rows = read_png(sys.argv[1])
    write_bmp(sys.argv[2], w, h, rows)
    print(f"{sys.argv[2]}: {w}x{h}")
