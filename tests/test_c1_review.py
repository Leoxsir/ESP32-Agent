import copy
import json
from pathlib import Path
import tempfile
import unittest

from forge import c1_review, part_review, refinement
from forge.projects import Projects, write_json
from scripts import environment_circuit as circuit


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.data = circuit.compile_circuit(circuit.read_pins(circuit.ROOT/"docs/environment-pins.csv"),
                                            circuit.read_table("library.csv"), circuit.read_table("wiring.csv"))

    def test_budget_and_non_release(self):
        result = c1_review.review(self.data)
        self.assertEqual(result["counts"]["block"], 0)
        self.assertEqual(result["counts"]["review"], 4)
        self.assertFalse(result["production_ready"])
        self.assertFalse(result["assumptions"]["measured"])
        self.assertEqual(result["metrics"]["input_ma_at_4v5"], 431.37)
        self.assertEqual(result["metrics"]["l2_drop_mv"], 27)
        self.assertEqual(result["metrics"]["crystal_load_pf"], 12)
        self.assertEqual(result["metrics"]["en_tau_ms"], 10)
        self.assertEqual(result["metrics"]["cin_upper_uf"], 12)

    def test_faults_are_separate_from_design_estimates(self):
        for ref,value,rule in (("C11","12pF","晶体与负载"), ("R5","1k","启动与复位"),
                               ("R1","10k","USB-C 数据与 CC"), ("L1","10uH","降压外围")):
            with self.subTest(ref=ref):
                data = copy.deepcopy(self.data)
                next(x for x in data["bom"] if x["ref"]==ref)["value"] = value
                self.assertIn(rule,[x["name"] for x in c1_review.review(data)["checks"] if x["status"]=="block"])

    def test_wrong_pins_and_power(self):
        self.data["power_domains"][0]["peak_ma"] = 1100
        pins = next(x for x in self.data["components"] if x["ref"]=="U1")["pins"]
        next(p for p in pins if p["number"]=="25")["net"]="USB_DP"
        next(p for p in pins if p["number"]=="1")["net"]="GND"
        issues = [x["name"] for x in c1_review.review(self.data)["checks"] if x["status"]=="block"]
        for rule in ("无线禁用边界","USB-C 数据与 CC","端点与网络","主电源与采样","F1 标称余量"):
            self.assertIn(rule,issues)

    def test_reject_other_mcu(self):
        self.data["mcu_mpn"]="ESP32-S3"
        with self.assertRaises(ValueError):
            c1_review.review(self.data)

    def test_interrupted_revision_cannot_use_original_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            projects = Projects(Path(tmp))
            base = Path(tmp)/"projects/demo/artifacts/test"
            out = base/"refinement"
            write_json(out/"changes.json",[])
            self.data["sources"]=[]
            with self.assertRaisesRegex(ValueError,"未完成"):
                refinement.electrical_report(projects,"demo",{"circuit":{"deliverable":self.data}},
                                             base,out,"artifacts/test","fixture")

    def test_normalize_exact_model_and_units(self):
        mpn="CC0603KRX7R9BB104"
        text="\n".join([mpn,"Case Code (EIA / mm) 0603 / 1608","Capacitance 0.1 uF",
                        "T\u200bolerance 10%","Voltage DC 50 VDC","Temp. Coefficient X7R"])
        specs=part_review.yageo_specs(text,mpn)
        item=next(b for b in self.data["bom"] if b["ref"]=="C3")
        part_review.verify_specs(specs,item)
        with self.assertRaises(ValueError):
            part_review.yageo_specs(text,mpn+"X")
        with self.assertRaises(ValueError):
            part_review.yageo_specs(text+"\nTolerance 5%",mpn)
        with self.assertRaises(ValueError):
            part_review.verify_specs(dict(specs,Capacitance="0.1nF"),item)

    def test_export_includes_offline_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp)/"draft"
            circuit.export(out)
            self.assertEqual(json.loads((out/"electrical.json").read_text()),c1_review.review(self.data))
