"""PLUTO (qrank.py): winsorising, sector z-scores and the small-sector fallback, the pillar coverage rule, weight
renormalisation, ranks / deciles with ties, no imputation, the raw metrics, the assembled route payload with every
source stubbed, bad parameters and the AI note with ai.call stubbed."""

import _isolation  # noqa: F401  (throwaway state dir before importing the worker)

import json
import math
import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import apidoc, qrank as Q

passthrough = mock.patch.object(Q, "cached", side_effect=lambda key, ttl, fetch: (fetch(), "2026-11-17T12:00:00+00:00", False))


def series(n_days: int, growth: float, wiggle: float = 0.01, end: date | None = None, divs=None) -> dict:
    """Business-day total-return series ending `end`, compounding `growth` per day with an alternating wiggle."""
    end = end or date(2026, 11, 13)
    ds, d = [], end
    while len(ds) < n_days:
        if d.weekday() < 5:
            ds.append(d.isoformat())
        d -= timedelta(days=1)
    ds.reverse()
    tr, x = [], 100.0
    for i in range(len(ds)):
        x *= 1 + growth + (wiggle if i % 2 else -wiggle)
        tr.append(x)
    return {"dates": ds, "tr": tr, "close": list(tr), "divs": divs if divs is not None else []}


def stock(t, sector, vals: dict, financial=False):
    metrics = {k: (Q._m(vals[k], "2025-12-31", "test") if vals.get(k) is not None else Q._m(None, why="sem dado"))
               for k in Q.METRIC_KEYS}
    return {"ticker": t, "name": f"{t} SA", "weight": 0.01, "sector": {"id": sector, "pt": sector, "en": sector},
            "financial": financial, "metrics": metrics, "has_dfp": True}


def universe(n_mat=8, n_fin=4) -> list[dict]:
    out = []
    for i in range(n_mat):
        out.append(stock(f"MAT{i}3", "mat", {k: (i + 1) * (1 + j / 10) for j, k in enumerate(Q.METRIC_KEYS)}))
    for i in range(n_fin):
        vals = {k: (i + 1) * 2.0 for k in Q.METRIC_KEYS}
        for k in ("piotroski", "roic", "gpa", "accruals", "ebit_ev"):
            vals[k] = None
        out.append(stock(f"FIN{i}4", "fin", vals, financial=True))
    return out


EQ = {p: 1.0 for p in Q.PILLAR_IDS}


