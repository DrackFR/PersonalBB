"""ESG: the CVM diversity tables, index membership and the route (esg.py)."""
import _isolation  # noqa: F401  (first: pins the state and data dirs to a temp folder)

import io
import socket
import unittest
import zipfile
from unittest import mock

from personalbb_worker import config, esg as S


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


if __name__ == "__main__":
    unittest.main()
