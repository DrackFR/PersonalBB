import _isolation

import io
import unittest
import zipfile
from unittest.mock import patch

from personalbb_worker import ai_exposure, app, curveanalytics, ecst, ratescredit, wacc
from personalbb_worker.net import SourceError
from personalbb_worker.sources import bcb, finra_trace, ifdata, nyfed, tesouro_transparente as td


class BankTests(unittest.TestCase):
    def test_prudential_amounts_and_legacy_financial_risk(self):
        balance = {78182: 1000, 78183: 500, 78186: 95, 78187: 12, 79664: 0.14}
        financial = {24454: 600, 23354: 2, 23355: 3, 23356: 4, 23357: 6}
        areas = [{"values": [{"e": code, "v": [{"i": k, "v": v} for k, v in values.items()]}
                             for code, values in [(1000080099, balance), (10069, financial)]]}]
        rows = ifdata.parse_quarter(202412, areas)
        row = rows[0]
        self.assertEqual((row["date"], row["ticker"], row["bcb_code"], row["credit_code"]),
                         ("2024-12-31", "ITUB4", "C0080099", "C0010069"))
        self.assertEqual((row["assets"], row["credit"], row["npl_proxy"]), (1000, 500, 2.5))
        self.assertAlmostEqual(row["basel"], 14)
        self.assertIsNone(row["risk_buckets"]["AA"])
        self.assertIsNone(rows[1]["assets"])

    def test_modern_storage_ids_and_deliberate_zero(self):
        amounts = {78182: 0, 140220: 1000, 141873: 600, 140246: 95, 141870: -12, 24454: 500,
                   148833: 25, 148834: 10, 148835: 0, 148837: 20, 79664: 0.16}
        row = ifdata.parse_quarter(202503, [{"values": [{"e": 1000080099,
            "v": [{"i": k, "v": v} for k, v in amounts.items()]}]}])[0]
        self.assertEqual((row["assets"], row["income"], row["npl_proxy"], row["problem_pct"]), (1000, -12, 2, 5))
        self.assertEqual(row["credit_scope"], "prudential")
        self.assertEqual(row["risk_buckets"]["C1"], 0)
        self.assertIsNone(row["risk_buckets"]["C2"])

    def test_roe_removes_previous_year_partial_period(self):
        rows = {202509: {"income": 4, "equity": 90}, 202512: {"income": 14},
                202606: {"income": 16}, 202609: {"income": 9, "equity": 110, "period": 202609}}
        self.assertEqual(ifdata.roe(rows[202609], rows), 35)
        del rows[202512]
        self.assertIsNone(ifdata.roe(rows[202609], rows))

    def test_invalid_bank_and_period_before_source_calls(self):
        with self.assertRaisesRegex(ValueError, "mapping"):
            ifdata.board("UNKNOWN")
        with self.assertRaisesRegex(ValueError, "quarter"):
            ifdata.board(period="202602")


class FedTests(unittest.TestCase):
    def test_reference_rates_keep_percentiles_and_actual_zero_volume(self):
        payload = {"refRates": [{"type": "SOFR", "effectiveDate": "2026-11-24", "percentRate": 3.94,
            "percentPercentile25": 3.92, "percentPercentile99": 4.02, "volumeInBillions": 0},
            {"type": "SOFRAI", "effectiveDate": "2026-11-25", "index": 1.26}]}
        row, = nyfed.parse_reference_rates(payload)
        self.assertEqual((row["rate"], row["p25"], row["p99"], row["volume_bn"]), (3.94, 3.92, 4.02, 0))
        self.assertIsNone(row["p75"])

    def test_repo_holdings_and_withheld_dealer_numbers(self):
        repo = {"repo": {"operations": [{"operationDate": "2026-11-25", "operationType": "Reverse Repo",
                 "totalAmtAccepted": 300_000_000, "details": [{"percentAwardRate": 3.75}]}]}}
        row, = nyfed.parse_reverse_repo(repo)
        self.assertEqual((row["award_rate"], row["accepted"]), (3.75, 300_000_000))
        soma = {"soma": {"summary": [{"asOfDate": "2003-07-09", "bills": "239304992000", "frn": ""}]}}
        row, = nyfed.parse_soma(soma)
        self.assertEqual(row["bills"], 239304992000)
        self.assertIsNone(row["frn"])
        data = {"pd": {"timeseries": [{"asofdate": "2026-11-11", "keyid": "PDTRMBS-TOT", "value": "*"}]}}
        row, = nyfed.parse_dealers(data)
        self.assertIsNone(row["value_mn"])


