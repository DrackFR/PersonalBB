"""BCB Pix person-to-business (P2B) payments by the receiver's CNAE section, monthly, keyless (checked live 2026-12-03).

Olinda OData service Pix_DadosAbertos, function CnaePorteRecebedor(Database=@Database), through the existing client
sources/bcb_olinda.py. Each row is one combination of receiver section, company size, MEI flag, initiation form,
purpose and relation (naturezarel P2P / P2B / B2B / ...); qtlanliq = transactions, vllanliq = R$. The P2B rows are
summed per month and section client-side ($apply is ignored by the server). Traps checked live: the Database
parameter returns that month AND every later one, so each request also filters "AnoMes le <last>"; history starts
2020-11 (the launch of Pix); a month shows up a few days after it ends and keeps changing for a while, so the latest
month is provisional. Sections are coarse (G = all trade incl. vehicle repair, I = accommodation and food) and move
when receivers change CNAE or intermediary: section R, mostly betting operators (R$ 25-39 bi a month), fell ~90% in
2026-10 while K and M rose (seen live 2026-12-03). Licence: ODbL (dadosabertos.bcb.gov.br).

Cache: kv spend:pix:v1 holds the monthly sums. Every refresh (incremental over the last REFETCH_MONTHS months, or a
full re-read every FULL_EVERY, about 6 half-year requests a year of history) starts from the cached months and reads
chunks oldest first; a chunk with P2B months updates them, and an empty chunk is accepted when it already has cached
months (kept, so a range Olinda stops serving for good never freezes the history), when it precedes any month with
data (in this read or the cache), or when it is the one-month newest chunk [last..last]. Any other empty chunk
starting before the last complete month is a provider failure (SourceError, so kvcache serves the previous sums as
stale; on a first read nothing is stored) (_fetch).
"""

import json
import random
import re
import time
from datetime import date, timedelta

from .. import config, fixtures, net, store
from ..kvcache import cached
from ..net import SourceError
from . import bcb_olinda

SOURCE = "BCB Pix"
SERVICE = "Pix_DadosAbertos"
FUNCTION = "CnaePorteRecebedor(Database=@Database)"
ENDPOINT = "https://olinda.bcb.gov.br/olinda/servico/Pix_DadosAbertos/versao/v1/odata/CnaePorteRecebedor"
PAGE = "https://dadosabertos.bcb.gov.br/dataset/pix"
FIRST = "2020-11"
TTL = 12 * 3600
FULL_EVERY = 30 * 86400
REFETCH_MONTHS = 3
CHUNK_MONTHS = 6  # rows per request stay ~3,500 (a year was 5,754 rows / 641 kB in 2025)
MIN_GAP = 1.0
net.MIN_INTERVAL.setdefault(SOURCE, MIN_GAP)
KEY = "spend:pix:v1"
SECTIONS = {
    "A": ("Agropecuária", "Agriculture"),
    "B": ("Indústrias extrativas", "Mining and quarrying"),
    "C": ("Indústrias de transformação", "Manufacturing"),
    "D": ("Eletricidade e gás", "Electricity and gas"),
    "E": ("Água, esgoto e resíduos", "Water, sewage and waste"),
    "F": ("Construção", "Construction"),
    "G": ("Comércio (inclui reparação de veículos)", "Trade (incl. vehicle repair)"),
    "H": ("Transporte, armazenagem e correio", "Transport, storage and mail"),
    "I": ("Alojamento e alimentação", "Accommodation and food services"),
    "J": ("Informação e comunicação", "Information and communication"),
    "K": ("Atividades financeiras e seguros", "Finance and insurance"),
    "L": ("Atividades imobiliárias", "Real estate"),
    "M": ("Atividades profissionais, científicas e técnicas", "Professional, scientific and technical activities"),
    "N": ("Atividades administrativas e serviços complementares", "Administrative and support services"),
    "O": ("Administração pública", "Public administration"),
    "P": ("Educação", "Education"),
    "Q": ("Saúde humana e serviços sociais", "Human health and social work"),
    "R": ("Artes, cultura, esporte e recreação", "Arts, entertainment and recreation"),
    "S": ("Outras atividades de serviços", "Other service activities"),
    "T": ("Serviços domésticos", "Households as employers"),
    "U": ("Organismos internacionais", "Extraterritorial organisations"),
}


def shift(ym: str, k: int) -> str:
    i = int(ym[:4]) * 12 + int(ym[5:7]) - 1 + k
    return f"{i // 12:04d}-{i % 12 + 1:02d}"


