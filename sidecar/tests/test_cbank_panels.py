"""CBRT and FOMS: rates and real-rate math, press feeds, projections, statement diff and votes (cbpanel.py,
macrofetch.py, sources/cbfeeds.py, sources/fedsep.py, fomsdiff.py)."""
import _isolation  # noqa: F401  (first: pins the state and data dirs to a temp folder)

import unittest
from datetime import date
from unittest import mock

from personalbb_worker import cbpanel, config, countryref, fomsdiff as F, macrofetch
from personalbb_worker.net import SourceError
from personalbb_worker.sources import cbfeeds, fedsep


class Fixtures(unittest.TestCase):
    """Route tests run in fixtures mode, so nothing reaches the network or depends on what other modules cached."""

    def setUp(self):
        for patch in (mock.patch.object(config, "MODE", "fixtures"),
                      mock.patch.object(macrofetch, "_today", lambda: date(2030, 6, 30))):
            patch.start()
            self.addCleanup(patch.stop)


class Math(unittest.TestCase):
    def test_real_rate_is_the_fisher_relation_not_a_difference(self):
        self.assertEqual(macrofetch.real_rate(13.75, 4.5), 8.85)
        self.assertEqual(macrofetch.real_rate(0.0, 2.0), -1.96)
        self.assertIsNone(macrofetch.real_rate(None, 2.0))
        self.assertIsNone(macrofetch.real_rate(3.0, None))

    def test_last_move_reads_the_latest_change(self):
        series = {"changes": [["2030-01-01", 4.0], ["2030-03-10", 4.25], ["2030-05-02", 4.0]], "last": ["2030-06-01", 4.0]}
        self.assertEqual(macrofetch.last_move(series), {"date": "2030-05-02", "from": 4.25, "to": 4.0, "bp": -25.0})
        self.assertIsNone(macrofetch.last_move({"changes": [["2030-01-01", 4.0]], "last": ["2030-06-01", 4.0]}))
        self.assertIsNone(macrofetch.last_move(None))

    def test_fx_change_is_positive_when_the_currency_strengthens(self):
        self.assertEqual(macrofetch.fx_ytd({"ye": ["2029-12-31", 5.5], "last": ["2030-06-01", 5.0]}), 10.0)
        self.assertIsNone(macrofetch.fx_ytd({"ye": None, "last": ["2030-06-01", 5.0]}))

    def test_country_words_resolve_and_euro_members_use_the_ecb(self):
        self.assertEqual(countryref.resolve("br"), "BR")
        self.assertEqual(countryref.resolve("BRA"), "BR")
        self.assertIsNone(countryref.resolve("nowhere"))
        self.assertEqual(countryref.policy_area("DE"), "XM")
        self.assertEqual(countryref.policy_area("BR"), "BR")


RSS = b"""<?xml version="1.0"?><rss version="2.0"><channel>
<item><title>Monetary policy decisions</title><link>https://example.org/a</link><pubDate>Thu, 10 Sep 2026 12:15:00 GMT</pubDate></item>
<item><title>Banknotes in circulation</title><link>https://example.org/b</link><pubDate>Fri, 11 Sep 2026 09:00:00 GMT</pubDate></item>
</channel></rss>"""


class Feeds(unittest.TestCase):
    def test_only_policy_releases_are_picked(self):
        items = cbfeeds.parse(RSS)
        self.assertEqual(len(items), 2)
        picked = cbfeeds.pick(items, cbfeeds.FEEDS["ECB"][2])
        self.assertEqual([(x["title"], x["date"]) for x in picked], [("Monetary policy decisions", "2026-09-10")])
        self.assertEqual(cbfeeds.pick(items, r"Cash Rate"), [])  # no match shows nothing, not unrelated news

    def test_every_bank_has_a_feed_entry(self):
        self.assertEqual(set(cbpanel.BANKS) - set(cbfeeds.FEEDS), set())


