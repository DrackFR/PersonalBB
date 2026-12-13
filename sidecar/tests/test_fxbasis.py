"""XCCY / FXFA / EFP / XNDF / OTC / BFIX / FIXI / XECR: the arithmetic and the routes, offline."""
import _isolation  # noqa: F401  (first: pins the state and data dirs to a temp folder)
import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import config, fxbasis, fxecr, fxem, fxfc, fxfix, fxintraday, fxndf, fxrates
from personalbb_worker.net import SourceError


def curve_of(rate, basis=None):
    fam = {"pts": [[y, rate, rate, 1, "2026-12-11"] for y in (0.01, 1.0, 30.0)], "source": "test", "index": "OIS", "asof": "2026-12-11"}
    return {"families": {"OIS": fam}, "basis": basis or [], "policy": {"value": rate, "date": "2026-12-01", "prev": None, "changed": None},
            "three": {"value": rate}, "ten": {"value": rate + 1}}


RATES = {"USD": 4.0, "EUR": 2.0, "JPY": 0.5, "BRL": 14.0, "MXN": 9.0}


def fake_curve(ccy, d):
    return curve_of(RATES.get(ccy, 5.0), basis=[[0.25, -3.0, 4, "2026-12-11"]] if ccy == "EUR" else None)


class ArithmeticTests(unittest.TestCase):
    def test_implied_basis_both_orientations(self):
        # EURUSD forward at parity: the euro's implied rate is its own
        f = 1.10 * fxrates.growth(4.0, 0.25) / fxrates.growth(2.0, 0.25)
        rate, bp = fxbasis.implied_basis(f, 1.10, 0.25, 4.0, 2.0, False)
        self.assertAlmostEqual(rate, 2.0, 9)
        self.assertAlmostEqual(bp, 0.0, 7)
        # USDJPY: a forward above parity pays more in yen
        parity = 150 * fxrates.growth(0.5, 0.5) / fxrates.growth(4.0, 0.5)
        _, bp = fxbasis.implied_basis(parity * 1.001, 150, 0.5, 4.0, 0.5, True)
        self.assertGreater(bp, 15)
        rate, _ = fxbasis.implied_basis(150 * fxrates.growth(0.5, 2) / fxrates.growth(4.0, 2), 150, 2.0, 4.0, 0.5, True)
        self.assertAlmostEqual(rate, 0.5, 9)  # compounding beyond a year

    def test_points_interpolate_from_zero_and_stop_after_the_last_expiry(self):
        pts = [(30, 0.3), (90, 0.9)]
        self.assertAlmostEqual(fxbasis.interp_points(pts, 15), 0.15)
        self.assertAlmostEqual(fxbasis.interp_points(pts, 60), 0.6)
        self.assertAlmostEqual(fxbasis.interp_points(pts, 120), 0.9)
        self.assertIsNone(fxbasis.interp_points(pts, 200))
        self.assertIsNone(fxbasis.interp_points([], 30))

    def test_thin_contracts_are_not_interpolated(self):
        rows = [{"date": "2026-01-31", "points": 1.0, "n_bars": 40}, {"date": "2026-02-28", "points": 9.0, "n_bars": 1},
                {"days": 60, "points": 2.0}]
        self.assertEqual(fxbasis.rows_by_days(rows, date(2026, 1, 1)), [(30, 1.0), (60, 2.0)])

    def test_matched_points_uses_common_bars_of_the_last_day(self):
        spot = {0: 1.0, 100000: 1.10, 100900: 1.11}
        future = {0: 2.0, 100000: 1.104, 100900: 1.115, 101800: 1.2}
        got = fxbasis.matched_points(future, spot, False)
        self.assertAlmostEqual(got["points"], 0.0045)
        self.assertEqual(got["n_bars"], 2)
        inv = fxbasis.matched_points({100900: 0.01}, {100900: 99.0}, True)
        self.assertAlmostEqual(inv["points"], 1.0)
        self.assertIsNone(fxbasis.matched_points({1: 1.0}, {2: 1.0}, False))


