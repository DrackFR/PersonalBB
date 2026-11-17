"""CLIO (ernnote.py): the post-result sheet's kernels and assembly, the numbered facts and the AI note — offline:
statements, releases, prices, filings, Finnhub and the model are stubbed."""

from _isolation import TMP as _TMP  # noqa: F401

import json
import math
import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import ai, apidoc, app, ernnote as E, events, store

TODAY = "2026-11-17"

# quarterly 3-month values per fiscal year (None = not filed)
Q = {
    "SALES": {2024: [90, 95, 100, 105], 2025: [100, 110, 120, 130], 2026: [115, 125, 140, None]},
    "EBIT": {2024: [9, 9, 10, 11], 2025: [10, 11, 12, 13], 2026: [12, 14, 21, None]},
    "NI": {2024: [5, 5, 6, 6], 2025: [6, 6, 7, 8], 2026: [7, 8, 9, None]},
    "EPS": {2024: [0.5, 0.5, 0.6, 0.6], 2025: [0.6, 0.6, 0.7, 0.8], 2026: [0.7, 0.8, 0.9, None]},
}
DA_YTD = {2024: [2, 4, 6, 8], 2025: [2, 4, 6, 8], 2026: [3, 6, 9, None]}   # D&A filed year to date only
NETDEBT = {"2025-09-30": 50.0, "2026-06-30": 60.0, "2026-09-30": 55.0}
ENDS = ["03-31", "06-30", "09-30", "12-31"]
STARTS = ["01-01", "04-01", "07-01", "10-01"]


class FakeSrc:
    """The calendar / dur / inst / avail interface earnmatrix.build reads (a December fiscal year)."""

    def calendar(self):
        return {y: {"s0": f"{y}-01-01", "ends": [f"{y}-{e}" for e in ENDS]} for y in (2024, 2025, 2026)}

    def avail(self, end):
        return {"2026-09-30": "2026-10-28", "2026-06-30": "2026-07-30"}.get(end, end)

    def _k(self, start, end):
        y = int(end[:4])
        k = [f"{y}-{e}" for e in ENDS].index(end)
        return y, k, start == f"{y}-01-01", start == f"{y}-{STARTS[k]}"

    def dur(self, fig, start, end):
        y, k, ytd, direct = self._k(start, end)
        if fig == "DA":
            return DA_YTD[y][k] if ytd else None
        if fig == "EBITDA":
            return None
        vals = Q.get(fig, {}).get(y)
        if not vals:
            return None              # CFO: never filed here
        if direct:
            return vals[k]
        if ytd and all(v is not None for v in vals[:k + 1]):
            return sum(vals[:k + 1])
        return None

    def inst(self, fig, end):
        return NETDEBT.get(end) if fig == "NETDEBT" else None


def closes():
    """Sessions 2026-06-01… (every calendar day, simple), a zig-zag stock, a +5% jump on 2026-10-29 (day 0), flat-ish index."""
    d0 = date(2026, 6, 1)
    stock, bench, px = {}, {}, 20.0
    for i in range(170):
        day = (d0 + timedelta(days=i)).isoformat()
        if day == "2026-10-29":
            px *= 1.05
        else:
            px *= 1 + 0.01 * (1 if i % 2 else -1)
        stock[day], bench[day] = px, 1000.0 * (1.001 ** i)
    return stock, bench


