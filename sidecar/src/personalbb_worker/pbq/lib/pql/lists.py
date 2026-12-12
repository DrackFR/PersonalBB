"""Lists of securities: the text of a list field, what each id looks like, and which ids the worker knows.

    pql.lists.parse("PETR4\\nVALE3, ITUB4")          -> ['PETR4', 'VALE3', 'ITUB4']
    pql.lists.kind_of("BRPETRDBS036")                -> 'isin'
    pql.lists.identify(pq, ids, "equity")            -> [{'id', 'ok', 'name', 'kind', 'note'}…]

The terminal drags whole lists into notebooks (docs/pbquant-lists.md); the same rules read them in TypeScript
(apps/desktop/src/listdrag-core.ts) and in the browser (pbq/theme/labextension/static/pbqwidgets.js). Stdlib only.
"""

from __future__ import annotations

import re

ID_RE = re.compile(r"^[A-Za-z0-9^][A-Za-z0-9.\-:^_/=]{0,63}$")
MAX_ITEMS = 2000


def clean_id(s) -> str | None:
    """An id without surrounding quotes or a trailing comma; None when it cannot be an id."""
    v = re.sub(r"^[\"'`]+|[\"'`,;]+$", "", str(s).strip())
    return v if ID_RE.match(v) else None


def parse(text) -> list[str]:
    """Ids of a text: one per line or separated by commas, semicolons, tabs or spaces; repeats dropped (case-blind).
    A table pasted from Excel (most lines with a tab) keeps the first cell of each line. A list or tuple is read as
    already split."""
    if isinstance(text, (list, tuple, set)):
        text = "\n".join(str(x) for x in text)
    lines = str(text or "").splitlines()
    tabbed = sum(1 for line in lines if "\t" in line) >= max(2, len(lines) / 2)
    out, seen = [], set()
    for line in lines:
        parts = [line.split("\t")[0]] if tabbed else re.split(r"[,;\t ]+", line)
        for p in parts:
            if not p.strip():
                continue
            v = clean_id(p)
            if v and v.upper() not in seen:
                seen.add(v.upper())
                out.append(v)
                if len(out) >= MAX_ITEMS:
                    return out
    return out


def rejected(text) -> list[str]:
    """Words of a text that are not ids (shown to the user next to a list field)."""
    bad = []
    for p in re.split(r"[,;\t \r\n]+", str(text or "")):
        if p.strip() and not clean_id(p):
            bad.append(p.strip()[:40])
    return bad[:50]


def _isin_ok(code: str) -> bool:
    """ISIN check digit (Luhn over the letters turned into numbers)."""
    digits = "".join(str(int(c, 36)) for c in code[:-1])
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2 == 0:
            d *= 2
            d = d - 9 if d > 9 else d
        total += d
    return (10 - total % 10) % 10 == int(code[-1])


def _cusip_ok(code: str) -> bool:
    """CUSIP check digit (letters count 10..35, every second value doubled, digits summed)."""
    total = 0
    for i, ch in enumerate(code[:8]):
        v = int(ch) if ch.isdigit() else ord(ch) - 55
        if i % 2:
            v *= 2
        total += v // 10 + v % 10
    return (10 - total % 10) % 10 == int(code[8])


def kind_of(sid: str) -> str:
    """What an id looks like: isin, cnpj, figi, cusip, tesouro (tesouro-ipca-15052035), b3 (PETR4, TAEE11; also
    debenture codes like PETR16, which share that shape), us (AAPL.US), crypto, index (^BVSP), series (SGS:432,
    FRED:…), eco (ECO:BR:IPCA) or unknown."""
    s = str(sid).strip()
    u = s.upper()
    if re.fullmatch(r"[A-Z]{2}[A-Z0-9]{9}\d", u) and _isin_ok(u):
        return "isin"
    if u.startswith("TESOURO-"):
        return "tesouro"
    if re.fullmatch(r"\d{14}", re.sub(r"[./\-]", "", u)) and re.fullmatch(r"[\d./\-]{14,18}", u):
        return "cnpj"
    if re.fullmatch(r"BBG[A-Z0-9]{9}", u):
        return "figi"
    if u.startswith("^"):
        return "index"
    if u.startswith("ECO:"):
        return "eco"
    if re.fullmatch(r"[A-Z]+:.+", u):
        return "series"
    if u.endswith(".US"):
        return "us"
    if u.endswith(".CRYPTO") or re.fullmatch(r"[A-Z]{2,6}-[A-Z]{3}", u):
        return "crypto"
    if re.fullmatch(r"[A-Z]{4}\d{1,2}[A-Z]?", u):
        return "b3"
    if re.fullmatch(r"[0-9]{3}[0-9A-Z]{5}[0-9]", u) and _cusip_ok(u):
        return "cusip"
    return "unknown"