class TraceTests(unittest.TestCase):
    def test_xlsx_inline_headers_and_volume(self):
        ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
        rs = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
        headers = {"B1": "Trades", "F1": "Par Value (in millions)", "K1": "Average Daily Trades",
                   "O1": "Average Daily Par Value (in millions)", "A3": "AGCY",
                   **{f"{c}2": "Total" for c in "EINR"}}
        text_cells = "".join(f'<c r="{cell}" t="inlineStr"><is><t>{s}</t></is></c>' for cell, s in headers.items())
        sheet = f'<worksheet xmlns="{ns}"><sheetData><row>{text_cells}<c r="E3"><v>12</v></c><c r="I3"><v>150.4</v></c></row></sheetData></worksheet>'
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("xl/workbook.xml", f'<workbook xmlns="{ns}" xmlns:r="{rs}"><sheets><sheet name="TRACE" r:id="rId1"/></sheets></workbook>')
            z.writestr("xl/_rels/workbook.xml.rels", '<Relationships><Relationship Id="rId1" Target="worksheets/sheet1.xml"/></Relationships>')
            z.writestr("xl/worksheets/sheet1.xml", sheet)
        row, = finra_trace.parse_monthly(buf.getvalue(), "2024-02")
        self.assertEqual(row, {"date": "2024-02-29", "category": "AGCY", "trades": 12,
                               "par_mn": 150.4, "avg_trades": None, "avg_par_mn": None})

    def test_query_breadth_and_keyless_state(self):
        corp, = finra_trace.parse_query([{"tradeReportDate": "2020-03-31", "productCategory": "investment grade",
                                         "totalVolume": 32882.185821, "totalTrades": 6889, "unchanged": 0}], "corporate")
        self.assertEqual((corp["volume_mn"], corp["securities"], corp["unchanged"]), (32882.185821, 6889, 0))
        with patch.object(finra_trace.secrets, "get", return_value=""), patch.object(finra_trace, "post_json") as post:
            self.assertEqual(ratescredit.h_trace({"group": "agency"})["status"], "sem chave de teste")
            post.assert_not_called()

    @patch.object(finra_trace.config, "MODE", "live")
    def test_query_uses_client_credentials_and_dataset_contract(self):
        with patch.object(finra_trace.secrets, "get", side_effect=["client", "secret"]), \
                patch.object(finra_trace, "request_json", return_value=({"access_token": "mock"}, {})) as auth, \
                patch.object(finra_trace, "post_json", return_value=[{"tradeDate": "2023-02-13",
                    "productCategory": "Bills", "dealerCustomerVolume": 73.7}]) as query:
            row, = finra_trace.aggregate("treasury")["rows"]
        self.assertEqual(row["dealer_bn"], 73.7)
        self.assertEqual(auth.call_args.kwargs["headers"]["Authorization"], "Basic Y2xpZW50OnNlY3JldA==")
        self.assertEqual(query.call_args.args[0], finra_trace.API + "treasuryDailyAggregates")
        self.assertEqual(query.call_args.kwargs["headers"]["Authorization"], "Bearer mock")


