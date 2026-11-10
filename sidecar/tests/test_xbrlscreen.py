"""XSCR / SEC XBRL frames: parsing, synonym priority, instant vs duration, derived ratios, YoY joins, conditions, sort,
nulls last, missing counts, ticker universe, concept validation, cache TTL, throttle use, 404/403 (hand-made fixtures
under tests/data_w5 in the SEC frame shape; no network: net.get_json or urlopen is replaced)."""

from _isolation import TMP as _TMP  # noqa: F401  (must precede personalbb_worker imports)

import datetime
import json
import os
import threading
import shutil
import time
import unittest
from pathlib import Path
from unittest import mock

from personalbb_worker import ai, config, net, xbrlscreen as xs
from personalbb_worker.net import SourceError
from personalbb_worker.sources import edgar, edgar_frames as ef

DATA = Path(__file__).parent / "data_w5"


class Fake:
    """net.get_json replacement serving the fixtures by URL; records the requested URLs. `fail` maps a URL fragment to
    an HTTP status to raise."""

    def __init__(self):
        self.urls: list[str] = []
        self.fail: dict[str, int] = {}
        self.extra: dict[str, list] = {}  # "Concept_unit_period" -> rows appended to the fixture (or a whole fixture)
        self.body: dict[str, object] = {}  # URL fragment -> a non-dict body, or an exception class to raise

    def __call__(self, url, source, timeout=30, headers=None):
        self.urls.append(url)
        for needle, status in self.fail.items():
            if needle in url:
                raise SourceError(source, f"HTTP {status}", status)
        for needle, b in self.body.items():
            if needle in url:
                if isinstance(b, type):
                    raise b("not json")
                return b
        tax, concept, unit, period = url.split("/frames/")[1][:-5].split("/")
        name = f"{concept}_{unit}_{period}"
        extra = self.extra.get(name, [])
        if f"{name}.json" not in {p.name for p in DATA.iterdir()}:  # exact case, as a case-sensitive server would
            if not extra:
                raise SourceError(source, "HTTP 404", 404)
            doc = {"data": []}
        else:
            doc = json.loads((DATA / f"{name}.json").read_text("utf-8"))
        doc["data"] = doc["data"] + [{"accn": a, "cik": c, "entityName": n, "loc": "US", "end": e, "val": v} for (c, n, a, e, v) in extra]
        return doc


class Base(unittest.TestCase):
    def setUp(self):
        shutil.rmtree(config.DATA_DIR / "sec_frames", ignore_errors=True)
        self.fake = Fake()
        for p in (mock.patch.object(net, "get_json", self.fake),
                  mock.patch.object(edgar, "_headers", lambda: {"User-Agent": "test"}),
                  mock.patch.object(edgar, "load_tickers", lambda: {})):
            p.start()
            self.addCleanup(p.stop)
        conn = edgar._db()
        conn.execute("DELETE FROM us_security")
        conn.executemany("INSERT INTO us_security VALUES (?,?,?,?,?)",
                         [("ALPH", 1, "ALPHA CORP", "t", "x"), ("ALPHA", 1, "ALPHA CORP", "t", "x"), ("BETA", 2, "BETA INC", "t", "x"),
                          ("GAMM", 3, "GAMMA", "t", "x"), ("EPS", 5, "EPSILON", "t", "x")])
        conn.commit()

    def run_screen(self, period="CY2024", where="", **kw):
        return xs.screen(period, xs.parse_where(where), **kw)

    def by_cik(self, d):
        return {r["cik"]: r for r in d["rows"]}


