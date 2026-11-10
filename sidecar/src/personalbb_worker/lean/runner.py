"""Load a LEAN strategy file and run it: run(source, params, provider) -> result dict (engine.Backtest.result plus
status / error / traceback).

Imports a strategy makes are served here, never from the network: `AlgorithmImports`, LEAN's model packages
(`Alphas.X`, `Portfolio.X`, `Execution.X`, `Risk.X`, `Selection.X`), `QuantConnect.*`, `System.*` and `clr` map to
the AlgorithmImports namespace; a bare module name (`from BaseFrameworkRegressionAlgorithm import …`) is looked up
in the strategy's own folder(s). Modules loaded that way are dropped from sys.modules after the run.

The algorithm class is the QCAlgorithm subclass defined in the file whose name matches the file name, else the one
no other class in the file derives from (the last such). Strategy code runs with the worker's own trust level
(the user's machine), as NB notebooks do; the worker runs it in a child process (see child.py) so a crash or a
runaway loop cannot take the worker down.
"""

import contextlib
import hashlib
import importlib.abc
import importlib.machinery
import importlib.util
import io
import sys
import traceback
import types
from pathlib import Path

from . import imports as _api
from .algorithm import QCAlgorithm, _setup
from .engine import Backtest, user_traceback
from .orders import Transactions
from .symbols import UnsupportedData

VIRTUAL_ROOTS = ("AlgorithmImports", "Alphas", "Portfolio", "Execution", "Risk", "Selection", "QuantConnect", "System",
                 "clr", "Algorithm", "Common", "Orders")


class _VirtualLoader(importlib.abc.Loader):
    def create_module(self, spec):
        return None

    def exec_module(self, module):
        parts = module.__name__.split(".")
        leaf = parts[-1]
        if len(parts) > 1 and parts[0] in ("Alphas", "Portfolio", "Execution", "Risk", "Selection", "Orders") \
                and leaf[:1].isupper() and not hasattr(_api, leaf):
            raise ImportError(f"{module.__name__}: {leaf} is not implemented in PersonalBB's LEAN engine")
        module.__dict__.update({k: v for k, v in vars(_api).items() if not k.startswith("__")})
        module.__path__ = []  # a package, so Alphas.X resolves too
        module.AddReference = _api.clr_add_reference


class _Finder(importlib.abc.MetaPathFinder):
    def __init__(self, folders):
        self.folders = [Path(f) for f in folders if f]
        self.loaded: set[str] = set()

    def find_spec(self, fullname, path=None, target=None):
        root = fullname.split(".")[0]
        if root in VIRTUAL_ROOTS:
            self.loaded.add(fullname)
            return importlib.machinery.ModuleSpec(fullname, _VirtualLoader(), is_package=True)
        if "." in fullname:
            return None
        for folder in self.folders:
            p = folder / f"{fullname}.py"
            if p.is_file():
                self.loaded.add(fullname)
                return importlib.util.spec_from_file_location(fullname, p)
        return None


@contextlib.contextmanager
def strategy_imports(folders):
    finder = _Finder(folders)
    saved = {n: sys.modules.pop(n) for n in list(sys.modules) if n.split(".")[0] in VIRTUAL_ROOTS}
    sys.meta_path.insert(0, finder)
    try:
        yield finder
    finally:
        if finder in sys.meta_path:
            sys.meta_path.remove(finder)
        for n in list(sys.modules):
            if n in finder.loaded or n.split(".")[0] in VIRTUAL_ROOTS:
                sys.modules.pop(n, None)
        sys.modules.update(saved)


def code_hash(source: str) -> str:
    return hashlib.sha256(source.encode("utf-8")).hexdigest()[:16]


