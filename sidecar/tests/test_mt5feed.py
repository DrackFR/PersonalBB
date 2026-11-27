"""MT5 (mt5feed.py): B3 market data from the user's own MetaTrader 5 terminal, read-only.

Every test uses a FAKE MetaTrader5 module injected into sys.modules (answers shaped like the real package's: TerminalInfo,
SymbolInfo, Tick and BookInfo namedtuples, structured rows for ticks and bars); no terminal is started, attached or
looked up. The terminal process lookup is replaced too, except in one smoke test that looks for this Python's own
executable name instead of MetaTrader's.
"""

import _isolation  # noqa: F401  (must precede personalbb_worker imports)

import ast
import os
import re
import sys
import threading
import time
import types
import unittest
from collections import namedtuple
from pathlib import Path
from unittest import mock

from personalbb_worker import app, bidask, intraday, mt5feed, orderbook, packs, store

SRC = Path(mt5feed.__file__)
TerminalInfo = namedtuple("TerminalInfo", "community_account community_connection connected dlls_allowed trade_allowed "
                          "tradeapi_disabled email_enabled ftp_enabled notifications_enabled mqid build maxbars codepage "
                          "ping_last community_balance retransmission company name language path data_path commondata_path")
SymbolInfo = namedtuple("SymbolInfo", "name visible digits description exchange path session_open session_close lasthigh "
                        "lastlow session_volume")
Tick = namedtuple("Tick", "time bid ask last volume time_msc flags volume_real")
BookInfo = namedtuple("BookInfo", "type price volume volume_dbl")
OFF = mt5feed.OFFSET_DEFAULT


class Structured:
    """Stands for the numpy structured array the package returns (rows indexable by field name, dtype.names)."""

    def __init__(self, names, rows):
        self.dtype = types.SimpleNamespace(names=tuple(names))
        self._rows = [dict(zip(names, r)) for r in rows]

    def __iter__(self):
        return iter(self._rows)

    def __len__(self):
        return len(self._rows)


class FakeMT5(types.ModuleType):
    TIMEFRAME_M1, TIMEFRAME_M5, TIMEFRAME_H1 = 1, 5, 16385
    COPY_TICKS_ALL, COPY_TICKS_TRADE = -1, 2

    def __init__(self, symbols=("PETR4", "WIN$N", "WINZ26", "IBOV"), connected=True, init_ok=True):
        super().__init__("MetaTrader5")
        self.symbols = {s: True for s in symbols}
        self.connected = connected
        self.init_ok = init_ok
        self.inited = False
        self.calls: list[tuple[str, int]] = []
        self.init_kwargs = None
        self.books: set = set()
        self.released: list = []
        self.selected: list = []
        self.now = time.time()
        self.book_entries = (BookInfo(1, 38.12, 900, 900.0), BookInfo(1, 38.11, 300, 300.0),
                             BookInfo(2, 38.10, 500, 500.0), BookInfo(2, 38.09, 1200, 1200.0))
        self.ticks_rows = None
        self.rates_rows = None

    def _rec(self, name):
        self.calls.append((name, threading.get_ident()))

    def initialize(self, *a, **kw):
        self._rec("initialize")
        self.init_kwargs = (a, kw)
        self.inited = self.init_ok
        return self.init_ok

    def shutdown(self):
        self._rec("shutdown")
        self.inited = False

    def last_error(self):
        return (-10003, "IPC initialize failed")

    def terminal_info(self):
        self._rec("terminal_info")
        if not self.inited:
            return None
        return TerminalInfo(True, True, self.connected, False, False, False, False, False, False, 123456, 4755, 100000,
                            1252, 23500, 99.5, 0.0, "Corretora Exemplo S.A.", "Exemplo MT5 Terminal", "Portuguese",
                            r"C:\Users\someone\AppData\Roaming\Exemplo MT5", r"C:\Users\someone\data", r"C:\common")

    def symbol_info(self, sym):
        self._rec("symbol_info")
        if sym not in self.symbols:
            return None
        return SymbolInfo(sym, self.symbols[sym], 2 if not sym.startswith("WIN") else 0, f"desc {sym}", "BOVESPA",
                          f"BOVESPA\\{sym}", 38.0, 37.5, 38.4, 37.9, 1_000_000)

    def symbol_select(self, sym, enable):
        self._rec("symbol_select")
        self.selected.append(sym)
        self.symbols[sym] = True
        return True

    def symbol_info_tick(self, sym):
        self._rec("symbol_info_tick")
        server = self.now + OFF - 2  # 2 s old, server clock = UTC-3
        return Tick(int(server), 38.10, 38.12, 38.11, 100, int(server * 1000), 6, 100.0)

    def market_book_add(self, sym):
        self._rec("market_book_add")
        self.books.add(sym)
        return True

    def market_book_get(self, sym):
        self._rec("market_book_get")
        return self.book_entries if sym in self.books else None

    def market_book_release(self, sym):
        self._rec("market_book_release")
        self.books.discard(sym)
        self.released.append(sym)
        return True

    def copy_ticks_range(self, sym, a, b, flags):
        self._rec("copy_ticks_range")
        if self.ticks_rows is not None:
            return self.ticks_rows
        s = self.now + OFF
        names = ("time", "bid", "ask", "last", "volume", "time_msc", "flags", "volume_real")
        return Structured(names, [
            (int(s - 30), 38.09, 38.11, 38.10, 100, int((s - 30) * 1000), 2 | 4 | 8 | 32, 100.0),   # buy print
            (int(s - 20), 38.09, 38.11, 0.0, 0, int((s - 20) * 1000), 2, 0.0),                       # quote only
            (int(s - 10), 38.10, 38.12, 38.10, 300, int((s - 10) * 1000), 8 | 64, 300.0),             # sell print
            (int(s - 5), 38.10, 38.12, 38.11, 200, int((s - 5) * 1000), 8, 200.0),                    # no side
        ])

    def copy_rates_range(self, sym, tf, a, b):
        self._rec("copy_rates_range")
        if self.rates_rows is not None:
            return self.rates_rows
        s = int(self.now + OFF) // 60 * 60
        names = ("time", "open", "high", "low", "close", "tick_volume", "spread", "real_volume")
        return Structured(names, [(s - 120, 38.0, 38.2, 37.9, 38.1, 50, 1, 12000), (s - 60, 38.1, 38.3, 38.0, 38.2, 40, 1, 0)])


