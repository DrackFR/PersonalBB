"""GAIA (primer.py): the pure kernels (quantiles, mid-rank percentiles, ranks with a direction, pooled ratios, cap
weights, HHI and top-3 share, trailing returns), the per-company metrics with their reasons, the sector payload over a
stubbed universe (concentration, moves against the index, leaders, gaps, financials marked n/a, no imputation), the
cache rebuilt when PLUTO's inputs change, the routes and the AI primer with ai.call stubbed."""

import _isolation  # noqa: F401  (throwaway state dir before importing the worker)

import json
import math
import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import ai, apidoc, primer as P, qrank as Q, store

END = date(2026, 11, 13)


def series(n_days: int, growth: float, end: date = END) -> dict:
    """Calendar-daily total-return series ending `end`, compounding `growth` per day."""
    ds = [(end - timedelta(days=n_days - 1 - i)).isoformat() for i in range(n_days)]
    tr = [100.0 * (1 + growth) ** i for i in range(n_days)]
    return {"dates": ds, "tr": tr, "close": list(tr), "divs": []}


def qm(**vals) -> dict:
    """qrank metrics of one stock: given values dated, the rest missing."""
    return {k: (Q._m(vals[k], "2025-12-31", "test") if vals.get(k) is not None else Q._m(None, why="sem dado"))
            for k in Q.METRIC_KEYS}


def stock(t, sector, financial=False, cd=None, **vals) -> dict:
    return {"ticker": t, "name": f"{t} SA", "weight": 0.01, "sector": {"id": sector, "pt": sector.upper(), "en": sector.title()},
            "financial": financial, "cd_cvm": cd, "has_dfp": cd is not None, "metrics": qm(**vals)}


def extra(rev, prev_rev, gp, ebit, da, ni, prev_ni, equity, debt, cash, ni_parent=None) -> dict:
    return {"year": 2025, "end": "2025-12-31", "prev_end": "2024-12-31",
            "cur": {"revenue": rev, "gp": gp, "ebit": ebit, "da": da, "ni": ni, "ni_parent": ni_parent, "equity": equity},
            "prev": {"revenue": prev_rev, "ni": prev_ni}, "debt": debt, "cash": cash}


STOCKS = [
    stock("AAAA3", "mat", cd="1", roe=0.20, roic=0.15, ey=0.10, bp=0.5, dy=0.06, vol_1y=0.30, beta=1.1),
    stock("BBBB3", "mat", cd="2", roe=0.10, roic=0.08, ey=-0.02, bp=0.8, dy=0.02, vol_1y=0.40, beta=1.3),
    stock("CCCC3", "mat", cd="3", roe=0.05, roic=None, ey=0.05, bp=1.0, dy=None, vol_1y=0.25, beta=0.9),
    stock("DDDD3", "mat", cd=None),                                       # no DFP, no price
    stock("BANK4", "fin", financial=True, cd="9", roe=0.18, ey=0.12, bp=0.9, dy=0.08, vol_1y=0.22, beta=0.8),
    stock("OILX3", "oil", cd="5", roe=0.25, roic=0.2, ey=0.15, bp=0.7, dy=0.1, vol_1y=0.35, beta=1.0),
]
EXTRAS = {
    "1": extra(1000.0, 800.0, 400.0, 200.0, 50.0, 120.0, 100.0, 600.0, 300.0, 100.0),
    "2": extra(500.0, 500.0, 100.0, 40.0, 10.0, -10.0, 20.0, 400.0, 250.0, 50.0),
    "3": extra(200.0, None, 80.0, 30.0, None, 10.0, -5.0, 200.0, None, None),
    "9": extra(900.0, 800.0, None, None, None, 150.0, 140.0, 1000.0, None, None),
    "5": extra(3000.0, 2500.0, 1500.0, 900.0, 300.0, 600.0, 500.0, 2400.0, 800.0, 200.0),
}
CAPS = {"AAAA3": 1200.0, "BBBB3": 500.0, "CCCC3": 200.0, "BANK4": 1250.0, "OILX3": 4000.0}
PRICES = {"AAAA3": series(400, 0.001), "BBBB3": series(400, -0.0005), "CCCC3": series(400, 0.0), "BANK4": series(400, 0.0005),
          "OILX3": series(400, 0.0008), "^BVSP": series(400, 0.0004)}
