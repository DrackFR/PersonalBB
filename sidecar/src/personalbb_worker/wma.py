"""WMA: contributions analyzer (World Macroeconomic Analyzer) — weighted component trees, contributions, transforms.

Routes (public data only, docs/econ-wma.md):
  GET /api/econ/wma/datasets   catalogue for Browse
  GET /api/econ/wma            one dataset × dimension × transform: periods, total line, every node of the tree

Loading: the dataset's panel (wma_datasets) is cached in kv ("wma:panel:v1:…", 6 h; raw source pulls are cached on
their own under "wma:src:…"). A request waits up to BUDGET seconds for a missing panel; when the build takes longer
(cold SIDRA/MOSPI caches) it answers {"status": "loading", "retry_after": 3} and the build goes on in a thread — the
UI polls. An expired panel is served at once (stale) while a fresh one is built.
"""

from __future__ import annotations

import threading
import time

from . import config, kvcache
from . import wma_datasets as D
from . import wma_engine as E
from .net import SourceError

PANEL_TTL = 6 * 3600
BUDGET = 8.0           # seconds a request waits for a panel being built (under the UI's 10 s "slow answer" mark)
RETRY_AFTER = 120      # a failed build is retried after this many seconds
DEFAULT_SPAN = {"M": 60, "Q": 40, "D": 180}   # periods shown without from/to: 5Y monthly, 10Y quarterly, 6M daily
TR_LABEL = {"mom": ["MoM%", "MoM%"], "yoy": ["YoY%", "YoY%"], "qoq": ["QoQ%", "QoQ%"], "saar": ["QoQ% anualizado", "QoQ% SAAR"],
            "chg": ["Variação", "Change"], "t3m": ["T3M-YoY%", "T3M-YoY%"], "wow": ["WoW%", "WoW%"],
            "t28d": ["T28D-YoY%", "T28D-YoY%"], "t91d": ["T91D-YoY%", "T91D-YoY%"]}
SPEND_TR_LABEL = {"qoq": ["3M/3M%", "3M/3M%"]}

_jobs: dict[str, dict] = {}
_jobs_lock = threading.Lock()


# ------------------------------------------------------------------ panel cache (kick-and-poll)

def _key(ds: str, opts: dict) -> str:
    """kv key of a panel. Daily spend from the Second Measure module gets its own namespace ("wma:sm"), so the ASK
    policy can classify it apart from the public panels ("wma")."""
    ns = "wma:sm:panel:v1" if ds == "US.SPEND" and D.second_measure() is not None else "wma:panel:v1"
    return f"{ns}:{ds}:{opts.get('group') or ''}:{opts.get('tier') or ''}"


def panel(ds: str, opts: dict, budget: float | None = None) -> dict:
    """{"status": ok|loading|error, "panel", "ingested_at", "stale", "error"}."""
    budget = BUDGET if budget is None else budget
    spec = D.DATASETS[ds]
    ttl = spec.get("ttl") or PANEL_TTL
    key = _key(ds, opts)
    _, rec = kvcache._load(key)
    if rec is not None and time.time() - rec["epoch"] < ttl:
        kvcache.touch(key)
        return {"status": "ok", "panel": rec["data"], "ingested_at": rec["ingested_at"], "stale": False, "error": None}
    with _jobs_lock:
        job = _jobs.get(key)
        failed = bool(job and job.get("error") and time.time() - job["ended"] < RETRY_AFTER)
        if config.MODE == "fixtures":
            job, failed = {"error": "sem rede no modo de exemplo / no network in fixtures mode", "ended": time.time(),
                           "done": threading.Event()}, True
            job["done"].set()
        elif not (job and job.get("running")) and not failed and not (
                rec is not None and job and time.time() - job["ended"] < RETRY_AFTER):  # a refresh just ran: keep the copy
            job = _jobs[key] = {"running": True, "error": None, "ended": 0.0, "done": threading.Event()}

            def run(job=job):
                try:
                    kvcache.cached(key, ttl, lambda: _build(ds, opts))
                except Exception as e:  # noqa: BLE001 — shown on the screen, never raised in the thread
                    job["error"] = str(e)[:300] or type(e).__name__
                finally:
                    job["running"] = False
                    job["ended"] = time.time()
                    job["done"].set()

            threading.Thread(target=run, name=f"wma-{ds}", daemon=True).start()
    if rec is None and not failed:
        job["done"].wait(budget)
        _, rec2 = kvcache._load(key)
        if rec2 is not None and time.time() - rec2["epoch"] < ttl:
            return {"status": "ok", "panel": rec2["data"], "ingested_at": rec2["ingested_at"], "stale": False, "error": None}
        failed = bool(job.get("error"))
    if rec is not None:
        return {"status": "ok", "panel": rec["data"], "ingested_at": rec["ingested_at"], "stale": True,
                "error": job.get("error") if failed else None}
    if failed:
        return {"status": "error", "panel": None, "ingested_at": None, "stale": False, "error": job.get("error")}
    return {"status": "loading", "panel": None, "ingested_at": None, "stale": False, "error": None}


