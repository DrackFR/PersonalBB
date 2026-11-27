"""DG-4 GOVC: PNCP search rows filtered by supplier root, the Portal da Transparência half without / with a test key,
summary and revenue exposure."""

import _isolation  # noqa: F401  (must precede personalbb_worker imports)

import os
import unittest
from datetime import date
from unittest import mock

from personalbb_worker import govcontracts, net, store
from personalbb_worker.sources import pncp, transparencia

PNCP_ITEMS = [
    {"numero_controle_pncp": "1-2-000745/2026", "title": "Contrato nº 49/2026", "description": "Fornecimento de óleo diesel",
     "orgao_nome": "COMANDO DA AERONAUTICA", "orgao_cnpj": "00394429000100", "esfera_nome": "Federal", "uf": "SP",
     "data_assinatura": "2026-07-10", "data_inicio_vigencia": "2026-08-01", "data_fim_vigencia": "2031-08-01",
     "valor_global": 1_000_000.0, "cancelado": False, "fornecedor_ni": "33000167000101", "fornecedor_nome": "PETROBRAS",
     "item_url": "/contratos/00394429000100/2026/745"},
    {"numero_controle_pncp": "9-9", "title": "Contrato nº 1/2024", "description": "Combustível", "orgao_nome": "PREFEITURA X",
     "esfera_nome": "Municipal", "data_assinatura": "2024-01-10", "data_fim_vigencia": "2024-12-31", "valor_global": 50_000.0,
     "cancelado": False, "fornecedor_ni": "33000167004433", "item_url": "/contratos/1/2024/1"},
    {"numero_controle_pncp": "8-8", "title": "outro fornecedor", "valor_global": 9.0e9, "fornecedor_ni": "11111111000100"},
]
CGU = [{"id": 123, "numero": "1/2025", "objeto": "Querosene de aviação", "dataAssinatura": "05/03/2026",
        "dataFimVigencia": "05/03/2028", "valorFinalCompra": 2_000_000.0,
        "unidadeGestora": {"nome": "BASE AEREA", "orgaoMaximo": {"nome": "Ministério da Defesa", "sigla": "MD"}},
        "fornecedor": {"cnpjFormatado": "33.000.167/0001-01", "nome": "PETROBRAS"}}]


def fake_get_json(url, source, timeout=30, headers=None):
    if source == "PNCP":
        return {"items": PNCP_ITEMS if "pagina=1" in url else [], "total": 3}
    if source == "Portal da Transparência":
        assert headers and headers.get("chave-api-dados") == "test-key"
        if "contratos/cpf-cnpj" in url:
            return CGU if "pagina=1" in url else []
        return [{"data": "10/02/2026", "documento": "2026OB000001", "valor": "1.234,56", "orgaoSuperior": "MD"}] if "pagina=1" in url else []
    raise AssertionError(url)


class Govc(unittest.TestCase):
    def setUp(self):
        store.db().execute("DELETE FROM kv WHERE k LIKE 'govc:%'")
        store.db().commit()

    def test_pncp_only_without_key(self):
        with mock.patch.object(net, "get_json", fake_get_json):
            d = govcontracts.fetch("33000167000101", today=date(2026, 11, 26))
        self.assertEqual(len(d["rows"]), 2)  # the other supplier is dropped, the branch is kept
        self.assertTrue(d["sources"]["CGU"]["no_key"])
        self.assertIn("sem chave", d["sources"]["CGU"]["error"])
        s = d["summary"]
        self.assertEqual((s["in_force"], s["in_force_value"]), (1, 1_000_000.0))
        self.assertEqual(s["signed_12m_value"], 1_000_000.0)
        self.assertEqual(s["by_sphere"], {"Federal": 1_000_000.0, "Municipal": 50_000.0})
        self.assertTrue(d["rows"][0]["url"].startswith("https://pncp.gov.br/app/contratos/"))

    def test_with_a_test_key(self):
        with mock.patch.dict(os.environ, {"PERSONALBB_TEST_PORTAL_TRANSPARENCIA_KEY": "test-key"}), \
                mock.patch.object(net, "get_json", fake_get_json):
            self.assertTrue(transparencia.has_key())
            d = govcontracts.fetch("33000167000101", today=date(2026, 11, 26))
        self.assertEqual(len(d["rows"]), 3)
        cgu = next(r for r in d["rows"] if r["source"] == "CGU")
        self.assertEqual((cgu["agency"], cgu["signed"], cgu["value"]), ("Ministério da Defesa", "2026-03-05", 2_000_000.0))
        self.assertAlmostEqual(d["payments_by_year"]["2026"], 2 * 1234.56)  # the same fake page for both years

    def test_all_sources_down_raises(self):
        def down(*a, **k):
            raise net.SourceError("PNCP", "HTTP 503", 503)
        with mock.patch.object(net, "get_json", down):
            with self.assertRaises(net.SourceError):
                govcontracts.fetch("33000167000101")

    def test_exposure_uses_local_revenue(self):
        conn = store.db()
        conn.execute("INSERT OR REPLACE INTO company VALUES ('9512','33.000.167/0001-01','PETROBRAS','PETROBRAS','x','ATIVO',"
                     "'x','A','RJ','RJ','x','CVM cadastro','x')")
        conn.execute("INSERT INTO fundamental_fact VALUES ('9512','DFP','DRE','2025-12-31',1,'1','2025-01-01','2025-12-31',"
                     "'3.01','Receita',100000,'MIL','REAL','2026-03-01','CVM','x')")
        conn.commit()
        with mock.patch.object(net, "get_json", fake_get_json):
            d = govcontracts.govc("33000167000101")
        self.assertEqual(d["revenue"]["value"], 100_000_000)
        self.assertAlmostEqual(d["exposure"]["in_force_pct_revenue"], 1.0)

    def test_pncp_row_shape(self):
        r = pncp.row(PNCP_ITEMS[0])
        self.assertEqual((r["sphere"], r["end"], r["supplier_doc"]), ("Federal", "2031-08-01", "33000167000101"))
        self.assertEqual(transparencia._num("1.234,56"), 1234.56)


if __name__ == "__main__":
    unittest.main()