class CoverageTests(unittest.TestCase):
    def test_routes_and_exposure_and_embi(self):
        routes = dict(app._collect("ROUTES_GET"))
        for path, handler in ratescredit.ROUTES_GET:
            self.assertIs(routes[path], handler)
        self.assertEqual(ai_exposure.ROUTES["ratescredit"][r"^/api/trace$"], ai_exposure.NEVER)
        self.assertEqual(ecst.curated_search(["embi"])[0]["id"], ecst.EMBI_BR)
        self.assertFalse(ecst.curated_search(["embi"])[0]["active"])

    def test_dated_brazil_rates_use_only_asof_evidence(self):
        # Three real buy-rate observations from the STN CSV, in its native Brazilian format.
        csv = (
            "Tipo Titulo;Data Vencimento;Data Base;Taxa Compra Manha;Taxa Venda Manha;PU Compra Manha;PU Venda Manha;PU Base Manha\n"
            "Tesouro Prefixado com Juros Semestrais;01/01/2008;03/01/2005;17,14;;;;\n"
            "Tesouro Prefixado com Juros Semestrais;01/01/2021;11/06/2010;12,51;;;;\n"
            "Tesouro Prefixado com Juros Semestrais;01/01/2027;06/09/2016;12,02;;;;\n"
            "Tesouro Prefixado;01/01/2027;08/09/2016;20,00;;;;\n"
            "Tesouro IPCA+ com Juros Semestrais;15/08/2026;06/09/2016;6,00;;;;\n"
        )
        titles = {"titles": td.parse(csv.encode()), "meta": {"source": td.SOURCE}}
        with patch.object(curveanalytics, "_stored_di_bars", return_value=[]), patch.object(td, "titles", return_value=titles):
            for cutoff, observed, expected in [("2005-01-03", "2005-01-03", 17.14), ("2010-06-12", "2010-06-11", 12.51),
                                               ("2016-09-07", "2016-09-06", 12.02)]:
                with self.subTest(asof=cutoff):
                    out, errors = {}, {}
                    wacc._rates_br_asof(cutoff, out, errors)
                    self.assertEqual((out["rf"]["value"], out["rf"]["date"], out["rf"]["basis"]), (expected, observed, "historical"))
                    self.assertNotIn("rf", errors)
            self.assertEqual(out["infl"]["date"], observed)
            self.assertAlmostEqual(out["infl"]["value"], 100 * (1.1202 / 1.06 - 1))
            out, errors = {}, {}
            wacc._rates_br_asof("2005-02-15", out, errors)
            self.assertNotIn("rf", out)
            self.assertIn("rf", errors)

    def test_dated_selic_before_first_treasury_quote(self):
        with patch.object(curveanalytics, "_stored_di_bars", return_value=[]), \
                patch.object(bcb, "get_json", return_value=[{"data": "11/01/2002", "valor": "19.05"},
                    {"data": "14/01/2002", "valor": "20.00"}]), patch.object(td, "titles") as stn:
            out, errors = {}, {}
            wacc._rates_br_asof("2002-01-12", out, errors)
        stn.assert_not_called()
        self.assertEqual((out["rf"]["value"], out["rf"]["date"]), (19.05, "2002-01-11"))
        self.assertIn("BCB SGS 1178", out["rf"]["source"])
        self.assertNotIn("infl", out)
        self.assertEqual(errors, {})

    def test_feed_failure_keeps_di_and_reports_missing_when_no_di(self):
        i10 = [d for d, _ in curveanalytics.VERTICES].index(2520)
        rates = [None] * len(curveanalytics.VERTICES)
        rates[i10] = 9
        with patch.object(curveanalytics, "_stored_di_bars", return_value=[]), \
                patch.object(curveanalytics, "history", return_value=[{"date": "2020-12-31", "rates": rates}]), \
                patch.object(td, "titles", side_effect=SourceError(td.SOURCE, "offline")):
            out, errors = {}, {}
            wacc._rates_br_asof("2021-01-01", out, errors)
            self.assertEqual(out["rf"]["value"], 9)
            wacc._rates_br_asof("2019-01-01", out := {}, errors := {})
            self.assertNotIn("rf", out)
            self.assertIn("offline", errors["rf"])
