"""ALOC — model portfolios with a target allocation (docs/target-allocation.md, phases F2 + F3).

A model is the user's allocation ("40% Ações / 30% Renda Fixa / 10% Dólar / 10% Bitcoin / 10% Oportunidades"): named
sleeves (free-form names, an optional asset class each) with a target % of the model and a tolerance band in absolute
percentage points (default 5 p.p.); a sleeve may hold members (tickers) with a weight inside the sleeve. A model follows
one LEDGER account, or all of them (account NULL). Several models may exist.

Weights inside a sleeve (alloc_sleeve.method):
  FIXED      typed by the user; when they add up to less than 100 % the rest of the sleeve is "class-level" money, held
             by positions tagged to the sleeve that are not members (and bought by hand: the rebalance names an amount).
  EW         equal weights.
  MINVAR / RP / MAXSHARPE
             PORTOPT (optimiser.h_portopt) on the members' daily total returns over opt_window (3Y default), computed
             only by the `recalc` op and stored with its time (computed_at) — never recomputed behind the user's back.
             A member set changed since then leaves the new members without a weight and marks the sleeve
             needs_recalc.

Current values: ledger.positions() — what LEDGER / PORT show: the last close the worker holds (price_bar), other
currencies in BRL at the PTAX sell rate the ledger uses. A position without a price is listed as "sem preço / no price"
and stays out of the totals (phase F1, Tesouro Direto / CDB pricing, is not built); `refresh=1` first asks the worker's
price path (thesis.prices_for, the one SALT / RMS use, which fills price_bar) for them. Ledger cash is not part of a
model.

Position → sleeve: an explicit tag (alloc_tag; sleeve NULL = left out of the model), else membership (the ticker is a
member of a sleeve; spellings compared without .SA / .US), else "Não classificado / Unclassified": counted in the
model's total with a 0 % target, never guessed. A suggestion from the ticker's class (B3 share → ACOES_BR, .US / BDR →
ACOES_US, .CRYPTO → CRIPTO) is offered when exactly one sleeve carries that class; the user confirms it with `tag`.

Drift: per sleeve, current % of the model's priced total − target %, in p.p. and in BRL; out of band when |drift| >
band. Members: the same against their model-level target (sleeve target × weight in sleeve), with the sleeve's band
scaled by the member's weight in the sleeve.

Rebalance (read-only: nothing is written, the LEDGER least of all). Buckets: every member, plus the class-level rest
of a sleeve. Each bucket's target is its % of (total + cash). `mode=contrib` invests the new money only (no sells, the
usual Brazilian case): the gaps are filled by water-filling — largest gaps first, levelled, which is the least-squares
distance to target with buys ≥ 0. `mode=full` first sells members above target (rounded down to lots, never more than
held; all of it when the target is 0) and adds the proceeds to the money to place. Member buys are rounded to lots by
optimiser.discrete_allocation (floor, then one lot at a time to the largest shortfall) with optimiser.lot_size (B3 100,
or 1 with frac=1; US 1; crypto 0.0001). Class-level gaps are amounts to place or trim by hand. A sell at an estimated
gain over the average cost is flagged (possible income tax; the R$ 20 000/month exemption, day-trade and loss offsets
are not modelled). What the lots leave over is reported as leftover cash.

Target history: every change of the targets writes the whole target set to alloc_target_log with the day it takes
effect (as_of, default today in Brasília). target_weights() turns it into the daily step series the research tearsheet
(rmsviews.weights) draws next to the LEDGER weight.

Routes:
  GET  /api/alloc                                          models, ledger accounts, classes, methods
  GET  /api/alloc/<id>[?refresh=1]                         model + current vs target per sleeve and member, drift,
                                                           flags, untagged / excluded / unpriced positions, history
  GET  /api/alloc/<id>/rebalance?cash=&mode=contrib|full[&frac=1]   trade list to target (read-only)
  POST /api/alloc {op, ...}                                create / update / delete / duplicate / tag / recalc

POST answers (op → result): create / update / duplicate → {ok, model}; recalc → {ok, model, optimiser}; delete → {ok,
deleted}; tag → {ok, tags}. A missing id raises NotFound (a LookupError answered 404); bad input raises ValueError
(400).

Everything here is personal (ai_exposure: PERSONAL): the user's own allocation and values derived from the ledger.
"""

import json
import math
import re
import threading
from datetime import date, timedelta

from . import store
from .net import now_iso

DEFAULT_BAND = 5.0
MAX_BAND = 50.0
MAX_MODELS = 100
MAX_SLEEVES = 30
MAX_MEMBERS = 60
MAX_NAME = 60
MAX_NOTE = 2000
SUM_TOL = 0.01            # sleeve targets add up to 100 ± this (p.p.)
EPS = 1e-6
MAX_CASH = 1e12
HISTORY_ROWS = 60
METHODS = ("FIXED", "EW", "MINVAR", "RP", "MAXSHARPE")
OPT_METHODS = ("MINVAR", "RP", "MAXSHARPE")
OPT_WINDOWS = ("1Y", "2Y", "3Y", "5Y")
DEFAULT_WINDOW = "3Y"
MODES = ("contrib", "full")
CLASSES = (
    ("ACOES_BR", "Ações Brasil", "Brazilian equities"),
    ("ACOES_US", "Ações exterior", "Foreign equities"),
    ("FII", "Fundos imobiliários", "Real-estate funds (FII)"),
    ("ETF", "ETFs", "ETFs"),
    ("RF_POS", "Renda fixa pós (CDI)", "Floating-rate fixed income (CDI)"),
    ("RF_IPCA", "Renda fixa IPCA+", "Inflation-linked fixed income"),
    ("RF_PRE", "Renda fixa pré", "Fixed-rate fixed income"),
    ("DOLAR", "Dólar", "US dollar"),
    ("CRIPTO", "Cripto", "Crypto"),
    ("CAIXA", "Caixa", "Cash"),
    ("OUTROS", "Outros", "Other"),
)
CLASS_KEYS = tuple(c[0] for c in CLASSES)
TICKER_RE = re.compile(r"^[A-Z0-9^][A-Z0-9.\-^=]{0,24}$")
B3_RE = re.compile(r"^[A-Z]{4}\d{1,2}[A-Z]?$")
US_BARE_RE = re.compile(r"^[A-Z][A-Z\-]{0,5}$")
BDR_SUFFIX = ("32", "33", "34", "35", "39")
NO_PRICE = "sem preço / no price"
NOTE = ("Valores atuais = posições do LEDGER ao último preço que o terminal tem (o mesmo do PORT), outras moedas em R$ "
        "pela PTAX de venda; sem preço = fora do total; caixa do LEDGER fora do modelo. / Current values = LEDGER "
        "positions at the last price the terminal holds (as PORT), other currencies in BRL at the PTAX sell rate; no "
        "price = left out of the total; LEDGER cash is not part of the model.")
REBALANCE_NOTE = ("Somente leitura: nada é gravado no LEDGER. Lotes: B3 100 (1 no fracionário), EUA 1, cripto 0,0001. IR: "
                  "só sinaliza vendas com lucro estimado sobre o preço médio (isenção de R$ 20 mil/mês, day trade e "
                  "compensação de prejuízos não modelados). / Read-only: nothing is written to the LEDGER. Lots: B3 100 "
                  "(1 in the odd-lot market), US 1, crypto 0.0001. Tax: only flags sells at an estimated gain over the "
                  "average cost (monthly exemption, day trade and loss offsets not modelled).")


class NotFound(LookupError):
    """A missing id. app._run answers 404 with {error} (status/payload, like mcp.HttpError)."""

    def __init__(self, message: str):
        super().__init__(message)
        self.status = 404
        self.payload = {"error": message}


# ---------------------------------------------------------------- schema

