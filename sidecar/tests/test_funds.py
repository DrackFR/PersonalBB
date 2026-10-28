"""brapi Pro listed funds (FI-Infra, FIAGRO, FIDC, FIP). Network is mocked; payloads are
sanitized, trimmed copies of live /api/v2/funds/* responses (JURO11, XPCA11) or, for the
FIDC / FIP / CDA / profile endpoints, built from brapi's documented schema."""

from _isolation import TMP as _TMP  # noqa: F401

import unittest
from datetime import date
from unittest import mock

from personalbb_worker import config, funds, net
from personalbb_worker.net import SourceError
from personalbb_worker.sources import brapi_funds, brapi_pro

ASOF = date(2026, 10, 27)

JURO_LIST = {"symbol": "JURO11", "cnpj": "42730834000100", "formattedCnpj": "42.730.834/0001-00",
             "name": "SPARTA INFRA FI EM COTAS DE FUNDOS INCENTIVADOS DE INVESTIMENTO EM INFRAESTRUTURA RENDA FIXA",
             "legalName": "SPARTA INFRA FIC FI-INFRA RF", "assetType": "fiinfra", "etfCategory": None,
             "cvmClassType": "Classes de Cotas de Fundos FIF", "cvmClassification": "Renda Fixa",
             "anbimaClassification": "Renda Fixa Duração Livre Crédito Livre", "b3Classification": "Financeiro/Fundos/FI-INFRA",
             "isin": "BRJUROCTF002", "administratorName": "ADMINISTRADORA (sanitizada)", "administratorCnpj": "00000000000000",
             "managerName": "SPARTA ADMINISTRADORA DE RECURSOS LTDA", "managerCnpj": "72745714000130",
             "status": "Em Funcionamento Normal", "price": 92.65, "priceDate": "2026-10-27T03:00:00.000Z",
             "navPerShare": 103.0444356, "priceToNav": 0.8991266676412366, "equity": 2119796846.37,
             "totalAssets": 2121093111.42, "totalInvestors": 91430, "fees": None, "updatedAt": "2026-10-28T00:09:01.689Z"}
IND = [{"symbol": "JURO11", "cnpj": "42730834000100", "name": "SPARTA INFRA", "assetType": "fiinfra",
        "asOfDate": "2026-10-23T00:00:00.000Z", "price": 92.65, "priceDate": "2026-10-27T03:00:00.000Z",
        "navPerShare": 103.0444356, "priceToNav": 0.8991266676412366, "equity": 2119796846.37, "totalAssets": 2121093111.42,
        "totalInvestors": 91430, "dailyApplications": 0, "dailyRedemptions": 0, "sharesOutstanding": None,
        "monthlyReturn": None, "patrimonialMonthlyReturn": None, "dividendYieldMonthly": None},
       {"symbol": "XPCA11", "cnpj": "41269527000101", "name": "XP CRÉDITO AGRÍCOLA", "assetType": "fiagro",
        "asOfDate": "2026-09-01T00:00:00.000Z", "price": 7.36, "priceDate": "2026-10-27T03:00:00.000Z", "navPerShare": 9.64,
        "priceToNav": 0.7634854771784232, "equity": 438850399.04, "totalAssets": 443832214.97, "totalInvestors": 92122,
        "dailyApplications": None, "dailyRedemptions": None, "sharesOutstanding": 45523076, "monthlyReturn": 1.3,
        "patrimonialMonthlyReturn": 0.26, "dividendYieldMonthly": 1.04}]
NAV = [{"symbol": "JURO11", "cnpj": "42730834000100", "date": "2026-10-23T00:00:00.000Z", "classOrSeries": None,
        "totalAssets": 2121093111.42, "navPerShare": 103.0444356, "equity": 2119796846.37, "dailyApplications": 0,
        "dailyRedemptions": 0, "totalInvestors": 91430, "monthlyReturn": None},
       {"symbol": "JURO11", "cnpj": "42730834000100", "date": "2026-10-22T00:00:00.000Z", "classOrSeries": None,
        "totalAssets": 2113346700, "navPerShare": 102.67202, "equity": 2112135700, "dailyApplications": 0,
        "dailyRedemptions": 0, "totalInvestors": 91449, "monthlyReturn": None}]
