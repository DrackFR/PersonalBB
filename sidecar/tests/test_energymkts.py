"""Physical energy markets (sources/energymkts.py) and the routes built on them: parsers on trimmed samples of the
formats, the computed figures, and every new route in fixtures mode with the network blocked."""
import _isolation  # noqa: F401  (first: pins the state and data dirs to a temp folder)

import base64
import json
import socket
import unittest
from datetime import date
from unittest import mock

from personalbb_worker import biofuels, commcurve, config, cpfc, energyprices, energystats
from personalbb_worker.net import SourceError
from personalbb_worker.sources import energymkts as M

TODAY = """<table summary="Spot Petroleum Prices"><tr><td>Wholesale Spot Petroleum Prices, 12/10/26 Close</td></tr>
<tr><th>Product</th><th>Area</th><th>Price</th><th>Percent Change*</th></tr>
<tr><td rowspan="2">Crude Oil ($/barrel)</td><td>WTI</td><td>81.20</td><td class="up">+0.5</td></tr>
<tr><td>Brent</td><td>84.90</td><td>-0.2</td></tr>
<tr><td rowspan="1">Gasoline (RBOB) ($/gallon)</td><td>NY Harbor</td><td>NA</td><td>NA</td></tr></table>
<table summary="Spot Natural Gas and Electric Power"><tr><th>Region</th><th>Natural Gas</th></tr>
<tr><td>Louisiana</td><td>2.95</td><td>1.4</td><td>38.50</td><td>-3.0</td><td>17.85</td></tr>
<tr><td>Atlantis</td><td>1</td><td>1</td><td>1</td><td>1</td><td>1</td></tr></table>"""


def b64(text: str) -> bytes:
    return base64.b64encode(text.encode("latin-1"))


class Parsers(unittest.TestCase):
    def test_daily_prices_page(self):
        got = M.parse_today(TODAY)
        self.assertEqual(got["close"], "2026-12-10")
        self.assertEqual([(x["group"], x["area"], x["price"]) for x in got["spot"]], [("crude", "WTI", 81.2), ("crude", "Brent", 84.9)])
        self.assertEqual(len(got["regions"]), 1)  # an unknown region is not invented
        self.assertEqual((got["regions"][0]["id"], got["regions"][0]["gas"], got["regions"][0]["spark"]), ("HENRY", 2.95, 17.85))
        with self.assertRaises(SourceError):
            M.parse_today("<html>nothing</html>")

    def test_national_gas_csv_keeps_the_latest_publication(self):
        raw = (b"\xef\xbb\xbfApplicable At,Applicable For,Data Item,Value,Quality Indicator\n"
               b"11/12/2026 01:00:00,10/12/2026,SAP,2.6,\n12/12/2026 01:00:00,10/12/2026,SAP,2.7,\n"
               b"10/12/2026 01:00:00,09/12/2026,SAP,,\n")
        self.assertEqual(M.parse_ngas(raw), {"2026-12-10": 2.7})
        with self.assertRaises(SourceError):
            M.parse_ngas(b"a,b\n1,2\n")

    def test_coal_json_skips_rows_that_are_not_weeks(self):
        rows = [{"WEEK_ENDING_DATE": "12/04/26", "CENTRAL_APP": "88.5", "UINTA_BASIN": "40"},
                {"WEEK_ENDING_DATE": "change", "CENTRAL_APP": "0.5"}]
        got = M.parse_coal({"data": [{"snl_dpst": rows, "snl_mmbtu": []}]})
        self.assertEqual(got["short_ton"], {"2026-12-04": {"CAPP": 88.5}})
        with self.assertRaises(SourceError):
            M.parse_coal({"data": []})

    def test_alberta(self):
        got = M.parse_alberta([{"Type ": "WCS", "Value": 62.5, "Date": "2026-10-01T00:00:00"}, {"Type ": "WTI", "Value": None, "Date": "2026-10-01"}])
        self.assertEqual(got, {"WCS": {"2026-10": 62.5}})

    def test_cbio_csv_has_pt_br_numbers(self):
        raw = b64("CBIO\nData;Negócios;Preço Médio;Total\n11/12/2026;140;26,49;485.718\n")
        got = M.parse_cbio(raw)
        self.assertEqual(got["rows"]["2026-12-11"], {"Negócios": 140.0, "Preço Médio": 26.49, "Total": 485718.0})
        with self.assertRaises(SourceError):
            M.parse_cbio(b"not base64!")

    def test_lng_link_prefers_the_long_series(self):
        page = ('<a href="/sites/default/files/LNG%20Export%20Details%20(Jan%202026).xlsx">a</a>'
                '<a href="/sites/default/files/LNG%20Export%20Details%20(Jan%202016%20-%20Sep%202026).xlsx">b</a>')
        self.assertIn("2016", M.lng_link(page))
        self.assertIsNone(M.lng_link("<a href='x.pdf'>"))

    def test_dallas_fed_text(self):
        text = ("Executives expect a West Texas Intermediate (WTI) oil price of $88 per barrel at year-end 2026. "
                "responses ranged from $70 to $120 per barrel. They see a WTI oil price of $80 per barrel two years from now "
                "and $84 per barrel five years from now. A Henry Hub natural gas price of $3.40 per million British thermal units "
                "(MMBtu) at year-end.")
        got = M.parse_des(text)
        self.assertEqual((got["year"], got["wti"]["year_end"], got["wti"]["two_years"], got["henry_hub"]["year_end"]), (2026, 88.0, 80.0, 3.4))
        self.assertIsNone(M.parse_des("no price here"))

    def test_spf_oil_assumptions(self):
        text = ("GROWTH EXPECTATIONS;\n,\nASSUMPTIONS,,\nTARGET_PERIOD,FCT_SOURCE,OIL\n2027,1,70\n2027,2,74\n2027,3,\n2027,4,90\n,,\n"
                "OTHER,,\n2027,1,999\n")
        self.assertEqual(M.parse_spf_oil(text), [{"period": "2027", "n": 3, "mean": 78.0, "median": 74.0, "low": 70.0, "high": 90.0}])

    def test_weekly_rows(self):
        events = [{"title": "API Crude Oil Stock Change", "date": "2026-12-08", "actual": {"value": -1.2}, "forecast": None, "previous": {"value": 2.0}},
                  {"title": "Something else", "date": "2026-12-08", "actual": {"value": 1}}]
        self.assertEqual(M.weekly_rows(events), {"api_crude": {"2026-12-08": [-1.2, None, 2.0]}})


