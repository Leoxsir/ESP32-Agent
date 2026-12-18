"""Synthetic channels and loopback-only relay tests; no physical device or remote broker."""
import asyncio
import http.client
import importlib.util
import json
import io
from pathlib import Path
import ssl
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import Mock, patch
from urllib.parse import urlsplit

from forge import product, product_client, wireless


def load_gateway(folder):
    spec = importlib.util.spec_from_file_location("generated_gateway",folder/"gateway.py")
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules,client=product_client):
        spec.loader.exec_module(module)
    return module


class WirelessTests(unittest.TestCase):
    def setUp(self):
        self.spec=dict(target="esp32s3",token="test",revision=0,run="fixture",
                       rows=[dict(slot=0,ref="SW",mode=2,gpios=[6],mpn="button")])
        self.options=dict(transport="wifi",flash4=True,period=2000,channels=[dict(slot=0)])
        self.cfg=product.configure(self.spec,self.options)
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base=Path(temp.name)
        self.root=self.base/"app"
        product.generate(self.root,self.cfg)
        self.g=load_gateway(self.root)

    def test_soc_matrix_and_default(self):
        for chip,choices in (("esp32s2",["serial","wifi"]),("esp32h2",["serial","ble"]),
                             ("esp32p4",["serial"]),("unknown",["serial"])):
            self.assertEqual(wireless.profiles(chip),choices)
        self.assertEqual(wireless.profiles("esp32s3"),["serial","wifi","ble"])
        fallback=product.configure(self.spec,dict(period=2000,channels=[dict(slot=0)]))
        self.assertNotIn("transport",fallback)
        self.assertNotEqual(fallback["id"],self.cfg["id"])
        for target,option in (("esp32p4",self.options),("esp32s3",dict(self.options,flash4=False))):
            with self.assertRaises(ValueError):
                product.configure(dict(self.spec,target=target),option)

    def test_profiles_are_separate_and_unprovisioned(self):
        ble=product.configure(self.spec,dict(self.options,transport="ble"))
        product.generate(self.base/"ble",ble)
        self.assertNotEqual(self.cfg["id"],ble["id"])
        self.assertIn("CONFIG_BOOTLOADER_APP_ROLLBACK_ENABLE=y",(self.root/"sdkconfig.defaults").read_text())
        self.assertIn("BLE_GATT_CHR_F_READ_AUTHEN",(self.base/"ble/main/transport.h").read_text())
        self.assertFalse(list(self.base.rglob("*.pem")))
        self.assertNotIn("esp_wifi",(self.base/"ble/main/CMakeLists.txt").read_text())
        self.assertIn("forge_wifi",(self.root/"CMakeLists.txt").read_text())
        self.assertIn("radio_poll();",(self.root/"main/main.c").read_text())

    def test_profile_width(self):
        certs=(b"ca",b"cert",b"key")
        self.assertEqual(len(self.g.profile("demo","12345678",certs)),2017)
        for name,password in (("","12345678"),("demo","short"),("a"*33,"12345678")):
            with self.assertRaises(ValueError):
                self.g.profile(name,password,certs)

    def test_telemetry_forwarding_and_command_binding(self):
        mqtt=Mock()
        relay=self.g.Relay(self.cfg,mqtt)
        frame=dict(version=1,type="telemetry",seq=1,timestamp_ms=1,payload=dict(app="forge_product",plan=self.cfg["id"],
                   uptime_ms=1,period_ms=1000,channels=1,reply_to=0,
                   target="esp32s3",slot=0,mode=2,level=1))
        relay.receive(json.dumps(frame).encode())
        frame["payload"]["plan"]="unrelated"
        relay.receive(json.dumps(frame).encode())
        self.assertEqual(mqtt.publish.call_count,1)
        self.assertEqual(mqtt.publish.call_args.args[0],"forge/"+self.cfg["id"]+"/telemetry")
        self.assertEqual(mqtt.publish.call_args.kwargs,dict(qos=1,retain=False))
        relay.online=True
        with self.assertRaises(ValueError):
            relay.submit(product_client.command(1,"wrong").encode())
        relay.submit(product_client.command(1,self.cfg["id"]).encode())
        relay.offline()
        self.assertIsNone(relay.pop())

    def test_local_dashboard_and_origin(self):
        relay=self.g.Relay(self.cfg)
        server,url=self.g.local_server(relay)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        parsed=urlsplit(url)
        conn=http.client.HTTPConnection(parsed.netloc,timeout=3)
        self.addCleanup(conn.close)
        conn.request("GET",parsed.path)
        self.assertIn(self.cfg["id"].encode(),conn.getresponse().read())
        relay.online=True
        for origin,status in (("http://invalid",403),("http://"+parsed.netloc,200)):
            conn.request("POST",parsed.path+"command",product_client.command(2,self.cfg["id"]),
                         {"Origin":origin})
            response=conn.getresponse()
            self.assertEqual(response.status,status)
            response.read()

    @unittest.skipUnless(importlib.util.find_spec("cryptography"),"requires cryptography")
    def test_private_pairing_and_mutual_tls(self):
        folder=self.base/"identity"
        ca,cert,key=self.g.certificates(folder)
        self.assertEqual(len(self.g.profile("demo","12345678",(ca,cert,key))),2017)
        with self.assertRaises(FileExistsError):
            self.g.certificates(folder)
        (self.base/"server.pem").write_bytes(cert+key)
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):
                pass
            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"ok")
        server=HTTPServer(("127.0.0.1",0),Handler)
        self.addCleanup(server.server_close)
        ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(str(self.base/"server.pem"))
        ctx.load_verify_locations(str(folder/"ca.pem"))
        ctx.verify_mode=ssl.CERT_REQUIRED
        server.socket=ctx.wrap_socket(server.socket,server_side=True)
        threading.Thread(target=server.serve_forever,daemon=True).start()
        self.addCleanup(server.shutdown)
        import socket
        connect=socket.create_connection
        with patch.object(socket,"create_connection",lambda addr,timeout:connect(server.server_address,timeout)):
            device=self.g.Device("127.0.0.1",folder)
            self.assertEqual(device.call("/frames"),b"ok")
            device.close()
            self.g.certificates(self.base/"other")
            with self.assertRaises(ssl.SSLError):
                self.g.Device("127.0.0.1",self.base/"other").call("/frames")

    def test_ble_chunk_delivery(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock
        relay=self.g.Relay(self.cfg)
        relay.online=True
        line=product_client.command(12,self.cfg["id"],3000).encode()
        relay.submit(line)
        writes=[]
        class Peripheral:
            is_connected=True

            async def __aenter__(self):
                return self

            async def __aexit__(self,*args):
                pass

            async def read_gatt_char(self,channel):
                self.is_connected=False
                return b"{}"

            async def write_gatt_char(self,channel,data,response):
                writes.append(data)
        found=dict(device=("fixture",SimpleNamespace(local_name="Forge-"+self.cfg["id"])))
        bleak=SimpleNamespace(BleakClient=Mock(return_value=Peripheral()),
                              BleakScanner=SimpleNamespace(discover=AsyncMock(return_value=found)))
        with patch.dict(sys.modules,bleak=bleak):
            asyncio.run(self.g.bluetooth(relay))
        self.assertEqual(writes[0],b"?")
        self.assertTrue(all(len(w)<=20 for w in writes))
        self.assertEqual(b"".join(writes[1:]),line+b"\n")

    def test_provision_protocol_without_hardware(self):
        import hashlib
        from types import SimpleNamespace
        blob=bytearray()
        cfg=self.cfg
        class Port:
            def __enter__(self):
                return self

            def __exit__(self,*args):
                pass

            def write(self,data):
                key,value=data.decode().strip().split()
                if key=="!BEGIN" and value==cfg["id"]:
                    self.reply="!READY"
                elif key=="!DATA":
                    blob.extend(bytes.fromhex(value))
                    self.reply="!NEXT "+str(len(blob))
                elif key=="!COMMIT" and value==hashlib.sha256(blob).hexdigest():
                    self.reply="!SAVED"
                else:
                    raise AssertionError("invalid provisioning message")

            def readline(self,size):
                return self.reply.encode()
        with patch("builtins.print"), patch.dict(sys.modules,serial=SimpleNamespace(Serial=Mock(return_value=Port()))), \
             patch("builtins.input",return_value="fixture"), patch.object(self.g.getpass,"getpass",return_value="12345678"), \
             patch.object(self.g,"certificates",return_value=(b"ca",b"cert",b"key")),patch("time.sleep"):
            self.g.provision(cfg,"mock",self.base/"identity")
            with self.assertRaises(ValueError):
                self.g.provision(cfg,"mock",self.root/"identity")
        self.assertEqual(bytes(blob),self.g.profile("fixture","12345678",(b"ca",b"cert",b"key")))

    def test_ota_requires_matching_config_and_explicit_update(self):
        import hashlib
        image=self.base/"app.bin"
        image.write_bytes(b"\xe9"+b"FORGE_WIFI_IMAGE_"+self.cfg["id"].encode())
        args=["gateway","ota","--host","127.0.0.1","--identity","identity","--image",str(image)]
        with patch("builtins.print"), patch.object(sys,"stderr",io.StringIO()), patch.object(sys,"argv",args), patch.object(self.g,"Device") as device:
            with patch("builtins.input",return_value=""):
                self.g.main()
                device.return_value.call.assert_not_called()
            with patch("builtins.input",return_value="UPDATE"):
                self.g.main()
                device.return_value.call.assert_called_once_with("/ota",image.read_bytes(),
                    {"X-SHA256":hashlib.sha256(image.read_bytes()).hexdigest()})
            image.write_bytes(b"\xe9wrong")
            with self.assertRaises(SystemExit):
                self.g.main()
