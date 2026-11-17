"""ALGO: run QuantConnect LEAN Python algorithms on PersonalBB data (engine: the lean/ package).

Routes
  GET  /api/algo/catalogue?q=&category=&runnable=1   built-in (classified) + the user's own strategies
  GET  /api/algo/strategy?id=b:Name|u:Name            one strategy: metadata and code (read-only view)
  POST /api/algo/copy  {id, name?}                     copy a built-in strategy into the user folder (to edit it)
  POST /api/algo/save  {name, code}                    write a user strategy (STATE_DIR/algos/<name>.py)
  POST /api/algo/run   {id, start?, end?, cash?, symbols?: {"SPY": "BOVA11"}, fill?: open|close, fees?: auto|zero,
                        benchmark?, parameters?: {...}, force?}  -> {job}
  GET  /api/algo/job/<job>?result=0|1                  status / progress, and the result once done
  POST /api/algo/cancel {job}
  GET  /api/algo/jobs                                  recent jobs

Runs are jobs: POST /run returns at once and the strategy runs in a child process (lean/child.py) with a time
limit (default 300 s, kill at +30 s); time spent downloading data (prices, fundamentals, universes, options) does not
count against it and has its own cap (PERSONALBB_ALGO_DATA_LIMIT, default 1800 s; lean/iotime.py). While a job runs it
reports data_seconds and loading (what is being downloaded). C13 (admission.py, docs/admission.md): jobs go through one
admission.JobQueue — at most MAX_PARALLEL (2) run at a time on two runner threads that exist only while there is work,
at most MAX_QUEUED (8) wait, and one more is refused with 429 + Retry-After; a queued job that is cancelled never
starts, a running one has its process tree ended at once (confirmed in the job status within 2 s); a job over its time
limit is ended the same way and leaves neither a process nor a thread behind. Results are cached in the kv table
by (strategy code hash, parameters, engine version and engine code hash, calendar day) — the same strategy and
parameters re-run on the same day reuse the result unless force=1 (prices are refreshed at most once a day here; the
result shows each series' last bar). C12 (docs/manifests.md): a cached result is reused only after its inputs are
checked — every price series the run loaded is loaded again through the same path and its bars up to the run's
explicit end (end parameter or set_end_date; every bar for an open-ended run) are hashed and compared with the result's
manifest (a same-day reimport or correction makes it run again: job.cache_invalidated says why; a bar after a fixed
end does not, a new bar for an open-ended run does). The check runs in the job thread under a
per-key lock and a run slot, so two requests for the same invalidated result run it once. The result carries an
execution manifest (result.manifest): engine, parameters, seed, input hashes, coverage, fingerprint; the job record
carries its fingerprint. The seed (parameter seed; 0 = omitted) seeds `random` and np.random; the child process runs
with PYTHONHASHSEED=0.
Strategy code runs with the user's own trust level (their machine), as NB notebooks do; nothing is fetched from
the network except prices through the worker's normal sources.
"""

import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time
import uuid
from datetime import date
from pathlib import Path

from . import admission, config, manifest, store
from .lean import catalogue, iotime
from .net import now_iso

CACHE_VERSION = 2  # 2: engine code hash in the key, input hashes checked on a hit (C12)
DEADLINE = float(os.environ.get("PERSONALBB_ALGO_DEADLINE", "300"))
KILL_MARGIN = 30.0  # seconds past the limit before the child is ended from outside (it stops itself first)
MAX_PARALLEL = admission.env_int("PERSONALBB_ALGO_PARALLEL", 2, 1, 8)  # child processes at once (CPU and memory)
MAX_QUEUED = admission.env_int("PERSONALBB_ALGO_QUEUE", 8, 0, 200)  # waiting for a runner; one more is a 429
MAX_JOBS = 30  # finished jobs kept for the job list
SRC_DIR = Path(__file__).resolve().parents[1]  # sidecar/src
INPROC = False         # tests: run in this process (with PROVIDER) instead of a child process
PROVIDER = None        # tests: provider factory for in-process runs

_jobs: dict[str, dict] = {}
_lock = threading.Lock()
_queue = admission.JobQueue("algo", MAX_PARALLEL, MAX_QUEUED, retry_after=15)
_ID = re.compile(r"^[A-Za-z0-9_.\-^=]{1,40}$")


