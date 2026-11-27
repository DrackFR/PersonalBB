"""Third-party packs (numpy, pandas, pydantic, …) must never be imported at module level in the worker: a missing pack
must not stop it from booting. (1) An AST guard over every personalbb_worker module-level import (including inside
module-level try/if/with and class bodies; function bodies are fine). (2) A subprocess where those libraries raise
ImportError imports every route module."""

import _isolation  # noqa: F401  (must precede personalbb_worker imports)

import ast
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
PKG = SRC / "personalbb_worker"
ALLOWED = set(sys.stdlib_module_names) | {"personalbb_worker", "_pbbnative", "__future__"}
# {relative module path: {top-level names allowed there}} — explicit exceptions, each with the reason.
ALLOW_LIST: dict[str, set[str]] = {}
# Same for module-level dynamic imports / exec / eval: {relative path: {description as printed}} with a reason each.
# (app.py, connectors.py and globalseries.py call importlib.import_module only inside functions, so need no entry.)
ALLOW_DYNAMIC: dict[str, set[str]] = {}
# LEAN algorithm scripts (QuantConnect's AlgorithmImports): files shipped as data and run by LEAN, never imported by the worker.
EXCLUDED_DIRS = ("lean/strategies/", "lean/examples/")
MANIFEST = json.loads((SRC.parent / "packs" / "packs.json").read_text(encoding="utf-8"))
BLOCKED = tuple(sorted({name for pack in MANIFEST["packs"].values() for name in pack["imports"]}
                       | {"patsy", "pydantic_core", "formulaic", "pdfminer", "pypdfium2"}))


def module_level_imports(tree: ast.AST):
    """(lineno, top-level module name) of every import that runs when the module is imported."""
    def walk(stmts):
        for node in stmts:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                continue
            if isinstance(node, ast.Import):
                for a in node.names:
                    yield node.lineno, a.name.split(".")[0]
            elif isinstance(node, ast.ImportFrom):
                if node.level == 0 and node.module:
                    yield node.lineno, node.module.split(".")[0]
            elif isinstance(node, ast.If) and isinstance(node.test, ast.Name) and node.test.id == "TYPE_CHECKING":
                yield from walk(node.orelse)
            elif isinstance(node, ast.If) and isinstance(node.test, ast.Attribute) and node.test.attr == "TYPE_CHECKING":
                yield from walk(node.orelse)
            else:
                for field in ("body", "orelse", "finalbody"):
                    yield from walk(getattr(node, field, []) or [])
                for h in getattr(node, "handlers", []) or []:
                    yield from walk(h.body)
                for c in getattr(node, "cases", []) or []:
                    yield from walk(c.body)
    yield from walk(tree.body)


def _module_level_nodes(tree: ast.AST):
    """Every node that is evaluated when the module is imported: function bodies and lambdas are skipped (their
    decorators and default values run at import and are visited), TYPE_CHECKING bodies too."""
    stack = list(tree.body)
    while stack:
        node = stack.pop()
        yield node
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            stack += node.decorator_list + node.args.defaults + [d for d in node.args.kw_defaults if d is not None]
            continue
        if isinstance(node, ast.Lambda):
            stack += node.args.defaults
            continue
        if isinstance(node, ast.If) and ((isinstance(node.test, ast.Name) and node.test.id == "TYPE_CHECKING") or
                                         (isinstance(node.test, ast.Attribute) and node.test.attr == "TYPE_CHECKING")):
            stack += node.orelse
            continue
        stack += list(ast.iter_child_nodes(node))


def module_level_dynamic(tree: ast.AST):
    """(lineno, description) of module-level __import__ / importlib.import_module (any alias) / exec / eval calls whose
    target is not a literal stdlib or package module name (or is not a literal at all)."""
    nodes = list(_module_level_nodes(tree))
    aliases = {a.asname or a.name for n in nodes if isinstance(n, ast.ImportFrom) and n.module == "importlib"
               for a in n.names if a.name == "import_module"}
    out = []
    for n in nodes:
        if not isinstance(n, ast.Call):
            continue
        f = n.func
        if isinstance(f, ast.Name) and f.id in ("exec", "eval"):
            out.append((n.lineno, f"{f.id}() at module level"))
            continue
        is_import = (isinstance(f, ast.Name) and (f.id == "__import__" or f.id in aliases)) or \
                    (isinstance(f, ast.Attribute) and f.attr in ("import_module", "__import__"))
        if not is_import:
            continue
        arg = n.args[0] if n.args else None
        if not (isinstance(arg, ast.Constant) and isinstance(arg.value, str)):
            out.append((n.lineno, "dynamic import with a non-constant name"))
        elif not arg.value.startswith(".") and arg.value.split(".")[0] not in ALLOWED:
            out.append((n.lineno, f"dynamic import of {arg.value}"))
    return out


