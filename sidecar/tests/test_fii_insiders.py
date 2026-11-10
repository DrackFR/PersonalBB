"""brapi Pro FIIs + CVM insider trades. Network is mocked; payloads are sanitized
copies of live /api/v2/fii/* and /api/v2/stocks/insider-transactions responses
(trimmed; administrator contacts replaced)."""

from _isolation import TMP as _TMP  # noqa: F401

import unittest
from datetime import date
from unittest import mock

from personalbb_worker import config, fii, fixtures, insiders, net, store
from personalbb_worker.net import SourceError
from personalbb_worker.sources import brapi, brapi_fii, brapi_insiders, brapi_pro

ASOF = date(2026, 10, 27)

# /api/v2/fii/indicators item for HGLG11 (asOfDate 2026-09-01), contacts sanitized.
HGLG_IND = {
    "symbol": "HGLG11", "asOfDate": "2026-09-01 00:00:00+00", "price": 149.72, "navPerShare": 165.476630173739,
    "priceToNav": 0.9047803, "dividendYield12m": 0.08956719, "dividendYield1m": 0.007814587, "monthlyReturn": 0.004191,
    "totalInvestors": 613837, "sharesOutstanding": 45601713, "equity": 7546017797.39, "totalAssets": 8835655334.84,
    "segmentType": "tijolo", "name": "PÁTRIA LOG - FUNDO DE INVESTIMENTO IMOBILIÁRIO", "cnpj": "11728688000147",
    "mandate": None, "segmentoAtuacao": "Multicategoria", "tipoGestao": "Ativa",
    "administratorName": "ADMINISTRADORA (sanitizada)", "administratorCnpj": "00000000000000",
    "administratorAddress": "Rua X", "administratorAddressNumber": "1", "administratorAddressComplement": None,
    "administratorDistrict": None, "administratorCity": "São Paulo", "administratorState": "SP",
    "administratorZipCode": None, "administratorPhone1": None, "administratorPhone2": None, "administratorPhone3": None,
    "administratorWebsite": None, "administratorEmail": None,
}

# /api/v2/fii/dividends for HGLG11 (startDate 2025-09-01): data-com, payment, R$/cota.
_HGLG_RATES = [("2026-09-30", "2026-10-15", 1.17), ("2026-08-31", "2026-09-15", 1.17), ("2026-07-31", "2026-08-14", 1.17),
               ("2026-06-30", "2026-07-14", 1.1), ("2026-05-29", "2026-06-15", 1.1), ("2026-04-30", "2026-05-15", 1.1),
               ("2026-03-31", "2026-04-15", 1.1), ("2026-02-27", "2026-03-13", 1.1), ("2026-01-30", "2026-02-13", 1.1),
               ("2025-12-30", "2026-01-15", 1.1), ("2025-11-28", "2025-12-12", 1.1), ("2025-10-31", "2025-11-14", 1.1),
               ("2025-09-30", "2025-10-14", 1.1), ("2025-08-29", "2025-09-12", 1.1)]
HGLG_DIVS = [{"symbol": "HGLG11", "approvedOn": None, "label": "RENDIMENTO", "lastDatePrior": f"{c}T03:00:00.000Z",
              "exDate": None, "paymentDate": f"{p}T03:00:00.000Z", "rate": r, "relatedTo": "", "isinCode": "BRHGLGCTF004",
              "remarks": "", "verified": True} for c, p, r in _HGLG_RATES]

# /api/v2/fii/properties for HGLG11, two of 37 properties kept.
HGLG_PROPS = {"symbol": "HGLG11", "cnpj": "11728688000147", "referenceDate": "2026-06-30", "version": 1,
              "summary": {"count": 37, "totalArea": 2066028.3179632341, "vacancyRate": 0.024133196979528197,
                          "averageVacancyRate": 0.02819751351351351, "propertiesWithVacancy": 37},
              "properties": [{"name": "Vinhedo", "identifier": "x", "address": "Vinhedo, SP",
                              "propertyClass": "Imóveis para renda acabados", "area": 132352.72, "unitCount": 1,
                              "vacancyRate": 0, "delinquencyRate": 0, "revenueShare": 0.088266, "leasedRate": None,
                              "confidential": False},
                             {"name": "Sem área", "propertyClass": None, "area": None, "unitCount": None,
                              "vacancyRate": None, "delinquencyRate": None, "revenueShare": None}]}

# /api/v2/stocks/insider-transactions rows (ITUB4 buy + forward sale, PETR4 posse).
TX_BUY = {"id": "a:3", "reportDate": "2026-09-01", "filingDate": "2026-10-09", "version": 1,
          "transactionDate": "2026-09-28", "companyRelation": "company", "securityCompany": "ITAU UNIBANCO HOLDING S.A.",
          "roleGroup": "controller", "roleDescription": "Controlador ou Vinculado", "direction": "credit",
          "movementType": "Compra à vista", "description": None, "securityType": "Ações", "securityClass": "PN",
          "intermediary": "Corretora", "unitPrice": "41.7096989967", "volume": "124712.0000001330", "quantity": "2990"}
TX_SELL = {**TX_BUY, "id": "b:27", "reportDate": "2026-08-01", "filingDate": "2026-09-09", "transactionDate": "2026-08-06",
           "roleGroup": "director", "roleDescription": "Diretor ou Vinculado", "direction": "debit",
           "movementType": "Venda à termo", "unitPrice": "42.5000000000", "volume": "127500.0000000000", "quantity": "3000"}
TX_POSSE = {**TX_BUY, "id": "c:35", "transactionDate": "2026-09-09", "roleGroup": "statutoryBody",
            "roleDescription": "Órgão Estatutário ou Vinculado", "movementType": "Posse", "intermediary": None,
            "unitPrice": "0.0000000000", "volume": "0.0000000000", "quantity": "380"}


def insider_payload(rows, total=None, has_more=False, page=1, sym="ITUB4"):
    return {"results": [{"requestedSymbol": sym, "symbol": sym, "changed": False,
                         "data": {"cnpj": "60872504000123", "companyName": "ITAU UNIBANCO HOLDING S.A.",
                                  "disclosureLevel": "roleGroup", "firstReportDate": "2018-12-01",
                                  "latestReportDate": "2026-09-01", "latestFilingDate": "2026-10-13",
                                  "startDate": "2025-10-27", "endDate": "2026-10-27", "transactions": rows,
                                  "pagination": {"page": page, "limit": 100, "total": total or len(rows),
                                                 "hasMore": has_more}}}]}


def ev(ex, rate, label="RENDIMENTO"):
    return {"ex_date": ex, "pay_date": None, "label": label, "rate": rate}


def clear_cache():
    conn = brapi_fii._db()
    conn.execute("DELETE FROM brapi_fii_data")
    conn.execute("DELETE FROM brapi_fii_list")
    brapi_insiders._db().execute("DELETE FROM brapi_insider")
    conn.commit()


class _Live(unittest.TestCase):
    def setUp(self):
        self._p = [mock.patch.object(config, "MODE", "live"), mock.patch.object(config, "BRAPI_TOKEN", "tok-test")]
        for p in self._p:
            p.start()
        clear_cache()

    def tearDown(self):
        for p in self._p:
            p.stop()


