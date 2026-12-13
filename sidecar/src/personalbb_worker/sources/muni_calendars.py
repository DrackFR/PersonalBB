"""Upcoming municipal bond sales outside California, from pages that publish their own calendar (checked live
2026-12-12). California's official register is in muni_debt.py.

- Ehlers (municipal advisor; mostly Minnesota and Wisconsin), "Upcoming Client Sale Dates": competitive sales of its
  clients. robots.txt allows everything, Crawl-delay 10.
- Fiscal Advisors & Marketing (municipal advisor, New York), "Bond & Note Sales": competitive sales of its clients.
  robots.txt allows the page.
- City of Philadelphia, investor information, "Bond calendar": the city's own planned sales, by month.

This is not the national calendar. Left out on purpose: MSRB EMMA (refuses automated clients); the Grant Street,
BondLink and Ipreo / Parity calendars (terms forbid robots or need a login); Bernardi Securities (terms forbid
copying); Oregon's bond calendar (the host does not answer from outside); Kentucky's (blocks the request).

Every function returns (data, ingested_at, stale) from the cache; in fixtures mode a small deterministic set."""

import html
import re
from datetime import date, datetime, timedelta

from .. import config, net
from ..kvcache import cached
from ..net import SourceError, now_iso

UA = {"User-Agent": "PersonalBB/1.0 (desktop research app)"}
TTL = 6 * 3600

EHLERS = "Ehlers"
FISCAL = "Fiscal Advisors"
PHILA = "City of Philadelphia"
PAGES = {
    EHLERS: "https://www.ehlers-inc.com/bond-sales/",
    FISCAL: "https://www.fiscaladvisors.com/bond-and-note-sales/",
    PHILA: "https://www.phila.gov/programs/investor-information/bond-calendar/",
}
net.MIN_INTERVAL.setdefault(EHLERS, 10.0)

_STATES = {"Colorado": "CO", "Illinois": "IL", "Indiana": "IN", "Iowa": "IA", "Kansas": "KS", "Michigan": "MI",
           "Minnesota": "MN", "Missouri": "MO", "Nebraska": "NE", "New York": "NY", "North Dakota": "ND", "Ohio": "OH",
           "South Dakota": "SD", "Texas": "TX", "Wisconsin": "WI"}
_MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
           "November", "December")


def fixture_mode() -> bool:
    return config.MODE == "fixtures"


