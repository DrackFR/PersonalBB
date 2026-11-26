"""BNEF: energy-transition research, data and tools on public sources (BF-1).

Not BloombergNEF: its subscription research, forecasts and databases are not available. What is here:
- research and themes: the items BI collects from energy-transition feeds (bi.py, feed group "bnef": EIA, IEA via Google
  News, BNEF's own public posts, trade press, RePEc...), classified here by theme with a word-boundary dictionary on
  accent-folded title and lead;
- series: Our World in Data (annual, sources/owid.py), Ember (monthly generation, European prices), ONS (reservoirs,
  marginal cost, balance, curtailment), CCEE (hourly PLD), EIA STEO and AEO workbooks, all keyless;
- grid: the Brazilian system; pipeline: ANEEL SIGA; evo / neo / transition: tables built from the same series.

Heavy files (Ember generation 29 MB, ANEEL SIGA 8 MB, ONS curtailment 65 MB a month) are fetched by a background thread: the route answers
status "loading" and the screen asks again. A failed download leaves the older copy (stale) or an error, never a blank.
"""

import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import date, datetime, timedelta, timezone

from . import config, kvcache, newsfeed
from .net import SourceError, now_iso
from .sources import aneel, ccee, eia_outlook, ember, ons_power, owid

THEME_DAYS = 45
MAX_ITEMS = 2000
DEFAULT_COUNTRIES = ("BRA", "USA", "OWID_WRL")

# ------------------------------------------------------------------ themes

# id: pt, en, words (regex alternatives on accent-folded lower case), BI nodes that put an item in it, chart on the home
THEMES: dict[str, dict] = {
    "grid": {"pt": "Redes e transmissão", "en": "Power grids", "nodes": (), "chart": ("ons:mix", "SIN"),
             "words": r"grids?|transmission|interconnect\w*|substations?|utility commission|ferc|pjm|ercot|caiso|miso|transmissao|"
                      r"rede eletrica|linhas? de transmissao|subestac\w+|leilao de transmissao|curtailment|ons|aneel|apagao|blackouts?"},
    "storage": {"pt": "Armazenamento e baterias", "en": "Storage and batteries", "nodes": ("storage", "batteries"), "chart": ("owid:lithium-production", "OWID_WRL"),
                "words": r"batter(?:y|ies)|energy storage|bess|pumped (?:hydro|storage)|long.duration|lithium|baterias?|armazenamento|litio"},
    "solar": {"pt": "Solar", "en": "Solar", "nodes": ("solar",), "chart": ("owid:installed-solar-pv-capacity", "BRA,USA,CHN"),
              "words": r"solar|photovoltaics?|pv|fotovoltaic[ao]s?|polysilicon|agrivoltaics?|geracao distribuida|mmgd"},
    "wind": {"pt": "Eólica", "en": "Wind", "nodes": ("wind",), "chart": ("owid:cumulative-installed-wind-energy-capacity-gigawatts", "BRA,USA,CHN"),
             "words": r"wind (?:farms?|power|energy|turbines?|projects?|industry|capacity|auctions?|generation)|offshore wind|onshore wind|wind|eolic[ao]s?|aerogerador\w*"},
    "ev": {"pt": "Veículos elétricos", "en": "Electric vehicles", "nodes": ("ev",), "chart": ("owid:electric-car-sales-share", "BRA,USA,CHN,OWID_WRL"),
           "words": r"evs?|electric (?:vehicles?|cars?|trucks?|buses|suvs?)|e-?mobility|charging (?:stations?|network|points?|infrastructure)|"
                    r"superchargers?|robotaxis?|plug-?in|byd|rivian|lucid|veiculos? eletric[ao]s?|carros? eletric[ao]s?|eletromobilidade|eletropostos?|recarga"},
    "hydrogen": {"pt": "Hidrogênio", "en": "Hydrogen", "nodes": (), "chart": None,
                 "words": r"hydrogen|electroly[sz]ers?|fuel cells?|green ammonia|hidrogenio|eletrolisador\w*|amonia verde|h2v"},
    "carbon": {"pt": "Carbono e finanças climáticas", "en": "Carbon and climate finance", "nodes": ("carbon",), "chart": ("owid:emissions-weighted-carbon-price", "USA,OWID_EU27,OWID_WRL"),
               "words": r"carbon (?:price|pricing|market|credits?|tax|removal|capture|border|offsets?)|ccus?|ccs|cbam|emissions? trading|\bets\b|net.zero|"
                        r"climate finance|green bonds?|transition finance|decarboni[sz]ation|credito de carbono|creditos de carbono|mercado de carbono|"
                        r"captura de carbono|descarbonizacao|sbce|cop ?\d{2}|emissions?|emissoes"},
    "oilgas": {"pt": "Petróleo e gás na transição", "en": "Oil and gas in transition", "nodes": ("ioil", "cong", "cop", "lng", "ngp", "mid", "ref"),
               "chart": ("owid:energy-consumption-by-source-and-country", "OWID_WRL"),
               "words": r"oil|crude|natural gas|gas (?:prices?|storage|demand|supply|plants?|power|fired|pipelines?)|lng|methane|refiner(?:y|ies)|gasoline|diesel|petroleum|"
                        r"petroleo|gas natural|gasolina|refinarias?|petrobras|gnl|metano"},
    "biofuels": {"pt": "Biocombustíveis e SAF", "en": "Biofuels and SAF", "nodes": ("bio", "biofuels"), "chart": ("owid:energy-consumption-by-source-and-country#Biofuels", "BRA,USA,OWID_WRL"),
                 "words": r"biofuels?|ethanol|biodiesel|renewable diesel|sustainable aviation fuel|saf|biogas|biomethane|renovabio|"
                          r"biocombustive\w+|etanol|biometano|combustivel sustentavel|combustivel do futuro|hvo"},
    "datacentres": {"pt": "Demanda de data centers", "en": "Data-centre demand", "nodes": ("datacentre", "datacentres"), "chart": ("eia:aeo:ESD000:ia_Commercial", ""),
                    "words": r"data.?cent(?:er|re)s?|hyperscalers?|large loads?|ai (?:load|power|demand)|data centers?"},
    "nuclear": {"pt": "Nuclear", "en": "Nuclear", "nodes": ("nuclear",), "chart": ("owid:share-electricity-nuclear", "USA,BRA,OWID_WRL"),
                "words": r"nuclear|reactors?|smrs?|uranium|angra|reator(?:es)?|uranio"},
    "hydro": {"pt": "Hidrelétricas e reservatórios", "en": "Hydro and reservoirs", "nodes": ("hydro",), "chart": ("ons:ear", ""),
              "words": r"hydro ?power|hydroelectric\w*|reservoirs?|dams?|hidreletric[ao]s?|reservatorios?|itaipu|belo monte"},
}
OTHER = {"pt": "Geral", "en": "General"}
_RX = {k: re.compile(r"\b(?:" + v["words"] + r")\b") for k, v in THEMES.items()}
TYPES = {"paper": ("Artigo de pesquisa", "Research paper"), "analysis": ("Análise", "Analysis"), "data": ("Divulgação de dados", "Data release"),
         "policy": ("Política pública", "Policy"), "news": ("Notícia", "News"), "podcast": ("Podcast", "Podcast")}
