"""Banco Central do Brasil SGS time series (open data, no key)."""

import math
import time
from datetime import date, datetime, timedelta

from .. import store
from ..kvcache import cached
from ..net import SourceError, get_json, now_iso

SOURCE = "BCB SGS"
TTL = 6 * 3600

# code -> (label, unit, frequency)
CATALOG = {
    "432": ("Selic meta", "% a.a.", "D"),
    "11": ("Selic diária", "% a.d.", "D"),
    "1178": ("Selic diária anualizada (252)", "% a.a.", "D"),
    "4389": ("CDI anualizado (252)", "% a.a.", "D"),
    "433": ("IPCA mensal", "% a.m.", "M"),
    "13522": ("IPCA 12 meses", "%", "M"),
    "189": ("IGP-M mensal", "% a.m.", "M"),
    "1": ("Dólar PTAX venda", "R$/US$", "D"),
    "21619": ("Euro PTAX venda", "R$/€", "D"),
    "13621": ("Reservas internacionais", "US$ mi", "D"),
    "24363": ("IBC-Br", "índice", "M"),
    # ECON BR panel
    "24364": ("IBC-Br dessazonalizado", "índice", "M"),
    "4380": ("PIB mensal (valores correntes)", "R$ mi", "M"),
    "7326": ("PIB — variação real anual", "%", "A"),
    "11428": ("IPCA itens livres", "% a.m.", "M"),
    "4449": ("IPCA preços monitorados", "% a.m.", "M"),
    "10844": ("IPCA serviços", "% a.m.", "M"),
    "4466": ("IPCA núcleo médias aparadas c/ suavização", "% a.m.", "M"),
    "188": ("INPC mensal", "% a.m.", "M"),
    "190": ("IGP-DI mensal", "% a.m.", "M"),
    "7478": ("IPCA-15 mensal", "% a.m.", "M"),  # CAL
    "4189": ("Selic efetiva no mês (anualizada 252)", "% a.a.", "M"),
    "256": ("TJLP", "% a.a.", "M"),
    "20714": ("Taxa média de juros do crédito — total", "% a.a.", "M"),
    "20539": ("Saldo da carteira de crédito — total", "R$ mi", "M"),
    "21082": ("Inadimplência da carteira de crédito — total", "%", "M"),
    "24369": ("Taxa de desocupação (PNAD Contínua)", "%", "M"),
    "22707": ("Balança comercial (BP) — saldo mensal", "US$ mi", "M"),
    "22701": ("Transações correntes — saldo mensal", "US$ mi", "M"),
    "23079": ("Transações correntes 12 meses", "% PIB", "M"),
    "22885": ("Investimento direto no país — mensal", "US$ mi", "M"),
    "4513": ("Dívida líquida do setor público", "% PIB", "M"),
    "13762": ("Dívida bruta do governo geral", "% PIB", "M"),
    "5793": ("NFSP primário 12 meses (+ = déficit)", "% PIB", "M"),
    "5727": ("NFSP nominal 12 meses (+ = déficit)", "% PIB", "M"),
}

MACRO_BR = ["432", "4389", "13522", "433", "189", "1", "21619", "13621", "24363"]


def _br(d: date) -> str:
    return d.strftime("%d/%m/%Y")



def daily_asof(code: str, asof: str) -> tuple[str, float] | None:
    """Latest known daily observation within a week of a historical date."""
    end = date.fromisoformat(asof)
    start = end - timedelta(days=7)

    def fetch():
        url = (f"https://api.bcb.gov.br/dados/serie/bcdata.sgs.{code}/dados?formato=json"
               f"&dataInicial={_br(start)}&dataFinal={_br(end)}")
        try:
            observations = []
            for row in get_json(url, SOURCE, timeout=15):
                day = datetime.strptime(row["data"], "%d/%m/%Y").date()
                value = float(row["valor"])
                if start <= day <= end and math.isfinite(value):
                    observations.append((day.isoformat(), value))
            return max(observations, default=None)
        except (TypeError, KeyError, ValueError):
            raise SourceError(SOURCE, "formato SGS inválido / invalid SGS format") from None

    row, _, _ = cached(f"sgs:asof:{code}:{asof}", TTL, fetch)
    return tuple(row) if row else None


def meta(code: str) -> tuple[str, str, str]:
    """(label, unit, frequency): catalogue entry, else the title seen in an ECON search (BCB open-data catalogue)."""
    if code in CATALOG:
        return CATALOG[code]
    title = store.kv_get(f"sgs-title:{code}")
    return (title or f"SGS {code}", "", "")


