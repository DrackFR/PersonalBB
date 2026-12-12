"""AGRI: parsers (WASDE, PSD, CONAB, SIDRA), stocks-to-use and revision math, export pace, routes in fixtures mode."""
import _isolation  # noqa: F401  (first: pins the state and data dirs to a temp folder)
import unittest
from datetime import date
from unittest import mock

from personalbb_worker import agri, agri_calendar, config
from personalbb_worker.net import SourceError
from personalbb_worker.sources import conab_surveys as conab, sidra_lspa, usda_wasde as wasde

WASDE_HEAD = "WasdeNumber,ReportDate,ReportTitle,Attribute,Commodity,Region,MarketYear,ProjEstFlag,AnnualQuarterFlag,Value,Unit,ReleaseDate\n"


def wasde_line(title, attr, commodity, region, my, value, unit, flag="Proj.", freq="Annual"):
    return f'670,December 2026,"{title}","{attr}","{commodity}",{region},{my},{flag},{freq},{value},{unit},2026-12-09\n'


SOY_WORLD = "World Soybean Supply and Use"
SOY_US = "U.S. Soybeans and Products Supply and Use (Domestic Measure)"


def wasde_csv(ending: float) -> str:
    mt, bu = "Million Metric Tons", "Million Bushels"
    return WASDE_HEAD + "".join([
        wasde_line(SOY_WORLD, "Production", "Oilseed, Soybean", "World", "2026/27", 440, mt),
        wasde_line(SOY_WORLD, "Domestic Total", "Oilseed, Soybean", "World", "2026/27", 400, mt),
        wasde_line(SOY_WORLD, "Exports", "Oilseed, Soybean", "World", "2026/27", 190, mt),
        wasde_line(SOY_WORLD, "Ending Stocks", "Oilseed, Soybean", "World", "2026/27", ending, mt),
        wasde_line(SOY_WORLD, "Ending Stocks", "Oilseed, Soybean", "Brazil", "2026/27", 37, mt),
        wasde_line(SOY_WORLD, "Exports", "Oilseed, Soybean", "Brazil", "2026/27", 118, mt),
        wasde_line(SOY_WORLD, "Domestic Total", "Oilseed, Soybean", "Brazil", "2026/27", 67, mt),
        wasde_line(SOY_US, "Ending Stocks", "Oilseed, Soybean", "United States", "2026/27", 300, bu),
        wasde_line(SOY_US, "Use, Total", "Oilseed, Soybean", "United States", "2026/27", 4600, bu),
        wasde_line(SOY_US, "Use, Total", "Oilseed, Soybean", "United States", "2026/27", 125, "Million Metric Tons"),
        wasde_line(SOY_US, "Ending Stocks", "Oilseed, Soybean", "United States", "Oct", 9, bu, freq="Quarterly"),
        wasde_line("Something Else", "Production", "Widgets", "World", "2026/27", 1, mt),
    ])


CONAB_GRAINS = (
    "ano_agricola;safra;id_produto;produto;id_levantamento;uf;area_plantada_mil_ha;producao_mil_t\r\n"
    "2024/25;UNICA;1;SOJA                ;012;MT;12000,0;50000,0\r\n"
    "2025/26;UNICA;1;SOJA;011;MT;13000.0;51000.0\r\n"
    "2025/26;UNICA;1;SOJA;012;MT;13000.0;52000.0\r\n"
    "2025/26;UNICA;1;SOJA;012;PR;5800.0;22000.0\r\n"
    "2025/26;1A SAFRA;2;MILHO;012;PR;300.0;2000.0\r\n"
    "2025/26;2A SAFRA;2;MILHO;012;PR;2700.0;17000.0\r\n"
    "2025/26;UNICA;9;FEIJAO;012;PR;1;1\r\n").encode("latin-1")


