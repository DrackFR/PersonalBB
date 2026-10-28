"""User-recorded estimates (stand-in for consensus) and point-in-time surprise.

Free consensus data does not exist, so the user records their own (or a named
broker's) estimates. Append-only like the ledger: a revision is a new row with
supersedes_id; removal is a tombstone row (deleted=1, supersedes_id=<id>).

Surprise compares a reported actual (CVM DFP/ITR, first version as filed) with
the latest estimate whose as_of is strictly BEFORE the actual's available_at
(DT_RECEB). Estimates dated on/after publication are never used.
"""

import math
import re
import threading
from datetime import date

from . import config, fixtures, store
from .net import now_iso

SCHEMA = """
CREATE TABLE IF NOT EXISTS estimate (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ticker TEXT NOT NULL,
  metric TEXT NOT NULL,          -- receita | ebitda | ebit | lucro_liq | lpa | dps | capex | div_liq (lowercase)
  period TEXT NOT NULL,          -- '2026' (annual) or '2026Q3' (quarter)
  value REAL NOT NULL,           -- R$ (not thousands) except lpa/dps per share
  currency TEXT NOT NULL DEFAULT 'BRL',
  source TEXT NOT NULL DEFAULT 'manual',   -- 'manual' or a named broker/analyst label
  note TEXT,
  as_of TEXT NOT NULL,           -- date the estimate was made (ISO)
  created_at TEXT NOT NULL,
  supersedes_id INTEGER,         -- revision chain; rows are never updated in place
  deleted INTEGER NOT NULL DEFAULT 0  -- only set via an appended tombstone row, see below
);
CREATE INDEX IF NOT EXISTS ix_estimate_key ON estimate(ticker, metric, period);
CREATE INDEX IF NOT EXISTS ix_estimate_sup ON estimate(supersedes_id);
"""

# metric -> (pt, en, how the actual is obtained, or None when not computable from CVM data)
METRICS = {
    "receita": ("Receita líquida", "Net revenue", "DRE 3.01"),
    "ebitda": ("EBITDA", "EBITDA", None),
    "ebit": ("EBIT", "EBIT", "DRE 3.05"),
    "lucro_liq": ("Lucro líquido", "Net income", "DRE 3.11"),
    "lpa": ("LPA (R$/ação)", "EPS (R$/share)", "DRE 3.99.01.xx (básico, ON/PN)"),
    "dps": ("DPA (R$/ação)", "DPS (R$/share)", None),
    "capex": ("Capex", "Capex", None),
    "div_liq": ("Dívida líquida", "Net debt", "BPP 2.01.04+2.02.01 − BPA 1.01.01+1.01.02"),
}
PER_SHARE = {"lpa", "dps"}
UNAVAILABLE = {
    "ebitda": "D&A só existe em linhas livres da DFC (6.01.01.xx); não calculado de forma confiável",
    "dps": "proventos por ação não constam das demonstrações CVM",
    "capex": "linhas de investimento da DFC são de rótulo livre; não calculado de forma confiável",
}
# Flow metrics from the DRE (Q4 may be derived as DFP annual − ITR 9M year-to-date).
_DRE = {"receita": "3.01", "ebit": "3.05", "lucro_liq": "3.11"}
_DEBT = ("2.01.04", "2.02.01")
_CASH = ("1.01.01", "1.01.02")
_QEND = {1: ("01-01", "03-31"), 2: ("04-01", "06-30"), 3: ("07-01", "09-30"), 4: ("10-01", "12-31")}
_PERIOD = re.compile(r"^(\d{4})(?:Q([1-4]))?$")
_TICKER = re.compile(r"^[A-Z0-9.]{1,12}$")

_local = threading.local()


def _db():
    conn = store.db()
    if getattr(_local, "ready", None) is not conn:  # lazily create once per thread connection
        conn.executescript(SCHEMA)  # comments contain ';', so no naive split
        _local.ready = conn
    return conn


# --------------------------------------------------------------------- validation

def _ticker(v) -> str:
    t = (v or "").strip().upper()
    if not t or not _TICKER.match(t):
        raise ValueError("ticker obrigatório (letras/números, até 12)")
    return t


def _metric(v) -> str:
    m = (v or "").strip().lower()
    if m not in METRICS:
        raise ValueError(f"metric must be one of {tuple(METRICS)}")
    return m


def _period(v) -> str:
    p = (v or "").strip().upper()
    m = _PERIOD.match(p)
    if not m or not 1990 <= int(m.group(1)) <= 2100:
        raise ValueError("period must be YYYY (annual) or YYYYQn (quarter, n=1..4)")
    return p


