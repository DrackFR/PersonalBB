"""GICS sector and sub-industry of the S&P 500 members, from Wikipedia's "List of S&P 500 companies" (the
constituents table, read as wikitext through the MediaWiki parse API; CC BY-SA, community-maintained).

S&P / MSCI publish GICS only to licensees; this table is the free copy every open project uses. It follows index
changes within days, so a member added this week may be missing (the caller then falls back to a coarser
classification). The table's columns are Symbol, Security, GICS Sector, GICS Sub-Industry, HQ, Date added, CIK,
Founded; the parser finds the columns by their header text, so a reordering does not break it, and raises
SourceError when the header or the rows no longer look like that.
"""

import re
import urllib.parse

from ..net import SourceError, get_json

SOURCE = "Wikipedia"
PAGE = "List_of_S&P_500_companies"
API = "https://en.wikipedia.org/w/api.php"
URL = "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies"

_SYMBOL = re.compile(r"\{\{\s*[A-Za-z]*Symbol\s*\|\s*([^}|]+?)\s*[}|]")
_LINK = re.compile(r"\[\[(?:[^\]|]*\|)?([^\]]+)\]\]")
_REF = re.compile(r"<ref[^>]*/>|<ref[^>]*>.*?</ref>", re.S)


def url() -> str:
    q = {"action": "parse", "page": PAGE, "prop": "wikitext", "format": "json", "formatversion": "2"}
    return f"{API}?{urllib.parse.urlencode(q)}"


def _clean(cell: str) -> str:
    s = _REF.sub("", cell)
    s = _LINK.sub(r"\1", s)
    s = re.sub(r"\{\{[^}]*\}\}", "", s).replace("'''", "").replace("''", "")
    return " ".join(s.split())


def _cells(block: str) -> list[str]:
    """Cells of one row ('|| a\\n|| b' or '| a || b'); the leading '|' of each line starts a cell."""
    out: list[str] = []
    for line in block.split("\n"):
        line = line.strip()
        if not line.startswith(("|", "!")) or line.startswith(("|-", "|}", "{|")):
            continue
        out.extend(re.split(r"\|\||!!", line.lstrip("|!")))
    return [c.strip() for c in out]


def parse(payload) -> dict[str, dict]:
    """{ticker: {"name", "sector", "sub"}} from the API answer; SourceError when the table changed shape."""
    text = ((payload or {}).get("parse") or {}).get("wikitext") if isinstance(payload, dict) else None
    if not isinstance(text, str):
        raise SourceError(SOURCE, "resposta sem wikitext (a página mudou?) / response has no wikitext (did the page change?)")
    start = text.find('id="constituents"')
    if start < 0:
        raise SourceError(SOURCE, "tabela de constituintes não encontrada / constituents table not found")
    start = text.rfind("{|", 0, start)
    end = text.find("\n|}", start)
    rows = text[start:end if end > 0 else len(text)].split("\n|-")
    head = None
    out: dict[str, dict] = {}
    for block in rows[1:]:
        if head is None:
            names = [_clean(c).lower() for c in _cells(block)]
            if any("symbol" in n for n in names):
                head = names
                continue
        if head is None:
            continue
        cells = _cells(block)
        if len(cells) < len(head) - 1:
            continue
        col = lambda key: next((i for i, n in enumerate(head) if key in n), None)  # noqa: E731
        i_sym, i_sec, i_gs, i_sub = col("symbol"), col("security"), col("sector"), col("sub-industry")
        if None in (i_sym, i_gs, i_sub) or max(i_sym, i_gs, i_sub) >= len(cells):
            continue
        m = _SYMBOL.search(cells[i_sym])
        sym = (m.group(1) if m else _clean(cells[i_sym])).strip().upper()
        if not sym:
            continue
        out[sym] = {"name": _clean(cells[i_sec]) if i_sec is not None and i_sec < len(cells) else sym,
                    "sector": _clean(cells[i_gs]), "sub": _clean(cells[i_sub])}
    if head is None:
        raise SourceError(SOURCE, "cabeçalho da tabela de constituintes mudou / constituents table header changed")
    if len(out) < 400:
        raise SourceError(SOURCE, f"tabela de constituintes com só {len(out)} linhas (a página mudou?) / constituents table has only {len(out)} rows (did the page change?)")
    return out


def fetch() -> dict[str, dict]:
    return parse(get_json(url(), SOURCE, timeout=30))
