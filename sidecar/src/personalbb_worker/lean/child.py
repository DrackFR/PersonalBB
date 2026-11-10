"""Subprocess entry for one backtest (the worker's ALGO jobs run here, so strategy code can neither crash the worker
nor hold its GIL; a job past its time limit is killed).

Protocol: the parent writes one JSON request on stdin {source, filename, folders, params, deadline, out}; the child
prints progress lines {"progress": 0.0–1.0} and, every second, a heartbeat {"io": seconds spent loading data,
"busy": loading now?, "what": what is loading, "calls": n} on stdout, and writes the result JSON to `out`. The parent's
kill timer adds the data-loading time to the backtest limit (iotime.py). Prices come through
the worker's own price path in this process (feed.DirectProvider, same STATE_DIR / DATA_DIR as the worker; sqlite
in WAL mode tolerates the second process).
"""

import json
import sys


def main() -> int:
    req = json.loads(sys.stdin.read())
    import threading
    from . import feed, runner
    from .iotime import TimedProvider
    real = sys.stdout
    lock = threading.Lock()

    def emit(msg):
        with lock:
            real.write(json.dumps(msg) + "\n")
            real.flush()

    def progress(x):
        emit({"progress": round(float(x), 4)})

    prov = TimedProvider(feed.DirectProvider())
    stop = threading.Event()

    def heartbeat():
        while not stop.wait(1.0):
            try:
                emit(prov.snapshot())
            except (OSError, ValueError):  # parent gone / pipe closed
                return

    hb = threading.Thread(target=heartbeat, daemon=True, name="algo-heartbeat")
    hb.start()
    try:
        res = runner.run(req["source"], req.get("params") or {}, prov, req.get("filename") or "<strategy>",
                         req.get("folders") or [], progress=progress, deadline_s=float(req.get("deadline") or 600))
    finally:
        stop.set()
        hb.join(5)  # no heartbeat after {"done": true}
    tmp = req["out"] + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(res, fh, ensure_ascii=False, default=str, allow_nan=False) if _finite(res) else json.dump(_clean(res), fh, ensure_ascii=False, default=str)
    import os
    os.replace(tmp, req["out"])
    emit({"done": True})
    return 0


def _finite(x) -> bool:
    try:
        json.dumps(x, allow_nan=False, default=str)
        return True
    except ValueError:
        return False


def _clean(x):
    """NaN / ±inf -> None (JSON has no NaN)."""
    import math
    if isinstance(x, float):
        return x if math.isfinite(x) else None
    if isinstance(x, dict):
        return {k: _clean(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_clean(v) for v in x]
    return x


if __name__ == "__main__":
    sys.exit(main())
