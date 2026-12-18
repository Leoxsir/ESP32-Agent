import csv
import json
from pathlib import Path
import tempfile
import unittest

from scripts import environment_circuit as circuit


class CircuitTests(unittest.TestCase):
    def setUp(self):
        self.pins=circuit.read_pins(circuit.ROOT/"docs/environment-pins.csv")
        self.library=circuit.read_table("library.csv")
        self.wires=circuit.read_table("wiring.csv")

    def build(self):
        return circuit.compile_circuit(self.pins,self.library,self.wires)

    def test_export_and_non_release(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)/"draft"
            circuit.export(folder)
            data=json.loads((folder/"circuit.json").read_text())
            self.assertFalse(data["production_ready"])
            self.assertTrue(data["blocking_items"])
            self.assertEqual(len(data["nets"]),24)
            for name,count in [("parts",38),("nets",145),("purchase-review",21)]:
                with (folder/(name+".csv")).open(encoding="utf-8-sig") as f:
                    rows=list(csv.DictReader(f))
                self.assertEqual(len(rows),count)
            self.assertEqual(sum(int(r["Qty"]) for r in rows),38)
            with self.assertRaises(FileExistsError):
                circuit.export(folder)

    def test_usb_cc_and_orientation(self):
        j=next(r for r in self.wires if r["Ref"]=="J1")
        original=j["PinNets"]
        for before,after in [("B6:DP_CONN","B6:DM_CONN"),("B5:CC2","B5:CC1"),("B8:NC","B8:GND")]:
            j["PinNets"]=original.replace(before,after)
            with self.assertRaisesRegex(ValueError,"USB-C"):
                self.build()

    def test_wrong_pad(self):
        next(p for p in self.library if p["MPN"]=="ESP32-C3FH4X")["PadNumbers"]="1 2"
        with self.assertRaisesRegex(ValueError,"焊盘"):
            self.build()

    def test_wrong_part(self):
        next(r for r in self.wires if r["Ref"]=="R1")["LCSC"]="C23345"
        with self.assertRaisesRegex(ValueError,"物料编号"):
            self.build()

    def test_power_and_sensor_faults(self):
        for ref,index,net in [("U3",8,"NC"),("U3",5,"VIN5"),("U2",4,"VDD3V3"),("C7",1,"VDD3V3"),
                              ("R10",1,"I2C_SDA"),("SW1",0,"BOOT_N")]:
            with self.subTest(ref=ref):
                row=next(r for r in self.wires if r["Ref"]==ref)
                old=row["PinNets"]
                values=old.split()
                values[index]=net
                row["PinNets"]=" ".join(values)
                with self.assertRaises(ValueError):
                    self.build()
                row["PinNets"]=old

    def test_missing_endpoint(self):
        data=self.build()
        next(n for n in data["nets"] if n["name"]=="GND")["endpoints"].pop()
        with self.assertRaisesRegex(ValueError,"遗漏"):
            circuit.check_wiring(data)
