"""BI key data: every series of the library reduced to last / previous / change, with an automatic headline, and the
spotlight charts.

A row is computed from the series itself (app._series; FRED without a key through the public fredgraph CSV): the last
non-null observation against the previous one. kind "pct" = % change of a level, "pp" = difference of a rate in
percentage points, "diff" = difference in the series' unit; when the base is about zero or the sign changed, the
absolute difference is used. z = the change over the standard deviation of the previous 60 changes. The date is the
observation's (the release clock time is not in the series). Reduced rows live in the kv cache ("bi:kd:<id>"), so the
BI home never fetches: it reads them and starts a background refresh of what is missing or old.
"""

import json
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import date, timedelta

from . import bi_taxonomy as tax
from . import config, ecst, store
from .net import SourceError, get_bytes, now_iso

TTL = {"D": 6 * 3600, "W": 6 * 3600, "M": 12 * 3600, "Q": 24 * 3600, "A": 72 * 3600}
ERROR_TTL = 1800          # a failed series is tried again after half an hour
YEARS = {"D": 2, "W": 4, "M": 8, "Q": 18, "A": 30}
WORKERS = 4
FOREGROUND = 12           # series fetched inside one request, at most
DEADLINE = 18.0           # seconds of a request spent on fetching
PERIOD = {"D": "DoD", "W": "WoW", "M": "MoM", "Q": "QoQ", "A": "YoY"}
PERIOD_PT = {"DoD": "no dia", "WoW": "na semana", "MoM": "no mês", "QoQ": "no trimestre", "YoY": "no ano"}
FRED_CSV = "https://fred.stlouisfed.org/graph/fredgraph.csv"
_inflight: set[str] = set()
_lock = threading.Lock()


# ------------------------------------------------------------------ fetching

def _fred_csv(code: str, years: int) -> dict:
    """FRED series through the public CSV of its chart page (no key)."""
    from .macroseries import parse_fred_csv
    start = (date.today() - timedelta(days=365 * years + 30)).isoformat()
    text = get_bytes(f"{FRED_CSV}?{urllib.parse.urlencode({'id': code, 'cosd': start})}", "FRED", timeout=40).decode("utf-8", "replace")
    rows = parse_fred_csv(text)
    if not rows:
        raise SourceError("FRED", f"{code}: CSV sem observações / {code}: CSV without observations")
    return {"obs": [{"date": d, "value": v} for d, v in rows], "source": "FRED (public CSV)", "ingested_at": now_iso(), "stale": False, "error": None}


def fetch(sid: str, years: int) -> dict:
    """{obs: [{date, value}], source, ingested_at, stale, error} of a library series (derived ones included)."""
    if sid == "CRACK:321":
        return _crack(years)
    prefix, _, code = sid.partition(":")
    if prefix == "FRED" and config.MODE != "fixtures" and not config.FRED_API_KEY:
        return _fred_csv(code, years)
    from .app import _series  # late: app imports the modules that import this one
    s = _series(sid, years)
    if not any(o["value"] is not None for o in s.get("obs") or []):
        raise SourceError(str(s.get("source") or prefix), str(s.get("error") or f"{sid}: sem observações / {sid}: no observations"))
    return s


def _crack(years: int) -> dict:
    """3-2-1 crack spread: (2·gasoline + heating oil)·42/3 − WTI, US$/bbl, on the days all three traded."""
    ids = tax.DERIVED["CRACK:321"][0]
    parts = [fetch(i, years) for i in ids]
    m = [{o["date"]: o["value"] for o in p["obs"] if o["value"] is not None} for p in parts]
    days = sorted(set(m[0]) & set(m[1]) & set(m[2]))
    if not days:
        raise SourceError("FRED", "crack 3-2-1: sem datas comuns / no common dates")
    return {"obs": [{"date": d, "value": round((2 * m[0][d] * 42 + m[1][d] * 42) / 3 - m[2][d], 4)} for d in days],
            "source": f"{parts[0]['source']} · " + tax.DERIVED["CRACK:321"][1], "ingested_at": parts[0].get("ingested_at"),
            "stale": any(p.get("stale") for p in parts), "error": None}


