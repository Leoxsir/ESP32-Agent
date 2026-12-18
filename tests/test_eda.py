"""Offline checks. Never launch or close a real EDA window in the test suite."""
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from forge import eda
from forge.chat import ChatSession
from forge.engine import Engine
from forge.runtime import prepare_workspace
from forge.tools import Tools


class EdaTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = prepare_workspace(Path(tmp.name))
        self.project = self.root / "projects/demo"
        self.base = self.project / "hardware/eda"
        self.base.mkdir(parents=True)
        self.file = self.base / "样机 A.eprj2"
        self.file.write_text("original")
        binary = patch("forge.eda.executable", return_value="test-cli")
        binary.start()
        self.addCleanup(binary.stop)
        self.origin = "cli"
        self.target = None
        self.closed = []
        self.value = {"name": "demo", "boards": [{"name":"A","pcb":False,"schematic":True}]}

    def client(self, cli, *args):
        if args == ("doctor",):
            return {"connected":True, "versionMatch":True, "bridgeVersion":"fixture"}
        if args == ("mode", "query"):
            return {"mode":"OFFLINE"}
        if args == ("session", "list"):
            sessions = [{"origin":"user", "sessionId":"user"}]
            if self.target:
                sessions.append({"sessionId":"own", "origin":self.origin,
                                 "path":str(self.target), "headless":True})
            return sessions
        if args[0] == "open":
            self.assertEqual(args[-2:], ("--headless","true"))
            self.target = Path(args[2])
            self.assertNotEqual(self.target, self.file)
            self.target.write_text("editor saved")
            return {"sessionId":"own"}
        if args[0] == "invoke":
            self.assertEqual(args[2], "own")
            return self.value
        if args[:2] == ("session", "close"):
            self.closed.append(args[3])
            return {"sessionId":args[3], "status":"closed"}
        self.fail(args)

    def test_chat_inspects_copy_and_preserves_user_session(self):
        chat = ChatSession(self.root)
        with patch("forge.eda.call", side_effect=self.client):
            self.assertIn("OFFLINE", chat.send("/eda doctor")["text"])
            self.assertIn(self.file.name, chat.send("/eda list")["text"])
            response = chat.send("/eda inspect " + self.file.name)
        self.assertIn("PCB 无", response["text"])
        self.assertEqual(self.closed, ["own"])
        self.assertFalse(self.target.exists())
        self.assertEqual(self.file.read_text(), "original")

    def test_incomplete_result_still_closes_copy(self):
        self.value = {"ok":True}
        with patch("forge.eda.call", side_effect=self.client), self.assertRaises(RuntimeError):
            eda.inspect(self.project, self.file.name)
        self.assertEqual(self.closed, ["own"])

    def test_unowned_session_never_closed(self):
        self.origin = "user"
        with patch("forge.eda.call", side_effect=self.client), self.assertRaises(RuntimeError):
            eda.inspect(self.project, self.file.name)
        self.assertEqual(self.closed, [])

    def test_only_local_projects_and_no_custom_code(self):
        with patch("forge.eda.call") as call:
            for path in ("../other.eprj2", str(self.file), "missing.eprj3", ".env"):
                with self.assertRaises(ValueError):
                    eda.inspect(self.project, path)
            with self.assertRaises(TypeError):
                Tools(self.project, {}).execute({"name":"eda.doctor","args":{"cli":"other"}}, ["eda.doctor"])
            call.assert_not_called()

    def test_folder_project_retains_sibling_files_in_copy(self):
        folder = self.base/"board"
        folder.mkdir()
        source = folder/"board.eprj3"
        source.write_text("manifest")
        (folder/"page.esch2").write_text("page")
        with tempfile.TemporaryDirectory() as dest:
            copy = eda.snapshot(source, Path(dest))
            self.assertEqual((copy.parent/"page.esch2").read_text(), "page")
            self.assertFalse((copy.parent/self.file.name).exists())

    def test_cli_error_even_with_zero_exit(self):
        proc = subprocess.CompletedProcess([], 0, stdout=b'{"ok":false,"error":{"code":"ERROR"}}')
        with patch("forge.eda.subprocess.run", return_value=proc), self.assertRaises(RuntimeError):
            eda.doctor()

    def test_hardware_agent_must_request_approval(self):
        engine = Engine(self.root)
        call = {"name":"eda.inspect", "args":{"path":self.file.name}}
        with patch("forge.engine.make_provider") as factory, patch("forge.eda.call", side_effect=self.client):
            factory.return_value.complete.side_effect = [
                (json.dumps({"calls":[call]}), {}), ('{"calls":[],"deliverable":{}}', {})]
            rid = engine.create("inspect", workflow="esp32-sensor-design")["id"]
            run = engine.advance(rid)
            self.assertEqual(run["pending"]["call"], call)
            self.assertIsNone(self.target)
            engine.approve(rid)
            run = engine.advance(rid)
            self.assertEqual(self.closed, ["own"])
            self.assertEqual(run["pending"]["step"], "sensors_review")
            self.assertFalse(run["pending"]["validation"]["ready_for_review"])
