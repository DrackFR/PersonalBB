"""FFLD (football.py): comps-implied ranges, price ranges, DCF range, saved cases, analyst targets, own P/E, currency
refusals and the assembled field (every data source mocked; no network)."""

from _isolation import TMP as _TMP  # noqa: F401

import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import app
from personalbb_worker import football as F
from personalbb_worker.sources import cotahist


def _bars(days: int, end: str = "2026-11-06", base: float = 50.0, hl: bool = True, step=None) -> list[dict]:
    """Daily (weekday) bars over `days` calendar days ending on `end`; close rises 0.01 per bar from base."""
    d1 = date.fromisoformat(end)
    out, i = [], 0
    for k in range(days, -1, -1):
        d = d1 - timedelta(days=k)
        if d.weekday() >= 5:
            continue
        c = base + 0.01 * i if step is None else step(i)
        out.append({"date": d.isoformat(), "close": c, "high": c + 1 if hl else None, "low": c - 1 if hl else None,
                    "source": "brapi"})
        i += 1
    return out


def _peer(t, **kw):
    return {"ticker": t, "pe": None, "pvp": None, "ev_ebitda": None, "ev_revenue": None, "statement_date": "2025-12-31", **kw}


TARGET = {"ticker": "ALVO3", "price": 10.0, "market_cap": 100.0, "ev": 150.0, "pe": 8.0, "pvp": 2.0, "ev_ebitda": 10.0,
          "ev_revenue": 1.5, "statement_date": "2025-12-31", "ingested_at": "2026-11-06T12:00:00Z"}


class CompsTest(unittest.TestCase):
    def test_percentiles_and_negative_earnings_excluded(self):
        peers = [_peer("A3", pe=5.0), _peer("B3", pe=10.0), _peer("C3", pe=15.0), _peer("D3", pe=20.0),
                 _peer("E3", pe=-4.0), _peer("F3", pe=None)]
        bars, unav = F.comps_bars(TARGET, peers, "BRL")
        pe = next(b for b in bars if b["key"] == "comps_pe")
        eps = 10.0 / 8.0
        # peers 5, 10, 15, 20: p25 = 8.75, median = 12.5, p75 = 16.25 (linear interpolation)
        self.assertAlmostEqual(pe["low"], 8.75 * eps)
        self.assertAlmostEqual(pe["mid"], 12.5 * eps)
        self.assertAlmostEqual(pe["high"], 16.25 * eps)
        self.assertEqual(pe["peers_used"], ["A3", "B3", "C3", "D3"])
        self.assertEqual(pe["peers_excluded"], ["E3", "F3"])
        self.assertTrue(any("E3" in n[0] for n in pe["notes"]))
        # P/B: no peer has it -> unavailable with the count, never a bar at 0
        self.assertNotIn("comps_pb", [b["key"] for b in bars])
        self.assertIn("comps_pb", [u["key"] for u in unav])

    def test_own_negative_earnings_unavailable(self):
        peers = [_peer(x, pe=v) for x, v in (("A3", 5.0), ("B3", 6.0), ("C3", 7.0))]
        bars, unav = F.comps_bars({**TARGET, "pe": None}, peers, "BRL")
        self.assertEqual(bars, [])
        u = next(u for u in unav if u["key"] == "comps_pe")
        self.assertIn("≤ 0", u["reason"][0])

    def test_too_few_peers(self):
        bars, unav = F.comps_bars(TARGET, [_peer("A3", pe=5.0), _peer("B3", pe=6.0)], "BRL")
        self.assertFalse(any(b["key"] == "comps_pe" for b in bars))
        self.assertIn("só 2 pares", next(u for u in unav if u["key"] == "comps_pe")["reason"][0])

    def test_ev_bridge(self):
        peers = [_peer(x, ev_ebitda=v) for x, v in (("A3", 6.0), ("B3", 8.0), ("C3", 10.0), ("D3", 12.0))]
        bars, _ = F.comps_bars(TARGET, peers, "BRL")
        b = next(b for b in bars if b["key"] == "comps_ev_ebitda")
        ebitda, net_debt, shares = 150.0 / 10.0, 150.0 - 100.0, 100.0 / 10.0
        self.assertAlmostEqual(b["low"], (7.5 * ebitda - net_debt) / shares)    # p25 of 6, 8, 10, 12 = 7.5
        self.assertAlmostEqual(b["mid"], (9.0 * ebitda - net_debt) / shares)
        self.assertAlmostEqual(b["high"], (10.5 * ebitda - net_debt) / shares)
        nd = next(c for c in b["components"] if c["label"][1].startswith("Net debt"))
        self.assertAlmostEqual(nd["value"], 50.0)
        self.assertEqual(nd["date"], "2026-11-06")

    def test_financials_refuse_ev_multiples(self):
        peers = [_peer(x, pe=v, pvp=v / 5, ev_ebitda=v, ev_revenue=v / 4) for x, v in (("A3", 6.0), ("B3", 8.0), ("C3", 10.0))]
        bank = {**TARGET, "sector": "Finance"}
        bars, unav = F.comps_bars(bank, peers, "BRL", financial=F.financial_reason(None, bank))
        self.assertEqual({b["key"] for b in bars}, {"comps_pe", "comps_pb"})
        reasons = {u["key"]: u["reason"] for u in unav}
        for k in ("comps_ev_ebitda", "comps_ev_revenue"):
            self.assertIn("EV não significativo", reasons[k][0])
            self.assertIn("Finance", reasons[k][1])
        # DCF's own flag wins over brapi's sector name when DCF answered
        self.assertIsNotNone(F.financial_reason({"financial": True}, TARGET))
        self.assertIsNone(F.financial_reason({"financial": False}, bank))
        self.assertIsNone(F.financial_reason(None, {**TARGET, "sector": "Industrials"}))

    def test_ev_bridge_negative_equity_unavailable(self):
        peers = [_peer(x, ev_revenue=v) for x, v in (("A3", 0.1), ("B3", 0.2), ("C3", 0.3))]
        bars, unav = F.comps_bars(TARGET, peers, "BRL")
        self.assertFalse(any(b["key"] == "comps_ev_revenue" for b in bars))
        self.assertIn("≤ 0", next(u for u in unav if u["key"] == "comps_ev_revenue")["reason"][0])


