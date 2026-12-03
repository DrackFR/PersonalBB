"""SMF (WP6): licensed panel feeds — import (CSV / CSV.GZ, rejections, preview, day-first dates and decimal-comma
amounts read from the file on automatic, a delete while the import runs), vendor aggregate periods, total rows and
wide rows with unreadable cells, observed metrics with known answers, breakouts, new / returning, income cohorts,
the Netflix price-point classifier and the mix route, prices, the seeded synthetic DEMO and the own database.
Hand-made panels, no network."""

from _isolation import TMP as _TMP  # noqa: F401  (must stay the first import: pins temp state/data dirs)

import contextlib
import csv
import gzip
import io
import re
import shutil
import tempfile
import threading
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

from personalbb_worker import admission, apidoc, config, secondmeasure, smfeeds, store


class Base(unittest.TestCase):
    def setUp(self):
        smfeeds.close()
        secondmeasure.clear_cache()
        self.dir = Path(tempfile.mkdtemp(prefix="smf_", dir=_TMP))
        self.p_state = mock.patch.object(config, "STATE_DIR", self.dir / "state")
        self.p_state.start()

    def tearDown(self):
        smfeeds.close()
        secondmeasure.clear_cache()
        self.p_state.stop()
        shutil.rmtree(self.dir, ignore_errors=True)

    def csv_file(self, name: str, header, rows, gz: bool = False) -> str:
        buf = io.StringIO()
        w = csv.writer(buf, lineterminator="\n")
        w.writerow(header)
        w.writerows(rows)
        data = buf.getvalue().encode("utf-8")
        p = self.dir / name
        p.write_bytes(gzip.compress(data) if gz else data)
        return str(p)

    def import_rows(self, rows, header=("member_id", "txn_date", "amount", "merchant_brand", "channel", "income_band",
                                        "ticker"), name="Test feed", manifest=None, column_map=None) -> dict:
        path = self.csv_file(f"{name.replace(' ', '_')}.csv", header, rows)
        cmap = column_map or {"panel_member_id": "member_id", "txn_date": "txn_date", "amount": "amount",
                              "merchant_brand": "merchant_brand", "channel": "channel", "income_band": "income_band",
                              "ticker": "ticker"}
        cmap = {k: v for k, v in cmap.items() if v in header}
        return smfeeds.import_feed(path, name, "Vendor X", "txn", cmap, manifest)


# ------------------------------------------------------------------ import

IMPORT_HEADER = ("member_id", "txn_date", "amount", "merchant", "currency", "mcc", "channel", "state", "income")
IMPORT_ROWS = [
    ("m1", "2024-01-05", "10.00", "WALMART #1234 BENTONVILLE AR", "USD", "5411", "in store", "AR", "low"),
    ("m2", "01/06/2024", "1,234.50", "TARGET 00012345", "USD", "5310", "online", "CA", "high"),
    ("", "2024-01-07", "5", "STARBUCKS", "USD", "5814", "", "", ""),              # missing_member
    ("m3", "2024-13-45", "5", "STARBUCKS", "USD", "5814", "", "", ""),            # bad_date
    ("m3", "2024-01-08", "abc", "STARBUCKS", "USD", "5814", "", "", ""),          # bad_amount
    ("m3", "2024-01-08", "0", "STARBUCKS", "USD", "5814", "", "", ""),            # zero_amount
    ("m3", "2024-01-08", "7.5", "", "USD", "5814", "", "", ""),                   # missing_merchant
    ("m3", "20240109", "7.50", "SQ *BLUE BOTTLE COFFEE", "usd", "5814", "", "", ""),
    ("m1", "2024-01-10", "-10.00", "WALMART #1234", "USD", "5411", "", "AR", "low"),
    ("m4", "2024-01-11", "5", "STARBUCKS", "US", "5814", "", "", ""),             # bad_currency
    ("m4", "2099-01-01", "5", "STARBUCKS", "USD", "5814", "", "", ""),            # date_out_of_range
]
IMPORT_MAP = {"panel_member_id": "member_id", "txn_date": "txn_date", "amount": "amount", "merchant_raw": "merchant",
              "currency": "currency", "mcc": "mcc", "channel": "channel", "member_state": "state",
              "income_band": "income"}


