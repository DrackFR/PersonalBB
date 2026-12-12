"""FII as REIT (fiireit.py): FFO/AFFO/EV/cap-rate math, class refinement, aggregates, spread, history panel budget,
route shapes in fixtures mode, missing -> None."""
import _isolation  # noqa: F401  (first: pins the state and data dirs to a temp folder)

import json
import re
import unittest
from datetime import date
from unittest import mock

from personalbb_worker import config, fiireit as F, store
from personalbb_worker.net import SourceError

FUND = {"symbol": "TEST11", "name": "Teste FII", "cnpj": "11.111.111/0001-11", "segment": "Logística",
        "segment_type": "tijolo", "price": 100.0, "nav_per_share": 110.0, "p_vp": 0.91, "dy_12m": 0.10,
        "investors": 1000.0}


def q(net, cash, rent=10.0, fv=0.0, sale=(0.0, 0.0), dist=None, shares=10.0, **kw):
    return {"net_income": net, "net_cash": cash, "rent": rent, "prop_expenses": -1.0, "fv_property": fv,
            "sale_revenue": sale[0], "sale_cost": sale[1], "sale_revenue_cash": sale[0], "sale_cost_cash": sale[1],
            "dist_std": dist, "shares": shares, **kw}


def four_quarters():
    """2026Q1–Q4 + 2025Q4: Q2 revalues (+20) and Q3 sells a building (gain 5); distributions semester-to-date."""
    return {"2025Q4": q(9.0, 9.0, dist=16.0),
            "2026Q1": q(9.0, 8.5, dist=8.0, vacancy=0.1, area=1000.0),
            "2026Q2": q(29.0, 8.5, fv=20.0, dist=16.5),
            "2026Q3": q(14.0, 13.5, sale=(25.0, -20.0), dist=8.0),
            "2026Q4": q(9.0, 8.5, dist=16.0, vacancy=0.2, area=1000.0, delinquency=0.01, top_share=0.6,
                        n_properties=3, n_financial=7)}


BAL = {"ref": "2026-11", "balance_filed": True, "assets": 1200.0, "equity": 1100.0, "shares": 10.0, "cash": 10.0,
       "gov_bonds": None, "private_bonds": None, "fixed_income_funds": 40.0, "real_estate": 1000.0,
       "re_companies": None, "cri": 50.0, "lci": None, "fii_units": 20.0, "property_obligations": 60.0,
       "securitization": 40.0, "liabilities": 110.0}


class Quarter(unittest.TestCase):
    def test_ffo_affo_noi(self):
        r = F.quarter_result(q(29.0, 8.5, fv=20.0, sale=(25.0, -20.0)))
        self.assertEqual(r["ffo"], 29.0 - 20.0 - 5.0)
        self.assertEqual(r["affo"], 8.5 - 5.0)
        self.assertEqual(r["noi"], 9.0)
        self.assertEqual(r["fair_value"], 20.0)

    def test_blank_lines(self):
        r = F.quarter_result({"rent": 0.0})
        self.assertIsNone(r["ffo"])
        self.assertIsNone(r["affo"])
        self.assertIsNone(r["noi"])  # no rental income -> no NOI, never 0
        self.assertIsNone(r["rent"])

    def test_semester_to_date_distributions(self):
        qs = four_quarters()
        self.assertEqual(F.distributions(qs, "2026Q1"), 8.0)
        self.assertEqual(F.distributions(qs, "2026Q2"), 8.5)
        self.assertEqual(F.distributions(qs, "2026Q4"), 8.0)
        self.assertIsNone(F.distributions({"2026Q2": q(1, 1, dist=5.0)}, "2026Q2"))        # Q1 missing
        self.assertIsNone(F.distributions({"2026Q1": q(1, 1, dist=9.0), "2026Q2": q(1, 1, dist=5.0)}, "2026Q2"))

    def test_ttm(self):
        rows = F.quarter_rows(four_quarters())
        t = F.ttm(rows, date(2027, 2, 1))
        self.assertEqual(t["window"], ["2026Q1", "2026Q4"])
        self.assertEqual(t["ffo"], 9.0 * 4)
        self.assertEqual(t["affo"], 8.5 * 4)
        self.assertEqual(t["distributions"], 8.0 + 8.5 + 8.0 + 8.0)
        self.assertAlmostEqual(t["ffo_ps"], 3.6)
        self.assertFalse(t["stale"])
        self.assertTrue(F.ttm(rows, date(2028, 1, 1))["stale"])

    def test_ttm_gap_gives_none(self):
        qs = four_quarters()
        del qs["2026Q2"]
        t = F.ttm(F.quarter_rows(qs), date(2027, 2, 1))
        self.assertEqual(t["quarters"], 3)
        self.assertIsNone(t["ffo"])
        self.assertEqual(F.ttm([], date(2027, 1, 1))["window"], None)


