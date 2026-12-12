"""FOMS: what changed between two policy statements, how the committee voted, and the Fed's projections (docs/fomsdiff.md).

Statements: FOMC statements from federalreserve.gov (the list is the scheduled meetings of the Fed's calendar page, the
text the same cached documents FEDS reads) and Copom statements from the BCB's site API.

Diff (computed here, no model): each statement is cut into sentences; difflib aligns the two sequences of sentences;
sentences that do not match exactly are paired by word overlap (at least 40% inside the same spot, 60% anywhere) and
compared word by word. Kinds: same, changed (with word operations), added, removed. Case, spacing and the two hyphen
characters the Fed uses are ignored when comparing; the shown text is the published one.

Votes: read from the vote paragraph of each statement. FOMC statements up to April 2026 name every voter; the later
ones give only the count and the dissenters, so "named for" is empty there (nothing is inferred from a roster). A dissent is
hawkish when the rate it preferred is above the decision, dovish when below, and "other" when it cannot be told from
the text (for instance an objection to the wording). ROSTER_2026 is the Fed's membership page as of 2026-12-12, static.

Projections: Table 1 and the dot plot of the latest Summary of Economic Projections (sources/fedsep.py).
"""
from __future__ import annotations

import difflib
import re
from concurrent.futures import ThreadPoolExecutor

from . import cbank, config, fixtures
from .kvcache import cached
from .net import SourceError
from .sources import bcb_site, fedfeeds, fedsep

ROSTER_2026 = {
    "as_of": "2026-12-12", "url": "https://www.federalreserve.gov/monetarypolicy/fomc.htm", "static": True,
    "members": ["Kevin Warsh (Chairman)", "John C. Williams (Vice Chair, New York)", "Michael S. Barr", "Michelle W. Bowman",
                "Lisa D. Cook", "Beth M. Hammack (Cleveland)", "Philip N. Jefferson", "Neel Kashkari (Minneapolis)",
                "Lorie K. Logan (Dallas)", "Anna Paulson (Philadelphia)", "Jerome H. Powell", "Christopher J. Waller"],
    "alternates": ["Thomas I. Barkin (Richmond)", "Mary C. Daly (San Francisco)", "Austan D. Goolsbee (Chicago)",
                   "Sushmita Shukla (New York, First VP)", "Cheryl Venable (Atlanta, interim)"],
    "rotation_2027": ["New York", "Chicago", "Richmond", "Atlanta", "San Francisco"],
}
BANKS = ("FED", "BCB")
LIST_MAX = 48


def bank_of(word: str | None) -> str:
    w = (word or "FED").strip().upper()
    w = {"FOMC": "FED", "US": "FED", "COPOM": "BCB", "BR": "BCB"}.get(w, w)
    if w not in BANKS:
        raise ValueError(f"bank: FED ou BCB, não {word} / bank: FED or BCB, not {word}")
    return w


# ------------------------------------------------------------------ sentences and diff (pure)

_SPLIT = re.compile(r"(?<=[.!?])[\s ]+(?=[A-ZÀ-Þ0-9(\"“])")
_HOLD = re.compile(r"(?:\b[A-ZÀ-Þ]|\ba\.a|\bp\.p|\bSr|\bSra|\bDr|\bMr|\bMs|\bNo|\bn\.º|U\.S)\.$")


def sentences(text: str) -> list[str]:
    """Sentences of a statement (paragraph breaks always split; initials such as "Jerome H. Powell" do not)."""
    out: list[str] = []
    for para in re.split(r"\n+", text or ""):
        parts, buf = [p.strip() for p in _SPLIT.split(para) if p.strip()], ""
        for p in parts:
            buf = f"{buf} {p}" if buf else p
            if not _HOLD.search(buf):
                out.append(buf)
                buf = ""
        if buf:
            out.append(buf)
    return out


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s.replace("‑", "-").replace("‐", "-")).strip().lower()


def _words(s: str) -> list[str]:
    return [_norm(w) for w in s.split()]


def similarity(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, _words(a), _words(b), autojunk=False).ratio()


