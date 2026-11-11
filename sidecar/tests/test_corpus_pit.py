from _isolation import TMP as _TMP  # noqa: F401

# Financial corpus (C10), point-in-time invariance: corpus/pit.json. Data dated or appended after a date d must not
# change any result as of d. Complements test_dcf_asof.InvarianceTest and test_backtest_eligibility.HandlerLookAheadTest
# with other perturbations (seeded random tails, revisions of the rate of day d, later splits restating the past,
# proceeds dated on the rebalance day). Offline: every source is mocked.

import copy
import json
import math
import random
import unittest
from datetime import date, timedelta
from unittest import mock

from corpus import check, check_all, load
from personalbb_worker import app, backtest, curves, dcf, markets, performance, quantdata, stats_api, store, totalreturn, wacc
from personalbb_worker.sources import brapi, cotahist, edgar

CASES = load("pit")
VOLATILE = ("computed_at", "built_at")


def bdays(start: str, end: str) -> list[str]:
    d, e, out = date.fromisoformat(start), date.fromisoformat(end), []
    while d <= e:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def walk(rng: random.Random, n: int, p0: float = 50.0, sd: float = 0.02) -> list[float]:
    out = [p0]
    for _ in range(n - 1):
        out.append(out[-1] * (1 + rng.gauss(0.0003, sd)))
    return out


# ------------------------------------------------------------------ total return

class TotalReturnPitTest(unittest.TestCase):
    def test_chain_prefix(self):
        c = CASES["PIT-TR-CHAIN"]
        rng = random.Random(1)
        closes = walk(rng, 60)
        divs, splits = {10: 0.4, 25: 0.3}, {30: 2.0}
        k = 40
        pr0, tr0 = totalreturn.chain(closes[:k + 1], {i: v for i, v in divs.items() if i <= k},
                                     {i: v for i, v in splits.items() if i <= k})
        later = closes[:k + 1] + walk(rng, 30, closes[k])[1:]
        pr1, tr1 = totalreturn.chain(later, {**divs, 45: 1.0, 50: 0.2, 60: 0.5}, {**splits, 55: 3.0})
        check(self, pr1[:k + 1], pr0, c, msg="pr")
        check(self, tr1[:k + 1], tr0, c, msg="tr")

    def _record(self, bars, dividends):
        payload = {"bars": [{**b, "source": "brapi"} for b in bars], "dividends": dividends, "sources": ["brapi"],
                   "security": {"name": "Teste"}, "dividends_status": "fetched"}
        with mock.patch.object(app, "h_prices", return_value=payload):
            return totalreturn.record("TEST3")

    def test_analyse_series_up_to_d_and_proceed_on_the_last_bar(self):
        c = CASES["PIT-TR-ANALYSE"]
        rng = random.Random(2)
        dates = bdays("2023-01-02", "2024-06-28")
        closes = walk(rng, len(dates))
        k = dates.index("2024-03-28")
        d = dates[k]
        divs_known = [{"ex_date": "2023-08-15", "rate": 0.9}, {"ex_date": d, "rate": 1.5}]   # cum date = the last bar d
        short = self._record([{"date": x, "close": c} for x, c in zip(dates[:k + 1], closes[:k + 1])], divs_known)
        long = self._record([{"date": x, "close": c} for x, c in zip(dates, closes)],
                            divs_known + [{"ex_date": "2024-05-10", "rate": 2.0}])
        self.assertNotIn(k, short["divs"])                     # goes ex on the next session: not part of the as-of-d series
        self.assertNotIn(k + 1, short["divs"])
        self.assertEqual(long["divs"].get(k + 1), 1.5)          # it enters on the first appended session
        a = totalreturn.analyse(short, "MAX", date.fromisoformat(d))
        b = totalreturn.analyse(long, "MAX", date(2024, 6, 28))
        n = len(a["dates"])
        for key in ("dates", "tr", "pr"):
            check(self, b[key][:n], a[key], c, msg=key)

    def _record_raw(self, bars, dividends, events):
        """Raw (as-traded) COTAHIST bars: totalreturn._brazil restates them itself with the brapi stockDividends list
        (stats_api.h_events -> brapi.share_events -> totalreturn.to_current_units)."""
        payload = {"bars": [{**b, "source": cotahist.SOURCE} for b in bars], "dividends": dividends, "sources": ["cotahist"],
                   "security": {"name": "Teste"}, "dividends_status": "fetched"}
        with mock.patch.object(app, "h_prices", return_value=payload), \
                mock.patch.object(stats_api, "h_events", return_value={"items": events, "source": "brapi"}):
            return totalreturn.record("TEST3")

    def test_later_split_restated_by_the_product_changes_nothing_up_to_d(self):
        c = CASES["PIT-TR-LATER-SPLIT"]
        rng = random.Random(3)
        dates = bdays("2023-01-02", "2024-06-28")
        k = dates.index("2024-03-28")
        d, split = dates[k], "2024-04-15"                       # the split's last cum date is after d
        closes = walk(rng, len(dates), 40.0)                     # economic path in old shares
        declared = [{"ex_date": "2023-05-12", "rate": 0.8, "label": "DIVIDENDO"},
                    {"ex_date": "2023-11-20", "rate": 1.1, "label": "JCP"}]
        # as of d: raw bars up to d, no share event yet, proceeds as declared
        as_of_d = self._record_raw([{"date": x, "close": p} for x, p in zip(dates[:k + 1], closes[:k + 1])], declared, [])
        # later: the same raw bars (old shares until the cum date, new shares after it), the split in brapi's list,
        # proceeds restated by brapi.restate_dividends as h_prices does for brapi's answer
        events = [{"date": split, "factor": 2, "label": "DESDOBRAMENTO", "text": "2 para 1"}]
        raw = [{"date": x, "close": p if x <= split else p / 2} for x, p in zip(dates, closes)]
        later_divs = brapi.restate_dividends(declared + [{"ex_date": "2024-05-20", "rate": 0.3, "label": "DIVIDENDO"}], events)
        later = self._record_raw(raw, later_divs, events)
        # the product did restate the past (otherwise the comparison below would be vacuous)
        check(self, later["closes"][:k + 1], [p / 2 for p in closes[:k + 1]], c, msg="restated closes")
        self.assertTrue(any("convertido" in n for n in later["notes"]))
        a = totalreturn.analyse(as_of_d, "MAX", date.fromisoformat(d))
        b = totalreturn.analyse(later, "MAX", date(2024, 6, 28))
        n = len(a["dates"])
        for key in ("dates", "tr", "pr"):
            check(self, b[key][:n], a[key], c, msg=key)


