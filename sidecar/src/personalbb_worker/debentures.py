"""DEB: debentures (and CRI/CRA trade data) — search by issuer/ticker/code, terms and prices.

Free sources (checked live on 2026-10-28):
  * debentures.com.br (SND, ANBIMA/B3) "Características" export —
    exploreosnd/consultaadados/emissoesdedebentures/caracteristicas_e.asp?tip_deb=publicas&op_exc=Nada
    one tab-separated file (~6 MB, latin-1) with every debenture ever registered in the SND:
    code, issuer, CNPJ, series/issue, ISIN, situation, issue/maturity dates, quantities issued /
    outstanding, issue and current nominal value (VNE/VNA), indexer, % of DI, spread/coupon,
    amortisation, guarantee, lead manager, incentivised (Lei 12.431). Cached 24 h.
  * ANBIMA "Mercado secundário de debêntures — taxas médias": anbima.com.br/informacoes/
    merc-sec-debentures/arqs/dbYYMMDD.txt ('@'-separated) — indicative bid/ask/mid rate,
    PU, % of par, duration, NTN-B reference for ~1,300 liquid debentures. Only the LAST 5
    BUSINESS DAYS are online (older dates -> HTTP 404); every file read here is stored in
    sqlite (anbima_deb), so a local history accumulates while DEB is used.
  * B3 BDI "Renda fixa — negociação consolidada" (sources/b3_bdi.py, ConsolidatedRecords):
    registered secondary trades per code (debentures, CRI, CRA, ...): quantity, min/avg/max,
    closing and reference price, volume — about 18 months back.
Not free: credit ratings (agencies / ANBIMA Data screen), CRI/CRA characteristics in a
structured file (ANBIMA Data only; CVM publishes them per securitisation company), and
ANBIMA history beyond 5 days. CRI/CRA codes still get B3 trade data in the detail view.

Routes are exposed via ROUTES_GET for app.py to mount.
"""

import re
import threading
import time
from datetime import date, timedelta

from . import brapifirst
from .sources import brapi_debentures
from . import config, store
from .calendar_br import is_business_day
from .net import SourceError, cached_file, now_iso

SND = "debentures.com.br"
SND_URL = ("https://www.debentures.com.br/exploreosnd/consultaadados/emissoesdedebentures/"
           "caracteristicas_e.asp?tip_deb=publicas&op_exc=Nada")
SND_TTL = 24 * 3600
ANBIMA = "ANBIMA"
ANBIMA_URL = "https://www.anbima.com.br/informacoes/merc-sec-debentures/arqs/db{d}.txt"
B3_TABLE = "ConsolidatedRecords"
MAX_RESULTS = 300

SCHEMA = """
CREATE TABLE IF NOT EXISTS anbima_deb (
  code TEXT NOT NULL, date TEXT NOT NULL, name TEXT, maturity TEXT, index_label TEXT,
  bid REAL, ask REAL, rate REAL, std REAL, rate_min REAL, rate_max REAL, pu REAL, pct_par REAL,
  duration REAL, pct_reune REAL, ntnb_ref TEXT, source TEXT NOT NULL, ingested_at TEXT NOT NULL,
  PRIMARY KEY (code, date)
);
"""
_local = threading.local()
_cache: dict = {"fetched_at": None, "rows": None}


def _db():
    conn = store.db()
    if getattr(_local, "ready", None) is not conn:
        conn.executescript(SCHEMA)
        _local.ready = conn
    return conn


# ------------------------------------------------------------------ parsing helpers (pure)

def br_num(s) -> float | None:
    """'1447,42505' / '106.25' / '000001522030' / '--' -> float or None (no thousands separators in these files)."""
    s = (s or "").strip()
    if not s or s in ("-", "--", "N/D", "ND"):
        return None
    s = s.replace("%", "").strip()
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def br_date(s) -> str | None:
    m = re.match(r"^\s*(\d{2})/(\d{2})/(\d{4})", s or "")
    return f"{m.group(3)}-{m.group(2)}-{m.group(1)}" if m else None


