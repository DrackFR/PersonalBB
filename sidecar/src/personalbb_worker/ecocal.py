"""ECO: economic calendar extras — region tree for Browse, built-in calendars, and one indicator's release history.

The calendar itself stays /api/calendar (econcal.h_calendar, merged by globalcal); these routes serve the screen
around it:

* /api/calendar/regions — World > Americas / Europe / Asia-Pacific / Middle East & Africa > countries, plus the
  groups G7, G20, European Union, Euro Area, Emerging Markets and BRICS, each with ISO-2 codes, names [pt, en] and
  which feeds cover the country. Every id is accepted by /api/calendar?region=GLOBAL&countries=<id>.
* /api/calendar/presets — built-in calendars (All Economic Releases, Central Banks, Government Bond Auctions, Market
  Moving = relevance ≥ 3, Brazil, United States, Euro Area, G7) as /api/calendar queries, with the category and
  relevance vocabularies.
* /api/calendar/event — past releases of one indicator: FXStreet's archive (survey = its consensus, actual, prior,
  revised, its own ratioDeviation), the SURP tables (consensus snapshots this terminal took before each release,
  first-print actual, pre-release prior, revised prior) and, on request, the revisions of the linked series (VINT).
  Surprise = actual − survey; standardised surprise z = surprise / sd(earlier surprises), the SURP method (sample sd,
  n−1, only with ≥ surprise.MIN_N earlier surprises, no look-ahead).

All public data: FXStreet / TradingView / ForexFactory are unofficial feeds (personal use, not redistributed); the
relevance bars are a proxy (FXStreet volatility, else the feeds' 3-level importance + 1), never an official score.
"""

import re
from datetime import date, datetime, timedelta, timezone

from . import config, econcal, globalcal as G
from .kvcache import cached
from .net import SourceError
from .sources import forexfactory as ff, fxstreet_calendar as fxs, tradingview_calendar as tv

SEARCH_BACK, SEARCH_AHEAD = 42, 14  # days of FXStreet weeks searched to find an indicator id by country + title
MAX_ROWS = 400
OFFICIAL_SOURCES = {"BR": ["IBGE", "BCB (Copom, Focus)"], "US": ["FRED (BLS/BEA/Census/Fed)", "Federal Reserve (FOMC)"]}
_IND = re.compile(r"^([A-Z]{2,3}):(tv:)?([A-Za-z0-9_\-]+)$")
_UUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")


# ------------------------------------------------------------------ regions and presets (pure)

def _country(code: str, region: str | None) -> dict:
    feeds = [f for f, cs in (("tv", tv.COUNTRIES), ("fxs", fxs.COUNTRIES), ("ff", G.FF_COUNTRIES)) if code in cs]
    return {"code": code, "name": list(G.COUNTRY_NAMES.get(code, (code, code))), "region": region,
            "currency": G.CURRENCY.get(code), "feeds": feeds, "official": OFFICIAL_SOURCES.get(code, [])}


def regions() -> dict:
    where = {c: rid for rid, _, cs in G.REGIONS for c in cs}
    children = [{"id": rid, "name": list(name), "kind": "region", "codes": list(cs),
                 "countries": [_country(c, rid) for c in cs]} for rid, name, cs in G.REGIONS]
    groups = [{"id": gid, "name": list(name), "kind": "group", "codes": list(cs), "note": note}
              for gid, name, cs, note in G.GROUP_SPECS]
    every = [c for _, _, cs in G.REGIONS for c in cs]
    missing = sorted(set(G.ALL_COUNTRIES) - set(every))
    return {
        "tree": [{"id": "WORLD", "name": ["Mundo", "World"], "kind": "world", "codes": every, "children": children}],
        "groups": groups,
        "countries": {c: _country(c, where.get(c)) for c in [*every, "WLD"]},
        "aliases": {"EU": list(G.GROUPS["EU"]), "UK": ["GB"], "GLOBAL": ["WORLD"]},
        "feeds": {"tv": tv.SOURCE, "fxs": fxs.SOURCE, "ff": ff.SOURCE},
        "unplaced": missing,
        "source": "PersonalBB (cobertura dos feeds TradingView, FXStreet e ForexFactory) / PersonalBB (coverage of the TradingView, FXStreet and ForexFactory feeds)",
        "note": "Use qualquer id (país, região ou grupo) em /api/calendar?region=GLOBAL&countries=<id>; grupos listam só os "
                "membros que os feeds cobrem. / Use any id (country, region or group) in /api/calendar?region=GLOBAL&countries=<id>; "
                "groups list only the members the feeds cover.",
    }


