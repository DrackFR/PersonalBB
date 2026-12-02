import _isolation  # noqa: F401  (must come first: pins state/data dirs to a temp folder)

import ast
import json
import re
import sys
import unittest
from pathlib import Path

from personalbb_worker import pbq_projects as pp

EXAMPLES = Path(pp.EXAMPLES_DIR)
PQL_CATALOG = EXAMPLES.parent / "lib" / "pql" / "catalog.json"
ALLOWED_IMPORTS = set(sys.stdlib_module_names) | {"pql", "pandas", "numpy", "scipy", "statsmodels", "plotly", "ipywidgets", "IPython"}
CELL_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
MAX_PREVIEW_BYTES = 400 * 1024
QUERY_KEYWORDS = {"get", "for", "with"}


def catalogue() -> list[dict]:
    return json.loads((EXAMPLES / "catalog.json").read_text(encoding="utf-8"))["examples"]


def notebook(ex: dict) -> dict:
    return json.loads((EXAMPLES / ex["id"] / ex["notebook"]).read_text(encoding="utf-8"))


def code_cells(nb: dict) -> list[str]:
    out = []
    for c in nb["cells"]:
        if c["cell_type"] == "code":
            src = "".join(c["source"])
            out.append("\n".join(line for line in src.split("\n") if not line.lstrip().startswith(("%", "!"))))
    return out


def pql_names() -> dict:
    cat = json.loads(PQL_CATALOG.read_text(encoding="utf-8"))
    return {k: {x["name"] for x in cat[k]} for k in ("items", "functions", "universes")}


def string_queries(tree: ast.AST):
    """Strings (f-string placeholders replaced by NUL) that look like a pql query: they contain get( and for(."""
    for node in ast.walk(tree):
        text = None
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            text = node.value
        elif isinstance(node, ast.JoinedStr):
            text = "".join(p.value if isinstance(p, ast.Constant) else "\x00" for p in node.values)
        if text and "get(" in text and "for(" in text:
            yield text


class ShippedCatalogue(unittest.TestCase):
    def test_validates(self):
        self.assertEqual(len(pp.validate_catalog()), len(catalogue()))

    def test_every_asset_class_and_workflow_is_used(self):
        used_classes = {e["asset_class"] for e in catalogue()}
        used_flows = {e["workflow"] for e in catalogue()}
        self.assertEqual(used_classes, {a["id"] for a in pp.ASSET_CLASSES})
        self.assertLessEqual({w["id"] for w in pp.WORKFLOWS}, used_flows)
        self.assertIn(None, used_flows)

    def test_spread_of_levels_and_size(self):
        self.assertGreaterEqual(len(catalogue()), 9)
        self.assertEqual({e["level"] for e in catalogue()}, set(pp.LEVELS))

    def test_unique_ids_and_folders_match(self):
        ids = [e["id"] for e in catalogue()]
        self.assertEqual(len(ids), len(set(ids)))
        folders = {p.name for p in EXAMPLES.iterdir() if p.is_dir() and p.name != "__pycache__"}
        self.assertEqual(folders, set(ids), "every example folder is in the catalogue and vice versa")

    def test_texts_are_portuguese_and_english_pairs_differ(self):
        for e in catalogue():
            for key in ("title", "summary", "description"):
                pt, en = e[key]
                self.assertNotEqual(pt, en, f"{e['id']}.{key}: pt and en are the same text")

    def test_no_third_party_product_names(self):
        banned = re.compile(r"bloomberg|(?<!p)bquant|\bbql\b", re.I)  # "PBQuant" is our own name
        for e in catalogue():
            self.assertIsNone(banned.search(json.dumps(e, ensure_ascii=False)), e["id"])
            raw = (EXAMPLES / e["id"] / e["notebook"]).read_text(encoding="utf-8")
            self.assertIsNone(banned.search(raw), e["id"])


class Previews(unittest.TestCase):
    def test_previews_are_small_pngs(self):
        for e in catalogue():
            with self.subTest(e["id"]):
                self.assertIsNotNone(e["preview"], "every shipped example has a preview")
                data = (EXAMPLES / e["id"] / e["preview"]).read_bytes()
                self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
                self.assertLess(len(data), MAX_PREVIEW_BYTES)


