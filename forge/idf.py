"""Native ESP-IDF jobs. No shell interpolation and no implicit device selection."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import threading

from .projects import Projects, write_json
from .runtime import resource_root


def discover():
    home = Path.home()
    sdk = os.environ.get("IDF_PATH")
    if not sdk:
        sdk = next((str(p) for p in sorted((home/"esp").glob("forge-*/esp-idf"),reverse=True)
                    if (p/"tools/idf.py").is_file()),str(home/"esp/esp-idf"))
    sibling = Path(sdk).parent/"idf-tools"
    tools = os.environ.get("IDF_TOOLS_PATH",str(sibling if sibling.is_dir() else home/".espressif"))
    return dict(sdk=sdk,tools=tools)


def query(args,env):
    try:
        result = subprocess.run(args,cwd=env["IDF_PATH"],env=env,stdin=subprocess.DEVNULL,
                                capture_output=True,text=True,errors="replace",timeout=60)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("ESP-IDF 检测超时") from exc
    if result.returncode:
        raise ValueError((result.stderr or result.stdout)[-1100:] or "ESP-IDF 检测失败")
    return result.stdout.strip()


def activate(sdk,tools):
    sdk,tools = (Path(x).expanduser().resolve() for x in (sdk,tools))
    idf = sdk/"tools/idf.py"
    if not idf.is_file() or not (sdk/"tools/idf_tools.py").is_file():
        raise ValueError("请选择已安装的 ESP-IDF 源码根目录")
    win = os.name=="nt"
    python = "Scripts/python.exe" if win else "bin/python"
    version = (sdk/"tools/cmake/version.cmake").read_text(encoding="utf-8")
    numbers = dict(re.findall(r"IDF_VERSION_(MAJOR|MINOR)\s+(\d+)",version))
    if not {"MAJOR","MINOR"} <= numbers.keys():
        raise ValueError("无法确认 ESP-IDF 版本")
    major,minor = numbers["MAJOR"],numbers["MINOR"]
    candidates = sorted((tools/"python_env").glob(f"idf{major}.{minor}_py*_env/{python}"),reverse=True)
    if os.environ.get("IDF_PYTHON_ENV_PATH"):
        candidates.insert(0,Path(os.environ["IDF_PYTHON_ENV_PATH"])/python)
    exe = next((p for p in candidates if p.is_file()),None)
    if not exe:
        raise ValueError("未找到匹配的 ESP-IDF Python 环境，请检查工具目录或运行官方安装程序")
    env = {k:v for k,v in os.environ.items() if k in {
        "PATH","HOME","USERPROFILE","TEMP","TMPDIR","TMP","SYSTEMROOT","SystemRoot","WINDIR",
        "PATHEXT","COMSPEC","LANG","LOCALAPPDATA","APPDATA","SDKROOT"}}
    env.update(IDF_PATH=str(sdk),IDF_TOOLS_PATH=str(tools),IDF_PYTHON_ENV_PATH=str(exe.parent.parent),
               PYTHONUTF8="1",PYTHONNOUSERSITE="1",PYTHONDONTWRITEBYTECODE="1",NO_COLOR="1")
    env["PATH"] = os.pathsep.join([str(exe.parent),env.get("PATH",os.defpath)])
    exported = query([str(exe),str(sdk/"tools/idf_tools.py"),"export","--format","key-value"],env)
    for line in exported.splitlines():
        key,sep,value = line.partition("=")
        if sep and key in {"PATH","ESP_IDF_VERSION","ESP_ROM_ELF_DIR","OPENOCD_SCRIPTS"}:
            env[key] = value.replace("$PATH",env["PATH"]).replace("%PATH%",env["PATH"])
    argv = [str(exe),str(idf)]
    targets = [t.strip() for t in query(argv+["--list-targets"],env).splitlines()
               if re.fullmatch("esp32[a-z0-9]*",t.strip())]
    if not targets:
        raise ValueError("此版本未列出可用 ESP32 目标")
    info = dict(sdk=str(sdk),tools=str(tools),version=query(argv+["--version"],env).splitlines()[-1],
                targets=targets)
    return info,argv,env


def fingerprint(source):
    items = []
    for p in sorted(source.rglob("*")):
        rel = p.relative_to(source)
        if set(rel.parts)&{".git","build","__pycache__"}:
            continue
        if p.is_symlink():
            raise ValueError("固件源码快照不支持符号链接 "+str(rel))
        if p.is_file():
            items.append((str(rel),hashlib.sha256(p.read_bytes()).hexdigest()))
    return hashlib.sha256(json.dumps(items).encode()).hexdigest()


def flash_digest(build):
    return hashlib.sha256((build/"flash_args").read_bytes()).hexdigest()


def images(build,target):
    args = json.loads((build/"flasher_args.json").read_text())
    if args["extra_esptool_args"]["chip"]!=target or not args.get("flash_files"):
        raise ValueError("固件芯片或烧录清单无效")
    files = {}
    for offset,name in args["flash_files"].items():
        path = (build/name).resolve()
        if build.resolve() not in path.parents or not path.is_file() or not path.stat().st_size:
            raise ValueError("缺失或无效的固件镜像")
        files[offset] = dict(file=name,bytes=path.stat().st_size,sha256=hashlib.sha256(path.read_bytes()).hexdigest())
    return files


class NativeIDF:
    def __init__(self,root,terminals,serials):
        self.projects=Projects(root)
        self.config=self.projects.root/".forge/idf.json"
        self.terminals=terminals
        self.serials=serials
        self.lock=threading.RLock()
        self.sdk=None
        self.builds={}

    def paths(self):
        return json.loads(self.config.read_text()) if self.config.is_file() else discover()

    def detect(self,data):
        with self.lock:
            self.sdk=activate(data["sdk"],data["tools"])
            info=self.sdk[0]
            write_json(self.config,dict(sdk=info["sdk"],tools=info["tools"]))
            return info

    def start(self,project,session,data,generated=None):
        self.projects.conversation(project,session)
        with self.lock,self.terminals.guard:
            if self.terminals.active():
                raise ValueError("请等待终端任务结束后再编译或下载")
            if not self.sdk:
                self.detect(self.paths())
            info,argv,env=self.sdk
            target,kind,action=(data.get(k) for k in ("target","kind","action"))
            if target not in info["targets"] or kind not in ("firmware","bringup","peripherals","product") or action not in ("build","flash"):
                raise ValueError("无效的芯片、固件来源或操作")
            source=(resource_root()/"examples/bringup" if kind=="bringup"
                    else self.projects.inside(project,"firmware"))
            if kind in ("peripherals","product"):
                if generated is None:
                    raise ValueError("请从当前审核方案生成外设固件")
                source=generated
            if not (source/"CMakeLists.txt").is_file():
                raise ValueError("固件缺少 CMakeLists.txt")
            sha=fingerprint(source)
            key=hashlib.sha256(json.dumps([str(self.projects.root),project,kind,target,info,sha]).encode()).hexdigest()
            work=Path.home()/"esp/forge-builds"/key[:24]
            build=work/"build"
            args=argv+["-B","build","-D","IDF_TARGET="+target]
            port=None
            if action=="build":
                self.builds.pop(project,None)
                if (work/".ready").exists():
                    for item in source.rglob("*"):
                        relative = item.relative_to(source)
                        if set(relative.parts)&{".git","build","__pycache__","sdkconfig","dependencies.lock"}:
                            continue
                        if item.is_file() and (not (work/relative).is_file() or
                                               (work/relative).read_bytes()!=item.read_bytes()):
                            raise ValueError("构建目录内的源码已被修改，请移走缓存目录 "+str(work))
                else:
                    if work.exists():
                        raise ValueError("固件快照不完整，请检查 "+str(work))
                    work.parent.mkdir(parents=True,exist_ok=True)
                    shutil.copytree(source,work,ignore=shutil.ignore_patterns("build",".git","__pycache__"),symlinks=True)
                    if fingerprint(work)!=sha:
                        raise ValueError("复制时源码已变化")
                    (work/".ready").touch()
            else:
                previous=self.builds.get(project)
                if not previous or previous["id"]!=key or data.get("confirm")!=key:
                    raise ValueError("请先成功编译相同目标与源码，再确认下载")
                if (fingerprint(work)!=previous["snapshot"] or images(build,target)!=previous["files"]
                        or flash_digest(build)!=previous["flash_args_sha256"]):
                    raise ValueError("编译快照或镜像已变化，请重新构建")
                port=data.get("port")
                self.serials.reserve(project,port)
                args+=["-p",port,"-b","460800"]
            args.append(action)

            def finish(code):
                if action=="flash":
                    self.serials.release(port)
                if code:
                    return dict(action=action,ok=False)
                result=dict(action=action,ok=True,id=key,source_sha256=sha,target=target,kind=kind,
                            version=info["version"],path=str(build),files=images(build,target),port=port)
                if action=="build":
                    if kind=="product":
                        result["product_id"]=json.loads((work/"product.json").read_text(encoding="utf-8"))["id"]
                    result["flasher_sha256"]=hashlib.sha256((build/"flasher_args.json").read_bytes()).hexdigest()
                    result["flash_args_sha256"]=flash_digest(build)
                    result["snapshot"]=fingerprint(work)
                    self.builds[project]=result
                elif result["files"]!=previous["files"]:
                    raise RuntimeError("下载命令已结束，但构建镜像有变化，请核查设备与日志")
                elif data.get("monitor") is True:
                    try:
                        with self.serials.guard:
                            self.serials.connect(project,session,port,int(data.get("baud",115200)))
                            connection=self.serials.connections.get(project)
                            if connection:
                                connection["flash"]=dict(result)
                        result.update(monitor=True,baud=int(data.get("baud",115200)))
                    except (OSError,ValueError,RuntimeError) as exc:
                        result["monitor_error"]=str(exc)
                self.projects.archive(project,session,"outputs","idf-"+action+".json",
                                      json.dumps(result,ensure_ascii=False,indent=2))
                return result
            try:
                return self.terminals.start(project,session,"idf.py "+" ".join(args[2:]),
                    argv=args,cwd=work,environment=env,finish=finish,timeout=1800)
            except Exception:
                if port:
                    self.serials.release(port)
                raise
