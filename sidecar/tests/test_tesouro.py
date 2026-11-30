"""Tesouro Direto (brapi Pro) source, VNA engine and engine-vs-Tesouro comparison.

No network: brapi, SIDRA, BCB and ANBIMA are mocked. Reference values come from
outside the code under test:
  * STN "Metodologia de Cálculo dos Títulos Públicos Federais" worked examples
    (liquidação 21/05/2008): LTN 753,315323; NTN-F 903,075616; NTN-B VNA
    1.726,926459 -> 1.728,461136, cotação 97,0813; LFT VNA 3.449,694215 ->
    3.451,215345, cotação 100,1158.
  * ANBIMA VNA page for 26/10/2026: NTN-B 4.769,669213 (IPCA proj. 0,21%),
    LFT 20.160,063214.
  * A brapi /api/v2/treasury/list response recorded 2026-10-27 (subset; only the
    long rateInfo descriptions were shortened).
  * IBGE IPCA index numbers: jun/2000 1614.62, abr/2008 2788.33,
    ago/2026 7633.23, set/2026 7695.82.
"""

from _isolation import TMP as _TMP  # noqa: F401

import unittest
from datetime import date, timedelta
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal, localcontext
from unittest import mock

from personalbb_worker import bonds, config, store, tesouro
from personalbb_worker.calendar_br import business_days, is_business_day
from personalbb_worker.net import SourceError
from personalbb_worker.sources import brapi_pro, brapi_tesouro

