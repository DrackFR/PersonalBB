"""Rating history, rating changes and rating trends from the ESMA European Rating Platform (docs/sovratings.md).

GET /api/ratinghist?country=BR | issuer=petroleo brasileiro | ticker=PETR4.BZ
        CRPR: current ratings by agency, term and currency, and every action (with press release file names)
GET /api/ratingchanges?days=90&set=sovereign|all       RATC: upgrades, downgrades, outlook changes and new ratings
GET /api/ratingtrends?agency=SP|MOODYS|FITCH           RATT: sovereign upgrades and downgrades per year and the
        average one-year transition matrix of the long-term foreign-currency ratings (computed here)

Source: sources/esma_ratings.py. Actions start on 1 July 2015 (the start of the platform), so trend statistics cover
that window only. The transition matrix is computed from year-end snapshots and is not the agencies' own default
study. Fixtures mode: synthetic, labelled FIXTURE.
"""
from __future__ import annotations

import unicodedata
from datetime import date, timedelta

from . import config, countryref, fixtures
from .net import SourceError, now_iso
from .sources import esma_ratings as E

# scale buckets shared by the agencies (letter grade without the +/- or 1/2/3 modifiers)
BUCKETS = ["AAA", "AA", "A", "BBB", "BB", "B", "CCC", "CC/C", "D"]
NOTCHES = ["AAA", "AA+", "AA", "AA-", "A+", "A", "A-", "BBB+", "BBB", "BBB-", "BB+", "BB", "BB-", "B+", "B", "B-", "CCC+",
           "CCC", "CCC-", "CC", "C", "D"]
MOODYS = ["Aaa", "Aa1", "Aa2", "Aa3", "A1", "A2", "A3", "Baa1", "Baa2", "Baa3", "Ba1", "Ba2", "Ba3", "B1", "B2", "B3",
          "Caa1", "Caa2", "Caa3", "Ca", "C"]
LABELS = {"UP": ("Elevação", "Upgrade"), "DG": ("Rebaixamento", "Downgrade"), "OT": ("Perspectiva/observação", "Outlook/watch"),
          "NW": ("Novo", "New"), "AF": ("Afirmação", "Affirmation"), "WD": ("Retirada", "Withdrawal"),
          "WR": ("Retirada", "Withdrawal"), "DF": ("Default", "Default"), "OR": ("Perspectiva", "Outlook"),
          "SP": ("Suspensão", "Suspension")}


def notch(value: str | None) -> int | None:
    """1 (AAA/Aaa) … 22 (D) of a long-term rating of S&P, Fitch, Moody's, DBRS or Scope; None when unknown."""
    if not value:
        return None
    v = str(value).strip().replace(" ", "")
    for suffix in ("(L)", "(sf)", "u", "p", "*", "e"):
        if v.endswith(suffix) and len(v) > len(suffix):
            v = v[: -len(suffix)]
    v = v.replace("(high)", "+").replace("(low)", "-").replace("(High)", "+").replace("(Low)", "-")
    if v in ("SD", "RD", "D"):
        return 22
    if v in NOTCHES:
        return NOTCHES.index(v) + 1
    return MOODYS.index(v) + 1 if v in MOODYS else None


def bucket(n: int | None) -> str | None:
    if n is None:
        return None
    return BUCKETS[0 if n == 1 else 1 if n <= 4 else 2 if n <= 7 else 3 if n <= 10 else 4 if n <= 13
                   else 5 if n <= 16 else 6 if n <= 19 else 7 if n <= 21 else 8]


def change_of(before: str | None, after: str | None) -> int | None:
    """Notches moved: positive = better. None when either side is not on the long-term scale."""
    a, b = notch(before), notch(after)
    return None if a is None or b is None else a - b


def with_changes(actions: list[dict]) -> list[dict]:
    """Add `from` (the value before each action of the same rating) and `notches`, oldest first per rating."""
    last: dict[str, str] = {}
    out = []
    for a in sorted(actions, key=lambda x: (x.get("date") or "", x.get("code") or "")):
        key = a.get("parent") or ""
        row = dict(a, **{"from": last.get(key)})
        row["notches"] = change_of(row["from"], a.get("value"))
        if a.get("value"):
            last[key] = a["value"]
        out.append(row)
    return out