class RouteTests(unittest.TestCase):
    def setUp(self):
        rows = [{"label": "6EH27", "date": "2026-12-12", "days": 91, "points": 0.0055, "mid": 1.1055, "spot": 1.10, "n_bars": 90, "asof": "2026-12-11",
                 "symbol": "6EH27.CME"}]
        patches = [mock.patch.object(config, "MODE", "fixtures"), mock.patch.object(fxrates, "curve", fake_curve),
                   mock.patch.object(fxrates, "sdr_ndf", lambda b, q, d: None), mock.patch.object(fxrates, "b3_forwards", lambda d: None),
                   mock.patch.object(fxbasis, "spot_for", lambda b, q, d: {"value": 1.10, "date": d.isoformat(), "time": None, "source": "t"}),
                   mock.patch.object(fxbasis, "cme_points", lambda b, q, d, n=4: rows if (b, q) == ("EUR", "USD") else [])]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def test_fxfa_reports_market_parity_and_basis(self):
        got = fxbasis.fxfa({"date": "2026-12-11"}, "eurusd")
        self.assertEqual((got["pair"], got["forward_source"], got["family"]), ("EURUSD", "CME", "OIS"))
        row = next(r for r in got["rows"] if r["tenor"] == "3M")
        self.assertAlmostEqual(row["market"]["points"], 0.0055)
        self.assertGreater(row["parity"]["points"], 0)
        self.assertIsNotNone(row["basis_bp"])
        self.assertAlmostEqual(row["traded_basis_bp"], -3.0)
        self.assertIsNone(next(r for r in got["rows"] if r["tenor"] == "2Y")["market"])
        with self.assertRaises(ValueError):
            fxbasis.fxfa({}, "EURGBP")
        with self.assertRaises(ValueError):
            fxbasis.fxfa({"source": "XXX"}, "EURUSD")

    def test_xccy_keeps_traded_and_implied_apart(self):
        got = fxbasis.xccy({"date": "2026-12-11"})
        eur = next(r for r in got["rows"] if r["ccy"] == "EUR")
        self.assertEqual(eur["traded"]["3M"]["bp"], -3.0)
        self.assertIn("3M", eur["implied"])
        self.assertEqual(eur["forward_source"], "CME")

    def test_efp_row_has_fair_and_rich(self):
        got = fxbasis.efp({"date": "2026-12-11"})
        eur = got["groups"][0]
        c = eur["contracts"][0]
        self.assertEqual((eur["root"], c["contract"], c["efp"]), ("6E", "6EH27", 0.0055))
        self.assertAlmostEqual(c["rich"], c["efp"] - c["efp_fair"])
        self.assertIsNone(c["volume"])  # no quote: empty, never zero


class NdfTests(unittest.TestCase):
    def test_composite_tenors_and_change(self):
        def ndf(b, q, d):
            if q != "BRL" or d < date(2026, 12, 10):
                return None
            session = "2026-12-11" if d >= date(2026, 12, 11) else "2026-12-10"
            shift = 0.01 if session == "2026-12-11" else 0.0
            s = date.fromisoformat(session)
            rows = [{"date": (s + timedelta(days=n)).isoformat(), "points": p + shift, "mid": 5 + p, "lo": 5.0, "hi": 5.2, "n": 40, "usd": 1e8}
                    for n, p in ((30, 0.04), (92, 0.12), (365, 0.45))]
            return {"rows": rows, "date": session, "source": "DTCC", "url": "u"}

        with mock.patch.object(config, "MODE", "fixtures"), mock.patch.object(fxrates, "sdr_ndf", ndf), \
                mock.patch.object(fxrates, "curve", fake_curve), \
                mock.patch.object(fxbasis, "spot_for", lambda b, q, d: {"value": 5.0, "date": d.isoformat(), "time": None, "source": "t"}):
            got = fxndf.matrix({"date": "2026-12-11"})
            row = next(r for r in got["rows"] if r["ccy"] == "BRL")
            self.assertEqual((row["session"], row["prev_session"]), ("2026-12-11", "2026-12-10"))
            self.assertAlmostEqual(row["tenors"]["1M"]["points"], 0.05)
            self.assertAlmostEqual(row["tenors"]["1M"]["change"], 0.01)
            self.assertGreater(row["tenors"]["3M"]["yield"], 4.0)
            self.assertNotIn("9M", {k for k, v in row["tenors"].items() if v["points"] is None})
            one = fxndf.one({"date": "2026-12-11", "sessions": "3"}, "brl")
            self.assertEqual([h["session"] for h in one["history"]], ["2026-12-10", "2026-12-11"])
            self.assertEqual(one["expiries"][0]["days"], 30)
            with self.assertRaises(ValueError):
                fxndf.one({}, "EUR")


