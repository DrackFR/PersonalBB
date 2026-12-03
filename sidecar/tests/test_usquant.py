"""US quant scores (usquant.py) and the score snapshots behind the RMST 1-month change. Offline: Yahoo answers, prices,
the S&P 500 GICS list and FX are stand-ins built here."""

from _isolation import TMP as _TMP  # noqa: F401

import math
import threading
import time
import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import qrank, store, usquant as uq
from personalbb_worker.net import SourceError

FETCHED = "2026-12-02T15:00:00Z"
LAST = date(2026, 12, 2)


def _days(n: int, end: date = LAST) -> list[str]:
    out, d = [], end
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d -= timedelta(days=1)
    return out[::-1]


DATES = _days(640)


def series(k: float, amp: float = 0.01, dates=DATES, divs=()) -> dict:
    """A deterministic daily path: drift grows with k, noise amplitude amp (volatility)."""
    close = [100 * math.exp(0.0004 * k * i + amp * math.sin(i * 1.7 + k)) for i in range(len(dates))]
    return {"dates": list(dates), "close": close, "tr": list(close), "divs": [list(x) for x in divs]}


def res(k: float, fin_ccy="USD", ccy="USD", eps=5.0) -> dict:
    """A quoteSummary answer whose quality, value and revision inputs all improve with k."""
    def r(x):
        return {"raw": x}
    trend = [{"period": "0y", "endDate": "2027-06-30",
              "epsTrend": {"current": r(eps * (1 + 0.02 * k)), "7daysAgo": r(eps * (1 + 0.015 * k)),
                           "30daysAgo": r(eps * (1 + 0.01 * k)), "60daysAgo": r(eps), "90daysAgo": r(eps * 0.98),
                           "epsTrendCurrency": "USD"},
              "earningsEstimate": {"numberOfAnalysts": r(10), "avg": r(eps)},
              "epsRevisions": {"upLast30days": r(k), "downLast30days": r(1)}},
             {"period": "+1y", "endDate": "2028-06-30",
              "epsTrend": {"current": r(eps * 1.2), "7daysAgo": r(eps * 1.2), "30daysAgo": r(eps * 1.15),
                           "60daysAgo": r(eps * 1.1), "90daysAgo": r(eps * 1.1), "epsTrendCurrency": "USD"},
              "earningsEstimate": {"numberOfAnalysts": r(9)}}]
    return {"financialData": {"financialCurrency": fin_ccy, "returnOnEquity": r(0.1 + 0.02 * k),
                              "returnOnAssets": r(0.05 + 0.01 * k), "grossProfits": r(100 + 10 * k),
                              "totalRevenue": r(300.0), "operatingMargins": r(0.2 + 0.01 * k),
                              "operatingCashflow": r(60 + 6 * k), "freeCashflow": r(30 + 3 * k), "totalDebt": r(100.0),
                              "totalCash": r(50.0), "currentPrice": r(100.0)},
            "defaultKeyStatistics": {"netIncomeToCommon": r(50 + 5 * k)},
            "price": {"marketCap": r(1000.0), "currency": ccy, "longName": f"Company {k}"},
            "earningsTrend": {"trend": trend}}


def bal(ta=1000.0, eq=400.0) -> dict:
    return {"quarterlyTotalAssets": [["2026-09-30", ta, "USD"]], "annualTotalAssets": [["2025-12-31", ta * 0.9, "USD"]],
            "quarterlyStockholdersEquity": [["2026-09-30", eq, "USD"]]}


def raw(k: float, **kw) -> dict:
    return {"symbol": "X", "res": res(k, **kw), "fetched": FETCHED, "px": series(k, 0.005 + 0.002 * k), "bal": bal(),
            "errors": []}


