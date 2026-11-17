"""PHEME — a sentiment score per ticker over time, from the headlines and leads of the NEWS Brazil feed, by lexicon
(no AI). Reads what newsfeed.py stored (news_item: on-topic items with at least one ticker tag) and keeps every scored
item in its own tables, so the series outlives the feed's 60-day rotation; the one network call is the CHART daily bars
of the ticker on the detail route (app.h_prices through newssignals, cached 10 min).

Scoring one item (lexicon LEX_VERSION, data at the top of this module)
  text     title and lead (≤ 300 chars, the feed's own), accent-folded and lower-cased, split into [a-z0-9] tokens
           ("n't" → "not"; "preço-alvo" → "preco alvo"). Portuguese and English terms live in one table: they do not
           collide once folded.
  match    greedy, longest phrase first (up to 4 tokens); a token belongs to at most one term, so "recuperação judicial"
           (−3) is never also "recuperação" (+1).
  weight   w ∈ [−3, 3] per term (POSITIVE / NEGATIVE below).
  move     price- and direction-words (sobe, cai, alta, queda, surge, falls…) are "moves". A move with an inverse
           subject within 3 tokens before or after it — juros, Selic, inflação, desemprego, custos, dívida, rates,
           inflation, costs, debt… — flips sign: "Selic cai" and "queda da inflação" read positive, "inflação sobe"
           negative. Only moves flip; "prejuízo" stays negative whatever is near it.
  negation a negator (não, nem, sem, nunca, jamais, not, never, without — not English "no", which is Portuguese
           "in the") within the 3 tokens before the term multiplies it by NEG_FACTOR = −0.75 ("não cai" is mildly
           positive, not as positive as "sobe").
  degree   a booster (muito, forte, expressiva, sharply, record…) in the 2 tokens before or the 1 token after the term
           multiplies it by 1.5; a damper (leve, ligeira, slightly, modest…) by 0.5. Tokens already used by a term are
           not read as modifiers.
  item     raw = Σ title terms + SUMMARY_WEIGHT (0.5) × Σ lead terms (math.fsum)
           score = raw / √(raw² + ALPHA), ALPHA = 8 — in (−1, 1): one +1 term ≈ +0.33, one +2 ≈ +0.58, one +3 ≈ +0.73.
           No term → score 0 with no hits (a neutral headline, not a missing one). Every matched term is kept (term,
           base weight, final contribution, negated / boosted / damped / flipped, title or lead) so the screen shows why.
  Deliberately unscored (UNSCORED, and tested): words whose direction depends on what follows or that are routine
           announcements — lucro, dividendos, resultado, aumento, redução, aquisição, fusão, dívida, risco, dólar,
           acordo, processo, guidance, profit, fine… A reported profit is a number, not a direction.

Series per ticker (company code: PETR = PETR3 + PETR4, classes merged as NSIG does)
  day      the Brasília calendar date (UTC−3) of publication (collection when the feed has no date).
  daily    n = items, mean = mean score, pos / neg = share of items with score ≥ +POS_T / ≤ −POS_T (0.10).
  level_w  item-weighted mean over the w days ending on d (w = 7, 30): Σ scores ÷ Σ n; None with fewer than
           MIN_ITEMS (3) items or when the window starts before the archive's first day.
  change_w level_w(d) − level_w(d − w): against the previous, non-overlapping window.
  history  the archive's first day (any ticker) bounds every series: days before it have no count (None), days after
           it with no item have n = 0 and mean None.

Relation with the price (detail route; CHART daily bars, total-return adjusted close)
  same day   Pearson r between the daily mean score of session day d and the return of session d (close d−1 → d).
             News published during the session follows the move as often as it precedes it: co-movement.
  next day   Pearson r between the daily mean score of session day d and the return of the next session.
  Shown with n (pairs) and the ±2/√n band within which r is indistinguishable from zero; None under MIN_PAIRS (20).
  Never a forecast: one ticker, a few months, no out-of-sample test.

Limits (said on screen): headlines and leads only, one score per item for every ticker tagged in it ("Petrobras sobe,
Vale cai" counts the same for both), the feed's dictionary tagging decides which items belong to a ticker, a lexicon
misses irony, context and novelty, and the history starts the first time PHEME (or sync) ran, plus the ≤ 60 days the
feed still held then.

The pure functions below (tokenize … pearson) take plain lists / strings / numbers and are the reference of a Rust twin.
"""

import json
import math
import re
import threading
import time
import unicodedata
from datetime import date, datetime, timedelta, timezone

from . import newsfeed, store
from .net import now_iso

