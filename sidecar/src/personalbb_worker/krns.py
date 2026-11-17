"""KRNS AI — data for the add-on dashboard (KRNS function).

* Maritime logistics from IMF PortWatch (keyless ArcGIS services, AIS-derived): daily port calls by vessel type for a
  country (China, USA) or a set of ports (US West Coast, Shanghai, Ningbo…), the monthly trade nowcast, every port
  with its coordinates and vessel counts, and the global shipping-route network for the map.
* The policy-maker listener: the latest Fed (speeches, FOMC statements/minutes), ECB (speeches, decisions, accounts),
  Copom, Bank of England (Monetary Policy Summary and Minutes, Monetary Policy Report, speeches; sources/boe.py) and
  Bank of Japan (statements, Summary of Opinions, minutes, Outlook "Bank's View", speeches; sources/boj.py), read with a hawkish/dovish lexicon (English + Portuguese, negation-aware) that scores the
  intent, quotes the sentences it used and maps the likely market impact. A heuristic, not a forecast; an optional
  AI reading (the user's Anthropic key, on demand) goes through ai.call and its daily budget.
* Topic news (Bing News RSS with thumbnails, Google News RSS as the fallback) and an image proxy limited to Bing's
  thumbnail host, so the Tauri CSP (img-src blob:) can show them.
* Trend tiles: US payrolls/unemployment and industrial production (FRED public CSV, keyless) and the Fed's tone.

Macro cycles per country come from cycles.py (/api/cycl) and live AIS vessels from vessels.py (/api/ship/vessels):
the dashboard calls those routes directly. Nothing here invents a value: a missing figure stays None."""

import hashlib
import json
import math
import re
import threading
import time
import urllib.parse
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone

from . import ai, cbank, macroseries, newsfeed, store
from .docviewer import Raw
from .kvcache import cached
from .net import SourceError, get_bytes, get_json, now_iso
from .sources import bcb_site, boe, boj

# ------------------------------------------------------------------ IMF PortWatch

PW_SOURCE = "IMF PortWatch"
PW_URL = "https://portwatch.imf.org"
PW_BASE = "https://services9.arcgis.com/weJ1QsnbMYJlCHdG/arcgis/rest/services"
PW_TTL = 12 * 3600          # PortWatch publishes once a day, about a week behind
PORTS_TTL = 7 * 86400
ROUTES_TTL = 30 * 86400
PW_PAGE = 1000              # the services' maxRecordCount

TYPES = ("containers", "tankers", "bulkers", "others")
# PortWatch fields per dashboard type ("others" = general cargo + ro-ro).
TYPE_FIELDS = {"containers": ("portcalls_container",), "tankers": ("portcalls_tanker",),
               "bulkers": ("portcalls_dry_bulk",), "others": ("portcalls_general_cargo", "portcalls_roro")}
DAILY_FIELDS = ("date", "portcalls_container", "portcalls_tanker", "portcalls_dry_bulk", "portcalls_general_cargo",
                "portcalls_roro", "import", "export")

# Groups the dashboard asks for. A country reads the country table (Daily_Trade_Data_REG, quick); a port set reads
# Daily_Ports_Data and sums the ports per day (slower on PortWatch's side: cached).
GROUPS = {
    "CHN": {"label": ["China", "China"], "iso3": "CHN"},
    "USA": {"label": ["EUA", "USA"], "iso3": "USA"},
    "USWC": {"label": ["Costa Oeste dos EUA", "US West Coast"], "trade": "USA",
             "ports": {"port664": "Los Angeles-Long Beach", "port839": "Oakland", "port1248": "Tacoma", "port1175": "Seattle"},
             "note": ["Proxy da rota China ⇄ EUA: chegadas nos portos da Costa Oeste dos EUA (LA-Long Beach, Oakland, Tacoma, Seattle).",
                      "Proxy for the China ⇄ US lane: calls at the US West Coast ports (LA-Long Beach, Oakland, Tacoma, Seattle)."]},
    "SHA": {"label": ["Shanghai", "Shanghai"], "trade": "CHN", "ports": {"port1188": "Shanghai"}},
    "NGB": {"label": ["Ningbo", "Ningbo"], "trade": "CHN", "ports": {"port824": "Ningbo"}},
    "TAO": {"label": ["Qingdao", "Qingdao"], "trade": "CHN", "ports": {"port1069": "Qingdao Port"}},
    "TSN": {"label": ["Tianjin", "Tianjin"], "trade": "CHN", "ports": {"port1297": "Tianjin Xin Gang"}},
    "CAN": {"label": ["Guangzhou", "Guangzhou"], "trade": "CHN", "ports": {"port425": "Guangzhou (Nansha)"}},
    "BRA": {"label": ["Brasil", "Brazil"], "iso3": "BRA"},
    "SSZ": {"label": ["Santos", "Santos"], "trade": "BRA", "ports": {"port1160": "Santos"}},
    "BRP": {"label": ["Portos do Brasil", "Brazilian ports"], "trade": "BRA",
            "ports": {"port1160": "Santos", "port2045": "Itaguaí", "port1104": "Rio Grande", "port506": "Itaqui", "port1002": "Suape", "port1010": "Pecém"},
            "note": ["Soma das escalas em Santos, Itaguaí, Rio Grande, Itaqui, Suape e Pecém (os maiores portos do PortWatch no Brasil).",
                     "Sum of calls at Santos, Itaguaí, Rio Grande, Itaqui, Suape and Pecém (PortWatch's largest Brazilian ports)."]},
}
DAYS_DEFAULT, DAYS_MIN, DAYS_MAX = 120, 35, 365


# The IMF's ArcGIS organisation has ONE quota for every user of every service ("maximum allowed request units (6000)
# per Minute. Retry after 60 sec."). When it answers 429 nothing here asks again until that time has passed (callers
# get the same message at once and kvcache serves the last good answer, marked stale), and at most two queries run at
# a time so one dashboard does not add a burst to a quota that is already short.
PW_SLOTS = threading.BoundedSemaphore(2)
PW_RETRY_DEFAULT = 60.0
PW_RETRIES, PW_RETRY_PAUSE = 2, 1.5
_pw_block = {"until": 0.0, "msg": ""}


def pw_quota_wait(err: dict) -> float:
    """Seconds PortWatch asks to wait in a 429 error ("Retry after 60 sec."); 60 when it does not say."""
    text = " ".join(str(x) for x in (err.get("details") or [])) + " " + str(err.get("message") or "")
    m = re.search(r"retry after (\d{1,4}) ?sec", text, re.I)
    return float(m.group(1)) if m else PW_RETRY_DEFAULT


def _pw_query(service: str, params: dict, layer: int = 0) -> dict:
    """One ArcGIS REST query; ArcGIS reports errors inside a 200 response, raised here as SourceError."""
    if time.time() < _pw_block["until"]:
        raise SourceError(PW_SOURCE, _pw_block["msg"])
    p = {"f": "json", **params}
    for attempt in range(PW_RETRIES + 1):
        with PW_SLOTS:
            d = get_json(f"{PW_BASE}/{service}/FeatureServer/{layer}/query?{urllib.parse.urlencode(p)}", PW_SOURCE, timeout=150)
        # The service answers a well-formed query with 400 "Invalid query parameters" now and then (seen 2026-11-17 on a
        # port query that succeeded seconds later): ask again a couple of times before giving up.
        if isinstance(d, dict) and (d.get("error") or {}).get("code") == 400 and attempt < PW_RETRIES:
            time.sleep(PW_RETRY_PAUSE * (attempt + 1))
            continue
        break
    if not isinstance(d, dict):
        raise SourceError(PW_SOURCE, "resposta inesperada / unexpected response")
    if d.get("error"):
        err = d["error"]
        if err.get("code") == 429:
            wait = pw_quota_wait(err)
            _pw_block.update(until=time.time() + wait,
                             msg=f"cota de requisições esgotada (limite compartilhado do FMI); nova tentativa em {wait:.0f} s / request quota exhausted (shared IMF limit); retrying in {wait:.0f} s")
            raise SourceError(PW_SOURCE, _pw_block["msg"])
        if err.get("code") == 499:  # seen 2026-11-17 on Daily_Ports_Data and Daily_Chokepoints_Data while the country table stayed open
            raise SourceError(PW_SOURCE, f"{service}: o FMI está exigindo token para esta tabela (acesso público suspenso no momento) / {service}: the IMF is requiring a token for this table (public access currently suspended)")
        raise SourceError(PW_SOURCE, f"{err.get('code', '')} {err.get('message', 'erro')}".strip())
    return d


def _pw_rows(service: str, params: dict, layer: int = 0, max_pages: int = 6) -> list[dict]:
    """Every row's attributes, following resultOffset pages."""
    out: list[dict] = []
    for page in range(max_pages):
        d = _pw_query(service, {**params, "resultOffset": page * PW_PAGE, "resultRecordCount": PW_PAGE}, layer)
        feats = d.get("features") or []
        out.extend((f.get("attributes") or {}) for f in feats)
        if len(feats) < PW_PAGE and not d.get("exceededTransferLimit"):
            break
    return out