class Pure(unittest.TestCase):
    def test_winsorise_clips_at_the_percentiles(self):
        vals = {f"T{i}": float(i) for i in range(1, 21)}
        vals["OUT"] = 1000.0
        w, lim = Q.winsorise(vals)
        xs = sorted(vals.values())
        self.assertAlmostEqual(lim[0], Q.percentile(xs, 0.05))
        self.assertAlmostEqual(lim[1], Q.percentile(xs, 0.95))
        self.assertEqual(w["OUT"], lim[1])
        self.assertEqual(w["T1"], lim[0])
        self.assertEqual(w["T10"], 10.0)                 # inside the limits: untouched
        small, none = Q.winsorise({"A": 1.0, "B": 99.0})
        self.assertIsNone(none)
        self.assertEqual(small, {"A": 1.0, "B": 99.0})

    def test_sector_zscores_and_small_sector_fallback(self):
        vals = {f"A{i}": float(i) for i in range(5)} | {"B0": 10.0, "B1": 20.0}
        sec = {t: t[0] for t in vals}
        z, fb = Q.zscores(vals, sec, True)
        self.assertEqual(fb, ["B"])                      # 2 names < MIN_SECTOR: scored against the universe
        self.assertAlmostEqual(sum(z[f"A{i}"] for i in range(5)), 0.0)
        um, usd = Q._mean_sd(list(vals.values()))
        self.assertAlmostEqual(z["B1"], (20 - um) / usd)
        zu, fbu = Q.zscores(vals, sec, False)
        self.assertEqual(fbu, [])
        self.assertAlmostEqual(zu["A0"], (0 - um) / usd)
        same, _ = Q.zscores({f"A{i}": 3.0 for i in range(6)}, {f"A{i}": "A" for i in range(6)}, True)
        self.assertEqual(set(same.values()), {0.0})       # no dispersion: no information, z = 0

    def test_pillar_coverage_rule(self):
        app = ["a", "b", "c", "d"]
        self.assertIsNone(Q.pillar_score({"a": 1.0}, app)["score"])            # 1 of 4 < half
        p = Q.pillar_score({"a": 1.0, "b": 0.0, "c": None}, app)
        self.assertAlmostEqual(p["score"], 0.5)
        self.assertEqual((p["n"], p["of"]), (2, 4))
        self.assertIsNone(Q.pillar_score({}, [])["score"])                     # nothing applicable

    def test_weights_renormalised_over_available_pillars(self):
        c = Q.composite({"quality": 1.0, "value": 0.0, "momentum": None, "revisions": 1.0, "lowrisk": 0.0}, EQ)
        self.assertAlmostEqual(c["score"], 0.5)
        self.assertAlmostEqual(c["coverage"], 0.8)
        self.assertNotIn("momentum", c["used"])
        w = {"quality": 3.0, "value": 1.0, "momentum": 0.0, "revisions": 0.0, "lowrisk": 0.0}
        c2 = Q.composite({"quality": 1.0, "value": -1.0, "momentum": None, "revisions": None, "lowrisk": None}, w)
        self.assertAlmostEqual(c2["score"], 0.5)                               # (3·1 + 1·−1) / 4; zero weights ignored
        self.assertAlmostEqual(c2["coverage"], 1.0)
        low = Q.composite({"quality": 1.0, "value": 1.0, "momentum": None, "revisions": None, "lowrisk": None}, EQ)
        self.assertIsNone(low["score"])                                        # 40% < MIN_COVERAGE
        one = Q.composite({"quality": 2.0, "value": None, "momentum": None, "revisions": None, "lowrisk": None},
                          {"quality": 1.0, "value": 0.0, "momentum": 0.0, "revisions": 0.0, "lowrisk": 0.0})
        self.assertEqual(one["score"], 2.0)                                    # a single weighted pillar is enough

    def test_ranks_deciles_and_ties(self):
        r = Q.rank_rows({"A": 3.0, "B": 2.0, "C": 2.0, "D": 1.0, "E": 0.0})
        self.assertEqual([r[t]["rank"] for t in "ABCDE"], [1, 2, 2, 4, 5])
        self.assertEqual(r["B"]["pct"], r["C"]["pct"])
        self.assertEqual(r["B"]["decile"], r["C"]["decile"])
        self.assertEqual(r["A"]["pct"], 1.0)
        self.assertEqual(r["A"]["decile"], 1)
        self.assertEqual(r["E"]["decile"], 10)
        ten = Q.rank_rows({f"T{i:02d}": float(i) for i in range(20)})
        self.assertEqual(sorted(x["decile"] for x in ten.values()), sorted([d for d in range(1, 11) for _ in range(2)]))
        self.assertEqual(Q.rank_rows({"X": 1.0})["X"], {"rank": 1, "pct": 1.0, "decile": 1})

    def test_missing_data_is_never_imputed(self):
        stocks = universe()
        base = Q.score(stocks, EQ, True)
        holes = universe()
        holes[0]["metrics"]["roe"] = Q._m(None, why="sem dado")
        res = Q.score(holes, EQ, True)
        row = next(r for r in res["rows"] if r["ticker"] == "MAT03")
        self.assertIsNone(row["metrics"]["roe"]["z"])
        self.assertEqual(row["metrics"]["roe"]["status"], "missing")
        self.assertEqual(row["metrics_n"], row["metrics_of"] - 1)
        self.assertEqual(row["pillars"]["quality"]["n"], 4)
        # the others' ROE z-scores come from the 7 remaining values, not from a filled-in zero or mean
        vals = {f"MAT{i}3": (i + 1) * (1 + 1 / 10) for i in range(1, 8)} | {f"FIN{i}4": (i + 1) * 2.0 for i in range(4)}
        z, _ = Q.zscores(Q.winsorise(vals)[0], {t: t[:3].lower() for t in vals}, True)
        other = next(r for r in res["rows"] if r["ticker"] == "MAT13")
        self.assertAlmostEqual(other["metrics"]["roe"]["z"], z["MAT13"])
        self.assertNotEqual(other["metrics"]["roe"]["z"], next(r for r in base["rows"] if r["ticker"] == "MAT13")["metrics"]["roe"]["z"])

    def test_financials_have_na_metrics_and_signs_flip(self):
        res = Q.score(universe(), EQ, True)
        fin = next(r for r in res["rows"] if r["ticker"] == "FIN04")
        self.assertEqual(fin["metrics"]["roic"]["status"], "na")
        self.assertEqual(fin["pillars"]["quality"]["of"], 1)                   # only ROE applies to a bank
        self.assertEqual(fin["metrics_of"], len(Q.METRIC_KEYS) - 5)
        top = next(r for r in res["rows"] if r["ticker"] == "MAT73")
        self.assertGreater(top["metrics"]["roe"]["z"], 0)
        self.assertLess(top["metrics"]["vol_1y"]["z"], 0)                     # highest vol → negative (lower is better)
        self.assertIn("fin", res["fallback"]["roe"])                           # 4 banks < MIN_SECTOR

    def test_dropped_when_coverage_is_low(self):
        stocks = universe()
        for k in Q.METRIC_KEYS:
            if k not in ("roe", "ey"):
                stocks[1]["metrics"][k] = Q._m(None, why="x")
        res = Q.score(stocks, EQ, True)
        self.assertNotIn("MAT13", [r["ticker"] for r in res["rows"]])
        d = next(d for d in res["dropped"] if d["ticker"] == "MAT13")
        self.assertEqual(d["reason"], "coverage")
        self.assertEqual(d["coverage"], 0.0)          # 1 of 5 quality and 1 of 4 value metrics: below half, no pillar
        stocks[1]["metrics"]["bp"] = Q._m(2.0, "2025-12-31", "test")
        stocks[1]["metrics"]["mom_12_1"] = Q._m(2.0, "2026-11-13", "test")
        res = Q.score(stocks, EQ, True)
        d = next(d for d in res["dropped"] if d["ticker"] == "MAT13")
        self.assertAlmostEqual(d["coverage"], 0.4)    # value + momentum = 40% < 60%
        self.assertEqual(d["pillars"], ["value", "momentum"])

    def test_fundamental_metrics(self):
        f = {"year": 2025, "end": "2025-12-31", "revenue": 100.0, "gp": 40.0, "ebit": 20.0, "ni": 10.0, "ni_parent": 8.0,
             "cfo": 15.0, "ta": 200.0, "equity": 50.0, "debt": 30.0, "cash": 10.0, "piotroski": 6, "piotroski_max": 8}
        m = Q.fundamental_metrics(f, 100.0, False, "2026-11-17")
        self.assertAlmostEqual(m["roe"]["v"], 0.2)
        self.assertAlmostEqual(m["ey"]["v"], 0.08)                              # parent income / market cap
        self.assertAlmostEqual(m["bp"]["v"], 0.5)
        self.assertAlmostEqual(m["ebit_ev"]["v"], 20 / 120)
        self.assertAlmostEqual(m["roic"]["v"], 20 * 0.66 / 70)
        self.assertAlmostEqual(m["gpa"]["v"], 0.2)
        self.assertAlmostEqual(m["accruals"]["v"], -5 / 200)
        self.assertAlmostEqual(m["piotroski"]["v"], 0.75)
        neg = Q.fundamental_metrics({**f, "equity": -5.0, "piotroski_max": 3}, None, False, None)
        self.assertIsNone(neg["bp"]["v"])
        self.assertIsNone(neg["roe"]["v"])
        self.assertIsNone(neg["ey"]["v"])                                      # no market cap: missing, not 0
        self.assertIsNone(neg["piotroski"]["v"])                               # 3 tests only
        bank = Q.fundamental_metrics(f, 100.0, True, None)
        self.assertIsNone(bank["gpa"]["v"])
        self.assertIn("financeiras", bank["gpa"]["why"])
        self.assertIsNotNone(bank["roe"]["v"])
        self.assertTrue(all(v["v"] is None for v in Q.fundamental_metrics(None, 100.0, False, None).values()))

    def test_price_metrics(self):
        bench = series(600, 0.0004, 0.008)
        s = series(600, 0.001, 0.012, divs=[["2026-05-04", 2.0], ["2024-01-02", 9.0]])
        m = Q.price_metrics(s, bench, "2026-11-13")
        self.assertGreater(m["mom_6_1"]["v"], 0)
        self.assertGreater(m["mom_12_1"]["v"], m["mom_6_1"]["v"])
        self.assertAlmostEqual(m["dy"]["v"], 2.0 / s["close"][-1])             # only the last 12 months
        self.assertGreater(m["vol_1y"]["v"], 0.1)
        self.assertIsNotNone(m["beta"]["v"])
        stale = Q.price_metrics(series(600, 0.001, end=date(2026, 10, 1)), bench, "2026-11-13")
        self.assertTrue(all(v["v"] is None for v in stale.values()))
        short = Q.price_metrics(series(100, 0.001), bench, "2026-11-13")
        self.assertIsNone(short["mom_12_1"]["v"])
        self.assertIsNone(short["vol_1y"]["v"])                                # < MIN_OBS sessions
        nodiv = Q.price_metrics({k: v for k, v in series(300, 0.001).items() if k != "divs"}, None, "2026-11-13")
        self.assertIsNone(nodiv["dy"]["v"])
        self.assertIsNone(nodiv["beta"]["v"])

    def test_revision_metrics(self):
        snap = {"ingested_at": "2026-11-17T10:00:00Z", "periods": {"fy1": {"label": "FY2026", "eps_rev_90d": 0.05,
                                                                           "eps_rev_30d": -0.01, "eps_n": 8, "up_30d": 3, "down_30d": 1}}}
        m = Q.revision_metrics(snap)
        self.assertAlmostEqual(m["rev_breadth"]["v"], 0.25)
        self.assertAlmostEqual(m["eps_rev_90d"]["v"], 0.05)
        none = Q.revision_metrics(None, "sem cobertura")
        self.assertTrue(all(v["v"] is None and v["why"] == "sem cobertura" for v in none.values()))


