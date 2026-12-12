"""Parsers of the keyless energy files (sources/energyfeeds.py): trimmed copies of the live layouts, offline."""
import _isolation  # noqa: F401  (first: pins the state and data dirs to a temp folder)

import io
import socket
import unittest
import zipfile
from datetime import date
from unittest import mock
from xml.sax.saxutils import escape

from personalbb_worker import config
from personalbb_worker.net import SourceError
from personalbb_worker.sources import energyfeeds as F


def xlsx(sheets: dict[str, list[list]]) -> bytes:
    """A minimal workbook: {sheet: rows}; strings as t="str" cells, numbers as values, None as no cell."""
    def col(i: int) -> str:
        s = ""
        i += 1
        while i:
            i, r = divmod(i - 1, 26)
            s = chr(65 + r) + s
        return s

    def sheet(rows):
        out = []
        for r, row in enumerate(rows, 1):
            cells = []
            for c, v in enumerate(row):
                if v is None:
                    continue
                ref = f"{col(c)}{r}"
                cells.append(f'<c r="{ref}" t="str"><v>{escape(v)}</v></c>' if isinstance(v, str) else f'<c r="{ref}"><v>{v}</v></c>')
            out.append(f'<row r="{r}">{"".join(cells)}</row>')
        return f'<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>{"".join(out)}</sheetData></worksheet>'

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        names = list(sheets)
        z.writestr("xl/workbook.xml",
                   '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                   'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>'
                   + "".join(f'<sheet name="{n}" sheetId="{i}" r:id="rId{i}"/>' for i, n in enumerate(names, 1))
                   + "</sheets></workbook>")
        z.writestr("xl/_rels/workbook.xml.rels",
                   '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   + "".join(f'<Relationship Id="rId{i}" Target="worksheets/sheet{i}.xml"/>' for i in range(1, len(names) + 1))
                   + "</Relationships>")
        for i, n in enumerate(names, 1):
            z.writestr(f"xl/worksheets/sheet{i}.xml", sheet(sheets[n]))
    return buf.getvalue()


def serial(d: date) -> int:
    return (d - date(1899, 12, 30)).days


class Ice(unittest.TestCase):
    HEAD = ["Price hub", "Trade date", "Delivery start date", "Delivery \nend date", "High price $/MWh", "Low price $/MWh",
            "Wtd avg price $/MWh", "Change", "Daily volume MWh", "Number of trades"]

    def test_known_hubs_by_delivery_day(self):
        d = date(2026, 12, 3)
        data = xlsx({"2026": [self.HEAD,
                              ["PJM WH Real Time Peak", serial(d) - 1, serial(d), serial(d), 61.0, 55.0, 58.25, 1.0, 800, 4],
                              ["Some Other Hub", serial(d) - 1, serial(d), serial(d), 9.0, 9.0, 9.0, 0.0, 1, 1]]})
        self.assertEqual(F.parse_ice(data, 2026), {"PJM_WEST": {"2026-12-03": [58.25, 61.0, 55.0, 800.0]}})

    def test_changed_layout_is_an_error(self):
        with self.assertRaises(SourceError):
            F.parse_ice(xlsx({"2026": [["Hub", "Price"], ["PJM WH Real Time Peak", 1.0]]}), 2026)
        with self.assertRaises(SourceError):
            F.parse_ice(b"not a zip", 2026)


class Tables(unittest.TestCase):
    def test_monthly_energy_review_series(self):
        csv = (b'"MSN","YYYYMM","Value","Column_Order","Description","Unit"\n'
               b'"BDPRMUS","202607","142.661",1,"Biodiesel Production","Million Gallons"\n'
               b'"BDPRMUS","202513","1700",1,"Biodiesel Production","Million Gallons"\n'
               b'"B1PRMUS","202607","Not Available",1,"Renewable Diesel","Million Gallons"\n'
               b'"BDPRPUS","202607","3396",1,"Biodiesel Production","Thousand Barrels"\n')
        self.assertEqual(F.parse_mer(csv), {"biodiesel": {"2026-07": 142.661}})
        with self.assertRaises(SourceError):
            F.parse_mer(b"<html>")

    def test_nrc_latest_day_and_start_of_the_outage(self):
        text = ("ReportDt|Unit|Power\n"
                "12/9/2026 12:00:00 AM|Alpha 1|100\n12/10/2026 12:00:00 AM|Alpha 1|0\n12/11/2026 12:00:00 AM|Alpha 1|0\n"
                "12/11/2026 12:00:00 AM|Beta 1|100\n12/10/2026 12:00:00 AM|Beta 1|100\nbroken line\n")
        got = F.parse_nrc(text)
        self.assertEqual(got["date"], "2026-12-11")
        self.assertEqual(got["units"][0], {"unit": "Alpha 1", "power": 0.0, "since": "2026-12-10"})
        self.assertIsNone(got["units"][1]["since"])
        self.assertEqual(got["days"]["2026-12-11"], [2, 1, 50.0])

    def test_storms_and_events(self):
        storms = F.parse_nhc({"activeStorms": [{"id": "al01", "name": "Ana", "classification": "TS", "intensity": "45",
                                                "latitudeNumeric": 20.5, "longitudeNumeric": -70.0},
                                               {"id": "bad", "name": "no position"}]})
        self.assertEqual([(s["name"], s["kt"], s["lat"]) for s in storms], [("Ana", 45.0, 20.5)])
        self.assertEqual(F.parse_nhc({"activeStorms": []}), [])
        events = F.parse_eonet({"events": [
            {"id": "E1", "title": "Fire", "categories": [{"id": "wildfires"}],
             "geometry": [{"date": "2026-12-01T00:00:00Z", "type": "Point", "coordinates": [-93.0, 30.0]},
                          {"date": "2026-12-03T00:00:00Z", "type": "Point", "coordinates": [-93.5, 30.5]}]},
            {"id": "E2", "title": "Area", "categories": [{"id": "floods"}], "geometry": [{"type": "Polygon", "coordinates": []}]}]})
        self.assertEqual([(e["id"], e["lat"], e["lon"], e["date"]) for e in events], [("E1", 30.5, -93.5, "2026-12-03")])
        with self.assertRaises(SourceError):
            F.parse_eonet({})


