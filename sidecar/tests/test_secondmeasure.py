"""PersonalBB Second Measure facade (WP6): spend_index (tree sums, channel tree, income tiers, provisional days,
start, errors), the ALTD feed metrics (panel normalisation with known answers, the tenure grace sized by the
members' purchase gaps, member-file dates used as they are, exact periods, monthly customers, vendor aggregate
feeds) and the feed choice (the synthetic DEMO only when it is the only feed)."""

from _isolation import TMP as _TMP  # noqa: F401  (must stay the first import: pins temp state/data dirs)

import csv
import io
import shutil
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

from personalbb_worker import config, secondmeasure as sm, smfeeds

HEADER = ("member_id", "txn_date", "amount", "merchant_brand", "ticker", "mcc", "channel", "income_band")
CMAP = {"panel_member_id": "member_id", "txn_date": "txn_date", "amount": "amount", "merchant_brand": "merchant_brand",
        "ticker": "ticker", "mcc": "mcc", "channel": "channel", "income_band": "income_band"}
BANDS = {"income_band_map": {"low": [0, 50000], "high": [50000, None]}}

SPEND = [
    ("u1", "2024-03-01", "50", "Walmart", "", "5411", "in_store", "low"),
    ("u2", "2024-03-01", "30", "Target", "", "5310", "online", "low"),
    ("u3", "2024-03-01", "5", "Starbucks", "", "5814", "", "high"),
    ("u1", "2024-03-01", "100", "Bank ATM", "", "6011", "in_store", "low"),       # cash: left out
    ("u2", "2024-03-01", "12", "Mystery", "", "1234", "in_store", "low"),         # unknown MCC: unclassified
    ("u3", "2024-03-02", "20", "Amazon", "", "", "online", "high"),               # no MCC: the brand's default
    ("u1", "2024-03-02", "15.49", "Netflix", "", "4899", "", "low"),              # default channel online
    ("u2", "2024-03-03", "40", "Walmart", "", "5411", "in_store", "low"),
    ("u3", "2024-03-03", "-10", "Target", "", "5310", "online", "high"),
    ("u1", "2024-03-04", "200", "Grand Hotel", "", "3600", "in_store", "low"),    # lodging range
    ("u2", "2024-03-05", "6", "Starbucks", "", "5814", "in_store", "low"),
]


class Base(unittest.TestCase):
    def setUp(self):
        smfeeds.close()
        sm.clear_cache()
        self.dir = Path(tempfile.mkdtemp(prefix="smf2_", dir=_TMP))
        self.p_state = mock.patch.object(config, "STATE_DIR", self.dir / "state")
        self.p_state.start()

    def tearDown(self):
        smfeeds.close()
        sm.clear_cache()
        self.p_state.stop()
        shutil.rmtree(self.dir, ignore_errors=True)

    def feed(self, rows, name="Panel", manifest=None, header=HEADER, cmap=CMAP, kind="txn", members=None) -> dict:
        buf = io.StringIO()
        w = csv.writer(buf, lineterminator="\n")
        w.writerow(header)
        w.writerows(rows)
        p = self.dir / f"{name}.csv"
        p.write_text(buf.getvalue(), encoding="utf-8")
        return smfeeds.import_feed(str(p), name, "Vendor", kind, {k: v for k, v in cmap.items() if v in header},
                                   manifest, members_path=members)["feed"]

    def assert_tree_sums(self, res):
        kids: dict = {}
        for n in res["nodes"]:
            kids.setdefault(n["parent"], []).append(n["id"])
        roots = kids[None]
        self.assertEqual(roots, ["TOTAL"])
        days = [p[0] for p in res["daily"]["TOTAL"]]
        for node in res["nodes"]:
            self.assertEqual([p[0] for p in res["daily"][node["id"]]], days, node["id"])
            ch = kids.get(node["id"])
            if not ch:
                continue
            for i in range(len(days)):
                self.assertAlmostEqual(res["daily"][node["id"]][i][1], sum(res["daily"][c][i][1] for c in ch),
                                       places=6, msg=(node["id"], days[i]))


