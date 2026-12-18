"""Local wireless bridge for a generated Forge product. Python 3.10+."""
import argparse
import asyncio
from collections import deque
import datetime as dt
import getpass
import hashlib
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import json
import os
from pathlib import Path
import queue
import secrets
import socket
import ssl
import threading
import time
import webbrowser

from client import command, valid_reading

ROOT = Path(__file__).resolve().parent
CHANNEL = "e1761801-7f55-4f8b-b111-85c8b8db21bf"
SERVICE = "e1761800-7f55-4f8b-b111-85c8b8db21bf"


def certificates(directory):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization as fmt
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import ExtendedKeyUsageOID as Usage, NameOID
    now = dt.datetime.now(dt.timezone.utc)

    def issue(name, issuer=None, usage=None):
        key = ec.generate_private_key(ec.SECP256R1())
        subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
        signer, parent = issuer if issuer else (key, subject)
        builder = (x509.CertificateBuilder().subject_name(subject).issuer_name(parent)
                   .serial_number(x509.random_serial_number()).public_key(key.public_key())
                   .not_valid_before(now-dt.timedelta(days=1)).not_valid_after(now+dt.timedelta(days=730))
                   .add_extension(x509.BasicConstraints(ca=issuer is None,path_length=None),critical=True))
        if usage:
            builder = builder.add_extension(x509.ExtendedKeyUsage([usage]),critical=False)
        if usage == Usage.SERVER_AUTH:
            builder = builder.add_extension(x509.SubjectAlternativeName([x509.DNSName(name)]),critical=False)
        cert = builder.sign(signer,hashes.SHA256()).public_bytes(fmt.Encoding.PEM)
        private = key.private_bytes(fmt.Encoding.PEM,fmt.PrivateFormat.TraditionalOpenSSL,fmt.NoEncryption())
        return cert,private,(key,subject)

    ca,_,signer = issue("Forge local CA")
    cert,key,_ = issue("forge.local",signer,Usage.SERVER_AUTH)
    client,private,_ = issue("Forge gateway",signer,Usage.CLIENT_AUTH)
    directory.mkdir(parents=True,mode=0o700,exist_ok=False)
    for name,data in (("ca.pem",ca),("client.pem",client),("client.key",private)):
        with os.fdopen(os.open(directory/name,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600),"wb") as f:
            f.write(data)
    return ca,cert,key


def profile(ssid,password,identity):
    values=(ssid.encode(),password.encode(),*identity)
    limits=(33,64,768,768,384)
    if len(values[1])<8 or any(not b or b'\0' in b or len(b)>=limit for b,limit in zip(values,limits)):
        raise ValueError("请检查 SSID、8–63 字节密码及证书长度")
    return b"".join(b.ljust(n,b'\0') for b,n in zip(values,limits))


def provision(cfg,port,directory):
    import serial
    directory=directory.expanduser().resolve()
    if directory==ROOT or ROOT in directory.parents:
        raise ValueError("凭据必须存放在工程外的独立目录")
    if directory.exists():
        raise ValueError("请指定新的本地凭据目录，不覆盖原有文件")
    name=input("Wi-Fi SSID > ")
    password=getpass.getpass("Wi-Fi 密码 > ")
    profile(name,password,(b"ca",b"cert",b"key"))
    with serial.Serial(port,115200,timeout=.3,write_timeout=2) as dev:
        def exchange(line,expected):
            dev.write((line+"\n").encode())
            deadline=time.monotonic()+5
            while time.monotonic()<deadline:
                if dev.readline(1024).strip()==expected.encode():
                    return
            raise RuntimeError("板卡未确认，请核对串口、固件和配置")
        time.sleep(2)
        exchange("!BEGIN "+cfg["id"],"!READY")
        blob=profile(name,password,certificates(directory))
        for i in range(0,len(blob),32):
            part=blob[i:i+32]
            exchange("!DATA "+part.hex(),"!NEXT "+str(i+len(part)))
        exchange("!COMMIT "+hashlib.sha256(blob).hexdigest(),"!SAVED")
    print("板卡正在重启，请妥善保管本地凭据目录。")