LEX_VERSION = "pheme-1"
ALPHA = 8.0
SUMMARY_WEIGHT = 0.5
NEG_FACTOR = -0.75
BOOST = 1.5
DAMP = 0.5
NEG_WINDOW = 3
SUBJECT_WINDOW = 3
POS_T = 0.10
MIN_ITEMS = 3
MIN_PAIRS = 20
WINDOWS = (7, 30)
DAYS_DEFAULT = 90
MAX_TICKERS = 40
ITEMS_SHOWN = 60
SYNC_EVERY = 60.0  # seconds between two syncs of the archive with the feed
BRT = timezone(timedelta(hours=-3))
SYMBOL_RX = re.compile(r"^([A-Z]{4})(\d{1,2})$")

# ------------------------------------------------------------------ the lexicon (data)
# "term": weight. Terms are folded (no accents, lower case); a space separates the tokens of a phrase. Moves (MOVES_*)
# flip sign next to an inverse subject; the other terms never flip.

MOVES_UP = {
    # pt
    "dispara": 2.5, "disparam": 2.5, "disparou": 2.5, "disparada": 2.5, "salta": 2.0, "saltam": 2.0, "saltou": 2.0,
    "sobe": 1.5, "sobem": 1.5, "subiu": 1.5, "subiram": 1.5, "avanca": 1.2, "avancam": 1.2, "avancou": 1.2,
    "valoriza": 1.2, "valorizam": 1.2, "valorizou": 1.2, "valorizacao": 1.2, "alta": 1.0, "em alta": 1.5,
    "renova maxima": 1.5, "maxima historica": 1.5, "cresce": 1.0, "crescem": 1.0, "cresceu": 1.0,
    # en
    "surge": 2.5, "surges": 2.5, "surged": 2.5, "soar": 2.5, "soars": 2.5, "soared": 2.5, "jump": 2.0, "jumps": 2.0,
    "jumped": 2.0, "rally": 2.0, "rallies": 2.0, "rallied": 2.0, "rise": 1.2, "rises": 1.2, "rose": 1.2, "climb": 1.2,
    "climbs": 1.2, "climbed": 1.2, "gains": 1.2, "gained": 1.2, "record high": 1.5,
}
MOVES_DOWN = {
    # pt
    "despenca": -2.5, "despencam": -2.5, "despencou": -2.5, "desaba": -2.5, "desabam": -2.5, "desabou": -2.5,
    "tomba": -2.0, "tombam": -2.0, "tombou": -2.0, "cai": -1.5, "caem": -1.5, "caiu": -1.5, "cairam": -1.5,
    "recua": -1.2, "recuam": -1.2, "recuou": -1.2, "desvaloriza": -1.2, "desvalorizam": -1.2, "desvalorizou": -1.2,
    "desvalorizacao": -1.2, "queda": -1.2, "baixa": -1.0, "em baixa": -1.5, "renova minima": -1.5, "minima historica": -1.5,
    "encolhe": -1.0, "encolheu": -1.0,
    # en
    "plunge": -2.5, "plunges": -2.5, "plunged": -2.5, "plummet": -2.5, "plummets": -2.5, "plummeted": -2.5,
    "tumble": -2.0, "tumbles": -2.0, "tumbled": -2.0, "crash": -2.5, "crashes": -2.5, "crashed": -2.5, "sink": -2.0,
    "sinks": -2.0, "sank": -2.0, "fall": -1.5, "falls": -1.5, "fell": -1.5, "drop": -1.5, "drops": -1.5,
    "dropped": -1.5, "slide": -1.5, "slides": -1.5, "slid": -1.5, "decline": -1.2, "declines": -1.2, "declined": -1.2,
    "record low": -1.5,
}
POSITIVE = {
    # pt
    "lucro recorde": 2.5, "receita recorde": 2.0, "resultado recorde": 2.0, "acima do esperado": 2.0,
    "acima das expectativas": 2.0, "acima das estimativas": 2.0, "supera expectativas": 2.0, "supera as expectativas": 2.0,
    "supera estimativas": 2.0, "supera": 1.2, "superou": 1.2, "superam": 1.2, "eleva recomendacao": 2.0,
    "eleva preco alvo": 1.5, "aumenta preco alvo": 1.5, "recomendacao de compra": 1.5, "dividendos extraordinarios": 2.0,
    "recompra de acoes": 1.5, "aprova recompra": 1.5, "eleva rating": 2.0, "eleva nota": 2.0, "grau de investimento": 2.0,
    "otimista": 1.5, "otimistas": 1.5, "otimismo": 1.5, "forte demanda": 1.5, "melhora": 1.2, "melhoram": 1.2,
    "melhorou": 1.2, "recuperacao": 1.0, "positivo": 1.0, "positiva": 1.0, "positivos": 1.0, "positivas": 1.0,
    "ganho": 1.0, "ganhos": 1.0, "impulsiona": 1.2, "impulsionam": 1.2, "impulsionado": 1.2, "solido": 1.0,
    "solida": 1.0, "solidos": 1.0, "solidas": 1.0, "robusto": 1.2, "robusta": 1.2, "crescimento": 0.8, "expansao": 0.8,
    "desalavancagem": 1.0, "beneficia": 1.0, "favoravel": 1.0,
    # en
    "record profit": 2.5, "record revenue": 2.0, "record earnings": 2.5, "beats estimates": 2.0, "beat estimates": 2.0,
    "tops estimates": 2.0, "above expectations": 2.0, "above estimates": 2.0, "upgrade": 2.0, "upgrades": 2.0,
    "upgraded": 2.0, "raises guidance": 2.0, "raises dividend": 2.0, "buyback": 1.5, "investment grade": 2.0,
    "outperform": 1.5, "bullish": 1.5, "strong demand": 1.5, "improve": 1.2, "improves": 1.2, "improved": 1.2,
    "recovery": 1.0, "positive": 1.0, "growth": 0.8, "boost": 1.2, "boosts": 1.2, "upbeat": 1.5,
}
NEGATIVE = {
    # pt
    "prejuizo": -2.0, "prejuizos": -2.0, "abaixo do esperado": -2.0, "abaixo das expectativas": -2.0,
    "abaixo das estimativas": -2.0, "frustra": -2.0, "frustram": -2.0, "frustrou": -2.0, "decepciona": -2.0,
    "decepcionam": -2.0, "decepcionou": -2.0, "decepcionante": -2.0, "rebaixa": -2.0, "rebaixou": -2.0,
    "rebaixamento": -2.0, "corta recomendacao": -2.0, "reduz preco alvo": -1.5, "corta preco alvo": -1.5,
    "recomendacao de venda": -1.5, "corta dividendo": -2.0, "corta dividendos": -2.0, "recuperacao judicial": -3.0,
    "falencia": -3.0, "calote": -2.5, "investigacao": -1.5, "investigada": -1.5, "investigado": -1.5, "fraude": -3.0,
    "multa": -1.5, "multada": -1.5, "multado": -1.5, "rombo": -2.5, "baixa contabil": -2.0, "pessimista": -1.5,
    "pessimistas": -1.5, "pessimismo": -1.5, "piora": -1.2, "pioram": -1.2, "piorou": -1.2, "negativo": -1.0,
    "negativa": -1.0, "negativos": -1.0, "negativas": -1.0, "perda": -1.2, "perdas": -1.2, "crise": -1.5,
    "pressiona": -1.0, "pressionam": -1.0, "pressionado": -1.0, "pressionada": -1.0, "fraco": -1.2, "fraca": -1.2,
    "fracos": -1.2, "fracas": -1.2, "rebaixada": -2.0, "rebaixado": -2.0, "greve": -1.2, "acidente": -1.5,
    "vazamento": -1.5, "suspende": -1.0, "suspensao": -1.0,
    # en
    "loss": -1.5, "losses": -1.5, "misses estimates": -2.0, "missed estimates": -2.0, "miss": -1.5, "misses": -1.5,
    "below expectations": -2.0, "below estimates": -2.0, "downgrade": -2.0, "downgrades": -2.0, "downgraded": -2.0,
    "cuts guidance": -2.0, "lowers guidance": -2.0, "cuts dividend": -2.0, "profit warning": -2.5, "bankruptcy": -3.0,
    "default": -2.5, "fraud": -3.0, "probe": -1.5, "investigation": -1.5, "lawsuit": -1.2, "fined": -1.5,
    "underperform": -1.5, "bearish": -1.5, "weak": -1.2, "weaker": -1.2, "worse": -1.2, "negative": -1.0,
    "crisis": -1.5, "strike": -1.2,
}
# Subjects whose rise is bad news and whose fall is good news: a move near one of them flips sign.
INVERSE_SUBJECTS = frozenset((
    "juros", "selic", "inflacao", "ipca", "igp", "desemprego", "custo", "custos", "divida", "dividas", "endividamento",
    "alavancagem", "inadimplencia", "rates", "yields", "inflation", "unemployment", "cost", "costs", "debt", "leverage",
))
# English "no" is left out: in Portuguese "no" means "in the" ("cai no trimestre") and would negate half the feed.
NEGATORS = frozenset(("nao", "nem", "sem", "nunca", "jamais", "not", "never", "without"))
BOOSTERS = frozenset(("muito", "forte", "fortes", "fortemente", "bastante", "expressivo", "expressiva", "acentuado",
                      "acentuada", "intenso", "intensa", "enorme", "recorde", "very", "sharply", "sharp", "strongly",
                      "significantly", "steep", "steeply", "huge", "massive", "record"))
