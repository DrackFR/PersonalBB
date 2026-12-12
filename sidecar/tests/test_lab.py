from _isolation import TMP as _TMP  # noqa: F401  (must come first: pins state/data dirs to a temp folder)

"""LAB (lab.py, lab_core.py, lab_apps.py, pql frozen universes): the store and its actions, and the acceptance
criteria of LAB 01, 02, 03, 06, 08 and 25 with hand-computed values. No network and no model call."""

from contextlib import closing
from copy import deepcopy
from datetime import date, datetime, timezone
import json
import math
import sys
import unittest
import zlib
from pathlib import Path
from unittest.mock import patch

from personalbb_worker import config, lab, lab_apps, lab_core as core

LIB = Path(lab.__file__).resolve().parent / "pbq" / "lib"
if str(LIB) not in sys.path:
    sys.path.insert(0, str(LIB))

import pql  # noqa: E402

try:
    import pandas  # noqa: F401
    HAVE_PANDAS = True
except ImportError:
    HAVE_PANDAS = False


def example(tool):
    return deepcopy(lab.catalog()[tool]["example"])


def call(action, tool=None, **kw):
    """One request the way the route gets it: JSON in, JSON out."""
    body = dict(action=action, **({"tool": tool} if tool else {}), **kw)
    return json.loads(json.dumps(lab.handle(json.loads(json.dumps(body))), allow_nan=False))


class Base(unittest.TestCase):
    def setUp(self):
        self.assertNotIn("\\Local\\PersonalBB\\", str(config.STATE_DIR))  # never the installed app's folder
        (config.STATE_DIR / lab.OWN_DATABASE).unlink(missing_ok=True)


class Store(Base):
    def test_catalogue_has_the_28_tools_and_every_example_runs(self):
        items = call("catalog")["items"]
        self.assertEqual([t["id"] for t in items], [f"{i:02d}" for i in range(1, 29)])
        self.assertEqual(lab.h_catalog({}), lab.dispatch({"action": "catalog"}))
        for t in items:
            with self.subTest(tool=t["id"]):
                self.assertTrue(t["title"].strip() and t["description"].strip())
                self.assertIsInstance(t["example"], dict)
                if t["id"] != "03":  # 03 always records: covered below
                    out = call("run", t["id"], input=t["example"])
                    self.assertEqual(set(out), {"result"})
        self.assertEqual(call("history", "01")["items"], [])  # nothing was stored by plain runs

    def test_save_open_history_and_flags(self):
        p = example("08")
        a = call("run", "08", input=p, save=True, project="  Trimestre  ", synthetic=True)
        b = call("run", "08", input=p, save=True, project="Trimestre")
        self.assertEqual((a["version"]["project"], a["version"]["kind"], a["version"]["synthetic"]), ("Trimestre", "run", 1))
        self.assertEqual(b["version"]["synthetic"], 0)
        self.assertEqual(a["version"]["code_sha"], lab.code_sha())
        self.assertEqual((a["version"]["input_sha"], a["version"]["result_sha"]),
                         (b["version"]["input_sha"], b["version"]["result_sha"]))  # same content, stored once
        self.assertEqual(b["counts"], {"run": 2})
        got = call("open", "08", id=a["version"]["id"])
        self.assertEqual((got["input"], got["result"]), (p, a["result"]))
        self.assertEqual([r["id"] for r in call("history", "08")["items"]], [b["version"]["id"], a["version"]["id"]])
        self.assertEqual([r["id"] for r in call("history", "08", before=b["version"]["id"])["items"]], [a["version"]["id"]])
        with self.assertRaisesRegex(ValueError, "inexistente"):
            call("open", "02", id=a["version"]["id"])  # a version belongs to its tool

    def test_a_changed_blob_is_refused(self):
        v = call("run", "08", input=example("08"), save=True)["version"]
        with closing(lab.connect()) as db, db:
            db.execute("UPDATE lab_blob SET data=? WHERE hash=?", (zlib.compress(b'{"n":99}'), v["result_sha"]))
        with self.assertRaisesRegex(ValueError, "corrompido"):
            call("open", "08", id=v["id"])

    def test_uploaded_pdf_bytes_are_not_kept(self):
        with closing(lab.connect()) as db, db:
            v = lab.save(db, "28", "P", "run", {"pdf_base64": "QUJD", "x": 1}, {"ok": 1})
            got = lab.read(db, v["id"], "28")["input"]
        self.assertNotIn("pdf_base64", got)
        self.assertEqual(len(got["pdf_upload_sha"]), 64)

    def test_the_code_hash_is_the_labs_own_code(self):
        from personalbb_worker import manifest
        self.assertNotEqual(lab.code_sha(), manifest.code_sha256())
        self.assertEqual(lab.code_sha(), lab.code_sha())

    def test_bad_requests_are_value_errors(self):
        for body in (None, [], {"action": "run", "tool": "01", "input": {}}, {"action": "run", "tool": "99", "input": {}},
                     {"action": "run", "tool": "01", "input": []}, {"action": "nope", "tool": "01"}, {},
                     {"action": "run", "tool": "08", "input": example("08"), "save": True, "project": "x" * 101},
                     {"action": "open", "tool": "08", "id": "abc"}, {"action": "holdout", "tool": "08", "id": 1}):
            with self.subTest(body=str(body)[:60]), self.assertRaises(ValueError):
                lab.handle(body)

    def test_a_non_finite_result_is_refused_in_plain_words(self):
        tools = lab.catalog()
        with patch.object(lab, "catalog", return_value={**tools, "08": {**tools["08"], "run": lambda p: {"x": math.nan}}}), \
                self.assertRaisesRegex(ValueError, "não finito"):
            lab.handle({"action": "run", "tool": "08", "input": {}})


