"""PBB-21..22: scripts/pilot_report.py aggregates exported aitrace JSON locally, behind a strict privacy gate.

Runs under the system Python and the bundled one: the CLI probes go through _subproc.run_python (which forwards the
environment the embedded interpreter needs). Nothing here opens the real folders or the network.
"""
import _isolation  # noqa: F401 -- before any worker imports
import _subproc

import contextlib
import importlib.util
import io
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from personalbb_worker import aitrace

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "pilot_report.py"
_spec = importlib.util.spec_from_file_location("pilot_report", SCRIPT)
pilot = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pilot)

CLI = "import runpy, sys\nscript = sys.argv[1]\nsys.argv = [script] + sys.argv[2:]\nrunpy.run_path(script, run_name='__main__')\n"

_clock = [0]


def ts() -> str:
    _clock[0] += 1
    return f"2026-11-23T12:{(_clock[0] // 60) % 60:02d}:{_clock[0] % 60:02d}+00:00"


def ev(run, phase, *, at=None, **kw) -> dict:
    base = {"run_id": run, "ts": at or ts(), "day": "2026-11-23", "phase": phase, "flow": None, "status": None,
            "tools": [], "data_ms": None, "model_ms": None, "render_ms": None, "cost_provider": None,
            "cost_estimated": None, "error_code": None, "meta": {}}
    base.update(kw)
    return base


def bundle(events, **extra) -> dict:
    return {"schema": "personalbb.telemetry/1", "exported_at": "2026-11-23T13:00:00+00:00", "days": 30,
            "privacy_note": "Somente local por padrão; compartilhar exige confirmação / Local only by default; "
                            "sharing requires confirmation", "external_share_confirmed": False,
            "summary": {"total_runs": 0, "by_phase": {}, "by_flow": {}}, "events": events, **extra}


R = {n: f"{n:016x}" for n in range(1, 20)}


def session_a() -> list:
    _clock[0] = 0  # deterministic timestamps: the overlap with session_b must be byte-identical
    r1 =[ev(R[1], "task_start", flow="company"), ev(R[1], "tools_selected", tools=["/api/prices", "ask"]),
          ev(R[1], "task_finish", data_ms=100, model_ms=1000, render_ms=50, status="success")]
    return [*r1,
            ev(R[2], "task_start", flow="company"), ev(R[2], "error", error_code="timeout"),
            ev(R[3], "task_start", flow="workspace"),
            ev(R[3], "task_finish", data_ms=400, model_ms=4000, render_ms=350, meta={"partial": True}),
            ev(R[4], "task_start", flow="workspace"), ev(R[4], "cancel"),
            ev(R[5], "task_start", flow="company"),
            # onboarding that finishes in public/demo mode
            *[ev(R[8], "onboarding_step", flow="onboarding", meta={"onboarding_step": s, "onboarding_action": "next",
                                                                    "mode": "auto"}) for s in (1, 2, 3)],
            ev(R[8], "onboarding_done", flow="onboarding", meta={"onboarding_step": 3, "onboarding_action": "done",
                                                                  "mode": "auto"}),
            # workspace edits: two identical edits in the same second are two events
            ev(R[9], "workspace_create", flow="workspace_patch"),
            ev(R[9], "workspace_edit", at="2026-11-23T12:30:00+00:00"),
            ev(R[9], "workspace_edit", at="2026-11-23T12:30:00+00:00"),
            ev(R[9], "workspace_edit", meta={"conflict": True}),
            ev(R[9], "workspace_undo")]


