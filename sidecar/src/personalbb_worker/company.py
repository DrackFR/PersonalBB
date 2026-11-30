"""Company data on brapi v2: statements, shareholders / control, ownership network, revenue sources — and the
same views over the LEDGER portfolio.

brapi first, the original source on failure (user decision 2026-11-29, brapifirst.prefer):
  * statements (FIN's current "Padronizado" page, GET /api/company/statements/<ticker>): brapi v2 balance sheet /
    income statement / cash flow laid out with CVM-style account codes; fallback = the CVM DFP/ITR answer of
    /api/fin (app.h_fin). Banks and insurers fill brapi's industrial fields with nulls, so their answer is judged
    unusable and CVM answers (it has their chart of accounts).
    POINT IN TIME STAYS ON CVM: brapi gives no filing receipt date (DT_RECEB) nor the version of each period, so
    everything that must know what was public on a date — DCF as-of (dcf_asof, docs/dcf-point-in-time.md), vintages,
    PIT shares, backtests, FIN's "Como arquivado" page and paged past years, RAT/KEY with their per-column receipt
    dates — keeps reading sources/cvm.py.
  * shareholders (HDS, holders.py): brapi v2 /stocks/shareholders, mapped to the FRE-shaped rows HDS draws; fallback
    = CVM FRE open data (holders.br_holders). A year asked explicitly is the FRE of that year: CVM only.
  * fundamentals: brapi_pro.fundamentals() is v2 first itself (brapi_stocks.v1_records), v1 `modules=` after.
New (brapi only): ownership network, revenue sources by activity, compare within an activity, activity list.

Portfolio (scope=portfolio, or tickers=PORT / CARTEIRA): weights are exposure.load_book()'s — today's LEDGER
positions valued at the last close in BRL (USD at PTAX), the same book as EXPO / RISK. B3 equities, units, FIIs and
BDRs are asked; anything else is listed in `excluded`. Portfolio answers are personal (ai_exposure PUBLIC_WHEN).

Routes are exposed via ROUTES_GET for app.py to mount.
"""

from __future__ import annotations

import re
from datetime import date

from . import brapifirst, store
from .net import SourceError, now_iso
from .sources import brapi_stocks as bs

SOURCE = bs.SOURCE
FRE_SOURCE = "brapi v2 (CVM — Formulário de Referência)"
_B3 = re.compile(r"^[A-Z0-9]{4}[0-9]{1,2}[A-Z]?$")


def _f(v):
    if v is None or isinstance(v, bool):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _pct(v):
    x = _f(v)
    return x / 100 if x is not None else None


def _portfolio_q(q: dict, key: str = "tickers") -> bool:
    return (q.get("scope") or "").lower() in ("portfolio", "carteira") or \
        (q.get(key) or "").strip().upper() in ("PORT", "CARTEIRA")


# ------------------------------------------------------------------ portfolio book

_BOOK_TTL = 15 * 60
_book_memo: dict = {}


def portfolio_book() -> dict:
    """portfolio_book_uncached(), kept for 15 minutes per set of open positions: exposure.load_book() reads the price
    history of every holding (tens of seconds on a large book), and SEGM / OWNN / FDMT / PORT's overview ask for it
    one after the other. A new trade changes the positions and so the key."""
    import time
    from . import risk
    holdings, excluded = risk._holdings()
    key = (tuple(sorted((h["ticker"], h["currency"], round(h["qty"], 6)) for h in holdings)), tuple(excluded),
           date.today().isoformat())
    hit = _book_memo.get("book")
    if hit and hit[0] == key and time.time() - hit[1] < _BOOK_TTL:
        return hit[2]
    book = portfolio_book_uncached()
    _book_memo["book"] = (key, time.time(), book)
    return book


def portfolio_book_uncached() -> dict:
    """{"weights": {ticker: weight among the B3 holdings asked}, "value": BRL, "excluded": [...], "unpriced": [...],
    "as_of": date}: exposure.load_book()'s priced holdings, B3 tickers only, weights renormalised over them (the
    share of the whole book they are is `covered_weight`)."""
    from . import exposure  # lazy: exposure imports stats/performance
    book = exposure.load_book()
    if book.get("empty"):
        raise ValueError("carteira vazia: nenhuma posição aberta no LEDGER / empty portfolio: no open LEDGER position")
    b3 = [h for h in book["priced"] if _B3.match(h["ticker"]) and h.get("currency", "BRL") == "BRL"]
    other = [h["ticker"] for h in book["priced"] if h not in b3]
    tot = sum(h["mv"] for h in b3)
    return {"weights": {h["ticker"]: (h["mv"] / tot if tot else None) for h in b3},
            "mv": {h["ticker"]: h["mv"] for h in b3}, "value": tot,
            "covered_weight": (tot / book["value"]) if book["value"] else None,
            "excluded": sorted(set(other) | set(book.get("excluded") or [])), "unpriced": book.get("unpriced") or [],
            "as_of": date.today().isoformat()}


def _tickers(q: dict, key: str = "tickers", max_n: int = 60) -> tuple[list[str], dict | None]:
    """(tickers, book) — book is the portfolio book when scope=portfolio, else None."""
    if _portfolio_q(q, key):
        book = portfolio_book()
        if not book["weights"]:
            raise ValueError("a carteira não tem ações da B3 / the portfolio holds no B3 stock")
        return list(book["weights"]), book
    alt = q.get(key) or q.get("symbols") or q.get("tickers") or ""
    ts = bs.symbols_of(alt)
    if not ts:
        raise ValueError(f"informe {key}=… ou scope=portfolio / enter {key}=… or scope=portfolio")
    return ts[:max_n], None


