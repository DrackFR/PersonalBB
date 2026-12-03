"""Data Wire (Fio de dados): short wire stories written from structured public data by templates, without AI, merged
into FIRS (newspages.wire) as one more source (publisher PUBLISHER, code "DW", group "data").

Each story has a title in Portuguese and in English and a body `ds` = {lead, bullets[], table?, links[]} per language
(bullets are strings or {text, tip}; links run a terminal command (`cmd`) or open a page (`url`); a link with
head=true is a line of its own above the lead). `facts` keeps every number the text was written from (prices, targets,
the price the implied move was computed on and when, the track record and its method) so a story can be checked.

Generators (each degrades silently: no key, no data, no story; one failing never stops the others):
  analyst    Analyst price-target and rating actions (Yahoo upgradeDowngradeHistory through the shared quoteSummary
             cache of ANR/EE, yahoo.summary_cached, SUMMARY_TTL 6 h). Only actions dated within the last
             ANALYST_DAYS business days (the first run never backfills more). Bullets: the move the new target implies
             from the last price of the same answer; the latest quarter's EPS against the estimate when it was reported
             within 45 days; the firm's track record on the name (method in the bullet's tip; n/a under
             TRACK_MIN_SESSIONS sessions); the consensus. Table: the last rating actions on the name.
  headlines  Rating and target actions mined from headlines the worker already stores (newspages.stories): a strict
             regex corpus (preço-alvo / recomendação / price target / upgraded / downgraded…), only for a story tagged
             with exactly one security. Labelled with the outlet and linked to its page. Same key as the Yahoo version
             of the action, which wins on fields.
  earnings   EPS against the estimate from the same Yahoo answer (earningsChart) when the quarter was reported within
             ANALYST_DAYS business days. With the user's SEC contact, the 8-K item 2.02 of the same days becomes an alias
             (8k:<accession>) and FIRS drops the raw 8-K row.
  moves      Large moves of liquid names (MOST: brapi for B3, TradingView for the US): |change| >= MOVE_MIN.
             "Biggest since" only from local price_bar history (>= 60 sessions), never guessed.
  dividends  Dividends / JCP approved in the last 3 days by IBOV members (DVDCAL's per-ticker cache, brapi).
  macro      Releases with an actual recorded by SURP (surprise.py) against the consensus captured before them.
  mna        High-confidence M&A deals (MNA, SEC + CVM) of the last 3 days, one story per status.

Scheduling (start_poller): a daemon thread runs one round every ROUND_SECONDS. Cheap generators (macro, headlines,
moves) run every round; the analyst/earnings sweep rotates through SWEEP_PER_ROUND names of the universe (S&P 100-style
US100 + IBOV) per round with YAHOO_GAP seconds between Yahoo calls; dividends and M&A run every SLOW_SECONDS. Nothing
runs in fixtures mode: items() then answers deterministic DEMO3 stories (fixture_rows) so the layout can be checked.
Under PERSONALBB_PROFILE=dev or test the Yahoo sweep, dividends and M&A run only on demand (POST /api/datawire/run), so
dev and test instances never compete with the installed app for Yahoo's per-IP quota; the cheap generators still run.

FIRS with a security runs the analyst generator for it once per ON_DEMAND_TTL, in a background thread (the request
answers the stored rows; the next refresh shows the new ones); rows of a security outside the universe get
scope='personal' (they reveal what the user looks at): never shown inside a model call without permission
(ai_exposure.history_free) and dropped by the REDACT of /api/firs and /api/datawire.
"""

import hashlib
import json
import re
import threading
import time
import traceback
import unicodedata
from datetime import date, datetime, timedelta, timezone

from . import ai_exposure, config, store
from .net import SourceError, now_iso

VERSION = "dw1"
PUBLISHER = "Fio de dados / Data Wire"
CODE = "DW"
ROUND_SECONDS = 600
START_DELAY = 180
SLOW_SECONDS = 6 * 3600
SWEEP_PER_ROUND = 30
YAHOO_GAP = 1.5          # seconds between two Yahoo answers of the sweep (on top of net.py's own pacing)
ANALYST_DAYS = 3         # business days of actions a story is written for (also the first-run backfill)
ON_DEMAND_DAYS = 30      # a security opened in FIRS: actions of the last 30 days
ON_DEMAND_TTL = 6 * 3600
TRACK_MIN_SESSIONS = 60
TRACK_TRACKS_PER_ROUND = 12  # price histories fetched per round for track records
MOVE_MIN = 0.05
MOVE_ALERT = 0.08
KEEP_DAYS = 45
KINDS = ("analyst", "earnings", "moves", "dividends", "macro", "mna")

SCHEMA = """
CREATE TABLE IF NOT EXISTS datawire_story (
  key TEXT PRIMARY KEY,
  kind TEXT NOT NULL,
  ticker TEXT, market TEXT,
  event_at TEXT,
  has_time INTEGER NOT NULL DEFAULT 0,
  first_seen TEXT NOT NULL, updated_at TEXT NOT NULL,
  title_pt TEXT NOT NULL, title_en TEXT NOT NULL,
  ds_pt TEXT NOT NULL, ds_en TEXT NOT NULL,
  facts TEXT NOT NULL,
  url TEXT, source TEXT NOT NULL, origin TEXT NOT NULL DEFAULT '',
  regions TEXT NOT NULL, macro INTEGER NOT NULL DEFAULT 0, alert INTEGER NOT NULL DEFAULT 0,
  aliases TEXT NOT NULL DEFAULT '[]',
  scope TEXT NOT NULL DEFAULT 'public', digest TEXT NOT NULL DEFAULT '', version TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_datawire_seen ON datawire_story(first_seen);
CREATE INDEX IF NOT EXISTS ix_datawire_ticker ON datawire_story(ticker);
CREATE TABLE IF NOT EXISTS datawire_state (
  gen TEXT PRIMARY KEY, cursor TEXT, last_run TEXT, last_ok TEXT, last_error TEXT, payload TEXT
);
"""

_tls = threading.local()
_write = threading.Lock()
_round = threading.Lock()
_state: dict = {"poller": False, "running": False, "last_round": None, "on_demand": {}}


def _db():
    conn = store.db()
    if getattr(_tls, "conn", None) is not conn:
        conn.executescript(SCHEMA)
        _tls.conn = conn
    return conn


# ------------------------------------------------------------------ formatting (pure)

