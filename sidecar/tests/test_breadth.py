"""BRDTH: breadth indicator math on synthetic members, McClellan, Zweig thrust, the incremental brapi refresh
(network mocked) and the end-to-end screen from stored bars."""

from _isolation import TMP as _TMP  # noqa: F401

import json
import time
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest import mock

from personalbb_worker import breadth as B
from personalbb_worker import config, store
from personalbb_worker.sources import cotahist

BRT = timezone(timedelta(hours=-3))


def days(n, start="2022-01-03"):
    d0 = date.fromisoformat(start)
    out, d = [], d0
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def put(ticker, dates, closes, volume=1000.0, source=B.SOURCE, ingested="2030-01-01T00:00:00+00:00"):
    store.db().executemany("INSERT OR REPLACE INTO price_bar VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                           [(ticker, d, c, c, c, c, volume, None, None, source, ingested) for d, c in zip(dates, closes)])
    store.db().commit()


def wipe():
    store.db().execute("DELETE FROM price_bar")
    store.db().execute("DELETE FROM kv WHERE k=?", (B.STATE_KEY,))
    store.db().commit()
    B._memo.clear()


class EmaTest(unittest.TestCase):
    def test_ema_seed_alpha_and_gaps(self):
        e = B.ema([10.0, None, 20.0], 3)            # alpha 0.5
        self.assertEqual(e, [10.0, 10.0, 15.0])
        self.assertEqual(B.ema([None, None], 5), [None, None])

    def test_sma_waits_for_n_values(self):
        self.assertEqual(B.sma([1.0, 2.0, None, 3.0, 4.0], 3), [None, None, None, 2.0, 3.0])


class McClellanTest(unittest.TestCase):
    def test_balanced_market_is_zero(self):
        rana, osc, summ = B.mcclellan([50] * 30, [50] * 30)
        self.assertTrue(all(abs(x) < 1e-12 for x in osc))
        self.assertAlmostEqual(summ[-1], 0.0)

    def test_matches_hand_computed_emas(self):
        adv = [30, 70, 60, 20]
        dec = [70, 30, 40, 80]
        rana, osc, summ = B.mcclellan(adv, dec)
        self.assertEqual(rana, [-400.0, 400.0, 200.0, -600.0])
        a1, a2 = 2 / 20, 2 / 40
        f = s = -400.0
        exp = [0.0]
        for r in rana[1:]:
            f += a1 * (r - f)
            s += a2 * (r - s)
            exp.append(f - s)
        for x, y in zip(osc, exp):
            self.assertAlmostEqual(x, y)
        self.assertAlmostEqual(summ[-1], sum(exp))
        self.assertGreater(osc[1], 0)               # a strong day lifts the fast average first

    def test_empty_days_carry(self):
        rana, osc, summ = B.mcclellan([60, None, 0], [40, None, 0])
        self.assertIsNone(rana[1])
        self.assertIsNone(osc[1])
        self.assertEqual(summ[1], summ[0])           # nothing added on a day without members
        self.assertIsNone(rana[2])                  # all unchanged: A + D = 0


class ThrustTest(unittest.TestCase):
    def test_fast_swing_fires_once(self):
        adv = [30] * 15 + [90] * 15                 # ratio 0.30 then 0.90
        dec = [70] * 15 + [10] * 15
        e, fired = B.thrust(adv, dec)
        idx = [i for i, f in enumerate(fired) if f]
        self.assertEqual(len(idx), 1)
        i = idx[0]
        self.assertGreater(e[i], B.THRUST_HIGH)
        self.assertLessEqual(e[i - 1], B.THRUST_HIGH)
        self.assertLessEqual(i - 15, B.THRUST_DAYS)

    def test_slow_grind_does_not_fire(self):
        adv = [30] * 15 + [64] * 40                 # EMA needs 13 sessions to pass 0.615
        dec = [70] * 15 + [36] * 40
        e, fired = B.thrust(adv, dec)
        self.assertGreater(e[-1], B.THRUST_HIGH)
        self.assertFalse(any(fired))

    def test_no_prior_low_no_signal(self):
        e, fired = B.thrust([90] * 20, [10] * 20)
        self.assertFalse(any(fired))


class ComputeTest(unittest.TestCase):
    def test_all_rising(self):
        n = 300
        ds = days(n)
        closes = {f"T{k}": [10.0 + k + i * 0.1 for i in range(n)] for k in range(4)}
        vals = {t: [1000.0] * n for t in closes}
        s = B.compute(ds, closes, vals)
        self.assertIsNone(s["adv"][0])               # no previous bar: nobody counted
        self.assertEqual((s["adv"][1], s["dec"][1], s["unch"][1]), (4, 0, 0))
        self.assertEqual(s["ad_line"][-1], 4 * (n - 1))
        self.assertIsNone(s["above200"][198])
        self.assertEqual(s["above200"][199], 100.0)
        self.assertEqual(s["above20"][-1], 100.0)
        self.assertIsNone(s["nh52"][250])            # 251 bars: one short of a 52-week window
        self.assertEqual(s["nh52"][251], 4)
        self.assertEqual(s["nl52"][251], 0)
        self.assertEqual(s["net20"][-1], 4)
        self.assertEqual(s["pos1m"][-1], 100.0)
        self.assertEqual(s["pos3m"][-1], 100.0)
        self.assertIsNone(s["vol_ratio"][-1])        # no decliners: ratio undefined
        self.assertIsNone(s["trin"][-1])

    def test_mixed_day_trin_and_volume(self):
        ds = days(3)
        closes = {"A": [10, 11, 12], "B": [10, 11, 12], "C": [10, 11, 12], "D": [10, 9, 8], "E": [10, 10, 10]}
        closes = {t: [float(x) for x in c] for t, c in closes.items()}
        vals = {"A": [100.0] * 3, "B": [100.0] * 3, "C": [100.0] * 3, "D": [600.0] * 3, "E": [50.0] * 3}
        s = B.compute(ds, closes, vals)
        self.assertEqual((s["adv"][2], s["dec"][2], s["unch"][2]), (3, 1, 1))
        self.assertEqual(s["net"][2], 2)
        self.assertAlmostEqual(s["vol_ratio"][2], 300 / 600)
        self.assertAlmostEqual(s["trin"][2], (3 / 1) / (300 / 600))   # 6.0: advancers on thin value
        self.assertAlmostEqual(s["rana"][2], (3 - 1) / 4 * 1000)

    def test_volume_needs_half_the_members(self):
        ds = days(3)
        closes = {t: [10.0, 11.0, 12.0] for t in "ABC"} | {"D": [10.0, 9.0, 8.0]}
        s = B.compute(ds, closes, {"A": [5.0] * 3})  # value for 1 of 4
        self.assertIsNone(s["vol_ratio"][2])

    def test_new_high_low_closing_basis(self):
        n = 260
        ds = days(n)
        up = [50.0 + (i % 7) for i in range(n)]
        up[-1] = 100.0                               # breaks above every earlier close
        down = [50.0 + (i % 5) for i in range(n)]
        down[-1] = 10.0
        flat = [50.0 + (i % 3) for i in range(n)]
        flat[-1] = 56.0                              # equal to the earlier max (56) is not a new high
        s = B.compute(ds, {"U": up, "D": down, "F": [x if i < n - 1 else 52.0 for i, x in enumerate(flat)]}, {})
        self.assertEqual((s["nh52"][-1], s["nl52"][-1], s["net52"][-1]), (1, 1, 0))
        st = B._member_stats(up[:-1] + [56.0], [None] * n)
        self.assertFalse(st["nh"][B.HL_LONG][-1])

    def test_gaps_and_short_history(self):
        ds = days(30)
        closes = {"A": [10.0 + i for i in range(30)], "B": [10.0 + i for i in range(30)],
                  "C": [None if 10 <= i < 25 else 20.0 - i * 0.1 for i in range(30)]}
        s = B.compute(ds, closes, {})
        self.assertEqual(s["active"][12], 2)         # C has no bar
        self.assertIsNone(s["adv"][12])             # fewer than 3 counted
        self.assertEqual(s["active"][25], 2)         # C's return over a 15-session hole is not counted
        self.assertEqual(s["dec"][26], 1)
        self.assertIsNone(s["above50"][-1])          # nobody has 50 bars
        self.assertIsNone(s["above20"][-1])          # C has 15 bars: only A and B eligible, fewer than 3

    def test_ew_index(self):
        ds = days(3)
        closes = {"A": [10.0, 11.0, 11.0], "B": [10.0, 9.0, 9.9]}
        s = B.compute(ds, closes, {})
        ew = B.ew_index(ds, s["_stats"])
        self.assertIsNone(ew[0])
        self.assertAlmostEqual(ew[1], 100.0)        # +10 % and −10 %
        self.assertAlmostEqual(ew[2], 100.0 * 1.05)

    def test_calendar_drops_stray_dates(self):
        ds = days(10)
        bars = {t: list(ds) for t in "ABCDE"}
        bars["A"] = sorted(bars["A"] + ["2022-01-08"])  # a Saturday print on one name
        cal = B.calendar(bars)
        self.assertEqual(cal, ds)


class SignalsTest(unittest.TestCase):
    def test_thrust_and_washout_flags(self):
        n = 30
        ds = days(n)
        s = {k: [None] * n for k in B.SNAP_KEYS}
        s.update(thrust=[False] * n, ad_line=[float(i) for i in range(n)], mcc_osc=[-5.0] * (n - 1) + [120.0])
        s["thrust"][-3] = True
        s["above200"] = [15.0] * n
        sig = {x["id"]: x for x in B.signals(ds, s, [None] * n)}
        self.assertIn("thrust", sig)
        self.assertIn("mcc_cross", sig)
        self.assertEqual(sig["mcc_cross"]["tone"], "bull")
        self.assertIn("mcc_ob", sig)
        self.assertIn("a200_low", sig)

    def test_bearish_divergence(self):
        n = 70
        ds = days(n)
        s = {k: [None] * n for k in B.SNAP_KEYS}
        s.update(thrust=[False] * n, ad_line=[float(min(i, 40) - max(0, i - 40)) for i in range(n)])
        index = [100.0 + i for i in range(n)]        # new high; the A/D line peaked 30 sessions ago
        ids = [x["id"] for x in B.signals(ds, s, index)]
        self.assertIn("div_bear", ids)


class DueTest(unittest.TestCase):
    def test_cadence(self):
        mon_noon = datetime(2026, 11, 9, 12, 0, tzinfo=BRT)            # Monday, session open
        self.assertTrue(B.due(None, mon_noon))
        self.assertFalse(B.due(mon_noon.timestamp() - 600, mon_noon))
        self.assertTrue(B.due(mon_noon.timestamp() - 1000, mon_noon))
        night = datetime(2026, 11, 9, 22, 0, tzinfo=BRT)               # after close + margin
        self.assertTrue(B.due(datetime(2026, 11, 9, 17, 0, tzinfo=BRT).timestamp(), night))
        self.assertFalse(B.due(datetime(2026, 11, 9, 18, 30, tzinfo=BRT).timestamp(), night))
        sat = datetime(2026, 11, 14, 11, 0, tzinfo=BRT)                # weekend: nothing after Friday's close
        fri_late = datetime(2026, 11, 13, 19, 0, tzinfo=BRT).timestamp()
        self.assertFalse(B.due(fri_late, sat))
        self.assertTrue(B.due(datetime(2026, 11, 13, 15, 0, tzinfo=BRT).timestamp(), sat))
        pre = datetime(2026, 11, 10, 9, 0, tzinfo=BRT)                 # before the open: yesterday's close counts
        self.assertFalse(B.due(datetime(2026, 11, 9, 18, 30, tzinfo=BRT).timestamp(), pre))

    def test_range_for(self):
        today = date(2026, 11, 9)
        self.assertEqual(B.range_for("2026-11-06", today), "5d")
        self.assertEqual(B.range_for("2026-10-20", today), "1mo")
        self.assertEqual(B.range_for("2026-09-01", today), "3mo")
        self.assertEqual(B.range_for("2026-01-02", today), "1y")
        self.assertEqual(B.range_for("2024-01-02", today), B.FULL_RANGE)
        self.assertEqual(B.range_for(None, today), B.FULL_RANGE)


def brapi_result(sym, dates, closes):
    return {"symbol": sym, "historicalDataPrice": [
        {"date": int(datetime.fromisoformat(d + "T03:00:00+00:00").timestamp()), "open": c, "high": c, "low": c,
         "close": c, "volume": 100} for d, c in zip(dates, closes)]}


class RefreshTest(unittest.TestCase):
    NOW = datetime(2026, 11, 9, 22, 0, tzinfo=BRT)  # Monday night: due once after the close

    def setUp(self):
        wipe()
        self.p = [mock.patch.object(config, "BRAPI_TOKEN", "tok-test"), mock.patch.object(config, "MODE", "live")]
        for p in self.p:
            p.start()
        self.calls = []

    def tearDown(self):
        for p in self.p:
            p.stop()

    def fake(self, history):
        def fetch(symbols, range_):
            self.calls.append((tuple(symbols), range_))
            return [brapi_result(s, *history(s, range_)) for s in symbols if not s.startswith("GONE")]
        return fetch

    def test_bootstrap_batches_then_cached(self):
        names = [f"AAAA{k}" for k in range(1, 26)]
        recent = days(5, "2026-11-03")
        hist = lambda s, r: (recent, [10.0] * 5)
        with mock.patch.object(B, "_fetch", side_effect=self.fake(hist)):
            rep = B.refresh(names, now=self.NOW)
            self.assertEqual(rep["requests"], 2)                      # 25 names = 20 + 5
            self.assertEqual([r for _, r in self.calls], [B.FULL_RANGE, B.FULL_RANGE])
            self.assertEqual(len(rep["bootstrap"]), 25)
            again = B.refresh(names, now=self.NOW)
            self.assertEqual(again["requests"], 0)                    # nothing due until the next session
            nxt = B.refresh(names, now=self.NOW + timedelta(days=1))   # Tuesday night
            self.assertEqual(nxt["requests"], 2)
            self.assertEqual(self.calls[-1][1], "5d")
        state = json.loads(store.kv_get(B.STATE_KEY))
        self.assertTrue(all(state[n]["full"] for n in names))

    def test_adopts_long_history_without_request(self):
        put("PETR4", days(1300, "2021-06-01") + ["2026-11-06"], [30.0] * 1301, ingested="2026-11-09T12:00:00+00:00")
        with mock.patch.object(B, "_fetch", side_effect=self.fake(lambda s, r: (days(5, "2026-11-03"), [30.0] * 5))):
            rep = B.refresh(["PETR4"], now=self.NOW)
        self.assertEqual(rep["adopted"], 1)
        self.assertEqual(rep["bootstrap"], [])
        self.assertEqual([r for _, r in self.calls], ["5d"])    # only the incremental request

    def test_split_triggers_full_refetch(self):
        old = days(1300, "2021-06-01")
        put("SPLT3", old, [20.0] * len(old), ingested="2026-11-09T12:00:00+00:00")
        put("SPLT3", ["2026-11-05", "2026-11-06"], [20.0, 20.0], ingested="2026-11-07T12:00:00+00:00")
        state = {"SPLT3": {"full": time.time(), "inc": 1.0}}
        store.kv_set(B.STATE_KEY, json.dumps(state))
        recent = ["2026-11-05", "2026-11-06", "2026-11-09"]

        def hist(s, r):
            return (recent, [10.0, 10.0, 10.5]) if r == "5d" else (old[-3:] + recent, [10.0] * 6)
        with mock.patch.object(B, "_fetch", side_effect=self.fake(hist)):
            rep = B.refresh(["SPLT3"], now=self.NOW)
        self.assertEqual(rep["resplit"], ["SPLT3"])
        self.assertEqual([r for _, r in self.calls], ["5d", B.SPLIT_RANGE])

    def test_partial_bar_is_not_a_split(self):
        put("PART3", ["2026-11-06"], [20.0], ingested="2026-11-06T15:00:00+00:00")   # saved mid-session
        store.kv_set(B.STATE_KEY, json.dumps({"PART3": {"full": time.time(), "inc": 1.0}}))
        with mock.patch.object(B, "_fetch", side_effect=self.fake(lambda s, r: (["2026-11-06", "2026-11-09"], [21.0, 21.5]))):
            rep = B.refresh(["PART3"], now=self.NOW)
        self.assertEqual(rep["resplit"], [])

    def test_unknown_ticker_not_asked_again_same_session(self):
        with mock.patch.object(B, "_fetch", side_effect=self.fake(lambda s, r: ([], []))):
            rep = B.refresh(["GONE3"], now=self.NOW)
            self.assertEqual(rep["missing"], ["GONE3"])
            self.assertEqual(B.refresh(["GONE3"], now=self.NOW)["requests"], 0)

    def test_no_token_skips(self):
        with mock.patch.object(config, "BRAPI_TOKEN", ""), mock.patch.object(B, "_fetch") as f:
            self.assertEqual(B.refresh(["PETR4"], now=self.NOW)["skipped"], "no_token")
            f.assert_not_called()


class LoadTest(unittest.TestCase):
    def setUp(self):
        wipe()

    def test_cotahist_linked_before_first_brapi_bar(self):
        ds = days(6, "2026-01-05")
        put("LINK3", ds[:4], [100.0, 102.0, 104.0, 106.0], volume=5e6, source=cotahist.SOURCE)
        put("LINK3", ds[3:], [53.0, 54.0, 55.0], volume=1000.0)     # 2:1 split since: brapi restated
        closes, vals, used = B.load(["LINK3"], "2026-01-01")
        self.assertEqual(used, ["LINK3"])
        self.assertAlmostEqual(closes["LINK3"][ds[0]], 50.0)
        self.assertAlmostEqual(closes["LINK3"][ds[3]], 53.0)          # brapi wins on the overlap
        self.assertEqual(vals["LINK3"][ds[0]], 5e6)                   # COTAHIST: already R$
        self.assertEqual(vals["LINK3"][ds[4]], 54.0 * 1000.0)         # brapi: close × shares

    def test_cotahist_without_overlap_is_skipped(self):
        put("GAP3", ["2026-01-05"], [100.0], source=cotahist.SOURCE)
        put("GAP3", ["2026-03-02"], [50.0])
        closes, _, used = B.load(["GAP3"], "2026-01-01")
        self.assertEqual(used, [])
        self.assertEqual(list(closes["GAP3"]), ["2026-03-02"])


class BuildTest(unittest.TestCase):
    def setUp(self):
        wipe()

    def test_screen_from_stored_bars(self):
        n = 400
        ds = days(n, "2025-04-01")
        for k in range(6):
            put(f"MEMB{k}", ds, [20.0 + k + (i * 0.05 if k < 4 else -i * 0.01) for i in range(n)], volume=1e5)
        put("^BVSP", ds, [100000.0 + i * 10 for i in range(n)])
        uni = {"kind": "index", "code": "IBOV", "name": "Ibovespa", "portfolio_date": None, "stale": False, "sectors": [],
               "rows": [{"ticker": f"MEMB{k}", "name": f"M{k}", "sector": "Financeiro", "sector_id": "fin", "weight": 0.1}
                        for k in range(6)] + [{"ticker": "NODATA3", "name": None, "sector": None, "sector_id": None, "weight": 0.01}]}
        now = datetime.fromisoformat(ds[-1] + "T22:00:00-03:00")
        with mock.patch.object(B, "universe", return_value=uni), mock.patch.object(config, "BRAPI_TOKEN", ""):
            d = B.build("IBOV", now=now)
        self.assertEqual(d["asof"], ds[-1])
        self.assertFalse(d["partial"])
        snap = d["snapshot"]["now"]
        self.assertEqual((snap["adv"], snap["dec"]), (4, 2))
        self.assertEqual(snap["above200"], round(4 / 6 * 100, 4))
        self.assertEqual(d["universe"]["with_data"], 6)
        self.assertEqual(len(d["dates"]), len(d["series"]["adv"]))
        self.assertEqual(len(d["dates"]), len(d["index"]["values"]))
        self.assertEqual(d["index"]["values"][-1], 100000.0 + (n - 1) * 10)
        rows = {r["ticker"]: r for r in d["members"]}
        self.assertTrue(rows["MEMB0"]["nh52"])
        self.assertTrue(rows["MEMB5"]["nl52"])
        self.assertIsNone(rows["NODATA3"]["last"])
        self.assertEqual(d["fetch"]["skipped"], "no_token")
        self.assertTrue(any("NODATA3" in x["pt"] for x in d["notes"]))
        json.dumps(d)                                               # serialisable as is

    def test_short_history_degrades(self):
        ds = days(40, "2026-09-01")
        for k in range(5):
            put(f"SHRT{k}", ds, [10.0 + (i if k % 2 else -i) * 0.01 for i in range(40)])
        uni = {"kind": "list", "code": "LIST", "name": "Lista", "portfolio_date": None, "stale": False,
               "rows": [{"ticker": f"SHRT{k}", "name": None, "sector": None, "sector_id": None, "weight": None} for k in range(5)]}
        with mock.patch.object(B, "universe", return_value=uni), mock.patch.object(config, "BRAPI_TOKEN", ""):
            d = B.build(tickers=["X"], now=datetime.fromisoformat(ds[-1] + "T22:00:00-03:00"))
        self.assertIsNone(d["snapshot"]["now"]["above200"])
        self.assertIsNone(d["snapshot"]["now"]["nh52"])
        self.assertIsNotNone(d["snapshot"]["now"]["above20"])
        self.assertTrue(any("Histórico curto" in x["pt"] for x in d["notes"]))


class UniverseTest(unittest.TestCase):
    def test_list_keeps_b3_only(self):
        u = B.universe(None, ["petr4", "AAPL.US", "VALE3", "PETR4", "^BVSP"], None)
        self.assertEqual([r["ticker"] for r in u["rows"]], ["PETR4", "VALE3"])
        self.assertEqual(u["skipped"], ["AAPL.US", "^BVSP"])

    def test_sector_filter(self):
        memb = {"index": "IBOV", "name": "Ibovespa", "date": "2026-11-09", "stale": False, "rows": [
            {"ticker": "ITUB4", "name": "ITAU", "sector": "Financ e Outros", "weight": 0.08},
            {"ticker": "PETR4", "name": "PETRO", "sector": "Petróleo, Gás e Biocombustíveis", "weight": 0.07}]}
        from personalbb_worker import members
        with mock.patch.object(members, "members", return_value=memb):
            u = B.universe("IBOV", None, "fin")
            self.assertEqual([r["ticker"] for r in u["rows"]], ["ITUB4"])
            self.assertEqual(u["kind"], "sector")
            with self.assertRaises(ValueError):
                B.universe("IBOV", None, "hea")


if __name__ == "__main__":
    unittest.main()