class SpendIndexTests(Base):
    def setUp(self):
        super().setUp()
        self.f = self.feed(SPEND, manifest=BANDS)

    def test_sector_tree(self):
        r = sm.spend_index("sector", None, None)
        self.assert_tree_sums(r)
        self.assertEqual((r["tier"], r["tiers"], r["unit"], r["synthetic"]),
                         ("all", ["all", "low", "high"], "usd_panel_normalized", False))
        self.assertEqual([n["id"] for n in r["nodes"]], ["TOTAL", "72", "721", "722", "44-45", "445", "455", "51",
                                                         "516", "other"])
        node = {n["id"]: n for n in r["nodes"]}
        self.assertEqual((node["445"]["parent"], node["445"]["naics"]), ("44-45", "445"))
        self.assertEqual(node["44-45"]["label"], ["Comércio varejista", "Retail trade"])
        self.assertIsNone(node["other"]["naics"])
        self.assertEqual(r["daily"]["TOTAL"], [["2024-03-01", 97.0, False], ["2024-03-02", 35.49, False],
                                               ["2024-03-03", 30.0, True], ["2024-03-04", 200.0, True],
                                               ["2024-03-05", 6.0, True]])
        self.assertEqual(r["daily"]["455"][2], ["2024-03-03", -10.0, True])       # refunds net out
        self.assertEqual(r["daily"]["455"][1][1], 20.0)                            # Amazon via its default MCC
        self.assertEqual(r["daily"]["721"][3][1], 200.0)
        self.assertEqual(r["daily"]["other"][0][1], 12.0)
        self.assertEqual(r["excluded_cash_like"], 100.0)
        self.assertEqual(r["provisional_from"], "2024-03-03")
        self.assertEqual(r["feed"]["id"], self.f["id"])
        self.assertTrue(r["title"] and r["source"] and r["ingested_at"])
        self.assertFalse(r["stale"])

    def test_channel_tree_tiers_and_start(self):
        r = sm.spend_index("channel")
        self.assert_tree_sums(r)
        self.assertEqual([n["id"] for n in r["nodes"] if n["parent"] == "TOTAL"], ["in_store", "online", "unknown"])
        node = {n["id"]: n for n in r["nodes"]}
        self.assertEqual((node["online:51"]["channel"], node["online:51"]["naics"]), ("online", "51"))
        self.assertEqual([p[1] for p in r["daily"]["online"]], [30.0, 35.49, -10.0, 0.0, 0.0])
        self.assertEqual([p[1] for p in r["daily"]["unknown:72"]], [5.0, 0.0, 0.0, 0.0, 0.0])
        low, high = sm.spend_index("sector", "low"), sm.spend_index("sector", "high")
        self.assert_tree_sums(low)
        self.assertEqual([p[1] for p in high["daily"]["TOTAL"]], [5.0, 20.0, -10.0, 0.0, 0.0])
        self.assertEqual([p[1] for p in low["daily"]["TOTAL"]], [92.0, 15.49, 40.0, 200.0, 6.0])
        total = sm.spend_index("sector")["daily"]["TOTAL"]
        for a, b, c in zip(low["daily"]["TOTAL"], high["daily"]["TOTAL"], total):
            self.assertAlmostEqual(a[1] + b[1], c[1])                               # tiers add up to all
        late = sm.spend_index("sector", None, "2024-03-03")
        self.assertEqual([p[0] for p in late["daily"]["TOTAL"]], ["2024-03-03", "2024-03-04", "2024-03-05"])
        for bad in (("brand", None, None), ("sector", "mid", None), ("sector", None, "2024-13-01")):
            with self.assertRaises(ValueError):
                sm.spend_index(*bad)
        cached = sm.spend_index("sector")
        cached["daily"]["TOTAL"][0][1] = -1                                         # callers get copies
        self.assertEqual(sm.spend_index("sector")["daily"]["TOTAL"][0][1], 97.0)

    def test_no_feed(self):
        smfeeds.delete_feed(self.f["id"])
        with self.assertRaisesRegex(LookupError, "no panel feed"):
            sm.spend_index()


