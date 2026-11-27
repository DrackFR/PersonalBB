"""MT5: B3 real-time quotes, book, time & sales and intraday bars read from the user's own MetaTrader 5 terminal.

The user opens the MetaTrader 5 of their broker and logs in; this module only READS market data from it, through the
MetaTrader5 Python package (pack "realtime", imported only inside functions after packs.require). It never logs in,
never passes credentials (initialize() gets only the path of the terminal that is already running), never opens or
closes the terminal and never reads or changes the account: no orders, positions, deals, history or account info. A
test greps this file for those API names (test_mt5feed.ForbiddenApiTest).

  status    terminal running? connected to the broker? broker company (terminal_info().company), terminal name and
            build, ping. Nothing from the account (the trade server name lives in the account record, which is never read).
  quote     symbol_info_tick (+ symbol_info: digits, description, session figures)
  book      market_book_add / market_book_get (the subscription is released after BOOK_IDLE s without a reader)
  ticks     copy_ticks_range (COPY_TICKS_TRADE prints or COPY_TICKS_ALL), bounded window and count
  bars      copy_rates_range M1…H1 (longer history than the HTTP sources: SPAN_MAX per timeframe)

The other modules call `serves(sec)` (pack present, terminal connected, B3-looking id) and then use MT5 first:
bidask.py (header bid / ask), orderbook.py (DOM, TAS), intraday.py (CHART intraday). When MT5 is unavailable they keep
their current sources; nothing here is ever estimated.

Threading: the MetaTrader5 package is not thread-safe, so every call into it runs on ONE dedicated daemon thread
(`_Mt5Thread`); callers queue a closure and wait at most CALL_TIMEOUT s. State of the connection (_T) is touched only
on that thread.

Symbols (B3 naming): PETR4, TAEE11, PETR4F (fractional), options (PETRK300), futures by contract (WINZ26, WDOF27,
DOLF27, INDZ26, DI1F28…) or by root for the continuous contract — WIN, WDO, DOL, IND, BGI, CCM… are tried as
WIN$, WIN$N, WIN$D, WIN@, WIN@N (the name differs between brokers) —, IBOV / IBOV.IDX / ^BVSP → IBOV. ".SA" is dropped.
A symbol outside Market Watch is added with symbol_select (Market Watch is a terminal list, not the account).

Times: MT5 stamps ticks and bars with the trade server's clock written as if it were UTC. B3 brokers run their servers
on Brasília time, so the default offset is UTC−3 (OFFSET_DEFAULT); when two readings of a live symbol show the clock
moving, the offset is re-estimated from them (to the half hour). Every time this module returns is real UTC.

Data licence: the broker's market data are for the user's personal use; nothing is persisted (memory memo of
QUOTE_TTL / BOOK_TTL s per symbol only), and the routes are marked personal_use for export.
"""

import os
import queue
import re
import sys
import threading
import time
from datetime import datetime, timezone

from . import packs
from .net import SourceError, now_iso, record_ok

PACK = "realtime"
NAME = "MT5"                        # net source name (SOURCES panel state, connectors.CONNECTORS "source")
TERMINAL_EXE = "terminal64.exe"     # MetaTrader 5 (64-bit); MetaTrader 4's terminal.exe is never touched
CALL_TIMEOUT = 8.0                  # seconds a caller waits for the MT5 thread
INIT_TIMEOUT_MS = 5000              # initialize(timeout=…)
STATUS_TTL = 10.0                   # seconds a "ready" answer is reused by serves()
QUOTE_TTL = 0.5                     # memo per symbol (several panels polling the same symbol share one read)
BOOK_TTL = 0.5
BOOK_IDLE = 60.0                    # seconds without a reader before market_book_release
RESOLVE_TTL = 600.0
QUEUE_MAX = 32
TICKS_MAX = 2000
OFFSET_DEFAULT = -3 * 3600          # B3 brokers: server clock = Brasília (UTC−3, no DST since 2019)
TIMEFRAMES = {"M1": 60, "M2": 120, "M5": 300, "M15": 900, "M30": 1800, "H1": 3600}
TF_CODES = {"M1": 1, "M2": 2, "M5": 5, "M15": 15, "M30": 30, "H1": 16385}   # MetaTrader5.TIMEFRAME_* (fallback)
SPAN_MAX = {"M1": 90, "M2": 120, "M5": 365, "M15": 730, "M30": 1095, "H1": 1825}  # days of history per request
INTRADAY_TF = {"1m": "M1", "2m": "M2", "5m": "M5", "15m": "M15", "30m": "M30", "1h": "H1", "60m": "H1"}
COPY_TICKS_ALL, COPY_TICKS_TRADE = -1, 2
TICK_FLAG_BUY, TICK_FLAG_SELL = 32, 64
BOOK_SELL, BOOK_BUY, BOOK_SELL_MARKET, BOOK_BUY_MARKET = 1, 2, 3, 4
FUT_ROOTS = {"WIN", "IND", "WDO", "DOL", "BGI", "CCM", "ICF", "SJC", "DI1", "DAP", "BIT", "ETR", "SOL", "WSP", "ISP",
             "EUR", "WEU", "T10", "OZ1", "GLD", "WBG"}
