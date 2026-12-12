"""News reading functions: TNI, STNI, MNI, READ, NRR, NSEH, GPMR (screens in apps/desktop/src/functions/newsread.ts;
NZPD and TTS are screen-only). Full description and limits: docs/newsread.md.

Bloomberg ranks "most read" by its terminal users' readership. PersonalBB has no readership data and does not invent
any. Two honest proxies are used instead, each labelled on screen:

  market attention   how much the collected press is writing about a story: outlets and items of its cluster, decayed by
                     age (attention()). PUBLIC: built only from the public feeds (newspages.stories).
  your reads         what the user opened on this computer, kept in the local kv store (PERSONAL, never sent anywhere,
                     clearable). Also the "read later" list and the searches run (NSEH).

Attention of a story
  size      = outlets + 0.5 · (items − outlets)     extra items of an outlet that already ran it count half
  attention = size · 0.5^(age_h / half_life)        half_life = max(8 h, window / 4)
TNI adds editorial weight: score = attention · source weight (newspages.GROUP_WEIGHT, at least 0.2) · 1.5 for a
regulator alert · 0.5 when the story has no market topic, ticker or alert. Sports and press releases stay out.
NRR compares the undecayed size of a company or topic in the window with the window before it.
"""

import json
import re
import threading
import time
from datetime import datetime, timedelta, timezone

from . import config, newsfeed, newspages, store
from .net import now_iso

PERIODS = {"1h": 1, "8h": 8, "1d": 24, "1w": 168, "1m": 720}
DEFAULT_PERIOD = "8h"
STORE_HOURS = 60 * 24  # newspages.stories cap = the stores' retention
EXCLUDED_GROUPS = ("sport", "release")
SORTS = ("score", "attention", "time")
DEDUPE_SECONDS = 600
CAPS = {"reads": 500, "later": 200, "searches": 100}
KV = {name: f"newsread:{name}" for name in CAPS}
SEARCH_KINDS = ("nse", "tni")
B3_RX = re.compile(r"^([A-Z]{4})(\d{1,2})$")
CLASS_ORDER = ("4", "3", "11")
BRT = timezone(timedelta(hours=-3))
NOTE = ["Atenção do mercado = quantos veículos e itens cobrem o fato, com peso menor quanto mais antigo. Não é contagem de leitores.",
        "Market attention = how many outlets and items cover the story, weighted down with age. It is not a reader count."]
_lock = threading.Lock()


# ------------------------------------------------------------------ pure measures

def period_of(value: str | None, default: str = DEFAULT_PERIOD) -> str:
    p = (value or default).strip().lower()
    if p not in PERIODS:
        raise ValueError(f"período desconhecido: {value} / unknown period: {value} ({', '.join(x.upper() for x in PERIODS)})")
    return p


def half_life(hours: int) -> float:
    return max(8.0, hours / 4)


def size_of(outlets: int, items: int) -> float:
    outlets = max(1, outlets)
    return outlets + 0.5 * max(0, items - outlets)


def attention(size: float, age_h: float, hl: float) -> float:
    return size * 0.5 ** (max(0.0, age_h) / hl)


def score_of(s: dict, att: float) -> float:
    out = att * max(0.2, newspages.GROUP_WEIGHT.get(s.get("group"), 0.3))
    if s.get("alert"):
        out *= 1.5
    elif not s.get("topics") and not s.get("tickers"):
        out *= 0.5
    return out


def company_key(ticker: str) -> str:
    """PETR3 and PETR4 are one company; anything else is its own."""
    t = ticker.upper()
    m = B3_RX.match(t)
    return m.group(1) if m else t


def representative(tickers) -> str:
    """The class quoted for a company: PN (4), then ON (3), then unit (11), then the first one."""
    ts = sorted(set(tickers))
    for suffix in CLASS_ORDER:
        for t in ts:
            m = B3_RX.match(t)
            if m and m.group(2) == suffix:
                return t
    return ts[0]


def _epoch(iso: str | None) -> float | None:
    if not iso:
        return None
    try:
        d = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except ValueError:
        return None
    return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).timestamp()


def _when(s: dict) -> str:
    return s.get("latest") or s.get("published_at") or s.get("collected_at") or ""