MONTHS = {"pt": ("jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"),
          "en": ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")}
CURRENCY = {"USD": ("$", "US$ "), "BRL": ("R$", "R$ "), "CAD": ("C$", "C$ "), "EUR": ("€", "€ "), "GBP": ("£", "£ "),
            "JPY": ("¥", "¥ "), "CHF": ("CHF ", "CHF "), "AUD": ("A$", "A$ "), "HKD": ("HK$", "HK$ ")}
# Prices quoted in a minor unit (Yahoo: London in pence 'GBp'/'GBX', Johannesburg in cents 'ZAc', Tel Aviv in agorot 'ILA'):
# shown in the major unit. Looked up before any upper(): 'GBp' must never read as 'GBP'.
MINOR = {"GBp": ("GBP", 100), "GBX": ("GBP", 100), "GBx": ("GBP", 100), "ZAc": ("ZAR", 100), "ZAC": ("ZAR", 100), "ILA": ("ILS", 100)}


def _major(v: float | None, cur: str | None) -> tuple[float | None, str | None]:
    m = MINOR.get((cur or "").strip())
    return ((v / m[1]) if v is not None else None, m[0]) if m else (v, cur)


def fmt(v: float, lang: str, digits: int = 2) -> str:
    """1234.5 → '1,234.50' (en) / '1.234,50' (pt)."""
    s = f"{abs(v):,.{digits}f}"
    if lang == "pt":
        s = s.replace(",", "\0").replace(".", ",").replace("\0", ".")
    return ("-" if v < 0 and round(abs(v), digits) else "") + s


def money(v: float | None, cur: str | None, lang: str) -> str:
    """$60, $148.50, R$ 0,23 (pt) / R$0.23 (en), C$2. n/a when unknown."""
    if v is None:
        return "n/a" if lang == "en" else "n/d"
    v, cur = _major(v, cur)
    digits = 0 if abs(v) >= 1 and abs(v - round(v)) < 1e-9 else 2
    en, pt = CURRENCY.get((cur or "USD").upper(), (None, None))
    if en is None:
        return f"{fmt(v, lang, digits)} {cur}"
    return f"{en if lang == 'en' else pt}{fmt(v, lang, digits)}"


def big(v: float | None, cur: str | None, lang: str) -> str:
    """1.2e9 → '$1.2 billion' / 'US$ 1,2 bi'."""
    if v is None:
        return "n/a" if lang == "en" else "n/d"
    v, cur = _major(v, cur)  # once: money() below then sees the major unit
    for div, en, pt in ((1e12, "trillion", "tri"), (1e9, "billion", "bi"), (1e6, "million", "mi")):
        if abs(v) >= div:
            en_sym, pt_sym = CURRENCY.get((cur or "USD").upper(), (f"{cur} ", f"{cur} "))
            return f"{en_sym}{fmt(v / div, 'en', 1)} {en}" if lang == "en" else f"{pt_sym}{fmt(v / div, 'pt', 1)} {pt}"
    return money(v, cur, lang)


def pct(r: float, lang: str, signed: bool = False, digits: int | None = None) -> str:
    """A ratio as percent: 0.312 → '31%', 0.061 → '6.1%' (pt '6,1%'); signed adds '+'."""
    x = r * 100
    d = digits if digits is not None else (0 if abs(x) >= 10 else 1)
    s = fmt(x, lang, d)
    if signed and round(x, d) > 0:
        s = "+" + s
    return s + "%"


def day_text(iso: str | None, lang: str) -> str:
    """'2026-10-14' → 'Oct 14' / '14 out'."""
    if not iso:
        return ""
    try:
        d = date.fromisoformat(iso[:10])
    except ValueError:
        return iso
    m = MONTHS[lang][d.month - 1]
    return f"{m} {d.day}" if lang == "en" else f"{d.day} {m}"


def ticker_label(tk: str) -> str:
    """C.US → 'C US', PETR4 → 'PETR4 BZ' (the screen's ticker line)."""
    if tk.endswith(".US"):
        return f"{tk[:-3]} US"
    return f"{tk} BZ" if "." not in tk else tk


_SUFFIX = re.compile(r"(?:,?\s+(?:inc\.?|incorporated|corp\.?|corporation|co\.?|company|plc|ltd\.?|limited|s\.?a\.?|s/a|"
                     r"n\.?v\.?|ag|se|holding|participa[çc][õo]es|\(fict[ií]cia\)))+\s*$", re.I)
_SMALL = {"de", "da", "do", "das", "dos", "e", "em", "para", "of", "and", "the"}
_WORD_FIX = {"cia": "Cia", "bco": "Banco", "sa": "SA", "s/a": "S/A", "s.a.": "S.A."}


def pretty_name(name: str | None) -> str:
    """A registry name as a reader writes it: brapi's double-encoded UTF-8 repaired ('PARTICIPAÃ‡Ã•ES' → 'PARTICIPAÇÕES')
    and an all-caps name in title case ('CIA SIDERURGICA NACIONAL' → 'Cia Siderurgica Nacional'); short all-caps words
    stay as they are (CVC, WIZ); names that already mix cases are kept."""
    n = (name or "").strip()
    if "Ã" in n or "Â" in n:
        try:
            n = n.encode("cp1252").decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            pass
    if not n or any(c.islower() for c in n):
        return n
    out = []
    for i, w in enumerate(n.split()):
        lw = w.lower()
        if lw in _WORD_FIX:
            out.append(_WORD_FIX[lw])
        elif i and lw in _SMALL:
            out.append(lw)
        elif len(w) <= 3 and w.isalpha():
            out.append(w)
        else:
            out.append("-".join(p[:1].upper() + p[1:].lower() for p in w.split("-")))
    return " ".join(out)


def short_name(name: str | None, fallback: str = "") -> str:
    """'Citigroup Inc.' → 'Citigroup'; 'Fastenal Co.' → 'Fastenal'; 'PETROLEO BRASILEIRO S.A. PETROBRAS' → 'Petroleo
    Brasileiro'; a long registry name stops before its first ' e ' ('Wiz Co Participações e Corretagem…' → 'Wiz')."""
    n = re.sub(r"^the\s+", "", pretty_name(name), flags=re.I)
    n = re.split(r"\s+S(?:\.A\.?|/A)(?=\s|$)", n, maxsplit=1)[0] if re.search(r"\s+S(?:\.A\.?|/A)\s+\S", n) else n
    if len(n) > 24 and " e " in n[8:]:
        n = n[:8] + n[8:].split(" e ", 1)[0]
    n = _SUFFIX.sub("", n).strip(" ,")
    n = re.sub(r"(?:\s*,)?\s+(?:&|and)$", "", n, flags=re.I).strip(" ,")  # 'JPMorgan Chase & Co.' → 'JPMorgan Chase'
    return n or fallback


def slug(text: str) -> str:
    t = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()
    t = re.sub(r"\b(?:securities|research|capital markets|capital|group|inc|corp|llc|ltd|bank|banco|asset management)\b", " ", t)
    return re.sub(r"[^a-z0-9]+", "", t)


# The same research house as sources spell it (slug form) → one key, so the Yahoo and the headline version of an
# action share the story key ('Goldman' / 'Goldman Sachs', 'BofA Securities' / 'Bank of America').
_FIRM_ALIAS = {"bankofamerica": "bofa", "ofamerica": "bofa", "bofaml": "bofa", "bofamerrilllynch": "bofa", "merrilllynch": "bofa",
               "goldmansachs": "goldman", "gs": "goldman", "ms": "morganstanley", "morganstanley": "morganstanley",
               "jpm": "jpmorgan", "ubsbb": "ubs", "tdcowen": "cowen", "kbw": "keefe", "sanfordcbernstein": "bernstein",
               "alliancebernstein": "bernstein", "jpmorganchase": "jpmorgan",
               "jpmorgancazenove": "jpmorgan", "citigroup": "citi", "btgpactual": "btg", "itaubba": "itau", "xpinvestimentos": "xp",
               "royalofcanada": "rbc", "bbinvestimentos": "bb", "bbi": "bradesco", "bradescobbi": "bradesco"}
_FIRM_GENERIC = {"credit", "royal", "national", "first", "deutsche", "societe", "banca", "banque", "investimentos", "corretora"}


def firm_key(firm: str | None) -> str:
    """A research house's canonical key: the alias table, else the first word of the name when it is distinctive
    (4+ letters, not generic: 'Goldman', 'Evercore ISI' → 'evercore'), else the whole slug."""
    s = slug(firm or "")
    if s in _FIRM_ALIAS:
        return _FIRM_ALIAS[s]
    words = [w for w in (slug(x) for x in (firm or "").split()) if w]
    first = words[0] if words else ""
    if first in _FIRM_ALIAS:
        return _FIRM_ALIAS[first]
    if len(first) >= 4 and first not in _FIRM_GENERIC and len(words) > 1:
        return first
    return s


def fold(text: str) -> str:
    return unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()


# ------------------------------------------------------------------ ratings (port of format.ts RECO)

RECO = [
    ("strong_buy strongbuy conviction_buy top_pick compra_forte", 1, "compra forte", "Strong Buy"),
    ("buy add accumulate positive compra", 2, "compra", "Buy"),
    ("outperform sector_outperform market_outperform", 2, "outperform", "Outperform"),
    ("overweight", 2, "overweight", "Overweight"), ("hold manutencao", 3, "neutro", "Hold"),
    ("neutral market_perform marketperform sector_perform peer_perform perform equal_weight equalweight in_line sector_weight "
     "neutro neutra", 3, "neutro", "Neutral"),
    ("underperform sector_underperform", 4, "underperform", "Underperform"), ("underweight", 4, "underweight", "Underweight"),
    ("sell reduce negative venda", 4, "venda", "Sell"), ("strong_sell strongsell venda_forte", 5, "venda forte", "Strong Sell"),
]
_RECO_BY = {k: (rank, pt, en) for keys, rank, pt, en in RECO for k in keys.split()}
_PT_GRADES = {"compra", "compra_forte", "neutro", "neutra", "venda", "venda_forte", "manutencao"}


def grade_key(grade: str | None) -> str:
    return re.sub(r"[\s-]+", "_", fold(grade or "").strip())


def rank_of(grade: str | None) -> int | None:
    """1 = strong buy … 5 = strong sell; None for blanks and unknown grades."""
    hit = _RECO_BY.get(grade_key(grade))
    return hit[0] if hit else None


def grade_text(grade: str | None, lang: str) -> str:
    """The grade in the story's language: pt 'compra' / 'neutro'; en keeps the firm's own wording."""
    if not grade:
        return ""
    hit = _RECO_BY.get(grade_key(grade))
    if lang == "en":
        # a Brazilian house's own Portuguese grade (compra, neutro, venda…) reads in English; others keep their wording
        return hit[2] if hit and grade_key(grade) in _PT_GRADES else grade.strip()
    return hit[1] if hit else grade.strip().lower()


def position(grade: str | None) -> int | None:
    r = rank_of(grade)
    return None if r is None else (1 if r <= 2 else 0 if r == 3 else -1)


def action_kind(a: dict) -> str:
    """up | down | init | pt_up | pt_down | reit."""
    act = (a.get("action") or "").lower()
    if act in ("up", "down", "init"):
        return act
    t, p, ta = a.get("target"), a.get("prior_target") or None, (a.get("target_action") or "").lower()
    if t and (ta.startswith("rais") or (p and t > p and ta not in ("lowers",))):
        return "pt_up"
    if t and (ta.startswith("lower") or (p and t < p and ta not in ("raises",))):
        return "pt_down"
    return "reit"


ACTION_TEXT = {"up": ("Eleva recomendação", "Upgrade"), "down": ("Rebaixa recomendação", "Downgrade"), "init": ("Inicia cobertura", "Initiates"),
               "pt_up": ("Eleva alvo", "Raises PT"), "pt_down": ("Corta alvo", "Cuts PT"), "reit": ("Reitera", "Reiterates")}


# ------------------------------------------------------------------ track record (pure)

TRACK_TIP = {
    "pt": ("Método: posição comprada enquanto a recomendação da casa é de compra (compra, outperform, overweight), fora do papel "
           "quando é neutra e vendida quando é de venda; entrada no fechamento do dia da ação (sem antecipação), retornos de "
           "preço diários compostos, sem dividendos nem custos; comparado com manter a ação no mesmo período. "
           f"n/d com menos de {TRACK_MIN_SESSIONS} pregões."),
    "en": ("Method: long while the firm's rating is a buy (buy, outperform, overweight), flat while it is neutral, short while "
           "it is a sell; entry at the close of the action day (no look-ahead), daily price returns compounded, no dividends "
           "or costs; compared with holding the stock over the same period. "
           f"n/a with fewer than {TRACK_MIN_SESSIONS} sessions."),
}


def track_record(actions: list[dict], closes: list[dict], today: date, days: int = 365,
                 min_sessions: int = TRACK_MIN_SESSIONS) -> dict:
    """The return of following one firm's ratings on one stock against holding the stock.

    actions: that firm's actions on the stock ({date, to}); closes: [{date, close}] daily. The position set by an action
    dated D applies to the returns of intervals that START on a session >= D (entry at the close of the action day, or
    of the next session when D is not one): no look-ahead. An action with an unknown grade keeps the previous position.
    Window: the last `days` days, from the firm's first known position at the latest. Returns {firm, stock, sessions,
    start, end} or {na: reason, sessions}."""
    acts = sorted((a for a in actions if a.get("date")), key=lambda a: a["date"])
    pts = sorted((c for c in closes if c.get("close")), key=lambda c: c["date"])
    start_day = (today - timedelta(days=days)).isoformat()
    firm, stock_from, stock_to, n, first = 1.0, None, None, 0, None
    j, pos = 0, None
    for i in range(1, len(pts)):
        d0 = pts[i - 1]["date"]
        while j < len(acts) and acts[j]["date"] <= d0:
            p = position(acts[j].get("to"))
            if p is not None:
                pos = p
            j += 1
        if pos is None or d0 < start_day:
            continue
        r = pts[i]["close"] / pts[i - 1]["close"] - 1
        firm *= 1 + pos * r
        if stock_from is None:
            stock_from, first = pts[i - 1]["close"], d0
        stock_to = pts[i]["close"]
        n += 1
    if n < min_sessions or stock_from is None:
        return {"na": "sessions", "sessions": n}
    return {"firm": firm - 1, "stock": stock_to / stock_from - 1, "sessions": n, "start": first, "end": pts[-1]["date"]}


# ------------------------------------------------------------------ story rows (pure)

def _ds(lead: str, bullets: list, table: dict | None = None, links: list | None = None) -> dict:
    return {"lead": lead, "bullets": [b for b in bullets if b], "table": table, "links": links or []}


def plain(ds: dict) -> str:
    """The body as one line of text (search, CSV, translation)."""
    parts = [ds.get("lead") or ""] + [b if isinstance(b, str) else b.get("text", "") for b in ds.get("bullets") or []]
    return " ".join(p for p in parts if p)[:1200]


def row(*, key: str, kind: str, ticker: str | None, market: str | None, event_at: str | None, has_time: bool,
        title: dict, ds: dict, facts: dict, source: str, origin: str = "", url: str | None = None, regions: list | None = None,
        macro: bool = False, alert: bool = False, aliases: list | None = None, scope: str = "public") -> dict:
    """A datawire_story row (title/ds: {pt, en})."""
    body = {"title_pt": title["pt"], "title_en": title["en"], "ds_pt": json.dumps(ds["pt"], ensure_ascii=False),
            "ds_en": json.dumps(ds["en"], ensure_ascii=False), "facts": json.dumps(facts, ensure_ascii=False, default=str)}
    dg = hashlib.sha1(json.dumps([body["title_pt"], body["title_en"], body["ds_pt"], body["ds_en"], alert, event_at], ensure_ascii=False).encode()).hexdigest()[:16]
    return {"key": key, "kind": kind, "ticker": ticker, "market": market, "event_at": event_at, "has_time": 1 if has_time else 0,
            **body, "url": url, "source": source, "origin": origin, "regions": json.dumps(regions or []), "macro": 1 if macro else 0,
            "alert": 1 if alert else 0, "aliases": json.dumps(aliases or []), "scope": scope, "digest": dg, "version": VERSION}


def _region(market: str | None) -> list[str]:
    return ["NA"] if market == "US" else ["BR"] if market in ("BR", "B3") else []


def _market(ticker: str) -> str:
    return "US" if ticker.endswith(".US") else "BR" if re.fullmatch(r"[A-Z]{4}\d{1,2}", ticker) else "OTHER"


def earnings_verdict(actual: float | None, estimate: float | None) -> str | None:
    """beat | miss | inline (within 0.5% of the estimate or half a cent)."""
    if actual is None or estimate is None:
        return None
    tol = max(0.005, abs(estimate) * 0.005)
    return "inline" if abs(actual - estimate) <= tol else "beat" if actual > estimate else "miss"


def _earnings_bullet(short: str, last: dict | None, on: str, lang: str) -> str | None:
    """'<Name> reported earnings that topped estimates for the quarter on Oct 14.' when reported within 45 days of `on`."""
    if not last or not last.get("reported"):
        return None
    try:
        gap = (date.fromisoformat(on[:10]) - date.fromisoformat(last["reported"])).days
    except ValueError:
        return None
    v = earnings_verdict(last.get("actual"), last.get("estimate"))
    if v is None or not 0 <= gap <= 45:
        return None
    d = day_text(last["reported"], lang)
    if lang == "en":
        return f"{short} reported earnings that {dict(beat='topped', miss='trailed', inline='matched')[v]} estimates for the quarter on {d}."
    return f"{short} divulgou lucro por ação {dict(beat='acima das', miss='abaixo das', inline='em linha com as')[v]} estimativas do trimestre em {d}."


def _consensus_bullet(rec: dict | None, target: dict | None, cur: str, lang: str) -> str | None:
    if not rec or rec.get("buy") is None:
        return None
    b, h, s = rec.get("buy") or 0, rec.get("hold") or 0, rec.get("sell") or 0
    n = b + h + s
    if not n:
        return None
    mean, up = (target or {}).get("mean"), (target or {}).get("upside")
    if lang == "en":
        tail = f"; mean PT {money(mean, cur, 'en')}" + (f" ({pct(up, 'en', True)} vs. last price)" if up is not None else "") if mean else ""
        return f"{n} analysts: {b} buy, {h} hold, {s} sell{tail}."
    tail = f"; preço-alvo médio {money(mean, cur, 'pt')}" + (f" ({pct(up, 'pt', True)} sobre o último preço)" if up is not None else "") if mean else ""
    return f"{n} analistas: {b} compra, {h} neutro, {s} venda{tail}."


def _track_bullet(firm: str, short: str, tr: dict | None, today: date, lang: str):
    if tr is None:
        return None
    tip = TRACK_TIP[lang]
    if tr.get("na"):
        text = (f"Track record of following {firm}'s rating calls on {short}: n/a ({tr['sessions']} sessions; needs {TRACK_MIN_SESSIONS})."
                if lang == "en" else
                f"Histórico de seguir as recomendações de {firm} para {short}: n/d ({tr['sessions']} pregões; mínimo {TRACK_MIN_SESSIONS}).")
        return {"text": text, "tip": tip}
    f_, s_ = tr["firm"], tr["stock"]
    full = tr["start"] <= (today - timedelta(days=358)).isoformat()
    same = abs(f_ - s_) < 0.01
    if lang == "en":
        span = "over the past year" if full else f"since {day_text(tr['start'], 'en')}"
        cmp_ = f"about the same as the stock ({pct(s_, 'en', True)})" if same else f"vs. {pct(s_, 'en', True)} for the stock"
        return {"text": f"Following {firm}'s rating calls on {short} returned {pct(f_, 'en', True)} {span}, {cmp_}.", "tip": tip}
    span = "no último ano" if full else f"desde {day_text(tr['start'], 'pt')}"
    cmp_ = f"praticamente o mesmo que a ação ({pct(s_, 'pt', True)})" if same else f"contra {pct(s_, 'pt', True)} da ação"
    return {"text": f"Seguir as recomendações de {firm} para {short} rendeu {pct(f_, 'pt', True)} {span}, {cmp_}.", "tip": tip}


def actions_table(tk: str, history: list[dict], cur: str, lang: str, n: int = 5) -> dict | None:
    rows = []
    for a in history[:n]:
        k = action_kind(a)
        rows.append([day_text(a["date"], lang), a.get("firm") or "", ACTION_TEXT[k][0 if lang == "pt" else 1], grade_text(a.get("to"), lang) or "—",
                     money(a.get("target") or None, cur, lang), money(a.get("prior_target") or None, cur, lang)])
    if not rows:
        return None
    cols = ["Data", "Casa", "Ação", "Recomendação", "Alvo", "Alvo anterior"] if lang == "pt" else ["Date", "Firm", "Action", "Rating", "PT", "Prior PT"]
    cap = f"Ações recentes de analistas sobre {ticker_label(tk)}:" if lang == "pt" else f"Recent rating actions on {ticker_label(tk)}:"
    return {"caption": cap, "cols": cols, "rows": rows, "num": [4, 5]}


def analyst_story(tk: str, name: str | None, cur: str | None, a: dict, *, price: float | None = None, price_at: str | None = None,
                  last_eps: dict | None = None, rec: dict | None = None, target: dict | None = None, history: list[dict] | None = None,
                  track: dict | None = None, today: date | None = None, origin: str = "yahoo", outlet: str | None = None,
                  url: str | None = None, source: str = "Yahoo Finance (não oficial, uso pessoal)", scope: str = "public") -> dict | None:
    """One analyst action as a story row. `a`: {date, firm, from, to, action, target, prior_target, target_action}."""
    firm = (a.get("firm") or "").strip()
    if not firm or not a.get("date"):
        return None
    today = today or date.today()
    cur = cur or ("BRL" if _market(tk) == "BR" else "USD")
    full = pretty_name(name) or tk
    short = short_name(name, tk.split(".")[0])
    k = action_kind(a)
    T, P = a.get("target") or None, a.get("prior_target") or None
    if k in ("pt_up", "pt_down") and not T:
        k = "reit"
    to_, fr_ = a.get("to"), a.get("from")
    title, ds = {}, {}
    for lang in ("pt", "en"):
        m = lambda v: money(v, cur, lang)  # noqa: E731
        g_to, g_fr = grade_text(to_, lang), grade_text(fr_, lang)
        pt_tail = (f"; PT {m(T)}" if lang == "en" else f"; preço-alvo {m(T)}") if T else ""
        if lang == "en":
            title["en"] = {
                "pt_up": f"{short} PT Raised to {m(T)}" + (f" from {m(P)}" if P else "") + f" at {firm}",
                "pt_down": f"{short} PT Cut to {m(T)}" + (f" from {m(P)}" if P else "") + f" at {firm}",
                "up": f"{short} Upgraded to {g_to or 'a higher rating'} at {firm}{pt_tail}",
                "down": f"{short} Downgraded to {g_to or 'a lower rating'} at {firm}{pt_tail}",
                "init": f"{firm} Starts {short} at {g_to or 'coverage'}{pt_tail}",
                "reit": f"{short} {g_to + ' Rating ' if g_to else 'Rating '}Reiterated at {firm}{pt_tail}"}[k]
            if k in ("pt_up", "pt_down"):
                lead = (f"{firm} {'raised' if k == 'pt_up' else 'cut'} the target on {full} to {m(T)}" + (f" from {m(P)}" if P else "") + "."
                        + (f" Maintains {g_to} rating." if g_to else ""))
            elif k in ("up", "down"):
                lead = (f"{firm} {'raised' if k == 'up' else 'cut'} its recommendation on {full}" + (f" to {g_to}" if g_to else "")
                        + (f" from {g_fr}" if g_fr and g_fr != g_to else "") + "."
                        + (f" PT {'raised' if T > P else 'cut'} to {m(T)} from {m(P)}." if T and P and P != T else f" PT set to {m(T)}." if T else ""))
            elif k == "init":
                lead = f"{firm} started coverage of {full}" + (f" with a {g_to} rating" if g_to else "") + "." + (f" PT set to {m(T)}." if T else "")
            else:
                lead = (f"{firm} reiterated its {g_to + ' ' if g_to else ''}rating on {full}." + (f" PT {m(T)}" + (" (unchanged)" if P == T else "") + "." if T else ""))
        else:
            title["pt"] = {
                "pt_up": f"{firm} eleva preço-alvo de {short} para {m(T)}" + (f", de {m(P)}" if P else ""),
                "pt_down": f"{firm} corta preço-alvo de {short} para {m(T)}" + (f", de {m(P)}" if P else ""),
                "up": f"{firm} eleva recomendação de {short}" + (f" para {g_to}" if g_to else "") + pt_tail,
                "down": f"{firm} rebaixa recomendação de {short}" + (f" para {g_to}" if g_to else "") + pt_tail,
                "init": f"{firm} inicia cobertura de {short}" + (f" com recomendação de {g_to}" if g_to else "") + pt_tail,
                "reit": f"{firm} reitera recomendação" + (f" de {g_to}" if g_to else "") + f" para {short}{pt_tail}"}[k]
            if k in ("pt_up", "pt_down"):
                lead = (f"{firm} {'elevou' if k == 'pt_up' else 'cortou'} o preço-alvo de {full} para {m(T)}" + (f", de {m(P)}" if P else "") + "."
                        + (f" Mantém recomendação de {g_to}." if g_to else ""))
            elif k in ("up", "down"):
                lead = (f"{firm} {'elevou' if k == 'up' else 'rebaixou'} a recomendação de {full}" + (f" para {g_to}" if g_to else "")
                        + (f", de {g_fr}" if g_fr and g_fr != g_to else "") + "."
                        + (f" Preço-alvo {'elevado' if T > P else 'reduzido'} para {m(T)}, de {m(P)}." if T and P and P != T else f" Preço-alvo de {m(T)}." if T else ""))
            elif k == "init":
                lead = f"{firm} iniciou a cobertura de {full}" + (f" com recomendação de {g_to}" if g_to else "") + "." + (f" Preço-alvo de {m(T)}." if T else "")
            else:
                lead = (f"{firm} reiterou a recomendação{' de ' + g_to if g_to else ''} para {full}."
                        + (f" Preço-alvo de {m(T)}" + (" (inalterado)" if P == T else "") + "." if T else ""))
        if origin == "headline" and outlet:
            lead += f" (manchete de {outlet})" if lang == "pt" else f" (from a {outlet} headline)"
        bullets: list = []
        if T and price:
            imp = T / price - 1
            if lang == "en":
                what = "New PT" if k in ("pt_up", "pt_down") else f"PT of {m(T)}"
                bullets.append(f"{what} implies a {pct(abs(imp), 'en')} {'increase' if imp >= 0 else 'decrease'} from last price ({m(price)}).")
            else:
                what = "O novo preço-alvo" if k in ("pt_up", "pt_down") else f"O preço-alvo de {m(T)}"
                bullets.append(f"{what} implica {'alta' if imp >= 0 else 'queda'} de {pct(abs(imp), 'pt')} sobre o último preço ({m(price)}).")
        bullets.append(_earnings_bullet(short, last_eps, a["date"], lang))
        bullets.append(_track_bullet(firm, short, track, today, lang))
        bullets.append(_consensus_bullet(rec, target, cur, lang))
        links = []
        if origin == "headline" and url:
            links.append({"label": f"Abrir a matéria ({outlet})" if lang == "pt" else f"Open the story ({outlet})", "url": url, "head": True})
        links += [{"label": f"Ver o histórico de {firm}" if lang == "pt" else f"View {firm} rating history", "cmd": f"{tk} ANR", "head": True},
                  {"label": firm, "cmd": f"{tk} ANR"},
                  {"label": "recomendações" if lang == "pt" else "rating calls", "cmd": f"{tk} ANR", "tip": TRACK_TIP[lang]}]
        ds[lang] = _ds(lead, bullets, actions_table(tk, history or [], cur, lang), links)
    chg = (T / P - 1) if T and P else None
    market = _market(tk)
    facts = {"ticker": tk, "name": full, "firm": firm, "date": a["date"], "at": a.get("at"), "action": a.get("action"), "kind": k,
             "from": fr_, "to": to_, "target": T, "prior_target": P, "target_change": chg, "currency": cur,
             "px_ref": price, "px_at": price_at, "implied": (T / price - 1) if T and price else None,
             "eps": last_eps, "track": track, "origin": origin, "outlet": outlet}
    has_time = bool(a.get("at")) and int(a["at"]) % 86400 != 0
    event_at = (datetime.fromtimestamp(int(a["at"]), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if has_time else a["date"])
    return row(key=f"anr:{tk}:{a['date']}:{firm_key(firm)}", kind="analyst", ticker=tk, market=market, event_at=event_at, has_time=has_time,
               title=title, ds=ds, facts=facts, source=source if origin != "headline" else (outlet or source), origin=origin, url=url,
               regions=_region(market), alert=k in ("up", "down", "init") or (chg is not None and abs(chg) >= 0.15), scope=scope)


def earnings_story(tk: str, name: str | None, cur: str | None, q: dict, *, rec: dict | None = None, target: dict | None = None,
                   actuals: list[dict] | None = None, aliases: list | None = None, url: str | None = None,
                   source: str = "Yahoo Finance (não oficial, uso pessoal)", scope: str = "public",
                   reported_at: str | None = None) -> dict | None:
    """The quarter `q` ({end, reported, actual, estimate, label}) of eeg.parse actuals as a story row. reported_at: the
    release's own time (UTC ISO) when the source has it; the story is dated by it instead of the day."""
    a, e = q.get("actual"), q.get("estimate")
    v = earnings_verdict(a, e)
    if v is None or not q.get("reported"):
        return None
    cur = cur or ("BRL" if _market(tk) == "BR" else "USD")
    full, short = pretty_name(name) or tk, short_name(name, tk.split(".")[0])
    label = q.get("label") or day_text(q["end"], "en")
    surprise = (a / e - 1) if e and e > 0 else None
    title, ds = {}, {}
    for lang in ("pt", "en"):
        m = lambda x: money(x, cur, lang)  # noqa: E731
        if lang == "en":
            title["en"] = f"{short} {label} EPS {m(a)} vs. Est. {m(e)}"
            how = {"beat": "topping", "miss": "trailing", "inline": "in line with"}[v]
            lead = (f"{full} reported earnings per share of {m(a)} for the quarter ended {day_text(q['end'], 'en')}, {how} the average estimate of {m(e)}"
                    + (f" ({pct(surprise, 'en', True)})" if surprise is not None and v != "inline" else "") + ".")
        else:
            title["pt"] = f"{short}: LPA de {m(a)} no {label}; consenso {m(e)}"
            how = {"beat": "acima da", "miss": "abaixo da", "inline": "em linha com a"}[v]
            lead = (f"{full} divulgou lucro por ação de {m(a)} no trimestre encerrado em {day_text(q['end'], 'pt')}, {how} estimativa média de {m(e)}"
                    + (f" ({pct(surprise, 'pt', True)})" if surprise is not None and v != "inline" else "") + ".")
        hist = [x for x in (actuals or []) if x.get("actual") is not None][-4:][::-1]
        table = None
        if len(hist) >= 2:
            table = {"caption": f"LPA dos últimos trimestres de {ticker_label(tk)}:" if lang == "pt" else f"EPS of the last quarters of {ticker_label(tk)}:",
                     "cols": ["Trimestre", "Divulgado", "LPA", "Estimativa", "Surpresa"] if lang == "pt" else ["Quarter", "Reported", "EPS", "Estimate", "Surprise"],
                     "rows": [[x.get("label") or x["end"], day_text(x.get("reported"), lang) or "—", m(x.get("actual")), m(x.get("estimate")),
                               pct(x["surprise"], lang, True) if x.get("surprise") is not None else ("n/d" if lang == "pt" else "n/a")] for x in hist],
                     "num": [2, 3, 4]}
        links = [{"label": "Ver estimativas (EE)" if lang == "pt" else "View estimates (EE)", "cmd": f"{tk} EE", "head": True},
                 {"label": "estimativa média" if lang == "pt" else "average estimate", "cmd": f"{tk} EE"}]
        ds[lang] = _ds(lead, [_consensus_bullet(rec, target, cur, lang)], table, links)
    market = _market(tk)
    facts = {"ticker": tk, "name": full, "quarter": q, "currency": cur, "surprise": surprise, "verdict": v}
    return row(key=f"ern:{tk}:{q['end']}", kind="earnings", ticker=tk, market=market, event_at=reported_at or q["reported"], has_time=bool(reported_at), title=title, ds=ds,
               facts=facts, source=source, origin="yahoo", url=url, regions=_region(market),
               alert=surprise is not None and abs(surprise) >= 0.10, aliases=aliases, scope=scope)


COUNTRY = {"BR": ("Brasil", "Brazil"), "US": ("EUA", "US"), "EU": ("Zona do euro", "Euro Area"), "CN": ("China", "China"),
           "GB": ("Reino Unido", "UK"), "UK": ("Reino Unido", "UK"), "JP": ("Japão", "Japan"), "DE": ("Alemanha", "Germany")}
MACRO_REGION = {"BR": ["BR"], "US": ["NA"], "CA": ["NA"], "MX": ["NA"], "EU": ["EMEA"], "GB": ["EMEA"], "UK": ["EMEA"], "DE": ["EMEA"],
                "FR": ["EMEA"], "CN": ["APAC"], "JP": ["APAC"], "AU": ["APAC"]}


def _val(v: float, unit: str | None, lang: str) -> str:
    u = (unit or "").strip()
    d = 2 if abs(v) < 10 and v != round(v) and abs(v * 10 - round(v * 10)) > 1e-9 else (1 if v != round(v) else 0)
    s = fmt(v, lang, d)
    return f"{s}%" if u == "%" else f"{s}{u}" if u in ("K", "M", "B", "T") else f"{s} {u}" if u else s


def macro_story(r: dict) -> dict | None:
    """One SURP release row (actual, consensus, prior, s, z…) as a story row."""
    c = r.get("consensus") or {}
    a = r.get("actual")
    if a is None or c.get("value") is None:
        return None
    unit = r.get("actual_unit") or c.get("unit")
    cpt, cen = COUNTRY.get(r["country"], (r["country"], r["country"]))
    when = r.get("release_at") or r.get("actual_seen_at")
    s = r.get("s")
    z = r.get("z")
    title, ds = {}, {}
    for lang in ("pt", "en"):
        name = (r.get("title_pt") if lang == "pt" else r.get("title_en")) or r.get("title_en") or r["indicator"]
        ctry = cpt if lang == "pt" else cen
        ref = r.get("ref") or ""
        av, cv = _val(a, unit, lang), _val(c["value"], c.get("unit") or unit, lang)
        # s is None when SURP could not compare the two (units differ): no above/below/in-line claim then
        side = None if s is None else "inline" if abs(s) < 1e-9 else "above" if s > 0 else "below"
        prior = _val(r["prior"], r.get("prior_unit") or unit, lang) if r.get("prior") is not None else None
        if lang == "en":
            title["en"] = f"{ctry} {name}" + (f" ({ref})" if ref else "") + f": {av}; Est. {cv}"
            lead = (f"{name} came in at {av}" + (f" for {ref}" if ref else "")
                    + (f", {dict(above='above', below='below', inline='in line with')[side]} the consensus of {cv} ({c.get('source')})" if side
                       else f"; the consensus was {cv} ({c.get('source')}), in a different unit")
                    + (f"; prior {prior}" if prior else "") + ".")
            bl = [f"Surprise of {fmt(s, 'en', 2)} ({fmt(z, 'en', 1)} standard deviations of past surprises)." if s is not None and z is not None else
                  (f"Surprise of {fmt(s, 'en', 2)}." if s is not None else None),
                  {"text": f"Consensus as captured before the release from {c.get('source')}.",
                   "tip": "SURP keeps the last consensus snapshot taken before the release (point in time); later revisions are ignored."}]
            links = [{"label": "View surprise history (SURP)", "cmd": "SURP", "head": True}]
        else:
            title["pt"] = f"{ctry}: {name}" + (f" ({ref})" if ref else "") + f" em {av}; consenso {cv}"
            lead = (f"{name} saiu em {av}" + (f" em {ref}" if ref else "")
                    + (f", {dict(above='acima do', below='abaixo do', inline='em linha com o')[side]} consenso de {cv} ({c.get('source')})" if side
                       else f"; o consenso era {cv} ({c.get('source')}), em outra unidade")
                    + (f"; anterior {prior}" if prior else "") + ".")
            bl = [f"Surpresa de {fmt(s, 'pt', 2)} ({fmt(z, 'pt', 1)} desvios-padrão das surpresas anteriores)." if s is not None and z is not None else
                  (f"Surpresa de {fmt(s, 'pt', 2)}." if s is not None else None),
                  {"text": f"Consenso capturado antes da divulgação ({c.get('source')}).",
                   "tip": "O SURP guarda o último consenso capturado antes da divulgação (no tempo); revisões posteriores não contam."}]
            links = [{"label": "Ver o histórico de surpresas (SURP)", "cmd": "SURP", "head": True}]
        ds[lang] = _ds(lead, bl, None, links)
    facts = {k: r.get(k) for k in ("rid", "indicator", "country", "ref", "actual", "actual_unit", "prior", "s", "z", "release_at", "actual_seen_at")}
    facts["consensus"] = {k: c.get(k) for k in ("source", "value", "unit", "captured_at", "origin")}
    return row(key=f"mac:{r['rid']}", kind="macro", ticker=None, market=r["country"], event_at=when, has_time=bool(when and "T" in when),
               title=title, ds=ds, facts=facts, source="SURP", origin="surprise", regions=MACRO_REGION.get(r["country"], []), macro=True,
               alert=(z is not None and abs(z) >= 1.5) or (r.get("importance") or 0) >= 3)


def move_story(m: dict, market: str, session: str, *, cur: str | None = None, since: str | None = None,
               related: list[dict] | None = None, closed_at: str | None = None) -> dict | None:
    """A large move of a liquid name ({ticker, name, close, change_pct, traded, sector}) on `session` (local date).
    closed_at: the session's close (UTC ISO) once it is over: the story is then dated at the close and written in the
    past tense; while the session runs it is dated when first seen."""
    chg = m.get("change_pct")
    if chg is None or abs(chg) < MOVE_MIN or not m.get("ticker"):
        return None
    tk = m["ticker"]
    cur = cur or m.get("currency") or ("BRL" if market == "B3" else "USD")
    full, short = pretty_name(m.get("name")) or tk, short_name(m.get("name"), tk.split(".")[0])
    up = chg > 0
    title, ds = {}, {}
    for lang in ("pt", "en"):
        x = pct(abs(chg), lang)
        if lang == "en":
            verb = ("Jumps" if up else "Slumps") if abs(chg) >= 0.10 else ("Rises" if up else "Falls")
            title["en"] = f"{short} {verb} {x}" + (f", Most Since {day_text(since, 'en')}" if since else "")
            lead = f"{full} {'rose' if up else 'fell'} {x} to {money(m.get('close'), cur, 'en')}" + (f", with {big(m.get('traded'), cur, 'en')} traded" if m.get("traded") else "") + "."
            bl = [f"Biggest {'gain' if up else 'drop'} since {day_text(since, 'en')} {since[:4]} (local price history)." if since else None,
                  f"Sector: {m['sector']}." if m.get("sector") else None]
            links = [{"label": "View the movers (MOST)", "cmd": "MOST" if market == "B3" else "MOST US", "head": True}]
        else:
            verb = ("dispara" if up else "despenca") if abs(chg) >= 0.10 else ("sobe" if up else "cai")
            title["pt"] = f"{short} {verb} {x}" + (f", maior {'alta' if up else 'queda'} desde {day_text(since, 'pt')}" if since else "")
            lead = (f"{full} {('subiu' if up else 'caiu') if closed_at else ('subia' if up else 'caía')} {x}, a {money(m.get('close'), cur, 'pt')}"
                    + (f", com {big(m.get('traded'), cur, 'pt')} negociados" if m.get("traded") else "") + ".")
            bl = [f"Maior {'alta' if up else 'queda'} desde {day_text(since, 'pt')} de {since[:4]} (histórico local de preços)." if since else None,
                  f"Setor: {m['sector']}." if m.get("sector") else None]
            links = [{"label": "Ver as maiores altas e baixas (MOST)", "cmd": "MOST" if market == "B3" else "MOST US", "head": True}]
        for s in (related or [])[:2]:
            links.append({"label": s["title"], "url": s.get("url")})
            bl.append(s["title"])
        ds[lang] = _ds(lead, bl, None, links)
    mk = "US" if market == "US" else "BR"
    facts = {"ticker": tk, "change_pct": chg, "close": m.get("close"), "traded": m.get("traded"), "session": session, "since": since,
             "source": m.get("_source")}
    return row(key=f"mov:{tk}:{session}", kind="moves", ticker=tk, market=mk, event_at=closed_at, has_time=True, title=title, ds=ds, facts=facts,
               source=m.get("_source") or "MOST", origin="movers", regions=_region(mk), alert=abs(chg) >= MOVE_ALERT)


def biggest_since(closes: list[dict], chg: float, today: str, min_gap: int = 20) -> str | None:
    """The last session before today whose daily move was at least as large in the same direction, when it is at least
    `min_gap` sessions back; None without 60 sessions of history, when the last such day is too recent to be news, or
    when the history has none (then nothing is said: no 'record' claim beyond the local data)."""
    pts = [c for c in sorted(closes, key=lambda c: c["date"]) if c.get("close") and c["date"] < today]
    if len(pts) < 60:
        return None
    for i in range(len(pts) - 1, 0, -1):
        r = pts[i]["close"] / pts[i - 1]["close"] - 1
        if r >= chg if chg > 0 else r <= chg:
            return pts[i]["date"] if len(pts) - 1 - i >= min_gap else None
    return None


DIV_LABEL = {"JCP": ("JCP", "Interest on Equity"), "DIVIDENDO": ("dividendos", "Dividend"), "RENDIMENTO": ("rendimentos", "Distribution"),
             "AMORTIZACAO": ("amortização", "Capital Return"), "AMORTIZAÇÃO": ("amortização", "Capital Return")}


def dividend_story(tk: str, name: str | None, cur: str, items: list[dict], last_close: dict | None) -> dict | None:
    """Installments approved together ({label, rate, approved, ex_date, pay_date}) as one story row."""
    items = sorted((i for i in items if i.get("rate")), key=lambda i: (i.get("ex_date") or "", i.get("pay_date") or ""))
    if not items:
        return None
    first = items[0]
    label = (first.get("label") or "DIVIDENDO").upper()
    lpt, len_ = DIV_LABEL.get(label, (label.lower(), label.title()))
    total = sum(i["rate"] for i in items)
    full, short = pretty_name(name) or tk, short_name(name, tk)
    px = (last_close or {}).get("close")
    title, ds = {}, {}
    for lang in ("pt", "en"):
        m = lambda v: money(v, cur, lang)  # noqa: E731
        ex = day_text(first.get("ex_date"), lang)
        pay = day_text(first.get("pay_date"), lang)
        if lang == "en":
            title["en"] = f"{short} Declares {len_} of {m(total)}/Share" + (f"; Cum-Date {ex}" if ex else "")
            lead = (f"{full} approved {len_.lower()} of {m(total)} per share" + (f" in {len(items)} installments" if len(items) > 1 else "")
                    + (f"; last day with rights {ex}" if ex else "") + (f", payment {pay}" if pay else "") + ".")
            bl = [f"Yield of {pct(total / px, 'en', digits=2)} on the last close ({m(px)})." if px else None,
                  "Interest on equity is gross (withholding tax applies)." if label == "JCP" else None]
        else:
            title["pt"] = f"{short} declara {lpt} de {m(total)} por ação" + (f"; data-com {ex}" if ex else "")
            lead = (f"{full} aprovou {lpt} de {m(total)} por ação" + (f" em {len(items)} parcelas" if len(items) > 1 else "")
                    + (f"; data-com {ex}" if ex else "") + (f", pagamento em {pay}" if pay else "") + ".")
            bl = [f"Rendimento de {pct(total / px, 'pt', digits=2)} sobre o último fechamento ({m(px)})." if px else None,
                  "JCP é valor bruto (há retenção de IR)." if label == "JCP" else None]
        table = None
        if len(items) > 1:
            table = {"caption": "Parcelas:" if lang == "pt" else "Installments:",
                     "cols": ["Data-com", "Pagamento", "Valor"] if lang == "pt" else ["Cum-date", "Payment", "Amount"],
                     "rows": [[day_text(i.get("ex_date"), lang) or "—", day_text(i.get("pay_date"), lang) or "—", m(i["rate"])] for i in items], "num": [2]}
        links = [{"label": "Ver proventos (DIV)" if lang == "pt" else "View dividends (DIV)", "cmd": f"{tk} DIV", "head": True}]
        ds[lang] = _ds(lead, bl, table, links)
    facts = {"ticker": tk, "label": label, "total": total, "items": items, "last_close": last_close}
    return row(key=f"div:{tk}:{first.get('approved')}:{slug(label)}", kind="dividends", ticker=tk, market="BR", event_at=first.get("approved"),
               has_time=False, title=title, ds=ds, facts=facts, source="brapi (DVDCAL)", origin="dvdcal", regions=["BR"])


MNA_TYPE = {"tender_offer": ("oferta pública de aquisição", "Tender Offer"), "going_private": ("fechamento de capital", "Going-Private Deal"),
            "merger_agreement": ("acordo de fusão", "Merger Agreement"), "merger_proxy": ("proxy de fusão", "Merger Proxy"),
            "acquisition_agreement": ("acordo de aquisição", "Acquisition Agreement"), "completion": ("conclusão de operação", "Deal Completion"),
            "termination": ("rescisão de acordo", "Deal Termination"), "opa": ("OPA", "Tender Offer"),
            "incorporacao_acoes": ("incorporação de ações", "Share Merger"), "fusao": ("fusão", "Merger"),
            "alienacao_controle": ("alienação de controle", "Sale of Control"), "incorporacao": ("incorporação", "Merger"),
            "combinacao": ("combinação de negócios", "Business Combination"), "cisao": ("cisão", "Spin-Off"),
            "aquisicao": ("aquisição", "Acquisition"), "joint_venture": ("joint venture", "Joint Venture"),
            "alienacao": ("venda de ativos", "Asset Sale"), "mou": ("memorando de entendimentos", "Memorandum of Understanding")}
MNA_STATUS = {"announced": ("anunciada", "Announced"), "pending": ("em andamento", "Pending"), "completed": ("concluída", "Completed"),
              "terminated": ("encerrada", "Terminated")}


def mna_story(d: dict) -> dict | None:
    """A deal of mna.deals (high confidence) as a story row, one per status."""
    party = d.get("target") or d.get("party") or d.get("acquirer") or {}
    if not party.get("name") or d.get("internal"):
        return None
    tgt, acq = party["name"], (d.get("acquirer") or {}).get("name")
    tpt, ten = MNA_TYPE.get(d.get("type") or "", (str(d.get("type") or "operação").replace("_", " "), str(d.get("type") or "deal").replace("_", " ").title()))
    st = d.get("status") or "announced"
    spt, sen = MNA_STATUS.get(st, (st, st.title()))
    f0 = (d.get("filings") or [{}])[0]
    tk = party.get("ticker") or (d.get("tickers") or [None])[0]
    tk = f"{tk}.US" if tk and d.get("market") == "US" and not tk.endswith(".US") else tk
    v = d.get("value") or {}
    cur = v.get("currency") or ("USD" if d.get("market") == "US" else "BRL")
    title, ds = {}, {}
    for lang in ("pt", "en"):
        if lang == "en":
            title["en"] = f"{short_name(tgt, tgt)}: {ten} {sen}" + (f" with {short_name(acq, acq)}" if acq and acq != tgt else "")
            lead = f"{tgt} filed {f0.get('form') or 'a filing'} on {day_text(f0.get('date'), 'en')}: {f0.get('title') or ten}."
            bl = [f"Stated value: {big(v['amount'], cur, 'en') if v.get('kind') != 'per_share' else money(v['amount'], cur, 'en') + ' per share'}." if v.get("amount") else None,
                  {"text": f"Classified from the filing's form and keywords (confidence: {d.get('confidence')}).",
                   "tip": "MNA classifies SEC deal filings and CVM material facts by form and keywords: false positives and misses happen."}]
            links = [{"label": "View the deal (MNA)", "cmd": "MNA", "head": True}] + ([{"label": "Open the filing", "url": f0["link"]}] if f0.get("link") else [])
        else:
            title["pt"] = f"{short_name(tgt, tgt)}: {tpt} {spt}" + (f" com {short_name(acq, acq)}" if acq and acq != tgt else "")
            lead = f"{tgt} protocolou {f0.get('form') or 'um documento'} em {day_text(f0.get('date'), 'pt')}: {f0.get('title') or tpt}."
            bl = [f"Valor informado: {big(v['amount'], cur, 'pt') if v.get('kind') != 'per_share' else money(v['amount'], cur, 'pt') + ' por ação'}." if v.get("amount") else None,
                  {"text": f"Classificado pelo formulário e por palavras-chave (confiança: {dict(high='alta', medium='média', low='baixa').get(d.get('confidence'), d.get('confidence'))}).",
                   "tip": "O MNA classifica documentos da SEC e fatos relevantes da CVM por formulário e palavras-chave: há falsos positivos e omissões."}]
            links = [{"label": "Ver a operação (MNA)", "cmd": "MNA", "head": True}] + ([{"label": "Abrir o documento", "url": f0["link"]}] if f0.get("link") else [])
        rows_ = [[day_text(f.get("date"), lang), f.get("form") or "", (f.get("title") or "")[:70]] for f in (d.get("filings") or [])[:4]]
        table = {"caption": "Documentos:" if lang == "pt" else "Filings:", "cols": ["Data", "Formulário", "Assunto"] if lang == "pt" else ["Date", "Form", "Subject"],
                 "rows": rows_, "num": []} if len(rows_) > 1 else None
        ds[lang] = _ds(lead, bl, table, links)
    mk = "US" if d.get("market") == "US" else "BR"
    facts = {k: d.get(k) for k in ("id", "market", "type", "status", "confidence", "value", "first", "last")}
    return row(key=f"mna:{d['id']}:{st}", kind="mna", ticker=tk, market=mk, event_at=d.get("last"), has_time=False, title=title, ds=ds, facts=facts,
               source="SEC EDGAR" if mk == "US" else "CVM", origin="mna", url=f0.get("link"), regions=_region(mk), alert=True)


# ------------------------------------------------------------------ headlines (pure)

_N = r"\d[\d.,]*\d|\d"
_FIRM = r"(?P<firm>[A-Z][\w&.'’\-]*(?: [A-Z&][\w&.'’\-]*){0,4})"
_CO = r"(?P<co>[^,:;|]{2,40}?)"
_GRADE_PT = r"(?P<to>compra forte|compra|neutr[oa]|venda|manuten[çc][ãa]o|outperform|underperform|overweight|underweight|equal[- ]weight|market[- ]perform)"
_GRADE_EN = (r"(?P<to>strong buy|buy|outperform|overweight|neutral|hold|equal[- ]weight|market[- ]perform|sector[- ]perform|peer[- ]perform|"
             r"in[- ]line|underperform|underweight|sell|reduce)")
HEADLINE_RX = [
    # PT: "<Casa> eleva preço-alvo da <Empresa> para R$ 45,50" / "... de R$ 40 para R$ 45" / "..., ante R$ 40"
    ("pt", "pt", re.compile(rf"^{_FIRM} (?P<verb>eleva|aumenta|sobe|melhora|corta|reduz|rebaixa|diminui) (?:o |seu )?pre[çc]o[- ]alvo "
                            rf"(?:de |da |do |das |dos |para (?:a |o |as |os )?)?{_CO} (?:de R\$ ?(?P<from>{_N}) )?(?:para|a) R\$ ?(?P<to_px>{_N})"
                            rf"(?:,? (?:ante|de|contra) R\$ ?(?P<from2>{_N}))?", re.I)),
    # PT: "<Casa> eleva recomendação da <Empresa> para compra"
    ("pt", "grade", re.compile(rf"^{_FIRM} (?P<verb>eleva|melhora|rebaixa|corta|reduz) (?:a )?recomenda[çc][ãa]o (?:de |da |do |para (?:a |o )?)?{_CO} "
                               rf"para {_GRADE_PT}\b", re.I)),
    ("pt", "init", re.compile(rf"^{_FIRM} inicia (?:a )?cobertura (?:de |da |do |das |dos ){_CO} com recomenda[çc][ãa]o (?:de )?{_GRADE_PT}\b", re.I)),
    # EN: "<Firm> raises <Co> price target to $X from $Y"
    ("en", "pt", re.compile(rf"^{_FIRM} (?P<verb>raises|lifts|boosts|hikes|cuts|lowers|trims|slashes|reduces) {_CO}(?:'s|’s)? "
                            rf"(?:price target|PT|target price|price objective)(?: to (?:US)?\$(?P<to_px>{_N}))?(?: from (?:US)?\$(?P<from>{_N}))?", re.I)),
    # EN: "<Co> PT raised to $X from $Y at <Firm>"
    ("en", "pt2", re.compile(rf"^{_CO} (?:PT|price target) (?P<verb>raised|lifted|boosted|cut|lowered|trimmed) to (?:US)?\$(?P<to_px>{_N})"
                             rf"(?: from (?:US)?\$(?P<from>{_N}))? (?:at|by) {_FIRM}", re.I)),
    # EN: "<Co> upgraded to buy at <Firm>"
    ("en", "grade2", re.compile(rf"^{_CO} (?P<verb>upgraded|downgraded) to {_GRADE_EN} (?:at|by) {_FIRM}", re.I)),
    # EN: "<Firm> upgrades <Co> to buy"
    ("en", "grade", re.compile(rf"^{_FIRM} (?P<verb>upgrades|downgrades) {_CO} to {_GRADE_EN}\b", re.I)),
    ("en", "init", re.compile(rf"^{_FIRM} (?:initiates|starts|begins) (?:coverage (?:of|on) )?{_CO} (?:at|with(?: an?)?) {_GRADE_EN}\b", re.I)),
]
_UP = re.compile(r"^(eleva|aumenta|sobe|melhora|raises|lifts|boosts|hikes|upgrades?|upgraded|raised|lifted|boosted)$", re.I)
_NOT_FIRM = re.compile(r"\b(?:fed|copom|governo|government|bc|banco central|ibovespa|petrobras eleva pre[çc]o)\b", re.I)


def parse_amount(s: str | None, lang: str) -> float | None:
    """'45,50' (pt) → 45.5, '1.234,56' → 1234.56, '148.50' → 148.5, '1,234.5' → 1234.5."""
    if not s:
        return None
    s = s.strip().rstrip(".,")
    if "," in s and "." in s:
        dec = "," if s.rfind(",") > s.rfind(".") else "."
    elif "," in s:
        dec = "," if lang == "pt" or len(s.split(",")[-1]) != 3 else ""
    elif "." in s:
        dec = "." if lang == "en" or len(s.split(".")[-1]) != 3 else ""
    else:
        dec = ""
    thou = {",": ".", ".": ",", "": ",." if lang == "en" else ".,"}[dec]
    for ch in thou:
        if ch != dec:
            s = s.replace(ch, "")
    if dec == ",":
        s = s.replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def parse_headline(title: str) -> dict | None:
    """A rating or target action in a headline: {lang, firm, co, kind, to, target, prior_target, cur} or None (strict).
    cur: the currency the target is written in (the PT patterns match only R$, the EN ones only $ / US$); None without
    a target."""
    t = re.sub(r"\s+", " ", (title or "").strip())
    for lang, what, rx in HEADLINE_RX:
        m = rx.search(t)
        if not m:
            continue
        g = m.groupdict()
        firm = (g.get("firm") or "").strip()
        if not firm or len(firm) > 40 or _NOT_FIRM.search(firm):
            continue
        verb = g.get("verb") or ""
        up = bool(_UP.match(verb))
        if what in ("pt", "pt2"):
            tp = parse_amount(g.get("to_px"), lang)
            if tp is None:
                continue
            kind, action = ("pt_up" if up else "pt_down"), "main"
            ta = "Raises" if up else "Lowers"
            prior = parse_amount(g.get("from") or g.get("from2"), lang)
            return {"lang": lang, "firm": firm, "co": g["co"].strip(), "kind": kind, "action": action, "target_action": ta, "to": None,
                    "target": tp, "prior_target": prior, "cur": "BRL" if lang == "pt" else "USD"}
        to = (g.get("to") or "").strip()
        if what == "init":
            return {"lang": lang, "firm": firm, "co": g["co"].strip(), "kind": "init", "action": "init", "target_action": None,
                    "to": to, "target": None, "prior_target": None, "cur": None}
        return {"lang": lang, "firm": firm, "co": g["co"].strip(), "kind": "up" if up else "down", "action": "up" if up else "down",
                "target_action": None, "to": to, "target": None, "prior_target": None, "cur": None}
    return None


# ------------------------------------------------------------------ storage

COLS = ("key", "kind", "ticker", "market", "event_at", "has_time", "first_seen", "updated_at", "title_pt", "title_en", "ds_pt", "ds_en",
        "facts", "url", "source", "origin", "regions", "macro", "alert", "aliases", "scope", "digest", "version")


def upsert(rows_: list[dict], now: str | None = None) -> int:
    """Insert or update by key; a headline-mined row never overwrites a Yahoo one; a personal row never turns a public
    one personal. Returns the rows written or changed."""
    now = now or now_iso()
    n = 0
    with _write:
        conn = _db()
        for r in rows_:
            if not r:
                continue
            old = conn.execute("SELECT origin, digest, scope FROM datawire_story WHERE key=?", (r["key"],)).fetchone()
            if old is None and r["kind"] == "analyst" and r["origin"] in ("yahoo", "headline"):
                # a headline is dated by its UTC publication day: the same action may sit one day off the Yahoo one
                near_ = _analyst_neighbours(r["key"])
                if near_:
                    marks = ",".join("?" * len(near_))
                    if r["origin"] == "headline":
                        if conn.execute(f"SELECT 1 FROM datawire_story WHERE origin='yahoo' AND key IN ({marks})", near_).fetchone():
                            continue
                    else:
                        conn.execute(f"DELETE FROM datawire_story WHERE origin='headline' AND key IN ({marks})", near_)
            if old is None:
                vals = {**r, "first_seen": now, "updated_at": now}
                conn.execute(f"INSERT INTO datawire_story ({','.join(COLS)}) VALUES ({','.join('?' * len(COLS))})", [vals.get(c) for c in COLS])
                n += 1
                continue
            if old["origin"] == "yahoo" and r["origin"] == "headline":
                continue
            scope = "public" if "public" in (old["scope"], r["scope"]) else r["scope"]
            if old["digest"] == r["digest"] and old["scope"] == scope:
                continue
            sets = [c for c in COLS if c not in ("key", "first_seen", "updated_at", "scope")]
            conn.execute(f"UPDATE datawire_story SET {', '.join(f'{c}=?' for c in sets)}, scope=?, updated_at=? WHERE key=?",
                         [r.get(c) for c in sets] + [scope, now, r["key"]])
            n += 1
        conn.commit()
    return n


def _analyst_neighbours(key: str) -> list[str]:
    """anr:<tk>:<day>:<firm> → the keys of the same firm and security one day before and after."""
    head, _, rest = key.partition(":")
    try:
        tk, day, fk = rest.rsplit(":", 2)
        d = date.fromisoformat(day)
    except ValueError:
        return []
    if head != "anr":
        return []
    return [f"anr:{tk}:{(d + timedelta(days=i)).isoformat()}:{fk}" for i in (-1, 1)]


def prune(days: int = KEEP_DAYS) -> int:
    cut = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    with _write:
        conn = _db()
        cur = conn.execute("DELETE FROM datawire_story WHERE first_seen < ? AND coalesce(event_at, first_seen) < ?", (cut, cut))
        conn.commit()
        return cur.rowcount


def _gen_state(gen: str) -> dict:
    r = _db().execute("SELECT * FROM datawire_state WHERE gen=?", (gen,)).fetchone()
    return dict(r) if r else {"gen": gen, "cursor": None, "last_run": None, "last_ok": None, "last_error": None, "payload": None}


def _save_state(gen: str, **kw) -> None:
    s = {**_gen_state(gen), **kw}
    with _write:
        conn = _db()
        conn.execute("INSERT INTO datawire_state (gen, cursor, last_run, last_ok, last_error, payload) VALUES (?,?,?,?,?,?) "
                     "ON CONFLICT(gen) DO UPDATE SET cursor=excluded.cursor, last_run=excluded.last_run, last_ok=excluded.last_ok, "
                     "last_error=excluded.last_error, payload=excluded.payload",
                     (gen, s["cursor"], s["last_run"], s["last_ok"], s["last_error"], s["payload"]))
        conn.commit()


def status() -> dict:
    """Last run of each generator (FIRS notes, the settings dialog)."""
    if config.MODE == "fixtures":
        return {"mode": "fixtures", "poller": False, "gens": {}, "note": "fixtures: DEMO3"}
    try:
        gens = {r["gen"]: {k: r[k] for k in ("last_run", "last_ok", "last_error")} | {"count": (json.loads(r["payload"] or "{}") or {}).get("count")}
                for r in _db().execute("SELECT * FROM datawire_state")}
        total = _db().execute("SELECT COUNT(*) FROM datawire_story").fetchone()[0]
    except Exception as e:  # noqa: BLE001 — the status never fails a screen
        return {"mode": config.MODE, "poller": _state["poller"], "gens": {}, "error": str(e)}
    return {"mode": config.MODE, "poller": _state["poller"], "running": _state["running"], "last_round": _state["last_round"],
            "on_demand_only": _test_profile(), "stories": total, "gens": gens}


# ------------------------------------------------------------------ generators (fetching)

def _test_profile() -> bool:
    """A dev or test profile: the Yahoo sweep, dividends and M&A run only on demand."""
    return config.PROFILE in ("dev", "test")


def _bdays_back(today: date, n: int) -> date:
    d = today
    while n > 0:
        d -= timedelta(days=1)
        if d.weekday() < 5:
            n -= 1
    return d


def universe() -> list[str]:
    """US100 (S&P 100-style) + IBOV members: the names swept for analyst and earnings stories."""
    out: list[str] = []
    try:
        from .lean.universes import US100
        out += [f"{s}.US" for s in (US100.split() if isinstance(US100, str) else US100)]
    except Exception:  # noqa: BLE001
        pass
    try:
        from . import members
        out += sorted(members.weights("IBOV"))
    except Exception:  # noqa: BLE001 — B3 offline: the US names alone
        pass
    return list(dict.fromkeys(out))


def _yahoo(ticker: str) -> tuple[dict, str, dict]:
    """(snapshot as analyst.build gives it, fetched, raw quoteSummary) from the shared cache."""
    from . import analyst, ee, eeg
    from .sources import yahoo
    symbol, panel_id, market = eeg.yahoo_symbol(ticker)
    res, fetched, _ = yahoo.summary_cached(symbol, ee.MODULES, False)
    return analyst.build(res, fetched, panel_id, symbol, market), fetched, res


def _closes(ticker: str, cache: dict) -> list[dict] | None:
    if ticker in cache:
        return cache[ticker]
    from . import eeg
    pts, _, err = eeg.prices(ticker, date.today() - timedelta(days=400))
    cache[ticker] = pts if not err else None
    return cache[ticker]


def _sec_202() -> list[dict]:
    """8-K item 2.02 rows of EDGAR's current feed (newspages' cache); [] without the user's SEC contact."""
    if not config.SEC_USER_AGENT:
        return []
    from . import newspages
    try:
        return [s for s in newspages.sec_8k() if "Item 2.02" in (s.get("summary") or "")]
    except (SourceError, LookupError, ValueError, OSError):
        return []


def analyst_rows(ticker: str, *, days: int = ANALYST_DAYS, today: date | None = None, closes_cache: dict | None = None,
                 tracks_left: list | None = None, scope: str = "public", k8: list[dict] | None = None) -> list[dict]:
    """Analyst and earnings stories of one security from its Yahoo answer."""
    from . import analyst, eeg
    today = today or date.today()
    snap, fetched, res = _yahoo(ticker)
    tk = snap["ticker"]
    since = _bdays_back(today, days).isoformat()
    every = analyst.actions(res, limit=10_000)  # untrimmed: the firm's whole history for the track record
    actuals = eeg.parse(res, fetched)["actuals"]
    last = next((q for q in reversed(actuals) if q.get("actual") is not None), None)
    out = []
    closes_cache = closes_cache if closes_cache is not None else {}
    for a in [x for x in every if x["date"] >= since]:
        track = None
        if tk not in closes_cache and tracks_left is not None:
            if tracks_left[0] <= 0:
                closes_cache[tk] = None  # this round's budget of price histories is spent: no track record bullet
            else:
                tracks_left[0] -= 1
        closes = _closes(tk, closes_cache)
        if closes:
            track = track_record([x for x in every if x["firm"] == a["firm"]], closes, today)
        out.append(analyst_story(tk, snap["name"], snap["currency"], a, price=snap["price"], price_at=fetched, last_eps=last,
                                 rec=snap["rec"], target=snap["target"], history=[x for x in every if x["date"] <= a["date"]],
                                 track=track, today=today, source=snap["source"], scope=scope))
    if last and last.get("reported") and last["reported"] >= since:
        aliases = [s["key"] for s in k8 or [] if ticker_match_one(s.get("tickers") or [], tk) and near(s.get("published_at"), last["reported"], 3)]
        out.append(earnings_story(tk, snap["name"], snap["currency"], last, rec=snap["rec"], target=snap["target"], actuals=actuals,
                                  aliases=aliases, source=snap["source"], scope=scope, reported_at=reported_at(res, last["end"])))
    return [r for r in out if r]


def reported_at(res: dict, end: str) -> str | None:
    """The release time of the quarter ending `end` in Yahoo's earningsChart (reportedDate is an epoch with the clock
    time; eeg.parse keeps only the day). None when the epoch is a bare date (midnight UTC) or missing."""
    try:
        chart = ((res.get("earnings") or {}).get("earningsChart") or {}).get("quarterly") or []
    except AttributeError:
        return None
    for q in chart:
        pe, rd = (q.get("periodEndDate") or {}).get("raw"), (q.get("reportedDate") or {}).get("raw")
        if pe and rd and (date(1970, 1, 1) + timedelta(days=int(pe // 86400))).isoformat() == end and int(rd) % 86400:
            return datetime.fromtimestamp(int(rd), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return None


def near(iso: str | None, day: str, days: int) -> bool:
    try:
        return abs((date.fromisoformat((iso or "")[:10]) - date.fromisoformat(day[:10])).days) <= days
    except ValueError:
        return False


def ticker_match_one(tickers: list[str], want: str) -> bool:
    norm = lambda t: re.sub(r"(?:-USD)?\.CRYPTO$|\.US$|\.IDX$", "", t.upper())  # noqa: E731
    return any(norm(t) == norm(want) for t in tickers)


def gen_analyst(*, force_all: bool = False) -> int:
    """One slice of the universe sweep (SWEEP_PER_ROUND names, YAHOO_GAP between them)."""
    names = universe()
    if not names:
        return 0
    st = _gen_state("analyst")
    i = int(st["cursor"] or 0) % len(names)
    batch = names if force_all else (names + names)[i:i + SWEEP_PER_ROUND]
    cache: dict = {}
    left = [TRACK_TRACKS_PER_ROUND]
    k8 = _sec_202()
    n = errors = 0
    for j, t in enumerate(batch):
        if j:
            time.sleep(YAHOO_GAP)
        try:
            n += upsert(analyst_rows(t, closes_cache=cache, tracks_left=left, k8=k8))
        except (SourceError, LookupError, ValueError, KeyError, TypeError) as e:
            errors += 1
            if errors > 8 and errors > j / 2:  # Yahoo is refusing: stop the slice, the cursor still moves
                _save_state("analyst", last_error=str(e)[:300])
                break
    _save_state("analyst", cursor=str((i + len(batch)) % len(names)))
    return n


def gen_headlines(hours: int = 48) -> int:
    from . import newspages
    out = []
    for s in newspages.stories(hours):
        if s.get("source") in ("datawire",) or len(s.get("tickers") or []) != 1:
            continue
        h = parse_headline(s.get("title") or "")
        if not h:
            continue
        tk = s["tickers"][0]
        day = (s.get("published_at") or s.get("latest") or now_iso())[:10]
        # the headline says the currency (R$ / $); a $ target on a B3 name is an ADR target: never compared with the
        # R$ close (no implied move), and the other way round
        mk = "BR" if tk.upper().endswith(".SA") else _market(tk)
        own = {"BR": "BRL", "US": "USD"}.get(mk)  # another market: its currency is not known here
        cur = h.get("cur") or own or "USD"
        px = _last_close(tk) if cur == own else None
        a = {"date": day, "firm": h["firm"], "from": None, "to": h["to"], "action": h["action"], "target": h["target"],
             "prior_target": h["prior_target"], "target_action": h["target_action"]}
        out.append(analyst_story(tk, h["co"], cur, a, price=(px or {}).get("close"),
                                 price_at=(px or {}).get("date"), origin="headline", outlet=s.get("publisher"), url=s.get("url")))
    return upsert(out)


def _last_close(tk: str) -> dict | None:
    r = store.one("SELECT date, close FROM price_bar WHERE ticker=? ORDER BY date DESC LIMIT 1", (tk,))
    if r and r["date"] >= (date.today() - timedelta(days=7)).isoformat():
        return r
    return None


def gen_macro() -> int:
    from . import surprise
    rows_ = surprise.h_overview({"days": "3"}).get("recent") or []
    cut = (datetime.now(timezone.utc) - timedelta(hours=36)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return upsert([macro_story(r) for r in rows_ if (r.get("release_at") or r.get("actual_seen_at") or "") >= cut])


SESSION_OPEN = {"B3": (10, 0), "US": (9, 30)}


def _closed(market: str, d: date) -> bool:
    """No session on d: a weekend or an exchange holiday (B3: futures.is_trading_day — national holidays, Dec 24, the
    year's last business day; NYSE: markethours.nyse_holidays)."""
    if market == "US":
        from .markethours import nyse_holidays
        return d.weekday() >= 5 or d in nyse_holidays(d.year)
    from .futures import is_trading_day
    return not is_trading_day(d)


def _session_zone(market: str, d: date) -> timezone:
    """Fixed offsets (the embedded Python has no tz database): BRT all year; New York -4 on US daylight time, else -5."""
    from .monitorflags import BRT, _us_dst
    return BRT if market == "B3" else timezone(timedelta(hours=-4 if _us_dst(d) else -5))


def _session_close(market: str, d: date) -> datetime:
    """The close of d's regular session: NYSE 16:00 New York; B3 17:00 BRT while the US is on daylight time, 18:00
    otherwise (monitorflags.b3_close)."""
    if market == "B3":
        from .monitorflags import b3_close
        return b3_close(d)
    return datetime(d.year, d.month, d.day, 16, 0, tzinfo=_session_zone("US", d))


def market_session(market: str, now: datetime | None = None) -> tuple[str, str | None]:
    """(session date, its close as UTC ISO or None while it runs) of B3 or the US for `now`: before the open (or on a
    weekend or an exchange holiday) the movers still show the last session, which is over."""
    mk = "US" if market == "US" else "B3"
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    local = now.astimezone(_session_zone(mk, now.astimezone(timezone(timedelta(hours=-5))).date()))
    d = local.date()
    if _closed(mk, d) or (local.hour, local.minute) < SESSION_OPEN[mk]:
        d -= timedelta(days=1)
        while _closed(mk, d):
            d -= timedelta(days=1)
    elif now < _session_close(mk, d):
        return d.isoformat(), None
    return d.isoformat(), _session_close(mk, d).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


MOVES_TOP = 8      # names per side a story is written for
MOVES_WIDE = 100   # the ranking the stories already written are checked against


def gen_moves() -> int:
    """Stories for the top MOVES_TOP gainers and losers with |change| >= MOVE_MIN; the stories of the same session not
    in that list any more and not yet closed are rewritten from the wide ranking (the number, the tense, the close
    time, the alert), or deleted when the move faded under MOVE_MIN or left the ranking."""
    from . import movers, newspages
    out = []
    try:
        recent = newspages.stories(24)
    except Exception:  # noqa: BLE001
        recent = []
    for market, src in (("B3", "brapi (MOST)"), ("US", "TradingView (MOST)")):
        try:
            d = movers.h_movers({"market": market, "n": str(MOVES_WIDE)})
        except (SourceError, LookupError, ValueError) as e:
            _save_state("moves", last_error=f"{market}: {e}"[:300])
            continue
        session, closed_at = market_session(market, _parse_iso(d.get("as_of")))
        gainers, losers = d.get("gainers") or [], d.get("losers") or []
        wide = {m["ticker"]: m for m in gainers + losers if m.get("ticker")}

        def story_of(m: dict) -> dict | None:
            tk = m["ticker"]
            hist = store.rows("SELECT date, close FROM price_bar WHERE ticker=? ORDER BY date DESC LIMIT 1300", (tk,))
            since = biggest_since(hist, m["change_pct"], session)
            rel = [s for s in recent if ticker_match_one(s.get("tickers") or [], tk) and s.get("source") != "datawire"][:2]
            return move_story({**m, "_source": src}, market, session, cur=d.get("currency") if market == "B3" else m.get("currency"),
                              since=since, related=rel, closed_at=closed_at)

        fresh = set()
        for m in gainers[:MOVES_TOP] + losers[:MOVES_TOP]:
            if abs(m.get("change_pct") or 0) < MOVE_MIN or not m.get("ticker"):
                continue
            fresh.add(m["ticker"])
            out.append(story_of(m))
        mk = "US" if market == "US" else "BR"
        stale = [r for r in _db().execute("SELECT key, ticker FROM datawire_story WHERE kind='moves' AND market=? AND event_at IS NULL "
                                          "AND key LIKE ?", (mk, f"mov:%:{session}"))
                 if r["ticker"] not in fresh]
        gone = []
        for r in stale:
            m = wide.get(r["ticker"])
            st = story_of(m) if m and abs(m.get("change_pct") or 0) >= MOVE_MIN else None
            if st is None:
                gone.append(r["key"])
            else:
                out.append(st)
        if gone:
            with _write:
                conn = _db()
                conn.executemany("DELETE FROM datawire_story WHERE key=?", [(k,) for k in gone])
                conn.commit()
    return upsert(out)


def gen_dividends(today: date | None = None) -> int:
    from . import dvdcal, members
    today = today or date.today()
    cut = (today - timedelta(days=3)).isoformat()
    out = []
    for tk in sorted(members.weights("IBOV"))[:dvdcal.MAX_TICKERS]:
        try:
            d = dvdcal._dividends(tk)
        except Exception:  # noqa: BLE001 — one ticker never sinks the round
            continue
        groups: dict = {}
        for it in d.get("items") or []:
            if (it.get("approved") or "") >= cut and it.get("rate"):
                groups.setdefault((it["approved"], (it.get("label") or "").upper()), []).append(it)
        for items in groups.values():
            out.append(dividend_story(tk, d.get("name"), d.get("currency") or "BRL", items, dvdcal._last_close(tk)))
    return upsert(out)


def gen_mna() -> int:
    from . import mna
    d = mna.deals(market="ALL" if config.SEC_USER_AGENT else "BR", days=7, confidence="high")
    cut = (date.today() - timedelta(days=3)).isoformat()
    return upsert([mna_story(x) for x in d.get("deals") or [] if (x.get("last") or "") >= cut])


GENS = {"macro": (gen_macro, 0), "headlines": (gen_headlines, 0), "moves": (gen_moves, 0), "analyst": (gen_analyst, 0),
        "dividends": (gen_dividends, SLOW_SECONDS), "mna": (gen_mna, SLOW_SECONDS)}
ON_DEMAND_ONLY_IN_TEST = {"analyst", "dividends", "mna"}


def _run(gen: str, fn) -> None:
    t0 = now_iso()
    try:
        n = fn()
        _save_state(gen, last_run=t0, last_ok=now_iso(), last_error=None, payload=json.dumps({"count": n}))
    except Exception as e:  # noqa: BLE001 — a failing source must not stop the others
        _save_state(gen, last_run=t0, last_error=f"{type(e).__name__}: {e}"[:300])


def run_round(on_demand: bool = False, only: list[str] | None = None) -> dict:
    """One round of the generators that are due (all of `only` when given)."""
    if config.MODE == "fixtures":
        return {"skipped": "fixtures"}
    if not _round.acquire(blocking=False):
        return {"skipped": "running"}
    _state["running"] = True
    try:
        now = time.time()
        for gen, (fn, every) in GENS.items():
            if only and gen not in only:
                continue
            if not on_demand and _test_profile() and gen in ON_DEMAND_ONLY_IN_TEST:
                continue
            if every and not on_demand:
                last = _gen_state(gen).get("last_run")
                if last and now - datetime.fromisoformat(last.replace("Z", "+00:00")).timestamp() < every:
                    continue
            _run(gen, fn)
        prune()
        _state["last_round"] = now_iso()
        return status()
    finally:
        _state["running"] = False
        _round.release()


def start_poller(interval: float = ROUND_SECONDS) -> None:
    """The Data Wire thread (app._start_pollers; idempotent; nothing in fixtures mode)."""
    if config.MODE == "fixtures" or _state["poller"]:
        return
    _state["poller"] = True

    def loop():
        time.sleep(START_DELAY)
        while True:
            try:
                run_round()
            except Exception:  # noqa: BLE001
                traceback.print_exc()
            time.sleep(interval)

    threading.Thread(target=loop, daemon=True, name="datawire").start()


_on_demand_lock = threading.Lock()


def ensure_ticker(ticker: str, *, wait: bool = False) -> None:
    """A security opened in FIRS: its analyst stories of the last ON_DEMAND_DAYS, once per ON_DEMAND_TTL (personal unless
    it is in the public universe). The Yahoo answer and the price history are fetched in a background thread (one per
    ticker and TTL), so the request answers the stored rows at once; wait=True runs it inline (tests)."""
    if config.MODE == "fixtures" or ai_exposure.history_free():
        return
    t = ticker.upper()
    with _on_demand_lock:
        last = _state["on_demand"].get(t)
        if last and time.time() - last < ON_DEMAND_TTL:
            return
        _state["on_demand"][t] = time.time()
    if wait:
        _ensure_ticker_now(t)
    else:
        threading.Thread(target=_ensure_ticker_now, args=(t,), daemon=True, name=f"datawire-{t}").start()


def _ensure_ticker_now(t: str) -> None:
    try:
        uni = set(universe())
    except Exception:  # noqa: BLE001
        uni = set()
    scope = "public" if any(ticker_match_one([u], t) for u in uni) else "personal"
    try:
        upsert(analyst_rows(t, days=ON_DEMAND_DAYS, scope=scope))
    except (SourceError, LookupError, ValueError, KeyError, TypeError):
        pass
    except Exception:  # noqa: BLE001 — a background thread: never die loudly
        traceback.print_exc()


# ------------------------------------------------------------------ reading (wire rows)

def _parse_iso(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        d = datetime.fromisoformat(s.replace("Z", "+00:00")) if "T" in s else datetime.fromisoformat(s + "T00:00:00+00:00")
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def shown_at(r: dict) -> str:
    """The time the wire shows: the event's own time; a date-only event first seen on its own day shows when it was
    seen; one seen later keeps its date (a restart never puts yesterday's action at the top as news of this morning)."""
    ev, seen = r.get("event_at"), r["first_seen"]
    if not ev:
        return seen
    if r.get("has_time"):
        return ev
    try:
        gap = (date.fromisoformat(seen[:10]) - date.fromisoformat(ev[:10])).days
    except ValueError:
        return seen
    return seen if gap == 0 else ev[:10]


def story(r: dict, lang: str = "pt") -> dict:
    """A datawire_story row in the Story shape of /api/firs (news-core.ts), with ds = {pt, en}."""
    lang = "en" if lang == "en" else "pt"
    ds = {"pt": json.loads(r["ds_pt"]), "en": json.loads(r["ds_en"])}
    at = shown_at(r)
    title = r["title_en"] if lang == "en" else r["title_pt"]
    return {"key": r["key"], "source": "datawire", "publisher": PUBLISHER, "code": CODE, "group": "data", "kind": "dados", "category": r["kind"],
            "dw_kind": r["kind"], "title": title, "title_pt": r["title_pt"], "title_en": r["title_en"], "url": r.get("url"),
            "summary": plain(ds[lang]), "ds": ds, "published_at": at, "collected_at": r["first_seen"], "latest": at,
            "topics": ["empresas"] if r.get("ticker") else ["macro"], "cats": ["markets"] if r["kind"] in ("moves", "macro") else ["companies"],
            "tickers": [r["ticker"]] if r.get("ticker") else [], "others": [], "outlets": 1, "alert": bool(r["alert"]),
            "regions": json.loads(r["regions"]), "lang": lang, "macro": bool(r["macro"]), "doc": None, "authors": [],
            "aliases": json.loads(r.get("aliases") or "[]"), "scope": r["scope"], "dw_source": r["source"], "updated_at": r["updated_at"]}


DESK_LIVE = {"macro", "moves", "mna"}


def select(rows_: list[dict], desk: str = "", hours: int = 72, ticker: str = "", kinds: list[str] | None = None, tz: str = "America/Sao_Paulo",
           now: datetime | None = None, lang: str = "pt") -> list[dict]:
    """The wire rows of a desk (pure over stored rows): na = US names; live = alerts, macro, moves, M&A; morning = today
    00:00–10:00 in tz; insight = none."""
    now = now or datetime.now(timezone.utc)
    if desk == "insight":
        return []
    since = now - timedelta(hours=max(1, hours))
    out = []
    for r in rows_:
        if kinds and r["kind"] not in kinds:
            continue
        if ticker and not ticker_match_one([r["ticker"]] if r.get("ticker") else [], ticker):
            continue
        s = story(r, lang)
        at = _parse_iso(s["published_at"])
        if at is None or at < since - timedelta(days=1 if "T" not in s["published_at"] else 0):
            continue
        if desk == "na" and r.get("market") != "US":
            continue
        if desk == "live" and not (r["alert"] or r["kind"] in DESK_LIVE):
            continue
        if desk == "morning":
            from zoneinfo import ZoneInfo
            try:
                zone = ZoneInfo(tz)
            except Exception:  # noqa: BLE001
                zone = timezone(timedelta(hours=-3))
            local = now.astimezone(zone)
            a = local.replace(hour=0, minute=0, second=0, microsecond=0)
            b = local.replace(hour=10, minute=0, second=0, microsecond=0)
            if "T" not in s["published_at"] or not a <= at.astimezone(zone) <= b:
                continue
        out.append(s)
    out.sort(key=lambda s: s["latest"] or "", reverse=True)
    return out


def items(desk: str = "", hours: int = 72, ticker: str = "", tz: str = "America/Sao_Paulo", now: datetime | None = None, lang: str = "pt",
          kinds: list[str] | None = None, limit: int = 300) -> list[dict]:
    """Data Wire stories for FIRS / GET /api/datawire. Personal rows stay out of a model call without permission."""
    if config.MODE == "fixtures":
        rows_ = fixture_rows()
    else:
        if ticker:
            ensure_ticker(ticker)
        since = (datetime.now(timezone.utc) - timedelta(hours=max(1, hours) + 48)).strftime("%Y-%m-%dT%H:%M:%SZ")
        sql = "SELECT * FROM datawire_story WHERE (first_seen >= ? OR coalesce(event_at, '') >= ?)"
        args: list = [since, since[:10]]
        if ai_exposure.history_free():
            sql += " AND scope='public'"
        rows_ = [dict(r) for r in _db().execute(sql + " ORDER BY first_seen DESC LIMIT 2000", args)]
    return select(rows_, desk, hours, ticker, kinds, tz, now, lang)[:limit]


def drop_personal(out):
    """REDACT helper (ai_exposure): stories generated for a security the user opened (scope personal)."""
    if isinstance(out, dict) and isinstance(out.get("items"), list):
        out = {**out, "items": [i for i in out["items"] if not (isinstance(i, dict) and i.get("scope") == "personal")]}
    return out


# ------------------------------------------------------------------ fixtures (DEMO3)

def fixture_rows(today: date | None = None) -> list[dict]:
    """Deterministic stories about the fictitious DEMO3 for fixtures mode: an upgrade (analyst._fixture's Banco Demo
    action), a target cut with the table, results, a JCP and a macro print — all marked as synthetic."""
    from . import fixtures
    today = today or date.today()
    tk, name, cur = fixtures.TICKER, "Demonstração S.A. (fictícia)", "BRL"
    bars = fixtures.bars(500)
    px = bars[-1]["close"]
    d0, d1 = _bdays_back(today, 1).isoformat(), today.isoformat()
    hist = [
        {"date": d1, "firm": "Corretora Exemplo", "from": "Compra", "to": "Compra", "action": "main", "target": round(px * 1.18, 2), "prior_target": round(px * 1.40, 2), "target_action": "Lowers"},
        {"date": d0, "firm": "Banco Demo", "from": "Neutral", "to": "Buy", "action": "up", "target": round(px * 1.25, 2), "prior_target": None, "target_action": None},
        {"date": (today - timedelta(days=200)).isoformat(), "firm": "Corretora Exemplo", "from": None, "to": "Compra", "action": "init", "target": round(px * 1.1, 2), "prior_target": None, "target_action": None},
        {"date": (today - timedelta(days=330)).isoformat(), "firm": "Banco Demo", "from": "Buy", "to": "Neutral", "action": "down", "target": None, "prior_target": None, "target_action": None},
        {"date": (today - timedelta(days=420)).isoformat(), "firm": "Banco Demo", "from": None, "to": "Buy", "action": "init", "target": None, "prior_target": None, "target_action": None},
    ]
    rec = {"buy": 5, "hold": 2, "sell": 1}
    target = {"mean": 34.5, "upside": 34.5 / px - 1}
    last_eps = {"end": (today - timedelta(days=60)).isoformat(), "reported": (today - timedelta(days=20)).isoformat(), "actual": 0.84, "estimate": 0.79,
                "surprise": 0.84 / 0.79 - 1, "label": "3T26"}
    seen = datetime.combine(today, datetime.min.time(), timezone.utc).replace(hour=11, minute=2).strftime("%Y-%m-%dT%H:%M:%SZ")
    out = []
    for i, a in enumerate(hist[:2]):
        firm_acts = [x for x in hist if x["firm"] == a["firm"]]
        r = analyst_story(tk, name, cur, a, price=px, price_at=bars[-1]["date"], last_eps=last_eps, rec=rec, target=target,
                          history=[x for x in hist if x["date"] <= a["date"]], track=track_record(firm_acts, bars, today), today=today,
                          source=fixtures.SOURCE)
        out.append({**r, "first_seen": seen, "updated_at": seen, "has_time": 1, "event_at": f"{a['date']}T1{1 - i}:0{2 + i}:00Z"})
    e = earnings_story(tk, name, cur, last_eps, rec=rec, target=target, actuals=[
        {"end": (today - timedelta(days=150)).isoformat(), "reported": (today - timedelta(days=110)).isoformat(), "actual": 0.71, "estimate": 0.75, "surprise": 0.71 / 0.75 - 1, "label": "2T26"},
        last_eps], source=fixtures.SOURCE)
    out.append({**e, "first_seen": seen, "updated_at": seen, "has_time": 1, "event_at": f"{today.isoformat()}T10:45:00Z"})
    dv = dividend_story(tk, name, cur, [{"label": "JCP", "rate": 0.23, "approved": d1, "ex_date": (today + timedelta(days=5)).isoformat(),
                                         "pay_date": (today + timedelta(days=40)).isoformat()}], {"date": bars[-1]["date"], "close": px})
    out.append({**dv, "first_seen": seen, "updated_at": seen, "has_time": 1, "event_at": f"{d1}T10:30:00Z", "source": fixtures.SOURCE})
    mc = macro_story({"rid": f"DEMO:IND@{d1}", "indicator": "DEMO:IND", "country": "BR", "title_pt": "Indicador de demonstração (fictício)",
                      "title_en": "Demo indicator (fictitious)", "ref": "10/2026", "actual": 0.6, "actual_unit": "%", "prior": -0.8, "prior_unit": "%",
                      "s": 0.1, "z": 0.8, "release_at": f"{d1}T12:00:00Z", "importance": 2,
                      "consensus": {"source": "Focus", "value": 0.5, "unit": "%", "captured_at": f"{d1}T09:00:00Z", "origin": "capture"}})
    out.append({**mc, "first_seen": seen, "updated_at": seen, "source": fixtures.SOURCE})
    return out


# ------------------------------------------------------------------ routes

def h_datawire(q):
    """Data Wire: wire stories written from structured public data by templates (no AI).

    q: kind= analyst|earnings|moves|dividends|macro|mna (comma list) &ticker= &desk= (na, live, morning, insight) &hours= (72)
    &lang= pt|en &tz= &limit= (200)"""
    kinds = [k for k in (q.get("kind") or "").split(",") if k in KINDS] or None
    hours = max(1, min(int(q.get("hours") or 72), 24 * 60))
    limit = max(1, min(int(q.get("limit") or 200), 500))
    out = items(desk=(q.get("desk") or "").lower(), hours=hours, ticker=(q.get("ticker") or "").strip().upper(), tz=q.get("tz") or "America/Sao_Paulo",
                lang=q.get("lang") or "pt", kinds=kinds, limit=limit)
    return {"items": out, "total": len(out), "status": status(), "as_of": now_iso()}


def p_run(body):
    """Run the generators now in the background ({gens?: [...]}): the only way the Yahoo sweep runs in a test profile."""
    only = [g for g in (body or {}).get("gens") or [] if g in GENS] or None
    if config.MODE == "fixtures":
        return {"started": False, "status": status()}
    threading.Thread(target=lambda: run_round(on_demand=True, only=only), daemon=True, name="datawire-run").start()
    return {"started": True, "gens": only or list(GENS), "status": status()}


ROUTES_GET = [(r"^/api/datawire$", h_datawire)]
ROUTES_POST = [(r"^/api/datawire/run$", p_run)]
