"""Static checks of the PBQuant Desktop shell (pbq/lib/pbquant_ext/static) and the JupyterLab theme files.

No browser and no Node: these read the files and check what can be checked cheaply and for real —
- index.html and the ES-module imports reference only files that exist under static/;
- nothing is loaded from another origin (no CDN script, web font or remote stylesheet), no inline handlers, no
  innerHTML-style sinks (the shell builds its DOM with createElement/textContent);
- every UI text key used by the code exists in i18n.json with a non-empty Portuguese and English string, and every
  help.json text has both languages;
- static/tokens.css is a byte-for-byte copy of the app's design tokens;
- the JupyterLab theme files parse and keep the dark default.
"""

import _isolation  # noqa: F401  (first import: pins temp dirs, see sidecar/tests/_isolation.py)

import json
import re
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
PBQ = REPO / "sidecar" / "src" / "personalbb_worker" / "pbq"
STATIC = PBQ / "lib" / "pbquant_ext" / "static"
THEME = PBQ / "theme"
APP_TOKENS = REPO / "apps" / "desktop" / "src" / "design" / "tokens.css"
URL_PREFIX = "/pbquant/static/"

# The SVG namespace URI is an identifier, not a load.
ALLOWED_URLS = {"http://www.w3.org/2000/svg"}


def _read(path):
    return path.read_text(encoding="utf-8")


def _files(*suffixes):
    return sorted(p for p in STATIC.rglob("*") if p.is_file() and p.suffix in suffixes)


def _strip_js_comments(src):
    # Good enough for this code base: drop /* … */ blocks and // comments that start a line or follow whitespace
    # (so "https://…" inside a string is kept and still checked).
    src = re.sub(r"/\*.*?\*/", "", src, flags=re.S)
    return re.sub(r"(^|\s)//[^\n]*", r"\1", src)


@unittest.skipUnless(STATIC.is_dir(), "PBQuant shell not present")
class ShellFiles(unittest.TestCase):
    def test_index_references_exist(self):
        html = _read(STATIC / "index.html")
        refs = re.findall(r"""(?:src|href)\s*=\s*["']([^"']+)["']""", html)
        self.assertTrue(refs, "index.html references nothing")
        for ref in refs:
            with self.subTest(ref=ref):
                self.assertTrue(ref.startswith(URL_PREFIX), f"{ref} is not under {URL_PREFIX}")
                self.assertTrue((STATIC / ref[len(URL_PREFIX):]).is_file(), f"{ref} does not exist")

    def test_module_imports_exist(self):
        for js in _files(".js"):
            src = _strip_js_comments(_read(js))
            specs = re.findall(r"""\bfrom\s+["']([^"']+)["']""", src) + re.findall(r"""\bimport\s*\(\s*["']([^"']+)["']\s*\)""", src)
            for spec in specs:
                with self.subTest(file=js.name, spec=spec):
                    self.assertTrue(spec.startswith("./"), f"{js.name} imports {spec}: only relative ./ modules")
                    self.assertTrue((js.parent / spec).is_file(), f"{js.name} imports missing {spec}")

    def test_no_cross_origin_loads(self):
        for path in _files(".html", ".css", ".js"):
            src = _read(path)
            if path.suffix == ".js":
                src = _strip_js_comments(src)
            elif path.suffix == ".css":
                src = re.sub(r"/\*.*?\*/", "", src, flags=re.S)
            with self.subTest(file=path.name):
                urls = set(re.findall(r"""https?://[A-Za-z0-9.-]+[^\s"'`)]*""", src))
                self.assertEqual(urls - ALLOWED_URLS, set(), f"{path.name} names another origin")
                # protocol-relative loads: src="//host/…", href='//…', url(//…)
                self.assertNotRegex(src, r"""(?:src|href)\s*=\s*["']//|url\(\s*["']?//""", f"{path.name} loads //host")
                self.assertNotRegex(src, r"@import", f"{path.name} uses @import")

    def test_no_html_sinks_or_inline_handlers(self):
        for js in _files(".js"):
            src = _strip_js_comments(_read(js))
            with self.subTest(file=js.name):
                self.assertNotRegex(src, r"\b(innerHTML|outerHTML|insertAdjacentHTML|document\.write)\b")
                self.assertNotRegex(src, r"\beval\s*\(|new\s+Function\s*\(")
        html = _read(STATIC / "index.html")
        self.assertNotRegex(html, r"""\son[a-z]+\s*=""", "inline event handler in index.html")
        self.assertNotRegex(html, r"<script(?![^>]*\bsrc=)[^>]*>", "inline script in index.html")

    def test_no_python_in_static(self):
        self.assertEqual([p.name for p in STATIC.rglob("*.py")], [])


