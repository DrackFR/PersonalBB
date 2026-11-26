"""GMM: ranking, bond sign convention, FX inversion, DI1 / Tesouro IPCA+ changes (1 session only), JGB month
boundary, crypto filter and chart links, broken quotes, partial failures, payload cadence; periods (1M/YTD/1Y
from the same base date, never mixed windows), sparklines, the stocks column and Hyperliquid perps
(no network: every source is mocked)."""

from _isolation import TMP as _TMP  # noqa: F401

import json
import time
import unittest
from datetime import date, timedelta
from unittest import mock

from personalbb_worker import commodities, config, curves, futures, gmm as G, store
from personalbb_worker.net import SourceError
from personalbb_worker.sources import brapi_futures as B
from personalbb_worker.sources import damodaran as DAM
from personalbb_worker.sources import hyperliquid as HL

# The CDS strip (sources/damodaran.py) rides on every /api/gmm answer: no network in tests, so it answers "unavailable".
_NO_CDS = mock.patch.object(DAM, "cds", side_effect=SourceError("Damodaran Online", "no network in tests"))


def setUpModule():
    _NO_CDS.start()


def tearDownModule():
    _NO_CDS.stop()


def _board(d):
    return {k: v for k, v in d.items() if k != "cds"}


def _tile(tid, rank):
    return {"id": tid, "rank": rank, "move": rank}


def _q(last, prev=None, pct=None, chg=None):
    return {"last": last, "prev": prev, "pct": pct, "chg": chg, "time": "2026-10-29T17:00:00.000Z"}


def _table(tenors, today_vals, prev_vals):
    d0, d1 = (date.today() - timedelta(days=1)).isoformat(), date.today().isoformat()
    return curves.compare_table(tenors, {d0: prev_vals, d1: today_vals})


def _vertex(du, rate, chg_bp, day="2026-10-28", chg_from="2026-10-27"):
    return {"symbol": f"V{du}", "du": du, "rate": rate, "chg_bp": chg_bp, "date": day, "chg_from": chg_from}


def _wm_quotes(syms):
    return {s: _q(100.0, prev=100.0 / (1 + (0.01 * ((i % 7) - 3)))) for i, s in enumerate(syms)}


def _clear_kv():
    conn = store.db()
    conn.execute("DELETE FROM kv WHERE k LIKE 'gmm:%' OR k LIKE 'curve:%' OR k LIKE 'hl:%' OR k LIKE 'wei:hist:%'")
    conn.commit()
    HL._reset_budget()


def _daily(today, start_px, end_px, days=400):
    """[(date, close)] for `days` calendar days ending yesterday, linear from start_px to end_px."""
    out = []
    for i in range(days, 0, -1):
        d = today - timedelta(days=i)
        out.append((d.isoformat(), start_px + (end_px - start_px) * (days - i) / (days - 1)))
    return out