def fake_members(code, force=False):
    rows = [{"ticker": f"MAT{i}3", "name": f"MAT{i}", "weight": 0.05 - i * 0.001, "sector": {"id": "mat", "pt": "Materiais Básicos", "en": "Basic Materials"}}
            for i in range(8)]
    rows += [{"ticker": f"FIN{i}4", "name": f"FIN{i}", "weight": 0.02, "sector": {"id": "fin", "pt": "Financeiro", "en": "Financials"}} for i in range(4)]
    return rows, [{"ticker": "MAT03", "name": "MAT0", "reason": "class", "kept": "MAT03"}], \
        {"index": code, "name": "Ibovespa", "date": "2026-11-17", "count": 13, "source": "B3", "ingested_at": "x", "stale": False}


def fake_load(tickers, fx="BRL"):
    out = {t: series(600, 0.0002 * (i + 1), 0.005 + 0.001 * i, divs=[["2026-06-01", 0.5 * i]]) for i, t in enumerate(tickers) if t != "FIN34"}
    return out, {"FIN34": "HTTP 404"}, []


def fake_fund(tickers, notes):
    f, fin = {}, {}
    for i, t in enumerate(tickers):
        f[t] = {"year": 2025, "end": "2025-12-31", "received": "2026-03-20", "cd_cvm": f"00{i}", "revenue": 100.0 + i,
                "gp": 30.0 + i, "ebit": 10.0 + i, "ni": 5.0 + i, "ni_parent": 5.0 + i, "cfo": 6.0 + i * 0.5, "ta": 300.0,
                "equity": 80.0 + 3 * i, "debt": 40.0, "cash": 10.0, "piotroski": 3 + i % 5, "piotroski_max": 9}
        fin[t] = t.startswith("FIN")
    return f, fin, {"year": 2025, "received_max": "2026-03-31", "source": "CVM DFP 2025"}


