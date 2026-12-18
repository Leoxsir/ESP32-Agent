import base64
import json
import mimetypes
import re
import secrets
import threading
import tempfile
from pathlib import Path
from . import peripherals, product, wireless, repair, production, knowledge, assurance
from .drawing import approved_results
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlparse
from . import eda
from .engine import Engine, load_json, public_run
from .settings import public_settings, update_provider
from .chat import ChatSession
from .projects import Projects, now
from .editor import Editor
from .terminal import Terminals
from .idf import NativeIDF
from .diagnostics import diagnose, review
from .serial_console import SerialConsoles, list_ports


def create_server(root, port=8765):
    engine=Engine(root);projects=Projects(engine.root);editor=Editor(engine.root)
    terminals=Terminals(engine.root);serials=SerialConsoles(engine.root)
    native=NativeIDF(engine.root,terminals,serials)
    factory=production.Production(native)
    # Migrate pre-0.4 sessions into individual folders; preserve the original index first.
    for file in (engine.root/'.forge/chats').glob('*.json'):
        try:
            record=load_json(file)
            if record.get('directory'):
                continue
            project=record.get('project')
            if not project and record.get('run_id'):
                project=engine.store.get(record['run_id'])['project']
            project=project or 'demo'
            backup=engine.root/'.forge/migrations'/file.name
            if not backup.exists():
                backup.parent.mkdir(parents=True,exist_ok=True)
                import shutil
                shutil.copyfile(file,backup)
            ChatSession(engine.root,record.get('provider','mock'),project,file.stem,record.get('workflow'))
        except (ValueError,OSError,KeyError):
            pass
    jobs=set();token=secrets.token_urlsafe(32);guard=threading.RLock()

    def reserve(name):
        with guard:
            if jobs:
                raise ValueError('已有模型/工作流正在处理，请等待完成或暂停')
            jobs.add(name)

    def start(run_id, retry_model=False):
        reserve(run_id)
        def work():
            try:
                engine.advance(run_id, retry_model=retry_model)
            except Exception as exc:
                engine.store.event(run_id,'worker.error',{'error':str(exc)})
            finally:
                with guard:
                    jobs.discard(run_id)
        threading.Thread(target=work,daemon=True).start()

    def conversation_data(project,session_id):
        directory,record=projects.conversation(project,session_id)
        if record.get('run_id'):
            try:
                engine.store.project_run(record['run_id'], project)
            except ValueError:
                record['run_id'] = None
        return {k:record.get(k) for k in ('id','title','project','directory','created_at','updated_at','timeline','run_id','provider','workflow')}

    def design_data(project):
        path=projects.path(project)/'docs/esp32-pin-functions.md'
        document=path.read_text(encoding='utf-8') if path.exists() else ''
        data=dict(chip='ESP32 逻辑模型',approved=False,firmware_execution=False,document=document,pins=[],components=[],nets=[])
        if document and not document.startswith('> 本引脚说明已失效'):
            match=re.search(r'运行：([a-f0-9]{12})',document)
            if match:
                run=engine.store.get(match.group(1))
                if run['project']==project and run['results'].get('pins_review',{}).get('human_reviewed'):
                    pins=run['results']['mcu_pins']['deliverable']
                    data.update(chip=pins['mcu']['mpn'],approved=True,pins=pins['pins'],run_id=run['id'],revision=run["revision"])
                    if run['results'].get('schematic_review',{}).get('human_reviewed'):
                        circuit=run['results']['circuit']['deliverable']
                        data.update(components=circuit['components'],nets=circuit['nets'])
        return data

    def peripheral_action(project, session, data):
        _, record=projects.conversation(project,session)
        run_id=record.get("run_id")
        if not run_id:
            raise ValueError("请打开已完成三次审核的设计对话")
        with engine.locked():
            run=engine.store.project_run(run_id,project)
            results=approved_results(engine,project,run_id,run["revision"])
            spec=peripherals.plan(results,run_id,run["revision"])
        action=data.get("action")
        if action=="plan":
            for row in spec["rows"]:
                row["acquisition"]=product.MODES.get(row["mode"])
            spec["transports"]=wireless.profiles(spec["target"])
            return spec
        if spec["token"]!=data.get("token"):
            raise ValueError("外设方案已变化，请重新查看清单")
        if data.get("kind")=="product":
            config=product.configure(spec,data.get("options"))
            if action=="configure":
                return config
            if config["id"]!=data.get("product_id"):
                raise ValueError("采集配置已变化，请重新确认")
            if action=="production-start":
                return factory.start(project,session,config,data)
            if action=="production-confirm":
                factory.decide(project,session,data,config)
                return factory.snapshot(project,session)
            if action=="dashboard":
                path=projects.archive(project,session,"outputs","dashboard.html",product.dashboard(config))
                return dict(file=path.name,path=path.relative_to(projects.path(project)).as_posix())
            if action in ("sample","set_period"):
                if action=="set_period" and type(data.get("period")) is not int:
                    raise ValueError("请输入轮间等待时间")
                return serials.verify(project,session,dict(data,mode="product",target=spec["target"],
                    period=data.get("period") if action=="set_period" else None),config=config)
            if action not in ("generate","build","flash"):
                raise ValueError("无效的产品操作")
            with tempfile.TemporaryDirectory() as tmp:
                folder=Path(tmp)
                product.generate(folder,config)
                if action=="generate":
                    path=projects.archive(project,session,"outputs","product.zip",peripherals.bundle(folder))
                    return dict(file=path.name)
                if data.get("target")!=config["target"]:
                    raise ValueError("编译目标必须与设计一致")
                return native.start(project,session,data,generated=folder)
        if action=="probe":
            test=peripherals.probe(spec,data)
            return serials.verify(project,session,dict(data,mode="probe",target=spec["target"]),test)
        if action=="report":
            evidence=serials.evidence(project,session,data.get("connection"))
            if (evidence["bench"]["test"] or {}).get("status")=="running":
                raise ValueError("请等待本轮测试结束")
            report=peripherals.acceptance(spec,evidence,data.get("entries"))
            report.update(time=now())
            path=projects.archive(project,session,"outputs","acceptance.json",
                                  json.dumps(report,ensure_ascii=False,indent=2))
            return dict(file=path.name,passed=report["passed"])
        if action not in ("generate","build","flash"):
            raise ValueError("外设操作无效")
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)
            peripherals.generate(folder,spec)
            if action=="generate":
                path=projects.archive(project,session,"outputs","peripherals.zip",peripherals.bundle(folder))
                return dict(file=path.name)
            if data.get("target")!=spec["target"] or data.get("kind")!="peripherals":
                raise ValueError("编译目标必须与审核的芯片系列一致")
            return native.start(project,session,data,generated=folder)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*_):
            pass

        def send_data(self,value,status=200,content_type='application/json; charset=utf-8',filename=None):
            body=value if isinstance(value,bytes) else value.encode('utf-8') if isinstance(value,str) else json.dumps(value,ensure_ascii=False).encode('utf-8')
            self.send_response(status)
            self.send_header('Content-Type',content_type);self.send_header('Content-Length',str(len(body)))
            self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff')
            self.send_header('Content-Security-Policy',"default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; frame-ancestors 'none'")
            if filename:
                self.send_header('Content-Disposition',"attachment; filename*=UTF-8''"+quote(filename))
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError,ConnectionResetError):
                pass

        def trusted(self):
            port=self.server.server_port
            hosts=('127.0.0.1:%s'%port,'localhost:%s'%port)
            if self.headers.get('Host') not in hosts:
                raise ValueError('仅允许本机 Host')
            origin=self.headers.get('Origin')
            if origin and origin not in tuple('http://'+h for h in hosts):
                raise ValueError('拒绝跨站请求')

        def require_token(self):
            if not secrets.compare_digest(self.headers.get('X-Forge-Token',''),token):
                raise ValueError('会话令牌无效，请重新打开工作台')

        def do_GET(self):
            try:
                self.trusted();url=urlparse(self.path);parts=url.path.strip('/').split('/');query=parse_qs(url.query)
                if url.path.startswith('/api/'):
                    self.require_token()
                if url.path=='/api/config':
                    providers=load_json(engine.root/'config/providers.json')
                    self.send_data(dict(providers=[dict(id=k,configured=v['protocol']=='mock' or bool(v.get('model'))) for k,v in providers.items()],projects=[p['id'] for p in projects.list()],active_jobs=list(jobs),workspace=str(engine.root),workflows=[dict(id=p.stem,name=load_json(p).get('name',p.stem)) for p in (engine.root/'workflows').glob('*.json')]))
                elif url.path=='/api/settings':
                    self.send_data(public_settings(engine.root))
                elif url.path=='/api/projects':
                    self.send_data(projects.list())
                elif url.path=='/api/idf':
                    self.send_data(native.paths())
                elif url.path=='/api/production':
                    self.send_data(production.history(factory.home,query.get('batch',[None])[0]))
                elif url.path=='/api/serial/ports':
                    self.send_data(list_ports())
                elif len(parts)>=4 and parts[:2]==['api','projects']:
                    project,action=parts[2:4];projects.path(project)
                    if action=='conversations':
                        self.send_data(conversation_data(project,parts[4]) if len(parts)==5 else projects.conversations(project))
                    elif action=='files':
                        self.send_data(projects.files(project,query.get('session',[None])[0]))
                    elif action=='file':
                        path=projects.inside(project,query.get('path',[''])[0])
                        if path.stat().st_size>512000:
                            raise ValueError('文本预览最多 512KB，请下载文件查看')
                        self.send_data(dict(path=query['path'][0],content=path.read_text(encoding='utf-8')))
                    elif action=='download':
                        path=projects.inside(project,query.get('path',[''])[0])
                        if path.stat().st_size>20*1024*1024:
                            raise ValueError('文件超过下载上限，请在项目文件夹查看')
                        self.send_data(path.read_bytes(),content_type='application/octet-stream',filename=path.name)
                    elif action=='code':
                        files=editor.list(project)
                        path=query.get('path',[next((p for p in files if p.endswith('main.c')),files[0] if files else '')])[0]
                        self.send_data(dict(editor.read(project,path),files=files))
                    elif action=='eda-projects':
                        self.send_data(eda.projects(projects.path(project)))
                    elif action=='design':
                        self.send_data(design_data(project))
                    elif action=='serial':
                        self.send_data(serials.snapshot(project,int(query.get('after',[0])[0])))
                    else:
                        self.send_data({'error':'不存在'},404)
                elif len(parts)==3 and parts[:2]==['api','terminal']:
                    self.send_data(terminals.snapshot(parts[2],int(query.get('after',[0])[0])))
                elif url.path=='/api/runs':
                    self.send_data([public_run(r) for r in engine.store.list()])
                elif len(parts)==3 and parts[:2]==['api','runs']:
                    self.send_data(public_run(engine.store.get(parts[2])))
                elif len(parts)==4 and parts[:2]==['api','runs'] and parts[3]=='events':
                    self.send_data(engine.store.events(parts[2],int(query.get('after',[0])[0])))
                elif url.path in ('/','/app.js','/style.css','/simulation.js','/production.js','/knowledge.js'):
                    name='index.html' if url.path=='/' else parts[0]
                    mime={'index.html':'text/html','app.js':'application/javascript','style.css':'text/css','simulation.js':'application/javascript','production.js':'application/javascript','knowledge.js':'application/javascript'}[name]
                    self.send_data((engine.root/'web'/name).read_text(encoding='utf-8').replace('{{FORGE_TOKEN}}',token),content_type=mime+'; charset=utf-8')
                else:
                    self.send_data({'error':'不存在'},404)
            except (ValueError,KeyError,OSError,TypeError,UnicodeError,RuntimeError) as exc:
                self.send_data({'error':str(exc)},400)

        def do_POST(self):
            try:
                self.trusted();self.require_token()
                if self.headers.get('Content-Type','').split(';')[0]!='application/json':
                    raise ValueError('只接受 JSON 请求')
                url=urlparse(self.path);parts=url.path.strip('/').split('/')
                size=int(self.headers.get('Content-Length','0'))
                limit=22*1024*1024 if len(parts)==4 and parts[:2]==['api','projects'] and parts[3]=='upload' else 1500000
                if not 0<size<=limit:
                    raise ValueError('请求体大小不合法')
                data=json.loads(self.rfile.read(size))
                if not isinstance(data,dict):
                    raise ValueError('请求须为 JSON 对象')
                if parts==['api','settings']:
                    with engine.locked():
                        self.send_data(update_provider(engine.root,data.get('provider'),data.get('model'),data.get('base_url'),data.get('api_key'),data.get('remember',False)))
                elif parts==['api','projects']:
                    self.send_data(projects.create(data.get('title','')),201)
                elif len(parts)==4 and parts[:2]==['api','projects']:
                    project,action=parts[2:];projects.path(project)
                    session_id=data.get('session_id')
                    if action=='conversations':
                        session=ChatSession(engine.root,data.get('provider','mock'),project,workflow=data.get('workflow','esp32-sensor-design'))
                        self.send_data(conversation_data(project,session.id),201)
                    elif action=='import-design':
                        from .trial import start as import_trial
                        self.send_data(import_trial(engine, project), 201)
                    elif action=='assurance':
                        self.send_data(assurance.action(engine,project,session_id,data))
                    elif action=='upload':
                        self.send_data(projects.upload(project,session_id,data.get('name'),data.get('content'),data.get('source')))
                    elif action=='code':
                        self.send_data(editor.save(project,session_id,data.get('path'),data.get('code'),data.get('base_sha256')))
                    elif action=='code-draft':
                        reserve('code')
                        try:
                            result=editor.ai_draft(project,session_id,data.get('path'),data.get('code'),data.get('instruction'),data.get('provider','mock'))
                            import uuid
                            session=ChatSession(engine.root,data.get('provider','mock'),project,session_id)
                            session.timeline.extend([dict(id=uuid.uuid4().hex,role='user',content='修改固件 '+str(data.get('path'))+'：'+data.get('instruction',''),time=now()),dict(id=uuid.uuid4().hex,role='assistant',content='已生成代码差异，采纳草稿并保存后才写入源码。\n'+result['summary'],time=now())])
                            session.save()
                            self.send_data(result)
                        finally:
                            with guard:
                                jobs.discard('code')
                    elif action=='knowledge':
                        self.send_data(knowledge.search(engine,project,data.get("query",""),
                            data.get("kind",""),data.get("exclude",""),factory.home,data.get("offset",0),data.get("others",False)))
                    elif action=='production':
                        projects.conversation(project,session_id)
                        operation=data.get("action")
                        if operation=="cancel":
                            factory.decide(project,session_id,data)
                        elif operation in ("labels","xlsx"):
                            record=production.history(factory.home,data["batch"])
                            self.send_data(production.export(factory.home,record,operation))
                            return
                        elif operation!="status":
                            raise ValueError("生产操作无效")
                        self.send_data(factory.snapshot(project,session_id))
                    elif action=='peripherals':
                        self.send_data(peripheral_action(project,session_id,data))
                    elif action=='idf':
                        if data.get('action')=='detect':
                            self.send_data(native.detect(data))
                        else:
                            self.send_data(native.start(project,session_id,data))
                    elif action=='terminal':
                        self.send_data(terminals.start(project,session_id,data.get('command')))
                    elif action=='serial':
                        if data.get('action')=='repair':
                            with engine.locked():
                                source=editor.read(project,data.get("path") or "firmware/main/main.c")
                                result=repair.apply(editor,serials,project,session_id,source,design_data(project),data)
                            self.send_data(result)
                        elif data.get('action') in ('diagnose','review'):
                            evidence=serials.evidence(project,session_id,data.get("connection"))
                            source=editor.read(project,data.get("path") or "firmware/main/main.c")
                            design=design_data(project)
                            report=diagnose(evidence,design,source)
                            if data['action']=='review':
                                if source["sha256"]!=data.get("sha256") or report["design"]!=data.get("design"):
                                    raise ValueError("源码或引脚方案已变化，请重新诊断")
                                reserve('diagnosis')
                                try:
                                    answer=review(engine.root,data.get("provider"),report,source,design)
                                    projects.archive(project,session_id,"ai_outputs","diagnosis.md",
                                                     "# 板卡诊断 · "+source["sha256"][:8]+"\n\n"+answer)
                                    self.send_data(dict(answer=answer))
                                finally:
                                    with guard:
                                        jobs.discard("diagnosis")
                            else:
                                projects.archive(project,session_id,"outputs","diagnosis.json",
                                                 json.dumps(report,ensure_ascii=False,indent=2))
                                _,record=projects.conversation(project,session_id)
                                plan=repair.preview(source,design,evidence,record.get("run_id"))
                                if plan:
                                    report["repair"]={k:plan[k] for k in ("target","diff","token")}
                                self.send_data(report)
                        elif data.get('action')=='verify':
                            self.send_data(serials.verify(project,session_id,data))
                        elif data.get('action')=='connect':
                            self.send_data(serials.connect(project,session_id,data.get('port'),data.get('baud',115200)))
                        elif data.get('action')=='disconnect':
                            serials.disconnect(project);self.send_data({'ok':True})
                        elif data.get('action')=='send':
                            self.send_data(serials.send(project,data.get('text')))
                        else:
                            raise ValueError('串口操作无效')
                    elif action=='simulation-save':
                        snapshot=data.get('snapshot')
                        if not isinstance(snapshot,dict):
                            raise ValueError('模拟记录无效')
                        path=projects.archive(project,session_id,'outputs','functional-simulation.json',json.dumps(dict(snapshot,firmware_execution=False),ensure_ascii=False,indent=2))
                        self.send_data(dict(path=str(path.relative_to(projects.path(project)))))
                    elif action=='open-folder':
                        import os,sys,subprocess
                        if data.get('area') == 'eda':
                            path = eda.directory(projects.path(project))
                            path.mkdir(parents=True, exist_ok=True)
                        else:
                            path=projects.conversation(project,session_id)[0] if session_id else projects.path(project)
                        if sys.platform=='darwin':
                            subprocess.Popen(['open',str(path)])
                        elif os.name=='nt':
                            os.startfile(str(path))
                        else:
                            raise ValueError('当前平台请手动打开目录：'+str(path))
                        self.send_data({'ok':True})
                    else:
                        self.send_data({'error':'不存在'},404)
                elif len(parts)==4 and parts[:2]==['api','terminal'] and parts[3]=='stop':
                    terminals.stop(parts[2]);self.send_data({'ok':True})
                elif parts==['api','chat']:
                    reserve('chat')
                    try:
                        session=ChatSession(engine.root,data.get('provider','mock'),data.get('project','demo'),data.get('session_id'),data.get('workflow'))
                        self.send_data(session.send(data.get('text','')))
                    finally:
                        with guard:
                            jobs.discard('chat')
                elif parts==['api','runs']:
                    run=engine.create(data.get('goal',''),data.get('project','demo'),data.get('provider','mock'),data.get('workflow','full-stack'),conversation_id=data.get('session_id'))
                    self.send_data(public_run(run),201)
                elif len(parts)==4 and parts[:2]==['api','runs']:
                    run_id,action=parts[2:]
                    run=engine.store.project_run(run_id, data.get('project'))
                    if action in ('draw','pcb','route','optimize','refine','supplement','electrical'):
                        from .pcb import create
                        from .drawing import draw
                        reserve(run_id)
                        try:
                            args = (engine, run['project'], run_id, data.get('revision'))
                            if action in ('refine','supplement','electrical'):
                                from .refinement import refine
                                if action == 'refine' and data.get('cloud') is not True:
                                    raise ValueError('请先确认独立测试工程名称修订')
                                self.send_data(refine(*args, sources_only=action=='supplement',
                                                      electrical_only=action=='electrical'))
                                return
                            self.send_data(draw(*args, cloud=data.get('cloud') is True) if action=='draw' else create(*args, data.get('board'), route=action=='route', optimize=action=='optimize'))
                        finally:
                            with guard:
                                jobs.discard(run_id)
                        return
                    if action=='retry':
                        if run['status']!='failed' or not run.get('retryable'):
                            raise ValueError('当前没有可重试的模型请求')
                        start(run_id, retry_model=True)
                    elif action=='advance':
                        if run['status'] not in ('ready','running'):
                            raise ValueError('当前状态不能继续，请先审核或创建新运行')
                        start(run_id)
                    elif action=='approve':
                        engine.approve(run_id);start(run_id)
                    elif action=='revise':
                        engine.revise(run_id,data.get('feedback',''),data.get('step'),data.get('provider'));start(run_id)
                    elif action=='reject':
                        engine.reject(run_id)
                    else:
                        raise ValueError('未知操作')
                    self.send_data({'ok':True})
                else:
                    self.send_data({'error':'不存在'},404)
            except (ValueError,KeyError,TypeError,OSError,RuntimeError) as exc:
                self.send_data({'error':str(exc)},400)

    httpd=ThreadingHTTPServer(('127.0.0.1',port),Handler)
    httpd.engine=engine;httpd.app_token=token;httpd.terminals=terminals;httpd.serials=serials
    httpd.has_active_jobs=lambda:bool(jobs) or terminals.active()
    original_close=httpd.server_close
    def close():
        serials.close();terminals.close();original_close()
    httpd.server_close=close
    return httpd


def serve(root,port=8765):
    httpd=create_server(root,port)
    print('Hardware Agent Forge: http://127.0.0.1:%s'%httpd.server_port,flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