REGIONS = {"GLOBAL": ("Global", "Global"), "NA": ("América do Norte", "North America"), "BR": ("Brasil", "Brazil"),
           "LATAM": ("América Latina", "Latin America"), "EMEA": ("EMEA", "EMEA"), "APAC": ("Ásia-Pacífico", "APAC")}


def fold(s: str | None) -> str:
    return newsfeed.strip_accents(s or "").lower()


def themes_of(title: str, summary: str | None = None, nodes=()) -> list[str]:
    """Theme ids of an item, strongest first: 3 points for a word in the title, 1 for each distinct word in the lead,
    1 for a BI node of the theme (it may be only the default of the feed); 2 points are needed."""
    ft, fs = fold(title), fold(summary)
    out = []
    for k, spec in THEMES.items():
        score = 3 * bool(_RX[k].search(ft)) + min(3, len(set(_RX[k].findall(fs)))) + bool(set(nodes) & set(spec["nodes"]))
        if score >= 2:
            out.append((-score, k))
    return [k for _, k in sorted(out, key=lambda x: x[0])]


def kind_of(kind: str | None) -> str:
    return {"speech": "policy"}.get(kind or "", kind or "news") if (kind or "") in (*TYPES, "speech") else "news"


# ------------------------------------------------------------------ research (items of bi.py)

KEEP = ("key", "feed", "publisher", "code", "kind", "title", "url", "summary", "authors", "published_at", "lang", "nodes", "regions",
        "tickers", "doc", "media")


def slim(it: dict) -> dict:
    """The public part of a BI item (never the user's `saved` mark) plus its BNEF type and themes."""
    out = {k: it.get(k) for k in KEEP}
    out["type"] = kind_of(it.get("kind"))
    out["themes"] = themes_of(it.get("title") or "", it.get("summary"), it.get("nodes") or ())
    return out


def items(days: int) -> tuple[list[dict], dict]:
    """(energy-transition items of the last `days`, newest first, the provenance of their feeds). The collection itself
    (polling, storage, de-duplication) is BI's; the first call starts it when nothing was ever collected."""
    from . import bi_feed
    from .sources import research_feeds
    bi_feed.kick_if_empty()
    got = bi_feed.query(group="bnef", view="all", days=days, limit=MAX_ITEMS, facets=False)["items"]
    meta = bi_feed.meta(None, got)
    mine = {f["id"] for f in research_feeds.FEEDS if f["group"] == "bnef"} | {it["feed"] for it in got}
    src = [x for x in meta["sources"] if x["id"] in mine]
    rows = [slim(it) for it in got]
    rows.sort(key=lambda r: r.get("published_at") or "", reverse=True)
    return rows, {"sources": src, "as_of": max((x["last_ok"] for x in src if x["last_ok"]), default=None), "stale": meta["stale"], "status": meta["status"]}


def _int(q, name: str, default: int, lo: int, hi: int) -> int:
    try:
        x = int(q.get(name) or default)
    except (TypeError, ValueError):
        raise ValueError(f"{name}: {lo}–{hi}") from None
    if not lo <= x <= hi:
        raise ValueError(f"{name}: {lo}–{hi}")
    return x


def match(it: dict, region: str = "", sector: str = "", type_: str = "", words=()) -> bool:
    if region and region not in (it.get("regions") or []):
        return False
    if sector and (sector not in it["themes"] if sector != "other" else bool(it["themes"])):
        return False
    if type_ and it["type"] != type_:
        return False
    if words:
        hay = " " + " ".join(re.findall(r"[a-z0-9]+", fold(f"{it.get('title')} {it.get('summary') or ''} {it.get('publisher') or ''} {it.get('code') or ''}")))
        return all(f" {w}" in hay for w in words)
    return True


def query_words(q: str | None) -> list[str]:
    return re.findall(r"[a-z0-9]+", fold(q))[:8]


def facet(rows: list[dict], region: str, sector: str, type_: str, words) -> dict:
    """Counts of each choice with the other filters applied."""
    out: dict = {"regions": {}, "sectors": {}, "types": {}}
    for it in rows:
        if match(it, "", sector, type_, words):
            for r in it.get("regions") or []:
                out["regions"][r] = out["regions"].get(r, 0) + 1
        if match(it, region, "", type_, words):
            for s in it["themes"] or ["other"]:
                out["sectors"][s] = out["sectors"].get(s, 0) + 1
        if match(it, region, sector, "", words):
            out["types"][it["type"]] = out["types"].get(it["type"], 0) + 1
    return out


def h_research(q):
    """Energy-transition research. q: region= NA|BR|LATAM|EMEA|APAC|GLOBAL; sector= a theme id or "other"; type= paper|analysis|data|
    policy|news|podcast; q= words; days= 1-180 (default 45); limit= 1-500 (default 60); offset="""
    region, sector, type_ = (q.get("region") or "").upper(), (q.get("sector") or "").lower(), (q.get("type") or "").lower()
    if region and region not in REGIONS:
        raise ValueError(f"region: {' | '.join(REGIONS)}")
    if sector and sector != "other" and sector not in THEMES:
        raise ValueError(f"sector: {' | '.join(THEMES)} | other")
    if type_ and type_ not in TYPES:
        raise ValueError(f"type: {' | '.join(TYPES)}")
    days, limit, offset = _int(q, "days", THEME_DAYS, 1, 180), _int(q, "limit", 60, 1, 500), _int(q, "offset", 0, 0, 100_000)
    words = query_words(q.get("q"))
    rows, meta = items(days)
    hit = [it for it in rows if match(it, region, sector, type_, words)]
    return {"items": hit[offset:offset + limit], "total": len(hit), "days": days, "facets": facet(rows, region, sector, type_, words),
            "regions": [{"id": k, "label": list(v)} for k, v in REGIONS.items()],
            "sectors": [{"id": k, "label": [v["pt"], v["en"]]} for k, v in THEMES.items()] + [{"id": "other", "label": [OTHER["pt"], OTHER["en"]]}],
            "types": [{"id": k, "label": list(v)} for k, v in TYPES.items()], "meta": meta}