DIVS = [{"symbol": "JURO11", "cnpj": "42730834000100", "assetType": "fiinfra", "declaredDate": f"{d}T00:00:00.000Z",
         "lastDatePrior": f"{d}T00:00:00.000Z", "exDate": None, "paymentDate": f"{d[:8]}15T00:00:00.000Z" if d[5:7] != "12"
         else f"{int(d[:4]) + 1}-01-15T00:00:00.000Z", "rate": 0.75, "label": "RENDIMENTO", "isinCode": "BRJUROCTF002"}
        for d in ("2026-09-30", "2026-08-31", "2026-07-31", "2026-06-30", "2026-05-29", "2026-04-30", "2026-03-31",
                  "2026-02-27", "2026-01-30", "2025-12-30", "2025-11-28", "2025-10-31")]
AG_REP = {"symbol": "XPCA11", "cnpj": "41269527000101", "name": "XP CRÉDITO AGRÍCOLA", "referenceDate": "2026-09-01T00:00:00.000Z",
          "version": 1, "isin": "BRXPCACTF004", "market": "BOLSA", "administratorName": "ADMINISTRADORA (sanitizada)",
          "managerName": "XP VISTA ASSET MANAGEMENT LTDA.", "totalAssets": 443832214.97, "netEquity": 438850399.04,
          "sharesOutstanding": 45523076, "navPerShare": 9.64, "totalInvestors": 92122, "monthlyReturn": 1.3,
          "patrimonialMonthlyReturn": 0.26, "dividendYieldMonthly": 1.04, "amortizationRateMonthly": 0,
          "liquidityNeeds": 26046692.97, "incomeToDistribute": 4567754.46, "totalLiabilities": 4981815.93,
          "adminFeeExpensePercent": 0.08, "managementFeeExpensePercent": 0, "distributionFeeExpensePercent": 0}
AG_PORT = {"symbol": "XPCA11", "cnpj": "41269527000101", "referenceDate": "2026-09-01T00:00:00.000Z",
           "summary": {"netEquity": 438850399.04, "totalAssets": 443832214.97, "adminFeeExpensePercent": 0.08},
           "allocations": {"cpr": 0, "cra": 292876286.94, "cri": 6489592.79, "fidc": 75116750.13, "fiagro": 43287494.77},
           "investors": {"total": 92122, "individuals": 92029, "nonResidents": 6},
           "liabilities": {"adminFeesPayable": 367106.31, "incomeToDistribute": 4567754.46}}
# documented-schema payloads (not recorded live)
FIDC_REP = {"symbol": "OPIM11", "cnpj": "1", "referenceDate": "2026-08-01", "administratorName": "ADM", "class": "Sênior",
            "condominiumType": "Fechado", "assets": 2.0e8, "portfolioValue": 1.8e8, "netEquity": 1.9e8,
            "averageNetEquity": 1.85e8, "liabilities": None}
FIP_REP = {"symbol": "XFIP11", "reportType": "trimestral", "referenceDate": "2026-06-30", "netEquity": 7e7,
           "capital": {"committed": 1e8, "subscribed": 1e8, "paidIn": 8e7}, "quotas": {"subscribed": 1e6, "paidIn": 8e5},
           "quotaClass": {"name": "A", "quotaValue": 87.5, "investors": 300},
           "investorComposition": {"totalInvestors": 300, "byType": {
               "individuals": {"investors": 290, "subscribedQuotaPercent": 60.0},
               "investmentFunds": {"investors": 10, "subscribedQuotaPercent": 40.0}}}}