class Stubs:
    """Patches usquant's inputs: names -> raw inputs, the benchmark, the GICS list and FX."""

    def __init__(self, case: unittest.TestCase, names: dict[str, dict], gics=None, fx=None, bench=True):
        self.calls: list[str] = []
        self.names = names

        def fetch(t):
            self.calls.append(t)
            if t not in self.names:
                return {"error": f"{t}: sem dados (teste)", "errors": [f"{t}: sem dados (teste)"]}
            return self.names[t]

        def b():
            if not bench:
                raise SourceError("Yahoo Finance", "offline")
            return series(1, 0.008)
        for name, fn in (("_fetch_name", fetch), ("_fetch_bench", b), ("_gics", lambda: (gics or {}, None)),
                         ("_fx", fx or (lambda a, c: 1.0 if not a or a == c else 0.03))):
            p = mock.patch.object(uq, name, fn)
            p.start()
            case.addCleanup(p.stop)


class Base(unittest.TestCase):
    def setUp(self):
        conn = store.db()
        conn.execute("DELETE FROM kv WHERE k LIKE 'usquant:%'")
        conn.commit()
        uq.snap_db().execute("DELETE FROM rms_quant_snap")
        uq.snap_db().commit()
        uq._jobs.clear()


# ------------------------------------------------------------------ pure metrics

