"""Metadata of flow 3 (C08 round 2): LEDGER, PORT (positions), PERF and RISK. Personal data: usage.ai_class comes from
ai_exposure (these routes are personal) and the export note says so (meta.usage).

What every portfolio answer states (metadata.portfolio):
- base_currency: BRL. currencies: the currencies the positions are in.
- fx_basis: how other currencies were converted (LEDGER and RISK: PTAX sell, closing, the latest fixing on or before
  the date; the LEDGER MWR and income at each flow's date) or that they were not (PERF's TWR leaves non-BRL entries
  out).
- returns: which field is time-weighted (TWR: external flows excluded) and which is money-weighted (MWR, XIRR).
- external_flows: what counts as money in / out, never as return.
- valuation_date, missing_prices (a held position without a price), excluded (left out of the figures).
Same builder rules as meta.py: read the payload, return a new dict, lazy imports.
"""

from datetime import date

from . import meta

BASE_CURRENCY = "BRL"
LEDGER_KINDS = ("BUY", "SELL", "DIVIDEND", "JCP", "FEE", "DEPOSIT", "WITHDRAW", "SPLIT", "REVERSAL")  # = ledger.KINDS
PRICE_STALE_DAYS = meta.STALE_DAYS["B3"]
LEDGER_SOURCE = "PersonalBB LEDGER"


def _portfolio(currencies, fx_basis: str, returns: dict, flows: str, valuation_date, missing=(), excluded=()) -> dict:
    return {"base_currency": BASE_CURRENCY, "currencies": sorted({c for c in currencies if c}), "fx_basis": fx_basis,
            "returns": returns, "external_flows": flows, "valuation_date": valuation_date,
            "missing_prices": sorted(set(missing)), "excluded": sorted(set(excluded))}


def _old(dates: dict[str, str], today: date) -> list[str]:
    return sorted(f"{t} ({d})" for t, d in dates.items()
                  if d and (today - date.fromisoformat(str(d)[:10])).days > PRICE_STALE_DAYS)


def ledger(path: str, payload: dict, pattern: str, today: date | None = None) -> dict:
    today = today or date.today()
    pos = [p for p in payload.get("positions") or [] if type(p) is dict]
    held = [p for p in pos if abs(p.get("qty") or 0) > 1e-12]
    unpriced = [str(p.get("ticker")) for p in held if p.get("last") is None]
    last = {str(p.get("ticker")): p.get("last_date") for p in held if p.get("last_date")}
    curs = sorted({str(p.get("currency") or BASE_CURRENCY) for p in held} |
                  {str(c.get("currency") or BASE_CURRENCY) for c in payload.get("cash") or [] if type(c) is dict})
    notes, partial = [], []
    if unpriced:
        partial.append("sem preço (fora do valor de mercado): " + ", ".join(sorted(unpriced)))
    if payload.get("market_value") is None and payload.get("market_value_reason"):
        partial.append("valor de mercado em BRL indisponível: " + str(payload["market_value_reason"]))
    for k, label in (("income", "proventos em BRL"), ("mwr", "MWR")):
        if payload.get(f"{k}_reason"):
            notes.append(f"{label} indisponível: {payload[f'{k}_reason']}")
    fx_used = payload.get("fx") if type(payload.get("fx")) is dict else {}
    for c, x in sorted(fx_used.items()):
        if type(x) is dict:
            notes.append(f"{c} convertido a {x.get('rate')} ({x.get('source')}, {x.get('date')})")
    old = _old(last, today)
    stale = f"último preço com mais de {PRICE_STALE_DAYS} dias: {meta._join(old, 4)}" if old else None
    notes.append("MWR (XIRR): compras/vendas/proventos/taxas como fluxos do investidor + valor de mercado de hoje; "
                 "DEPOSIT/WITHDRAW são movimentação de caixa, não retorno")
    sources = [LEDGER_SOURCE] + sorted({str(p["price_source"]) for p in held if p.get("price_source")})
    asof = max(last.values()) if last else None
    return {**payload, "metadata": meta.base(
        currency=BASE_CURRENCY, unit="BRL (totais); posições na própria moeda", frequency=None, calendar=None,
        measure="level",
        adjustment={"value": "unadjusted", "note": "preço = último fechamento gravado (price_bar), sem ajuste"},
        transformation="none", asof=asof, ingested_at=None,
        stale=stale is not None, stale_reason=stale, partial=bool(partial), partial_reason="; ".join(partial) or None,
        missing_values=len(unpriced), missing_reason="posição sem preço (ausente, nunca 0)" if unpriced else None,
        usage=meta.usage(pattern, sources, (path,)), notes=notes,
        portfolio=_portfolio(curs, "PTAX venda (BCB, fechamento): valor de mercado à última cotação até a data do "
                                   "preço de cada posição; proventos e fluxos do MWR à cotação de cada data",
                             {"mwr": "MWR"}, "DEPOSIT/WITHDRAW: caixa da conta, fora do retorno", asof, unpriced),
        why={"frequency": "dados do usuário (não é série)",
             "calendar": "dados do usuário (não é série)", "asof": "nenhuma posição com preço",
             "published_at": "dados do usuário: sem publicação", "ingested_at": "lançamentos manuais (created_at por linha)"})}