def measured(items: list[dict], hours: int, now: float, counts: dict[str, int] | None = None) -> list[dict]:
    """Copies of the stories with items / size / attention / score (the cached originals are not touched)."""
    hl = half_life(hours)
    out = []
    for s in items:
        if s.get("group") in EXCLUDED_GROUPS:
            continue
        outlets = s.get("outlets") or 1
        n = max(outlets, (counts or {}).get(s["key"], 0))
        size = size_of(outlets, n)
        at = _epoch(_when(s))
        age = (now - at) / 3600 if at else hours
        att = attention(size, age, hl)
        out.append({**s, "items": n, "size": size, "age_h": round(max(0.0, age), 2), "attention": round(att, 3), "score": round(score_of(s, att), 3)})
    return out


def ordered(items: list[dict], sort: str) -> list[dict]:
    if sort == "time":
        return sorted(items, key=_when, reverse=True)
    return sorted(items, key=lambda s: (s[sort], _when(s)), reverse=True)


# ------------------------------------------------------------------ the stories

def _item_counts(hours: int) -> dict[str, int]:
    """Items per story of the Brazil feed (its cluster), under every key of the cluster."""
    newsfeed._db()
    since = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
    rows = store.rows("SELECT key, coalesce(cluster_key, key) AS c FROM news_item WHERE off_topic IS NULL "
                      "AND coalesce(published_at, collected_at) >= ?", (since,))
    n: dict[str, int] = {}
    for r in rows:
        n[r["c"]] = n.get(r["c"], 0) + 1
    return {r["key"]: n[r["c"]] for r in rows}


def load(hours: int, now: float | None = None) -> list[dict]:
    now = now or time.time()
    if config.MODE == "fixtures":
        cut = now - hours * 3600
        return measured([s for s in fixture_stories(now) if (_epoch(s["latest"]) or 0) >= cut], hours, now)
    newspages.ensure()
    return measured(newspages.stories(hours), hours, now, _item_counts(hours))


def _list(raw: str | None, sep: str = ",") -> list[str]:
    return [x.strip() for x in (raw or "").split(sep) if x.strip()][:40]


def filtered(items: list[dict], q: str = "", tickers=(), topics=(), outlets=(), hide=(), lang: str = "") -> list[dict]:
    items = newspages.searched(items, q, "", "|".join(outlets))
    topics = {t.lower() for t in topics}
    hidden = {p.casefold() for p in hide}
    lang = (lang or "").lower()
    out = []
    for s in items:
        if hidden and s["publisher"].casefold() in hidden:
            continue
        if lang and s.get("lang") != lang:
            continue
        if topics and topics.isdisjoint(s.get("topics") or []):
            continue
        if tickers and not any(newspages.ticker_match(s["tickers"], t) for t in tickers):
            continue
        out.append(s)
    return out


def _topic_counts(items: list[dict]) -> list[dict]:
    n: dict[str, int] = {}
    for s in items:
        for tp in s.get("topics") or []:
            n[tp] = n.get(tp, 0) + 1
    return [{"id": k, "label": newsfeed.TOPIC_LABEL.get(k, k), "n": v} for k, v in sorted(n.items(), key=lambda x: -x[1])]


def h_top(q):
    """q: period= (1H 8H 1D 1W 1M) &sort= (score, attention, time) &q= (";" = and, "|" = or, "-x" = without) &tickers=A,B
    &topic=a,b &only= (publishers, "|") &hide= (publishers, "|") &lang= (pt, en) &limit=."""
    period = period_of(q.get("period"))
    hours = PERIODS[period]
    sort = (q.get("sort") or "score").lower()
    if sort not in SORTS:
        raise ValueError(f"ordem desconhecida: {sort} / unknown order: {sort}")
    limit = max(1, min(int(q.get("limit") or 60), 300))
    every = load(hours)
    items = filtered(every, (q.get("q") or "")[:300], _list(q.get("tickers") or q.get("ticker")), _list(q.get("topic")),
                     _list(q.get("only"), "|"), _list(q.get("hide"), "|"), q.get("lang") or "")
    pubs: dict[str, int] = {}
    for s in every:
        pubs[s["publisher"]] = pubs.get(s["publisher"], 0) + 1
    return {"period": period, "hours": hours, "half_life": half_life(hours), "sort": sort, "stories": ordered(items, sort)[:limit], "total": len(items),
            "topics": _topic_counts(every), "publishers": [{"publisher": p, "n": n} for p, n in sorted(pubs.items(), key=lambda x: -x[1])],
            "note": NOTE, "as_of": now_iso(), "fixtures": config.MODE == "fixtures"}


def companies(items: list[dict]) -> dict[str, dict]:
    """Stories grouped by company: {company_key: {ticker, tickers, stories}}."""
    out: dict[str, dict] = {}
    for s in items:
        for key in {company_key(t) for t in s.get("tickers") or []}:
            g = out.setdefault(key, {"tickers": set(), "stories": []})
            g["tickers"].update(t for t in s["tickers"] if company_key(t) == key)
            g["stories"].append(s)
    for g in out.values():
        g["ticker"] = representative(g["tickers"])
        g["tickers"] = sorted(g["tickers"])
    return out


