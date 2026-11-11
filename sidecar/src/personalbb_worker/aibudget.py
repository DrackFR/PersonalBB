"""ASK cost policy (C14, audit finding A09): the daily AI ceiling as a reservation, not a look at past spend.

Every Messages call made through ai.call / ai.stream first reserves its worst-case cost in one SQLite transaction
(BEGIN IMMEDIATE): "spent today + open reservations + this one <= daily ceiling" and the INSERT are one atomic
step, so threads and processes that share the state database cannot all pass the check before any of them records
anything. When the call returns, the reservation is replaced by the cost of the usage the provider reported; when it
fails after the request went out, is cancelled or its stream breaks, the reservation becomes spend at the worst case
(an estimate row); when it is certain nothing was billed (not sent, or the API answered with an HTTP error) it is
released. docs/ask-cost.md has the whole policy, the estimator and its bias, and the defaults.

The worst case of one call (estimate → `_curve`):

    input tokens  × input price × cache-write multiplier          (1.25 with cache_control, 2 with a 1-hour TTL)
  + max_tokens    × output price                                   (thinking is inside max_tokens)
  + web searches  × (fee + WEB_SEARCH_INPUT_TOKENS of results)     (the tool's max_uses)
  + one more attempt at the dearest fallback target's price        (only with server-side `fallbacks`)

Input tokens, in this order: the API's own count for requests that carry a document or image (ai.count_tokens, an
unbilled request); the exact prompt size the API reported for the longest prefix of this request already answered in
this process, plus the bytes of what was appended; else the UTF-8 bytes of system + tools + messages (a token is at
least one byte, so this bounds text from above — by 2–4× for prose and JSON).

Only stdlib. ai.py is imported inside the functions (it imports this module at its top).
"""

import hashlib
import json
import math
import os
import socket
import sqlite3
import ssl
import threading
import time
import uuid
from collections import OrderedDict

from . import store
from .net import SourceError, now_iso

# User settings (ai.DEFAULTS gets these; ASK → Ajustes edits them). Why these values: docs/ask-cost.md § Defaults.
LIMIT_DEFAULTS = {"call_usd": 3.5, "turn_usd": 4.0, "max_output_tokens": 32_000}
LIMIT_RANGES = {"call_usd": (0.01, 500.0), "turn_usd": (0.01, 500.0), "max_output_tokens": (1_024, 128_000)}

MIN_OUTPUT_TOKENS = 4_096          # a call's output is lowered to fit a limit, but never below this (or what it asked)
STALE_S = 30 * 60                  # an open reservation older than this becomes spend at its worst case
KEEP_DAYS = 35                     # closed reservations are kept this long (audit trail), then pruned
OVERHEAD_TOKENS = 1_000            # the API's tool-use preamble and message framing, on top of the byte bound
PER_MESSAGE_TOKENS = 16            # framing of each message appended after a known prefix
WEB_SEARCH_INPUT_TOKENS = 8_000    # allowance (not a bound) for the results one web search adds to the prompt
WEB_DEFAULT_USES = 10              # a web tool without max_uses
EPS = 1e-9

DDL = """
CREATE TABLE IF NOT EXISTS ai_reservation (
  id TEXT PRIMARY KEY, ts TEXT NOT NULL, opened REAL NOT NULL, day TEXT NOT NULL, feature TEXT NOT NULL, model TEXT,
  ref TEXT, worst REAL NOT NULL, est_input INTEGER, max_output INTEGER, how TEXT, state TEXT NOT NULL, pid INTEGER,
  closed TEXT, cost REAL, usage_id INTEGER, note TEXT);
CREATE INDEX IF NOT EXISTS ix_ai_reservation_state ON ai_reservation(state, day);
"""
# state: open → settled (the provider's usage) | estimated (worst case kept as spend) | released (nothing billed)

_lock = threading.Lock()
_ready = False
_seen: "OrderedDict[bytes, int]" = OrderedDict()   # digest of (model, system, tools, messages[:k]) → prompt tokens
_SEEN_MAX = 512


