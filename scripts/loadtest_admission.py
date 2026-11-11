"""C13 load test (docs/admission.md): health, cached GETs and job cancellation while the worker's lanes are full.

    python scripts/loadtest_admission.py [--port 18150] [--seconds 12] [--json out.json] [--keep]

Starts its OWN fixtures worker (never the user's): port 18150 by default (only 18140-18159 are accepted), profile
"test", state/data/packs under %LOCALAPPDATA%/PersonalBB-Dev/state/test-k3-queues — the worker process checks those
paths before it imports anything else, and the folder is deleted afterwards (unless --keep). Nothing is downloaded:
fixtures mode is offline, and the load comes from three routes that exist only in this test worker (added by the
bootstrap below, not by the product):

    GET  /api/loadtest/sleep?ms=    waits (an I/O-bound request: a slow provider)          -> general lane
    GET  /api/dcfmc/LOADTEST?ms=    spins in pure Python (a simulation; holds the GIL)      -> cpu lane
    POST /api/ai/loadtest {seconds} an NDJSON stream that stays open (an ASK answer)        -> stream lane

Probes run in a separate process (so this driver's client threads do not distort them), one new connection per
request as the UI makes them. Not part of the unit suite (it takes about a minute).
"""

import argparse
import http.client
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DEV_ROOT = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share") / "PersonalBB-Dev"
BASE = DEV_ROOT / "state" / "test-k3-queues"

BOOT = r'''
import time
from personalbb_worker import config
for d in (config.STATE_DIR, config.DATA_DIR, config.PACKS_DIR):
    assert "PersonalBB-Dev" in str(d) and "test-k3-queues" in str(d), f"refusing: {d} is not this test's folder"
assert config.PROFILE == "test" and config.MODE == "fixtures" and 18140 <= config.PORT <= 18159
from personalbb_worker import ai, app


def _sleep(q):
    time.sleep(min(float(q.get("ms") or 1000), 60000) / 1000)
    return {"slept": True}


def _burn(q):
    end, n = time.perf_counter() + min(float(q.get("ms") or 1000), 60000) / 1000, 0
    while time.perf_counter() < end:
        n += 1
    return {"spins": n}


def _stream(body):
    seconds = min(float(body.get("seconds") or 5), 120)

    def events():
        t0 = time.monotonic()
        while time.monotonic() - t0 < seconds:
            yield {"type": "text", "delta": "."}
            time.sleep(0.25)
        yield {"type": "done"}
    return ai.Stream(events())


app.ROUTES_GET[:0] = [(r"^/api/loadtest/sleep$", _sleep), (r"^/api/dcfmc/LOADTEST$", _burn)]
app.ROUTES_POST[:0] = [(r"^/api/ai/loadtest$", _stream)]
app.main()
'''

STUCK = '''# Category: Test
# Description: load test - never finishes
from AlgorithmImports import *
import time as clock

class LoadStuck(QCAlgorithm):
    def initialize(self):
        self.set_start_date(2022, 2, 1)
        clock.sleep(600)
'''


# ---------------------------------------------------------------- http helpers

def call(port: int, method: str, path: str, body=None, timeout: float = 60.0):
    """(status, seconds, parsed body or None). One connection per request, as the UI does."""
    t0 = time.perf_counter()
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        data = None if body is None else json.dumps(body).encode()
        c.request(method, path, body=data, headers={"Content-Type": "application/json"} if data else {})
        r = c.getresponse()
        raw = r.read()
        status = r.status
    except (OSError, http.client.HTTPException) as e:
        return type(e).__name__, time.perf_counter() - t0, None
    finally:
        c.close()
    try:
        return status, time.perf_counter() - t0, json.loads(raw)
    except ValueError:
        return status, time.perf_counter() - t0, None


def pct(xs: list, p: float):
    if not xs:
        return None
    xs = sorted(xs)
    return round(xs[min(len(xs) - 1, int(round(p / 100 * (len(xs) - 1))))] * 1000, 1)