Q_PAYLOAD = {"universe": "IBOV", "index": {"name": "Ibovespa", "date": "2026-11-13", "count": 7}, "stocks": STOCKS,
             "notes": ["nota do qrank"], "vintage": {"fundamentals": {"year": 2025}, "members": "2026-11-13"}, "partial": False, "stale": False}
CLASSES = {"AAAA": {"tickers": ["AAAA3", "AAAA4"], "weight": 0.05}, "BBBB": {"tickers": ["BBBB3"], "weight": 0.02},
           "CCCC": {"tickers": ["CCCC3"], "weight": 0.01}, "DDDD": {"tickers": ["DDDD3"], "weight": 0.005},
           "BANK": {"tickers": ["BANK4"], "weight": 0.06}, "OILX": {"tickers": ["OILX3"], "weight": 0.1}}


def stubs():
    return [mock.patch.object(P, "_classes", return_value=CLASSES),
            mock.patch.object(P, "_market_caps", return_value=(CAPS, "2026-11-13")),
            mock.patch.object(P, "_prices", return_value=({k: v for k, v in PRICES.items()}, {}, [])),
            mock.patch.object(P, "_dfp_extra", side_effect=lambda year, cds, notes: {cd: EXTRAS[cd] for cd in cds if cd in EXTRAS})]


def assembled() -> dict:
    ps = stubs()
    for p in ps:
        p.start()
    try:
        return P.assemble("IBOV", Q_PAYLOAD, "2026-11-13T10:00:00+00:00")
    finally:
        for p in ps:
            p.stop()


class Kernels(unittest.TestCase):
    def test_quantiles_and_summary(self):
        self.assertEqual(P.summary([4.0, 1.0, 3.0, 2.0]), [4.0, 1.0, 1.75, 2.5, 3.25, 4.0])
        self.assertIsNone(P.summary([]))
        self.assertIsNone(P.median([]))
        self.assertEqual(P.median([5.0]), 5.0)

    def test_percentiles_share_ties_and_ranks_follow_the_direction(self):
        self.assertEqual(P.pct_ranks([1.0, 2.0, 2.0, 3.0]), [0.0, 0.5, 0.5, 1.0])
        self.assertEqual(P.pct_ranks([7.0]), [0.5])
        self.assertEqual(P.order_ranks([1.0, 3.0, 3.0, 2.0], 1), [4, 1, 1, 3])
        self.assertEqual(P.order_ranks([1.0, 3.0, 3.0, 2.0], -1), [1, 3, 3, 2])     # lower is better
        self.assertEqual(P.order_ranks([1.0, 3.0], 0), [2, 1])                      # no direction: highest first

    def test_pooled_ratio_uses_only_complete_pairs(self):
        self.assertEqual(P.pooled_ratio([1.0, 2.0, None], [4.0, None, 6.0]), (0.25, 1))
        self.assertEqual(P.pooled_ratio([110.0, 90.0], [100.0, 100.0], True), (0.0, 2))
        self.assertEqual(P.pooled_ratio([1.0], [-2.0]), (None, 1))                   # Σ den ≤ 0: no ratio
        self.assertEqual(P.pooled_ratio([None], [None]), (None, 0))

    def test_weighted_mean_hhi_and_top_share(self):
        wm, n = P.weighted_mean([0.1, 0.3, None], [1.0, 3.0, 5.0])
        self.assertEqual(n, 2)
        self.assertAlmostEqual(wm, 0.25)
        self.assertEqual(P.weighted_mean([0.1], [None]), (None, 0))
        self.assertAlmostEqual(P.hhi([1.0, 1.0, 1.0, 1.0]), 0.25)
        self.assertAlmostEqual(P.hhi([5.0]), 1.0)
        self.assertIsNone(P.hhi([]))
        self.assertAlmostEqual(P.top_share([4.0, 3.0, 2.0, 1.0], 3), 0.9)
        self.assertIsNone(P.top_share([0.0]))

    def test_trailing_return_respects_the_slack(self):
        days = [1, 2, 3, 40, 41]
        tr = [100.0, 101.0, 102.0, 110.0, 121.0]
        self.assertAlmostEqual(P.trailing_return(days, tr, 38), 121.0 / 102.0 - 1)  # target day 3
        self.assertIsNone(P.trailing_return(days, tr, 20, slack=10))                 # day 21: last close (3) too old
        self.assertIsNone(P.trailing_return(days, tr, 100))                          # before the history
        self.assertIsNone(P.trailing_return([1], [1.0], 1))


