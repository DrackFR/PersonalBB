"""RTN routines (OB-4.4): grammar, expansion on the B3 calendar, caps, storage and run history — offline."""

from _isolation import TMP as _TMP  # noqa: F401

import json
import unittest

from personalbb_worker import routines as R, store

TODAY = "2026-11-10"  # a Tuesday; Nov 2 (Finados) and Nov 20 (Consciência Negra) are holidays


def ex(script, args=None, lists=None):
    return R.expand(script, args, lists, TODAY)


def texts(res):
    return [s["text"] for s in res["steps"]]


class Dates(unittest.TestCase):
    def test_keywords_on_the_b3_calendar(self):
        d = R.date_values(TODAY)
        self.assertEqual(d["HOJE"], TODAY)
        self.assertEqual(d["TODAY"], TODAY)
        self.assertEqual(d["DU"], TODAY)
        self.assertEqual(d["INICIO_MES"], "2026-11-01")
        self.assertEqual(d["PRIMEIRO_DU_MES"], "2026-11-03")  # Nov 1 Sunday, Nov 2 holiday
        self.assertEqual(d["ULTIMO_DU_MES"], "2026-11-30")
        self.assertEqual(d["ULTIMO_DU_MES_ANTERIOR"], "2026-10-30")
        self.assertEqual(d["INICIO_TRI"], "2026-10-01")
        self.assertEqual(d["INICIO_ANO"], "2026-01-01")
        self.assertEqual(d["PRIMEIRO_DU_ANO"], "2026-01-02")
        # Dec 31 2025 is the year's last business day: no B3 session
        self.assertEqual(d["ULTIMO_DU_ANO_ANTERIOR"], "2025-12-30")
        self.assertEqual(d["ULTIMA_SEXTA"], "2026-11-06")
        self.assertEqual(set(d), set(R.DATE_KEYS))

    def test_weekend_and_friday(self):
        sat = R.date_values("2026-11-14")
        self.assertEqual(sat["DU"], "2026-11-13")
        self.assertEqual(R.date_values("2026-11-13")["ULTIMA_SEXTA"], "2026-11-06")  # strictly before today

    def test_session_offsets(self):
        res = ex("CHART PETR4 $D-1 $D+8 ${D-2}")
        self.assertTrue(res["ok"], res["errors"])
        self.assertEqual(texts(res), ["CHART PETR4 2026-11-09 2026-11-23 2026-11-06"])  # Nov 20 skipped
        sat = R.expand("X $D-1", today="2026-11-14")
        self.assertEqual(texts(sat), ["X 2026-11-13"])