SCHEMA = """
CREATE TABLE IF NOT EXISTS alloc_model (
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, account TEXT, base_currency TEXT NOT NULL DEFAULT 'BRL',
  note TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS alloc_sleeve (
  id INTEGER PRIMARY KEY AUTOINCREMENT, model_id INTEGER NOT NULL, name TEXT NOT NULL, asset_class TEXT,
  target_pct REAL NOT NULL, band_pct REAL NOT NULL DEFAULT 5, method TEXT NOT NULL DEFAULT 'FIXED', opt_window TEXT,
  computed_at TEXT, sort INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_alloc_sleeve_model ON alloc_sleeve(model_id);
CREATE TABLE IF NOT EXISTS alloc_member (
  sleeve_id INTEGER NOT NULL, ticker TEXT NOT NULL, weight_pct REAL, sort INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (sleeve_id, ticker));
CREATE TABLE IF NOT EXISTS alloc_tag (
  model_id INTEGER NOT NULL, ticker TEXT NOT NULL, sleeve_id INTEGER, created_at TEXT NOT NULL,
  PRIMARY KEY (model_id, ticker));
CREATE TABLE IF NOT EXISTS alloc_target_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT, model_id INTEGER NOT NULL, day TEXT NOT NULL, at TEXT NOT NULL, reason TEXT,
  targets TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_alloc_target_log ON alloc_target_log(model_id, day);
"""
TABLES = ("alloc_model", "alloc_sleeve", "alloc_member", "alloc_tag", "alloc_target_log")
INDEXES = {"alloc_sleeve": ("ix_alloc_sleeve_model",), "alloc_target_log": ("ix_alloc_target_log",)}

_ready: set[int] = set()
_lock = threading.Lock()


def _db():
    conn = store.db()
    if id(conn) not in _ready:
        with _lock:
            conn.executescript(SCHEMA)
            _ready.add(id(conn))
    return conn


def today() -> str:
    from .salt import today_brt
    return today_brt()


# ---------------------------------------------------------------- small parsers

def _id(x, name: str = "id") -> int:
    try:
        v = int(str(x).strip())
    except (TypeError, ValueError):
        raise ValueError(f"{name}: número inteiro / {name}: integer expected") from None
    if v <= 0:
        raise ValueError(f"{name}: número inteiro positivo / {name}: positive integer expected")
    return v


def _num(x, name: str, lo: float, hi: float, default: float | None = None) -> float | None:
    if x is None or (isinstance(x, str) and not x.strip()):
        if default is None:
            raise ValueError(f"{name}: obrigatório / {name}: required")
        return default
    if isinstance(x, bool):
        raise ValueError(f"{name}: número inválido / {name}: invalid number")
    try:
        v = float(str(x).strip().replace(",", ".").rstrip("%")) if isinstance(x, str) else float(x)
    except (TypeError, ValueError):
        raise ValueError(f"{name}: número inválido / {name}: invalid number") from None
    if not math.isfinite(v) or not lo <= v <= hi:
        raise ValueError(f"{name}: entre {lo:g} e {hi:g} / {name}: between {lo:g} and {hi:g}")
    return v


def _text(x, name: str, limit: int, required: bool = False) -> str | None:
    s = re.sub(r"\s+", " ", str(x or "")).strip()
    if not s:
        if required:
            raise ValueError(f"{name}: obrigatório / {name}: required")
        return None
    if len(s) > limit:
        raise ValueError(f"{name}: no máximo {limit} caracteres / {name}: at most {limit} characters")
    return s


def _day(x, name: str = "as_of") -> str | None:
    if x is None or not str(x).strip():
        return None
    try:
        d = date.fromisoformat(str(x).strip()[:10])
    except ValueError:
        raise ValueError(f"{name}: data AAAA-MM-DD / {name}: date YYYY-MM-DD") from None
    if not 1990 <= d.year <= 2200:
        raise ValueError(f"{name}: data fora do intervalo / {name}: date out of range")
    return d.isoformat()


def base(t) -> str:
    """Ticker without the .SA / .US market suffix (how rmsviews._base matches ledger and RMS spellings)."""
    s = str(t or "").strip().upper()
    return s[:-3] if s.endswith((".SA", ".US")) else s


def norm_ticker(raw) -> str:
    """A member ticker as the ledger and the price path spell it: upper case, B3 codes without .SA, a bare US code
    (NVDA) as NVDA.US, crypto as PAIR.CRYPTO (BTCBRL.CR → BTC-BRL.CRYPTO)."""
    s = str(raw or "").strip().upper()
    if s.endswith(".SA"):
        s = s[:-3]
    if s.endswith((".CR", ".CRYPTO")) and "." in s:
        from .sources import crypto
        s = crypto.normalize(s.rsplit(".", 1)[0]) + ".CRYPTO"
    elif "." not in s and not B3_RE.match(s) and US_BARE_RE.match(s) and s not in ("USD", "BRL"):
        s += ".US"
    if not TICKER_RE.match(s):
        raise ValueError(f"ticker inválido / invalid ticker: {raw!r}")
    return s


def _tag_ticker(raw) -> str:
    """A position's ticker as the ledger holds it (no rewriting: tags follow the ledger spelling)."""
    s = str(raw or "").strip().upper()
    if not TICKER_RE.match(s):
        raise ValueError(f"ticker inválido / invalid ticker: {raw!r}")
    return s


def currency_of(ticker: str) -> str | None:
    """Trading currency of a ticker that is not held (held ones carry the ledger's currency)."""
    t = ticker.upper()
    if t.endswith(".US"):
        return "USD"
    if t.endswith(".CRYPTO"):
        quote = t[:-7].rsplit("-", 1)[-1]
        return "USD" if quote in ("USD", "USDT", "USDC") else quote if quote in ("BRL", "EUR", "GBP") else None
    if B3_RE.match(t):
        return "BRL"
    return None


def class_of(ticker: str) -> str | None:
    """The asset class a ticker most likely belongs to — a suggestion only; None when it is ambiguous (units, FIIs and
    ETFs all end in 11; fixed income has no ticker yet)."""
    t = ticker.upper()
    if t.endswith((".CRYPTO", ".CR")):
        return "CRIPTO"
    if t.endswith(".US"):
        return "ACOES_US"
    if t in ("USD", "USDBRL", "USD-BRL"):
        return "DOLAR"
    s = t[:-3] if t.endswith(".SA") else t
    m = B3_RE.match(s)
    if m:
        digits = re.sub(r"\D", "", s[4:])
        if digits in BDR_SUFFIX:
            return "ACOES_US"
        if digits.isdigit() and 3 <= int(digits) <= 8:
            return "ACOES_BR"
    return None


def class_list() -> list[dict]:
    return [{"key": k, "pt": pt, "en": en} for k, pt, en in CLASSES]


# ---------------------------------------------------------------- weights and the model as stored

def effective_weights(method: str, stored: list[float | None]) -> list[float]:
    """Weights inside the sleeve, in % of the sleeve: EW equal, the others as stored (missing = 0)."""
    n = len(stored)
    if not n:
        return []
    if method == "EW":
        return [100.0 / n] * n
    return [float(w) if w is not None else 0.0 for w in stored]


def _sleeve_view(s: dict, members: list[dict]) -> dict:
    w = effective_weights(s["method"], [m["weight_pct"] for m in members])
    msum = sum(w)
    needs = s["method"] in OPT_METHODS and bool(members) and (
        s["computed_at"] is None or any(m["weight_pct"] is None for m in members))
    rest = max(0.0, 100.0 - msum) if members else 100.0
    return {
        "id": s["id"], "name": s["name"], "asset_class": s["asset_class"], "target_pct": s["target_pct"],
        "band_pct": s["band_pct"], "method": s["method"], "opt_window": s["opt_window"],
        "computed_at": s["computed_at"], "needs_recalc": needs, "sort": s["sort"],
        "members": [{"ticker": m["ticker"], "weight_pct": round(wi, 6), "weight_set": m["weight_pct"],
                     "target_pct": round(s["target_pct"] * wi / 100.0, 6)} for m, wi in zip(members, w)],
        "members_sum": round(msum, 6), "rest_pct": round(rest, 6),
        "rest_target_pct": round(s["target_pct"] * rest / 100.0, 6),
    }


def _model_row(mid) -> dict:
    _db()
    r = store.one("SELECT * FROM alloc_model WHERE id=?", (_id(mid),))
    if not r:
        raise NotFound(f"modelo {mid} não encontrado / model {mid} not found")
    return r