_D = "…"
RECORDED = [  # brapi GET /api/v2/treasury/list, baseDate 2026-10-26 (subset)
    {"symbol": "tesouro-prefixado-01012027", "bondType": "Tesouro Prefixado", "indexer": "prefixado", "couponType": "zero", "maturityDate": "2027-01-01", "durationDays": 67, "baseDate": "2026-10-26", "buyRate": 13.61, "sellRate": 13.73, "buyPrice": 977.47, "sellPrice": 976.78, "basePrice": 976.78, "rateInfo": {"rateType": "nominalAnnualRate", "rateUnit": "% a.a.", "description": _D}},
    {"symbol": "tesouro-prefixado-com-juros-semestrais-01012029", "bondType": "Tesouro Prefixado com Juros Semestrais", "indexer": "prefixado", "couponType": "semestral", "maturityDate": "2029-01-01", "durationDays": 798, "baseDate": "2026-10-26", "buyRate": 15.23, "sellRate": 15.35, "buyPrice": 944.16, "sellPrice": 941.74, "basePrice": 941.74, "rateInfo": {"rateType": "nominalAnnualRate", "rateUnit": "% a.a.", "description": _D}},
    {"symbol": "tesouro-ipca-15052029", "bondType": "Tesouro IPCA+", "indexer": "ipca", "couponType": "zero", "maturityDate": "2029-05-15", "durationDays": 932, "baseDate": "2026-10-26", "buyRate": 8.16, "sellRate": 8.28, "buyPrice": 3914.66, "sellPrice": 3902.24, "basePrice": 3902.24, "rateInfo": {"rateType": "realAnnualRateOverIpca", "rateUnit": "% a.a.", "description": _D}},
    {"symbol": "tesouro-educa-15122030", "bondType": "Tesouro Educa+", "indexer": "ipca", "couponType": "zero", "maturityDate": "2030-12-15", "durationDays": 1511, "baseDate": "2026-10-26", "buyRate": 8, "sellRate": 8.12, "buyPrice": 3403.2, "sellPrice": 3394.5, "basePrice": 3394.5, "rateInfo": {"rateType": "realAnnualRateOverIpca", "rateUnit": "% a.a.", "description": _D}},
    {"symbol": "tesouro-igpm-com-juros-semestrais-01012031", "bondType": "Tesouro IGPM+ com Juros Semestrais", "indexer": "igpm", "couponType": "semestral", "maturityDate": "2031-01-01", "durationDays": 1528, "baseDate": "2026-10-26", "buyRate": 8.15, "sellRate": 8.27, "buyPrice": 7891.44, "sellPrice": 7855.94, "basePrice": 7855.94, "rateInfo": {"rateType": "realAnnualRateOverIgpm", "rateUnit": "% a.a.", "description": _D}},
    {"symbol": "tesouro-selic-01032031", "bondType": "Tesouro Selic", "indexer": "selic", "couponType": "zero", "maturityDate": "2031-03-01", "durationDays": 1587, "baseDate": "2026-10-26", "buyRate": 0.1, "sellRate": 0.11, "buyPrice": 20084.44, "sellPrice": 20065.45, "basePrice": 20065.45, "rateInfo": {"rateType": "spreadOverSelic", "rateUnit": "% a.a.", "description": _D}},
    {"symbol": "tesouro-ipca-com-juros-semestrais-15082032", "bondType": "Tesouro IPCA+ com Juros Semestrais", "indexer": "ipca", "couponType": "semestral", "maturityDate": "2032-08-15", "durationDays": 2120, "baseDate": "2026-10-26", "buyRate": 8.09, "sellRate": 8.21, "buyPrice": 4395.12, "sellPrice": 4369.84, "basePrice": 4369.84, "rateInfo": {"rateType": "realAnnualRateOverIpca", "rateUnit": "% a.a.", "description": _D}},
    {"symbol": "tesouro-renda-aposentadoria-extra-15122049", "bondType": "Tesouro Renda+ Aposentadoria Extra", "indexer": "ipca", "couponType": "zero", "maturityDate": "2049-12-15", "durationDays": 8451, "baseDate": "2026-10-26", "buyRate": 7.82, "sellRate": 7.94, "buyPrice": 1950.93, "sellPrice": 1927.17, "basePrice": 1927.17, "rateInfo": {"rateType": "realAnnualRateOverIpca", "rateUnit": "% a.a.", "description": _D}},
    {"symbol": "tesouro-ipca-15082050", "bondType": "Tesouro IPCA+", "indexer": "ipca", "couponType": "zero", "maturityDate": "2050-08-15", "durationDays": 8694, "baseDate": "2026-10-26", "buyRate": 7.64, "sellRate": 7.76, "buyPrice": 836.24, "sellPrice": 814.2, "basePrice": 814.2, "rateInfo": {"rateType": "realAnnualRateOverIpca", "rateUnit": "% a.a.", "description": _D}},
    {"symbol": "tesouro-ipca-com-juros-semestrais-15082060", "bondType": "Tesouro IPCA+ com Juros Semestrais", "indexer": "ipca", "couponType": "semestral", "maturityDate": "2060-08-15", "durationDays": 12347, "baseDate": "2026-10-26", "buyRate": 7.66, "sellRate": 7.78, "buyPrice": 3914, "sellPrice": 3856.97, "basePrice": 3856.97, "rateInfo": {"rateType": "realAnnualRateOverIpca", "rateUnit": "% a.a.", "description": _D}},
]
ANBIMA_2026_10_26 = {"vna": 4769.669213, "ipca_pct": 0.21, "flag": "P", "valid_from": "2026-10-26",
                     "source": tesouro.ANBIMA_SOURCE, "ingested_at": "2026-10-27T00:00:00+00:00"}
# ANBIMA's published LFT VNA (26/10) and its 1-day Meta Selic (13,75%) projection for D+1.
LFT_VNA = {date(2026, 10, 26): 20160.063214, date(2026, 10, 27): 20170.372511}


def T(x, p):
    return Decimal(str(x)).quantize(Decimal(1).scaleb(-p), rounding=ROUND_DOWN)


def A(x, p):
    return Decimal(str(x)).quantize(Decimal(1).scaleb(-p), rounding=ROUND_HALF_UP)


def put_obs(series, rows):
    conn = store.db()
    conn.executemany("INSERT OR REPLACE INTO macro_obs VALUES (?,?,?,?,?)",
                     [(series, d, v, "TEST", "2026-10-27T00:00:00+00:00") for d, v in rows])
    conn.commit()


def clear_td():
    conn = brapi_tesouro._db()
    for tbl in ("brapi_td_title", "brapi_td_price", "brapi_td_fetch"):
        conn.execute(f"DELETE FROM {tbl}")
    conn.commit()


def no_network(*a, **k):
    raise AssertionError("network access in a test")


