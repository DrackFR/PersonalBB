"""Banco Central do Brasil SGS time series (open data, no key)."""

import time
from datetime import date, timedelta

from .. import store
from ..net import get_json, now_iso

SOURCE = "BCB SGS"
TTL = 6 * 3600

# code -> (label, unit, frequency)
CATALOG = {
    "432": ("Selic meta", "% a.a.", "D"),
    "11": ("Selic diária", "% a.d.", "D"),
    "4389": ("CDI anualizado (252)", "% a.a.", "D"),
    "433": ("IPCA mensal", "% a.m.", "M"),
    "13522": ("IPCA 12 meses", "%", "M"),
    "189": ("IGP-M mensal", "% a.m.", "M"),
    "1": ("Dólar PTAX venda", "R$/US$", "D"),
    "21619": ("Euro PTAX venda", "R$/€", "D"),
    "13621": ("Reservas internacionais", "US$ mi", "D"),
    "24363": ("IBC-Br", "índice", "M"),
}

MACRO_BR = ["432", "4389", "13522", "433", "189", "1", "21619", "13621", "24363"]


def _br(d: date) -> str:
    return d.strftime("%d/%m/%Y")


def _fetch(code: str, years: int) -> None:
    end = date.today()
    start = end - timedelta(days=365 * years)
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
    store.kv_set(f"sgs:{code}", f"{time.time()}|{ingested}")


def series(code: str, years: int = 5) -> dict:
    key = store.kv_get(f"sgs:{code}")
    stale = False
    error = None
    if not key or time.time() - float(key.split("|")[0]) > TTL:
        try:
            _fetch(code, years)
        except Exception as e:  # keep serving the cache when the provider fails
            error = str(e)
            stale = True
    key = store.kv_get(f"sgs:{code}")
    obs = store.rows("SELECT date, value FROM macro_obs WHERE series=? AND date>=? ORDER BY date",
                     (f"SGS:{code}", (date.today() - timedelta(days=365 * years)).isoformat()))
    label, unit, freq = CATALOG.get(code, (f"SGS {code}", "", ""))
    return {
        "id": f"SGS:{code}", "label": label, "unit": unit, "freq": freq, "obs": obs,
        "source": SOURCE, "url": f"https://www3.bcb.gov.br/sgspub/ (série {code})",
        "ingested_at": key.split("|")[1] if key else None, "stale": stale, "error": error,
    }
