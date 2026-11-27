"""PL-3 push channel: end-to-end check and measurements against a real fixtures worker (docs/push.md).

    python scripts/loadtest_push.py [--port 18147] [--seconds 10] [--conns 1,10,30] [--topics 200] [--rate 2] [--keep]
    python scripts/loadtest_push.py --serve [--port 18147]      # only start the test worker (for a browser check)

Starts its OWN fixtures worker (never the user's): port 18147 by default (only 18140-18159 are accepted), profile
"test", state under %LOCALAPPDATA%/PersonalBB-Dev/state/test-pipe-push and data under .../data/test-pipe-push — the
worker process checks those paths before it imports anything else, and both folders are deleted afterwards (unless
--keep). Fixtures mode is offline. Two things exist only in this test worker (added by the bootstrap below, not by the
product): the topic family "bench" (bench:0 … bench:N-1, every topic republished `rate` times a second with a moving
value and the publish time, while followed) and GET /api/loadtest/proc (the worker's CPU time, threads, memory).

Phases: (1) functional — hello, snapshots (sys:clock, fixture quotes), deltas, subscription edits without reconnecting,
resync, client gone → everything released, producers stopped; (2) latency publish → client on an idle connection;
(3) load — 0 / 1 / 10 / 30 connections each following every bench topic (clients in separate processes, so this
driver's parsing does not stall them): worker CPU, threads, memory, messages, latency; (4) the worker is killed and
restarted under a connected client, which reconnects and gets fresh snapshots.
"""

import argparse
import http.client
import json
import os
import shutil
import socket
import statistics
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DEV_ROOT = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share") / "PersonalBB-Dev"
STATE = DEV_ROOT / "state" / "test-pipe-push"
DATA = DEV_ROOT / "data" / "test-pipe-push"

BOOT = r'''
import ctypes, os, random, threading, time
from personalbb_worker import config
for d in (config.STATE_DIR, config.DATA_DIR, config.PACKS_DIR):
    assert "PersonalBB-Dev" in str(d) and "test-pipe-push" in str(d), f"refusing: {d} is not this test's folder"
assert config.PROFILE == "test" and config.MODE == "fixtures" and 18140 <= config.PORT <= 18159
from personalbb_worker import app, pushproducers
from personalbb_worker.pushhub import HUB

RATE = float(os.environ.get("PUSH_BENCH_RATE") or 2)
_px = {}


def _bench_round(topics):
    now = time.time()
    for t in topics:
        p = _px.get(t, 100.0) * (1 + random.uniform(-0.001, 0.001))
        _px[t] = p
        HUB.publish(t, {"last": round(p, 4), "ts": now, "pct": round(p / 100 - 1, 6)})
    return len(topics)


pushproducers.OnDemand(HUB, "bench", _bench_round, 1.0 / RATE)


class _PMC(ctypes.Structure):
    _fields_ = [("cb", ctypes.c_ulong), ("PageFaultCount", ctypes.c_ulong), ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t), ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t), ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t), ("PrivateUsage", ctypes.c_size_t)]


def _proc(q):
    rss = None
    if os.name == "nt":
        from ctypes import wintypes
        pmc = _PMC()
        pmc.cb = ctypes.sizeof(pmc)
        k32 = ctypes.windll.kernel32
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        k32.K32GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
        if k32.K32GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb):
            rss = pmc.PrivateUsage  # committed private bytes: steadier than the working set, which Windows trims
    return {"cpu": time.process_time(), "wall": time.time(), "threads": threading.active_count(),
            "thread_names": sorted(t.name for t in threading.enumerate()), "rss": rss}


app.ROUTES_GET[:0] = [(r"^/api/loadtest/proc$", _proc)]
app.main()
'''


# ---------------------------------------------------------------- worker

def call(port, method, path, body=None, timeout=10.0):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        c.request(method, path, body=json.dumps(body) if body is not None else None,
                  headers={"Host": f"127.0.0.1:{port}", "Content-Type": "application/json"})
        r = c.getresponse()
        return r.status, json.loads(r.read() or b"null")
    except OSError:
        return 0, None
    finally:
        c.close()