PRESETS = (
    ("all", ("Todas as divulgações econômicas", "All Economic Releases"), {"region": "GLOBAL", "feeds": "all"}, None),
    ("cb", ("Bancos centrais", "Central Banks"), {"region": "GLOBAL", "feeds": "all", "category": "cb"},
     "decisões, atas, discursos e coletivas (categorias FXStreet Central Banks / Interest Rates, decisões oficiais, títulos de BC) / "
     "decisions, minutes, speeches and press conferences (FXStreet Central Banks / Interest Rates, official decisions, central-bank titles)"),
    ("auctions", ("Leilões de títulos públicos", "Government Bond Auctions"), {"region": "GLOBAL", "feeds": "all", "category": "auctions"},
     "TradingView 'bnd' e FXStreet 'Bond Auctions' (taxa de corte como valor) / TradingView 'bnd' and FXStreet 'Bond Auctions' (stop-out yield as the value)"),
    ("market_moving", ("Market Moving (relevância ≥ 3)", "Market Moving (relevance ≥ 3)"),
     {"region": "GLOBAL", "feeds": "all", "relevance": "3"},
     "relevância = proxy (volatilidade FXStreet ou importância dos feeds + 1) / relevance = proxy (FXStreet volatility or the feeds' importance + 1)"),
    ("BR", ("Brasil", "Brazil"), {"region": "GLOBAL", "countries": "BR", "feeds": "all"}, None),
    ("US", ("Estados Unidos", "United States"), {"region": "GLOBAL", "countries": "US", "feeds": "all"}, None),
    ("EA", ("Zona do euro", "Euro Area"), {"region": "GLOBAL", "countries": "EA", "feeds": "all"}, None),
    ("G7", ("G7", "G7"), {"region": "GLOBAL", "countries": "G7", "feeds": "all"}, None),
)
RELEVANCE_LEVELS = ((1, ("Mínima", "Minimal")), (2, ("Baixa", "Low")), (3, ("Média", "Medium")), (4, ("Alta", "High")))


def presets() -> dict:
    out = []
    for pid, name, query, note in PRESETS:
        qs = "&".join(f"{k}={v}" for k, v in query.items())
        out.append({"id": pid, "name": list(name), "query": dict(query), "path": f"/api/calendar?{qs}", "note": note,
                    "builtin": True})
    return {"presets": out,
            "categories": [{"id": k, "name": list(v)} for k, v in G.CATEGORY_NAMES.items()],
            "relevance": [{"level": n, "name": list(v)} for n, v in RELEVANCE_LEVELS],
            "survey_sources": list(G.SURVEY_SOURCES),
            "source": "PersonalBB (calendários embutidos) / PersonalBB (built-in calendars)"}


# ------------------------------------------------------------------ event history

def _num_text(rows: list[dict]) -> int:
    vals = [v["value"] for r in rows for k in ("survey", "actual", "prior", "revised") if (v := r.get(k)) and v.get("value") is not None]
    return min(3, max((G._decimals(x) for x in vals), default=0))


