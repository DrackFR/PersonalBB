"""FEDS: Fed sentiment tracker — hawkish/dovish scoring of FOMC statements, minutes, speeches and testimony — and
BECO, the PersonalBB Economics hub (latest in-house indicators, the week's high-relevance releases, recent surprises
and the directory of the economics functions).

FEDS reads the documents the Federal Reserve publishes (sources/fedfeeds.py: the FOMC calendar and historical pages,
the press-release / speeches / testimony feeds and the site's JSON archive lists) and scores each with the
transparent lexicon of fedsent_lexicon.py: score = (hawk − dove) / (hawk + dove) from −1 (dovish) to +1 (hawkish),
plus the net per 1,000 words, the matched phrases and a per-topic split. The index is every scored document with at
least `min_hits` matched cues, and its rolling mean over `window` days (all kinds weighted alike).

Documents are downloaded once and kept (a published text does not change); the route reads what is cached and
`backfill=1` starts a background download of the rest of the window (three readers, a short pause between pages),
so the screen fills as it polls. A score is cached per lexicon version: a new lexicon rescores from the stored text
without downloading again. Nothing here invents a value: a document not read yet has score None and is counted in
`pending`, and a document whose text matched nothing has score None too."""

import threading
import time
from collections import deque
from datetime import date, datetime, timedelta, timezone

from . import config, kvcache, store
from . import fedsent_lexicon as lex
from .kvcache import cached
from .net import SourceError, now_iso
from .sources import fedfeeds

DEFAULT_DAYS = 730
MAX_DAYS = 6 * 366
OLDEST = date(fedfeeds.OLDEST_YEAR, 1, 1)  # the speeches / testimony archive starts in 2006
WINDOW = 90                        # rolling window of the index, days
MIN_HITS = 3                       # matched cues a document needs to enter the index
SUM_TTL = fedfeeds.DOC_TTL
BACKFILL_WORKERS = 3
BACKFILL_PAUSE = 0.25              # seconds between pages per reader: a polite reader
BACKFILL_RETRY = 600               # a page that failed is tried again after this many seconds
BACKFILL_MAX = 900                 # pages queued at most
RESCORE_BUDGET = 1.5               # seconds a request spends scoring cached texts (after a lexicon change); the readers do the rest
KIND_LABEL = {"statement": ["Comunicado", "Statement"], "minutes": ["Ata", "Minutes"], "speech": ["Discurso", "Speech"],
              "testimony": ["Depoimento", "Testimony"]}
SOURCE_LABEL = "Federal Reserve Board (federalreserve.gov)"
SOURCE_URL = "https://www.federalreserve.gov/newsevents.htm"
ATTRIBUTION = ["Calculado pelo PersonalBB com dados do Federal Reserve", "Computed by PersonalBB using data from the Federal Reserve"]
METHOD = {
    "pt": ("Leitura por dicionário (léxico PersonalBB, transparente): frases explícitas de política monetária (\"raise the target "
           "range\", \"further easing\", \"reducing its holdings\", \"upside risks to inflation\") e pares tema × direção na mesma "
           "oração (\"inflation remains elevated\", \"job gains have slowed\", \"rising unemployment\"). Para inflação, demanda por "
           "trabalho e atividade, subir é hawkish; para desemprego e ociosidade, subir é dovish. Negação nas 4 palavras anteriores "
           "inverte o lado (salvo numa meta: \"garantir que a inflação não suba\"); intensificadores pesam ×1,5 e atenuadores ×0,5. Nota do documento = (hawk − dove) / (hawk + dove), de −1 "
           "(dovish) a +1 (hawkish); também o líquido por 1.000 palavras. O índice usa documentos com pelo menos min_hits "
           "expressões encontradas e a média móvel de window dias, todos os tipos com o mesmo peso. É um modelo de palavras, não "
           "de intenção: ironia, citações de terceiros e hipóteses podem ser mal lidas."),
    "en": ("Dictionary reading (PersonalBB lexicon, transparent): explicit policy phrases (\"raise the target range\", \"further "
           "easing\", \"reducing its holdings\", \"upside risks to inflation\") and topic × direction pairs in the same clause "
           "(\"inflation remains elevated\", \"job gains have slowed\", \"rising unemployment\"). For inflation, labour demand and "
           "activity, up is hawkish; for unemployment and slack, up is dovish. A negation in the 4 words before a cue flips its "
           "side (not inside a goal: \"ensure inflation does not rise\"); intensifiers weigh ×1.5 and softeners ×0.5. Document score = (hawk − dove) / (hawk + dove), from −1 (dovish) "
           "to +1 (hawkish); also the net per 1,000 words. The index uses documents with at least min_hits matched cues and "
           "their rolling mean over window days, every kind weighted alike. It is a model of wording, not of intent: irony, "
           "quotes of other people's views and hypotheticals can be misread."),
}