class Universe(Base):
    """LAB 01: the basket of a date. Nothing published or starting later may change it."""
    ROWS = [dict(instrument="A", ticker="AAAA3", start="2021-01-01", end="", published="2020-12-31", weight=.4, source="S"),
            dict(instrument="B", ticker="BBBB4", start="2021-01-01", end="2024-08-01", published="2020-12-31", weight=.6, source="S")]

    def run_(self, rows, date="2024-06-28", basis="custom"):
        return core.universe(dict(index="ibov", date=date, basis=basis, members=deepcopy(rows)))

    def test_later_information_does_not_change_the_basket(self):
        base = self.run_(self.ROWS)
        later = self.ROWS + [
            dict(instrument="C", ticker="CCCC3", start="2024-07-01", end="", published="2024-06-01", weight=.1, source="S"),  # starts later
            dict(instrument="D", ticker="DDDD3", start="2024-01-01", end="", published="2024-06-29", weight=.1, source="S"),  # published later
            dict(instrument="B", ticker="BBBB4", start="2021-01-01", end="2024-03-01", published="2024-07-15", weight=.6, source="S"),  # later restatement
            dict(instrument="A", ticker="ZZZZ3", start="2024-09-01", end="", published="2024-08-20", weight=.4, source="S")]  # later ticker change
        self.assertEqual(self.run_(later)["fingerprint"], base["fingerprint"])
        self.assertEqual([r["ticker"] for r in base["rows"]], ["AAAA3", "BBBB4"])
        self.assertEqual((base["count"], base["weight"], base["index"]), (2, 1.0, "IBOV"))

    def test_exits_ticker_changes_and_removals(self):
        after = self.run_(self.ROWS, date="2024-08-01")  # end is exclusive
        self.assertEqual([r["ticker"] for r in after["rows"]], ["AAAA3"])
        renamed = self.ROWS + [dict(instrument="A", ticker="NOVO3", start="2023-05-02", end="", published="2023-04-20", weight=.4, source="S")]
        self.assertEqual([r["ticker"] for r in self.run_(renamed)["rows"]], ["BBBB4", "NOVO3"])
        self.assertEqual([r["ticker"] for r in self.run_(renamed, date="2023-05-01")["rows"]], ["AAAA3", "BBBB4"])
        gone = self.ROWS + [dict(instrument="A", ticker="AAAA3", start="2024-02-01", published="2024-01-15", status="removed", weight=None, source="S")]
        self.assertEqual([r["ticker"] for r in self.run_(gone)["rows"]], ["BBBB4"])

    def test_no_basket_is_unavailable_never_todays(self):
        with self.assertRaisesRegex(ValueError, "indisponível"):
            self.run_(self.ROWS, date="2020-06-30")

    def test_official_needs_the_whole_file_and_other_bases_get_another_name(self):
        self.assertEqual(self.run_(self.ROWS, basis="official")["name"], "IBOV")
        self.assertEqual(self.run_(self.ROWS, basis="custom")["name"], "IBOV · personalizado")
        self.assertEqual(self.run_(self.ROWS, basis="reconstructed")["name"], "IBOV · reconstruído por liquidez")
        with self.assertRaisesRegex(ValueError, "oficial"):
            self.run_([dict(self.ROWS[0], weight=.4), dict(self.ROWS[1], weight=.5)], basis="official")
        with self.assertRaisesRegex(ValueError, "oficial"):
            self.run_([dict(self.ROWS[0], weight=None), self.ROWS[1]], basis="official")
        with self.assertRaises(ValueError):
            self.run_(self.ROWS, basis="atual")

    def test_conflicts_are_refused(self):
        with self.assertRaisesRegex(ValueError, "Conflito"):
            self.run_(self.ROWS + [dict(self.ROWS[0], weight=.5)])
        with self.assertRaisesRegex(ValueError, "dois instrumentos"):
            self.run_(self.ROWS + [dict(instrument="X", ticker="AAAA3", start="2022-01-01", end="", published="2021-12-01", weight=0, source="S")])