def weekly(dates: list[str], today: date, weeks: int) -> list[dict]:
    """Items per week (Monday), the last `weeks` weeks, empty ones included."""
    monday = today - timedelta(days=today.weekday())
    keys = [(monday - timedelta(days=7 * i)).isoformat() for i in range(weeks - 1, -1, -1)]
    n = dict.fromkeys(keys, 0)
    for d in dates:
        try:
            day = date.fromisoformat(d[:10])
        except ValueError:
            continue
        k = (day - timedelta(days=day.weekday())).isoformat()
        if k in n:
            n[k] += 1
    return [{"week": k, "n": v} for k, v in n.items()]


def theme_rows(rows: list[dict], today: date, weeks: int = 7) -> list[dict]:
    out = []
    for k, spec in THEMES.items():
        mine = [it for it in rows if k in it["themes"][:2]]
        if not mine:
            continue
        lead = next((it for it in mine if it["themes"][0] == k and it.get("summary")), None) or mine[0]
        out.append({"id": k, "label": [spec["pt"], spec["en"]], "count": len(mine), "lead": lead, "items": mine[:12],
                    "weeks": weekly([it.get("published_at") or "" for it in mine], today, weeks),
                    "chart": {"id": spec["chart"][0], "country": spec["chart"][1]} if spec["chart"] else None})
    return sorted(out, key=lambda t: -t["count"])


def h_themes(q):
    """Themes with research in the last `days` (default 45), by number of items, each with its newest item, its items, the weekly
    count and the series of its chart"""
    days = _int(q, "days", THEME_DAYS, 7, 180)
    rows, meta = items(days)
    return {"themes": theme_rows(rows, datetime.now(timezone.utc).date()), "days": days, "total": len(rows), "meta": meta}


# ------------------------------------------------------------------ background downloads

_jobs: dict[str, dict] = {}
_jobs_lock = threading.Lock()
RETRY_AFTER = 120  # seconds before a failed background download is tried again


def background(key: str, ttl: float, fetch) -> dict:
    """{data, ingested_at, stale, status: ok|loading|error, error}: the cached copy now, with a refresh in a thread when it
    is missing or old (one at a time per key)."""
    _, rec = kvcache._load(key)
    fresh = rec is not None and time.time() - rec["epoch"] < ttl
    if fresh:
        kvcache.touch(key)
        return {"data": rec["data"], "ingested_at": rec["ingested_at"], "stale": False, "status": "ok", "error": None}
    with _jobs_lock:
        job = _jobs.get(key)
        failed = job and job.get("error") and time.time() - job["ended"] < RETRY_AFTER
        if config.MODE == "fixtures":
            job = {"error": "sem rede no modo de exemplo / no network in fixtures mode", "ended": time.time()}
            failed = True
        elif not (job and job.get("running")) and not failed:
            job = _jobs[key] = {"running": True, "error": None, "ended": 0.0}

            def run(job=job):
                try:
                    kvcache.cached(key, ttl, fetch)
                except Exception as e:  # noqa: BLE001 — shown on the screen, never raised in the thread
                    job["error"] = str(e)[:300] or type(e).__name__
                finally:
                    job["running"] = False
                    job["ended"] = time.time()

            threading.Thread(target=run, name=f"bnef-{key}", daemon=True).start()
    out = {"data": None, "ingested_at": None, "stale": False, "status": "loading", "error": None}
    if rec is not None:
        out.update(data=rec["data"], ingested_at=rec["ingested_at"], stale=True, status="ok")
    if failed:
        out["error"] = job["error"]
        out["status"] = "ok" if rec is not None else "error"
    return out


# ------------------------------------------------------------------ series

# value columns of OWID and Ember, in Portuguese
COLS_PT = {"Other renewables": "Outras renováveis", "Bioenergy": "Bioenergia", "Solar": "Solar", "Wind": "Eólica", "Hydropower": "Hidro",
           "Hydro": "Hidro", "Nuclear": "Nuclear", "Gas": "Gás", "Oil": "Petróleo", "Coal": "Carvão", "Biofuels": "Biocombustíveis",
           "Other fossil": "Outros fósseis", "Geothermal": "Geotérmica", "Offshore wind": "Eólica offshore", "Onshore wind": "Eólica onshore",
           "Solar photovoltaic": "Solar fotovoltaica", "Concentrated solar power": "Solar térmica (CSP)", "Marine Energy": "Marinha",
           "Small Hydropower": "Pequenas hidros", "Geothermal Energy": "Geotérmica", "Liquid Biofuels": "Biocombustíveis líquidos",
           "Biomass & Waste-to-Energy": "Biomassa e resíduos", "Wind Energy": "Eólica", "Solar Energy": "Solar",
           "Covered by a carbon tax or an emissions trading system": "Imposto ou mercado de carbono", "Covered by a carbon tax": "Imposto de carbono",
           "Covered by an emissions trading system": "Mercado de carbono (ETS)"}
SUB_NAMES = {"SIN": ("SIN (Brasil)", "SIN (Brazil)"), "SE": ("Sudeste/CO", "Southeast/CW"), "S": ("Sul", "South"), "NE": ("Nordeste", "Northeast"),
             "N": ("Norte", "North")}
MIX_NAMES = {"hydro": ("Hidro", "Hydro"), "thermal": ("Térmica e nuclear", "Thermal and nuclear"), "wind": ("Eólica", "Wind"),
             "solar": ("Solar", "Solar"), "load": ("Carga", "Load")}
REASON_NAMES = {"ENE": ("Energética (falta de demanda)", "Energy (no demand)"), "CNF": ("Confiabilidade (rede)", "Reliability (grid)"),
                "REL": ("Indisponibilidade externa", "External unavailability"), "OTHER": ("Sem motivo informado", "No reason given")}
LIVE = {
    "ember:mix": ("live", "Geração mensal por fonte (Ember)", "Monthly generation by source (Ember)", ("TWh", "TWh"), 1, "M"),
    "ember:price": ("live", "Preço de energia no atacado, Europa (Ember)", "European wholesale power price (Ember)", ("€/MWh", "€/MWh"), 2, "M"),
    "ons:ear": ("live", "Energia armazenada nos reservatórios (ONS)", "Stored hydro energy (ONS)", ("% do máximo", "% of maximum"), 1, "D"),
    "ons:cmo": ("live", "Custo marginal de operação semanal (ONS)", "Weekly marginal cost of operation (ONS)", ("R$/MWh", "R$/MWh"), 2, "W"),
    "ons:mix": ("live", "Balanço de energia por fonte (ONS)", "Energy balance by source (ONS)", ("MWmed", "MWavg"), 0, "D"),
    "ccee:pld": ("live", "PLD médio diário (CCEE)", "Daily average PLD (CCEE)", ("R$/MWh", "R$/MWh"), 2, "D"),
}