def load_model(mid) -> dict:
    """The model as stored: sleeves with their members and effective weights, tags, validity."""
    m = _model_row(mid)
    sleeves = store.rows("SELECT * FROM alloc_sleeve WHERE model_id=? ORDER BY sort, id", (m["id"],))
    by: dict[int, list] = {}
    for r in store.rows("SELECT a.* FROM alloc_member a JOIN alloc_sleeve s ON s.id = a.sleeve_id WHERE s.model_id=? "
                        "ORDER BY a.sort, a.ticker", (m["id"],)):
        by.setdefault(r["sleeve_id"], []).append(r)
    views = [_sleeve_view(s, by.get(s["id"], [])) for s in sleeves]
    tags = {r["ticker"]: r["sleeve_id"] for r in
            store.rows("SELECT ticker, sleeve_id FROM alloc_tag WHERE model_id=? ORDER BY ticker", (m["id"],))}
    total = round(sum(s["target_pct"] for s in views), 6)
    problems = []
    if not views:
        problems.append("modelo sem classes / model has no sleeves")
    elif abs(total - 100.0) > SUM_TOL:
        problems.append(f"alvos somam {total:g}% (devem somar 100%) / targets add up to {total:g}% (must be 100%)")
    for s in views:
        if s["needs_recalc"]:
            problems.append(f"{s['name']}: recalcular {s['method']} / recalculate {s['method']}")
    return {**m, "sleeves": views, "tags": tags, "targets_sum": total,
            "valid": bool(views) and abs(total - 100.0) <= SUM_TOL, "problems": problems}


def _snapshot(model: dict) -> dict:
    return {"sleeves": [{"id": s["id"], "name": s["name"], "target_pct": s["target_pct"],
                         "rest_pct": s["rest_target_pct"]} for s in model["sleeves"]],
            "members": {mm["ticker"]: mm["target_pct"] for s in model["sleeves"] for mm in s["members"]}}


def _same_targets(a: dict, b: dict) -> bool:
    def key(x):
        return (sorted((s["id"], round(s["target_pct"], 6), round(s.get("rest_pct") or 0, 6)) for s in x["sleeves"]),
                sorted((t, round(v, 6)) for t, v in x["members"].items()))
    return key(a) == key(b)


def _log_targets(conn, mid: int, as_of: str | None, reason: str) -> None:
    """Append the model's whole target set when it differs from the last one logged."""
    model = load_model(mid)
    snap = _snapshot(model)
    last = store.one("SELECT day, targets FROM alloc_target_log WHERE model_id=? ORDER BY day DESC, id DESC LIMIT 1",
                     (mid,))
    if last:
        try:
            if _same_targets(json.loads(last["targets"]), snap):
                return
        except (TypeError, ValueError, KeyError):
            pass
    day = as_of or today()
    conn.execute("INSERT INTO alloc_target_log (model_id, day, at, reason, targets) VALUES (?,?,?,?,?)",
                 (mid, day, now_iso(), reason, json.dumps(snap, ensure_ascii=False)))


def _check_as_of(mid: int | None, as_of: str | None) -> str | None:
    if as_of is None:
        return None
    if as_of > today():
        raise ValueError("as_of: data futura / as_of: date in the future")
    if mid is not None:
        last = store.one("SELECT MAX(day) AS d FROM alloc_target_log WHERE model_id=?", (mid,))
        if last and last["d"] and as_of < last["d"]:
            raise ValueError(f"as_of: anterior à última mudança de alvo ({last['d']}) / as_of: before the last target "
                             f"change ({last['d']})")
    return as_of


# ---------------------------------------------------------------- saving

def _parse_members(raw, method: str, sname: str) -> list[dict]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ValueError(f"{sname}: members deve ser uma lista / members must be a list")
    if len(raw) > MAX_MEMBERS:
        raise ValueError(f"{sname}: no máximo {MAX_MEMBERS} ativos / at most {MAX_MEMBERS} members")
    out, seen = [], set()
    for x in raw:
        x = x if isinstance(x, dict) else {"ticker": x}
        t = norm_ticker(x.get("ticker"))
        if base(t) in seen:
            raise ValueError(f"{sname}: {t} repetido / {t} listed twice")
        seen.add(base(t))
        w = None
        if method == "FIXED":
            w = _num(x.get("weight_pct"), f"{sname} {t} peso / weight", 0, 100)
        out.append({"ticker": t, "weight_pct": w})
    if method == "FIXED" and sum(m["weight_pct"] for m in out) > 100 + SUM_TOL:
        raise ValueError(f"{sname}: pesos dos ativos somam mais de 100% / member weights add up to more than 100%")
    return out


def _parse_sleeves(raw, old: dict[int, dict]) -> list[dict]:
    if not isinstance(raw, list):
        raise ValueError("sleeves deve ser uma lista / sleeves must be a list")
    if len(raw) > MAX_SLEEVES:
        raise ValueError(f"no máximo {MAX_SLEEVES} classes / at most {MAX_SLEEVES} sleeves")
    out, names, tickers = [], set(), {}
    for i, s in enumerate(raw):
        if not isinstance(s, dict):
            raise ValueError("cada classe deve ser um objeto / each sleeve must be an object")
        name = _text(s.get("name"), "nome da classe / sleeve name", MAX_NAME, required=True)
        if name.casefold() in names:
            raise ValueError(f"classe repetida / sleeve listed twice: {name}")
        names.add(name.casefold())
        sid = s.get("id")
        if sid not in (None, ""):
            sid = _id(sid, "sleeve id")
            if sid not in old:
                raise NotFound(f"classe {sid} não pertence a este modelo / sleeve {sid} is not in this model")
        else:
            sid = None
        method = str(s.get("method") or "FIXED").strip().upper()
        if method not in METHODS:
            raise ValueError(f"{name}: método deve ser um de / method must be one of: {', '.join(METHODS)}")
        cls = str(s.get("asset_class") or "").strip().upper() or None
        if cls and cls not in CLASS_KEYS:
            raise ValueError(f"{name}: classe de ativo deve ser uma de / asset class must be one of: "
                             f"{', '.join(CLASS_KEYS)}")
        window = str(s.get("opt_window") or "").strip().upper() or None
        if method in OPT_METHODS:
            window = window or DEFAULT_WINDOW
            if window not in OPT_WINDOWS:
                raise ValueError(f"{name}: janela deve ser uma de / window must be one of: {', '.join(OPT_WINDOWS)}")
        else:
            window = None
        members = _parse_members(s.get("members"), method, name)
        for m in members:
            b = base(m["ticker"])
            if b in tickers:
                raise ValueError(f"{m['ticker']} está em duas classes ({tickers[b]}, {name}) / {m['ticker']} is in two "
                                 f"sleeves ({tickers[b]}, {name})")
            tickers[b] = name
        out.append({"id": sid, "name": name, "asset_class": cls, "method": method, "opt_window": window,
                    "target_pct": _num(s.get("target_pct"), f"{name} alvo / target", 0, 100),
                    "band_pct": _num(s.get("band_pct"), f"{name} banda / band", 0, MAX_BAND, DEFAULT_BAND),
                    "members": members, "sort": i})
    if out:
        total = sum(s["target_pct"] for s in out)
        if abs(total - 100.0) > SUM_TOL:
            raise ValueError(f"os alvos das classes somam {total:g}% — devem somar 100% / sleeve targets add up to "
                             f"{total:g}% — they must add up to 100%")
    return out


def _account(x) -> str | None:
    s = _text(x, "conta / account", 80)
    return None if s is None or s.upper() in ("ALL", "TODAS", "*") else s


def _write_sleeves(conn, mid: int, sleeves: list[dict], old: dict[int, dict], now: str) -> None:
    keep = {s["id"] for s in sleeves if s["id"]}
    for sid in old:
        if sid not in keep:
            conn.execute("DELETE FROM alloc_member WHERE sleeve_id=?", (sid,))
            conn.execute("DELETE FROM alloc_tag WHERE model_id=? AND sleeve_id=?", (mid, sid))
            conn.execute("DELETE FROM alloc_sleeve WHERE id=?", (sid,))
    for s in sleeves:
        prev = old.get(s["id"]) if s["id"] else None
        members = s["members"]
        computed_at = None
        if s["method"] in OPT_METHODS:
            # optimiser weights belong to the worker (recalc): kept for the members still there when neither the method
            # nor the window changed; a changed member set waits for a recalc (needs_recalc), never silently EW
            same = prev is not None and prev["method"] == s["method"] and prev["opt_window"] == s["opt_window"]
            had = {m["ticker"]: m["weight_pct"] for m in (prev or {}).get("members", [])} if same else {}
            members = [{"ticker": m["ticker"], "weight_pct": had.get(m["ticker"])} for m in members]
            if same and set(had) == {m["ticker"] for m in members}:
                computed_at = prev["computed_at"]
        if prev:
            conn.execute("UPDATE alloc_sleeve SET name=?, asset_class=?, target_pct=?, band_pct=?, method=?, opt_window=?, "
                         "computed_at=?, sort=?, updated_at=? WHERE id=?",
                         (s["name"], s["asset_class"], s["target_pct"], s["band_pct"], s["method"], s["opt_window"],
                          computed_at, s["sort"], now, prev["id"]))
            sid = prev["id"]
            conn.execute("DELETE FROM alloc_member WHERE sleeve_id=?", (sid,))
        else:
            sid = conn.execute(
                "INSERT INTO alloc_sleeve (model_id, name, asset_class, target_pct, band_pct, method, opt_window, "
                "computed_at, sort, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (mid, s["name"], s["asset_class"], s["target_pct"], s["band_pct"], s["method"], s["opt_window"],
                 computed_at, s["sort"], now, now)).lastrowid
        conn.executemany("INSERT INTO alloc_member (sleeve_id, ticker, weight_pct, sort) VALUES (?,?,?,?)",
                         [(sid, m["ticker"], m["weight_pct"], j) for j, m in enumerate(members)])