# ------------------------------------------------------------------ scoring (cached per lexicon version)

def sum_key(url: str) -> str:
    return f"fedsent:sum:{lex.VERSION}:{url}"


def summarize(doc: dict, top: int = 8) -> dict:
    """The per-document numbers the list and the index need (no sentences)."""
    r = lex.score_blocks(doc.get("blocks") or [], top)
    name, role = fedfeeds.split_speaker(doc.get("speaker_raw"))
    return {"hawk": r["hawk"], "dove": r["dove"], "score": r["score"], "words": r["words"], "net_per_1000": r["net_per_1000"],
            "hits": r["hits"], "topics": r["topics"],
            "top_phrases": [{"text": p["text"], "polarity": p["polarity"], "weight": p["weight"]} for p in r["top_phrases"]],
            "page_title": doc.get("title"), "page_speaker": name, "page_role": role, "location": doc.get("location")}


def cached_summary(url: str, compute: bool = True) -> dict | None:
    """The score of a document whose text is cached (computed now if only the text is and compute is True), else
    None. No download."""
    key = sum_key(url)
    _, rec = kvcache._load(key)
    if rec is not None:
        kvcache.touch(key)
        return rec["data"]
    if not compute:
        return None
    _, drec = kvcache._load(fedfeeds.doc_key(url))
    if drec is None:
        return None
    data, _, _ = cached(key, SUM_TTL, lambda: summarize(drec["data"]))
    return data


# ------------------------------------------------------------------ background download

_bf_lock = threading.Lock()
_bf = {"state": "idle", "done": 0, "failed": 0, "started_at": None, "ended_at": None, "last_error": None}
_queue: deque = deque()
_queued: set[str] = set()
_failed_at: dict[str, float] = {}
_workers = [0]


def backfill_state() -> dict:
    if config.MODE == "fixtures":
        return {"state": "off"}
    with _bf_lock:
        return {**_bf, "queued": len(_queue), "readers": _workers[0]}


def side_effect_query(q: dict) -> bool:
    """backfill=1 starts a background download-and-store job: not a read (ai_exposure SIDE_EFFECT_WHEN)."""
    return str((q or {}).get("backfill") or "").strip() not in ("", "0")


def texts_cached(urls: list[str]) -> set[str]:
    """The urls whose text is in the kv cache (one indexed query per 500, no JSON read)."""
    keys = {fedfeeds.doc_key(u): u for u in urls}
    have, ks = set(), list(keys)
    for i in range(0, len(ks), 500):
        part = ks[i:i + 500]
        sql = f"SELECT k FROM kv WHERE k IN ({','.join('?' * len(part))})"
        have.update(keys[r[0]] for r in store.db().execute(sql, part))
    return have


def start_backfill(urls: list[str], download: bool = True) -> dict:
    """Queue the pages not scored yet (newest first) and start up to BACKFILL_WORKERS readers. download=False only
    scores texts already cached (after a lexicon change): it never touches the network. Off in fixtures mode."""
    if config.MODE == "fixtures":
        return {"state": "off"}
    now = time.time()
    with _bf_lock:
        for u in urls:
            if len(_queue) >= BACKFILL_MAX:
                break
            if u in _queued or now - _failed_at.get(u, 0.0) < BACKFILL_RETRY:
                continue
            _queue.append((u, download))
            _queued.add(u)
        start = max(0, min(BACKFILL_WORKERS, len(_queue)) - _workers[0])
        if start:
            if _workers[0] == 0:
                _bf.update(state="running", started_at=now_iso(), ended_at=None, done=0, failed=0, last_error=None)
            _workers[0] += start
    for _ in range(start):
        threading.Thread(target=_reader, name="fedsent-backfill", daemon=True).start()
    return backfill_state()


def _reader() -> None:
    try:
        while True:
            with _bf_lock:
                if not _queue:
                    break
                url, download = _queue.popleft()
            try:
                if download:
                    doc, _, _ = fedfeeds.document(url)
                else:
                    doc = (kvcache._load(fedfeeds.doc_key(url))[1] or {}).get("data")
                if doc is not None:
                    cached(sum_key(url), SUM_TTL, lambda doc=doc: summarize(doc))
                with _bf_lock:
                    _bf["done"] += 1
            except Exception as e:  # noqa: BLE001 — a thread: the reason goes to the payload, never to a crash
                with _bf_lock:
                    _bf["failed"] += 1
                    _bf["last_error"] = str(e)[:200] or type(e).__name__
                    _failed_at[url] = time.time()
            finally:
                with _bf_lock:
                    _queued.discard(url)
            if download:
                time.sleep(BACKFILL_PAUSE)
    finally:
        with _bf_lock:
            _workers[0] -= 1
            if _workers[0] <= 0:
                _workers[0] = 0
                _bf.update(state="done", ended_at=now_iso())
        store.close()


