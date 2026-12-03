"""PBQuant front-end fixes that live in files other programs read (Voilà's template, JupyterLab's extension folder).

 * pbq/theme/voila.html.j2 gives the outputs Voilà renders from JSON the `setData` method plotly's renderer calls.
 * pbq/theme/labextension is a JupyterLab extension written by hand: it declares the "Project" menu in a settings
   schema, the one road on which JupyterLab does not merge the menu twice (and warn about every item)."""
import _isolation  # noqa: F401  (first: pins the state and data dirs to a temp folder)

import json
import re
import unittest
from pathlib import Path

from personalbb_worker import pbquant

THEME = Path(pbquant.THEME_DIR)
EXT = THEME / "labextension"


class VoilaTemplateTest(unittest.TestCase):
    def test_cell_outputs_get_set_data(self):
        text = (THEME / "voila.html.j2").read_text(encoding="utf-8")
        block = re.search(r"\{%- block html_head_js_logs -%\}(.*?)\{%- endblock html_head_js_logs -%\}", text, re.S)
        self.assertIsNotNone(block, "the block that runs before Voilà's bundle")
        body = block.group(1)
        self.assertIn("{{ super() }}", body)  # Voilà's own log helpers stay
        self.assertIn('script[type="application/vnd.voila.cell-output+json"]', body)
        self.assertIn('"setData"', body)
        self.assertIn("JSON.parse = parse", body)  # put back once the outputs are rendered
        self.assertNotRegex(body, r"https?://")  # nothing from the internet


class LabExtensionTest(unittest.TestCase):
    def setUp(self):
        self.pkg = json.loads((EXT / "package.json").read_text(encoding="utf-8"))
        self.schema = json.loads((EXT / "schemas" / self.pkg["name"] / "menus.json").read_text(encoding="utf-8"))

    def test_package_is_what_jupyterlab_loads(self):
        build = self.pkg["jupyterlab"]["_build"]
        entry = (EXT / build["load"]).read_text(encoding="utf-8")
        # the container is registered under the package name and exports the module package.json names
        self.assertIn(f'window._JUPYTERLAB["{self.pkg["name"]}"]', entry)
        self.assertIn(f'"{build["extension"]}"', entry)
        # the plugin id is "<package>:<schema file>": JupyterLab reads a schema only for a registered plugin
        self.assertIn(f'id: "{self.pkg["name"]}:menus"', entry)
        self.assertNotRegex(entry, r"https?://")

    def test_project_menu(self):
        menus = self.schema["jupyter.lab.menus"]["main"]
        self.assertEqual([m["label"] for m in menus], ["Project"])
        self.assertEqual(menus[0]["rank"], 0)  # before File
        commands = [i["command"] for i in menus[0]["items"] if "command" in i]
        self.assertEqual(len(commands), len(set(commands)))
        self.assertTrue(all(c.startswith("pbquant:") for c in commands))
        for c in ("pbquant:management-center", "pbquant:snapshot", "pbquant:revert", "pbquant:publish", "pbquant:export"):
            self.assertIn(c, commands)

    def test_menu_is_declared_once(self):
        """While overrides.json still carries the menu (the server does not install the extension yet) the two copies
        must be the same; once the extension is installed the block must be gone, or JupyterLab shows the items twice."""
        overrides = json.loads((THEME / "overrides.json").read_text(encoding="utf-8"))
        old = overrides.get("@jupyterlab/mainmenu-extension:plugin", {}).get("menus")
        installs = "labextension" in Path(pbquant.__file__).read_text(encoding="utf-8")
        if installs:
            self.assertIsNone(old, "remove the menu from overrides.json: the extension declares it")
        else:
            self.assertEqual(old, self.schema["jupyter.lab.menus"]["main"])


if __name__ == "__main__":
    unittest.main()
