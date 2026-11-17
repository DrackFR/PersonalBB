"""Shared helpers for the statistical-agency SERIES providers (Eurostat, OECD, BIS): SDMX-JSON 1.0 and JSON-stat 2.0
parsing, SDMX period → date mapping, trimming, cache TTLs and the SERIES result shape.

Pure functions only (no network): each agency module fetches with net.get_bytes / get_json and caches with
kvcache.cached. Period mapping follows ecst: D/W = the day (a week = its Monday), M = YYYY-MM-01, Q = first day of
the quarter (a half-year = first day of the half, reported as Q), A = YYYY-12-31.
"""

import re
import unicodedata
from datetime import date, timedelta

# SDMX CL_FREQ (plus Eurostat's S/H half-years) → the SERIES frequency letters D|W|M|Q|A.
FREQS = {"D": "D", "B": "D", "W": "W", "M": "M", "Q": "Q", "S": "Q", "H": "Q", "A": "A"}
TTL = {"D": 6 * 3600, "W": 6 * 3600, "M": 12 * 3600, "Q": 12 * 3600, "A": 7 * 86400}
MIN_ANNUAL_YEARS = 15
PART = re.compile(r"^[A-Za-z0-9_\-]+$")  # one dimension value of a key (no wildcards, no OR)
MULT = {"3": "mil", "6": "milhões", "9": "bilhões", "12": "trilhões"}
NOT_APPLICABLE = {"_Z", "_X", "_N"}


def norm(s: str) -> str:
    """Lower-case without accents, for all-terms catalogue search."""
    return "".join(c for c in unicodedata.normalize("NFKD", s or "") if not unicodedata.combining(c)).lower()


# ------------------------------------------------------------------ periods and frequencies

_PERIODS = (
    (re.compile(r"^(\d{4})-(\d{2})-(\d{2})(?:T.*)?$"), "D"),
    (re.compile(r"^(\d{4})-Q([1-4])$"), "Q"),
    (re.compile(r"^(\d{4})-M?(\d{2})$"), "M"),
    (re.compile(r"^(\d{4})-W(\d{2})$"), "W"),
    (re.compile(r"^(\d{4})-[SH]([12])$"), "S"),
    (re.compile(r"^(\d{4})-D(\d{3})$"), "J"),
    (re.compile(r"^(\d{4})(?:-A1)?$"), "A"),
)


def period_date(period) -> tuple[str, str] | None:
    """SDMX / JSON-stat period → (ISO date, SERIES freq), or None when the format is not recognised.

    2025 → 2025-12-31 A · 2025-Q3 → 2025-07-01 Q · 2025-07 / 2025-M07 → 2025-07-01 M · 2025-W12 → Monday of ISO week
    12 W · 2025-S2 / 2025-H2 → 2025-07-01 Q · 2025-03-14 → itself D · 2025-D073 → day 73 D."""
    p = str(period or "").strip()
    for rx, kind in _PERIODS:
        m = rx.match(p)
        if not m:
            continue
        y = int(m.group(1))
        try:
            if kind == "D":
                return date(y, int(m.group(2)), int(m.group(3))).isoformat(), "D"
            if kind == "Q":
                return f"{y}-{(int(m.group(2)) - 1) * 3 + 1:02d}-01", "Q"
            if kind == "M":
                mo = int(m.group(2))
                return (f"{y}-{mo:02d}-01", "M") if 1 <= mo <= 12 else None
            if kind == "W":
                return date.fromisocalendar(y, int(m.group(2)), 1).isoformat(), "W"
            if kind == "S":
                return f"{y}-{1 if m.group(2) == '1' else 7:02d}-01", "Q"
            if kind == "J":
                return (date(y, 1, 1) + timedelta(days=int(m.group(2)) - 1)).isoformat(), "D"
            return f"{y}-12-31", "A"
        except ValueError:
            return None
    return None


def freq_of(code: str | None) -> str | None:
    """SDMX FREQ code (D, B, W, M, Q, S, H, A) → SERIES freq, None when unknown."""
    return FREQS.get((code or "").upper())


def keep_years(years: int, freq: str | None) -> int:
    years = max(1, int(years or 1))
    return max(years, MIN_ANNUAL_YEARS) if freq in (None, "A") else years


def start_year(years: int, freq: str | None, today: date | None = None) -> int:
    """First calendar year to request: enough for `years` (annual and unknown frequencies: at least 15 years)."""
    return (today or date.today()).year - keep_years(years, freq)


def ttl(freq: str | None) -> float:
    """Cache lifetime: daily/weekly 6 h, monthly/quarterly 12 h, annual 7 d (unknown = the shortest)."""
    return TTL.get(freq or "", TTL["D"])