def stock_groups(items: list[dict], limit: int = 15, per: int = 3) -> list[dict]:
    out = [{"ticker": g["ticker"], "tickers": g["tickers"], "score": round(sum(s["score"] for s in g["stories"]), 3),
            "attention": round(sum(s["attention"] for s in g["stories"]), 3), "n": len(g["stories"]),
            "stories": ordered(g["stories"], "score")[:per]} for g in companies(items).values()]
    out.sort(key=lambda g: (-g["score"], g["ticker"]))
    return out[:limit]


def h_stocks(q):
    """STNI: top stories that name a security, grouped by company."""
    period = period_of(q.get("period"), "1d")
    hours = PERIODS[period]
    items = filtered(load(hours), hide=_list(q.get("hide"), "|"), lang=q.get("lang") or "")
    limit = max(1, min(int(q.get("limit") or 15), 40))
    return {"period": period, "groups": stock_groups(items, limit), "stories": len([s for s in items if s.get("tickers")]),
            "note": NOTE, "as_of": now_iso(), "fixtures": config.MODE == "fixtures"}


def ranking(items: list[dict], by: str, hours: int, now: float, limit: int = 10) -> dict:
    """NRR: per company or topic, the size of its stories in the window and in the window before it."""
    cut = now - hours * 3600
    if by == "company":
        groups = {g["ticker"]: (g["ticker"], g["stories"]) for g in companies(items).values()}
    else:
        groups = {}
        for s in items:
            for tp in s.get("topics") or []:
                groups.setdefault(tp, (newsfeed.TOPIC_LABEL.get(tp, tp), []))[1].append(s)
    rows = []
    for key, (label, stories) in groups.items():
        cur = [s for s in stories if (_epoch(_when(s)) or 0) >= cut]
        prev = sum(s["size"] for s in stories) - sum(s["size"] for s in cur)
        total = sum(s["size"] for s in cur)
        if not cur:
            continue
        rows.append({"id": key, "label": label, "total": round(total, 1), "previous": round(prev, 1), "change": round(total - prev, 1),
                     "n": len(cur), "story": ordered(cur, "attention")[0]})
    return {"top": sorted(rows, key=lambda r: (-r["total"], r["id"]))[:limit],
            "rising": sorted((r for r in rows if r["change"] > 0), key=lambda r: (-r["change"], r["id"]))[:limit]}


def _oldest_collected() -> float | None:
    newsfeed._db()
    r = store.one("SELECT MIN(collected_at) AS d FROM news_item")
    return _epoch(r["d"]) if r else None


def h_rank(q):
    by = (q.get("by") or "company").lower()
    if by not in ("company", "topic"):
        raise ValueError(f"agrupamento desconhecido: {by} / unknown grouping: {by} (company, topic)")
    period = period_of(q.get("period"), "1d")
    hours = PERIODS[period]
    now = time.time()
    items = filtered(load(min(2 * hours, STORE_HOURS), now), hide=_list(q.get("hide"), "|"), lang=q.get("lang") or "")
    oldest = None if config.MODE == "fixtures" else _oldest_collected()
    short = config.MODE != "fixtures" and (oldest is None or oldest > now - 2 * hours * 3600)
    return {"by": by, "period": period, **ranking(items, by, hours, now), "base_short": short, "note": NOTE,
            "as_of": now_iso(), "fixtures": config.MODE == "fixtures"}


def by_day(items: list[dict]) -> dict[str, dict]:
    days: dict[str, dict] = {}
    for s in ordered(items, "attention"):
        at = _epoch(s.get("published_at") or _when(s))
        if at is None:
            continue
        d = days.setdefault(datetime.fromtimestamp(at, BRT).date().isoformat(), {"n": 0, "titles": []})
        d["n"] += 1
        if len(d["titles"]) < 3:
            d["titles"].append(s["title"])
    return days


