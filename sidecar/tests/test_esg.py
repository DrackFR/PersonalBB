"""ESG: the CVM diversity tables, index membership, the published scores and the routes (esg.py, sources/esgratings.py)."""
import _isolation  # noqa: F401  (first: pins the state and data dirs to a temp folder)

import io
import socket
import unittest
import zipfile
from unittest import mock

from personalbb_worker import config, esg as S
from personalbb_worker.sources import esgratings as R


class Tables(unittest.TestCase):
    def test_shares_leave_the_unanswered_out(self):
        got = S.shares({"female": 1, "male": 3, "no_answer": 6})
        self.assertEqual((got["n"], got["female_pct"]), (4, 25.0))
        self.assertIsNone(S.shares({"female": 0, "male": 0})["female_pct"])

    def test_newest_version_of_one_company_without_not_applicable_rows(self):
        head = "CNPJ_Companhia;Versao;Orgao_Administracao;Quantidade_Feminino;Quantidade_Masculino;Nao_Aplicavel\n"
        rows = "1;1;Diretoria;9;9;N\n1;2;Diretoria;2;2;N\n1;2;Suplentes;0;0;S\n2;2;Diretoria;5;5;N\n"
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("fre_cia_aberta_administrador_declaracao_genero_2026.csv", (head + rows).encode("latin-1"))
        with zipfile.ZipFile(buf) as z:
            got = S.parse_fre(z, 2026, "1")
            self.assertIsNone(S.parse_fre(z, 2026, "3"))
        self.assertEqual([(r["group"], r["female"], r["female_pct"]) for r in got["board_gender"]], [("Diretoria", 2, 50.0)])

    def test_membership_is_unknown_when_the_index_cannot_be_read(self):
        def fake(idx):
            if idx == "ISEE":
                return {"rows": [{"ticker": "ABCD3", "weight": 0.01}], "date": "2026-12-01"}
            raise S.SourceError("B3", "fora do ar")
        errors: list = []
        with mock.patch.object(S.members, "members", side_effect=fake):
            got = {r["index"]: r for r in S.memberships("ABCD4", errors)}
        self.assertEqual((got["ISEE"]["member"], got["ISEE"]["ticker"]), (True, "ABCD3"))
        self.assertIsNone(got["ICO2"]["member"])
        self.assertTrue(errors)


class Route(unittest.TestCase):
    def setUp(self):
        for p in (mock.patch.object(config, "MODE", "fixtures"),
                  mock.patch.object(socket.socket, "connect", side_effect=AssertionError("network used")),
                  mock.patch.object(S.holders, "_security", return_value={"cnpj": "1", "name": "Exemplo"}),
                  mock.patch.object(S, "memberships", return_value=[]),
                  mock.patch.object(S.co2, "company", return_value={"assets": [], "owners": [], "errors": []})):
            p.start()
            self.addCleanup(p.stop)

    def test_brazil_has_diversity_and_no_score(self):
        got = S.h_esg({}, "PETR4")
        self.assertEqual((got["market"], got["scores"]), ("BR", None))
        self.assertTrue(got["diversity"]["board_gender"])

    def test_us_uses_facilities_under_the_company_name(self):
        with mock.patch.object(S.secmaster, "ids_for", return_value={"name": "Exemplo Energy Corp"}):
            got = S.h_esg({}, "EXM US")
        self.assertEqual((got["market"], got["ghgrp"]["n_facilities"], got["diversity"]), ("US", 1, None))


