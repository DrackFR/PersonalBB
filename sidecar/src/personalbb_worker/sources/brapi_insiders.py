"""brapi Pro insider trades: CVM "negociações de administradores e pessoas vinculadas".

Endpoint, checked against brapi's OpenAPI spec and live responses (PETR4, ITUB4):

  GET /api/v2/stocks/insider-transactions?symbols=...&startDate&endDate&page&limit
      Monthly CVM reports (art. 11 of Res. CVM 44), refreshed weekly by brapi,
      history from Dec 2018 (`firstReportDate`). Per company: cnpj, companyName,
      disclosureLevel ("roleGroup"), latestReportDate/latestFilingDate and
      `transactions` (newest first, latest report version only by default):
        reportDate, filingDate, version, transactionDate, companyRelation,
        securityCompany, roleGroup (controller | board | director |
        fiscalCouncil | statutoryBody), roleDescription, direction
        (credit | debit), movementType (report text, e.g. "Compra à vista",
        "Venda à vista", "Posse", "Desligamento/saída"), securityType,
        securityClass, intermediary, quantity, unitPrice, volume.
      quantity / unitPrice / volume are decimal STRINGS. `pagination.hasMore`;
      limit max 100 per company and page. PETR3 and PETR4 return the same data.

CVM aggregates people by role group: there is no individual insider name, so
"who" is the role (e.g. "Diretor ou Vinculado"). Buy/sell come from
movementType (Compra… / Venda…); everything else (posse, saída do cargo,
transferências, bonificações…) is kept as kind "other" and never counted as a
trade. For "other" rows a zero price/volume means "not applicable" -> null.

Raw rows are cached in sqlite per (symbol, months) with source + ingested_at.
Fixtures mode never touches the network (fixture_transactions for DEMO3).
"""

import json
import threading
import time
from datetime import date, timedelta

from .. import config, fixtures, store
from ..net import SourceError, now_iso
from .brapi_pro import TOKEN_MISSING, TokenMissing, _get

SOURCE = "brapi Pro (CVM insiders)"
TTL = 24 * 3600          # brapi refreshes weekly
PAGE = 100               # documented max `limit`
MAX_PAGES = 10           # ~1000 movements per request window; flagged as truncated beyond
HISTORY_START = "2018-12-01"
ROLE_LABELS = {"controller": ("Controlador", "Controller"), "board": ("Conselho de Administração", "Board"),
               "director": ("Diretoria", "Executive officers"), "fiscalCouncil": ("Conselho Fiscal", "Fiscal council"),
               "statutoryBody": ("Órgão estatutário", "Statutory body")}

SCHEMA = """
CREATE TABLE IF NOT EXISTS brapi_insider (
  symbol TEXT NOT NULL, months INTEGER NOT NULL,      -- window: last `months` months at fetch time
  payload_json TEXT NOT NULL, fetched_epoch REAL NOT NULL,
  source TEXT NOT NULL, ingested_at TEXT NOT NULL,
  PRIMARY KEY (symbol, months)
);
"""

_local = threading.local()


def _now() -> float:  # patched in tests for TTL checks
    return time.time()


def _db():
    conn = store.db()
    if getattr(_local, "ready", None) is not conn:
        conn.executescript(SCHEMA)
        _local.ready = conn
    return conn


def _dec(v):
    """Decimal string ("48.9100000000") or number -> float; None when absent/unparseable."""
    if v is None or isinstance(v, bool) or (isinstance(v, str) and not v.strip()):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def kind_of(movement: str | None) -> str:
    m = (movement or "").strip().lower()
    if m.startswith("compra"):
        return "buy"
    if m.startswith("venda"):
        return "sell"
    return "other"


# ------------------------------------------------------------------ parser

