"""Strategy catalogue: the built-in LEAN algorithms (strategies/, classified in strategies/catalogue.json) and the
user's own (STATE_DIR/algos/*.py).

Classification (build()): every FinceptTerminal algorithm (root, alphas/, benchmarks/) is
  1. scanned statically for what this engine cannot feed: options, futures, coarse/fine/ETF universes, fundamental
     data, custom data (add_data), CFDs, ML / scientific libraries, pandas;
  2. dry-run offline on deterministic synthetic bars (feed.SyntheticProvider) — catches missing LEAN API surface;
  3. run for real on PersonalBB data over a short window — catches missing data and the strategy's own failures.
Only files passing all three are copied into strategies/ as "runnable" (with the helper modules they import);
the others stay listed with the reason. A strategy that asks for minute/hour/second/tick data is runnable but
flagged "intraday": it runs on daily bars. User files get the static scan only (runnable = "unknown" until run).
"""

import json
import re
import shutil
from datetime import date
from pathlib import Path

BUILTIN = Path(__file__).resolve().parent / "strategies"
EXAMPLES = Path(__file__).resolve().parent / "examples"   # PersonalBB's own LEAN examples, classified with the rest
CATALOGUE_JSON = BUILTIN / "catalogue.json"
SKIP_FILES = {"AlgorithmImports.py", "live_runner.py", "test_strategies.py", "main.py", "__init__.py"}
_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,80}$")

BLOCKERS = [
    ("options", r"add_option|AddOption|option_chain|OptionChain|add_index_option|OptionRight|OptionUniverse|OptionStrategies|OptionFilterUniverse|create_option"),
    ("futures", r"add_future|AddFuture|create_future|Futures\.|FutureChain|add_crypto_future|create_future|FuturesChains"),
    ("custom-data universe", r"add_universe\(\s*(?:[A-Z]\w*\s*,|ScheduledUniverse|ConstituentsUniverse|[A-Z]\w*Universe\(\s*[\"'])"),
    ("custom data feed", r"add_data\(|AddData\(|PythonData\)|PythonQuandl|USEnergy|SmartInsider|Benzinga|LinkedData"),
    ("CFDs", r"add_cfd|AddCfd"),
    ("C# interop", r"\bimport clr\b|AddReference"),
    ("ML / scientific library", r"^\s*(?:from|import)\s+(sklearn|scipy|statsmodels|tensorflow|keras|torch|talib|nltk|arch|hmmlearn|xgboost|lightgbm|cvxpy|pykalman)\b"),
    ("pandas", r"^\s*(?:from|import)\s+pandas\b|\bpd\.(?:DataFrame|Series|concat|read_csv|to_datetime|Timestamp)"),
]
RES_RE = re.compile(r"Resolution\.(TICK|Tick|SECOND|Second|MINUTE|Minute|HOUR|Hour|DAILY|Daily)")
SYM_RE = re.compile(r"""add_(?:equity|forex|crypto|index)\(\s*["']([A-Za-z0-9.\-^=]+)["']|Add(?:Equity|Forex|Crypto|Index)\(\s*["']([A-Za-z0-9.\-^=]+)["']""")


SHIM = """# PersonalBB: lets editors and linters resolve `from AlgorithmImports import *` in this folder.
# (When ALGO runs a strategy the engine serves AlgorithmImports itself; this file is not needed for that.)
from personalbb_worker.lean.imports import *  # noqa: F401,F403
"""


def user_dir() -> Path:
    from .. import config
    d = config.STATE_DIR / "algos"
    d.mkdir(parents=True, exist_ok=True)
    shim = d / "_AlgorithmImports_shim.py"
    if not (d / "AlgorithmImports.py").exists() and not shim.exists():
        try:
            (d / "AlgorithmImports.py").write_text(SHIM, encoding="utf-8")
        except OSError:
            pass
    return d