# ------------------------------------------------------------------ pure computations

def change_of(value: float, prev: float, kind: str) -> tuple[float, str]:
    """(change, kind of change): "pct" falls back to "abs" when the base is ~0 or the sign changed."""
    if kind == "pct":
        if abs(prev) < 1e-9 or (value < 0) != (prev < 0):
            return value - prev, "abs"
        return (value / prev - 1) * 100 * (1 if prev > 0 else -1), "pct"
    return value - prev, "pp" if kind == "pp" else "abs"


def zscore(values: list[float], kind: str, window: int = 60) -> float | None:
    """The last change over the standard deviation of the up-to-60 changes before it (at least 8 of them)."""
    changes = [change_of(b, a, kind)[0] for a, b in zip(values, values[1:])]
    if len(changes) < 9:
        return None
    hist = changes[-window - 1:-1]
    mean = sum(hist) / len(hist)
    var = sum((c - mean) ** 2 for c in hist) / (len(hist) - 1)
    return None if var <= 1e-18 else changes[-1] / var ** 0.5


def decimals(v: float) -> int:
    a = abs(v)
    return 0 if a >= 1000 else 1 if a >= 100 else 2 if a >= 1 else 3 if a >= 0.01 else 4


def fmt(v: float, lang: str, nd: int | None = None) -> str:
    s = f"{v:,.{decimals(v) if nd is None else nd}f}"
    return s.replace(",", "\0").replace(".", ",").replace("\0", ".") if lang == "pt" else s


def direction(chg: float, chg_kind: str) -> str:
    """up | down | flat; flat when the printed change would be zero."""
    tol = 0.05 if chg_kind == "pct" else 0.005 if chg_kind == "pp" else 0.5 * 10 ** -decimals(chg)
    return "flat" if abs(chg) < tol else "up" if chg > 0 else "down"


NO_UNIT = {"índice", "index", "razão", "ratio"}  # not printed after a value


def headline(name: str, value: float, unit: str, chg: float, chg_kind: str, period: str, lang: str) -> str:
    """'US retail sales Rises 1.2% to 712,345 US$ m MoM' / 'Vendas no varejo (EUA) sobe 1,2%, para 712.345 US$ mi (no mês)'."""
    d = direction(chg, chg_kind)
    unit = "" if unit in NO_UNIT else unit
    amount = {"pct": f"{fmt(abs(chg), lang, 1)}%", "pp": f"{fmt(abs(chg), lang, 2)} p.p.", "abs": f"{fmt(abs(chg), lang)} {unit}".strip()}[chg_kind]
    if unit.startswith("%"):
        val = f"{fmt(value, lang, 2)}{unit}" if unit == "%" else f"{fmt(value, lang, 2)}% {unit[1:].strip()}"
    else:
        val = f"{fmt(value, lang)} {unit}".strip()
    if lang == "en":
        verb = {"up": f"Rises {amount} to", "down": f"Falls {amount} to", "flat": "Unchanged at"}[d]
        return f"{name} {verb} {val} {period}"
    tail = PERIOD_PT[period]
    verb = {"up": f"sobe {amount}, para", "down": f"cai {amount}, para", "flat": "fica estável em"}[d]
    return f"{name} {verb} {val} ({tail})"


def thin(obs: list[tuple[str, float]], n: int) -> list[tuple[str, float]]:
    """At most n points, the last one always kept."""
    if len(obs) <= n:
        return obs
    step = (len(obs) - 1) / (n - 1)
    return [obs[round(i * step)] for i in range(n)]