class Metrics(unittest.TestCase):
    def row(self, f=FUND, qs=None, bal=BAL):
        return F.metrics(f, {"q": qs if qs is not None else four_quarters()}, bal, "2027-01-10", date(2027, 2, 1))

    def test_contract_keys(self):
        r = self.row()
        for k in F.CONTRACT + F.MTG_KEYS:
            self.assertIn(k, r)
        self.assertEqual(r["currency"], "BRL")
        self.assertEqual(r["cls"], "IND")
        self.assertEqual(r["as_of"], "2026-12-31")                # end of the TTM window
        self.assertEqual(r["periods"]["market"], "2027-01-10")
        self.assertEqual(F.metrics(FUND, None, None, "2027-01-10")["as_of"], "2027-01-10")

    def test_valuation_math(self):
        r = self.row()
        self.assertEqual(r["mcap"], 1000.0)
        self.assertEqual(r["debt"], 100.0)
        self.assertEqual(r["ev"], 1000.0 + 100.0 - 50.0)           # cash 10 + RF funds 40
        self.assertAlmostEqual(r["ltv"], 100.0 / 1200.0)
        self.assertAlmostEqual(r["ffo_ps_ttm"], 3.6)
        self.assertAlmostEqual(r["p_ffo"], 100.0 / 3.6)
        self.assertAlmostEqual(r["ffo_yield"], 0.036)
        self.assertAlmostEqual(r["payout"], 32.5 / 36.0)
        self.assertEqual(r["noi_ttm"], 36.0)
        self.assertAlmostEqual(r["cap_rate"], 36.0 / (1050.0 - 70.0))  # EV − CRI − FII units
        self.assertEqual(r["vacancy_phys"], 0.2)                    # latest quarter
        self.assertAlmostEqual(r["rent_m2"], 40.0 / 12 / 800.0)
        self.assertEqual((r["top_asset_share"], r["n_assets"], r["delinquency"]), (0.6, 3, 0.01))
        self.assertIsNone(r["vacancy_fin"])

    def test_missing_inputs_are_none_not_zero(self):
        r = F.metrics({**FUND, "price": None, "p_vp": None}, None, None, None, date(2027, 2, 1))
        for k in ("mcap", "ev", "debt", "ltv", "ffo_ps_ttm", "p_ffo", "payout", "noi_ttm", "cap_rate", "vacancy_phys",
                  "n_assets", "p_nav"):
            self.assertIsNone(r[k], k)
        unfiled = self.row(bal={**BAL, "balance_filed": False})
        self.assertIsNone(unfiled["debt"])
        self.assertIsNone(unfiled["ev"])

    def test_blank_debt_lines_in_a_filed_informe_are_zero(self):
        r = self.row(bal={**BAL, "property_obligations": None, "securitization": None})
        self.assertEqual(r["debt"], 0.0)
        self.assertEqual(r["ltv"], 0.0)

    def test_p_nav_computed_when_brapi_blank(self):
        self.assertAlmostEqual(self.row(f={**FUND, "p_vp": None})["p_nav"], 100 / 110)

    def test_negative_ffo_no_multiple(self):
        qs = {k: {**v, "net_income": -5.0} for k, v in four_quarters().items()}
        r = self.row(qs=qs)
        self.assertIsNone(r["p_ffo"])
        self.assertLess(r["ffo_yield"], 0)

    def test_cap_rate_rules(self):
        self.assertIsNone(self.row(bal={**BAL, "real_estate": 100.0})["cap_rate"])  # < 25 % in buildings
        mtg = self.row(bal={**BAL, "cri": 900.0, "real_estate": 300.0})
        self.assertEqual(mtg["cls"], "MTG")
        self.assertIsNone(mtg["cap_rate"])
        self.assertAlmostEqual(mtg["cri_share"], 0.75)

    def test_refine_class(self):
        self.assertEqual(F.refine_class("DIV", "papel", {**BAL, "cri": 700.0}), ("MTG", "assets"))
        self.assertEqual(F.refine_class("IND", "papel", {**BAL, "cri": 700.0}), ("MTG", "assets"))
        self.assertEqual(F.refine_class("DIV", "fof", {**BAL, "cri": 0.0, "fii_units": 900.0}), ("FOF", "assets"))
        self.assertEqual(F.refine_class("DIV", "tijolo", BAL), ("DIV", "segment"))
        self.assertEqual(F.refine_class("DIV", "papel", {}), ("MTG", "type"))
        self.assertEqual(F.refine_class("OTH", "fof", {}), ("FOF", "type"))
        self.assertEqual(F.refine_class("IND", "papel", {}), ("IND", "segment"))

    def test_method_notes(self):
        r = self.row()
        m = F.method_for(r)
        self.assertEqual(set(m), set(F.CONTRACT))
        self.assertTrue(m["ffo_ps_ttm"]["approx"])
        self.assertIn("2026Q1–2026Q4", m["ffo_ps_ttm"]["note"])
        self.assertIn("2026-11", m["ev"]["note"])
        mtg = self.row(bal={**BAL, "cri": 900.0})
        self.assertIn("cri_share", F.method_for(mtg))