def deps(history=None, docs=None, cal=None, market="BR"):
    stock, bench = closes()
    hist = history if history is not None else [
        {"period_end": "2026-09-30", "release": "2026-10-28", "kind": "ITR", "link": "https://cvm/itr3", "doc_title": "Press release 3T26", "timing": "amc"},
        {"period_end": "2026-06-30", "release": "2026-07-30", "kind": "ITR", "link": "https://cvm/itr2", "doc_title": "Press release 2T26", "timing": "amc"}]
    items = docs if docs is not None else [
        {"delivered": "2026-10-28", "category": "ITR", "type": "ITR", "subject": "Informações trimestrais", "link": "https://cvm/itr-doc"},
        {"delivered": "2026-10-29", "category": "Comunicado ao Mercado", "subject": "Apresentação de resultados", "link": "javascript:alert(1)"},
        {"delivered": "2026-10-10", "category": "Fato Relevante", "subject": "Antigo", "link": "https://cvm/old"},
        {"delivered": "2026-10-28", "category": "news", "subject": "Notícia", "link": "https://n/1", "src": "Finnhub"}]
    info = {"ticker": "TEST3" if market == "BR" else "TEST.US", "name": "Teste SA", "market": market, "symbol": "TEST",
            "currency": "BRL" if market == "BR" else "USD", "source": "CVM DFP/ITR" if market == "BR" else "SEC EDGAR XBRL",
            "fetched_at": "2026-11-17T10:00:00+00:00", "errors": []}
    return {"load": lambda t: (FakeSrc(), info), "releases": lambda t: {"history": hist, "errors": []},
            "panel": lambda t: (events.Panel(stock, bench), "Ibovespa", "test closes"),
            "docs": lambda t, y: {"items": items}, "calendar": lambda sym, day: cal or []}


class Kernels(unittest.TestCase):
    def test_change_ratio_ttm(self):
        self.assertAlmostEqual(E.change(110, 100), 0.10)
        self.assertAlmostEqual(E.change(-5, -10), 0.5)             # a smaller loss is an improvement
        self.assertIsNone(E.change(1, 0))
        self.assertIsNone(E.change(None, 1))
        self.assertIsNone(E.ratio(5, 0))
        self.assertIsNone(E.ratio(5, -10))
        self.assertAlmostEqual(E.ratio(5, 20), 0.25)
        self.assertEqual(E.ttm_sum([1, 2, 3, 4, 5]), 14)
        self.assertIsNone(E.ttm_sum([1, None, 3, 4]))
        self.assertIsNone(E.ttm_sum([1, 2, 3]))

    def test_log_vol(self):
        xs = [100 * (1.01 if i % 2 else 0.99) ** 1 for i in range(10)]
        self.assertEqual(E.log_vol(xs)[0], None)                  # under VOL_MIN returns
        px = [100.0]
        for i in range(40):
            px.append(px[-1] * (1.02 if i % 2 else 0.98))
        vol, n = E.log_vol(px)
        rets = [math.log(px[i] / px[i - 1]) for i in range(1, len(px))]
        m = sum(rets) / len(rets)
        self.assertEqual(n, 40)
        self.assertAlmostEqual(vol, math.sqrt(sum((r - m) ** 2 for r in rets) / 39))

    def test_reaction(self):
        pf = [100.0 * (1.01 if i % 2 else 0.99) for i in range(70)] + [110.0, 111.0, 112.0, 113.0, 114.0]
        m = [1000.0] * 70 + [1010.0, 1010.0, 1020.0, 1020.0, 1030.0]
        rx = E.reaction(pf, m, 70)
        base = pf[69]
        self.assertAlmostEqual(rx["r1"], 110 / base - 1)
        self.assertAlmostEqual(rx["b1"], 0.01)
        self.assertAlmostEqual(rx["x1"], rx["r1"] - 0.01)
        self.assertAlmostEqual(rx["r5"], 114 / base - 1)
        self.assertAlmostEqual(rx["b5"], 0.03)
        self.assertEqual(rx["n_vol"], 60)
        self.assertAlmostEqual(rx["z5"], math.log(114 / base) / (rx["vol_d"] * math.sqrt(5)))
        short = E.reaction(pf[:72], m[:72], 70)                 # only two sessions after day 0
        self.assertIsNotNone(short["r1"])
        self.assertIsNone(short["r5"])
        self.assertIsNone(E.reaction(pf, m, 0)["r1"])            # no base close
        self.assertEqual(E.reaction([None, None, 10.0], [1.0, 1.0, 1.0], 2)["r1"], None)


