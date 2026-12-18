import json
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock, MagicMock, patch

from forge import product


class FactoryTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        spec=dict(target="esp32c3",token="plan",revision=3,run="fixture",
                  rows=[dict(ref="SW1",mode=2,gpios=[4],slot=0,mpn="button")])
        self.cfg=product.configure(spec,dict(period=2000,channels=[dict(slot=0)]))
        product.generate(self.root,self.cfg)
        with patch.dict(sys.modules),patch.object(sys,"path",[str(self.root)]+sys.path):
            import factory
        self.f=factory
        self.db=factory.database(":memory:")
        self.addCleanup(self.db.close)
        self.build=dict(target="esp32c3",settings={})
        self.plan=factory.template(self.cfg,self.build)
        self.plan.update(batch="LOT01",limits={"0":{"level":[0,0]}},
                         units=[dict(sn="S1",port="port1"),dict(sn="S2",port="port2")])
        self.mac="02:00:00:00:00:01"

    def test_manifest_and_changes(self):
        settings=dict(flash_size="2MB",flash_mode="dio",flash_freq="80m")
        args=dict(extra_esptool_args=dict(chip="esp32c3"),flash_settings=settings,flash_files={})
        for key,name,addr in [("bootloader","bootloader/bootloader.bin","0x0"),
                              ("partition-table","partition_table/partition-table.bin","0x8000"),
                              ("app","forge_product.bin","0x10000")]:
            args[key]=dict(file=name,offset=addr,encrypted="false")
            args["flash_files"][addr]=name
            file=self.root/name
            file.parent.mkdir(exist_ok=True)
            file.write_bytes(b"\xe9!factory "+self.cfg["id"].encode())
        path=self.root/"flasher_args.json"
        path.write_text(json.dumps(args))
        self.plan["build"],_=self.f.images(self.root,self.cfg)
        file.write_bytes(file.read_bytes()+b"changed")
        new,_=self.f.images(self.root,self.cfg)
        with self.assertRaises(ValueError):
            self.f.validate(self.plan,self.cfg,new)
        args["app"]["offset"]="0x0"
        path.write_text(json.dumps(args))
        with self.assertRaises(ValueError):
            self.f.images(self.root,self.cfg)

    def test_limits_duplicates_and_missing_values(self):
        self.f.validate(self.plan,self.cfg,self.build)
        for pair in [[0,None],[0,2],[1,0],[True,1],[0,float("nan")]]:
            with self.assertRaises(ValueError):
                self.f.validate(dict(self.plan,limits={"0":{"level":pair}}),self.cfg,self.build)
        for key in ("sn","port"):
            units=[self.plan["units"][0],dict(self.plan["units"][1],**{key:self.plan["units"][0][key]})]
            with self.assertRaises(ValueError):
                self.f.validate(dict(self.plan,units=units),self.cfg,self.build)

    def test_identity(self):
        esp=Mock(CHIP_NAME="ESP32-C3",secure_download_mode=False)
        esp.read_mac.return_value=bytes.fromhex(self.mac.replace(":",""))
        esp.get_secure_boot_enabled.return_value=False
        esp.get_flash_encryption_enabled.return_value=False
        self.assertEqual(self.f.identify(esp),dict(chip="esp32c3",mac=self.mac))
        esp.get_flash_encryption_enabled.return_value=True
        with self.assertRaises(ValueError):
            self.f.identify(esp)

    def test_nonce_and_measurements(self):
        dev=Mock()
        plan=self.cfg["id"]
        def frame(seq,typ):
            payload=dict(app="forge_product",target="esp32c3",plan=plan,uptime_ms=seq,period_ms=2000,
                         channels=1,slot=0,mode=2,level=0,reply_to=42,op="sample")
            return json.dumps(dict(version=1,seq=seq,type=typ,timestamp_ms=seq,payload=payload)).encode()
        answer=f"FACTORY abc esp32c3 {plan} {self.mac}".encode()
        with patch.object(self.f.secrets,"token_hex",return_value="abc"),patch.object(self.f.secrets,"randbelow",return_value=41):
            dev.read_until.side_effect=[b"boot",answer,frame(1,"ack"),frame(2,"telemetry")]
            readings={}
            self.f.sample(dev,self.cfg,self.mac,readings)
            self.assertEqual(readings["0"]["level"],0)
            dev.read_until.side_effect=[answer]
            with self.assertRaises(ValueError):
                self.f.sample(dev,self.cfg,"other",{})

    def test_mismatch_and_calibration(self):
        tool,serial=MagicMock(),MagicMock()
        unit=dict(self.plan["units"][0],mac=self.mac)
        def capture(dev,cfg,mac,readings):
            readings["0"]={"level":1}
        with patch.dict(sys.modules,esptool=tool,serial=serial),patch.object(self.f.time,"sleep"),patch.object(
                self.f,"identify") as identity,patch.object(self.f,"sample",side_effect=capture):
            identity.return_value=dict(mac="different",chip="esp32c3")
            def run():
                return self.f.station(unit,self.cfg,self.plan["limits"],{},[])
            self.assertEqual(run()["status"],"待复核")
            tool.write_flash.assert_not_called()
            identity.return_value=dict(mac=self.mac,chip="esp32c3")
            self.assertEqual(run()["status"],"不合格")
            tool.verify_flash.assert_called_once()
            self.plan["limits"]["0"]["level"]=[1,1]
            self.assertEqual(run()["status"],"合格")
            tool.verify_flash.side_effect=RuntimeError()
            self.assertEqual(run()["stage"],"校验")

    def test_stop_and_recover_report(self):
        def scan(port):
            return dict(chip="esp32c3",mac=self.mac[:-1]+port[-1])
        with ThreadPoolExecutor(2) as pool,patch.object(self.f,"inspect_port",side_effect=scan),patch.object(
                self.f,"station",return_value=dict(status="待复核",stage="校验",detail="<tag>")) as worker:
            def execute():
                return self.f.execute(self.plan,self.cfg,[],1,self.db,self.root,pool)
            with patch("builtins.input",return_value="NO"),self.assertRaises(ValueError):
                execute()
            worker.assert_not_called()
            with patch("builtins.input",return_value="FLASH LOT01"):
                self.assertFalse(execute())
            worker.assert_called_once()
            self.assertNotIn("<tag>",(self.root/"batch-LOT01.html").read_text(encoding="utf-8"))
            report=self.root/"batch-LOT01.json"
            report.unlink()
            self.f.report(self.db,"LOT01",self.root)
            self.assertEqual(json.loads(report.read_text(encoding="utf-8"))["counts"]["待复核"],2)
            with self.assertRaises(ValueError):
                execute()
            self.plan["batch"]="LOT02"
            self.plan["units"][0]["sn"]="other"
            with self.assertRaises(ValueError):
                execute()

    def test_reject_duplicate_identity(self):
        with ThreadPoolExecutor(2) as pool,patch.object(self.f,"inspect_port",return_value=dict(
                chip="esp32c3",mac=self.mac)),patch.object(self.f,"station") as worker:
            with self.assertRaises(ValueError):
                self.f.execute(self.plan,self.cfg,[],2,self.db,self.root,pool)
            worker.assert_not_called()