class WasdeTests(unittest.TestCase):
    def test_parse_keeps_annual_rows_of_the_wanted_tables_in_their_first_unit(self):
        got = wasde.parse(wasde_csv(124))
        self.assertEqual(got["report"], "December 2026")
        self.assertEqual(got["release_date"], "2026-12-09")
        us = got["t"]["SOJA|us|United States"]
        self.assertEqual(us["v"]["2026/27"], {"ending": 300.0, "use": 4600.0})
        self.assertEqual(us["units"]["use"], "Million Bushels")
        self.assertNotIn("Oct", us["v"])
        self.assertEqual(set(got["t"]), {"SOJA|world|World", "SOJA|world|Brazil", "SOJA|us|United States"})

    def test_parse_rejects_a_changed_file(self):
        with self.assertRaises(SourceError):
            wasde.parse("a,b\n1,2\n")

    def test_releases_skip_a_month_without_report(self):
        def fake(ym, latest=False):
            if ym == "2026-10":
                raise SourceError(wasde.SOURCE, "404", 404)
            return ({"report": ym, "release_date": f"{ym}-10", "t": {}}, "now", False)

        with mock.patch.object(wasde, "release", fake), mock.patch.object(config, "MODE", "live"):
            got = wasde.releases(3, date(2026, 12, 12))
        self.assertEqual([r["ym"] for r in got], ["2026-12", "2026-11", "2026-09"])

    def test_stocks_to_use_and_revisions(self):
        self.assertAlmostEqual(agri.stocks_to_use({"ending": 100, "domestic": 400, "exports": 200}, True), 0.25)
        self.assertAlmostEqual(agri.stocks_to_use({"ending": 30, "domestic": 60, "exports": 90}, False), 0.2)
        self.assertAlmostEqual(agri.stocks_to_use({"ending": 30, "use": 300, "domestic": 1, "exports": 1}, False), 0.1)
        self.assertIsNone(agri.stocks_to_use({"ending": 30, "domestic": 60}, False))  # no exports: not guessed
        self.assertIsNone(agri.stocks_to_use({"domestic": 60}, True))
        self.assertEqual(agri.revisions({"ending": 124.06, "production": 442.8}, {"ending": 123.5}), {"ending": 0.56})
        self.assertEqual(agri.revisions({"ending": 1}, None), {})

    def test_balance_shows_the_change_since_the_previous_release(self):
        releases = [{"ym": ym, **wasde.parse(wasde_csv(end)), "ingested_at": "x", "stale": False}
                    for ym, end in (("2026-12", 124.0), ("2026-11", 122.0))]
        block = agri._wasde_block("SOJA", "Brazil", releases)
        self.assertEqual(block["region"], "Brazil")
        self.assertEqual(agri._wasde_block("SOJA", "BRAZIL", releases)["region"], "Brazil")  # as typed in a command
        self.assertEqual(agri._wasde_block("SOJA", "nowhere", releases)["region"], "World")
        self.assertEqual(block["regions"], ["World", "Brazil"])
        world = next(r for r in block["summary"] if r["region"] == "World")
        self.assertEqual(world["rev"]["ending"], 2.0)
        self.assertAlmostEqual(world["rev_stu"], 2.0 / 400)
        brazil = block["world"]["years"][-1]
        self.assertAlmostEqual(brazil["stu"], 37 / (67 + 118))
        self.assertEqual([p["ym"] for p in block["world"]["history"]["2026/27"]], ["2026-11", "2026-12"])
        self.assertEqual(block["us"]["years"][-1]["stu"], 300 / 4600)

    def test_psd_world_is_the_sum_of_the_countries(self):
        head = "Commodity_Code,Country_Code,Country_Name,Market_Year,Calendar_Year,Month,Attribute_ID,Value\n"
        lines = [head, "0711100,BR,Brazil,2026,2026,06,028,70000\n", "0711100,VM,Vietnam,2026,2026,06,028,30000\n",
                 "0711100,BR,Brazil,2026,2026,06,125,22000\n", "0711100,VM,Vietnam,2026,2026,06,125,5000\n",
                 "0711100,BR,Brazil,2026,2026,06,176,2700\n", "0711100,VM,Vietnam,2026,2026,06,176,0\n",
                 "0711100,BR,Brazil,2014,2014,06,028,1\n", "9999999,BR,Brazil,2026,2026,06,028,5\n"]
        data = wasde.parse_psd(lines, {"0711100"})
        block = agri.psd_block("CAFE", data)
        self.assertEqual(block["years"], ["2026"])
        self.assertEqual(block["world"][0]["production"], 100000)
        self.assertAlmostEqual(block["world"][0]["stu"], 2700 / 27000)
        self.assertEqual([c["name"] for c in block["countries"]], ["Brazil", "Vietnam"])


