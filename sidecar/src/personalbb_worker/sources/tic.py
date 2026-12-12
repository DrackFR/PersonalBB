"""US Treasury International Capital (TIC) tables: cross-border portfolio holdings and flows (ticdata.treasury.gov, keyless).

Three tab-separated files of the TIC data center, monthly:

* slt_table5: major foreign holders of US Treasury securities, US$ billions, last 13 months
* slt_table1: US long-term securities held by foreign residents, by country (Treasury, agency, corporate bonds,
  stocks): position, net purchases and valuation change, US$ millions, since 2020
* slt_table2: foreign long-term securities held by US residents, by country (same three measures)

Countries are those of the custodian or counterparty, which is not always the final owner (Treasury's own warning:
Belgium, Luxembourg, the Cayman Islands and the like collect other countries' money). The last KEEP months are kept.
"""
from ..kvcache import cached
from ..net import SourceError, get_bytes

SOURCE = "US Treasury (TIC)"
BASE = "https://ticdata.treasury.gov/resource-center/data-chart-center/tic/Documents"
PAGE = "https://home.treasury.gov/data/treasury-international-capital-tic-system"
FILES = {"holders": f"{BASE}/slt_table5.txt", "inflows": f"{BASE}/slt_table1.txt", "outflows": f"{BASE}/slt_table2.txt"}
TTL = 24 * 3600
KEEP = 37


def _num(text: str) -> float | None:
    try:
        return float(text.replace(",", "").strip())
    except ValueError:
        return None


def parse_holders(text: str) -> dict:
    """{"months": [newest first], "rows": [{country, values}], "total": values, "official": values} (US$ billions)."""
    months: list[str] = []
    rows, total, official = [], None, None
    for line in text.splitlines():
        cells = [c.strip().strip('"') for c in line.split("\t")]
        if not months:
            if cells[0] == "Country" and len(cells) > 1:
                months = [c for c in cells[1:] if c]
            continue
        name = cells[0]
        if name.startswith("Notes"):
            break
        if not name or len(cells) < 2:
            continue
        values = [_num(c) for c in cells[1:1 + len(months)]]
        if all(v is None for v in values):
            continue
        values += [None] * (len(months) - len(values))
        if name == "Grand Total":
            total = values
        elif name == "Of Which: Foreign Official":
            official = values
        elif not name.startswith(("Of Which", "Of which")):
            rows.append({"country": name, "values": values})
    if not months or len(rows) < 10:
        raise SourceError(SOURCE, "tabela de detentores não reconhecida / holders table not recognised")
    return {"months": months, "rows": rows, "total": total, "official": official}


def parse_flows(text: str, keep: int = KEEP) -> dict:
    """{"fields": [...], "months": [oldest first], "countries": {name: {month: [values in the order of fields]}}}
    in US$ millions; the column prefix (for_lt_ / us_lt_) is dropped from the field names."""
    fields: list[str] = []
    countries: dict[str, dict[str, list]] = {}
    for line in text.splitlines():
        cells = line.split("\t")
        if not fields:
            if cells[0].strip() == "country" and len(cells) > 3:
                fields = [c.strip().split("_lt_", 1)[-1] for c in cells[3:] if c.strip()]
            continue
        if len(cells) < 4 or len(cells[2]) != 7 or cells[2][4] != "-":
            continue
        name = cells[0].strip().strip('"')
        values = [_num(c) for c in cells[3:3 + len(fields)]]
        countries.setdefault(name, {})[cells[2]] = values + [None] * (len(fields) - len(values))
    if not fields or len(countries) < 20:
        raise SourceError(SOURCE, "tabela por país não reconhecida / country table not recognised")
    months = sorted({m for rows in countries.values() for m in rows})[-keep:]
    return {"fields": fields, "months": months,
            "countries": {n: {m: v for m, v in rows.items() if m >= months[0]} for n, rows in countries.items()}}


def table(name: str) -> tuple[dict, str, bool]:
    """One of "holders", "inflows", "outflows" parsed: (data, ingested_at, stale)."""
    url = FILES[name]

    def fetch():
        text = get_bytes(url, SOURCE, timeout=90, headers={"User-Agent": "Mozilla/5.0"}).decode("utf-8", "replace")
        return parse_holders(text) if name == "holders" else parse_flows(text)

    return cached(f"wfii:tic:{name}", TTL, fetch)
