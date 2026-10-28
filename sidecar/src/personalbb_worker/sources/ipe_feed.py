"""Market-wide filings feed from CVM IPE (all companies), used as the news panel.

Fatos relevantes are flagged as alerts. The yearly IPE ZIP is the same raw file
the DOCS function downloads, so this adds no extra provider traffic.
"""

import time
import zipfile
from datetime import date

from .. import store
from .cvm import BASE, SOURCE, _norm_cvm, _pick, _reader
from ..net import cached_file

_cache: dict = {"at": 0.0, "items": [], "meta": None}
TTL = 15 * 60


def feed(limit: int = 80) -> dict:
    if time.time() - _cache["at"] < TTL and _cache["items"]:
        return {"items": _cache["items"][:limit], "meta": _cache["meta"]}
    year = date.today().year
    path, meta = cached_file(f"{BASE}/DOC/IPE/DADOS/ipe_cia_aberta_{year}.zip", SOURCE,
                             f"ipe_cia_aberta_{year}.zip", 3600)
    tickers: dict[str, str] = {}
    for r in store.rows("SELECT cd_cvm, ticker FROM security WHERE cd_cvm IS NOT NULL ORDER BY length(ticker), ticker"):
        tickers.setdefault(r["cd_cvm"], r["ticker"])
    rows = []
    with zipfile.ZipFile(path) as z:
        member = next(n for n in z.namelist() if n.endswith(".csv"))
        with z.open(member) as fh:
            for r in _reader(fh):
                cd = _norm_cvm(_pick(r, "Codigo_CVM", "CD_CVM"))
                cat = _pick(r, "Categoria")
                rows.append({
                    "delivered": _pick(r, "Data_Entrega"), "protocol": _pick(r, "Protocolo_Entrega"),
                    "company": _pick(r, "Nome_Companhia"), "cd_cvm": cd, "ticker": tickers.get(cd),
                    "category": cat, "subject": _pick(r, "Assunto") or _pick(r, "Tipo") or cat,
                    "link": _pick(r, "Link_Download"), "alert": "Fato Relevante" in cat,
                })
    rows.sort(key=lambda x: (x["delivered"], x["protocol"]), reverse=True)
    _cache.update(at=time.time(), items=rows[:300], meta=meta)
    return {"items": rows[:limit], "meta": meta}
