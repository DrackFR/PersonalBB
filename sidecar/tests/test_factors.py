"""FACT: long–short legs, factor signs on constructed data (VALUE/EP included), OLS, month handling, no look-ahead in
the point-in-time signals, and the handler in both universe modes (offline)."""

from _isolation import TMP as _TMP  # noqa: F401

import random
import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import factors as F
from personalbb_worker import pitshares, quantdata, store


def _bdays(start: date, end: date) -> list[str]:
    out, d = [], start
    while d <= end:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def _reset_pit():
    conn = pitshares.db()
    for t in ("pit_shares", "pit_fund", "pit_company", "pit_listing", "pit_loaded"):
        conn.execute(f"DELETE FROM {t}")
    conn.commit()
    pitshares._bump()


class PureTest(unittest.TestCase):
    def test_month_add(self):
        self.assertEqual(F.month_add("2024-01", -1), "2023-12")
        self.assertEqual(F.month_add("2024-11", 14), "2026-01")
        self.assertEqual(F.month_add("2024-03", -12), "2023-03")

    def test_long_short_legs(self):
        sig = {f"S{i}": float(i) for i in range(30)}
        ret = {f"S{i}": i / 100 for i in range(30)}
        hi, n = F.long_short(sig, ret, True)          # top 9 minus bottom 9
        self.assertEqual(n, 30)
        self.assertAlmostEqual(hi, (sum(range(21, 30)) - sum(range(9))) / 9 / 100)
        lo, _ = F.long_short(sig, ret, False)
        self.assertAlmostEqual(lo, -hi)
        self.assertEqual(F.long_short({"A": 1.0}, {"A": 0.1}, True), (None, 1))

    def test_ols_recovers_exact_betas(self):
        rng = random.Random(1)
        X = [[1.0, rng.gauss(0, 0.05), rng.gauss(0, 0.03)] for _ in range(60)]
        y = [0.002 + 0.9 * r[1] - 0.4 * r[2] for r in X]
        reg = F.ols(y, X)
        for b, ref in zip(reg["beta"], (0.002, 0.9, -0.4)):
            self.assertAlmostEqual(b, ref, places=10)
        self.assertAlmostEqual(reg["r2"], 1.0, places=10)
        y = [v + rng.gauss(0, 0.01) for v in y]
        reg = F.ols(y, X)
        self.assertGreater(reg["t"][1], 5)
        self.assertLess(reg["r2"], 1)

    def test_summary(self):
        s = F.summary([0.01, -0.02, 0.03, 0.0])
        self.assertAlmostEqual(s["ann"], 0.005 * 12)
        self.assertEqual(s["hit"], 0.5)
        self.assertAlmostEqual(s["cum"], 1.01 * 0.98 * 1.03 - 1)

    def test_value_and_ep_leg_signs(self):
        months = ["2024-01", "2024-02"]
        # 36 stocks: cheap (high B/P) ones rise next month; 6 have negative book / losses and must be left out.
        pts = {f"S{i}": {"2024-01": {"tr": 1.0, "close": 1.0, "date": "2024-01-31", "n": 200, "vol": 0.2},
                         "2024-02": {"tr": 1.0 + i / 1000, "close": 1.0, "date": "2024-02-29", "n": 200, "vol": 0.2}}
               for i in range(36)}
        fund = {f"S{i}": {"2024-01": {"mcap": 1e9 * (36 - i), "bp": (i - 5.5) / 10, "ep": (i - 5.5) / 100}} for i in range(36)}
        row = F.factor_returns(pts, {}, {}, months, fund)[0]
        self.assertGreater(row["VALUE"], 0)                       # high B/P long, low B/P short
        self.assertGreater(row["EP"], 0)
        self.assertEqual(row["n_VALUE"], 30)                      # B/P ≤ 0 excluded
        self.assertEqual(row["n_EP"], 30)
        k = int(30 * F.TOP_FRAC)
        self.assertAlmostEqual(row["VALUE"], (sum(range(27, 36)) - sum(range(6, 6 + k))) / k / 1000)
        self.assertGreater(row["SMB"], 0)                          # point-in-time cap: small = high i here
        self.assertEqual(row["n_SMB_pit"], 36)
        # Flip the sign of the signal: the leg follows.
        fund = {t: {"2024-01": {**v["2024-01"], "bp": 1 / (1 + int(t[1:]))}} for t, v in fund.items()}
        self.assertLess(F.factor_returns(pts, {}, {}, months, fund)[0]["VALUE"], 0)

    def test_members_and_delisting_return(self):
        months = ["2024-01", "2024-02"]
        pts = {f"S{i}": {"2024-01": {"tr": 1.0, "close": 1.0, "date": "2024-01-31", "n": 200, "vol": 0.1 + i / 100},
                         "2024-02": {"tr": 1.01, "close": 1.0, "date": "2024-02-29", "n": 200, "vol": 0.2}} for i in range(25)}
        pts["GONE3"] = {"2024-01": {"tr": 2.0, "close": 2.0, "date": "2024-01-31", "n": 200, "vol": 0.9}}
        rows = F.factor_returns(pts, {}, {}, months, members={"2024-01": set(pts) - {"S0"}},
                                ends={"GONE3": ("2024-02-14", 1.0)})
        self.assertEqual(rows[0]["n_LOWVOL"], 25)                  # S0 not a member; GONE3 in with its last close
        rows = F.factor_returns(pts, {}, {}, months)
        self.assertEqual(rows[0]["n_LOWVOL"], 25)                  # without ends: GONE3 dropped, S0 in