# Real IBGE index numbers used by several tests.
put_obs(tesouro.SIDRA_SERIES, [("2000-06-01", 1614.62), ("2008-04-01", 2788.33),
                               ("2026-08-01", 7633.23), ("2026-09-01", 7695.82)])


# ------------------------------------------------------------------ mapping

class MappingTest(unittest.TestCase):
    def test_brapi_names_to_kinds(self):
        cases = {
            ("Tesouro Prefixado", "prefixado", "zero"): "LTN",
            ("Tesouro Prefixado com Juros Semestrais", "prefixado", "semestral"): "NTN-F",
            ("Tesouro Selic", "selic", "zero"): "LFT",
            ("Tesouro IPCA+", "ipca", "zero"): "NTN-B-P",
            ("Tesouro IPCA+ com Juros Semestrais", "ipca", "semestral"): "NTN-B",
            ("Tesouro IGPM+ com Juros Semestrais", "igpm", "semestral"): "NTN-C",
            ("Tesouro Educa+", "ipca", "zero"): "NTN-B1",
            ("Tesouro Renda+ Aposentadoria Extra", "ipca", "zero"): "NTN-B1",
        }
        for (name, idx, cpn), kind in cases.items():
            with self.subTest(name=name):
                self.assertEqual(brapi_tesouro.classify(name, idx, cpn), kind)
                self.assertEqual(brapi_tesouro.classify(name), kind)  # name-only fallback

    def test_symbol_fallback_and_unknown(self):
        self.assertEqual(brapi_tesouro.classify(None, "ipca", "zero", "tesouro-renda-aposentadoria-extra-15122049"), "NTN-B1")
        self.assertIsNone(brapi_tesouro.classify("Algo Novo", None, None))

    def test_normalized_title(self):
        t = brapi_tesouro._title(RECORDED[0])
        self.assertEqual((t["kind"], t["supported"], t["maturity"], t["buy_rate"], t["sell_price"]),
                         ("LTN", True, "2027-01-01", 13.61, 976.78))
        self.assertEqual(t["min_investment"], 9.77)   # 0.01 título × 977,47 (derived, labelled)
        self.assertIn("derivado", t["min_investment_basis"])
        renda = brapi_tesouro._title(RECORDED[7])
        self.assertFalse(renda["supported"])
        self.assertEqual(renda["kind"], "NTN-B1")
        self.assertIsNotNone(renda["unsupported_reason"])


# ------------------------------------------------------------------ bonds.py STN method

