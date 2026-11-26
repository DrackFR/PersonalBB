"""Our World in Data grapher charts (no key, CC BY 4.0): energy, electricity, emissions, electric cars and minerals.

Each chart is a CSV (`/grapher/<slug>.csv?csvType=filtered&tab=chart&country=…`, columns Entity, Code, Year, then one or
more value columns) and a metadata JSON (`<slug>.metadata.json`: title, subtitle, citation, unit of each column, last
update). `tab=chart` matters: without it a map chart answers every country at two dates only. One download per slug
brings all of COUNTRIES, so changing the country on the screen never calls the site again. Checked live on 2026-11-25.

Values are annual. OWID processes the figures of the original publishers (Ember, Energy Institute, IEA, IRENA, Global
Carbon Budget…): `citation` names them and must be shown next to the numbers. Only the slugs of CHARTS are served.
"""

import csv
import io
import json
import math
from functools import lru_cache
from pathlib import Path

from ..net import SourceError, cached_file

SOURCE = "OWID"
BASE = "https://ourworldindata.org/grapher/"
TTL = 7 * 86400
META_TTL = 30 * 86400

# code in the CSV -> (pt, en); the order is the order of the country menu
COUNTRIES = {
    "OWID_WRL": ("Mundo", "World"), "BRA": ("Brasil", "Brazil"), "USA": ("Estados Unidos", "United States"),
    "CHN": ("China", "China"), "OWID_EU27": ("União Europeia (27)", "European Union (27)"), "IND": ("Índia", "India"),
    "DEU": ("Alemanha", "Germany"), "FRA": ("França", "France"), "GBR": ("Reino Unido", "United Kingdom"),
    "ESP": ("Espanha", "Spain"), "ITA": ("Itália", "Italy"), "NLD": ("Países Baixos", "Netherlands"),
    "NOR": ("Noruega", "Norway"), "SWE": ("Suécia", "Sweden"), "DNK": ("Dinamarca", "Denmark"),
    "PRT": ("Portugal", "Portugal"), "POL": ("Polônia", "Poland"), "JPN": ("Japão", "Japan"),
    "KOR": ("Coreia do Sul", "South Korea"), "AUS": ("Austrália", "Australia"), "CAN": ("Canadá", "Canada"),
    "MEX": ("México", "Mexico"), "ARG": ("Argentina", "Argentina"), "CHL": ("Chile", "Chile"),
    "COL": ("Colômbia", "Colombia"), "URY": ("Uruguai", "Uruguay"), "ZAF": ("África do Sul", "South Africa"),
    "MAR": ("Marrocos", "Morocco"), "EGY": ("Egito", "Egypt"), "SAU": ("Arábia Saudita", "Saudi Arabia"),
    "ARE": ("Emirados Árabes", "United Arab Emirates"), "TUR": ("Turquia", "Turkey"), "RUS": ("Rússia", "Russia"),
    "IDN": ("Indonésia", "Indonesia"), "VNM": ("Vietnã", "Vietnam"), "THA": ("Tailândia", "Thailand"),
}

