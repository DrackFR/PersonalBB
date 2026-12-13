"""STGO / CDRA / SMUN / SPLY / MNPL / PICK: US municipal market from public data.

  GET /api/muni/actions?q=   Dated municipal rating news: headlines naming an agency and an action (GDELT, last 3 months;
                             parsed here, so approximate), Fitch's last state actions, and California reserve draws and
                             defaults (CDIAC DebtWatch). view=changes: California rating changes by agency, dated by the
                             two bond sales between which each happened (CDIAC DebtWatch).
  GET /api/muni/calendar     New-issue pipeline: California sales reported as proposed (issuers must report them before
                             pricing) plus the calendars two advisors and Philadelphia publish (sources/muni_calendars.py),
                             by week, with the coverage stated; California's last 45 days of sales with ratings and TIC.
  GET /api/muni/search?q=    Securities by issuer, issue or CUSIP: California issues (DebtWatch), Texas local debt
                             outstanding, New York authority issues with CUSIP, and the municipal holdings of four ETFs
                             (SEC N-PORT: CUSIP, coupon, maturity, price; needs the user's SEC contact).

  GET /api/muni/ratings?q=   State general-obligation ratings (S&P, Moody's, Fitch; sources/us_state_ratings.py): the
                             composite (mean notch below AAA of the agencies that rate the state), split ratings (agencies
                             ≥ 2 notches apart), the date of Fitch's last action, counts per rating; `q` filters states.
  GET /api/muni/supply       Municipal securities from the Fed's Financial Accounts (Z.1, quarterly, via FRED): amount
                             outstanding, state & local government net issuance (quarterly flow, SAAR) and who holds the
                             market — households, mutual funds, money funds, ETFs, US banks, foreign investors — with
                             shares and their change over a year.
  GET /api/muni/offers?state=&q=   Bonds offered now by one dealer (FMSbonds' public list; sources/muni_offers.py):
                             state, ratings, coupon, maturity, price, yields, with the current and taxable-equivalent
                             yields computed here and the median yield by maturity band.
Not covered: MSRB EMMA (per-CUSIP trades) refuses automated clients; the inventory of other dealers and of dealer
platforms needs an account; the national 30-day visible supply (Bond Buyer / Ipreo) and muni yield curves (MMD / ICE)
are paid.
"""

import re
import statistics
from datetime import date, timedelta

from . import config, fixtures
from .net import SourceError, now_iso
from .sources import gdelt
from .sources import muni_calendars as mc
from .sources import muni_debt as md
from .sources import muni_offers
from .sources import us_state_ratings as sr

FRED = "https://fred.stlouisfed.org/series/"
TOTAL = "BOGZ1FL893062005Q"
ISSUANCE = "BOGZ1FU213162005Q"
HOLDERS = [("BOGZ1LM153062005Q", "Famílias (diretamente)", "Households (direct)"),
           ("BOGZ1LM653062003Q", "Fundos mútuos", "Mutual funds"),
           ("BOGZ1FL633062000Q", "Fundos de money market", "Money market funds"),
           ("BOGZ1LM563062003Q", "ETFs", "ETFs"),
           ("BOGZ1LM763062000Q", "Bancos dos EUA", "US-chartered banks"),
           ("BOGZ1LM263062003Q", "Investidores estrangeiros", "Rest of the world")]


# ------------------------------------------------------------------ ratings

def composite(row: dict) -> float | None:
    xs = [row.get(k) for k in ("sp_notch", "moodys_notch", "fitch_notch") if row.get(k) is not None]
    return statistics.fmean(xs) if xs else None


def label_of(notch: float | None) -> str | None:
    if notch is None:
        return None
    return sr.SP_SCALE[min(len(sr.SP_SCALE) - 1, max(0, round(notch)))]


