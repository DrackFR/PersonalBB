"""RMS-3 views (rmsviews.py): idea pipeline, tearsheet, lifecycle chart, portfolio weights, missed opportunities.
Offline: prices come from a stand-in prices_fn, the consensus / company sources are patched, quant scores read a
hand-made qrank cache record."""

from _isolation import TMP as _TMP  # noqa: F401

import json
import time
import unittest
from unittest import mock

from personalbb_worker import config, ledger, qrank, rms, rmsviews as rv, store, usprofile, usquant
from personalbb_worker.net import SourceError

import test_usquant as uqt  # stand-in Yahoo answers for the US quant scores

TODAY = "2026-12-03"  # a Thursday, B3 business day

# ticker -> [(date, close)]; "NOPX3" (and anything missing) has no prices
BARS = {
    "AAAA3": [("2026-06-01", 100.0), ("2026-09-01", 110.0), ("2026-09-15", 120.0), ("2026-12-02", 132.0)],
    "BBBB3": [("2026-06-01", 50.0), ("2026-12-03", 55.0)],
    "CCCC3": [("2026-06-01", 20.0), ("2026-12-03", 18.0)],
    "NVDA.US": [("2026-06-01", 150.0), ("2026-12-03", 197.08)],
    "^BVSP": [("2026-08-03", 130000.0), ("2026-12-02", 150000.0)],
    "IDX_BVSP.YF": [("2026-08-03", 1.0), ("2026-12-02", 2.0)],
    "^GSPC": [("2026-08-03", 6000.0), ("2026-12-02", 7518.19)],
}


class Prices:
    def __init__(self, bars=None, fail=()):
        self.bars, self.fail, self.calls = dict(BARS if bars is None else bars), set(fail), []

    def __call__(self, t):
        self.calls.append(t)
        if t in self.fail or t not in self.bars:
            raise LookupError(f"{t}: sem preços")
        return {"security": {"ticker": t}, "sources": ["test"],
                "bars": [{"date": d, "close": c, "adj_close": c} for d, c in self.bars[t]]}


def _offline(*_a, **_k):
    raise SourceError("Yahoo Finance", "offline (test)")


def put(t, as_of, **values):
    """field_set with short names: stage, rec, base, bull, bear, thesis, theme, analyst…"""
    names = {"stage": rms.F_STAGE, "rec": rms.F_REC, "base": rms.F_TARGET, "bull": rms.F_BULL, "bear": rms.F_BEAR,
             "thesis": rms.F_THESIS, "theme": rms.F_THEME, "analyst": rms.F_ANALYST, "conviction": rms.F_CONVICTION,
             "peers": rms.F_PEERS, "universe": rms.F_UNIVERSE, "esg_internal": rms.F_ESG_INTERNAL,
             "esg_msci": rms.F_ESG_MSCI, "catalysts": rms.F_CATALYSTS, "risks": rms.F_RISKS,
             "model": rms.F_MODEL_DATE, "init": rms.F_INIT_DATE}
    return rms.field_set(t, {names[k]: v for k, v in values.items()}, as_of=as_of, author="ana")


def _clear():
    conn = rms.db()
    for tbl in ("rms_field_value", "rms_doc", "rms_doc_ticker", "rms_kpi", "ledger_txn", "price_bar"):
        conn.execute(f"DELETE FROM {tbl}")
    conn.execute("DELETE FROM kv WHERE k LIKE 'qrank:%' OR k LIKE 'usquant:%'")
    conn.commit()


class Base(unittest.TestCase):
    def setUp(self):
        _clear()
        self.addCleanup(_clear)  # leave no ledger / price rows for the next module on this worker (test_home reads them)
        usquant.snap_db().execute("DELETE FROM rms_quant_snap")
        usquant.snap_db().commit()
        usquant._jobs.clear()
        p = mock.patch.object(rms, "today", return_value=TODAY)
        p.start()
        self.addCleanup(p.stop)
        # US quant scores (usquant.py) stay offline: no S&P 500 list, every Yahoo input fails unless a test stubs it
        for name, fn in (("_gics", lambda: ({}, None)), ("_fetch_name", _offline), ("_fetch_bench", _offline)):
            q = mock.patch.object(usquant, name, fn)
            q.start()
            self.addCleanup(q.stop)
        q = mock.patch.object(usprofile, "_fetch_name", _offline)  # US names (usprofile.names) stay offline too
        q.start()
        self.addCleanup(q.stop)
        rv._NAMES.clear()
        self.p = Prices()


# ---------------------------------------------------------------- formulas