def _line(key: str, label, points) -> dict:
    return {"key": key, "label": list(label), "points": [[d, v] for d, v in points if v is not None]}


def _countries(raw: str | None, default=DEFAULT_COUNTRIES, many: int = 6) -> list[str]:
    codes = [c.strip().upper() for c in (raw or "").split(",") if c.strip()] or list(default)
    bad = [c for c in codes if c not in owid.COUNTRIES]
    if bad:
        raise ValueError(f"país desconhecido / unknown country: {', '.join(bad)[:60]}")
    return list(dict.fromkeys(codes))[:many]


def owid_series(slug: str, column: str | None, country: str | None) -> dict:
    topic, pt, en, unit, digits, factor = owid.CHARTS.get(slug) or (None,) * 6
    if topic is None:
        raise ValueError(f"série desconhecida / unknown series: {slug[:60]}")
    c = owid.chart(slug)
    cols = c["columns"]
    if column is not None and column not in cols:
        raise ValueError(f"coluna / column: {' | '.join(cols)}")
    codes = _countries(country)
    have = [x for x in codes if c["rows"].get(x)]
    note = None
    if not have and c["rows"].get("OWID_WRL"):
        have, note = ["OWID_WRL"], ("a fonte só tem o total mundial", "the source has the world total only")
    elif len(have) < len(codes):
        miss = [owid.COUNTRIES[x] for x in codes if x not in have]
        note = ("sem dados para " + ", ".join(x[0] for x in miss), "no data for " + ", ".join(x[1] for x in miss))
    parts = column is None and len(cols) > 1
    lines = []
    if parts:
        rows = c["rows"].get(have[0], {}) if have else {}
        for i, name in enumerate(cols):
            lines.append(_line(name, (COLS_PT.get(name, name), name), [(f"{y}-12-31", v[i] * factor if v[i] is not None else None) for y, v in sorted(rows.items())]))
        lines = [x for x in lines if x["points"]]
    else:
        i = cols.index(column) if column is not None else 0
        for code in have:
            lines.append(_line(code, owid.COUNTRIES[code], [(f"{y}-12-31", v[i] * factor if v[i] is not None else None)
                                                          for y, v in sorted(c["rows"][code].items())]))
    info = owid.info(slug) or {}
    title = (f"{pt}: {COLS_PT.get(column, column)}", f"{en}: {column}") if column else (pt, en)
    if parts and have:
        title = (f"{title[0]} — {owid.COUNTRIES[have[0]][0]}", f"{title[1]} — {owid.COUNTRIES[have[0]][1]}")
    return {"title": list(title), "unit": list(unit), "digits": digits, "freq": "A",
            "kind": "stack" if parts and slug not in owid.NOT_PARTS else "line", "lines": lines, "countries": have,
            "source": "Our World in Data", "citation": info.get("citation"), "note": list(note) if note else None,
            "updated": info.get("updated"), "url": c["meta"]["url"], "ingested_at": c["meta"]["fetched_at"], "stale": c["meta"]["stale"],
            "status": "ok", "error": None}


def _base(sid: str, **kw) -> dict:
    topic, pt, en, unit, digits, freq = LIVE[sid]
    return {"title": [pt, en], "unit": list(unit), "digits": digits, "freq": freq, "kind": "line", "lines": [], "countries": [],
            "citation": None, "note": None, "updated": None, "status": "ok", "error": None, **kw}


def ember_mix(country: str | None) -> dict:
    got = background("bnef:ember:generation", ember.TTL_GENERATION, ember.fetch_generation)
    data = got["data"] or {}
    asked = _countries(country, ("BRA",))
    code = next((c for c in asked if c in data), None)
    out = _base("ember:mix", kind="stack", source="Ember", citation="Ember, CC BY 4.0", url=ember.PAGE, ingested_at=got["ingested_at"],
                stale=got["stale"], status=got["status"], error=got["error"])
    if data and code is None:
        out["note"] = ["a Ember não publica dado mensal para este país", "Ember publishes no monthly figure for this country"]
    if code:
        months = sorted(data[code])
        out["lines"] = [x for i, s in enumerate(ember.MIX)
                        if (x := _line(s, (COLS_PT.get(s, s), s), [(f"{m}-01", data[code][m][i]) for m in months]))["points"]]
        out["countries"] = [code]
        out["title"] = [f"{out['title'][0]} — {owid.COUNTRIES[code][0]}", f"{out['title'][1]} — {owid.COUNTRIES[code][1]}"]
    return out


def ember_price(country: str | None) -> dict:
    data, at, stale = ember.prices()
    codes = [c for c in _countries(country, ("DEU", "FRA", "ESP", "ITA", "GBR")) if c in data]
    note = None
    if not codes:
        codes, note = ["DEU", "FRA", "ESP", "ITA"], ["só países europeus; mostrados os maiores mercados", "European countries only; the largest markets are shown"]
    return _base("ember:price", lines=[_line(c, owid.COUNTRIES.get(c, (c, c)), [(f"{m}-01", v) for m, v in sorted(data[c].items())]) for c in codes],
                 countries=codes, source="Ember", citation="Ember, CC BY 4.0", note=note, url=ember.PRICE_PAGE, ingested_at=at, stale=stale)


def ons_lines(sid: str, kind: str, years: int, subs) -> dict:
    t, meta = ons_power.merged(kind, years)
    note = None
    lines = []
    for s in subs:
        pts = [(d, v.get(s)) for d, v in t.items() if v.get(s) is not None]
        if len(pts) >= 12 and len({v for _, v in pts[-12:]}) == 1 and kind == "cmo":
            note = [f"{SUB_NAMES[s][0]}: o arquivo do ONS repete o mesmo valor há 12 semanas ou mais", f"{SUB_NAMES[s][1]}: the ONS file repeats one value for 12 weeks or more"]
        lines.append(_line(s, SUB_NAMES[s], pts))
    return _base(sid, lines=lines, source=meta["source"], citation="ONS, dados abertos", note=note, url=meta["url"], ingested_at=meta["fetched_at"], stale=meta["stale"])


def ons_mix(sub: str, years: int) -> dict:
    if sub not in SUB_NAMES:
        raise ValueError(f"sub: {' | '.join(SUB_NAMES)}")
    b, meta = ons_power.balance(years)
    days = b.get(sub, {})
    lines = [_line(m, MIX_NAMES[m], [(d, v[i]) for d, v in days.items()]) for i, m in enumerate(ons_power.MIX) if m != "load"]
    out = _base("ons:mix", kind="stack", lines=lines, source=meta["source"], citation="ONS, dados abertos", url=meta["url"],
                ingested_at=meta["fetched_at"], stale=meta["stale"])
    out["title"] = [f"{out['title'][0]} — {SUB_NAMES[sub][0]}", f"{out['title'][1]} — {SUB_NAMES[sub][1]}"]
    return out


