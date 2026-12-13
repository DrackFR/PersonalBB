"""ESMA European Rating Platform (ERP): rating actions published by the agencies registered in the EU (keyless).

The public register search of ESMA is a Solr index (registers.esma.europa.eu/solr/esma_registers_radar, checked
2026-12-12: about 1.4 million rating records and 10.5 million actions since 1 July 2015). Two kinds of document:

* "radar" (parent): one rating — agency, issuer, country, sovereign / corporate type, long or short term, local or
  foreign currency, current value, last action, status.
* "action" (child, linked by parent_id): one event of that rating — new, upgrade, downgrade, outlook or watch change
  ("OT"), affirmation, withdrawal, default — with its date, value and the agency's press release file names.

Coverage is what the EU regulation asks of the agencies (ratings issued or endorsed in the EU, which includes the
global sovereign books of S&P, Moody's, Fitch, DBRS, Scope, JCR and others). It is not a licence to redistribute:
the panels show it to the user who asked and keep it only in the local cache.
"""
from __future__ import annotations

import re
import urllib.parse

from ..kvcache import cached
from ..net import SourceError, get_json

SOURCE = "ESMA European Rating Platform"
PAGE = "https://registers.esma.europa.eu/publication/searchRegister?core=esma_registers_radar"
API = "https://registers.esma.europa.eu/solr/esma_registers_radar/select"
TTL = 12 * 3600
BATCH = 24  # ids per request: the server refuses long URLs (HTTP 431)
SOVEREIGN = 'ratedObjectCode:isr AND ratingTypeSubtype:"sovereign and public finance / state rating"'
ISSUER = "ratedObjectCode:isr"
PARENT_FIELDS = ("id,craName,issuerName,countryCode,timeHorizonType,localForeignCurrencyCode,ratingValueLabel,"
                 "lastActionTypeLabel,ratingStatusLabel,racValidityDatetimeStr,ratingTypeSubtype,issuerLeiCode")
ACTION_FIELDS = ("parent_id,actionsActionType,actionsActionTypeLabel,actionsRatingValueLabel,"
                 "actionsRacValidityDatetimeStr,actionsPressReleases,actionsDefaultFlag")
AGENCIES = (("SP", "standard & poor", "S&P"), ("SP", "s&p", "S&P"), ("MOODYS", "moody", "Moody's"),
            ("FITCH", "fitch", "Fitch"), ("DBRS", "dbrs", "DBRS Morningstar"), ("SCOPE", "scope", "Scope"),
            ("JCR", "japan credit", "JCR"), ("KBRA", "kroll", "KBRA"), ("EIU", "economist", "EIU"),
            ("CI", "capital intelligence", "Capital Intelligence"), ("HR", "hr ratings", "HR Ratings"),
            ("CREDITREFORM", "creditreform", "Creditreform"), ("ARC", "arc ratings", "ARC"),
            ("ACRA", "acra", "ACRA Europe"), ("RAEX", "expert ra", "Expert RA"), ("BCRA", "bcra", "BCRA"),
            ("ETHIFINANCE", "ethifinance", "EthiFinance"))
_ACTION_CODES = ("NW", "UP", "DG", "OR", "OT", "AF", "WD", "WR", "DF", "SP")
_PRESS = re.compile(r'name="fileName">([^<]+)<')


def agency(cra_name: str | None) -> tuple[str, str]:
    """(key, display name) of an agency from the register's legal name."""
    low = (cra_name or "").lower()
    for key, needle, label in AGENCIES:
        if needle in low:
            return key, label
    return (cra_name or "?")[:12].upper(), cra_name or "?"


def _quote(value: str) -> str:
    return '"' + value.replace("\\", " ").replace('"', " ") + '"'


def select(q: str, fl: str, rows: int = 500, sort: str | None = None, fq: list[str] | None = None) -> tuple[list[dict], int]:
    params = [("q", q), ("fl", fl), ("rows", str(rows)), ("wt", "json")]
    params += [("fq", f) for f in fq or []]
    if sort:
        params.append(("sort", sort))
    body = get_json(f"{API}?{urllib.parse.urlencode(params)}", SOURCE, timeout=120)
    resp = (body or {}).get("response")
    if not isinstance(resp, dict) or not isinstance(resp.get("docs"), list):
        raise SourceError(SOURCE, "resposta inesperada da plataforma / unexpected answer from the platform")
    return resp["docs"], int(resp.get("numFound") or 0)


# ------------------------------------------------------------------ parsing (pure)

def parse_parent(d: dict) -> dict:
    key, label = agency(d.get("craName"))
    status = d.get("ratingStatusLabel")
    return {"id": d.get("id"), "agency": key, "agency_name": label, "issuer": d.get("issuerName"),
            "country": d.get("countryCode"), "term": d.get("timeHorizonType"),
            "currency": d.get("localForeignCurrencyCode"), "value": d.get("ratingValueLabel"),
            "last_action": d.get("lastActionTypeLabel"), "status": None if status in (None, "None") else status,
            "date": d.get("racValidityDatetimeStr"), "kind": d.get("ratingTypeSubtype"), "lei": d.get("issuerLeiCode")}


def parse_action(d: dict) -> dict:
    return {"parent": d.get("parent_id"), "code": d.get("actionsActionType"), "label": d.get("actionsActionTypeLabel"),
            "value": d.get("actionsRatingValueLabel"), "date": d.get("actionsRacValidityDatetimeStr"),
            "documents": _PRESS.findall(d.get("actionsPressReleases") or "")[:4],
            "default": d.get("actionsDefaultFlag") == "Yes"}