class Universe(unittest.TestCase):
    ROWS = [{"symbol": "AAAA11", "cls": "IND", "mcap": 10.0, "p_nav": 0.8, "dy_12m": 0.10, "p_ffo": 9.0, "cap_rate": 0.09,
             "vacancy_phys": 0.05, "ltv": 0.0},
            {"symbol": "BBBB11", "cls": "IND", "mcap": 30.0, "p_nav": 1.0, "dy_12m": 0.08, "p_ffo": None, "cap_rate": 0.07,
             "vacancy_phys": None, "ltv": 0.1},
            {"symbol": "CCCC11", "cls": "MTG", "mcap": None, "p_nav": 0.9, "dy_12m": 0.14, "p_ffo": 7.0, "cap_rate": None,
             "vacancy_phys": None, "ltv": 0.0}]

    def test_screen(self):
        r = F.screen_rows(self.ROWS, "p_nav < 0.95 and dy_12m > 9%")
        self.assertEqual([x["symbol"] for x in r["rows"]], ["AAAA11", "CCCC11"])
        r = F.screen_rows(self.ROWS, "p_ffo < 10")
        self.assertEqual(r["excluded_missing"], 1)
        self.assertEqual(r["coverage"][0]["available"], 2)
        with self.assertRaises(ValueError):
            F.screen_rows(self.ROWS, "pvp < 1")
        with self.assertRaises(ValueError):
            F.screen_rows(self.ROWS, "p_nav < 1", "bogus")

    def test_sort_missing_last(self):
        self.assertEqual([r["symbol"] for r in F._sort(self.ROWS, "-mcap")], ["BBBB11", "AAAA11", "CCCC11"])
        self.assertEqual([r["symbol"] for r in F._sort(self.ROWS, "p_ffo")], ["CCCC11", "AAAA11", "BBBB11"])

    def test_aggregates(self):
        a = {x["cls"]: x for x in F.aggregates(self.ROWS)}
        self.assertEqual(list(a)[-1], "ALL")
        self.assertEqual(a["IND"]["count"], 2)
        self.assertEqual(a["IND"]["mcap"], 40.0)
        self.assertAlmostEqual(a["IND"]["median"]["p_nav"], 0.9)
        self.assertEqual(a["IND"]["median"]["p_ffo"], 9.0)
        self.assertEqual(a["IND"]["n"]["p_ffo"], 1)
        self.assertIsNone(a["MTG"]["mcap"])
        self.assertEqual(a["ALL"]["count"], 3)
        self.assertNotIn("RET", a)

    def test_class_history(self):
        series = {"AAAA11": [["2026-09-01", 0.8, 0.10, 100, 80], ["2026-10-01", 0.9, None, 100, 90]],
                  "BBBB11": [["2026-10-01", 1.1, 0.08, 100, 110]], "ZZZZ11": [["2026-10-01", 5.0, 5.0, 1, 1]]}
        h = F.class_history(self.ROWS, series)
        self.assertEqual(h["IND"][-1], {"date": "2026-10-01", "p_nav": 1.0, "dy_12m": 0.08, "n": 2})
        self.assertEqual(h["ALL"][0]["n"], 1)
        self.assertNotIn("MTG", h)  # no series for its fund; unknown symbols are ignored

    def test_parse_history_batch(self):
        payload = {"history": [
            {"symbol": "hglg11", "referenceDate": "2026-10-01 00:00:00+00", "price": 149.5, "navPerShare": 165.0,
             "priceToNav": 0.906, "dividendYield12m": 0.0897},
            {"symbol": "HGLG11", "referenceDate": "2026-09-01 00:00:00+00", "price": 150.0, "navPerShare": 164.0,
             "priceToNav": 0.915, "dividendYield12m": None},
            {"symbol": "KNRI11", "referenceDate": "2026-10-01 00:00:00+00", "priceToNav": 0.9}]}
        out = F.parse_history_batch(payload)
        self.assertEqual(out["HGLG11"][0], ["2026-09-01", 0.915, None, 164.0, 150.0])
        self.assertEqual(len(out["HGLG11"]), 2)
        self.assertEqual(out["KNRI11"][0][1], 0.9)


