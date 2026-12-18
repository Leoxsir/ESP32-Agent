"""User-operated line terminal. AI messages never execute shell commands here."""
import os
import signal
import subprocess
import threading
import time
import uuid
from .projects import Projects, now


class Terminals:
    def __init__(self,root):
        self.projects=Projects(root)
        self.production=False
        self.jobs={};self.guard=threading.RLock()

    def start(self,project,session_id,command,*,argv=None,cwd=None,environment=None,finish=None,timeout=300):
        if not isinstance(command,str) or not 1<=len(command.strip())<=8000:
            raise ValueError('终端命令长度须为 1–8000 字符')
        self.projects.conversation(project,session_id)
        with self.guard:
            if self.production:
                raise ValueError("生产任务正在运行，请等待完成")
            if any(j['status']=='running' and j['project']==project for j in self.jobs.values()):
                raise ValueError('该项目终端正在执行命令，请先停止或等待完成')
            shell=['powershell.exe','-NoLogo','-NoProfile','-NonInteractive','-Command','[Console]::OutputEncoding=[System.Text.UTF8Encoding]::new(); $OutputEncoding=[Console]::OutputEncoding; '+command] if os.name=='nt' else [os.environ.get('SHELL','/bin/sh'),'-c',command]
            allowed={'PATH','HOME','USERPROFILE','TMPDIR','TEMP','TMP','LANG','SYSTEMROOT','SystemRoot','WINDIR','COMSPEC','PATHEXT','SDKROOT','IDF_PATH','IDF_TOOLS_PATH','IDF_PYTHON_ENV_PATH'}
            env={k:v for k,v in os.environ.items() if k in allowed}
            if argv is not None:
                shell=argv
                env=environment.copy()
            env.update(TERM='dumb',NO_COLOR='1',PYTHONUNBUFFERED='1')
            options={'creationflags':subprocess.CREATE_NO_WINDOW|subprocess.CREATE_NEW_PROCESS_GROUP} if os.name=='nt' else {'start_new_session':True}
            process=subprocess.Popen(shell,cwd=str(cwd or self.projects.path(project)),env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,stdin=subprocess.DEVNULL,**options)
            job=dict(id=uuid.uuid4().hex[:12],project=project,session_id=session_id,command=command,created_at=now(),status='running',output='',base=0,process=process,exit_code=None,timeout=timeout)
            self.jobs[job['id']]=job
        threading.Thread(target=self._read,args=(job,finish),daemon=True).start()
        threading.Thread(target=self._timeout,args=(job,),daemon=True).start()
        return self.snapshot(job['id'])

    def _read(self,job,finish):
        import codecs
        decoder=codecs.getincrementaldecoder('utf-8')(errors='replace')
        try:
            archive=self.projects.archive(job['project'],job['session_id'],'terminal','command.log','$ '+job['command']+'\n')
            with archive.open('a',encoding='utf-8') as log:
                while True:
                    data=job['process'].stdout.read1(4096)
                    if not data:
                        break
                    chunk=decoder.decode(data)
                    log.write(chunk);log.flush()
                    with self.guard:
                        job['output']+=chunk
                        if len(job['output'])>100000:
                            removed=len(job['output'])-100000;job['output']=job['output'][removed:];job['base']+=removed
                tail=decoder.decode(b'',final=True)
                log.write(tail)
                with self.guard:
                    job['output']+=tail
                code=job['process'].wait()
                log.write('\n[exit %s]\n'%code)
                if finish:
                    callback,finish=finish,None
                    try:
                        job['result']=callback(code)
                    except Exception as exc:
                        log.write(str(exc)+'\n')
                        raise
            with self.guard:
                job['exit_code']=code;job['status']='completed' if code==0 else 'failed';job['archive']=str(archive.relative_to(self.projects.path(job['project'])))
        except Exception as exc:
            self.stop(job['id'])
            if finish:
                finish(-1)
            with self.guard:
                job['exit_code']=job['process'].wait()
                job['status']='failed';job['output']+='\n'+str(exc)
        finally:
            job['process'].stdout.close()

    def _timeout(self,job):
        try:
            job['process'].wait(timeout=job['timeout'])
        except subprocess.TimeoutExpired:
            self.stop(job['id'])

    def snapshot(self,ident,after=0):
        with self.guard:
            if ident not in self.jobs:
                raise ValueError('终端任务不存在')
            j=self.jobs[ident]
            data={k:v for k,v in j.items() if k not in ('process','output')}
            start=max(0,int(after)-j['base'])
            data.update(output=j['output'][start:],cursor=j['base']+len(j['output']))
            return data

    def stop(self,ident):
        with self.guard:
            process=self.jobs[ident]['process']
            if process.poll() is not None:
                return
            if os.name=='nt':
                subprocess.run(['taskkill','/PID',str(process.pid),'/T','/F'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW)
                if process.poll() is None:
                    process.kill()
            else:
                try:
                    os.killpg(process.pid,signal.SIGKILL)
                except ProcessLookupError:
                    pass

    def active(self):
        return self.production or any(j['status']=='running' for j in self.jobs.values())

    def close(self):
        for ident in list(self.jobs):
            self.stop(ident)
