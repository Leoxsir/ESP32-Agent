import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from forge.engine import Engine
from forge.tools import Tools
from forge.providers import ProviderError
from forge.chat import ChatSession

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

    def test_resume_provider_failure_after_approved_task(self):
        steps = [{"id":"probe", "kind":"agent", "role":"integration", "title":"联调"}]
        (self.root / "workflows/full-stack.json").write_text(json.dumps({"steps":steps}))
        request = {"calls":[{"name":"tasks.run","args":{"task":"protocol_check"}}]}
        with patch("forge.engine.make_provider") as factory:
            complete = factory.return_value.complete
            complete.side_effect = [(json.dumps(request), {}), ProviderError("模拟掉线"),
                                    ('{"calls":[],"deliverable":{"ok":true}}', {})]
            rid = self.create()["id"]
            self.engine.advance(rid)
            self.engine.approve(rid)
            failed = self.engine.advance(rid)
            self.assertTrue(failed["retryable"])
            self.assertEqual(self.engine.advance(rid)["status"], "failed")
            self.assertEqual(complete.call_count, 2)
            recovered = Engine(self.root).advance(rid, retry_model=True)
            self.assertEqual(recovered["status"], "completed")
            self.assertNotIn("error", recovered)
            self.assertEqual(complete.call_args_list[1].args[0], complete.call_args_list[2].args[0][:-1])
            events = self.engine.store.events(rid)
            self.assertEqual(sum(e["kind"] == "tool.result" for e in events), 1)
            self.assertEqual(sum(e["kind"] == "model.retry" for e in events), 1)

    def test_chat_can_resume_malformed_output_without_consuming_round(self):
        chat = ChatSession(self.root)
        with patch("forge.engine.make_provider") as factory:
            factory.return_value.complete.side_effect = [
                ("invalid", {}), ('{"calls":[],"deliverable":{}}', {}),
                ('{"calls":[],"deliverable":{}}', {})]
            rid = chat.send("/run test")["run_id"]
            self.assertEqual(self.engine.store.get(rid)["round"], 0)
            chat.send("/resume")
            run = self.engine.store.get(rid)
            self.assertEqual(run["status"], "waiting_approval")
            self.assertEqual(run["index"], 2)
            self.assertFalse(run.get("retryable"))

    def test_oversized_read_keeps_audit_log_and_latest_result(self):
        steps = [{"id":"read", "kind":"agent", "role":"hardware", "title":"资料", "context_limit":10000}]
        (self.root / "workflows/full-stack.json").write_text(json.dumps({"steps":steps}))
        (self.root / "projects/demo/manual.txt").write_text("测" * 12000)
        calls = [{"name":"files.read","args":{"path":"manual.txt","limit":n}} for n in (12000, 100)]
        with patch("forge.engine.make_provider") as factory:
            complete = factory.return_value.complete
            complete.side_effect = [(json.dumps({"calls":calls}), {}),
                                    ('{"calls":[],"deliverable":{}}', {})]
            run = self.engine.advance(self.create()["id"])
            self.assertEqual(run["status"], "completed")
            messages = complete.call_args.args[0]
            self.assertIn("omitted", json.loads(messages[3]["content"])["result"])
            self.assertEqual(json.loads(messages[4]["content"])["result"]["content"], "测" * 100)
            events = self.engine.store.events(run["id"])
            reads = [e["data"]["result"] for e in events if e["kind"] == "tool.result"]
            self.assertEqual(len(reads[0]["content"]), 12000)

    def test_model_retry_never_replays_interrupted_operation(self):
        run = self.create()
        run.update(status="failed", retryable=True, in_flight={"name":"tasks.run"})
        self.engine.store.save(run)
        with patch("forge.engine.make_provider") as factory:
            self.assertEqual(self.engine.advance(run["id"], retry_model=True)["status"], "failed")
            factory.assert_not_called()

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
