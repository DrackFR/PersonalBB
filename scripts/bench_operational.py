"""Offline microbenchmarks against temporary PersonalBB state."""
import argparse
import json
import math
import os
import statistics
import sys
import tempfile
import time
import tracemalloc
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--quick", action="store_true")
    parser.add_argument("--iterations", type=int)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    count = args.iterations if args.iterations is not None else (5 if args.quick else 50)
    if count < 1:
        parser.error("--iterations must be positive")
    real = (Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "PersonalBB").resolve()
    for key in ("PERSONALBB_STATE_DIR", "PERSONALBB_DATA_DIR", "PERSONALBB_PACKS_DIR", "PERSONALBB_TEST_TMP"):
        if os.environ.get(key):
            path = Path(os.environ[key]).resolve()
            if os.path.normcase(str(path)) == os.path.normcase(str(real)) or os.path.normcase(str(path)).startswith(os.path.normcase(str(real)) + os.sep):
                parser.error(f"{key} points into the installed application's data")
    with tempfile.TemporaryDirectory(prefix="pbb_bench_") as temporary:
        config = sys.modules.get("personalbb_worker.config")
        base = Path(config.STATE_DIR).parent if config else Path(temporary)
        base_res = base.resolve()
        if os.path.normcase(str(base_res)) == os.path.normcase(str(real)) or os.path.normcase(str(base_res)).startswith(os.path.normcase(str(real)) + os.sep):
            parser.error("refusing to use installed application's data folder")
        os.environ.update(PERSONALBB_TEST_TMP=str(base), PERSONALBB_STATE_DIR=str(base / "state"),
                          PERSONALBB_DATA_DIR=str(base / "data"), PERSONALBB_PACKS_DIR=str(base / "packs"), PERSONALBB_PROFILE="test")
        sys.path[0:0] = [str(ROOT / "sidecar" / "src"), str(ROOT / "sidecar" / "tests")]
        import _isolation
        from personalbb_worker import aiwatch, aiplan, aitrace, capabilities, home, store, wsops
        workspace = {"version": 1, "panels": []}
        patch = {"base_version": 1, "ops": [{"op": "set_layout", "layout": "2x2"}]}
        tasks = {
            "capabilities.retrieve": lambda: capabilities.retrieve("company valuation", allow_portfolio=False),
            "aiplan.build_plan": lambda: aiplan.build_plan("Analise PETR4", allow_portfolio=False),
            "wsops.preview": lambda: wsops.preview({"workspace": workspace, "patch": patch}),
            "wsops.apply_patch": lambda: wsops.apply_patch(workspace, patch),
            "home.h_home": lambda: home.h_home({"sections": "attention"}),
            "aiwatch.diff_since_last": lambda: aiwatch.diff_since_last({"tickers": []}, None),
            "aitrace.record_event": lambda: aitrace.record_event(aitrace.new_run_id(), "task_finish"),
        }
        report = {"iterations": count, "benchmarks": {}}
        tracemalloc.start()
        try:
            # Avoid external earnings calls; all other data comes from the isolated local database.
            with mock.patch("personalbb_worker.events.h_ern", return_value={"rows": [], "errors": {}}):
                for name, fn in tasks.items():
                    fn()
                    samples = []
                    for _ in range(count):
                        start = time.perf_counter()
                        fn()
                        samples.append((time.perf_counter() - start) * 1000)
                    ordered = sorted(samples)
                    report["benchmarks"][name] = {"ops_per_sec": round(1000 * count / sum(samples), 2),
                        "median_ms": round(statistics.median(samples), 4),
                        "p95_ms": round(ordered[math.ceil(.95 * count) - 1], 4)}
            current, peak = tracemalloc.get_traced_memory()
            report["memory_bytes"] = {"current": current, "peak": peak}
            report["db_rows"] = {"ai_task_event": store.db().execute("SELECT count(*) FROM ai_task_event").fetchone()[0]}
            if args.json:
                print(json.dumps(report, sort_keys=True))
            else:
                print(json.dumps(report, indent=2, sort_keys=True))
        finally:
            tracemalloc.stop()
            store.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
