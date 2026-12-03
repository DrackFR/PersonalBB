"""SURP: point-in-time consensus capture, surprises and asset reaction, on synthetic calendars (no network)."""

from _isolation import TMP as _TMP  # noqa: F401

import json
import unittest
from datetime import date, datetime, timedelta, timezone

from personalbb_worker import surprise as S


def utc(*a) -> datetime:
    return datetime(*a, tzinfo=timezone.utc)


def ev(key="IPCA", country="BR", day="2026-11-10", at="2026-11-10T12:00:00Z", consensus=None, actual=None, xcheck=None,
       title=("IPCA", "IPCA"), kind="release", **kw):
    return {"id": f"x:{key}:{day}", "key": key, "country": country, "date": day, "at": at, "title": list(title), "kind": kind,
            "importance": 3, "source": "IBGE", "ref": kw.pop("ref", "10/2026"), "consensus": consensus, "actual": actual,
            "xcheck": xcheck, "prior": None, **kw}


class _DB(unittest.TestCase):
    def setUp(self):
        self.conn = S._db()
        self.conn.execute("DELETE FROM surprise_consensus")
        self.conn.execute("DELETE FROM surprise_release")
        self.conn.commit()

    def snaps(self, rid):
        return [dict(r) for r in self.conn.execute("SELECT * FROM surprise_consensus WHERE rid=? ORDER BY source", (rid,))]

    def rel(self, rid):
        return dict(self.conn.execute("SELECT * FROM surprise_release WHERE rid=?", (rid,)).fetchone())


class TimeZones(unittest.TestCase):
    def test_brt_has_no_dst(self):
        self.assertEqual(S.local_to_utc(date(2026, 1, 15), "09:00", "BRT"), utc(2026, 1, 15, 12, 0))
        self.assertEqual(S.local_to_utc(date(2026, 7, 15), "18:30", "BRT"), utc(2026, 7, 15, 21, 30))

    def test_et_dst_boundaries(self):
        # 2026: DST from Sunday 8 March to Sunday 1 November
        self.assertEqual(S.local_to_utc(date(2026, 3, 6), "08:30", "ET"), utc(2026, 3, 6, 13, 30))   # EST
        self.assertEqual(S.local_to_utc(date(2026, 3, 9), "08:30", "ET"), utc(2026, 3, 9, 12, 30))   # EDT
        self.assertEqual(S.local_to_utc(date(2026, 10, 30), "08:30", "ET"), utc(2026, 10, 30, 12, 30))
        self.assertEqual(S.local_to_utc(date(2026, 11, 2), "08:30", "ET"), utc(2026, 11, 2, 13, 30))

    def test_cutoff_without_published_time(self):
        self.assertEqual(S.cutoff_at({"at": None, "date": "2026-11-10", "country": "BR"}), "2026-11-10T03:00:00Z")
        self.assertEqual(S.cutoff_at({"at": None, "date": "2026-07-10", "country": "US"}), "2026-07-10T04:00:00Z")
        self.assertEqual(S.cutoff_at({"at": None, "date": "2026-12-10", "country": "US"}), "2026-12-10T05:00:00Z")
        self.assertEqual(S.cutoff_at({"at": None, "date": "2026-12-10", "country": "JP"}), "2026-12-09T10:00:00Z")
        self.assertEqual(S.cutoff_at({"at": "2026-12-10T13:30:00Z", "date": "2026-12-10", "country": "US"}), "2026-12-10T13:30:00Z")


