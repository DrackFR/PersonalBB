"""PBQuant Desktop boot script: put the pack folders on sys.path, then run JupyterLab or a kernel.

    python -I boot.py lab    [jupyter lab arguments…]
    python -I boot.py kernel -f <connection file>

Standalone on purpose: it is run by path, in the worker's interpreter, and imports nothing from personalbb_worker
(the installer's embedded Python ignores PYTHONPATH, and a kernel must not open the worker's databases by accident).
pbquant.py passes what it needs through the environment:

    PBQUANT_SITE   os.pathsep-separated folders to put first on sys.path, in order: pbq/lib (pql, pbquant_ext), then
                   the installed pack folders (pbquant first, then the packs it needs and the other installed packs)
"""

import os
import sys


def activate(spec: str | None = None) -> list[str]:
    """Insert the folders of PBQUANT_SITE at the front of sys.path (first one wins) and register their DLL folders."""
    paths = [p for p in (os.environ.get("PBQUANT_SITE", "") if spec is None else spec).split(os.pathsep) if p]
    for p in reversed(paths):
        if p in sys.path:
            sys.path.remove(p)
        sys.path.insert(0, p)
    if hasattr(os, "add_dll_directory"):
        for p in paths:
            try:
                libs = [d.path for d in os.scandir(p) if d.name.endswith(".libs") and d.is_dir()]
            except OSError:
                continue
            for d in libs:
                try:
                    os.add_dll_directory(d)
                except OSError:
                    pass
    return paths


def main(argv: list[str]) -> int:
    if len(argv) < 2 or argv[1] not in ("lab", "kernel"):
        print(__doc__, file=sys.stderr)
        return 2
    activate()
    mode = argv[1]
    sys.argv = [argv[0], *argv[2:]]
    if mode == "kernel":
        # The folder of this script is sys.path[0] when run by path: a kernel must not import from it.
        here = os.path.dirname(os.path.abspath(__file__))
        sys.path[:] = [p for p in sys.path if os.path.abspath(p or ".") != here]
        from ipykernel import kernelapp
        kernelapp.launch_new_instance()
        return 0
    from jupyterlab.labapp import main as lab_main
    lab_main()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