def _old_sleeves(mid: int) -> dict[int, dict]:
    out = {s["id"]: {**s, "members": []} for s in
           store.rows("SELECT * FROM alloc_sleeve WHERE model_id=?", (mid,))}
    for r in store.rows("SELECT a.* FROM alloc_member a JOIN alloc_sleeve s ON s.id = a.sleeve_id WHERE s.model_id=?",
                        (mid,)):
        out[r["sleeve_id"]]["members"].append(r)
    return out


def create_model(m) -> dict:
    if not isinstance(m, dict):
        raise ValueError("model deve ser um objeto / model must be an object")
    conn = _db()
    if (store.one("SELECT COUNT(*) AS n FROM alloc_model") or {"n": 0})["n"] >= MAX_MODELS:
        raise ValueError(f"no máximo {MAX_MODELS} modelos / at most {MAX_MODELS} models")
    name = _text(m.get("name"), "nome / name", MAX_NAME, required=True)
    sleeves = _parse_sleeves(m.get("sleeves") or [], {})
    as_of = _check_as_of(None, _day(m.get("as_of")))
    now = now_iso()
    with conn:
        mid = conn.execute("INSERT INTO alloc_model (name, account, base_currency, note, created_at, updated_at) "
                           "VALUES (?,?,?,?,?,?)",
                           (name, _account(m.get("account")), "BRL", _text(m.get("note"), "nota / note", MAX_NOTE),
                            now, now)).lastrowid
        _write_sleeves(conn, mid, sleeves, {}, now)
        if sleeves:
            _log_targets(conn, mid, as_of, "create")
    return load_model(mid)


def update_model(mid, m) -> dict:
    """Name / account / note when given; the whole sleeve list when `sleeves` is given (ids keep a sleeve and its tags;
    a sleeve left out is deleted and its positions become untagged)."""
    if not isinstance(m, dict):
        raise ValueError("model deve ser um objeto / model must be an object")
    row = _model_row(mid)
    mid = row["id"]
    conn = _db()
    fields = {}
    if "name" in m:
        fields["name"] = _text(m.get("name"), "nome / name", MAX_NAME, required=True)
    if "account" in m:
        fields["account"] = _account(m.get("account"))
    if "note" in m:
        fields["note"] = _text(m.get("note"), "nota / note", MAX_NOTE)
    old = _old_sleeves(mid)
    sleeves = _parse_sleeves(m["sleeves"], old) if "sleeves" in m else None
    as_of = _check_as_of(mid, _day(m.get("as_of")))
    now = now_iso()
    with conn:
        sets = ", ".join(f"{k}=?" for k in fields)
        conn.execute(f"UPDATE alloc_model SET {sets + ', ' if sets else ''}updated_at=? WHERE id=?",
                     (*fields.values(), now, mid))
        if sleeves is not None:
            _write_sleeves(conn, mid, sleeves, old, now)
            _log_targets(conn, mid, as_of, "update")
    return load_model(mid)


def delete_model(mid) -> dict:
    row = _model_row(mid)
    conn = _db()
    with conn:
        conn.execute("DELETE FROM alloc_member WHERE sleeve_id IN (SELECT id FROM alloc_sleeve WHERE model_id=?)",
                     (row["id"],))
        for t in ("alloc_sleeve", "alloc_tag", "alloc_target_log"):
            conn.execute(f"DELETE FROM {t} WHERE model_id=?", (row["id"],))
        conn.execute("DELETE FROM alloc_model WHERE id=?", (row["id"],))
    return {"ok": True, "deleted": row["id"]}


def duplicate_model(mid, name=None) -> dict:
    src = load_model(mid)
    copy = {"name": _text(name, "nome / name", MAX_NAME) or f"{src['name']} (cópia)"[:MAX_NAME],
            "account": src["account"], "note": src["note"],
            "sleeves": [{"name": s["name"], "asset_class": s["asset_class"], "target_pct": s["target_pct"],
                         "band_pct": s["band_pct"], "method": s["method"] if s["method"] not in OPT_METHODS else "FIXED",
                         "members": [{"ticker": m["ticker"], "weight_pct": m["weight_pct"]} for m in s["members"]]}
                        for s in src["sleeves"]]}
    # optimiser sleeves are copied as FIXED with the weights they had (a recalc would need the network); the method
    # is put back below with the same weights and time, so the copy says what it is
    out = create_model(copy)
    conn = _db()
    by_name = {s["name"]: s for s in src["sleeves"]}
    with conn:
        for s in out["sleeves"]:
            o = by_name.get(s["name"])
            if o and o["method"] in OPT_METHODS:
                conn.execute("UPDATE alloc_sleeve SET method=?, opt_window=?, computed_at=? WHERE id=?",
                             (o["method"], o["opt_window"], o["computed_at"], s["id"]))
        ids = {s["name"]: s["id"] for s in out["sleeves"]}
        old_ids = {s["id"]: s["name"] for s in src["sleeves"]}
        conn.executemany("INSERT OR REPLACE INTO alloc_tag (model_id, ticker, sleeve_id, created_at) VALUES (?,?,?,?)",
                         [(out["id"], t, ids.get(old_ids.get(sid)) if sid is not None else None, now_iso())
                          for t, sid in src["tags"].items() if sid is None or old_ids.get(sid) in ids])
    return load_model(out["id"])


def set_tags(mid, tags) -> dict:
    """tags: [{ticker, sleeve_id | null, exclude?}] — sleeve_id tags the position to that sleeve, exclude=true leaves it
    out of the model, neither removes the tag (back to membership or "Não classificado")."""
    row = _model_row(mid)
    if isinstance(tags, dict):
        tags = [tags]
    if not isinstance(tags, list) or not tags:
        raise ValueError("tags: lista de {ticker, sleeve_id | exclude} / tags: list of {ticker, sleeve_id | exclude}")
    if len(tags) > 500:
        raise ValueError("no máximo 500 marcações por vez / at most 500 tags at a time")
    sleeves = {s["id"] for s in store.rows("SELECT id FROM alloc_sleeve WHERE model_id=?", (row["id"],))}
    plan = []
    for x in tags:
        if not isinstance(x, dict):
            raise ValueError("cada marcação deve ser um objeto / each tag must be an object")
        t = _tag_ticker(x.get("ticker"))
        sid = x.get("sleeve_id")
        if sid not in (None, ""):
            sid = _id(sid, "sleeve_id")
            if sid not in sleeves:
                raise NotFound(f"classe {sid} não pertence a este modelo / sleeve {sid} is not in this model")
            plan.append((t, "tag", sid))
        elif x.get("exclude"):
            plan.append((t, "tag", None))
        else:
            plan.append((t, "untag", None))
    conn = _db()
    now = now_iso()
    with conn:
        for t, what, sid in plan:
            if what == "untag":
                conn.execute("DELETE FROM alloc_tag WHERE model_id=? AND ticker=?", (row["id"], t))
            else:
                conn.execute("INSERT INTO alloc_tag (model_id, ticker, sleeve_id, created_at) VALUES (?,?,?,?) "
                             "ON CONFLICT(model_id, ticker) DO UPDATE SET sleeve_id=excluded.sleeve_id, "
                             "created_at=excluded.created_at", (row["id"], t, sid, now))
        conn.execute("UPDATE alloc_model SET updated_at=? WHERE id=?", (now, row["id"]))
    return {"ok": True, "tags": load_model(row["id"])["tags"]}