# ------------------------------------------------------------------ parsers

class ParserTest(unittest.TestCase):
    def test_fund_and_admin(self):
        f = brapi_fii.parse_fund(HGLG_IND)
        self.assertEqual(f["symbol"], "HGLG11")
        self.assertEqual(f["as_of"], "2026-09-01")
        self.assertEqual(f["segment"], "Multicategoria")
        self.assertEqual(f["segment_type"], "tijolo")
        self.assertAlmostEqual(f["p_vp"], 0.9047803)
        self.assertAlmostEqual(f["dy_12m"], 0.08956719)
        self.assertEqual(f["investors"], 613837)
        self.assertIsNone(f["mandate"])
        a = brapi_fii.parse_admin(HGLG_IND)
        self.assertEqual(a["address"], "Rua X, 1")
        self.assertIsNone(a["email"])
        # a /fii/list item has no indicator-only fields: null, not 0
        lf = brapi_fii.parse_fund({"symbol": "abcd11", "price": None, "priceToNav": None})
        self.assertEqual(lf["symbol"], "ABCD11")
        for k in ("price", "p_vp", "equity", "dy_1m", "investors"):
            self.assertIsNone(lf[k], k)

    def test_dividends(self):
        d = brapi_fii.parse_dividends(list(reversed(HGLG_DIVS)) + [{"lastDatePrior": None, "paymentDate": None,
                                                                    "label": "amortização", "rate": None}])
        self.assertEqual(d[0]["ex_date"], "2026-09-30")       # newest data-com first, UTC 03:00 = local date
        self.assertEqual(d[0]["pay_date"], "2026-10-15")
        self.assertEqual(d[0]["rate"], 1.17)
        self.assertEqual(d[-1]["label"], "AMORTIZAÇÃO")
        self.assertIsNone(d[-1]["rate"])

    def test_properties(self):
        p = brapi_fii.parse_properties(HGLG_PROPS)
        self.assertEqual(p["reference_date"], "2026-06-30")
        self.assertAlmostEqual(p["vacancy_rate"], 0.024133196979528197)
        self.assertEqual(p["properties"][0]["vacancy_rate"], 0.0)  # a provided zero stays zero
        self.assertIsNone(p["properties"][1]["area"])
        self.assertIsNone(brapi_fii.parse_properties(None))

    def test_insider_rows(self):
        rows = brapi_insiders.parse_transactions([TX_BUY, TX_SELL, TX_POSSE, "junk"])
        self.assertEqual([r["kind"] for r in rows], ["buy", "sell", "other"])
        b = rows[0]
        self.assertEqual(b["qty"], 2990)
        self.assertAlmostEqual(b["price"], 41.7096989967)
        self.assertAlmostEqual(b["value"], 124712.000000133)
        self.assertEqual((b["date"], b["filing_date"], b["role"]), ("2026-09-28", "2026-10-09", "Controlador ou Vinculado"))
        self.assertIsNone(rows[2]["price"])   # posse: zero price/volume are placeholders -> null
        self.assertIsNone(rows[2]["value"])
        self.assertEqual(rows[2]["qty"], 380)
        miss = brapi_insiders.parse_transactions([{**TX_BUY, "volume": None, "quantity": ""}])[0]
        self.assertIsNone(miss["value"])
        self.assertIsNone(miss["qty"])


# ------------------------------------------------------------------ FII math

class FiiMathTest(unittest.TestCase):
    def divs(self):
        return brapi_fii.parse_dividends(HGLG_DIVS)

    def test_window(self):
        w = fii.window(ASOF)
        self.assertEqual((w[0], w[-1], len(w)), ("2025-10", "2026-09", 12))
        self.assertEqual(fii.window(date(2026, 1, 5))[-1], "2025-12")

    def test_trailing_dy_matches_brapi(self):
        dy = fii.trailing_dy(self.divs(), 149.72, ASOF)
        self.assertAlmostEqual(dy["sum_12m"], 3 * 1.17 + 9 * 1.1)
        self.assertAlmostEqual(dy["value"], 13.41 / 149.72)
        self.assertAlmostEqual(dy["value"], HGLG_IND["dividendYield12m"], places=6)  # same method as brapi
        self.assertEqual(dy["basis"], "computed")

    def test_amortization_excluded_and_missing_inputs(self):
        divs = self.divs() + [ev("2026-05-10", 5.0, "AMORTIZAÇÃO")]
        self.assertAlmostEqual(fii.trailing_dy(divs, 149.72, ASOF)["sum_12m"], 13.41)
        self.assertIsNone(fii.trailing_dy(self.divs(), None, ASOF)["value"])
        self.assertIsNone(fii.trailing_dy(self.divs(), 0, ASOF)["value"])
        empty = fii.trailing_dy([], 100.0, ASOF)
        self.assertIsNone(empty["value"])  # no rendimento data: null, never 0%
        self.assertIsNone(empty["sum_12m"])

    def test_pvp(self):
        self.assertAlmostEqual(fii.pvp(149.72, 165.476630173739), 0.9047803, places=6)
        self.assertIsNone(fii.pvp(10, None))
        self.assertIsNone(fii.pvp(10, 0))
        self.assertIsNone(fii.pvp(None, 10))

    def test_consistency(self):
        c = fii.consistency(self.divs(), ASOF)
        self.assertEqual((c["months_paid"], c["months_considered"], c["ratio"]), (12, 12, 1.0))
        self.assertAlmostEqual(c["avg"], 13.41 / 12)
        self.assertAlmostEqual(c["min"], 1.1)
        self.assertGreater(c["stdev"], 0)
        # a gap counts as a zero month; months before the first record are outside the history
        gap = [ev("2026-09-30", 1.0), ev("2026-07-31", 1.0), ev("2026-06-30", 1.0)]
        g = fii.consistency(gap, ASOF)
        self.assertEqual((g["months_paid"], g["months_considered"]), (3, 4))
        self.assertAlmostEqual(g["ratio"], 3 / 12)
        self.assertAlmostEqual(g["avg"], 0.75)
        self.assertAlmostEqual(g["stdev"], 0.4330127, places=6)  # population stdev of [1, 1, 0, 1]
        self.assertTrue(g["partial"])
        none = fii.consistency([], ASOF)
        for k in ("months_paid", "ratio", "avg", "stdev", "cv"):
            self.assertIsNone(none[k], k)

    def test_chart_months(self):
        rows = fii.chart_months([ev("2026-08-31", 1.0), ev("2026-08-15", 0.5, "AMORTIZAÇÃO")], ASOF, 4)
        self.assertEqual([r["month"] for r in rows], ["2026-06", "2026-07", "2026-08", "2026-09"])
        self.assertIsNone(rows[0]["rendimento"])        # before the first record
        self.assertEqual(rows[2]["rendimento"], 1.0)
        self.assertEqual(rows[2]["amortizacao"], 0.5)
        self.assertEqual(rows[3]["rendimento"], 0.0)    # after it: a real zero month

    def test_build_marks_basis(self):
        ind = {"fund": brapi_fii.parse_fund(HGLG_IND), "admin": brapi_fii.parse_admin(HGLG_IND)}
        out = fii.build("HGLG11", ind, self.divs(), brapi_fii.parse_properties(HGLG_PROPS),
                        [{"date": "2026-10-26", "close": 150.0}], None, ASOF)
        m = {x["key"]: x for x in out["metrics"]}
        self.assertEqual(m["dy_calc"]["basis"], "computed")
        self.assertAlmostEqual(m["dy_calc"]["value"], 13.41 / 150.0)
        self.assertEqual(m["p_vp"]["basis"], "provided")
        self.assertAlmostEqual(m["p_vp_calc"]["value"], 150.0 / 165.476630173739)
        self.assertAlmostEqual(m["vacancy"]["value"], 0.024133196979528197)
        self.assertIsNone(out["peers"])
        nodiv = fii.build("HGLG11", ind, None, None, [], None, ASOF)
        n = {x["key"]: x for x in nodiv["metrics"]}
        for k in ("dy_calc", "avg_12m", "months_paid", "vacancy", "last_income"):
            self.assertIsNone(n[k]["value"], k)
            self.assertIsNone(n[k]["basis"], k)
        self.assertEqual(n["price"]["value"], 149.72)    # falls back to the indicators price


