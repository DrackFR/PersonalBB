"""NIM / NIM 2: new issue monitor — Brazilian public offerings (CVM), US debt prospectuses (SEC EDGAR) and sovereign
auctions (Treasury, Tesouro Nacional).

  GET /api/nim?market=BR&days=&scope=&q=   CVM Resolução 160 registrations of the last `days` (sources/cvm_ofertas.py):
                                           issuer, security, amount, audience, lead manager, status, incentivised /
                                           sustainable labels; totals by security and by week. scope=debt keeps the
                                           credit instruments (debêntures, notas comerciais, CRI, CRA, FIDC, letras…).
  GET /api/nim?market=US&days=&q=          SEC EDGAR full-text search of 424B2 / 424B5 / FWP filings mentioning
                                           "notes due" (or `q`) in the window: the prospectus supplements and free-writing
                                           prospectuses of new bond and note takedowns (sources/edgar_fts.py; needs the
                                           SEC contact set in Ajustes). Issuers ranked by filings.
  GET /api/nim?market=SOV                  NIM 2: sovereign supply — announced US Treasury auctions (TreasuryDirect) and
                                           the latest results, and the latest Tesouro Nacional auction (BCB Selic), from
                                           auctions.py.
Pricing details of corporate deals (spread talk, books, allocations) are dealer information and not public.
"""

from datetime import date, timedelta

from . import config, fixtures
from .net import SourceError, now_iso

DEBT = ("DEBENTURE", "DEBÊNTURE", "NOTA", "CRI", "CRA", "CERTIFICADO", "FIDC", "LETRA", "CCB", "CPR", "BOND", "TITULO", "TÍTULO")
US_FORMS = ("424B2", "424B5", "FWP")
MAX_ROWS = 500


# ------------------------------------------------------------------ pure

def is_debt(security: str | None) -> bool:
    s = (security or "").upper()
    return any(w in s for w in DEBT)


def week_of(day: str) -> str:
    d = date.fromisoformat(day)
    return (d - timedelta(days=d.weekday())).isoformat()


def br_view(rows: list[dict], days: int, scope: str = "debt", q: str = "", today: date | None = None) -> dict:
    today = today or date.today()
    cut = (today - timedelta(days=days)).isoformat()
    qq = (q or "").strip().upper()
    sel = []
    for r in rows:
        d = r.get("registered") or r.get("requested")
        if not d or d < cut:
            continue
        if scope == "debt" and not is_debt(r.get("security")):
            continue
        if qq and qq not in (r.get("issuer") or "").upper() and qq not in (r.get("security") or "").upper() \
                and qq not in (r.get("lead") or "").upper():
            continue
        sel.append({**r, "date": d})
    sel.sort(key=lambda r: (r["date"], r.get("amount") or 0), reverse=True)
    by_sec: dict[str, dict] = {}
    by_week: dict[str, dict] = {}
    for r in sel:
        s = by_sec.setdefault(r.get("security") or "?", {"security": r.get("security") or "?", "count": 0, "amount": 0.0})
        s["count"] += 1
        s["amount"] += r.get("amount") or 0
        w = by_week.setdefault(week_of(r["date"]), {"week": week_of(r["date"]), "count": 0, "amount": 0.0})
        w["count"] += 1
        w["amount"] += r.get("amount") or 0
    return {"rows": sel[:MAX_ROWS], "count": len(sel), "total_amount": sum(r.get("amount") or 0 for r in sel),
            "by_security": sorted(by_sec.values(), key=lambda x: -x["amount"]), "by_week": [by_week[k] for k in sorted(by_week)],
            "since": cut}


def us_issuers(items: list[dict]) -> list[dict]:
    by: dict[str, dict] = {}
    for it in items:
        x = by.setdefault(it.get("cik") or it.get("company"), {"company": it.get("company"), "cik": it.get("cik"),
                                                             "tickers": it.get("tickers") or [], "filings": 0, "forms": {}, "last": None})
        x["filings"] += 1
        x["forms"][it.get("form")] = x["forms"].get(it.get("form"), 0) + 1
        x["last"] = max(x["last"] or "", it.get("date") or "")
    return sorted(by.values(), key=lambda x: (-x["filings"], x["company"] or ""))


# ------------------------------------------------------------------ markets