class Panel(unittest.TestCase):
    def setUp(self):
        self._p = [mock.patch.object(config, "MODE", "live"), mock.patch.object(config, "BRAPI_TOKEN", "tok-test"),
                   mock.patch.object(F, "BATCH", 2), mock.patch.object(F, "FILL_BUDGET", 2)]
        for p in self._p:
            p.start()

    def tearDown(self):
        for p in self._p:
            p.stop()
        store.db().execute("DELETE FROM kv WHERE k LIKE 'fiireit:ih:%'")
        store.db().commit()

    def test_budget_and_pending(self):
        calls = []

        def fake(path, params, source):
            calls.append(params["symbols"])
            return {"history": [{"symbol": s, "referenceDate": "2026-10-01", "priceToNav": 1.0, "dividendYield12m": 0.1}
                                for s in params["symbols"].split(",")]}
        syms = ["A11", "B11", "C11", "D11", "E11"]
        with mock.patch("personalbb_worker.sources.brapi_pro._get", side_effect=fake):
            p = F.panel(syms)  # no fill: reads only
            self.assertEqual((len(calls), p["pending"], p["covered"]), (0, 3, 0))
            p = F.panel(syms, fill=True)
            self.assertEqual(len(calls), 2)                 # FILL_BUDGET batches, never more
            self.assertEqual((p["fetched"], p["pending"], p["covered"]), (2, 1, 4))
            p = F.panel(syms, fill=True)
            self.assertEqual(len(calls), 3)                 # the rest; cached batches are not refetched
            self.assertEqual((p["pending"], p["covered"]), (0, 5))
            p = F.panel(syms, fill=True)
            self.assertEqual(len(calls), 3)

    def test_fill_without_token(self):
        with mock.patch.object(config, "BRAPI_TOKEN", ""), \
                mock.patch("personalbb_worker.sources.brapi_pro._get", side_effect=AssertionError("no call")):
            p = F.panel(["A11"], fill=True)
        self.assertEqual(p["pending"], 1)
        self.assertTrue(p["errors"])

    def test_failed_batch_is_reported(self):
        with mock.patch("personalbb_worker.sources.brapi_pro._get", side_effect=SourceError("brapi", "HTTP 500")):
            p = F.panel(["A11", "B11"], fill=True)
        self.assertEqual(p["pending"], 1)
        self.assertIn("HTTP 500", p["errors"][0])