class ParsingTest(Base):
    def test_compact_drops_null_and_junk_values(self):
        raw = json.loads((DATA / "AssetsCurrent_USD_CY2024Q4I.json").read_text("utf-8"))
        self.assertEqual([r[0] for r in ef.compact(raw)], [2])  # the null value is dropped, not 0
        self.assertEqual(ef.compact({"data": [{"cik": "x", "val": 1}, {"cik": 3, "val": True}, {"cik": 4}]}), [])

    def test_periods(self):
        self.assertEqual(xs.parse_period("cy2024q3"), "CY2024Q3")
        for bad in ("2024", "CY2024Q5", "CY2024Q3I", "CY1999", "CY2024;x"):
            with self.assertRaises(xs.XscrError):
                xs.parse_period(bad)
        self.assertEqual(xs.prior_period("CY2024"), "CY2023")
        self.assertEqual(xs.prior_period("CY2024Q3"), "CY2023Q3")
        self.assertEqual(xs.instant_period("CY2024"), "CY2024Q4I")
        self.assertEqual(xs.instant_period("CY2024Q3"), "CY2024Q3I")

    def test_where_parsing(self):
        w = xs.parse_where("revenue>1e10; net_margin >= 0.2 ;roe<-0.5")
        self.assertEqual([(c["metric"], c["op"], c["value"]) for c in w], [("revenue", ">", 1e10), ("net_margin", ">=", 0.2), ("roe", "<", -0.5)])
        for bad in ("revenue=5", "revenue>abc", "nope>1", "revenue>10B", ";".join(["revenue>1"] * 9)):
            with self.assertRaises(xs.XscrError):
                xs.parse_where(bad)

    def test_custom_concept_validation(self):
        d = xs.metric_def("gaap:Goodwill:USD:i")
        self.assertEqual((d["concepts"], d["unit"], d["kind"]), (["Goodwill"], "USD", "i"))
        self.assertEqual(xs.metric_def("gaap:EarningsPerShareBasic:USDps")["unit"], "USD/shares")
        for bad in ("gaap:1Bad", "gaap:Bad-Name", "gaap:X1:EUR", "gaap:" + "A" * 200, "gaap:Goodwill:USD:x", "gaap:A"):
            with self.assertRaises(xs.XscrError):
                xs.metric_def(bad)
        with self.assertRaises(ef.FramesError):
            ef.check("us-gaap", "../etc", "USD", "CY2024")
        with self.assertRaises(ef.FramesError):
            ef.check("us-gaap", "Assets", "EUR", "CY2024Q4I")
        with self.assertRaises(ef.FramesError):
            ef.check("us-gaap", "Assets", "USD", "CY2024Q3X")


class MetricsTest(Base):
    def test_synonym_priority_and_source_concept(self):
        r = self.by_cik(self.run_screen(where="revenue>0", sort="revenue"))
        self.assertEqual(r[2]["metrics"]["revenue"]["v"], 20e9)  # Revenues beats the contract concept (21e9)
        self.assertEqual(r[2]["metrics"]["revenue"]["concept"], "Revenues")
        self.assertEqual(r[3]["metrics"]["revenue"]["concept"], "RevenueFromContractWithCustomerExcludingAssessedTax")
        self.assertEqual(r[4]["metrics"]["revenue"]["end"], "2024-06-30")  # the fiscal year end is shown
        self.assertEqual(r[1]["metrics"]["revenue"]["url"],
                         "https://www.sec.gov/Archives/edgar/data/1/000000000125000001/0000000001-25-000001-index.htm")

    def test_instant_vs_duration_period_codes(self):
        self.run_screen(where="roe>0")
        urls = "\n".join(self.fake.urls)
        self.assertIn("/StockholdersEquity/USD/CY2024Q4I.json", urls)
        self.assertIn("/NetIncomeLoss/USD/CY2024.json", urls)
        self.assertNotIn("/StockholdersEquity/USD/CY2024.json", urls)
        self.fake.urls.clear()
        self.run_screen("CY2024Q3", where="roe>0")
        urls = "\n".join(self.fake.urls)
        self.assertIn("/StockholdersEquity/USD/CY2024Q3I.json", urls)
        self.assertIn("/NetIncomeLoss/USD/CY2024Q3.json", urls)

    def test_eps_unit_url(self):
        self.run_screen(where="eps_diluted>0")
        self.assertTrue(any("/EarningsPerShareDiluted/USD-per-shares/CY2024.json" in u for u in self.fake.urls))

    def test_derived_ratios_and_nulls(self):
        r = self.by_cik(self.run_screen(show=["net_margin", "roe", "fcf", "debt_to_equity"], sort="revenue"))
        self.assertAlmostEqual(r[1]["metrics"]["net_margin"]["v"], 0.25)
        self.assertAlmostEqual(r[1]["metrics"]["roe"]["v"], 0.5)
        self.assertEqual(r[1]["metrics"]["roe"]["inputs"]["equity"]["end"], "2024-12-31")
        self.assertIsNone(r[2]["metrics"]["roe"])  # zero equity: null, never inf
        self.assertIsNone(r[4]["metrics"]["roe"])  # negative equity and no net income
        self.assertIsNone(r[4]["metrics"]["net_margin"])  # no net income: missing, not 0
        self.assertEqual(r[1]["metrics"]["fcf"]["v"], 25e9)
        self.assertIsNone(r[2]["metrics"]["fcf"])  # OCF but no capex tag: no FCF (not OCF - 0)
        self.assertIsNone(r[1]["metrics"]["debt_to_equity"])  # no debt frame at all (404): missing

    def test_growth_joins_by_cik_across_periods(self):
        d = self.run_screen(show=["revenue_growth", "eps_growth"], sort="revenue")
        r = self.by_cik(d)
        self.assertAlmostEqual(r[1]["metrics"]["revenue_growth"]["v"], 0.25)
        self.assertAlmostEqual(r[3]["metrics"]["revenue_growth"]["v"], 0.5)  # the prior value came from the synonym concept
        self.assertAlmostEqual(r[4]["metrics"]["revenue_growth"]["v"], 0.25)  # fiscal-June company, its own end dates
        self.assertIsNone(r[2]["metrics"]["revenue_growth"])  # prior revenue 0: no growth
        self.assertAlmostEqual(r[1]["metrics"]["eps_growth"]["v"], 0.25)
        self.assertIsNone(r[2]["metrics"]["eps_growth"])  # prior EPS negative
        self.assertEqual(d["prior_period"], "CY2023")
        self.assertIn("CY2023", [f["period"] for f in d["frames"]])

    def test_quarter_growth_uses_same_quarter_last_year(self):
        d = self.run_screen("CY2024Q3", show=["revenue_growth", "roe"], sort="revenue")
        r = self.by_cik(d)
        self.assertAlmostEqual(r[1]["metrics"]["revenue_growth"]["v"], 0.3)
        self.assertAlmostEqual(r[1]["metrics"]["roe"]["v"], 6e9 / 48e9)
        self.assertEqual(d["prior_period"], "CY2023Q3")


