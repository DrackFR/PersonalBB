"""AUCT (W2-4 / OB-1.4): US Treasury auctions (FiscalData + TreasuryDirect), MSPD maturity wall, Tesouro Nacional
auctions (BCB Selic). Fixtures in data_w2/ are trimmed copies of real responses captured on 2026-11-10."""

from _isolation import TMP as _TMP  # noqa: F401

import json
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from personalbb_worker import auctions
from personalbb_worker.sources import selic_leiloes as br
from personalbb_worker.sources import treasury_auctions as us

DATA = Path(__file__).resolve().parent / "data_w2"


def load(name):
    return json.loads((DATA / name).read_text("utf-8"))


def fd_rows():
    return [us.parse_fd(r) for r in load("fd_auctions.json")["data"]]


def td_rows():
    return [us.parse_td(r) for r in load("td_auctioned.json")]


class ParseUS(unittest.TestCase):
    def test_num_never_turns_missing_into_zero(self):
        self.assertIsNone(us.num("null"))
        self.assertIsNone(us.num(""))
        self.assertIsNone(us.num(None))
        self.assertEqual(us.num("0"), 0.0)
        self.assertEqual(us.num("2.770000"), 2.77)

    def test_ten_year_reopening(self):
        r = next(x for x in fd_rows() if x["term"] == "9-Year 10-Month")
        self.assertEqual((r["type"], r["original_term"], r["reopening"]), ("Note", "10-Year", True))
        self.assertEqual(auctions.series_key(r), "Note 10-Year")
        self.assertEqual(r["btc"], 2.77)
        # (108,995,289,900 − 926,290,200) / (39,926,321,900 − 926,290,200), SOMA outside the offering
        self.assertAlmostEqual(r["btc_computed"], 2.7710, places=4)
        self.assertTrue(r["btc_check"])
        self.assertAlmostEqual(r["indirect_pct"], 100 * 31063238000 / 38665438000, places=6)
        self.assertAlmostEqual(r["indirect_pct"] + r["direct_pct"] + r["dealers_pct"], 100, places=9)
        self.assertTrue(r["shares_check"])
        self.assertEqual(r["high_minus_median_bp"], 4.5)  # 5.300 − 5.255
        self.assertIsNone(r["tail"])

    def test_every_fiscaldata_result_checks(self):
        rows = [r for r in fd_rows() if r["has_results"]]
        self.assertEqual(len(rows), 8)
        self.assertTrue(all(r["btc_check"] for r in rows), [(r["term"], r["btc"], r["btc_computed"]) for r in rows])
        self.assertTrue(all(r["shares_check"] for r in rows))

    def test_kinds_and_rate_basis(self):
        rows = fd_rows()
        frn = next(r for r in rows if r["type"] == "FRN")
        self.assertEqual(frn["rate_basis"], "discount margin")
        bill = next(r for r in rows if r["type"] == "Bill")
        self.assertEqual(bill["rate_basis"], "discount rate")
        self.assertIsNotNone(bill["investment_rate"])
        tips = next(r for r in rows if r["type"] == "TIPS")
        self.assertFalse(tips["has_results"])  # FiscalData lags: listed with every result "null"
        self.assertIsNone(tips["btc"])
        self.assertIsNone(tips["high"])
        self.assertIsNone(tips["btc_check"])

    def test_treasurydirect_records(self):
        rows = td_rows()
        self.assertEqual({r["type"] for r in rows}, {"Bill", "Note", "FRN", "TIPS", "Bond"})
        for r in rows:
            self.assertTrue(r["btc_check"], (r["term"], r["btc"], r["btc_computed"]))
            self.assertTrue(r["shares_check"])
            self.assertEqual(r["source"], us.SOURCE_TD)
        tips = next(r for r in rows if r["type"] == "TIPS")
        self.assertEqual((tips["rate_basis"], tips["high"], tips["median"]), ("real yield", 2.367, 2.3))

    def test_merge_prefers_results_then_treasurydirect(self):
        a = us.finish({"cusip": "X", "auction_date": "2026-10-22", "btc": None, "high": None, "source": us.SOURCE})
        b = us.finish({"cusip": "X", "auction_date": "2026-10-22", "btc": 2.41, "high": 2.367, "source": us.SOURCE_TD,
                       "tendered_ex_soma": 2.41, "accepted_ex_soma": 1.0})
        c = us.finish({"cusip": "Y", "auction_date": "2026-10-01", "btc": 3.0, "high": 4.0, "source": us.SOURCE})
        out = us.merge([a, c], [b])
        self.assertEqual([r["cusip"] for r in out], ["X", "Y"])
        self.assertEqual(out[0]["source"], us.SOURCE_TD)

    def test_upcoming(self):
        up = [us.parse_upcoming(r) for r in load("td_upcoming.json")]
        self.assertEqual(up[0]["auction_date"], "2026-11-10")
        self.assertEqual((up[0]["type"], up[0]["term"], up[0]["offering"]), ("Note", "10-Year", 42e9))
        unannounced = [r for r in up if r["offering"] is None]
        self.assertTrue(unannounced and not any(r["announced"] for r in unannounced))


