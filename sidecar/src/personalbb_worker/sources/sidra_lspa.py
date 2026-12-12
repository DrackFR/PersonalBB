"""IBGE LSPA (Levantamento Sistemático da Produção Agrícola), SIDRA table 6588, keyless (checked live 2026-12-12).

  https://apisidra.ibge.gov.br/values/t/6588/n1/all/v/35,109,216/p/last%2013/c48/<product ids>
Variables: 35 production (t), 109 planted area (ha), 216 harvested area (ha). Product categories of classification 48.
Monthly estimate of the crop of the reference year; the latest month is published about five weeks later."""

from datetime import date

from .. import config
from ..kvcache import cached
from ..net import SourceError, get_json

SOURCE = "IBGE SIDRA"
BASE = "https://apisidra.ibge.gov.br/values"
PAGE = "https://sidra.ibge.gov.br/tabela/6588"
TTL = 86400
MONTHS = 13
# our key -> (SIDRA categories of c48, label of what it covers)
PRODUCTS = {
    "SOJA": (("39443",), "soja"), "MILHO": (("39441", "39442"), "milho 1ª + 2ª safra"), "TRIGO": (("39445",), "trigo"),
    "ARROZ": (("39432",), "arroz"), "ALGODAO": (("39429",), "algodão herbáceo em caroço"), "CAFE": (("39454", "39455"), "café arábica + canephora"),
    "ACUCAR": (("39456",), "cana-de-açúcar"), "ETANOL": (("39456",), "cana-de-açúcar"),
}
VARS = {"35": "production_t", "109": "area_planted_ha", "216": "area_harvested_ha"}


def url(categories: tuple[str, ...]) -> str:
    return f"{BASE}/t/6588/n1/all/v/{','.join(VARS)}/p/last%20{MONTHS}/c48/{','.join(categories)}"


def parse(payload: list) -> dict[str, dict[str, float]]:
    """{"YYYY-MM": {production_t, area_planted_ha, area_harvested_ha}}, categories added; "..."/"-" left out."""
    if not isinstance(payload, list) or len(payload) < 2:
        raise SourceError(SOURCE, "resposta SIDRA vazia / empty SIDRA response")
    out: dict[str, dict[str, float]] = {}
    for r in payload[1:]:  # the first row is the header
        var, period = VARS.get(str(r.get("D2C"))), str(r.get("D3C") or "")
        try:
            v = float(r.get("V"))
        except (TypeError, ValueError):
            continue
        if not var or len(period) != 6:
            continue
        cell = out.setdefault(f"{period[:4]}-{period[4:]}", {})
        cell[var] = cell.get(var, 0.0) + v
    if not out:
        raise SourceError(SOURCE, "SIDRA sem valores / SIDRA without values")
    return dict(sorted(out.items()))


def load(key: str) -> tuple[dict, str | None, bool]:
    categories, _ = PRODUCTS[key]
    if config.MODE == "fixtures":
        return synthetic(), None, False
    return cached(f"agri:lspa:v1:{'-'.join(categories)}", TTL, lambda: parse(get_json(url(categories), SOURCE, timeout=60)))


def synthetic() -> dict:
    y, m = date.today().year, date.today().month
    out = {}
    for i in range(MONTHS):
        m -= 1
        if m == 0:
            y, m = y - 1, 12
        out[f"{y:04d}-{m:02d}"] = {"production_t": 1.5e8 - i * 3e5, "area_planted_ha": 4.6e7, "area_harvested_ha": 4.58e7}
    return dict(sorted(out.items()))