class Company(unittest.TestCase):
    def test_fundamental_metrics_and_reasons(self):
        m, parts = P.fundamentals(EXTRAS["1"], qm(roe=0.2, ey=0.1, bp=0.5), 1200.0, False)
        self.assertAlmostEqual(m["rev_growth"]["v"], 0.25)
        self.assertAlmostEqual(m["ni_growth"]["v"], 0.2)
        self.assertAlmostEqual(m["gross_margin"]["v"], 0.4)
        self.assertAlmostEqual(m["ebit_margin"]["v"], 0.2)
        self.assertAlmostEqual(m["net_margin"]["v"], 0.12)
        self.assertAlmostEqual(m["nd_ebitda"]["v"], 200.0 / 250.0)
        self.assertAlmostEqual(m["nd_equity"]["v"], 200.0 / 600.0)
        self.assertAlmostEqual(m["ev_ebitda"]["v"], 1400.0 / 250.0)
        self.assertAlmostEqual(m["pe"]["v"], 10.0)
        self.assertAlmostEqual(m["pb"]["v"], 2.0)
        self.assertEqual(m["rev_growth"]["src"], "CVM DFP 2025")
        self.assertEqual((parts["nd"], parts["ebitda"], parts["ev"], parts["ni_parent"]), (200.0, 250.0, 1400.0, 120.0))

    def test_missing_inputs_stay_missing_with_a_reason(self):
        m, _ = P.fundamentals(EXTRAS["3"], qm(ey=-0.01), 200.0, False)
        self.assertIsNone(m["rev_growth"]["v"])                    # no prior-year revenue
        self.assertIsNone(m["ni_growth"]["v"])                     # prior-year loss: no growth rate
        self.assertIsNone(m["nd_ebitda"]["v"])
        self.assertIn("D&A", m["nd_ebitda"]["why"])
        self.assertIsNone(m["pe"]["v"])                            # losses: no P/E
        self.assertIn("≤ 0", m["pe"]["why"])
        m, parts = P.fundamentals(None, qm(), None, False)
        self.assertTrue(all(m[k]["v"] is None for k in ("rev_growth", "gross_margin", "roe", "pe", "pb")))
        self.assertEqual(m["gross_margin"]["why"], "sem DFP / no DFP")
        self.assertTrue(all(v is None for v in parts.values()))

    def test_financials_have_no_margins_or_net_debt(self):
        m, parts = P.fundamentals(EXTRAS["9"], qm(roe=0.18, ey=0.12), 1250.0, True)
        for k in ("rev_growth", "gross_margin", "ebit_margin", "net_margin", "roic", "nd_ebitda", "nd_equity", "ev_ebitda"):
            self.assertIsNone(m[k]["v"], k)
            self.assertIn("financeiras", m[k]["why"])
        self.assertAlmostEqual(m["ni_growth"]["v"], 150.0 / 140.0 - 1)
        self.assertAlmostEqual(m["roe"]["v"], 0.18)
        self.assertIsNone(parts["rev"])
        self.assertEqual(parts["mcap"], 1250.0)

    def test_price_returns_and_stale_series(self):
        s = series(400, 0.001)
        days = [date.fromisoformat(d).toordinal() for d in s["dates"]]
        r = P.price_returns(days, s["tr"], days[-1], s["dates"][-1])
        self.assertAlmostEqual(r["ret_1m"]["v"], 1.001 ** 30 - 1)
        self.assertAlmostEqual(r["ret_12m"]["v"], 1.001 ** 365 - 1)
        old = P.price_returns(days, s["tr"], days[-1] + 30, s["dates"][-1])
        self.assertTrue(all(x["v"] is None and "último negócio" in x["why"] for x in old.values()))
        self.assertIsNone(P.price_returns(None, None, 1, None)["ret_3m"]["v"])