def _value(v) -> float:
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise ValueError("value must be a number") from None
    if not math.isfinite(x):
        raise ValueError("value must be finite")
    return x


def _as_of(v) -> str:
    if not v:
        return date.today().isoformat()
    try:
        d = date.fromisoformat(str(v)[:10])
    except ValueError:
        raise ValueError("as_of must be an ISO date (YYYY-MM-DD)") from None
    if d > date.today():
        raise ValueError("as_of cannot be in the future")
    return d.isoformat()


# --------------------------------------------------------------------- writes

def _insert(r: dict) -> int:
    conn = _db()
    cur = conn.execute(
        "INSERT INTO estimate(ticker, metric, period, value, currency, source, note, as_of, created_at, supersedes_id, deleted)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (r["ticker"], r["metric"], r["period"], r["value"], r["currency"], r["source"], r.get("note") or None,
         r["as_of"], now_iso(), r.get("supersedes_id"), r.get("deleted", 0)))
    conn.commit()
    return cur.lastrowid


def add(e: dict) -> dict:
    r = {"ticker": _ticker(e.get("ticker")), "metric": _metric(e.get("metric")), "period": _period(e.get("period")),
         "value": _value(e.get("value")), "currency": (e.get("currency") or "BRL").strip().upper(),
         "source": (e.get("source") or "").strip() or "manual", "note": (e.get("note") or "").strip(),
         "as_of": _as_of(e.get("as_of"))}
    return {"id": _insert(r)}


def _head(est_id: int) -> dict:
    """The row to act on must exist, be live and not already superseded (chains are linear)."""
    row = _db().execute("SELECT * FROM estimate WHERE id=?", (est_id,)).fetchone()
    if not row or row["deleted"]:
        raise ValueError("no such estimate")
    nxt = _db().execute("SELECT id FROM estimate WHERE supersedes_id=?", (est_id,)).fetchone()
    if nxt:
        raise ValueError(f"estimate #{est_id} already superseded by #{nxt['id']}")
    return dict(row)


def revise(est_id: int, value, as_of=None, note: str = "") -> dict:
    prev = _head(int(est_id))
    a = _as_of(as_of)
    if a < prev["as_of"]:
        raise ValueError(f"as_of must be on/after the revised estimate ({prev['as_of']})")
    return {"id": _insert({**prev, "value": _value(value), "as_of": a, "note": (note or "").strip(),
                           "supersedes_id": prev["id"], "deleted": 0})}


def remove(est_id: int, note: str = "") -> dict:
    prev = _head(int(est_id))
    return {"id": _insert({**prev, "as_of": date.today().isoformat(),
                           "note": (note or "").strip() or f"removida #{prev['id']}",
                           "supersedes_id": prev["id"], "deleted": 1})}


# --------------------------------------------------------------------- reads

def _rows(ticker: str) -> list[dict]:
    return [dict(r) for r in _db().execute("SELECT * FROM estimate WHERE ticker=? ORDER BY id", (ticker,)).fetchall()]


def _chains(rows: list[dict]) -> tuple[dict, set]:
    """root id per row, and the set of roots whose chain ends in a tombstone."""
    by_id = {r["id"]: r for r in rows}
    root = {}
    for r in rows:  # ordered by id, so a predecessor is always resolved first
        sup = r["supersedes_id"]
        root[r["id"]] = root.get(sup, sup) if sup in by_id else r["id"]
    removed = {root[r["id"]] for r in rows if r["deleted"]}
    return root, removed


def current(ticker: str) -> list[dict]:
    """Latest live estimate per (metric, period, source)."""
    rows = _rows(_ticker(ticker))
    root, removed = _chains(rows)
    superseded = {r["supersedes_id"] for r in rows if r["supersedes_id"]}
    by_id = {r["id"]: r for r in rows}
    best: dict[tuple, dict] = {}
    for r in rows:
        if r["deleted"] or r["id"] in superseded or root[r["id"]] in removed:
            continue
        k = (r["metric"], r["period"], r["source"])
        if k not in best or (r["as_of"], r["id"]) > (best[k]["as_of"], best[k]["id"]):
            best[k] = r
    out = []
    for r in best.values():
        prev = by_id.get(r["supersedes_id"])
        out.append({**r, "prev_value": prev["value"] if prev else None,
                    "revisions": sum(1 for x in rows if root[x["id"]] == root[r["id"]] and not x["deleted"]) - 1})
    return sorted(out, key=lambda r: (_period_key(r["period"]), list(METRICS).index(r["metric"]), r["source"]))