# slug -> topic, pt, en, unit (pt, en), digits, factor; several value columns make a stacked chart of one country.
# `factor` only rescales the published figure to the unit shown (t -> Mt, cars -> thousand cars...).
CHARTS = {
    "share-electricity-renewables": ("power", "Parcela de renováveis na eletricidade", "Share of electricity from renewables", ("%", "%"), 1, 1.0),
    "share-electricity-low-carbon": ("power", "Parcela de baixo carbono na eletricidade", "Share of electricity from low-carbon sources", ("%", "%"), 1, 1.0),
    "share-electricity-solar": ("power", "Parcela da solar na eletricidade", "Share of electricity from solar", ("%", "%"), 1, 1.0),
    "share-electricity-wind": ("power", "Parcela da eólica na eletricidade", "Share of electricity from wind", ("%", "%"), 1, 1.0),
    "share-electricity-nuclear": ("power", "Parcela da nuclear na eletricidade", "Share of electricity from nuclear", ("%", "%"), 1, 1.0),
    "electricity-prod-source-stacked": ("power", "Geração de eletricidade por fonte", "Electricity generation by source", ("TWh", "TWh"), 1, 1.0),
    "electricity-demand": ("power", "Demanda de eletricidade", "Electricity demand", ("TWh", "TWh"), 1, 1.0),
    "per-capita-electricity-demand": ("power", "Demanda de eletricidade per capita", "Electricity demand per person", ("kWh/pessoa", "kWh/person"), 0, 1.0),
    "carbon-intensity-electricity": ("power", "Intensidade de carbono da eletricidade", "Carbon intensity of electricity", ("gCO₂e/kWh", "gCO₂e/kWh"), 0, 1.0),
    "installed-solar-pv-capacity": ("capacity", "Capacidade solar instalada", "Installed solar capacity", ("GW", "GW"), 1, 1.0),
    "cumulative-installed-wind-energy-capacity-gigawatts": ("capacity", "Capacidade eólica instalada", "Installed wind capacity", ("GW", "GW"), 1, 1.0),
    "levelized-cost-of-energy": ("costs", "LCOE por tecnologia (IRENA)", "LCOE by technology (IRENA)", ("US$/kWh", "US$/kWh"), 3, 1.0),
    "solar-pv-prices": ("costs", "Preço do módulo fotovoltaico", "Solar PV module price", ("US$/W", "US$/W"), 2, 1.0),
    "energy-consumption-by-source-and-country": ("energy", "Energia por fonte", "Energy consumption by source", ("TWh", "TWh"), 0, 1.0),
    "primary-energy-cons": ("energy", "Oferta total de energia", "Total energy supply", ("TWh", "TWh"), 0, 1.0),
    "renewable-share-energy": ("energy", "Parcela de renováveis na energia", "Share of energy from renewables", ("%", "%"), 1, 1.0),
    "low-carbon-share-energy": ("energy", "Parcela de baixo carbono na energia", "Share of energy from low-carbon sources", ("%", "%"), 1, 1.0),
    "co2-per-unit-energy": ("energy", "CO₂ por unidade de energia", "CO₂ per unit of energy", ("gCO₂/kWh", "gCO₂/kWh"), 0, 1.0),
    "annual-co2-emissions-per-country": ("emissions", "Emissões de CO₂ (fósseis e indústria)", "CO₂ emissions (fossil fuels and industry)", ("MtCO₂", "MtCO₂"), 1, 1e-6),
    "co2-emissions-per-capita": ("emissions", "Emissões de CO₂ per capita", "CO₂ emissions per person", ("t/pessoa", "t/person"), 2, 1.0),
    "emissions-weighted-carbon-price": ("emissions", "Preço do carbono ponderado pelas emissões", "Emissions-weighted carbon price", ("US$/tCO₂", "US$/tCO₂"), 2, 1.0),
    "carbon-tax-trading-coverage": ("emissions", "Emissões cobertas por preço de carbono", "Emissions covered by a carbon price", ("%", "%"), 1, 1.0),
    "electric-car-sales-share": ("transport", "Parcela elétrica nas vendas de carros novos", "Share of new cars sold that are electric", ("%", "%"), 1, 1.0),
    "electric-car-sales": ("transport", "Vendas de carros elétricos", "Electric car sales", ("mil", "thousand"), 1, 1e-3),
    "electric-car-stocks": ("transport", "Frota de carros elétricos", "Electric cars in use", ("mil", "thousand"), 0, 1e-3),
    "lithium-production": ("minerals", "Produção de lítio", "Lithium production", ("t", "t"), 0, 1.0),
    "cobalt-production": ("minerals", "Produção de cobalto", "Cobalt production", ("t", "t"), 0, 1.0),
    "graphite-production": ("minerals", "Produção de grafite", "Graphite production", ("t", "t"), 0, 1.0),
    "investment-in-renewable-energy-by-technology": ("investment", "Investimento em renováveis por tecnologia (fim em 2019)", "Renewable investment by technology (ends in 2019)", ("US$ bi", "US$ bn"), 1, 1e-9),
}
# charts whose value columns are alternatives, not parts of a whole: drawn as lines, never stacked
NOT_PARTS = ("levelized-cost-of-energy", "carbon-tax-trading-coverage")
TOPICS = {
    "power": ("Eletricidade", "Electricity"), "capacity": ("Capacidade", "Capacity"), "costs": ("Custos", "Costs"),
    "energy": ("Energia", "Energy"), "emissions": ("Emissões e carbono", "Emissions and carbon"),
    "transport": ("Veículos elétricos", "Electric vehicles"), "minerals": ("Minerais", "Minerals"),
    "investment": ("Investimento", "Investment"),
}


