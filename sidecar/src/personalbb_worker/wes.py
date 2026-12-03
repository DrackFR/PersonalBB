"""ECST — World Economic Statistics: concept trees per country and a period table of any concept.

Routes (all public data, read-only):
- /api/econ/wes/countries  countries with a tree (US and BR curated, any other from OECD + IMF WEO + World Bank)
- /api/econ/wes/tree       the concept tree of a country (category -> concept -> series)
- /api/econ/wes/table      one node of the tree as a table: rows = sections and series, columns = periods (newest
                           first), with a transformation, a frequency, a period range, a source filter and, for the
                           University of Michigan survey, the demographic breakdown tabs
- /api/econ/wes/search     concepts of the tree matching a text, with ECON search as a fallback
- /api/econ/wes/series     a University of Michigan series (UMICH: ticker) for charts; other tickers open in SERIES

Sources: FRED (keyless graph CSV, sources/fred.public_many), University of Michigan (sources/umich.py), BCB SGS (date
range form, two requests at a time), Ipeadata (https), OECD SDMX (one query per flow and country, cached in "wes"),
IMF WEO (annual, projections flagged) and World Bank WDI. Missing values stay null ("—") with the reason in `error`
or `note`; nothing is filled with zero. Frequency conversion is the period average (complete periods only for monthly
and quarterly inputs, except an ended period short of one sub-period the source never published, flagged "gap";
daily and weekly averages of the running period are flagged "partial").
"""

import json
import random
import threading
import zlib
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from functools import partial

from . import admission, config, ecst, net, store
from . import wes_trees as T
from .kvcache import cached
from .net import SourceError
from .sources import fred, oecd, sdmx, umich, worldbank

TTL_OECD = 12 * 3600
RANK = {"D": 0, "W": 1, "M": 2, "Q": 3, "A": 4}
PPY = {"M": 12, "Q": 4, "A": 1}
SPAN = {"M": 12, "Q": 8, "A": 6}  # default number of period columns
MAX_COLUMNS = 360
TRANSFORMS = {
    "value": ("Valor", "Value"),
    "mom": ("Variação no período (%)", "% change, period over period"),
    "yoy": ("Variação em 12 meses (% a/a)", "% change, year over year"),
    "diff": ("Diferença no período", "Difference, period over period"),
    "ann": ("Variação anualizada (%)", "% change, annualised"),
}
FREQS = {"M": ("Mensal", "Monthly"), "Q": ("Trimestral", "Quarterly"), "A": ("Anual", "Annual")}
BREAKDOWNS = ["all", *umich.TABS]
MONTHS_PT = ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"]
MONTHS_EN = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
# UMich subset group suffix -> (breakdown tab, finest frequency that has it)
GROUP_TAB = {
    **{g: ("age", "M") for g in ("a1834", "a3554", "a5597")}, **{g: ("age", "Q") for g in ("a3544", "a4554", "a5564", "a6597")},
    **{g: ("region", "M") for g in ("w", "nc", "ne", "s")}, "m": ("gender", "M"), "f": ("gender", "M"),
    **{g: ("income", "M") for g in ("y13", "y23", "y33")}, **{g: ("income", "Q") for g in ("y14", "y24", "y34", "y44")},
    **{g: ("income", "A") for g in ("y15", "y25", "y35", "y45", "y55")},
    **{g: ("education", "M") for g in ("ehs", "esc", "ecd")}, "egs": ("education", "Q"),
}
_SEM = {k: threading.BoundedSemaphore(2) for k in (T.FRED, T.SGS, T.IPEA, T.IMF, T.WB)}
LEGEND = [
    {"mark": "*", "label": ["Unidade ou escala diferente da primeira série da tabela", "Different magnitude or unit than the table's first series"]},
    {"mark": "—", "label": ["Sem dado no período (motivo em error/note)", "No data for the period (reason in error/note)"]},
    {"mark": "proj", "label": ["Projeção (FMI WEO)", "Projection (IMF WEO)"]},
    {"mark": "prelim", "label": ["Leitura preliminar (UMich)", "Preliminary reading (UMich)"]},
    {"mark": "partial", "label": ["Período em curso: média parcial", "Running period: partial average"]},
    {"mark": "gap", "label": ["Média sem um subperíodo que a fonte não publicou", "Average with one sub-period the source never published"]},
]


# ------------------------------------------------------------------ periods (pure)