class Banks(Fixtures):
    def test_words_resolve_to_banks(self):
        for word, code in (("ecb", "ECB"), ("COPOM", "BCB"), ("fomc", "FED"), ("RBOI", "RBI"), ("JP", "BOJ")):
            self.assertEqual(cbpanel.resolve(word), code)
        self.assertIsNone(cbpanel.resolve("XYZ"))

    def test_a_schedule_without_future_dates_says_so(self):
        out = cbpanel.meetings("ECB", date(2040, 1, 1))
        self.assertTrue(out["exhausted"])
        self.assertEqual(out["next"], [])

    def test_lpr_date_moves_off_weekends_and_is_marked_approximate(self):
        out = cbpanel.meetings("PBOC", date(2026, 12, 12))
        self.assertTrue(out["approx"])
        self.assertEqual(out["next"][0], "2026-12-21")  # 20 December 2026 is a Sunday

    def test_overview_and_panel(self):
        table = cbpanel.h_overview({})
        self.assertEqual([b["code"] for b in table["banks"]], list(cbpanel.BANKS))
        self.assertTrue(table["fixture"])
        panel = cbpanel.h_bank({}, "boe")
        self.assertEqual(panel["bank"]["code"], "BOE")
        self.assertTrue(panel["history"] and panel["cpi_series"] and panel["releases"] and panel["reserves"])
        bank = panel["bank"]
        self.assertEqual(bank["real_rate"], macrofetch.real_rate(bank["rate"], bank["cpi"]))
        self.assertRaises(ValueError, cbpanel.h_bank, {}, "XYZ")

    def test_a_missing_source_leaves_blanks_not_zeros(self):
        with mock.patch.object(macrofetch, "cpi", side_effect=SourceError("BIS", "fora do ar / down")):
            out = cbpanel.h_overview({})
        row = out["banks"][0]
        self.assertIsNone(row["cpi"])
        self.assertIsNone(row["real_rate"])
        self.assertIsNotNone(row["rate"])
        self.assertIn("fora do ar", out["sources"]["cpi"]["error"])


SEP = """<html><body>
<table><tr><th>Variable</th><th>Median</th><th>Central tendency</th><th>Range</th></tr>
<tr><th>2030</th><th>2031</th><th>Longer run</th><th>2030</th><th>2031</th><th>Longer run</th><th>2030</th><th>2031</th><th>Longer run</th></tr>
<tr><th>Change in real GDP</th><td>2.0</td><td>2.1</td><td>1.9</td><td>1.8–2.2</td><td>1.9–2.3</td><td>1.8–2.0</td><td>1.5–2.5</td><td>1.6–2.6</td><td>1.6–2.3</td></tr>
<tr><th>March projection</th><td>1.9</td><td>2.0</td><td>1.9</td><td></td><td></td><td></td><td></td><td></td><td></td></tr>
<tr><th>Federal funds rate<sup>4</sup></th><td>3.6</td><td>3.4</td><td>3.1</td><td>3.4–3.9</td><td>3.1–3.6</td><td>2.9–3.4</td><td>3.1–4.1</td><td>2.9–3.9</td><td>2.6–3.9</td></tr>
</table>
<table><tr><th>Midpoint of target range or target level (percent)</th><th>2030</th><th>2031</th></tr>
<tr><td>3.875</td><td>1</td><td></td></tr><tr><td>3.625</td><td>2</td><td>1</td></tr><tr><td>3.375</td><td></td><td>2</td></tr>
<tr><td>3.125</td><td></td><td></td></tr></table></body></html>"""


class Projections(unittest.TestCase):
    def test_table_and_dots(self):
        data = fedsep.parse(SEP)
        self.assertEqual(data["table"]["years"], ["2030", "2031", "Longer run"])
        gdp, ffr = data["table"]["variables"]
        self.assertEqual((gdp["median"], gdp["previous_label"], gdp["previous"]), ([2.0, 2.1, 1.9], "March", [1.9, 2.0, 1.9]))
        self.assertEqual(ffr["name"], "Federal funds rate")  # footnote mark dropped
        self.assertEqual([r["rate"] for r in data["dots"]["rows"]], [3.875, 3.625, 3.375])  # empty level dropped
        self.assertEqual(fedsep.dot_median(data["dots"], 0), 3.625)
        self.assertEqual(fedsep.dot_median(data["dots"], 1), 3.375)

    def test_a_page_without_tables_is_an_error(self):
        self.assertRaises(SourceError, fedsep.parse, "<html><body>nothing</body></html>")

    def test_only_the_feds_projection_pages_are_fetched(self):
        self.assertRaises(ValueError, fedsep.projections, "https://example.org/x.htm")