def _forbidden(name):
    def f(*a, **kw):
        raise AssertionError(f"forbidden MetaTrader5 call: {name}")
    return f


for _n in ("order_send", "order_check", "order_calc_margin", "order_calc_profit", "positions_get", "positions_total",
           "orders_get", "orders_total", "history_deals_get", "history_deals_total", "history_orders_get",
           "history_orders_total", "account_info", "login"):
    setattr(FakeMT5, _n, _forbidden(_n))


class Base(unittest.TestCase):
    def setUp(self):
        self.fake = FakeMT5()
        self.addCleanup(self._restore, sys.modules.get("MetaTrader5"))
        sys.modules["MetaTrader5"] = self.fake
        self.running = (True, r"C:\Program Files\Exemplo MT5\terminal64.exe")
        for target, val in (("_find_terminal", lambda: self.running), ("_disabled", lambda: False),
                            ("sys", types.SimpleNamespace(platform="win32"))):
            p = mock.patch.object(mt5feed, target, val)
            p.start()
            self.addCleanup(p.stop)
        self.pack = True
        p1 = mock.patch.object(mt5feed.packs, "available", lambda name: self.pack)
        p2 = mock.patch.object(mt5feed.packs, "require", self._require)
        p1.start(); p2.start()
        self.addCleanup(p1.stop); self.addCleanup(p2.stop)
        self._reset()
        self.addCleanup(self._reset)

    def _require(self, name):
        self.assertEqual(name, "realtime")
        if not self.pack:
            raise packs.PackMissing("realtime", {"download": 9}, "pack missing")

    def _reset(self):
        mt5feed._worker.call(lambda m: mt5feed._reset_state()) if mt5feed._worker.thread else mt5feed._reset_state()
        mt5feed._reset()

    @staticmethod
    def _restore(prev):
        if prev is None:
            sys.modules.pop("MetaTrader5", None)
        else:
            sys.modules["MetaTrader5"] = prev


