"""CAL (WECO): economic calendar for Brazil and the US, with times, prior/actual values and the Focus consensus.

Brazil: IBGE releases (official calendar API), Copom decisions and minutes (dates from the yearly calendar
Comunicado, times fixed in it: 18:30 and 08:00 BRT), Focus report (weekly, first business day; time not
published). US: BLS/BEA/Census/Fed releases from FRED release dates (needs the free key) at each agency's
standard release time in ET, and FOMC decisions (federalreserve.gov calendar, statement 14:00 ET).

Values come from the series the panel already uses (SGS/FRED): for an IBGE release the reference month
picks the actual and the prior; for a US release the most recent past occurrence gets the latest
observation as "actual" and upcoming ones show it as "prior". Consensus = Focus median (IPCA month,
Selic per Copom meeting) — the only free survey.

Market feeds (globalcal: TradingView, ForexFactory as fallback/cross-check; unofficial, personal use): with
feeds=1 (the UI's default) they fill the consensus — and prior/actual where no series exists — of the official
rows and add the releases the official sources do not list; region=GLOBAL (optionally countries=EU,JP,…) adds
every other country. Official rows stay authoritative.
"""

import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone

from . import config, fixtures, globalcal, store
from .calendar_br import is_business_day
from .kvcache import cached
from .net import SourceError, get_json
from .sources import bcb_site, fed, ibge

TTL = 12 * 3600
WEEK = 7 * 86400
BACK, AHEAD = 60, 150  # days around today fetched from each source (requests are cut to this window)

# IBGE title → key, label pt, label en, importance (3 high … 1 low), SGS series, Focus monthly key
BR_RELEASES = {
    "Índice Nacional de Preços ao Consumidor Amplo": ("IPCA", "IPCA — inflação oficial", "IPCA — CPI", 3, "SGS:433", "IPCA"),
    "Índice Nacional de Preços ao Consumidor Amplo 15": ("IPCA15", "IPCA-15 — prévia da inflação", "IPCA-15 — mid-month CPI", 3, "SGS:7478", None),
    "Índice Nacional de Preços ao Consumidor": ("INPC", "INPC", "INPC — wage-earner CPI", 2, "SGS:188", None),
    "Sistema de Contas Nacionais Trimestrais": ("PIB", "PIB trimestral", "Quarterly GDP", 3, None, None),
    "Pesquisa Nacional por Amostra de Domicílios Contínua Mensal": ("PNAD", "Desemprego (PNAD Contínua)", "Unemployment (PNAD)", 3, "SGS:24369", None),
    "Pesquisa Industrial Mensal: Produção Física - Brasil": ("PIM", "Produção industrial (PIM-PF)", "Industrial production", 2, None, None),
    "Pesquisa Mensal de Comércio": ("PMC", "Vendas no varejo (PMC)", "Retail sales (PMC)", 2, None, None),
    "Pesquisa Mensal de Serviços": ("PMS", "Volume de serviços (PMS)", "Services volume (PMS)", 2, None, None),
    "Índice de Preços ao Produtor - Indústrias Extrativas e de Transformação": ("IPP", "IPP — preços ao produtor", "Producer prices (IPP)", 1, None, None),
}
# FRED release id → key, label pt, label en, importance, release time ET, FRED series, transform (level | mom % | diff)
US_RELEASES = {
    50: ("PAYROLL", "Relatório de emprego (payroll)", "Employment Situation (payrolls)", 3, "08:30", "FRED:PAYEMS", "diff"),
    10: ("CPI", "CPI — inflação ao consumidor", "CPI", 3, "08:30", "FRED:CPIAUCSL", "mom"),
    53: ("GDP", "PIB (estimativa)", "GDP", 3, "08:30", "FRED:A191RL1Q225SBEA", "level"),
    54: ("PCE", "Renda e gastos pessoais (núcleo PCE)", "Personal income and outlays (core PCE)", 3, "08:30", "FRED:PCEPILFE", "mom"),
    46: ("PPI", "PPI — preços ao produtor", "PPI", 2, "08:30", "FRED:PPIFIS", "mom"),
    9: ("RETAIL", "Vendas no varejo", "Retail sales", 2, "08:30", "FRED:RSAFS", "mom"),
    13: ("IP", "Produção industrial", "Industrial production", 2, "09:15", "FRED:INDPRO", "mom"),
    192: ("JOLTS", "JOLTS — vagas abertas", "JOLTS job openings", 2, "10:00", "FRED:JTSJOL", "level"),
    11: ("ECI", "Índice de custo do emprego", "Employment Cost Index", 2, "08:30", None, None),
    51: ("TRADE", "Balança comercial", "International trade", 2, "08:30", None, None),
    194: ("ADP", "Emprego privado ADP", "ADP employment", 2, "08:15", None, None),
    180: ("CLAIMS", "Pedidos de seguro-desemprego", "Initial jobless claims", 1, "08:30", "FRED:ICSA", "level"),
    27: ("HOUSING", "Construções iniciadas", "Housing starts", 1, "08:30", "FRED:HOUST", "level"),
    91: ("UMICH", "Confiança do consumidor (Michigan)", "Michigan consumer sentiment", 1, "10:00", "FRED:UMCSENT", "level"),
}
# Units for series whose catalogue entry has none (fred.CATALOG only covers the MACRO US tiles).
UNITS = {"FRED:PAYEMS": "mil", "FRED:A191RL1Q225SBEA": "% t/t anualiz.", "FRED:JTSJOL": "mil", "FRED:ICSA": "pedidos",
         "FRED:HOUST": "mil anualiz.", "FRED:UMCSENT": "índice", "FRED:DFEDTARU": "% (teto)"}