class FormulaTest(unittest.TestCase):
    def test_risk_reward_tearsheet_example(self):
        # image 4: Base 400, Bear 250, Last 197.08 -> Risk/Reward ≈ −3.84; expected return ≈ +103%
        rr = rv.risk_reward(400, 197.08, 250)
        self.assertAlmostEqual(rr, (400 - 197.08) / (197.08 - 250), places=12)
        self.assertAlmostEqual(rr, -3.84, delta=0.01)
        self.assertAlmostEqual(rv._chg(400, 197.08), 400 / 197.08 - 1)
        self.assertIsNone(rv.risk_reward(400, 250, 250))  # last == bear
        self.assertIsNone(rv.risk_reward(None, 197.08, 250))
        self.assertIsNone(rv.risk_reward(400, None, 250))
        self.assertIsNone(rv._chg(10, 0))

    def test_step_line_and_changes(self):
        hist = [{"as_of": "2026-01-05", "value": 10.0}, {"as_of": "2026-01-07", "value": None},
                {"as_of": "2026-01-09", "value": 12.0}]
        dates = ["2026-01-02", "2026-01-05", "2026-01-06", "2026-01-08", "2026-01-09", "2026-01-12"]
        self.assertEqual(rv.step_line(hist, dates), [["2026-01-02", None], ["2026-01-05", 10.0], ["2026-01-06", 10.0],
                                                     ["2026-01-08", None], ["2026-01-09", 12.0], ["2026-01-12", 12.0]])
        rows = [{"value": "IDEA"}, {"value": "IDEA"}, {"value": "WIP"}, {"value": "WIP"}, {"value": "IDEA"}]
        self.assertEqual([r["value"] for r in rv._changes(rows)], ["IDEA", "WIP", "IDEA"])

    def test_last_session(self):
        self.assertEqual(rv.last_session("PETR4", "2026-12-05"), "2026-12-04")  # Saturday -> Friday
        self.assertEqual(rv.last_session("PETR4", "2026-11-20"), "2026-11-19")  # Consciência Negra (B3 holiday)
        self.assertEqual(rv.last_session("NVDA.US", "2026-11-20"), "2026-11-20")  # weekdays only off B3

    def test_closed_session(self):
        from datetime import datetime, timezone
        morning = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)
        evening = datetime(2026, 12, 3, 22, 0, tzinfo=timezone.utc)
        self.assertEqual(rv.closed_session("PETR4", "2026-12-03", morning), "2026-12-02")  # not traded yet: not delayed
        self.assertEqual(rv.closed_session("PETR4", "2026-12-03", evening), "2026-12-03")
        self.assertEqual(rv.closed_session("NVDA.US", "2026-12-05", morning), "2026-12-04")  # Saturday


# ---------------------------------------------------------------- pipeline

class PipelineTest(Base):
    def setUp(self):
        super().setUp()
        put("AAAA3", "2026-06-01", stage="IDEA", theme="AI", analyst="Ana")
        put("AAAA3", "2026-09-01", stage="WIP")
        put("AAAA3", "2026-09-15", rec="Buy", base=150, bull=200, bear=80, conviction="4")
        put("BBBB3", "2026-06-01", stage="INVESTED", rec="Hold", base=60, analyst="Bia", theme="Banks")
        put("CCCC3", "2026-06-01", stage="IDEA")
        put("NOPX3", "2026-10-01", stage="IDEA")

    def test_row_days_and_price_changes(self):
        r = rv.pipeline_rows(["AAAA3"], self.p)[0]
        self.assertEqual((r["stage"], r["stage_since"], r["days_in_stage"]), ("WIP", "2026-09-01", 93))
        self.assertEqual(r["px_at_stage"], 110.0)
        self.assertAlmostEqual(r["px_chg_in_stage"], 132 / 110 - 1)
        self.assertEqual((r["rec"], r["rec_since"], r["px_at_rec"]), ("Buy", "2026-09-15", 120.0))
        self.assertAlmostEqual(r["px_chg_since_rec"], 0.1)
        self.assertAlmostEqual(r["exp_return"], 150 / 132 - 1)
        self.assertAlmostEqual(r["bull_return"], 200 / 132 - 1)
        self.assertAlmostEqual(r["bear_return"], 80 / 132 - 1)
        self.assertAlmostEqual(r["risk_reward"], (150 - 132) / (132 - 80))
        self.assertEqual((r["theme"], r["analyst"], r["conviction"]), ("AI", "Ana", "4"))
        self.assertEqual((r["last"], r["last_date"], r["currency"]), (132.0, "2026-12-02", "BRL"))
        for k in ("ticker", "name", "flag", "currency", "last", "last_date", "stage", "stage_since", "days_in_stage",
                  "px_at_stage", "px_chg_in_stage", "rec", "rec_since", "px_at_rec", "px_chg_since_rec", "base_pt",
                  "bull_pt", "bear_pt", "exp_return", "bull_return", "bear_return", "risk_reward", "theme", "analyst",
                  "conviction", "weight", "last_note", "n_notes"):
            self.assertIn(k, r)

    def test_stage_reset_does_not_restart_the_clock(self):
        res = put("AAAA3", "2026-11-20", stage="WIP")  # same value: skipped, no new row
        self.assertEqual(res["skipped"], [rms.F_STAGE])
        conn = rms.db()  # a duplicate row written some other way (import, backfill) still keeps the run's start
        with conn:
            conn.execute("INSERT INTO rms_field_value (ticker, field, value, as_of, set_at, source) VALUES "
                         "('AAAA3', ?, '\"WIP\"', '2026-11-25', '2026-11-25T00:00:00Z', 'manual')", (rms.F_STAGE,))
        r = rv.pipeline_rows(["AAAA3"], self.p)[0]
        self.assertEqual((r["stage_since"], r["days_in_stage"]), ("2026-09-01", 93))
        put("AAAA3", "2026-11-30", stage="ACTIVE")  # a real change restarts it
        r = rv.pipeline_rows(["AAAA3"], self.p)[0]
        self.assertEqual((r["stage"], r["stage_since"], r["days_in_stage"]), ("ACTIVE", "2026-11-30", 3))

    def test_grouping_order_totals_and_filters(self):
        out = rv.pipeline(prices_fn=self.p)
        self.assertEqual([g["value"] for g in out["stages"]], [s["value"] for s in rms.STAGES])
        self.assertEqual([g["label"] for g in out["stages"]][:2], ["1. IDEA", "2. WIP"])
        counts = {g["value"]: g["count"] for g in out["stages"]}
        self.assertEqual(counts, {"IDEA": 2, "WIP": 1, "ACTIVE": 0, "APPROVED": 0, "INVESTED": 1, "EXITED": 0,
                                  "PASSED": 0})
        self.assertEqual(out["totals"], {"ideas": 4, "invested": 1})
        self.assertEqual(out["field"], rms.F_STAGE)
        self.assertEqual(out["stages"][1]["color"], "stage-wip")
        idea = out["stages"][0]["rows"]
        self.assertEqual([r["ticker"] for r in idea], ["NOPX3", "CCCC3"])  # fewest days in stage first
        self.assertIn("NOPX3", out["errors"])
        nopx = idea[0]
        self.assertIsNone(nopx["last"])
        self.assertIsNone(nopx["px_chg_in_stage"])
        self.assertTrue(nopx["error"])
        f = rv.pipeline("WIP,5", prices_fn=self.p)
        self.assertEqual([g["value"] for g in f["stages"]], ["WIP", "INVESTED"])
        f = rv.pipeline(analyst="bia", prices_fn=self.p)
        self.assertEqual(f["totals"], {"ideas": 1, "invested": 1})
        f = rv.pipeline(tickers="AAAA3,CCCC3", theme="AI", prices_fn=self.p)
        self.assertEqual([r["ticker"] for g in f["stages"] for r in g["rows"]], ["AAAA3"])
        with self.assertRaises(ValueError):
            rv.pipeline("NOPE", prices_fn=self.p)

    def test_flags_weight_and_notes(self):
        ledger.add({"kind": "BUY", "trade_date": "2026-11-03", "ticker": "AAAA3", "qty": 10, "price": 100})
        ledger.add({"kind": "BUY", "trade_date": "2026-11-03", "ticker": "ZZZZ3", "qty": 20, "price": 30})
        conn = store.db()
        conn.executemany("INSERT INTO price_bar (ticker, date, close, source, ingested_at) VALUES (?,?,?,?,?)",
                         [("AAAA3", "2026-12-02", 132.0, "test", "x"), ("ZZZZ3", "2026-12-02", 34.0, "test", "x")])
        conn.commit()
        rms.create_doc({"title": "Old note", "tickers": ["CCCC3"], "doc_date": "2026-10-01"}, prices_fn=self.p)
        rms.create_doc({"title": "New note", "tickers": ["CCCC3", "BBBB3"], "doc_date": "2026-11-20"}, prices_fn=self.p)
        rows = {r["ticker"]: r for r in rv.pipeline_rows(None, self.p)}
        self.assertEqual(rows["AAAA3"]["flag"], "S")  # held (its last close is also old: S wins)
        self.assertAlmostEqual(rows["AAAA3"]["weight"], 1320 / (1320 + 680) * 100)
        self.assertEqual(rows["BBBB3"]["flag"], "")  # closed today
        self.assertIsNone(rows["BBBB3"]["weight"])
        self.assertEqual(rows["CCCC3"]["flag"], "")
        p2 = Prices({**BARS, "CCCC3": [("2026-06-01", 20.0), ("2026-12-01", 18.0)]})
        self.assertEqual(rv.pipeline_rows(["CCCC3"], p2)[0]["flag"], "d")  # last close before the last session
        self.assertEqual(rows["CCCC3"]["n_notes"], 2)
        self.assertEqual(rows["CCCC3"]["last_note"]["title"], "New note")
        self.assertEqual(rows["BBBB3"]["n_notes"], 1)
        self.assertIsNone(rows["AAAA3"]["last_note"])