class Capture(_DB):
    def test_snapshot_before_release_then_frozen(self):
        c1 = {"value": 0.30, "unit": "% a.m.", "source": "Focus", "resp": 80, "date": "2026-11-06"}
        st = S.record(self.conn, [ev(consensus=c1)], utc(2026, 11, 9, 15, 0))
        self.assertEqual(st["snapshots"], 1)
        rid = "BR:IPCA@2026-11-10"
        # a later pre-release capture replaces it (the LAST snapshot before the release is kept)
        c2 = {**c1, "value": 0.32}
        S.record(self.conn, [ev(consensus=c2)], utc(2026, 11, 10, 11, 0))
        s = self.snaps(rid)[0]
        self.assertEqual((s["value"], s["captured_at"], s["n_captures"], s["origin"]), (0.32, "2026-11-10T11:00:00Z", 2, "capture"))
        self.assertEqual(s["first_captured_at"], "2026-11-09T15:00:00Z")
        self.assertEqual(json.loads(s["detail"])["resp"], 80)
        # inside the guard window and after the release: never written
        S.record(self.conn, [ev(consensus={**c1, "value": 0.99})], utc(2026, 11, 10, 11, 59, 30))
        S.record(self.conn, [ev(consensus={**c1, "value": 0.50})], utc(2026, 11, 10, 12, 0))
        st = S.record(self.conn, [ev(consensus={**c1, "value": 0.50})], utc(2026, 11, 10, 15, 0))
        self.assertEqual(st["late"], 1)
        self.assertEqual(self.snaps(rid)[0]["value"], 0.32)

    def test_us_release_dst_cutoff(self):
        # CPI 08:30 ET on 2026-11-02 (after the DST end) = 13:30Z; a capture at 12:45Z is still before it
        at = S.local_to_utc(date(2026, 11, 2), "08:30", "ET")
        e = ev(key="CPI", country="US", day="2026-11-02", at=S._iso(at), title=("CPI", "CPI"),
               consensus={"value": 0.2, "unit": "%", "source": "TradingView"}, xcheck={"value": 0.3, "unit": "%", "source": "ForexFactory"})
        S.record(self.conn, [e], utc(2026, 11, 2, 12, 45))
        got = {s["source"]: s["value"] for s in self.snaps("US:CPI@2026-11-02")}
        self.assertEqual(got, {"TradingView": 0.2, "ForexFactory": 0.3})
        st = S.record(self.conn, [e], utc(2026, 11, 2, 13, 30))
        self.assertEqual(st["snapshots"], 0)

    def test_actual_only_after_release_first_print_kept(self):
        rid = "BR:IPCA@2026-11-10"
        a = {"value": 0.4, "unit": "% a.m.", "period": "2026-10-01"}
        S.record(self.conn, [ev(actual=a)], utc(2026, 11, 10, 11, 0))
        self.assertIsNone(self.rel(rid)["actual"])
        S.record(self.conn, [ev(actual=a)], utc(2026, 11, 10, 12, 15))
        S.record(self.conn, [ev(actual={**a, "value": 0.45})], utc(2026, 11, 12, 12, 0))  # revision: ignored
        r = self.rel(rid)
        self.assertEqual((r["actual"], r["actual_seen_at"], r["actual_origin"]), (0.4, "2026-11-10T12:15:00Z", "capture"))

    def test_stale_series_actual_skipped(self):
        a = {"value": 0.2, "unit": "% m/m", "period": "2026-09-01"}
        S.record(self.conn, [ev(key="CPI", country="US", day="2026-10-15", at="2026-10-15T12:30:00Z", actual=a)], utc(2026, 10, 15, 14))
        # the next release shows the same period: FRED not updated yet
        st = S.record(self.conn, [ev(key="CPI", country="US", day="2026-11-13", at="2026-11-13T13:30:00Z", actual=a)], utc(2026, 11, 13, 14))
        self.assertEqual(st["stale_actuals"], 1)
        self.assertIsNone(self.rel("US:CPI@2026-11-13")["actual"])

    def test_stale_series_prior_is_not_a_revision(self):
        # FRED CPI ends at Sep before the 13 Nov release: morning prior = Sep (correct); after 13:30Z with the series not
        # updated the row shows actual = Sep (stale) and prior = Aug, which must not land in prior_revised.
        rid = "US:CPI@2026-11-13"
        aug = {"value": 0.30, "unit": "% m/m", "period": "2026-08-01"}
        sep = {"value": 0.1994, "unit": "% m/m", "period": "2026-09-01"}
        oct_ = {"value": 0.199, "unit": "% m/m", "period": "2026-10-01"}
        nov_ = {"value": 0.25, "unit": "% m/m", "period": "2026-11-01"}
        S.record(self.conn, [ev(key="CPI", country="US", day="2026-10-15", at="2026-10-15T12:30:00Z", prior=aug, actual=sep)],
                 utc(2026, 10, 15, 14))
        nov = dict(key="CPI", country="US", day="2026-11-13", at="2026-11-13T13:30:00Z")
        S.record(self.conn, [ev(**nov, prior=sep)], utc(2026, 11, 12, 15))
        S.record(self.conn, [ev(**nov, prior=sep)], utc(2026, 11, 13, 11))
        st = S.record(self.conn, [ev(**nov, prior=aug, actual=sep)], utc(2026, 11, 13, 13, 35))
        self.assertEqual(st["stale_actuals"], 1)
        r = self.rel(rid)
        self.assertEqual((r["prior"], r["prior_revised"], r["actual"]), (0.1994, None, None))
        S.record(self.conn, [ev(**nov, prior=sep, actual=oct_)], utc(2026, 11, 13, 14, 30))
        r = self.rel(rid)
        self.assertEqual((r["prior"], r["prior_revised"], r["actual"]), (0.1994, None, 0.199))
        # first seen only after the cut-off with the stale series: no prior stored until the series catches up
        dec = dict(key="CPI", country="US", day="2026-12-10", at="2026-12-10T13:30:00Z")
        S.record(self.conn, [ev(**dec, prior=sep, actual=oct_)], utc(2026, 12, 10, 14))
        self.assertIsNone(self.rel("US:CPI@2026-12-10")["prior"])
        S.record(self.conn, [ev(**dec, prior=oct_, actual=nov_)], utc(2026, 12, 10, 15))
        r = self.rel("US:CPI@2026-12-10")
        self.assertEqual((r["prior"], r["prior_revised"], r["actual"]), (0.199, None, 0.25))

    def test_rescheduled_earlier_invalidates_late_snapshot(self):
        c = {"value": 1.0, "unit": "%", "source": "TradingView"}
        S.record(self.conn, [ev(at="2026-11-10T15:00:00Z", consensus=c)], utc(2026, 11, 10, 13, 0))
        S.record(self.conn, [ev(at="2026-11-10T12:00:00Z")], utc(2026, 11, 10, 14, 0))  # moved to 12:00Z
        row = S.history(self.conn, "BR:IPCA")[0]
        self.assertIsNone(row["consensus"])
        self.assertEqual(row["invalid_snapshots"], 1)

    def test_market_rows_get_title_ids_and_skip_non_releases(self):
        es = [ev(key=None, country="US", day="2026-11-12", at="2026-11-12T13:30:00Z", title=("Core Inflation Rate MoM",) * 2,
                 consensus={"value": 0.3, "unit": "%", "source": "TradingView"}),
              ev(key="FOCUS", kind="survey", at=None), ev(key="COPOM_ATA", kind="minutes")]
        st = S.record(self.conn, es, utc(2026, 11, 11))
        self.assertEqual(st["releases"], 1)
        self.assertEqual(self.snaps("US:tv:core-inflation-rate-mom@2026-11-12")[0]["value"], 0.3)