class ForbiddenApiTest(unittest.TestCase):
    PATTERN = re.compile(r"order_send|order_check|order_calc|positions_\w+|orders_\w+|history_deals|history_orders|"
                         r"account_info|\.login\s*\(|login\s*=|password")

    def test_module_never_names_trading_or_account_calls(self):
        hits = [(i + 1, ln) for i, ln in enumerate(SRC.read_text(encoding="utf-8").splitlines()) if self.PATTERN.search(ln)]
        self.assertEqual(hits, [], "mt5feed.py must only read market data")

    def test_metatrader5_is_never_imported_at_module_level(self):
        tree = ast.parse(SRC.read_text(encoding="utf-8"))
        top = [n for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom))]
        names = {a.name.split(".")[0] for n in top for a in n.names} | {n.module for n in top if isinstance(n, ast.ImportFrom) and n.module}
        self.assertNotIn("MetaTrader5", names)
        self.assertNotIn("numpy", names)

    def test_initialize_gets_only_the_running_terminal_path(self):
        src = SRC.read_text(encoding="utf-8")
        calls = re.findall(r"mt5\.initialize\(([^)]*)\)", src)
        self.assertEqual(calls, ["path=path, timeout=INIT_TIMEOUT_MS"])


class SymbolsTest(unittest.TestCase):
    def test_b3_naming(self):
        c = mt5feed.candidates
        self.assertEqual(c("PETR4"), ["PETR4"])
        self.assertEqual(c("petr4.sa"), ["PETR4"])
        self.assertEqual(c("TAEE11"), ["TAEE11"])
        self.assertEqual(c("B3SA3"), ["B3SA3"])
        self.assertEqual(c("PETR4F"), ["PETR4F"])
        self.assertEqual(c("PETRK300"), ["PETRK300"])
        self.assertEqual(c("WINZ26"), ["WINZ26"])
        self.assertEqual(c("DI1F28"), ["DI1F28"])
        self.assertEqual(c("WIN"), ["WIN$", "WIN$N", "WIN$D", "WIN@", "WIN@N"])
        self.assertEqual(c("WIN$N"), ["WIN$N"])
        self.assertEqual(c("DOLAR")[0], "DOL$")
        self.assertEqual(c("IBOV.IDX")[0], "IBOV")
        self.assertEqual(c("^BVSP")[0], "IBOV")

    def test_other_markets_are_not_b3(self):
        for s in ("HL-BTC.PERP", "BTC", "ETH", "BTC-USD.CRYPTO", "AAPL.US", "USDBRL", "EURUSD_X.YF", "DEMO3X", "SAP.DE", ""):
            self.assertIsNone(mt5feed.candidates(s), s)

    def test_non_strict_passes_any_plain_symbol(self):
        self.assertEqual(mt5feed.candidates("EURUSD", strict=False), ["EURUSD"])
        self.assertIsNone(mt5feed.candidates("a b", strict=False))


