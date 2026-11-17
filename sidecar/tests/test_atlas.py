"""ATLAS (atlas.py): the joint factor regression on synthetic series with known betas, the units of the rate factor,
phases without look-ahead, the sector summary, the 1-σ implication, dropped names, bad parameters and the assembled
payload with every source stubbed."""

import _isolation  # noqa: F401  (throwaway state dir before importing the worker)

import random
import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import apidoc, atlas as A, era as E

passthrough = mock.patch.object(A, "cached", side_effect=lambda key, ttl, fetch: (fetch(), "2026-11-17T12:00:00+00:00", False))
TRUE = {"IBOV": 1.1, "USD": 0.35, "DI": -0.04, "BRENT": 0.25, "SPX": -0.15}   # DI: return per 1 pp change


def business_days(years: float) -> list[str]:
    d, end, out = date.today() - timedelta(days=round(365.25 * years)), date.today(), []
    while d <= end:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def world(years=11.0, seed=3, noise=0.004, di_from=None):
    """Factor levels (DI in decimal, as scenarios gives it) and a stock whose returns follow TRUE."""
    rnd = random.Random(seed)
    days = business_days(years)
    lv = {k: {} for k in TRUE}
    y = {}
    x = {"IBOV": 100000.0, "USD": 5.0, "DI": 0.12, "BRENT": 80.0, "SPX": 5000.0}
    p = 30.0
    for d in days:
        mv = {"IBOV": rnd.gauss(0, 0.012), "USD": rnd.gauss(0, 0.008), "DI": rnd.gauss(0, 0.0006),
              "BRENT": rnd.gauss(0, 0.02), "SPX": rnd.gauss(0, 0.01)}
        for k in ("IBOV", "USD", "BRENT", "SPX"):
            x[k] *= 1 + mv[k]
        x["DI"] += mv["DI"]
        p *= 1 + 0.0002 + sum(TRUE[k] * (mv[k] * 100 if k == "DI" else mv[k]) for k in TRUE) + rnd.gauss(0, noise)
        for k in TRUE:
            lv[k][d] = x[k]
        y[d] = p
    if di_from:
        lv["DI"] = {d: v for d, v in lv["DI"].items() if d >= di_from}
    return days, lv, y