# ---------------------------------------------------------------- lifecycle

class LifecycleTest(Base):
    def setUp(self):
        super().setUp()
        put("AAAA3", "2026-03-01", stage="IDEA", base=100)
        put("AAAA3", "2026-09-01", stage="WIP")
        put("AAAA3", "2026-09-10", rec="Buy", base=120, bull=150)
        self.bars = {**BARS, "AAAA3": [("2026-08-03", 90.0), ("2026-09-01", 110.0), ("2026-09-10", 115.0),
                                       ("2026-09-11", 116.0), ("2026-12-02", 132.0)]}
        self.doc = rms.create_doc({"title": "Thesis note", "tickers": ["AAAA3"], "doc_date": "2026-10-01",
                                   "doc_type": "thesis"}, prices_fn=self.p)

    def test_lines_markers_and_index(self):
        out = rv.lifecycle("aaaa3", "2026-08-01", prices_fn=Prices(self.bars))
        self.assertEqual(out["from"], "2026-08-01")
        self.assertEqual(out["index"], {"ticker": "^BVSP", "name": "Ibovespa"})
        self.assertEqual(out["price"][0], ["2026-08-03", 90.0])
        self.assertEqual(out["index_series"], [["2026-08-03", 130000.0], ["2026-12-02", 150000.0]])
        self.assertEqual(out["lines"]["base"], [["2026-08-03", 100.0], ["2026-09-01", 100.0], ["2026-09-10", 120.0],
                                                ["2026-09-11", 120.0], ["2026-12-02", 120.0]])
        self.assertEqual([v for _d, v in out["lines"]["bull"]], [None, None, 150.0, 150.0, 150.0])
        self.assertEqual([v for _d, v in out["lines"]["bear"]], [None] * 5)
        m = [(x["date"], x["kind"], x["label"]) for x in out["markers"]]
        self.assertEqual(m, [("2026-09-01", "stage", "WIP"), ("2026-09-10", "rec", "Buy"),
                             ("2026-09-10", "target", "Base 120"), ("2026-09-10", "target", "Bull 150"),
                             ("2026-10-01", "note", "Thesis note")])
        self.assertEqual(out["markers"][-1]["doc_id"], self.doc["id"])
        self.assertEqual(out["last"], {"price": 132.0, "index": 150000.0, "base": 120.0, "bull": 150.0, "bear": None})
        self.assertEqual(out["errors"], {})

    def test_index_fallback_default_from_and_us(self):
        out = rv.lifecycle("AAAA3", prices_fn=Prices(self.bars, fail={"^BVSP"}))
        self.assertEqual(out["from"], "2025-12-03")
        self.assertEqual(out["index"]["ticker"], "IDX_BVSP.YF")
        self.assertEqual(out["last"]["index"], 2.0)
        out = rv.lifecycle("NVDA.US", prices_fn=Prices(self.bars))
        self.assertEqual(out["index"], {"ticker": "^GSPC", "name": "S&P 500"})
        out = rv.lifecycle("AAAA3", index="^gspc", prices_fn=Prices(self.bars))
        self.assertEqual(out["index"]["ticker"], "^GSPC")

    def test_soft_without_prices(self):
        out = rv.lifecycle("AAAA3", "2026-08-01", prices_fn=Prices({}))
        self.assertIn("price", out["errors"])
        self.assertIn("index", out["errors"])
        self.assertEqual(out["price"], [])
        # step lines still drawn on the target change dates (from, changes in the window, today)
        self.assertEqual(out["lines"]["base"], [["2026-08-01", 100.0], ["2026-09-10", 120.0], [TODAY, 120.0]])


