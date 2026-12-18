import hashlib
import json
import unittest
import zipfile
from unittest.mock import patch

from forge import assurance
from forge.chat import ChatSession
from test_sensor_design import SensorFixtures


class AssuranceTests(SensorFixtures, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.session = ChatSession(self.root, project="demo")
        self.rid = self.create()["id"]
        self.session.run_id = self.rid
        self.session.save()
        self.sample = dict(board="A2", fixture="DMM", test="rail", conditions="idle",
                           unit="V", firmware="a"*64, low="3.2", high="3.4", raw="3.2,3.4\n3.5")

    def request(self, **data):
        return assurance.action(self.engine, "demo", self.session.id,
                                dict({"run_id":self.rid, "revision":0}, **data))

    def approved(self):
        with patch("forge.engine.make_provider", return_value=self.provider()):
            for _ in range(3):
                self.engine.advance(self.rid)
                self.engine.approve(self.rid)
            return self.engine.advance(self.rid)

    def test_approval_and_changed_artifact(self):
        self.assertEqual(self.request()["score"], 0)
        run = self.approved()
        report = self.request()
        self.assertEqual(report["score"], 60, report["rows"])
        self.assertEqual(report["calls"], 3)
        (self.project/run["artifacts"]["mcu_pins"]["path"]).write_bytes(b"{}")
        self.assertLess(self.request()["score"], 50)

    def test_lab_export_and_integrity(self):
        self.approved()
        report = self.request(op="record", **self.sample)
        self.assertEqual(report["lab"][0]["failures"], 1)
        with zipfile.ZipFile(self.project/self.request(op="export")["path"]) as z:
            for line in z.read("SHA256SUMS").decode().splitlines():
                sha, name = line.split()
                self.assertEqual(hashlib.sha256(z.read(name)).hexdigest(), sha)
            saved = json.loads(z.read("evidence.json"))
            self.assertFalse(saved["production_ready"])
            self.assertEqual(saved["lab"][0]["raw"], self.sample["raw"])
        next(self.project.rglob("*_measurement.json")).unlink()
        self.assertEqual(self.request()["invalid"], 1)
        self.assertFalse(self.request()["lab"])

    def test_reject_invalid(self):
        for data in (dict(revision=True), dict(run_id="a"*12), dict(selected="../other"),
                     dict(op="budget",limit=True), dict(op="budget",limit=-1)):
            with self.assertRaises(ValueError):
                self.request(**data)
        for invalid in (dict(raw="NaN"),dict(high="1e800"),dict(low="5"),dict(firmware="bad")):
            with self.assertRaises(ValueError):
                self.request(op="record", **dict(self.sample, **invalid))

    def test_retry_with_new_budget(self):
        self.request(op="budget", limit=0)
        with patch("forge.engine.make_provider",return_value=self.provider()):
            self.assertTrue(self.engine.advance(self.rid)["retryable"])
            report = self.request(op="budget",limit=1)
            self.assertEqual(report["calls"],0)
            self.assertEqual(report["failures"][0]["step"], "sensors")
            self.assertEqual(self.engine.advance(self.rid,retry_model=True)["status"], "waiting_approval")
            self.assertEqual(self.request()["calls"],1)

    def test_policy_and_dependencies(self):
        from forge.operations import schedule
        self.assertEqual([s["id"] for s in schedule([dict(id="b",needs=["a"]),dict(id="a",needs=[])])],["a","b"])
        for graph in ([dict(id="a",needs=["a"])],[dict(id="a",needs=["b"])],[dict(id="a",needs=[]),dict(id="b")]):
            with self.assertRaises(ValueError):
                schedule(graph)
        path = self.root/"config/tools.json"
        cfg = json.loads(path.read_text())
        path.write_text(json.dumps(dict(cfg,design_call_limit=4,disabled_tools=["chips.list"])))
        run = self.create()
        self.assertNotIn("chips.list",run["routing"]["hardware"]["tools"])
        self.assertEqual(run["call_limit"],4)

    def test_serial_audit(self):
        from forge.serial_console import SerialConsoles
        serial = SerialConsoles(self.root)
        with patch("forge.serial_console.list_ports",return_value=dict(ports=[dict(device="FAKE9")])):
            serial.reserve("demo","FAKE9")
            with self.assertRaises(ValueError):
                serial.reserve("demo","FAKE9")
            serial.release("FAKE9")
        rows = self.request()["ports"]
        self.assertEqual([r["action"] for r in rows],["下载释放","下载冲突","下载预留"])
        self.assertNotIn("FAKE9",str(rows))

    def test_board_snapshot_and_candidate_selection(self):
        self.approved()
        base = self.project/"artifacts"/self.rid
        for name in ("route-0-aaaaaaaaaaaa", "route-0-bbbbbbbbbbbb"):
            folder = base/name
            folder.mkdir()
            (folder/"snapshot.epcb2").write_bytes(b"pcb")
            (folder/"preflight.json").write_text(json.dumps(dict(blockers=[], manual=[],
                pcb_sha256=hashlib.sha256(b"pcb").hexdigest())))
        with patch("forge.preflight.review",side_effect=lambda out:dict(blockers=[],manual=[])):
            self.assertEqual(self.request()["score"],60)
            self.assertEqual(self.request(selected=name)["score"],85)
            (folder/"snapshot.epcb2").write_bytes(b"stale")
            self.assertEqual(self.request(selected=name)["score"],60)

    def test_firmware_match_and_decimal_bound(self):
        from forge.projects import Projects
        build = dict(action="build", ok=True, files={"0x10000":dict(sha256="a"*64)},
                     version="fixture", target="esp32c3", path="/private/not-for-export")
        Projects(self.root).archive("demo",self.session.id,"outputs","idf-build.json",json.dumps(build))
        row = self.request(op="record", **dict(self.sample,raw="3.40000000000000001"))["lab"][0]
        self.assertEqual(row["failures"],1)
        self.assertEqual(row["builds"][0]["target"],"esp32c3")
        self.assertNotIn("/private",str(row))

    def test_same_project_history_and_revised_version(self):
        from forge.projects import Projects
        self.approved()
        project = Projects(self.root)
        for chip in ("TEST-MCU","ESP32-C3"):
            project.archive("demo",self.session.id,"outputs","diagnosis.json",
                            json.dumps(dict(chip=chip, events=dict(i2c=4))))
        history = self.request()["history"]
        self.assertEqual(len(history),1)
        self.engine.revise(self.rid, "test", "sensors")
        with self.assertRaises(ValueError):
            self.request(op="record", **self.sample)
        self.assertEqual(self.request(revision=1)["score"],0)