def _scope(book) -> dict:
    if not book:
        return {"scope": "tickers"}
    return {"scope": "portfolio", "portfolio": {k: book[k] for k in ("value", "covered_weight", "excluded", "unpriced", "as_of")}}


# ------------------------------------------------------------------ raw v2 stock endpoints

def h_v2(q, endpoint):
    """GET /api/company/v2/<endpoint>: brapi v2 /stocks/<endpoint> with its whole query surface (symbols|scope,
    period, startDate, endDate, mode) — or `shareholders`."""
    syms, book = _tickers(q, "symbols")
    if endpoint == "shareholders":
        res = bs.shareholders(syms, force=q.get("refresh") == "1")
    else:
        res = bs.stock(endpoint, syms, q.get("period"), q.get("startDate"), q.get("endDate"), q.get("mode"),
                       force=q.get("refresh") == "1")
    recs = [res["records"][s] for s in syms if s in res["records"]]
    if not recs:
        det = f" ({'; '.join(res['errors'])})" if res["errors"] else ""
        raise LookupError(f"brapi v2 sem dados para {', '.join(syms)}{det} / brapi v2 has no data for {', '.join(syms)}{det}")
    if book:
        for r in recs:
            r["weight"] = book["weights"].get(r["ticker"])
    ing = [r["ingested_at"] for r in recs if r.get("ingested_at")]
    return {"endpoint": endpoint, "params": res["params"], "records": recs, "missing": res["missing"],
            "errors": res["errors"], "source": SOURCE, "ingested_at": min(ing) if ing else None,
            "stale": any(r["stale"] for r in recs), **_scope(book)}


# ------------------------------------------------------------------ statements (FIN, brapi first)

