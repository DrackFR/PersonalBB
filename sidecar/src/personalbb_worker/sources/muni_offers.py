"""A municipal bond dealer's public offering list: FMSbonds, Inc. (member FINRA/SIPC).

The dealer's "Bond Offerings" page is served without a login by its trading platform and has a printable version with
the whole list in one page: state, Moody's and S&P ratings, quantity, description, coupon, maturity, pre-refunded /
escrowed / AMT mark, yield to maturity, worst-case yield (with a put / call mark) and price (checked live 2026-12-12:
214 bonds). No CUSIP is printed. The platform publishes no robots.txt and the pages carry no terms about automated
reading; the copyright is the dealer's ("All Rights Reserved"), so this is for personal viewing: one request for the
whole list, kept 6 hours, shown with the dealer's name and a link, not redistributed. Offerings are subject to prior
sale: the price to deal on is the dealer's.

This is one dealer. Aggregated dealer inventory (MarketAxess, TMC, ICE Bonds, Bloomberg) needs an account or a
licence."""

import re
from datetime import date
from html import unescape

from .. import config
from ..kvcache import cached
from ..net import SourceError, get_bytes, now_iso

SOURCE = "FMSbonds"
BASE = "https://fmbnd.investor.trading2.fast-trade.com/fmsbonds/bondsearch.do?bondfinder=all&listOfferings.x=true"
URL = BASE + "&printableVersion=on"
PAGE = BASE
TTL = 6 * 3600
KEY = "muni:offers"
_ROW = re.compile(r"(?is)<tr[^>]*>((?:(?!<tr[ >]).)*?bondorder\.do.*?)</tr>")
_CELL = re.compile(r"(?is)<td[^>]*>(.*?)</td>")


def _text(cell: str) -> str:
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", cell))).strip()


def _num(s: str) -> float | None:
    try:
        return float(s.replace(",", ""))
    except ValueError:
        return None


def _day(s: str) -> str | None:
    m = re.fullmatch(r"(\d{2})/(\d{2})/(\d{4})", s)
    try:
        return date(int(m.group(3)), int(m.group(1)), int(m.group(2))).isoformat() if m else None
    except ValueError:
        return None


def parse(page: str) -> list[dict]:
    """The offerings of the printable list: 13 cells a row (state, Moody's, S&P, quantity, mark, description, coupon,
    maturity, PRE / ETM / AMT, yield to maturity, worst-case yield, P / C, price)."""
    out = []
    for row in _ROW.findall(page):
        cells = [_text(c) for c in _CELL.findall(row)]
        if len(cells) != 13:
            continue
        state, moodys, sp, qty, _, description, coupon, maturity, mark, ytm, wcy, to, price = cells
        if not description or _num(price) is None:
            continue
        out.append({"state": state, "moodys": moodys or None, "sp": sp or None, "qty": _num(qty), "description": description,
                    "coupon": _num(coupon), "maturity": _day(maturity), "mark": mark or None, "ytm": _num(ytm), "wcy": _num(wcy),
                    "to": to or None, "price": _num(price)})
    if not out:
        raise SourceError(SOURCE, "formato da lista de ofertas mudou (ou a lista está vazia) / offering list format changed (or the list is empty)")
    return out


def _fixture() -> list[dict]:
    y = date.today().year
    rows = [("FL", None, "AA", 50, "SAMPLE HOUSING FIN CORP", 4.0, y + 8, None, 3.9, 3.9, None, 100.8),
            ("TX", "Aa2", "AA+", 25, "SAMPLE INDEP SCH DIST", 5.0, y + 15, None, 4.3, 3.8, "C", 107.2),
            ("CA", "A1", None, 100, "SAMPLE REDEV AGENCY", 5.25, y + 25, "AMT", 5.2, 5.2, None, 100.5),
            ("FL", None, None, 70, "SAMPLE COMMUNITY DEV DIST", 4.5, y + 5, None, 4.9, 4.9, None, 98.2)]
    return [{"state": s, "moodys": m, "sp": p, "qty": float(q), "description": d, "coupon": c,
             "maturity": date(yy, 7, 1).isoformat(), "mark": k, "ytm": a, "wcy": w, "to": t, "price": pr}
            for s, m, p, q, d, c, yy, k, a, w, t, pr in rows]


def offers() -> tuple[list[dict], str, bool]:
    if config.MODE == "fixtures":
        return _fixture(), now_iso(), False
    return cached(KEY, TTL, lambda: parse(get_bytes(URL, SOURCE, timeout=60).decode("utf-8", "replace")))


def test() -> str:
    rows, _, _ = offers()
    return f"{len(rows)} offerings"