class PureTest(unittest.TestCase):
    def test_rank_top_and_bottom_without_zero(self):
        tiles = [_tile(str(i), r) for i, r in enumerate([3.1, -0.5, 0.0, 1.2, -2.4, 0.7, 2.0, 0.1, 0.4, -0.1, 0.2, 0.3, 0.05, 0.6])]
        up, down = G.rank(tiles)
        self.assertEqual(G.N, 8)
        self.assertEqual([x["rank"] for x in up], [3.1, 2.0, 1.2, 0.7, 0.6, 0.4, 0.3, 0.2])  # 8 of 10 risers
        self.assertEqual([x["rank"] for x in down], [-2.4, -0.5, -0.1])  # only three fell: no padding with risers
        self.assertNotIn("2", [x["id"] for x in up + down])  # unchanged is neither up nor down
        self.assertEqual(len(G.rank(tiles, n=5)[0]), 5)

    def test_bond_sign_convention(self):
        # Bloomberg's Greece 10Y: −46.3 bp to 7.140 % is a "Most Up" tile (price up), yield −6.09 %.
        t = G.bond_tile("GR10Y", "Grécia 10A", "Greece 10Y", 7.140, -46.3, "2026-10-28", "src", "YIELDS")
        self.assertEqual((t["unit"], t["move"], t["state"]), ("bp", -46.3, "c"))
        self.assertAlmostEqual(t["rank"], 46.3)
        self.assertAlmostEqual(t["chg_pct"], -6.09, places=2)
        self.assertAlmostEqual(t["chg"], -0.463)
        up, down = G.rank([t, G.bond_tile("IT30Y", "x", "x", 3.426, 9.9, None, "src", "YIELDS")])
        self.assertEqual(up[0]["id"], "GR10Y")
        self.assertEqual(down[0]["id"], "IT30Y")
        self.assertIsNone(G.bond_tile("X", "x", "x", 4.0, None, None, "s", "c"))

    def test_day_change_prefers_previous_close(self):
        last, chg, pct = G.day_change(_q(6.6504, prev=6.6551, pct=-0.0007, chg=0))  # brapi rounds FX change to 0.00
        self.assertAlmostEqual(chg, 6.6504 - 6.6551)
        self.assertAlmostEqual(pct, 6.6504 / 6.6551 - 1)
        last, chg, pct = G.day_change(_q(100.0, pct=0.01))
        self.assertAlmostEqual(chg, 100 - 100 / 1.01)
        self.assertIsNone(G.day_change(_q(None, prev=1.0)))
        self.assertIsNone(G.day_change(_q(5.0)))  # neither previous close nor change
        self.assertIsNone(G.day_change(None))

    def test_broken_prices_give_no_tile(self):
        # A zero (or negative) price is a broken quote, not a −100 % move; it must not raise either.
        self.assertIsNone(G.day_change(_q(0.0, prev=1450.0)))
        self.assertIsNone(G.day_change(_q(0.0, pct=-1.0)))
        self.assertIsNone(G.day_change(_q(-1.0, pct=0.01)))
        self.assertIsNone(G.day_change(_q(5.0, prev=-2.0)))
        self.assertIsNotNone(G.day_change(_q(5.0, prev=0.0, pct=0.01)))  # prev 0 = missing: brapi's change fields
        self.assertIsNone(G.quote_tile("^MERV", "x", "x", _q(0.0, prev=2848945.2), G.BRAPI, "WEI"))
        self.assertEqual(G.fx_column({"USDARS=X": _q(0.0, prev=1450.0), "EURUSD=X": _q(1.1, prev=1.0)})[0]["id"], "EURUSD=X")

    def test_fx_inversion(self):
        jpy = G.fx_tile("USDJPY=X", "Japão Iene", "Japan Yen", _q(157.0, prev=158.0))
        self.assertAlmostEqual(jpy["move"], (158.0 / 157.0 - 1) * 100)  # USDJPY down = yen up
        self.assertGreater(jpy["rank"], 0)
        self.assertAlmostEqual(jpy["chg"], -1.0)  # last / chg stay in the quote's convention
        self.assertAlmostEqual(jpy["last"], 157.0)
        eur = G.fx_tile("EURUSD=X", "Euro", "Euro", _q(1.10, prev=1.12))
        self.assertAlmostEqual(eur["move"], (1.10 / 1.12 - 1) * 100)  # xxxUSD: no inversion
        brl = G.fx_tile("USDBRL=X", "Brasil Real", "Brazil Real", _q(5.40, prev=5.30))
        self.assertLess(brl["move"], 0)
        self.assertEqual((brl["sec"], brl["cmd"]), ("USDBRL.FX", "USDBRL.FX CHART"))
        self.assertEqual(eur["cmd"], "CROSS")

    def test_quote_tile_and_commands(self):
        t = G.quote_tile("^GSPC", "EUA S&P 500", "US S&P 500", _q(6000.0, prev=5900.0), G.BRAPI, *G.equity_cmd("^GSPC"))
        self.assertAlmostEqual(t["move"], (6000 / 5900 - 1) * 100)
        self.assertEqual((t["unit"], t["state"], t["cmd"], t["sec"]), ("%", "d", "^GSPC TRA 1Y", None))
        self.assertEqual(t["asof"], "2026-10-29T17:00:00.000Z")
        self.assertEqual(G.equity_cmd("^BVSP"), ("IBOV.IDX CHART", "IBOV.IDX"))
        self.assertEqual(G.equity_cmd("FTSEMIB.MI"), ("WEI", None))

    def test_curve_tiles(self):
        tenors = [["2 Yr", 2.0], ["10 Yr", 10.0], ["30 Yr", 30.0]]
        t = _table(tenors, [4.00, 4.20, None], [4.05, 4.10, 4.50])
        tiles = G.curve_tiles(t, "US", "EUA", "US", (2, 5, 10, 30), "US Treasury", "CURVE US")
        self.assertEqual([x["id"] for x in tiles], ["US2Y", "US10Y"])  # no 5Y tenor, no 30Y value today
        self.assertAlmostEqual(tiles[0]["move"], -5.0)
        self.assertAlmostEqual(tiles[1]["move"], 10.0)
        self.assertEqual((tiles[1]["name"], tiles[1]["name_en"]), ("EUA 10A", "US 10Y"))
        self.assertEqual(tiles[0]["asof"], date.today().isoformat())

    def test_consecutive_sessions(self):
        self.assertTrue(G.consecutive("2026-10-27", "2026-10-28"))
        self.assertTrue(G.consecutive("2026-10-23", "2026-10-26"))      # Fri → Mon
        self.assertFalse(G.consecutive("2026-10-23", "2026-10-28"))     # two sessions skipped
        self.assertTrue(G.consecutive("2026-11-19", "2026-11-23"))      # Consciência Negra (Fri 20) in between
        self.assertTrue(G.consecutive("2026-12-23", "2026-12-28"))      # Dec 24 (no B3 session) and Christmas
        self.assertFalse(G.consecutive("2026-10-28", "2026-10-28"))
        self.assertFalse(G.consecutive(None, "2026-10-28"))
        self.assertFalse(G.consecutive("2026-10-29", "2026-10-28"))

    def test_di_tiles(self):
        di = [_vertex(252, 14.0, -10.0), _vertex(504, 13.5, -5.0), _vertex(1260, 13.0, 2.0), _vertex(2520, 13.2, 4.0)]
        c = {"di": di, "date": "2026-10-28", "source": "B3"}
        tiles = {x["id"]: x for x in G.di_tiles(c)}
        self.assertEqual(set(tiles), {"DI1Y", "DI2Y", "DI5Y", "DI10Y"})
        self.assertAlmostEqual(tiles["DI1Y"]["last"], 14.0)  # on a vertex: the vertex itself
        self.assertAlmostEqual(tiles["DI1Y"]["move"], -10.0)
        self.assertAlmostEqual(tiles["DI10Y"]["move"], 4.0)
        self.assertEqual((tiles["DI2Y"]["cmd"], tiles["DI2Y"]["source"], tiles["DI2Y"]["asof"]), ("CURVE BR", "B3", "2026-10-28"))
        # A vertex without a previous settlement drops out of BOTH curves: 2Y is then 1Y–5Y on each side.
        di[1]["chg_bp"] = None
        two = {x["id"]: x for x in G.di_tiles(c)}["DI2Y"]
        a = G.interp([(252, 14.0), (1260, 13.0)], 504)
        b = G.interp([(252, 14.1), (1260, 12.98)], 504)
        self.assertAlmostEqual(two["move"], (a - b) * 100)
        # So does one whose Δ is measured from an older session (a gap in the stored bars) or that did not settle
        # on the latest session: the same interpolation results.
        di[1].update(chg_bp=-5.0, chg_from="2026-10-23")
        self.assertAlmostEqual({x["id"]: x for x in G.di_tiles(c)}["DI2Y"]["move"], (a - b) * 100)
        di[1].update(chg_from="2026-10-27", date="2026-10-27")
        self.assertAlmostEqual({x["id"]: x for x in G.di_tiles(c)}["DI2Y"]["move"], (a - b) * 100)
        di[0]["chg_from"] = "2026-10-26"  # nothing at or before 1 year with a 1-session Δ: no 1Y tile (no extrapolation)
        self.assertNotIn("DI1Y", [x["id"] for x in G.di_tiles(c)])
        self.assertEqual([x["id"] for x in G.di_tiles({"date": "2026-10-28", "di": [_vertex(252, 14.0, 1.0)]})], ["DI1Y"])
        self.assertEqual(G.di_tiles({"di": [], "date": "2026-10-28"}), [])

    def test_di_curve_fetches_missing_history(self):
        def board(chg_bp, chg_from):
            return {"date": "2026-10-28", "source": "s", "di": [
                {"symbol": f"DI1F{y}", "du": du, "rate": 14.0, "chg_bp": chg_bp, "date": "2026-10-28", "chg_from": chg_from}
                for y, du in ((27, 50), (28, 300), (29, 550), (31, 1100), (33, 1500), (36, 2400), (37, 2700))]}
        bare, gap, full = board(None, None), board(100.0, "2026-10-23"), board(1.0, "2026-10-27")
        for first in (bare, gap):  # no stored previous bar, or one from several sessions back
            with mock.patch.object(config, "BRAPI_TOKEN", "test"), \
                    mock.patch.object(G, "_di_board", side_effect=[first, full]) as br, \
                    mock.patch.object(G.brapi_futures, "history", side_effect=[None, SourceError("brapi", "x")] + [None] * 6) as h:
                c = G._di_curve()
            self.assertIs(c, full)
            self.assertEqual(br.call_count, 2)
            # bracketing 252/504/1260/2520 DU: F27|F28, F28|F29, F31|F33, F36|F37 — fetched once each, a failure skipped
            self.assertEqual(sorted(x.args[0] for x in h.call_args_list),
                             ["DI1F27", "DI1F28", "DI1F29", "DI1F31", "DI1F33", "DI1F36", "DI1F37"])
        with mock.patch.object(config, "BRAPI_TOKEN", "test"), mock.patch.object(G, "_di_board", return_value=full), \
                mock.patch.object(G.brapi_futures, "history", side_effect=AssertionError("nothing to backfill")):
            self.assertIs(G._di_curve(), full)

    def test_interp_no_extrapolation(self):
        self.assertIsNone(G.interp([(252, 14.0)], 504))
        self.assertAlmostEqual(G.interp([(252, 14.0), (504, 13.0)], 504), 13.0)

    def test_ipca_tile(self):
        pts = [{"date": "2026-10-27", "buy_rate": 7.50}, {"date": "2026-10-28", "buy_rate": 7.45},
               {"date": "2026-10-29", "buy_rate": 7.42}]
        t = G.ipca_tile({"maturity": "2035-05-15"}, pts, "brapi Pro (Tesouro Direto)")
        self.assertEqual((t["id"], t["name"]), ("IPCA2035", "Tesouro IPCA+ 2035"))
        self.assertAlmostEqual(t["move"], -3.0)
        self.assertEqual(t["asof"], "2026-10-29")
        self.assertIsNone(G.ipca_tile({"maturity": "2035-05-15"}, pts[:1], "s"))
        # The previous base date is missing (no rate on 10-28, or not stored): no "1-day" change over two days.
        pts[1]["buy_rate"] = None
        self.assertIsNone(G.ipca_tile({"maturity": "2035-05-15"}, pts, "s"))
        self.assertIsNone(G.ipca_tile({"maturity": "2035-05-15"}, [pts[0], pts[2]], "s"))
        fri_mon = [{"date": "2026-10-23", "buy_rate": 7.50}, {"date": "2026-10-26", "buy_rate": 7.40}]
        self.assertAlmostEqual(G.ipca_tile({"maturity": "2035-05-15"}, fri_mon, "s")["move"], -10.0)

    def test_ipca_tiles_notes_and_stale_history(self):
        td = {"titles": [{"symbol": "tesouro-ipca-2029", "name": "Tesouro IPCA+", "maturity": "2029-05-15"},
                         {"symbol": "tesouro-ipca-2035", "name": "Tesouro IPCA+", "maturity": "2035-05-15"}]}
        hist = {"tesouro-ipca-2029": {"points": [{"date": "2026-10-20", "buy_rate": 7.0}, {"date": "2026-10-28", "buy_rate": 7.4}],
                                      "stale": True, "error": "brapi Pro (Tesouro Direto): HTTP 503"},
                "tesouro-ipca-2035": {"points": [{"date": "2026-10-27", "buy_rate": 7.3}, {"date": "2026-10-28", "buy_rate": 7.2}],
                                      "stale": False, "error": None}}
        notes, errors = [], {}
        with mock.patch.object(G.brapi_tesouro, "titles", return_value=td), \
                mock.patch.object(G.brapi_tesouro, "history", side_effect=lambda sym, start: hist[sym]):
            tiles = G._ipca_tiles(notes, errors)
        self.assertEqual([x["id"] for x in tiles], ["IPCA2035"])
        self.assertEqual(errors, {"Tesouro Direto (histórico)": "brapi Pro (Tesouro Direto): HTTP 503"})
        self.assertTrue(any("2029" in n["pt"] and not n.get("error") for n in notes))
        hist["tesouro-ipca-2035"]["points"].pop(0)
        with mock.patch.object(G.brapi_tesouro, "titles", return_value=td), \
                mock.patch.object(G.brapi_tesouro, "history", side_effect=lambda sym, start: hist[sym]):
            self.assertRaises(LookupError, G._ipca_tiles, [], {})

    def test_crypto_filter_and_chart_links(self):
        rows = [{"symbol": "BTC", "name": "Bitcoin", "price": 100000.0, "r24h": 0.02, "updated": "2026-10-29T18:03:43.000Z"},
                {"symbol": "USDT", "name": "Tether", "price": 1.0, "r24h": 0.0001},
                {"symbol": "STETH", "name": "Lido Staked Ether", "price": 3000.0, "r24h": 0.03},
                {"symbol": "WEETH", "name": "Wrapped eETH", "price": 3200.0, "r24h": 0.03},
                {"symbol": "NEWUSD", "name": "New Dollar", "price": 0.999, "r24h": 0.0002},
                {"symbol": "FIGR_HELOC", "name": "Figure Heloc", "price": 1.054, "r24h": 0.0247},
                {"symbol": "NEWFUND", "name": "Some Asset Manager AAA CLO Fund", "price": 1.06, "r24h": 0.011},
                {"symbol": "TBILLX", "name": "Short Duration US Government Securities", "price": 11.2, "r24h": 0.009},
                {"symbol": "ETH", "name": "Ethereum", "price": 3000.0, "r24h": -0.04},
                {"symbol": "RAIN", "name": "Rain", "price": 0.0064, "r24h": -0.0747},
                {"symbol": "XYZ", "name": "No Price", "price": None, "r24h": 0.1}]
        tiles = G.crypto_tiles(rows, chartable={"BTC", "ETH"})
        self.assertEqual([x["id"] for x in tiles], ["BTC", "ETH", "RAIN"])
        btc, eth, rain = tiles
        self.assertAlmostEqual(eth["move"], -4.0)
        self.assertAlmostEqual(eth["chg"], 3000 - 3000 / 0.96)
        self.assertEqual((eth["cmd"], eth["sec"]), ("ETH-USD.CRYPTO CHART", "ETH-USD.CRYPTO"))
        self.assertEqual((rain["cmd"], rain["sec"]), ("CRYPTO", None))  # no exchange pair the worker can chart
        self.assertEqual((btc["asof"], eth["asof"]), ("2026-10-29T18:03:43.000Z", None))  # never a made-up time
        self.assertEqual(len(G.crypto_tiles(rows, n=1)), 1)
        self.assertEqual(G.crypto_tiles(rows[:1])[0]["cmd"], "CRYPTO")  # unknown chartability: no chart link


