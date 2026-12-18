"""Standalone client shared with the desktop verification monitor."""
import argparse
import json
import math
from pathlib import Path
import secrets
import time


def command(seq, plan, period=None):
    if type(seq) is not int or not 1 <= seq <= 999999999:
        raise ValueError("序号无效")
    payload = dict(plan=plan,op="sample")
    if period is not None:
        if type(period) is not int or not 1000 <= period <= 60000:
            raise ValueError("轮间等待须为 1000–60000 毫秒")
        payload = dict(plan=plan,op="set_period",ms=period)
    return json.dumps(dict(version=1,type="command",seq=seq,timestamp_ms=0,payload=payload),separators=(",",":"))


def valid_reading(p,mode):
    if type(p.get("mode")) is not int or p["mode"]!=mode:
        return False
    if mode==2:
        return type(p.get("level")) is int and p["level"] in (0,1)
    if mode==3:
        return type(p.get("adc_raw")) is int and 0<=p["adc_raw"]<=65535
    if mode==7:
        return all(type(p.get(k)) in (int,float) and lo<=p[k]<=hi and math.isfinite(p[k])
                   for k,lo,hi in (("temperature_c",-45,130),("humidity_pct",0,100)))
    return False


def consume(test,frame):
    """Return (passed, explanation) on completion. Ignore unrelated traffic."""
    if not isinstance(frame,dict) or type(frame.get("version")) is not int or frame["version"]!=1:
        return
    p=frame.get("payload")
    cfg=test["config"]
    if not isinstance(p,dict) or p.get("app")!="forge_product" or p.get("plan")!=cfg["id"] or p.get("target")!=cfg["target"]:
        return
    if any(type(obj.get(k)) is not int or obj[k]<0 for obj,k in (
            (frame,"timestamp_ms"),(frame,"seq"),(p,"uptime_ms"),(p,"reply_to"),(p,"channels"),(p,"period_ms"))):
        return
    if p["uptime_ms"]!=frame["timestamp_ms"] or p["channels"]!=len(cfg["channels"]) or not 1000<=p["period_ms"]<=60000:
        return
    typ=frame.get("type")
    if typ=="hello" and test.get("ack"):
        return False,"采集中板卡重启"
    if p["reply_to"]!=test["seq"]:
        return
    if typ=="error":
        test["error"]={k:p[k] for k in ("slot","rc","failures") if type(p.get(k)) is int}
        return False,"设备报告采集或控制错误"
    if typ=="ack" and not test.get("ack"):
        if test.get("period") is not None:
            if p.get("op")=="set_period" and p["period_ms"]==test["period"]:
                return True,"设备已确认临时轮间等待"
            return
        if p.get("op")=="sample":
            test.update(ack=True,last_seq=frame["seq"],uptime=p["uptime_ms"],readings={})
        return
    if typ!="telemetry" or not test.get("ack"):
        return
    slot=p.get("slot")
    if type(slot) is not int or str(slot) in test["readings"]:
        return
    row=next((r for r in cfg["channels"] if r["slot"]==slot),None)
    if not row or not valid_reading(p,row["mode"]):
        return
    if frame["seq"]<=test["last_seq"] or p["uptime_ms"]<test["uptime"]:
        return False,"采集序号或时间回退"
    test.update(last_seq=frame["seq"],uptime=p["uptime_ms"])
    test["readings"][str(slot)]=dict(ref=row["ref"],**{k:p[k] for k in
        {2:["level"],3:["adc_raw"],7:["temperature_c","humidity_pct"]}[row["mode"]]})
    if len(test["readings"])==len(cfg["channels"]):
        return True,"本轮所有通道回包有效，精度待实测"


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--port",required=True)
    parser.add_argument("--period",type=int,help="set temporary interval instead of sampling")
    args=parser.parse_args()
    cfg=json.loads(Path(__file__).with_name("product.json").read_text(encoding="utf-8"))
    test=dict(config=cfg,seq=secrets.randbelow(999999999)+1,period=args.period)
    request=command(test["seq"],cfg["id"],args.period)
    import serial
    with serial.Serial(args.port,115200,timeout=.25,write_timeout=1) as dev:
        time.sleep(2)
        dev.write((request+"\n").encode())
        deadline=time.monotonic()+20
        buffer=bytearray()
        while time.monotonic()<deadline:
            chunk=dev.read_until(b"\n",4097)
            buffer.extend(chunk)
            if not chunk.endswith(b"\n"):
                if len(buffer)>4096:
                    del buffer[4096:]
                continue
            line=bytes(buffer)
            buffer.clear()
            if len(line)>4096:
                continue
            try:
                result=consume(test,json.loads(line))
            except (ValueError,RecursionError):
                continue
            if result:
                print(json.dumps(test.get("readings") or test.get("error") or {},ensure_ascii=False))
                print(result[1])
                return 0 if result[0] else 1
    raise SystemExit("超时，请核对板卡、串口和产品配置")


if __name__=="__main__":
    raise SystemExit(main())