class Statements(unittest.TestCase):
    def test_initials_do_not_end_a_sentence(self):
        self.assertEqual(F.sentences("Voting for were Jerome H. Powell and others. Rates were held."),
                         ["Voting for were Jerome H. Powell and others.", "Rates were held."])

    def test_diff_marks_the_words_that_changed(self):
        old = "Activity has been expanding at a solid pace. Inflation is elevated. The Committee will watch data."
        new = "Activity has been expanding at a moderate pace. The Committee will watch data. Risks have risen sharply now."
        out = F.diff(old, new)
        self.assertEqual({k: out["stats"][k] for k in ("same", "changed", "added", "removed")},
                         {"same": 1, "changed": 1, "added": 1, "removed": 1})
        changed = next(x for x in out["items"] if x["kind"] == "changed")
        self.assertIn(["-", "solid"], changed["ops"])
        self.assertIn(["+", "moderate"], changed["ops"])

    def test_the_two_hyphens_of_the_fed_compare_equal(self):
        out = F.diff("The range is 3-1/2 to 3-3/4 percent.", "The range is 3‑1/2 to 3‑3/4 percent.")
        self.assertEqual(out["stats"]["changed"], 0)

    def test_fractions_and_decisions(self):
        self.assertEqual(F.fraction("3-1/2"), 3.5)
        self.assertEqual(F.fraction("1/4"), 0.25)
        self.assertIsNone(F.fraction("x"))
        raised = F.fomc_decision("the Committee decided to raise the target range for the federal funds rate by 1/4 "
                                 "percentage point to 4 to 4-1/4 percent.")
        self.assertEqual(raised, {"action": "raise", "bp": 25.0, "low": 4.0, "high": 4.25})
        held = F.fomc_decision("the Committee decided to maintain the target range for the federal funds rate at "
                               "3-1/2 to 3-3/4 percent.")
        self.assertEqual((held["action"], held["bp"]), ("hold", 0.0))

    def test_dissent_groups_split_on_semicolon_or_and(self):
        for separator in ("; and ", ", and "):
            text = ("Alex B. Example, who preferred to lower the target range by 1/2 percentage point at this meeting"
                    f"{separator}Sam C. Sample, who preferred no change to the target range for the federal funds rate.")
            groups = F.dissent_groups(text)
            self.assertEqual([g[0].strip() for g in groups], ["Alex B. Example", "Sam C. Sample"], separator)
            self.assertIn("no change", groups[1][1])

    def test_dissents_get_a_direction_from_what_they_preferred(self):
        out = F.fomc_votes(F.FIXTURE_FED["2030-06-17"])
        self.assertEqual(out["count"], {"for": 10, "against": 2})
        self.assertEqual([(d["name"], d["direction"]) for d in out["dissents"]],
                         [("Alex B. Example", "dovish"), ("Sam C. Sample", "hawkish")])
        self.assertEqual(out["named_for"], [])  # the statement gives only the count

    def test_copom_votes(self):
        out = F.copom_votes("Votaram por essa decisão os seguintes membros do Comitê: Fulano de Tal (presidente) e "
                            "Beltrano Silva. Votou por uma redução de 0,50 ponto percentual: Sicrana Souza.")
        self.assertEqual(out["named_for"], ["Fulano de Tal", "Beltrano Silva"])
        self.assertEqual(F.copom_direction("uma redução de 0,50 ponto", -25.0), "dovish")
        self.assertEqual(F.copom_direction("manutenção", -25.0), "hawkish")
        self.assertEqual(F.copom_direction("outra redação", -25.0), "other")

    def test_tally_counts_by_member(self):
        rows = F.tally([{"date": "2030-01-01", "named_for": ["A B"], "dissents": []},
                        {"date": "2030-03-01", "named_for": [], "dissents": [{"name": "A B", "direction": "hawkish"}]}])
        self.assertEqual((rows[0]["named_for"], rows[0]["dissents"], rows[0]["hawkish"], rows[0]["last_dissent"]),
                         (1, 1, 1, "2030-03-01"))


class FomsRoutes(Fixtures):
    def test_diff_defaults_to_the_last_two_and_accepts_dates(self):
        out = F.h_diff({})
        self.assertEqual((out["a"]["date"], out["b"]["date"]), ("2030-05-06", "2030-06-17"))
        self.assertEqual(out["b"]["decision"]["action"], "lower")
        reversed_ = F.h_diff({"a": "2030-06-17", "b": "2030-03-18"})
        self.assertEqual((reversed_["a"]["date"], reversed_["b"]["date"]), ("2030-03-18", "2030-06-17"))
        self.assertRaises(ValueError, F.h_diff, {"a": "1999-01-01"})
        self.assertRaises(ValueError, F.h_diff, {"bank": "XYZ"})

    def test_copom_diff_and_votes(self):
        out = F.h_diff({"bank": "BCB"})
        self.assertEqual(out["b"]["selic"], 13.5)
        votes = F.h_votes({"bank": "BCB", "n": "3"})
        self.assertEqual(len(votes["meetings"]), 3)
        self.assertEqual(votes["meetings"][0]["decision"]["bp"], -25.0)
        self.assertIsNone(votes["meetings"][-1]["decision"]["action"])  # no earlier meeting to compare with
        self.assertRaises(ValueError, F.h_votes, {"n": "many"})

    def test_projections_route(self):
        out = F.h_dots({})
        self.assertEqual(len(out["dot_median"]), len(out["dots"]["years"]))
        self.assertEqual(F.h_list({})["statements"][0]["date"], "2030-06-17")


if __name__ == "__main__":
    unittest.main()
