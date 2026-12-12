"""SRCH (fixed-income search) and COMB (bond comparables) over the free Brazilian sources DEB already reads.

SRCH filters the SND characteristics file (every registered debenture) joined with ANBIMA's latest indicative rates,
the issuer's CVM sector (cadastro of listed companies, by CNPJ) and, on request, the Tesouro Direto bonds on sale. A
query can be typed as words, as the terminal's autocomplete builds it:

    ipca 5-10a incentivada setor:energia            IPCA+ debentures maturing in 5 to 10 years, Law 12.431, energy
    di vale 3a                                       DI debentures of issuers named "vale", about 3 years
    tesouro ipca 10a                                 IPCA+ debentures and Tesouro IPCA+ bonds of about 10 years

COMB takes one debenture and lists the issuer's other bonds and comparable bonds (same kind of indexer, similar
duration, same sector first), each with the latest differential to the target and the statistics of that differential
over the common ANBIMA history kept locally (range, mean, std, z, number of dates). ANBIMA publishes only the last 5
business days, so that history grows while the worker reads the daily files (debentures.start_poller / DEB).

Not available from free sources: credit ratings (so no "investment grade" filter), option-adjusted or Z-spreads.

Routes: GET /api/srch, /api/srch/suggest, /api/comb/<code>."""

from __future__ import annotations

import math
import re
import unicodedata
from datetime import date

from . import debentures as deb
from . import store

MAX_ROWS = 300
INDEX_WORDS = {"IPCA": "IPCA", "IPCA+": "IPCA", "DI": "DI", "CDI": "DI", "PRE": "PRE", "PRÉ": "PRE", "PREFIXADO": "PRE",
               "IGPM": "IGP-M", "IGP-M": "IGP-M"}
NO_RATING = ("Rating de crédito não tem fonte gratuita: não há filtro de grau de investimento.",
             "Credit ratings have no free source: there is no investment-grade filter.")


def _plain(s) -> str:
    return unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().upper()


def kind_of_label(label) -> str | None:
    """Kind of indicative rate behind an indexer label: ipca, igpm, di_spread, di_pct, pre (same rules as pql.bonds)."""
    s = _plain(label).replace(" ", "")
    if not s:
        return None
    if "IPCA" in s:
        return "ipca"
    if "IGP" in s:
        return "igpm"
    if "DI" in s:
        if re.match(r"^DI\+|^CDI\+", s) or (s.startswith("100%") and "+" in s):
            return "di_spread"
        return "di_pct" if "%" in s else "di_spread"
    if s.startswith("PRE") or "PREFIX" in s or "(PRE)" in s:
        return "pre"
    return None


def years_to(maturity, today: date | None = None) -> float | None:
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", str(maturity or ""))
    if not m:
        return None
    return round(((date(*map(int, m.groups())) - (today or date.today())).days) / 365.25, 2)


# ------------------------------------------------------------------ query language (pure)