class PriceRangeTest(unittest.TestCase):
    def test_52w_high_low(self):
        bars = _bars(500)
        b = F.range_52w_bar(bars, "BRL")
        win = [x for x in bars if x["date"] >= (date(2026, 11, 6) - timedelta(days=365)).isoformat()]
        self.assertAlmostEqual(b["low"], win[0]["close"] - 1)
        self.assertAlmostEqual(b["high"], win[-1]["close"] + 1)
        self.assertIsNone(b["mid"])
        self.assertFalse(b["partial"])
        self.assertEqual(b["as_of"], "2026-11-06")

    def test_52w_closes_when_a_bar_lacks_high_low(self):
        bars = _bars(400)
        bars[-1] = {**bars[-1], "high": None}
        b = F.range_52w_bar(bars, "BRL")
        self.assertAlmostEqual(b["high"], bars[-1]["close"])
        self.assertIn("closes", b["method"][1])

    def test_52w_short_history_uses_quote_fields(self):
        b = F.range_52w_bar(_bars(80), "BRL", {"high52": 70.0, "low52": 40.0, "date": "2026-11-06", "source": "brapi"})
        self.assertEqual((b["low"], b["high"]), (40.0, 70.0))
        b2 = F.range_52w_bar(_bars(80), "BRL", None)
        self.assertTrue(b2["partial"])
        with self.assertRaises(LookupError):
            F.range_52w_bar(_bars(20), "BRL", None)

    def test_long_range_partial_and_missing(self):
        full = F.range_long_bar(_bars(5 * 366), "BRL")
        self.assertFalse(full["partial"])
        part = F.range_long_bar(_bars(3 * 365), "BRL")
        self.assertTrue(part["partial"])
        self.assertTrue(part["missing"][0].startswith("history 3.0y"))
        with self.assertRaises(LookupError):
            F.range_long_bar(_bars(200), "BRL")

    @staticmethod
    def _raw_history():
        """COTAHIST as traded (40.00 before a 4:1 split whose last cum date is 2024-03-01), brapi after (10.00)."""
        return [{"date": "2024-01-02", "open": 40.0, "close": 40.0, "high": 41.0, "low": 39.0, "source": cotahist.SOURCE,
                 "ingested_at": "2024-07-01T00:00:00Z"},
                {"date": "2024-06-03", "open": 10.0, "close": 10.0, "high": 10.5, "low": 9.5, "source": "brapi",
                 "ingested_at": "2024-07-01T00:00:00Z"},
                {"date": "2024-06-04", "open": 0.0, "close": 0.0, "high": None, "low": None, "source": "brapi",
                 "ingested_at": "2024-07-01T00:00:00Z"}]

    def test_restate_h_prices_current_units_not_divided_again(self):
        # What app.h_prices returns when brapi's share events were read: COTAHIST already ÷ 4, the as-traded close in
        # close_raw (older versions also recorded the factor in split_adj: that shape must not be divided either).
        extra = {}
        bars, _ = app._current_units(self._raw_history(), [], {"share_events": [
            {"date": "2024-03-01", "factor": 4, "label": "DESDOBRAMENTO"}]}, extra)
        self.assertEqual(extra["cotahist_units"], "current")
        self.assertEqual((bars[0]["close"], bars[0]["close_raw"]), (10.0, 40.0))
        legacy = [{**bars[0], "split_adj": 4.0}, *bars[1:]]
        for shape in (bars, legacy):
            for events in ([("2024-03-01", 4.0)], None):
                out, notes = F.restate_bars(shape, cotahist.SOURCE, events, extra["cotahist_units"])
                self.assertEqual([b["close"] for b in out], [10.0, 10.0])   # not 0.625 (÷ 4 three times); zero close dropped
                self.assertEqual(out[0]["high"], 41.0 / 4)
                self.assertEqual(notes, [])
            # a bar carrying close_raw is current even when the caller does not pass the units
            out, _ = F.restate_bars(shape, cotahist.SOURCE, [("2024-03-01", 4.0)])
            self.assertEqual(out[0]["close"], 10.0)

    def test_restate_h_prices_raw_units(self):
        # brapi's share events not read: h_prices leaves COTAHIST as traded (cotahist_units "raw").
        extra = {}
        bars, _ = app._current_units(self._raw_history(), [], None, extra)
        self.assertEqual(extra["cotahist_units"], "raw")
        out, notes = F.restate_bars(bars, cotahist.SOURCE, [("2024-03-01", 4.0)], "raw")
        self.assertEqual([b["close"] for b in out], [10.0, 10.0])
        self.assertEqual(notes, [])
        out, notes = F.restate_bars(bars, cotahist.SOURCE, None, "raw")
        self.assertEqual(out[0]["close"], 40.0)                       # unknown: kept, flagged
        self.assertEqual(len(notes), 1)
        self.assertIn("não verificada", notes[0][0])

    def test_restate_us_split_adj(self):
        out, _ = F.restate_bars([{"date": "2020-01-02", "close": 400.0, "high": 404.0, "low": 396.0, "split_adj": 4.0,
                                  "source": "Tiingo"}], cotahist.SOURCE, None, None)
        self.assertEqual((out[0]["close"], out[0]["high"], out[0]["low"]), (100.0, 101.0, 99.0))

    def test_52w_hole_in_history_is_partial(self):
        # 3 months of recent bars plus an old import a year back: spans the year, but is not a 52-week history
        recent = _bars(90)
        old = _bars(364)[:5]
        bars = old + recent
        b = F.range_52w_bar(bars, "BRL")
        self.assertTrue(b["partial"])
        self.assertTrue(any(m.startswith("gap") for m in b["missing"]))
        self.assertTrue(any(m.startswith("sessions") for m in b["missing"]))
        self.assertFalse(any(m.startswith("history") for m in b["missing"]))
        self.assertFalse(F.range_52w_complete(F.price_range(bars, F.YEAR_DAYS)))
        # brapi's own 52-week fields win over a history with holes
        q = F.range_52w_bar(bars, "BRL", {"high52": 70.0, "low52": 40.0, "date": "2026-11-06", "source": "brapi"})
        self.assertEqual((q["low"], q["high"], q["partial"]), (40.0, 70.0, False))

    def test_52w_span_threshold(self):
        b = F.range_52w_bar(_bars(330), "BRL")   # 330 of 365 days: no longer counted as a full year
        self.assertTrue(b["partial"])
        self.assertTrue(b["missing"][0].startswith("history<"))

    def test_long_range_hole_is_partial(self):
        bars = _bars(5 * 366)
        cut0, cut1 = "2023-01-01", "2023-04-01"
        b = F.range_long_bar([x for x in bars if not cut0 <= x["date"] < cut1], "BRL")
        self.assertTrue(b["partial"])
        self.assertTrue(any(m.startswith("gap") for m in b["missing"]))
        self.assertIn("partial range", b["method"][1])

    def test_unavailable_reasons_in_both_languages(self):
        with self.assertRaises(F.Unavailable) as cm:
            F.range_long_bar(_bars(200), "BRL")
        pt, en = cm.exception.pair
        self.assertIn("histórico de preços", pt)
        self.assertIn("price history", en)
        self.assertEqual(str(cm.exception), pt)


