"""SERIES provider for saved CIX custom indices: CIX:<NAME> (local, no network beyond the members' own prices).

Same contract as the other globalseries providers (SOURCE, PREFIX, KEY, EXAMPLES, series, search, test). The level is
computed from the saved definition by customindex.levels (cached 6 h per definition version).
"""

from datetime import date, timedelta

SOURCE = "PersonalBB CIX"
PREFIX = "CIX"
KEY = None
USER_DEFINED = True  # ids are the user's saved indices: EXAMPLES is a placeholder, not a live id
EXAMPLES = [("CIX:<NOME>", "Índice customizado salvo no CIX", "Custom index saved in CIX")]


def series(code: str, years: int = 5) -> dict:
    from .. import customindex
    name = code.strip().upper()
    sid = f"{PREFIX}:{name}"
    try:
        lv = customindex.levels(name)
    except LookupError as e:
        return {"id": sid, "label": name, "unit": "pts", "freq": "D", "obs": [], "source": SOURCE, "url": None,
                "ingested_at": None, "stale": False, "error": str(e)}
    start = (date.today() - timedelta(days=int(365.25 * years))).isoformat()
    return {"id": sid, "label": lv["label"], "unit": "pts", "freq": "D",
            "obs": [{"date": d, "value": v} for d, v in zip(lv["dates"], lv["levels"]) if d >= start],
            "source": SOURCE, "url": None, "ingested_at": lv["ingested_at"], "stale": lv["stale"], "error": None}


def search(text: str, limit: int = 12) -> list[dict]:
    from .. import customindex
    t = (text or "").strip().upper()
    out = []
    for r in customindex.cases.list():
        if t and t not in r["name"]:
            continue
        out.append({"id": f"{PREFIX}:{r['name']}", "code": r["name"], "name": f"{r['name']} — índice customizado (CIX)",
                    "source": SOURCE, "freq": "D", "unit": "pts", "updated": (r["created_at"] or "")[:10] or None})
        if len(out) >= limit:
            break
    return out


def test() -> str:
    from .. import customindex
    n = len(customindex.cases.list())
    return f"{n} índice(s) CIX salvo(s) · local"
