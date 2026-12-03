"""Dev/test isolation (finding A01, task C01): a dev/test profile never reaches the user's real %LOCALAPPDATA%\\PersonalBB,
scripts/dev.ps1 slots never use the installed app's ports, and two checkouts with the same folder name get separate
state. Every subprocess runs with an explicit environment whose LOCALAPPDATA is a temp dir holding a FAKE PersonalBB
folder, so the real one is never even named.
"""

import _isolation  # noqa: F401  (must precede personalbb_worker imports)

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from personalbb_worker import app, config

import _subproc

HERE = Path(__file__).resolve().parent
SRC = HERE.parent / "src"
REPO = HERE.parents[1]
DEV_PS1 = REPO / "scripts" / "dev.ps1"
SANDBOX = REPO / "scripts" / "pbb_sandbox.py"
POWERSHELL = shutil.which("powershell") if os.name == "nt" else None

# Imports the worker the way the app does (config first, then the sqlite store), and reports where it would write.
PROBE = "from personalbb_worker import config, store; print('STATE=' + str(config.STATE_DIR)); " \
        "print('DATA=' + str(config.DATA_DIR))"


def clean_env(local: Path, **extra: str) -> dict[str, str]:
    """This process's environment without any PERSONALBB_* variable, LOCALAPPDATA pointed at `local`."""
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("PERSONALBB_")}
    env.update(LOCALAPPDATA=str(local), PYTHONPATH=str(SRC), PYTHONDONTWRITEBYTECODE="1", PERSONALBB_VAULT="0",
               PERSONALBB_USER_ENV="0")
    env.update(extra)
    return env


def files_under(root: Path) -> list[Path]:
    return sorted(p for p in root.rglob("*")) if root.exists() else []


def windows_aliases(p: Path) -> list[str]:
    """Other spellings Windows accepts for the local absolute path `p`: extended-length and device prefixes (what
    Rust's std::fs::canonicalize emits) and loopback admin shares, plain and extended."""
    s = str(p)
    drive, rest = s[0], s[3:]
    out = ["\\\\?\\" + s, "\\\\.\\" + s, f"\\\\localhost\\{drive}$\\{rest}", f"\\\\127.0.0.1\\{drive.lower()}$\\{rest}",
           f"\\\\?\\UNC\\localhost\\{drive}$\\{rest}", f"\\\\?\\unc\\LOCALHOST\\{drive}$\\{rest}".upper(),
           "\\\\?\\GLOBALROOT\\??\\" + s, "\\\\.\\GLOBALROOT\\??\\" + s]
    guid = volume_guid(s[:3])  # \\?\Volume{GUID}\ of the drive: a device path whose prefix must NOT be stripped
    if guid:
        out += [guid + rest, "\\\\.\\" + guid[4:] + rest]
    return out


def volume_guid(drive_root: str) -> str | None:
    if os.name != "nt":
        return None
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(64)
        if ctypes.windll.kernel32.GetVolumeNameForVolumeMountPointW(ctypes.c_wchar_p(drive_root), buf, 64):
            return buf.value if buf.value.startswith("\\\\?\\Volume{") and buf.value.endswith("\\") else None
    except (OSError, AttributeError):
        pass
    return None


