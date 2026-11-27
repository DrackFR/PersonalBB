"""DG-4 IDS: identifier syntax, the security-master map (CVM tables + OpenFIGI + GLEIF answers faked at the HTTP
layer), the LEI tree and the routes' ASK classes."""

import _isolation  # noqa: F401  (must precede personalbb_worker imports)

import unittest
from unittest import mock

from personalbb_worker import ai_exposure, config, net, secmaster, store
from personalbb_worker.sources import gleif, openfigi

PETRO_LEI = "5493000J801JZRCMFE49"


def _lei_item(lei, name, reg, jur="BR", gem=None):
    return {"type": "lei-records", "id": lei, "attributes": {
        "lei": lei, "gem": gem,
        "entity": {"legalName": {"name": name}, "registeredAs": reg, "jurisdiction": jur, "status": "ACTIVE",
                   "legalAddress": {"city": "RIO DE JANEIRO", "country": jur}},
        "registration": {"status": "ISSUED", "corroborationLevel": "FULLY_CORROBORATED", "lastUpdateDate": "2026-03-12T07:16:41Z"}}}


PETRO = _lei_item(PETRO_LEI, "PETROLEO BRASILEIRO S A PETROBRAS", "33.000.167/0001-01", gem="E100000000084")
TRANSPETRO = _lei_item("254900RXJOIBRNVQKF90", "PETROBRAS TRANSPORTE S.A - TRANSPETRO", "02.709.449/0001-59")


def fake_get_json(url, source, timeout=30, headers=None):
    if "filter%5Bentity.registeredAs%5D=33.000.167%2F0001-01" in url:
        return {"data": [PETRO]}
    if "filter%5Bisin%5D" in url or "filter%5Bentity" in url:
        return {"data": []}
    if url.endswith(f"/lei-records/{PETRO_LEI}"):
        return {"data": PETRO}
    if "/isins" in url:
        return {"data": [{"attributes": {"isin": "BRPETRACNPR6"}}, {"attributes": {"isin": "US71654V4086"}}]}
    if "/direct-parent-reporting-exception" in url or "/ultimate-parent-reporting-exception" in url:
        return {"data": {"attributes": {"reason": "NON_CONSOLIDATING"}}}
    if url.endswith("-parent"):
        raise net.SourceError("GLEIF", "HTTP 404", 404)
    if "/direct-children" in url or "/ultimate-children" in url:
        return {"data": [TRANSPETRO], "meta": {"pagination": {"total": 1}}}
    raise AssertionError(url)


def fake_request_json(url, source, headers=None, data=None, timeout=30, json_body=None, idempotent=None):
    assert source == "OpenFIGI"
    out = []
    for j in json_body:
        if j["idValue"] == "BRPETRACNPR6":
            out.append({"data": [
                {"figi": "BBG000BF4RP2", "compositeFIGI": "BBG000BF4R45", "shareClassFIGI": "BBG001S7GRB2", "ticker": "PETR4",
                 "exchCode": "BS", "name": "PETROBRAS - PETROLEO BRAS-PR", "securityType": "Preference"},
                {"figi": "BBG000BF4R45", "compositeFIGI": "BBG000BF4R45", "shareClassFIGI": "BBG001S7GRB2", "ticker": "PETR4",
                 "exchCode": "BZ", "name": "PETROBRAS - PETROLEO BRAS-PR", "securityType": "Preference"}]})
        else:
            out.append({"warning": "No identifier found."})
    return out, {}


class Syntax(unittest.TestCase):
    def test_check_digits(self):
        self.assertTrue(secmaster.valid_isin("BRPETRACNPR6"))
        self.assertTrue(secmaster.valid_isin("US0378331005"))
        self.assertFalse(secmaster.valid_isin("US0378331006"))
        self.assertTrue(secmaster.valid_cnpj("33.000.167/0001-01"))
        self.assertFalse(secmaster.valid_cnpj("33000167000102"))
        self.assertTrue(gleif.valid_lei(PETRO_LEI))
        self.assertFalse(gleif.valid_lei("5493000J801JZRCMFE48"))

    def test_classify(self):
        self.assertEqual(secmaster.classify("petr4"), ("b3", "PETR4"))
        self.assertEqual(secmaster.classify("AAPL US"), ("us", "AAPL"))
        self.assertEqual(secmaster.classify("33.000.167/0001-01"), ("cnpj", "33000167000101"))
        self.assertEqual(secmaster.classify(PETRO_LEI), ("lei", PETRO_LEI))
        self.assertEqual(secmaster.classify("BBG000BF4R45"), ("figi", "BBG000BF4R45"))
        self.assertEqual(secmaster.classify("CIK320193"), ("cik", "320193"))
        self.assertEqual(secmaster.classify("BRPETRACNPR6"), ("isin", "BRPETRACNPR6"))
        with self.assertRaises(ValueError):
            secmaster.classify("not an id!")

    def test_openfigi_pick_prefers_the_composite_on_the_exchange(self):
        rows = fake_request_json("", "OpenFIGI", json_body=[{"idValue": "BRPETRACNPR6"}])[0][0]["data"]
        self.assertEqual(openfigi.pick(rows, "BZ")["figi"], "BBG000BF4R45")
        with self.assertRaises(ValueError):
            openfigi.job("BAD", "x")


