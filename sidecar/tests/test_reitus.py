"""reitus.py: US REITs under the FII metric contract (trimmed companyfacts and screener fixtures, offline)."""
import _isolation  # noqa: F401  (first: pins the state and data dirs to a temp folder)

import importlib.util
import types
import unittest
from unittest import mock

from personalbb_worker import config, reitclass, reitus as R, store
from personalbb_worker.net import SourceError

TV_ROWS = [
    {"symbol": "NYSE:PLD", "name": "PLD", "description": "Prologis, Inc.", "close": 125.0, "currency": "USD",
     "market_cap_basic": 120e9, "dividends_yield_current": 3.2, "dps_common_stock_prim_issue_ttm": 4.0,
     "price_book_fq": 2.1, "total_debt_fq": 37e9, "total_assets_fq": 104e9, "enterprise_value_current": 160e9,
     "industry": "Real Estate Investment Trusts", "exchange": "NYSE"},
    {"symbol": "OTC:PLD", "name": "PLD", "description": "twin", "close": 1.0, "currency": "USD",
     "market_cap_basic": 1.0, "exchange": "OTC", "industry": "Real Estate Investment Trusts"},
    {"symbol": "NYSE:SPG", "name": "SPG", "description": "Simon", "close": 200.0, "currency": "USD",
     "market_cap_basic": 70e9, "dividends_yield_current": None, "dps_common_stock_prim_issue_ttm": None,
     "price_book_fq": None, "total_debt_fq": None, "total_assets_fq": None, "enterprise_value_current": None,
     "industry": "Real Estate Investment Trusts", "exchange": "NYSE"},
]


def fact(val, start, end, form="10-Q", filed=None):
    return {"val": val, "start": start, "end": end, "form": form, "filed": filed or end}


def point(val, end, form="10-Q", filed=None):
    return {"val": val, "end": end, "form": form, "filed": filed or end}


def usd(*facts, unit="USD"):
    return {"units": {unit: list(facts)}}


class Ttm(unittest.TestCase):
    def test_fiscal_year_plus_year_to_date(self):
        p = {("2025-01-01", "2025-12-31"): 100.0, ("2026-01-01", "2026-09-30"): 90.0, ("2025-01-01", "2025-09-30"): 70.0,
             ("2026-07-01", "2026-09-30"): 30.0}
        self.assertEqual(R.ttm(p), (120.0, "2026-09-30", "ytd"))

    def test_fiscal_year_alone(self):
        self.assertEqual(R.ttm({("2025-01-01", "2025-12-31"): 100.0}), (100.0, "2025-12-31", "fy"))

    def test_four_quarters_when_there_is_no_year_to_date_pair(self):
        p = {("2025-10-01", "2025-12-31"): 4.0, ("2025-07-01", "2025-09-30"): 3.0, ("2025-04-01", "2025-06-30"): 2.0,
             ("2025-01-01", "2025-03-31"): 1.0}
        self.assertEqual(R.ttm(p), (10.0, "2025-12-31", "4q"))

    def test_nothing(self):
        self.assertEqual(R.ttm({}), (None, None, None))
        self.assertEqual(R.ttm({("2026-07-01", "2026-09-30"): 3.0}), (None, None, None))