def history(ticker: str, metric: str | None = None, period: str | None = None, source: str | None = None) -> list[dict]:
    """Full revision trail (tombstones included), oldest first."""
    rows = _rows(_ticker(ticker))
    root, _ = _chains(rows)
    m = _metric(metric) if metric else None
    p = _period(period) if period else None
    return [{**r, "chain": root[r["id"]]} for r in rows
            if (not m or r["metric"] == m) and (not p or r["period"] == p) and (not source or r["source"] == source)]


def _period_key(p: str) -> tuple:
    m = _PERIOD.match(p)
    return (int(m.group(1)), int(m.group(2) or 5)) if m else (0, 0)


# --------------------------------------------------------------------- actuals

def _fixture_facts() -> list[dict]:
    """DEMO3: turn the fixture statements (ÚLTIMO column only) into fact rows."""
    out = []
    for stmt in ("DRE", "BPA", "BPP"):
        s = fixtures.statement(stmt)
        cur = s["columns"][0]
        ordem, ini, fim = cur.split("|")
        for r in s["rows"]:
            out.append({"doc": "DFP", "statement": stmt, "dt_refer": s["dt_refer"], "versao": s["versao"], "ordem": ordem,
                        "dt_ini": ini or None, "dt_fim": fim, "cd_conta": r["code"], "ds_conta": r["label"],
                        "value": r["values"].get(cur), "escala": s["escala"], "available_at": s["available_at"]})
    return out


def _cd_cvm(ticker: str) -> str | None:
    sec = store.one("SELECT cd_cvm FROM security WHERE ticker=?", (ticker,))
    return sec["cd_cvm"] if sec and sec.get("cd_cvm") else None


def _db_facts(cd_cvm: str) -> list[dict]:
    codes = list(_DRE.values()) + list(_DEBT) + list(_CASH)
    return store.rows(
        f"""SELECT doc, statement, dt_refer, versao, ordem, dt_ini, dt_fim, cd_conta, ds_conta, value, escala, available_at
            FROM fundamental_fact WHERE cd_cvm=? AND statement IN ('DRE','BPA','BPP')
            AND (cd_conta IN ({','.join('?' * len(codes))}) OR cd_conta LIKE '3.99%')""",
        (cd_cvm, *codes))


def _scaled(f: dict) -> float | None:
    if f["value"] is None or (isinstance(f["value"], float) and math.isnan(f["value"])):
        return None
    return f["value"] * (1000.0 if (f["escala"] or "").upper() == "MIL" else 1.0)


class _Filing:
    """One (doc, dt_refer, versao) filing's facts, with lookups by account and column."""

    def __init__(self, facts: list[dict]):
        self.facts = facts
        self.available_at = next((f["available_at"] for f in facts if f["available_at"]), None)

    def flow(self, code: str, ini: str, fim: str) -> float | None:
        for f in self.facts:
            if f["cd_conta"] == code and f["ordem"] == "ÚLTIMO" and f["dt_ini"] == ini and f["dt_fim"] == fim:
                return _scaled(f)
        return None

    def stock(self, code: str, fim: str) -> float | None:
        for f in self.facts:
            if f["cd_conta"] == code and f["ordem"] == "ÚLTIMO" and f["dt_fim"] == fim:
                return _scaled(f)
        return None

    def lpa(self, ticker: str, ini: str, fim: str) -> float | None:
        """Basic EPS for the ticker's share class. Per share: ESCALA_MOEDA is NOT applied."""
        cand = [f for f in self.facts if f["cd_conta"].startswith("3.99") and f["ordem"] == "ÚLTIMO"
                and f["dt_ini"] == ini and f["dt_fim"] == fim and f["value"] not in (None, 0)]
        m = re.search(r"(\d{1,2})F?$", ticker or "")
        cls = m.group(1) if m else ""
        want = r"\bON\b" if cls == "3" else r"\bPN[A-Z]?\b" if cls in ("4", "5", "6", "7", "8") else None
        basic = [f for f in cand if f["cd_conta"].startswith("3.99.01.")]
        for f in basic:
            if want and re.search(want, (f["ds_conta"] or "").upper()):
                return f["value"]
        for code in ("3.99.01.01", "3.99.01", "3.99"):
            f = next((f for f in cand if f["cd_conta"] == code), None)
            if f:
                return f["value"]
        return basic[0]["value"] if basic else None