def ratings_view(rows: list[dict], q: str = "") -> dict:
    qq = (q or "").strip().lower()
    out = []
    for r in rows:
        if qq and qq not in r["state"].lower():
            continue
        c = composite(r)
        ns = [r.get(k) for k in ("sp_notch", "moodys_notch", "fitch_notch") if r.get(k) is not None]
        out.append({**r, "composite": c, "composite_label": label_of(c), "agencies": len(ns),
                    "split": (max(ns) - min(ns)) >= 2 if len(ns) > 1 else False,
                    "triple_a": sum(1 for x in ns if x == 0)})
    out.sort(key=lambda r: (r["composite"] is None, r["composite"] if r["composite"] is not None else 99, r["state"]))
    for i, r in enumerate(out, 1):
        r["rank"] = i if r["composite"] is not None else None
    counts: dict[str, int] = {}
    for r in out:
        if r.get("sp"):
            counts[r["sp"]] = counts.get(r["sp"], 0) + 1
    dist = [{"rating": k, "states": counts[k]} for k in sr.SP_SCALE if k in counts]
    actions = sorted((r for r in out if r.get("fitch_date")), key=lambda r: r["fitch_date"], reverse=True)[:15]
    return {"rows": out, "count": len(out), "sp_distribution": dist,
            "aaa_all": [r["state"] for r in out if r["triple_a"] and r["triple_a"] == r["agencies"]],
            "recent_actions": [{"state": r["state"], "agency": "Fitch", "rating": r["fitch"], "date": r["fitch_date"]} for r in actions]}


def h_ratings(q):
    d = sr.ratings()
    return {**ratings_view(d["rows"], q.get("q") or ""), "source": d["source"], "url": d["url"], "ingested_at": d["ingested_at"],
            "stale": d["stale"], "fixture": d["fixture"], "fetched_at": now_iso(),
            "notes": [{"pt": "Ratings de emissor (obrigação geral) dos estados; compilação da Wikipedia com referência às agências — as listas oficiais pedem login. Composto = média dos degraus abaixo de AAA.",
                       "en": "State general-obligation (issuer) ratings; Wikipedia compilation citing the agencies — the official lists need a sign-in. Composite = mean notches below AAA."},
                      {"pt": "Datas: só a última ação da Fitch está na fonte; ações de S&P e Moody's não têm data gratuita estruturada.",
                       "en": "Dates: only Fitch's last action is in the source; S&P and Moody's actions have no free structured date."}]}


# ------------------------------------------------------------------ supply

def _synthetic(ids: list[str]) -> dict[str, list[tuple[str, float]]]:
    out = {}
    base = {TOTAL: 4.0e6, ISSUANCE: 150e3}
    for k, sid in enumerate(ids):
        v0 = base.get(sid, 2.0e6 / (k + 1))
        pts, d = [], date(date.today().year - 6, 1, 1)
        i = 0
        while d <= date.today():
            pts.append((d.isoformat(), v0 * (1 + 0.01 * i) + (5e3 * ((-1) ** i) if sid == ISSUANCE else 0)))
            m = d.month + 3
            d = date(d.year + (m > 12), (m - 1) % 12 + 1, 1)
            i += 1
        out[sid] = pts
    return out


def _value(points, day):
    v = None
    for d, x in points:
        if d > day:
            break
        v = x
    return v