class LoadingTest(unittest.TestCase):
    def setUp(self):
        _clear_kv()

    def test_chartable_coins(self):
        products = [{"id": "BTC-USD", "base_currency": "BTC", "quote_currency": "USD", "status": "online", "trading_disabled": False},
                    {"id": "HYPE-USD", "base_currency": "HYPE", "quote_currency": "USD", "status": "online", "trading_disabled": False},
                    {"id": "OLD-USD", "base_currency": "OLD", "quote_currency": "USD", "status": "delisted", "trading_disabled": True},
                    {"id": "RAIN-EUR", "base_currency": "RAIN", "quote_currency": "EUR", "status": "online", "trading_disabled": False}]
        with mock.patch.object(G, "get_json", return_value=products) as gj:
            got = G.chartable_coins()
            self.assertEqual(G.chartable_coins(), got)  # cached for a day: one request
        self.assertEqual(gj.call_count, 1)
        self.assertIn("HYPE", got)
        self.assertIn("BNB", got)  # Binance's plain-USD pairs
        self.assertFalse({"OLD", "RAIN"} & got)
        _clear_kv()
        with mock.patch.object(G, "get_json", side_effect=SourceError("Coinbase", "HTTP 503")):
            self.assertEqual(G.chartable_coins(), G.CHARTABLE_FALLBACK)
        with mock.patch.object(G, "get_json", return_value={"message": "unexpected"}):
            self.assertEqual(G.chartable_coins(), G.CHARTABLE_FALLBACK)

    _MOF_HIST = ("Interest Rate,,,,,(Unit : %)\nDate,1Y,2Y,5Y,10Y,30Y\n1974/9/24,10.327,9.362,8.348,-,-\n"
                 "2026/10/29,1.7,1.95,2.40,3.06,4.10\n2026/10/30,1.7,1.96,2.42,3.08,4.12\n")

    def _jgb(self, rows, hist=_MOF_HIST):
        notes = []
        jgb = {"tenors": [["1Y", 1.0], ["2Y", 2.0], ["5Y", 5.0], ["10Y", 10.0], ["30Y", 30.0], ["40Y", 40.0]], "rows": rows}
        with mock.patch.object(G.jgb_boe, "jgb", return_value=jgb), \
                mock.patch.object(G, "get_bytes", return_value=hist.encode()) as gb:
            tiles = G.curve_tiles(G._jgb_table(notes), "JP", "Japão", "Japan", (2, 5, 10, 30), "MoF Japan", "YIELDS")
        return tiles, notes, gb

    def test_jgb_first_business_day_of_month(self):
        # MoF's month file has a single date: the previous date comes from the historical file (last day of October).
        tiles, notes, gb = self._jgb({"2026-11-02": [1.7, 1.90, 2.45, 3.10, 4.15, 4.2]})
        self.assertEqual(gb.call_count, 1)
        self.assertEqual(notes, [])
        t = {x["id"]: x for x in tiles}
        self.assertEqual(set(t), {"JP2Y", "JP5Y", "JP10Y", "JP30Y"})
        self.assertAlmostEqual(t["JP2Y"]["move"], -6.0)
        self.assertAlmostEqual(t["JP30Y"]["move"], 3.0)
        self.assertEqual(t["JP10Y"]["asof"], "2026-11-02")
        # Later in the month: the month file alone, no historical download.
        _clear_kv()
        tiles, notes, gb = self._jgb({"2026-11-02": [1.7, 1.90, 2.45, 3.10, 4.15, 4.2], "2026-11-04": [1.7, 1.92, 2.45, 3.10, 4.15, 4.2]})
        self.assertEqual(gb.call_count, 0)
        self.assertAlmostEqual({x["id"]: x for x in tiles}["JP2Y"]["move"], 2.0)

    def test_jgb_historical_file_not_updated_yet(self):
        stale = self._MOF_HIST.replace("2026/10/", "2026/9/")
        tiles, notes, _ = self._jgb({"2026-11-02": [1.7, 1.90, 2.45, 3.10, 4.15, 4.2]}, stale)
        self.assertEqual(tiles, [])  # never a September → November change shown as one day
        self.assertEqual(len(notes), 1)
        self.assertIn("2026-11-02", notes[0]["en"])
        _clear_kv()
        tiles, notes, _ = self._jgb({})
        self.assertEqual((tiles, len(notes)), ([], 1))

    def test_month_before(self):
        self.assertTrue(G._month_before("2026-10-30", "2026-11-02"))
        self.assertTrue(G._month_before("2025-12-30", "2026-01-05"))
        self.assertFalse(G._month_before("2026-09-30", "2026-11-02"))

    def test_board_and_quote_carry_dates(self):
        # futures.board: the date each Δ is measured from; commodities.parse_quote: brapi's quote time.
        di = [{"symbol": "DI1F28", "root": "DI1", "quotation_type": "rate", "expiry": "2028-01-03", "date": "2026-10-28",
               "settle_rate": 0.14, "settle": None}]
        rows = futures.board("DI1", di, prev=lambda s, d: {"date": "2026-10-23", "settle_rate": 0.13})["rows"]
        self.assertEqual(rows[0]["chg_from"], "2026-10-23")
        self.assertAlmostEqual(rows[0]["chg_bp"], 100.0)
        self.assertIsNone(futures.board("DI1", di, prev=lambda s, d: None)["rows"][0]["chg_from"])
        dol = [{"symbol": "DOLX26", "root": "DOL", "quotation_type": "price", "expiry": "2026-11-03", "date": "2026-10-28",
                "settle": 5400.0, "multiplier": 50}]
        self.assertEqual(futures.board("DOL", dol, prev=lambda s, d: {"date": "2026-10-27", "settle": 5380.0})["rows"][0]["chg_from"],
                         "2026-10-27")
        q = commodities.parse_quote({"symbol": "CL=F", "regularMarketPrice": 60.0, "regularMarketPreviousClose": 59.0,
                                     "regularMarketTime": "2026-10-30T20:59:58.000Z"})
        self.assertEqual(q["time"], "2026-10-30T20:59:58.000Z")


class DiGapTest(unittest.TestCase):
    """The app last stored DI1 settlements three sessions ago and is opened again: the 1-day Δ must compare the
    latest session with the one right before it (backfilled from the contract history), not with the old bars."""

    def setUp(self):
        _clear_kv()
        s = date(2041, 10, 28)
        while not futures.is_trading_day(s):
            s += timedelta(days=1)
        self.session, self.prev, old = s, futures.add_trading_days(s, -1), futures.add_trading_days(s, -3)
        y = s.year
        self.syms = [futures.symbol("DI1", y + 1, 7)] + [futures.symbol("DI1", y + k, 1) for k in (2, 3, 5, 6, 10, 11)]
        conn = B._db()
        conn.execute(f"DELETE FROM brapi_fut_bar WHERE symbol IN ({','.join('?' * len(self.syms))})", self.syms)
        conn.commit()
        for sym in self.syms:
            B._put_bars(sym, "DI1", "rate", [{"date": old.isoformat(), "settle_rate": 0.13}], "test")
        self.ts = {"contracts": [{"symbol": sym, "root": "DI1", "quotation_type": "rate", "expiry": futures.expiry_for(sym).isoformat(),
                                  "date": s.isoformat(), "settle_rate": 0.14, "settle": None} for sym in self.syms],
                   "source": B.SOURCE, "stale": False}

    def _backfill(self, sym, *a, **k):
        B._put_bars(sym, "DI1", "rate", [{"date": self.prev.isoformat(), "settle_rate": 0.139}], "test")
        return {}

    def _tiles(self, history):
        with mock.patch.object(config, "BRAPI_TOKEN", "test"), \
                mock.patch.object(G.brapi_futures, "term_structure", return_value=self.ts), \
                mock.patch.object(G.brapi_futures, "history", side_effect=history) as h:
            notes = []
            try:
                return G._di(notes), notes, h
            except LookupError:
                return None, notes, h

    def test_gap_is_backfilled(self):
        tiles, notes, h = self._tiles(self._backfill)
        self.assertEqual({x["id"] for x in tiles}, {"DI1Y", "DI2Y", "DI5Y", "DI10Y"})
        for x in tiles:
            self.assertAlmostEqual(x["move"], 10.0, places=6)  # 13.9 % → 14 %, not 13 % → 14 % (+100 bp)
            self.assertEqual(x["asof"], self.session.isoformat())
        self.assertEqual(sorted(c.args[0] for c in h.call_args_list), sorted(self.syms))
        self.assertEqual(notes, [])
        again, _, h2 = self._tiles(AssertionError("already stored"))
        self.assertEqual(len(again), 4)

    def test_gap_without_history_gives_no_tiles(self):
        tiles, _, h = self._tiles(SourceError("brapi", "HTTP 500"))
        self.assertIsNone(tiles)  # → "B3 DI1: sem ajuste do pregão anterior …" note, never a 3-session move
        self.assertGreater(h.call_count, 0)