def _num(v):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) else None


def _add(a, b):
    """None + None = None (missing stays missing); None + x = x."""
    if a is None:
        return b
    return a if b is None else a + b


def daily_rows(attrs: list[dict]) -> list[dict]:
    """PortWatch rows (one per date, or per port and date) → one row per date, oldest first, ports summed, typed:
    {date, containers, tankers, bulkers, others, imports, exports, ports}."""
    by: dict[str, dict] = {}
    for a in attrs:
        d = str(a.get("date") or "")[:10]
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", d):
            continue
        r = by.setdefault(d, {"date": d, **{t: None for t in TYPES}, "imports": None, "exports": None, "ports": 0})
        for t, fields in TYPE_FIELDS.items():
            v = None
            for f in fields:
                v = _add(v, _num(a.get(f)))
            r[t] = _add(r[t], v)
        r["imports"] = _add(r["imports"], _num(a.get("import")))
        r["exports"] = _add(r["exports"], _num(a.get("export")))
        r["ports"] += 1
    return [by[k] for k in sorted(by)]


def moving_avg(vals: list, n: int = 7, min_obs: int = 5) -> list:
    """Trailing n-day mean; None where fewer than min_obs of the window are present."""
    out = []
    for i in range(len(vals)):
        w = [v for v in vals[max(0, i - n + 1):i + 1] if v is not None]
        out.append(round(sum(w) / len(w), 2) if len(w) >= min_obs else None)
    return out


def _mean(xs: list, need: int):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if len(xs) >= need else None