def br(days: int, scope: str, q: str) -> dict:
    from .sources import cvm_ofertas
    d = cvm_ofertas.offerings()
    v = br_view(d["rows"], days, scope, q)
    return {"market": "BR", "days": days, "scope": scope, **v, "source": d["source"], "url": d["url"],
            "ingested_at": d["ingested_at"], "stale": d["stale"], "fixture": d["fixture"],
            "notes": [{"pt": "Pedidos de registro de oferta pública na CVM (Resolução 160): valor registrado, não o colocado; ofertas a profissionais costumam ter rito automático.",
                       "en": "Public offering registration requests at the CVM (Resolution 160): amount registered, not placed; offers to professional investors usually take the automatic rite."}]}


def _us_fixture(days: int) -> dict:
    today = date.today()
    items = [{"company": n, "cik": str(i), "tickers": [], "form": f, "date": (today - timedelta(days=i % max(1, days))).isoformat(),
              "desc": "Prospectus supplement", "url": None, "file": "x.htm", "adsh": f"0000-{i}"}
             for i, (n, f) in enumerate([("BANK A", "424B2"), ("BANK A", "424B2"), ("UTILITY B", "424B5"), ("TECH C", "FWP")])]
    return {"total": len(items), "capped": False, "items": items}


def us(days: int, q: str) -> dict:
    until = date.today()
    since = until - timedelta(days=days)
    if config.MODE == "fixtures":
        page, ing, stale, src = _us_fixture(days), None, False, fixtures.SOURCE
    else:
        from .sources import edgar_fts
        page, ing, stale = edgar_fts.search(q=q or '"notes due"', forms=US_FORMS, since=since.isoformat(),
                                            until=until.isoformat(), sort="date")
        src = edgar_fts.SOURCE
    items = page.get("items") or []
    return {"market": "US", "days": days, "q": q or '"notes due"', "forms": list(US_FORMS), "total": page.get("total"),
            "capped": page.get("capped"), "rows": items, "issuers": us_issuers(items), "source": src,
            "url": "https://efts.sec.gov/LATEST/search-index", "ingested_at": ing, "stale": stale,
            "fixture": config.MODE == "fixtures",
            "notes": [{"pt": "424B2: suplementos de MTN e notas estruturadas (bancos); 424B5: emissões de prateleira (bonds corporativos); FWP: termos finais (pricing). Mostra a 1ª página (100) da busca.",
                       "en": "424B2: MTN and structured-note supplements (banks); 424B5: shelf takedowns (corporate bonds); FWP: final terms (pricing). Shows the search's first page (100)."}]}


def sov() -> dict:
    from . import auctions
    out = {"market": "SOV", "errors": {}}
    try:
        u = auctions.us_view({"years": "1"})
        done = [r for r in u["auctions"] if r.get("has_results")]
        out["us_upcoming"] = u["upcoming"]
        out["us_recent"] = done[:25]
        out["us_source"] = {"source": u["source"], "url": u["url"], "ingested_at": u["ingested_at"], "stale": u["stale"]}
    except (SourceError, LookupError, ValueError, KeyError) as e:
        out["us_upcoming"], out["us_recent"], out["errors"]["us"] = [], [], str(e)
    try:
        b = auctions.br_view({"years": "1"})
        out["br_last"] = b["last"]
        out["br_last_date"] = b["last_date"]
        out["br_source"] = {"source": b["source"], "url": b["url"], "ingested_at": b["ingested_at"], "stale": b["stale"]}
    except (SourceError, LookupError, ValueError, KeyError) as e:
        out["br_last"], out["errors"]["br"] = [], str(e)
    out["source"] = "TreasuryDirect + FiscalData + BCB Selic"
    out["fixture"] = config.MODE == "fixtures"
    return out


def h_nim(q):
    market = (q.get("market") or "BR").upper()
    try:
        days = max(1, min(365, int(q.get("days") or (30 if market == "BR" else 7))))
    except ValueError:
        raise ValueError("days: 1 a 365 / days: 1 to 365") from None
    if market == "BR":
        scope = (q.get("scope") or "debt").lower()
        if scope not in ("debt", "all"):
            raise ValueError("scope: debt ou all / scope: debt or all")
        out = br(days, scope, q.get("q") or "")
    elif market == "US":
        out = us(min(days, 90), (q.get("q") or "").strip())
    elif market in ("SOV", "2"):
        out = sov()
    else:
        raise ValueError("market: BR, US ou SOV / market: BR, US or SOV")
    out["fetched_at"] = now_iso()
    return out


ROUTES_GET = [(r"^/api/nim$", h_nim)]
