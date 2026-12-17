"""Project/conversation filesystem. Every user-visible file has a dated immutable copy."""
import base64
import hashlib
import json
import re
import shutil
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse
from .runtime import resource_root
from .locking import workspace_lock


def now():
    return datetime.now(timezone.utc).isoformat()


def stamp():
    return datetime.now().astimezone().strftime('%Y%m%d-%H%M%S-%f')


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + '.' + uuid.uuid4().hex[:8] + '.tmp')
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
    temp.replace(path)


class Projects:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.guard = threading.RLock()

    def path(self, project):
        if not isinstance(project, str) or not re.fullmatch(r'[a-zA-Z0-9_-]{1,64}', project):
            raise ValueError('项目 ID 无效')
        path = (self.root / 'projects' / project).resolve()
        if path.parent != (self.root / 'projects').resolve() or not path.is_dir():
            raise ValueError('项目不存在或路径越界')
        return path

    def inside(self, project, relative):
        root = self.path(project)
        path = (root / relative).resolve()
        if root not in path.parents or any(p.startswith('.') for p in path.relative_to(root).parts):
            raise ValueError('文件必须位于当前项目内')
        return path

    def list(self):
        items=[]
        directory=self.root/'projects'
        for p in directory.iterdir():
            if not p.is_dir() or p.is_symlink() or not re.fullmatch(r'[a-zA-Z0-9_-]{1,64}',p.name):
                continue
            metadata=p/'.project.json'
            item=json.loads(metadata.read_text(encoding='utf-8')) if metadata.is_file() else dict(id=p.name,title='示例项目' if p.name=='demo' else p.name,created_at=datetime.fromtimestamp(p.stat().st_ctime,timezone.utc).isoformat())
            item.update(path=str(p.resolve()),conversations=len(list((p/'conversations').glob('*/conversation.json'))))
            items.append(item)
        return sorted(items,key=lambda x:x.get('updated_at',x['created_at']),reverse=True)

    def create(self,title):
        if not isinstance(title,str) or not 1<=len(title.strip())<=80:
            raise ValueError('项目名称须为 1–80 个字符')
        ident='p_'+datetime.now().strftime('%Y%m%d_%H%M%S')+'_'+uuid.uuid4().hex[:6]
        directory=self.root/'projects'/ident
        directory.mkdir(parents=True,mode=0o700)
        template=resource_root()/'projects/demo'
        for relative in ('contracts/protocol.json','host/protocol.py','host/monitor.py','host/check_contract.py','firmware/CMakeLists.txt','firmware/main/CMakeLists.txt','firmware/main/main.c','hardware/design_spec.json','fixtures/serial.jsonl'):
            source=template/relative
            if source.is_file():
                target=directory/relative;target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(source,target)
        for name in ('conversations','docs','sources','outputs'):
            (directory/name).mkdir(exist_ok=True)
        write_json(directory/'sources/index.json',[])
        result=dict(id=ident,title=title.strip(),created_at=now(),updated_at=now())
        write_json(directory/'.project.json',result)
        return dict(result,path=str(directory))

    def touch(self,project):
        path=self.path(project)/'.project.json'
        with self.guard:
            data=json.loads(path.read_text(encoding='utf-8')) if path.exists() else dict(id=project,title='示例项目' if project=='demo' else project,created_at=now())
            data['updated_at']=now();write_json(path,data)

    def new_conversation(self,project,session_id):
        root=self.path(project)
        parent=(root/'conversations').resolve()
        if parent!=root and root not in parent.parents:
            raise ValueError('对话目录路径越界')
        directory=parent/(stamp()+'_'+session_id[:8])
        directory.mkdir(parents=True,mode=0o700)
        for name in ('ai_outputs','uploads','outputs','terminal'):
            (directory/name).mkdir()
        self.touch(project)
        return directory.relative_to(root).as_posix()

    def conversation(self,project,session_id):
        if not isinstance(session_id,str) or not re.fullmatch(r'[a-f0-9]{32}',session_id):
            raise ValueError('对话 ID 无效')
        index=self.root/'.forge/chats'/(session_id+'.json')
        if not index.is_file():
            raise ValueError('对话不存在')
        record=json.loads(index.read_text(encoding='utf-8'))
        if record.get('project')!=project or not record.get('directory'):
            raise ValueError('对话不属于该项目或尚未迁移')
        directory=self.inside(project,record['directory'])
        if not directory.is_dir():
            raise ValueError('对话目录不存在')
        return directory,record

    def conversations(self,project):
        items=[]
        for file in (self.path(project)/'conversations').glob('*/conversation.json'):
            data=json.loads(file.read_text(encoding='utf-8'))
            items.append({k:data.get(k) for k in ('id','title','created_at','updated_at','run_id','provider','workflow')})
        return sorted(items,key=lambda x:x['created_at'] or '',reverse=True)

    def archive(self,project,session_id,area,name,content):
        directory,_=self.conversation(project,session_id)
        if area not in ('ai_outputs','uploads','outputs','terminal'):
            raise ValueError('归档类型无效')
        safe=re.sub(r'[^\w.\-]+','_',name,flags=re.UNICODE) or 'file'
        suffix=Path(safe).suffix[:15]
        stem=safe[:-len(suffix)] if suffix else safe
        while len(stem.encode('utf-8'))>160:
            stem=stem[:-1]
        safe=stem+suffix
        target=directory/area/(stamp()+'_'+uuid.uuid4().hex[:6]+'_'+safe)
        target=self.inside(project,target.relative_to(self.path(project)))
        target.write_bytes(content if isinstance(content,bytes) else content.encode('utf-8'))
        self.touch(project)
        return target

    def files(self,project,session_id=None):
        root=self.path(project)
        base=self.conversation(project,session_id)[0] if session_id else root
        result=[]
        for p in base.rglob('*'):
            if not p.is_file() or p.is_symlink() or any(part.startswith('.') or part=='__pycache__' for part in p.relative_to(base).parts):
                continue
            stat=p.stat()
            result.append(dict(path=p.relative_to(root).as_posix(),name=p.name,size=stat.st_size,modified_at=datetime.fromtimestamp(stat.st_mtime,timezone.utc).isoformat()))
        return sorted(result,key=lambda x:(x['modified_at'],x['path']),reverse=True)[:500]

    def upload(self,project,session_id,name,encoded,source=None):
        if not isinstance(name,str) or not isinstance(encoded,str):
            raise ValueError('上传参数无效')
        clean=Path(name.replace('\\','/')).name
        if not clean or clean.startswith('.'):
            raise ValueError('文件名无效')
        try:
            payload=base64.b64decode(encoded,validate=True)
        except (ValueError,TypeError):
            raise ValueError('文件编码无效') from None
        if len(payload)>15*1024*1024:
            raise ValueError('单个文件最多 15MB')
        path=self.archive(project,session_id,'uploads',clean,payload)
        if source is not None and not isinstance(source,dict):
            raise ValueError('来源参数必须为对象')
        text=None;note='已保存原始文件'
        if path.suffix.lower()=='.pdf':
            try:
                from pypdf import PdfReader
                reader=PdfReader(str(path))
                if reader.is_encrypted:
                    raise ValueError('PDF 已加密')
                chunks=[];total=0
                for number,page in enumerate(reader.pages[:200]):
                    extracted=page.extract_text() or ''
                    if not extracted.strip():
                        continue
                    part='\n[Page %d]\n'%(number+1)+extracted
                    chunks.append(part);total+=len(part)
                    if total>=2000000:
                        break
                text=''.join(chunks)[:2000000]
                note='PDF 文字已提取（最多 200 页 / 200 万字符；扫描页不含 OCR）' if text.strip() else '已保存；未提取到文字，请补充可读摘录'
            except ImportError:
                note='已保存 PDF；当前环境未安装 pypdf，需提供文字摘录'
            except Exception:
                note='已保存 PDF；文字提取失败，请提供可读摘录'
        else:
            try:
                text=payload.decode('utf-8')
                if '\x00' in text:
                    text=None
            except UnicodeDecodeError:
                pass
        if text:
            # Readable uploads are available to agents; individual excerpts stay under files.read's limit.
            chunks=[text[i:i+15000] for i in range(0,len(text),15000)]
            for number,chunk in enumerate(chunks):
                excerpt=self.archive(project,session_id,'uploads',clean+'.part%03d.txt'%(number+1),chunk)
            if source and source.get('url'):
                self.import_source(project,path,text,source)
                note+='；来源已登记（需人工核对真实性）'
        return dict(path=path.relative_to(self.path(project)).as_posix(),name=clean,note=note,readable=bool(text))

    def import_source(self,project,original,text,source):
        url=source.get('url','');kind=source.get('kind','manufacturer')
        if urlparse(url).scheme!='https' or not urlparse(url).hostname or kind not in ('manufacturer','lcsc','library'):
            raise ValueError('来源须为 HTTPS 地址及支持的资料类型')
        directory=self.inside(project,'sources/index.json').parent;directory.mkdir(exist_ok=True)
        with workspace_lock(self.root/'.forge/source-import.lock'):
            index=directory/'index.json'
            records=json.loads(index.read_text(encoding='utf-8')) if index.exists() else []
            for number,offset in enumerate(range(0,len(text),15000)):
                ident='upload-'+uuid.uuid4().hex[:12]
                target=directory/(stamp()+'_'+ident+'.txt')
                target.write_text(text[offset:offset+15000],encoding='utf-8')
                records.append(dict(id=ident,kind=kind,url=url,title=original.name,locator=source.get('locator') or '用户上传可读摘录，分段 %d'%(number+1),path=target.relative_to(self.path(project)).as_posix(),sha256=hashlib.sha256(target.read_bytes()).hexdigest(),retrieved_at=now(),provenance='user_uploaded_not_independently_verified'))
            write_json(index,records)
