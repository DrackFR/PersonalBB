"""Packs (packs.py): detection, install from a wheelhouse, removal, refusals, the 424 mapping and the real lock file.
Everything runs against a fake manifest/lock/wheelhouse in temp dirs (module paths and config.PACKS_DIR are patched);
the real packs folder and PERSONALBB_TEST_PACKS_DIR are never written."""

import _isolation  # noqa: F401  (must precede personalbb_worker imports)

import base64
import hashlib
import importlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from personalbb_worker import app, config, packs

HERE = Path(__file__).resolve().parent
SRC = HERE.parent / "src"
REPO = HERE.parents[1]
HAS_PIP = importlib.util.find_spec("pip") is not None


def make_wheel(folder: Path, name: str, version: str, body: str) -> Path:
    dist = f"{name}-{version}"
    files = {f"{name}/__init__.py": body,
             f"{dist}.dist-info/METADATA": f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n",
             f"{dist}.dist-info/WHEEL": "Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\nTag: py3-none-any\n"}
    rec = [f"{n},sha256={base64.urlsafe_b64encode(hashlib.sha256(c.encode()).digest()).rstrip(b'=').decode()},{len(c)}"
           for n, c in files.items()] + [f"{dist}.dist-info/RECORD,,"]
    files[f"{dist}.dist-info/RECORD"] = "\n".join(rec) + "\n"
    out = folder / f"{dist}-py3-none-any.whl"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for n, c in files.items():
            z.writestr(n, c)
    return out


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _n(s):
    return re.sub(r"[-_.]+", "-", s).lower()


MARKER_ENV = {"python_version": "3.13", "python_full_version": "3.13.17", "sys_platform": "win32", "platform_system": "Windows",
              "os_name": "nt", "implementation_name": "cpython", "platform_python_implementation": "CPython",
              "platform_machine": "AMD64", "platform_release": "", "platform_version": "", "extra": ""}


def parse_requirement(line: str) -> tuple[str, str, str]:
    """(name, specifier, marker) of a Requires-Dist line; extras in the name are dropped."""
    m = re.match(r"^\s*([A-Za-z0-9._-]+)\s*(?:\[[^\]]*\])?\s*(\(?[^;()]*\)?)?\s*(?:;\s*(.*))?$", line)
    assert m, line
    return m.group(1), (m.group(2) or "").strip().strip("()").strip(), (m.group(3) or "").strip()


def eval_marker(marker: str) -> bool:
    """A small PEP 508 marker evaluator for the Windows / Python 3.13 target (no eval)."""
    toks = re.findall(r"\(|\)|\"[^\"]*\"|'[^']*'|~=|===|==|!=|<=|>=|<|>|[A-Za-z_][A-Za-z0-9_.]*", marker)
    pos = [0]

    def peek():
        return toks[pos[0]] if pos[0] < len(toks) else None

    def take():
        pos[0] += 1
        return toks[pos[0] - 1]

    def operand():
        t = take()
        return t[1:-1] if t[0] in "'\"" else MARKER_ENV[t]

    def atom():
        if peek() == "(":
            take()
            v = expr_or()
            assert take() == ")"
            return v
        left_tok = peek()
        left = operand()
        op = take()
        if op == "not":
            assert take() == "in"
            op = "not in"
        right = operand()
        if left_tok in ("python_version", "python_full_version") and op in ("==", "!=", "<", ">", "<=", ">=", "~="):
            return packs._in_range(left, op + right)
        return {"==": left == right, "!=": left != right, "in": left in right, "not in": left not in right}[op]

    def expr_and():
        v = atom()
        while peek() == "and":
            take()
            v = atom() and v
        return v

    def expr_or():
        v = expr_and()
        while peek() == "or":
            take()
            v = expr_and() or v
        return v
    out = expr_or()
    assert pos[0] == len(toks), marker
    return out