def _optimise(tickers: list[str], window: str, method: str) -> dict:
    """PORTOPT's weights for `method` on `tickers` (fractions), with what it left out and why."""
    from . import optimiser
    d = optimiser.h_portopt({"tickers": ",".join(tickers), "window": window, "max": "100", "extra": "0"})
    row = next((r for r in d.get("methods") or [] if r["id"] == method), None)
    if row is None:
        why = d.get("rp_error") or "sem solução / no solution"
        raise LookupError(f"{method}: {why}")
    return {"weights": {t: float(row["weights"].get(t) or 0.0) for t in tickers}, "since": d.get("since"),
            "until": d.get("until"), "n_obs": d.get("n_obs"), "excluded": d.get("excluded") or {},
            "notes": d.get("notes") or [], "window": window, "method": method}


def recalc(mid, sleeve_id, window=None, as_of=None) -> dict:
    """Recompute an optimiser sleeve's member weights now (PORTOPT) and store them."""
    model = load_model(mid)
    sid = _id(sleeve_id, "sleeve_id")
    s = next((x for x in model["sleeves"] if x["id"] == sid), None)
    if s is None:
        raise NotFound(f"classe {sid} não pertence a este modelo / sleeve {sid} is not in this model")
    if s["method"] not in OPT_METHODS:
        raise ValueError(f"{s['name']}: método {s['method']} não usa o otimizador / method {s['method']} does not use the "
                         f"optimiser")
    if len(s["members"]) < 2:
        raise ValueError(f"{s['name']}: o otimizador precisa de ao menos 2 ativos / the optimiser needs at least 2 members")
    win = str(window or s["opt_window"] or DEFAULT_WINDOW).strip().upper()
    if win not in OPT_WINDOWS:
        raise ValueError(f"janela deve ser uma de / window must be one of: {', '.join(OPT_WINDOWS)}")
    as_of = _check_as_of(model["id"], _day(as_of))
    res = _optimise([m["ticker"] for m in s["members"]], win, s["method"])
    conn = _db()
    now = now_iso()
    with conn:
        for m in s["members"]:
            conn.execute("UPDATE alloc_member SET weight_pct=? WHERE sleeve_id=? AND ticker=?",
                         (round(res["weights"].get(m["ticker"], 0.0) * 100.0, 6), sid, m["ticker"]))
        conn.execute("UPDATE alloc_sleeve SET opt_window=?, computed_at=?, updated_at=? WHERE id=?", (win, now, now, sid))
        conn.execute("UPDATE alloc_model SET updated_at=? WHERE id=?", (now, model["id"]))
        _log_targets(conn, model["id"], as_of, f"recalc {s['method']} {win}")
    return {"ok": True, "model": load_model(model["id"]), "optimiser": res}


# ---------------------------------------------------------------- current values (the LEDGER / PORT path)

def _ledger_positions() -> dict:
    from . import ledger
    return ledger.positions()


def _price_lookup(tickers: list[str]) -> dict[str, dict]:
    """{ticker: {last, date, source} | {error}} from the worker's price path (thesis.prices_for: app.h_prices, which
    also fills price_bar for LEDGER / PORT). Network; tests replace it."""
    from .thesis import prices_for
    out = {}
    for t, p in prices_for(tickers).items():
        out[t] = {"error": p["error"]} if "error" in p else {"last": p["last"], "date": p["date"], "source": p["source"]}
    return out


def _stored_price(ticker: str) -> dict | None:
    from . import ledger
    lp = ledger._last_price(ticker)
    return {"last": lp["close"], "date": lp["date"], "source": lp["source"]} if lp else None


def _fx(currencies: set[str]) -> dict:
    """{currency: (sorted dates, {date: rate}) | reason} — the ledger's PTAX sell series (ledger._ptax)."""
    from . import ledger
    curs = {c for c in currencies if c and c != "BRL"}
    if not curs:
        return {}
    return ledger._ptax(curs, (date.fromisoformat(today()) - timedelta(days=40)).isoformat())


def _rate(fxr: dict, cur: str, day: str) -> tuple[float, str] | str:
    from . import ledger
    return ledger._rate(fxr, cur, day)


def holdings(account: str | None, led: dict) -> list[dict]:
    """Open LEDGER positions (in `account`, or all accounts summed) by ticker, valued in BRL as PORT values them."""
    agg: dict[str, dict] = {}
    for p in led.get("positions") or []:
        if account and p.get("account") != account:
            continue
        q = float(p.get("qty") or 0.0)
        if abs(q) < 1e-9:
            continue
        cur = (p.get("currency") or "BRL").upper()
        h = agg.setdefault(p["ticker"], {"ticker": p["ticker"], "qty": 0.0, "cost": 0.0, "value": 0.0, "currency": cur,
                                         "last": p.get("last"), "last_date": p.get("last_date"),
                                         "price_source": p.get("price_source"), "fx_rate": p.get("fx_rate"),
                                         "reason": None})
        h["qty"] += q
        h["cost"] += q * float(p.get("avg") or 0.0)
        if p.get("mv_brl") is None:
            h["value"] = None
            h["reason"] = NO_PRICE if p.get("last") is None else (
                led.get("market_value_reason") or "sem PTAX para converter / no PTAX to convert")
        elif h["value"] is not None:
            h["value"] += float(p["mv_brl"])
    out = []
    for h in agg.values():
        if abs(h["qty"]) < 1e-9:
            continue
        h["avg"] = h["cost"] / h["qty"] if h["qty"] else None
        h["price_brl"] = h["value"] / h["qty"] if h["value"] is not None and h["qty"] else None
        out.append(h)
    return sorted(out, key=lambda h: h["ticker"])


def _pct(x: float | None, total: float) -> float | None:
    return None if x is None or not total else x / total * 100.0


def _drift(value: float, target_pct: float, total: float, band: float) -> dict:
    cur = _pct(value, total)
    d = None if cur is None else cur - target_pct
    return {"current_pct": _r(cur), "drift_pp": _r(d), "drift_value": _r(value - target_pct / 100.0 * total, 2),
            "out_of_band": d is not None and abs(d) > band + 1e-9}


def _r(x, n: int = 6):
    return None if x is None else round(x, n)