DAMPERS = frozenset(("leve", "levemente", "ligeiro", "ligeira", "ligeiramente", "pouco", "discreto", "discreta",
                     "marginal", "marginalmente", "modesto", "modesta", "slightly", "slight", "modest", "modestly",
                     "marginally"))
# Kept out on purpose (tests assert they score 0): direction depends on what follows, or routine announcements.
UNSCORED = ("lucro", "lucros", "dividendos", "resultado", "balanco", "aumento", "reducao", "aquisicao", "fusao",
            "divida", "risco", "volatilidade", "dolar", "acordo", "processo", "guidance", "profit", "earnings", "fine",
            "deal", "risk", "corte")


def _build() -> tuple[dict[tuple[str, ...], tuple[float, bool]], int]:
    lex: dict[tuple[str, ...], tuple[float, bool]] = {}
    for table, move in ((POSITIVE, False), (NEGATIVE, False), (MOVES_UP, True), (MOVES_DOWN, True)):
        for term, w in table.items():
            lex[tuple(term.split())] = (float(w), move)
    return lex, max(len(k) for k in lex)


LEX, MAX_PHRASE = _build()


# ------------------------------------------------------------------ pure kernels (Rust twin reference)

def tokenize(text: str) -> list[str]:
    """Accent-folded, lower-cased [a-z0-9] tokens; "n't" → "not"."""
    s = unicodedata.normalize("NFD", text or "")
    s = "".join(c for c in s if not 0x300 <= ord(c) <= 0x36F).lower()
    s = re.sub(r"n['’]t\b", " not", s)
    return re.findall(r"[a-z0-9]+", s)