class Device(http.client.HTTPSConnection):
    def __init__(self,ip,folder):
        ctx=ssl.create_default_context(cafile=str(folder/"ca.pem"))
        ctx.load_cert_chain(str(folder/"client.pem"),str(folder/"client.key"))
        super().__init__("forge.local",timeout=15,context=ctx)
        self.ip=str(ipaddress.IPv4Address(ip))

    def connect(self):
        with socket.create_connection((self.ip,443),timeout=self.timeout) as raw:
            self.sock=self._context.wrap_socket(raw,server_hostname=self.host)

    def call(self,path,body=None,headers=None):
        try:
            self.request("GET" if body is None else "POST",path,body,headers or {})
            response=self.getresponse()
            data=response.read(16384)
            if response.status!=200:
                raise RuntimeError("设备未接受请求 "+str(response.status))
            return data
        except Exception:
            self.close()
            raise


def discover(cfg):
    # Passive announcements only. No connection is made based on an announcement.
    with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as sock:
        sock.bind(("",39818))
        sock.settimeout(1)
        end=time.monotonic()+12
        found=set()
        while time.monotonic()<end:
            try:
                data,peer=sock.recvfrom(128)
            except socket.timeout:
                continue
            if data==("FORGE1 "+cfg["id"]).encode() and peer[0] not in found:
                found.add(peer[0])
                print("匹配配置的广播地址（连接时需验证证书）",peer[0],flush=True)


def mqtt_client(host,user,ca):
    import paho.mqtt.client as mqtt
    client=mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    client.tls_set_context(ssl.create_default_context(cafile=ca))
    if user:
        client.username_pw_set(user,getpass.getpass("MQTT 密码 > "))
    client.max_queued_messages_set(100)
    client.connect(host,8883,60)
    client.loop_start()
    return client


class Relay:
    def __init__(self,cfg,broker=None):
        self.cfg=cfg
        self.broker=broker
        self.rows={c["slot"]:c for c in cfg["channels"]}
        self.frames=deque(maxlen=256)
        self.lock=threading.Lock()
        self.commands=queue.Queue(4)
        self.online=False

    def receive(self,data):
        if len(data)>384:
            return
        try:
            frame=json.loads(data)
        except (ValueError,RecursionError):
            return
        if not isinstance(frame,dict) or type(frame.get("version")) is not int or frame["version"]!=1:
            return
        p=frame.get("payload")
        if not isinstance(p,dict) or p.get("app")!="forge_product" or p.get("target")!=self.cfg["target"] or p.get("plan")!=self.cfg["id"]:
            return
        if (any(type(obj.get(key)) is not int or obj[key]<0 for obj,key in (
                (frame,"seq"),(frame,"timestamp_ms"),(p,"uptime_ms"),(p,"channels"),(p,"period_ms"),(p,"reply_to")))
                or p["channels"]!=len(self.rows) or p["uptime_ms"]!=frame["timestamp_ms"]
                or not 1000<=p["period_ms"]<=60000):
            return
        typ=frame.get("type")
        if typ=="telemetry":
            slot=p.get("slot")
            if type(slot) is not int or slot not in self.rows or not valid_reading(p,self.rows[slot]["mode"]):
                return
        elif typ not in ("ack","error","hello"):
            return
        with self.lock:
            self.frames.append(data.strip()+b"\n")
        if self.broker and typ in ("telemetry","error"):
            self.broker.publish("forge/"+self.cfg["id"]+"/"+typ,data.strip(),qos=1,retain=False)

    def submit(self,data):
        obj=json.loads(data)
        p=obj["payload"]
        expected=command(obj["seq"],self.cfg["id"],p.get("ms"))
        if not self.online or data.strip()!=expected.encode():
            raise ValueError("设备离线或命令不匹配")
        self.commands.put_nowait((time.monotonic(),data.strip()))

    def pop(self):
        try:
            at,line=self.commands.get_nowait()
            if time.monotonic()-at<2:
                return line
        except queue.Empty:
            pass

    def offline(self):
        self.online=False
        while not self.commands.empty():
            self.pop()


