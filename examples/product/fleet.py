"""Local fleet console shipped with generated Forge projects. No remote control HTTP API."""
import argparse
import asyncio
import contextlib
import hashlib
import ipaddress
import json
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit, parse_qs

import client
import gateway

ROOT = Path(__file__).resolve().parent
FIELDS = {2: ("level",), 3: ("adc_raw",), 7: ("temperature_c", "humidity_pct")}
DAY = 86400


def read_config(path):
    cfg = json.loads(Path(path).read_text(encoding="utf-8"))
    if (not re.fullmatch("[a-f0-9]{20}", cfg["id"]) or not re.fullmatch("esp32[a-z0-9]*", cfg["target"])
            or not 1 <= len(cfg["channels"]) <= 16 or cfg.get("transport","serial") not in ("serial","wifi","ble")):
        raise ValueError("需要生成的 product.json")
    seen = set()
    for c in cfg["channels"]:
        if (type(c["slot"]) is not int or c["slot"] in seen or c["mode"] not in FIELDS
                or not isinstance(c["ref"], str)):
            raise ValueError("通道表无效")
        seen.add(c["slot"])
    return cfg


def ca_id(directory):
    return hashlib.sha256((Path(directory)/"ca.pem").read_bytes()).hexdigest()


def connect_device(device):
    if ca_id(device["identity"]) != device["pin"]:
        raise ValueError("配对证书已变化，请核对设备")
    return gateway.Device(device["endpoint"], Path(device["identity"]))


def channels(cfg):
    return {c["slot"]:c for c in cfg["channels"]}


def measurement(cfg, line):
    if len(line)>4096:
        return
    try:
        frame=json.loads(line)
    except (ValueError,RecursionError):
        return
    if not isinstance(frame,dict) or type(frame.get("version")) is not int or frame["version"]!=1:
        return
    p=frame.get("payload")
    if not isinstance(p,dict) or p.get("app")!="forge_product":
        return
    if (p.get("target"),p.get("plan"))!=(cfg["target"],cfg["id"]):
        raise ValueError("固件配置不匹配")
    if any(type(obj.get(k)) is not int or not 0<=obj[k]<2**63 for obj,k in
           ((frame,"seq"),(frame,"timestamp_ms"),(p,"uptime_ms"),(p,"period_ms"),(p,"channels"))):
        return
    if p["uptime_ms"]!=frame["timestamp_ms"] or p["channels"]!=len(cfg["channels"]) or not 1000<=p["period_ms"]<=60000:
        return
    slot=p.get("slot")
    if type(slot) is not int or slot not in channels(cfg):
        return
    row=channels(cfg)[slot]
    if frame.get("type")=="telemetry" and client.valid_reading(p,row["mode"]):
        values={k:p[k] for k in FIELDS[row["mode"]]}
    elif frame.get("type")=="error" and type(p.get("rc")) is int and p["rc"]:
        values={"rc":p["rc"]}
    else:
        return
    return dict(seq=frame["seq"],uptime=p["uptime_ms"],period=p["period_ms"],slot=slot,values=values)


