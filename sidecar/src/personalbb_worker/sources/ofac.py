"""OFAC sanctions lists (US Treasury, keyless CSV): the SDN list with its alternate names and the consolidated non-SDN
list (sectoral and Chinese military-industrial complex designations among it). Entities only: the individuals, vessels and
aircraft of the files are dropped on reading. Files are kept a day (net.cached_file) and parsed once per version."""

import csv
import io
import re
import threading
import unicodedata

from ..net import SourceError, cached_file

SOURCE = "OFAC"
URL = "https://sanctionssearch.ofac.treas.gov/"
BASE = "https://sanctionslistservice.ofac.treas.gov/api/publicationpreview/exports/"
TTL = 86400
FILES = {"SDN.CSV": "SDN", "ALT.CSV": "SDN (a.k.a.)", "CONS_PRIM.CSV": "Consolidated (non-SDN)", "CONS_ALT.CSV": "Consolidated (a.k.a.)"}

_lock = threading.Lock()
_memo: dict = {"stamp": None, "index": None}

# Legal forms carry no identity: "GAZPROM PJSC" and "PUBLIC JOINT STOCK COMPANY GAZPROM" are the same name.
_PHRASES = re.compile(r"\b(PUBLIC JOINT STOCK COMPANY|OPEN JOINT STOCK COMPANY|JOINT STOCK COMPANY|PUBLIC LIMITED COMPANY|LIMITED LIABILITY COMPANY"
                      r"|SOCIEDAD ANONIMA|SOCIETE ANONYME)\b")
_FORMS = {"PJSC", "OJSC", "JSC", "PAO", "OAO", "AO", "OOO", "LLC", "LTD", "LIMITED", "INC", "INCORPORATED", "CORP", "CORPORATION", "CO", "COMPANY",
          "PLC", "SA", "AG", "NV", "SE", "SPA", "AB", "ASA", "OYJ", "KGAA", "BHD", "TBK", "THE", "ADR", "SPONSORED"}


def norm(name: str | None) -> str:
    """Upper case, no accents, punctuation or legal form; "" when nothing distinctive is left (under five letters)."""
    s = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode().upper()
    s = re.sub(r"\([^)]*\)", " ", s)
    s = re.sub(r"\b([A-Z])\.(?=[A-Z]\b)", r"\1", s).replace("&", " AND ").replace("'", "")
    s = re.sub(r"[^A-Z0-9]+", " ", s)
    s = _PHRASES.sub(" ", s)
    s = re.sub(r"\bS A\b", "SA", s)
    out = " ".join(w for w in s.split() if w not in _FORMS)
    return out if len(out.replace(" ", "")) >= 5 else ""


def rows(text: str) -> list[list[str]]:
    out = []
    for r in csv.reader(io.StringIO(text)):
        cells = [c.strip() for c in r]
        if len(cells) >= 4 and cells[0].isdigit():
            out.append(["" if c == "-0-" else c for c in cells])
    return out


def build(texts: dict[str, str]) -> dict[str, dict]:
    """{normalised name: {"id", "entity", "program", "list", "alias"}} of the entities in the files given."""
    index: dict[str, dict] = {}
    for prim, alt in (("SDN.CSV", "ALT.CSV"), ("CONS_PRIM.CSV", "CONS_ALT.CSV")):
        ents: dict[str, dict] = {}
        for r in rows(texts.get(prim) or ""):
            if r[2]:  # individual, vessel, aircraft
                continue
            ents[r[0]] = {"id": r[0], "entity": r[1], "program": r[3].replace("] [", ", "), "list": FILES[prim], "alias": None}
            if k := norm(r[1]):
                index.setdefault(k, ents[r[0]])
        for r in rows(texts.get(alt) or ""):  # ent_num, alt_num, type, name, remarks
            e = ents.get(r[0])
            if e and r[2].lower() in ("aka", "fka", "nka") and (k := norm(r[3])):
                index.setdefault(k, {**e, "alias": f"{r[2].lower()} {r[3]}"})
    return index


def lists() -> tuple[dict[str, dict], list[dict]]:
    """(index by normalised name, the files read with their fetch times)."""
    paths, stamp, info, errors = {}, [], [], []
    for f, label in FILES.items():
        try:
            path, meta = cached_file(BASE + f, SOURCE, f.lower(), TTL)
        except SourceError as e:
            errors.append(e)
            info.append({"list": label, "error": str(e)})
            continue
        st = path.stat()
        stamp.append((f, st.st_mtime_ns, st.st_size))
        paths[f] = path
        info.append({"list": label, "fetched": meta.get("fetched_at"), "stale": bool(meta.get("stale"))})
    if "SDN.CSV" not in paths:
        raise errors[0] if errors else SourceError(SOURCE, "lista SDN indisponível / SDN list unavailable")
    with _lock:
        if _memo["stamp"] != stamp:
            index = build({f: p.read_text("utf-8", errors="replace") for f, p in paths.items()})
            if len(index) < 1000:
                raise SourceError(SOURCE, "formato da lista SDN mudou / SDN list format changed")
            _memo.update(stamp=stamp, index=index)
        return _memo["index"], info


def match(names: list[str]) -> tuple[dict[str, dict], list[dict], int]:
    """({name: hit} for the names listed, the files read, names known)."""
    index, info = lists()
    return {n: index[k] for n in names if (k := norm(n)) and k in index}, info, len(index)