def parse_key(key: str | None, country: str | None, title: str | None) -> dict:
    """key -> {event_id, indicator, country, official_key, title}: 'fxs:<uuid>' or a bare uuid (FXStreet indicator),
    'US:CPI' (SURP indicator of an official row), 'US:tv:<slug>' (SURP indicator of a market row); any other key (a CAL
    row id such as 'tv:123' or 'fred:10:2026-12-10') needs country= and title=."""
    out = {"event_id": None, "indicator": None, "country": (country or "").strip().upper() or None, "official_key": None,
           "title": (title or "").strip() or None}
    k = (key or "").strip()
    if k.lower().startswith("fxs:") and _UUID.match(k[4:]):
        out["event_id"] = k[4:].lower()
    elif _UUID.match(k):
        out["event_id"] = k.lower()
    elif m := _IND.match(k):
        out["indicator"] = k
        out["country"] = out["country"] or m.group(1)
        if m.group(2):
            out["title"] = out["title"] or m.group(3).replace("-", " ")
        else:
            out["official_key"] = m.group(3).upper()
    elif not (out["country"] and out["title"]):
        raise ValueError("key= (fxs:<id>, US:CPI, US:tv:<slug>) ou country= e title= / key= (fxs:<id>, US:CPI, US:tv:<slug>) "
                         "or country= and title= are required")
    if out["country"] == "UK":
        out["country"] = "GB"
    return out


def find_event_id(rows: list[dict], country: str, official_key: str | None, title: str | None) -> tuple[str | None, str | None]:
    """(FXStreet indicator id, its title) for a country and an official key (OFFICIAL_MATCH) or a title (token
    similarity ≥ 0.5); the most recent release wins a tie."""
    pat = G.OFFICIAL_MATCH.get(country, {}).get(official_key or "")
    rx = re.compile(rf"^(?:{pat})$", re.I) if pat else None
    best = None
    for r in rows:
        if r["country"] != country or not r.get("event_id"):
            continue
        if rx is not None:
            score = 1.0 if rx.match(r["title"]) else 0.0
        else:
            score = G.similarity(title or "", r["title"]) if title else 0.0
            if title and r["title"].strip().lower() == title.strip().lower():
                score = 2.0
        if score < 0.5:
            continue
        rank = (score, r["date"])
        if best is None or rank > best[0]:
            best = (rank, r["event_id"], r["title"])
    return (best[1], best[2]) if best else (None, None)


def _v(value, unit, scale, source) -> dict | None:
    return None if value is None else {"value": value, "unit": unit, "scale": scale, "source": source}