def supply_view(data: dict[str, list[tuple[str, float]]]) -> dict:
    tot = data.get(TOTAL) or []
    last_d, last_v = tot[-1] if tot else (None, None)
    year_ago = (date.fromisoformat(last_d) - timedelta(days=365)).isoformat() if last_d else None
    holders = []
    named = 0.0
    for sid, pt, en in HOLDERS:
        pts = data.get(sid) or []
        v = _value(pts, last_d) if last_d else None
        d_v = pts[-1][0] if pts else None
        prev = _value(pts, year_ago) if year_ago else None
        tot_prev = _value(tot, year_ago) if year_ago else None
        share = v / last_v * 100 if v is not None and last_v else None
        share_prev = prev / tot_prev * 100 if prev is not None and tot_prev else None
        named += v or 0
        holders.append({"id": sid, "name": [pt, en], "value_bn": v / 1e3 if v is not None else None, "date": d_v,
                        "share": share, "share_chg_1y": share - share_prev if share is not None and share_prev is not None else None,
                        "url": FRED + sid})
    holders.append({"id": None, "name": ["Outros (seguradoras, governos, fundos fechados…)", "Other (insurers, governments, closed-end funds…)"],
                    "value_bn": (last_v - named) / 1e3 if last_v else None, "date": last_d,
                    "share": (last_v - named) / last_v * 100 if last_v else None, "share_chg_1y": None, "computed": True})
    iss = data.get(ISSUANCE) or []
    return {"outstanding_bn": last_v / 1e3 if last_v is not None else None, "date": last_d,
            "outstanding_chg_1y_bn": (last_v - _value(tot, year_ago)) / 1e3 if last_v is not None and _value(tot, year_ago) else None,
            "net_issuance_bn": iss[-1][1] / 1e3 if iss else None, "net_issuance_date": iss[-1][0] if iss else None,
            "holders": holders,
            "history": {"outstanding_bn": [(d, v / 1e3) for d, v in tot[-80:]], "net_issuance_bn": [(d, v / 1e3) for d, v in iss[-80:]]}}


def h_supply(q):
    ids = [TOTAL, ISSUANCE] + [h[0] for h in HOLDERS]
    if config.MODE == "fixtures":
        data, meta = _synthetic(ids), {"source": fixtures.SOURCE, "ingested_at": None, "stale": False, "fixture": True}
    else:
        from .sources import fred
        start = date(date.today().year - 21, 1, 1).isoformat()
        raw, ing, stale = fred.public_many(ids, start, ttl=24 * 3600)
        data = {k: [tuple(p) for p in v] for k, v in raw.items()}
        meta = {"source": "Federal Reserve Z.1 (FRED)", "ingested_at": ing, "stale": stale, "fixture": False}
    return {**supply_view(data), **meta, "url": FRED + TOTAL, "fetched_at": now_iso(),
            "notes": [{"pt": "Contas financeiras do Fed (Z.1, tabela L.212), trimestral, US$ bi. Emissão líquida = fluxo trimestral anualizado dos governos estaduais e locais.",
                       "en": "Fed Financial Accounts (Z.1, table L.212), quarterly, US$ bn. Net issuance = state & local governments' quarterly flow, annualized."},
                      {"pt": "Calendário de novas emissões: MNPL (Califórnia, NY, Meio-Oeste e Filadélfia). A oferta visível nacional e as ofertas de dealers (Bond Buyer / EMMA) não têm fonte gratuita.",
                       "en": "New-issue calendar: MNPL (California, NY, Midwest and Philadelphia). The national visible supply and dealer offerings (Bond Buyer / EMMA) have no free source."}]}


# ------------------------------------------------------------------ rating actions

AGENCIES = (("Moody's", r"\bmoody.?s\b"), ("S&P", r"\bs\s?&\s?p\b|standard\s*(?:&|and)\s*poor"), ("Fitch", r"\bfitch\b"),
            ("KBRA", r"\bkbra\b|\bkroll\b"))
ACTIONS = (("upgrade", r"\bupgrad\w*|\braises?\b|\braised\b|\bboost(?:s|ed)\b"), ("downgrade", r"\bdowngrad\w*|\blowers?\b|\blowered\b|\bcuts?\b"),
           ("outlook", r"\boutlook\b"), ("watch", r"\b(?:credit ?watch|on watch|review for)\b"),
           ("affirm", r"\baffirm\w*|\breaffirm\w*|\bkeeps?\b|\bretains?\b|\bmaintains?\b"), ("assign", r"\bassign\w*|\bearns?\b|\breceives?\b|\bawarded\b"))