def issuer_query(words: list[str]) -> str:
    """Parents whose issuer name has the words in order (the field is not tokenised: wildcards)."""
    clean = [w for w in (re.sub(r"[^0-9A-Za-zÀ-ÿ&]+", "", w) for w in words) if w]
    if not clean:
        raise ValueError("informe o nome do emissor / give the issuer name")
    pattern = "*" + "*".join(clean) + "*"
    return f"entity_type:radar AND {ISSUER} AND issuerName:{pattern}"


# ------------------------------------------------------------------ fetching

def sovereign_ratings(country: str) -> tuple[list[dict], str, bool]:
    """Every sovereign rating record of one country (ISO-2)."""
    iso = re.sub(r"[^A-Z]", "", country.upper())[:2]

    def fetch():
        docs, _ = select(f"entity_type:radar AND {SOVEREIGN} AND countryCode:{iso}", PARENT_FIELDS, 300)
        return [parse_parent(d) for d in docs]

    return cached(f"esma:sov:{iso}", TTL, fetch)


def issuer_ratings(words: list[str]) -> tuple[list[dict], str, bool]:
    q = issuer_query(words)

    def fetch():
        docs, _ = select(q, PARENT_FIELDS, 200, "racValidityDatetime desc")
        return [parse_parent(d) for d in docs]

    return cached(f"esma:issuer:{q.rsplit(':', 1)[1].lower()}", TTL, fetch)


def actions_of(ids: list[str], rows: int = 2000) -> tuple[list[dict], str, bool]:
    """Every action of the given rating records, newest first."""
    ids = sorted({i for i in ids if re.fullmatch(r"[0-9a-f]{16,}", i or "")})[:80]
    if not ids:
        raise LookupError("sem ratings para mostrar / no ratings to show")

    def fetch():
        out = []
        for k in range(0, len(ids), BATCH):
            docs, _ = select("parent_id:(" + " OR ".join(ids[k:k + BATCH]) + ")", ACTION_FIELDS, rows,
                             "actionsRacValidityDatetime desc")
            out += [parse_action(d) for d in docs]
        out.sort(key=lambda a: a["date"] or "", reverse=True)
        return out

    return cached(f"esma:actions:{hash_ids(ids)}", TTL, fetch)


def hash_ids(ids: list[str]) -> str:
    import hashlib
    return hashlib.sha1(",".join(ids).encode()).hexdigest()[:16]


def parents_by_id(ids: list[str]) -> list[dict]:
    out = []
    ids = sorted({i for i in ids if re.fullmatch(r"[0-9a-f]{16,}", i or "")})
    for k in range(0, len(ids), BATCH):
        docs, _ = select("id:(" + " OR ".join(ids[k:k + BATCH]) + ")", PARENT_FIELDS, BATCH)
        out += [parse_parent(d) for d in docs]
    return out


def recent_actions(since: str, sovereign: bool = True, codes: tuple = ("UP", "DG", "DF", "OT", "NW"),
                   rows: int = 400) -> tuple[dict, str, bool]:
    """{"actions": [...], "parents": {id: parent}} of the actions since a day (YYYY-MM-DD)."""
    base = SOVEREIGN if sovereign else ISSUER
    codes = tuple(c for c in codes if c in _ACTION_CODES)

    def fetch():
        fq = [f"actionsRacValidityDatetime:[{since}T00:00:00Z TO *]",
              "actionsActionType:(" + " ".join(f'"{c}"' for c in codes) + ")"]
        docs, total = select('{!child of="entity_type:radar"}(entity_type:radar AND ' + base + ")", ACTION_FIELDS, rows,
                             "actionsRacValidityDatetime desc", fq)
        actions = [parse_action(d) for d in docs]
        parents = {p["id"]: p for p in parents_by_id([a["parent"] for a in actions])}
        return {"actions": actions, "parents": parents, "total": total}

    return cached(f"esma:recent:{since}:{int(sovereign)}:{''.join(codes)}:{rows}", 6 * 3600, fetch)


def agency_history(agency_word: str) -> tuple[dict, str, bool]:
    """All long-term foreign-currency sovereign records of one agency with all their actions (for trend statistics)."""
    word = {"SP": "standard*", "MOODYS": "moody*", "FITCH": "fitch*"}[agency_word]

    def fetch():
        # the register does not index the term and currency fields (a filter on them matches nothing): filtered here
        docs, _ = select(f"entity_type:radar AND {SOVEREIGN} AND craName:{word}", PARENT_FIELDS, 2000)
        parents = {p["id"]: p for p in (parse_parent(d) for d in docs) if p["term"] == "L" and p["currency"] == "FC"}
        actions = []
        ids = sorted(parents)
        for k in range(0, len(ids), BATCH):
            got, _ = select("parent_id:(" + " OR ".join(ids[k:k + BATCH]) + ")",
                            "parent_id,actionsActionType,actionsRatingValueLabel,actionsRacValidityDatetimeStr", 10000,
                            "actionsRacValidityDatetime asc")
            actions += [parse_action(d) for d in got]
        if not actions:
            raise SourceError(SOURCE, "sem ações de rating / no rating actions")
        return {"parents": parents, "actions": actions}

    return cached(f"esma:history:{agency_word}", 7 * 86400, fetch)