def h_gpmr(q):
    """GPMR: the security with the most attention in the window's stories (or ticker=), and its stories by day."""
    period = period_of(q.get("period"), "1d")
    want = (q.get("ticker") or "").strip().upper()[:24]
    hours = PERIODS[period]
    groups = stock_groups(load(hours), limit=8, per=1)
    ticker = want or (groups[0]["ticker"] if groups else None)
    out = {"period": period, "ticker": ticker, "picked": not want, "candidates": [{k: g[k] for k in ("ticker", "attention", "n")} for g in groups],
           "days": {}, "stories": [], "note": NOTE, "as_of": now_iso(), "fixtures": config.MODE == "fixtures"}
    if ticker:
        key = company_key(ticker.removesuffix(".SA"))
        history = [s for s in load(STORE_HOURS) if any(company_key(t) == key for t in s.get("tickers") or [])]
        out["days"] = by_day(history)
        out["stories"] = ordered(history, "time")[:80]
    return out


# ------------------------------------------------------------------ personal: reads, read later, searches

def _get(name: str) -> list[dict]:
    try:
        v = json.loads(store.kv_get(KV[name]) or "[]")
    except ValueError:
        return []
    return [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []


def _put(name: str, items: list[dict]) -> None:
    store.kv_set(KV[name], json.dumps(items[: CAPS[name]], ensure_ascii=False))


def _text(value, limit: int) -> str:
    return str(value or "").strip()[:limit]


def clean_story(raw) -> dict:
    """Only what the list and the reader need to show the story again."""
    if not isinstance(raw, dict):
        raise ValueError("matéria ausente / missing story")
    key, title = _text(raw.get("key"), 500), _text(raw.get("title"), 400)
    if not key or not title:
        raise ValueError("matéria sem chave ou título / story without key or title")
    url = _text(raw.get("url"), 1000)
    tickers = raw.get("tickers") if isinstance(raw.get("tickers"), list) else []
    return {"key": key, "title": title, "url": url if re.match(r"https?://", url, re.I) else None, "publisher": _text(raw.get("publisher"), 80),
            "summary": _text(raw.get("summary"), newsfeed.SUMMARY_MAX + 1) or None, "published_at": _text(raw.get("published_at"), 40) or None,
            "lang": _text(raw.get("lang"), 5) or None, "tickers": [_text(t, 24) for t in tickers[:12] if t]}


def record_read(raw, now: str | None = None) -> dict:
    """One read. The same story again within DEDUPE_SECONDS is the same reading, not a second one."""
    story = clean_story(raw)
    now = now or now_iso()
    with _lock:
        items = _get("reads")
        old = next((x for x in items if x.get("key") == story["key"]), None)
        again = old is not None and (_epoch(now) or 0) - (_epoch(old.get("last")) or 0) >= DEDUPE_SECONDS
        entry = {**story, "first": old.get("first", now) if old else now, "last": now, "n": (old.get("n", 1) + (1 if again else 0)) if old else 1}
        _put("reads", [entry, *(x for x in items if x.get("key") != story["key"])])
    return entry


def set_later(raw, on: bool) -> dict:
    story = clean_story(raw)
    with _lock:
        items = [x for x in _get("later") if x.get("key") != story["key"]]
        if on:
            items.insert(0, {**story, "saved": now_iso()})
        _put("later", items)
    return {"key": story["key"], "on": bool(on), "n": len(items[: CAPS["later"]])}


def _search_key(kind, words) -> tuple[str, str]:
    kind = _text(kind, 8).lower()
    words = " ".join(str(words or "").split())[:300]
    if kind not in SEARCH_KINDS:
        raise ValueError(f"tipo de busca desconhecido: {kind} / unknown search kind: {kind}")
    if not words:
        raise ValueError("busca vazia / empty search")
    return kind, words


def record_search(kind, words) -> dict:
    kind, words = _search_key(kind, words)
    with _lock:
        items = _get("searches")
        same = lambda x: x.get("kind") == kind and str(x.get("words", "")).casefold() == words.casefold()  # noqa: E731
        old = next((x for x in items if same(x)), None)
        now = now_iso()
        fresh = not old or (_epoch(now) or 0) - (_epoch(old.get("last")) or 0) >= DEDUPE_SECONDS
        entry = {"kind": kind, "words": words, "first": old.get("first", now) if old else now, "last": now,
                 "n": (old.get("n", 1) + (1 if fresh else 0)) if old else 1}
        _put("searches", [entry, *(x for x in items if not same(x))])
    return entry


def clear(name: str) -> dict:
    with _lock:
        _put(name, [])
    return {"cleared": name}


def delete_read(key) -> dict:
    with _lock:
        _put("reads", [x for x in _get("reads") if x.get("key") != str(key or "")])
    return {"ok": True}


def delete_search(kind, words) -> dict:
    kind, words = _search_key(kind, words)
    with _lock:
        _put("searches", [x for x in _get("searches") if not (x.get("kind") == kind and str(x.get("words", "")).casefold() == words.casefold())])
    return {"ok": True}


def h_reads(q):
    reads = _get("reads")
    return {"reads": sorted(reads, key=lambda x: x.get("last", ""), reverse=True),
            "most": sorted(reads, key=lambda x: (x.get("n", 1), x.get("last", "")), reverse=True)[:30],
            "later": _get("later"), "caps": CAPS}


def h_searches(q):
    return {"searches": _get("searches"), "cap": CAPS["searches"]}


# ------------------------------------------------------------------ fixtures mode

# (key, hours ago, publisher, group, lang, tickers, topics, other outlets, title, lead)
_FIXTURES = (
    ("fx1", 0.5, "InfoMoney", "press", "pt", ["PETR3", "PETR4"], ["empresas", "energia"], ["Valor", "Exame", "Money Times"],
     "Exemplo: Petrobras anuncia plano de investimentos", "Texto de demonstração, sem notícia real."),
    ("fx2", 2, "Valor", "press", "pt", ["VALE3"], ["empresas", "mercados"], ["InfoMoney", "Exame"],
     "Exemplo: Vale revisa a projeção de produção de minério", "Texto de demonstração, sem notícia real."),
    ("fx3", 3, "BCB", "official", "pt", [], ["juros", "inflacao"], ["Agência Brasil", "g1", "Folha", "Valor", "InfoMoney"],
     "Exemplo: Copom divulga a ata da última reunião", "Texto de demonstração, sem notícia real."),
    ("fx4", 5, "Exame", "press", "pt", ["ITUB3", "ITUB4"], ["financeiro"], [],
     "Exemplo: Itaú informa resultado do trimestre", "Texto de demonstração, sem notícia real."),
    ("fx5", 7, "CNBC", "press", "en", ["NVDA.US"], ["tecnologia", "mercados"], ["BBC"],
     "Example: Nvidia shares move after supplier report", "Demonstration text, not a real story."),
    ("fx6", 20, "Money Times", "press", "pt", ["PETR4"], ["mercados", "cambio"], ["Seu Dinheiro"],
     "Exemplo: Dólar e petróleo movem as ações de energia", "Texto de demonstração, sem notícia real."),
    ("fx7", 30, "NeoFeed", "press", "pt", ["VALE3"], ["negocios"], [],
     "Exemplo: Vale avalia parceria em metais", "Texto de demonstração, sem notícia real."),
    ("fx8", 80, "IBGE", "official", "pt", [], ["pib", "atividade"], ["Agência Brasil"],
     "Exemplo: IBGE publica dado de atividade", "Texto de demonstração, sem notícia real."),
)


def fixture_stories(now: float) -> list[dict]:
    """Deterministic sample stories for PERSONALBB_MODE=fixtures (screens, demos): no network, no database."""
    out = []
    for key, ago, pub, group, lang, tickers, topics, others, title, lead in _FIXTURES:
        at = datetime.fromtimestamp(now - ago * 3600, timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
        out.append({"key": key, "publisher": pub, "code": pub[:4].upper(), "group": group, "kind": "imprensa", "title": title, "url": None,
                    "summary": lead, "published_at": at, "collected_at": at, "latest": at, "topics": list(topics), "cats": [], "tickers": list(tickers),
                    "others": [{"publisher": p, "title": title, "url": None} for p in others], "outlets": 1 + len(others), "alert": False,
                    "regions": ["BR"], "lang": lang, "authors": []})
    return out


ROUTES_GET = [
    (r"^/api/newsread/top$", h_top),
    (r"^/api/newsread/stocks$", h_stocks),
    (r"^/api/newsread/rank$", h_rank),
    (r"^/api/newsread/gpmr$", h_gpmr),
    (r"^/api/newsread/reads$", h_reads),
    (r"^/api/newsread/searches$", h_searches),
]
ROUTES_POST = [
    (r"^/api/newsread/reads$", lambda body: record_read(body.get("story"))),
    (r"^/api/newsread/reads/delete$", lambda body: delete_read(body.get("key"))),
    (r"^/api/newsread/reads/clear$", lambda body: clear("reads")),
    (r"^/api/newsread/later$", lambda body: set_later(body.get("story"), bool(body.get("on", True)))),
    (r"^/api/newsread/later/clear$", lambda body: clear("later")),
    (r"^/api/newsread/searches$", lambda body: record_search(body.get("kind"), body.get("words"))),
    (r"^/api/newsread/searches/delete$", lambda body: delete_search(body.get("kind"), body.get("words"))),
    (r"^/api/newsread/searches/clear$", lambda body: clear("searches")),
]