class Grammar(unittest.TestCase):
    def test_comments_only_at_line_start(self):
        res = ex("# a comment\n   # indented comment\nNEWS PETR4 #tag\n\nCALC 1+1 # not a comment")
        self.assertTrue(res["ok"], res["errors"])
        self.assertEqual(texts(res), ["NEWS PETR4 #tag", "CALC 1+1 # not a comment"])
        self.assertEqual([s["line"] for s in res["steps"]], [3, 5])

    def test_variables_args_and_escapes(self):
        res = ex("SET T = $ARGV[0]\nset ini = $INICIO_ANO\n$T FA\nCHART ${t} ${INI} $$5 US$ $ARGC", ["VALE3", "x"])
        self.assertTrue(res["ok"], res["errors"])
        self.assertEqual(texts(res), ["VALE3 FA", "CHART VALE3 2026-01-01 $5 US$ 2"])
        self.assertEqual(res["vars"], {"T": "VALE3", "INI": "2026-01-01"})

    def test_portuguese_keywords(self):
        res = ex("DEF X = 1\nPARA $T EM (A, B)\n  $T DES\n  ESPERAR 1\nFIM\nEXPORTAR ULTIMO CSV x")
        self.assertTrue(res["ok"], res["errors"])
        self.assertEqual([s["kind"] for s in res["steps"]], ["cmd", "wait", "cmd", "wait", "export"])

    def test_foreach_with_lists_and_vars(self):
        script = ("SET MAIS = ITUB4, BBDC4\nFOREACH $T IN (PETR4, @bancos, $MAIS)\n  $T FA\n"
                  "  EXPORT LAST CSV fa_${T}_$HOJE\nEND")
        res = ex(script, lists={"BANCOS": ["BBAS3", "itub4"]})
        self.assertTrue(res["ok"], res["errors"])
        self.assertEqual(res["lists"], ["BANCOS"])
        cmds = [s["text"] for s in res["steps"] if s["kind"] == "cmd"]
        self.assertEqual(cmds, ["PETR4 FA", "BBAS3 FA", "ITUB4 FA", "BBDC4 FA"])  # ITUB4 once
        names = [s["name"] for s in res["steps"] if s["kind"] == "export"]
        self.assertEqual(names[0], "fa_PETR4_2026-11-10")
        self.assertEqual(res["steps"][0]["loop"], "T=PETR4")
        self.assertEqual(res["counts"], {"steps": 8, "commands": 4, "exports": 4, "wait": 0.0})

    def test_nested_foreach(self):
        res = ex("FOREACH A IN (1,2)\n FOREACH B IN X, Y\n  CALC $A $B\n END\nEND")
        self.assertEqual(texts(res), ["CALC 1 X", "CALC 1 Y", "CALC 2 X", "CALC 2 Y"])
        self.assertEqual(res["steps"][-1]["loop"], "A=2 B=Y")

    def test_export_refs(self):
        res = ex("PETR4 FA\nVALE3 DES\nEXPORT L1 CSV a.csv\nEXPORT fa CSV b/../c\nEXPORT LAST CSV ../../etc")
        self.assertTrue(res["ok"], res["errors"])
        ex_steps = [s for s in res["steps"] if s["kind"] == "export"]
        self.assertEqual([s["ref"] for s in ex_steps], ["L1", "FA", "LAST"])
        self.assertEqual([s["name"] for s in ex_steps], ["a", "b_.._c", "etc"])  # never a path

    def test_parse_errors_with_line_numbers(self):
        script = "\n".join([
            "SET = 1",                 # 1
            "FOREACH T (A)",           # 2
            "SET HOJE = x",            # 3 reserved
            "EXPORT LAST XLS f",       # 4
            "EXPORT L9 CSV f",         # 5
            "WAIT 999",                # 6
            ":lang en",                # 7
            "END",                     # 8 without FOREACH
            "FOREACH $T IN (A",        # 9
            "FOREACH $T IN (A)",       # 10 without END
            "  PETR4 FA",
        ])
        res = ex(script)
        self.assertFalse(res["ok"])
        self.assertEqual(res["steps"], [])
        lines = [e["line"] for e in res["errors"]]
        self.assertEqual(lines, [1, 2, 3, 4, 5, 6, 7, 8, 9, 10])
        for e in res["errors"]:
            self.assertIn(" / ", e["message"])  # pt / en

    def test_expansion_errors(self):
        res = ex("$X FA\nCHART $ARGV[1]\nFOREACH T IN (@NOPE)\n $T DES\nEND\nEXPORT LAST CSV x")
        self.assertEqual([e["line"] for e in res["errors"]], [1, 2, 3])
        self.assertIn("SET X", res["errors"][0]["message"])
        self.assertIn("@NOPE", res["errors"][2]["message"])
        self.assertFalse(ex("EXPORT LAST CSV x")["ok"])  # nothing to export yet
        self.assertFalse(ex("X ${T")["ok"])
        self.assertFalse(ex("X $D")["ok"])

    def test_caps(self):
        big = ex("FOREACH T IN (@BIG)\n $T DES\nEND", lists={"BIG": [f"T{i}" for i in range(R.MAX_ITEMS + 1)]})
        self.assertFalse(big["ok"])
        self.assertIn(f"máx. {R.MAX_ITEMS}", big["errors"][0]["message"])
        items = ",".join(f"T{i}" for i in range(80))
        res = ex(f"FOREACH A IN ({items})\n FOREACH B IN (1,2,3,4)\n  $A $B\n END\nEND")  # 320 steps
        self.assertFalse(res["ok"])
        self.assertTrue(any(str(R.MAX_STEPS) in e["message"] for e in res["errors"]))
        self.assertFalse(ex("\n".join(["WAIT 60"] * 6))["ok"])  # 360 s > MAX_TOTAL_WAIT
        deep = "FOREACH A IN (1)\nFOREACH B IN (1)\nFOREACH C IN (1)\nFOREACH D2 IN (1)\nX\nEND\nEND\nEND\nEND"
        self.assertFalse(ex(deep)["ok"])
        self.assertFalse(ex("X\n" * (R.MAX_SCRIPT_LINES + 1))["ok"])
        with self.assertRaises(R.RoutineError):
            R.expand("X", ["a"] * (R.MAX_ARGS + 1), today=TODAY)
        self.assertFalse(ex("X" * (R.MAX_LINE + 1))["ok"])

    def test_loop_passes_are_capped_even_without_steps(self):
        # review: a SET-only body added no steps, so nested loops ran 1,000,000 passes inside one check
        lists = {"L": [f"T{i}" for i in range(100)]}
        body = "\n".join(f"SET X{i} = $A$B$C" for i in range(10))
        script = f"FOREACH $A IN (@L)\nFOREACH $B IN (@L)\nFOREACH $C IN (@L)\n{body}\nEND\nEND\nEND"
        import time
        t0 = time.monotonic()
        res = ex(script, lists=lists)
        self.assertLess(time.monotonic() - t0, 3.0)
        self.assertFalse(res["ok"])
        self.assertTrue(any(str(R.MAX_OPS) in e["message"] for e in res["errors"]), res["errors"])
        # an ordinary loop stays well inside the cap
        ok = ex("FOREACH $T IN (@L)\n SET A = $T\n SET B = ${A}_x\n $T FA\nEND", lists=lists)
        self.assertTrue(ok["ok"], ok["errors"])

    def test_commands_are_capped_after_substitution(self):
        # review: a 400-char line of $X references expanded to ~76 KB per step
        script = "SET X = " + "A" * 390 + "\nCALC " + "$X" * 195
        res = ex(script)
        self.assertFalse(res["ok"])
        self.assertIn("após a substituição", res["errors"][0]["message"])
        self.assertEqual(res["errors"][0]["line"], 2)
        self.assertFalse(ex("SET X = " + "A" * 390 + "\nPETR4 FA\nEXPORT LAST CSV $X$X")["ok"])

    def test_list_through_a_variable_or_an_argument(self):
        # review: '@PRINCIPAL' from $ARGV / SET became a ticker literally named '@PRINCIPAL'
        lists = {"PRINCIPAL": ["PETR4", "VALE3"]}
        res = ex("FOREACH $T IN ($ARGV[0])\n$T FA\nEND", ["@PRINCIPAL"], lists)
        self.assertTrue(res["ok"], res["errors"])
        self.assertEqual(texts(res), ["PETR4 FA", "VALE3 FA"])
        res = ex("SET L = @principal, ITUB4\nFOREACH $T IN ($L)\n$T FA\nEND", lists=lists)
        self.assertEqual(texts(res), ["PETR4 FA", "VALE3 FA", "ITUB4 FA"])
        # a list the UI did not send is named, so it can send it and check again
        miss = ex("FOREACH $T IN ($ARGV[0])\n$T FA\nEND", ["@OUTRA"])
        self.assertFalse(miss["ok"])
        self.assertEqual(miss["missing_lists"], ["OUTRA"])
        self.assertEqual(miss["errors"][0]["line"], 1)

    def test_duplicate_export_names_are_refused(self):
        # review: EXPORT inside a FOREACH without the loop variable saved out.csv, out (1).csv… while the history
        # recorded out.csv twice
        res = ex("FOREACH $T IN (A,B)\nX $T\nEXPORT LAST CSV out\nEND")
        self.assertFalse(res["ok"])
        self.assertEqual(res["errors"][0]["line"], 3)
        self.assertIn("${T}", res["errors"][0]["message"])
        self.assertFalse(ex("X\nEXPORT LAST CSV a\nEXPORT LAST CSV A.csv")["ok"])
        self.assertTrue(ex("FOREACH $T IN (A,B)\nX $T\nEXPORT LAST CSV out_$T\nEND")["ok"])

    def test_last_friday_is_a_calendar_date(self):
        # documented as a calendar Friday: Good Friday 2027 (Mar 26) has no session but is still the Friday
        self.assertEqual(R.date_values("2027-03-29")["ULTIMA_SEXTA"], "2027-03-26")
        self.assertIn("calendário", R.DATE_KEYS["ULTIMA_SEXTA"][0])

    def test_list_refs(self):
        self.assertEqual(R.list_refs("ERN @IGNORED\nFOREACH T IN (@a, B, @Bancos)\n$T\nEND"), ["A", "BANCOS"])


