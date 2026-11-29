"""SPLC (splc.py): name normalisation and matching, unnamed and aggregate counterparties, the XBRL concentration reader
(labels, segments, receivables, supplier concentration, the base revenue of a segment), the reverse scan, the FRE
tables, merging links, the AI layer with ai.call stubbed (quotes checked word for word, numbers only when quoted, the
filer forced as counterparty of a mention), the payload states and the routes."""

import _isolation  # noqa: F401  (throwaway state dir before importing the worker)

import io
import json
import unittest
import zipfile
from unittest import mock

from personalbb_worker import ai, ai_exposure, app, config, splc as S, store

LAB = b"""<?xml version="1.0" encoding="utf-8"?>
<link:linkbase xmlns:link="http://www.xbrl.org/2003/linkbase" xmlns:xlink="http://www.w3.org/1999/xlink">
 <link:labelLink xlink:type="extended" xlink:role="http://www.xbrl.org/2003/role/link">
  <link:loc xlink:type="locator" xlink:href="abc-20260131.xsd#abc_AppleIncMember" xlink:label="loc_apple"/>
  <link:label xlink:type="resource" xlink:label="lab_apple" xlink:role="http://www.xbrl.org/2003/role/label">Apple Inc. [Member]</link:label>
  <link:label xlink:type="resource" xlink:label="lab_apple" xlink:role="http://www.xbrl.org/2003/role/terseLabel">Apple, Inc.</link:label>
  <link:labelArc xlink:type="arc" xlink:from="loc_apple" xlink:to="lab_apple"/>
  <link:loc xlink:type="locator" xlink:href="abc-20260131.xsd#abc_CustomerOneMember" xlink:label="loc_one"/>
  <link:label xlink:type="resource" xlink:label="lab_one" xlink:role="http://www.xbrl.org/2003/role/terseLabel">Customer one</link:label>
  <link:labelArc xlink:type="arc" xlink:from="loc_one" xlink:to="lab_one"/>
  <link:loc xlink:type="locator" xlink:href="abc-20260131.xsd#abc_DataCenterMember" xlink:label="loc_dc"/>
  <link:label xlink:type="resource" xlink:label="lab_dc" xlink:role="http://www.xbrl.org/2003/role/terseLabel">Data Center</link:label>
  <link:labelArc xlink:type="arc" xlink:from="loc_dc" xlink:to="lab_dc"/>
 </link:labelLink>
</link:linkbase>"""


def ctx(cid, start, end, **dims):
    seg = "".join(f'<xbrldi:explicitMember dimension="{a.replace("__", ":")}">{m}</xbrldi:explicitMember>' for a, m in dims.items())
    per = f"<startDate>{start}</startDate><endDate>{end}</endDate>" if start else f"<instant>{end}</instant>"
    return (f'<context id="{cid}"><entity><identifier scheme="http://www.sec.gov/CIK">1</identifier>'
            f'{"<segment>" + seg + "</segment>" if seg else ""}</entity><period>{per}</period></context>')


