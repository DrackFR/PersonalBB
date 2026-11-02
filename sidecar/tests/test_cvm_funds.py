"""FHLD / FFLOW / FIIM over CVM fund open data: value parsing, the streaming CSV reader (old and Res. 175 headers,
misaligned rows), listings with both CDA names (cda_fi_ / cda_fie_), the CDA inversion (lent, short, ISIN-only rows,
two block-4 members), Res. 175 duplicates and subclasses in the informe diário, quota returns, the FII monthly report
(versions, old header) and the three commands end to end over the synthetic files (offline)."""

import _isolation  # noqa: F401

import io
import unittest
import zipfile
from unittest import mock

from personalbb_worker import config, cvmfunds as F, store
from personalbb_worker.net import SourceError
from personalbb_worker.sources import cvm_funds as S


def make_zip(files: dict[str, list[str]]) -> zipfile.ZipFile:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, lines in files.items():
            z.writestr(name, ("\n".join(lines) + "\n").encode("latin-1"))
    buf.seek(0)
    return zipfile.ZipFile(buf)


def clear_tables() -> None:
    conn = F.db()
    with conn:
        for table in ("cvmf_loaded", "cvmf_cda_pos", "cvmf_cda_fund", "cvmf_cda_agg", "cvmf_flow", "cvmf_reg", "cvmf_fii"):
            conn.execute(f"DELETE FROM {table}")


class ValuesTest(unittest.TestCase):
    def test_num(self):
        self.assertEqual(S.num("1234.5"), 1234.5)
        self.assertEqual(S.num("2.5E-05"), 2.5e-05)
        self.assertEqual(S.num("1.234,5"), 1234.5)
        self.assertIsNone(S.num(""))
        self.assertIsNone(S.num("  "))
        self.assertIsNone(S.num("n/d"))
        self.assertEqual(S.num("0"), 0.0)

    def test_cnpj(self):
        self.assertEqual(S.digits("12.345.678/0001-90"), "12345678000190")
        self.assertEqual(S.fmt_cnpj("12345678000190"), "12.345.678/0001-90")
        self.assertEqual(S.fmt_cnpj("123"), "123")

    def test_cpf_of_a_manager_is_never_returned(self):
        self.assertEqual(F._public_doc("12345678000190"), "12.345.678/0001-90")
        self.assertIsNone(F._public_doc("01638047707"))
        self.assertEqual(F._manager_doc("1638047707", "PF"), "01638047707")    # padded to a CPF, not to a CNPJ
        self.assertEqual(F._manager_doc("191", "PJ"), "00000000000191")


class CsvTest(unittest.TestCase):
    def test_old_header_aliases_and_misaligned_rows(self):
        z = make_zip({"x.csv": ['TP_FUNDO;CNPJ_FUNDO;DENOM_SOCIAL', 'FI;11.111.111/0001-11;FUNDO "ALFA', 'FI;22;B;extra', 'FI;33;C']})
        with S.Csv(z, "x.csv", S.FI_ALIASES) as c:
            i = c.need("CNPJ_FUNDO_CLASSE")
            rows = list(c)
            self.assertEqual([r[i] for r in rows], ["11.111.111/0001-11", "33"])
            self.assertEqual(rows[0][2], 'FUNDO "ALFA')    # an unbalanced quote does not swallow the next rows
            self.assertEqual(c.bad, 1)
            self.assertIsNone(c.col("ID_SUBCLASSE"))
            with self.assertRaises(SourceError):
                c.need("VL_QUOTA")

    def test_members(self):
        z = make_zip({"cda_fi_BLC_4_202510.csv": ["A"], "cda_fie_BLC_4_202510.csv": ["A"], "cda_fi_PL_202510.csv": ["A"],
                      "cda_fi_CONFID_202510.csv": ["A"]})
        self.assertEqual(S.members(z, "_BLC_4_"), ["cda_fi_BLC_4_202510.csv", "cda_fie_BLC_4_202510.csv"])
        self.assertEqual(S.member(z, "_pl_"), "cda_fi_PL_202510.csv")
        self.assertIsNone(S.member(z, "_BLC_8_"))


