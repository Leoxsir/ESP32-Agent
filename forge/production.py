"""Local production jobs use the activated SDK interpreter, never the desktop Python."""
from collections import Counter
import contextlib
import hashlib
import html
import io
import json
from pathlib import Path
import secrets
import sqlite3
import subprocess
import tempfile
import threading
import time

from . import product
from .idf import fingerprint, images


def history(home, batch=None):
    path=home/"factory.sqlite"
    if not path.exists():
        if batch is None:
            return []
        raise ValueError("未找到生产台账")
    try:
        with contextlib.closing(sqlite3.connect(path.as_uri()+"?mode=ro",uri=True)) as db:
            db.execute("BEGIN")
            query="SELECT batch,started,plan FROM batches"
            rows=db.execute(query+" ORDER BY rowid DESC") if batch is None else db.execute(
                query+" WHERE batch=?",(batch,))
            data=[]
            for name,started,raw in rows:
                plan=json.loads(raw)
                results=[json.loads(x[0]) for x in db.execute(
                    "SELECT body FROM results WHERE batch=? ORDER BY rowid",(name,))]
                counts=Counter(u["status"] for u in results)
                faults=Counter("测量超限" if u["status"]=="不合格" else u["stage"]
                               for u in results if u["status"]!="合格")
                item=dict(batch=name,started=started,target=plan["build"]["target"],total=len(results),
                          passed=counts["合格"],failed=counts["不合格"],pending=counts["待复核"],
                          rate=counts["合格"]/max(1,len(results)),faults=dict(faults))
                if batch is not None:
                    return dict(item,plan=plan,units=results)
                data.append(item)
            if batch is not None:
                raise ValueError("未找到批次")
            return data
    except sqlite3.Error as exc:
        raise ValueError("生产台账暂不可读") from exc


def workbook(record):
    try:
        import xlsxwriter
    except ImportError:
        raise ValueError("请安装 production 依赖后导出工作簿") from None
    output=io.BytesIO()
    with xlsxwriter.Workbook(output,{"in_memory":True,"strings_to_formulas":False,
                                     "strings_to_urls":False}) as book:
        head=book.add_format({"bold":True,"bg_color":"#135E58","font_color":"white","valign":"vcenter"})
        pct=book.add_format({"num_format":"0.0%"})
        def sheet(title,headers,widths,rows):
            ws=book.add_worksheet(title)
            ws.freeze_panes(1,1)
            ws.set_row(0,25)
            ws.write_row(0,0,headers,head)
            for col,width in enumerate(widths):
                ws.set_column(col,col,width)
            for i,row in enumerate(rows,1):
                ws.write_row(i,0,row)
            ws.autofilter(0,0,max(1,len(rows)),len(headers)-1)
            return ws
        summary=sheet("批次概览",["批次","开始时间 UTC","目标","总数","合格","不合格","待复核","通过率"],
            [22,30,16,10,10,12,12,12],[[record[k] for k in
            ("batch","started","target","total","passed","failed","pending","rate")]])
        summary.write_number(1,7,record["rate"],pct)
        stations,values=[],[]
        for u in record["units"]:
            stations.append([u.get(k,"") for k in ("sn","mac","port","status","stage","detail","finished")])
            for slot,fields in record["plan"]["limits"].items():
                reading=u.get("readings",{}).get(slot,{})
                for key,(lo,hi) in fields.items():
                    val=reading.get(key)
                    verdict="无读数" if val is None else "合格" if lo<=val<=hi else "超限"
                    values.append([u["sn"],slot,reading.get("ref",""),key,lo,hi,val,verdict])
        sheet("工位结果",["序列号","MAC","端口","判定","阶段","说明","完成时间 UTC"],
              [24,24,22,14,16,55,30],stations)
        sheet("测量明细",["序列号","通道","位号","测量项","下限","上限","实测","判定"],
              [24,10,14,22,12,12,14,14],values)
        build=record["plan"]["build"]
        sheet("镜像追溯",["配置 ID","偏移","SHA-256"],[26,15,70],
              [[build["plan"],k,v] for k,v in build["files"].items()])
    return output.getvalue()


