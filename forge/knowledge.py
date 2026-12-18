"""Rebuild project-scoped references from their current evidence. No external calls."""
from collections import Counter
import contextlib
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import unicodedata
import zipfile
import zlib

from . import chips
from .diagnostics import RULES
from .drawing import approved_results
from .projects import Projects

BAD = (ValueError, TypeError, KeyError, OSError, AttributeError, IndexError, RecursionError,
       RuntimeError, zipfile.BadZipFile, zlib.error)
MARKER = re.compile(r"\[\[kb:(?:([a-zA-Z0-9_-]{1,64}):)?([a-f0-9]{20})\]\]")
CHECKS = {
    "level":"复核夹具固定电平、输入上下拉与接线，再对照原理图网络复测。",
    "adc_raw":"先复核参考输入、量程和测试阈值，再检查分压及采样网络。",
    "temperature_c":"先比较参考温度与稳定时间，再核对传感器附近的热源和布局。",
    "humidity_pct":"先比较参考湿度和夹具环境，再核对传感器开孔与遮挡。"
}


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def text(value):
    return " ".join(str(value).split())[:100]


def card(project,kind,title,source,lines,*,run="",usable=True,proof=""):
    item=dict(project=project,kind=kind,title=text(title),source=source,run=run,
              lines=lines,usable=usable)
    item["key"]=sha(json.dumps([item,proof],sort_keys=True).encode())[:20]
    return item


def design_cards(engine, project, run):
    rid=run["id"]
    results=approved_results(engine,project,rid,run["revision"])
    sensors,pins,circuit=[results[k]["deliverable"] for k in ("sensors","mcu_pins","circuit")]
    if any(d.get("simulated") for d in (sensors,pins,circuit)):
        raise ValueError("模拟方案")
    chip=text(pins["mcu"]["mpn"])
    source=f'{project} · {rid} · v{run["revision"]} · 三次审核'
    proof=results["schematic_review"]["snapshots"]
    refs={r["peripheral_id"]:r["ref"] for r in circuit["peripheral_components"]}
    parts={r["ref"]:r for r in circuit["bom"]}
    routes={str(p["package_pin"]):p for p in pins["pins"]}
    entries=[]
    for row in sensors.get("sensors",[])+sensors.get("other_peripherals",[]):
        ref=refs[row["id"]]
        lines=[("传感器" if row in sensors.get("sensors",[]) else "外设")+" · "+text(row.get("category","")),f'{chip} · {text(ref)} · {text(row["interface"])} · {text(row.get("voltage",""))}',
               '资料编号 '+' / '.join(map(text,row.get("source_ids",[])))]
        for link in pins["peripheral_links"]:
            if link["peripheral_id"]==row["id"]:
                pin=routes[str(link["package_pin"])]
                lines.append(f'{text(link["signal"])} → {text(pin["net"])} → {text(pin["pin_name"])}（封装脚 {text(pin["package_pin"])}）')
        entries.append(card(project,"器件",row["mpn"],source,lines,run=rid,proof=proof))
    for block in circuit["design_blocks"]:
        if block["status"]=="not_applicable" or not block["refs"]:
            continue
        names={"power":"供电","reset_boot":"复位与启动","usb":"USB","clock":"时钟","memory":"存储",
               "rf":"射频","debug":"调试","sensors":"传感器","interfaces_protection":"接口保护"}
        lines=["网络 · "+" / ".join(map(text,block["nets"]))]
        nets=set(block["nets"])
        for ref in block["refs"]:
            for component in circuit["components"]:
                if component["ref"]==ref:
                    links=[text(p["number"])+"→"+text(p["net"]) for p in component["pins"] if p.get("net") in nets]
                    if links:
                        lines.append(text(ref)+" · "+" / ".join(links))
        for ref in block["refs"]:
            part=parts[ref]
            lines.append(" · ".join(text(x) for x in [ref,part["mpn"],part["value"],part["footprint"],part["lcsc"]]))
        entries.append(card(project,"电路",chip+" · "+names.get(block["name"],"")+" "+text(block["name"]),source,
                            lines,run=rid,proof=proof))
    return entries


def materials(root,project):
    index=root/"sources/index.json"
    if not index.exists() or index.is_symlink() or index.parent.is_symlink():
        return
    seen=set()
    for row in json.loads(index.read_text(encoding="utf-8")):
        try:
            path=(root/row["path"]).resolve()
            if path.parent!=index.parent or path.stat().st_size>512000:
                continue
            raw=path.read_bytes()
            if sha(raw)!=row["sha256"]:
                continue
            key=(row["sha256"],row["id"])
            if key in seen:
                continue
            seen.add(key)
            # Only index likely part codes from excerpts. Never copy the source text into a prompt.
            codes=re.findall(r"\b[A-Z]{1,10}[-_]?\d[A-Z0-9_-]{1,26}\b",raw.decode("utf-8"))
            yield card(project,"资料",row["title"],project+" · "+text(row["id"]),
                       [text(row["locator"]), "型号线索 · "+" / ".join(list(dict.fromkeys(codes))[:12]),
                        "已核对摘录摘要，资料真实性和适用版本仍需核实。"],usable=False)
        except BAD:
            continue


