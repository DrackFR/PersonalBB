"""IBGE release calendar (servicodados API v3; open, no key).

`data_divulgacao` is published in UTC: the usual 09:00 BRT releases appear as 12:00."""

import urllib.parse
from datetime import date, datetime

from ..net import get_json

SOURCE = "IBGE"
API = "https://servicodados.ibge.gov.br/api/v3/calendario/"
URL = "https://www.ibge.gov.br/calendario-indicadores-novoportal.html"


def _get(params: dict) -> dict:
    return get_json(f"{API}?{urllib.parse.urlencode(params)}", SOURCE)


def release(x: dict) -> dict:
    when = datetime.strptime(x["data_divulgacao"], "%d/%m/%Y %H:%M:%S")
    y, m = x.get("ano_referencia_inicio") or 0, x.get("mes_referencia_inicio") or 0
    return {"id": f"ibge:{x['id']}", "title": x.get("titulo") or "", "at": when.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "type_id": x.get("tipo_id"), "type": x.get("tipo"), "product": x.get("nome_produto") or "",
            "ref": f"{m:02d}/{y}" if y and m else (str(y) if y else None), "ref_year": y or None, "ref_month": m or None,
            "link": x.get("link") or None}


def releases(start: date, end: date) -> list[dict]:
    """Every scheduled release between two dates (both inclusive), oldest first."""
    out, page = [], 1
    while page and page <= 10:
        d = _get({"qtd": 500, "page": page, "de": start.strftime("%m-%d-%Y"), "ate": end.strftime("%m-%d-%Y")})
        out += [release(x) for x in d.get("items") or []]
        page = d.get("nextPage") if d.get("page", 1) < d.get("totalPages", 1) else None
    return sorted({r["id"]: r for r in out}.values(), key=lambda r: r["at"])