# ------------------------------------------------------------------ index (pure)

def rolling_at(points: list[dict], day: str, window: int) -> tuple[float | None, int]:
    """(mean score of the points dated in (day − window, day], how many)."""
    lo = (date.fromisoformat(day) - timedelta(days=window)).isoformat()
    xs = [p["score"] for p in points if lo < p["date"] <= day]
    return (round(sum(xs) / len(xs), 4), len(xs)) if xs else (None, 0)


def index_points(docs: list[dict], window: int) -> list[dict]:
    """Oldest first: one point per document in the index, with the rolling mean as of that document's day."""
    pts = sorted((d for d in docs if d.get("in_index")), key=lambda d: (d["date"], d["url"]))
    out = []
    for d in pts:
        roll, n = rolling_at(pts, d["date"], window)
        out.append({"date": d["date"], "score": d["score"], "kind": d["kind"], "rolling": roll, "n_window": n,
                    "speaker": d.get("speaker"), "url": d["url"]})
    return out


def by_speaker(docs: list[dict]) -> list[dict]:
    """Speeches and testimony in the index grouped by person (titles stripped, so a governor who became vice chair
    stays one row): n, mean score, last date and score, latest role."""
    groups: dict[str, list[dict]] = {}
    for d in docs:
        if d.get("in_index") and d["kind"] in ("speech", "testimony") and d.get("speaker"):
            groups.setdefault(d["speaker"], []).append(d)
    out = []
    for name, ds in groups.items():
        ds.sort(key=lambda d: d["date"])
        out.append({"speaker": name, "role": next((d.get("role") for d in reversed(ds) if d.get("role")), None), "n": len(ds),
                    "mean": round(sum(d["score"] for d in ds) / len(ds), 4), "last_date": ds[-1]["date"],
                    "last_score": ds[-1]["score"], "last_url": ds[-1]["url"]})
    out.sort(key=lambda r: (-r["n"], r["speaker"]))
    return out


def headline(points: list[dict], today: date, window: int) -> dict:
    """The rolling index today and 3 months earlier (what BECO shows), and the latest document and statement."""
    now, n_now = rolling_at(points, today.isoformat(), window)
    ago_day = today - timedelta(days=91)
    ago, n_ago = rolling_at(points, ago_day.isoformat(), window)
    last = points[-1] if points else None
    st = next((p for p in reversed(points) if p["kind"] == "statement"), None)
    return {"value": now, "n": n_now, "value_3m_ago": ago, "n_3m_ago": n_ago, "date_3m_ago": ago_day.isoformat(),
            "change_3m": round(now - ago, 4) if now is not None and ago is not None else None, "window_days": window,
            "last": last and {k: last[k] for k in ("date", "kind", "score", "speaker", "url")},
            "last_statement": st and {k: st[k] for k in ("date", "score", "url")}}


# ------------------------------------------------------------------ assembly

def _kinds(q: dict) -> tuple[str, ...]:
    raw = (q.get("kind") or "all").strip().lower()
    if raw == "all":
        return fedfeeds.KINDS
    ks = tuple(k for k in (x.strip() for x in raw.split(",")) if k)
    bad = [k for k in ks if k not in fedfeeds.KINDS]
    if bad or not ks:
        raise ValueError(f"kind inválido: {','.join(bad) or raw} (statement|minutes|speech|testimony|all) / invalid kind: "
                         f"{','.join(bad) or raw} (statement|minutes|speech|testimony|all)")
    return ks


def _day(q: dict, name: str, default: date) -> date:
    v = (q.get(name) or "").strip()
    if not v:
        return default
    try:
        return date.fromisoformat(v)
    except ValueError:
        raise ValueError(f"{name}= deve ser AAAA-MM-DD / {name}= must be YYYY-MM-DD") from None


def _int(q: dict, name: str, default: int, lo: int, hi: int) -> int:
    v = (q.get(name) or "").strip()
    if not v:
        return default
    try:
        n = int(v)
    except ValueError:
        raise ValueError(f"{name}= deve ser inteiro / {name}= must be an integer") from None
    if not lo <= n <= hi:
        raise ValueError(f"{name}= entre {lo} e {hi} / {name}= between {lo} and {hi}")
    return n


