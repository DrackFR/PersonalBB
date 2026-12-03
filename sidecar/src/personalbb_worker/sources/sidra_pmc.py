"""IBGE PMC (Pesquisa Mensal de Comércio): retail sales volume by activity through the SIDRA API, keyless (checked
live 2026-12-03).

Tables (2022 = 100): 8880 varejo (total), 8881 varejo ampliado (total), 8882 varejo by activity (classification c85),
8883 ampliado by activity (adds vehicles 103159, construction materials 2762 and food wholesale / atacarejo 56741).
Variables: 7169 index (not seasonally adjusted) and 11709 change on the same month a year earlier (%); index type
c11046 = volume (56734 varejo, 56736 ampliado). Answer: a JSON array whose first element maps the column codes to
their labels (D3C = month YYYYMM), then one row per cell with V as text ('-', '...', 'X' = missing). Released about
5-6 weeks after the month (IBGE calendar). Open public data: free reuse with source citation.
"""

import random
import unicodedata
from datetime import date, timedelta

from .. import config, fixtures, net
from ..kvcache import cached
from ..net import SourceError

SOURCE = "IBGE SIDRA"
API = "https://apisidra.ibge.gov.br/values"
PAGE = "https://sidra.ibge.gov.br/pesquisa/pmc/tabelas"
TTL = 12 * 3600
MIN_GAP = 1.0
net.MIN_INTERVAL.setdefault(SOURCE, MIN_GAP)
MONTHS = 132  # ten years plus the base year of the first y/y
V_INDEX, V_YOY = "7169", "11709"
TABLES = {  # table -> (index type c11046, c85 filter or None, code of the table's own total or None)
    "8880": ("56734", None, "TOTAL"),
    "8881": ("56736", None, "AMPLIADO"),
    "8882": ("56734", "all", None),
    "8883": ("56736", "103159,2762,56741", None),
}
CODES = {  # panel code -> (table, pt, en)
    "TOTAL": ("8880", "Varejo restrito — total", "Retail trade (narrow) — total"),
    "AMPLIADO": ("8881", "Varejo ampliado — total", "Retail trade (broad: + vehicles, construction materials, food wholesale) — total"),
    "90671": ("8882", "Combustíveis e lubrificantes", "Fuel and lubricants"),
    "90672": ("8882", "Hiper e supermercados, alimentos, bebidas e fumo", "Hyper/supermarkets, food, beverages and tobacco"),
    "103154": ("8882", "Hipermercados e supermercados", "Hypermarkets and supermarkets"),
    "90673": ("8882", "Tecidos, vestuário e calçados", "Textiles, apparel and footwear"),
    "2759": ("8882", "Móveis e eletrodomésticos", "Furniture and household appliances"),
    "31555": ("8882", "Móveis", "Furniture"),
    "31556": ("8882", "Eletrodomésticos", "Household appliances"),
    "103155": ("8882", "Farmácia, perfumaria e cosméticos", "Pharmacy, medical goods, perfumery and cosmetics"),
    "103156": ("8882", "Livros, jornais, revistas e papelaria", "Books, newspapers, magazines and stationery"),
    "103157": ("8882", "Informática e comunicação", "Office, IT and communication equipment"),
    "103158": ("8882", "Outros artigos de uso pessoal e doméstico", "Other personal and household goods"),
    "103159": ("8883", "Veículos, motos, partes e peças", "Vehicles, motorcycles and parts"),
    "2762": ("8883", "Material de construção", "Construction materials"),
    "56741": ("8883", "Atacarejo (atacado de alimentos, bebidas e fumo)", "Cash & carry (food, beverage and tobacco wholesale)"),
}
MISSING = {"-", "--", "...", "..", "x", "X", ""}


def _norm(s: str) -> str:
    return unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode("ascii").strip().lower()


def _month_end(yyyymm: str) -> str:
    y, m = int(yyyymm[:4]), int(yyyymm[4:6])
    return (date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1)).isoformat()


def url(table: str, months: int = MONTHS) -> str:
    idx, c85, _ = TABLES[table]
    return f"{API}/t/{table}/n1/all/v/{V_INDEX},{V_YOY}/p/last%20{months}/c11046/{idx}" + (f"/c85/{c85}" if c85 else "")


