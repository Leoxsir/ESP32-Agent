"""EasyEDA Pro client and read-only inspection of isolated project copies."""
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from .locking import workspace_lock

EXTENSIONS = {".eprj", ".eprj2", ".eprj3"}
INSPECT = """
const deadline = Date.now() + 20000;
while (!await eda.dmt_Project.waitForReady(undefined, 1000)) {
  if (Date.now() >= deadline) throw Error('PROJECT_NOT_READY');
  await new Promise(resolve => setTimeout(resolve, 200));
}
const project = await eda.dmt_Project.getCurrentProjectInfo();
const boards = await eda.dmt_Board.getAllBoardsInfo();
if (!project?.uuid || !Array.isArray(boards)) throw Error('PROJECT_READ_FAILED');
return {name:project.friendlyName || project.name,boards:boards.map(b=>({
  name:b.name, schematic:!!b.schematic?.uuid, pcb:!!b.pcb?.uuid
}))};
"""


def executable():
    override = os.environ.get("FORGE_EDA_CLI")
    if override:
        path = Path(override).expanduser()
        if path.is_absolute() and path.is_file() and os.access(path, os.X_OK):
            return str(path.resolve())
        raise ValueError("FORGE_EDA_CLI 须指向可执行文件的绝对路径")
    for name in ("lceda-pro", "easyeda-pro"):
        for candidate in (shutil.which(name), Path.home() / ".local/bin" / name):
            if candidate and Path(candidate).is_file() and os.access(candidate, os.X_OK):
                return str(Path(candidate).resolve())
    raise ValueError("找不到嘉立创 EDA 专业版 CLI，请设置 FORGE_EDA_CLI 或加入 PATH")


def call(cli, *args, source=None):
    env = {k: v for k, v in os.environ.items() if k in {
        "PATH", "HOME", "USERPROFILE", "TMPDIR", "TEMP", "TMP", "LANG", "SystemRoot",
        "SYSTEMROOT", "WINDIR", "APPDATA", "LOCALAPPDATA", "XDG_RUNTIME_DIR", "DISPLAY"}}
    try:
        proc = subprocess.run([cli, *args], capture_output=True, timeout=75, env=env, input=source)
        data = json.loads(proc.stdout)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"EDA {args[0]} 超时，请检查客户端会话") from exc
    except (OSError, ValueError) as exc:
        raise RuntimeError(f"EDA {args[0]} 无有效 JSON 响应，请检查客户端版本与路径") from exc
    if not isinstance(data, dict) or data.get("ok") is not True or proc.returncode:
        error = data.get("error") if isinstance(data, dict) else None
        code = error.get("code") if isinstance(error, dict) else "CLI_ERROR"
        detail = str(error.get("message", ""))[:240] if isinstance(error, dict) else ""
        raise RuntimeError(f"EDA {args[0]} 失败 ({code}) {detail}")
    if "value" not in data:
        raise RuntimeError("EDA 未返回结果")
    return data["value"]


def doctor(cli=None):
    cli = cli or executable()
    info = call(cli, "doctor")
    if not isinstance(info, dict) or info.get("connected") is not True or info.get("versionMatch") is not True:
        raise RuntimeError("EDA 未连接或 CLI 与运行中的客户端版本不一致")
    mode = call(cli, "mode", "query")
    if not isinstance(mode, dict) or not mode.get("mode"):
        raise RuntimeError("无法确认 EDA 运行模式")
    return {"connected": True, "version": info.get("bridgeVersion"), "mode": mode["mode"]}


def directory(root):
    base = Path(root).resolve() / "hardware" / "eda"
    if base.resolve() != base:
        raise ValueError("EDA 目录不能使用符号链接")
    return base


def projects(root):
    base = directory(root)
    return sorted(p.relative_to(base).as_posix() for p in base.rglob("*")
                  if p.suffix.lower() in EXTENSIONS and p.is_file() and p.resolve() == p
                  and not any(part.startswith(".") for part in p.relative_to(base).parts))


def snapshot(source, dest):
    target = dest / source.name
    if source.suffix.lower() == ".eprj3":
        # Folder projects sync both ways. Preserve the complete sibling tree.
        for item in source.parent.rglob("*"):
            if item.is_symlink() or not (item.is_dir() or item.is_file()):
                raise ValueError("工程副本不支持链接或特殊文件")
        shutil.copytree(source.parent, dest, dirs_exist_ok=True, symlinks=True)
    else:
        shutil.copyfile(source, target)
    return target


def inspect(root, path):
    if not isinstance(path, str) or path not in projects(root):
        raise ValueError("请从当前项目 hardware/eda 下选择实际工程文件")
    base = directory(root)
    source = base / path
    if source.suffix.lower() == ".eprj3" and source.parent == base:
        raise ValueError("请把 .eprj3 和关联文件放入 hardware/eda 下的独立子目录")
    with workspace_lock(Path(root) / ".eda.lock"), tempfile.TemporaryDirectory() as temp:
        cli = executable()
        result = doctor(cli)
        target = snapshot(source, Path(temp))
        prior = call(cli, "session", "list")
        if not isinstance(prior, list) or any(not isinstance(s, dict) or not s.get("sessionId") for s in prior):
            raise RuntimeError("无法确认现有 EDA 会话")
        opened = call(cli, "open", "--path", str(target), "--headless", "true")
        sid = opened.get("sessionId") if isinstance(opened, dict) else None
        if not sid or any(str(s["sessionId"]) == str(sid) for s in prior):
            raise RuntimeError("EDA 未创建独立会话，已停止，不关闭现有窗口")
        sessions = call(cli, "session", "list")
        if not isinstance(sessions, list) or not all(isinstance(s, dict) for s in sessions):
            raise RuntimeError("无法核实 EDA 会话，请检查客户端")
        owned = [s for s in sessions if s.get("sessionId") == sid and s.get("origin") == "cli"
                 and s.get("headless") is True and s.get("path")
                 and Path(s["path"]).resolve() == target.resolve()]
        if len(owned) != 1:
            raise RuntimeError("未能确认副本会话归属，请在客户端检查，不关闭未知窗口")
        try:
            value = call(cli, "invoke", "--session", str(sid), "--code", INSPECT)
            if (not isinstance(value, dict) or not isinstance(value.get("name"), str)
                    or not isinstance(value.get("boards"), list)
                    or not all(isinstance(b, dict) and isinstance(b.get("name"), str)
                               and type(b.get("schematic")) is bool and type(b.get("pcb")) is bool
                               for b in value["boards"])):
                raise RuntimeError("EDA 返回的工程信息不完整")
            result.update(path=path, name=value["name"], boards=value["boards"])
        finally:
            closed = call(cli, "session", "close", "--session", str(sid), "--destroy")
            if not isinstance(closed, dict) or closed.get("sessionId") != sid or closed.get("status") != "closed":
                raise RuntimeError("未能确认 EDA 副本会话已关闭，请检查客户端")
        return dict(result, session_closed=True)