def _entry(row: dict, s: dict | None, min_hits: int) -> dict:
    s = s or {}
    score = s.get("score")
    return {
        "date": row["date"], "kind": row["kind"], "kind_label": KIND_LABEL[row["kind"]],
        "title": row.get("title") or s.get("page_title"),
        "speaker": row.get("speaker") or s.get("page_speaker"), "role": row.get("role") or s.get("page_role"),
        "location": row.get("location") or s.get("location"), "url": row["url"], "meeting": row.get("meeting"),
        "date_estimated": bool(row.get("date_estimated")), "scored": bool(s),
        "score": score, "hawk": s.get("hawk"), "dove": s.get("dove"), "words": s.get("words"),
        "net_per_1000": s.get("net_per_1000"), "hits": s.get("hits"),
        "topics": {k: v.get("score") for k, v in (s.get("topics") or {}).items()} if s else None,
        "top_phrases": (s.get("top_phrases") or [])[:5] if s else [],
        "in_index": bool(s) and score is not None and (s.get("hits") or 0) >= min_hits,
    }


def build(start: date, end: date, kinds: tuple[str, ...], window: int = WINDOW, min_hits: int = MIN_HITS,
          backfill: bool = False, today: date | None = None) -> dict:
    """Everything /api/econ/fedsent returns, for the window and kinds asked."""
    today = today or date.today()
    rows, meta = fedfeeds.catalogue(start, end, kinds, today)
    docs, missing = [], []
    deadline = time.monotonic() + RESCORE_BUDGET
    for r in rows:
        s = cached_summary(r["url"], compute=time.monotonic() < deadline)
        if s is None:
            missing.append(r["url"])
        docs.append(_entry(r, s, min_hits))
    if backfill and missing:
        bf = start_backfill(missing)
    else:
        # texts cached but not scored by this lexicon version yet (past the request's budget): the readers score them
        # from the cache, without downloading anything
        local = texts_cached(missing) if missing else set()
        bf = start_backfill([u for u in missing if u in local], download=False) if local else backfill_state()
    pts = index_points(docs, window)
    scored = sum(1 for d in docs if d["scored"])
    status = "ready" if not missing else ("loading" if bf.get("state") == "running" else "partial")
    error = None
    if not rows:
        error = ("nenhum documento listado para o período / no document listed for the period"
                 + (f" — {'; '.join(f'{k}: {v}' for k, v in meta['errors'].items())}" if meta["errors"] else ""))
    return {
        "from": start.isoformat(), "to": end.isoformat(), "kinds": list(kinds), "window_days": window, "min_hits": min_hits,
        "index": pts, "documents": docs, "by_speaker": by_speaker(docs), "headline": headline(pts, min(today, end), window),
        "counts": {"listed": len(rows), "scored": scored, "in_index": len(pts), "pending": len(missing),
                   "no_signal": sum(1 for d in docs if d["scored"] and not d["in_index"])},
        "pending": len(missing), "status": status, "backfill": bf,
        "method": METHOD, "lexicon_version": lex.VERSION, "attribution": ATTRIBUTION,
        "source": SOURCE_LABEL, "source_url": SOURCE_URL, "ingested_at": meta["ingested_at"], "stale": meta["stale"],
        "errors": meta["errors"], "error": error, "fixture": config.MODE == "fixtures",
    }


# ------------------------------------------------------------------ handlers

def h_fedsent(q):
    """FEDS: Fed sentiment index — lexicon scores of FOMC statements, minutes, speeches and testimony, rolling index,
    documents and speakers.

    q: from= YYYY-MM-DD (default 2 years ago); to= YYYY-MM-DD (default today); kind= statement|minutes|speech|testimony|all
    (comma list allowed, default all); window= rolling window in days 7–730 (default 90); min_hits= matched cues a
    document needs to enter the index 1–50 (default 3); backfill= 1 downloads the documents not cached yet in the
    background (poll until status=ready)"""
    today = date.today()
    end = _day(q, "to", today)
    start = _day(q, "from", end - timedelta(days=DEFAULT_DAYS))
    if start > end:
        raise ValueError("from= depois de to= / from= after to=")
    if (end - start).days > MAX_DAYS:
        raise ValueError(f"período máximo de {MAX_DAYS} dias / the period is at most {MAX_DAYS} days")
    start = max(start, OLDEST)
    return build(start, end, _kinds(q), _int(q, "window", WINDOW, 7, 730), _int(q, "min_hits", MIN_HITS, 1, 50),
                 side_effect_query(q), today)


def kind_of(url: str) -> str:
    if "/pressreleases/" in url:
        return "statement"
    if "/fomcminutes" in url:
        return "minutes"
    return "testimony" if "/testimony/" in url else "speech"