def header(source: str) -> dict:
    """Category / Description / Strategy ID from the Fincept header, the LEAN ### <summary> text, symbols named in
    add_equity / add_forex / add_crypto calls, the resolution asked for and the dates set in initialize."""
    def grab(rx):
        m = re.search(rx, source, re.M)
        return m.group(1).strip() if m else None
    summary = " ".join(x.strip() for x in re.findall(r"^\s*###\s*(?!<)(.+)$", source, re.M) if "<" not in x).strip()
    if not summary:
        m = re.search(r'class \w+\(QCAlgorithm[^)]*\):\s*\n\s*(?:\'\'\'|""")(.+?)(?:\'\'\'|""")', source, re.S)
        summary = " ".join(m.group(1).split()) if m else ""
    desc = grab(r"^# Description:\s*(.+)$") or ""
    if summary and (not desc or desc.endswith("...")):
        desc = summary
    res = [r.upper() for r in RES_RE.findall(source)]
    order = ["TICK", "SECOND", "MINUTE", "HOUR", "DAILY"]
    finest = min(res, key=order.index) if res else "DAILY"
    syms = []
    for a, b in SYM_RE.findall(source):
        s = (a or b).upper()
        if s not in syms:
            syms.append(s)
    start = re.search(r"set_start_date\(\s*(\d{4})\s*,\s*(\d{1,2})\s*,\s*(\d{1,2})|SetStartDate\(\s*(\d{4})\s*,\s*(\d{1,2})\s*,\s*(\d{1,2})", source)
    sd = None
    if start:
        g = [x for x in start.groups() if x]
        sd = f"{int(g[0]):04d}-{int(g[1]):02d}-{int(g[2]):02d}"
    return {"category": grab(r"^# Category:\s*(.+)$") or "User", "description": desc[:600],
            "fincept_id": grab(r"^# Strategy ID:\s*(\S+)"), "symbols": syms[:40], "resolution": finest,
            "intraday": finest != "DAILY", "start": sd}


B3_OPTION = re.compile(r"""add_option\(\s*["']([A-Z]{4}\d{1,2})["']""")


def static_reasons(source: str) -> list[str]:
    out = []
    for label, rx in BLOCKERS:
        if not re.search(rx, source, re.M):
            continue
        if label == "options":
            unds = re.findall(r"""(?:add_option|AddOption)\(\s*["']?([A-Za-z0-9_.]+)""", source)
            if unds and all(B3_OPTION.search(f'add_option("{u}"') for u in unds) and not re.search(
                    r"add_index_option|add_future_option|create_option|OptionStrategies", source):
                continue      # B3 equity options run (lean/options_b3.py)
            label = "options (US / index / future options: no free price history)"
        out.append(label)
    return out


# ---------------------------------------------------------------- listing

def _load_json() -> dict:
    try:
        return json.loads(CATALOGUE_JSON.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"strategies": [], "built": None}


def builtin_entries() -> list[dict]:
    out = []
    for e in _load_json().get("strategies", []):
        e = dict(e)
        e["id"] = f"b:{e['name']}"
        e["source"] = "builtin"
        e["available"] = (BUILTIN / e["file"]).is_file() if e.get("file") else False
        out.append(e)
    return out


def user_entries() -> list[dict]:
    out = []
    for p in sorted(user_dir().glob("*.py")):
        if p.name.startswith("_") or p.name == "AlgorithmImports.py":
            continue
        try:
            src = p.read_text(encoding="utf-8")
        except OSError:
            continue
        h = header(src)
        reasons = static_reasons(src)
        out.append({"id": f"u:{p.stem}", "name": p.stem, "file": p.name, "source": "user", "category": h["category"] if h["category"] != "User" else "User",
                    "description": h["description"], "symbols": h["symbols"], "resolution": h["resolution"],
                    "intraday": h["intraday"], "status": "not_runnable" if reasons else "unknown",
                    "runnable": None if not reasons else False,
                    "reason": ("needs " + ", ".join(reasons)) if reasons else None,
                    "modified": p.stat().st_mtime, "available": True})
    return out


def entries(q: str = "", category: str = "", runnable: str = "") -> list[dict]:
    items = user_entries() + builtin_entries()
    if q:
        terms = q.lower().split()
        items = [e for e in items if all(t in f"{e['name']} {e.get('description') or ''} {e.get('category') or ''} {' '.join(e.get('symbols') or [])}".lower()
                                         for t in terms)]
    if category:
        items = [e for e in items if (e.get("category") or "").lower() == category.lower()]
    if runnable in ("1", "true", "yes"):
        items = [e for e in items if e.get("runnable") is not False]
    elif runnable in ("0", "false", "no"):
        items = [e for e in items if e.get("runnable") is False]
    return items


