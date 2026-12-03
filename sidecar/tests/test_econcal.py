"""CAL: source parsers (IBGE, Copom Comunicado, Fed page), time zones, event building, values and consensus.

No network: COMUNICADO_2026 is the text of BCB Comunicado 43.383 (calendar of 2026), FED_PAGE a trimmed
federalreserve.gov fomccalendars.htm panel, IBGE rows have the shape of servicodados /api/v3/calendario."""

from _isolation import TMP as _TMP  # noqa: F401

import unittest
from datetime import date
from unittest import mock

from personalbb_worker import config, econcal as C, store
from personalbb_worker.sources import bcb_site, fed, ibge

COMUNICADO_2026 = (
    "1. De acordo com o estabelecido no parágrafo único do art. 3º do Regulamento anexo à Resolução BCB nº 61, de 13 de janeiro "
    "de 2021, divulgo o calendário das reuniões ordinárias do Comitê de Política Monetária (Copom) para o ano de 2026. Datas das "
    "Reuniões&#58; 27 e 28 de janeiro 17 e 18 de março 28 e 29 de abril 16 e 17 junho 4 e 5 de agosto 15 e 16 de setembro "
    "3 e 4 de novembro 8 e 9 de dezembro &#160; 2. As reuniões ordinárias são realizadas em duas sessões")
FED_PAGE = """<h4><a id="1">2026 FOMC Meetings</a></h4>
<div class="fomc-meeting__month col-xs-5"><strong>October</strong></div><div class="fomc-meeting__date col-xs-4">27-28</div>
<div class="fomc-meeting__month col-xs-5"><strong>Dec</strong></div><div class="fomc-meeting__date col-xs-4">8-9*</div>
<h4><a id="2">2027 FOMC Meetings</a></h4>
<div class="fomc-meeting__month col-xs-5"><strong>Apr/May</strong></div><div class="fomc-meeting__date col-xs-4">30-1</div>
<div class="fomc-meeting__month col-xs-5"><strong>June</strong></div><div class="fomc-meeting__date col-xs-4">(notation vote)</div>"""


def _ibge(i, title, when, y=2026, m=9):
    return {"id": i, "titulo": title, "data_divulgacao": when, "tipo_id": 1, "tipo": "Divulgação de Indicadores", "nome_produto": title,
            "ano_referencia_inicio": y, "mes_referencia_inicio": m, "link": ""}


class ParseTest(unittest.TestCase):
    def test_copom_comunicado(self):
        text = bcb_site.plain(COMUNICADO_2026)
        ms = bcb_site.parse_meetings(text, 2026)
        self.assertEqual(len(ms), 8)
        self.assertEqual(ms[0], (date(2026, 1, 27), date(2026, 1, 28)))
        self.assertEqual(ms[3], (date(2026, 6, 16), date(2026, 6, 17)))  # "16 e 17 junho" (no "de")
        self.assertEqual(ms[-1], (date(2026, 12, 8), date(2026, 12, 9)))
        self.assertEqual(bcb_site.parse_meetings("Datas das Reuniões: 30 de abril e 1º de maio", 2030),
                         [(date(2030, 4, 30), date(2030, 5, 1))])

    def test_fed_page(self):
        ms = fed.parse(FED_PAGE)
        self.assertEqual(ms, [{"start": "2026-10-27", "end": "2026-10-28", "sep": False},
                              {"start": "2026-12-08", "end": "2026-12-09", "sep": True},
                              {"start": "2027-04-30", "end": "2027-05-01", "sep": False}])

    def test_ibge_release_is_utc(self):
        r = ibge.release(_ibge(4331, "Pesquisa Nacional por Amostra de Domicílios Contínua Mensal", "27/11/2026 12:00:00", 2026, 10))
        self.assertEqual((r["at"], r["ref"], r["id"]), ("2026-11-27T12:00:00Z", "10/2026", "ibge:4331"))