def months_back(n: int, today: date | None = None) -> list[str]:
    """The last n months as "YYYY-MM", oldest first, the current one last."""
    today = today or date.today()
    i = today.year * 12 + today.month - 1
    return [f"{(i - k) // 12:04d}-{(i - k) % 12 + 1:02d}" for k in range(n - 1, -1, -1)]


def pld_days(n: int) -> tuple[dict, str | None, bool]:
    """{day: {sub: 24 prices}} of the last n months (a month that is not published is skipped), oldest ingestion, stale."""
    out: dict = {}
    at: list[str] = []
    stale = False
    got = list(ThreadPoolExecutor(4).map(lambda m: ccee.month(m.replace("-", "")), months_back(n)))
    for days, ing, old in got:
        out.update(days)
        if ing:
            at.append(ing)
        stale = stale or old
    if not out:
        raise SourceError(ccee.SOURCE, "PLD sem dados para o período / no PLD data for the period")
    return dict(sorted(out.items())), min(at, default=None), stale


def mean(xs) -> float | None:
    v = [x for x in xs if x is not None]
    return sum(v) / len(v) if v else None


def pld_lines(n: int) -> dict:
    days, at, stale = pld_days(n)
    lines = [_line(s, SUB_NAMES[s], [(d, mean(v[s]) if s in v else None) for d, v in days.items()]) for s in ons_power.SUBS]
    return _base("ccee:pld", lines=lines, source="CCEE", citation="CCEE, CC BY 4.0", url=ccee.PAGE, ingested_at=at, stale=stale)


def steo_series(code: str) -> dict:
    spec = eia_outlook.STEO.get(code)
    if spec is None:
        raise ValueError(f"STEO: {' | '.join(eia_outlook.STEO)}")
    d, at, stale = eia_outlook.steo()
    pts = sorted((d["series"].get(code) or {}).items())
    cut = d["forecast_from"] or "9999"
    hist = [(f"{m}-01", v) for m, v in pts if m < cut]
    fc = [(f"{m}-01", v) for m, v in pts if m >= cut]
    lines = [_line("hist", ("Histórico", "History"), hist), _line("eia", ("Projeção da EIA (STEO)", "EIA forecast (STEO)"), hist[-1:] + fc)]
    return {"title": [spec[2], spec[3]], "unit": [spec[4], spec[5]], "digits": spec[6], "freq": "M", "kind": "line", "lines": lines, "countries": ["USA"],
            "source": "EIA STEO", "citation": f"EIA Short-Term Energy Outlook, {d['issue']}", "note": None, "updated": d["issue"],
            "url": eia_outlook.STEO_PAGE, "ingested_at": at, "stale": stale, "status": "ok", "error": None, "forecast_from": d["forecast_from"]}


def aeo_series(code: str) -> dict:
    n = next((t for t, c in eia_outlook.AEO if c == code), None)
    if n is None:
        raise ValueError("AEO: " + " | ".join(c for _, c in eia_outlook.AEO))
    d, at, stale = eia_outlook.aeo(n)
    pt, en, unit = eia_outlook.AEO[(n, code)]
    return {"title": [f"{pt} (EUA, AEO)", f"{en} (US, AEO)"], "unit": [unit, unit], "digits": 1, "freq": "A", "kind": "line",
            "lines": [_line("aeo", (f"Projeção da EIA: {d['case']}", f"EIA projection: {d['case']}"), [(f"{y}-12-31", v) for y, v in sorted(d["series"].get(code, {}).items())])],
            "countries": ["USA"], "source": "EIA AEO", "citation": f"EIA {d['report']}, {d['case']} case ({d['released']})", "note": None,
            "updated": d["released"], "url": eia_outlook.AEO_PAGE, "ingested_at": at, "stale": stale, "status": "ok", "error": None}


def series(sid: str, country: str | None = None, sub: str | None = None, years: int | None = None, months: int | None = None) -> dict:
    prov, _, rest = sid.partition(":")
    if prov == "owid":
        slug, _, col = rest.partition("#")
        out = owid_series(slug, col or None, country)
    elif sid == "ember:mix":
        out = ember_mix(country)
    elif sid == "ember:price":
        out = ember_price(country)
    elif sid == "ons:ear":
        out = ons_lines(sid, "ear", years or 5, ("SIN", *ons_power.SUBS))
    elif sid == "ons:cmo":
        out = ons_lines(sid, "cmo", years or 3, ons_power.SUBS)
    elif sid == "ons:mix":
        out = ons_mix((sub or country or "SIN").upper(), years or 1)
    elif sid == "ccee:pld":
        out = pld_lines(months or 6)
    elif prov == "eia" and rest.startswith("steo:"):
        out = steo_series(rest[5:])
    elif prov == "eia" and rest.startswith("aeo:"):
        out = aeo_series(rest[4:])
    else:
        raise ValueError(f"série desconhecida / unknown series: {sid[:60]}")
    return {"id": sid, **out}


def h_series(q):
    """One chart. q: id= owid:<slug>[#column] | ember:mix | ember:price | ons:ear | ons:cmo | ons:mix | ccee:pld | eia:steo:<code> |
    eia:aeo:<code> (slug= is read as owid:); country= codes separated by commas; sub= SIN|SE|S|NE|N; years= 1-10; months= 1-24.
    status "loading" = a large file is being downloaded, ask again"""
    sid = q.get("id") or (f"owid:{q['slug']}" if q.get("slug") else "")
    years = _int(q, "years", 1, 1, 10) if q.get("years") else None
    months = _int(q, "months", 1, 1, 24) if q.get("months") else None
    return series(sid, q.get("country"), q.get("sub"), years, months)


# ------------------------------------------------------------------ data page

BUDGET = 14.0  # seconds a table waits for charts that are not cached yet


def charts(slugs, budget: float = BUDGET) -> tuple[dict, dict, list[str]]:
    """({slug: chart}, {slug: error}, [slugs still downloading]) of several OWID charts, at most 4 at a time."""
    slugs = list(slugs)
    pool = ThreadPoolExecutor(4, thread_name_prefix="bnef-owid")
    futs = {pool.submit(owid.chart, s): s for s in slugs}
    done, pending = wait(futs, timeout=budget)
    pool.shutdown(wait=False)
    ok, err = {}, {}
    for f in done:
        try:
            ok[futs[f]] = f.result()
        except SourceError as e:
            err[futs[f]] = str(e)
    return ok, err, [futs[f] for f in pending]