def build_rows(fxs_hist: list[dict], meta: dict | None, surp: list[dict], period_type: str | None) -> list[dict]:
    """FXStreet releases and SURP releases joined by release day, OLDEST first, with surprise s and z."""
    from . import surprise as S
    unit = (meta or {}).get("unit")
    scale = (meta or {}).get("scale")
    by_day: dict[str, dict] = {}
    for h in fxs_hist:
        pdate = fxs.fix_period_year(h.get("period_date"), period_type, date.fromisoformat(h["date"]))
        label = fxs.period_label(pdate, period_type)
        if label and h.get("preliminary"):
            label += " P"
        by_day[h["date"]] = {
            "date": h["date"], "at": h["at"], "period_date": pdate, "period_label": label,
            "survey": _v(h["consensus"], unit, scale, "FXStreet consensus"), "actual": _v(h["actual"], unit, scale, fxs.SOURCE),
            "prior": _v(h["previous"], unit, scale, fxs.SOURCE), "revised": _v(h["revised"], unit, scale, fxs.SOURCE),
            "fxs_ratio_deviation": h.get("ratio_deviation"), "better": h.get("better"), "sources": [fxs.SOURCE], "surp": None}
    for r in surp:
        c = r.get("consensus")
        snap = {"consensus": ({"value": c["value"], "unit": c.get("unit"), "source": c["source"], "origin": c["origin"],
                               "captured_at": c.get("captured_at"), "asof": c.get("asof")} if c else None),
                "actual": r.get("actual"), "actual_unit": r.get("actual_unit"), "actual_origin": r.get("actual_origin"),
                "prior": r.get("prior"), "prior_unit": r.get("prior_unit"), "prior_seen_at": r.get("prior_seen_at"),
                "prior_revised": r.get("prior_revised"), "prior_revised_unit": r.get("prior_revised_unit"),
                "s": r.get("s"), "z": r.get("z"), "rid": r.get("rid")}
        row = by_day.get(r["date"])
        if row is None:
            label, _ = G.ref_label(r.get("ref"))
            row = by_day[r["date"]] = {
                "date": r["date"], "at": r.get("release_at"), "period_date": None, "period_label": label, "survey": None,
                "actual": _v(r.get("actual"), r.get("actual_unit"), None, r.get("actual_source") or "SURP"),
                "prior": _v(r.get("prior"), r.get("prior_unit"), None, "SURP"),
                "revised": _v(r.get("prior_revised"), r.get("prior_revised_unit"), None, "SURP"),
                "fxs_ratio_deviation": None, "better": None, "sources": [], "surp": None}
        row["surp"] = snap
        row["sources"].append("SURP")
        if row["survey"] is None and c:
            row["survey"] = {"value": c["value"], "unit": c.get("unit"), "scale": None,
                             "source": f"SURP ({c['source']}, {'snapshot' if c['origin'] == 'capture' else c['origin']})"}
        if row["actual"] is None and r.get("actual") is not None:
            row["actual"] = _v(r["actual"], r.get("actual_unit"), None, r.get("actual_source") or "SURP")
    rows = sorted(by_day.values(), key=lambda x: x["at"] or x["date"])
    calc = S.surprises([{"actual": (r["actual"] or {}).get("value"), "actual_unit": (r["actual"] or {}).get("unit"),
                         "consensus": ({"value": r["survey"]["value"], "unit": r["survey"].get("unit")} if r["survey"] else None)}
                        for r in rows])
    for r, c in zip(rows, calc):
        r["surprise"] = c["s"]
        r["surprise_z"] = c["z"]
        r["z_n_prev"] = c["n_prev"]
        r["surprise_reason"] = c["reason"]
    return rows


def _stats(rows: list[dict]) -> dict:
    from . import surprise as S
    ss = [r["surprise"] for r in rows if r["surprise"] is not None]
    return {"n": len(rows), "n_actual": sum(1 for r in rows if r["actual"]), "n_survey": sum(1 for r in rows if r["survey"]),
            "n_revised": sum(1 for r in rows if r["revised"]), "n_surprise": len(ss),
            "mean_surprise": sum(ss) / len(ss) if ss else None, "sd_surprise": S.sample_sd(ss),
            "beat": sum(1 for x in ss if x > 0), "miss": sum(1 for x in ss if x < 0), "inline": sum(1 for x in ss if x == 0),
            "min_n": S.MIN_N, "first": rows[0]["date"] if rows else None, "last": rows[-1]["date"] if rows else None}


def _linked_series(country: str | None, key: str | None) -> str | None:
    if country == "BR":
        spec = next((v for v in econcal.BR_RELEASES.values() if v[0] == key), None)
        return spec[4] if spec else ("SGS:432" if key == "COPOM" else None)
    if country == "US":
        spec = next((v for v in econcal.US_RELEASES.values() if v[0] == key), None)
        return spec[5] if spec else ("FRED:DFEDTARU" if key == "FOMC" else None)
    return None


def _official_key_of(country: str | None, title: str | None) -> str | None:
    for key, pat in G.OFFICIAL_MATCH.get(country or "", {}).items():
        if title and re.match(rf"^(?:{pat})$", title, re.I):
            return key
    return None