class InsideRealRootTest(unittest.TestCase):
    def test_compares_path_parts_not_string_prefixes(self):
        with tempfile.TemporaryDirectory() as tmp:
            real = Path(tmp) / "PersonalBB"
            self.assertTrue(config.inside_real_root(real, real))
            self.assertTrue(config.inside_real_root(real / "state", real))
            self.assertTrue(config.inside_real_root(real / "state" / "x" / "..", real))
            self.assertTrue(config.inside_real_root(Path(tmp) / "PersonalBB-Dev" / ".." / "PersonalBB" / "data", real))
            self.assertFalse(config.inside_real_root(Path(tmp) / "PersonalBB-Dev", real))
            self.assertFalse(config.inside_real_root(Path(tmp) / "PersonalBB-Dev" / "state" / "x", real))
            self.assertFalse(config.inside_real_root(Path(tmp) / "PersonalBBX" / "state", real))
            self.assertFalse(config.inside_real_root(Path(tmp), real))
            if os.name == "nt":
                self.assertTrue(config.inside_real_root(Path(str(real / "State").upper()), real))
                for alias in windows_aliases(real / "state" / "sub"):
                    self.assertTrue(config.inside_real_root(Path(alias), real), alias)
                for alias in windows_aliases(Path(tmp) / "PersonalBB-Dev" / "state"):
                    self.assertFalse(config.inside_real_root(Path(alias), real), alias)

    def test_identity_check_sees_an_existing_real_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            real = Path(tmp) / "PersonalBB"
            self.assertFalse(config._same_folder_as_ancestor(real / "state", real))  # no real folder yet: no claim
            real.mkdir()
            self.assertTrue(config._same_folder_as_ancestor(real / "state" / "sub", real))
            self.assertTrue(config._same_folder_as_ancestor(real, real))
            self.assertFalse(config._same_folder_as_ancestor(Path(tmp) / "PersonalBB-Dev" / "state", real))
            if os.name == "nt":
                for alias in windows_aliases(real / "state" / "sub"):
                    self.assertTrue(config._same_folder_as_ancestor(Path(alias), real), alias)
            self.assertEqual(sorted(real.iterdir()), [])  # the check only stats, it never creates anything

    @unittest.skipUnless(os.name == "nt", "Windows device paths")
    def test_device_prefix_is_kept_unless_a_drive_or_unc_follows(self):
        self.assertEqual(config._plain("\\\\?\\C:\\x\\y"), "C:\\x\\y")
        self.assertEqual(config._plain("\\\\.\\c:"), "c:")
        self.assertEqual(config._plain("\\\\?\\UNC\\srv\\share\\x"), "\\\\srv\\share\\x")
        for dev in ("\\\\?\\Volume{00000000-0000-0000-0000-000000000000}\\x", "\\\\?\\GLOBALROOT\\??\\C:\\x",
                    "\\\\.\\PhysicalDrive0", "\\\\?\\CC:\\x"):
            self.assertEqual(config._plain(dev), dev)

    @unittest.skipUnless(os.name == "nt", "Windows device paths")
    def test_unmappable_device_path_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            real = Path(tmp) / "PersonalBB"
            odd = Path("\\\\?\\Volume{00000000-0000-0000-0000-000000000000}\\PersonalBB-Dev\\state")
            self.assertTrue(config.unresolved_device_path(odd))
            self.assertTrue(config.inside_real_root(odd, real))
            for ok in windows_aliases(Path(tmp) / "PersonalBB-Dev" / "state"):
                self.assertFalse(config.unresolved_device_path(Path(ok)), ok)

    def test_this_test_process_runs_the_test_profile(self):
        self.assertEqual(config.PROFILE, "test")
        self.assertFalse(config.inside_real_root(config.STATE_DIR))
        self.assertFalse(config.inside_real_root(config.DATA_DIR))


class ProfileGuardTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pbb_deviso_"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.local = self.tmp / "Local"
        self.real = self.local / "PersonalBB"  # the fake "real" folder: exists, empty
        self.real.mkdir(parents=True)
        self.dev = self.local / "PersonalBB-Dev"

    def run_probe(self, **env: str) -> subprocess.CompletedProcess:
        # sidecar/src goes on the child's sys.path by _subproc: the bundled Python ignores PYTHONPATH. The probe's own
        # environment is exactly clean_env(...) (no PERSONALBB_* from this process) plus SYSTEMROOT / SYSTEMDRIVE.
        return _subproc.run_python(PROBE, cwd=self.tmp, env=clean_env(self.local, **env))

    def run_probes(self, envs: list[dict]) -> list[subprocess.CompletedProcess]:
        """run_probe for each env, a few child interpreters at a time. They are independent (a refused one creates
        nothing, an accepted one only does mkdir(exist_ok=True) in the sibling folder); results in the order of envs."""
        with ThreadPoolExecutor(max_workers=4) as pool:
            return list(pool.map(lambda env: self.run_probe(**env), envs))

    def assert_refused(self, out: subprocess.CompletedProcess):
        self.assertNotEqual(out.returncode, 0, out.stdout)
        self.assertIn("profile refused", out.stderr)
        self.assertNotIn("STATE=", out.stdout)
        # Nothing was created in the (fake) real folder: no state/data dir, no sqlite file, no WAL.
        self.assertEqual(files_under(self.real), [])

    def test_dev_profile_with_default_dirs_is_refused_before_mkdir(self):
        self.assert_refused(self.run_probe(PERSONALBB_PROFILE="dev"))

    def test_test_profile_with_default_dirs_is_refused(self):
        self.assert_refused(self.run_probe(PERSONALBB_PROFILE="test"))

    def test_profile_value_is_case_insensitive(self):
        self.assert_refused(self.run_probe(PERSONALBB_PROFILE=" Dev "))

    def test_state_dir_inside_the_real_folder_is_refused(self):
        self.assert_refused(self.run_probe(PERSONALBB_PROFILE="test",
                                           PERSONALBB_STATE_DIR=str(self.real / "state" / "sub"),
                                           PERSONALBB_DATA_DIR=str(self.dev / "data" / "x")))

    def test_data_dir_inside_the_real_folder_is_refused(self):
        # The old dev.ps1 left DATA_DIR unset, i.e. the real data folder.
        self.assert_refused(self.run_probe(PERSONALBB_PROFILE="dev",
                                           PERSONALBB_STATE_DIR=str(self.dev / "state" / "x"),
                                           PERSONALBB_DATA_DIR=str(self.real / "data")))

    def test_dotdot_and_case_tricks_are_refused(self):
        sneaky = self.dev / ".." / "PersonalBB" / "state"
        if os.name == "nt":
            sneaky = Path(str(self.dev).upper()) / ".." / "PERSONALBB" / "STATE"
        self.assert_refused(self.run_probe(PERSONALBB_PROFILE="dev", PERSONALBB_STATE_DIR=str(sneaky),
                                           PERSONALBB_DATA_DIR=str(self.dev / "data" / "x")))
        if os.name == "nt":
            # Extended-length (\\?\C:\...), device (\\.\C:\...) and loopback admin-share (\\localhost\C$\...) spellings
            # of a folder inside the real one: refused before mkdir, for both variables.
            # The real folder exists here (setUp): also the exact state folder itself, where SQLite would open.
            dev_data, dev_state = str(self.dev / "data" / "x"), str(self.dev / "state" / "x")
            cases = [({"state": a}, dict(PERSONALBB_PROFILE="dev", PERSONALBB_STATE_DIR=a, PERSONALBB_DATA_DIR=dev_data))
                     for a in windows_aliases(self.real / "state" / "sub")]
            cases += [({"data": a}, dict(PERSONALBB_PROFILE="test", PERSONALBB_STATE_DIR=dev_state, PERSONALBB_DATA_DIR=a))
                      for a in windows_aliases(self.real / "data")]
            cases += [({"state_root": a}, dict(PERSONALBB_PROFILE="dev", PERSONALBB_STATE_DIR=a,
                                               PERSONALBB_DATA_DIR=dev_data))
                      for a in windows_aliases(self.real / "state")]
            for (label, _), out in zip(cases, self.run_probes([env for _, env in cases])):
                with self.subTest(**label):
                    self.assert_refused(out)

    @unittest.skipUnless(os.name == "nt", "Windows device paths")
    def test_unmappable_device_path_is_refused(self):
        odd = "\\\\?\\Volume{00000000-0000-0000-0000-000000000000}\\PersonalBB-Dev\\state"
        out = self.run_probe(PERSONALBB_PROFILE="dev", PERSONALBB_STATE_DIR=odd,
                             PERSONALBB_DATA_DIR=str(self.dev / "data" / "x"))
        self.assert_refused(out)
        self.assertIn("cannot be told apart from", out.stderr)

    @unittest.skipUnless(os.name == "nt", "Windows device paths")
    def test_device_spellings_of_the_sibling_folder_are_accepted(self):
        # Admin-share spellings are left out: creating a folder through C$ needs elevation, whatever the guard says.
        aliases = [a for a in windows_aliases(self.dev / "state" / "y") if "$\\" not in a]
        outs = self.run_probes([dict(PERSONALBB_PROFILE="dev", PERSONALBB_STATE_DIR=a,
                                     PERSONALBB_DATA_DIR=str(self.dev / "data" / "x")) for a in aliases])
        for alias, out in zip(aliases, outs):
            with self.subTest(alias=alias):
                self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(files_under(self.real), [])

    def test_dev_dirs_in_the_sibling_folder_are_accepted(self):
        state, data = self.dev / "state" / "x", self.dev / "data" / "shared"
        out = self.run_probe(PERSONALBB_PROFILE="dev", PERSONALBB_STATE_DIR=str(state), PERSONALBB_DATA_DIR=str(data))
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn(f"STATE={state}", out.stdout)
        self.assertTrue(state.is_dir() and data.is_dir())
        self.assertEqual(files_under(self.real), [])

    def test_installed_app_profile_unset_behaves_as_before(self):
        out = self.run_probe()
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn(f"STATE={self.real / 'state'}", out.stdout)
        self.assertTrue((self.real / "state").is_dir() and (self.real / "data").is_dir())

    def test_sandbox_runs_with_the_test_profile_outside_the_real_folder(self):
        code = "import os; from personalbb_worker import config; print('PROFILE=' + os.environ['PERSONALBB_PROFILE']); " \
               "print('INSIDE=' + str(config.inside_real_root(config.STATE_DIR) or config.inside_real_root(config.DATA_DIR)))"
        out = subprocess.run([sys.executable, str(SANDBOX), "-c", code], cwd=self.tmp,
                             env=_subproc.child_env(clean_env(self.local)), capture_output=True, text=True, timeout=120)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("PROFILE=test", out.stdout)
        self.assertIn("INSIDE=False", out.stdout)
        self.assertEqual(files_under(self.real), [])


