"""bcb.gov.br site APIs behind the Copom pages (public JSON, no key).

The yearly calendar of ordinary Copom meetings is published as a Comunicado ("Divulga o Calendário das
Reuniões Ordinárias do Copom para o ano de AAAA", normally by June of the year before). Its text also fixes
the times: the decision statement from 18:30 on the second day, the minutes on the following Tuesday at 08:00.
"""

import html
import re
import urllib.parse
from datetime import date

from ..net import get_json

SOURCE = "BCB"
SEARCH = "https://www.bcb.gov.br/api/search/app/normativos/buscanormativos"
TEXT = "https://www.bcb.gov.br/api/conteudo/app/normativos/exibeoutrasnormas"
STATEMENTS = "https://www.bcb.gov.br/api/servico/sitebcb/copom/comunicados"
URL = "https://www.bcb.gov.br/controleinflacao/copom"

MONTHS = {m: i + 1 for i, m in enumerate(("janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto",
                                          "setembro", "outubro", "novembro", "dezembro"))}
_M = "|".join(MONTHS)
# "27 e 28 de janeiro", "16 e 17 junho", "30 de abril e 1º de maio"
_PAIR = re.compile(rf"(\d{{1,2}})º?\s+(?:de\s+)?(?:({_M})\s+)?e\s+(\d{{1,2}})º?\s+(?:de\s+)?({_M})", re.I)


def _get(url: str):
    return get_json(url, SOURCE, timeout=60)


def plain(fragment: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", fragment or ""))).strip()


def calendar_notices(limit: int = 10) -> list[dict]:
    """Comunicados that publish a Copom calendar: [{number, year, published}], newest first."""
    q = urllib.parse.urlencode({"querytext": 'ContentType:normativo AND contentSource:normativos AND "calendário" AND Copom',
                                "rowlimit": limit, "startrow": 0, "sortlist": "Data1OWSDATE:descending", "refinementfilters": ""})
    out = []
    for r in _get(f"{SEARCH}?{q}").get("Rows") or []:
        subject = plain(r.get("AssuntoNormativoOWSMTXT") or "")
        m = re.search(r"Calendário das Reuniões Ordinárias.*?ano de (\d{4})", subject, re.I)
        if m and r.get("TipodoNormativoOWSCHCS") == "Comunicado" and r.get("CanceladoOWSBOOL") != "1":
            out.append({"number": str(int(float(r["NumeroOWSNMBR"]))), "year": int(m.group(1)), "published": (r.get("data") or "")[:10]})
    return out


def notice_text(number: str) -> str:
    c = _get(f"{TEXT}?{urllib.parse.urlencode({'p1': 'Comunicado', 'p2': number})}")["conteudo"]
    return plain(c[0].get("Texto") if c else "")


def parse_meetings(text: str, year: int) -> list[tuple[date, date]]:
    """(first day, decision day) of each meeting listed in a calendar Comunicado."""
    body = text.split("Datas das Reuniões", 1)[-1]
    out = []
    for d1, m1, d2, m2 in _PAIR.findall(body):
        mon2 = MONTHS[m2.lower()]
        mon1 = MONTHS[m1.lower()] if m1 else mon2
        out.append((date(year, mon1, int(d1)), date(year, mon2, int(d2))))
    return out


def statements(n: int = 12) -> list[dict]:
    """Latest Copom decision statements: [{meeting, date, title, selic}] (selic parsed from the title)."""
    rows = _get(f"{STATEMENTS}?quantidade={n}").get("conteudo") or []
    out = []
    for r in rows:
        title = plain(r.get("titulo") or "")
        m = re.search(r"(\d{1,2},\d{1,2})\s*%", title)
        out.append({"meeting": r.get("nro_reuniao"), "date": (r.get("dataReferencia") or "")[:10], "title": title,
                    "selic": float(m.group(1).replace(",", ".")) if m else None})
    return out