class ListingTest(unittest.TestCase):
    HTML = ('<a href="cda_fi_202509.zip">cda_fi_202509.zip</a> <a href="cda_fi_202510.zip">x</a> '
            '<a href="cda_fie_202510.zip">x</a> <a href="cda_fie_202511.zip">x</a> <a href="cda_fi_2016.zip">old</a>')

    def setUp(self):
        store.kv_set("cvmfunds:files:cda", "")

    def test_both_cda_names_listed_and_the_renamed_file_wins(self):
        found = S.re.findall(S._LISTED["cda"], self.HTML)
        self.assertEqual(S.files_by_key(found), {"202509": "cda_fi_202509.zip", "202510": "cda_fie_202510.zip",
                                                 "202511": "cda_fie_202511.zip"})

    def test_live_listing_and_download_use_the_listed_name(self):
        with mock.patch.object(config, "MODE", "live"), \
                mock.patch.object(S, "get_bytes", return_value=self.HTML.encode()) as gb, \
                mock.patch.object(S, "cached_file", return_value=("/tmp/x.zip", {"fetched_at": "t"})) as cf:
            pub = S.published("cda", force=True)
            self.assertEqual(pub["keys"], ["202509", "202510", "202511"])
            self.assertEqual(gb.call_args[0][0], f"{S.BASE}/FI/DOC/CDA/DADOS/")
            S.open_zip("cda", "202511", 60, pub["files"]["202511"])
            self.assertEqual(cf.call_args[0][:3], (f"{S.BASE}/FI/DOC/CDA/DADOS/cda_fie_202511.zip", "CVM", "cda_fie_202511.zip"))
            S.open_zip("diario", "202511", 60)
            self.assertTrue(cf.call_args[0][0].endswith("/FI/DOC/INF_DIARIO/DADOS/inf_diario_fi_202511.zip"))

    def test_empty_listing_is_an_error(self):
        with mock.patch.object(config, "MODE", "live"), mock.patch.object(S, "get_bytes", return_value=b"<html></html>"):
            with self.assertRaises(SourceError):
                S.published("cda", force=True)


BLC = ("TP_FUNDO_CLASSE;CNPJ_FUNDO_CLASSE;DENOM_SOCIAL;DT_COMPTC;TP_APLIC;QT_POS_FINAL;VL_MERC_POS_FINAL;VL_AQUIS_NEGOC;"
       "VL_VENDA_NEGOC;DT_CONFID_APLIC;CD_ATIVO;DS_ATIVO;CD_ISIN")
PL = "TP_FUNDO_CLASSE;CNPJ_FUNDO_CLASSE;DENOM_SOCIAL;DT_COMPTC;VL_PATRIM_LIQ"


def blc(cnpj: str, aplic: str, qty: float, value: float, code: str = "PETR4", isin: str = "BRPETRACNPR6", buy: str = "",
        confid: str = "") -> str:
    return f"CLASSES - FIF;{cnpj};FUNDO {cnpj};2025-10-31;{aplic};{qty};{value};{buy};;{confid};{code};PETROBRAS PN;{isin}"