class HandlerTest(unittest.TestCase):
    def setUp(self):
        _clear_kv()

    def _patches(self, **over):
        cm = {s: _q(50.0, prev=49.0) for _, _, _, items in G.commodities.GROUPS for s, *_ in items}
        cm["NG=F"] = _q(3.0, prev=3.2)
        tenors = [["2 Yr", 2.0], ["5 Yr", 5.0], ["10 Yr", 10.0], ["30 Yr", 30.0]]
        d0, d1 = (date.today() - timedelta(days=1)).isoformat(), date.today().isoformat()
        us = {"tenors": tenors, "rows": {d0: [3.6, 3.7, 4.0, 4.4], d1: [3.5, 3.7, 4.1, 4.6]}}
        eu = {"tenors": tenors, "rows": {d0: [2.1, 2.25, 2.55, 3.0], d1: [2.0, 2.2, 2.6, 3.0]}}
        jgb = {"tenors": [["2Y", 2.0], ["10Y", 10.0]], "rows": {"2026-10-27": [0.9, 1.6], "2026-10-28": [0.92, 1.58]}}
        boe = {"tenors": [["IUDSNZC", 5.0], ["IUDMNZC", 10.0]], "rows": {"2026-10-27": [4.0, 4.5], "2026-10-28": [3.9, 4.6]}}
        di = {"date": "2026-10-28", "source": "brapi Pro (futuros)",
              "di": [_vertex(252, 14.0, -3.0), _vertex(2520, 13.0, 6.0)]}
        td = {"titles": [{"symbol": "tesouro-ipca-2035", "name": "Tesouro IPCA+", "maturity": "2035-05-15"},
                         {"symbol": "tesouro-renda-2060", "name": "Tesouro Renda+ Aposentadoria Extra", "maturity": "2060-12-15"}]}
        hist = {"points": [{"date": "2026-10-27", "buy_rate": 7.30}, {"date": "2026-10-28", "buy_rate": 7.38}]}
        coins = [{"symbol": "BTC", "name": "Bitcoin", "price": 100000.0, "r24h": 0.02, "updated": "2026-10-29T18:00:00.000Z"},
                 {"symbol": "ETH", "name": "Ethereum", "price": 3000.0, "r24h": -0.04, "updated": "2026-10-29T18:00:00.000Z"}]
        p = {"wm": mock.patch.object(G.worldmarkets, "quotes", side_effect=_wm_quotes),
             "cm": mock.patch.object(G.commodities, "quotes", return_value=cm),
             "us": mock.patch.object(G, "_us_rows", return_value=us),
             "eu": mock.patch.object(G, "_eu_rows", return_value=eu),
             "jp": mock.patch.object(G.jgb_boe, "jgb", return_value=jgb),
             "uk": mock.patch.object(G.jgb_boe, "gilts", return_value=boe),
             "br": mock.patch.object(G, "_di_board", return_value=di),
             "bf": mock.patch.object(G.brapi_futures, "history", side_effect=AssertionError("no network in tests")),
             "td": mock.patch.object(G.brapi_tesouro, "titles", return_value=td),
             "th": mock.patch.object(G.brapi_tesouro, "history", return_value=hist),
             "cg": mock.patch.object(G.coingecko, "markets", return_value=coins),
             "cb": mock.patch.object(G, "chartable_coins", return_value={"BTC"}),
             "cgh": mock.patch.object(G, "_cg_hourly", return_value={"BTC": [99000.0 + i for i in range(168)]}),
             "hist": mock.patch.object(G, "histories", side_effect=lambda syms, need=None: ({s: _daily(date.today(), 90.0, 99.0) for s in syms}, {})),
             "hlm": mock.patch.object(G.hl, "markets", side_effect=AssertionError("no Hyperliquid in official 1D")),
             "hlc": mock.patch.object(G.hl, "candles", side_effect=AssertionError("no Hyperliquid in official 1D")),
             "net": mock.patch.object(G, "get_bytes", side_effect=AssertionError("no network in tests")),
             "gj": mock.patch.object(G, "get_json", side_effect=AssertionError("no network in tests")),
             "tok": mock.patch.object(config, "BRAPI_TOKEN", "test")}
        p.update(over)
        return p

    def _run(self, q=None, **over):
        ps = self._patches(**over)
        for x in ps.values():
            x.start()
        try:
            return G.h_gmm(q or {})
        finally:
            for x in ps.values():
                x.stop()

    def test_full_payload(self):
        out = self._run()
        cols = {c["id"]: c for c in out["columns"]}
        self.assertEqual(list(cols), ["equity", "stocks", "commodities", "fx", "bonds", "crypto"])
        self.assertEqual((out["period"], out["src"]), ("1D", "official"))
        for c in cols.values():
            self.assertLessEqual(len(c["up"]), 8)
            self.assertLessEqual(len(c["down"]), 8)
            self.assertFalse(c["perp"])
            self.assertTrue(all(not x["perp"] and x["period"] == "1D" for x in c["up"] + c["down"]))
            self.assertTrue(all(x["rank"] > 0 for x in c["up"]) and all(x["rank"] < 0 for x in c["down"]))
            self.assertEqual([x["rank"] for x in c["up"]], sorted((x["rank"] for x in c["up"]), reverse=True))
        bonds = cols["bonds"]
        self.assertEqual(bonds["unit"], "bp")
        self.assertTrue(all(x["move"] < 0 for x in bonds["up"]))  # Most Up = yields down
        ids = {x["id"] for x in bonds["up"] + bonds["down"]}
        self.assertTrue({"US30Y", "IPCA2035", "DI10Y", "UK10Y"} <= ids)
        self.assertNotIn("IPCA2060", ids)  # Renda+ is not Tesouro IPCA+
        self.assertEqual(cols["commodities"]["down"][0]["id"], "NG=F")
        self.assertEqual(cols["commodities"]["down"][0]["asof"], "2026-10-29T17:00:00.000Z")  # the quote's own time
        crypto = {x["id"]: x for x in cols["crypto"]["up"] + cols["crypto"]["down"]}
        self.assertEqual(cols["crypto"]["up"][0]["id"], "BTC")
        self.assertEqual((crypto["BTC"]["cmd"], crypto["ETH"]["cmd"]), ("BTC-USD.CRYPTO CHART", "CRYPTO"))
        self.assertEqual(crypto["ETH"]["asof"], "2026-10-29T18:00:00.000Z")
        self.assertEqual(cols["equity"]["n"], sum(len(items) for gid, _, _, items in G.worldmarkets.GROUPS
                                                  if gid in G.EQUITY_GROUPS) + len(G.EXTRA_INDICES))
        self.assertEqual(cols["fx"]["n"], len(G.FX))
        self.assertEqual(cols["stocks"]["n"], len(G.STOCKS))
        stock = {x["id"]: x for x in cols["stocks"]["up"] + cols["stocks"]["down"]}
        some_us = next(x for x in stock.values() if x["id"] in {s for s, *_, m in G.STOCKS if m == "US"})
        self.assertEqual(some_us["cmd"], f"{some_us['id']} US CHART")
        self.assertEqual(some_us["sec"], f"{some_us['id']}.US")
        # 1D sparklines: the last ~30 daily closes plus the live price (no intraday), CoinGecko's hourly series for crypto.
        eq = cols["equity"]["up"][0]
        self.assertEqual((eq["spark_kind"], len(eq["spark"])), ("d30", G.SPARK_D30 + 1))
        self.assertEqual(crypto["BTC"]["spark_kind"], "cg1h")
        self.assertEqual(cols["bonds"]["up"][0]["spark_kind"], "d30")
        self.assertFalse(out["limited"])
        self.assertEqual(out["errors"], {})
        self.assertTrue(any("CDS" in n["en"] for n in out["notes"]))

    def test_partial_failure(self):
        out = self._run(cg=mock.patch.object(G.coingecko, "markets", side_effect=SourceError("CoinGecko", "HTTP 429")),
                        us=mock.patch.object(G, "_us_rows", side_effect=SourceError("US Treasury", "timeout")),
                        cm=mock.patch.object(G.commodities, "quotes", side_effect=SourceError("brapi", "HTTP 500")))
        cols = {c["id"]: c for c in out["columns"]}
        self.assertEqual(cols["crypto"]["n"], 0)
        self.assertEqual(cols["commodities"]["n"], 0)
        self.assertGreater(cols["equity"]["n"], 0)
        self.assertGreater(cols["fx"]["n"], 0)
        ids = {x["id"] for x in cols["bonds"]["up"] + cols["bonds"]["down"]}
        self.assertFalse(any(i.startswith("US") for i in ids))
        self.assertIn("DI10Y", ids)
        self.assertEqual(set(out["errors"]), {"CoinGecko", "US Treasury", "brapi (futuros)"})
        self.assertTrue(any(n.get("error") for n in out["notes"]))

    def test_broken_quote_does_not_fail_the_payload(self):
        def wm(syms):
            return {**_wm_quotes(syms), "USDARS=X": _q(0.0, prev=1450.0), "^MERV": _q(0.0, prev=2848945.2)}
        out = self._run(wm=mock.patch.object(G.worldmarkets, "quotes", side_effect=wm))
        cols = {c["id"]: c for c in out["columns"]}
        self.assertEqual(cols["fx"]["n"], len(G.FX) - 1)
        shown = {x["id"] for c in cols.values() for x in c["up"] + c["down"]}
        self.assertFalse({"USDARS=X", "^MERV"} & shown)
        self.assertEqual(out["errors"], {})
        # Even an unexpected failure while building one column leaves the others.
        _clear_kv()
        with mock.patch.object(G, "fx_column", side_effect=ZeroDivisionError("float division by zero")):
            out = self._run()
        cols = {c["id"]: c for c in out["columns"]}
        self.assertEqual(cols["fx"]["n"], 0)
        self.assertGreater(cols["equity"]["n"], 0)
        self.assertIn("brapi (câmbio)", out["errors"])

    def test_bond_notes_reach_the_payload(self):
        di = {"date": "2026-10-28", "source": "s", "di": [_vertex(252, 14.0, -3.0), _vertex(1260, 13.0, 6.0)]}  # no 10Y
        out = self._run(br=mock.patch.object(G, "_di_board", return_value=di))
        self.assertTrue(any(n["pt"].startswith("DI1 10A") and not n.get("error") for n in out["notes"]))
        cached = json.loads(store.kv_get("gmm:bonds:1D"))
        self.assertTrue(cached["notes"])

    def test_without_token(self):
        out = self._run(tok=mock.patch.object(config, "BRAPI_TOKEN", ""))
        cols = {c["id"]: c for c in out["columns"]}
        self.assertTrue(out["limited"])
        self.assertEqual(cols["commodities"]["n"], 0)
        self.assertEqual(cols["fx"]["n"], 0)
        self.assertEqual({x["id"] for x in cols["equity"]["up"] + cols["equity"]["down"]} - {"^BVSP"}, set())

    def test_payload_cached(self):
        first = self._run()
        again = self._run(cg=mock.patch.object(G.coingecko, "markets", side_effect=AssertionError("should be cached")))
        self.assertEqual(first["fetched_at"], again["fetched_at"])
        self.assertEqual(again["errors"], {})

    def test_payload_rebuilt_on_every_60s_poll(self):
        # The panel polls every 60 s: a payload built on the previous poll must not be served again.
        store.kv_set("gmm:payload:1D:official", json.dumps({"epoch": time.time() - 45, "data": {"marker": 1}}))
        self.assertEqual(_board(self._run()), {"marker": 1})  # a second panel within the TTL shares the payload
        self.assertNotEqual(_board(self._run({"period": "1M"})), {"marker": 1})  # one cache key per period + source
        store.kv_set("gmm:payload:1D:official", json.dumps({"epoch": time.time() - 59.9, "data": {"marker": 1}}))
        self.assertIn("columns", self._run())
        self.assertLess(G.TTL, 60)