A = {"srt__MajorCustomersAxis": None}
REV = "us-gaap:SalesRevenueNetMember"
CONC = "us-gaap:CustomerConcentrationRiskMember"
INST = f"""<?xml version="1.0" encoding="utf-8"?>
<xbrl xmlns="http://www.xbrl.org/2003/instance" xmlns:us-gaap="http://fasb.org/us-gaap/2025"
      xmlns:xbrldi="http://xbrl.org/2006/xbrldi" xmlns:abc="http://abc.com/20260131">
 <unit id="usd"><measure>iso4217:USD</measure></unit>
 <unit id="pure"><measure>xbrli:pure</measure></unit>
 {ctx("fy", "2025-02-01", "2026-01-31")}
 {ctx("fy0", "2024-02-01", "2025-01-31")}
 {ctx("dc", "2025-02-01", "2026-01-31", us_gaap__StatementBusinessSegmentsAxis="abc:DataCenterMember",
      srt__ConsolidationItemsAxis="us-gaap:OperatingSegmentsMember")}
 {ctx("apple", "2025-02-01", "2026-01-31", srt__MajorCustomersAxis="abc:AppleIncMember",
      us_gaap__ConcentrationRiskByBenchmarkAxis=REV, us_gaap__ConcentrationRiskByTypeAxis=CONC)}
 {ctx("apple0", "2024-02-01", "2025-01-31", srt__MajorCustomersAxis="abc:AppleIncMember",
      us_gaap__ConcentrationRiskByBenchmarkAxis=REV, us_gaap__ConcentrationRiskByTypeAxis=CONC)}
 {ctx("one", "2025-02-01", "2026-01-31", srt__MajorCustomersAxis="abc:CustomerOneMember",
      us_gaap__ConcentrationRiskByBenchmarkAxis=REV, us_gaap__ConcentrationRiskByTypeAxis=CONC,
      us_gaap__StatementBusinessSegmentsAxis="abc:DataCenterMember")}
 {ctx("foxar", None, "2026-01-31", srt__MajorCustomersAxis="abc:FoxconnMember",
      us_gaap__ConcentrationRiskByBenchmarkAxis="us-gaap:AccountsReceivableMember", us_gaap__ConcentrationRiskByTypeAxis=CONC)}
 {ctx("ten", "2025-02-01", "2026-01-31", srt__MajorCustomersAxis="abc:TenLargestCustomersMember",
      us_gaap__ConcentrationRiskByBenchmarkAxis=REV, us_gaap__ConcentrationRiskByTypeAxis=CONC)}
 {ctx("tsmc", "2025-02-01", "2026-01-31", srt__MajorCustomersAxis="abc:TaiwanSemiconductorManufacturingMember",
      us_gaap__ConcentrationRiskByBenchmarkAxis="us-gaap:CostOfGoodsAndServicesSoldMember",
      us_gaap__ConcentrationRiskByTypeAxis="us-gaap:SupplierConcentrationRiskMember")}
 <us-gaap:Revenues contextRef="fy" unitRef="usd" decimals="-6">1000000000</us-gaap:Revenues>
 <us-gaap:Revenues contextRef="fy0" unitRef="usd" decimals="-6">800000000</us-gaap:Revenues>
 <us-gaap:Revenues contextRef="dc" unitRef="usd" decimals="-6">600000000</us-gaap:Revenues>
 <us-gaap:ConcentrationRiskPercentage1 contextRef="apple" unitRef="pure" decimals="2">0.40</us-gaap:ConcentrationRiskPercentage1>
 <us-gaap:ConcentrationRiskPercentage1 contextRef="apple0" unitRef="pure" decimals="2">0.30</us-gaap:ConcentrationRiskPercentage1>
 <us-gaap:ConcentrationRiskPercentage1 contextRef="one" unitRef="pure" decimals="2">0.25</us-gaap:ConcentrationRiskPercentage1>
 <us-gaap:ConcentrationRiskPercentage1 contextRef="foxar" unitRef="pure" decimals="2">0.39</us-gaap:ConcentrationRiskPercentage1>
 <us-gaap:ConcentrationRiskPercentage1 contextRef="ten" unitRef="pure" decimals="2">0.96</us-gaap:ConcentrationRiskPercentage1>
 <us-gaap:ConcentrationRiskPercentage1 contextRef="tsmc" unitRef="pure" decimals="2">0.55</us-gaap:ConcentrationRiskPercentage1>
</xbrl>""".encode()


