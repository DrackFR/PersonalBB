"""The Fed's Summary of Economic Projections (federalreserve.gov/monetarypolicy/fomcprojtabl<day>.htm, keyless).

Two tables of the page are read: Table 1 (median, central tendency and range of the participants' projections for GDP,
unemployment, PCE and core PCE inflation and the federal funds rate, with the previous round's figures) and the "dot
plot" table behind Figure 2 (how many participants put the year-end policy rate at each level). A published round
does not change, so a parsed page is cached for 30 days under its URL.
"""
import re
from html.parser import HTMLParser

from ..kvcache import cached
from ..net import SourceError, get_bytes
from . import fedfeeds

SOURCE = "Federal Reserve"
TTL = 30 * 86400
_PREVIOUS = re.compile(r"^(March|June|September|December) projection", re.I)


class _Tables(HTMLParser):
    """Every <table> of a page as a list of rows of cell texts (footnote marks dropped)."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tables: list[list[list[str]]] = []
        self._row: list[str] | None = None
        self._cell: list[str] | None = None
        self._depth = 0
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self._depth += 1
            if self._depth == 1:
                self.tables.append([])
        elif tag == "tr" and self._depth:
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            self._cell = []
        elif tag == "sup":
            self._skip += 1

    def handle_endtag(self, tag):
        if tag == "table" and self._depth:
            self._depth -= 1
        elif tag == "tr" and self._row is not None:
            if self._row:
                self.tables[-1].append(self._row)
            self._row = None
        elif tag in ("td", "th") and self._cell is not None:
            self._row.append(re.sub(r"\s+", " ", "".join(self._cell)).strip())
            self._cell = None
        elif tag == "sup" and self._skip:
            self._skip -= 1

    def handle_data(self, data):
        if self._cell is not None and not self._skip:
            self._cell.append(data)


def tables(page: str) -> list[list[list[str]]]:
    p = _Tables()
    p.feed(page)
    return p.tables


def _value(text: str) -> float | None:
    try:
        return float(text)
    except ValueError:
        return None


def parse_table1(found: list[list[list[str]]]) -> dict | None:
    """{"years": [...], "variables": [{name, median, central, range, previous_label, previous}]} (percent; central
    tendency and range stay as published text such as "2.8–2.9"; a blank cell is None)."""
    for rows in found:
        if not any(r and r[0].startswith("Change in real GDP") for r in rows):
            continue
        header = next((r for r in rows if len(r) >= 3 and re.match(r"20\d\d$", r[0])), None)
        if not header:
            continue
        n = len(header) // 3
        years = header[:n]
        out: list[dict] = []
        for r in rows:
            if len(r) < 1 + n or r is header:
                continue
            name, cells = r[0], r[1:]
            prev = _PREVIOUS.match(name)
            med = [_value(c) for c in cells[:n]]
            if prev:
                if out:
                    out[-1]["previous_label"], out[-1]["previous"] = prev.group(1), med
                continue
            if all(v is None for v in med):
                continue
            text = lambda part: [c if c.strip() else None for c in part] + [None] * (n - len(part))
            out.append({"name": name.rstrip(" 0123456789"), "median": med, "central": text(cells[n:2 * n]),
                        "range": text(cells[2 * n:3 * n]), "previous_label": None, "previous": None})
        if out:
            return {"years": years, "variables": out}
    return None


def parse_dots(found: list[list[list[str]]]) -> dict | None:
    """{"years": [...], "rows": [{"rate": 4.125, "counts": [3, None, …]}]} highest rate first, empty levels dropped."""
    for rows in found:
        if not rows or not rows[0] or "Midpoint of target range" not in rows[0][0]:
            continue
        years = rows[0][1:]
        out = []
        for r in rows[1:]:
            rate = _value(r[0])
            if rate is None:
                continue
            counts = [None if _value(c) is None else int(_value(c)) for c in r[1:1 + len(years)]]
            if any(counts):
                out.append({"rate": rate, "counts": counts})
        if out:
            return {"years": years, "rows": sorted(out, key=lambda x: -x["rate"])}
    return None


def dot_median(dots: dict, i: int) -> float | None:
    """The median participant's rate for column i of parse_dots (None without any dot)."""
    values = sorted(v for r in dots["rows"] for v in [r["rate"]] * (r["counts"][i] or 0))
    if not values:
        return None
    mid = len(values) // 2
    return values[mid] if len(values) % 2 else round((values[mid - 1] + values[mid]) / 2, 4)


def parse(page: str) -> dict:
    found = tables(page)
    table1, dots = parse_table1(found), parse_dots(found)
    if not table1 and not dots:
        raise SourceError(SOURCE, "projeções sem tabelas reconhecíveis / projections page without recognisable tables")
    return {"table": table1, "dots": dots}


def projections(url: str) -> tuple[dict, str, bool]:
    if not url.startswith("https://www.federalreserve.gov/monetarypolicy/fomcprojtabl"):
        raise ValueError("URL de projeções inválida / invalid projections URL")
    return cached(f"foms:sep:{url.rsplit('/', 1)[-1]}", TTL,
                  lambda: parse(fedfeeds.decode(get_bytes(url, SOURCE, timeout=60))))