CDA = {"symbol": "JURO11", "referenceDate": "2026-06-01", "summary": {"total": {"marketValue": 2e9}},
       "creditAssets": [{"bucket": "debentures", "assetType": "Debênture", "assetName": "DEB X", "issuerName": "Y S.A.",
                         "marketValue": 1.5e9, "costValue": 1.4e9, "maturityDate": "2032-05-15", "confidential": False}],
       "confidentialSummary": {"count": 2, "marketValue": 1e7}}


def clear_cache():
    conn = brapi_funds._db()
    conn.execute("DELETE FROM brapi_fund_data")
    conn.execute("DELETE FROM brapi_fund_list")
    conn.commit()


class ParserTest(unittest.TestCase):
    def test_registry_and_fees(self):
        f = brapi_funds.parse_fund(JURO_LIST)
        self.assertEqual((f["symbol"], f["asset_type"], f["manager"]), ("JURO11", "fiinfra", "SPARTA ADMINISTRADORA DE RECURSOS LTDA"))
        self.assertEqual(f["price_date"], "2026-10-27")
        self.assertIsNone(f["fees"])
        self.assertIsNone(f["fee_total"])                         # fees null in brapi: null, not 0%
        g = brapi_funds.parse_fund({**JURO_LIST, "symbol": None, "fees": {"totalFeePercent": 1.2, "adminFeePercent": 0.2}})
        self.assertIsNone(g["symbol"])
        self.assertAlmostEqual(g["fee_total"], 0.012)              # percent points -> fraction
        self.assertAlmostEqual(g["fees"]["admin"], 0.002)

    def test_indicators_percent_points(self):
        j, x = (brapi_funds.parse_indicators(i) for i in IND)
        self.assertAlmostEqual(x["monthly_yield"], 0.0104)         # 1.04 (%) from brapi
        self.assertAlmostEqual(x["monthly_return"], 0.013)
        self.assertAlmostEqual(x["p_vp"], 0.7634854771784232)     # plain ratio, untouched
        self.assertIsNone(j["monthly_yield"])
        self.assertEqual(j["as_of"], "2026-10-23")
        self.assertEqual(j["applications"], 0)
        self.assertIsNone(brapi_funds.parse_indicators(None))

    def test_nav_dividends_fiagro(self):
        n = brapi_funds.parse_nav_history(NAV)
        self.assertEqual([r["date"] for r in n], ["2026-10-22", "2026-10-23"])
        self.assertIsNone(n[0]["monthly_return_raw"])
        d = brapi_funds.parse_dividends(DIVS)
        self.assertEqual((d[0]["ex_date"], d[0]["approved"], d[0]["rate"]), ("2026-09-30", "2026-09-30", 0.75))
        r = brapi_funds.parse_fiagro_reports([AG_REP])[0]
        self.assertAlmostEqual(r["monthly_yield"], 0.0104)
        self.assertAlmostEqual(r["admin_fee_expense"], 0.0008)
        self.assertEqual(r["management_fee_expense"], 0)
        self.assertEqual(r["manager"], "XP VISTA ASSET MANAGEMENT LTDA.")
        p = brapi_funds.parse_fiagro_portfolio(AG_PORT)
        alloc = {a["asset_class"]: a["value"] for a in p["allocations"]}
        self.assertEqual(alloc["cra"], 292876286.94)
        self.assertEqual(alloc["cpr"], 0)
        summ = {x["key"]: x["value"] for x in p["summary"]}
        self.assertAlmostEqual(summ["adminFeeExpensePercent"], 0.0008)
        self.assertEqual(summ["netEquity"], 438850399.04)

    def test_documented_sections(self):
        f = brapi_funds.parse_fidc_reports([FIDC_REP])[0]
        self.assertEqual((f["class"], f["equity"]), ("Sênior", 1.9e8))
        self.assertIsNone(f["liabilities"])
        fip = brapi_funds.parse_fip_reports([FIP_REP])[0]
        self.assertEqual((fip["committed"], fip["paid_in"]), (1e8, 8e7))
        self.assertEqual([b["type"] for b in fip["by_type"]], ["individuals", "investmentFunds"])
        self.assertAlmostEqual(fip["by_type"][0]["share"], 0.6)
        cda = brapi_funds.parse_cda_portfolio(CDA)
        self.assertEqual(cda["groups"]["creditAssets"][0]["market_value"], 1.5e9)
        self.assertEqual(cda["groups"]["publicBonds"], [])
        self.assertEqual(cda["summary"], [{"path": "total.marketValue", "value": 2e9}])
        fp = brapi_funds.parse_fidc_portfolio({"referenceDate": "2026-08-01", "sectors": {"a": 0.5},
                                               "quotaClasses": [{"name": "S", "value": 1}], "cedentes": {}})
        self.assertEqual(sorted(fp["sections"]), ["quotaClasses", "sectors"])  # empty sections dropped
        self.assertEqual(fp["sections"]["quotaClasses"][0]["path"], "[0].name")
        self.assertEqual(len(brapi_funds.flatten({"a": list(range(10))}, limit=3)), 3)

    def test_flatten_converts_percent_points(self):
        # Live ISNT11 profile / OPIM11 FIDC shapes: *Percent and monthlyReturn are in points.
        prof = brapi_funds.parse_profile({"referenceDate": "2026-08-31", "investorBreakdown": {
            "individualRetail": 2613, "individualRetailPercent": 100, "legalEntitiesPercent": 0},
            "risk": {"riskModel": "Modelos Paramétricos", "portfolioVar": 0.3712, "dailyQuotaVariationPercent": -8.02}})
        ib = {r["path"]: r["value"] for r in prof["sections"]["investorBreakdown"]}
        self.assertEqual(ib["individualRetail"], 2613)                      # counts untouched
        self.assertAlmostEqual(ib["individualRetailPercent"], 1.0)
        self.assertEqual(ib["legalEntitiesPercent"], 0)
        risk = {r["path"]: r["value"] for r in prof["sections"]["risk"]}
        self.assertAlmostEqual(risk["dailyQuotaVariationPercent"], -0.0802)
        self.assertEqual(risk["portfolioVar"], 0.3712)                      # unit undocumented: left as is
        self.assertEqual(risk["riskModel"], "Modelos Paramétricos")
        q = brapi_funds.flatten([{"classOrSeries": "Sênior", "monthlyReturn": -2.79, "quotaValue": 0.0043}])
        self.assertAlmostEqual({r["path"]: r["value"] for r in q}["[0].monthlyReturn"], -0.0279)
        self.assertEqual({r["path"]: r["value"] for r in q}["[0].quotaValue"], 0.0043)