class Surprises(unittest.TestCase):
    def rows(self, ss):
        return [{"actual": 1.0 + x, "actual_unit": "%", "consensus": {"value": 1.0, "unit": "% m/m"}} for x in ss]

    def test_too_few_points_is_null(self):
        out = S.surprises(self.rows([0.1, -0.1, 0.2]), min_n=8)
        self.assertTrue(all(r["z"] is None for r in out))
        self.assertAlmostEqual(out[2]["s"], 0.2)

    def test_z_uses_only_earlier_surprises(self):
        ss = [0.1, -0.1, 0.2, -0.2, 0.1, -0.1, 0.3, -0.3, 0.5]
        out = S.surprises(self.rows(ss), min_n=8)
        self.assertIsNone(out[7]["z"])
        sd = S.sample_sd(ss[:8])
        self.assertEqual(out[8]["n_prev"], 8)
        self.assertAlmostEqual(out[8]["z"], 0.5 / sd)

    def test_units_must_agree_and_missing_values(self):
        out = S.surprises([{"actual": 150.0, "actual_unit": "Δ mil", "consensus": {"value": 0.15, "unit": "M"}},
                           {"actual": 150.0, "actual_unit": "Δ mil", "consensus": {"value": 140.0, "unit": "mil"}},
                           {"actual": None, "actual_unit": None, "consensus": {"value": 1.0, "unit": "%"}},
                           {"actual": 1.0, "actual_unit": "%", "consensus": None}])
        self.assertEqual([r["reason"] for r in out], ["units", None, "no_actual", "no_consensus"])
        self.assertEqual(out[1]["s"], 10.0)

    def test_source_preference(self):
        snaps = [{"source": "TradingView", "origin": "capture", "captured_at": "2026-11-10T10:00:00Z", "value": 1},
                 {"source": "Focus", "origin": "capture", "captured_at": "2026-11-10T13:00:00Z", "value": 2},  # after cut-off
                 {"source": "ForexFactory", "origin": "capture", "captured_at": "2026-11-10T09:00:00Z", "value": 3}]
        self.assertEqual(S.pick_consensus(snaps, "2026-11-10T12:00:00Z")["source"], "TradingView")


