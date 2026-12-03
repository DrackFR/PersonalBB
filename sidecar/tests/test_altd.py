"""ALTD routes and entity registry (WP5: altd.py, altd_entities.py), offline in fixtures mode: every route's answer
against the docs/altd.md section 7 contract, the quarter arithmetic (per-day y/y against the same fiscal quarter a
year earlier, 53-week quarters on the reported basis, sm_modeled composed per quarter), manual values and user
mappings (round trip, history-free model calls, the REDACT backstop), bad input and one failing dataset. No test
reaches the network: net._send fails the test."""

from _isolation import TMP as _TMP  # noqa: F401  (must stay the first import: pins temp state/data dirs)

import json  # noqa: E402
import random  # noqa: E402
import re  # noqa: E402
import shutil  # noqa: E402
import tempfile  # noqa: E402
import unittest  # noqa: E402
from datetime import date, timedelta  # noqa: E402
from pathlib import Path  # noqa: E402
from unittest import mock  # noqa: E402

from personalbb_worker import ai_exposure, altd, altd_model, altd_truth, apidoc, config, net, spend, store  # noqa: E402
from personalbb_worker import altd_entities as ents  # noqa: E402
from personalbb_worker import secondmeasure, smfeeds  # noqa: E402
from personalbb_worker.net import SourceError  # noqa: E402

STATUSES = {"ok", "capturing", "no_mapping", "error", "stale"}
ROW_KEYS = {"label", "fy", "fq", "start", "end", "report_date", "reported", "estimate_raw", "estimate_adj", "method",
            "consensus", "difference", "coverage", "open", "flags", "manual"}


def _no_network(*a, **k):
    raise AssertionError("network call in an offline test")


def _clear_overrides():
    conn = store.db()
    conn.execute("DELETE FROM kv WHERE k >= ? AND k < ?", (ents.KV_PREFIX, ents.KV_PREFIX[:-1] + ";"))
    conn.commit()


def _daily(start: str, end: str, value: float) -> list[list]:
    d, e, out = date.fromisoformat(start), date.fromisoformat(end), []
    while d <= e:
        out.append([d.isoformat(), value])
        d += timedelta(days=1)
    return out


class _Base(unittest.TestCase):
    def setUp(self):
        for p in (mock.patch.object(config, "MODE", "fixtures"), mock.patch.object(net, "_send", _no_network)):
            p.start()
            self.addCleanup(p.stop)
        altd.clear_cache()
        _clear_overrides()
        self.addCleanup(altd.clear_cache)
        self.addCleanup(_clear_overrides)


class RegistryTest(_Base):
    def test_curated_entities_are_valid(self):
        ids = ents.curated_ids()
        self.assertGreaterEqual(len(ids), 25)
        for must in ("WING.US", "SBUX.US", "WMT.US", "YUM.US", "MGLU3"):
            self.assertIn(must, ids)
        reg = spend.panels()
        for sec in ids:
            with self.subTest(sec=sec):
                self.assertTrue(ents.is_supported(sec))
                e = ents.get(sec)
                self.assertEqual((e["sec"], e["custom"]), (sec, False))
                self.assertTrue(e.get("name") and e.get("country") in ("US", "BR") and e.get("currency"))
                ents.clean_mapping({k: v for k, v in e.items() if k not in ents.MARKS})  # every key checks out
                for pid in e.get("spend") or []:
                    self.assertIn(pid, reg)
                for b in e.get("brands") or []:
                    self.assertTrue(b.get("id") and b.get("label"))
        u = ents.all_mappings(curated_only=True)
        self.assertEqual([m["sec"] for m in u], ids)

    def test_metrics_catalogue(self):
        self.assertEqual(set(ents.METRICS), {
            "sm_modeled", "sm_category", "feed_sales", "feed_transactions", "feed_customers", "feed_atv", "feed_tpc",
            "feed_spc", "store_count", "wiki_views", "gtrends", "web_rank", "ios_ratings", "android_installs",
            "ios_rank"})
        for mid, m in ents.METRICS.items():
            self.assertIn(m["provider"], ents.PROVIDERS, mid)
            self.assertIn(m["kind"], altd_model.KINDS, mid)
            self.assertIn(m["history"], ("backfilled", "captured", "on_demand"), mid)
            self.assertEqual(m["invert"], m["kind"] == "rank", mid)

    def test_norm_sec(self):
        for raw, want in (("WING US Equity", "WING.US"), ("wing", "WING.US"), ("wing.us", "WING.US"),
                          ("MGLU3.SA", "MGLU3"), ("aapl", "AAPL.US"), ("PETR4", "PETR4")):
            self.assertEqual(ents.norm_sec(raw), want, raw)
        with self.assertRaises(ValueError):
            ents.norm_sec("  ")

    def test_override_round_trip(self):
        cur = ents.get("WING.US")
        mine = {k: v for k, v in cur.items() if k not in ents.MARKS and k != "trends"}
        mine["domains"] = ["https://www.wingstop.com/", "order.wingstop.com"]
        e = ents.set_override("WING US Equity", mine)
        self.assertTrue(e["custom"])
        self.assertNotIn("trends", e)  # left out of the saved mapping: removed
        self.assertEqual(e["domains"], ["wingstop.com", "order.wingstop.com"])
        self.assertTrue(ents.get("WING.US")["custom"])
        self.assertIn("trends", ents.get("WING.US", curated_only=True))
        self.assertIn("trends", next(m for m in ents.all_mappings(curated_only=True) if m["sec"] == "WING.US"))
        # the curated mapping saved as it is: no override
        same = {k: v for k, v in cur.items() if k not in ents.MARKS}
        self.assertFalse(ents.set_override("WING.US", same)["custom"])
        self.assertIsNone(store.kv_get(ents.KV_PREFIX + "WING.US"))
        # a security outside the curated file
        e = ents.set_override("ZZZZ.US", {"name": "Zed", "wiki": {"en": "Zed_Corp"}, "brands": [
            {"id": "zz", "label": ["Zê", "Zed"], "trends": [{"term": "Zed Burgers"}]}]})
        self.assertEqual((e["sec"], e["country"], e["currency"], e["custom"]), ("ZZZZ.US", "US", "USD", True))
        self.assertEqual(e["wiki"], {"en": "Zed Corp"})
        self.assertEqual(e["brands"][0]["trends"], [{"term": "zed burgers", "geo": "US"}])
        self.assertIn("ZZZZ.US", [m["sec"] for m in ents.all_mappings()])
        self.assertNotIn("ZZZZ.US", [m["sec"] for m in ents.all_mappings(curated_only=True)])
        self.assertEqual(ents.set_override("ZZZZ.US", None), {"sec": "ZZZZ.US", "custom": False})
        self.assertIsNone(ents.get("ZZZZ.US"))

    def test_override_errors_name_the_key(self):
        bad = [({"spend": ["US.NOPE.X"]}, "mapping.spend[0]"), ({"kpis": ["ebitda"]}, "mapping.kpis[0]"),
               ({"fiscal": {"type": "lunar"}}, "mapping.fiscal"), ({"country": "USA"}, "mapping.country"),
               ({"brands": [{"label": "x"}]}, "mapping.brands[0].id"),
               ({"brands": [{"id": "a", "label": "A", "brands": []}]}, "mapping.brands[0].brands"),
               ({"atp": [{"spider": "bad spider!"}]}, "mapping.atp[0].spider"), ({"wiki": ["x"]}, "mapping.wiki")]
        for m, where in bad:
            with self.subTest(m=m), self.assertRaises(ValueError) as cm:
                ents.set_override("WING.US", m)
            self.assertIn(where, str(cm.exception))
        with self.assertRaises(ValueError):
            ents.set_override("AAPL-X", {"name": "x"})
        with self.assertRaises(ValueError):
            ents.set_override("WING.US", ["not", "a", "dict"])

    def test_trends_terms_without_geo_get_the_entitys_country(self):
        # a term saved without a geo is searched where the company is (a Brazilian brand in BR, never the US by
        # default); a mapping's own country wins, and a geo given stays. The curated file is unchanged.
        curated = {b["id"]: b["trends"] for b in ents.get("AZZA3")["brands"]}
        self.assertEqual(curated, {"arezzo": [{"term": "arezzo", "geo": "BR"}],
                                   "hering": [{"term": "hering", "geo": "BR"}]})
        e = ents.set_override("AZZA3", {"name": "Arezzo&Co", "brands": [
            {"id": "arezzo", "label": "Arezzo", "trends": ["arezzo"]},
            {"id": "hering", "label": "Hering", "trends": [{"term": "hering"}]},
            {"id": "ca", "label": "Canada", "country": "CA", "trends": ["arezzo canada"]},
            {"id": "us", "label": "USA", "trends": [{"term": "arezzo usa", "geo": "US"}]}]})
        self.assertEqual({b["id"]: [t["geo"] for t in b["trends"]] for b in e["brands"]},
                         {"arezzo": ["BR"], "hering": ["BR"], "ca": ["CA"], "us": ["US"]})
        ctx = altd._Ctx("AZZA3")
        s = ctx.series("gtrends", "arezzo")
        self.assertEqual((s["geo"], s["source"]["label"]), ("BR", "Google Trends (BR)"))
        self.assertEqual(ctx.series("gtrends", "ca")["geo"], "CA")
        self.assertEqual(ctx.series("gtrends")["terms"], ["arezzo", "hering"])  # the entity line: its home region
        e = ents.set_override("ZZZZ3", {"name": "Zê", "trends": ["ze"], "brands": [
            {"id": "b", "label": "B", "trends": ["be"]}]})
        self.assertEqual((e["trends"], e["brands"][0]["trends"]),
                         ([{"term": "ze", "geo": "BR"}], [{"term": "be", "geo": "BR"}]))
        e = ents.set_override("ZZZZ.US", {"name": "Zed", "country": "GB", "trends": ["zed"]})
        self.assertEqual(e["trends"], [{"term": "zed", "geo": "GB"}])
        self.assertEqual(ents.clean_mapping({"trends": ["x"]}), {"trends": [{"term": "x", "geo": "US"}]})

    def test_terms_of_another_region_are_noted(self):
        # one Google Trends request per region: Tim Hortons (CA) stays out of Restaurant Brands' US line, noted
        ctx = altd._Ctx("QSR.US")
        s = ctx.series("gtrends")
        self.assertEqual((s["geo"], s["terms"]), ("US", ["burger king", "popeyes"]))
        self.assertIn(altd.NOTE_GT_TERMS, s["notes"])
        t = ctx.series("gtrends", "tim_hortons")
        self.assertEqual((t["geo"], t["terms"]), ("CA", ["tim hortons"]))
        self.assertNotIn(altd.NOTE_GT_TERMS, t["notes"])
        self.assertNotIn(altd.NOTE_GT_TERMS, ctx.series("gtrends", "popeyes")["notes"])

    def test_parts_and_brands(self):
        yum = ents.get("YUM.US")
        self.assertEqual([b["id"] for b in ents.parts(yum, "atp")], ["taco_bell", "kfc", "pizza_hut"])
        self.assertEqual(ents.parts(ents.get("WING.US"), "atp")[0]["sec"], "WING.US")
        self.assertIsNone(ents.brand(yum, "nope"))
        self.assertTrue(ents.has_key(ents.get("WING.US"), "apps.ios"))
        self.assertFalse(ents.has_key(ents.get("WMT.US"), "atp"))


