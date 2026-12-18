"""Local production fixture. Run in the activated ESP-IDF environment."""
import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import datetime, timezone
import hashlib
import html
import json
import multiprocessing
import os
from pathlib import Path
import re
import secrets
import sqlite3
import time

import client
from fleet import FIELDS, read_config

ROOT = Path(__file__).resolve().parent
HOME = Path.home()/".forge-factory"
BOUNDS = {"level": (0,1), "adc_raw": (0,65535), "temperature_c": (-45,130), "humidity_pct": (0,100)}


def stamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, indent=2)


def images(folder, cfg):
    folder = folder.resolve()
    args = json.loads((folder/"flasher_args.json").read_text(encoding="utf-8"))
    if args["extra_esptool_args"]["chip"] != cfg["target"]:
        raise ValueError("芯片与编译目标不一致")
    settings = args["flash_settings"]
    if set(settings) != {"flash_freq","flash_mode","flash_size"}:
        raise ValueError("Flash 参数不完整")
    size = re.fullmatch(r"([1-9][0-9]?)MB", settings["flash_size"])
    if not size:
        raise ValueError("需要明确的 Flash 容量")
    app = "forge_"+cfg.get("transport","product")+".bin"
    wanted = {"bootloader":"bootloader/bootloader.bin",
              "partition-table":"partition_table/partition-table.bin", "app":app}
    if cfg.get("transport") == "wifi":
        wanted["otadata"] = "ota_data_initial.bin"
    parts = []
    if len(args["flash_files"]) != len(wanted):
        raise ValueError("烧录文件清单不完整或存在额外分区")
    for key, name in wanted.items():
        row = args[key]
        offset = row["offset"]
        path = (folder/name).resolve()
        if (row["file"] != name or args["flash_files"][offset] != name or
                row["encrypted"] not in ("false",False) or folder not in path.parents):
            raise ValueError("仅支持原生未加密采集固件")
        data = path.read_bytes()
        if key == "app" and (cfg["id"].encode() not in data or b"!factory " not in data):
            raise ValueError("应用与生产配置不符，请重新编译")
        if key in ("app","bootloader") and not data.startswith(b"\xe9"):
            raise ValueError("无效镜像")
        parts.append((int(offset,0), data))
    parts.sort()
    end = 0
    for address, data in parts:
        end_next = address + len(data)
        if not data or address % 4096 or address < end or end_next > int(size[1])*1048576:
            raise ValueError("分区重叠、未对齐或超出容量")
        end = end_next
    manifest = dict(config=digest(encode(cfg).encode()), target=cfg["target"], plan=cfg["id"],
                    settings=settings, files={hex(a):digest(b) for a,b in parts})
    return manifest, parts


def template(cfg, manifest):
    limits = {str(c["slot"]):{k:[None,None] for k in FIELDS[c["mode"]]} for c in cfg["channels"]}
    return dict(batch="", build=manifest, limits=limits, units=[dict(port="",sn="")])


def label(value):
    if not isinstance(value,str) or not re.fullmatch("[A-Za-z0-9][A-Za-z0-9_-]{0,47}",value):
        raise ValueError("批次和序列号请用 1–48 位字母、数字、连字符或下划线，以字母或数字开头")
    return value


def validate(plan,cfg,manifest):
    expected = template(cfg,manifest)
    if set(plan)!=set(expected) or plan["build"]!=manifest:
        raise ValueError("配置或镜像摘要已变化，请复核构建")
    label(plan["batch"])
    units = plan["units"]
    if not isinstance(units,list) or not 1<=len(units)<=32:
        raise ValueError("一个批次需要 1–32 块板")
    for unit in units:
        if set(unit)!={"port","sn"} or not isinstance(unit["port"],str) or not unit["port"].strip():
            raise ValueError("请为每块板填写端口和序列号")
        label(unit["sn"])
    for field in ("port","sn"):
        if len({u[field].casefold() for u in units})!=len(units):
            raise ValueError("端口或序列号重复")
    if set(plan["limits"])!=set(expected["limits"]):
        raise ValueError("通道不完整")
    for slot,fields in expected["limits"].items():
        supplied=plan["limits"][slot]
        if set(supplied)!=set(fields):
            raise ValueError("测量项不完整")
        for field,pair in supplied.items():
            lo,hi=BOUNDS[field]
            if (not isinstance(pair,list) or len(pair)!=2 or
                    not all(type(n) in (int,float) and lo<=n<=hi for n in pair)
                    or pair[0]>pair[1] or field in ("level","adc_raw") and any(type(n)!=int for n in pair)):
                raise ValueError("请核对通道 "+slot+" 的 "+field+" 上下限")