CONT_SUFFIXES = ("$", "$N", "$D", "@", "@N")
MONTHS = "FGHJKMNQUVXZ"

MSG_NOT_WINDOWS = ("o MetaTrader 5 só funciona no Windows / MetaTrader 5 only runs on Windows")
MSG_NOT_RUNNING = ("o MetaTrader 5 não está aberto: abra o MetaTrader 5 da sua corretora e faça login — o PersonalBB não "
                   "abre o terminal nem faz login, só lê cotações / MetaTrader 5 is not running: open your broker's "
                   "MetaTrader 5 and log in — PersonalBB never starts the terminal or logs in, it only reads quotes")
MSG_NO_PATH = ("o MetaTrader 5 está aberto, mas não consegui identificar o executável dele; feche e abra o terminal de novo / "
               "MetaTrader 5 is running but its executable could not be identified; restart the terminal")
MSG_DISCONNECTED = ("o MetaTrader 5 está aberto, mas sem conexão com a corretora (faça login ou verifique a internet) / "
                    "MetaTrader 5 is running but not connected to the broker (log in or check the connection)")
MSG_DISABLED = "MT5 desativado em SOURCES / MT5 switched off in SOURCES"
MSG_BUSY = "o MetaTrader 5 não respondeu a tempo / MetaTrader 5 did not answer in time"


class Mt5Error(SourceError):
    """Terminal not running, disconnected, slow or refusing: HTTP 502 with source "MT5" (the UI keeps polling)."""

    def __init__(self, message: str, state: str = "error"):
        super().__init__(NAME, message)
        self.state = state


# ------------------------------------------------------------------ B3 symbols (pure)

def candidates(sec: str, strict: bool = True) -> list[str] | None:
    """MT5 symbol names to try for an id, in order; None when the id does not look like a B3 symbol (strict) — with
    strict=False any plain symbol is passed as typed (the /api/mt5 routes: a forex broker's EURUSD works too)."""
    s = (sec or "").strip().upper()
    s = re.sub(r"\.(SA|B3|BR)$", "", s)
    if s in ("IBOV", "IBOV.IDX", "^BVSP", "IBOVESPA"):
        return ["IBOV", "IBOV$", "IBOVESPA"]
    if s in ("DOLAR", "DÓLAR"):
        s = "DOL"
    if s in FUT_ROOTS:
        return [s + x for x in CONT_SUFFIXES]
    if re.fullmatch(r"[A-Z0-9]{3}[$@][A-Z]?", s) and s[:3] in FUT_ROOTS:
        return [s]
    if re.fullmatch(rf"[A-Z0-9]{{3}}[{MONTHS}]\d{{2}}", s) and s[:3] in FUT_ROOTS:
        return [s]
    if re.fullmatch(r"[A-Z][A-Z0-9]{3}\d{1,2}F?", s):          # PETR4, TAEE11, B3SA3, PETR4F
        return [s]
    if re.fullmatch(r"[A-Z]{4}[A-X]\d{2,4}[A-Z]?", s):          # options: PETRK300, VALEL650W
        return [s]
    if strict:
        return None
    return [s] if re.fullmatch(r"[A-Z0-9$@#._\-]{1,24}", s) else None


# ------------------------------------------------------------------ the terminal process (stdlib, Windows)

