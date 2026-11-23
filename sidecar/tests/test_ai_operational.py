"""Offline concurrency and resilience checks against throwaway state."""
import _isolation  # must be first

import copy
import json
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from unittest import mock

from personalbb_worker import aimemory, aitrace, aiwatch, store, wsops


class OperationalTest(unittest.TestCase):
    def test_trace_concurrent_writes_and_privacy(self):
        aitrace.clear()
        def write(_):
            try:
                return aitrace.record_event(aitrace.new_run_id(), "task_finish", flow="PETR4",
                    tools=["/api/news/PETR4?token=sk-secret"], meta={"prompt": "secret PETR4", "step": "sk-secret"})
            finally:
                store.close()
        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(write, range(60)))
        bundle = aitrace.export_bundle()
        self.assertEqual(len(results), 60)
        self.assertEqual(len(bundle["events"]), 60)
        self.assertEqual(bundle["summary"]["completed"], 60)
        payload = json.dumps(bundle).lower()
        for secret in ("petr4", "sk-secret", '"prompt"'):
            self.assertNotIn(secret, payload)

    def test_workspace_version_race_and_atomicity(self):
        # apply_patch is pure; the caller must serialize its compare-and-store.
        state = {"workspace": {"version": 1, "panels": []}}
        lock = threading.Lock()
        patch = {"base_version": 1, "ops": [{"op": "set_layout", "layout": "2x2"}]}
        def commit(_):
            with lock:
                out = wsops.apply_patch(state["workspace"], patch)
                if out["ok"]:
                    state["workspace"] = out["workspace"]
                return out
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(commit, range(20)))
        self.assertEqual(sum(x["ok"] for x in results), 1)
        self.assertEqual(sum(x["conflict"] for x in results), 19)
        before = copy.deepcopy(state["workspace"])
        with self.assertRaises(ValueError):
            wsops.apply_patch(before, {"base_version": 2, "ops": [
                {"op": "set_layout", "layout": "1"}, {"op": "remove_panel", "uid": "missing"}]})
        self.assertEqual(state["workspace"], before)
        self.assertEqual(before["version"], 2)

    def test_memory_concurrent_migration_and_scope(self):
        aimemory._db()
        aimemory.save({"note": "private portfolio sentinel", "scope": "portfolio"})
        # Force the idempotent schema path to be entered concurrently on existing state.
        aimemory._ready = False
        def read(_):
            try:
                aimemory._db()
                return aimemory.context({}, allow_portfolio=False)
            finally:
                store.close()
        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(read, range(60)))
        self.assertNotIn("private portfolio sentinel", json.dumps(results))
        self.assertIn("private portfolio sentinel", json.dumps(aimemory.context({}, allow_portfolio=True)))

    def test_tick_disabled_in_test_profile(self):
        with ThreadPoolExecutor(max_workers=6) as pool:
            self.assertEqual(list(pool.map(lambda _: aiwatch.tick(), range(30))), [[]] * 30)

    def test_concurrent_catchup_claims_and_inbox_deduplication(self):
        now = datetime(2026, 11, 16, 9, 0, tzinfo=timezone.utc)
        slot = now.replace(hour=8, minute=30)
        schedule = aiwatch.save({"kind": "report", "security": "WEGE3",
                                 "cadence": {"type": "daily", "time": "08:30"}})
        sid = schedule["id"]
        aiwatch._update(sid, next_run=slot.isoformat())
        calls = []
        def execute(sid, trigger):
            calls.append(sid)
            return aiwatch.add_item("workspace_check", "synthetic", "synthetic", dedupe_key="test:" + sid)
        def tick(_):
            try:
                return aiwatch.tick(now)
            finally:
                store.close()
        try:
            with mock.patch.object(aiwatch, "auto_off", return_value=False), mock.patch.object(aiwatch, "execute", side_effect=execute):
                with ThreadPoolExecutor(max_workers=8) as pool:
                    list(pool.map(tick, range(30)))
                # Simulate restoring the same missed slot after a crash.
                aiwatch._update(sid, next_run=slot.isoformat())
                aiwatch.tick(now + timedelta(minutes=5))
            row = aiwatch._db().execute("SELECT last_run_slot FROM ai_schedule WHERE id=?", (sid,)).fetchone()
            n = aiwatch._db().execute("SELECT count(*) FROM ai_inbox WHERE dedupe_key=?", ("test:" + sid,)).fetchone()[0]
            self.assertEqual(calls, [sid])
            self.assertEqual(row[0], slot.isoformat(timespec="seconds"))
            self.assertEqual(n, 1)
        finally:
            aiwatch._db().execute("DELETE FROM ai_inbox WHERE dedupe_key=?", ("test:" + sid,))
            aiwatch._db().execute("DELETE FROM ai_schedule WHERE id=?", (sid,))
            aiwatch._db().commit()

    def test_existing_resilience_contracts(self):
        # Run the targeted, synthetic contract cases with their fixtures and cleanups.
        checks = ["test_aiplan.ExecutorTest.test_transient_retry_and_permanent_failure",
                  "test_aiplan.ExecutorTest.test_cancellation_mid_run_keeps_completed_and_retry_resumes",
                  "test_aiplan.ExecutorTest.test_max_calls_and_budget",
                  "test_wsops.UndoTest.test_inverse_is_signed_and_tamper_proof",
                  "test_aiwatch.CatchUpDedupe.test_a_slot_runs_once_however_often_it_is_recomputed",
                  "test_aiwatch.InboxDedupe.test_one_item_per_dedupe_key"]
        for name in checks:
            with self.subTest(name=name):
                result = unittest.TestResult()
                unittest.defaultTestLoader.loadTestsFromName(name).run(result)
                self.assertEqual(result.testsRun, 1)
                self.assertFalse(result.errors or result.failures or result.skipped, str(result.errors + result.failures))


if __name__ == "__main__":
    unittest.main()