class PeriodTest(unittest.TestCase):
    """1M / YTD / 1Y: one base date for every column (the last close on or before it), never a mixed window."""

    TODAY = date(2026, 10, 30)

    def test_period_start_and_base(self):
        self.assertIsNone(G.period_start("1D", self.TODAY))
        self.assertEqual(G.period_start("1M", self.TODAY), date(2026, 9, 29))
        self.assertEqual(G.period_start("YTD", self.TODAY), date(2025, 12, 31))
        self.assertEqual(G.period_start("1Y", self.TODAY), date(2025, 10, 30))
        h = [("2025-12-30", 10.0), ("2026-01-02", 11.0), ("2026-09-28", 20.0), ("2026-09-30", 21.0)]
        self.assertEqual(G.base_close(h, date(2025, 12, 31)), ("2025-12-30", 10.0))
        self.assertEqual(G.base_close(h, date(2026, 9, 29)), ("2026-09-28", 20.0))
        self.assertIsNone(G.base_close(h, date(2025, 1, 1)))  # history starts later: no base, no tile
        self.assertEqual(G.norm_period("ytd"), "YTD")
        self.assertEqual(G.norm_period("5Y"), "1D")

    def test_period_change_matches_worldmarkets_returns(self):
        h = _daily(self.TODAY, 50.0, 80.0)
        q = _q(100.0, prev=99.0)
        ret = G.worldmarkets.returns(h, 100.0, self.TODAY)
        for period, key in (("1M", "r1m"), ("YTD", "rytd"), ("1Y", "r1y")):
            last, chg, pct, bd = G.period_change(q, h, period, self.TODAY)
            self.assertAlmostEqual(pct, ret[key])
            self.assertEqual(bd, G.base_close(h, G.period_start(period, self.TODAY))[0])
        self.assertEqual(G.period_change(q, h, "1D", self.TODAY)[3], None)
        self.assertIsNone(G.period_change(q, [], "1M", self.TODAY))
        self.assertIsNone(G.period_change(_q(0.0, prev=1.0), h, "1M", self.TODAY))

    def test_quote_tile_period_and_spark(self):
        h = _daily(self.TODAY, 50.0, 80.0)
        t = G.quote_tile("^GSPC", "EUA S&P 500", "US S&P 500", _q(100.0, prev=99.0), G.BRAPI, "^GSPC TRA 1Y",
                         h=h, period="YTD", today=self.TODAY)
        b = G.base_close(h, date(2025, 12, 31))
        self.assertAlmostEqual(t["move"], (100.0 / b[1] - 1) * 100)
        self.assertEqual((t["period"], t["base_date"], t["spark_kind"], t["perp"]), ("YTD", b[0], "d", False))
        self.assertAlmostEqual(t["spark"][0], b[1])
        self.assertEqual(t["spark"][-1], 100.0)
        self.assertLessEqual(len(t["spark"]), G.SPARK_MAX)
        one = G.quote_tile("^GSPC", "x", "x", _q(100.0, prev=99.0), G.BRAPI, "c", h=h, today=self.TODAY)
        self.assertAlmostEqual(one["move"], (100 / 99 - 1) * 100)
        self.assertEqual((one["spark_kind"], len(one["spark"])), ("d30", G.SPARK_D30 + 1))
        self.assertIsNone(G.quote_tile("X", "x", "x", _q(100.0, prev=99.0), G.BRAPI, "c", period="1M", today=self.TODAY))

    def test_fx_period_inverted_and_dxy(self):
        h = _daily(self.TODAY, 150.0, 160.0)
        t = G.fx_tile("USDJPY=X", "Japão Iene", "Japan Yen", _q(157.0, prev=158.0), h, "1M", self.TODAY)
        b = G.base_close(h, date(2026, 9, 29))[1]
        self.assertAlmostEqual(t["move"], (b / 157.0 - 1) * 100)  # USDJPY vs the base: the yen's own move
        self.assertAlmostEqual(t["spark"][-1], 1 / 157.0)  # the path is inverted like the move
        dxy = G.fx_tile("DX-Y.NYB", "Dólar DXY", "Dollar DXY", _q(102.0, prev=101.0))
        self.assertAlmostEqual(dxy["move"], (102 / 101 - 1) * 100)  # the dollar itself: no inversion
        self.assertEqual(dxy["cmd"], "WEI")

    def test_period_curve_tiles(self):
        tenors = [["2 Yr", 2.0], ["10 Yr", 10.0]]
        rows = {"2026-09-25": [4.0, 4.5], "2026-09-29": [4.1, None], "2026-10-29": [3.8, 4.7]}
        tiles, missing = G.period_curve_tiles({"tenors": tenors, "rows": rows}, "1M", self.TODAY, "US", "EUA", "US",
                                              (2, 10), "US Treasury", "CURVE US")
        t = {x["id"]: x for x in tiles}
        self.assertAlmostEqual(t["US2Y"]["move"], -30.0)  # 4.1 % on the base date → 3.8 %
        self.assertAlmostEqual(t["US2Y"]["rank"], 30.0)  # yields down = Most Up
        self.assertEqual((t["US2Y"]["base_date"], t["US2Y"]["asof"]), ("2026-09-29", "2026-10-29"))
        self.assertAlmostEqual(t["US10Y"]["move"], 20.0)  # 10Y: last value on or before the start (4 days earlier)
        self.assertEqual(t["US10Y"]["base_date"], "2026-09-25")
        self.assertEqual(missing, [])
        # A base more than BASE_SLACK days before the start would stretch the window: left out, reported.
        rows = {"2026-09-10": [4.0, 4.5], "2026-10-29": [3.8, 4.7]}
        tiles, missing = G.period_curve_tiles({"tenors": tenors, "rows": rows}, "1M", self.TODAY, "US", "EUA", "US",
                                              (2, 10), "s", "c")
        self.assertEqual((tiles, missing), ([], ["US2Y", "US10Y"]))

    def test_ipca_period(self):
        pts = [{"date": "2025-12-30", "buy_rate": 7.0}, {"date": "2026-06-01", "buy_rate": 7.5}, {"date": "2026-10-29", "buy_rate": 7.8}]
        t = G.ipca_tile({"maturity": "2035-05-15"}, pts, "s", "YTD", self.TODAY)
        self.assertAlmostEqual(t["move"], 80.0)
        self.assertEqual(t["base_date"], "2025-12-30")
        self.assertIsNone(G.ipca_tile({"maturity": "2035-05-15"}, pts[1:], "s", "YTD", self.TODAY))  # no rate near Dec 31

    def test_di_period_tiles(self):
        now = [(200, 14.0), (300, 14.2), (600, 14.5), (1300, 14.8), (2600, 15.0)]
        base = [(240, 13.5), (520, 13.8), (1200, 14.0)]  # nothing beyond 1200 DU on the base date
        tiles = {x["id"]: x for x in G.di_period_tiles(now, base, "2026-10-29", "2026-09-29", "B3", "1M")}
        self.assertEqual(set(tiles), {"DI1Y", "DI2Y"})  # 5Y/10Y would need extrapolation on the base curve
        self.assertAlmostEqual(tiles["DI2Y"]["move"], (G.interp(now, 504) - G.interp(base, 504)) * 100)
        self.assertEqual((tiles["DI2Y"]["base_date"], tiles["DI2Y"]["period"], tiles["DI2Y"]["asof"]), ("2026-09-29", "1M", "2026-10-29"))
        full = {x["id"] for x in G.di_period_tiles(now, base + [(2700, 14.2)], "2026-10-29", "2026-09-29", "B3", "1M")}
        self.assertEqual(full, {"DI1Y", "DI2Y", "DI5Y", "DI10Y"})
        self.assertEqual(G.di_period_tiles(now, [(300, 13.0)], "d", "b", "s", "1M"), [])  # 1Y below the first base vertex

    def test_crypto_periods(self):
        rows = [{"symbol": "BTC", "name": "Bitcoin", "price": 100.0, "r24h": 0.01, "r30d": -0.1, "r1y": 0.5},
                {"symbol": "ETH", "name": "Ethereum", "price": 10.0, "r24h": 0.02, "r30d": None, "r1y": 0.2},
                {"symbol": "SOL", "name": "Solana", "price": 5.0, "r24h": -0.01, "r30d": 0.3, "r1y": None}]
        m = {x["id"]: x for x in G.crypto_tiles(rows, period="1M")}
        self.assertEqual(set(m), {"BTC", "SOL"})  # no 30-day change: left out, not shown with 24 h
        self.assertAlmostEqual(m["BTC"]["move"], -10.0)
        self.assertEqual(m["BTC"]["period"], "1M")
        self.assertEqual([x["id"] for x in G.crypto_tiles(rows, n=2, period="1Y")], ["BTC", "ETH"])  # same top-n set
        self.assertEqual([x["id"] for x in G.crypto_tiles(rows, n=2, period="1M")], ["BTC"])

    def test_spark_helpers(self):
        self.assertEqual(G.downsample(list(range(10)), 4), [0, 3, 6, 9])
        self.assertEqual(len(G.downsample(list(range(500)))), G.SPARK_MAX)
        self.assertEqual(G.make_spark([1.0, 2.0], 2.0), [1.0, 2.0])  # the live value is not repeated
        self.assertEqual(G.make_spark([2.0, 4.0], 5.0, invert=True), [0.5, 0.25, 0.2])
        self.assertIsNone(G.make_spark([], None))


def _mkt(coin, mark, prev, vol=5e6, dex=None, delisted=False, oracle=None, funding=0.0000125, oi=1000.0):
    dex = dex if dex is not None else (coin.split(":")[0] if ":" in coin else "")
    return {"coin": coin, "dex": dex, "symbol": coin.split(":", 1)[-1], "mark": mark, "oracle": oracle or mark, "prev": prev,
            "mid": mark, "funding_1h": funding, "premium": 0.0, "oi": oi, "oi_usd": oi * mark, "vol_usd": vol,
            "delisted": delisted, "max_leverage": 10, "only_isolated": False}