class Fundamentals(unittest.TestCase):
    def facts(self, gaap, dei=None):
        return {"facts": {"us-gaap": gaap, "dei": dei or {}}}

    def test_ffo_noi_and_balance_sheet(self):
        f = R.fundamentals(R.fixture_facts("PLD"))
        k = 1 + 0.78 - 0.74  # trailing twelve months = FY2025 + 2026 nine months - 2025 nine months
        self.assertAlmostEqual(f["net_income"], 3200e6 * k)
        self.assertAlmostEqual(f["ffo"], (3200 + 2500 - 700) * 1e6 * k)
        self.assertAlmostEqual(f["noi"], 6000e6 * k)
        self.assertEqual(f["period_end"], "2026-09-30")
        self.assertEqual((f["debt"], f["debt_how"], f["assets"], f["equity"]), (33000e6, "total", 95000e6, 56000e6))
        self.assertEqual(f["diluted_shares"], 950e6)

    def test_missing_depreciation_means_no_ffo_and_missing_gains_is_not_zero_data(self):
        gaap = {"NetIncomeLoss": usd(fact(100, "2025-01-01", "2025-12-31", "10-K"))}
        f = R.fundamentals(self.facts(gaap))
        self.assertIsNone(f["ffo"])
        self.assertIsNone(f["da"])
        self.assertIsNone(f["gains"])
        self.assertIsNone(f["noi"])
        gaap["DepreciationAndAmortization"] = usd(fact(40, "2025-01-01", "2025-12-31", "10-K"))
        self.assertEqual(R.fundamentals(self.facts(gaap))["ffo"], 140.0)

    def test_concept_priority_merge_and_abandoned_tags(self):
        gaap = {"NetIncomeLoss": usd(fact(100, "2025-01-01", "2025-12-31", "10-K")),
                "NetIncomeLossAvailableToCommonStockholdersBasic": usd(fact(90, "2025-01-01", "2025-12-31", "10-K")),
                "DepreciationAndAmortization": usd(fact(40, "2025-01-01", "2025-12-31", "10-K")),
                "GainLossOnSaleOfProperties": usd(fact(7, "2018-01-01", "2018-12-31", "10-K"))}
        f = R.fundamentals(self.facts(gaap))
        self.assertEqual(f["net_income"], 90.0)          # to common shareholders first
        self.assertIsNone(f["gains"])                    # last tagged in 2018: not a current value
        self.assertEqual(f["ffo"], 130.0)

    def test_restatement_and_debt_parts(self):
        gaap = {"NetIncomeLoss": usd(fact(100, "2025-01-01", "2025-12-31", "10-K", "2026-02-01"),
                                     fact(110, "2025-01-01", "2025-12-31", "10-K/A", "2026-05-01")),
                "UnsecuredDebt": usd(point(70, "2025-12-31", "10-K")),
                "SecuredDebt": usd(point(30, "2025-12-31", "10-K")),
                "Assets": usd(point(400, "2025-12-31", "10-K"), point(999, "2024-12-31", "8-K"))}
        f = R.fundamentals(self.facts(gaap))
        self.assertEqual(f["net_income"], 110.0)
        self.assertEqual((f["debt"], f["debt_how"]), (100.0, "UnsecuredDebt+SecuredDebt"))
        self.assertEqual(f["assets"], 400.0)

    def test_mortgage_reit_has_no_ffo_or_noi_and_adds_repo(self):
        gaap = {"NetIncomeLoss": usd(fact(10, "2025-01-01", "2025-12-31", "10-K")),
                "DepreciationAndAmortization": usd(fact(1, "2025-01-01", "2025-12-31", "10-K")),
                "LongTermDebt": usd(point(5, "2025-12-31", "10-K")),
                "SecuritiesSoldUnderAgreementsToRepurchase": usd(point(95, "2025-12-31", "10-K"))}
        f = R.fundamentals(self.facts(gaap), mortgage=True)
        self.assertIsNone(f["ffo"])
        self.assertIsNone(f["noi"])
        self.assertEqual(f["debt"], 100.0)


