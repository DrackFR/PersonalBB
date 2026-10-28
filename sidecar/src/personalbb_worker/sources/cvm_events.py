"""CVM data for ERN / EVTS: IPE filings per company across years, ITR/DFP receipt dates (DT_RECEB) and the
"Calendário de Eventos Corporativos" form parsed into dated events.

Same raw yearly ZIPs as DOCS / FIN / NEWS (cvm.py), so nothing is downloaded twice; rows are filtered per
company while streaming and kept in memory per (file, fetch time). None of these files carries a time of
day: IPE has Data_Entrega, ITR/DFP have DT_RECEB — dates only.

The calendar form is rendered by the CVM system (Empresas.NET) as a PDF with real text, so the dates are
read with the standard-library PDF reader (pdftext.py); the AI layer is only an opt-in fallback for a
document whose text cannot be read (see events.extract).
"""

import re
import threading
import time
import unicodedata
import zipfile
from datetime import date

from .. import pdftext
from ..net import SourceError, cached_file
from .cvm import BASE, SOURCE, _norm_cvm, _pick, _reader

DAY = 86400
CALENDAR = "Calendário de Eventos Corporativos"
_lock = threading.Lock()
_ipe: dict[tuple[int, str], dict[str, list[dict]]] = {}
_rcpt: dict[tuple[str, int, str], dict[str, list[dict]]] = {}
_absent: dict[str, float] = {}  # yearly files not published yet (next year's IPE, this year's DFP): retry after 6 h


def _ttl(year: int, big: bool = False) -> float:
    y = date.today().year
    return (DAY if big else 6 * 3600) if year >= y else 7 * DAY if year == y - 1 else 30 * DAY


def _yearly(url: str, name: str, ttl: float, may_be_absent: bool):
    """cached_file, remembering for a few hours that a file which may not exist yet is missing."""
    if may_be_absent and time.time() - _absent.get(url, 0) < 6 * 3600:
        return None
    try:
        return cached_file(url, SOURCE, name, ttl)
    except SourceError:
        if may_be_absent:
            _absent[url] = time.time()
            return None
        raise


def _fresh(cache: dict, key: tuple) -> dict:
    """Per-file cache bucket; buckets of older downloads of the same file are dropped."""
    with _lock:
        for k in [k for k in cache if k[:-1] == key[:-1] and k != key]:
            del cache[k]
        return cache.setdefault(key, {})


# ------------------------------------------------------------------ IPE (all categories) per company

def ipe(cd_cvms, year: int) -> dict[str, list[dict]]:
    """IPE rows of the given companies delivered in `year` ({} when that year's file does not exist yet)."""
    want = {_norm_cvm(c) for c in cd_cvms if c}
    if not want:
        return {}
    got = _yearly(f"{BASE}/DOC/IPE/DADOS/ipe_cia_aberta_{year}.zip", f"ipe_cia_aberta_{year}.zip", _ttl(year),
                  year > date.today().year)  # next year's file appears in January
    if got is None:
        return {c: [] for c in want}
    path, meta = got
    bucket = _fresh(_ipe, (year, meta["fetched_at"]))
    missing = want - bucket.keys()
    if missing:
        found: dict[str, list[dict]] = {c: [] for c in missing}
        with zipfile.ZipFile(path) as z:
            member = next(n for n in z.namelist() if n.endswith(".csv"))
            with z.open(member) as fh:
                for r in _reader(fh):
                    cd = _norm_cvm(_pick(r, "Codigo_CVM", "CD_CVM"))
                    if cd in found:
                        found[cd].append({
                            "delivered": _pick(r, "Data_Entrega"), "reference": _pick(r, "Data_Referencia"),
                            "category": _pick(r, "Categoria"), "type": _pick(r, "Tipo"), "kind": _pick(r, "Especie"),
                            "subject": _pick(r, "Assunto"), "version": _pick(r, "Versao"), "link": _pick(r, "Link_Download"),
                            "presentation": _pick(r, "Tipo_Apresentacao"), "protocol": _pick(r, "Protocolo_Entrega"),
                            "company": _pick(r, "Nome_Companhia")})
        with _lock:
            bucket.update(found)
    return {c: bucket.get(c, []) for c in want}


def ipe_range(cd_cvms, first: int, last: int) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for y in range(first, last + 1):
        for cd, rows in ipe(cd_cvms, y).items():
            out.setdefault(cd, []).extend(rows)
    return out


# ------------------------------------------------------------------ ITR / DFP receipt dates