_MUNI = re.compile(r"\b(bonds?|general obligation|county|city|town|village|school|district|state|utility|water|authority|"
                   r"university|hospital|airport|port)\b", re.I)
_GRADE = re.compile(r"(?<![A-Za-z0-9])(AAA|AA[+\-]|AA\b|Aaa|Aa[123]|A[123]\b|A[+\-]|Baa[123]|BBB[+\-]?|Ba[123]|BB[+\-]|B[123]\b|Caa[123])")


def headline_action(title: str) -> dict | None:
    """{agencies, action, rating} of a headline that names a rating agency, an action and something municipal."""
    text = re.sub(r"\s+", " ", title or "")
    low = text.lower()
    agencies = [name for name, rx in AGENCIES if re.search(rx, low)]
    if not agencies or not _MUNI.search(text):
        return None
    action = next((name for name, rx in ACTIONS if re.search(rx, low)), None)
    if not action or not re.search(r"\b(rating|ratings|bond|bonds|credit|outlook)\b", low):
        return None
    grade = _GRADE.search(text)
    return {"agencies": agencies, "action": action, "rating": grade.group(1) if grade else None}


def actions_query(q: str) -> str:
    base = '("bond rating" OR "credit rating" OR "general obligation") (Moody OR Fitch OR "S&P Global")'
    term = re.sub(r'[^A-Za-z0-9 .\-]', " ", q or "").strip()
    return (f'"{term}" ' if term else "") + base


def headline_rows(items: list[dict]) -> list[dict]:
    """Newest first, one per (title, date)."""
    out, seen = [], set()
    for it in items:
        hit = headline_action(it.get("title") or "")
        key = re.sub(r"\W+", "", (it.get("title") or "").lower())[:90]
        if not hit or key in seen:
            continue
        seen.add(key)
        out.append({"date": it.get("date"), "title": it.get("title"), "url": it.get("url"), "domain": it.get("domain"), **hit})
    return sorted(out, key=lambda r: r["date"] or "", reverse=True)


def _headlines(q: str) -> tuple[list[dict], str, bool]:
    if config.MODE == "fixtures":
        day = (date.today() - timedelta(days=3)).isoformat()
        items = [{"date": day, "title": "Moody's upgrades Sample County general obligation bonds to Aa1", "url": "https://example.com/a", "domain": "example.com"},
                 {"date": day, "title": "Fitch affirms City of Sample water revenue bonds at AA-; outlook stable", "url": "https://example.com/b", "domain": "example.com"},
                 {"date": day, "title": "Sample city council meets on Tuesday", "url": "https://example.com/c", "domain": "example.com"}]
        return items, now_iso(), False
    got = gdelt.articles(actions_query(q), timespan="3months", maxrecords=250, country="US")
    return got["items"], got["ingested_at"], got["stale"]


def _attempt(errors: list, fn, *a):
    try:
        return fn(*a)
    except (SourceError, ValueError, KeyError, OSError) as exc:
        errors.append(str(exc))
        return None


def changes_view(rows: list[dict], term: str, limit: int = 300) -> dict:
    """California's dated rating changes, filtered by issuer or county, with counts of the last 12 months by agency."""
    t = (term or "").strip().lower()
    picked = [r for r in rows if not t or t in f"{r['issuer']} {r['county']} {r['issue']}".lower()]
    since = (date.today() - timedelta(days=365)).isoformat()
    year: dict = {}
    for r in picked:
        if r["to_date"] >= since:
            a = year.setdefault(r["agency"], {"agency": r["agency"], "upgrades": 0, "downgrades": 0})
            a["upgrades" if r["action"] == "upgrade" else "downgrades"] += 1
    return {"rows": picked[:limit], "total": len(picked), "year": [year[k] for k in sorted(year)]}