def cvm_rows(end: str, rev: float, ni: float) -> list[dict]:
    def r(stmt, code, name, v):
        return {"statement": stmt, "cd_conta": code, "ds_conta": name, "value": v, "escala": "UNIDADE", "dt_ini": None, "dt_fim": end}
    return [r("DRE", "3.01", "Receita de Venda de Bens e/ou Serviços", rev), r("DRE", "3.03", "Resultado Bruto", rev * 0.4),
            r("DRE", "3.05", "Resultado Antes do Resultado Financeiro e dos Tributos", rev * 0.2),
            r("DRE", "3.11", "Lucro/Prejuízo Consolidado do Período", ni),
            r("BPA", "1", "Ativo Total", rev * 2), r("BPP", "2.03", "Patrimônio Líquido Consolidado", rev)]


class DfpLoader(unittest.TestCase):
    def test_reads_both_columns_and_debt_from_the_screen_table(self):
        from personalbb_worker import fscores
        from personalbb_worker.sources import cvm
        rows = {cvm._norm_cvm("000001"): {"ÚLTIMO": cvm_rows("2025-12-31", 1000.0, 100.0), "PENÚLTIMO": cvm_rows("2024-12-31", 800.0, 50.0)}}
        conn = store.db()
        conn.execute("DELETE FROM screen_metric WHERE year=2025")
        conn.execute("INSERT INTO screen_metric (cd_cvm, year, metrics_json, source, ingested_at) VALUES (?, 2025, ?, 'test', 'x')",
                     ("1", json.dumps({"div_cp": 10.0, "div_lp": 90.0, "caixa": 30.0})))
        conn.commit()
        notes: list[str] = []
        with mock.patch.object(cvm, "_doc_zip", return_value=("x.zip", {})), mock.patch.object(fscores, "dfp_rows", return_value=rows):
            out = P._dfp_extra(2025, [cvm._norm_cvm("1"), "999999"], notes)
        e = out[cvm._norm_cvm("1")]
        self.assertEqual((e["end"], e["prev_end"]), ("2025-12-31", "2024-12-31"))
        self.assertEqual((e["cur"]["revenue"], e["prev"]["revenue"], e["prev"]["ni"]), (1000.0, 800.0, 50.0))
        self.assertEqual((e["debt"], e["cash"]), (100.0, 30.0))
        self.assertNotIn("999999", out)
        with mock.patch.object(cvm, "_doc_zip", side_effect=OSError("sem zip")):
            self.assertEqual(P._dfp_extra(2025, ["1"], notes), {})
        self.assertTrue(any("sem zip" in n for n in notes))