class Ons(unittest.TestCase):
    def test_cvu_last_week_and_highest_revision(self):
        head = "dat_iniciosemana;dat_fimsemana;num_revisao;cod_usinaplanejamento;id_subsistema;nom_usina;val_cvu\n"
        csv = head + ("2026-11-28;2026-12-04;0;47;SE;TERMORIO;200.5\n"
                      "2026-12-05;2026-12-11;0;47;SE;TERMORIO;210.0\n"
                      "2026-12-05;2026-12-11;1;47;SE;TERMORIO;215.0\n"
                      "2026-12-05;2026-12-11;0;96;NE;TERMOPE;\n")
        got = F.parse_cvu(csv.encode())
        self.assertEqual((got["start"], got["end"]), ("2026-12-05", "2026-12-11"))
        self.assertEqual(got["plants"], {"47": ["TERMORIO", "SE", 215.0]})

    def test_interruptions_are_one_event_per_disturbance(self):
        head = ("cod_perturbacao;din_interrupcaocarga;id_subsistema;nom_subsistema;id_estado;nom_agente;val_cargainterrompida_mw;"
                "val_tempomedio_minutos;val_energianaosuprida_mwh\n")
        csv = head + ("A/2026;2026-11-02 10:05:00;SE;Sudeste;SP;X;100;30;50\n"
                      "A/2026;2026-11-02 10:00:00;SE;Sudeste;RJ;Y;40.5;45;10\n"
                      "B/2024;2024-01-01 00:00:00;S;Sul;RS;Z;5;5;1\n")
        got = F.parse_interruptions(csv.encode("latin-1"), "2026-01-01")
        self.assertEqual(len(got["events"]), 1)
        e = got["events"][0]
        self.assertEqual((e["at"], e["states"], e["mw"], e["mwh"], e["minutes"]), ("2026-11-02 10:00", ["SP", "RJ"], 140.5, 60.0, 45.0))
        self.assertEqual(got["months"], {"2026-11": [1, 60.0]})
        with self.assertRaises(SourceError):
            F.parse_interruptions(b"a;b\n1;2\n", "2026-01-01")


class Anp(unittest.TestCase):
    def test_newest_file_of_the_page(self):
        page = (b'<a href="https://www.gov.br/anp/a/processamento-petroleo-m3-1990-2024.csv">a</a>'
                b'<a href="https://www.gov.br/anp/a/processamento-petroleo-m3-1990-2025.csv">b</a>')
        with mock.patch.object(F, "get_bytes", return_value=page):
            self.assertTrue(F.anp_link("https://x", "processamento-petroleo-m3-").endswith("2025.csv"))
            with self.assertRaises(SourceError):
                F.anp_link("https://x", "nada-")

    def test_refining_and_biofuels(self):
        refining = ("ANO;MÊS;UNIDADE DA FEDERAÇÃO;REFINARIA;MATÉRIA PRIMA;PROCESSADO\n"
                    "2026;OUT;SÃO PAULO;REPLAN;PETRÓLEO NACIONAL;1000,5\n2026;OUT;SÃO PAULO;REPLAN;OUTRAS CARGAS;10\n"
                    "2019;OUT;SÃO PAULO;REPLAN;PETRÓLEO NACIONAL;7\n")
        got = F.parse_refining(refining.encode("utf-8"), 2021)
        self.assertEqual(got["refineries"]["REPLAN"]["obs"], {"2026-10": 1010.5})
        self.assertEqual(got["feed"]["OUTRAS CARGAS"], {"2026-10": 10.0})
        eth = ("ANO;MÊS;GRANDE REGIÃO;UNIDADE DA FEDERAÇÃO;PRODUTO;PRODUÇÃO\n"
               "2026;OUT;REGIÃO SUDESTE;SÃO PAULO;ANIDRO;100\n2026;OUT;REGIÃO SUDESTE;MINAS GERAIS;HIDRATADO;50,5\n")
        got = F.parse_ethanol(eth.encode("latin-1"), 2021)
        self.assertEqual(got["2026-10"], {"ANIDRO": 100.0, "HIDRATADO": 50.5, "R:SUDESTE": 150.5})
        bio = "ANO;MÊS;GRANDE REGIÃO;PRODUÇÃO\n2026;Março;SUL;10,5\n2026;MAR;NORTE;1\n"
        self.assertEqual(F.parse_biodiesel_br(bio.encode("utf-8-sig")), {"2026-03": 11.5})