def h_changes(q):
    """GET /api/muni/actions?view=changes: rating changes by agency seen between successive California sales. A view of
    its own because the first read of six years of sales takes some seconds."""
    term = (q.get("q") or "").strip()[:80]
    fixture = config.MODE == "fixtures"
    data, ingested, stale = md.ca_rating_changes(date.today())
    return {**changes_view(data["rows"], term), "q": term, "since": data["since"], "sales": data["sales"], "computed": True,
            "source": fixtures.SOURCE if fixture else md.DEBTWATCH, "url": md.DW_PAGE, "ingested_at": ingested, "stale": stale,
            "fixture": fixture, "fetched_at": now_iso(),
            "notes": [{"pt": "Califórnia: mudança do rating de uma agência entre duas vendas do mesmo emissor (mesmo tipo de dívida, fonte de pagamento e distrito), como informado ao CDIAC. A ação ocorreu em algum momento entre as duas datas; a data da agência não é conhecida. Ratings de seguradora, de banco e de curto prazo ficam de fora.",
                       "en": "California: a change in one agency's rating between two sales of the same issuer (same debt type, repayment source and district), as reported to CDIAC. The action happened some time between the two dates; the agency's own date is not known. Insurer, bank and short-term ratings are left out."}]}


def h_actions(q):
    if q.get("view") == "changes":
        return h_changes(q)
    term = (q.get("q") or "").strip()[:80]
    errors: list = []
    fixture = config.MODE == "fixtures"
    stale = False
    headlines, ingested = [], None
    got = _attempt(errors, _headlines, term)
    if got:
        headlines, ingested, stale = headline_rows(got[0]), got[1], got[2]
    fitch = []
    d = _attempt(errors, sr.ratings)
    if d:
        view = ratings_view(d["rows"], term)
        fitch = view["recent_actions"]
        ingested = ingested or d["ingested_at"]
    events = []
    got = _attempt(errors, md.ca_events)
    if got:
        events = [r for r in got[0]["rows"] if not term or term.lower() in f"{r['issuer']} {r['issue']}".lower()]
        ingested = ingested or got[1]
    return {"headlines": headlines, "fitch": fitch, "events": events, "q": term, "errors": errors, "computed": True,
            "source": fixtures.SOURCE if fixture else "GDELT · Wikipedia · CDIAC DebtWatch", "url": md.DW_PAGE,
            "ingested_at": ingested, "stale": stale, "fixture": fixture, "fetched_at": now_iso(),
            "notes": [{"pt": "Manchetes (GDELT, 3 meses) que citam agência e ação; agência, ação e rating são lidos do título (aproximados). Abra o link para conferir.",
                       "en": "Headlines (GDELT, 3 months) naming an agency and an action; agency, action and rating are read from the title (approximate). Open the link to check."},
                      {"pt": "As listas oficiais das agências pedem login ou proíbem leitura automática. Saques de reserva e inadimplências: Califórnia (CDIAC).",
                       "en": "The agencies' own lists need a sign-in or forbid automated reading. Reserve draws and defaults: California (CDIAC)."}]}


# ------------------------------------------------------------------ new-issue pipeline

def week_of(day: str) -> str:
    d = date.fromisoformat(day)
    return (d - timedelta(days=d.weekday())).isoformat()


def calendar_view(proposed: list[dict], today: date) -> dict:
    """Proposed sales split into upcoming (today on) and past sale date (final report pending), totals by week."""
    upcoming = sorted((r for r in proposed if r["sale_date"] and r["sale_date"] >= today.isoformat()),
                      key=lambda r: (r["sale_date"], -(r["principal"] or 0)))
    pending = sorted((r for r in proposed if r["sale_date"] and r["sale_date"] < today.isoformat()),
                     key=lambda r: r["sale_date"], reverse=True)
    weeks: dict = {}
    for r in upcoming:
        w = weeks.setdefault(week_of(r["sale_date"]), {"week": week_of(r["sale_date"]), "deals": 0, "principal": 0.0,
                                                       "competitive": 0.0})
        w["deals"] += 1
        w["principal"] += r["principal"] or 0
        if r["sale_type"] == "Competitive":
            w["competitive"] += r["principal"] or 0
    horizon = (today + timedelta(days=30)).isoformat()
    return {"upcoming": upcoming, "pending": pending, "weeks": [weeks[k] for k in sorted(weeks)],
            "total_30d": sum(r["principal"] or 0 for r in upcoming if r["sale_date"] <= horizon),
            "deals_30d": sum(1 for r in upcoming if r["sale_date"] <= horizon)}


