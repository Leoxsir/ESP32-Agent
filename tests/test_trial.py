"""Offline safeguards for imported engineering runs and independent readback."""
import hashlib
import unittest
from unittest.mock import patch

from forge import drawing, trial, schematic_api as api
from forge.design_validation import validate_design, circuit_trial_errors
from forge.projects import write_json
from test_sensor_design import SensorFixtures


class TrialTests(SensorFixtures, unittest.TestCase):
    def test_strict_approval_keeps_holds_and_missing_manual(self):
        a, b, c = self.docs
        upstream = dict(sensors=dict(deliverable=a), mcu_pins=dict(deliverable=b))
        c["blocking_items"] = trial.HOLDS
        c["bom"][-1]["source_ids"] = ["L"]
        strict = validate_design(c, "circuit", self.project, upstream)
        self.assertFalse(strict["ready_for_review"])
        self.assertEqual(len(strict["errors"]), 2)
        self.assertEqual(circuit_trial_errors(c, self.project, upstream), [])
        c["components"][0]["pins"][0]["net"] = "GND"
        self.assertTrue(circuit_trial_errors(c, self.project, upstream))

    def test_wrong_binding_and_unrecognized_holds_stop_import(self):
        path = self.project/"artifacts"
        digest = hashlib.sha256(b"{}").hexdigest()
        write_json(path/"environment-C1/circuit.json", dict(b1_sha256=digest, status="draft_C1",
                   production_ready=False, blocking_items=["unknown"]))
        prior = path/"environment-B1"/(digest[:16]+".json")
        write_json(prior, {"modified":True})
        with self.assertRaisesRegex(ValueError, "B1"):
            trial.start(self.engine, "demo")
        prior.write_bytes(b"{}")
        with self.assertRaisesRegex(ValueError, "阻塞"):
            trial.start(self.engine, "demo")

    @patch("forge.drawing.generate")
    def test_import_cannot_approve_or_redraw_changed_snapshot(self, generate):
        results = {k:dict(deliverable=d, human_reviewed=False)
                   for k,d in zip(("sensors","mcu_pins","circuit"), self.docs)}
        with patch("forge.trial.snapshots", return_value=(results, "a")):
            rid = trial.start(self.engine, "demo")["run_id"]
        with self.assertRaises(ValueError):
            drawing.draw(self.engine, "demo", rid, 0)
        with patch("forge.trial.snapshots", return_value=(results, "b")):
            with self.assertRaisesRegex(ValueError, "变更"):
                drawing.draw(self.engine, "demo", rid, 0, cloud=True)
        generate.assert_not_called()
        generate.return_value = {"matched":True}
        with patch("forge.trial.snapshots", return_value=(results, "a")):
            for _ in range(2):
                drawing.draw(self.engine, "demo", rid, 0, cloud=True)
        generate.assert_called_once()
        self.assertTrue(generate.call_args.kwargs["cloud"])

    def test_independent_read_catches_missing_wires_nc_and_annotations(self):
        c = dict(bom=[dict(ref="U1", lcsc="C1", mpn="TEST")],
                 components=[dict(ref="U1", pins=[dict(number="1", net="A"),dict(number="2", net=None)])])
        pins = dict(a=dict(number="1", net="A"), b=dict(number="2", net=""))
        props = {"Designator":"U1", "Supplier Part":"C1", "Manufacturer Part":"TEST"}
        netlist = dict(projectId="p", components=dict(u=dict(props=props, pinInfoMap=pins)))
        details = dict(nc=[["U1","2"]], frames=1, texts=1, flags=0)
        responses = {api.OPEN:True, api.READ_PAGE:True, api.EXPORT:netlist, api.DRC:[], api.CLOUD_DETAILS:details}
        ctx = dict(page=dict(projectId="p"))
        with patch("forge.drawing.editor") as editor, patch("forge.drawing.save_preview"):
            editor.return_value.__enter__.return_value = lambda op, data: responses[op]
            for net, nc, texts, ok in (("A",True,1,True),("",True,1,False),("A",False,1,False),("A",True,0,False)):
                pins["a"]["net"] = net
                details.update(nc=[["U1","2"]] if nc else [], texts=texts)
                report = dict(projectId="p", matched=True, layout=dict(flags=0, frames=1, labels=0))
                result = drawing.read_cloud(None, c, self.project, ctx, {}, report)
                self.assertEqual(result["matched"], ok)

    def test_qfn_normalization_preserves_variant(self):
        for other in ("QFN-32(5x5)", "QFN32 5×5 mm"):
            self.assertTrue(drawing.same_package("QFN32 5x5 mm", other))
        for other in ("QFN-32(5x6)", "QFN-33(5x5)", "VQFN-32(5x5)", "QFN-32(5x5)-EP", ""):
            self.assertFalse(drawing.same_package("QFN32 5x5 mm", other))

    def test_cloud_generation_writes_once_then_reads_in_another_session(self):
        from contextlib import contextmanager
        import base64
        pages = []
        page = dict(projectId="p", doc="test")
        part = dict(ref="U1", pins=[dict(number="1", net="VDD")])
        circuit = dict(bom=[dict(ref="U1", lcsc="C1", mpn="TEST")],
                       library=[dict(LCSC="C1")], components=[part])
        props = {"Designator":"U1", "Supplier Part":"C1", "Manufacturer Part":"TEST"}
        netlist = dict(projectId="p", components=dict(u=dict(props=props, pinInfoMap={
            "a":dict(number="1", net="VDD")})))
        responses = {api.CREATE:"p", api.PREFLIGHT:[], api.OPEN:True, api.PAGE:page, api.EXPORT:netlist,
                     api.PLACE:dict(ref="U1", count=1, branches=[], wires=[]), api.CLOUD_CANVAS:True,
                     api.SAVE_CLOUD:True, api.READ_PAGE:True, api.DRC:[], api.OVERLAP:dict(
                         pageUuid="test", checkedCount=1, overlaps=[], uncheckedComponents=[]),
                     api.CLOUD_DETAILS:dict(nc=[], frames=0, texts=0, flags=0),
                     api.PREVIEW:base64.b64encode(b"\x89PNG\r\n\x1a\n").decode()}

        @contextmanager
        def session(cli):
            calls = []
            pages.append(calls)
            def invoke(op, data):
                calls.append(op)
                return responses[op]
            yield invoke

        with patch("forge.drawing.editor", session), patch("forge.drawing.eda.executable", return_value="test"), \
                patch("forge.drawing.eda.doctor", return_value=dict(mode="ONLINE", version="test")), \
                patch("forge.drawing.plan", return_value=([part], {})):
            with self.assertRaises(ValueError):
                drawing.generate(circuit, self.project, "test")
            report = drawing.generate(circuit, self.project, "test", cloud=True)
        self.assertTrue(report["reopened"]["matched"])
        self.assertEqual(len(pages), 2)
        self.assertEqual(pages[0].count(api.CREATE), 1)
        self.assertLess(pages[0].index(api.CLOUD_CANVAS), pages[0].index(api.SAVE_CLOUD))
        self.assertEqual(pages[1], [api.OPEN, api.READ_PAGE, api.EXPORT, api.CLOUD_DETAILS, api.DRC, api.PREVIEW])
