"""App store signals (ALTD apps): iTunes RSS charts, iTunes lookup counters, Google Play details page. Keyless,
unofficial, low volume (checked live 2026-12-03).

  iOS charts  GET https://itunes.apple.com/{cc}/rss/{topfreeapplications|topgrossingapplications}/limit=100[/genre={id}]/json
              legacy feed: 100 entries (limit=200 still answers 100), position = rank; ~1 request/s.
  iOS lookup  GET https://itunes.apple.com/lookup?id=<<= 200 ids>&country={cc}&entity=software&d=<YYYYMMDD>
              userRatingCount, averageUserRating, version per storefront. The date parameter defeats the 24 h Akamai
              cache; batches above ~210 ids are silently truncated (200 used); Apple documents ~20 calls/min (4 s).
  Play        GET https://play.google.com/store/apps/details?id={package}&hl=en&gl={gl}
              the ds:5 AF_initDataCallback block: realInstalls / minInstalls / ratings (global), score / reviews /
              histogram (per country); 2 s between pages.

Ratings counts are not downloads (they follow each app's in-app prompting) and Play's realInstalls is an undocumented
global counter; ranks are ordinal. Chart ranks of Google Play need the robots-disallowed batchexecute call: not built.
Every request goes through net (pacing per source, breaker, STATS, fixtures guard); altd_capture keeps the history.
"""

import hashlib
import json
import random
import re
from datetime import date, datetime, timezone

from .. import config, fixtures, kvcache, net
from ..net import SourceError

SOURCE = "Apple App Store RSS"  # iOS charts
LOOKUP_SOURCE = "Apple iTunes Lookup"
PLAY_SOURCE = "Google Play"
RSS = "https://itunes.apple.com"
LOOKUP = "https://itunes.apple.com/lookup"
PLAY = "https://play.google.com/store/apps/details"
CHART_TTL = 6 * 3600
LOOKUP_TTL = 6 * 3600
PLAY_TTL = 6 * 3600
MIN_GAP = 1.0
LOOKUP_GAP = 4.0
PLAY_GAP = 2.0
net.MIN_INTERVAL.setdefault(SOURCE, MIN_GAP)
net.MIN_INTERVAL.setdefault(LOOKUP_SOURCE, LOOKUP_GAP)
net.MIN_INTERVAL.setdefault(PLAY_SOURCE, PLAY_GAP)
MAX_IDS = 200
CHARTS = {"topfree": "topfreeapplications", "topgrossing": "topgrossingapplications"}
GENRES = {"6000": "Business", "6002": "Utilities", "6003": "Travel", "6004": "Sports", "6005": "Social Networking",
          "6006": "Reference", "6007": "Productivity", "6008": "Photo & Video", "6009": "News", "6010": "Navigation",
          "6011": "Music", "6012": "Lifestyle", "6013": "Health & Fitness", "6014": "Games", "6015": "Finance",
          "6016": "Entertainment", "6017": "Education", "6018": "Books", "6020": "Medical", "6023": "Food & Drink",
          "6024": "Shopping"}
CANARY_IOS = "331177714"  # Starbucks (US)
CANARY_PLAY = "com.starbucks.mobilecard"

_CC = re.compile(r"^[a-z]{2}$")
_PKG = re.compile(r"^[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z0-9_]+)+$")
_DS5 = re.compile(r"AF_initDataCallback\(\{key: 'ds:5', hash: '[^']*', data:(.*?), sideChannel: \{\}\}\);</script>",
                  re.S)


# ------------------------------------------------------------------ input checks

def norm_cc(cc) -> str:
    s = str(cc or "us").strip().lower()
    if not _CC.match(s):
        raise ValueError(f"loja/país inválido: {cc!r} (ex.: us, br) / invalid storefront: {cc!r} (e.g. us, br)")
    return s


def norm_ids(ids) -> list[str]:
    if isinstance(ids, (str, int)):
        ids = str(ids).split(",")
    out: list[str] = []
    for i in ids or []:
        s = str(i).strip()
        if s.lower().startswith("id"):
            s = s[2:]
        if not s.isdigit() or len(s) > 12:
            raise ValueError(f"id de app iOS inválido: {i!r} / invalid iOS app id: {i!r}")
        if s not in out:
            out.append(s)
    if not out:
        raise ValueError("informe ao menos um id de app iOS / give at least one iOS app id")
    return out


def norm_package(package) -> str:
    s = str(package or "").strip()
    if not _PKG.match(s) or len(s) > 150:
        raise ValueError(f"pacote Android inválido: {package!r} / invalid Android package: {package!r}")
    return s


def norm_genre(genre) -> str | None:
    if genre in (None, "", 0, "0"):
        return None
    s = str(genre).strip()
    if not s.isdigit() or len(s) > 6:
        raise ValueError(f"gênero iOS inválido: {genre!r} (ex.: 6023) / invalid iOS genre: {genre!r} (e.g. 6023)")
    return s