class FeedMetricTests(Base):
    # the scaling arithmetic with the grace held at 60 days (a's 31.5-day gap would make it 158, so b and c would count
    # from the first day: the sizing has its own test, test_grace_follows_the_members_purchase_gaps)
    @mock.patch.object(sm, "GRACE_MAX", sm.GRACE_DAYS)
    def test_panel_normalised_daily_flows_and_exact_periods(self):
        self.feed([("a", "2024-01-01", "5", "Other", "", "", "", ""),
                   ("a", "2024-03-01", "10", "X", "XYZ US", "", "", ""),
                   ("b", "2024-03-02", "10", "X", "XYZ US", "", "", ""),
                   ("c", "2024-03-03", "10", "X", "XYZ US", "", "", ""),
                   ("a", "2024-03-04", "10", "X", "XYZ US", "", "", "")])
        self.assertEqual(sm.feed_metrics_for("XYZ.US"), list(sm.METRIC_IDS))
        self.assertEqual(sm.feed_metrics_for("XYZ US Equity"), list(sm.METRIC_IDS))
        self.assertEqual(sm.feed_metrics_for("NOPE.US"), [])
        s = sm.metric_series("XYZ.US", "feed_sales")
        # members in the panel: 1 until 03-01, then 2, 3, 3 (b and c first seen more than GRACE_DAYS after the feed's
        # first day: tenure from their first transaction) -> scaled to the last day's 3
        self.assertEqual((s["freq"], s["kind"], s["unit"], s["normalized"], s["synthetic"]),
                         ("D", "flow", "usd_panel_normalized", True, False))
        self.assertEqual(s["points"], [["2024-01-01", 0.0], ["2024-03-01", 30.0], ["2024-03-02", 15.0],
                                       ["2024-03-03", 10.0], ["2024-03-04", 10.0]])
        self.assertEqual(s["provisional_from"], "2024-03-02")
        self.assertEqual([p[1] for p in sm.metric_series("XYZ.US", "feed_transactions")["points"]],
                         [0.0, 3.0, 1.5, 1.0, 1.0])
        periods = [{"label": "P1", "start": "2024-03-01", "end": "2024-03-04"},
                   {"label": "P2", "start": "2024-03-01", "end": "2024-03-07"},
                   {"label": "P0", "start": "2024-02-01", "end": "2024-02-29"}]
        p1, p2, p0 = sm.metric_by_periods("XYZ.US", "feed_sales", periods)
        self.assertEqual((p1["label"], p1["value"], p1["raw"], p1["coverage"], p1["through"], p1["n_txn"]),
                         ("P1", 65.0, 40.0, 1.0, "2024-03-04", 4))
        self.assertEqual((p2["value"], p2["coverage"], p2["days"]), (65.0, 0.5714, 7))
        self.assertEqual((p0["value"], p0["coverage"], p0["through"]), (None, 0.0, None))
        expect = {"feed_customers": 4.0, "feed_atv": 10.0, "feed_tpc": 1.3333, "feed_spc": 13.3333}
        for metric, v in expect.items():
            self.assertAlmostEqual(sm.metric_by_periods("XYZ.US", metric, periods[:1])[0]["value"], v, places=4,
                                   msg=metric)
        with self.assertRaises(ValueError):
            sm.metric_series("XYZ.US", "feed_foo")
        with self.assertRaises(ValueError):
            sm.feed_metrics_for("")
        with self.assertRaises(LookupError):
            sm.metric_series("NOPE.US", "feed_sales")

    def test_monthly_customers_and_ratios(self):
        start = date(2023, 11, 1)                                          # j1 and j2 join after GRACE_DAYS
        rows = [("z", (start + timedelta(days=i)).isoformat(), "1", "Other", "", "", "", "") for i in range(121)]
        rows += [("j1", "2024-01-10", "20", "X", "XYZ", "", "", ""), ("j2", "2024-01-15", "10", "X", "XYZ", "", "", ""),
                 ("j1", "2024-02-03", "30", "X", "XYZ", "", "", "")]
        self.feed(rows)
        c = sm.metric_series("XYZ", "feed_customers")
        # January: 2 customers; panel 1 member for 9 days, 2 for 5, 3 for 17 -> 2 x 3 / (70 / 31)
        self.assertEqual((c["freq"], c["kind"]), ("M", "stock"))
        self.assertEqual(c["points"], [["2023-11-30", 0.0], ["2023-12-31", 0.0],
                                       ["2024-01-31", round(2 * 3 / (70 / 31), 4)], ["2024-02-29", 1.0]])
        self.assertEqual(sm.metric_series("XYZ", "feed_atv")["points"],
                         [["2023-11-30", None], ["2023-12-31", None], ["2024-01-31", 15.0], ["2024-02-29", 30.0]])
        self.assertEqual(sm.metric_series("XYZ", "feed_atv")["unit"], "usd")
        self.assertEqual(sm.metric_series("XYZ", "feed_tpc")["points"][2], ["2024-01-31", 1.0])
        daily = dict((d, v) for d, v in sm.metric_series("XYZ", "feed_sales")["points"])
        self.assertEqual(len(daily), 121)                                 # every day with panel data, zeros kept
        self.assertEqual((daily["2024-01-10"], daily["2024-01-15"], daily["2024-02-03"], daily["2024-01-11"]),
                         (30.0, 10.0, 30.0, 0.0))

    def test_constant_panel_is_not_scaled_up_at_the_feed_start(self):
        """An extract only shows a member from its first purchase in the file: 40 members who buy every 20 days are
        all in the panel from the feed's first day (counting each from its first purchase scaled the first weeks up,
        2024 Q1 +68 % in the review case, and made a y/y drop a year later). A member who joins later still counts
        from its own first purchase."""
        start, end = date(2024, 1, 1), date(2025, 3, 31)
        rows = []
        for who, first in [(f"m{i}", i % 20) for i in range(40)] + [("late", 120)]:
            d = start + timedelta(days=first)
            while d <= end:
                rows.append((who, d.isoformat(), "10", "X", "XYZ", "", "", ""))
                d += timedelta(days=20)
        f = self.feed(rows)
        size = sm.panel_size(f)
        self.assertEqual([size[d] for d in ("2024-01-01", "2024-04-29", "2024-04-30", "2025-03-31")], [40, 40, 41, 41])
        self.assertEqual(sm.metric_series("XYZ", "feed_sales")["points"][0], ["2024-01-01", 20.5])   # 20 x 41 / 40
        q1, q1_next = sm.metric_by_periods("XYZ", "feed_sales", [{"start": "2024-01-01", "end": "2024-03-31"},
                                                                 {"start": "2025-01-01", "end": "2025-03-31"}])
        self.assertEqual((q1["raw"], q1["value"]), (1820.0, 1865.5))          # 91 days x 20, scaled by 41 / 40
        self.assertEqual((q1_next["raw"], q1_next["value"]), (1840.0, 1840.0))  # 90 days x 20 + 4 late purchases

    def test_grace_follows_the_members_purchase_gaps(self):
        """The tenure grace is GRACE_GAPS (5) x the members' median gap between purchase days, kept between 60 and 183
        days. 80 members in the panel all along buy twice every 80 days (5, then 75 days apart): 14 of them first buy
        after day 60 and 14 last buy more than 60 days before the end, so a fixed 60-day grace shrank the panel to 66
        at both edges and 2025 Q1 came out at 1485 (y/y -14.5 % against -1.1 % raw). With 183 days every member counts
        at both edges and the values are the raw ones."""
        start, end = date(2024, 1, 1), date(2025, 12, 31)
        rows = [(f"m{k}", (start + timedelta(days=d)).isoformat(), "10", "X", "XYZ", "", "", "")
                for d in range((end - start).days + 1) for k in range(80) if d % 80 in (k, (k + 5) % 80)]
        f = self.feed(rows)
        t = sm.tenure(f)
        self.assertEqual((t["grace"], t["median_gap"], t["measured"], t["file"], t["inferred"]),
                         (183, 37.9, 80, None, None))
        self.assertEqual(set(sm.panel_size(f).values()), {80})
        q1, q1_next = sm.metric_by_periods("XYZ", "feed_sales", [{"start": "2024-01-01", "end": "2024-03-31"},
                                                                 {"start": "2025-01-01", "end": "2025-03-31"}])
        self.assertEqual((q1["raw"], q1["value"], q1_next["raw"], q1_next["value"]), (1820.0, 1820.0, 1800.0, 1800.0))
        self.assertTrue(any("183 days = 5 x the members' median gap between purchase days (37.9 days), kept between 60 "
                            "and 183" in n["en"] for n in sm.metric_series("XYZ", "feed_sales")["notes"]))
        rare = self.feed([(f"r{i}", (start + timedelta(days=i + 200 * k)).isoformat(), "10", "R", "RRR", "", "", "")
                          for i in range(3) for k in range(4)], name="Rare")
        self.assertEqual((sm.tenure(rare)["grace"], sm.tenure(rare)["median_gap"]), (183, 200.0))    # 1000, held at 183
        once = self.feed([(f"o{i}", (start + timedelta(days=i)).isoformat(), "10", "O", "OOO", "", "", "")
                          for i in range(3)], name="Once")
        t = sm.tenure(once)
        self.assertEqual((t["grace"], t["median_gap"], t["measured"]), (60, None, 0))
        self.assertIn("60 days: too few repeat purchases to measure the gap", sm.note_normalized(once)["en"])

    def test_normalisation_names_the_two_inferred_edge_windows(self):
        start = date(2024, 1, 1)
        f = self.feed([(f"m{i}", (start + timedelta(days=30 * k + i)).isoformat(), "10", "X", "XYZ", "", "", "")
                       for i in range(8) for k in range(12)])
        self.assertEqual((sm.tenure(f)["grace"], sm.tenure(f)["median_gap"]), (150, 30.0))
        notes = sm.note_normalized(f)
        self.assertIn("panel size is inferred in the feed's first and last 150 days", notes["en"])
        self.assertIn("tamanho do painel é estimado nos primeiros e últimos 150 dias do feed", notes["pt"])

    def test_member_file_dates_are_used_as_they_are(self):
        """With a panel_member file the vendor's dates are the tenure, without the purchase grace: m2 joined on
        2024-01-31 (the file says so) and counts from then, so January is scaled up to the last day's two members (the
        grace pulled m2 back to day one: January 320 instead of 620). Members the file does not date or does not list
        keep the grace, and so does the last day of a listed member without a transaction whose last_seen is empty.
        Only a member file sets the manifest's members_file (one in the request is dropped)."""
        start = date(2024, 1, 1)
        rows = []
        for k in range(366):
            day = (start + timedelta(days=k)).isoformat()
            rows.append(("m1", day, "10", "Shop", "SHP", "", "", ""))
            if k >= 30:
                rows.append(("m2", day, "10", "Shop", "SHP", "", "", ""))
        dated = self.dir / "members.csv"
        dated.write_text("member_id,first_seen,last_seen\nm1,2023-06-01,2024-12-31\nm2,2024-01-31,2024-12-31\n",
                         encoding="utf-8")
        f = self.feed(rows, members=str(dated))
        size = sm.panel_size(f)
        self.assertEqual([size[d] for d in ("2024-01-01", "2024-01-30", "2024-01-31", "2024-12-31")], [1, 1, 2, 2])
        periods = [{"start": "2024-01-01", "end": "2024-01-31"}, {"start": "2024-02-01", "end": "2024-02-29"}]
        jan, feb = sm.metric_by_periods("SHP", "feed_sales", periods)
        self.assertEqual((jan["raw"], jan["value"], feb["raw"], feb["value"]), (320.0, 620.0, 580.0, 580.0))
        t = sm.tenure(f)
        self.assertEqual(t["file"], {"file": "members.csv", "members": 2, "first_seen": 2, "last_seen": 2,
                                     "unlisted": 0})
        self.assertTrue(any("Tenure from the member file's dates, as they are." in n["en"]
                            for n in sm.metric_series("SHP", "feed_sales")["notes"]))
        for name, text, file in (
                ("Bands only", "member_id,income_band\nm1,low\nm2,high\n", None),         # no date: from purchases
                ("m1 only", "member_id,first_seen,last_seen\nm1,2023-06-01,2024-12-31\n",  # m2 is not listed
                 {"file": "members_m1_only.csv", "members": 1, "first_seen": 1, "last_seen": 1, "unlisted": 1})):
            other = self.dir / f"members_{name.replace(' ', '_')}.csv"
            other.write_text(text, encoding="utf-8")
            g = self.feed(rows, name=name, members=str(other))
            self.assertEqual(sm.tenure(g)["file"], file, name)
            self.assertEqual([sm.panel_size(g)[d] for d in ("2024-01-01", "2024-01-31")], [2, 2], name)
            self.assertEqual(sm.metric_by_periods("SHP", "feed_sales", periods[:1])[0]["value"], 320.0, name)
        open_end = self.dir / "members_open_end.csv"          # m9: no transaction, no last_seen (still in the panel)
        open_end.write_text("member_id,first_seen,last_seen\nm1,2023-06-01,2024-12-31\nm2,2024-01-31,2024-12-31\n"
                            "m9,2024-12-01,\n", encoding="utf-8")
        size = sm.panel_size(self.feed(rows, name="Open end", members=str(open_end)))
        self.assertEqual([size[d] for d in ("2024-01-01", "2024-01-31", "2024-11-30", "2024-12-01", "2024-12-31")],
                         [1, 2, 2, 3, 3])
        mine = self.feed(rows, name="Manifest only", manifest={"members_file": {"members": 2, "first_seen": 2,
                                                                                "last_seen": 2, "unlisted": 0}})
        self.assertEqual((sm.tenure(mine)["file"], sm.panel_size(mine)["2024-01-01"]), (None, 2))  # only a file says
        demo = smfeeds.build_demo(60, date(2023, 3, 26))["feed"]
        self.assertFalse(any(sm.tenure(demo)["inferred"]))         # the DEMO's members come with their exact dates
        self.assertIn("Tenure from the member file's dates, as they are.", sm.note_normalized(demo)["en"])

    def test_vendor_aggregate_feed(self):
        header = ("period_type", "period_start", "entity_name", "ticker", "metric", "value")
        cmap = {"period_type": "period_type", "period_start": "period_start", "entity_name": "entity_name",
                "ticker": "ticker", "metric": "metric", "value": "value"}
        rows = [("M", f"2024-{m:02d}-01", "Shop", "SHP", "sales", str(100 * m)) for m in (1, 2, 3)]
        rows += [("M", f"2024-{m:02d}-01", "Shop", "SHP", "transactions", str(10 * m)) for m in (1, 2, 3)]
        self.feed(rows, name="agg", header=header, cmap=cmap, kind="agg")
        self.assertEqual(sm.feed_metrics_for("SHP.US"), ["feed_sales", "feed_transactions", "feed_atv"])
        s = sm.metric_series("SHP.US", "feed_sales")
        self.assertEqual((s["freq"], s["kind"], s["normalized"]), ("P", "flow", False))
        self.assertEqual(s["points"][0], ["2024-01-31", 100.0, "2024-01-01"])
        self.assertEqual(sm.metric_series("SHP.US", "feed_atv")["points"][1], ["2024-02-29", 10.0, "2024-02-01"])
        q1, half = sm.metric_by_periods("SHP.US", "feed_sales", [{"start": "2024-01-01", "end": "2024-03-31"},
                                                                 {"start": "2024-01-17", "end": "2024-01-31"}])
        self.assertEqual((q1["value"], q1["coverage"]), (600.0, 1.0))
        self.assertAlmostEqual(half["value"], 100 * 15 / 31, places=3)  # spread evenly over the vendor month


class FeedChoiceTests(Base):
    def test_demo_only_when_it_is_the_only_feed(self):
        smfeeds.build_demo(60, date(2023, 3, 26))
        s = sm.metric_series("WMT.US", "feed_sales")
        self.assertTrue(s["synthetic"])
        self.assertIn(sm.NOTE_DEMO_ONLY, s["notes"])
        self.assertIn("feed_sales", sm.feed_metrics_for("WMT.US"))
        demo = sm.spend_index()
        self.assertTrue(demo["synthetic"])
        self.assertIn("DEMO", demo["title"])
        self.assert_tree_sums(demo)
        real = self.feed([("a", "2024-03-01", "10", "X", "XYZ", "5411", "", ""),
                          ("a", "2024-03-02", "10", "X", "XYZ", "5411", "", "")])
        self.assertEqual(sm.feed_metrics_for("WMT.US"), [])        # a real feed exists: the DEMO is not read
        idx = sm.spend_index()
        self.assertFalse(idx["synthetic"])
        self.assertEqual(idx["feed"]["id"], real["id"])
        self.assertEqual(idx["tiers"], ["all"])


if __name__ == "__main__":
    unittest.main()