class StnWorkedExamplesTest(unittest.TestCase):
    settle = date(2008, 5, 21)

    def test_ltn(self):
        r = bonds.price("LTN", date(2010, 7, 1), 0.1436, self.settle, method="stn")
        self.assertEqual(r["du"], 532)
        self.assertEqual(r["pu"], 753.315323)

    def test_ntnf(self):
        r = bonds.price("NTN-F", date(2014, 1, 1), 0.1366, self.settle, method="stn")
        self.assertEqual([f["du"] for f in r["flows"]], [28, 159, 281, 409, 532, 660, 784, 911, 1036, 1162, 1285, 1415])
        self.assertEqual(r["flows"][0]["pv"], 48.119371611)
        self.assertEqual(r["flows"][-1]["pv"], 511.040083815)
        self.assertEqual(r["pu"], 903.075616)

    def test_ntnb(self):
        r = bonds.price("NTN-B", date(2010, 8, 15), 0.0829, self.settle, vna=1728.461136, method="stn")
        self.assertEqual([f["du"] for f in r["flows"]], [61, 190, 314, 439, 564])
        self.assertEqual([f["cf"] for f in r["flows"]], [2.956301] * 4 + [102.956301])
        self.assertEqual([f["pv"] for f in r["flows"]],
                         [2.8998535976, 2.784005761, 2.6770128972, 2.5733184988, 86.1471473965])
        self.assertEqual(r["quote"], 97.0813)
        self.assertEqual(r["pu"], float(T(Decimal("1728.461136") * Decimal("97.0813") / 100, 6)))

    def test_lft(self):
        r = bonds.price("LFT", date(2014, 3, 7), -0.0002, self.settle, vna=3451.215345, method="stn")
        self.assertEqual(r["du"], 1459)
        self.assertEqual(r["quote"], 100.1158)
        self.assertEqual(r["pu"], 3455.211852)

    def test_simple_method_unchanged(self):
        r = bonds.price("NTN-B", date(2010, 8, 15), 0.0829, self.settle, vna=1728.461136)
        self.assertEqual(r["method"], "simple")
        self.assertAlmostEqual(r["flows"][0]["cf"], 2.9563)

    def test_ntnb_coupon_fix_matches_tesouro_direto(self):
        # Tesouro IPCA+ com Juros Semestrais 2032, compra 26/10/2026 (D+1), published PU 4395,12.
        args = ("NTN-B", date(2032, 8, 15), 0.0809, date(2026, 10, 27), 4770.20719)
        simple, stn = bonds.price(*args)["pu"], bonds.price(*args, method="stn")["pu"]
        self.assertLess(simple, 4395.12)                 # 2.9563 coupon: below a truncated price
        self.assertTrue(0 <= stn - 4395.12 < 0.01)        # 2.956301: published = engine truncated

    def test_unknown_method(self):
        with self.assertRaises(ValueError):
            bonds.price("LTN", date(2027, 1, 1), 0.1, date(2026, 1, 5), method="xyz")

    def test_incremental_du_matches_direct_count(self):
        settle, mat = date(2026, 10, 27), date(2060, 8, 15)
        ds = tuple(bonds.coupon_dates(mat, settle))
        self.assertEqual(bonds._dus(settle, ds), tuple(business_days(settle, d) for d in ds))

    def test_stn_yield_roundtrip(self):
        r = bonds.price("NTN-B", date(2035, 5, 15), 0.0721, date(2026, 6, 1), method="stn")
        y = bonds.yield_from_price("NTN-B", date(2035, 5, 15), r["quote"], date(2026, 6, 1), method="stn")
        self.assertAlmostEqual(y, 0.0721, delta=2e-6)


# ------------------------------------------------------------------ VNA

class ProjectionTest(unittest.TestCase):
    def test_stn_ntnb_example(self):
        self.assertEqual(tesouro.project_ntnb("1726.926459", 0.46, 6, 31), Decimal("1728.461136"))

    def test_anbima_ntnb_du(self):
        self.assertEqual(tesouro.project_ntnb("4766.335112", 0.21, 7, 21), Decimal("4769.669213"))

    def test_stn_lft_example(self):
        self.assertEqual(tesouro.project_lft("3449.694215", 11.75, 1), Decimal("3451.215345"))

    def test_zero_days_is_identity_truncated(self):
        self.assertEqual(tesouro.project_ntnb("1000.1234567", 0.5, 0, 31), Decimal("1000.123456"))
        self.assertEqual(tesouro.project_lft("1000.1234567", 10, 0), Decimal("1000.123456"))