def indexer_label(index: str | None, pct: float | None, rate: float | None) -> str:
    idx = (index or "").strip().upper()
    r = f"{rate:g}%".replace(".", ",") if rate else None
    if idx == "DI":
        if pct and abs(pct - 100) > 1e-9:
            return f"{pct:g}% DI".replace(".", ",") + (f" + {r}" if r else "")
        return f"DI + {r}" if r else "100% DI"
    if idx in ("PRÉ", "PRE", "PREFIXADO", "SEM-ÍNDICE", "SEM-INDICE"):
        return f"{r} a.a. (pré)" if r else ("pré" if idx.startswith("PR") else "sem índice")
    if not idx:
        return r or "—"
    return f"{idx} + {r}" if r else idx


def parse_snd(text: str) -> list[dict]:
    """SND characteristics export -> records (one per code; a reused code keeps the active / latest issue)."""
    lines = text.splitlines()
    hi = next((i for i, l in enumerate(lines) if l.startswith("Codigo do Ativo")), None)
    if hi is None:
        raise ValueError("arquivo do SND sem cabeçalho 'Codigo do Ativo' / SND file without a 'Codigo do Ativo' header")
    head = [h.strip() for h in lines[hi].split("\t")]
    col = {h: i for i, h in enumerate(head)}

    def g(r, name):
        i = col.get(name)
        return r[i].strip() if i is not None and i < len(r) else ""

    out: dict[str, dict] = {}
    for line in lines[hi + 1:]:
        r = line.split("\t")
        code = g(r, "Codigo do Ativo").upper()
        if not code:
            continue
        vne, vna = br_num(g(r, "Valor Nominal na Emissao")), br_num(g(r, "Valor Nominal Atual"))
        q_iss, q_mkt = br_num(g(r, "Quantidade Emitida")), br_num(g(r, "Quantidade em Mercado"))
        pct, rate = br_num(g(r, "Percentual Multiplicador/Rentabilidade")), br_num(g(r, "Juros Criterio Novo - Taxa"))
        index = g(r, "indice") or None
        every, unit = g(r, "Juros Criterio Novo - Cada"), g(r, "Juros Criterio Novo - Unidade")
        rec = {
            "code": code, "issuer": g(r, "Empresa") or None, "cnpj": re.sub(r"\D", "", g(r, "CNPJ")) or None,
            "series": g(r, "Serie") or None, "issue_no": g(r, "Emissao") or None, "isin": g(r, "ISIN") or None,
            "situation": g(r, "Situacao") or None, "issue_date": br_date(g(r, "Data de Emissao")),
            "maturity": br_date(g(r, "Data de Vencimento")), "exit_reason": g(r, "Motivo de Saida") or None,
            "exit_date": br_date(g(r, "Data de Saida / Novo Vencimento")),
            "next_reset": br_date(g(r, "Data da Proxima Repactuacao")),
            "qty_issued": q_iss, "qty_market": q_mkt, "vne": vne, "vna": vna, "vna_date": br_date(g(r, "Data Ult. VNA")),
            "issue_size": q_iss * vne if q_iss and vne else None, "outstanding": q_mkt * vna if q_mkt and vna else None,
            "index": index, "pct_index": pct, "rate": rate, "rate_basis": g(r, "Juros Criterio Novo - Prazo") or None,
            "coupon_every": f"{int(every)} {unit.lower()}" if every.isdigit() and int(every) and unit else None,
            "amort": g(r, "Tipo de Amortizacao") or None, "guarantee": g(r, "Garantia/Especie") or None,
            "class": g(r, "Classe") or None, "lead": g(r, "Coordenador Lider") or None,
            "trustee": g(r, "Agente Fiduciario") or None, "incentivized": g(r, "Deb. Incent. (Lei 12.431)") == "S",
            "early_redemption": g(r, "Resgate Antecipado") == "S", "cvm_reg": g(r, "Registro CVM da Emissao") or None,
        }
        rec["indexer"] = indexer_label(index, pct, rate)
        rec["active"] = (rec["situation"] or "").lower().startswith("registr") and bool(q_mkt) and \
            (rec["maturity"] or "9999") >= date.today().isoformat()
        cur = out.get(code)
        if cur is None or (rec["active"], rec["issue_date"] or "") > (cur["active"], cur["issue_date"] or ""):
            out[code] = rec
    return list(out.values())