def resolve(sid: str) -> tuple[dict, Path | None]:
    """(entry, file path or None) for b:Name / u:Name; LookupError when unknown."""
    sid = (sid or "").strip()
    kind, _, name = sid.partition(":")
    if not name:
        kind, name = "b", sid
    if not _NAME.match(name):
        raise LookupError(f"invalid strategy id {sid!r}")
    if kind == "u":
        p = user_dir() / f"{name}.py"
        if not p.is_file():
            raise LookupError(f"user strategy not found: {name}")
        e = next((x for x in user_entries() if x["name"] == name), None)
        return e, p
    e = next((x for x in builtin_entries() if x["name"] == name), None)
    if e is None:
        raise LookupError(f"strategy not found: {sid}")
    p = BUILTIN / e["file"] if e.get("file") else None
    return e, (p if p and p.is_file() else None)


def folders_for(sid: str) -> list[Path]:
    """Where a strategy's sibling imports are looked up."""
    return [user_dir(), BUILTIN] if sid.startswith("u:") else [BUILTIN, user_dir()]


def safe_name(name: str) -> str:
    n = re.sub(r"[^A-Za-z0-9_]", "_", (name or "").strip())
    if n.lower().endswith("_py"):
        n = n[:-3]
    if not n or not n[0].isalpha():
        n = "My" + n
    if not _NAME.match(n):
        raise ValueError("nome inválido / invalid name (letters, digits, _; starts with a letter)")
    return n


def copy_to_user(sid: str, name: str | None = None) -> dict:
    e, p = resolve(sid)
    if p is None:
        raise LookupError("este algoritmo não foi copiado para o repositório (não executável) / not available")
    base = safe_name(name or (e["name"] if e else p.stem))
    d = user_dir()
    target, n = d / f"{base}.py", 2
    while target.exists():
        target = d / f"{base}_{n}.py"
        n += 1
    shutil.copyfile(p, target)
    # helper modules the strategy imports from its folder come along (only when missing in the user folder)
    for dep in (e or {}).get("depends") or []:
        src = BUILTIN / f"{dep}.py"
        if src.is_file() and not (d / src.name).exists():
            shutil.copyfile(src, d / src.name)
    return {"id": f"u:{target.stem}", "file": str(target)}


def save_user(name: str, code: str, overwrite: bool = True) -> dict:
    if not isinstance(code, str) or not code.strip():
        raise ValueError("código vazio / empty code")
    if len(code) > 500_000:
        raise ValueError("arquivo grande demais / file too large (500 kB)")
    p = user_dir() / f"{safe_name(name)}.py"
    if p.exists() and not overwrite:
        raise ValueError(f"{p.name} já existe / already exists")
    p.write_text(code, encoding="utf-8", newline="\n")
    return {"id": f"u:{p.stem}", "file": str(p)}


# ---------------------------------------------------------------- build (developer tool)

def _files(src_dir: Path, examples: bool = True) -> list[Path]:
    fs = sorted(src_dir.glob("*.py")) + sorted((src_dir / "alphas").glob("*.py")) + sorted((src_dir / "benchmarks").glob("*.py"))
    fs += sorted(EXAMPLES.glob("*.py")) if examples and EXAMPLES.is_dir() else []
    return [f for f in fs if f.name not in SKIP_FILES and not f.name.startswith("_")]