class ConabTests(unittest.TestCase):
    def test_survey_sums_the_crops_of_a_year_and_compares_surveys(self):
        data = conab.parse_survey(CONAB_GRAINS, conab.GRAINS)
        self.assertEqual(data["MILHO"]["2025/26"]["12"]["PR"], [3000.0, 19000.0])
        block = agri.survey_block(data["SOJA"])
        self.assertEqual((block["year"], block["survey"], block["previous_survey"], block["previous_year"]),
                         ("2025/26", 12, 11, "2024/25"))
        mt = next(r for r in block["states"] if r["uf"] == "MT")
        self.assertEqual(mt["vs_survey"], 1000.0)
        self.assertAlmostEqual(mt["vs_year_pct"], 0.04)
        self.assertAlmostEqual(mt["yield"], 4.0)
        pr = next(r for r in block["states"] if r["uf"] == "PR")
        self.assertIsNone(pr["vs_survey"])  # the state was not in the previous survey: blank, not zero
        self.assertEqual(block["brazil"]["production"], 74000.0)
        self.assertEqual([p["survey"] for p in block["paths"]["2025/26"]], [11, 12])

    def test_coffee_cane_balance_and_prices(self):
        coffee = conab.parse_coffee((
            "ano_agricola;id_produto;id_levantamento;uf;area_plantada_mil_ha;producao_mil_t\n"
            "2026;7498;003;MG;1000000;30000\n2026;7090;003;ES;400000;16000\n").encode("latin-1"))
        self.assertEqual(coffee["CAFE"]["2026"]["3"]["MG"], [1000000.0, 30000.0])
        self.assertEqual(coffee["CONILON"]["2026"]["3"], {"ES": [400000.0, 16000.0]})
        self.assertAlmostEqual(agri.survey_block(coffee["CAFE"], 1000.0)["brazil"]["yield"], 46000 * 1000 / 1400000)
        cols = ";".join(conab.CANE_COLS.values())
        cane = conab.parse_cane((f"ano_agricola;id_levantamento;uf;{cols}\n2025/26;001;SP;4000;300000;20000;5;7;12\n"
                                 "2026/27;001;SP;4100;310000;21000;5;8;13\n2026/27;002;SP;4100;305000;20500;5;9;14\n").encode("latin-1"))
        block = agri.cane_block(cane)
        self.assertEqual(block["brazil"]["cane"], 305000.0)
        self.assertEqual(block["vs_survey"]["cane"], -5000.0)
        self.assertEqual(block["vs_year"]["cane"], 5000.0)
        balance = conab.parse_balance((
            "produto;id_produto;dsc_safra;estoque_inicial_1000t;producao_1000t;importacao_1000t;consumo_1000t;exportacao_1000t;estoque_final_1000t\n"
            "SOJA;5;2024/25;1;2;3;4;5;6\nSOJA;9;2024/25;10;170;1;60;100;21\nSOJA;9;2026/27;21;180;1;65;110;27\n").encode("latin-1"))
        rows = agri.conab_balance_rows(balance["SOJA"])
        self.assertEqual([r["safra"] for r in rows], ["2024/25", "2026/27"])
        self.assertEqual(rows[0]["production"], 170.0)  # the highest id_produto wins
        self.assertAlmostEqual(rows[1]["stu"], 27 / 175)
        prices = conab.parse_prices((
            "id_produto;uf;ano;mes;dsc_nivel_comercializacao;valor_produto_kg\n"
            "4744;MT;2026;10;PREÇO RECEBIDO P/ PRODUTOR;2,00\n4744;MT;2026;11;PREÇO RECEBIDO P/ PRODUTOR;2,20\n"
            "4744;PR;2026;11;PREÇO RECEBIDO P/ PRODUTOR;2,40\n4744;PR;2026;11;ATACADO;9\n11232;ES;2026;11;ATACADO;19,22\n").encode("latin-1"))
        series = agri.price_series(prices["SOJA"], 60.0)
        self.assertAlmostEqual(series["last"]["price"], 138.0)
        self.assertEqual(series["last"]["states"], 2)
        self.assertAlmostEqual(series["mom"], 138.0 / 120.0 - 1)
        mt = next(s for s in series["states"] if s["uf"] == "MT")
        self.assertAlmostEqual(mt["mom"], 0.1)
        self.assertEqual(prices["CAFE_ATACADO"], {"ES": {"2026-11": 19.22}})

    def test_changed_format_is_an_error(self):
        with self.assertRaises(SourceError):
            conab.parse_survey(b"a;b\n1;2\n", conab.GRAINS)