class OverviewTest(_Base):
    def test_overview_contract(self):
        ov = altd.h_overview({}, "WING.US")
        for k in ("sec", "name", "country", "currency", "mapped", "custom_mapping", "fiscal", "next_report", "kpis",
                  "datasets", "headline", "mapping", "notes", "sources", "fixture", "as_of"):
            self.assertIn(k, ov)
        self.assertEqual((ov["sec"], ov["mapped"], ov["custom_mapping"], ov["fixture"]), ("WING.US", True, False, True))
        self.assertTrue(ov["fiscal"]["periods"] and ov["fiscal"]["open"])
        self.assertEqual(set(ov["next_report"]), {"date", "confirmed", "source", "period", "basis_days", "overdue"})
        self.assertEqual([k["id"] for k in ov["kpis"]][:2], ["sss_dom", "sws_growth"])  # the mapping's order
        for k in ov["kpis"]:
            self.assertTrue({"id", "label", "kind", "unit", "latest"} <= set(k))
            self.assertTrue({"period", "value", "yoy"} <= set(k["latest"]))
        self.assertEqual({d["metric"] for d in ov["datasets"]},
                         {m for m in ents.METRICS if not m.startswith("feed_")})
        for d in ov["datasets"]:
            self.assertTrue({"metric", "provider", "label", "status", "first", "last", "latest_yoy", "spark", "source",
                             "note"} <= set(d))
            self.assertIn(d["status"], STATUSES)
            self.assertLessEqual(len(d["spark"]), altd.SPARK)
        self.assertEqual({d["metric"]: d["status"] for d in ov["datasets"]}["store_count"], "ok")
        h = ov["headline"]
        self.assertTrue({"kpi", "metric", "period", "estimate_adj", "consensus", "reported_last"} <= set(h))
        self.assertEqual(h["period"], ov["fiscal"]["open"]["label"])
        self.assertIsNotNone(h["estimate_adj"])
        self.assertEqual((ov["mapping"]["sec"], ov["mapping"]["custom"]), ("WING.US", False))
        self.assertTrue(all(isinstance(n, dict) and {"pt", "en"} <= set(n) for n in ov["notes"]))

    def test_bloomberg_style_id_and_quoted_path(self):
        for raw in ("WING US Equity", "WING%20US%20Equity", "wing"):
            self.assertEqual(altd.h_overview({}, raw)["sec"], "WING.US")
        with self.assertRaises(LookupError):
            altd.h_overview({}, "BRK-B")
        with self.assertRaises(ValueError):
            altd.h_kpi({}, "")

    def test_unmapped_security(self):
        ov = altd.h_overview({}, "ZZZZ.US")
        self.assertFalse(ov["mapped"])
        self.assertIsNone(ov["headline"])
        self.assertTrue(all(d["status"] == "no_mapping" and d["note"]["en"] for d in ov["datasets"]))
        self.assertTrue(ov["kpis"])  # reported KPIs still come from altd_truth

    def test_one_failing_dataset(self):
        boom = SourceError("Wikimedia", "fora do ar / down", 503)
        with mock.patch.object(altd, "_build_wiki", side_effect=boom):
            ov = altd.h_overview({}, "SBUX.US")
        st = {d["metric"]: d for d in ov["datasets"]}
        self.assertEqual(st["wiki_views"]["status"], "error")
        self.assertIn("down", st["wiki_views"]["note"]["en"])
        self.assertEqual(st["gtrends"]["status"], "ok")
        self.assertEqual(st["store_count"]["status"], "ok")

    def test_brand_entity_and_category_only(self):
        ov = altd.h_overview({}, "YUM.US")
        self.assertEqual([b["id"] for b in ov["brands"]], ["taco_bell", "kfc", "pizza_hut"])
        mg = altd.h_overview({}, "MGLU3")
        st = {d["metric"]: d for d in mg["datasets"]}
        self.assertEqual(st["store_count"]["status"], "no_mapping")
        self.assertEqual(st["sm_modeled"]["status"], "ok")  # category only: no store chain mapped
        s = altd._Ctx("MGLU3").series("sm_modeled")
        self.assertEqual(s["parts"]["mode"], "category")
        self.assertIn(altd.NOTE_CATEGORY_ONLY, s["notes"])

    def test_mapped_series_without_data_is_not_available(self):
        ctx = altd._Ctx("WING.US")
        ctx._c[("series", "web_rank", None)] = altd._series_out("web_rank", "D", "rank", [], "rank", {"id": "t"},
                                                                captured=True)
        ok, reason, status = ctx.available("web_rank")
        self.assertEqual((ok, status, len(reason)), (False, "capturing", 2))
        d = altd._dataset(ctx, "web_rank")
        self.assertEqual(d["status"], "capturing")
        self.assertIn("capturing since", d["note"]["en"])
        self.assertNotIn("web_rank", [m for m in ctx.metric_ids() if ctx.available(m)[0]])

    def test_next_report(self):
        fp = {"periods": [{"end": "2026-06-30", "reported": True, "report_date": "2026-07-28", "label": "2026 Q2"},
                          {"end": "2026-09-30", "reported": False, "report_date": None, "label": "2026 Q3"}],
              "open": {"end": "2026-12-31", "label": "2026 Q4"}}
        nr = altd._next_report(fp, date(2026, 10, 15))
        self.assertEqual((nr["date"], nr["period"], nr["confirmed"], nr["source"]), ("2026-10-28", "2026 Q3", False,
                                                                                     "estimate"))
        fp["periods"][1].update(reported=True, report_date="2026-10-27")
        self.assertEqual(altd._next_report(fp, date(2026, 11, 5))["period"], "2026 Q4")
        self.assertIsNone(altd._next_report({"periods": [], "open": None}, date(2026, 11, 5)))

    def test_warm_overview_uses_the_memo(self):
        altd.h_overview({}, "WING.US")
        self.assertTrue(altd._memo)
        with mock.patch.object(altd, "_build", side_effect=AssertionError("rebuilt")):
            altd.h_overview({}, "WING.US")
        altd.clear_cache()
        self.assertFalse(altd._memo)