class CdaTest(unittest.TestCase):
    def test_holding_kind(self):
        self.assertEqual(F.holding_kind("Ações"), "long")
        self.assertEqual(F.holding_kind("Certificado ou recibo de depósito de valores mobiliários"), "long")
        self.assertEqual(F.holding_kind("Brazilian Depository Receipt - BDR"), "long")
        self.assertEqual(F.holding_kind("Ações e outros TVM cedidos em empréstimo"), "lent")
        self.assertEqual(F.holding_kind("Obrigações por ações e outros TVM recebidos em empréstimo"), "short")
        self.assertIsNone(F.holding_kind("Opções - Posições titulares"))
        self.assertIsNone(F.holding_kind("Debêntures"))

    def test_scan_lent_short_isin_only_and_two_members(self):
        z = make_zip({
            "cda_fi_BLC_4_202510.csv": [BLC, blc("11", "Ações", 100, 3800, buy="380"), blc("11", "Ações e outros TVM cedidos em empréstimo", 20, 760),
                                        blc("22", "Ações", 50, 1900, code=""),
                                        blc("33", "Obrigações por ações e outros TVM recebidos em empréstimo", -10, -380, confid="2026-01-31"),
                                        blc("44", "Opções - Posições titulares", 5, 1)],
            "cda_fie_BLC_4_202510.csv": [BLC, blc("11", "Ações", 999, 99999), blc("55", "Ações", 10, 380)],
            "cda_fi_PL_202510.csv": [PL, "CLASSES - FIF;11;F11;2025-10-31;10000", "CLASSES - FIF;22;F22;2025-10-31;5000"],
            "cda_fie_PL_202510.csv": [PL, "CLASSES - FIF;11;F11;2025-10-31;1", "CLASSES - FIDC;55;F55;2025-10-31;2000"],
        })
        scan = F._cda_scan(z)
        self.assertEqual(scan["n_funds"], 3)
        self.assertEqual(scan["funds"]["11"][2], 10000.0)                  # first PL member wins
        self.assertEqual(scan["date"], "2025-10-31")
        pos, pos_isin, code_isin = F.canonical(scan["acc"])
        a = pos[("PETR4", "11")]
        self.assertEqual((a[F.Q], a[F.V], a[F.LQ], a[F.LV], a[F.BUY]), (120, 4560, 20, 760, 380))   # fund 11 not re-read
        self.assertEqual(pos[("PETR4", "22")][F.Q], 50)                   # ISIN-only row folded into the ticker
        short = pos[("PETR4", "33")]
        self.assertEqual((short[F.Q], short[F.SQ], short[F.SV], short[F.CONF]), (0, 10, 380, 1.0))
        self.assertEqual(pos[("PETR4", "55")][F.Q], 10)                   # FIDC class from the cda_fie_ member
        self.assertNotIn(("PETR4", "44"), pos)
        self.assertEqual(code_isin["PETR4"], "BRPETRACNPR6")
        totals = F._cda_totals(pos)["PETR4"]
        self.assertEqual(totals[0], 3)        # holders long
        self.assertEqual(totals[4], 1)        # short holders

    def test_missing_block_4_is_an_error(self):
        with self.assertRaises(SourceError):
            F._cda_scan(make_zip({"cda_fi_PL_202510.csv": [PL]}))

    def test_holder_rows_status_and_concentration(self):
        info = {"name": "F", "reg_name": None, "tp": "FI", "classe": "ACOES", "gestor": "G", "gestor_doc": "00000000000191",
                "admin": "A", "pl": 1000.0, "lent_qty": 0, "lent_value": 0, "buy_value": 0, "sell_value": 0, "confid": 0}
        now = {"a": {**info, "qty": 10, "value": 100}, "b": {**info, "qty": 5, "value": 50}, "c": {**info, "qty": 0, "value": 0}}
        before = {"a": {**info, "qty": 8, "value": 80}, "d": {**info, "qty": 3, "value": 30}}
        rows = F.holder_rows(now, before)
        self.assertEqual([(r["cnpj"], r["status"]) for r in rows], [("a", "up"), ("b", "new"), ("d", "exited")])
        self.assertAlmostEqual(rows[0]["pct_pl"], 0.1)
        self.assertAlmostEqual(rows[0]["chg_pct"], 0.25)
        self.assertIsNone(F.holder_rows(now, None)[0]["status"])
        c = F.concentration([75, 25])
        self.assertEqual((c["top5"], c["hhi"]), (1.0, 6250.0))
        self.assertIsNone(F.concentration([])["hhi"])


DIA = "TP_FUNDO_CLASSE;CNPJ_FUNDO_CLASSE;ID_SUBCLASSE;DT_COMPTC;VL_TOTAL;VL_QUOTA;VL_PATRIM_LIQ;CAPTC_DIA;RESG_DIA;NR_COTST"