# ------------------------------------------------------------------ peers / screen

def fund(sym, seg="Logística", typ="tijolo", price=100.0, pvp=1.0, dy=0.1, inv=1000):
    return brapi_fii.parse_fund({"symbol": sym, "segmentoAtuacao": seg, "segmentType": typ, "price": price,
                                 "navPerShare": price / pvp if pvp else None, "priceToNav": pvp,
                                 "dividendYield12m": dy, "totalInvestors": inv})


class PeersScreenTest(unittest.TestCase):
    FIIS = [fund("AAAA11", dy=0.09), fund("BBBB11", dy=0.12, pvp=0.8), fund("CCCC11", dy=None, pvp=0.9),
            fund("DDDD11", dy=0.10, pvp=1.1), fund("EEEE11", seg="Shoppings", dy=0.2),
            fund("FFFF11", seg=None, typ="papel", dy=0.13), fund("GGGG11", seg=None, typ="papel", dy=0.11)]

    def test_peers_same_segment_sorted(self):
        p = fii.peers("AAAA11", self.FIIS)
        self.assertEqual(p["segment"], "Logística")
        self.assertEqual([r["symbol"] for r in p["rows"]], ["BBBB11", "DDDD11", "CCCC11"])  # -dy, missing last
        self.assertEqual(p["count"], 3)
        self.assertAlmostEqual(p["median"]["dy_12m"], 0.11)       # peers only, missing skipped
        self.assertAlmostEqual(p["median"]["p_vp"], 0.9)
        asc = fii.peers("AAAA11", self.FIIS, sort="pvp")
        self.assertEqual([r["symbol"] for r in asc["rows"]], ["BBBB11", "CCCC11", "DDDD11"])

    def test_peers_fallback_and_unknown(self):
        p = fii.peers("FFFF11", self.FIIS)
        self.assertEqual((p["by"], p["segment"]), ("segment_type", "papel"))
        self.assertEqual([r["symbol"] for r in p["rows"]], ["GGGG11"])
        self.assertEqual(fii.peers("ZZZZ11", self.FIIS)["rows"], [])

    def test_screen_exclude_and_fail(self):
        r = fii.screen_funds(self.FIIS, "dy > 10% and pvp <= 1")
        self.assertEqual([f["symbol"] for f in r["rows"]], ["BBBB11", "EEEE11", "FFFF11", "GGGG11"])
        self.assertEqual(r["excluded_missing"], 1)               # CCCC11 has no DY
        self.assertEqual(r["coverage"][0], {"criterion": "dy > 10%", "available": 6, "total": 7})
        f = fii.screen_funds(self.FIIS, "not dy > 10%", "fail")
        self.assertNotIn("CCCC11", [x["symbol"] for x in f["rows"]])  # missing never passes via `not`
        with self.assertRaises(ValueError):
            fii.screen_funds(self.FIIS, "roe > 1")
        with self.assertRaises(ValueError):
            fii.screen_funds(self.FIIS, "dy > 1", "maybe")

    def test_fund_list_filters_fixtures(self):
        with mock.patch.object(config, "MODE", "fixtures"), mock.patch.object(net, "get_json") as g:
            r = fii.h_fii_list({"segment": "logística", "expr": "pvp < 1", "sort": "-dy"})
            g.assert_not_called()
        self.assertEqual(r["universe"], 4)
        self.assertTrue(all(x["segment"] == "Logística" for x in r["fiis"]))
        self.assertEqual(r["fiis"][-1]["symbol"], "DEMC11")       # missing DY sorts last
        self.assertTrue(r["fixture"])
        self.assertIn({"name": "Logística", "n": 4}, r["segments"])


# ------------------------------------------------------------------ insiders

class InsiderAggTest(unittest.TestCase):
    def rows(self):
        return brapi_insiders.parse_transactions([TX_BUY, TX_SELL, TX_POSSE,
                                                  {**TX_BUY, "transactionDate": "2026-09-02", "quantity": "10",
                                                   "volume": "400.0"}])

    def test_by_month(self):
        m = {r["month"]: r for r in insiders.by_month(self.rows())}
        self.assertEqual(sorted(m), ["2026-08", "2026-09"])
        self.assertEqual((m["2026-08"]["buys"], m["2026-08"]["sells"]), (0, 1))
        self.assertEqual(m["2026-08"]["net_qty"], -3000)
        self.assertAlmostEqual(m["2026-08"]["net_value"], -127500)
        self.assertEqual((m["2026-09"]["buys"], m["2026-09"]["others"]), (2, 1))
        self.assertEqual(m["2026-09"]["net_qty"], 3000)           # posse is not a trade
        self.assertAlmostEqual(m["2026-09"]["buy_value"], 125112.000000133)

    def test_by_role_and_summary(self):
        roles = {r["role_group"]: r for r in insiders.by_role(self.rows())}
        self.assertEqual(roles["controller"]["buys"], 2)
        self.assertEqual(roles["director"]["sell_qty"], 3000)
        self.assertEqual(roles["statutoryBody"]["others"], 1)
        self.assertEqual(roles["statutoryBody"]["net_value"], 0)
        self.assertEqual(roles["director"]["en"], "Executive officers")
        s = insiders.summary(self.rows())
        self.assertAlmostEqual(s["buy_sell_value_ratio"], 125112.000000133 / 127500)
        self.assertEqual(s["buy_sell_count_ratio"], 2.0)

    def test_missing_is_null_not_zero(self):
        rows = brapi_insiders.parse_transactions([{**TX_BUY, "volume": None}])
        s = insiders.summary(rows)
        self.assertIsNone(s["buy_value"])
        self.assertIsNone(s["net_value"])
        self.assertIsNone(s["buy_sell_value_ratio"])
        self.assertIsNone(s["buy_sell_count_ratio"])               # no sells: ratio undefined
        self.assertEqual(s["sell_qty"], 0)                          # no sell trades: a real zero
        empty = insiders.summary([])
        self.assertEqual((empty["buys"], empty["buy_value"]), (0, 0))

    def test_rejects_foreign_tickers(self):
        # B3 and US (".US", SEC Form 4) are covered; any other market is refused before any fetch
        for sym in ("SAP.DE", "BTC-USD.CRYPTO", "CDI", "ABC"):
            with self.assertRaises(ValueError):
                insiders.insiders(sym)