class Names(unittest.TestCase):
    def test_normalised_names_and_matching(self):
        self.assertEqual(S.norm_name("NVIDIA CORP"), "nvidia")
        self.assertEqual(S.norm_name("Amazon.com, Inc."), "amazon")
        self.assertEqual(S.norm_name("Micron Technology, Inc."), "micron")
        self.assertEqual(S.norm_name("Apple Inc. [Member]"), "apple")
        self.assertEqual(S.norm_name("Foxconn"), "hon hai precision industry")      # trade name as written
        self.assertEqual(S.norm_name("Foxconn Technology Co., Ltd."), "foxconn")      # another company
        self.assertTrue(S.same_company("Hon Hai Precision Industry Co., Ltd.", "Foxconn"))
        self.assertFalse(S.same_company("Foxconn Technology Co., Ltd.", "Foxconn"))
        self.assertTrue(S.same_company("NVIDIA Corporation", "Nvidia Corp"))
        self.assertTrue(S.same_company("Meta", "Meta Platforms, Inc."))
        self.assertFalse(S.same_company("Apple", "Applied Materials"))
        self.assertFalse(S.same_company("Meta Financial Group", "Meta Platforms"))
        self.assertFalse(S.same_company("", "Apple"))
        self.assertEqual(S.alias_of("TSMC"), "Taiwan Semiconductor Manufacturing")
        self.assertIsNone(S.alias_of("Apple"))

    def test_unnamed_and_aggregate_counterparties(self):
        for x in ("Customer A", "Customer one", "One Customer [Member]", "Company A", "Undisclosed Customer", "Customer 3",
                  "Major Customer", "Distributor B"):
            self.assertTrue(S.is_anonymous(x), x)
        for x in ("Apple, Inc.", "Foxconn", "Nvidia Corporation", "Amazon.com Inc."):
            self.assertFalse(S.is_anonymous(x), x)
        for x in ("Ten Largest Customers", "United States And Europe Based End Customers", "All Other Customers", "Distributors"):
            self.assertTrue(S.is_aggregate(x), x)
        for x in ("Apple, Inc.", "Customer one", "U.S. Government"):
            self.assertFalse(S.is_aggregate(x), x)

    def test_short_names_terms_and_tickers(self):
        self.assertEqual(S.short_name("NVIDIA CORP"), "NVIDIA")
        self.assertEqual(S.short_name("Taiwan Semiconductor Manufacturing Co Ltd"), "Taiwan Semiconductor Manufacturing")
        self.assertEqual(S.short_name("Petroleo Brasileiro SA Pfd"), "Petroleo Brasileiro")
        self.assertIn("PETROBRAS", S.mention_terms("PETROLEO BRASILEIRO S.A. PETROBRAS"))
        self.assertNotIn("PETROLEO", S.mention_terms("PETROLEO BRASILEIRO S.A. PETROBRAS"))
        self.assertIn("TSMC", S.mention_terms("Taiwan Semiconductor Manufacturing Co., Ltd."))
        self.assertEqual(S.display_name("Petroleo Brasileiro SA Pfd"), "Petroleo Brasileiro SA")
        self.assertEqual(S.display_name("Dell Technologies, Inc. Class C"), "Dell Technologies, Inc.")
        self.assertEqual(S.canonical("nvda"), "NVDA.US")
        self.assertEqual(S.canonical("NVDA US"), "NVDA.US")
        self.assertEqual(S.canonical("petr4"), "PETR4")
        self.assertEqual(S.canonical("2330.tw"), "2330.TW")
        self.assertEqual(S.market("PETR4"), "BR")
        self.assertEqual(S.market("NVDA.US"), "US")
        self.assertEqual(S.market("2330.TW"), "OTHER")
        with self.assertRaises(ValueError):
            S.canonical("../x")