def _filings(facts: list[dict]) -> dict[tuple, list[_Filing]]:
    """(doc, dt_refer) -> filings ordered by version (first = as originally filed)."""
    grouped: dict[tuple, dict[int, list]] = {}
    for f in facts:
        grouped.setdefault((f["doc"], f["dt_refer"]), {}).setdefault(f["versao"], []).append(f)
    return {k: [_Filing(v[n]) for n in sorted(v)] for k, v in grouped.items()}


def _metric_value(fl: _Filing, metric: str, ticker: str, ini: str, fim: str) -> float | None:
    if metric in _DRE:
        return fl.flow(_DRE[metric], ini, fim)
    if metric == "lpa":
        return fl.lpa(ticker, ini, fim)
    if metric == "div_liq":
        debt = [fl.stock(c, fim) for c in _DEBT]
        cash = [fl.stock(c, fim) for c in _CASH]
        if all(x is None for x in debt) or all(x is None for x in cash):
            return None
        return sum(x or 0 for x in debt) - sum(x or 0 for x in cash)
    return None


def _actual(filings: dict, ticker: str, metric: str, period: str) -> dict | None:
    """First-filed actual for (metric, period) with its availability; None if not reported/derivable.

    Annual YYYY = DFP with dt_refer YYYY-12-31. Quarter = ITR 3-month column; Q4 (no ITR) is
    DFP annual − ITR 9M year-to-date for flows, DFP balance for div_liq; LPA Q4 is not derived.
    Assumes a December fiscal year end.
    """
    if metric in UNAVAILABLE:
        return None
    y, q = int(period[:4]), int(period[5]) if "Q" in period else None
    year_ini, year_end = f"{y}-01-01", f"{y}-12-31"

    def first(doc, dt_refer, ini, fim):
        """Earliest version carrying the value (as originally filed) + a later restated value, if any."""
        versions = filings.get((doc, dt_refer), [])
        for fl in versions:
            v = _metric_value(fl, metric, ticker, ini, fim)
            if v is not None:
                lv = _metric_value(versions[-1], metric, ticker, ini, fim) if versions[-1] is not fl else None
                return {"value": v, "available_at": fl.available_at, "doc": doc, "dt_refer": dt_refer,
                        "derived": False, "restated_value": lv if lv is not None and lv != v else None}
        return None

    if q is None or (q == 4 and metric == "div_liq"):
        return first("DFP", year_end, year_ini, year_end)
    if q < 4 and metric not in _DRE:  # balance (div_liq) or per-share: only the direct ITR column
        qi, qf = (f"{y}-{s}" for s in _QEND[q])
        return first("ITR", qf, qi, qf)
    if metric not in _DRE:
        return None

    # ITRs carry both the 3-month and year-to-date columns; prefer the direct one and
    # rebuild from neighbours only when a filing omits it (Q4 always: there is no Q4 ITR).
    def m3(k):
        ki, kf = (f"{y}-{s}" for s in _QEND[k])
        return first("ITR", kf, ki, kf)

    def ytd(k):
        if k == 1:
            return m3(1)
        kf = f"{y}-{_QEND[k][1]}"
        direct = first("ITR", kf, year_ini, kf)
        if direct:
            return direct
        parts = (m3(k), ytd(k - 1))
        return _combine(parts, parts[0]["value"] + parts[1]["value"]) if all(parts) else None

    if q < 4:
        direct = m3(q)
        if direct or q == 1:  # Q1: 3-month == year-to-date, nothing to rebuild from
            return direct
        parts = (ytd(q), ytd(q - 1))
        return _combine(parts, parts[0]["value"] - parts[1]["value"]) if all(parts) else None
    parts = (first("DFP", year_end, year_ini, year_end), ytd(3))
    return _combine(parts, parts[0]["value"] - parts[1]["value"]) if all(parts) else None


def _combine(parts: tuple, value: float) -> dict:
    """Derived actual: carries the first part's filing and is available once ALL parts are."""
    avail = [p["available_at"] for p in parts]
    return {**parts[0], "value": value, "derived": True, "restated_value": None,
            "available_at": max(avail) if all(avail) else None}


def _facts_for(ticker: str) -> tuple[list[dict], str | None]:
    if ticker == fixtures.TICKER:
        return _fixture_facts(), fixtures.SOURCE
    cd = _cd_cvm(ticker)
    return (_db_facts(cd), "CVM") if cd else ([], None)