# Where each calendar comes from and what it covers: (source, state, pt, en).
COVERAGE = ((md.DEBTWATCH, "CA", "Califórnia: toda venda proposta por emissor público (registro oficial)",
             "California: every sale a public issuer has proposed (official register)"),
            (mc.FISCAL, "NY", "Nova York: vendas competitivas dos clientes da Fiscal Advisors",
             "New York: competitive sales of Fiscal Advisors' clients"),
            (mc.EHLERS, "MN, WI…", "Meio-Oeste: vendas competitivas dos clientes da Ehlers",
             "Midwest: competitive sales of Ehlers' clients"),
            (mc.PHILA, "PA", "Cidade de Filadélfia: vendas planejadas da própria cidade (por mês)",
             "City of Philadelphia: the city's own planned sales (by month)"))


def other_states(today: date, errors: list) -> tuple[list[dict], list[dict], set[str]]:
    """(dated sales from today on, sales with a month or no date yet, sources that answered) outside California."""
    dated, undated, ok = [], [], set()
    for source in mc.PAGES:
        got = _attempt(errors, mc.upcoming, source)
        if not got:
            continue
        ok.add(source)
        for r in got[0]["rows"]:
            if r["sale_date"]:
                if r["sale_date"] >= today.isoformat():
                    dated.append(r)
            elif not r["sale_month"] or r["sale_month"] >= today.isoformat()[:7]:
                undated.append(r)
    return dated, sorted(undated, key=lambda r: (r["sale_month"] or "9999", -(r["principal"] or 0))), ok


def coverage_rows(upcoming: list[dict], undated: list[dict], ok: set[str]) -> list[dict]:
    out = []
    for source, state, pt, en in COVERAGE:
        mine = [r for r in upcoming + undated if r["source"] == source]
        out.append({"source": source, "state": state, "area_pt": pt, "area_en": en, "ok": source in ok, "sales": len(mine),
                    "principal": sum(r["principal"] or 0 for r in mine), "url": md.DW_PAGE if source == md.DEBTWATCH else mc.PAGES[source]})
    return out


def h_calendar(q):
    errors: list = []
    today = date.today()
    fixture = config.MODE == "fixtures"
    proposed, sold, ingested, stale = [], [], None, False
    got = _attempt(errors, md.ca_proposed, today)
    if got:
        proposed, ingested, stale = [{**r, "source": md.DEBTWATCH} for r in got[0]["rows"]], got[1], got[2]
    ca_ok = got is not None
    got = _attempt(errors, md.ca_sold, today)
    if got:
        sold = sorted(got[0]["rows"], key=lambda r: (r["sale_date"] or "", r["principal"] or 0), reverse=True)
        stale = stale or got[2]
    dated, undated, ok = other_states(today, errors)
    view = calendar_view(proposed + dated, today)
    return {**view, "sold": sold, "undated": undated, "coverage": coverage_rows(view["upcoming"], undated, ok | ({md.DEBTWATCH} if ca_ok else set())),
            "errors": errors, "computed": True,
            "source": fixtures.SOURCE if fixture else " · ".join(x[0] for x in COVERAGE), "url": md.DW_PAGE,
            "ingested_at": ingested, "stale": stale, "fixture": fixture, "fetched_at": now_iso(),
            "notes": [{"pt": "Não é o calendário nacional: cobre a Califórnia inteira (o emissor informa a venda ao CDIAC cerca de 30 dias antes) e o que consultorias e cidades publicam em NY, no Meio-Oeste e na Filadélfia. Datas são previstas e podem mudar.",
                       "en": "Not the national calendar: all of California (issuers report a sale to CDIAC about 30 days ahead) plus what advisors and cities publish for NY, the Midwest and Philadelphia. Dates are expected and can move."},
                      {"pt": "O calendário nacional completo (Bond Buyer / Ipreo) é pago; EMMA recusa robôs; os calendários da Grant Street, BondLink e Parity proíbem leitura automática ou pedem login.",
                       "en": "The complete national calendar (Bond Buyer / Ipreo) is paid; EMMA refuses robots; the Grant Street, BondLink and Parity calendars forbid automated reading or need a login."}]}


