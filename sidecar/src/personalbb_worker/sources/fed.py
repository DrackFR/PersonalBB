"""Federal Reserve FOMC meeting calendar (federalreserve.gov HTML page; no API).

Each year panel lists month/day pairs; "*" marks meetings with a Summary of Economic Projections. The
statement is released at 14:00 ET on the last day of the meeting."""

import re
from datetime import date

from ..net import get_bytes

SOURCE = "Federal Reserve"
URL = "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"
MONTHS = {m: i + 1 for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"))}
_PAIR = re.compile(r'fomc-meeting__month[^>]*>\s*<strong>([^<]+)</strong>.*?fomc-meeting__date[^>]*>([^<]+)<', re.S)


def _get() -> str:
    return get_bytes(URL, SOURCE).decode("utf-8", "replace")


def parse(page: str) -> list[dict]:
    """[{start, end, sep}] for every scheduled meeting on the page (unscheduled/notation entries skipped)."""
    heads = [(m.start(), int(m.group(1))) for m in re.finditer(r"(\d{4}) FOMC Meetings", page)]
    out = []
    for i, (pos, year) in enumerate(heads):
        seg = page[pos: heads[i + 1][0] if i + 1 < len(heads) else len(page)]
        for month, days in _PAIR.findall(seg):
            m = re.match(r"\s*(\d{1,2})\s*-\s*(\d{1,2})(\*?)", days)
            names = [MONTHS.get(x.strip()[:3].lower()) for x in month.split("/")]
            if not m or not names[0]:
                continue
            d1, d2 = int(m.group(1)), int(m.group(2))
            m1 = names[0]
            m2 = names[-1] if names[-1] and d2 < d1 else m1  # "Apr/May 30-1"
            out.append({"start": date(year, m1, d1).isoformat(), "end": date(year, m2, d2).isoformat(), "sep": m.group(3) == "*"})
    return sorted(out, key=lambda x: x["end"])


def meetings() -> list[dict]:
    return parse(_get())