def summary(samples: list) -> dict:
    ok = [s for st, s in samples if st == 200]
    statuses: dict = {}
    for st, _ in samples:
        statuses[str(st)] = statuses.get(str(st), 0) + 1
    return {"n": len(samples), "statuses": statuses, "p50_ms": pct(ok, 50), "p95_ms": pct(ok, 95), "p99_ms": pct(ok, 99),
            "max_ms": pct(ok, 100)}


# ---------------------------------------------------------------- probe process

def probe_main(port: int, seconds: float, paths: list) -> int:
    """Round-robin over the paths, one request at a time, 10 ms apart; prints {path: [[status, seconds], ...]}."""
    out = {p: [] for p in paths}
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        for p in paths:
            status, took, _ = call(port, "GET", p, timeout=30)
            out[p].append([status, took])
            time.sleep(0.01)
    print(json.dumps(out))
    return 0


def run_probe(port: int, seconds: float, paths: list) -> dict:
    r = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--probe", "--port", str(port), "--seconds",
                        str(seconds), "--paths", *paths], capture_output=True, text=True, timeout=seconds + 120)
    if r.returncode != 0:
        raise RuntimeError(f"probe failed: {r.stderr[-500:]}")
    return {p: summary([(st, s) for st, s in rows]) for p, rows in json.loads(r.stdout).items()}


# ---------------------------------------------------------------- load

class Load:
    """n client threads repeating one request until stopped; counts the statuses they got."""

    def __init__(self, port: int, name: str, n: int, method: str, path: str, body=None):
        self.name, self.n, self.stop, self.statuses, self.lock = name, n, threading.Event(), {}, threading.Lock()
        self.spins: list = []  # work done per cpu request: what a smaller thread switch interval costs
        self.threads = [threading.Thread(target=self._loop, args=(port, method, path, body), daemon=True) for _ in range(n)]

    def _loop(self, port, method, path, body):
        while not self.stop.is_set():
            status, _, j = call(port, method, path, body, timeout=120)
            with self.lock:
                self.statuses[str(status)] = self.statuses.get(str(status), 0) + 1
                if status == 200 and isinstance(j, dict) and "spins" in j:
                    self.spins.append(j["spins"])
            if status != 200:  # refused (503): wait as the answer says, capped so the pressure stays on
                self.stop.wait(min(float((j or {}).get("retry_after") or 1), 1.0))

    def start(self):
        for t in self.threads:
            t.start()
        return self

    def end(self):
        self.stop.set()

    def join(self):
        for t in self.threads:
            t.join(130)
        out = {"clients": self.n, "statuses": dict(sorted(self.statuses.items()))}
        if self.spins:
            out["spins_per_request"] = round(sum(self.spins) / len(self.spins))
        return out


def admission_state(port: int) -> dict:
    status, _, j = call(port, "GET", "/api/admission", timeout=10)
    return j if status == 200 else {}


def lanes_line(state: dict) -> dict:
    lanes = ((state.get("http") or {}).get("lanes") or {})
    return {name: f"{v['busy']}/{v['threads']} busy, {v['queued']}/{v['queue_limit']} queued" for name, v in lanes.items()}


def scenario(port: int, title: str, seconds: float, loads: list, probes: list, settle: float = 2.0) -> dict:
    print(f"\n== {title}", flush=True)
    for ld in loads:
        ld.start()
    time.sleep(settle if loads else 0)
    threads = [admission_state(port).get("process_threads")]
    during = lanes_line(admission_state(port))
    result = run_probe(port, seconds, probes)
    state = admission_state(port)
    threads.append(state.get("process_threads"))
    for ld in loads:
        ld.end()
    out = {"title": title, "lanes_during": during, "probes": result, "worker_threads": [t for t in threads if t],
           "load": {ld.name: ld.join() for ld in loads}}
    for p, s in result.items():
        print(f"  {p:28} n={s['n']:4} p50={s['p50_ms']} ms  p95={s['p95_ms']} ms  max={s['max_ms']} ms  {s['statuses']}")
    print(f"  lanes: {during}  threads: {out['worker_threads']}", flush=True)
    print(f"  load: {out['load']}", flush=True)
    return out


