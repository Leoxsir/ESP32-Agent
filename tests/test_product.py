import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from forge.bench import Bench
from forge.product import configure,generate,dashboard
from forge.product_client import command


class ProductTests(unittest.TestCase):
    def setUp(self):
        self.spec=dict(target="esp32c6",token="demo",run="fixture",revision=1,rows=[
            dict(ref="U1",slot=0,mpn="SHT31-DIS",gpios=[4,5],mode=7),
            dict(ref="SW1",slot=1,mpn="switch",gpios=[0],mode=2),
            dict(ref="U2",slot=2,mpn="BME280",gpios=[1,2],mode=8),
            dict(ref="ADC",slot=3,mpn="input",gpios=[6],mode=3)])
        self.options=dict(period=2000,channels=[dict(slot=0,address=68),dict(slot=1)])
        self.cfg=configure(self.spec,self.options)
        self.reports=[]
        self.b=Bench(self.reports.append)

    def test_dashboard_contains_only_selected_display_and_protocol_fields(self):
        page=dashboard(self.cfg)
        payload=page.split("const cfg=",1)[1].split(";\n",1)[0]
        self.assertEqual(json.loads(payload),dict(transport="serial",**{k:self.cfg[k] for k in ("id","target","channels","period")}))
        self.assertNotIn("BME280",page)
        self.assertNotIn("__FORGE_CONFIG__",page)
        self.assertNotIn("<script src=",page)

    def test_dashboard_labels_are_data(self):
        self.cfg["channels"][0]["mpn"]="温度</script><script>unexpected()</script>"
        page=dashboard(self.cfg)
        self.assertEqual(page.count("</script>"),1)
        self.assertEqual(json.loads(page.split("const cfg=",1)[1].split(";\n",1)[0])["channels"],self.cfg["channels"])

    def test_deterministic_config_and_exclusions(self):
        self.assertEqual(self.cfg["excluded"],["U2","ADC"])
        reversed_opts=dict(self.options,channels=self.options["channels"][::-1])
        self.assertEqual(self.cfg,configure(self.spec,reversed_opts))
        self.assertNotEqual(self.cfg["id"],configure(self.spec,dict(self.options,period=3000))["id"])
        self.assertNotEqual(self.cfg["id"],configure(dict(self.spec,token="new"),self.options)["id"])

    def test_reject_unsafe_selection(self):
        for channels in ([],[dict(slot=0)],[dict(slot=0,address=70)],[dict(slot=2)],
                         [dict(slot=True)],[dict(slot=1)]*2,[dict(slot=1,address=68)]):
            with self.assertRaises(ValueError):
                configure(self.spec,dict(period=1000,channels=channels))
        for period in (True,1,60001,1000.2):
            with self.assertRaises(ValueError):
                configure(self.spec,dict(self.options,period=period))
        self.spec["rows"][1]["gpios"]=[4]
        with self.assertRaises(ValueError):
            configure(self.spec,self.options)

    def test_shared_bus_distinct_addresses(self):
        self.spec["rows"][1].update(mode=7,gpios=[4,5])
        self.options["channels"][1]["address"]=68
        with self.assertRaises(ValueError):
            configure(self.spec,self.options)
        self.options["channels"][1]["address"]=69
        self.assertEqual(len(configure(self.spec,self.options)["channels"]),2)

    def test_source_contains_only_selected_channels(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)
            generate(folder,self.cfg)
            self.assertEqual(json.loads((folder/"product.json").read_text()),self.cfg)
            board=(folder/"main/board.h").read_text()
            self.assertIn("{7,4,5,68}",board)
            self.assertIn("{2,0,-1,0}",board)
            self.assertNotIn("BME280",board)
            self.assertNotIn("run_probe",(folder/"main/inputs.h").read_text())
            self.assertTrue((folder/"client.py").is_file())
            self.assertEqual((folder/"dashboard.html").read_text(encoding="utf-8"),dashboard(self.cfg))

    def start(self,period=None):
        line=self.b.begin("product",target=self.cfg["target"],config=self.cfg,period=period)
        self.seq=self.b.test["seq"]
        self.assertEqual(line,command(self.seq,self.cfg["id"],period)+"\n")
        self.assertEqual(json.loads(line)["payload"]["plan"],self.cfg["id"])

    def send(self,i,typ,**extra):
        payload=dict(app="forge_product",target="esp32c6",plan=self.cfg["id"],
                     uptime_ms=i,reply_to=self.seq,period_ms=2000,channels=2)
        payload.update(extra)
        line=json.dumps(dict(version=1,type=typ,timestamp_ms=i,seq=i,payload=payload))
        self.b.feed(line[:15])
        self.b.feed(line[15:]+"\n")

    def test_only_matching_complete_sample_passes(self):
        self.start()
        self.send(1,"ack",op="sample",plan="0"*20)
        self.send(2,"ack",op="sample",reply_to=0)
        self.assertFalse(self.b.test.get("ack"))
        self.send(3,"ack",op="sample")
        self.send(4,"telemetry",slot=1,mode=2,level=True)
        self.send(5,"telemetry",slot=0,mode=7,temperature_c=12,humidity_pct=120)
        self.assertEqual(self.b.test["readings"],{})
        self.send(6,"telemetry",slot=1,mode=2,level=1)
        self.send(7,"telemetry",slot=1,mode=2,level=0)
        self.assertTrue(self.b.pending())
        self.send(8,"telemetry",slot=0,mode=7,temperature_c=24.68,humidity_pct=43.21)
        self.assertEqual(self.reports[0]["status"],"passed")
        self.assertEqual(self.reports[0]["readings"]["1"]["level"],1)

    def test_error_recovery_and_timeout(self):
        self.start()
        self.send(1,"error",slot=0,rc=265)
        self.assertEqual(self.reports[-1]["status"],"failed")
        self.send(2,"telemetry",slot=1,mode=2,level=0)
        self.assertEqual(self.b.snapshot()["product"]["errors"],{"0":265})
        self.send(3,"telemetry",slot=0,mode=7,temperature_c=24,humidity_pct=50,recovered=True)
        self.assertFalse(self.b.snapshot()["product"]["errors"])
        self.start()
        with patch("forge.bench.time.monotonic",return_value=self.b.start+21):
            self.b.tick()
            self.assertTrue(self.b.snapshot()["product"]["stale"])
        self.assertEqual(self.reports[-1]["status"],"failed")

    def test_temporary_parameter_requires_matching_ack(self):
        self.start(3000)
        self.send(1,"ack",op="set_period")
        self.assertTrue(self.b.pending())
        self.send(2,"ack",op="set_period",period_ms=3000)
        self.assertEqual(self.reports[-1]["status"],"passed")