# (code in the CVM style, brapi field(s) or None for a heading, label as CVM writes it, depth). Codes follow CVM's
# standard industrial plan where brapi's field is that account; the sub-lines brapi splits differently get the next
# free code. "dos quais" lines are parts of the line above, not addends.
LAYOUT = {
    "DRE": [
        ("3.01", "totalRevenue", "Receita de Venda de Bens e/ou Serviços", 1),
        ("3.02", "costOfRevenue", "Custo dos Bens e/ou Serviços Vendidos", 1),
        ("3.03", "grossProfit", "Resultado Bruto", 1),
        ("3.04", "totalOperatingExpenses", "Despesas/Receitas Operacionais", 1),
        ("3.04.01", "salesExpenses", "Despesas com Vendas", 2),
        ("3.04.02", "sellingGeneralAdministrative", "Despesas Gerais e Administrativas", 2),
        ("3.04.03", "lossesDueToNonRecoverabilityOfAssets", "Perdas pela Não Recuperabilidade de Ativos", 2),
        ("3.04.04", "otherOperatingIncome", "Outras Receitas Operacionais", 2),
        ("3.04.05", "otherOperatingExpenses", "Outras Despesas Operacionais", 2),
        ("3.04.06", "equityIncomeResult", "Resultado de Equivalência Patrimonial", 2),
        ("3.05", "ebit", "Resultado Antes do Resultado Financeiro e dos Tributos", 1),
        ("3.06", "financialResult", "Resultado Financeiro", 1),
        ("3.06.01", "financialIncome", "Receitas Financeiras", 2),
        ("3.06.02", "financialExpenses", "Despesas Financeiras", 2),
        ("3.07", "incomeBeforeTax", "Resultado Antes dos Tributos sobre o Lucro", 1),
        ("3.08", "incomeTaxExpense", "Imposto de Renda e Contribuição Social sobre o Lucro", 1),
        ("3.08.01", "currentTaxes", "Corrente", 2),
        ("3.08.02", "deferredTaxes", "Diferido", 2),
        ("3.09", "netIncomeFromContinuingOps", "Resultado Líquido das Operações Continuadas", 1),
        ("3.10", "discontinuedOperations", "Resultado Líquido de Operações Descontinuadas", 1),
        ("3.11", "netIncome", "Lucro/Prejuízo Consolidado do Período", 1),
        ("3.11.01", "netIncomeApplicableToCommonShares", "Atribuído a Sócios da Empresa Controladora", 2),
        ("3.11.02", "minorityInterest", "Atribuído a Sócios Não Controladores", 2),
        ("3.99", None, "Lucro por Ação - (Reais / Ação)", 1),
        ("3.99.01", None, "Lucro Básico por Ação", 2),
        ("3.99.01.01", "basicEarningsPerCommonShare", "ON", 3),
        ("3.99.01.02", "basicEarningsPerPreferredShare", "PN", 3),
        ("3.99.02", None, "Lucro Diluído por Ação", 2),
        ("3.99.02.01", "dilutedEarningsPerCommonShare", "ON", 3),
        ("3.99.02.02", "dilutedEarningsPerPreferredShare", "PN", 3),
    ],
    "BPA": [
        ("1", "totalAssets", "Ativo Total", 1),
        ("1.01", "totalCurrentAssets", "Ativo Circulante", 2),
        ("1.01.01", "cash", "Caixa e Equivalentes de Caixa", 3),
        ("1.01.02", "shortTermInvestments", "Aplicações Financeiras", 3),
        ("1.01.03", "netReceivables", "Contas a Receber", 3),
        ("1.01.04", "inventory", "Estoques", 3),
        ("1.01.05", "biologicalAssets", "Ativos Biológicos", 3),
        ("1.01.06", "taxesToRecover", "Tributos a Recuperar", 3),
        ("1.01.07", "prepaidExpenses", "Despesas Antecipadas", 3),
        ("1.01.08", "otherCurrentAssets", "Outros Ativos Circulantes", 3),
        ("1.02", ("longTermAssets", "nonCurrentAssets"), "Ativo Não Circulante", 2),
        ("1.02.01", "longTermRealizableAssets", "Ativo Realizável a Longo Prazo", 3),
        ("1.02.01.01", "longTermReceivables", "Contas a Receber", 4),
        ("1.02.01.02", "longTermDeferredTaxes", "Tributos Diferidos", 4),
        ("1.02.01.03", "creditsWithRelatedParties", "Créditos com Partes Relacionadas", 4),
        ("1.02.01.04", "otherNonCurrentAssets", "Outros Ativos Não Circulantes", 4),
        ("1.02.02", "longTermInvestments", "Investimentos", 3),
        ("1.02.03", "propertyPlantEquipment", "Imobilizado", 3),
        ("1.02.04", "intangibleAssets", "Intangível", 3),
    ],
    "BPP": [
        ("2", "totalAssets", "Passivo Total", 1),
        ("2.01", "currentLiabilities", "Passivo Circulante", 2),
        ("2.01.01", "socialAndLaborObligations", "Obrigações Sociais e Trabalhistas", 3),
        ("2.01.02", "providers", "Fornecedores", 3),
        ("2.01.03", "taxObligations", "Obrigações Fiscais", 3),
        ("2.01.04", "loansAndFinancing", "Empréstimos e Financiamentos", 3),
        ("2.01.04.01", "debentures", "dos quais: Debêntures", 4),
        ("2.01.04.02", "leaseFinancing", "dos quais: Arrendamentos", 4),
        ("2.01.05", "otherObligations", "Outras Obrigações", 3),
        ("2.01.06", "provisions", "Provisões", 3),
        ("2.01.07", "otherCurrentLiabilities", "Outros Passivos Circulantes", 3),
        ("2.02", "nonCurrentLiabilities", "Passivo Não Circulante", 2),
        ("2.02.01", "longTermLoansAndFinancing", "Empréstimos e Financiamentos", 3),
        ("2.02.01.01", "longTermDebentures", "dos quais: Debêntures", 4),
        ("2.02.01.02", "longTermLeaseFinancing", "dos quais: Arrendamentos", 4),
        ("2.02.02", "otherLongTermObligations", "Outras Obrigações", 3),
        ("2.02.03", "deferredTaxes", "Tributos Diferidos", 3),
        ("2.02.04", "longTermProvisions", "Provisões", 3),
        ("2.02.05", "otherNonCurrentLiabilities", "Outros Passivos Não Circulantes", 3),
        ("2.03", "shareholdersEquity", "Patrimônio Líquido Consolidado", 2),
        ("2.03.01", "realizedShareCapital", "Capital Social Realizado", 3),
        ("2.03.02", "capitalReserves", "Reservas de Capital", 3),
        ("2.03.03", "revaluationReserves", "Reservas de Reavaliação", 3),
        ("2.03.04", "profitReserves", "Reservas de Lucros", 3),
        ("2.03.05", "accumulatedProfitsOrLosses", "Lucros/Prejuízos Acumulados", 3),
        ("2.03.06", "equityValuationAdjustments", "Ajustes de Avaliação Patrimonial", 3),
        ("2.03.07", "cumulativeConversionAdjustments", "Ajustes Acumulados de Conversão", 3),
        ("2.03.08", "otherComprehensiveResults", "Outros Resultados Abrangentes", 3),
        ("2.03.09", ("nonControllingShareholdersEquity", "minorityInterest"), "Participação dos Acionistas Não Controladores", 3),
    ],
    "DFC_MI": [
        ("6.01", "operatingCashFlow", "Caixa Líquido Atividades Operacionais", 1),
        ("6.01.01", "incomeFromOperations", "Caixa Gerado nas Operações", 2),
        ("6.01.02", "changesInAssetsAndLiabilities", "Variações nos Ativos e Passivos", 2),
        ("6.01.03", "otherOperatingActivities", "Outros", 2),
        ("6.02", "investmentCashFlow", "Caixa Líquido Atividades de Investimento", 1),
        ("6.03", "financingCashFlow", "Caixa Líquido Atividades de Financiamento", 1),
        ("6.04", ("foreignExchangeRateWithoutCash", "exchangeVariationWithoutCash"), "Variação Cambial s/ Caixa e Equivalentes", 1),
        ("6.05", "increaseOrDecreaseInCash", "Aumento (Redução) de Caixa e Equivalentes", 1),
        ("6.05.01", "initialCashBalance", "Saldo Inicial de Caixa e Equivalentes", 2),
        ("6.05.02", "finalCashBalance", "Saldo Final de Caixa e Equivalentes", 2),
    ],
}
STMT_ENDPOINT = {"DRE": "income-statement", "BPA": "balance-sheet", "BPP": "balance-sheet", "DFC_MI": "cash-flow"}
# Fields that must be filled in the newest period for brapi's answer to count (banks / insurers leave them null).
REQUIRED = {"DRE": ("totalRevenue", "ebit", "netIncome"), "BPA": ("totalAssets", "totalCurrentAssets"),
            "BPP": ("currentLiabilities", "shareholdersEquity"), "DFC_MI": ("operatingCashFlow",)}