def _text(fragment: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", fragment or ""))).strip()


def _money(s: str) -> float | None:
    """"$5,193,970" → 5193970.0; a zero or missing amount is None."""
    m = re.search(r"\$\s*([\d,]+(?:\.\d+)?)", s or "")
    v = float(m.group(1).replace(",", "")) if m else 0.0
    return v or None


def _day(s: str) -> str | None:
    m = re.search(rf"\b({'|'.join(_MONTHS)})\s+(\d{{1,2}}),?\s+(20\d\d)", s or "")
    if not m:
        return None
    try:
        return datetime.strptime(f"{m.group(1)} {m.group(2)} {m.group(3)}", "%B %d %Y").date().isoformat()
    except ValueError:
        return None


def _row(source: str, state: str | None, issuer: str, issue: str, principal, sale_date, sale_type, url, month=None) -> dict:
    return {"source": source, "state": state, "issuer": issuer, "issue": issue, "principal": principal,
            "sale_date": sale_date, "sale_month": month, "sale_type": sale_type, "debt_type": None, "tax_status": None,
            "underwriter": None, "county": None, "url": url or PAGES[source]}


def parse_ehlers(page: str) -> list[dict]:
    start = page.find("Upcoming Client Sale Dates")
    if start < 0:
        raise SourceError(EHLERS, "página em formato inesperado / unexpected page")
    end = page.find("Client Bond Issuance Results", start)
    out = []
    for card in page[start:end if end > 0 else None].split('class="bond-card__tag-label">')[1:]:
        issuer = _text(card.split("</span>", 1)[0])
        title = re.search(r'class="bond-card__title">([\s\S]*?)</h3>', card)
        head = _text(title.group(1)) if title else ""
        day = _day(_text(card.split("Sale Date", 1)[-1])) if "Sale Date" in card else None
        if not issuer or not day:
            continue
        name, _, state = issuer.rpartition(", ")
        pos = re.search(r'href="([^"]+\.pdf)"', card)
        out.append(_row(EHLERS, _STATES.get(state), name if _STATES.get(state) else issuer,
                        re.sub(r"^\$[\d,.]+\s*", "", head), _money(head), day, "Competitive",
                        pos.group(1) if pos else None))
    return out


def parse_fiscal(page: str) -> list[dict]:
    if "Sale/Pricing Date" not in page and "Bond &amp; Note Sales" not in page:
        raise SourceError(FISCAL, "página em formato inesperado / unexpected page")
    out = []
    for block in page.split('<div class="result">')[1:]:
        name = re.search(r"<h3>([\s\S]*?)</h3>", block)
        kind = re.search(r"Type of Issue:</strong>([\s\S]*?)</span>", block)
        amount = re.search(r"Amount:</strong>([\s\S]*?)</span>", block)
        day = re.search(r"Sale/Pricing Date:</strong>([\s\S]*?)</span>", block)
        day = _day(_text(day.group(1))) if day else None
        if not name or not day:
            continue
        method = re.search(r"Sale Method</th>\s*<td[^>]*>([\s\S]*?)</td>", block)
        doc = re.search(r'href="(/assets/[^"]+\.pdf)"', block)
        out.append(_row(FISCAL, "NY", _text(name.group(1)), _text(kind.group(1)) if kind else "",
                        _money(_text(amount.group(1))) if amount else None, day,
                        _text(method.group(1)) if method else None,
                        "https://www.fiscaladvisors.com" + doc.group(1) if doc else None))
    return out


def parse_phila(page: str) -> list[dict]:
    m = re.search(r"<h3[^>]*>\s*Upcoming sales\s*</h3>\s*(<table[\s\S]*?</table>)", page)
    if not m:
        raise SourceError(PHILA, "página em formato inesperado / unexpected page")
    out = []
    for tr in re.findall(r"<tr[^>]*>([\s\S]*?)</tr>", m.group(1)):
        cells = [_text(c) for c in re.findall(r"<td[^>]*>([\s\S]*?)</td>", tr)]
        if len(cells) < 4 or not cells[0]:
            continue
        issue, par, when = cells[0], cells[1], cells[3]
        day = _day(when)
        month = re.search(rf"\b({'|'.join(_MONTHS)})\s+(20\d\d)", when)
        out.append(_row(PHILA, "PA", "City of Philadelphia", issue, _money(par), day, None, None,
                        day[:7] if day else (f"{month.group(2)}-{_MONTHS.index(month.group(1)) + 1:02d}" if month else None)))
    return out


PARSERS = {EHLERS: parse_ehlers, FISCAL: parse_fiscal, PHILA: parse_phila}


def _fixture(source: str) -> list[dict]:
    day = (date.today() + timedelta(days=9)).isoformat()
    return {EHLERS: [_row(EHLERS, "MN", "City of Sample", "General Obligation Bonds, Series 2027A", 9.5e6, day, "Competitive", None)],
            FISCAL: [_row(FISCAL, "NY", "Sample Central School District", "Bond Anticipation Notes", 5e6, day, "Competitive", None)],
            PHILA: [_row(PHILA, "PA", "City of Philadelphia", "Sample Water Revenue Bonds", 500e6, None, None, None,
                         date.today().isoformat()[:7])]}[source]


def upcoming(source: str) -> tuple[dict, str, bool]:
    """{"rows"} of one publisher's calendar, cached."""
    if fixture_mode():
        return {"rows": _fixture(source)}, now_iso(), False

    def fetch():
        raw = net.get_bytes(PAGES[source], source, timeout=40, headers=UA)
        return {"rows": PARSERS[source](raw.decode("utf-8", errors="replace"))}
    return cached(f"muni:calendar:{source.split()[0].lower()}", TTL, fetch)


def test() -> str:
    return f"{len(upcoming(EHLERS)[0]['rows'])} vendas / sales (Ehlers)"