class KpiTest(_Base):
    def test_kpi_contract(self):
        out = altd.h_kpi({"kpi": "sss_dom", "metric": "sm_modeled"}, "WING.US")
        for k in ("sec", "kpi", "metric", "adj", "periods", "open", "stats", "options", "consensus_source", "notes",
                  "sources", "fixture", "as_of"):
            self.assertIn(k, out)
        self.assertEqual((out["kpi"]["id"], out["metric"]["id"], out["adj"]), ("sss_dom", "sm_modeled", True))
        self.assertEqual(len(out["periods"]), 20)
        for r in out["periods"]:
            self.assertTrue(ROW_KEYS <= set(r))
            self.assertFalse(r["open"])
            if r["estimate_adj"] is not None and r["reported"] is not None:
                self.assertAlmostEqual(r["difference"], r["estimate_adj"] - r["reported"], places=5)
            if r["method"] == "none":
                self.assertEqual(r["estimate_adj"], r["estimate_raw"])
        self.assertTrue(out["open"]["open"])
        self.assertIn("partial", [f["id"] for f in out["open"]["flags"]])
        self.assertTrue({"n", "corr", "r2", "mae", "rmse", "bias", "direction_hit"} <= set(out["stats"]))
        self.assertGreaterEqual(out["stats"]["n"], 8)
        opts = out["options"]["metrics"]
        self.assertEqual([m["id"] for m in opts], [m for m in ents.METRICS if not m.startswith("feed_")])
        for m in opts:
            self.assertTrue({"id", "label", "provider", "available"} <= set(m))
            self.assertEqual("reason" in m, not m["available"])
        raw = altd.h_kpi({"kpi": "sss_dom", "metric": "sm_modeled", "adj": "0"}, "WING.US")
        for r in raw["periods"]:
            if r["estimate_raw"] is not None and r["reported"] is not None:
                self.assertAlmostEqual(r["difference"], r["estimate_raw"] - r["reported"], places=5)

    def test_default_kpi_and_metric(self):
        out = altd.h_kpi({}, "WING.US")
        ov = altd.h_overview({}, "WING.US")
        self.assertEqual(out["kpi"]["id"], ov["headline"]["kpi"]["id"])
        self.assertEqual(out["metric"]["id"], ov["headline"]["metric"]["id"])

    def test_unavailable_metric_keeps_the_table(self):
        out = altd.h_kpi({"kpi": "comps_us_exfuel", "metric": "store_count"}, "WMT.US")
        self.assertFalse(out["metric"]["available"])
        self.assertTrue(out["periods"])
        self.assertTrue(all(r["estimate_raw"] is None for r in out["periods"]))
        self.assertTrue(any("store_count" in n["en"] for n in out["notes"]))

    def test_revenue_consensus_is_growth_over_the_prior_year(self):
        out = altd.h_kpi({"kpi": "revenue", "metric": "wiki_views"}, "MGLU3")
        by = {(r["fy"], r["fq"]): r for r in out["periods"]}
        checked = 0
        for r in out["periods"]:
            prior = by.get((r["fy"] - 1, r["fq"]))
            if r["consensus"] is not None and prior and prior["reported_value"]:
                self.assertAlmostEqual(r["consensus"], r["consensus_value"] / prior["reported_value"] - 1, places=5)
                checked += 1
        self.assertGreater(checked, 4)
        self.assertIsNotNone(out["open"]["consensus"])
        self.assertEqual(out["consensus_source"], "tradingview")
        self.assertIn("consensus_n", out["stats"])

    def test_bad_params(self):
        for q in ({"kpi": "ebitda"}, {"metric": "bogus"}, {"years": "0"}, {"years": "11"}, {"years": "x"},
                  {"adj": "maybe"}, {"method": "magic"}):
            with self.subTest(q=q), self.assertRaises(ValueError):
                altd.h_kpi(q, "WING.US")

    def test_per_day_yoy_and_53_week_quarters(self):
        ctx = altd._Ctx("WING.US")
        periods = [
            {"label": "2024 Q4", "fy": 2024, "fq": 4, "start": "2024-09-29", "end": "2024-12-28", "days": 91,
             "reported": True, "report_date": "2025-02-20"},
            {"label": "2025 Q4", "fy": 2025, "fq": 4, "start": "2025-09-28", "end": "2026-01-03", "days": 98,
             "reported": True, "report_date": "2026-02-19", "weeks53": True},  # altd_truth marks the 14-week quarter
        ]
        pts = _daily("2024-09-29", "2024-12-28", 100.0) + _daily("2025-09-28", "2026-01-03", 110.0)
        ctx._c[("series", "wiki_views", None)] = altd._series_out("wiki_views", "D", "flow", pts, "views", {"id": "t"})
        q = ctx.qyoy("wiki_views", periods)
        self.assertEqual(q[0]["flags"], ["no_base"])
        self.assertAlmostEqual(q[1]["value"], 0.10, places=9)  # per day: not 0.10 x 98 / 91
        self.assertEqual((q[1]["days"], q[1]["base_days"]), (98, 91))
        ctx.fiscal = lambda years=6: {"periods": periods, "open": None, "rule": {"type": "last_weekday"}}
        rows = [{"period_end": "2024-12-28", "label": "2024 Q4", "value": 100.0, "yoy": None, "manual": False},
                {"period_end": "2026-01-03", "label": "2025 Q4", "value": 120.0, "yoy": 0.2, "manual": False}]
        ctx.consensus = lambda kpi: {"rows": [], "vendor": None}
        ctx.reported = lambda kpi, years=6: {"kpi": {}, "rows": rows, "notes": []}
        rev = altd_truth._kpi("revenue", "US")
        t = altd._kpi_table(ctx, rev, "wiki_views", 1)
        last = t["rows"][-1]
        self.assertAlmostEqual(last["estimate_raw"], 1.1 * 98 / 91 - 1, places=5)  # level KPI: reported basis
        self.assertIn("weeks53", [f["id"] for f in last["flags"]])
        self.assertTrue(t["level_basis"])
        comps = altd_truth._kpi("sss_dom", "US")
        t = altd._kpi_table(ctx, comps, "wiki_views", 1)
        self.assertAlmostEqual(t["rows"][-1]["estimate_raw"], 0.10, places=5)  # growth KPI: per day

    def test_every_per_day_signal_goes_on_the_reported_basis(self):
        # WING's 53-week fiscal 2022: Q4 ran 98 days against 91; every signal grows 5 % a day, so revenue grew
        # 1.05 x 98 / 91 - 1. A stock or an index is compared per day like a flow and needs the same days ratio.
        periods = [
            {"label": "2021 Q4", "fy": 2021, "fq": 4, "start": "2021-09-26", "end": "2021-12-25", "days": 91,
             "reported": True, "report_date": "2022-02-23", "weeks53": False},
            {"label": "2022 Q4", "fy": 2022, "fq": 4, "start": "2022-09-25", "end": "2022-12-31", "days": 98,
             "reported": True, "report_date": "2023-02-22", "weeks53": True},
        ]
        stores = [[(date(2021, 1, 2) + timedelta(weeks=k)).isoformat(), 100.0 if k < 52 else 105.0]
                  for k in range(106)]                                     # Saturdays, +5 % from 2022-01-01
        rows = [{"period_end": "2021-12-25", "label": "2021 Q4", "value": 100.0, "yoy": None, "manual": False},
                {"period_end": "2022-12-31", "label": "2022 Q4", "value": 105.0 * 98 / 91, "yoy": 1.05 * 98 / 91 - 1,
                 "manual": False}]
        rev = altd_truth._kpi("revenue", "US")
        got = {}
        for metric, kind in (("store_count", None), ("gtrends", "index"), ("sm_modeled", None)):
            ctx = altd._Ctx("WING.US")
            ctx._c[("series", "store_count", None)] = altd._series_out("store_count", "W", "stock", stores, "count",
                                                                       {"id": "atp"}, backfill={"state": "done"})
            ctx._c[("series", "sm_category", None)] = altd._Unavailable("no_mapping", "sem painel", "no panel")
            if kind:
                ctx._c[("series", metric, None)] = altd._series_out(metric, "W", kind, [[d, v / 2] for d, v in stores],
                                                                    "index_0_100", {"id": "t"})
            ctx.fiscal = lambda years=6: {"periods": periods, "open": None, "rule": {"type": "last_weekday"}}
            ctx.consensus = lambda kpi: {"rows": [], "vendor": None}
            ctx.reported = lambda kpi, years=6: {"kpi": rev, "rows": rows, "notes": []}
            t = altd._kpi_table(ctx, rev, metric, 1, adj=False)
            last = t["rows"][-1]
            got[metric] = last["estimate_raw"]
            self.assertTrue(t["level_basis"], metric)
            self.assertIn("weeks53", [f["id"] for f in last["flags"]])
            self.assertAlmostEqual(last["difference"], 0.0, places=5, msg=metric)
            if metric == "sm_modeled":
                self.assertEqual(ctx.series(metric)["parts"]["mode"], "store")
        self.assertAlmostEqual(got["store_count"], 1.05 * 98 / 91 - 1, places=5)
        self.assertAlmostEqual(got["store_count"], got["sm_modeled"], places=6)  # sm_modeled from the stores alone
        self.assertAlmostEqual(got["gtrends"], got["store_count"], places=6)

    def test_quarter_length_flags(self):
        out = altd.h_kpi({"kpi": "revenue", "metric": "wiki_views"}, "CMG.US")   # calendar quarters
        flags = {r["label"]: [f["id"] for f in r["flags"]] for r in out["periods"]}
        for label in ("2024 Q1", "2025 Q1"):                               # 91 days vs 90, then 90 vs 91
            self.assertIn("days_differ", flags[label])
        self.assertFalse([k for k, v in flags.items() if "weeks53" in v])  # a leap day is no 53-week year
        # a 52/53-week calendar: the 14-week quarter, and the 13-week one a year later compared with it
        periods = [{"label": f"{fy} Q4", "fy": fy, "fq": 4, "start": s, "end": e, "days": n, "reported": True,
                    "weeks53": n == 98}
                   for fy, s, e, n in ((2021, "2021-09-26", "2021-12-25", 91), (2022, "2022-09-25", "2022-12-31", 98),
                                       (2023, "2023-10-01", "2023-12-30", 91))]
        ctx = altd._Ctx("WING.US")
        ctx._c[("series", "wiki_views", None)] = altd._series_out("wiki_views", "D", "flow",
                                                                  _daily("2021-09-26", "2023-12-30", 10.0), "views",
                                                                  {"id": "t"})
        ctx.fiscal = lambda years=6: {"periods": periods, "open": None, "rule": {"type": "last_weekday"}}
        ctx.consensus = lambda kpi: {"rows": [], "vendor": None}
        ctx.reported = lambda kpi, years=6: {"kpi": {}, "rows": [], "notes": []}
        rows = altd._kpi_table(ctx, altd_truth._kpi("revenue", "US"), "wiki_views", 1)["rows"]
        self.assertEqual([[f["id"] for f in r["flags"]] for r in rows], [["no_base"], ["weeks53"], ["weeks53"]])
        self.assertAlmostEqual(rows[2]["estimate_raw"], 91 / 98 - 1, places=6)  # flat per day, one week fewer

    def test_weeks53_flag_names_a_quarter_one_week_longer(self):
        # Costco's fiscal Q4 runs 16 weeks, 17 in a 53-week year: the flag and the note name a quarter one week
        # longer, never a "14-week" one
        periods = [{"label": f"{fy} Q4", "fy": fy, "fq": 4, "start": s, "end": e, "days": n, "reported": True,
                    "weeks53": n == 119}
                   for fy, s, e, n in ((2022, "2022-05-09", "2022-08-28", 112), (2023, "2023-05-08", "2023-09-03", 119),
                                       (2024, "2024-05-13", "2024-09-01", 112))]
        ctx = altd._Ctx("COST.US")
        ctx._c[("series", "wiki_views", None)] = altd._series_out("wiki_views", "D", "flow",
                                                                  _daily("2022-05-09", "2024-09-01", 10.0), "views",
                                                                  {"id": "t"})
        ctx.fiscal = lambda years=6: {"periods": periods, "open": None, "rule": {"type": "last_weekday"}}
        ctx.consensus = lambda kpi: {"rows": [], "vendor": None}
        ctx.reported = lambda kpi, years=6: {"kpi": {}, "rows": [], "notes": []}
        rows = altd._kpi_table(ctx, altd_truth._kpi("revenue", "US"), "wiki_views", 1)["rows"]
        self.assertEqual([[f["id"] for f in r["flags"]] for r in rows], [["no_base"], ["weeks53"], ["weeks53"]])
        self.assertAlmostEqual(rows[1]["estimate_raw"], 119 / 112 - 1, places=6)  # the 17-week quarter
        self.assertAlmostEqual(rows[2]["estimate_raw"], 112 / 119 - 1, places=6)
        flag = rows[1]["flags"][0]
        self.assertEqual((flag["pt"], flag["en"]),
                         ("trimestre com uma semana a mais (ano de 53 semanas) neste ano ou um ano antes",
                          "quarter one week longer (53-week year) this year or a year earlier"))
        self.assertIn("a quarter one week longer (53-week year) this year or a year earlier",
                      altd.NOTE_REPORTED_BASIS["en"])
        self.assertIn("um trimestre com uma semana a mais (ano de 53 semanas) neste ano ou um ano antes",
                      altd.NOTE_REPORTED_BASIS["pt"])
        for text in (flag["pt"], flag["en"], altd.NOTE_REPORTED_BASIS["pt"], altd.NOTE_REPORTED_BASIS["en"],
                     altd.__doc__):
            self.assertNotRegex(text, r"14[- ](week|semana)")

    def test_month_aligned_explicit_periods_use_the_calendar_lag(self):
        # a vendor's monthly aggregates given as explicit periods (P), flat: "the same days a year earlier" are the
        # same calendar days (364 days back would bring September 1 into a July-August base)
        pts = [[altd_model.month_end(f"{y}-{mo:02d}"), 100.0, f"{y}-{mo:02d}-01"]
               for y in (2024, 2025, 2026) for mo in range(1, 13) if (y, mo) < (2026, 9)]
        s = altd._series_out("sm_category", "P", "flow", pts, "usd_mn", {"id": "t"})
        self.assertEqual(altd._same_days_lag(s, {"start": "2026-07-01"}), 365)
        self.assertEqual(altd._same_days_lag(s, {"start": "2024-07-01"}), 366)  # back across 29 Feb 2024
        weeks = [[(date(2026, 1, 10) + timedelta(weeks=k)).isoformat(), 7.0,
                  (date(2026, 1, 4) + timedelta(weeks=k)).isoformat()] for k in range(10)]
        self.assertEqual(altd._same_days_lag(dict(s, points=weeks), {"start": "2026-07-01"}), 364)
        self.assertEqual(altd._same_days_lag(dict(s, points=[]), {"start": "2026-07-01"}), 364)
        for f, lag in (("D", 364), ("W", 364), ("M", 365), ("Q", 365)):
            self.assertEqual(altd._same_days_lag(dict(s, freq=f), {"start": "2026-07-01"}), lag, f)
        periods = [{"label": f"{y} Q3", "fy": y, "fq": 3, "start": f"{y}-07-01", "end": f"{y}-09-30", "days": 92,
                    "reported": y < 2026, "weeks53": False} for y in (2025, 2026)]
        ctx = altd._Ctx("CMG.US")
        ctx._c[("series", "sm_category", None)] = s
        q = ctx.qyoy("sm_category", periods)[1]                            # July + August 2026 only
        self.assertAlmostEqual(q["coverage"], 62 / 92)
        self.assertAlmostEqual(q["value"], 0.0, places=9)                   # was -0.0055 (364 days back)

    def test_best_metric_takes_a_synthetic_series_last(self):
        # the default KPI metric (and the overview headline, the first QTD row): a synthetic line (the DEMO feed)
        # that fits better still comes after a real series that qualifies; alone, it is chosen
        ends = {1: "03-31", 2: "06-30", 3: "09-30", 4: "12-31"}
        periods = [{"label": f"{y} Q{q}", "fy": y, "fq": q, "start": f"{y}-{3 * q - 2:02d}-01", "end": f"{y}-{ends[q]}",
                    "reported": True} for y in (2022, 2023, 2024, 2025) for q in (1, 2, 3, 4)]
        rnd = random.Random(3)
        growth = [None] * 4 + [round(rnd.uniform(-0.05, 0.08), 4) for _ in periods[4:]]
        noisy = [None if g is None else g + rnd.gauss(0, 0.02) for g in growth]
        rows = [{"period_end": p["end"], "label": p["label"], "value": None, "yoy": g, "manual": False}
                for p, g in zip(periods, growth) if g is not None]
        kd = altd_truth._kpi("sss_dom", "US")

        def ctx_with(*metrics):
            ctx = altd._Ctx("WING.US")
            ctx._c["metric_ids"] = list(metrics)
            for m in metrics:
                ctx._c[("series", m, None)] = altd._series_out(m, "W", "index", [["2025-12-27", 50.0]], "index_0_100",
                                                               {"id": m}, synthetic=m == "gtrends")
            ctx.fiscal = lambda years=6: {"periods": periods, "open": None, "rule": {"type": "calendar"}}
            ctx.consensus = lambda kpi: {"rows": [], "vendor": None}
            ctx.reported = lambda kpi, years=6, shown=True: {"kpi": kd, "rows": rows, "notes": []}
            ctx.qyoy = lambda metric, ps, brand_id=None: [
                {"value": (growth if metric == "gtrends" else noisy)[i], "coverage": 1.0, "flags": []}
                for i in range(len(ps))]
            return ctx

        both = ctx_with("wiki_views", "gtrends")
        stats = {m: altd._kpi_table(both, kd, m, altd.YEARS_DEFAULT)["stats"] for m in ("wiki_views", "gtrends")}
        self.assertTrue(all(st["n"] >= 4 for st in stats.values()), stats)
        self.assertLess(stats["gtrends"]["mae"], stats["wiki_views"]["mae"])  # the synthetic line fits better...
        self.assertEqual(altd._best_metric(both, kd)[0], "wiki_views")         # ...and still comes last
        self.assertEqual(altd._best_metric(ctx_with("gtrends"), kd)[0], "gtrends")

    def test_partly_covered_quarter_is_compared_like_for_like(self):
        # a monthly flow panel with a seasonal September and zero growth; September 2026 is not published yet
        season = {7: 100.0, 8: 100.0, 9: 130.0}
        pts = [[altd_model.month_end(f"{y}-{mo:02d}"), season.get(mo, 100.0)]
               for y in (2024, 2025, 2026) for mo in range(1, 13) if (y, mo) < (2026, 9)]
        periods = [{"label": f"{y} Q3", "fy": y, "fq": 3, "start": f"{y}-07-01", "end": f"{y}-09-30", "days": 92,
                    "reported": y < 2026, "weeks53": False} for y in (2025, 2026)]
        ctx = altd._Ctx("CMG.US")
        ctx._c[("series", "sm_category", None)] = altd._series_out("sm_category", "M", "flow", pts, "usd_mn",
                                                                   {"id": "t"})
        q = ctx.qyoy("sm_category", periods)[1]
        # July + August 2026 against July + August 2025, not their per-day mean against all of Q3 2025 (-10 %)
        self.assertAlmostEqual(q["value"], 0.0, places=9)
        self.assertAlmostEqual(q["coverage"], 62 / 92)
        ctx.today = date(2026, 9, 30)                                      # its last day, still the open quarter
        self.assertAlmostEqual(ctx.qtd("sm_category", periods[1])["qtd_yoy"], q["value"], places=9)
        ctx.fiscal = lambda years=6: {"periods": periods, "open": None, "rule": {"type": "calendar"}}
        ctx.consensus = lambda kpi: {"rows": [], "vendor": None}
        ctx.reported = lambda kpi, years=6: {"kpi": {}, "rows": [], "notes": []}
        row = altd._kpi_table(ctx, altd_truth._kpi("revenue", "US"), "sm_category", 1, adj=False)["rows"][-1]
        self.assertAlmostEqual(row["estimate_raw"], 0.0, places=6)         # the next report's row: no jump at close
        self.assertIn("not_reported", [f["id"] for f in row["flags"]])

    def test_low_coverage_gives_no_estimate(self):
        ctx = altd._Ctx("WING.US")
        periods = [{"label": "2024 Q1", "fy": 2024, "fq": 1, "start": "2024-01-01", "end": "2024-03-31", "days": 91},
                   {"label": "2025 Q1", "fy": 2025, "fq": 1, "start": "2025-01-01", "end": "2025-03-31", "days": 90}]
        pts = _daily("2024-01-01", "2024-03-31", 5.0) + _daily("2025-03-01", "2025-03-31", 6.0)
        ctx._c[("series", "wiki_views", None)] = altd._series_out("wiki_views", "D", "flow", pts, "views", {"id": "t"})
        q = ctx.qyoy("wiki_views", periods)[1]
        self.assertIsNone(q["value"])
        self.assertEqual(q["flags"], ["low_coverage"])

    def test_sm_modeled_composed_per_quarter(self):
        ctx = altd._Ctx("WING.US")
        weeks = [(date(2023, 1, 1) + timedelta(weeks=k)).isoformat() for k in range(160)]
        store_pts = [[d, 100.0 if d < "2024-01-01" else 105.0 if d < "2025-01-01" else 110.25] for d in weeks]
        months = []
        for y in (2023, 2024, 2025):
            for m in range(1, 13):
                end = (date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1)).isoformat()
                months.append([end, {2023: 1000.0, 2024: 1100.0, 2025: 1210.0}[y]])
        ctx._c[("series", "store_count", None)] = altd._series_out("store_count", "W", "stock", store_pts, "count",
                                                                   {"id": "atp"}, backfill={"state": "done"})
        ctx._c[("series", "sm_category", None)] = altd._series_out("sm_category", "M", "flow", months, "panel",
                                                                   {"id": "spend"})
        s = ctx.series("sm_modeled")
        self.assertEqual(s["parts"]["mode"], "both")
        self.assertEqual((s["kind"], s["freq"]), ("growth", "M"))
        june = dict((p[0], p[1]) for p in s["points"])["2025-06-30"]  # a month no week straddles into a new year
        self.assertAlmostEqual(june, 1.05 * 1.10 - 1, places=6)
        periods = [{"label": f"{y} Q3", "fy": y, "fq": 3, "start": f"{y}-07-01", "end": f"{y}-09-30", "days": 92}
                   for y in (2023, 2024, 2025)]
        q = ctx.qyoy("sm_modeled", periods)
        st, ca = ctx.qyoy("store_count", periods), ctx.qyoy("sm_category", periods)
        self.assertIsNone(q[0]["value"])
        for i in (1, 2):
            self.assertAlmostEqual(q[i]["value"], (1 + st[i]["value"]) * (1 + ca[i]["value"]) - 1, places=9)
        self.assertAlmostEqual(q[2]["value"], 1.05 * 1.10 - 1, places=6)

    def test_sm_modeled_waits_for_a_year_of_stores(self):
        ctx = altd._Ctx("WING.US")
        weeks = [[(date.today() - timedelta(weeks=k)).isoformat(), 100.0] for k in range(10, 0, -1)]
        ctx._c[("series", "store_count", None)] = altd._series_out("store_count", "W", "stock", weeks, "count",
                                                                   {"id": "atp"}, backfill={"state": "running"})
        s = ctx.series("sm_modeled")
        self.assertEqual(s["parts"]["mode"], "category")
        self.assertIn(altd.NOTE_STORE_SHORT, s["notes"])
        self.assertEqual(altd._status(s, ctx.today), "capturing")

    def test_primary_spend_panel_failure_falls_back(self):
        real = spend.series
        first = ents.get("WING.US")["spend"][0]

        def flaky(pid, years=10):
            if pid == first:
                raise SourceError("FRED", "fora do ar / down", 503)
            return real(pid, years)
        with mock.patch.object(spend, "series", side_effect=flaky):
            s = altd._Ctx("WING.US").series("sm_category")
        self.assertNotEqual(s["panel"]["id"], first)
        self.assertIn("Primary panel unavailable", s["notes"][0]["en"])