def _field(row: dict, field):
    for f in (field if isinstance(field, tuple) else (field,)):
        v = _f(row.get(f))
        if v is not None:
            return v
    return None


def _col_key(end: str, quarterly: bool) -> str:
    if quarterly:
        return f"{int(end[5:7]) // 3}T{end[2:4]}||{end}"
    return f"FY {end[:4]}||{end}"


def statement_rows(stmt: str, periods: list[dict], quarterly: bool, n: int, depth: int = 3) -> dict:
    """brapi v2 statement rows (newest first) -> the /api/fin shape: columns + rows {code, label, depth, values}."""
    rows_in = sorted((r for r in periods if isinstance(r, dict) and r.get("endDate")),
                     key=lambda r: (str(r["endDate"])[:10], r.get("consolidationType") == "consolidated"), reverse=True)
    by_end: dict[str, dict] = {}
    for r in rows_in:  # one row per period end, consolidated first
        by_end.setdefault(str(r["endDate"])[:10], r)
    ends = list(by_end)[:n]
    cols = [_col_key(e, quarterly) for e in ends]
    out = []
    for code, field, label, d in LAYOUT[stmt]:
        if d > depth:
            continue
        vals = {c: (_field(by_end[e], field) if field else None) for c, e in zip(cols, ends)}
        if field and all(v is None for v in vals.values()):
            continue
        row = {"code": code, "label": label, "depth": d, "values": vals,
               "field": "|".join(field) if isinstance(field, tuple) else field}
        if code.startswith("3.99"):
            row["unit"] = "eps"
        out.append(row)
    # A heading (no field) stays only above a line that has values.
    codes = [r["code"] for r in out if r["field"]]
    out = [r for r in out if r["field"] or any(c.startswith(r["code"] + ".") for c in codes)]
    return {"columns": cols, "rows": out, "consolidation": {c: by_end[e].get("consolidationType") for c, e in zip(cols, ends)}}


def _security_row(ticker: str) -> dict:
    sec = store.one("SELECT ticker, name, cnpj, cd_cvm FROM security WHERE ticker=?", (ticker,))
    return dict(sec) if sec else {"ticker": ticker, "name": None}


def brapi_statement(ticker: str, q: dict) -> dict:
    stmt = (q.get("stmt") or "DRE").upper()
    stmt = "DFC_MI" if stmt == "DFC" else stmt
    if stmt not in LAYOUT:
        raise ValueError(f"stmt ∈ {sorted(LAYOUT)} (DVA: /api/company/v2/value-added)")
    doc = (q.get("doc") or "DFP").upper()
    quarterly = doc == "ITR"
    n = max(1, min(20, int(q.get("n") or (6 if quarterly else 4))))
    depth = int(q.get("depth") or 3)
    res = bs.stock(STMT_ENDPOINT[stmt], [ticker], "quarterly" if quarterly else "annual",
                   q.get("startDate"), q.get("endDate"), force=q.get("refresh") == "1")
    rec = res["records"].get(ticker)
    if not rec or not isinstance(rec.get("data"), list) or not rec["data"]:
        det = "; ".join(res["errors"]) or "sem demonstrações / no statements"
        raise SourceError(SOURCE, det)
    body = statement_rows(stmt, rec["data"], quarterly, n, depth)
    newest = body["columns"][0] if body["columns"] else None
    sec = _security_row(ticker)
    return {"security": sec, "doc": doc, "stmt": stmt, "year": int(newest.split("|")[2][:4]) if newest else None,
            "dt_refer": newest.split("|")[2] if newest else None, "versao": None, "escala": "UNIDADE", "moeda": "REAL",
            "available_at": None, "multi": True, "restated": False, **body,
            "meta": {"fetched_at": rec["ingested_at"], "source": SOURCE}, "source": SOURCE,
            "ingested_at": rec["ingested_at"], "stale": rec["stale"],
            "_newest": body["rows"] and {r["field"]: r["values"].get(newest) for r in body["rows"] if r["field"]},
            "notes": ["Demonstrações consolidadas da brapi v2 (a partir dos arquivos entregues à CVM), dispostas com "
                      "códigos no estilo do plano de contas CVM. Sem data de recebimento nem versão por período: "
                      "para ponto no tempo use 'Como arquivado' ou um ano (CVM)."]}


def _usable_statement(stmt: str):
    stmt = "DFC_MI" if stmt == "DFC" else stmt

    def ok(d: dict) -> bool:
        newest = d.get("_newest") or {}
        return all(newest.get(f) is not None for f in REQUIRED.get(stmt, ()))
    return ok


def h_statements(q, ticker):
    """GET /api/company/statements/<ticker>?stmt=DRE|BPA|BPP|DFC_MI&doc=DFP|ITR&n=&depth=: FIN's current page, brapi
    first, CVM (/api/fin) after. Past years (year=) and the as-filed view (view=filed) are CVM only (point in time)."""
    t = ticker.upper()
    stmt = (q.get("stmt") or "DRE").upper()

    from . import app  # lazy: app imports this module's routes
    fin_q = {k: v for k, v in q.items() if k not in ("startDate", "endDate", "refresh")}
    if not _B3.match(t) or stmt in ("RAT", "KEY"):
        return app.h_fin(fin_q, t)  # US (SEC) and CVM-code ratio pages: their own source, unchanged

    def cvm():
        d = app.h_fin(fin_q, t)
        return {**d, "source": "CVM", "ingested_at": (d.get("meta") or {}).get("fetched_at")}
    if q.get("year") or q.get("view") == "filed":  # point in time: what CVM had received, version by version
        return {**cvm(), "pit": True}
    out = brapifirst.prefer(lambda: brapi_statement(t, q), cvm, what=f"{t} {stmt}", usable=_usable_statement(stmt))
    out.pop("_newest", None)
    return out