def labels(record):
    try:
        import segno
    except ImportError:
        raise ValueError("请安装 production 依赖后生成二维码") from None
    tags=[]
    for unit in record["units"]:
        if unit["status"]!="合格":
            continue
        sn=unit["sn"]
        qr=segno.make_qr(sn,error="m").svg_data_uri(scale=4,border=4)
        tags.append('<article><img alt="SN" src="'+qr+'"><div><b>'+html.escape(sn)+'</b><br>'+
                    html.escape(record["target"]+" · "+record["batch"])+"<br>"+html.escape(unit["mac"])+"</div></article>")
    if not tags:
        raise ValueError("此批次没有合格设备")
    return ("""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>合格品标签</title>
    <style>@page{margin:10mm}body{margin:0;font:9pt/1.4 system-ui}article{display:inline-flex;
    align-items:center;width:89mm;height:34mm;border:1px dashed #aaa;break-inside:avoid}
    img{width:31mm;height:31mm}div{width:56mm;overflow-wrap:anywhere}b{font-size:11pt}</style>
    """+"".join(tags)+"</html>").encode()


def export(home,record,kind):
    if not record or kind not in ("xlsx","labels"):
        raise ValueError("请选择一个有效批次")
    suffix=".xlsx" if kind=="xlsx" else "-labels.html"
    data=workbook(record) if kind=="xlsx" else labels(record)
    # Keep traceability data outside project trees and never replace an earlier export.
    with tempfile.NamedTemporaryFile(dir=home,prefix="production-",suffix=suffix,delete=False) as file:
        file.write(data)
    return dict(path=file.name)