class Xbrl(unittest.TestCase):
    def test_labels(self):
        lab = S.parse_labels(LAB)
        self.assertEqual(lab["abc_AppleIncMember"], "Apple, Inc.")          # terse label first, [Member] dropped
        self.assertEqual(lab["abc_CustomerOneMember"], "Customer one")
        self.assertEqual(S.camel_words("fn:Amazon.comInc.Member"), "Amazon.com Inc.")
        self.assertEqual(S.camel_words("abc:FoxconnMember"), "Foxconn")

    def test_concentration(self):
        x = S.parse_instance(INST, S.parse_labels(LAB))
        self.assertEqual(x["revenue"], {"amount": 1e9, "ccy": "USD", "start": "2025-02-01", "end": "2026-01-31"})
        by = {it["name"]: it for it in x["items"]}
        self.assertNotIn("Ten Largest Customers", by)                       # an aggregate, not a company
        apple = by["Apple, Inc."]
        self.assertEqual((apple["kind"], apple["basis"], apple["pct"], apple["end"]), ("customer", "revenue", 0.40, "2026-01-31"))
        self.assertAlmostEqual(apple["amount"], 4e8)                         # latest year × that year's revenue
        self.assertFalse(apple["anonymous"])
        one = by["Customer one"]
        self.assertTrue(one["anonymous"])
        self.assertEqual(one["scope"], "Data Center")
        self.assertAlmostEqual(one["amount"], 0.25 * 6e8)                    # segment revenue (with ConsolidationItems)
        fox = by["Foxconn"]
        self.assertEqual((fox["basis"], fox["pct"]), ("receivables", 0.39))
        self.assertIsNone(fox["amount"])                                     # % of receivables is not a sales value
        tsmc = by["Taiwan Semiconductor Manufacturing"]
        self.assertEqual((tsmc["kind"], tsmc["basis"]), ("supplier", "purchases"))

    def test_own_filing_links(self):
        nodes, links, notes = {}, [], []
        target = {"ticker": "ABC.US", "name": "Abc Corp", "short": "Abc", "display": "Abc Corp"}
        filing = {"cik": 1, "adsh": "0000000001-26-000001", "form": "10-K", "filed": "2026-03-01", "report": "2026-01-31",
                  "url": "https://www.sec.gov/x.htm", "name": "Abc Corp"}
        x = {**S.parse_instance(INST, S.parse_labels(LAB)), "xbrl": True}
        names = {"Apple, Inc.": {"ticker": "AAPL.US", "name": "Apple Inc.", "country": "United States", "iso2": "US"},
                 "Foxconn": {"ticker": "2317.TW", "name": "Hon Hai Precision Industry Co., Ltd."},
                 "Taiwan Semiconductor Manufacturing": {"ticker": "2330.TW", "name": "Taiwan Semiconductor Manufacturing Co., Ltd."}}
        with mock.patch.object(S, "xbrl_concentration", return_value=x), \
                mock.patch.object(S, "resolve", side_effect=lambda n, h=None: names.get(n, {"ticker": None})):
            rev = S.own_xbrl(target, filing, nodes, links, notes)
        self.assertEqual(rev["amount"], 1e9)
        by = {(ln["node"], ln["role"]): ln for ln in links}
        self.assertEqual(by[("AAPL.US", "customer")]["value_usd"], 4e8)
        self.assertEqual(by[("AAPL.US", "customer")]["pct_of"], "target_revenue")
        self.assertIsNone(by[("2317.TW", "customer")]["value_usd"])
        self.assertEqual(by[("2330.TW", "supplier")]["pct_of"], "target_purchases")
        anon = by[("anon:customer-one", "customer")]
        self.assertTrue(anon["anonymous"])
        self.assertEqual(anon["pct_of"], "target_segment")
        self.assertTrue(nodes["anon:customer-one"]["anonymous"])
        self.assertEqual(nodes["AAPL.US"]["iso2"], "US")


class Reverse(unittest.TestCase):
    def test_a_filer_naming_the_company_becomes_its_supplier(self):
        nodes, links = {}, []
        target = {"ticker": "NVDA.US", "name": "NVIDIA CORP", "short": "NVIDIA"}
        cands = [{"cik": 10, "company": "Fabrinet", "tickers": ["FN"], "adsh": "a1", "form": "10-K", "date": "2026-08-20", "url": "u1"},
                 {"cik": 11, "company": "CoreWeave, Inc.", "tickers": ["CRWV"], "adsh": "a2", "form": "10-K", "date": "2026-02-20", "url": "u2"}]
        xs = {"a1": {"xbrl": True, "items": [
                  {"name": "NVIDIA Corporation", "anonymous": False, "kind": "customer", "basis": "revenue", "pct": 0.163,
                   "amount": 7.6e8, "ccy": "USD", "end": "2026-06-26", "scope": None},
                  {"name": "Customer A", "anonymous": True, "kind": "customer", "basis": "revenue", "pct": 0.2, "amount": 1e8,
                   "ccy": "USD", "end": "2026-06-26", "scope": None}]},
              "a2": {"xbrl": True, "items": []}}
        with mock.patch.object(S, "xbrl_concentration", side_effect=lambda cik, adsh: xs[adsh]), \
                mock.patch.object(S, "resolve", return_value={"ticker": None}):
            rest = S.reverse_xbrl(target, cands, nodes, links, lambda *a: None)
        self.assertEqual([c["company"] for c in rest], ["CoreWeave, Inc."])     # left for the AI layer
        self.assertEqual(len(links), 1)
        ln = links[0]
        self.assertEqual((ln["node"], ln["role"], ln["basis"], ln["value_usd"], ln["pct_of"]),
                         ("FN.US", "supplier", "reverse", 7.6e8, "counterparty_revenue"))
        self.assertEqual(nodes["FN.US"]["cik"], 10)