def parse_query(text: str) -> dict:
    """Words of a SRCH query -> filters: index (IPCA/DI/PRE/IGP-M), years (lo, hi) from '10a', '5-10a', '10y', '10 anos'
    (a single number means ±1 year), incent (incentivada / 12431), rated (anbima / taxa), tesouro (tesouro / td),
    all (todas / vencidas), sector ('setor:energia' or 'setor:"energia eletrica"'), min_out (R$ million, 'saldo>500')
    and q (the remaining words: issuer name, code, ISIN, share ticker or CNPJ)."""
    f: dict = {}
    rest = []
    text = str(text or "")
    for m in re.finditer(r'setor:"([^"]+)"|setor:(\S+)', text, re.I):
        f["sector"] = (m.group(1) or m.group(2)).replace("_", " ")
    text = re.sub(r'setor:"[^"]+"|setor:\S+', " ", text, flags=re.I)
    text = re.sub(r"(\d+(?:[.,]\d+)?)\s*(anos?|years?|y|a)\b", r"\1a", text, flags=re.I)
    for w in text.split():
        u = _plain(w).strip(",;")
        if not u:
            continue
        if u in INDEX_WORDS:
            f["index"] = INDEX_WORDS[u]
        elif m := re.fullmatch(r"(\d+(?:[.,]\d+)?)-(\d+(?:[.,]\d+)?)A", u):
            f["years"] = (float(m.group(1).replace(",", ".")), float(m.group(2).replace(",", ".")))
        elif m := re.fullmatch(r"(\d+(?:[.,]\d+)?)A", u):
            y = float(m.group(1).replace(",", "."))
            f["years"] = (max(0.0, y - 1), y + 1)
        elif m := re.fullmatch(r"SALDO>(\d+(?:[.,]\d+)?)", u):
            f["min_out"] = float(m.group(1).replace(",", "."))
        elif u in ("INCENTIVADA", "INCENTIVADAS", "12431", "12.431", "INCENT"):
            f["incent"] = True
        elif u in ("ANBIMA", "TAXA", "COTADA", "COTADAS"):
            f["rated"] = True
        elif u in ("TESOURO", "TD", "NTNB", "NTN-B"):
            f["tesouro"] = True
        elif u in ("TODAS", "VENCIDAS", "ALL"):
            f["all"] = True
        else:
            rest.append(w.strip(",;"))
    if rest:
        f["q"] = " ".join(rest)
    return f


def _sectors_by_cnpj() -> dict[str, str]:
    try:
        rows = store.rows("SELECT cnpj, sector FROM company WHERE cnpj IS NOT NULL AND sector IS NOT NULL AND sector != ''")
    except Exception:  # noqa: BLE001 — sector is an extra column, never a reason to fail the search
        return {}
    return {re.sub(r"\D", "", r["cnpj"]): r["sector"].strip() for r in rows if r.get("cnpj")}


CODE_RE = re.compile(r"^(?=.*\d)[A-Z0-9]{5,12}$")


def _code_list(q: str) -> set[str] | None:
    """Several debenture codes or ISINs typed (or dropped) together: the set, else None."""
    words = [w.strip(",;").upper() for w in str(q or "").split() if w.strip(",;")]
    if len(words) > 1 and all(CODE_RE.match(w) for w in words):
        return set(words)
    return None


def _matches_text(r: dict, q: str, cnpj_of_ticker: str | None) -> bool:
    codes = _code_list(q)
    if codes is not None:
        return r.get("code") in codes or (r.get("isin") or "").upper() in codes
    term = q.strip().upper()
    digits = re.sub(r"\D", "", term)
    if cnpj_of_ticker:
        return r.get("cnpj") == cnpj_of_ticker
    if len(digits) == 14:
        return r.get("cnpj") == digits
    if re.fullmatch(r"BR[A-Z0-9]{9}\d", term):
        return (r.get("isin") or "").upper() == term
    if r.get("code") == term or (r.get("code") or "").startswith(term):
        return True
    return all(w in _plain(r.get("issuer")) for w in _plain(q).split())


def filter_rows(rows: list[dict], f: dict, anbima: dict, sectors: dict, today: date | None = None,
                cnpj_of_ticker: str | None = None) -> list[dict]:
    """SND rows (+ latest ANBIMA by code, sector by CNPJ) that pass the filters of parse_query(), as result rows."""
    out = []
    sec = _plain(f.get("sector")) if f.get("sector") else None
    for r in rows:
        if not f.get("all") and not r.get("active"):
            continue
        a = anbima.get(r["code"]) or {}
        label = a.get("index_label") or r.get("indexer")
        if f.get("index") and not _plain(r.get("index")).replace("-", "").startswith(_plain(f["index"]).replace("-", "")):
            continue
        y = years_to(r.get("maturity"), today)
        if f.get("years") and (y is None or not f["years"][0] <= y <= f["years"][1]):
            continue
        if f.get("incent") and not r.get("incentivized"):
            continue
        if f.get("rated") and a.get("rate") is None:
            continue
        if f.get("min_out") and (r.get("outstanding") or 0) < f["min_out"] * 1e6:
            continue
        sector = sectors.get(r.get("cnpj") or "")
        if sec and sec not in _plain(sector):
            continue
        if f.get("q") and not _matches_text(r, f["q"], cnpj_of_ticker):
            continue
        out.append({"kind": "DEB", "code": r["code"], "issuer": r.get("issuer"), "cnpj": r.get("cnpj"), "sector": sector,
                    "isin": r.get("isin"), "index": r.get("index"), "indexer": label, "rate_kind": kind_of_label(label),
                    "maturity": r.get("maturity"), "years": y, "outstanding": r.get("outstanding"),
                    "incentivized": bool(r.get("incentivized")), "active": bool(r.get("active")),
                    "rate": a.get("rate"), "pu": a.get("pu"), "pct_par": a.get("pct_par"),
                    "duration": round(a["duration"] / 252, 2) if a.get("duration") else None, "anbima_date": a.get("date")})
    out.sort(key=lambda x: (x["rate"] is None, -(x["outstanding"] or 0)))
    return out