class VnaNtnbTest(unittest.TestCase):
    def test_stn_worked_example_from_index(self):
        r = tesouro.vna_ntnb(date(2008, 5, 21), ipca_proj=0.46)
        self.assertEqual(r["anchor"], {"date": "2008-05-15", "vna": 1726.926459, "ipca_month": "2008-04"})
        self.assertEqual(r["vna"], 1728.461136)
        self.assertEqual((r["pro_rata"]["num"], r["pro_rata"]["den"]), (6, 31))
        self.assertEqual(r["projection"]["kind"], "user")
        self.assertEqual(r["index_source"], tesouro.SIDRA_SOURCE)

    def test_anbima_published_vna_du_basis(self):
        r = tesouro.vna_ntnb(date(2026, 10, 26), basis="du", as_of=date(2026, 10, 26), anbima=ANBIMA_2026_10_26)
        self.assertEqual(r["anchor"]["vna"], 4766.335112)
        self.assertEqual((r["pro_rata"]["num"], r["pro_rata"]["den"]), (7, 21))
        self.assertEqual(r["vna"], 4769.669213)          # ANBIMA VNA page, 26/10/2026
        self.assertEqual(r["projection"]["kind"], "anbima")
        self.assertFalse(r["projection"]["assumption"])

    def test_tesouro_direto_dc_basis(self):
        sell = tesouro.vna_ntnb(date(2026, 10, 26), as_of=date(2026, 10, 26), anbima=ANBIMA_2026_10_26)
        buy = tesouro.vna_ntnb(date(2026, 10, 27), as_of=date(2026, 10, 26), anbima=ANBIMA_2026_10_26)
        self.assertEqual((sell["pro_rata"]["num"], sell["pro_rata"]["den"]), (11, 31))
        self.assertEqual(sell["vna"], 4769.884397)
        self.assertEqual(buy["vna"], 4770.20719)

    def test_last_ipca_assumption_is_labelled(self):
        r = tesouro.vna_ntnb(date(2026, 10, 26), as_of=date(2026, 10, 26))
        self.assertEqual(r["projection"]["kind"], "last")
        self.assertTrue(r["projection"]["assumption"])
        self.assertEqual(r["projection"]["pct"], 0.82)   # 7695.82 / 7633.23 - 1, A-2
        self.assertIn("PREMISSA", r["projection"]["label"])
        expected = T(Decimal("4766.335112") * T((Decimal("1.0082") ** T(Decimal(11) / 31, 14)), 14), 6)
        self.assertEqual(r["vna"], float(expected))

    def test_anbima_projection_for_another_period_is_ignored(self):
        old = {**ANBIMA_2026_10_26, "valid_from": "2026-09-20"}
        r = tesouro.vna_ntnb(date(2026, 10, 26), as_of=date(2026, 10, 26), anbima=old)
        self.assertEqual(r["projection"]["kind"], "last")

    def test_closed_month_uses_index_ratio(self):
        put_obs(tesouro.SIDRA_SERIES, [("2008-05-01", 2802.69)])
        try:
            r = tesouro.vna_ntnb(date(2008, 5, 21))
            self.assertEqual(r["projection"]["kind"], "closed")
            ratio = T(Decimal("2802.69") / Decimal("2788.33"), 16)
            expected = T(Decimal("1726.926459") * T(ratio ** T(Decimal(6) / 31, 14), 14), 6)
            self.assertEqual(r["vna"], float(expected))
            # Not yet released on as_of (IBGE publishes ~10th of the next month): projection instead
            # (last IPCA from SGS 433 when SIDRA lacks the month before).
            put_obs("SGS:433", [("2008-04-01", 0.55)])
            r2 = tesouro.vna_ntnb(date(2008, 5, 21), as_of=date(2008, 5, 21))
            self.assertEqual((r2["projection"]["kind"], r2["projection"]["pct"]), ("last", 0.55))
            self.assertEqual(r2["vna"], float(tesouro.project_ntnb("1726.926459", 0.55, 6, 31)))
        finally:
            store.db().execute("DELETE FROM macro_obs WHERE series=? AND date='2008-05-01'", (tesouro.SIDRA_SERIES,))
            store.db().execute("DELETE FROM macro_obs WHERE series='SGS:433' AND date='2008-04-01'")
            store.db().commit()

    def test_on_the_15th_no_projection(self):
        r = tesouro.vna_ntnb(date(2008, 5, 15), ipca_proj=0.46)
        self.assertEqual(r["vna"], 1726.926459)
        self.assertEqual(r["pro_rata"]["num"], 0)

    def test_chained_sgs433_fallback(self):
        # No SIDRA index for dez/2000: chain synthetic monthly % (Jul..Dec 2000) instead.
        monthly = [("2000-07-01", 1.61), ("2000-08-01", 1.31), ("2000-09-01", 0.23),
                   ("2000-10-01", 0.14), ("2000-11-01", 0.32), ("2000-12-01", 0.59)]
        put_obs("SGS:433", monthly)
        r = tesouro.vna_ntnb(date(2001, 1, 20))
        with localcontext() as ctx:
            ctx.prec = 40
            f = Decimal(1)
            for _, v in monthly:
                f *= 1 + Decimal(str(v)) / 100
            anchor = T(1000 * T(f, 16), 6)
            expected = T(anchor * T(Decimal("1.0059") ** T(Decimal(5) / 31, 14), 14), 6)
        self.assertEqual(r["anchor"]["vna"], float(anchor))
        self.assertEqual(r["vna"], float(expected))
        self.assertEqual(r["index_source"], tesouro.CHAIN_SOURCE)
        self.assertTrue(any("aproximado" in n for n in r["notes"]))
        self.assertTrue(r["projection"]["assumption"])

    def test_missing_ipca_month_raises(self):
        with self.assertRaises(LookupError):
            tesouro.vna_ntnb(date(2003, 2, 20))

    def test_bad_basis(self):
        with self.assertRaises(ValueError):
            tesouro.vna_ntnb(date(2026, 10, 26), basis="xx")

    def test_truncated_to_6(self):
        r = tesouro.vna_ntnb(date(2026, 10, 27), ipca_proj=0.33)
        self.assertEqual(round(r["vna"], 6), r["vna"])


class VnaLftTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        d, rows = date(2000, 7, 1), []
        while d < date(2000, 8, 1):
            if is_business_day(d):
                rows.append((d.isoformat(), 0.061234))
            d += timedelta(days=1)
        cls.n = len(rows)
        put_obs("SGS:11", rows)
        put_obs("SGS:432", [("2000-07-03", 16.5)])

    def test_chain_all_known(self):
        r = tesouro.vna_lft(date(2000, 8, 1))
        with localcontext() as ctx:
            ctx.prec = 40
            expected = T(1000 * A(Decimal("1.00061234") ** self.n, 16), 6)
        self.assertEqual(self.n, 21)
        self.assertEqual(r["vna"], float(expected))
        self.assertIsNone(r["projection"])

    def test_projection_with_meta_after_as_of(self):
        r = tesouro.vna_lft(date(2000, 8, 1), as_of=date(2000, 7, 25))
        known_days = business_days(date(2000, 7, 3), date(2000, 7, 25))
        with localcontext() as ctx:
            ctx.prec = 40
            known = T(1000 * A(Decimal("1.00061234") ** known_days, 16), 6)
        n = business_days(date(2000, 7, 25), date(2000, 8, 1))
        self.assertEqual(r["known"]["vna"], float(known))
        self.assertEqual(r["projection"]["days"], n)
        self.assertEqual(r["projection"]["kind"], "meta")
        self.assertEqual(r["vna"], float(tesouro.project_lft(known, 16.5, n)))
        user = tesouro.vna_lft(date(2000, 8, 1), selic_proj=10.0, as_of=date(2000, 7, 25))
        self.assertEqual(user["vna"], float(tesouro.project_lft(known, 10.0, n)))

    def test_before_base(self):
        with self.assertRaises(ValueError):
            tesouro.vna_lft(date(2000, 6, 30))


# ------------------------------------------------------------------ brapi source

def page(items, has_next):
    return {"results": items, "pagination": {"page": 1, "limit": 100, "totalItems": 99, "totalPages": 2,
                                             "hasNextPage": has_next}, "requestedAt": "x", "took": 1}


class _Live(unittest.TestCase):
    def setUp(self):
        self._p = [mock.patch.object(config, "MODE", "live"), mock.patch.object(config, "BRAPI_TOKEN", "tok-test")]
        for p in self._p:
            p.start()
        clear_td()

    def tearDown(self):
        for p in self._p:
            p.stop()


