"""DG-4 CO2: owner links (reviewed table, LEI → GEM id; name-search hits only as candidates), asset parsing,
gross sums and country totals (Climate TRACE answers faked at the HTTP layer)."""

import _isolation  # noqa: F401  (must precede personalbb_worker imports)

import unittest
from unittest import mock

from personalbb_worker import co2, net, secmaster, store
from personalbb_worker.sources import climatetrace as ct

ASSET = {"Id": 3143749, "Name": "Petrobras REPLAN Paulinia Refinery", "Country": "BRA", "Sector": "oil-and-gas-refining",
         "AssetType": "Deep Conversion",
         "EmissionsDetails": [{"Gas": "co2e_100yr", "Year": 2024, "EmissionsQuantity": 5906504.7},
                              {"Gas": "co2e_100yr", "Year": 2023, "EmissionsQuantity": 1.0},
                              {"Gas": "co2", "Year": 2024, "EmissionsQuantity": 5884677.4}],
         "Owners": [{"CompanyId": "E100000000084", "CompanyName": "PetrÃ³leo Brasileiro SA"},
                    {"CompanyId": "E999", "CompanyName": "Sócio SA"}],
         "Centroid": {"Geometry": [-47.13, -22.72]}}


def fake_get_json(url, source, timeout=30, headers=None):
    assert source == "Climate TRACE", source
    if "/search/results/owner/" in url:
        return [3143749, 3143750]
    if url.endswith("/assets/3143749"):
        return ASSET
    if url.endswith("/assets/3143750"):
        return {**ASSET, "Id": 3143750, "Name": "Field", "Sector": "oil-and-gas-production", "Owners": [{"CompanyId": "E100000000084"}],
                "EmissionsDetails": [{"Gas": "co2e_100yr", "Year": 2024, "EmissionsQuantity": 1000.0}]}
    if "/owners/" in url:
        return {"id": "E100000000084", "name": "Petróleo Brasileiro SA"}
    if "/search?" in url:
        return [{"item_id": "E1", "type": "owner", "name": "Some Owner SA"}, {"item_id": "a_1", "type": "asset", "name": "x"}]
    if "/country/emissions" in url:
        return [{"country": "BRA", "rank": 8, "emissions": {"co2e_100yr": 2.28e9, "co2": 1.2e9}, "worldEmissions": {"co2e_100yr": 1.1e11}}]
    if "/assets/emissions" in url:
        return {"BRA": [{"Gas": "co2e_100yr", "Sector": "cropland-fires", "Emissions": 6.3e6, "AssetCount": 0}]}
    raise AssertionError(url)


class Co2(unittest.TestCase):
    def setUp(self):
        store.db().execute("DELETE FROM kv WHERE k LIKE 'co2:%'")
        store.db().commit()
        self.p = mock.patch.object(net, "get_json", fake_get_json)
        self.p.start()

    def tearDown(self):
        self.p.stop()

    def test_asset_parsing(self):
        a = ct.asset(3143749)
        self.assertEqual((a["year"], a["co2e_t"]), (2024, 5906504.7))
        self.assertEqual(a["owners"][0]["name"], "Petróleo Brasileiro SA")  # mojibake undone
        self.assertEqual((a["lon"], a["lat"]), (-47.13, -22.72))

    def test_reviewed_table_link_and_gross_sum(self):
        with mock.patch.object(secmaster, "ids_for", return_value={"ticker": "PETR4", "name": "PETROBRAS", "gem": None}):
            d = co2.company("PETR4")
        self.assertEqual({o["id"] for o in d["owners"]}, {"E100000000084", "E100000190414"})
        self.assertEqual(d["owners"][0]["confidence"], "reviewed")
        self.assertEqual(d["assets_read"], 2)
        self.assertAlmostEqual(d["total_co2e_t"], 5906504.7 + 1000.0)
        top = d["assets"][0]
        self.assertTrue(top["co_owned"])
        self.assertEqual(top["co_owners"], ["Sócio SA"])
        self.assertEqual(list(d["by_sector"])[0], "oil-and-gas-refining")

    def test_lei_gem_link_is_exact(self):
        with mock.patch.object(secmaster, "ids_for", return_value={"ticker": "XYZW3", "name": "X", "gem": "E100000000084"}):
            d = co2.company("XYZW3")
        self.assertEqual([(o["id"], o["confidence"]) for o in d["owners"]], [("E100000000084", "exact")])
        self.assertEqual(d["owners"][0]["name"], "Petróleo Brasileiro SA")

    def test_name_search_gives_candidates_only(self):
        with mock.patch.object(secmaster, "ids_for", return_value={"ticker": "ABCD3", "name": "SOME OWNER", "gem": None}):
            d = co2.company("ABCD3")
        self.assertEqual(d["owners"], [])
        self.assertEqual(d["assets"], [])
        self.assertEqual(d["candidates"], [{"id": "E1", "name": "Some Owner SA"}])

    def test_country(self):
        d = co2.country("bra", 2024, 2024)
        self.assertEqual((d["country"], d["rank"], d["co2e_t"]), ("BRA", 8, 2.28e9))
        self.assertEqual(d["sectors"][0]["sector"], "cropland-fires")
        with self.assertRaises(ValueError):
            co2.h_country({"since": "abc"}, "BRA")


if __name__ == "__main__":
    unittest.main()