class Notebooks(unittest.TestCase):
    def test_files_are_plain_json_with_lf(self):
        for e in catalogue():
            with self.subTest(e["id"]):
                raw = (EXAMPLES / e["id"] / e["notebook"]).read_bytes()
                self.assertNotIn(b"\r", raw)
                self.assertTrue(raw.endswith(b"}\n"))
                self.assertFalse(raw.startswith(b"\xef\xbb\xbf"))
                json.loads(raw.decode("utf-8"))

    def test_nbformat_kernel_and_cells(self):
        for e in catalogue():
            with self.subTest(e["id"]):
                nb = notebook(e)
                self.assertEqual((nb["nbformat"], nb["nbformat_minor"]), (4, 5))
                self.assertEqual(nb["metadata"]["kernelspec"], pp.KERNELSPEC)
                self.assertEqual(nb["metadata"]["language_info"], {"name": "python"})
                ids = [c["id"] for c in nb["cells"]]
                self.assertEqual(len(ids), len(set(ids)), "cell ids are unique")
                for c in nb["cells"]:
                    self.assertRegex(c["id"], CELL_ID_RE)
                    self.assertIn(c["cell_type"], ("markdown", "code"))
                    self.assertIsInstance(c["source"], list)
                    if c["cell_type"] == "code":
                        self.assertIsNone(c["execution_count"])
                        self.assertEqual(c["outputs"], [], "shipped without stored outputs")
                    else:
                        self.assertNotIn("outputs", c)

    def test_structure_title_params_and_next_steps(self):
        for e in catalogue():
            with self.subTest(e["id"]):
                nb = notebook(e)
                first = "".join(nb["cells"][0]["source"])
                self.assertTrue(first.startswith("# "), "starts with a title")
                text = "\n".join("".join(c["source"]) for c in nb["cells"] if c["cell_type"] == "markdown")
                self.assertIn("O que você vai ver", text)
                self.assertIn("Parâmetros", text)
                self.assertIn("## Próximos passos", text)
                self.assertTrue(any("pql.Service(timeout=300)" in c for c in code_cells(nb)))

    def test_code_cells_parse(self):
        for e in catalogue():
            for n, src in enumerate(code_cells(notebook(e))):
                with self.subTest(f"{e['id']} cell {n}"):
                    ast.parse(src)

    def test_imports_are_allowed(self):
        for e in catalogue():
            with self.subTest(e["id"]):
                for src in code_cells(notebook(e)):
                    for node in ast.walk(ast.parse(src)):
                        mods = []
                        if isinstance(node, ast.Import):
                            mods = [a.name for a in node.names]
                        elif isinstance(node, ast.ImportFrom) and node.level == 0:
                            mods = [node.module or ""]
                        for m in mods:
                            self.assertIn(m.split(".")[0], ALLOWED_IMPORTS, f"import {m}")

    def test_forbidden_constructs(self):
        for e in catalogue():
            with self.subTest(e["id"]):
                for src in code_cells(notebook(e)):
                    self.assertNotIn("FigureWidget", src)
                    self.assertNotIn("anywidget", src)
                    tree = ast.parse(src)
                    for node in ast.walk(tree):
                        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                            self.assertNotIn(node.func.id, ("eval", "exec", "open", "input"))
                        if isinstance(node, ast.Attribute):
                            self.assertNotIn(node.attr, ("system", "popen", "urlopen"))

    def test_no_secrets_or_hardcoded_dates(self):
        iso_date = re.compile(r"\b20\d\d-\d\d-\d\d\b")
        for e in catalogue():
            with self.subTest(e["id"]):
                for src in code_cells(notebook(e)):
                    self.assertIsNone(iso_date.search(src), "use relative ranges, not fixed dates")
                    self.assertNotRegex(src.lower(), r"api[_-]?key|token|password|127\.0\.0\.1|localhost")

    def test_randomness_is_seeded(self):
        for e in catalogue():
            with self.subTest(e["id"]):
                src = "\n".join(code_cells(notebook(e)))
                if re.search(r"np\.random|random\.", src):
                    self.assertRegex(src, r"seed|default_rng\(\s*\d+")

    def test_pql_names_exist_in_the_catalogue(self):
        names = pql_names()
        for e in catalogue():
            with self.subTest(e["id"]):
                for src in code_cells(notebook(e)):
                    tree = ast.parse(src)
                    for node in ast.walk(tree):
                        if not (isinstance(node, ast.Attribute) and isinstance(node.value, ast.Attribute)
                                and isinstance(node.value.value, ast.Name) and node.value.value.id == "pq"):
                            continue
                        space, name = node.value.attr, node.attr
                        if space == "data":
                            self.assertIn(name, names["items"], f"pq.data.{name}")
                        elif space == "func":
                            self.assertIn(name, names["functions"], f"pq.func.{name}")
                        elif space == "univ":
                            self.assertIn(name, names["universes"], f"pq.univ.{name}")
                    # pql.search / pql.describe take names from the catalogue
                    for node in ast.walk(tree):
                        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "describe"
                                and node.args and isinstance(node.args[0], ast.Constant)):
                            allnames = names["items"] | names["functions"] | names["universes"]
                            self.assertIn(node.args[0].value, allnames)

    def test_query_strings_use_known_names(self):
        names = pql_names()
        known = names["items"] | names["functions"] | names["universes"] | QUERY_KEYWORDS
        call = re.compile(r"\b([A-Za-z_][A-Za-z_0-9]*)\s*\(")
        for e in catalogue():
            with self.subTest(e["id"]):
                for src in code_cells(notebook(e)):
                    for query in string_queries(ast.parse(src)):
                        for name in call.findall(query):
                            self.assertIn(name, known, f"{name}( in query {query!r}")

    def test_query_strings_parse_with_pql(self):
        lib = str(EXAMPLES.parent / "lib")
        sys.path.insert(0, lib)
        try:
            import pql
        finally:
            sys.path.remove(lib)
        pq = pql.Service(url="http://127.0.0.1:9")  # never called: parse() does no I/O
        for e in catalogue():
            for src in code_cells(notebook(e)):
                for query in string_queries(ast.parse(src)):
                    # f-string placeholders: a universe in for(...), otherwise a relative date
                    query = re.sub(r"for\(\x00\)", "for(['A'])", query).replace("\x00", "-1y")
                    with self.subTest(f"{e['id']}: {query[:40]}"):
                        pq.parse(query)

    def test_widget_notebooks_use_output_and_call_the_callback(self):
        """The flagship must be usable under Voila: plotly in widgets.Output, callback run once at the end."""
        ex = next(e for e in catalogue() if e["id"] == "equity-relative-value")
        src = "\n".join(code_cells(notebook(ex)))
        for needle in ("widgets.Output()", "widgets.Dropdown", "widgets.Button", "on_click", "display(app)"):
            self.assertIn(needle, src)
        last = [c for c in code_cells(notebook(ex)) if "display(app)" in c][-1].strip().splitlines()[-1]
        self.assertEqual(last, "executar()")


if __name__ == "__main__":
    unittest.main()