def url(slug: str) -> str:
    return f"{BASE}{slug}.csv?csvType=filtered&tab=chart&country={'~'.join(COUNTRIES)}"


def page(slug: str) -> str:
    return BASE + slug


def parse(data: bytes) -> dict:
    """{"columns": [name...], "rows": {code: {year: [value | None...]}}} from one grapher CSV."""
    reader = csv.reader(io.StringIO(data.decode("utf-8-sig", "replace")))
    header = next(reader, [])
    if header[:3] != ["Entity", "Code", "Year"] or len(header) < 4:
        raise SourceError(SOURCE, "formato do CSV mudou: esperado Entity, Code, Year, valores / CSV format changed: expected Entity, Code, Year, values")
    out: dict[str, dict[int, list[float | None]]] = {}
    for row in reader:
        if len(row) < len(header) or not row[1]:
            continue
        try:
            year = int(row[2])
            vals = [float(x) if x.strip() else None for x in row[3:len(header)]]
        except ValueError:
            raise SourceError(SOURCE, f"valor inválido no CSV (linha de {row[0][:30]}) / invalid value in the CSV (row of {row[0][:30]})") from None
        out.setdefault(row[1], {})[year] = [x if x is not None and math.isfinite(x) else None for x in vals]
    return {"columns": header[3:], "rows": out}


def parse_meta(data: bytes) -> dict:
    """{title, subtitle, citation, updated} of a chart; updated = the newest lastUpdated of its columns."""
    try:
        d = json.loads(data.decode("utf-8"))
        chart_, cols = d["chart"], d.get("columns") or {}
    except (ValueError, KeyError, TypeError):
        raise SourceError(SOURCE, "metadados ilegíveis / unreadable metadata") from None
    cite = chart_.get("citation") or next((c.get("citationShort") for c in cols.values() if c.get("citationShort")), None)
    return {"title": chart_.get("title"), "subtitle": chart_.get("subtitle"), "citation": cite,
            "updated": max((c.get("lastUpdated") or "" for c in cols.values()), default="") or None}


@lru_cache(maxsize=40)
def _parsed(path: str, fetched_at: str) -> dict:
    return parse(Path(path).read_bytes())


def info(slug: str) -> dict | None:
    """parse_meta of a chart, None when the metadata cannot be read (the figures are still good)."""
    try:
        path, _ = cached_file(f"{BASE}{slug}.metadata.json", SOURCE, f"{slug}.metadata.json", META_TTL)
        return parse_meta(path.read_bytes())
    except SourceError:
        return None


def chart(slug: str) -> dict:
    """One chart with all COUNTRIES: parse() plus {slug, meta}."""
    if slug not in CHARTS:
        raise ValueError(f"slug: {' | '.join(CHARTS)}")
    path, m = cached_file(url(slug), SOURCE, f"{slug}.csv", TTL)
    got = _parsed(str(path), m["fetched_at"])
    return {**got, "slug": slug,
            "meta": {"source": "Our World in Data", "url": page(slug), "fetched_at": m["fetched_at"], "stale": bool(m.get("stale"))}}
