"""Explicit user-selected serial connections; no port is opened by enumeration."""
import threading
import time
from .projects import Projects, stamp


def list_ports():
    try:
        from serial.tools.list_ports import comports
        return dict(available=True,ports=[dict(device=p.device,description=p.description or p.device,manufacturer=p.manufacturer) for p in comports()])
    except ImportError:
        return dict(available=False,ports=[],message='当前环境缺少 pyserial；桌面发行包已包含该依赖')


class SerialConsoles:
    def __init__(self,root):
        self.projects=Projects(root);self.connections={};self.guard=threading.RLock()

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
            if any(c['port']==port for c in self.connections.values()):
                raise ValueError('串口已由其他会话占用')
            if project in self.connections:
                raise ValueError('请先断开当前项目串口')
            device=serial.Serial(port,int(baud),timeout=.15,write_timeout=1)
            log=self.projects.archive(project,session_id,'terminal','serial.log','[connect %s @ %s]\n'%(port,baud))
            connection=dict(project=project,session_id=session_id,port=port,baud=int(baud),device=device,output='',base=0,stop=threading.Event(),log=log,error=None)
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
                        continue
                    text=decoder.decode(raw);log.write(text);log.flush()
                    with self.guard:
                        c['output']+=text
                        if len(c['output'])>100000:
                            count=len(c['output'])-100000;c['output']=c['output'][count:];c['base']+=count
        except Exception as exc:
            with self.guard:
                c['error']='串口连接已中断：'+str(exc)
            c['stop'].set()
        finally:
            c['device'].close()

    def snapshot(self,project,after=0):
        with self.guard:
            c=self.connections.get(project)
            if not c:
                return dict(connected=False,output='',cursor=0)
            return dict(connected=not c['stop'].is_set(),session_id=c['session_id'],port=c['port'],baud=c['baud'],output=c['output'][max(0,int(after)-c['base']):],cursor=c['base']+len(c['output']),error=c['error'])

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