def _find_terminal() -> tuple[bool, str | None]:
    """(running, exe path) of a running MetaTrader 5 terminal. Only looks at the process list; never starts anything."""
    if sys.platform != "win32":
        return False, None
    import ctypes
    from ctypes import wintypes

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                    ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD),
                    ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
                    ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD), ("szExeFile", ctypes.c_wchar * 260)]

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    k32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    snap = k32.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
    if not snap or snap == ctypes.c_void_p(-1).value:
        return False, None
    try:
        e = PROCESSENTRY32W()
        e.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        ok = k32.Process32FirstW(snap, ctypes.byref(e))
        while ok:
            if e.szExeFile.lower() == TERMINAL_EXE:
                h = k32.OpenProcess(0x1000, False, e.th32ProcessID)  # PROCESS_QUERY_LIMITED_INFORMATION
                path = None
                if h:
                    try:
                        buf = ctypes.create_unicode_buffer(1024)
                        n = wintypes.DWORD(1024)
                        if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
                            path = buf.value
                    finally:
                        k32.CloseHandle(h)
                return True, path
            ok = k32.Process32NextW(snap, ctypes.byref(e))
    finally:
        k32.CloseHandle(snap)
    return False, None


# ------------------------------------------------------------------ the one MT5 thread

_T: dict = {"init": False, "terminal": None, "books": {}, "resolved": {}, "offset": OFFSET_DEFAULT,
            "offset_basis": "default", "seen": {}}


def _reset_state() -> None:
    _T.update(init=False, terminal=None, books={}, resolved={}, offset=OFFSET_DEFAULT, offset_basis="default", seen={})


class _Mt5Thread:
    def __init__(self):
        self.q: queue.Queue = queue.Queue()
        self.thread: threading.Thread | None = None
        self.ident: int | None = None
        self.lock = threading.Lock()

    def call(self, fn, timeout: float = CALL_TIMEOUT):
        with self.lock:
            if self.thread is None or not self.thread.is_alive():
                self.thread = threading.Thread(target=self._run, name="pbb-mt5", daemon=True)
                self.thread.start()
        if self.q.qsize() >= QUEUE_MAX:
            raise Mt5Error(MSG_BUSY, "busy")
        box: dict = {}
        ev = threading.Event()
        self.q.put((fn, box, ev))
        if not ev.wait(timeout):
            raise Mt5Error(MSG_BUSY, "busy")
        if "err" in box:
            raise box["err"]
        return box["out"]

    def _run(self):
        self.ident = threading.get_ident()
        while True:
            try:
                item = self.q.get(timeout=15)
            except queue.Empty:
                item = None
            if item is None:
                try:
                    _housekeeping(_mt5())
                except Exception:  # noqa: BLE001 — a housekeeping failure must never stop the thread
                    pass
                continue
            if item == "stop":
                return
            fn, box, ev = item
            try:
                box["out"] = fn(_mt5())
            except BaseException as e:  # noqa: BLE001 — handed to the caller
                box["err"] = e
            finally:
                ev.set()


_worker = _Mt5Thread()


def _mt5():
    """The MetaTrader5 module (runs on the MT5 thread; the caller already passed packs.require)."""
    try:
        import MetaTrader5  # noqa: PLC0415 — pack "realtime", never at module level
    except ImportError as e:
        raise Mt5Error(f"o pacote MetaTrader5 não carregou ({e}) / the MetaTrader5 package failed to load ({e})", "error") from None
    return MetaTrader5


def _housekeeping(mt5) -> None:
    now = time.time()
    for sym, used in list(_T["books"].items()):
        if now - used > BOOK_IDLE:
            try:
                mt5.market_book_release(sym)
            finally:
                _T["books"].pop(sym, None)


def _attach(mt5) -> dict:
    """Connect to the running terminal (on the MT5 thread). Returns the safe terminal facts; raises Mt5Error."""
    if _T["init"]:
        ti = mt5.terminal_info()
        if ti is not None:
            return _terminal(ti)
        _T["books"].clear()  # the terminal went away: start over
        try:
            mt5.shutdown()
        finally:
            _T["init"] = False
    _guard_test_profile(mt5)
    running, path = _find_terminal()
    if not running:
        raise Mt5Error(MSG_NOT_RUNNING, "not_running")
    if not path:
        raise Mt5Error(MSG_NO_PATH, "not_running")
    # only the path of the terminal that is already open (so initialize never launches another one); no login data
    if not mt5.initialize(path=path, timeout=INIT_TIMEOUT_MS):
        code, _msg = _last_error(mt5)
        raise Mt5Error(f"o MetaTrader 5 recusou a conexão (código {code}) — confira se o terminal está aberto e logado / "
                       f"MetaTrader 5 refused the connection (code {code}) — check that the terminal is open and logged in",
                       "error")
    _T["init"] = True
    ti = mt5.terminal_info()
    if ti is None:
        raise Mt5Error(MSG_NOT_RUNNING, "not_running")
    return _terminal(ti)


