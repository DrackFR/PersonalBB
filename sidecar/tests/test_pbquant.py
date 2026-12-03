"""PBQuant Desktop server manager (pbquant.py), its boot script and the shell's proxy rules.

The lifecycle tests run a tiny stdlib stand-in for the Jupyter server (same token check, /api/status and
/api/shutdown), so they need no pack. The tests in RealServerTest run the real JupyterLab and are skipped unless the
`pbquant` pack is installed in the suite's packs dir (scripts/test_with_packs.py --ensure analysis,pbquant).
"""

import _isolation  # noqa: F401  (must come before personalbb_worker)

import importlib.util
import json
import os
import socket
import sys
import textwrap
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from personalbb_worker import config, packs, pbquant

FAKE_SERVER = textwrap.dedent('''
    import json, os, sys, threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from pathlib import Path
    cfg = json.loads((Path(os.environ["JUPYTER_CONFIG_DIR"]) / "jupyter_server_config.json").read_text(encoding="utf-8"))
    token = os.environ["JUPYTER_TOKEN"]
    Path(os.environ["JUPYTER_RUNTIME_DIR"], "fake-env.json").write_text(json.dumps(dict(os.environ)), encoding="utf-8")
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def _go(self):
            ok = self.headers.get("Authorization") == "token " + token
            lost = os.environ.get("FAKE_PBQ_MODE") == "noshell" and self.path.startswith("/pbquant")
            self.send_response(404 if ok and lost else 200 if ok else 403); self.send_header("Content-Length", "2"); self.end_headers()
            self.wfile.write(b"{}")
            if ok and self.path == "/api/shutdown":
                threading.Thread(target=srv.shutdown, daemon=True).start()
        do_GET = do_POST = _go
    srv = ThreadingHTTPServer(("127.0.0.1", cfg["ServerApp"]["port"]), H)
    if os.environ.get("FAKE_PBQ_MODE") == "exit":
        print("boom http://127.0.0.1/?token=SECRETSECRET"); sys.exit(3)
    srv.serve_forever()
''')


