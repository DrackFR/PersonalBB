"""Eurostat gas tables as cubes (JSON-stat, keyless; checked live 2026-11-25):

  nrg_stk_gasm   stock levels, monthly, TJ (gross calorific value), closing stock on national territory
  nrg_ti_gasm    imports by partner, monthly, million m3: siec G3200 (LNG) or G3000 (all natural gas)"""

from datetime import date

from ..kvcache import cached
from ..net import SourceError, get_json

SOURCE = "Eurostat"
API = "https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data"
PAGE = "https://ec.europa.eu/eurostat/databrowser/view/{ds}/default/table"
TTL = 12 * 3600
GEO = {"EL": "GR", "UK": "GB"}       # Eurostat's own codes → ISO 3166
AGGREGATES = ("EU27_2020", "EA")


def cells(d: dict) -> list[tuple[dict, float]]:
    """JSON-stat → [({dimension: code}, value)]; a cell that is absent stays absent."""
    ids, size = d.get("id"), d.get("size")
    if not ids or not size or "value" not in d:
        raise SourceError(SOURCE, "resposta sem dimensões / response without dimensions")
    codes = []
    for k in ids:
        idx = d["dimension"][k]["category"]["index"]
        codes.append([c for c, _ in sorted(idx.items(), key=lambda x: x[1])] if isinstance(idx, dict) else list(idx))
    raw = d["value"]
    items = raw.items() if isinstance(raw, dict) else enumerate(raw)
    out = []
    for pos, v in items:
        if not isinstance(v, (int, float)):
            continue
        n, key = int(pos), {}
        for k, s, cs in zip(reversed(ids), reversed(size), reversed(codes)):
            n, r = divmod(n, s)
            key[k] = cs[r]
        out.append((key, v))
    return out


def labels(d: dict, dim: str) -> dict[str, str]:
    return dict(d["dimension"][dim]["category"].get("label") or {})


def parse_stocks(d: dict) -> dict:
    """{geo: {iso2: {"YYYY-MM": TJ}}, updated}: country rows with any stock."""
    geo: dict[str, dict[str, float]] = {}
    for k, v in cells(d):
        if k.get("stk_flow") != "STKCL_NAT" or k["geo"].startswith(AGGREGATES):
            continue
        geo.setdefault(GEO.get(k["geo"], k["geo"]), {})[k["time"]] = float(v)
    geo = {g: s for g, s in geo.items() if any(s.values())}
    if not geo:
        raise SourceError(SOURCE, "nrg_stk_gasm sem estoques / nrg_stk_gasm without stocks")
    return {"geo": geo, "updated": d.get("updated")}


def stocks(since: int | None = None) -> tuple[dict, str, bool]:
    since = since or date.today().year - 5
    url = f"{API}/nrg_stk_gasm?format=JSON&lang=EN&siec=G3000&unit=TJ_GCV&stk_flow=STKCL_NAT&sinceTimePeriod={since}-01"
    return cached(f"dset:estat:stk:v1:{since}", TTL, lambda: parse_stocks(get_json(url, SOURCE, timeout=60)))


def parse_imports(d: dict) -> dict:
    """{rows: [[importer iso2, partner code, {"YYYY-MM": million m3}]], partners: {code: label}, updated}: non-zero pairs only."""
    acc: dict[tuple, dict] = {}
    for k, v in cells(d):
        if k["geo"].startswith(AGGREGATES):
            continue
        acc.setdefault((GEO.get(k["geo"], k["geo"]), GEO.get(k["partner"], k["partner"])), {})[k["time"]] = float(v)
    rows = [[g, p, s] for (g, p), s in acc.items() if any(s.values())]
    if not rows:
        raise SourceError(SOURCE, "nrg_ti_gasm sem importações / nrg_ti_gasm without imports")
    names = {GEO.get(c, c): n for c, n in labels(d, "partner").items()}
    used = {r[1] for r in rows}
    return {"rows": rows, "partners": {c: n for c, n in names.items() if c in used}, "updated": d.get("updated")}


def imports(siec: str = "G3200", since: int | None = None) -> tuple[dict, str, bool]:
    if siec not in ("G3200", "G3000"):
        raise ValueError("siec: G3200 | G3000")
    since = since or date.today().year - 2
    url = f"{API}/nrg_ti_gasm?format=JSON&lang=EN&siec={siec}&unit=MIO_M3&sinceTimePeriod={since}-01"
    return cached(f"dset:estat:imp:v1:{siec}:{since}", TTL, lambda: parse_imports(get_json(url, SOURCE, timeout=90)))
