"""Local paths and the user name never leave in error texts: manifest.redact (spaced user names, quoted paths), the
manifest `error` of with_recipe / attach, the ASK tool error ("falhou: …") and the MCP bridge's error answers.
No network, no model."""

from _isolation import TMP as _TMP  # noqa: F401  (must come before personalbb_worker)

import json
import os
import unittest
from pathlib import PureWindowsPath
from unittest import mock

from personalbb_worker import ai, manifest, mcp

USER = "John Smith"
HOME = f"C:\\Users\\{USER}"
FILE = f"{HOME}\\AppData\\Local\\PersonalBB\\state\\x.sqlite"


def _as_user(name=USER, home=HOME):
    env = mock.patch.dict(os.environ, {"USERNAME": name, "USER": name})
    # PureWindowsPath: on a POSIX runner Path("C:\Users\x").name is the whole string, not the user folder
    hm = mock.patch.object(manifest.Path, "home", return_value=PureWindowsPath(home))
    return env, hm


class RedactTest(unittest.TestCase):
    def setUp(self):
        for p in _as_user():
            p.start()
            self.addCleanup(p.stop)

    def clean(self, text):
        out = manifest.redact(text)
        for part in ("John", "Smith", "john", "smith"):
            self.assertNotIn(part, out, text)
        return out

    def test_spaced_user_name_in_a_path(self):
        self.assertEqual(self.clean("C:/Users/John Smith/AppData/x.json falhou"), "<caminho/path> falhou")
        self.assertEqual(self.clean(f"abrir {FILE} falhou"), "abrir <caminho/path> falhou")
        self.assertEqual(self.clean("/Users/John Smith/Library/x.db locked"), "<caminho/path> locked")

    def test_quoted_paths_keep_their_spaces_inside(self):
        msg = str(OSError(2, "No such file or directory", FILE))  # [Errno 2] …: 'C:\\Users\\John Smith\\…'
        self.assertEqual(self.clean(msg), "[Errno 2] No such file or directory: '<caminho/path>'")
        self.assertEqual(manifest.redact('falhou: "C:\\Program Files\\PersonalBB\\python.exe" (código 1)'),
                         'falhou: "<caminho/path>" (código 1)')

    def test_user_name_outside_a_path_and_other_words(self):
        self.assertEqual(self.clean("usuário John Smith sem acesso"), "usuário <usuário/user> sem acesso")
        self.assertEqual(manifest.redact("Johnson & Johnson"), "Johnson & Johnson")  # not a whole-word match of the name
        self.assertIsNone(manifest.redact(None))

    def test_single_word_user_and_unquoted_paths(self):
        for p in _as_user("hypirx", "C:\\Users\\hypirx"):
            p.start()
            self.addCleanup(p.stop)
        self.assertEqual(manifest.redact("C:\\Users\\hypirx\\x.json e \\\\?\\C:\\Users\\hypirx\\y"), "<caminho/path> e <caminho/path>")
        self.assertEqual(manifest.redact("owner HYPIRX"), "owner <usuário/user>")

    def test_manifest_error_of_with_recipe_and_attach(self):
        def boom():
            raise OSError(13, "Permission denied", FILE)
        out = manifest.with_recipe({}, boom)
        self.clean(out["manifest"]["error"])
        self.assertIn("PermissionError", out["manifest"]["error"])
        tag = next(iter(manifest.FLOWS))
        with mock.patch.object(manifest, "for_response", side_effect=OSError(2, "No such file or directory", FILE)):
            m = manifest.attach("/api/x", {"contract": tag})["manifest"]
        self.assertFalse(m["complete"])
        self.clean(m["error"])

    def test_ask_tool_error_text(self):
        for exc in (OSError(2, "No such file or directory", FILE), ValueError(f"arquivo {FILE} inválido")):
            with mock.patch.object(ai, "api_get", side_effect=exc):
                res, ev = ai._exec_tool({"name": "api_get", "id": "t1", "input": {"path": "/api/news"}},
                                        {"allow_portfolio": False}, 1)
            self.assertTrue(res["is_error"])
            self.assertIn("falhou:", res["content"])
            self.assertIn("<caminho/path>", res["content"])
            self.clean(res["content"])
            self.clean(ev["error"])

    def test_mcp_error_answers(self):
        cases = ((OSError(2, "No such file or directory", FILE), RuntimeError, 500),
                 (ValueError(f"arquivo {FILE} inválido"), mcp.HttpError, 400))
        for exc, kind, status in cases:
            with mock.patch.object(ai, "api_get", side_effect=exc):
                with self.assertRaises(kind) as cm:
                    mcp.h_get({"path": "/api/news"})
            self.clean(str(cm.exception))
            self.assertEqual(mcp._status_of(cm.exception), status)
            if isinstance(cm.exception, mcp.HttpError):
                self.clean(json.dumps(cm.exception.payload))
        with mock.patch.object(ai, "api_get", side_effect=ValueError("sem caminho")):  # nothing to clean: as it was
            with self.assertRaises(ValueError) as cm:
                mcp.h_get({"path": "/api/news"})
        self.assertNotIsInstance(cm.exception, mcp.HttpError)


if __name__ == "__main__":
    unittest.main()