def run_dir() -> Path:
    d = config.STATE_DIR / "algo_runs"
    d.mkdir(parents=True, exist_ok=True)
    return d


# ---------------------------------------------------------------- parameters

def _date(v, name):
    if v in (None, ""):
        return None
    s = str(v).strip()[:10]
    try:
        date.fromisoformat(s)
    except ValueError:
        raise ValueError(f"{name}: data AAAA-MM-DD / date YYYY-MM-DD") from None
    return s


def parse_params(body: dict) -> dict:
    p = {"start": _date(body.get("start"), "start"), "end": _date(body.get("end"), "end")}
    if p["start"] and p["end"] and p["start"] >= p["end"]:
        raise ValueError("início deve ser antes do fim / start must be before end")
    cash = body.get("cash")
    if cash not in (None, ""):
        try:
            c = float(str(cash).replace(",", "").replace("_", ""))
        except ValueError:
            raise ValueError("cash: número / number") from None
        if not 0 < c < 1e12:
            raise ValueError("cash: > 0")
        p["cash"] = c
    subs = {}
    for k, v in (body.get("symbols") or {}).items():
        k, v = str(k).strip().upper(), str(v or "").strip().upper()
        if not v:
            continue
        if not _ID.match(k) or not _ID.match(v):
            raise ValueError(f"símbolo inválido / invalid symbol: {k} → {v}")
        subs[k] = v
    if subs:
        p["symbols"] = subs
    fill = (body.get("fill") or "open").lower()
    if fill not in ("open", "close"):
        raise ValueError("fill: open | close")
    fees = (body.get("fees") or "auto").lower()
    if fees not in ("auto", "zero"):
        raise ValueError("fees: auto | zero")
    p["fill"], p["fees"] = fill, fees
    b = (body.get("benchmark") or "").strip().upper()
    if b:
        if not _ID.match(b):
            raise ValueError("benchmark inválido / invalid benchmark id")
        p["benchmark"] = b
    uni = (body.get("universe") or "").strip().upper()
    if uni:
        from .lean.universes import B3_POOLS
        if uni not in B3_POOLS | {"US100", "B3PIT"}:
            raise ValueError(f"universe: US100, B3PIT ou um índice B3 ({', '.join(sorted(B3_POOLS))}) / universe: US100, B3PIT or a B3 index ({', '.join(sorted(B3_POOLS))})")
        p["universe"] = uni
    oreq = body.get("option_requests")
    if oreq not in (None, ""):
        try:
            n = int(oreq)
        except ValueError:
            raise ValueError("option_requests: inteiro / integer") from None
        if not 0 <= n <= 2000:
            raise ValueError("option_requests: 0–2000")
        p["option_requests"] = n
    seed = body.get("seed")
    if seed not in (None, ""):
        try:
            sv = int(seed)
        except (TypeError, ValueError):
            raise ValueError("seed: inteiro / integer") from None
        if not 0 <= sv < 2 ** 31:
            raise ValueError("seed: 0 – 2147483647")
        if sv:  # 0 is the default: the same cache key as an omitted seed
            p["seed"] = sv
    params = body.get("parameters") or {}
    if params:
        if not isinstance(params, dict) or len(params) > 50:
            raise ValueError("parameters: objeto chave → valor / key → value object")
        p["parameters"] = {str(k)[:60]: str(v)[:200] for k, v in params.items()}
    return {k: v for k, v in p.items() if v is not None}


ENGINE_FILES = ("lean", "perfstats.py", "algo.py")
ENGINE_SKIP = ("lean/strategies", "lean/examples")


def engine_code() -> str:
    """SHA-256 of the engine's code (lean/ without the strategy library, perfstats, algo): an engine change that
    forgot to bump ENGINE_VERSION still misses the cache."""
    return manifest.code_sha256(ENGINE_FILES, ENGINE_SKIP)


def cache_key(source: str, params: dict) -> str:
    code = hashlib.sha256(source.encode("utf-8")).hexdigest()[:16]
    ph = hashlib.sha256(json.dumps(params, sort_keys=True).encode()).hexdigest()[:16]
    from .lean import ENGINE_VERSION
    return f"algo:v{CACHE_VERSION}.{ENGINE_VERSION}.{engine_code()[:12]}:{code}:{ph}:{date.today().isoformat()}"