def tesouro_rows(titles: list[dict], f: dict, today: date | None = None) -> list[dict]:
    """Tesouro Direto bonds on sale that pass the index / years filters, in the SRCH row shape."""
    want = {"IPCA": "ipca", "PRE": "prefixado", "DI": "selic"}.get(f.get("index") or "")
    out = []
    for t in titles:
        ind = str(t.get("indexer") or "").lower()
        if want and ind != want:
            continue
        y = years_to(t.get("maturity"), today)
        if f.get("years") and (y is None or not f["years"][0] <= y <= f["years"][1]):
            continue
        out.append({"kind": "TD", "code": t.get("symbol"), "issuer": "Tesouro Nacional", "sector": "Governo",
                    "indexer": t.get("name"), "rate_kind": {"ipca": "ipca", "prefixado": "pre", "selic": "di_pct"}.get(ind),
                    "maturity": t.get("maturity"), "years": y, "rate": t.get("buy_rate"), "pu": t.get("buy_price"),
                    "outstanding": None, "incentivized": False, "active": True, "duration": None})
    return out


def search(text: str = "", **overrides) -> dict:
    f = parse_query(text)
    f.update({k: v for k, v in overrides.items() if v not in (None, "", False)})
    rows, meta = deb.snd()
    anb, anb_date, errors = deb.anbima_latest()
    cnpj_t = None
    if f.get("q") and re.fullmatch(r"[A-Z]{4}\d{1,2}[A-Z]?", f["q"].strip().upper()) \
            and not any(r["code"] == f["q"].strip().upper() for r in rows):
        cnpj_t, _ = deb.cnpj_for(f["q"].strip().upper())
    out = filter_rows(rows, f, anb, _sectors_by_cnpj(), cnpj_of_ticker=cnpj_t)
    if f.get("tesouro"):
        try:
            from . import tesouro
            out += tesouro_rows(tesouro.current().get("titles") or [], f)
        except Exception as e:  # noqa: BLE001 — the debentures still answer
            errors.append(f"Tesouro: {e}")
    return {"query": text, "filters": {k: list(v) if isinstance(v, tuple) else v for k, v in f.items()},
            "count": len(out), "rows": out[:MAX_ROWS], "truncated": len(out) > MAX_ROWS, "anbima_date": anb_date,
            "source": "SND (debentures.com.br) + ANBIMA + CVM cadastro" + (" + Tesouro Direto" if f.get("tesouro") else ""),
            "ingested_at": meta.get("fetched_at"), "stale": bool(meta.get("stale")), "errors": errors, "notes": list(NO_RATING)}