# ------------------------------------------------------------------ time helpers (no tz database needed)

def us_eastern_offset(d: date) -> int:
    """Hours behind UTC in US Eastern time on day d (DST: 2nd Sunday of March → 1st Sunday of November)."""
    mar = date(d.year, 3, 8)
    nov = date(d.year, 11, 1)
    start = mar + timedelta(days=(6 - mar.weekday()) % 7)
    end = nov + timedelta(days=(6 - nov.weekday()) % 7)
    return 4 if start <= d < end else 5


def et_to_utc(d: date, hhmm: str) -> str:
    h, m = map(int, hhmm.split(":"))
    return (datetime(d.year, d.month, d.day, h, m) + timedelta(hours=us_eastern_offset(d))).strftime("%Y-%m-%dT%H:%M:%SZ")


def brt_to_utc(d: date, hhmm: str) -> str:
    """Brasília has been UTC-3 all year since 2019 (no daylight saving)."""
    h, m = map(int, hhmm.split(":"))
    return (datetime(d.year, d.month, d.day, h, m) + timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M:%SZ")


def next_tuesday(d: date) -> date:
    return d + timedelta(days=(1 - d.weekday()) % 7 or 7)


def first_business_day_of_week(monday: date) -> date:
    d = monday
    while not is_business_day(d):
        d += timedelta(days=1)
    return d


def _event(**kw) -> dict:
    return {"time_known": True, "series": None, "cmd": None, "url": None, "ref": None, "detail": None,
            "prior": None, "actual": None, "consensus": None, **kw}


# ------------------------------------------------------------------ event builders (pure)

def ibge_events(rows: list[dict]) -> list[dict]:
    out = []
    for r in rows:
        spec = BR_RELEASES.get(r["title"])
        key, pt, en, imp, series, focus_key = spec or (None, r["title"], r["title"], 1, None, None)
        ref = r.get("ref")
        if key == "PIB" and r.get("ref_month"):
            ref = f"{(r['ref_month'] - 1) // 3 + 1}T{r['ref_year']}"
        out.append(_event(id=r["id"], key=key, at=r["at"], date=r["at"][:10], country="BR", title=[pt, en], detail=r["title"],
                          ref=ref, ref_month=r.get("ref_month"), ref_year=r.get("ref_year"), source=ibge.SOURCE, importance=imp,
                          kind="release", series=series, cmd=f"SERIES {series}" if series else None, url=r.get("link") or ibge.URL,
                          focus=focus_key))
    return out


def copom_events(calendars: list[dict], statements: list[dict]) -> list[dict]:
    """Decision (2nd day, 18:30 BRT) and minutes (next Tuesday, 08:00 BRT) of every ordinary meeting."""
    by_date = {s["date"]: s for s in statements}
    out = []
    for cal in calendars:
        for k, (d1, d2) in enumerate(cal["meetings"], start=1):
            d1, d2 = date.fromisoformat(d1), date.fromisoformat(d2)
            st = by_date.get(d2.isoformat())
            out.append(_event(id=f"copom:{d2}", key="COPOM", at=brt_to_utc(d2, "18:30"), date=d2.isoformat(), country="BR",
                              title=[f"Copom — decisão da Selic ({k}ª de {cal['year']})", f"Copom rate decision ({k}/{cal['year']})"],
                              detail=f"Reunião {d1:%d/%m}–{d2:%d/%m}", ref=f"R{k}/{cal['year']}", source=bcb_site.SOURCE,
                              importance=3, kind="decision", series="SGS:432", cmd="FOCUS COPOM", url=bcb_site.URL,
                              actual={"value": st["selic"], "unit": "% a.a."} if st and st.get("selic") is not None else None))
            m = next_tuesday(d2)
            out.append(_event(id=f"copom-ata:{d2}", key="COPOM_ATA", at=brt_to_utc(m, "08:00"), date=m.isoformat(), country="BR",
                              title=[f"Ata do Copom ({k}ª de {cal['year']})", f"Copom minutes ({k}/{cal['year']})"],
                              source=bcb_site.SOURCE, importance=2, kind="minutes", url=bcb_site.URL))
    return out


def focus_events(start: date, end: date) -> list[dict]:
    out = []
    monday = start - timedelta(days=start.weekday())
    while monday <= end:
        d = first_business_day_of_week(monday)
        if start <= d <= end:
            out.append(_event(id=f"focus:{d}", key="FOCUS", at=None, time_known=False, date=d.isoformat(), country="BR",
                              title=["Relatório Focus (expectativas)", "Focus survey (expectations)"], source="BCB Focus",
                              importance=2, kind="survey", cmd="FOCUS", url="https://www.bcb.gov.br/publicacoes/focus"))
        monday += timedelta(days=7)
    return out


def fomc_events(meetings: list[dict]) -> list[dict]:
    out = []
    for m in meetings:
        d = date.fromisoformat(m["end"])
        out.append(_event(id=f"fomc:{d}", key="FOMC", at=et_to_utc(d, "14:00"), date=d.isoformat(), country="US",
                          title=["FOMC — decisão de juros" + (" (com projeções)" if m["sep"] else ""),
                                 "FOMC rate decision" + (" (with projections)" if m["sep"] else "")],
                          detail=f"{m['start']} → {m['end']}", source=fed.SOURCE, importance=3, kind="decision",
                          series="FRED:DFEDTARU", cmd="SERIES FRED:DFEDTARU", url=fed.URL))
    return out


def fred_events(dates_by_release: dict[int, list[str]]) -> list[dict]:
    out = []
    for rid, dates in dates_by_release.items():
        key, pt, en, imp, hhmm, series, transform = US_RELEASES[rid]
        for ds in dates:
            d = date.fromisoformat(ds)
            out.append(_event(id=f"fred:{rid}:{ds}", key=key, at=et_to_utc(d, hhmm), date=ds, country="US", title=[pt, en],
                              source="FRED", importance=imp, kind="release", series=series, transform=transform,
                              cmd=f"SERIES {series}" if series else None,
                              url=f"https://fred.stlouisfed.org/releases/calendar?rid={rid}"))
    return out


def _value(obs: list[dict], i: int, transform: str | None, unit: str) -> dict | None:
    """Observation i (negative = from the end) as shown in the calendar, with the period it refers to."""
    if len(obs) < abs(i) + (1 if transform in ("mom", "diff") else 0):
        return None
    cur = obs[i]
    if transform in ("mom", "diff"):
        prev = obs[i - 1]
        if not prev["value"]:
            return None
        if transform == "mom":
            v, unit = (cur["value"] / prev["value"] - 1) * 100, "% m/m"
        else:
            v, unit = cur["value"] - prev["value"], f"Δ {unit}".strip()
    else:
        v = cur["value"]
    return {"value": v, "period": cur["date"], "unit": unit}


def attach_values(events: list[dict], series: dict[str, dict], today: date, now: datetime | None = None) -> None:
    """Fill prior/actual from the series observations (see module docstring).

    now (UTC): a US release dated today whose time `at` is still ahead counts as upcoming (prior = latest
    observation, no actual) — before 08:30 ET the series still ends at the previous release. Without now,
    rows are split by date only."""
    now_iso = now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if now else None

    def released(e: dict) -> bool:
        if e["date"] > today.isoformat():
            return False
        return not (now_iso and e["date"] == today.isoformat() and e.get("at") and e["at"] > now_iso)

    latest_past: dict[str, str] = {}
    for e in events:
        if e["country"] == "US" and e["kind"] == "release" and released(e):
            latest_past[e["key"]] = max(latest_past.get(e["key"], ""), e["date"])
    for e in events:
        s = series.get(e.get("series") or "")
        obs = [o for o in (s or {}).get("obs", []) if o["value"] is not None]
        if not obs:
            continue
        unit = UNITS.get(e["series"]) or s.get("unit", "")
        if e["country"] == "BR" and e["kind"] == "release" and e.get("ref_month"):
            ref = f"{e['ref_year']}-{e['ref_month']:02d}-01"
            idx = next((i for i, o in enumerate(obs) if o["date"] == ref), None)
            if idx is not None:
                e["actual"] = {"value": obs[idx]["value"], "period": ref, "unit": unit}
                e["prior"] = {"value": obs[idx - 1]["value"], "period": obs[idx - 1]["date"], "unit": unit} if idx else None
            elif obs[-1]["date"] < ref:
                e["prior"] = {"value": obs[-1]["value"], "period": obs[-1]["date"], "unit": unit}
        elif e["key"] in ("COPOM", "FOMC"):
            before = [o for o in obs if o["date"] <= e["date"]]
            after = [o for o in obs if o["date"] > e["date"]]
            if before:
                e["prior"] = {"value": before[-1]["value"], "period": before[-1]["date"], "unit": unit}
            if e["key"] == "FOMC" and after and e["date"] < today.isoformat():
                e["actual"] = {"value": after[0]["value"], "period": after[0]["date"], "unit": unit}
        elif e["country"] == "US":
            v = _value(obs, -1, e.get("transform"), unit)
            if not released(e):
                e["prior"] = v
            elif e["date"] == latest_past.get(e["key"]):
                e["actual"] = v
                e["prior"] = _value(obs, -2, e.get("transform"), unit)


def attach_consensus(events: list[dict], monthly: dict | None, copom: dict | None, today: date) -> None:
    """Focus medians for upcoming IPCA releases (by reference month) and Copom decisions (by meeting)."""
    months = {m["month"]: m for m in (monthly or {}).get("months", [])}
    meetings = {m["meeting"]: m for m in (copom or {}).get("meetings", [])}
    for e in events:
        if e["date"] < today.isoformat():
            continue
        if e.get("focus") == "IPCA" and e.get("ref") in months:
            m = months[e["ref"]]
            e["consensus"] = {"value": m["median"], "unit": "% a.m.", "source": "Focus", "resp": m["resp"], "date": monthly["date"]}
        elif e["key"] == "COPOM" and e.get("ref") in meetings:
            m = meetings[e["ref"]]
            e["consensus"] = {"value": m["median"], "unit": "% a.a.", "source": "Focus", "resp": m["resp"], "date": copom["date"]}


# ------------------------------------------------------------------ loading

def _window() -> tuple[date, date]:
    t = date.today()
    return t - timedelta(days=BACK), t + timedelta(days=AHEAD)


def _fred_dates(rid: int, lo: date, hi: date) -> list[str]:
    q = urllib.parse.urlencode({"release_id": rid, "api_key": config.FRED_API_KEY, "file_type": "json", "realtime_start": lo.isoformat(),
                                "realtime_end": hi.isoformat(), "include_release_dates_with_no_data": "true", "sort_order": "asc",
                                "limit": 1000})
    d = get_json(f"https://api.stlouisfed.org/fred/release/dates?{q}", "FRED")
    return [x["date"] for x in d.get("release_dates", []) if lo.isoformat() <= x["date"] <= hi.isoformat()]


def _copom_calendars() -> list[dict]:
    y = date.today().year
    out = []
    for n in bcb_site.calendar_notices():
        if y - 1 <= n["year"] <= y + 1:
            meetings = bcb_site.parse_meetings(bcb_site.notice_text(n["number"]), n["year"])
            out.append({**n, "meetings": [(a.isoformat(), b.isoformat()) for a, b in meetings]})
    return out


def _load(region: str) -> tuple[list[dict], dict]:
    lo, hi = _window()
    status: dict[str, dict] = {}
    events: list[dict] = []

    def take(name: str, fn):
        try:
            data, ingested, stale = fn()
            status[name] = {"ingested_at": ingested, "stale": stale, "error": None}
            return data
        except (SourceError, ValueError, KeyError, LookupError) as e:
            status[name] = {"ingested_at": None, "stale": True, "error": str(e)}
            return None

    if region in ("ALL", "BR"):
        rows = take("IBGE", lambda: cached("cal:ibge", TTL, lambda: ibge.releases(lo, hi)))
        events += ibge_events(rows or [])
        cals = take("Copom (BCB)", lambda: cached("cal:copom", WEEK, _copom_calendars))
        sts = take("Comunicados Copom", lambda: cached("cal:copom-st", 6 * 3600, lambda: bcb_site.statements(12)))
        events += copom_events(cals or [], sts or [])
        events += focus_events(lo, hi)
    if region in ("ALL", "US"):
        mts = take("FOMC (Fed)", lambda: cached("cal:fomc", WEEK, fed.meetings))
        events += fomc_events(mts or [])
        if config.FRED_API_KEY:
            store.db()

            def one(rid):
                try:
                    return rid, cached(f"cal:fred:{rid}", TTL, lambda: _fred_dates(rid, lo, hi)), None
                except SourceError as e:
                    return rid, None, str(e)

            with ThreadPoolExecutor(max_workers=4) as pool:
                got = list(pool.map(one, US_RELEASES))
            errs = [e for _, _, e in got if e]
            status["FRED (agenda EUA)"] = {"ingested_at": min((g[1] for _, g, _ in got if g), default=None),
                                           "stale": any(g[2] for _, g, _ in got if g), "error": "; ".join(sorted(set(errs))) or None}
            events += fred_events({rid: g[0] for rid, g, _ in got if g})
        else:
            status["FRED (agenda EUA)"] = {"ingested_at": None, "stale": True, "error": "FRED_API_KEY ausente — cadastre em SOURCES / FRED_API_KEY missing; add it in SOURCES"}
    return events, status


def _fixture_events(start: date, end: date) -> list[dict]:
    out, d, i = [], start, 0
    while d <= end:
        if is_business_day(d):
            i += 1
            if i % 3 == 0:
                out.append(_event(id=f"fx:{d}", key="IPCA", at=brt_to_utc(d, "09:00"), date=d.isoformat(), country="BR",
                                  title=["IPCA (FIXTURE)", "IPCA (FIXTURE)"], source=fixtures.SOURCE, importance=3, kind="release",
                                  ref=f"{d.month:02d}/{d.year}", prior={"value": 0.4, "unit": "% a.m."}))
            if i % 4 == 0:
                out.append(_event(id=f"fu:{d}", key="CPI", at=et_to_utc(d, "08:30"), date=d.isoformat(), country="US",
                                  title=["CPI (FIXTURE)", "CPI (FIXTURE)"], source=fixtures.SOURCE, importance=2, kind="release"))
        d += timedelta(days=1)
    return out


def _filters(q) -> tuple[int | None, set[str] | None]:
    """relevance= minimum bars (1–4); category= comma list of globalcal.CATEGORY_NAMES ids."""
    rel = None
    if q.get("relevance"):
        try:
            rel = int(q["relevance"])
        except ValueError:
            rel = 0
        if not 1 <= rel <= 4:
            raise ValueError("relevance deve ser 1 a 4 / relevance must be 1 to 4")
    cats = None
    if q.get("category"):
        cats = {c.strip().lower() for c in str(q["category"]).split(",") if c.strip()}
        bad = sorted(cats - set(globalcal.CATEGORY_NAMES))
        if bad:
            raise ValueError(f"categoria desconhecida: {', '.join(bad)} (use {', '.join(globalcal.CATEGORY_NAMES)}) / "
                             f"unknown category: {', '.join(bad)} (use {', '.join(globalcal.CATEGORY_NAMES)})")
    return rel, cats


def _finish(events: list[dict], rel: int | None, cats: set[str] | None) -> list[dict]:
    globalcal.decorate(events)
    return [e for e in events if (rel is None or e["relevance"] >= rel) and (cats is None or e["category"] in cats)]


def h_calendar(q):
    """Economic calendar: official BR/US rows plus the market feeds, one row per release.

    q: from= / to= YYYY-MM-DD (≤ 200 days; default today-3 … today+21); region= ALL | BR | US | GLOBAL;
    countries= comma list of ISO-2 codes or groups (EU, UK, G7, G20, EU27, EA, EM, BRICS, AMER, EUROPE, APAC, MEA,
    WORLD; GLOBAL only); feeds= 0 | 1 (TradingView + ForexFactory) | all (+ FXStreet) | tv,ff,fxs; relevance= 1–4
    (minimum bars); category= comma list (cb, auctions, inflation, labor, activity, consumption, housing, trade,
    energy, fiscal, money, holiday, other)"""
    today = date.today()
    start = date.fromisoformat(q["from"]) if q.get("from") else today - timedelta(days=3)
    end = date.fromisoformat(q["to"]) if q.get("to") else today + timedelta(days=21)
    if end < start or (end - start).days > 200:
        raise ValueError("período inválido (máx. 200 dias) / invalid period (max. 200 days)")
    region = (q.get("region") or "ALL").upper()
    if region not in ("ALL", "BR", "US", "GLOBAL"):
        raise ValueError("region must be ALL, BR, US or GLOBAL")
    countries = globalcal.countries_for(region, q.get("countries") if region == "GLOBAL" else None)
    feed_ids = globalcal.parse_feeds(q.get("feeds"), region)
    feeds = bool(feed_ids)
    rel, cats = _filters(q)
    official = "ALL" if {"BR", "US"} <= set(countries) else "BR" if "BR" in countries else "US" if "US" in countries else None
    if config.MODE == "fixtures":
        events = _finish([e for e in _fixture_events(start, end) if e["country"] in countries], rel, cats)
        return {"from": start.isoformat(), "to": end.isoformat(), "region": region, "countries": list(countries), "events": events,
                "today": today.isoformat(), "sources": {fixtures.SOURCE: {"ingested_at": None, "stale": False, "error": None}},
                "fixture": True, "feeds": list(feed_ids)}
    events, status = _load(official) if official else ([], {})
    lo, hi = _window()
    if official and (start < lo or end > hi):
        msg = (f"eventos oficiais só entre {lo:%d/%m/%Y} e {hi:%d/%m/%Y} (janela buscada nas fontes); fora dela, só os calendários "
               f"de mercado / official events only between {lo:%d/%m/%Y} and {hi:%d/%m/%Y} (window fetched from the sources); "
               f"outside it, the market calendars only")
        status["janela"] = ({"ingested_at": None, "stale": False, "error": None, "note": msg} if feeds else
                            {"ingested_at": None, "stale": False,
                             "error": f"eventos só entre {lo:%d/%m/%Y} e {hi:%d/%m/%Y} (janela buscada nas fontes) / events only between {lo:%d/%m/%Y} and {hi:%d/%m/%Y} (window fetched from the sources)"})
    events = [e for e in events if start.isoformat() <= e["date"] <= end.isoformat()]
    # Values: one series fetch per id (cached by bcb/fred), Focus for the consensus.
    from .app import _series  # lazy: app imports this module
    ids = sorted({e["series"] for e in events if e.get("series")})
    store.db()

    def fetch(sid):
        try:
            return sid, _series(sid, 3)
        except Exception:  # a missing value must not hide the calendar
            return sid, None

    with ThreadPoolExecutor(max_workers=4) as pool:
        series = dict(pool.map(fetch, ids))
    attach_values(events, series, today, datetime.now(timezone.utc))
    if official in ("ALL", "BR") and any(e["date"] >= today.isoformat() and e["key"] in ("IPCA", "COPOM") for e in events):
        from . import focus
        try:
            monthly = focus.h_monthly({"ind": "IPCA"})
        except Exception:
            monthly = None
        try:
            copom = focus.h_copom({})
        except Exception:
            copom = None
        attach_consensus(events, monthly, copom, today)
    if feeds:
        events, market_status = globalcal.enrich(events, countries, start, end, today, feed_ids)
        status.update(market_status)
    events.sort(key=lambda e: (e["date"], e["at"] or e["date"] + "T23:59:59Z", -e["importance"]))
    for e in events:
        e.pop("transform", None)
        e.pop("focus", None)
    events = _finish(events, rel, cats)
    return {"from": start.isoformat(), "to": end.isoformat(), "region": region, "countries": list(countries), "events": events,
            "today": today.isoformat(), "sources": status, "fixture": False, "feeds": list(feed_ids)}


ROUTES_GET = [
    (r"^/api/calendar$", h_calendar),
]
