import csv
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from forge import peripherals
from scripts import environment_pins as b1
from scripts import environment_review as a1


class PinReviewTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = b1.ROOT/"docs/environment-pins.csv"

    def test_physical_pins_and_reserved(self):
        pins = b1.read_pins(self.path)
        self.assertEqual(len(pins),33)
        self.assertEqual([p["gpio"] for p in pins if p["role"]=="strap"],[2,8,9])
        self.assertEqual([p["gpio"] for p in pins if p["role"]=="debug"],[20,21])
        self.assertEqual(sum(p["role"]=="nc" for p in pins),6)
        self.assertEqual([p["net"] for p in pins[24:26]],["USB_DM","USB_DP"])

    def test_bad_matrix(self):
        with self.path.open(encoding="utf-8") as file:
            rows = list(csv.reader(file))
        for pin,column,value in [(4,9,"1"),(19,4,"VCC"),(26,4,"USB_DM"),(33,1,"32"),(18,8,"io")]:
            with self.subTest(pin=pin):
                changed = [row[:] for row in rows]
                changed[pin][column]=value
                path = self.root/"pins.csv"
                with path.open("w",newline="",encoding="utf-8") as file:
                    csv.writer(file).writerows(changed)
                with self.assertRaises(ValueError):
                    b1.read_pins(path)

    def test_review_not_approved_and_probe_pins(self):
        base=self.root/"projects/test"
        (base/"contracts").mkdir(parents=True)
        (base/"contracts/protocol.json").write_text('{"version":1,"transport":{"baud":115200}}')
        raw=b"test evidence ESP32-C3FH4X"
        digest=b1.hashlib.sha256(raw).hexdigest()
        (base/"sources").mkdir()
        (base/"sources"/(digest+".pdf")).write_bytes(raw)
        sources=[dict(id=k,kind="manufacturer",url="https://example.org/manual",title="fixture",
                      locator=k,path="sources/"+digest+".pdf",sha256=digest,retrieved_at="fixture")
                 for k in ["C1","C12","C15","C16","C17","C24","C25","C26","C31","S1","S13"]]
        with patch.object(a1,"PDF_SHA",digest),patch.object(b1,"PDF_SHA",digest),patch.object(b1,"references",return_value=sources):
            result=b1.build(self.root,"test")
        self.assertFalse(result["human_reviewed"])
        self.assertTrue(result["validation"]["ready_for_review"])
        data=result["deliverable"]
        mode,gpios=peripherals.identify(result["sensors"]["sensors"][0],data["peripheral_links"],
                                      {p["package_pin"]:p for p in data["pins"]})
        self.assertEqual((mode,gpios),(8,[0,1]))
        self.assertFalse((self.root/".forge/state.sqlite").exists())

    def test_replaced_manual(self):
        folder=self.root/"sources"
        folder.mkdir()
        (folder/"index.json").write_text("[]")
        model="ESP32-C3"
        key=b1.hashlib.sha256((b1.catalog.MANUALS[model]+b1.MANUALS[model][1]).encode()).hexdigest()
        (folder/(key+".pdf")).write_bytes(b"replaced")
        with self.assertRaisesRegex(ValueError,"版本"):
            b1.references(self.root)