def h_fedsent_doc(q):
    """FEDS: one Fed document scored sentence by sentence — matched phrases with offsets for highlighting.

    q: url= a federalreserve.gov statement, minutes, speech or testimony page (as listed by /api/econ/fedsent)"""
    url = fedfeeds.check_url(q.get("url") or "")
    doc, ingested, stale = fedfeeds.document(url)
    r = lex.score_blocks(doc.get("blocks") or [], 12)
    name, role = fedfeeds.split_speaker(doc.get("speaker_raw"))
    kind = kind_of(url)
    day = fedfeeds.url_day(url)
    return {"url": url, "kind": kind, "kind_label": KIND_LABEL[kind], "date": None if kind == "minutes" else day,
            "meeting": day if kind in ("statement", "minutes") else None, "date_text": doc.get("date_text"),
            "title": doc.get("title"), "speaker": name or ("FOMC" if kind in ("statement", "minutes") else None), "role": role,
            "location": doc.get("location"), "score": r["score"], "hawk": r["hawk"], "dove": r["dove"], "words": r["words"],
            "net_per_1000": r["net_per_1000"], "hits": r["hits"], "topics": r["topics"], "top_phrases": r["top_phrases"],
            "sentences": r["sentences"], "lexicon_version": lex.VERSION, "method": METHOD, "attribution": ATTRIBUTION,
            "source": SOURCE_LABEL, "ingested_at": ingested, "stale": stale}


def h_fedsent_lexicon(q):
    """FEDS: the lexicon itself — phrase rules, subjects, direction words, negators and modifier weights (method panel)."""
    return {**lex.describe(), "topics": lex.TOPICS, "method": METHOD}


# ------------------------------------------------------------------ BECO hub

HUB_BUDGET = 2.6                 # seconds the hub waits for its blocks; slower ones answer "loading" and keep warming
HUB_FEDS_DAYS = 365 + WINDOW     # FEDS documents the hub reads: BECO's 12-month chart with its rolling line complete
                                 # from the first day (also covers the headline: 90 days now and 3 months ago)
HUB_COUNTRIES = "US,BR,EU,UK,JP,CN,CA"
HUB_CAL_DAYS = 7
HUB_CAL_TTL = 20 * 60
HUB_CAL_KEY = "beco:cal:v2"
HUB_NOWCAST_TTL = 3 * 3600
HUB_MIN_COVERAGE = 0.5           # share of the NOWC factor's weight a month's indicators must carry to be the headline
DIRECTORY = [
    ("FEDS", ["Sentimento do Fed", "Fed sentiment"],
     ["Índice hawkish/dovish dos comunicados, atas, discursos e depoimentos do Fed, por documento e por dirigente.",
      "Hawkish/dovish index of Fed statements, minutes, speeches and testimony, by document and by official."]),
    ("WMA", ["Analisador de contribuições", "Contributions analyzer"],
     ["Quanto cada componente (grupos de preços, componentes do PIB) contribui para a variação do agregado.",
      "How much each component (price groups, GDP components) adds to the headline change."]),
    ("ECFC", ["Projeções econômicas", "Economic forecasts"],
     ["Projeções por país e ano, oficiais e de mercado, com a fronteira realizado/projetado.",
      "Forecasts by country and year, official and private, with the actual/forecast boundary."]),
    ("ECTR", ["Fluxos de comércio", "Trade flows"],
     ["Comércio bilateral, concentração de parceiros e fluxos de valor adicionado.",
      "Bilateral trade, partner concentration and value-added flows."]),
    ("CAL", ["Calendário econômico (ECO)", "Economic calendar (ECO)"],
     ["Divulgações e decisões por país com consenso, anterior e realizado.",
      "Releases and decisions by country with consensus, prior and actual."]),
    ("ECST", ["Estatísticas econômicas mundiais", "World economic statistics"],
     ["Indicadores por país em árvore de conceitos, com transformações e períodos.",
      "Indicators by country in a concept tree, with transformations and periods."]),
    ("SURP", ["Surpresas macro", "Macro surprises"],
     ["Realizado contra o consenso pré-divulgação, surpresa padronizada e reação dos ativos.",
      "Actual against the pre-release consensus, standardised surprise and asset reaction."]),
    ("WIRP", ["Trajetória implícita dos juros", "Implied policy-rate path"],
     ["Juros implícitos por reunião do Copom e do FOMC a partir das curvas de mercado.",
      "Implied rates per Copom and FOMC meeting from market curves."]),
    ("NOWC", ["Nowcast do IBC-Br", "IBC-Br nowcast"],
     ["Modelo de um fator para o IBC-Br do mês e o PIB do trimestre, com contribuições dos indicadores.",
      "One-factor model for this month's IBC-Br and the quarter's GDP, with indicator contributions."]),
    ("FOCUS", ["Expectativas de mercado (Focus/BCB)", "Market expectations (BCB Focus)"],
     ["Medianas da pesquisa Focus: IPCA, PIB, câmbio, Selic por reunião e histórico.",
      "Focus survey medians: IPCA, GDP, FX, Selic per meeting and history."]),
    ("INFL", ["Inflação — IPCA e CPI", "Inflation — IPCA and CPI"],
     ["IPCA por grupos com pesos e contribuições, núcleos, difusão e CPI dos EUA.",
      "IPCA by group with weights and contributions, cores, diffusion and US CPI."]),
    ("CENB", ["Bancos centrais — Copom e FOMC", "Central banks — Copom and FOMC"],
     ["Calendário, comunicados e atas do Copom e do FOMC para ler no próprio painel.",
      "Copom and FOMC calendar, statements and minutes, readable in the panel."]),
    ("CALC", ["Bancada macro (fórmulas sobre séries)", "Macro workbench (series formulas)"],
     ["Fórmulas sobre séries econômicas: variações, médias, acumulados e rebase.",
      "Formulas over economic series: changes, averages, accumulations and rebasing."]),
    ("VINT", ["Vintages e revisões de séries macro", "Macro series vintages and revisions"],
     ["Primeira divulgação contra o valor atual e as revisões de cada observação.",
      "First print against the current value and the revisions of each observation."]),
]