# ------------------------------------------------------------------ sources (mocked network)

class FiiSourceTest(_Live):
    def test_no_token_error(self):
        with mock.patch.object(config, "BRAPI_TOKEN", ""), mock.patch.object(net, "get_json") as g:
            for fn in (lambda: brapi_fii.indicators("HGLG11"), brapi_fii.fii_list,
                       lambda: brapi_insiders.transactions("PETR4")):
                with self.assertRaises(brapi_pro.TokenMissing) as cm:
                    fn()
                self.assertEqual(str(cm.exception), brapi_pro.TOKEN_MISSING)
            with self.assertRaises(LookupError):
                fii.h_fii({}, "HGLG11")
            g.assert_not_called()

    def test_fixtures_mode_never_hits_network(self):
        with mock.patch.object(config, "MODE", "fixtures"), mock.patch.object(net, "get_json") as g:
            with self.assertRaises(SourceError):
                brapi_fii.indicators("HGLG11")
            with self.assertRaises(SourceError):
                brapi_insiders.transactions("PETR4")
            with self.assertRaises(LookupError):
                fii.h_fii({}, "HGLG11")                            # only the synthetic funds exist offline
            g.assert_not_called()

    def test_indicators_cache_ttl_stale(self):
        calls = []

        def fake(url, source):
            self.assertEqual(source, brapi_fii.SOURCE)
            calls.append(url)
            return {"fiis": [HGLG_IND]}
        with mock.patch.object(net, "get_json", side_effect=fake), mock.patch.object(brapi_fii, "_now", return_value=1000.0):
            r = brapi_fii.indicators("hglg11")
            brapi_fii.indicators("HGLG11")
        self.assertEqual(len(calls), 1)
        self.assertIn("/v2/fii/indicators?", calls[0])
        self.assertEqual(r["source"], brapi_fii.SOURCE)
        self.assertTrue(r["ingested_at"])
        row = store.one("SELECT source, ingested_at FROM brapi_fii_data WHERE symbol='HGLG11' AND kind='indicators'")
        self.assertEqual(row["source"], brapi_fii.SOURCE)
        with mock.patch.object(net, "get_json", side_effect=SourceError("x", "HTTP 500", 500)), \
                mock.patch.object(brapi_fii, "_now", return_value=1000.0 + brapi_fii.TTL + 1):
            r = brapi_fii.indicators("HGLG11")
        self.assertTrue(r["stale"])
        self.assertEqual(r["fund"]["p_vp"], 0.9047803)
        with mock.patch.object(net, "get_json", return_value={"fiis": []}):
            with self.assertRaises(LookupError):
                brapi_fii.indicators("NADA11")

    def test_list_paginates(self):
        pages = [{"fiis": [HGLG_IND], "pagination": {"hasNextPage": True}},
                 {"fiis": [{**HGLG_IND, "symbol": "KNRI11"}], "pagination": {"hasNextPage": False}}]
        with mock.patch.object(net, "get_json", side_effect=pages) as g:
            lst = brapi_fii.fii_list()
            brapi_fii.fii_list()
        self.assertEqual(g.call_count, 2)
        self.assertEqual([f["symbol"] for f in lst["fiis"]], ["HGLG11", "KNRI11"])
        self.assertIsNone(lst["fiis"][0]["equity"])               # list keeps only list fields

    def test_detail_end_to_end(self):
        def fake(url, source):
            if "/fii/indicators" in url:
                return {"fiis": [HGLG_IND]}
            if "/fii/dividends" in url:
                self.assertIn("startDate=", url)
                return {"dividends": HGLG_DIVS}
            if "/fii/properties" in url or "/fii/historical" in url:
                raise SourceError(source, "HTTP 500", 500)
            if "/fii/list" in url:
                return {"fiis": [HGLG_IND, {**HGLG_IND, "symbol": "KNRI11", "dividendYield12m": 0.088}],
                        "pagination": {"hasNextPage": False}}
            raise AssertionError(url)
        with mock.patch.object(net, "get_json", side_effect=fake), \
                mock.patch.object(brapi, "history", side_effect=LookupError("range 1y exige token")):
            d = fii.detail("HGLG11", asof=ASOF)
        m = {x["key"]: x for x in d["metrics"]}
        self.assertAlmostEqual(m["dy_calc"]["value"], HGLG_IND["dividendYield12m"], places=6)
        self.assertEqual(d["price"]["from"], "indicators")
        self.assertIsNone(d["properties"])
        self.assertTrue(any(e.startswith("imóveis") for e in d["errors"]))
        self.assertTrue(any(e.startswith("cotações") for e in d["errors"]))
        self.assertEqual([r["symbol"] for r in d["peers"]["rows"]], ["KNRI11"])
        self.assertEqual(d["consistency"]["months_paid"], 12)
        self.assertEqual(d["source"], brapi_fii.SOURCE)
        self.assertTrue(d["ingested_at"])
        with self.assertRaises(ValueError):
            fii.detail("PETR4")


class InsiderSourceTest(_Live):
    def test_paging_cache_and_truncation(self):
        seen = []

        def fake(url, source):
            seen.append(url)
            self.assertIn("/v2/stocks/insider-transactions?", url)
            page = int(url.split("page=")[1].split("&")[0])
            return insider_payload([{**TX_BUY, "id": f"p{page}"}], total=5, has_more=True, page=page)
        with mock.patch.object(net, "get_json", side_effect=fake), \
                mock.patch.object(brapi_insiders, "MAX_PAGES", 3), \
                mock.patch.object(brapi_insiders, "_now", return_value=1000.0):
            r = brapi_insiders.transactions("ITUB4", 12, today=ASOF)
            brapi_insiders.transactions("ITUB4", 12, today=ASOF)
        self.assertEqual(len(seen), 3)
        self.assertEqual(len(r["transactions"]), 3)
        self.assertTrue(r["truncated"])
        self.assertEqual(r["company"], "ITAU UNIBANCO HOLDING S.A.")
        self.assertEqual(r["source"], brapi_insiders.SOURCE)
        self.assertEqual((r["start"], r["end"]), ("2025-10-27", "2026-10-27"))
        with mock.patch.object(net, "get_json", side_effect=SourceError("x", "HTTP 503", 503)), \
                mock.patch.object(brapi_insiders, "_now", return_value=1000.0 + brapi_insiders.TTL + 1):
            stale = brapi_insiders.transactions("ITUB4", 12, today=ASOF)
        self.assertTrue(stale["stale"])

    def test_window_floor(self):
        self.assertEqual(brapi_insiders.window(200, ASOF)[0], brapi_insiders.HISTORY_START)

    def test_route_end_to_end(self):
        with mock.patch.object(net, "get_json", return_value=insider_payload([TX_BUY, TX_SELL, TX_POSSE])):
            r = insiders.h_insiders({"months": "6"}, "itub4")
        self.assertEqual(r["months"], 6)
        self.assertEqual(r["summary"]["buys"], 1)
        self.assertEqual(len(r["by_month"]), 2)
        self.assertFalse(r["fixture"])