class MetricsTest(unittest.TestCase):
    def test_fundamentals_ratios_and_fx(self):
        m = uq.fundamental_metrics(res(0), bal(1000, 400), 1.0, 1.0, False, "2026-12-02")
        v = {k: x["v"] for k, x in m.items()}
        self.assertAlmostEqual(v["roe"], 0.1)
        self.assertAlmostEqual(v["ey"], 50 / 1000)
        self.assertAlmostEqual(v["bp"], 400 / 1000)
        self.assertAlmostEqual(v["gpa"], 100 / 1000)
        self.assertAlmostEqual(v["accruals"], (50 - 60) / 1000)
        self.assertAlmostEqual(v["roic"], 0.2 * 300 * (1 - uq.TAX_RATE) / (400 + 100 - 50))
        self.assertAlmostEqual(v["ebit_ev"], 0.2 * 300 / (1000 + 50))
        self.assertAlmostEqual(v["fcf_y"], 30 / 1000)
        # an ADR: statements in TWD, quote in USD — price ratios converted, ratios inside the statements not
        m = uq.fundamental_metrics(res(0, fin_ccy="TWD"), bal(1000, 400), 0.03, 1.0, False, "2026-12-02")
        self.assertAlmostEqual(m["ey"]["v"], 50 * 0.03 / 1000)
        self.assertAlmostEqual(m["gpa"]["v"], 0.1)
        m = uq.fundamental_metrics(res(0, fin_ccy="TWD"), bal(), None, 1.0, False, "2026-12-02")
        self.assertIsNone(m["ey"]["v"])
        self.assertIn("FX", m["ey"]["why"])
        # one month back: the market cap moves with the price (scale), fundamentals do not
        m = uq.fundamental_metrics(res(0), bal(), 1.0, 0.8, False, "2026-11-03")
        self.assertAlmostEqual(m["ey"]["v"], 50 / 800)
        # financials: ROIC, gross profitability, accruals, EBIT/EV and FCF yield not applicable
        m = uq.fundamental_metrics(res(0), bal(), 1.0, 1.0, True, "2026-12-02")
        for k in uq.NOT_FOR_FINANCIALS:
            self.assertIsNone(m[k]["v"], k)
            self.assertIn("financials", m[k]["why"])
        self.assertIsNotNone(m["roe"]["v"])
        self.assertEqual(sorted(uq.NOT_FOR_FINANCIALS), ["accruals", "ebit_ev", "fcf_y", "gpa", "roic"])

    def test_revisions_now_and_one_month_back(self):
        from personalbb_worker import eeg
        view = eeg.parse(res(2), FETCHED)
        now = uq.revision_metrics(view, LAST, 0)
        self.assertAlmostEqual(now["eps_rev_30d"]["v"], 1.04 / 1.02 - 1)
        self.assertAlmostEqual(now["eps_rev_90d"]["v"], 1.04 / 0.98 - 1)
        self.assertAlmostEqual(now["rev_breadth"]["v"], (2 - 1) / 10)
        then = uq.revision_metrics(view, LAST, 30)
        self.assertAlmostEqual(then["eps_rev_30d"]["v"], 1.02 / 1.0 - 1)
        self.assertAlmostEqual(then["eps_rev_90d"]["v"], 1.02 / 0.98 - 1)  # 60 days: the trend stops at 90 days
        self.assertIsNone(then["rev_breadth"]["v"])
        # forward 12M EPS: FY1 and FY2 weighted by the share of FY1 still ahead
        w = (date(2027, 6, 30) - LAST).days / 365
        self.assertAlmostEqual(uq.forward_eps(view, LAST, 0, LAST), w * 5 * 1.04 + (1 - w) * 6)

    def test_name_metrics_then(self):
        r = raw(1)
        then = DATES[-1 - uq.LAG_SESSIONS]
        bench = series(1, 0.008)
        now, prev = uq.name_metrics(r, bench, DATES[-1], then, False, 1.0)
        self.assertEqual(set(now), set(uq.METRIC_KEYS))
        self.assertEqual(set(prev), set(uq.METRIC_KEYS))
        scale = r["px"]["close"][-1 - uq.LAG_SESSIONS] / r["px"]["close"][-1]
        self.assertAlmostEqual(prev["ey"]["v"], 55 / (1000 * scale))
        for k in ("roe", "roa", "roic", "gpa", "accruals"):
            self.assertEqual(prev[k], now[k])  # quality: today's fundamentals
        want = qrank.price_metrics(uq.cut(r["px"], then), uq.cut(bench, then), then)
        for k in uq.PRICE_KEYS:
            self.assertEqual(prev[k]["v"], want[k]["v"], k)
        self.assertIsNotNone(now["beta"]["v"])
        self.assertIn("^GSPC", now["beta"]["src"])
        self.assertIsNotNone(prev["fey"]["v"])

    def test_zscore_rows_match_qrank_score(self):
        """The shared scorer gives PLUTO's composite for its own metrics (equal weights)."""
        stocks = []
        for i in range(12):
            m = {k: {"v": (i * 7 % 11) * 0.01 + j * 0.001} for j, k in enumerate(qrank.METRIC_KEYS)}
            m["piotroski"] = {"v": None}
            stocks.append({"ticker": f"T{i:02d}3", "sector": {"id": "a" if i < 6 else "b"}, "financial": i == 3,
                           "metrics": m})
        mine, fb = uq.zscore_rows(stocks, qrank.METRICS, qrank.MIN_METRIC, True)
        ref = qrank.score(stocks, {p: 1.0 for p in qrank.PILLAR_IDS}, True)
        for row in ref["rows"]:
            self.assertAlmostEqual(mine[row["ticker"]]["triage"], row["composite"])
            for pid in qrank.PILLAR_IDS:
                self.assertEqual(mine[row["ticker"]][pid] is None, row["pillars"][pid]["score"] is None)
        self.assertEqual(fb, {})

    def test_spx_spellings(self):
        for s in ("S&P 500", "s&p500", "SPX", "SP500", "^GSPC", "sp 500"):
            self.assertTrue(uq.is_spx(s), s)
        self.assertFalse(uq.is_spx("IBOV"))


# ------------------------------------------------------------------ universes, background assembly

GICS = {**{f"T{i}": {"name": f"T{i}", "sector": "Information Technology", "sub": "Semis"} for i in range(10)},
        "BANK": {"name": "Bank", "sector": "Financials", "sub": "Banks"},
        **{f"F{i}": {"name": f"F{i}", "sector": "Financials", "sub": "Banks"} for i in range(4)}}


