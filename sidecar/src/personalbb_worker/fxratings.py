"""CRPR and FXIP's rating box: sovereign ratings by currency, with the date of each action and its source.

GET /api/sovereign/ratings            every currency of the FX screens, the three agencies (Wikipedia's list)
GET /api/sovereign/ratings/<CCY>      one economy: the current row of each agency (the newer of the two sources, named) and
                                      the history (countryeconomy.com)
"""

from . import fxrates
from .kvcache import cached
from .net import SourceError, now_iso
from .sources import sovereign_ratings as R

# currency -> (name in Wikipedia's list, countryeconomy page)
COUNTRY = {"USD": ("United States", "usa"), "EUR": ("European Union", "european-union"), "JPY": ("Japan", "japan"), "GBP": ("United Kingdom", "uk"), "CAD": ("Canada", "canada"),
           "AUD": ("Australia", "australia"), "NZD": ("New Zealand", "new-zealand"), "CHF": ("Switzerland", "switzerland"), "DKK": ("Denmark", "denmark"), "NOK": ("Norway", "norway"),
           "SEK": ("Sweden", "sweden"), "CNY": ("China", "china"), "HKD": ("Hong Kong", "hong-kong"), "INR": ("India", "india"), "KRW": ("South Korea", "south-korea"),
           "SGD": ("Singapore", "singapore"), "TWD": ("Taiwan", "taiwan"), "THB": ("Thailand", "thailand"), "IDR": ("Indonesia", "indonesia"), "MYR": ("Malaysia", "malaysia"),
           "PHP": ("Philippines", "philippines"), "PLN": ("Poland", "poland"), "HUF": ("Hungary", "hungary"), "CZK": ("Czech Republic", "czech-republic"), "RON": ("Romania", "romania"),
           "TRY": ("Turkey", "turkey"), "ZAR": ("South Africa", "south-africa"), "ILS": ("Israel", "israel"), "SAR": ("Saudi Arabia", "saudi-arabia"), "AED": ("United Arab Emirates", "united-arab-emirates"),
           "BRL": ("Brazil", "brazil"), "MXN": ("Mexico", "mexico"), "CLP": ("Chile", "chile"), "COP": ("Colombia", "colombia"), "ARS": ("Argentina", "argentina")}
ALIAS = {"Czech Republic": ("Czechia",), "Turkey": ("Türkiye",), "South Korea": ("Korea",), "China": ("People's Republic of China",), "United States": ("United States of America",)}
MEMBERS = ["Germany", "France", "Italy", "Spain", "Netherlands", "Austria", "Belgium", "Finland", "Ireland", "Portugal", "Greece"]
ORDER = ["MOODYS", "SP", "FITCH"]
NAMES = {"MOODYS": "Moody's", "SP": "S&P", "FITCH": "Fitch"}
TTL, CE_TTL = 86400, 3 * 86400


def wiki() -> tuple[dict, str, bool]:
    return cached("fxr:ratings:wiki", TTL, R.wikipedia)


def find(table: dict, name: str) -> dict | None:
    for n in (name, *ALIAS.get(name, ())):
        if n in table:
            return table[n]
    return None


def current(tables: dict, ccy: str) -> list[dict]:
    """The three agencies' rows of a currency; one without an entry keeps its place, empty."""
    name = COUNTRY[ccy][0]
    out = []
    for a in ORDER:
        r = find(tables.get(a, {}), name)
        out.append({"agency": NAMES[a], "key": a, "rating": r and r["rating"], "outlook": r and r["outlook"], "date": r and r["date"], "ref": r and r["ref"], "source": R.WIKI if r else None})
    return out


def newer(row: dict, hist: list[dict]) -> dict:
    """The row of the history when it is newer than the list's, or the list has none."""
    h = next((x for x in hist if x["rating"]), None)
    if not h or (row["date"] and row["rating"] and row["date"] >= hist[0]["date"]):
        return row
    out = hist[0]["outlook"] if hist[0]["date"] >= h["date"] else h["outlook"]
    return {**row, "rating": h["rating"], "outlook": (out or "").title() or row["outlook"], "date": hist[0]["date"], "ref": None, "source": R.CE}


def h_all(q):
    tables, ing, stale = wiki()
    rows = [{"ccy": c, "country": n, "ratings": current(tables, c)} for c, (n, _) in COUNTRY.items()]
    return {"rows": rows, "source": R.WIKI, "url": R.WIKI_PAGE, "ingested_at": ing, "stale": stale}


def h_one(q, ccy):
    c = fxrates.check_ccy(ccy)
    errors: dict[str, str] = {}
    try:
        tables, ing, stale = wiki()
    except SourceError as e:
        tables, ing, stale = {}, None, False
        errors[R.WIKI] = str(e)
    rows = current(tables, c)
    hist: dict[str, list] = {}
    if c != "EUR":
        try:
            hist, ing2, st2 = cached(f"fxr:ratings:ce:{COUNTRY[c][1]}", CE_TTL, lambda: R.countryeconomy(COUNTRY[c][1]))
            rows = [newer(r, hist.get(r["key"]) or []) if hist.get(r["key"]) else r for r in rows]
        except SourceError as e:
            errors[R.CE] = str(e)
    members = []
    if c == "EUR":
        for m in MEMBERS:
            members.append({"country": m, "ratings": [{"agency": NAMES[a], "key": a, **(find(tables.get(a, {}), m) or {"rating": None, "outlook": None, "date": None, "ref": None})} for a in ORDER]})
    return {"ccy": c, "country": COUNTRY[c][0], "ratings": rows, "history": {a: hist.get(a, []) for a in ORDER}, "members": members, "agencies": NAMES,
            "source": " + ".join(dict.fromkeys(r["source"] for r in rows if r["source"])) or R.WIKI, "url": R.WIKI_PAGE, "history_url": R.CE_URL.format(slug=COUNTRY[c][1]) if c != "EUR" else None,
            "ingested_at": ing, "stale": stale, "errors": errors, "fetched_at": now_iso()}


ROUTES_GET: list = [
    (r"^/api/sovereign/ratings$", h_all),
    (r"^/api/sovereign/ratings/([A-Za-z]{3})$", h_one),
]
ROUTES_POST: list = []