def latest(chart: dict, code: str, factor: float, col: int = 0) -> dict | None:
    """{year, value, prev_year, prev, at(years back)} of one country; None without data. Several columns: their sum."""
    rows = chart["rows"].get(code)
    if not rows:
        return None
    many = len(chart["columns"]) > 1

    def val(v):
        xs = [x for x in v if x is not None]
        return (sum(xs) if many else v[col]) if xs else None

    pts = {y: x * factor for y, v in rows.items() if (x := val(v)) is not None}
    if not pts:
        return None
    y = max(pts)
    prev = max((k for k in pts if k < y), default=None)
    return {"year": y, "value": pts[y], "prev_year": prev, "prev": pts.get(prev), "y5": pts.get(y - 5), "y10": pts.get(y - 10)}


# one value per country makes no sense for these (alternatives, not a total)
NO_TOTAL = {"levelized-cost-of-energy", "carbon-tax-trading-coverage"}


def h_data(q):
    """The data catalogue with the newest value of each annual series for one country. q: country= code (default BRA); topic="""
    code = _countries(q.get("country"), ("BRA",), 1)[0]
    topic = (q.get("topic") or "").lower()
    if topic and topic not in owid.TOPICS and topic != "live":
        raise ValueError(f"topic: {' | '.join(owid.TOPICS)} | live")
    slugs = [s for s, v in owid.CHARTS.items() if not topic or v[0] == topic]
    ok, err, pending = charts(slugs)
    out = []
    for s in slugs:
        tp, pt, en, unit, digits, factor = owid.CHARTS[s]
        c = ok.get(s)
        row = latest(c, code, factor) if c and s not in NO_TOTAL else None
        world = latest(c, "OWID_WRL", factor) if c and s not in NO_TOTAL else None
        out.append({"id": f"owid:{s}", "topic": tp, "label": [pt, en], "unit": list(unit), "digits": digits, "freq": "A", "source": "Our World in Data",
                    **{k: (row or {}).get(k) for k in ("year", "value", "prev_year", "prev")}, "world": (world or {}).get("value"),
                    "columns": len(c["columns"]) if c else None, "fetched_at": c["meta"]["fetched_at"] if c else None,
                    "stale": c["meta"]["stale"] if c else False, "error": err.get(s), "pending": s in pending})
    if not topic or topic == "live":
        for sid, (tp, pt, en, unit, digits, freq) in LIVE.items():
            out.append({"id": sid, "topic": tp, "label": [pt, en], "unit": list(unit), "digits": digits, "freq": freq,
                        "source": {"ember": "Ember", "ons": "ONS", "ccee": "CCEE"}[sid.split(":")[0]], "year": None, "value": None, "prev_year": None,
                        "prev": None, "world": None, "columns": None, "fetched_at": None, "stale": False, "error": None, "pending": False})
    at = [c["meta"]["fetched_at"] for c in ok.values()]
    return {"country": code, "rows": out, "topics": [{"id": k, "label": list(v)} for k, v in {**owid.TOPICS, "live": ("Mensal, diário e horário", "Monthly, daily and hourly")}.items()],
            "countries": [{"id": k, "label": list(v)} for k, v in owid.COUNTRIES.items()], "pending": len(pending), "errors": err,
            "ingested_at": min(at, default=None), "stale": any(c["meta"]["stale"] for c in ok.values())}


# ------------------------------------------------------------------ outlooks

EV = {"share": "electric-car-sales-share", "sales": "electric-car-sales", "stock": "electric-car-stocks"}


def h_evo(q):
    """Electric cars by country: share of new-car sales, sales and fleet, newest year and the year before (IEA via OWID; history only)"""
    ok, err, pending = charts(EV.values())
    rows = []
    for code, name in owid.COUNTRIES.items():
        r: dict = {"id": code, "label": list(name)}
        for k, slug in EV.items():
            x = latest(ok[slug], code, owid.CHARTS[slug][5]) if slug in ok else None
            r[k], r[k + "_prev"], r[k + "_year"] = (x["value"], x["prev"], x["year"]) if x else (None, None, None)
        if any(r[k] is not None for k in EV):
            rows.append(r)
    one = next(iter(ok.values()), None)
    info = (owid.info(EV["share"]) if one else None) or {}
    return {"rows": rows, "errors": err, "pending": len(pending), "citation": info.get("citation"), "source": "Our World in Data",
            "ingested_at": one["meta"]["fetched_at"] if one else None, "stale": any(c["meta"]["stale"] for c in ok.values()),
            "url": owid.page(EV["share"])}


AGG = {"prices": "mean", "supply": "mean", "power": "sum", "capacity": "last"}


def annual(points: dict[str, float], how: str) -> dict[str, float]:
    """Complete years only: mean, sum or December of twelve months."""
    by: dict[str, list] = {}
    for m, v in sorted(points.items()):
        by.setdefault(m[:4], []).append(v)
    return {y: v[-1] if how == "last" else (sum(v) if how == "sum" else sum(v) / 12) for y, v in by.items() if len(v) == 12}


def h_neo(q):
    """EIA outlooks: the Short-Term Energy Outlook (annual values of complete years, forecast year marked) and the Annual Energy Outlook
    (US, one case, to 2050)"""
    out: dict = {"steo": None, "aeo": None, "errors": {}}
    try:
        d, at, stale = eia_outlook.steo()
        fy = (d["forecast_from"] or "9999")[:4]
        rows = []
        for code, (_, group, pt, en, upt, uen, digits) in eia_outlook.STEO.items():
            pts = d["series"].get(code)
            if pts:
                unit = [upt, uen] if AGG[group] != "sum" else ["TWh/ano", "TWh/year"]
                rows.append({"code": code, "id": f"eia:steo:{code}", "group": group, "label": [pt, en], "unit": unit, "digits": digits,
                             "agg": AGG[group], "years": annual(pts, AGG[group])})
        out["steo"] = {"issue": d["issue"], "forecast_from": d["forecast_from"], "forecast_year": fy, "rows": rows, "ingested_at": at, "stale": stale,
                       "url": eia_outlook.STEO_PAGE, "source": "EIA STEO"}
    except SourceError as e:
        out["errors"]["steo"] = str(e)
    rows, info = [], None
    for n in sorted({t for t, _ in eia_outlook.AEO}):
        try:
            d, at, stale = eia_outlook.aeo(n)
        except SourceError as e:
            out["errors"][f"aeo{n}"] = str(e)
            continue
        info = info or {"report": d["report"], "case": d["case"], "released": d["released"], "ingested_at": at, "stale": stale}
        for (t, code), (pt, en, unit) in eia_outlook.AEO.items():
            s = d["series"].get(code) if t == n else None
            if s:
                y0, y1 = min(s), max(s)
                years = int(y1) - int(y0)
                rows.append({"code": code, "id": f"eia:aeo:{code}", "label": [pt, en], "unit": unit, "first": y0, "last": y1,
                             "years": {y: s[y] for y in s if y in (y0, y1) or int(y) % 5 == 0},
                             "cagr": (s[y1] / s[y0]) ** (1 / years) - 1 if years and s[y0] > 0 and s[y1] > 0 else None})
    if rows:
        out["aeo"] = {**(info or {}), "rows": rows, "url": eia_outlook.AEO_PAGE, "source": "EIA AEO"}
    return out