class QtdTrendInflectionTest(_Base):
    def test_qtd_contract(self):
        out = altd.h_qtd({}, "MGLU3")
        self.assertTrue({"sec", "quarter", "kpi", "consensus", "metrics", "notes", "sources", "fixture"} <= set(out))
        q = out["quarter"]
        self.assertTrue({"label", "start", "end", "elapsed_days", "total_days", "through"} <= set(q))
        self.assertLessEqual(q["elapsed_days"], q["total_days"])
        self.assertTrue({"value", "source", "as_of"} <= set(out["consensus"]))
        self.assertTrue(out["metrics"])
        for m in out["metrics"]:
            self.assertTrue({"id", "label", "provider", "qtd_yoy", "coverage", "through", "estimate_adj",
                             "vs_consensus", "cumulative"} <= set(m))
            self.assertEqual(len(m["cumulative"]["dates"]), len(m["cumulative"]["yoy"]))
            if m["estimate_adj"] is not None:
                self.assertAlmostEqual(m["vs_consensus"], m["estimate_adj"] - out["consensus"]["value"], places=5)
        first = altd.h_qtd({"metric": "wiki_views"}, "MGLU3")["metrics"][0]["id"]
        self.assertEqual(first, "wiki_views")
        self.assertIsNotNone(altd.h_qtd({}, "ZZZZ.US")["consensus"])  # per KPI, even without any signal

    def test_trend_contract(self):
        out = altd.h_trend({"metrics": "gtrends,wiki_views,store_count", "growth": "yoy", "period": "M"}, "SBUX.US")
        self.assertTrue({"sec", "period", "growth", "start", "end", "series", "unavailable", "breakouts", "notes",
                         "sources", "fixture"} <= set(out))
        self.assertEqual([s["metric"] for s in out["series"]], ["gtrends", "wiki_views", "store_count"])
        for s in out["series"]:
            self.assertTrue({"metric", "label", "provider", "brand", "unit", "kind", "dates", "values",
                             "latest"} <= set(s))
            self.assertEqual(len(s["dates"]), len(s["values"]))
            self.assertEqual(s["dates"], sorted(s["dates"]))
            self.assertEqual((s["unit"], s["kind"]), ("pct", "growth"))
        self.assertEqual(out["unavailable"], [])
        idx = altd.h_trend({"metrics": "store_count", "growth": "index", "period": "W", "start": "2024-01-01"},
                           "SBUX.US")["series"][0]
        self.assertTrue(idx["dates"][0] >= "2024-01-01")
        self.assertAlmostEqual(next(v for v in idx["values"] if v is not None), 100.0)
        lvl = altd.h_trend({"metrics": "store_count", "growth": "level", "period": "M"}, "SBUX.US")["series"][0]
        self.assertTrue(all(v is None or v > 100 for v in lvl["values"]))

    def test_trend_brand_breakout_and_unavailable(self):
        out = altd.h_trend({"metrics": "gtrends,store_count,sm_category", "breakout": "brand"}, "YUM.US")
        got = [(s["metric"], (s["brand"] or {}).get("id")) for s in out["series"]]
        self.assertEqual(got[:6], [("gtrends", "taco_bell"), ("gtrends", "kfc"), ("gtrends", "pizza_hut"),
                                   ("store_count", "taco_bell"), ("store_count", "kfc"), ("store_count", "pizza_hut")])
        self.assertIn(("sm_category", None), got)  # no per-brand series: one line
        self.assertEqual(out["breakouts"], ["none", "brand"])
        self.assertEqual(altd.h_trend({}, "WING.US")["breakouts"], ["none"])
        wmt = altd.h_trend({"metrics": "store_count,wiki_views"}, "WMT.US")
        self.assertEqual([u["metric"] for u in wmt["unavailable"]], ["store_count"])
        self.assertEqual(len(wmt["unavailable"][0]["reason"]), 2)

    def test_trend_bad_params(self):
        for q in ({"growth": "log"}, {"period": "Y"}, {"breakout": "region"}, {"start": "2025-13-01"},
                  {"start": "2025-02-01", "end": "2025-01-01"}, {"metrics": "nope"}):
            with self.subTest(q=q), self.assertRaises(ValueError):
                altd.h_trend(q, "WING.US")

    def test_inflection_contract(self):
        for period in ("M", "W"):
            out = altd.h_inflection({"period": period}, "WING.US")
            self.assertEqual(out["period"], period)
            self.assertTrue(out["metrics"])
            for m in out["metrics"]:
                self.assertTrue({"metric", "label", "provider", "state", "yoy_now", "yoy_3", "yoy_6", "z",
                                 "last_inflection", "dates", "yoy", "smooth", "markers"} <= set(m))
                self.assertIn(m["state"], ("accelerating", "decelerating", "stable"))
                self.assertEqual(len(m["dates"]), len(m["yoy"]))
                self.assertEqual(len(m["dates"]), len(m["smooth"]))
        with self.assertRaises(ValueError):
            altd.h_inflection({"period": "D"}, "WING.US")

    def test_inflection_lags_are_months_on_each_rows_own_frequency(self):
        # "~3 / ~6 months ago" whatever the period: a monthly row stays monthly in W mode (3 / 6 points back, never
        # 13 / 26 months), a weekly row goes 13 / 26 weeks back; ref_3 / ref_6 name the points used
        for period in ("W", "M"):
            freqs = set()
            for r in altd.h_inflection({"period": period}, "WING.US")["metrics"]:
                idx = [i for i, v in enumerate(r["yoy"]) if v is not None]
                if not idx:
                    self.assertEqual((r["ref_3"], r["ref_6"]), (None, None))
                    continue
                last = idx[-1]
                freqs.add(r["freq"])
                for n, k, (lo, hi) in zip(altd.INFL_BACK[r["freq"]], ("3", "6"), ((84, 95), (175, 190))):
                    with self.subTest(period=period, metric=r["metric"], k=k):
                        self.assertGreaterEqual(last - n, 0)
                        if r["yoy"][last - n] is None:  # a missing value has no reference date
                            self.assertEqual((r["yoy_" + k], r["ref_" + k]), (None, None))
                            continue
                        self.assertEqual((r["yoy_" + k], r["ref_" + k]), (r["yoy"][last - n], r["dates"][last - n]))
                        gap = (date.fromisoformat(r["dates"][last]) - date.fromisoformat(r["ref_" + k])).days
                        self.assertTrue(lo <= gap <= hi, gap)
            self.assertEqual(freqs, {"W", "M"} if period == "W" else {"M"})
        dates = [(date(2026, 1, 1) + timedelta(days=i)).isoformat() for i in range(200)]   # a daily row: by date
        vals = [float(i) for i in range(200)]
        self.assertEqual(altd._ago(dates, vals, 199, "D", 0), (108.0, "2026-04-19"))       # 2026-07-19 - 91 days
        self.assertEqual(altd._ago(dates, vals, 199, "D", 1), (17.0, "2026-01-18"))        # - 182 days
        gap = [(d, v) for d, v in zip(dates, vals) if not d.startswith("2026-04")]
        self.assertEqual(altd._ago([d for d, _ in gap], [v for _, v in gap], len(gap) - 1, "D", 0),
                         (89.0, "2026-03-31"))                             # the last point at or before
        self.assertEqual(altd._ago(dates[:50], vals[:50], 49, "M", 0), (46.0, dates[46]))
        self.assertEqual(altd._ago(dates[:50], vals[:50], 49, "D", 0), (None, None))
        self.assertEqual(altd._ago([], [], None, "W", 1), (None, None))
        self.assertEqual(altd._ago(dates[:50], vals[:46] + [None] + vals[47:50], 49, "M", 0), (None, None))

    def test_irregular_weekly_store_counts_keep_their_yoy(self):
        # store counts dated by each All the Places run's finish (0-2 days after its Saturday start), +5 % a year
        rnd = random.Random(7)
        pts = [[(date(2024, 11, 30) + timedelta(weeks=k, days=rnd.randint(0, 2))).isoformat(),
                100.0 if k < 52 else 105.0] for k in range(104)]
        ctx = altd._Ctx("WING.US")
        ctx._c[("series", "store_count", None)] = altd._series_out("store_count", "W", "stock", pts, "count",
                                                                   {"id": "atp"}, backfill={"state": "done"})
        for period in ("W", "D"):                                          # weekly data stays weekly in both
            tr = altd._trend_series(ctx, "store_count", None, period, "yoy", None, None)
            self.assertEqual(tr["freq"], "W")
            self.assertTrue(all(v is not None and abs(v - 0.05) < 1e-9 for v in tr["values"][52:103]), period)
        pw, f, _ = altd._growth_points(ctx.series("store_count"), "W", "yoy")
        inf = altd_model.inflections([p[0] for p in pw[52:103]], [p[1] for p in pw[52:103]], smooth=4)
        self.assertEqual(sum(x is not None for x in inf["smooth"]), 51 - 3)  # every 4-week window complete

    def test_inflection_smooth_follows_the_rows_own_frequency(self):
        # a monthly row is smoothed over 3 months on the W page as on the M page: one series, one smooth, one set of
        # turning points and one last inflection on both; weekly rows keep 4 weeks
        pages ={p: {r["metric"]: r for r in altd.h_inflection({"period": p}, "WING.US")["metrics"]} for p in ("W", "M")}
        monthly = [m for m, r in pages["W"].items() if r["freq"] == "M"]
        self.assertTrue(monthly)
        for m in monthly:
            w, mo = pages["W"][m], pages["M"][m]
            for k in ("dates", "yoy", "smooth", "markers", "last_inflection", "state", "slope", "z", "yoy_now"):
                self.assertEqual(w[k], mo[k], (m, k))
            first = next(i for i, v in enumerate(mo["yoy"]) if v is not None)
            self.assertEqual([v is None for v in mo["smooth"][first:first + 3]], [True, True, False], m)
        weekly = [r for r in pages["W"].values() if r["freq"] == "W"]
        self.assertTrue(weekly)
        for r in weekly:
            first = next(i for i, v in enumerate(r["yoy"]) if v is not None)
            self.assertEqual([v is None for v in r["smooth"][first:first + 4]], [True, True, True, False], r["metric"])
        self.assertEqual(altd.INFL_SMOOTH, {"D": 4, "W": 4, "M": 3, "Q": 3})

    def test_partly_covered_month_of_a_flow_is_compared_like_for_like(self):
        # a daily flow published up to the 28th: its December is compared with the same 28 days a year earlier (the
        # KPI path's rule), not with a whole December (-9.7 % for a flat series); the card, the trend and the
        # inflection (all three read _monthly_yoy / _growth_points) share it
        def flow(pts):
            return altd._series_out("wiki_views", "D", "flow", pts, "views", {"id": "t"})

        flat = flow(_daily("2023-01-01", "2025-12-28", 100.0))
        last = altd._monthly_yoy(flat)[-1]
        self.assertEqual(last[0], "2025-12-31")
        self.assertAlmostEqual(last[1], 0.0, places=9)
        for period in ("M", "Q"):                                          # Q4: 89 of 92 days
            pts, f, _ = altd._growth_points(flat, period, "yoy")
            self.assertEqual((f, pts[-1][0]), (period, "2025-12-31"))
            self.assertAlmostEqual(pts[-1][1], 0.0, places=9, msg=period)
        ctx = altd._Ctx("WING.US")
        ctx._c[("series", "wiki_views", None)] = flat
        self.assertEqual(altd._dataset(ctx, "wiki_views")["latest_yoy"], 0.0)
        tr = altd._trend_series(ctx, "wiki_views", None, "M", "yoy", None, None)
        self.assertEqual((tr["dates"][-1], tr["values"][-1]), ("2025-12-31", 0.0))
        # under 90 % of the month: no December yet
        self.assertEqual(altd._monthly_yoy(flow(_daily("2023-01-01", "2025-12-27", 100.0)))[-1][0], "2025-11-30")
        # growth is kept: 110 a day against 100
        grow = flow(_daily("2024-01-01", "2024-12-31", 100.0) + _daily("2025-01-01", "2025-12-28", 110.0))
        self.assertAlmostEqual(altd._monthly_yoy(grow)[-1][1], 0.10, places=9)
        self.assertAlmostEqual(altd._monthly_yoy(grow)[-2][1], 0.10, places=9)  # a whole month: the plain ratio
        # a year-earlier month covered in part (29 of 31 days) is compared on the days both years cover
        gap = flow(_daily("2024-01-01", "2024-12-29", 100.0) + _daily("2025-01-01", "2025-12-31", 100.0))
        self.assertAlmostEqual(altd._monthly_yoy(gap)[-1][1], 0.0, places=9)
        # a stock is not a sum over days: left as it was
        stock = altd._series_out("store_count", "D", "stock", _daily("2023-01-01", "2025-12-28", 100.0), "count",
                                 {"id": "t"})
        self.assertAlmostEqual(altd._monthly_yoy(stock)[-1][1], 0.0, places=9)