def evaluate(model: dict, hold: list[dict]) -> dict:
    """Current vs target of a stored model (load_model) for valued holdings (holdings()). Pure."""
    sleeves = model["sleeves"]
    member_of: dict[str, tuple[int, int]] = {}
    for si, s in enumerate(sleeves):
        for mi, m in enumerate(s["members"]):
            member_of[base(m["ticker"])] = (si, mi)
    idx = {s["id"]: i for i, s in enumerate(sleeves)}
    tags = {base(t): sid for t, sid in (model.get("tags") or {}).items()}
    acc = [{"value": 0.0, "members": [{"value": 0.0, "qty": 0.0, "held": None} for _ in s["members"]],
            "others": [], "unpriced": []} for s in sleeves]
    untagged, excluded, unpriced = [], [], []
    total = 0.0
    for h in hold:
        b = base(h["ticker"])
        where: tuple[int, int | None] | None = None
        how = "member"
        if b in tags and (tags[b] is None or tags[b] in idx):
            if tags[b] is None:
                excluded.append({"ticker": h["ticker"], "qty": h["qty"], "value": _r(h["value"], 2),
                                 "currency": h["currency"]})
                continue
            si = idx[tags[b]]
            mi = member_of.get(b)
            where, how = (si, mi[1]) if mi and mi[0] == si else (si, None), "tag"
        elif b in member_of:
            where = member_of[b]
        if h["value"] is None:
            unpriced.append({"ticker": h["ticker"], "qty": h["qty"], "currency": h["currency"], "reason": h["reason"],
                             "sleeve_id": sleeves[where[0]]["id"] if where else None})
            if where:
                acc[where[0]]["unpriced"].append(h["ticker"])
            continue
        total += h["value"]
        if where is None:
            untagged.append(h)
            continue
        si, mi = where
        acc[si]["value"] += h["value"]
        if mi is None:
            acc[si]["others"].append({"ticker": h["ticker"], "qty": h["qty"], "value": h["value"],
                                      "currency": h["currency"], "how": how})
        else:
            a = acc[si]["members"][mi]
            a.update(value=h["value"], qty=h["qty"], held=h)
    out_s = []
    for s, a in zip(sleeves, acc):
        band = s["band_pct"]
        members = []
        no_price = {base(u) for u in a["unpriced"]}
        for m, ma in zip(s["members"], a["members"]):
            h = ma["held"]
            members.append({**m, "value": _r(ma["value"], 2), "qty": ma["qty"], "held": h is not None,
                            "unpriced": base(m["ticker"]) in no_price,
                            "price": h["last"] if h else None, "price_brl": _r(h["price_brl"], 8) if h else None,
                            "currency": h["currency"] if h else currency_of(m["ticker"]), "avg": h["avg"] if h else None,
                            "price_date": h["last_date"] if h else None,
                            "band_pp": _r(band * m["weight_pct"] / 100.0),
                            **_drift(ma["value"], m["target_pct"], total, band * m["weight_pct"] / 100.0)})
        others_value = sum(o["value"] for o in a["others"])
        out_s.append({**{k: s[k] for k in ("id", "name", "asset_class", "target_pct", "band_pct", "method", "opt_window",
                                             "computed_at", "needs_recalc", "members_sum", "rest_pct",
                                             "rest_target_pct")},
                      "value": _r(a["value"], 2), **_drift(a["value"], s["target_pct"], total, band),
                      "members": members,
                      "others": [{**o, "value": _r(o["value"], 2), "current_pct": _r(_pct(o["value"], total))}
                                 for o in a["others"]],
                      "others_value": _r(others_value, 2),
                      "rest": {"target_pct": s["rest_target_pct"], "value": _r(others_value, 2),
                               **_drift(others_value, s["rest_target_pct"], total,
                                        band * s["rest_pct"] / 100.0)},
                      "unpriced": a["unpriced"]})
    by_class: dict[str, list] = {}
    for s in sleeves:
        if s["asset_class"]:
            by_class.setdefault(s["asset_class"], []).append(s)
    unt = []
    for h in untagged:
        cands = by_class.get(class_of(h["ticker"]) or "", [])
        sug = {"sleeve_id": cands[0]["id"], "name": cands[0]["name"]} if len(cands) == 1 else None
        unt.append({"ticker": h["ticker"], "qty": h["qty"], "value": _r(h["value"], 2), "currency": h["currency"],
                    "current_pct": _r(_pct(h["value"], total)), "class": class_of(h["ticker"]), "suggest": sug})
    untagged_value = sum(h["value"] for h in untagged)
    drifts = [abs(s["drift_pp"]) for s in out_s if s["drift_pp"] is not None]
    return {
        "total": _r(total, 2), "allocated": _r(total - untagged_value, 2), "sleeves": out_s,
        "untagged": unt, "untagged_value": _r(untagged_value, 2), "untagged_pct": _r(_pct(untagged_value, total)),
        "excluded": excluded, "unpriced": unpriced,
        "max_drift_pp": _r(max(drifts)) if drifts else None,
        "flags": {"out_of_band": sum(1 for s in out_s if s["out_of_band"]), "untagged": len(unt),
                  "unpriced": len(unpriced), "needs_recalc": sum(1 for s in out_s if s["needs_recalc"])},
    }


def _history(mid: int, limit: int = HISTORY_ROWS) -> list[dict]:
    out = []
    for r in store.rows("SELECT day, at, reason, targets FROM alloc_target_log WHERE model_id=? "
                        "ORDER BY day DESC, id DESC LIMIT ?", (mid, limit)):
        try:
            t = json.loads(r["targets"])
        except (TypeError, ValueError):
            continue
        out.append({"day": r["day"], "at": r["at"], "reason": r["reason"], "sleeves": t.get("sleeves") or [],
                    "members": t.get("members") or {}})
    return out


def valued(mid, refresh: bool = False) -> dict:
    """The model with today's values (load_model + evaluate on the LEDGER)."""
    model = load_model(mid)
    led = _ledger_positions()
    hold = holdings(model["account"], led)
    fetched = None
    if refresh:
        missing = [h["ticker"] for h in hold if h["value"] is None and h["reason"] == NO_PRICE]
        if missing:
            got = _price_lookup(missing)
            led = _ledger_positions()
            hold = holdings(model["account"], led)
            still = {h["ticker"] for h in hold if h["value"] is None}
            # "ok" only when the LEDGER now values it: a source that answers without filling price_bar (the brapi
            # crypto bars) leaves the position unpriced in PORT too, and the answer says so
            fetched = {t: (p["error"] if "error" in p else "ok" if t not in still else
                           "preço obtido, mas não guardado para o LEDGER / price fetched but not stored for the LEDGER")
                       for t, p in got.items()}
    ev = evaluate(model, hold)
    accounts = sorted({p["account"] for p in led.get("positions") or [] if p.get("account")})
    return {"model": {k: model[k] for k in ("id", "name", "account", "base_currency", "note", "created_at",
                                            "updated_at", "targets_sum", "valid", "problems")},
            "tags": model["tags"], **ev, "fx": led.get("fx") or {},
            "market_value_reason": led.get("market_value_reason"), "accounts": accounts,
            "history": _history(model["id"]), "refreshed": fetched, "as_of": today(), "note": NOTE}


# ---------------------------------------------------------------- rebalance (read-only)

def waterfill(gaps: list[float], budget: float) -> list[float]:
    """Buys ≥ 0 adding up to min(budget, Σ positive gaps) that minimise Σ (gap − buy)²: buy_i = max(0, gap_i − λ)."""
    pos = [max(0.0, g) for g in gaps]
    if budget <= 0 or not any(pos):
        return [0.0] * len(gaps)
    if sum(pos) <= budget + 1e-9:
        return pos
    srt = sorted(pos, reverse=True)
    acc = 0.0
    lam = 0.0
    for k, g in enumerate(srt, 1):
        acc += g
        lam = (acc - budget) / k
        if k == len(srt) or srt[k] <= lam:
            break
    return [max(0.0, g - lam) for g in pos]


def _lot(ticker: str, frac: bool) -> float:
    from .optimiser import lot_size
    return lot_size(ticker, frac)


def _round_down(q: float, lot: float) -> float:
    n = math.floor(q / lot + 1e-9)
    return round(n * lot, 8)


