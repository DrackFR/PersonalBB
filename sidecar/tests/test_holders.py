"""HDS: CVM FRE shareholder tables and SEC Schedule 13D/13G parsing (network mocked).
FRE rows mirror fre_cia_aberta_2026.zip (Petrobras, version 12, trimmed); the XML mirrors structured
13G/13D primary_doc.xml files (Apple 2026, GameStop 2026), trimmed."""

from _isolation import TMP as _TMP  # noqa: F401

import csv
import io
import os
import unittest
import zipfile
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import holders, store
from personalbb_worker.sources import edgar

CNPJ = "33.000.167/0001-01"
Y = 2026
POS_COLS = ["CNPJ_Companhia", "Data_Referencia", "Versao", "ID_Documento", "Nome_Companhia", "ID_Acionista", "Acionista",
            "Tipo_Pessoa_Acionista", "CPF_CNPJ_Acionista", "ID_Acionista_Relacionado", "Acionista_Relacionado",
            "Tipo_Pessoa_Acionista_Relacionado", "CPF_CNPJ_Acionista_Relacionado", "Quantidade_Acao_Ordinaria_Circulacao",
            "Percentual_Acao_Ordinaria_Circulacao", "Quantidade_Acao_Preferencial_Circulacao", "Percentual_Acao_Preferencial_Circulacao",
            "Quantidade_Total_Acoes_Circulacao", "Percentual_Total_Acoes_Circulacao", "Nacionalidade", "Sigla_UF", "Residente_Exterior",
            "Representante_Legal", "Tipo_Pessoa_Representante_Legal", "CPF_CNPJ_Representante_legal", "Data_Composicao_Capital_Social",
            "Data_Ultima_Alteracao", "Acionista_Controlador", "Participante_Acordo_Acionistas"]


def pos(id_, name, parent, on, on_p, pn, pn_p, tot, tot_p, ctrl="N", upd="", foreign="N", versao="12", cnpj=CNPJ, person="PJ"):
    r = dict.fromkeys(POS_COLS, "")
    r.update({"CNPJ_Companhia": cnpj, "Data_Referencia": "2026-12-31", "Versao": versao, "ID_Documento": "161309" if versao == "12" else "1",
              "Nome_Companhia": "PETROLEO BRASILEIRO S.A. PETROBRAS", "ID_Acionista": id_, "Acionista": name,
              "Tipo_Pessoa_Acionista": person if name not in ("Outros", "Ações Tesouraria") else "", "ID_Acionista_Relacionado": parent,
              "Quantidade_Acao_Ordinaria_Circulacao": on, "Percentual_Acao_Ordinaria_Circulacao": on_p,
              "Quantidade_Acao_Preferencial_Circulacao": pn, "Percentual_Acao_Preferencial_Circulacao": pn_p,
              "Quantidade_Total_Acoes_Circulacao": tot, "Percentual_Total_Acoes_Circulacao": tot_p, "Residente_Exterior": foreign,
              "Data_Ultima_Alteracao": upd, "Acionista_Controlador": ctrl, "Participante_Acordo_Acionistas": "N"})
    return r


POS = [
    pos("8224489", "Banco Nacional de Desenvolvimento Econômico e Social - BNDES", "", "0", "0.000000", "135248258", "2.483000",
        "135248258", "1.049000", upd="2026-04-16"),
    pos("8224490", "União Federal", "8224489", "6273711452", "100.000000", "0", "0.000000", "6273711452", "100.000000", ctrl="S"),
    pos("8224492", "Outros", "8224489", "0", "0.000000", "0", "0.000000", "0", "0.000000"),
    pos("8224509", "BlackRock Inc", "", "293401767", "3.942000", "392000000", "7.196000", "685401767", "5.317000",
        upd="2026-03-31", foreign="S"),
    pos("8224517", "União Federal", "", "3740470811", "50.260000", "0", "0.000000", "3740470811", "29.021000", ctrl="S",
        upd="2026-04-16"),
    pos("8224521", "Ações Tesouraria", "", "0", "0.000000", "0", "0.000000", "0", "0.000000"),
    pos("8224522", "Outros", "", "3036619808", "40.803000", "3671483024", "67.410000", "6708102832", "52.046000"),
    pos("1", "Antigo", "", "1", "1.0", "0", "0", "1", "1.0", versao="11"),           # older version: ignored
    pos("2", "Outra Cia", "", "1", "1.0", "0", "0", "1", "1.0", cnpj="00.000.000/0001-00"),
]
INDEX = [{"CNPJ_CIA": CNPJ, "DT_REFER": "2026-12-31", "VERSAO": str(v), "DENOM_CIA": "PETROLEO BRASILEIRO S.A. PETROBRAS",
          "CD_CVM": "009512", "CATEG_DOC": "FRE WEB", "ID_DOC": doc, "DT_RECEB": rec, "LINK_DOC": f"http://www.rad.cvm.gov.br/x?n={doc}"}
         for v, doc, rec in ((1, "157861", "2026-05-22"), (11, "161298", "2026-09-10"), (12, "161309", "2026-09-11"))]