# ------------------------------------------------------------------ shareholders (HDS shape)

def _foreign(h: dict) -> bool:
    nat = (h.get("nationality") or "").strip().lower()
    return h.get("kind") == "foreign" or bool(nat and nat not in ("brasil", "brasileira", "brasileiro", "brazil"))


def _holder_row(h: dict, depth: int, parent) -> dict:
    return {"id": h.get("id") or h.get("name"), "parent": parent, "name": h.get("name") or "?", "kind": "holder",
            "holder_kind": h.get("kind"), "person": "PF" if h.get("kind") == "person" else "PJ",
            "cnpj": h.get("cnpj"), "symbol": h.get("symbol"),
            "on_qty": _f(h.get("commonShares")), "on_pct": _pct(h.get("commonPercent")),
            "pn_qty": _f(h.get("preferredShares")), "pn_pct": _pct(h.get("preferredPercent")),
            "total_qty": _f(h.get("totalShares")), "total_pct": _pct(h.get("totalPercent")),
            "controller": bool(h.get("isController")), "agreement": bool(h.get("inShareholderAgreement")),
            "foreign": _foreign(h), "nationality": h.get("nationality"), "updated": h.get("date"), "depth": depth}


def shareholder_tree(data: dict) -> list[dict]:
    """brapi v2 shareholders data -> HDS rows in tree order: direct holders (largest first) each followed by its own
    holders from `chain` (holders of holders), then "Outros" and "Ações Tesouraria"."""
    owners: dict[str, list[dict]] = {}
    for c in data.get("chain") or []:
        owned = (c.get("owned") or {}).get("id")
        if owned and c.get("owner"):
            owners.setdefault(owned, []).append(c["owner"])
    out: list[dict] = []

    def walk(h: dict, depth: int, parent, seen: frozenset):
        row = _holder_row(h, depth, parent)
        kids = sorted(owners.get(row["id"], []), key=lambda x: -(_f(x.get("totalPercent")) or 0))
        row["children"] = len(kids)
        out.append(row)
        for k in kids:
            if k.get("id") not in seen:  # a cross-holding cycle must not loop
                walk(k, depth + 1, row["id"], seen | {k.get("id")})
    for h in sorted(data.get("shareholders") or [], key=lambda x: -(_f(x.get("totalPercent")) or 0)):
        walk(h, 0, None, frozenset({h.get("id")}))
    for key, name, kind in (("others", "Outros", "others"), ("treasury", "Ações Tesouraria", "treasury")):
        x = data.get(key) or {}
        if _f(x.get("totalShares")):
            out.append({**_holder_row({**x, "name": name}, 0, None), "id": key, "kind": kind, "person": None,
                        "holder_kind": None, "foreign": False, "children": 0})
    return out


def shareholder_summary(rows: list[dict], data: dict) -> dict:
    top = [r for r in rows if r["depth"] == 0]
    ctrl = [r for r in top if r["controller"]]
    s = lambda xs, k: sum(r[k] for r in xs if r[k] is not None) if any(r[k] is not None for r in xs) else None
    tr = data.get("treasury") or {}
    ff = data.get("freeFloat") or {}
    hc = data.get("holderCounts") or {}
    out = {"holders": sum(1 for r in top if r["kind"] == "holder"), "controllers": len(ctrl),
           "controllers_on_pct": s(ctrl, "on_pct"), "controllers_pn_pct": s(ctrl, "pn_pct"),
           "controllers_total_pct": s(ctrl, "total_pct"),
           "treasury_total_qty": _f(tr.get("totalShares")), "treasury_total_pct": _pct(tr.get("totalPercent"))}
    if ff:
        out["free_float"] = {"on_qty": _f(ff.get("commonShares")), "on_pct": _pct(ff.get("commonPercent")),
                             "pn_qty": _f(ff.get("preferredShares")), "pn_pct": _pct(ff.get("preferredPercent")),
                             "total_qty": _f(ff.get("totalShares")), "total_pct": _pct(ff.get("totalPercent")),
                             "holders_pf": _f(hc.get("individuals")), "holders_pj": _f(hc.get("companies")),
                             "holders_institutional": _f(hc.get("institutions")), "last_meeting": None}
    on = s(top, "on_qty")
    pn = s(top, "pn_qty")
    if on is not None or pn is not None:  # every class split among holders + others + treasury = shares issued
        out["capital"] = {"type": "Soma das posições do FRE (calculado)", "on": on, "pn": pn,
                          "total": (on or 0) + (pn or 0), "approved": None, "computed": True}
    return out