class BrapiTesouroTest(_Live):
    def test_titles_paginates_and_caches(self):
        calls = []

        def fake(path, params, source):
            calls.append((path, params["page"]))
            return page(RECORDED[:5], True) if params["page"] == 1 else page(RECORDED[5:], False)
        with mock.patch.object(brapi_tesouro, "_get", fake):
            r = brapi_tesouro.titles()
            self.assertEqual(calls, [("v2/treasury/list", 1), ("v2/treasury/list", 2)])
            self.assertEqual(len(r["titles"]), len(RECORDED))
            self.assertEqual(r["base_date"], "2026-10-26")
            self.assertFalse(r["stale"])
            brapi_tesouro.titles()  # fresh cache: no new call
            self.assertEqual(len(calls), 2)
        hist = store.rows("SELECT * FROM brapi_td_price WHERE symbol='tesouro-prefixado-01012027'")
        self.assertEqual(hist[0]["buy_price"], 977.47)    # the snapshot also lands in the history table
        self.assertEqual(hist[0]["source"], brapi_tesouro.SOURCE)

    def test_stale_cache_on_failure_and_token_missing(self):
        with mock.patch.object(brapi_tesouro, "_get", lambda *a: page(RECORDED, False)):
            brapi_tesouro.titles()
        with mock.patch.object(brapi_tesouro, "_get", mock.Mock(side_effect=SourceError("brapi", "HTTP 503", 503))):
            r = brapi_tesouro.titles(force=True)
        self.assertTrue(r["stale"])
        self.assertEqual(len(r["titles"]), len(RECORDED))
        clear_td()
        with mock.patch.object(config, "BRAPI_TOKEN", None), mock.patch.object(brapi_tesouro, "_get", no_network):
            with self.assertRaises(brapi_pro.TokenMissing):
                brapi_tesouro.titles()

    def test_history_cached(self):
        payload = {"results": [{"symbol": "tesouro-prefixado-01012027", "bondType": "Tesouro Prefixado", "indexer": "prefixado",
                                "couponType": "zero", "maturityDate": "2027-01-01",
                                "rateInfo": {"rateType": "nominalAnnualRate", "rateUnit": "% a.a.", "description": _D},
                                "history": [{"baseDate": "2026-10-26", "buyRate": 13.61, "sellRate": 13.73, "buyPrice": 977.47, "sellPrice": 976.78, "basePrice": 976.78},
                                            {"baseDate": "2026-09-01", "buyRate": 13.42, "sellRate": 13.54, "buyPrice": 959.85, "sellPrice": 959.03, "basePrice": 959.03}]}],
                   "requestedAt": "x", "took": 1}
        fake = mock.Mock(return_value=payload)
        with mock.patch.object(brapi_tesouro, "_get", fake):
            r = brapi_tesouro.history("tesouro-prefixado-01012027", "2026-09-01", "2026-10-27")
            self.assertEqual([p["date"] for p in r["points"]], ["2026-09-01", "2026-10-26"])
            self.assertEqual(r["kind"], "LTN")
            self.assertEqual(fake.call_args[0][0], "v2/treasury/indicators/history")
            self.assertEqual(fake.call_args[0][1]["symbols"], "tesouro-prefixado-01012027")
            brapi_tesouro.history("tesouro-prefixado-01012027", "2026-10-01", "2026-10-27")  # covered: cache only
            self.assertEqual(fake.call_count, 1)
        with self.assertRaises(ValueError):
            brapi_tesouro.history(" ")


class FixturesModeTest(unittest.TestCase):
    def test_fixture_titles_and_compare(self):
        with mock.patch.object(config, "MODE", "fixtures"), mock.patch.object(brapi_tesouro, "_get", no_network), \
                mock.patch.object(tesouro, "get_json", no_network), mock.patch.object(tesouro, "get_bytes", no_network):
            a, b = brapi_tesouro.titles(), brapi_tesouro.titles()
            self.assertEqual(a, b)                          # deterministic
            self.assertEqual(a["source"], brapi_tesouro.FIXTURE_SOURCE)
            r = tesouro.compare()
            for t in r["titles"]:
                if t["supported"]:
                    self.assertTrue(t["buy"]["within_truncation"], t["symbol"])
                    self.assertTrue(t["sell"]["within_truncation"], t["symbol"])
                else:
                    self.assertEqual(t["kind"], "NTN-B1")
            h = brapi_tesouro.history(a["titles"][0]["symbol"], (date.today() - timedelta(days=30)).isoformat())
            self.assertGreater(len(h["points"]), 10)


# ------------------------------------------------------------------ engine vs Tesouro Direto (recorded)