def _build(ds: str, opts: dict) -> dict:
    try:
        return D.load(ds, opts)
    except (ValueError, KeyError, TypeError, IndexError, ZeroDivisionError) as e:  # bad source shape: keep a stale copy
        raise SourceError("WMA", f"{ds}: dados inesperados da fonte ({type(e).__name__}: {e}) / unexpected source data") from e


# ------------------------------------------------------------------ assembly

def _r(v, nd=5):
    return None if v is None else round(v, nd)


def _window(periods: list[str], freq: str, frm: str | None, to: str | None) -> tuple[int, int]:
    n = len(periods)
    if not n:
        return 0, 0
    i1 = n
    if to:
        t = E.norm_period(to, freq)
        i1 = next((i + 1 for i in range(n - 1, -1, -1) if periods[i] <= t), 0)
    if frm:
        f = E.norm_period(frm, freq)
        i0 = next((i for i in range(n) if periods[i] >= f), n)
    else:
        i0 = max(0, i1 - DEFAULT_SPAN.get(freq, 60))
    return i0, max(i0, i1)


def _ticker(nd: dict, dim: str, tr: str) -> str | None:
    t = nd.get("tickers") or {}
    return t.get(f"{dim}:{tr}") or t.get(dim) or nd.get("ticker")


def _title(spec: dict, p: dict, dim: str, tr: str, unit: str) -> list[str]:
    name = spec["name"]
    if p.get("title_override"):
        name = [p["title_override"], p["title_override"]]
    trl = (SPEND_TR_LABEL.get(tr) if spec["id"] == "US.SPEND" and p.get("freq") == "M" else None) or TR_LABEL.get(tr, [tr, tr])
    adj = f" {spec['adj']}" if spec.get("adj") else ""
    if dim == "contribution":
        if tr == "chg":
            return [f"Contribuições para a variação de {name[0]} ({unit}){adj}", f"Contributions to the change in {name[1]} ({unit}){adj}"]
        return [f"Contribuições para {name[0]} {trl[0]}{adj}", f"Contributions to {name[1]} {trl[1]}{adj}"]
    if dim == "growth":
        return [f"{name[0]} — componentes {trl[0]}{adj}", f"{name[1]} — components {trl[1]}{adj}"]
    if dim == "level":
        return [f"{name[0]} — componentes, nível ({unit}){adj}", f"{name[1]} — components, level ({unit}){adj}"]
    return [f"{name[0]} — pesos dos componentes (%)", f"{name[1]} — component weights (%)"]


def _empty(spec: dict, status: str, error=None, **kw) -> dict:
    return {"id": spec["id"], "status": status, "retry_after": 3 if status == "loading" else None,
            "title": list(spec["name"]), "subtitle": None, "source_line": None, "freq": spec["freq"], "unit": None,
            "periods": [], "total": None, "nodes": [], "last": None, "notes": [], "source": spec["source"],
            "ingested_at": None, "stale": False, "error": error, **kw}