def word_ops(old: str, new: str) -> list[list[str]]:
    """[["=", text], ["-", removed], ["+", added], …] turning `old` into `new`, word by word."""
    a, b = old.split(), new.split()
    ops: list[list[str]] = []
    matcher = difflib.SequenceMatcher(None, [_norm(w) for w in a], [_norm(w) for w in b], autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            ops.append(["=", " ".join(b[j1:j2])])
            continue
        if i2 > i1:
            ops.append(["-", " ".join(a[i1:i2])])
        if j2 > j1:
            ops.append(["+", " ".join(b[j1:j2])])
    return ops


def _changed(old: str, new: str) -> dict:
    return {"kind": "changed", "text": new, "old": old, "ops": word_ops(old, new)}


def diff(old_text: str, new_text: str) -> dict:
    """{"items": [{kind: same|changed|added|removed, text, old?, ops?}], "stats": {...}} in the newer statement's order;
    removed sentences appear where they used to be."""
    a, b = sentences(old_text), sentences(new_text)
    matcher = difflib.SequenceMatcher(None, [_norm(s) for s in a], [_norm(s) for s in b], autojunk=False)
    items: list[dict] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            items += [{"kind": "same", "text": s} for s in b[j1:j2]]
            continue
        used: set[int] = set()
        pairs: dict[int, int] = {}
        for j in range(j1, j2):
            score, i = max(((similarity(a[i], b[j]), i) for i in range(i1, i2) if i not in used), default=(0.0, -1))
            if score >= 0.4:
                pairs[j] = i
                used.add(i)
        items += [{"kind": "removed", "text": a[i]} for i in range(i1, i2) if i not in used]
        items += [_changed(a[pairs[j]], b[j]) if j in pairs else {"kind": "added", "text": b[j]} for j in range(j1, j2)]
    # a sentence that moved: pair the leftovers that are clearly the same one
    removed = [k for k, x in enumerate(items) if x["kind"] == "removed"]
    drop: set[int] = set()
    for k, item in enumerate(items):
        if item["kind"] != "added":
            continue
        score, r = max(((similarity(items[r]["text"], item["text"]), r) for r in removed if r not in drop), default=(0.0, -1))
        if score >= 0.6:
            items[k] = _changed(items[r]["text"], item["text"])
            drop.add(r)
    items = [x for k, x in enumerate(items) if k not in drop]
    stats = {kind: sum(1 for x in items if x["kind"] == kind) for kind in ("same", "changed", "added", "removed")}
    stats["similarity"] = round(similarity(old_text, new_text), 3)
    return {"items": items, "stats": stats}


# ------------------------------------------------------------------ decision and votes (pure)

def fraction(text: str) -> float | None:
    """"3-1/2" → 3.5, "1/4" → 0.25, "4" → 4.0 (the Fed writes rates this way)."""
    s = text.replace("‑", "-").replace("‐", "-").replace("–", "-").strip()
    m = re.fullmatch(r"(?:(\d+)(?:[- ])?)??(\d+)/(\d+)", s)
    if m and int(m.group(3)):
        return int(m.group(1) or 0) + int(m.group(2)) / int(m.group(3))
    return float(s) if re.fullmatch(r"\d+(\.\d+)?", s) else None


_NUM = r"(?:\d+(?:[-‑ ]\d+/\d+)?|\d+/\d+)"
_ACTION = re.compile(rf"(raise|lower|maintain|keep)\w* the target range for the federal funds rate"
                     rf"(?:\s+by\s+({_NUM})\s+percentage points?)?,?"
                     rf"(?:\s+(?:at|to)\s+({_NUM})\s+to\s+({_NUM})\s+percent)?", re.I)


def fomc_decision(text: str) -> dict | None:
    """{action: raise|lower|hold, bp, low, high} of an FOMC statement, None when it takes no rate decision."""
    t = text.replace("‑", "-")
    m = re.search(rf"decided to {_ACTION.pattern}", t, re.I)
    if not m:
        return None
    verb = m.group(1).lower()
    action = {"raise": "raise", "lower": "lower"}.get(verb, "hold")
    step = fraction(m.group(2)) if m.group(2) else None
    bp = 0.0 if action == "hold" else None if step is None else round(step * 100 * (1 if action == "raise" else -1), 1)
    return {"action": action, "bp": bp, "low": fraction(m.group(3)) if m.group(3) else None,
            "high": fraction(m.group(4)) if m.group(4) else None}


def _name(raw: str) -> str:
    s = re.sub(r",\s*(?:Vice\s+)?Chair(?:man|woman)?(?:\s+Pro\s+Tempore)?\b", "", raw)
    return re.sub(r"^and\s+", "", s.strip(" .;,")).strip()


def _preference_bp(text: str, decision: dict | None) -> float | None:
    """The rate change a dissenter preferred, in bp, when the text says."""
    t = text.replace("‑", "-")
    if re.search(r"\bno change\b|preferred (?:to )?(?:maintain|keep)\w*", t, re.I):
        return 0.0
    m = re.search(rf"\b(raise|lower)\w*[^.;]*?by\s+({_NUM})\s+percentage", t, re.I)
    if m and fraction(m.group(2)) is not None:
        return round(fraction(m.group(2)) * 100 * (1 if m.group(1).lower() == "raise" else -1), 1)
    return None


def direction(preference: str, decision: dict | None) -> str:
    bp = _preference_bp(preference, decision)
    if bp is not None and decision and decision.get("bp") is not None:
        return "hawkish" if bp > decision["bp"] else "dovish" if bp < decision["bp"] else "other"
    if re.search(r"preferred[^.;]*\braise", preference, re.I):
        return "hawkish"
    if re.search(r"preferred[^.;]*\blower", preference, re.I):
        return "dovish"
    return "other"


def fomc_votes(text: str) -> dict:
    """{decision, count: {for, against} | None, named_for: [...], dissents: [{name, preference, direction}]}."""
    decision = fomc_decision(text)
    count = re.search(r"by an? (\d+)\s*[-–—‑]\s*(\d+) vote", text)
    named_for: list[str] = []
    m = re.search(r"Voting for (?:the|this)\b[^:\n]*?\b(?:were|was)\b:?\s*(.*?)(?=Voting against|\n|$)", text, re.S)
    if m:
        named_for = [n for n in (_name(x) for x in m.group(1).split(";")) if " " in n]
    dissents = []
    m = re.search(r"Voting against\b[^:\n]*?\b(?:were|was)\b:?\s*([^\n]*)", text)
    for head, preference in dissent_groups(m.group(1)) if m else []:
        for raw in re.split(r",\s*(?:and\s+)?|\s+and\s+", head):
            name = _name(raw)
            if " " in name:
                dissents.append({"name": name, "preference": preference, "direction": direction(preference, decision)})
    return {"decision": decision, "count": {"for": int(count.group(1)), "against": int(count.group(2))} if count else
            ({"for": len(named_for), "against": len(dissents)} if named_for else None),
            "named_for": named_for, "dissents": dissents}


def dissent_groups(text: str) -> list[tuple[str, str]]:
    """"A, who preferred x; and B and C, who preferred y." → [(names, preference), …]. Groups are separated by ";" or,
    as in some statements, by ", and" alone."""
    chunks = text.split(", who ")
    groups: list[tuple[str, str]] = []
    head = chunks[0]
    for chunk in chunks[1:-1]:  # "<preference of the group before><separator><names of the next group>"
        cut = chunk.rfind(";")
        end = cut + 1
        if cut < 0:
            sep = re.search(r",\s+and\s+(?=[A-ZÀ-Þ])", chunk)
            cut, end = sep.span() if sep else (len(chunk), len(chunk))
        groups.append((head, chunk[:cut].strip(" .")))
        head = chunk[end:]
    if len(chunks) > 1:
        groups.append((head, chunks[-1].strip(" .")))
    return [(re.sub(r"^\s*and\s+", "", names), preference) for names, preference in groups]


def copom_votes(text: str) -> dict:
    """{count, named_for, dissents} of a Copom statement's "Votaram …: names." sentences."""
    named_for: list[str] = []
    dissents: list[dict] = []
    for how, names in re.findall(r"Votaram\s+([^:]*):\s*(.*?)\.(?=\s|$)", text, re.S):
        people = [n for n in (re.sub(r"\([^)]*\)", "", x).strip(" .;") for x in re.split(r",\s*(?:e\s+)?|\s+e\s+", names))
                  if " " in n]
        how = re.sub(r"\s*os seguintes membros do Comit[êe]\s*$", "", how.strip())
        if re.match(r"(?:por essa decis[ãa]o|a favor)", how, re.I):
            named_for += people
        else:
            dissents += [{"name": n, "preference": how, "direction": "other"} for n in people]
    return {"count": {"for": len(named_for), "against": len(dissents)} if named_for or dissents else None,
            "named_for": named_for, "dissents": dissents}


def copom_direction(preference: str, decision_bp: float | None) -> str:
    m = re.search(r"(redu\w+|corte|aumento|eleva\w+|manuten\w+|manter)(?:[^0-9]*?(\d+(?:,\d+)?)\s*ponto)?", preference, re.I)
    if not m or decision_bp is None:
        return "other"
    verb = m.group(1).lower()
    if verb.startswith(("manuten", "manter")):
        bp = 0.0
    elif m.group(2):
        bp = float(m.group(2).replace(",", ".")) * 100 * (-1 if verb.startswith(("redu", "corte")) else 1)
    else:
        return "other"
    return "hawkish" if bp > decision_bp else "dovish" if bp < decision_bp else "other"


def tally(meetings: list[dict]) -> list[dict]:
    """Per member over the meetings listed: times named voting for, dissents by direction; most dissents first."""
    people: dict[str, dict] = {}

    def row(name: str) -> dict:
        return people.setdefault(name, {"name": name, "named_for": 0, "dissents": 0, "hawkish": 0, "dovish": 0, "other": 0,
                                        "last_dissent": None})

    for m in meetings:
        for name in m["named_for"]:
            row(name)["named_for"] += 1
        for d in m["dissents"]:
            r = row(d["name"])
            r["dissents"] += 1
            r[d["direction"]] += 1
            r["last_dissent"] = max(filter(None, (r["last_dissent"], m["date"])))
    return sorted(people.values(), key=lambda r: (-r["dissents"], -r["named_for"], r["name"]))


# ------------------------------------------------------------------ fixtures (synthetic, labelled FIXTURE)

def _fx_fed(day: str, verb: str, rng: str, extra: str, vote: str, against: str) -> str:
    step = " by 1/4 percentage point" if verb != "maintain" else ""
    return (f"Recent indicators suggest that economic activity has been expanding at a {extra} pace.\n"
            "Inflation remains somewhat elevated.\n"
            f"In support of its goals, the Committee decided to {verb} the target range for the federal funds rate{step} "
            f"{'at' if verb == 'maintain' else 'to'} {rng} percent.\n"
            "The Committee is attentive to the risks to both sides of its dual mandate.\n"
            f"The Federal Open Market Committee approved the following statement for release by a {vote} vote:{against}")


FIXTURE_FED = {
    "2030-03-18": _fx_fed("2030-03-18", "maintain", "4 to 4-1/4", "solid", "12-0", ""),
    "2030-05-06": _fx_fed("2030-05-06", "maintain", "4 to 4-1/4", "moderate", "11-1",
                          "\nVoting against the monetary policy action was Alex B. Example, who preferred to lower the target "
                          "range for the federal funds rate by 1/4 percentage point at this meeting."),
    "2030-06-17": _fx_fed("2030-06-17", "lower", "3-3/4 to 4", "moderate", "10-2",
                          "\nVoting against the monetary policy action were Alex B. Example, who preferred to lower the target "
                          "range for the federal funds rate by 1/2 percentage point; and Sam C. Sample, who preferred no change "
                          "to the target range."),
}


def _fx_copom(verb: str, rate: str, tail: str) -> str:
    return ("O ambiente externo permanece incerto.\n"
            f"O Copom decidiu {verb} a taxa básica de juros em {rate}% a.a.\n"
            f"{tail}\n"
            "Votaram por essa decisão os seguintes membros do Comitê: Fulano de Tal (presidente), Beltrano Silva e Sicrana Souza.")


FIXTURE_BCB = {
    "2030-03-20": (901, 14.0, _fx_copom("manter", "14,00", "O Comitê segue vigilante.")),
    "2030-05-08": (902, 13.75, _fx_copom("reduzir", "13,75", "O Comitê avalia que o cenário requer cautela.")),
    "2030-06-19": (903, 13.5, _fx_copom("reduzir", "13,50", "O Comitê avalia que o cenário requer serenidade e cautela.")),
}


# ------------------------------------------------------------------ sources

def _listing(bank: str) -> tuple[list[dict], dict]:
    """(statements newest first [{id, date, title, url, meeting, selic?}], meta)."""
    if config.MODE == "fixtures":
        src = FIXTURE_FED if bank == "FED" else FIXTURE_BCB
        rows = [{"id": d, "date": d, "title": "FOMC statement" if bank == "FED" else f"Copom {src[d][0]}", "url": None,
                 "meeting": None if bank == "FED" else src[d][0], "selic": None if bank == "FED" else src[d][1]}
                for d in sorted(src, reverse=True)]
        return rows, {"source": fixtures.SOURCE, "ingested_at": None, "stale": False}
    if bank == "BCB":
        data, ingested, stale = cached("foms:copom-list", 6 * 3600, lambda: bcb_site.statements(LIST_MAX))
        rows = [{"id": r["date"], "date": r["date"], "title": r["title"], "url": bcb_site.URL, "meeting": r["meeting"],
                 "selic": r["selic"]} for r in sorted(data, key=lambda r: r["date"], reverse=True) if r["date"]]
        return rows, {"source": "BCB", "ingested_at": ingested, "stale": stale}
    data, ingested, stale = cached("cenb:fomc", 12 * 3600, cbank._fomc)
    rows = [{"id": r["end"], "date": r["end"], "title": "FOMC statement", "url": r["statement"], "meeting": None,
             "projections": r.get("projections")} for r in reversed(data) if r.get("statement")]
    return rows[:LIST_MAX], {"source": fedfeeds.SOURCE, "ingested_at": ingested, "stale": stale}


def _copom_body(blocks: list[dict]) -> str:
    """The statement's paragraphs, without the projection tables and footnotes that follow them."""
    out = []
    for b in blocks:
        if re.match(r"\s*(Tabela \d|Table \d)", b["text"]):
            break
        out.append(b["text"])
    return "\n".join(out)


def text_of(bank: str, row: dict) -> str:
    if config.MODE == "fixtures":
        return FIXTURE_FED[row["id"]] if bank == "FED" else FIXTURE_BCB[row["id"]][2]
    if bank == "BCB":
        return _copom_body(cbank.h_copom_doc({}, "comunicado", row["meeting"])["blocks"])
    doc = fedfeeds.document(row["url"])[0]
    return "\n".join(b["text"] for b in doc["blocks"] if not b.get("h"))


def _head(bank: str, row: dict, text: str) -> dict:
    out = {"date": row["date"], "title": row["title"], "url": row["url"], "meeting": row.get("meeting")}
    if bank == "FED":
        out["decision"] = fomc_decision(text)
    else:
        out["selic"] = row.get("selic")
    return out


# ------------------------------------------------------------------ routes

def _one(q: dict, key: str) -> str | None:
    v = q.get(key)
    if isinstance(v, list):
        v = v[0] if v else None
    return (v or "").strip() or None


def h_list(q):
    bank = bank_of(_one(q, "bank"))
    rows, meta = _listing(bank)
    return {"bank": bank, "statements": [{k: r.get(k) for k in ("date", "title", "url", "meeting", "selic")} for r in rows],
            **meta, "fixture": config.MODE == "fixtures"}


def h_diff(q):
    bank = bank_of(_one(q, "bank"))
    rows, meta = _listing(bank)
    by_date = {r["date"]: r for r in rows}
    want_b, want_a = _one(q, "b"), _one(q, "a")
    for d in (want_a, want_b):
        if d and d not in by_date:
            raise ValueError(f"sem comunicado em {d} / no statement on {d}")
    if len(rows) < 2:
        raise SourceError(meta["source"], "menos de dois comunicados disponíveis / fewer than two statements available")
    new = by_date[want_b] if want_b else rows[0]
    older = [r for r in rows if r["date"] < new["date"]]
    old = by_date[want_a] if want_a else (older[0] if older else None)
    if old is None:
        raise ValueError("não há comunicado anterior para comparar / no earlier statement to compare with")
    if old["date"] > new["date"]:
        old, new = new, old
    text_a, text_b = text_of(bank, old), text_of(bank, new)
    return {"bank": bank, "a": _head(bank, old, text_a), "b": _head(bank, new, text_b), **diff(text_a, text_b),
            "dates": [r["date"] for r in rows], **meta, "fixture": config.MODE == "fixtures"}


def _count_arg(q: dict, default: int = 16) -> int:
    try:
        return max(2, min(40, int(_one(q, "n") or default)))
    except ValueError:
        raise ValueError("n: número de reuniões, 2 a 40 / n: number of meetings, 2 to 40") from None


def h_votes(q):
    bank = bank_of(_one(q, "bank"))
    rows, meta = _listing(bank)
    picked = rows[:_count_arg(q)]

    def read(row):
        try:
            return row, text_of(bank, row), None
        except (SourceError, LookupError, ValueError, KeyError) as e:
            return row, None, str(e)

    with ThreadPoolExecutor(max_workers=4) as pool:
        texts = list(pool.map(read, picked))
    out, errors = [], []
    for row, text, error in texts:
        if text is None:
            errors.append({"date": row["date"], "error": error})
            continue
        if bank == "FED":
            out.append({"date": row["date"], "url": row["url"], **fomc_votes(text)})
            continue
        prior = next((r for r in rows if r["date"] < row["date"]), None)
        bp = None if not prior or row.get("selic") is None or prior.get("selic") is None \
            else round((row["selic"] - prior["selic"]) * 100, 1)
        votes = copom_votes(text)
        for d in votes["dissents"]:
            d["direction"] = copom_direction(d["preference"], bp)
        out.append({"date": row["date"], "url": row["url"], "meeting": row["meeting"], **votes,
                    "decision": None if row.get("selic") is None else
                    {"action": "hold" if bp == 0 else "raise" if bp and bp > 0 else "lower" if bp else None,
                     "bp": bp, "low": row["selic"], "high": row["selic"]}})
    return {"bank": bank, "meetings": out, "members": tally(out), "errors": errors,
            "roster": ROSTER_2026 if bank == "FED" and config.MODE != "fixtures" else None, **meta,
            "fixture": config.MODE == "fixtures"}


_FIXTURE_SEP = {
    "table": {"years": ["2030", "2031", "Longer run"], "variables": [
        {"name": "Change in real GDP", "median": [2.0, 2.1, 1.9], "central": ["1.8–2.2", "1.9–2.3", "1.8–2.0"],
         "range": ["1.5–2.5", "1.6–2.6", "1.6–2.3"], "previous_label": "March", "previous": [1.9, 2.0, 1.9]},
        {"name": "Federal funds rate", "median": [3.6, 3.4, 3.1], "central": ["3.4–3.9", "3.1–3.6", "2.9–3.4"],
         "range": ["3.1–4.1", "2.9–3.9", "2.6–3.9"], "previous_label": "March", "previous": [3.9, 3.6, 3.1]}]},
    "dots": {"years": ["2030", "2031", "Longer run"], "rows": [
        {"rate": 3.875, "counts": [6, 2, 1]}, {"rate": 3.625, "counts": [9, 6, 3]}, {"rate": 3.375, "counts": [4, 11, 5]},
        {"rate": 3.125, "counts": [None, None, 10]}]},
}


def latest_projections() -> tuple[dict, dict]:
    """(parsed SEP, {source, url, date, ingested_at, stale}) of the newest meeting that published projections."""
    if config.MODE == "fixtures":
        return _FIXTURE_SEP, {"source": fixtures.SOURCE, "url": None, "date": "2030-06-17", "ingested_at": None, "stale": False}
    rows, _ = _listing("FED")
    row = next((r for r in rows if r.get("projections")), None)
    if not row:
        raise SourceError(fedsep.SOURCE, "calendário sem projeções publicadas / calendar without published projections")
    data, ingested, stale = fedsep.projections(row["projections"])
    return data, {"source": fedsep.SOURCE, "url": row["projections"], "date": row["date"], "ingested_at": ingested, "stale": stale}


def h_dots(q):
    data, meta = latest_projections()
    dots = data.get("dots")
    medians = None if not dots else [fedsep.dot_median(dots, i) for i in range(len(dots["years"]))]
    return {**data, "dot_median": medians, **meta, "fixture": config.MODE == "fixtures"}


ROUTES_GET = [(r"^/api/foms$", h_list), (r"^/api/foms/diff$", h_diff), (r"^/api/foms/votes$", h_votes),
              (r"^/api/foms/dots$", h_dots)]