class CompareRecordedTest(_Live):
    def setUp(self):
        super().setUp()
        brapi_tesouro._store_titles(RECORDED, brapi_tesouro.SOURCE)
        fake_lft = lambda settle, selic_proj=None, as_of=None: {"kind": "LFT", "vna": LFT_VNA[settle]}  # noqa: E731
        def indicators_only(path, params, source):
            self.assertEqual(path, "v2/treasury/indicators")
            wanted = set(params["symbols"].split(","))
            return page([r for r in RECORDED if r["symbol"] in wanted], False)

        self._q = [mock.patch.object(brapi_tesouro, "_get", indicators_only),
                   mock.patch.object(tesouro, "get_json", no_network), mock.patch.object(tesouro, "get_bytes", no_network),
                   mock.patch.object(tesouro, "refresh_ipca", lambda: []), mock.patch.object(tesouro, "refresh_selic", lambda: []),
                   mock.patch.object(tesouro, "anbima_projection", lambda: ANBIMA_2026_10_26),
                   mock.patch.object(tesouro, "vna_lft", fake_lft)]
        for p in self._q:
            p.start()
        self.r = tesouro.compare()
        self.assertEqual(self.r["source_used"], "brapi")
        self.by = {t["symbol"]: t for t in self.r["titles"]}

    def tearDown(self):
        for p in self._q:
            p.stop()
        super().tearDown()

    def test_every_supported_title_reproduces_published_pu_to_the_cent(self):
        for t in self.r["titles"]:
            if not t["supported"] or t["kind"] == "LFT":
                continue
            for side in ("buy", "sell"):
                with self.subTest(symbol=t["symbol"], side=side):
                    s = t[side]
                    self.assertTrue(s["within_truncation"], s)
                    self.assertLess(abs(s["diff_bp"]), 0.25)
        self.assertEqual(self.by["tesouro-prefixado-01012027"]["buy"]["engine_pu"], 977.471684)
        self.assertEqual(self.by["tesouro-prefixado-01012027"]["buy"]["settle"], "2026-10-27")   # compra D+1
        self.assertEqual(self.by["tesouro-prefixado-01012027"]["sell"]["settle"], "2026-10-26")  # venda D+0
        self.assertEqual(self.by["tesouro-ipca-com-juros-semestrais-15082032"]["buy"]["engine_pu"], 4395.121028)
        self.assertEqual(self.by["tesouro-ipca-15052029"]["buy"]["vna"], 4770.20719)

    def test_lft_checked_through_implied_rate(self):
        t = self.by["tesouro-selic-01032031"]
        self.assertEqual(t["buy"]["implied_rate"], 0.0992)
        self.assertEqual(t["sell"]["implied_rate"], 0.1092)
        self.assertTrue(t["buy"]["rate_consistent"] and t["sell"]["rate_consistent"])
        self.assertEqual(self.r["summary"]["LFT"]["rate_consistent"], 2)

    def test_unsupported_titles_flagged(self):
        for sym in ("tesouro-educa-15122030", "tesouro-renda-aposentadoria-extra-15122049",
                    "tesouro-igpm-com-juros-semestrais-01012031"):
            t = self.by[sym]
            self.assertFalse(t["supported"])
            self.assertIsNone(t["buy"])
            self.assertIsNotNone(t["unsupported_reason"])

    def test_summary(self):
        s = self.r["summary"]
        self.assertEqual(s["LTN"]["within_truncation"], s["LTN"]["n"])
        self.assertEqual(s["NTN-B"]["within_truncation"], s["NTN-B"]["n"])
        self.assertEqual(s["NTN-B-P"]["n"], 4)
        self.assertLess(s["NTN-B"]["max_abs_diff"], 0.01)

    def test_routes(self):
        pats = [p for p, _ in tesouro.ROUTES_GET]
        self.assertEqual(pats, [r"^/api/tesouro/list$", r"^/api/tesouro/indicators$",
                                r"^/api/tesouro$", r"^/api/tesouro/history$", r"^/api/vna$"])
        one = tesouro.h_tesouro({"title": "tesouro-ipca-15052029"})
        self.assertEqual([t["symbol"] for t in one["titles"]], ["tesouro-ipca-15052029"])
        with self.assertRaises(ValueError):
            tesouro.h_history({})
        v = tesouro.h_vna({"kind": "NTN-B", "settle": "2026-10-27", "ipca_proj": "0,21"})
        self.assertEqual(v["vna"], 4770.20719)
        with self.assertRaises(ValueError):
            tesouro.h_vna({"kind": "LTN", "settle": "2026-10-27"})


if __name__ == "__main__":
    unittest.main()