def suggest(text: str = "", limit: int = 12) -> dict:
    """Completions for the last word of a SRCH query: filter words, issuers, sectors and codes that start with it."""
    words = str(text or "").split(" ")
    last = words[-1] if words else ""
    head = " ".join(words[:-1]).strip()
    u = _plain(last)
    out: list[dict] = []

    def add(value, label, kind):
        if len(out) < limit and all(o["value"] != value for o in out):
            out.append({"value": (head + " " + value).strip(), "label": label, "kind": kind})

    fixed = [("ipca", "IPCA+", "index"), ("di", "DI / CDI", "index"), ("pre", "Prefixado", "index"), ("igpm", "IGP-M", "index"),
             ("incentivada", "Incentivada (Lei 12.431)", "flag"), ("anbima", "Com taxa ANBIMA", "flag"),
             ("tesouro", "Incluir Tesouro Direto", "flag"), ("todas", "Incluir vencidas", "flag"),
             ("5a", "≈ 5 anos", "years"), ("10a", "≈ 10 anos", "years"), ("2-5a", "2 a 5 anos", "years"),
             ("5-10a", "5 a 10 anos", "years"), ("10-30a", "10 a 30 anos", "years"), ("saldo>500", "Saldo > R$ 500 mi", "flag")]
    if not u:
        for v, label, k in fixed[:8]:
            add(v, label, k)
        return {"query": text, "suggestions": out}
    for v, label, k in fixed:
        if _plain(v).startswith(u) or _plain(label).startswith(u):
            add(v, label, k)
    if u.startswith("SETOR:") or len(u) >= 3:
        needle = u.split(":", 1)[1] if u.startswith("SETOR:") else u
        for s in sorted(set(_sectors_by_cnpj().values())):
            if needle and needle in _plain(s):
                add(f'setor:"{s.lower()}"' if " " in s else f"setor:{s.lower()}", f"Setor: {s}", "sector")
    if len(u) >= 2:
        try:
            rows, _ = deb.snd()
        except Exception:  # noqa: BLE001
            rows = []
        issuers = sorted({r["issuer"] for r in rows if r.get("active") and r.get("issuer") and _plain(r["issuer"]).startswith(u)})
        for i in issuers[:6]:
            add(i.split(" - ")[0].split()[0].lower() if len(i.split()) > 3 else i.lower(), f"Emissor: {i}", "issuer")
        for r in rows:
            if r.get("active") and r["code"].startswith(u):
                add(r["code"], f"{r['code']} · {r.get('issuer') or ''}", "code")
    return {"query": text, "suggestions": out}


# ------------------------------------------------------------------ COMB

def diff_stats(target: list[tuple[str, float]], other: list[tuple[str, float]], window: int = 60) -> dict:
    """Statistics of target − other over their common dates (last `window` of them): n, last, min, max, mean, std, z."""
    o = dict(other)
    d = [(day, v - o[day]) for day, v in target if day in o and v is not None and o[day] is not None]
    d = d[-window:] if window else d
    xs = [v for _, v in d]
    n = len(xs)
    if not n:
        return {"n": 0, "last": None, "min": None, "max": None, "mean": None, "std": None, "z": None, "first": None}
    mean = sum(xs) / n
    std = math.sqrt(sum((x - mean) ** 2 for x in xs) / (n - 1)) if n > 1 else None
    return {"n": n, "last": xs[-1], "min": min(xs), "max": max(xs), "mean": mean, "std": std,
            "z": (xs[-1] - mean) / std if std else None, "first": d[0][0]}


def _history(codes: list[str]) -> dict[str, list[tuple[str, float]]]:
    if not codes:
        return {}
    out: dict[str, list] = {c: [] for c in codes}
    marks = ",".join("?" * len(codes))
    for r in deb._db().execute(f"SELECT code, date, rate FROM anbima_deb WHERE code IN ({marks}) AND rate IS NOT NULL "
                               f"ORDER BY date", codes).fetchall():
        out[r["code"]].append((r["date"], r["rate"]))
    return out