def receipts(cd_cvms, doc: str, year: int) -> dict[str, list[dict]]:
    """ITR/DFP index rows (dt_refer, versao, dt_receb, id_doc) of the given companies for reference year `year`."""
    want = {_norm_cvm(c) for c in cd_cvms if c}
    d = doc.lower()
    # This year's DFP file (and January's ITR file) appear only after the first deliveries.
    got = _yearly(f"{BASE}/DOC/{doc}/DADOS/{d}_cia_aberta_{year}.zip", f"{d}_cia_aberta_{year}.zip", _ttl(year, True),
                  year >= date.today().year)
    if got is None:
        return {c: [] for c in want}
    path, meta = got
    bucket = _fresh(_rcpt, (doc, year, meta["fetched_at"]))
    missing = want - bucket.keys()
    if missing:
        found: dict[str, list[dict]] = {c: [] for c in missing}
        with zipfile.ZipFile(path) as z:
            index = f"{d}_cia_aberta_{year}.csv"
            if index in z.namelist():
                with z.open(index) as fh:
                    for r in _reader(fh):
                        cd = _norm_cvm(r.get("CD_CVM"))
                        if cd in found:
                            found[cd].append({"doc": doc, "dt_refer": r.get("DT_REFER"), "versao": int(r.get("VERSAO") or 1),
                                              "dt_receb": r.get("DT_RECEB"), "id_doc": r.get("ID_DOC"),
                                              "categ": r.get("CATEG_DOC") or doc})
        with _lock:
            bucket.update(found)
    return {c: bucket.get(c, []) for c in want}


def deliveries(cd_cvms, first: int, last: int) -> dict[str, list[dict]]:
    """First delivery of each ITR/DFP period (earliest DT_RECEB over its versions) for periods delivered from
    `first` to `last`: ITR of reference years first..last and DFP of first−1..last−1 (the DFP file of year Y
    holds fiscal year Y, delivered in Y+1).

    {cd_cvm: [{doc, dt_refer, filed, versions, last_filed, id_doc}]} sorted by dt_refer."""
    out: dict[str, dict[tuple, dict]] = {}
    for doc in ("ITR", "DFP"):
        for y in (range(first, last + 1) if doc == "ITR" else range(first - 1, last)):
            try:
                rows = receipts(cd_cvms, doc, y)
            except SourceError:
                continue
            for cd, rs in rows.items():
                for r in rs:
                    if not r["dt_receb"] or not r["dt_refer"]:
                        continue
                    k = (doc, r["dt_refer"])
                    cur = out.setdefault(cd, {}).get(k)
                    if cur is None:
                        out[cd][k] = {"doc": doc, "dt_refer": r["dt_refer"], "filed": r["dt_receb"], "versions": 1,
                                      "last_filed": r["dt_receb"], "id_doc": r["id_doc"]}
                    else:
                        cur["versions"] += 1
                        if r["dt_receb"] < cur["filed"]:
                            cur.update(filed=r["dt_receb"], id_doc=r["id_doc"])
                        cur["last_filed"] = max(cur["last_filed"], r["dt_receb"])
    return {cd: sorted(v.values(), key=lambda x: x["dt_refer"]) for cd, v in out.items()}


# ------------------------------------------------------------------ calendar form

def _plain(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s or "") if not unicodedata.combining(c)).lower()


_DATE = re.compile(r"(\d{2})/(\d{2})/(\d{4})")
_QTR = re.compile(r"(\d)\s*(?:o|a|\.)?\s*trimestre")
_QEND = {1: "03-31", 2: "06-30", 3: "09-30", 4: "12-31"}


def qlabel(dt_refer: str) -> str:
    """'2026-09-30' -> '3T26' (calendar quarter of the period end)."""
    return f"{(int(dt_refer[5:7]) - 1) // 3 + 1}T{dt_refer[2:4]}"


def iso(dmy: str) -> str | None:
    m = _DATE.search(dmy or "")
    if not m:
        return None
    try:
        return date(int(m.group(3)), int(m.group(2)), int(m.group(1))).isoformat()
    except ValueError:
        return None