def fre_zip(year=2026, cnpj="00.000.000/0001-91"):
    def csv_bytes(rows):
        head = list(dict.fromkeys(k for r in rows for k in r))
        lines = [";".join(head)] + [";".join(str(r.get(h, "")) for h in head) for r in rows]
        return ("\n".join(lines) + "\n").encode("latin-1")
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr(f"fre_cia_aberta_participacao_sociedade_{year}.csv", csv_bytes([
            {"CNPJ_Companhia": cnpj, "Versao": "1", "Razao_Social": "Velha Ltda", "Valor_Contabil": "1", "Participacao_Emissor": "10"},
            {"CNPJ_Companhia": cnpj, "Versao": "2", "Razao_Social": "Subsidiária S.A.", "Tipo_Sociedade": "Controlada",
             "Participacao_Emissor": "100", "Valor_Contabil": "5000000.00", "Valor_Mercado": "", "Pais_Sede": "Brasil",
             "Data_Valor_Contabil": "2025-12-31"},
            {"CNPJ_Companhia": "99", "Versao": "9", "Razao_Social": "Outra", "Valor_Contabil": "1"}]))
        z.writestr(f"fre_cia_aberta_transacao_parte_relacionada_{year}.csv", csv_bytes([
            {"CNPJ_Companhia": cnpj, "Versao": "1", "Parte_Relacionada": "Cliente SA", "Posicao_Contratual_Emissor": "Credor",
             "Emprestimo_Divida": "N", "Montante_Envolvido": "100.5", "Objeto_Contrato": "venda de nafta", "Data_Transacao": "2025-03-01",
             "Relacao_Emissor": "coligada"},
            {"CNPJ_Companhia": cnpj, "Versao": "1", "Parte_Relacionada": "Cliente SA", "Posicao_Contratual_Emissor": "Credor",
             "Emprestimo_Divida": "N", "Montante_Envolvido": "50", "Objeto_Contrato": "venda de eteno", "Data_Transacao": "2025-06-01",
             "Relacao_Emissor": "coligada"},
            {"CNPJ_Companhia": cnpj, "Versao": "1", "Parte_Relacionada": "Fornecedora SA", "Posicao_Contratual_Emissor": "Devedor",
             "Emprestimo_Divida": "N", "Montante_Envolvido": "70", "Objeto_Contrato": "compra de energia", "Data_Transacao": "2025-01-01"},
            {"CNPJ_Companhia": cnpj, "Versao": "1", "Parte_Relacionada": "Banco SA", "Posicao_Contratual_Emissor": "Devedor",
             "Emprestimo_Divida": "S", "Montante_Envolvido": "900", "Objeto_Contrato": "financiamento"}]))
    b.seek(0)
    return zipfile.ZipFile(b)


class Fre(unittest.TestCase):
    def test_participations_and_related_parties(self):
        d = S.parse_fre_links(fre_zip(), 2026, "00.000.000/0001-91")
        self.assertEqual([p["name"] for p in d["participations"]], ["Subsidiária S.A."])   # latest version only
        p = d["participations"][0]
        self.assertEqual((p["pct"], p["book"], p["market"], p["type"]), (100.0, 5e6, None, "Controlada"))
        deals = {x["name"]: x for x in d["deals"]}
        self.assertEqual(deals["Cliente SA"]["role"], "customer")          # the issuer is the creditor
        self.assertAlmostEqual(deals["Cliente SA"]["amount"], 150.5)
        self.assertEqual(deals["Cliente SA"]["n"], 2)
        self.assertEqual(deals["Fornecedora SA"]["role"], "supplier")      # the issuer owes
        self.assertEqual(deals["Banco SA"]["role"], "partner")             # a loan is financing, not purchasing
        self.assertEqual(d["deals"][0]["name"], "Banco SA")                # largest first