def _provider():
    from .lean import feed
    return PROVIDER() if INPROC and PROVIDER else feed.DirectProvider()


def inputs_changed(inputs) -> str | None:
    """Why a cached result's inputs no longer hold (None: every series loads to the same SHA-256 over the bars the
    run consumed, up to each input's `until`). Loads each one through the run's own path — the worker's price route,
    which may refresh a source and write its caches (the same as a rerun would do)."""
    from .lean.runner import series_input_until
    if not isinstance(inputs, list) or not inputs:
        return "resultado sem manifesto de entradas / result without input hashes"
    prov = _provider()
    now = {}
    for x in inputs:
        name = str(x.get("name"))
        try:
            now[name] = series_input_until(name, prov.load(name), x.get("until"))
        except LookupError:
            now[name] = {"name": name, "missing": True}
    for x in inputs:
        y = now.get(str(x.get("name"))) or {}
        if bool(x.get("missing")) != bool(y.get("missing")) or x.get("sha256") != y.get("sha256"):
            if y.get("missing"):
                return f"{x.get('name')}: dados indisponíveis agora / data no longer available"
            if x.get("missing"):
                return f"{x.get('name')}: dados disponíveis agora / data now available"
            return (f"{x.get('name')}: dados mudaram / data changed ({x.get('rows')} → {y.get('rows')} barras / bars, "
                    f"última / last {x.get('last')} → {y.get('last')})")
    return None


def result_manifest(res: dict, job: dict, request: dict) -> dict:
    """Execution manifest of a backtest result (manifest.py)."""
    from .lean import ENGINE_VERSION
    metrics = {k: res.get(k) for k in ("status", "start", "end", "cash", "final", "currency", "dates", "equity",
                                         "stats", "benchmark", "trades", "orders")}
    sec = res.get("securities") or []
    return manifest.execution(
        "algo", module="lean", engine={"engine_version": ENGINE_VERSION, "cache_version": CACHE_VERSION},
        code=engine_code(),
        params={"strategy": job["strategy"], "code_sha256": hashlib.sha256(request["source"].encode("utf-8")).hexdigest(),
                "params": request["params"], "consumed_until": res.get("consumed_until"),
                "hash_until": res.get("hash_until")},
        seed=res.get("seed"), inputs=res.get("inputs") or [],
        coverage={"start": res.get("start"), "end": res.get("end"), "securities": len(sec),
                  "asof": max((s.get("asof") for s in sec if s.get("asof")), default=None)},
        not_fingerprinted=res.get("not_fingerprinted") or (), result=metrics)


def _data_revision(inputs) -> str | None:
    return manifest.digest(inputs) if isinstance(inputs, list) and inputs else None


# ---------------------------------------------------------------- execution

def _child_env() -> dict:
    env = dict(os.environ)
    env["PERSONALBB_STATE_DIR"] = str(config.STATE_DIR)
    env["PERSONALBB_DATA_DIR"] = str(config.DATA_DIR)
    env["PERSONALBB_MODE"] = config.MODE
    env["PYTHONPATH"] = os.pathsep.join([str(SRC_DIR), *[x for x in [env.get("PYTHONPATH")] if x]])
    env.pop("PERSONALBB_PORT", None)  # the child must never start a worker
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONHASHSEED"] = "0"  # C12: set / dict-of-set iteration order is the same in every run
    return env