class ViewUS(unittest.TestCase):
    def test_view_says_tail_is_not_available(self):
        with mock.patch.object(us, "history", return_value=(fd_rows(), "2026-11-10T05:00:00+00:00", False)), \
             mock.patch.object(us, "recent", return_value=(td_rows(), "2026-11-10T05:00:00+00:00", False)), \
             mock.patch.object(us, "upcoming", return_value=([us.parse_upcoming(r) for r in load("td_upcoming.json")], None, False)):
            v = auctions.us_view({"years": "1"})
        self.assertFalse(v["tail_available"])
        self.assertTrue(any("Tail not computed" in n for n in v["notes"]))
        self.assertTrue(all(r["tail"] is None for r in v["auctions"]))
        self.assertEqual(v["checks"]["btc_mismatch"], [])
        self.assertEqual(v["checks"]["shares_mismatch"], 0)
        self.assertEqual(v["fiscaldata_last_results"], "2026-10-13")
        self.assertIn("Note 10-Year", v["demand"])
        self.assertEqual(len(v["upcoming"]), 4)
        with mock.patch.object(us, "history", return_value=(fd_rows(), None, False)), \
             mock.patch.object(us, "recent", side_effect=us.SourceError(us.SOURCE_TD, "HTTP 503")), \
             mock.patch.object(us, "upcoming", return_value=([], None, False)):
            v = auctions.us_view({"type": "Bill"})
        self.assertTrue(v["errors"])  # FiscalData alone still answers
        self.assertTrue(v["auctions"] and all(r["type"] == "Bill" for r in v["auctions"]))

    def test_fixtures_mode_is_refused(self):
        with mock.patch.object(us.config, "MODE", "fixtures"):
            with self.assertRaises(LookupError):
                us.history(1)

    def test_years_validated(self):
        with self.assertRaises(ValueError):
            auctions.us_view({"years": "x"})


class Mspd(unittest.TestCase):
    def test_frn_class_adds_up_to_unmatured_subtotal(self):
        m = us.parse_mspd(load("mspd_frn.json")["data"])
        self.assertEqual(m["record_date"], "2026-10-31")
        self.assertEqual(len(m["securities"]), 7)  # 7 FRN CUSIPs, tranches folded
        self.assertTrue(m["check"]["Floating Rate Notes"]["ok"])
        self.assertAlmostEqual(m["check"]["Floating Rate Notes"]["subtotal"], 621473.3481, places=3)
        self.assertAlmostEqual(m["total_marketable"], 32150190.7409981, places=3)

    def test_wall_buckets(self):
        secs = [{"class": "Notes", "maturity": "2026-11-15", "outstanding": 1000.0},
                {"class": "Bills Maturity Value", "maturity": "2026-11-19", "outstanding": 500.0},
                {"class": "Notes", "maturity": "2026-10-31", "outstanding": 9.0},   # already matured: dropped
                {"class": "Bonds", "maturity": "2040-02-15", "outstanding": 2000.0}]
        w = auctions.wall(secs, today=date(2026, 11, 10), months=12)
        self.assertEqual(w["months"], [{"period": "2026-11", "by_class": {"Notes": 1.0, "Bills Maturity Value": 0.5}, "total": 1.5}])
        self.assertEqual(w["years"], [{"period": "2040", "by_class": {"Bonds": 2.0}, "total": 2.0}])