def trim(obs: list[dict], years: int, freq: str | None, today: date | None = None) -> list[dict]:
    """Ascending, de-duplicated observations of the last `years` years (annual: at least 15)."""
    cut = ((today or date.today()) - timedelta(days=round(365.25 * keep_years(years, freq)))).isoformat()
    by_day = {o["date"]: o for o in obs if o["date"] >= cut}
    return [by_day[d] for d in sorted(by_day)]


def to_float(v) -> float | None:
    if v is None or isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if f != f or f in (float("inf"), float("-inf")) else f


def to_obs(pairs) -> tuple[list[dict], str | None]:
    """[(period, value)] → ([{"date", "value"}] ascending, freq inferred from the period format)."""
    out, freq = [], None
    for period, value in pairs:
        pd = period_date(period)
        if pd is None:
            continue
        out.append({"date": pd[0], "value": to_float(value)})
        freq = freq or pd[1]
    out.sort(key=lambda o: o["date"])
    return out, freq


# ------------------------------------------------------------------ keys

def split_key(code: str, prefix: str) -> list[str]:
    """'PRC_HICP_MINR.M.RCH_A' → ['PRC_HICP_MINR', 'M', 'RCH_A'], rejecting empty parts (wildcards) and odd
    characters with a Portuguese message."""
    parts = (code or "").strip().split(".")
    if not parts or not parts[0]:
        raise ValueError(f"{prefix}: informe o código da série / {prefix}: enter the series code")
    for p in parts:
        if not p:
            raise ValueError(f"{prefix}:{code}: dimensão vazia na chave — informe um valor para cada dimensão / {prefix}:{code}: empty dimension in the key — enter a value for each dimension")
        if not PART.match(p):
            raise ValueError(f"{prefix}:{code}: caractere inválido em '{p}' / {prefix}:{code}: invalid character in '{p}'")
    return parts


def template(prefix: str, head: str, dims: list[str]) -> str:
    return f"{prefix}:{head}." + ".".join(f"<{d.upper()}>" for d in dims)


# ------------------------------------------------------------------ SDMX-JSON

def _name(v: dict | None) -> str:
    if not isinstance(v, dict):
        return ""
    n = v.get("name")
    if isinstance(n, dict):
        n = n.get("en") or next(iter(n.values()), "")
    if not n and isinstance(v.get("names"), dict):
        n = v["names"].get("en") or next(iter(v["names"].values()), "")
    return str(n or v.get("id") or "").strip()


def _body(msg: dict) -> dict:
    return msg["data"] if isinstance(msg, dict) and isinstance(msg.get("data"), dict) else (msg or {})


def sdmx_series(msg: dict) -> list[dict]:
    """SDMX-JSON 1.0 data message (series layout) → [{"key", "flow", "dims": {id: (code, name)},
    "attrs": {id: (code, name)}, "obs": [(period, raw value)]}]. Observation order is the API's (unsorted)."""
    body = _body(msg)
    sets = body.get("dataSets") or []
    if not sets:
        return []
    st = body.get("structure") or (body.get("structures") or [{}])[0]
    dims = st.get("dimensions") or {}
    sdims, odims = dims.get("series") or [], dims.get("observation") or []
    attrs = st.get("attributes") or {}
    times = [v.get("id") for v in (odims[0].get("values") or [])] if odims else []
    ds = sets[0]

    def pick(defs, idx):
        out = {}
        for a, i in zip(defs, idx or []):
            vals = a.get("values") or []
            if i is None or not isinstance(i, int) or i >= len(vals):
                continue
            out[a.get("id", "")] = (vals[i].get("id"), _name(vals[i]))
        return out

    base = pick(attrs.get("dataSet") or [], ds.get("attributes"))
    out = []
    for skey, s in (ds.get("series") or {}).items():
        dmap = {}
        for d, i in zip(sdims, skey.split(":") if skey else []):
            v = (d.get("values") or [])[int(i)]
            dmap[d.get("id", "")] = (v.get("id"), _name(v))
        obs = []
        for k, val in (s.get("observations") or {}).items():
            try:
                t = times[int(k.split(":")[0])]
            except (ValueError, IndexError):
                continue
            obs.append((t, val[0] if isinstance(val, list) and val else None))
        out.append({"key": ".".join(c for c, _ in dmap.values()), "flow": _name(st), "dims": dmap,
                    "attrs": {**base, **pick(attrs.get("series") or [], s.get("attributes"))}, "obs": obs})
    return out


def structure_dims(msg: dict) -> list[str]:
    """Dimension ids, in key order, of the first data structure in an SDMX-JSON structure message (time excluded)."""
    body = _body(msg)
    dsd = (body.get("dataStructures") or [None])[0]
    if not dsd:
        return []
    dl = ((dsd.get("dataStructureComponents") or {}).get("dimensionList") or {}).get("dimensions") or []
    ordered = sorted(enumerate(dl), key=lambda t: (t[1].get("position", t[0]), t[0]))
    return [d["id"] for _, d in ordered if d.get("id")]