class FakePacks(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pbb_packs_test_"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.wh = self.tmp / "wheelhouse"
        self.wh.mkdir()
        wa = make_wheel(self.wh, "pbbfakea", "1.0", "X = 1\n")
        wb = make_wheel(self.wh, "pbbfakeb", "1.2", "import pbbfakea\nY = 2\n")
        ws = make_wheel(self.wh, "pbbshared", "1.0", "Z = 3\n")  # a dist listed by both packs, like typing-extensions

        def pk(name, ver, imp, req):
            return {"title": [f"{name} pt", f"{name} en"], "enables": ["x", "y"], "requires": req,
                    "imports": {imp: ">=1.0,<2"}, "size_mb": {"download": 0.1, "disk": 0.2},
                    "dists": [{"name": imp, "version": ver, "license": "MIT"},
                              {"name": "pbbshared", "version": "1.0", "license": "MIT"}]}
        (self.tmp / "packs.json").write_text(json.dumps({"version": 1, "target": packs.interpreter_tag(), "packs": {
            "fakea": pk("fakea", "1.0", "pbbfakea", []), "fakeb": pk("fakeb", "1.2", "pbbfakeb", ["fakea"])},
            "tool": {"pip": "0"}}), encoding="utf-8")
        (self.tmp / "packs.lock").write_text(
            f"# target: x\n# pack: fakea\npbbfakea==1.0 --hash=sha256:{sha(wa)}\npbbshared==1.0 --hash=sha256:{sha(ws)}\n"
            f"# pack: fakeb\npbbfakeb==1.2 --hash=sha256:{sha(wb)}\npbbshared==1.0 --hash=sha256:{sha(ws)}\n",
            encoding="utf-8")
        self.packs_dir = self.tmp / "packs"
        self.root = self.packs_dir / packs.interpreter_tag()
        for ctx in (mock.patch.object(packs, "MANIFEST_PATH", self.tmp / "packs.json"),
                    mock.patch.object(packs, "LOCK_PATH", self.tmp / "packs.lock"),
                    mock.patch.object(packs, "wheelhouse_dir", lambda: self.wh),
                    mock.patch.object(config, "PACKS_DIR", self.packs_dir),
                    mock.patch.object(packs, "install_supported", lambda: (True, None))):
            ctx.start()
            self.addCleanup(ctx.stop)
        packs._jobs.clear()
        self.addCleanup(self._unload)

    def _unload(self):
        packs.wait(60)
        for d in list(sys.path):
            if str(self.packs_dir) in d:
                sys.path.remove(d)
        for m in [m for m in sys.modules if m.startswith("pbbfake")]:
            del sys.modules[m]
        importlib.invalidate_caches()
        packs._jobs.clear()

    def install(self, pack, **kw):
        packs.install(pack, **{"source": "wheelhouse", "confirm": True, **kw})
        packs.wait(120)
        job = packs._jobs[pack]
        self.assertEqual(job["state"], "done", list(job["log"]))

    def st(self, pack):
        return {p["id"]: p for p in packs.status()["packs"]}[pack]


class DetectionTest(FakePacks):
    def test_missing_require_raises_424_payload(self):
        self.assertEqual(self.st("fakea")["status"], "missing")
        self.assertFalse(packs.available("fakea"))
        with self.assertRaises(packs.PackMissing) as cm:
            packs.require("fakea")
        e = cm.exception
        self.assertIsInstance(e, LookupError)
        self.assertEqual(e.status, 424)
        self.assertEqual(e.payload["error"], "pack_missing")
        self.assertEqual(e.payload["pack"], "fakea")
        self.assertEqual(e.payload["size_mb"], {"download": 0.1, "disk": 0.2})
        self.assertIn(" / ", e.payload["message"])

    def test_app_run_maps_pack_missing_to_424(self):
        sent = []
        h = object.__new__(app.Handler)
        h.command, h._send = "GET", lambda status, payload: sent.append((status, payload))

        def boom():
            packs.require("fakea")
        h._run(boom)
        self.assertEqual(sent[0][0], 424)
        self.assertEqual(sent[0][1]["pack"], "fakea")

    def test_unknown_pack_is_a_value_error(self):
        for fn in (packs.available, packs.require, lambda p: packs.install(p, confirm=True), lambda p: packs.remove(p, True)):
            with self.assertRaises(ValueError):
                fn("../evil")
        with self.assertRaises(ValueError):
            packs.available(None)

    def test_version_ranges(self):
        self.assertTrue(packs._in_range("2.5.4", ">=2.5,<3"))
        self.assertFalse(packs._in_range("3.0", ">=2.5,<3"))
        self.assertFalse(packs._in_range("0.14.9", ">=0.15,<0.16"))
        self.assertTrue(packs._in_range("0.15.0", ">=0.15,<0.16"))

    def test_wheelhouse_complete_and_status_shape(self):
        s = packs.status()
        self.assertTrue(s["wheelhouse"]["present"])
        self.assertTrue(s["wheelhouse"]["complete"])
        self.assertEqual(s["dir"], str(self.packs_dir))
        self.assertFalse(self.packs_dir.exists(), "status must not create PACKS_DIR")
        self.assertEqual([p["id"] for p in s["packs"]], ["fakea", "fakeb"])
        self.assertEqual(s["packs"][0]["sources"], ["wheelhouse"] + (["pypi"] if HAS_PIP else []))
        self.assertIsNone(s["packs"][0]["job"])

    def test_unsupported_interpreter_refuses(self):
        with mock.patch.object(packs, "install_supported", lambda: (False, "nope / nope")):
            with self.assertRaisesRegex(ValueError, "nope"):
                packs.install("fakea", confirm=True)
        self.assertFalse(self.packs_dir.exists())


class InstallTest(FakePacks):
    def test_refusals(self):
        with self.assertRaisesRegex(ValueError, "confirm"):
            packs.install("fakea", source="wheelhouse")
        with self.assertRaisesRegex(ValueError, "confirm"):
            packs.install("fakea", source="wheelhouse", confirm="yes")
        with self.assertRaisesRegex(ValueError, "confirm_host"):
            packs.install("fakea", source="pypi", confirm=True)
        with self.assertRaisesRegex(ValueError, "confirm_host"):
            packs.install("fakea", source="pypi", confirm=True, confirm_host="evil.example")
        with self.assertRaises(ValueError):
            packs.install("fakea", source="ftp", confirm=True)
        with self.assertRaisesRegex(ValueError, "confirm"):
            packs.remove("fakea")
        self.assertFalse(self.packs_dir.exists())

    @unittest.skipUnless(HAS_PIP, "pip not importable")
    def test_install_end_to_end_then_remove(self):
        self.install("fakea")
        s = self.st("fakea")
        self.assertEqual(s["status"], "installed")
        self.assertEqual(s["dists"][0]["installed"], "1.0")
        self.assertIsNotNone(s["disk_mb"])
        self.assertEqual(s["job"]["state"], "done")
        marker = json.loads((self.root / "fakea" / packs.MARKER).read_text(encoding="utf-8"))
        self.assertEqual(marker["dists"], {"pbbfakea": "1.0", "pbbshared": "1.0"})
        self.assertRegex(marker["lock_sha256"], r"^[0-9a-f]{64}$")
        packs.require("fakea")
        import pbbfakea
        self.assertEqual(pbbfakea.X, 1)
        self.assertIn(str(self.packs_dir), pbbfakea.__file__)
        self.assertEqual([p.name for p in self.root.iterdir() if p.name.startswith(".") and p.name != packs.LOCK_NAME],
                         [], "no temp/old leftovers")
        self.install("fakea")  # over an existing folder
        self.assertEqual(self.st("fakea")["status"], "installed")
        self.assertEqual(packs.remove("fakea", True), {"removed": True, "cleanup_pending": False})
        self.assertEqual(self.st("fakea")["status"], "missing")
        self.assertFalse((self.root / "fakea").exists())

    @unittest.skipUnless(HAS_PIP, "pip not importable")
    def test_dependency_order(self):
        with self.assertRaisesRegex(ValueError, "fakea"):
            packs.install("fakeb", confirm=True)
        self.install("fakea")
        self.install("fakeb")
        import pbbfakeb
        self.assertEqual(pbbfakeb.Y, 2)
        with self.assertRaisesRegex(ValueError, "fakeb"):
            packs.remove("fakea", True)
        packs.remove("fakeb", True)
        packs.remove("fakea", True)

    def test_hash_mismatch_refused(self):
        w = next(self.wh.glob("pbbfakea-*.whl"))
        w.write_bytes(w.read_bytes() + b"\0")
        self.assertFalse(packs.status()["wheelhouse"]["complete"])
        self.assertEqual(self.st("fakea")["sources"], ["pypi"] if HAS_PIP else [])
        with self.assertRaisesRegex(ValueError, "sha256"):
            packs.install("fakea", confirm=True)
        self.assertFalse(self.packs_dir.exists())

    def test_missing_wheel_refused(self):
        next(self.wh.glob("pbbfakea-*.whl")).unlink()
        with self.assertRaisesRegex(ValueError, "missing"):
            packs.install("fakea", confirm=True)

    @unittest.skipUnless(HAS_PIP, "pip not importable")
    def test_failed_import_check_leaves_nothing(self):
        bad = make_wheel(self.wh, "pbbfakea", "1.0", "raise RuntimeError('boom')\n")  # pip ok, import fails
        lock = (self.tmp / "packs.lock").read_text(encoding="utf-8")
        lock = re.sub(r"(pbbfakea==1.0 --hash=sha256:)[0-9a-f]+", lambda m: m.group(1) + sha(bad), lock)
        (self.tmp / "packs.lock").write_text(lock, encoding="utf-8")
        packs.install("fakea", confirm=True)
        packs.wait(120)
        job = packs._jobs["fakea"]
        self.assertEqual(job["state"], "error")
        self.assertIn("import check failed", job["error"])
        self.assertEqual(self.st("fakea")["status"], "error")
        self.assertFalse((self.root / "fakea").exists())

    @unittest.skipUnless(HAS_PIP, "pip not importable")
    def test_pending_removal_when_files_in_use(self):
        self.install("fakea")
        d = self.root / "fakea"
        real = os.replace

        def locked(src, dst):
            if ".trash-" in str(dst):
                raise PermissionError("in use")
            return real(src, dst)
        with mock.patch.object(packs.os, "replace", locked):
            self.assertEqual(packs.remove("fakea", True), {"removed": False, "pending_restart": True})
        self.assertTrue(d.exists())
        self.assertNotEqual(self.st("fakea")["status"], "installed")
        packs.activate()  # what the next worker start does
        self.assertFalse(d.exists())


class HardeningTest(FakePacks):
    def test_source_wheelhouse_is_inside_this_repo(self):
        self.assertEqual(packs.SOURCE_WHEELHOUSE.resolve(), (REPO / "apps" / "desktop" / "src-tauri" / "wheelhouse").resolve())

    def test_pypi_source_only_with_a_usable_pip(self):
        no_pip = mock.patch.object(packs.importlib.util, "find_spec", lambda n, *a: None if n == "pip" else importlib.util.find_spec(n, *a))
        with no_pip:
            self.assertEqual(self.st("fakea")["sources"], ["wheelhouse"])
            with self.assertRaisesRegex(ValueError, "pip"):
                packs.install("fakea", source="pypi", confirm=True, confirm_host="pypi.org")
            # a lone, lock-hashed pip wheel in the wheelhouse folder counts (wheelhouse incomplete, pip available)
            lone = self.tmp / "lone"
            lone.mkdir()
            pipw = lone / "pip-26.3-py3-none-any.whl"
            pipw.write_bytes(b"not really pip")
            (self.tmp / "packs.lock").write_text((self.tmp / "packs.lock").read_text(encoding="utf-8") +
                                                 f"# tool: pip\npip==26.3 --hash=sha256:{sha(pipw)}\n", encoding="utf-8")
            with mock.patch.object(packs, "wheelhouse_dir", lambda: lone):
                s = packs.status()
                self.assertFalse(s["wheelhouse"]["complete"])
                self.assertEqual(s["packs"][0]["sources"], ["pypi"])
                pipw.write_bytes(b"tampered")
                self.assertEqual(packs.status()["packs"][0]["sources"], [])

    def test_in_range_forms_and_fail_closed(self):
        r = packs._in_range
        self.assertTrue(r("1.5.2", "~=1.5"))
        self.assertFalse(r("2.0", "~=1.5"))
        self.assertFalse(r("1.4", "~=1.5"))
        self.assertTrue(r("1.5.9", "~=1.5.2"))
        self.assertFalse(r("1.6.0", "~=1.5.2"))
        self.assertTrue(r("2.1", "!=2.0,>=1"))
        self.assertFalse(r("2.0", "!=2.0"))
        self.assertTrue(r("1.9", "==1.*"))
        self.assertFalse(r("2.0", "==1.*"))
        self.assertTrue(r("3", ""))
        for bad in (">=", "~1.2", "=>1.0", ">=abc", "===1.0", ">=1.0 <2"):
            self.assertFalse(r("1.5", bad), bad)

    @unittest.skipUnless(HAS_PIP, "pip not importable")
    def test_broken_when_dist_info_does_not_match_marker(self):
        self.install("fakea")
        self.assertEqual(self.st("fakea")["status"], "installed")
        mk = self.root / "fakea" / packs.MARKER
        data = json.loads(mk.read_text(encoding="utf-8"))
        data["dists"]["pbbfakea"] = "9.9"
        before = mk.stat().st_mtime_ns
        mk.write_text(json.dumps(data), encoding="utf-8")
        # packs caches the integrity check by the marker's mtime_ns; a rewrite in the same timer tick (coarse on
        # Windows CI runners) keeps it, so move it forward explicitly — a real edit comes later than the install.
        os.utime(mk, ns=(before + 10**9, before + 10**9))
        self.assertEqual(self.st("fakea")["status"], "broken")
        self.assertFalse(packs.available("fakea"))

    @unittest.skipUnless(HAS_PIP, "pip not importable")
    def test_shared_dist_drift_shows_outdated(self):
        self.install("fakea")
        real = importlib.metadata.version
        with mock.patch.object(packs.importlib.metadata, "version", lambda n: "0.9" if n == "pbbshared" else real(n)):
            self.assertEqual(self.st("fakea")["status"], "outdated")
        self.assertEqual(self.st("fakea")["status"], "installed")

    @unittest.skipUnless(HAS_PIP, "pip not importable")
    def test_rollback_restores_the_previous_pack(self):
        self.install("fakea")
        before = sorted(p.name for p in (self.root / "fakea").iterdir())
        real = os.replace

        def flaky(src, dst):
            if ".tmp-" in str(src) and str(dst).endswith("fakea"):
                raise PermissionError("disk full")
            return real(src, dst)
        with mock.patch.object(packs.os, "replace", flaky):
            packs.install("fakea", confirm=True)
            packs.wait(120)
        job = packs._jobs["fakea"]
        self.assertEqual(job["state"], "error", list(job["log"]))
        self.assertEqual(sorted(p.name for p in (self.root / "fakea").iterdir()), before)
        self.assertEqual(self.st("fakea")["status"], "installed")
        self.assertEqual([p.name for p in self.root.iterdir() if p.name.startswith(".") and p.name != packs.LOCK_NAME], [])

    def test_leftovers_are_cleaned_and_an_orphaned_old_folder_is_restored(self):
        self.root.mkdir(parents=True)
        (self.root / ".fakea.tmp-deadbeef").mkdir()
        (self.root / ".fakea.tmp-deadbeef" / "x").write_text("x")
        (self.root / ".fakeb.old-cafe0000").mkdir()
        (self.root / ".fakeb.old-cafe0000" / packs.MARKER).write_text("{}")
        (self.root / ".fakea.old-feed0000").mkdir()
        (self.root / "fakea").mkdir()
        packs.activate()
        self.assertEqual(sorted(p.name for p in self.root.iterdir() if p.name != packs.LOCK_NAME), ["fakea", "fakeb"])

    def test_cross_process_lock(self):
        lockf = packs._acquire(self.root)
        try:
            code = (f"import sys; sys.path[:0] = [{str(SRC)!r}, {str(HERE)!r}]; import _isolation; from personalbb_worker import packs; "
                    f"from pathlib import Path; "
                    f"\ntry:\n packs._acquire(Path({str(self.root)!r}))\n print('GOT')\nexcept ValueError as e:\n print('BUSY', e)\n")
            r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                               env={**os.environ, "PYTHONPATH": os.pathsep.join([str(SRC), str(HERE)])})
            self.assertIn("BUSY", r.stdout, r.stdout + r.stderr)
            self.assertIn("another PersonalBB window", r.stdout)
            with self.assertRaisesRegex(ValueError, "another PersonalBB window"),                     mock.patch.object(packs, "_pip_cmd", lambda wh, lk: [sys.executable]):
                packs.install("fakea", confirm=True)
            with self.assertRaisesRegex(ValueError, "another PersonalBB window"):
                self.root.joinpath("fakea").mkdir()
                packs.remove("fakea", True)
        finally:
            packs._release(lockf)
        packs._release(packs._acquire(self.root))  # free again

    def test_pip_timeout_kills_and_marks_error(self):
        slow = [sys.executable, "-c", "import time; time.sleep(60)"]
        with mock.patch.object(packs, "_pip_cmd", lambda wh, lk: slow), mock.patch.object(packs, "PIP_TIMEOUT", 1):
            packs.install("fakea", confirm=True)
            packs.wait(30)
        job = packs._jobs["fakea"]
        self.assertEqual(job["state"], "error")
        self.assertIn("timed out", job["error"])
        self.assertFalse(packs._thread.is_alive())

    def test_children_get_a_scrubbed_environment(self):
        with mock.patch.dict(os.environ, {"BRAPI_TOKEN": "secret", "PYTHONPATH": "x", "PERSONALBB_STATE_DIR": "y",
                                          "TEMP": "t", "MPLCONFIGDIR": "m"}):
            env = packs._child_env(MPLCONFIGDIR="z")
        self.assertNotIn("BRAPI_TOKEN", env)
        self.assertNotIn("PYTHONPATH", env)
        self.assertNotIn("PERSONALBB_STATE_DIR", env)
        self.assertEqual(env["MPLCONFIGDIR"], "z")
        self.assertTrue(all(k.upper() in packs._ENV_KEEP for k in env))

    def test_children_keep_the_windows_system_drive(self):
        # without SYSTEMDRIVE Windows writes its shell cache to a literal "%SystemDrive%\ProgramData" folder in the
        # child's cwd (seen as a stray dir at the repo root, and in the installed app's folder for real pip runs)
        with mock.patch.dict(os.environ, {"SYSTEMDRIVE": "C:", "SYSTEMROOT": r"C:\Windows"}):
            env = packs._child_env()
        self.assertEqual(env.get("SYSTEMDRIVE"), "C:")
        self.assertEqual(env.get("SYSTEMROOT"), r"C:\Windows")
        if os.name == "nt":
            self.assertEqual(packs._popen_kw(), {"creationflags": subprocess.CREATE_NO_WINDOW})

    def test_fallback_pip_runs_isolated(self):
        with mock.patch.object(packs.importlib.util, "find_spec", lambda n, *a: object() if n == "pip" else None):
            cmd = packs._pip_cmd(self.wh, packs.lock())
        self.assertEqual(cmd, [sys.executable, "-I", "-m", "pip"])

    @unittest.skipUnless(HAS_PIP, "pip not importable")
    def test_pip_itself_rejects_a_wheel_changed_after_the_precheck(self):
        w = next(self.wh.glob("pbbfakea-*.whl"))
        w.write_bytes(w.read_bytes() + b"\0")
        with mock.patch.object(packs, "_wheels_ok", lambda wh, e: (True, None)):  # skip our own check: pip must refuse
            packs.install("fakea", confirm=True)
            packs.wait(120)
        job = packs._jobs["fakea"]
        self.assertEqual(job["state"], "error")
        self.assertIn("pip exited", job["error"])
        self.assertIn("HASH", "\n".join(job["log"]).upper())
        self.assertFalse((self.root / "fakea").exists())

    def test_real_pip_wheel_runs_through_the_zip_invocation(self):
        lk = packs.parse_lock((REPO / "sidecar" / "packs" / "packs.lock").read_text(encoding="utf-8"))
        n, v, h = lk["pip"][0]
        spike = Path(os.environ.get("LOCALAPPDATA", "")) / "PersonalBB-Dev" / "spike-ob01" / "wheels"
        for d in (packs.SOURCE_WHEELHOUSE, spike):
            w = packs._find_wheel(d, n, v) if d.is_dir() else None
            if w is not None and sha(w) == h:
                break
        else:
            self.skipTest("no lock-hashed pip wheel available")
        cmd = packs._pip_cmd(w.parent, lk)
        self.assertEqual(cmd[1:2], ["-I"])
        self.assertTrue(cmd[2].endswith(os.sep + "pip"))
        r = subprocess.run(cmd + ["--version"], capture_output=True, text=True, env=packs._child_env(), timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f"pip {v}", r.stdout)