class PersonalDataTest(_Base):
    def _closed_end(self, sec="WING.US"):
        return altd_truth.fiscal_periods(sec, 6)["periods"][-1]["end"]

    def test_manual_values_round_trip(self):
        end = self._closed_end()
        open_end = altd_truth.fiscal_periods("WING.US", 6)["open"]["end"]
        self.addCleanup(altd_truth.record_manual, "WING.US", "kpi", "sss_dom", end, delete=True)
        self.addCleanup(altd_truth.record_manual, "WING.US", "consensus", "sss_dom", open_end, delete=True)
        res = altd.p_manual({"kind": "kpi", "kpi": "sss_dom", "period_end": end, "value": 0.0512}, "WING US Equity")
        self.assertTrue(res["ok"])
        self.assertEqual(res["rows"][0]["value"], 0.0512)
        altd.p_manual({"kind": "consensus", "kpi": "sss_dom", "period_end": open_end, "value": 0.031}, "WING.US")
        out = altd.h_kpi({"kpi": "sss_dom", "metric": "store_count"}, "WING.US")
        row = out["periods"][-1]
        self.assertEqual((row["reported"], row["manual"]), (0.0512, True))
        self.assertIn("manual", [f["id"] for f in row["flags"]])
        self.assertEqual((out["open"]["consensus"], out["open"]["manual"]), (0.031, True))
        self.assertIn("manual", out["consensus_source"])
        q = altd.h_qtd({"kpi": "sss_dom"}, "WING.US")
        self.assertEqual((q["consensus"]["value"], q["consensus"].get("manual")), (0.031, True))
        # the backstop drops them
        red = altd.redact_public(out)
        self.assertNotIn(row["end"], [r["end"] for r in red["periods"]])
        self.assertIsNone(red["open"])
        # a history-free model call never reads them
        altd.clear_cache()
        with ai_exposure.model_call(False):
            pub = altd.h_kpi({"kpi": "sss_dom", "metric": "store_count"}, "WING.US")
        prow = pub["periods"][-1]
        self.assertFalse(prow["manual"])
        self.assertNotEqual(prow["reported"], 0.0512)
        self.assertIsNone(pub["open"]["consensus"])
        self.assertIn(altd.NOTE_PUBLIC, pub["notes"])
        # delete
        res = altd.p_manual({"kind": "kpi", "kpi": "sss_dom", "period_end": end, "delete": True}, "WING.US")
        self.assertEqual((res["ok"], res["deleted"]), (True, 1))

    def test_manual_bad_input(self):
        for body in ({"kind": "guess", "kpi": "sss_dom", "period_end": "2025-01-01", "value": 0.1},
                     {"kind": "kpi", "kpi": "sss_dom", "period_end": "01/01/2025", "value": 0.1},
                     {"kind": "kpi", "kpi": "sss_dom", "period_end": "2025-03-29", "value": 5},
                     {"kind": "kpi", "kpi": "sss_dom", "period_end": "2099-03-29", "value": 0.01}, "text"):
            with self.subTest(body=body), self.assertRaises(ValueError):
                altd.p_manual(body, "WING.US")
        with self.assertRaises(LookupError):
            altd.p_manual({"kind": "kpi"}, "BRK-B")

    def test_mapping_route_and_history_free(self):
        cur = altd.h_overview({}, "WING.US")["mapping"]
        mine = {k: v for k, v in cur.items() if k not in ("sec", "custom", "trends")}
        res = altd.p_mapping({"mapping": mine}, "WING.US")
        self.assertTrue(res["ok"] and res["entity"]["custom"])
        ov = altd.h_overview({}, "WING.US")
        self.assertTrue(ov["custom_mapping"])
        self.assertEqual({d["metric"]: d["status"] for d in ov["datasets"]}["gtrends"], "no_mapping")
        red = altd.redact_public(ov)  # built from the user's mapping: only the stub, still marked custom
        self.assertEqual(red, {"sec": "WING.US", "fixture": True, "custom_mapping": True, "notes": [altd.NOTE_CUSTOM],
                               "sources": []})
        with ai_exposure.model_call(False):
            pub = altd.h_overview({}, "WING.US")
            cat = altd.h_catalog({})
        self.assertFalse(pub["custom_mapping"])
        self.assertEqual({d["metric"]: d["status"] for d in pub["datasets"]}["gtrends"], "ok")
        self.assertEqual(altd.redact_public(pub)["mapping"]["sec"], "WING.US")
        self.assertNotIn("custom", next(e for e in cat["entities"] if e["sec"] == "WING.US"))
        res = altd.p_mapping({"mapping": None}, "WING.US")
        self.assertFalse(res["entity"]["custom"])
        self.assertFalse(altd.h_overview({}, "WING.US")["custom_mapping"])
        for body in ({}, {"mapping": "x"}, None, {"mapping": {"spend": ["NOPE"]}}):
            with self.subTest(body=body), self.assertRaises(ValueError):
                altd.p_mapping(body, "WING.US")

    def test_redact_stubs_every_answer_built_from_a_custom_mapping(self):
        mine = {k: v for k, v in ents.get("WING.US").items() if k not in ents.MARKS}
        mine.update(name="Wingstop - MY PRIVATE NAME", notes=[{"pt": "nota privada", "en": "private note"}],
                    brands=[{"id": "secret", "label": ["Marca secreta", "Secret brand"],
                             "domains": ["secret-brand.example"]}])
        altd.p_mapping({"mapping": mine}, "WING.US")
        sec = r"^/api/altd/([A-Za-z0-9._%\-]+)"
        calls = ((sec + "$", altd.h_overview, {}), (sec + "/kpi$", altd.h_kpi, {"kpi": "sss_dom"}),
                 (sec + "/qtd$", altd.h_qtd, {}), (sec + "/trend$", altd.h_trend, {}),
                 (sec + "/inflection$", altd.h_inflection, {}))
        stub = {"sec": "WING.US", "fixture": True, "custom_mapping": True, "notes": [altd.NOTE_CUSTOM], "sources": []}
        for pattern, handler, q in calls:
            with self.subTest(route=handler.__name__):
                out = handler(q, "WING.US")
                self.assertIs(out["custom_mapping"], True)
                self.assertEqual(ai_exposure.redact(pattern, out, False, ("WING.US",)), stub)
                self.assertIs(ai_exposure.redact(pattern, out, True, ("WING.US",)), out)  # with the opt-in: whole
        altd.p_mapping({"mapping": None}, "WING.US")
        self.assertIs(altd.h_kpi({"kpi": "sss_dom"}, "WING.US")["custom_mapping"], False)

    def test_user_added_security(self):
        altd.p_mapping({"mapping": {"name": "Zed", "wiki": {"en": "Zed Corp"}, "domains": ["zed.com"]}}, "ZZZZ.US")
        ov = altd.h_overview({}, "ZZZZ.US")
        self.assertTrue(ov["mapped"] and ov["custom_mapping"])
        st = {d["metric"]: d["status"] for d in ov["datasets"]}
        self.assertEqual((st["wiki_views"], st["store_count"]), ("ok", "no_mapping"))
        self.assertIn("ZZZZ.US", [e["sec"] for e in altd.h_catalog({})["entities"]])
        with ai_exposure.model_call(False):
            pub = altd.h_overview({}, "ZZZZ.US")
            cat = altd.h_catalog({})
        self.assertFalse(pub["mapped"])
        self.assertEqual({d["metric"]: d["status"] for d in pub["datasets"]}["wiki_views"], "no_mapping")
        self.assertNotIn("ZZZZ.US", [e["sec"] for e in cat["entities"]])

    def test_history_free_leaves_feeds_out(self):
        with mock.patch("personalbb_worker.secondmeasure.feed_metrics_for", return_value=["feed_sales"]):
            self.assertIn("feed_sales", altd._Ctx("WING.US").metric_ids())
            with ai_exposure.model_call(False):
                ctx = altd._Ctx("WING.US")
                self.assertNotIn("feed_sales", ctx.metric_ids())
                with self.assertRaises(altd._Unavailable):
                    ctx.series("feed_sales")

    def test_public_routes_keep_the_requested_feed_hint(self):
        reason = ["feed licenciado: dado pessoal (ative os dados pessoais em ASK → Ajustes)",
                  "licensed feed: personal data (turn personal data on in ASK → Settings)"]
        q = {"metrics": "feed_sales,store_count"}
        with ai_exposure.model_call(False), \
                mock.patch.object(altd, "_feed_generation") as generation, \
                mock.patch.object(secondmeasure, "feed_metrics_for") as available, \
                mock.patch.object(secondmeasure, "metric_series") as series, \
                mock.patch.object(secondmeasure, "metric_by_periods") as periods:
            kpi = altd.redact_public(altd.h_kpi({"metric": "feed_sales"}, "WING.US"))
            qtd = altd.redact_public(altd.h_qtd({"metric": "feed_sales"}, "WING.US"))
            trend = altd.redact_public(altd.h_trend(q, "WING.US"))
            inflection = altd.redact_public(altd.h_inflection(q, "WING.US"))
        self.assertIsNotNone(kpi["metric"])
        self.assertEqual((kpi["metric"]["id"], kpi["metric"]["available"], kpi["metric"]["reason"]),
                         ("feed_sales", False, reason))
        self.assertIn({"pt": f"feed_sales: {reason[0]}", "en": f"feed_sales: {reason[1]}"}, kpi["notes"])
        self.assertIsNone(kpi["stats"])
        for row in kpi["periods"] + ([kpi["open"]] if kpi["open"] else []):
            self.assertIsNone(row["estimate_raw"])
            self.assertIsNone(row["estimate_adj"])
        qtd_feed = next((r for r in qtd["metrics"] if r["id"] == "feed_sales"), None)
        self.assertIsNotNone(qtd_feed)
        self.assertEqual((qtd_feed["available"], qtd_feed["status"], qtd_feed["reason"], qtd_feed["qtd_yoy"]),
                         (False, "no_mapping", reason, None))
        for out, key in ((trend, "series"), (inflection, "metrics")):
            self.assertEqual(out["unavailable"], [{"metric": "feed_sales", "status": "no_mapping", "reason": reason}])
            self.assertEqual([r["metric"] for r in out[key]], ["store_count"])
        for lookup in (generation, available, series, periods):
            lookup.assert_not_called()

    def test_redact_public(self):
        out = {"rows": [{"a": 1}, {"a": 2, "manual": True}], "open": {"manual": True, "x": 1},
               "nested": {"list": [{"custom": True}, {"personal": True}, 3]}, "custom_mapping": False,
               "mapping": {"sec": "X.US", "custom": True}, "kpi": {"manual": False}}
        red = altd.redact_public(out)
        self.assertEqual(red["rows"], [{"a": 1}])
        self.assertIsNone(red["open"])
        self.assertEqual(red["nested"]["list"], [3])
        self.assertIsNone(red["mapping"])
        self.assertEqual((red["kpi"], red["custom_mapping"]), ({"manual": False}, False))
        self.assertEqual(altd.redact_public("x"), "x")
        mine = dict(out, sec="X.US", fixture=True, custom_mapping=True, name="My Co",
                    notes=[{"pt": "minha nota", "en": "my note"}], brands=[{"id": "b", "label": ["Minha", "Mine"]}])
        self.assertEqual(altd.redact_public(mine), {"sec": "X.US", "fixture": True, "custom_mapping": True,
                                                    "notes": [altd.NOTE_CUSTOM], "sources": []})