def _run_child(job: dict, request: dict) -> dict:
    out = run_dir() / f"{job['id']}.json"
    request = {**request, "out": str(out), "deadline": DEADLINE}
    code = f"import sys; sys.path.insert(0, {str(SRC_DIR)!r}); from personalbb_worker.lean.child import main; sys.exit(main())"
    kw = {}
    if os.name == "nt":
        kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    errlog = run_dir() / f"{job['id']}.log"
    with open(errlog, "wb") as err:
        proc = subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err,
                                env=_child_env(), cwd=str(run_dir()), **kw)
        job["pid"] = proc.pid
        # kill timer: the backtest limit plus the time the child reports spent loading data (its heartbeat), so a
        # first run that downloads fundamentals for a whole universe is not killed mid-download (lean/iotime.py)
        io = {"s": 0.0}
        t0 = time.monotonic()

        def over_limit():
            return time.monotonic() - t0 > DEADLINE + iotime.allowed_io(io["s"]) + KILL_MARGIN

        # C13: cancelled (the job's token) or over the limit, the watch ends the whole process tree; when the block
        # is left neither the child nor the watcher thread is alive.
        with admission.ChildWatch(proc, _token(job), over_limit) as watch:
            try:
                try:
                    proc.stdin.write(json.dumps(request).encode("utf-8"))
                    proc.stdin.close()
                except OSError:  # the child was ended before it read its request (cancelled at once)
                    pass
                for line in proc.stdout:
                    try:
                        msg = json.loads(line.decode("utf-8", "replace"))
                    except ValueError:
                        continue
                    if "progress" in msg:
                        job["progress"] = msg["progress"]
                    if "io" in msg:
                        io["s"] = float(msg["io"] or 0)
                        job["data_seconds"] = msg["io"]
                        job["loading"] = msg.get("what") if msg.get("busy") else ""
                proc.wait()
            finally:
                job.pop("loading", None)
                for pipe in (proc.stdin, proc.stdout):
                    try:
                        pipe.close()
                    except OSError:
                        pass
        if watch.timed_out:
            job["killed"] = "time"
    try:
        res = json.loads(out.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        tail = ""
        try:
            tail = errlog.read_text(encoding="utf-8", errors="replace")[-1500:]
        except OSError:
            pass
        if job.get("cancelled"):
            raise RuntimeError("cancelado / cancelled")
        raise RuntimeError(f"o processo do backtest terminou sem resultado (código {proc.returncode}; limite {DEADLINE:.0f} s "
                           f"+ {io['s']:.0f} s de dados, máx. {iotime.DATA_LIMIT:.0f} s) / "
                           f"the backtest process ended without a result{(': ' + tail.strip().splitlines()[-1]) if tail.strip() else ''}")
    finally:
        for p in (out, errlog):
            try:
                p.unlink()
            except OSError:
                pass
    return res


def _run_inproc(job: dict, request: dict) -> dict:
    from .lean import feed, runner
    prov = iotime.TimedProvider(PROVIDER() if PROVIDER else feed.DirectProvider())

    def progress(x):
        _token(job).check()  # C13: a cancelled in-process run stops at its next progress step
        job["progress"] = x
        job["data_seconds"] = round(prov.io_seconds, 2)

    return runner.run(request["source"], request["params"], prov, request["filename"], request["folders"],
                      progress=progress, deadline_s=DEADLINE, capture_stdout=False)


_key_locks: dict[str, threading.Lock] = {}


def _key_lock(key: str) -> threading.Lock:
    with _lock:
        if len(_key_locks) > 200:  # drop idle locks
            for k in [k for k, v in _key_locks.items() if not v.locked()]:
                _key_locks.pop(k, None)
        return _key_locks.setdefault(key, threading.Lock())


def _cancelled(job: dict) -> bool:
    """A cancelled job ends with a terminal status (the UI polls until done / error)."""
    if not job.get("cancelled"):
        return False
    job.pop("loading", None)
    job.update(status="error", error="cancelado / cancelled", finished_at=job.get("finished_at") or now_iso())
    return True


def _cached(key: str) -> dict | None:
    hit = store.kv_get(key)
    try:
        return json.loads(hit) if hit else None
    except ValueError:
        return None


def _from_cache(job: dict, res: dict) -> bool:
    """Serve a cached result once its inputs are checked (C12). False when they changed (the job then runs); True
    when served or when the job was cancelled meanwhile (terminal status set)."""
    if _cancelled(job):
        return True
    job["status"] = "running"
    job["loading"] = "conferindo os dados do resultado em cache / checking the cached result's data"
    try:
        why = inputs_changed((res.get("manifest") or {}).get("inputs"))
    except Exception as e:  # noqa: BLE001 — cannot check: run again
        why = f"conferência falhou / check failed: {type(e).__name__}"
    finally:
        job.pop("loading", None)
    if _cancelled(job):
        return True
    if why:
        job["cache_invalidated"] = why
        return False
    m = res.get("manifest") or {}
    job.update(status="done", progress=1.0, result=res, cached=True, finished_at=now_iso(),
               manifest={"fingerprint": m.get("fingerprint"), "result_sha256": m.get("result_sha256"),
                         "data_revision": _data_revision(m.get("inputs"))})
    return True


def _token(job: dict) -> admission.CancelToken:
    """The job's cancellation token (admission.NEVER for a job dict that never went through the queue)."""
    handle = job.get("_handle")
    return handle.token if handle is not None else admission.NEVER


def _worker(job: dict, request: dict, check_cache: bool = True):
    # One job per cache key at a time: a second request for the same result waits, then finds the first one's result
    # in the cache (checked again) instead of running it twice. The queue already keeps two jobs with one key from
    # running together (the later one waits without a runner); the lock covers callers outside the queue. Runs on a
    # runner thread of _queue, which is the run slot (C13).
    with _key_lock(job["key"]):
        if _cancelled(job):
            return
        if check_cache:
            res = _cached(job["key"])
            if res is not None and _from_cache(job, res):
                return
        _run_job(job, request)


def _run_job(job: dict, request: dict):
    job["status"] = "running"
    job["started_at"] = now_iso()
    t0 = time.monotonic()
    try:
        res = (_run_inproc if INPROC else _run_child)(job, request)
        if job.get("cancelled"):  # an in-process run that ended while being cancelled: not a result to keep
            raise RuntimeError("cancelado / cancelled")
        res["computed_at"] = now_iso()
        res["seconds"] = round(time.monotonic() - t0, 2)
        res["params"] = request["params"]
        res["strategy"] = job["strategy"]
        try:
            m = res["manifest"] = result_manifest(res, job, request)
            job["manifest"] = {"fingerprint": m["fingerprint"], "result_sha256": m["result_sha256"],
                               "data_revision": _data_revision(m["inputs"])}
        except Exception as e:  # noqa: BLE001 — a manifest failure must not lose the result (nor be cached)
            res["manifest_error"] = f"{type(e).__name__}: {e}"
        if res.get("status") in ("completed", "quit") and "manifest" in res:
            try:
                store.kv_set(job["key"], json.dumps(res, ensure_ascii=False, default=str))
            except Exception:  # a cache write failure must not lose the result
                pass
        job["result"] = res
        job["status"] = "done" if res.get("status") != "error" else "error"
        job["error"] = res.get("error")
    except admission.Cancelled:
        job["status"] = "error"
        job["error"] = "cancelado / cancelled"
    except Exception as e:
        job["status"] = "error"
        job["error"] = str(e)
    finally:
        job["progress"] = 1.0 if job["status"] == "done" else job.get("progress", 0)
        job["finished_at"] = now_iso()


def start(sid: str, body: dict) -> dict:
    entry, path = catalogue.resolve(sid)
    if path is None:
        raise LookupError(f"{sid}: {(entry or {}).get('reason') or 'não executável / not runnable'}")
    source = path.read_text(encoding="utf-8")
    params = parse_params(body)
    key = cache_key(source, params)
    jid = uuid.uuid4().hex[:16]
    job = {"id": jid, "strategy": sid, "name": path.stem, "status": "queued", "progress": 0.0, "key": key,
           "created_at": now_iso(), "params": params, "cached": False}
    request = {"source": source, "filename": str(path), "folders": [str(f) for f in catalogue.folders_for(sid)],
               "params": params}
    check_cache = not body.get("force")
    with _lock:
        # C13: no thread per request. A full queue raises admission.Busy (429 + Retry-After) and nothing is recorded.
        job["_handle"] = _queue.submit(lambda handle: _worker(job, request, check_cache), key=key)
        _jobs[jid] = job
        finished = [j for j in sorted(_jobs.values(), key=lambda j: j["created_at"]) if j["status"] in ("done", "error")]
        for old in finished[:max(0, len(finished) - MAX_JOBS)]:
            _jobs.pop(old["id"], None)
    return _public(job, False)


def _public(job: dict, with_result: bool) -> dict:
    out = {k: v for k, v in job.items() if k not in ("result", "key", "pid") and not k.startswith("_")}
    if with_result and job.get("result") is not None:
        out["result"] = job["result"]
    return out


# ---------------------------------------------------------------- handlers

def h_catalogue(q):
    """Strategy catalogue: built-in LEAN algorithms (runnable / intraday-on-daily / not runnable with the reason) and the user's own files; q=search text, category, runnable=1|0."""
    items = catalogue.entries(q.get("q") or "", q.get("category") or "", q.get("runnable") or "")
    meta = catalogue._load_json()
    cats: dict[str, int] = {}
    for e in catalogue.entries():
        cats[e.get("category") or "?"] = cats.get(e.get("category") or "?", 0) + 1
    light = [{k: e.get(k) for k in ("id", "name", "source", "category", "description", "runnable", "status", "reason",
                                     "symbols", "resolution", "intraday", "live_check", "available", "origin", "start")}
             for e in items]
    return {"strategies": light, "categories": sorted(cats.items(), key=lambda kv: (-kv[1], kv[0])),
            "counts": meta.get("counts"), "built": meta.get("built"), "window": meta.get("window"),
            "user_dir": str(catalogue.user_dir()), "source": meta.get("source")}


def h_strategy(q):
    """One strategy by id (b:Name built-in, u:Name user): metadata, classification and the code (read-only)."""
    sid = q.get("id") or ""
    entry, path = catalogue.resolve(sid)
    code = path.read_text(encoding="utf-8") if path else None
    return {"strategy": {**(entry or {}), "id": sid}, "code": code, "path": str(path) if path else None,
            "editable": sid.startswith("u:")}


def h_copy(body):
    """Copy a built-in strategy into the user folder (STATE_DIR/algos) to edit it; body {id, name?}."""
    return catalogue.copy_to_user(str(body.get("id") or ""), body.get("name"))


def h_save(body):
    """Write a user strategy file; body {name, code, overwrite?}."""
    return catalogue.save_user(str(body.get("name") or ""), body.get("code") or "", bool(body.get("overwrite", True)))


def h_run(body):
    """Start a backtest job; body {id, start, end, cash, symbols {LEAN ticker: PersonalBB id}, fill open|close, fees auto|zero, benchmark, parameters, force}. Returns the job (status queued / done when cached)."""
    return start(str(body.get("id") or ""), body)


def h_job(q, jid):
    """Job status and progress; the result once done (result=0 to poll without it)."""
    job = _jobs.get(jid)
    if job is None:
        raise LookupError(f"job {jid} não encontrado (o worker reiniciou?) / job {jid} not found (worker restarted?)")
    return _public(job, (q.get("result") or "1") not in ("0", "false"))


def h_jobs(q):
    """Recent backtest jobs (no results)."""
    return {"jobs": [_public(j, False) for j in sorted(_jobs.values(), key=lambda j: j["created_at"], reverse=True)]}


def h_cancel(body):
    """Cancel a queued or running job; body {job}. A queued job leaves the queue and never starts; a running one has its process tree ended by its watcher (the status turns to error / cancelled within 2 s). Answered from memory, on the fast lane."""
    job = _jobs.get(str(body.get("job") or ""))
    if job is None:
        raise LookupError("job não encontrado / not found")
    job["cancelled"] = True
    handle = job.get("_handle")
    if handle is not None:
        _queue.cancel(handle)  # queued: removed; running: token cancelled → ChildWatch ends the process tree
    if job["status"] == "queued":
        job.update(status="error", error="cancelado / cancelled", finished_at=job.get("finished_at") or now_iso())
    return _public(job, False)


ROUTES_GET = [
    (r"^/api/algo/catalogue$", h_catalogue),
    (r"^/api/algo/strategy$", h_strategy),
    (r"^/api/algo/job/([a-f0-9]{8,32})$", h_job),
    (r"^/api/algo/jobs$", h_jobs),
]

ROUTES_POST = [
    (r"^/api/algo/copy$", h_copy),
    (r"^/api/algo/save$", h_save),
    (r"^/api/algo/run$", h_run),
    (r"^/api/algo/cancel$", h_cancel),
]