# ------------------------------------------------------------------ CDI and TWR

class CdiPitTest(unittest.TestCase):
    def test_revised_and_appended_rates_do_not_move_the_past(self):
        c = CASES["PIT-CDI"]
        dates = bdays("2024-01-02", "2024-06-28")
        rng = random.Random(4)
        rates = {x: 0.0004 + rng.uniform(-1e-5, 1e-5) for x in dates}
        k = 80
        d = dates[k]
        a = quantdata.cdi_index(dates[:k + 1], {x: v for x, v in rates.items() if x <= d})
        revised = {x: (v if x < d else v * 3) for x, v in rates.items()}           # d's own rate revised too
        revised.update({x: 0.001 for x in bdays("2024-07-01", "2024-08-30")})
        b = quantdata.cdi_index(dates + bdays("2024-07-01", "2024-08-30"), revised)
        check(self, b[:k + 1], a, c)
        self.assertNotEqual(b[k + 1], quantdata.cdi_index(dates, rates)[k + 1])     # the revision bites the day after


class TwrPitTest(unittest.TestCase):
    def test_later_ledger_entries_and_closes(self):
        c = CASES["PIT-TWR-BOOK"]
        days = [date.fromisoformat(x) for x in bdays("2024-03-04", "2024-04-30")]
        rng = random.Random(5)
        px = dict(zip((x.isoformat() for x in days), walk(rng, len(days), 10.0)))
        k = 15
        d = days[k].isoformat()
        entries = [
            {"id": 1, "trade_date": "2024-03-04", "kind": "BUY", "ticker": "TEST3", "qty": 100, "price": 10.0, "amount": -1000.0, "currency": "BRL"},
            {"id": 2, "trade_date": "2024-03-12", "kind": "DIVIDEND", "ticker": "TEST3", "qty": 0, "price": 0, "amount": 20.0, "currency": "BRL"},
        ]
        later = entries + [
            {"id": 3, "trade_date": days[k + 1].isoformat(), "kind": "BUY", "ticker": "TEST3", "qty": 50, "price": 11.0, "amount": -550.0, "currency": "BRL"},
            {"id": 4, "trade_date": days[k + 3].isoformat(), "kind": "JCP", "ticker": "TEST3", "qty": 0, "price": 0, "amount": 30.0, "currency": "BRL"},
            {"id": 5, "trade_date": days[k + 5].isoformat(), "kind": "SPLIT", "ticker": "TEST3", "qty": 0, "price": 2.0, "amount": 0.0, "currency": "BRL"},
        ]
        on0 = performance.carry_forward({x: v for x, v in px.items() if x <= d})
        a = performance.book(entries, days[:k + 1], lambda t, x: on0(x))
        # The later world has a 2:1 SPLIT after d. Price sources fold splits in, so every close up to d is then in
        # today's units (/2) and the earlier BUY is restated to 200 shares at 5: the value up to d is the same number.
        # Closes after d are an unrelated path.
        units = {x: (v / 2 if x <= d else v * rng.uniform(0.3, 1.5)) for x, v in px.items()}
        on1 = performance.carry_forward(units)
        b = performance.book(later, days, lambda t, x: on1(x))
        check(self, b["flows"][:k + 1], a["flows"], c, msg="flows")
        check(self, b["values"][:k + 1], a["values"], c, msg="values")
        check(self, performance.chain(b["values"], b["flows"])[:k + 1], performance.chain(a["values"], a["flows"]), c, msg="twr")
        # non-vacuity: a close changed BEFORE d does change the values up to d
        moved = dict(px)
        moved[days[5].isoformat()] *= 1.1
        on2 = performance.carry_forward({x: v for x, v in moved.items() if x <= d})
        self.assertNotEqual(performance.book(entries, days[:k + 1], lambda t, x: on2(x))["values"], a["values"])