class Production:
    def __init__(self,native):
        self.native=native
        self.home=Path.home()/".forge-factory"
        self.lock=threading.RLock()
        self.job=None
        self.process=None
        self.expires=0

    def snapshot(self,project,session):
        with self.lock:
            if self.job and self.job["project"]==project and self.job["session"]==session:
                return dict(self.job)
            return {}

    def decide(self,project,session,data,config=None):
        with self.lock:
            job=self.snapshot(project,session)
            if (job.get("phase")!="待确认" or job["id"]!=data.get("job") or
                    not self.process or self.process.poll() is not None):
                raise ValueError("确认已过期，请刷新生产状态")
            approve=config is not None
            if approve and time.monotonic()>=self.expires:
                raise ValueError("确认已过期，未写入")
            if approve and (config["id"]!=job["plan"] or data.get("confirm")!="FLASH "+job["batch"]):
                raise ValueError("配置或批次确认不符")
            self.process.stdin.write(("FLASH "+job["batch"] if approve else "CANCEL")+"\n")
            self.process.stdin.flush()
            self.job["phase"]="生产中" if approve else "正在取消"

    def start(self,project,session,config,data):
        native=self.native
        units=data["units"]
        jobs=data["jobs"]
        if (not isinstance(units,list) or not 1<=len(units)<=32 or type(jobs)!=int or not 1<=jobs<=8
                or not isinstance(data["batch"],str) or not data["batch"]):
            raise ValueError("请填写批次、1–32 个工位和 1–8 的并发数")
        with native.lock,native.terminals.guard,self.lock:
            previous=native.builds.get(project)
            if native.terminals.active():
                raise ValueError("请先结束其他终端或生产任务")
            if not native.sdk or not previous or previous["kind"]!="product" or previous["target"]!=config["target"]:
                raise ValueError("请先在当前工作台编译对应的业务固件")
            path=Path(previous["path"])
            if (fingerprint(path.parent)!=previous["snapshot"] or
                    images(path,config["target"])!=previous["files"] or hashlib.sha256(
                        (path/"flasher_args.json").read_bytes()).hexdigest()!=previous.get("flasher_sha256")):
                raise ValueError("构建内容发生变化，请重新编译")
            tmp=tempfile.TemporaryDirectory()
            ports=[]
            try:
                root=Path(tmp.name)
                product.generate(root,config)
                if fingerprint(root)!=previous["source_sha256"]:
                    raise ValueError("所选配置与编译版本不一致，请重新编译")
                _,argv,env=native.sdk
                script=[argv[0],"-u","factory.py"]
                cmd=["plan.json","--build",str(path)]
                init=subprocess.run(script+["init"]+cmd,cwd=root,env=env,capture_output=True,timeout=30)
                if init.returncode:
                    raise ValueError("无法读取生产镜像，请确认 SDK 和应用版本")
                file=root/"plan.json"
                plan=json.loads(file.read_text(encoding="utf-8"))
                if plan["build"]["files"]!={hex(int(k,0)):v["sha256"] for k,v in previous["files"].items()}:
                    raise ValueError("镜像摘要不匹配")
                plan.update(batch=data["batch"],units=units,limits=data["limits"])
                file.write_text(json.dumps(plan),encoding="utf-8")
                for unit in units:
                    native.serials.reserve(project,unit["port"])
                    ports.append(unit["port"])
                self.job=dict(project=project,session=session,id=secrets.token_hex(16),phase="识别中",
                              batch=plan["batch"],plan=config["id"],target=config["target"],units=units,
                              limits=plan["limits"],jobs=jobs,active=True)
                native.terminals.production=True
                threading.Thread(target=self._run,args=(tmp,ports,script+["run"]+cmd+[
                    "--jobs",str(jobs),"--apply"],dict(env,FORGE_FACTORY_EVENTS="1")),daemon=True).start()
                return dict(self.job)
            except subprocess.TimeoutExpired:
                tmp.cleanup()
                raise ValueError("生产镜像预检超时") from None
            except BaseException:
                for port in ports:
                    native.serials.release(port)
                native.terminals.production=False
                tmp.cleanup()
                raise

    def _run(self,tmp,ports,cmd,env):
        root=Path(tmp.name)
        phase="异常停止"
        message=""
        try:
            with (root/"worker.log").open("wb") as out, subprocess.Popen(cmd,cwd=root,env=env,
                    stdin=subprocess.PIPE,stdout=out,stderr=subprocess.STDOUT,text=True,encoding="utf-8") as child:
                with self.lock:
                    self.process=child
                while child.poll() is None:
                    self._refresh(root)
                    with self.lock:
                        if self.job["phase"]=="待确认":
                            if time.monotonic()>=self.expires:
                                self.decide(self.job["project"],self.job["session"],{"job":self.job["id"]})
                                message="确认超时，未写入"
                    time.sleep(.25)
                self._refresh(root)
                if child.returncode in (0,2) and self.job["phase"]=="生产中":
                    final=history(self.home,self.job["batch"])
                    with self.lock:
                        self.job["units"]=final["units"]
                    phase="待复核" if final["pending"] else "完成"
                elif self.job["phase"]=="正在取消":
                    phase="已取消"
                else:
                    lines=(root/"worker.log").read_text(encoding="utf-8",errors="replace").splitlines()
                    message=lines[-1][-300:] if lines else "生产进程意外退出"
        except Exception as exc:
            message=str(exc)[:300]
        finally:
            with self.native.terminals.guard,self.lock:
                for port in ports:
                    self.native.serials.release(port)
                self.process=None
                self.job.update(active=False,phase=phase,message=message)
                self.native.terminals.production=False
            tmp.cleanup()

    def _refresh(self,root):
        with self.lock:
            events={}
            for path in root.glob("event-*.json"):
                item=json.loads(path.read_text(encoding="utf-8"))
                events[item["port"]]=item
            if self.job["phase"]=="识别中" and (root/"ready.json").exists():
                ready=json.loads((root/"ready.json").read_text(encoding="utf-8"))
                events={u["port"]:dict(u,stage="待确认") for u in ready["units"]}
                self.expires=time.monotonic()+180
                self.job["phase"]="待确认"
            rows=[events.get(u["port"],u) for u in self.job["units"]]
            if self.job["phase"]=="生产中":
                rows=[dict(u,stage="排队中") if u.get("stage")=="待确认" else u for u in rows]
            self.job["units"]=rows