class UniverseTest(Base):
    def test_peer_group_scores_then_and_cache(self):
        names = {"AAA.US": raw(5), "BBB.US": raw(1), "CCC.US": raw(2), "DDD.US": raw(3)}
        st = Stubs(self, names)
        r = uq.universe("AAA.US", ["AAA.US", "BBB.US", "CCC.US", "DDD.US"])
        self.assertTrue(r["ok"], r["notes"])
        self.assertFalse(r["pending"])
        self.assertEqual((r["kind"], r["key"]), ("group", "US:GRP:AAA.US,BBB.US,CCC.US,DDD.US"))
        self.assertEqual(r["n_scored"], 4)
        a = r["scores"]["AAA.US"]
        for p in ("triage", "value", "quality", "momentum", "revisions"):
            self.assertGreater(a[p], 0, p)  # best on every input
        self.assertEqual(r["then_date"], DATES[-1 - uq.LAG_SESSIONS])
        self.assertIsNotNone(r["then"]["AAA.US"]["momentum"])
        self.assertAlmostEqual(r["then"]["AAA.US"]["quality"], a["quality"])
        # cached: a second read downloads nothing
        n = len(st.calls)
        r2 = uq.universe("AAA.US", ["BBB.US", "CCC.US", "DDD.US"])
        self.assertEqual(len(st.calls), n)
        self.assertEqual(r2["epoch"], r["epoch"])

    def test_spx_sector_members_and_financials(self):
        names = {f"T{i}.US": raw(i) for i in range(10)}
        names.update({"BANK.US": raw(3), **{f"F{i}.US": raw(i) for i in range(4)}})
        st = Stubs(self, names, gics=GICS)
        r = uq.universe("T3.US", None)
        self.assertTrue(r["ok"], r["notes"])
        self.assertEqual(r["key"], "US:SPX:Information Technology")
        self.assertEqual(r["sector"]["id"], "it")
        self.assertEqual(sorted(set(st.calls)), sorted(f"T{i}.US" for i in range(10)))  # one sector, not the index
        self.assertEqual(len(r["members"]), 10)
        # a financial: ROIC and the rest are not applicable, its quality pillar uses ROE and ROA
        r = uq.universe("BANK.US", None)
        self.assertTrue(r["ok"])
        rec = uq.cached("US:SPX:Financials")
        bank = next(s for s in rec["data"]["stocks"] if s["ticker"] == "BANK.US")
        self.assertTrue(bank["financial"])
        self.assertIsNone(bank["metrics"]["roic"]["v"])
        # not an S&P 500 member
        r = uq.universe("ZZZ.US", None)
        self.assertFalse(r["ok"])
        self.assertIn("S&P 500", r["notes"][0])

    def test_slow_assembly_runs_in_the_background(self):
        gate = threading.Event()
        names = {f"T{i}.US": raw(i) for i in range(10)}
        Stubs(self, names, gics=GICS)
        fast = uq._fetch_name

        def slow(t):
            gate.wait(5)
            return fast(t)
        with mock.patch.object(uq, "_fetch_name", slow), mock.patch.object(uq, "SECTOR_WAIT", 0.05):
            t0 = time.time()
            r = uq.universe("T1.US", None)
            self.assertLess(time.time() - t0, 2)
            self.assertFalse(r["ok"])
            self.assertTrue(r["pending"])
            self.assertEqual(r["progress"]["total"], 10)
            self.assertIn("segundo plano", r["notes"][0])
            self.assertIs(uq._start(r["key"], [], {}), uq._jobs[r["key"]])  # joined, not started twice
            gate.set()
            self.assertTrue(uq._jobs[r["key"]]["event"].wait(10))
        r = uq.universe("T1.US", None)
        self.assertTrue(r["ok"])
        self.assertFalse(r["pending"])

    def test_failed_assembly_is_not_cached_and_waits_before_retrying(self):
        st = Stubs(self, {}, bench=False)
        r = uq.universe("AAA.US", ["BBB.US", "CCC.US"])
        self.assertFalse(r["ok"])
        self.assertIn("assembly failed", " ".join(r["notes"]))
        self.assertIsNone(uq.cached(r["key"]))
        n = len(st.calls)
        uq.universe("AAA.US", ["BBB.US", "CCC.US"])
        self.assertEqual(len(st.calls), n)  # RETRY_AFTER

    def test_stale_copy_is_served_while_refreshing(self):
        names = {"AAA.US": raw(5), "BBB.US": raw(1), "CCC.US": raw(2)}
        Stubs(self, names)
        r = uq.universe("AAA.US", ["BBB.US", "CCC.US"])
        rec = uq.cached(r["key"])
        rec["epoch"] -= uq.TTL + 10
        import json
        store.kv_set(uq._cache_key(r["key"]), json.dumps(rec))
        gate = threading.Event()
        fast = uq._fetch_name
        with mock.patch.object(uq, "_fetch_name", lambda t: (gate.wait(5), fast(t))[1]), \
                mock.patch.object(uq, "REFRESH_WAIT", 0.05):
            r2 = uq.universe("AAA.US", ["BBB.US", "CCC.US"])
            self.assertTrue(r2["ok"])
            self.assertTrue(r2["pending"] and r2["stale"])
            self.assertIn("previous copy", r2["notes"][0])
            gate.set()
            uq._jobs[r["key"]]["event"].wait(10)
        self.assertGreater(uq.cached(r["key"])["epoch"], rec["epoch"])