class SyntheticFeedTest(_Base):
    """The synthetic DEMO feed maps WING (smfeeds.build_demo, in a panel database of its own): an answer is marked
    synthetic, and names a source, only for the series it shows, not for those it merely checked or ranked."""

    def setUp(self):
        super().setUp()
        tmp = Path(tempfile.mkdtemp(prefix="altd_smf_", dir=_TMP))
        p = mock.patch.object(smfeeds, "db_path", return_value=tmp / "panel.sqlite")
        p.start()
        self.addCleanup(shutil.rmtree, tmp, True)  # cleanups run last-in first-out: close, forget, unpatch, delete
        self.addCleanup(p.stop)
        self.addCleanup(secondmeasure.clear_cache)
        self.addCleanup(smfeeds.close)
        smfeeds.build_demo(60, date(2023, 3, 26))
        secondmeasure.clear_cache()
        altd.clear_cache()

    @staticmethod
    def _ids(out) -> set:
        return {s["id"] for s in out["sources"]}

    def test_only_a_shown_feed_series_marks_the_answer(self):
        self.assertIn("feed_sales", altd._Ctx("WING.US").metric_ids())
        kpi = altd.h_kpi({"kpi": "sss_dom", "metric": "store_count"}, "WING.US")
        self.assertTrue(any(m["available"] for m in kpi["options"]["metrics"] if m["id"].startswith("feed_")))
        self.assertNotIn("synthetic", kpi)                                 # the feed was only checked (options)
        self.assertIn("alltheplaces", self._ids(kpi))
        self.assertFalse({i for i in self._ids(kpi) if i.startswith("smf:")} | ({"wikimedia", "tranco"}
                                                                                & self._ids(kpi)))
        feed = altd.h_kpi({"kpi": "sss_dom", "metric": "feed_sales"}, "WING.US")
        self.assertTrue(feed["synthetic"])
        self.assertTrue(any(i.startswith("smf:") for i in self._ids(feed)))
        best = altd.h_kpi({"kpi": "sss_dom"}, "WING.US")                    # every metric ranked, one shown
        self.assertEqual("synthetic" in best, best["metric"]["id"].startswith("feed_"))
        modeled = altd.h_kpi({"kpi": "sss_dom", "metric": "sm_modeled"}, "WING.US")
        self.assertTrue({"sm_modeled", "alltheplaces"} <= self._ids(modeled))   # and what it is built from
        self.assertTrue(any(i.startswith("spend:") for i in self._ids(modeled)))
        self.assertNotIn("synthetic", modeled)
        trend = altd.h_trend({"metrics": "store_count,wiki_views"}, "WING.US")
        self.assertNotIn("synthetic", trend)
        self.assertEqual(self._ids(trend), {"alltheplaces", "wikimedia"})
        self.assertTrue(altd.h_trend({}, "WING.US")["synthetic"])          # every available signal: the feed's too
        self.assertNotIn("synthetic", altd.h_inflection({"metrics": "store_count"}, "WING.US"))
        self.assertTrue(altd.h_qtd({"kpi": "sss_dom"}, "WING.US")["synthetic"])  # its rows include the feed's
        ov = altd.h_overview({}, "WING.US")
        self.assertTrue(ov["synthetic"])                                   # the feed's dataset cards
        self.assertTrue(all(d.get("synthetic") for d in ov["datasets"] if d["metric"].startswith("feed_")))

    def test_redact_public_drops_every_feed_value(self):
        # without the personal opt-in (the REDACT backstop) nothing an imported feed gave is left in any answer: its
        # rows and lines, a KPI table built on a feed metric (the reported KPI and the consensus stay), the options,
        # the smf: sources, the synthetic mark; the handler's own answer is never changed
        base = r"^/api/altd/([A-Za-z0-9._%\-]+)"
        checks = (("kpi", base + "/kpi$", altd.h_kpi, {"kpi": "sss_dom", "metric": "feed_sales"}),
                  ("qtd", base + "/qtd$", altd.h_qtd, {"kpi": "sss_dom", "metric": "feed_sales"}),
                  ("trend", base + "/trend$", altd.h_trend, {"metrics": "feed_sales,web_rank"}),
                  ("inflection", base + "/inflection$", altd.h_inflection, {"metrics": "feed_sales,store_count"}),
                  ("overview", base + "$", altd.h_overview, {}))
        ans, red = {}, {}
        for name, pat, fn, q in checks:
            a = ans[name] = fn(q, "WING.US")
            before = json.dumps(a, sort_keys=True, ensure_ascii=False)
            self.assertIn("feed_", before, name)                            # the feed is in the answer ...
            self.assertTrue(a.get("synthetic"), name)
            self.assertIs(ai_exposure.redact(pat, a, True, ("WING.US",)), a)  # with the opt-in: as it is
            r = red[name] = ai_exposure.redact(pat, a, False, ("WING.US",))
            self.assertEqual(json.dumps(a, sort_keys=True, ensure_ascii=False), before, name)
            text = json.dumps(r, ensure_ascii=False)
            self.assertNotIn("feed_", text, name)                           # ... and nothing of it is left
            self.assertNotIn("smf", text, name)
            self.assertNotIn("synthetic", r, name)
        a, r = ans["kpi"], red["kpi"]
        self.assertEqual((r["metric"], r["stats"], r["kpi"]), (None, None, a["kpi"]))
        self.assertTrue(any(p["estimate_raw"] is not None for p in a["periods"]))
        for key in ("label", "reported", "consensus"):
            self.assertEqual([p[key] for p in r["periods"]], [p[key] for p in a["periods"]], key)
        self.assertTrue(any(p["reported"] is not None for p in r["periods"]))
        for p in r["periods"] + ([r["open"]] if r["open"] else []):
            self.assertEqual([p[k] for k in ("estimate_raw", "estimate_adj", "difference", "method", "coverage")],
                             [None] * 5)
            self.assertLessEqual({f["id"] for f in p["flags"]}, {"not_reported", "derived_q4", "partial"})
        self.assertTrue(r["options"]["metrics"])
        a, r = ans["qtd"], red["qtd"]
        self.assertEqual([m["id"] for m in r["metrics"]], [m["id"] for m in a["metrics"]
                                                           if not m["id"].startswith("feed_")])
        thr = [m["through"] for m in r["metrics"] if m.get("through")]
        self.assertEqual(r["quarter"]["through"], max(thr) if thr else None)
        self.assertEqual(r["consensus"], a["consensus"])
        a, r = ans["trend"], red["trend"]
        self.assertEqual([s["metric"] for s in r["series"]], ["web_rank"])
        self.assertEqual(a["start"], a["series"][0]["dates"][0])            # the default start: the feed line's
        self.assertEqual(r["start"], r["series"][0]["dates"][0])
        self.assertLess(a["start"], r["start"])
        self.assertEqual([m["metric"] for m in red["inflection"]["metrics"]], ["store_count"])
        a, r = ans["overview"], red["overview"]
        self.assertEqual([d["metric"] for d in r["datasets"]],
                         [d["metric"] for d in a["datasets"] if not d["metric"].startswith("feed_")])
        self.assertEqual(r["kpis"], a["kpis"])
        head = dict(a, headline={"kpi": {"id": "sss_dom"}, "metric": {"id": "feed_sales", "label": "x"},
                                 "estimate_adj": 0.1})
        self.assertIsNone(altd.redact_public(head)["headline"])            # a headline built on a feed metric
        keep = dict(a, headline={"kpi": {"id": "sss_dom"}, "metric": {"id": "store_count", "label": "x"}})
        self.assertEqual(altd.redact_public(keep)["headline"], keep["headline"])

    def test_feed_series_follow_an_import_or_a_deletion_at_once(self):
        # the series memo (MEMO_TTL) is keyed by the feeds' generation: a DEMO rebuild, an import or a deletion
        # shows on the next request, without clear_cache
        s1 = altd._Ctx("WING.US").series("feed_sales")
        smfeeds.build_demo(60, date(2023, 4, 30))                          # the old DEMO is deleted, a new one made
        s2 = altd._Ctx("WING.US").series("feed_sales")
        self.assertNotEqual(s2["source"]["id"], s1["source"]["id"])
        self.assertEqual((str(s1["feed"]["last"])[:10], str(s2["feed"]["last"])[:10]), ("2023-03-26", "2023-04-30"))
        smfeeds.delete_feed(s2["feed"]["id"])
        self.assertNotIn("feed_sales", altd._Ctx("WING.US").metric_ids())
        kpi = altd.h_kpi({"kpi": "sss_dom", "metric": "feed_sales"}, "WING.US")  # was a LookupError (HTTP 500)
        self.assertFalse(kpi["metric"]["available"])
        self.assertTrue(all(p["estimate_raw"] is None for p in kpi["periods"]))
        self.assertNotIn("synthetic", kpi)
        self.assertFalse([i for i in self._ids(kpi) if i.startswith("smf:")])

    def test_a_feed_gone_mid_request_is_unavailable(self):
        # the feed changes or goes away between the series and its quarters: the KPI table has no estimate from it
        # (status no_mapping / error, with a reason), never an HTTP 500
        kd = altd_truth._kpi("sss_dom", "US")
        ctx = altd._Ctx("WING.US")
        ctx.series("feed_sales")
        with mock.patch.object(secondmeasure, "metric_by_periods", side_effect=LookupError("WING.US: no feed")):
            t = altd._kpi_table(ctx, kd, "feed_sales", 1)
        self.assertEqual((t["available"], t["reason"]), (False, list(altd.NO_FEED)))
        self.assertTrue(all(r["estimate_raw"] is None for r in t["rows"]))
        with mock.patch.object(secondmeasure, "metric_series", side_effect=LookupError("WING.US: no feed")), \
                self.assertRaises(altd._Unavailable) as cm:
            altd._build_feed(altd._Ctx("WING.US"), "feed_sales")
        self.assertEqual((cm.exception.status, cm.exception.reason), ("no_mapping", list(altd.NO_FEED)))
        ctx = altd._Ctx("WING.US")
        periods = ctx.fiscal(6)["periods"]
        ctx.series("feed_sales")
        with mock.patch.object(altd, "_feed_generation", return_value=(-1, "another panel")), \
                self.assertRaises(altd._Unavailable) as cm:
            ctx.qlevels("feed_sales", periods)
        self.assertEqual((cm.exception.status, cm.exception.reason), ("error", list(altd.FEED_CHANGED)))

    @mock.patch.object(altd_truth, "_today", return_value=date(2026, 12, 3))
    def test_partial_last_month_of_a_feed(self, _today):
        # a feed published up to Sunday 2026-11-29: November is compared on its 29 days with the same days a year
        # earlier everywhere (the dataset card, the trend's last point, the inflection's yoy_now), as the KPI path
        # does, not as 29 days against a whole November; a monthly ratio point is dated by its last covered day
        smfeeds.build_demo(300, date(2026, 11, 29))
        ctx = altd._Ctx("WING.US")
        s = ctx.series("feed_sales")
        lfl = altd_model.same_days_yoy(s["points"], s["freq"], s["kind"], "2026-11-01", "2026-11-30", 364)
        self.assertEqual((s["last"], lfl["days"]), ("2026-11-29", 29))
        want = altd._r(lfl["yoy"])
        plain = altd_model.yoy_points(altd._monthly(s), "M", s["kind"])[-1]
        self.assertEqual(plain[0], "2026-11-30")
        self.assertNotAlmostEqual(plain[1], lfl["yoy"], places=3)          # 29 days against 30
        card = next(d for d in altd.h_overview({}, "WING.US")["datasets"] if d["metric"] == "feed_sales")
        trend = altd.h_trend({"metrics": "feed_sales"}, "WING.US")["series"][0]
        infl = altd.h_inflection({"metrics": "feed_sales"}, "WING.US")["metrics"][0]
        self.assertEqual(card["latest_yoy"], want)
        self.assertEqual((trend["dates"][-1], trend["values"][-1]), ("2026-11-30", want))
        self.assertEqual((infl["dates"][-1], infl["yoy_now"]), ("2026-11-30", want))
        cust = ctx.series("feed_customers")
        self.assertEqual((cust["freq"], cust["points"][-1][0], cust["points"][-2][0]),
                         ("M", "2026-11-29", "2026-10-31"))
        periods = [{"start": f"{y}-11-01", "end": f"{y}-11-29"} for y in (2026, 2025)]
        now, prior = secondmeasure.metric_by_periods("WING.US", "feed_customers", periods)
        same_days = now["value"] / prior["value"] - 1
        plain = altd_model.yoy_points(cust["points"], "M", cust["kind"])
        self.assertNotAlmostEqual(plain[-1][1], same_days, places=6)
        self.assertEqual(altd._monthly_yoy(cust)[-2:], [plain[-2], ["2026-11-29", same_days]])
        card = next(d for d in altd.h_overview({}, "WING.US")["datasets"] if d["metric"] == "feed_customers")
        trend = altd.h_trend({"metrics": "feed_customers"}, "WING.US")["series"][0]
        infl = altd.h_inflection({"metrics": "feed_customers"}, "WING.US")["metrics"][0]
        self.assertEqual(card["latest_yoy"], round(same_days, 6))
        self.assertEqual((trend["dates"][-1], trend["values"][-1]), ("2026-11-29", round(same_days, 6)))
        self.assertEqual((infl["dates"][-1], infl["yoy_now"]), ("2026-11-29", round(same_days, 6)))

        for rows in ((dict(now, coverage=0.89), prior), (now, dict(prior, coverage=0.89))):
            with mock.patch.object(secondmeasure, "metric_by_periods", return_value=rows):
                self.assertEqual(altd._monthly_yoy(cust)[-1], ["2026-11-29", None])
                self.assertEqual(altd._growth_points(cust, "M", "yoy")[0][-1], ["2026-11-29", None])
        with mock.patch.object(secondmeasure, "metric_by_periods", side_effect=LookupError):
            self.assertEqual(altd._monthly_yoy(cust)[-1], ["2026-11-29", None])

    def test_feed_ending_on_month_end_uses_the_plain_monthly_ratio(self):
        smfeeds.build_demo(60, date(2023, 4, 30))
        cust = altd._Ctx("WING.US").series("feed_customers")
        plain = altd_model.yoy_points(cust["points"], "M", cust["kind"])
        self.assertEqual(plain[-1][0], "2023-04-30")
        self.assertIsNotNone(plain[-1][1])
        with mock.patch.object(secondmeasure, "metric_by_periods") as periods:
            self.assertEqual(altd._monthly_yoy(cust), plain)
            self.assertEqual(altd._growth_points(cust, "M", "yoy")[0], plain)
        periods.assert_not_called()

    def test_vendor_month_to_date_row_keeps_calendar_lag(self):
        fields = "period_type,period_start,period_end,entity_name,ticker,metric,value"
        season = {9: 130, 12: 140}
        rows = [f"M,{y}-{m:02d}-01,,Wingstop,WING,sales,{season.get(m, 100)}"
                for y in (2024, 2025, 2026) for m in range(1, 13) if (y, m) < (2026, 9)]
        rows.append("M,2026-09-01,2026-09-15,Wingstop,WING,sales,65")
        csv = smfeeds.db_path().with_name("agg_mtd.csv")
        csv.write_text("\n".join([fields, *rows]), encoding="utf-8")
        smfeeds.import_feed(str(csv), "agg", "Vendor", "agg", {k: k for k in fields.split(",")})
        with mock.patch.object(altd_truth, "_today", return_value=date(2026, 11, 29)):
            out = altd.h_kpi({"kpi": "revenue", "metric": "feed_sales", "adj": "0", "years": "3"}, "WING.US")
        q3 = next(p for p in out["periods"] if p["label"] == "2026 Q3")
        self.assertEqual((q3["coverage"], q3["estimate_raw"]), (0.837, 0.0))
        self.assertFalse(altd._month_aligned([["2026-09-15", 65, "2026-09-01"],
                                              ["2026-10-31", 100, "2026-10-01"]]))
        self.assertFalse(altd._month_aligned([["2026-09-15", 65, "2026-07-01"]]))


