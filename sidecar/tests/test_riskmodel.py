"""PBB-BR1 factor risk model (riskmodel.py) on synthetic data: build, recovery of a known structure, risk algebra."""

from _isolation import TMP as _TMP  # noqa: F401

import math
import random
import unittest
from datetime import date, timedelta

from personalbb_worker import palinalg as la
from personalbb_worker import riskmodel as rm

SECTORS = [("fin", "Financeiro", "Financials"), ("mat", "Materiais", "Materials"), ("ene", "Petróleo", "Energy"),
           ("uti", "Utilidade", "Utilities"), ("con", "Consumo", "Consumer")]


def business_days(n: int, end=date(2026, 11, 30)) -> list[str]:
    out, d = [], end
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d -= timedelta(days=1)
    return sorted(out)


def synthetic(n_assets=60, seed=7, n_days=None) -> dict:
    """Prices driven by a market factor, sector factors, a USD factor and noise, with known betas."""
    rnd = random.Random(seed)
    n = n_days or (rm.HIST + rm.WARM + rm.REFRESH)
    dates = business_days(n)
    mkt = [rnd.gauss(0.0003, 0.012) for _ in dates]
    usd = [rnd.gauss(0.0, 0.008) for _ in dates]
    spx = [rnd.gauss(0.0004, 0.010) for _ in dates]
    secf = {s[0]: [rnd.gauss(0, 0.006) for _ in dates] for s in SECTORS}
    lv = lambda rs, p0=100.0: {d: p0 * math.prod(1 + r for r in rs[:i + 1]) for i, d in enumerate(dates)}
    closes, traded, caps, fund, sector = {}, {}, {}, {}, {}
    betas = {}
    for i in range(n_assets):
        t = f"TST{i:02d}3"
        s = SECTORS[i % len(SECTORS)]
        b = 0.6 + 0.8 * rnd.random()
        fxb = rnd.uniform(-0.4, 0.4)
        vol = 0.008 + 0.012 * rnd.random()
        rs = [b * m + secf[s[0]][k] + fxb * u + rnd.gauss(0, vol) for k, (m, u) in enumerate(zip(mkt, usd))]
        closes[t] = lv(rs, 10 + 40 * rnd.random())
        traded[t] = {d: 1e6 * (1 + i) * (0.5 + rnd.random()) for d in dates}
        caps[t] = 1e9 * (1 + i)
        fund[t] = {"VALUE": 0.3 + rnd.random(), "EY": rnd.uniform(-0.05, 0.15), "DY": rnd.uniform(0, 0.1),
                   "PROFIT": rnd.uniform(0, 0.3), "GROWTH": rnd.uniform(-0.1, 0.3)}
        sector[t] = s
        betas[t] = (b, fxb, vol)
    return {"dates": dates, "bench": lv(mkt, 100000), "usd": lv(usd, 5.0), "spx": lv(spx, 4000), "closes": closes,
            "traded": traded, "universe": list(closes), "caps": caps, "fund": fund, "sector": sector, "truth": betas,
            "series": {"mkt": mkt, "usd": usd, "spx": spx}}