class ScreenTest(Base):
    def test_conditions_sort_limit_and_counts(self):
        d = self.run_screen(where="revenue>10e9;net_margin>0.15", sort="roe")
        # ALPHA .25 / GAMMA .2667 / EPSILON .25 pass; BETA .1 fails; DELTA has no net income (excluded)
        self.assertEqual([r["cik"] for r in d["rows"]], [1, 5, 3])  # ROE .5, .5 (tie: lower CIK first), .4
        self.assertEqual((d["counts"]["universe"], d["counts"]["matched"]), (5, 3))
        self.assertEqual(d["counts"]["missing"], {"revenue": 0, "net_margin": 1, "roe": 1})  # DELTA has no net income
        self.assertEqual(d["counts"]["invalid"], {"revenue": 0, "net_margin": 0, "roe": 1})  # BETA: zero equity

    def test_sort_nulls_last_both_directions(self):
        for direction in ("desc", "asc"):
            d = self.run_screen(where="revenue>0", sort="roe", direction=direction)
            roes = [r["metrics"]["roe"] for r in d["rows"]]
            nulls = [x is None for x in roes]
            self.assertEqual(nulls, sorted(nulls), direction)  # every value first, the nulls last
            vals = [x["v"] for x in roes if x]
            self.assertEqual(vals, sorted(vals, reverse=direction == "desc"))
            self.assertEqual(sum(nulls), 2)  # BETA (zero equity) and DELTA (no net income)

    def test_limit_and_default_sort(self):
        d = self.run_screen(where="revenue>0", limit=2)
        self.assertEqual(len(d["rows"]), 2)
        self.assertEqual(d["counts"]["matched"], 5)
        self.assertEqual((d["sort"], d["rows"][0]["cik"]), ("revenue", 1))
        self.assertEqual(self.run_screen(where="revenue>0", limit=9999)["limit"], xs.MAX_LIMIT)

    def test_missing_is_excluded_never_zero(self):
        d = self.run_screen(where="net_income<1;revenue>0")  # a missing net income read as 0 would match
        self.assertEqual(d["rows"], [])
        self.assertEqual(d["counts"]["missing"]["net_income"], 1)  # DELTA
        d = self.run_screen(where="net_margin<0.15")
        self.assertEqual({r["cik"] for r in d["rows"]}, {2})

    def test_tickers_universe_filter(self):
        d = self.run_screen(where="revenue>0", tickers="beta, EPS,ZZZZ")
        self.assertEqual({r["cik"] for r in d["rows"]}, {2, 5})
        self.assertEqual(d["universe"]["kind"], "tickers")
        self.assertEqual(d["universe"]["unresolved"], ["ZZZZ"])
        self.assertEqual(d["counts"]["universe"], 2)
        self.assertEqual(self.by_cik(d)[2]["ticker"], "BETA")
        self.assertTrue(d["notes"])

    def test_ticker_attached_in_the_all_universe(self):
        r = self.by_cik(self.run_screen(where="revenue>0"))
        self.assertEqual(r[1]["ticker"], "ALPH")  # the shortest ticker of the CIK
        self.assertIsNone(r[4]["ticker"])  # none known: null
        self.assertEqual(r[4]["name"], "DELTA CO")

    def test_custom_concept_with_no_frame(self):
        d = self.run_screen(where="gaap:Goodwill:USD:i>0")
        self.assertEqual(d["rows"], [])
        self.assertEqual(d["frames"][0]["status"], "none")
        self.assertTrue(any("404" in n["en"] for n in d["notes"]))

    def test_needs_a_condition_or_sort(self):
        with self.assertRaises(xs.XscrError):
            self.run_screen()

    def test_routes(self):
        out = xs.h_xscr({"period": "CY2024", "where": "revenue>10e9", "sort": "revenue", "limit": "2"})
        self.assertEqual(len(out["rows"]), 2)
        with self.assertRaises(ValueError):
            xs.h_xscr({"period": "2024", "where": "revenue>1"})
        cat = xs.h_concepts({})
        self.assertIn("net_margin", [m["key"] for m in cat["metrics"]])
        self.assertEqual(sorted(p for p, _ in xs.ROUTES_GET), [r"^/api/xscr$", r"^/api/xscr/concepts$"])