def start_worker(port, rate, fresh=True):
    if fresh:
        for d in (STATE, DATA):
            shutil.rmtree(d, ignore_errors=True)
    STATE.mkdir(parents=True, exist_ok=True)
    DATA.mkdir(parents=True, exist_ok=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith("PERSONALBB_")}
    env.update(PERSONALBB_PROFILE="test", PERSONALBB_MODE="fixtures", PERSONALBB_PORT=str(port),
               PERSONALBB_STATE_DIR=str(STATE), PERSONALBB_DATA_DIR=str(DATA), PERSONALBB_PACKS_DIR=str(STATE / "packs"),
               PERSONALBB_VAULT="0", PERSONALBB_USER_ENV="0", PUSH_BENCH_RATE=str(rate),
               PYTHONPATH=str(REPO / "sidecar" / "src"), PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8")
    log = open(STATE / "worker.log", "ab")
    kw = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if os.name == "nt" else {}
    proc = subprocess.Popen([sys.executable, "-c", BOOT], env=env, cwd=str(STATE), stdin=subprocess.DEVNULL,
                            stdout=log, stderr=subprocess.STDOUT, **kw)
    log.close()
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError("worker stopped: " + (STATE / "worker.log").read_text("utf-8", "replace")[-800:])
        if call(port, "GET", "/api/health", timeout=2)[0] == 200:
            return proc
        time.sleep(0.2)
    raise RuntimeError("worker did not answer /api/health within 60 s")


def stop_worker(proc):
    if proc.poll() is None:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, timeout=15)
        else:
            proc.kill()
        proc.wait(10)


# ---------------------------------------------------------------- client

class Client:
    def __init__(self, port, topics, flush=250):
        self.port = port
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=10)
        q = ",".join(topics)
        self.sock.sendall(f"GET /api/push/stream?topics={q}&flush={flush} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n\r\n".encode())
        self.buf = b""
        while b"\r\n\r\n" not in self.buf:
            self._recv(10)
        head, self.buf = self.buf.split(b"\r\n\r\n", 1)
        self.status = int(head.split()[1])
        self.hello = self.next() if self.status == 200 else None
        self.state, self.seq, self.gaps = {}, {}, 0

    def _recv(self, timeout):
        self.sock.settimeout(timeout)
        d = self.sock.recv(1 << 20)
        if not d:
            raise EOFError
        self.buf += d

    def lines(self, timeout):
        """Yield (receive time, message) until timeout."""
        end = time.monotonic() + timeout
        while True:
            while b"\n" in self.buf:
                line, self.buf = self.buf.split(b"\n", 1)
                yield time.time(), json.loads(line)
            left = end - time.monotonic()
            if left <= 0:
                return
            try:
                self._recv(left)
            except socket.timeout:
                return

    def next(self, timeout=10, skip=("hb",)):
        for _, m in self.lines(timeout):
            if m["t"] not in skip:
                return m
        raise TimeoutError("no message")

    def apply(self, m):
        t = m.get("topic")
        if m["t"] == "snap":
            self.state[t], self.seq[t] = dict(m["data"]), m["seq"]
        elif m["t"] == "delta":
            if self.seq.get(t) != m["prev"]:
                self.gaps += 1
                return
            self.state[t].update(m["data"])
            self.seq[t] = m["seq"]

    def subs(self, **kw):
        return call(self.port, "POST", "/api/push/subs", {"conn": self.hello["conn"], "key": self.hello["key"], **kw})

    def close(self):
        self.sock.close()


def pct(xs, p):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(p / 100 * (len(xs) - 1))))] if xs else None