def plan(ev: dict, cash: float, mode: str, quotes: dict[str, dict], frac: bool = False) -> dict:
    """Trade list from an evaluation. quotes: {member ticker: {price, price_brl, currency, date, source} | {error}}."""
    from .optimiser import discrete_allocation
    total = ev["total"] or 0.0
    t1 = total + cash
    buckets = []
    for s in ev["sleeves"]:
        for m in s["members"]:
            q = quotes.get(m["ticker"]) or {}
            blocked = None
            if m.get("unpriced"):
                blocked = "posição sem preço no LEDGER / position without a price in the LEDGER"
            elif not q.get("price_brl"):
                blocked = q.get("error") or NO_PRICE
            buckets.append({"kind": "member", "sleeve_id": s["id"], "sleeve": s["name"], "ticker": m["ticker"],
                            "target_pct": m["target_pct"], "cur": m["value"] or 0.0, "qty_held": m["qty"] or 0.0,
                            "avg": m["avg"], "price": q.get("price"), "price_brl": q.get("price_brl"),
                            "currency": q.get("currency") or m["currency"], "price_date": q.get("date"),
                            "lot": _lot(m["ticker"], frac), "blocked": blocked})
        if s["rest_target_pct"] > EPS or (s["others_value"] or 0) > EPS:
            buckets.append({"kind": "class", "sleeve_id": s["id"], "sleeve": s["name"], "ticker": None,
                            "target_pct": s["rest_target_pct"], "cur": s["others_value"] or 0.0, "blocked": None,
                            "holders": [o["ticker"] for o in s["others"]]})
    for b in buckets:
        b["target_value"] = b["target_pct"] / 100.0 * t1
        b["gap"] = b["target_value"] - b["cur"]
        b["buy"] = b["sell_qty"] = b["sell_value"] = b["buy_qty"] = 0.0
    rows = []
    proceeds = 0.0
    class_sells = 0.0
    if mode == "full":
        for b in buckets:
            if b["gap"] >= -0.005 or b["blocked"]:
                continue
            if b["kind"] == "class":
                class_sells += -b["gap"]
                b["class_sell"] = -b["gap"]
                continue
            held = b["qty_held"]
            if held <= 0:
                continue
            if b["target_value"] <= EPS:
                q = held
            else:
                q = min(held, _round_down(-b["gap"] / b["price_brl"], b["lot"]))
            if q <= 0:
                continue
            b["sell_qty"] = q
            b["sell_value"] = q * b["price_brl"]
            proceeds += b["sell_value"]
    budget = cash + proceeds
    cand = [b for b in buckets if not b["blocked"] and b["gap"] > 0.005]
    amounts = waterfill([b["gap"] for b in cand], budget)
    for b, a in zip(cand, amounts):
        b["buy"] = a
    mem = [b for b in cand if b["kind"] == "member" and b["buy"] > 0.005]
    member_budget = sum(b["buy"] for b in mem)
    leftover = budget - sum(b["buy"] for b in cand)
    lots_note = None
    if mem and member_budget > 0:
        alloc = discrete_allocation({b["ticker"]: b["buy"] / member_budget for b in mem},
                                    {b["ticker"]: b["price_brl"] for b in mem}, member_budget,
                                    {b["ticker"]: b["lot"] for b in mem})
        got = {r["ticker"]: r for r in alloc["rows"]}
        for b in mem:
            r = got.get(b["ticker"]) or {}
            b["buy_qty"] = float(r.get("shares") or 0.0)
            b["buy_rounded"] = b["buy_qty"] * b["price_brl"]
            if b["buy_qty"] <= 0 and b["buy"] >= 0.005:
                lots_note = True
        leftover += alloc["leftover"]
    for b in buckets:
        if b["kind"] == "member":
            b["after"] = b["cur"] + b.get("buy_rounded", 0.0) - b["sell_value"]
        else:
            b["after"] = b["cur"] + b["buy"]
    invested_after = sum(b["after"] for b in buckets) + (ev["untagged_value"] or 0.0)
    # rows: sells first, then buys, then class-level amounts and what could not be priced
    for b in buckets:
        common = {"sleeve_id": b["sleeve_id"], "sleeve": b["sleeve"], "ticker": b["ticker"],
                  "target_pct": _r(b["target_pct"]), "target_value": _r(b["target_value"], 2),
                  "current_value": _r(b["cur"], 2), "after_value": _r(b["after"], 2),
                  "after_pct": _r(_pct(b["after"], invested_after))}
        if b["kind"] == "member" and b["sell_qty"] > 0:
            fx = b["price_brl"] / b["price"] if b.get("price") else 1.0
            gain = (b["price"] - b["avg"]) * b["sell_qty"] * fx if b.get("avg") is not None and b.get("price") else None
            rows.append({**common, "action": "SELL", "qty": round(b["sell_qty"], 8), "lot": b["lot"],
                         "price": b["price"], "currency": b["currency"], "price_brl": _r(b["price_brl"], 8),
                         "value": _r(-b["sell_value"], 2), "gain_est": _r(gain, 2),
                         "ir_flag": gain is not None and gain > 0.01})
    for b in buckets:
        common = {"sleeve_id": b["sleeve_id"], "sleeve": b["sleeve"], "ticker": b["ticker"],
                  "target_pct": _r(b["target_pct"]), "target_value": _r(b["target_value"], 2),
                  "current_value": _r(b["cur"], 2), "after_value": _r(b["after"], 2),
                  "after_pct": _r(_pct(b["after"], invested_after))}
        if b["kind"] == "member" and b.get("buy_qty", 0) > 0:
            rows.append({**common, "action": "BUY", "qty": round(b["buy_qty"], 8), "lot": b["lot"], "price": b["price"],
                         "currency": b["currency"], "price_brl": _r(b["price_brl"], 8),
                         "value": _r(b["buy_rounded"], 2), "gain_est": None, "ir_flag": False})
        elif b["kind"] == "class" and b["buy"] > 0.005:
            rows.append({**common, "action": "CLASS_BUY", "qty": None, "lot": None, "price": None, "currency": "BRL",
                         "price_brl": None, "value": _r(b["buy"], 2), "gain_est": None, "ir_flag": False,
                         "holders": b["holders"]})
        elif b["kind"] == "class" and b.get("class_sell"):
            rows.append({**common, "action": "CLASS_SELL", "qty": None, "lot": None, "price": None, "currency": "BRL",
                         "price_brl": None, "value": _r(-b["class_sell"], 2), "gain_est": None, "ir_flag": False,
                         "holders": b["holders"]})
        elif b["blocked"] and b["gap"] > 0.005:
            rows.append({**common, "action": "NO_PRICE", "qty": None, "lot": b.get("lot"), "price": None,
                         "currency": b.get("currency"), "price_brl": None, "value": None, "gain_est": None,
                         "ir_flag": False, "reason": b["blocked"]})
    sl_after = []
    for s in ev["sleeves"]:
        after = sum(b["after"] for b in buckets if b["sleeve_id"] == s["id"])
        ap = _pct(after, invested_after)
        sl_after.append({"id": s["id"], "name": s["name"], "target_pct": s["target_pct"], "band_pct": s["band_pct"],
                         "before_pct": s["current_pct"], "after_pct": _r(ap), "after_value": _r(after, 2),
                         "drift_before_pp": s["drift_pp"],
                         "drift_after_pp": _r(None if ap is None else ap - s["target_pct"]),
                         "out_of_band_after": ap is not None and abs(ap - s["target_pct"]) > s["band_pct"] + 1e-9})
    before = [abs(x["drift_before_pp"]) for x in sl_after if x["drift_before_pp"] is not None]
    after_d = [abs(x["drift_after_pp"]) for x in sl_after if x["drift_after_pp"] is not None]
    notes = []
    if lots_note:
        notes.append("lote padrão de 100 na B3 deixou ativos sem compra: use o fracionário (frac=1) / the standard B3 lot "
                     "of 100 left members unbought: use odd lots (frac=1)")
    if any(r["action"] == "NO_PRICE" for r in rows):
        notes.append("ativos sem preço ficaram fora da compra: o valor deles sobra como caixa / members without a price "
                     "were left out of the buys: their amount is left over as cash")
    if ev["untagged_value"]:
        notes.append("posições não classificadas contam no total com alvo 0% e não são negociadas / unclassified "
                     "positions count in the total with a 0% target and are not traded")
    if class_sells:
        notes.append("classes acima do alvo sem ativos definidos: reduzir à mão / sleeves above target without members: "
                     "trim by hand")
    return {
        "mode": mode, "cash": _r(cash, 2), "frac": frac, "rows": rows, "sleeves": sl_after,
        "summary": {"total_before": _r(total, 2), "total_target": _r(t1, 2), "total_after": _r(invested_after, 2),
                    "buys": _r(sum(r["value"] for r in rows if r["action"] == "BUY"), 2),
                    "sells": _r(-sum(r["value"] for r in rows if r["action"] == "SELL"), 2),
                    "class_buys": _r(sum(r["value"] for r in rows if r["action"] == "CLASS_BUY"), 2),
                    "class_sells": _r(class_sells, 2), "proceeds": _r(proceeds, 2), "leftover": _r(leftover, 2),
                    "max_drift_before_pp": _r(max(before)) if before else None,
                    "max_drift_after_pp": _r(max(after_d)) if after_d else None,
                    "ir_flags": sum(1 for r in rows if r.get("ir_flag"))},
        "notes": notes,
    }


def quotes_for(ev: dict) -> dict[str, dict]:
    """Prices of every member in BRL: held → the ledger's (PORT's) valuation; otherwise the last close the worker holds
    (price_bar), else the worker's price path; other currencies at the ledger's PTAX."""
    out: dict[str, dict] = {}
    need: dict[str, str | None] = {}
    for s in ev["sleeves"]:
        for m in s["members"]:
            if m["held"] and m["price_brl"]:
                out[m["ticker"]] = {"price": m["price"], "price_brl": m["price_brl"], "currency": m["currency"],
                                    "date": m["price_date"], "source": "LEDGER"}
            elif not m["held"] and not m.get("unpriced"):
                need[m["ticker"]] = m["currency"] or currency_of(m["ticker"])
    if not need:
        return out
    raw: dict[str, dict] = {}
    for t in need:
        p = _stored_price(t)
        if p:
            raw[t] = p
    missing = [t for t in need if t not in raw]
    if missing:
        raw.update(_price_lookup(missing))
    fxr = _fx({c for c in need.values() if c})
    for t, cur in need.items():
        p = raw.get(t) or {"error": NO_PRICE}
        if "error" in p:
            out[t] = {"error": f"{t}: {p['error']}"}
            continue
        if cur is None:
            out[t] = {"error": f"{t}: moeda desconhecida / unknown currency"}
            continue
        r = (1.0, p["date"]) if cur == "BRL" else _rate(fxr, cur, p["date"])
        if isinstance(r, str):
            out[t] = {"error": f"{t}: {r}"}
            continue
        out[t] = {"price": p["last"], "price_brl": p["last"] * r[0], "currency": cur, "date": p["date"],
                  "source": p.get("source"), "fx_rate": r[0] if cur != "BRL" else None}
    return out


