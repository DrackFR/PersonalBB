"""Execute a notebook with the PBQuant kernel of a dev or test profile, the way PBQuant Desktop runs it.

    <python that has the pbquant pack> scripts/pbq_nbrun.py NOTEBOOK.ipynb [--out EXECUTED.ipynb] [--timeout 900]

For checking the example notebooks of `sidecar/src/personalbb_worker/pbq/examples` against a live worker: every cell
runs in a fresh `pbquant` kernel (same boot script, same sys.path, same scrubbed environment as in the product), and the
first failing cell stops the run with its traceback (exit 1). Without --out nothing is written.

It refuses to run outside a dev/test profile with state and data dirs under PersonalBB-Dev (CLAUDE.md section 1). The
worker of that profile must be running (pql talks to it) and its PBQuant server must have been started once
(POST /api/pbq/start), which writes the kernel spec.
"""

import argparse
import os
import subprocess
import sys
from pathlib import Path

RUNNER = r"""
import sys
pbq_dir, src, out, timeout = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4])
sys.path.insert(0, pbq_dir)
import boot
boot.activate()
import nbformat
from nbclient import NotebookClient
from nbclient.exceptions import CellExecutionError
from pathlib import Path
nb = nbformat.read(src, as_version=4)
client = NotebookClient(nb, timeout=timeout, kernel_name="pbquant", allow_errors=False,
                        resources={"metadata": {"path": str(Path(src).resolve().parent)}})
try:
    client.execute()
except CellExecutionError as e:
    print(str(e)[-6000:], file=sys.stderr)
    sys.exit(1)
finally:
    if out:
        nbformat.write(nb, out)
code = [c for c in nb.cells if c.cell_type == "code"]
kinds = {}
for c in code:
    for o in c.get("outputs", []):
        for mime in (o.get("data") or {o.get("output_type"): 1}):
            kinds[mime] = kinds.get(mime, 0) + 1
print(f"ok: {len(code)} code cells; outputs: " + (", ".join(f"{k} x{v}" for k, v in sorted(kinds.items())) or "none"))
"""


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("notebook")
    ap.add_argument("--out", default="", help="write the executed notebook (with outputs) here")
    ap.add_argument("--timeout", type=int, default=900, help="seconds per cell (default 900)")
    args = ap.parse_args(argv)

    if os.environ.get("PERSONALBB_PROFILE") not in ("dev", "test"):
        print("pbq_nbrun: set PERSONALBB_PROFILE=test (or dev) and the PersonalBB-Dev state/data dirs first", file=sys.stderr)
        return 2
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "sidecar" / "src"))
    from personalbb_worker import config, pbquant

    for d in (config.STATE_DIR, config.DATA_DIR):
        if "PersonalBB-Dev" not in str(d):
            print(f"pbq_nbrun: refusing to run, {d} is not a PersonalBB-Dev folder", file=sys.stderr)
            return 2
    if not pbquant.pack_installed() and not pbquant.packs.available(pbquant.PACK):
        print("pbq_nbrun: the pbquant pack is not available to this Python", file=sys.stderr)
        return 2
    spec = pbquant.jupyter_dir() / "data" / "kernels" / pbquant.KERNEL / "kernel.json"
    if not spec.is_file():
        print("pbq_nbrun: no kernel spec yet; start the PBQuant server of this profile once (POST /api/pbq/start)", file=sys.stderr)
        return 2
    src = Path(args.notebook).resolve()
    if not src.is_file():
        print(f"pbq_nbrun: not found: {src}", file=sys.stderr)
        return 2
    out = str(Path(args.out).resolve()) if args.out else ""
    cmd = [*pbquant._python_argv(), "-c", RUNNER, str(pbquant.PBQ_DIR), str(src), out, str(args.timeout)]
    return subprocess.run(cmd, env=pbquant.child_env(""), cwd=str(src.parent)).returncode


if __name__ == "__main__":
    sys.exit(main())