MARKETS = [
    _mkt("BTC", 78000.0, 80000.0, 6e9), _mkt("ETH", 2240.0, 2300.0, 3e9), _mkt("HYPE", 92.0, 78.0, 2e9),
    _mkt("DUST", 1.0, 0.5, 1e4),                                     # below the volume floor
    _mkt("xyz:NVDA", 209.0, 213.0, 8e7, oracle=209.2), _mkt("io:NVDA", 210.0, 213.0, 2e6),  # same underlying: keep xyz
    _mkt("xyz:SP500", 7650.0, 7715.0, 2.7e8), _mkt("xyz:EWZ", 33.35, 33.25, 5e6),
    _mkt("xyz:CL", 103.0, 101.0, 3.7e8), _mkt("xyz:GOLD", 3995.0, 4038.0, 7e7),
    _mkt("xyz:EUR", 1.1194, 1.1152, 6.7e6), _mkt("xyz:JPY", 157.25, 157.7, 6e6),
    _mkt("xyz:SPCX", 140.0, 143.0, 1.4e8), _mkt("io:OAI", 1450.0, 1485.0, 1.8e6),  # pre-IPO: never mapped
    _mkt("xyz:SOXL", 87.0, 98.0, 2.3e8),                             # leveraged ETF: not mapped
    _mkt("xyz:TSLA", 396.0, 399.0, 4e7, delisted=True),              # delisted
    _mkt("para:10Y", 4.93, 5.00, 2.2e5), _mkt("para:2Y", 4.59, 4.71, 6e4),  # rate perps below the floor
]


def _bars(start: date, n: int, px0: float, step: float) -> list:
    day = 86400000
    t0 = (start - date(1970, 1, 1)).days * day
    return [[t0 + i * day, px0 + i * step] for i in range(n)]


class PerpTest(unittest.TestCase):
    TODAY = date(2026, 10, 30)

    def _specs(self, rows=MARKETS):
        return {(s["col"], s["row"]["coin"]): s for s in G.perp_specs(rows)}

    def test_catalogue_filters(self):
        sp = self._specs()
        coins = {c for _, c in sp}
        self.assertIn("xyz:NVDA", coins)
        self.assertNotIn("io:NVDA", coins)  # the most traded venue wins
        self.assertFalse({"DUST", "xyz:SPCX", "io:OAI", "xyz:SOXL", "xyz:TSLA", "para:10Y", "para:2Y"} & coins)
        self.assertEqual(sp[("equity", "xyz:SP500")]["cmd"], "^GSPC TRA 1Y")
        self.assertEqual(sp[("equity", "xyz:EWZ")]["cmd"], "EWZ US CHART")
        self.assertEqual(sp[("stocks", "xyz:NVDA")]["cmd"], "NVDA US CHART")
        self.assertEqual(sp[("commodities", "xyz:CL")]["cmd"], "WTI.CMD CHART")
        self.assertEqual((sp[("fx", "xyz:JPY")]["kind"], sp[("fx", "xyz:EUR")]["kind"]), ("inv", ""))
        self.assertEqual({c for col, c in sp if col == "crypto"}, {"BTC", "ETH", "HYPE"})
        liquid = [dict(r, vol_usd=1e6) if r["coin"] == "para:10Y" else r for r in MARKETS]
        self.assertEqual(self._specs(liquid)[("bonds", "para:10Y")]["kind"], "rate")
        self.assertEqual(G.PERP_MIN_VOLUME, 250_000)
        many = [_mkt(f"xyz:{s}", 10.0, 9.0, 1e6 + i) for i, s in enumerate(G.PERP_STOCKS)]
        self.assertEqual(sum(1 for s in G.perp_specs(many) if s["col"] == "stocks"), G.PERP_STOCKS_N)

    def test_perp_tile_1d(self):
        sp = self._specs()
        t, why = G.perp_tile(sp[("stocks", "xyz:NVDA")], "1D", self.TODAY, asof="2026-10-30T04:00:00+00:00")
        self.assertIsNone(why)
        self.assertAlmostEqual(t["move"], (209 / 213 - 1) * 100)
        self.assertEqual((t["name"], t["id"], t["state"], t["perp"], t["sec"]), ("NVDA-Perp", "xyz:NVDA", "p", True, None))
        self.assertEqual((t["source"], t["cmd"], t["asof"]), ("Hyperliquid (xyz)", "NVDA US CHART", "2026-10-30T04:00:00+00:00"))
        p = t["perp_info"]
        self.assertAlmostEqual(p["premium_pct"], (209 / 209.2 - 1) * 100)
        self.assertAlmostEqual(p["funding_1h_pct"], 0.00125)
        self.assertAlmostEqual(p["funding_8h_pct"], 0.01)
        jpy, _ = G.perp_tile(sp[("fx", "xyz:JPY")], "1D", self.TODAY)
        self.assertAlmostEqual(jpy["move"], (157.7 / 157.25 - 1) * 100)  # USDJPY down = yen up
        self.assertGreater(jpy["rank"], 0)
        btc, _ = G.perp_tile(sp[("crypto", "BTC")], "1D", self.TODAY, chartable={"BTC"})
        self.assertEqual((btc["name"], btc["cmd"], btc["source"]), ("BTC-Perp", "BTC-USD.CRYPTO CHART", "Hyperliquid (principal)"))

    def test_perp_rate_tile(self):
        spec = {"col": "bonds", "row": _mkt("para:10Y", 4.93, 5.00, 1e6), "pt": "EUA 10A", "en": "US 10Y", "cmd": "CURVE US", "kind": "rate"}
        t, _ = G.perp_tile(spec, "1D", self.TODAY)
        self.assertEqual(t["unit"], "bp")
        self.assertAlmostEqual(t["move"], -7.0)
        self.assertAlmostEqual(t["rank"], 7.0)  # yields down = Most Up

    def test_perp_tile_periods(self):
        spec = self._specs()[("stocks", "xyz:NVDA")]
        bars = _bars(date(2025, 6, 1), 520, 100.0, 0.1)
        t, why = G.perp_tile(spec, "YTD", self.TODAY, bars)
        b = G.base_close([(HL.day(ts), c) for ts, c in bars], date(2025, 12, 31))
        self.assertEqual(t["base_date"], "2025-12-31")
        self.assertAlmostEqual(t["move"], (209 / b[1] - 1) * 100)
        G.perp_spark(t, spec, "YTD", self.TODAY, bars)
        self.assertEqual((t["spark_kind"], t["spark"][-1]), ("d", 209.0))
        self.assertEqual(G.perp_tile(spec, "1M", self.TODAY, None), (None, "nobars"))
        self.assertEqual(G.perp_tile(spec, "1Y", self.TODAY, _bars(date(2026, 3, 1), 200, 100.0, 0.1)), (None, "young"))


