"""ALT sources and views: ONS load files (layout of the live 2026 file), Comex Stat API answers, ANP price files (plain,
Latin-1 and zipped, semesters added up and 4-week files restating weeks), CAGED via SGS, Tesouro Transparente's price
history; the derived views (y/y, 12-month sums, weekly / monthly buckets, price changes) and the handlers in fixtures
mode, all offline."""

import _isolation  # noqa: F401

import io
import tempfile
import unittest
import zipfile
from datetime import date
from pathlib import Path
from unittest import mock

from personalbb_worker import altdata as A, config
from personalbb_worker.net import SourceError
from personalbb_worker.sources import anp, caged, comexstat, ons, tesouro_transparente as tt

# Header and rows as in dataset/carga_energia_di/CARGA_ENERGIA_2026.csv (ONS S3, fetched 2026-11-02).
ONS_CSV = b"""id_subsistema;nom_subsistema;din_instante;val_cargaenergiamwmed
N;Norte;2026-01-01;7649.438875000001
NE;Nordeste;2026-01-01;12269.972583333334
S;Sul;2026-01-01;11203.195916666666
SE;Sudeste/Centro-Oeste;2026-01-01;40463.7935
N;Norte;2026-01-02;7700
SE;Sudeste/Centro-Oeste;2026-01-02;41000
"""

ANP_HEADER = ("Regiao - Sigla;Estado - Sigla;Municipio;Revenda;CNPJ da Revenda;Nome da Rua;Numero Rua;Complemento;Bairro;"
              "Cep;Produto;Data da Coleta;Valor de Venda;Valor de Compra;Unidade de Medida;Bandeira\n")


def anp_row(uf: str, product: str, day: str, price: str) -> str:
    return f"SE;{uf};SÃO PAULO;POSTO;00.000.000/0001-00;RUA;1;;CENTRO;01000-000;{product};{day};{price};;R$ / litro;BRANCA\n"


TD_CSV = ("Tipo Titulo;Data Vencimento;Data Base;Taxa Compra Manha;Taxa Venda Manha;PU Compra Manha;PU Venda Manha;PU Base Manha\n"
          "Tesouro IPCA+ com Juros Semestrais;15/05/2035;02/01/2024;5,62;5,74;4.214,51;4.172,10;4.172,10\n"
          "Tesouro IPCA+ com Juros Semestrais;15/05/2035;03/01/2024;5,60;5,72;4.220,00;4.180,00;4.180,00\n"
          "Tesouro Prefixado;01/01/2024;29/12/2023;10,00;10,10;999,10;998,90;998,90\n"
          "Tesouro Selic;01/03/2029;03/01/2024;0,0567;0,0667;14.000,12;13.990,00;13.990,00\n").encode("utf-8")


