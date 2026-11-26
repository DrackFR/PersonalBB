"""SDRV: DTCC public dissemination files (sources/dtcc_sdr.py) and the volumes base (sdr.py), on rows captured from the
real files of 2026-11-23/24 (tests/fixtures/dtcc_sdr). No network."""

from _isolation import TMP as _TMP  # noqa: F401

import io
import os
import re
import shutil
import time
import unittest
import zipfile
from datetime import date, datetime
from pathlib import Path
from unittest import mock

from personalbb_worker import config, sdr
from personalbb_worker.net import SourceError
from personalbb_worker.sources import dtcc_sdr as src

FIX = Path(__file__).parent / "fixtures" / "dtcc_sdr"
DAY = {"credit": date(2026, 11, 24), "sec": date(2026, 11, 23), "rates": date(2026, 11, 23), "fx": date(2026, 11, 23)}


def zipped(text: str) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("x.csv", text)
    return out.getvalue()


def data(ds: str) -> bytes:
    return zipped((FIX / f"{ds}.csv").read_text("utf-8"))


def book(ds: str) -> src.Book:
    b = src.Book(ds, DAY[ds])
    b.feed(src.rows(data(ds)))
    return b


class FixedRates:
    """One unit of any currency but CLF is worth US$ 0.5 (EUR 1.1)."""

    note = None

    def __init__(self, *_):
        pass

    def usd(self, ccy, _day):
        return {"USD": 1.0, "EUR": 1.1, "CLF": None}.get(ccy, 0.5)