# ------------------------------------------------------------------ BTST engine

def _series(t: str, dates: list[str], rng: random.Random, sd: float = 0.015) -> dict:
    tr = walk(rng, len(dates), 10.0, sd)
    return {"ticker": t, "kind": "br", "currency": "BRL", "dates": list(dates), "close": list(tr), "tr": tr, "divs": [],
            "sources": ["test"], "notes": []}


class BacktestPitTest(unittest.TestCase):
    def setUp(self):
        self.c = CASES["PIT-BTST-ENGINE"]
        self.dates = bdays("2019-01-01", "2024-06-28")
        rng = random.Random(6)
        self.data = {t: _series(t, self.dates, rng, sd) for t, sd in (("AAA3", 0.012), ("BBB3", 0.02), ("CCC3", 0.03))}
        for t, s in self.data.items():
            s["divs"] = [[x, 0.05 * (1 + i)] for i, x in enumerate(s["dates"]) if x[5:] in ("03-15", "09-16")]
        self.r = self.dates.index("2023-03-31")
        self.day = self.dates[self.r]
        self.cdi = {x: 0.0004 for x in self.dates}

    def _perturb(self, seed: int, include_r: bool = False) -> dict:
        rng = random.Random(seed)
        out = copy.deepcopy(self.data)
        for s in out.values():
            for k, x in enumerate(s["dates"]):
                if x > self.day or (include_r and x == self.day):
                    s["tr"][k] = s["close"][k] = s["tr"][k] * (1 + rng.uniform(-0.5, 0.5))
            s["divs"] = [v for v in s["divs"] if v[0] <= self.day] + [[self.day, 9.0], ["2023-06-01", 9.0]]
        out["NEW3"] = _series("NEW3", self.dates[self.r + 1:], rng, 0.001)
        return out

    def test_optimised_weights_on_r(self):
        for method in backtest.OPTIMISED:
            with self.subTest(method=method):
                a = backtest.optimised_weights(method, self.data, ["AAA3", "BBB3", "CCC3"], self.day, 365, self.cdi, 1.0, 0.0, "SAMPLE")
                b = backtest.optimised_weights(method, self._perturb(7, include_r=True), ["AAA3", "BBB3", "CCC3", "NEW3"],
                                               self.day, 365, {**self.cdi, **{x: 0.01 for x in self.dates[self.r:]}}, 1.0, 0.0, "SAMPLE")
                self.assertEqual(a[1], b[1])
                self.assertEqual(set(a[0]), set(b[0]))
                for t in a[0]:
                    check(self, b[0][t], a[0][t], self.c, msg=(method, t))

    def test_optimised_weights_do_move_with_data_before_r(self):
        # non-vacuity: closes changed inside the lookback window (before R) change the weights on R
        rng = random.Random(17)
        moved = copy.deepcopy(self.data)
        for s in moved.values():
            for k in range(self.r - 150, self.r):
                s["tr"][k] = s["close"][k] = s["tr"][k] * (1 + rng.uniform(-0.3, 0.3))
        for method in backtest.OPTIMISED:
            with self.subTest(method=method):
                a = backtest.optimised_weights(method, self.data, ["AAA3", "BBB3", "CCC3"], self.day, 365, self.cdi, 1.0, 0.0, "SAMPLE")
                b = backtest.optimised_weights(method, moved, ["AAA3", "BBB3", "CCC3"], self.day, 365, self.cdi, 1.0, 0.0, "SAMPLE")
                self.assertIsNone(a[1])
                self.assertGreater(max(abs(a[0].get(t, 0.0) - b[0].get(t, 0.0)) for t in ("AAA3", "BBB3", "CCC3")), 1e-6)

    def test_screens_on_r_ignore_proceeds_dated_r_or_later(self):
        for kind in ("DY", "MOM"):
            with self.subTest(kind=kind):
                a, pa = backtest.screen_weights(kind, self.data, self.day, 2)
                b, pb = backtest.screen_weights(kind, self._perturb(8, include_r=True), self.day, 2)
                self.assertEqual(a, b)
                self.assertEqual([p["ticker"] for p in pa], [p["ticker"] for p in pb])
                check_all(self, [y["score"] for y in pb], [x["score"] for x in pa], self.c, msg=kind)

    def test_screens_do_move_with_data_before_r(self):
        # non-vacuity of the screen invariance above: the same kind of change dated BEFORE R does move the scores
        # (a proceed on the session before R for DY; a close inside the momentum window for MOM), and the proceed
        # dated R itself does not.
        prev = self.dates[self.r - 1]
        base = {p["ticker"]: p["score"] for p in backtest.screen_weights("DY", self.data, self.day, 3)[1]}
        self.assertEqual(set(base), {"AAA3", "BBB3", "CCC3"})
        for when, moves in ((prev, True), (self.day, False)):
            moved = copy.deepcopy(self.data)
            moved["AAA3"]["divs"] = sorted(moved["AAA3"]["divs"] + [[when, 9.0]])
            got = {p["ticker"]: p["score"] for p in backtest.screen_weights("DY", moved, self.day, 3)[1]}
            self.assertEqual(got["AAA3"] != base["AAA3"], moves, when)
            if moves:       # by hand: the yield rises by 9.00 / the close of the session before R
                check(self, got["AAA3"] - base["AAA3"], 9.0 / self.data["AAA3"]["close"][self.r - 1], self.c, msg="DY + 9/close")
        base = {p["ticker"]: p["score"] for p in backtest.screen_weights("MOM", self.data, self.day, 3)[1]}
        moved = copy.deepcopy(self.data)
        k = self.dates.index("2023-03-01")               # R - 30 days (31 Mar -> Wed 1 Mar 2023): the end of the 12-1 window
        moved["AAA3"]["tr"][k] = moved["AAA3"]["close"][k] = moved["AAA3"]["tr"][k] * 1.25
        got = {p["ticker"]: p["score"] for p in backtest.screen_weights("MOM", moved, self.day, 3)[1]}
        check(self, (1 + got["AAA3"]) / (1 + base["AAA3"]), 1.25, self.c, msg="MOM x 1.25")
        self.assertEqual(got["BBB3"], base["BBB3"])

    def test_simulated_values_up_to_r(self):
        targets = {i: {"AAA3": 0.3, "BBB3": 0.3, "CCC3": 0.4} for i in backtest.schedule(self.dates, 0, "M")}
        px = {t: s["tr"] for t, s in self.data.items()}
        alt = self._perturb(9)
        px2 = {t: alt[t]["tr"] for t in self.data}
        a = backtest.simulate(self.dates, px, targets, 10, 100.0)
        b = backtest.simulate(self.dates, px2, targets, 10, 100.0)
        check_all(self, b["values"][:self.r + 1], a["values"][:self.r + 1], self.c, msg="values")
        self.assertNotEqual(a["values"][-1], b["values"][-1])