def _grid(center_rows, center_cols, f, step_r=1.0, step_c=0.5):
    rows = [center_rows + step_r * i for i in range(-2, 3)]
    cols = [center_cols + step_c * i for i in range(-2, 3)]
    return {"rows": rows, "cols": cols, "values": [[f(r, c) for c in cols] for r in rows]}


def _dcf_out(per=40.0, model="fcff", currency="BRL", tv="gordon"):
    g = _grid(12.0, 4.0, lambda w, gg: per * (1 + (12.0 - w) * 0.1 + (gg - 4.0) * 0.05))
    sens = {"wacc_g": {**g, "row_key": "wacc", "col_key": "g"}} if model == "fcff" else {"ke_g": {**g, "row_key": "ke", "col_key": "g"}}
    return {"currency": currency, "model": model, "name": "Alvo S.A.", "settings": {"tv": tv},
            "valuation": {"per_share": per, "wacc": 12.0, "ke": 12.0, "g": 4.0, "net_debt": 1e9, "shares": 1e8},
            "sensitivity": sens, "inputs": {"shares": {"date": "2026-06-30", "source": "CVM"}},
            "basis": {"valuation_date": "2026-11-06", "sources": ["CVM DFP/ITR"], "price": {"price": 35.0, "date": "2026-11-06"},
                      "filings": [{"label": "LTM 3T26", "doc": "ITR", "dt_refer": "2026-09-30", "available_at": "2026-10-30"}]},
            "warnings": [], "missing": [],
            "history": []}