def workbook(sheets: dict[str, list[list]]) -> bytes:
    """A minimal xlsx with shared strings, one sheet per name."""
    from xml.sax.saxutils import escape
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    rel = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
    strings: list = []

    def cell(ref, value):
        if isinstance(value, str):
            strings.append(value)
            return f'<c r="{ref}" t="s"><v>{len(strings) - 1}</v></c>'
        return f'<c r="{ref}"><v>{value}</v></c>'

    def column(i):
        return (chr(64 + i // 26) if i >= 26 else "") + chr(65 + i % 26)

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        names, links = [], []
        for n, (name, rows) in enumerate(sheets.items(), 1):
            body = "".join(f'<row r="{r}">' + "".join(cell(f"{column(i)}{r}", v) for i, v in enumerate(row) if v != "") + "</row>"
                           for r, row in enumerate(rows, 1))
            z.writestr(f"xl/worksheets/sheet{n}.xml", f"<worksheet {ns}><sheetData>{body}</sheetData></worksheet>")
            names.append(f'<sheet name="{escape(name)}" sheetId="{n}" r:id="rId{n}"/>')
            links.append(f'<Relationship Id="rId{n}" Target="worksheets/sheet{n}.xml"/>')
        z.writestr("xl/workbook.xml", f"<workbook {ns} {rel}><sheets>{''.join(names)}</sheets></workbook>")
        z.writestr("xl/_rels/workbook.xml.rels",
                   f'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">{"".join(links)}</Relationships>')
        z.writestr("xl/sharedStrings.xml", f"<sst {ns}>" + "".join(f"<si><t>{escape(x)}</t></si>" for x in strings) + "</sst>")
    return buf.getvalue()


class Ratings(unittest.TestCase):
    HEAD = ["WBA ID", "COMPANY NAME ", "SECTOR", "HQ COUNTRY", "ISIN", "BENCHMARK", "YEAR ", "CSI Total (out of 20)"] + [
        f"CSI {i}" for i in range(1, 19)]

    def test_wba_sheet_by_name_with_area_totals(self):
        company = ["PT_1", "Petrobras", "Extractives", "Brazil", "BRPETRACNOR9", "Oil and Gas", "2023", 11.5] + [1] * 8 + [0.5] * 6 + [0] * 4
        data = workbook({"1. Intro": [["x"]], "3. Indicator & element scores": [["pillars"], ["elements"], self.HEAD, company, ["", ""]]})
        got = R.parse_wba(R.read_sheet(data, "3."))
        self.assertEqual(len(got), 1)
        self.assertEqual((got[0]["score"], got[0]["year"], got[0]["human_rights"], got[0]["decent_work"], got[0]["ethics"]),
                         (11.5, 2023, 8, 3, 0))
        with self.assertRaises(R.SourceError):
            R.parse_wba([{"A": "something else"}])

    def test_sbti_columns_and_dates(self):
        head = [h for _, h in R.SBTI_COLUMNS]
        row = {"company_name": "WEG S.A.", "isin": "BRWEGEACNOR0", "near_term_status": "Validated Targets",
               "near_term_target_year": "FY2030", "date_updated": 45918.04}
        data = workbook({"Data": [head, [row.get(h, "") for h in head]]})
        got = R.parse_sbti(R.read_sheet(data))[0]
        self.assertEqual((got["near_year"], got["updated"], got["long_year"]), (2030, "2025-09-18", None))

    def test_match_by_isin_issuer_then_name(self):
        rows = [{"name": "Petrobras", "isin": "BRPETRACNOR9"}, {"name": "Exxon Mobil Corp", "isin": ""},
                {"name": "Microsoft", "isin": "US5949181045"}]
        self.assertEqual(R.match(rows, isins=["BRPETR"])["name"], "Petrobras")
        self.assertEqual(R.match(rows, names=["ExxonMobil Holdings Corporation"])["name"], "Exxon Mobil Corp")
        self.assertEqual(R.match(rows, isins=["US5949180000"])["name"], "Microsoft")
        self.assertIsNone(R.match(rows, names=["Exxon Chemical"], isins=["BRVALE"]))

    def test_rank_and_percentile_inside_the_sector(self):
        rows = [{"name": n, "sector": sec, "country": "X", "score": s, "year": 2023}
                for n, sec, s in (("a", "S", 10.0), ("b", "S", 8.0), ("c", "S", 8.0), ("d", "S", 2.0), ("e", "T", 20.0))]
        got = S.peer_view(rows, rows[1])
        self.assertEqual((got["n"], got["rank"], got["median"], got["average"]), (4, 2, 8.0, 7.0))
        self.assertAlmostEqual(got["percentile"], 2 / 3 * 100)
        self.assertEqual([r["self"] for r in got["rows"]], [False, True, False, False])


class Scores(unittest.TestCase):
    def setUp(self):
        for p in (mock.patch.object(config, "MODE", "fixtures"),
                  mock.patch.object(socket.socket, "connect", side_effect=AssertionError("network used")),
                  mock.patch.object(S.holders, "_security", return_value={"cnpj": "1", "name": "Exemplo Energia"}),
                  mock.patch.object(S.secmaster, "ids_for", return_value={})):
            p.start()
            self.addCleanup(p.stop)

    def test_b3_company_has_wba_and_sbti_but_no_iss(self):
        got = S.h_scores({}, "EXEM3")
        self.assertEqual((got["wba"]["covered"], got["wba"]["score"], got["sbti"]["near_status"], got["iss"]["covered"]),
                         (True, 12.0, "Validated Targets", False))
        self.assertIsNone(got["iss"]["overall"])

    def test_us_company_has_iss_and_is_not_in_sbti(self):
        got = S.h_scores({}, "EXM US")
        self.assertEqual((got["wba"]["score"], got["sbti"]["covered"], got["iss"]["overall"], got["iss"]["date"]),
                         (9.5, False, 4, "2026-01-01"))

    def test_a_source_that_fails_is_reported_and_left_empty(self):
        with mock.patch.object(S.esgratings, "wba", side_effect=S.SourceError("WBA", "fora do ar")):
            got = S.h_scores({}, "EXEM3")
        self.assertIsNone(got["wba"])
        self.assertTrue(any("fora do ar" in e for e in got["errors"]))


if __name__ == "__main__":
    unittest.main()