class Cdm(unittest.TestCase):
    def test_aggregates_registered_activities_and_issuances(self):
        head = ["CDM project reference number", "Registration project title", "Project type", "Website project status",
                "Simplified project status", "List of host countries", "Amount Of Reductions", "Date of EB decision"]
        rows = [[8.0, "Aterro", "Landfill gas", "Registered", "Registered", "BR", 1000.0, float(serial(date(2005, 3, 1)))],
                [9.0, "Eólica", "Wind", "Registered", "Registered with issuances", "CN", 500.0, float(serial(date(2008, 1, 1)))],
                [10.0, "Recusado", "Wind", "Rejected", "Rejected", "BR", 1.0, None]]
        issued = [["HostParty ISO2", "Issuance date", "Units - Total"], ["CN", float(serial(date(2020, 5, 1))), 250.0]]
        wb = {name: {i + 1: {c: v for c, v in enumerate(row) if v is not None} for i, row in enumerate(table)}
              for name, table in (("CDM activities", [head, *rows]), ("Issuances", issued))}
        got = F.reduce_cdm(wb)
        self.assertEqual(got["registered"], 2)
        self.assertEqual(got["hosts"], {"BR": [1, 1000.0], "CN": [1, 500.0]})
        self.assertEqual(got["years"], {"2005": 1, "2008": 1})
        self.assertEqual(got["status"]["Rejected"], 1)
        self.assertEqual(got["issued_by_year"], {"2020": 250.0})
        self.assertEqual([(b["ref"], b["registered"]) for b in got["brazil"]], [(8, "2005-03-01")])


class Steo(unittest.TestCase):
    def test_table_3d_months_and_forecast_start(self):
        data = xlsx({"Dates": [["Forecast Month -", None, None, "December 2026"], ["Last Historical Month---", None, None, 202611]],
                     "3dtab": [["Table 3d"], [None], [None, None, 2026, None, 2027], [None, None, "Nov", "Dec", "Jan"],
                               ["copr_world", "World total", 80.0, 81.0, 82.0], ["copr_IR", "Iran", 3.0, 3.1, 3.2],
                               ["other", "x", 1.0, 1.0, 1.0]]})
        got = F.parse_steo_oil(data)
        self.assertEqual(got["forecast_from"], "2026-12")
        self.assertEqual(got["series"]["copr_world"], {"2026-11": 80.0, "2026-12": 81.0, "2027-01": 82.0})
        self.assertEqual(got["series"]["copr_ir"]["2027-01"], 3.2)
        with self.assertRaises(SourceError):
            F.parse_steo_oil(xlsx({"3dtab": [["nothing"]]}))


class FixturesMode(unittest.TestCase):
    def test_every_feed_answers_offline(self):
        with mock.patch.object(config, "MODE", "fixtures"), \
                mock.patch.object(socket.socket, "connect", side_effect=AssertionError("network used")):
            year = date.today().year
            self.assertIn("RBRTE", F.eia_xls("pet", "PET_PRI_SPT_S1_D")[0])
            self.assertEqual(F.eia_xls("pet", "PET_PRI_SPT_S1_D")[0], F.eia_xls("pet", "PET_PRI_SPT_S1_D")[0])
            self.assertIn("PJM_WEST", F.ice_electric(year)[0])
            for got in (F.mer_biofuels(), F.nrc_status(), F.nhc(), F.eonet(), F.cvu(), F.interruptions(), F.anp_refining(),
                        F.anp_biofuels(), F.cdm(), F.pink_monthly(), F.steo_oil(), F.jodi_crude(year), F.eua_auctions(year),
                        F.yahoo_bars(("TTF=F",)), F.dayahead("DE-LU")):
                self.assertTrue(got[0])
            self.assertTrue(F.ons_balance(1)[0]["SE"])
            self.assertTrue(F.ons_table("ear", 2)[0])
            self.assertTrue(F.owid_chart("levelized-cost-of-energy")["rows"])
            self.assertTrue(F.prov("x", "u", "t", False)["fixture"])

    def test_spreadsheet_names_are_checked(self):
        with self.assertRaises(ValueError):
            F.eia_xls("pet", "../x")
        with self.assertRaises(ValueError):
            F.eia_xls("coal", "A")


if __name__ == "__main__":
    unittest.main()