def _int(v) -> int | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return int(v)
    if isinstance(v, str) and v.strip().isdigit():
        return int(v.strip())
    return None


def _float(v) -> float | None:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


# ------------------------------------------------------------------ pure parsers

def parse_chart(payload) -> list[dict]:
    """Legacy RSS JSON -> [{"rank", "id", "bundle_id", "name", "artist", "artist_id", "genre_id", "genre"}] in feed
    order (rank = position, 1-based)."""
    feed = payload.get("feed") if isinstance(payload, dict) else None
    if not isinstance(feed, dict):
        raise SourceError(SOURCE, "resposta sem 'feed' — o formato mudou / answer without 'feed' — format changed")
    entries = feed.get("entry") or []
    if isinstance(entries, dict):  # a one-entry feed is an object
        entries = [entries]
    out = []
    for pos, e in enumerate(entries, 1):
        if not isinstance(e, dict):
            continue
        attrs = (e.get("id") or {}).get("attributes") or {}
        app_id = str(attrs.get("im:id") or "").strip()
        if not app_id.isdigit():
            continue
        artist = e.get("im:artist") or {}
        m = re.search(r"/id(\d+)", str((artist.get("attributes") or {}).get("href") or ""))
        cat = (e.get("category") or {}).get("attributes") or {}
        out.append({"rank": pos, "id": app_id, "bundle_id": attrs.get("im:bundleId"),
                    "name": (e.get("im:name") or {}).get("label"), "artist": artist.get("label"),
                    "artist_id": m.group(1) if m else None, "genre_id": cat.get("im:id"), "genre": cat.get("label")})
    return out


def parse_lookup(payload) -> dict[str, dict]:
    """iTunes lookup JSON -> {track id: {"id", "name", "bundle_id", "ratings", "rating", "version", "version_date",
    "genre_id", "genre", "artist_id", "artist"}} (software results only)."""
    res = payload.get("results") if isinstance(payload, dict) else None
    if not isinstance(res, list):
        raise SourceError(LOOKUP_SOURCE, "resposta sem 'results' — o formato mudou / answer without 'results' — "
                                         "format changed")
    out: dict[str, dict] = {}
    for r in res:
        if not isinstance(r, dict) or r.get("wrapperType", "software") != "software" or not r.get("trackId"):
            continue
        tid = str(r["trackId"])
        out[tid] = {"id": tid, "name": r.get("trackName"), "bundle_id": r.get("bundleId"),
                    "ratings": _int(r.get("userRatingCount")), "rating": _float(r.get("averageUserRating")),
                    "version": r.get("version"), "version_date": (str(r.get("currentVersionReleaseDate") or "")[:10]
                                                                  or None),
                    "genre_id": str(r["primaryGenreId"]) if r.get("primaryGenreId") else None,
                    "genre": r.get("primaryGenreName"),
                    "artist_id": str(r["artistId"]) if r.get("artistId") else None, "artist": r.get("artistName")}
    return out


def _at(d, path):
    try:
        for p in path:
            d = d[p]
        return d
    except (IndexError, KeyError, TypeError):
        return None


def parse_play(html: str) -> dict:
    """Play details page -> {"title", "installs", "min_installs", "real_installs", "score", "ratings", "reviews",
    "histogram", "version", "updated", "developer", "genre"} from the ds:5 block (positions as in google-play-scraper).
    realInstalls and ratings are global counters; score / reviews / histogram depend on gl."""
    m = _DS5.search(html or "")
    if not m:
        raise SourceError(PLAY_SOURCE, "página sem o bloco ds:5 — o formato mudou / page without the ds:5 block — "
                                       "format changed")
    try:
        d = json.loads(m.group(1))
    except ValueError as e:
        raise SourceError(PLAY_SOURCE, "bloco ds:5 ilegível / unreadable ds:5 block") from e
    hist = _at(d, [1, 2, 51, 1])
    histogram = [_int(_at(hist, [i, 1])) for i in range(1, 6)] if isinstance(hist, list) else None
    ts = _at(d, [1, 2, 145, 0, 1, 0])
    try:
        updated = datetime.fromtimestamp(int(ts), timezone.utc).date().isoformat() if ts else None
    except (TypeError, ValueError, OverflowError, OSError):
        updated = None
    version = _at(d, [1, 2, 140, 0, 0, 0])
    out = {"title": _at(d, [1, 2, 0, 0]), "installs": _at(d, [1, 2, 13, 0]), "min_installs": _int(_at(d, [1, 2, 13, 1])),
           "real_installs": _int(_at(d, [1, 2, 13, 2])), "score": _float(_at(d, [1, 2, 51, 0, 1])),
           "ratings": _int(_at(d, [1, 2, 51, 2, 1])), "reviews": _int(_at(d, [1, 2, 51, 3, 1])),
           "histogram": histogram, "version": version if isinstance(version, str) else None, "updated": updated,
           "developer": _at(d, [1, 2, 68, 0]), "genre": _at(d, [1, 2, 79, 0, 0, 0])}
    if out["real_installs"] is None and out["ratings"] is None:
        raise SourceError(PLAY_SOURCE, "ds:5 sem instalações nem avaliações — o formato mudou / ds:5 without installs "
                                       "or ratings — format changed")
    return out


