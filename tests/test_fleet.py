import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch, Mock
from forge import product


class FleetTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        spec=dict(target="esp32c3",token="demo",revision=1,run="demo",
                  rows=[dict(slot=0,ref="K1",mode=2,gpios=[4],mpn="button")])
        self.cfg=product.configure(spec,dict(period=2000,channels=[dict(slot=0)]))
        product.generate(self.root,self.cfg)
        with patch.dict(sys.modules),patch.object(sys,"path",[str(self.root)]+sys.path):
            import fleet
        self.f=fleet
        self.now=1000
        self.store=fleet.Fleet(self.root/"db",lambda:self.now)
        self.addCleanup(self.store.db.close)
        self.store.register("a",self.cfg,"serial","port1")
        self.store.register("b",self.cfg,"serial","port2")
        self.a=self.store.devices()["a"]

    def frame(self,n=1,typ="telemetry",**extra):
        p=dict(app="forge_product",target="esp32c3",plan=self.cfg["id"],channels=1,
               uptime_ms=n,period_ms=2000,slot=0,level=1,mode=2,reply_to=1)
        p.update(extra)
        return json.dumps(dict(version=1,type=typ,timestamp_ms=n,seq=n,payload=p))

    def status(self):
        return self.store.snapshot()["boards"][0]["status"]

    def test_history(self):
        self.assertEqual(self.f.read_config(self.root/"product.json"),self.cfg)
        for _ in range(2):
            self.store.ingest(self.a,self.frame())
        self.store.ingest(self.a,self.frame(2,level=0))
        a,b=self.store.history("level",600)["series"]
        self.assertEqual(a["points"][0][2:],[0,1])
        self.assertFalse(b["points"])
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM readings").fetchone()[0],2)
        self.now+=31*86400
        self.store.prune()
        self.assertFalse(self.store.history("level",600)["series"][0]["points"])
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM readings").fetchone()[0],0)

    def test_health(self):
        self.store.ingest(self.a,self.frame(level=True))
        self.assertEqual(self.status(),"等待")
        self.store.ingest(self.a,self.frame(plan="other"))
        self.assertEqual(self.status(),"版本不符")
        self.store.ingest(self.a,self.frame(2,"error",rc=-1))
        self.assertEqual(self.status(),"报警")
        self.store.ingest(self.a,self.frame(3))
        self.assertEqual(self.status(),"在线")
        self.now+=10
        self.assertEqual(self.status(),"离线")
        self.store.ingest(self.a,self.frame(1))
        self.assertIn("重启",[e["kind"] for e in self.store.snapshot()["events"]])

    def test_notes(self):
        self.store.note("b","维护完成")
        other=self.f.Fleet(self.root/"db",lambda:self.now)
        self.addCleanup(other.db.close)
        self.assertEqual(other.snapshot()["events"][0]["detail"],"维护完成")
        self.assertNotIn("port2",json.dumps(other.snapshot()))
        with self.assertRaises(ValueError):
            self.store.note("missing","abc")

    def test_probe(self):
        dev=Mock()
        dev.call.side_effect=[b"ok",(self.frame(1,"ack",op="sample")+"\n"+self.frame(2)).encode()]
        with patch.object(self.f,"connect_device",return_value=dev),patch.object(self.f.secrets,"randbelow",return_value=0):
            self.f.probe(self.a,self.cfg)
        self.assertEqual(dev.call.call_count,2)

    def test_rollout(self):
        dev=Mock()
        dev.call.side_effect=[b"reboot",b"ok"]
        new=dict(self.cfg,id="e"*20,transport="wifi")
        image=b"\xe9"*1024+b"FORGE_WIFI_IMAGE_"+new["id"].encode()
        with patch.object(self.f,"connect_device",return_value=dev),patch.object(self.f,"probe"),patch.object(self.f.time,"sleep"),patch("builtins.input",side_effect=["UPDATE","CONFIRM"]):
            (self.root/"ca.pem").write_bytes(b"test")
            self.store.register("c",dict(self.cfg,transport="wifi"),"wifi","192.0.2.1",self.root)
            for invalid in (["c","a"],["c","c"]):
                with self.assertRaises(ValueError):
                    self.store.rollout(invalid,new,"v2",image,1,True)
            self.store.rollout(["c"],new,"v2",image,1,False)
            dev.call.assert_not_called()
            self.store.rollout(["c"],new,"v2",image,1,True)
            self.assertEqual(self.store.devices()["c"]["release"],"v2")
            self.assertIsNone(self.store.devices()["c"]["pending"])

    def test_interruption(self):
        dev=Mock()
        dev.call.side_effect=TimeoutError()
        new=dict(self.cfg,id="f"*20,transport="wifi")
        image=b"\xe9"*1024+b"FORGE_WIFI_IMAGE_"+new["id"].encode()
        with patch.object(self.f,"connect_device",return_value=dev),patch.object(self.f,"probe"),patch("builtins.input",side_effect=["UPDATE","VERIFIED","VERIFIED"]):
            for i,name in enumerate(["c","d"],1):
                (self.root/"ca.pem").write_bytes(name.encode())
                self.store.register(name,dict(self.cfg,transport="wifi"),"wifi","192.0.2."+str(i),self.root)
            with self.assertRaises(TimeoutError):
                self.store.rollout(["c","d"],new,"v2",image,2,True)
            self.assertIsNone(self.store.devices()["d"]["pending"])
            with self.assertRaises(ValueError):
                self.store.rollout(["c"],new,"v2",image,1,True)
            self.f.probe.return_value=150000
            with self.assertRaises(ValueError):
                self.store.recover("c","new")
            self.store.recover("c","old")
            self.assertIsNone(self.store.devices()["c"]["pending"])
            self.assertEqual(dev.call.call_count,1)

    def test_local_console(self):
        import http.client
        import threading
        from urllib.parse import urlsplit
        server,url=self.f.server(self.store)
        threading.Thread(target=server.serve_forever,daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        root=urlsplit(url)
        c=http.client.HTTPConnection(root.netloc,timeout=3)
        self.addCleanup(c.close)
        for path,origin,status in [("/state","",403),(root.path+"note","https://example.org",403),
                                   (root.path+"note","http://"+root.netloc,200)]:
            c.request("POST",path,b'{"name":"a","text":"ok"}',{"Origin":origin,"Content-Type":"application/json"})
            response=c.getresponse()
            self.assertEqual(response.status,status)
            response.read()
        c.request("GET",root.path+"state")
        self.assertEqual(json.loads(c.getresponse().read())["events"][0]["detail"],"ok")

    def test_ble_binding(self):
        import asyncio
        from unittest.mock import AsyncMock, MagicMock
        adv=Mock(local_name="Forge-"+self.cfg["id"])
        first,second=Mock(address="AA"),Mock(address="BB")
        bleak=MagicMock()
        bleak.BleakScanner.discover=AsyncMock(return_value={"a":(first,adv),"b":(second,adv)})
        bleak.BleakClient.return_value.__aenter__.return_value.is_connected=False
        with patch.dict(sys.modules,bleak=bleak):
            asyncio.run(self.f.gateway.bluetooth(self.f.gateway.Relay(self.cfg),"bb"))
        bleak.BleakClient.assert_called_once_with(second,timeout=60)
