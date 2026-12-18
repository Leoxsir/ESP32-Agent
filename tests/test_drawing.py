"""No live EDA, account, or real design approval required."""
import unittest
from unittest.mock import patch
from forge.drawing import compare, plan, draw
from test_sensor_design import SensorFixtures


class DrawingTests(SensorFixtures, unittest.TestCase):
    def approved(self):
        with patch("forge.engine.make_provider", return_value=self.provider()):
            rid = self.create()["id"]
            for _ in range(3):
                self.engine.advance(rid)
                self.engine.approve(rid)
            return self.engine.advance(rid)

    @patch("forge.drawing.generate")
    def test_waiting_approval_is_not_permission_to_draw(self, generate):
        run = self.engine.advance(self.create()["id"])
        with self.assertRaises(ValueError):
            draw(self.engine, "demo", run["id"], 0)
        generate.assert_not_called()

    @patch("forge.drawing.generate")
    def test_recheck_revision_and_source_before_creating(self, generate):
        run = self.approved()
        with self.assertRaises(ValueError):
            draw(self.engine, "demo", run["id"], 1)
        (self.project/"sources/M.txt").write_text("changed")
        with self.assertRaises(ValueError):
            draw(self.engine, "demo", run["id"], 0)
        generate.assert_not_called()

    @patch("forge.drawing.generate")
    def test_reuse_report_and_reject_revised_run(self, generate):
        run = self.approved()
        generate.return_value = {"matched": True}
        args = self.engine, "demo", run["id"], 0
        first = draw(*args)
        self.assertEqual(draw(*args), first)
        self.engine.revise(run["id"], "change", "circuit")
        with self.assertRaises(ValueError):
            draw(*args)
        generate.assert_called_once()

    def test_dont_recreate_incomplete_project(self):
        run = self.approved()
        def interrupted(circuit, out, name):
            (out/"created.json").write_text("{}")
            raise RuntimeError("interrupt")
        with patch("forge.drawing.generate", side_effect=interrupted) as generate:
            with self.assertRaises(RuntimeError):
                draw(self.engine, "demo", run["id"], 0)
            with self.assertRaises(ValueError):
                draw(self.engine, "demo", run["id"], 0)
            generate.assert_called_once()

    def test_layout_blocks_wrong_symbol_or_mpn(self):
        circuit = self.docs[2]
        devices = [dict(footprint=b['footprint'], lcsc=b['lcsc'], mpn=b['mpn'], pins=[p['number'] for p in c['pins']],
                        bbox=dict(minX=-20,maxX=20,minY=-5,maxY=5))
                   for b,c in zip(circuit['bom'],circuit['components'])]
        parts, region = plan(circuit, devices)
        self.assertEqual(len(parts), 5)
        self.assertGreater(region['maxX'],region['minX'])
        devices[0]['footprint'] = "wrong"
        with self.assertRaisesRegex(ValueError, '封装'):
            plan(circuit, devices)
        devices[0]['footprint'] = circuit['bom'][0]['footprint']
        devices[0]['pins'].pop()
        with self.assertRaises(ValueError):
            plan(circuit, devices)
        devices[0]['mpn'] = "other"
        with self.assertRaisesRegex(ValueError, '型号'):
            plan(circuit, devices)

    def test_compare_uses_exported_endpoints_including_nc(self):
        circuit = self.docs[2]
        net = {"components":{}}
        for b, c in zip(circuit["bom"],circuit["components"]):
            net["components"][c["ref"]] = dict(props={"Designator":c["ref"],"Supplier Part":b["lcsc"],
                "Manufacturer Part":b["mpn"]},pinInfoMap={p["number"]:dict(p) for p in c["pins"]})
        self.assertTrue(compare(circuit, net)["matched"])
        pins = net["components"]["S1"]["pinInfoMap"]
        pins["1"]["net"] = ""
        self.assertIn("S1.1", compare(circuit, net)["errors"][0])
        circuit["components"][1]["pins"][0]["net"] = None
        self.assertTrue(compare(circuit, net)["matched"])
        del pins["1"]
        self.assertFalse(compare(circuit, net)["matched"])
        net["components"]["U1"]["props"]["Supplier Part"] = "wrong"
        self.assertIn("Supplier Part", compare(circuit, net)["errors"][0])


class LayoutTests(unittest.TestCase):
    def test_network_grouping_and_clearance(self):
        devices = [dict(lcsc="C1", mpn="X", footprint="0603", pins=["1", "2"],
                        bbox=dict(minX=-20, maxX=20, minY=-5, maxY=5), vertical=False)]
        circuit = dict(bom=[], components=[])
        for prefix in "RC":
            for i in range(20):
                ref = prefix + str(i)
                circuit["bom"].append(dict(ref=ref, lcsc="C1", mpn="X", footprint="0603"))
                circuit["components"].append(dict(ref=ref, pins=[
                    dict(number="1", net="OUT"+str(i)), dict(number="2", net="GND")]))
        parts, region = plan(circuit, devices)
        self.assertEqual(len(parts), 40)
        self.assertEqual(parts[0]["pins"], parts[1]["pins"])
        self.assertLessEqual(region["maxX"] - region["minX"], 1350)
        self.assertLessEqual(region["maxY"] - region["minY"], 850)
        for i, a in enumerate(parts):
            for b in parts[:i]:
                self.assertTrue(abs(a["x"]-b["x"]) >= 210 or abs(a["y"]-b["y"]) >= 80)
        circuit["bom"].reverse()
        self.assertEqual(plan(circuit, devices), (parts, region))
        devices[0]["bbox"]["maxY"] = 900
        with self.assertRaisesRegex(ValueError, "单图页"):
            plan(circuit, devices)