class Merge(unittest.TestCase):
    def test_one_link_per_counterparty_and_role(self):
        ev = lambda k: {"kind": k}  # noqa: E731
        links = [
            S._link("TSM", "competitor", "peer", ev("peer")),
            S._link("TSM", "supplier", "ai", ev("ai"), what="wafer foundry"),
            S._link("AMD", "competitor", "peer", ev("peer")),
            S._link("AMD", "competitor", "ai", ev("ai"), what="GPUs"),
            S._link("FN", "supplier", "ai", ev("ai"), value_usd=1.0),
            S._link("FN", "supplier", "reverse", ev("reverse"), value_usd=7.6e8, pct=0.163),
        ]
        m = {(x["node"], x["role"]): x for x in S.merge(links)}
        self.assertNotIn(("TSM", "competitor"), m)                         # a supplier is not also an industry peer
        self.assertIn(("TSM", "supplier"), m)
        self.assertEqual(m[("AMD", "competitor")]["bases"], ["peer", "ai"])
        self.assertEqual(m[("AMD", "competitor")]["what"], "GPUs")
        fn = m[("FN", "supplier")]
        self.assertEqual((fn["value_usd"], fn["pct"], fn["bases"]), (7.6e8, 0.163, ["reverse", "ai"]))
        self.assertEqual(len(fn["evidence"]), 2)


def graph(sig="s1"):
    t = {"ticker": "NVDA.US", "market": "US", "name": "NVIDIA CORP", "display": "NVIDIA Corporation", "short": "NVIDIA", "cik": 1045810,
         "filing": {"form": "10-K", "url": "own", "filed": "2026-02-25"}}
    return {"v": S.V, "target": t, "nodes": {"FN.US": {"id": "FN.US", "name": "Fabrinet", "ticker": "FN.US"}},
            "links": [S._link("FN.US", "supplier", "reverse", {"kind": "filing"}, value_usd=7.6e8)], "notes": [], "errors": [],
            "mentions": [{"cik": 11, "company": "CoreWeave, Inc.", "tickers": ["CRWV"], "adsh": "a2", "form": "10-K", "date": "2026-02-20", "url": "u2"}],
            "sig": sig, "built_at": "2026-11-29T00:00:00Z", "epoch": 4e9}


SRCS = [{"id": "S0", "kind": "own", "filer": "NVIDIA Corporation", "form": "10-K", "date": "2026-02-25", "url": "own",
         "text": "We utilize foundries, such as Taiwan Semiconductor Manufacturing Company Limited, or TSMC, and Samsung, to produce "
                 "our semiconductor wafers. Our competitors include AMD, Intel and Huawei. One indirect customer accounted for 22% of revenue."},
        {"id": "S1", "kind": "mention", "filer": "CoreWeave, Inc.", "cik": 11, "tickers": ["CRWV"], "form": "10-K", "date": "2026-02-20",
         "url": "u2", "text": "We purchase substantially all of our GPUs from NVIDIA, and in fiscal 2025 we spent $7.5 billion on NVIDIA hardware."}]


def answer(rels):
    return {"content": [{"type": "text", "text": json.dumps({"relationships": rels})}], "stop_reason": "end_turn", "_cost": 0.012}


def rel(name, role, source, quote, **kw):
    return {"name": name, "role": role, "source": source, "quote": quote, "what": kw.get("what", "x"), "listed_name": kw.get("listed"),
            "ticker_hint": kw.get("hint"), "country": kw.get("country"), "pct_revenue": kw.get("pct"), "value_usd": kw.get("value")}