def identify(svc, ids, kind: str = "equity") -> list[dict]:
    """Which ids the worker knows, before a calculation: [{id, ok, name, kind, note}] in the order given.

    kind 'equity' asks the security's name (pq.data.name), 'fund' the fund name, 'bond' the debenture issuer, resolves
    ISINs to debenture codes and checks Tesouro symbols (rows then also carry 'code', the id to ask data with; see
    _identify_bonds). An id the worker does not answer for is ok=False with the worker's message (or "não encontrado")."""
    from .model import Request  # late: keeps this module importable alone
    ids = parse(ids)
    if not ids:
        return []
    if kind == "bond":
        return _identify_bonds(svc, ids)
    item = {"equity": "name", "bond": "deb_issuer", "fund": "fund_name"}.get(kind, "name")
    if kind == "fund":
        ids = ["".join(ch for ch in i if ch.isdigit()) or i for i in ids]
    req = Request(ids, {"name": getattr(svc.data, item)()})
    res = svc.execute(req)
    r = res[0]
    names = {row["ID"]: row.get("name") for row in r.rows()}
    out = []
    for i in ids:
        name = names.get(i)
        ok = name not in (None, "")
        out.append({"id": i, "ok": ok, "name": name if ok else None, "kind": kind_of(i),
                    "note": None if ok else (r.errors.get(i) or "não encontrado / not found")})
    return out


NO_FREE_ID = ("FIGI/CUSIP: sem fonte gratuita para títulos brasileiros; use o código da debênture (PETR16), o ISIN (BR…) "
              "ou o símbolo do Tesouro / FIGI/CUSIP: no free source for Brazilian bonds; use the debenture code, the ISIN or "
              "the Tesouro symbol")


def _identify_bonds(svc, ids: list[str]) -> list[dict]:
    """Bonds: debenture codes (issuer from the worker), ISINs (resolved to the debenture code with /api/deb?q=ISIN),
    Tesouro symbols (on sale, or with a recent history in Tesouro Transparente). Each row also has 'code', the id to
    ask data with (the resolved code for an ISIN), or None."""
    from datetime import date, timedelta
    from .model import Request

    out: dict[str, dict] = {}
    debs, tds = [], []
    for i in ids:
        k = kind_of(i)
        if k in ("figi", "cusip"):
            out[i] = {"id": i, "ok": False, "name": None, "kind": k, "code": None, "note": NO_FREE_ID}
        elif k == "isin":
            try:
                ans = svc.transport.get("/api/deb", {"q": i.upper(), "all": "1"})
                rows = (ans or {}).get("rows") or []
            except Exception as exc:  # noqa: BLE001 - reported on the row
                rows, err = [], str(exc)
            else:
                err = None
            if rows:
                r = rows[0]
                out[i] = {"id": i, "ok": True, "name": r.get("issuer"), "kind": "isin", "code": r.get("code"),
                          "note": f"ISIN → {r.get('code')}"}
            else:
                out[i] = {"id": i, "ok": False, "name": None, "kind": "isin", "code": None,
                          "note": err or "ISIN sem debênture no SND (CRI/CRA e títulos públicos não são buscados por ISIN) / "
                                         "ISIN without a debenture in the SND"}
        elif k == "tesouro":
            tds.append(i)
        else:
            debs.append(i)
    if debs:
        r = svc.execute(Request(debs, {"name": svc.data.deb_issuer()}))[0]
        names = {row["ID"]: row.get("name") for row in r.rows()}
        for i in debs:
            ok = names.get(i) not in (None, "")
            out[i] = {"id": i, "ok": ok, "name": names.get(i) if ok else None, "kind": kind_of(i), "code": i if ok else None,
                      "note": None if ok else (r.errors.get(i) or "não encontrado / not found")}
    if tds:
        r = svc.execute(Request(tds, {"name": svc.data.td_name()}))[0]
        names = {row["ID"]: row.get("name") for row in r.rows()}
        start = (date.today() - timedelta(days=45)).isoformat()
        for i in tds:
            name, note = names.get(i), None
            if not name:  # not on sale: an old bond still has a history
                try:
                    h = svc.transport.get("/api/tesouro/history", {"title": i.lower(), "start": start})
                    if (h or {}).get("points"):
                        name, note = h.get("name") or i, "fora da lista à venda; histórico disponível / not on sale; history available"
                except Exception as exc:  # noqa: BLE001
                    note = str(exc)
            out[i] = {"id": i, "ok": bool(name), "name": name or None, "kind": "tesouro", "code": i if name else None,
                      "note": note if name else (note or "título do Tesouro não encontrado / Tesouro bond not found")}
    return [out[i] for i in ids]


def summary(rows: list[dict], lang: str = "pt") -> str:
    """One line for a list field: '12 identificados · 1 não encontrado: XPTO3'."""
    good = [r for r in rows if r.get("ok")]
    bad = [r["id"] for r in rows if not r.get("ok")]
    if lang == "en":
        text = f"{len(good)} identified"
        return text + (f" · {len(bad)} not found: {', '.join(bad[:8])}{'…' if len(bad) > 8 else ''}" if bad else "")
    text = f"{len(good)} identificado{'s' if len(good) != 1 else ''}"
    return text + (f" · {len(bad)} não encontrado{'s' if len(bad) != 1 else ''}: {', '.join(bad[:8])}"
                   f"{'…' if len(bad) > 8 else ''}" if bad else "")
