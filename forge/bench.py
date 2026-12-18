"""Bounded line parser. A simulated UI stream never enters this monitor."""
import json
import secrets
import re
import time
from .diagnostics import observe
from . import product_client


class Bench:
    def __init__(self,archive):
        self.archive=archive
        self.buffer=""
        self.discard=False
        self.test=None
        self.last=None
        self.sample=None
        self.received=0
        self.events={}
        self.probes={}
        self.product=None
        self.product_time=None

    def begin(self,mode,target=None,command=None,expected=None,probe=None,config=None,period=None):
        if self.pending():
            raise ValueError("已有验证在运行")
        seq=secrets.randbelow(999999999)+1
        if mode=="selftest":
            if not isinstance(target,str) or not target.startswith("esp32") or len(target)>32:
                raise ValueError("请选择预期芯片")
            command=json.dumps(dict(version=1,type="command",seq=seq,timestamp_ms=0,
                                    payload=dict(op="selftest")),separators=(",",":"))
        elif mode=="probe" and probe:
            command="PROBE {token} {slot} {arg} ".format(**probe)+str(seq)
            expected=None
        elif mode=="product" and config:
            command=product_client.command(seq,config["id"],period)
            expected=None
        elif mode=="match":
            if not all(isinstance(s,str) and s.strip() and len(s.encode())<=512
                       and "\n" not in s and "\r" not in s for s in (command,expected)):
                raise ValueError("请输入单行命令和预期回包，分别最多 512 字节")
        else:
            raise ValueError("不支持的验证模式")
        self.test=dict(mode=mode,status="running",target=target,command=command,expected=expected,
                       seq=seq,checks={},samples=0)
        if mode=="probe":
            self.test["probe"]=probe
        if mode=="product":
            self.test.update(config=config,period=period)
        self.start=time.monotonic()
        self.discard=self.discard or bool(self.buffer)
        self.buffer=""
        return command+"\n"

    def pending(self):
        return self.test and self.test["status"]=="running"

    def finish(self,passed,reason):
        if self.pending():
            self.test.update(status="passed" if passed else "failed",reason=reason,
                             elapsed_ms=int((time.monotonic()-self.start)*1000))
            if self.test["mode"]=="probe":
                p=self.test["probe"]
                self.probes[p["token"]+"-"+str(p["slot"])]=self.test
            self.archive(self.test)

    def tick(self):
        if self.pending() and time.monotonic()-self.start>=(20 if self.test["mode"]=="product" else 5):
            self.finish(False,"等待有效回包超时")

    def feed(self,text):
        self.tick()
        for part in text.splitlines(keepends=True):
            if len(part)+len(self.buffer)>4096:
                self.discard=True
            if not self.discard:
                self.buffer+=part
            if part.endswith(("\n","\r")):
                if not self.discard:
                    self.line(self.buffer.strip())
                self.discard=False
                self.buffer=""

    def product_frame(self,frame,p):
        if (type(frame.get("version")) is not int or frame["version"]!=1
                or not isinstance(p.get("plan"),str) or not re.fullmatch("[a-f0-9]{20}",p["plan"])
                or not isinstance(p.get("target"),str) or not re.fullmatch("esp32[a-z0-9]{0,8}",p["target"])
                or type(p.get("period_ms")) is not int or not 1000<=p["period_ms"]<=60000
                or type(frame.get("timestamp_ms")) is not int or frame["timestamp_ms"]<0
                or type(p.get("uptime_ms")) is not int or p["uptime_ms"]!=frame["timestamp_ms"]
                or type(frame.get("seq")) is not int or frame["seq"]<0):
            return
        typ=frame.get("type")
        sample={k:p[k] for k in ("target","plan","period_ms","uptime_ms")}
        if typ in ("telemetry","error"):
            if type(p.get("slot")) is not int or not 0<=p["slot"]<10000:
                return
            sample["slot"]=p["slot"]
            if typ=="error":
                if type(p.get("rc")) is not int or not p["rc"]:
                    return
                sample["rc"]=p["rc"]
            else:
                if not product_client.valid_reading(p,p.get("mode")):
                    return
                for k in {2:["level"],3:["adc_raw"],7:["temperature_c","humidity_pct"]}[p["mode"]]:
                    sample[k]=p[k]
                sample["recovered"]=p.get("recovered") is True
        elif typ!="hello":
            return
        errors={}
        if self.product and self.product["plan"]==p["plan"] and typ!="hello" and p["uptime_ms"]>=self.product["uptime_ms"]:
            errors=self.product["errors"].copy()
        if typ=="error" and len(errors)<16:
            errors[str(p["slot"])]=p["rc"]
        if typ=="telemetry":
            errors.pop(str(p["slot"]),None)
        sample["errors"]=errors
        self.sample=None
        self.last=None
        self.probes.clear()
        self.product=sample
        self.product_time=time.monotonic()

    def line(self,line):
        observe(self.events,line)
        test=self.test
        if self.pending() and test["mode"]=="probe":
            prefix="RESULT "+test["command"][6:]+" "
            if line.startswith(prefix):
                match=re.fullmatch(r"(-?[0-9]{1,9}) (-?[0-9]{1,9})(?: ([0-9]{1,5}))?",line[len(prefix):])
                if match:
                    rc,value=int(match[1]),int(match[2])
                    mode=test["probe"]["mode"]
                    if mode==7 and rc==0:
                        if not match[3] or not 0<=value<=65535 or int(match[3])>65535:
                            return
                        test.update(raw_humidity=int(match[3]),temperature_c=round(-45+175*value/65535,2),
                                    humidity_pct=round(100*int(match[3])/65535,2))
                    elif match[3]:
                        return
                    if rc==0 and ((mode==8 and value!=0x60) or (mode==2 and value not in (0,1))
                                  or (mode in (1,4) and value!=test["probe"]["arg"])):
                        return
                    test.update(rc=rc,value=value)
                    self.finish(rc==0, "探测完成，待人工验收" if rc==0 else "外设探测失败，错误码 "+str(rc))
                    return
        if self.pending() and test["mode"]=="match" and line!=test["command"].strip() and test["expected"] in line:
            test.update(response=line[:512])
            self.finish(True,"收到匹配的回包")
        if not line.startswith("{"):
            return
        try:
            frame=json.loads(line)
        except (ValueError,RecursionError):
            return
        if self.pending() and test["mode"]=="product":
            result=product_client.consume(test,frame)
            if result:
                self.finish(*result)
        p=frame.get("payload")
        if isinstance(p,dict) and p.get("app")=="forge_product":
            self.product_frame(frame,p)
            return
        if type(frame.get("version")) is not int or frame.get("version")!=1 or not isinstance(p,dict) or p.get("app")!="forge_bringup":
            return
        if any(type(frame.get(k)) is not int or frame[k]<0 for k in ("seq","timestamp_ms")):
            return
        typ=frame.get("type")
        if p.get("uptime_ms")!=frame["timestamp_ms"]:
            return
        if typ not in ("hello","ack","telemetry"):
            return
        if not isinstance(p.get("target"),str) or any(
                type(p.get(k)) is not int or p[k]<0 for k in ("uptime_ms","flash_bytes","heap_bytes","cores")):
            return
        if typ=="hello" or (self.sample and (p["uptime_ms"] < self.sample["uptime_ms"] or
                p.get("plan")!=self.sample.get("plan") or p["target"]!=self.sample["target"])):
            self.probes.clear()
            if self.pending() and test["mode"]=="probe":
                self.finish(False,"检测到板卡重启或固件变化")
        self.product=None
        self.received+=1
        self.last=time.monotonic()
        self.sample={k:p[k] for k in ("uptime_ms","flash_bytes","heap_bytes","cores","target")}
        if isinstance(p.get("plan"),str) and re.fullmatch("[a-f0-9]{20}",p["plan"]):
            self.sample["plan"]=p["plan"]
        if not self.pending() or test["mode"]!="selftest":
            return
        checks=test["checks"]
        if not checks.get("ack"):
            if typ!="ack" or type(p.get("reply_to")) is not int or p["reply_to"]!=test["seq"]:
                return
            checks.update(ack=True,chip=p["target"]==test["target"],flash=p["flash_bytes"]>0,
                          heap=p["heap_bytes"]>0,cores=p["cores"]>0)
            if not all(checks.values()):
                self.finish(False,"芯片不匹配或设备信息异常")
                return
        elif typ=="hello" or frame["seq"]<=test["last_seq"] or p["uptime_ms"]<test["sample"]["uptime_ms"]:
            self.finish(False,"检测到复位、重复帧或时间回退")
            return
        elif typ=="telemetry":
            if p["target"]!=test["target"] or not p["heap_bytes"] or not p["flash_bytes"]:
                self.finish(False,"遥测数据异常")
                return
            if test["samples"] and p["uptime_ms"]<=test["sample"]["uptime_ms"]:
                self.finish(False,"运行时间未递增")
                return
            test["samples"]+=1
        else:
            return
        test.update(last_seq=frame["seq"],sample=self.sample)
        if test["samples"]>=2:
            checks["heartbeat"]=True
            self.finish(True,"请求应答和连续两帧遥测通过")

    def snapshot(self):
        product=None
        if self.product:
            age=time.monotonic()-self.product_time
            product=dict(self.product,stale=age>self.product["period_ms"]/1000+5)
        return dict(product=product,probes=self.probes.copy(),events=self.events.copy(),sample=self.sample,received=self.received,test=self.test,
                    stale=self.last is not None and time.monotonic()-self.last>3)