class AiLayer(unittest.TestCase):
    def setUp(self):
        conn = store.db()
        conn.execute("DELETE FROM kv WHERE k LIKE 'splc:%'")
        conn.commit()
        store.kv_set(S._graph_key("NVDA.US"), json.dumps(graph()))

    def test_quotes_numbers_and_counterparties(self):
        rels = [
            rel("TSMC", "supplier", "S0", "We utilize foundries, such as Taiwan Semiconductor Manufacturing Company Limited, or TSMC",
                listed="Taiwan Semiconductor Manufacturing", hint="2330.TW", country="Taiwan"),
            rel("Huawei", "competitor", "S0", "Our competitors include AMD, Intel and Huawei."),
            rel("Samsung", "supplier", "S0", "Samsung guarantees supply of HBM to us for 2027 and beyond"),         # not in the text
            rel("NVIDIA", "customer", "S0", "Our competitors include AMD, Intel and Huawei."),                     # the target itself
            rel("Someone Else", "customer", "S1", "We purchase substantially all of our GPUs from NVIDIA", pct=0.5,
                value=7.5e9),                                                                                     # → the filer
            rel("One indirect customer", "customer", "S0", "One indirect customer accounted for 22% of revenue.", pct=0.22),
            rel("CoreWeave", "customer", "S1", "in fiscal 2025 we spent $7.5 billion on NVIDIA hardware", value=7.5e9),
        ]
        resolved = {"taiwan semiconductor manufacturing": {"ticker": "2330.TW", "name": "Taiwan Semiconductor Manufacturing Co., Ltd.",
                                                           "country": "Taiwan", "iso2": "TW"}}
        with mock.patch.object(S, "ai_inputs", return_value=SRCS), mock.patch.object(ai, "_key", return_value="k"), \
                mock.patch.object(ai, "require_consent"), mock.patch.object(ai, "call", return_value=answer(rels)) as call, \
                mock.patch.object(S, "resolve", side_effect=lambda n, h=None: resolved.get(S.norm_name(h or n), {"ticker": None})), \
                mock.patch.object(S, "enrich"):
            out = S.ai_extract("NVDA.US")
        self.assertEqual(call.call_args.args[0], "splc_extract")
        req = call.call_args.args[1]
        self.assertEqual(req["output_config"]["format"]["type"], "json_schema")
        self.assertIn('<source id="S1" kind="mention" filer="CoreWeave, Inc."', req["messages"][0]["content"])
        by = {(ln["node"], ln["role"]): ln for ln in out["links"]}
        self.assertIn(("2330.TW", "supplier"), by)
        self.assertEqual(by[("2330.TW", "supplier")]["evidence"][0]["quote"][:20], "We utilize foundries")
        self.assertIn(("n:huawei", "competitor"), by)
        cw = by[("CRWV.US", "customer")]                                     # the mention's filer, both entries merged by key
        self.assertIsNone(cw["pct"])                                         # 50% is not in the quote
        self.assertNotIn(("n:samsung-electronics", "supplier"), by)          # quote not found → dropped
        self.assertFalse(any(k[0].startswith("n:one") for k in by))          # unnamed → dropped
        self.assertGreaterEqual(out["dropped"], 3)
        self.assertEqual(out["model"], ai.cheapest_model())
        st = S.ai_state("NVDA.US", graph())
        self.assertEqual(st["state"], "ready")
        p = S.payload("NVDA.US", graph())
        self.assertEqual(p["ai"]["state"], "ready")
        self.assertIn("2330.TW", {n["id"] for n in p["nodes"]})
        self.assertEqual(p["counts"]["supplier"], 2)                         # Fabrinet (reverse) + TSMC (AI)
        # same inputs: cached, no second call
        with mock.patch.object(ai, "call") as again:
            self.assertTrue(S.ai_extract("NVDA.US")["cached"])
            again.assert_not_called()

    def test_numbers_kept_only_when_quoted(self):
        self.assertEqual(S._number_in("Customer A accounted for 22% of revenue", 0.22, None), (0.22, None))
        self.assertEqual(S._number_in("Customer A accounted for a large share", 0.22, None), (None, None))
        self.assertEqual(S._number_in("we spent $7.5 billion on hardware", None, 7.5e9), (None, 7.5e9))
        self.assertEqual(S._number_in("we spent $7.5 billion on hardware", None, 9e9), (None, None))
        self.assertTrue(S.quote_found("We  utilize foundries, such as “TSMC”", "…we utilize foundries, such as TSMC, to…"))
        self.assertFalse(S.quote_found("short", "short"))

    def test_disabled_without_consent_or_key(self):
        with mock.patch.object(ai, "_key", side_effect=ValueError("sem chave")):
            self.assertEqual(S.ai_extract("NVDA.US"), {"disabled": "sem chave"})
            self.assertEqual(S.ai_state("NVDA.US", graph())["state"], "disabled")
        with mock.patch.object(ai, "_key", return_value="k"), mock.patch.object(ai, "consent", return_value={"given": False}):
            self.assertEqual(S.ai_state("NVDA.US", graph())["state"], "disabled")
        with mock.patch.object(ai, "_key", return_value="k"), mock.patch.object(ai, "consent", return_value={"given": True}):
            self.assertEqual(S.ai_state("NVDA.US", graph())["state"], "missing")

    def test_a_failure_is_remembered_for_these_inputs(self):
        with mock.patch.object(S, "ai_inputs", return_value=SRCS), mock.patch.object(ai, "_key", return_value="k"), \
                mock.patch.object(ai, "require_consent"), mock.patch.object(ai, "call", side_effect=ValueError("limite diário")):
            with self.assertRaises(ValueError):
                S.ai_extract("NVDA.US")
        self.assertEqual(S.ai_state("NVDA.US", graph()), {"state": "error", "error": "limite diário", "at": mock.ANY})
        self.assertEqual(S.ai_state("NVDA.US", graph("other"))["state"] in ("missing", "disabled"), True)  # new filings: try again