def local_server(relay):
    prefix="/"+secrets.token_hex(24)+"/"
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):
            pass

        def answer(self,data,mime):
            self.send_response(200)
            self.send_header("Content-Type",mime)
            self.send_header("Cache-Control","no-store")
            self.send_header("Referrer-Policy","no-referrer")
            self.send_header("X-Frame-Options","DENY")
            self.send_header("Content-Length",str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.headers.get("Host")!=host:
                return self.send_error(403)
            if self.path==prefix:
                self.answer((ROOT/"dashboard.html").read_bytes(),"text/html; charset=utf-8")
            elif self.path==prefix+"frames":
                if not relay.online:
                    return self.send_error(503)
                with relay.lock:
                    data=b"".join(relay.frames)
                    relay.frames.clear()
                self.answer(data,"application/x-ndjson")
            else:
                self.send_error(404)

        def do_POST(self):
            if self.path!=prefix+"command" or self.headers.get("Host")!=host or self.headers.get("Origin")!="http://"+host:
                return self.send_error(403)
            try:
                size=int(self.headers.get("Content-Length",0))
                if not 1<=size<224:
                    raise ValueError()
                relay.submit(self.rfile.read(size))
            except (ValueError,TypeError,KeyError,AttributeError,queue.Full):
                return self.send_error(400)
            self.answer(b"ok","text/plain")
    server=ThreadingHTTPServer(("127.0.0.1",0),Handler)
    host="127.0.0.1:"+str(server.server_port)
    threading.Thread(target=server.serve_forever,daemon=True).start()
    return server,"http://"+host+prefix


async def bluetooth(relay,address=None):
    from bleak import BleakClient,BleakScanner
    found=await BleakScanner.discover(timeout=5,return_adv=True,service_uuids=[SERVICE])
    devices=[dev for dev,adv in found.values() if adv.local_name=="Forge-"+relay.cfg["id"]
             and (not address or dev.address.upper()==address.upper())]
    if len(devices)!=1:
        raise RuntimeError("未找到唯一的匹配板卡")
    async with BleakClient(devices[0],timeout=60) as dev:
        while dev.is_connected:
            await dev.write_gatt_char(CHANNEL,b"?",response=True)
            line=bytes(await dev.read_gatt_char(CHANNEL))
            relay.online=True
            if line!=b"-":
                relay.receive(line)
            else:
                await asyncio.sleep(.2)
            msg=relay.pop()
            if msg:
                msg+=b"\n"
                for i in range(0,len(msg),20):
                    await dev.write_gatt_char(CHANNEL,msg[i:i+20],response=True)


def run(relay,device):
    server,url=local_server(relay)
    print(url,flush=True)
    webbrowser.open(url)
    try:
        while True:
            try:
                if device is None:
                    asyncio.run(bluetooth(relay))
                else:
                    for line in device.call("/frames").splitlines():
                        relay.receive(line)
                    relay.online=True
                    msg=relay.pop()
                    if msg:
                        device.call("/command",msg)
                    time.sleep(.3)
            except Exception as exc:
                relay.offline()
                print("无线连接中断，3 秒后重试",type(exc).__name__,flush=True)
                time.sleep(3)
            finally:
                if device is None:
                    relay.offline()
    finally:
        server.shutdown()
        server.server_close()


def main():
    cfg=json.loads((ROOT/"product.json").read_text(encoding="utf-8"))
    parser=argparse.ArgumentParser()
    parser.add_argument("action",choices=["setup","discover","monitor","ota","confirm"])
    parser.add_argument("--port")
    parser.add_argument("--host")
    parser.add_argument("--identity",type=Path)
    parser.add_argument("--image",type=Path)
    parser.add_argument("--mqtt")
    parser.add_argument("--mqtt-user")
    parser.add_argument("--mqtt-ca")
    args=parser.parse_args()
    device=None
    if cfg["transport"]=="wifi":
        if args.action=="discover":
            return discover(cfg)
        if not args.identity:
            parser.error("需要 --identity 指定本机私有目录")
        args.identity=args.identity.expanduser()
        if args.action=="setup":
            if not args.port:
                parser.error("需要 --port")
            return provision(cfg,args.port,args.identity)
        if not args.host:
            parser.error("需要 --host 指定板卡 IPv4 地址")
        device=Device(args.host,args.identity)
        if args.action=="ota":
            if not args.image:
                parser.error("请选择新版本应用镜像")
            image=args.image.read_bytes()
            if not image.startswith(b"\xe9") or ("FORGE_WIFI_IMAGE_"+cfg["id"]).encode() not in image:
                parser.error("请从与镜像匹配的新版本工程执行升级")
            digest=hashlib.sha256(image).hexdigest()
            print("应用 SHA-256",digest)
            if input("核对板卡和可信镜像后输入 UPDATE > ")=="UPDATE":
                print(device.call("/ota",image,{"X-SHA256":digest}).decode())
            return
        if args.action=="confirm":
            print(device.call("/confirm",b"",{"X-Plan":cfg["id"]}).decode())
            return
    elif args.action!="monitor":
        parser.error("BLE 模式只提供 monitor")
    broker=mqtt_client(args.mqtt,args.mqtt_user,args.mqtt_ca) if args.mqtt else None
    try:
        run(Relay(cfg,broker),device)
    finally:
        if broker:
            broker.disconnect()
            broker.loop_stop()


if __name__=="__main__":
    main()