class CacheTest(Base):
    def test_second_call_hits_the_disk_cache(self):
        ef.frame("us-gaap", "Revenues", "USD", "CY2023")
        n = len(self.fake.urls)
        self.assertEqual(ef.frame("us-gaap", "Revenues", "USD", "CY2023")["cache"], "hit")
        self.assertEqual(len(self.fake.urls), n)
        ef.frame("us-gaap", "Revenues", "USD", "CY2023", refresh=True)
        self.assertEqual(len(self.fake.urls), n + 1)

    def test_ttl_by_period_age(self):
        today = datetime.date(2026, 11, 10)
        self.assertEqual(ef.ttl_for("CY2024", today), ef.LONG_TTL)
        self.assertEqual(ef.ttl_for("CY2026Q3", today), ef.SHORT_TTL)  # closed 41 days ago
        self.assertEqual(ef.ttl_for("CY2026Q2I", today), ef.LONG_TTL)  # closed 133 days ago

    def test_closed_period_expires_after_30_days(self):
        real = time.time()
        ef.frame("us-gaap", "Revenues", "USD", "CY2023")
        n = len(self.fake.urls)
        with mock.patch.object(ef.time, "time", return_value=real + 29 * 86400):
            ef.frame("us-gaap", "Revenues", "USD", "CY2023")
        self.assertEqual(len(self.fake.urls), n)
        with mock.patch.object(ef.time, "time", return_value=real + 31 * 86400):
            ef.frame("us-gaap", "Revenues", "USD", "CY2023")
        self.assertEqual(len(self.fake.urls), n + 1)

    def test_recent_period_expires_after_a_day(self):
        with mock.patch.object(ef, "ttl_for", return_value=ef.SHORT_TTL):
            ef.frame("us-gaap", "Revenues", "USD", "CY2023")
            n = len(self.fake.urls)
            with mock.patch.object(ef.time, "time", return_value=time.time() + 3600):
                ef.frame("us-gaap", "Revenues", "USD", "CY2023")
            self.assertEqual(len(self.fake.urls), n)
            with mock.patch.object(ef.time, "time", return_value=time.time() + 90000):
                ef.frame("us-gaap", "Revenues", "USD", "CY2023")
            self.assertEqual(len(self.fake.urls), n + 1)

    def test_404_is_cached_as_none(self):
        r = ef.frame("us-gaap", "Goodwill", "USD", "CY2024Q4I")
        self.assertEqual((r["status"], r["rows"]), ("none", []))
        n = len(self.fake.urls)
        self.assertEqual(ef.frame("us-gaap", "Goodwill", "USD", "CY2024Q4I")["cache"], "hit")
        self.assertEqual(len(self.fake.urls), n)

    def test_size_cap_deletes_the_oldest(self):
        for c in ("Revenues", "NetIncomeLoss"):
            ef.frame("us-gaap", c, "USD", "CY2024")
        files = sorted(ef._folder().glob("*.json"), key=lambda p: p.name)
        self.assertEqual(len(files), 2)
        os.utime(files[0], (1, 1))
        self.assertEqual(ef.trim(files[1].stat().st_size), 1)
        self.assertEqual([p.name for p in ef._folder().glob("*.json")], [files[1].name])

    def test_stale_copy_when_the_refresh_fails(self):
        ef.frame("us-gaap", "Revenues", "USD", "CY2023")
        self.fake.fail = {"Revenues": 503}
        r = ef.frame("us-gaap", "Revenues", "USD", "CY2023", refresh=True)
        self.assertEqual(r["cache"], "stale")
        self.assertTrue(r["rows"])