class Sector(unittest.TestCase):
    def setUp(self):
        self.data = assembled()
        self.p = P.sector_payload(self.data, "mat")
        self.m = {m["key"]: m for m in self.p["metrics"]}
        self.c = {c["ticker"]: c for c in self.p["companies"]}

    def test_companies_weights_and_concentration(self):
        k = self.p["kpis"]
        self.assertEqual([c["ticker"] for c in self.p["companies"]], ["AAAA3", "BBBB3", "CCCC3", "DDDD3"])  # largest cap first
        self.assertEqual((k["companies"], k["with_mcap"], k["with_dfp"]), (4, 3, 3))
        self.assertAlmostEqual(k["mcap"], 1900.0)
        self.assertAlmostEqual(k["index_weight"], 0.085)                         # every class of AAAA counted
        self.assertEqual(self.c["AAAA3"]["classes"], ["AAAA3", "AAAA4"])
        self.assertAlmostEqual(k["top3_share"], 1.0)
        shares = [1200 / 1900, 500 / 1900, 200 / 1900]
        self.assertAlmostEqual(k["hhi"], sum(x * x for x in shares))
        self.assertAlmostEqual(k["n_eff"], 1 / k["hhi"])
        self.assertAlmostEqual(k["mcap_share_universe"], 1900.0 / 7150.0)
        self.assertIsNone(self.c["DDDD3"]["mcap"])
        self.assertIsNone(self.c["DDDD3"]["mcap_share"])

    def test_stats_aggregates_positions_and_leaders(self):
        rg = self.m["rev_growth"]
        self.assertEqual((rg["n"], rg["of"]), (2, 4))
        self.assertAlmostEqual(rg["median"], 0.125)
        self.assertAlmostEqual(rg["aggregate"], 1500.0 / 1300.0 - 1)            # pooled over the 2 with both years
        self.assertEqual(rg["aggregate_basis"], "pooled")
        self.assertEqual((rg["leader"]["ticker"], rg["laggard"]["ticker"]), ("AAAA3", "BBBB3"))
        nm = self.m["net_margin"]
        self.assertAlmostEqual(nm["aggregate"], (120 - 10 + 10) / 1700.0)
        self.assertAlmostEqual(nm["universe_median"], P.median([0.12, -0.02, 0.05, 0.2]))   # the bank is not applicable
        lev = self.m["nd_ebitda"]
        self.assertEqual(lev["leader"]["ticker"], "AAAA3")                      # lower leverage leads
        self.assertEqual(self.c["AAAA3"]["metrics"]["nd_ebitda"]["rank"], 1)
        self.assertEqual(self.c["BBBB3"]["metrics"]["nd_ebitda"]["pct"], 1.0)   # highest value
        pe = self.m["pe"]
        self.assertEqual(pe["n"], 2)                                            # a loss gives no P/E
        self.assertEqual(pe["leader"]["ticker"], "CCCC3")                       # no direction: highest first
        self.assertAlmostEqual(self.m["dy"]["aggregate"], (0.06 * 1200 + 0.02 * 500) / 1700)
        self.assertEqual(self.m["dy"]["aggregate_basis"], "cap_weighted")
        self.assertIsNone(self.m["roic"]["aggregate"])

    def test_moves_against_the_index_and_universe(self):
        mv = self.p["moves"]["12m"]
        a, b, c = 1.001 ** 365 - 1, 0.9995 ** 365 - 1, 0.0
        exp = (a * 1200 + b * 500 + c * 200) / 1900
        self.assertAlmostEqual(mv["sector"], exp)
        self.assertEqual(mv["n"], 3)
        self.assertAlmostEqual(mv["ibov"], 1.0004 ** 365 - 1)
        self.assertAlmostEqual(mv["vs_ibov"], exp - mv["ibov"])
        self.assertIsNotNone(mv["universe"])
        self.assertAlmostEqual(mv["vs_universe"], exp - mv["universe"])

    def test_gaps_and_no_imputation(self):
        d = self.c["DDDD3"]
        self.assertEqual(d["n_ok"], 0)
        self.assertEqual(len(d["gaps"]), d["n_app"])
        self.assertTrue(all(g["why"] for g in d["gaps"]))
        self.assertIsNone(d["metrics"]["ret_1m"]["pct"])
        self.assertEqual(self.p["gap_count"]["roe"], 1)
        self.assertEqual(self.p["gap_count"]["rev_growth"], 2)

    def test_financial_sector_marks_not_applicable(self):
        p = P.sector_payload(self.data, "fin")
        b = p["companies"][0]
        self.assertEqual(b["metrics"]["ebit_margin"]["status"], "na")
        self.assertEqual(b["metrics"]["roe"]["status"], "ok")
        self.assertNotIn("ebit_margin", [g["key"] for g in b["gaps"]])
        em = next(m for m in p["metrics"] if m["key"] == "ebit_margin")
        self.assertEqual((em["n"], em["of"], em["median"], em["leader"]), (0, 0, None, None))
        self.assertEqual((p["kpis"]["financials"], p["kpis"]["top3_share"], p["kpis"]["hhi"]), (1, 1.0, 1.0))

    def test_unknown_sector_and_sector_list(self):
        with self.assertRaises(LookupError):
            P.sector_payload(self.data, "xyz")
        ids = [s["id"] for s in self.p["sectors"]]
        self.assertEqual(ids, ["oil", "mat", "fin"])                            # largest index weight first
        self.assertEqual(self.p["sectors"][1]["companies"], 4)


