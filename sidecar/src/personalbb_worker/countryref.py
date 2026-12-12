"""Static country registry shared by the central-bank and country panels (cbpanel.py, countrypanel.py).

One record per country or currency area: ISO codes, names, currency, main equity index (Yahoo symbol), developed /
emerging flag, the central bank's inflation target and the names the same country carries in other sources.

Inflation targets are a hand-kept static table (checked 2026-12-12, TARGETS_AS_OF). They change rarely but they do
change; every panel shows them as a static reference with that date, never as fetched data. A country without a
published numeric target has None. China's figure is the government's annual CPI goal, not a formal central-bank target.
The Fed's 2% refers to PCE inflation, while the panels compare it with CPI (flagged by `target.measure`).
"""
from __future__ import annotations

TARGETS_AS_OF = "2026-12-12"

# iso2, iso3, pt, en, currency, Yahoo index, emerging, target (mid, low, high, measure) or None
_ROWS = (
    ("US", "USA", "Estados Unidos", "United States", "USD", "^GSPC", False, (2.0, None, None, "PCE")),
    ("XM", "EMU", "Zona do euro", "Euro area", "EUR", "^STOXX50E", False, (2.0, None, None, "HICP")),
    ("DE", "DEU", "Alemanha", "Germany", "EUR", "^GDAXI", False, (2.0, None, None, "HICP (BCE)")),
    ("FR", "FRA", "França", "France", "EUR", "^FCHI", False, (2.0, None, None, "HICP (BCE)")),
    ("IT", "ITA", "Itália", "Italy", "EUR", "FTSEMIB.MI", False, (2.0, None, None, "HICP (BCE)")),
    ("ES", "ESP", "Espanha", "Spain", "EUR", "^IBEX", False, (2.0, None, None, "HICP (BCE)")),
    ("GB", "GBR", "Reino Unido", "United Kingdom", "GBP", "^FTSE", False, (2.0, None, None, "CPI")),
    ("JP", "JPN", "Japão", "Japan", "JPY", "^N225", False, (2.0, None, None, "CPI")),
    ("CH", "CHE", "Suíça", "Switzerland", "CHF", "^SSMI", False, (None, 0.0, 2.0, "CPI")),
    ("CA", "CAN", "Canadá", "Canada", "CAD", "^GSPTSE", False, (2.0, 1.0, 3.0, "CPI")),
    ("AU", "AUS", "Austrália", "Australia", "AUD", "^AXJO", False, (2.5, 2.0, 3.0, "CPI")),
    ("NZ", "NZL", "Nova Zelândia", "New Zealand", "NZD", "^NZ50", False, (2.0, 1.0, 3.0, "CPI")),
    ("SE", "SWE", "Suécia", "Sweden", "SEK", "^OMX", False, (2.0, None, None, "CPIF")),
    ("NO", "NOR", "Noruega", "Norway", "NOK", None, False, (2.0, None, None, "CPI")),
    ("BR", "BRA", "Brasil", "Brazil", "BRL", "^BVSP", True, (3.0, 1.5, 4.5, "IPCA")),
    ("MX", "MEX", "México", "Mexico", "MXN", "^MXX", True, (3.0, 2.0, 4.0, "CPI")),
    ("AR", "ARG", "Argentina", "Argentina", "ARS", "^MERV", True, None),
    ("CL", "CHL", "Chile", "Chile", "CLP", None, True, (3.0, 2.0, 4.0, "CPI")),
    ("CO", "COL", "Colômbia", "Colombia", "COP", None, True, (3.0, 2.0, 4.0, "CPI")),
    ("PE", "PER", "Peru", "Peru", "PEN", None, True, (2.0, 1.0, 3.0, "CPI")),
    ("CN", "CHN", "China", "China", "CNY", "000001.SS", True, (2.0, None, None, "CPI (meta do governo)")),
    ("IN", "IND", "Índia", "India", "INR", "^NSEI", True, (4.0, 2.0, 6.0, "CPI")),
    ("ID", "IDN", "Indonésia", "Indonesia", "IDR", "^JKSE", True, (2.5, 1.5, 3.5, "CPI")),
    ("KR", "KOR", "Coreia do Sul", "South Korea", "KRW", "^KS11", True, (2.0, None, None, "CPI")),
    ("TW", "TWN", "Taiwan", "Taiwan", "TWD", "^TWII", True, None),
    ("TH", "THA", "Tailândia", "Thailand", "THB", "^SET.BK", True, (2.0, 1.0, 3.0, "CPI")),
    ("MY", "MYS", "Malásia", "Malaysia", "MYR", "^KLSE", True, None),
    ("PH", "PHL", "Filipinas", "Philippines", "PHP", None, True, (3.0, 2.0, 4.0, "CPI")),
    ("SG", "SGP", "Singapura", "Singapore", "SGD", "^STI", False, None),
    ("HK", "HKG", "Hong Kong", "Hong Kong", "HKD", "^HSI", False, None),
    ("PL", "POL", "Polônia", "Poland", "PLN", None, True, (2.5, 1.5, 3.5, "CPI")),
    ("CZ", "CZE", "Tchéquia", "Czechia", "CZK", None, True, (2.0, 1.0, 3.0, "CPI")),
    ("HU", "HUN", "Hungria", "Hungary", "HUF", None, True, (3.0, 2.0, 4.0, "CPI")),
    ("RO", "ROU", "Romênia", "Romania", "RON", None, True, (2.5, 1.5, 3.5, "CPI")),
    ("TR", "TUR", "Turquia", "Turkey", "TRY", "XU100.IS", True, (5.0, 3.0, 7.0, "CPI")),
    ("RU", "RUS", "Rússia", "Russia", "RUB", None, True, (4.0, None, None, "CPI")),
    ("ZA", "ZAF", "África do Sul", "South Africa", "ZAR", "^J203.JO", True, (3.0, 2.0, 4.0, "CPI")),
    ("IL", "ISR", "Israel", "Israel", "ILS", "^TA125.TA", False, (2.0, 1.0, 3.0, "CPI")),
    ("SA", "SAU", "Arábia Saudita", "Saudi Arabia", "SAR", None, True, None),
)