class TimeTest(unittest.TestCase):
    def test_us_eastern_dst(self):
        self.assertEqual(C.us_eastern_offset(date(2026, 3, 7)), 5)
        self.assertEqual(C.us_eastern_offset(date(2026, 3, 8)), 4)   # 2nd Sunday of March 2026
        self.assertEqual(C.us_eastern_offset(date(2026, 10, 31)), 4)
        self.assertEqual(C.us_eastern_offset(date(2026, 11, 1)), 5)  # 1st Sunday of November 2026
        self.assertEqual(C.et_to_utc(date(2026, 10, 28), "14:00"), "2026-10-28T18:00:00Z")
        self.assertEqual(C.et_to_utc(date(2026, 11, 10), "08:30"), "2026-11-10T13:30:00Z")
        self.assertEqual(C.brt_to_utc(date(2026, 11, 4), "18:30"), "2026-11-04T21:30:00Z")

    def test_weekly_rules(self):
        self.assertEqual(C.next_tuesday(date(2026, 11, 4)), date(2026, 11, 10))  # Wednesday decision -> Tuesday minutes
        self.assertEqual(C.next_tuesday(date(2026, 11, 3)), date(2026, 11, 10))
        self.assertEqual(C.first_business_day_of_week(date(2026, 2, 16)), date(2026, 2, 18))  # Carnaval Mon+Tue
        days = [e["date"] for e in C.focus_events(date(2026, 10, 25), date(2026, 11, 10))]
        self.assertEqual(days, ["2026-10-26", "2026-11-03", "2026-11-09"])  # 2026-11-02 is Finados (Monday)


class EventTest(unittest.TestCase):
    def test_copom_and_values(self):
        cal = [{"year": 2026, "meetings": [["2026-09-15", "2026-09-16"], ["2026-11-03", "2026-11-04"]]}]
        sts = [{"meeting": 281, "date": "2026-09-16", "title": "Copom reduz a taxa Selic para 13,75% a.a.", "selic": 13.75}]
        ev = C.copom_events(cal, sts)
        self.assertEqual([e["key"] for e in ev], ["COPOM", "COPOM_ATA", "COPOM", "COPOM_ATA"])
        past, ata, nxt = ev[0], ev[1], ev[2]
        self.assertEqual((past["ref"], past["at"], past["actual"]["value"]), ("R1/2026", "2026-09-16T21:30:00Z", 13.75))
        self.assertEqual((ata["date"], ata["at"]), ("2026-09-22", "2026-09-22T11:00:00Z"))
        self.assertIsNone(nxt["actual"])
        series = {"SGS:432": {"unit": "% a.a.", "obs": [{"date": "2026-09-16", "value": 14.0}, {"date": "2026-09-17", "value": 13.75},
                                                        {"date": "2026-10-27", "value": 13.75}]}}
        C.attach_values(ev, series, date(2026, 10, 28))
        self.assertEqual((past["prior"]["value"], nxt["prior"]["value"]), (14.0, 13.75))
        C.attach_consensus(ev, None, {"date": "2026-10-23", "meetings": [{"meeting": "R2/2026", "median": 13.5, "resp": 137}]}, date(2026, 10, 28))
        self.assertEqual(nxt["consensus"]["value"], 13.5)
        self.assertIsNone(past["consensus"])  # no consensus for decisions already taken

    def test_ibge_reference_month_picks_actual_and_prior(self):
        rows = [ibge.release(_ibge(1, "Índice Nacional de Preços ao Consumidor Amplo", "09/10/2026 12:00:00", 2026, 9)),
                ibge.release(_ibge(2, "Índice Nacional de Preços ao Consumidor Amplo", "12/11/2026 12:00:00", 2026, 10)),
                ibge.release(_ibge(3, "Sistema de Contas Nacionais Trimestrais", "02/12/2026 12:00:00", 2026, 7)),
                ibge.release(_ibge(4, "Pesquisa de Estoques", "20/11/2026 12:00:00"))]
        ev = C.ibge_events(rows)
        self.assertEqual([e["importance"] for e in ev], [3, 3, 3, 1])
        self.assertEqual(ev[2]["ref"], "3T2026")
        obs = [{"date": "2026-08-01", "value": -0.32}, {"date": "2026-09-01", "value": 0.82}]
        C.attach_values(ev, {"SGS:433": {"unit": "% a.m.", "obs": obs}}, date(2026, 10, 28))
        self.assertEqual((ev[0]["prior"]["value"], ev[0]["actual"]["value"]), (-0.32, 0.82))
        self.assertEqual((ev[1]["prior"]["value"], ev[1]["actual"]), (0.82, None))
        C.attach_consensus(ev, {"date": "2026-10-23", "months": [{"month": "10/2026", "median": 0.28, "resp": 135}]}, None, date(2026, 10, 28))
        self.assertEqual(ev[1]["consensus"]["value"], 0.28)
        self.assertIsNone(ev[0]["consensus"])

    def test_us_latest_past_gets_actual(self):
        ev = C.fred_events({10: ["2026-09-11", "2026-10-14", "2026-11-10"]})
        self.assertEqual(ev[0]["at"], "2026-09-11T12:30:00Z")
        obs = [{"date": "2026-07-01", "value": 100.0}, {"date": "2026-08-01", "value": 100.5}, {"date": "2026-09-01", "value": 101.0}]
        C.attach_values(ev, {"FRED:CPIAUCSL": {"unit": "", "obs": obs}}, date(2026, 10, 28))
        old, last, nxt = ev
        self.assertIsNone(old["actual"])  # older occurrence: the latest observation is not its value
        self.assertAlmostEqual(last["actual"]["value"], (101.0 / 100.5 - 1) * 100)
        self.assertAlmostEqual(last["prior"]["value"], 0.5)
        self.assertEqual((nxt["prior"]["unit"], nxt["prior"]["period"]), ("% m/m", "2026-09-01"))
        p = C.fred_events({50: ["2026-11-06"]})
        C.attach_values(p, {"FRED:PAYEMS": {"unit": "", "obs": [{"date": "2026-08-01", "value": 159000.0}, {"date": "2026-09-01", "value": 159029.0}]}},
                        date(2026, 10, 28))
        self.assertEqual((p[0]["prior"]["value"], p[0]["prior"]["unit"]), (29.0, "Δ mil"))

    def test_us_release_today_before_its_time_is_upcoming(self):
        # Before 08:30 ET on the release day the series still ends at the previous period: the row must keep
        # prior = latest observation (not the one before it) and get no actual; after the time it is released.
        from datetime import datetime, timezone
        obs = [{"date": "2026-08-01", "value": 100.0}, {"date": "2026-09-01", "value": 100.3}, {"date": "2026-10-01", "value": 100.5}]
        s = {"FRED:CPIAUCSL": {"unit": "", "obs": obs}}
        ev = C.fred_events({10: ["2026-10-14", "2026-11-13"]})
        C.attach_values(ev, s, date(2026, 11, 13), datetime(2026, 11, 13, 11, 0, tzinfo=timezone.utc))
        last, today = ev
        self.assertIsNone(today["actual"])
        self.assertEqual(today["prior"]["period"], "2026-10-01")
        self.assertAlmostEqual(today["prior"]["value"], (100.5 / 100.3 - 1) * 100)
        self.assertEqual(last["actual"]["period"], "2026-10-01")  # the previous occurrence is still the latest released
        ev = C.fred_events({10: ["2026-10-14", "2026-11-13"]})
        C.attach_values(ev, s, date(2026, 11, 13), datetime(2026, 11, 13, 14, 0, tzinfo=timezone.utc))
        self.assertEqual(ev[1]["actual"]["period"], "2026-10-01")  # after 13:30 UTC: released (stale actual, filtered downstream)
        self.assertIsNone(ev[0]["actual"])


