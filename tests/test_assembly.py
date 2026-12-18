"""Deterministic offline assembly expansion and bounded schematic repairs."""
import copy
import json
import unittest
from unittest.mock import patch

from forge.assembly import expand
from forge.drawing import verify, design_rules, plan
from forge import schematic_api as api
from test_sensor_design import SensorFixtures


class AssemblyTests(SensorFixtures, unittest.TestCase):
    def compact(self):
        data = copy.deepcopy(self.docs[2])
        groups = {}
        for item, comp in zip(data.pop("bom"), data.pop("components")):
            ref = item.pop("ref")
            group = groups.setdefault(item["lcsc"], dict(item, instances=[]))
            instance = dict(ref=ref)
            if ref != "U1":
                group["pin_names"] = {p["number"]:p["name"] for p in comp["pins"]}
                instance["connections"] = {p["number"]:p["net"] for p in comp["pins"]}
            group["instances"].append(instance)
        del data["nets"]
        return dict(data, assembly=list(groups.values()))

    def test_compile_repeated_parts(self):
        data = self.compact()
        result = expand(data, self.docs[1])
        self.assertEqual(result["bom"], self.docs[2]["bom"])
        self.assertEqual(result["nets"], self.docs[2]["nets"])
        self.assertIn("U1.1", result["report_markdown"])
        self.assertNotIn("assembly", result)
        self.assertIn("assembly", data)

    def test_reject_ambiguous_inputs(self):
        data = self.compact()
        with self.assertRaises(ValueError):
            expand(dict(data, nets=[]), self.docs[1])
        data["assembly"][0]["instances"][0]["connections"] = {}
        with self.assertRaises(ValueError):
            expand(data, self.docs[1])
        data = self.compact()
        del data["assembly"][-1]["instances"][0]["connections"]["1"]
        with self.assertRaises(ValueError):
            expand(data, self.docs[1])

    def test_compiled_report_is_reviewed(self):
        data = self.compact()
        self.docs[2].clear()
        self.docs[2].update(data)
        with patch("forge.engine.make_provider", return_value=self.provider()):
            rid = self.create()["id"]
            for _ in range(2):
                self.engine.advance(rid)
                self.engine.approve(rid)
            run = self.engine.advance(rid)
        self.assertTrue(run["pending"]["validation"]["ready_for_review"])
        self.assertIn("逐网端点", run["pending"]["report"])

    def test_grid_and_page(self):
        c = self.docs[2]
        devices = [dict(lcsc=b["lcsc"], mpn=b["mpn"], footprint=b["footprint"],
                        pins=[p["number"] for p in comp["pins"]], anchor=dict(x=0,y=0),
                        bbox=dict(minX=-20,maxX=20,minY=-8.5,maxY=8.5))
                   for b,comp in zip(c["bom"],c["components"])]
        parts, region = plan(c, devices)
        self.assertGreater(region["minY"], 0)
        self.assertTrue(all(p["x"]%5 == p["y"]%5 == 0 for p in parts))


class RepairTests(SensorFixtures, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.circuit = self.docs[2]
        self.ctx = {"page": {"projectId": "new"}}
        self.netlist = dict(projectId="new", components={})
        for item, comp in zip(self.circuit["bom"], self.circuit["components"]):
            props = {"Designator": comp["ref"], "Supplier Part": item["lcsc"], "Manufacturer Part": item["mpn"]}
            self.netlist["components"][comp["ref"]] = dict(props=props, pinInfoMap={p["number"]:dict(p) for p in comp["pins"]})
        self.pin = self.netlist["components"]["R1"]["pinInfoMap"]["1"]
        self.pin["net"] = "BAD"
        self.wires = {("R1","1"): dict(id="owned", net="BAD", line=[0,0,50,0])}
        self.calls = []

    def invoke(self, op, args):
        self.calls.append(op)
        if op == api.EXPORT:
            return self.netlist
        if op == api.REPAIR:
            self.assertEqual(args["wire"]["id"], "owned")
            self.pin["net"] = args["wire"]["expected"]
            return dict(id="replacement", net=self.pin["net"])
        self.assertEqual(op, api.PERSIST)
        return True

    def check(self, invoke=None):
        with patch("forge.drawing.time.sleep"):
            return verify(invoke or self.invoke, self.ctx, self.circuit, self.wires, self.project)

    def test_correct_once_and_recheck(self):
        self.assertTrue(self.check()["matched"])
        self.assertEqual(self.calls, [api.EXPORT]*3+[api.REPAIR,api.PERSIST,api.EXPORT])
        before = json.loads((self.project/"before-repair.json").read_text())
        self.assertEqual(before["components"]["R1"]["pinInfoMap"]["1"]["net"], "BAD")

    def test_never_repair_unowned_or_structural_difference(self):
        self.wires[("R1","1")]["net"] = "different"
        self.assertFalse(self.check()["matched"])
        self.wires[("R1","1")]["net"] = "BAD"
        self.netlist["components"]["U1"]["props"]["Supplier Part"] = "C999"
        self.assertFalse(self.check()["matched"])
        self.assertNotIn(api.REPAIR, self.calls)

    def test_single_retry_and_wrong_project(self):
        def unchanged(op,args):
            result = self.invoke(op,args)
            self.pin["net"] = "BAD"
            return result
        self.assertFalse(self.check(unchanged)["matched"])
        self.assertEqual(self.calls.count(api.REPAIR), 1)
        self.netlist["projectId"] = "other"
        with self.assertRaises(RuntimeError):
            self.check()

    def test_delayed_snapshot_is_not_repaired(self):
        def delayed(op, args):
            if self.calls:
                self.pin["net"] = "SDA"
            return self.invoke(op, args)
        self.assertTrue(self.check(delayed)["matched"])
        self.assertEqual(self.calls, [api.EXPORT, api.EXPORT])

    def test_no_connect_is_not_a_label_repair(self):
        self.circuit["components"][3]["pins"][0]["net"] = None
        self.assertFalse(self.check()["matched"])
        self.assertNotIn(api.REPAIR, self.calls)

    def test_drc_independent_from_connectivity(self):
        for response, status in [(True,"unavailable"), ([], "clean"), ([{"type":"warn","rule":"test"}],"review")]:
            self.assertEqual(design_rules(lambda *a: response, self.ctx)["status"], status)
