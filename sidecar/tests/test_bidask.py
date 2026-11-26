"""bidask.py: which securities have a free bid / ask source and how each answer is read. Fixtures are captures of
2026-11-26 (Coinbase BTC-USD ticker, AwesomeAPI USD-BRL + EUR-USD). No network."""

from _isolation import TMP as _TMP  # noqa: F401

import json
import unittest
from pathlib import Path
from unittest import mock

from personalbb_worker import bidask as B

FIX = Path(__file__).parent / "fixtures" / "bidask"


def fx(name):
    return json.loads((FIX / name).read_text("utf-8"))


class KindTest(unittest.TestCase):
    def test_supported(self):
        self.assertEqual(B.kind_of("BTC-USD.CRYPTO"), ("crypto", "BTC-USD"))
        self.assertEqual(B.kind_of("eth.cr"), ("crypto", "ETH-USD"))
        self.assertEqual(B.kind_of("HL-BTC.PERP"), ("perp", "HL-BTC.PERP"))
        self.assertEqual(B.kind_of("USDBRL"), ("fx", "USDBRL"))
        self.assertEqual(B.kind_of("EURUSD_X.YF"), ("fx", "EURUSD"))
        self.assertEqual(B.kind_of("GBPJPY.FX"), ("fx", "GBPJPY"))
        self.assertEqual(B.kind_of("DOLAR"), ("fx", "USDBRL"))
        self.assertEqual(B.kind_of("AAPL.US"), ("us", "AAPL.US"))
        self.assertEqual(B.kind_of("brk-b.us"), ("us", "BRK-B.US"))

    def test_refused(self):
        for sec in ("PETR4", "IBOV.IDX", "SAP.DE.YF", "BOVA11", "CDI.IDX"):
            with self.assertRaises(B.Unsupported, msg=sec):
                B.kind_of(sec)


class ParseTest(unittest.TestCase):
    def test_coinbase(self):
        r = B.parse_coinbase(fx("coinbase_btc.json"))
        self.assertEqual((r["bid"], r["ask"]), (60435.02, 60435.03))
        self.assertTrue(r["time"].startswith("2026-11-26T16:42"))

    def test_awesome(self):
        d = fx("awesome_usdbrl_eurusd.json")
        r = B.parse_awesome(d, "USDBRL")
        self.assertEqual((r["bid"], r["ask"]), (5.8933, 5.8938))
        self.assertEqual(r["time"], "2026-11-24T17:08:19Z")
        self.assertEqual(B.parse_awesome(d, "EURUSD")["ask"], 1.09698)
        self.assertIsNone(B.parse_awesome(d, "GBPUSD")["bid"])

    def test_memo(self):
        B._memo.clear()
        with mock.patch.object(B, "get_json", return_value=fx("coinbase_btc.json")) as g:
            a = B.bidask("BTC-USD.CRYPTO", now=1000.0)
            b = B.bidask("BTC-USD.CRYPTO", now=1010.0)
            c = B.bidask("BTC-USD.CRYPTO", now=1020.0)
        self.assertEqual(g.call_count, 2)
        self.assertEqual(a["bid"], b["bid"])
        self.assertEqual(c["source"], B.COINBASE)
        B._memo.clear()


# Shape of Alpaca's /v2/stocks/{symbol}/quotes/latest answer (Alpaca Market Data docs).
ALPACA = {"symbol": "AAPL", "quote": {"ap": 231.27, "as": 300, "ax": "V", "bp": 231.25, "bs": 100, "bx": "V", "c": ["R"],
                                      "t": "2026-11-26T16:42:10.123456789Z", "z": "C"}}


class AlpacaTest(unittest.TestCase):
    def test_symbol(self):
        from personalbb_worker.sources import alpaca
        self.assertEqual(alpaca.symbol_of("AAPL.US"), "AAPL")
        self.assertEqual(alpaca.symbol_of("BRK-B.US"), "BRK.B")

    def test_parse(self):
        from personalbb_worker.sources import alpaca
        r = alpaca.parse_quote(ALPACA)
        self.assertEqual((r["bid"], r["ask"], r["bid_size"], r["ask_size"]), (231.25, 231.27, 100, 300))
        self.assertEqual(r["time"], "2026-11-26T16:42:10Z")
        self.assertEqual(r["source"], "Alpaca (IEX)")
        self.assertIsNone(r["note"])
        empty = alpaca.parse_quote({"symbol": "AAPL", "quote": {"ap": 0, "as": 0, "bp": 0, "bs": 0, "t": "2026-11-26T01:00:00Z"}})
        self.assertEqual((empty["bid"], empty["ask"], empty["bid_size"]), (None, None, None))
        self.assertIn("IEX", empty["note"])

    def test_without_key_no_call_and_a_note(self):
        from personalbb_worker.sources import alpaca
        B._memo.clear()
        with mock.patch.object(alpaca, "has_key", return_value=False), mock.patch.object(B, "get_json") as g,                 mock.patch("personalbb_worker.sources.alpaca.get_json") as g2:
            r = B.bidask("MSFT.US", now=1.0)
        g.assert_not_called()
        g2.assert_not_called()
        self.assertIsNone(r["bid"])
        self.assertIn("ALPACA_API_KEY_ID", r["note"])

    def test_with_key_sends_headers_not_url(self):
        from personalbb_worker.sources import alpaca
        B._memo.clear()
        with mock.patch.object(alpaca, "has_key", return_value=True),                 mock.patch.object(alpaca.config, "ALPACA_API_KEY_ID", "kid", create=True),                 mock.patch.object(alpaca.config, "ALPACA_API_SECRET_KEY", "sec", create=True),                 mock.patch("personalbb_worker.sources.alpaca.get_json", return_value=ALPACA) as g:
            r = B.bidask("BRK-B.US", now=2.0)
        url = g.call_args.args[0]
        self.assertIn("/stocks/BRK.B/quotes/latest?feed=iex", url)
        self.assertNotIn("kid", url)
        self.assertEqual(g.call_args.kwargs["headers"], {"APCA-API-KEY-ID": "kid", "APCA-API-SECRET-KEY": "sec"})
        self.assertEqual((r["kind"], r["bid"], r["ask"]), ("us", 231.25, 231.27))


if __name__ == "__main__":
    unittest.main()