class DiarioTest(unittest.TestCase):
    def scan(self, lines: list[str], header: str = DIA):
        z = make_zip({"inf_diario_fi_202510.csv": [header, *lines]})
        with S.Csv(z, "inf_diario_fi_202510.csv", S.FI_ALIASES) as c:
            return F._diario_scan(c, "202510")

    def test_labels_of_the_migration_are_joined_or_deduplicated(self):
        acc, last = self.scan([
            "FI;11;;2025-10-01;0;1.0;100;10;0;5", "FI;11;;2025-10-02;0;1.1;110;10;0;5",
            "CLASSES - FIF;11;;2025-10-03;0;1.2;120;5;1;6",
            "FI;22;;2025-10-01;0;1.0;100;10;0;5", "CLASSES - FIF;22;;2025-10-01;0;1.0;100;10;0;5",
            "CLASSES - FIF;22;;2025-10-01;0;1.0;100;10;0;5",                   # exact repeat of a fund-day
            "CLASSES - FIF;22;;2025-10-02;0;1.0;100;3;0;5",
            "CLASSES - FIF;33;;2025-09-30;0;1.0;100;99;0;5",                   # another month: ignored
        ])
        self.assertEqual(last, "2025-10-03")
        months = F.fund_months(acc)
        tp, cap, res, pl0, pl1, quota, sub, cot, d1, days = months["11"]
        self.assertEqual((tp, cap, res, pl0, pl1, quota, cot, d1, days), ("CLASSES - FIF", 25, 1, 100, 120, 1.2, 6, "2025-10-03", 3))
        self.assertEqual(months["22"][1:3], (13, 0))                      # overlapping labels: the longer one (new) kept
        self.assertNotIn("33", months)

    def test_old_header(self):
        acc, _ = self.scan(["FI;11.111.111/0001-11;2025-10-01;0;1.0;100;10;2;5"],
                           "TP_FUNDO;CNPJ_FUNDO;DT_COMPTC;VL_TOTAL;VL_QUOTA;VL_PATRIM_LIQ;CAPTC_DIA;RESG_DIA;NR_COTST")
        self.assertEqual(F.fund_months(acc)["11111111000111"][1:3], (10, 2))

    def test_subclasses_summed_unless_a_blank_row_is_their_total(self):
        acc, _ = self.scan(["CLASSES - FIF;11;S1;2025-10-01;0;1.0;60;6;0;3", "CLASSES - FIF;11;S2;2025-10-01;0;1.1;40;4;1;2"])
        m = F.fund_months(acc)["11"]
        self.assertEqual((m[1], m[2], m[4], m[6], m[7]), (10, 1, 100, "S1", 5))
        acc, _ = self.scan(["CLASSES - FIF;11;;2025-10-01;0;1.0;100;10;1;5", "CLASSES - FIF;11;S1;2025-10-01;0;1.0;60;6;0;3",
                            "CLASSES - FIF;11;S2;2025-10-01;0;1.1;40;4;1;2"])
        m = F.fund_months(acc)["11"]
        self.assertEqual((m[1], m[4], m[6]), (10, 100, ""))

    def test_returns_follow_one_series_and_skip_restructurings(self):
        r = F.monthly_returns({"202508": (1.0, ""), "202509": (1.1, ""), "202510": (2.0, ""), "202511": (2.1, "S1")})
        self.assertEqual(set(r), {"202509"})
        self.assertAlmostEqual(r["202509"], 0.1)
        self.assertAlmostEqual(F.compound({"a": 0.1, "b": 0.1}, ["a", "b"]), 0.21)
        self.assertIsNone(F.compound({"a": 0.1}, ["a", "b"]))

    def test_class_keys(self):
        self.assertEqual(F.class_key("Ações"), "ACOES")
        self.assertEqual(F.class_key("Renda Fixa"), "RF")
        self.assertEqual(F.class_key("Referenciado DI"), "RF")
        self.assertEqual(F.class_key("Multimercado"), "MULTI")
        self.assertEqual(F.class_key("Cambial"), "CAMBIAL")
        self.assertEqual(F.class_key(None), "OUTROS")