class Storage(unittest.TestCase):
    def setUp(self):
        conn = R._db()
        conn.execute("DELETE FROM routine")
        conn.execute("DELETE FROM routine_run")
        conn.commit()

    def test_save_find_delete(self):
        out = R.op({"op": "save", "name": "Fechamento", "script": "PETR4 FA\nEXPORT LAST CSV x", "notes": "n"})
        rid = out["routine"]["id"]
        self.assertEqual(out["errors"], [])
        self.assertEqual(out["routine"]["lines"], 2)
        self.assertEqual(R.find("fechamento")["id"], rid)
        self.assertEqual(R.find(str(rid))["name"], "Fechamento")
        with self.assertRaises(R.RoutineError):
            R.op({"op": "save", "name": "FECHAMENTO", "script": "X"})  # names are case-insensitive
        draft = R.op({"op": "save", "id": rid, "name": "Fechamento", "script": "FOREACH T IN (A)\n$T"})
        self.assertEqual(draft["errors"][0]["line"], 1)  # saved as a draft, errors reported
        check = R.op({"op": "check", "id": rid})
        self.assertFalse(check["ok"])
        self.assertEqual(R.listing()["count"], 1)
        R.op({"op": "delete", "id": rid})
        with self.assertRaises(LookupError):
            R.find("Fechamento")

    def test_run_history(self):
        rid = R.op({"op": "save", "name": "r1", "script": "PETR4 FA\nEXPORT LAST CSV fa"})["routine"]["id"]
        run = R.run_op({"op": "start", "routine_id": rid, "args": ["X"], "steps_total": 2})["id"]
        self.assertEqual(R.detail(rid)["last_run"]["status"], "running")
        steps = [{"n": 1, "line": 1, "kind": "cmd", "text": "PETR4 FA", "status": "ok", "ms": 812},
                 {"n": 2, "line": 2, "kind": "export", "text": "EXPORT LAST CSV fa", "status": "error", "ms": 3,
                  "error": "x" * 900, "file": "fa.csv"}]
        done = R.run_op({"op": "finish", "id": run, "status": "error", "steps": steps, "exports": ["fa.csv"]})["run"]
        self.assertEqual((done["status"], done["steps_ok"], done["steps_error"]), ("error", 1, 1))
        self.assertEqual(done["args"], ["X"])
        self.assertEqual(done["exports"], ["fa.csv"])
        self.assertEqual(len(done["steps"][1]["error"]), 500)
        self.assertIn("PETR4 FA", done["script"])
        with self.assertRaises(R.RoutineError):
            R.run_op({"op": "finish", "id": run, "status": "ok"})  # already finished
        with self.assertRaises(R.RoutineError):
            R.run_op({"op": "start", "routine_id": rid, "args": "a b"}) and R.run_op(
                {"op": "finish", "id": run + 1, "status": "ok", "steps": [{"status": "weird"}]})
        hist = R.runs(rid)
        self.assertEqual(hist["count"], 2)
        self.assertNotIn("steps", hist["runs"][0])
        # an ad-hoc run (unsaved script) is recorded too
        adhoc = R.run_op({"op": "start", "script": "CALC 1+1"})["id"]
        self.assertIsNone(R.run_detail(adhoc)["routine_id"])
        R.run_op({"op": "clear", "routine_id": rid})
        self.assertEqual(R.runs(rid)["count"], 0)
        self.assertEqual(R.runs()["count"], 1)

    def test_names_are_one_command_bar_token(self):
        # review: 'Fechamento diario' could not be addressed by RTN RUN <name>; an all-digit name could not be found
        for bad in ("Fechamento diario", "2024", "RUN", "hist", "diário", "a/b", "x" * 61):
            with self.assertRaises(R.RoutineError, msg=bad):
                R.op({"op": "save", "name": bad, "script": "X"})
        rid = R.op({"op": "save", "name": "Fech_2024-v2", "script": "X"})["routine"]["id"]
        self.assertEqual(R.find("FECH_2024-V2")["id"], rid)
        self.assertEqual(R.find(rid)["id"], rid)
        # a numeric-looking ref that is no id falls back to the name lookup (and fails cleanly)
        with self.assertRaises(LookupError):
            R.find("999")

    def test_history_total_follows_the_filter(self):
        # review: runs(routine_id) returned the whole history's total
        a = R.op({"op": "save", "name": "a", "script": "X"})["routine"]["id"]
        b = R.op({"op": "save", "name": "b", "script": "X"})["routine"]["id"]
        R.run_op({"op": "start", "routine_id": a})
        self.assertEqual((R.runs(b)["count"], R.runs(b)["total"]), (0, 0))
        self.assertEqual(R.runs(a)["total"], 1)
        self.assertEqual(R.runs()["total"], 1)

    def test_deleted_routine(self):
        # review: start with a deleted routine id raised (the UI then said "worker unavailable"); save kept failing
        rid = R.op({"op": "save", "name": "gone", "script": "X"})["routine"]["id"]
        R.op({"op": "delete", "id": rid})
        run = R.run_op({"op": "start", "routine_id": rid, "name": "gone", "script": "X"})["id"]
        d = R.run_detail(run)
        self.assertEqual((d["routine_id"], d["routine_name"], d["script"]), (None, "gone", "X"))
        with self.assertRaises(LookupError):
            R.run_op({"op": "start", "routine_id": rid})  # no script to record: still an error
        with self.assertRaisesRegex(LookupError, "save it as a new one"):
            R.op({"op": "save", "id": rid, "name": "gone", "script": "X"})
        # an unsaved script's label is one clean line
        run = R.run_op({"op": "start", "name": "a\r\n=HYPERLINK(1)", "script": "X"})["id"]
        self.assertEqual(R.run_detail(run)["routine_name"], "a =HYPERLINK(1)")

    def test_stale_running_run_shows_abandoned(self):
        conn = R._db()
        with conn:
            rid = conn.execute("INSERT INTO routine_run(routine_name, status, started_at) VALUES ('x', 'running', "
                               "'2020-01-01T00:00:00+00:00')").lastrowid
        self.assertEqual(R.run_detail(rid)["status"], "abandoned")

    def test_prune(self):
        old = R.MAX_RUNS
        R.MAX_RUNS = 3
        try:
            ids = [R.run_op({"op": "start", "script": "X"})["id"] for _ in range(5)]
        finally:
            R.MAX_RUNS = old
        left = [r["id"] for r in store.rows("SELECT id FROM routine_run ORDER BY id")]
        self.assertEqual(left, ids[-3:])

    def test_routes(self):
        R.op({"op": "save", "name": "r2", "script": "X"})
        self.assertEqual(R.h_list({})["count"], 1)
        self.assertIn("HOJE", R.h_list({})["dates"])
        patterns = [p for p, _ in R.ROUTES_GET]
        self.assertEqual(patterns, [r"^/api/rtn$", r"^/api/rtn/runs$", r"^/api/rtn/runs/(\d+)$", r"^/api/rtn/(\d+)$"])
        for _, h in R.ROUTES_GET:
            self.assertTrue(h.__doc__)
        json.dumps(R.h_list({}))  # serialisable

    def test_bad_bodies(self):
        for body in (None, [], {"op": "nope"}, {"op": "save", "name": "", "script": "X"},
                     {"op": "save", "name": "a", "script": 3}, {"op": "check", "script": "X", "lists": []}):
            with self.assertRaises(ValueError):
                R.op(body)


if __name__ == "__main__":
    unittest.main()