def month_end(ym: str) -> str:
    y, m = int(ym[:4]), int(ym[5:7])
    return (date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1)).isoformat()


def last_complete(today: date | None = None) -> str:
    """The month before the current one (a running month is never read)."""
    today = today or date.today()
    return shift(f"{today.year:04d}-{today.month:02d}", -1)


def section_of(cnssecao) -> str | None:
    """'G - Comercio, reparacao ...' -> 'G'; 'Pessoa fisica' -> 'PF'; anything else -> None."""
    s = str(cnssecao or "").strip()
    m = re.match(r"([A-U])\s*-", s)
    if m:
        return m.group(1)
    return "PF" if s.lower().startswith("pessoa f") else None


def chunks(first: str, last: str, size: int = CHUNK_MONTHS) -> list[tuple[str, str]]:
    """Pure: [first, last] cut into consecutive ranges of at most `size` months."""
    out, a = [], first
    while a <= last:
        b = min(shift(a, size - 1), last)
        out.append((a, b))
        a = shift(b, 1)
    return out


def aggregate(rows, first: str = "0000-00", last: str = "9999-99") -> dict:
    """Pure: Olinda rows -> {YYYY-MM: {section: [R$ value, transactions]}} for the P2B rows of months in [first, last]
    (rows without naturezarel are taken as already filtered)."""
    out: dict[str, dict[str, list]] = {}
    for r in rows or []:
        if not isinstance(r, dict) or r.get("naturezarel", "P2B") != "P2B":
            continue
        am = str(r.get("AnoMes") or "")
        sec = section_of(r.get("cnssecao"))
        if len(am) != 6 or not am.isdigit() or sec is None:
            continue
        ym = f"{am[:4]}-{am[4:]}"
        if not first <= ym <= last:
            continue
        cell = out.setdefault(ym, {}).setdefault(sec, [0.0, 0])
        cell[0] += float(r.get("vllanliq") or 0.0)
        cell[1] += int(r.get("qtlanliq") or 0)
    return {ym: {s: [round(v, 2), n] for s, (v, n) in secs.items()} for ym, secs in out.items()}


parse = aggregate  # the pure parse() every source module offers (docs/altd.md section 0)


def _rows(first: str, last: str) -> list[dict]:
    params = {"@Database": f"'{first.replace('-', '')}'",
              "$filter": f"naturezarel eq 'P2B' and AnoMes le {last.replace('-', '')}",
              "$select": "AnoMes,cnssecao,vllanliq,qtlanliq"}
    try:
        rows = bcb_olinda._get(SERVICE, FUNCTION, params, SOURCE)
    except (KeyError, TypeError, ValueError) as e:  # not JSON, or an answer without "value"
        raise SourceError(SOURCE, f"resposta inesperada do Olinda ({type(e).__name__}) / unexpected Olinda answer") from None
    if not isinstance(rows, list):
        raise SourceError(SOURCE, "resposta inesperada do Olinda (value não é lista) / unexpected Olinda answer")
    return rows


def _previous() -> dict | None:
    """The cached sums (if any), read raw so a refresh can extend them instead of re-reading the whole history."""
    try:
        rec = json.loads(store.kv_get(KEY) or "null")
    except ValueError:
        return None
    data = rec.get("data") if isinstance(rec, dict) else None
    return data if isinstance(data, dict) and isinstance(data.get("months"), dict) and data["months"] else None