def session_b() -> list:
    r1_again = [dict(e, id=900 + i) for i, e in enumerate(session_a()[:3])]  # overlapping export, other row ids
    _clock[0] = 600
    return [*r1_again,
            ev(R[6], "task_start", flow="company"),
            ev(R[6], "task_finish", tools=["/api/prices"], data_ms=300, model_ms=2000, render_ms=150,
               meta={"allow_portfolio_used": True}),
            ev(R[7], "task_start", flow="workspace"),
            ev(R[7], "task_finish", data_ms=200, model_ms=3000, render_ms=250),
            ev(R[10], "onboarding_step", flow="onboarding", meta={"onboarding_step": 1, "mode": "manual"}),
            ev(R[10], "onboarding_dismissed", flow="onboarding", meta={"onboarding_step": 1, "mode": "manual"}),
            ev(R[11], "workspace_restore"),
            ev(R[11], "workspace_undo", meta={"conflict": True})]


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pilot_", dir=_isolation.TMP))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def write(self, name, payload) -> Path:
        p = self.tmp / name
        p.write_text(payload if isinstance(payload, str) else json.dumps(payload), encoding="utf-8")
        return p

    def run_main(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = pilot.main([str(a) for a in args])
        return code, out.getvalue(), err.getvalue()

    def report(self, *paths, strict=True):
        code, out, err = self.run_main("--format", "json", *(["--strict"] if strict else []), "--input", *paths)
        self.assertEqual(code, 0, err)
        return json.loads(out)

    def cli(self, *args, env=None):
        return _subproc.run_python(CLI, str(SCRIPT), *[str(a) for a in args], env=env, encoding="utf-8")


class ContractTests(unittest.TestCase):
    def test_constants_match_the_worker(self):
        self.assertEqual(pilot.PHASES, aitrace.PHASES)
        self.assertEqual(pilot.ALLOWED_META_KEYS, aitrace.ALLOWED_META_KEYS)
        self.assertEqual(pilot.ENUMS, aitrace._ENUMS)
        self.assertEqual(pilot.RUN_RE.pattern, aitrace._RUN.pattern)
        self.assertEqual(pilot.ID_RE.pattern, aitrace._ID.pattern)
        self.assertEqual((pilot.TICKER_RE.pattern, pilot.TICKER_RE.flags), (aitrace._TICKER.pattern, aitrace._TICKER.flags))

    def test_event_keys_are_the_table_columns(self):
        aitrace.clear()
        aitrace.record_event(aitrace.new_run_id(), "task_start")
        self.assertEqual(set(aitrace.events()[0]), pilot.EVENT_KEYS)

    def test_script_does_not_import_the_worker(self):
        self.assertNotIn("import personalbb_worker", SCRIPT.read_text(encoding="utf-8").replace(
            "does not import personalbb_worker", ""))
        self.assertNotIn("from personalbb_worker", SCRIPT.read_text(encoding="utf-8"))


class AggregationTests(Base):
    def setUp(self):
        super().setUp()
        self.a = self.write("a.json", bundle(session_a()))
        self.b = self.write("b.json", bundle(session_b()))
        self.r = self.report(self.a, self.b)

    def test_inputs_and_deduplication(self):
        raw = len(session_a()) + len(session_b())
        self.assertEqual(self.r["inputs"], {"files": 2, "events_read": raw, "events_duplicate": 3,
                                            "events_valid": raw - 3, "events_dropped": 0, "runs": 11})

    def test_task_outcomes_overall_and_by_flow(self):
        o = self.r["tasks"]["overall"]
        self.assertEqual((o["task_runs"], o["completed"], o["partial"], o["error"], o["cancelled"], o["incomplete"]),
                         (7, 3, 1, 1, 1, 1))
        self.assertEqual(o["completed_rate"], round(3 / 7, 4))
        self.assertEqual(o["partial_rate"], round(1 / 7, 4))
        self.assertEqual(o["error_rate"], round(1 / 7, 4))
        self.assertEqual(o["cancelled_rate"], round(1 / 7, 4))
        c = self.r["tasks"]["by_flow"]["company"]
        self.assertEqual((c["task_runs"], c["completed"], c["error"], c["incomplete"]), (4, 2, 1, 1))
        self.assertEqual((c["completed_rate"], c["error_rate"]), (.5, .25))
        w = self.r["tasks"]["by_flow"]["workspace"]
        self.assertEqual((w["task_runs"], w["completed"], w["partial"], w["cancelled"]), (3, 1, 1, 1))
        self.assertEqual(w["cancelled_rate"], round(1 / 3, 4))
        self.assertNotIn("onboarding", self.r["tasks"]["by_flow"])  # onboarding runs are not tasks

    def test_latency_percentiles(self):
        lat = self.r["latency_ms"]
        self.assertEqual(lat["data_ms"], {"n": 4, "p50": 250, "p95": 385})
        self.assertEqual(lat["model_ms"], {"n": 4, "p50": 2500, "p95": 3850})
        self.assertEqual(lat["render_ms"], {"n": 4, "p50": 200, "p95": 335})

    def test_percentiles_agree_with_aitrace(self):
        values = [3, 9, 27, 81, 243, 1000, 17]
        self.assertEqual(pilot._latency(values)["p95"], pilot._num(aitrace._percentiles(values)["p95"]))
        self.assertEqual(pilot._latency(values)["p50"], pilot._num(aitrace._percentiles(values)["p50"]))

    def test_onboarding_funnel(self):
        ob = self.r["onboarding"]
        self.assertEqual(ob["by_step"], {"1": 2, "2": 1, "3": 1})
        self.assertEqual((ob["done"], ob["dismissed"], ob["completion_rate"]), (1, 1, .5))
        self.assertEqual(ob["mode_counts"], {"public_demo": 4, "manual_keys": 2, "unknown": 0})
        self.assertEqual(ob["done_mode_counts"], {"public_demo": 1, "manual_keys": 0, "unknown": 0})

    def test_workspace_metrics(self):
        w = self.r["workspace"]
        self.assertEqual((w["create"], w["edit"], w["restore"], w["undo"], w["total"]), (1, 3, 1, 2, 7))
        self.assertEqual(w["conflicts"], 2)
        self.assertEqual(w["conflict_rate"], round(2 / 7, 4))
        self.assertEqual((w["undo_recovery_rate"], w["restore_recovery_rate"]), (.5, 1.0))

    def test_portfolio_tools_flows_errors(self):
        self.assertEqual(self.r["portfolio_opt_in"], {"runs": 1, "share_of_runs": round(1 / 11, 4)})
        self.assertEqual(self.r["top_tools"], [{"name": "/api/prices", "count": 2}, {"name": "ask", "count": 1}])
        self.assertEqual(self.r["top_error_codes"], [{"name": "timeout", "count": 1}])
        self.assertEqual(self.r["top_flows"][0], {"name": "company", "count": 4})
        self.assertEqual({f["name"]: f["count"] for f in self.r["top_flows"]},
                         {"company": 4, "workspace": 3, "onboarding": 2, "workspace_patch": 1, "unknown": 1})

    def test_no_violations_on_clean_input(self):
        self.assertEqual(self.r["privacy_violations"]["total"], 0)

    def test_report_holds_no_paths_run_ids_or_file_names(self):
        text = json.dumps(self.r)
        self.assertNotIn(str(self.tmp), text)
        self.assertNotIn("a.json", text)
        self.assertNotIn(R[1], text)

    def test_directory_input_equals_file_list(self):
        folder = self.tmp / "exports"
        folder.mkdir()
        shutil.copy(self.a, folder / "a.json")
        shutil.copy(self.b, folder / "b.json")
        (folder / "notes.txt").write_text("ignored", encoding="utf-8")
        self.assertEqual(self.report(folder), self.r)

    def test_input_order_and_repeats_do_not_change_the_report(self):
        self.assertEqual(self.report(self.b, self.a), self.r)
        self.assertEqual(self.report(self.a, self.b, self.a), self.r)

    def test_bare_list_and_alternative_envelope(self):
        bare = self.write("bare.json", session_a() + session_b())
        alt = self.write("alt.json", {"schema_version": 1, "generated_at": "2026-11-23T13:00:00+00:00",
                                      "count": 3, "events": session_a() + session_b(),
                                      "summary": {"total_runs": 10}})
        for path in (bare, alt):
            r = self.report(path)
            self.assertEqual(r["tasks"], self.r["tasks"])
            self.assertEqual(r["inputs"]["files"], 1)
            # identical rows inside ONE file are separate events (same-second twins); only overlap between files dedupes
            self.assertEqual(r["inputs"]["events_duplicate"], 0)


class OutputTests(Base):
    def setUp(self):
        super().setUp()
        self.a = self.write("a.json", bundle(session_a()))
        self.b = self.write("b.json", bundle(session_b()))

    def test_json_and_markdown_are_deterministic(self):
        for fmt in ("json", "md"):
            first = self.run_main("--format", fmt, "--input", self.a, self.b)
            second = self.run_main("--format", fmt, "--input", self.b, self.a)
            self.assertEqual(first[0], 0)
            self.assertEqual(first, second)
        self.assertEqual(json.loads(first_json := self.run_main("--format", "json", "--input", self.a)[1])["schema"],
                         "personalbb.pilot-report/1")
        self.assertTrue(first_json.endswith("}\n"))

    def test_markdown_sections_and_numbers(self):
        code, out, _ = self.run_main("--format", "md", "--input", self.a, self.b)
        self.assertEqual(code, 0)
        for heading in ("# Pilot report", "## Go / No-Go gates", "## Tasks", "## Latency", "## Onboarding",
                        "## Workspace", "## Portfolio opt-in", "## Top flows", "## Privacy gate"):
            self.assertIn(heading, out)
        self.assertIn("| **all** | 7 | 3 (42.9%) | 1 (14.3%) | 1 (14.3%) | 1 (14.3%) | 1 (14.3%) |", out)
        self.assertIn("| data_ms | 4 | 250 | 385 |", out)
        self.assertIn("Violations: **0**", out)
        self.assertIn("`/api/prices`: 2", out)

    def test_output_file(self):
        target = self.tmp / "out" / "report.md"
        target.parent.mkdir()
        code, out, err = self.run_main("--format", "md", "--input", self.a, "--output", target)
        self.assertEqual((code, out), (0, ""))
        self.assertIn("# Pilot report", target.read_text(encoding="utf-8"))

    def test_gates(self):
        def runs(n, errors):
            events = []
            for i in range(n):
                run = f"{0x100 + i:016x}"
                events += [ev(run, "task_start", flow="company")]
                events += [ev(run, "error")] if i < errors else [ev(run, "task_finish", render_ms=100, data_ms=100)]
            return events
        go = self.report(self.write("go.json", bundle(runs(20, 0))))
        self.assertEqual(go["gates"]["verdict"], "go")
        status = {g["id"]: g["status"] for g in go["gates"]["items"]}
        self.assertEqual((status["completion_rate"], status["error_rate"], status["privacy_violations"]),
                         ("pass", "pass", "pass"))
        self.assertEqual(status["onboarding_completion_rate"], "insufficient_data")
        bad = self.report(self.write("bad.json", bundle(runs(20, 5))))
        self.assertEqual(bad["gates"]["verdict"], "no-go")
        small = self.report(self.write("small.json", bundle(runs(3, 0))))
        self.assertEqual(small["gates"]["verdict"], "insufficient-data")
        slow = self.report(self.write("slow.json", bundle(runs(20, 0) + [ev(R[12], "task_finish", render_ms=9000), ev(R[12], "task_finish", render_ms=9000)])))
        self.assertEqual({g["id"]: g["status"] for g in slow["gates"]["items"]}["render_p95_ms"], "fail")


LEAK = ("my salary question", "PETR4", "VALE3", "vale3", "sk-ant-api03-ABCDEFGH", "ANTHROPIC_API_KEY",
        "john.doe@example.com", "bob", "SELECT * FROM ledger", "what is my balance")


def dirty_events() -> list:
    return [
        ev(R[1], "task_start", flow="company", prompt="my salary question", text="what is my balance",
           question="what is my balance", sql="SELECT * FROM ledger"),
        ev(R[2], "task_start", flow="PETR4", tools=["VALE3", "/api/prices"], error_code="vale3"),
        ev(R[3], "tools_selected", status="ANTHROPIC_API_KEY", meta={"mode": "sk-ant-api03-ABCDEFGH"}),
        ev(R[4], "error", error_code="john.doe@example.com", meta={"goal": "C:\\Users\\bob\\notes.txt"}),
        ev(R[5], "task_finish", meta={"tickers": ["PETR4"], "prompt": "my salary question", "panel_count": 4}),
        ev(R[6], "task_finish", data_ms=-5, render_ms="12"),
        ev("PETR4", "task_start"),
        ev(R[7], "free text phase"),
        "not an event",
    ]


class PrivacyGateTests(Base):
    def setUp(self):
        super().setUp()
        self.dirty = self.write("dirty.json", bundle(dirty_events(), prompt="my salary question"))

    def assertNoLeak(self, text):
        for needle in LEAK:
            self.assertNotIn(needle, text)

    def test_strict_fails_with_summary_and_no_report(self):
        target = self.tmp / "never.json"
        code, out, err = self.run_main("--strict", "--format", "json", "--input", self.dirty, "--output", target)
        self.assertEqual(code, 3)
        self.assertEqual(out, "")
        self.assertFalse(target.exists())
        self.assertIn("PRIVACY GATE FAILED", err)
        for kind in ("forbidden_key", "ticker", "secret", "email", "path", "invalid_value"):
            self.assertIn(f"kind {kind}:", err)
        for field in ("prompt", "sql", "text", "question", "flow", "tools", "meta.tickers", "data_ms", "run_id", "phase"):
            self.assertIn(f"field {field}:", err)
        self.assertNoLeak(err)

    def test_non_strict_redacts_and_counts(self):
        code, out, err = self.run_main("--format", "json", "--input", self.dirty)
        self.assertEqual(code, 0)
        self.assertNoLeak(out)
        self.assertNoLeak(err)
        self.assertIn("warning", err)
        r = json.loads(out)
        pv = r["privacy_violations"]
        self.assertGreater(pv["total"], 10)
        self.assertEqual(pv["events_dropped"], 3)           # bad run_id, bad phase, non-dict
        self.assertEqual(r["inputs"]["events_valid"], 6)
        self.assertEqual(pv["by_kind"]["forbidden_key"], 7)   # envelope prompt + 4 event keys + meta.tickers + meta.prompt
        for kind in ("ticker", "secret", "email", "path", "free_text", "invalid_value"):
            self.assertIn(kind, pv["by_kind"])
        self.assertEqual(pv["by_field"]["envelope.prompt"], 1)
        self.assertEqual(r["top_flows"], [{"name": "unknown", "count": 5}, {"name": "company", "count": 1}])
        self.assertEqual(r["top_tools"], [{"name": "/api/prices", "count": 1}])
        self.assertEqual(r["top_error_codes"], [])
        # the clean parts of a dirty event survive, the offending fields do not
        self.assertEqual(r["workspace"]["total"], 0)
        self.assertEqual(r["latency_ms"]["data_ms"]["n"], 0)

    def test_markdown_never_leaks(self):
        code, out, err = self.run_main("--format", "md", "--input", self.dirty)
        self.assertEqual(code, 0)
        self.assertNoLeak(out + err)
        self.assertIn("Violations: **", out)

    def test_each_class_alone_trips_strict(self):
        cases = {
            "free-text key": ev(R[1], "task_start", prompt="my salary question"),
            "ticker flow": ev(R[1], "task_start", flow="PETR4"),
            "ticker tool": ev(R[1], "tools_selected", tools=["/api/prices/VALE3"]),
            "api key": ev(R[1], "task_start", status="sk-ant-api03-ABCDEFGH"),
            "env name": ev(R[1], "task_start", error_code="ANTHROPIC_API_KEY"),
            "email": ev(R[1], "error", error_code="john.doe@example.com"),
            "path": ev(R[1], "task_start", meta={"goal": "C:\\Users\\bob\\x"}),
            "bad enum": ev(R[1], "task_start", meta={"mode": "whatever the user typed"}),
            "float meta": ev(R[1], "task_start", meta={"panel_count": 1.5}),
            "huge meta int": ev(R[1], "task_start", meta={"op_count": 10_000_000}),
            "bad ts": ev(R[1], "task_start", at="yesterday afternoon"),
            "nan-ish ms": ev(R[1], "task_finish", model_ms=10 ** 12),
        }
        for name, event in cases.items():
            with self.subTest(name):
                code, out, err = self.run_main("--strict", "--format", "json", "--input",
                                               self.write("one.json", bundle([event])))
                self.assertEqual(code, 3, err)
                self.assertEqual(out, "")
                self.assertNoLeak(err)

    def test_envelope_leaks_are_caught(self):
        for key, value in (("summary", {"by_flow": {"PETR4": 1}}), ("privacy_note", "mail me at a.b@example.org"),
                           ("exported_at", "C:\\Users\\bob")):
            with self.subTest(key):
                code, out, err = self.run_main("--strict", "--input", self.write("env.json", bundle([], **{key: value})))
                self.assertEqual(code, 3)
                self.assertNotIn("example.org", err)

    def test_clean_real_export_passes_strict(self):
        aitrace.clear()
        run = aitrace.new_run_id()
        aitrace.record_event(run, "task_start", flow="workspace")
        aitrace.record_event(run, "tools_selected", tools=["/api/prices/PETR4", "ask"], meta={"panel_count": 3})
        aitrace.record_event(run, "task_finish", data_ms=40, model_ms=900, render_ms=70, status="success",
                             meta={"partial": False, "mode": "fast"})
        aitrace.record_event(aitrace.new_run_id(), "workspace_undo", meta={"conflict": True, "tickers": ["PETR4"]})
        r = self.report(self.write("real.json", aitrace.export_bundle()))
        self.assertEqual(r["privacy_violations"]["total"], 0)
        self.assertEqual(r["tasks"]["overall"]["completed"], 1)
        self.assertEqual(r["latency_ms"]["model_ms"]["p50"], 900)
        self.assertEqual(r["workspace"]["undo"], 1)
        self.assertEqual(r["workspace"]["undo_recovery_rate"], 0.0)
        self.assertEqual(r["top_tools"], [{"name": "/api/prices", "count": 1}, {"name": "ask", "count": 1}])


class EdgeCaseTests(Base):
    def test_empty_file(self):
        code, out, err = self.run_main("--input", self.write("empty.json", ""))
        self.assertEqual((code, out), (2, ""))
        self.assertIn("empty file", err)
        self.assertEqual(self.run_main("--input", self.write("blank.json", " \n\t"))[0], 2)

    def test_invalid_json(self):
        code, out, err = self.run_main("--strict", "--input", self.write("bad.json", '{"events": [ {"run_id": "secret'))
        self.assertEqual((code, out), (2, ""))
        self.assertIn("invalid JSON", err)
        self.assertNotIn("secret", err)

    def test_structurally_wrong_json(self):
        for name, payload in (("scalar", "42"), ("string", '"hello"'), ("no-events", '{"count": 0}'),
                              ("events-not-list", '{"events": {"a": 1}}')):
            with self.subTest(name):
                self.assertEqual(self.run_main("--input", self.write(name + ".json", payload))[0], 2)

    def test_zero_events(self):
        for payload in (bundle([]), []):
            with self.subTest(type(payload).__name__):
                r = self.report(self.write("zero.json", payload))
                self.assertEqual(r["inputs"]["events_valid"], 0)
                o = r["tasks"]["overall"]
                self.assertEqual((o["task_runs"], o["completed_rate"], o["error_rate"]), (0, None, None))
                self.assertEqual(r["latency_ms"]["render_ms"], {"n": 0, "p50": None, "p95": None})
                self.assertIsNone(r["onboarding"]["completion_rate"])
                self.assertEqual(r["gates"]["verdict"], "insufficient-data")
        code, out, _ = self.run_main("--input", self.write("zero2.json", bundle([])))
        self.assertEqual(code, 0)
        self.assertIn("n/a", out)

    def test_missing_path_and_empty_folder(self):
        self.assertEqual(self.run_main("--input", self.tmp / "nope.json")[0], 2)
        folder = self.tmp / "none"
        folder.mkdir()
        code, _, err = self.run_main("--input", folder)
        self.assertEqual(code, 2)
        self.assertIn("no .json files", err)

    def test_one_bad_file_fails_the_whole_run(self):
        good = self.write("good.json", bundle(session_a()))
        bad = self.write("bad.json", "{")
        self.assertEqual(self.run_main("--input", good, bad)[0], 2)

    def test_real_folder_is_refused_without_being_read(self):
        fake_local = self.tmp / "Local"
        target = fake_local / "PersonalBB" / "state" / "personalbb-telemetry.json"
        with patch.dict(os.environ, {"LOCALAPPDATA": str(fake_local)}):
            code, out, err = self.run_main("--input", target)
        self.assertEqual((code, out), (2, ""))
        self.assertIn("refused", err)
        self.assertFalse(fake_local.exists())  # nothing was created or opened
        with patch.dict(os.environ, {"LOCALAPPDATA": str(fake_local)}):
            self.assertEqual(self.run_main("--input", "\\\\localhost\\C$\\x.json")[0], 2)
        # a sibling dev folder is not the real one
        dev = fake_local / "PersonalBB-Dev"
        dev.mkdir(parents=True)
        (dev / "e.json").write_text(json.dumps(bundle(session_a())), encoding="utf-8")
        with patch.dict(os.environ, {"LOCALAPPDATA": str(fake_local)}):
            self.assertEqual(self.run_main("--format", "json", "--input", dev / "e.json")[0], 0)

    def test_usage_errors(self):
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as cm:
                pilot.main([])
            self.assertEqual(cm.exception.code, 2)
            with self.assertRaises(SystemExit):
                pilot.main(["--format", "xml", "--input", "x"])

    def test_dropped_events_are_not_counted_as_duplicates(self):
        r = self.report(self.write("d.json", bundle([ev(R[1], "task_start"), {"run_id": "x", "phase": "task_start"}])),
                        strict=False)
        self.assertEqual((r["inputs"]["events_dropped"], r["inputs"]["events_duplicate"], r["inputs"]["events_valid"]),
                         (1, 0, 1))


class CliSubprocessTests(Base):
    """The real script under the interpreter running the tests (system 3.12 or the bundled 3.13)."""

    def setUp(self):
        super().setUp()
        self.a = self.write("a.json", bundle(session_a()))
        self.b = self.write("b.json", bundle(session_b()))

    def test_markdown_to_stdout(self):
        p = self.cli("--strict", "--format", "md", "--input", self.a, self.b)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("# Pilot report", p.stdout)
        self.assertIn("| data_ms | 4 | 250 | 385 |", p.stdout)
        self.assertEqual(p.stderr, "")

    def test_json_output_file_matches_in_process(self):
        target = self.tmp / "r.json"
        p = self.cli("--strict", "--format", "json", "--output", target, "--input", self.a, self.b)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stdout, "")
        self.assertEqual(json.loads(target.read_text(encoding="utf-8")), self.report(self.a, self.b))

    def test_strict_exit_code_and_clean_streams(self):
        dirty = self.write("dirty.json", bundle(dirty_events()))
        p = self.cli("--strict", "--input", dirty)
        self.assertEqual(p.returncode, 3)
        self.assertEqual(p.stdout, "")
        self.assertIn("PRIVACY GATE FAILED", p.stderr)
        for needle in LEAK:
            self.assertNotIn(needle, p.stderr)
        lax = self.cli("--format", "json", "--input", dirty)
        self.assertEqual(lax.returncode, 0, lax.stderr)
        for needle in LEAK:
            self.assertNotIn(needle, lax.stdout + lax.stderr)

    def test_input_errors(self):
        self.assertEqual(self.cli("--input", self.write("empty.json", "")).returncode, 2)
        self.assertEqual(self.cli("--input", self.write("junk.json", "{nope")).returncode, 2)
        self.assertEqual(self.cli("--input", self.tmp / "missing.json").returncode, 2)
        self.assertEqual(self.cli().returncode, 2)  # --input is required

    def test_real_folder_refused_in_a_child(self):
        fake_local = self.tmp / "Local"
        env = {**os.environ, "LOCALAPPDATA": str(fake_local)}
        p = self.cli("--input", fake_local / "PersonalBB" / "state" / "x.json", env=env)
        self.assertEqual(p.returncode, 2)
        self.assertIn("refused", p.stderr)

    def test_real_folder_output_refused(self):
        fake_local = self.tmp / "LocalOut"
        clean = self.write("clean_out.json", json.dumps({"events": []}))
        env = {**os.environ, "LOCALAPPDATA": str(fake_local)}
        p = self.cli("--input", clean, "--output", fake_local / "PersonalBB" / "out.md", env=env)
        self.assertEqual(p.returncode, 2)
        self.assertIn("refused", p.stderr)


if __name__ == "__main__":
    unittest.main()