def parse_anbima(text: str, on: str) -> list[dict]:
    """ANBIMA dbYYMMDD.txt -> rows (rates in % a.a. as published; duration in business days)."""
    out = []
    for line in text.splitlines():
        p = line.split("@")
        if len(p) < 13 or not re.match(r"^[A-Z0-9]{4,12}$", p[0].strip()):
            continue
        out.append({"code": p[0].strip(), "date": on, "name": re.sub(r"\s*\(\*+\)", "", p[1]).strip(),
                    "maturity": br_date(p[2]), "index_label": p[3].strip() or None,
                    "bid": br_num(p[4]), "ask": br_num(p[5]), "rate": br_num(p[6]), "std": br_num(p[7]),
                    "rate_min": br_num(p[8]), "rate_max": br_num(p[9]), "pu": br_num(p[10]), "pct_par": br_num(p[11]),
                    "duration": br_num(p[12]), "pct_reune": br_num(p[13]) if len(p) > 13 else None,
                    "ntnb_ref": br_date(p[14]) if len(p) > 14 else None})
    return out


def trades_by_day(rows: list[dict], code: str) -> list[dict]:
    """B3 ConsolidatedRecords rows (one per settlement/business class) -> one row per trade date."""
    from .sources.b3_bdi import day
    by: dict[str, dict] = {}
    for r in rows:
        if (r.get("TckrSymb") or "").strip().upper() != code:
            continue
        d = day(r.get("TradeDate")) or day(r.get("RptDt"))
        if not d:
            continue
        x = by.setdefault(d, {"date": d, "qty": 0.0, "volume": 0.0, "trades": 0, "min": None, "max": None,
                              "close": None, "reference": None, "kind": r.get("InstrumentCode"), "issuer": r.get("Issuer")})
        q, v = r.get("Quantity") or 0, r.get("Volume") or 0
        x["qty"] += q
        x["volume"] += v
        x["trades"] += r.get("NumberOfTrades") or 0
        for k, col, f in (("min", "Minimum", min), ("max", "Maximum", max)):
            val = r.get(col)
            if val is not None:
                x[k] = val if x[k] is None else f(x[k], val)
        x["close"] = r.get("Closing") if r.get("Closing") is not None else x["close"]
        x["reference"] = r.get("ReferencePrice") if r.get("ReferencePrice") is not None else x["reference"]
    out = []
    for d in sorted(by):
        x = by[d]
        x["avg"] = x["volume"] / x["qty"] if x["qty"] else None
        out.append(x)
    return out


# ------------------------------------------------------------------ loading

def snd() -> tuple[list[dict], dict]:
    if config.MODE == "fixtures":
        raise LookupError("DEB: modo fixtures não tem dados de debêntures (fonte online) / DEB: fixtures mode has no debenture data (online source)")
    path, meta = cached_file(SND_URL, SND, "snd_caracteristicas.tsv", SND_TTL)
    if _cache["fetched_at"] != meta.get("fetched_at") or _cache["rows"] is None:
        _cache.update(rows=parse_snd(path.read_bytes().decode("latin-1")), fetched_at=meta.get("fetched_at"))
    return _cache["rows"], meta


def anbima_days(n: int = 5) -> tuple[dict[str, list[dict]], list[str]]:
    """The last n published ANBIMA files (walks back up to 10 calendar days); each is stored in sqlite."""
    out, errors = {}, []
    d = date.today()
    tries = 0
    while len(out) < n and tries < 12:
        tries += 1
        if is_business_day(d):
            name = d.strftime("%y%m%d")
            ttl = 6 * 3600 if d >= date.today() - timedelta(days=1) else 30 * 86400
            try:
                path, meta = cached_file(ANBIMA_URL.format(d=name), ANBIMA, f"db{name}.txt", ttl)
                rows = parse_anbima(path.read_bytes().decode("latin-1"), d.isoformat())
                if rows:
                    out[d.isoformat()] = rows
                    _store_anbima(rows, meta.get("fetched_at") or now_iso())
            except SourceError as e:
                if e.status != 404:
                    errors.append(f"ANBIMA {d.isoformat()}: {e}")
        d -= timedelta(days=1)
    return out, errors