@unittest.skipUnless(STATIC.is_dir(), "PBQuant shell not present")
class ShellTexts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.i18n = json.loads(_read(STATIC / "i18n.json"))
        cls.js = {p.name: _strip_js_comments(_read(p)) for p in _files(".js")}

    def test_every_key_has_both_languages(self):
        for key, pair in self.i18n.items():
            with self.subTest(key=key):
                self.assertIsInstance(pair, list)
                self.assertEqual(len(pair), 2, "expected [pt, en]")
                self.assertTrue(all(isinstance(s, str) and s.strip() for s in pair), "empty string")

    def test_every_used_key_exists(self):
        namespaces = {k.split(".", 1)[0] for k in self.i18n}
        for name, src in self.js.items():
            # t("key") / t('key') calls
            for key in re.findall(r"""\bt\(\s*["']([\w.]+)["']\s*[,)]""", src):
                with self.subTest(file=name, key=key):
                    self.assertIn(key, self.i18n)
            # keys kept in tables, e.g. [["", "help.tab_home"], …] or { beginner: "level.beginner" }
            for key in re.findall(r"""["']([a-z][a-z0-9]*\.[a-z0-9_]+(?:\.[a-z0-9_]+)*)["']""", src):
                if key.split(".", 1)[0] in namespaces and not key.endswith((".js", ".json", ".css", ".svg", ".png")):
                    with self.subTest(file=name, key=key):
                        self.assertIn(key, self.i18n)
            # built keys, e.g. t("kernel.state." + s): the prefix must have entries
            for prefix in re.findall(r"""\bt\(\s*["']([\w.]+\.)["']\s*\+""", src):
                with self.subTest(file=name, prefix=prefix):
                    self.assertTrue(any(k.startswith(prefix) for k in self.i18n), f"no key starts with {prefix}")

    def test_kernel_states(self):
        for state in ("idle", "busy", "starting", "restarting", "dead", "other"):
            self.assertIn("kernel.state." + state, self.i18n)

    def test_help_texts_have_both_languages(self):
        helpdoc = json.loads(_read(STATIC / "help.json"))
        pair_keys = {"title", "intro", "summary", "body", "text", "lead", "side"}

        def check_pair(value, where):
            self.assertIsInstance(value, list, where)
            self.assertEqual(len(value), 2, where)
            self.assertTrue(all(isinstance(s, str) and s.strip() for s in value), where)

        def walk(node, where):
            if isinstance(node, dict):
                for key, value in node.items():
                    here = f"{where}.{key}"
                    if key in pair_keys:
                        check_pair(value, here)
                    elif key == "bullets":
                        for i, item in enumerate(value):
                            check_pair(item, f"{here}[{i}]")
                    elif key == "labels":
                        for k, item in value.items():
                            check_pair(item, f"{here}[{k}]")
                    else:
                        walk(value, here)
            elif isinstance(node, list):
                for i, item in enumerate(node):
                    walk(item, f"{where}[{i}]")

        walk(helpdoc, "help")
        # every article linked from a section or the home page exists
        articles = helpdoc["articles"]
        for section in helpdoc["sections"]:
            for aid in section.get("articles", []):
                self.assertIn(aid, articles, f"section {section['id']} lists missing article {aid}")
        home = helpdoc["home"]
        for card in home["cards"] + home["cards2"] + [home["quick"]]:
            for link in card.get("links", []):
                if not link.startswith("/"):
                    self.assertIn(link, articles, f"home links missing article {link}")


@unittest.skipUnless(STATIC.is_dir(), "PBQuant shell not present")
class SharedTokensAndTheme(unittest.TestCase):
    @unittest.skipUnless(APP_TOKENS.is_file(), "app tokens.css not present")
    def test_tokens_copy_is_identical(self):
        self.assertEqual((STATIC / "tokens.css").read_bytes(), APP_TOKENS.read_bytes(),
                         "static/tokens.css differs from apps/desktop/src/design/tokens.css: copy it again")

    @unittest.skipUnless(THEME.is_dir(), "theme folder not present")
    def test_lab_overrides(self):
        overrides = json.loads(_read(THEME / "overrides.json"))
        self.assertEqual(overrides["@jupyterlab/apputils-extension:themes"]["theme"], "JupyterLab Dark")
        notes = overrides["@jupyterlab/apputils-extension:notification"]
        self.assertIs(notes["checkForUpdates"], False)
        self.assertEqual(notes["fetchNews"], "false")
        for plugin in overrides:
            self.assertRegex(plugin, r"^@jupyterlab/[a-z-]+:[a-z-]+$")

    @unittest.skipUnless(THEME.is_dir(), "theme folder not present")
    def test_lab_css(self):
        css = _read(THEME / "custom.css")
        self.assertIn('body[data-jp-theme-light="false"]', css)
        self.assertIn('body[data-jp-theme-light="true"]', css)
        self.assertNotRegex(re.sub(r"/\*.*?\*/", "", css, flags=re.S), r"@import|url\(", "custom.css loads something")
        self.assertEqual(css.count("{"), css.count("}"))


if __name__ == "__main__":
    unittest.main()