class StatusTest(Base):
    def test_terminal_not_running_never_calls_initialize(self):
        self.running = (False, None)
        st = mt5feed.status()
        self.assertEqual(st["state"], "not_running")
        self.assertFalse(st["available"])
        self.assertIn("abra o MetaTrader 5", st["message"])
        self.assertNotIn("initialize", [c for c, _ in self.fake.calls])

    def test_test_profile_never_attaches_a_real_package(self):
        self.fake.__file__ = r"C:\site-packages\MetaTrader5\__init__.py"  # looks like the installed package
        with mock.patch.dict(os.environ, {"PERSONALBB_MT5_LIVE": ""}):
            st = mt5feed.status()
        self.assertEqual(st["state"], "not_running")
        self.assertIn("perfil de teste", st["message"])
        self.assertNotIn("initialize", [c for c, _ in self.fake.calls])

    def test_running_without_known_path_is_not_attached(self):
        self.running = (True, None)
        self.assertEqual(mt5feed.status()["state"], "not_running")
        self.assertNotIn("initialize", [c for c, _ in self.fake.calls])

    def test_connected_shows_broker_and_nothing_from_the_account(self):
        st = mt5feed.status()
        self.assertEqual(st["state"], "connected")
        self.assertTrue(st["available"])
        self.assertEqual(st["broker"], "Corretora Exemplo S.A.")
        self.assertEqual(st["source"], "MT5 (Corretora Exemplo S.A.)")
        flat = repr(st)
        for leak in ("someone", "123456", "99.5", "AppData", "community", "mqid", "path"):
            self.assertNotIn(leak, flat)
        a, kw = self.fake.init_kwargs
        self.assertEqual(a, ())
        self.assertEqual(set(kw), {"path", "timeout"})

    def test_disconnected_and_refused(self):
        self.fake.connected = False
        self.assertEqual(mt5feed.status()["state"], "disconnected")
        self._reset()
        self.fake = FakeMT5(init_ok=False)
        sys.modules["MetaTrader5"] = self.fake
        st = mt5feed.status()
        self.assertEqual(st["state"], "error")
        self.assertIn("-10003", st["message"])

    def test_no_pack_and_not_windows(self):
        self.pack = False
        self.assertEqual(mt5feed.status()["state"], "no_pack")
        self.assertFalse(mt5feed.ready())
        with mock.patch.object(mt5feed, "sys", types.SimpleNamespace(platform="linux")):
            self.assertEqual(mt5feed.status()["state"], "not_windows")

    def test_terminal_closed_later_is_noticed(self):
        self.assertTrue(mt5feed.status()["available"])
        self.fake.inited = False      # the user closed the terminal
        self.running = (False, None)
        self.assertEqual(mt5feed.status()["state"], "not_running")

    def test_pack_missing_is_424_and_unknown_pack_becomes_pack_missing(self):
        self.pack = False
        with self.assertRaises(packs.PackMissing) as cm:
            mt5feed.h_quote({}, "PETR4")
        self.assertEqual(cm.exception.status, 424)
        with mock.patch.object(mt5feed.packs, "require", mock.Mock(side_effect=ValueError("pacote desconhecido"))):
            with self.assertRaises(packs.PackMissing):
                mt5feed.quote("PETR4")


class ThreadConfinementTest(Base):
    def test_every_metatrader_call_runs_on_one_thread(self):
        errs = []

        def hit(fn):
            try:
                fn()
            except Exception as e:  # noqa: BLE001
                errs.append(e)

        jobs = [lambda: mt5feed.quote("PETR4"), lambda: mt5feed.book("PETR4"), lambda: mt5feed.tas("WIN"),
                lambda: mt5feed.bars("PETR4", "M5", 2), mt5feed.status]
        ts = [threading.Thread(target=hit, args=(j,)) for j in jobs * 3]
        for t in ts:
            t.start()
        for t in ts:
            t.join(10)
        self.assertEqual(errs, [])
        idents = {i for _, i in self.fake.calls}
        self.assertEqual(idents, {mt5feed._worker.ident})
        self.assertNotIn(threading.get_ident(), idents)
        self.assertEqual(mt5feed._worker.thread.name, "pbb-mt5")

    def test_a_hung_terminal_times_out(self):
        gate = threading.Event()
        with mock.patch.object(mt5feed, "CALL_TIMEOUT", 0.2):
            t = threading.Thread(target=lambda: mt5feed._worker.call(lambda m: gate.wait(5), timeout=5))
            t.start()
            time.sleep(0.05)
            with self.assertRaises(mt5feed.Mt5Error) as cm:
                mt5feed._worker.call(lambda m: 1, timeout=0.2)
            self.assertIn("não respondeu", str(cm.exception))
            gate.set()
            t.join(5)


