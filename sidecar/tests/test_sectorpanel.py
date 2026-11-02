"""SETOR: sector resolution, one class per company, boxes, percentiles, ranking and the ROE x P/VP fit (offline)."""

import _isolation  # noqa: F401

import unittest
from unittest import mock

from personalbb_worker import sectorpanel

MEMBERS = {"rows": [
    {"ticker": "ITUB4", "name": "ITAUUNIBANCO", "weight": 0.08, "sector": "Financ e Outros", "subsector": "Bancos"},
    {"ticker": "ITUB3", "name": "ITAUUNIBANCO", "weight": 0.01, "sector": "Financ e Outros", "subsector": "Bancos"},
    {"ticker": "BBAS3", "name": "BRASIL", "weight": 0.03, "sector": "Financeiro e Outros", "subsector": "Bancos"},
    {"ticker": "PETR4", "name": "PETROBRAS", "weight": 0.09, "sector": "Petróleo, Gás e Biocombustíveis", "subsector": None},
    {"ticker": "VIVT3", "name": "TELEF BRASIL", "weight": 0.01, "sector": "Telecomunicação", "subsector": None},
], "source": "B3", "ingested_at": "2026-11-02T10:00:00+00:00", "stale": False}


def universe():
    with mock.patch.object(sectorpanel.members, "members", return_value=MEMBERS):
        return sectorpanel._universe()[0]


class UniverseTest(unittest.TestCase):
    def test_one_class_per_company_and_canonical_sectors(self):
        u = {r["ticker"]: r for r in universe()}
        self.assertEqual(set(u), {"ITUB4", "BBAS3", "PETR4", "VIVT3"})  # ITUB3 dropped: smaller weight
        self.assertEqual(u["BBAS3"]["sector_id"], u["ITUB4"]["sector_id"])
        self.assertEqual(u["VIVT3"]["sector"], "Comunicações")
        self.assertEqual(u["VIVT3"]["subsector"], "Telecomunicações")  # narrow label kept as the subsector

    def test_resolve(self):
        u = universe()
        self.assertEqual(sectorpanel.resolve("itub4", u), ("fin", "ITUB4"))
        self.assertEqual(sectorpanel.resolve("Financeiro", u), ("fin", None))
        self.assertEqual(sectorpanel.resolve("petróleo", u), ("oil", None))  # unique partial match, accents folded
        self.assertEqual(sectorpanel.resolve("financials", u), ("fin", None))
        with self.assertRaises(LookupError):
            sectorpanel.resolve("XPTO3", u)

    def test_ambiguous_partial_match(self):
        u = universe()
        with self.assertRaises(ValueError):
            sectorpanel.resolve("o", u)


class StatsTest(unittest.TestCase):
    def test_box_and_percentile(self):
        b = sectorpanel.box([4.0, 1.0, 3.0, 2.0])
        self.assertEqual((b["n"], b["min"], b["median"], b["max"]), (4, 1.0, 2.5, 4.0))
        self.assertEqual(sectorpanel.box([5.0])["q1"], 5.0)
        self.assertEqual(sectorpanel.box([]), {"n": 0})
        self.assertEqual(sectorpanel.percentile(2.0, [1.0, 2.0, 2.0, 3.0]), 0.5)
        self.assertEqual(sectorpanel.percentile(7.0, [7.0]), 0.5)

    def test_fit(self):
        f = sectorpanel.fit([(0.1, 1.0), (0.2, 2.0), (0.3, 3.0)])
        self.assertAlmostEqual(f["slope"], 10.0)
        self.assertAlmostEqual(f["intercept"], 0.0)
        self.assertAlmostEqual(f["r2"], 1.0)
        self.assertIsNone(sectorpanel.fit([(0.1, 1.0), (0.2, 2.0)]))
        self.assertIsNone(sectorpanel.fit([(0.1, 1.0), (0.1, 2.0), (0.1, 3.0)]))

    def test_ranking_orientation(self):
        cheap = {"ticker": "A", "pe": 5.0, "ev_ebitda": 4.0, "pvp": 0.8, "dy": 0.09, "roe": 0.20}
        dear = {"ticker": "B", "pe": 20.0, "ev_ebitda": 12.0, "pvp": 3.0, "dy": 0.01, "roe": 0.10}
        sparse = {"ticker": "C", "pe": 10.0, "ev_ebitda": None, "pvp": None, "dy": None, "roe": None}
        rows = [dear, sparse, cheap]
        out = sectorpanel.analyse(rows)
        self.assertEqual((cheap["rank"], dear["rank"], sparse["rank"]), (1, 2, None))
        self.assertIsNone(sparse["score"])  # under MIN_SCORED multiples
        self.assertEqual(out["boxes"]["pe"]["n"], 3)
        self.assertIsNone(out["fit"])  # two ROE/P-VP points only
        self.assertIsNone(cheap["pvp_residual"])


class PanelTest(unittest.TestCase):
    def test_fixtures_panel(self):
        with mock.patch.object(sectorpanel.config, "MODE", "fixtures"):
            listing = sectorpanel.h_sector({})
            out = sectorpanel.h_sector({"q": "DEMO3"})
        self.assertEqual(listing["sectors"][0]["count"], 7)
        self.assertNotIn("rows", listing)
        self.assertEqual(out["highlight"], "DEMO3")
        self.assertEqual(len(out["rows"]), 7)
        self.assertEqual([m["key"] for m in out["multiples"]], ["pe", "ev_ebitda", "pvp", "dy", "roe"])
        ranks = sorted(r["rank"] for r in out["rows"] if r["rank"])
        self.assertEqual(ranks, list(range(1, len(ranks) + 1)))
        self.assertIsNotNone(out["fit"])

    def test_live_panel_uses_comps_metrics(self):
        rec = {"ticker": "ITUB4", "data": {}}
        with mock.patch.object(sectorpanel.members, "members", return_value=MEMBERS), \
                mock.patch.object(sectorpanel.brapi_pro, "fundamentals",
                                  return_value={"records": {"ITUB4": rec}, "missing": ["BBAS3"], "errors": []}), \
                mock.patch.object(sectorpanel.comps, "metrics", return_value={"name": "Itaú", "pe": 8.0, "roe": 0.2}):
            out = sectorpanel.panel("Financeiro")
        by = {r["ticker"]: r for r in out["rows"]}
        self.assertEqual(set(by), {"ITUB4", "BBAS3"})
        self.assertTrue(by["ITUB4"]["has_data"])
        self.assertFalse(by["BBAS3"]["has_data"])
        self.assertEqual(by["BBAS3"]["name"], "BRASIL")  # members' name when brapi has no record
        self.assertEqual(out["missing"], ["BBAS3"])


if __name__ == "__main__":
    unittest.main()