def cancel_under_load(port: int, loads: list) -> dict:
    """Start a backtest that never ends, fill the lanes, cancel it, and time until its status says so."""
    print("\n== job cancellation while every lane is full", flush=True)
    st, _, _ = call(port, "POST", "/api/algo/save", {"name": "LoadStuck", "code": STUCK})
    st2, _, job = call(port, "POST", "/api/algo/run", {"id": "u:LoadStuck", "force": True})
    if st != 200 or st2 != 200:
        return {"error": f"could not start the job (save {st}, run {st2})"}
    jid = job["id"]
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline and (call(port, "GET", f"/api/algo/job/{jid}?result=0")[2] or {}).get("status") != "running":
        time.sleep(0.05)
    time.sleep(1.5)  # the child interpreter is up and inside the strategy
    for ld in loads:
        ld.start()
    time.sleep(2.0)
    during = lanes_line(admission_state(port))
    t0 = time.perf_counter()
    c_status, c_took, _ = call(port, "POST", "/api/algo/cancel", {"job": jid})
    confirmed, last = None, None
    while time.perf_counter() - t0 < 10:
        _, _, j = call(port, "GET", f"/api/algo/job/{jid}?result=0")
        last = (j or {}).get("status"), (j or {}).get("error")
        if last[0] in ("done", "error"):
            confirmed = time.perf_counter() - t0
            break
        time.sleep(0.02)
    jobs = (admission_state(port).get("jobs") or {}).get("algo")
    for ld in loads:
        ld.end()
    for ld in loads:
        ld.join()
    out = {"cancel_status": c_status, "cancel_request_ms": round(c_took * 1000, 1),
           "confirmed_ms": None if confirmed is None else round(confirmed * 1000, 1), "final": last, "lanes_during": during,
           "algo_queue_after": jobs}
    print(f"  cancel answered {c_status} in {out['cancel_request_ms']} ms; job status {last} after {out['confirmed_ms']} ms; "
          f"lanes: {during}", flush=True)
    return out


# ---------------------------------------------------------------- worker