def obs(ticker, source, value, observed, captured, unit="BRL", published=None, period="2024-06-28", adjustment="raw"):
    return dict(ticker=ticker, field="px_last", period=period, value=value, unit=unit, adjustment=adjustment, source=source,
                observed=observed and f"2024-06-28T{observed}:00Z", published=published and f"2024-06-28T{published}:00Z",
                captured=f"2024-06-28T{captured}:00Z")


class Audit(Base):
    """LAB 02: what each number can be used for at the cutoff, with a different diagnostic per problem."""

    def run_(self, rows, **kw):
        return core.audit(dict(cutoff="2024-06-28T20:00:00Z", max_age_seconds=900, tolerance=.05, observations=rows, **kw))

    def test_late_source_unit_mismatch_and_later_revision_are_three_diagnostics(self):
        rows = [obs("LATE3", "A", 20, "18:00", "18:06", published="18:03"),                      # two hours old at the cutoff
                obs("UNIT3", "A", 10, "19:55", "19:57", published="19:56"),
                obs("UNIT3", "B", 10, "19:55", "19:57", published="19:56", unit="USD"),           # same number, another unit
                obs("REVI3", "A", 30, "19:55", "19:57", published="19:56"),
                obs("REVI3", "A", 31, "19:55", "20:30", published="20:29")]                       # revised after the cutoff
        out = self.run_(rows)
        by = {(r["ticker"], r["source"]): r for r in out["rows"]}
        late, unit, revised = by["LATE3", "A"], by["UNIT3", "B"], by["REVI3", "A"]
        self.assertEqual(late["diagnostics"], "fonte atrasada")
        self.assertEqual(unit["diagnostics"], "unidade ou ajuste incompatível")
        self.assertEqual(revised["diagnostics"], "revisão posterior ao corte, não usada")
        self.assertEqual((late["readable"], late["historical"], late["intraday"], late["age_seconds"]), (True, True, False, 7200.0))
        self.assertEqual((unit["historical"], unit["intraday"], by["UNIT3", "A"]["historical"]), (False, False, False))
        self.assertEqual((revised["value"], revised["later_versions"], revised["historical"], revised["intraday"]), (30.0, 1, True, True))
        self.assertEqual((out["count"], out["after_cutoff"], out["unknown_at_cutoff"]), (4, 1, 0))

    def test_what_arrives_after_the_cutoff_never_changes_the_fingerprint(self):
        rows = [obs("AAAA3", "A", 30, "19:55", "19:57", published="19:56")]
        base = self.run_(rows)
        more = self.run_(rows + [obs("AAAA3", "A", 99, "19:55", "21:00", published="20:59"),
                                 obs("NOVO3", "A", 5, "20:10", "20:12", published="20:11"),
                                 obs("AAAA3", "A", 7, None, "23:00", period="2024-07-01")])
        self.assertEqual(more["fingerprint"], base["fingerprint"])
        self.assertEqual((more["count"], more["after_cutoff"], more["unknown_at_cutoff"], more["future_periods"]), (1, 2, 1, 1))
        self.assertEqual(more["rows"][0]["value"], 30.0)

    def test_revision_before_the_cutoff_keeps_the_previous_value(self):
        out = self.run_([obs("AAAA3", "A", 30, "19:50", "19:52", published="19:51"),
                         obs("AAAA3", "A", 30.5, "19:55", "19:57", published="19:56")])
        r = out["rows"][0]
        self.assertEqual((r["value"], r["previous"], r["revised"], r["diagnostics"]), (30.5, 30.0, True, "valor revisado antes do corte"))
        self.assertTrue(r["historical"] and r["intraday"])

    def test_sources_that_disagree_and_missing_clocks(self):
        out = self.run_([obs("AAAA3", "A", 30, "19:55", "19:57", published="19:56"),
                         obs("AAAA3", "B", 30.2, "19:55", "19:57", published="19:56"),
                         obs("BBBB3", "A", 10, None, "19:57")])
        by = {(r["ticker"], r["source"]): r for r in out["rows"]}
        self.assertEqual(by["AAAA3", "A"]["diagnostics"], "divergência entre fontes")
        self.assertFalse(by["AAAA3", "B"]["historical"])
        self.assertEqual(by["BBBB3", "A"]["diagnostics"], "apenas primeira captura conhecida · sem relógio de mercado")
        self.assertEqual((by["BBBB3", "A"]["historical"], by["BBBB3", "A"]["intraday"]), (True, False))
        self.assertTrue(self.run_([obs("AAAA3", "A", 30, "19:55", "19:57", published="19:56"),
                                   obs("AAAA3", "B", 30.2, "19:55", "19:57", published="19:56")], )["rows"][0]["diagnostics"])
        within = core.audit(dict(cutoff="2024-06-28T20:00:00Z", tolerance=.25, observations=[
            obs("AAAA3", "A", 30, "19:55", "19:57", published="19:56"), obs("AAAA3", "B", 30.2, "19:55", "19:57", published="19:56")]))
        self.assertEqual({r["diagnostics"] for r in within["rows"]}, {"OK"})

    def test_impossible_clocks_are_refused(self):
        for bad in (obs("AAAA3", "A", 30, "19:55", "19:50", published="19:56"),      # captured before it was published
                    obs("AAAA3", "A", 30, "19:59", "19:57", published="19:56"),      # observed after it was captured
                    dict(obs("AAAA3", "A", 30, "19:55", "19:57"), captured="2024-06-28T19:57:00")):  # no time zone
            with self.subTest(bad=bad["captured"]), self.assertRaises(ValueError):
                self.run_([bad])
        with self.assertRaisesRegex(ValueError, "conflitantes"):
            self.run_([obs("AAAA3", "A", 30, "19:55", "19:57", published="19:56"), obs("AAAA3", "A", 31, "19:55", "19:57", published="19:56")])