def reduce(sid: str, s: dict, spec: dict) -> dict:
    """The stored record of a series: last, previous, change, YoY, z, sparkline and a thinned history."""
    obs = [(o["date"], float(o["value"])) for o in s.get("obs") or [] if o["value"] is not None]
    if not obs:
        raise SourceError(str(s.get("source") or sid), f"{sid}: sem observações / {sid}: no observations")
    kind, freq = spec["kind"], spec["freq"]
    values = [v for _, v in obs]
    prev = obs[-2] if len(obs) > 1 else None
    chg = change_of(obs[-1][1], prev[1], kind) if prev else (None, None)
    ago = ecst.year_ago([{"date": d, "value": v} for d, v in obs], "W" if freq == "W" else freq)
    if freq == "W":
        target = ecst.minus_year(obs[-1][0])
        cands = [o for o in obs if o[0] <= target]
        ago = {"date": cands[-1][0], "value": cands[-1][1]} if cands else None
    yoy = change_of(obs[-1][1], ago["value"], kind) if ago else (None, None)
    z = zscore(values[-160:], kind)
    return {"id": sid, "value": obs[-1][1], "date": obs[-1][0], "prev": prev[1] if prev else None, "prev_date": prev[0] if prev else None,
            "chg": chg[0], "chg_kind": chg[1], "yoy": yoy[0], "yoy_kind": yoy[1], "z": round(z, 2) if z is not None else None,
            "spark": [v for _, v in obs[-60:]], "hist": [[d, v] for d, v in thin(obs[-600:], 160)], "n": len(obs), "first": obs[0][0],
            "src": s.get("source"), "ingested_at": s.get("ingested_at"), "stale": bool(s.get("stale"))}


# ------------------------------------------------------------------ cache

def _key(sid: str) -> str:
    # a series outside the library is there because the user pinned it: its own (personal) kv namespace
    return f"bi:kd:{sid}" if sid in tax.SERIES else f"bi:pin:{sid}"


def cached(sid: str) -> dict | None:
    """The stored record ({..., epoch}) or None; an {error} record when the last try failed and nothing older exists."""
    raw = store.kv_get(_key(sid))
    try:
        r = json.loads(raw) if raw else None
    except ValueError:
        return None
    return r if isinstance(r, dict) else None


def is_fresh(rec: dict | None, freq: str) -> bool:
    if not rec:
        return False
    ttl = ERROR_TTL if rec.get("error") else TTL.get(freq, TTL["M"])
    return time.time() - rec.get("epoch", 0) < ttl


def refresh(sid: str) -> dict:
    """Fetch, reduce and store one series; on failure the old values stay, marked stale with the error."""
    spec = tax.SERIES.get(sid) or ad_hoc(sid)
    old = cached(sid)
    try:
        rec = reduce(sid, fetch(sid, YEARS.get(spec["freq"], 8)), spec)
        # when a new observation was first seen here: the closest thing to a release time that the series carries
        seen = old.get("seen_at") if old and old.get("date") == rec["date"] else (now_iso() if old and old.get("date") else None)
        rec = {**rec, "seen_at": seen, "error": None, "epoch": time.time()}
    except Exception as e:  # noqa: BLE001 — a series that fails is shown with its reason
        msg = str(e)[:220] or type(e).__name__
        rec = {**old, "stale": True, "error": msg, "epoch": time.time()} if old and old.get("date") else {"id": sid, "error": msg, "epoch": time.time()}
    store.kv_set(_key(sid), json.dumps(rec, ensure_ascii=False))
    return rec


def ad_hoc(sid: str) -> dict:
    """Spec of a series outside the library (a pin of My BI): label and frequency come from the source."""
    prefix = sid.split(":", 1)[0]
    if prefix not in tax.PUBLIC_PREFIXES or ":" not in sid:
        raise ValueError(f"série fora da biblioteca: {sid} / series outside the library: {sid}")
    return {"id": sid, "pt": sid, "en": sid, "unit": "", "freq": "D" if prefix == "YF" else "M", "kind": "pct", "good": "none"}