def _blk_fedsent(today: date, backfill: bool) -> dict:
    d = build(today - timedelta(days=HUB_FEDS_DAYS), today, fedfeeds.KINDS, WINDOW, MIN_HITS, backfill, today)
    h = d["headline"]
    return {"status": "ok" if h["value"] is not None else ("loading" if d["status"] == "loading" else "empty"),
            "fn": "FEDS", "label": ["Sentimento do Fed (PersonalBB)", "Fed sentiment (PersonalBB)"],
            "unit": ["−1 dovish … +1 hawkish", "−1 dovish … +1 hawkish"], "model": True, **h,
            "pending": d["pending"], "scored": d["counts"]["scored"],
            # the background download is still reading: the value may rest on a few documents and will change
            "building": d["status"] == "loading",
            "note": None if h["value"] is not None else
            ["documentos ainda não lidos: abra FEDS para baixá-los", "documents not read yet: open FEDS to download them"],
            "source": SOURCE_LABEL, "ingested_at": d["ingested_at"], "stale": d["stale"],
            "error": "; ".join(f"{k}: {v}" for k, v in d["errors"].items()) or None}


def _blk_nowcast_br() -> dict:
    def fetch():
        from . import nowcast
        r = nowcast.h_nowcast({})
        months = [{"month": n["month"], "mom": n["value"], "lo": n["lo"], "hi": n["hi"], "coverage": n.get("coverage"),
                   "missing": n.get("missing") or []} for n in r.get("nowcasts") or []]
        # headline: the latest month whose indicators carry at least half of the factor's weight (a month resting on
        # one indicator is shown in `months` but not as the headline)
        good = [m for m in months if (m["coverage"] or 0) >= HUB_MIN_COVERAGE]
        nc = good[-1] if good else (months[0] if months else None)
        qv = r.get("quarter") or {}
        gdp = qv.get("gdp") or {}
        weak = sorted(m["month"] for m in months if (m["coverage"] or 0) < HUB_MIN_COVERAGE)
        return {"last_print": r.get("last_print"), "month": nc and nc["month"], "mom": nc and nc["mom"],
                "lo": nc and nc["lo"], "hi": nc and nc["hi"], "coverage": nc and nc["coverage"], "months": months,
                "quarter": qv.get("quarter"), "qoq": qv.get("qoq"), "gdp_qoq": gdp.get("qoq"), "gdp_lo": gdp.get("lo"),
                "gdp_hi": gdp.get("hi"), "low_coverage_months": weak,
                "note": None if not weak else [f"nowcast de {', '.join(weak)} com menos de {HUB_MIN_COVERAGE:.0%} dos indicadores: frágil (o trimestre o inclui)",
                                               f"nowcast for {', '.join(weak)} rests on less than {HUB_MIN_COVERAGE:.0%} of the indicators: fragile (the quarter includes it)"],
                "errors": r.get("errors") or {}, "fixture": bool(r.get("fixture"))}
    data, ingested, stale = cached("beco:nowcast:br:v2", HUB_NOWCAST_TTL, fetch)
    return {"status": "ok" if data.get("mom") is not None else "empty", "fn": "NOWC",
            "label": ["Nowcast do IBC-Br (PersonalBB, modelo)", "IBC-Br nowcast (PersonalBB, model)"],
            "unit": ["% m/m, dessaz.", "% m/m, SA"], "model": True, **data,
            "source": "BCB SGS, CAGED, ONS, Comex Stat", "ingested_at": ingested, "stale": stale, "error": None}


