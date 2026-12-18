import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
import zipfile

from forge import production, product
from forge.idf import NativeIDF, fingerprint, images
from forge.serial_console import SerialConsoles
from forge.terminal import Terminals
from forge.runtime import prepare_workspace


class ProductionTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=prepare_workspace(Path(tmp.name))
        self.home=self.root/"reports"
        self.home.mkdir()
        self.native=NativeIDF(self.root,Terminals(self.root),SerialConsoles(self.root))
        self.prod=production.Production(self.native)
        self.prod.home=self.home
        self.cfg=product.configure(dict(target="esp32s3",token="demo",revision=1,run="test",
            rows=[dict(slot=0,mode=2,ref="SW1",gpios=[4],mpn="key")]),
            dict(channels=[dict(slot=0)],period=2000))
        self.data=dict(batch="DEMO",jobs=2,units=[dict(port="TEST1",sn="SN001"),
            dict(port="TEST2",sn="SN002")],limits={"0":{"level":[0,0]}})

    def prepare_build(self):
        work=self.root/"test-product"
        product.generate(work,self.cfg)
        build=work/"build"
        build.mkdir()
        settings=dict(flash_size="2MB",flash_mode="dio",flash_freq="80m")
        args=dict(extra_esptool_args=dict(chip="esp32s3"),flash_settings=settings,flash_files={})
        for key,name,addr in [("bootloader","bootloader/bootloader.bin","0x0"),
                              ("partition-table","partition_table/partition-table.bin","0x8000"),
                              ("app","forge_product.bin","0x10000")]:
            args[key]=dict(file=name,offset=addr,encrypted="false")
            args["flash_files"][addr]=name
            file=build/name
            file.parent.mkdir(exist_ok=True)
            file.write_bytes(b"\xe9!factory "+self.cfg["id"].encode())
        info=build/"flasher_args.json"
        info.write_text(json.dumps(args))
        self.native.builds["demo"]=dict(kind="product",target="esp32s3",path=str(build),
            files=images(build,"esp32s3"),source_sha256=fingerprint(work),snapshot=fingerprint(work),
            flasher_sha256=hashlib.sha256(info.read_bytes()).hexdigest())
        # The worker imports only simulated hardware modules in this isolated fixture.
        sim=self.root/"sim"
        (sim/"serial/tools").mkdir(parents=True)
        (sim/"serial/tools/__init__.py").touch()
        (sim/"serial/tools/list_ports.py").write_text("""
from types import SimpleNamespace
def comports():
    return [SimpleNamespace(device='TEST1'),SimpleNamespace(device='TEST2')]
""")
        (sim/"esptool.py").write_text("""
__version__='5.sim'
class detect_chip:
    CHIP_NAME='ESP32-S3'
    secure_download_mode=False
    def __init__(self,port):self.n=int(port[-1])
    def __enter__(self):return self
    def __exit__(self,*args):pass
    def read_mac(self):return [2,0,0,0,0,self.n]
    def get_flash_encryption_enabled(self):return False
    def get_secure_boot_enabled(self):return False
def run_stub(esp):return esp
def attach_flash(stub):pass
def reset_chip(esp):pass
def write_flash(*args,**kw):pass
def verify_flash(*args,**kw):pass
""")
        (sim/"serial/__init__.py").write_text("""
import json
class Serial:
    def __init__(self,port,*args,**kwargs):self.n=int(port[-1])
    def __enter__(self):return self
    def __exit__(self,*args):pass
    def write(self,line):
        if line.strip().startswith(b'!factory'):
            self.lines=[b'FACTORY '+line.split()[1]+b' esp32s3 CONFIG_ID 02:00:00:00:00:0'+str(self.n).encode()]
        else:
            self.lines=[]
            for i,typ in enumerate(['ack','telemetry'],1):
                p=dict(app='forge_product',plan='CONFIG_ID',target='esp32s3',channels=1,
                       uptime_ms=i,period_ms=2000,slot=0,mode=2,level=self.n-1,op='sample',reply_to=json.loads(line)['seq'])
                self.lines.append(json.dumps(dict(version=1,seq=i,timestamp_ms=i,type=typ,payload=p)).encode())
    def read_until(self,size):return self.lines.pop(0)
""".replace("CONFIG_ID",self.cfg["id"]))
        self.native.sdk=({},[sys.executable],dict(os.environ,HOME=str(self.root),USERPROFILE=str(self.root),
                        PYTHONPATH=str(sim),PYTHONUTF8="1",PYTHONDONTWRITEBYTECODE="1"))
        self.prod.home=self.root/".forge-factory"
        return info

    def start(self):
        ports=dict(ports=[dict(device=u["port"]) for u in self.data["units"]])
        with patch("forge.serial_console.list_ports",return_value=ports):
            return self.prod.start("demo","test",self.cfg,self.data)

    def wait(self,phase):
        end=time.monotonic()+25
        while time.monotonic()<end:
            job=self.prod.snapshot("demo","test")
            if job.get("phase")==phase or not job.get("active"):
                break
            time.sleep(.1)
        self.assertEqual(job["phase"],phase,job)
        return job

    def test_confirm_and_run(self):
        self.prepare_build()
        job=self.start()
        with self.assertRaises(ValueError):
            self.start()
        self.wait("待确认")
        self.assertEqual(self.prod.snapshot("demo","other"),{})
        request=dict(job=job["id"],confirm="FLASH DEMO")
        with self.assertRaises(ValueError):
            self.prod.decide("demo","test",dict(request,confirm="FLASH other"),self.cfg)
        self.prod.decide("demo","test",request,self.cfg)
        self.wait("完成")
        self.assertFalse(self.native.terminals.active())
        self.assertFalse(self.native.serials.reserved)
        history=production.history(self.prod.home)
        self.assertEqual(history[0]["rate"],.5)
        self.assertEqual(history[0]["faults"],{"测量超限":1})
        with self.assertRaises(ValueError):
            self.prod.decide("demo","test",request,self.cfg)

    def test_cancel_before_write(self):
        self.prepare_build()
        self.start()
        job=self.wait("待确认")
        self.prod.decide("demo","test",dict(job=job["id"]))
        self.wait("已取消")
        self.assertFalse(production.history(self.prod.home))

    def test_confirmation_expires(self):
        self.prepare_build()
        self.start()
        job=self.wait("待确认")
        with self.prod.lock:
            self.prod.expires=0
            with self.assertRaisesRegex(ValueError,"过期"):
                self.prod.decide("demo","test",dict(job=job["id"],confirm="FLASH DEMO"),self.cfg)
        self.wait("已取消")
        self.assertFalse(production.history(self.prod.home))

    def test_changed_build_and_port_release(self):
        info=self.prepare_build()
        self.data["units"][1]["port"]="TEST1"
        with self.assertRaises(ValueError):
            self.start()
        self.assertFalse(self.native.serials.reserved)
        info.write_text(info.read_text()+" ")
        with self.assertRaisesRegex(ValueError,"构建"):
            self.start()

    def test_exports(self):
        try:
            import segno, xlsxwriter
        except ImportError:
            self.skipTest("requires production extras")
        record=dict(batch="LOT",started="test",target="esp32c3",total=2,passed=1,failed=1,pending=0,
            rate=.5,units=[dict(sn="OK1",mac="01",status="合格",detail="=1+2"),dict(sn="NG2",status="不合格")],
            plan=dict(limits=self.data["limits"],build=dict(plan="demo",files={"0x0":"digest"})))
        label=production.labels(record).decode()
        self.assertIn("OK1",label)
        self.assertNotIn("NG2",label)
        self.assertIn("data:image/svg+xml",label)
        with zipfile.ZipFile(io.BytesIO(production.workbook(record))) as z:
            self.assertIsNone(z.testzip())
            self.assertNotIn(b"<f>",z.read("xl/worksheets/sheet2.xml"))
        with self.assertRaises(ValueError):
            production.labels(dict(record,units=record["units"][1:]))
