"""OPEC: estimate, required production and compliance (opecmarket.py)."""
import _isolation  # noqa: F401  (first: pins the state and data dirs to a temp folder)

import socket
import unittest
from unittest import mock

from personalbb_worker import config, opecmarket as O


class Math(unittest.TestCase):
    def test_estimate_stops_before_the_forecast(self):
        s = {"2026-10": 9.0, "2026-11": 9.5, "2026-12": 10.0}
        self.assertEqual(O.last_actual(s, "2026-12"), ("2026-11", 9.5))
        self.assertEqual(O.last_actual(s, None), ("2026-12", 10.0))
        self.assertEqual(O.last_actual({}, None), (None, None))

    def test_gap_uses_the_quota_month_or_the_newest_estimate(self):
        series = {"copr_sa": {"2025-11": 9.0, "2026-11": 9.5, "2026-12": 10.6}, "copr_ve": {"2026-11": 1.0, "2026-12": 1.1},
                  "copr_rs": {"2026-11": 9.1}}
        jodi = {"SA|CRUDEOIL|INDPROD": {"2026-08": 9000.0, "2026-09": 9200.0}}
        rows = {r["id"]: r for r in O.country_rows(series, "2026-12", jodi)}
        sa = rows["SA"]
        self.assertEqual((sa["mbd"], sa["y_mbd"], sa["jodi_month"], sa["jodi_mbd"]), (9.5, 0.5, "2026-09", 9.2))
        self.assertAlmostEqual(sa["gap_mbd"], 10.6 - 10.478)
        self.assertIsNone(rows["VE"]["quota_mbd"])
        self.assertIsNone(rows["VE"]["gap_mbd"])
        self.assertEqual(sa["quota_estimate_month"], "2026-12")
        self.assertEqual(rows["RU"]["quota_estimate_month"], "2026-11")   # no December estimate: the newest, labelled
        self.assertAlmostEqual(rows["RU"]["gap_mbd"], 9.1 - 9.949)
        self.assertEqual([r["id"] for r in O.country_rows(series, "2026-12", jodi)], ["SA", "VE", "RU"])

    def test_sources_side_by_side(self):
        series = {"copr_sa": {"2026-09": 9.0, "2026-10": 9.5, "2026-11": 10.0}, "copr_ve": {"2026-10": 1.0},
                  "copr_rs": {"2026-10": 9.1}, "copr_mx": {"2026-10": 1.6}}
        jodi = {"SA|CRUDEOIL|INDPROD": {"2026-09": 9200.0}, "VE|CRUDEOIL|INDPROD": {"2026-09": 900.0}}
        got = O.compare(series, "2026-11", jodi)
        self.assertEqual(got["months"], ["2026-09", "2026-10"])
        rows = {r["id"]: r for r in got["rows"]}
        self.assertEqual(sorted(rows), ["RU", "SA", "VE"])  # members and partners with a required production
        self.assertEqual(rows["SA"]["jodi"], [9.2, None])
        self.assertEqual(rows["SA"]["diff_month"], "2026-09")
        self.assertAlmostEqual(rows["SA"]["diff_mbd"], -0.2)
        self.assertAlmostEqual(rows["SA"]["eia_pct"], 9.5 / 10.478 * 100)
        self.assertAlmostEqual(rows["SA"]["jodi_pct"], 9.2 / 10.478 * 100)
        self.assertIsNone(rows["VE"]["eia_pct"])
        self.assertEqual(got["members_eia"], [None, 10.5])  # September lacks Venezuela
        self.assertEqual(got["members_jodi"], [10.1, None])
        self.assertEqual((got["members_reporting"], got["members"]), ([2, 0], 2))

    def test_route_offline(self):
        with mock.patch.object(config, "MODE", "fixtures"), \
                mock.patch.object(socket.socket, "connect", side_effect=AssertionError("network used")):
            got = O.h_opec({})
        self.assertTrue(got["fixture"] and got["totals"] and got["countries"])
        self.assertEqual(got["quota"]["month"], "2026-12")
        self.assertNotIn("kbd", got["quota"])
        self.assertEqual(len(got["compare"]["months"]), 6)
        self.assertTrue(got["compare"]["rows"])
        self.assertEqual((got["surveys"][0]["agency"], got["surveys"][0]["change_kbd"]), ("Reuters", -120.0))


class Surveys(unittest.TestCase):
    def test_figures_read_from_headlines(self):
        self.assertEqual(O.read_figure("OPEC+ output rose by 0.5 million barrels per day in October")["change_kbd"], 500.0)
        self.assertEqual(O.read_figure("OPEC production drops to 27.4 mb/d - Argus survey"), {"change_kbd": None, "level_mbd": 27.4})
        self.assertEqual(O.read_figure("OPEC output down 90,000 bpd")["change_kbd"], -90.0)
        self.assertEqual(O.read_figure("OPEC meets on output policy"), {"change_kbd": None, "level_mbd": None})

    def test_rows_keep_output_news_with_an_agency_or_figure(self):
        rows = O.survey_rows([{"date": "2026-12-02", "title": "OPEC oil output survey for November", "domain": "reuters.com"},
                              {"date": "2026-12-03", "title": "OPEC+ ministers agree to meet", "domain": "reuters.com"},
                              {"date": "2026-12-04", "title": "Opec production climbs 60,000 b/d: Platts", "domain": "spglobal.com"},
                              {"date": "2026-12-05", "title": "Opec production climbs 60,000 b/d: Platts!", "domain": "x.com"},
                              {"date": "2026-12-06", "title": "Oil prices rise 2%", "domain": "x.com"}])
        self.assertEqual([(r["date"], r["agency"], r["change_kbd"]) for r in rows],
                         [("2026-12-04", "S&P Global Platts", 60.0), ("2026-12-02", "Reuters", None)])


if __name__ == "__main__":
    unittest.main()