# ------------------------------------------------------------------ DCF as of a date (US, everything mocked)

ASOF = "2021-06-30"
CONCEPTS_FLOW = {"Revenues": 1.0, "OperatingIncomeLoss": 0.2, "DepreciationDepletionAndAmortization": 0.05,
                 "PaymentsToAcquirePropertyPlantAndEquipment": 0.07, "IncomeTaxExpenseBenefit": 0.045,
                 "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest": 0.18,
                 "NetIncomeLoss": 0.135}


def _fact(val, end, filed, start=None, form="10-K", fp="FY"):
    return {"val": val, "end": end, "start": start, "filed": filed, "form": form, "fy": int(filed[:4]) - (form == "10-K"), "fp": fp}


def us_facts(rng: random.Random | None, shares: float = 200.0) -> dict:
    g: dict = {}

    def add(c, f):
        g.setdefault(c, {"units": {"USD": []}})["units"]["USD"].append(f)

    def year(i, y, filed, k=1.0, form="10-K"):
        rev = 2000.0 * 1.05 ** i * k
        for c, m in CONCEPTS_FLOW.items():
            add(c, _fact(m * rev, f"{y}-12-31", filed, f"{y}-01-01", form))
        add("InterestExpense", _fact(30.0 * k, f"{y}-12-31", filed, f"{y}-01-01", form))
        for c, v in {"AssetsCurrent": 0.4 * rev, "CashAndCashEquivalentsAtCarryingValue": 150.0 * k, "LiabilitiesCurrent": 0.25 * rev,
                     "LongTermDebtNoncurrent": 600.0 * k, "LongTermDebtCurrent": 60.0, "StockholdersEquity": 1500.0 * 1.04 ** i,
                     "Assets": 4000.0, "Liabilities": 2000.0}.items():
            add(c, _fact(v, f"{y}-12-31", filed, None, form))

    for i, y in enumerate(range(2015, 2021)):
        year(i, y, f"{y + 1}-02-20")
    dei = [{"val": shares, "end": "2021-01-31", "filed": "2021-02-20", "form": "10-K"}]
    if rng is not None:                                   # everything below became public after ASOF
        year(4, 2019, "2021-09-15", k=rng.uniform(0.3, 3.0), form="10-K/A")
        year(5, 2020, "2021-09-15", k=rng.uniform(0.3, 3.0), form="10-K/A")
        year(6, 2021, "2022-02-20", k=rng.uniform(0.3, 3.0))
        dei.append({"val": rng.uniform(50, 900), "end": "2021-07-31", "filed": "2021-08-06", "form": "10-Q"})
    return {"facts": {"us-gaap": g, "dei": {"EntityCommonStockSharesOutstanding": {"units": {"shares": dei}}}}}