class DataTest(Base):
    def test_quote_in_utc_with_age_and_source(self):
        q = mt5feed.quote("PETR4.SA")
        self.assertEqual(q["symbol"], "PETR4")
        self.assertEqual((q["bid"], q["ask"], q["last"]), (38.10, 38.12, 38.11))
        self.assertAlmostEqual(q["age_s"], 2, delta=1.5)  # server clock UTC-3 shifted back to UTC
        self.assertEqual(q["source"], "MT5 (Corretora Exemplo S.A.)")
        self.assertAlmostEqual(q["pct"], 38.11 / 37.5 - 1)
        self.assertTrue(q["time"].endswith("Z"))

    def test_symbol_outside_market_watch_is_selected_and_unknown_refused(self):
        self.fake.symbols["VALE3"] = False
        mt5feed.quote("VALE3")
        self.assertEqual(self.fake.selected, ["VALE3"])
        with self.assertRaises(LookupError) as cm:
            mt5feed.quote("ABCD3")
        self.assertIn("não oferece", str(cm.exception))

    def test_continuous_future_resolves_the_broker_name(self):
        self.assertEqual(mt5feed.quote("WIN")["symbol"], "WIN$N")

    def test_disconnected_raises_portuguese_source_error(self):
        self.fake.connected = False
        with self.assertRaises(mt5feed.Mt5Error) as cm:
            mt5feed.quote("PETR4")
        self.assertIn("sem conexão com a corretora", str(cm.exception))
        self.assertEqual(cm.exception.source, "MT5")

    def test_book_has_the_dom_shape_and_is_released_when_idle(self):
        d = mt5feed.book("PETR4", depth=10)
        self.assertEqual([x["px"] for x in d["bids"]], [38.10, 38.09])
        self.assertEqual([x["px"] for x in d["asks"]], [38.11, 38.12])
        self.assertAlmostEqual(d["spread"], 0.01)
        self.assertEqual(d["bid_total"], 1700)
        self.assertEqual(d["px_decimals"], 2)
        for k in ("contract", "venue", "source", "fixture", "stale", "refresh_s", "imbalance", "max_size"):
            self.assertIn(k, d)
        self.assertEqual(self.fake.books, {"PETR4"})
        future = time.time() + mt5feed.BOOK_IDLE + 1
        with mock.patch.object(mt5feed.time, "time", lambda: future):
            mt5feed._worker.call(mt5feed._housekeeping)
        self.assertEqual(self.fake.released, ["PETR4"])

    def test_book_refused_by_broker(self):
        self.fake.market_book_add = lambda s: False
        with self.assertRaises(LookupError) as cm:
            mt5feed.book("PETR4")
        self.assertIn("livro de ofertas", str(cm.exception))

    def test_tas_prints_with_aggressor_side(self):
        d = mt5feed.tas("PETR4", 50)
        self.assertEqual([x["side"] for x in d["trades"]], [None, "sell", "buy"])  # newest first, quote-only dropped
        self.assertEqual(d["buys"], 1)
        self.assertEqual(d["sells"], 1)
        self.assertEqual(d["unknown_side"], 1)
        self.assertEqual(d["last"], 38.11)
        self.assertAlmostEqual(d["trades"][0]["time"] / 1000, time.time() - 5, delta=2)

    def test_ticks_all_keeps_quotes(self):
        d = mt5feed.ticks("PETR4", kind="all", limit=10)
        self.assertEqual(len(d["ticks"]), 4)
        self.assertIn("bid", d["ticks"][0])

    def test_bars_in_utc_with_real_then_tick_volume_and_span_limit(self):
        d = mt5feed.bars("PETR4", "M1", 400)
        self.assertEqual(d["clipped_days"], mt5feed.SPAN_MAX["M1"])
        self.assertEqual([b["volume"] for b in d["bars"]], [12000, 40])
        self.assertLess(abs(d["bars"][-1]["time"] - time.time()), 200)
        with self.assertRaises(ValueError):
            mt5feed.bars("PETR4", "D1")

    def test_offset_is_learnt_from_a_moving_clock(self):
        now = time.time()
        mt5feed._learn_offset("X", int((now - 3600) * 1000), now)      # first reading: nothing learnt
        self.assertEqual(mt5feed._T["offset"], OFF)
        mt5feed._learn_offset("X", int((now - 3599) * 1000), now)
        self.assertEqual(mt5feed._T["offset"], -3600)
        self.assertEqual(mt5feed._T["offset_basis"], "estimated")


class RoutesTest(Base):
    def test_routes_are_registered_and_answer(self):
        self.assertIn("mt5feed", app.ROUTE_MODULES)
        pats = {p for p, _ in mt5feed.ROUTES_GET}
        for path in ("/api/mt5/status", "/api/mt5/quote/WIN$N", "/api/mt5/book/PETR4", "/api/mt5/ticks/PETR4", "/api/mt5/bars/IBOV"):
            self.assertTrue(any(re.match(p, path) for p in pats), path)
        self.assertEqual(mt5feed.h_status({})["state"], "connected")
        self.assertEqual(mt5feed.h_quote({}, "WIN$N")["symbol"], "WIN$N")
        self.assertEqual(len(mt5feed.h_book({"depth": "1"}, "PETR4")["bids"]), 1)
        self.assertEqual(mt5feed.h_ticks({"limit": "2"}, "PETR4")["kind"], "trade")
        self.assertEqual(mt5feed.h_bars({"tf": "m5", "days": "3"}, "IBOV")["tf"], "M5")
        with self.assertRaises(ValueError):
            mt5feed.h_ticks({"kind": "orders"}, "PETR4")