class AllowedOriginsTest(unittest.TestCase):
    def test_slot_and_agent_ports_loopback_only(self):
        for p in (*range(1420, 1426), 1431, 1432, *range(1440, 1460)):
            for h in ("127.0.0.1", "localhost"):
                self.assertIn(f"http://{h}:{p}", app.ALLOWED_ORIGINS)
        for bad in ("http://127.0.0.1:1426", "http://127.0.0.1:1460", "http://0.0.0.0:1431", "http://evil.example:1431",
                    "https://127.0.0.1:1431"):
            self.assertNotIn(bad, app.ALLOWED_ORIGINS)


@unittest.skipUnless(POWERSHELL, "scripts/dev.ps1 needs Windows PowerShell")
class DevScriptTest(unittest.TestCase):
    """dev.ps1 -Mode env for two fake checkouts that share the folder name `repo`."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pbb_devps1_"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.local = self.tmp / "Local"
        self.local.mkdir()
        self.checkouts = []
        for name in ("a", "b"):
            co = self.tmp / name / "repo"
            (co / "scripts").mkdir(parents=True)
            shutil.copy2(DEV_PS1, co / "scripts" / "dev.ps1")
            self.checkouts.append(co)

    def env_mode(self, checkout: Path, slot: int) -> dict[str, str]:
        out = subprocess.run([POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                              str(checkout / "scripts" / "dev.ps1"), "env", "-Slot", str(slot)],
                             cwd=self.tmp, env=clean_env(self.local), capture_output=True, text=True, timeout=120)
        self.assertEqual(out.returncode, 0, out.stderr)
        return dict(line.split("=", 1) for line in out.stdout.splitlines() if "=" in line)

    def test_slots_ports_dirs_and_same_named_checkouts(self):
        dev = self.local / "PersonalBB-Dev"
        seen_state = set()
        for slot, (ui, worker) in ((1, (1431, 18111)), (2, (1432, 18112))):
            for co in self.checkouts:
                got = self.env_mode(co, slot)
                self.assertEqual(got["PERSONALBB_PROFILE"], "dev")
                self.assertEqual((int(got["PERSONALBB_UI_PORT"]), int(got["PERSONALBB_PORT"])), (ui, worker))
                self.assertNotIn(got["PERSONALBB_UI_PORT"], ("1420", "18100"))
                self.assertNotIn(got["PERSONALBB_PORT"], ("1420", "18100"))
                self.assertEqual(got["PERSONALBB_WORKER_URL"], f"http://127.0.0.1:{worker}")
                self.assertEqual(got["TAURI_DEV_URL"], f"http://127.0.0.1:{ui}")
                # dev.ps1 hashes the full path as PowerShell resolves it (GetFullPath of $PSScriptRoot), which can be
                # spelled differently from the temp path Python holds (CI runners: 8.3 short names, symlinked temp):
                # take the REPO it reports, check it is this checkout, and hash that.
                self.assertTrue(os.path.samefile(got["REPO"], co), (got["REPO"], co))
                digest = hashlib.sha256(got["REPO"].rstrip("\\/").lower().encode("utf-8")).hexdigest()[:8]
                self.assertEqual(got["WORKTREE_ID"], f"repo-{digest}")
                state = Path(got["PERSONALBB_STATE_DIR"])
                self.assertEqual(state, dev / "state" / f"repo-{digest}-slot{slot}")
                self.assertEqual(Path(got["PERSONALBB_DATA_DIR"]), dev / "data" / "shared")
                self.assertEqual(Path(got["PERSONALBB_VITE_CACHE_DIR"]), dev / "slots" / str(slot) / "vite")
                for d in (state, Path(got["PERSONALBB_DATA_DIR"])):
                    self.assertFalse(config.inside_real_root(d, self.local / "PersonalBB"))
                seen_state.add(state)
        self.assertEqual(len(seen_state), 4, "two checkouts named `repo` x two slots must give four state dirs")
        self.assertEqual(files_under(self.local), [], "env mode must not create anything")


if __name__ == "__main__":
    unittest.main()