def _guard_test_profile(mt5) -> None:
    """Unit tests and sandbox runs (profile "test") never touch a real terminal: only the tests' fake module, which has
    no __file__, gets past. PERSONALBB_MT5_LIVE=1 lifts it for a deliberate live check."""
    from . import config
    if config.PROFILE == "test" and getattr(mt5, "__file__", None) and os.environ.get("PERSONALBB_MT5_LIVE") != "1":
        raise Mt5Error("perfil de teste: o MetaTrader 5 real não é usado (PERSONALBB_MT5_LIVE=1 libera) / "
                       "test profile: the real MetaTrader 5 is not used (PERSONALBB_MT5_LIVE=1 lifts it)", "not_running")


def _last_error(mt5) -> tuple:
    try:
        e = mt5.last_error()
        return (e[0], e[1]) if isinstance(e, tuple) and len(e) >= 2 else (e, "")
    except Exception:  # noqa: BLE001
        return ("?", "")


def _terminal(ti) -> dict:
    """The facts of terminal_info that say nothing about the account (no paths, no community data, no e-mail)."""
    t = {"connected": bool(getattr(ti, "connected", False)), "broker": getattr(ti, "company", None) or None,
         "terminal": getattr(ti, "name", None) or None, "build": getattr(ti, "build", None),
         "ping_ms": round(getattr(ti, "ping_last", 0) / 1000, 1) if getattr(ti, "ping_last", None) else None,
         "maxbars": getattr(ti, "maxbars", None)}
    _T["terminal"] = t
    return t


def _connected(mt5) -> dict:
    t = _attach(mt5)
    if not t["connected"]:
        raise Mt5Error(MSG_DISCONNECTED, "disconnected")
    return t


def _resolve(mt5, sec: str, strict: bool) -> tuple[str, object]:
    """(MT5 symbol, symbol_info) for an id, adding it to Market Watch when needed. LookupError when unknown."""
    key = (sec.strip().upper(), strict)
    hit = _T["resolved"].get(key)
    if hit and time.time() - hit[1] < RESOLVE_TTL:
        info = mt5.symbol_info(hit[0])
        if info is not None:
            return hit[0], _visible(mt5, hit[0], info)
    cands = candidates(sec, strict)
    if not cands:
        raise LookupError(f"{sec}: não parece um símbolo da B3 (ex.: PETR4, WIN, WINZ26, DOL) / "
                          f"{sec}: not a B3 symbol (e.g. PETR4, WIN, WINZ26, DOL)")
    for c in cands:
        info = mt5.symbol_info(c)
        if info is not None:
            _T["resolved"][key] = (c, time.time())
            return c, _visible(mt5, c, info)
    raise LookupError(f"{sec}: a corretora não oferece este símbolo no MetaTrader 5 (tentei {', '.join(cands)}) / "
                      f"{sec}: the broker's MetaTrader 5 has no such symbol (tried {', '.join(cands)})")


def _visible(mt5, sym: str, info):
    if getattr(info, "visible", True):
        return info
    if not mt5.symbol_select(sym, True):  # Market Watch only (a terminal list), never the account
        raise LookupError(f"{sym}: não consegui adicionar à Observação do Mercado do MetaTrader 5 / "
                          f"{sym}: could not add it to MetaTrader 5's Market Watch")
    return mt5.symbol_info(sym) or info


def _source() -> str:
    b = (_T.get("terminal") or {}).get("broker")
    return f"MT5 ({b})" if b else "MT5"


def _to_utc(server_s: float) -> float:
    return server_s - _T["offset"]


