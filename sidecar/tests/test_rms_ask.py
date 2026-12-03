"""RMS-5: the thesis pack for ASK (rmsask.py), its checks, prompts and built-in workflows. Offline: prices, consensus,
earnings and news are stand-ins."""

from _isolation import TMP as _TMP  # noqa: F401

import unittest
from unittest import mock

from personalbb_worker import ai, aiworkflows as wf, rms, rmsask  # noqa: F401


# Saving a note freezes a data snapshot of its tickers (rms.FREEZE_ON_SAVE), which reads the live price path: off here,
# so these tests stay offline.
_freeze = None


def setUpModule():
    global _freeze
    _freeze, rms.FREEZE_ON_SAVE = rms.FREEZE_ON_SAVE, False


def tearDownModule():
    rms.FREEZE_ON_SAVE = _freeze

TODAY = "2026-12-03"


def prices(t):
    base = 1000 if t.startswith("^") else 100
    return {"sources": ["test"], "bars": [
        {"date": "2026-05-01", "close": base * 0.8}, {"date": "2026-06-01", "close": base},
        {"date": "2026-09-03", "close": base * 1.1}, {"date": "2026-12-02", "close": base * 1.5 if not t.startswith("^") else base * 1.2}]}


def consensus(t):
    return {"target": {"mean": 170.0, "median": 168.0, "low": 120.0, "high": 200.0, "upside": 0.13},
            "rec": {"mean": 1.7, "n": 40, "buy": 35, "hold": 4, "sell": 1}, "trend": [], "periods": {},
            "actions": [], "source": "stub", "ingested_at": "2026-12-02"}


def earnings(t):
    return {"quarters": [{"period_end": "2026-10-31", "revenue": 50.0, "eps": 1.2}], "source": "stub", "asof": TODAY}


def news(t, months):
    return {"results": [{"title": "Old story", "published_at": "2026-01-01", "url": "http://x/0"},
                        {"title": "Fresh story", "published_at": "2026-11-20", "publisher": "Wire", "url": "http://x/1"}],
            "meta": {"source": "stubnews"}}


DEPS = {"consensus": consensus, "earnings": earnings, "news": news}


class PackTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.p = mock.patch.object(rms, "today", lambda: TODAY)
        cls.p.start()
        rms.field_set("RMSA", {rms.F_THESIS: "Old thesis text"}, as_of="2026-06-01", author="ana")
        rms.field_set("RMSA", {rms.F_THESIS: "AI demand compounds", rms.F_REC: "Buy", rms.F_TARGET: 140,
                               rms.F_BEAR: 90, rms.F_BULL: 200, rms.F_STAGE: "INVESTED",
                               rms.F_MODEL_DATE: "2026-05-01"}, as_of="2026-09-03", author="ana")
        rms.create_doc({"title": "Q3 note", "body": "# Q3\nStrong **quarter** here", "tickers": ["RMSA"],
                        "doc_date": "2026-11-25", "doc_type": "earnings"})
        c = rms.db()
        with c:
            c.execute("INSERT INTO rms_kpi (ticker,name,period,expected,actual,consensus,unit,created_at,updated_at) "
                      "VALUES ('RMSA','DC rev','Q3',10,12,11,'B','2026-11-25','2026-11-25')")

    @classmethod
    def tearDownClass(cls):
        cls.p.stop()

    def pack(self, t="RMSA", **kw):
        return rmsask.pack(t, 3, prices_fn=prices, deps=kw.get("deps", DEPS))

    def test_full_pack(self):
        d = self.pack()
        self.assertEqual(d["errors"], {})
        self.assertEqual(d["thesis"]["text"], "AI demand compounds")
        self.assertEqual(d["thesis"]["as_of"], "2026-09-03")
        self.assertEqual(d["thesis"]["n_versions"], 2)
        self.assertEqual(d["thesis"]["versions"][0]["as_of"], "2026-09-03")
        self.assertEqual(d["research"]["rec"]["value"], "Buy")
        self.assertEqual(d["research"]["bear_target"]["value"], 90)
        self.assertEqual(d["research"]["base_target"]["as_of"], "2026-09-03")
        pr = d["price"]
        self.assertEqual(pr["last"], 150.0)
        self.assertAlmostEqual(pr["since_thesis"]["chg"], 150 / 110 - 1)
        self.assertEqual(pr["index"]["ticker"], "^GSPC")
        self.assertIsNotNone(pr["relative_to_index"])
        self.assertEqual(d["consensus"]["target"]["mean"], 170.0)
        self.assertEqual(len(d["earnings"]["quarters"]), 1)
        self.assertEqual([n["title"] for n in d["news"]["items"]], ["Fresh story"])
        self.assertEqual(d["notes"]["items"][0]["title"], "Q3 note")
        self.assertLessEqual(len(d["notes"]["items"][0]["excerpt"]), 400)
        self.assertEqual(d["kpis"]["rows"][0]["name"], "DC rev")
        self.assertAlmostEqual(d["kpis"]["rows"][0]["surprise"], 0.2)
        ids = {c["id"]: c for c in d["checks"]}
        self.assertEqual(ids["price_vs_base"]["level"], "warn")  # 150 >= 140
        self.assertEqual(ids["price_vs_bear"]["level"], "ok")
        self.assertEqual(ids["stale_model"]["level"], "warn")
        self.assertEqual(ids["days_since_note"]["value"], 8)

    def test_rec_vs_return_mismatch(self):
        d = self.pack()  # Buy, base 140 < last 150 -> negative expected return
        c = {c["id"]: c for c in d["checks"]}["rec_vs_return"]
        self.assertEqual(c["level"], "alert")
        self.assertLess(c["value"], 0)

    def test_soft_errors_per_block(self):
        def boom(*a):
            raise RuntimeError("down")
        d = self.pack(deps={"consensus": boom, "earnings": boom, "news": news})
        self.assertIn("error", d["consensus"])
        self.assertIn("error", d["earnings"])
        self.assertEqual(set(d["errors"]), {"consensus", "earnings"})
        self.assertEqual(d["thesis"]["text"], "AI demand compounds")
        self.assertEqual(d["news"]["items"][0]["title"], "Fresh story")

    def test_no_prices_and_unknown_ticker(self):
        def noprices(t):
            return {"bars": []}
        d = rmsask.pack("ZZZZ", 3, prices_fn=noprices, deps=DEPS)
        self.assertIn("price", d["errors"])
        self.assertIsNone(d["thesis"]["text"])
        ids = {c["id"]: c for c in d["checks"]}
        self.assertEqual(ids["days_since_note"]["level"], "warn")
        self.assertNotIn("price_vs_base", ids)
        with self.assertRaises(ValueError):
            rmsask.pack("bad ticker!")

    def test_checks_logic(self):
        from datetime import date
        r = {"rec": {"value": "Sell"}, "base_target": {"value": 150}, "bear_target": {"value": 80},
             "bull_target": None, "model_date": None}
        out = {c["id"]: c for c in rmsask.checks(r, {"last": 70}, {"items": []}, date(2026, 12, 3))}
        self.assertEqual(out["price_vs_bear"]["level"], "alert")
        self.assertEqual(out["rec_vs_return"]["level"], "warn")  # Sell with +114% expected
        self.assertEqual(out["stale_model"]["level"], "info")
        self.assertEqual(out["days_since_note"]["level"], "warn")

    def test_route_docstrings_and_shape(self):
        for pat, fn in rmsask.ROUTES_GET:
            self.assertTrue(fn.__doc__)
        self.assertTrue(rmsask.h_pack.__doc__.startswith("Everything to review the user's RMS thesis on a ticker"))


