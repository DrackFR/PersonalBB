"""Regenerate the mirrored part of apps/desktop/src/theme-shape.css from the "modern" theme rules.

The terminal / navy / dark themes take the same shapes and components as "modern" (user's request, 2026-10-31). Rather
than copy the modern rules by hand, this script reads the rules scoped to [data-theme^="modern"] in the files below,
rescopes them to html:root:not([data-theme^="modern"]):not([data-theme="classic"]) and swaps the modern colour helpers (--m-*) for the per-theme
helpers (--t-*) defined at the top of theme-shape.css. Rules that only exist for one modern variant
([data-theme="modern"] / [data-theme="modern-light"]) are left out, and so are modern's recolourings of the terminal's
hard-coded SVG / function colours (the three themes keep their own).

Run from the repo root after the modern theme changes:  python scripts/theme-shape-mirror.py
"""
import re
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "apps" / "desktop" / "src"
TARGET = SRC / "theme-shape.css"
BEGIN = "/* ==== BEGIN MIRROR"
END = "/* ==== END MIRROR"
MODERN = ':root[data-theme^="modern"]'
SCOPE = 'html:root:not([data-theme^="modern"]):not([data-theme="classic"])'

# (file, first line marker, end marker or None) — only the part of shell.css with the modern component rules
SOURCES = [
    ("shell/shell.css", "/* frame */", "/* ==== older function CSS"),
    ("shell/search.css", None, None),
    ("shell/gallery.css", None, None),
    ("functions/ai.css", None, None),
    ("functions/chartreplay.css", None, None),
    ("functions/paper.css", None, None),
]
SKIP = ("svg >", ".covchip > span")  # modern repaints of terminal colours: the three themes keep their own

# accent fills written with fallbacks (ai.css): var(--m-acc, var(--accent)) as a background, --m-acc-ink / --m-acc-hi
RE_SUBS = [
    (r"background: var\(--m-acc, var\(--accent\)\)", "background: var(--t-fill)"),
    (r"var\(--m-acc-hi(?:, var\(--accent\))?\)", "var(--t-fill-hi)"),
    (r"var\(--m-acc-ink(?:, [^()]*)?\)", "var(--t-on-fill)"),
]
BODY_SUBS = [
    ("background: var(--m-acc) !important; color: var(--m-acc-ink) !important", "background: var(--t-fill) !important; color: var(--t-on-fill) !important"),
    ("background: var(--m-acc); color: var(--m-acc-ink)", "background: var(--t-fill); color: var(--t-on-fill)"),
    ("background-color: var(--m-acc)", "background-color: var(--t-fill)"),
    ("var(--m-acc-hi)", "var(--t-fill-hi)"),
    ("var(--m-acc-ink)", "var(--t-on-fill)"),
    ("var(--accent)", "var(--t-acc-text)"),
    ("var(--bg-hover)", "var(--t-hover)"),
    ("--m-", "--t-"),
]


def blocks(css: str):
    """Top-level (comment, selector, body) blocks; @-rules are yielded whole and skipped by the caller."""
    i, n = 0, len(css)
    pending_comment = ""
    while i < n:
        if css.startswith("/*", i):
            j = css.index("*/", i) + 2
            pending_comment = css[i:j]
            i = j
            continue
        if css[i].isspace():
            i += 1
            continue
        j = css.index("{", i)
        sel = css[i:j].strip()
        depth, k = 1, j + 1
        while depth:
            if css.startswith("/*", k):
                k = css.index("*/", k) + 2
                continue
            depth += {"{": 1, "}": -1}.get(css[k], 0)
            k += 1
        yield pending_comment, sel, css[j + 1:k - 1]
        pending_comment = ""
        i = k


def split_selectors(sel: str):
    """Split a selector list at top-level commas (not inside :is(...) / :not(...))."""
    parts, depth, cur = [], 0, ""
    for ch in sel:
        depth += {"(": 1, ")": -1}.get(ch, 0)
        if ch == "," and depth == 0:
            parts.append(cur.strip())
            cur = ""
        else:
            cur += ch
    return parts + [cur.strip()]


def mirror() -> str:
    out = []
    for name, start, stop in SOURCES:
        css = (SRC / name).read_text(encoding="utf-8")
        if start:
            css = css[css.index(start):css.index(stop) if stop else None]
        out.append(f"/* ---- from {name} ---- */")
        # the source comments describe the modern colours (blue, bluish), so they are not copied
        for _comment, sel, body in blocks(css):
            if sel.startswith("@"):
                continue
            parts = split_selectors(sel)
            if not all(p.startswith(MODERN) for p in parts) or any(s in sel for s in SKIP):
                continue
            new_sel = ",\n".join(SCOPE + p[len(MODERN):] for p in parts)
            if "table.grid tr:hover td" in sel:
                body = body.replace("var(--bg-hover)", "var(--t-row-hover)")
            for a, b in BODY_SUBS[:3]:  # whole fill declarations first, before their parts are rewritten
                body = body.replace(a, b)
            for a, b in RE_SUBS:
                body = re.sub(a, b, body)
            for a, b in BODY_SUBS[3:]:
                body = body.replace(a, b)
            out.append(f"{new_sel} {{{body}}}")
    return "\n".join(out) + "\n"


def main():
    text = TARGET.read_text(encoding="utf-8")
    a = text.index(BEGIN)
    a = text.index("\n", a) + 1
    b = text.index(END)
    TARGET.write_text(text[:a] + mirror() + text[b:], encoding="utf-8", newline="\n")
    used = set(re.findall(r"var\((--t-[\w-]+)", text[:a] + mirror()))
    defined = set(re.findall(r"(--t-[\w-]+)\s*:", text))
    missing = sorted(used - defined)
    print("mirrored; undefined --t-* helpers:", missing or "none")


if __name__ == "__main__":
    main()