class OnsTest(unittest.TestCase):
    def test_parse_and_sin_only_when_all_four(self):
        t = ons.table(ons.parse(ONS_CSV))
        self.assertEqual(t["dates"], ["2026-01-01", "2026-01-02"])
        self.assertAlmostEqual(t["SE"][0], 40463.7935)
        self.assertAlmostEqual(t[ons.SIN][0], 7649.438875000001 + 12269.972583333334 + 11203.195916666666 + 40463.7935)
        self.assertIsNone(t[ons.SIN][1])
        self.assertIsNone(t["S"][1])

    def test_layout_change_is_refused(self):
        with self.assertRaises(SourceError):
            ons.parse(b"subsistema;data;carga\nN;2026-01-01;1\n")

    def test_live_years_and_stale_flag(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "f.csv"
            p.write_bytes(ONS_CSV)
            meta = {"fetched_at": "2026-11-02T10:00:00+00:00", "stale": True}
            with mock.patch.object(config, "MODE", "live"), mock.patch.object(ons, "cached_file", return_value=(p, meta)) as cf:
                out = ons.load(1)
        self.assertEqual(cf.call_count, 2)  # last year and this year
        self.assertTrue(out["meta"]["stale"])
        self.assertFalse(out["fixture"])

    def test_weekly_and_monthly_buckets_keep_complete_periods(self):
        days = [f"2026-01-{d:02d}" for d in range(1, 32)] + ["2026-02-01"]
        keys, vals = A.bucket(days, {"X": [float(i) for i in range(len(days))]}, "W")
        self.assertEqual(keys, ["2026-01-05", "2026-01-12", "2026-01-19", "2026-01-26"])  # 1–4 Jan is a partial week
        self.assertEqual(vals["X"][0], sum(range(4, 11)) / 7)
        keys, _ = A.bucket(days, {"X": [1.0] * len(days)}, "M")
        self.assertEqual(keys, ["2026-01"])  # February has one day only


class ComexTest(unittest.TestCase):
    def test_body(self):
        b = comexstat.body("BOVINA", "export", "2024-01", "2026-10")
        self.assertEqual(b["filters"], [{"filter": "heading", "values": ["0201", "0202"]}])
        self.assertEqual(b["metrics"], ["metricFOB", "metricKG"])
        self.assertTrue(b["monthDetail"])
        self.assertEqual(comexstat.body("TOTAL", "import", "2024-01", "2024-02")["filters"], [])

    def test_parse_sums_rows_of_a_month(self):
        resp = {"data": {"list": [{"year": "2025", "monthNumber": "2", "metricFOB": "100", "metricKG": "50"},
                                  {"year": "2025", "monthNumber": "2", "metricFOB": 1, "metricKG": 2},
                                  {"year": 2025, "month": 1, "metricFOB": "10", "metricKG": "5"}]}}
        self.assertEqual(comexstat.parse(resp), {"2025-01": [10.0, 5.0], "2025-02": [101.0, 52.0]})

    def test_parse_refuses_other_shapes(self):
        for bad in ({"list": []}, {"data": {"list": [{"metricFOB": 1}]}}, {"data": {"list": [{"year": 2025, "monthNumber": 1,
                                                                                                "metricFOB": "x"}]}}):
            with self.assertRaises(SourceError):
                comexstat.parse(bad)

    def test_unknown_product_or_flow(self):
        with self.assertRaises(ValueError):
            comexstat.monthly("OURO", "export", 2)
        with self.assertRaises(ValueError):
            comexstat.monthly("SOJA", "transit", 2)

    def test_view_yoy_12m_and_ytd(self):
        months = {f"{y}-{m:02d}": [float(100 * (y - 2023) + m), 10.0] for y in (2024, 2025) for m in range(1, 13)}
        months.update({"2026-01": [300.0, 20.0], "2026-02": [310.0, 10.0]})
        v = A.comex_view(months)
        i = v["months"].index("2025-03")
        self.assertAlmostEqual(v["fob_yoy"][i], 203 / 103 - 1)
        self.assertEqual(v["fob_12m"][v["months"].index("2024-12")], sum(100 + m for m in range(1, 13)))
        self.assertIsNone(v["fob_12m"][v["months"].index("2024-11")])
        last = v["latest"]
        self.assertEqual((last["month"], last["ytd_months"]), ("2026-02", 2))
        self.assertAlmostEqual(last["ytd_yoy"], 610 / (201 + 202) - 1)
        self.assertAlmostEqual(last["price"], 310 / 10 * 1000)


class AnpTest(unittest.TestCase):
    def test_semester_urls(self):
        self.assertTrue(anp.semester_url(2021, 2).endswith("/dsas/ca/ca-2021-02.csv"))
        self.assertTrue(anp.semester_url(2022, 1).endswith("/dsas/ca/precos-semestrais-ca.zip"))
        self.assertTrue(anp.semester_url(2025, 1).endswith("/dsas/ca/ca-2025-01.zip"))

    def test_week_is_keyed_by_its_sunday(self):
        self.assertEqual(anp.week_of(date(2026, 11, 1)), "2026-11-01")  # Sunday
        self.assertEqual(anp.week_of(date(2026, 11, 7)), "2026-11-01")  # Saturday
        self.assertEqual(anp.week_of(date(2026, 11, 2)), "2026-11-01")

    def test_reduce_plain_latin1_and_zip(self):
        text = ANP_HEADER + anp_row("SP", "GASOLINA", "03/11/2026", "6,00") + anp_row("RJ", "GASOLINA", "04/11/2026", "6,40") \
            + anp_row("SP", "ETANOL", "03/11/2026", "4,10") + anp_row("SP", "QUEROSENE", "03/11/2026", "9,00") \
            + anp_row("SP", "GASOLINA", "data ruim", "6,00")
        for data in (text.encode("utf-8"), text.encode("latin-1")):
            out = anp.reduce(data)
            self.assertEqual(out["GASOLINA"]["2026-11-01"]["BR"], [12.4, 2])
            self.assertEqual(out["GASOLINA"]["2026-11-01"]["SP"], [6.0, 1])
            self.assertNotIn("QUEROSENE", out)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("ca-2025-01.csv", ANP_HEADER + anp_row("SP", "DIESEL", "05/01/2025", "6,10"))
            z.writestr("ca-2025-02.csv", ANP_HEADER + anp_row("SP", "DIESEL", "06/07/2025", "6,20"))
        out = anp.reduce(buf.getvalue())
        self.assertEqual(sorted(out["DIESEL"]), ["2025-01-05", "2025-07-06"])
        with self.assertRaises(SourceError):
            anp.reduce(b"Produto;Valor\nGASOLINA;6\n")

    def test_merge_adds_semesters_and_recent_files_restate(self):
        s1 = {"GASOLINA": {"2025-06-29": {"BR": [12.0, 2]}}}
        s2 = {"GASOLINA": {"2025-06-29": {"BR": [6.0, 1]}, "2025-07-06": {"BR": [6.0, 1]}}}
        recent = {"GASOLINA": {"2025-07-06": {"BR": [7.0, 1]}}}
        out = anp.merge([s1, s2], [recent])
        self.assertEqual(out["GASOLINA"]["2025-06-29"]["BR"], [18.0, 3])
        self.assertEqual(out["GASOLINA"]["2025-07-06"]["BR"], [7.0, 1])

    def test_view_changes(self):
        weeks = ["2025-11-02"] + [f"2026-10-{d:02d}" for d in (4, 11, 18, 25)] + ["2026-11-01"]
        cells = {"ETANOL": {w: {"BR": [4.0 + 0.1 * i, 1], "SP": [3.9, 1]} for i, w in enumerate(weeks)}}
        v = A.anp_view(cells, "BR")
        last = v["latest"]["ETANOL"]
        self.assertAlmostEqual(last["price"], 4.5)
        self.assertAlmostEqual(last["chg_1w"], 4.5 / 4.4 - 1)
        self.assertAlmostEqual(last["chg_4w"], 4.5 / 4.1 - 1)
        self.assertAlmostEqual(last["chg_52w"], 4.5 / 4.0 - 1)
        self.assertEqual(list(v["prices"]), ["ETANOL"])


class CagedTest(unittest.TestCase):
    def test_view_net_and_12m(self):
        obs = [(f"{2024 + (m - 1) // 12}-{(m - 1) % 12 + 1:02d}-01", 1000.0 + 10 * m) for m in range(1, 26)]
        v = A.caged_view(obs)
        self.assertIsNone(v["net"][0])
        self.assertEqual(v["net"][1], 10.0)
        self.assertIsNone(v["net_12m"][11])
        self.assertEqual(v["net_12m"][12], 120.0)
        self.assertEqual(v["latest"]["month"], "2026-01")

    def test_live_uses_sgs_and_flags_errors(self):
        s = {"obs": [{"date": "2026-08-01", "value": 1.0}, {"date": "2026-09-01", "value": None}], "url": "u",
             "ingested_at": "t", "stale": True, "error": "x"}
        with mock.patch.object(config, "MODE", "live"), mock.patch.object(caged.bcb, "series", return_value=s) as series:
            out = caged.stock(3)
        series.assert_called_once_with(caged.CODE, 4)
        self.assertEqual(out["obs"], [("2026-08-01", 1.0)])
        self.assertTrue(out["meta"]["stale"])
        with mock.patch.object(config, "MODE", "live"), \
                mock.patch.object(caged.bcb, "series", return_value={**s, "obs": []}), self.assertRaises(LookupError):
            A.h_caged({})


class TesouroTransparenteTest(unittest.TestCase):
    def test_parse_slug_and_kind(self):
        titles = tt.parse(TD_CSV)
        key = "tesouro-ipca-com-juros-semestrais-15052035"
        self.assertIn(key, titles)
        self.assertEqual(titles[key]["kind"], "NTN-B")
        self.assertEqual(titles[key]["rows"]["2024-01-02"], [5.62, 5.74, 4214.51, 4172.10, 4172.10])
        self.assertEqual(tt.kind_of("Tesouro Prefixado com Juros Semestrais"), "NTN-F")
        self.assertEqual(tt.kind_of("Tesouro Renda+ Aposentadoria Extra"), "NTN-B1")
        self.assertEqual(tt.kind_of("Tesouro IPCA+"), "NTN-B-P")
        self.assertEqual(tt.slug("Tesouro Prefixado", "2029-01-01"), "tesouro-prefixado-01012029")
        with self.assertRaises(SourceError):
            tt.parse(b"Titulo;Data\nX;01/01/2020\n")

    def test_history_catalogue_window_and_curve(self):
        titles = tt.parse(TD_CSV)
        cat = A.td_history(titles, None, None, None)["titles"]
        self.assertEqual(len(cat), 3)
        h = A.td_history(titles, "TESOURO-IPCA-COM-JUROS-SEMESTRAIS-15052035", "2024-01-03", None)
        self.assertEqual([p["date"] for p in h["points"]], ["2024-01-03"])
        self.assertEqual(h["points"][0]["buy_rate"], 5.60)
        with self.assertRaises(LookupError):
            A.td_history(titles, "tesouro-nada-01012030", None, None)
        c = A.td_curve(titles, "2024-01-05")
        self.assertEqual(c["base_date"], "2024-01-03")
        self.assertEqual({r["kind"] for r in c["titles"]}, {"NTN-B", "LFT"})  # the matured LTN is not in the curve
        with self.assertRaises(LookupError):
            A.td_curve(titles, "2000-01-01")


class HandlersFixturesTest(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(config, "MODE", "fixtures")
        p.start()
        self.addCleanup(p.stop)

    def test_every_route_answers_offline(self):
        for h, q in ((A.h_comex, {"product": "minerio", "flow": "import"}), (A.h_ons, {"freq": "D", "years": "1"}),
                     (A.h_ons, {}), (A.h_anp, {"uf": "sp"}), (A.h_caged, {}), (A.h_td_history, {}),
                     (A.h_td_curve, {"date": "2025-06-30"})):
            out = h(q)
            self.assertTrue(out["fixture"], h.__name__)
        sym = A.h_td_history({})["titles"][0]["symbol"]
        self.assertTrue(A.h_td_history({"title": sym})["points"])
        ons_out = A.h_ons({"freq": "M"})
        self.assertEqual(len(ons_out["series"]), 5)
        self.assertIsNotNone(ons_out["latest"][ons.SIN]["yoy"])

    def test_bad_params(self):
        for h, q in ((A.h_ons, {"freq": "Q"}), (A.h_anp, {"uf": "XX"}), (A.h_comex, {"years": "0"}),
                     (A.h_comex, {"years": "abc"}), (A.h_td_history, {"start": "02/01/2024"})):
            with self.assertRaises(ValueError, msg=str(q)):
                h(q)


if __name__ == "__main__":
    unittest.main()