class PromptsTest(unittest.TestCase):
    def test_review_prompt(self):
        en = rmsask.review_prompt("NVDA", "en", 3)
        self.assertIn("UD_BUYSIDE_EQ_THESIS", en)
        self.assertIn("NVDA", en)
        self.assertIn("past 3 months", en)
        self.assertIn("UD_BUYSIDE_EQ_THESIS", rmsask.review_prompt("NVDA", "pt", 6))
        self.assertIn("6 meses", rmsask.review_prompt("NVDA", "pt", 6))

    def test_prompts_route(self):
        d = rmsask.h_prompts({"ticker": "nvda"})
        self.assertEqual(d["ticker"], "NVDA")
        self.assertEqual({p["id"] for p in d["prompts"]}, {"thesis_review", "what_changed", "stage_compare"})
        for p in d["prompts"]:
            self.assertTrue(p["label_pt"] and p["label_en"] and p["prompt"])
        self.assertIn("NVDA", d["prompts"][0]["prompt"])
        self.assertEqual(rmsask.h_prompts({})["ticker"], None)


class WorkflowTest(unittest.TestCase):
    def test_validate_and_render(self):
        self.assertTrue(rmsask.WORKFLOWS)
        for wid, b in rmsask.WORKFLOWS.items():
            self.assertTrue(wid.startswith("builtin-"))
            self.assertEqual(set(b), {"pt", "en"})
            pt, en = (wf.clean_workflow(b[k]) for k in ("pt", "en"))
            self.assertEqual([p["name"] for p in pt["params"]], [p["name"] for p in en["params"]], wid)
            for k in ("pt", "en"):
                steps = wf.render(b[k], {})
                self.assertTrue(steps and "$" not in steps[0]["prompt"].replace("R$", ""), wid)

    def test_review_workflow_text(self):
        steps = wf.render(rmsask.WORKFLOWS["builtin-rms-thesis-review"]["en"], {"TICKER": "NVDA"})
        p = steps[0]["prompt"]
        self.assertIn("/api/rms/pack/NVDA?months=3", p)
        self.assertIn("Investment Thesis Review", p)
        self.assertIn("On track / At risk / Off track", p)

    def test_hint(self):
        self.assertIn("/api/rms/pack/<ticker>", rmsask.SYSTEM_HINT)
        self.assertIn("UD_BUYSIDE_EQ_THESIS", rmsask.SYSTEM_HINT)
        self.assertLess(len(rmsask.SYSTEM_HINT), 1500)


if __name__ == "__main__":
    unittest.main()
