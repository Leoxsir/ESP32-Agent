"""Explicit user-selected serial connections; no port is opened by enumeration."""
import json
from copy import deepcopy
import threading
from .operations import port_event
from .bench import Bench
from .repair import regression
from .projects import Projects, stamp


def list_ports():
    try:
        from serial.tools.list_ports import comports
        return dict(available=True,ports=[dict(device=p.device,description=p.description or p.device,manufacturer=p.manufacturer) for p in comports()])
    except ImportError:
        return dict(available=False,ports=[],message='当前环境缺少 pyserial；桌面发行包已包含该依赖')


class SerialConsoles:
    def __init__(self,root):
        self.previous={}
        self.repairs={}
        self.projects=Projects(root);self.connections={};self.reserved={};self.guard=threading.RLock()

    def reserve(self,project,port):
        if not port or port=="SIM0" or port not in [p["device"] for p in list_ports()["ports"]]:
            raise ValueError("下载需要明确选择已枚举的实物串口")
        with self.guard:
            if port in self.reserved or any(not c["stop"].is_set() and
                    (c["port"]==port or key==project) for key,c in self.connections.items()):
                port_event(self.projects.root,project,"下载冲突",port)
                raise ValueError("请先断开串口监视器，再进行下载")
            port_event(self.projects.root,project,"下载预留",port)
            self.reserved[port]=project

    def release(self,port):
        with self.guard:
            project=self.reserved.pop(port,None)
            if project:
                port_event(self.projects.root,project,"下载释放",port)

    def connect(self,project,session_id,port,baud=115200):
        self.projects.conversation(project,session_id)
        if port not in [p['device'] for p in list_ports()['ports']]:
            raise ValueError('请选择当前实际枚举出的 COM/串口')
        if int(baud) not in (9600,19200,38400,57600,115200,230400,460800,921600):
            raise ValueError('波特率不支持')
        import serial
        with self.guard:
            for key,c in list(self.connections.items()):
                if c['stop'].is_set():
                    self.connections.pop(key,None)
            if port in self.reserved or any(c['port']==port for c in self.connections.values()):
                port_event(self.projects.root,project,'监视冲突',port)
                raise ValueError('串口已由其他会话占用')
            if project in self.connections:
                raise ValueError('请先断开当前项目串口')
            log=self.projects.archive(project,session_id,'terminal','serial.log','[connect %s @ %s]\n'%(port,baud))
            device=serial.Serial(port,int(baud),timeout=.15,write_timeout=1)
            try:
                port_event(self.projects.root,project,"监视连接",port)
            except Exception:
                device.close()
                raise
            connection=dict(project=project,session_id=session_id,port=port,baud=int(baud),device=device,output='',base=0,stop=threading.Event(),log=log,error=None)
            def archive(report):
                # Called while holding guard. Only compare consecutive identical probes.
                key=(project,session_id)
                probe=(port,int(baud),report["mode"],report["target"] if report["mode"]=="selftest"
                       else (report["config"]["id"],report["period"]) if report["mode"]=="product"
                       else report["probe"] if report["mode"]=="probe" else (report["command"],report["expected"]))
                last=self.previous.get(key)
                if last and last[0]==probe:
                    report["previous"]=last[1]
                self.previous[key]=(probe,dict(status=report["status"],reason=report["reason"],log=log.name))
                comparison=regression(self.repairs.get(key),connection.get("flash"),port,int(baud),
                                      report,connection["bench"].events)
                if comparison:
                    text="# 固件回归 · "+comparison["verdict"]+"\n\n仅反映本次串口命令，需另行核对实物。\n\n```json\n"
                    path=self.projects.archive(project,session_id,"outputs","regression.md",
                        text+json.dumps(comparison,ensure_ascii=False,indent=2)+"\n```\n")
                    report.update(regression=comparison["verdict"],regression_file=path.name)
                record=dict(report,port=port,baud=int(baud),log=log.name,time=stamp())
                self.projects.archive(project,session_id,"outputs","bench.json",json.dumps(record,ensure_ascii=False,indent=2))
            connection["bench"]=Bench(archive)
            self.connections[project]=connection
            worker=threading.Thread(target=self._read,args=(connection,),daemon=True)
            connection['thread']=worker;worker.start()
        return self.snapshot(project)

    def _read(self,c):
        import codecs
        decoder=codecs.getincrementaldecoder('utf-8')(errors='replace')
        try:
            with c['log'].open('a',encoding='utf-8') as log:
                while not c['stop'].is_set():
                    raw=c['device'].read(min(c['device'].in_waiting or 1,4096))
                    if not raw:
                        with self.guard:
                            c["bench"].tick()
                        continue
                    text=decoder.decode(raw);log.write(text);log.flush()
                    with self.guard:
                        c['bench'].feed(text)
                        c['output']+=text
                        if len(c['output'])>100000:
                            count=len(c['output'])-100000;c['output']=c['output'][count:];c['base']+=count
        except Exception as exc:
            with self.guard:
                c['error']='串口连接已中断：'+str(exc)
            c['stop'].set()
        finally:
            c['device'].close()
            with self.guard:
                c["bench"].finish(False,"串口断开")
                port_event(self.projects.root,c["project"],"监视断开",c["port"])

    def verify(self,project,session,data,probe=None,config=None):
        with self.guard:
            c=self.connections.get(project)
            if not c or c["stop"].is_set() or c["session_id"]!=session or c["port"]!=data.get("port"):
                raise ValueError("请在当前会话连接目标实物串口")
            if config and c["log"].name!=data.get("connection"):
                raise ValueError("串口已切换，请重新连接")
            if probe and (c["log"].name!=data.get("connection") or not c["bench"].sample
                          or c["bench"].sample.get("plan")!=probe["token"]
                          or c["bench"].sample["target"]!=data["target"] or c["bench"].snapshot()["stale"]):
                raise ValueError("请连接匹配的外设测试固件，并等待最新遥测")
            text=c["bench"].begin(data.get("mode"),data.get("target"),data.get("command"),data.get("expected"),probe,config,data.get("period"))
            try:
                self.send(project,text)
            except Exception:
                c["bench"].finish(False,"发送失败")
                raise
            return c["bench"].snapshot()

    def evidence(self,project,session,connection):
        with self.guard:
            c=self.connections.get(project)
            if not c or c["log"].name!=connection or c["session_id"]!=session:
                raise ValueError("请在当前会话选择同一串口连接")
            return dict(connection=connection,connected=not c["stop"].is_set(),port=c["port"],
                        baud=c["baud"],bench=deepcopy(c["bench"].snapshot()))

    def snapshot(self,project,after=0):
        with self.guard:
            c=self.connections.get(project)
            if not c:
                return dict(connected=False,output='',cursor=0)
            return dict(connected=not c['stop'].is_set(),session_id=c['session_id'],port=c['port'],baud=c['baud'],output=c['output'][max(0,int(after)-c['base']):],cursor=c['base']+len(c['output']),error=c['error'],bench=c['bench'].snapshot(),connection=c['log'].name)

    def send(self,project,text):
        if not isinstance(text,str) or len(text.encode())>4096:
            raise ValueError('串口发送最多 4096 字节')
        with self.guard:
            c=self.connections.get(project)
            if not c or c['stop'].is_set():
                raise ValueError('串口未连接')
            c['device'].write(text.encode('utf-8'))
            with c['log'].open('a',encoding='utf-8') as log:
                log.write('\n[TX] '+text)
        return dict(ok=True)

    def disconnect(self,project):
        with self.guard:
            c=self.connections.pop(project,None)
            if c:
                c['stop'].set();c['device'].close()
        if c and c.get('thread') and c['thread'] is not threading.current_thread():
            c['thread'].join(timeout=2)

    def close(self):
        for project in list(self.connections):
            self.disconnect(project)