class RoutesTest(_Base):
    def _hit(self, routes, path):
        for p, fn in routes:
            m = re.match(p, path)
            if m:
                return fn, m.groups()
        return None

    def test_route_order(self):
        g = altd.ROUTES_GET
        self.assertEqual(self._hit(g, "/api/altd/catalog"), (altd.h_catalog, ()))
        self.assertEqual(self._hit(g, "/api/altd/capture/status"), (altd.h_capture_status, ()))
        self.assertEqual(self._hit(g, "/api/altd/WING.US"), (altd.h_overview, ("WING.US",)))
        self.assertEqual(self._hit(g, "/api/altd/WING%20US%20Equity/kpi"), (altd.h_kpi, ("WING%20US%20Equity",)))
        for tail, fn in (("qtd", altd.h_qtd), ("trend", altd.h_trend), ("inflection", altd.h_inflection)):
            self.assertEqual(self._hit(g, f"/api/altd/MGLU3/{tail}"), (fn, ("MGLU3",)))
        self.assertIsNone(self._hit(g, "/api/altd/WING.US/other"))
        p = altd.ROUTES_POST
        self.assertEqual(self._hit(p, "/api/altd/capture"), (altd.p_capture, ()))
        self.assertEqual(self._hit(p, "/api/altd/WING.US/manual"), (altd.p_manual, ("WING.US",)))
        self.assertEqual(self._hit(p, "/api/altd/WING.US/mapping"), (altd.p_mapping, ("WING.US",)))

    def test_routes_self_documented(self):
        self.assertEqual(apidoc.audit([altd]), [])
        it = apidoc.describe("GET", altd.ROUTES_GET[2][0], altd.ROUTES_GET[2][1])
        self.assertTrue({"kpi", "metric", "adj", "method", "years"} <= set(it["query"]))

    def test_catalog_contract(self):
        out = altd.h_catalog({})
        self.assertTrue({"providers", "kpis", "entities"} <= set(out))
        ids = [m["id"] for p in out["providers"] for m in p["metrics"]]
        self.assertEqual(sorted(ids), sorted(ents.METRICS))
        for p in out["providers"]:
            self.assertTrue({"id", "label", "note", "metrics"} <= set(p))
            for m in p["metrics"]:
                self.assertTrue({"id", "label", "kind", "freq", "unit", "basis", "history", "invert"} <= set(m))
        self.assertIn("revenue", [k["id"] for k in out["kpis"]])
        self.assertTrue(all({"id", "label", "kind", "unit"} <= set(k) for k in out["kpis"]))
        self.assertTrue(all({"sec", "name", "country", "sector"} <= set(e) for e in out["entities"]))

    def test_capture_routes(self):
        st = altd.h_capture_status({})
        self.assertTrue({"poller", "auto_off", "rows", "universe", "backfill"} <= set(st))
        self.assertGreaterEqual(st["universe"]["secs"], 25)
        res = altd.p_capture({"what": "all"})
        self.assertTrue(res["ok"] and res["fixture"])
        self.assertTrue(altd.p_capture(None)["ok"])
        for body in ({"what": "everything"}, "all"):
            with self.subTest(body=body), self.assertRaises(ValueError):
                altd.p_capture(body)


if __name__ == "__main__":
    unittest.main()