# ---------------------------------------------------------------- missed opportunities

class MissedTest(Base):
    def test_missed_rows(self):
        put("PASS3", "2026-03-01", stage="IDEA", rec="Buy", base=50)
        put("PASS3", "2026-06-01", stage="PASSED")
        put("PASS3", "2026-06-01", base=None)  # target cleared with the pass: the one in effect still counts
        put("OLDP3", "2025-01-01", stage="PASSED")
        put("STAL3", "2026-01-01", stage="IDEA")
        put("STAL3", "2026-05-01", stage="WIP", base=30)
        put("FRSH3", "2026-11-01", stage="IDEA")
        put("ACTV3", "2026-01-01", stage="IDEA")
        put("ACTV3", "2026-03-01", stage="ACTIVE")
        put("ACTV3", "2026-04-01", stage="WIP")
        put("EXIT3", "2026-02-01", stage="INVESTED", rec="Add")
        put("EXIT3", "2026-10-01", stage="EXITED", rec="Sell")
        bars = {"PASS3": [("2026-05-29", 40.0), ("2026-07-01", 55.0), ("2026-12-03", 52.0)],
                "STAL3": [("2026-01-02", 20.0), ("2026-12-03", 18.0)],
                "EXIT3": [("2026-09-30", 10.0), ("2026-10-01", 11.0), ("2026-12-03", 9.9)]}
        out = rv.missed(365, prices_fn=Prices(bars))
        rows = {r["ticker"]: r for r in out["rows"]}
        self.assertEqual(set(rows), {"PASS3", "STAL3", "EXIT3"})
        p = rows["PASS3"]
        self.assertEqual((p["reason"], p["stage"], p["since"], p["days"]), ("passed", "PASSED", "2026-06-01", 185))
        self.assertEqual((p["px_at"], p["last"]), (40.0, 52.0))
        self.assertAlmostEqual(p["move"], 0.3)
        self.assertAlmostEqual(p["max_move"], 55 / 40 - 1)
        self.assertEqual((p["rec_at"], p["base_pt_at"], p["hit_target"]), ("Buy", 50.0, True))
        s = rows["STAL3"]
        self.assertEqual((s["reason"], s["since"], s["stage"]), ("stale idea", "2026-01-01", "WIP"))
        self.assertEqual(s["px_at"], 20.0)
        self.assertEqual(s["base_pt_at"], None)  # the 30 target came later than the idea date
        self.assertIsNone(s["hit_target"])
        e = rows["EXIT3"]
        self.assertEqual((e["reason"], e["rec_at"], e["px_at"]), ("exited", "Sell", 11.0))
        self.assertAlmostEqual(e["move"], 9.9 / 11 - 1)
        self.assertEqual([r["ticker"] for r in out["rows"]], ["EXIT3", "PASS3", "STAL3"])  # newest first
        self.assertTrue(out["note"])
        self.assertEqual(set(r["ticker"] for r in rv.missed(30, prices_fn=Prices(bars))["rows"]), {"STAL3"})
        with self.assertRaises(ValueError):
            rv.h_missed({"days": "0"})


# ---------------------------------------------------------------- quant scores

def _stock(t, k, sector="x"):
    """A qrank-assembled stock whose metrics all improve with k (higher k = better on every metric)."""
    m = {"mom_12_1": 0.1 * k, "mom_6_1": 0.05 * k, "vol_1y": 0.5 - 0.02 * k, "beta": 1.5 - 0.05 * k,
         "ey": 0.01 * k, "bp": 0.1 * k, "eps_rev_90d": 0.01 * k - 0.03, "eps_rev_30d": 0.005 * k}
    return {"ticker": t, "name": t, "sector": {"id": sector, "pt": sector, "en": sector}, "financial": False,
            "metrics": {key: {"v": v} for key, v in m.items()}}


def put_qrank(code, stocks, epoch=None, ingested_at="2026-12-02T10:00:00Z"):
    rec = {"epoch": time.time() if epoch is None else epoch, "ingested_at": ingested_at,
           "data": {"universe": code, "stocks": stocks, "dropped": [], "notes": []}}
    store.kv_set(qrank._key(code), json.dumps(rec))


