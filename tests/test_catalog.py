"""Offline fixtures for live lookups, project isolation and PDF indexing."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from forge import catalog
from forge.chat import ChatSession
from forge.runtime import prepare_workspace
from forge.tools import Tools


class CatalogTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.workspace = prepare_workspace(Path(tmp.name))
        self.project = self.workspace / "projects/demo"
        self.tools = Tools(self.project, {})
        self.session = ChatSession(self.workspace, project="demo")

    def test_approval_and_input_checks(self):
        for name in ("parts.search", "datasheet.fetch"):
            self.assertTrue(self.tools.registry[name]["gated"])
            with self.assertRaises(ValueError):
                self.tools.execute({"name": name}, [])
        for query, page in [("", 1), ("part", True), ("part", 101)]:
            with self.assertRaises(ValueError):
                catalog.search(self.project, query, page)
        with patch("forge.catalog.download") as download:
            with self.assertRaises(ValueError):
                catalog.datasheet(self.project, "https://example.org/sample.pdf")
            download.assert_not_called()

    @patch("forge.catalog.eda.executable", return_value="cli")
    @patch("forge.catalog.eda.doctor", return_value={"mode": "OFFLINE"})
    @patch("forge.catalog.editor")
    def test_offline(self, editor, *_):
        with self.assertRaisesRegex(ValueError, "在线"):
            catalog.search(self.project, "BME280")
        editor.assert_not_called()

    @patch("forge.catalog.eda.executable", return_value="cli")
    @patch("forge.catalog.eda.doctor", return_value={"mode": "HALF_OFFLINE"})
    @patch("forge.catalog.editor")
    def test_live_result_and_hash_checks(self, editor, *_):
        invoke = editor.return_value.__enter__.return_value
        item = dict(lcsc="C92489", mpn="BME280", maker="Bosch", footprint="LGA-8",
                    url="https://item.szlcsc.com/datasheet/example", symbol=True, land=True, description="")
        invoke.side_effect = lambda *args: dict(items=[item.copy()], more=True, skipped=[])
        reply = self.session.command("/parts --page 2 bme280")
        self.assertIn("精确命中", reply)
        self.assertIn("/parts --page 3", reply)
        self.assertEqual(invoke.call_args.args[1]["page"], 2)
        with self.assertRaisesRegex(ValueError, "编号不一致"):
            catalog.search(self.project, "C123")
        source = catalog.search(self.project, "C92489")["items"][0]["source"]
        self.assertEqual(len(self.tools.search_sources("C92489")["hits"]), 1)
        (self.project / source["path"]).write_text("changed")
        with self.assertRaisesRegex(ValueError, "摘录"):
            catalog.search(self.project, "C92489")
        self.assertFalse(self.tools.search_sources("C92489")["hits"])
        (self.project / source["original"]).write_text("changed")
        with self.assertRaisesRegex(ValueError, "原始"):
            catalog.search(self.project, "C92489")

    @patch("forge.catalog.download", return_value=b"%PDF-fixture")
    def test_page_index(self, download):
        pages = [SimpleNamespace(extract_text=lambda: "BME280"),
                 SimpleNamespace(extract_text=lambda: "humidity")]
        module = SimpleNamespace(PdfReader=lambda f: SimpleNamespace(pages=pages))
        with patch.dict(sys.modules, {"pypdf": module}):
            with self.assertRaises(ValueError):
                catalog.datasheet(self.project, "ESP32-S3")
            self.assertIn("2 段", self.session.command("/datasheet bme280"))
            self.assertIn("第 2 页", self.session.command("/search humidity"))
            catalog.datasheet(self.project, "BME280")
        self.assertEqual(len(json.loads((self.project / "sources/index.json").read_text())), 2)