class IntradayTests(unittest.TestCase):
    def test_clocks_follow_daylight_saving(self):
        self.assertEqual((fxintraday.utc_offset("uk", date(2026, 7, 1)), fxintraday.utc_offset("uk", date(2026, 12, 1))), (1, 0))
        self.assertEqual((fxintraday.utc_offset("ny", date(2026, 3, 7)), fxintraday.utc_offset("ny", date(2026, 3, 9))), (-5, -4))
        self.assertEqual(fxintraday.utc_offset("eu", date(2026, 10, 24)), 2)
        self.assertEqual(fxintraday.utc_offset("eu", date(2026, 10, 25)), 1)
        t = fxintraday.local_to_utc("uk", date(2026, 7, 1), 16, 0)
        self.assertEqual(t % 86400, 15 * 3600)

    def test_window_averages_the_bars_closing_around_the_time(self):
        rows = [[60 * i, float(i)] for i in range(20)]  # bar i closes at 60 * (i + 1)
        v, n = fxintraday.fix_at(rows, 60, 600)
        self.assertEqual(n, 5)  # closes at 480 .. 720
        self.assertAlmostEqual(v, 9.0)
        self.assertEqual(fxintraday.fix_at(rows, 60, 100000), (None, 0))

    def test_interval_by_age(self):
        today = date(2026, 12, 11)
        self.assertEqual(fxintraday.interval_for(today, today), "1m")
        self.assertEqual(fxintraday.interval_for(today - timedelta(days=40), today), "5m")
        with self.assertRaises(ValueError):
            fxintraday.interval_for(today - timedelta(days=90), today)

    def test_routes_offline(self):
        day = date.today()
        while day.weekday() >= 5:
            day -= timedelta(days=1)
        fc = {"knots": [[7, 1.101, "CIP"], [400, 1.13, "CIP"]], "family": "OIS", "sources": ["t"], "asof": "2026-12-11"}
        with mock.patch.object(config, "MODE", "fixtures"), mock.patch.object(fxrates, "forward_curve", lambda b, q, d, s: fc):
            got = fxintraday.intraday({"pair": "EUR/USD", "date": day.isoformat()})
            self.assertEqual((got["pair"], got["interval"], len(got["half_hours"])), ("EURUSD", "1m", 48))
            self.assertEqual([n["id"] for n in got["named"]][:2], ["tokyo", "ecb"])
            self.assertNotIn("ptax", [n["id"] for n in got["named"]])  # PTAX only for real pairs
            fwd = fxintraday.forwards({"pair": "EURUSD", "date": day.isoformat(), "at": "1600"})
            self.assertEqual(fwd["utc"], "16:00")
            self.assertTrue(fwd["rows"])
            fix = fxintraday.fixi({"pair": "USDBRL", "date": day.isoformat()})
            self.assertIn("ptax", [r["source"] for r in fix["official"]])
            self.assertTrue(fix["computed"])
            with self.assertRaises(ValueError):
                fxintraday.forwards({"pair": "EURUSD", "at": "2500"})


class MonitorTests(unittest.TestCase):
    def test_moves_drop_one_day_bad_ticks(self):
        rows = [(f"2026-12-{d:02d}", v) for d, v in zip(range(1, 10), (100, 101, 90, 101, 102, 103, 104, 105, 106))]
        kept = [v for _, v in fxem.despike(rows)]
        self.assertNotIn(90, kept)
        self.assertEqual(kept[-1], 106)
        m = fxem.moves(rows, "2026-12-09")
        self.assertAlmostEqual(m["1d"], 106 / 105 - 1)
        self.assertIsNone(m["1y"])
        self.assertIsNone(fxem.moves(rows[:1], "2026-12-09"))

    def test_official_series_replaces_yahoo_for_noisy_currencies(self):
        tbl = {"2026-12-10": {"USD": 3.46, "PEN": 1.0}, "2026-12-11": {"USD": 3.47, "PEN": 1.0}}
        with mock.patch.object(config, "MODE", "live"), mock.patch.object(fxfix, "table", lambda src, days: tbl), \
                mock.patch.object(fxem, "_bars", mock.Mock(side_effect=AssertionError("Yahoo not read"))):
            rows, source = fxem.history_of("PEN", date(2026, 12, 11), [])
        self.assertEqual((rows[-1], source), (("2026-12-11", 3.47), "BCRP (Peru)"))
        errors: list[str] = []
        with mock.patch.object(config, "MODE", "live"), mock.patch.object(fxfix, "table", mock.Mock(side_effect=SourceError("TRM", "offline"))), \
                mock.patch.object(fxem, "_bars", lambda c, d: []):
            self.assertEqual(fxem.history_of("COP", date(2026, 12, 11), errors), ([], "Yahoo Finance"))
        self.assertEqual(len(errors), 1)

    def test_monitor_and_forecast_table_offline(self):
        fail = mock.Mock(side_effect=SourceError("x", "offline"))
        with mock.patch.object(config, "MODE", "fixtures"), mock.patch.object(fxrates, "curve", fake_curve), \
                mock.patch.object(fxrates, "sdr_ndf", lambda b, q, d: None):
            got = fxem.monitor({"region": "LATAM"})
            self.assertEqual({r["region"] for r in got["rows"]}, {"LATAM"})
            self.assertTrue(all(r["spot"] for r in got["rows"]))
            with self.assertRaises(ValueError):
                fxem.monitor({"region": "MARS"})
            bars = {"bars": [("2026-12-11", 5.0, 5, 5)]}
            with mock.patch.object(fxfc, "bars_to", lambda b, q, d: bars), mock.patch.multiple(
                    fxfc, eo_latest=fail, weo_latest=fail, focus_series=fail, top5_series=fail, spf_rounds=fail, mpd_exercises=fail, rem_history=fail):
                table = fxecr.table({"region": "LATAM", "date": date.today().isoformat()})
        brl = next(r for r in table["rows"] if r["pair"] == "USDBRL")
        self.assertEqual({s["kind"] for s in brl["sources"]}, {"bank"})
        self.assertEqual({s["id"] for s in brl["sources"]}, {"BANK_ING", "BANK_SCOTIA"})
        self.assertEqual(len(brl["median"]), len(table["horizons"]))
        self.assertTrue(table["publications"])


if __name__ == "__main__":
    unittest.main()