class Figures(unittest.TestCase):
    def test_british_price_in_dollars_per_mmbtu(self):
        got = energyprices.sap_usd({"2026-12-10": 2.0, "2026-12-11": 2.0}, {"2026-12-09": 1.25})
        self.assertAlmostEqual(got["2026-12-11"], 2.0 / 100 * M.KWH_PER_MMBTU * 1.25)
        self.assertEqual(energyprices.sap_usd({"2026-12-01": 2.0}, {"2026-12-09": 1.25}), {})  # no rate yet: no figure

    def test_z_score_needs_history(self):
        self.assertIsNone(energyprices.zscore([1.0] * 10, 1.0))
        self.assertIsNone(energyprices.zscore([1.0] * 40, 1.0))  # no spread, no score
        self.assertEqual(energyprices.percentile([1, 2, 3, 4], 2), 50.0)

    def test_release_row_surprise_and_next(self):
        obs = {"2026-12-02": [-3.0, -1.0, 2.0], "2026-12-30": [None, 0.5, -3.0]}
        got = energystats.release_row("eia_crude", M.WEEKLY["EIA Crude Oil Stocks Change"], obs, "2026-12-12")
        self.assertEqual((got["last"]["surprise"], got["next"]["date"], got["next"]["consensus"]), (-2.0, "2026-12-30", 0.5))
        self.assertEqual(got["points"], [["2026-12-02", -3.0, -1.0]])

    def test_lng_summary_counts_vessels_and_last_twelve_months(self):
        row = lambda day, mode, country, mmcf: [day, "Co", "d", "t", "Exports", "LNG", "", mode, "T", "Sabine", country, mmcf]
        got = energystats.lng_summary([row("2025-01-05", "Vessel", "Japan", 1000.0), row("2026-09-01", "Vessel", "Brazil", 3000.0),
                                       row("2026-09-02", "ISO Container", "Bahamas", 1.0)])
        self.assertEqual(got["last_month"], "2026-09")
        self.assertEqual(got["months"][-1], ["2026-09", 3.0, 1])
        self.assertEqual([c["name"] for c in got["countries"]], ["Brazil", "Bahamas"])  # January 2025 is outside 12 months
        self.assertEqual(len(got["cargoes"]), 2)

    def test_cbio_block_weights_the_month_by_volume(self):
        trades = {"2026-12-09": {"avg": 20.0, "volume": 100.0}, "2026-12-10": {"avg": 30.0, "volume": 300.0},
                  "2026-12-11": {"avg": None, "volume": None}}
        got = biofuels.cbio_block(trades, None, None)
        self.assertEqual(got["months"], [{"month": "2026-12", "volume": 400.0, "vwap": 27.5, "sessions": 2}])
        self.assertIsNone(got["retired_ytd"])
        self.assertIsNone(got["stock"])

    def test_consensus_is_the_mean_of_annual_forecasts(self):
        rows = cpfc.consensus_rows(["2027"], {"rows": [{"name": "Crude oil, Brent", "values": {"2027": 60.0}}]},
                                   [{"id": "BREPUUS", "values": {"2027": 70.0}}], {"rows": [{"period": "2027", "median": 80.0, "n": 3}]},
                                   None, {"brent": {"2027": {"avg": 75.0, "months": 12}}})
        brent = next(r for r in rows if r["id"] == "brent")["years"]["2027"]
        self.assertEqual((brent["consensus"]["mean"], brent["consensus"]["n"], brent["futures"]["avg"]), (70.0, 3, 75.0))
        gold = next(r for r in rows if r["id"] == "gold")["years"]["2027"]
        self.assertIsNone(gold["consensus"])

    def test_strips_need_every_month_and_every_previous_price(self):
        points = [{"month": f"2027-{m:02d}", "value": float(m), "prev": None if m == 3 else float(m)} for m in (1, 2, 3)]
        got = commcurve.energy_strips(points)
        self.assertEqual((got["m3"]["value"], got["m3"]["prev"], got["m1"]["prev"]), (2.0, None, 1.0))
        self.assertIsNone(got["m6"])
        self.assertEqual(got["years"]["2027"]["months"], 3)