def build(src_dir, provider_factory, start: str, end: str, dest: Path = BUILTIN, log=print, only: str | None = None,
          dry_deadline: float = 60.0, live_deadline: float = 180.0, examples: bool = True) -> dict:
    """Classify every algorithm under src_dir (see module doc), copy the runnable ones into dest, write
    catalogue.json. provider_factory() -> a feed provider for the live run (one per strategy, sharing nothing)."""
    from . import feed, runner
    src_dir = Path(src_dir)
    dest.mkdir(parents=True, exist_ok=True)
    folders = [src_dir, src_dir / "alphas", src_dir / "benchmarks"]
    rows, deps_needed = [], {}
    for f in _files(src_dir, examples):
        if only and not re.search(only, f.name):
            continue
        src = f.read_text(encoding="utf-8", errors="replace")
        h = header(src)
        try:
            origin = f.relative_to(src_dir).as_posix()
        except ValueError:
            origin = f"PersonalBB examples/{f.name}"
        row = {"name": f.stem, "file": None, "origin": origin, **h}
        reasons = static_reasons(src)
        if reasons:
            row.update(status="not_runnable", runnable=False, reason="needs " + ", ".join(reasons), stage="static")
            rows.append(row)
            continue
        params = {"start": start, "end": end}
        dry = runner.run(src, params, feed.SyntheticProvider(), str(f), folders, deadline_s=dry_deadline)
        if dry["status"] == "error":
            row.update(status="not_runnable", runnable=False, reason=dry["error"], stage="engine", kind=dry.get("error_kind"))
            rows.append(row)
            log(f"  engine  {f.name}: {dry['error'][:100]}")
            continue
        live = runner.run(src, params, provider_factory(), str(f), folders, deadline_s=live_deadline)
        if live["status"] != "error" and len(live.get("equity") or []) < 2:
            live = {**live, "status": "error", "error_kind": "data",
                    "error": "no sessions in the test window (the algorithm quits at once or its securities have no bars then)"}
        if live["status"] == "error":
            row.update(status="not_runnable", runnable=False, reason=live["error"], stage="live", kind=live.get("error_kind"))
            rows.append(row)
            log(f"  live    {f.name}: {live['error'][:100]}")
            continue
        st = live.get("stats") or {}
        row.update(status="intraday" if h["intraday"] else "runnable", runnable=True, reason=None, stage="live",
                   file=f.name, depends=live.get("modules") or [],
                   live_check={"date": date.today().isoformat(), "start": live.get("start"), "end": live.get("end"),
                               "total": st.get("total"), "sharpe": st.get("sharpe"), "max_drawdown": st.get("max_drawdown"),
                               "orders": len(live.get("orders") or []), "currency": live.get("currency"),
                               "data": [s["data_id"] for s in live.get("securities") or []][:12],
                               "benchmark": (live.get("benchmark") or {}).get("id"), "status": live["status"]})
        shutil.copyfile(f, dest / f.name)
        for dep in row["depends"]:
            deps_needed[dep] = src_dir
        rows.append(row)
        log(f"  ok      {f.name}: total {st.get('total')}, orders {row['live_check']['orders']}")
    for dep, root in deps_needed.items():
        for folder in (root, root / "alphas", root / "benchmarks"):
            p = folder / f"{dep}.py"
            if p.is_file() and not (dest / p.name).exists():
                shutil.copyfile(p, dest / p.name)
    old = {r["name"]: r for r in _load_json().get("strategies", [])} if only else {}
    for r in rows:
        old[r["name"]] = r
        stale = dest / f"{r['name']}.py"
        if not r.get("runnable") and stale.is_file() and r["name"] not in deps_needed:
            stale.unlink()
    allrows = sorted(old.values(), key=lambda r: (not r.get("runnable"), r.get("category") or "", r["name"]))
    data = {"built": date.today().isoformat(), "window": {"start": start, "end": end},
            "source": "FinceptTerminal 4.5.1 scripts/strategies (MIT-licensed strategy files, LEAN examples)",
            "counts": {"total": len(allrows), "runnable": sum(1 for r in allrows if r.get("runnable")),
                       "intraday": sum(1 for r in allrows if r.get("status") == "intraday")},
            "strategies": allrows}
    (dest / "catalogue.json").write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    return data["counts"]


def main(argv=None) -> int:
    """Rebuild the catalogue from a FinceptTerminal strategies folder (network: prices through the worker's sources).
    Run it in a sandbox state, never against the real one:
        python scripts/pbb_sandbox.py --keep algo -c "from personalbb_worker.lean.catalogue import main; main(['<dir>'])"
    """
    import sys
    from . import feed
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        print(main.__doc__)
        return 2
    start, end = (args[1], args[2]) if len(args) >= 3 else ("2024-01-02", "2025-06-30")
    prov = feed.DirectProvider()
    print(build(args[0], lambda: prov, start, end, log=lambda m: print(m, flush=True)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