class MathTest(unittest.TestCase):
    def test_nav_stats(self):
        rows = [{"date": "2026-01-01", "nav_per_share": 100.0}, {"date": "2026-03-01", "nav_per_share": 110.0},
                {"date": "2026-06-01", "nav_per_share": None}, {"date": "2026-09-01", "nav_per_share": 99.0},
                {"date": "2026-09-01", "nav_per_share": 1.0, "class_or_series": "Subordinada"}]
        s = funds.nav_stats(rows)
        self.assertAlmostEqual(s["change"], -0.01)
        self.assertAlmostEqual(s["drawdown"], 99 / 110 - 1)
        self.assertEqual((s["from"], s["to"]), ("2026-01-01", "2026-09-01"))
        self.assertIsNone(funds.nav_stats(rows[:1])["change"])

    def test_build_metrics(self):
        reg = brapi_funds.parse_fund(JURO_LIST)
        out = funds.build("JURO11", reg, brapi_funds.parse_indicators(IND[0]), brapi_funds.parse_dividends(DIVS),
                          brapi_funds.parse_nav_history(NAV), {}, ASOF)
        m = {x["key"]: x for x in out["metrics"]}
        self.assertAlmostEqual(m["dy_calc"]["value"], 12 * 0.75 / 92.65)
        self.assertEqual(m["dy_calc"]["basis"], "computed")
        self.assertAlmostEqual(m["p_vp_calc"]["value"], 92.65 / 103.0444356)
        self.assertEqual(m["months_paid"]["value"], 12)
        self.assertIsNone(m["monthly_yield"]["value"])
        self.assertIsNone(m["fee_total"]["basis"])
        bare = funds.build("JURO11", reg, None, None, None, {}, ASOF)
        b = {x["key"]: x for x in bare["metrics"]}
        self.assertEqual(b["price"]["value"], 92.65)              # registry price when indicators failed
        for k in ("dy_calc", "months_paid", "nav_change"):
            self.assertIsNone(b[k]["value"], k)

    def test_screen_and_sort(self):
        rows = [brapi_funds.parse_fund({**JURO_LIST, "symbol": s, "priceToNav": p, "equity": e,
                                        "fees": {"totalFeePercent": fee} if fee is not None else None})
                for s, p, e, fee in (("AAAA11", 0.9, 1e9, 1.0), ("BBBB11", 1.1, 2e9, None), ("CCCC11", None, 5e8, 0.5))]
        r = funds.screen_list(rows, "pvp < 1 and taxa < 1.5%")
        self.assertEqual([x["symbol"] for x in r["rows"]], ["AAAA11"])
        self.assertEqual(r["excluded_missing"], 2)
        self.assertEqual(r["coverage"][1], {"criterion": "taxa < 1.5%", "total": 3, "available": 2})
        with self.assertRaises(ValueError):
            funds.screen_list(rows, "dy > 1")
        self.assertEqual([x["symbol"] for x in funds._sort(rows, "-pl")], ["BBBB11", "AAAA11", "CCCC11"])
        self.assertEqual([x["symbol"] for x in funds._sort(rows, "pvp")], ["AAAA11", "BBBB11", "CCCC11"])


