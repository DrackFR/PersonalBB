"""Sovereign long-term ratings of S&P, Fitch and Moody's, from two public compilations (checked 2026-11-25).

Wikipedia, "List of countries by credit rating" (wikitext, 225 KB, CC BY-SA): one table per agency with the rating, the
outlook, the date of the action and its reference. Edited by volunteers and late at times: every row carries its own date.

countryeconomy.com/ratings/<country>: the full history per agency (long-term foreign and local currency, outlook), one
page per country, read only when that country is opened. Personal use.

The agencies publish their own lists behind a sign-in; neither source is theirs and the screens say so.
"""

import html
import re
from datetime import datetime

from ..net import SourceError, get_bytes, get_json

WIKI, CE = "Wikipedia", "countryeconomy.com"
WIKI_URL = "https://en.wikipedia.org/w/api.php?action=parse&page=List_of_countries_by_credit_rating&prop=wikitext&format=json"
WIKI_PAGE = "https://en.wikipedia.org/wiki/List_of_countries_by_credit_rating"
CE_URL = "https://countryeconomy.com/ratings/{slug}"
AGENCIES = {"SP": "Standard & Poor's", "FITCH": "Fitch", "MOODYS": "Moody's"}
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}


def _clean(x: str) -> str:
    x = re.sub(r"<ref[^>]*/>|<ref.*?</ref>", "", x, flags=re.S)
    x = re.sub(r"<[^>]+>", "", x)
    x = re.sub(r"\[\[(?:[^|\]]*\|)?([^\]]*)\]\]", r"\1", x)
    return html.unescape(x).replace("−", "-").replace("–", "-").replace("\xa0", " ").strip()


def parse_date(x: str) -> str | None:
    m = re.search(r"\{\{date\|(\d{1,2})\.(\d{1,2})\.(\d{4})", x)
    if m:
        return f"{m.group(3)}-{int(m.group(2)):02d}-{int(m.group(1)):02d}"
    t = _clean(re.sub(r"\{\{[^{}]*\}\}", "", x))
    for fmt in ("%d %B %Y", "%B %d, %Y", "%d %b %Y", "%Y-%m-%d", "%B %Y"):
        try:
            return datetime.strptime(t, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def parse_table(text: str) -> dict[str, dict]:
    """One agency's section -> {country: {"rating", "outlook", "date", "ref"}}."""
    out: dict[str, dict] = {}
    for row in re.split(r"\n\|-", text):
        m = re.search(r"\{\{flag(?:country|icon)?\|([^}|]+)", row, re.I)
        r = re.search(r"\{\{Percentage bar\|(.*?)\}\}", row, re.S | re.I)
        if not m or not r:
            continue
        # Percentage bar|100|c=#ffcc66;|BB|color=black|width=50 -> the positional value after the number
        pos = [p for p in r.group(1).split("|") if "=" not in re.sub(r"<[^>]+>", "", p)]
        rating = _clean(pos[1]) if len(pos) > 1 else None
        cells = [c for c in re.split(r"\|\|", row[r.end():])]
        outlook = next((o for o in ("Positive", "Negative", "Stable", "Developing", "Evolving") if re.search(o, " ".join(cells[:2]))), None)
        if outlook is None and re.search(r"watch|review", " ".join(cells[:2]), re.I):
            outlook = "Watch"
        day = next((d for c in cells if (d := parse_date(re.sub(r"<ref.*", "", c, flags=re.S)))), None)
        ref = re.search(r"\|\s*url\s*=\s*(https?://[^\s|}]+)", row)
        country = m.group(1).strip()
        if rating and country not in out:
            out[country] = {"rating": rating, "outlook": outlook, "date": day, "ref": ref.group(1) if ref else None}
    return out


def parse_wiki(text: str) -> dict[str, dict[str, dict]]:
    """{agency: {country: row}}."""
    parts = re.split(r"\n==\s*([^=\n]+?)\s*==\s*\n", text)
    out: dict[str, dict] = {}
    for name, body in zip(parts[1::2], parts[2::2]):
        for k, label in AGENCIES.items():
            if name == label and k not in out:
                out[k] = parse_table(body)
    if not all(len(out.get(k, {})) > 20 for k in AGENCIES):
        raise SourceError(WIKI, "formato da lista de ratings mudou / ratings list format changed")
    return out


def wikipedia() -> dict[str, dict[str, dict]]:
    d = get_json(WIKI_URL, WIKI, timeout=40)
    try:
        return parse_wiki(d["parse"]["wikitext"]["*"])
    except (KeyError, TypeError) as e:
        raise SourceError(WIKI, "resposta sem o texto da página / answer without the page text") from e


_CELL = re.compile(r"<t[dh][^>]*>(.*?)</t[dh]>", re.S)


def parse_ce(page: str) -> dict[str, list[dict]]:
    """{agency: [{"date", "rating", "outlook"}] newest first} — long-term foreign currency."""
    out: dict[str, list[dict]] = {}
    for m in re.finditer(r'<table id="tb(\d)_\d+"[^>]*>(.*?)</table>', page, re.S):
        rows = []
        for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", m.group(2), re.S):
            cells = [re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", c))).strip() for c in _CELL.findall(tr)]
            if len(cells) < 2 or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", cells[0]):
                continue
            x = re.fullmatch(r"([A-Za-z0-9+\-]*)\s*(?:\(([^)]*)\))?", cells[1])
            if x and (x.group(1) or x.group(2)):
                rows.append({"date": cells[0], "rating": x.group(1) or None, "outlook": x.group(2) or None})
        # the caption after the table names the agency
        tail = page[m.end(): m.end() + 400] + m.group(2)
        name = next((k for k, w in (("MOODYS", "Moody"), ("SP", "S&amp;P"), ("SP", "S&P"), ("SP", "Standard"), ("FITCH", "Fitch")) if w in tail), None)
        key = name or {"0": "MOODYS", "1": "SP", "2": "FITCH"}.get(m.group(1))
        if rows and key:
            out[key] = rows
    return out


def countryeconomy(slug: str) -> dict[str, list[dict]]:
    if not re.fullmatch(r"[a-z\-]{2,40}", slug):
        raise ValueError(f"país inválido: {slug} / invalid country: {slug}")
    page = get_bytes(CE_URL.format(slug=slug), CE, timeout=30, headers=UA).decode("utf-8", "replace")
    out = parse_ce(page)
    if not out:
        raise SourceError(CE, "página sem histórico de ratings / page without rating history")
    return out