def trends(parents: dict, actions: list[dict]) -> dict:
    """Upgrades and downgrades per year, and the average one-year transition matrix of the year-end ratings."""
    by_year: dict[str, dict] = {}
    for a in actions:
        year = (a.get("date") or "")[:4]
        if a.get("code") in ("UP", "DG") and year:
            row = by_year.setdefault(year, {"year": int(year), "up": 0, "down": 0})
            row["up" if a["code"] == "UP" else "down"] += 1
    history: dict[str, list] = {}
    for a in sorted(actions, key=lambda x: x.get("date") or ""):
        if a.get("parent") in parents:
            history.setdefault(a["parent"], []).append(a)
    years = sorted({(a.get("date") or "")[:4] for a in actions if a.get("date")})
    matrix = {f: {t: 0 for t in BUCKETS} for f in BUCKETS}
    for events in history.values():
        state: dict[str, str | None] = {}
        current = None
        i = 0
        for year in years:
            end = f"{year}-12-31"
            while i < len(events) and (events[i].get("date") or "") <= end:
                e = events[i]
                i += 1
                if e.get("code") in ("WD", "WR"):
                    current = None
                elif notch(e.get("value")) is not None:
                    current = e["value"]
            state[year] = bucket(notch(current))
        for a, b in zip(years, years[1:]):
            if b < years[-1] and state.get(a) and state.get(b):  # the last year is not complete
                matrix[state[a]][state[b]] += 1
    rows = []
    for f in BUCKETS:
        total = sum(matrix[f].values())
        if total:
            rows.append({"from": f, "n": total, "to": {t: round(100 * matrix[f][t] / total, 1) for t in BUCKETS}})
    return {"years": [by_year[y] for y in sorted(by_year)], "buckets": BUCKETS, "matrix": rows}


def _fixture_records(country: str, issuer: str) -> tuple[list, list]:
    today = date.today()
    parents, actions = [], []
    for i, (key, label, values) in enumerate((("SP", "S&P", ["B+", "BB-", "BB"]), ("FITCH", "Fitch", ["B+", "BB-", "BB"]),
                                             ("MOODYS", "Moody's", ["B1", "Ba2", "Ba1"]))):
        pid = f"{i:032x}"
        parents.append({"id": pid, "agency": key, "agency_name": label, "issuer": issuer, "country": country, "term": "L",
                        "currency": "FC", "value": values[-1], "last_action": "Affirmation", "status": "Stable outlook",
                        "date": (today - timedelta(days=60 + i)).isoformat(), "kind": "fixture", "lei": None})
        for k, v in enumerate(values):
            actions.append({"parent": pid, "code": "NW" if k == 0 else "UP", "label": "", "value": v,
                            "date": (today - timedelta(days=900 - 400 * k + i)).isoformat(), "documents": [], "default": False})
    return parents, actions


def _company_words(ticker: str) -> list[str]:
    """The words of a company's name as the register writes it, from the quote provider's long name."""
    from .sources import yahoo
    code, _, market = ticker.upper().partition(".")
    symbol = f"{code}.SA" if market in ("BZ", "SA") else code
    info = yahoo.quote_summary(symbol, ("price",))
    name = ((info.get("price") or {}).get("longName") or (info.get("price") or {}).get("shortName") or "").strip()
    if not name:
        raise LookupError(f"nome da empresa não encontrado: {ticker} / company name not found")
    return significant_words(name)


_STOP = {"inc", "inc.", "s.a.", "sa", "s/a", "plc", "ag", "nv", "n.v.", "se", "corp", "corp.", "corporation", "company",
         "co", "co.", "ltd", "ltd.", "limited", "group", "holdings", "holding", "the", "cia", "companhia", "-", "&",
         "on", "pn", "adr", "sponsored"}


def significant_words(name: str) -> list[str]:
    name = "".join(c for c in unicodedata.normalize("NFKD", name) if not unicodedata.combining(c))
    words = [w for w in name.replace(",", " ").replace("(", " ").replace(")", " ").split() if w.lower() not in _STOP]
    words = [w.split(".")[0] if w.lower().endswith(".com") else w for w in words]
    return words[:2] or name.split()[:1]


def _one(q, key, default: str = "") -> str:
    v = q.get(key)
    v = v[0] if isinstance(v, list) else v
    return (v or default).strip()