class Experiments(Base):
    """LAB 03: one family per project, every attempt and every opening of the reserved sample on the record."""

    def test_development_result_by_hand_and_twice_the_same(self):
        p = example("03")
        a, b = call("run", "03", input=p, project="Momento"), call("run", "03", input=p, project="Momento")
        self.assertEqual(a["result"], b["result"])
        r = a["result"]
        gross = [.03, -.04, .01, .02, -.01, .03]  # the six months before holdout_from; 8 bps on a turnover of .3 each
        self.assertEqual((r["partition"], r["n"]), ("development", 6))
        self.assertAlmostEqual(r["mean_net"], sum(gross) / 6 - 8 / 10000 * .3, places=12)
        lo, hi = r["interval_95"]
        self.assertTrue(min(gross) - .001 <= lo <= r["mean_net"] <= hi <= max(gross))
        self.assertEqual(b["counts"], {"run": 2})  # a plain run of LAB 03 is recorded too
        self.assertEqual(call("run", "03", input=dict(p, seed=7), project="Momento")["counts"], {"run": 3})

    def test_the_reserved_sample_does_not_leak_into_development(self):
        p = example("03")
        other = deepcopy(p)
        for r in other["returns"][6:]:
            r["gross"] = 9.0
        self.assertEqual(core.experiment(p), core.experiment(other))
        with self.assertRaisesRegex(ValueError, "congelada"):
            call("run", "03", input=dict(p, partition="holdout"))

    def test_each_opening_is_recorded_under_the_frozen_attempt(self):
        p = example("03")
        frozen = call("run", "03", input=p, project="Momento", synthetic=True)
        first = call("holdout", "03", id=frozen["version"]["id"], project="outro nome")
        second = call("holdout", "03", id=frozen["version"]["id"])
        self.assertEqual((first["result"]["partition"], first["result"]["n"]), ("holdout", 6))
        self.assertAlmostEqual(first["result"]["mean_net"], sum([.01, -.02, .05, -.03, .01, .02]) / 6 - .00024, places=12)
        v = first["version"]
        self.assertEqual((v["kind"], v["parent"], v["project"], v["synthetic"]), ("holdout", frozen["version"]["id"], "Momento", 1))
        self.assertEqual(second["counts"], {"run": 1, "holdout": 2})
        self.assertEqual(first["result"], second["result"])
        with self.assertRaisesRegex(ValueError, "Congele novamente"):
            call("holdout", "03", id=v["id"])  # an opening is not an attempt
        with patch.object(lab, "code_sha", return_value="0" * 64), self.assertRaisesRegex(ValueError, "Congele novamente"):
            call("holdout", "03", id=frozen["version"]["id"])

    def test_notebook_and_terminal_share_the_family(self):
        class Local:
            timeout = 5

            def post(self, path, body, timeout=None):
                assert path == "/api/lab"
                return json.loads(json.dumps(lab.handle(json.loads(json.dumps(body)))))

        call("run", "03", input=example("03"), project="Momento")
        svc = pql.Service(transport=Local())
        out = svc.lab("03", example("03"), project="Momento")
        self.assertEqual(out["counts"], {"run": 2})
        self.assertEqual(call("open", "03", id=out["version"]["id"])["input"]["origin"], "PBQuant")
        self.assertEqual(svc.open_holdout(out["version"]["id"])["counts"], {"run": 2, "holdout": 1})

    def test_short_samples_and_bad_inputs(self):
        p = example("03")
        short = core.experiment(dict(p, returns=p["returns"][:3]))
        self.assertIsNone(short["interval_95"])
        self.assertIn("Poucas", short["note"])
        for bad in (dict(p, returns=p["returns"] + [p["returns"][0]]), dict(p, bps=-1), dict(p, block=0), dict(p, rule=" "),
                    dict(p, holdout_from="2020-01-01")):
            with self.subTest(bad=str(bad)[:40]), self.assertRaises(ValueError):
                core.experiment(bad)


