"""Run the synthetic AI evaluation without reading the installed application's data."""
import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run_live(tasks):
    """Evaluate the intent field of the five prompt-based planning cases with a test model."""
    from personalbb_worker import ai
    ai.h_consent({"accept": True})  # only the isolated temporary database
    results = []
    for task in tasks:
        if task["check"] != "build_plan":
            continue  # internal state and security invariants need the offline contract tests
        body = ai.base_body(ai.cheapest_model(), "low", 256)
        body["system"] = ("Classify the user's request. Return only JSON with key flow, whose value is exactly one of: "
                          "company_analysis, start_of_day, thesis_review, macro_monitor, custom.")
        body["messages"] = [{"role": "user", "content": task["prompt_or_input"]}]
        try:
            response = ai.call("eval_ai_live", body, timeout=60)
            actual = json.loads(ai.text_of(response).strip())
            passed = isinstance(actual, dict) and actual.get("flow") == task["expected"]["flow"]
            detail = "" if passed else "intent did not match the expected flow"
        except Exception as exc:
            passed, detail = False, "live call failed: " + type(exc).__name__
        results.append({"id": task["id"], "category": task["category"], "passed": passed, "detail": detail})
    return {"mode": "live", "scope": "intent classification only", "total": len(results),
            "passed": sum(r["passed"] for r in results), "results": results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--offline", action="store_true", help="run deterministic offline checks (default)")
    mode.add_argument("--live", action="store_true", help="request a live evaluation")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--category")
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be positive")
    real = (Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "PersonalBB").resolve()
    for key in ("PERSONALBB_STATE_DIR", "PERSONALBB_DATA_DIR", "PERSONALBB_PACKS_DIR", "PERSONALBB_TEST_TMP"):
        if os.environ.get(key):
            path = Path(os.environ[key]).resolve()
            if os.path.normcase(str(path)) == os.path.normcase(str(real)) or os.path.normcase(str(path)).startswith(os.path.normcase(str(real)) + os.sep):
                parser.error(f"{key} points into the installed application's data")
    if args.live:
        if os.environ.get("PERSONALBB_PROFILE") != "test" or os.environ.get("PERSONALBB_TEST_AI") != "1" or not os.environ.get("PERSONALBB_TEST_ANTHROPIC_API_KEY") or os.environ.get("PERSONALBB_TEST_AI_CONSENT") != "1":
            parser.error("--live requires test profile, PERSONALBB_TEST_AI=1, a test API key and PERSONALBB_TEST_AI_CONSENT=1")
    with tempfile.TemporaryDirectory(prefix="pbb_eval_") as temporary:
        # pbb_sandbox imports config before runpy; in that case keep its already-bound safe paths.
        config = sys.modules.get("personalbb_worker.config")
        base = Path(config.STATE_DIR).parent if config else Path(temporary)
        base_res = base.resolve()
        if os.path.normcase(str(base_res)) == os.path.normcase(str(real)) or os.path.normcase(str(base_res)).startswith(os.path.normcase(str(real)) + os.sep):
            parser.error("refusing to use installed application's data folder")
        os.environ.update(PERSONALBB_TEST_TMP=str(base), PERSONALBB_STATE_DIR=str(base / "state"),
                          PERSONALBB_DATA_DIR=str(base / "data"), PERSONALBB_PACKS_DIR=str(base / "packs"),
                          PERSONALBB_PROFILE="test")
        sys.path[0:0] = [str(ROOT / "sidecar" / "src"), str(ROOT / "sidecar" / "tests")]
        try:
            from test_ai_eval_suite import load_tasks, run_evaluation
            if args.category and args.category not in {t["category"] for t in load_tasks()}:
                parser.error("unknown category")
            if args.live:
                selected = [t for t in load_tasks() if (not args.category or t["category"] == args.category)
                            and t["check"] == "build_plan"]
                report = run_live(selected[:args.limit] if args.limit is not None else selected)
            else:
                report = run_evaluation(args.category, args.limit)
            if args.json:
                print(json.dumps(report, ensure_ascii=False, sort_keys=True))
            else:
                for result in report["results"]:
                    print(f"{'PASS' if result['passed'] else 'FAIL'} {result['id']} {result['category']} {result['detail']}")
                print(f"{report['passed']}/{report['total']} passed")
            return 0 if report["total"] and report["passed"] == report["total"] else 1
        finally:
            store = sys.modules.get("personalbb_worker.store")
            if store is not None:
                store.close()


if __name__ == "__main__":
    raise SystemExit(main())
