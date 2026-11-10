r'''Run the unit-test suite WITH packs installed (stdlib only; any Python starts it, it re-runs itself under a private copy of the installer's embedded Python 3.13):

    apps\desktop\src-tauri\python\python.exe -I scripts\test_with_packs.py [--ensure analysis,plots,schema] [unittest args]

Sets PERSONALBB_TEST_PACKS_DIR (default %LOCALAPPDATA%\PersonalBB-Dev\packs-tests; refused inside the real
%LOCALAPPDATA%\PersonalBB; CI sets its own), which sidecar/tests/_isolation.py uses as PERSONALBB_PACKS_DIR. A pack
named by --ensure that is not available there is installed from the wheelhouse (PERSONALBB_WHEELHOUSE or the source
checkout's apps/desktop/src-tauri/wheelhouse) through packs.install: this is a dev tool, the person running it is the
confirmation. Then runs `unittest discover -s sidecar/tests -t sidecar/tests`, or the unittest args you give.
'''

import os
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
EMBEDDED = REPO / "apps" / "desktop" / "src-tauri" / "python"
LOCAL = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
PRIVATE = LOCAL / "PersonalBB-Dev" / "py313-tests"


def private_python() -> Path:
    """A private copy of the embedded interpreter whose ._pth lists the repo's sidecar/src and sidecar/tests, so that
    tests spawning sys.executable subprocesses find personalbb_worker (the original ._pth ignores PYTHONPATH).
    Refreshed only when the original python.exe (size, mtime) or the repo path changed."""
    src_exe = EMBEDDED / "python.exe"
    st = src_exe.stat()
    stamp = f"{st.st_size}:{st.st_mtime_ns}:{REPO}:v1"
    stamp_file = PRIVATE / ".stamp"
    if not (PRIVATE / "python.exe").is_file() or not stamp_file.is_file() or stamp_file.read_text(encoding="utf-8") != stamp:
        shutil.rmtree(PRIVATE, ignore_errors=True)
        shutil.copytree(EMBEDDED, PRIVATE)
        for f in PRIVATE.glob("*._pth"):
            f.write_text(os.linesep.join([next(PRIVATE.glob("python*.zip")).name, ".", str(REPO / "sidecar" / "src"),
                                    str(REPO / "sidecar" / "tests"), ""]), encoding="utf-8")
        stamp_file.write_text(stamp, encoding="utf-8")
    exe = PRIVATE / "python.exe"
    if subprocess.run([str(exe), "-I", "-c", "pass"], capture_output=True).returncode != 0:
        # e.g. the Microsoft Store Python redirects writes under %LOCALAPPDATA% into a private package folder
        raise SystemExit(f"the private interpreter copy {exe} does not start: run this script with the embedded "
                         f"{EMBEDDED / 'python.exe'} (or a non-Store Python)")
    return exe


def _inside_real_root(p: Path) -> bool:
    local = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    real = Path(os.path.normcase(str((local / "PersonalBB").resolve()))).parts
    mine = Path(os.path.normcase(str(p.resolve()))).parts
    return mine[:len(real)] == real or str(p).startswith("\\\\")


def main(argv: list[str]) -> int:
    if Path(sys.executable).resolve().parent != PRIVATE.resolve():
        exe = private_python()
        return subprocess.call([str(exe), "-I", str(Path(__file__).resolve()), *argv])
    ensure: list[str] = []
    if argv[:1] == ["--ensure"]:
        ensure, argv = [x for x in argv[1].split(",") if x], argv[2:]
    local = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    packs_dir = Path(os.environ.get("PERSONALBB_TEST_PACKS_DIR") or local / "PersonalBB-Dev" / "packs-tests")
    if _inside_real_root(packs_dir):
        print(f"refusing: PERSONALBB_TEST_PACKS_DIR={packs_dir} is inside the real PersonalBB folder", file=sys.stderr)
        return 2
    os.environ["PERSONALBB_TEST_PACKS_DIR"] = str(packs_dir)
    sys.path[:0] = [str(REPO / "sidecar" / "src"), str(REPO / "sidecar" / "tests")]
    wheelhouse = os.environ.get("PERSONALBB_WHEELHOUSE")  # _isolation clears it so ordinary tests never see a wheelhouse
    import _isolation  # noqa: F401  — pins state/data/packs dirs and the test profile BEFORE personalbb_worker is imported
    from personalbb_worker import config, packs
    assert "PersonalBB-Dev" in str(config.PACKS_DIR) or str(config.PACKS_DIR) == str(packs_dir), config.PACKS_DIR
    assert not config.inside_real_root(config.PACKS_DIR), config.PACKS_DIR
    if wheelhouse:
        os.environ["PERSONALBB_WHEELHOUSE"] = wheelhouse
    print(f"[test_with_packs] python {sys.version.split()[0]}  packs dir {config.PACKS_DIR}", file=sys.stderr)
    man = packs.manifest()
    for pid in packs._order(man):
        if pid not in ensure and not any(pid in man["packs"][e].get("requires", []) for e in ensure):
            continue
        if packs.available(pid):
            continue
        print(f"[test_with_packs] installing {pid} from the wheelhouse ({packs.wheelhouse_dir()})", file=sys.stderr)
        try:
            packs.install(pid, "wheelhouse", True)
        except ValueError as e:
            print(f"cannot install {pid}: {e}", file=sys.stderr)
            return 2
        packs.wait()
        if not packs.available(pid):
            print(f"install of {pid} failed: {list(packs._jobs[pid]['log'])[-8:]}", file=sys.stderr)
            return 2
    os.environ.pop("PERSONALBB_WHEELHOUSE", None)  # the tests that need a wheelhouse build their own
    import unittest
    args = argv or ["discover", "-s", str(REPO / "sidecar" / "tests"), "-t", str(REPO / "sidecar" / "tests")]
    prog = unittest.main(module=None, argv=["unittest", *args], exit=False)
    return 0 if prog.result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