# ------------------------------------------------------------------ security search

def fund_matches(docs: list[dict], term: str, today: date, limit: int = 300) -> list[dict]:
    """Holdings whose CUSIP starts with the term or whose issuer / title contains every word; one row per CUSIP."""
    t = term.upper()
    words = t.split()
    out: dict = {}
    for doc in docs:
        for h in doc["holdings"]:
            text = f"{h['issuer'] or ''} {h['title'] or ''}".upper()
            if not (h["cusip"].startswith(t) or all(w in text for w in words)):
                continue
            row = out.get(h["cusip"])
            if row is None:
                as_of = date.fromisoformat(doc["report"]) if doc["report"] else today
                row = out[h["cusip"]] = {**h, "as_of": doc["report"], "funds": [], "held_par": None,
                                         "ytm": md.ytm(h["price"], h["coupon"], h["maturity"], as_of)}
            row["funds"].append(doc["symbol"])
            if h["par"] is not None:
                row["held_par"] = (row["held_par"] or 0) + h["par"]
    rows = sorted(out.values(), key=lambda r: (r["issuer"] or "", r["maturity"] or ""))
    return rows[:limit]


def h_search(q):
    term = re.sub(r"\s+", " ", (q.get("q") or "").strip())[:80]
    if len(term) < 3:
        raise ValueError("q: informe ao menos 3 letras do emissor, emissão ou CUSIP / enter at least 3 characters")
    errors: list = []
    fixture = config.MODE == "fixtures"
    today = date.today()
    parts: dict = {}
    ingested, stale = None, False
    for key, fn in (("ca", md.ca_search), ("tx", md.tx_search), ("ny", md.ny_search)):
        got = _attempt(errors, fn, term)
        parts[key] = got[0] if got else {"rows": []}
        if got:
            ingested, stale = ingested or got[1], stale or got[2]
    funds: dict = {"rows": [], "funds": [], "available": True, "reason": None}
    try:
        docs, errs = md.fund_holdings()
        errors += errs
        funds["rows"] = fund_matches(docs, term, today)
        funds["funds"] = [{"symbol": d["symbol"], "name": d["name"], "report": d["report"], "filed": d["filed"],
                           "holdings": len(d["holdings"]), "url": d["url"]} for d in docs]
    except (SourceError, OSError, ValueError) as exc:
        funds.update(available=False, reason=str(exc))
    return {"q": term, "ca": parts["ca"], "tx": parts["tx"], "ny": parts["ny"], "funds": funds, "errors": errors, "computed": True,
            "source": fixtures.SOURCE if fixture else "CDIAC DebtWatch · Texas BRB · New York open data · SEC N-PORT",
            "url": md.DW_PAGE, "ingested_at": ingested, "stale": stale, "fixture": fixture, "fetched_at": now_iso(),
            "notes": [{"pt": "Não há lista nacional gratuita de todos os CUSIPs (EMMA recusa robôs; CUSIP Global é pago). Aqui: emissões da Califórnia, dívida local do Texas, autarquias de Nova York e a carteira de 4 ETFs de munis.",
                       "en": "No free national list of every CUSIP exists (EMMA refuses robots; CUSIP Global is paid). Here: California issues, Texas local debt, New York authorities and the holdings of 4 muni ETFs."},
                      {"pt": "Preço = valor ÷ principal da carteira na data do relatório; rendimento calculado até o vencimento, ignora resgate antecipado.",
                       "en": "Price = value ÷ par in the fund's holdings at the report date; yield is computed to maturity and ignores calls."}]}