class Resolve(unittest.TestCase):
    def setUp(self):
        conn = store.db()
        conn.execute("DELETE FROM kv WHERE k LIKE 'secm:%'")
        conn.execute("INSERT OR REPLACE INTO security VALUES ('BR:PETR4','PETR4','PETROBRAS','33.000.167/0001-01','9512',"
                     "'BRPETRACNPR6','EQ','BRL','BVMF','CVM FCA','2026-11-26')")
        conn.execute("INSERT OR REPLACE INTO company VALUES ('9512','33.000.167/0001-01','PETROLEO BRASILEIRO S.A. PETROBRAS',"
                     "'PETROBRAS','Petróleo e Gás','ATIVO','1977-07-20','Categoria A','RIO DE JANEIRO','RJ','ESTATAL','CVM cadastro','x')")
        conn.commit()
        self.p = [mock.patch.object(net, "get_json", fake_get_json), mock.patch.object(net, "request_json", fake_request_json),
                  mock.patch.object(config, "MODE", "fixtures")]
        for p in self.p:
            p.start()

    def tearDown(self):
        for p in self.p:
            p.stop()

    def test_b3_ticker_links_every_identifier_with_source_and_confidence(self):
        m = secmaster.resolve("PETR4")
        got = {(i["type"], i["value"]): i for i in m["ids"]}
        self.assertEqual(got[("ISIN", "BRPETRACNPR6")]["confidence"], "exact")
        self.assertEqual(got[("CNPJ", "33000167000101")]["source"], "CVM FCA")
        self.assertEqual(got[("CVM", "9512")]["confidence"], "exact")
        self.assertEqual(got[("FIGI", "BBG000BF4R45")]["source"], "OpenFIGI")
        self.assertEqual(got[("FIGI_SHARE_CLASS", "BBG001S7GRB2")]["confidence"], "high")
        self.assertEqual(got[("LEI", PETRO_LEI)]["confidence"], "high")
        self.assertIn(("GEM", "E100000000084"), got)
        self.assertIn(("CNPJ_ROOT", "33000167"), got)
        self.assertEqual(m["errors"], [])
        h = secmaster.ids_for("PETR4")
        self.assertEqual((h["lei"], h["cnpj_root"], h["figi"]), (PETRO_LEI, "33000167", "BBG000BF4R45"))

    def test_cnpj_and_lei_inputs_reach_the_ticker(self):
        m = secmaster.resolve("33000167000101")
        self.assertEqual(m["security"], "PETR4")
        m = secmaster.resolve(PETRO_LEI)
        self.assertIn("PETR4", [i["value"] for i in m["ids"] if i["type"] == "TICKER"])
        self.assertEqual(secmaster.cnpj_of("PETR4"), ("33000167000101", "PETROBRAS"))

    def test_tree_has_exception_and_children_with_cnpj(self):
        t = secmaster.tree("PETR4")
        self.assertIsNone(t["direct_parent"])
        self.assertEqual(t["direct_exception"], "NON_CONSOLIDATING")
        self.assertEqual(t["children_total"], 1)
        self.assertEqual(t["children"][0]["cnpj"], "02709449000159")

    def test_provider_failure_is_reported_not_raised(self):
        def down(*a, **k):
            raise net.SourceError("OpenFIGI", "HTTP 503", 503)
        with mock.patch.object(net, "request_json", down):
            store.db().execute("DELETE FROM kv WHERE k LIKE 'secm:figi%'")
            m = secmaster.resolve("PETR4")
        self.assertTrue(any("OpenFIGI" in e for e in m["errors"]))
        self.assertIn("ISIN", [i["type"] for i in m["ids"]])

    def test_unknown_input_is_a_lookup_error(self):
        with self.assertRaises(LookupError):
            secmaster.resolve("ZZZZ3")


class Exposure(unittest.TestCase):
    def test_route_classes(self):
        self.assertEqual(ai_exposure.ROUTES["secmaster"][r"^/api/ids/([A-Za-z0-9.\-:]+)$"], ai_exposure.PUBLIC)
        self.assertEqual(ai_exposure.ROUTES["cnpjdb"][r"^/api/cnpj/([A-Za-z0-9.\-]+)/qsa$"], ai_exposure.NEVER)
        self.assertEqual(ai_exposure.kv_class("secm:figi:ID_ISIN:X:"), ai_exposure.PERSONAL)
        self.assertEqual(ai_exposure.kv_class("govc:33000167"), ai_exposure.PERSONAL)


if __name__ == "__main__":
    unittest.main()