class _Live(unittest.TestCase):
    def setUp(self):
        self._p = [mock.patch.object(config, "MODE", "live"), mock.patch.object(config, "BRAPI_TOKEN", "tok-test")]
        for p in self._p:
            p.start()
        clear_cache()

    def tearDown(self):
        for p in self._p:
            p.stop()


class SourceTest(_Live):
    def test_no_token(self):
        with mock.patch.object(config, "BRAPI_TOKEN", ""), mock.patch.object(net, "get_json") as g:
            with self.assertRaises(brapi_pro.TokenMissing):
                funds.h_fund({}, "JURO11")
            with self.assertRaises(brapi_pro.TokenMissing):
                brapi_funds.fund_list("fiinfra")
            g.assert_not_called()

    def test_fixtures_mode_offline(self):
        with mock.patch.object(config, "MODE", "fixtures"), mock.patch.object(net, "get_json") as g:
            with self.assertRaises(SourceError):
                brapi_funds.registry("JURO11")
            for sym, typ, key in (("DEMI11", "fiinfra", "cda_portfolio"), ("DEMG11", "fiagro", "fiagro_portfolio"),
                                  ("DEMD11", "fidc", "fidc_reports"), ("DEMQ11", "fip", "fip_reports")):
                d = funds.h_fund({}, sym)
                self.assertEqual(d["type"], typ)
                self.assertTrue(d["fixture"])
                self.assertIsNotNone(d["extras"][key], sym)
            lst = funds.h_funds_list({"type": "fiinfra", "expr": "pvp < 1"})
            g.assert_not_called()
        self.assertEqual([f["symbol"] for f in lst["funds"]], ["DEMI11"])
        self.assertEqual(lst["universe"], 2)
        with self.assertRaises(ValueError):
            funds.h_funds_list({"type": "fii"})

    def test_detail_end_to_end(self):
        calls = []

        def fake(url, source):
            self.assertEqual(source, brapi_funds.SOURCE)
            calls.append(url.split("?")[0].split("/api/")[1])
            if "/funds/list" in url:
                return {"funds": [JURO_LIST]}
            if "/funds/indicators" in url:
                return {"funds": IND}
            if "/funds/dividends" in url:
                return {"dividends": DIVS}
            if "/funds/nav/history" in url:
                return {"history": NAV}
            if "/funds/portfolio" in url:
                return {"funds": [CDA]}
            if "/funds/profile" in url:
                raise SourceError(source, "HTTP 500", 500)
            raise AssertionError(url)
        with mock.patch.object(net, "get_json", side_effect=fake):
            d = funds.detail("juro11", asof=ASOF)
            funds.detail("JURO11", asof=ASOF)                    # cached; only the failed part is retried
        self.assertEqual(len(calls), 7)
        self.assertEqual(calls[-1], "v2/funds/profile")
        self.assertEqual(d["type"], "fiinfra")
        self.assertEqual(sorted(d["extras"]), ["cda_portfolio", "profile"])
        self.assertIsNone(d["extras"]["profile"])
        self.assertTrue(d["errors"][0].startswith("profile"))
        m = {x["key"]: x for x in d["metrics"]}
        self.assertAlmostEqual(m["dy_calc"]["value"], 9 / 92.65)
        self.assertEqual(d["source"], brapi_funds.SOURCE)
        self.assertTrue(d["ingested_at"])
        with mock.patch.object(net, "get_json", return_value={"funds": [{**JURO_LIST, "symbol": "HGLG11", "assetType": "fii"}]}):
            with self.assertRaises(ValueError):
                funds.detail("HGLG11")
        with mock.patch.object(net, "get_json", return_value={"funds": []}):
            with self.assertRaises(LookupError):
                funds.detail("NADA11")

    def test_list_pagination_cache_stale(self):
        pages = [{"funds": [JURO_LIST], "pagination": {"hasNextPage": True}},
                 {"funds": [{**JURO_LIST, "symbol": None, "cnpj": "2"}], "pagination": {"hasNextPage": False}}]
        with mock.patch.object(net, "get_json", side_effect=pages) as g, \
                mock.patch.object(brapi_funds, "_now", return_value=1000.0):
            r = funds.h_funds_list({"type": "fiinfra"})
            funds.h_funds_list({"type": "fiinfra", "all": "1"})
        self.assertEqual(g.call_count, 2)
        self.assertEqual((r["catalogue"], r["universe"]), (2, 1))  # unlisted fund hidden by default
        with mock.patch.object(net, "get_json", side_effect=SourceError("x", "HTTP 503", 503)), \
                mock.patch.object(brapi_funds, "_now", return_value=1000.0 + brapi_funds.LIST_TTL + 1):
            self.assertTrue(brapi_funds.fund_list("fiinfra")["stale"])

    def test_type_specific_routing(self):
        seen = []

        def fake(url, source):
            path = url.split("?")[0].split("/api/")[1]
            seen.append(path)
            if path == "v2/funds/list":
                return {"funds": [{**JURO_LIST, "symbol": "XPCA11", "assetType": "fiagro"}]}
            if path == "v2/funds/fiagro/reports":
                return {"reports": [AG_REP]}
            if path == "v2/funds/fiagro/portfolio":
                return {"funds": [AG_PORT]}
            return {"funds": [], "dividends": [], "history": []}
        with mock.patch.object(net, "get_json", side_effect=fake):
            d = funds.detail("XPCA11", asof=ASOF)
        self.assertIn("v2/funds/fiagro/portfolio", seen)
        self.assertNotIn("v2/funds/portfolio", seen)
        self.assertAlmostEqual(d["extras"]["fiagro_reports"][0]["monthly_yield"], 0.0104)

    def test_routes(self):
        pats = dict(funds.ROUTES_GET)
        self.assertIn(r"^/api/fund/([A-Za-z0-9]+)$", pats)
        self.assertIn(r"^/api/funds-list$", pats)


if __name__ == "__main__":
    unittest.main()