class BudgetError(ValueError):
    """A call refused before any request: `limit` is day | call | turn, `left` what that limit still allows and
    `need` the smallest reservation this call can run with (US$)."""

    def __init__(self, message: str, limit: str, left: float, need: float):
        super().__init__(message)
        self.limit, self.left, self.need = limit, left, need


# ------------------------------------------------------------------ storage

def _db():
    global _ready
    from . import ai
    conn = ai._db()  # ai_usage first: estimates and settlements are rows of it
    if not _ready:
        with _lock:
            conn.executescript(DDL)
            conn.commit()
            _ready = True
    return conn


def _totals(conn, day: str) -> tuple[float, float]:
    """(spent, held) of a day: recorded cost (provider usage and estimates) and the open reservations opened on it."""
    spent = conn.execute("SELECT coalesce(sum(cost), 0) FROM ai_usage WHERE day=?", (day,)).fetchone()[0]
    held = conn.execute("SELECT coalesce(sum(worst), 0) FROM ai_reservation WHERE state='open' AND day=?",
                        (day,)).fetchone()[0]
    return float(spent or 0), float(held or 0)


def _usage_row(conn, day: str, feature: str, model: str | None, usage: dict | None, cost: float, ref) -> int:
    u = usage or {}
    cur = conn.execute(
        "INSERT INTO ai_usage (ts, day, feature, model, input, output, cache_read, cache_write, web, cost, ref) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (now_iso(), day, feature, model, u.get("input_tokens"), u.get("output_tokens"),
         u.get("cache_read_input_tokens"), u.get("cache_creation_input_tokens"),
         (u.get("server_tool_use") or {}).get("web_search_requests"), cost, ref))
    return cur.lastrowid


