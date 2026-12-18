"""The four-pad fixture checks workflow logic only, never real chip pin assignments."""
import hashlib
import unittest
from unittest.mock import patch

from forge import chips, catalog
from forge.design_validation import validate_design
from forge.chat import ChatSession
from test_sensor_design import SensorFixtures


class FamilyTests(SensorFixtures, unittest.TestCase):
    def pins(self):
        return validate_design(self.docs[1], "pins", self.project,
                               {"sensors": {"deliverable": self.docs[0]}})["errors"]

    def circuit(self):
        return validate_design(self.docs[2], "circuit", self.project,
                               {"sensors": {"deliverable": self.docs[0]},
                                "mcu_pins": {"deliverable": self.docs[1]}})["errors"]

    def select(self, mpn):
        phase = self.docs[1]
        phase["mcu"]["mpn"] = phase["candidates"][0]["mpn"] = mpn
        source = phase["sources"][0]
        path = self.project / source["path"]
        path.write_text("Synthetic workflow fixture " + mpn)
        source["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()

    def test_every_catalogue_part_can_enter_review(self):
        for mpn, profile in chips.MODELS.items():
            with self.subTest(mpn=mpn):
                self.select(mpn)
                self.docs[0]["target_series"] = chips.series(mpn)
                self.assertEqual(self.pins(), [])
                self.assertEqual(chips.document_key(mpn), profile[0])
                self.assertIn(mpn, [row["mpn"] for row in chips.select(mpn)["items"]])

    def test_variant_locks_and_unknown_model(self):
        self.select("ESP32-C61HF4")
        self.docs[0]["target_series"] = "ESP32-C6"
        self.assertIn("偏离已批准芯片系列", self.pins())
        self.docs[0].pop("target_series")
        self.docs[0]["target_mpn"] = "ESP32-C61HR2"
        self.assertIn("偏离已批准订购型号", self.pins())
        self.docs[0].pop("target_mpn")
        self.select("ESP32-TEST-ONLY")
        self.assertEqual(self.pins(), [])
        self.select("ESP32-P4")
        self.assertIn("系列名", str(self.pins()))

    def test_nearby_names_do_not_share_evidence(self):
        self.assertFalse(chips.matches_title("ESP32-S31", "ESP32-S3"))
        self.assertFalse(chips.matches_title("ESP32-C61", "ESP32-C6"))
        self.assertFalse(chips.matches_title("ESP32-S3R8", "ESP32-S3"))
        self.assertEqual(chips.document_key("esp32-c2"), "ESP8684")
        self.assertEqual(chips.document_key("ESP32-PICO-V3"), "ESP32-PICO")
        self.select("ESP32-C6FH4")
        self.docs[1]["sources"][0]["url"] = chips.PDFS["ESP32-S3"]
        self.assertIn("手册系列", str(self.pins()))
        self.docs[1]["pin_budget"]["available_gpio"] = 23
        self.assertIn("超过目录总量", str(self.pins()))

    def test_manual_required_without_verified_url(self):
        with patch("forge.catalog.download") as download:
            for name in ("ESP32-E22", "ESP32-H21HF4", "ESP32-H4HR2", "ESP32-S3-UNKNOWN"):
                with self.assertRaises(ValueError):
                    catalog.datasheet(self.project, name)
            download.assert_not_called()
        session = ChatSession(self.root, project="demo")
        self.assertIn("ESP8684H4X", session.command("/chips ESP32-C2"))
        self.assertNotIn("ESP32-C61", session.command("/chips ESP32-C6"))

    def test_symbol_missing_pad(self):
        source = self.docs[2]["sources"][1]
        path = self.project / source["path"]
        path.write_text(path.read_text() + "\nPad 1  SDA\nPad 2  SCL\nPad 3  VDD")
        source["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
        self.assertIn("符号脚号", str(self.circuit()))
        path.write_text(path.read_text() + "\nPad 4  GND")
        source["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
        self.assertEqual(self.circuit(), [])

    def test_invalid_roles_and_short(self):
        pins = self.docs[1]["pins"]
        pins[0]["role"] = "input_only"
        pins[1]["role"] = "memory"
        pins[2]["net"] = "GND"
        errors = str(self.pins())
        for issue in ("仅输入", "专用脚", "电源与地短接", "占用限制"):
            self.assertIn(issue, errors)

    def test_usb_requires_pair_and_block(self):
        pins = self.docs[1]["pins"]
        pins[0]["role"] = "usb_dp"
        self.assertIn("USB 须成对", str(self.pins()))
        pins[1].update(role="usb_dm", net=pins[0]["net"])
        self.assertIn("USB 差分对短接", str(self.pins()))

    def test_approved_package_and_required_blocks(self):
        self.docs[2]["bom"][0]["footprint"] = "wrong"
        self.docs[2]["components"][0]["pins"][0]["name"] = "changed"
        self.docs[2]["design_blocks"][0]["nets"] = ["absent"]
        self.docs[1]["mcu"]["required_blocks"].append("rf")
        errors = str(self.circuit())
        for issue in ("封装", "名称", "未关联实际网络", "遗漏 MCU 网络", "不得跳过"):
            self.assertIn(issue, errors)