def h_history(q):
    country, issuer, ticker = _one(q, "country"), _one(q, "issuer"), _one(q, "ticker")
    if not (country or issuer or ticker):
        raise ValueError("informe ?country=BR, ?issuer=nome ou ?ticker=PETR4.BZ / give country, issuer or ticker")
    iso = None
    if country:
        iso = countryref.resolve(country) or (country.upper() if len(country) == 2 else None)
        if not iso:
            raise ValueError(f"país desconhecido: {country} / unknown country: {country}")
    if config.MODE == "fixtures":
        parents, actions = _fixture_records(iso or "BR", issuer or ticker or "Sovereign (FIXTURE)")
        ingested, stale = None, False
    else:
        if iso:
            parents, ingested, stale = E.sovereign_ratings(iso)
        else:
            words = issuer.split() if issuer else _company_words(ticker)
            parents, ingested, stale = E.issuer_ratings(words)
            if ticker:  # a short name matches unrelated issuers: keep the listing country's when there are any
                home = "BR" if ticker.upper().endswith((".BZ", ".SA")) else "US"
                parents = [p for p in parents if p["country"] == home] or parents
        if not parents:
            raise LookupError("nenhum rating desse emissor na plataforma da ESMA / no rating of this issuer on the ESMA platform")
        parents.sort(key=lambda p: (p["term"] != "L", p["currency"] != "FC", p["agency"], p["issuer"] or ""))
        actions, _, _ = E.actions_of([p["id"] for p in parents])
    index = {p["id"]: p for p in parents}
    rows = [a for a in with_changes(actions) if a["parent"] in index]
    rows.sort(key=lambda a: a["date"] or "", reverse=True)
    for a in rows:
        p = index[a["parent"]]
        a.update(agency=p["agency"], agency_name=p["agency_name"], term=p["term"], currency=p["currency"], issuer=p["issuer"],
                 label_pt=LABELS.get(a["code"], (a["code"], a["code"]))[0], label_en=LABELS.get(a["code"], (a["code"], a["code"]))[1])
    current = [{**p, "notch": notch(p["value"])} for p in parents]
    return {"country": iso, "issuer": issuer or None, "ticker": ticker or None, "ratings": current, "actions": rows[:600],
            "source": E.SOURCE if config.MODE != "fixtures" else fixtures.SOURCE, "url": E.PAGE, "ingested_at": ingested,
            "stale": stale, "fixture": config.MODE == "fixtures", "fetched_at": now_iso()}


def h_changes(q):
    try:
        days = max(7, min(730, int(_one(q, "days", "90"))))
    except ValueError:
        raise ValueError("days: inteiro de 7 a 730 / integer from 7 to 730") from None
    which = _one(q, "set", "sovereign").lower()
    if which not in ("sovereign", "all"):
        raise ValueError("set: sovereign|all")
    since = (date.today() - timedelta(days=days)).isoformat()
    codes = ("UP", "DG", "DF", "OT", "NW") if which == "sovereign" else ("UP", "DG", "DF")
    if config.MODE == "fixtures":
        parents, actions = _fixture_records("BR", "Brazil (FIXTURE)")
        data, ingested, stale = {"actions": actions, "parents": {p["id"]: p for p in parents}, "total": len(actions)}, None, False
    else:
        data, ingested, stale = E.recent_actions(since, which == "sovereign", codes)
    rows = []
    for a in data["actions"]:
        p = data["parents"].get(a["parent"])
        if not p or (config.MODE != "fixtures" and (p["term"] != "L" or p["currency"] == "LC")):
            continue  # the long-term foreign-currency rating (or the one without a currency, for companies)
        lbl = LABELS.get(a["code"], (a["code"], a["code"]))
        rows.append({"date": a["date"], "code": a["code"], "label_pt": lbl[0], "label_en": lbl[1], "value": a["value"],
                     "detail": a["label"], "agency": p["agency"], "agency_name": p["agency_name"], "issuer": p["issuer"],
                     "country": p["country"], "kind": p["kind"], "documents": a["documents"]})
    return {"rows": rows, "days": days, "set": which, "since": since, "total_actions": data.get("total"),
            "truncated": (data.get("total") or 0) > len(data["actions"]), "source": E.SOURCE, "url": E.PAGE,
            "ingested_at": ingested, "stale": stale, "fixture": config.MODE == "fixtures", "fetched_at": now_iso()}


def h_trends(q):
    which = _one(q, "agency", "SP").upper()
    if which not in ("SP", "MOODYS", "FITCH"):
        raise ValueError("agency: SP|MOODYS|FITCH")
    if config.MODE == "fixtures":
        parents, actions = _fixture_records("BR", "Brazil (FIXTURE)")
        data, ingested, stale = {"parents": {p["id"]: p for p in parents}, "actions": actions}, None, False
    else:
        data, ingested, stale = E.agency_history(which)
    out = trends(data["parents"], data["actions"])
    return {**out, "agency": which, "ratings": len(data["parents"]), "source": E.SOURCE, "url": E.PAGE,
            "ingested_at": ingested, "stale": stale, "fixture": config.MODE == "fixtures", "fetched_at": now_iso(),
            "note_pt": "Calculado dos ratings soberanos de longo prazo em moeda estrangeira desde 07/2015; matriz pela "
                       "posição no fim de cada ano. Não é o estudo de inadimplência da agência.",
            "note_en": "Computed from long-term foreign-currency sovereign ratings since 07/2015; matrix from year-end "
                       "positions. Not the agency's own default study."}


ROUTES_GET = [(r"^/api/ratinghist$", h_history), (r"^/api/ratingchanges$", h_changes), (r"^/api/ratingtrends$", h_trends)]