class Blind(Base):
    """LAB 06: a case without its future, the answer scored against the outcome, the error classed and rescheduled."""

    def test_case_hides_what_comes_after_the_cut(self):
        p = example("06")
        p["documents"].append(dict(published="2024-03-15", text="Resultado acima do esperado."))
        out = core.study(p)
        self.assertEqual([r["date"] for r in out["series"]], ["2024-01-01", "2024-02-01", "2024-03-01"])
        self.assertEqual([d["date"] for d in out["documents"]], ["2024-02-12"])
        self.assertNotIn("99", json.dumps(out))

    def test_draw_answer_review(self):
        with self.assertRaisesRegex(ValueError, "Sem casos"):
            call("draw", "06")
        with self.assertRaisesRegex(ValueError, "futuras"):
            call("run", "06", input=dict(example("06"), date="2024-04-01"), save=True)  # no outcome to reveal
        case = call("run", "06", input=example("06"), save=True, project="Varejo")
        card = call("draw", "06")
        self.assertEqual(set(card), {"id", "result"})  # neither project nor title
        self.assertEqual(card["id"], case["version"]["id"])
        self.assertNotIn("99", json.dumps(card))
        answer = dict(probability=.8, thesis="Volume cresce", counter="Margem cai", invalidation="Queda de 5%")
        shown = call("reveal", "06", id=card["id"], answer=answer)
        r = shown["result"]  # 104 on the cut, 99 next: not higher; (0.8 - 0)^2
        self.assertEqual((r["outcome"], r["actual"], r["higher"], r["attempts"]), ("2024-04-01", 99.0, 0, 1))
        self.assertAlmostEqual(r["brier"], .64)
        self.assertAlmostEqual(r["mean_brier"], .64)
        again = call("reveal", "06", id=card["id"], answer=dict(answer, probability=.2))["result"]
        self.assertAlmostEqual(again["mean_brier"], (.64 + .04) / 2)
        with self.assertRaises(ValueError):
            call("reveal", "06", id=card["id"], answer=dict(answer, probability=1.2))
        with self.assertRaises(ValueError):
            call("reveal", "06", id=card["id"], answer=dict(answer, counter=""))
        with self.assertRaisesRegex(ValueError, "classificação"):
            call("review", "06", id=shown["version"]["id"], issue="sorte grande")
        with self.assertRaisesRegex(ValueError, "Etapa"):
            call("review", "06", id=card["id"], issue="modelo")  # a case is not an answer
        done = call("review", "06", id=shown["version"]["id"], issue="modelo")
        days = (datetime.fromisoformat(done["result"]["next_review"]) - datetime.now(timezone.utc)).total_seconds() / 86400
        self.assertTrue(1.9 < days <= 2.0)
        self.assertEqual(done["version"]["parent"], card["id"])
        with self.assertRaisesRegex(ValueError, "Sem casos"):
            call("draw", "06")  # rescheduled: not due yet
        right = call("review", "06", id=shown["version"]["id"], issue="acerto")
        days = (datetime.fromisoformat(right["result"]["next_review"]) - datetime.now(timezone.utc)).total_seconds() / 86400
        self.assertTrue(13.9 < days <= 14.0)