class Sheet(unittest.TestCase):
    def test_br_sheet(self):
        s = E.sheet("TEST3", TODAY, deps())
        p = s["period"]
        self.assertEqual((p["fy"], p["q"], p["label"], p["end"], p["filed"]), (2026, 3, "3T26", "2026-09-30", "2026-10-28"))
        self.assertEqual((p["prev_end"], p["yoy_end"]), ("2026-06-30", "2025-09-30"))
        f = {x["code"]: x for x in s["figures"]}
        self.assertEqual((f["SALES"]["cur"]["value"], f["SALES"]["prev"]["value"], f["SALES"]["yoy"]["value"]), (140, 125, 120))
        self.assertAlmostEqual(f["SALES"]["qoq"], 0.12)
        self.assertAlmostEqual(f["SALES"]["yoy_chg"], 140 / 120 - 1)
        self.assertEqual(f["SALES"]["cur"]["available_at"], "2026-10-28")
        # EBITDA = EBIT + D&A rebuilt from year to date (21 + 3), marked derived
        self.assertEqual(f["EBITDA"]["cur"]["value"], 24)
        self.assertTrue(f["EBITDA"]["cur"]["derived"])
        # missing is None, never zero
        self.assertIsNone(f["CFO"]["cur"]["value"])
        self.assertIsNone(f["CFO"]["qoq"])
        self.assertEqual((f["NETDEBT"]["cur"]["value"], f["NETDEBT"]["qoq_abs"], f["NETDEBT"]["yoy_abs"]), (55.0, -5.0, 5.0))
        mg = {x["code"]: x for x in s["margins"]}
        self.assertAlmostEqual(mg["EBIT_M"]["cur"], 0.15)
        self.assertAlmostEqual(mg["EBIT_M"]["qoq_pp"], (0.15 - 14 / 125) * 100)
        self.assertAlmostEqual(mg["EBIT_M"]["yoy_pp"], (0.15 - 0.10) * 100)
        # leverage: EBITDA of the last four quarters 4Q25 (13+2) … 3T26 (21+3)
        lv = s["leverage"]
        self.assertEqual(lv["ebitda_ttm"], 15 + 15 + 17 + 24)
        self.assertAlmostEqual(lv["nd_ebitda"], 55 / 71)
        # release, reaction (day 0 = the session after the after-close release), filings of the date
        self.assertEqual((s["release"]["date"], s["release"]["timing"], s["release"]["url"]), ("2026-10-28", "amc", "https://cvm/itr3"))
        rx = s["reaction"]
        self.assertEqual((rx["day0"], rx["base"], rx["d1"], rx["d5"], rx["bench"]), ("2026-10-29", "2026-10-28", "2026-10-29", "2026-11-02", "Ibovespa"))
        self.assertAlmostEqual(rx["r1"], 0.05, places=9)
        self.assertGreater(rx["z1"], 2)
        titles = [x["title"] for x in s["filings"]]
        self.assertIn("Informações trimestrais", titles)
        self.assertIn("Press release 3T26", titles)                # the release document itself
        self.assertNotIn("Antigo", titles)                          # outside release ± 1 day
        self.assertNotIn("Notícia", titles)                         # Finnhub news is not a filing
        self.assertIsNone(next(x for x in s["filings"] if x["title"] == "Apresentação de resultados")["url"])   # unsafe link dropped
        # no consensus for B3: said, not zero
        self.assertEqual(s["consensus"], [])
        self.assertTrue(any("B3" in n for n in s["notes"]))
        # facts: numbered, sourced, cite-able
        fx = s["facts"]
        self.assertEqual([x["id"] for x in fx], [f"F{i}" for i in range(1, len(fx) + 1)])
        text = "\n".join(x["text"] for x in fx)
        self.assertIn("3T26 ended 2026-09-30", text)
        self.assertIn("Revenue 3T26: 140 BRL", text)
        self.assertIn("Cash from operations: not available", text)
        self.assertIn("no consensus estimate", text)
        self.assertIn("excess", text)
        json.dumps(s)                                               # cacheable as JSON

    def test_missing_release_and_errors_are_gaps(self):
        d = deps(history=[])
        s = E.sheet("TEST3", TODAY, d)
        self.assertIsNone(s["release"])
        self.assertIsNone(s["reaction"])
        self.assertEqual(s["filings"], [])
        self.assertTrue(any("ERN" in n for n in s["notes"]))

        def boom(t):
            raise RuntimeError("offline")
        s = E.sheet("TEST3", TODAY, {**deps(), "panel": boom, "docs": lambda t, y: (_ for _ in ()).throw(RuntimeError("x"))})
        self.assertIsNone(s["reaction"])
        self.assertTrue(any("offline" in e for e in s["errors"]))
        self.assertEqual([x["title"] for x in s["filings"]], ["Press release 3T26"])

    def test_no_quarter(self):
        class Empty(FakeSrc):
            def dur(self, *a):
                return None

            def inst(self, *a):
                return None
        d = {**deps(), "load": lambda t: (Empty(), {"ticker": "X3", "market": "BR", "currency": "BRL", "source": "CVM", "errors": []})}
        s = E.sheet("X3", TODAY, d)
        self.assertIsNone(s["period"])
        self.assertEqual(len(s["facts"]), 1)

    def test_us_release_match_and_consensus(self):
        hist = [{"release": "2026-10-23", "time": "16:05", "timing": "amc", "kind": "EARN", "link": "https://sec/8k",
                 "doc_title": "8-K item 2.02", "eps_actual": 0.95, "eps_est": 0.9, "period": "Q3 2026"},
                {"release": "2026-07-24", "time": "16:05", "timing": "amc", "kind": "EARN", "link": "https://sec/8k2", "doc_title": "8-K item 2.02"}]
        cal = [{"date": "2026-10-23", "revenueActual": None, "revenueEstimate": 150.0}]
        s = E.sheet("TEST.US", TODAY, deps(history=hist, cal=cal, market="US"))
        self.assertEqual(s["period"]["label"], "2026 Q3")
        self.assertEqual(s["release"]["date"], "2026-10-23")
        c = {x["metric"]: x for x in s["consensus"]}
        self.assertAlmostEqual(c["EPS"]["surprise_pct"], 0.05 / 0.9)
        self.assertEqual(c["SALES"]["actual"], 140.0)              # Finnhub had no actual: the filed revenue
        self.assertAlmostEqual(c["SALES"]["surprise_pct"], 140 / 150 - 1)
        self.assertIn("vs consensus", "\n".join(x["text"] for x in s["facts"]))
        # an 8-K after the 10-Q filing, or before the period end, does not match
        self.assertIsNone(E.match_release([{"release": "2026-11-05"}], "US", "2026-09-30", "2026-10-28"))
        self.assertIsNone(E.match_release([{"release": "2026-09-01"}], "US", "2026-09-30", "2026-10-28"))