def fake_consensus(tickers, budget=Q.YAHOO_BUDGET):
    snaps = {t: {"ingested_at": "2026-11-17T09:00:00Z", "periods": {"fy1": {"label": "FY2026", "eps_rev_90d": 0.01 * i,
                                                                             "eps_rev_30d": 0.002 * i, "eps_n": 5, "up_30d": i % 3, "down_30d": 1}}}
             for i, t in enumerate(tickers) if i % 4}
    return snaps, {t: "sem cobertura" for t in tickers if t not in snaps}, False


class Route(unittest.TestCase):
    def patches(self):
        from personalbb_worker import movers, quantdata
        return [passthrough, mock.patch.object(Q, "_members", side_effect=fake_members),
                mock.patch.object(quantdata, "load", side_effect=fake_load),
                mock.patch.object(movers, "universe", return_value=[{"ticker": f"MAT{i}3", "market_cap": 1000.0 + 50 * i} for i in range(8)]
                                  + [{"ticker": f"FIN{i}4", "market_cap": 500.0 + 10 * i} for i in range(1, 4)]),
                mock.patch.object(Q, "_fundamentals", side_effect=fake_fund),
                mock.patch.object(Q, "_consensus", side_effect=fake_consensus)]

    def run_q(self, q):
        ps = self.patches()
        for p in ps:
            p.start()
        try:
            return Q.h_qrank(q)
        finally:
            for p in reversed(ps):
                p.stop()

    def test_payload(self):
        d = self.run_q({"universe": "ibov"})
        self.assertEqual(d["universe"], "IBOV")
        self.assertEqual([p["code"] for p in d["presets"]], list(Q.PRESETS))
        self.assertEqual(d["counts"]["universe"], 12)
        self.assertEqual(len(d["rows"]) + sum(1 for x in d["dropped"] if x["reason"] == "coverage"), 12)
        self.assertEqual(d["counts"]["dropped_by_reason"].get("class"), 1)
        ranks = [r["rank"] for r in d["rows"]]
        self.assertEqual(ranks, sorted(ranks))
        r0 = d["rows"][0]
        self.assertEqual(set(r0["pillars"]), set(Q.PILLAR_IDS))
        m = r0["metrics"]["roe"]
        self.assertTrue({"v", "z", "date", "src", "status"} <= set(m))
        fin3 = next(r for r in d["rows"] + d["dropped"] if r["ticker"] == "FIN34")
        if "metrics" in fin3:                                                   # no prices: momentum missing, never 0
            self.assertIsNone(fin3["metrics"]["mom_12_1"]["v"])
            self.assertIn("preços", fin3["metrics"]["mom_12_1"]["why"])
        fin0 = next(r for r in d["rows"] if r["ticker"] == "FIN04")              # not in the brapi list: company root's cap
        self.assertAlmostEqual(fin0["metrics"]["ey"]["v"], 13.0 / 510.0)    # ni_parent 5 + 8 (9th name)
        self.assertEqual(d["vintage"]["prices"], "2026-11-13")
        self.assertEqual(d["vintage"]["fundamentals"]["year"], 2025)
        self.assertEqual(d["winsor"]["pct"], [0.05, 0.95])
        self.assertIn("target_rev", [u["key"] for u in d["unavailable"]])
        self.assertEqual(len(d["method"]), 2)
        self.assertTrue(any("modelo-quantamental-v3" in c[0] for c in d["caveats"]))
        self.assertFalse(d["stale"])
        self.assertIsNotNone(d["median_coverage"])
        json.dumps(d)                                                          # serialisable

    def test_weights_and_top(self):
        d = self.run_q({"universe": "IBOV", "weights": "0,0,1,0,0", "sector_neutral": "0", "top": "3"})
        self.assertEqual(len(d["rows"]), 3)
        self.assertFalse(d["sector_neutral"])
        moms = [r["pillars"]["momentum"]["score"] for r in d["rows"]]
        self.assertEqual(moms, sorted(moms, reverse=True))                     # momentum alone decides the order
        self.assertEqual(d["rows"][0]["composite"], moms[0])

    def test_bad_parameters(self):
        for q in ({"universe": "XXXX"}, {"universe": "IBRA"}, {"weights": "1,1,1"}, {"weights": "a,1,1,1,1"},
                  {"weights": "0,0,0,0,0"}, {"weights": "-1,1,1,1,1"}, {"weights": "1,1,1,1,nan"},
                  {"sector_neutral": "maybe"}, {"top": "0"}, {"top": "x"}, {"top": "999"}):
            with self.subTest(q=q), self.assertRaises(ValueError):
                Q.h_qrank(q)