class PerpHandlerTest(unittest.TestCase):
    def setUp(self):
        _clear_kv()

    def _run(self, q, markets=MARKETS, bonds=None, candles=None):
        bonds = bonds if bonds is not None else ([G.bond_tile("US10Y", "EUA 10A", "US 10Y", 4.1, -5.0, "2026-10-29", "US Treasury", "CURVE US")], {}, [])
        asof = {"": "2026-10-30T04:00:00+00:00", "xyz": "2026-10-30T04:00:01+00:00", "io": "x", "para": "x"}
        ps = [mock.patch.object(G.hl, "all_markets", return_value=(markets, {}, asof)),
              mock.patch.object(G.hl, "candles", side_effect=candles or (lambda coin, iv, fetch=True: None)),
              mock.patch.object(G, "bond_column", return_value=bonds),
              mock.patch.object(G, "chartable_coins", return_value={"BTC"})]
        for p in ps:
            p.start()
        try:
            return G.h_gmm(q)
        finally:
            for p in ps:
                p.stop()

    def test_perp_1d_payload(self):
        hourly = {"bars": [[int((time.time() - 3600 * k) * 1000), 100.0 + k] for k in range(30, 0, -1)], "stale": False}
        out = self._run({"src": "perp"}, candles=lambda coin, iv, fetch=True: hourly if iv == "1h" else None)
        self.assertEqual((out["period"], out["src"]), ("1D", "perp"))
        cols = {c["id"]: c for c in out["columns"]}
        self.assertEqual(list(cols), ["equity", "stocks", "commodities", "fx", "bonds", "crypto"])
        self.assertTrue(cols["stocks"]["perp"] and cols["crypto"]["perp"])
        self.assertFalse(cols["bonds"]["perp"])  # rate perps below the floor: official yields
        self.assertEqual(cols["bonds"]["up"][0]["id"], "US10Y")
        self.assertTrue(any("perps de taxa" in n["pt"] and "para:10Y" in n["pt"] for n in out["notes"]))
        self.assertTrue(any("EWZ" in n["pt"] for n in out["notes"]))
        self.assertIn("sintéticos 24/7", out["notes"][0]["pt"])
        tiles = [x for c in out["columns"] for x in c["up"] + c["down"]]
        self.assertTrue(all(x["perp"] and x["state"] == "p" for c in out["columns"] if c["perp"] for x in c["up"] + c["down"]))
        self.assertTrue(all(x["spark_kind"] == "1h" for x in tiles if x["perp"]))
        self.assertEqual(cols["crypto"]["up"][0]["id"], "HYPE")
        self.assertEqual(out["perp"]["min_volume"], G.PERP_MIN_VOLUME)
        self.assertNotIn("xyz:SPCX", {x["id"] for x in tiles})
        # Cached per period + source: the official payload is a different key.
        self.assertIsNotNone(store.kv_get("gmm:payload:1D:perp"))
        self.assertIsNone(store.kv_get("gmm:payload:1D:official"))

    def test_perp_rates_used_when_liquid(self):
        liquid = [dict(r, vol_usd=1e6) if r["coin"] in ("para:10Y", "para:2Y") else r for r in MARKETS]
        out = self._run({"src": "perp"}, markets=liquid)
        bonds = {c["id"]: c for c in out["columns"]}["bonds"]
        self.assertTrue(bonds["perp"])
        self.assertEqual([x["id"] for x in bonds["up"]], ["para:2Y", "para:10Y"])  # −12 bp, −7 bp: yields down
        self.assertFalse(any(n["pt"].startswith("Juros:") for n in out["notes"]))

    def test_single_liquid_rate_perp_keeps_official_yields(self):
        # One liquid rate perp must not replace ~24 official yields: the column stays official, the note says why.
        liquid = [dict(r, vol_usd=3e5) if r["coin"] == "para:10Y" else r for r in MARKETS]
        out = self._run({"src": "perp"}, markets=liquid)
        bonds = {c["id"]: c for c in out["columns"]}["bonds"]
        self.assertFalse(bonds["perp"])
        self.assertEqual([x["id"] for x in bonds["up"]], ["US10Y"])
        note = next(n for n in out["notes"] if n["pt"].startswith("Juros:"))
        self.assertIn("só 1 perp de taxa", note["pt"])
        self.assertIn("para:10Y (300 mil)", note["pt"])
        self.assertNotIn("abaixo do volume mínimo", note["pt"])  # never the wrong reason
        self.assertIn("para:10Y (300k)", note["en"])

    def test_liquid_rate_perps_without_candles_fall_back_with_that_reason(self):
        liquid = [dict(r, vol_usd=1e6) if r["coin"] in ("para:10Y", "para:2Y") else r for r in MARKETS]
        out = self._run({"src": "perp", "period": "1M"}, markets=liquid)
        bonds = {c["id"]: c for c in out["columns"]}["bonds"]
        self.assertFalse(bonds["perp"])
        self.assertEqual(bonds["pending"], 0)  # the official column is complete
        note = next(n for n in out["notes"] if n["pt"].startswith("Juros:"))
        self.assertIn("2 perps de taxa líquidos, mas 2 ainda sem candles diários", note["pt"])
        self.assertNotIn("abaixo do volume mínimo", note["pt"])

    def test_1d_without_prev_price_is_not_pending(self):
        fresh = MARKETS + [_mkt("xyz:AAPL", 270.0, None, 5e6)]  # listed within the last 24 h: no prevDayPx
        out = self._run({"src": "perp"}, markets=fresh)
        self.assertFalse(any("sem candles diários" in n["pt"] for n in out["notes"]))
        self.assertTrue(any(n["pt"].startswith("Sem preço de 24 h atrás") and "AAPL-Perp" in n["pt"] for n in out["notes"]))
        self.assertTrue(all(c["pending"] == 0 for c in out["columns"]))

    def test_partial_columns_flagged(self):
        bars = {"bars": _bars(date.today() - timedelta(days=500), 499, 50.0, 0.01), "stale": False}
        out = self._run({"src": "perp", "period": "YTD"}, candles=lambda coin, iv, fetch=True: bars if coin == "BTC" else None)
        cols = {c["id"]: c for c in out["columns"]}
        self.assertEqual(cols["crypto"]["pending"], 2)  # ETH, HYPE still waiting
        self.assertEqual(cols["stocks"]["pending"], 1)
        self.assertEqual(cols["bonds"]["pending"], 0)
        note = next(n for n in out["notes"] if "sem candles diários" in n["pt"])
        self.assertIn("Cripto 2", note["pt"])
        self.assertIn("parcial", note["pt"])

    def test_left_out_notes(self):
        rows = MARKETS + [_mkt("xyz:GBP", 1.338, 1.339, 8.9e4), _mkt("xyz:DXY", 97.15, 97.15, 0.0, delisted=True),
                          _mkt("xyz:SKHX", 1068.8, 1050.0, 4.6e8)]
        thin, absent, unmapped = G.perp_left_out(rows)
        self.assertEqual(thin["fx"], [("GBP", 8.9e4)])
        self.assertNotIn("bonds", thin)  # rate perps are named by the Juros note
        self.assertIn("DXY", absent)
        self.assertEqual([c for c, _ in unmapped], ["xyz:SKHX"])  # xyz:SPCX (pre-IPO, 140 M) is excluded on purpose
        out = self._run({"src": "perp"}, markets=rows)
        txt = " ".join(n["pt"] for n in out["notes"])
        self.assertIn("Câmbio e dólar: GBP (89 mil)", txt)
        self.assertIn("sem mercado ativo hoje", txt)
        self.assertIn("xyz:SKHX (460,0 mi)", txt)
        self.assertNotIn("xyz:SKHX", {x["id"] for c in out["columns"] for x in c["up"] + c["down"]})

    def test_stale_and_malformed_hyperliquid(self):
        # A DEX served from a stale copy is reported (badge 'partial'), its rows kept; an unexpected exception from
        # Hyperliquid never turns the whole payload into a 500.
        asof = {"": "x", "xyz": "x"}
        with mock.patch.object(G.hl, "all_markets", return_value=(MARKETS, {"xyz": "instantâneo de 10:00 (há 3 min) — atualização falhou: HTTP 429"}, asof)), \
                mock.patch.object(G.hl, "candles", return_value=None), \
                mock.patch.object(G, "bond_column", return_value=([], {}, [])), \
                mock.patch.object(G, "chartable_coins", return_value=set()):
            out = G.h_gmm({"src": "perp", "force": "1"})
        self.assertIn("Hyperliquid xyz", out["errors"])
        self.assertIn("xyz:NVDA", {x["id"] for c in out["columns"] for x in c["up"] + c["down"]})
        with mock.patch.object(G.hl, "all_markets", side_effect=TypeError("'NoneType' object is not subscriptable")), \
                mock.patch.object(G, "bond_column", return_value=([], {}, [])), \
                mock.patch.object(G, "chartable_coins", return_value=set()):
            out = G.h_gmm({"src": "perp", "force": "1"})
        self.assertIn("Hyperliquid", out["errors"])

    def test_perp_period_needs_candles(self):
        bars = {"bars": _bars(date.today() - timedelta(days=500), 499, 50.0, 0.01), "stale": False}
        got = {"BTC", "xyz:NVDA"}
        out = self._run({"src": "perp", "period": "1M"}, candles=lambda coin, iv, fetch=True: bars if iv == "1d" and coin in got else None)
        tiles = [x for c in out["columns"] for x in c["up"] + c["down"]]
        self.assertEqual({x["id"] for x in tiles if x["perp"]}, got)  # the others wait for their candles: never shown with 24 h
        self.assertTrue(all(x["period"] == "1M" and x["base_date"] and x["spark_kind"] == "d" for x in tiles if x["perp"]))
        self.assertTrue(any("sem candles diários" in n["pt"] for n in out["notes"]))

    def test_perp_source_down(self):
        with mock.patch.object(G.hl, "all_markets", side_effect=SourceError("Hyperliquid", "HTTP 500")), \
                mock.patch.object(G, "bond_column", return_value=([], {}, [])), \
                mock.patch.object(G, "chartable_coins", return_value=set()):
            out = G.h_gmm({"src": "perp", "force": "1"})
        self.assertIn("Hyperliquid", out["errors"])
        self.assertTrue(all(c["n"] == 0 for c in out["columns"]))


class OfficialPeriodTest(unittest.TestCase):
    """The official board over 1M / YTD: every column re-ranked by the same period (HandlerTest's mocks)."""

    setUp = HandlerTest.setUp
    _patches = HandlerTest._patches
    _run = HandlerTest._run

    def _crypto(self):
        rows = [{"symbol": "BTC", "name": "Bitcoin", "price": 100000.0, "r24h": 0.02, "r30d": -0.10, "r1y": 0.4},
                {"symbol": "ETH", "name": "Ethereum", "price": 3000.0, "r24h": -0.04, "r30d": 0.05, "r1y": None}]
        btc = _mkt("BTC", 98000.0, 99000.0, 6e9)
        return dict(cg=mock.patch.object(G.coingecko, "markets", return_value=rows),
                    hlm=mock.patch.object(G.hl, "markets", return_value={"rows": [btc], "ingested_at": "2026-10-30T04:00:00+00:00", "stale": False}),
                    hlc=mock.patch.object(G.hl, "candles", return_value={"bars": _bars(date.today() - timedelta(days=400), 400, 90000.0, 1.0), "stale": False}))

    def test_month(self):
        def hist(syms, need=None):
            today = date.today()
            return {s: _daily(today, 100.0 + (i % 5) * 10, 101.0) for i, s in enumerate(syms)}, {}
        out = self._run({"period": "1M"}, hist=mock.patch.object(G, "histories", side_effect=hist), **self._crypto())
        cols = {c["id"]: c for c in out["columns"]}
        self.assertEqual(out["period"], "1M")
        self.assertEqual(out["start"], (date.today() - timedelta(days=31)).isoformat())
        eq = cols["equity"]
        self.assertTrue(eq["up"] or eq["down"])
        self.assertTrue(all(x["period"] == "1M" and x["base_date"] and x["spark_kind"] == "d" for x in eq["up"] + eq["down"]))
        crypto = {x["id"]: x for x in cols["crypto"]["up"] + cols["crypto"]["down"]}
        self.assertAlmostEqual(crypto["BTC"]["move"], -10.0)  # CoinGecko 30 d
        self.assertEqual(crypto["BTC"]["spark_kind"], "hl1d")
        self.assertFalse(crypto["BTC"]["perp"])
        self.assertAlmostEqual(crypto["ETH"]["move"], 5.0)
        self.assertTrue(all(x["period"] == "1M" for x in cols["bonds"]["up"] + cols["bonds"]["down"]))
        self.assertTrue(any("2026" in n["pt"] or "1M" in n["pt"] for n in out["notes"]))

    def test_ytd_crypto_from_perp_candles(self):
        out = self._run({"period": "YTD"}, **self._crypto())
        cr = {c["id"]: c for c in out["columns"]}["crypto"]
        self.assertTrue(cr["perp"])
        tiles = cr["up"] + cr["down"]
        self.assertEqual([x["id"] for x in tiles], ["BTC"])  # ETH has no perp here: left out, with a note
        self.assertTrue(tiles[0]["perp"] and tiles[0]["name"].endswith("(perp)"))
        self.assertTrue(any("Cripto YTD" in n["pt"] and "ETH" in n["pt"] for n in out["notes"]))

    def test_crypto_rolling_window_matches_its_sparkline(self):
        # CoinGecko's 1M / 1Y numbers are rolling 30 / 365 days: the tile says so (window, no base date) and the
        # perp sparkline starts at the daily close nearest the window's start, not at the board's base date.
        for period, days in (("1M", 30), ("1Y", 365)):
            _clear_kv()
            out = self._run({"period": period}, **self._crypto())
            cr = {c["id"]: c for c in out["columns"]}["crypto"]
            btc = {x["id"]: x for x in cr["up"] + cr["down"]}["BTC"]
            self.assertEqual((btc["window"], btc["base_date"], cr["window"]), (f"{days}d", None, f"{days}d"))
            # bars: date today−400+i closes at 90000+i → the close of the UTC day before the window opens
            self.assertAlmostEqual(btc["spark"][0], 90000.0 + 400 - (days + 1))
            self.assertAlmostEqual(btc["spark"][-1], 98000.0)  # ends at the perp mark
        _clear_kv()
        ytd = {c["id"]: c for c in self._run({"period": "YTD"}, **self._crypto())["columns"]}["crypto"]
        self.assertIsNone(ytd["window"])

    def test_missing_base_close_is_noted(self):
        # An instrument with a live quote but no close on or before the base date is left out WITH a note.
        def hist(syms, need=None):
            return {s: _daily(date.today(), 90.0, 99.0) for s in syms if s not in ("^SET.BK", "NVDA")}, {}
        out = self._run({"period": "1Y"}, hist=mock.patch.object(G, "histories", side_effect=hist), **self._crypto())
        notes = [n for n in out["notes"] if not n.get("error")]
        eq = next(n for n in notes if n["pt"].startswith("Índices e macro 1Y"))
        self.assertIn("Tailândia SET", eq["pt"])
        self.assertIn("Thailand SET", eq["en"])
        self.assertTrue(any(n["pt"].startswith("Ações e temas 1Y") and "Nvidia" in n["pt"] for n in notes))
        shown = {x["id"] for c in out["columns"] for x in c["up"] + c["down"]}
        self.assertFalse({"^SET.BK", "NVDA"} & shown)
        # 1D never adds such notes (no base close is needed).
        _clear_kv()
        out = self._run(hist=mock.patch.object(G, "histories", side_effect=hist))
        self.assertFalse(any("sem fechamento-base" in n["pt"] for n in out["notes"]))

    def test_one_year_history_requested_with_coverage(self):
        seen = []

        def hist(syms, need=None):
            seen.append(need)
            return {s: _daily(date.today(), 90.0, 99.0) for s in syms}, {}
        self._run({"period": "1Y"}, hist=mock.patch.object(G, "histories", side_effect=hist), **self._crypto())
        self.assertEqual(seen, [date.today() - timedelta(days=365)])
        _clear_kv()
        seen.clear()
        self._run({"period": "1M"}, hist=mock.patch.object(G, "histories", side_effect=hist), **self._crypto())
        self.assertEqual(seen, [None])