class ImportTests(Base):
    def check_report(self, res):
        rep = res["report"]
        self.assertTrue(res["ok"])
        self.assertEqual((rep["read"], rep["inserted"], rep["rejected"]), (11, 4, 7))
        self.assertEqual(rep["reasons"], {"missing_member": 1, "bad_date": 1, "bad_amount": 1, "zero_amount": 1,
                                          "missing_merchant": 1, "bad_currency": 1, "date_out_of_range": 1})
        self.assertEqual(rep["examples"]["bad_date"], [5])          # CSV line numbers (header = line 1)
        feed = res["feed"]
        self.assertEqual((feed["kind"], feed["rows"], feed["members"], feed["first"], feed["last"]),
                         ("txn", 4, 3, "2024-01-05", "2024-01-10"))
        brands = {b["brand"]: (b["ticker"], b["rows"]) for b in feed["brands"]}
        self.assertEqual(brands, {"Walmart": ("WMT", 2), "Target": ("TGT", 1), "Blue Bottle Coffee": (None, 1)})
        self.assertFalse(feed["synthetic"])

    def test_import_csv_with_rejections(self):
        path = self.csv_file("panel.csv", IMPORT_HEADER, IMPORT_ROWS)
        res = smfeeds.import_feed(path, "Vendor panel", "Vendor X", "txn", IMPORT_MAP, {"license_note": "internal"})
        self.check_report(res)
        rows = smfeeds._db().execute("SELECT date, amount, currency, brand, channel, state FROM smf_transactions "
                                     "ORDER BY date").fetchall()
        self.assertEqual([tuple(r) for r in rows], [
            ("2024-01-05", 10.0, "USD", "Walmart", "in_store", "AR"),
            ("2024-01-06", 1234.5, "USD", "Target", "online", "CA"),
            ("2024-01-09", 7.5, "USD", "Blue Bottle Coffee", None, None),
            ("2024-01-10", -10.0, "USD", "Walmart", None, "AR")])
        listed = smfeeds.h_feeds({})["feeds"]
        self.assertEqual([f["license_note"] for f in listed], ["internal"])
        for k in ("id", "name", "vendor", "kind", "synthetic", "imported_at", "rows", "members", "first", "last",
                  "brands", "license_note"):
            self.assertIn(k, listed[0])

    def test_import_gz_and_purchase_negative_sign(self):
        flipped = [r[:2] + (r[2].replace("-", "") if r[2].startswith("-") else ("-" + r[2] if r[2] not in ("abc", "0")
                   else r[2]),) + r[3:] for r in IMPORT_ROWS]
        path = self.csv_file("panel.csv.gz", IMPORT_HEADER, flipped, gz=True)
        res = smfeeds.import_feed(path, "Vendor gz", "Vendor X", "txn", IMPORT_MAP,
                                  {"amount_sign": "purchase_negative"})
        self.check_report(res)
        amounts = [r[0] for r in smfeeds._db().execute("SELECT amount FROM smf_transactions ORDER BY date")]
        self.assertEqual(amounts, [10.0, 1234.5, 7.5, -10.0])

    def test_quoted_fields_encoding_decimal_comma_and_float_mcc(self):
        raw = ('member_id;txn_date;amount;merchant;mcc\r\n'
               'm1;2024-01-05;10,50;"CAFÉ\nSÃO JOÃO";5814.0\r\n'
               'm2;2024-01-06;3;"PADARIA\x0cBOA";5462\r\n').encode("cp1252")
        p = self.dir / "cp.csv"
        p.write_bytes(raw)
        pv = smfeeds.p_preview({"path": str(p), "encoding": "cp1252"})
        self.assertEqual((pv["delimiter"], len(pv["sample"])), (";", 2))
        self.assertEqual(pv["sample"][0][3], "CAFÉ\nSÃO JOÃO")      # a quoted line break stays in its field
        res = smfeeds.import_feed(str(p), "cp", None, "txn", {
            "panel_member_id": "member_id", "txn_date": "txn_date", "amount": "amount", "merchant_raw": "merchant",
            "mcc": "mcc"}, {"encoding": "cp1252", "decimal": ",", "currency": "BRL"})
        self.assertEqual((res["report"]["inserted"], res["feed"]["currency"]), (2, "BRL"))
        rows = [tuple(r) for r in smfeeds._db().execute(
            "SELECT amount, merchant_raw, brand, mcc, currency FROM smf_transactions ORDER BY date")]
        self.assertEqual(rows, [(10.5, "CAFÉ\nSÃO JOÃO", "Café São João", "5814", "BRL"),
                                (3.0, "PADARIA\x0cBOA", "Padaria Boa", "5462", "BRL")])
        with self.assertRaises(ValueError):
            smfeeds.preview(str(p), encoding="no-such-codec")

    def test_member_file(self):
        path = self.csv_file("panel.csv", IMPORT_HEADER, IMPORT_ROWS)
        members = self.csv_file("members.csv", ("member_id", "first_seen", "last_seen", "income_band", "zip"), [
            ("m1", "2023-01-01", "", "high", "72712"), ("m9", "2023-06-01", "2024-01-31", "low", "")])
        res = smfeeds.import_feed(path, "With members", "V", "txn", IMPORT_MAP,
                                  {"income_band_map": {"low": [0, 50000], "high": [100000, None]}},
                                  members_path=members)
        self.assertEqual(res["feed"]["members"], 4)                 # m1-m3 from the rows + m9 without a transaction
        rows = {r["member_id"]: dict(r) for r in smfeeds._db().execute("SELECT * FROM smf_members")}
        m1 = rows["m1"]
        self.assertEqual((m1["first_seen"], m1["last_seen"], m1["txns"]), ("2023-01-01", "2024-01-10", 2))
        self.assertEqual((m1["income_band"], m1["income_min"], m1["income_max"], m1["zip3"]),
                         ("high", 100000.0, None, "727"))           # the member file wins over the rows
        self.assertEqual((rows["m9"]["txns"], rows["m9"]["first_seen"], rows["m9"]["last_seen"]),
                         (0, "2023-06-01", "2024-01-31"))
        self.assertEqual((rows["m2"]["income_band"], rows["m2"]["state"]), ("high", "CA"))  # from its own row
        self.assertEqual(len({r["mid"] for r in rows.values()}), 4)

    def test_member_file_ambiguous_slash_dates_warn_without_flipping_us_january(self):
        txn = self.csv_file("iso.csv", ("member_id", "txn_date", "amount", "merchant"), [
            (f"P{i}", f"{2024 + k // 12}-{k % 12 + 1:02d}-{i % 27 + 1:02d}", 20, f"SHOP {i % 3}")
            for k in range(18) for i in range(80)])
        # Ambiguous member join dates (all <= 12, including US January dates 01/06, 01/12) stay MM/DD on automatic
        # with an explicit warning note naming the member file; explicit DD/MM imports them as Dec 1 / Jun 1.
        members = self.csv_file("join_dates.csv", ("Panelist ID", "Join Date", "Income"), [
            (f"P{i}", "01/12/2023" if i < 40 else "01/06/2023", "high" if i % 2 else "low")
            for i in range(80)])
        res = smfeeds.import_feed(txn, "MembersAuto", "V", "txn", members_path=members)
        self.assertIn("join_dates.csv: slash dates read as MM/DD/YYYY", " | ".join(res["report"]["notes"]))
        fid = res["feed"]["id"]
        dates = smfeeds._db().execute("SELECT DISTINCT first_seen FROM smf_members WHERE feed = ? ORDER BY 1", (fid,))
        self.assertEqual([r[0] for r in dates], ["2023-01-06", "2023-01-12"])
        res_dmy = smfeeds.import_feed(txn, "MembersDMY", "V", "txn", manifest={"date_format": "DD/MM/YYYY"},
                                      members_path=members)
        fid_dmy = res_dmy["feed"]["id"]
        dates_dmy = smfeeds._db().execute("SELECT DISTINCT first_seen FROM smf_members WHERE feed = ? ORDER BY 1",
                                          (fid_dmy,))
        self.assertEqual([r[0] for r in dates_dmy], ["2023-06-01", "2023-12-01"])
        result = smfeeds.h_observed({"feed": fid_dmy, "brand": "Shop 0", "period": "M", "breakout": "new_returning"})
        breakout = result["breakout"]
        new = next(g for g in breakout["groups"] if g["key"] == "new")
        self.assertEqual((new["metrics"]["customers"][0], breakout["excluded"]["customers"][0]), (13, 14))
        # Preview on a member file scans first_seen / last_seen for unambiguous dates (e.g. 13/12/2023 -> DD/MM/YYYY)
        dmy_mem = self.csv_file("dmy_mem.csv", ("Panelist ID", "Join Date", "Income"),
                                [("P0", "13/12/2023", "low"), ("P1", "01/06/2023", "high")])
        self.assertEqual(smfeeds.preview(dmy_mem)["date_format_guess"], "DD/MM/YYYY")
        self.assertIsNone(smfeeds.preview(members)["date_format_guess"])

    def test_member_file_last_seen_evidence_and_ambiguous_note(self):
        txn = self.csv_file("iso.csv", ("member_id", "txn_date", "amount", "merchant"),
                            [("m1", "2024-01-15", 20, "SHOP")])
        for name, first, last, order_note, expected in [
            ("member_exit.csv", "02/03/2023", "20/02/2024", "dates: DD/MM/YYYY", ("2023-03-02", "2024-02-20")),
            ("ambiguous.csv", "02/03/2023", "03/04/2024", "slash dates read as MM/DD/YYYY",
             ("2023-02-03", "2024-03-04")),
        ]:
            with self.subTest(name=name):
                members = self.csv_file(name, ("member_id", "first_seen", "last_seen"), [("m1", first, last)])
                res = smfeeds.import_feed(txn, name, "V", "txn", members_path=members)
                self.assertIn(f"{name}: {order_note}", " | ".join(res["report"]["notes"]))
                row = smfeeds._db().execute("SELECT first_seen, last_seen FROM smf_members WHERE feed = ?",
                                             (res["feed"]["id"],)).fetchone()
                self.assertEqual(tuple(row), expected)

    def test_member_file_conflicting_with_main_date_order_is_refused(self):
        txn = self.csv_file("txn.csv", ("member_id", "txn_date", "amount", "merchant"),
                            [("m1", "01/15/2024", 20, "SHOP")])
        members = self.csv_file("conflict.csv", ("member_id", "first_seen"), [("m1", "13/12/2023")])
        with self.assertRaisesRegex(ValueError, r"conflict.csv.*only valid as DD/MM/YYYY"):
            smfeeds.import_feed(txn, "Conflict", "V", "txn", members_path=members)
        self.assertEqual(smfeeds.list_feeds(), [])

    def test_small_batches_and_cancel_mid_import(self):
        path = self.csv_file("panel.csv", IMPORT_HEADER, IMPORT_ROWS)
        with mock.patch.object(smfeeds, "BATCH", 1), mock.patch.object(smfeeds, "COMMIT_ROWS", 2):
            self.check_report(smfeeds.import_feed(path, "Batched", "V", "txn", IMPORT_MAP))

            class Token:
                calls = 0

                def check(self):
                    Token.calls += 1
                    if Token.calls == 3:
                        raise admission.Cancelled("client went away")

            with mock.patch.object(admission, "current_token", lambda: Token()):
                with self.assertRaises(admission.Cancelled):
                    smfeeds.import_feed(path, "Cancelled", "V", "txn", IMPORT_MAP)
        self.assertEqual([f["name"] for f in smfeeds.list_feeds()], ["Batched"])     # the partial feed is gone
        self.assertEqual(smfeeds._db().execute("SELECT COUNT(*) FROM smf_transactions").fetchone()[0], 4)
        self.assertTrue(smfeeds._import_lock.acquire(blocking=False))                # and nothing stays locked
        smfeeds._import_lock.release()
        got = []

        def probe():                                    # the write lock is re-entrant: try it from another thread
            ok = smfeeds._write.acquire(blocking=False)
            got.append(ok)
            if ok:
                smfeeds._write.release()
        t = threading.Thread(target=probe)
        t.start()
        t.join()
        self.assertEqual(got, [True])

    def test_delete_while_importing(self):
        """The Feeds tab offers Delete on an 'importing' feed: the import stops at its next batch and drops what it
        wrote, and a delete just before it finalises rolls the finalising back. No row of the deleted feed stays in
        panel.sqlite (they used to stay there, invisible and impossible to delete)."""
        path = self.csv_file("panel.csv", IMPORT_HEADER, IMPORT_ROWS * 4)
        paused, resume, out = threading.Event(), threading.Event(), {}

        class Token:
            calls = 0

            def check(self):
                Token.calls += 1
                if Token.calls == 3:                    # mid-import: the main thread deletes the feed meanwhile
                    paused.set()
                    resume.wait(10)

        def run():
            try:
                smfeeds.import_feed(path, "Deleted", "V", "txn", IMPORT_MAP)
            except Exception as e:                      # checked below
                out["error"] = e

        with mock.patch.object(smfeeds, "BATCH", 2), mock.patch.object(smfeeds, "COMMIT_ROWS", 1), \
                mock.patch.object(admission, "current_token", lambda: Token()):
            t = threading.Thread(target=run)
            t.start()
            try:
                self.assertTrue(paused.wait(10))
                fid = smfeeds.list_feeds()[0]["id"]
                self.assertEqual(smfeeds.p_delete({}, str(fid))["deleted"], fid)
            finally:
                resume.set()
                t.join(10)
        self.assertFalse(t.is_alive())
        self.assertIsInstance(out.get("error"), ValueError)
        self.assertIn("deleted", str(out["error"]))
        finalize = smfeeds._finalize_txn

        def delete_first(feed_id, *args):
            smfeeds.delete_feed(feed_id)
            finalize(feed_id, *args)

        members = self.csv_file("members.csv", ("member_id", "first_seen", "last_seen"),
                                [("m9", "2023-06-01", "2024-01-31")])   # a member without a transaction
        with mock.patch.object(smfeeds, "_finalize_txn", delete_first):
            with self.assertRaisesRegex(ValueError, "deleted"):
                smfeeds.import_feed(path, "Deleted late", "V", "txn", IMPORT_MAP, members_path=members)
        for table in ("smf_feeds", "smf_transactions", "smf_members", "smf_brands"):
            self.assertEqual(smfeeds._db().execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], 0, table)
        self.assertEqual(smfeeds._loading, {})
        self.assertTrue(smfeeds._import_lock.acquire(blocking=False))
        smfeeds._import_lock.release()

    def test_paths_and_bad_requests(self):
        with self.assertRaises(ValueError):
            smfeeds.preview("https://example.com/panel.csv")
        with self.assertRaises(ValueError):
            smfeeds.preview("relative/panel.csv")
        with self.assertRaises(LookupError):
            smfeeds.preview(str(self.dir / "missing.csv"))
        path = self.csv_file("p.csv", IMPORT_HEADER, IMPORT_ROWS)
        with self.assertRaises(ValueError):          # amount not mapped
            smfeeds.import_feed(path, "x", None, "txn", {"panel_member_id": "member_id", "txn_date": "txn_date",
                                                         "merchant_raw": "merchant"})
        with self.assertRaises(ValueError):          # unknown column
            smfeeds.import_feed(path, "x", None, "txn", dict(IMPORT_MAP, amount="nope"))
        with self.assertRaises(ValueError):          # DEMO is reserved
            smfeeds.import_feed(path, "DEMO mine", None, "txn", IMPORT_MAP)
        bad = self.csv_file("bad.csv", IMPORT_HEADER, [IMPORT_ROWS[2]])
        with self.assertRaises(ValueError):          # no valid row: nothing is kept
            smfeeds.import_feed(bad, "empty", None, "txn", IMPORT_MAP)
        data = gzip.compress(("member_id,txn_date,amount,merchant\n" + "".join(
            f"m{i},2024-01-05,{i % 97 + 1},SHOP {i}\n" for i in range(20000))).encode())
        cut = self.dir / "cut.csv.gz"
        cut.write_bytes(data[:len(data) // 2])
        with self.assertRaisesRegex(ValueError, "truncated or damaged"):    # a cut download: 400, nothing kept
            smfeeds.import_feed(str(cut), "cut", None, "txn", {"panel_member_id": "member_id", "txn_date": "txn_date",
                                                                "amount": "amount", "merchant_raw": "merchant"})
        self.assertEqual(smfeeds.list_feeds(), [])

    def test_preview_suggests_a_map(self):
        path = self.csv_file("p.csv", IMPORT_HEADER, IMPORT_ROWS * 6)
        pv = smfeeds.p_preview({"path": path})
        self.assertEqual(pv["columns"], list(IMPORT_HEADER))
        self.assertEqual(len(pv["sample"]), smfeeds.PREVIEW_ROWS)
        self.assertEqual(pv["kind_guess"], "txn")
        self.assertEqual(pv["suggested"], IMPORT_MAP)
        semi = self.dir / "semi.csv"
        semi.write_text("period_type;period_start;entity_name;metric;value\nM;2024-01-01;Shop;sales;10\n",
                        encoding="utf-8")
        pv = smfeeds.preview(str(semi))
        self.assertEqual((pv["delimiter"], pv["kind_guess"]), (";", "agg"))
        self.assertEqual(pv["suggested"]["metric"], "metric")

    def test_day_first_slash_dates(self):
        """With Dates on automatic (no manifest.date_format) the file's dates tell the day / month order: a day above
        12, or monthly periods that all start on the 1st. A pt-BR monthly file used to become 12 January days a year
        with nothing rejected. When the first rows do not tell, the scan reads the date cells of the following rows
        until one does; when none tells (or the first rows hold no slash date, so the scan does not read on), a later
        date only valid as DD/MM/YYYY stops the import (400, nothing kept) instead of rows read in both orders."""
        g = smfeeds.guess_date_format
        self.assertEqual(g([("01/03/2024", True), ("01/04/2024", True)]), "DD/MM/YYYY")   # 1 March, 1 April
        self.assertEqual(g([("03/01/2024", True), ("04/01/2024", True)]), "MM/DD/YYYY")
        self.assertEqual(g([("05/04/2024", False), ("25/03/2024", False)]), "DD/MM/YYYY")
        self.assertEqual(g([("03/25/2024", False), ("45/03/2024", False)]), "MM/DD/YYYY")  # 45/03: no date at all
        for unclear in ([("05/04/2024", False)], [("01/01/2024", True)], [("2024-03-25", False)],
                        [("25/03/2024", False), ("03/25/2024", False)]):
            self.assertIsNone(g(unclear), unclear)
        header = ("period_type", "period_start", "entity_name", "metric", "value")
        months = [(y, m) for y in (2024, 2025) for m in range(1, 13)]
        path = self.csv_file("br_months.csv", header, [("M", f"01/{m:02d}/{y}", "Shop", "sales", str(1000 + 10 * i))
                                                       for i, (y, m) in enumerate(months)])
        self.assertEqual(smfeeds.preview(path)["date_format_guess"], "DD/MM/YYYY")
        res = smfeeds.import_feed(path, "BR months", "V", "agg", {c: c for c in header})
        self.assertTrue(any("DD/MM/YYYY" in n for n in res["report"]["notes"]))
        ob = smfeeds.h_observed({"feed": str(res["feed"]["id"]), "brand": "Shop", "period": "M"})
        self.assertEqual([p["label"] for p in ob["periods"]], [f"{y}-{m:02d}" for y, m in months])
        self.assertAlmostEqual(ob["yoy"]["sales"][12], 1120 / 1000 - 1)
        txn = self.import_rows([("a", "05/04/2024", "10", "Shop", "", "", ""),
                                ("b", "25/03/2024", "20", "Shop", "", "", "")], name="BR txn")
        self.assertEqual((txn["report"]["rejected"], txn["feed"]["first"], txn["feed"]["last"]),
                         (0, "2024-03-25", "2024-04-05"))
        late = [("a", "05/04/2024", "10", "Shop", "", "", ""), ("b", "06/04/2024", "10", "Shop", "", "", ""),
                ("c", "25/04/2024", "10", "Shop", "", "", "")]
        with mock.patch.object(smfeeds, "DATE_SCAN_ROWS", 2):
            res = self.import_rows(late, name="Late proof")     # the first 2 rows do not tell; line 4 does
        self.assertEqual((res["report"]["rejected"], res["feed"]["first"], res["feed"]["last"]),
                         (0, "2024-04-05", "2024-04-25"))
        self.assertIn("dates: DD/MM/YYYY (detected at line 4)", " | ".join(res["report"]["notes"]))
        iso_first = [("a", "2024-04-05", "10", "Shop", "", "", ""), ("b", "2024-04-06", "10", "Shop", "", "", ""),
                     ("c", "25/04/2024", "10", "Shop", "", "", "")]
        with mock.patch.object(smfeeds, "DATE_SCAN_ROWS", 2), self.assertRaisesRegex(ValueError, "DD/MM/YYYY"):
            self.import_rows(iso_first, name="Slash after ISO")
        self.assertEqual([f["name"] for f in smfeeds.list_feeds()], ["Late proof", "BR txn", "BR months"])

    def test_parsers(self):
        self.assertEqual(smfeeds.parse_date("2024-02-03T10:00:00"), "2024-02-03")
        self.assertEqual(smfeeds.parse_date("02/03/2024"), "2024-02-03")
        self.assertEqual(smfeeds.parse_date("02/03/2024", "DD/MM/YYYY"), "2024-03-02")
        self.assertEqual(smfeeds.parse_date("20240203"), "2024-02-03")
        self.assertEqual(smfeeds.parse_amount("(12.50)"), -12.5)
        self.assertEqual(smfeeds.parse_amount("$1,234.56"), 1234.56)
        self.assertEqual(smfeeds.parse_amount("1.234,56"), 1234.56)
        self.assertEqual(smfeeds.parse_amount("12,5"), 12.5)
        self.assertEqual(smfeeds.parse_amount("1,234"), 1234.0)
        for raw, brand in (("WAL-MART #3456 ROGERS AR", "Walmart"), ("SQ *JOES PIZZA", "Joes Pizza"),
                           ("NETFLIX.COM", "Netflix"), ("AMZN Mktp US*2K3L45", "Amazon"),
                           ("STARBUCKS STORE 12345 SEATTLE WA", "Starbucks"), ("MCDONALD'S F12345", "McDonald's"),
                           ("CORNER BAKERY CAFE", "Corner Bakery Cafe"), ("TRADER JOE S #552 QPS", "Trader Joe S"),
                           ("JOES DINER               SEATTLE      WA", "Joes Diner"),        # fixed-width columns
                           ("SQ *JOES PIZZA     NEW YORK     NY", "Joes Pizza"),
                           ("PADARIA SÃO JOÃO      SAO PAULO    BR", "Padaria São João")):
            self.assertEqual(smfeeds.normalise_merchant(raw), brand, raw)
        self.assertEqual(smfeeds.normalise_merchant("SHOP 123", {"Shop": "My Shop"}), "My Shop")
        self.assertEqual(smfeeds.norm_channel("Card Not Present"), "online")
        self.assertEqual(smfeeds.norm_channel("POS"), "in_store")
        self.assertEqual(smfeeds.norm_channel("kiosk"), "unknown")
        self.assertIsNone(smfeeds.norm_channel(""))

    def test_thousands_dot_with_decimal_comma_and_nan(self):
        """Decimal ',' (pt-BR): a dot only groups thousands, so '1.234' is 1234 (float() read it as 1.234). NaN (a 0/0
        written by Spark or pandas) and infinities are a rejected row, not a NULL that failed the whole import."""
        pa = smfeeds.parse_amount
        self.assertEqual([pa(s, ",") for s in ("1.234", "1.500", "56.789,50", "-1.234.567", "7")],
                         [1234.0, 1500.0, 56789.5, -1234567.0, 7.0])
        for bad, dec in (("12.34", ","), ("NaN", None), ("nan", ","), ("inf", None), ("-Infinity", None)):
            with self.assertRaises(ValueError, msg=bad):
                pa(bad, dec)
        res = self.import_rows([("a", "2024-01-05", "10", "Shop", "", "", ""),
                                ("b", "2024-01-06", "NaN", "Shop", "", "", ""),
                                ("c", "2024-01-07", "inf", "Shop", "", "", "")], name="NaN rows")
        self.assertEqual((res["report"]["inserted"], res["report"]["reasons"]), (1, {"bad_amount": 2}))
        header = ("period_type", "period_start", "entity_name", "sales", "transactions", "avg_ticket")
        path = self.csv_file("wide_br.csv", header, [("M", "2024-01-01", "Shop", "56.789,50", "1.234", ""),
                                                     ("M", "2024-02-01", "Shop", "0", "0", "NaN")])
        res = smfeeds.import_feed(path, "Wide BR", "V", "agg", {c: c for c in header}, {"decimal": ","})
        rep = res["report"]                              # the NaN cell only is left out: February keeps its sales
        self.assertEqual((rep["inserted"], rep["rejected"], rep["reasons"], rep["skipped"]),
                         (4, 0, {}, {"bad_value": 1}))
        m = smfeeds.h_observed({"feed": str(res["feed"]["id"]), "brand": "Shop", "period": "M"})["metrics"]
        self.assertEqual((m["sales"][0], m["transactions"][0], m["atv"][0]), (56789.5, 1234.0, 46.0207))
        self.assertEqual((m["sales"][1], m["transactions"][1], m["atv"][1]), (0.0, 0.0, None))

    def test_agg_feed(self):
        path = self.csv_file("agg.csv", ("period_type", "period_start", "entity_name", "metric", "value", "income"), [
            ("M", "2024-01-01", "Shop", "sales", "100", ""), ("M", "2024-01-01", "Shop", "transactions", "4", ""),
            ("M", "2025-01-01", "Shop", "sales", "150", ""), ("M", "2025-01-01", "Shop", "transactions", "5", ""),
            ("M", "2025-01-01", "Shop", "sales", "90", "low"), ("M", "2024-01-01", "Shop", "sales", "60", "low"),
            ("M", "2025-01-01", "Shop", "bogus", "1", "")])
        res = smfeeds.import_feed(path, "Agg", "V", "agg", {"period_type": "period_type",
                                                             "period_start": "period_start",
                                                             "entity_name": "entity_name", "metric": "metric",
                                                             "value": "value", "income_band": "income"})
        self.assertEqual(res["report"]["reasons"], {"unknown_metric": 1})
        ob = smfeeds.h_observed({"feed": str(res["feed"]["id"]), "brand": "Shop", "period": "M",
                                 "breakout": "income_band"})
        self.assertEqual(ob["metrics"]["sales"][0], 100.0)
        self.assertEqual(ob["metrics"]["sales"][-1], 150.0)
        self.assertEqual(ob["metrics"]["atv"][-1], 30.0)
        self.assertAlmostEqual(ob["yoy"]["sales"][-1], 0.5)
        self.assertEqual(ob["breakout"]["groups"][0]["key"], "low")
        self.assertAlmostEqual(ob["breakout"]["groups"][0]["yoy"]["sales"][-1], 0.5)
        with self.assertRaises(ValueError):
            smfeeds.h_observed({"feed": str(res["feed"]["id"]), "breakout": "new_returning"})

    def test_agg_feed_with_period_end_only(self):
        """A "week ending" file: the start is derived from the end and the period type, and the report says so."""
        path = self.csv_file("agg_end.csv", ("week_ending", "brand", "sales"), [
            ("2025-03-08", "Shop", "70"), ("2025-03-15", "Shop", "77"), ("bad", "Shop", "1")])
        res = smfeeds.import_feed(path, "Agg end", "V", "agg", {"period_end": "week_ending", "entity_name": "brand",
                                                                "sales": "sales"}, {"period_type": "W"})
        self.assertEqual((res["report"]["inserted"], res["report"]["reasons"]), (2, {"bad_date": 1}))
        self.assertTrue(any("period_start" in n for n in res["report"]["notes"]))
        rows = smfeeds._db().execute("SELECT period_start, period_end FROM smf_aggregates WHERE feed = ? "
                                     "ORDER BY period_start", (res["feed"]["id"],)).fetchall()
        self.assertEqual([tuple(r) for r in rows], [("2025-03-02", "2025-03-08"), ("2025-03-09", "2025-03-15")])
        with self.assertRaises(ValueError) as cm:  # neither date column: the message names both
            smfeeds.import_feed(path, "Agg none", "V", "agg", {"entity_name": "brand", "sales": "sales"},
                                {"period_type": "W"})
        self.assertIn("period_start | period_end", str(cm.exception))

    def test_start_from_end(self):
        f = smfeeds.start_from_end
        self.assertEqual([f("2025-03-31", "Q"), f("2025-06-30", "Q"), f("2025-06-28", "Q"), f("2026-01-31", "Q")],
                         ["2025-01-01", "2025-04-01", "2025-03-29", "2025-11-01"])
        self.assertEqual([f("2025-03-08", "W"), f("2025-02-28", "M"), f("2025-02-28", "D")],
                         ["2025-03-02", "2025-02-01", "2025-02-28"])
        with self.assertRaises(ValueError):
            f("2025-02-28", "X")

    def test_vendor_periods_go_where_most_of_their_days_are(self):
        """A vendor row goes to the app period of its middle day: a week ending Saturday is the week ending the next
        Sunday (not the one 6 days earlier), a 13-week fiscal quarter ending 2024-06-29 is 2024 Q2 (not Q1), and no
        empty period is added at the end; Observed and Cohorts agree with ALTD, which uses the rows' own dates."""
        e = smfeeds.end_from_start
        self.assertEqual([e("2025-03-02", "W"), e("2024-02-01", "M"), e("2024-01-01", "Q"), e("2024-03-30", "Q")],
                         ["2025-03-08", "2024-02-29", "2024-03-31", "2024-06-29"])
        weeks = self.csv_file("weeks.csv", ("week_ending", "brand", "sales"),
                              [("2025-03-08", "Shop", "70"), ("2025-03-15", "Shop", "77")])
        res = smfeeds.import_feed(weeks, "Weeks", "V", "agg", {"period_end": "week_ending", "entity_name": "brand",
                                                               "sales": "sales"}, {"period_type": "W"})
        w = smfeeds.h_observed({"feed": str(res["feed"]["id"]), "brand": "Shop", "period": "W"})
        self.assertEqual([(p["end"], v) for p, v in zip(w["periods"], w["metrics"]["sales"])],
                         [("2025-03-09", 70.0), ("2025-03-16", 77.0)])
        fiscal = self.csv_file("fiscal.csv", ("quarter_ending", "brand", "sales", "income"), [
            ("2024-06-29", "Shop", "100", ""), ("2024-09-28", "Shop", "110", ""), ("2025-06-28", "Shop", "120", ""),
            ("2024-06-29", "Shop", "40", "low"), ("2025-06-28", "Shop", "50", "low")])
        res = smfeeds.import_feed(fiscal, "Fiscal", "V", "agg", {"period_end": "quarter_ending", "entity_name": "brand",
                                                                 "sales": "sales", "income_band": "income"},
                                  {"period_type": "Q"})
        q = {"feed": str(res["feed"]["id"]), "brand": "Shop", "period": "Q"}
        ob = smfeeds.h_observed(q)
        labels = ["2024 Q2", "2024 Q3", "2024 Q4", "2025 Q1", "2025 Q2"]
        self.assertEqual([p["label"] for p in ob["periods"]], labels)
        self.assertEqual(ob["metrics"]["sales"], [100.0, 110.0, None, None, 120.0])
        self.assertAlmostEqual(ob["yoy"]["sales"][-1], 0.2)
        co = smfeeds.h_cohorts(q)
        self.assertEqual([p["label"] for p in co["periods"]], labels)
        self.assertEqual([(s["cohort"], s["sales"]) for s in co["series"]], [("low", [40.0, None, None, None, 50.0])])

    def test_cohorts_read_the_band_rows_not_cross_tabs(self):
        """A vendor cube with income-band rows plus income x channel rows: Cohorts reads the band's own rows, like
        Observed's income breakout (it used to keep whichever cross-tab row of the period came last)."""
        header = ("period_type", "period_start", "entity_name", "metric", "value", "income", "channel")
        rows = []
        for start, low, online, store in (("2024-01-01", "400", "100", "300"), ("2025-01-01", "500", "250", "250")):
            rows += [("Q", start, "Shop", "sales", "1000", "", ""), ("Q", start, "Shop", "sales", low, "low", ""),
                     ("Q", start, "Shop", "sales", online, "low", "online"),
                     ("Q", start, "Shop", "sales", store, "low", "in store")]
        path = self.csv_file("cube.csv", header, rows)
        res = smfeeds.import_feed(path, "Cube", "V", "agg", {
            "period_type": "period_type", "period_start": "period_start", "entity_name": "entity_name",
            "metric": "metric", "value": "value", "income_band": "income", "channel": "channel"})
        q = {"feed": str(res["feed"]["id"]), "brand": "Shop", "period": "Q"}
        co = smfeeds.h_cohorts(q)
        series = co["series"]
        self.assertEqual([(s["cohort"], s["sales"]) for s in series], [("low", [400.0, None, None, None, 500.0])])
        # an aggregates feed divides nothing by members: its own cohort note, never the per-member one
        self.assertIn(smfeeds.NOTE_COHORTS_AGG, co["notes"])
        self.assertNotIn(smfeeds.NOTE_COHORTS, co["notes"])
        self.assertAlmostEqual(series[0]["yoy"][-1], 0.25)
        groups = smfeeds.h_observed(dict(q, breakout="income_band"))["breakout"]["groups"]
        self.assertEqual([(g["key"], g["metrics"]["sales"]) for g in groups], [("low", series[0]["sales"])])

    def test_total_markers_in_dimension_columns(self):
        """'All' / 'Total' / '(all)' in a dimension column mark the total row: Observed totals, a channel breakout
        without an 'unknown' group holding the totals, the brand's sales and ALTD's feed metric all read it, and the
        report says so (the total rows used to be stored as a group named 'All')."""
        header = ("period_type", "period_start", "entity_name", "ticker", "metric", "value", "channel", "income")
        rows = []
        for start, total, online, store in (("2024-01-01", "100", "30", "70"), ("2024-02-01", "120", "40", "80")):
            rows += [("M", start, "Shop", "SHP", "sales", total, "All", "Total"),
                     ("M", start, "Shop", "SHP", "sales", online, "Online", "All"),
                     ("M", start, "Shop", "SHP", "sales", store, "In-Store", "(all)")]
        path = self.csv_file("cube_all.csv", header, rows)
        res = smfeeds.import_feed(path, "Cube all", "V", "agg", {
            "period_type": "period_type", "period_start": "period_start", "entity_name": "entity_name",
            "ticker": "ticker", "metric": "metric", "value": "value", "channel": "channel", "income_band": "income"})
        self.assertTrue(any("'All'" in n and "'Total'" in n for n in res["report"]["notes"]), res["report"]["notes"])
        q = {"feed": str(res["feed"]["id"]), "brand": "Shop", "period": "M"}
        ob = smfeeds.h_observed(dict(q, breakout="channel"))
        self.assertEqual(ob["metrics"]["sales"], [100.0, 120.0])
        self.assertEqual({g["key"]: g["metrics"]["sales"] for g in ob["breakout"]["groups"]},
                         {"online": [30.0, 40.0], "in_store": [70.0, 80.0]})
        self.assertEqual([(b["brand"], b["sales"]) for b in smfeeds.h_brands({"feed": q["feed"]})["brands"]],
                         [("Shop", 220.0)])
        self.assertEqual(secondmeasure.feed_metrics_for("SHP.US"), ["feed_sales"])

    def test_main_currency_only_and_tickers_cut_at_the_dot(self):
        header = ("member_id", "txn_date", "amount", "merchant_brand", "currency", "ticker")
        rows = [("A", "2024-01-05", "10", "Shop", "USD", "shp.n"), ("B", "2024-01-06", "20", "Shop", "USD", "SHP.N"),
                ("A", "2024-01-07", "99", "Shop", "CAD", "SHP.N"), ("B", "2024-01-08", "5", "Mall", "USD", "")]
        cmap = {"panel_member_id": "member_id", "txn_date": "txn_date", "amount": "amount",
                "merchant_brand": "merchant_brand", "currency": "currency", "ticker": "ticker"}
        res = self.import_rows(rows, header=header, name="Two currencies", column_map=cmap,
                               manifest={"brand_tickers": {"Mall": "mll.us"}})
        feed = res["feed"]
        self.assertEqual(feed["currency"], "USD")                   # the currency most rows carry
        self.assertTrue(any("1 rows in other currencies" in n for n in res["report"]["notes"]))
        self.assertEqual({b["brand"]: b["ticker"] for b in feed["brands"]}, {"Shop": "SHP", "Mall": "MLL"})
        q = {"feed": str(feed["id"]), "brand": "Shop", "period": "M"}
        self.assertEqual([(b["brand"], b["rows"], b["sales"]) for b in smfeeds.h_brands(q)["brands"]],
                         [("Shop", 3, 30.0), ("Mall", 1, 5.0)])
        ob = smfeeds.h_observed(q)
        self.assertEqual((ob["currency"], ob["metrics"]["sales"][0], ob["metrics"]["transactions"][0]),
                         ("USD", 30.0, 2))                         # the CAD row is stored but not added
        nr = smfeeds.h_observed(dict(q, breakout="new_returning"))
        self.assertEqual(nr["breakout"]["excluded"]["sales"][0], 30.0)
        co = smfeeds.h_cohorts(q)
        self.assertEqual([(s["cohort"], s["sales"][0]) for s in co["series"]], [("unknown", 30.0)])
        got = secondmeasure.metric_by_periods("SHP.US", "feed_sales", [
            {"label": "Jan", "start": "2024-01-01", "end": "2024-01-31"}])
        self.assertEqual(got[0]["raw"], 30.0)
        self.assertEqual(smfeeds.norm_ticker(" wmt us equity"), "WMT")
        self.assertEqual(smfeeds.norm_ticker(None), "")
        agg = self.csv_file("agg_t.csv", ("period_type", "period_start", "entity_name", "metric", "value", "ticker"),
                            [("M", "2024-01-01", "Shop", "sales", "100", "shp.n")])
        res = smfeeds.import_feed(agg, "Agg ticker", "V", "agg", {
            "period_type": "period_type", "period_start": "period_start", "entity_name": "entity_name",
            "metric": "metric", "value": "value", "ticker": "ticker"})
        self.assertEqual(smfeeds.brands_with_ticker(res["feed"]["id"], "SHP"), ["Shop"])

    def test_month_starts_past_the_first_rows(self):
        """A pt-BR monthly cube sorted by period whose first month fills more than DATE_SCAN_ROWS rows: every start in
        them is '01/01/2024', which reads either way. The scan goes on through the date cells of the following rows
        until one tells (line 63 here: '01/02/2024' starts a month only as DD/MM), so the months stay months; they
        became January 1-12 of each year with nothing rejected (2024 Q2 empty in ALTD). An import whose dates still do
        not tell when such a month start comes (its first rows hold ISO dates only) stops there, nothing kept."""
        header = ("period_type", "period_start", "entity_name", "ticker", "metric", "value")
        months = [(y, m) for y in (2024, 2025) for m in range(1, 13)]
        rows = []
        for i, (y, m) in enumerate(months):
            rows.append(("M", f"01/{m:02d}/{y}", "Loja", "LOJA3", "sales", str(1000 + 10 * i)))
            if i == 0:
                rows += [("M", "01/01/2024", f"Merchant {k:02d}", "", "sales", str(k + 1)) for k in range(60)]
        path = self.csv_file("cubo.csv", header, rows)
        self.assertIsNone(smfeeds.preview(path)["date_format_guess"])          # its first PREVIEW_ROWS rows do not tell
        with mock.patch.object(smfeeds, "DATE_SCAN_ROWS", 5):
            res = smfeeds.import_feed(path, "Cubo BR", "V", "agg", {c: c for c in header}, {"currency": "BRL"})
        rep = res["report"]
        self.assertEqual((rep["inserted"], rep["rejected"], res["feed"]["first"], res["feed"]["last"]),
                         (84, 0, "2024-01-01", "2025-12-31"))
        self.assertIn("dates: DD/MM/YYYY (detected at line 63)", " | ".join(rep["notes"]))
        ob = smfeeds.h_observed({"feed": str(res["feed"]["id"]), "brand": "Loja", "period": "M"})
        self.assertEqual([p["label"] for p in ob["periods"]], [f"{y}-{m:02d}" for y, m in months])
        q2 = secondmeasure.metric_by_periods("LOJA3", "feed_sales", [{"start": "2024-04-01", "end": "2024-06-30"}])[0]
        self.assertEqual((q2["value"], q2["coverage"]), (3120.0, 1.0))
        guard = smfeeds._day_first_guard(None)
        readings = "2024-03-01 as DD/MM/YYYY or 2024-01-03 as MM/DD/YYYY"
        with self.assertRaisesRegex(ValueError, readings):
            guard("01/03/2024", True)
        for text, month_start in (("01/03/2024", False), ("01/01/2024", True), ("03/01/2024", True)):
            guard(text, month_start)                # a plain date, the 1st of January, March 1st as MM/DD: no proof
        smfeeds._day_first_guard("MM/DD/YYYY")("01/03/2024", True)      # a format chosen: nothing to check
        iso_first = self.csv_file("iso_first.csv", header, [("M", "2024-01-01", "Loja", "", "sales", "1"),
                                                            ("M", "2024-02-01", "Loja", "", "sales", "2"),
                                                            ("M", "01/03/2024", "Loja", "", "sales", "3")])
        with mock.patch.object(smfeeds, "DATE_SCAN_ROWS", 2), self.assertRaisesRegex(ValueError, readings):
            smfeeds.import_feed(iso_first, "ISO first", "V", "agg", {c: c for c in header})
        self.assertEqual([f["name"] for f in smfeeds.list_feeds()], ["Cubo BR"])

    def test_us_fiscal_quarter_starts_on_automatic(self):
        header = ("period_type", "period_start", "entity_name", "sales")
        starts = ["01/02/2022", "04/03/2022", "07/03/2022", "10/02/2022",
                  "01/01/2023", "04/02/2023", "07/02/2023", "10/01/2023"]
        path = self.csv_file("fiscal.csv", header, [("Q", s, "Shop", 100) for s in starts])
        res = smfeeds.import_feed(path, "US fiscal quarters", "V", "agg")
        self.assertEqual((res["report"]["inserted"], res["report"]["rejected"]), (8, 0))
        rows = smfeeds._db().execute("SELECT period_start FROM smf_aggregates ORDER BY rowid")
        self.assertEqual([r[0] for r in rows], ["2022-01-02", "2022-04-03", "2022-07-03", "2022-10-02",
                                               "2023-01-01", "2023-04-02", "2023-07-02", "2023-10-01"])

    def test_decimal_separator_on_automatic(self):
        """Decimal on automatic (no manifest.decimal) is read from the number cells of the first rows, like the dates: a
        pt-BR wide file with '56.789,50' gets ',' and its '1.234' transactions are 1234 (they were 1.234, and ATV
        46,020.66 instead of 46.02). The preview shows it (decimal_guess), the manifest keeps it, the report says so;
        cells that read either way only bring a warning."""
        dm = smfeeds.decimal_mark
        self.assertEqual([dm(s) for s in ("1.234,56", "12,34", "(1.234,56)", "R$ 1.234,56", "-0,5", "1.234.567",
                                          "0,125")], [","] * 7)
        self.assertEqual([dm(s) for s in ("1,234.56", "12.34", "$1,234.56", "1,234,567", ".5", "0.125")], ["."] * 6)
        self.assertEqual([dm(s) for s in ("1.234", "1,234", "1234", "", "NaN", "#DIV/0!")], [None] * 6)
        g = smfeeds.guess_decimal
        self.assertEqual((g(["1.234", "12,5"]), g(["7", "1,234.5"]), g(["12.5", "12,5"]), g(["1.234"])),
                         (",", ".", None, None))
        header = ("period_type", "period_start", "entity_name", "sales", "transactions", "customers")
        path = self.csv_file("wide_br_auto.csv", header, [("M", "2024-01-01", "Loja", "56.789,50", "1.234", "1.150"),
                                                          ("M", "2025-01-01", "Loja", "61.000,00", "1.300", "1.180")])
        self.assertEqual(smfeeds.p_preview({"path": path})["decimal_guess"], ",")
        res = smfeeds.import_feed(path, "Wide BR auto", "V", "agg", {c: c for c in header})
        self.assertEqual(res["report"]["rejected"], 0)
        self.assertIn("decimal: ',' (detected in the first rows)", " | ".join(res["report"]["notes"]))
        self.assertEqual(smfeeds.get_feed(res["feed"]["id"])["manifest_data"]["decimal"], ",")
        m = smfeeds.h_observed({"feed": str(res["feed"]["id"]), "brand": "Loja", "period": "M"})["metrics"]
        self.assertEqual((m["sales"][0], m["transactions"][0], m["customers"][0], m["atv"][0], m["spc"][0]),
                         (56789.5, 1234.0, 1150.0, 46.0207, 49.3822))
        either = self.csv_file("wide_either.csv", header, [("M", "2024-01-01", "Loja", "1.500", "1.234", "")])
        self.assertIsNone(smfeeds.preview(either)["decimal_guess"])
        res = smfeeds.import_feed(either, "Either way", "V", "agg", {c: c for c in header})
        self.assertIn("numbers such as '1.500' read with a decimal point", " | ".join(res["report"]["notes"]))
        self.assertNotIn("decimal", smfeeds.get_feed(res["feed"]["id"])["manifest_data"])

    def test_wide_row_keeps_its_readable_metrics(self):
        """A wide vendor row with one undefined cell (NaN, #DIV/0!, NA: a first month's retention) keeps its other
        metrics; the cells left out are counted in the report ("skipped", with example lines) and a note. A row is
        rejected (bad_value) only when none of its metrics reads. The whole row used to go: Q1 sales 520 at 32 %
        coverage instead of 1560 at 100 %."""
        header = ("period_type", "period_start", "brand", "ticker", "sales", "transactions", "customers", "retention")
        path = self.csv_file("wide_ret.csv", header, [
            ("M", "2024-01-01", "Shop", "SHP", "500.0", "20", "10", "NaN"),
            ("M", "2024-02-01", "Shop", "SHP", "520.0", "21", "10", "0.8"),
            ("M", "2024-03-01", "Shop", "SHP", "540.0", "22", "11", "#DIV/0!"),
            ("M", "2024-04-01", "Shop", "SHP", "560.0", "23", "11", "NA"),
            ("M", "2024-05-01", "Shop", "SHP", "NaN", "", "n/a", "")])
        res = smfeeds.import_feed(path, "Wide retention", "V", "agg", {
            "period_type": "period_type", "period_start": "period_start", "entity_name": "brand", "ticker": "ticker",
            "sales": "sales", "transactions": "transactions", "customers": "customers", "retention": "retention"})
        rep = res["report"]
        self.assertEqual((rep["read"], rep["inserted"], rep["rejected"], rep["reasons"], rep["examples"]),
                         (5, 13, 1, {"bad_value": 1}, {"bad_value": [6]}))
        self.assertEqual((rep["skipped"], rep["skipped_examples"]), ({"bad_value": 3}, {"bad_value": [2, 4, 5]}))
        self.assertIn("3 unreadable metric cells left out (bad_value; e.g. lines 2, 4, 5)", " | ".join(rep["notes"]))
        ob = smfeeds.h_observed({"feed": str(res["feed"]["id"]), "brand": "Shop", "period": "M"})
        self.assertEqual(ob["metrics"]["sales"], [500.0, 520.0, 540.0, 560.0])
        self.assertEqual(ob["metrics"]["customers"], [10.0, 10.0, 11.0, 11.0])
        q1 = secondmeasure.metric_by_periods("SHP", "feed_sales", [{"start": "2024-01-01", "end": "2024-03-31"}])[0]
        self.assertEqual((q1["value"], q1["coverage"]), (1560.0, 1.0))

    def test_rows_without_an_end_last_one_vendor_period(self):
        """A vendor row without period_end lasts one vendor period (end_from_start, as Observed, Cohorts and ALTD read
        it): a monthly file through December 2025 ends on 2025-12-31 for the feed, its brand and the report (it ended
        on 2025-12-01, the last start), a quarterly one on the last day of its last quarter."""
        header = ("period_type", "period_start", "entity_name", "metric", "value")
        cmap = {c: c for c in header}
        months = self.csv_file("months.csv", header, [("M", f"{y}-{m:02d}-01", "Shop", "sales", "10")
                                                      for y in (2024, 2025) for m in range(1, 13)])
        res = smfeeds.import_feed(months, "Months", "V", "agg", cmap)
        self.assertEqual((res["feed"]["first"], res["feed"]["last"], res["report"]["first"], res["report"]["last"]),
                         ("2024-01-01", "2025-12-31", "2024-01-01", "2025-12-31"))
        brand = smfeeds.h_brands({"feed": str(res["feed"]["id"])})["brands"][0]
        self.assertEqual((brand["first"], brand["last"]), ("2024-01-01", "2025-12-31"))
        quarters = self.csv_file("quarters.csv", header + ("period_end",), [
            ("Q", f"{y}-{m:02d}-01", "Shop", "sales", "10", "") for y in (2023, 2024, 2025, 2026) for m in (1, 4, 7, 10)
            if (y, m) <= (2026, 7)] + [("Q", "2024-01-01", "Mall", "sales", "5", "2024-03-31")])
        res = smfeeds.import_feed(quarters, "Quarters", "V", "agg", dict(cmap, period_end="period_end"))
        self.assertEqual((res["feed"]["first"], res["feed"]["last"]), ("2023-01-01", "2026-09-30"))
        self.assertEqual({b["brand"]: (b["first"], b["last"]) for b in smfeeds.h_brands(
            {"feed": str(res["feed"]["id"])})["brands"]}, {"Shop": ("2023-01-01", "2026-09-30"),
                                                           "Mall": ("2024-01-01", "2024-03-31")})

    def test_grand_total_and_subtotals(self):
        """An Excel pivot's 'Grand Total' (any case) marks the total row like 'All' / 'Total'; it was a channel named
        'Grand Total', so the month had no total and an 'unknown' channel of 100. A subtotal such as 'Online Total'
        stays a group of its own: only the vendor knows what it adds up."""
        totals: set = set()
        dv = smfeeds._dim_value
        self.assertEqual([dv(s, totals) for s in ("Grand Total", "GRAND TOTAL", "grand_total", "Online Total", "Low")],
                         [None, None, None, "Online Total", "Low"])
        self.assertEqual(totals, {"Grand Total", "GRAND TOTAL", "grand_total"})
        header = ("period_type", "period_start", "entity_name", "metric", "value", "channel")
        path = self.csv_file("grand.csv", header, [("M", "2024-01-01", "Shop", "sales", "100", "Grand Total"),
                                                   ("M", "2024-01-01", "Shop", "sales", "30", "Online"),
                                                   ("M", "2024-01-01", "Shop", "sales", "70", "In-Store")])
        res = smfeeds.import_feed(path, "Grand total", "V", "agg", {c: c for c in header})
        self.assertIn("'Grand Total' in the dimension columns = total", " | ".join(res["report"]["notes"]))
        ob = smfeeds.h_observed({"feed": str(res["feed"]["id"]), "brand": "Shop", "period": "M", "breakout": "channel"})
        self.assertEqual(ob["metrics"]["sales"], [100.0])
        self.assertEqual({g["key"]: g["metrics"]["sales"] for g in ob["breakout"]["groups"]},
                         {"online": [30.0], "in_store": [70.0]})

    def test_period_types_and_cohorts_of_an_absent_period(self):
        """Every aggregates feed lists the period types of its rows (D, W, M, Q order; null for a transaction feed), and
        Cohorts asked for a period the vendor rows do not come in refuses it as Observed does (they answered no period
        and no series, which read as too little history)."""
        weeks = self.csv_file("weeks_inc.csv", ("week_ending", "brand", "sales", "income"), [
            ("2025-03-08", "Shop", "70", ""), ("2025-03-08", "Shop", "30", "low"),
            ("2025-03-15", "Shop", "77", ""), ("2025-03-15", "Shop", "33", "low")])
        res = smfeeds.import_feed(weeks, "Weeks", "V", "agg", {"period_end": "week_ending", "entity_name": "brand",
                                                               "sales": "sales", "income_band": "income"},
                                  {"period_type": "W"})
        self.assertEqual(res["feed"]["period_types"], ["W"])
        q = {"feed": str(res["feed"]["id"]), "brand": "Shop"}
        for period in ("M", "Q"):
            with self.assertRaisesRegex(ValueError, r"this brand's rows come in \['W'\]: choose one of them"):
                smfeeds.h_cohorts(dict(q, period=period))
        co = smfeeds.h_cohorts(dict(q, period="W"))
        self.assertEqual([(s["cohort"], s["sales"]) for s in co["series"]], [("low", [30.0, 33.0])])
        header = ("period_type", "period_start", "entity_name", "metric", "value")
        mixed = self.csv_file("mixed.csv", header, [("Q", "2024-01-01", "Shop", "sales", "300"),
                                                    ("D", "2024-01-01", "Shop", "sales", "3"),
                                                    ("W", "2024-01-01", "Shop", "sales", "21")])
        res = smfeeds.import_feed(mixed, "Mixed", "V", "agg", {c: c for c in header})
        co = smfeeds.h_cohorts({"feed": str(res["feed"]["id"]), "brand": "Shop", "period": "M"})
        self.assertEqual((co["periods"], co["series"]), ([], []))   # daily rows exist, with no cohort breakdown
        self.import_rows(PANEL, name="Txn")
        self.assertEqual({f["name"]: f["period_types"] for f in smfeeds.h_feeds({})["feeds"]},
                         {"Weeks": ["W"], "Mixed": ["D", "W", "Q"], "Txn": None})


    def test_period_types_are_listed_per_brand(self):
        header = ("period_type", "period_start", "entity_name", "sales")
        rows = [("M", "2024-01-01", "Alpha", 10), ("D", "2024-01-01", "Beta", 5),
                ("W", "2024-01-01", "Alpha", 15), ("Q", "2024-01-01", "Alpha", 20)]
        path = self.csv_file("types.csv", header, rows)
        agg = smfeeds.import_feed(path, "Types", "V", "agg")["feed"]
        txn = self.import_rows(PANEL, name="Txn")["feed"]
        listed = {f["id"]: f for f in smfeeds.h_feeds({})["feeds"]}
        self.assertEqual(listed[agg["id"]]["period_types"], ["D", "W", "M", "Q"])
        for f, expected in ((agg, {"Alpha": ["W", "M", "Q"], "Beta": ["D"]}),
                            (txn, {"Shop": None, "Other": None})):
            for brands in (f["brands"], listed[f["id"]]["brands"], smfeeds.h_brands({"feed": f["id"]})["brands"]):
                self.assertEqual({b["brand"]: b["period_types"] for b in brands}, expected)

    def test_unsupported_period_message_lists_brand_types_only(self):
        header = ("period_type", "period_start", "entity_name", "sales")
        path = self.csv_file("brand_periods.csv", header, [
            ("M", "2024-02-01", "Shop", 40), ("W", "2024-01-01", "Other", 10)])
        feed = smfeeds.import_feed(path, "Brand periods", "V", "agg")["feed"]
        for route in (smfeeds.h_observed, smfeeds.h_cohorts):
            with self.assertRaisesRegex(ValueError, r"as linhas desta marca vêm em \['M'\]: escolha um deles / "
                                                    r"this brand's rows come in \['M'\]: choose one of them"):
                route({"feed": feed["id"], "brand": "Shop", "period": "W"})

    def test_observed_daily_rollups_use_the_brands_daily_bounds(self):
        header = ("period_type", "period_start", "entity_name", "sales", "transactions")
        start, end = date(2024, 1, 2), date(2025, 12, 15)
        days = [("D", (start + timedelta(days=n)).isoformat(), "Shop", 100, 5)
                for n in range((end - start).days + 1)]
        for coarse, periods in (("Q", ("W", "M")), ("M", ("Q",))):
            path = self.csv_file(f"daily_and_{coarse}.csv", header, days + [
                (coarse, "2025-12-01" if coarse == "M" else "2025-10-01", "Shop", 900, ""),
                (coarse, "2024-01-01", "Other", 900, "")])
            feed = smfeeds.import_feed(path, f"Daily and {coarse}", "V", "agg")["feed"]
            self.assertEqual((feed["first"], feed["last"]), ("2024-01-01", "2025-12-31"))
            for period in periods:
                with self.subTest(period=period):
                    result = smfeeds.h_observed({"feed": feed["id"], "brand": "Shop", "period": period})
                    self.assertTrue(result["periods"][0]["partial"])
                    self.assertTrue(result["periods"][-1]["partial"])
                    self.assertIsNone(result["yoy"]["sales"][-1])
                    sales = {"W": 100, "M": 1500, "Q": 7600}[period]
                    self.assertEqual((result["metrics"]["sales"][-1], result["metrics"]["transactions"][-1]),
                                     (sales, sales / 20))

    def test_cohorts_sum_daily_band_sales_when_vendor_period_is_absent(self):
        header = ("period_type", "period_start", "entity_name", "sales", "income_band", "channel", "panel_normalized")
        start, end = date(2024, 1, 1), date(2025, 12, 15)
        days = [("D", (start + timedelta(days=n)).isoformat(), "Shop", 10, "low", "", "true")
                for n in range((end - start).days + 1)]
        path = self.csv_file("daily_bands.csv", header, days + [
            ("D", "2025-12-30", "Shop", 999, "low", "online", "true"),
            ("Q", "2025-10-01", "Other", 100, "low", "", "")])
        feed = smfeeds.import_feed(path, "Daily bands", "V", "agg")["feed"]
        for period, sales in (("W", 10), ("M", 150), ("Q", 760)):
            with self.subTest(period=period):
                result = smfeeds.h_cohorts({"feed": feed["id"], "brand": "Shop", "period": period})
                self.assertEqual(result["source_period"], "D")
                self.assertTrue(result["periods"][-1]["partial"])
                band, = result["series"]
                self.assertEqual((band["cohort"], band["sales"][-1], band["sales_norm"][-1], band["yoy"][-1]),
                                 ("low", sales, sales, None))

    def test_uneven_daily_band_coverage_marks_only_truncated_series_partial(self):
        """vf3-ui: a complete high-income band through Jan 31 must not mask a truncated total or low-income band
        stopping on Jan 14."""
        header = ("period_type", "period_start", "entity_name", "sales", "income_band")
        rows = []
        for year in (2024, 2025):
            for day in range(1, 32):
                d = f"{year}-01-{day:02d}"
                rows.append(("D", d, "Shop", 10, "high"))
                if year == 2024 or day <= 14:
                    rows.append(("D", d, "Shop", 10, "low"))
                    rows.append(("D", d, "Shop", 20, ""))
        feed = smfeeds.import_feed(self.csv_file("uneven.csv", header, rows), "Uneven", "V", "agg")["feed"]
        obs = smfeeds.h_observed({"feed": feed["id"], "brand": "Shop", "period": "M", "breakout": "income_band"})
        self.assertTrue(obs["periods"][-1]["partial"])
        self.assertIsNone(obs["yoy"]["sales"][-1])
        by_g = {g["key"]: g for g in obs["breakout"]["groups"]}
        self.assertIsNone(by_g["low"]["yoy"]["sales"][-1])
        self.assertEqual(by_g["high"]["yoy"]["sales"][-1], 0.0)
        coh = smfeeds.h_cohorts({"feed": feed["id"], "brand": "Shop", "period": "M"})
        self.assertEqual(coh["source_period"], "D")
        self.assertTrue(coh["periods"][-1]["partial"])
        by_c = {s["cohort"]: s for s in coh["series"]}
        self.assertIsNone(by_c["low"]["yoy"][-1])
        self.assertEqual(by_c["high"]["yoy"][-1], 0.0)

    def test_daily_fallback_for_missing_flow_metrics_and_cohorts(self):
        """vf3-smf-2: Observed M sums daily sales when M has only customers total; Cohorts Q sums daily band rows
        when Q has only totals."""
        header = ("period_type", "period_start", "entity_name", "metric", "value", "income_band")
        rows = [
            ("M", "2024-01-01", "Shop", "customers", 50, ""),
            ("M", "2025-01-01", "Shop", "customers", 60, ""),
            ("D", "2024-01-01", "Shop", "sales", 100, ""),
            ("D", "2024-01-31", "Shop", "sales", 100, ""),
            ("D", "2025-01-01", "Shop", "sales", 150, ""),
            ("D", "2025-01-31", "Shop", "sales", 150, ""),
            ("Q", "2024-01-01", "Shop", "sales", 200, ""),
            ("D", "2024-01-01", "Shop", "sales", 40, "low"),
            ("D", "2024-03-31", "Shop", "sales", 60, "low"),
        ]
        feed = smfeeds.import_feed(self.csv_file("mixed_metrics.csv", header, rows), "MixM", "V", "agg")["feed"]
        obs = smfeeds.h_observed({"feed": feed["id"], "brand": "Shop", "period": "M"})
        self.assertEqual((obs["metrics"]["customers"][0], obs["metrics"]["customers"][-1]), (50, 60))
        self.assertEqual((obs["metrics"]["sales"][0], obs["metrics"]["sales"][-1]), (200, 300))
        self.assertEqual(obs["yoy"]["sales"][-1], 0.5)
        coh = smfeeds.h_cohorts({"feed": feed["id"], "brand": "Shop", "period": "Q"})
        self.assertEqual((coh["source_period"], len(coh["series"]), coh["series"][0]["sales"]), ("D", 1, [100.0]))

    def test_observed_uses_daily_totals_with_native_breakouts(self):
        header = ("period_type", "period_start", "entity_name", "sales", "income_band")
        path = self.csv_file("daily_totals.csv", header, [
            ("M", "2024-01-01", "Shop", 14, "low"), ("M", "2025-01-01", "Shop", 21, "low"),
            ("D", "2024-01-01", "Shop", 10, ""), ("D", "2024-01-31", "Shop", 30, ""),
            ("D", "2025-01-01", "Shop", 60, ""), ("D", "2025-01-15", "Shop", 40, ""),
            ("M", "2025-01-01", "Native total", 55, ""), ("D", "2025-01-01", "Native total", 99, "")])
        feed = smfeeds.import_feed(path, "Daily totals", "V", "agg")["feed"]
        q = {"feed": feed["id"], "brand": "Shop", "period": "M", "breakout": "income_band"}
        result = smfeeds.h_observed(q)
        self.assertEqual((result["metrics"]["sales"][0], result["metrics"]["sales"][-1]), (40, 100))
        self.assertTrue(result["periods"][-1]["partial"])
        self.assertIsNone(result["yoy"]["sales"][-1])
        group, = result["breakout"]["groups"]
        self.assertEqual((group["metrics"]["sales"][-1], group["yoy"]["sales"][-1]), (21, 0.5))
        self.assertEqual(smfeeds.h_observed(dict(q, brand="Native total"))["metrics"]["sales"], [55])


# ------------------------------------------------------------------ observed metrics

PANEL = [
    ("A", "2024-01-05", "10", "Shop", "online", "low", "SHP"),
    ("A", "2024-01-20", "20", "Shop", "online", "low", "SHP"),
    ("B", "2024-01-10", "30", "Shop", "in_store", "low", "SHP"),
    ("C", "2024-01-01", "5", "Other", "", "high", ""),
    ("A", "2025-01-03", "40", "Shop", "online", "low", "SHP"),
    ("A", "2025-01-15", "-10", "Shop", "online", "low", "SHP"),
    ("B", "2025-01-09", "7", "Other", "", "low", ""),
    ("C", "2025-01-21", "25", "Shop", "in_store", "high", "SHP"),
    ("D", "2025-01-22", "15", "Shop", "", "high", "SHP"),
    ("D", "2025-01-23", "3", "Other", "", "high", ""),
    ("B", "2025-02-28", "1", "Other", "", "low", ""),
]
BANDS = {"income_band_map": {"low": [0, 50000], "high": [100000, None]}}


class ObservedTests(Base):
    def setUp(self):
        super().setUp()
        self.feed = self.import_rows(PANEL, manifest=BANDS)["feed"]
        self.q = {"feed": str(self.feed["id"]), "brand": "Shop"}

    def test_monthly_metrics_and_yoy(self):
        r = smfeeds.h_observed(dict(self.q, period="M"))
        self.assertEqual((r["feed"], r["brand"], r["period"], r["synthetic"]), (self.feed["id"], "Shop", "M", False))
        self.assertEqual(len(r["periods"]), 13)
        self.assertEqual((r["periods"][0]["start"], r["periods"][0]["end"], r["periods"][0]["label"]),
                         ("2024-01-01", "2024-01-31", "2024-01"))
        m, y = r["metrics"], r["yoy"]
        expect0 = {"sales": 60.0, "transactions": 3, "customers": 2, "atv": 20.0, "tpc": 1.5, "spc": 30.0,
                   "members": 3, "sales_norm": 20000.0}
        expect12 = {"sales": 70.0, "transactions": 3, "customers": 3, "atv": 23.3333, "tpc": 1.0, "spc": 23.3333,
                    "members": 4, "sales_norm": 17500.0}
        for k in smfeeds.METRICS:
            self.assertAlmostEqual(m[k][0], expect0[k], places=4, msg=k)
            self.assertAlmostEqual(m[k][12], expect12[k], places=4, msg=k)
        self.assertIsNone(m["sales"][5])                  # no panel activity at all that month: missing, not zero
        self.assertIsNone(y["sales"][0])
        for k, v in {"sales": 70 / 60 - 1, "transactions": 0.0, "customers": 0.5, "atv": 0.166665, "members": 1 / 3,
                     "sales_norm": -0.125}.items():
            self.assertAlmostEqual(y[k][12], v, places=4, msg=k)
        self.assertIsNone(r["breakout"])
        self.assertTrue(r["notes"])

    def test_quarters_and_partial_periods(self):
        r = smfeeds.h_observed(dict(self.q, period="Q"))
        self.assertEqual([p["label"] for p in r["periods"]], ["2024 Q1", "2024 Q2", "2024 Q3", "2024 Q4", "2025 Q1"])
        self.assertEqual(r["metrics"]["sales"][0], 60.0)
        self.assertTrue(r["periods"][-1]["partial"])      # feed ends 2025-02-28
        self.assertIsNone(r["yoy"]["sales"][-1])
        self.assertEqual(smfeeds.period_key("2024-01-05", "W"), "2024-01-07")   # weeks end on Sunday
        self.assertEqual(smfeeds.period_key("2024-01-07", "W"), "2024-01-07")
        self.assertEqual(smfeeds.yoy_key("2025-01-05", "W"), "2024-01-07")      # 52 weeks back
        w = smfeeds.h_observed(dict(self.q, period="W"))
        self.assertEqual(w["periods"][0]["end"], "2024-01-07")
        with self.assertRaises(ValueError):
            smfeeds.h_observed(dict(self.q, period="Y"))

    def test_income_and_channel_breakouts(self):
        r = smfeeds.h_observed(dict(self.q, period="M", breakout="income_band"))
        groups = {g["key"]: g for g in r["breakout"]["groups"]}
        self.assertEqual([g["key"] for g in r["breakout"]["groups"]], ["low", "high"])
        low, high = groups["low"], groups["high"]
        self.assertEqual((low["metrics"]["sales"][0], low["metrics"]["sales"][12]), (60.0, 30.0))
        self.assertEqual((low["metrics"]["members"][0], low["metrics"]["members"][12]), (2, 2))
        self.assertEqual((low["metrics"]["sales_norm"][0], low["metrics"]["sales_norm"][12]), (30000.0, 15000.0))
        self.assertAlmostEqual(low["yoy"]["sales_norm"][12], -0.5)
        self.assertEqual((high["metrics"]["sales"][0], high["metrics"]["members"][0]), (0.0, 1))
        self.assertEqual(high["metrics"]["sales_norm"][12], 20000.0)
        self.assertIsNone(high["yoy"]["sales_norm"][12])  # from zero
        c = smfeeds.h_observed(dict(self.q, period="M", breakout="channel"))
        ch = {g["key"]: g["metrics"]["sales"] for g in c["breakout"]["groups"]}
        self.assertEqual([g["key"] for g in c["breakout"]["groups"]], ["online", "in_store", "unknown"])
        self.assertEqual((ch["online"][12], ch["in_store"][0], ch["in_store"][12], ch["unknown"][12]),
                         (30.0, 30.0, 25.0, 15.0))
        with self.assertRaises(ValueError):
            smfeeds.h_observed(dict(self.q, breakout="age"))

    def test_brands_cohorts_and_errors(self):
        b = smfeeds.h_brands({"feed": str(self.feed["id"])})
        rows = {x["brand"]: x for x in b["brands"]}
        self.assertEqual((rows["Shop"]["ticker"], rows["Shop"]["rows"], rows["Shop"]["sales"]), ("SHP", 7, 130.0))
        self.assertEqual((rows["Shop"]["first"], rows["Shop"]["last"]), ("2024-01-05", "2025-01-22"))
        co = smfeeds.h_cohorts(dict(self.q, period="M"))
        series = {s["cohort"]: s for s in co["series"]}
        self.assertEqual(co["band_def"], {"low": [0.0, 50000.0], "high": [100000.0, None]})
        self.assertEqual((series["low"]["sales_norm"][0], series["low"]["sales_norm"][12]), (30000.0, 15000.0))
        self.assertAlmostEqual(series["low"]["yoy"][12], -0.5)
        self.assertEqual(series["low"]["members"][12], 2)
        self.assertIsNone(series["high"]["yoy"][12])
        self.assertFalse(co["synthetic"])
        with self.assertRaises(LookupError):
            smfeeds.h_observed({"feed": str(self.feed["id"]), "brand": "Nope"})
        with self.assertRaises(LookupError):
            smfeeds.h_observed({"feed": "999"})
        with self.assertRaises(ValueError):
            smfeeds.h_observed({"feed": "abc"})

    def test_active_member_cache_needs_its_feed(self):
        """The active-member cache (smf_activity) is written only while its feed exists: a delete that lands between
        the cache's read and its write (an Observed request racing the delete) leaves no row behind (12 stayed, for
        an id never used again that delete_feed could no longer reach)."""
        fid, real, calls = self.feed["id"], smfeeds._txn, []

        @contextlib.contextmanager
        def deleted_meanwhile():
            if not calls:
                calls.append(fid)
                smfeeds.delete_feed(fid)            # the whole delete runs after the read, before the write
            with real() as c:
                yield c

        with mock.patch.object(smfeeds, "_txn", deleted_meanwhile):
            got = smfeeds._activity(fid, "M")
        self.assertEqual((calls, got[("", "2024-01")]), ([fid], 3))      # the request still gets what it read
        self.assertEqual(smfeeds._db().execute("SELECT COUNT(*) FROM smf_activity").fetchone()[0], 0)
        self.assertEqual(smfeeds.list_feeds(), [])


class NewReturningTests(Base):
    def test_split_by_tenure_and_recency(self):
        rows = [("P", "2023-01-01", "5", "Other"), ("P", "2023-09-10", "10", "Shop"), ("P", "2023-10-05", "12", "Shop"),
                ("Q", "2023-09-20", "8", "Shop"), ("R", "2023-01-15", "4", "Other"), ("R", "2023-02-01", "6", "Shop"),
                ("R", "2023-10-01", "9", "Shop"), ("S", "2023-10-31", "1", "Other")]
        feed = self.import_rows(rows, header=("member_id", "txn_date", "amount", "merchant_brand"))["feed"]
        r = smfeeds.h_observed({"feed": str(feed["id"]), "brand": "Shop", "period": "M", "breakout": "new_returning"})
        self.assertEqual([p["label"] for p in r["periods"]][0], "2023-02")
        g = {x["key"]: x["metrics"] for x in r["breakout"]["groups"]}
        self.assertEqual((g["new"]["customers"][7], g["new"]["sales"][7]), (1, 10.0))       # P, 2023-09
        self.assertEqual((g["new"]["customers"][8], g["new"]["sales"][8]), (1, 9.0))        # R lapsed > 6 months
        self.assertEqual((g["returning"]["customers"][8], g["returning"]["sales"][8]), (1, 12.0))
        self.assertEqual(g["returning"]["customers"][7], 0)
        ex = r["breakout"]["excluded"]
        self.assertEqual((ex["customers"][0], ex["sales"][0]), (1, 6.0))                   # R: < 6 months tenure
        self.assertEqual((ex["customers"][7], ex["sales"][7]), (1, 8.0))                   # Q: first seen that day
        self.assertIn(smfeeds.NOTE_NEW_RETURNING, r["notes"])


# ------------------------------------------------------------------ product mix

def nf_rows(country="US"):
    return [r for r in smfeeds.price_points()["rows"] if r["merchant"] == "Netflix" and r["country"] == country]


class ClassifierTests(unittest.TestCase):
    def check(self, amount, day, state, status, plan=None, addons=None, country="US"):
        res = smfeeds.classify_charge(amount, day, nf_rows(country), smfeeds.tax_rate(country, state, day))
        self.assertEqual(res["status"], status, (amount, day, state, res))
        if plan:
            self.assertEqual((res["plan"], res["addons"]), (plan, addons or 0))
        return res

    def test_exact_with_tax_and_tolerance(self):
        self.check(19.99, "2026-05-10", "CA", "classified", "Standard")
        self.check(21.24, "2026-05-10", "TX", "classified", "Standard")          # 19.99 x 1.0625
        self.check(19.99, "2026-05-10", "TX", "unclassified")                    # tax known: no tolerance
        self.check(20.05, "2026-05-10", None, "classified", "Standard")          # unknown state: 0.5 %
        self.check(20.05, "2026-05-10", "ZZ", "classified", "Standard")          # unlisted state: same
        self.check(20.15, "2026-05-10", None, "unclassified")
        self.check(8.99, "2026-05-10", "CA", "classified", "Standard with ads")
        self.check(16.98, "2026-05-10", "CA", "unclassified")                    # no extra member on the ads plan
        self.check(29.98, "2026-05-10", "CA", "classified", "Standard", 1)       # 19.99 + 9.99

    def test_dates_and_extra_members(self):
        self.check(9.99, "2023-06-15", "CA", "classified", "Basic")
        self.check(9.99, "2023-09-01", "CA", "unclassified")                     # Basic closed to new members
        self.check(23.48, "2023-05-01", "CA", "unclassified")                    # extra member from 2023-05-23
        self.check(23.48, "2023-06-01", "CA", "classified", "Standard", 1)
        self.check(35.97, "2023-06-01", "CA", "classified", "Premium", 2)        # 19.99 + 2 x 7.99
        self.check(13.99, "2021-06-01", None, "classified", "Standard")
        self.check(11.99, "2024-01-10", "CA", "unclassified")                    # existing-member price only

    def test_ambiguous_and_other_country(self):
        res = self.check(24.99, "2025-06-01", "CA", "ambiguous")                 # Premium vs Standard + 6.99
        self.assertEqual(res["plans"], ["Premium", "Standard"])
        self.check(51.90, "2026-12-03", None, "classified", "Standard", country="BR")
        self.check(51.90, "2026-12-01", None, "unclassified", country="BR")      # before the seeded start
        self.assertIsNone(smfeeds.tax_rate("US", None, "2026-01-01"))
        self.assertEqual(smfeeds.tax_rate("US", "dc", "2019-09-30"), None)
        self.assertEqual(smfeeds.tax_rate("US", "DC", "2019-10-01"), 0.06)


class MixTests(Base):
    def test_mix_route(self):
        header = ("member_id", "txn_date", "amount", "merchant", "state")
        rows = []
        for i, st in enumerate(("CA", "TX", "CA", "CA", "CA", ""), start=1):
            rows.append((f"n{i}", "2025-01-01", "3", "SHELL OIL 12345", st))
        rows += [("n1", "2026-05-10", "19.99", "NETFLIX.COM", "CA"), ("n2", "2026-05-10", "21.24", "NETFLIX.COM", "TX"),
                 ("n3", "2026-05-10", "8.99", "NETFLIX.COM", "CA"), ("n4", "2026-05-10", "26.99", "NETFLIX.COM", "CA"),
                 ("n5", "2026-05-10", "16.98", "NETFLIX.COM", "CA"), ("n6", "2026-05-10", "20.05", "NETFLIX.COM", ""),
                 ("n7", "2026-03-01", "3", "SHELL OIL 12345", "CA"), ("n7", "2026-05-10", "19.99", "NETFLIX.COM", "CA"),
                 ("n1", "2026-06-10", "19.99", "NETFLIX.COM", "CA")]
        feed = self.import_rows(rows, header=header, column_map={
            "panel_member_id": "member_id", "txn_date": "txn_date", "amount": "amount", "merchant_raw": "merchant",
            "member_state": "state"})["feed"]
        r = smfeeds.h_mix({"feed": str(feed["id"]), "period": "Q"})
        self.assertEqual((r["brand"], r["country"], r["currency"]), ("Netflix", "US", "USD"))
        self.assertEqual(r["periods"][-1]["label"], "2026 Q2")
        plans = {p["plan"]: p for p in r["plans"]}
        self.assertEqual([p["plan"] for p in r["plans"]], ["Standard with ads", "Basic", "Standard", "Premium"])
        self.assertEqual((plans["Standard"]["shares"][-1], plans["Standard"]["n"][-1]), (0.6, 3))
        self.assertEqual((plans["Standard with ads"]["shares"][-1], plans["Premium"]["shares"][-1]), (0.2, 0.2))
        self.assertEqual(plans["Basic"]["shares"][-1], 0.0)
        self.assertEqual((r["n_new"][-1], r["n_classified"][-1]), (6, 5))     # n7 too new to the panel, n1 renewal
        self.assertAlmostEqual(r["unclassified"][-1], 1 / 6, places=5)
        self.assertEqual(r["ambiguous"][-1], 0.0)
        self.assertIsNone(r["plans"][0]["shares"][0])
        self.assertTrue(r["price_table"])
        self.assertIn(smfeeds.NOTE_TAX, r["notes"])
        with self.assertRaises(LookupError):                                    # no price table for that country
            smfeeds.h_mix({"feed": str(feed["id"]), "country": "MX"})


class PriceTests(Base):
    def test_add_list_delete(self):
        seed = smfeeds.h_prices({"merchant": "Netflix", "country": "US"})
        self.assertEqual(len(seed["rows"]), len(nf_rows("US")))
        self.assertTrue(all(r["origin"] == "seed" and r["source_url"] for r in seed["rows"]))
        added = smfeeds.p_prices({"merchant": "Spotify", "country": "us", "plan": "Individual", "price": "11.99",
                                  "currency": "usd", "effective_from": "2024-07-01", "source_url": "https://x.test"})
        row = added["row"]
        self.assertEqual((row["origin"], row["country"], row["currency"], row["price"], row["audience"]),
                         ("user", "US", "USD", 11.99, "new"))
        self.assertEqual(len(smfeeds.h_prices({"merchant": "spotify"})["rows"]), 1)
        with self.assertRaises(ValueError):
            smfeeds.p_prices({"action": "delete", "id": seed["rows"][0]["id"]})
        self.assertEqual(smfeeds.p_prices({"action": "delete", "id": row["id"]})["deleted"], row["id"])
        with self.assertRaises(LookupError):
            smfeeds.p_prices({"action": "delete", "id": row["id"]})
        for bad in ({"merchant": "X", "country": "US", "plan": "P", "price": "abc", "currency": "USD",
                     "effective_from": "2024-01-01"},
                    {"merchant": "X", "country": "US", "plan": "P", "price": 1, "currency": "USD"},
                    {"merchant": "X", "country": "USA", "plan": "P", "price": 1, "currency": "USD",
                     "effective_from": "2024-01-01"},
                    {"merchant": "X", "country": "US", "plan": "P", "price": 1, "currency": "USD",
                     "effective_from": "2024-01-01", "effective_to": "2023-01-01"}):
            with self.assertRaises(ValueError):
                smfeeds.p_prices(bad)
        # seed rows come back after a version bump, user rows stay
        smfeeds.p_prices({"merchant": "Spotify", "country": "US", "plan": "Duo", "price": 16.99, "currency": "USD",
                          "effective_from": "2024-07-01"})
        smfeeds._db().execute("UPDATE smf_meta SET v = 'old' WHERE k = 'price_seed_version'")
        smfeeds.close()
        self.assertEqual(len(smfeeds.price_rows("Netflix", "US")), len(nf_rows("US")))
        self.assertEqual(len(smfeeds.price_rows("Spotify")), 1)


# ------------------------------------------------------------------ DEMO, feeds, own database

class DemoTests(Base):
    END = date(2023, 3, 26)

    def test_deterministic_and_small(self):
        a = smfeeds.demo_rows(80, self.END)
        b = smfeeds.demo_rows(80, self.END)
        self.assertEqual(a, b)
        self.assertNotEqual(a[1], smfeeds.demo_rows(80, self.END, seed="other")[1])
        people, rows = a
        self.assertEqual(len(people), 80)
        member_months = sum((date.fromisoformat(p["last_seen"]) - date.fromisoformat(p["first_seen"])).days + 1
                            for p in people.values()) / 30.44
        # about 1.4 transactions per member-month: the full DEMO (7,000 members, 2022 to today) stays near 410,000
        # rows, under DEMO_MAX_ROWS (measured in the sandbox on 2026-12-03: 410,787 rows, 63 MB, 5.4 s)
        self.assertLess(len(rows) / member_months, 2.5)
        self.assertGreater(len(rows) / member_months, 0.5)
        self.assertTrue({r[5] for r in rows} <= set(smfeeds.BRAND_INFO))
        self.assertIn("Netflix", {r[5] for r in rows})
        self.assertEqual(max(r[1] for r in rows) <= self.END.isoformat(), True)
        self.assertEqual(min(r[1] for r in rows) >= "2022-01-01", True)
        self.assertEqual({r[8] for r in rows} - {"online", "in_store"}, set())

    def test_first_month_is_not_a_panel_filling_up(self):
        """Most DEMO members are in the panel on its first day, as in a vendor extract. When they joined over its first
        four weeks, January 2022 had about two thirds of February's active members, and the first comparable month
        showed that as growth (full DEMO, Walmart 2023-01: members +51 %, sales +71 % y/y)."""
        people, _rows = smfeeds.demo_rows(400, self.END)
        on_day_one = sum(p["first_seen"] == smfeeds.DEMO_START.isoformat() for p in people.values())
        self.assertGreaterEqual(on_day_one, 0.6 * len(people))
        feed = smfeeds.build_demo(400, self.END)["feed"]
        members = smfeeds.h_observed({"feed": str(feed["id"]), "brand": "Walmart", "period": "M"})["metrics"]["members"]
        self.assertGreater(members[0] / members[1], 0.9)                # 2022-01 / 2022-02 active members

    def test_build_replaces_and_flags(self):
        first = smfeeds.build_demo(150, self.END)
        self.assertTrue(first["synthetic"])
        feed = first["feed"]
        self.assertTrue(feed["synthetic"])
        self.assertTrue(feed["name"].startswith("DEMO"))
        self.assertEqual(feed["band_def"], {"low": [0.0, 50000.0], "middle": [50000.0, 125000.0],
                                            "high": [125000.0, None]})
        second = smfeeds.build_demo(150, self.END)
        feeds = smfeeds.list_feeds()
        self.assertEqual([f["id"] for f in feeds], [second["feed"]["id"]])     # the old DEMO is gone
        self.assertEqual(second["report"]["inserted"], first["report"]["inserted"])
        q = {"feed": str(second["feed"]["id"])}
        for payload in (smfeeds.h_observed(dict(q, brand="Walmart", breakout="income_band")),
                        smfeeds.h_cohorts(dict(q, brand="Walmart")), smfeeds.h_brands(q),
                        smfeeds.h_mix(dict(q, period="Q"))):
            self.assertTrue(payload["synthetic"])
            self.assertIn(smfeeds.NOTE_SYNTHETIC, payload["notes"])
        mix = smfeeds.h_mix(dict(q, period="Q"))
        self.assertGreater(sum(mix["n_new"]), 0)
        self.assertEqual(sum(mix["n_classified"]), sum(mix["n_new"]))       # DEMO sign-ups use the seed grid

    def test_routes_delete_and_own_database(self):
        res = smfeeds.p_demo({"members": 50})
        fid = res["feed"]["id"]
        path = smfeeds.db_path()
        self.assertEqual(path, config.STATE_DIR / "smf" / "panel.sqlite")
        self.assertTrue(path.exists())
        tables = {r[0] for r in store.db().execute("SELECT name FROM sqlite_master")}
        self.assertFalse([t for t in tables if t.startswith("smf_")])          # never in personalbb.sqlite
        self.assertEqual(smfeeds.p_delete({}, str(fid))["deleted"], fid)
        self.assertEqual(smfeeds._db().execute("SELECT COUNT(*) FROM smf_transactions").fetchone()[0], 0)
        with self.assertRaises(LookupError):
            smfeeds.h_observed({})
        with self.assertRaises(ValueError):
            smfeeds.p_demo({"members": 10})
        gets = dict((p, h) for p, h in smfeeds.ROUTES_GET)
        posts = dict((p, h) for p, h in smfeeds.ROUTES_POST)
        self.assertEqual(set(gets), {r"^/api/smf/feeds$", r"^/api/smf/brands$", r"^/api/smf/observed$",
                                     r"^/api/smf/mix$", r"^/api/smf/cohorts$", r"^/api/smf/prices$"})
        self.assertTrue(re.match(r"^/api/smf/feeds/(\d+)/delete$", "/api/smf/feeds/12/delete"))
        self.assertEqual(len(posts), 5)
        self.assertEqual(apidoc.audit([smfeeds]), [])                           # every route has a summary
        it = apidoc.describe("GET", r"^/api/smf/observed$", smfeeds.h_observed)
        self.assertTrue({"feed", "brand", "period", "breakout"} <= set(it["params_doc"]))

    def test_ddl_stays_out_of_the_state_scanners(self):
        src = Path(smfeeds.__file__).read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"CREATE\s+(UNIQUE\s+)?(TABLE|INDEX)\s+(IF\s+NOT\s+EXISTS\s+)?smf_", src))
        self.assertTrue(re.search(r"^OWN_DATABASE = ", src, re.M))
        ddl = smfeeds._ddl()
        self.assertIn("smf_transactions(feed, member, brand, date)", ddl)
        self.assertIn("smf_transactions(feed, brand, date)", ddl)


if __name__ == "__main__":
    unittest.main()