def identify(esp):
    chip=esp.CHIP_NAME.lower().replace("-","")
    mac=bytes(esp.read_mac())
    if len(mac)!=6 or not any(mac) or mac[0]&1:
        raise ValueError("无法确认出厂 MAC")
    if esp.secure_download_mode or esp.get_flash_encryption_enabled() or esp.get_secure_boot_enabled():
        raise ValueError("不支持受保护板卡")
    return dict(chip=chip,mac=mac.hex(":"))


def inspect_port(port):
    import esptool
    with esptool.detect_chip(port) as esp:
        try:
            return identify(esp)
        finally:
            esptool.reset_chip(esp)


def sample(dev,cfg,mac,readings):
    nonce=secrets.token_hex(8)
    expected=f"FACTORY {nonce} {cfg['target']} {cfg['id']} {mac}".encode()
    deadline=time.monotonic()+20
    retry=0
    test=None
    while time.monotonic()<deadline:
        if test is None and time.monotonic()>=retry:
            dev.write(("\n!factory "+nonce+"\n").encode())
            retry=time.monotonic()+1
        line=dev.read_until(size=4096).strip()
        if test is None:
            if line.startswith(("FACTORY "+nonce+" ").encode()):
                if line!=expected:
                    raise ValueError("下载后板卡身份或配置不符")
                seq=secrets.randbelow(999999999)+1
                test=dict(config=cfg,seq=seq,period=None)
                dev.write((client.command(seq,cfg["id"])+"\n").encode())
            continue
        try:
            frame=json.loads(line)
        except (ValueError,RecursionError):
            continue
        result=client.consume(test,frame)
        readings.update(test.get("readings",{}))
        if result:
            if not result[0]:
                raise ValueError(result[1]+" "+str(test.get("error",{})))
            return
    raise TimeoutError("采集超时" if test else "身份复核超时")


def progress(unit, stage, **fields):
    # The desktop runs this copy in a private temporary directory.
    if os.environ.get("FORGE_FACTORY_EVENTS")=="1":
        name="event-"+label(unit["sn"]) if unit else "ready"
        path=ROOT/(name+".json")
        tmp=path.with_suffix(".tmp")
        tmp.write_text(encode(dict(unit,stage=stage,**fields)),encoding="utf-8")
        tmp.replace(path)


def station(unit,cfg,limits,settings,parts):
    import esptool
    import serial
    readings={}
    result=dict(status="待复核",stage="复核身份",readings=readings)
    try:
        with esptool.detect_chip(unit["port"]) as esp:
            if identify(esp)!={"chip":cfg["target"],"mac":unit["mac"]}:
                raise ValueError("板卡已变化，未写入")
            result["stage"]="烧录"
            progress(unit,"烧录")
            stub=esptool.run_stub(esp)
            esptool.attach_flash(stub)
            esptool.write_flash(stub,parts,**settings)
            result["stage"]="校验"
            progress(unit,"校验")
            esptool.verify_flash(stub,parts,**settings)
            esptool.reset_chip(stub)
        result["stage"]="串口测试"
        progress(unit,"串口测试")
        time.sleep(2)
        with serial.Serial(unit["port"],115200,timeout=.25,write_timeout=2) as dev:
            sample(dev,cfg,unit["mac"],readings)
        failed=[]
        for slot,fields in limits.items():
            for field,(low,high) in fields.items():
                value=readings[slot][field]
                if not low<=value<=high:
                    failed.append(f"{slot} / {field} = {value} 超出 [{low}, {high}]")
        result.update(stage="完成",status="不合格" if failed else "合格",detail="、".join(failed) or "全部测量项通过")
    except Exception as exc:
        result["detail"]=str(exc)[:250] if isinstance(exc,(ValueError,TimeoutError)) else type(exc).__name__
    return result