def h_event(q):
    """Release history of one calendar indicator (survey, actual, prior, revised, surprise and z per release).

    q: key= event_key of a /api/calendar row (fxs:<id>, US:CPI, US:tv:<slug>) or a row id with country= and title=;
    country= ISO-2; title= English title; series= linked series id (SERIES); n= most recent releases (default 120,
    max 400); vint=1 adds the linked series' revisions (VINT)"""
    ref = parse_key(q.get("key"), q.get("country"), q.get("title"))
    try:
        n = max(1, min(MAX_ROWS, int(q.get("n") or 120)))
    except ValueError as e:
        raise ValueError("n deve ser inteiro / n must be an integer") from e
    country, event_id, title = ref["country"], ref["event_id"], ref["title"]
    official_key = ref["official_key"]
    status: dict[str, dict] = {}
    search_rows: list[dict] = []
    today = date.today()
    if not event_id and country in fxs.COUNTRIES and (official_key or title) and config.MODE != "fixtures":
        try:
            search_rows, status["FXStreet (busca / search)"] = G.fxs_rows((country,), today - timedelta(days=SEARCH_BACK),
                                                                          today + timedelta(days=SEARCH_AHEAD), today)
            event_id, found = find_event_id(search_rows, country, official_key, title)
            if found and not title:
                title = found
        except (SourceError, ValueError) as e:
            status["FXStreet (busca / search)"] = {"ingested_at": None, "stale": True, "error": str(e)}
    meta, hist = None, []
    if event_id:
        try:
            meta, ing, stale = cached(f"cal:fxs:meta:{event_id}", fxs.TTL_META, lambda: fxs.meta(event_id))
            hist, ing2, stale2 = cached(f"cal:fxs:hist:{event_id}", fxs.TTL_HISTORY, lambda: fxs.history(event_id))
            status[fxs.SOURCE] = {"ingested_at": min(ing, ing2), "stale": stale or stale2, "error": None}
        except (SourceError, ValueError) as e:
            status[fxs.SOURCE] = {"ingested_at": None, "stale": True, "error": str(e)}
    if meta:
        country = country or meta["country"]
        title = meta["title"] if not title or ref["event_id"] else title
        official_key = official_key or _official_key_of(country, meta["title"])
    if event_id and not search_rows and country in fxs.COUNTRIES and config.MODE != "fixtures":
        # the next scheduled release (`next`); a failure here only leaves `next` empty
        search_rows, _ = G.fxs_rows((country,), today, today + timedelta(days=SEARCH_AHEAD), today)
    # SURP: the official indicator (US:CPI) first, then the market row's slug.
    from . import surprise as S
    surp, indicator = [], ref["indicator"]
    cands = [x for x in (ref["indicator"], f"{country}:{official_key}" if official_key and country else None,
                         f"{country}:tv:{S.slug(q.get('title') or title or '')}" if country and (q.get("title") or title) else None) if x]
    try:
        conn = S._db()
        for ind in dict.fromkeys(cands):
            surp = S.history(conn, ind)
            if surp:
                indicator = ind
                break
        status["SURP"] = {"ingested_at": None, "stale": False, "error": None, "indicator": indicator, "n": len(surp)}
    except Exception as e:  # noqa: BLE001 — a read-only or missing SURP table must not hide the FXStreet history
        status["SURP"] = {"ingested_at": None, "stale": True, "error": f"{type(e).__name__}: {e}"}
    if not hist and not surp:
        raise LookupError(f"sem histórico para {q.get('key') or title} ({country or '—'}): nem FXStreet nem SURP / "
                          f"no history for {q.get('key') or title} ({country or '—'}): neither FXStreet nor SURP")
    period_type = (meta or {}).get("period_type")
    rows = build_rows(hist, meta, surp, period_type)
    stats = _stats(rows)
    digits = _num_text(rows)
    for r in rows:
        for k in ("survey", "actual", "prior", "revised"):
            if r[k]:
                r[k]["text"] = G.value_text(r[k], digits)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    upcoming = sorted((r for r in search_rows if r.get("event_id") == event_id and r.get("actual") is None
                       and ((r.get("at") or "") > now if r.get("at") else r["date"] >= today.isoformat())),
                      key=lambda r: r["at"] or r["date"])
    series = (q.get("series") or "").strip() or _linked_series(country, official_key)
    vint = None
    if series and str(q.get("vint") or "0") == "1":
        from . import vintages
        try:
            v = vintages.h_vint({"years": "3"}, series)
            vint = {"id": v["id"], "kind": v.get("kind"), "coverage": v.get("coverage"), "note": v.get("note"),
                    "revisions": v.get("revisions", [])[-24:], "stats": v.get("stats"), "error": v.get("error")}
        except Exception as e:  # noqa: BLE001
            vint = {"id": series, "error": f"{type(e).__name__}: {e}"}
    cat_src = f"FXStreet:{meta['category']}" if meta and meta.get("category") else None
    cat = G.category_of({"country": country, "key": official_key, "id": f"fxs:{event_id}" if event_id else "",
                         "kind": "release", "category_src": cat_src, "title": [title or "", title or ""]})
    errs = [f"{k}: {v['error']}" for k, v in status.items() if v.get("error")]
    ings = [v["ingested_at"] for v in status.values() if v.get("ingested_at")]
    nxt = upcoming[0] if upcoming else None
    return {
        "key": q.get("key"), "event_key": f"fxs:{event_id}" if event_id else indicator, "event_id": event_id, "indicator": indicator,
        "country": country, "title": [title, title], "category": cat, "category_name": list(G.CATEGORY_NAMES[cat]),
        "category_src": cat_src, "unit": (meta or {}).get("unit"), "scale": (meta or {}).get("scale"), "digits": digits,
        "period_type": period_type, "rise": (meta or {}).get("rise"), "agency": (meta or {}).get("agency"),
        "agency_url": (meta or {}).get("agency_url"), "description": (meta or {}).get("description"),
        "series": series or None, "series_cmd": f"SERIES {series}" if series else None, "vintages": vint,
        "next": ({"date": nxt["date"], "at": nxt["at"], "period_label": nxt.get("period_label"),
                  "consensus": nxt.get("consensus"), "previous": nxt.get("previous")} if nxt else None),
        "rows": list(reversed(rows))[:n], "order": "newest_first", "stats": stats,
        "sources": status,
        "source": " + ".join(x for x in (fxs.SOURCE if hist else None, "SURP" if surp else None) if x),
        "notes": ["survey = consenso FXStreet (arquivo da fonte) ou, sem ele, o snapshot SURP tirado antes da divulgação / "
                  "survey = FXStreet's consensus (the source's archive) or, without it, the SURP snapshot taken before the release",
                  "z = surpresa / dp das surpresas anteriores (n−1, ≥ min_n), sem look-ahead; fxs_ratio_deviation é a "
                  "padronização própria da FXStreet / z = surprise / sd of earlier surprises (n−1, ≥ min_n), no look-ahead; "
                  "fxs_ratio_deviation is FXStreet's own standardisation",
                  "FXStreet: feed não oficial, uso pessoal / FXStreet: unofficial feed, personal use"],
        "ingested_at": min(ings) if ings else None, "stale": any(v.get("stale") for v in status.values()),
        "error": "; ".join(errs) or None,
    }


def h_regions(q):
    """Region tree for the calendar's Browse (World > continents > countries) and the country groups.

    q: (none)"""
    return regions()


def h_presets(q):
    """Built-in calendars (All Economic Releases, Central Banks, Bond Auctions, Market Moving, Brazil, US, Euro Area,
    G7) as /api/calendar queries, plus the category and relevance vocabularies.

    q: (none)"""
    return presets()


ROUTES_GET = [
    (r"^/api/calendar/regions$", h_regions),
    (r"^/api/calendar/presets$", h_presets),
    (r"^/api/calendar/event$", h_event),
]