def _universe_data(n=45, months_back=40, seed=3):
    """Stocks whose monthly drift persists (momentum), with volatility ∝ index and size ∝ index."""
    rng = random.Random(seed)
    end = date.today().replace(day=1) - timedelta(days=1)
    dates = _bdays(end - timedelta(days=31 * months_back), date.today())
    data, uni = {}, []
    for k in range(n):
        drift = (k - n / 2) * 0.00004                  # persistent winners/losers → positive MOM
        vol = 0.005 + 0.0004 * k                       # high k = high vol and (below) big
        tr, p = [], 10.0
        for _ in dates:
            p *= 1 + drift + rng.gauss(0, vol)
            tr.append(p)
        t = f"S{k:02d}3"
        data[t] = {"ticker": t, "kind": "br", "currency": "BRL", "dates": dates, "close": tr, "tr": tr, "divs": [],
                   "sources": ["test"], "notes": []}
        uni.append({"ticker": t, "name": t, "market_cap": 1e9 * (k + 1), "traded": 1e7 * (n - k), "sector": None})
    ibov = [100_000 * (1.004 ** (i / 21)) for i in range(len(dates))]
    bvsp = {"ticker": "^BVSP", "kind": "index", "currency": "BRL", "dates": dates, "close": ibov, "tr": ibov, "divs": [],
            "sources": ["test"], "notes": []}
    return dates, data, uni, bvsp


def _offline(data, uni, bvsp, dates, hold):
    def load(tickers, fx="BRL"):
        return {t: data[t] for t in tickers if t in data}, {}, []
    return [mock.patch.object(quantdata, "universe", return_value=uni),
            mock.patch.object(quantdata, "pit_pool", return_value=uni),
            mock.patch.object(quantdata, "class_tickers", return_value=[]),
            mock.patch.object(quantdata, "load", side_effect=load),
            mock.patch.object(quantdata, "series", return_value=bvsp),
            mock.patch.object(quantdata, "cdi_rates", return_value={d: 0.0004 for d in dates}),
            mock.patch.object(quantdata, "ledger_weights", return_value=hold),
            mock.patch.object(pitshares, "ensure", return_value=[]),
            mock.patch.object(F, "_events", side_effect=lambda ts: {t: [] for t in ts})]


