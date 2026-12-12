"""PBQuant Desktop at run time: the published-app page (Voilà template), kernel defaults (plotly skin) and the fix for
apps that never finished loading. The tests that need the real server skip without the pbquant pack."""
import _isolation  # noqa: F401  (must come before personalbb_worker)

import importlib.util
import json
import os
import re
import tempfile
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from unittest import mock

from personalbb_worker import config, packs, pbquant

LIB = pbquant.LIB_DIR


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


pbqkernel = _load("pbqkernel_under_test", LIB / "pbqkernel.py")
pbquant_ext = _load("pbquant_ext_under_test", LIB / "pbquant_ext" / "__init__.py")


def _pack_ready() -> bool:
    try:
        return pbquant.pack_installed() or packs.available(pbquant.PACK)
    except Exception:  # noqa: BLE001
        return False


class PrepareTest(unittest.TestCase):
    def test_prepare_writes_the_app_template_and_the_kernel_startup(self):
        pbquant.prepare(18999)
        j = pbquant.jupyter_dir()
        tpl = j / "data" / "voila" / "templates" / pbquant.VOILA_TEMPLATE
        self.assertEqual(json.loads((tpl / "conf.json").read_text(encoding="utf-8")), {"base_template": "lab"})
        self.assertEqual((tpl / "index.html.j2").read_bytes(), (pbquant.THEME_DIR / "voila.html.j2").read_bytes())
        self.assertEqual((tpl / "static" / "pbquant.css").read_bytes(), (pbquant.THEME_DIR / "custom.css").read_bytes())
        # the browser half of pql.ui, the same file the JupyterLab extension loads (docs/pbquant-lists.md)
        widgets_js = pbquant.THEME_DIR / "labextension" / "static" / "pbqwidgets.js"
        self.assertEqual((tpl / "static" / "pbqwidgets.js").read_bytes(), widgets_js.read_bytes())
        self.assertEqual((j / "data" / "labextensions" / "pbquant" / "static" / "pbqwidgets.js").read_bytes(), widgets_js.read_bytes())
        startup = (j / "ipython" / "profile_default" / "startup" / "00-pbquant.py").read_text(encoding="utf-8")
        compile(startup, "00-pbquant.py", "exec")
        self.assertIn("pbqkernel", startup)
        cfg = json.loads((j / "config" / "jupyter_server_config.json").read_text(encoding="utf-8"))
        self.assertEqual(cfg["VoilaConfiguration"]["template"], pbquant.VOILA_TEMPLATE)
        self.assertEqual(cfg["VoilaConfiguration"]["allow_template_override"], "NO")

    def test_the_app_template_loads_nothing_from_the_internet(self):
        text = (pbquant.THEME_DIR / "voila.html.j2").read_text(encoding="utf-8")
        self.assertEqual(re.findall(r"https?://", text), [])
        # the stock template's CDN links live in notebook_css and the mermaid block: both are replaced here
        self.assertIn("block notebook_css", text)
        self.assertIn("super.super()", text)
        self.assertIn("block html_head_js_mermaidjs", text)
        self.assertIn('fullMathjaxUrl="null"', text)

    def test_the_project_menu_is_declared_and_the_app_object_exposed(self):
        # the project window registers these commands on window.jupyterapp (static/frames.js)
        self.assertIs(pbquant.lab_config()["LabApp"]["expose_app_in_browser"], True)
        menus = json.loads((pbquant.THEME_DIR / "labextension" / "schemas" / "pbquant" / "menus.json")
                           .read_text(encoding="utf-8"))["jupyter.lab.menus"]["main"]
        self.assertEqual([m["label"] for m in menus], ["Project"])
        self.assertLess(menus[0]["rank"], 1)  # before File (rank 1)
        commands = [i["command"] for i in menus[0]["items"] if "command" in i]
        self.assertEqual(commands, ["pbquant:management-center", "pbquant:snapshot", "pbquant:revert", "pbquant:publish",
                                    "pbquant:export", "pbquant:assistant", "pbquant:pql", "pbquant:examples", "pbquant:help",
                                    "pbquant:font"])
        frames = (LIB / "pbquant_ext" / "static" / "frames.js").read_text(encoding="utf-8")
        for command in commands:
            self.assertIn(command, frames)

    def test_the_skin_styles_both_themes(self):
        css = (pbquant.THEME_DIR / "custom.css").read_text(encoding="utf-8")
        for needle in ('body[data-jp-theme-light="false"]', 'body[data-jp-theme-light="true"]', "--jp-layout-color0",
                       "--jp-widgets-label-color", ".jupyter-button.mod-success", ".jp-RenderedHTMLCommon h1"):
            self.assertIn(needle, css)
        self.assertEqual(re.findall(r"https?://|@import", css), [])

    def test_the_startup_file_never_stops_a_kernel(self):
        # no pbqkernel on the path here: the startup code must swallow that
        exec(compile(pbquant.KERNEL_STARTUP, "00-pbquant.py", "exec"), {})