def _load_by_path(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class PureTest(unittest.TestCase):
    def test_folders_are_under_the_state_dir_and_not_the_real_one(self):
        self.assertEqual(pbquant.root(), Path(config.STATE_DIR) / "pbquant")
        self.assertFalse(config.inside_real_root(pbquant.root()))
        self.assertEqual(pbquant.work_dir().parent, pbquant.root())

    def test_guard_refuses_the_real_folder_from_a_test_profile(self):
        with mock.patch.object(config, "STATE_DIR", config.REAL_ROOT / "state"):
            with self.assertRaises(RuntimeError):
                pbquant._guard()

    def test_link_targets(self):
        info = {"port": 4567, "token": "tok en/+"}
        self.assertEqual(pbquant.link(info), "http://127.0.0.1:4567/pbquant/?token=tok+en%2F%2B")
        self.assertTrue(pbquant.link(info, "help").startswith("http://127.0.0.1:4567/pbquant/help?token="))
        self.assertIn("/pbquant/help/examples?", pbquant.link(info, "examples"))
        url = pbquant.link(info, "project", "Exemplo - Pares (2)", "en", "light")
        self.assertIn("/pbquant/project/Exemplo%20-%20Pares%20%282%29?", url)
        self.assertTrue(url.endswith("&lang=en&theme=light"))
        self.assertNotIn("lang=", pbquant.link(info, "home", None, "xx", "neon"))

    def test_link_refuses_bad_ids_and_targets(self):
        info = {"port": 1, "token": "t"}
        for bad in (None, "", "../x", "a/b", "a\\b", "x?token=1", "a#b", "ends.", "ends ", " lead", "a" * 81, 7):
            with self.subTest(id=bad), self.assertRaises(ValueError):
                pbquant.link(info, "project", bad)
        with self.assertRaises(ValueError):
            pbquant.link(info, "lab")

    def test_child_env_is_scrubbed_and_isolated(self):
        leak = {"BRAPI_TOKEN": "k1", "ANTHROPIC_API_KEY": "k2", "PERSONALBB_TOKEN": "k3", "PYTHONPATH": "x",
                "JUPYTER_CONFIG_DIR": "elsewhere", "PATH": os.environ.get("PATH", "")}
        with mock.patch.dict(os.environ, leak):
            env = pbquant.child_env("the-token")
        for k in ("BRAPI_TOKEN", "ANTHROPIC_API_KEY", "PERSONALBB_TOKEN", "PYTHONPATH"):
            self.assertNotIn(k, env)
        self.assertEqual(env["JUPYTER_TOKEN"], "the-token")
        j = pbquant.jupyter_dir()
        for k, sub in (("JUPYTER_CONFIG_DIR", "config"), ("JUPYTER_DATA_DIR", "data"), ("JUPYTER_RUNTIME_DIR", "runtime"),
                       ("IPYTHONDIR", "ipython")):
            self.assertEqual(env[k], str(j / sub))
        self.assertEqual(env["PERSONALBB_STATE_DIR"], str(config.STATE_DIR))
        self.assertEqual(env["PERSONALBB_PROFILE"], "test")  # a kernel importing personalbb_worker keeps the guard
        self.assertEqual(env["PERSONALBB_URL"], f"http://127.0.0.1:{config.PORT}")
        self.assertEqual(env["PBQUANT_SITE"].split(os.pathsep)[0], str(pbquant.LIB_DIR))

    def test_server_config(self):
        cfg = pbquant.server_config(18999)
        app = cfg["ServerApp"]
        self.assertEqual((app["ip"], app["port"], app["port_retries"], app["open_browser"]), ("127.0.0.1", 18999, 0, False))
        self.assertEqual(app["root_dir"], str(pbquant.work_dir()))
        self.assertIs(app["jpserver_extensions"]["pbquant_ext"], True)
        self.assertFalse(app["allow_remote_access"])
        self.assertEqual(cfg["KernelSpecManager"]["allowed_kernelspecs"], ["pbquant"])
        self.assertNotIn("token", json.dumps(cfg).lower())
        lab = pbquant.lab_config()["LabApp"]
        self.assertIsNone(lab["news_url"])
        self.assertIn("NeverCheckForUpdate", lab["check_for_updates_class"])

    def test_kernel_spec_runs_the_boot_script_in_this_interpreter(self):
        spec = pbquant.kernel_spec()
        self.assertEqual(spec["argv"][0], sys.executable)
        self.assertEqual(spec["argv"][-4:], [str(pbquant.BOOT), "kernel", "-f", "{connection_file}"])
        self.assertTrue(pbquant.BOOT.is_file())

    def test_route_shapes(self):
        self.assertEqual([p for p, _ in pbquant.ROUTES_GET], [r"^/api/pbq/status$"])
        self.assertEqual({p for p, _ in pbquant.ROUTES_POST},
                         {r"^/api/pbq/start$", r"^/api/pbq/open$", r"^/api/pbq/stop$"})
        with self.assertRaises(ValueError):
            pbquant.h_open({"target": "nope"})


class BootTest(unittest.TestCase):
    def test_activate_puts_the_folders_first_in_order(self):
        boot = _load_by_path("pbq_boot_under_test", pbquant.BOOT)
        saved = list(sys.path)
        try:
            a, b = os.path.join(_isolation.TMP, "site-a"), os.path.join(_isolation.TMP, "site-b")
            got = boot.activate(os.pathsep.join([a, b, ""]))
            self.assertEqual(got, [a, b])
            self.assertEqual(sys.path[:2], [a, b])
            boot.activate(os.pathsep.join([b, a]))  # idempotent, last call wins the order, no duplicates
            self.assertEqual(sys.path[:2], [b, a])
            self.assertEqual(sys.path.count(a), 1)
        finally:
            sys.path[:] = saved

    def test_boot_imports_nothing_from_the_worker(self):
        src = pbquant.BOOT.read_text(encoding="utf-8")
        self.assertNotRegex(src, r"(?m)^\s*(from|import)\s+personalbb_worker")
        self.assertEqual(boot_main_usage(), 2)


def boot_main_usage() -> int:
    boot = _load_by_path("pbq_boot_usage", pbquant.BOOT)
    with open(os.devnull, "w") as null, mock.patch.object(sys, "stderr", null):
        return boot.main(["boot.py", "bogus"])


class ExtensionRulesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ext = _load_by_path("pbquant_ext_under_test", pbquant.LIB_DIR / "pbquant_ext" / "__init__.py")

    def test_only_plain_pbq_routes_are_forwarded(self):
        with mock.patch.dict(os.environ, {"PERSONALBB_URL": "http://127.0.0.1:18140"}):
            self.assertEqual(self.ext.target_url("projects"), "http://127.0.0.1:18140/api/pbq/projects")
            self.assertEqual(self.ext.target_url("projects/snapshots", "id=a%20b"),
                             "http://127.0.0.1:18140/api/pbq/projects/snapshots?id=a%20b")
            for bad in ("", "/projects", "projects/", "../ledger", "projects/../../ledger", "a//b", "a%2f..%2fledger",
                        "projects?x=1", "a b", "a\\b", "http://evil"):
                with self.subTest(rest=bad), self.assertRaises(ValueError):
                    self.ext.target_url(bad)

    def test_the_worker_address_must_be_loopback_http(self):
        for bad in ("", "https://127.0.0.1:1", "http://example.com:80", "http://127.0.0.1", "http://127.0.0.1:1/x",
                    "http://127.0.0.1:1@evil.com", "http://10.0.0.5:18100"):
            with self.subTest(url=bad), mock.patch.dict(os.environ, {"PERSONALBB_URL": bad}):
                with self.assertRaises(ValueError):
                    self.ext.worker_url()

    def test_the_extension_does_not_import_the_worker(self):
        src = (pbquant.LIB_DIR / "pbquant_ext" / "__init__.py").read_text(encoding="utf-8")
        self.assertNotRegex(src, r"(?m)^\s*(from|import)\s+personalbb_worker")
        self.assertEqual(self.ext._jupyter_server_extension_points(), [{"module": "pbquant_ext"}])


class LifecycleTest(unittest.TestCase):
    """start / running / stop against the stand-in server."""

    def setUp(self):
        self.fake = Path(_isolation.TMP) / "fake_jupyter.py"
        self.fake.write_text(FAKE_SERVER, encoding="utf-8")
        ps = [mock.patch.object(pbquant, "BOOT", self.fake), mock.patch.object(packs, "require", lambda pack: None),
              mock.patch.object(pbquant, "pack_installed", lambda: False), mock.patch.object(pbquant, "START_TIMEOUT", 20.0)]
        for p in ps:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(pbquant.stop)

    def test_start_reuse_stop(self):
        self.assertIsNone(pbquant.running())
        info = pbquant.start()
        self.assertTrue(pbquant._alive(info["pid"]))
        self.assertEqual(pbquant._api(info, "/api/status"), 200)
        self.assertEqual(pbquant._api({**info, "token": "wrong"}, "/api/status"), 403)
        self.assertEqual(pbquant.start()["pid"], info["pid"])  # reused, not a second server
        self.assertEqual(pbquant.running()["port"], info["port"])
        # what the child was given
        env = json.loads((pbquant.jupyter_dir() / "runtime" / "fake-env.json").read_text(encoding="utf-8"))
        self.assertEqual(env["JUPYTER_TOKEN"], info["token"])
        self.assertNotIn(info["token"], " ".join(pbquant._python_argv()))
        spec = json.loads((pbquant.jupyter_dir() / "data" / "kernels" / "pbquant" / "kernel.json").read_text(encoding="utf-8"))
        self.assertEqual(spec["display_name"], "PBQuant Python 3")
        self.assertTrue((pbquant.work_dir() / "projects").is_dir())
        out = pbquant.h_open({"target": "project", "id": "Meu projeto", "lang": "pt"})
        self.assertIn(f"127.0.0.1:{info['port']}/pbquant/project/Meu%20projeto?token=", out["url"])
        pub = pbquant.h_start({})["server"]
        self.assertEqual(pub["state"], "up")
        self.assertNotIn("token", pub)
        res = pbquant.stop()
        self.assertTrue(res["stopped"])
        self.assertFalse(pbquant._alive(info["pid"]))
        self.assertIsNone(pbquant.running())
        self.assertEqual(pbquant.stop(), {"stopped": False})

    def test_a_dead_registration_is_dropped_and_a_foreign_process_is_left_alone(self):
        # a registration whose pid is alive (this test process) but which does not answer to the token
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        pbquant._write_json(pbquant._registry(), {"pid": os.getpid(), "port": port, "token": "x", "exe": "other.exe",
                                                    "boot": "other.py"})
        self.assertIsNone(pbquant.running())
        info = pbquant.start()  # must not kill os.getpid(): we are still here to assert
        self.assertNotEqual(info["pid"], os.getpid())
        self.assertEqual(pbquant.running()["pid"], info["pid"])

    def test_a_server_that_exits_reports_its_log_without_the_token(self):
        with mock.patch.dict(os.environ, {"FAKE_PBQ_MODE": "exit"}), \
                mock.patch.object(pbquant, "_ENV_KEEP", pbquant._ENV_KEEP | {"FAKE_PBQ_MODE"}):
            with self.assertRaises(pbquant.ServerFailed) as cm:
                pbquant.start()
        self.assertIn("boom", str(cm.exception))
        self.assertNotIn("SECRETSECRET", str(cm.exception))
        self.assertIsNone(pbquant._load())

    def test_a_server_without_the_shell_is_not_reported_as_started(self):
        with mock.patch.dict(os.environ, {"FAKE_PBQ_MODE": "noshell"}),                 mock.patch.object(pbquant, "_ENV_KEEP", pbquant._ENV_KEEP | {"FAKE_PBQ_MODE"}):
            with self.assertRaises(pbquant.ServerFailed) as cm:
                pbquant.start()
        self.assertIn("PBQuant shell", str(cm.exception))
        self.assertIsNone(pbquant._load())
        self.assertIsNone(pbquant.running())

    def test_without_the_pack_start_asks_for_it(self):
        with mock.patch.object(packs, "require", side_effect=packs.PackMissing("pbquant", {"download": 1}, "x")):
            with self.assertRaises(packs.PackMissing) as cm:
                pbquant.h_start({})
        self.assertEqual(cm.exception.status, 424)

    def test_status_never_carries_the_token(self):
        info = pbquant.start()
        st = pbquant.status()
        self.assertEqual(st["server"]["port"], info["port"])
        self.assertNotIn(info["token"], json.dumps(st))
        self.assertEqual(st["pack"]["id"], "pbquant")
        self.assertEqual([r["id"] for r in st["pack"]["requires"]], ["analysis"])


def _pack_ready() -> bool:
    try:
        return packs.available("pbquant") and pbquant.pack_installed()
    except Exception:  # noqa: BLE001
        return False


@unittest.skipUnless(_pack_ready(), "needs the pbquant pack (scripts/test_with_packs.py --ensure analysis,pbquant)")
class RealServerTest(unittest.TestCase):
    """The real JupyterLab from the pack, with a stand-in worker behind the shell's proxy."""

    @classmethod
    def setUpClass(cls):
        calls = cls.calls = []

        class Worker(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _go(self):
                n = int(self.headers.get("Content-Length") or 0)
                calls.append((self.command, self.path, self.rfile.read(n), self.headers.get("Origin"), self.headers.get("Cookie")))
                body = json.dumps({"echo": self.path}).encode()
                self.send_response(409 if self.path.endswith("/conflict") else 200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            do_GET = do_POST = _go

        cls.worker = ThreadingHTTPServer(("127.0.0.1", 0), Worker)
        threading.Thread(target=cls.worker.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        cls.port_patch = mock.patch.object(config, "PORT", cls.worker.server_address[1])
        cls.port_patch.start()
        cls.info = pbquant.start()

    @classmethod
    def tearDownClass(cls):
        pbquant.stop()
        cls.port_patch.stop()
        cls.worker.shutdown()

    def _get(self, path, token=True, method="GET", data=None):
        req = urllib.request.Request(f"http://127.0.0.1:{self.info['port']}{path}", method=method, data=data,
                                     headers={"Authorization": f"token {self.info['token']}"} if token else {})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
        try:
            with opener.open(req, timeout=30) as r:
                return r.status, r.read(), r.headers
        except urllib.error.HTTPError as e:
            return e.code, e.read(), e.headers

    def test_only_our_kernel_is_offered(self):
        status, body, _ = self._get("/api/kernelspecs")
        self.assertEqual(status, 200)
        specs = json.loads(body)
        self.assertEqual(specs["default"], "pbquant")
        self.assertEqual(list(specs["kernelspecs"]), ["pbquant"])

    def test_the_shell_needs_the_login(self):
        for path in ("/pbquant/", "/pbquant/help/examples", "/pbquant/api/status", "/pbquant/pql/catalog.json", "/lab"):
            with self.subTest(path=path):
                self.assertIn(self._get(path, token=False)[0], (302, 403))

    def test_the_shell_is_served(self):
        status, body, headers = self._get("/pbquant/project/Anything")
        if (pbquant.LIB_DIR / "pbquant_ext" / "static" / "index.html").is_file():
            self.assertEqual(status, 200)
            self.assertIn(b"<html", body.lower())
            self.assertEqual(headers["Cache-Control"], "no-store")
        else:
            self.assertEqual(status, 404)

    def test_the_proxy_forwards_only_pbq_routes(self):
        self.calls.clear()
        status, body, _ = self._get("/pbquant/api/projects/snapshots?id=a%20b")
        self.assertEqual((status, json.loads(body)), (200, {"echo": "/api/pbq/projects/snapshots?id=a%20b"}))
        status, _, _ = self._get("/pbquant/api/projects/conflict", method="POST", data=b'{"id": "x"}')
        self.assertEqual(status, 409)  # the worker's status code is passed on
        self.assertEqual([(c[0], c[1], c[2]) for c in self.calls],
                         [("GET", "/api/pbq/projects/snapshots?id=a%20b", b""), ("POST", "/api/pbq/projects/conflict", b'{"id": "x"}')])
        self.assertTrue(all(c[3] is None and c[4] is None for c in self.calls))  # no Origin, no Jupyter cookies passed on
        self.calls.clear()
        for bad in ("/pbquant/api/..%2F..%2Fledger", "/pbquant/api/projects/../../ledger", "/pbquant/api/"):
            with self.subTest(path=bad):
                self.assertNotEqual(self._get(bad)[0], 200)
        self.assertEqual([c for c in self.calls if not c[1].startswith("/api/pbq/")], [])

    def test_terminals_are_off(self):
        self.assertEqual(self._get("/api/terminals")[0], 404)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


if __name__ == "__main__":
    unittest.main()