class Views(unittest.TestCase):
    def setUp(self):
        conn = store.db()
        conn.execute("DELETE FROM kv WHERE k LIKE 'splc:%'")
        conn.commit()
        S._jobs.clear()

    def test_first_open_builds_in_the_background(self):
        done = []
        with mock.patch.object(S, "build", side_effect=lambda sec: done.append(sec) or graph()), \
                mock.patch.object(S._pool, "submit", side_effect=lambda fn, *a: fn(*a)), mock.patch.object(config, "MODE", "live"):
            with mock.patch.object(S, "_load", return_value=None):
                first = S.view("nvda")
            self.assertEqual(first["ticker"], "NVDA.US")
            self.assertEqual(done, ["NVDA.US"])
            p = S.view("NVDA.US")
        self.assertEqual(p["state"], "ready")
        self.assertEqual(p["counts"]["supplier"], 1)
        self.assertEqual(p["valued"], 1)

    def test_a_failed_build_is_reported(self):
        with mock.patch.object(S, "build", side_effect=SourceErrorLike("SEC fora")), \
                mock.patch.object(S._pool, "submit", side_effect=lambda fn, *a: fn(*a)), mock.patch.object(config, "MODE", "live"):
            S.view("ZZZZ.US")
            with self.assertRaises(LookupError):
                S.view("ZZZZ.US")

    def test_fixtures_mode_is_synthetic(self):
        with mock.patch.object(config, "MODE", "fixtures"):
            p = S.view("PETR4")
        self.assertTrue(p["fixture"])
        self.assertEqual(set(p["counts"]), set(S.ROLES))
        self.assertTrue(all(n["name"].startswith("Fixture ") for n in p["nodes"]))


class SourceErrorLike(Exception):
    pass


class Routes(unittest.TestCase):
    def test_registered_classified_and_documented(self):
        gets = {pat for pat, _ in app.ROUTES_GET}
        posts = {pat for pat, _ in app.ROUTES_POST}
        self.assertIn(r"^/api/splc/([A-Za-z0-9.\-]+)$", gets)
        self.assertIn(r"^/api/splc/ai$", posts)
        self.assertEqual(ai_exposure.ROUTES["splc"][r"^/api/splc/([A-Za-z0-9.\-]+)$"], ai_exposure.PUBLIC)
        self.assertTrue(ai_exposure.SIDE_EFFECT_WHEN[r"^/api/splc/([A-Za-z0-9.\-]+)$"]({"refresh": "1"}, None))
        self.assertFalse(ai_exposure.SIDE_EFFECT_WHEN[r"^/api/splc/([A-Za-z0-9.\-]+)$"]({}, None))
        self.assertEqual(ai_exposure.kv_class("splc:g:NVDA.US"), ai_exposure.PERSONAL)
        self.assertTrue(S.h_splc.__doc__ and S.h_splc_ai.__doc__)
        with mock.patch.object(config, "MODE", "fixtures"):
            self.assertIn("disabled", S.h_splc_ai({"ticker": "NVDA"}))


if __name__ == "__main__":
    unittest.main()