def _perf_common(payload: dict, today: date, stats: bool) -> dict:
    if payload.get("empty"):
        return {"partial": "nenhum lançamento no LEDGER", "stale": None, "missing": 0, "asof": None, "notes": [],
                "unpriced": [], "excluded": []}
    errors = payload.get("errors") if type(payload.get("errors")) is dict else {}
    bench = str(payload.get("bench_id") or "")
    unpriced = sorted(t for t in errors if t != bench)
    excluded = [str(x) for x in payload.get("excluded") or []]
    partial, notes = [], []
    if unpriced:
        partial.append("sem histórico de preço (valorizada pelo último preço negociado): " + ", ".join(unpriced))
    if excluded:
        partial.append("lançamentos excluídos por modo ou PTAX indisponível: " + ", ".join(excluded))
    for cur, reason in sorted((payload.get("fx_errors") or {}).items()):
        partial.append(f"{cur}: {reason}")
    if bench and bench in errors:
        notes.append(f"benchmark {bench} indisponível: {errors[bench]}")
    mwr_why = (payload.get("metrics") or {}).get("mwr_reason") if type(payload.get("metrics")) is dict else None
    if mwr_why:
        notes.append(f"MWR indisponível: {mwr_why}")
    if payload.get("short"):
        partial.append("histórico curto (menos de 3 dias)")
    dates = payload.get("dates") or []
    asof = dates[-1] if dates else None
    port = payload.get("port") or []
    missing = sum(1 for v in port if v is None)
    stale = None
    if asof and (today - date.fromisoformat(asof)).days > PRICE_STALE_DAYS:
        stale = f"último dia útil avaliado em {asof}"
    mode = payload.get("mode")
    notes.append("TWR encadeia retornos diários com os fluxos externos no início do dia: aportes e retiradas não "
                 "contam como retorno" + (" (modo conta: DEPOSIT/WITHDRAW)" if mode == "conta" else
                                          " (modo carteira: cada compra é dinheiro novo)" if mode == "carteira" else ""))
    return {"partial": "; ".join(partial) or None, "stale": stale, "missing": missing, "asof": asof, "notes": notes,
            "unpriced": unpriced, "excluded": excluded}