def score_tokens(tokens: list[str]) -> tuple[float, list[tuple[int, int, float, float, bool, int, bool]]]:
    """Σ of the matched terms of one token list, and the hits as (start, end, base weight, contribution, negated,
    degree −1 damped / 0 / +1 boosted, flipped by an inverse subject). Rules in the module docstring."""
    n = len(tokens)
    spans: list[tuple[int, int, float, bool]] = []
    used = [False] * n
    i = 0
    while i < n:
        for L in range(min(MAX_PHRASE, n - i), 0, -1):
            hit = LEX.get(tuple(tokens[i:i + L]))
            if hit is not None:
                spans.append((i, i + L, hit[0], hit[1]))
                for k in range(i, i + L):
                    used[k] = True
                i += L
                break
        else:
            i += 1
    hits = []
    parts = []
    for a, b, w, move in spans:
        neg = any(not used[k] and tokens[k] in NEGATORS for k in range(max(0, a - NEG_WINDOW), a))
        near = [k for k in list(range(max(0, a - 2), a)) + list(range(b, min(n, b + 1))) if not used[k]]
        degree = 1 if any(tokens[k] in BOOSTERS for k in near) else -1 if any(tokens[k] in DAMPERS for k in near) else 0
        flip = move and any(tokens[k] in INVERSE_SUBJECTS
                            for k in list(range(max(0, a - SUBJECT_WINDOW), a)) + list(range(b, min(n, b + SUBJECT_WINDOW))))
        c = w * (BOOST if degree > 0 else DAMP if degree < 0 else 1.0)
        if flip:
            c = -c
        if neg:
            c *= NEG_FACTOR
        parts.append(c)
        hits.append((a, b, w, c, neg, degree, flip))
    return math.fsum(parts), hits


def squash(raw: float) -> float:
    """raw → (−1, 1): raw / √(raw² + ALPHA)."""
    return raw / math.sqrt(raw * raw + ALPHA) if raw else 0.0


def daily_aggregate(day_idx: list[int], scores: list[float], n_days: int, pos_t: float = POS_T
                    ) -> tuple[list[float], list[int], list[int], list[int]]:
    """Per day 0…n_days−1: (Σ score, n, n with score ≥ pos_t, n with score ≤ −pos_t). Items outside are ignored."""
    parts: list[list[float]] = [[] for _ in range(n_days)]
    cnt, npos, nneg = [0] * n_days, [0] * n_days, [0] * n_days
    for d, s in zip(day_idx, scores):
        if 0 <= d < n_days:
            parts[d].append(s)
            cnt[d] += 1
            if s >= pos_t:
                npos[d] += 1
            elif s <= -pos_t:
                nneg[d] += 1
    return [math.fsum(p) for p in parts], cnt, npos, nneg


def rolling_level(sums: list[float], counts: list[int], w: int, min_n: int = MIN_ITEMS) -> list[float | None]:
    """Item-weighted mean over the w days ending on each day; None for the first w−1 days (window before the
    archive) and with fewer than min_n items."""
    out: list[float | None] = []
    for d in range(len(sums)):
        if d < w - 1:
            out.append(None)
            continue
        n = sum(counts[d - w + 1:d + 1])
        out.append(math.fsum(sums[d - w + 1:d + 1]) / n if n >= min_n else None)
    return out


def window_change(level: list[float | None], w: int) -> list[float | None]:
    """level[d] − level[d − w] (None when either is missing)."""
    return [level[d] - level[d - w] if d >= w and level[d] is not None and level[d - w] is not None else None
            for d in range(len(level))]