class QuantTest(Base):
    def setUp(self):
        super().setUp()
        self.stocks = [_stock(f"T{i:03d}3", i) for i in range(9)] + [_stock("AAAA3", 20)]

    def test_empty_cache_says_which_function_fills_it(self):
        q = rv.quant("AAAA3")
        self.assertEqual(q["universe"], "IBOV")
        self.assertTrue(all(s["value"] is None for s in q["scores"]))
        self.assertIn("/api/qrank?universe=IBOV", q["note"])

    def test_preset_universe_scores_and_rank(self):
        put_qrank("IBOV", self.stocks)
        q = rv.quant("AAAA3")
        sc = {s["key"]: s for s in q["scores"]}
        self.assertEqual(list(sc), ["triage", "value", "quality", "momentum", "revision"])
        for k in ("triage", "value", "momentum", "revision"):
            self.assertGreater(sc[k]["value"], 0, k)
            self.assertIsNone(sc[k]["chg_1m"])
        self.assertIsNone(sc["quality"]["value"])  # no quality metric in the cache: missing, never 0
        self.assertEqual((q["rank"], q["n"], q["universe_source"]), (1, 10, "default"))
        self.assertIn("1M", q["note"])
        # momentum = mean of the two momentum z-scores (sector-neutral, one sector) — check against qrank's own steps
        vals = {s["ticker"]: s["metrics"]["mom_12_1"]["v"] for s in self.stocks}
        w, _ = qrank.winsorise(vals)
        z12, _ = qrank.zscores(w, {}, False)
        vals6 = {s["ticker"]: s["metrics"]["mom_6_1"]["v"] for s in self.stocks}
        z6, _ = qrank.zscores(qrank.winsorise(vals6)[0], {}, False)
        self.assertAlmostEqual(sc["momentum"]["value"], (z12["AAAA3"] + z6["AAAA3"]) / 2)
        # another share class of the same company is scored as the cached one
        q4 = rv.quant("AAAA4")
        self.assertEqual(q4["rank"], 1)
        self.assertIn("AAAA3", q4["note"])
        # a ticker outside the preset
        self.assertTrue(all(s["value"] is None for s in rv.quant("NVDA.US")["scores"]))

    def test_peer_group_and_unknown_universe(self):
        put_qrank("IBXX", self.stocks)
        q = rv.quant("AAAA3", peers=["T0013", "T0023", "MISS3"])
        self.assertEqual((q["universe"], q["universe_source"]), ("PEER GROUP", "peer group"))
        self.assertEqual(q["members"], ["AAAA3", "T0013", "T0023"])
        self.assertEqual((q["rank"], q["n"]), (1, 3))
        self.assertIn("MISS3", q["note"])
        q = rv.quant("AAAA3", universe="S&P 500")
        self.assertTrue(all(s["value"] is None for s in q["scores"]))
        self.assertIn("S&P 500", q["note"])
        q = rv.quant("AAAA3", field_universe="IBXX")
        self.assertEqual((q["universe"], q["universe_source"], q["rank"]), ("IBXX", rms.F_UNIVERSE, 1))

    def test_b3_one_month_change_from_snapshots(self):
        day = 86400
        put_qrank("IBOV", self.stocks, epoch=time.time() - 31 * day, ingested_at="2026-11-01T10:00:00Z")
        q = rv.quant("AAAA3")
        self.assertTrue(all(s["chg_1m"] is None for s in q["scores"]))
        self.assertIsNone(q["chg_1m_basis"])
        self.assertIn("after a month of score snapshots", q["note"])
        old = {s["key"]: s["value"] for s in q["scores"]}
        # a new PLUTO assembly a month later: AAAA3 fell back into the pack
        put_qrank("IBOV", [_stock(f"T{i:03d}3", i) for i in range(9)] + [_stock("AAAA3", 4)])
        q = rv.quant("AAAA3")
        self.assertEqual((q["chg_1m_basis"], q["chg_1m_from"]), ("snapshot", "2026-11-01"))
        sc = {s["key"]: s for s in q["scores"]}
        for k in ("triage", "value", "momentum", "revision"):
            self.assertAlmostEqual(sc[k]["chg_1m"], sc[k]["value"] - old[k])
            self.assertLess(sc[k]["chg_1m"], 0)
        self.assertIsNone(sc["quality"]["chg_1m"])
        # each new assembly is stored once: reading again adds nothing
        n = usquant.snap_db().execute("SELECT COUNT(*) FROM rms_quant_snap").fetchone()[0]
        rv.quant("AAAA3")
        self.assertEqual(usquant.snap_db().execute("SELECT COUNT(*) FROM rms_quant_snap").fetchone()[0], n)
        # a peer group is stored under its own key
        rv.quant("AAAA3", peers=["T0013", "T0023"])
        keys = {r[0] for r in usquant.snap_db().execute("SELECT DISTINCT universe FROM rms_quant_snap")}
        self.assertEqual(keys, {"IBOV", "GRP:AAAA3,T0013,T0023"})