def client_main(port, n, topics, seconds, flush):
    """One client process: n connections following `topics`; prints its stats as JSON."""
    import threading
    out = {"msgs": 0, "bytes": 0, "lat": [], "gaps": 0, "snaps": 0, "errors": 0}
    lock = threading.Lock()

    def one():
        try:
            c = Client(port, topics, flush)
        except Exception:  # noqa: BLE001
            with lock:
                out["errors"] += 1
            return
        msgs, lat, snaps = 0, [], 0
        warm = time.monotonic() + 2
        for at, m in c.lines(seconds + 2):
            c.apply(m)
            if m["t"] == "snap":
                snaps += 1
            if m["t"] == "delta" and time.monotonic() > warm:
                msgs += 1
                if "ts" in m["data"]:
                    lat.append((at - m["data"]["ts"]) * 1000)
        with lock:
            out["msgs"] += msgs
            out["lat"] += lat[::5]
            out["gaps"] += c.gaps
            out["snaps"] += snaps
        c.close()
    ts = [threading.Thread(target=one) for _ in range(n)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    print(json.dumps(out))


# ---------------------------------------------------------------- phases

def functional(port):
    r = {}
    c = Client(port, ["sys:clock", "quote:PETR4", "quote:BOVA11"], 250)
    r["hello"] = {k: c.hello[k] for k in ("t", "v", "flush_ms", "hb_ms", "topics", "refused")}
    snaps, deltas = {}, 0
    for _, m in c.lines(6):
        c.apply(m)
        if m["t"] == "snap":
            snaps[m["topic"]] = sorted(m["data"])[:8]
        elif m["t"] == "delta":
            deltas += 1
    r["snapshots"] = snaps
    r["clock_deltas_in_6s"] = deltas
    r["quote_PETR4_last"] = c.state.get("quote:PETR4", {}).get("last")
    st, out = c.subs(add=["quote:VALE3"], remove=["sys:clock"])
    r["edit"] = {"status": st, "added": out["added"], "removed": out["removed"], "topics": out["topics"]}
    got = [m for _, m in c.lines(3)]
    r["after_edit"] = sorted({(m["t"], m.get("topic")) for m in got if m["t"] != "hb"})
    st, out = c.subs(resync=["quote:PETR4"])
    m = c.next(5)
    r["resync"] = {"status": st, "message": [m["t"], m["topic"], m["seq"]]}
    r["status_connected"] = call(port, "GET", "/api/push/status")[1]["broadcaster"]["connections"]
    c.close()
    time.sleep(1.0)
    s = call(port, "GET", "/api/push/status")[1]
    r["after_close"] = {"connections": s["broadcaster"]["connections"], "subscribers": s["hub"]["subscribers"],
                        "closed_by_client": s["broadcaster"]["closed_by_client"]}
    time.sleep(1.5)
    s = call(port, "GET", "/api/push/status")[1]
    r["producers_after_close"] = {k: v["running"] for k, v in s["producers"].items()}
    return r


def idle_latency(port, seconds):
    c = Client(port, ["sys:clock"], 250)
    lat = []
    for at, m in c.lines(seconds):
        if m["t"] == "delta":
            lat.append(at * 1000 - m["data"]["ts"])
    c.close()
    return {"n": len(lat), "p50_ms": round(pct(lat, 50), 2), "p95_ms": round(pct(lat, 95), 2), "max_ms": round(max(lat), 2)}


def load(port, conns, topics, seconds, flush):
    names = [f"bench:{i}" for i in range(topics)]
    a = call(port, "GET", "/api/loadtest/proc")[1]
    procs = []
    per = 5
    left = conns
    while left > 0:
        k = min(per, left)
        left -= k
        procs.append(subprocess.Popen([sys.executable, __file__, "--client", str(port), str(k), ",".join(names),
                                       str(seconds), str(flush)], stdout=subprocess.PIPE, text=True))
    time.sleep(3)  # connected and warm (the clients skip their first 2 s)
    s0 = call(port, "GET", "/api/loadtest/proc")[1]
    time.sleep(seconds - 1)
    s1 = call(port, "GET", "/api/loadtest/proc")[1]
    st = call(port, "GET", "/api/push/status")[1]
    res = {"msgs": 0, "lat": [], "gaps": 0, "snaps": 0, "errors": 0}
    for p in procs:
        o = json.loads(p.communicate(timeout=seconds + 60)[0].strip().splitlines()[-1])
        for k in ("msgs", "gaps", "snaps", "errors"):
            res[k] += o[k]
        res["lat"] += o["lat"]
    cpu = (s1["cpu"] - s0["cpu"]) / (s1["wall"] - s0["wall"]) * 100
    lat = res["lat"]
    return {"connections": conns, "worker_cpu_pct": round(cpu, 1), "threads": s1["threads"],
            "push_threads": [n for n in s1["thread_names"] if n.startswith("push")],
            "private_mb_before": round(a["rss"] / 2 ** 20, 1) if a["rss"] else None,
            "private_mb": round(s1["rss"] / 2 ** 20, 1) if s1["rss"] else None,
            "deltas_per_s_per_conn": round(res["msgs"] / max(1, conns) / (seconds), 1),
            "lat_p50_ms": round(pct(lat, 50), 1) if lat else None, "lat_p95_ms": round(pct(lat, 95), 1) if lat else None,
            "lat_max_ms": round(max(lat), 1) if lat else None, "gaps": res["gaps"], "errors": res["errors"],
            "snapshots": res["snaps"], "hub_published": st["hub"]["published"], "conflated_now": st["hub"]["conflated"],
            "queued_bytes_max": max([c["queued_bytes"] for c in st["broadcaster"]["list"]] or [0])}


def restart(port, rate):
    """Kill the worker under a connected client; start it again; the client reconnects and is resnapshotted."""
    global WORKER
    c = Client(port, ["sys:clock", "quote:PETR4"], 250)
    c.next(5)
    t0 = time.monotonic()
    stop_worker(WORKER)
    try:
        for _ in c.lines(5):
            pass
        ended = "timeout"
    except (EOFError, ConnectionError):
        ended = f"EOF after {round((time.monotonic() - t0) * 1000)} ms"
    c.close()
    WORKER = start_worker(port, rate, fresh=False)
    t1 = time.monotonic()
    for _ in range(50):
        try:
            c2 = Client(port, ["sys:clock", "quote:PETR4"], 250)
            break
        except OSError:
            time.sleep(0.2)
    m1, m2 = c2.next(5), c2.next(5)
    c2.close()
    return {"old_stream": ended, "reconnected_ms_after_restart": round((time.monotonic() - t1) * 1000),
            "first_messages": sorted([(m1["t"], m1["topic"]), (m2["t"], m2["topic"])])}


WORKER = None


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "--client":
        port, n, topics, seconds, flush = sys.argv[2:7]
        return client_main(int(port), int(n), topics.split(","), float(seconds), int(flush))
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=18147)
    ap.add_argument("--seconds", type=float, default=10)
    ap.add_argument("--conns", default="0,1,10,30")
    ap.add_argument("--topics", type=int, default=200)
    ap.add_argument("--rate", type=float, default=2.0)
    ap.add_argument("--flush", type=int, default=250)
    ap.add_argument("--keep", action="store_true")
    ap.add_argument("--serve", action="store_true")
    ap.add_argument("--json")
    a = ap.parse_args()
    if not 18140 <= a.port <= 18159:
        raise SystemExit("--port must be 18140-18159 (agent/test instances)")
    global WORKER
    WORKER = start_worker(a.port, a.rate)
    out = {}
    try:
        if a.serve:
            print(f"test worker on 127.0.0.1:{a.port} (Ctrl+C stops it)", flush=True)
            while WORKER.poll() is None:
                time.sleep(1)
            return
        out["functional"] = functional(a.port)
        print(json.dumps(out["functional"], indent=1), flush=True)
        out["idle_latency"] = idle_latency(a.port, 8)
        print("idle latency", out["idle_latency"], flush=True)
        out["load"] = []
        for n in [int(x) for x in a.conns.split(",")]:
            if n == 0:
                time.sleep(2)
                s0 = call(a.port, "GET", "/api/loadtest/proc")[1]
                time.sleep(a.seconds)
                s1 = call(a.port, "GET", "/api/loadtest/proc")[1]
                row = {"connections": 0, "worker_cpu_pct": round((s1["cpu"] - s0["cpu"]) / (s1["wall"] - s0["wall"]) * 100, 1),
                       "threads": s1["threads"], "push_threads": [x for x in s1["thread_names"] if x.startswith("push")],
                       "private_mb": round(s1["rss"] / 2 ** 20, 1) if s1["rss"] else None}
            else:
                row = load(a.port, n, a.topics, a.seconds, a.flush)
                time.sleep(2)
            out["load"].append(row)
            print(json.dumps(row), flush=True)
        out["restart"] = restart(a.port, a.rate)
        print("restart", out["restart"], flush=True)
        if a.json:
            Path(a.json).write_text(json.dumps(out, indent=1), "utf-8")
    finally:
        stop_worker(WORKER)
        if not a.keep:
            for d in (STATE, DATA):
                shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    main()