def fault_lines(events):
    return [f"{title} × {events[key]} · {advice}" for key,(_,title,advice) in RULES.items()
            if type(events.get(key)) is int and events[key]>0]


def image_key(files):
    if not isinstance(files,dict) or len(files)<3:
        return None
    entries=[]
    for offset,value in files.items():
        checksum=value["sha256"] if isinstance(value,dict) else value
        if not re.fullmatch("[a-f0-9]{64}",checksum):
            return None
        entries.append((int(offset,0),checksum))
    return tuple(sorted(entries))


def archive(project,path,plans,designs):
    name=path.name
    source=project+" · "+path.parent.parent.name+" / "+name
    if name.endswith("_product.zip"):
        with zipfile.ZipFile(path) as bundle:
            if bundle.getinfo("product.json").file_size<=128000:
                cfg=json.loads(bundle.read("product.json"))
                if cfg["run"] in designs:
                    plans[cfg["id"]]=cfg["target"]
        return
    if path.stat().st_size>1024000:
        raise ValueError("报告过大")
    raw=path.read_text(encoding="utf-8")
    if name.endswith("_idf-build.json"):
        info=json.loads(raw)
        if info.get("ok") is True and info.get("kind")=="product":
            if info.get("product_id"):
                plans[info["product_id"]]=info["target"]
            else:
                # Older build reports lack a configuration ID. Match the entire flash set.
                key=image_key(info.get("files"))
                if key:
                    plans[key]=info["target"]
        return
    if name.endswith("_diagnosis.json"):
        data=json.loads(raw)
        lines=fault_lines(data["events"])
        for m in data.get("mapping",[]):
            if m.get("mismatch"):
                lines.append(f'核对 {text(m["net"])} · GPIO{int(m["actual"])} 与审核 GPIO{int(m["expected"])} 不同')
        if lines:
            return card(project,"故障",text(data.get("chip") or "目标未确认")+" · 串口诊断",source,lines)
        return
    body=raw.rsplit("```json\n",1)[-1].split("\n```",1)[0]
    data=json.loads(body)
    lines=fault_lines(data.get("events",{}))
    for change in data["changes"]:
        lines.append(f'{text(change["net"])} · GPIO{int(change["actual"])} → GPIO{int(change["expected"])}')
    result="已保存修改，未证明修复"
    if name.endswith("_regression.md"):
        if data.get("same_test") is not True:
            result="回归条件不同，无法比较"
        elif data.get("status")!="passed":
            result="回归失败"
        elif data.get("post_events"):
            result="命令通过，仍有异常"
        else:
            result="同一命令复测通过，仍需核实实物"
    return card(project,"维修",text(data["target"])+" · "+result,source,lines)


def quality(home,project,plans):
    path=home/"factory.sqlite"
    if not plans or not path.is_file():
        return
    with contextlib.closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=1)) as db:
        db.execute("BEGIN")
        for batch,raw in db.execute("SELECT batch,plan FROM batches ORDER BY rowid DESC"):
            plan=json.loads(raw)
            build=plan["build"]
            if plans.get(build["plan"])!=build["target"]:
                key=image_key(build.get("files"))
                if not key or plans.get(key)!=build["target"]:
                    continue
            counts=Counter()
            failed=Counter()
            for body, in db.execute("SELECT body FROM results WHERE batch=?",(batch,)):
                unit=json.loads(body)
                counts[unit["status"]]+=1
                if unit["status"]!="不合格":
                    continue
                for slot,fields in plan["limits"].items():
                    reading=unit.get("readings",{}).get(slot,{})
                    for field,(lo,hi) in fields.items():
                        if field in CHECKS and field in reading and not lo<=reading[field]<=hi:
                            failed[slot,field]+=1
            if not (counts["不合格"] or counts["待复核"]):
                continue
            lines=[f'登记 {sum(counts.values())} · 不合格 {counts["不合格"]} · 待复核 {counts["待复核"]}']
            for (slot,field),n in failed.most_common():
                lo,hi=plan["limits"][slot][field]
                lines.append(f"通道 {slot} · {field} 超限 {n} 次 · 范围 [{lo}, {hi}] · {CHECKS[field]}")
            if counts["待复核"]:
                lines.append("先查工位、夹具和通信记录，待复核数不能作为硬件缺陷数。")
            yield card(project,"生产",text(build["target"])+" · 批次异常",
                       project+" · "+text(batch)+" · "+text(build["plan"]),lines)