class HandlerTest(unittest.TestCase):
    def setUp(self):
        _reset_pit()
        store.db().execute("DELETE FROM kv WHERE k LIKE 'fact:%'")
        store.db().commit()

    def test_fact_end_to_end(self):
        dates, data, uni, bvsp = _universe_data()
        hold = {"weights": {"S403": 0.6, "S053": 0.4}, "values": {}, "excluded": [], "errors": {}}
        patches = _offline(data, uni, bvsp, dates, hold)
        for p in patches:
            p.start()
        try:
            r = F.h_fact({"n": "45", "window": "5Y"})
            again = F.h_fact({"n": "45", "window": "5Y"})
            self.assertEqual(quantdata.universe.call_count, 1)        # the panel is cached
        finally:
            for p in patches:
                p.stop()
        self.assertEqual(again["months"], r["months"])
        self.assertEqual(r["mode"], "TODAY")
        st = {s["id"]: s for s in r["stats"]}
        self.assertGreater(st["MOM"]["ann"], 0)                       # persistent drifts → winners keep winning
        self.assertLess(st["LOWVOL"]["ann"], 0)                       # here the low-vol stocks are the low-drift ones
        self.assertEqual(r["factors"], ["MKT", "MOM", "LOWVOL", "SMB", "VALUE", "EP"])
        self.assertEqual(st["VALUE"]["n"], 0)                         # no CVM data offline: no value factor
        self.assertEqual(len(r["cum"]["MOM"]), r["months"])
        self.assertAlmostEqual(r["corr"][0][0], 1.0)
        self.assertIn("B/P", r["value_note"])
        ex = r["exposures"]
        self.assertGreaterEqual(ex["n_months"], 12)
        self.assertEqual([c["factor"] for c in ex["coef"]], ["ALPHA", "MKT", "SMB", "MOM", "LOWVOL"])   # VALUE dropped
        self.assertIsNotNone(ex["r2"])
        # The first ranked month needs 12 months of history for momentum: MOM starts later than LOWVOL.
        first = {f: next(row["month"] for row in r["rows"] if row.get(f) is not None) for f in ("MOM", "LOWVOL")}
        self.assertGreater(first["MOM"], first["LOWVOL"])

    def test_fact_point_in_time_mode(self):
        dates, data, uni, bvsp = _universe_data()
        # Every synthetic stock is a listed company (FCA rows for the last years); S44 left the exchange a year ago.
        y0 = date.today().year
        gone = (date.today() - timedelta(days=365)).isoformat()
        for k in range(45):
            t, cd = f"S{k:02d}3", str(1000 + k)
            for y in range(y0 - 4, y0 + 1):
                pitshares.db().execute("INSERT OR REPLACE INTO pit_listing VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                                       (f"C{cd}", cd, y, "ON", "", t, "2000-01-01", gone if k == 44 else None, None, None, t))
        cut = sum(1 for d in data["S443"]["dates"] if d <= gone)
        data["S443"] = {**data["S443"], "dates": data["S443"]["dates"][:cut], "close": data["S443"]["close"][:cut],
                        "tr": data["S443"]["tr"][:cut]}
        pitshares.db().commit()
        pitshares._bump()
        hold = {"weights": {}, "values": {}, "excluded": [], "errors": {}}
        patches = _offline(data, uni, bvsp, dates, hold)
        for p in patches:
            p.start()
        try:
            r = F.h_fact({"n": "40", "window": "5Y", "mode": "PIT"})
        finally:
            for p in patches:
                p.stop()
        self.assertEqual(r["mode"], "PIT")
        self.assertTrue(r["coverage"])
        last = r["coverage"][-1]
        self.assertEqual((last["members"], last["priced"], last["universe"]), (44, 44, 40))   # S44 gone, top 40 kept
        early = r["coverage"][0]
        self.assertEqual(early["members"], 45)
        self.assertTrue(any("PIT" in b or "ponto-no-tempo" in b for b in r["biases"]))
        self.assertTrue(r["exposures"].get("empty"))

    def test_size_uses_close_ratio_point_in_time(self):
        months = ["2024-01", "2024-02"]
        pts = {f"S{i}": {"2024-01": {"tr": 1.0, "close": 1.0 + i, "n": 200, "vol": 0.2},
                         "2024-02": {"tr": 1.0 + (0.01 if i < 10 else 0.0), "close": 1.0, "n": 200, "vol": 0.2}}
               for i in range(30)}
        # Same market cap today and same close today: size at m = close_m only → S0..S8 smallest.
        rows = F.factor_returns(pts, {t: 1e9 for t in pts}, {t: 1.0 for t in pts}, months)
        self.assertAlmostEqual(rows[0]["SMB"], 0.01)
        self.assertIsNone(rows[0]["MOM"])                              # no 12-month history


class NoLookAheadTest(unittest.TestCase):
    """Rewriting or adding filings received after a formation date must not change the signals of that date."""

    def setUp(self):
        _reset_pit()
        self.months = ["2024-01", "2024-02", "2024-03", "2024-04", "2024-05", "2024-06", "2024-07"]
        self.month_end = {m: f"{m}-{28 if m.endswith('02') else 30:02d}" for m in self.months}
        self.tickers = [f"V{i:02d}3" for i in range(25)]
        rows = []
        for i, t in enumerate(self.tickers):
            cd = str(500 + i)
            pitshares.db().execute("INSERT OR REPLACE INTO pit_listing VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                                   (f"C{cd}", cd, 2024, "ON", "", t, "2000-01-01", None, None, None, t))
            rows += [{"cd_cvm": cd, "cnpj": f"C{cd}", "doc": "DFP", "dt_refer": "2023-12-31", "versao": 1, "dt_receb": "2024-02-20",
                      "qt_on": 1e6 * (i + 1), "qt_pn": 0.0, "qt_total": 1e6 * (i + 1), "tes_on": 0.0, "tes_pn": 0.0, "tes_total": 0.0}]
            pitshares.db().execute("INSERT OR REPLACE INTO pit_fund VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                                   (cd, "DFP", "2023-12-31", 1, "2024-02-20", "con", 5e6 * (i + 1), 5e6 * (i + 1),
                                    1e6 * (25 - i), 1e6 * (25 - i), "2023-01-01", "t"))
        pitshares.store_shares(rows)
        pitshares.db().commit()
        pitshares._bump()
        self.points = {t: {m: {"tr": 1.0, "close": 10.0 + i, "date": self.month_end[m], "n": 200, "vol": 0.2}
                           for m in self.months} for i, t in enumerate(self.tickers)}

    def signals(self):
        cand = {m: set(self.tickers) for m in self.months}
        fund, _ = F.pit_signals(pitshares.pit(), self.points, {}, {}, self.months, self.month_end, cand)
        return fund

    def test_future_filings_do_not_change_past_values(self):
        before = self.signals()
        self.assertNotIn("2024-01", before[self.tickers[0]])           # nothing received before 2024-02-20
        self.assertIn("2024-02", before[self.tickers[0]])
        # Rewrite the future: a restated DFP version and a new ITR (both received 2024-05-20), with wild numbers.
        for i, _ in enumerate(self.tickers):
            cd = str(500 + i)
            pitshares.store_shares([{"cd_cvm": cd, "cnpj": f"C{cd}", "doc": d, "dt_refer": ref, "versao": v, "dt_receb": "2024-05-20",
                                     "qt_on": 7e6 * (25 - i), "qt_pn": 0.0, "qt_total": 7e6 * (25 - i), "tes_on": 0.0,
                                     "tes_pn": 0.0, "tes_total": 0.0} for d, ref, v in (("DFP", "2023-12-31", 2), ("ITR", "2024-03-31", 1))])
            for d, ref, v in (("DFP", "2023-12-31", 2), ("ITR", "2024-03-31", 1)):
                pitshares.db().execute("INSERT OR REPLACE INTO pit_fund VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                                       (cd, d, ref, v, "2024-05-20", "con", -1e9, -1e9, 9e9 * (i + 1), 9e9 * (i + 1),
                                        "2023-01-01" if d == "DFP" else "2024-01-01", "t"))
        pitshares.db().commit()
        pitshares._bump()
        after = self.signals()
        for t in self.tickers:
            for m in ("2024-02", "2024-03", "2024-04"):                  # formation dates before 2024-05-21
                self.assertEqual(before[t][m], after[t][m], (t, m))
        changed = sum(before[t].get("2024-05") != after[t].get("2024-05") for t in self.tickers)
        self.assertEqual(changed, len(self.tickers))                     # the new figures count from the day after receipt
        # A factor month formed at April's end is identical; May's is not.
        months = ["2024-04", "2024-05"]
        pts = {t: {"2024-04": {**self.points[t]["2024-04"]}, "2024-05": {**self.points[t]["2024-05"], "tr": 1.0 + i / 100}}
               for i, t in enumerate(self.tickers)}
        self.assertEqual(F.factor_returns(pts, {}, {}, months, before)[0]["VALUE"],
                         F.factor_returns(pts, {}, {}, months, after)[0]["VALUE"])


if __name__ == "__main__":
    unittest.main()
