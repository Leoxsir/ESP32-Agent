"""Bounded line parser. A simulated UI stream never enters this monitor."""
import json
import secrets
import time
from .diagnostics import observe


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

    def begin(self,mode,target=None,command=None,expected=None):
        if self.pending():
            raise ValueError("已有验证在运行")
        seq=secrets.randbelow(999999999)+1
        if mode=="selftest":
            if not isinstance(target,str) or not target.startswith("esp32") or len(target)>32:
                raise ValueError("请选择预期芯片")
            command=json.dumps(dict(version=1,type="command",seq=seq,timestamp_ms=0,
                                    payload=dict(op="selftest")),separators=(",",":"))
        elif mode=="match":
            if not all(isinstance(s,str) and s.strip() and len(s.encode())<=512
                       and "\n" not in s and "\r" not in s for s in (command,expected)):
                raise ValueError("请输入单行命令和预期回包，分别最多 512 字节")
        else:
            raise ValueError("不支持的验证模式")
        self.test=dict(mode=mode,status="running",target=target,command=command,expected=expected,
                       seq=seq,checks={},samples=0)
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
            self.archive(self.test)

    def tick(self):
        if self.pending() and time.monotonic()-self.start>=5:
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

    def line(self,line):
        observe(self.events,line)
        test=self.test
        if self.pending() and test["mode"]=="match" and line!=test["command"].strip() and test["expected"] in line:
            test.update(response=line[:512])
            self.finish(True,"收到匹配的回包")
        if not line.startswith("{"):
            return
        try:
            frame=json.loads(line)
        except (ValueError,RecursionError):
            return
        p=frame.get("payload")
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
        self.received+=1
        self.last=time.monotonic()
        self.sample={k:p[k] for k in ("uptime_ms","flash_bytes","heap_bytes","cores","target")}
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
        return dict(events=self.events.copy(),sample=self.sample,received=self.received,test=self.test,
                    stale=self.last is not None and time.monotonic()-self.last>3)
