"""IMF DataMapper API, keyless (checked live 2026-11-25): World Economic Outlook indicators by country and year, projections
included (the years from the edition on are IMF estimates or projections and are labelled so).

  https://www.imf.org/external/datamapper/api/v1/<INDICATOR>
  https://www.imf.org/external/datamapper/api/v1/indicators     label, unit and edition ("World Economic Outlook (October 2026)")"""

from ..kvcache import cached
from ..net import SourceError, get_json

SOURCE = "IMF"
API = "https://www.imf.org/external/datamapper/api/v1"
PAGE = "https://www.imf.org/external/datamapper/datasets/WEO"
TTL = 7 * 86400
INDICATORS = {"NGDP_RPCH": ["PIB real, variação", "Real GDP growth", "%"], "PCPIPCH": ["Inflação média", "Average inflation", "%"],
              "NGDPD": ["PIB nominal", "Nominal GDP", "US$ bn"], "NGDPDPC": ["PIB per capita", "GDP per capita", "US$"], "LUR": ["Desemprego", "Unemployment", "%"],
              "GGXWDG_NGDP": ["Dívida bruta do governo", "Government gross debt", "% PIB"],
              "GGXCNL_NGDP": ["Resultado fiscal", "Government net lending", "% PIB"], "BCA_NGDPD": ["Conta corrente", "Current account", "% PIB"],
              "LP": ["População", "Population", "mi"]}
FIRST = "2000"


def parse(d, ind: str) -> dict[str, dict[str, float]]:
    vals = ((d or {}).get("values") or {}).get(ind)
    if not vals:
        raise SourceError(SOURCE, f"{ind}: resposta sem valores / {ind}: response without values")
    return {c: {y: v for y, v in s.items() if y >= FIRST and isinstance(v, (int, float))} for c, s in vals.items()}


def indicator(ind: str) -> tuple[dict, str, bool]:
    if ind not in INDICATORS:
        raise ValueError(f"indicador: {', '.join(INDICATORS)} / indicator: {', '.join(INDICATORS)}")
    return cached(f"dset:weo:v1:{ind}", TTL, lambda: parse(get_json(f"{API}/{ind}", SOURCE, timeout=40), ind))


def edition() -> str | None:
    def fetch():
        d = get_json(f"{API}/indicators", SOURCE, timeout=40)
        return (d.get("indicators") or {}).get("NGDP_RPCH", {}).get("source")
    try:
        return cached("dset:weo:edition", TTL, fetch)[0]
    except SourceError:
        return None