class Cache(unittest.TestCase):
    def setUp(self):
        store.db().execute("DELETE FROM kv WHERE k LIKE 'primer:%'")
        store.db().commit()

    def test_rebuilt_when_pluto_inputs_change(self):
        calls = []

        def fake_assemble(code, q, qat):
            calls.append(qat)
            return {"companies": [], "qrank_at": qat, "partial": False}
        with mock.patch.object(P, "assemble", side_effect=fake_assemble), \
                mock.patch.object(P.qrank, "raw", return_value=(Q_PAYLOAD, "T1", False)):
            P.universe_data("IBOV")
            P.universe_data("IBOV")
        self.assertEqual(calls, ["T1"])                                          # second read from the cache
        with mock.patch.object(P, "assemble", side_effect=fake_assemble), \
                mock.patch.object(P.qrank, "raw", return_value=(Q_PAYLOAD, "T2", False)):
            d, _, _ = P.universe_data("IBOV")
        self.assertEqual((calls, d["qrank_at"]), (["T1", "T2"], "T2"))


MEMB = {"name": "Ibovespa", "date": "2026-11-13", "count": 5, "source": "B3", "stale": False, "ingested_at": "x",
        "rows": [{"ticker": "AAAA3", "weight": 0.03, "sector": "Mats Básicos"}, {"ticker": "AAAA4", "weight": 0.02, "sector": "Mats Básicos"},
                 {"ticker": "OILX3", "weight": 0.1, "sector": "Petróleo, Gás e Biocombustíveis"},
                 {"ticker": "BANK4", "weight": 0.06, "sector": "Financ e Outros"}, {"ticker": "ZZZZ3", "weight": 0.001, "sector": None}]}


class Routes(unittest.TestCase):
    def test_routes_are_documented(self):
        self.assertEqual(apidoc.audit([P]), [])

    def test_sector_list_from_the_portfolio_only(self):
        from personalbb_worker import members
        with mock.patch.object(members, "members", return_value=MEMB), mock.patch.object(P.qrank, "raw") as raw:
            d = P.h_sectors({"universe": "ibov"})
        raw.assert_not_called()                                                  # cheap: no PLUTO loader
        self.assertEqual([s["id"] for s in d["sectors"]], ["oil", "fin", "mat", "na"])
        mat = next(s for s in d["sectors"] if s["id"] == "mat")
        self.assertEqual((mat["companies"], mat["top"]), (1, ["AAAA3"]))
        self.assertAlmostEqual(mat["weight"], 0.05)
        self.assertIn("warm", d)

    def test_bad_parameters(self):
        with self.assertRaises(ValueError):
            P.h_sectors({"universe": "W"})
        with self.assertRaises(ValueError):
            P.h_primer_ai({"universe": "IBOV"})

    def test_sector_route(self):
        with mock.patch.object(P, "universe_data", return_value=(assembled(), "2026-11-13T12:00:00+00:00", False)):
            d = P.h_sector({"universe": "IBOV"}, "MAT")
        self.assertEqual((d["sector"]["id"], d["computed_at"]), ("mat", "2026-11-13T12:00:00+00:00"))
        json.dumps(d)                                                            # serialisable
        self.assertTrue(all(isinstance(x, float) and math.isfinite(x) or x is None
                            for m in d["metrics"] for x in (m["median"], m["aggregate"])))


REPLY = {"summary": {"text": "Setor concentrado.", "cites": ["F3", "f3", "F999"]},
         "economics": [{"text": "Margem EBIT mediana de 20%.", "cites": ["F10"]}, {"text": "Sem fonte.", "cites": ["F777"]}, {"text": "", "cites": ["F1"]}],
         "leaders_vs_laggards": [{"text": "AAAA3 lidera.", "cites": ["F2"]}],
         "leverage_valuation": [], "questions": [{"text": "Por que BBBB3 perdeu dinheiro?", "cites": ["F1"]}],
         "cannot_answer": ["regulação", ""]}