class Pure(unittest.TestCase):
    def test_regression_recovers_known_betas(self):
        days, lv, y = world(3)
        levels = {k: (A.rate_to_pp(v) if k == "DI" else v) for k, v in lv.items()}
        since = days[0]
        r = A.regress(y, levels, list(TRUE), "D", since)
        self.assertTrue(r["ok"])
        for k, b in TRUE.items():
            self.assertAlmostEqual(r["beta"][k], b, delta=abs(b) * 0.12 + 0.01, msg=k)
            self.assertGreater(abs(r["t"][k]), 2, k)                       # HAC t
        self.assertGreater(r["r2"], 0.8)
        self.assertEqual(r["n"], len(days) - 1)
        self.assertEqual((r["start"], r["end"]), (days[1], days[-1]))
        self.assertGreaterEqual(r["lags"], 1)
        self.assertEqual(set(r["t_ols"]), set(TRUE))

    def test_rate_factor_is_a_change_in_pp(self):
        days, lv, y = world(3)
        since = days[0]
        pp = A.regress(y, {k: (A.rate_to_pp(v) if k == "DI" else v) for k, v in lv.items()}, list(TRUE), "D", since)
        dec = A.regress(y, lv, list(TRUE), "D", since)                     # raw decimal levels: 100× the beta
        self.assertAlmostEqual(dec["beta"]["DI"], pp["beta"]["DI"] * 100, places=6)
        self.assertAlmostEqual(dec["t"]["DI"], pp["t"]["DI"], places=6)    # same fit, other unit
        self.assertEqual(A.rate_to_pp({"2026-01-02": 0.1475}), {"2026-01-02": 14.75})
        self.assertAlmostEqual(A.cdi_annual_pp({"d": 0.0005})["d"], ((1.0005 ** 252) - 1) * 100)

    def test_too_few_observations_and_singular(self):
        days, lv, y = world(0.3)
        r = A.regress(y, lv, list(TRUE), "W", days[0])
        self.assertFalse(r["ok"])
        self.assertIn("poucas observações", r["reason"]["pt"])
        days, lv, y = world(3)
        lv["USD"] = {d: 5.0 for d in lv["USD"]}                              # constant factor
        r = A.regress(y, lv, list(TRUE), "D", days[0])
        self.assertFalse(r["ok"])
        self.assertIn("singular", r["reason"]["en"])

    def test_phase_assignment_has_no_look_ahead(self):
        phases = {"2025-01": "expansion", "2025-02": "slowdown", "2025-03": "recession", "2025-04": "recovery"}
        months = ["2025-03", "2025-04", "2025-05", "2025-06"]
        k = A.assign_phases(months, phases)
        self.assertEqual(k, {"2025-03": "expansion", "2025-04": "slowdown", "2025-05": "recession", "2025-06": "recovery"})
        # revising (or publishing) the CLI of month m-1 or later never changes the phase given to month m
        later = dict(phases, **{"2025-04": "recovery", "2025-05": "recession", "2025-06": "slowdown"})
        self.assertEqual(A.assign_phases(months[:3], later), {m: k[m] for m in months[:3]})
        later = dict(phases, **{"2025-05": "recession", "2025-06": "slowdown"})
        self.assertEqual(A.assign_phases(months, later), k)

    def test_phase_stats(self):
        known = {"2025-01": "expansion", "2025-02": "expansion", "2025-03": "recession", "2025-04": None}
        mret = {"2025-01": 0.03, "2025-02": -0.01, "2025-03": -0.02, "2025-04": 0.5}
        cdi = {m: 0.01 for m in mret}
        s = A.phase_stats(mret, cdi, known)
        self.assertEqual(s["expansion"]["n"], 2)
        self.assertAlmostEqual(s["expansion"]["mean"], 0.0)
        self.assertAlmostEqual(s["expansion"]["hit"], 0.5)
        self.assertTrue(s["expansion"]["few"])
        self.assertEqual(s["recovery"], {"n": 0, "mean": None, "mean_ann": None, "hit": None, "few": True})
        self.assertAlmostEqual(s["recession"]["mean_ann"], -0.36)

    def test_sector_summary(self):
        def st(tk, sec, b, t):
            return {"ticker": tk, "sector": {"id": sec, "pt": sec, "en": sec}, "beta": {"USD": b}, "t": {"USD": t},
                    "phases": {ph: {"mean": b / 10, "few": ph != "expansion", "n": 12} for ph in E.PHASE_ORDER}}
        rows = [st("A", "fin", 0.1, 3.0), st("B", "fin", 0.3, 1.0), st("C", "fin", 0.5, -2.5), st("D", "oil", -0.2, 0.5)]
        out = {g["id"]: g for g in A.sector_summary(rows, ["USD"])}
        self.assertEqual(list(out), ["fin", "oil"])                         # largest sector first
        self.assertAlmostEqual(out["fin"]["factors"]["USD"]["median_beta"], 0.3)
        self.assertAlmostEqual(out["fin"]["factors"]["USD"]["share_sig"], 2 / 3)
        self.assertEqual(out["oil"]["factors"]["USD"]["share_sig"], 0.0)
        self.assertAlmostEqual(out["fin"]["phases"]["expansion"]["median_mean"], 0.03)
        self.assertIsNone(out["fin"]["phases"]["recession"]["median_mean"])  # every name has too few months there

    def test_factor_now_in_sigma_units(self):
        lv = {}
        d, v = date(2024, 1, 1), 100.0
        while d <= date(2026, 1, 31):
            lv[d.isoformat()] = v
            v *= 1.01 if d.month % 2 else 0.99
            d += timedelta(days=1)
        f = A.factor_now(lv, "ret", "2024-01-01", "2026-02-02")
        self.assertEqual(f["last_date"], "2026-01-31")
        self.assertAlmostEqual(f["z_1m"], f["move_1m"] / f["sigma_m"])
        self.assertEqual(f["stale_days"], 2)


