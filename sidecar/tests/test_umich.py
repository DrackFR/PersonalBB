from _isolation import TMP as _TMP  # noqa: F401  (must come before personalbb_worker)

# University of Michigan Surveys of Consumers (sources/umich.py): parsers of the main-site CSVs, the data archive and
# the subsets, ticker grammar, the cached fetchers (network patched) and the preliminary-release rule. Values in the
# fixtures are the real March/April 2025 readings.

import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from personalbb_worker import config, store
from personalbb_worker.net import SourceError
from personalbb_worker.sources import umich

ARCHIVE_M = ("All Tables\n"
             "Month,yyyy,ics_all,ics_inc31,ics_a1834,icc_all,ice_all,pago_f_all,pago_r_all,pinc2_mean_all,px1_med_all,\n"
             "3,2025,57,51.5,57.7,63.8,52.6,20,74,36.5,5,\n"
             "4,2025,52.2,49.5,48.4,59.8,47.3,19,71,37.3,6.5,\n"
             "5,2025,52.2,,.,58.9,47.9,18,70,38.1,6.6,\n")
ARCHIVE_Q = "All Tables\nQuarter,yyyy,ics_all,\n1,2025,64.7,\n2,2025,54.0,\n"
ARCHIVE_A = "All Tables\nyyyy,ics_all,\n2024,72.5,\n2025,57.9,\n"
SUBSET_M = ("yyyymm,ics_all,ics_a1834,ics_a3554,pago_f_a1834,pago_r_all,pago_r_a1834\n"
            "202509,48.1,44.0,46.4,30,61,62\n"
            "202510,48,40.7,47.8,29,62,63\n")
SUBSET_Q = "yyyyq,ics_a1834,ics_a3544\n20251,64.2,62.4\n20252,52,53.5\n"
TBMICS = "﻿Month,YYYY,ICS_ALL\r\nNovember,1952,86.2\r\nSeptember,2026,48.1\r\nOctober,2026,48\r\nNovember,2026,51.5\r\n"
TBMICCICE = "Month,YYYY,ICC,ICE\nFebruary,1951,67.7,\nOctober,2026,46.7,48.8\nNovember,2026,49.4,52.9\n"
TBMPX = "Month,YYYY,PX_MD,PX5_MD\nOctober,2026,4.7,3.5\nNovember,2026,4.5,3.4\n"


def clear_cache():
    store.db().execute("DELETE FROM kv WHERE k LIKE 'wes:umich:%'")
    store.db().commit()