class Calibration(Base):
    """LAB 08: Brier for the event, coverage for the interval, the first forecast kept when the view changes."""

    def test_scores_by_hand(self):
        p = example("08")
        r = core.calibration(p)
        s = r["scores"][0]  # 106 > 100: the event happened; 0.65 said so
        self.assertEqual((r["n"], r["pending"], s["hit"], s["covered"], s["versions"]), (1, 0, 1, True, 1))
        self.assertAlmostEqual(r["brier"], .35 ** 2)
        self.assertAlmostEqual(s["baseline_brier"], .25)
        self.assertAlmostEqual(r["paired_brier_gain"], .25 - .35 ** 2)
        self.assertEqual((r["coverage"], r["paired_n"]), (1.0, 1))
        self.assertEqual(r["calibration"], [dict(bin="60–70%", n=1, confidence=.65, frequency=1.0)])

    def test_a_revision_keeps_the_first_forecast(self):
        p = example("08")
        p["forecasts"].append(dict(p["forecasts"][0], issued="2024-04-20T15:00:00Z", probability=.9, low=107, high=120,
                                   reason="Prévia operacional"))
        p["forecasts"].append(dict(event="Empresa B · 1T", issued="2024-04-01T15:00:00Z", due="2024-05-10T14:00:00Z",
                                   probability=.3, low=1, high=2, threshold=1.5, baseline="", reason="Custo"))
        r = core.calibration(p)
        s = r["scores"][0]
        self.assertEqual((r["n"], r["pending"], s["versions"], s["covered"]), (1, 1, 2, False))  # 106 is below the new interval
        self.assertAlmostEqual(s["brier"], .01)
        self.assertAlmostEqual(s["first_probability"], .65)
        self.assertAlmostEqual(r["first_brier"], .35 ** 2)
        self.assertEqual(r["coverage"], 0.0)

    def test_rules_cannot_move(self):
        p = example("08")
        f = p["forecasts"][0]
        for extra in (dict(f, issued="2024-05-02T16:00:00Z"),                       # after its own deadline
                      dict(f, issued="2024-04-10T15:00:00Z", threshold=90),         # the resolution rule changed
                      dict(f, issued="2024-04-10T15:00:00Z", probability=1.5),
                      dict(f, issued="2024-04-10T15:00:00Z", low=130)):
            with self.subTest(extra=str(extra)[60:120]), self.assertRaises(ValueError):
                core.calibration(dict(p, forecasts=[f, extra]))
        late = dict(p, outcomes=[dict(p["outcomes"][0], published="2024-03-30T15:00:00Z")])
        with self.assertRaisesRegex(ValueError, "divulgação"):
            core.calibration(late)  # the forecast came after the number was out
        with self.assertRaisesRegex(ValueError, "primeira publicação"):
            core.calibration(dict(p, outcomes=p["outcomes"] * 2))