# ------------------------------------------------------------------ fixtures + routes

class FixtureRoutesTest(unittest.TestCase):
    def test_demo11_offline_deterministic(self):
        with mock.patch.object(config, "MODE", "fixtures"), mock.patch.object(net, "get_json") as g:
            a = fii.h_fii({}, "DEMO11")
            b = fii.h_fii({}, "demo11")
            g.assert_not_called()
        self.assertEqual(a["metrics"], b["metrics"])
        self.assertTrue(a["fixture"])
        self.assertEqual(a["source"], fixtures.SOURCE)
        self.assertEqual(a["consistency"]["months_paid"], 11)     # one skipped month in the synthetic series
        self.assertTrue(a["peers"]["rows"])
        self.assertIsNotNone(a["properties"]["vacancy_rate"])

    def test_demo3_insiders_offline(self):
        with mock.patch.object(config, "MODE", "live"), mock.patch.object(net, "get_json") as g:
            r = insiders.h_insiders({}, fixtures.TICKER)
            g.assert_not_called()
        self.assertTrue(r["fixture"])
        self.assertGreater(r["summary"]["buys"], 0)
        self.assertTrue(any(t["kind"] == "other" for t in r["transactions"]))
        with mock.patch.object(config, "MODE", "fixtures"):
            with self.assertRaises(LookupError):
                insiders.insiders("PETR4")

    def test_routes(self):
        import re
        pats = dict(fii.ROUTES_GET + insiders.ROUTES_GET)
        self.assertIn(r"^/api/fii/([A-Za-z0-9]+)$", pats)
        self.assertIn(r"^/api/fii-list$", pats)
        self.assertIn(r"^/api/insiders/([A-Za-z0-9.\-]+)$", pats)
        self.assertTrue(re.match(r"^/api/insiders/([A-Za-z0-9.\-]+)$", "/api/insiders/BRK-B.US"))
        self.assertIsNone(re.match(r"^/api/fii/([A-Za-z0-9]+)$", "/api/fii-list"))



# ------------------------------------------------------------------ FII history / portfolio / informes
# Sanitized, trimmed copies of live /fii/historical, /indicators/history, /portfolio(+history),
# /properties/history, /reports, /annual-reports and /financials responses (HGLG11, MXRF11).

HIST = {"symbol": "HGLG11", "historicalDataPrice": [
    {"date": 1793070000, "open": 151.8, "high": 152.49, "low": 148.47, "close": 149.72, "volume": 185319, "adjustedClose": 149.72},
    {"date": 1792983600, "open": 151.52, "high": 151.8, "low": 146.73, "close": 151.7, "volume": 271257, "adjustedClose": 151.7}]}
IND_HIST = [
    {"symbol": "HGLG11", "referenceDate": "2026-09-01 00:00:00+00", "price": 145.83751, "navPerShare": 165.47662,
     "priceToNav": 0.8813179, "dividendYield12m": 0.09099168, "dividendYield1m": 0.008022628, "monthlyReturn": 0.004191,
     "totalInvestors": 613837, "sharesOutstanding": 45601712, "equity": 7546018000, "totalAssets": 8835656000},
    {"symbol": "HGLG11", "referenceDate": "2026-08-01 00:00:00+00", "price": 145.09648, "navPerShare": 166.08917,
     "priceToNav": 0.8736059, "dividendYield12m": 0.09097395, "dividendYield1m": 0.0075811627, "monthlyReturn": 0.004974,
     "totalInvestors": 608345, "sharesOutstanding": 45582812, "equity": 7570812000, "totalAssets": 8853705000}]
PORT_MXRF = {"symbol": "MXRF11", "cnpj": "97521225000125", "referenceDate": "2026-06-30", "version": 1,
             "summary": {"totalItems": 120, "declaredValue": 4180632321.830001,
                         "properties": {"count": 2, "totalArea": 473.52, "vacancyRate": None},
                         "financialAssets": {"count": 118, "declaredValue": 4180632321.830001},
                         "lands": {"count": 0, "totalArea": None}, "rights": {"count": 0, "declaredValue": None}},
             "allocations": [{"assetClass": "cri", "count": 82, "value": 3082647408.2300005},
                             {"assetClass": "fii", "count": 23, "value": 668137957.5999999},
                             {"assetClass": "real_estate", "count": 2, "value": None}],
             "financialAssets": [{"assetClass": "cri", "name": "BARI SECURITIZADORA S.A.", "issuer": "BARI SECURITIZADORA S.A.",
                                  "issuerCnpj": "10608405000160", "quantity": 12001, "value": 8087907.5, "issue": "0",
                                  "series": "0", "ticker": None, "maturityDate": None, "confidential": False}],
             "fundHoldings": [{"assetClass": "fii", "name": "ALIANZA CREDITO IMOBILIARIO FII", "quantity": 497470,
                               "value": 3706151.5, "maturityDate": None, "confidential": False}],
             "lands": [], "rights": []}
# /api/v2/fii/portfolio for FATN11 (2026-06-30): two of its 142 buildings kept as returned, plus a
# synthetic confidential "for sale" row with only soldRate (no live example of those fields yet).
_NO_EXTRA = {"leasedRate": None, "soldRate": None, "constructionProgressActual": None,
             "constructionProgressExpected": None, "constructionCostActual": None,
             "constructionCostExpected": None, "investedShare": None}