def build_response(spec: dict, p: dict, dim: str, tr: str, method: str | None, root: str | None,
                   frm: str | None, to: str | None) -> dict:
    comp = E.compute(p, dim, tr, method)
    periods = p["periods"]
    root = root or p["root"]
    nodes_all = p["nodes"]
    by_id = {n["id"]: n for n in nodes_all}
    if root not in by_id:
        raise ValueError(f"nó desconhecido: {root} / unknown node: {root}")
    tree = E.subtree(nodes_all, root)
    depth = E.depths(tree, root)
    ch = E.children_map(tree)
    i0, i1 = _window(periods, p["freq"], frm, to)
    win = periods[i0:i1]

    def cut(xs):
        return [_r(v) for v in (xs or [None] * len(periods))[i0:i1]]

    total = comp["total"] if root == p["root"] else comp["values"].get(root)
    nodes_out = []
    for n in tree:
        if n["id"] == root:
            continue
        vals = comp["values"].get(n["id"])
        w = comp["weights"].get(n["id"]) or []
        wv, wd = None, None
        for k in range(min(i1, len(w)) - 1, -1, -1):
            if w[k] is not None:
                wv, wd = w[k], periods[k]
                break
        nodes_out.append({"id": n["id"], "parent": n["parent"], "label": n["label"], "ticker": _ticker(n, dim, tr),
                          "level": depth.get(n["id"]), "weight": _r(wv, 4), "weight_date": wd, "values": cut(vals),
                          "children_count": len(ch.get(n["id"], [])), "is_residual": bool(n.get("residual")),
                          **({"naics": n["naics"]} if n.get("naics") else {}),
                          **({"channel": n["channel"]} if n.get("channel") else {})})
    # residual of the selected root: official rounding rows are nodes already; else total − Σ children (contributions)
    if dim == "contribution" and (p.get("residual") or (p.get("family") == "splice" and E.RESID_ID in comp["values"])) \
            and not any(n.get("residual") for n in tree):
        kids = [comp["values"].get(c) for c in ch.get(root, [])]
        res = comp["values"].get(E.RESID_ID) if root == p["root"] else (
            E.residual(total, kids) if total is not None and kids and all(k is not None for k in kids) else None)
        if res is not None and p.get("family") == "levels" and all(v is None or abs(v) < 1e-9 for v in res[i0:i1]):
            res = None   # additive levels whose children cover the parent: nothing left over, no row
        if res is not None:
            nodes_out.append({"id": E.RESID_ID, "parent": root, "label": E.RESID_LABEL, "ticker": None, "level": 1,
                              "weight": None, "weight_date": None, "values": cut(res), "children_count": 0, "is_residual": True})
    tot = cut(total)
    # legend values: the latest period with bars (a flash headline alone does not move it), else the latest total
    last_i = next((k for k in range(len(win) - 1, -1, -1) if any(x["values"][k] is not None for x in nodes_out)), None)
    last_t = next((k for k in range(len(win) - 1, -1, -1) if tot[k] is not None), None)
    if last_i is None:
        last_i = last_t
    rn = by_id[root]
    unit = comp["unit"]
    notes = list(p.get("notes") or []) + list(comp.get("notes") or [])
    out = {
        "id": spec["id"], "status": "ok", "retry_after": None,
        "title": _title(spec, p, dim, tr, unit), "subtitle": rn["label"], "source_line": p.get("source_line"),
        "freq": p["freq"], "unit": unit, "transform": tr, "dim": dim,
        "method": (method or p.get("default_method")) if p.get("default_method") else None,
        "methods": spec.get("methods") or [], "group": p.get("group"), "groups": spec.get("groups") or [],
        "tiers": p.get("tiers") or [], "tier": p.get("tier"), "node": root,
        "transforms": list(p["tr"]) if p.get("tr") else list((p.get("lags") or {}).keys()),
        "dims": spec["dims"], "heat": spec["heat"], "adj": spec.get("adj") or None,
        "range": {"first": periods[0] if periods else None, "last": periods[-1] if periods else None},
        "periods": win,
        "total": {"id": root, "label": rn["label"], "ticker": _ticker(rn, dim, tr), "values": tot},
        "nodes": nodes_out,
        "last": {"period": win[last_i], "total": tot[last_i],
                 "values": {x["id"]: x["values"][last_i] for x in nodes_out}} if last_i is not None else None,
        "last_total": {"period": win[last_t], "value": tot[last_t]} if last_t is not None else None,
        "notes": notes, "source": p.get("source") or spec["source"],
        "error": None,
    }
    if p.get("provisional_from"):
        out["provisional_from"] = p["provisional_from"]
    if p.get("advance"):
        out["advance_period"] = p["advance"]
    if p.get("synthetic"):
        out["synthetic"] = True   # Second Measure DEMO feed: the UI marks the panel DEMO
    return out


