"""CO2: emitting assets and estimated emissions of a listed company (Climate TRACE, CC BY 4.0, beta API), plus country
totals by sector.

Company → Climate TRACE owner, never by fuzzy name matching:
  1. OWNERS below — an explicit, reviewed table (B3 root → owner ids, each checked by legal name in Climate TRACE's
     owner search on REVIEWED); confidence "reviewed";
  2. the company's LEI (secmaster / GLEIF) carries `gem`, the Global Energy Monitor entity id Climate TRACE uses as
     owner id: an exact identifier join; confidence "exact (LEI → GEM id)".
Owners found only by Climate TRACE's name search are listed as candidates for review and never summed.

Emissions are Climate TRACE's estimates in t CO2e (100-year GWP) for the latest year the asset record carries, gross
per asset: an asset with several owners counts whole for each (Climate TRACE gives no ownership shares here). At most
climatetrace.MAX_ASSETS asset records are read per company; cached 30 days (kv co2:…, personal class: keys name the
company the user opened)."""

from datetime import date

from . import kvcache
from .net import SourceError
from .sources import climatetrace as ct

TTL = 30 * 86400
REVIEWED = "2026-11-26"
# B3 root -> [(Climate TRACE owner id, owner name as Climate TRACE writes it)]
OWNERS: dict[str, list[tuple[str, str]]] = {
    "PETR": [("E100000000084", "Petróleo Brasileiro SA"), ("E100000190414", "Petróleo Brasileiro SA")],
    "VALE": [("E100001000480", "Vale SA")],
    "SUZB": [("E100001000044", "Suzano SA")],
    "GGBR": [("E100001010270", "Gerdau SA")],
    "GOAU": [("E100001010270", "Gerdau SA")],
    "CSNA": [("E100001000652", "Companhia Siderúrgica Nacional SA")],
    "BRKM": [("E100000000060", "Braskem SA")],
    "USIM": [("E100000130691", "Usinas Siderurgicas de Minas Gerais SA")],
    "JBSS": [("E100000132758", "JBS SA")],
    "CSAN": [("E100000188761", "Cosan SA")],
    "RAIZ": [("E100001000060", "Raizen Energia SA")],
    "KLBN": [("E100001000049", "Klabin SA")],
    "EGIE": [("E100000120419", "Engie Brasil Energia SA")],
    "ENEV": [("E100000000067", "Eneva SA")],
    "PRIO": [("E100002013913", "Prio SA")],
}


def _cached(key: str, fetch):
    return kvcache.cached(f"co2:{key}", TTL, fetch)


def _owners_for(q: str, errors: list) -> tuple[list[dict], dict, list[dict]]:
    """(linked owners, ids from secmaster, candidates)."""
    from . import secmaster
    ids = {}
    try:
        ids = secmaster.ids_for(q)
    except Exception as e:  # noqa: BLE001 — the reviewed table still answers
        errors.append(f"IDS: {e}")
    linked: dict[str, dict] = {}
    t = (ids.get("ticker") or q or "").upper().split()[0].removesuffix(".SA")
    for oid, name in OWNERS.get(t[:4], []):
        linked.setdefault(oid, {"id": oid, "name": name, "link": f"tabela revisada {REVIEWED} / reviewed table", "confidence": "reviewed"})
    if ids.get("gem"):
        linked.setdefault(ids["gem"], {"id": ids["gem"], "name": None, "link": "LEI → GEM id (GLEIF)", "confidence": "exact"})
    candidates = []
    if not linked and ids.get("name"):
        try:
            res, _, _ = _cached(f"search:{ids['name'].upper()}", lambda: ct.search_owners(ids["name"]))
            candidates = res[:8]
        except SourceError as e:
            errors.append(f"Climate TRACE busca: {e}")
    return list(linked.values()), ids, candidates