def comparables(target: dict, candidates: list[dict], n: int = 12) -> list[dict]:
    """Bonds like the target: same kind of indexer, an ANBIMA rate, duration within ±35% (or maturity within ±2 years
    when a duration is missing), other issuers; same sector first, then the closest duration, then the largest
    outstanding."""
    kind, dur, yrs = target.get("rate_kind"), target.get("duration"), target.get("years")
    out = []
    for r in candidates:
        if r["code"] == target["code"] or r.get("cnpj") == target.get("cnpj") or r.get("rate") is None:
            continue
        if kind and r.get("rate_kind") != kind:
            continue
        if dur and r.get("duration"):
            if abs(r["duration"] - dur) > 0.35 * dur:
                continue
            gap = abs(r["duration"] - dur)
        elif yrs is not None and r.get("years") is not None:
            if abs(r["years"] - yrs) > 2:
                continue
            gap = abs(r["years"] - yrs)
        else:
            continue
        same = bool(target.get("sector")) and r.get("sector") == target.get("sector")
        out.append((not same, round(gap, 2), -(r.get("outstanding") or 0), r))
    out.sort(key=lambda x: x[:3])
    return [dict(r, same_sector=not s) for s, _, _, r in out[:n]]


def comb(code: str, window: int = 60, n: int = 12) -> dict:
    c = code.strip().upper()
    rows, meta = deb.snd()
    anb, anb_date, errors = deb.anbima_latest()
    sectors = _sectors_by_cnpj()
    allrows = filter_rows(rows, {"all": True}, anb, sectors)
    target = next((r for r in allrows if r["code"] == c), None)
    if target is None:
        raise LookupError(f"{c}: debênture não encontrada no SND / debenture not found in the SND")
    active = [r for r in allrows if r["active"]]
    issuer = [r for r in active if r.get("cnpj") and r["cnpj"] == target.get("cnpj") and r["code"] != c]
    issuer.sort(key=lambda r: (r.get("years") is None, r.get("years") or 0))
    comps = comparables(target, active, n)
    hist = _history([c] + [r["code"] for r in issuer + comps])
    own = hist.get(c, [])

    def stats(r):
        s = diff_stats(own, hist.get(r["code"], []), window)
        return {**r, "diff": (target["rate"] - r["rate"]) if target.get("rate") is not None and r.get("rate") is not None else None,
                "hist": s}

    notes = list(NO_RATING)
    if len(own) < 20:
        notes.append(f"{c}: só {len(own)} dias de taxa ANBIMA gravados localmente; as estatísticas do diferencial ficam "
                     "mais confiáveis com o tempo (a ANBIMA publica só os últimos 5 dias úteis).")
    if target.get("rate_kind") in ("ipca", "di_spread", "di_pct", "pre", "igpm"):
        notes.append("Diferencial = taxa do alvo − taxa do comparável, em pontos percentuais (mesmo tipo de indexador).")
    return {"code": c, "target": {**target, "history_days": len(own)}, "issuer": [stats(r) for r in issuer],
            "comparables": [stats(r) for r in comps], "window": window, "anbima_date": anb_date,
            "source": "SND (debentures.com.br) + ANBIMA (histórico local) + CVM cadastro", "ingested_at": meta.get("fetched_at"),
            "stale": bool(meta.get("stale")), "errors": errors, "notes": notes}


# ------------------------------------------------------------------ routes

def _f(x):
    try:
        return float(str(x).replace(",", "."))
    except (TypeError, ValueError):
        return None


def h_srch(q):
    """q: q= (query words, see parse_query), index=, ymin=, ymax=, incent=1, rated=1, tesouro=1, all=1, sector=, min_out="""
    years = (_f(q.get("ymin")) or 0.0, _f(q.get("ymax")) or 100.0) if q.get("ymin") or q.get("ymax") else None
    return search(q.get("q") or "", index=q.get("index"), years=years, incent=q.get("incent") == "1",
                  rated=q.get("rated") == "1", tesouro=q.get("tesouro") == "1", all=q.get("all") == "1",
                  sector=q.get("sector"), min_out=_f(q.get("min_out")))


def h_suggest(q):
    return suggest(q.get("q") or "", int(q.get("limit") or 12))


def h_comb(q, code):
    """q: window=60 (common ANBIMA dates in the statistics), n=12 (comparables)."""
    return comb(code, max(5, min(int(q.get("window") or 60), 750)), max(1, min(int(q.get("n") or 12), 40)))


ROUTES_GET = [
    (r"^/api/srch$", h_srch),
    (r"^/api/srch/suggest$", h_suggest),
    (r"^/api/comb/([A-Za-z0-9]+)$", h_comb),
]