class Note(unittest.TestCase):
    def setUp(self):
        store.db().execute("DELETE FROM kv WHERE k LIKE 'ernnote:%'")
        store.db().commit()
        self.s = E.sheet("TEST3", TODAY, deps())
        p = mock.patch.object(E, "_cached_sheet", return_value=self.s)
        p.start()
        self.addCleanup(p.stop)
        reply = {"headline": {"text": "Receita +12% no trimestre", "cites": ["F3", "F99"]},
                 "reported": [{"text": "Receita de 140", "cites": ["f3"]}, {"text": "sem fonte", "cites": []}],
                 "versus_consensus": [{"text": "Sem consenso", "cites": ["F17"]}], "changes": [], "market": [],
                 "questions": [{"text": f"q{i}", "cites": ["F1"]} for i in range(5)]}
        self.msg = {"content": [{"type": "text", "text": json.dumps(reply)}], "_cost": 0.002, "stop_reason": "end_turn"}

    def test_disabled_without_key_or_consent(self):
        with mock.patch.object(E.ai, "call") as call:
            with mock.patch.object(E.ai, "_key", side_effect=ValueError("sem chave de teste")):
                self.assertIn("sem chave", E.note("TEST3")["disabled"])
            with mock.patch.object(E.ai, "_key", return_value="k"), mock.patch.object(E.ai, "require_consent", side_effect=ai.ConsentRequired()):
                self.assertIn("disabled", E.note("TEST3"))
            call.assert_not_called()

    def test_note_sends_facts_cleans_citations_and_caches(self):
        with mock.patch.object(E.ai, "_key", return_value="k"), mock.patch.object(E.ai, "require_consent"), \
                mock.patch.object(E.ai, "call", return_value=self.msg) as call:
            out = E.note("TEST3", "en")
            again = E.note("TEST3", "en")
        self.assertEqual(call.call_count, 1)                       # the second answer came from the cache
        self.assertTrue(again["cached"])
        feature, req = call.call_args.args[:2]
        self.assertEqual(feature, "ern_note")
        user = req["messages"][0]["content"]
        self.assertIn("<facts", user)
        self.assertIn("[F1] period", user)
        self.assertIn("English", req["system"][0]["text"])
        self.assertEqual(req["output_config"]["format"]["type"], "json_schema")
        self.assertEqual(out["headline"]["cites"], ["F3"])         # unknown id dropped
        self.assertEqual(out["reported"][0]["cites"], ["F3"])      # case normalised
        self.assertTrue(out["reported"][1]["unsupported"])
        self.assertEqual(len(out["questions"]), 3)
        self.assertEqual(out["cost"], 0.002)
        # the GET shows the stored note for the same facts and language
        with mock.patch.object(E.ai, "_key", side_effect=ValueError("x")):
            g = E.h_ernnote({"lang": "en"}, "TEST3")
        self.assertEqual(g["ai_note"]["digest"], out["digest"])
        self.assertIsNone(E.h_ernnote({"lang": "pt"}, "TEST3")["ai_note"])

    def test_refusal_bad_json_and_nothing_to_write(self):
        with mock.patch.object(E.ai, "_key", return_value="k"), mock.patch.object(E.ai, "require_consent"):
            with mock.patch.object(E.ai, "call", return_value={**self.msg, "stop_reason": "refusal"}), self.assertRaises(ValueError):
                E.note("TEST3")
            with mock.patch.object(E.ai, "call", return_value={"content": [{"type": "text", "text": "x"}]}), self.assertRaises(ValueError):
                E.note("TEST3")
            with mock.patch.object(E, "_cached_sheet", return_value={**self.s, "period": None}), \
                    mock.patch.object(E.ai, "call") as call, self.assertRaises(LookupError):
                E.note("TEST3")
            call.assert_not_called()

    def test_own_estimates_are_separate_and_never_in_facts(self):
        rows = [{"metric": "receita", "period": "2026Q3", "source": "manual", "actual": 140.0, "estimate": 130.0, "estimate_as_of": "2026-10-01",
                 "surprise_abs": 10.0, "surprise_pct": 10 / 130, "available_at": "2026-10-28", "backfilled": False, "reason": None},
                {"metric": "receita", "period": "2025Q3", "source": "manual", "actual": 120.0, "estimate": 1.0}]
        with mock.patch("personalbb_worker.estimates.surprise", return_value=rows), mock.patch.object(E.ai, "_key", side_effect=ValueError("x")):
            g = E.h_ernnote({"own": "1"}, "TEST3")
            plain = E.h_ernnote({}, "TEST3")
        self.assertEqual([r["period"] for r in g["own_estimates"]], ["2026Q3"])
        self.assertNotIn("own_estimates", plain)
        self.assertNotIn("manual", json.dumps(g["facts"]))


class Routes(unittest.TestCase):
    def test_routes_are_documented(self):
        self.assertEqual(apidoc.audit([E]), [])
        if "ernnote" in app.ROUTE_MODULES:
            self.assertIn(r"^/api/ernnote/([A-Za-z0-9.\-]+)$", [p for p, _ in app.ROUTES_GET])

    def test_bad_ticker(self):
        for t in ("", "a b", "x" * 30, "../x"):
            with self.assertRaises(ValueError):
                E.h_ernnote_ai({"ticker": t})


if __name__ == "__main__":
    unittest.main()