class QuantUSTest(Base):
    def stub(self, names, gics=None):
        uqt.Stubs(self, names, gics=gics)

    def test_peer_group_with_reconstructed_then_stored_change(self):
        self.stub({"NVDA.US": uqt.raw(5), "AMD.US": uqt.raw(1), "AVGO.US": uqt.raw(2), "INTC.US": uqt.raw(3)})
        q = rv.quant("NVDA.US", peers=["AMD.US", "AVGO", "INTC.US", "PETR4"])  # AVGO = AVGO.US; PETR4 is B3
        self.assertEqual((q["universe"], q["universe_source"]), ("PEER GROUP", "peer group"))
        self.assertEqual(q["members"], ["NVDA.US", "AMD.US", "AVGO.US", "INTC.US"])
        self.assertEqual((q["rank"], q["n"]), (1, 4))
        self.assertEqual(q["source"], usquant.SOURCE)
        self.assertIn("PETR4", q["note"])
        sc = {s["key"]: s for s in q["scores"]}
        self.assertEqual(list(sc), ["triage", "value", "quality", "momentum", "revision"])
        for k in sc:
            self.assertGreater(sc[k]["value"], 0, k)
        self.assertEqual((q["chg_1m_basis"], q["chg_1m_from"]), ("reconstructed", uqt.DATES[-1 - usquant.LAG_SESSIONS]))
        self.assertIsNone(sc["quality"]["chg_1m"])
        for k in ("triage", "value", "momentum", "revision"):
            self.assertIsNotNone(sc[k]["chg_1m"], k)
        self.assertIn("re-scored as of", q["note"])
        # a snapshot stored 30 days before the current assembly replaces the reconstruction
        key = "US:GRP:AMD.US,AVGO.US,INTC.US,NVDA.US"
        rec = usquant.cached(key)
        usquant.save_snapshot(key, rec["epoch"] - 30 * 86400, "2026-11-02T10:00:00Z",
                              {"NVDA.US": {"triage": 0.1, "value": 0.0, "quality": 0.2, "momentum": 0.0,
                                           "revisions": 0.0, "lowrisk": 0.0}})
        q = rv.quant("NVDA.US", peers=["AMD.US", "AVGO", "INTC.US"])
        self.assertEqual((q["chg_1m_basis"], q["chg_1m_from"]), ("snapshot", "2026-11-02"))
        sc = {s["key"]: s for s in q["scores"]}
        self.assertAlmostEqual(sc["triage"]["chg_1m"], sc["triage"]["value"] - 0.1)
        self.assertAlmostEqual(sc["quality"]["chg_1m"], sc["quality"]["value"] - 0.2)

    def test_spx_sector_default_fallback_and_b3_universe(self):
        self.stub({f"T{i}.US": uqt.raw(i) for i in range(10)}, gics=uqt.GICS)
        for kw, how in (({"universe": "SPX"}, "query"), ({}, "default"), ({"field_universe": "S&P 500"}, rms.F_UNIVERSE)):
            q = rv.quant("T9.US", **kw)
            self.assertEqual((q["universe"], q["universe_source"]), ("S&P 500", how))
            self.assertEqual((q["rank"], q["n"]), (1, 10))
            self.assertEqual(q["sector"]["en"], "Information Technology")
            self.assertIn("GICS sector Information Technology (10 names)", q["note"])
        # a peer group without enough data falls back to the sector
        q = rv.quant("T9.US", peers=["NOPE.US"])
        self.assertEqual((q["universe"], q["universe_source"]), ("S&P 500", "fallback"))
        self.assertIn("peer group lacks data", q["note"])
        self.assertIsNotNone(q["rank"])
        q = rv.quant("T9.US", universe="IBOV")
        self.assertTrue(all(s["value"] is None for s in q["scores"]))
        self.assertIn("IBOV is a B3 universe", q["note"])
        q = rv.quant("ZZZ.US")
        self.assertTrue(all(s["value"] is None for s in q["scores"]))
        self.assertIn("not in the S&P 500", q["note"])


# ---------------------------------------------------------------- tearsheet