def _store_anbima(rows: list[dict], ingested: str) -> None:
    cols = ("code", "date", "name", "maturity", "index_label", "bid", "ask", "rate", "std", "rate_min", "rate_max", "pu",
            "pct_par", "duration", "pct_reune", "ntnb_ref")
    conn = _db()
    conn.executemany(f"INSERT OR REPLACE INTO anbima_deb ({','.join(cols)}, source, ingested_at) "
                     f"VALUES ({','.join('?' * (len(cols) + 2))})",
                     [tuple(r.get(c) for c in cols) + (ANBIMA, ingested) for r in rows])
    conn.commit()


def anbima_latest() -> tuple[dict[str, dict], str | None, list[str]]:
    days, errors = anbima_days(1)
    if not days:
        row = _db().execute("SELECT MAX(date) AS d FROM anbima_deb").fetchone()
        if not row or not row["d"]:
            return {}, None, errors
        d = row["d"]
        rows = [dict(r) for r in _db().execute("SELECT * FROM anbima_deb WHERE date=?", (d,)).fetchall()]
        return {r["code"]: r for r in rows}, d, errors
    d = max(days)
    return {r["code"]: r for r in days[d]}, d, errors


def cnpj_for(ticker: str) -> tuple[str | None, str | None]:
    t = ticker.upper()
    sec = store.one("SELECT name, cnpj FROM security WHERE ticker=?", (t,))
    if not sec and config.MODE != "fixtures":
        try:
            from .sources import cvm
            cvm.load_tickers()
            sec = store.one("SELECT name, cnpj FROM security WHERE ticker=?", (t,))
        except Exception:  # noqa: BLE001 — search still works by name
            sec = None
    return (re.sub(r"\D", "", sec["cnpj"]) or None, sec.get("name")) if sec and sec.get("cnpj") else (None, None)


def by_cnpj(cnpj: str, active_only: bool = True) -> list[dict]:
    rows, _ = snd()
    c = re.sub(r"\D", "", cnpj or "")
    return [r for r in rows if r["cnpj"] == c and (r["active"] or not active_only)]


def _norm(s: str) -> str:
    import unicodedata
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().upper()
    return re.sub(r"[^A-Z0-9 ]", " ", s)


def search(q: str = "", active_only: bool = True, index: str | None = None) -> dict:
    result = issue_catalog(q, active_only, index)
    rows, meta = result["rows"], result.get("meta", {})
    term = (q or "").strip().upper()
    how, label = "all", None
    if re.match(r"^[A-Z]{4}\d{1,2}[A-Z]?$", term) and not any(r["code"] == term for r in rows):
        cnpj, name = cnpj_for(term)  # a B3 share ticker: match the issuer's CNPJ
        if cnpj:
            hits, how, label = [r for r in rows if r["cnpj"] == cnpj], "cnpj", name
        else:
            hits = [r for r in rows if r["code"].startswith(term[:4])]
            how = "prefix"
    elif re.match(r"^BR[A-Z0-9]{9}\d$", term):  # an ISIN (BRPETRDBS0A1): the series with that ISIN, even if matured
        hits, how = [r for r in rows if (r.get("isin") or "").upper() == term], "isin"
    elif re.sub(r"\D", "", term) and len(re.sub(r"\D", "", term)) == 14:
        hits, how = [r for r in rows if r["cnpj"] == re.sub(r"\D", "", term)], "cnpj"
    elif term:
        exact = [r for r in rows if r["code"] == term]
        if exact:
            hits, how = exact, "code"
        else:
            nt = _norm(term)
            hits = [r for r in rows if nt in _norm(r["issuer"] or "") or r["code"].startswith(term)]
            how = "name"
    else:
        hits = rows
    if active_only and how not in ("code", "isin"):
        hits = [r for r in hits if r["active"]]
    if index:
        ix = _norm(index)
        hits = [r for r in hits if _norm(r["index"] or "").startswith(ix)]
    anb, anb_date, errors = anbima_latest()
    out = []
    for r in hits:
        a = anb.get(r["code"])
        out.append({**r, "anbima_rate": a and a["rate"], "anbima_pu": a and a["pu"], "anbima_pct_par": a and a["pct_par"],
                    "anbima_duration": a and a["duration"], "anbima_label": a and a["index_label"]})
    out.sort(key=lambda r: (not r["active"], r["anbima_rate"] is None, -(r["outstanding"] or 0)))
    return {"q": q, "match": how, "issuer_label": label, "count": len(out), "rows": out[:MAX_RESULTS],
            "truncated": len(out) > MAX_RESULTS, "anbima_date": anb_date,
            **{k: result[k] for k in ("source_used", "brapi_error") if k in result},
            "fields_from": {"terms": result["source_used"], "rate": "ANBIMA", "pu": "ANBIMA", "duration": "ANBIMA"},
            "source": ("brapi" if result["source_used"] == "brapi" else "SND (debentures.com.br)") + " + ANBIMA",
            "ingested_at": meta.get("fetched_at"), "stale": bool(meta.get("stale")), "errors": errors}


