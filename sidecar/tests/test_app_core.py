"""Worker core: the route registry (every module with routes is registered, precedence unchanged), dispatch by
first path segment, the cross-site guard, the bounded request pool, streamed uploads and the pollers main starts."""

import _isolation  # noqa: F401  (must precede package import)

import ast  # noqa: E402
import http.client  # noqa: E402
import io  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import re  # noqa: E402
import socket  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
import unittest  # noqa: E402
from pathlib import Path  # noqa: E402
from unittest import mock  # noqa: E402

from personalbb_worker import ai, apidoc, app  # noqa: E402

PKG = Path(app.__file__).parent
# Modules that define route lists but are deliberately not in ROUTE_MODULES.
NOT_REGISTERED = {
    "app": "the registry itself (its own routes are APP_GET / APP_POST)",
    "aidocs": "served through ai.ROUTES_GET / ai.ROUTES_POST",
    "sear": "served through ai.ROUTES_POST (AI search page)",
    "aiworkflows": "served through ai.ROUTES_GET / ai.ROUTES_POST (user ASK workflows)",
    "aiplan": "pure service module (ROUTES_GET / ROUTES_POST intentionally empty, called in process by ai.py)",
}

# Route order before the registry replaced the import cascade (2026-11-02). Precedence is first match, so these
# patterns must keep this relative order; routes added since may sit anywhere among them.
TODAY_GET = (
    r"^/api/health$", r"^/api/status$", r"^/api/search$", r"^/api/security/([A-Za-z0-9._^=\-]+)$",
    r"^/api/fin/([A-Za-z0-9._^=\-]+)$", r"^/api/prices/([A-Za-z0-9._^=\-]+)$", r"^/api/div/([A-Za-z0-9._^=\-]+)$",
    r"^/api/docs/([A-Za-z0-9._^=\-]+)$", r"^/api/series/([A-Za-z0-9:%_.\-]+)$", r"^/api/macro/([A-Za-z]+)$",
    r"^/api/bond$", r"^/api/screen$", r"^/api/ledger$", r"^/api/monitor$", r"^/api/news$", r"^/api/connectors$",
    r"^/api/crypto/markets$", r"^/api/bars/([A-Za-z0-9._^=\-]+)$", r"^/api/comps/([A-Za-z0-9.]+)$",
    r"^/api/pro/([A-Za-z0-9.]+)$", r"^/api/pro-list$", r"^/api/estimates/([A-Za-z0-9.]+)$",
    r"^/api/estimates/([A-Za-z0-9.]+)/history$", r"^/api/nb$", r"^/api/opt/([A-Za-z0-9.]+)$",
    r"^/api/opt/([A-Za-z0-9.]+)/history$", r"^/api/opt-strategy$", r"^/api/fut/([A-Za-z0-9]+)$",
    r"^/api/fut/([A-Za-z0-9]+)/history$", r"^/api/fut/([A-Za-z0-9]+)/specs$", r"^/api/fii/([A-Za-z0-9]+)$",
    r"^/api/fii/([A-Za-z0-9]+)/history$", r"^/api/fii/([A-Za-z0-9]+)/portfolio$", r"^/api/fii/([A-Za-z0-9]+)/reports$",
    r"^/api/fii-list$", r"^/api/fund/([A-Za-z0-9]+)$", r"^/api/funds-list$", r"^/api/insiders/([A-Za-z0-9.]+)$",
    r"^/api/tesouro$", r"^/api/tesouro/history$", r"^/api/vna$", r"^/api/beta/([A-Za-z0-9.\-^]+)$", r"^/api/corr$",
    r"^/api/corr/pair$", r"^/api/events/([A-Za-z0-9.\-]+)$", r"^/api/drawings/([A-Za-z0-9._^=:%\-]+)$", r"^/api/perf$",
    r"^/api/fx/cross$", r"^/api/focus/summary$", r"^/api/focus/copom$", r"^/api/focus/monthly$",
    r"^/api/focus/history/([A-Za-z]+)$", r"^/api/focus/indicators$", r"^/api/econ$",
    r"^/api/econ/weo/([A-Za-z0-9]{2,10})$", r"^/api/calendar$", r"^/api/curve/([A-Za-z]{2})$", r"^/api/yields$",
    r"^/api/yields/spreads$", r"^/api/calc$", r"^/api/curve/br/analytics$", r"^/api/tr/([A-Za-z0-9.\-^]+)$",
    r"^/api/tra$", r"^/api/fields$", r"^/api/doc$", r"^/api/doc/raw/([0-9a-f]{64})\.([a-z]+)$", r"^/api/movers$",
    r"^/api/wei$", r"^/api/monitor/fields$", r"^/api/risk$", r"^/api/attr$", r"^/api/alerts$",
    r"^/api/holders/([A-Za-z0-9.\-]+)$", r"^/api/members$", r"^/api/members/([A-Za-z0-9^\-]+)$",
    r"^/api/wacc/([A-Za-z0-9.\-]+)$", r"^/api/gmm$", r"^/api/mmap$", r"^/api/weather/cities$", r"^/api/weather$",
    r"^/api/markets/hours$", r"^/api/salt$", r"^/api/ql$", r"^/api/ql/schema$", r"^/api/nse$", r"^/api/nse/stats$",
    r"^/api/snapshots$", r"^/api/snapshots/(\d+)$", r"^/api/snapshots/(\d+)/verify$",
    r"^/api/snapshots/(\d+)\.(json|csv)$", r"^/api/_routes$", r"^/api/glco$", r"^/api/wirp/([A-Za-z]{2})$",
    r"^/api/swap$", r"^/api/cenb$", r"^/api/cenb/copom/(comunicado|ata)/(\d{1,4})$", r"^/api/air/aircraft$",
    r"^/api/air/watch$", r"^/api/air/trail/([0-9A-Fa-f]{6})$", r"^/api/air/status$", r"^/api/ship/vessels$",
    r"^/api/ship/vessel/(\d{9})$", r"^/api/ship/status$", r"^/api/portopt$", r"^/api/btst$", r"^/api/fact$",
    r"^/api/obt/([A-Za-z0-9.\-]+)$", r"^/api/hivg$", r"^/api/hivg/([A-Za-z0-9._^=\-]+)$",
    r"^/api/hivg/([A-Za-z0-9._^=\-]+)/backfill$", r"^/api/si$", r"^/api/si/([A-Za-z0-9.\-]+)$",
    r"^/api/rels/([A-Za-z0-9.\-]+)$", r"^/api/deb$", r"^/api/deb/([A-Za-z0-9]+)$", r"^/api/vint$",
    r"^/api/vint/([A-Za-z0-9:%_.\-]+)/asof$", r"^/api/vint/([A-Za-z0-9:%_.\-]+)/compare$",
    r"^/api/vint/([A-Za-z0-9:%_.\-]+)$", r"^/api/xl/bdp$", r"^/api/xl/bdh$", r"^/api/xl/bds$", r"^/api/xl/flds$",
    r"^/api/xl/addin\.bas$", r"^/api/ern$", r"^/api/ern/([A-Za-z0-9.\-]+)$", r"^/api/evts$",
    r"^/api/dcf/([A-Za-z0-9.\-]+)/calc$", r"^/api/dcf/([A-Za-z0-9.\-]+)/cases$", r"^/api/dcf/([A-Za-z0-9.\-]+)$",
    r"^/api/pitshares/([A-Za-z0-9]+)$", r"^/api/pitu$", r"^/api/license/status$", r"^/api/license/users$",
    r"^/api/vault/status$", r"^/api/ai/status$", r"^/api/ai/conv$", r"^/api/ai/conv/([0-9a-f]{16})$",
    r"^/api/ai/doc/estimate$", r"^/api/paper$", r"^/api/garch/([A-Za-z0-9._^=\-]+)$", r"^/api/vols/([A-Za-z0-9.\-^]+)$",
    r"^/api/regm/([A-Za-z0-9.\-^]+)$", r"^/api/quotes$", r"^/api/cycl$", r"^/api/infl$", r"^/api/infl/bei$",
    r"^/api/credit$", r"^/api/usdmon$", r"^/api/liq/holdings$", r"^/api/liq/market$", r"^/api/liq/global$",
    r"^/api/liq/stock/([A-Za-z0-9.\-^]+)$", r"^/api/flow$", r"^/api/vcon/([A-Za-z0-9._^=\-]+)$", r"^/api/rmap$",
    r"^/api/expo$", r"^/api/scen$", r"^/api/rrg$", r"^/api/corm$", r"^/api/anom$", r"^/api/draw$",
    r"^/api/draw/([A-Za-z0-9.\-^]+)$", r"^/api/tese$", r"^/api/tese/(\d+)$", r"^/api/deci$", r"^/api/deci/stats$",
    r"^/api/deci/ledger$", r"^/api/deci/(\d+)$", r"^/api/hypo$", r"^/api/hypo/grammar$",
    r"^/api/rbt/([A-Za-z0-9.\-^]+)$", r"^/api/vtgt$", r"^/api/pair$", r"^/api/pair/scan$", r"^/api/fctr$",
    r"^/api/seas/sig/([A-Za-z0-9._^=\-]+)$", r"^/api/ivs/([A-Za-z0-9.]+)$",
)
TODAY_POST = (
    r"^/api/estimates$", r"^/api/estimates/(\d+)/revise$", r"^/api/estimates/(\d+)/remove$", r"^/api/nb/open$",
    r"^/api/nb/new$", r"^/api/nb/stop$", r"^/api/news/poll$", r"^/api/news/sources/([a-z0-9_]+)$",
    r"^/api/connectors/([a-z0-9]+)/key$", r"^/api/connectors/([a-z0-9]+)/test$", r"^/api/drawings/([A-Za-z0-9._^=:%\-]+)$",
    r"^/api/alerts/watch$", r"^/api/alerts/read$", r"^/api/alerts/poll$", r"^/api/salt/rules$", r"^/api/salt/ack$",
    r"^/api/salt/check$", r"^/api/nse/reindex$", r"^/api/snapshot$", r"^/api/snapshots/delete$", r"^/api/air/watch$",
    r"^/api/ern/([A-Za-z0-9.\-]+)/extract$", r"^/api/dcf/([A-Za-z0-9.\-]+)/case$", r"^/api/license/activate$",
    r"^/api/license/bootstrap$", r"^/api/license/logout$", r"^/api/license/users$",
    r"^/api/license/users/([A-Za-z0-9._-]{3,32})/disable$", r"^/api/license/users/([A-Za-z0-9._-]{3,32})/reset$",
    r"^/api/license/users/([A-Za-z0-9._-]{3,32})/revoke$", r"^/api/vault/unlock$", r"^/api/vault/migrate$",
    r"^/api/vault/reset$", r"^/api/ai/settings$", r"^/api/ai/ask$", r"^/api/ai/optimize$",
    r"^/api/ai/conv/([0-9a-f]{16})/delete$", r"^/api/ai/doc/summary$", r"^/api/ai/doc/ask$", r"^/api/ai/news$",
    r"^/api/ai/sql$", r"^/api/paper/orders$", r"^/api/paper/reset$", r"^/api/tese$", r"^/api/deci$",
    r"^/api/hypo/run$", r"^/api/hypo/parse$",
)

