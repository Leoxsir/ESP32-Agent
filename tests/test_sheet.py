"""Offline schematic geometry and power-domain fixtures. No client required."""
import copy
import unittest

from forge import sheet
from forge.design_validation import validate_design
from forge.drawing import plan
from test_sensor_design import SensorFixtures


class SheetTests(unittest.TestCase):
    def layout(self, mapping, rails=None):
        devices = [dict(lcsc="C1", mpn="X", footprint="0603", pins=["1", "2"],
                        edges={"1": "left", "2": "right"}, vertical=False, inline=True,
                        bbox=dict(minX=-20, maxX=20, minY=-8.5, maxY=8.5), anchor=dict(x=-20,y=0))]
        circuit = dict(bom=[], components=[], design_blocks=[])
        circuit["sheet_input"] = dict(core="U1", rails=rails or {})
        for group, items in mapping.items():
            circuit["design_blocks"].append(dict(name=group, status="required", refs=list(items),
                                                  nets=list({n for pair in items.values() for n in pair})))
            for ref, nets in items.items():
                circuit["bom"].append(dict(ref=ref, mpn="X", lcsc="C1", footprint="0603"))
                pins = [dict(number=str(i), net=net) for i, net in enumerate(nets, 1)]
                circuit["components"].append(dict(ref=ref, pins=pins))
        original = copy.deepcopy(circuit)
        details = {}
        parts, region = plan(circuit, devices, details)
        self.assertEqual(original, circuit)
        for f in details.get("frames", []):
            self.assertGreaterEqual(f["x"], region["minX"])
            self.assertLessEqual(f["x"]+f["width"], region["maxX"])
            self.assertGreaterEqual(f["y"], region["minY"])
            self.assertLessEqual(f["y"]+f["height"], region["maxY"])
        return parts, details

    def test_independent_groups_and_contiguous_rails(self):
        mapping = {"power": {"C"+str(i): ("A", "B") for i in range(6)},
                   "clock": {"C7": ("A", "B")}}
        parts, sheet_data = self.layout(mapping, {"A":"Power", "B":"Ground"})
        self.assertEqual(len(sheet_data["frames"]), 2)
        self.assertEqual(len(sheet_data["flags"]), 6)
        self.assertEqual(len(sheet_data["links"]), 8)
        for p in parts:
            for pin in p["pins"]:
                flag = sheet_data["flags"][pin["bus"]]
                self.assertEqual(flag["net"],pin["net"])
                self.assertEqual(flag["x"],pin["endX"])
                self.assertEqual(pin["railY"],p["y"])
        for link in sheet_data["links"]:
            self.assertEqual(link["net"],sheet_data["flags"][link["bus"]]["net"])

    def test_facing_same_net_only(self):
        parts, info = self.layout({"reset_boot":{"R1":("V","EN"), "C1":("EN","0")}},
                                  {"V":"Power","0":"Ground"})
        self.assertEqual([t["net"] for t in info["traces"]], ["EN"])
        self.assertEqual(sum("trace" in p for c in parts for p in c["pins"]), 2)
        _, separate = self.layout({"power":{"R1":("V","EN")}, "debug":{"C1":("EN","0")}})
        self.assertEqual(separate["traces"], [])
        self.assertEqual(separate["flags"], [])

    def test_rails_require_approved_roles(self):
        approved = {"mcu":{"ref":"M1"}, "pins":[{"net":"GND","role":"io"},
                    {"net":"0V","role":"ground"}, {"net":"VANA","role":"supply"}]}
        self.assertEqual(sheet.reviewed({}, approved)["sheet_input"]["rails"],
                         {"0V":"Ground", "VANA":"Power"})
        approved["pins"].append({"net":"VANA","role":"ground"})
        with self.assertRaises(ValueError):
            sheet.reviewed({}, approved)

    def test_value_annotations(self):
        self.assertEqual(sheet.caption({"ratings":{"voltage":"16V","tolerance":"5%"}}),"16V  5%")
        self.assertEqual(sheet.caption({"ratings":"电感值:2nH;额定电流:900mA"}),"900mA")
        self.assertEqual(sheet.caption({"mpn":"unknown","footprint":"QFN"}),"QFN")


class ElectricalTests(SensorFixtures, unittest.TestCase):
    def check(self):
        a,b,c = self.docs
        return validate_design(c, "circuit", self.project, {
            "sensors":{"deliverable":a}, "mcu_pins":{"deliverable":b}})["errors"]

    def test_voltage_current_and_capacitor(self):
        domain = dict(net="VDD",min_mv=3000,nominal_mv=3300,max_mv=3600,peak_ma=500,
                      capacity_ma=600,bypass_refs=["C1"],source_ids=["M"])
        self.docs[2]["power_domains"] = [domain]
        self.assertEqual(self.check(), [])
        domain.update(nominal_mv=5000, peak_ma=700, bypass_refs=["R1"])
        errors = str(self.check())
        for item in ("标称电压","峰值电流","未跨接"):
            self.assertIn(item, errors)
        self.docs[2]["power_domains"] = []
        self.assertIn("覆盖全部", str(self.check()))

    def test_clock_must_be_part_of_block(self):
        self.docs[1]["pins"][0]["role"] = "clock"
        block = next(b for b in self.docs[2]["design_blocks"] if b["name"]=="clock")
        block.update(status="required", nets=["VDD"])
        self.assertIn("clock 遗漏 MCU 网络 SDA", str(self.check()))