def parse(rows, table: str) -> dict:
    """Pure: a SIDRA answer -> {code: {"points": [[month end, index]], "yoy": [[month end, decimal]]}}. Codes are the
    c85 activity codes, or the table's total code (TOTAL / AMPLIADO) for 8880 / 8881. A bad shape is a SourceError."""
    if not isinstance(rows, list) or len(rows) < 2 or not isinstance(rows[0], dict):
        raise SourceError(SOURCE, f"tabela {table}: resposta sem dados / answer without data")
    head = {k: _norm(v) for k, v in rows[0].items()}
    month = next((k for k, v in head.items() if k.endswith("C") and v.startswith("mes")), None)
    var = next((k for k, v in head.items() if k.endswith("C") and v.startswith("variavel")), None)
    act = next((k for k, v in head.items() if k.endswith("C") and v.startswith("atividades")), None)
    total = TABLES.get(table, (None, None, None))[2]
    if not month or not var or not (act or total):
        raise SourceError(SOURCE, f"tabela {table}: colunas mudaram / columns changed: {list(rows[0])[:8]}")
    acc: dict[str, dict[str, dict]] = {}
    for r in rows[1:]:
        if not isinstance(r, dict):
            continue
        ym, v = str(r.get(month) or ""), str(r.get("V") or "").strip()
        code = str(r.get(act) or "") if act else total
        if len(ym) != 6 or not ym.isdigit() or not code:
            continue
        try:
            val = None if v in MISSING else float(v)
        except ValueError:
            val = None
        acc.setdefault(code, {}).setdefault(ym, {})[str(r.get(var))] = val
    if not acc:
        raise SourceError(SOURCE, f"tabela {table} sem linhas / table {table} without rows")
    out = {}
    for code, by in acc.items():
        out[code] = {"points": [[_month_end(ym), by[ym].get(V_INDEX)] for ym in sorted(by) if V_INDEX in by[ym]],
                     "yoy": [[_month_end(ym), round(by[ym][V_YOY] / 100, 6)] for ym in sorted(by)
                             if by[ym].get(V_YOY) is not None]}
    return out


def synthetic(code: str) -> dict:
    rng = random.Random(f"pmc:{code}")
    today = date.today()
    last = today.year * 12 + today.month - 3  # 0-based index of two months ago (PMC runs about two months behind)
    idx, level = {}, 95.0
    for i in range(last - MONTHS + 1, last + 1):
        y, m = divmod(i, 12)
        level *= 1 + rng.gauss(0.0015, 0.006)  # a random walk: y/y of a few percent
        idx[f"{y}{m + 1:02d}"] = round(level * (1 + 0.1 * (m == 11)), 2)
    pts = [[_month_end(k), v] for k, v in sorted(idx.items())]
    yoy = [[_month_end(k), round(v / idx[f"{int(k[:4]) - 1}{k[4:]}"] - 1, 4)] for k, v in sorted(idx.items())
           if f"{int(k[:4]) - 1}{k[4:]}" in idx]
    return {"points": pts, "yoy": yoy}


def _get(u: str, timeout: float = 90):
    try:
        return net.get_json(u, SOURCE, timeout=timeout)
    except ValueError:  # an HTML error page instead of JSON: a provider failure, not bad input
        raise SourceError(SOURCE, "o SIDRA não respondeu JSON / SIDRA did not answer JSON") from None


def table_data(table: str, force: bool = False) -> tuple[dict, str, bool]:
    """(parsed table, ingested_at, stale): kv spend:pmc:<table>:v1, 12 h."""
    return cached(f"spend:pmc:{table}:v1", 0 if force else TTL, lambda: parse(_get(url(table)), table))


def series(code: str, force: bool = False) -> dict:
    """One activity: {"points", "yoy", "fetched_at", "stale", "fixture", "source", "url"}; LookupError when unknown."""
    if code not in CODES:
        raise LookupError(f"PMC: atividade desconhecida {code} / unknown activity {code}")
    if config.MODE == "fixtures":  # first: every net call raises SourceError in fixtures mode
        return {**synthetic(code), "fetched_at": None, "stale": False, "fixture": True, "source": fixtures.SOURCE, "url": PAGE}
    table = CODES[code][0]
    got, fetched_at, stale = table_data(table, force)
    if code not in got or not got[code]["points"]:
        raise LookupError(f"PMC {table}: sem dados para {code} / no data for {code}")
    return {**got[code], "fetched_at": fetched_at, "stale": stale, "fixture": False,
            "source": f"IBGE PMC (SIDRA {table})", "url": f"https://sidra.ibge.gov.br/tabela/{table}"}


def test() -> str:
    """One small live request (the last two months of table 8880)."""
    got = parse(_get(url("8880", 2), 60), "8880").get("TOTAL") or {}
    if not got.get("points"):
        raise SourceError(SOURCE, "PMC 8880 sem observações / without observations")
    last = got["points"][-1]
    yoy = dict(got.get("yoy") or []).get(last[0])
    return f"PMC varejo {last[0][:7]}: índice {last[1]}" + (f", {yoy * 100:+.1f}% a/a" if yoy is not None else "")