def database(path):
    db=sqlite3.connect(path)
    db.executescript("""
        CREATE TABLE IF NOT EXISTS devices(mac TEXT PRIMARY KEY,sn TEXT UNIQUE COLLATE NOCASE);
        CREATE TABLE IF NOT EXISTS batches(batch TEXT PRIMARY KEY COLLATE NOCASE,plan TEXT,started TEXT);
        CREATE TABLE IF NOT EXISTS results(batch TEXT,mac TEXT,body TEXT,PRIMARY KEY(batch,mac));
    """)
    return db


def register(db,plan,units):
    with db:
        db.execute("INSERT INTO batches VALUES(?,?,?)",(plan["batch"],encode(plan),stamp()))
        for unit in units:
            pair=(unit["mac"],unit["sn"])
            if not db.execute("SELECT 1 FROM devices WHERE mac=? AND sn=?",pair).fetchone():
                db.execute("INSERT INTO devices VALUES(?,?)",pair)
            db.execute("INSERT INTO results VALUES(?,?,?)",
                       (plan["batch"],unit["mac"],encode(dict(unit,status="待复核",stage="未收到结果"))))


def report(db,batch,folder):
    row=db.execute("SELECT batch,plan,started FROM batches WHERE batch=?",(label(batch),)).fetchone()
    if not row:
        raise ValueError("未找到批次")
    batch,raw,started=row
    units=[json.loads(r[0]) for r in db.execute("SELECT body FROM results WHERE batch=? ORDER BY rowid",(batch,))]
    plan=json.loads(raw)
    counts={k:sum(u["status"]==k for u in units) for k in ("合格","不合格","待复核")}
    rate=f"{counts['合格']/len(units):.1%}"
    data=dict(batch=batch,started=started,plan=plan,counts=counts,rate=rate,results=units)
    esc=html.escape
    page="""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>生产测试报告</title>
    <style>body{font:15px/1.6 system-ui;color:#183543;background:#eff4f7;margin:4%}
    section,table{background:white;border-radius:12px;padding:16px;margin:14px 0;width:100%;box-sizing:border-box}
    td,th{text-align:left;padding:10px;border-bottom:1px solid #dfe7ec}b{color:#007368}
    small{color:#536b7c}pre{white-space:pre-wrap;overflow-wrap:anywhere}em{color:#a43b15;font-style:normal}
    @media print{body{margin:0;background:white}}</style>"""
    page+=f"<small>FORGE　/　{esc(started)}　·　{esc(plan['build']['target'])}</small><h1>生产测试　{esc(batch)}</h1>"
    page+=f"<section><b>批次通过率　{rate}</b>　　总计 {len(units)}　"
    page+="　".join(f"{k} {n}" for k,n in counts.items())+"</section>"
    page+="<table><tr><th>序列号 / MAC</th><th>端口</th><th>结果</th><th>阶段与测量</th></tr>"
    for u in units:
        tag="b" if u["status"]=="合格" else "em"
        page+=f"<tr><td>{esc(u['sn'])}<br><small>{esc(u['mac'])}</small></td><td>{esc(u['port'])}</td>"
        page+=f"<td><{tag}>{u['status']}</{tag}></td><td>{esc(u['stage'])} · {esc(u.get('detail',''))}"
        for slot,reading in u.get("readings",{}).items():
            page+="<br><small>"+esc(slot+"　"+" · ".join(f"{k} {v}" for k,v in reading.items()))+"</small>"
        page+="</td></tr>"
    page+="</table><small>通过率按全部登记板卡计算。仅覆盖所选采集通道，待复核设备需单独检查。</small>"
    page+="<details><summary>配置、镜像摘要及验收范围</summary><pre>"+esc(raw)+"</pre></details></html>"
    for suffix,text in ((".json",encode(data)),(".html",page)):
        output=folder/("batch-"+batch+suffix)
        tmp=output.with_suffix(suffix+".tmp")
        tmp.write_text(text,encoding="utf-8")
        tmp.replace(output)
    print(output,counts,rate,flush=True)
    return counts["合格"]==len(units)