class DcfTest(unittest.TestCase):
    def test_inner_grid_range(self):
        b = F.dcf_bar(_dcf_out(), "BRL")
        # inner block: WACC 11..13 × g 3.5..4.5 -> min at WACC 13, g 3.5; max at WACC 11, g 4.5
        self.assertAlmostEqual(b["low"], 40.0 * (1 - 0.1 - 0.025))
        self.assertAlmostEqual(b["high"], 40.0 * (1 + 0.1 + 0.025))
        self.assertEqual(b["mid"], 40.0)
        self.assertEqual(b["as_of"], "2026-11-06")
        self.assertEqual(sum(1 for c in b["components"] if c["source"] == "sensitivity"), 9)

    def test_rim_uses_ke_grid(self):
        b = F.dcf_bar(_dcf_out(model="rim"), "BRL")
        self.assertEqual(b["model"], "rim")
        self.assertLess(b["low"], 40.0)

    def test_missing_value_and_currency(self):
        out = {**_dcf_out(), "valuation": None, "missing": ["wacc"]}
        with self.assertRaisesRegex(LookupError, "wacc"):
            F.dcf_bar(out, "BRL")
        with self.assertRaisesRegex(LookupError, "moedas diferentes"):
            F.dcf_bar(_dcf_out(currency="USD"), "BRL")

    def test_no_grid_is_partial(self):
        out = {**_dcf_out(), "sensitivity": {}}
        b = F.dcf_bar(out, "BRL")
        self.assertEqual((b["low"], b["mid"], b["high"]), (40.0, 40.0, 40.0))
        self.assertTrue(b["partial"])

    def test_non_positive_grid_cells_flag_partial(self):
        out = _dcf_out()
        g = out["sensitivity"]["wacc_g"]
        g["values"][3][1], g["values"][3][2], g["values"][2][3] = -5.0, None, -1.0   # WACC+1pp row, g ≤ … cells
        b = F.dcf_bar(out, "BRL")
        self.assertTrue(b["partial"])
        self.assertTrue(any(m.startswith("sensitivity: 3/9") for m in b["missing"]))
        self.assertTrue(any("subestima" in n[0] for n in b["notes"]))
        self.assertGreater(b["low"], 0)
        left_out = [c for c in b["components"] if c["source"] == "sensitivity" and "(left out)" in c["label"][1]]
        self.assertEqual(len(left_out), 3)

    def test_cases_bar(self):
        cases = [{"name": "bear", "version": 2, "summary": {"per_share": 30.0, "computed_at": "2026-10-01T00:00:00Z"}},
                 {"name": "Base", "version": 1, "summary": {"per_share": 42.0, "computed_at": "2026-11-01T00:00:00Z"}},
                 {"name": "bull", "version": 1, "summary": {"per_share": 55.0, "computed_at": "2026-10-15T00:00:00Z"}},
                 {"name": "broken", "version": 1, "summary": {"error": "x"}}]
        b = F.cases_bar(cases, "BRL", "BRL", [])
        self.assertEqual((b["low"], b["mid"], b["high"]), (30.0, 42.0, 55.0))
        self.assertTrue(b["personal"])
        self.assertFalse(b["partial"])
        self.assertEqual(b["as_of"], "2026-11-01")
        with self.assertRaises(LookupError):
            F.cases_bar([cases[-1]], "BRL", "BRL", [])
        # without the share-event list the values cannot be checked against today's share units
        nb = F.cases_bar(cases, "BRL", "BRL", None)
        self.assertTrue(nb["partial"])
        self.assertIn("share_events", nb["missing"])

    def test_cases_valued_before_a_split_are_restated(self):
        # "old" valued as of 2019 (as-traded units) and "pre" computed on 2020 data: both before a 4:1 split in 2021;
        # "new" computed after it.
        cases = [{"name": "old", "version": 1, "created_at": "2026-01-05T00:00:00Z",
                  "summary": {"per_share": 80.0, "asof": "2019-06-30", "price_date": "2019-06-28",
                              "valuation_date": "2019-06-30", "computed_at": "2026-01-05T00:00:00Z"}},
                 {"name": "pre", "version": 1, "created_at": "2020-08-01T00:00:00Z",
                  "summary": {"per_share": 100.0, "valuation_date": "2020-08-01", "computed_at": "2020-08-01T10:00:00Z"}},
                 {"name": "new", "version": 3, "created_at": "2026-11-01T00:00:00Z",
                  "summary": {"per_share": 30.0, "valuation_date": "2026-11-01", "computed_at": "2026-11-01T10:00:00Z"}}]
        b = F.cases_bar(cases, "BRL", "BRL", [("2021-03-01", 4.0)])
        vals = {c["label"][1].split(" ")[0]: c["value"] for c in b["components"] if c["value"] is not None}
        self.assertEqual(vals, {"old": 20.0, "pre": 25.0, "new": 30.0})
        self.assertEqual((b["low"], b["high"]), (20.0, 30.0))
        old = next(c for c in b["components"] if c["label"][1].startswith("old v1"))
        self.assertEqual(old["date"], "2019-06-30")                     # dated by its valuation date, not when saved
        self.assertIn("valued as of 2019-06-30", old["label"][1])
        saved = next(c for c in b["components"] if c["label"][1] == "old: saved on")
        self.assertEqual(saved["date"], "2026-01-05")
        self.assertTrue(any("÷ 4" in n[1] for n in b["notes"]))
        self.assertEqual(b["as_of"], "2026-11-01")
        self.assertEqual(F.case_units_date(cases[0]), "2019-06-28")