PORT_FATN = {"symbol": "FATN11", "cnpj": "30567216000102", "referenceDate": "2026-06-30", "version": 1,
             "summary": {"totalItems": 145, "declaredValue": 47758842,
                         "properties": {"count": 142, "totalArea": 45242.167006, "vacancyRate": 0.13300386455444013,
                                        "averageVacancyRate": 0.035056492802971684, "propertiesWithVacancy": 142},
                         "financialAssets": {"count": 3, "declaredValue": 47758842},
                         "lands": {"count": 0, "totalArea": None}, "rights": {"count": 0, "declaredValue": None}},
             "allocations": [{"assetClass": "fii", "count": 2, "value": 39038632},
                             {"assetClass": "fund_share", "count": 1, "value": 8720210},
                             {"assetClass": "real_estate", "count": 142, "value": None}],
             "properties": [
                 {"name": "ED. LED CORPORATE", "identifier": "731594e4961f35cdd56447a9ffca7984",
                  "address": "Rua Robert Bush, 45,67 e 235", "propertyClass": "Imóveis para renda acabados",
                  "area": 1965.07, "unitCount": 2, "vacancyRate": 0, "delinquencyRate": 0, "revenueShare": 0.034903,
                  **_NO_EXTRA, "confidential": False},
                 {"name": "Brasilinterpart", "identifier": "624c09beac076b211dfe9f7138f8c206",
                  "address": "Avenida das Nações Unidas, 11.633", "propertyClass": "Imóveis para renda acabados",
                  "area": 886.88, "unitCount": 4, "vacancyRate": 0.373626373626374, "delinquencyRate": 0,
                  "revenueShare": 0.018629, **_NO_EXTRA, "confidential": False},
                 {"name": None, "identifier": None, "address": None, "propertyClass": "Imóveis para venda acabados",
                  "area": None, "unitCount": None, "vacancyRate": None, "delinquencyRate": None, "revenueShare": None,
                  **_NO_EXTRA, "soldRate": 0.5, "confidential": True}],
             "financialAssets": [{"assetClass": "fund_share", "name": "Aplicação Trust DI Banco Itaú",
                                  "issuer": "Aplicação Trust DI Banco Itaú", "issuerCnpj": "60701190000104",
                                  "quantity": 18205.623, "value": 8720210, "issue": None, "series": None, "ticker": None,
                                  "maturityDate": None, "confidential": False}],
             "fundHoldings": [{"assetClass": "fii", "name": "OXIGÊNIO 2 FII DE RESPONSABILIDADE LTDA",
                               "issuer": "OXIGÊNIO 2 FII DE RESPONSABILIDADE LTDA", "issuerCnpj": None,
                               "quantity": 144275, "value": 26503524, "maturityDate": None, "confidential": False}],
             "lands": [], "rights": []}
PORT_HIST = [
    {"symbol": "HGLG11", "referenceDate": "2026-06-30", "version": 1, "summary": {"declaredValue": 1252195638.68},
     "allocations": [{"assetClass": "fii", "count": 8, "value": 200503834},
                     {"assetClass": "real_estate_company", "count": 11, "value": 1051691804.6800001},
                     {"assetClass": "real_estate", "count": 37, "value": None}]},
    {"symbol": "HGLG11", "referenceDate": "2026-03-31", "version": 2, "summary": {"declaredValue": 1256045042.52},
     "allocations": [{"assetClass": "cri", "count": 1, "value": 106876.54}, {"assetClass": "fii", "count": 8, "value": 232510079.3},
                     {"assetClass": "real_estate_company", "count": 11, "value": 1023428086.6800001},
                     {"assetClass": "real_estate", "count": 37, "value": None}]},
    {"symbol": "HGLG11", "referenceDate": "2026-03-31", "version": 1, "summary": {"declaredValue": 1.0}, "allocations": []}]
PROP_HIST = [
    {"symbol": "HGLG11", "referenceDate": "2026-06-30", "version": 1,
     "summary": {"count": 37, "totalArea": 2066028.3, "vacancyRate": 0.024133196979528197, "averageVacancyRate": 0.0282}},
    {"symbol": "HGLG11", "referenceDate": "2026-03-31", "version": 2,
     "summary": {"count": 37, "totalArea": 2066028.3, "vacancyRate": 0.03278470042553927, "averageVacancyRate": 0.0379}}]
REPORT = {"symbol": "HGLG11", "name": None, "cnpj": "11728688000147", "referenceDate": "2026-09-01 00:00:00+00", "version": 1,
          "totalAssets": 8835655334.84, "equity": 7546017797.39, "sharesOutstanding": 45601713, "navPerShare": 165.476630173739,
          "adminFeeRate": 0.000446, "monthlyReturn": 0.004191, "monthlyPatrimonialReturn": -0.002861,
          "monthlyDividendYield": 0.007052, "amortizationRate": 0, "totalInvestors": 613837, "cash": 200,
          "liquidityNeeds": 24170713.42, "governmentBonds": 0, "privateBonds": 0, "fixedIncomeFunds": 24170513.42,
          "totalInvested": 8291806411.18, "realEstateAssets": 7060419052.28, "realEstateCompanyShares": 1051691815.4,
          "realEstateCompanyUnits": 0, "cri": 31378145.83, "lci": 0, "fiiHoldings": 148317397.67,
          "receivables": 519678210.24, "rentalReceivables": 58780435.7, "otherReceivables": 430989099.58,
          "distributionsPayable": 53364083.37, "adminFeesPayable": 3367664.8, "realEstateObligations": 4252256.05,
          "totalLiabilities": 1289637537.45}
ANNUAL = {"symbol": "HGLG11", "cnpj": "11728688000147", "year": 2025, "referenceDate": "2025-12-01T00:00:00.000Z",
          "includeSections": {"risk": True, "admin": True, "governance": True, "properties": False},
          "fields": {"Versao": "1", "Chance_Perda": "REMOTA", "Data_Referencia": "2025-12-01"}}
FINANCIALS = [
    {"symbol": "HGLG11", "cnpj": "11728688000147", "year": 2024, "referenceDate": "2024-12-31T00:00:00.000Z",
     "documentType": "DFIN", "fields": {"Versao": "1", "Data_Entrega": "2025-03-27",
                                        "Link_Download": "https://fnet.bmfbovespa.com.br/fnet/publico/downloadDocumento?id=866682",
                                        "Parecer_Auditor": "Sem ressalva e com ênfase", "Tipo_Fundo_Classe": "CLASSES - FII"}},
    {"symbol": "HGLG11", "cnpj": "11728688000147", "year": 2025, "referenceDate": "2025-12-31T00:00:00.000Z",
     "documentType": "DFIN", "fields": {"Versao": "1", "Data_Entrega": "2026-03-31", "Link_Download": "",
                                        "Parecer_Auditor": "Sem ressalva e sem ênfase"}}]