# ------------------------------------------------------------------ snapshots

class SnapshotTest(Base):
    def test_save_base_and_pruning(self):
        day = 86400
        e0 = 1_780_000_000.0 - 1_780_000_000.0 % day + 3600  # 01:00 UTC
        sc = {"A": {"triage": 0.5, "value": 0.1, "quality": None, "momentum": 1.0, "revisions": 0.2, "lowrisk": -0.1},
              "B": {"triage": None, "value": None, "quality": None, "momentum": None, "revisions": None, "lowrisk": None}}
        self.assertTrue(uq.save_snapshot("IBOV", e0, "x", sc))
        self.assertFalse(uq.save_snapshot("IBOV", e0, "x", sc))  # same epoch: once
        n = uq.snap_db().execute("SELECT COUNT(*) FROM rms_quant_snap").fetchone()[0]
        self.assertEqual(n, 1)  # a name with no score is not stored
        # a later assembly the same UTC day replaces the earlier one
        self.assertTrue(uq.save_snapshot("IBOV", e0 + 7200, "y", sc))
        rows = uq.snap_db().execute("SELECT epoch FROM rms_quant_snap WHERE universe='IBOV'").fetchall()
        self.assertEqual([r[0] for r in rows], [e0 + 7200])
        # base: newest snapshot 28–45 days older
        sc2 = {"A": {**sc["A"], "triage": 0.9}}
        self.assertIsNone(uq.snapshot_base("IBOV", "A", e0 + 7200 + 20 * day))
        uq.save_snapshot("IBOV", e0 + 10 * day, "z", sc2)
        b = uq.snapshot_base("IBOV", "A", e0 + 40 * day)
        self.assertEqual((b["triage"], b["ingested_at"]), (0.9, "z"))  # 30 days older beats 40 days older
        self.assertEqual(uq.snapshot_base("IBOV", "A", e0 + 30 * day)["triage"], 0.5)  # the 20-day-old one is too recent
        self.assertIsNone(uq.snapshot_base("IBOV", "A", e0 + 60 * day))  # > 45 days: no "1M" base
        self.assertIsNone(uq.snapshot_base("IBXX", "A", e0 + 40 * day))
        self.assertEqual(uq.first_snapshot("IBOV"), time.strftime("%Y-%m-%d", time.gmtime(e0)))
        # anything older than KEEP_DAYS goes on the next insert
        uq.save_snapshot("IDIV", e0 + (uq.KEEP_DAYS + 20) * day, "w", sc)
        self.assertIsNone(uq.first_snapshot("IBOV"))


if __name__ == "__main__":
    unittest.main()