class SupportTest(unittest.TestCase):
    def test_other_interpreter_tag_is_unsupported_with_reason(self):
        with mock.patch.object(packs, "interpreter_tag", lambda: "cp399-win_amd64"):
            ok, reason = packs.install_supported()
        self.assertFalse(ok)
        self.assertIn("cp313-win_amd64", reason)
        self.assertIn(" / ", reason)


class GuardTest(unittest.TestCase):
    def run_config(self, local: Path, **env) -> subprocess.CompletedProcess:
        e = {k: v for k, v in os.environ.items() if not k.upper().startswith("PERSONALBB_")}
        e.update(LOCALAPPDATA=str(local), PYTHONPATH=str(SRC), PYTHONDONTWRITEBYTECODE="1", PERSONALBB_PROFILE="test",
                 PERSONALBB_STATE_DIR=str(local / "PersonalBB-Dev" / "s"), PERSONALBB_DATA_DIR=str(local / "PersonalBB-Dev" / "d"))
        e.update(env)
        return subprocess.run([sys.executable, "-c", f"import sys; sys.path.insert(0, {str(SRC)!r}); "
                               "from personalbb_worker import config; print('PACKS=' + str(config.PACKS_DIR))"],
                              env=e, capture_output=True, text=True)

    def test_packs_dir_inside_real_root_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            local = Path(tmp)
            (local / "PersonalBB").mkdir()
            for bad in (local / "PersonalBB" / "packs", local / "PersonalBB"):
                r = self.run_config(local, PERSONALBB_PACKS_DIR=str(bad))
                self.assertNotEqual(r.returncode, 0, bad)
                self.assertIn("PERSONALBB_PACKS_DIR", r.stderr)
            self.assertFalse((local / "PersonalBB" / "packs").exists())
            ok = self.run_config(local, PERSONALBB_PACKS_DIR=str(local / "PersonalBB-Dev" / "packs-x"))
            self.assertEqual(ok.returncode, 0, ok.stderr)

    def test_default_with_profile_is_the_dev_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = self.run_config(Path(tmp))
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout.strip(), "PACKS=" + str(Path(tmp) / "PersonalBB-Dev" / "packs"))
            self.assertFalse((Path(tmp) / "PersonalBB-Dev" / "packs").exists(), "not created at import")

    def test_default_without_profile_is_the_app_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = self.run_config(Path(tmp), PERSONALBB_PROFILE="", PERSONALBB_STATE_DIR=str(Path(tmp) / "x" / "s"),
                                PERSONALBB_DATA_DIR=str(Path(tmp) / "x" / "d"))
            self.assertEqual(r.stdout.strip(), "PACKS=" + str(Path(tmp) / "PersonalBB" / "packs"))

    def test_this_suite_uses_a_throwaway_packs_dir(self):
        self.assertFalse(config.inside_real_root(config.PACKS_DIR))