class FiiSectionParserTest(unittest.TestCase):
    def test_historical(self):
        bars = brapi_fii.parse_historical(HIST)
        self.assertEqual([b["date"] for b in bars], ["2026-10-26", "2026-10-27"])  # oldest first, 03:00Z = local day
        self.assertEqual(bars[-1]["adj_close"], 149.72)
        self.assertEqual(brapi_fii.parse_historical(None), [])

    def test_indicators_history(self):
        rows = brapi_fii.parse_indicators_history(IND_HIST)
        self.assertEqual([r["date"] for r in rows], ["2026-08-01", "2026-09-01"])
        self.assertAlmostEqual(rows[-1]["p_vp"], 0.8813179)
        self.assertAlmostEqual(rows[-1]["dy_12m"], 0.09099168)

    def test_portfolio(self):
        p = brapi_fii.parse_portfolio(PORT_MXRF)
        self.assertEqual(p["reference_date"], "2026-06-30")
        self.assertEqual(p["summary"]["financial_assets"], 118)
        self.assertIsNone(p["summary"]["vacancy_rate"])
        self.assertIsNone(p["summary"]["rights_value"])
        self.assertEqual(p["financial_assets"][0]["issuer"], "BARI SECURITIZADORA S.A.")
        self.assertEqual(p["fund_holdings"][0]["value"], 3706151.5)
        self.assertIsNone(p["allocations"][2]["value"])            # buildings are not priced in this report
        self.assertEqual(p["properties"], [])                      # payload without a building list
        self.assertIsNone(brapi_fii.parse_portfolio(None))

    def test_portfolio_keeps_buildings(self):
        p = brapi_fii.parse_portfolio(PORT_FATN)
        self.assertEqual(p["summary"]["properties"], 142)
        self.assertAlmostEqual(p["summary"]["properties_area"], 45242.167006)
        self.assertAlmostEqual(p["summary"]["vacancy_rate"], 0.13300386455444013)
        self.assertEqual(len(p["properties"]), 3)
        led, bip, conf = p["properties"]
        self.assertEqual((led["name"], led["address"], led["class"]),
                         ("ED. LED CORPORATE", "Rua Robert Bush, 45,67 e 235", "Imóveis para renda acabados"))
        self.assertEqual((led["area"], led["units"], led["revenue_share"]), (1965.07, 2, 0.034903))
        self.assertEqual(led["vacancy_rate"], 0)                    # provided zero stays zero
        self.assertIsNone(led["leased_rate"])                       # absent stays null
        self.assertIsNone(led["construction_cost"])
        self.assertAlmostEqual(bip["vacancy_rate"], 0.373626373626374)
        self.assertEqual((conf["name"], conf["area"], conf["sold_rate"], conf["confidential"]), (None, None, 0.5, True))
        # Same building parser as /fii/properties.
        self.assertEqual(brapi_fii.parse_properties({"properties": PORT_FATN["properties"]})["properties"],
                         p["properties"])
        # Holdings are unchanged by the building list.
        self.assertEqual([h["value"] for h in p["financial_assets"] + p["fund_holdings"]], [8720210, 26503524])

    def test_histories_keep_latest_version(self):
        ph = brapi_fii.parse_portfolio_history(PORT_HIST)
        self.assertEqual([r["reference_date"] for r in ph], ["2026-03-31", "2026-06-30"])
        self.assertEqual(ph[0]["version"], 2)                       # v2 wins over v1 for the same quarter
        self.assertEqual(ph[0]["summary"]["declared_value"], 1256045042.52)
        vac = brapi_fii.parse_properties_history(PROP_HIST)
        self.assertEqual([round(r["vacancy_rate"], 4) for r in vac], [0.0328, 0.0241])

    def test_reports_annual_financials(self):
        r = brapi_fii.parse_reports([REPORT])[0]
        self.assertEqual(r["reference_date"], "2026-09-01")
        self.assertEqual(r["real_estate"], 7060419052.28)
        self.assertEqual(r["government_bonds"], 0)                 # provided zero stays zero
        self.assertEqual(r["admin_fee_rate"], 0.000446)
        a = brapi_fii.parse_annual_reports([ANNUAL])[0]
        self.assertEqual(a["sections"], ["admin", "governance", "risk"])
        self.assertEqual(a["fields"]["Chance_Perda"], "REMOTA")
        self.assertEqual(a["links"], [])
        f = brapi_fii.parse_financials(FINANCIALS)
        self.assertEqual([x["year"] for x in f], [2025, 2024])       # newest first
        self.assertIsNone(f[0]["link"])                              # empty link -> null
        self.assertTrue(f[1]["link"].startswith("https://fnet.bmfbovespa.com.br/"))
        self.assertEqual(f[1]["delivered"], "2025-03-27")
        self.assertEqual(f[1]["links"][0]["label"], "Link_Download")


class FiiSectionMathTest(unittest.TestCase):
    def test_series_stats_and_cagr(self):
        rows = [{"date": "2024-01-01", "p_vp": 1.0}, {"date": "2024-06-01", "p_vp": None},
                {"date": "2025-01-01", "p_vp": 0.8}, {"date": "2026-01-01", "p_vp": 0.9}]
        s = fii.series_stats(rows, "p_vp")
        self.assertEqual((s["n"], s["min"], s["max"], s["last"]), (3, 0.8, 1.0, 0.9))
        self.assertAlmostEqual(s["mean"], 0.9)
        self.assertAlmostEqual(s["percentile"], 2 / 3)
        self.assertAlmostEqual(s["change"], -0.1)
        self.assertIsNone(fii.series_stats([], "p_vp")["mean"])
        self.assertAlmostEqual(fii.cagr(100, 121, "2024-01-01", "2026-01-01"), 0.1, places=3)
        self.assertIsNone(fii.cagr(100, 101, "2026-01-01", "2026-06-01"))   # < 1 year
        self.assertIsNone(fii.cagr(None, 101, "2024-01-01", "2026-01-01"))

    def test_price_returns(self):
        bars = [{"date": "2025-10-01", "close": 100.0, "adj_close": 90.0},
                {"date": "2025-10-28", "close": 100.0, "adj_close": 92.0},
                {"date": "2026-10-27", "close": 105.0, "adj_close": 105.0}]
        r = fii.price_returns(bars)
        self.assertEqual(r["from"], "2025-10-28")                    # first bar inside the 365-day window
        self.assertAlmostEqual(r["price_return"], 0.05)
        self.assertAlmostEqual(r["total_return"], 105 / 92 - 1)
        no_adj = fii.price_returns([{**b, "adj_close": None} for b in bars])
        self.assertIsNone(no_adj["total_return"])
        self.assertIsNone(fii.price_returns(bars[:1])["price_return"])
        self.assertEqual(r["total_basis"], "adjustedClose brapi")

    def test_total_return_reinvests_rendimentos(self):
        bars = [{"date": "2025-11-03", "close": 100.0, "adj_close": 100.0},
                {"date": "2025-12-01", "close": 100.0, "adj_close": 100.0},
                {"date": "2025-12-02", "close": 98.0, "adj_close": 100.0},   # ex-day after data-com 12-01
                {"date": "2026-06-01", "close": 100.0, "adj_close": 100.0},
                {"date": "2026-06-02", "close": 99.0, "adj_close": 100.0},   # ex-day after data-com 06-01
                {"date": "2026-10-27", "close": 100.0, "adj_close": 100.0}]
        divs = [{"ex_date": "2025-12-01", "rate": 1.0, "label": "RENDIMENTO"},
                {"ex_date": "2026-06-01", "rate": 0.99, "label": "AMORTIZAÇÃO"},
                {"ex_date": "2024-12-01", "rate": 5.0, "label": "RENDIMENTO"}]   # outside the window
        r = fii.price_returns(bars, dividends=divs)
        shares = (1 + 1.0 / 98.0) * (1 + 0.99 / 99.0)
        self.assertAlmostEqual(r["price_return"], 0.0)
        self.assertAlmostEqual(r["total_return"], shares - 1)
        self.assertEqual(r["events"], 2)
        self.assertEqual(r["total_basis"], "rendimentos reinvestidos (calculado)")
        # An empty dividend list is still in-house: total return equals price return.
        self.assertAlmostEqual(fii.price_returns(bars, dividends=[])["total_return"], 0.0)

    def test_history_view_total_return_exceeds_price_return(self):
        r = fii.history_view("DEMO11")
        self.assertEqual(r["returns"]["total_basis"], "rendimentos reinvestidos (calculado)")
        self.assertGreater(r["returns"]["total_return"], r["returns"]["price_return"])

    def test_allocation_and_concentration(self):
        p = brapi_fii.parse_portfolio(PORT_MXRF)
        a = fii.allocation_shares(p["allocations"])
        self.assertEqual(a["unpriced"], ["real_estate"])
        self.assertAlmostEqual(a["rows"][0]["share"], 3082647408.2300005 / (3082647408.2300005 + 668137957.5999999))
        self.assertIsNone(a["rows"][-1]["share"])                   # unpriced class: null, not 0%
        c = fii.concentration(p["financial_assets"] + p["fund_holdings"], p["summary"]["declared_value"], n=1)
        self.assertAlmostEqual(c["top_share"], 8087907.5 / 4180632321.830001)
        self.assertIsNone(fii.concentration([{"value": 1.0}], None)["top_share"])
        m = fii.allocation_matrix(brapi_fii.parse_portfolio_history(PORT_HIST))
        self.assertEqual(m["classes"], ["cri", "fii", "real_estate", "real_estate_company"])
        self.assertIsNone(m["rows"][1]["values"]["cri"])            # class absent that quarter
        self.assertIsNone(m["rows"][1]["values"]["real_estate"])

    def test_report_ratios_breakdown(self):
        r = brapi_fii.parse_reports([REPORT])[0]
        x = fii.report_ratios(r)
        self.assertAlmostEqual(x["leverage"], 1289637537.45 / 8835655334.84)
        self.assertAlmostEqual(x["liquid_share"], (200 + 24170513.42) / 8835655334.84)
        b = {ln["key"]: ln for ln in fii.breakdown(r, fii.ASSET_LINES, "total_assets")}
        self.assertAlmostEqual(b["real_estate"]["share"], 7060419052.28 / 8835655334.84)
        none = fii.report_ratios({k: None for k in brapi_fii.REPORT_FIELDS})
        self.assertIsNone(none["leverage"])
        self.assertIsNone(none["liquid_share"])