def sdmx_unit(s: dict) -> str:
    """Unit text from UNIT_MEASURE (dimension or attribute), CURRENCY and UNIT_MULT."""
    u = s["dims"].get("UNIT_MEASURE") or s["attrs"].get("UNIT_MEASURE")
    text = u[1] if u and u[0] not in NOT_APPLICABLE else ""
    cur = s["attrs"].get("CURRENCY")
    if cur and cur[0] and cur[0] not in NOT_APPLICABLE and cur[0] not in text:
        text = f"{text} ({cur[0]})" if text else cur[0]
    mult = MULT.get(str((s["attrs"].get("UNIT_MULT") or ("0",))[0]))
    return f"{text}, {mult}" if text and mult else text or (mult or "")


def sdmx_label(s: dict, skip=("FREQ", "UNIT_MEASURE")) -> str:
    """Flow name + the names of the informative key dimensions."""
    parts = [n for d, (c, n) in s["dims"].items() if d not in skip and c not in NOT_APPLICABLE
             and n and n.lower() != "not applicable"]
    return f"{s['flow']} — {' · '.join(parts)}" if parts else s["flow"]


# ------------------------------------------------------------------ JSON-stat 2.0

def jsonstat_series(d: dict) -> tuple[str, list[dict]]:
    """JSON-stat 2.0 dataset → (title, [{"dims": {dim: (code, label)}, "obs": [(period, value)]}]), one entry per
    combination of the non-time dimensions. Positions absent from `value` (no observation) are skipped."""
    ids, sizes, dims = d.get("id") or [], d.get("size") or [], d.get("dimension") or {}
    if not ids or len(ids) != len(sizes):
        return d.get("label") or "", []
    values = d.get("value") or {}
    if isinstance(values, list):
        values = {str(i): v for i, v in enumerate(values) if v is not None}
    cats = []
    for dim in ids:
        cat = (dims.get(dim) or {}).get("category") or {}
        idx = cat.get("index")
        if isinstance(idx, list):
            order = idx
        elif isinstance(idx, dict):
            order = [k for k, _ in sorted(idx.items(), key=lambda kv: kv[1])]
        else:  # a single-category dimension may list only labels
            order = list((cat.get("label") or {}).keys())
        cats.append((order, cat.get("label") or {}))
    role_time = ((d.get("role") or {}).get("time") or [None])[0]
    tpos = ids.index(role_time) if role_time in ids else ids.index("time") if "time" in ids else len(ids) - 1
    strides = [1] * len(sizes)
    for i in range(len(sizes) - 2, -1, -1):
        strides[i] = strides[i + 1] * sizes[i + 1]
    groups: dict[tuple, dict] = {}
    for flat_s, v in values.items():
        flat = int(flat_s)
        coords = [(flat // strides[i]) % sizes[i] for i in range(len(sizes))]
        try:
            skey = tuple(c for i, c in enumerate(coords) if i != tpos)
            if skey not in groups:
                groups[skey] = {"dims": {ids[i]: (cats[i][0][c], cats[i][1].get(cats[i][0][c], cats[i][0][c]))
                                         for i, c in enumerate(coords) if i != tpos}, "obs": []}
            groups[skey]["obs"].append((cats[tpos][0][coords[tpos]], v))
        except IndexError:
            continue
    return d.get("label") or "", list(groups.values())


# ------------------------------------------------------------------ result

def result(prefix: str, code: str, data: dict, years: int, source: str, url: str, ingested_at, stale: bool) -> dict:
    """The SERIES dict from a cached payload {"label", "unit", "freq", "obs": [[date, value], ...]}."""
    freq = data.get("freq") or "A"
    obs = trim([{"date": o[0], "value": o[1]} for o in data.get("obs") or []], years, freq)
    return {"id": f"{prefix}:{code}", "label": data.get("label") or code, "unit": data.get("unit") or "", "freq": freq,
            "obs": obs, "source": source, "url": url, "ingested_at": ingested_at, "stale": bool(stale), "error": None}


def payload(label: str, unit: str, freq: str | None, obs: list[dict]) -> dict:
    """What the agency modules cache: compact [date, value] pairs."""
    return {"label": label, "unit": unit, "freq": freq or "A", "obs": [[o["date"], o["value"]] for o in obs]}


def search_rows(catalogue, terms: list[str], source: str, extra: str = "") -> list[dict]:
    """Curated catalogue entries [(id, pt, en)] whose text contains every term, as search rows."""
    out = []
    for sid, pt, en in catalogue:
        if terms and all(t in norm(f"{pt} {en} {sid} {extra}") for t in terms):
            out.append({"id": sid, "code": sid.split(":", 1)[1], "name": pt, "source": source, "freq": None,
                        "unit": None, "updated": None, "active": True})
    return out