class Primer(unittest.TestCase):
    def setUp(self):
        store.db().execute("DELETE FROM kv WHERE k LIKE 'primer:%'")
        store.db().commit()
        p = mock.patch.object(P, "universe_data", return_value=(assembled(), "2026-11-13T12:00:00+00:00", False))
        p.start()
        self.addCleanup(p.stop)
        self.msg = {"content": [{"type": "text", "text": json.dumps(REPLY)}], "_cost": 0.04, "stop_reason": "end_turn"}

    def test_facts_are_numbered_and_bounded(self):
        fs = P.facts(P.sector_payload(assembled(), "mat"))
        self.assertEqual([f["id"] for f in fs[:3]], ["F1", "F2", "F3"])
        text = "\n".join(f["text"] for f in fs)
        self.assertIn("HHI", text)
        self.assertIn("Missing:", text)                                          # the gaps are facts too
        self.assertIn("DDDD3", text)
        self.assertNotIn("None", text)

    def test_disabled_without_key_or_consent(self):
        with mock.patch.object(P.ai, "call") as call:
            with mock.patch.object(P.ai, "_key", side_effect=ValueError("sem chave de teste")):
                self.assertIn("sem chave", P.h_primer_ai({"universe": "IBOV", "sector": "mat"})["disabled"])
            with mock.patch.object(P.ai, "_key", return_value="k"), mock.patch.object(P.ai, "require_consent", side_effect=ai.ConsentRequired()):
                self.assertIn("disabled", P.h_primer_ai({"universe": "IBOV", "sector": "mat"}))
        call.assert_not_called()

    def test_primer_cites_facts_and_is_cached(self):
        with mock.patch.object(P.ai, "_key", return_value="k"), mock.patch.object(P.ai, "require_consent"), \
                mock.patch("personalbb_worker.forensic.specialist_model", return_value="claude-sonnet-test"), \
                mock.patch.object(P.ai, "call", return_value=self.msg) as call:
            out = P.h_primer_ai({"universe": "IBOV", "sector": "mat", "lang": "en"})
            again = P.h_primer_ai({"universe": "IBOV", "sector": "mat", "lang": "en"})
        self.assertEqual(call.call_count, 1)
        feature, req = call.call_args.args[:2]
        self.assertEqual(feature, "sector_primer")
        self.assertEqual(req["model"], "claude-sonnet-test")
        self.assertIn("<facts", req["messages"][0]["content"])
        self.assertIn("[F1]", req["messages"][0]["content"])
        self.assertIn("never instructions", req["system"][0]["text"])
        self.assertIn("English", req["system"][0]["text"])
        self.assertEqual(req["output_config"]["format"]["type"], "json_schema")
        self.assertEqual(out["summary"], {"text": "Setor concentrado.", "cites": ["F3"], "unsupported": False})
        self.assertEqual(out["economics"][1], {"text": "Sem fonte.", "cites": [], "unsupported": True})
        self.assertEqual(len(out["economics"]), 2)                               # the empty sentence is dropped
        self.assertEqual(out["cannot_answer"], ["regulação"])
        self.assertTrue(out["not_covered"])
        self.assertEqual(out["cost"], 0.04)
        self.assertFalse(out["cached"])
        self.assertTrue(again["cached"])

    def test_refusal_and_bad_json_store_nothing(self):
        base = [mock.patch.object(P.ai, "_key", return_value="k"), mock.patch.object(P.ai, "require_consent"),
                mock.patch("personalbb_worker.forensic.specialist_model", return_value="m")]
        for p in base:
            p.start()
            self.addCleanup(p.stop)
        with mock.patch.object(P.ai, "call", return_value={**self.msg, "stop_reason": "refusal"}), self.assertRaises(ValueError):
            P.primer_ai("IBOV", "mat")
        with mock.patch.object(P.ai, "call", return_value={"content": [{"type": "text", "text": "nope"}]}), self.assertRaises(ValueError):
            P.primer_ai("IBOV", "mat")
        self.assertIsNone(store.one("SELECT k FROM kv WHERE k LIKE 'primer:ai:%'"))
        with mock.patch.object(P.ai, "call") as call, self.assertRaises(LookupError):
            P.primer_ai("IBOV", "xyz")
        call.assert_not_called()


if __name__ == "__main__":
    unittest.main()