class AnalystAndOwnPeTest(unittest.TestCase):
    def test_analyst_missing_raises(self):
        with self.assertRaisesRegex(LookupError, "sem estimativas disponíveis"):
            F.analyst_bar({"target_mean": None}, "BRL")

    def test_analyst_partial(self):
        b = F.analyst_bar({"target_mean": 28.0, "n_analysts": 5, "ingested_at": "2026-11-06T00:00:00Z"}, "BRL")
        self.assertEqual((b["low"], b["mid"], b["high"]), (28.0, 28.0, 28.0))
        self.assertTrue(b["partial"])
        self.assertIn("target_low", b["missing"])

    def test_own_pe(self):
        bars = _bars(5 * 366, base=20.0, step=lambda i: 20.0)
        hist = [{"kind": "FY", "label": f"FY {y}", "end": f"{y}-12-31", "available_at": f"{y + 1}-03-01", "ni": ni, "doc": "DFP"}
                for y, ni in ((2020, 50.0), (2021, 100.0), (2022, 100.0), (2023, -10.0), (2024, 200.0), (2025, 200.0))]
        hist.append({"kind": "LTM", "label": "LTM 3T26", "end": "2026-09-30", "available_at": "2026-10-30", "ni": 200.0, "doc": "ITR"})
        b = F.own_pe_bar(hist, bars, "BRL", shares=10.0)
        # flat price 20: implied = 20 × 200 / NI_known -> 40 (NI 100), excluded (NI < 0), 20 (NI 200)
        self.assertAlmostEqual(b["high"], 40.0)
        self.assertAlmostEqual(b["low"], 20.0)
        self.assertTrue(any("≤ 0" in n[0] for n in b["notes"]))
        with self.assertRaisesRegex(LookupError, "≤ 0"):
            F.own_pe_bar([{**h, "ni": -1.0} if h["kind"] == "LTM" else h for h in hist], bars, "BRL")

    def test_own_pe_filing_counts_from_the_next_session(self):
        bars = [{"date": d, "close": 20.0, "high": None, "low": None, "source": "brapi"}
                for d in ("2026-03-02", "2026-03-03", "2026-03-04")]
        hist = [{"kind": "FY", "label": "FY 2024", "end": "2024-12-31", "available_at": "2025-03-01", "ni": 100.0},
                {"kind": "FY", "label": "FY 2025", "end": "2025-12-31", "available_at": "2026-03-03T19:00:00", "ni": 200.0}]
        b = F.own_pe_bar(hist, bars, "BRL", min_obs=1)
        # 03-02 and 03-03 (delivery day, after the close) still use FY 2024: implied 40, 40, then 20
        self.assertAlmostEqual(b["mid"], 40.0)
        self.assertAlmostEqual(b["low"], 20.0 + 0.1 * 2 * 20.0)    # p10 of [20, 40, 40]

    def test_own_pe_p10_median_p90(self):
        bars = [{"date": (date(2026, 1, 5) + timedelta(days=i)).isoformat(), "close": float(i + 1), "high": None,
                 "low": None, "source": "brapi"} for i in range(11)]
        hist = [{"kind": "FY", "label": "FY 2024", "end": "2024-12-31", "available_at": "2025-03-01", "ni": 50.0}]
        b = F.own_pe_bar(hist, bars, "BRL", shares=5.0, min_obs=1)
        # constant earnings: implied = close 1..11 -> p10 = 2, median = 6, p90 = 10 (not the peers' p25/p75)
        self.assertEqual((b["low"], b["mid"], b["high"]), (2.0, 6.0, 10.0))
        pe = {c["label"][1]: c["value"] for c in b["components"] if c["unit"] == "x"}
        self.assertAlmostEqual(pe["P/E p10"], 2.0 * 5.0 / 50.0)
        self.assertAlmostEqual(pe["P/E p90"], 10.0 * 5.0 / 50.0)

    def test_own_pe_undated_fiscal_year_noted(self):
        bars = [{"date": (date(2026, 1, 5) + timedelta(days=i)).isoformat(), "close": 10.0, "high": None, "low": None,
                 "source": "brapi"} for i in range(5)]
        hist = [{"kind": "FY", "label": "FY 2024", "end": "2024-12-31", "available_at": "2025-03-01", "ni": 50.0},
                {"kind": "FY", "label": "FY 2025", "end": "2025-12-31", "available_at": None, "ni": 80.0}]
        b = F.own_pe_bar(hist, bars, "BRL", min_obs=1)
        self.assertTrue(b["partial"])
        self.assertIn("available_at: FY 2025", b["missing"])
        self.assertTrue(any("FY 2025" in n[1] and "skipped" in n[1] for n in b["notes"]))