def parse_transactions(items: list) -> list[dict]:
    out = []
    for x in items or []:
        if not isinstance(x, dict):
            continue
        kind = kind_of(x.get("movementType"))
        qty, price, value = _dec(x.get("quantity")), _dec(x.get("unitPrice")), _dec(x.get("volume"))
        if kind == "other":  # posse / saída / transfer: zero price & volume are placeholders, not prices
            price = price or None
            value = value or None
        role = x.get("roleGroup")
        out.append({
            "id": x.get("id"), "date": (x.get("transactionDate") or "")[:10] or None,
            "report_date": (x.get("reportDate") or "")[:10] or None,
            "filing_date": (x.get("filingDate") or "")[:10] or None, "version": x.get("version"),
            "role_group": role, "role": x.get("roleDescription") or (ROLE_LABELS.get(role, (role,))[0] if role else None),
            "kind": kind, "movement": x.get("movementType"), "direction": x.get("direction"),
            "security_type": x.get("securityType"), "security_class": x.get("securityClass"),
            "company_relation": x.get("companyRelation"), "security_company": x.get("securityCompany"),
            "intermediary": x.get("intermediary"), "qty": qty, "price": price, "value": value,
        })
    return out


# ------------------------------------------------------------------ fetch

def window(months: int, today: date | None = None) -> tuple[str, str]:
    """(startDate, endDate) for the last `months` months, never before brapi's Dec 2018 start."""
    end = today or date.today()
    start = max((end - timedelta(days=round(months * 30.44))).isoformat(), HISTORY_START)
    return start, end.isoformat()


def transactions(symbol: str, months: int = 12, force: bool = False, today: date | None = None, *, filters: dict | None = None) -> dict:
    """Insider movements of the company behind `symbol` over the last `months` months.

    Returns {"company", "transactions", "total", "truncated", "source", "ingested_at", "stale", ...}.
    TokenMissing without a token (unless cached); stale cache on a failed refresh.
    """
    symbol = symbol.upper()
    start, end = window(months, today)
    filters = filters or {}
    cache_symbol = symbol if not filters else symbol + ":" + json.dumps(filters, sort_keys=True)
    row = _db().execute("SELECT * FROM brapi_insider WHERE symbol=? AND months=?", (cache_symbol, months)).fetchone()
    if row and not force and _now() - row["fetched_epoch"] < TTL:
        return _out(json.loads(row["payload_json"]), row["source"], row["ingested_at"], False)
    try:
        if config.MODE == "fixtures":
            raise SourceError(SOURCE, "offline (fixtures mode)")
        if not config.BRAPI_TOKEN:
            raise TokenMissing(TOKEN_MISSING)
        meta, raw = {}, []
        for page in range(1, MAX_PAGES + 1):
            try:
                p = _get("v2/stocks/insider-transactions",
                         {"symbols": symbol, "startDate": start, "endDate": end, "page": page, "limit": PAGE, **filters}, SOURCE)
            except SourceError as e:
                if e.status == 404 and page == 1:
                    raise LookupError(f"{symbol}: sem relatórios de negociação de insiders na brapi / {symbol}: no insider trading reports on brapi") from e
                raise
            res = next((r for r in p.get("results") or []
                        if (r.get("requestedSymbol") or r.get("symbol") or "").upper() == symbol), None)
            data = (res or {}).get("data") or {}
            if page == 1:
                meta = {k: data.get(k) for k in ("cnpj", "companyName", "disclosureLevel", "firstReportDate",
                                                 "latestReportDate", "latestFilingDate")}
                meta["symbol"] = (res or {}).get("symbol")
            raw += data.get("transactions") or []
            pag = data.get("pagination") or {}
            meta["total"] = pag.get("total")
            meta["truncated"] = bool(pag.get("hasMore")) and page == MAX_PAGES
            if not pag.get("hasMore"):
                break
        payload = {"meta": meta, "transactions": raw, "start": start, "end": end}
    except (SourceError, TokenMissing):
        if row:
            return _out(json.loads(row["payload_json"]), row["source"], row["ingested_at"], True)
        raise
    ingested = now_iso()
    conn = _db()
    conn.execute("INSERT OR REPLACE INTO brapi_insider VALUES (?,?,?,?,?,?)",
                 (cache_symbol, months, json.dumps(payload), _now(), SOURCE, ingested))
    conn.commit()
    return _out(payload, SOURCE, ingested, False)