# ------------------------------------------------------------------ fixtures

def _fixture_apps(cc: str, chart: str, genre: str | None) -> list[dict]:
    rng = random.Random(f"appstores:chart:{cc}:{chart}:{genre or 0}")
    ids = rng.sample(range(300000000, 1999999999), 100)
    g = genre or rng.choice(list(GENRES))
    return [{"rank": i + 1, "id": str(x), "bundle_id": f"com.example.app{x % 1000}", "name": f"App fictício {i + 1}",
             "artist": "Exemplo Ltda. (fictícia)", "artist_id": str(x // 7), "genre_id": g,
             "genre": GENRES.get(g, "Apps"), "fixture": True} for i, x in enumerate(ids)]


def _fixture_counter(key: str, base: float, per_day: float) -> int:
    """A cumulative counter that grows by about per_day a day: deterministic for (key, today)."""
    rng = random.Random(key)
    start = base * rng.uniform(0.5, 1.5)
    days = (date.today() - date(2020, 1, 1)).days
    return int(start + per_day * rng.uniform(0.7, 1.3) * days)


# ------------------------------------------------------------------ public API

def chart_snapshot(cc: str = "us", chart: str = "topfree", genre=None, force: bool = False) -> dict:
    """ios_chart with its provenance: {"rows", "cc", "chart", "genre", "fetched_at", "stale", "fixture", "source"}
    (the capture must not store a stale copy as today's chart)."""
    cc = norm_cc(cc)
    if chart not in CHARTS:
        raise ValueError(f"chart inválido: {chart!r} (topfree, topgrossing) / invalid chart: {chart!r}")
    g = norm_genre(genre)
    meta = {"cc": cc, "chart": chart, "genre": g}
    if config.MODE == "fixtures":
        return {**meta, "rows": _fixture_apps(cc, chart, g), "fetched_at": None, "stale": False, "fixture": True,
                "source": fixtures.SOURCE}
    url = f"{RSS}/{cc}/rss/{CHARTS[chart]}/limit=100" + (f"/genre={g}" if g else "") + "/json"

    def fetch():
        rows = parse_chart(net.get_json(url, SOURCE, timeout=20, headers={"Accept-Encoding": "gzip"}))
        if not rows:  # the feed sometimes answers 200 with no entries: missing data, never an empty chart
            raise SourceError(SOURCE, "chart vazio / empty chart")
        return rows

    rows, at, stale = kvcache.cached(f"appstores:chart:{cc}:{chart}:{g or 0}:v1", 0 if force else CHART_TTL, fetch)
    return {**meta, "rows": rows, "fetched_at": at, "stale": stale, "fixture": False, "source": SOURCE}


def ios_chart(cc: str = "us", chart: str = "topfree", genre=None, force: bool = False) -> list:
    """Top 100 of an iOS chart: [{"rank", "id", "bundle_id", "name", "artist", "artist_id", "genre_id", "genre"}].
    chart: topfree | topgrossing; genre: an App Store genre id (6023 Food & Drink...) or None for overall."""
    return chart_snapshot(cc, chart, genre, force)["rows"]


def ios_lookup(ids, cc: str = "us", force: bool = False) -> dict:
    """Per-app counters in one storefront: {"cc", "apps": {id: {...parse_lookup row}}, "missing": [ids not
    answered], "fetched_at", "stale", "fixture", "source"}. Batches of at most 200 ids, 4 s apart."""
    ids = norm_ids(ids)
    cc = norm_cc(cc)
    if config.MODE == "fixtures":
        apps = {}
        for i in ids:
            g = random.Random(f"appstores:genre:{i}").choice(["6023", "6024", "6015", "6016"])
            apps[i] = {"id": i, "name": f"App fictício {i}", "bundle_id": f"com.example.{i}",
                       "ratings": _fixture_counter(f"appstores:ios:{cc}:{i}", 200000, 800), "rating": 4.7,
                       "version": "1.0", "version_date": None, "genre_id": g, "genre": GENRES[g],
                       "artist_id": None, "artist": "Exemplo Ltda. (fictícia)"}
        return {"cc": cc, "apps": apps, "missing": [], "fetched_at": None, "stale": False, "fixture": True,
                "source": fixtures.SOURCE}
    day = date.today().strftime("%Y%m%d")

    def fetch():
        apps: dict[str, dict] = {}
        for k in range(0, len(ids), MAX_IDS):
            chunk = ids[k:k + MAX_IDS]  # digits only: no escaping needed
            url = f"{LOOKUP}?id={','.join(chunk)}&country={cc}&entity=software&d={day}"
            apps.update(parse_lookup(net.get_json(url, LOOKUP_SOURCE, timeout=30, headers={"Accept-Encoding": "gzip"})))
        return apps

    sig = hashlib.sha1(",".join(sorted(ids)).encode()).hexdigest()[:16]
    apps, at, stale = kvcache.cached(f"appstores:lookup:{cc}:{sig}:v1", 0 if force else LOOKUP_TTL, fetch)
    return {"cc": cc, "apps": {i: apps[i] for i in ids if i in apps}, "missing": [i for i in ids if i not in apps],
            "fetched_at": at, "stale": stale, "fixture": False, "source": LOOKUP_SOURCE}


def play_details(package: str, gl: str = "us", force: bool = False) -> dict:
    """Google Play counters of one app: parse_play fields plus "package", "gl", "fetched_at", "stale", "fixture",
    "source", "url". LookupError when Play does not know the package (HTTP 404)."""
    pkg = norm_package(package)
    gl = norm_cc(gl)
    url = f"{PLAY}?id={pkg}&hl=en&gl={gl}"
    if config.MODE == "fixtures":
        inst = _fixture_counter(f"appstores:play:{pkg}", 5_000_000, 3000)
        return {"title": f"App fictício ({pkg})", "installs": "1,000,000+", "min_installs": 1_000_000,
                "real_installs": inst, "score": 4.6, "ratings": _fixture_counter(f"appstores:playr:{pkg}", 100000, 60),
                "reviews": None, "histogram": None, "version": "1.0", "updated": None,
                "developer": "Exemplo Ltda. (fictícia)", "genre": "Food & Drink", "package": pkg, "gl": gl,
                "fetched_at": None, "stale": False, "fixture": True, "source": fixtures.SOURCE, "url": None}

    def fetch():
        try:
            raw = net.get_bytes(url, PLAY_SOURCE, timeout=30,
                                headers={"Accept": "text/html,application/xhtml+xml,*/*",
                                         "Accept-Language": "en-US,en;q=0.9", "Accept-Encoding": "gzip"})
        except SourceError as e:
            if e.status == 404:
                raise LookupError(f"{pkg}: app não encontrado no Google Play / app not found on Google Play") from None
            raise
        return parse_play(raw.decode("utf-8", "replace"))

    data, at, stale = kvcache.cached(f"appstores:play:{gl}:{pkg}:v1", 0 if force else PLAY_TTL, fetch)
    return {**data, "package": pkg, "gl": gl, "fetched_at": at, "stale": stale, "fixture": False,
            "source": PLAY_SOURCE, "url": f"{PLAY}?id={pkg}"}


# ------------------------------------------------------------------ canaries (pure validators + live checks)

def check_chart(rows: list) -> str:
    if not isinstance(rows, list) or len(rows) < 90:
        raise AssertionError(f"iTunes RSS: {len(rows) if isinstance(rows, list) else 0} entradas (< 90) / entries")
    if not all(r.get("id") for r in rows[:10]):
        raise AssertionError("iTunes RSS: entradas sem im:id / entries without im:id")
    return f"{len(rows)} apps, #1 {rows[0].get('name')}"


def check_lookup(out: dict, app_id: str = CANARY_IOS) -> str:
    row = (out.get("apps") or {}).get(app_id) if isinstance(out, dict) else None
    if not row or not isinstance(row.get("ratings"), int) or row["ratings"] <= 0:
        raise AssertionError(f"iTunes lookup: sem userRatingCount para {app_id} / no userRatingCount for {app_id}")
    return f"{row.get('name')}: {row['ratings']:,} avaliações / ratings"


def check_play(out: dict) -> str:
    if not isinstance(out, dict) or not isinstance(out.get("real_installs"), int) or out["real_installs"] <= 0:
        raise AssertionError("Google Play: ds:5 sem realInstalls inteiro / ds:5 without an integer realInstalls")
    return f"{out.get('title')}: {out['real_installs']:,} instalações / installs"


def test() -> str:
    """Live canary of the three endpoints (one small call each)."""
    return " · ".join([check_chart(ios_chart("us", "topgrossing", force=True)),
                       check_lookup(ios_lookup([CANARY_IOS], "us", force=True)),
                       check_play(play_details(CANARY_PLAY, "us", force=True))])


def test_rss() -> str:
    return check_chart(ios_chart("us", "topgrossing", force=True))


def test_play() -> str:
    return check_play(play_details(CANARY_PLAY, "us", force=True))