def _fetch(code: str, years: int, since: date | None = None) -> None:
    """Fetch the last `years` years, or only from `since` (incremental refresh; the stored window stays `years`)."""
    end = date.today()
    start = since or end - timedelta(days=365 * years)
    ingested = now_iso()
    out = []
    # SGS limits daily series to 10-year windows per request.
    while start < end:
        chunk_end = min(end, start + timedelta(days=365 * 10 - 1))
        url = (f"https://api.bcb.gov.br/dados/serie/bcdata.sgs.{code}/dados?formato=json"
               f"&dataInicial={_br(start)}&dataFinal={_br(chunk_end)}")
        data = get_json(url, SOURCE)
        for row in data:
            d, m, y = row["data"].split("/")
            try:
                v = float(row["valor"])
            except (TypeError, ValueError):
                v = None
            out.append((f"SGS:{code}", f"{y}-{m}-{d}", v, SOURCE, ingested))
        start = chunk_end + timedelta(days=1)
    conn = store.db()
    conn.executemany("INSERT OR REPLACE INTO macro_obs VALUES (?,?,?,?,?)", out)
    conn.commit()
    store.kv_set(f"sgs:{code}", f"{time.time()}|{ingested}|{years}")


def series(code: str, years: int = 5) -> dict:
    key = store.kv_get(f"sgs:{code}")  # "epoch|ingested|years fetched"
    stale = False
    error = None
    parts = key.split("|") if key else None
    # Refetch when old, or when a longer window is asked than was fetched (MACRO loads 2 years, SERIES 5Y more).
    fetched = int(parts[2]) if parts and len(parts) > 2 else 0
    if not parts or time.time() - float(parts[0]) > TTL or fetched < years:
        # The window is already held and only expired: refetch the recent tail (BCB answers a 10-year window in
        # up to ~30 s, a few months in well under a second). 100 days catch late monthly prints and revisions.
        last = store.one("SELECT max(date) AS d FROM macro_obs WHERE series=?", (f"SGS:{code}",))["d"] if fetched >= years else None
        try:
            if last:
                _fetch(code, fetched, since=date.fromisoformat(last) - timedelta(days=100))
            else:
                _fetch(code, years)
        except Exception as e:  # keep serving the cache when the provider fails
            error = str(e)
            stale = True
    key = store.kv_get(f"sgs:{code}")
    obs = store.rows("SELECT date, value FROM macro_obs WHERE series=? AND date>=? ORDER BY date",
                     (f"SGS:{code}", (date.today() - timedelta(days=365 * years)).isoformat()))
    label, unit, freq = meta(code)
    return {
        "id": f"SGS:{code}", "label": label, "unit": unit, "freq": freq, "obs": obs,
        "source": SOURCE, "url": f"https://www3.bcb.gov.br/sgspub/ (série {code})",
        "ingested_at": key.split("|")[1] if key else None, "stale": stale, "error": error,
    }


def market_series(code: str, years: int) -> dict:
    """Current observations for display. Explicit SGS/vintage reads stay on series()."""
    from .. import brapifirst
    from . import brapi_mfx

    def primary():
        slug, unit, frequency = brapi_mfx.SGS[code]
        catalog = brapi_mfx.request("macro/available")["results"]
        if not any((r["slug"], r["unit"], r["frequency"]) == (slug, unit, frequency) for r in catalog):
            raise brapifirst.BrapiUnusable("brapi: serie equivalente ausente do catalogo")
        today = date.today()
        start = (today - timedelta(days=365 * years)).isoformat()
        data = brapi_mfx.request("macro", symbols=slug, startDate=start, endDate=today.isoformat(),
                                 sortOrder="asc", limit=366 * years + 1)
        rows = next((r["observations"] for r in data["results"] if r["series"]["slug"] == slug), [])
        obs = sorted((r for r in rows if start <= r["date"] <= today.isoformat()
                      and isinstance(r["value"], (int, float)) and math.isfinite(r["value"])),
                     key=lambda r: r["date"])
        if not obs or data["stale"]:
            raise brapifirst.BrapiUnusable("brapi: historico macro indisponivel")
        label, unit, freq = meta(code)
        return {"id": f"SGS:{code}", "label": label, "unit": unit, "freq": freq, "obs": obs,
                "source": "brapi", "url": "https://brapi.dev/docs/macro",
                "ingested_at": data["ingested_at"], "stale": False, "error": None}

    if code not in brapi_mfx.SGS:
        return {**series(code, years), "source_used": SOURCE}
    return brapifirst.prefer(primary, lambda: series(code, years), what=f"SGS:{code}")