def issue_catalog(term="", active_only=False, index=None):
    def primary():
        params = {"limit": 100, "sortBy": "symbol", "sortOrder": "asc"}
        term_clean = term.strip().upper()
        if re.fullmatch(r"[A-Z]{4}\d{1,2}[A-Z]?", term_clean):
            cnpj, _ = cnpj_for(term_clean)
            params["cnpjs" if cnpj else "search"] = cnpj or term_clean
        elif len(re.sub(r"\D", "", term_clean)) == 14:
            params["cnpjs"] = re.sub(r"\D", "", term_clean)
        elif term_clean:
            params["search"] = term_clean
        elif active_only:
            params["status"] = "active"
        if index:
            params["index"] = _norm(index).lower().replace(" ", "-")
        rows = []
        page = 1
        while True:
            payload = brapi_debentures.request("list", {**params, "page": page})
            if payload.get("stale") or (page > 1 and not payload.get("results")):
                raise SourceError(brapi_debentures.SOURCE, "paginação incompleta")
            rows.extend(brapi_debentures.terms(row) for row in payload.get("results", []))
            if not (payload.get("pagination") or {}).get("hasNextPage"):
                return {"rows": rows, "meta": {"fetched_at": payload.get("ingested_at")}}
            page += 1

    def fallback():
        rows, meta = snd()
        return {"rows": rows, "meta": meta}

    return brapifirst.prefer(primary, fallback, "debenture catalog", usable=lambda d: bool(d["rows"]))


def _brapi_terms(code, force=False):
    payload = brapi_debentures.request("profile", {"symbols": code, "refresh": "1" if force else None})
    if payload.get("stale"):
        raise brapifirst.BrapiUnusable("perfil brapi desatualizado")
    return {"terms": next((brapi_debentures.terms(r) for r in payload.get("results", [])
                           if r.get("symbol") == code), None),
            "meta": {"fetched_at": payload.get("ingested_at")}}


def _snd_terms(code):
    rows, meta = snd()
    return {"terms": next((r for r in rows if r["code"] == code), None), "meta": meta}


