"""The pql catalogue (catalog.json): data items, functions and universes, with search and help text."""

from __future__ import annotations

import json
import unicodedata
from functools import lru_cache
from pathlib import Path

PATH = Path(__file__).with_name("catalog.json")
KINDS = ("point", "series")
ADAPTERS = ("bdp", "bdh", "bds", "table", "json")


def _fold(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s or "") if not unicodedata.combining(c)).casefold()


@lru_cache(maxsize=1)
def load() -> dict:
    with PATH.open(encoding="utf-8") as f:
        return json.load(f)


def items() -> dict[str, dict]:
    return {it["name"]: it for it in load()["items"]}


def functions() -> dict[str, dict]:
    return {f["name"]: f for f in load()["functions"]}


def universes() -> dict[str, dict]:
    return {u["name"]: u for u in load()["universes"]}


def categories() -> dict[str, list]:
    return {c["id"]: c["label"] for c in load().get("categories", [])}


def _entry(name: str) -> tuple[str, dict] | None:
    for kind, table in (("item", items()), ("function", functions()), ("universe", universes())):
        if name in table:
            return kind, table[name]
    return None


def _text(pair, lang: str) -> str:
    if isinstance(pair, list):
        return pair[1 if lang == "en" and len(pair) > 1 else 0]
    return str(pair or "")


def help_text(name: str, lang: str = "en") -> str:
    """Plain-text help for an item, a function or a universe (lang "en" or "pt")."""
    hit = _entry(name)
    if hit is None:
        raise KeyError(f"{name!r} is not a pql data item, function or universe (try pql.search({name!r}))")
    kind, e = hit
    lines = [f"{e['name']} — {_text(e['title'], lang)}", ""]
    lines.append(_text(e["description"], lang))
    lines.append("")
    if kind == "item":
        cat = categories().get(e.get("category"))
        lines.append(f"Kind: {e['kind']}" + (" (accepts dates= for a history)" if e.get("history") else ""))
        if cat:
            lines.append(f"Category: {_text(cat, lang)}")
        if e.get("unit"):
            lines.append(f"Unit: {e['unit']}")
        if e.get("applies_to"):
            lines.append(f"Applies to: {e['applies_to']}")
        if e.get("params"):
            lines.append("Parameters:")
            for p in e["params"]:
                vals = p.get("values")
                vals = f" [{' | '.join(vals)}]" if isinstance(vals, list) else \
                    f" [{' | '.join(vals)}]" if isinstance(vals, dict) else ""
                lines.append(f"  {p['name']} = {p.get('default')!r}{vals}: {_text(p['description'], lang)}")
    else:
        lines.append(f"Signature: {e['signature']}")
    if e.get("example"):
        lines.append(f"Example: {e['example']}")
    return "\n".join(lines).rstrip()


def search(text: str = "", lang: str = "en") -> list[dict]:
    """Items, functions and universes whose name, titles or descriptions contain every word (accent-insensitive,
    both languages). Each hit: {name, type, title, kind?, category?}."""
    words = _fold(text).split()
    out = []
    for kind, table in (("item", items()), ("function", functions()), ("universe", universes())):
        for e in table.values():
            hay = _fold(" ".join([e["name"], e["name"].replace("_", " "), *e.get("title", []),
                                  *e.get("description", []), e.get("category", ""), *e.get("aliases", [])]))
            if all(w in hay or (len(w) > 5 and w[:-2] in hay) for w in words):
                hit = {"name": e["name"], "type": kind, "title": _text(e.get("title"), lang)}
                if kind == "item":
                    hit.update(kind=e["kind"], category=e.get("category"))
                out.append(hit)
    return out


def suggest(name: str, choices) -> str:
    """' (did you mean x?)' for the closest names, or ''."""
    import difflib
    near = difflib.get_close_matches(name, list(choices), n=3, cutoff=0.6)
    return f" (did you mean {', '.join(near)}?)" if near else ""