class Fleet:
    def __init__(self,path,now=time.time):
        self.lock=threading.RLock()
        self.now=now
        self.path=path
        self.started=now()
        self.live={}
        self.db=sqlite3.connect(path,check_same_thread=False)
        self.db.row_factory=sqlite3.Row
        self.db.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS boards(name TEXT PRIMARY KEY,kind TEXT,endpoint TEXT,identity TEXT,
            pin TEXT,config TEXT,release TEXT,pending TEXT,UNIQUE(kind,endpoint));
        CREATE UNIQUE INDEX IF NOT EXISTS pairing ON boards(pin) WHERE pin!='';
        CREATE TABLE IF NOT EXISTS readings(name TEXT,ts REAL,plan TEXT,slot INTEGER,values_json TEXT);
        CREATE INDEX IF NOT EXISTS by_time ON readings(name,plan,slot,ts);
        CREATE INDEX IF NOT EXISTS retention ON readings(ts);
        CREATE TABLE IF NOT EXISTS events(ts REAL,name TEXT,kind TEXT,detail TEXT);
        """)
        self.prune()

    def prune(self):
        with self.lock,self.db:
            self.db.execute("DELETE FROM readings WHERE ts<?",(self.now()-30*DAY,))

    def devices(self):
        with self.lock:
            return {r["name"]:dict(dict(r),config=json.loads(r["config"])) for r in
                    self.db.execute("SELECT * FROM boards ORDER BY name")}

    def log(self,name,kind,text):
        self.db.execute("INSERT INTO events VALUES(?,?,?,?)",(self.now(),name,kind,text))

    def register(self,name,cfg,kind,endpoint,identity=None,label=None):
        if not re.fullmatch(r"[\w.-]{1,48}",name) or not endpoint.strip():
            raise ValueError("设备名须为 1–48 位文字、数字、点、下划线或连字符")
        if kind!="serial" and kind!=cfg.get("transport"):
            raise ValueError("通信方式与产品配置不匹配")
        folder=pin=""
        if kind=="wifi":
            if not identity:
                raise ValueError("需要配对目录")
            endpoint=str(ipaddress.IPv4Address(endpoint))
            folder=str(Path(identity).expanduser().resolve())
            pin=ca_id(folder)
            connect_device(dict(identity=folder,pin=pin,endpoint=endpoint)).close()
        elif kind=="ble":
            endpoint=endpoint.upper()
        with self.lock,self.db:
            self.db.execute("INSERT INTO boards VALUES(?,?,?,?,?,?,?,NULL)",
                            (name,kind,endpoint,folder,pin,json.dumps(cfg),label or cfg["id"]))
            self.log(name,"登记",cfg["target"]+" · "+cfg["id"])

    def note(self,name,text):
        if not isinstance(text,str) or not 1<=len(text.strip())<=500 or name not in self.devices():
            raise ValueError("请选择设备，记录长度 1–500 字")
        with self.lock,self.db:
            self.log(name,"维护",text.strip())

    def change(self,name,status):
        live=self.live.setdefault(name,dict(status="等待",slots={}))
        if live["status"]!=status:
            self.log(name,"状态",live["status"]+" → "+status)
            live["status"]=status
        return live

    def fail(self,name,reason):
        with self.lock,self.db:
            self.change(name,reason)

    def ingest(self,device,line):
        name,cfg=device["name"],device["config"]
        try:
            sample=measurement(cfg,line)
        except ValueError:
            self.fail(name,"版本不符")
            return
        if not sample:
            return
        with self.lock,self.db:
            t=self.now()
            live=self.live.setdefault(name,dict(status="等待",slots={}))
            slot=sample["slot"]
            if live.get("uptime",0)>sample["uptime"]:
                self.log(name,"重启","设备运行时间回退")
                live["slots"].clear()
            old=live["slots"].get(slot)
            if old and old["seq"]==sample["seq"] and old["uptime"]==sample["uptime"]:
                return
            live.update(last=t,period=sample["period"],uptime=sample["uptime"])
            live["slots"][slot]=dict(sample,ts=t)
            rc=sample["values"].get("rc")
            previous=old and old["values"].get("rc")
            if rc!=previous:
                self.log(name,"报警" if rc else "恢复",channels(cfg)[slot]["ref"]+" · "+(str(rc) if rc else "正常"))
            self.db.execute("INSERT INTO readings VALUES(?,?,?,?,?)",
                            (name,t,cfg["id"],slot,json.dumps(sample["values"])))
            self.health(device,live)

    def health(self,device,live):
        now=self.now()
        limit=live["period"]/1000+6
        stale=any(now-r["ts"]>limit for r in live["slots"].values())
        errors=any("rc" in r["values"] for r in live["slots"].values())
        status=("离线" if now-live["last"]>limit else "报警" if errors else "通道超时" if stale else
                "等待通道" if len(live["slots"])<len(device["config"]["channels"]) else "在线")
        if status=="等待通道" and now-self.started>75:
            status="通道超时"
        self.change(device["name"],status)

    def snapshot(self):
        with self.lock,self.db:
            boards=[]
            for name,device in self.devices().items():
                live=self.live.get(name,dict(status="等待",slots={}))
                if "last" in live and live["status"] not in ("离线","版本不符","连接异常"):
                    self.health(device,live)
                if live["status"]=="等待" and self.now()-self.started>75:
                    self.change(name,"离线")
                    live=self.live[name]
                cfg=device["config"]
                boards.append(dict(name=name,kind=device["kind"],target=cfg["target"],release=device["release"],
                    plan=cfg["id"],pending=bool(device["pending"]),channels=cfg["channels"],**live))
            events=[dict(row) for row in self.db.execute("SELECT * FROM events ORDER BY rowid DESC LIMIT 150")]
            return dict(boards=boards,events=events,now=self.now())

    def history(self,field,seconds):
        if seconds not in (600,3600,86400,604800,2592000) or field not in sum(FIELDS.values(),()):
            raise ValueError("历史查询范围无效")
        end=self.now()
        start=end-seconds
        # Run large history queries on a separate WAL reader so collection can continue.
        reader=(contextlib.nullcontext(self.db) if self.path==":memory:" else
                contextlib.closing(sqlite3.connect(self.path)))
        with reader as db:
            series=[]
            for name,d in self.devices().items():
                cfg=d["config"]
                for row in cfg["channels"]:
                    if field not in FIELDS[row["mode"]]:
                        continue
                    data=db.execute("""SELECT CAST((ts-?)*480/? AS INTEGER) AS bucket,
                        min(ts),min(json_extract(values_json,?)),max(json_extract(values_json,?))
                        FROM readings WHERE name=? AND ts BETWEEN ? AND ? AND plan=? AND slot=?
                        GROUP BY bucket ORDER BY bucket""",
                        (start,seconds,"$."+field,"$."+field,name,start,end,cfg["id"],row["slot"]))
                    series.append(dict(name=name,ref=row["ref"],points=[list(r) for r in data]))
            return dict(start=start,end=end,series=series)

    def finish(self,name,cfg,label,detail):
        with self.db:
            self.db.execute("UPDATE boards SET config=?,release=?,pending=NULL WHERE name=?",
                            (json.dumps(cfg),label,name))
            self.log(name,"升级",detail+" · "+cfg["id"]+" · "+label)

    def recover(self,name,version):
        d=self.devices()[name]
        if not d["pending"]:
            raise ValueError("没有待复核的升级")
        proposal=json.loads(d["pending"])
        expected=d if version=="old" else proposal
        print(name,expected["config"]["id"],expected["release"])
        if input("现场核对已稳定启动的版本，输入 VERIFIED > ")!="VERIFIED":
            raise ValueError("取消复核")
        uptime=probe(d,expected["config"])
        if version=="new" and uptime<200000:
            raise ValueError("新版运行不足 200 秒，请等待回滚窗口结束后复核")
        self.finish(name,expected["config"],expected["release"],"人工复核 "+version)

    def rollout(self,names,cfg,label,image,size,apply):
        if size<1 or len(set(names))!=len(names) or cfg.get("transport")!="wifi":
            raise ValueError("需要 Wi-Fi 工程、唯一设备和正数批量")
        marker=("FORGE_WIFI_IMAGE_"+cfg["id"]).encode()
        if len(image)<1024 or not image.startswith(b"\xe9") or marker not in image:
            raise ValueError("应用镜像与新工程不符")
        digest=hashlib.sha256(image).hexdigest()
        devices=self.devices()
        for name in names:
            d=devices[name]
            old=d["config"]
            if (d["kind"]!="wifi" or d["pending"] or cfg["id"]==old["id"] or
                    cfg["target"]!=old["target"] or channels(cfg)!=channels(old)):
                raise ValueError(name+" 不兼容、同配置或待复核")
            connect_device(d).close()
        print(cfg["target"],cfg["id"],label,"SHA-256",digest)
        proposal=json.dumps(dict(config=cfg,release=label,sha256=digest))
        for i in range(0,len(names),size):
            batch=names[i:i+size]
            print("批次",i//size+1,batch,flush=True)
            if not apply:
                continue
            if input("核对设备、备份及镜像后输入 UPDATE > ")!="UPDATE":
                raise ValueError("停止升级")
            for name in batch:
                d=devices[name]
                try:
                    probe(d,d["config"])
                    with self.db:
                        self.db.execute("UPDATE boards SET pending=? WHERE name=?",(proposal,name))
                        self.log(name,"升级",cfg["id"]+" · "+digest)
                    with contextlib.closing(connect_device(d)) as dev:
                        if dev.call("/ota",image,{"X-SHA256":digest})!=b"reboot":
                            raise ValueError("未收到重启应答")
                    deadline=time.monotonic()+145
                    while True:
                        time.sleep(2)
                        try:
                            probe(d,cfg)
                            break
                        except (OSError,RuntimeError):
                            if time.monotonic()>deadline-30:
                                raise
                    if (input(name+" 新配置采样通过，核对后输入 CONFIRM > ")!="CONFIRM"
                            or time.monotonic()>=deadline):
                        raise ValueError("未及时确认")
                    with contextlib.closing(connect_device(d)) as dev:
                        if dev.call("/confirm",b"",{"X-Plan":cfg["id"]})!=b"ok":
                            raise ValueError("未确认")
                    self.finish(name,cfg,label,"已确认")
                except BaseException:
                    with self.db:
                        self.log(name,"报警","升级停止，请复核设备")
                    raise


def probe(device,cfg):
    seq=secrets.randbelow(999999999)+1
    test=dict(seq=seq,config=cfg,period=None)
    with contextlib.closing(connect_device(device)) as dev:
        dev.call("/command",client.command(seq,cfg["id"]).encode())
        deadline=time.monotonic()+12
        while time.monotonic()<deadline:
            for line in dev.call("/frames").splitlines():
                result=client.consume(test,json.loads(line))
                if result:
                    if not result[0]:
                        raise ValueError(result[1])
                    print(device["name"],cfg["id"],test["readings"])
                    return test["uptime"]
            time.sleep(.3)
    raise TimeoutError("未完成全通道采样")


def watch(fleet,d):
    while True:
        try:
            if d["kind"]=="wifi":
                with contextlib.closing(connect_device(d)) as dev:
                    while True:
                        for line in dev.call("/frames").splitlines():
                            fleet.ingest(d,line)
                        time.sleep(.4)
            elif d["kind"]=="ble":
                relay=gateway.Relay(d["config"])
                relay.receive=lambda line:fleet.ingest(d,line)
                asyncio.run(gateway.bluetooth(relay,d["endpoint"]))
            else:
                import serial
                with serial.Serial(d["endpoint"],115200,timeout=.5) as port:
                    while True:
                        fleet.ingest(d,port.read_until(size=4096))
        except Exception as exc:
            print(d["name"],type(exc).__name__,flush=True)
        fleet.fail(d["name"],"连接异常")
        time.sleep(5)


def server(fleet):
    prefix="/"+secrets.token_urlsafe(24)+"/"

    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):
            pass

        def handle_request(self,post=False):
            url=urlsplit(self.path)
            host="127.0.0.1:"+str(self.server.server_port)
            if (self.headers.get("Host")!=host or not url.path.startswith(prefix)
                    or post and self.headers.get("Origin")!="http://"+host):
                return self.send_error(403)
            route=url.path[len(prefix):]
            mime="application/json"
            try:
                if post:
                    length=int(self.headers.get("Content-Length","0"))
                    if route!="note" or not 1<=length<=4096 or self.headers.get_content_type()!=mime:
                        return self.send_error(400)
                    data=json.loads(self.rfile.read(length))
                    fleet.note(data["name"],data["text"])
                    result={}
                elif not route:
                    result=(ROOT/"fleet.html").read_bytes()
                    mime="text/html"
                elif route=="state":
                    result=fleet.snapshot()
                elif route=="history":
                    query=parse_qs(url.query)
                    result=fleet.history(query["field"][0],int(query["seconds"][0]))
                else:
                    return self.send_error(404)
            except (ValueError,KeyError,TypeError,RecursionError):
                return self.send_error(400)
            body=result if isinstance(result,bytes) else json.dumps(result).encode()
            self.send_response(200)
            self.send_header("Content-Type",mime+"; charset=utf-8")
            self.send_header("Cache-Control","no-store")
            self.send_header("Referrer-Policy","no-referrer")
            self.send_header("X-Frame-Options","DENY")
            self.send_header("Content-Length",str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            self.handle_request()

        def do_POST(self):
            self.handle_request(True)

    http=ThreadingHTTPServer(("127.0.0.1",0),Handler)
    return http,"http://127.0.0.1:"+str(http.server_port)+prefix


def monitor(fleet):
    devices=fleet.devices()
    if not devices:
        raise ValueError("请先通过 add 登记板卡")
    http,url=server(fleet)
    for device in devices.values():
        threading.Thread(target=watch,args=(fleet,device),daemon=True).start()
    threading.Thread(target=http.serve_forever,daemon=True).start()
    print(url,flush=True)
    webbrowser.open(url)
    prune_at=time.monotonic()+3600
    while True:
        time.sleep(2)
        fleet.snapshot()
        if time.monotonic()>=prune_at:
            fleet.prune()
            prune_at=time.monotonic()+3600


def main():
    import os
    os.umask(0o077)
    parser=argparse.ArgumentParser()
    actions=parser.add_subparsers(dest="action",required=True)
    add=actions.add_parser("add")
    add.add_argument("name")
    add.add_argument("--product",default=ROOT/"product.json")
    add.add_argument("--label")
    add.add_argument("--identity")
    endpoint=add.add_mutually_exclusive_group(required=True)
    for flag in ("--port","--host","--ble"):
        endpoint.add_argument(flag)
    actions.add_parser("monitor")
    roll=actions.add_parser("rollout")
    roll.add_argument("names",nargs="+")
    for flag in ("--product","--image","--label"):
        roll.add_argument(flag,required=True)
    roll.add_argument("--batch-size",type=int,default=1)
    roll.add_argument("--apply",action="store_true")
    recover=actions.add_parser("recover")
    recover.add_argument("name")
    recover.add_argument("version",choices=("old","new"))
    args=parser.parse_args()
    folder=Path.home()/".forge-fleet"
    folder.mkdir(exist_ok=True)
    with (folder/"lock").open("a+b") as lock:
        try:
            if os.name=="nt":
                import msvcrt
                lock.seek(0)
                msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError:
            parser.error("请先退出其他 fleet 进程")
        fleet=Fleet(folder/"fleet.sqlite")
        try:
            if args.action=="add":
                kind="wifi" if args.host else "ble" if args.ble else "serial"
                fleet.register(args.name,read_config(args.product),kind,args.host or args.ble or args.port,
                               args.identity,args.label)
            elif args.action=="monitor":
                monitor(fleet)
            elif args.action=="recover":
                fleet.recover(args.name,args.version)
            else:
                fleet.rollout(args.names,read_config(args.product),args.label,
                              Path(args.image).read_bytes(),args.batch_size,args.apply)
        except (OSError,ValueError,TypeError,KeyError,RuntimeError,sqlite3.Error) as exc:
            parser.error(str(exc))
        except KeyboardInterrupt:
            pass


if __name__=="__main__":
    main()