class AssembleTest(unittest.TestCase):
    def test_mixed_currency_refused(self):
        usd = F._bar("dcf", ["DCF", "DCF"], 8.0, 10.0, 12.0, "USD", "SEC", "2026-11-06", ["m", "m"])
        brl = F._bar("range_52w", ["52s", "52w"], 40.0, None, 60.0, "BRL", "brapi", "2026-11-06", ["m", "m"])
        out = F.assemble("AAPL34", {"value": 50.0, "date": "2026-11-06"}, "BRL", [usd, brl], [])
        self.assertEqual([b["key"] for b in out["bars"]], ["range_52w"])
        u = out["unavailable"][0]
        self.assertEqual(u["key"], "dcf")
        self.assertIn("moedas diferentes", u["reason"][0])
        self.assertAlmostEqual(out["bars"][0]["vs_price"]["low"], -20.0)
        self.assertLess(out["axis"]["min"], 40.0)
        self.assertGreater(out["axis"]["max"], 60.0)


def _comps_res(target_extra=None):
    peers = [_peer(x, pe=v, pvp=v / 4, statement_date="2025-12-31") for x, v in (("A3", 6.0), ("B3", 8.0), ("C3", 10.0), ("D3", 12.0))]
    return {"target": {**TARGET, "ticker": "WEGE3", **(target_extra or {})}, "peers": peers, "source": "brapi Pro",
            "selection": {"method": "sector", "sector": "Bens Industriais"}}