class TearsheetTest(Base):
    def setUp(self):
        super().setUp()
        put("NVDA.US", "2025-06-11", stage="ACTIVE", rec="Hold", base=400, bull=500, bear=250, theme="Tech Trifecta",
            analyst="Zach", init="2025-06-11", model="2026-02-17", esg_internal="Lagging", esg_msci="AA",
            thesis="First thesis", catalysts="GTC keynote", peers="AMD.US AVGO.US")
        put("NVDA.US", "2026-06-12", thesis="NVIDIA remains the clear leader in AI infrastructure.")
        rms.create_doc({"title": "Q3 note", "tickers": ["NVDA.US"], "doc_date": "2026-11-20"}, prices_fn=self.p)
        conn = rms.db()
        with conn:
            conn.execute("INSERT INTO rms_kpi (ticker, name, period, expected, actual, unit, created_at, updated_at) "
                         "VALUES ('NVDA.US', 'DC revenue', '3Q26', 50, 55, 'B', 'x', 'x')")
        self.company = {"name": "NVIDIA Corp", "country": "US", "currency": "USD", "mcap": 4.77e12, "mcap_usd": 4.77e12,
                        "sector": "Technology", "industry": "Semiconductors", "sub_industry": None, "source": "stub"}

    def run_ts(self, **patches):
        with mock.patch.object(rv, "company_info", patches.get("company", lambda t: dict(self.company))), \
                mock.patch.object(rv, "consensus", patches.get("consensus", lambda t: {
                    "price": 302.18, "n": 60, "rec": "buy", "source": "stub", "asof": "2026-12-02"})), \
                mock.patch.object(rv, "quant", patches.get("quant", rv.quant)):
            return rv.tearsheet("nvda.us", prices_fn=self.p)

    def test_sections(self):
        ts = self.run_ts()
        self.assertEqual(ts["errors"], {})
        self.assertEqual(ts["company"]["name"], "NVIDIA Corp")
        self.assertEqual((ts["company"]["last"], ts["company"]["last_date"]), (197.08, "2026-12-03"))
        r = ts["research"]
        self.assertEqual((r["rec"], r["stage"], r["theme"], r["analyst"]), ("Hold", "ACTIVE", "Tech Trifecta", "Zach"))
        self.assertAlmostEqual(r["risk_reward"], -3.84, delta=0.01)
        self.assertEqual((r["init_date"], r["last_model_date"]), ("2025-06-11", "2026-02-17"))
        self.assertGreaterEqual(r["last_update"], "2026-11-20")
        tg = {x["key"]: x for x in ts["targets"]}
        self.assertEqual(list(tg), ["base", "bull", "bear", "consensus"])
        self.assertAlmostEqual(tg["base"]["exp_return"], 400 / 197.08 - 1)
        self.assertAlmostEqual(tg["bear"]["exp_return"], 250 / 197.08 - 1)
        self.assertEqual((tg["consensus"]["price"], tg["consensus"]["n"]), (302.18, 60))
        self.assertAlmostEqual(tg["consensus"]["exp_return"], 302.18 / 197.08 - 1)
        esg = {x["key"]: x["value"] for x in ts["esg"]}
        self.assertEqual(esg, {"internal": "Lagging", "msci": "AA", "sustainalytics": None, "other": None})
        self.assertEqual(ts["thesis"]["text"], "NVIDIA remains the clear leader in AI infrastructure.")
        self.assertEqual((ts["thesis"]["as_of"], ts["thesis"]["versions"]), ("2026-06-12", 2))
        self.assertEqual([h["as_of"] for h in ts["thesis_history"]], ["2026-06-12", "2025-06-11"])
        self.assertEqual(ts["catalysts"]["text"], "GTC keynote")
        self.assertIsNone(ts["risks"])
        self.assertEqual(ts["peers"], {"tickers": ["AMD.US", "AVGO.US"], "source": rms.F_PEERS})
        self.assertEqual([n["title"] for n in ts["notes"]], ["Q3 note"])
        self.assertEqual(ts["kpis"][0]["name"], "DC revenue")
        self.assertAlmostEqual(ts["kpis"][0]["surprise"], 0.1)
        self.assertIsNotNone(ts["quant"])  # no qrank cache: values null with a note, not an error
        self.assertTrue(all(s["value"] is None for s in ts["quant"]["scores"]))

    def test_one_failing_section_does_not_fail_the_call(self):
        def boom(*_a, **_k):
            raise RuntimeError("source down")
        ts = self.run_ts(consensus=boom, company=boom, quant=boom)
        self.assertEqual(set(ts["errors"]), {"consensus", "company", "quant"})
        self.assertIn("source down", ts["errors"]["consensus"])
        self.assertIsNone(ts["company"])
        self.assertIsNone(ts["quant"])
        tg = {x["key"]: x for x in ts["targets"]}
        self.assertIsNone(tg["consensus"]["price"])
        self.assertAlmostEqual(tg["base"]["exp_return"], 400 / 197.08 - 1)
        self.assertEqual(ts["research"]["rec"], "Hold")
        self.p.fail.add("NVDA.US")
        ts = self.run_ts()
        self.assertIn("price", ts["errors"])
        self.assertIsNone(ts["research"]["risk_reward"])
        self.assertIsNone(ts["company"]["last"])


# ---------------------------------------------------------------- portfolio weights

class CompanyInfoUSTest(Base):
    PROFILE = {"ticker": "NVDA.US", "symbol": "NVDA", "name": "NVIDIA Corporation", "short_name": "NVIDIA",
               "sector": "Technology", "industry": "Semiconductors", "gics_sector": "Information Technology",
               "gics_sub_industry": "Semiconductors", "country": "United States", "currency": "USD", "exchange": "NMS",
               "market_cap": 4.4e12, "employees": 36000, "website": None, "description": None,
               "sources": {"name": "Yahoo X", "gics_sector": "Wiki Y"}, "asof": "2026-12-03T10:00:00+00:00",
               "errors": {}}

    def test_us_profile_fills_overview_without_sec_user_agent(self):
        from personalbb_worker.sources import edgar
        with mock.patch.object(usprofile, "profile", lambda t: dict(self.PROFILE)) as _p,                 mock.patch.object(edgar, "lookup", side_effect=RuntimeError("no SEC user agent")),                 mock.patch.object(config, "FINNHUB_API_KEY", ""):
            co = rv.company_info("NVDA.US")
        self.assertEqual((co["name"], co["country"], co["currency"]), ("NVIDIA Corporation", "US", "USD"))
        self.assertEqual((co["sector"], co["industry"], co["sub_industry"]),
                         ("Information Technology", "Semiconductors", "Semiconductors"))
        self.assertEqual((co["mcap"], co["mcap_usd"]), (4.4e12, 4.4e12))
        self.assertEqual(co["source"], "Yahoo X + Wiki Y")
        # an ADR quoted in another currency: no USD market cap is claimed; Yahoo's sector when not in the S&P 500
        adr = dict(self.PROFILE, gics_sector=None, gics_sub_industry=None, currency="TWD", country="Taiwan")
        with mock.patch.object(usprofile, "profile", lambda t: adr), mock.patch.object(edgar, "lookup", return_value=None),                 mock.patch.object(config, "FINNHUB_API_KEY", ""):
            co = rv.company_info("TSM")
        self.assertEqual((co["sector"], co["sub_industry"], co["country"], co["currency"], co["mcap_usd"]),
                         ("Technology", None, "TW", "TWD", None))

    def test_quote_names_route_us_tickers_to_yahoo(self):
        from personalbb_worker.sources import brapi
        seen = []
        with mock.patch.object(usprofile, "names", lambda ts, us=False: seen.extend(ts) or {"NVDA.US": "NVIDIA Corp",
                                                                                           "AMD.US": "AMD"}),                 mock.patch.object(brapi, "quote", lambda t: {"name": f"B3 {t}"}):
            got = rv._quote_names(["NVDA.US", "AMD", "PETR4"])
        self.assertEqual(seen, ["NVDA.US", "AMD.US"])
        self.assertEqual(got, {"NVDA.US": "NVIDIA Corp", "AMD": None, "PETR4": "B3 PETR4"})  # "AMD" = the ticker: no name
        with mock.patch.object(usprofile, "names", side_effect=AssertionError("cached")):
            self.assertEqual(rv._quote_names(["NVDA.US"]), {"NVDA.US": "NVIDIA Corp"})