def collect(engine,project,home=None):
    root=Projects(engine.root).path(project)
    items=[]
    skipped=0
    plans={}
    with contextlib.closing(engine.store.connect()) as db:
        runs=db.execute("""SELECT id,json_extract(body,'$.status') FROM runs
            WHERE json_extract(body,'$.project')=? AND json_extract(body,'$.workflow')='esp32-sensor-design'
            ORDER BY rowid DESC""",(project,)).fetchall()
    designs={rid for rid,_ in runs}
    for rid,status in runs:
        if status!="completed":
            skipped+=1
            continue
        try:
            items.extend(design_cards(engine,project,engine.store.project_run(rid,project)))
        except BAD:
            skipped+=1
    try:
        items.extend(materials(root,project))
    except BAD:
        skipped+=1
    for path in sorted((root/"conversations").glob("*/outputs/*"),reverse=True):
        if not path.name.endswith(("_repair.md","_regression.md","_diagnosis.json","_product.zip","_idf-build.json")):
            continue
        try:
            if path.resolve()!=path or not path.is_file():
                continue
            row=archive(project,path,plans,designs)
            if row:
                items.append(row)
        except BAD:
            skipped+=1
    try:
        items.extend(quality(home or Path.home()/".forge-factory",project,plans))
    except BAD+(sqlite3.Error,):
        skipped+=1
    for c in chips.select()["items"]:
        items.append(card(project,"芯片",c["mpn"],"本地选型目录 · "+chips.SOURCE,
                          [f'{c["series"]} · {c["package"]} · GPIO 目录上限 {c["gpio_max"]}',
                           "须按具体订购型号核对数据手册和可用引脚。"+(c["notice"] or "")],usable=False))
    return items,skipped


def normalize(value):
    value=unicodedata.normalize("NFKC",value).lower()
    return re.sub(r"[-_‐‑–]","",value)


def search(engine,project,query="",kind="",exclude="",home=None,offset=0,others=False):
    if type(offset) is not int or offset<0:
        raise ValueError("页码无效")
    if not isinstance(query,str) or len(query)>1500:
        raise ValueError("请输入不超过 1500 字的查询")
    items,skipped=collect(engine,project,home)
    if others is True:
        for other in Projects(engine.root).list():
            if other["id"]!=project:
                more,missing=collect(engine,other["id"],home)
                items.extend(row for row in more if row["usable"])
                skipped+=missing
    terms=set(re.findall(r"[a-z0-9]{2,}|[\u4e00-\u9fff]+",normalize(query)))
    for word in ("温湿度","湿度","温度","按键","电源","复位","串口","故障","超限","看门狗","欠压","回归","维修","传感器","引脚"):
        if word in query:
            terms.add(word)
    aliases={"温度":"temperaturec","湿度":"humiditypct","按键":"level","电源":"power","复位":"resetboot","引脚":"gpio"}
    terms.update(aliases[k] for k in aliases if k in terms)
    if "温湿度" in query:
        terms.update(("temperaturec","humiditypct"))
    found=[]
    for entry in items:
        if (kind and entry["kind"]!=kind) or (exclude and entry["run"]==exclude):
            continue
        title=normalize(entry["title"])
        body=normalize(" ".join([entry["kind"],entry["source"],*entry["lines"]]))
        def hit(term):
            if term.startswith("esp32") and term!="esp32":
                return bool(re.search(r"(?<![a-z0-9])"+re.escape(term)+r"(?![0-9])",title+" "+body))
            return term in title or term in body
        matched=sorted(t for t in terms if hit(t))
        if query.strip() and not matched:
            continue
        score=sum(5 if t in title else 2 for t in matched)+(3 if entry["usable"] else 0)
        found.append((score,dict(entry,matched=matched)))
    found.sort(key=lambda pair:-pair[0])
    return dict(items=[row for _,row in found[offset:offset+40]],total=len(found),skipped=skipped)


def resolve(engine,project,goal):
    keys=list(dict.fromkeys(MARKER.findall(goal)))
    if goal.count("[[kb:")!=len(MARKER.findall(goal)):
        raise ValueError("历史引用格式不完整，请重新选择")
    if not keys:
        return []
    if len(keys)>4:
        raise ValueError("一次最多引用 4 条经验")
    selected=[]
    catalogs={}
    for source,key in keys:
        source=source or project
        if source not in catalogs:
            entries,_=collect(engine,source)
            catalogs[source]={r["key"]:r for r in entries if r["usable"]}
        if key not in catalogs[source]:
            raise ValueError("历史引用已失效或来源不符，请重新检索")
        selected.append(catalogs[source][key])
    if len(json.dumps(selected,ensure_ascii=False))>12000:
        raise ValueError("所选经验过长，请减少引用或选择更小的电路模块")
    return selected