def _route_modules_on_disk() -> set[str]:
    """Modules of the package (and of sources/) that assign ROUTES_GET or ROUTES_POST at top level — read with ast,
    so a module another session is still writing cannot break the check by failing to import."""
    found = set()
    for path in sorted(PKG.glob("*.py")) + sorted((PKG / "sources").glob("*.py")):
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except SyntaxError:
            continue
        for node in tree.body:
            targets = node.targets if isinstance(node, ast.Assign) else [node.target] \
                if isinstance(node, (ast.AnnAssign, ast.AugAssign)) else []
            if any(isinstance(t, ast.Name) and t.id in ("ROUTES_GET", "ROUTES_POST") for t in targets):
                rel = path.relative_to(PKG).with_suffix("")
                found.add(".".join(rel.parts))
                break
    return found


def _linear(routes, path, compiled=None):
    # `compiled`: the same patterns already compiled. With thousands of routes, re.match(pattern) overflows re's
    # 512-entry cache and recompiles every pattern on every call (this test took ~45 s that way).
    for (pattern, fn), rx in zip(routes, compiled or [None] * len(routes)):
        if m := (rx.match(path) if rx is not None else re.match(pattern, path)):
            return fn, m.groups()
    return None


class RegistryTest(unittest.TestCase):
    def test_every_module_with_routes_is_registered(self):
        missing = sorted(_route_modules_on_disk() - set(app.ROUTE_MODULES) - set(NOT_REGISTERED))
        self.assertEqual(missing, [], "modules with ROUTES_GET/ROUTES_POST missing from app.ROUTE_MODULES (append them "
                                      f"at the end, or list them in NOT_REGISTERED with the reason): {', '.join(missing)}")

    def test_registry_entries_are_route_modules(self):
        names = [n for n in app.ROUTE_MODULES if n not in (app.APP_GET, app.APP_POST)]
        self.assertEqual(len(names), len(set(names)), "a module is listed twice")
        for name in names:
            mod = app._provider(name)
            self.assertTrue(hasattr(mod, "ROUTES_GET") or hasattr(mod, "ROUTES_POST"), name)

    def test_lists_are_the_modules_lists_in_registry_order(self):
        for attr in ("ROUTES_GET", "ROUTES_POST"):
            expected = [r for n in app.ROUTE_MODULES for r in getattr(app._provider(n), attr, [])]
            self.assertEqual(getattr(app, attr), expected, attr)

    def test_no_duplicate_patterns(self):
        for attr in ("ROUTES_GET", "ROUTES_POST"):
            pats = [p for p, _ in getattr(app, attr)]
            dups = sorted({p for p in pats if pats.count(p) > 1})
            self.assertEqual(dups, [], attr)

    def test_todays_order_is_unchanged(self):
        for attr, today in (("ROUTES_GET", TODAY_GET), ("ROUTES_POST", TODAY_POST)):
            current = [p for p, _ in getattr(app, attr)]
            known, present = set(today), set(current)
            self.assertEqual([p for p in current if p in known], [p for p in today if p in present], attr)

    def test_core_routes_keep_their_place(self):
        self.assertEqual([p for p, _ in app.ROUTES_GET[:18]], list(TODAY_GET[:18]))
        post = [p for p, _ in app.ROUTES_POST]
        self.assertLess(post.index(r"^/api/nb/stop$"), post.index(r"^/api/news/poll$"))