class Selic(unittest.TestCase):
    def rows(self):
        return [br.parse(r) for r in load("selic_leiloes.json")["value"]]

    def test_parse(self):
        rows = self.rows()
        ltn = rows[0]
        self.assertEqual((ltn["title"], ltn["offer"], ltn["maturity"], ltn["date"]), ("LTN", "sale", "2028-01-01", "2026-11-05"))
        self.assertEqual((ltn["offered"], ltn["accepted"], ltn["rate_cut"], ltn["financial_mm"]), (150000, 150000, 14.3149, 149.9))
        self.assertEqual(ltn["accept_ratio"], 1.0)
        self.assertEqual(next(r for r in rows if r["code"] == "210100")["title"], "LFT")
        self.assertEqual(next(r for r in rows if r["code"] == "760199")["title"], "NTN-B")
        self.assertIn("buyback", {r["offer"] for r in rows})

    def test_no_award_is_not_a_zero_rate(self):
        z = next(r for r in self.rows() if r["accepted"] == 0)
        self.assertFalse(z["awarded"])
        self.assertIsNone(z["rate_cut"])
        self.assertIsNone(z["rate_avg"])
        self.assertIsNone(z["pu_cut"])
        self.assertEqual(z["accept_ratio"], 0.0)

    def test_url_names_every_parameter(self):
        u = br._url("2026-01-01", "2026-11-10")
        for p in br.PARAMS:
            self.assertIn(f"{p}=@{p}", u)
        self.assertIn("@dataMovimentoInicio='2026-01-01'", u)
        self.assertIn("$format=json", u)

    def test_demand_and_wall(self):
        rows = [
            {"offer": "sale", "audience": "TodoMercado", "title": "LTN", "date": "2026-11-05", "offered": 100.0, "accepted": 100.0,
             "financial_mm": 80.0, "rate_cut": 14.0, "maturity": "2028-01-01"},
            {"offer": "sale", "audience": "TodoMercado", "title": "LTN", "date": "2026-11-05", "offered": 100.0, "accepted": 50.0,
             "financial_mm": 40.0, "rate_cut": 15.0, "maturity": "2032-01-01"},
            {"offer": "sale", "audience": "TodoMercado", "title": "LTN", "date": "2026-11-05", "offered": 100.0, "accepted": 0.0,
             "financial_mm": 0.0, "rate_cut": None, "maturity": "2033-01-01"},
            {"offer": "buyback", "audience": "SomenteDealerApto", "title": "NTN-B", "date": "2026-10-27", "offered": 1.0,
             "accepted": 1.0, "financial_mm": 4264.4, "rate_cut": 7.46, "maturity": "2040-08-15"},
        ]
        d = auctions.br_demand(rows)
        self.assertEqual(list(d), ["LTN"])  # buybacks and dealer-only auctions are not demand
        p = d["LTN"][0]
        self.assertEqual((p["offered"], p["accepted"], p["lots"]), (300.0, 150.0, 3))
        self.assertAlmostEqual(p["accept_ratio"], 0.5)
        self.assertAlmostEqual(p["rate_cut_w"], (100 * 14 + 50 * 15) / 150)
        w = auctions.br_wall(rows, today=date(2026, 11, 10))
        self.assertEqual([x["year"] for x in w], ["2028", "2032"])
        self.assertAlmostEqual(w[0]["total"], 0.08)

    def test_view(self):
        with mock.patch.object(br, "year", return_value=(self.rows(), "2026-11-10T05:00:00+00:00", False)):
            v = auctions.br_view({"years": "1", "offer": "sale"})
        self.assertEqual(v["last_date"], "2026-11-05")
        self.assertTrue(all(r["offer"] == "sale" for r in v["auctions"]))
        self.assertTrue(any("no bid-to-cover" in n for n in v["notes"]))
        with self.assertRaises(ValueError):
            auctions.br_view({"audience": "x"})


if __name__ == "__main__":
    unittest.main()