def collect(ids: list[str], max_fetch: int = FOREGROUND, deadline: float = DEADLINE) -> tuple[dict[str, dict], list[str]]:
    """({id: record}, ids still pending). Fresh records are read; at most max_fetch others are fetched now (pool of 4,
    inside the deadline); what is left is refreshed in background."""
    store.db()
    recs = {i: cached(i) for i in ids}
    need = [i for i in ids if not is_fresh(recs[i], (tax.SERIES.get(i) or {"freq": "M"})["freq"])]
    # series without any value first, then the oldest
    need.sort(key=lambda i: (recs[i] is not None, (recs[i] or {}).get("epoch", 0)))
    now_ids, later = need[:max_fetch], need[max_fetch:]
    if now_ids and config.MODE != "fixtures":
        with _lock:
            mine = [i for i in now_ids if i not in _inflight]
            _inflight.update(mine)
        later += [i for i in now_ids if i not in mine]
        pool = ThreadPoolExecutor(max_workers=WORKERS, thread_name_prefix="bi-kd")

        def one(i):
            try:
                return i, refresh(i)
            finally:
                with _lock:
                    _inflight.discard(i)
                store.close()

        futs = {pool.submit(one, i): i for i in mine}
        done, not_done = wait(futs, timeout=deadline)
        for f in done:
            try:
                i, r = f.result()
                recs[i] = r
            except Exception:  # noqa: BLE001 — refresh() reports its own errors
                pass
        later += [futs[f] for f in not_done]  # they finish in background
        pool.shutdown(wait=False)
    bg = [i for i in later if i not in _inflight]
    if bg:
        refresh_later(bg)
    pending = [i for i in ids if not (recs.get(i) or {}).get("date") and not (recs.get(i) or {}).get("error")]
    return {i: r for i, r in recs.items() if r}, pending


def refresh_later(ids: list[str]) -> bool:
    """Refresh series in background (single flight per id). True when something was started."""
    if config.MODE == "fixtures":
        return False
    with _lock:
        ids = [i for i in dict.fromkeys(ids) if i not in _inflight][:80]
        _inflight.update(ids)
    if not ids:
        return False

    def run():
        def one(i):
            try:
                refresh(i)
            except Exception:  # noqa: BLE001
                pass
            finally:
                with _lock:
                    _inflight.discard(i)
                store.close()
        with ThreadPoolExecutor(max_workers=3, thread_name_prefix="bi-kd-bg") as pool:
            list(pool.map(one, ids))

    threading.Thread(target=run, daemon=True, name="bi-keydata").start()
    return True


def updating() -> int:
    return len(_inflight)


# ------------------------------------------------------------------ rows

def kd_row(sid: str, rec: dict | None) -> dict:
    """One Key Data row of the contract (label, change, headlines); rows without data carry their error."""
    spec = tax.SERIES.get(sid) or ad_hoc(sid)
    unit_en = tax.UNIT_EN.get(spec["unit"], spec["unit"])
    out = {"id": sid, "node": tax.SERIES_NODE.get(sid), "name": spec["pt"], "name_en": spec["en"], "unit": spec["unit"], "unit_en": unit_en, "freq": spec["freq"],
           "kind": spec["kind"], "good": spec["good"], "value": None, "date": None, "prev": None, "prev_date": None, "chg": None, "chg_kind": None,
           "period": PERIOD.get(spec["freq"], "MoM"), "dir": None, "headline_pt": None, "headline_en": None, "z": None, "yoy": None, "yoy_kind": None, "seen_at": None,
           "src": None, "ingested_at": None, "stale": False, "error": None, "partial": False, "note": tax.DERIVED[sid][1] if sid in tax.DERIVED else None}
    if not rec:
        return out
    out["error"] = rec.get("error")
    if not rec.get("date"):
        return out
    out.update({k: rec.get(k) for k in ("value", "date", "prev", "prev_date", "chg", "chg_kind", "z", "yoy", "yoy_kind", "seen_at", "src", "ingested_at")})
    out["stale"] = bool(rec.get("stale"))
    out["partial"] = sid.startswith("YF:") and rec["date"] == date.today().isoformat()  # the session may still be open
    if rec.get("chg") is not None:
        out["dir"] = direction(rec["chg"], rec["chg_kind"])
        out["headline_pt"] = headline(spec["pt"], rec["value"], spec["unit"], rec["chg"], rec["chg_kind"], out["period"], "pt")
        out["headline_en"] = headline(spec["en"], rec["value"], unit_en, rec["chg"], rec["chg_kind"], out["period"], "en")
    return out


