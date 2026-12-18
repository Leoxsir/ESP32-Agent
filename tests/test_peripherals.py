import io
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

from forge.bench import Bench
from forge.peripherals import acceptance, bundle, generate, identify, plan, probe


def fixture(mpn="SHT31-DIS"):
    item=dict(id="temp",mpn=mpn,interface="I2C",category="sensor",function_ids=["read"],
              signals=[dict(name="SDA",direction="bidirectional"),dict(name="SCL",direction="in")])
    sensors=dict(sensors=[item],requirements=[dict(id="read",acceptance="compare with reference")])
    pins=dict(mcu=dict(mpn="ESP32-S3R8"),pins=[],peripheral_links=[])
    for i,name in enumerate(("SDA","SCL")):
        pins["pins"].append(dict(package_pin=20+i,pin_name="GPIO"+str(i),role="io",net=name))
        pins["peripheral_links"].append(dict(peripheral_id="temp",package_pin=20+i,net=name,signal=name))
    circuit=dict(peripheral_components=[dict(peripheral_id="temp",ref="U2")])
    return {k:dict(deliverable=v) for k,v in zip(("sensors","mcu_pins","circuit"),(sensors,pins,circuit))}


class PeripheralTests(unittest.TestCase):
    def setUp(self):
        self.spec=plan(fixture(),"fixture",1)
        self.test=probe(self.spec,dict(slot=0,arg=68,confirm=True))
        self.bench=Bench(lambda _:None)

    def test_family_signal_and_revision_binding(self):
        row=self.spec["rows"][0]
        self.assertEqual((self.spec["target"],row["ref"],row["gpios"],row["mode"]),("esp32s3","U2",[0,1],7))
        data=fixture()
        data["mcu_pins"]["deliverable"]["mcu"]["mpn"]="ESP8684"
        self.assertEqual(plan(data,"fixture",1)["target"],"esp32c2")
        self.assertNotEqual(plan(fixture(),"fixture",2)["token"],self.spec["token"])

    def test_dedicated_ambiguous_or_missing_pin_is_manual(self):
        for change in (dict(role="strap"),dict(role="memory"),dict(role="input_only"),
                       dict(gpio=2),dict(pin_name="unknown"),dict(net="different")):
            data=fixture()
            data["mcu_pins"]["deliverable"]["pins"][0].update(change)
            spec=plan(data,"fixture",1)
            self.assertEqual(spec["rows"][0]["mode"],0)
            with self.assertRaises(ValueError):
                probe(spec,dict(slot=0,arg=0,confirm=True))

    def test_all_interfaces_and_missing_spi_miso(self):
        for bus,category,names,mode in (("GPIO","LED",["A"],4),("GPIO","按键",["KEY"],2),
                ("ADC","sensor",["OUT"],3),("SPI","display",["MOSI","SCLK"],0),
                ("SPI","fixture",["MOSI","MISO","SCLK"],6),("UART","fixture",["RX","TX"],5)):
            item=dict(interface=bus,category=category,signals=[dict(name=n,direction="in") for n in names])
            links=[dict(signal=n,net=n,package_pin=i) for i,n in enumerate(names)]
            pins={str(i):dict(role="io",net=n,pin_name="GPIO"+str(i)) for i,n in enumerate(names)}
            self.assertEqual(identify(item,links,pins)[0],mode)

    def test_archive_separates_metadata_from_code(self):
        spec=plan(fixture('X"; #include "untrusted"'),"fixture",1)
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            generate(root,spec)
            with zipfile.ZipFile(io.BytesIO(bundle(root))) as archive:
                self.assertEqual(json.loads(archive.read("plan.json")),spec)
                self.assertIn(b"{1,0,1,-1}",archive.read("main/probes.h"))
                self.assertNotIn(b"untrusted",archive.read("main/probes.h"))
                self.assertIn(spec["token"].encode(),archive.read("main/main.c"))

    def test_explicit_address_and_confirmation(self):
        for slot,arg,confirm in ((False,68,True),(0,67,True),(0,68,False),(-1,68,True)):
            with self.assertRaises(ValueError):
                probe(self.spec,dict(slot=slot,arg=arg,confirm=confirm))
        bme=plan(fixture("BME280"),"fixture",1)
        self.assertEqual(probe(bme,dict(slot=0,arg=118,confirm=True))["mode"],8)

    def start(self):
        cmd=self.bench.begin("probe","esp32s3",probe=self.test)
        return "RESULT "+cmd[6:].strip()

    def test_fragmented_sht_and_replayed_responses(self):
        prefix=self.start()
        self.bench.feed(prefix+" 0 65536 0\n"+prefix+" 0 0\n")
        self.assertTrue(self.bench.pending())
        self.bench.feed(prefix+" 0 32768 ")
        self.bench.feed("32768\n")
        self.assertEqual(self.bench.test["temperature_c"],42.5)
        self.assertEqual(self.bench.test["humidity_pct"],50)
        current=self.start()
        self.bench.feed("RESULT incorrect 0 0 0 0 0 0\n")
        self.assertTrue(self.bench.pending())
        self.bench.feed(current+" 265 0\n")
        self.assertEqual(self.bench.test["status"],"failed")

    def test_report_requires_same_plan_success_and_human_evidence(self):
        def report(note):
            return acceptance(self.spec,dict(connection="log",port="PTY",baud=115200,
                bench=self.bench.snapshot()),[dict(status="通过",note=note)])
        self.bench.sample=dict(target="esp32s3",plan=self.spec["token"])
        with self.assertRaises(ValueError):
            report("no probe")
        self.bench.feed(self.start()+" 0 0 0\n")
        with self.assertRaises(ValueError):
            report("")
        self.assertTrue(report("fixture")["passed"])
        self.bench.sample["plan"]="other"
        with self.assertRaises(ValueError):
            report("wrong image")