class FiiTest(unittest.TestCase):
    def test_latest_version_and_old_header(self):
        z = make_zip({"inf_mensal_fii_complemento_2024.csv": [
            "CNPJ_Fundo;Data_Referencia;Versao;Total_Numero_Cotistas;Patrimonio_Liquido;Percentual_Dividend_Yield_Mes",
            "11.000.000/0001-11;2024-01-01;2;1000;5000000;0.008", "11.000.000/0001-11;2024-01-01;1;900;4000000;0.007",
            "11.000.000/0001-11;2024-02-01;1;1100;5100000;"]})
        out = F._fii_part(z, "_complemento_", F._FII_COMP, True)
        jan, feb = out[("11000000000111", "2024-01")], out[("11000000000111", "2024-02")]
        self.assertEqual((jan["versao"], jan["cotistas"], jan["pl"], jan["dy"]), (2, 1000, 5e6, 0.008))
        self.assertIsNone(feb["dy"])
        self.assertIsNone(feb["nav"])                                   # column absent from the file

    def test_ticker_and_summary(self):
        self.assertEqual(F.fii_ticker("BRHGLGCTF004"), "HGLG11")
        self.assertIsNone(F.fii_ticker("BRPETRACNPR6"))
        base = {"cnpj": "11000000000111", "isin": "BRDMOLCTF000", "name": "N", "segment": "S", "mandate": "M", "gestao": "A",
                "admin": "X", "delivered": "d", "versao": 1, "pl": 90.0, "ativo": 100.0, "cotistas": 10, "cotistas_pf": 9,
                "nav": 1.0, "cotas": 90, "real_estate": 80.0, "securities": None, "fii_units": 5.0, "liquidity": 10.0}
        series = [{**base, "ref": f"2025-{m:02d}", "dy": 0.01, "ret_eff": 0.01, "ret_nav": 0.0, "fee": 0.001} for m in range(1, 13)]
        series.insert(0, {**base, "ref": "2024-12", "dy": 0.5, "ret_eff": None, "ret_nav": None, "fee": None})
        s = F.fii_summary(series)
        self.assertAlmostEqual(s["dy_12m"], 0.12)                     # the 13th month back is outside the window
        self.assertEqual(s["dy_months"], 12)
        self.assertAlmostEqual(s["ret_eff_12m"], 1.01 ** 12 - 1)
        self.assertAlmostEqual(s["fee_aa"], 0.012)
        self.assertAlmostEqual(s["leverage"], 0.1)
        self.assertAlmostEqual(s["pf_share"], 0.9)
        self.assertEqual((s["mix_real_estate"], s["mix_securities"], s["ticker"]), (0.8, None, "DMOL11"))