def br_shareholders(ticker: str) -> dict:
    """HDS answer for a B3 ticker from brapi v2 /stocks/shareholders (same keys as holders.br_holders)."""
    from . import holders  # lazy: holders imports this module lazily too
    t = ticker.upper()
    res = bs.shareholders([t])
    rec = res["records"].get(t)
    data = (rec or {}).get("data")
    if not isinstance(data, dict) or not data.get("shareholders"):
        raise SourceError(SOURCE, "; ".join(res["errors"]) or f"sem posição acionária para {t} / no shareholder data for {t}")
    rows = shareholder_tree(data)
    fl = data.get("filing") or {}
    sec = _security_row(t)
    notes = ["Posição acionária do Formulário de Referência (item 15) entregue à CVM, lida pela brapi v2: controladores e "
             "titulares de 5% ou mais de uma espécie; 'Outros' = demais acionistas. Percentuais sobre o total de cada "
             "espécie. Cadeia completa = quem detém os acionistas, até onde o formulário informa.",
             "Capital = soma das posições do formulário (calculado aqui), não o capital integralizado do item 17."]
    if data.get("ultimateControllers"):
        notes.append("Controle final: " + ", ".join(u.get("name") or "?" for u in data["ultimateControllers"]) + ".")
    return {"ticker": t, "market": "BR", "name": sec.get("name") or data.get("companyName"),
            "cnpj": data.get("cnpj") or sec.get("cnpj"), "share_class": holders.share_class(t), "source": FRE_SOURCE,
            "ingested_at": rec["ingested_at"], "stale": rec["stale"], "year": fl.get("archiveYear"),
            "dt_refer": fl.get("referenceDate"), "version": fl.get("version"), "doc_id": None,
            "received": fl.get("filedAt"), "link": fl.get("sourceUrl"), "versions": [],
            "company_name": data.get("companyName"), "rows": rows, "summary": shareholder_summary(rows, data),
            "ultimate_controllers": data.get("ultimateControllers") or [], "stakes": data.get("stakes") or [],
            "notes": notes, "errors": res["errors"]}


# ------------------------------------------------------------------ control summary (one company / the portfolio)

_STATE = re.compile(r"\b(uni[aã]o federal|governo|estado d[eoa]|munic[ií]pio|prefeitura|bndes|bndespar|tesouro nacional)\b", re.I)


def control_of(h: dict) -> dict:
    """Who controls a company, from an HDS answer (brapi or CVM FRE): controllers, their voting / total stake,
    free float and the control type (state, foreign, person/family, company, fund, dispersed)."""
    top = [r for r in h.get("rows") or [] if r.get("depth") == 0 and r.get("kind") == "holder"]
    ctrl = [r for r in top if r.get("controller")]
    ult = h.get("ultimate_controllers") or []
    kinds = {u.get("kind") for u in ult} | {r.get("holder_kind") for r in ctrl}
    names = " ".join([r.get("name") or "" for r in ctrl] + [u.get("name") or "" for u in ult])
    if not ctrl:
        ctype = "dispersed"
    elif "government" in kinds or _STATE.search(names):
        ctype = "state"
    elif ctrl and all(r.get("foreign") for r in ctrl):
        ctype = "foreign"
    elif "person" in kinds or any(r.get("person") == "PF" for r in ctrl):
        ctype = "person"
    elif "fund" in kinds:
        ctype = "fund"
    else:
        ctype = "company"
    s = h.get("summary") or {}
    ff = s.get("free_float") or {}
    return {"ticker": h.get("ticker"), "name": h.get("name"), "control_type": ctype,
            "controllers": [r.get("name") for r in ctrl], "ultimate": [u.get("name") for u in ult],
            "controllers_on_pct": s.get("controllers_on_pct"), "controllers_total_pct": s.get("controllers_total_pct"),
            "free_float_pct": ff.get("total_pct"), "free_float_on_pct": ff.get("on_pct"),
            "largest": max(top, key=lambda r: r.get("total_pct") or 0).get("name") if top else None,
            "largest_pct": max((r.get("total_pct") or 0 for r in top), default=None) if top else None,
            "agreement": any(r.get("agreement") for r in ctrl),
            "state_heuristic": h.get("source", "").startswith("CVM") and ctype == "state",
            "source": h.get("source"), "source_used": h.get("source_used"), "brapi_error": h.get("brapi_error"),
            "as_of": h.get("dt_refer"), "received": h.get("received")}


CONTROL_TYPES = {"state": ("Estatal", "State"), "foreign": ("Estrangeiro", "Foreign"),
                 "person": ("Pessoa física / família", "Individual / family"), "company": ("Empresa", "Company"),
                 "fund": ("Fundo", "Fund"), "dispersed": ("Sem controlador (difuso)", "No controller (dispersed)")}


def h_control(q):
    """GET /api/company/control?tickers=…|scope=portfolio: control summary per company (brapi first, CVM FRE after),
    plus the portfolio weight under each control type."""
    from . import holders
    ts, book = _tickers(q, max_n=40)
    rows, errors = [], {}
    for t in ts:
        try:
            rows.append(control_of(holders.holders(t)))
        except Exception as e:  # noqa: BLE001 — one company without a FRE must not take the table down
            errors[t] = str(e)
    if not rows:
        raise LookupError("nenhum acionista encontrado / no shareholder data: " + "; ".join(f"{k}: {v}" for k, v in errors.items()))
    by_type = {}
    for r in rows:
        r["weight"] = book["weights"].get(r["ticker"]) if book else None
        b = by_type.setdefault(r["control_type"], {"type": r["control_type"], "pt": CONTROL_TYPES[r["control_type"]][0],
                                                   "en": CONTROL_TYPES[r["control_type"]][1], "count": 0, "weight": 0.0})
        b["count"] += 1
        b["weight"] += r["weight"] or 0.0
    if book:
        rows.sort(key=lambda r: -(r["weight"] or 0))
    return {"rows": rows, "by_type": sorted(by_type.values(), key=lambda b: (-b["weight"], -b["count"])),
            "errors": errors, "source": FRE_SOURCE, "generated_at": now_iso(), **_scope(book)}