def _out(payload: dict, source: str, ingested: str | None, stale: bool) -> dict:
    m = payload.get("meta") or {}
    return {"company": m.get("companyName"), "cnpj": m.get("cnpj"), "disclosure_level": m.get("disclosureLevel"),
            "first_report": m.get("firstReportDate"), "latest_report": m.get("latestReportDate"),
            "latest_filing": m.get("latestFilingDate"), "total": m.get("total"), "truncated": bool(m.get("truncated")),
            "start": payload.get("start"), "end": payload.get("end"),
            "transactions": parse_transactions(payload.get("transactions")),
            "source": source, "ingested_at": ingested, "stale": stale}


# ------------------------------------------------------------------ fixtures (FICTIONAL)

def fixture_transactions(symbol: str, months: int = 12) -> dict:
    """Deterministic synthetic insider movements for DEMO3, shaped like brapi's raw rows."""
    if symbol.upper() != fixtures.TICKER:
        raise LookupError(f"modo fixtures: INS disponível só para {fixtures.TICKER} / fixtures mode: INS available only for {fixtures.TICKER}")
    today = date.today()
    start, end = window(months, today)
    plan = [  # months ago, day, role group, role text, movement, direction, qty, price
        (1, 12, "director", "Diretor ou Vinculado", "Compra à vista", "credit", 5_000, 24.10),
        (1, 20, "board", "Conselho de Administração ou Vinculado", "Venda à vista", "debit", 2_000, 24.80),
        (2, 5, "controller", "Controlador ou Vinculado", "Compra à vista", "credit", 150_000, 22.95),
        (3, 9, "director", "Diretor ou Vinculado", "Venda à vista", "debit", 8_000, 23.40),
        (3, 15, "statutoryBody", "Órgão Estatutário ou Vinculado", "Posse", "credit", 1_200, None),
        (5, 3, "board", "Conselho de Administração ou Vinculado", "Compra à vista", "credit", 3_000, 21.70),
        (7, 22, "director", "Diretor ou Vinculado", "Venda à vista", "debit", 12_000, 20.15),
        (9, 14, "controller", "Controlador ou Vinculado", "Compra à vista", "credit", 40_000, 19.80),
        (10, 2, "fiscalCouncil", "Conselho Fiscal ou Vinculado", "Desligamento/saída", "debit", 0, None),
    ]
    raw = []
    for i, (ago, day, rg, rd, mv, direction, qty, px) in enumerate(plan):
        y, m = today.year, today.month - ago
        while m < 1:
            y, m = y - 1, m + 12
        d = date(y, m, min(day, 28))
        filed = date(y + (m == 12), m % 12 + 1, 10)
        raw.append({"id": f"demo-{i}", "reportDate": date(y, m, 1).isoformat(), "filingDate": filed.isoformat(),
                    "version": 1, "transactionDate": d.isoformat(), "companyRelation": "company",
                    "securityCompany": fixtures.SECURITY["name"], "roleGroup": rg, "roleDescription": rd,
                    "direction": direction, "movementType": mv, "securityType": "Ações", "securityClass": "ON",
                    "intermediary": "Corretora Exemplo (fictícia)" if px else None, "quantity": str(qty),
                    "unitPrice": f"{px:.10f}" if px else "0.0000000000",
                    "volume": f"{qty * px:.10f}" if px else "0.0000000000"})
    raw = [r for r in raw if start <= r["transactionDate"] <= end]
    payload = {"meta": {"companyName": fixtures.SECURITY["name"], "cnpj": fixtures.SECURITY["cnpj"],
                        "disclosureLevel": "roleGroup", "firstReportDate": HISTORY_START, "total": len(raw),
                        "truncated": False},
               "transactions": raw, "start": start, "end": end}
    return _out(payload, fixtures.SOURCE, None, False)