class KernelDefaultsTest(unittest.TestCase):
    def test_theme_of_an_app_comes_from_its_url(self):
        self.assertEqual(pbqkernel.theme({"QUERY_STRING": "theme=light"}), "light")
        self.assertEqual(pbqkernel.theme({"QUERY_STRING": "x=1&theme=dark"}), "dark")
        self.assertEqual(pbqkernel.theme({"QUERY_STRING": "theme=JupyterLab%20Light"}), "light")
        self.assertEqual(pbqkernel.theme({"QUERY_STRING": "theme=nonsense"}), "dark")

    def test_theme_of_a_notebook_comes_from_the_lab_setting(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d).joinpath(*pbqkernel._THEME_SETTING)
            f.parent.mkdir(parents=True)
            f.write_text('{\n  // Theme\n  "theme": "JupyterLab Light",\n  "theme-scrollbars": true\n}', encoding="utf-8")
            self.assertEqual(pbqkernel.theme({"JUPYTER_CONFIG_DIR": d}), "light")
            self.assertEqual(pbqkernel.theme({"JUPYTER_CONFIG_DIR": d, "QUERY_STRING": "theme=dark"}), "dark")
            f.write_text('{"theme": "JupyterLab Dark"}', encoding="utf-8")
            self.assertEqual(pbqkernel.theme({"JUPYTER_CONFIG_DIR": d}), "dark")
        self.assertEqual(pbqkernel.theme({"JUPYTER_CONFIG_DIR": os.path.join(tempfile.gettempdir(), "pbq-no-such-dir")}), "dark")
        self.assertEqual(pbqkernel.theme({}), "dark")

    def test_both_skins_have_transparent_backgrounds_and_the_same_keys(self):
        dark, light = pbqkernel.layout("dark"), pbqkernel.layout("light")
        self.assertEqual(set(dark), set(light))
        for skin in (dark, light):
            self.assertEqual(skin["paper_bgcolor"], "rgba(0,0,0,0)")
            self.assertEqual(skin["plot_bgcolor"], "rgba(0,0,0,0)")
            self.assertEqual(len(skin["colorway"]), 8)
            self.assertTrue(skin["font"]["family"].startswith('"Avenir Next M for BBG", '))  # then the fallbacks
            self.assertEqual([stop[0] for stop in skin["colorscale"]["diverging"]], [0.0, 0.5, 1.0])
            self.assertEqual((skin["title"]["x"], skin["title"]["xanchor"]), (0.5, "center"))
            self.assertEqual(set(skin["colorscale"]), {"diverging", "sequential", "sequentialminus"})
        self.assertNotEqual(dark["font"]["color"], light["font"]["color"])
        # the base templates pin Plasma on these traces; ours hand the choice back to the layout scales
        self.assertEqual(pbqkernel.traces()["heatmap"], [{"autocolorscale": True}])

    def test_the_module_is_stdlib_only_at_import(self):
        src = (LIB / "pbqkernel.py").read_text(encoding="utf-8")
        top = [ln for ln in src.splitlines() if ln.startswith(("import ", "from "))]
        self.assertEqual(sorted(top), ["from pathlib import Path", "from urllib.parse import parse_qs", "import json", "import os", "import re"])
        self.assertNotIn("personalbb_worker import", src)

    @unittest.skipUnless(importlib.util.find_spec("plotly"), "needs plotly")
    def test_setup_registers_the_skins(self):
        import plotly.io as pio

        before = pio.templates.default
        try:
            self.assertEqual(pbqkernel.setup_plotly("light"), "plotly_white+pbquant")
            self.assertIn("pbquant_dark", pio.templates)
            self.assertEqual(pio.templates["pbquant"].layout.font.color, pbqkernel.SKINS["light"]["text"])
        finally:
            pio.templates.default = before


class ChannelPatchTest(unittest.TestCase):
    def test_without_jupyter_it_changes_nothing(self):
        # asked here, not at import: an earlier test module may have put the pack on sys.path since then
        if importlib.util.find_spec("jupyter_client"):
            self.skipTest("jupyter_client is installed here")
        self.assertFalse(pbquant_ext.patch_kernel_channels())

    def test_it_replaces_the_endless_poll_once(self):
        if not importlib.util.find_spec("jupyter_client"):
            self.skipTest("needs jupyter_client")
        from jupyter_client.channels import AsyncZMQSocketChannel

        original = AsyncZMQSocketChannel.get_msg
        try:
            self.assertTrue(pbquant_ext.patch_kernel_channels())
            patched = AsyncZMQSocketChannel.get_msg
            self.assertTrue(patched._pbquant_sliced)
            self.assertTrue(pbquant_ext.patch_kernel_channels())
            self.assertIs(AsyncZMQSocketChannel.get_msg, patched)
        finally:
            AsyncZMQSocketChannel.get_msg = original