def _fetch() -> dict:
    """The monthly sums, read in chunks oldest first: the whole history (first read, then every FULL_EVERY) or the
    last REFETCH_MONTHS months. Both paths start from the cached months (when a record exists); a chunk with P2B
    months updates those months, and a chunk answered with none:
    (a) where the record has cached months in that chunk: keeps them (no error), so a range Olinda stops serving for
        good never freezes the history and new months keep arriving;
    (b) before any month with data (in this read or the cache): is accepted (the history starts later);
    (c) otherwise, when the chunk starts before the last complete month (a < last: it should hold at least one
        complete month): raises SourceError, so kvcache serves the previous record as stale (on a first read nothing
        is stored);
    (d) the one-month newest chunk [last..last] may come back empty (published a few days after it ends).
    An entire refresh that receives zero P2B months from Olinda (except a single-month newest chunk [last..last])
    also raises SourceError so an outage never renews cache freshness."""
    old, now, last = _previous(), time.time(), last_complete()
    full = old is None or now - float(old.get("full_epoch") or 0) > FULL_EVERY
    start = FIRST if full else min(shift(max(old["months"]), -(REFETCH_MONTHS - 1)), last)
    months = dict(old["months"]) if old else {}
    plan = chunks(start, last)
    received = 0
    for a, b in plan:
        got = aggregate(_rows(a, b), a, b)
        if got:
            months.update(got)
            received += len(got)
        elif a < last and any(m < a for m in months) and not any(a <= m <= b for m in months):
            raise SourceError(SOURCE, f"Olinda respondeu sem meses P2B para {a}..{b} / Olinda answered no P2B month "
                                      f"for {a}..{b}")
    if not received and plan != [(last, last)]:
        raise SourceError(SOURCE, "Olinda respondeu sem meses P2B na atualização / Olinda answered no P2B month on refresh")
    if not months:
        raise SourceError(SOURCE, "Pix por CNAE sem meses / Pix by CNAE without months")
    return {"months": months, "full_epoch": now if full else old["full_epoch"]}


def synthetic() -> dict:
    today = date.today()
    last, months = last_complete(today), {}
    ym, k = FIRST, 0
    while ym <= last:
        secs = {}
        for s in SECTIONS:
            rng = random.Random(f"pix:{s}:{ym}")
            base = {"G": 9e10, "I": 8e9, "K": 4e10, "M": 3e10, "N": 3e10}.get(s, 4e9)
            v = base * min(1.0, 0.15 + k / 40) * (1 + rng.gauss(0, 0.03))
            secs[s] = [round(v, 2), int(v / 85)]
        months[ym] = secs
        ym, k = shift(ym, 1), k + 1
    return {"months": months, "full_epoch": None}


def data(force: bool = False) -> dict:
    """{"months": {YYYY-MM: {section: [R$, n]}}, "provisional": YYYY-MM|None, "fetched_at", "stale", "fixture",
    "source", "url"}. Months after the last complete one are dropped (never a running month)."""
    if config.MODE == "fixtures":  # first: every net call raises SourceError in fixtures mode
        got, fetched_at, stale, fixture = synthetic(), None, False, True
    else:
        got, fetched_at, stale = cached(KEY, 0 if force else TTL, _fetch)
        fixture = False
    last = last_complete()
    months = {m: v for m, v in got["months"].items() if m <= last}
    return {"months": months, "provisional": max(months) if months else None, "fetched_at": fetched_at, "stale": stale,
            "fixture": fixture, "source": fixtures.SOURCE if fixture else "BCB (Pix por CNAE do recebedor)", "url": PAGE}


def series(section: str, got: dict | None = None) -> dict:
    """One section (or TOTAL = every section): {"points": [[month end, R$]], "counts": [[month end, n]],
    "provisional_from", ...provenance}. LookupError for an unknown section."""
    sec = str(section or "").strip().upper()
    if sec != "TOTAL" and sec not in SECTIONS:
        raise LookupError(f"Pix: seção CNAE desconhecida {section} / unknown CNAE section {section}")
    got = got or data()
    pts, counts = [], []
    for ym in sorted(got["months"]):
        secs = got["months"][ym]
        cells = list(secs.values()) if sec == "TOTAL" else ([secs[sec]] if sec in secs else [])
        end = month_end(ym)
        pts.append([end, round(sum(c[0] for c in cells), 2) if cells else None])
        counts.append([end, sum(c[1] for c in cells) if cells else None])
    if not any(v is not None for _, v in pts):
        raise LookupError(f"Pix: sem dados para a seção {sec} / no data for section {sec}")
    return {"points": pts, "counts": counts, "provisional_from": month_end(got["provisional"]) if got.get("provisional") else None,
            "fetched_at": got["fetched_at"], "stale": got["stale"], "fixture": got["fixture"], "source": got["source"],
            "url": got["url"]}


def test() -> str:
    """One small live request: the P2B rows of the last complete month."""
    m = last_complete()
    sums = aggregate(_rows(m, m), m, m).get(m) or {}
    if "G" not in sums:
        raise SourceError(SOURCE, f"Pix P2B sem a seção G em {m} / without section G in {m}")
    total = sum(v[0] for v in sums.values())
    return f"Pix P2B {m}: comércio R$ {sums['G'][0] / 1e9:,.1f} bi, total R$ {total / 1e9:,.1f} bi ({len(sums)} seções)"
