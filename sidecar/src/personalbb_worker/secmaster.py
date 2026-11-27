"""Security master / identifier map (IDS): ticker ↔ ISIN ↔ FIGI ↔ LEI ↔ CNPJ ↔ CVM code ↔ SEC CIK, each link with
its source and a confidence, plus the LEI parent / children tree (GLEIF Level 2).

Sources, by link (confidence in brackets):
  ticker → CNPJ, CVM code     CVM FCA "valor mobiliário" + cadastro, the `security` / `company` tables  [exact]
  ticker → ISIN               B3 instrument registry (InstrumentsEquities, the same call RELS makes)     [exact]
  ISIN / ticker+BZ → FIGI     OpenFIGI mapping (composite FIGI of the B3 listing, share-class FIGI)    [high]
  CNPJ → LEI                  GLEIF, entity.registeredAs equal to the CNPJ (formatted as filed)         [high]
  ISIN → LEI                  GLEIF ISIN↔LEI map (ANNA)                                                 [high]
  LEI → CNPJ                  GLEIF registeredAs of a Brazilian (BR) entity                             [high]
  ADR → CIK                   relsec.ADRS (hand-kept ADR list) + SEC company_tickers                    [medium]
  US ticker → CIK             SEC company_tickers                                                       [exact]
  name → LEI                  GLEIF legal-name search: only listed as candidates, never linked          [candidate]

Helper for other modules (documented contract; nothing here writes outside the kv cache):

    secmaster.resolve(q) -> dict     the full map for a ticker (PETR4, AAPL.US), ISIN, CNPJ, LEI, FIGI or CIK
    secmaster.ids_for(q) -> dict     {"ticker", "isin", "figi", "lei", "cnpj", "cnpj_root", "cd_cvm", "cik", "name"}
                                     (None where unknown); never raises for a well-formed id, errors are skipped
    secmaster.cnpj_of(q) -> (cnpj14 | None, name | None)   local data only (no network beyond CVM's cadastro)
    secmaster.tree(q) -> dict        LEI direct / ultimate parent (or the reporting exception) and children

Every provider answer is cached in kv for a week under secm:<provider>:<key> (keys name the ids looked up: personal
class in ai_exposure.KV, like other caches keyed by what the user opened). Routes: GET /api/ids/<q>, /api/ids/<q>/tree.
"""

import re

from . import config, kvcache, store
from .net import SourceError
from .sources import gleif, openfigi

TTL = 7 * 86400
EXACT, HIGH, MEDIUM, CANDIDATE = "exact", "high", "medium", "candidate"
B3_RE = re.compile(r"^[A-Z]{4}\d{1,2}[A-Z]?$")
ISIN_RE = re.compile(r"^[A-Z]{2}[A-Z0-9]{9}\d$")
FIGI_RE = re.compile(r"^BBG[A-Z0-9]{9}$")


# ------------------------------------------------------------------ identifier syntax

def valid_isin(s: str) -> bool:
    s = (s or "").upper()
    if not ISIN_RE.match(s):
        return False
    digits = "".join(str(int(c, 36)) for c in s[:-1])
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2 == 0:
            d *= 2
            d = d - 9 if d > 9 else d
        total += d
    return (10 - total % 10) % 10 == int(s[-1])