# ------------------------------------------------------------------ dealer offerings

TAX_RATE = 0.37  # top US federal bracket, for the taxable-equivalent yield
BANDS = ((0, 5, "0-5"), (5, 10, "5-10"), (10, 20, "10-20"), (20, 30, "20-30"), (30, 200, "30+"))


def offers_view(rows: list[dict], today: date, state: str = "", term: str = "") -> dict:
    """The offering list filtered by state and description, with the computed yields and the median by maturity band."""
    term = term.strip().upper()
    state = state.strip().upper()
    out = []
    for r in rows:
        if (state and r["state"] != state) or (term and term not in r["description"].upper()):
            continue
        years = None if not r["maturity"] else round((date.fromisoformat(r["maturity"]) - today).days / 365.25, 1)
        current = None if not r["price"] or r["coupon"] is None else round(r["coupon"] / r["price"] * 100, 3)
        # an AMT bond is not tax-free for every holder: no taxable equivalent for it
        tey = None if r["wcy"] is None or r["mark"] == "AMT" else round(r["wcy"] / (1 - TAX_RATE), 3)
        out.append({**r, "years": years, "current_yield": current, "tey": tey, "rated": bool(r["moodys"] or r["sp"])})
    bands = []
    for lo, hi, label in BANDS:
        ys = [r["wcy"] for r in out if r["wcy"] is not None and r["years"] is not None and lo <= r["years"] < hi]
        if ys:
            bands.append({"band": label, "bonds": len(ys), "median_wcy": round(statistics.median(ys), 3), "low": min(ys), "high": max(ys)})
    return {"rows": out, "bands": bands, "states": sorted({r["state"] for r in rows if r["state"]}), "total": len(rows)}


def h_offers(q):
    rows, ingested, stale = muni_offers.offers()
    fixture = config.MODE == "fixtures"
    view = offers_view(rows, date.today(), q.get("state") or "", (q.get("q") or "")[:80])
    return {**view, "tax_rate": TAX_RATE, "computed": True, "source": fixtures.SOURCE if fixture else muni_offers.SOURCE,
            "url": muni_offers.PAGE, "ingested_at": ingested, "stale": stale, "fixture": fixture,
            "notes": [{"pt": "Ofertas de UMA corretora (FMSbonds), lista pública, sujeitas a venda prévia; o preço para negociar é o dela. A lista não traz CUSIP. O estoque de outras corretoras e das plataformas exige conta.",
                       "en": "Offerings of ONE dealer (FMSbonds), public list, subject to prior sale; the price to deal on is theirs. The list has no CUSIP. Other dealers' inventory and dealer platforms need an account."},
                      {"pt": "Calculados aqui: rendimento corrente = cupom ÷ preço; equivalente tributável = pior rendimento ÷ (1 − 37%), sem títulos AMT.",
                       "en": "Computed here: current yield = coupon ÷ price; taxable equivalent = worst-case yield ÷ (1 − 37%), AMT bonds excluded."}]}


ROUTES_GET = [(r"^/api/muni/ratings$", h_ratings), (r"^/api/muni/supply$", h_supply), (r"^/api/muni/actions$", h_actions),
              (r"^/api/muni/calendar$", h_calendar), (r"^/api/muni/search$", h_search), (r"^/api/muni/offers$", h_offers)]
