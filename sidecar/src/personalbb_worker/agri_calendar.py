"""Crop calendar (CCAL): usual planting and harvest months of the main producing states. Static, documented tables, read
from two official publications (checked 2026-12-12), not estimated:

  Brazil: CONAB, "Calendário de Plantio e Colheita de Grãos no Brasil 2022" (bars of each state's calendar page)
    https://www.gov.br/conab/pt-br/acesso-a-informacao/institucional/publicacoes/arquivos-de-paginas/calendariozplantiozezcolheitazjunz2022.pdf
  United States: USDA NASS, "Field Crops Usual Planting and Harvesting Dates" (October 2010), "most active" windows
    https://esmis.nal.usda.gov/publication/usual-planting-and-harvesting-dates-us-field-crops
Coffee and cane are not in either publication: their harvest windows are the usual ones quoted in CONAB's coffee and cane
bulletins and are marked approximate. Months are whole; a window that starts late in a month counts that month."""

CONAB_URL = "https://www.gov.br/conab/pt-br/acesso-a-informacao/institucional/publicacoes/arquivos-de-paginas/calendariozplantiozezcolheitazjunz2022.pdf"
NASS_URL = "https://esmis.nal.usda.gov/publication/usual-planting-and-harvesting-dates-us-field-crops"
CONAB, NASS, APPROX = "CONAB 2022", "USDA NASS 2010", "boletins CONAB (aprox.)"


def months(first: int, last: int) -> list[int]:
    """Months first..last inclusive, wrapping over December."""
    out, m = [], first
    while True:
        out.append(m)
        if m == last:
            return out
        m = m % 12 + 1


def _w(crop: str, country: str, region: str, plant: tuple[int, int] | None, harvest: tuple[int, int], source: str,
       season: str = "") -> dict:
    return {"crop": crop, "country": country, "region": region, "season": season,
            "plant": months(*plant) if plant else [], "harvest": months(*harvest), "source": source,
            "approx": source == APPROX}


WINDOWS: list[dict] = [
    _w("SOJA", "BR", "MT", (9, 12), (1, 4), CONAB), _w("SOJA", "BR", "PR", (9, 1), (1, 5), CONAB),
    _w("SOJA", "BR", "RS", (10, 12), (1, 5), CONAB), _w("SOJA", "BR", "GO", (10, 12), (1, 4), CONAB),
    _w("SOJA", "BR", "MS", (9, 12), (1, 4), CONAB), _w("SOJA", "BR", "MG", (10, 12), (1, 4), CONAB),
    _w("SOJA", "BR", "BA", (10, 1), (1, 5), CONAB), _w("SOJA", "BR", "MA", (10, 1), (1, 6), CONAB),
    _w("SOJA", "US", "Iowa", (5, 6), (9, 10), NASS),
    _w("MILHO", "BR", "MG", (10, 12), (2, 6), CONAB, "1ª safra"), _w("MILHO", "BR", "RS", (8, 1), (12, 6), CONAB, "1ª safra"),
    _w("MILHO", "BR", "PR", (9, 12), (1, 5), CONAB, "1ª safra"), _w("MILHO", "BR", "SC", (8, 12), (1, 5), CONAB, "1ª safra"),
    _w("MILHO", "BR", "MT", (1, 3), (4, 8), CONAB, "2ª safra"), _w("MILHO", "BR", "PR", (1, 4), (5, 9), CONAB, "2ª safra"),
    _w("MILHO", "BR", "GO", (1, 2), (6, 8), CONAB, "2ª safra"), _w("MILHO", "BR", "MS", (1, 3), (6, 9), CONAB, "2ª safra"),
    _w("MILHO", "US", "Iowa", (4, 5), (10, 11), NASS),
    _w("TRIGO", "BR", "PR", (4, 7), (8, 11), CONAB), _w("TRIGO", "BR", "RS", (5, 7), (10, 12), CONAB),
    _w("TRIGO", "US", "Kansas (inverno/winter)", (9, 10), (6, 7), NASS), _w("TRIGO", "US", "North Dakota (primavera/spring)", (4, 5), (8, 9), NASS),
    _w("ALGODAO", "BR", "MT", (12, 2), (6, 9), CONAB), _w("ALGODAO", "BR", "BA", (11, 2), (5, 9), CONAB),
    _w("ALGODAO", "BR", "GO", (12, 1), (6, 9), CONAB), _w("ALGODAO", "US", "Texas", (4, 6), (9, 12), NASS),
    _w("ARROZ", "BR", "RS", (9, 12), (1, 5), CONAB), _w("ARROZ", "BR", "SC", (9, 11), (1, 5), CONAB),
    _w("ARROZ", "BR", "MT", (11, 1), (3, 6), CONAB),
    _w("CAFE", "BR", "Arábica (MG, SP)", None, (5, 9), APPROX), _w("CAFE", "BR", "Conilon (ES, RO)", None, (4, 8), APPROX),
    _w("ACUCAR", "BR", "Centro-Sul (cana)", None, (4, 11), APPROX), _w("ACUCAR", "BR", "Nordeste (cana)", None, (9, 3), APPROX),
    _w("ETANOL", "BR", "Centro-Sul (cana)", None, (4, 11), APPROX), _w("ETANOL", "BR", "Nordeste (cana)", None, (9, 3), APPROX),
]


def windows(crop: str | None = None) -> list[dict]:
    return [w for w in WINDOWS if not crop or w["crop"] == crop]


def phase(window: dict, month: int) -> str:
    """"plant", "harvest", "both" or "" for a month."""
    p, h = month in window["plant"], month in window["harvest"]
    return "both" if p and h else "plant" if p else "harvest" if h else ""
