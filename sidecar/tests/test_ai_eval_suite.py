"""Offline evaluation corpus, backed by the existing synthetic contract tests."""
import _isolation  # must precede every worker import

import io
import json
import unittest
from pathlib import Path
from unittest import mock

CORPUS = Path(__file__).with_name("eval_ai_tasks.json")


def load_tasks():
    return json.loads(CORPUS.read_text(encoding="utf-8"))["tasks"]


def run_evaluation(category=None, limit=None):
    """Run selected deterministic checks; report failures, errors and skips as failures."""
    tasks = [t for t in load_tasks() if not category or t["category"] == category]
    if limit is not None:
        tasks = tasks[:limit]
    results = []
    for task in tasks:
        output = io.StringIO()
        if task["check"] == "build_plan":
            from personalbb_worker import ai, aiplan
            with mock.patch.object(ai, "settings", return_value={"allow_portfolio": False}):
                plan = aiplan.build_plan(task["prompt_or_input"], allow_portfolio=task["allow_portfolio"], lang=task["lang"])
            actual = {"flow": plan["flow"], "assets": plan["assets"],
                      "clarifications": [c["field"] for c in plan["clarifications_needed"]]}
            passed = actual == task["expected"]
            if not passed:
                output.write(f"expected {task['expected']!r}; got {actual!r}")
        elif task["check"] in ("retrieve", "find_capabilities"):
            from personalbb_worker import ai, capabilities
            with mock.patch.object(ai, "settings", return_value={"allow_portfolio": False}):
                if task["check"] == "retrieve":
                    found = capabilities.retrieve(task["prompt_or_input"], allow_portfolio=task["allow_portfolio"])
                else:
                    found = ai.find_capabilities({"query": task["prompt_or_input"]}, task["allow_portfolio"])
            ids = [item["id"] for item in found["selected"]]
            passed = task["expected"]["contains"] in ids and found["allow_portfolio"] is False
            if not passed:
                output.write(f"expected {task['expected']!r}; got {ids!r}")
        else:
            checks = task["check"] if isinstance(task["check"], list) else [task["check"]]
            suite = unittest.defaultTestLoader.loadTestsFromNames(checks)
            result = unittest.TextTestRunner(stream=output, verbosity=0).run(suite)
            passed = result.testsRun == len(checks) and result.wasSuccessful() and not result.skipped
        results.append({"id": task["id"], "category": task["category"], "passed": passed,
                        "detail": "" if passed else output.getvalue().strip()})
    return {"total": len(results), "passed": sum(r["passed"] for r in results), "results": results}


class CorpusTest(unittest.TestCase):
    def test_corpus(self):
        tasks = load_tasks()
        self.assertEqual(len(tasks), 40)
        self.assertEqual(len({t["id"] for t in tasks}), 40)
        self.assertGreaterEqual(len({t["category"] for t in tasks}), 10)
        for task in tasks:
            self.assertEqual(set(task), {"id", "category", "lang", "prompt_or_input", "allow_portfolio", "check", "expected"})
            self.assertTrue(task["expected"])
        result = run_evaluation()
        self.assertEqual(result["passed"], 40, json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    unittest.main()