# Names used by Damodaran's country sheet and the Wikipedia rating list when they differ from `en`.
_ALSO = {
    "KR": ("Korea", "Korea (South)", "South Korea"),
    "CZ": ("Czech Republic", "Czechia"),
    "TR": ("Turkey", "Türkiye", "Turkiye"),
    "SA": ("Saudi Arabia",),
    "HK": ("Hong Kong",),
    "TW": ("Taiwan", "Republic of China"),
    "CN": ("China", "China (People's Republic)", "People's Republic of China"),
    "RU": ("Russia", "Russian Federation"),
}

# Euro-area members: the policy rate and balance sheet are the ECB's.
EURO_MEMBERS = ("DE", "FR", "IT", "ES")


def _target(t):
    if t is None:
        return None
    mid, low, high, measure = t
    return {"mid": mid, "low": low, "high": high, "measure": measure, "as_of": TARGETS_AS_OF, "static": True}


COUNTRIES: dict[str, dict] = {
    iso2: {"iso2": iso2, "iso3": iso3, "pt": pt, "en": en, "ccy": ccy, "index": index, "em": em,
           "target": _target(target), "names": (en,) + _ALSO.get(iso2, ())}
    for iso2, iso3, pt, en, ccy, index, em, target in _ROWS
}

_BY_WORD = {}
for _c in COUNTRIES.values():
    for _w in (_c["iso2"], _c["iso3"], _c["en"], _c["pt"], *_c["names"]):
        _BY_WORD.setdefault(_w.upper(), _c["iso2"])
_BY_WORD.update({"UK": "GB", "EU": "XM", "EA": "XM", "EUR": "XM", "EUROZONE": "XM", "EURO": "XM", "EUA": "US",
                 "BRASIL": "BR", "KOREA": "KR"})


def resolve(word: str | None) -> str | None:
    """ISO-2 of a country given as ISO-2, ISO-3 or name (pt or en), or None."""
    return _BY_WORD.get((word or "").strip().upper())


def policy_area(iso2: str) -> str:
    """The BIS area whose policy rate applies to a country (euro members use the ECB's)."""
    return "XM" if iso2 in EURO_MEMBERS else iso2