class WeightsTest(Base):
    def test_daily_weights_from_a_small_ledger(self):
        ledger.add({"kind": "BUY", "trade_date": "2026-11-03", "account": "A", "ticker": "AAAA3", "qty": 10, "price": 100})
        ledger.add({"kind": "BUY", "trade_date": "2026-11-03", "account": "A", "ticker": "ZZZZ3", "qty": 10, "price": 100})
        ledger.add({"kind": "BUY", "trade_date": "2026-11-03", "account": "B", "ticker": "AAAA3", "qty": 5, "price": 100})
        ledger.add({"kind": "SELL", "trade_date": "2026-11-17", "account": "A", "ticker": "ZZZZ3", "qty": 10, "price": 100})
        bars = {"AAAA3": [("2026-11-03", 100.0), ("2026-11-10", 200.0)], "ZZZZ3": [("2026-11-03", 100.0)]}
        out = rv.weights("AAAA3", "2026-11-01", prices_fn=Prices(bars))
        self.assertEqual([p["key"] for p in out["portfolios"]], ["ALL", "account:A", "account:B"])
        s = {p["key"]: dict(p["series"]) for p in out["portfolios"]}
        self.assertEqual(out["portfolios"][0]["series"][0][0], "2026-11-03")
        self.assertAlmostEqual(s["ALL"]["2026-11-03"], 60.0)   # 1500 / 2500
        self.assertAlmostEqual(s["account:A"]["2026-11-03"], 50.0)
        self.assertAlmostEqual(s["account:B"]["2026-11-03"], 100.0)
        self.assertAlmostEqual(s["ALL"]["2026-11-10"], 75.0)   # 3000 / 4000
        self.assertAlmostEqual(s["account:A"]["2026-11-10"], 66.6667)
        self.assertAlmostEqual(s["ALL"]["2026-11-17"], 100.0)  # ZZZZ3 sold
        self.assertEqual(out["portfolios"][0]["last"], 100.0)
        self.assertNotIn("2026-11-20", s["ALL"])  # B3 holiday (Consciência Negra)
        self.assertTrue(out["note"])
        other = rv.weights("CCCC3", prices_fn=Prices(bars))
        self.assertEqual([(p["series"], p["last"]) for p in other["portfolios"]], [([], 0.0)] * 3)

    def test_empty_ledger(self):
        out = rv.weights("AAAA3", prices_fn=self.p)
        self.assertEqual(out["portfolios"], [])
        self.assertIn("LEDGER", out["note"])

    def test_aloc_model_targets_join_the_chart_even_when_not_held(self):
        from personalbb_worker import allocation as al
        m = al.create_model({"name": "Renda", "as_of": "2026-11-02", "sleeves": [
            {"name": "Ações", "target_pct": 70, "members": [{"ticker": "AAAA3", "weight_pct": 50},
                                                           {"ticker": "BBBB3", "weight_pct": 50}]},
            {"name": "Caixa", "target_pct": 30}]})
        self.addCleanup(al.delete_model, m["id"])
        out = rv.weights("AAAA3", "2026-11-01", prices_fn=self.p)   # empty LEDGER: only the model's target
        (w,) = out["portfolios"]
        self.assertEqual((w["key"], w["kind"], w["last"]), (f"model:{m['id']}", "target", 35.0))
        self.assertEqual(dict(w["series"])["2026-11-03"], 35.0)
        self.assertNotIn("target", out["errors"])
        ledger.add({"kind": "BUY", "trade_date": "2026-11-03", "account": "A", "ticker": "AAAA3", "qty": 10, "price": 100})
        held = rv.weights("AAAA3", "2026-11-01", prices_fn=Prices({"AAAA3": [("2026-11-03", 100.0)]}))
        self.assertEqual([p["key"] for p in held["portfolios"]], ["ALL", f"model:{m['id']}"])
        self.assertEqual(rv.weights("CCCC3", "2026-11-01", prices_fn=self.p)["portfolios"][-1]["key"], "ALL")


class RoutesTest(unittest.TestCase):
    def test_contract_patterns(self):
        pats = [p for p, _h in rv.ROUTES_GET]
        self.assertEqual(pats, [r"^/api/rms/pipeline$", r"^/api/rms/tearsheet/([A-Za-z0-9.\-^=]+)$",
                                r"^/api/rms/lifecycle/([A-Za-z0-9.\-^=]+)$", r"^/api/rms/weights/([A-Za-z0-9.\-^=]+)$",
                                r"^/api/rms/missed$"])
        for _p, h in rv.ROUTES_GET:
            self.assertTrue((h.__doc__ or "").strip(), h.__name__)
        with self.assertRaises(ValueError):
            rv.h_lifecycle({"from": "yesterday"}, "AAAA3")
        with self.assertRaises(ValueError):
            rv.h_tearsheet({}, "bad ticker")


if __name__ == "__main__":
    unittest.main()