def company(q: str) -> dict:
    errors: list[str] = []
    owners, ids, candidates = _owners_for(q, errors)
    out = {"query": q, "name": ids.get("name"), "lei": ids.get("lei"), "gem": ids.get("gem"), "owners": owners,
           "candidates": candidates, "assets": [], "errors": errors, "source": "Climate TRACE (CC BY 4.0)",
           "licence": "CC BY 4.0 — Climate TRACE", "reviewed": REVIEWED}
    if not owners:
        out["note"] = ("Sem dono ligado: nem na tabela revisada nem por LEI → GEM. Candidatos da busca por nome aparecem só para "
                       "revisão. / No linked owner: neither in the reviewed table nor by LEI → GEM. Name-search candidates "
                       "are listed for review only.")
        return out
    asset_ids: list[int] = []
    for o in owners:
        try:
            ids_o, _, _ = _cached(f"owner:{o['id']}", lambda o=o: ct.owner_asset_ids(o["id"]))
            asset_ids += [a for a in ids_o if a not in asset_ids]
            if not o.get("name"):
                o["name"] = _cached(f"ownername:{o['id']}", lambda o=o: ct.owner(o["id"]))[0].get("name")
        except SourceError as e:
            errors.append(f"Climate TRACE {o['id']}: {e}")
    out["assets_total"] = len(asset_ids)
    rows = []
    for aid in asset_ids[:ct.MAX_ASSETS]:
        try:
            rows.append(_cached(f"asset:{aid}", lambda aid=aid: ct.asset(aid))[0])
        except SourceError as e:
            errors.append(f"Climate TRACE asset {aid}: {e}")
            break
    mine = {o["id"] for o in owners}
    for r in rows:
        others = [x for x in r.get("owners") or [] if x.get("id") not in mine]
        r["co_owned"] = bool(others)
        r["co_owners"] = [x.get("name") for x in others][:5]
    rows.sort(key=lambda r: -(r.get("co2e_t") or 0))
    by_sector: dict[str, float] = {}
    by_country: dict[str, float] = {}
    for r in rows:
        if r.get("co2e_t"):
            by_sector[r.get("sector") or "—"] = by_sector.get(r.get("sector") or "—", 0) + r["co2e_t"]
            by_country[r.get("country") or "—"] = by_country.get(r.get("country") or "—", 0) + r["co2e_t"]
    years = sorted({r["year"] for r in rows if r.get("year")})
    out.update(assets=rows, assets_read=len(rows), truncated=len(asset_ids) > len(rows),
               total_co2e_t=sum(r.get("co2e_t") or 0 for r in rows) if rows else None,
               by_sector=dict(sorted(by_sector.items(), key=lambda kv: -kv[1])),
               by_country=dict(sorted(by_country.items(), key=lambda kv: -kv[1])), years=years,
               method="soma bruta por ativo (sem participação); t CO2e GWP-100 / gross sum per asset (no ownership share); t CO2e GWP-100")
    return out


def country(iso3: str, since: int | None = None, to: int | None = None) -> dict:
    iso = (iso3 or "BRA").upper()
    if len(iso) != 3 or not iso.isalpha():
        raise ValueError("CO2: país = código ISO-3 (BRA, USA) / country = ISO-3 code")
    to = to or date.today().year - 1
    since = since or to
    tot, at, stale = _cached(f"country:{iso}:{since}:{to}", lambda: ct.country(iso, since, to))
    secs = []
    try:
        secs = _cached(f"sectors:{iso}:{to}", lambda: ct.country_sectors(iso, to))[0]
    except SourceError:
        secs = []
    secs = sorted([s for s in secs if s.get("co2e_t")], key=lambda s: -s["co2e_t"])
    return {**tot, "since": since, "to": to, "sectors": secs[:40], "ingested_at": at, "stale": stale,
            "source": "Climate TRACE (CC BY 4.0)"}


def h_co2(q, ident):
    return company(ident)


def h_country(q, iso3):
    def year(k):
        v = str((q or {}).get(k) or "").strip()
        if not v:
            return None
        if not v.isdigit() or not 2015 <= int(v) <= 2100:
            raise ValueError(f"CO2: {k} = ano / year")
        return int(v)
    return country(iso3, year("since"), year("to"))


ROUTES_GET = [
    (r"^/api/co2/country/([A-Za-z]+)$", h_country),
    (r"^/api/co2/([A-Za-z0-9.\-]+)$", h_co2),
]