def execute(plan,cfg,parts,jobs,db,folder,pool):
    batch=plan["batch"]
    if db.execute("SELECT 1 FROM batches WHERE batch=?",(batch,)).fetchone():
        raise ValueError("批次号已使用，请查看历史报告")
    futures=[pool.submit(inspect_port,u["port"]) for u in plan["units"]]
    units=[]
    for unit,future in zip(plan["units"],futures):
        chip=future.result()
        if chip["chip"]!=cfg["target"] or any(u["mac"]==chip["mac"] for u in units):
            raise ValueError("芯片不匹配或 MAC 重复，整批未写入")
        prior=db.execute("SELECT mac,sn FROM devices WHERE mac=? OR sn=?",(chip["mac"],unit["sn"])).fetchall()
        if prior and prior!=[(chip["mac"],unit["sn"])]:
            raise ValueError("MAC 与已有序列号绑定冲突，整批未写入")
        units.append(dict(unit,**chip))
        progress(units[-1],"待确认")
        print(units[-1],flush=True)
    progress({},"待确认",units=units)
    if input("确认备份、板卡、夹具和镜像。将写入引导、分区表和应用，输入 FLASH "+batch+" > ")!="FLASH "+batch:
        raise ValueError("已取消，未烧录")
    register(db,plan,units)
    report(db,batch,folder)
    # Finish one wave before dispatching more. Never retry an ambiguous write.
    for i in range(0,len(units),jobs):
        active={pool.submit(station,u,cfg,plan["limits"],plan["build"]["settings"],parts):u
                for u in units[i:i+jobs]}
        stop=False
        for future in as_completed(active):
            unit=active[future]
            result=future.result()
            stop |= result["status"]=="待复核"
            with db:
                db.execute("UPDATE results SET body=? WHERE batch=? AND mac=?",
                           (encode(dict(unit,**result,finished=stamp())),batch,unit["mac"]))
            progress(unit,**result)
            print(unit["sn"],result["status"],result["detail"],flush=True)
            report(db,batch,folder)
        if stop:
            print("存在待复核设备，后续工位未启动")
            break
    return report(db,batch,folder)


def main():
    os.umask(0o077)
    parser=argparse.ArgumentParser()
    actions=parser.add_subparsers(dest="action",required=True)
    actions.add_parser("report").add_argument("batch")
    for action in ("init","run"):
        cmd=actions.add_parser(action)
        cmd.add_argument("file",type=Path)
        cmd.add_argument("--build",type=Path,default=ROOT/"build")
        if action=="run":
            cmd.add_argument("--apply",action="store_true")
            cmd.add_argument("--jobs",type=int,choices=range(1,9),default=2)
    args=parser.parse_args()
    if args.action!="report":
        cfg=read_config(ROOT/"product.json")
        manifest,parts=images(args.build,cfg)
        if args.action=="init":
            with args.file.open("x",encoding="utf-8") as output:
                output.write(encode(template(cfg,manifest))+"\n")
            print("请填写批次、端口、序列号和通道范围",args.file)
            return True
        plan=json.loads(args.file.read_text(encoding="utf-8"))
        validate(plan,cfg,manifest)
        print(encode(plan),flush=True)
        if not args.apply:
            print("离线预检通过，未连接设备")
            return True
    HOME.mkdir(exist_ok=True)
    with (HOME/"production.lock").open("a+b") as lock:
        try:
            if os.name=="nt":
                import msvcrt
                lock.seek(0)
                msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError:
            raise ValueError("已有生产任务正在运行") from None
        if args.action=="report":
            return locked_run(args)
        return locked_run(args,plan,cfg,parts)


def locked_run(args,plan=None,cfg=None,parts=None):
    db=database(HOME/"factory.sqlite")
    try:
        if args.action=="report":
            return report(db,args.batch,HOME)
        import esptool
        from serial.tools.list_ports import comports
        if not esptool.__version__.startswith("5."):
            raise ValueError("请使用 ESP-IDF 环境内的 esptool 5.x")
        ports={p.device for p in comports()}
        if any(u["port"] not in ports for u in plan["units"]):
            raise ValueError("存在未枚举的串口")
        with ProcessPoolExecutor(max_workers=args.jobs,mp_context=multiprocessing.get_context("spawn")) as pool:
            return execute(plan,cfg,parts,args.jobs,db,HOME,pool)
    finally:
        db.close()


if __name__=="__main__":
    try:
        raise SystemExit(0 if main() else 2)
    except (Exception,KeyboardInterrupt) as exc:
        raise SystemExit("批次停止，请核对报告和实物。"+str(exc))