def lib_row(sid: str, rec: dict | None, hist: bool = False) -> dict:
    """One Data Library row: {id, pt, en, unit, freq, last, date, prev, chg, yoy, z, spark, error, pending…}."""
    k = kd_row(sid, rec)
    out = {"id": sid, "pt": k["name"], "en": k["name_en"], "unit": k["unit"], "unit_en": k["unit_en"], "freq": k["freq"], "kind": k["kind"], "good": k["good"],
           "last": k["value"], "date": k["date"], "prev": k["prev"], "prev_date": k["prev_date"], "chg": k["chg"], "chg_kind": k["chg_kind"], "yoy": k["yoy"],
           "yoy_kind": k["yoy_kind"], "z": k["z"], "dir": k["dir"], "spark": (rec or {}).get("spark") or [], "first": (rec or {}).get("first"), "src": k["src"],
           "ingested_at": k["ingested_at"], "stale": k["stale"], "error": k["error"], "partial": k["partial"], "pending": not rec, "note": k["note"]}
    if hist:
        out["hist"] = (rec or {}).get("hist") or []
    return out


def order(rows: list[dict], sort: str = "date") -> list[dict]:
    """date: newest observation first, then the largest |z|; z: largest |z| first; node: taxonomy order."""
    if sort == "z":
        return sorted(rows, key=lambda r: -abs(r["z"] or 0))
    if sort == "node":
        pos = {n: i for i, n in enumerate(tax.NODES)}
        return sorted(rows, key=lambda r: pos.get(r["node"], 999))
    return sorted(rows, key=lambda r: (r["seen_at"] or r["date"] or "", abs(r["z"] or 0)), reverse=True)


def mix(rows: list[dict], limit: int) -> list[dict]:
    """The first rows of `order`, with at most two daily (market) series, so a release is not pushed out by five closes."""
    out, daily = [], 0
    for r in rows:
        if r["freq"] == "D":
            if daily >= 2:
                continue
            daily += 1
        out.append(r)
        if len(out) >= limit:
            break
    return out + [r for r in rows if r not in out][: max(0, limit - len(out))]


# ------------------------------------------------------------------ spotlight

def monthly(obs: list[tuple[str, float]]) -> list[tuple[str, float]]:
    """Last observation of each month."""
    by: dict[str, float] = {}
    for d, v in obs:
        by[d[:7]] = v
    return sorted(by.items())


def spotlight_candidates(node: str | None) -> list[str]:
    if not node or node == "eq":
        return list(tax.SPOTLIGHTS)
    sub = [n for n in tax.subtree(node) if n in tax.SPOTLIGHTS]
    if sub:
        return sub
    return [n for n in reversed(tax.path(node)) if n in tax.SPOTLIGHTS]


def pick_spotlight(node: str | None, recs: dict[str, dict | None], today: date | None = None) -> tuple[str | None, float | None]:
    """(node with a chart, its z): the candidate whose series had the largest |z| with an observation in the last 14 days
    (monthly and slower series: in the last 70); without any, the first candidate that has data."""
    today = today or date.today()
    best, first = (None, -1.0), None
    for n in spotlight_candidates(node):
        for sid in tax.SPOTLIGHTS[n]["ids"]:
            r = recs.get(sid)
            if not r or not r.get("date"):
                continue
            first = first or n
            age = (today - date.fromisoformat(r["date"][:10])).days
            if r.get("z") is None or age > (14 if tax.SERIES[sid]["freq"] in ("D", "W") else 70 if tax.SERIES[sid]["freq"] == "M" else 200):
                continue
            if abs(r["z"]) > best[1]:
                best = (n, abs(r["z"]))
    return (best[0], best[1]) if best[0] else (first or (spotlight_candidates(node) or [None])[0], None)