APP_NOTEBOOK = {
    "nbformat": 4, "nbformat_minor": 5,
    "metadata": {"kernelspec": {"name": "pbquant", "display_name": "PBQuant Python 3", "language": "python"}},
    "cells": [
        {"cell_type": "markdown", "id": "m1", "metadata": {}, "source": "# App\nMath $a^2$ and a diagram-free page."},
        {"cell_type": "code", "id": "c1", "metadata": {}, "execution_count": None, "outputs": [], "source": (
            "import ipywidgets as w, plotly.graph_objects as go, plotly.io as pio\n"
            "from IPython.display import display\n"
            "print('template=' + str(pio.templates.default))\n"
            "out = w.Output()\n"
            "display(out)\n"
            "with out:\n"
            "    display(go.Figure(go.Scatter(y=[1, 3, 2])))\n")},
    ],
}


@unittest.skipUnless(_pack_ready(), "needs the pbquant pack (scripts/test_with_packs.py --ensure analysis,pbquant)")
class RealAppTest(unittest.TestCase):
    """A published app rendered by the real server (Voilà inside JupyterLab's server)."""

    RENDERS = 8  # without patch_kernel_channels about half of these never finished

    @classmethod
    def setUpClass(cls):
        cls.port_patch = mock.patch.object(config, "PORT", 9)  # no worker: these pages do not call it
        cls.port_patch.start()
        cls.info = pbquant.start()
        app = pbquant.work_dir() / "apps" / "runtime-test"
        app.mkdir(parents=True, exist_ok=True)
        (app / "app.ipynb").write_text(json.dumps(APP_NOTEBOOK), encoding="utf-8")

    @classmethod
    def tearDownClass(cls):
        pbquant.stop()
        cls.port_patch.stop()

    def _open(self, path, timeout=60):
        req = urllib.request.Request(f"http://127.0.0.1:{self.info['port']}{path}",
                                     headers={"Authorization": f"token {self.info['token']}"})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(req, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", "replace"), r.headers

    def test_an_app_with_a_figure_in_an_output_widget_always_finishes(self):
        for n in range(self.RENDERS):
            with self.subTest(render=n):
                status, page, _ = self._open("/voila/render/apps/runtime-test/app.ipynb?theme=light")
                self.assertEqual(status, 200)
                self.assertIn("voila_finish()", page)

    def test_the_app_page_is_ours_and_offline(self):
        _, page, _ = self._open("/voila/render/apps/runtime-test/app.ipynb?theme=light")
        origin = f"http://127.0.0.1:{self.info['port']}"
        external = {u for u in re.findall(r'https?://[^\s"\'<>)]+', page)
                    if not u.startswith(origin) and not re.match(r"https?://(www\.)?(w3\.org|purl\.org|creativecommons\.org)/", u)}
        self.assertEqual(external, set())
        self.assertIn("/voila/templates/pbquant/static/pbquant.css", page)
        self.assertIn('data-jp-theme-light="true"', page)
        self.assertIn('"fullMathjaxUrl": "null"', page)
        # the kernel took the theme of the URL for plotly's default template
        self.assertIn("template=plotly_white+pbquant", page)
        css = self._open("/voila/templates/pbquant/static/pbquant.css")[1]
        self.assertIn("--jp-layout-color0", css)

    def test_the_shell_page_sets_the_xsrf_cookie(self):
        _, _, headers = self._open("/pbquant/")
        self.assertTrue(any(c.startswith("_xsrf=") for c in headers.get_all("Set-Cookie") or []))


class FontChoice(unittest.TestCase):
    """The font chosen in the shell reaches plotly through JupyterLab's theme settings; the Voilà page and the
    JupyterLab skin read the same two CSS variables."""

    def _env(self, text):
        d = tempfile.mkdtemp()
        f = Path(d).joinpath(*pbqkernel._THEME_SETTING)
        f.parent.mkdir(parents=True)
        f.write_text(text, encoding="utf-8")
        return {"JUPYTER_CONFIG_DIR": d}

    def test_defaults_without_a_choice(self):
        self.assertEqual(pbqkernel.font({}), (pbqkernel.FONT, 1.0))
        self.assertEqual(pbqkernel.font({"JUPYTER_CONFIG_DIR": tempfile.mkdtemp()}), (pbqkernel.FONT, 1.0))
        self.assertEqual(pbqkernel.font(self._env('{"theme": "JupyterLab Dark"}')), (pbqkernel.FONT, 1.0))

    def test_the_saved_choice_is_read(self):
        stack = '"Georgia", "Segoe UI", Arial, Helvetica, sans-serif'
        env = self._env(json.dumps({"theme": "JupyterLab Dark", "overrides": {"ui-font-family": stack, "ui-font-size1": "15px"}}))
        self.assertEqual(pbqkernel.font(env), (stack, 1.25))
        lay = pbqkernel.layout("dark", *pbqkernel.font(env))
        self.assertEqual((lay["font"]["family"], lay["font"]["size"]), (stack, 15.0))

    def test_values_that_are_not_a_font_are_ignored(self):
        for ov in ({"ui-font-family": "x; } body { display: none", "ui-font-size1": "900px"}, {"ui-font-family": 3, "ui-font-size1": "1em"},
                   {"ui-font-family": "a" * 500}):
            self.assertEqual(pbqkernel.font(self._env(json.dumps({"overrides": ov}))), (pbqkernel.FONT, 1.0))
        self.assertEqual(pbqkernel.font(self._env('{ // edited by hand\n "overrides": {"ui-font-size1": "15px"} }')), (pbqkernel.FONT, 1.0))

    def test_the_skin_and_the_app_page_read_the_same_variables(self):
        css = (pbquant.PBQ_DIR / "theme" / "custom.css").read_text(encoding="utf-8")
        page = (pbquant.PBQ_DIR / "theme" / "voila.html.j2").read_text(encoding="utf-8")
        fonts = (LIB / "pbquant_ext" / "static" / "fonts.js").read_text(encoding="utf-8")
        for var in ("--pbq-ui-font", "--pbq-font-scale"):
            self.assertIn(f"var({var},", css)
            self.assertIn(var, page)
            self.assertIn(var, fonts)
        self.assertIn('"pbquant.font"', page)
        self.assertIn('"pbquant.font"', fonts)


class AssistantWiring(unittest.TestCase):
    def test_the_shell_reaches_the_assistant_through_the_proxy(self):
        with mock.patch.dict(os.environ, {"PERSONALBB_URL": "http://127.0.0.1:18150"}):
            self.assertEqual(pbquant_ext.target_url("assistant"), "http://127.0.0.1:18150/api/ai/pbq")
            self.assertEqual(pbquant_ext.target_url("assistant/forget"), "http://127.0.0.1:18150/api/ai/pbq/forget")
            self.assertEqual(pbquant_ext.target_url("projects"), "http://127.0.0.1:18150/api/pbq/projects")
            for bad in ("../ai/ask", "assistant/../x", "ai/ask?x", ""):
                with self.assertRaises(ValueError):
                    pbquant_ext.target_url(bad)
        self.assertEqual(pbquant_ext.STREAMED, {"assistant"})

    def test_every_command_of_the_menus_is_registered_by_the_shell(self):
        frames = (LIB / "pbquant_ext" / "static" / "frames.js").read_text(encoding="utf-8")
        ov = json.loads((pbquant.PBQ_DIR / "theme" / "overrides.json").read_text(encoding="utf-8"))
        menus = json.loads((pbquant.THEME_DIR / "labextension" / "schemas" / "pbquant" / "menus.json")
                           .read_text(encoding="utf-8"))["jupyter.lab.menus"]["main"]
        self.assertNotIn("@jupyterlab/mainmenu-extension:plugin", ov)  # the extension declares the menu, once
        used = {i["command"] for m in menus for i in m["items"] if "command" in i}
        used |= {i["command"] for i in ov["@jupyterlab/notebook-extension:panel"]["toolbar"]}
        used |= {i["command"] for i in ov["@jupyterlab/application-extension:context-menu"]["contextMenu"] if "command" in i}
        self.assertTrue({"pbquant:assistant", "pbquant:font", "pbquant:explain", "pbquant:fix", "pbquant:pql"} <= used)
        strings = json.loads((LIB / "pbquant_ext" / "static" / "i18n.json").read_text(encoding="utf-8"))
        for cmd in used:
            self.assertIn(f'["{cmd}", "cmd.', frames, cmd)
            key = re.search(r'\["' + re.escape(cmd) + r'", "(cmd\.[a-z_]+)"', frames).group(1)
            self.assertIn(key, strings)
            self.assertIn(key + "_hint", strings)

    def test_every_string_of_the_new_modules_exists_in_both_languages(self):
        strings = json.loads((LIB / "pbquant_ext" / "static" / "i18n.json").read_text(encoding="utf-8"))
        for name in ("assistant.js", "fonts.js"):
            src = (LIB / "pbquant_ext" / "static" / name).read_text(encoding="utf-8")
            for key in set(re.findall(r'\bt\((?:[^"()]*\? )?"([a-z]+\.[a-z0-9_]+)"', src)) | set(re.findall(r'"((?:asst|font)\.[a-z0-9_]+)"', src)):
                self.assertIn(key, strings, f"{name}: {key}")
                self.assertEqual(len(strings[key]), 2, key)


if __name__ == "__main__":
    unittest.main()