class Row(unittest.TestCase):
    def test_contract_keys_and_computed_values(self):
        q = R.parse_quote(TV_ROWS[0])
        sec = {"fund": R.fundamentals(R.fixture_facts("PLD"))}
        r = R.row("PLD", "Industrial REITs", q, sec, "2026-11-10T00:00:00+00:00")
        self.assertEqual(set(r) - {"method", "cls_label_pt", "gics"}, set(R.KEYS))
        self.assertEqual((r["cls_label"], r["cls_label_pt"]), ("Industrial & logistics", "Logístico e industrial"))
        self.assertEqual((r["cls"], r["currency"], r["price"]), ("IND", "USD", 125.0))
        f = sec["fund"]
        ffo_ps = f["ffo"] / f["diluted_shares"]
        self.assertAlmostEqual(r["ffo_ps_ttm"], ffo_ps)
        self.assertAlmostEqual(r["p_ffo"], 125.0 / ffo_ps)
        self.assertAlmostEqual(r["payout"], r["dist_ps_ttm"] / ffo_ps)
        self.assertAlmostEqual(r["nav_ps"], 56000 / 950)
        self.assertAlmostEqual(r["p_nav"], 125.0 / r["nav_ps"])
        self.assertAlmostEqual(r["ltv"], 33000 / 95000)
        self.assertAlmostEqual(r["ev"], 120e9 + 33000e6 - 1200e6)
        self.assertAlmostEqual(r["cap_rate"], r["noi_ttm"] / r["ev"])
        self.assertEqual(r["as_of"], "2026-09-30")
        self.assertTrue(r["method"]["p_nav"]["approx"])
        for k in ("affo_ps_ttm", "vacancy_phys", "vacancy_fin", "delinquency", "area_m2", "rent_m2", "top_asset_share",
                  "n_assets", "investors"):
            self.assertIsNone(r[k], k)

    def test_quote_only_row_is_partial_and_never_zero(self):
        q = R.parse_quote(TV_ROWS[0])
        r = R.row("PLD", "Industrial REITs", q, None, "2026-11-10T00:00:00+00:00")
        self.assertAlmostEqual(r["dy_12m"], 0.032)
        self.assertEqual(r["p_nav"], 2.1)
        self.assertIsNone(r["p_ffo"])
        self.assertIsNone(r["noi_ttm"])
        self.assertEqual(r["as_of"], "2026-11-10")
        empty = R.row("SPG", "Retail REITs", R.parse_quote(TV_ROWS[2]), {"error": "x"}, None)
        for k in ("p_nav", "dy_12m", "ltv", "debt", "nav_ps", "ev"):
            self.assertIsNone(empty[k], k)

    def test_classes_of_the_static_list(self):
        self.assertEqual(R.class_of("Self-Storage REITs"), "STO")
        self.assertEqual(R.class_of("Telecom Tower REITs"), "TWR")
        self.assertEqual(R.class_of("Data Center REITs"), "DC")
        self.assertEqual(R.class_of("Mortgage REITs"), "MTG")
        self.assertEqual(R.class_of("Hotel & Resort REITs"), "HOT")
        self.assertEqual(R.class_of("Other Specialized REITs"), "OTH")
        self.assertEqual(R.class_of("Health Care REITs"), "HLT")
        codes = {R.class_of(s) for s in R.US_REITS.values()}
        self.assertTrue({"IND", "OFF", "RET", "RES", "HOT", "HLT", "DC", "STO", "TWR", "TIM", "MTG", "DIV"} <= codes)


class Universe(unittest.TestCase):
    def setUp(self):
        self._clean()
        self.addCleanup(self._clean)

    def _clean(self):
        conn = store.db()
        conn.execute("DELETE FROM kv WHERE k LIKE 'reitus:%'")
        conn.commit()

    def test_parses_one_screener_answer_and_keeps_the_exchange_listing(self):
        with mock.patch.object(R.tvs, "scan", return_value=(3, TV_ROWS)) as scan, \
                mock.patch.object(R, "_gics_reits", return_value={}), mock.patch.object(config, "MODE", "live"):
            got = R.quotes()
            R.quotes()
        self.assertEqual(scan.call_count, 1)                    # cached
        self.assertEqual(got["quotes"]["PLD"]["name"], "Prologis, Inc.")
        self.assertEqual(sorted(got["quotes"]), ["PLD", "SPG"])

    def test_budget_bounds_the_sec_reads(self):
        rows = [{**TV_ROWS[2], "symbol": f"NYSE:{s}", "name": s, "market_cap_basic": m}
                for s, m in (("PLD", 3e9), ("SPG", 2e9), ("O", 1e9))]
        read = mock.Mock(side_effect=lambda cik: (R.fixture_facts("PLD"), {"fetched_at": "2026-11-10"}))
        with mock.patch.object(R.tvs, "scan", return_value=(3, rows)), mock.patch.object(R, "_gics_reits", return_value={}), \
                mock.patch.object(config, "MODE", "live"), mock.patch.object(R.edgar, "_headers", return_value={}), \
                mock.patch.object(R.edgar, "lookup", return_value={"cik": 1}), mock.patch.object(R.edgar, "companyfacts", read):
            first = R.universe(budget=2)
            second = R.universe(budget=2)
            cache_only = R.universe(budget=0)
        self.assertEqual((first["computed"], first["pending"]), (2, 1))
        self.assertEqual((second["computed"], second["pending"]), (3, 0))
        self.assertEqual(cache_only["computed"], 3)
        self.assertEqual(read.call_count, 3)
        self.assertEqual([r["symbol"] for r in first["rows"]], ["PLD", "SPG", "O"])

    def test_without_the_sec_contact_it_says_so_once(self):
        with mock.patch.object(R.tvs, "scan", return_value=(3, TV_ROWS)), mock.patch.object(R, "_gics_reits", return_value={}), \
                mock.patch.object(config, "MODE", "live"), \
                mock.patch.object(R.edgar, "_headers", side_effect=SourceError("SEC EDGAR", "defina SEC_USER_AGENT")), \
                mock.patch.object(R.edgar, "companyfacts") as facts:
            u = R.universe(budget=5)
            d = R.detail("PLD")
        facts.assert_not_called()
        self.assertEqual(len(u["errors"]), 1)
        self.assertEqual(u["pending"], 2)
        self.assertIn("SEC_USER_AGENT", d["sec_error"])
        self.assertIsNone(store.kv_get("reitus:sec:PLD"))

    def test_fixtures_mode_universe_sectors_and_detail(self):
        with mock.patch.object(config, "MODE", "fixtures"):
            u = R.universe()
            s = R.sectors()
            d = R.detail("o")
            with self.assertRaises(LookupError):
                R.detail("ZZZZ")
            with self.assertRaises(ValueError):
                R.universe(cls="XXX")
            only = R.universe(cls="mtg")
        self.assertEqual({r["symbol"] for r in u["rows"]}, {"PLD", "O", "EQR", "AMT", "NLY"})
        self.assertEqual(u["pending"], 0)
        self.assertEqual({r["cls"] for r in s["sectors"]}, {"IND", "RET", "RES", "TWR", "MTG", "ALL"})
        self.assertEqual(s["sectors"][-1]["count"], 5)
        ind = next(r for r in s["sectors"] if r["cls"] == "IND")
        self.assertEqual((ind["count"], ind["n"]["p_ffo"]), (1, 1))
        self.assertGreater(ind["median"]["p_ffo"], 0)
        self.assertIsNone(ind["median"]["vacancy_phys"])
        self.assertEqual((d["symbol"], d["cls"]), ("O", "RET"))
        self.assertIsNotNone(d["inputs"]["ffo"])
        self.assertEqual([r["symbol"] for r in only["rows"]], ["NLY"])
        self.assertIsNone(only["rows"][0]["p_ffo"])