def _iso(utc_s: float | None) -> str | None:
    if not utc_s:
        return None
    return datetime.fromtimestamp(utc_s, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _learn_offset(sym: str, time_msc: int, now: float) -> None:
    """Re-estimate the server clock offset when a symbol's tick clock moved since the last reading (live market)."""
    prev = _T["seen"].get(sym)
    _T["seen"][sym] = time_msc
    if len(_T["seen"]) > 200:
        _T["seen"].pop(next(iter(_T["seen"])))
    if prev is None or time_msc <= prev:
        return
    diff = time_msc / 1000 - now
    k = round(diff / 1800) * 1800
    if abs(diff - k) <= 120 and -14 * 3600 <= k <= 14 * 3600:
        _T["offset"], _T["offset_basis"] = int(k), "estimated"


def _py(x):
    return x.item() if hasattr(x, "item") else x


def _rows(arr) -> list[dict]:
    """numpy structured array (what the package returns) or a list of dicts / namedtuples → list of plain dicts."""
    if arr is None:
        return []
    names = getattr(getattr(arr, "dtype", None), "names", None)
    if names:
        return [{n: _py(r[n]) for n in names} for r in arr]
    out = []
    for r in arr:
        out.append(dict(r) if isinstance(r, dict) else r._asdict() if hasattr(r, "_asdict") else
                   {k: getattr(r, k) for k in dir(r) if not k.startswith("_")})
    return out


def _decimals(info, values=()) -> int:
    d = getattr(info, "digits", None)
    if isinstance(d, int) and 0 <= d <= 8:
        return d
    from .orderbook import decimals
    return decimals(values)


# ------------------------------------------------------------------ availability (caller side)

_ready_memo: dict = {}
_ready_lock = threading.Lock()
_memo: dict = {}
_memo_lock = threading.Lock()


def _pack_ok() -> bool:
    try:
        return packs.available(PACK)
    except ValueError:  # the pack is not in this build's manifest
        return False


def _require() -> None:
    if sys.platform != "win32":
        raise Mt5Error(MSG_NOT_WINDOWS, "not_windows")
    try:
        packs.require(PACK)
    except ValueError:  # manifest without the pack (older build): the same install card as a missing pack
        raise packs.PackMissing(PACK, {}, "O pacote “Tempo real (MetaTrader 5)” não está instalado: instale em SOURCES → "
                                          "Packs. / The “Real time (MetaTrader 5)” pack is not installed: install it in "
                                          "SOURCES → Packs.") from None
    if _disabled():
        raise Mt5Error(MSG_DISABLED, "disabled")


def _disabled() -> bool:
    try:
        from . import connectors
        return "mt5" in connectors.disabled()
    except Exception:  # noqa: BLE001 — no store yet: not disabled
        return False


def _call(fn):
    try:
        out = _worker.call(fn)
    except Mt5Error as e:
        record_ok(NAME, False, str(e))
        raise
    record_ok(NAME, True)
    return out


def status() -> dict:
    """Is MetaTrader 5 usable right now? Never raises for an unusable terminal: the state says why."""
    base = {"pack": PACK, "source": "MT5", "broker": None, "terminal": None, "build": None, "ping_ms": None,
            "connected": False, "checked_at": now_iso(), "offset_s": _T["offset"], "offset_basis": _T["offset_basis"],
            "note": "o PersonalBB só lê cotações; nenhuma conta é lida / PersonalBB only reads quotes; no account is read"}
    if sys.platform != "win32":
        return {**base, "available": False, "state": "not_windows", "message": MSG_NOT_WINDOWS}
    if not _pack_ok():
        return {**base, "available": False, "state": "no_pack",
                "message": "instale o pacote “realtime” em SOURCES → Packs / install the “realtime” pack in SOURCES → Packs"}
    if _disabled():
        return {**base, "available": False, "state": "disabled", "message": MSG_DISABLED}
    try:
        t = _call(_attach)
    except Mt5Error as e:
        return {**base, "available": False, "state": e.state, "message": str(e).removeprefix(f"{NAME}: ")}
    state = "connected" if t["connected"] else "disconnected"
    return {**base, **{k: t[k] for k in ("broker", "terminal", "build", "ping_ms", "connected")},
            "source": _source(), "available": t["connected"], "state": state, "offset_s": _T["offset"],
            "offset_basis": _T["offset_basis"], "message": None if t["connected"] else MSG_DISCONNECTED}


def ready(now: float | None = None) -> bool:
    """Cheap check for the fallback chains: pack present, not disabled, terminal running and connected (memo STATUS_TTL)."""
    if sys.platform != "win32":
        return False
    t0 = time.time() if now is None else now
    with _ready_lock:
        hit = _ready_memo.get("r")
        if hit and t0 - hit[0] < STATUS_TTL:
            return hit[1]
    ok = bool(status().get("available"))
    with _ready_lock:
        _ready_memo["r"] = (t0, ok)
    return ok


def serves(sec: str) -> bool:
    """True when `sec` looks like a B3 symbol and MetaTrader 5 is ready: the caller should read it from MT5 first."""
    from . import config
    return config.MODE != "fixtures" and candidates(sec) is not None and ready()


def _memoised(key: tuple, ttl: float, fn):
    t0 = time.time()
    with _memo_lock:
        hit = _memo.get(key)
        if hit and t0 - hit[0] < ttl:
            return hit[1]
    out = fn()
    with _memo_lock:
        _memo[key] = (time.time(), out)
        if len(_memo) > 400:
            _memo.pop(next(iter(_memo)))
    return out


def _reset() -> None:  # tests
    with _ready_lock:
        _ready_memo.clear()
    with _memo_lock:
        _memo.clear()


# ------------------------------------------------------------------ quote, book, ticks, bars

def _head(sec: str, sym: str, info) -> dict:
    return {"security": sec.strip().upper(), "symbol": sym, "description": getattr(info, "description", None) or None,
            "exchange": getattr(info, "exchange", None) or None, "source": _source(), "venue": "B3",
            "broker": (_T.get("terminal") or {}).get("broker"), "fixture": False, "stale": False, "error": None,
            "ingested_at": now_iso(), "mt5": True}


def quote(sec: str, strict: bool = False) -> dict:
    _require()

    def run(mt5):
        _connected(mt5)
        sym, info = _resolve(mt5, sec, strict)
        tk = mt5.symbol_info_tick(sym)
        if tk is None:
            raise LookupError(f"{sym}: sem cotação no MetaTrader 5 agora / {sym}: no quote in MetaTrader 5 right now")
        now = time.time()
        msc = int(getattr(tk, "time_msc", 0) or getattr(tk, "time", 0) * 1000)
        _learn_offset(sym, msc, now)
        at = _to_utc(msc / 1000) if msc else None
        f = lambda x: (float(x) if x else None)  # noqa: E731 — MT5 writes 0 for "none"
        prev = f(getattr(info, "session_close", None))
        last = f(getattr(tk, "last", None)) or None
        return {**_head(sec, sym, info), "bid": f(tk.bid), "ask": f(tk.ask), "last": last,
                "volume": _py(getattr(tk, "volume_real", None) or getattr(tk, "volume", None)) or None,
                "open": f(getattr(info, "session_open", None)), "high": f(getattr(info, "lasthigh", None)),
                "low": f(getattr(info, "lastlow", None)), "prev_close": prev,
                "chg": (last - prev) if last and prev else None, "pct": (last / prev - 1) if last and prev else None,
                "session_volume": _py(getattr(info, "session_volume", None)) or None,
                "digits": _decimals(info, [x for x in (tk.bid, tk.ask) if x]),
                "time": _iso(at), "age_s": round(now - at, 1) if at else None,
                "offset_s": _T["offset"], "offset_basis": _T["offset_basis"]}

    return _memoised(("q", sec.strip().upper(), strict), QUOTE_TTL, lambda: _call(run))


def parse_book(entries) -> dict:
    """market_book_get entries → {"bids": [{px, sz, n}], "asks": […]} best first (pure)."""
    bids, asks = [], []
    for e in entries or ():
        typ = getattr(e, "type", None)
        px = float(getattr(e, "price", 0) or 0)
        sz = float(getattr(e, "volume_dbl", None) or getattr(e, "volume", 0) or 0)
        if px <= 0 and typ not in (BOOK_SELL_MARKET, BOOK_BUY_MARKET):
            continue
        lv = {"px": px, "sz": sz, "n": None}
        if typ in (BOOK_BUY, BOOK_BUY_MARKET):
            bids.append(lv)
        elif typ in (BOOK_SELL, BOOK_SELL_MARKET):
            asks.append(lv)
    bids.sort(key=lambda x: -x["px"])
    asks.sort(key=lambda x: x["px"])
    return {"bids": bids, "asks": asks}


def book(sec: str, depth: int = 20, strict: bool = False) -> dict:
    """DOM-shaped answer (orderbook.book_view fields) from the terminal's market depth."""
    _require()
    from .orderbook import book_view

    def run(mt5):
        _connected(mt5)
        sym, info = _resolve(mt5, sec, strict)
        if sym not in _T["books"]:
            if not mt5.market_book_add(sym):
                raise LookupError(f"{sym}: a corretora não envia o livro de ofertas deste símbolo no MetaTrader 5 / "
                                  f"{sym}: the broker sends no market depth for this symbol in MetaTrader 5")
        _T["books"][sym] = time.time()
        entries = mt5.market_book_get(sym)
        for _ in range(5):  # the first snapshot arrives a moment after market_book_add
            if entries:
                break
            time.sleep(0.1)
            entries = mt5.market_book_get(sym)
        b = parse_book(entries)
        view = book_view({**b, "time": int(time.time() * 1000)}, depth)
        if getattr(info, "digits", None) is not None:
            view["px_decimals"] = _decimals(info)
        return {**_head(sec, sym, info), "coin": sym, "contract": sym, "dex": None, "hip3": False, "perp_id": None,
                "sig": None, "refresh_s": BOOK_TTL, **view,
                "note": None if entries else "livro vazio agora (mercado fechado ou sem ofertas) / book empty now (market closed or no orders)"}

    return _memoised(("b", sec.strip().upper(), depth, strict), BOOK_TTL, lambda: _call(run))


def _tick_rows(rows: list[dict], trades_only: bool) -> list[dict]:
    out = []
    for r in rows:
        fl = int(r.get("flags") or 0)
        side = "buy" if fl & TICK_FLAG_BUY else "sell" if fl & TICK_FLAG_SELL else None
        msc = int(r.get("time_msc") or (r.get("time") or 0) * 1000)
        t = int(round(_to_utc(msc / 1000) * 1000))
        px = float(r.get("last") or 0)
        sz = float(r.get("volume_real") or r.get("volume") or 0)
        if trades_only:
            if px <= 0:
                continue
            out.append({"tid": None, "time": t, "px": px, "sz": sz, "side": side})
        else:
            out.append({"time": t, "bid": float(r.get("bid") or 0) or None, "ask": float(r.get("ask") or 0) or None,
                        "last": px or None, "volume": sz or None, "side": side, "flags": fl})
    return out


def _recent(mt5, sym: str, limit: int, flags: int, minutes: float | None) -> list[dict]:
    """The newest ticks of `sym` (server clock window ending at its last tick), at most `limit`, oldest first."""
    tk = mt5.symbol_info_tick(sym)
    end = (int(getattr(tk, "time_msc", 0) or 0) / 1000) if tk is not None else 0
    if not end:
        end = time.time() + _T["offset"]
    windows = [minutes * 60] if minutes else [600, 3600, 6 * 3600]
    rows: list = []
    for w in windows:
        a = datetime.fromtimestamp(end - w, timezone.utc)
        b = datetime.fromtimestamp(end + 1, timezone.utc)
        rows = _rows(mt5.copy_ticks_range(sym, a, b, flags))
        if len(rows) >= limit:
            break
    return rows[-limit:]


def ticks(sec: str, minutes: float | None = None, limit: int = 500, kind: str = "trade", strict: bool = False) -> dict:
    _require()
    limit = max(1, min(TICKS_MAX, int(limit)))
    trades_only = kind != "all"

    def run(mt5):
        _connected(mt5)
        sym, info = _resolve(mt5, sec, strict)
        rows = _recent(mt5, sym, limit, COPY_TICKS_TRADE if trades_only else COPY_TICKS_ALL, minutes)
        return {**_head(sec, sym, info), "kind": "trade" if trades_only else "all",
                "ticks": list(reversed(_tick_rows(rows, trades_only))), "digits": _decimals(info)}

    return _call(run)


def tas(sec: str, limit: int = 200, strict: bool = False) -> dict:
    """TAS-shaped answer (orderbook.tape_view fields): the newest prints with the aggressor side from the tick flags."""
    from .orderbook import tape_view
    d = ticks(sec, None, limit, "trade", strict)
    trades = d.pop("ticks")
    view = tape_view(trades, limit, "B3")
    view["px_decimals"] = d.pop("digits")
    return {**d, "coin": d["symbol"], "contract": d["symbol"], "dex": None, "hip3": False, "perp_id": None,
            "prints": len(trades), "since": _iso(trades[-1]["time"] / 1000) if trades else None, "refresh_s": 1, **view,
            "unknown_side": sum(1 for x in trades if x["side"] is None)}


def bars(sec: str, tf: str = "M1", days: float | None = None, start: float | None = None, end: float | None = None,
         strict: bool = False) -> dict:
    """OHLCV bars, times in UTC seconds; volume = real (exchange) volume, else tick volume."""
    tf = (tf or "M1").upper()
    if tf not in TIMEFRAMES:
        raise ValueError(f"tf deve ser um de {', '.join(TIMEFRAMES)} / tf must be one of {', '.join(TIMEFRAMES)}")
    _require()
    span_max = SPAN_MAX[tf] * 86400
    t_end = end or time.time()
    t_start = start or (t_end - (days or 5) * 86400)
    clipped = t_end - t_start > span_max
    if clipped:
        t_start = t_end - span_max

    def run(mt5):
        _connected(mt5)
        sym, info = _resolve(mt5, sec, strict)
        code = getattr(mt5, f"TIMEFRAME_{tf}", TF_CODES[tf])
        a = datetime.fromtimestamp(t_start + _T["offset"], timezone.utc)
        b = datetime.fromtimestamp(t_end + _T["offset"] + 60, timezone.utc)
        rows = _rows(mt5.copy_rates_range(sym, code, a, b))
        out = []
        for r in rows:
            vol = r.get("real_volume") or r.get("tick_volume")
            out.append({"time": int(_to_utc(int(r["time"]))), "open": float(r["open"]), "high": float(r["high"]),
                        "low": float(r["low"]), "close": float(r["close"]), "volume": _py(vol) if vol else None})
        return {**_head(sec, sym, info), "tf": tf, "bars": out, "digits": _decimals(info),
                "clipped_days": SPAN_MAX[tf] if clipped else None,
                "volume_kind": "real" if any(r.get("real_volume") for r in rows) else "tick"}

    return _call(run)


def intraday(sec: str, interval: str, seconds: float) -> dict | None:
    """intraday.py's answer shape from MT5, or None when MT5 cannot serve it (the caller keeps its own sources)."""
    tf = INTRADAY_TF.get(interval)
    if not tf or not serves(sec):
        return None
    try:
        d = bars(sec, tf, seconds / 86400)
    except (SourceError, LookupError, ValueError, packs.PackMissing):
        return None
    if not d["bars"]:
        return None
    return {"security": sec, "interval": interval, "bars": d["bars"], "source": d["source"],
            "note": f"MetaTrader 5 da corretora ({d['symbol']}), tempo real / broker's MetaTrader 5 ({d['symbol']}), real time",
            "fetched_at": time.time(), "mt5": True}


def bidask(sec: str) -> dict | None:
    """bidask.py's answer shape from MT5, or None when MT5 cannot serve it."""
    if not serves(sec):
        return None
    try:
        q = quote(sec, strict=True)
    except (SourceError, LookupError, packs.PackMissing):
        return None
    age = q.get("age_s")
    return {"security": q["security"], "kind": "mt5", "bid": q["bid"], "ask": q["ask"], "bid_size": None, "ask_size": None,
            "last": q["last"], "time": q["time"], "age_s": age, "source": q["source"], "ingested_at": q["ingested_at"],
            "note": (f"{q['symbol']} · cotação de {round(age)} s atrás / quote {round(age)} s old" if age is not None else None)}


# ------------------------------------------------------------------ routes

def _num(raw, default, lo, hi, cast=float):
    if raw in (None, ""):
        return default
    try:
        v = cast(raw)
    except (TypeError, ValueError):
        raise ValueError(f"número esperado: {raw!r} / number expected: {raw!r}") from None
    return max(lo, min(hi, v))


def h_status(q):
    return status()


def h_quote(q, sym):
    return quote(sym)


def h_book(q, sym):
    return book(sym, _num(q.get("depth"), 20, 1, 50, int))


def h_ticks(q, sym):
    kind = (q.get("kind") or "trade").lower()
    if kind not in ("trade", "all"):
        raise ValueError("kind deve ser trade ou all / kind must be trade or all")
    minutes = _num(q.get("minutes"), None, 1, 24 * 60)
    return ticks(sym, minutes, _num(q.get("limit"), 500, 1, TICKS_MAX, int), kind)


def h_bars(q, sym):
    return bars(sym, q.get("tf") or "M1", _num(q.get("days"), 5, 0.01, 5 * 366))


SYM = r"([A-Za-z0-9._$@#\-]{1,24})"
ROUTES_GET = [
    (r"^/api/mt5/status$", h_status),
    (rf"^/api/mt5/quote/{SYM}$", h_quote),
    (rf"^/api/mt5/book/{SYM}$", h_book),
    (rf"^/api/mt5/ticks/{SYM}$", h_ticks),
    (rf"^/api/mt5/bars/{SYM}$", h_bars),
]
