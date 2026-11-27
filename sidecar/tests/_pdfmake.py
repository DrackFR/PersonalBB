"""A tiny stdlib PDF writer for synthetic test fixtures: pages of Helvetica text at given positions plus optional
straight lines (table rulings). Text is WinAnsi (latin-1), so Portuguese accents work. Not a general PDF library."""


def _esc(s: str) -> bytes:
    b = s.encode("cp1252", "replace")
    return b.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")


def page(texts=(), lines=(), size=10):
    """texts: [(x, y, str)] or [(x, y, str, size)]; lines: [(x1, y1, x2, y2)] in PDF points (origin bottom-left)."""
    ops = []
    for x1, y1, x2, y2 in lines:
        ops.append(f"0.5 w {x1} {y1} m {x2} {y2} l S".encode())
    for t in texts:
        x, y, s = t[:3]
        sz = t[3] if len(t) > 3 else size
        ops.append(b"BT /F1 " + str(sz).encode() + b" Tf " + f"{x} {y}".encode() + b" Td (" + _esc(s) + b") Tj ET")
    return b"\n".join(ops)


def table_page(x0, y0, cols, rows, row_h=16, ruled=True, title=None, extra=()):
    """A page with a table: cols = column widths, rows = [[cell…]…] (first row = header), drawn top-down from y0."""
    texts, lines = list(extra), []
    if title:
        texts.append((x0, y0 + 24, title, 12))
    xs = [x0]
    for w in cols:
        xs.append(xs[-1] + w)
    for i, row in enumerate(rows):
        y = y0 - i * row_h
        for j, cell in enumerate(row):
            texts.append((xs[j] + 3, y - row_h + 5, str(cell)))
    if ruled:
        for i in range(len(rows) + 1):
            y = y0 - i * row_h
            lines.append((xs[0], y, xs[-1], y))
        for x in xs:
            lines.append((x, y0, x, y0 - len(rows) * row_h))
    return page(texts, lines)


def pdf(pages) -> bytes:
    """A complete PDF from page content streams."""
    objs = []
    n = len(pages)
    kids = " ".join(f"{3 + 2 * i} 0 R" for i in range(n))
    objs.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objs.append(f"<< /Type /Pages /Kids [{kids}] /Count {n} >>".encode())
    font = 3 + 2 * n
    for i, content in enumerate(pages):
        objs.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 {font} 0 R >> >> "
                    f"/Contents {4 + 2 * i} 0 R >>".encode())
        objs.append(b"<< /Length " + str(len(content)).encode() + b" >>\nstream\n" + content + b"\nendstream")
    objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offs = []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += f"{i} 0 obj\n".encode() + o + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    for o in offs:
        out += f"{o:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)
