"""US state general-obligation (issuer) ratings of S&P, Moody's and Fitch, from Wikipedia's "List of U.S. states by
credit rating" (wikitext via the MediaWiki API, keyless, CC BY-SA; checked 2026-12-12).

One row per state: S&P, Moody's, Fitch rating and the date of Fitch's last action, each cell citing the agency's or the
state treasurer's page. Volunteer-maintained and late at times; the agencies' own lists need a sign-in. Same approach
as sources/sovereign_ratings.py.
"""

import json
import re
from datetime import datetime

from .. import config, fixtures
from ..kvcache import cached
from ..net import SourceError, get_bytes

SOURCE = "Wikipedia"
URL = "https://en.wikipedia.org/w/api.php?action=parse&page=List_of_U.S._states_by_credit_rating&prop=wikitext&format=json"
PAGE = "https://en.wikipedia.org/wiki/List_of_U.S._states_by_credit_rating"
TTL = 24 * 3600
UA = {"User-Agent": "PersonalBB/1.0 (desktop research app)"}

SP_SCALE = ["AAA", "AA+", "AA", "AA-", "A+", "A", "A-", "BBB+", "BBB", "BBB-", "BB+", "BB", "BB-", "B+", "B", "B-", "CCC"]
MOODYS_SCALE = ["Aaa", "Aa1", "Aa2", "Aa3", "A1", "A2", "A3", "Baa1", "Baa2", "Baa3", "Ba1", "Ba2", "Ba3", "B1", "B2", "B3", "Caa1"]


def _strip(x: str) -> str:
    x = re.sub(r"<ref[^>]*/>|<ref.*?</ref>", "", x, flags=re.S)
    x = re.sub(r"\{\{\s*n/?a\s*\}\}", "", x, flags=re.I)
    x = re.sub(r"\{\{[^{}]*\}\}", "", x)
    x = re.sub(r"\[\[(?:[^|\]]*\|)?([^\]]*)\]\]", r"\1", x)
    x = re.sub(r"<[^>]+>", "", x)
    return x.replace("−", "-").replace("–", "-").replace("\xa0", " ").strip()


def _cell(line: str) -> str:
    """'| style="…" | AA' -> 'AA'; '| colspan="3" {{n/a}}' -> ''."""
    body = line[1:]
    m = re.match(r'^\s*(?:[a-z]+="[^"]*"\s*)+\|(.*)$', body)
    if m:
        body = m.group(1)
    elif re.match(r'^\s*(?:[a-z]+="[^"]*"\s*)+', body):
        body = re.sub(r'^\s*(?:[a-z]+="[^"]*"\s*)+', "", body)
    return _strip(body)


def score(rating: str | None, scale: list[str]) -> int | None:
    """Notches below the top (AAA / Aaa = 0)."""
    return scale.index(rating) if rating in scale else None


def _date(s: str) -> str | None:
    for fmt in ("%B %d, %Y", "%d %B %Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(s.strip(), fmt).date().isoformat()
        except ValueError:
            continue
    return None


def parse(wikitext: str) -> list[dict]:
    i = wikitext.find("{|")
    j = wikitext.find("\n|}", i)
    if i < 0:
        raise SourceError(SOURCE, "tabela de ratings não encontrada / ratings table not found")
    table = wikitext[i:j if j > 0 else None]
    out, seen = [], set()
    for blk in table.split("\n|-"):
        m = re.search(r'^!\s*scope="row"\s*\|(.*)$', blk, flags=re.M)
        if not m:
            continue
        state = _strip(m.group(1))
        if state in seen:
            continue
        seen.add(state)
        cells = []
        for line in blk[m.end():].split("\n"):
            if not line.startswith("|"):
                continue
            for part in re.split(r"\|\|", line):
                cells.append(_cell(part if part.startswith("|") else "|" + part))
        get = lambda k: cells[k] if len(cells) > k and cells[k] else None  # noqa: E731
        sp, moodys, fitch, fdate = get(0), get(1), get(3), get(4)
        out.append({"state": state, "sp": sp, "moodys": moodys, "fitch": fitch, "fitch_date": _date(fdate) if fdate else None,
                    "sp_notch": score(sp, SP_SCALE), "moodys_notch": score(moodys, MOODYS_SCALE),
                    "fitch_notch": score(fitch, SP_SCALE)})
    if len(out) < 3:
        raise SourceError(SOURCE, "tabela de ratings inesperada / unexpected ratings table")
    return out


FIXTURE_STATES = [("Alabama", "AA", "Aa1", "AA+"), ("California", "AA-", "Aa2", "AA"), ("Illinois", "A-", "A3", "A-"),
                  ("New Jersey", "A", "A1", "A+"), ("Texas", "AAA", "Aaa", "AAA"), ("Wyoming", "AA+", None, None)]


def ratings() -> dict:
    if config.MODE == "fixtures":
        rows = [{"state": s, "sp": a, "moodys": b, "fitch": c, "fitch_date": None, "sp_notch": score(a, SP_SCALE),
                 "moodys_notch": score(b, MOODYS_SCALE), "fitch_notch": score(c, SP_SCALE)} for s, a, b, c in FIXTURE_STATES]
        return {"rows": rows, "source": fixtures.SOURCE, "url": PAGE, "ingested_at": None, "stale": False, "fixture": True}

    def fetch():
        d = json.loads(get_bytes(URL, SOURCE, timeout=30, headers=UA))
        try:
            return parse(d["parse"]["wikitext"]["*"])
        except (KeyError, TypeError):
            raise SourceError(SOURCE, "resposta inesperada da API / unexpected API answer") from None
    rows, ing, stale = cached("muni:state_ratings", TTL, fetch)
    return {"rows": rows, "source": SOURCE, "url": PAGE, "ingested_at": ing, "stale": stale, "fixture": False}


def test() -> str:
    return f"{len(ratings()['rows'])} estados"