class DispatchTest(unittest.TestCase):
    def test_first_segment(self):
        cases = {
            r"^/api/health$": "health", r"^/api/fin/([A-Za-z0-9._^=\-]+)$": "fin", r"^/api/_routes$": "_routes",
            r"^/api/pro-list$": "pro-list", r"/api/xl/PersonalBB\.bas$": "xl",
            r"^/api/(a|b)/x$": None,           # alternation
            r"^/api/x$|^/api/y$": None,        # top-level alternation
            r"^/api/items?$": None,            # quantified segment
            r"^/api/x/?$": None,               # optional slash: '/api/x' and '/api/xy' are not told apart
            r"^/api/health": None,             # unterminated: also matches /api/healthz
            r"^/api/x\.json$": None,           # escaped character in the segment
            r"(?i)^/api/x$": None, r"^/static/x$": None,
        }
        for pattern, seg in cases.items():
            self.assertEqual(app.first_segment(pattern), seg, pattern)

    def test_table_agrees_with_a_linear_scan(self):
        for routes in (app.ROUTES_GET, app.ROUTES_POST):
            table = app.RouteTable(routes)
            compiled = [re.compile(p) for p, _ in routes]
            paths = {"/", "/api", "/api/", "/api/nope", "/api/health\n", "/api/health/", "/api/fin/PETR4\n",
                     "/api/series/SGS:432", "/api/snapshots/1.csv", "/api/cenb/copom/ata/250", "/api/vcon/^BVSP"}
            for pattern, fn in routes:
                example = apidoc.template(pattern, [])[1]
                paths |= {example, example + "x", example + "/x", example.upper()}
            for path in sorted(paths):
                self.assertEqual(table.match(path), _linear(routes, path, compiled), path)

    def test_unpinned_patterns_keep_their_precedence(self):
        def first(q):
            return "first"

        def second(q):
            return "second"
        table = app.RouteTable([(r"^/api/(a|b)/x$", first), (r"^/api/a/x$", second), (r"^/api/a/(.+)$", first)])
        self.assertIs(table.match("/api/a/x")[0], first)
        self.assertEqual(app.RouteTable([(r"^/api/a/x$", second), (r"^/api/(a|b)/x$", first)]).match("/api/a/x")[0],
                         second)

    def test_table_follows_a_patched_or_extended_list(self):
        routes = [(r"^/api/one$", lambda q: 1)]
        self.assertIsNotNone(app._match("TEST", routes, "/api/one"))
        routes.append((r"^/api/two$", lambda q: 2))
        self.assertIsNotNone(app._match("TEST", routes, "/api/two"))
        self.assertIsNone(app._match("TEST", [(r"^/api/three$", lambda q: 3)], "/api/two"))