class NoTopLevelDeps(unittest.TestCase):
    def test_guard_sees_dynamic_imports(self):
        bad = ("import importlib, importlib as il\nfrom importlib import import_module as im\n"
               "a = __import__('numpy')\nb = importlib.import_module('pandas.io')\nc = il.import_module(name)\n"
               "d = im('scipy')\ne = eval('1')\nexec('x = 1')\n"
               "class C:\n    f = importlib.import_module('matplotlib')\n"
               "try:\n    g = __import__(mod_name)\nexcept ImportError:\n    pass\n"
               "def deco(x=__import__('pydantic')):\n    pass\n")
        got = [d for _, d in module_level_dynamic(ast.parse(bad))]
        self.assertEqual(len(got), 9, got)
        ok = ("import importlib\nfrom importlib import import_module\nx = importlib.import_module('json')\n"
              "y = import_module('.sibling', __package__)\nz = __import__('os.path')\n"
              "def f():\n    importlib.import_module(name)\n    eval('1')\n    __import__('numpy')\n"
              "g = lambda: __import__(name)\n")
        self.assertEqual(module_level_dynamic(ast.parse(ok)), [])

    def test_guard_itself_sees_nested_imports(self):
        src = ("import os\ntry:\n    import numpy\nexcept ImportError:\n    numpy = None\n"
               "if True:\n    from pandas import x\nclass A:\n    import scipy\n"
               "def f():\n    import pydantic\nfrom . import y\nfrom typing import TYPE_CHECKING\n"
               "if TYPE_CHECKING:\n    import matplotlib\n")
        self.assertEqual([n for _, n in module_level_imports(ast.parse(src))],
                         ["os", "numpy", "pandas", "scipy", "typing"])

    def test_only_stdlib_or_package_imports_at_module_level(self):
        offenders = []
        files = sorted(PKG.rglob("*.py"))
        self.assertGreater(len(files), 50)
        for f in files:
            rel = f.relative_to(PKG).as_posix()
            if rel.startswith(EXCLUDED_DIRS):
                continue
            tree = ast.parse(f.read_text(encoding="utf-8"), filename=str(f))
            for line, name in module_level_imports(tree):
                if name not in ALLOWED and name not in ALLOW_LIST.get(rel, set()):
                    offenders.append(f"{rel}:{line} imports {name}")
            for line, what in module_level_dynamic(tree):
                if what not in ALLOW_DYNAMIC.get(rel, set()):
                    offenders.append(f"{rel}:{line} {what}")
        self.assertEqual(offenders, [], "import third-party libraries inside functions after packs.require(...)")

    def test_worker_boots_without_any_pack(self):
        code = (
            "import sys, importlib.abc\n"
            f"sys.path.insert(0, {str(SRC)!r})\n"  # an embedded Python's ._pth ignores PYTHONPATH
            f"BLOCK = {BLOCKED!r}\n"
            "class Deny(importlib.abc.MetaPathFinder):\n"
            "    def find_spec(self, name, path=None, target=None):\n"
            "        if name.split('.')[0] in BLOCK:\n"
            "            raise ImportError('blocked by test: ' + name)\n"
            "sys.meta_path.insert(0, Deny())\n"
            "for m in list(sys.modules):\n"
            "    if m.split('.')[0] in BLOCK: del sys.modules[m]\n"
            "from personalbb_worker import app\n"
            "from personalbb_worker import packs\n"
            "bad = [m for m in sys.modules if m.split('.')[0] in BLOCK]\n"
            "assert not bad, bad\n"
            "mods = [m for m in app.ROUTE_MODULES if isinstance(m, str) and ':' not in m]\n"
            "for m in mods: importlib.import_module('personalbb_worker.' + m)\n"
            "print('BOOT_OK', len(mods))\n")
        env = {**os.environ, "PYTHONPATH": str(SRC), "PYTHONDONTWRITEBYTECODE": "1"}
        r = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=300)
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        self.assertIn("BOOT_OK", r.stdout)


if __name__ == "__main__":
    unittest.main()