class ParseTest(unittest.TestCase):
    def test_archive_monthly(self):
        freq, data = umich.parse_archive(ARCHIVE_M)
        self.assertEqual(freq, "M")
        self.assertEqual(data["dates"], ["2025-03-01", "2025-04-01", "2025-05-01"])
        cols = umich.unpack(data)
        self.assertEqual(cols["ics_all"], [("2025-03-01", 57.0), ("2025-04-01", 52.2), ("2025-05-01", 52.2)])
        self.assertEqual(cols["pago_r_all"][1], ("2025-04-01", 71.0))
        self.assertEqual(cols["pinc2_mean_all"][:2], [("2025-03-01", 36.5), ("2025-04-01", 37.3)])
        # blank and "." cells are missing, never zero
        self.assertEqual([d for d, _ in cols["ics_inc31"]], ["2025-03-01", "2025-04-01"])
        self.assertEqual([d for d, _ in cols["ics_a1834"]], ["2025-03-01", "2025-04-01"])

    def test_archive_quarterly_and_yearly(self):
        freq, data = umich.parse_archive(ARCHIVE_Q)
        self.assertEqual((freq, data["dates"]), ("Q", ["2025-01-01", "2025-04-01"]))
        freq, data = umich.parse_archive(ARCHIVE_A)
        self.assertEqual((freq, data["dates"]), ("A", ["2024-01-01", "2025-01-01"]))
        self.assertEqual(data["cols"]["ics_all"], [72.5, 57.9])

    def test_archive_keep_and_bad_header(self):
        _, data = umich.parse_archive(ARCHIVE_M, keep=lambda c: c.startswith("ics_"))
        self.assertEqual(sorted(data["cols"]), ["ics_a1834", "ics_all", "ics_inc31"])
        with self.assertRaises(SourceError):
            umich.parse_archive("<html><body>error</body></html>")

    def test_subset(self):
        freq, data = umich.parse_subset(SUBSET_M)
        self.assertEqual(freq, "M")
        self.assertEqual(data["dates"], ["2025-09-01", "2025-10-01"])
        self.assertEqual(data["cols"]["ics_a1834"], [44.0, 40.7])
        freq, data = umich.parse_subset(SUBSET_Q)
        self.assertEqual((freq, data["dates"]), ("Q", ["2025-01-01", "2025-04-01"]))
        with self.assertRaises(SourceError):
            umich.parse_subset("month,ics\n1,2\n")

    def test_main_files(self):
        data = umich.unpack(umich.parse_main(TBMICS, {"ICS_ALL": "ics_all"}))
        self.assertEqual(data["ics_all"][0], ("1952-11-01", 86.2))
        self.assertEqual(data["ics_all"][-1], ("2026-11-01", 51.5))
        data = umich.unpack(umich.parse_main(TBMICCICE, {"ICC": "icc_all", "ICE": "ice_all"}))
        self.assertEqual(data["ice_all"], [("2026-10-01", 48.8), ("2026-11-01", 52.9)])  # 1951 ICE blank: skipped
        with self.assertRaises(SourceError):
            umich.parse_main("a,b,c\n1,2,3\n")


