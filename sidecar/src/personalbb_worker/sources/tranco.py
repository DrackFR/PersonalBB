"""Tranco rank history per domain (ALTD web signals), keyless "Alpha" API (checked live 2026-12-03).

  GET https://tranco-list.eu/api/ranks/domain/{domain}
  -> {"ranks": [{"date": "YYYY-MM-DD", "rank": n}, ...]}: the domain's rank in the daily lists of (at least) the past
     30 days, newest first. An empty list means the domain is not in the top 1M: not an error.

The API allows one query per second (HTTP 429 above), so calls are paced 1.1 s apart; altd_capture keeps the history
(each call returns about 30 days, so one call a day keeps it gap-free). Tranco is a 30-day rolling Dowdall blend of
Chrome (CrUX), Cloudflare Radar, Umbrella, Majestic and Farsight lists over pay-level domains: a popularity *rank*,
global only, lagging real changes by about two weeks, never visits. Methodology breaks: 2020-04 (Quantcast dropped)
and 2023-08-01 (CrUX and Radar added). It includes CC BY-NC data: personal use.
"""

import random
import re
from datetime import date, timedelta

from .. import config, fixtures, kvcache, net
from ..net import SourceError

SOURCE = "Tranco"
BASE = "https://tranco-list.eu/api"
PAGE = "https://tranco-list.eu/"
TTL = 12 * 3600
MIN_GAP = 1.1
net.MIN_INTERVAL.setdefault(SOURCE, MIN_GAP)
CANARY_DOMAIN = "netflix.com"
LABEL = {"pt": "posição de popularidade (Tranco, 30 dias móveis, global)",
         "en": "popularity rank (Tranco, 30-day rolling, global)"}
NOTE = {"pt": "Tranco é uma posição (1 = mais popular), não visitas; mistura CrUX, Radar, Umbrella, Majestic e Farsight "
              "em janela de 30 dias; quebras de metodologia em 2020-04 e 2023-08-01.",
        "en": "Tranco is a rank (1 = most popular), not visits; a 30-day blend of CrUX, Radar, Umbrella, Majestic and "
              "Farsight; methodology breaks in 2020-04 and 2023-08-01."}

_DOMAIN = re.compile(r"^(?=.{4,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,62}$")
_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def normalize_domain(domain: str) -> str:
    """'https://www.Wingstop.com/menu' -> 'wingstop.com' (Tranco ranks pay-level domains). ValueError when invalid."""
    s = str(domain or "").strip().lower()
    s = re.sub(r"^[a-z][a-z0-9+.-]*://", "", s).split("/", 1)[0].split("?", 1)[0].split(":", 1)[0].rstrip(".")
    if s.startswith("www."):
        s = s[4:]
    if not _DOMAIN.match(s):
        raise ValueError(f"domínio inválido: {domain!r} / invalid domain: {domain!r}")
    return s


def parse_ranks(payload) -> list[list]:
    """Pure (tested offline): the API answer -> [[YYYY-MM-DD, rank]] ascending, one row per day. [] = not ranked.
    A bad shape is a SourceError, so kvcache serves the previous copy instead of failing."""
    rows = payload.get("ranks") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        raise SourceError(SOURCE, "resposta sem 'ranks' — o formato mudou / answer without 'ranks' — format changed")
    by_day: dict[str, int] = {}
    for r in rows:
        if not isinstance(r, dict):
            continue
        d, rk = str(r.get("date") or "")[:10], r.get("rank")
        if not _ISO.match(d) or isinstance(rk, bool) or not isinstance(rk, (int, float)) or rk < 1:
            continue
        by_day[d] = int(rk)
    return [[d, by_day[d]] for d in sorted(by_day)]


def synthetic(domain: str, days: int = 430) -> list[list]:
    """Deterministic fixture ranks for a domain (live shape), ending yesterday."""
    rng = random.Random(f"tranco:{domain}")
    level = rng.uniform(300, 20000)
    end = date.today() - timedelta(days=1)
    out = []
    for i in range(days):
        level *= 1 + rng.gauss(0.0, 0.01)
        out.append([(end - timedelta(days=days - 1 - i)).isoformat(), max(1, int(round(level)))])
    return out


def ranks(domain: str, force: bool = False) -> dict:
    """{"domain", "points": [[date, rank]], "in_list": bool, "fetched_at", "stale", "fixture", "source", "url",
    "label", "notes"} for one domain (cached TTL; force refetches)."""
    dom = normalize_domain(domain)
    if config.MODE == "fixtures":  # first: every net call raises SourceError in fixtures mode
        pts = synthetic(dom)
        return {"domain": dom, "points": pts, "in_list": True, "fetched_at": None, "stale": False, "fixture": True,
                "source": fixtures.SOURCE, "url": None, "label": LABEL, "notes": [NOTE]}
    url = f"{BASE}/ranks/domain/{dom}"
    pts, at, stale = kvcache.cached(
        f"tranco:rank:{dom}:v1", 0 if force else TTL,
        lambda: parse_ranks(net.get_json(url, SOURCE, timeout=20, headers={"Accept": "application/json"})))
    return {"domain": dom, "points": pts, "in_list": bool(pts), "fetched_at": at, "stale": stale, "fixture": False,
            "source": SOURCE, "url": PAGE, "label": LABEL, "notes": [NOTE]}


def check(out: dict, max_rank: int = 200, max_age_days: int = 3) -> str:
    """Pure canary validator: the canary domain is ranked under max_rank and its newest day is recent."""
    pts = out.get("points") if isinstance(out, dict) else None
    if not pts:
        raise AssertionError("Tranco: sem ranks para o domínio de controle / no ranks for the canary domain")
    last_d, last_r = pts[-1]
    if not isinstance(last_r, int) or last_r >= max_rank:
        raise AssertionError(f"Tranco: rank {last_r} >= {max_rank} para o domínio de controle / for the canary domain")
    age = (date.today() - date.fromisoformat(last_d)).days
    if age > max_age_days:
        raise AssertionError(f"Tranco: último dia {last_d} tem {age} dias / newest day is {age} days old")
    return f"{out.get('domain')} #{last_r} em {last_d} ({len(pts)} dias)"


def test() -> str:
    """One small live call (SOURCES / canary): netflix.com is ranked under 200 and fresh."""
    return check(ranks(CANARY_DOMAIN, force=True))