class Compare(unittest.TestCase):
    def test_gaps_only_where_both_sides_have_the_median(self):
        br = [{"cls": "ALL", "count": 13, "median": {"p_nav": 0.85}},
              {"cls": "IND", "count": 10, "mcap": 5e9, "median": {"p_nav": 0.9, "dy_12m": 0.09, "cap_rate": None}},
              {"cls": "FOF", "count": 3, "median": {"p_nav": 0.8}}]
        us = [{"cls": "IND", "count": 8, "median": {"p_nav": 2.0, "dy_12m": 0.03, "p_ffo": 20.0}}]
        rows = R.compare(br, us)
        self.assertEqual([r["cls"] for r in rows], ["IND", "FOF", "ALL"])
        self.assertEqual((rows[0]["br"]["n"], rows[0]["br"]["mcap"], rows[2]["pt"]), (10, 5e9, "Todos"))
        self.assertAlmostEqual(rows[0]["gap"]["p_nav"], -1.1)
        self.assertAlmostEqual(rows[0]["gap"]["dy_12m"], 0.06)
        self.assertIsNone(rows[0]["gap"]["p_ffo"])
        self.assertIsNone(rows[1]["us"])

    def test_route_without_the_fii_module(self):
        with mock.patch.object(config, "MODE", "fixtures"), \
                mock.patch.object(R.importlib, "import_module", side_effect=ImportError("no module")):
            out = R.comparison()
        self.assertFalse(out["br"])
        self.assertIn("fiireit", out["br_note"])
        self.assertTrue(out["rows"])
        self.assertTrue(all(r["br"] is None for r in out["rows"]))

    def test_route_with_the_fii_module(self):
        fake = types.SimpleNamespace(sectors=lambda: {"sectors": [{"cls": "IND", "count": 2, "median": {"p_nav": 1.0}}]})
        with mock.patch.object(config, "MODE", "fixtures"), mock.patch.object(R.importlib, "import_module", return_value=fake):
            out = R.comparison()
        ind = next(r for r in out["rows"] if r["cls"] == "IND")
        self.assertIsNotNone(ind["gap"]["p_nav"])
        self.assertTrue(out["br"])

    @unittest.skipUnless(importlib.util.find_spec("personalbb_worker.fiireit"), "fiireit not in this tree")
    def test_against_the_real_fii_module(self):
        with mock.patch.object(config, "MODE", "fixtures"):
            out = R.comparison()
        self.assertTrue(out["br"], out["br_note"])
        both = [r for r in out["rows"] if r["br"] and r["us"]]
        self.assertTrue(any(r["gap"]["p_nav"] is not None for r in both))
        self.assertEqual(out["rows"][-1]["cls"], "ALL")


if __name__ == "__main__":
    unittest.main()