class Backfill(_DB):
    def test_focus_publication_rule(self):
        # survey Friday 2026-11-06 -> public Monday 2026-11-09 08:30 BRT = 11:30Z
        self.assertEqual(S.focus_public_at("2026-11-06"), utc(2026, 11, 9, 11, 30))
        # a Monday holiday moves it to Tuesday (2026-11-02, Finados, is a holiday; survey 2026-10-30)
        self.assertEqual(S.focus_public_at("2026-10-30"), utc(2026, 11, 3, 11, 30))
        pts = {"2026-10-30": {"Mediana": 0.1}, "2026-11-06": {"Mediana": 0.2}, "2026-11-09": {"Mediana": 0.9}}
        self.assertEqual(S.focus_asof(pts, utc(2026, 11, 10, 12))[0], "2026-11-06")   # Tuesday IPCA
        self.assertEqual(S.focus_asof(pts, utc(2026, 11, 9, 11, 0))[0], "2026-10-30")  # before Monday's report
        self.assertIsNone(S.focus_asof({"2026-08-01": {"Mediana": 0.1}}, utc(2026, 11, 10, 12)))  # too old

    def test_backfill_is_labelled_and_never_replaces_a_capture(self):
        live = ev(day="2026-11-10", consensus={"value": 0.30, "unit": "% a.m.", "source": "Focus"})
        S.record(self.conn, [live], utc(2026, 11, 9))
        now = utc(2026, 11, 20)
        out = S.store_backfill(self.conn, live, {"source": "Focus", "value": 0.99, "unit": "% a.m.", "asof": "2026-11-06"},
                               {"value": 0.4, "unit": "% a.m.", "period": "2026-10-01", "source": "SGS 433"}, "backfill:focus", now)
        self.assertEqual((out["consensus"], out["actual"]), (0, 1))
        self.assertEqual(self.snaps("BR:IPCA@2026-11-10")[0]["origin"], "capture")
        old = ev(day="2026-10-09", at="2026-10-09T12:00:00Z", ref="09/2026")
        S.store_backfill(self.conn, old, {"source": "Focus", "value": 0.2, "unit": "% a.m.", "asof": "2026-10-02"},
                         {"value": 0.25, "unit": "% a.m.", "period": "2026-09-01", "source": "SGS 433"}, "backfill:focus", now)
        s = self.snaps("BR:IPCA@2026-10-09")[0]
        self.assertEqual((s["origin"], s["asof"], s["value"]), ("backfill:focus", "2026-10-02", 0.2))
        self.assertEqual(self.rel("BR:IPCA@2026-10-09")["actual_origin"], "backfill:focus")
        h = S.history(self.conn, "BR:IPCA")
        self.assertEqual([r["date"] for r in h], ["2026-10-09", "2026-11-10"])
        self.assertAlmostEqual(h[0]["s"], 0.05)
        self.assertAlmostEqual(h[1]["s"], 0.1)
        self.assertEqual(h[1]["consensus"]["origin"], "capture")

    def test_official_units(self):
        self.assertEqual(S.official_unit("US", "CPI"), "% m/m")
        self.assertEqual(S.official_unit("US", "PAYROLL"), "Δ mil")
        self.assertEqual(S.official_unit("BR", "COPOM"), "% a.a.")
        self.assertEqual(S.official_unit("BR", "IPCA"), "% a.m.")


class Reaction(unittest.TestCase):
    bars = [("2026-11-06", 100.0), ("2026-11-09", 101.0), ("2026-11-10", 99.99), ("2026-11-11", 103.0)]

    def test_release_before_close_uses_same_day(self):
        r = S.daily_reaction(self.bars, utc(2026, 11, 10, 12), ("17:00", "BRT"), "ret")
        self.assertEqual((r["base"], r["d0_day"], r["d1_day"]), ("2026-11-09", "2026-11-10", "2026-11-11"))
        self.assertAlmostEqual(r["d0"], (99.99 / 101 - 1) * 100)

    def test_release_after_close_uses_next_day(self):
        r = S.daily_reaction(self.bars, utc(2026, 11, 10, 21, 30), ("17:00", "BRT"), "ret")  # Copom 18:30 BRT
        self.assertEqual((r["base"], r["d0_day"]), ("2026-11-10", "2026-11-11"))
        self.assertIsNone(r["d1"])

    def test_bp_and_et_close(self):
        bars = [("2026-11-12", 4.10), ("2026-11-13", 4.18)]
        r = S.daily_reaction(bars, utc(2026, 11, 13, 13, 30), ("15:00", "ET"), "bp")
        self.assertAlmostEqual(r["d0"], 8.0)

    def test_gap_too_long_is_none(self):
        self.assertIsNone(S.daily_reaction([("2026-10-01", 1.0), ("2026-11-20", 2.0)], utc(2026, 11, 10, 12), ("17:00", "BRT"), "ret"))

    def test_intraday(self):
        t0 = utc(2026, 11, 10, 12).timestamp()
        bars = [{"time": t0 - 600 + 300 * i, "close": 100 + i} for i in range(16)]
        r = S.intraday_reaction(bars, t0, 300, "ret")
        self.assertAlmostEqual(r["i30"], (107 / 101 - 1) * 100)
        self.assertAlmostEqual(r["i60"], (113 / 101 - 1) * 100)

    def test_di1_contract_and_correlation(self):
        self.assertEqual(S.di1_contract("2026-03-10"), "DI1F27")
        self.assertEqual(S.di1_contract("2026-06-30"), "DI1F27")
        self.assertEqual(S.di1_contract("2026-07-01"), "DI1F28")
        self.assertIsNone(S.correlation([1, 2], [1, 2]))
        self.assertAlmostEqual(S.correlation([1, 2, 3], [2, 4, 6]), 1.0)


if __name__ == "__main__":
    unittest.main()