class Panels(Base):
    """LAB 25: only catalogue fields, tests on known inputs, nothing published without the checked fingerprint."""

    def test_draft_tests_use_known_inputs(self):
        out = lab_apps.draft(dict(title="Preço", ticker="PETR4", fields=["close", "volume", "volatility", "dividend"], chart=True))
        self.assertEqual([(t["id"], t["expected"], t["actual"], t["passed"]) for t in out["tests"]],
                         [("close", 90.25, 90.25, True), ("volume", 3200, 3200, True), ("volatility", 14.75, 14.75, True),
                          ("dividend", 1.4, 1.4, True)])
        self.assertEqual(out["fingerprint"], core.digest(out["spec"]))
        for bad in (dict(fields=["pe_ratio"]), dict(fields=[]), dict(fields=["close", "close"]), dict(fields="close"), dict(title=" ")):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                lab_apps.draft(dict(dict(title="Preço", ticker="PETR4", fields=["close"], chart=False), **bad))

    def test_the_model_is_called_only_with_consent_and_cannot_add_numbers(self):
        from personalbb_worker import ai
        with patch.object(ai, "call", side_effect=AssertionError("no model call")):
            with self.assertRaisesRegex(ValueError, "Confirme"):
                lab.handle(dict(action="generate", tool="25", prompt="preço de PETR4"))
            with self.assertRaises(ValueError):
                lab.handle(dict(action="generate", tool="25", prompt=" ", consent=True))
            with self.assertRaises(ValueError):
                lab.handle(dict(action="generate", tool="25", prompt="x", consent=True, image="bm90IGFuIGltYWdl"))
        for answer in ({"title": "T", "ticker": "PETR4", "fields": ["close"], "chart": False, "value": 42},
                       {"unsupported": "sem fluxo de caixa"}, {"title": "T", "ticker": "PETR4", "fields": ["lucro"], "chart": False}):
            msg = {"content": [{"type": "text", "text": json.dumps(answer)}], "model": "m", "_cost": .001}
            with self.subTest(answer=str(answer)[:40]), patch.object(ai, "call", return_value=msg), \
                    patch.object(ai, "cheapest_model", return_value="m"), self.assertRaises(ValueError):
                lab.handle(dict(action="generate", tool="25", prompt="painel de PETR4", consent=True))

    def test_publish_needs_the_checked_fingerprint_and_a_confirmation(self):
        from personalbb_worker import aipanels
        ready = dict(ready=True, fingerprint="f" * 64, spec={"title": "T"}, issues=[])
        body = dict(action="publish", tool="25", input=example("25"))
        with patch.object(lab_apps, "check", return_value=ready), patch.object(aipanels, "save", return_value={"id": "abc"}) as save:
            for extra in ({}, {"confirm": True}, {"confirm": True, "fingerprint": "0" * 64}, {"confirm": "yes", "fingerprint": "f" * 64}):
                with self.subTest(extra=extra), self.assertRaisesRegex(ValueError, "Valide"):
                    lab.handle({**body, **extra})
            save.assert_not_called()
            self.assertEqual(lab.handle({**body, "confirm": True, "fingerprint": "f" * 64}), {"id": "abc"})
            save.assert_called_once_with({"spec": {"title": "T"}})
        with patch.object(lab_apps, "check", return_value=dict(ready, ready=False)), patch.object(aipanels, "save") as save:
            with self.assertRaisesRegex(ValueError, "Valide"):
                lab.handle({**body, "confirm": True, "fingerprint": "f" * 64})
            save.assert_not_called()