def rebalance(mid, cash, mode: str = "contrib", frac: bool = False) -> dict:
    model = load_model(mid)
    if not model["valid"]:
        raise ValueError("modelo incompleto: " + "; ".join(model["problems"]) + " / model is incomplete")
    if mode not in MODES:
        raise ValueError(f"mode deve ser um de / mode must be one of: {', '.join(MODES)}")
    cash = _num(cash, "cash", 0, MAX_CASH, 0.0)
    if mode == "contrib" and cash <= 0:
        raise ValueError("informe o valor do aporte (cash > 0) / enter the amount to invest (cash > 0)")
    led = _ledger_positions()
    ev = evaluate(model, holdings(model["account"], led))
    if not ev["total"] and cash <= 0:
        raise ValueError("carteira sem valor e sem aporte / no portfolio value and no cash to invest")
    quotes = quotes_for(ev)
    out = plan(ev, cash, mode, quotes, frac)
    return {"model": {k: model[k] for k in ("id", "name", "account")}, **out,
            "unpriced": ev["unpriced"], "untagged_value": ev["untagged_value"],
            "prices": {t: {k: q.get(k) for k in ("price", "price_brl", "currency", "date", "source", "error")}
                       for t, q in quotes.items()},
            "fx": led.get("fx") or {}, "as_of": today(), "read_only": True, "note": REBALANCE_NOTE}


# ---------------------------------------------------------------- target history for the research tearsheet

def target_weights(ticker: str, frm: str, to: str) -> list[dict]:
    """One entry per model whose target held `ticker` at some point in [frm, to]: its weight in the whole model (%,
    sleeve target × weight in sleeve) as a daily step series on business days, from alloc_target_log. None before the
    model's first logged target, 0.0 while the model existed without it. `last` = the value at `to`."""
    from .performance import business_days
    b = base(ticker)
    d0 = date.fromisoformat(_day(frm, "from") or today())
    d1 = date.fromisoformat(_day(to, "to") or today())
    if d0 > d1:
        raise ValueError("from depois de to / from after to")
    _db()
    names = {r["id"]: r["name"] for r in store.rows("SELECT id, name FROM alloc_model")}
    logs: dict[int, list[tuple[str, float]]] = {}
    for r in store.rows("SELECT model_id, day, targets FROM alloc_target_log ORDER BY model_id, day, id"):
        if r["model_id"] not in names:
            continue
        try:
            members = json.loads(r["targets"]).get("members") or {}
        except (TypeError, ValueError, AttributeError):
            continue
        pct = sum(float(v or 0.0) for t, v in members.items() if base(t) == b)
        logs.setdefault(r["model_id"], []).append((r["day"], pct))
    days = [d.isoformat() for d in business_days(d0, d1)]
    s0, s1 = d0.isoformat(), d1.isoformat()
    out = []
    for mid in sorted(logs):
        snaps = logs[mid]
        # in effect during [frm, to]: the snapshot in force at frm and every later one up to `to`
        live = [p for i, (day, p) in enumerate(snaps)
                if day <= s1 and (i + 1 == len(snaps) or snaps[i + 1][0] > s0)]
        if not any(p > EPS for p in live):
            continue

        def at(day: str):
            v = None
            for sd, p in snaps:
                if sd > day:
                    break
                v = p
            return None if v is None else round(v, 6)
        out.append({"key": f"model:{mid}", "name": f"{names[mid]} (alvo / target)", "kind": "target",
                    "series": [[d, at(d)] for d in days], "last": at(s1)})
    return out


# ---------------------------------------------------------------- HTTP

def h_list(q):
    """Model portfolios (ALOC): id, name, LEDGER account (null = all), number of sleeves and members, sum of targets,
    validity; plus the ledger's accounts, the asset classes, the weighting methods and the default band (p.p.)."""
    _db()
    rows = store.rows(
        "SELECT m.*, (SELECT COUNT(*) FROM alloc_sleeve s WHERE s.model_id = m.id) AS n_sleeves, "
        "(SELECT COUNT(*) FROM alloc_member a JOIN alloc_sleeve s ON s.id = a.sleeve_id WHERE s.model_id = m.id) AS n_members, "
        "(SELECT COALESCE(SUM(target_pct), 0) FROM alloc_sleeve s WHERE s.model_id = m.id) AS targets_sum "
        "FROM alloc_model m ORDER BY m.name COLLATE NOCASE, m.id")
    for r in rows:
        r["targets_sum"] = round(r["targets_sum"] or 0.0, 6)
        r["valid"] = r["n_sleeves"] > 0 and abs(r["targets_sum"] - 100.0) <= SUM_TOL
    try:
        accounts = [r["account"] for r in store.rows("SELECT DISTINCT account FROM ledger_txn WHERE account IS NOT NULL "
                                                     "ORDER BY account")]
    except Exception:  # noqa: BLE001 — a store without the ledger table yet
        accounts = []
    return {"models": rows, "accounts": accounts, "classes": class_list(), "methods": list(METHODS),
            "opt_methods": list(OPT_METHODS), "windows": list(OPT_WINDOWS), "default_band": DEFAULT_BAND,
            "modes": list(MODES)}


def h_model(q, mid):
    """One model with today's values: per sleeve target %, band (p.p.), current value (BRL) and %, drift in p.p. and
    BRL, out-of-band flag, members (model-level target, value, drift), positions tagged but not members, class-level
    rest; untagged positions (with a suggested sleeve), excluded and unpriced ones; target history. refresh=1 first
    fetches prices for positions without one."""
    return valued(mid, refresh=str(q.get("refresh") or "") in ("1", "true", "yes"))


def h_rebalance(q, mid):
    """Trade list to the model's targets — read-only, never written to the LEDGER. cash = new money (BRL); mode=contrib
    (buys with the new money only) or full (also sells above target); frac=1 uses B3 odd lots of 1 instead of 100.
    Rows: SELL / BUY (ticker, qty in lots, price, BRL value, estimated gain and tax flag on sells), CLASS_BUY /
    CLASS_SELL (an amount for a sleeve without members), NO_PRICE; sleeves before / after; leftover cash."""
    return rebalance(mid, q.get("cash"), str(q.get("mode") or "contrib").strip().lower(),
                     str(q.get("frac") or "") in ("1", "true", "yes"))


_OPS = {
    "create": lambda b: {"ok": True, "model": create_model(b.get("model") if "model" in b else b)},
    "update": lambda b: {"ok": True, "model": update_model(b.get("id"), b.get("model") or {})},
    "delete": lambda b: delete_model(b.get("id")),
    "duplicate": lambda b: {"ok": True, "model": duplicate_model(b.get("id"), b.get("name"))},
    "tag": lambda b: set_tags(b.get("id"), b.get("tags") if "tags" in b else
                              {k: b.get(k) for k in ("ticker", "sleeve_id", "exclude")}),
    "recalc": lambda b: recalc(b.get("id"), b.get("sleeve_id"), b.get("window"), b.get("as_of")),
}


def op(body) -> dict:
    """POST /api/alloc {op, ...}: create {model} / update {id, model} / delete {id} / duplicate {id, name?} / tag {id,
    tags: [{ticker, sleeve_id | exclude}]} / recalc {id, sleeve_id, window?} (PORTOPT weights for MINVAR / RP /
    MAXSHARPE sleeves). Model: {name, account?, note?, as_of?, sleeves: [{id?, name, asset_class?, target_pct, band_pct?,
    method?, opt_window?, members: [{ticker, weight_pct?}]}]}."""
    if not isinstance(body, dict):
        raise ValueError("corpo deve ser um objeto JSON / body must be a JSON object")
    kind = str(body.get("op") or "").strip().lower()
    fn = _OPS.get(kind)
    if fn is None:
        raise ValueError(f"op deve ser uma de / op must be one of: {', '.join(_OPS)}")
    return fn(body)


ROUTES_GET = [
    (r"^/api/alloc$", h_list),
    (r"^/api/alloc/(\d+)$", h_model),
    (r"^/api/alloc/(\d+)/rebalance$", h_rebalance),
]
ROUTES_POST = [(r"^/api/alloc$", lambda body: op(body))]
