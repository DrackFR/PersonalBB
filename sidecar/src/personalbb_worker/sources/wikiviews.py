"""Wikipedia pageviews over long ranges (ALTD web signals): daily and monthly human views per article.

Same provider, User-Agent and pacing as sources/wikimedia.py (SOURCE "Wikimedia", 0.2 s registered there):
  GET https://wikimedia.org/api/rest_v1/metrics/pageviews/per-article/{project}/all-access/user/{article}/daily/{start}/{end}
The API has data from 2015-07-01. One call per article fetches the whole daily history (cached 24 h) and the
requested range is cut locally, so a moving start date never multiplies cache rows. The monthly series is summed from
those days, complete months only: the API's own monthly figure of a month that just ended stays partial for days
(checked 2026-12-03: November 2026 answered 455 views where its days sum to 11,274). Pageviews measure reader
attention (news, earnings, scandals), not customers.
"""

import random
import re
import urllib.parse
from datetime import date, timedelta

from .. import config, fixtures, kvcache, net
from ..net import SourceError
from . import wikimedia

SOURCE = wikimedia.SOURCE  # one provider: its pacing (net.MIN_INTERVAL) is registered by wikimedia.py
BASE = wikimedia.BASE
USER_AGENT = wikimedia.USER_AGENT
TTL = 24 * 3600
FIRST_DAY = "2015-07-01"
LABEL = {"pt": "visualizações na Wikipedia (humanos)", "en": "Wikipedia pageviews (human readers)"}
NOTE = {"pt": "Visualizações medem atenção de leitores (notícias, resultados), não clientes.",
        "en": "Pageviews measure reader attention (news, earnings), not customers."}

_PROJECT = re.compile(r"^[a-z]{2,3}(?:-[a-z]{2,10})?\.wikipedia$")
_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def norm_project(project) -> str:
    s = str(project or "en.wikipedia").strip().lower()
    if not _PROJECT.match(s):
        raise ValueError(f"projeto Wikimedia inválido: {project!r} (ex.: en.wikipedia) / invalid Wikimedia project: "
                         f"{project!r} (e.g. en.wikipedia)")
    return s


def norm_article(article) -> str:
    s = str(article or "").strip().replace(" ", "_")
    if not s or len(s) > 255 or any(c in s for c in "#<>[]{}|"):
        raise ValueError(f"artigo inválido: {article!r} / invalid article: {article!r}")
    return s


def _day(s, default: date) -> date:
    if s in (None, ""):
        return default
    t = str(s).strip()
    if not _ISO.match(t):
        raise ValueError(f"data inválida: {s!r} (AAAA-MM-DD) / invalid date: {s!r} (YYYY-MM-DD)")
    return date.fromisoformat(t)


def _month_end(d: date) -> date:
    return date(d.year + (d.month == 12), d.month % 12 + 1, 1) - timedelta(days=1)


def parse(payload) -> list[list]:
    """Pure (tested offline): Wikimedia daily JSON -> [[date, views]] ascending. A bad shape is a SourceError."""
    items = payload.get("items") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        raise SourceError(SOURCE, "formato do Wikimedia Pageviews mudou (sem 'items') / Wikimedia Pageviews format "
                                  "changed (no 'items')")
    by_day: dict[str, int] = {}
    for it in items:
        if not isinstance(it, dict):
            continue
        ts, views = str(it.get("timestamp") or ""), it.get("views")
        if len(ts) < 8 or not ts[:8].isdigit() or isinstance(views, bool) or not isinstance(views, (int, float)):
            continue
        try:
            d = date(int(ts[:4]), int(ts[4:6]), int(ts[6:8]))
        except ValueError:
            continue
        by_day[d.isoformat()] = int(views)
    return [[d, by_day[d]] for d in sorted(by_day)]