def pearson(xs: list[float | None], ys: list[float | None]) -> tuple[float | None, int]:
    """(r, n) over the pairs where both are present; r None when n < 3 or a side has no variance."""
    pairs = [(x, y) for x, y in zip(xs, ys) if x is not None and y is not None]
    n = len(pairs)
    if n < 3:
        return None, n
    mx = math.fsum(p[0] for p in pairs) / n
    my = math.fsum(p[1] for p in pairs) / n
    sxy = math.fsum((x - mx) * (y - my) for x, y in pairs)
    sxx = math.fsum((x - mx) ** 2 for x, _ in pairs)
    syy = math.fsum((y - my) ** 2 for _, y in pairs)
    if sxx <= 0 or syy <= 0:
        return None, n
    return max(-1.0, min(1.0, sxy / math.sqrt(sxx * syy))), n


# ------------------------------------------------------------------ one item (dict assembly)

def score_item(title: str, summary: str | None) -> dict:
    """{score, raw, pos, neg, hits: [{term, w, c, neg, deg, flip, in}]} of one headline and its lead."""
    out_hits, raws, pos, neg = [], [], [], []
    for where, text, k in (("title", title, 1.0), ("lead", summary, SUMMARY_WEIGHT)):
        toks = tokenize(text or "")
        if not toks:
            continue
        raw, hits = score_tokens(toks)
        raws.append(k * raw)
        for a, b, w, c, ng, deg, flip in hits:
            (pos if c > 0 else neg).append(k * c)
            out_hits.append({"term": " ".join(toks[a:b]), "w": w, "c": round(k * c, 3), "neg": ng, "deg": deg,
                             "flip": flip, "in": where})
    raw = math.fsum(raws)
    return {"score": round(squash(raw), 4), "raw": round(raw, 4), "pos": round(math.fsum(pos), 3),
            "neg": round(math.fsum(neg), 3), "hits": out_hits}


# ------------------------------------------------------------------ the archive

SCHEMA = """
CREATE TABLE IF NOT EXISTS sentiment_item (
  key TEXT PRIMARY KEY,          -- newsfeed's news_item.key
  source TEXT NOT NULL, title TEXT NOT NULL, summary TEXT, url TEXT,
  at TEXT NOT NULL,              -- UTC ISO: published_at, else collected_at
  day TEXT NOT NULL,             -- Brasília date of `at`
  tickers TEXT NOT NULL,         -- JSON list as tagged by the feed
  score REAL NOT NULL, raw REAL NOT NULL, pos REAL NOT NULL, neg REAL NOT NULL,
  hits TEXT NOT NULL,            -- JSON list of matched terms
  lex TEXT NOT NULL,             -- LEX_VERSION that scored it
  scored_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_sentiment_item_day ON sentiment_item(day);
CREATE TABLE IF NOT EXISTS sentiment_tag (
  code TEXT NOT NULL,            -- company code (PETR), classes merged
  key TEXT NOT NULL,
  PRIMARY KEY (code, key)
);
CREATE INDEX IF NOT EXISTS ix_sentiment_tag_key ON sentiment_tag(key);
"""

_tls = threading.local()
_lock = threading.Lock()
_last_sync = {"at": 0.0}


def _db():
    conn = store.db()
    if getattr(_tls, "conn", None) is not conn:
        conn.executescript(SCHEMA)
        _tls.conn = conn
    return conn


def code_of(ticker: str) -> str:
    t = (ticker or "").upper()
    m = SYMBOL_RX.match(t)
    return m.group(1) if m else t


def _epoch(iso: str | None) -> float | None:
    if not iso:
        return None
    try:
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except ValueError:
        return None
    return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).timestamp()


def day_of(iso: str) -> str | None:
    e = _epoch(iso)
    return datetime.fromtimestamp(e, BRT).date().isoformat() if e is not None else None


def _row(key, source, title, summary, url, at, tickers_json) -> tuple | None:
    day = day_of(at)
    if day is None:
        return None
    s = score_item(title, summary)
    return (key, source, title, summary, url, at, day, tickers_json, s["score"], s["raw"], s["pos"], s["neg"],
            json.dumps(s["hits"], ensure_ascii=False), LEX_VERSION, now_iso())