def ordinal(day: str, f: str) -> int:
    """Period index of an ISO date: M = 12*y + m-1, Q = 4*y + q-1, A = y (consecutive periods differ by 1)."""
    y = int(day[:4])
    m = int(day[5:7]) if len(day) >= 7 else 1
    return {"M": 12 * y + m - 1, "Q": 4 * y + (m - 1) // 3, "A": y}[f]


def period_key(k: int, f: str) -> str:
    if f == "M":
        return f"{k // 12}-{k % 12 + 1:02d}"
    if f == "Q":
        return f"{k // 4}-Q{k % 4 + 1}"
    return str(k)


def period_label(k: int, f: str) -> list[str]:
    if f == "M":
        return [f"{MONTHS_PT[k % 12]} {k // 12}", f"{MONTHS_EN[k % 12]} {k // 12}"]
    if f == "Q":
        return [f"{k % 4 + 1}º tri {k // 4}", f"Q{k % 4 + 1} {k // 4}"]
    return [str(k), str(k)]


def period_end(k: int, f: str) -> date:
    if f == "A":
        return date(k, 12, 31)
    y, m = (k // 12, k % 12 + 1) if f == "M" else (k // 4, (k % 4) * 3 + 3)
    return (date(y + (m == 12), m % 12 + 1, 1)) - timedelta(days=1)


def to_column(k: int, e: str, f: str) -> int:
    """Column (target frequency f) of a period k of a coarser frequency e: its last f-period."""
    if e == f:
        return k
    if e == "Q":  # f == "M"
        return (k // 4) * 12 + (k % 4) * 3 + 2
    return k * 12 + 11 if f == "M" else k * 4 + 3  # e == "A"


def parse_period(text: str | None, f: str, end: bool = False) -> int | None:
    """YYYY-MM, YYYY-MM-DD, YYYY-Qn (or YYYYQn) or YYYY -> ordinal at frequency f (None when empty). A year or
    quarter given as the end of a range means its last period."""
    t = (text or "").strip().upper()
    if not t:
        return None
    if len(t) == 6 and t[4] == "Q" and t[:4].isdigit():  # 2025Q1, as the UI's tails accept it
        t = f"{t[:4]}-{t[4:]}"
    try:
        if len(t) == 4 and t.isdigit():
            return ordinal(f"{t}-{12 if end else 1:02d}-01", f)
        if len(t) == 7 and t[4:6] == "-Q" and t[6] in "1234" and t[:4].isdigit():
            return ordinal(f"{t[:4]}-{(int(t[6]) - 1) * 3 + (3 if end else 1):02d}-01", f)
        if len(t) in (7, 10) and t[4] == "-" and t[:4].isdigit() and 1 <= int(t[5:7]) <= 12:
            return ordinal(t[:7], f)
    except ValueError:
        pass
    raise ValueError(f"período {text}: use AAAA-MM, AAAA-Tn ou AAAA / period {text}: use YYYY-MM, YYYY-Qn or YYYY")


def effective(native: str, target: str) -> str:
    """Frequency a row is shown at: the coarser of its own and the table's (D and W always aggregate)."""
    native = native if native in RANK else target
    return native if RANK[native] > RANK[target] else target


def aggregate(obs: list[tuple[str, float]], native: str, e: str, today: date | None = None) -> tuple[dict[int, float], dict[int, str]]:
    """Observations -> ({period ordinal at e: value}, {ordinal: flag}). Same frequency: one value per period (the
    last one when a period repeats). Finer -> coarser: period average; monthly and quarterly inputs need every
    sub-period (an incomplete quarter or year stays empty), daily and weekly inputs flag the running period
    'partial'. Exception: a period that is over, short of exactly one sub-period while the series has data before
    and after it (a month the source never published, e.g. US BLS October 2025), is averaged over what exists and
    flagged 'gap'."""
    today = today or date.today()
    native = native if native in RANK else e
    groups: dict[int, list[float]] = {}
    for d, v in obs:
        if v is None:
            continue
        groups.setdefault(ordinal(d, e), []).append(float(v))
    if native == e or RANK[native] > RANK[e]:
        return {k: vs[-1] for k, vs in groups.items()}, {}
    need = {("M", "Q"): 3, ("M", "A"): 12, ("Q", "A"): 4}.get((native, e))
    out, flags = {}, {}
    first, last = min(groups, default=None), max(groups, default=None)
    for k, vs in groups.items():
        if need and len(vs) < need:
            if len(vs) == need - 1 and first < k < last and period_end(k, e) < today:
                out[k] = round(sum(vs) / len(vs), 6)
                flags[k] = "gap"
            continue
        out[k] = round(sum(vs) / len(vs), 6)
        if need is None and period_end(k, e) >= today:
            flags[k] = "partial"
    return out, flags


def transform(vals: dict[int, float], tr: str, chg: str, e: str) -> dict[int, float]:
    """Transformation of a period series. chg 'pct': mom/yoy/ann are % changes; chg 'pp' (rates, balances,
    diffusion indexes): mom/yoy are differences and ann has no meaning (empty)."""
    if tr == "value":
        return dict(vals)
    ppy = PPY[e]
    out = {}
    for k, v in vals.items():
        prev = vals.get(k - ppy if tr == "yoy" else k - 1)
        if prev is None:
            continue
        if tr == "diff" or (chg == "pp" and tr in ("mom", "yoy")):
            out[k] = round(v - prev, 6)
        elif chg == "pp":  # ann of a rate
            continue
        elif prev > 0 and v >= 0:
            out[k] = round(((v / prev) ** ppy - 1) * 100 if tr == "ann" else (v / prev - 1) * 100, 6)
    return out


def shown_unit(unit: list[str], tr: str, chg: str) -> list[str]:
    """[pt, en] unit of the displayed numbers."""
    if tr == "value":
        return unit
    if tr in ("mom", "yoy", "ann") and chg == "pct":
        return ["%", "%"]
    if "%" in unit[1]:
        return ["p.p.", "pp"]
    return [f"Δ {unit[0]}", f"Δ {unit[1]}"]


def decimals(values: list) -> int:
    best = 0
    for v in values:
        if v is None:
            continue
        s = f"{v:.6f}".rstrip("0").rstrip(".")
        if "." in s:
            best = max(best, len(s.split(".")[1]))
    return min(best, 3)


# ------------------------------------------------------------------ plan (which rows a node shows)

def _source_id(text: str | None) -> str | None:
    t = (text or "").strip().lower()
    if not t:
        return None
    if t == "all":
        return "all"
    for sid, meta in T.SOURCES.items():
        if t in (sid, meta["name"].lower(), *(x.lower() for x in meta["label"])):
            return sid
    raise ValueError(f"fonte {text}: use all|{'|'.join(T.SOURCES)} / source {text}: use all|{'|'.join(T.SOURCES)}")


def _leaves(node: dict):
    if "series" in node:
        yield node
    for c in node.get("children") or []:
        yield from _leaves(c)


def _node_sources(node: dict) -> list[str]:
    return [node["series"]["source"]] if "series" in node else list(node.get("sources") or [])


def _default_source(node: dict) -> str:
    if "series" in node:
        return node["series"]["source"]
    ds = node.get("default_source")
    return ds if ds else "all"


def _keep(leaf: dict, source: str, breakdown: str) -> bool:
    s = leaf["series"]
    if breakdown != "all":
        return s["source"] == T.UMICH and not s.get("memo")
    return source == "all" or s["source"] == source


def plan(node: dict, source: str, breakdown: str, components: bool = True) -> list[dict]:
    """Row specs of a node: its children (not the node itself) depth first; a leaf node gives its own row."""
    out: list[dict] = []

    def leaf_rows(leaf, depth, parent):
        s = leaf["series"]
        base = {"id": leaf["id"], "label": leaf["label"], "depth": depth, "parent": parent, "kind": "series", "source": s["source"],
                "ticker": s["ticker"], "series_id": s["id"], "freq_native": s["freq"], "sa": s["sa"], "chg": s["chg"],
                "unit_native": [s["unit_pt"], s["unit"]], "note": s.get("note")}
        if s["source"] != T.UMICH:
            out.append({**base, "key": _key(s)})
            return
        if breakdown == "all":
            kids = (s.get("components") or []) if components else []
            out.append({**base, "key": (T.UMICH, s["column"]), "has_children": bool(kids), "expanded": False})
            for c in kids:
                out.append({"id": f"{leaf['id']}.{c['id']}", "label": c["label"], "depth": depth + 1, "parent": leaf["id"],
                            "kind": "series", "component": True, "source": T.UMICH, "ticker": c["ticker"], "series_id": c["id"],
                            "freq_native": "M", "sa": False, "chg": c["chg"], "unit_native": [c["unit_pt"], c["unit"]],
                            "key": (T.UMICH, c["column"])})
            return
        stat = s["id"]
        out.append({**base, "key": (T.UMICH, f"{stat}_all"), "has_children": True, "expanded": True, "group": "all"})
        for g in _tab_suffixes(breakdown):
            pt, en = umich.GROUPS[g]
            out.append({**base, "id": f"{leaf['id']}.{g}", "label": [pt, en], "depth": depth + 1, "parent": leaf["id"],
                        "ticker": umich.ticker(stat, g), "series_id": f"{stat}_{g}", "group": g, "note": None,
                        "key": (T.UMICH, f"{stat}_{g}")})

    def walk(n, depth, parent):
        if "series" in n:
            if _keep(n, source, breakdown):
                leaf_rows(n, depth, parent)
            return
        start = len(out)
        out.append({"id": n["id"], "label": n["label"], "depth": depth, "parent": parent, "kind": "section",
                    "unavailable": n.get("unavailable"), "note": n.get("note"), "expanded": depth == 0})
        for c in n.get("children") or []:
            walk(c, depth + 1, n["id"])
        body = out[start + 1:]
        count = sum(1 for r in body if r["kind"] == "series" and not r.get("component") and r.get("group") in (None, "all"))
        if count == 0 and not n.get("unavailable"):
            del out[start:]
            return
        out[start]["count"] = count
        out[start]["has_children"] = bool(body) or bool(n.get("unavailable"))

    if "series" in node:
        if _keep(node, source, breakdown):
            leaf_rows(node, 0, None)
    else:
        for c in node.get("children") or []:
            walk(c, 0, None)
    return out


def _tab_suffixes(tab: str) -> list[str]:
    """Group suffixes of a breakdown tab, in display order (every frequency's bands; the data decide which show)."""
    return [g for g, (t, _) in GROUP_TAB.items() if t == tab]


def _key(s: dict) -> tuple:
    src = s["source"]
    if src == T.OECD:
        return (T.OECD, *s["oecd"])
    if src in (T.IMF, T.WB):
        return (src, s.get("weo") or s.get("wb"), s["country"])
    return (src, s["id"])


# ------------------------------------------------------------------ fetching

def _got(obs, ingested=None, stale=False, flags=None, error=None) -> dict:
    return {"obs": [(d, v) for d, v in obs if v is not None], "flags": flags or {}, "ingested_at": ingested, "stale": bool(stale),
            "error": error}


def _err(e: Exception) -> dict:
    return _got([], error=str(e))


def _job_fred(ids: list[str], start: int) -> dict:
    with _SEM[T.FRED]:
        try:
            got, ingested, stale = fred.public_many(ids, start=f"{start}-01-01")
        except SourceError as e:
            return {(T.FRED, i): _err(e) for i in ids}
    return {(T.FRED, i): _got(got.get(i.upper()) or [], ingested, stale) for i in ids}


def _umich_columns(breakdown: str, freq: str, start: int) -> tuple[dict, dict, str | None, bool, list[str]]:
    """({column: [(date, v)]}, {column: {date: flag}}, ingested_at, stale, errors) of the survey for a tab."""
    cols, flags, stamps, stale, errors = {}, {}, [], False, []
    if breakdown != "all":
        try:
            data, ingested, st = umich.subset(breakdown, freq, start)
            return data, {}, ingested, st, []
        except (SourceError, ValueError) as e:
            return {}, {}, None, False, [str(e)]
    try:
        data, ingested, st = umich.archive(freq, start)
        cols.update(data)
        stamps.append(ingested)
        stale |= bool(st)
    except (SourceError, ValueError) as e:
        errors.append(str(e))
    if freq == "M":
        try:
            head, ingested, st = umich.headline()
            first = f"{start}-01-01"
            for c, obs in head.items():
                merged = dict(cols.get(c) or [])
                merged.update({d: v for d, v in obs if d >= first})
                cols[c] = sorted(merged.items())
                last = cols[c][-1][0] if cols[c] else None
                if umich.latest_release_note(last) == "prelim":
                    flags[c] = {last: "prelim"}
            stamps.append(ingested)
            stale |= bool(st)
        except SourceError as e:
            errors.append(str(e))
    return cols, flags, min((s for s in stamps if s), default=None), stale, errors


def _job_umich(columns: list[str], breakdown: str, freq: str, start: int) -> dict:
    cols, flags, ingested, stale, errors = _umich_columns(breakdown, freq, start)
    out = {}
    for c in columns:
        if c in cols:
            out[(T.UMICH, c)] = _got(cols[c], ingested, stale, flags.get(c))
        else:
            out[(T.UMICH, c)] = {**_got([], error="; ".join(errors) or None), "missing": not errors}
    return out


def _years(start: int) -> int:
    return max(1, date.today().year - start + 1)


def _obs_of(s: dict) -> list[tuple[str, float]]:
    return [(o["date"], o["value"]) for o in s.get("obs") or [] if o["value"] is not None]


def _job_sgs(code: str, start: int) -> dict:
    from .sources import bcb
    with _SEM[T.SGS]:
        try:
            s = bcb.series(code, _years(start))
        except (SourceError, ValueError, LookupError) as e:
            return {(T.SGS, code): _err(e)}
    obs = [(d, v) for d, v in _obs_of(s) if d >= f"{start}-01-01"]
    return {(T.SGS, code): _got(obs, s.get("ingested_at"), s.get("stale"), error=s.get("error") if not obs else None)}


def _job_ipea(code: str, start: int) -> dict:
    with _SEM[T.IPEA]:
        try:
            s = ecst.ipea_series(code, _years(start))
        except (SourceError, ValueError, LookupError, KeyError) as e:
            return {(T.IPEA, code): _err(e)}
    return {(T.IPEA, code): _got(_obs_of(s), s.get("ingested_at"), s.get("stale"), error=s.get("error") if not s.get("obs") else None)}


def _job_imf(ind: str, country: str) -> dict:
    with _SEM[T.IMF]:
        try:
            s = ecst.imf_series(f"{ind}.{country}")
        except (SourceError, ValueError, LookupError, KeyError) as e:
            return {(T.IMF, ind, country): _err(e)}
    y = date.today().year
    obs = _obs_of(s)
    return {(T.IMF, ind, country): _got(obs, s.get("ingested_at"), s.get("stale"), {d: "proj" for d, _ in obs if int(d[:4]) >= y})}


def _job_wb(ind: str, country: str, start: int) -> dict:
    with _SEM[T.WB]:
        try:
            s = worldbank.series(f"{ind}.{country}", _years(start))
        except (SourceError, ValueError, LookupError, KeyError) as e:
            return {(T.WB, ind, country): _err(e)}
    return {(T.WB, ind, country): _got(_obs_of(s), s.get("ingested_at"), s.get("stale"))}


def oecd_groups(iso2: str) -> dict[str, str]:
    """flow alias -> one SDMX key covering every OECD series of the country's tree (values joined with '+' per
    dimension), so one query per flow serves every node of the country."""
    keys: dict[str, list[list[str]]] = {}
    for n, _ in T.walk(T.tree(iso2)):
        s = n.get("series")
        if s and s["source"] == T.OECD:
            alias, key = s["oecd"]
            keys.setdefault(alias, []).append(key.split("."))
    out = {}
    for alias, ks in keys.items():
        parts = []
        for i in range(max(len(k) for k in ks)):
            vals: list[str] = []
            for k in ks:
                if i < len(k) and k[i] not in vals:
                    vals.append(k[i])
            parts.append("+".join(vals))
        out[alias] = ".".join(parts)
    return out


def _merge_pairs(pairs: list[tuple]) -> dict:
    """json object hook keeping repeated keys: the OECD's SDMX-JSON repeats a series key once per chunk of
    observations ("0:0:2:…" four times), and a plain json.loads keeps only the last chunk."""
    out: dict = {}
    for k, v in pairs:
        old = out.get(k)
        if isinstance(old, dict) and isinstance(v, dict):
            merged = dict(old)
            for kk, vv in v.items():
                merged[kk] = {**merged[kk], **vv} if isinstance(merged.get(kk), dict) and isinstance(vv, dict) else vv
            out[k] = merged
        else:
            out[k] = v
    return out


def load_sdmx_json(raw: bytes) -> dict:
    return json.loads(raw.decode("utf-8"), object_pairs_hook=_merge_pairs)


def parse_oecd(msg: dict) -> dict[str, list[list]]:
    """SDMX-JSON data message -> {series key: [[ISO date, value]] sorted}."""
    out = {}
    for s in sdmx.sdmx_series(msg):
        obs = []
        for p, v in s["obs"]:
            pd_, fv = sdmx.period_date(p), sdmx.to_float(v)
            if pd_ and fv is not None:
                obs.append([pd_[0], fv])
        out[s["key"].upper()] = sorted(obs)
    return out


def oecd_fetch(alias: str, key: str, start: int) -> tuple[dict, str, bool]:
    agency, fid = oecd.FLOWS[alias][:2]

    def fetch():
        try:
            raw = net.get_bytes(f"{oecd.API}/data/{agency},{fid},/{key}?startPeriod={start}&format=jsondata", oecd.SOURCE, timeout=90)
        except SourceError as e:
            if getattr(e, "status", None) == 404:  # NoRecordsFound: nothing for this country (kept 12 h)
                return {}
            if getattr(e, "status", None) == 400:
                raise LookupError(f"OCDE rejeitou a consulta {fid} {key} / OECD rejected query {fid} {key}") from None
            raise
        try:
            return parse_oecd(load_sdmx_json(raw)) if raw.strip() else {}
        except (ValueError, KeyError, TypeError, IndexError) as e:  # an HTML/XML error page or a truncated body
            raise SourceError(oecd.SOURCE, "resposta da OCDE não é SDMX-JSON válido / OECD answer is not valid SDMX-JSON") from e

    return cached(f"wes:oecd:v2:{alias}:{key}:{start}", TTL_OECD, fetch)


def _job_oecd(keys: list[tuple], iso2: str, start: int) -> dict:
    groups = oecd_groups(iso2)
    out = {}
    limited = None
    for alias in sorted({k[1] for k in keys}):
        mine = [k for k in keys if k[1] == alias]
        if limited:  # the hourly quota is spent: do not burn more queries
            out.update({k: _got([], error=limited) for k in mine})
            continue
        try:
            data, ingested, stale = oecd_fetch(alias, groups[alias], start)
        except (SourceError, LookupError) as e:
            msg = str(e)
            if getattr(e, "status", None) == 429:
                msg = limited = ("limite de consultas da OCDE atingido (≈20/min, 60/h) — tente mais tarde / OECD query limit "
                                 "reached (≈20/min, 60/h) — try again later")
            out.update({k: _got([], error=msg) for k in mine})
            continue
        for k in mine:
            obs = data.get(k[2].upper())
            out[k] = _got(obs or [], ingested, stale,
                          error=None if obs else "OCDE sem dados desta série para o país / OECD has no data of this series for the country")
    return out


def fixture_obs(key: tuple, native: str, start: int) -> list[tuple[str, float]]:
    """Deterministic synthetic history (fixtures mode): a random walk seeded by the series key."""
    rnd = random.Random(zlib.crc32(repr(key).encode()))
    today = date.today()
    f = native if native in ("M", "Q", "A") else "M"
    level = 50 + rnd.random() * 50
    out = []
    k, end = ordinal(f"{start}-01-01", f), ordinal(today.isoformat(), f) - 1
    while k <= end:
        level += rnd.gauss(0, 1)
        d = period_end(k, f).replace(day=1) if f == "M" else (date(k // 4, (k % 4) * 3 + 1, 1) if f == "Q" else date(k, 1, 1))
        out.append((d.isoformat(), round(level, 2)))
        k += 1
    return out


def _job_keys(j: partial) -> list[tuple]:
    """Row keys a fetch job fills (for the error backstop of fetch_all)."""
    fn, a = j.func, j.args
    if fn is _job_fred:
        return [(T.FRED, i) for i in a[0]]
    if fn is _job_umich:
        return [(T.UMICH, c) for c in a[0]]
    if fn is _job_sgs:
        return [(T.SGS, a[0])]
    if fn is _job_ipea:
        return [(T.IPEA, a[0])]
    if fn is _job_oecd:
        return list(a[0])
    if fn is _job_imf:
        return [(T.IMF, a[0], a[1])]
    if fn is _job_wb:
        return [(T.WB, a[0], a[1])]
    return []


def fetch_all(specs: list[dict], iso2: str, start: int, freq: str, breakdown: str) -> dict:
    """{row key: {obs, flags, ingested_at, stale, error}} for every series row of a plan."""
    keys = {r["key"]: r["freq_native"] for r in specs if r["kind"] == "series"}
    if config.MODE == "fixtures":
        return {k: _got(fixture_obs(k, f if k[0] != T.UMICH else freq, start), None, False) for k, f in keys.items()}
    by: dict[str, list[tuple]] = {}
    for k in keys:
        by.setdefault(k[0], []).append(k)
    jobs = []
    ids = sorted({k[1] for k in by.get(T.FRED, [])})
    jobs += [partial(_job_fred, ids[i:i + fred.MAX_IDS], start) for i in range(0, len(ids), fred.MAX_IDS)]
    if by.get(T.UMICH):
        jobs.append(partial(_job_umich, [k[1] for k in by[T.UMICH]], breakdown, freq, start))
    jobs += [partial(_job_sgs, k[1], start) for k in by.get(T.SGS, [])]
    jobs += [partial(_job_ipea, k[1], start) for k in by.get(T.IPEA, [])]
    if by.get(T.OECD):
        jobs.append(partial(_job_oecd, by[T.OECD], iso2, start))
    jobs += [partial(_job_imf, k[1], k[2]) for k in by.get(T.IMF, [])]
    jobs += [partial(_job_wb, k[1], k[2], start) for k in by.get(T.WB, [])]
    out: dict = {}
    if not jobs:
        return out
    store.db()  # open the connection before the pool threads use it
    with ThreadPoolExecutor(max_workers=min(6, len(jobs))) as pool:
        for j, f in [(j, pool.submit(admission.carry(j))) for j in jobs]:
            try:
                out.update(f.result())
            except (admission.Busy, admission.Cancelled):
                raise
            except Exception as e:  # backstop: one source's unexpected failure must not fail the whole table
                out.update({k: _err(e) for k in _job_keys(j)})
    return out


# ------------------------------------------------------------------ table

def _params(q: dict) -> tuple[str, str, str]:
    tr = (q.get("tr") or "value").strip().lower()
    if tr not in TRANSFORMS:
        raise ValueError(f"tr: use {'|'.join(TRANSFORMS)} / tr: use {'|'.join(TRANSFORMS)}")
    breakdown = (q.get("breakdown") or "all").strip().lower()
    if breakdown not in BREAKDOWNS:
        raise ValueError(f"breakdown: use {'|'.join(BREAKDOWNS)} / breakdown: use {'|'.join(BREAKDOWNS)}")
    freq = (q.get("freq") or "").strip().upper()
    if freq and freq not in PPY:
        raise ValueError("freq: use M|Q|A / freq: use M|Q|A")
    return tr, breakdown, freq


def _node(iso2: str, node_id: str | None) -> tuple[dict, tuple]:
    tree = T.tree(iso2)
    node_id = (node_id or "").strip() or tree[0]["id"]
    node, path = T.find(iso2, node_id)
    if node is None:
        raise LookupError(f"conceito {node_id} não existe na árvore de {iso2} / concept {node_id} is not in the {iso2} tree")
    return node, path


def table(country: str | None, node_id: str | None = None, source: str | None = None, breakdown: str = "all",
          tr: str = "value", start: str | None = None, end: str | None = None, freq: str | None = None,
          components: bool = True) -> dict:
    iso2 = T.resolve(country)
    node, path = _node(iso2, node_id)
    sources = _node_sources(node)
    if breakdown != "all":
        if T.UMICH not in sources:
            raise ValueError("recortes demográficos só existem para a pesquisa da Universidade de Michigan / demographic "
                             "breakdowns exist only for the University of Michigan survey")
        src = T.UMICH
    else:
        src = _source_id(source) or _default_source(node)
        if src != "all" and src not in sources:
            raise ValueError(f"fonte {src} não tem séries em {node['id']} (fontes: {', '.join(sources) or '—'}) / source {src} "
                             f"has no series in {node['id']} (sources: {', '.join(sources) or '—'})")
    specs = plan(node, src, breakdown, components)
    series = [r for r in specs if r["kind"] == "series"]
    if not freq:
        native = Counter("M" if r["freq_native"] in ("D", "W") else r["freq_native"] for r in series if not r.get("component"))
        freq = native.most_common(1)[0][0] if native else "M"
    today = date.today()
    current = ordinal(today.isoformat(), freq)
    k_from, k_to = parse_period(start, freq), parse_period(end, freq, end=True)
    span = SPAN[freq]
    first = k_from if k_from is not None else (k_to if k_to is not None else current) - span - PPY[freq]
    first_year = int(period_key(first, freq)[:4])
    fetch_start = max(1900, ((first_year - 1) // 5) * 5)
    got = fetch_all(specs, iso2, fetch_start, freq, breakdown)

    # per row: effective frequency, period values, flags
    built: dict[int, tuple] = {}
    for i, r in enumerate(specs):
        if r["kind"] != "series":
            continue
        g = got.get(r["key"]) or _got([], error="sem dados / no data")
        native = r["freq_native"] if r["key"][0] != T.UMICH else freq
        e = effective(native, freq)
        vals, flags = aggregate(g["obs"], native, e, today)
        for d, fl in (g["flags"] or {}).items():
            flags.setdefault(ordinal(d, e), fl)
        built[i] = (g, native, e, vals, flags)

    if k_to is None:
        cap = current
        if freq == "A" and any("proj" in b[4].values() for b in built.values()):
            cap = current + 2
        # latest period with data: the running period of a daily/weekly average and (below annual) projections left out
        skip = {"partial"} if freq == "A" else {"partial", "proj"}
        lasts = [max(cols) for cols in ([to_column(k, b[2], freq) for k in b[3] if b[4].get(k) not in skip] for b in built.values())
                 for cols in [[c for c in cols if c <= cap]] if cols]
        k_to = max(lasts) if lasts else current
    if k_from is None:
        k_from = k_to - span + 1
    if k_from > k_to:
        raise ValueError("from depois de to / from is after to")
    notes = []
    if k_to - k_from + 1 > MAX_COLUMNS:
        k_from = k_to - MAX_COLUMNS + 1
        notes.append([f"Intervalo limitado a {MAX_COLUMNS} períodos", f"Range limited to {MAX_COLUMNS} periods"])
    columns = list(range(k_to, k_from - 1, -1))

    rows, first_unit, stamps, stale, errors = [], None, [], False, {}
    aggregated, placed, pp_rows = False, False, False
    for i, r in enumerate(specs):
        if r["kind"] == "section":
            rows.append({**{k: r.get(k) for k in ("id", "label", "depth", "parent", "kind", "count", "has_children", "expanded",
                                                  "unavailable", "note")}, "values": [None] * len(columns)})
            continue
        g, native, e, vals, flags = built[i]
        if g.get("missing") and r.get("group") not in (None, "all"):
            continue  # a band the survey does not publish at this frequency (e.g. age 45-54 is quarterly only)
        tv = transform(vals, tr, r["chg"], e)
        at = {to_column(k, e, freq): (v, flags.get(k)) for k, v in tv.items()}
        values = [at[c][0] if c in at else None for c in columns]
        fl = [at[c][1] if c in at else None for c in columns]
        unit = r["unit_native"]
        if first_unit is None:
            first_unit = unit[1]
        aggregated |= e != native
        placed |= e != freq
        pp_rows |= tr in ("mom", "yoy", "ann") and r["chg"] == "pp"
        if g["ingested_at"]:
            stamps.append(g["ingested_at"])
        stale |= g["stale"]
        if g["error"]:
            errors.setdefault(r["source"], g["error"])
        note = r.get("note")
        if not g["error"] and not any(v is not None for v in values):
            note = note or (["Sem dado no intervalo escolhido", "No data in the chosen range"] if vals else
                            ["Fonte sem observações para esta série", "The source has no observations for this series"])
        dec = decimals(values)
        row = {"id": r["id"], "label": r["label"], "depth": r["depth"], "parent": r["parent"], "kind": "series",
               "ticker": r["ticker"], "series_id": r["series_id"], "source": r["source"], "unit": shown_unit(unit, tr, r["chg"]),
               "unit_native": unit, "magnitude_flag": unit[1] != first_unit, "freq": e, "freq_native": r["freq_native"],
               "sa": r["sa"], "chg": r["chg"], "values": values, "flags": fl, "decimals": dec if tr == "value" else min(dec, 2),
               "last": period_key(max(vals), e) if vals else None, "error": g["error"], "note": note,
               "has_children": r.get("has_children", False), "expanded": r.get("expanded", False)}
        if r.get("component"):
            row["component"] = True
        if r.get("group"):
            row["group"] = r["group"]
        rows.append(row)

    used = []
    for r in series:
        if r["source"] not in used:
            used.append(r["source"])
    for s in used:
        meta = T.SOURCES[s]
        notes.append([f"Fonte: {meta['attribution']}", f"Source: {meta['attribution']}"])
    if T.UMICH in used:
        notes.append(["UMich: o arquivo de dados e os recortes demográficos saem quatro semanas após a leitura final do mês, "
                      "por isso ficam um mês atrás dos índices principais (ICS, ICC, ICE, inflação esperada)",
                      "UMich: the data archive and the demographic subsets come out four weeks after the month's final reading, "
                      "so they run one month behind the headline indexes (ICS, ICC, ICE, expected inflation)"])
        notes.append(["UMich: uso interno e não comercial, sem redistribuição (" + umich.AGREEMENT + ")",
                      "UMich: internal, non-commercial use, no redistribution (" + umich.AGREEMENT + ")"])
    if aggregated:
        notes.append(["Frequência convertida pela média do período; trimestres e anos incompletos ficam vazios",
                      "Frequency converted with the period average; incomplete quarters and years stay empty"])
    if placed:
        notes.append(["Séries trimestrais e anuais aparecem no último mês (ou trimestre) do período",
                      "Quarterly and annual series show in the last month (or quarter) of their period"])
    if pp_rows:
        notes.append(["Taxas, saldos e índices de difusão: variações em diferença (p.p.), sem anualização",
                      "Rates, balances and diffusion indexes: changes as differences (pp), not annualised"])
    if node.get("note"):
        notes.append(node["note"])
    for r in specs:
        if r["kind"] == "section" and r.get("unavailable"):
            notes.append([f"{r['label'][0]}: {r['unavailable'][0]}", f"{r['label'][1]}: {r['unavailable'][1]}"])

    n_sa = sum(1 for r in series if r["sa"])
    title = [" › ".join([*(p[0] for p in path), node["label"][0]]), " › ".join([*(p[1] for p in path), node["label"][1]])]
    breakdowns = [{"id": b, "label": list(umich.TAB_LABELS[b])} for b in BREAKDOWNS] if T.UMICH in sources else []
    srcs = [{"id": s, "label": T.SOURCES[s]["label"], "name": T.SOURCES[s]["name"]} for s in sources]
    return {"country": iso2, "country_label": list(T.COUNTRIES[iso2][1:3]),
            "node": {"id": node["id"], "label": node["label"], "path": list(path)}, "title": title,
            "source": {"id": src, "label": T.SOURCES[src]["label"] if src != "all" else ["Todas", "All"]},
            "sources": srcs, "breakdown": breakdown, "breakdowns": breakdowns,
            "transformation": {"id": tr, "label": list(TRANSFORMS[tr]),
                               "adjustment": "SA" if series and n_sa == len(series) else "NSA" if not n_sa else "mixed"},
            "transformations": [{"id": k, "label": list(v)} for k, v in TRANSFORMS.items()],
            "frequency": {"id": freq, "label": list(FREQS[freq])},
            "frequencies": [{"id": k, "label": list(v)} for k, v in FREQS.items()],
            "from": period_key(k_from, freq), "to": period_key(k_to, freq),
            "periods": [period_key(c, freq) for c in columns], "period_labels": [period_label(c, freq) for c in columns],
            "rows": rows, "legend": LEGEND, "notes": notes, "errors": errors,
            "ingested_at": min(stamps) if stamps else None, "stale": stale, "fixture": config.MODE == "fixtures"}


# ------------------------------------------------------------------ handlers

def _strip(nodes: list[dict]) -> list[dict]:
    out = []
    for n in nodes:
        m = {k: v for k, v in n.items() if k != "children"}
        if "series" in n:
            s = {k: v for k, v in n["series"].items() if k not in ("components", "table", "column")}
            if n["series"].get("components"):
                s["components"] = len(n["series"]["components"])
            m["series"] = s
        else:
            m["children"] = _strip(n.get("children") or [])
        out.append(m)
    return out


def h_countries(q):
    """ECST countries: curated trees (US, BR) and the generic OECD + IMF WEO + World Bank tree for the others."""
    out = []
    for code, (iso3, pt, en, region) in T.COUNTRIES.items():
        out.append({"code": code, "iso3": iso3, "label": [pt, en], "region": region, "curated": code in T.CURATED,
                    "sources": [s for s in _top_sources(code)]})
    return {"countries": out, "default": "US"}


def _top_sources(iso2: str) -> list[str]:
    seen: list[str] = []
    for n in T.tree(iso2):
        for s in _node_sources(n):
            if s not in seen:
                seen.append(s)
    return seen


def h_tree(q):
    """ECST concept tree of a country: category -> concept -> series {source, id, ticker, unit, unit_pt, chg, freq, sa}.

    q: country= ISO-2 or ISO-3 (default US)"""
    iso2 = T.resolve(q.get("country"))
    tree = T.tree(iso2)
    sources = _top_sources(iso2)
    return {"country": iso2, "iso3": T.COUNTRIES[iso2][0], "label": list(T.COUNTRIES[iso2][1:3]), "curated": iso2 in T.CURATED,
            "sources": [{"id": s, **T.SOURCES[s]} for s in sources], "default_node": tree[0]["id"],
            "breakdowns": [{"id": b, "label": list(umich.TAB_LABELS[b])} for b in BREAKDOWNS] if T.UMICH in sources else [],
            "count": sum(n.get("count", 1) for n in tree), "tree": _strip(tree)}


def h_table(q):
    """ECST table of a concept node: section and series rows x period columns (newest first).

    q: country= ISO-2/ISO-3 (default US); node= tree id (default the first category); source= all|fred|umich|sgs|ipea|oecd|imf|wb (default the node's own); breakdown= all|region|age|income|gender|education (UMich only); tr= value|mom|yoy|diff|ann; from= YYYY-MM; to= YYYY-MM (default the latest period with data); freq= M|Q|A (default the node's most common); components= 1|0 (UMich answer shares, default 1)"""
    tr, breakdown, freq = _params(q)
    return table(q.get("country"), q.get("node"), q.get("source"), breakdown, tr, q.get("from"), q.get("to"), freq or None,
                 (q.get("components") or "1") not in ("0", "false", "no"))


def search(country: str | None, text: str) -> dict:
    iso2 = T.resolve(country)
    terms = ecst.norm(text).split()
    if not terms:
        raise ValueError("digite termos de busca / type search terms")
    hits = []
    for n, path in T.walk(T.tree(iso2)):
        s = n.get("series") or {}
        hay = ecst.norm(" ".join([*n["label"], s.get("ticker") or "", n["id"], *(x for p in path for x in p)]))
        if all(t in hay for t in terms):
            label = ecst.norm(" ".join(n["label"]))
            rank = (0 if s.get("ticker", "").lower() == text.strip().lower() else 1 if all(t in label for t in terms) else 2,
                    "series" not in n, len(path))
            hits.append((rank, {"id": n["id"], "label": n["label"], "path": [list(p) for p in path],
                                "kind": "series" if s else "group", "ticker": s.get("ticker"), "source": s.get("source"),
                                "unit": [s["unit_pt"], s["unit"]] if s else None, "freq": s.get("freq")}))
    hits.sort(key=lambda h: h[0])
    out = {"country": iso2, "query": text, "results": [h for _, h in hits[:50]], "count": len(hits), "econ": None}
    if len(hits) < 3 and len(text.strip()) >= 3:
        try:
            found = ecst.search(text)
            out["econ"] = {"results": found["results"][:25], "errors": found.get("errors") or {}}
        except (SourceError, ValueError, LookupError) as e:
            out["econ"] = {"results": [], "errors": {"econ": str(e)}}
    return out


def h_search(q):
    """ECST concept search in a country's tree (labels pt/en, tickers, ids); fewer than 3 hits add ECON search.

    q: country= ISO-2/ISO-3 (default US); q= text"""
    return search(q.get("country"), q.get("q") or "")


def umich_series(ticker: str, years: int = 10, freq: str = "M") -> dict:
    stat, group = umich.parse_ticker(ticker)
    freq = (freq or "M").upper()
    if freq not in PPY:
        raise ValueError("freq: use M|Q|A / freq: use M|Q|A")
    if group not in ("all", "memo"):
        tab, finest = GROUP_TAB[group]
        freq = freq if RANK[freq] >= RANK[finest] else finest
    start = max(umich.FIRST_YEAR[freq], date.today().year - max(1, min(int(years), 70)))
    if config.MODE == "fixtures":
        obs, ingested, stale = fixture_obs((T.UMICH, stat, group), freq, start), None, False
    elif group in ("all", "memo"):
        cols, _, ingested, stale, errors = _umich_columns("all", freq, start)
        obs = cols.get(umich.column(stat, group))
        if obs is None:
            raise LookupError("; ".join(errors) or f"UMich: sem {ticker} / UMich: no {ticker}")
    else:
        cols, ingested, stale = umich.subset(tab, freq, start)
        obs = cols.get(f"{stat}_{group}")
        if obs is None:
            raise LookupError(f"UMich: {ticker} só existe para a estatística principal de cada variável / UMich: {ticker} "
                              f"exists only for the main statistic of each variable")
    var = umich.MAIN.get(stat)
    if var:
        _, _, pt, en, unit, _ = umich.VARS[var]
    else:
        comp = next(((c, v) for v in umich.VARS.values() for c in v[5] if c[0] == stat), None)
        if comp is None and stat in umich.MEMO:
            pt, en, unit = (*umich.MEMO[stat], umich.U_IDX)
        elif comp is None:
            pt, en, unit = stat, stat, ("", "")
        else:
            (c, v) = comp
            pt, en, unit = f"{v[2]} — {c[1]}", f"{v[3]} — {c[2]}", c[3]
    if group not in ("all", "memo"):
        gpt, gen = umich.GROUPS[group]
        pt, en = f"{pt} — {gpt}", f"{en} — {gen}"
    return {"id": ticker.upper(), "label": en, "label_pt": pt, "unit": unit[1], "unit_pt": unit[0], "freq": freq,
            "obs": [{"date": d, "value": v} for d, v in obs], "source": umich.SOURCE, "url": "https://data.sca.isr.umich.edu",
            "attribution": umich.ATTRIBUTION, "ingested_at": ingested, "stale": bool(stale), "error": None,
            "fixture": config.MODE == "fixtures"}


def h_series(q):
    """University of Michigan series for charts (FRED:, SGS:, IPEA:, OECD:, IMF:, WB: tickers open in /api/series).

    q: ticker= UMICH:<STAT>[_<GROUP>] (UMICH:ICS, UMICH:PAGO_R, UMICH:PAGO_R_A1834); years= 1–70 (default 10); freq= M|Q|A"""
    t = (q.get("ticker") or "").strip()
    if not t.upper().startswith("UMICH:"):
        raise ValueError("ticker: use UMICH:<série>; as demais fontes abrem em /api/series/<id> / ticker: use UMICH:<series>; "
                         "the other sources open in /api/series/<id>")
    return umich_series(t, int(q.get("years") or 10), q.get("freq") or "M")


ROUTES_GET = [
    (r"^/api/econ/wes/countries$", h_countries),
    (r"^/api/econ/wes/tree$", h_tree),
    (r"^/api/econ/wes/table$", h_table),
    (r"^/api/econ/wes/search$", h_search),
    (r"^/api/econ/wes/series$", h_series),
]