class Route(unittest.TestCase):
    def _run(self, q, di_from="auto", extra=()):
        days, lv, y = world(11, di_from=(date.today() - timedelta(days=300)).isoformat() if di_from == "auto" else di_from)
        months = sorted({d[:7] for d in days})
        phases = {m: E.PHASE_ORDER[(i // 7) % 4] for i, m in enumerate(months)}
        rnd = random.Random(5)
        y2 = {d: v * (1 + rnd.gauss(0, 0.003)) for d, v in y.items()}
        data = {"AAAA3": {"dates": days, "tr": [y[d] for d in days], "name": "Alpha"},
                "BBBB4": {"dates": days, "tr": [y2[d] for d in days], "name": "Beta", "stale": True},
                "SHRT3": {"dates": days[-30:], "tr": [y[d] for d in days[-30:]], "name": "Short"}}
        rates = {d: 0.0004 + 0.00003 * ((i // 45) % 5) for i, d in enumerate(days)}   # Copom-like steps
        groups = {"AAAA3": {"id": "fin", "pt": "Financeiro", "en": "Financials"}, "BBBB4": {"id": "fin", "pt": "Financeiro", "en": "Financials"},
                  "SHRT3": {"id": "oil", "pt": "Petróleo", "en": "Oil"}}
        with passthrough, \
                mock.patch("personalbb_worker.scenarios.factor_levels",
                           return_value=({k: dict(v) for k, v in lv.items()}, {k: f"src {k}" for k in lv}, {})), \
                mock.patch("personalbb_worker.quantdata.cdi_rates", return_value=rates), \
                mock.patch("personalbb_worker.quantdata.load", return_value=(data, {"MISS3": "sem dados"}, [])), \
                mock.patch.object(E, "cycle_history", return_value=(phases, {"series": "FRED:X", "source": "OECD CLI via FRED", "ingested_at": "x"})), \
                mock.patch("personalbb_worker.sectorgroups.group_of", side_effect=lambda ts: {t: groups[t] for t in ts if t in groups}), \
                mock.patch("personalbb_worker.members.members", return_value={"rows": [{"ticker": t, "sector": "Financ e Outros"} for t in data]}):
            for p in extra:
                p.start()
            try:
                return A.h_atlas(q)
            finally:
                for p in extra:
                    p.stop()

    def test_payload(self):
        d = self._run({"tickers": "AAAA3,BBBB4,SHRT3,MISS3"})
        self.assertEqual([s["ticker"] for s in d["stocks"]], ["AAAA3", "BBBB4"])
        dropped = {x["ticker"]: x["reason"]["en"] for x in d["dropped"]}
        self.assertIn("too few common observations", dropped["SHRT3"])
        self.assertIn("no series", dropped["MISS3"])
        self.assertEqual(d["used"], ["IBOV", "USD", "DI", "BRENT", "SPX"])
        self.assertEqual(d["rate_kind"], "SELIC")                            # DI1 history shorter than the window
        self.assertTrue(any("CDI" in n["en"] for n in d["notes"]))
        self.assertTrue(d["stale"])                                          # BBBB4's series came from a stale cache
        a = d["stocks"][0]
        self.assertGreater(a["n"], 120)                                       # weekly, 3 years
        fac = {f["id"]: f for f in d["factors"]}
        for k in d["used"]:
            self.assertAlmostEqual(a["implied"][k], a["beta"][k] * fac[k]["sigma"])     # 1-σ implication
            self.assertIn("z_1m", fac[k])
        self.assertAlmostEqual(a["beta"]["IBOV"], TRUE["IBOV"], delta=0.15)
        self.assertEqual(fac["DI"]["unit"], "pp")
        self.assertIsNotNone(a["phases"])
        self.assertEqual(sum(p["n"] for p in a["phases"].values()), sum(d["cycle"]["months"].values()))
        self.assertLess(d["cycle"]["until"], date.today().isoformat()[:7])   # the month in progress is left out
        self.assertIn(d["cycle"]["phase_now"]["phase"], E.PHASE_ORDER)
        self.assertEqual(d["sectors"][0]["id"], "fin")
        self.assertEqual(d["sectors"][0]["n"], 2)
        self.assertEqual(set(d["method"]), {"pt", "en"})
        self.assertTrue(all(set(c) == {"pt", "en"} for c in d["caveats"]))
        self.assertIn("Newey", d["t_kind"]["en"])
        self.assertEqual(d["computed_at"], "2026-11-17T12:00:00+00:00")

    def test_di1_used_when_it_covers_the_window(self):
        d = self._run({"tickers": "AAAA3"}, di_from=None)
        self.assertEqual(d["rate_kind"], "DI1")
        self.assertAlmostEqual(d["stocks"][0]["beta"]["DI"], TRUE["DI"], delta=0.02)

    def test_preset_universe(self):
        d = self._run({"universe": "ifnc"})
        self.assertEqual(d["universe"]["id"], "IFNC")
        self.assertEqual(d["stocks"][0]["sector"]["id"], "fin")              # B3 label folded by marketmap.sector
        self.assertEqual(len(d["presets"]), len(A.PRESETS))

    def test_bad_parameters(self):
        for q in ({"country": "XXX"}, {"years": "0"}, {"years": "9"}, {"years": "abc"}, {"freq": "M"},
                  {"universe": "NOPE"}, {"tickers": ",".join(f"T{i}" for i in range(A.MAX_NAMES + 1))}):
            with self.assertRaises(ValueError, msg=q):
                A.h_atlas(q)

    def test_no_stock_with_history(self):
        with self.assertRaises(LookupError):
            self._run({"tickers": "SHRT3"})


class Wiring(unittest.TestCase):
    def test_route_documented(self):
        self.assertEqual(apidoc.audit([A]), [])


if __name__ == "__main__":
    unittest.main()