def _write(conn, rows: list[tuple]) -> None:
    conn.executemany("INSERT OR REPLACE INTO sentiment_item VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    for r in rows:
        conn.execute("DELETE FROM sentiment_tag WHERE key = ?", (r[0],))
        codes = {code_of(t) for t in json.loads(r[7]) if t}
        conn.executemany("INSERT OR IGNORE INTO sentiment_tag(code, key) VALUES (?,?)", [(c, r[0]) for c in codes])


def sync(force: bool = False) -> dict:
    """Bring the archive up to date with the feed: score new ticker-tagged on-topic items, re-tag items whose tickers
    the feed changed, drop items the feed now calls off-topic or untagged, rescore own rows of an older lexicon.
    Items that left the feed stay. Throttled to once per SYNC_EVERY seconds unless forced."""
    with _lock:
        if not force and time.time() - _last_sync["at"] < SYNC_EVERY:
            return {"skipped": True}
        conn = _db()
        newsfeed._db()
        mine = {r["key"]: (r["tickers"], r["lex"]) for r in store.rows("SELECT key, tickers, lex FROM sentiment_item")}
        new, gone, todo = [], [], []
        in_feed = set()
        for r in store.rows("SELECT key, tickers, off_topic FROM news_item"):  # light pass; full rows only for the work
            k = r["key"]
            in_feed.add(k)
            if r["off_topic"] is not None or (r["tickers"] or "[]") == "[]":
                if k in mine:
                    gone.append(k)
                continue
            have = mine.get(k)
            if not (have and have[0] == r["tickers"] and have[1] == LEX_VERSION):
                todo.append(k)
        for i in range(0, len(todo), 500):
            chunk = todo[i:i + 500]
            for r in store.rows("SELECT key, source, title, summary, url, published_at, collected_at, tickers FROM news_item "
                                f"WHERE key IN ({','.join('?' * len(chunk))})", chunk):
                row = _row(r["key"], r["source"], r["title"], r["summary"], r["url"], r["published_at"] or r["collected_at"],
                           r["tickers"])
                if row:
                    new.append(row)
        stale = [r for r in store.rows("SELECT key, source, title, summary, url, at, tickers FROM sentiment_item WHERE lex != ?",
                                       (LEX_VERSION,)) if r["key"] not in in_feed]
        for r in stale:
            row = _row(r["key"], r["source"], r["title"], r["summary"], r["url"], r["at"], r["tickers"])
            if row:
                new.append(row)
        _write(conn, new)
        for k in gone:
            conn.execute("DELETE FROM sentiment_item WHERE key = ?", (k,))
            conn.execute("DELETE FROM sentiment_tag WHERE key = ?", (k,))
        conn.commit()
        _last_sync["at"] = time.time()
        return {"scored": len(new), "removed": len(gone)}


def archive_start() -> str | None:
    r = store.rows("SELECT MIN(day) AS d FROM sentiment_item")
    return r[0]["d"] if r and r[0]["d"] else None


def _enabled_sources() -> set[str]:
    state = newsfeed._state()
    return {s[0] for s in newsfeed.SOURCES if state.get(s[0], {}).get("enabled", 1)}


def load_items(code: str, since_day: str) -> list[dict]:
    """Archived items of one company code from since_day (Brasília date), oldest first, enabled NEWS sources only."""
    _db()
    ok = _enabled_sources()
    rows = store.rows("SELECT i.* FROM sentiment_item i JOIN sentiment_tag g ON g.key = i.key WHERE g.code = ? AND i.day >= ? "
                      "ORDER BY i.at", (code, since_day))
    return [r for r in rows if r["source"] in ok]


# ------------------------------------------------------------------ series and relation (assembly)

def _ord(day: str) -> int:
    return date.fromisoformat(day).toordinal()


def series(items: list[dict], first_day: str, last_day: str) -> dict:
    """Daily columns from first_day to last_day (inclusive) with the 7- and 30-day levels and their changes."""
    d0, d1 = _ord(first_day), _ord(last_day)
    n_days = max(0, d1 - d0 + 1)
    sums, cnt, npos, nneg = daily_aggregate([_ord(r["day"]) - d0 for r in items], [r["score"] for r in items], n_days)
    out = {"dates": [date.fromordinal(d0 + i).isoformat() for i in range(n_days)], "n": cnt,
           "mean": [sums[i] / cnt[i] if cnt[i] else None for i in range(n_days)],
           "pos": [npos[i] / cnt[i] if cnt[i] else None for i in range(n_days)],
           "neg": [nneg[i] / cnt[i] if cnt[i] else None for i in range(n_days)],
           "_sums": sums, "_npos": npos, "_nneg": nneg}
    for w in WINDOWS:
        lv = rolling_level(sums, cnt, w)
        out[f"roll{w}"] = lv
        out[f"chg{w}"] = window_change(lv, w)
    return out


def now_block(s: dict) -> dict:
    """The latest day's levels, changes, counts and positive / negative shares over each window."""
    if not s["dates"]:
        return {f"{k}{w}": None for w in WINDOWS for k in ("level", "change", "n", "pos", "neg")}
    out = {}
    for w in WINDOWS:
        n = sum(s["n"][-w:])
        out[f"level{w}"] = s[f"roll{w}"][-1]
        out[f"change{w}"] = s[f"chg{w}"][-1]
        out[f"n{w}"] = n
        out[f"pos{w}"] = sum(s["_npos"][-w:]) / n if n else None
        out[f"neg{w}"] = sum(s["_nneg"][-w:]) / n if n else None
    return out


def relation(dates: list[str], mean: list[float | None], sessions: list[str], rets: list[float | None]) -> dict:
    """Same-day and next-session correlation of the daily mean score with the return (module docstring)."""
    by_day = {d: m for d, m in zip(dates, mean)}
    same_x, same_y, next_x, next_y = [], [], [], []
    for i, s in enumerate(sessions):
        m = by_day.get(s)
        same_x.append(m)
        same_y.append(rets[i])
        next_x.append(m)
        next_y.append(rets[i + 1] if i + 1 < len(rets) else None)

    def one(xs, ys):
        r, n = pearson(xs, ys)
        if n < MIN_PAIRS or r is None:
            return {"r": None, "n": n, "band": None, "status": "insufficient",
                    "reason": {"pt": f"{n} pares dia-retorno (mínimo {MIN_PAIRS})", "en": f"{n} day-return pairs (minimum {MIN_PAIRS})"}}
        band = 2 / math.sqrt(n)
        return {"r": round(r, 3), "n": n, "band": round(band, 3), "status": "ok", "beyond_band": abs(r) > band}

    return {"same_day": one(same_x, same_y), "next_day": one(next_x, next_y)}


def item_out(r: dict) -> dict:
    return {"key": r["key"], "at": r["at"], "day": r["day"], "source": r["source"],
            "publisher": (newsfeed.SOURCE_BY_ID.get(r["source"]) or (None, r["source"]))[1], "title": r["title"],
            "url": r["url"], "score": r["score"], "pos": r["pos"], "neg": r["neg"], "hits": json.loads(r["hits"] or "[]"),
            "tickers": json.loads(r["tickers"] or "[]")}


def _today() -> str:
    return datetime.now(BRT).date().isoformat()


def detail(ticker: str, days: int = DAYS_DEFAULT, bars: list[dict] | None = None, price_error: str | None = None,
           today: str | None = None) -> dict:
    """One ticker: daily series over `days` with levels, the latest items with their matched terms, the relation with
    the price when bars are given, and how much history exists."""
    from .newssignals import price_frame
    code = code_of(ticker)
    today = today or _today()
    first = archive_start()
    if not first:
        return {"ticker": ticker.upper(), "code": code, "empty": True, "history": {"archive_first_day": None, "archive_days": 0},
                "series": None, "now": now_block({"dates": []}), "items": [], "relation": None, "price_error": price_error}
    start = max(first, (date.fromisoformat(today) - timedelta(days=days - 1)).isoformat())
    items = load_items(code, first)
    s = series(items, first, today)
    nb = now_block(s)
    k = s["dates"].index(start) if start in s["dates"] else 0
    view = {key: s[key][k:] for key in ("dates", "n", "mean", "pos", "neg", "roll7", "roll30", "chg7", "chg30")}
    close: list[float | None] = [None] * len(view["dates"])
    ret: list[float | None] = [None] * len(view["dates"])
    rel = None
    if bars:
        fr = price_frame(bars)
        pos = {d: i for i, d in enumerate(view["dates"])}
        for r in fr:
            if r["date"] in pos:
                close[pos[r["date"]]] = r["close"]
                ret[pos[r["date"]]] = r["ret"]
        fr_in = [r for r in fr if r["date"] >= first]
        rel = relation(s["dates"], s["mean"], [r["date"] for r in fr_in], [r["ret"] for r in fr_in])
    view.update(close=close, ret=ret)
    names = sorted({t for r in items for t in json.loads(r["tickers"]) if code_of(t) == code})
    latest = sorted(items, key=lambda r: r["at"], reverse=True)[:ITEMS_SHOWN]
    return {"ticker": ticker.upper(), "code": code, "tickers": names, "empty": False,
            "history": {"archive_first_day": first, "archive_days": _ord(today) - _ord(first) + 1,
                        "ticker_items": len(items), "ticker_days": sum(1 for n in s["n"] if n),
                        "first_item_day": items[0]["day"] if items else None},
            "series": view, "now": nb, "relation": rel, "price_error": price_error,
            "items": [item_out(r) for r in latest]}


def table(tickers: list[str], today: str | None = None) -> dict:
    """The 7- and 30-day levels and changes of each listed ticker (no prices)."""
    today = today or _today()
    first = archive_start()
    rows = []
    for t in tickers:
        code = code_of(t)
        if not first:
            rows.append({"ticker": t, "code": code, **now_block({"dates": []}), "last": None, "ticker_days": 0})
            continue
        # 2 × 30 days + slack is all the latest levels and their changes read; a series that starts inside the archive
        # only loses the early rolling values, which are not shown here.
        since = max(first, (date.fromisoformat(today) - timedelta(days=2 * max(WINDOWS) + 1)).isoformat())
        items = load_items(code, since)
        s = series(items, since, today)
        last = items[-1] if items else None
        rows.append({"ticker": t, "code": code, **now_block(s),
                     "last": {"at": last["at"], "title": last["title"], "url": last["url"], "score": last["score"]} if last else None,
                     "ticker_days": sum(1 for n in s["n"] if n)})
    return {"rows": rows, "history": {"archive_first_day": first,
                                      "archive_days": _ord(today) - _ord(first) + 1 if first else 0}}


# ------------------------------------------------------------------ routes

RULE = {
    "pt": ("Léxico financeiro pt/en (sem IA) sobre manchete e lead do feed Brasil do NEWS. Cada termo tem peso de −3 a +3; "
           "frases mais longas primeiro. Palavras de movimento (sobe, cai, alta, queda…) invertem perto de um sujeito "
           "inverso (juros, Selic, inflação, desemprego, custos, dívida): “Selic cai” é positivo. Negação (não, sem, nem, "
           "nunca) nas 3 palavras anteriores multiplica por −0,75; reforço (muito, forte, expressiva) ×1,5; atenuação "
           "(leve, ligeira) ×0,5. Lead pesa metade do título. Nota = bruto/√(bruto² + 8), entre −1 e +1. Série por dia "
           "(Brasília): média, contagem, % positivas (≥ 0,10) e negativas (≤ −0,10); nível de 7 e 30 dias = média por "
           "matéria na janela (mín. 3); variação = contra a janela anterior. Relação com o preço: correlação de Pearson "
           "da média do dia com o retorno do mesmo pregão e do seguinte, com n e a faixa ±2/√n (mín. 20 pares)."),
    "en": ("Finance lexicon in pt/en (no AI) over the headline and lead of the NEWS Brazil feed. Each term weighs −3 to +3; "
           "longer phrases first. Move words (rises, falls, alta, queda…) flip next to an inverse subject (rates, Selic, "
           "inflation, unemployment, costs, debt): “Selic falls” is positive. A negation (not, never, without, não, sem) in the "
           "3 words before multiplies by −0.75; a booster (very, sharply, record) ×1.5; a damper (slightly, modest) ×0.5. "
           "The lead weighs half the headline. Score = raw/√(raw² + 8), between −1 and +1. Daily series (Brasília): "
           "mean, count, share positive (≥ 0.10) and negative (≤ −0.10); 7- and 30-day level = mean per item in the "
           "window (min. 3); change = against the previous window. Relation with the price: Pearson correlation of the "
           "day's mean with the return of the same session and of the next one, with n and the ±2/√n band (min. 20 pairs)."),
}
CAVEAT = {
    "pt": ("Só manchete e lead, e só as fontes ativas do NEWS. Uma nota por matéria, atribuída a todos os tickers marcados "
           "nela; a marcação por dicionário do feed decide o que é de cada empresa. Léxico não entende ironia, contexto "
           "nem o que já era esperado. O histórico começa na primeira vez que o PHEME rodou, mais os até 60 dias que o "
           "feed ainda guardava. Correlação com o preço é coocorrência, não previsão."),
    "en": ("Headline and lead only, and only the NEWS sources that are enabled. One score per item, given to every ticker "
           "tagged in it; the feed's dictionary tagging decides which company an item belongs to. A lexicon misses irony, "
           "context and what was already expected. History starts the first time PHEME ran, plus the up to 60 days the "
           "feed still held. Correlation with the price is co-occurrence, not a forecast."),
}


def _int(q: dict, key: str, dflt: int, lo: int, hi: int) -> int:
    v = q.get(key)
    if v in (None, ""):
        return dflt
    try:
        x = int(v)
    except ValueError:
        raise ValueError(f"{key} inteiro / {key} must be an integer") from None
    if not lo <= x <= hi:
        raise ValueError(f"{key} entre {lo} e {hi} / {key} in [{lo}, {hi}]")
    return x


def _meta() -> dict:
    return {"rule": RULE, "caveat": CAVEAT, "lexicon": {"version": LEX_VERSION, "terms": len(LEX),
                                                        "unscored": list(UNSCORED)},
            "source": "NEWS (newsfeed) + CHART (brapi/COTAHIST)", "as_of": now_iso()}


def h_sentiment_ticker(q, ticker, prices_fn=None):
    from .corrmap import parse_tickers
    if not parse_tickers(ticker, 1):
        raise ValueError("ticker inválido / invalid ticker")
    days = _int(q, "days", DAYS_DEFAULT, 14, 365)
    sync()
    bars, err, src = None, None, None
    if q.get("prices") != "0":
        from .newssignals import _price_cached
        try:
            d = _price_cached(ticker.upper(), prices_fn)
            bars = d.get("bars") or []
            src = " + ".join(d.get("sources") or []) or None
        except Exception as e:  # the lexicon series stands without prices
            err = str(e)[:200]
    return {**detail(ticker, days, bars, err), "price_source": src, **_meta()}


def h_sentiment(q):
    from .corrmap import parse_tickers
    listed = parse_tickers(q.get("tickers"), MAX_TICKERS)
    if not listed:
        raise ValueError("tickers=A,B,C obrigatório / tickers=A,B,C required")
    sync()
    return {**table(listed), **_meta()}


ROUTES_GET = [
    (r"^/api/sentiment$", h_sentiment),
    (r"^/api/sentiment/([A-Za-z0-9.\-^]+)$", h_sentiment_ticker),
]