def perf(path: str, payload: dict, pattern: str, today: date | None = None) -> dict:
    today = today or date.today()
    c = _perf_common(payload, today, pattern.endswith("stats$"))
    returns = {"metrics.twr": "TWR", "metrics.twr_ann": "TWR", "metrics.mwr": "MWR", "port": "TWR"}
    if pattern.endswith("stats$"):
        returns = {"port": "TWR", "summary.port": "TWR"}
    flows = ("DEPOSIT/WITHDRAW (modo conta) ou cada BUY (modo carteira): fluxos externos, fora do TWR; proventos e "
             "vendas ficam no caixa da carteira")
    return {**payload, "metadata": meta.base(
        currency=BASE_CURRENCY, unit="índice (1,0 no início do período)", frequency="D" if c["asof"] else None,
        calendar="B3", measure="index",
        adjustment={"value": "total_return", "note": "fechamentos sem ajuste por proventos; proventos entram como caixa (contados uma vez)"},
        transformation="rebase", asof=c["asof"], ingested_at=None,
        stale=c["stale"] is not None, stale_reason=c["stale"], partial=c["partial"] is not None, partial_reason=c["partial"],
        missing_values=c["missing"], missing_reason="índice sem valor no dia (base zero)" if c["missing"] else None,
        usage=meta.usage(pattern, [LEDGER_SOURCE], (path,)), notes=c["notes"],
        portfolio=_portfolio(payload.get("currencies", [BASE_CURRENCY]),
                             (payload.get("fx_basis") or "TWR: só lançamentos em BRL (os demais em excluded)") +
                             "; MWR: fluxos convertidos à PTAX de cada data",
                             returns, flows, c["asof"], c["unpriced"], c["excluded"]),
        why={"frequency": "sem dados", "asof": "sem lançamentos", "published_at": "dados do usuário: sem publicação",
             "ingested_at": "calculado a partir do LEDGER e dos preços gravados"})}


def risk(path: str, payload: dict, pattern: str, today: date | None = None) -> dict:
    today = today or date.today()
    pos = [p for p in payload.get("positions") or [] if type(p) is dict]
    unpriced = [str(t) for t in payload.get("unpriced") or []]
    errors = payload.get("errors") if type(payload.get("errors")) is dict else {}
    excluded = [str(t) for t in payload.get("excluded") or []]
    partial = []
    if payload.get("empty"):
        partial.append("nenhuma posição em BRL/USD no LEDGER")
    if unpriced:
        partial.append("sem preço: " + ", ".join(unpriced))
    if payload.get("short_history"):
        partial.append("histórico curto (fora do VaR, só no stress): " + ", ".join(map(str, payload["short_history"])))
    if excluded:
        partial.append("moedas sem conversão excluídas: " + ", ".join(excluded))
    errs = sorted(t for t in errors if t not in unpriced)
    if errs:
        partial.append("sem dados para " + ", ".join(errs))
    until = payload.get("until")
    old = _old({str(p.get("ticker")): p.get("price_date") for p in pos if p.get("price_date")}, today)
    stale = f"último preço com mais de {PRICE_STALE_DAYS} dias: {meta._join(old, 4)}" if old else None
    curs = {str(p.get("currency") or BASE_CURRENCY) for p in pos}
    fx = payload.get("fx_note") or ("sem posições em USD: nada a converter" if "USD" not in curs else "USD sem conversão")
    notes = ["VaR/ES sobre os pesos de hoje (simulação histórica e paramétrica); horizontes > 1 dia por √h"]
    return {**payload, "metadata": meta.base(
        currency=BASE_CURRENCY, unit="BRL (valores) e fração (VaR/ES/vol)", frequency="D" if until else None,
        calendar="B3", measure="level",
        adjustment={"value": "total_return", "note": "retornos de fechamentos ajustados por proventos (stats_api.closes)"},
        transformation="none", asof=until or payload.get("as_of"), ingested_at=None,
        stale=stale is not None, stale_reason=stale, partial=bool(partial), partial_reason="; ".join(partial) or None,
        missing_values=len(unpriced), missing_reason="posição sem preço (ausente, nunca 0)" if unpriced else None,
        usage=meta.usage(pattern, [LEDGER_SOURCE], (path,)), notes=notes,
        portfolio=_portfolio(curs | {BASE_CURRENCY}, fx, {}, "posições de hoje; caixa fora (% do valor investido)",
                             payload.get("as_of"), unpriced, excluded),
        why={"frequency": "sem dados", "asof": "sem posições", "published_at": "dados do usuário: sem publicação",
             "ingested_at": "calculado a partir do LEDGER e dos preços gravados"})}