def to_monthly(rows: list[list]) -> list[list]:
    """Pure: daily [[date, views]] -> [[month end, views]] for the months the days cover to their end (the newest day
    reaches the month's last day); the API leaves out days without views, so a missing day counts as none."""
    if not rows:
        return []
    newest = rows[-1][0]
    months: dict[str, int] = {}
    for d, v in rows:
        me = _month_end(date.fromisoformat(d)).isoformat()
        months[me] = months.get(me, 0) + int(v)
    return [[m, months[m]] for m in sorted(months) if m <= newest]


def synthetic(article: str, project: str) -> list[list]:
    """Deterministic fixture days (live shape): five years ending yesterday."""
    rng = random.Random(f"wikiviews:{project}:{article}")
    base = rng.uniform(200, 5000)
    end = date.today() - timedelta(days=1)
    out, d = [], end - timedelta(days=5 * 365)
    while d <= end:
        wave = 1 + 0.2 * rng.random() + (2.5 if rng.random() < 0.01 else 0)  # rare news spikes
        out.append([d.isoformat(), int(base * wave)])
        d += timedelta(days=1)
    return out


def _history(article, project, force: bool) -> dict:
    """The article's whole daily history: {"article", "project", "rows", "fetched_at", "stale", "fixture", "source",
    "page"} (one request, cached TTL). LookupError for an article without pageviews."""
    art, proj = norm_article(article), norm_project(project)
    page = f"https://{proj}.org/wiki/{urllib.parse.quote(art, safe='():_/,')}"
    meta = {"article": art, "project": proj, "page": page}
    if config.MODE == "fixtures":
        return {**meta, "rows": synthetic(art, proj), "fetched_at": None, "stale": False, "fixture": True,
                "source": fixtures.SOURCE}
    hi = (date.today() - timedelta(days=1)).strftime("%Y%m%d") + "00"
    url = f"{BASE}/{proj}/all-access/user/{urllib.parse.quote(art, safe='')}/daily/{FIRST_DAY.replace('-', '')}00/{hi}"

    def fetch():
        try:
            d = net.get_json(url, SOURCE, timeout=30, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
        except SourceError as err:
            if err.status == 404:
                raise LookupError(f"artigo '{art}' sem visualizações em {proj} / article '{art}' has no pageviews on "
                                  f"{proj}") from None
            raise
        return parse(d)

    rows, at, stale = kvcache.cached(f"wikiviews:daily:{proj}:{art}:v1", 0 if force else TTL, fetch)
    return {**meta, "rows": rows, "fetched_at": at, "stale": stale, "fixture": False, "source": SOURCE}


def _series(article, project, start, end, monthly: bool, force: bool) -> dict:
    s, e = _day(start, date.fromisoformat(FIRST_DAY)), _day(end, date.today())
    if s > e:
        raise ValueError(f"início {s} depois do fim {e} / start {s} after end {e}")
    h = _history(article, project, force)
    rows = to_monthly(h["rows"]) if monthly else h["rows"]
    return {"article": h["article"], "project": h["project"], "freq": "M" if monthly else "D", "kind": "flow",
            "label": LABEL, "notes": [NOTE], "article_url": h["page"],
            "points": [p for p in rows if s.isoformat() <= p[0] <= e.isoformat()], "fetched_at": h["fetched_at"],
            "stale": h["stale"], "fixture": h["fixture"], "source": h["source"],
            "url": None if h["fixture"] else h["page"]}


def daily(article: str, project: str = "en.wikipedia", start: str | None = None, end: str | None = None,
          force: bool = False) -> dict:
    """{"article", "project", "freq": "D", "kind": "flow", "points": [[date, views]], "fetched_at", "stale",
    "fixture", "source", "url", "label", "notes"}: human daily views in [start, end] (default: 2015-07-01 to
    yesterday). LookupError for an article without pageviews."""
    return _series(article, project, start, end, False, force)


def monthly(article: str, project: str = "en.wikipedia", start: str | None = None, end: str | None = None,
            force: bool = False) -> dict:
    """Same shape with "freq": "M": complete months only (summed from the days), each dated by its last day."""
    return _series(article, project, start, end, True, force)