class Source(unittest.TestCase):
    def test_amounts(self):
        self.assertEqual(src.amount("250,000,000+"), (250e6, True))
        self.assertEqual(src.amount("1,327.1"), (1327.1, False))
        self.assertEqual(src.amount(""), (None, False))
        self.assertEqual(src.amount("99999999999999.99"), (None, False))  # the specification's "not yet known"
        self.assertEqual(src.amount("x"), (None, False))

    def test_tenors(self):
        def t(days):
            return src.TENORS[src.tenor_index(days)]

        self.assertEqual([t(d) for d in (2, 7, 30, 61, 91, 182, 365, 730, 1674, 1851, 3653, 10957, 18262)],
                         ["<1W", "1W", "1M", "2M", "3M", "6M", "1Y", "2Y", "5Y", "5Y", "10Y", "30Y", "50Y"])
        self.assertEqual(src.tenor_index(None), -1)
        self.assertEqual(len(src._EDGES), len(src.TENORS) - 1)

    def test_venues(self):
        self.assertEqual([src.venue_kind(m) for m in ("BBSF", "TWSF", "BMTF", "IOCD", "BILT", "", "XXXX", "TREU", "LASF", "ZZZZ")],
                         ["sef", "sef", "mtf", "mtf", "off", "off", "off", "other", "sef", "other"])
        self.assertEqual(src.venue_name("BBSF"), "Bloomberg SEF")

    def test_pairs_and_names(self):
        self.assertEqual(src.fx_pair("BRL", "USD"), "USDBRL")
        self.assertEqual(src.fx_pair("USD", "EUR"), "EURUSD")
        self.assertEqual(src.fx_pair("JPY", "AUD"), "AUDJPY")
        self.assertEqual(src.curve_name("USD-SOFR-OIS Compound", "USD"), src.curve_name("USD-SOFR-COMPOUND", "USD"))
        self.assertEqual(src.curve_name("TWD-TAIBOR-Reuters", "TWD"), "TWD TAIBOR")
        self.assertEqual(src.curve_name("NA/Swap OIS GBP", "GBP"), "GBP n/a")
        self.assertEqual(src.issuer_name("COREWEAVE;INC."), src.issuer_name("CoreWeave, Inc."))
        self.assertEqual(src.issuer_name("Amazon.com, Inc."), "AMAZON.COM")
        for desc in ("NT", "GLOBAL BD", "US67066GAN43", "No name obtainable", "\u00bf\u00bf\u00bf"):
            self.assertEqual(src.issuer_name(desc), "", desc)

    def test_credit_rows(self):
        b = book("credit")
        self.assertEqual({k: b.stats[k] for k in ("new", "corrected", "cancelled", "other_days", "lifecycle")},
                         {"new": 25, "corrected": 2, "cancelled": 2, "other_days": 1, "lifecycle": 2})
        self.assertEqual(len(b.trades), 23)
        t = b.trades[6528715291000000101]
        self.assertEqual((t.sub, t.name, t.ccy, t.usd, t.mic, src.TENORS[t.tenor]), ("swaps", "CDX IG", "USD", 50e6, "BBSF", "5Y"))
        self.assertEqual((round(t.px, 4), t.pxk), (63.3992, "bp"))
        self.assertTrue(t.flags & src.ONRUN and t.flags & src.CLEARED)
        hy = b.trades[6529121607000000101]
        self.assertEqual((hy.px, hy.pxk), (104.895, "price"))  # CDX HY trades on price
        capped = b.trades[6517154771000000101]
        self.assertTrue(capped.flags & src.CAPPED)
        self.assertEqual((capped.loc, capped.usd, capped.name), (174249021.0, None, "ITRX EUR"))
        subs = {(x.sub, x.kind) for x in b.trades.values()}
        self.assertTrue({("mortgage", "CMBX"), ("options", "SWPTN"), ("options", "TRANCHE"), ("single", "CDS CORP"), ("other", "TRS")} <= subs)
        cmbx = next(x for x in b.trades.values() if x.sub == "mortgage")
        self.assertEqual((cmbx.name, cmbx.tenor), ("CMBX BBB-", -1))  # the legal final is not a tenor
        self.assertTrue(b.trades[6525273849000000301].flags & src.NOT_TRAD)  # a novation
        self.assertTrue(b.trades[6522509528000001301].flags & src.LATE)  # executed on an earlier day

    def test_single_names_join_by_identifier(self):
        names = {t.name for t in book("sec").trades.values() if t.sub == "single"}
        self.assertEqual(names, {"NVIDIA", "FEDERATIVE REPUBLIC OF BRAZIL", "COREWEAVE"})

    def test_rates_rows(self):
        trades = list(book("rates").trades.values())
        got = {(t.sub, t.kind, t.name, src.TENORS[t.tenor]) for t in trades}
        for want in (("ois", "OIS", "USD SOFR", "5Y"), ("ois", "OIS", "GBP SONIA", "5Y"), ("swaps", "FXD FLT", "EUR EURIBOR", "10Y"),
                     ("inflation", "INFLATION", "EUR HICPxT", "5Y"), ("basis", "XCCY", "EURUSD x-ccy", "2Y"),
                     ("options", "SWAPTION", "USD swaption", "1Y"), ("fra", "FRA", "PLN WIBOR", "1Y")):
            self.assertIn(want, got)
        x = next(t for t in trades if t.name == "EURUSD x-ccy")
        self.assertEqual((x.usd, x.px, x.pxk), (108.9e6, -3.0, "bp"))
        zar = next(t for t in trades if t.name == "USDZAR x-ccy")
        self.assertEqual((zar.usd, zar.ccy), (None, "ZAR"))  # its USD leg is the placeholder

    def test_fx_rows(self):
        b = book("fx")
        self.assertEqual((b.stats["other_days"], b.stats["cancelled"], b.stats["corrected"]), (2, 1, 1))  # two purges of old ids
        ndf = [t for t in b.trades.values() if t.kind == "NDF" and t.name == "USDBRL"]
        self.assertEqual(len(ndf), 3)
        self.assertEqual((ndf[0].ccy, ndf[0].loc, ndf[0].usd, ndf[0].pxk), ("BRL", 25e6, 4154976.0, "rate"))
        o = next(t for t in b.trades.values() if t.kind == "NDO")
        self.assertEqual((o.sub, o.opt, o.px, o.pxk, o.premccy), ("options", "P", 5.988, "strike", "USD"))
        self.assertTrue(any(t.flags & src.PRIME for t in b.trades.values()))

    def test_correction_of_a_correction_then_cancel_then_reinstate(self):
        base = dict.fromkeys(src._COLS, "")
        base.update(exec="2026-11-24T10:00:00Z", event="TRAD", n1="1,000,000", c1="USD", exp="2031-12-20", fisn="NA/CDS Corp Idx",
                    under="CDX.NA.IG")

        def row(i, action, orig="", **kw):
            return {**base, "id": str(i), "orig": str(orig), "action": action, "event_ts": f"2026-11-24T10:00:{i:02d}Z", **kw}

        b = src.Book("credit", date(2026, 11, 24))
        b.feed([row(2, "CORR", 1, n1="2,000,000", event=""), row(1, "NEWT"), row(3, "CORR", 2, n1="3,000,000+", event="")])
        self.assertEqual([(t.id, t.usd, bool(t.flags & src.CAPPED), t.ev) for t in b.trades.values()], [(1, 3e6, True, "TRAD")])
        b.feed([row(4, "EROR", 3)])
        self.assertEqual(b.trades, {})
        b.feed([row(5, "REVI", 1)])
        self.assertEqual(list(b.trades), [1])
        b.feed([row(6, "NEWT", n1=""), row(7, "NEWT", exec="")])
        self.assertEqual(b.stats["unusable"], 2)

    def test_on_the_run(self):
        self.assertEqual(src.roll_base(date(2026, 11, 24)), (12, 2026))
        self.assertEqual(src.roll_base(date(2027, 2, 1)), (12, 2026))
        self.assertEqual(src.roll_base(date(2027, 4, 1)), (6, 2027))
        self.assertTrue(src.on_the_run("credit", date(2026, 11, 24), None, date(2031, 12, 20), None))
        self.assertFalse(src.on_the_run("credit", date(2026, 11, 24), None, date(2031, 6, 20), None))
        self.assertTrue(src.on_the_run("rates", date(2026, 11, 24), date(2026, 11, 27), date(2036, 11, 27), 3653))
        self.assertTrue(src.on_the_run("rates", date(2026, 11, 24), date(2026, 12, 16), date(2031, 12, 16), 1826))  # IMM start
        self.assertFalse(src.on_the_run("rates", date(2026, 11, 24), date(2027, 5, 4), date(2032, 5, 4), 1827))

    def test_last_published(self):
        self.assertEqual(src.last_published(datetime(2026, 11, 25, 18, 0)), date(2026, 11, 24))
        self.assertEqual(src.last_published(datetime(2026, 11, 25, 0, 10)), date(2026, 11, 23))
        self.assertEqual(src.last_published(datetime(2026, 11, 23, 12, 0)), date(2026, 11, 20))

    def test_bad_files(self):
        with self.assertRaises(SourceError):
            list(src.rows(b"not a zip"))
        with self.assertRaises(SourceError):
            list(src.rows(zipped("a,b\n1,2\n")))

    def test_urls(self):
        self.assertTrue(src.file_url("fx", date(2026, 11, 3)).endswith("/cftc/eod/CFTC_CUMULATIVE_FOREX_2026_11_03.zip"))
        self.assertTrue(src.file_url("sec", date(2026, 11, 3)).endswith("/sec/eod/SEC_CUMULATIVE_CREDITS_2026_11_03.zip"))
        self.assertTrue(src.slice_url("rates", date(2026, 11, 3), 7).endswith("/cftc/slices/CFTC_SLICE_RATES_2026_11_03_7.zip"))