def valid_cnpj(s: str) -> bool:
    c = re.sub(r"\D", "", s or "")
    if len(c) != 14 or len(set(c)) == 1:
        return False
    def dv(base: str, weights: list[int]) -> int:
        r = sum(int(a) * b for a, b in zip(base, weights)) % 11
        return 0 if r < 2 else 11 - r
    w1 = [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
    return dv(c[:12], w1) == int(c[12]) and dv(c[:13], [6] + w1) == int(c[13])


def classify(q: str) -> tuple[str, str]:
    """(kind, normalised value): b3 | us | isin | cnpj | lei | figi | cik."""
    s = (q or "").strip().upper()
    s = re.sub(r"\s+US$", ".US", s)
    digits = re.sub(r"[.\-/]", "", s)
    if digits.isdigit() and len(digits) == 14:
        return "cnpj", digits
    if s.startswith("CIK") and s[3:].lstrip(":").isdigit():
        return "cik", str(int(s[3:].lstrip(":")))
    if FIGI_RE.match(s):
        return "figi", s
    if gleif.valid_lei(s):
        return "lei", s
    if valid_isin(s):
        return "isin", s
    if s.endswith(".US") and len(s) > 3:
        return "us", s[:-3]
    if B3_RE.match(s.removesuffix(".SA")):
        return "b3", s.removesuffix(".SA")
    raise ValueError("IDS: informe um ticker (PETR4, AAPL US), ISIN, CNPJ, LEI, FIGI ou CIK123 / "
                     "IDS: type a ticker (PETR4, AAPL US), ISIN, CNPJ, LEI, FIGI or CIK123")


# ------------------------------------------------------------------ cached provider calls

def _cached(key: str, fetch):
    return kvcache.cached(f"secm:{key}", TTL, fetch)[0]


def _figi(id_type: str, value: str, exch: str | None = None) -> list[dict]:
    return _cached(f"figi:{id_type}:{value}:{exch or ''}", lambda: openfigi.map_jobs([openfigi.job(id_type, value, exch)])[0])


def _lei_by_cnpj(cnpj: str) -> list[dict]:
    return _cached(f"gleif:ra:{cnpj}", lambda: gleif.by_registered_as(cnpj))


def _lei_by_isin(isin: str) -> list[dict]:
    return _cached(f"gleif:isin:{isin}", lambda: gleif.by_isin(isin))


def _lei(lei: str) -> dict | None:
    return _cached(f"gleif:lei:{lei}", lambda: gleif.by_lei(lei))


def _lei_by_name(name: str) -> list[dict]:
    return _cached(f"gleif:name:{name.upper()}", lambda: gleif.by_name(name, 5))


# ------------------------------------------------------------------ local tables (CVM, SEC)

def _local_b3(ticker: str) -> dict | None:
    sec = store.one("SELECT ticker, name, cnpj, cd_cvm, isin, source FROM security WHERE ticker=?", (ticker,))
    if not sec and config.MODE != "fixtures":
        try:
            from .sources import cvm
            cvm.load_tickers()
            sec = store.one("SELECT ticker, name, cnpj, cd_cvm, isin, source FROM security WHERE ticker=?", (ticker,))
        except Exception:  # noqa: BLE001 — the map still works from the other sources
            sec = None
    return sec


def _company_by_cnpj(cnpj14: str) -> dict | None:
    for row in store.rows("SELECT * FROM company WHERE cnpj IS NOT NULL"):
        if re.sub(r"\D", "", row.get("cnpj") or "") == cnpj14:
            return row
    return None


def _tickers_by_cnpj(cnpj14: str) -> list[str]:
    fmt = gleif.cnpj_fmt(cnpj14)
    return [r["ticker"] for r in store.rows("SELECT ticker FROM security WHERE cnpj IN (?, ?) ORDER BY ticker", (fmt, cnpj14))]


def _sec_by_ticker(sym: str) -> dict | None:
    try:
        from .sources import edgar
        return edgar.lookup(sym)
    except Exception:  # noqa: BLE001 — no SEC contact set, or offline
        return None


def _sec_by_cik(cik: int) -> dict | None:
    try:
        from .sources import edgar
        edgar._db()
        return store.one("SELECT * FROM us_security WHERE cik=? ORDER BY length(ticker) LIMIT 1", (cik,))
    except Exception:  # noqa: BLE001
        return None


def _b3_isin(ticker: str, errors: list) -> str | None:
    if config.MODE == "fixtures":
        return None
    try:
        from .relsec import _registry
        return (_registry(ticker, errors) or {}).get("ISIN")
    except Exception as e:  # noqa: BLE001
        errors.append(f"B3 cadastro: {e}")
        return None


def cnpj_of(q: str) -> tuple[str | None, str | None]:
    """(14-digit CNPJ, name) of a B3 ticker or a CNPJ, from CVM's tables only (no GLEIF / OpenFIGI call)."""
    kind, v = classify(q)
    if kind == "cnpj":
        co = _company_by_cnpj(v)
        return v, (co or {}).get("name")
    if kind == "b3":
        sec = _local_b3(v)
        if sec and sec.get("cnpj"):
            return re.sub(r"\D", "", sec["cnpj"]), sec.get("name")
    if kind == "lei":
        try:
            r = _lei(v)
        except SourceError:
            r = None
        if r and r.get("jurisdiction") == "BR" and valid_cnpj(r.get("registered_as") or ""):
            return re.sub(r"\D", "", r["registered_as"]), r.get("name")
    return None, None


# ------------------------------------------------------------------ the map

class _Map:
    def __init__(self, q: str, kind: str):
        self.out = {"query": q, "kind": kind, "name": None, "security": None, "ids": [], "listings": [],
                    "lei": None, "lei_candidates": [], "company": None, "errors": []}
        self._seen: set[tuple[str, str]] = set()

    def add(self, typ: str, value, source: str, confidence: str, frm: str | None = None, note: str | None = None):
        if value in (None, ""):
            return
        value = str(value)
        if (typ, value) in self._seen:
            return
        self._seen.add((typ, value))
        self.out["ids"].append({"type": typ, "value": value, "source": source, "confidence": confidence,
                                "from": frm, "note": note})

    def has(self, typ: str) -> str | None:
        return next((i["value"] for i in self.out["ids"] if i["type"] == typ), None)

    def err(self, what: str, e: Exception):
        self.out["errors"].append(f"{what}: {e}")


def _try(m: _Map, what: str, fn, default=None):
    try:
        return fn()
    except (SourceError, ValueError, OSError) as e:
        m.err(what, e)
        return default


def _add_figi(m: _Map, rows: list[dict], exch: str | None, frm: str):
    if not rows:
        return
    best = openfigi.pick(rows, exch)
    if best:
        m.add("FIGI", best.get("compositeFIGI") or best.get("figi"), "OpenFIGI", HIGH, frm, "FIGI composto / composite FIGI")
        m.add("FIGI_SHARE_CLASS", best.get("shareClassFIGI"), "OpenFIGI", HIGH, frm)
        m.out["name"] = m.out["name"] or best.get("name")
    seen = set()
    for r in rows:
        k = (r.get("ticker"), r.get("exchCode"))
        if k in seen:
            continue
        seen.add(k)
        m.out["listings"].append({"ticker": r.get("ticker"), "exch": r.get("exchCode"), "figi": r.get("figi"),
                                  "composite": r.get("compositeFIGI"), "type": r.get("securityType"), "name": r.get("name")})
    m.out["listings"] = m.out["listings"][:40]


def _add_lei(m: _Map, rec: dict | None, source: str, conf: str, frm: str):
    if not rec:
        return
    m.add("LEI", rec["lei"], source, conf, frm)
    m.out["lei"] = m.out["lei"] or rec
    if rec.get("jurisdiction") == "BR" and valid_cnpj(rec.get("registered_as") or ""):
        m.add("CNPJ", re.sub(r"\D", "", rec["registered_as"]), "GLEIF (registeredAs)", HIGH, "LEI")
    if rec.get("gem"):
        m.add("GEM", rec["gem"], "GLEIF (gem)", HIGH, "LEI", "id Global Energy Monitor (dono no Climate TRACE) / owner id in Climate TRACE")


def _br_company(m: _Map, cnpj14: str, frm: str):
    co = _company_by_cnpj(cnpj14)
    if co:
        m.add("CVM", co.get("cd_cvm"), "CVM cadastro", EXACT, frm)
        m.out["company"] = {k: co.get(k) for k in ("cd_cvm", "cnpj", "name", "trade_name", "sector", "situation", "category", "city", "uf", "control")}
        m.out["name"] = m.out["name"] or co.get("name")
    m.add("CNPJ_ROOT", cnpj14[:8], "CNPJ (8 primeiros dígitos) / CNPJ (first 8 digits)", EXACT, "CNPJ")
    if not m.has("LEI"):
        recs = _try(m, "GLEIF CNPJ", lambda: _lei_by_cnpj(cnpj14), [])
        _add_lei(m, (recs or [None])[0], "GLEIF (registeredAs = CNPJ)", HIGH, "CNPJ")


def _adr_cik(m: _Map, ticker: str):
    try:
        from .relsec import ADRS
    except Exception:  # noqa: BLE001
        return
    for adr, cls, _ratio in ADRS.get(ticker[:4], []):
        if cls not in (None, ticker):
            continue
        row = _sec_by_ticker(adr)
        if row:
            m.add("CIK", row.get("cik"), "SEC company_tickers (ADR " + adr + ")", MEDIUM, "ticker", f"ADR {adr}")
            m.add("ADR", adr, "relsec.ADRS + SEC", MEDIUM, "ticker")
            return


def _from_b3(m: _Map, t: str):
    m.out["security"] = t
    m.add("TICKER", t, "B3", EXACT, None)
    sec = _local_b3(t)
    if sec:
        m.out["name"] = sec.get("name")
        m.add("ISIN", sec.get("isin"), "CVM FCA", EXACT, "ticker")
    isin = m.has("ISIN") or _b3_isin(t, m.out["errors"])
    m.add("ISIN", isin, "B3 cadastro (InstrumentsEquities)", EXACT, "ticker")
    if isin:
        rows = _try(m, "OpenFIGI ISIN", lambda: _figi("ID_ISIN", isin), [])
    else:
        rows = _try(m, "OpenFIGI ticker", lambda: _figi("TICKER", t, "BZ"), [])
    _add_figi(m, rows or [], "BZ", "ISIN" if isin else "ticker")
    if isin and not m.has("LEI"):
        recs = _try(m, "GLEIF ISIN", lambda: _lei_by_isin(isin), [])
        _add_lei(m, (recs or [None])[0], "GLEIF (ISIN↔LEI)", HIGH, "ISIN")
    if sec and sec.get("cnpj"):
        c = re.sub(r"\D", "", sec["cnpj"])
        m.add("CNPJ", c, "CVM FCA", EXACT, "ticker")
        _br_company(m, c, "ticker")
    _adr_cik(m, t)


def _from_us(m: _Map, sym: str):
    m.out["security"] = f"{sym}.US"
    m.add("TICKER", f"{sym} US", "SEC / OpenFIGI", EXACT, None)
    row = _sec_by_ticker(sym)
    if row:
        m.out["name"] = row.get("name")
        m.add("CIK", row.get("cik"), "SEC company_tickers", EXACT, "ticker")
    elif not config.SEC_USER_AGENT:
        m.out["errors"].append("SEC: defina SEC_USER_AGENT em SOURCES para o CIK / set SEC_USER_AGENT in SOURCES for the CIK")
    rows = _try(m, "OpenFIGI ticker", lambda: _figi("TICKER", sym, "US"), [])
    _add_figi(m, rows or [], "US", "ticker")
    if m.out["name"] and not m.has("LEI"):
        _lei_candidates(m, m.out["name"])


def _lei_candidates(m: _Map, name: str):
    """GLEIF name search: an exact (normalised) legal-name match links with medium confidence; others are listed only."""
    recs = _try(m, "GLEIF nome", lambda: _lei_by_name(name), []) or []
    want = _norm(name)
    exact = [r for r in recs if _norm(r.get("name")) == want and r.get("status") == "ACTIVE"]
    if len(exact) == 1:
        _add_lei(m, exact[0], "GLEIF (nome jurídico idêntico / identical legal name)", MEDIUM, "name")
    else:
        m.out["lei_candidates"] = [{"lei": r["lei"], "name": r.get("name"), "jurisdiction": r.get("jurisdiction"),
                                    "status": r.get("status")} for r in recs[:5]]


def _norm(s: str | None) -> str:
    import unicodedata
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().upper()
    s = re.sub(r"[^A-Z0-9 ]", " ", s)
    s = re.sub(r"\b(INC|CORP|CORPORATION|CO|COMPANY|LTD|PLC|SA|S A|THE|HOLDINGS?)\b", " ", s)
    return " ".join(s.split())


def resolve(q: str) -> dict:
    kind, v = classify(q)
    m = _Map(q, kind)
    if kind == "b3":
        _from_b3(m, v)
    elif kind == "us":
        _from_us(m, v)
    elif kind == "isin":
        m.add("ISIN", v, "entrada / input", EXACT, None)
        rows = _try(m, "OpenFIGI ISIN", lambda: _figi("ID_ISIN", v), []) or []
        _add_figi(m, rows, "BZ" if v.startswith("BR") else "US" if v.startswith("US") else None, "ISIN")
        recs = _try(m, "GLEIF ISIN", lambda: _lei_by_isin(v), []) or []
        _add_lei(m, (recs or [None])[0], "GLEIF (ISIN↔LEI)", HIGH, "ISIN")
        best = openfigi.pick(rows, "BZ" if v.startswith("BR") else "US")
        if best and best.get("ticker"):
            if best.get("exchCode") == "BZ" and B3_RE.match(best["ticker"]):
                _from_b3(m, best["ticker"])
            elif best.get("exchCode") == "US":
                _from_us(m, best["ticker"])
    elif kind == "cnpj":
        m.add("CNPJ", v, "entrada / input", EXACT, None)
        _br_company(m, v, "CNPJ")
        for t in _tickers_by_cnpj(v)[:6]:
            m.add("TICKER", t, "CVM FCA", EXACT, "CNPJ")
        m.out["security"] = m.has("TICKER")
        m.out["name"] = m.out["name"] or (m.out["lei"] or {}).get("name")
    elif kind == "lei":
        rec = _try(m, "GLEIF LEI", lambda: _lei(v))
        if rec is None and not m.out["errors"]:
            raise LookupError(f"IDS: LEI {v} não encontrado no GLEIF / LEI {v} not found at GLEIF")
        _add_lei(m, rec, "GLEIF", EXACT, None)
        m.out["name"] = (rec or {}).get("name")
        for isin in (_try(m, "GLEIF ISINs", lambda: _cached(f"gleif:isins:{v}", lambda: gleif.isins(v, 20)), []) or [])[:20]:
            m.add("ISIN", isin, "GLEIF (ISIN↔LEI)", HIGH, "LEI")
        c = m.has("CNPJ")
        if c:
            _br_company(m, c, "LEI")
            for t in _tickers_by_cnpj(c)[:6]:
                m.add("TICKER", t, "CVM FCA", EXACT, "CNPJ")
            m.out["security"] = m.has("TICKER")
    elif kind == "figi":
        m.add("FIGI", v, "entrada / input", EXACT, None)
        rows = _try(m, "OpenFIGI FIGI", lambda: _figi("ID_BB_GLOBAL", v), []) or []
        _add_figi(m, rows, None, "FIGI")
        best = rows[0] if rows else None
        if best and best.get("exchCode") == "BZ" and B3_RE.match(best.get("ticker") or ""):
            _from_b3(m, best["ticker"])
        elif best and best.get("exchCode") == "US":
            _from_us(m, best["ticker"])
    elif kind == "cik":
        m.add("CIK", v, "entrada / input", EXACT, None)
        row = _sec_by_cik(int(v))
        if row:
            _from_us(m, row["ticker"])
    if all(i["from"] is None for i in m.out["ids"]) and not m.out["errors"] and kind in ("b3", "us", "figi", "cik"):
        raise LookupError(f"IDS: nada encontrado para {q} / nothing found for {q}")
    out = m.out
    out["source"] = "CVM · B3 · OpenFIGI · GLEIF · SEC"
    out["confidence_legend"] = {EXACT: "mesmo registro na fonte oficial / same record at the official source",
                                HIGH: "mapa oficial de identificadores / official identifier map",
                                MEDIUM: "ligação indireta (lista de ADRs, nome idêntico) / indirect link (ADR list, identical name)",
                                CANDIDATE: "só sugestão, não ligado / suggestion only, not linked"}
    return out


def ids_for(q: str) -> dict:
    """The first value of each identifier type, for other modules (None where unknown)."""
    try:
        m = resolve(q)
    except (ValueError, LookupError):
        return {}
    first = {}
    for i in m["ids"]:
        first.setdefault(i["type"], i["value"])
    cnpj = first.get("CNPJ")
    return {"ticker": first.get("TICKER"), "isin": first.get("ISIN"), "figi": first.get("FIGI"), "lei": first.get("LEI"),
            "cnpj": cnpj, "cnpj_root": cnpj[:8] if cnpj else None, "cd_cvm": first.get("CVM"), "cik": first.get("CIK"),
            "gem": first.get("GEM"), "name": m.get("name")}


# ------------------------------------------------------------------ LEI tree

def _lei_of(q: str) -> str:
    kind, v = classify(q)
    if kind == "lei":
        return v
    lei = ids_for(q).get("lei")
    if not lei:
        raise LookupError(f"IDS: {q} não tem LEI conhecido (GLEIF) / {q} has no known LEI (GLEIF)")
    return lei


def tree(q: str) -> dict:
    lei = _lei_of(q)

    def fetch():
        me = gleif.by_lei(lei)
        if not me:
            raise LookupError(f"IDS: LEI {lei} não encontrado / not found")
        direct = gleif.parent(lei)
        ultimate = gleif.parent(lei, ultimate=True)
        kids, total = gleif.children(lei, limit=200)
        ult_kids, ult_total = gleif.children(lei, ultimate=True, limit=0) if total else ([], 0)
        return {"lei": lei, "entity": me, "direct_parent": direct["parent"], "direct_exception": direct["exception"],
                "ultimate_parent": ultimate["parent"], "ultimate_exception": ultimate["exception"],
                "children": kids, "children_total": total, "ultimate_children_total": ult_total}
    out = dict(_cached(f"gleif:tree:{lei}", fetch))
    for k in out.get("children") or []:
        if k.get("jurisdiction") == "BR" and valid_cnpj(k.get("registered_as") or ""):
            c = re.sub(r"\D", "", k["registered_as"])
            k["cnpj"] = c
            k["tickers"] = _tickers_by_cnpj(c)[:3]
    out["source"] = "GLEIF Level 2 (consolidação contábil / accounting consolidation)"
    return out


# ------------------------------------------------------------------ routes

def h_ids(q, ident):
    return resolve(ident)


def h_tree(q, ident):
    return tree(ident)


ROUTES_GET = [
    (r"^/api/ids/([A-Za-z0-9.\-:]+)/tree$", h_tree),
    (r"^/api/ids/([A-Za-z0-9.\-:]+)$", h_ids),
]