def price_series(rng: random.Random | None, base_seed: int, scale: float) -> dict[str, float]:
    days = bdays("2018-06-01", ASOF)
    base = walk(random.Random(base_seed), len(days), scale, 0.012)
    out = dict(zip(days, base))
    if rng is not None:
        tail = bdays("2021-07-01", "2022-06-30")
        p = out[ASOF]
        for x in tail:
            p *= 1 + rng.gauss(0, 0.05)
            out[x] = p
    return out


def ust(rng: random.Random | None, kind: str, y: int) -> dict:
    rows = {}
    for i, x in enumerate(bdays(f"{y}-01-01", f"{y}-12-31")):
        if x <= ASOF:
            base = (1.40 if kind == "nominal" else -0.50) + 0.002 * i + 0.1 * (y - 2020)
            rows[x] = [base - 1.0, base]
        elif rng is not None:
            rows[x] = [rng.uniform(0, 8), rng.uniform(0, 8)]
    return {"tenors": [["2 Yr", 2.0], ["10 Yr", 10.0]], "rows": rows}


def run_dcf(seed: int | None, shares: float = 200.0) -> dict:
    rng = random.Random(seed) if seed is not None else None
    facts = us_facts(rng, shares)
    sec, bench = price_series(rng, 11, 30.0), price_series(rng, 12, 300.0)
    closes = {"TOY.US": sec, "SPY.US": bench}
    bars = [{"date": x, "close": c, "source": "toy"} for x, c in sorted(sec.items())]
    curve = {(k, y): ust(rng, k, y) for k in ("nominal", "real") for y in range(2015, 2023)}
    patches = [
        mock.patch.object(edgar, "lookup", return_value={"cik": 1, "name": "Toy Inc", "ticker": "TOY"}),
        mock.patch.object(edgar, "companyfacts", return_value=(facts, {})),
        mock.patch.object(edgar, "profile", return_value={"sic": "3570", "sector": "Computer"}),
        mock.patch.object(markets, "prices", return_value={"bars": bars}),
        mock.patch.object(stats_api, "closes", side_effect=lambda t: (closes[t.upper()], "toy")),
        mock.patch.object(curves, "_ust", side_effect=lambda kind, y: (curve.get((kind, y), {"tenors": [], "rows": {}}), None, False)),
    ]
    store.db().execute("DELETE FROM kv")
    store.db().commit()
    for p in patches:
        p.start()
    try:
        return dcf.calc("TOY.US", {"refresh": "1", "a": json.dumps({"asof": ASOF})})
    finally:
        for p in patches:
            p.stop()
        store.db().execute("DELETE FROM kv")
        store.db().commit()