# ------------------------------------------------------------------ routes

def h_datasets(q):
    """Catalogue of WMA datasets for Browse: id, title [pt, en], country (ISO2, EU = euro area), category, freq,
    transforms, dims, default_transform, source, heat (inflation|growth), methods/groups when the dataset has them."""
    return {"datasets": D.catalogue(), "dims": list(E.DIMS), "transform_labels": TR_LABEL}


def h_wma(q):
    """Contributions (or growth, level, weight) of a dataset's component tree, aligned on periods, with the published
    headline as the total line.

    q: ds= dataset id (IN.CPI, BR.IPCA, US.CPI, EA.HICP, GB.CPI, US.SPEND, US.GDP, US.NFP …; see /api/econ/wma/datasets);
    dim= contribution|growth|level|weight; tr= transform of the dataset (mom|yoy|qoq|saar|chg|t3m|wow|t28d|t91d);
    from= YYYY-MM-DD; to= YYYY-MM-DD; method= simple|exact (IN.CPI); group= sector|channel (US.SPEND);
    tier= (US.SPEND daily); node= node id to drill down (its children, total = the node)"""
    ds = (q.get("ds") or "").strip().upper()
    spec = D.DATASETS.get(ds)
    if spec is None:
        raise ValueError(f"ds: conjunto desconhecido '{ds}' (veja /api/econ/wma/datasets) / ds: unknown dataset '{ds}' "
                         f"(see /api/econ/wma/datasets)")
    dim = (q.get("dim") or "contribution").strip().lower()
    if dim not in spec["dims"]:
        raise ValueError(f"dim: {' | '.join(spec['dims'])} / dim: {' | '.join(spec['dims'])}")
    group = (q.get("group") or "").strip().lower() or None
    if group and group not in (spec.get("groups") or []):
        raise ValueError(f"group: {' | '.join(spec.get('groups') or ['—'])} / group: {' | '.join(spec.get('groups') or ['—'])}")
    opts = {"group": group or ((spec.get("groups") or [None])[0]), "tier": (q.get("tier") or "").strip() or None}
    method = (q.get("method") or "").strip().lower() or None
    if method and method not in (spec.get("methods") or []):
        raise ValueError(f"method: {' | '.join(spec.get('methods') or ['—'])} / method: {' | '.join(spec.get('methods') or ['—'])}")
    for k in ("from", "to"):
        v = q.get(k)
        if v and not (len(v) >= 7 and v[:4].isdigit() and v[4] == "-" and v[5:7].isdigit()):
            raise ValueError(f"{k}: AAAA-MM-DD / {k}: YYYY-MM-DD")
    got = panel(ds, opts)
    if got["status"] != "ok":
        return _empty(spec, got["status"], got.get("error"), dim=dim, transform=q.get("tr"))
    p = got["panel"]
    transforms = list(p["tr"]) if p.get("tr") else list((p.get("lags") or {}).keys())
    default_tr = "t91d" if p.get("freq") == "D" and "t91d" in transforms else spec["default_transform"]
    tr = (q.get("tr") or default_tr).strip().lower()
    if tr not in transforms:
        raise ValueError(f"tr: {' | '.join(transforms)} / tr: {' | '.join(transforms)}")
    out = build_response(spec, p, dim, tr, method, (q.get("node") or "").strip() or None, q.get("from"), q.get("to"))
    out.update(ingested_at=p.get("ingested_at") or got["ingested_at"], stale=bool(got["stale"] or p.get("stale")))
    if got.get("error"):
        out["error"] = got["error"]
    return out


ROUTES_GET = [
    (r"^/api/econ/wma/datasets$", h_datasets),
    (r"^/api/econ/wma$", h_wma),
]
