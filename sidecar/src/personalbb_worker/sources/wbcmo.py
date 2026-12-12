"""World Bank Commodity Markets Outlook: the price forecast table (keyless PDF, April and October).

The research page https://www.worldbank.org/en/research/commodity-markets links the newest
CMO-<Month>-<Year>-Forecasts.pdf. Its table lists, per commodity (nominal US dollars) and index (2010 = 100): two
years of actuals and three of forecasts, the percent change of each forecast year on the year before, and the previous
round's forecasts for two years. The PDF's positioned text is read with pdftext.py: a row is a name, an optional unit
and ten numbers in column order ("…" = not available). Attribution: World Bank, CC BY 4.0.
"""
import re

from .. import pdftext
from ..kvcache import cached
from ..net import SourceError, cached_file, get_bytes

SOURCE = "World Bank (CMO)"
PAGE = "https://www.worldbank.org/en/research/commodity-markets"
TTL = 7 * 86400
_LINK = re.compile(r"https://thedocs\.worldbank\.org/[^\"'\s<>]+/CMO-([A-Za-z]+)-(\d{4})-Forecasts\.pdf")
_MONTHS = {m: i + 1 for i, m in enumerate(("january", "february", "march", "april", "may", "june", "july", "august",
                                           "september", "october", "november", "december"))}
_NUMBER = re.compile(r"^-?\d[\d,]*(\.\d+)?$")
_BLANK = re.compile(r"^(…|\.\.\.|\.\.|--?)$")
_YEAR = re.compile(r"^(20\d\d)f?$")
_UNIT = re.compile(r"^(\$|US\$)/|^\$$")
INDEXES = "Indexes (2010 = 100)"
# the price table's groups, in reading order (the PDF splits them over two pages)
GROUPS = ("Energy", "Beverages", "Oils and meals", "Grains", "Other food", "Timber", "Other raw materials", "Fertilizers",
          "Metals and minerals", "Precious metals", INDEXES)


def latest_link(page: str) -> tuple[str, str] | None:
    """(url, "October 2026") of the newest forecast PDF linked from the research page."""
    found = [((int(m.group(2)), _MONTHS.get(m.group(1).lower(), 0)), m.group(0), f"{m.group(1)} {m.group(2)}")
             for m in _LINK.finditer(page)]
    if not found:
        return None
    _, url, label = max(found)
    return url, label


def _lines(runs: list) -> list[list[str]]:
    """Positioned runs (page, y, x, text) → the text cells of each visual line, top to bottom."""
    lines: dict[tuple[int, int], list] = {}
    for page, y, x, text in runs:
        if text.strip():
            lines.setdefault((page, round(y)), []).append((x, text.strip()))
    return [[t for _, t in sorted(lines[k])] for k in sorted(lines, key=lambda k: (k[0], -k[1]))]


def parse_runs(runs: list) -> dict:
    """{"years": [...5], "prev_years": [...2], "previous": "April 2026" | None,
        "rows": [{name, unit, group, kind: price|index, values: {year: v}, chg: {year: %}, prev: {year: v}}]}."""
    lines = _lines(runs)
    years: list[str] = []
    prev_years: list[str] = []
    for cells in lines:
        if cells and cells[0].startswith("Commodity") and "Unit" in cells:
            found = [m.group(1) for c in cells if (m := _YEAR.match(c))]
            if len(found) == 10:
                years, prev_years = found[:5], found[8:]
                break
    if not years:
        raise SourceError(SOURCE, "cabeçalho da tabela não reconhecido / table header not recognised")
    rows, seen, group = [], set(), None
    for cells in lines:
        first = next((i for i, c in enumerate(cells) if _NUMBER.match(c) or _BLANK.match(c)), None)
        if first is None:
            text = " ".join(cells).strip()
            if 2 < len(text) < 40 and not any(ch.isdigit() for ch in text):
                group = text
            continue
        numbers = cells[first:]
        if first == 0 or len(numbers) != 10 or not all(_NUMBER.match(c) or _BLANK.match(c) for c in numbers):
            continue
        labels = cells[:first]
        unit = next((c for c in labels if _UNIT.match(c)), None)
        name = " ".join(c for c in labels if c != unit).strip()
        if not name:
            continue
        values = [None if _BLANK.match(c) else float(c.replace(",", "")) for c in numbers]
        key = (name, unit)
        if key in seen:
            continue
        seen.add(key)
        rows.append({"name": name, "unit": unit, "group": group if unit else INDEXES, "kind": "price" if unit else "index",
                     "values": dict(zip(years, values[:5])), "chg": dict(zip(years[2:], values[5:8])),
                     "prev": dict(zip(prev_years, values[8:]))})
    if len(rows) < 30:
        raise SourceError(SOURCE, f"só {len(rows)} linhas reconhecidas / only {len(rows)} rows recognised")
    rows.sort(key=lambda r: GROUPS.index(r["group"]) if r["group"] in GROUPS else len(GROUPS))  # stable
    notes = " ".join(" ".join(c) for c in lines)
    previous = re.search(r"(January|April|July|October) (20\d\d) forecasts\s*\(prices\)", notes)
    if not previous:
        rounds = re.findall(r"(January|April|July|October) (20\d\d) forecasts", notes)
        previous_label = " ".join(rounds[-1]) if len(rounds) > 1 else None
    else:
        previous_label = f"{previous.group(1)} {previous.group(2)}"
    return {"years": years, "forecast_years": years[2:], "prev_years": prev_years, "previous": previous_label, "rows": rows}


def forecasts() -> tuple[dict, str, bool]:
    def fetch():
        page = get_bytes(PAGE, SOURCE, timeout=40).decode("utf-8", "replace")
        link = latest_link(page)
        if not link:
            raise SourceError(SOURCE, "link das projeções não encontrado / forecast link not found")
        url, label = link
        path, _ = cached_file(url, SOURCE, url.rsplit("/", 1)[-1], TTL)
        try:
            runs = pdftext.extract(path.read_bytes())
        except (ValueError, KeyError, IndexError) as e:
            raise SourceError(SOURCE, f"PDF ilegível ({type(e).__name__}) / PDF unreadable ({type(e).__name__})") from None
        return {**parse_runs(runs), "url": url, "release": label}

    return cached("cpfc:wbcmo", TTL, fetch)