DIST = [{"CNPJ_Companhia": CNPJ, "Data_Referencia": "2026-12-31", "Versao": "12", "ID_Documento": "161309",
         "Nome_Companhia": "PETROLEO BRASILEIRO S.A. PETROBRAS", "Quantidade_Acionistas_PF": "1175160", "Quantidade_Acionistas_PJ": "5987",
         "Quantidade_Acionistas_Investidores_Institucionais": "2628", "Quantidade_Acoes_Ordinarias_Circulacao": "3478479815",
         "Percentual_Acoes_Ordinarias_Circulacao": "46.740000", "Quantidade_Acoes_Preferenciais_Circulacao": "4410957710",
         "Percentual_Acoes_Preferenciais_Circulacao": "80.987000", "Quantidade_Total_Acoes_Circulacao": "7889437525",
         "Percentual_Total_Acoes_Circulacao": "61.212000", "Data_Ultima_Assembleia": "2026-04-16"}]
CAP = [{"CNPJ_Companhia": CNPJ, "Data_Referencia": "2026-12-31", "Versao": "12", "ID_Documento": "161309",
        "Nome_Companhia": "PETROLEO BRASILEIRO S.A. PETROBRAS", "ID_Capital_Social": str(i), "Tipo_Capital": t,
        "Data_Autorizacao_Aprovacao": "2014-04-02", "Valor_Capital": "205431960490.52", "Prazo_Integralizacao": "",
        "Quantidade_Acoes_Ordinarias": "7442231382", "Quantidade_Acoes_Preferenciais": "5446501379", "Quantidade_Total_Acoes": "12888732761"}
       for i, t in enumerate(("Capital Emitido", "Capital Integralizado"))]


def _csv(rows: list[dict]) -> bytes:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=list(rows[0]), delimiter=";", lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    return buf.getvalue().encode("latin-1")


def fre_zip(path: str) -> str:
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(f"fre_cia_aberta_{Y}.csv", _csv(INDEX))
        z.writestr(f"fre_cia_aberta_posicao_acionaria_{Y}.csv", _csv(POS))
        z.writestr(f"fre_cia_aberta_distribuicao_capital_{Y}.csv", _csv(DIST))
        z.writestr(f"fre_cia_aberta_capital_social_{Y}.csv", _csv(CAP))
    return path


G13 = b"""<?xml version="1.0" encoding="UTF-8"?><edgarSubmission xmlns="http://www.sec.gov/edgar/schedule13g" xmlns:com="http://www.sec.gov/edgar/common">
<headerData><submissionType>SCHEDULE 13G</submissionType><filerInfo><filer><filerCredentials><cik>0002100119</cik></filerCredentials></filer></filerInfo></headerData>
<formData><coverPageHeader><securitiesClassTitle>Common Stock</securitiesClassTitle>
<eventDateRequiresFilingThisStatement>03/31/2026</eventDateRequiresFilingThisStatement>
<issuerInfo><issuerCik>0000320193</issuerCik><issuerName>Apple Inc</issuerName></issuerInfo></coverPageHeader>
<coverPageHeaderReportingPersonDetails><reportingPersonName>Vanguard Capital Management</reportingPersonName>
<reportingPersonBeneficiallyOwnedNumberOfShares><soleVotingPower>145321305</soleVotingPower></reportingPersonBeneficiallyOwnedNumberOfShares>
<reportingPersonBeneficiallyOwnedAggregateNumberOfShares>1099168953</reportingPersonBeneficiallyOwnedAggregateNumberOfShares>
<classPercent>7.48</classPercent><typeOfReportingPerson>IA</typeOfReportingPerson></coverPageHeaderReportingPersonDetails>
<items><item4><amountBeneficiallyOwned>1099168953</amountBeneficiallyOwned><classPercent>7.48</classPercent></item4></items>
</formData></edgarSubmission>"""
G13_EXIT = G13.replace(b"SCHEDULE 13G<", b"SCHEDULE 13G/A<").replace(b"Vanguard Capital Management", b"The Vanguard Group, Inc.") \
    .replace(b"1099168953", b"0").replace(b"7.48", b"0").replace(b"03/31/2026", b"03/13/2026")