SCORE = ("share-electricity-renewables", "share-electricity-low-carbon", "share-electricity-solar", "share-electricity-wind", "carbon-intensity-electricity",
         "electricity-demand", "per-capita-electricity-demand", "renewable-share-energy", "low-carbon-share-energy", "co2-per-unit-energy",
         "annual-co2-emissions-per-country", "co2-emissions-per-capita", "emissions-weighted-carbon-price", "electric-car-sales-share",
         "installed-solar-pv-capacity", "cumulative-installed-wind-energy-capacity-gigawatts")


def rank(chart: dict, code: str, factor: float) -> tuple[int, int] | None:
    """(position from the highest, countries) in the same year among COUNTRIES without the aggregates."""
    mine = latest(chart, code, factor)
    if mine is None or code.startswith("OWID_"):
        return None
    vals = [x["value"] for c in owid.COUNTRIES if not c.startswith("OWID_") and (x := latest(chart, c, factor)) and x["year"] == mine["year"]]
    return (1 + sum(1 for v in vals if v > mine["value"]), len(vals))


def h_transition(q):
    """Transition scorecard of one country: newest value, 5 and 10 years earlier, the world and the position among the countries
    covered. q: country= code (default BRA)"""
    code = _countries(q.get("country"), ("BRA",), 1)[0]
    ok, err, pending = charts(SCORE)
    rows = []
    for s in SCORE:
        tp, pt, en, unit, digits, factor = owid.CHARTS[s]
        c = ok.get(s)
        x = latest(c, code, factor) if c else None
        w = latest(c, "OWID_WRL", factor) if c else None
        r = rank(c, code, factor) if c else None
        rows.append({"id": f"owid:{s}", "label": [pt, en], "unit": list(unit), "digits": digits, "year": x and x["year"], "value": x and x["value"],
                     "y5": x and x["y5"], "y10": x and x["y10"], "world": w and w["value"], "world_year": w and w["year"],
                     "rank": r and r[0], "of": r and r[1], "error": err.get(s), "pending": s in pending})
    at = [c["meta"]["fetched_at"] for c in ok.values()]
    return {"country": code, "label": list(owid.COUNTRIES[code]), "rows": rows, "pending": len(pending), "errors": err,
            "countries": [{"id": k, "label": list(v)} for k, v in owid.COUNTRIES.items()], "source": "Our World in Data",
            "ingested_at": min(at, default=None), "stale": any(c["meta"]["stale"] for c in ok.values())}


# ------------------------------------------------------------------ Brazilian grid

def _near(t: dict, day: str, sub: str, back: int) -> float | None:
    """Value `back` days before `day` (or up to 3 days earlier, when that day is missing)."""
    d = date.fromisoformat(day) - timedelta(days=back)
    for k in range(4):
        v = t.get((d - timedelta(days=k)).isoformat(), {}).get(sub)
        if v is not None:
            return v
    return None


def ear_table(t: dict) -> list[dict]:
    out = []
    for s in ("SIN", *ons_power.SUBS):
        day = next((d for d in reversed(t) if s in t[d]), None)
        if day:
            out.append({"sub": s, "label": list(SUB_NAMES[s]), "date": day, "value": t[day][s], "d7": _near(t, day, s, 7), "d30": _near(t, day, s, 30),
                        "y1": _near(t, day, s, 365)})
    return out


def cmo_table(t: dict) -> list[dict]:
    out = []
    for s in ons_power.SUBS:
        ds = [d for d in t if s in t[d]]
        if ds:
            out.append({"sub": s, "label": list(SUB_NAMES[s]), "date": ds[-1], "value": t[ds[-1]][s], "w1": t[ds[-2]][s] if len(ds) > 1 else None,
                        "w4": t[ds[-5]][s] if len(ds) > 4 else None, "y1": _near(t, ds[-1], s, 364)})
    return out


def pld_table(days: dict) -> list[dict]:
    out = []
    for s in ons_power.SUBS:
        ds = [d for d in days if s in days[d]]
        if not ds:
            continue
        hrs = [x for x in days[ds[-1]][s] if x is not None]
        means = {d: mean(days[d][s]) for d in ds}
        month = [v for d, v in means.items() if d[:7] == ds[-1][:7] and v is not None]
        out.append({"sub": s, "label": list(SUB_NAMES[s]), "date": ds[-1], "value": mean(hrs), "min": min(hrs, default=None), "max": max(hrs, default=None),
                    "d1": means.get(ds[-2]) if len(ds) > 1 else None, "month": mean(month)})
    return out


def mix_table(days: dict, n: int = 30) -> dict | None:
    """Average MWmed and share of each source in the last n complete days, and in the same days a year earlier."""
    ds = list(days)[-n:]
    if not ds:
        return None
    ix = [i for i, m in enumerate(ons_power.MIX) if m != "load"]

    def avg(keys):
        vals = {i: mean([days[d][i] for d in keys if d in days]) for i in range(len(ons_power.MIX))}
        tot = sum(vals[i] for i in ix if vals[i] is not None)
        return vals, tot or None

    now, tot = avg(ds)
    then, tot0 = avg([(date.fromisoformat(d) - timedelta(days=364)).isoformat() for d in ds])
    return {"from": ds[0], "to": ds[-1], "load": now[ons_power.MIX.index("load")], "total": tot,
            "rows": [{"id": ons_power.MIX[i], "label": list(MIX_NAMES[ons_power.MIX[i]]), "value": now[i], "share": now[i] / tot if tot and now[i] is not None else None,
                      "share_y1": then[i] / tot0 if tot0 and then[i] is not None else None} for i in ix]}


def overview() -> dict:
    jobs = {"ear": lambda: (lambda r: {"rows": ear_table(r[0]), **r[1]})(ons_power.merged("ear", 2)),
            "cmo": lambda: (lambda r: {"rows": cmo_table(r[0]), **r[1]})(ons_power.merged("cmo", 2)),
            "pld": lambda: (lambda r: {"rows": pld_table(r[0]), "source": "CCEE", "url": ccee.PAGE, "fetched_at": r[1], "stale": r[2]})(pld_days(2)),
            "mix": lambda: (lambda r: {"table": mix_table(r[0].get("SIN", {})), **r[1]})(ons_power.balance(2))}
    out: dict = {"errors": {}}
    pool = ThreadPoolExecutor(4, thread_name_prefix="bnef-grid")
    futs = {pool.submit(f): k for k, f in jobs.items()}
    done, pending = wait(futs, timeout=18)
    pool.shutdown(wait=False)
    for f in done:
        try:
            out[futs[f]] = f.result()
        except SourceError as e:
            out[futs[f]] = None
            out["errors"][futs[f]] = str(e)
    for f in pending:
        out[futs[f]] = None
    out["pending"] = [futs[f] for f in pending]
    out["as_of"] = now_iso()
    return out