class ErrorsTest(Base):
    def test_403_is_a_clear_bilingual_error(self):
        self.fake.fail = {"Revenues": 403}
        with self.assertRaises(SourceError) as cm:
            self.run_screen(where="revenue>0")
        self.assertEqual(cm.exception.status, 403)
        self.assertIn("SEC_USER_AGENT", str(cm.exception))
        self.assertIn("the SEC refused", str(cm.exception))

    def test_network_error_on_one_frame_does_not_crash(self):
        self.fake.fail = {"RevenueFromContract": 503}
        d = self.run_screen(where="revenue>0")
        self.assertEqual(sum(f["status"] == "error" for f in d["frames"]), 1)
        self.assertEqual({r["cik"] for r in d["rows"]}, {1, 2, 4, 5})  # GAMMA (contract concept only) is missing, not 0
        self.assertTrue(d["notes"])

    def test_every_frame_failing_is_a_source_error(self):
        self.fake.fail = {"/frames/": 503}
        with self.assertRaises(SourceError):
            self.run_screen(where="revenue>0")

    def test_missing_user_agent_message(self):
        with mock.patch.object(edgar, "_headers", side_effect=SourceError("SEC EDGAR", "defina seu contato")):
            with self.assertRaises(SourceError):
                self.run_screen(where="revenue>0")

    def test_404_period_is_empty_not_an_error(self):
        d = self.run_screen("CY2031", where="revenue>0")
        self.assertEqual((d["rows"], d["counts"]["universe"]), ([], 0))
        self.assertTrue(all(f["status"] == "none" for f in d["frames"]))


class ThrottleTest(unittest.TestCase):
    """A frames request goes through the real net.get_json -> _send -> _throttle('SEC EDGAR'): on a patched clock and a
    stubbed urlopen, consecutive frames are spaced by the 0.11 s SEC gap."""

    def test_requests_are_spaced_by_the_sec_gap(self):
        self.assertEqual(net.MIN_INTERVAL["SEC EDGAR"], 0.11)
        shutil.rmtree(config.DATA_DIR / "sec_frames", ignore_errors=True)
        state = {"now": 5000.0, "sleeps": []}

        def sleep(s):
            state["sleeps"].append(s)
            state["now"] += s

        class Resp:
            headers = {}

            def read(self, n=-1):
                return b'{"data": []}'

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        throttled = []
        real = net._throttle
        net._last_call.pop("SEC EDGAR", None)
        with mock.patch.object(net, "_monotonic", lambda: state["now"]), mock.patch.object(net, "_sleep", sleep), \
                mock.patch.object(net, "_throttle", lambda s: (throttled.append(s), real(s))[1]), \
                mock.patch.object(edgar, "_headers", lambda: {"User-Agent": "test"}), \
                mock.patch.object(net.urllib.request, "urlopen", lambda *a, **k: Resp()):
            for c, p in (("Revenues", "CY2024"), ("NetIncomeLoss", "CY2024"), ("Assets", "CY2024Q4I"), ("Liabilities", "CY2024Q4I")):
                ef.frame("us-gaap", c, "USD", p)
        net._last_call.pop("SEC EDGAR", None)
        self.assertEqual(throttled, ["SEC EDGAR"] * 4)
        self.assertEqual(len(state["sleeps"]), 3)
        self.assertTrue(all(abs(s - 0.11) < 1e-9 for s in state["sleeps"]), state["sleeps"])