G13_OLD = G13.replace(b"7.48", b"8.10").replace(b"03/31/2026", b"12/31/2025")
D13 = b"""<?xml version="1.0" encoding="UTF-8"?><edgarSubmission xmlns="http://www.sec.gov/edgar/schedule13D" xmlns:com="http://www.sec.gov/edgar/common">
<headerData><submissionType>SCHEDULE 13D/A</submissionType></headerData>
<formData><coverPageHeader><amendmentNo>21</amendmentNo><securitiesClassTitle>Class A Common Stock</securitiesClassTitle>
<dateOfEvent>10/13/2026</dateOfEvent></coverPageHeader>
<reportingPersons><reportingPersonInfo><reportingPersonCIK>0001767470</reportingPersonCIK><reportingPersonName>Cohen Ryan</reportingPersonName>
<aggregateAmountOwned>46227436.00</aggregateAmountOwned><percentOfClass>9.1</percentOfClass><typeOfReportingPerson>IN</typeOfReportingPerson>
</reportingPersonInfo><reportingPersonInfo><reportingPersonName>RC Ventures LLC</reportingPersonName>
<aggregateAmountOwned>46227436.00</aggregateAmountOwned><percentOfClass>9.1</percentOfClass><typeOfReportingPerson>OO</typeOfReportingPerson>
</reportingPersonInfo></reportingPersons></formData></edgarSubmission>"""


class TreeTest(unittest.TestCase):
    def test_order_depth_and_flags(self):
        rows = [r for r in POS if r["Versao"] == "12" and r["CNPJ_Companhia"] == CNPJ]
        t = holders.holder_tree(rows)
        top = [n["name"] for n in t if n["depth"] == 0]
        self.assertEqual(top, ["União Federal", "BlackRock Inc", "Banco Nacional de Desenvolvimento Econômico e Social - BNDES",
                               "Outros", "Ações Tesouraria"])
        bndes = next(i for i, n in enumerate(t) if n["id"] == "8224489")
        self.assertEqual(t[bndes + 1]["name"], "União Federal")          # its own holder follows it, one level down
        self.assertEqual(t[bndes + 1]["depth"], 1)
        self.assertEqual(t[bndes]["children"], 2)
        uniao = t[0]
        self.assertTrue(uniao["controller"])
        self.assertAlmostEqual(uniao["on_pct"], 0.5026)
        self.assertAlmostEqual(uniao["total_pct"], 0.29021)
        self.assertTrue(next(n for n in t if n["name"] == "BlackRock Inc")["foreign"])
        self.assertEqual(next(n for n in t if n["id"] == "8224521")["kind"], "treasury")

    def test_cycle_does_not_loop(self):
        a = pos("1", "A", "2", "1", "1", "0", "0", "1", "1")
        b = pos("2", "B", "1", "1", "1", "0", "0", "1", "1")
        self.assertEqual(holders.holder_tree([a, b]), [])  # no root: nothing to show, but no hang

    def test_share_class(self):
        self.assertEqual(holders.share_class("PETR4"), "PN")
        self.assertEqual(holders.share_class("VALE3"), "ON")
        self.assertEqual(holders.share_class("TAEE11"), "UNIT")


