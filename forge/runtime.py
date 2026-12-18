"""Read-only bundled assets and writable workspace are separate locations."""
import os
import shutil
import sys
from pathlib import Path
from .locking import workspace_lock

APP_NAME = "Hardware Agent Forge"
VERSION = "0.4.0"


def resource_root():
    return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))


def user_workspace():
    if os.environ.get("FORGE_HOME"):
        return Path(os.environ["FORGE_HOME"]).expanduser().resolve()
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local")) / "HardwareAgentForge"
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support" / APP_NAME
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "hardware-agent-forge"


def default_workspace():
    if getattr(sys, "frozen", False) or os.environ.get("FORGE_HOME"):
        return user_workspace()
    return resource_root()


def prepare_workspace(root):
    root = Path(root).expanduser().resolve()
    source = resource_root()
    root.mkdir(parents=True, exist_ok=True)
    if root == source.resolve():
        return root
    with workspace_lock(root / ".forge/setup.lock"):
        for directory in ("config", "workflows", "projects/demo", "web", "skills"):
            for item in (source / directory).rglob("*"):
                relative = item.relative_to(source)
                if not item.is_file() or any(p in {"artifacts", "__pycache__"} or p.startswith(".") for p in relative.parts):
                    continue
                if directory == "projects/demo" and (relative.parts[2:4] == ("hardware", "eda") or any(part in {"conversations", "outputs", "docs", "sources"} for part in relative.parts[2:])):
                    continue
                target = root / relative
                # Preserve all user configs/projects. UI assets are app-owned and updated.
                if not target.exists() or directory in ("web", "skills"):
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(item, target)
        source_index = root / "projects/demo/sources/index.json"
        if not source_index.exists():
            source_index.parent.mkdir(parents=True, exist_ok=True)
            source_index.write_text("[]\n", encoding="utf-8")
    return root


def run_task_script(argv):
    """Packaged app can execute its Python tasks without a system Python install."""
    import runpy
    if not argv:
        raise ValueError("缺少任务脚本")
    script = Path(argv[0]).resolve()
    if not script.is_file() or script.suffix != ".py":
        raise ValueError("任务脚本必须为现有 Python 文件")
    sys.argv = [str(script)] + argv[1:]
    sys.path.insert(0, str(script.parent))
    output = os.environ.get("FORGE_TASK_OUTPUT")
    if output:
        from contextlib import redirect_stdout, redirect_stderr
        with open(output, "a", encoding="utf-8") as stream, redirect_stdout(stream), redirect_stderr(stream):
            runpy.run_path(str(script), run_name="__main__")
    else:
        runpy.run_path(str(script), run_name="__main__")