class StatsTest(unittest.TestCase):
    def test_standardize_weighted_mean_and_truncation(self):
        raw = {f"A{i}": float(i) for i in range(20)}
        raw["OUT"] = 1e6                              # an outlier is clipped, not allowed to set the scale
        caps = {k: 1.0 for k in raw}
        z, st = rm.standardize(raw, caps, list(raw))
        self.assertTrue(st["ok"])
        self.assertLessEqual(max(z.values()), rm.TRUNC)
        self.assertAlmostEqual(sum(z[k] for k in raw) / len(raw), 0.0, delta=0.25)
        self.assertEqual(rm.apply_stats(None, st), 0.0)

    def test_ols_and_shrink(self):
        rnd = random.Random(1)
        x = [rnd.gauss(0, 1) for _ in range(300)]
        y = [2 * a + rnd.gauss(0, 0.1) for a in x]
        fit = rm.ols(y, [x])
        self.assertAlmostEqual(fit["b"][0], 2.0, delta=0.02)
        self.assertAlmostEqual(rm.shrink(2.0, 0.0, 0.0, 0.5), 2.0)
        self.assertAlmostEqual(rm.shrink(2.0, 0.5, 0.0, 0.5), 1.0)

    def test_linalg(self):
        A = [[4.0, 1.0], [1.0, 3.0]]
        x = la.solve_spd(A, [1.0, 2.0])
        self.assertAlmostEqual(4 * x[0] + x[1], 1.0)
        self.assertAlmostEqual(x[0] + 3 * x[1], 2.0)
        inv = la.inverse_spd(A)
        self.assertAlmostEqual(inv[0][0] * 4 + inv[0][1] * 1, 1.0)
        cov = la.ewma_cov([[1.0, 0.0], [0.0, 1.0]], 1e9)
        self.assertAlmostEqual(cov[0][0], 0.5)


class BuildTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = synthetic()
        cls.model = rm.build(cls.data)

    def test_shape(self):
        m = self.model
        fids = [f["id"] for f in m["factors"]]
        self.assertEqual(fids[:3], ["MKT", "SPX", "USD"])
        self.assertEqual(len([f for f in m["factors"] if f["group"] == "INDUSTRY"]), len(SECTORS))
        self.assertEqual(len(m["fret"]), rm.HIST)
        K = len(fids)
        self.assertEqual(len(m["cov"]), K)
        for t in self.data["universe"]:
            self.assertEqual(len(m["x"][t]), K)
            self.assertGreater(m["spec"][t], 0)
        self.assertGreaterEqual(len(m["snapshots"]), 10)
        # the factor covariance is symmetric positive semidefinite
        la.cholesky(m["cov"], 1e-12)

    def test_market_factor_tracks_the_market(self):
        m, d = self.model, self.data
        k = 0
        f = [r[k] for r in m["fret"]]
        idx = {x: i for i, x in enumerate(d["dates"])}
        mk = [d["series"]["mkt"][idx[x]] for x in m["fdates"]]
        mf, mm = sum(f) / len(f), sum(mk) / len(mk)
        c = sum((a - mf) * (b - mm) for a, b in zip(f, mk))
        corr = c / math.sqrt(sum((a - mf) ** 2 for a in f) * sum((b - mm) ** 2 for b in mk))
        self.assertGreater(corr, 0.9)

    def test_usd_exposure_recovers_fx_beta(self):
        m, d = self.model, self.data
        col = [f["id"] for f in m["factors"]].index("USD")
        err = [abs(m["x"][t][col] - d["truth"][t][1]) for t in d["universe"]]
        self.assertLess(sum(err) / len(err), 0.2)

    def test_specific_vol_close_to_truth(self):
        m, d = self.model, self.data
        ratios = [math.sqrt(m["spec"][t] / rm.ANN) / d["truth"][t][2] for t in d["universe"]]
        self.assertAlmostEqual(sorted(ratios)[len(ratios) // 2], 1.0, delta=0.3)

    def test_decompose_adds_up(self):
        m = self.model
        u = self.data["universe"]
        wp = {u[0]: 0.4, u[1]: 0.3, u[7]: 0.3}
        wb = {t: 1 / len(u) for t in u}
        r = rm.decompose(wp, wb, m["x"], m["cov"], m["spec"])
        self.assertAlmostEqual(r["factor_share"] + r["spec_share"], 1.0)
        self.assertAlmostEqual(sum(r["by_factor"]), r["factor_share"])
        self.assertAlmostEqual(sum(a["ctev"] for a in r["assets"].values()), 1.0)
        self.assertAlmostEqual(sum(a["ctev_spec"] for a in r["assets"].values()), r["spec_share"])
        # marginal contributions: Σ active_i × mcte_i = TE (Euler)
        self.assertAlmostEqual(sum(a["active"] * a["mcte"] for a in r["assets"].values()), r["te"])
        self.assertGreater(r["te"], 0)
        self.assertGreater(r["beta"], 0)
        same = rm.decompose(wb, wb, m["x"], m["cov"], m["spec"])
        self.assertAlmostEqual(same["te"], 0.0)
        self.assertAlmostEqual(same["beta"], 1.0)

    def test_classify_bare_foreign_code(self):
        # "AAPL" held in USD: markets.route reads a bare code as B3; the model and its labels must not
        from unittest import mock
        with mock.patch("personalbb_worker.sectorgroups.group_of",
                        return_value={"PETR4": {"id": "oil", "pt": "Petróleo", "en": "Oil"}}):
            c = rm.classify_assets(["AAPL", "PETR4"], {"AAPL": "USD"})
        self.assertEqual((c["AAPL"]["kind"], c["AAPL"]["asset_class"], c["AAPL"]["ccy"]), ("foreign", "us_eq", "USD"))
        self.assertEqual(tuple(c["AAPL"]["sector"]), rm.FOREIGN_SECTOR)
        self.assertEqual((c["PETR4"]["kind"], c["PETR4"]["asset_class"]), ("br_eq", "br_eq"))
        self.assertEqual(tuple(c["PETR4"]["sector"]), ("oil", "Petróleo", "Oil"))

    def test_extend_foreign_and_other(self):
        m, d = self.model, self.data
        rnd = random.Random(3)
        dates = d["dates"]
        usd, spx = d["series"]["usd"], d["series"]["spx"]
        lv, p = {}, 50.0
        for i, x in enumerate(dates):
            p *= (1 + 1.2 * spx[i] + rnd.gauss(0, 0.01)) * (1 + usd[i])
            lv[x] = p
        e = rm.extend(m, "AAPL.US", lv, None, "foreign")
        col = {f["id"]: i for i, f in enumerate(m["factors"])}
        self.assertEqual(e["x"][col["USD"]], 1.0)
        self.assertAlmostEqual(e["x"][col["SPX"]], 1.2, delta=0.25)
        self.assertEqual(e["x"][col["MKT"]], 0.0)
        fii, p = {}, 100.0
        for i, x in enumerate(dates):
            p *= 1 + 0.3 * d["series"]["mkt"][i] + rnd.gauss(0, 0.005)
            fii[x] = p
        e2 = rm.extend(m, "HGLG11", fii, None, "br_other")
        self.assertAlmostEqual(e2["x"][col["MKT"]], 0.3, delta=0.2)
        self.assertGreater(e2["spec"], 0)
        e3 = rm.extend(m, "TST003", d["closes"]["TST003"], d["traded"]["TST003"], "br_eq", SECTORS[3], d["caps"]["TST003"],
                       d["fund"]["TST003"])
        self.assertEqual(e3["x"][col["MKT"]], 1.0)
        self.assertEqual(e3["x"][col["IND:uti"]], 1.0)
        # same asset through extend ≈ its own row in the model
        own = m["x"]["TST003"]
        for s in rm.STYLE_IDS:
            self.assertAlmostEqual(e3["x"][col[s]], own[col[s]], delta=1e-6, msg=s)
        self.assertIsNone(rm.extend(m, "NEW", {dates[-1]: 10.0}, None, "br_eq"))


class FakeBook:
    """pitshares.Pit stand-in: one company, figures received on given dates."""
    def __init__(self, rows):
        self.rows = rows                 # [(received, book, ttm income)]

    def cd_of(self, t):
        return "1" if t == "AAA3" else None

    def _last(self, cutoff, k):
        got = [r for r in self.rows if r[0] <= cutoff]
        return {"value": got[-1][k]} if got else None

    def book_asof(self, cd, cutoff):
        return self._last(cutoff, 1)

    def ttm_asof(self, cd, cutoff):
        return self._last(cutoff, 2)


class PointInTimeTest(unittest.TestCase):
    def test_pit_descriptors(self):
        d = rm.pit_descriptors([100.0, 12.0, 90.0, 9.0], 200.0)
        self.assertAlmostEqual(d["VALUE"], 0.5)
        self.assertAlmostEqual(d["EY"], 0.06)
        self.assertAlmostEqual(d["PROFIT"], 0.12)
        self.assertAlmostEqual(d["GROWTH"], 3.0 / 90.0)
        self.assertTrue(all(v is None for v in rm.pit_descriptors([0.001, 1.0, None, None], 200.0).values()))  # P/B 2e5: units
        self.assertTrue(all(v is None for v in rm.pit_descriptors(None, 200.0).values()))

    def test_dy_from_prices(self):
        raw = [100.0] * 700
        adj = [95.0 if i < 400 else 100.0 for i in range(700)]       # 5% paid, ex on session 400
        self.assertAlmostEqual(rm.dy_from_prices(adj, raw, 500), 0.05)
        self.assertAlmostEqual(rm.dy_from_prices(adj, raw, 399), 0.0)              # before the ex-date: nothing yet
        self.assertAlmostEqual(rm.dy_from_prices(adj, raw, 699), 0.0)              # more than a year after it
        self.assertIsNone(rm.dy_from_prices(adj, raw, 100))                        # no year of history
        self.assertIsNone(rm.dy_from_prices(adj, None, 500))

    def test_rank_members_uses_data_up_to_the_date(self):
        tvs = {"A": [1.0] * 100 + [100.0] * 100, "B": [10.0] * 200, "C": [5.0] * 200}
        self.assertEqual(rm.rank_members(["A", "B", "C"], tvs, 99, 2), ["B", "C"])   # A's later liquidity not seen
        self.assertEqual(rm.rank_members(["A", "B", "C"], tvs, 199, 2), ["A", "B"])

    def test_pit_fundamentals_cutoff(self):
        book = FakeBook([("2025-03-30", 100.0, 10.0), ("2026-03-30", 120.0, 15.0)])
        out = rm.pit_fundamentals(book, ["AAA3", "ZZZ3"], ["2026-03-30", "2026-03-31"])
        self.assertEqual(list(out), ["AAA3"])
        self.assertEqual(out["AAA3"]["2026-03-30"], [100.0, 10.0, None, None])      # received that day: not yet known
        self.assertEqual(out["AAA3"]["2026-03-31"], [120.0, 15.0, 100.0, 10.0])


class DelistedTest(unittest.TestCase):
    """Names that left the exchange, from bars imported through the real COTAHIST importer (into the test database)."""
    FIRST, LAST = "2025-01-01", "2026-11-30"
    TICKERS = ("OLDX3", "THIN3", "LIVE3", "LSTD3")

    @classmethod
    def setUpClass(cls):
        from personalbb_worker.sources import cotahist
        from test_cotahist_screen import make_file, make_record
        recs = []
        days = [d for d in business_days(600, date(2026, 11, 30)) if d >= "2025-01-02"]
        for i, d in enumerate(days):
            ymd = d.replace("-", "")
            if d <= "2025-09-30":
                px = 2000 if d < "2025-06-02" else 1000            # 2:1 split on 2025-06-02 (raw close halves)
                recs.append(make_record(date=ymd, ticker="OLDX3", close=px + i % 7, isin="BROLDXACNOR0", volume=2_000_000_000))
                recs.append(make_record(date=ymd, ticker="THIN3", close=500, isin="BRTHINACNOR0", volume=10_000_000))
            recs.append(make_record(date=ymd, ticker="LIVE3", close=900, isin="BRLIVEACNOR0", volume=5_000_000_000))
            recs.append(make_record(date=ymd, ticker="LSTD3", close=800, isin="BRLSTDACNOR0", volume=5_000_000_000))
        cotahist.import_bytes(make_file(*recs))

    @classmethod
    def tearDownClass(cls):
        from personalbb_worker import store
        conn = store.db()
        conn.execute(f"DELETE FROM price_bar WHERE ticker IN ({','.join('?' * len(cls.TICKERS))})", cls.TICKERS)
        conn.commit()

    def test_only_liquid_names_that_left_in_the_window(self):
        closes, traded, series = rm.delisted_series({"LSTD3"}, self.FIRST, self.LAST)
        got = set(closes) & set(self.TICKERS)
        self.assertEqual(got, {"OLDX3"})            # THIN3: never liquid enough; LIVE3: still trading; LSTD3: listed
        self.assertAlmostEqual(traded["OLDX3"]["2025-03-03"], 2e7)              # COTAHIST volume is R$
        s = closes["OLDX3"]
        before, after = s["2025-05-30"], s["2025-06-02"]
        self.assertLess(abs(after / before - 1), 0.02)                          # the split is not a −50% return
        self.assertEqual(max(s), "2025-09-30")

    def test_pit_caps_from_cvm_shares(self):
        _, _, series = rm.delisted_series({"LSTD3"}, self.FIRST, self.LAST)

        class Book:
            def cd_of(self, t):
                return "9" if t == "OLDX3" else None

            def signals(self, cd, cutoff, price_day, price_of):
                close, events, raw = price_of("OLDX3")
                return {"mcap": 1e6 * close, "cutoff": cutoff}

        caps = rm.pit_caps(Book(), series, ["OLDX3"], ["2025-03-03", "2025-12-01"])
        self.assertAlmostEqual(caps["OLDX3"]["2025-03-03"], 1e6 * series["OLDX3"]["close"][series["OLDX3"]["dates"].index("2025-03-03")])
        self.assertNotIn("2025-12-01", caps["OLDX3"])                            # no close within 10 days: gone


class PointInTimeBuildTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        d = synthetic(n_assets=70, seed=11)
        dates = d["dates"]
        n = len(dates)
        days = [dates[j] for j in rm._refresh_points(n)]
        rnd = random.Random(5)
        # a delisted name: the most traded until it stops trading 150 sessions before the end; no cap today
        src = d["closes"]["TST053"]
        d["closes"]["DEAD3"] = {k: v for k, v in src.items() if k < dates[n - 150]}
        d["traded"]["DEAD3"] = {k: 1e12 for k in d["closes"]["DEAD3"]}
        d["sector"]["DEAD3"] = d["sector"]["TST053"]
        d["universe"].append("DEAD3")
        d["pit_caps"] = {"DEAD3": {x: 5e10 for x in days}}
        d["pit"] = {t: {x: [d["caps"].get(t, 5e10) * rnd.uniform(0.3, 1.5), d["caps"].get(t, 5e10) * rnd.uniform(-0.05, 0.15),
                            None, None] for x in days} for t in d["universe"]}
        d["est_size"] = 50
        cls.data, cls.days = d, days
        cls.model = rm.build(d)

    def test_universe_is_point_in_time(self):
        m = self.model
        self.assertEqual(m["universe_mode"], "pit")
        self.assertEqual(m["fundamentals"]["mode"], "pit")
        self.assertEqual(m["n_universe"], 50)
        self.assertEqual(m["n_delisted"], 1)
        self.assertNotIn("DEAD3", m["universe"])             # gone today…
        early = [s for s in m["snapshots"] if s["date"] < self.data["dates"][-150]]
        self.assertTrue(early and all("DEAD3" in s["x"] for s in early))   # …but modelled while it traded
        self.assertNotIn("DEAD3", m["x"])

    def test_extend_matches_model_row_with_pit_fundamentals(self):
        m, d = self.model, self.data
        col = {f["id"]: i for i, f in enumerate(m["factors"])}
        t = "TST003"                                          # little traded: covered, outside E
        self.assertNotIn(t, m["universe"])
        e = rm.extend(m, t, d["closes"][t], d["traded"][t], "br_eq", d["sector"][t], d["caps"][t], None, d["pit"][t])
        for s in rm.STYLE_IDS:
            self.assertAlmostEqual(e["x"][col[s]], m["x"][t][col[s]], delta=1e-6, msg=s)


if __name__ == "__main__":
    unittest.main()