class Spread(unittest.TestCase):
    TITLES = {
        "b5": {"name": "Tesouro IPCA+ com Juros Semestrais", "kind": "NTN-B", "maturity": "2031-08-15",
               "rows": {"2026-10-30": [7.4, 7.5, 0, 0, 0], "2026-12-10": [7.5, 7.6, 0, 0, 0]}},
        "b10": {"name": "Tesouro IPCA+ com Juros Semestrais", "kind": "NTN-B", "maturity": "2035-05-15",
                "rows": {"2026-12-10": [7.2, 7.3, 0, 0, 0]}},
        "p": {"name": "Tesouro IPCA+", "kind": "NTN-B-P", "maturity": "2032-05-15", "rows": {"2026-12-10": [7.9, 8.0, 0, 0, 0]}},
        "old": {"name": "Tesouro IPCA+ com Juros Semestrais", "kind": "NTN-B", "maturity": "2026-08-15",
                "rows": {"2026-08-10": [9.0, 9.1, 0, 0, 0]}},
    }

    def test_real_yield_picks_tenor_closest_to_5y(self):
        idx = F.bench_index(self.TITLES)
        b = F.real_yield(idx, "2026-12-11")
        self.assertEqual((b["maturity"], b["rate"], b["date"]), ("2031-08-15", 0.075, "2026-12-10"))
        self.assertIsNone(F.real_yield(idx, "2026-11-30"))   # no quote within 7 days
        self.assertIsNone(F.real_yield(idx, "2026-08-01"))   # the 2031 title has no quote yet; 2026 one too old
        only_p = F.bench_index({"p": self.TITLES["p"]})
        self.assertEqual(F.real_yield(only_p, "2026-12-11")["rate"], 0.079)

    def test_spread_view(self):
        rows = [{"symbol": "A", "cls": "IND", "dy_12m": 0.10}, {"symbol": "B", "cls": "IND", "dy_12m": 0.12},
                {"symbol": "C", "cls": "MTG", "dy_12m": None}]
        hist = {"ALL": [{"date": "2026-10-01", "dy_12m": 0.11, "n": 2}]}
        with mock.patch.object(F, "_today", return_value=date(2026, 12, 11)):
            v = F.spread_view(rows, hist, self.TITLES)
        cur = {c["cls"]: c for c in v["current"]}
        self.assertAlmostEqual(cur["ALL"]["spread"], 0.11 - 0.075)
        self.assertAlmostEqual(cur["IND"]["dy_12m"], 0.11)
        self.assertIsNone(cur["MTG"]["spread"])
        h = v["history"]["ALL"][0]
        self.assertAlmostEqual(h["ntnb"], 0.074)              # 2026-10-30 quote, month end of October
        self.assertAlmostEqual(h["spread"], 0.11 - 0.074)
        self.assertEqual(v["current"][0]["cls"], "ALL")

    def test_no_benchmark(self):
        v = F.spread_view([{"symbol": "A", "cls": "IND", "dy_12m": 0.1}], {}, {})
        self.assertIsNone(v["benchmark"])
        self.assertIsNone(v["current"][0]["spread"])


