"""European Commission AMECO database: the Commission's spring (May) and autumn (November) forecasts with history, about 50
countries (EU members, the euro area, and USA, JPN, GBR, CAN, CHE, NOR, KOR, MEX, AUS, NZL, TUR…), keyless (bulk file
checked live on 2026-12-03: autumn 2026 forecast, years to 2028).

  https://ec.europa.eu/economy_finance/db_indicators/ameco/documents/ameco0.zip   (7.4 MB, 18 TXT files)
  each line: CODE;COUNTRY;SUB-CHAPTER;TITLE;UNIT;1960;…;<last year>, CODE = <area>.<n>.<n>.<n>.<n>.<variable>, "NA" = missing.

Variables read (unit part of the code): OVGD real GDP (1.1.0.0, levels at constant prices), OCPH / OCTG / OIGT / OXGS / OMGS
private consumption, government consumption, gross fixed capital formation, exports, imports at constant prices (1.1.0.0),
ZCPIH harmonised CPI index (1.0.0.0), ZCPIN national CPI index (3.0.0.0), ZUTN unemployment rate (1.0.0.0), UBCA current
account % of GDP (1.0.310.0), UBLG general government net lending % of GDP (1.0.319.0), UDGG general government gross
debt % of GDP (1.0.319.0). Growth rates are computed from the levels. Area codes are ISO-3 except Romania (ROM) and the
aggregates (EA20, EA21, EU27). The forecast vintage is the date the files in the zip were built."""

import io
import zipfile
from datetime import date, datetime

from ..kvcache import cached
from ..net import SourceError, cached_file

SOURCE = "EC AMECO"
URL = "https://ec.europa.eu/economy_finance/db_indicators/ameco/documents/ameco0.zip"
PAGE = "https://economy-finance.ec.europa.eu/economic-research-and-databases/economic-databases/ameco-database_en"
TTL = 7 * 86400
VARS = {"OVGD": "1.1.0.0", "OCPH": "1.1.0.0", "OCTG": "1.1.0.0", "OIGT": "1.1.0.0", "OXGS": "1.1.0.0", "OMGS": "1.1.0.0",
        "ZCPIH": "1.0.0.0", "ZCPIN": "3.0.0.0", "ZUTN": "1.0.0.0", "UBCA": "1.0.310.0", "UBLG": "1.0.319.0", "UDGG": "1.0.319.0"}
_WANT = {f"{unit}.{var}": var for var, unit in VARS.items()}


def parse(blob: bytes, first_year: int) -> dict:
    """{"built": "2026-11-27", "countries": {area: {var: {"2026": value}}}}."""
    try:
        z = zipfile.ZipFile(io.BytesIO(blob))
    except zipfile.BadZipFile as e:
        raise SourceError(SOURCE, "arquivo AMECO ilegível / AMECO file unreadable") from e
    out: dict[str, dict[str, dict[str, float]]] = {}
    built = None
    for info in z.infolist():
        if not info.filename.upper().endswith(".TXT"):
            continue
        stamp = datetime(*info.date_time).date().isoformat() if info.date_time[0] > 1980 else None
        built = max(built or "", stamp or "") or built
        years: list[str] = []
        with z.open(info) as f:
            for k, line in enumerate(io.TextIOWrapper(f, encoding="utf-8", errors="replace")):
                parts = line.rstrip("\r\n").split(";")
                if k == 0:
                    years = parts[5:]
                    continue
                code = parts[0]
                area, _, rest = code.partition(".")
                var = _WANT.get(rest)
                if not var:
                    continue
                vals = {}
                for y, v in zip(years, parts[5:]):
                    y = y.strip()
                    if y.isdigit() and int(y) >= first_year and v.strip() not in ("", "NA"):
                        try:
                            vals[y] = float(v)
                        except ValueError:
                            continue
                if vals:
                    out.setdefault(area, {})[var] = vals
    if not out:
        raise SourceError(SOURCE, "AMECO sem as variáveis esperadas / AMECO without the expected variables")
    return {"built": built, "countries": out}


def load() -> tuple[dict, str, bool]:
    first = date.today().year - 12

    def fetch():
        path, _ = cached_file(URL, SOURCE, "ameco0.zip", TTL)
        return parse(path.read_bytes(), first)
    return cached("ecfc:ameco:v1", TTL, fetch)


def season(built: str | None) -> str | None:
    """'2026-11-27' -> 'Autumn 2026' (the Commission's spring and autumn forecasts); None when unknown."""
    if not built:
        return None
    y, m = int(built[:4]), int(built[5:7])
    if m >= 10:
        return f"Autumn {y}"
    if m >= 4:
        return f"Spring {y}"
    return f"Autumn {y - 1}"


def test() -> str:
    d, _, _ = load()
    return f"AMECO ({season(d.get('built'))}): {len(d['countries'])} areas"