def detail(code: str, days: int = 90, force: bool = False) -> dict:
    c = code.upper().strip()
    errors: list[str] = []
    rec, meta, provenance = None, {}, {}
    try:
        result = brapifirst.prefer(lambda: _brapi_terms(c, force), lambda: _snd_terms(c),
                                   "debenture profile", usable=lambda d: bool(d["terms"]))
        rec, meta = result["terms"], result.get("meta", {})
        provenance = {k: result[k] for k in ("source_used", "brapi_error") if k in result}
        if rec and rec.get("vna") is None and result["source_used"] == "brapi":
            try:
                snd_rec = _snd_terms(c)["terms"]
                if snd_rec and snd_rec.get("vna") is not None:
                    rec = {**rec, "vna": snd_rec["vna"], "vna_date": snd_rec.get("vna_date")}
                    provenance["vna_source"] = "SND"
            except (SourceError, LookupError) as e:
                errors.append(str(e))
    except (SourceError, LookupError, ValueError) as e:
        errors.append(str(e))
    _, aerr = anbima_days(5)
    errors += aerr
    anb = [dict(r) for r in _db().execute("SELECT * FROM anbima_deb WHERE code=? ORDER BY date", (c,)).fetchall()]
    trades, tmeta = [], {}
    if config.MODE != "fixtures":
        from .sources import b3_bdi
        try:
            end = b3_bdi.workday()
            start = (date.fromisoformat(end) - timedelta(days=max(7, min(days, 540)))).isoformat()
            tmeta = b3_bdi.table(B3_TABLE, start, end, c, force=force, max_pages=4)
            trades = trades_by_day(tmeta["rows"], c)
            if tmeta.get("error"):
                errors.append(tmeta["error"])
        except SourceError as e:
            errors.append(f"B3: {e}")
    if not rec and not anb and not trades:
        raise LookupError(f"{c}: não encontrado no SND, na ANBIMA nem nos negócios da B3 dos últimos {days} dias / {c}: not found in SND, ANBIMA or B3 trades of the last {days} days")
    kind = (trades[-1]["kind"] if trades else None) or ("DEB" if rec else None)
    notes = ["Taxa indicativa ANBIMA: média das cotações de mercado secundário (não é negócio); PU e % do par no "
             "mesmo dia. ANBIMA mantém online só os últimos 5 dias úteis — cada arquivo lido fica gravado localmente.",
             "Negócios B3: registros de balcão consolidados por dia (quantidade, preço mínimo/médio/máximo, volume). "
             "Rating não tem fonte gratuita."]
    if kind in ("CRI", "CRA") and not rec:
        notes.append("CRI/CRA: características (devedor, indexador, lastro) não têm arquivo gratuito estruturado — só "
                     "ANBIMA Data (tela) e documentos na CVM; aqui aparecem apenas os negócios da B3.")
    return {"code": c, "kind": kind, "terms": rec, "anbima": anb, "trades": trades, "days": days,
            **provenance,
            "fields_from": {"terms": "brapi" if provenance.get("source_used") == "brapi" else "SND",
                            "rate": "ANBIMA", "pu": "ANBIMA", "duration": "ANBIMA", "trades": "B3 BDI",
                            "vna": provenance.get("vna_source") or ("brapi" if provenance.get("source_used") == "brapi" else "SND")},
            "source": ("brapi" if provenance.get("source_used") == "brapi" else "SND") + " + ANBIMA + B3 BDI", "ingested_at": meta.get("fetched_at") or tmeta.get("ingested_at"),
            "stale": bool(meta.get("stale") or tmeta.get("stale")), "errors": errors, "notes": notes}


# ------------------------------------------------------------------ poller

_poll = {"on": False, "last_run": None, "last_error": None}


def start_poller(interval: float = 6 * 3600) -> None:
    """Optional: read ANBIMA's daily file every few hours so the 5-day window becomes a local history
    (anbima_deb) even when DEB is not opened. Idempotent; no-op in fixtures mode."""
    if config.MODE == "fixtures" or _poll["on"]:
        return
    _poll["on"] = True

    def loop():
        time.sleep(120)
        while True:
            try:
                anbima_days(5)
                _poll["last_run"] = now_iso()
            except Exception as e:  # noqa: BLE001
                _poll["last_error"] = str(e)
            time.sleep(interval)

    threading.Thread(target=loop, daemon=True, name="anbima-deb-poller").start()


# ------------------------------------------------------------------ routes

def h_deb_search(q):
    """q: q= (issuer name, debenture code, ISIN, B3 share ticker or CNPJ), all=1 (include matured/cancelled), index=DI|IPCA|..."""
    return search(q.get("q") or "", q.get("all") != "1", q.get("index") or None)


def h_deb_detail(q, code):
    """q: days=90 (B3 trade window, max 540), refresh=1."""
    return detail(code, int(q.get("days") or 90), q.get("refresh") == "1")