def surprise(ticker: str) -> list[dict]:
    """Point-in-time surprise per (metric, period, source) where an actual has been reported.

    The estimate used is the latest live (not removed) one with as_of < available_at's date.
    """
    ticker = _ticker(ticker)
    rows = _rows(ticker)
    root, removed = _chains(rows)
    facts, _ = _facts_for(ticker)
    filings = _filings(facts)
    keys = sorted({(r["metric"], r["period"], r["source"]) for r in rows},
                  key=lambda k: (_period_key(k[1]), list(METRICS).index(k[0]), k[2]))
    out = []
    cache: dict[tuple, dict | None] = {}
    for metric, period, source in keys:
        if (metric, period) not in cache:
            cache[(metric, period)] = _actual(filings, ticker, metric, period)
        act = cache[(metric, period)]
        if not act:
            continue
        cutoff = (act["available_at"] or "")[:10]
        cand = [r for r in rows if (r["metric"], r["period"], r["source"]) == (metric, period, source)
                and not r["deleted"] and root[r["id"]] not in removed and cutoff and r["as_of"] < cutoff]
        est = max(cand, key=lambda r: (r["as_of"], r["id"])) if cand else None
        row = {"metric": metric, "period": period, "source": source, "actual": act["value"],
               "available_at": act["available_at"], "doc": act["doc"], "dt_refer": act["dt_refer"],
               "derived": act["derived"], "restated_value": act["restated_value"],
               "estimate": None, "estimate_id": None, "estimate_as_of": None, "backfilled": None,
               "surprise_abs": None, "surprise_pct": None,
               "reason": None if est else ("sem data de divulgação (DT_RECEB)" if not cutoff
                                           else "nenhuma estimativa anterior à divulgação")}
        if est:
            diff = act["value"] - est["value"]
            row.update(estimate=est["value"], estimate_id=est["id"], estimate_as_of=est["as_of"],
                       # recorded in the app only after publication: as_of is self-declared (look-ahead risk)
                       backfilled=est["created_at"][:10] >= cutoff,
                       surprise_abs=diff, surprise_pct=diff / abs(est["value"]) if est["value"] else None)
        out.append(row)
    return out


# --------------------------------------------------------------------- routes

def _ensure_facts(ticker: str) -> list[str]:
    """Live mode: make sure the CVM DFP/ITR years referenced by estimates are parsed into SQLite."""
    if config.MODE == "fixtures" or ticker == fixtures.TICKER:
        return []
    cd = _cd_cvm(ticker)
    if not cd:
        return [f"{ticker} sem código CVM no cadastro; realizados indisponíveis"]
    from .sources import cvm  # lazy: network-backed source
    need = set()
    for r in _rows(ticker):
        y = int(r["period"][:4])
        if y > date.today().year:
            continue
        need.add(("DFP", y))
        if "Q" in r["period"]:
            need.add(("ITR", y))
    errors = []
    for doc, y in sorted(need):
        try:
            cvm.load_facts(cd, doc, y)
        except Exception as e:  # not yet published / offline: surprise just omits that period
            errors.append(f"CVM {doc} {y}: {e}")
    return errors


def h_estimates(q, ticker):
    t = _ticker(ticker)
    errors = _ensure_facts(t)
    src = fixtures.SOURCE if t == fixtures.TICKER else ("CVM" if _cd_cvm(t) else None)
    return {"ticker": t, "current": current(t), "surprise": surprise(t), "actuals_source": src,
            "fixture": t == fixtures.TICKER, "errors": errors,
            "metrics": [{"key": k, "label": [pt, en], "actual": how, "unavailable": UNAVAILABLE.get(k),
                         "per_share": k in PER_SHARE} for k, (pt, en, how) in METRICS.items()],
            "note": "Estimativas próprias do usuário (ou de casa nomeada), não consenso de mercado."}


def h_history(q, ticker):
    return {"ticker": _ticker(ticker),
            "items": history(ticker, q.get("metric"), q.get("period"), q.get("source"))}


def h_add(body):
    return add(body)


def h_revise(body, est_id):
    if "value" not in body:
        raise ValueError("value required")
    return revise(int(est_id), body["value"], body.get("as_of"), body.get("note") or "")


def h_remove(body, est_id):
    return remove(int(est_id), body.get("note") or "")


ROUTES_GET = [
    (r"^/api/estimates/([A-Za-z0-9.]+)$", h_estimates),
    (r"^/api/estimates/([A-Za-z0-9.]+)/history$", h_history),
]

ROUTES_POST = [
    (r"^/api/estimates$", h_add),
    (r"^/api/estimates/(\d+)/revise$", h_revise),
    (r"^/api/estimates/(\d+)/remove$", h_remove),
]