def _blk_nowcast_us(today: date) -> dict:
    from .sources import fred
    obs, ingested, stale = fred.public_many(["GDPNOW"], start=(today - timedelta(days=800)).isoformat())
    pts = obs.get("GDPNOW") or []
    if not pts:
        raise SourceError(fred.SOURCE, "GDPNOW sem observações / GDPNOW without observations")
    d, v = pts[-1]
    q = f"{d[:4]}Q{(int(d[5:7]) - 1) // 3 + 1}"
    prev = pts[-2] if len(pts) > 1 else None
    return {"status": "ok", "fn": None, "id": "FRED:GDPNOW",
            "label": ["GDPNow do Fed de Atlanta (modelo de terceiros)", "Atlanta Fed GDPNow (third-party model)"],
            "unit": ["% a.a. dessaz. (PIB real)", "% SAAR (real GDP)"], "model": True, "quarter": q, "value": v,
            "prev_quarter": prev and {"quarter": f"{prev[0][:4]}Q{(int(prev[0][5:7]) - 1) // 3 + 1}", "value": prev[1]},
            "source": "Federal Reserve Bank of Atlanta via FRED", "url": "https://fred.stlouisfed.org/series/GDPNOW",
            "ingested_at": ingested, "stale": stale, "error": None}


CAL_KEYS = ("id", "at", "date", "time_known", "country", "title", "importance", "kind", "ref", "consensus", "prior",
            "source", "cmd", "url")


def _blk_calendar(today: date, now_utc: str) -> dict:
    def fetch():
        from . import econcal
        r = econcal.h_calendar({"from": today.isoformat(), "to": (today + timedelta(days=HUB_CAL_DAYS)).isoformat(),
                                "region": "GLOBAL", "countries": HUB_COUNTRIES})
        ev = [{k: e.get(k) for k in CAL_KEYS} for e in r.get("events") or [] if (e.get("importance") or 0) >= 3]
        errs = {k: v.get("error") for k, v in (r.get("sources") or {}).items() if isinstance(v, dict) and v.get("error")}
        return {"day": today.isoformat(), "events": ev, "errors": errs}
    # one fixed key (a key per day left a dead row each day); a copy from another day is refetched at once
    data, ingested, stale = cached(HUB_CAL_KEY, HUB_CAL_TTL, fetch)
    if data.get("day") != today.isoformat():
        data, ingested, stale = cached(HUB_CAL_KEY, 0, fetch)
    up = [e for e in data["events"] if (e.get("at") or (e.get("date") or "") + "T23:59:59Z") >= now_utc]
    up.sort(key=lambda e: e.get("at") or (e.get("date") or "") + "T23:59:59Z")
    return {"status": "ok" if up else "empty", "fn": "CAL", "label": ["Próximas divulgações de alta relevância",
                                                                       "Upcoming high-relevance releases"],
            "days": HUB_CAL_DAYS, "countries": HUB_COUNTRIES.split(","), "events": up[:25], "n": len(up),
            "source": "PersonalBB CAL (IBGE, BCB, Federal Reserve, TradingView, ForexFactory)", "ingested_at": ingested,
            "stale": stale, "error": "; ".join(f"{k}: {v}" for k, v in data["errors"].items()) or None}


SURP_KEYS = ("indicator", "country", "title_pt", "title_en", "date", "release_at", "ref", "importance", "actual",
             "actual_unit", "prior", "s", "z", "n_prev")


def _blk_surprises() -> dict:
    from . import surprise
    r = surprise.h_overview({"days": "30"})
    rows = []
    for x in (r.get("recent") or [])[:12]:
        c = x.get("consensus") or {}
        rows.append({**{k: x.get(k) for k in SURP_KEYS}, "consensus": c.get("value"), "consensus_source": c.get("source")})
    cap = r.get("capture") or {}
    return {"status": "ok" if rows else "empty", "fn": "SURP", "label": ["Surpresas recentes", "Recent surprises"],
            "rows": rows, "formula": [r.get("formula"), r.get("formula_en")], "capture_start": cap.get("start"),
            "note": None if rows else ["sem surpresas registradas nos últimos 30 dias (a captura roda com o app aberto)",
                                        "no surprises recorded in the last 30 days (capture runs while the app is open)"],
            "source": "PersonalBB SURP", "error": None}