class FootballTest(unittest.TestCase):
    def _run(self, ticker="WEGE3", q=None, comps=None, dcf_out=None, cases=None, forms=None, events=None,
             today=date(2026, 11, 10)):
        prices = {"bars": _bars(6 * 365), "notes": [], "name": "WEG ON", "sources": ["brapi"], "ingested_at": None, "errors": []}
        filer = {"forms": forms or ["10-Q", "8-K", "10-K"], "cik": 1, "fetched_at": None}
        with mock.patch.object(F, "_prices", return_value=prices), \
             mock.patch.object(F, "_dcf", return_value=dcf_out or _dcf_out()), \
             mock.patch.object(F, "_comps", return_value=comps or _comps_res()), \
             mock.patch.object(F, "_cases", return_value=cases or []), \
             mock.patch.object(F, "_share_events", return_value=events or []), \
             mock.patch.object(F, "_us_filer", return_value=filer), \
             mock.patch.object(F, "_today", return_value=today), \
             mock.patch.object(F, "_quote52", side_effect=AssertionError("no quote needed")):
            return F.football(ticker, q or {})

    def test_missing_estimates_bar_omitted(self):
        out = self._run()
        keys = [b["key"] for b in out["bars"]]
        self.assertNotIn("analyst", keys)
        u = next(u for u in out["unavailable"] if u["key"] == "analyst")
        self.assertIn("sem estimativas disponíveis", u["reason"][0])
        self.assertEqual(keys[0], "dcf")
        self.assertIn("comps_pe", keys)
        self.assertIn("range_52w", keys)
        self.assertEqual(out["mode"], "public")
        self.assertFalse(out["personal"])
        for b in out["bars"]:
            self.assertIsNotNone(b["low"])
            self.assertIsNotNone(b["source"])
            self.assertTrue(b["method"])

    def test_cases_mode_is_personal(self):
        cases = [{"name": "base", "version": 1, "summary": {"per_share": 41.0, "computed_at": "2026-11-01T00:00:00Z"}}]
        out = self._run(q={"cases": "1"}, cases=cases)
        b = next(b for b in out["bars"] if b["key"] == "dcf_cases")
        self.assertTrue(b["personal"])
        self.assertTrue(out["personal"])
        self.assertEqual(out["mode"], "cases")

    def test_cases_mode_restates_with_share_events(self):
        cases = [{"name": "base", "version": 1, "summary": {"per_share": 160.0, "asof": "2019-06-28",
                                                            "valuation_date": "2019-06-28", "computed_at": "2026-11-01T00:00:00Z"}}]
        out = self._run(q={"cases": "1"}, cases=cases, events=[("2021-03-01", 4.0)])
        b = next(b for b in out["bars"] if b["key"] == "dcf_cases")
        self.assertEqual(b["mid"], 40.0)
        self.assertEqual(b["as_of"], "2019-06-28")

    def test_bdr_refuses_fundamentals(self):
        out = self._run("AAPL34")
        self.assertEqual({b["key"] for b in out["bars"]}, {"range_52w", "range_5y"})
        reasons = {u["key"]: u["reason"][0] for u in out["unavailable"]}
        for k in ("dcf", "comps", "analyst", "own_pe"):
            self.assertIn("moedas diferentes", reasons[k])

    def test_adr_detected_from_sec_forms(self):
        # A 20-F filer: DCF answers in USD (dcf._us_base always does), but the value is per ordinary share and the
        # price per ADS — the fundamentals-based bars are refused, the price ranges stay.
        out = self._run("EDU.US", q={"cases": "1"}, dcf_out=_dcf_out(currency="USD"), forms=["6-K", "6-K", "20-F", "6-K"],
                        cases=[{"name": "base", "version": 1, "summary": {"per_share": 41.0, "computed_at": "2026-11-01T00:00:00Z"}}])
        self.assertEqual(out["currency"], "USD")
        self.assertEqual(out["foreign_issuer"], "20-F")
        self.assertEqual({b["key"] for b in out["bars"]}, {"range_52w", "range_5y"})
        reasons = {u["key"]: u["reason"] for u in out["unavailable"]}
        for k in ("dcf", "dcf_cases", "own_pe"):
            self.assertIn("emissor estrangeiro", reasons[k][0])
            self.assertIn("ADS ratio", reasons[k][1])

    def test_foreign_issuer_rule(self):
        self.assertEqual(F.foreign_issuer(["6-K", "20-F", "6-K", "10-K"]), "20-F")   # the latest annual report decides
        self.assertEqual(F.foreign_issuer(["40-F/A", "6-K"]), "40-F/A")
        self.assertIsNone(F.foreign_issuer(["10-Q", "8-K", "10-K", "20-F"]))           # moved to domestic forms
        self.assertEqual(F.foreign_issuer(["6-K", "F-1"]), "6-K")
        self.assertIsNone(F.foreign_issuer([]))

    def test_us_filer_reads_sec_submissions(self):
        from personalbb_worker.sources import edgar
        subs = {"filings": {"recent": {"form": ["6-K", "20-F", "6-K"]}}}
        with mock.patch.object(edgar, "lookup", return_value={"cik": "1372920", "name": "New Oriental"}) as lk, \
             mock.patch.object(edgar, "submissions", return_value=(subs, {"fetched_at": "2026-11-10T00:00:00Z"})) as sb:
            got = F._us_filer("EDU.US")
        lk.assert_called_once_with("EDU")
        sb.assert_called_once_with(1372920)
        self.assertEqual(F.foreign_issuer(got["forms"]), "20-F")

    def test_us_domestic_end_to_end(self):
        hist = [{"kind": "FY", "label": f"FY {y}", "end": f"{y}-09-30", "available_at": f"{y}-11-01", "ni": 100.0 + y - 2020,
                 "doc": "10-K"} for y in range(2019, 2026)]
        out = self._run("AAPL.US", dcf_out={**_dcf_out(currency="USD"), "history": hist})
        keys = [b["key"] for b in out["bars"]]
        self.assertEqual(keys, ["dcf", "own_pe", "range_52w", "range_5y"])
        self.assertIsNone(out["foreign_issuer"])
        self.assertEqual(out["unit"][1], "US$/share")
        self.assertEqual({u["key"] for u in out["unavailable"]}, {"comps", "analyst"})
        self.assertFalse(out["price"]["stale"])

    def test_sec_check_failure_flags_fundamentals(self):
        hist = [{"kind": "FY", "label": f"FY {y}", "end": f"{y}-09-30", "available_at": f"{y}-11-01", "ni": 100.0,
                 "doc": "10-K"} for y in range(2019, 2026)]
        prices = {"bars": _bars(6 * 365), "notes": [], "name": None, "sources": ["Tiingo"], "ingested_at": None, "errors": []}
        with mock.patch.object(F, "_us_filer", side_effect=LookupError("SEC fora")), \
             mock.patch.object(F, "_prices", return_value=prices), \
             mock.patch.object(F, "_dcf", return_value={**_dcf_out(currency="USD"), "history": hist}), \
             mock.patch.object(F, "_today", return_value=date(2026, 11, 10)):
            out = F.football("AAPL.US", {})
        b = next(b for b in out["bars"] if b["key"] == "dcf")
        self.assertTrue(b["partial"])
        self.assertIn("adr_check", b["missing"])
        self.assertIn("SEC fora", out["errors"]["filer"])

    def test_financial_company_has_no_ev_bars(self):
        comps = _comps_res({"ev_ebitda": 9.0, "ev_revenue": 2.0})
        for p in comps["peers"]:
            p.update(ev_ebitda=8.0, ev_revenue=1.5)
        out = self._run("ITUB4", comps=comps, dcf_out={**_dcf_out(model="rim"), "financial": True})
        keys = {b["key"] for b in out["bars"]}
        self.assertTrue({"comps_pe", "comps_pb"} <= keys)
        self.assertFalse(keys & {"comps_ev_ebitda", "comps_ev_revenue"})
        reasons = {u["key"]: u["reason"][0] for u in out["unavailable"]}
        self.assertIn("EV não significativo", reasons["comps_ev_ebitda"])
        # the same company without the flag gets them
        out2 = self._run("WEGE3", comps=comps)
        self.assertTrue({"comps_ev_ebitda", "comps_ev_revenue"} <= {b["key"] for b in out2["bars"]})

    def test_stale_price_flagged(self):
        out = self._run(today=date(2026, 11, 30))
        self.assertTrue(out["price"]["stale"])
        self.assertEqual(out["price"]["age_sessions"], 16)
        self.assertTrue(any("desatualizado" in n[0] for n in out["notes"]))
        fresh = self._run()
        self.assertFalse(fresh["price"]["stale"])
        self.assertEqual(fresh["notes"], [])
        self.assertEqual(F.sessions_since("2026-11-06", date(2026, 11, 10)), 2)   # Fri -> Mon, Tue

    def test_english_reasons_are_english(self):
        prices = {"bars": _bars(400), "notes": [], "name": None, "sources": ["brapi"], "ingested_at": None, "errors": []}
        with mock.patch.object(F, "_prices", return_value=prices), \
             mock.patch.object(F, "_dcf", return_value={**_dcf_out(), "valuation": None, "missing": ["wacc"]}), \
             mock.patch.object(F, "_comps", return_value=_comps_res()), \
             mock.patch.object(F, "_today", return_value=date(2026, 11, 10)):
            out = F.football("WEGE3", {})
        reasons = {u["key"]: u["reason"] for u in out["unavailable"]}
        for k in ("range_5y", "dcf", "analyst", "own_pe"):
            self.assertNotEqual(reasons[k][0], reasons[k][1], k)
        self.assertEqual(reasons["analyst"][1], "no estimates available")

    def test_comps_failure_is_listed(self):
        prices = {"bars": _bars(400), "notes": [], "name": None, "sources": ["brapi"], "ingested_at": None, "errors": []}
        with mock.patch.object(F, "_prices", return_value=prices), \
             mock.patch.object(F, "_dcf", side_effect=LookupError("sem receita")), \
             mock.patch.object(F, "_comps", side_effect=LookupError("brapi Pro token ausente")):
            out = F.football("WEGE3", {})
        reasons = {u["key"]: u["reason"][0] for u in out["unavailable"]}
        self.assertIn("token ausente", reasons["comps"])
        self.assertIn("sem estimativas disponíveis", reasons["analyst"])
        self.assertIn("sem receita", reasons["dcf"])
        self.assertIn("range_5y", reasons)
        self.assertEqual([b["key"] for b in out["bars"]], ["range_52w"])

    def test_other_markets_refused(self):
        with self.assertRaises(ValueError):
            F.football("BTC.CRYPTO", {})
        with self.assertRaises(ValueError):
            F.football("PETR4", {"n": "99"})

    def test_route_pattern(self):
        import re
        pat, fn = F.ROUTES_GET[0]
        self.assertTrue(re.match(pat, "/api/ffld/AAPL.US"))
        self.assertIs(fn, F.h_ffld)


if __name__ == "__main__":
    unittest.main()