def load_class(source: str, filename: str = "<strategy>", module_name: str | None = None):
    """Execute the strategy source in a fresh module and return (module, algorithm class)."""
    name = module_name or f"pbb_algo_{code_hash(source)}"
    mod = types.ModuleType(name)
    mod.__file__ = filename
    sys.modules[name] = mod
    try:
        exec(compile(source, filename, "exec"), mod.__dict__)
    except BaseException:
        sys.modules.pop(name, None)
        raise
    own = [v for v in vars(mod).values() if isinstance(v, type) and issubclass(v, QCAlgorithm) and v is not QCAlgorithm
           and v.__module__ == name]
    if not own:
        own = [v for v in vars(mod).values() if isinstance(v, type) and issubclass(v, QCAlgorithm) and v is not QCAlgorithm]
    if not own:
        raise UnsupportedData("no QCAlgorithm subclass in the file")
    stem = Path(filename).stem
    for c in own:
        if c.__name__ == stem:
            return mod, c
    leaves = [c for c in own if not any(o is not c and issubclass(o, c) for o in own)]
    return mod, (leaves or own)[-1]


class _LogWriter(io.TextIOBase):
    def __init__(self, bt):
        self.bt, self.buf = bt, ""

    def write(self, s):
        self.buf += s
        while "\n" in self.buf:
            line, self.buf = self.buf.split("\n", 1)
            if line.strip():
                self.bt.log("print", line)
        return len(s)

    def flush(self):
        if self.buf.strip():
            self.bt.log("print", self.buf)
        self.buf = ""


def classify_error(exc: BaseException) -> str:
    """unsupported (needs data / API this engine lacks), timeout, or runtime (the strategy's own failure)."""
    if isinstance(exc, (UnsupportedData, NotImplementedError, NameError, ModuleNotFoundError)):
        return "unsupported"  # a LEAN / .NET type or a library (scipy, sklearn, keras…) this engine does not provide
    from .iotime import DataTimeLimit
    if isinstance(exc, (TimeoutError, DataTimeLimit)):
        return "timeout"
    msg = str(exc)
    if isinstance(exc, (AttributeError, ImportError)) and ("not implemented in PersonalBB" in msg or "not available in PersonalBB" in msg
                                                             or "No module named" in msg or "cannot import name" in msg):
        return "unsupported"
    if isinstance(exc, LookupError) and "no price" in msg.lower():
        return "data"
    return "runtime"


def seed_of(params: dict) -> int:
    """The run's seed (C12): params["seed"] when given, else 0, so the same inputs reproduce the same result."""
    try:
        return int(params.get("seed") or 0)
    except (TypeError, ValueError):
        return 0


@contextlib.contextmanager
def seeded(seed: int):
    """Seed Python's `random` and the np stand-in's generator for one run; the caller's random state is restored.
    Random() instances a strategy creates without a seed stay unseeded (os.urandom)."""
    import random
    from . import mininp
    state, np_state = random.getstate(), mininp.random._r.getstate()
    random.seed(seed)
    mininp.random.seed(seed)
    try:
        yield
    finally:
        random.setstate(state)
        mininp.random._r.setstate(np_state)


def series_input_until(name: str, s, until: str | None) -> dict:
    """One loaded series as the run read it: bars dated up to `until` (the run's explicit end — end parameter or
    set_end_date; None = open-ended = every bar). For a fixed-end run a bar after its end (today's bar refreshed by
    brapi, an import that extends the series) does not change the hash; for an open-ended run it does."""
    from ..manifest import series_input
    n = len(s.dates) if until is None else sum(1 for d in s.dates if d.isoformat() <= until)
    cut = lambda col: list(col[:n]) if col is not None else None  # noqa: E731 — dates are ascending
    return series_input(name, s.dates[:n], cut(s.open), cut(s.high), cut(s.low), cut(s.close), cut(s.volume),
                        cut(s.raw_close), currency=s.currency, until=until)


def provider_inputs(provider, until: str | None = None) -> list[dict]:
    """Manifest inputs of a run (C12): every price series the provider loaded (id, bars up to `until`, first/last
    date, SHA-256 of dates, OHLC, volume and as-traded closes) and every id it failed to load (a series that loads
    later changes the result too). Fundamentals, universes and option chains are not fingerprinted (run() lists the
    ones the run used in not_fingerprinted)."""
    inner = getattr(provider, "inner", provider)
    out = [series_input_until(k, s, until) for k, s in sorted(getattr(inner, "_cache", {}).items())]
    out += [{"name": k, "missing": True} for k in sorted(getattr(inner, "_fail", {}))]
    return out