class RealLockTest(unittest.TestCase):
    def test_manifest_pack_contracts(self):
        man = packs.manifest()
        expected = {
            "schema": ("pydantic", []),
            "analysis": ("numpy", []),
            "plots": ("matplotlib", ["analysis"]),
            "realtime": ("MetaTrader5", ["analysis"]),
            "bigdata": ("duckdb", []),
            "pricing": ("QuantLib", []),
            "pdf": ("pdfplumber", []),
            "optim": ("cvxpy", ["analysis"]),
            "panel": ("linearmodels", ["analysis"]),
            "pbquant": ("jupyterlab", ["analysis"]),
        }
        self.assertEqual(set(man["packs"]), set(expected))
        order = packs._order(man)
        for pid, (import_name, requires) in expected.items():
            with self.subTest(pack=pid):
                p = man["packs"][pid]
                self.assertEqual(p["requires"], requires)
                for req in requires:
                    self.assertLess(order.index(req), order.index(pid))
                self.assertIn(import_name, p["imports"])
                pins = {_n(d["name"]): d["version"] for d in p["dists"]}
                for name, spec in p["imports"].items():
                    self.assertTrue(packs._in_range(pins[_n(name)], spec), (name, spec))
                for label in ("title", "enables"):
                    self.assertEqual(len(p[label]), 2)
                    self.assertTrue(all(isinstance(value, str) and value.strip() for value in p[label]))
                self.assertTrue(all(d["license"] for d in p["dists"]))
                self.assertGreater(p["size_mb"]["download"], 0)
                self.assertGreaterEqual(p["size_mb"]["disk"], p["size_mb"]["download"])

    def test_lock_matches_manifest(self):
        man = json.loads((REPO / "sidecar" / "packs" / "packs.json").read_text(encoding="utf-8"))
        text = (REPO / "sidecar" / "packs" / "packs.lock").read_text(encoding="utf-8")
        lk = packs.parse_lock(text)
        self.assertEqual(set(lk), {*man["packs"], "pip"})
        shared = {}
        for pid, p in man["packs"].items():
            want = sorted((_n(d["name"]), d["version"]) for d in p["dists"])
            got = sorted((_n(n), v) for n, v, _ in lk[pid])
            self.assertEqual(got, want, pid)
            self.assertEqual(len({_n(n) for n, _, _ in lk[pid]}), len(lk[pid]), f"{pid}: a dist appears twice")
            section = text.split(f"# pack: {pid}\n")[1].split("\n# ")[0]
            for line in re.findall(r"^[A-Za-z0-9._-]+==\S+.*$", section, re.M):
                self.assertEqual(line.count("--hash=sha256:"), 1, line)
            inherited = {_n(n) for req in p["requires"] for n, _, _ in lk[req]}
            self.assertFalse(inherited.intersection(n for n, _ in got), pid)
            for n, v, h in lk[pid]:
                self.assertEqual(shared.setdefault(_n(n), (v, h)), (v, h), f"{pid}: {n} differs across packs")
        self.assertEqual(lk["pip"][0][:2], ("pip", man["tool"]["pip"]))
        self.assertIn("typing-extensions", {_n(n) for n, _, _ in lk["schema"]})
        self.assertIn("typing-extensions", {_n(n) for n, _, _ in lk["analysis"]})

    def test_dependency_closure_of_the_wheels(self):
        """Every (non-extra) Requires-Dist of every locked wheel is satisfied by the pack itself or a pack it requires,
        because pip runs with --no-deps."""
        spike = Path(os.environ.get("LOCALAPPDATA", "")) / "PersonalBB-Dev" / "spike-ob01" / "wheels"
        lk = packs.parse_lock((REPO / "sidecar" / "packs" / "packs.lock").read_text(encoding="utf-8"))
        man = json.loads((REPO / "sidecar" / "packs" / "packs.json").read_text(encoding="utf-8"))
        checked = 0
        for wh in (packs.SOURCE_WHEELHOUSE, spike):
            if not wh.is_dir():
                continue
            for pid, p in man["packs"].items():
                have = {_n(n): v for q in [*p["requires"], pid] for n, v, _ in lk[q]}
                for n, v, h in lk[pid]:
                    w = packs._find_wheel(wh, n, v)
                    if w is None:
                        continue
                    with zipfile.ZipFile(w) as z:
                        meta = z.read(next(m for m in z.namelist() if m.endswith(".dist-info/METADATA"))).decode("utf-8")
                    for line in re.findall(r"^Requires-Dist: (.+)$", meta, re.M):
                        name, spec, marker = parse_requirement(line)
                        if marker and not eval_marker(marker):
                            continue
                        self.assertIn(_n(name), have, f"{pid}: {w.name} requires {line}, not in the pack or its required packs")
                        self.assertTrue(packs._in_range(have[_n(name)], spec), f"{pid}: {w.name} requires {line}, lock has {have[_n(name)]}")
                        checked += 1
        if not checked:
            self.skipTest("no wheelhouse with the locked wheels here")
        self.assertGreater(checked, 5)

    def test_marker_evaluator(self):
        self.assertTrue(eval_marker("sys_platform == 'win32'"))
        self.assertFalse(eval_marker("sys_platform != 'win32' or python_version < '3.9'"))
        self.assertTrue(eval_marker("(python_version >= '3.10' and platform_system == \"Windows\")"))
        self.assertFalse(eval_marker("extra == 'test'"))
        self.assertTrue(eval_marker("os_name == 'nt' and python_full_version >= '3.13.0'"))
        self.assertEqual(parse_requirement("numpy (>=1.23,<3) ; python_version >= '3.9'"), ("numpy", ">=1.23,<3", "python_version >= '3.9'"))
        self.assertEqual(parse_requirement("tzdata>=2023.1; sys_platform == 'win32'"), ("tzdata", ">=2023.1", "sys_platform == 'win32'"))

    def test_routes(self):
        self.assertEqual([r for r, _ in packs.ROUTES_GET], [r"^/api/packs$"])
        self.assertEqual([r for r, _ in packs.ROUTES_POST], [r"^/api/packs/install$", r"^/api/packs/remove$"])

    def test_routes_validate(self):
        with self.assertRaises(ValueError):
            packs.h_install({"pack": "analysis"})  # no confirm
        with self.assertRaises(ValueError):
            packs.h_remove({"pack": "nope", "confirm": True})


if __name__ == "__main__":
    unittest.main()
