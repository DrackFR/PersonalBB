"""Shared portfolio FX and reconciliation conventions."""

import math
from bisect import bisect_right
from datetime import date

BASE_CURRENCY = "BRL"
MAX_FX_CARRY_DAYS = 10


def fx_series_loader(currencies: set[str], since: str) -> dict:
    """Return currency -> (dates, rates), or an explicit error string per currency."""
    from . import fx, ledger

    years = min(30, max(1, (date.today() - date.fromisoformat(since[:10])).days // 365 + 2))
    out = {}
    for cur in sorted(currencies - {BASE_CURRENCY}):
        try:
            rows = {o["date"]: float(o["value"]) for o in fx.series("PTAX", cur, years)["obs"]
                    if isinstance(o.get("value"), (int, float)) and math.isfinite(o["value"]) and o["value"] > 0}
            out[cur] = (sorted(rows), rows) if rows else f"{ledger.FX_SOURCE} {cur}: sem cotações / no fixings"
        except Exception as e:  # retain the reason for this currency
            out[cur] = f"{ledger.FX_SOURCE} {cur}: {e}"
    return out


def fx_on(fx_cache: dict, currency: str, day: date, *, max_carry_days: int = MAX_FX_CARRY_DAYS) -> tuple[float, str, int] | None:
    if currency == BASE_CURRENCY:
        return 1.0, day.isoformat(), 0
    series = fx_cache.get(currency)
    if not isinstance(series, (tuple, list)) or len(series) != 2:
        return None
    dates, rates = series
    i = bisect_right(dates, day.isoformat()) - 1
    if i < 0:
        return None
    fixing = dates[i]
    age = (day - date.fromisoformat(fixing)).days
    if age < 0 or age > max_carry_days:
        return None
    rate = rates.get(fixing)
    if not isinstance(rate, (int, float)) or not math.isfinite(rate) or rate <= 0:
        return None
    return float(rate), fixing, age


def reconcile_notes(mode: str, currencies: list[str], *, has_cash: bool = True,
                    attr_mode: str | None = None, fx_carried_days: int = 0) -> list[dict]:
    cash_pt = "inclui caixa e proventos na data de caixa" if has_cash else "sem caixa informado"
    cash_en = "includes cash and proceeds on the cash date" if has_cash else "no cash reported"
    attr_pt = "com pesos históricos diários" if attr_mode == "historical_constituents" else "com índice reconstruído aproximado"
    attr_en = "with daily historical weights" if attr_mode == "historical_constituents" else "with an approximate reconstructed index"
    return [
        {"id": "positions", "pt": "PORT/HOME: valor atual ao último preço e PTAX; resultado não realizado contra custo médio.",
         "en": "PORT/HOME: current value at latest price and PTAX; unrealised gain against average cost."},
        {"id": "twr", "pt": f"PERF: TWR diário encadeado sem fluxos externos; {cash_pt}. Moedas: {', '.join(currencies)}; modo {mode}; {fx_carried_days} posições/caixas-dia com PTAX anterior.",
         "en": f"PERF: daily chain-linked TWR excludes external flows; {cash_en}. Currencies: {', '.join(currencies)}; mode {mode}; {fx_carried_days} position/cash-days use an earlier PTAX fixing."},
        {"id": "mwr", "pt": "LEDGER/PERF MWR: XIRR dos fluxos do investidor convertidos pela PTAX de cada fluxo.",
         "en": "LEDGER/PERF MWR: XIRR of investor flows converted at each flow's PTAX."},
        {"id": "attribution", "pt": f"ATTR: Brinson–Fachler das posições em BRL no início do dia, a fechamentos ajustados por proventos; exclui caixa, fluxos e movimento de execução no dia da operação; {attr_pt}.",
         "en": f"ATTR: Brinson–Fachler on start-of-day BRL holdings at dividend-adjusted closes; excludes cash, flows and the trade-day execution move; {attr_en}."},
    ]