def h_income_portfolio(q):
    from . import fii, tesouro

    if (q.get("scope") or "").lower() not in ("portfolio", "carteira"):
        raise ValueError("informe scope=portfolio")
    kind = q.get("kind")
    if kind not in (None, "", "Debenture", "Tesouro Direto", "FII"):
        raise ValueError("kind inválido")
    symbols = brapifirst.portfolio_tickers(("BRL",))
    if not symbols:
        return {"rows": [], "errors": [], "scope": "portfolio"}
    rows, errors = [], []
    debt_codes = {s for s in symbols if re.fullmatch(r"[A-Z]{4}[0-9A-Z]{2,3}", s)}
    if debt_codes and kind in (None, "", "Debenture"):
        try:
            catalog = issue_catalog()
            anbima, _, notes = anbima_latest()
            errors.extend(notes)
            for terms in catalog["rows"]:
                if terms["code"] in debt_codes:
                    quote = anbima.get(terms["code"], {})
                    rows.append({"symbol": terms["code"], "kind": "Debenture", "maturity": terms["maturity"],
                                 "rate": quote.get("rate"), "pu": quote.get("pu"), "duration": quote.get("duration"),
                                 "source": "ANBIMA", "brapi_error": catalog.get("brapi_error")})
        except (SourceError, LookupError) as e:
            errors.append(str(e))
    treasury = [s.lower() for s in symbols if s.startswith("TESOURO-")]
    if treasury and kind in (None, "", "Tesouro Direto"):
        try:
            out = tesouro.current(treasury)
            rows.extend({"symbol": r["symbol"], "kind": "Tesouro Direto", "maturity": r["maturity"],
                         "rate": r["sell_rate"], "pu": r["sell_price"], "duration": r["duration_days"],
                         "source": out["source"], "brapi_error": out.get("brapi_error")} for r in out["titles"])
        except (SourceError, LookupError) as e:
            errors.append(str(e))
    today = date.today().isoformat()
    for symbol in symbols if kind in (None, "", "FII") else []:
        if not fii._FII.fullmatch(symbol):
            continue
        try:
            out = fii.detail(symbol)
        except (SourceError, LookupError) as e:
            errors.append(f"{symbol}: {e}")
            continue
        metrics = {m["key"]: m["value"] for m in out["metrics"]}
        upcoming = [d for d in out.get("rendimentos") or [] if d.get("pay_date") and d["pay_date"] >= today
                    and fii._is_income(d)]
        rows.append({"symbol": symbol, "kind": "FII", "dy": metrics["dy_12m"] if metrics["dy_12m"] is not None else metrics["dy_calc"],
                     "pvp": metrics["p_vp"] if metrics["p_vp"] is not None else metrics["p_vp_calc"],
                     "vacancy": metrics["vacancy"], "dividend": min(upcoming, key=lambda d: d["pay_date"], default=None),
                     "source": out["source"]})
    return {"rows": rows, "errors": errors, "scope": "portfolio"}


def h_brapi_list(q):
    return brapi_debentures.request("list", q)


def h_brapi_profile(q):
    if (q.get("scope") or "").lower() not in ("portfolio", "carteira") and (
        q.get("symbols") or q.get("tickers") or ""
    ).strip().upper() not in ("PORT", "CARTEIRA"):
        return brapi_debentures.request("profile", q)
    held, scope = brapifirst.scope_tickers(q, "symbols" if q.get("symbols") else "tickers")
    catalog = issue_catalog()
    codes = {r["code"] for r in catalog["rows"]}
    symbols = [symbol for symbol in held if symbol in codes]
    rows, errors = [], {}
    for symbol in symbols:
        try:
            result = brapifirst.prefer(lambda: _brapi_terms(symbol, q.get("refresh") == "1"),
                                       lambda: _snd_terms(symbol), "debenture profile",
                                       usable=lambda data: bool(data["terms"]))
            if result["terms"]:
                rows.append(result)
        except (SourceError, LookupError) as error:
            errors[symbol] = str(error)
    return {"results": rows, "scope": scope, "errors": errors}


ROUTES_GET = [
    (r"^/api/income-portfolio$", h_income_portfolio),
    (r"^/api/debentures/list$", h_brapi_list),
    (r"^/api/debentures/profile$", h_brapi_profile),
    (r"^/api/deb$", h_deb_search),
    (r"^/api/deb/([A-Za-z0-9]+)$", h_deb_detail),
]
