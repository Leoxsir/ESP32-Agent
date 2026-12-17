import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from forge.engine import Engine
from forge.tools import Tools

ROOT = Path(__file__).resolve().parent.parent


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        for name in ("config", "workflows", "projects"):
            shutil.copytree(ROOT / name, self.root / name, ignore=shutil.ignore_patterns("artifacts", "__pycache__"))
        self.engine = Engine(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def create(self):
        return self.engine.create("ESP32 full stack integration")

    def test_full_workflow_requires_reviews_and_real_offline_check(self):
        r = self.create()
        r = self.engine.advance(r["id"])
        self.assertEqual((r["status"], r["index"]), ("waiting_approval", 2))
        self.assertFalse(r["results"]["hardware"]["deliverable"]["verified"])
        unchanged = self.engine.advance(r["id"])
        self.assertEqual(unchanged["index"], 2)
        self.engine.approve(r["id"])
        r = self.engine.advance(r["id"])
        self.assertEqual((r["status"], r["index"]), ("waiting_approval", 5))
        self.assertIn("argv", r["pending"]["task"])
        self.engine.approve(r["id"])
        r = self.engine.advance(r["id"])
        self.assertEqual(r["status"], "completed")
        self.assertTrue(r["results"]["protocol"]["passed"])
        event_count = len(self.engine.store.events(r["id"]))
        self.engine.advance(r["id"])
        self.assertEqual(event_count, len(self.engine.store.events(r["id"])))
        self.assertEqual(len(list((self.root / "projects/demo/artifacts" / r["id"]).glob("*.json"))), 8)

    def test_failed_protocol_stops_downstream(self):
        fixture = self.root / "projects/demo/fixtures/serial.jsonl"
        fixture.write_text('{}\n')
        r = self.create()
        self.engine.advance(r["id"])
        self.engine.approve(r["id"])
        self.engine.advance(r["id"])
        self.engine.approve(r["id"])
        r = self.engine.advance(r["id"])
        self.assertEqual(r["status"], "failed")
        self.assertNotIn("integration", r["results"])
        self.assertTrue(any(e["kind"] == "tool.result" and e["data"]["result"].get("passed") is False for e in self.engine.store.events(r["id"])))

    def test_rejection_is_terminal(self):
        r = self.create()
        self.engine.advance(r["id"])
        self.engine.reject(r["id"])
        self.assertEqual(self.engine.advance(r["id"])["status"], "rejected")
        with self.assertRaises(ValueError):
            self.engine.approve(r["id"])

    def test_role_tool_approval_is_durable_and_executed_once(self):
        steps = {"steps": [{"id": "debug", "kind": "agent", "role": "integration", "title": "联调"}]}
        (self.root / "workflows/full-stack.json").write_text(json.dumps(steps))
        class Fake:
            def complete(self, messages):
                if not any(m["role"] == "assistant" for m in messages):
                    return json.dumps({"calls": [{"name": "tasks.run", "args": {"task": "protocol_check"}}]}), {}
                return json.dumps({"calls": [], "deliverable": {"done": True}}), {}
        with patch("forge.engine.make_provider", return_value=Fake()):
            r = self.create()
            r = self.engine.advance(r["id"])
            self.assertEqual(r["pending"]["type"], "tool")
            self.assertFalse(any(e["kind"] == "tool.result" for e in self.engine.store.events(r["id"])))
            # New engine simulates restarting the application between review and execution.
            engine = Engine(self.root)
            engine.approve(r["id"])
            r = engine.advance(r["id"])
            self.assertEqual(r["status"], "completed")
            self.assertIsNone(r["pending"])
            results = [e for e in engine.store.events(r["id"]) if e["kind"] == "tool.result"]
            self.assertEqual(len(results), 1)

    def test_interrupted_action_is_never_replayed(self):
        r = self.create()
        r["in_flight"] = {"name": "tasks.run", "args": {"task": "protocol_check"}}
        r["status"] = "running"
        self.engine.store.save(r)
        r = self.engine.advance(r["id"])
        self.assertEqual(r["status"], "failed")
        self.assertEqual(self.engine.store.events(r["id"])[-1]["kind"], "run.created")

    def test_malformed_model_action_does_not_execute(self):
        class Fake:
            def complete(self, _):
                return '{"calls":[{"name":"shell","args":{"cmd":"rm"}}]}', {}
        with patch("forge.engine.make_provider", return_value=Fake()):
            r = self.create()
            r = self.engine.advance(r["id"])
            self.assertEqual(r["status"], "failed")
            self.assertFalse(any(e["kind"] == "tool.result" for e in self.engine.store.events(r["id"])))

    def test_workspace_lock_blocks_second_writer(self):
        with self.engine.locked():
            with self.assertRaises(ValueError):
                Engine(self.root).advance(self.create()["id"])

    def test_path_and_symlink_escape_and_source_write_blocked(self):
        root = self.root / "projects/demo"
        tools = Tools(root, {})
        for path in ("../../config/providers.json", "/etc/passwd", ".env"):
            with self.assertRaises(ValueError):
                tools.read(path)
        (root / "outside").symlink_to(self.root / "config", target_is_directory=True)
        with self.assertRaises(ValueError):
            tools.read("outside/providers.json")
        with self.assertRaises(ValueError):
            tools.write("host/program.py", "print(1)")
        tools.write("artifacts/test.txt", "evidence")
        with self.assertRaises(FileExistsError):
            tools.write("artifacts/test.txt", "overwrite")

    def test_unconfigured_task_and_serial_are_blocked(self):
        tools = Tools(self.root / "projects/demo", {})
        with self.assertRaises(ValueError):
            tools.task("shell")
        with self.assertRaises(ValueError):
            tools.capture("/dev/unknown")

    def test_project_traversal_rejected(self):
        with self.assertRaises(ValueError):
            self.engine.create("goal", "../../")


if __name__ == "__main__":
    unittest.main()