def curtail_ttl(month: str, today: date) -> float:
    age = (today.year * 12 + today.month) - (int(month[:4]) * 12 + int(month[5:7]))
    return 86400 if age <= 0 else 5 * 86400 if age == 1 else 120 * 86400


def curtailment(n: int) -> dict:
    """The last n months (the newest complete one first in the queue, one download at a time)."""
    today = date.today()
    months = months_back(n, today)
    order = [m for m in reversed(months[:-1])] + months[-1:] if n > 1 else months
    got, busy = {}, False
    for m in order:
        key, ttl = f"bnef:ons:curtail:{m}", curtail_ttl(m, today)
        _, rec = kvcache._load(key)
        if rec is None and busy:  # wait for the download that is running before starting the next one
            got[m] = {"data": None, "status": "queued", "error": None, "ingested_at": None, "stale": False}
            continue
        got[m] = background(key, ttl, lambda m=m: ons_power.curtailment_month(int(m[:4]), int(m[5:7])))
        busy = busy or got[m]["status"] == "loading"
    rows, days, states = [], {}, {}
    for m in months:
        g = got[m]
        d = g["data"]
        row = {"month": m, "status": g["status"], "error": g["error"], "ingested_at": g["ingested_at"], "stale": g["stale"], "provisional": m == months[-1]}
        for k in ("wind", "solar"):
            x = (d or {}).get(k)
            row[k] = {"cut": x["cut"], "generated": x["generated"], "rate": x["cut"] / (x["cut"] + x["generated"]) if x["cut"] + x["generated"] > 0 else None} if x else None
            for day, r in (x or {}).get("days", {}).items():
                for why, v in r.items():
                    cell = days.setdefault(day, {})
                    cell[why] = round(cell.get(why, 0.0) + v, 4)
            for uf, v in (x or {}).get("states", {}).items():
                st = states.setdefault(uf, {"wind": 0.0, "solar": 0.0})
                st[k] += v
        rows.append(row)
    lines = [_line(r, REASON_NAMES[r], [(d, days[d].get(r, 0.0)) for d in sorted(days)]) for r in ("ENE", "CNF", "REL", "OTHER")
             if any(r in v for v in days.values())]
    return {"months": rows, "lines": lines, "states": sorted(({"uf": u, **v, "total": v["wind"] + v["solar"]} for u, v in states.items()), key=lambda r: -r["total"]),
            "unit": ["GWh", "GWh"], "source": "ONS", "url": ons_power.PAGES["curtailment"],
            "status": "loading" if any(r["status"] in ("loading", "queued") for r in rows) else "ok",
            "ingested_at": min((r["ingested_at"] for r in rows if r["ingested_at"]), default=None)}


TECH = {"hydro": ("Hidrelétrica (UHE)", "Hydro (UHE)"), "small_hydro": ("PCH e CGH", "Small hydro"), "wind": ("Eólica", "Wind"), "solar": ("Solar (centralizada)", "Solar (utility scale)"),
        "biomass": ("Biomassa", "Biomass"), "thermal": ("Térmica fóssil e outras", "Fossil and other thermal"), "nuclear": ("Nuclear", "Nuclear"), "other": ("Outras", "Other")}


def pipeline() -> dict:
    got = background("bnef:aneel:siga", aneel.TTL, aneel.fetch)
    d, rows = got["data"], []
    if d is None:
        return {"date": None, "plants": 0, "rows": [], "states": [], "lines": [], "unit": ["GW", "GW"], "source": "ANEEL SIGA", "url": aneel.PAGE,
                "ingested_at": None, "stale": False, "status": got["status"], "error": got["error"]}
    for k, name in TECH.items():
        ph = d["phases"].get(k)
        if ph:
            rows.append({"id": k, "label": list(name), **{p: {"n": ph[p][0], "gw": ph[p][1]} if p in ph else None for p in ("operating", "building", "not_started")}})
    st = [{"uf": u, **{p: v.get(p) for p in ("operating", "building", "not_started")}} for u, v in d["states"].items()]
    st.sort(key=lambda r: -((r["building"] or 0) + (r["not_started"] or 0)))
    top = max((y for ys in d["years"].values() for y in ys), default=None)
    years = [str(y) for y in range(int(top) - 14, int(top) + 1)] if top else []
    lines = [_line(k, TECH[k], [(f"{y}-12-31", d["years"].get(k, {}).get(y, 0.0)) for y in years]) for k in TECH if d["years"].get(k)]
    return {"date": d["date"], "plants": d["rows"], "rows": rows, "states": st, "lines": lines, "unit": ["GW", "GW"], "source": "ANEEL SIGA", "url": aneel.PAGE,
            "ingested_at": got["ingested_at"], "stale": got["stale"], "status": got["status"], "error": got["error"]}


def h_grid(q):
    """Brazilian power system. q: part= overview (reservoirs, marginal cost, PLD, balance) | pld (hourly; months= 1-6) | curtailment (wind
    and solar energy not generated by ONS order; months= 1-6, downloaded in the background) | pipeline (ANEEL SIGA)"""
    part = (q.get("part") or "overview").lower()
    if part == "overview":
        return {"part": part, **overview()}
    if part == "pld":
        days, at, stale = pld_days(_int(q, "months", 2, 1, 6))
        return {"part": part, "days": days, "table": pld_table(days), "subs": [{"id": s, "label": list(SUB_NAMES[s])} for s in ons_power.SUBS],
                "unit": ["R$/MWh", "R$/MWh"], "source": "CCEE", "url": ccee.PAGE, "ingested_at": at, "stale": stale}
    if part == "curtailment":
        return {"part": part, **curtailment(_int(q, "months", 2, 1, 6))}
    if part == "pipeline":
        return {"part": part, **pipeline()}
    raise ValueError("part: overview | pld | curtailment | pipeline")


ROUTES_GET: list = [
    (r"^/api/bnef/research$", h_research),
    (r"^/api/bnef/themes$", h_themes),
    (r"^/api/bnef/series$", h_series),
    (r"^/api/bnef/data$", h_data),
    (r"^/api/bnef/evo$", h_evo),
    (r"^/api/bnef/neo$", h_neo),
    (r"^/api/bnef/transition$", h_transition),
    (r"^/api/bnef/grid$", h_grid),
]
ROUTES_POST: list = []