class Base(unittest.TestCase):
    def setUp(self):
        self.assertIn(str(_TMP), str(config.DATA_DIR))
        shutil.rmtree(config.DATA_DIR / "sdr", ignore_errors=True)
        for p in (mock.patch.object(sdr, "Rates", FixedRates), mock.patch.object(sdr, "_utcnow", lambda: datetime(2026, 11, 25, 15, 0))):
            p.start()
            self.addCleanup(p.stop)

    def save(self, ds, day, b=None, **kw):
        conn = sdr._connect()
        try:
            return sdr.save_day(conn, ds, day, b or book(ds), FixedRates(), kind="eod", url="u", size=10, **kw)
        finally:
            conn.close()

    def wait(self):
        for _ in range(500):
            if sdr.job().get("state") != "running" and not sdr._job_lock.locked():
                return sdr.job()
            time.sleep(0.02)
        self.fail("the load did not end")

    def load(self, files, body):
        """Runs a load to its end with `files` = {url: bytes} as the repository."""
        with mock.patch.object(src, "fetch", lambda url, progress=None, cancelled=None: files.get(url)):
            sdr.start(sdr.parse_request(body))
            return self.wait()

    def test_before_the_first_load_nothing_is_created(self):
        self.assertEqual(sdr.h_status({})["state"], "empty")
        self.assertEqual(sdr.h_volumes({"asset": "fx"})["state"], "empty")
        self.assertFalse(sdr.db_path().exists())

    def test_volumes_with_total_share_capped_and_converted(self):
        self.save("credit", DAY["credit"])
        d = sdr.h_volumes({"asset": "credit", "sub": "swaps"})
        self.assertEqual((d["state"], d["day"], d["partial"], d["n_avg"]), ("ready", "2026-11-24", False, 0))
        # Credit stored, Rates / FX not: their tabs say "empty" (a "ready" without facets broke SDRV RATES / FX)
        self.assertEqual(sdr.h_status({})["state"], "ready")
        for asset, sub in (("rates", "swaps"), ("fx", "forwards")):
            e = sdr.h_volumes({"asset": asset, "sub": sub})
            self.assertEqual((e["state"], e["rows"], e["asset"]), ("empty", [], asset))
        rows = {r["name"]: r for r in d["rows"]}
        # the late CDX IG report and the novation are left out, and counted
        self.assertEqual((rows["CDX IG"]["usd"], rows["CDX IG"]["trades"]), (198e6, 4))
        self.assertNotIn("ITRX SUBFIN", rows)
        self.assertEqual(d["left_out"]["events"], 1)
        self.assertAlmostEqual(rows["ITRX EUR"]["usd"], 274249021 * 1.1)
        self.assertEqual((rows["ITRX EUR"]["ccy"], rows["ITRX EUR"]["capped_trades"], rows["ITRX EUR"]["local"]), ("EUR", 1, 274249021.0))
        self.assertAlmostEqual(sum(r["share"] for r in d["rows"]), 1.0)
        self.assertAlmostEqual(d["total"]["usd"], sum(r["usd"] for r in d["rows"]))
        self.assertIsNone(rows["CDX IG"]["avat"])
        self.assertIn("5Y", d["facets"]["tenor"])
        self.assertIn("BBSF", [x["mic"] for x in d["facets"]["venue"]])
        late = sdr.h_volumes({"asset": "credit", "sub": "swaps", "late": "1", "events": "1"})
        self.assertEqual({r["name"]: r["trades"] for r in late["rows"]}["CDX IG"], 5)
        self.assertIn("ITRX SUBFIN", [r["name"] for r in late["rows"]])

    def test_filters(self):
        self.save("credit", DAY["credit"])
        q = {"asset": "credit", "sub": "swaps"}
        self.assertEqual({r["name"] for r in sdr.h_volumes({**q, "ccy": "EUR"})["rows"]}, {"ITRX EUR", "ITRX XOVER"})
        self.assertEqual([r["name"] for r in sdr.h_volumes({**q, "name": "CDX HY"})["rows"]], ["CDX HY"])
        self.assertEqual([r["name"] for r in sdr.h_volumes({**q, "venue": "mic:TWSF"})["rows"]], ["CDX HY"])
        self.assertEqual(sdr.h_volumes({**q, "venue": "off"})["total"]["trades"], 0)
        self.assertEqual(sdr.h_volumes({**q, "tenor": "10Y"})["rows"], [])
        self.assertEqual(sdr.h_volumes({**q, "block": "no"})["total"]["trades"] + sdr.h_volumes({**q, "block": "only"})["total"]["trades"],
                         sdr.h_volumes(q)["total"]["trades"])
        for bad in ({"asset": "equity"}, {"sub": "ois"}, {"tenor": "11Y"}, {"venue": "x"}, {"name": 'a;b"c'}, {"block": "maybe"},
                    {"n": "0"}, {"day": "x"}):
            with self.assertRaises(ValueError, msg=bad):
                sdr.h_volumes({**q, **bad})
        with self.assertRaises(LookupError):
            sdr.h_volumes({**q, "day": "2026-11-02"})

    def test_avat_is_against_the_mean_of_previous_sessions(self):
        ig = [t for t in book("credit").trades.values() if t.name == "CDX IG" and not t.flags & src.LATE]
        for d in (date(2026, 11, 20), date(2026, 11, 23)):  # two earlier sessions with the first two trades (50 and 38 million)
            part = src.Book("credit", d)
            part.trades = {t.id: t for t in ig[:2]}
            self.save("credit", d, part)
        self.save("credit", DAY["credit"])
        d = sdr.h_volumes({"asset": "credit"})
        row = next(r for r in d["rows"] if r["name"] == "CDX IG")
        self.assertEqual((d["n_avg"], row["avg_daily"], row["usd"]), (2, 88e6, 198e6))
        self.assertAlmostEqual(row["avat"], 198 / 88 - 1)
        self.assertAlmostEqual(d["total"]["avat"], d["total"]["usd"] / 88e6 - 1)
        h = sdr.h_history({"asset": "credit", "name": "CDX IG"})
        self.assertEqual([(o["day"], o["usd"]) for o in h["obs"]], [("2026-11-20", 88e6), ("2026-11-23", 88e6), ("2026-11-24", 198e6)])
        self.assertEqual(sdr.h_history({"asset": "credit", "name": "CDX IG", "day": "2026-11-23"})["obs"][-1]["day"], "2026-11-23")
        i = sdr.h_intraday({"asset": "credit", "name": "CDX IG"})
        self.assertEqual(len(i["slots"]), 48)
        self.assertEqual(sum(s["sef"] + s["off"] + s["other"] for s in i["slots"]), 198e6)
        self.assertEqual(i["prev_day"], "2026-11-23")

    def test_tape(self):
        self.save("fx", DAY["fx"], tape=True)
        q = {"asset": "fx", "sub": "forwards", "name": "USDBRL"}
        d = sdr.h_trades(q)
        self.assertEqual((d["total"], len(d["rows"])), (3, 3))
        r = d["rows"][0]
        self.assertEqual((r["kind"], r["ccy"], r["price_kind"]), ("NDF", "BRL", "rate"))
        self.assertTrue(re.fullmatch(r"2026-11-23T\d\d:\d\d:\d\d\+00:00", r["time"]))
        self.assertEqual([x["time"] for x in d["rows"]], sorted((x["time"] for x in d["rows"]), reverse=True))
        self.assertEqual(len(sdr.h_trades({**q, "limit": "1", "offset": "1"})["rows"]), 1)
        self.save("fx", DAY["fx"], tape=False)
        self.assertEqual(sdr.h_trades({"asset": "fx", "sub": "forwards"})["state"], "no_tape")

    def test_unconverted_trades_count_without_volume(self):
        b = book("rates")
        next(x for x in b.trades.values() if x.sub == "swaps" and x.ccy == "EUR").ccy = "CLF"
        self.save("rates", DAY["rates"], b)
        self.assertEqual(sdr.h_volumes({"asset": "rates", "sub": "swaps"})["total"]["unconverted"], 1)

    def test_load_job_stores_and_skips_what_is_there(self):
        files = {src.file_url("credit", date(2026, 11, 24)): data("credit"), src.file_url("sec", date(2026, 11, 23)): data("sec")}
        j = self.load(files, {"asset": "credit", "sessions": 2})
        self.assertEqual((j["state"], j["files_total"], j["result"]["files"], j["result"]["missing"]), ("done", 4, 2, 2))
        st = sdr.h_status({})
        self.assertEqual(st["state"], "ready")
        self.assertEqual([d["day"] for d in st["assets"]["credit"]["days"]], ["2026-11-24", "2026-11-23"])
        j = self.load(files, {"asset": "credit", "sessions": 2})
        self.assertEqual(j["files_total"], 2)  # only the two missing files, which may still appear
        self.assertEqual(sdr.h_volumes({"asset": "credit", "sub": "single"})["day"], "2026-11-23")

    def test_intraday_slices_continue_and_the_day_file_replaces_them(self):
        today = date(2026, 11, 25)
        lines = (FIX / "credit.csv").read_text("utf-8").replace("2026-11-24T", "2026-11-25T").splitlines()
        head, body = lines[0], lines[1:]
        # cancellations and corrections arrive in a later slice than their trades
        new = [x for x in body if ",NEWT," in x]
        later = [x for x in body if ",NEWT," not in x]
        files = {src.slice_url("credit", today, n + 1): zipped("\n".join([head, *new[n::2]])) for n in range(2)}
        j = self.load(files, {"asset": "credit", "intraday": True})
        self.assertEqual(j["result"]["slices"]["credit"], {"slices": 2, "last": 2, "complete": True})
        first = sdr.h_volumes({"asset": "credit", "late": "1"})
        self.assertTrue(first["partial"])
        self.assertLess(first["at"], src.SLOTS)
        n_first = sdr.h_status({})["assets"]["credit"]["days"][0]["trades"]
        files[src.slice_url("credit", today, 3)] = zipped("\n".join([head, *later]))
        j = self.load(files, {"asset": "credit", "intraday": True})
        self.assertEqual(j["result"]["slices"]["credit"], {"slices": 1, "last": 3, "complete": True})
        day = sdr.h_status({})["assets"]["credit"]["days"][0]
        self.assertEqual((day["last_slice"], n_first - day["trades"]), (3, 2))  # the two cancelled trades are gone
        self.save("credit", today)
        self.assertFalse(sdr.h_volumes({"asset": "credit"})["partial"])

    def test_errors_reach_the_status(self):
        def boom(url, progress=None, cancelled=None):
            raise SourceError(src.SOURCE, "HTTP 500", 500)

        with mock.patch.object(src, "fetch", boom):
            sdr.start(sdr.parse_request({"asset": "fx", "sessions": 1}))
            self.wait()
        self.assertEqual(sdr.job()["state"], "error")
        self.assertIn("HTTP 500", sdr.job()["error"])
        for bad in ({}, {"asset": "x", "sessions": 1}, {"sessions": 1000}, {"from": "2026-13-01"}, {"from": "2026-11-20", "to": "2026-11-01"},
                    {"sessions": "x"}):
            with self.assertRaises(ValueError, msg=bad):
                sdr.parse_request(bad)

    def test_cancel_keeps_what_was_stored(self):
        urls = []

        def fetch(url, progress=None, cancelled=None):
            urls.append(url)
            sdr.h_cancel({})
            return data("rates")

        with mock.patch.object(src, "fetch", fetch):
            sdr.start(sdr.parse_request({"asset": "rates", "sessions": 5}))
            self.wait()
        self.assertEqual((sdr.job()["state"], len(urls)), ("cancelled", 1))
        self.assertEqual(len(sdr.h_status({})["assets"]["rates"]["days"]), 1)

    def test_retention_and_clear(self):
        for k in range(8):
            self.save("credit", date(2026, 11, 2 + k), tape=True)
        days = sdr.h_settings({"keep_days": 5, "tape_days": 2})["assets"]["credit"]["days"]
        self.assertEqual((len(days), [d["tape"] for d in days]), (5, [True, True, False, False, False]))
        with self.assertRaises(ValueError):
            sdr.h_settings({"keep_days": 1})
        self.assertEqual(sdr.h_clear({})["state"], "empty")

    def test_fixtures_mode_never_downloads(self):
        with mock.patch.object(config, "MODE", "fixtures"), self.assertRaises(ValueError):
            sdr.start(sdr.parse_request({"asset": "fx", "sessions": 1}))