class TickerTest(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(umich.parse_ticker("UMICH:ICS"), ("ics", "all"))
        self.assertEqual(umich.parse_ticker("umich:pago_r_a1834"), ("pago_r", "a1834"))
        self.assertEqual(umich.parse_ticker("UMICH:PAGO_F"), ("pago_f", "all"))      # a component, not the female group
        self.assertEqual(umich.parse_ticker("UMICH:ICS_F"), ("ics", "f"))            # sentiment of women
        self.assertEqual(umich.parse_ticker("UMICH:ICS_INC31"), ("ics_inc31", "memo"))
        self.assertEqual(umich.parse_ticker("UMICH:PX1_MED_EHS"), ("px1_med", "ehs"))
        with self.assertRaises(LookupError):
            umich.parse_ticker("UMICH:NOPE")

    def test_round_trip(self):
        for stat, group in (("ics", "all"), ("pago_r", "a1834"), ("ics_inc31", "memo"), ("px5_med", "y33")):
            self.assertEqual(umich.parse_ticker(umich.ticker(stat, group)), (stat, group))
        self.assertEqual(umich.column("ics"), "ics_all")
        self.assertEqual(umich.column("ics_ne", "memo"), "ics_ne")

    def test_catalogue(self):
        tree_vars = [v for _, _, _, subs in umich.TREE for _, _, _, vs in subs for v in vs]
        self.assertEqual(len(tree_vars), len(set(tree_vars)))
        self.assertEqual(sorted(tree_vars), sorted(umich.VARS))
        stats = [c[0] for v in umich.VARS.values() for c in v[5]] + [v[1] for v in umich.VARS.values()]
        self.assertEqual(len(stats), len(set(stats)))
        self.assertEqual(umich.tab_groups("age", "M"), ["age_18", "age_35", "age_55"])
        self.assertEqual(umich.tab_groups("age", "A"), umich.TABS["age"]["Q"])
        self.assertEqual(umich.tab_groups("gender", "Q"), ["sex_1", "sex_2"])
        with self.assertRaises(ValueError):
            umich.tab_groups("party", "M")


class FetchTest(unittest.TestCase):
    def setUp(self):
        clear_cache()

    def test_archive_cached(self):
        with mock.patch.object(umich, "_post", return_value=ARCHIVE_M) as post:
            cols, ingested, stale = umich.archive("M", 2020)
            again, _, _ = umich.archive("M", 2020)
        self.assertEqual(post.call_count, 1)
        url, fields = post.call_args[0]
        self.assertEqual(url, umich.ARCHIVE)
        self.assertIn(("table", "all"), fields)
        self.assertIn(("qorm", "M"), fields)
        self.assertIn(("year", "2020"), fields)
        self.assertEqual(cols["ics_all"][1], ("2025-04-01", 52.2))
        self.assertEqual(cols, again)
        self.assertTrue(ingested)
        self.assertFalse(stale)

    def test_archive_frequency_mismatch(self):
        with mock.patch.object(umich, "_post", return_value=ARCHIVE_Q):
            with self.assertRaises(SourceError):
                umich.archive("M", 2020)

    def test_subset_fields_and_filter(self):
        with mock.patch.object(umich, "_post", return_value=SUBSET_M) as post:
            cols, _, _ = umich.subset("age", "M", 2024)
        fields = post.call_args[0][1]
        for f in (("freq", "month"), ("start_year", "2024"), ("all", "on"), ("age_18", "on"), ("ics", "on"), ("scores", "all")):
            self.assertIn(f, fields)
        self.assertIn("pago_r_a1834", cols)
        self.assertNotIn("pago_f_a1834", cols)                     # only the main statistic of each variable
        self.assertEqual(cols["ics_a3554"][-1][1], 47.8)

    def test_post_html_is_an_error(self):
        with mock.patch.object(umich.net, "_send", return_value=(b"<!DOCTYPE html><html>agreement</html>", None)), \
                mock.patch.object(umich.net, "_stat"):
            with self.assertRaises(SourceError):
                umich._post(umich.ARCHIVE, [("table", "all")])

    def test_headline(self):
        tmp = Path(tempfile.mkdtemp(dir=_TMP))
        files = {"tbmics.csv": TBMICS, "tbmiccice.csv": TBMICCICE, "tbmpx1px5.csv": TBMPX}
        for name, text in files.items():
            (tmp / name).write_text(text, "utf-8")

        def fake(url, source, name, ttl):
            self.assertTrue(url.startswith(umich.FILES))
            return tmp / name, {"fetched_at": "2026-12-03T10:00:00+00:00", "stale": name == "tbmpx1px5.csv"}

        with mock.patch.object(umich, "cached_file", side_effect=fake):
            cols, ingested, stale = umich.headline()
        self.assertEqual(cols["ics_all"][-1], ("2026-11-01", 51.5))
        self.assertEqual(cols["icc_all"][-1], ("2026-11-01", 49.4))
        self.assertEqual(cols["px1_med_all"], [("2026-10-01", 4.7), ("2026-11-01", 4.5)])
        self.assertEqual(cols["px5_med_all"][0], ("2026-10-01", 3.5))
        self.assertEqual(ingested, "2026-12-03T10:00:00+00:00")
        self.assertTrue(stale)

    def test_fixtures_mode_is_offline(self):
        with mock.patch.object(config, "MODE", "fixtures"):
            with self.assertRaises(SourceError):
                umich.archive("M", 2020)
            with self.assertRaises(SourceError):
                umich.headline()


class ReleaseTest(unittest.TestCase):
    def test_preliminary_until_fourth_friday(self):
        # December 2026: Fridays 4, 11, 18, 25 -> preliminary until the 25th
        self.assertEqual(umich.latest_release_note("2026-12-01", date(2026, 12, 3)), "prelim")
        self.assertEqual(umich.latest_release_note("2026-12-01", date(2026, 12, 24)), "prelim")
        self.assertIsNone(umich.latest_release_note("2026-12-01", date(2026, 12, 25)))
        self.assertIsNone(umich.latest_release_note("2026-11-01", date(2026, 12, 3)))
        self.assertIsNone(umich.latest_release_note(None, date(2026, 12, 3)))


if __name__ == "__main__":
    unittest.main()