class Routes(unittest.TestCase):
    def setUp(self):
        self._p = mock.patch.object(config, "MODE", "fixtures")
        self._p.start()
        F._memo.clear()

    def tearDown(self):
        self._p.stop()
        F._memo.clear()

    def route(self, path):
        for pat, h in F.ROUTES_GET:
            m = re.match(pat, path)
            if m:
                return h, m.groups()
        raise AssertionError(path)

    def test_route_table(self):
        self.assertIs(self.route("/api/fiireit/classes")[0], F.h_classes)
        self.assertIs(self.route("/api/fiireit/spread")[0], F.h_spread)
        self.assertEqual(self.route("/api/fiireit/HGLG11")[1], ("HGLG11",))
        self.assertEqual(self.route("/api/fiireit/shdp11b")[1], ("shdp11b",))

    def test_universe(self):
        u = F.h_universe({})
        self.assertTrue(u["fixture"])
        self.assertEqual(u["total"], 6)
        self.assertEqual(u["rows"][0]["symbol"], max(u["rows"], key=lambda r: r["mcap"] or 0)["symbol"])
        demo = next(r for r in u["rows"] if r["symbol"] == "DEMO11")
        for k in F.CONTRACT:
            self.assertIn(k, demo)
        self.assertIsNotNone(demo["ffo_ps_ttm"])
        self.assertIsNotNone(demo["cap_rate"])
        self.assertGreater(demo["debt"], 0)
        self.assertEqual(next(r for r in u["rows"] if r["symbol"] == "DEMP11")["cls"], "MTG")
        self.assertIsNone(next(r for r in u["rows"] if r["symbol"] == "DEMC11")["ffo_ps_ttm"])  # files no result
        self.assertEqual(F.h_universe({"cls": "mtg"})["matches"], 1)
        self.assertEqual(F.h_universe({"expr": "p_nav < 1", "sort": "p_nav", "limit": "2"})["rows"][0]["symbol"], "DEMS11")
        with self.assertRaises(ValueError):
            F.h_universe({"cls": "XYZ"})
        json.dumps(u)

    def test_classes_sectors_spread(self):
        c = F.h_classes({})
        self.assertEqual(sum(x["count"] for x in c["classes"]), 6)
        self.assertTrue(c["mapping"])
        s = F.h_sectors({})
        self.assertEqual(s["sectors"][-1]["cls"], "ALL")
        self.assertEqual(s["history_coverage"]["covered"], 6)
        self.assertTrue(s["history"]["ALL"])
        sp = F.h_spread({})
        self.assertIsNotNone(sp["benchmark"])
        self.assertEqual(sp["current"][0]["cls"], "ALL")
        self.assertIsNotNone(sp["current"][0]["spread"])
        self.assertTrue(sp["history"]["ALL"])
        json.dumps(s), json.dumps(sp)

    def test_profile(self):
        p = F.h_profile({}, "demo11")
        self.assertEqual(p["symbol"], "DEMO11")
        self.assertEqual(set(p["method"]), set(F.CONTRACT))
        self.assertTrue(p["ffo_history"])
        h = p["ffo_history"]
        self.assertTrue(all(x["ffo"] is not None for x in h))
        self.assertTrue(any(x["fair_value"] for x in h) or any(x["sale_gain"] for x in h) or len(h) < 3)
        self.assertEqual(p["peers"]["cls"], "IND")
        self.assertNotIn("DEMO11", [r["symbol"] for r in p["peers"]["rows"]])
        self.assertIn("p_ffo", p["peers"]["median"])
        mtg = F.h_profile({}, "DEMP11")
        self.assertIn("cri_share", mtg["method"])
        self.assertIsNotNone(mtg["metrics"]["cri_share"])
        with self.assertRaises(ValueError):
            F.h_profile({}, "PETR4")
        with self.assertRaises(LookupError):
            F.h_profile({}, "ZZZZ11")
        json.dumps(p)

    def test_adapters(self):
        f = F.fields_for("DEMO11")
        self.assertEqual(set(f), set(F.CONTRACT))
        self.assertEqual(F.fields_for("ZZZZ11"), {})
        self.assertEqual(set(F.fields_for("DEMP11")), set(F.CONTRACT + F.MTG_KEYS))
        s = F.series_for("DEMO11", "p_nav")
        self.assertTrue(s)
        self.assertEqual(set(s[0]), {"date", "value"})
        self.assertEqual(len(F.series_for("DEMO11", "price")), len(s))
        with self.assertRaises(ValueError):
            F.series_for("DEMO11", "ffo")


if __name__ == "__main__":
    unittest.main()