def _sweep(conn, now: float | None = None) -> int:
    """Inside a write transaction: open reservations older than STALE_S (a killed worker, a call that never came
    back) become spend at their worst case on the day they were opened; old closed rows are pruned."""
    now = time.time() if now is None else now
    stale = conn.execute("SELECT id, day, feature, model, ref, worst FROM ai_reservation WHERE state='open' AND opened<?",
                         (now - STALE_S,)).fetchall()
    for rid, day, feature, model, ref, worst in stale:
        uid = _usage_row(conn, day, feature, model, None, worst, ref)
        conn.execute("UPDATE ai_reservation SET state='estimated', closed=?, cost=?, usage_id=?, note=? WHERE id=?",
                     (now_iso(), worst, uid, "stale: sem desfecho após %d min" % (STALE_S // 60), rid))
    conn.execute("DELETE FROM ai_reservation WHERE state<>'open' AND opened<?", (now - KEEP_DAYS * 86400,))
    return len(stale)


def sweep() -> int:
    """Convert stale reservations now (status and tests; reserve() does it by itself)."""
    conn = _db()
    if not conn.execute("SELECT 1 FROM ai_reservation WHERE state='open' AND opened<? LIMIT 1",
                        (time.time() - STALE_S,)).fetchone():
        return 0
    with store._transaction(conn):
        return _sweep(conn)


def held(day: str | None = None) -> float:
    from . import ai
    return _totals(_db(), day or ai._today())[1]


def left(s: dict | None = None) -> float:
    """What the daily ceiling still allows: ceiling − spent − open reservations (may be negative)."""
    from . import ai
    s = s or ai.settings()
    spent, hold = _totals(_db(), ai._today())
    return float(s["budget_usd"]) - spent - hold


# ------------------------------------------------------------------ settings

def limits(s: dict) -> dict:
    out = {}
    for k, (lo, hi) in LIMIT_RANGES.items():
        try:
            v = float(s.get(k, LIMIT_DEFAULTS[k]))
        except (TypeError, ValueError):
            v = float("nan")
        v = min(max(v, lo), hi) if math.isfinite(v) else LIMIT_DEFAULTS[k]
        out[k] = int(v) if k == "max_output_tokens" else float(v)
    return out


def save_limits(body: dict, cur: dict) -> None:
    """save_settings: validate call_usd / turn_usd / max_output_tokens from the request into the settings dict."""
    labels = {"call_usd": "limite por chamada (US$)", "turn_usd": "limite por pergunta (US$)",
              "max_output_tokens": "máximo de tokens de saída por chamada"}
    for k, (lo, hi) in LIMIT_RANGES.items():
        if k not in body:
            continue
        try:
            v = float(body[k])
        except (TypeError, ValueError):
            raise ValueError(f"{labels[k]}: número inválido") from None
        if not math.isfinite(v) or not lo <= v <= hi:
            raise ValueError(f"{labels[k]} entre {lo:g} e {hi:g}")
        cur[k] = int(v) if k == "max_output_tokens" else v


# ------------------------------------------------------------------ worst case

def dearest() -> str:
    """The most expensive model of the price table: what a model without a price entry is charged as."""
    from . import ai
    return max(ai.PRICES, key=lambda m: (ai.PRICES[m][0] + ai.PRICES[m][1], m))


def dearest_fallback() -> str:
    """The most expensive model a server-side refusal fallback may serve (ai.FALLBACK_PRICES, published prices):
    the price of the extra attempt reserved for a request sent with `fallbacks`. Which target a refusal category
    routes to is not published, so the dearest documented target is reserved; a fallback served by a model outside
    that table is costed at the dearest price of the whole table at settle and counted in over_reservation_today."""
    from . import ai
    t = ai.FALLBACK_PRICES
    return max(t, key=lambda m: (t[m][0] + t[m][1], m)) if t else dearest()


def _dumps(x) -> bytes:
    return json.dumps(x, ensure_ascii=False, separators=(",", ":"), default=str).encode("utf-8", "surrogatepass")


def _walk(x):
    if isinstance(x, dict):
        yield x
        for v in x.values():
            yield from _walk(v)
    elif isinstance(x, list):
        for v in x:
            yield from _walk(v)


def _prefixes(body: dict) -> tuple[int, list[bytes], list[int]]:
    """(bytes of system + tools, digest after each message, bytes of each message)."""
    head = _dumps([body.get("system"), body.get("tools")])
    h = hashlib.sha256(_dumps(body.get("model")) + head)
    digests, sizes = [], []
    for m in body.get("messages") or []:
        b = _dumps(m)
        h.update(b)
        sizes.append(len(b))
        digests.append(h.digest())
    return len(head), digests, sizes


def estimate_input(body: dict) -> dict:
    """{tokens, how, digest}: prompt tokens this request can have at most. how = count (the API counted it) |
    prefix (exact size of an answered prefix + bytes of the rest) | bytes (1 token per UTF-8 byte)."""
    from . import ai
    base, digests, sizes = _prefixes(body)
    digest = digests[-1] if digests else None
    blocks = [d for d in _walk(body.get("messages")) if d.get("type") in ("document", "image")]
    if blocks:
        n = int(ai.count_tokens(body) or 0)
        if n > 0:
            return {"tokens": n, "how": "count", "digest": digest}
        if any((b.get("source") or {}).get("type") == "base64" for b in blocks):
            raise ValueError("não foi possível contar os tokens do documento; sem contagem não há como reservar o "
                             "custo / could not count the document's tokens")
    with _lock:
        for k in range(len(digests), 0, -1):
            hit = _seen.get(digests[k - 1])
            if hit is not None:
                _seen.move_to_end(digests[k - 1])
                rest = sizes[k:]
                return {"tokens": hit + sum(rest) + PER_MESSAGE_TOKENS * len(rest), "how": "prefix", "digest": digest}
    return {"tokens": base + sum(sizes) + OVERHEAD_TOKENS, "how": "bytes", "digest": digest}


def _learn(digest: bytes | None, tokens: int) -> None:
    if digest is None or tokens <= 0:
        return
    with _lock:
        _seen[digest] = tokens
        _seen.move_to_end(digest)
        while len(_seen) > _SEEN_MAX:
            _seen.popitem(last=False)


def _web_uses(body: dict) -> int:
    n = 0
    for t in body.get("tools") or []:
        if isinstance(t, dict) and str(t.get("type") or "").startswith(("web_search", "web_fetch")):
            n += int(t.get("max_uses") or WEB_DEFAULT_USES)
    return n


def _cache_ttl(body: dict) -> str | None:
    """None (no cache writes), "5m" or "1h": the dearest cache_control of the request."""
    ttl = None
    for d in _walk(body):
        cc = d.get("cache_control")
        if isinstance(cc, dict):
            if cc.get("ttl") == "1h":
                return "1h"
            ttl = "5m"
    return ttl


def _curve(body: dict, in_tokens: int) -> dict:
    """The worst case as a line in the output cap: usd(max_tokens) = fixed + slope × max_tokens, with its parts."""
    from . import ai
    model = body.get("model") or ""
    web = _web_uses(body)
    ttl = _cache_ttl(body)
    tokens = in_tokens + web * WEB_SEARCH_INPUT_TOKENS
    fallback = bool(body.get("fallbacks"))

    def attempt(m: str, out: int) -> float:
        u = {"output_tokens": out, "server_tool_use": {"web_search_requests": web}}
        if ttl:
            u["cache_creation_input_tokens"] = tokens       # cost_of: 1.25 × input (the 5-minute write)
            if ttl == "1h":
                u["input_tokens"] = math.ceil(tokens * 0.75)  # + 0.75 × input = the 1-hour write's 2 ×
        else:
            u["input_tokens"] = tokens
        return ai.cost_of(m, u)

    def total(out: int) -> float:
        return attempt(model, out) + (attempt(dearest_fallback(), out) if fallback else 0.0)

    fixed = total(0)
    return {"fixed": fixed, "slope": (total(1_000_000) - fixed) / 1e6, "web": web, "ttl": ttl, "fallback": fallback,
            "priced_as": model if model in ai.PRICES else dearest(),
            "known_input": lambda usage, out: _known(model, usage, out, web, fallback, attempt)}


def _known(model: str, usage: dict, out: int, web: int, fallback: bool, attempt) -> float:
    """Worst case once the provider reported the prompt (message_start): its input tokens at their real classes,
    the full output cap, every permitted search, and the fallback attempt as reserved."""
    from . import ai
    u = {k: usage.get(k) or 0 for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")}
    u["cache_creation_input_tokens"] += web * WEB_SEARCH_INPUT_TOKENS
    u.update(output_tokens=out, server_tool_use={"web_search_requests": web})
    return ai.cost_of(model, u) + (attempt(dearest_fallback(), out) if fallback else 0.0)


def actual_cost(req_model: str, msg: dict) -> tuple[float, str | None]:
    """(US$, note) of a returned message. With a server-side fallback, usage.iterations has one entry per attempt
    (the refused one is billed too) and the top-level usage covers only the last: the larger of the two is charged.
    A model without a price entry is charged at the dearest price of the table (note says so)."""
    from . import ai
    usage = msg.get("usage") or {}
    served = msg.get("model") or req_model
    cost = ai.cost_of(served, usage)
    models = {served}
    its = [it for it in (usage.get("iterations") or []) if isinstance(it, dict)] if isinstance(usage.get("iterations"), list) else []
    if its:
        by_attempt = 0.0
        for it in its:
            m = it.get("model") or (served if it.get("type") == "fallback_message" else req_model)
            models.add(m)
            by_attempt += ai.cost_of(m, it)
        cost = max(cost, by_attempt)
    unknown = sorted(m for m in models if m not in ai.PRICES and m not in ai.FALLBACK_PRICES)
    note = f"sem preço na tabela: {', '.join(unknown)} cobrado como {dearest()}" if unknown else None
    return cost, note


# ------------------------------------------------------------------ reservations

def _usd(x: float) -> str:
    return f"US$ {x:.2f}" if abs(x) >= 0.1 or x == 0 else f"US$ {x:.4f}"


def _refusal(limit: str, cap: float, need: float, s: dict, lim: dict, spent: float, hold: float, turn) -> BudgetError:
    if limit == "day":
        if cap <= EPS:
            msg = (f"orçamento diário de IA atingido ({_usd(s['budget_usd'])}: gasto {_usd(spent)} + reservado "
                   f"{_usd(hold)}); aumente em ASK → Ajustes ou aguarde amanhã / daily AI budget reached")
        else:
            msg = (f"orçamento diário de IA: restam {_usd(cap)} de {_usd(s['budget_usd'])} (gasto {_usd(spent)} + "
                   f"reservado {_usd(hold)}) e esta chamada precisa reservar ao menos {_usd(need)} no pior caso; "
                   f"aumente o teto em ASK → Ajustes, use o modo Rápido ou aguarde amanhã / daily AI budget: "
                   f"{_usd(cap)} left of {_usd(s['budget_usd'])}, this call must reserve at least {_usd(need)} "
                   f"(worst case)")
    elif limit == "call":
        msg = (f"limite por chamada de IA ({_usd(lim['call_usd'])}): o pior caso desta chamada é de ao menos "
               f"{_usd(need)}; encurte o pedido ou aumente o limite em ASK → Ajustes / per-call AI limit "
               f"({_usd(lim['call_usd'])}): this call's worst case is at least {_usd(need)}")
    else:
        msg = (f"limite por pergunta ({_usd(lim['turn_usd'])}): esta resposta já gastou {_usd(turn or 0)} e a "
               f"próxima etapa precisa reservar ao menos {_usd(need)}; peça para continuar numa nova pergunta ou "
               f"aumente o limite em ASK → Ajustes / per-question limit ({_usd(lim['turn_usd'])}): {_usd(turn or 0)} "
               f"spent, the next step must reserve at least {_usd(need)}")
    return BudgetError(msg, limit, max(cap, 0.0), need)


def precheck(s: dict | None = None) -> None:
    """Cheap check before building a request: refuses when the day has nothing left. reserve() is the limit."""
    from . import ai
    s = s or ai.settings()
    spent, hold = _totals(_db(), ai._today())
    cap = float(s["budget_usd"]) - spent - hold
    if cap <= EPS:
        raise _refusal("day", cap, 0.0, s, limits(s), spent, hold, None)


class Reservation:
    """One call's hold on the daily ceiling. Exactly one of settle / interrupted / failed / release closes it;
    later calls return the cost already recorded."""

    def __init__(self, rid, feature, model, ref, day, worst, body, requested, curve, est):
        self.id, self.feature, self.model, self.ref, self.day = rid, feature, model, ref, day
        self.worst, self.body, self.max_tokens = worst, body, int(body.get("max_tokens") or 0)
        self.limited = self.max_tokens if self.max_tokens < requested else None  # output cap lowered to fit a limit
        self.est_input, self.how, self._digest, self._curve = est["tokens"], est["how"], est.get("digest"), curve
        self.state, self.cost, self.note = "open", None, None

    # -- outcomes

    def settle(self, msg) -> float:
        """The call returned: charge the usage the provider reported. Without usage, the worst case stays."""
        if self.state != "open":
            return self.cost or 0.0
        usage = msg.get("usage") if isinstance(msg, dict) else None
        if not isinstance(usage, dict) or not usage:
            return self._estimate(self.worst, None, "resposta sem usage: pior caso mantido")
        cost, note = actual_cost(self.model, msg)
        if cost > self.worst + 1e-6:
            note = "; ".join(x for x in (note, f"acima da reserva em {_usd(cost - self.worst)}") if x)
        served = msg.get("model") or self.model
        self._close("settled", cost, served, usage, note)
        its = usage.get("iterations")
        if served == self.model and not (isinstance(its, list) and len(its) > 1):  # one attempt, by the model asked
            _learn(self._digest, sum(usage.get(k) or 0 for k in
                                     ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")))
        return cost

    def interrupted(self, model: str | None = None, usage: dict | None = None, why: str | None = None) -> float:
        """The request went out and no final usage came back (cancelled, broken stream, timeout): the worst case
        stays as spend — with the prompt at its real size when the stream got as far as message_start."""
        if self.state != "open":
            return self.cost or 0.0
        cost = self.worst
        if usage and any(usage.get(k) for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")):
            cost = min(cost, self._curve["known_input"](usage, self.max_tokens))
            usage = {k: v for k, v in usage.items() if k != "output_tokens"}  # output unknown: not a count
        else:
            usage = None
        return self._estimate(cost, usage, why or "interrompida: uso desconhecido, pior caso mantido", model)

    def failed(self, err: BaseException | None) -> float:
        """The request raised before a response: released when nothing can have been billed, else kept."""
        if self.state != "open":
            return self.cost or 0.0
        why = not_billed(err)
        if why:
            return self.release(why)
        return self._estimate(self.worst, None, "falha depois do envio: uso desconhecido, pior caso mantido")

    def release(self, why: str = "não enviada") -> float:
        if self.state == "open":
            self._close("released", 0.0, None, None, why)
        return self.cost or 0.0

    # -- storage

    def _estimate(self, cost: float, usage, note: str, model: str | None = None) -> float:
        self._close("estimated", cost, model or self.model, usage, note)
        return cost

    def _close(self, state: str, cost: float, model, usage, note) -> None:
        conn = _db()
        with store._transaction(conn):
            row = conn.execute("SELECT state, usage_id, cost FROM ai_reservation WHERE id=?", (self.id,)).fetchone()
            if row is None or row[0] == "open":
                uid = None if state == "released" else _usage_row(conn, self.day, self.feature, model, usage, cost, self.ref)
                conn.execute("INSERT OR IGNORE INTO ai_reservation (id, ts, opened, day, feature, model, ref, worst, state) "
                             "VALUES (?,?,?,?,?,?,?,?,'open')",
                             (self.id, now_iso(), time.time(), self.day, self.feature, self.model, self.ref, self.worst))
                conn.execute("UPDATE ai_reservation SET state=?, closed=?, cost=?, usage_id=?, note=? WHERE id=?",
                             (state, now_iso(), cost, uid, note, self.id))
            elif row[0] == "estimated" and row[1] is not None and state != "estimated":
                # Swept as stale while the call was still running: the estimate row gets the real outcome.
                u = usage or {}
                if state == "released":
                    conn.execute("DELETE FROM ai_usage WHERE id=?", (row[1],))
                else:
                    conn.execute("UPDATE ai_usage SET model=?, input=?, output=?, cache_read=?, cache_write=?, web=?, cost=? "
                                 "WHERE id=?",
                                 (model, u.get("input_tokens"), u.get("output_tokens"), u.get("cache_read_input_tokens"),
                                  u.get("cache_creation_input_tokens"),
                                  (u.get("server_tool_use") or {}).get("web_search_requests"), cost, row[1]))
                conn.execute("UPDATE ai_reservation SET state=?, closed=?, cost=?, usage_id=?, note=? WHERE id=?",
                             (state, now_iso(), cost, None if state == "released" else row[1], note, self.id))
            else:
                state, cost, note = row[0], float(row[2] or 0), self.note  # closed elsewhere: keep what was recorded
        self.state, self.cost, self.note = state, cost, note


def not_billed(err: BaseException | None) -> str | None:
    """Why a failed request cannot have been billed, or None when it may have been (then the worst case stays).
    Certain: the request never left (fixtures mode, open circuit, invalid URL, DNS failure, connection refused, TLS
    certificate refused) or the API answered with an HTTP error instead of a message (errors carry no usage)."""
    if not isinstance(err, SourceError):
        return None
    if err.status is not None:
        return f"HTTP {err.status}: a API recusou o pedido, nada gerado"
    cause = err.__cause__
    if cause is None:
        return "não enviada (offline, circuito aberto ou URL inválida)"
    reason = getattr(cause, "reason", cause)
    if isinstance(reason, (ConnectionRefusedError, socket.gaierror, ssl.SSLCertVerificationError)):
        return "não enviada (" + type(reason).__name__ + ")"
    return None


def reserve(feature: str, body: dict, ref: str | None = None, turn: float | None = None) -> Reservation:
    """Reserve the worst case of one Messages call, or raise BudgetError before anything is sent.

    The output cap is the request's max_tokens, at most the max_output_tokens setting; when the worst case at that
    cap does not fit the tightest limit — what is left of the day, the per-call limit, the per-question limit minus
    `turn` (US$ this question already spent) — the cap is lowered to what fits, down to MIN_OUTPUT_TOKENS (or the
    request's own smaller cap); below that the call is refused. `.body` is the request to send."""
    from . import ai
    s = ai.settings()
    lim = limits(s)
    requested = int(body.get("max_tokens") or 0)
    want = min(requested, lim["max_output_tokens"])
    est = estimate_input(body)
    curve = _curve(body, est["tokens"])
    fixed, slope = curve["fixed"], curve["slope"]
    floor = min(want, MIN_OUTPUT_TOKENS)
    need = fixed + slope * floor
    rid = uuid.uuid4().hex
    refusal = None
    conn = _db()
    with store._transaction(conn):
        _sweep(conn)
        day = ai._today()
        spent, hold = _totals(conn, day)
        caps = [("day", float(s["budget_usd"]) - spent - hold), ("call", lim["call_usd"])]
        if turn is not None:
            caps.append(("turn", lim["turn_usd"] - float(turn)))
        limit, cap = min(caps, key=lambda c: c[1])
        if need > cap + EPS:
            refusal = _refusal(limit, cap, need, s, lim, spent, hold, turn)
        else:
            out = want if fixed + slope * want <= cap + EPS else max(floor, int((cap - fixed) / slope)) if slope > 0 else want
            worst = fixed + slope * out
            conn.execute(
                "INSERT INTO ai_reservation (id, ts, opened, day, feature, model, ref, worst, est_input, max_output, how, "
                "state, pid) VALUES (?,?,?,?,?,?,?,?,?,?,?,'open',?)",
                (rid, now_iso(), time.time(), day, feature, body.get("model"), ref, worst, est["tokens"], out, est["how"],
                 os.getpid()))
    if refusal:
        raise refusal
    sent = body if out == requested else {**body, "max_tokens": out}
    return Reservation(rid, feature, body.get("model") or "", ref, day, worst, sent, requested, curve, est)


# ------------------------------------------------------------------ what the user sees

def policy(s: dict | None = None) -> dict:
    """The cost policy and today's numbers, for GET /api/ai/status → ASK → Ajustes."""
    from . import ai
    s = s or ai.settings()
    lim = limits(s)
    day = ai._today()
    try:
        sweep()
        conn = _db()
        spent, hold = _totals(conn, day)
        est = conn.execute("SELECT count(*), coalesce(sum(cost), 0) FROM ai_reservation WHERE state='estimated' AND day=?",
                           (day,)).fetchone()
        over = conn.execute("SELECT count(*) FROM ai_reservation WHERE state='settled' AND day=? AND cost > worst + 1e-6",
                            (day,)).fetchone()[0]
        n_open = conn.execute("SELECT count(*) FROM ai_reservation WHERE state='open' AND day=?", (day,)).fetchone()[0]
    except sqlite3.OperationalError:  # a read-only state database (schema newer than this worker): no reservations
        spent, hold, est, over, n_open = ai.spent(day), 0.0, (0, 0.0), 0, 0
    out_only = _curve({**ai.base_body(s["model"], "low", 0), "max_tokens": 0}, 0)
    return {
        "day": day, "clock": "BRT (UTC−3)", "budget_usd": float(s["budget_usd"]),
        "spent_today": round(spent, 4), "reserved_now": round(hold, 4), "open_calls": int(n_open),
        "left_usd": round(float(s["budget_usd"]) - spent - hold, 4),
        "estimated_today": {"calls": int(est[0]), "usd": round(float(est[1] or 0), 4)},
        "over_reservation_today": int(over),
        "call_usd": lim["call_usd"], "turn_usd": lim["turn_usd"], "max_output_tokens": lim["max_output_tokens"],
        "min_output_tokens": MIN_OUTPUT_TOKENS, "stale_after_s": STALE_S,
        "prices_checked": ai.PRICES_CHECKED, "fallback_priced_as": dearest_fallback(),
        # What one call of the configured model reserves for its output alone, at the output cap (input comes on top).
        "output_reserve_usd": round(out_only["slope"] * lim["max_output_tokens"], 4),
        "ranges": {k: list(v) for k, v in LIMIT_RANGES.items()},
    }
