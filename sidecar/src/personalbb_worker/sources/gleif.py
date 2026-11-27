"""GLEIF API (Global LEI Foundation, keyless, CC0): LEI records, the ISINs mapped to an LEI, and the Level 2
relationships (direct / ultimate accounting parent, direct children) with the reporting exceptions when an entity
declares no parent. Brazilian entities carry their CNPJ in entity.registeredAs ("33.000.167/0001-01"), which is the
exact link CNPJ ↔ LEI used by secmaster; `gem` is the Global Energy Monitor entity id (the owner id Climate TRACE uses).

GLEIF asks for at most 60 requests a minute: the worker spaces calls by MIN_GAP seconds."""

import re
import urllib.parse

from .. import net
from ..net import SourceError

SOURCE = "GLEIF"
BASE = "https://api.gleif.org/api/v1"
MIN_GAP = 1.0
net.MIN_INTERVAL.setdefault(SOURCE, MIN_GAP)
LEI_RE = re.compile(r"^[A-Z0-9]{18}[0-9]{2}$")


def valid_lei(s: str) -> bool:
    """ISO 17442: 20 characters, ISO 7064 mod 97-10 check digits."""
    s = (s or "").strip().upper()
    if not LEI_RE.match(s):
        return False
    return int("".join(str(int(c, 36)) for c in s)) % 97 == 1


def _get(path: str, params: dict | None = None) -> dict:
    url = f"{BASE}{path}" + ("?" + urllib.parse.urlencode(params) if params else "")
    try:
        return net.get_json(url, SOURCE, headers={"Accept": "application/vnd.api+json"})
    except SourceError as e:
        if getattr(e, "status", None) == 404:
            return {"data": None}
        raise


def record(r: dict | None) -> dict | None:
    """The fields the app shows from one lei-records item."""
    if not isinstance(r, dict) or not r.get("attributes"):
        return None
    a = r["attributes"]
    e = a.get("entity") or {}
    reg = a.get("registration") or {}
    addr = e.get("headquartersAddress") or e.get("legalAddress") or {}
    return {
        "lei": a.get("lei") or r.get("id"), "name": (e.get("legalName") or {}).get("name"),
        "jurisdiction": e.get("jurisdiction"), "registered_as": e.get("registeredAs"), "status": e.get("status"),
        "category": e.get("category"), "legal_form": (e.get("legalForm") or {}).get("id"),
        "city": addr.get("city"), "country": addr.get("country"),
        "registration_status": reg.get("status"), "corroboration": reg.get("corroborationLevel"),
        "last_update": (reg.get("lastUpdateDate") or "")[:10] or None, "next_renewal": (reg.get("nextRenewalDate") or "")[:10] or None,
        "gem": a.get("gem"), "ocid": a.get("ocid"), "bic": a.get("bic"),
    }


def by_lei(lei: str) -> dict | None:
    return record(_get(f"/lei-records/{lei.upper()}").get("data"))


def _list(params: dict, size: int = 15) -> list[dict]:
    d = _get("/lei-records", {**params, "page[size]": size})
    return [x for x in (record(r) for r in d.get("data") or []) if x]


def by_isin(isin: str) -> list[dict]:
    return _list({"filter[isin]": isin.upper()})


def cnpj_fmt(cnpj14: str) -> str:
    c = re.sub(r"\D", "", cnpj14 or "")
    return f"{c[:2]}.{c[2:5]}.{c[5:8]}/{c[8:12]}-{c[12:]}" if len(c) == 14 else c


def by_registered_as(value: str) -> list[dict]:
    """Records whose registeredAs equals `value` (a CNPJ is tried formatted, as Brazilian LOUs file it, then bare)."""
    digits = re.sub(r"\D", "", value or "")
    out = _list({"filter[entity.registeredAs]": cnpj_fmt(digits)}) if len(digits) == 14 else []
    return out or _list({"filter[entity.registeredAs]": value})


def by_name(name: str, size: int = 10) -> list[dict]:
    return _list({"filter[entity.legalName]": name}, size)


def isins(lei: str, limit: int = 100) -> list[str]:
    d = _get(f"/lei-records/{lei.upper()}/isins", {"page[size]": limit})
    return [((x.get("attributes") or {}).get("isin")) for x in d.get("data") or [] if (x.get("attributes") or {}).get("isin")]


def parent(lei: str, ultimate: bool = False) -> dict:
    """{"parent": record | None, "exception": reason | None} for the direct (or ultimate) accounting parent."""
    kind = "ultimate" if ultimate else "direct"
    p = record(_get(f"/lei-records/{lei.upper()}/{kind}-parent").get("data"))
    if p:
        return {"parent": p, "exception": None}
    ex = _get(f"/lei-records/{lei.upper()}/{kind}-parent-reporting-exception").get("data") or {}
    reason = ((ex.get("attributes") or {}).get("reason")) if isinstance(ex, dict) else None
    return {"parent": None, "exception": reason}


def children(lei: str, ultimate: bool = False, limit: int = 200) -> tuple[list[dict], int]:
    """(child records, total count) — at most `limit` records (pages of 100)."""
    kind = "ultimate" if ultimate else "direct"
    if limit <= 0:  # the count only
        d = _get(f"/lei-records/{lei.upper()}/{kind}-children", {"page[size]": 1})
        return [], int((((d.get("meta") or {}).get("pagination") or {}).get("total")) or 0)
    out, total, page = [], 0, 1
    while len(out) < limit:
        d = _get(f"/lei-records/{lei.upper()}/{kind}-children", {"page[size]": 100, "page[number]": page})
        rows = [x for x in (record(r) for r in d.get("data") or []) if x]
        total = (((d.get("meta") or {}).get("pagination") or {}).get("total")) or len(rows)
        out += rows
        if not rows or len(out) >= total:
            break
        page += 1
    return out[:limit], total
