import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from forge.bench import Bench
from forge.chat import ChatSession
from forge.idf import NativeIDF, images, activate
from forge.runtime import prepare_workspace
from forge.serial_console import SerialConsoles
from forge.terminal import Terminals


class MonitorTests(unittest.TestCase):
    def setUp(self):
        self.archive=[]
        self.b=Bench(self.archive.append)
        self.b.begin("selftest","esp32s3")

    def frame(self,i,typ="telemetry",**kwargs):
        payload=dict(app="forge_bringup",target="esp32s3",uptime_ms=i*1000,
                     cores=2,heap_bytes=90000,flash_bytes=8388608,reply_to=self.b.test["seq"])
        payload.update(kwargs)
        return json.dumps(dict(version=1,type=typ,seq=i,timestamp_ms=i*1000,payload=payload))+"\n"

    def test_fragmented_ack_and_two_fresh_heartbeats(self):
        self.b.feed("boot\r\n"+self.frame(1,"ack",reply_to=0)+self.frame(2))
        self.assertFalse(self.b.test["checks"])
        ack=self.frame(3,"ack")
        self.b.feed(ack[:11])
        self.b.feed(ack[11:]+self.frame(4))
        self.assertTrue(self.b.pending())
        self.b.feed(self.frame(5))
        self.assertEqual(self.archive[0]["status"],"passed")

    def test_wrong_target_and_bad_flash(self):
        for kwargs in (dict(target="esp32c3"),dict(flash_bytes=0)):
            self.b.feed(self.frame(1,"ack",**kwargs))
            self.assertEqual(self.archive[-1]["status"],"failed")
            self.b.begin("selftest","esp32s3")

    def test_timeout_does_not_accept_late_ack(self):
        self.b.start-=6
        self.b.feed(self.frame(1,"ack")+self.frame(2)+self.frame(3))
        self.assertEqual(self.archive[-1]["status"],"failed")

    def test_reboot_blocks_verification(self):
        self.b.feed(self.frame(3,"ack")+self.frame(4)+self.frame(0,"hello"))
        self.assertEqual(self.archive[-1]["status"],"failed")

    def test_match_ignores_previous_data_echo_and_long_line(self):
        b=Bench(self.archive.append)
        b.feed("TEMP_OK\nTEM")
        self.assertEqual(b.begin("match",command="TEMP_OK?",expected="TEMP_OK"),"TEMP_OK?\n")
        b.feed("P_OK\nTEMP_OK?\r\n"+"x"*4100+"TEMP_OK\n")
        self.assertTrue(b.pending())
        b.feed("TEMP_OK 24.8\n")
        self.assertEqual(self.archive[-1]["response"],"TEMP_OK 24.8")


class NativeTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=prepare_workspace(Path(temp.name))
        self.chat=ChatSession(self.root,project="demo")
        self.terminals=Terminals(self.root)
        self.serial=SerialConsoles(self.root)
        self.client=NativeIDF(self.root,self.terminals,self.serial)
        self.client.sdk=(dict(targets=["esp32c3","esp32s3"],version="test"),["python","idf.py"],{})
        self.data=dict(action="build",kind="firmware",target="esp32c3")
        for item in [patch("pathlib.Path.home",return_value=self.root),
                     patch("forge.serial_console.list_ports",return_value=dict(ports=[dict(device="COM_TEST")]))]:
            item.start()
            self.addCleanup(item.stop)

    def start(self,**changes):
        return self.client.start("demo",self.chat.id,dict(self.data,**changes))

    def build(self):
        with patch.object(self.terminals,"start") as run:
            self.start()
            params=run.call_args.kwargs
        self.assertEqual(params["argv"][-1],"build")
        self.build_dir=params["cwd"]/"build"
        self.build_dir.mkdir()
        (self.build_dir/"flash_args").write_text("0x10000 app.bin")
        (self.build_dir/"app.bin").write_bytes(b"test")
        (self.build_dir/"flasher_args.json").write_text(json.dumps(dict(
            extra_esptool_args=dict(chip="esp32c3"),flash_files={"0x10000":"app.bin"})))
        info=params["finish"](0)
        self.data.update(action="flash",port="COM_TEST",confirm=info["id"])

    def test_no_flash_without_matching_build_and_explicit_port(self):
        with self.assertRaises(ValueError):
            self.start(action="flash",port="COM_TEST")
        self.build()
        for changes in (dict(confirm=None),dict(target="esp32s3"),dict(port="SIM0"),dict(port="OTHER")):
            with self.assertRaises(ValueError):
                self.start(**changes)
        with self.assertRaises(ValueError):
            images(self.build_dir,"esp32s3")
        (self.build_dir/"flash_args").write_text("changed")
        with self.assertRaises(ValueError):
            self.start()

    def test_modified_binary_or_source_requires_rebuild(self):
        self.build()
        (self.build_dir/"app.bin").write_bytes(b"different")
        with self.assertRaises(ValueError):
            self.start()
        (self.build_dir/"app.bin").write_bytes(b"test")
        (self.root/"projects/demo/firmware/main/main.c").write_text("changed")
        with self.assertRaises(ValueError):
            self.start()

    def test_exclusive_port_release_and_successful_monitor(self):
        self.build()
        with patch.object(self.terminals,"start") as run,patch.object(self.serial,"connect") as connect:
            self.start(monitor=True)
            opts=run.call_args.kwargs
            self.assertEqual(opts["argv"][-5:],["-p","COM_TEST","-b","460800","flash"])
            with self.assertRaises(ValueError):
                self.start()
            opts["finish"](2)
            connect.assert_not_called()
            self.assertFalse(self.serial.reserved)
            self.start(monitor=True)
            run.call_args.kwargs["finish"](0)
            connect.assert_called_once_with("demo",self.chat.id,"COM_TEST",115200)

    def test_missing_sdk(self):
        with self.assertRaises(ValueError):
            activate(self.root,self.root)

    @unittest.skipUnless(os.name=="posix","POSIX pseudo terminal")
    def test_live_pty_transaction(self):
        try:
            import serial
        except ImportError:
            self.skipTest("requires pyserial")
        import pty
        import select
        import time
        master,slave=pty.openpty()
        self.addCleanup(os.close,master)
        self.addCleanup(os.close,slave)
        port=os.ttyname(slave)
        with patch("forge.serial_console.list_ports",return_value={"ports":[{"device":port}]}):
            self.serial.connect("demo",self.chat.id,port)
            try:
                data=dict(mode="match",port=port,command="READ",expected="OK")
                self.serial.verify("demo",self.chat.id,data)
                self.assertTrue(select.select([master],[],[],2)[0])
                self.assertEqual(os.read(master,64),b"READ\n")
                os.write(master,b"OK 42\n")
                deadline=time.monotonic()+2
                while time.monotonic()<deadline:
                    result=self.serial.snapshot("demo")["bench"]["test"]
                    if result["status"]!="running":
                        break
                    time.sleep(.02)
                self.assertEqual(result["status"],"passed")
                connection=self.serial.snapshot("demo")["connection"]
                for session,log in (("other",connection),(self.chat.id,"old")):
                    with self.assertRaises(ValueError):
                        self.serial.evidence("demo",session,log)
                snap=self.serial.evidence("demo",self.chat.id,connection)
                self.assertNotIn("output",snap)
                self.serial.disconnect("demo")
                self.serial.connect("demo",self.chat.id,port)
                self.serial.verify("demo",self.chat.id,data)
                self.assertTrue(select.select([master],[],[],2)[0])
                self.assertEqual(os.read(master,64),b"READ\n")
                os.write(master,b"OK 43\n")
                deadline=time.monotonic()+2
                while time.monotonic()<deadline:
                    retry=self.serial.snapshot("demo")["bench"]["test"]
                    if retry["status"]!="running":
                        break
                    time.sleep(.02)
                self.assertEqual(retry["previous"]["log"],connection)
                self.assertEqual(retry["status"],"passed")
                other=self.serial.verify("demo",self.chat.id,dict(data,command="OTHER"))
                self.serial.disconnect("demo")
                self.assertNotIn("previous",other["test"])
                self.assertTrue(list((self.root/"projects/demo"/self.chat.directory/"outputs").glob("*bench.json")))
            finally:
                self.serial.close()


if __name__=="__main__":
    unittest.main()