# ------------------------------------------------------------------ fundamentals table

FUND_COLS = ("price", "market_cap", "pe", "pvp", "ev_ebitda", "dy", "roe", "roic", "net_margin", "ebitda_margin",
             "net_debt_ebitda")
EXTRA = {"beta": ("defaultKeyStatistics", "beta"), "debt_to_equity": ("financialData", "debtToEquity"),
         "current_ratio": ("financialData", "currentRatio"), "revenue_growth": ("financialData", "revenueGrowth"),
         "earnings_growth": ("financialData", "earningsGrowth")}
MULTIPLES = ("pe", "pvp", "ev_ebitda")


def h_fundamentals(q):
    """GET /api/company/fundamentals?tickers=…|scope=portfolio: COMP's metrics per company (brapi v2 statistics /
    financial-data, v1 after) + beta, leverage, liquidity, growth; for the portfolio the weighted aggregate
    (multiples as weighted harmonic means over positive values, the rest weighted means over the weights that have
    a value — the covered weight is reported per column)."""
    from . import comps
    ts, book = _tickers(q, max_n=60)
    res = comps.brapi_pro.fundamentals(ts, force=q.get("refresh") == "1")
    rows = []
    for t in ts:
        rec = res["records"].get(t)
        if not rec:
            continue
        m = comps.metrics(rec)
        d = rec.get("data") or {}
        row = {"ticker": t, "name": m.get("name"), "sector": m.get("sector"), **{k: m.get(k) for k in FUND_COLS},
               **{k: _f((d.get(mod) or {}).get(f)) for k, (mod, f) in EXTRA.items()},
               "statement_date": m.get("statement_date"), "api": rec.get("api"), "source": rec.get("source"),
               "ingested_at": rec.get("ingested_at"), "stale": rec.get("stale"),
               "weight": book["weights"].get(t) if book else None}
        rows.append(row)
    if not rows:
        det = "; ".join(res["errors"]) or "sem dados"
        raise LookupError(f"brapi sem fundamentos para {', '.join(ts)} ({det}) / brapi has no fundamentals ({det})")
    agg = None
    if book:
        agg = {}
        for k in (*FUND_COLS, *EXTRA):
            if k in ("price",):
                continue
            pts = [(r["weight"], r[k]) for r in rows if r["weight"] and r[k] is not None]
            if k in MULTIPLES:
                pts = [(w, x) for w, x in pts if x > 0]
                sw = sum(w for w, _ in pts)
                agg[k] = {"value": sw / sum(w / x for w, x in pts) if pts else None, "covered": sw, "how": "harmonic"}
            elif k == "market_cap":
                continue
            else:
                sw = sum(w for w, _ in pts)
                agg[k] = {"value": sum(w * x for w, x in pts) / sw if sw else None, "covered": sw, "how": "mean"}
        rows.sort(key=lambda r: -(r["weight"] or 0))
    ing = [r["ingested_at"] for r in rows if r.get("ingested_at")]
    return {"rows": rows, "aggregate": agg, "missing": [t for t in ts if t not in res["records"]], "errors": res["errors"],
            "v2_error": res.get("v2_error"), "source": res.get("source"), "ingested_at": min(ing) if ing else None,
            "stale": any(r.get("stale") for r in rows), **_scope(book)}


# ------------------------------------------------------------------ revenue sources

def _latest_year(r: dict) -> dict | None:
    ys = [y for y in r.get("years") or [] if y.get("activities")]
    return max(ys, key=lambda y: y.get("fiscalYear") or 0) if ys else None


def h_revenue(q):
    """GET /api/revenue-sources?symbols=…|cnpjs=…|scope=portfolio&startYear=&endYear=&period=annual|quarterly."""
    if _portfolio_q(q, "symbols"):
        ts, book = _tickers(q, "symbols")
        cn = []
    else:
        ts, book = bs.symbols_of(q.get("symbols") or q.get("tickers") or ""), None
        cn = q.get("cnpjs") or ""
    res = bs.revenue_sources(ts, cn, q.get("startYear"), q.get("endYear"), q.get("period"), force=q.get("refresh") == "1")
    if book:
        for r in res["results"]:
            r["weight"] = book["weights"].get((r.get("requestedSymbol") or "").upper())
    return {**res, **_scope(book)}


def h_revenue_compare(q):
    """GET /api/revenue-sources/compare?activity=&startYear=&endYear=: every issuer with revenue in an activity."""
    d = bs.revenue_compare(q.get("activity"), q.get("startYear"), q.get("endYear"), force=q.get("refresh") == "1")
    return {**(d["data"] or {}), "source": d["source"], "ingested_at": d["ingested_at"], "stale": d["stale"]}


def h_revenue_activities(q):
    """GET /api/revenue-sources/activities[?activity=]: the activity tree (public, no token)."""
    d = bs.revenue_activities(q.get("activity"), force=q.get("refresh") == "1")
    return {**(d["data"] or {}), "source": d["source"], "ingested_at": d["ingested_at"], "stale": d["stale"]}


def activity_level(code: str, level: int) -> str:
    return ".".join(code.split(".")[:level]) if level > 0 else code