def strip(x):
    if isinstance(x, dict):
        return {k: strip(v) for k, v in x.items() if k not in VOLATILE}
    if isinstance(x, list):
        return [strip(v) for v in x]
    return x


class DcfAsofPitTest(unittest.TestCase):
    def test_random_tails_after_asof_change_nothing(self):
        c = CASES["PIT-DCF-ASOF"]
        base = run_dcf(None)
        self.assertIsNotNone(base["valuation"])
        self.assertEqual(base["pit"]["coverage"], "complete", base["pit"].get("missing"))
        want = json.dumps(strip(base), sort_keys=True, default=str)
        for seed in (101, 202, 303):
            with self.subTest(seed=seed):
                check(self, json.dumps(strip(run_dcf(seed)), sort_keys=True, default=str), want, c, msg=seed)
        # the comparison is not vacuous: a change dated before asof (the cover-page count) does move the answer
        moved = run_dcf(None, shares=250.0)
        self.assertNotEqual(moved["valuation"]["per_share"], base["valuation"]["per_share"])

    def test_components_are_the_values_known_on_asof(self):
        d = run_dcf(101)
        comps = d["pit"]["components"]
        sec = price_series(None, 11, 30.0)
        self.assertEqual(comps["price"]["date"], ASOF)
        self.assertAlmostEqual(comps["price"]["value"], sec[ASOF], delta=1e-12)
        self.assertEqual(comps["shares"]["value"], 200.0)                              # the cover page filed before asof
        self.assertAlmostEqual(comps["rf"]["value"], ust(None, "nominal", 2021)["rows"][ASOF][1], delta=1e-12)
        self.assertEqual(comps["filings"]["value"], "FY 2020")


class BetaAsofPitTest(unittest.TestCase):
    def _closes(self, tail: bool):
        c = CASES["PIT-BETA-ASOF"]
        rng = random.Random(10)
        fridays = [x for x in bdays("2019-01-04", "2021-06-25") if date.fromisoformat(x).weekday() == 4] + [ASOF]
        b, s = {fridays[0]: 100.0}, {fridays[0]: 50.0}
        for prev, x in zip(fridays, fridays[1:]):
            rb = rng.gauss(0.001, 0.02)
            b[x] = b[prev] * (1 + rb)
            s[x] = s[prev] * (1 + c["expected"]["beta_raw"] * rb + c["expected"]["alpha"])
        if tail:
            prev = ASOF
            for x in [x for x in bdays("2021-07-02", "2022-06-30") if date.fromisoformat(x).weekday() == 4]:
                rb = rng.gauss(0.0, 0.04)
                b[x], s[x] = b[prev] * (1 + rb), s[prev] * (1 + 0.2 * rb)
                prev = x
        return s, b

    def test_exact_linear_relation_and_invariance(self):
        c = CASES["PIT-BETA-ASOF"]
        a = wacc.beta_asof(*self._closes(False), ASOF)
        b = wacc.beta_asof(*self._closes(True), ASOF)
        self.assertEqual(a, b)                               # invariance: the very same answer
        for key in ("beta_raw", "alpha", "r2"):
            check(self, a[key], c["expected"][key], c, msg=key)
        self.assertEqual(a["end"], ASOF)                     # the partial last week ends on asof, not on the next Friday
        self.assertTrue(math.isfinite(a["se_beta"]))


if __name__ == "__main__":
    unittest.main()