class ReviewFixesTest(Base):
    """The independent review's fixes (M1-M4, m1-m10)."""

    # M1 / m3 / m8 -- the frame cache
    def test_case_variants_do_not_share_a_cache_file(self):
        self.assertEqual(ef.frame("us-gaap", "revenues", "USD", "CY2024")["status"], "none")  # 404 for the wrong case
        good = ef.frame("us-gaap", "Revenues", "USD", "CY2024")
        self.assertEqual((good["status"], good["cache"]), ("ok", "miss"))
        self.assertEqual(ef.frame("us-gaap", "revenues", "USD", "CY2024")["status"], "none")
        self.assertEqual(ef.frame("us-gaap", "Revenues", "USD", "CY2024")["status"], "ok")
        names = [p.name.lower() for p in ef._folder().glob("*.json")]
        self.assertEqual(len(set(names)), 2)  # two files even when the file system ignores case

    def test_a_file_written_for_another_frame_is_a_miss(self):
        ef.frame("us-gaap", "Revenues", "USD", "CY2024")
        path = ef._folder() / ef._name("us-gaap", "Revenues", "USD", "CY2024")
        doc = json.loads(path.read_text("utf-8"))
        doc["concept"] = "Other"
        path.write_text(json.dumps(doc), "utf-8")
        n = len(self.fake.urls)
        self.assertEqual(ef.frame("us-gaap", "Revenues", "USD", "CY2024")["cache"], "miss")
        self.assertEqual(len(self.fake.urls), n + 1)

    def test_non_json_or_non_dict_body_is_a_source_error_or_stale(self):
        self.fake.body = {"/Revenues/": ValueError}
        with self.assertRaises(SourceError):
            ef.frame("us-gaap", "Revenues", "USD", "CY2024")
        self.fake.body = {"/Revenues/": ["x"]}
        with self.assertRaises(SourceError):
            ef.frame("us-gaap", "Revenues", "USD", "CY2024")
        self.fake.body = {}
        ef.frame("us-gaap", "Revenues", "USD", "CY2024")
        self.fake.body = {"/Revenues/": ValueError}
        self.assertEqual(ef.frame("us-gaap", "Revenues", "USD", "CY2024", refresh=True)["cache"], "stale")

    def test_a_bad_body_on_one_frame_is_a_per_frame_error(self):
        self.fake.body = {"/SalesRevenueNet/": ValueError}
        d = self.run_screen(where="revenue>0")
        self.assertEqual([f["status"] for f in d["frames"] if f["concept"] == "SalesRevenueNet"], ["error"])
        self.assertTrue(d["rows"])

    def test_403_falls_back_to_a_stale_copy(self):
        ef.frame("us-gaap", "Revenues", "USD", "CY2024")
        self.fake.fail = {"Revenues": 403}
        self.assertEqual(ef.frame("us-gaap", "Revenues", "USD", "CY2024", refresh=True)["cache"], "stale")

    def test_expired_ttl_without_refresh_serves_stale_when_the_network_fails(self):
        ef.frame("us-gaap", "Revenues", "USD", "CY2023")
        self.fake.fail = {"Revenues": 503}
        with mock.patch.object(ef.time, "time", return_value=time.time() + 40 * 86400):
            self.assertEqual(ef.frame("us-gaap", "Revenues", "USD", "CY2023")["cache"], "stale")

    def test_missing_user_agent_is_fatal_not_a_network_note(self):
        with mock.patch.object(edgar, "_headers", side_effect=SourceError("SEC EDGAR", "defina seu contato")):
            with self.assertRaises(SourceError) as cm:
                self.run_screen(where="revenue>0")
        self.assertTrue(getattr(cm.exception, "fatal", False))
        self.assertIn("contato", str(cm.exception))

    # M2 -- alignment
    def test_derive_misaligned_ends(self):
        def v(x, end):
            return {"v": x, "concept": "C", "end": end, "accn": "a"}
        self.assertEqual(xs.derive("roe", {"net_income": v(1, "2024-09-28"), "equity": v(10, "2024-12-28")}), (None, "misaligned"))
        self.assertIsNone(xs.derive("roe", {"net_income": v(1, "2024-09-28"), "equity": v(10, "2024-10-31")})[1])  # 33 days
        self.assertEqual(xs.derive("net_margin", {"net_income": v(1, "2024-09-28"), "revenue": v(10, "2024-12-31")})[1], "misaligned")
        self.assertEqual(xs.derive("net_margin", {"net_income": v(1, None), "revenue": v(10, "2024-12-31")})[1], "misaligned")
        self.assertEqual(xs.derive("roe", {"net_income": v(1, "2024-12-31")})[1], "missing")

    def test_screen_counts_misaligned_separately(self):
        self.fake.extra = {
            "Revenues_USD_CY2024": [(6, "FISCAL SEP", "0000000006-24-000001", "2024-09-28", 10e9)],
            "NetIncomeLoss_USD_CY2024": [(6, "FISCAL SEP", "0000000006-24-000001", "2024-09-28", 1e9)],
            "StockholdersEquity_USD_CY2024Q4I": [(6, "FISCAL SEP", "0000000006-25-000002", "2024-12-28", 5e9)],
        }
        d = self.run_screen(where="revenue>0", show=["net_margin", "roe"], sort="revenue")
        r = self.by_cik(d)
        self.assertAlmostEqual(r[6]["metrics"]["net_margin"]["v"], 0.1)  # NI and revenue end on the same day
        self.assertIsNone(r[6]["metrics"]["roe"])  # NI Sep-28 over a Dec-28 balance: not mixed
        self.assertEqual(d["counts"]["misaligned"]["roe"], 1)
        self.assertEqual(d["counts"]["missing"]["roe"], 1)  # DELTA
        self.assertTrue(any("45" in n["en"] for n in d["notes"]))

    # M3 -- growth needs one concept in both years
    def test_growth_requires_the_same_concept_in_both_years(self):
        self.fake.extra = {
            "Revenues_USD_CY2024": [(7, "SWITCHER", "0000000007-25-000001", "2024-12-31", 30e9)],
            "RevenueFromContractWithCustomerExcludingAssessedTax_USD_CY2023": [(7, "SWITCHER", "0000000007-24-000001", "2023-12-31", 15e9)],
        }
        d = self.run_screen(where="revenue>0", show=["revenue_growth"])
        r = self.by_cik(d)
        self.assertEqual(r[7]["metrics"]["revenue"]["v"], 30e9)
        self.assertIsNone(r[7]["metrics"]["revenue_growth"])  # not a bogus +100 %
        self.assertEqual(d["counts"]["misaligned"]["revenue_growth"], 1)

    def test_growth_prior_end_must_be_a_year_earlier(self):
        self.fake.extra = {"Revenues_USD_CY2023": [(8, "ODD", "0000000008-24-000001", "2023-03-31", 1e9)],
                           "Revenues_USD_CY2024": [(8, "ODD", "0000000008-25-000001", "2024-12-31", 2e9)]}
        d = self.run_screen(where="revenue>0", show=["revenue_growth"])
        self.assertIsNone(self.by_cik(d)[8]["metrics"]["revenue_growth"])
        self.assertEqual(d["counts"]["misaligned"]["revenue_growth"], 1)

    def test_long_term_debt_is_the_noncurrent_concept_only(self):
        self.assertEqual(xs.METRICS["long_term_debt"]["concepts"], ["LongTermDebtNoncurrent"])
        self.run_screen(where="debt_to_equity>0")
        self.assertFalse(any("/LongTermDebt/" in u for u in self.fake.urls))
        self.assertNotIn("shares_outstanding", xs.METRICS)

    # m1 / m2 -- parsing
    def test_non_finite_and_trailing_newline(self):
        with self.assertRaises(xs.XscrError):
            xs.parse_where("revenue>1e999")
        with self.assertRaises(xs.XscrError):
            xs.metric_def("gaap:Goodwill\n")
        with self.assertRaises(xs.XscrError):
            xs.parse_period("CY2024\nX")
        with self.assertRaises(ef.FramesError):
            ef.check("us-gaap", "Assets\n", "USD", "CY2024Q4I")
        self.assertIsNone(xs.filing_url(1, "0000000001-25-000001\n"))
        self.assertEqual(xs.parse_where("revenue>1\n")[0]["value"], 1.0)

    # m4 / m5 -- tickers
    def test_ticker_resolution_is_offline_safe_and_handles_spellings(self):
        conn = edgar._db()
        conn.execute("INSERT OR REPLACE INTO us_security VALUES ('BRK-B', 9, 'BERKSHIRE', 't', 'x')")
        conn.commit()
        with mock.patch.object(edgar, "load_tickers", side_effect=SourceError("SEC EDGAR", "offline")), \
                mock.patch.object(edgar, "lookup", side_effect=AssertionError("lookup must not be called")):
            found, bad = xs.resolve_tickers("BRK.B, brk-b, AAPL.US, ZZZ, alph.us")
        self.assertEqual(found, {9: "BRK.B", 1: "ALPH.US"})
        self.assertEqual(bad, ["AAPL.US", "ZZZ"])
        self.assertEqual(xs._ticker_variants("BRK.B.US"), ["BRK.B", "BRK-B"])

    # m7
    def test_fcf_negative_capex_invalid_and_quarter_roe_label(self):
        def v(x):
            return {"v": x, "concept": "C", "end": "2024-12-31", "accn": "a"}
        self.assertEqual(xs.derive("fcf", {"operating_cash_flow": v(5), "capex": v(-1)}), (None, "invalid"))
        self.assertEqual(xs.derive("fcf", {"operating_cash_flow": v(5), "capex": v(1)})[0]["v"], 4)
        d = self.run_screen("CY2024Q3", show=["roe"], sort="revenue")
        self.assertIn("not annualised", d["metrics"]["roe"]["en"])
        self.assertNotIn("annualised", self.run_screen(show=["roe"], sort="revenue")["metrics"]["roe"]["en"])

    def test_recent_period_flags_a_partial_universe(self):
        year = datetime.date.today().year
        self.assertTrue(self.run_screen(f"CY{year}", where="revenue>0")["universe"]["probably_partial"])
        self.assertFalse(self.run_screen(where="revenue>0")["universe"]["probably_partial"])

    # merge
    def test_merge_latest_end_wins_for_a_duplicate_cik(self):
        rows = [[1, 10, "2024-03-31", "a", "N"], [1, 20, "2024-12-31", "b", "N"], [1, 15, "2024-06-30", "c", "N"]]
        m = xs.merge_concepts([("Revenues", rows), ("SalesRevenueNet", [[1, 99, "2024-12-31", "z", "N"], [2, 5, "2024-12-31", "y", "M"]])])
        self.assertEqual((m[1]["v"], m[1]["accn"], m[1]["concept"]), (20, "b", "Revenues"))
        self.assertEqual(m[2]["concept"], "SalesRevenueNet")

    # m10 -- ASK exposure
    def test_exposure_of_the_routes(self):
        base = "/api/xscr?period=CY2024&where=revenue>1"
        self.assertIsNotNone(ai.route_allowed(base + "&tickers=AAPL,MSFT", {}, False))  # a typed (W) list is personal
        self.assertIsNotNone(ai.route_allowed(base + "&refresh=1", {}, True))  # a forced SEC download, always refused
        self.assertIsNotNone(ai.route_allowed(base + "&refresh=1", {}, False))
        self.assertIsNone(ai.route_allowed(base, {}, False))
        self.assertIsNone(ai.route_allowed("/api/xscr/concepts", {}, False))

    # m10 -- several threads through the shared throttle
    def test_threads_are_spaced_by_the_throttle(self):
        sleeps: list[float] = []
        lock = threading.Lock()

        class Resp:
            headers = {}

            def read(self, n=-1):
                return b'{"data": []}'

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def sleep(s):
            with lock:
                sleeps.append(s)

        net._last_call.pop("SEC EDGAR", None)
        jobs = [("us-gaap", c, "USD", "CY2024") for c in ("Revenues", "NetIncomeLoss", "GrossProfit", "OperatingIncomeLoss")]
        with mock.patch.object(net, "get_json", self._real_get_json), mock.patch.object(net, "_monotonic", lambda: 9000.0), \
                mock.patch.object(net, "_sleep", sleep), mock.patch.object(net.urllib.request, "urlopen", lambda *a, **k: Resp()):
            self.assertEqual(xs.WORKERS, 3)
            out = xs._fetch(jobs, True)  # a frozen clock: slots are reserved at now, +gap, +2 gap, … in any thread order
        net._last_call.pop("SEC EDGAR", None)
        self.assertEqual(len(out), 4)
        self.assertEqual(len(sleeps), 3)  # the first slot is free
        self.assertEqual([round(s, 2) for s in sorted(sleeps)], [0.11, 0.22, 0.33])  # never closer than 0.11 s

    _real_get_json = staticmethod(net.get_json)


if __name__ == "__main__":
    unittest.main()