def consumed_until(res: dict) -> str | None:
    """The last session the run processed (its equity curve's last date), as YYYY-MM-DD."""
    ds = res.get("dates") or []
    return str(ds[-1])[:10] if ds else None


def run(source: str, params: dict, provider, filename: str = "<strategy>", folders=(), progress=None,
        deadline_s: float | None = 600.0, capture_stdout: bool = True) -> dict:
    seed = seed_of(params)
    used: list[str] = []
    info: dict = {}
    with seeded(seed):
        res = _run(source, params, provider, filename, folders, progress, deadline_s, capture_stdout, used, info)
    res["consumed_until"] = consumed_until(res)
    # inputs: bars up to the explicit end only; an open-ended run (or one that failed before resolving its end)
    # hashes every bar, so a newly imported bar invalidates its cached result
    res["hash_until"] = until = info.get("end_explicit")
    try:
        res["inputs"] = provider_inputs(provider, until)
    except Exception as e:  # noqa: BLE001 — never lose a result over its manifest
        res["inputs_error"] = f"{type(e).__name__}: {e}"
    res["not_fingerprinted"] = used
    res["seed"] = seed
    return res


def _data_used(bt) -> list[str]:
    """Data the run read that its input hashes do not cover."""
    out = []
    if any(v is not None for v in getattr(bt, "_facts", {}).values()):
        out.append("fundamentos (CVM/SEC) / fundamentals (CVM/SEC)")
    if getattr(bt, "_universe_members", None):
        out.append("composição de universos / universe membership")
    if getattr(bt, "_options", None) is not None:
        out.append("cadeias de opções / option chains")
    return out


def _run(source: str, params: dict, provider, filename, folders, progress, deadline_s, capture_stdout,
         used: list, info: dict) -> dict:
    with strategy_imports(folders) as finder:
        bt = Backtest(None, params, provider, progress, deadline_s)
        mod_name = None
        try:
            mod, cls = load_class(source, filename)
            mod_name = mod.__name__
            algo = cls.__new__(cls)
            _setup(algo, bt)
            algo.__dict__["transactions"] = Transactions(bt)
            bt.algo = algo
            if cls.__init__ is not QCAlgorithm.__init__:
                cls.__init__(algo)
            out = io.StringIO()
            ctx = contextlib.redirect_stdout(_LogWriter(bt)) if capture_stdout else contextlib.nullcontext()
            with ctx:
                res = bt.run()
            del out
            res["error"] = None
            res["data_seconds"] = round(bt.provider.io_seconds, 2)
            res["modules"] = sorted(n for n in finder.loaded if n.split(".")[0] not in VIRTUAL_ROOTS)
            return res
        except BaseException as e:  # the strategy's failure is the result, not the worker's
            if isinstance(e, KeyboardInterrupt):
                raise
            kind = classify_error(e)
            res = {}
            if bt.algo is not None and bt.equity:
                try:
                    res = bt.result()
                except Exception:
                    res = {}
            res.update({"status": "error", "error": f"{type(e).__name__}: {e}", "error_kind": kind,
                        "traceback": user_traceback(e, filename), "notes": bt.notes,
                        "data_seconds": round(bt.provider.io_seconds, 2),
                        "logs": res.get("logs") or [{"time": t, "level": lv, "msg": m} for t, lv, m in bt.logs]})
            if kind == "runtime" and not res.get("traceback"):
                res["traceback"] = traceback.format_exc(limit=5)
            return res
        finally:
            used.extend(_data_used(bt))
            info["end_explicit"] = getattr(bt, "end_explicit", None)
            if mod_name:
                sys.modules.pop(mod_name, None)


def run_file(path, params, provider, folders=None, **kw) -> dict:
    p = Path(path)
    src = p.read_text(encoding="utf-8")
    return run(src, params, provider, str(p), folders if folders is not None else [p.parent], **kw)