def classify(section: str, label: str, ref_year: int | None) -> tuple[str, str | None]:
    """(kind, period end) for one calendar line. Kinds: DFP, ITR, CALL (public results presentation), AGO, AGE,
    FRE, CBGC, REUNIAO (meeting with analysts), EN (English translations), OUTRO."""
    s, lab = _plain(section), _plain(label)
    both = f"{s} {lab}"
    q = _QTR.search(lab)
    findo = _DATE.search(label or "")
    if "traduzid" in both or "ingles" in both:
        return "EN", None
    if "dfp" in lab or "anuais completas" in lab:
        end = iso(findo.group(0)) if findo else (f"{ref_year - 1}-12-31" if ref_year else None)
        return "DFP", end
    if "itr" in s or "informacoes trimestrais" in s:
        return "ITR", (f"{ref_year}-{_QEND[int(q.group(1))]}" if q and ref_year and 1 <= int(q.group(1)) <= 4 else None)
    if "resultado" in s or "apresentacao publica" in s:
        if q and ref_year and 1 <= int(q.group(1)) <= 4:
            return "CALL", f"{ref_year}-{_QEND[int(q.group(1))]}"
        if "exercicio" in lab and ref_year:
            return "CALL", f"{ref_year - 1}-12-31"
        return "CALL", None
    if "assembleia geral ordinaria" in both:
        return "AGO", None
    if "assembleia geral extraordinaria" in both:
        return "AGE", None
    if "formulario de referencia" in lab:
        return "FRE", None
    if "governanca corporativa" in lab:
        return "CBGC", None
    if ("reuni" in both and "analista" in both) or "reuniao publica" in lab:
        return "REUNIAO", None
    return "OUTRO", None


def parse_calendar(items: list[tuple[int, float, float, str]]) -> dict:
    """Events from the positioned text of a "Calendário Anual de Eventos Corporativos" PDF.

    Layout (CVM form): label cell on the left, date cell on the right of the same row; a label may wrap over
    two or three lines around its date; section headers ("Informações Trimestrais – ITR", "Assembleia Geral
    Ordinária"…) are left-column rows without a date. Everything after "Alterações efetuadas" is the change log.
    """
    stop = next(((p, y) for p, y, _, t in items if _plain(t).startswith("alteracoes efetuadas")), None)
    body = [it for it in items if stop is None or (it[0], -it[1]) < (stop[0], -stop[1])]
    changes = [t.strip() for p, y, _, t in items if stop is not None and (p, -y) > (stop[0], -stop[1])]
    ref_year = None
    company = None
    for p, y, x, t in body:
        pl = _plain(t)
        if pl.startswith("data de referencia"):
            rest = [u for (pp, yy, xx, u) in body if pp == p and abs(yy - y) < 2 and xx > x]
            m = re.search(r"(19|20)\d{2}", " ".join([t] + rest))
            ref_year = int(m.group(0)) if m else ref_year
        if pl.startswith("denominacao social"):
            rest = [u for (pp, yy, xx, u) in body if pp == p and abs(yy - y) < 2 and xx > x]
            company = " ".join(rest).strip() or company
    cells = [(p, y, x, iso(t)) for p, y, x, t in body if _DATE.fullmatch(t.strip()) and x > 250]
    if not cells:
        return {"company": company, "reference_year": ref_year, "events": [], "changes": changes}
    split = min(x for _, _, x, _ in cells) - 5
    start = next((y for p, y, _, t in body if p == 1 and _plain(t).startswith("datas programadas")), None)
    left = sorted(((p, y, t.strip()) for p, y, x, t in body if x < split and t.strip()
                   and not (p == 1 and start is not None and y >= start - 1)), key=lambda r: (r[0], -r[1]))
    # Blocks of left-column lines closer than a row apart (lines wrap 10.8 pt apart; rows are >= 17 pt apart).
    blocks: list[dict] = []
    for p, y, t in left:
        b = blocks[-1] if blocks else None
        if b and b["page"] == p and b["bottom"] - y < 14:
            b["lines"].append(t)
            b["bottom"] = y
        else:
            blocks.append({"page": p, "top": y, "bottom": y, "lines": [t]})
    for b in blocks:
        b["dates"] = [c for c in cells if c[0] == b["page"] and b["bottom"] - 7 <= c[1] <= b["top"] + 7]
    events, section = [], ""
    for b in blocks:
        label = " ".join(b["lines"])
        if not b["dates"]:
            section = label
            continue
        for _, _, _, d in b["dates"]:
            if not d:
                continue
            kind, end = classify(section, label, ref_year)
            events.append({"kind": kind, "period_end": end, "period": qlabel(end) if end else None, "date": d,
                           "label": label, "section": section or None})
    return {"company": company, "reference_year": ref_year, "events": events, "changes": changes}


def calendar_from_pdf(data: bytes) -> dict:
    items = pdftext.extract(data)
    out = parse_calendar(items)
    out["text_runs"] = len(items)
    return out