class AiNote(unittest.TestCase):
    def setUp(self):
        _isolation.ai_consent()
        stocks = universe()
        self.data = {"universe": "IBOV", "stocks": stocks}

    def raw(self, code, refresh=False):
        return self.data, "2026-11-17T12:00:00+00:00", False

    def test_without_key_is_disabled(self):
        with mock.patch.object(Q, "raw", side_effect=self.raw), \
                mock.patch.object(Q.ai, "_key", side_effect=ValueError("sem chave ANTHROPIC_API_KEY")):
            self.assertEqual(Q.h_qrank_ai({"ticker": "MAT33", "universe": "IBOV"}), {"disabled": "sem chave ANTHROPIC_API_KEY"})

    def test_unknown_ticker_and_bad_body(self):
        with mock.patch.object(Q, "raw", side_effect=self.raw):
            with self.assertRaises(LookupError):
                Q.h_qrank_ai({"ticker": "ZZZZ3", "universe": "IBOV"})
            with self.assertRaises(ValueError):
                Q.h_qrank_ai({"ticker": ""})
            with self.assertRaises(ValueError):
                Q.h_qrank_ai({"ticker": "MAT33", "universe": "NOPE"})

    def test_note_is_cached_and_uses_the_row_only(self):
        reply = {"summary": "s", "drivers": ["value"], "drags": ["low risk"], "gaps": []}
        msg = {"content": [{"type": "text", "text": json.dumps(reply)}], "_cost": 0.0004, "stop_reason": "end_turn"}
        with mock.patch.object(Q, "raw", side_effect=self.raw), mock.patch.object(Q.ai, "_key", return_value="k"), \
                mock.patch.object(Q.ai, "call", return_value=msg) as call:
            first = Q.h_qrank_ai({"ticker": "MAT53", "universe": "IBOV", "lang": "en"})
            second = Q.h_qrank_ai({"ticker": "MAT53", "universe": "IBOV", "lang": "en"})
            other_lang = Q.h_qrank_ai({"ticker": "MAT53", "universe": "IBOV", "lang": "pt"})
        self.assertFalse(first["cached"])
        self.assertTrue(second["cached"])
        self.assertFalse(other_lang["cached"])
        self.assertEqual(call.call_count, 2)
        self.assertEqual(first["drivers"], ["value"])
        body = call.call_args_list[0][0][1]
        self.assertEqual(body["model"], "claude-haiku-5-5")
        self.assertEqual(body["output_config"]["format"]["type"], "json_schema")
        text = body["messages"][0]["content"]
        self.assertIn("MAT53", text)
        self.assertNotIn("MAT73", text)                                        # only that row's numbers
        self.assertIn("English", body["system"][0]["text"])


class Wiring(unittest.TestCase):
    def test_routes_documented(self):
        self.assertEqual(apidoc.audit([Q]), [])
        self.assertEqual([p for p, _ in Q.ROUTES_GET], [r"^/api/qrank$"])
        self.assertEqual([p for p, _ in Q.ROUTES_POST], [r"^/api/qrank/ai$"])


if __name__ == "__main__":
    unittest.main()