def summary(vals: list) -> dict:
    """Last 7 days' mean vs the 28 days before (calls per day), and the window's mean. None when the data is short."""
    last7 = _mean(vals[-7:], 5)
    base = _mean(vals[-35:-7], 20) if len(vals) >= 27 else None
    avg = _mean(vals, max(5, len(vals) // 3)) if vals else None
    chg = (last7 / base - 1) * 100 if last7 is not None and base else None
    return {"last7": None if last7 is None else round(last7, 1), "base28": None if base is None else round(base, 1),
            "chg_pct": None if chg is None else round(chg, 1), "avg": None if avg is None else round(avg, 1),
            "trend": None if chg is None else ("up" if chg > 2 else "down" if chg < -2 else "flat")}


def _since(days: int) -> str:
    return (date.today() - timedelta(days=days + 10)).isoformat()  # PortWatch runs ~1 week behind


def month_filter(since: str, today: date | None = None) -> str:
    """ArcGIS where clause on the indexed year/month fields covering `since` (YYYY-MM-DD) to today: on the port table
    it answers in seconds where a date comparison times out (HTTP 504)."""
    today = today or date.today()
    y, m = int(since[:4]), int(since[5:7])
    by: dict[int, list[int]] = {}
    while (y, m) <= (today.year, today.month):
        by.setdefault(y, []).append(m)
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return "(" + " OR ".join(f"(year={yy} AND month IN ({','.join(map(str, ms))}))" for yy, ms in by.items()) + ")"


def _port_rows(pid: str, since: str) -> list[dict]:
    try:  # a pool thread: its own store connection, closed when done
        return _pw_rows("Daily_Ports_Data", {"where": f"portid='{pid}' AND {month_filter(since)}",
                                             "outFields": ",".join(DAILY_FIELDS), "returnGeometry": "false"}, max_pages=2)
    finally:
        store.close()


def _fetch_group(gid: str, days: int) -> list[dict]:
    g = GROUPS[gid]
    since = _since(days)
    if g.get("iso3"):
        attrs = _pw_rows("Daily_Trade_Data_REG", {"where": f"ISO3='{g['iso3']}' AND date >= DATE '{since}'",
                                                  "outFields": ",".join(DAILY_FIELDS), "orderByFields": "date", "returnGeometry": "false"})
    else:  # one query per port, in parallel (a multi-port query times out on PortWatch's side)
        with ThreadPoolExecutor(max_workers=len(g["ports"])) as pool:
            parts = list(pool.map(lambda pid: _port_rows(pid, since), g["ports"]))
        attrs = [a for part in parts for a in part if str(a.get("date") or "")[:10] >= since]
    rows = daily_rows(attrs)
    n_ports = len(g.get("ports") or {})
    if n_ports > 1:
        while rows and rows[-1]["ports"] < n_ports:  # the newest day(s) not yet published for every port
            rows.pop()
        for r in rows:
            if r["ports"] < n_ports:
                r.update({t: None for t in TYPES}, imports=None, exports=None)
    if not rows:
        raise SourceError(PW_SOURCE, f"{gid}: sem observações / {gid}: no observations")
    return rows[-days:]


def trade_nowcast(iso3: str) -> dict:
    """Monthly trade nowcast (IMF PortWatch TradeNow, value and volume indices): last 13 months, oldest first."""
    def fetch():
        attrs = _pw_rows("Monthly_TradeNow", {"where": f"ISO3='{iso3}'", "outFields": "date,trade_value,trade_volume,value_import_total,value_export_total",
                                              "orderByFields": "date DESC", "returnGeometry": "false"}, max_pages=1)
        rows = [{"date": str(a.get("date") or "")[:10], "value": _num(a.get("trade_value")), "volume": _num(a.get("trade_volume")),
                 "imports": _num(a.get("value_import_total")), "exports": _num(a.get("value_export_total"))} for a in attrs[:25]]
        return sorted((r for r in rows if r["date"]), key=lambda r: r["date"])
    rows, ing, stale = cached(f"krns:tradenow:v1:{iso3}", PW_TTL, fetch)
    last = rows[-1] if rows else None
    yago = next((r for r in rows if last and r["date"] == f"{int(last['date'][:4]) - 1}{last['date'][4:]}"), None)
    yoy = lambda k: round((last[k] / yago[k] - 1) * 100, 1) if last and yago and last.get(k) and yago.get(k) else None
    return {"iso3": iso3, "months": rows[-13:], "last": last, "value_yoy": yoy("value"), "volume_yoy": yoy("volume"),
            "ingested_at": ing, "stale": stale}


def h_logistics(q):
    """Daily port calls by vessel type (containers, tankers, dry bulk, others) for a country or port group, IMF PortWatch.

    group: CHN | USA | USWC | SHA | NGB | TAO | TSN | CAN (default CHN); days: 35–365 (default 120).
    Returns dates, the daily values and their 7-day mean per type, last-7-days vs prior-28-days, imports/exports
    (metric tons), the monthly trade nowcast and the data lag (PortWatch runs about a week behind)."""
    gid = (q.get("group") or "CHN").upper()
    if gid not in GROUPS:
        raise ValueError(f"grupo desconhecido: {gid} ({', '.join(GROUPS)}) / unknown group: {gid} ({', '.join(GROUPS)})")
    v = q.get("days") or ""
    days = int(v) if v.isdigit() else DAYS_DEFAULT
    if not DAYS_MIN <= days <= DAYS_MAX:
        raise ValueError(f"days deve estar entre {DAYS_MIN} e {DAYS_MAX} / days must be between {DAYS_MIN} and {DAYS_MAX}")
    rows, ing, stale = cached(f"krns:pw:v2:{gid}:{days}", PW_TTL, lambda: _fetch_group(gid, days))
    g = GROUPS[gid]
    dates = [r["date"] for r in rows]
    daily = {t: [r[t] for r in rows] for t in TYPES}
    total = [None if any(r[t] is None for t in TYPES) else sum(r[t] for t in TYPES) for r in rows]
    latest = dates[-1] if dates else None
    out = {"group": gid, "label": g["label"], "ports": list(g.get("ports", {}).values()), "iso3": g.get("iso3"),
           "dates": dates, "daily": daily, "ma7": {t: moving_avg(daily[t]) for t in TYPES},
           "summary": {**{t: summary(daily[t]) for t in TYPES}, "total": summary(total)},
           "imports": summary([r["imports"] for r in rows]), "exports": summary([r["exports"] for r in rows]),
           "latest": latest, "lag_days": (date.today() - date.fromisoformat(latest)).days if latest else None,
           "note": g.get("note"), "source": PW_SOURCE, "url": PW_URL, "ingested_at": ing, "stale": stale, "errors": []}
    iso = g.get("iso3") or g.get("trade")
    if iso:
        try:
            out["trade"] = trade_nowcast(iso)
        except SourceError as e:
            out["errors"].append(str(e))
    return out


PORT_FIELDS = ("portid", "portname", "ISO3", "lat", "lon", "vessel_count_total", "vessel_count_container",
               "vessel_count_tanker", "vessel_count_dry_bulk", "vessel_count_general_cargo", "vessel_count_RoRo")


def compact_ports(attrs: list[dict]) -> list[list]:
    """[[id, name, iso3, lat, lon, total, containers, tankers, bulkers, others]] — ports without coordinates dropped."""
    out = []
    for a in attrs:
        lat, lon = _num(a.get("lat")), _num(a.get("lon"))
        if lat is None or lon is None or not (-90 <= lat <= 90 and -180 <= lon <= 180):
            continue
        others = _add(_num(a.get("vessel_count_general_cargo")), _num(a.get("vessel_count_RoRo")))
        out.append([a.get("portid"), a.get("portname"), a.get("ISO3"), round(lat, 4), round(lon, 4), _num(a.get("vessel_count_total")),
                    _num(a.get("vessel_count_container")), _num(a.get("vessel_count_tanker")), _num(a.get("vessel_count_dry_bulk")), others])
    return out


def h_ports(q):
    """Every PortWatch port with coordinates and its vessel counts by type (for the map): compact rows, see `fields`."""
    def fetch():
        attrs = _pw_rows("PortWatch_ports_database", {"where": "1=1", "outFields": ",".join(PORT_FIELDS),
                                                      "orderByFields": "ObjectId", "returnGeometry": "false"})
        rows = compact_ports(attrs)
        if not rows:
            raise SourceError(PW_SOURCE, "lista de portos vazia / empty port list")
        return rows
    rows, ing, stale = cached("krns:ports:v1", PORTS_TTL, fetch)
    return {"fields": ["id", "name", "iso3", "lat", "lon", "total", "containers", "tankers", "bulkers", "others"],
            "ports": rows, "count": len(rows), "source": PW_SOURCE, "url": PW_URL, "ingested_at": ing, "stale": stale,
            "note": ["Navios distintos que fizeram escala no porto (base PortWatch, AIS).",
                     "Distinct vessels that called at the port (PortWatch base, AIS)."]}


def route_lines(geojson: dict, min_points: int = 2) -> list[list]:
    """GeoJSON (Multi)LineString features → [[ [lon, lat], … ], …]."""
    out = []
    for f in (geojson or {}).get("features") or []:
        g = f.get("geometry") or {}
        parts = g.get("coordinates") or []
        if g.get("type") == "LineString":
            parts = [parts]
        elif g.get("type") != "MultiLineString":
            continue
        for line in parts:
            pts = [[round(p[0], 2), round(p[1], 2)] for p in line if isinstance(p, (list, tuple)) and len(p) >= 2
                   and _num(p[0]) is not None and _num(p[1]) is not None]
            if len(pts) >= min_points:
                out.append(pts)
    return out


def h_routes(q):
    """Global shipping-route network (PortWatch layer, generalised to ~0.2°) as polylines for the map."""
    def fetch():
        params = {"where": "1=1", "outFields": "*", "outSR": "4326", "f": "geojson", "maxAllowableOffset": "0.2", "geometryPrecision": "2"}
        try:
            d = _pw_query("Global_Shipping_Routes", params, layer=15)
        except SourceError:  # the generalised GeoJSON sometimes fails once (HTTP 400) while the server builds it
            d = _pw_query("Global_Shipping_Routes", params, layer=15)
        lines = route_lines(d)
        if not lines:
            raise SourceError(PW_SOURCE, "rotas vazias / empty routes")
        return lines
    lines, ing, stale = cached("krns:routes:v1", ROUTES_TTL, fetch)
    return {"lines": lines, "count": len(lines), "source": PW_SOURCE, "url": PW_URL, "ingested_at": ing, "stale": stale}


# ------------------------------------------------------------------ policy-maker listener (NLP)

LISTENER_TTL = 300            # feeds re-read every 5 min while a KRNS tab polls
LISTENER_KEY = "krns:listener:v7"   # v7: Bank of England and Bank of Japan
DOC_TTL = 30 * 86400          # a speech or statement does not change
LISTEN_DAYS = 60
TEXT_PER_FEED = 6             # newest items per feed whose full text is read
TEXT_MAX = 80_000
TEXT_HOSTS = ("www.federalreserve.gov", "www.ecb.europa.eu", "www.bankofengland.co.uk", "www.boj.or.jp")

FEEDS = [
    {"id": "fed_speech", "bank": "FED", "url": "https://www.federalreserve.gov/feeds/speeches.xml", "source": "Federal Reserve"},
    {"id": "fed_policy", "bank": "FED", "url": "https://www.federalreserve.gov/feeds/press_monetary.xml", "source": "Federal Reserve"},
    {"id": "ecb", "bank": "ECB", "url": "https://www.ecb.europa.eu/rss/press.html", "source": "ECB"},
    {"id": "boe_news", "bank": "BOE", "url": boe.NEWS_RSS, "source": boe.SOURCE},
    {"id": "boe_speech", "bank": "BOE", "url": boe.SPEECH_RSS, "source": boe.SOURCE},
    {"id": "boj", "bank": "BOJ", "url": boj.RSS, "source": boj.SOURCE},
]
# New banks are appended: the order is the order of the bank chips and of the policy tiles.
BANKS = {"FED": ["Fed (FOMC)", "Fed (FOMC)"], "ECB": ["BCE", "ECB"], "BCB": ["BCB (Copom)", "BCB (Copom)"],
         "BOE": ["BoE (MPC)", "BoE (MPC)"], "BOJ": ["BoJ", "BoJ"]}
# Weight of each kind of document in the impact and in the bank's tone.
KIND_WEIGHT = {"statement": 1.0, "minutes": 0.8, "conference": 0.9, "projections": 0.6, "testimony": 0.7, "speech": 0.6,
               "interview": 0.5, "blog": 0.4, "press": 0.3, "other": 0.2}
KIND_LABEL = {"statement": ["Comunicado", "Statement"], "minutes": ["Ata", "Minutes"], "conference": ["Coletiva", "Press conference"],
              "projections": ["Projeções", "Projections"], "testimony": ["Depoimento", "Testimony"], "speech": ["Discurso", "Speech"],
              "interview": ["Entrevista", "Interview"], "blog": ["Blog", "Blog"], "press": ["Nota", "Press release"], "other": ["Outro", "Other"]}
# Assets and their move under a hawkish reading (a dovish one flips them).
IMPACT = {
    "FED": [("UST 2A", "up"), ("DXY", "up"), ("S&P 500", "down"), ("Ouro", "down"), ("USDBRL", "up")],
    "ECB": [("Bund 2A", "up"), ("EURUSD", "up"), ("Euro Stoxx 50", "down")],
    "BCB": [("DI1", "up"), ("BRL", "up"), ("Ibovespa", "down")],
    "BOE": [("Gilt 2A", "up"), ("GBPUSD", "up"), ("FTSE 100", "down")],
    "BOJ": [("JGB 2A", "up"), ("USDJPY", "down"), ("Nikkei 225", "down")],
}

# (pattern, weight). Matched on lower-cased text; a negation right before a cue flips it.
_R = lambda *ps: [(re.compile(p), w) for p, w in ps]
HAWK = _R(
    (r"inflation (?:remains|is still|has remained|stays|remained|is|was) (?:(?!not\b|no\b|less\b|never\b|no longer\b)\w+ )?(?:elevated|high|too high|persistent|sticky|above (?:our|the|its) (?:\d+ percent )?(?:target|goal|objective))", 2.0),
    (r"(?:upside|upward) risks? (?:to|for) (?:the )?(?:inflation|price)", 2.0),
    (r"(?:further|additional) (?:policy )?(?:tightening|firming|rate (?:increases|hikes))", 2.5),
    (r"(?:raise|raising|increase|increasing|hike|hiking|lift|lifting) (?:the )?(?:target range|policy rates?|(?:three )?key (?:ecb )?interest rates|deposit facility rate|interest rates|federal funds rate|rates)", 2.0),
    (r"(?<!unemployment )(?<!participation )\brate (?:increases|increase|hikes?)\b", 1.5),
    (r"higher for longer", 2.0),
    (r"(?:remain|keep|keeping|maintain|maintaining|stay|staying) (?:monetary )?(?:policy |rates )?(?:sufficiently |appropriately )?restrictive", 2.0),
    (r"restrictive (?:stance|policy|for (?:some|an extended|a prolonged) (?:time|period))", 1.5),
    (r"premature to (?:cut|ease|lower|reduce)", 2.0),
    (r"(?:tight|strong|robust) labou?r market", 1.0),
    (r"wage (?:pressures?|growth) (?:remains?|is|are|stays?) (?:(?!not\b|no\b|less\b)\w+ )?(?:strong|elevated|high|robust)", 1.0),
    (r"inflation expectations? .{0,40}(?:rising|rise|risen|unanchor|de-anchor|drift(?:ing)? up)", 1.5),
    (r"(?:pause|hold|holding|keep|keeping) (?:rates? |the (?:policy )?rate )?(?:steady|unchanged|on hold)", 0.5),
    (r"quantitative tightening|balance[- ]sheet (?:reduction|runoff)", 0.5),
    (r"(?:vigilant|resolute|forceful) (?:to|in|about)", 0.7),
    (r"tariffs? .{0,40}(?:raise|push up|add to|boost) (?:inflation|prices)", 1.0),
    # Portuguese (Copom)
    (r"\beleva(?:r|ção|cao|ndo)? (?:a |da )?(?:taxa )?(?:selic|básica de juros|basica de juros)", 2.5),
    (r"(?:alta|aumento|elevação|elevacao) (?:da |de )?(?:taxa )?(?:selic|juros)", 2.0),
    (r"aperto (?:monetário|monetario|adicional)", 2.0),
    (r"(?:política|politica) monetária (?:\w+ )?contracionista|(?:bastante|significativamente|prolongadamente) contracionista", 1.5),
    (r"(?:riscos?|assimetria) (?:altista|de alta)", 1.5),
    (r"desancoragem|expectativas? .{0,40}(?:desancorad|acima da meta)", 1.5),
    (r"inflação .{0,30}(?:acima da meta|elevada|resiliente|persistente)|inflacao .{0,30}(?:acima da meta|elevada|resiliente)", 1.5),
    (r"mercado de trabalho (?:\w+ )?(?:aquecido|dinâmico|dinamico|apertado|resiliente)", 1.0),
    (r"não hesitará|nao hesitara", 2.0),
    (r"período (?:bastante )?prolongado|periodo (?:bastante )?prolongado", 1.0),
    (r"(?:vigilância|vigilancia|cautela|serenidade)", 0.5),
)
DOVE = _R(
    (r"(?:lower|lowering|cut|cutting|reduce|reducing|trim|trimming) (?:the )?(?:target range|policy rates?|(?:three )?key (?:ecb )?interest rates|deposit facility rate|interest rates|federal funds rate|rates)", 2.0),
    (r"rate cuts?|cuts? in (?:interest |policy )?rates", 1.5),
    (r"(?:further|additional) (?:policy )?(?:easing|accommodation|rate cuts)", 2.5),
    (r"less restrictive|(?:toward|towards|to) (?:a |the )?(?:more )?neutral (?:stance|level|rate|setting)", 1.5),
    (r"downside risks? (?:to|for) (?:employment|the labou?r market|growth|the outlook|economic activity|the economy)", 2.0),
    (r"labou?r market (?:has )?(?:softened|softening|cooled|cooling|weakened|weakening|loosened|loosening)", 1.5),
    (r"(?:slowing|slower|weaker|softer|subdued|sluggish) (?:economic )?(?:growth|demand|activity)", 1.0),
    (r"inflation (?:has )?(?:eased|declined|moderated|come down|fallen|is falling|continues? to (?:ease|decline|moderate)|is moving down)", 1.5),
    (r"disinflation(?:ary)?", 1.0),
    (r"accommodat(?:ive|ion)", 0.5),
    (r"(?:rising|higher|increasing) unemployment|unemployment (?:rate )?(?:has )?(?:risen|rose|edged up|moved up|increased)", 1.5),
    (r"recession", 0.5),
    (r"(?:end|ending|conclude|concluding|stop|stopping|slow|slowing) (?:the )?(?:balance[- ]sheet )?(?:runoff|reduction|quantitative tightening)", 0.7),
    # Portuguese (Copom)
    (r"(?:redução|reducao|corte|cortes|reduzir|\breduz|flexibiliza(?:ção|cao|r)) (?:da |de |na |dos |a )?(?:taxa )?(?:selic|básica de juros|basica de juros|juros)", 2.5),
    (r"ciclo de (?:cortes|redução|reducao|flexibilização|flexibilizacao|afrouxamento)|afrouxamento", 2.0),
    (r"desacelera(?:ção|cao) (?:da atividade|econômica|economica|do crescimento|da economia)", 1.0),
    (r"(?:riscos?|assimetria) (?:baixista|de baixa)", 1.5),
    (r"inflação .{0,30}(?:em queda|cedendo|recuando|desacelerando|convergindo|arrefec)|inflacao .{0,30}(?:em queda|cedendo|recuando|convergindo)", 1.5),
    (r"modera(?:ção|cao) (?:da atividade|do crescimento|da economia)", 1.0),
    (r"mercado de trabalho .{0,20}(?:desacelera|arrefec|perde)", 1.0),
    (r"espaço para (?:redução|reducao|reduções|cortes)|espaco para (?:reducao|cortes)", 2.0),
)
# Bank of England and Bank of Japan wording (2026-11-17), appended so the cues above keep their meaning: Bank Rate and
# "the policy interest rate" as the rate moved, the MPC's vote language, the BoE's "withdrawal of monetary policy
# restraint" and gilt sales (QT), the BoJ's "adjust the degree of monetary accommodation" (its phrase for a hike),
# "continue with monetary easing", the exit from yield curve control / negative rates, and the JGB purchase reduction.
HAWK += _R(
    (r"(?:raise|raising|increase|increasing|hike|hiking|lift|lifting) (?:the )?(?:bank rate|policy interest rates?)", 2.0),
    (r"(?:increase|increases|rise|hike|raise) in (?:the )?(?:bank rate|policy (?:interest )?rate)", 1.5),
    (r"bank rate (?:should be |would be |to be |be )?(?:increased|raised)\b", 2.0),
    (r"(?:adjust|adjusting) the degree of (?:monetary )?accommodation", 2.0),
    (r"(?:end|ending|ended|exit|exiting|discontinue|discontinuing|terminate|terminating) (?:from )?(?:the )?"
     r"(?:yield curve control|negative interest rate polic(?:y|ies))", 2.0),
    (r"reduc\w* (?:in |of )?(?:the |its )?(?:monthly )?(?:outright )?purchase amounts? of (?:jgbs|japanese government bonds)"
     r"|reduc\w* (?:the |its )?(?:jgb|japanese government bond) purchases", 1.0),
    (r"\bgilt sales\b|reduc\w* (?:in |of )?the stock of (?:uk government bonds|gilts)", 0.5),
)
DOVE += _R(
    (r"(?:lower|lowering|cut|cutting|reduce|reducing|trim|trimming) (?:the )?(?:bank rate|policy interest rates?)", 2.0),
    (r"(?:reduction|reductions|cut|cuts) in (?:the )?(?:bank rate|policy (?:interest )?rate)", 1.5),
    (r"bank rate (?:should be |would be |to be |be )?(?:reduced|cut|lowered)\b", 2.0),
    (r"withdrawal of (?:monetary )?policy restraint", 1.5),
    (r"bank rate .{0,40}downward path|downward path (?:for|in) bank rate", 1.5),
    (r"(?:continue|continuing|maintain|maintaining) (?:with )?(?:[\w()-]+ ){0,4}monetary easing", 1.5),  # "continue with Quantitative and Qualitative Monetary Easing"
    (r"(?:slow|slower|slowing|reduce|reducing) (?:the )?pace of (?:gilt sales|(?:the )?(?:stock )?reduction|quantitative tightening)", 0.7),
)
# Cues whose sign depends on where the bank's rate stands. The BoJ's policy rate sits below its own estimates of the
# neutral rate, so bringing it "toward / closer to the neutral rate" means raising it: for BOJ the shared dovish
# neutral-rate cue counts hawkish, and the BoJ's "neutral interest rate" wording is a hawkish cue of its own.
NEUTRAL_BELOW = {"BOJ"}
BANK_HAWK = {"BOJ": _R((r"(?:closer to|toward|towards) (?:the |a )?neutral interest rate", 1.5))}

NEGATION = re.compile(r"(?:\bnot\b(?!\s+hesitat)|\bno longer\b|\bnor\b|\bnever\b|\bwithout\b|\bunlikely to\b|\bnão\b(?!\s+hesitar)|\bnao\b(?!\s+hesitar)|\bnem\b|\bsem\b)[^.;:,]{0,30}$")
TOPICS = {
    "inflation": (["Inflação", "Inflation"], re.compile(r"inflat|price stability|preços|precos|inflaç|inflac")),
    "labor": (["Emprego", "Labour"], re.compile(r"labou?r market|employment|unemployment|payroll|wages?|emprego|desemprego|mercado de trabalho|salári|salari")),
    "growth": (["Atividade", "Growth"], re.compile(r"economic activity|\bgdp\b|growth|demand|atividade|crescimento|\bpib\b|demanda")),
    "financial": (["Estab. financeira", "Fin. stability"], re.compile(r"financial stability|banking|liquidity|estabilidade financeira|liquidez|crédito|credito")),
    "trade": (["Comércio / tarifas", "Trade / tariffs"], re.compile(r"tariff|trade polic|trade tension|supply chain|tarifa|comércio exterior|comercio exterior|cadeias? de suprimento")),
    "fx": (["Câmbio", "FX"], re.compile(r"exchange rate|dollar|\beuro\b|\byen\b|sterling|câmbio|cambio|\bdólar\b|\bdolar\b")),
    "balance": (["Balanço", "Balance sheet"], re.compile(r"balance sheet|asset purchases|quantitative|reinvest|\bjgb purchases|gilt sales|balanço|balanco")),
}
STANCE_T = 0.25  # |net| at or above which a reading is hawkish/dovish
PAST = re.compile(r"\b(?:was|were|had been|had|used to|historically|in the past|back then|at the time|em \d{4}|na época|naquela época)\b")
PAST_WEIGHT = 0.4


def sentences(text: str) -> list[str]:
    s = re.sub(r"\s+", " ", text or "").strip()
    return [x.strip() for x in re.split(r"(?<=[.!?;])\s+(?=[A-ZÀ-Ý0-9\"“(])", s) if len(x.strip()) > 2]


def _hits(sentence: str, rules) -> list[tuple[float, bool, str]]:
    """(weight, negated, cue) per match of the rules in one lower-cased sentence."""
    out = []
    for rx, w in rules:
        for m in rx.finditer(sentence):
            out.append((w, bool(NEGATION.search(sentence[max(0, m.start() - 40):m.start()])), m.group(0)))
    return out


def score_text(text: str, decision: int = 0, past_damp: bool = True, bank: str | None = None) -> dict:
    """Lexicon reading of a central-bank text: {net −1…+1 (+ = hawkish), stance, hawk, dove, confidence, hits, topics,
    evidence: [{text, dir, weight, cues}]}. A cue right after a negation counts for the other side. decision +1/−1 is
    the rate move itself (a Copom hike or cut): it weighs half of the text's cues (at least 3), so a cut read with
    hawkish guidance comes out near neutral rather than hawkish. Sentences telling history (past tense) count 40%
    unless past_damp is off (minutes are written in the past tense). bank (FED, ECB, BCB, BOE, BOJ) adds that bank's
    own cues (BANK_HAWK) and, for a bank whose rate sits below neutral (NEUTRAL_BELOW), reads "toward neutral" as
    hawkish; without it the shared lexicon alone is used."""
    hawk, dove, hits = 0.0, 0.0, 0
    ev = []
    low_all = (text or "").lower()
    hawk_rules = HAWK + BANK_HAWK.get(bank or "", [])
    below = bank in NEUTRAL_BELOW
    for s in sentences(text):
        low = s.lower()
        h = d = 0.0
        cues = []
        for w, neg, cue in _hits(low, hawk_rules):
            if neg:
                d += w
            else:
                h += w
            cues.append(cue)
        for w, neg, cue in _hits(low, DOVE):
            if neg != (below and "neutral" in cue):  # negated, or a "toward neutral" cue of a bank below neutral
                h += w
            else:
                d += w
            cues.append(cue)
        if (h or d) and past_damp and PAST.search(low):  # history being told ("inflation was too low…") says little about intent
            h, d = h * PAST_WEIGHT, d * PAST_WEIGHT
        if h or d:
            hits += len(cues)
            hawk += h
            dove += d
            ev.append({"text": s[:280] + ("…" if len(s) > 280 else ""), "dir": "hawk" if h > d else "dove" if d > h else "mixed",
                       "weight": round(abs(h - d) + 0.25 * min(h, d), 2), "cues": sorted(set(cues))[:4]})
    if decision:
        w = max(3.0, 0.5 * (hawk + dove))
        hawk, dove = (hawk + w, dove) if decision > 0 else (hawk, dove + w)
    tot = hawk + dove
    net = (hawk - dove) / tot if tot else 0.0
    conf = min(1.0, tot / 8.0)
    stance = None if not tot else "hawkish" if net >= STANCE_T else "dovish" if net <= -STANCE_T else "neutral"
    ev.sort(key=lambda e: -e["weight"])
    topics = sorted(((k, len(rx.findall(low_all))) for k, (_, rx) in TOPICS.items()), key=lambda kv: -kv[1])
    return {"net": round(net, 3), "stance": stance, "hawk": round(hawk, 2), "dove": round(dove, 2), "confidence": round(conf, 2),
            "hits": hits, "topics": [k for k, n in topics if n][:4], "evidence": ev[:3]}


def impact(bank: str, net: float, confidence: float, kind: str, age_days: float) -> dict:
    """Likely market move from a reading: level by |net| × confidence × kind weight × recency (half-life ~5 days)."""
    stance = "hawkish" if net >= STANCE_T else "dovish" if net <= -STANCE_T else "neutral"
    strength = abs(net) * confidence * KIND_WEIGHT.get(kind, 0.2) * math.exp(-max(0.0, age_days) / 7.2)
    level = "high" if strength >= 0.35 else "medium" if strength >= 0.15 else "low"
    if stance == "neutral":
        return {"level": "low", "strength": round(strength, 3), "assets": []}
    flip = {"up": "down", "down": "up"}
    assets = [{"asset": a, "dir": d if stance == "hawkish" else flip[d]} for a, d in IMPACT.get(bank, [])]
    return {"level": level, "strength": round(strength, 3), "assets": assets}


def parse_rss(xml: str) -> list[dict]:
    """RSS 2.0 items → [{title, link, published_at, description, category}] (no age cut-off)."""
    out = []
    for it in re.split(r"<item[\s>]", xml or "")[1:]:
        title = newsfeed.plain_text(newsfeed.xml_tag(it, "title"))
        link = newsfeed.plain_text(newsfeed.xml_tag(it, "link")) or newsfeed.plain_text(newsfeed.xml_tag(it, "guid"))
        if not title or not re.match(r"https?://", link):
            continue
        link = re.sub(r"^(https?://[^/]+)//+", r"\1/", link)
        out.append({"title": title, "link": link, "published_at": newsfeed.rss_date(newsfeed.plain_text(newsfeed.xml_tag(it, "pubDate"))),
                    "description": newsfeed.plain_text(newsfeed.xml_tag(it, "description")),
                    "category": newsfeed.plain_text(newsfeed.xml_tag(it, "category")) or None})
    return out


def classify(feed_id: str, title: str, link: str) -> tuple[str, str | None]:
    """(kind, speaker) of one feed item. kind None: an item the listener does not read (the BoE and BoJ feeds carry
    everything those banks publish; sources/boe.py and sources/boj.py keep the policy items)."""
    t = title.lower()
    if feed_id == "fed_policy":
        if "fomc statement" in t:
            return "statement", "FOMC"
        if "minutes of the federal open market committee" in t:
            return "minutes", "FOMC"
        if "projections" in t:
            return "projections", "FOMC"
        return ("other" if "discount rate" in t else "press"), "Federal Reserve"
    if feed_id == "fed_speech":
        speaker = title.split(",", 1)[0].strip() if "," in title else None
        return ("testimony" if "/testimony/" in link else "speech"), speaker
    if feed_id.startswith("boe_"):
        return boe.classify(feed_id, title, link)
    if feed_id == "boj":
        return boj.classify(title, link)
    # ECB
    speaker = None
    m = re.match(r"\s*([A-ZÀ-Ý][\w.'\- ]{2,40}?):\s", title)
    if m and len(m.group(1).split()) <= 4:
        speaker = m.group(1).strip()
    if "monetary policy decisions" in t or re.search(r"/press/pr/date/\d{4}/html/ecb\.mp\d", link):
        return "statement", "ECB"
    if "/press/accounts/" in link or "account of the monetary policy meeting" in t:
        return "minutes", "ECB"
    if "/press/press_conference/" in link:
        return "conference", "ECB"
    if "/press/inter/" in link:
        return "interview", speaker
    if "/press/blog/" in link:
        return "blog", speaker
    if "/press/key/" in link or speaker:
        return "speech", speaker
    return "press", "ECB"


def article_text(html: str, host: str, section: str | None = None) -> str:
    """The article's own text (Fed: div#article; BoE: div#content, section "summary" / "minutes" of an MPS page;
    BoJ: main#contents; ECB: <main>), paragraphs joined; navigation and scripts dropped."""
    h = re.sub(r"<!--[\s\S]*?-->", " ", html or "")
    if host.endswith("federalreserve.gov"):
        i = h.find('id="article"')
        if i >= 0:
            i = h.find(">", i) + 1
            j = h.find('id="lastUpdate"', i)
            h = h[i:h.rfind("<", i, j) if j > 0 else None]
    elif host.endswith("bankofengland.co.uk"):
        h = boe.article_html(h, section)
    elif host.endswith("boj.or.jp"):
        h = boj.article_html(h)
    else:
        m = re.search(r"<main[\s>][\s\S]*?</main>", h, re.I)
        if m:
            h = m.group(0)
    lines = [b["text"] for b in cbank.text_blocks(h)]
    text = "\n".join(x for x in lines if not re.fullmatch(r"(?:-->|Share|Compartilhe|<div|\W+)", x))
    return text[:TEXT_MAX]


BOJ_SHORT = 1500   # a BoJ page with less text than this is an abstract: its full-text PDF is read instead


def _boj_text(url: str, raw: bytes, source: str) -> str:
    """A BoJ document: a PDF (statements since April 2026, Summary of Opinions, minutes) read with pdftext, or a page
    (older statements; a speech page, whose full text is the PDF it links)."""
    if raw[:5] == b"%PDF-":
        return boj.pdf_text(raw)[:TEXT_MAX]
    page = raw.decode("utf-8", "replace")
    text = article_text(page, "www.boj.or.jp")
    pdf = boj.full_text_pdf(page, url) if len(text) < BOJ_SHORT else None
    if pdf:
        return boj.pdf_text(get_bytes(pdf, source, timeout=60))[:TEXT_MAX] or text
    return text


def doc_section(url: str) -> str | None:
    """Which part of a BoE Monetary Policy Summary and Minutes page an URL means: "minutes" (#minutes), "summary"."""
    if boe.MPS_PATH not in url:
        return None
    return "minutes" if url.endswith("#minutes") else "summary"


def doc_text(url: str, source: str) -> str | None:
    """Full text of one Fed/ECB/BoE/BoJ document, cached 30 days (only those hosts are fetched). A BoE MPS URL ending
    in #minutes reads the Minutes, without it the Summary."""
    host = urllib.parse.urlsplit(url).hostname or ""
    if host not in TEXT_HOSTS:
        return None
    key = "krns:doc:v2:" + hashlib.sha1(url.encode()).hexdigest()

    def fetch():
        if host.endswith("boj.or.jp"):
            return {"text": _boj_text(url, get_bytes(url, source, timeout=60), source)}
        if host.endswith("bankofengland.co.uk"):
            page = get_bytes(url.split("#", 1)[0], source, timeout=40).decode("utf-8", "replace")
            return {"text": article_text(page, host, doc_section(url))}
        page = get_bytes(url, source, timeout=40).decode("utf-8", "replace")
        # A Fed minutes press release only links the minutes: read the minutes page itself.
        m = re.search(r'href="(/monetarypolicy/fomcminutes\d{8}\.htm)"', page) if "/pressreleases/" in url else None
        if m and "minutes of the federal open market committee" in page.lower():
            page = get_bytes(f"https://{host}{m.group(1)}", source, timeout=40).decode("utf-8", "replace")
        return {"text": article_text(page, host)}
    data, _, _ = cached(key, DOC_TTL, fetch)
    return data.get("text") or None


def _age_days(iso: str | None, now: datetime) -> float:
    try:
        return (now - datetime.fromisoformat((iso or "").replace("Z", "+00:00"))).total_seconds() / 86400
    except ValueError:
        return 99.0


def _feed_items(feed: dict, errors: list) -> list[dict]:
    try:
        xml = newsfeed.get_text(feed["url"], feed["source"])
    except SourceError as e:
        errors.append(str(e))
        return []
    items = []
    for r in parse_rss(xml):
        link = boj.https(r["link"]) if feed["bank"] == "BOJ" else r["link"]
        kind, speaker = classify(feed["id"], r["title"], link)
        if kind is None:  # BoE / BoJ: not a policy item
            continue
        items.append({"key": hashlib.sha1(link.encode()).hexdigest()[:16], "bank": feed["bank"], "feed": feed["id"],
                      "source": feed["source"], "kind": kind, "speaker": speaker, "title": r["title"], "url": link,
                      "published_at": r["published_at"], "description": r["description"] or None})
        if feed["bank"] == "BOE" and boe.MPS_PATH in link:  # the Minutes come out with the Summary, on the same page
            mins = link + "#minutes"
            items.append({**items[-1], "key": hashlib.sha1(mins.encode()).hexdigest()[:16], "kind": "minutes", "url": mins,
                          "title": f"Minutes · {r['title']}"})
    return items


def copom_text(kind: str, n: int) -> str:
    """Text of one Copom statement ("comunicado") or minutes ("ata")."""
    return "\n".join(b["text"] for b in cbank.h_copom_doc({}, kind, n).get("blocks") or [])


def copom_key(key: str) -> tuple[str, int]:
    """("comunicado" | "ata", meeting number) of a listener key copom-<n> / copom-ata-<n>."""
    return ("ata" if key.startswith("copom-ata-") else "comunicado"), int(key.rsplit("-", 1)[1])


def _copom_items(errors: list) -> list[dict]:
    try:
        statements, _, _ = cached("krns:copom:list:v1", 1800, lambda: bcb_site.statements(4))
    except (SourceError, ValueError) as e:
        errors.append(str(e))
        return []
    try:  # the minutes list is a second request: without it the statements are still read
        minutes, _, _ = cached("krns:copom:minutes:v1", 1800, lambda: cbank._minutes(4))
    except (SourceError, ValueError) as e:
        errors.append(str(e))
        minutes = []
    recent = cbank.copom_recent(statements, minutes)
    out = []
    for r in recent[:3]:
        n = r.get("meeting")
        if n is None:
            continue
        if r.get("has_minutes") and r.get("minutes_published"):  # the Committee's own reasoning, a week after the decision
            try:
                ata = copom_text("ata", n)
            except (SourceError, LookupError, ValueError) as e:
                errors.append(str(e))
                ata = ""
            if ata:
                out.append({"key": f"copom-ata-{n}", "bank": "BCB", "feed": "copom", "source": "BCB", "kind": "minutes", "speaker": "Copom",
                            "title": f"Ata da {n}ª reunião do Copom", "url": bcb_site.URL, "description": None,
                            "published_at": f"{r['minutes_published']}T11:00:00Z", "_text": ata, "_decision": 0})
        try:
            text = copom_text("comunicado", n)
        except (SourceError, LookupError, ValueError) as e:
            errors.append(str(e))
            text = ""
        chg = r.get("chg_bp")
        out.append({"key": f"copom-{n}", "bank": "BCB", "feed": "copom", "source": "BCB", "kind": "statement", "speaker": "Copom",
                    "title": r.get("title") or f"Copom {n}", "url": bcb_site.URL, "description": None,
                    "published_at": f"{r['date']}T21:30:00Z" if r.get("date") else None, "_text": text,
                    "_decision": 1 if chg and chg > 0 else -1 if chg and chg < 0 else 0,
                    "decision": {"selic": r.get("selic"), "chg_bp": chg}})
    return out


def _read(item: dict) -> dict:
    """Score one item (its full text when we have it, else title + description). Runs in a pool thread."""
    try:
        text = item.pop("_text", None)
        if text is None and item.get("_fetch"):
            try:
                text = doc_text(item["url"], item["source"])
            except SourceError:
                text = None
        basis = "text" if text else "summary"
        body = text or f"{item['title']}. {item.get('description') or ''}"
        decision = item.pop("_decision", 0)
        item.pop("_fetch", None)
        item.update(score_text(body, decision, past_damp=item["kind"] != "minutes", bank=item["bank"]),  # minutes are told in the past tense
                    basis=basis, chars=len(body))
        return item
    finally:
        store.close()


def bank_tone(items: list[dict], bank: str, now: datetime, days: int = 45) -> dict:
    """Weighted tone of a bank's recent readings (kind weight × confidence × recency): {score, stance, n, last}."""
    num = den = 0.0
    n = 0
    last = None
    for it in items:
        if it["bank"] != bank or it.get("stance") is None:
            continue
        age = _age_days(it.get("published_at"), now)
        if age > days:
            continue
        w = KIND_WEIGHT.get(it["kind"], 0.2) * max(0.1, it["confidence"]) * math.exp(-age / 14)
        num += w * it["net"]
        den += w
        n += 1
        last = last or it.get("published_at")
    if not den:
        return {"score": None, "stance": None, "n": 0, "last": None}
    s = num / den
    return {"score": round(s, 3), "stance": "hawkish" if s >= STANCE_T else "dovish" if s <= -STANCE_T else "neutral", "n": n, "last": last}


def build_listener() -> dict:
    errors: list[str] = []
    now = datetime.now(timezone.utc)
    items: list[dict] = []
    for f in FEEDS:
        got = [x for x in _feed_items(f, errors) if _age_days(x["published_at"], now) <= LISTEN_DAYS]
        got.sort(key=lambda x: x["published_at"] or "", reverse=True)
        n = 0
        for x in got:  # policy documents always; the newest speeches and notes up to TEXT_PER_FEED
            key_doc = x["kind"] in ("statement", "minutes", "conference", "projections", "testimony")
            x["_fetch"] = key_doc or (x["kind"] != "other" and n < TEXT_PER_FEED)
            if "to be released" in x["title"].lower():  # BoE: an announced speech whose text is not out yet
                x["_fetch"] = False
            n += 0 if key_doc else 1
        items += got
    items += _copom_items(errors)
    with ThreadPoolExecutor(max_workers=4) as pool:
        items = list(pool.map(_read, items))
    for it in items:
        age = _age_days(it.get("published_at"), now)
        it["impact"] = impact(it["bank"], it["net"], it["confidence"], it["kind"], age)
        it["weight"] = KIND_WEIGHT.get(it["kind"], 0.2)
    items.sort(key=lambda x: x.get("published_at") or "", reverse=True)
    if not items and errors:  # every source failed: keep serving the last good reading (marked stale)
        raise SourceError("KRNS listener", "; ".join(errors))
    try:  # every reading goes to the archive behind the tone history (krnsx.py); never a reason to fail the listener
        from . import krnsx
        krnsx.archive(items, "listener")
    except Exception:  # noqa: BLE001
        pass
    return {"items": items, "banks": {b: bank_tone(items, b, now) for b in BANKS}, "errors": errors}


def h_listener(q):
    """Policy-maker listener: latest Fed, ECB, Copom, Bank of England and Bank of Japan statements, minutes and speeches
    read by a hawkish/dovish lexicon.

    Each item: bank, kind, speaker, title, url, published_at, net (−1 dovish … +1 hawkish), stance, confidence,
    topics, evidence (the sentences the score came from), basis (full text or summary) and impact (level and assets).
    banks: the weighted 45-day tone per bank. Feeds are re-read every 5 minutes; texts are cached 30 days."""
    data, ing, stale = cached(LISTENER_KEY, LISTENER_TTL, build_listener)
    return {**data, "bank_names": BANKS, "kinds": KIND_LABEL, "topic_names": {k: v[0] for k, v in TOPICS.items()},
            "method": ["Léxico hawkish/dovish (inglês e português) com negação, por sentença; peso por tipo de documento e recência. "
                       "Heurística, não previsão: confira o texto original.",
                       "Hawkish/dovish lexicon (English and Portuguese) with negation, per sentence; weight by document type and recency. "
                       "A heuristic, not a forecast: check the original text."],
            "sources": [f["url"] for f in FEEDS] + [bcb_site.URL], "fetched_at": ing, "stale": stale,
            "notes": [["BoJ: comunicados desde abril de 2026, Summary of Opinions, atas e discursos só existem em PDF; o texto é "
                       "extraído do PDF e pode ter palavras partidas.",
                       "BoJ: statements since April 2026, the Summary of Opinions, minutes and speeches exist only as PDF; the "
                       "text is extracted from the PDF and may have split words."]]}


AI_SCHEMA = {"type": "object", "additionalProperties": False,
             "required": ["stance", "score", "intent", "summary", "impacts"],
             "properties": {"stance": {"type": "string", "enum": ["hawkish", "dovish", "neutral"]},
                            "score": {"type": "integer"}, "intent": {"type": "string"}, "summary": {"type": "string"},
                            "impacts": {"type": "array", "items": {"type": "object", "additionalProperties": False,
                                                                   "required": ["asset", "direction", "why"],
                                                                   "properties": {"asset": {"type": "string"},
                                                                                  "direction": {"type": "string", "enum": ["up", "down", "mixed"]},
                                                                                  "why": {"type": "string"}}}}}}
AI_MODEL, AI_EFFORT = "claude-haiku-5-5", "medium"
AI_SYSTEM = """You read central-bank communication for a market terminal. Given one statement, speech or minutes, return:
stance (hawkish | dovish | neutral for the policy rate path), score (integer −5 very dovish … +5 very hawkish),
intent (one sentence: what the speaker wants markets to understand), summary (2–3 sentences),
impacts (up to 5 assets most likely to move on this text, direction up/down/mixed, one short reason each).
Write intent, summary and reasons in {lang}. Base everything on the text only; say so when the text is not about policy."""


def h_listener_ai(body):
    """AI reading of one listener item (Claude Haiku, the user's key and daily budget): stance, score −5…+5, intent,
    summary and impacts. Body: {key, lang}. Cached per item and language."""
    key = str(body.get("key") or "")[:40]
    lang = "en" if body.get("lang") == "en" else "pt"
    data, _, _ = cached(LISTENER_KEY, LISTENER_TTL, build_listener)
    item = next((x for x in data["items"] if x["key"] == key), None)
    if not item:
        raise LookupError("item não encontrado no listener (atualize a lista) / item not found in the listener (refresh the list)")
    ck = f"krns:ai:v1:{key}:{lang}"
    hit = store.kv_get(ck)
    if hit:
        return {**json.loads(hit), "cached": True}
    try:
        ai._key()
        ai.require_consent()  # AF-5.0: no consent yet = disabled, like no key
    except ValueError as e:
        return {"disabled": str(e)}
    text = None
    if item["bank"] == "BCB":
        try:
            text = copom_text(*copom_key(key))
        except (SourceError, LookupError, ValueError, IndexError):
            text = None
    else:
        try:
            text = doc_text(item["url"], item["source"])
        except SourceError:
            text = None
    body_text = (text or f"{item['title']}\n{item.get('description') or ''}")[:60_000]
    req = {**ai.base_body(AI_MODEL, AI_EFFORT, 8_000),
           "system": [{"type": "text", "text": AI_SYSTEM.replace("{lang}", "Brazilian Portuguese" if lang == "pt" else "English")}],
           "messages": [{"role": "user", "content": f"<source bank=\"{item['bank']}\" kind=\"{item['kind']}\" date=\"{item.get('published_at') or ''}\" "
                                                    f"title=\"{item['title']}\">\n{body_text}\n</source>"}]}
    req["output_config"] = {**req["output_config"], "format": {"type": "json_schema", "schema": AI_SCHEMA}}
    msg = ai.call("krns_listener", req, ref=key)
    if msg.get("stop_reason") == "refusal":
        raise ValueError("a IA recusou este texto / the AI refused this text")
    try:
        r = json.loads(ai.text_of(msg))
    except ValueError:
        raise ValueError("a IA devolveu uma leitura inválida / the AI returned an invalid reading") from None
    score = r.get("score")
    out = {"key": key, "stance": r.get("stance"), "score": max(-5, min(5, score)) if isinstance(score, int) else None,
           "intent": str(r.get("intent") or "")[:400], "summary": str(r.get("summary") or "")[:1200],
           "impacts": [{"asset": str(x.get("asset") or "")[:40], "direction": x.get("direction"), "why": str(x.get("why") or "")[:200]}
                       for x in (r.get("impacts") or [])[:5]],
           "basis": "text" if text else "summary", "model": AI_MODEL, "cost": msg.get("_cost"), "at": now_iso(), "note": ai.NOTE_AI}
    if text:  # a reading of the title/summary only (the page failed) is not kept: the next click reads the text
        store.kv_set(ck, json.dumps(out, ensure_ascii=False))
    return {**out, "cached": False}


# ------------------------------------------------------------------ topic news (Bing News RSS, Google News fallback)

NEWS_TTL = 15 * 60
NEWS_MAX_AGE_DAYS = 30
NEWS_TOPICS = {
    "CHINA": {"label": ["China · tráfego", "China traffic"], "q": "China port shipping containers"},
    "CHUS": {"label": ["China ⇄ EUA · tráfego", "China ⇄ US traffic"], "q": "China US trade shipping tariffs"},
    "USMCA": {"label": ["USMCA", "USMCA"], "q": "USMCA"},
    "MFG": {"label": ["Indústria", "Manufacturing"], "q": "manufacturing PMI factory activity"},
    "OIL": {"label": ["Petróleo (WTI)", "Oil (WTI)"], "q": "oil prices WTI crude"},
}
BING_RSS = "https://www.bing.com/news/search"
GNEWS_RSS = "https://news.google.com/rss/search"
IMG_RX = re.compile(r"^https?://www\.bing\.com/th\?id=[A-Za-z0-9._\-]+(?:&pid=News)?$")


def _decode(buf: bytes) -> str:
    try:
        return buf.decode("utf-8")
    except UnicodeDecodeError:
        return buf.decode("cp1252", errors="replace")


def bing_target(link: str) -> str:
    """Bing's apiclick redirect → the publisher's URL (its url= parameter); other links unchanged."""
    p = urllib.parse.urlsplit(link)
    if p.hostname and p.hostname.endswith("bing.com") and p.path.endswith("apiclick.aspx"):
        u = urllib.parse.parse_qs(p.query).get("url", [""])[0]
        if re.match(r"https?://", u):
            return u
    return link


def parse_bing(xml: str) -> list[dict]:
    out = []
    for it in re.split(r"<item[\s>]", xml or "")[1:]:
        title = newsfeed.plain_text(newsfeed.xml_tag(it, "title"))
        link = bing_target(newsfeed.plain_text(newsfeed.xml_tag(it, "link")))
        if not title or not re.match(r"https?://", link):
            continue
        img = newsfeed.plain_text(newsfeed.xml_tag(it, "News:Image"))
        img = img if IMG_RX.fullmatch(img) else None
        out.append({"title": title, "url": link, "source": newsfeed.plain_text(newsfeed.xml_tag(it, "News:Source")) or urllib.parse.urlsplit(link).hostname,
                    "published_at": newsfeed.rss_date(newsfeed.plain_text(newsfeed.xml_tag(it, "pubDate"))),
                    "summary": newsfeed.lead(newsfeed.plain_text(newsfeed.xml_tag(it, "description"))) or None,
                    "image": f"/api/krns/img?u={urllib.parse.quote(img, safe='')}" if img else None})
    return out


def parse_gnews(xml: str) -> list[dict]:
    out = []
    for it in re.split(r"<item[\s>]", xml or "")[1:]:
        title = newsfeed.plain_text(newsfeed.xml_tag(it, "title"))
        link = newsfeed.plain_text(newsfeed.xml_tag(it, "link"))
        src = newsfeed.plain_text(newsfeed.xml_tag(it, "source"))
        if src and title.endswith(f" - {src}"):
            title = title[: -len(src) - 3]
        if not title or not re.match(r"https?://", link):
            continue
        out.append({"title": title, "url": link, "source": src or None, "image": None, "summary": None,
                    "published_at": newsfeed.rss_date(newsfeed.plain_text(newsfeed.xml_tag(it, "pubDate")))})
    return out


def clean_news(rows: list[dict], now: datetime, limit: int = 20) -> list[dict]:
    """Newest first, ≤ 30 days old, one per title; each gets a stable id."""
    seen, out = set(), []
    for r in sorted(rows, key=lambda r: r.get("published_at") or "", reverse=True):
        k = re.sub(r"\W+", " ", r["title"].lower()).strip()
        if k in seen or _age_days(r.get("published_at"), now) > NEWS_MAX_AGE_DAYS:
            continue
        seen.add(k)
        out.append({**r, "id": hashlib.sha1(r["url"].encode()).hexdigest()[:16]})
    return out[:limit]


def fetch_news(query: str) -> dict:
    errors = []
    rows, src = [], None
    try:
        xml = _decode(get_bytes(f"{BING_RSS}?{urllib.parse.urlencode({'q': query, 'format': 'rss', 'setlang': 'en-US', 'cc': 'US'})}", "Bing News", timeout=30))
        rows, src = parse_bing(xml), "Bing News"
    except SourceError as e:
        errors.append(str(e))
    if not rows:
        try:
            xml = _decode(get_bytes(f"{GNEWS_RSS}?{urllib.parse.urlencode({'q': query, 'hl': 'en-US', 'gl': 'US', 'ceid': 'US:en'})}", "Google News", timeout=30))
            rows, src = parse_gnews(xml), "Google News"
        except SourceError as e:
            errors.append(str(e))
    if not rows and errors:
        raise SourceError("News", "; ".join(errors))
    now = datetime.now(timezone.utc)
    items = clean_news(rows, now)
    return {"items": items, "via": src, "count_7d": sum(1 for x in items if _age_days(x.get("published_at"), now) <= 7), "errors": errors}


def h_news(q):
    """Topic news for the dashboard cards: topic CHINA | CHUS | USMCA | MFG | OIL, or q=<free text> (English sources).

    Items: title, url (the publisher's page), source, published_at, summary, image (a /api/krns/img proxy path, Bing
    thumbnails only). count_7d is the topic's badge. Cached 15 minutes."""
    topic = (q.get("topic") or "").upper()
    free = " ".join((q.get("q") or "").split())[:120]
    if topic:
        if topic not in NEWS_TOPICS:
            raise ValueError(f"tópico desconhecido: {topic} ({', '.join(NEWS_TOPICS)}) / unknown topic: {topic} ({', '.join(NEWS_TOPICS)})")
        query, label = NEWS_TOPICS[topic]["q"], NEWS_TOPICS[topic]["label"]
    elif free:
        query, label = free, [free, free]
    else:
        raise ValueError("informe topic ou q / provide topic or q")
    data, ing, stale = cached(f"krns:news:v1:{hashlib.sha1(query.encode()).hexdigest()[:16]}", NEWS_TTL, lambda: fetch_news(query))
    return {**data, "topic": topic or None, "label": label, "q": query, "fetched_at": ing, "stale": stale}


_img_cache: "OrderedDict[str, tuple[bytes, str]]" = OrderedDict()
_img_lock = threading.Lock()
IMG_CACHE_MAX = 80
IMG_MAX_BYTES = 600_000


def image_type(data: bytes) -> str | None:
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def h_img(q):
    """News thumbnail proxy (Bing News thumbnails only, ≤ 600 kB, image types only), so the app's CSP can show it."""
    u = q.get("u") or ""
    if not IMG_RX.fullmatch(u):
        raise ValueError("imagem não permitida / image not allowed")
    url = "https://" + u.split("://", 1)[1] + "&w=480&h=270&c=14"
    with _img_lock:
        hit = _img_cache.get(url)
        if hit:
            _img_cache.move_to_end(url)
    if not hit:
        data = get_bytes(url, "Bing News", timeout=20)
        ct = image_type(data)
        if not ct or len(data) > IMG_MAX_BYTES:
            raise ValueError("resposta não é uma imagem / response is not an image")
        hit = (data, ct)
        with _img_lock:
            _img_cache[url] = hit
            while len(_img_cache) > IMG_CACHE_MAX:
                _img_cache.popitem(last=False)
    return Raw(hit[0], hit[1], {"Cache-Control": "max-age=86400"})


# ------------------------------------------------------------------ trend tiles (FRED public CSV, keyless)

def _series(sid: str) -> tuple[list, str | None, bool, str | None]:
    try:
        rows, ing, stale = macroseries._fred_csv(sid)
        return rows, ing, stale, None
    except SourceError as e:
        return [], None, False, str(e)


def monthly_tile(rows: list, mode: str, months: int = 24) -> dict:
    """Last value and trend of a monthly series. mode 'diff' (change per month, e.g. payrolls), 'yoy' (12-month %
    change) or 'level'. trend compares the last 3 months' mean with the 3 before."""
    rows = [(d, v) for d, v in rows if v is not None]
    if mode == "diff":
        pts = [(rows[i][0], rows[i][1] - rows[i - 1][1]) for i in range(1, len(rows))]
    elif mode == "yoy":
        by = dict(rows)
        pts = []
        for d, v in rows:
            prev = by.get(f"{int(d[:4]) - 1}{d[4:]}")
            if prev:
                pts.append((d, (v / prev - 1) * 100))
    else:
        pts = rows
    pts = pts[-months:]
    if not pts:
        return {"date": None, "value": None, "prev": None, "avg3": None, "trend": None, "spark": []}
    last = pts[-1]
    a3 = _mean([v for _, v in pts[-3:]], 3)
    b3 = _mean([v for _, v in pts[-6:-3]], 3)
    tr = None if a3 is None or b3 is None else "up" if a3 > b3 else "down" if a3 < b3 else "flat"
    return {"date": last[0], "value": round(last[1], 3), "prev": round(pts[-2][1], 3) if len(pts) > 1 else None,
            "avg3": None if a3 is None else round(a3, 3), "trend": tr, "spark": [[d, round(v, 3)] for d, v in pts]}


def daily_change(rows: list, days: int = 30) -> dict:
    """Last value of a daily series and its change over `days` calendar days (same units)."""
    rows = [(d, v) for d, v in rows if v is not None]
    if not rows:
        return {"date": None, "value": None, "chg": None}
    d0, v0 = rows[-1]
    cut = (date.fromisoformat(d0) - timedelta(days=days)).isoformat()
    past = [v for d, v in rows if d <= cut]
    return {"date": d0, "value": v0, "chg": round(v0 - past[-1], 3) if past else None}


def h_trends(q):
    """Trend tiles: US payrolls (monthly change, thousands) + unemployment rate, industrial production and
    manufacturing (YoY %), and the Fed tone (listener, 45 days) with the 2-year Treasury's 1-month change.
    FRED public CSV (no key), cached 6 h; the Fed tone reuses the listener."""
    errs = []
    pay, ing1, st1, e1 = _series("PAYEMS")
    une, ing2, st2, e2 = _series("UNRATE")
    ind, ing3, st3, e3 = _series("INDPRO")
    man, ing4, st4, e4 = _series("IPMAN")
    dgs2, ing5, st5, e5 = _series("DGS2")
    errs += [e for e in (e1, e2, e3, e4, e5) if e]
    fed = {"score": None, "stance": None, "n": 0, "last": None}
    try:
        fed = h_listener({})["banks"]["FED"]
    except (SourceError, ValueError) as e:
        errs.append(str(e))
    return {
        "tiles": [
            {"id": "jobs", "label": ["Emprego EUA", "US jobs"], "series": "FRED:PAYEMS", "unit": "mil/mês",
             "payrolls": monthly_tile(pay, "diff"), "unemployment": monthly_tile(une, "level")},
            {"id": "industry", "label": ["Atividade Industrial", "Industrial activity"], "series": "FRED:INDPRO", "unit": "% a/a",
             "production": monthly_tile(ind, "yoy"), "manufacturing": monthly_tile(man, "yoy")},
            {"id": "fed", "label": ["FED Hawkish", "Fed hawkish"], "series": "FRED:DGS2", "tone": fed, "ust2y": daily_change(dgs2, 30)},
        ],
        "source": "FRED (St. Louis Fed, CSV público) · listener KRNS", "stale": any((st1, st2, st3, st4, st5)),
        "ingested_at": max([x for x in (ing1, ing2, ing3, ing4, ing5) if x] or [None]) if any((ing1, ing2, ing3, ing4, ing5)) else None,
        "errors": errs}


ROUTES_GET = [
    (r"^/api/krns/logistics$", h_logistics),
    (r"^/api/krns/ports$", h_ports),
    (r"^/api/krns/routes$", h_routes),
    (r"^/api/krns/listener$", h_listener),
    (r"^/api/krns/news$", h_news),
    (r"^/api/krns/img$", h_img),
    (r"^/api/krns/trends$", h_trends),
]
ROUTES_POST = [
    (r"^/api/krns/listener/ai$", h_listener_ai),
]