class FiiSectionRoutesTest(_Live):
    def test_sections_live_mocked(self):
        def fake(url, source):
            if "/fii/indicators/history" in url:
                return {"history": IND_HIST}
            if "/fii/properties/history" in url:
                return {"history": PROP_HIST}
            if "/fii/historical" in url:
                return {"fiis": [HIST]}
            if "/fii/dividends" in url:
                return {"dividends": HGLG_DIVS}
            if "/fii/portfolio/history" in url:
                return {"history": PORT_HIST}
            if "/fii/portfolio" in url:
                return {"fiis": [{**PORT_MXRF, "symbol": "HGLG11"}]}
            if "/fii/reports" in url:
                return {"reports": [REPORT]}
            if "/fii/annual-reports" in url:
                raise SourceError(source, "HTTP 500", 500)
            if "/fii/financials" in url:
                return {"financials": FINANCIALS}
            raise AssertionError(url)
        with mock.patch.object(net, "get_json", side_effect=fake):
            h = fii.h_fii_history({}, "hglg11")
            p = fii.h_fii_portfolio({}, "HGLG11")
            r = fii.h_fii_reports({}, "HGLG11")
        self.assertEqual(h["stats"]["p_vp"]["last"], 0.8813179)
        self.assertEqual(len(h["vacancy"]), 2)
        self.assertAlmostEqual(h["returns"]["price_return"], 149.72 / 151.7 - 1)
        self.assertEqual(h["source"], brapi_fii.SOURCE)
        self.assertTrue(h["ingested_at"])
        self.assertEqual(p["allocation"]["unpriced"], ["real_estate"])
        self.assertEqual(len(p["matrix"]["rows"]), 2)
        self.assertIsNone(r["annual"])
        self.assertTrue(r["errors"][0].startswith("annual"))
        self.assertAlmostEqual(r["monthly"][0]["leverage"], 1289637537.45 / 8835655334.84)
        self.assertEqual(r["latest"]["reference_date"], "2026-09-01")
        self.assertEqual(len(r["financials"]), 2)

    def test_portfolio_route_lists_buildings(self):
        def fake(url, source):
            if "/fii/portfolio/history" in url:
                return {"history": []}
            if "/fii/portfolio" in url:
                return {"fiis": [PORT_FATN]}
            raise AssertionError(url)
        with mock.patch.object(net, "get_json", side_effect=fake):
            p = fii.h_fii_portfolio({}, "fatn11")
        self.assertEqual(len(p["portfolio"]["properties"]), 3)
        self.assertEqual(p["allocation"]["unpriced"], ["real_estate"])
        self.assertAlmostEqual(p["concentration"]["top_value"], 8720210 + 26503524)   # buildings carry no value
        # A cached raw payload (stored before this parser change too) is re-parsed with the buildings.
        with mock.patch.object(net, "get_json", side_effect=AssertionError("cache hit expected")):
            again = fii.h_fii_portfolio({}, "FATN11")
        self.assertEqual(again["portfolio"]["properties"], p["portfolio"]["properties"])

    def test_sections_no_token_and_fixtures(self):
        with mock.patch.object(config, "BRAPI_TOKEN", ""), mock.patch.object(net, "get_json") as g:
            with self.assertRaises(brapi_pro.TokenMissing):
                fii.h_fii_history({}, "HGLG11")
            g.assert_not_called()
        with mock.patch.object(config, "MODE", "fixtures"), mock.patch.object(net, "get_json") as g:
            h = fii.h_fii_history({}, "DEMO11")
            p = fii.h_fii_portfolio({}, "DEMO11")
            r = fii.h_fii_reports({}, "DEMO11")
            r2 = fii.h_fii_reports({}, "DEMO11")
            g.assert_not_called()
        self.assertTrue(h["fixture"] and p["fixture"] and r["fixture"])
        self.assertEqual(len(h["indicators"]), 36)
        self.assertEqual(p["allocation"]["unpriced"], ["real_estate"])
        props = p["portfolio"]["properties"]
        self.assertEqual(len(props), p["portfolio"]["summary"]["properties"])
        self.assertEqual(props, brapi_fii.fixture_properties("DEMO11")["properties"])   # CART and RES agree
        obra = next(x for x in props if x["construction_progress"] is not None)
        self.assertIsNone(obra["vacancy_rate"])
        self.assertEqual(r["monthly"], r2["monthly"])                 # deterministic
        with self.assertRaises(ValueError):
            fii.h_fii_history({}, "PETR4")

    def test_section_routes(self):
        import re
        pats = dict(fii.ROUTES_GET)
        for suffix in ("history", "portfolio", "reports"):
            pat = rf"^/api/fii/([A-Za-z0-9]+)/{suffix}$"
            self.assertIn(pat, pats)
            self.assertEqual(re.match(pat, f"/api/fii/HGLG11/{suffix}").group(1), "HGLG11")
        self.assertIsNone(re.match(r"^/api/fii/([A-Za-z0-9]+)$", "/api/fii/HGLG11/history"))

if __name__ == "__main__":
    unittest.main()