class HistoriesTest(unittest.TestCase):
    """brapi's range=1y starts exactly a year back: when that day was a weekend or holiday the 1Y base is missing."""

    def setUp(self):
        _clear_kv()

    @staticmethod
    def _answer(syms, first: date, last: date):
        days = [first + timedelta(days=i) for i in range((last - first).days + 1)]
        bars = [{"date": int(time.mktime(d.timetuple())) + 12 * 3600, "close": 100.0 + i} for i, d in enumerate(days) if d.weekday() < 5]
        return {"results": [{"symbol": s, "historicalDataPrice": bars} for s in syms]}

    def test_sunday_anniversary(self):
        today = date(2026, 11, 2)                      # Monday
        start = G.period_start("1Y", today)            # Sunday 2025-11-02
        self.assertEqual(start.weekday(), 6)
        h1y = [((start + timedelta(days=i)).isoformat(), 100.0 + i) for i in range(1, 366) if (start + timedelta(days=i)).weekday() < 5]
        self.assertIsNone(G.period_change(_q(150.0, prev=149.0), h1y, "1Y", today))  # range=1y alone: no base close
        # WEI's fresh 1-year copy does not cover the start: GMM fetches range=2y into its own key, once.
        store.kv_set("wei:hist:^GSPC", json.dumps({"epoch": time.time(), "h": h1y}))
        urls = []

        def get(url, source):
            urls.append(url)
            return self._answer(["^GSPC"], start - timedelta(days=400), today - timedelta(days=1))
        with mock.patch.object(config, "BRAPI_TOKEN", "test"), mock.patch.object(G, "get_json", side_effect=get):
            out, err = G.histories(["^GSPC"], need=start)
            again, _ = G.histories(["^GSPC"], need=start)
            short, _ = G.histories(["^GSPC"])  # 1D/1M/YTD: WEI's copy as before, no fetch
        self.assertEqual(len(urls), 1)
        self.assertIn("range=2y", urls[0])
        self.assertEqual(err, {})
        self.assertEqual(out, again)
        self.assertLess(out["^GSPC"][0][0], start.isoformat())
        self.assertEqual(short["^GSPC"], [tuple(x) for x in h1y])
        self.assertEqual(json.loads(store.kv_get("wei:hist:^GSPC"))["h"], [list(x) for x in h1y])  # WEI's key untouched
        b = G.period_change(_q(150.0, prev=149.0), out["^GSPC"], "1Y", today)
        self.assertEqual(b[3], (start - timedelta(days=2)).isoformat())  # Friday before the Sunday start

    def test_covering_copy_needs_no_fetch_and_empty_answer_cached(self):
        start = date.today() - timedelta(days=365)
        store.kv_set("wei:hist:A", json.dumps({"epoch": time.time(), "h": [[(start - timedelta(days=1)).isoformat(), 1.0], [date.today().isoformat(), 2.0]]}))
        calls = []

        def get(url, source):
            calls.append(url)
            return {"results": [{"symbol": "B", "historicalDataPrice": []}]}  # a symbol brapi has no history for
        with mock.patch.object(config, "BRAPI_TOKEN", "test"), mock.patch.object(G, "get_json", side_effect=get):
            out, _ = G.histories(["A", "B"], need=start)
            G.histories(["A", "B"], need=start)
        self.assertEqual(len(calls), 1)  # A covered by WEI's copy; B's empty answer cached, not refetched every poll
        self.assertNotIn("B", out)
        self.assertEqual(out["A"][0][1], 1.0)


class StocksQuotesTest(unittest.TestCase):
    def setUp(self):
        _clear_kv()

    def test_stocks_set_cached_longer(self):
        self.assertTrue({"DIVO11", "OXY"} <= {s for s, *_ in G.STOCKS})
        self.assertNotIn("COIN", {s for s, *_ in G.STOCKS})
        calls = []

        def quotes(syms):
            calls.append(tuple(syms))
            return _wm_quotes(syms)
        with mock.patch.object(config, "BRAPI_TOKEN", "test"), mock.patch.object(G.worldmarkets, "quotes", side_effect=quotes):
            a, err = G.load_brapi()
            b, _ = G.load_brapi()
        stock_calls = [c for c in calls if "NVDA" in c]
        self.assertEqual(len(stock_calls), 1)  # one fetch per STOCKS_TTL, not per 60 s poll
        self.assertTrue(all("NVDA" not in c for c in calls if "^STOXX" in c))  # not in the extra (indices/FX) set
        self.assertEqual(err, {})
        self.assertIn("DIVO11", b)
        self.assertGreater(G.STOCKS_TTL, 60)


def _cds_cells(n=30):
    """Cells shaped like ctryprem.xlsx's "10-year CDS Spreads" sheet (live file of 2026-11-26)."""
    c = {(0, 0): "Country", (0, 1): "Moody's rating", (0, 2): "CDS Spread (12/31/25)", (0, 3): "CDS Spread adj for Switzerland",
         (1, 0): "Albania", (1, 1): "Ba3", (1, 2): "NA", (1, 3): "NA",
         (2, 0): "Brazil", (2, 1): "Ba1", (2, 2): 0.0235, (2, 3): 0.0221,
         (3, 0): "United States", (3, 1): "Aa1", (3, 2): 0.0044, (3, 3): 0.003}
    for i in range(n):
        c[(4 + i, 0)], c[(4 + i, 1)], c[(4 + i, 2)] = f"Country {i}", "Baa1", 0.0005 * (i + 1)
    return c


class CdsStripTest(unittest.TestCase):
    def test_parse(self):
        d = DAM.parse(_cds_cells())
        self.assertEqual(d["as_of"], "2025-12-31")
        br = next(r for r in d["rows"] if r["country"] == "Brazil")
        self.assertEqual((br["rating"], br["cds_bp"]), ("Ba1", 235.0))  # the plain spread, not the Swiss-adjusted one
        self.assertEqual(d["na"], ["Albania"])
        self.assertEqual([r["cds_bp"] for r in d["rows"]], sorted((r["cds_bp"] for r in d["rows"]), reverse=True))

    def test_parse_refuses_a_changed_sheet(self):
        with self.assertRaises(SourceError):
            DAM.parse({(0, 0): "Pays", (1, 0): "Brazil", (1, 2): 0.02})
        with self.assertRaises(SourceError):
            DAM.parse(_cds_cells(n=0))  # too few countries with a spread

    def test_strip(self):
        d = DAM.parse(_cds_cells())
        with mock.patch.object(DAM, "cds", return_value={**d, "source": DAM.LABEL, "url": DAM.PAGE, "stale": False}):
            s = G.cds_strip()
        self.assertEqual(s["widest"][0]["country"], "Brazil")
        self.assertEqual(len(s["widest"]), G.CDS_N)
        self.assertEqual(s["tightest"][0]["cds_bp"], 5.0)
        self.assertEqual([r["country"] for r in s["majors"]], ["United States", "Brazil"])
        self.assertEqual((s["n"], s["n_na"], s["as_of"]), (len(d["rows"]), 1, "2025-12-31"))

    def test_failure_never_breaks_the_board(self):
        s = G.cds_strip()  # the module-level patch makes the source fail
        self.assertIn("no network in tests", s["error"])


if __name__ == "__main__":
    unittest.main()