class HandlerTest(unittest.TestCase):
    def setUp(self):
        store.db().execute("DELETE FROM kv WHERE k LIKE 'cal:%'")
        store.db().commit()

    def test_validation_and_fixtures(self):
        with mock.patch.object(config, "MODE", "fixtures"):
            r = C.h_calendar({"from": "2026-10-01", "to": "2026-10-31", "region": "BR"})
            self.assertTrue(r["fixture"])
            self.assertTrue(r["events"])
            self.assertTrue(all(e["country"] == "BR" for e in r["events"]))
            self.assertRaises(ValueError, C.h_calendar, {"from": "2026-10-31", "to": "2026-10-01"})
            self.assertRaises(ValueError, C.h_calendar, {"region": "EU"})

    def test_live_path_with_mocked_sources(self):
        today = date.today()
        when = today.strftime("%d/%m/%Y") + " 12:00:00"
        rows = [ibge.release(_ibge(9, "Índice Nacional de Preços ao Consumidor Amplo", when, today.year, today.month))]
        with mock.patch.object(config, "MODE", "live"), mock.patch.object(config, "FRED_API_KEY", ""), \
                mock.patch.object(ibge, "releases", return_value=rows), \
                mock.patch.object(bcb_site, "calendar_notices", return_value=[]), \
                mock.patch.object(bcb_site, "statements", return_value=[]), \
                mock.patch.object(fed, "meetings", return_value=[{"start": today.isoformat(), "end": today.isoformat(), "sep": True}]), \
                mock.patch("personalbb_worker.app._series", side_effect=ValueError("offline")), \
                mock.patch("personalbb_worker.focus.h_monthly", side_effect=ValueError("offline")), \
                mock.patch("personalbb_worker.focus.h_copom", side_effect=ValueError("offline")):
            r = C.h_calendar({})
        keys = [e["key"] for e in r["events"]]
        self.assertIn("IPCA", keys)
        self.assertIn("FOMC", keys)
        self.assertIn("FRED_API_KEY", r["sources"]["FRED (agenda EUA)"]["error"])
        self.assertIsNone(r["sources"]["IBGE"]["error"])
        self.assertTrue(all("transform" not in e and "focus" not in e for e in r["events"]))


if __name__ == "__main__":
    unittest.main()