class Frozen(Base):
    """pql: members(..., asof=) reads the frozen LAB 01 basket and the audited LAB 02 values, never today's routes."""

    class Local:
        timeout = 5

        def __init__(self):
            self.gets = []

        def get(self, path, query=None, timeout=None):
            self.gets.append(path)
            if path == "/api/members/IBOV":
                return {"rows": [{"ticker": "HOJE3", "weight": 1.0}]}
            raise AssertionError(f"current data asked for a frozen universe: {path}")

        def post(self, path, body, timeout=None):
            try:
                return json.loads(json.dumps(lab.handle(json.loads(json.dumps(body)))))
            except ValueError as e:
                raise pql.PQLError(str(e), 400, path, {"error": str(e)}) from None

    def setUp(self):
        super().setUp()
        members = [dict(instrument="A", ticker="AAAA3", start="2021-01-01", end="", published="2020-12-31", weight=.4, source="S"),
                   dict(instrument="B", ticker="BBBB4", start="2021-01-01", end="2024-08-01", published="2020-12-31", weight=.6, source="S")]
        self.u = call("run", "01", save=True, input=dict(index="IBOV", date="2024-06-28", basis="custom", members=members))["version"]["id"]
        rows = [obs("AAAA3", "A", 30, "19:55", "19:57", published="19:56"), obs("BBBB4", "A", 12, "19:55", "19:57", published="19:56"),
                obs("BBBB4", "B", 15, "19:55", "19:57", published="19:56")]  # two sources disagree on BBBB4
        self.o = call("run", "02", save=True, input=dict(cutoff="2024-06-28T20:00:00Z", observations=rows))["version"]["id"]
        self.t = self.Local()
        self.pq = pql.Service(transport=self.t)

    def test_snapshot_rules(self):
        snap = call("snapshot", index="IBOV", asof="2024-06-28", basis="custom", version=self.u, observations=self.o)
        self.assertEqual(([r["ticker"] for r in snap["rows"]], snap["name"], len(snap["observations"])),
                         (["AAAA3", "BBBB4"], "IBOV · personalizado", 3))
        for bad in (dict(basis="official"), dict(asof="2024-06-27", basis="custom", version=self.u), dict(basis="official", version=self.u),
                    dict(index="SMLL", basis="custom", version=self.u), dict(basis="custom", version=self.o), dict(basis="custom")):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                call("snapshot", **{"index": "IBOV", "asof": "2024-06-28", **bad})
        late = call("run", "02", save=True, input=dict(cutoff="2024-06-30T20:00:00Z", observations=[
            dict(obs("AAAA3", "A", 30, None, "19:57"), captured="2024-06-30T19:57:00Z")]))["version"]["id"]
        with self.assertRaisesRegex(ValueError, "posterior"):
            call("snapshot", index="IBOV", asof="2024-06-28", basis="custom", version=self.u, observations=late)

    def test_query_reads_only_the_frozen_data(self):
        d = self.pq.data
        u = self.pq.univ.members("IBOV", asof="2024-06-28", basis="custom", version=self.u, observations=self.o)
        res = self.pq.execute(pql.Request(u, [d.index_weight(), d.px_last()]), date(2026, 12, 2))
        self.assertEqual(self.t.gets, [])
        weight, price = res
        self.assertEqual({r["ID"]: r[weight.name] for r in weight.rows()}, {"AAAA3": .4, "BBBB4": .6})
        self.assertEqual({r["ID"]: r[price.name] for r in price.rows()}, {"AAAA3": 30.0})
        self.assertIn("BBBB4", price.errors)  # sources disagree: no silent pick

    @unittest.skipUnless(HAVE_PANDAS, "filter conditions need pandas")
    def test_filter_condition_reads_the_frozen_values_too(self):
        d = self.pq.data
        u = self.pq.univ.members("IBOV", asof="2024-06-28", basis="custom", version=self.u, observations=self.o)
        kept = self.pq.execute(pql.Request(u.filter(d.px_last() > 20), [d.index_weight()]))
        self.assertEqual([r["ID"] for r in kept[0].rows()], ["AAAA3"])
        self.assertEqual(self.t.gets, [])

    def test_frozen_and_current_universes_do_not_mix(self):
        u = self.pq.univ.members("IBOV", asof="2024-06-28", basis="custom", version=self.u)
        with self.assertRaisesRegex(pql.PQLError, "mix"):
            self.pq.execute(pql.Request(u | self.pq.univ.members("IBOV"), [self.pq.data.index_weight()]))
        with self.assertRaises(pql.PQLError):
            self.pq.univ.members("IBOV", basis="custom")  # historical options need asof
        with self.assertRaises(pql.PQLError):
            self.pq.execute(pql.Request(u, [self.pq.data.px_last(dates=pql.dates.DateRange("-5d", "5d"))]))  # ends after the snapshot
        with self.assertRaises(pql.PQLError):
            self.pq.execute(pql.Request(self.pq.univ.members("IBOV", asof="2024-06-28"), [self.pq.data.index_weight()]))  # official needs a version


if __name__ == "__main__":
    unittest.main()