def _blk_recession(fn) -> dict:
    r = fn("USA") or {}
    return {"label": ["Probabilidade de recessão — EUA", "Recession probability — US"], "unit": ["%", "%"], **r,
            "fn": "ECFC", "country": "US", "model": r.get("kind") == "model",
            "status": "ok" if r.get("value") is not None else "empty", "error": r.get("error")}


def _recession_helper():
    """ECFC's recession probability (ecfc.recession_prob(ecfc.resolve(country)) -> {value %, kind model|survey|market,
    horizon, source, definition, alternatives}) when that module exposes it; None otherwise (the block is omitted)."""
    try:
        from . import ecfc
    except Exception:  # noqa: BLE001 — the hub never fails because a sibling module does
        return None
    fn, res = getattr(ecfc, "recession_prob", None), getattr(ecfc, "resolve", None)
    if callable(fn) and callable(res):
        return lambda country: fn(res(country))
    return None


_hub_jobs: dict[str, threading.Thread] = {}
_hub_lock = threading.Lock()


def _run_blocks(blocks: dict, budget: float) -> dict:
    """Run each block in its own thread; wait up to `budget` seconds in all. A block still running answers
    {"status": "loading"} and goes on warming its caches (one thread per block at a time)."""
    results: dict[str, dict] = {}
    done: dict[str, threading.Event] = {}

    def runner(name, fn, ev):
        try:
            results[name] = fn()
        except Exception as e:  # noqa: BLE001 — each block carries its own error
            results[name] = {"status": "error", "error": str(e)[:300] or type(e).__name__}
        finally:
            ev.set()
            with _hub_lock:
                _hub_jobs.pop(name, None)
            store.close()

    for name, fn in blocks.items():
        with _hub_lock:
            if name in _hub_jobs and _hub_jobs[name].is_alive():
                continue
            ev = threading.Event()
            t = threading.Thread(target=runner, args=(name, fn, ev), name=f"beco-{name}", daemon=True)
            _hub_jobs[name] = t
            done[name] = ev
        t.start()
    deadline = time.monotonic() + budget
    for name, ev in done.items():
        ev.wait(max(0.0, deadline - time.monotonic()))
    return {name: results.get(name) or {"status": "loading", "error": None} for name in blocks}


def h_beco(q):
    """BECO: PersonalBB Economics hub — latest in-house indicators (Fed sentiment, IBC-Br nowcast), the Atlanta Fed
    GDPNow, the next 7 days' high-relevance releases, recent surprises and the economics function directory. Each
    block has its own status and error; a slow one answers status=loading and is ready on the next call.

    q: backfill= 1 also starts the FEDS document download for the hub's window (default: read what is cached)"""
    today = date.today()
    now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    bf = side_effect_query(q)
    blocks = {
        "fedsent": lambda: _blk_fedsent(today, bf),
        "nowcast_br": _blk_nowcast_br,
        "nowcast_us": lambda: _blk_nowcast_us(today),
        "calendar": lambda: _blk_calendar(today, now_utc),
        "surprises": _blk_surprises,
    }
    rec = _recession_helper()
    if rec is not None:
        blocks["recession"] = lambda: _blk_recession(rec)
    got = _run_blocks(blocks, HUB_BUDGET)
    indicators = [got["fedsent"], got["nowcast_br"], got["nowcast_us"]] + ([got["recession"]] if "recession" in got else [])
    return {
        "title": ["PersonalBB Economics", "PersonalBB Economics"], "today": today.isoformat(), "generated_at": now_iso(),
        "indicators": indicators, "fedsent": got["fedsent"], "nowcast_br": got["nowcast_br"], "nowcast_us": got["nowcast_us"],
        **({"recession": got["recession"]} if "recession" in got else {}),
        "calendar": got["calendar"], "surprises": got["surprises"],
        "directory": [{"fn": fn, "title": t, "what": w} for fn, t, w in DIRECTORY],
        "attribution": ["Calculado pelo PersonalBB; cada bloco cita a sua fonte", "Computed by PersonalBB; each block names its source"],
        "loading": [k for k, v in got.items() if (v or {}).get("status") == "loading"],
        "fixture": config.MODE == "fixtures",
    }


ROUTES_GET = [
    (r"^/api/econ/fedsent$", h_fedsent),
    (r"^/api/econ/fedsent/doc$", h_fedsent_doc),
    (r"^/api/econ/fedsent/lexicon$", h_fedsent_lexicon),
    (r"^/api/econ/beco$", h_beco),
]