class Routes(unittest.TestCase):
    """Every route answers in fixtures mode without opening a socket."""

    def setUp(self):
        def blocked(*_a, **_k):
            raise AssertionError("network used in fixtures mode")
        for p in (mock.patch.object(config, "MODE", "fixtures"), mock.patch.object(socket.socket, "connect", blocked),
                  mock.patch.object(socket, "create_connection", blocked)):
            p.start()
            self.addCleanup(p.stop)

    def get(self, module, path: str) -> dict:
        import re
        handler = next(h for pattern, h in module.ROUTES_GET if re.match(pattern, path))
        out = handler({})
        json.dumps(out)  # the route's answer must be serialisable
        return out

    def test_price_routes(self):
        grades = self.get(energyprices, "/api/nrgp/grades")
        self.assertEqual({r["id"] for r in grades["rows"]}, {"BRENT", "WTI", "LLS", "WCS", "DUBAI"})
        hubs = self.get(energyprices, "/api/nrgp/hubs")
        self.assertEqual(len(hubs["regions"]), len(M.REGIONS))
        self.assertIn("NBP_SPOT", [w["id"] for w in hubs["world"]])
        btu = self.get(energyprices, "/api/nrgp/btu")
        self.assertEqual([r["usd_mmbtu"] for r in btu["rows"]], sorted(r["usd_mmbtu"] for r in btu["rows"]))
        coal = self.get(energyprices, "/api/nrgp/coal")
        self.assertEqual(len(coal["basins"]), 4)
        relval = self.get(energyprices, "/api/nrgp/relval")
        self.assertTrue(relval["rows"] and relval["cot"])

    def test_statistics_routes(self):
        releases = self.get(energystats, "/api/doe/releases")
        self.assertEqual([g["id"] for g in releases["groups"]], ["api", "eia", "rigs"])
        self.assertTrue(all(g["rows"] for g in releases["groups"]))
        self.assertTrue(self.get(energystats, "/api/doe/lng")["cargoes"])
        burn = self.get(energystats, "/api/doe/burn")
        self.assertIn("ngepcon", [r["id"] for r in burn["rows"]])
        world = self.get(energystats, "/api/doe/world")
        self.assertTrue(world["oil"] and world["gas"] and world["balance"])

    def test_credits_consensus_and_strips(self):
        credits = self.get(biofuels, "/api/biom/credits")
        self.assertTrue(credits["cbio"]["months"])
        self.assertEqual([r["id"] for r in credits["rins"]], ["RIN_D4", "RIN_D5", "RIN_D6"])
        consensus = self.get(cpfc, "/api/cpfc/consensus")
        self.assertEqual(len(consensus["years"]), 3)
        self.assertTrue(consensus["fixture"])
        energy = self.get(commcurve, "/api/comm/energy")
        self.assertEqual([r["root"] for r in energy["rows"]], [r for r, _, _ in commcurve.ENERGY_ROOTS])
        self.assertEqual(energy["rows"][0]["strips"]["m12"]["months"], 12)


if __name__ == "__main__":
    unittest.main()