def port_open(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def start_worker(port: int, extra_env: dict | None = None) -> subprocess.Popen:
    if BASE.exists():
        shutil.rmtree(BASE)
    env = {k: v for k, v in os.environ.items() if not k.startswith("PERSONALBB_")}
    env.update(PERSONALBB_PROFILE="test", PERSONALBB_MODE="fixtures", PERSONALBB_PORT=str(port),
               PERSONALBB_STATE_DIR=str(BASE / "state"), PERSONALBB_DATA_DIR=str(BASE / "data"),
               PERSONALBB_PACKS_DIR=str(BASE / "packs"), PERSONALBB_VAULT="0", PERSONALBB_USER_ENV="0",
               PYTHONPATH=str(REPO / "sidecar" / "src"), PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8")
    env.update(extra_env or {})
    for k in ("PERSONALBB_STATE_DIR", "PERSONALBB_DATA_DIR", "PERSONALBB_PACKS_DIR", "PERSONALBB_PROFILE", "PERSONALBB_MODE"):
        if k in (extra_env or {}):
            raise SystemExit(f"--env may set limits, not {k}")
    BASE.mkdir(parents=True)
    log = open(BASE / "worker.log", "wb")
    kw = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if os.name == "nt" else {}
    proc = subprocess.Popen([sys.executable, "-c", BOOT], env=env, cwd=str(BASE), stdin=subprocess.DEVNULL, stdout=log,
                            stderr=subprocess.STDOUT, **kw)
    log.close()
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError("the test worker stopped: " + (BASE / "worker.log").read_text("utf-8", "replace")[-800:])
        if call(port, "GET", "/api/health", timeout=2)[0] == 200:
            return proc
        time.sleep(0.2)
    stop_worker(proc)
    raise RuntimeError("the test worker did not answer /api/health within 60 s")


def stop_worker(proc: subprocess.Popen) -> None:
    if proc.poll() is None:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, timeout=15)
        else:
            proc.terminate()
        try:
            proc.wait(10)
        except subprocess.TimeoutExpired:
            proc.kill()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--port", type=int, default=18150)
    ap.add_argument("--seconds", type=float, default=12.0, help="probe time per scenario")
    ap.add_argument("--json", help="write the full result here")
    ap.add_argument("--keep", action="store_true", help="keep the test folder (worker.log) afterwards")
    ap.add_argument("--scenarios", default="ABCX", help="which to run: A idle, B stream+cpu full, C all full, X cancel")
    ap.add_argument("--env", action="append", default=[], metavar="NAME=VALUE",
                    help="a limit for the test worker, e.g. PERSONALBB_CPU_THREADS=2 or "
                         "PERSONALBB_SWITCH_INTERVAL_MS=5 (repeatable)")
    ap.add_argument("--probe", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--paths", nargs="*", default=[], help=argparse.SUPPRESS)
    a = ap.parse_args()
    if not 18140 <= a.port <= 18159:
        raise SystemExit("only the agent/test ports 18140-18159 (never the installed app's 18100)")
    if a.probe:
        return probe_main(a.port, a.seconds, a.paths)
    if "PersonalBB-Dev" not in str(BASE) or BASE.name != "test-k3-queues":
        raise SystemExit(f"refusing: {BASE}")
    if port_open(a.port):
        raise SystemExit(f"something already listens on 127.0.0.1:{a.port}")
    extra = dict(kv.split("=", 1) for kv in a.env)
    proc = start_worker(a.port, extra)
    port = a.port
    results: dict = {"env": extra, "machine": {"cpus": os.cpu_count(), "python": sys.version.split()[0], "platform": sys.platform},
                     "limits": admission_state(port)}
    cached = ["/api/health", "/api/status", "/api/search?q=PETR", "/api/algo/jobs"]
    try:
        lanes = (results["limits"].get("http") or {}).get("lanes") or {}
        print("lanes:", {k: (v["threads"], v["queue_limit"]) for k, v in lanes.items()},
              "threads at rest:", results["limits"].get("process_threads"), flush=True)

        def streams(n):
            return Load(port, "streams (POST /api/ai/loadtest 8 s)", n, "POST", "/api/ai/loadtest", {"seconds": 8})

        def burners(n):
            return Load(port, "cpu (GET /api/dcfmc/LOADTEST 1.5 s spin)", n, "GET", "/api/dcfmc/LOADTEST?ms=1500")

        def sleepers(n, ms=2000):
            return Load(port, f"general (GET /api/loadtest/sleep {ms} ms)", n, "GET", f"/api/loadtest/sleep?ms={ms}")

        results["scenarios"] = []
        if "A" in a.scenarios:
            results["scenarios"].append(scenario(port, "A. idle worker (baseline)", a.seconds / 2, [], cached))
        if "B" in a.scenarios:
            results["scenarios"].append(scenario(
                port, "B. stream and cpu lanes full and overflowing, half of the general lane busy", a.seconds,
                [streams(16), burners(20), sleepers(8)], cached))
        if "C" in a.scenarios:
            results["scenarios"].append(scenario(
                port, "C. every lane full and overflowing (general: 120 clients for 16 threads + 64 queued)", a.seconds,
                [streams(16), burners(20), sleepers(120)], cached))
        if "X" in a.scenarios:
            results["cancel"] = cancel_under_load(port, [streams(16), burners(20), sleepers(120)])
        time.sleep(1.0)
        results["after"] = admission_state(port)
        print("\nafter the load:", lanes_line(results["after"]), "threads:", results["after"].get("process_threads"),
              "jobs:", results["after"].get("jobs"), flush=True)
    finally:
        stop_worker(proc)
        if a.json:
            Path(a.json).write_text(json.dumps(results, indent=1, ensure_ascii=False), encoding="utf-8")
        if not a.keep:
            shutil.rmtree(BASE, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
