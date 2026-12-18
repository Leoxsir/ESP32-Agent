import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from forge import repair
from forge.bench import Bench
from forge.chat import ChatSession
from forge.diagnostics import diagnose
from forge.editor import Editor
from forge.runtime import prepare_workspace
from forge.serial_console import SerialConsoles


class RepairTests(unittest.TestCase):
    def setUp(self):
        self.design=dict(approved=True,chip="ESP32-C3",revision=2,run_id="abc",
                         pins=[dict(gpio=0,net="BUS_SDA",pin_name="GPIO0")],
                         components=[dict(ref="U2",pins=[dict(net="BUS_SDA")])])
        self.source=dict(path="firmware/main/main.c",sha256="abc",
                         code="#define I2C_SDA_PIN (GPIO_NUM_5) // 5\r\n")
        self.snapshot=dict(connected=True,connection="test",port="PTY",baud=115200,
                           bench=Bench(lambda r:None).snapshot())

    def plan(self):
        return repair.preview(self.source,self.design,self.snapshot,"abc")

    def test_patch_only_changes_literal(self):
        result=self.plan()
        self.assertEqual(result["code"],"#define I2C_SDA_PIN (GPIO_NUM_0) // 5\r\n")
        self.assertIn("+#define",result["diff"])
        self.assertEqual(result["target"],"esp32c3")
        self.design["revision"]+=1
        self.assertNotEqual(result["token"],self.plan()["token"])

    def test_reject_complex_source(self):
        for code in ["#if BOARD\n#define SDA_PIN 2\n#endif", "#define SDA_PIN 04",
                     "#define SDA_PIN 1\n#define SDA_PIN EXPR","#define SDA_PIN (5+1)",
                     "/*\n#define SDA_PIN 1\n*/", "#define SDA_PIN 1\n#define SDA_GPIO 5",
                     "#define SDA_PIN (4", "#define SDA_PIN 4)", "#define SDA_PIN_COUNT 1"]:
            self.source["code"]=code
            self.assertIsNone(self.plan(),code)

    def test_skip_other_design_firmware_or_test(self):
        self.assertIsNone(repair.preview(self.source,self.design,self.snapshot,"other"))
        for field,value in [("product",{"plan":"x"}),("sample",{"target":"esp32s3"}),
                            ("test",{"status":"running"})]:
            self.snapshot["bench"][field]=value
            self.assertIsNone(self.plan())
            self.snapshot["bench"][field]=None
        self.design["pins"].append(dict(gpio=1,net="ALT_SDA"))
        self.assertIsNone(self.plan())

    def test_channel_evidence(self):
        b=self.snapshot["bench"]
        b["product"]=dict(stale=False,plan="xyz",target="esp32c3",errors={"0":-1})
        cfg=dict(run="abc",revision=2,id="xyz",target="esp32c3",
                 channels=[dict(slot=0,ref="U3",gpios=[4,5],address=68,mode=7)])
        b["test"]=dict(mode="product",status="passed",config=cfg)
        result=diagnose(self.snapshot,self.design,self.source)
        self.assertIn("0x44",result["findings"][0])
        cfg["revision"]=3
        self.assertNotIn("0x44",diagnose(self.snapshot,self.design,self.source)["findings"][0])

    def test_regression_requires_matching_image_and_probe(self):
        record=dict(source_sha256="hash",target="esp32c3",baseline="failed")
        ticket=dict(record=record,port="PTY",baud=115200,probe=("READ","OK"))
        flash=dict(record,action="flash",id="build",ok=True,kind="firmware",port="PTY")
        test=dict(mode="match",status="passed",elapsed_ms=45,command="READ",expected="OK")
        def check(**events):
            return repair.regression(ticket,flash,"PTY",115200,test,events)
        self.assertIn("转为通过",check()["verdict"])
        self.assertIn("异常",check(i2c=1)["verdict"])
        test["expected"]="NEW"
        self.assertFalse(check()["same_test"])
        flash["source_sha256"]="wrong"
        self.assertIsNone(check())

    @unittest.skipIf(os.name=="nt","requires a POSIX virtual port")
    def test_save_and_retest(self):
        try:
            import serial
        except ImportError:
            self.skipTest("requires pyserial")
        import pty
        import time
        with tempfile.TemporaryDirectory() as tmp:
            root=prepare_workspace(Path(tmp))
            editor=Editor(root)
            chat=ChatSession(root,project="demo")
            chat.run_id="abc"
            chat.save()
            path=self.source["path"]
            file=root/"projects/demo"/path
            file.write_bytes(self.source["code"].encode())
            source=editor.read("demo",path)
            consoles=SerialConsoles(root)
            master,slave=pty.openpty()
            port=os.ttyname(slave)
            args=dict(port=port,mode="match",command="READ",expected="OK")
            with patch("forge.serial_console.list_ports",return_value=dict(ports=[dict(device=port)])):
                try:
                    log=consoles.connect("demo",chat.id,port)["connection"]
                    consoles.verify("demo",chat.id,args)
                    with consoles.guard:
                        consoles.connections["demo"]["bench"].finish(False,"timeout")
                    snap=consoles.evidence("demo",chat.id,log)
                    plan=repair.preview(source,self.design,snap,"abc")
                    def apply(token):
                        return repair.apply(editor,consoles,"demo",chat.id,source,self.design,
                                            dict(connection=log,confirm=token))
                    with self.assertRaises(ValueError):
                        apply("wrong")
                    self.assertEqual(file.read_bytes(),source["code"].encode())
                    apply(plan["token"])
                    self.assertEqual(file.read_bytes(),plan["code"].encode())
                    with self.assertRaises(ValueError):
                        apply(plan["token"])
                    consoles.disconnect("demo")
                    consoles.connect("demo",chat.id,port)
                    record=consoles.repairs["demo",chat.id]["record"]
                    consoles.connections["demo"]["flash"]=dict(record,kind="firmware",ok=True,
                                                               id="mock",action="flash",port=port)
                    consoles.verify("demo",chat.id,args)
                    os.write(master,b"OK 42\n")
                    deadline=time.monotonic()+3
                    while time.monotonic()<deadline:
                        test=consoles.snapshot("demo")["bench"]["test"]
                        if test.get("regression_file"):
                            break
                        time.sleep(.03)
                    self.assertIn("转为通过",test["regression"])
                    folder=editor.projects.conversation("demo",chat.id)[0]/"outputs"
                    self.assertTrue(list(folder.glob("*before_*")))
                    self.assertTrue(list(folder.glob("*repair.md")))
                    self.assertNotIn("READ",(folder/test["regression_file"]).read_text(encoding="utf-8"))
                finally:
                    consoles.close()
                    os.close(master)
                    os.close(slave)
