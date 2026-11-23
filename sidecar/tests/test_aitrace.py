import _isolation  # noqa: F401 -- before any worker imports

import sqlite3
import unittest
from unittest.mock import patch

from personalbb_worker import aitrace


class TelemetryTests(unittest.TestCase):
    def setUp(self):
        aitrace.clear()
        self.run = aitrace.new_run_id()

    def test_creation_and_privacy(self):
        r = aitrace.record_event(self.run, "tools_selected", flow="workspace", tools=[
            "https://example.org/api/prices/PETR4?token=sk-secret", "PETR4", "ask", "sk-secret"],
            meta={"prompt": "secret", "tickers": ["PETR4"], "api_key": "sk-123", "panel_count": 4,
                  "goal": "PETR4", "mode": "normal"}, error_code="PETR4")
        self.assertTrue(r["ok"])
        event = aitrace.events()[0]
        self.assertEqual(event["tools"], ["/api/prices", "ask"])
        self.assertEqual(event["meta"], {"panel_count": 4, "mode": "normal"})
        self.assertIsNone(event["error_code"])
        self.assertNotIn("PETR4", str(event))

    def test_database_reset(self):
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        with patch.object(aitrace.store, "db", return_value=conn):
            aitrace.record_event(self.run, "task_start")
            conn.execute("DROP TABLE ai_task_event")
            aitrace.record_event(self.run, "task_finish")
            self.assertEqual(len(aitrace.events()), 1)
        conn.close()

    def test_summary_export_clear(self):
        for i, ts in enumerate(("2026-11-23T12:00:00+00:00", "2026-11-23T12:00:01+00:00")):
            with patch.object(aitrace, "now_iso", return_value=ts):
                aitrace.record_event(self.run, ("task_start", "first_useful")[i], data_ms=(10, 30)[i],
                                     cost_estimated=0.1, flow="workspace")
        aitrace.record_event(self.run, "task_finish")
        s = aitrace.summary()
        self.assertEqual(s["data_ms"], {"p50": 20, "p95": 29})
        self.assertEqual(s["first_useful_ms"]["p50"], 1000)
        self.assertEqual(s["total_runs"], 1)
        self.assertEqual(s["completed"], 1)
        self.assertAlmostEqual(s["cost_estimated_total"], .2)
        self.assertFalse(aitrace.export_bundle()["external_share_confirmed"])
        self.assertTrue(aitrace.h_export({"confirm": "1"})["external_share_confirmed"])
        self.assertEqual(len(aitrace.export_bundle()["events"]), 3)
        self.assertEqual(aitrace.clear(), {"ok": True, "deleted": 3})

    def test_handlers_and_numeric_validation(self):
        with self.assertRaises(ValueError):
            aitrace.h_event({"phase": "secret question"})
        with self.assertRaises(ValueError):
            aitrace.h_event({"run_id": "PETR4", "phase": "task_start"})
        r = aitrace.h_event({"phase": "error", "data_ms": -5, "model_ms": 999999999,
                             "meta": {"partial": True}})
        event = aitrace.h_events({"run_id": r["run_id"]})["events"][0]
        self.assertIsNone(event["data_ms"])
        self.assertEqual(event["model_ms"], 86400000)


if __name__ == "__main__":
    unittest.main()