class FixturesEndToEndTest(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(config, "MODE", "fixtures")
        p.start()
        self.addCleanup(p.stop)
        clear_tables()

    def test_fhld_loads_progressively_then_inverts_the_portfolios(self):
        first = F.holders("PETR4", budget=1)
        self.assertTrue(first["missing"])
        for _ in range(5):
            d = F.holders("PETR4", budget=2)
        self.assertEqual(d["missing"], [])
        self.assertEqual(d["source"], "FIXTURE (sintético)")
        self.assertEqual(d["isin"], "BRPETRACNPR6")
        self.assertEqual(len(d["periods"]), F.KEEP_POSITIONS)
        self.assertIsNone(d["partial_period"])
        status = {r["name"]: r["status"] for r in d["holders"]}
        self.assertEqual(status["EXEMPLO MACRO FIF MULTIMERCADO (fictício)"], "exited")
        self.assertIn("EXEMPLO PREVIDÊNCIA FIFE AÇÕES (fictício)", status)        # reported by ISIN only
        self.assertEqual(d["summary"]["holders"], 3)
        self.assertEqual(d["summary"]["exited"], 1)
        self.assertTrue(d["registry"])
        self.assertEqual({g["gestor"] for g in d["by_manager"]}, {"GESTORA DEMO A (fictícia)", "GESTORA EXEMPLO B (fictícia)"})
        self.assertGreater(d["summary"]["lent_value"], 0)
        self.assertNotIn("_doc", d["holders"][0])
        by_isin = F.holders("BRPETRACNPR6")
        self.assertEqual(by_isin["code"], "PETR4")
        older = F.holders("PETR4", period=d["periods"][1])
        self.assertEqual(older["period"], d["periods"][1])
        vale = F.holders("VALE3")
        self.assertEqual(vale["summary"]["short_holders"], 1)
        self.assertEqual(vale["shorts"][0]["short_qty"], 100000)
        demo = F.holders("DEMO3")
        self.assertEqual([r["status"] for r in demo["holders"] if r["name"].startswith("TESTE")], ["new"])

    def test_fhld_rejects_bad_queries(self):
        with self.assertRaises(ValueError):
            F.holders("petrobras")
        for _ in range(3):
            F.holders("PETR4", budget=6)
        with self.assertRaises(ValueError):
            F.holders("PETR4", period="1999-01")

    def test_fhld_sets_a_thin_newest_month_aside(self):
        for _ in range(3):
            d = F.holders("PETR4", budget=6)
        newest = d["periods"][0].replace("-", "")
        conn = F.db()
        with conn:
            conn.execute("UPDATE cvmf_loaded SET n_funds=1 WHERE kind='cda' AND period=?", (newest,))
        d = F.holders("PETR4")
        self.assertEqual(d["partial_period"], d["periods"][0])
        self.assertEqual(d["period"], d["periods"][1])

    def test_fflow_by_class_and_manager(self):
        for _ in range(6):
            d = F.flows(budget=6)
        self.assertEqual(d["missing"], [])
        self.assertEqual([g["key"] for g in d["groups"]], ["ACOES", "RF", "MULTI", "CAMBIAL"])
        self.assertTrue(all(d["coverage"][w]["loaded"] == int(w) for w in d["coverage"]))
        self.assertIsNotNone(d["groups"][0]["net12"])
        self.assertTrue(d["top_in"] and all(f["net"] > 0 for f in d["top_in"]))
        self.assertTrue(all(f["net"] < 0 for f in d["top_out"]))
        no_fic = sum(g["funds"] for g in d["groups"])
        with_fic = sum(g["funds"] for g in F.flows(fic=True)["groups"])
        self.assertEqual(with_fic, no_fic + 1)
        acoes = F.flows(classe="acoes")
        self.assertEqual([g["key"] for g in acoes["groups"]], ["ACOES"])
        managers = F.flows(group="gestora", window=12)
        self.assertEqual(len(managers["groups"]), 3)
        self.assertTrue(all(g["key"].count(".") == 2 for g in managers["groups"]))
        one = F.flows(gestor="demo a")
        self.assertEqual(sum(g["funds"] for g in one["groups"]), 2)              # the FIC of manager A left out
        self.assertIn(len(d["series"]), (F.FLOW_KEYS - 1, F.FLOW_KEYS))      # the open month may have no day yet
        with self.assertRaises(ValueError):
            F.flows(group="x")
        with self.assertRaises(ValueError):
            F.flows(window=6)
        with self.assertRaises(ValueError):
            F.flows(classe="FII")

    def test_fflow_one_fund_across_layouts_and_subclasses(self):
        for _ in range(6):
            F.flows(budget=6)
        d = F.fund_flow("00.000.000/0001-01")
        self.assertEqual(d["registry"]["classe"], "ACOES")
        self.assertEqual(d["registry"]["gestor_doc"], "00.000.000/0001-91")
        self.assertEqual(d["windows"]["12"]["months"], 12)
        self.assertIsNotNone(d["windows"]["12"]["ret"])
        self.assertEqual({m["label"] for m in d["months"]}, {"FI", "CLASSES - FIF"})
        rf = F.fund_flow("00000000000707")
        # no return in the first month nor where the quota series moves from the class to subclass SUB1
        self.assertEqual(sum(1 for m in rf["months"] if m["ret"] is None), 2)
        with self.assertRaises(ValueError):
            F.fund_flow("123")
        with self.assertRaises(LookupError):
            F.fund_flow("99999999999999")

    def test_fiim(self):
        d = F.fii_list()
        self.assertEqual(len(d["funds"]), 3)
        self.assertEqual(d["funds"][0]["ticker"], "DMOS11")                      # largest net assets first
        self.assertIn("Logística", d["segments"])
        self.assertEqual([f["ticker"] for f in F.fii_list("logistica")["funds"]], ["DMOL11"])
        one = F.fii_detail("DMOL11")
        self.assertEqual(one["cnpj"], "11.000.000/0001-11")
        self.assertGreater(one["dy_12m"], 0)
        self.assertEqual(F.fii_detail("11000000000111")["ticker"], "DMOL11")
        with self.assertRaises(LookupError):
            F.fii_detail("XXXX11")
        with self.assertRaises(ValueError):
            F.fii_detail("12")


class RoutesTest(unittest.TestCase):
    def test_patterns(self):
        import re
        paths = ["/api/fhld/PETR4", "/api/fhld/BRPETRACNPR6", "/api/fflow", "/api/fflow/fund/00000000000101", "/api/fiim",
                 "/api/fiim/HGLG11"]
        for path in paths:
            self.assertTrue(any(re.match(rx, path) for rx, _h in F.ROUTES_GET), path)
        for _rx, h in F.ROUTES_GET:
            self.assertTrue(h.__doc__)


if __name__ == "__main__":
    unittest.main()