def portfolio_exposure(results: list[dict], weights: dict[str, float], level: int = 0, labels: dict | None = None) -> dict:
    """Σ weight × the company's revenue share by activity (latest fiscal year with segments; a fund's lookThrough
    weights when brapi has its CVM portfolio). Weights not covered by any revenue split stay out (`uncovered`)."""
    labels = dict(labels or {})
    acts: dict[str, dict] = {}
    covered, per = 0.0, []
    seen = set()
    for r in results:
        t = (r.get("requestedSymbol") or "").upper()
        w = weights.get(t)
        if not w or t in seen:
            continue
        seen.add(t)
        y = _latest_year(r)
        lt = r.get("lookThrough") or {}
        if y:
            split = [(a["activity"], a.get("activityLabel"), _f(a.get("share"))) for a in y["activities"]]
            basis = {"kind": "segments", "year": y.get("fiscalYear"), "status": y.get("status")}
        elif lt.get("activities"):
            cov = _f(lt.get("coverage")) or 0
            split = [(a["activity"], a.get("activityLabel"), _f(a.get("weight"))) for a in lt["activities"]]
            basis = {"kind": "look_through", "date": lt.get("referenceDate"), "coverage": cov}
        else:
            per.append({"ticker": t, "weight": w, "covered": False, "name": r.get("name")})
            continue
        tot = sum(s for *_, s in split if s) or 0
        if tot <= 0:
            per.append({"ticker": t, "weight": w, "covered": False, "name": r.get("name")})
            continue
        # Segment shares are renormalised to 1; a look-through split sums to the fund's coverage, and only that
        # part of its weight is explained.
        used = w * (tot if basis["kind"] == "look_through" else 1.0)
        covered += used
        mine = []
        for code, label, s in split:
            if not s:
                continue
            key = activity_level(code, level)
            labels.setdefault(code, label)
            share = s / tot if basis["kind"] == "segments" else s
            a = acts.setdefault(key, {"activity": key, "weight": 0.0, "holdings": {}})
            a["weight"] += w * share
            a["holdings"][t] = a["holdings"].get(t, 0.0) + w * share
            mine.append({"activity": code, "share": share})
        per.append({"ticker": t, "weight": w, "covered": True, "name": r.get("name"), "basis": basis, "split": mine})
    out = []
    for a in sorted(acts.values(), key=lambda a: -a["weight"]):
        out.append({"activity": a["activity"], "label": labels.get(a["activity"]) or a["activity"], "weight": a["weight"],
                    "holdings": [{"ticker": t, "weight": x} for t, x in sorted(a["holdings"].items(), key=lambda kv: -kv[1])]})
    tw = sum(weights.values()) or 0
    return {"activities": out, "covered_weight": covered, "uncovered_weight": max(0.0, tw - covered), "holdings": per}


def h_revenue_exposure(q):
    """GET /api/revenue-sources/exposure?level=0|1|2: the LEDGER portfolio's economic exposure by activity."""
    level = int(q.get("level") or 0)
    if not 0 <= level <= 4:
        raise ValueError("level entre 0 (atividade completa) e 4 / level between 0 (full activity) and 4")
    ts, book = _tickers({**q, "scope": "portfolio"}, "symbols")
    res = bs.revenue_sources(ts, (), None, None, None, force=q.get("refresh") == "1")
    labels, warn = {}, None
    try:
        acts = bs.revenue_activities().get("data") or {}
        labels = {a["code"]: a.get("label") for a in acts.get("activities") or []}
    except Exception as e:  # noqa: BLE001 — without the list the codes show instead of the labels
        warn = str(e)
    exp = portfolio_exposure(res["results"], book["weights"], level, labels)
    return {**exp, "level": level, "missing": res["missing"], "errors": res["errors"] + ([warn] if warn else []),
            "source": SOURCE, "ingested_at": res["ingested_at"], "stale": res["stale"], **_scope(book),
            "notes": ["Exposição econômica = Σ peso na carteira × parte de cada atividade na soma dos segmentos do "
                      "último exercício (brapi v2 fontes de receita). A soma dos segmentos pode incluir vendas entre "
                      "segmentos. Fundos: a exposição pela carteira mais recente informada à CVM (lookThrough), "
                      "só a parte coberta. Pesos = carteira do LEDGER pelo último fechamento (como EXPO)."]}


# ------------------------------------------------------------------ ownership network

def h_network(q):
    """GET /api/company/ownership-network?symbol=&depth=&minPercent=&includePersons=&listedOnly=&limit=."""
    d = bs.ownership_network(force=q.get("refresh") == "1", symbol=q.get("symbol") or q.get("ticker"),
                             depth=q.get("depth"), min_percent=q.get("minPercent"),
                             include_persons=q.get("includePersons"), listed_only=q.get("listedOnly"), limit=q.get("limit"))
    data = d["data"] or {}
    return {**data, "source": d["source"], "ingested_at": d["ingested_at"], "stale": d["stale"],
            "stale_error": d.get("stale_error")}


ROUTES_GET = [
    (r"^/api/company/v2/(profile|statistics|financial-data|balance-sheet|income-statement|cash-flow|value-added|shareholders)$", h_v2),
    (r"^/api/company/statements/([A-Za-z0-9.]+)$", h_statements),
    (r"^/api/company/control$", h_control),
    (r"^/api/company/fundamentals$", h_fundamentals),
    (r"^/api/company/ownership-network$", h_network),
    (r"^/api/revenue-sources$", h_revenue),
    (r"^/api/revenue-sources/compare$", h_revenue_compare),
    (r"^/api/revenue-sources/activities$", h_revenue_activities),
    (r"^/api/revenue-sources/exposure$", h_revenue_exposure),
]