class FallbackTest(Base):
    def test_header_bidask_prefers_mt5_for_b3(self):
        d = bidask.bidask("PETR4")
        self.assertEqual(d["source"], "MT5 (Corretora Exemplo S.A.)")
        self.assertEqual(d["bid"], 38.10)
        self.assertIn("s atrás", d["note"])

    def test_header_bidask_without_mt5_keeps_refusing_b3(self):
        self.running = (False, None)
        with self.assertRaises(bidask.Unsupported):
            bidask.bidask("PETR4")

    def test_dom_and_tas_route_b3_to_mt5_and_perps_to_hyperliquid(self):
        self.assertTrue(orderbook.h_dom({}, "PETR4")["mt5"])
        self.assertTrue(orderbook.h_tas({}, "WIN")["mt5"])
        with mock.patch.object(orderbook, "dom", return_value={"hl": True}) as hl:
            self.assertEqual(orderbook.h_dom({}, "HL-BTC.PERP"), {"hl": True})
            hl.assert_called_once()
        self.running = (False, None)
        self.fake.inited = False  # the user closed the terminal
        mt5feed._reset()
        with mock.patch.object(orderbook, "dom", return_value={"hl": True}):
            self.assertEqual(orderbook.h_dom({}, "PETR4"), {"hl": True})  # MT5 closed: the old path (its own refusal)

    def test_chart_intraday_prefers_mt5_and_never_stores_it(self):
        d = intraday.bars("PETR4", "5m", "1d")
        self.assertTrue(d["mt5"])
        self.assertEqual(d["range"], "1d")
        self.assertEqual(d["source"], "MT5 (Corretora Exemplo S.A.)")
        self.assertIsNone(store.kv_get("intraday:PETR4:5m:1d"))

    def test_chart_intraday_falls_back_when_mt5_is_closed_or_interval_missing(self):
        self.running = (False, None)
        with mock.patch.object(intraday, "_brazil", return_value=([], "Yahoo", None)) as br:
            d = intraday.bars("VALE3", "5m", "1d")
        self.assertEqual(d["source"], "Yahoo")
        br.assert_called_once()
        self.running = (True, r"C:\x\terminal64.exe")
        mt5feed._reset()
        with mock.patch.object(intraday, "_brazil", return_value=([], "Yahoo", None)):
            self.assertEqual(intraday.bars("VALE4", "90m", "1d")["source"], "Yahoo")  # no 90-min timeframe in MT5

    def test_unknown_symbol_in_mt5_falls_back_for_charts(self):
        with mock.patch.object(intraday, "_brazil", return_value=([], "Yahoo", None)):
            self.assertEqual(intraday.bars("ABCD3", "5m", "1d")["source"], "Yahoo")


@unittest.skipUnless(sys.platform == "win32", "Windows process list")
class ProcessLookupSmokeTest(unittest.TestCase):
    def test_finds_a_running_executable_by_name(self):
        """The Toolhelp lookup on this Python's own executable (never on MetaTrader's terminal64.exe)."""
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32")
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        k32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
        buf, n = ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024)
        self.assertTrue(k32.QueryFullProcessImageNameW(k32.GetCurrentProcess(), 0, buf, ctypes.byref(n)))
        me = os.path.basename(buf.value).lower()
        with mock.patch.object(mt5feed, "TERMINAL_EXE", me):
            running, path = mt5feed._find_terminal()
        self.assertTrue(running)
        self.assertTrue(path is None or path.lower().endswith(me))
        with mock.patch.object(mt5feed, "TERMINAL_EXE", "no-such-program-pbb.exe"):
            self.assertEqual(mt5feed._find_terminal(), (False, None))


if __name__ == "__main__":
    unittest.main()