class Conversion(unittest.TestCase):
    def test_ecb_then_yahoo(self):
        ecb_rates = {"USD": {"2026-11-20": 1.10, "2026-11-23": 1.12}, "JPY": {"2026-11-23": 168.0}, "CNY": {"2026-11-23": 8.0}}
        bars = {"bars": [("2026-11-23", 0, 0, 0, 32.0, 0, 0)]}
        with mock.patch.object(sdr.ecb, "rates", lambda *_: (ecb_rates, {})), mock.patch.object(sdr.yahoo, "history", lambda *_: bars):
            r = sdr.Rates(date(2026, 11, 20))
            self.assertEqual(r.usd("USD", date(2026, 11, 23)), 1.0)
            self.assertEqual(r.usd("EUR", date(2026, 11, 23)), 1.12)
            self.assertAlmostEqual(r.usd("JPY", date(2026, 11, 23)), 1.12 / 168)
            self.assertAlmostEqual(r.usd("CNH", date(2026, 11, 24)), 1.12 / 8)  # the last fixing before the session
            self.assertAlmostEqual(r.usd("TWD", date(2026, 11, 23)), 1 / 32)
            self.assertIsNone(r.usd("JPY", date(2026, 12, 20)))  # too old
            self.assertIsNone(r.usd("", date(2026, 11, 23)))


class OwnDatabase(unittest.TestCase):
    def test_own_file_under_the_data_dir(self):
        self.assertEqual(sdr.db_path(), config.DATA_DIR / sdr.OWN_DATABASE)
        self.assertEqual(os.path.basename(sdr.OWN_DATABASE), "sdr.sqlite")


if __name__ == "__main__":
    unittest.main()