def build_spotlight(node: str) -> dict:
    """The chart of a SPOTLIGHTS entry from the full series (monthly steps, up to five years)."""
    d = tax.SPOTLIGHTS[node]
    years = d.get("years", 5)
    cut = (date.today() - timedelta(days=int(365.25 * years))).isoformat()[:7]
    series, srcs, asof = [], [], None
    for sid in d["ids"]:
        s = fetch(sid, years + 1)
        obs = monthly([(o["date"], o["value"]) for o in s["obs"] if o["value"] is not None])
        obs = [(m, v) for m, v in obs if m >= cut]
        if not obs:
            raise SourceError(str(s.get("source") or sid), f"{sid}: sem observações / no observations")
        series.append((sid, dict(obs)))
        last = max(o["date"] for o in s["obs"] if o["value"] is not None)
        asof = max(asof or last, last)
        src = str(s.get("source") or sid)
        if src not in srcs:
            srcs.append(src)
    x = sorted({m for _, o in series for m in o})
    out = []
    for sid, o in series:
        vals = [o.get(m) for m in x]
        if d.get("mode") == "index":
            base = next((v for v in vals if v), None)
            vals = [v / base * 100 if v is not None and base else None for v in vals]
        out.append({"id": sid, "name": tax.SERIES[sid]["pt"], "name_en": tax.SERIES[sid]["en"], "values": [round(v, 4) if v is not None else None for v in vals]})
    unit = "base 100" if d.get("mode") == "index" else tax.SERIES[d["ids"][0]]["unit"]
    return {"node": node, "title": d["pt"], "title_en": d["en"], "kind": d["kind"], "x": x, "series": out, "unit": unit,
            "unit_en": "base 100" if d.get("mode") == "index" else tax.UNIT_EN.get(unit, unit), "source": " · ".join(srcs), "asof": asof,
            "cmd": f"SERIES {d['ids'][0]}" if not d["ids"][0].startswith("CRACK") else f"SERIES {tax.DERIVED[d['ids'][0]][0][2]}",
            "note": next((tax.DERIVED[i][1] for i in d["ids"] if i in tax.DERIVED), None)}


def spotlight(node: str | None, fetch_now: bool = True) -> dict | None:
    """The spotlight of a node (or the home): cached 6 h per chart. Without fetch_now only a stored chart is returned, and
    a missing one is built in background. The rule and the z that chose it are returned (`why`)."""
    store.db()
    cands = spotlight_candidates(node)
    if not cands:
        return None
    recs = {i: cached(i) for n in cands for i in tax.SPOTLIGHTS[n]["ids"]}
    pick, z = pick_spotlight(node, recs)
    if not pick:
        return None
    key = f"bi:spot:{pick}"
    raw = store.kv_get(key)
    hit = json.loads(raw) if raw else None
    if hit and time.time() - hit["epoch"] < 6 * 3600:
        return {**hit["data"], "stale": False, "ingested_at": hit["ingested_at"], "why": {"z": z, "candidates": len(cands)}}

    def build() -> dict:
        data = build_spotlight(pick)
        rec = {"epoch": time.time(), "ingested_at": now_iso(), "data": data}
        store.kv_set(key, json.dumps(rec, ensure_ascii=False))
        return rec

    if fetch_now and config.MODE != "fixtures":
        try:
            rec = build()
            return {**rec["data"], "stale": False, "ingested_at": rec["ingested_at"], "why": {"z": z, "candidates": len(cands)}}
        except Exception as e:  # noqa: BLE001
            if hit:
                return {**hit["data"], "stale": True, "error": str(e)[:200], "ingested_at": hit["ingested_at"], "why": {"z": z, "candidates": len(cands)}}
            raise
    if config.MODE != "fixtures":
        _build_later(key, build)
    return {**hit["data"], "stale": True, "ingested_at": hit["ingested_at"], "why": {"z": z, "candidates": len(cands)}} if hit else None


def _build_later(key: str, build) -> None:
    with _lock:
        if key in _inflight:
            return
        _inflight.add(key)

    def run():
        try:
            build()
        except Exception:  # noqa: BLE001 — tried again on the next request
            pass
        finally:
            with _lock:
                _inflight.discard(key)
            store.close()

    threading.Thread(target=run, daemon=True, name="bi-spotlight").start()
