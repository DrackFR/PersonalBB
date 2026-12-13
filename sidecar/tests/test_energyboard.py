"""NRGB: which DTCC commodity rows count as comparable trades, their grouping, and the menu in fixtures mode (offline)."""

import _isolation  # noqa: F401  (pins temp dirs before personalbb_worker is imported)

import csv
import io
import unittest
import zipfile
from datetime import date
from unittest import mock

from personalbb_worker import config, energyboard as B
from personalbb_worker.net import SourceError
from personalbb_worker.sources import sdr_energy as S

U1 = "Underlying asset subtype or underlying contract subtype-Leg 1"
U2 = "Underlying asset subtype or underlying contract subtype-Leg 2"


def row(ident, price="3.5", **over):
    base = {"Dissemination Identifier": ident, "Original Dissemination Identifier": "", "Action type": "NEWT", "Event type": "TRAD",
            "Product name": "Commodity:Energy:NatGas:Swap:Cash", "Execution Timestamp": f"2026-12-10T1{ident[-1]}:00:00Z",
            "Expiration Date": "2027-01-29", "Platform identifier": "XOFF", "Price": price, "Price unit of measure": "MBTU",
            "Price currency": "USD", "Total notional quantity-Leg 1": "10,000", "Quantity unit of measure-Leg 1": "MBTU",
            "Underlier ID-Leg 1": "Natural Gas", U1: "NATURAL GAS-NYMEX", U2: "", "Package indicator": "FALSE",
            "Post-priced swap indicator": "false"}
    return {**base, **over}


def zipped(rows):
    text = io.StringIO()
    w = csv.DictWriter(text, fieldnames=list(rows[0]))
    w.writeheader()
    w.writerows(rows)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("CFTC_CUMULATIVE_COMMODITIES_2026_12_10.csv", text.getvalue())
    return out.getvalue()


class Trades(unittest.TestCase):
    def test_only_comparable_new_trades_are_grouped(self):
        rows = [row("a1", "3.50"), row("a2", "3.70", **{"Total notional quantity-Leg 1": "5,000+"}), row("a3", "3.60"),
                row("x1", "9", **{"Price unit of measure": "ACCY"}), row("x2", "9", **{"Price currency": ""}),
                row("x3", "-0.2"), row("x4", "9", **{"Package indicator": "TRUE"}),
                row("x5", "9", **{U2: "NATURAL GAS-TTF"}),  # a spread between two underliers
                row("x6", "9", **{"Product name": "Commodity:Energy:NatGas:Option:Cash"}),
                row("x7", "9", **{"Product name": "Commodity:Metals:Precious:Swap:Cash"}),
                row("x8", "9", **{"Event type": "ETRM"}), row("x9", "9"),
                row("y1", "9", **{"Action type": "EROR", "Original Dissemination Identifier": "x9"})]
        got = S.parse(zipped(rows))
        self.assertEqual(got["kept"], 3)
        self.assertEqual(got["left_out"], 5)  # ACCY, no currency, negative, package, spread
        (g,) = got["groups"]
        self.assertEqual((g["product"], g["unit"], g["month"], g["trades"]), ("NATURAL GAS-NYMEX", "MMBtu", "2027-01", 3))
        self.assertEqual((g["median"], g["low"], g["high"], g["last"]), (3.6, 3.5, 3.7, 3.6))
        self.assertEqual((g["volume"], g["capped"], g["venues"]), (25000.0, True, ["XOFF"]))

    def test_underlier_falls_back_to_the_general_name(self):
        got = S.parse(zipped([row("b1", **{U1: "", "Underlier ID-Leg 1": "Heating Oil"})]))
        self.assertEqual(got["groups"][0]["product"], "Heating Oil")

    def test_bad_file(self):
        with self.assertRaises(SourceError):
            S.parse(b"not a zip")
        with self.assertRaises(SourceError):
            S.parse(zipped([{"Something": "else"}]))

    def test_latest_compares_with_the_day_before_and_skips_missing_days(self):
        def day(d):
            if d == date(2026, 12, 11):
                raise SourceError(S.SOURCE, "no file", 404)
            price = 4.0 if d == date(2026, 12, 10) else 3.2
            return {"groups": S.groups(S.trades([row("c1", str(price))])[0]), "kept": 1, "left_out": 0}, "t", False
        with mock.patch.object(S, "day", side_effect=day), mock.patch.object(config, "MODE", "live"):
            got = S.latest(date(2026, 12, 12))
        self.assertEqual((got["date"], got["previous_date"]), ("2026-12-10", "2026-12-09"))
        self.assertEqual(got["groups"][0]["chg_pct"], 25.0)


class Menu(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(config, "MODE", "fixtures")
        p.start()
        self.addCleanup(p.stop)

    def test_menu_and_tape_in_fixtures(self):
        menu = B.h_nrgb({})
        by = {c["id"]: c["rows"] for c in menu["contributors"]}
        self.assertEqual(list(by), [p[0] for p in B.PAGES])
        for cid in ("eia", "nymex", "ice", "b3"):
            self.assertTrue(by[cid], (cid, menu["errors"]))
        self.assertTrue(all(r["price"] is not None and r["unit"] for rows in by.values() for r in rows))
        tape = B.h_otc({})
        self.assertTrue(tape["rows"])
        self.assertIsNotNone(tape["rows"][0]["chg_pct"])
        for out in (menu, tape):
            self.assertTrue(out["fixture"])

    def test_one_source_down_leaves_the_others(self):
        with mock.patch.object(B.mkts, "cbio_trades", side_effect=SourceError("B3", "down")):
            menu = B.h_nrgb({})
        self.assertEqual(next(c for c in menu["contributors"] if c["id"] == "b3")["rows"], [])
        self.assertIn("B3: down", menu["errors"])


if __name__ == "__main__":
    unittest.main()