class FreTest(unittest.TestCase):
    def test_parse_zip(self):
        path = fre_zip(os.path.join(_TMP, "fre_test.zip"))
        with zipfile.ZipFile(path) as z:
            d = holders.parse_fre(z, Y, CNPJ)
            self.assertIsNone(holders.parse_fre(z, Y, "11.111.111/0001-11"))
        self.assertEqual(d["version"], 12)
        self.assertEqual(d["received"], "2026-09-11")
        self.assertEqual(d["doc_id"], "161309")
        self.assertEqual([v["version"] for v in d["versions"]], [1, 11, 12])
        self.assertFalse(any(r["name"] == "Antigo" for r in d["rows"]))
        s = d["summary"]
        self.assertEqual(s["controllers"], 1)
        self.assertAlmostEqual(s["controllers_total_pct"], 0.29021)
        self.assertAlmostEqual(s["free_float"]["pn_pct"], 0.80987)
        self.assertEqual(s["free_float"]["holders_institutional"], 2628)
        self.assertEqual(s["capital"]["type"], "Capital Integralizado")
        self.assertEqual(s["capital"]["total"], 12888732761)

    def test_br_holders_end_to_end_with_year_fallback(self):
        conn = store.db()
        conn.execute("INSERT OR REPLACE INTO security VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                     ("BR:PETR4", "PETR4", "PETROBRAS", CNPJ, "9512", None, "EQ", "BRL", "BVMF", "test", "2026-10-28"))
        conn.commit()
        path = fre_zip(os.path.join(_TMP, "fre_e2e.zip"))
        meta = {"fetched_at": "2026-10-28T00:00:00+00:00", "url": "x"}
        empty = os.path.join(_TMP, "fre_empty.zip")
        with zipfile.ZipFile(empty, "w") as z:
            z.writestr(f"fre_cia_aberta_posicao_acionaria_{Y + 1}.csv", _csv([pos("9", "X", "", "1", "1", "0", "0", "1", "1", cnpj="x")]))

        def fake(url, source, name, ttl, headers=None):
            from pathlib import Path
            return (Path(empty), {**meta, "fetched_at": "e"}) if str(Y + 1) in name else (Path(path), meta)

        with mock.patch.object(holders, "cached_file", side_effect=fake), \
             mock.patch.object(holders, "date", wraps=date) as d:
            d.today.return_value = date(Y + 1, 2, 1)   # no FRE yet for Y+1 -> falls back to Y
            res = holders.holders("PETR4")
        self.assertEqual(res["year"], Y)
        self.assertEqual(res["share_class"], "PN")
        self.assertEqual(res["rows"][0]["name"], "União Federal")
        self.assertIn("Formulário de Referência", res["source"])


class ScheduleTest(unittest.TestCase):
    def test_parse_13g_and_13d(self):
        g = holders.parse_schedule(G13)
        self.assertEqual(g["form"], "SCHEDULE 13G")
        self.assertEqual(g["event_date"], "2026-03-31")
        self.assertEqual(g["persons"], [{"name": "Vanguard Capital Management", "shares": 1099168953.0, "pct": 0.0748, "type": "IA"}])
        d = holders.parse_schedule(D13)
        self.assertEqual(d["form"], "SCHEDULE 13D/A")
        self.assertEqual(d["event_date"], "2026-10-13")
        self.assertEqual([p["name"] for p in d["persons"]], ["Cohen Ryan", "RC Ventures LLC"])
        self.assertAlmostEqual(d["persons"][0]["pct"], 0.091)

    def test_latest_per_person(self):
        fs = [{"filed": "2026-04-29", "accession": "a", "form": "SCHEDULE 13G", "link": "l1", "parsed": holders.parse_schedule(G13)},
              {"filed": "2026-01-20", "accession": "b", "form": "SCHEDULE 13G", "link": "l2", "parsed": holders.parse_schedule(G13_OLD)},
              {"filed": "2026-03-26", "accession": "c", "form": "SCHEDULE 13G/A", "link": "l3", "parsed": holders.parse_schedule(G13_EXIT)}]
        rows = holders.latest_by_person(fs)
        self.assertEqual([r["name"] for r in rows], ["Vanguard Capital Management", "The Vanguard Group, Inc."])
        self.assertAlmostEqual(rows[0]["pct"], 0.0748)        # newest filing wins over the older 8.10%
        self.assertTrue(rows[0]["above_5"])
        self.assertFalse(rows[1]["above_5"])                   # exit filing (0%) kept, flagged

    def test_us_holders(self):
        recent = (date.today() - timedelta(days=30)).isoformat()
        subs = {"name": "Apple Inc.", "filings": {"recent": {
            "form": ["10-Q", "SCHEDULE 13G", "SC 13G/A", "SCHEDULE 13D/A"],
            "filingDate": [recent, recent, (date.today() - timedelta(days=400)).isoformat(), "2019-01-01"],
            "accessionNumber": ["0000320193-26-000001", "0002100119-26-000139", "0001193125-24-036431", "0000000000-19-000001"],
            "primaryDocument": ["aapl.htm", "xslSCHEDULE_13G_X02/primary_doc.xml", "d751537dsc13ga.htm", "x.xml"]}}}
        xml = os.path.join(_TMP, "g13.xml")
        with open(xml, "wb") as fh:
            fh.write(G13)

        def fake(url, source, name, ttl, headers=None):
            from pathlib import Path
            self.assertIn("primary_doc.xml", url)
            return Path(xml), {"fetched_at": "t"}

        with mock.patch.object(edgar, "lookup", return_value={"cik": 320193, "name": "Apple Inc."}), \
             mock.patch.object(edgar, "submissions", return_value=(subs, {"fetched_at": "2026-10-28T00:00:00+00:00"})), \
             mock.patch.object(edgar, "_headers", return_value={}), \
             mock.patch.object(holders, "cached_file", side_effect=fake) as cf:
            d = holders.holders("AAPL.US")
        self.assertEqual(cf.call_count, 1)                     # only the structured filing in the window is fetched
        self.assertEqual(d["market"], "US")
        self.assertEqual(d["rows"][0]["name"], "Vanguard Capital Management")
        self.assertEqual(len(d["legacy"]), 1)                  # old free-text 13G/A listed as a link (2019 one is out of window)
        self.assertEqual(d["as_of"], recent)

    def test_bad_ids(self):
        with self.assertRaises(ValueError):
            holders.holders("BTC-USD.CRYPTO")
        with self.assertRaises(ValueError):
            holders.holders("X")


if __name__ == "__main__":
    unittest.main()