class OtherPartsTests(unittest.TestCase):
    def test_sidra_sums_categories_and_skips_blanks(self):
        payload = [{"V": "Valor"}, {"V": "10", "D2C": "35", "D3C": "202610", "D4C": "39441"},
                   {"V": "5", "D2C": "35", "D3C": "202610", "D4C": "39442"}, {"V": "...", "D2C": "109", "D3C": "202610"},
                   {"V": "3", "D2C": "216", "D3C": "202609"}]
        self.assertEqual(sidra_lspa.parse(payload), {"2026-09": {"area_harvested_ha": 3.0}, "2026-10": {"production_t": 15.0}})
        with self.assertRaises(SourceError):
            sidra_lspa.parse([{"V": "Valor"}, {"V": "-", "D2C": "35", "D3C": "202610"}])

    def test_export_pace_uses_complete_months_only(self):
        months = {f"{y}-{m:02d}": [100.0 * (y - 2024), 10.0 * (y - 2024)] for y in (2025, 2026) for m in range(1, 13)}
        pace = agri.export_pace(months, date(2026, 3, 15))
        self.assertEqual(pace["last_month"], "2026-02")
        self.assertEqual(pace["ytd"]["kg"], 40.0)
        self.assertAlmostEqual(pace["ytd"]["kg_pct"], 1.0)
        self.assertIsNone(pace["r12"]["kg_pct"])  # the window a year earlier starts before the data
        self.assertIsNone(agri.export_pace({}, date(2026, 3, 15)))

    def test_pump_parity(self):
        cells = {"ETANOL": {"2026-12-06": {"BR": [9.0, 2], "MT": [4.0, 1]}}, "GASOLINA": {"2026-12-06": {"BR": [13.0, 2], "MT": [6.4, 1]}}}
        got = agri.parity(cells)
        self.assertEqual(got[0]["uf"], "BR")
        self.assertAlmostEqual(got[0]["ratio"], 4.5 / 6.5)
        self.assertEqual(agri.parity({}), [])

    def test_calendar_windows_wrap_the_year(self):
        self.assertEqual(agri_calendar.months(11, 2), [11, 12, 1, 2])
        soy = next(w for w in agri_calendar.windows("SOJA") if w["region"] == "PR")
        self.assertEqual(agri_calendar.phase(soy, 1), "both")
        self.assertEqual(agri_calendar.phase(soy, 7), "")
        for w in agri_calendar.WINDOWS:
            self.assertIn(w["crop"], agri.CROPS)


class RouteTests(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.object(config, "MODE", "fixtures")
        patch.start()
        self.addCleanup(patch.stop)

    def test_every_crop_answers_every_section_it_announces(self):
        for row in agri.catalogue({})["crops"]:
            key = row["key"]
            if row["balance"]:
                got = agri.balance({}, key)
                self.assertEqual(got["errors"], [], key)
                self.assertTrue(got["wasde"] or got["psd"] or got["conab"], key)
            if row["brazil"]:
                got = agri.brazil({}, key)
                self.assertTrue(got["conab"] or got["cane"] or got["lspa"], key)
            got = agri.market({}, key)
            self.assertEqual(got["errors"], [], key)
            self.assertTrue(got["prices"] or got["exports"] or got["futures"], key)
        self.assertTrue(agri.calendar({"crop": "soja"})["windows"])

    def test_bad_input(self):
        with self.assertRaises(ValueError):
            agri.balance({}, "XYZ")
        with self.assertRaises(ValueError):
            agri.calendar({"crop": "XYZ"})
        with self.assertRaises(LookupError):
            agri.brazil({}, "BOI")


if __name__ == "__main__":
    unittest.main()