class ServerCase(unittest.TestCase):
    threads = 2

    def setUp(self):
        self.srv = app.Server(("127.0.0.1", 0), app.Handler, threads=self.threads)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        patch = mock.patch.object(app.license, "allowed", lambda p: True)
        patch.start()
        self.addCleanup(patch.stop)

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()

    def request(self, method, path, headers=None, body=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request(method, path, body=body, headers={"Host": f"127.0.0.1:{self.port}", **(headers or {})})
        r = c.getresponse()
        data = r.read()
        c.close()
        return r, data


TAURI = {"Sec-Fetch-Site": "cross-site", "Origin": "http://tauri.localhost"}
EVIL = {"Sec-Fetch-Site": "cross-site", "Origin": "https://evil.example", "Referer": "https://evil.example/page"}


class CrossSiteGuardTest(ServerCase):
    def refusal(self, **headers):
        return app.refusal({"Host": "127.0.0.1:18100", **{k.replace("_", "-"): v for k, v in headers.items()}})

    def test_app_and_local_clients_pass(self):
        self.assertIsNone(self.refusal(Sec_Fetch_Site="cross-site", Origin="http://tauri.localhost"))  # Tauri fetch
        self.assertIsNone(self.refusal(Sec_Fetch_Site="cross-site", Origin="tauri://localhost"))       # macOS shell
        # A docviewer iframe navigating from the Tauri page sends no Origin, only the page as Referer.
        self.assertIsNone(self.refusal(Sec_Fetch_Site="cross-site", Referer="http://tauri.localhost/"))
        self.assertIsNone(self.refusal(Sec_Fetch_Site="cross-site", Origin="http://localhost:1420"))   # dev UI direct
        self.assertIsNone(self.refusal(Sec_Fetch_Site="same-origin", Origin="http://127.0.0.1:1433"))  # Vite proxy
        self.assertIsNone(self.refusal(Sec_Fetch_Site="same-site"))
        self.assertIsNone(self.refusal(Sec_Fetch_Site="none"))                                          # typed URL
        self.assertIsNone(self.refusal())                                     # curl, Excel WEBSERVICE, notebooks

    def test_other_sites_are_refused(self):
        bad = [{"Origin": "https://evil.example"}, {"Referer": "https://evil.example/page"}, {},
               {"Origin": "null"}, {"Referer": "http://tauri.localhost.evil.example/"},
               {"Referer": "https://evil.example/?next=http://tauri.localhost/"},
               {"Origin": "https://evil.example", "Referer": "https://evil.example/"}]
        for extra in bad:
            for site in ("cross-site", "Cross-Site"):
                self.assertEqual(self.refusal(Sec_Fetch_Site=site, **extra), "cross-site request not allowed", extra)

    def test_host_guard_still_first(self):
        self.assertEqual(app.refusal({"Host": "evil.example", **TAURI}), "host not allowed")

    def test_over_http_every_method(self):
        for method in ("GET", "POST", "OPTIONS"):
            r, body = self.request(method, "/api/health", EVIL)
            self.assertEqual(r.status, 403, method)
            self.assertEqual(json.loads(body)["error"], "cross-site request not allowed")
        self.assertEqual(self.request("GET", "/api/health", TAURI)[0].status, 200)
        self.assertEqual(self.request("OPTIONS", "/api/health", TAURI)[0].status, 204)
        self.assertEqual(self.request("GET", "/api/health", {"Sec-Fetch-Site": "cross-site",
                                                             "Referer": "http://tauri.localhost/"})[0].status, 200)
        self.assertEqual(self.request("GET", "/api/health")[0].status, 200)
        # POST keeps its own Origin check: a foreign Origin is refused even when the browser calls it same-site.
        r, body = self.request("POST", "/api/news/poll", {"Sec-Fetch-Site": "same-site", "Origin": "http://localhost:3000"})
        self.assertEqual((r.status, json.loads(body)["error"]), (403, "origin not allowed"))


class PoolTest(ServerCase):
    def test_thread_count_from_environment(self):
        for value, n in ((None, 16), ("4", 4), ("abc", 16), ("0", 1), ("9999", 256)):
            env = {k: v for k, v in os.environ.items() if k != "PERSONALBB_HTTP_THREADS"}
            if value is not None:
                env["PERSONALBB_HTTP_THREADS"] = value
            with mock.patch.dict(os.environ, env, clear=True):
                self.assertEqual(app.http_threads(), n, value)

    def test_concurrency_is_bounded_and_threads_are_reused(self):
        inside, peak, names = [0], [0], set()
        lock, release = threading.Lock(), threading.Event()

        def slow(q):
            with lock:
                inside[0] += 1
                peak[0] = max(peak[0], inside[0])
                names.add(threading.current_thread().name)
            release.wait(10)
            with lock:
                inside[0] -= 1
            return {"ok": True}

        results = []
        with mock.patch.object(app, "ROUTES_GET", [(r"^/api/slow$", slow)] + app.ROUTES_GET):
            clients = [threading.Thread(target=lambda: results.append(self.request("GET", "/api/slow")[0].status))
                       for _ in range(5)]
            for c in clients:
                c.start()
            deadline = time.monotonic() + 5
            while inside[0] < self.threads and time.monotonic() < deadline:
                time.sleep(0.01)
            time.sleep(0.2)                       # the other three stay queued: no third thread is started
            self.assertEqual(inside[0], self.threads)
            release.set()
            for c in clients:
                c.join(10)
        self.assertEqual(results, [200] * 5)
        self.assertEqual(peak[0], self.threads)
        self.assertTrue(names <= {f"http-{i}" for i in range(self.threads)}, names)

    def test_streaming_response_through_the_pool(self):
        stream = [(r"^/api/stream$", lambda q: ai.Stream(iter([{"type": "delta", "n": i} for i in range(3)])))]
        with mock.patch.object(app, "ROUTES_GET", stream + app.ROUTES_GET):
            r, body = self.request("GET", "/api/stream")
        self.assertEqual(r.status, 200)
        self.assertIsNone(r.getheader("Content-Length"))   # HTTP/1.0: the closed connection ends the stream
        self.assertEqual([json.loads(line)["n"] for line in body.splitlines()], [0, 1, 2])

    def test_idle_connection_releases_its_thread(self):
        with mock.patch.object(app.Handler, "timeout", 0.3):
            idle = [socket.create_connection(("127.0.0.1", self.port)) for _ in range(self.threads)]
            try:
                t0 = time.monotonic()
                self.assertEqual(self.request("GET", "/api/health")[0].status, 200)
                self.assertLess(time.monotonic() - t0, 5)
            finally:
                for s in idle:
                    s.close()

    def test_close_stops_the_threads(self):
        threads = list(self.srv._threads)
        self.srv.shutdown()
        self.srv.server_close()
        for t in threads:
            t.join(5)
            self.assertFalse(t.is_alive(), t.name)
        self.srv = app.Server(("127.0.0.1", 0), app.Handler, threads=1)  # for tearDown
        threading.Thread(target=self.srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()

    def test_port_in_use_reports_the_bind_error(self):
        with self.assertRaises(OSError):  # not an AttributeError from server_close() on the half-built server
            app.Server(self.srv.server_address, app.Handler, threads=1)


def _handler(body: bytes, length=None):
    """A Handler with just what the body readers use."""
    h = app.Handler.__new__(app.Handler)
    h.rfile = io.BytesIO(body)
    h.headers = {"Content-Length": str(len(body) if length is None else length), "X-Filename": "COTAHIST_D.TXT"}
    return h


class UploadTest(ServerCase):
    def test_large_body_is_spooled_to_disk(self):
        body = os.urandom(3000)
        with mock.patch.object(app, "UPLOAD_SPOOL_BYTES", 1024), mock.patch.object(app, "_CHUNK", 700):
            with _handler(body)._upload() as f:
                self.assertTrue(f._rolled)          # past the threshold the data lives in a temp file
                self.assertEqual(f.read(), body)
        with _handler(b"small")._upload() as f:
            self.assertFalse(f._rolled)
            self.assertEqual(f.read(), b"small")

    def test_invalid_bodies(self):
        with mock.patch.object(app, "UPLOAD_MAX_BYTES", 100):
            for length, msg in (("101", "upload too large"), ("-1", "invalid Content-Length"),
                                ("abc", "invalid Content-Length"), ("50", "request body truncated")):
                for read in ("_upload", "_body"):
                    with self.assertRaises(ValueError) as cm:
                        getattr(_handler(b"x" * 10, length), read)()
                    self.assertEqual(str(cm.exception), msg, (length, read))

    def test_cotahist_import_over_http(self):
        line = (b"01" + b"20261026" + b"02" + b"TEST3".ljust(12) + b"010" + b"TEST SA".ljust(12) + b"ON".ljust(10)
                + b"0" * 7 + b"0000000000100" + b"0000000000120" + b"0000000000090" + b"0" * 13 + b"0000000000110"
                + b"0" * 26 + b"00010" + b"0" * 18 + b"0" * 18 + b"0" * 22 + b"0000001" + b"0" * 13
                + b"BRTESTACNOR0" + b"000")
        self.assertEqual(len(line), 245)
        with mock.patch.object(app, "UPLOAD_SPOOL_BYTES", 64):
            r, body = self.request("POST", "/api/import/cotahist", {"X-Filename": "COTAHIST_D26102026.TXT"},
                                   body=line + b"\r\n")
        self.assertEqual(r.status, 200, body)
        out = json.loads(body)
        self.assertEqual((out["file"], out["rows"], out["first"]), ("COTAHIST_D26102026.TXT", 1, "2026-10-26"))

    def test_rms_upload_over_http(self):
        from personalbb_worker import rms
        with mock.patch.object(rms, "FREEZE_ON_SAVE", False), mock.patch.object(app, "UPLOAD_SPOOL_BYTES", 16):
            r, body = self.request("POST", "/api/rms/upload?tickers=VALE3", {"X-Filename": "nota%20http.md"},
                                   body=b"# Nota via HTTP\n\ncorpo unico enviado cru")
            self.assertEqual(r.status, 200, body)
            doc = json.loads(body)["created"][0]
            self.assertEqual((doc["title"], doc["tickers"][0]), ("Nota via HTTP", "VALE3"))
            r, body = self.request("POST", f"/api/rms/upload?doc_id={doc['id']}", {"X-Filename": "anexo.txt"},
                                   body=b"conteudo do anexo")
            self.assertEqual(r.status, 200, body)
            self.assertEqual(json.loads(body)["attachment"]["name"], "anexo.txt")
            r, body = self.request("POST", "/api/rms/upload?doc_id=999999", {"X-Filename": "a.txt"}, body=b"x")
            self.assertEqual(r.status, 404, body)
            r, body = self.request("POST", "/api/rms/upload", {"X-Filename": "a.txt"}, body=b"")
            self.assertEqual(r.status, 400, body)

    def test_oversized_upload_refused_before_reading(self):
        # Only the headers are sent: a server that tried to read the 11 announced bytes would wait for them until the
        # client times out. Sending the body too made the test flaky on Windows: the server closes with those bytes
        # unread, the stack answers with a reset, and under load that reset can reach the client before it has read
        # the 400 (ConnectionResetError instead of the answer).
        with mock.patch.object(app, "UPLOAD_MAX_BYTES", 10):
            c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
            self.addCleanup(c.close)
            c.putrequest("POST", "/api/import/cotahist", skip_host=True)
            c.putheader("Host", f"127.0.0.1:{self.port}")
            c.putheader("Content-Length", "11")
            c.endheaders()
            r = c.getresponse()
            body = r.read()
        self.assertEqual((r.status, json.loads(body)["error"]), (400, "upload too large"))

    def test_apidoc_still_lists_the_inline_routes(self):
        paths = {(x["method"], x["path"]) for x in apidoc.routes()["routes"]}
        for path in ("/api/import/cotahist", "/api/ledger", "/api/ledger/{id}/reverse", "/api/rms/upload"):
            self.assertIn(("POST", path), paths)


class PollersTest(unittest.TestCase):
    def test_every_poller_starts(self):
        names = ("newsfeed", "alerts", "aircraft", "ivhist", "debentures", "salt", "backup", "cachegc")
        patches = [mock.patch.object(getattr(app, n), "start_poller") for n in names]
        started = {n: p.start() for n, p in zip(names, patches)}
        for p in patches:
            self.addCleanup(p.stop)
        with mock.patch.object(app.threading, "Thread"):
            app._start_pollers()
        for name, poller in started.items():
            poller.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
