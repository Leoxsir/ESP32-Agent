"""Tool registration boundary. Only trusted local config can define executable tasks."""
import hashlib
import re
import json
import os
import subprocess
import tempfile
import signal
import sys
import time
from pathlib import Path
from . import eda, catalog, chips


class Tools:
    def __init__(self, root, config):
        self.root = Path(root).resolve()
        self.config = config
        self.registry = {}
        self.register("chips.list", "乐鑫 SoC 目录，args: {query?} 系列或订购型号，空值列全部。目录 GPIO 总量仅为上界", chips.select)
        self.register("parts.search", "审核后联网查嘉立创系统库，保存可追溯的候选记录。args: {query, page?} 型号、规格或 C 编号，每页最多 5 条。精确 C 编号可返回符号脚表，需核对手册",
                      lambda query, page=1: catalog.search(self.root, query, page), gated=True)
        self.register("datasheet.fetch", "审核后从厂商下载 已收录的 ESP32 系列或 BME280 手册并按页登记，args: {model}，之后用 sources.search 检索",
                      lambda model: catalog.datasheet(self.root, model), gated=True)
        self.register("eda.doctor", "检查嘉立创专业版连接、版本和模式，args: {}", lambda: eda.doctor())
        self.register("eda.list", "列出项目 hardware/eda 中的本地工程，args: {}", lambda: eda.projects(self.root))
        self.register("eda.inspect", "审核后在隐藏副本中读取工程和板子概况，args: {path}，路径来自 eda.list，不写设计",
                      lambda path: eda.inspect(self.root, path), gated=True)
        self.register("files.read", "读取 UTF-8 文本，args: {path, offset?, limit?}，字符偏移从 0 开始，显式分页每页最多 15000 字符，按 next_offset 翻页", self.read)
        self.register("sources.search", "检索项目已登记资料，args: {query?, kind?, offset?, limit?}。query 为型号或正文关键词，留空列目录；kind 为 manufacturer/lcsc/library。按 next_offset 翻页，命中后用 files.read 读原文", self.search_sources)
        self.register("files.write", "写入项目内文本，args: {path, content}，不能覆盖已有文件", self.write)
        self.register("tasks.run", "运行已配置任务，args: {task}；不接受任意命令", self.task, gated=True)
        self.register("serial.capture", "只读采集允许的串口，args: {port, baud, seconds}", self.capture, gated=True)
        self.register("serial.replay", "回放 JSONL 串口记录，args: {path}", self.replay)

    def register(self, name, description, handler, gated=False):
        self.registry[name] = {"description": description, "handler": handler, "gated": gated}

    def catalog(self, allowed):
        return [{"name": n, "description": v["description"], "requires_approval": v["gated"]}
                for n, v in self.registry.items() if n in allowed]

    def path(self, path):
        p = (self.root / path).resolve()
        if p == self.root or self.root not in p.parents:
            raise ValueError("路径必须位于项目内部")
        if any(part.startswith(".") for part in p.relative_to(self.root).parts):
            raise ValueError("不允许访问隐藏文件")
        return p

    def execute(self, call, allowed):
        name = call["name"]
        if name not in allowed or name not in self.registry:
            raise ValueError("角色无权使用工具 " + name)
        args = call.get("args", {})
        if not isinstance(args, dict):
            raise ValueError("工具参数必须为对象")
        return self.registry[name]["handler"](**args)

    @staticmethod
    def check_page(offset, limit, maximum):
        if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= maximum:
            raise ValueError(f"offset 须为非负整数，limit 须为 1–{maximum} 的整数")

    def read(self, path, offset=0, limit=None):
        p = self.path(path)
        self.check_page(offset, 15000 if limit is None else limit, 15000)
        if offset == 0 and limit is None and p.stat().st_size <= 64000:
            return {"path": path, "content": p.read_text(encoding="utf-8"), "next_offset": None}
        limit = limit or 15000
        with p.open(encoding="utf-8") as stream:
            remaining = offset
            while remaining:
                chunk = stream.read(min(remaining, 16384))
                if not chunk:
                    raise ValueError("offset 超出文本长度")
                remaining -= len(chunk)
            text = stream.read(limit + 1)
        return {"path": path, "content": text[:limit],
                "next_offset": offset + limit if len(text) > limit else None}

    def search_sources(self, query="", kind=None, offset=0, limit=5):
        self.check_page(offset, limit, 10)
        if not isinstance(query, str) or len(query) > 200 or kind not in (None, "manufacturer", "library", "lcsc"):
            raise ValueError("关键词最多 200 字符，请检查来源类型")
        index = self.path("sources/index.json")
        if index.parent != self.root / "sources":
            raise ValueError("资料索引路径异常")
        records = json.loads(index.read_text(encoding="utf-8")) if index.exists() else []
        if not isinstance(records, list):
            raise ValueError("资料索引应为数组")
        pattern = re.compile(re.escape(query.strip()), re.IGNORECASE)
        result = {"hits": [], "next_offset": None, "skipped": 0}
        for i in range(offset, len(records)):
            record = records[i]
            if not isinstance(record, dict):
                result["skipped"] += 1
                continue
            if kind and record.get("kind") != kind:
                continue
            try:
                path = self.path(record["path"])
                if index.parent not in path.parents or not path.is_file() or path.stat().st_size > 16 * 1024 * 1024:
                    raise ValueError()
                raw = path.read_bytes()
                if hashlib.sha256(raw).hexdigest() != record["sha256"]:
                    raise ValueError()
                text = raw.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
                hit = {k: record[k] for k in ("id", "title", "kind", "locator", "url", "path", "sha256", "retrieved_at")}
            except (OSError, ValueError, KeyError, TypeError):
                result["skipped"] += 1
                continue
            match = pattern.search(text)
            if not match and not any(pattern.search(str(hit[k])) for k in ("id", "title", "locator")):
                continue
            start = max(0, match.start() - 120) if match else 0
            hit.update(offset=start, snippet=text[start:start + 480])
            if len(json.dumps(hit, ensure_ascii=False).encode()) > 6000:
                result["skipped"] += 1
                continue
            result["hits"].append(hit)
            if len(result["hits"]) == limit:
                result["next_offset"] = i + 1 if i + 1 < len(records) else None
                break
        return result

    def write(self, path, content):
        if not isinstance(content, str) or len(content.encode()) > 64000:
            raise ValueError("写入内容须为不超过 64KB 的文本")
        p = self.path(path)
        if "artifacts" not in p.relative_to(self.root).parts:
            raise ValueError("默认只允许写 artifacts 目录；源代码修改需扩展独立补丁工具")
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("x", encoding="utf-8") as f:
            f.write(content)
        return {"path": path, "bytes": len(content.encode())}

    def task(self, task):
        if task not in self.config.get("tasks", {}):
            raise ValueError("任务未配置: " + task)
        spec = self.config["tasks"][task]
        cwd = self.root if spec.get("cwd", ".") == "." else self.path(spec["cwd"])
        argv = list(spec["argv"])
        if argv and argv[0] == "{python}":
            argv = ([sys.executable, "--task-script"] if getattr(sys, "frozen", False) else [sys.executable]) + argv[1:]
        # API keys are not inherited by build tools. Explicit passthrough is local config only.
        env = {k: v for k, v in os.environ.items() if k in {"PATH", "HOME", "USERPROFILE", "TMPDIR", "TEMP", "TMP", "LANG", "SYSTEMROOT", "SystemRoot", "WINDIR", "COMSPEC"} or k in spec.get("env_allow", [])}
        with tempfile.TemporaryDirectory() as output_dir:
            output_path = Path(output_dir) / "task-output.log"
            if getattr(sys, "frozen", False) and spec["argv"][0] == "{python}":
                env["FORGE_TASK_OUTPUT"] = str(output_path)
            return self._run_task(argv, cwd, env, spec, task, output_path)

    @staticmethod
    def _run_task(argv, cwd, env, spec, task, output_path):
        with output_path.open("w+b") as out:
            options = {"creationflags": subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}
            process = subprocess.Popen(argv, cwd=str(cwd), env=env, stdout=out, stderr=subprocess.STDOUT, **options)
            timed_out = False
            try:
                process.wait(timeout=min(spec.get("timeout", 60), 300))
            except subprocess.TimeoutExpired:
                timed_out = True
                if os.name == "nt":
                    subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
                    if process.poll() is None:
                        process.kill()
                else:
                    os.killpg(process.pid, signal.SIGKILL)
                process.wait()
            out.seek(0)
            output = out.read(16000).decode("utf-8", errors="replace")
        return {"task": task, "exit_code": process.returncode, "timed_out": timed_out,
                "passed": process.returncode == 0 and not timed_out, "output": output,
                "evidence_type": "command", "scope": spec.get("scope", "local")}

    def replay(self, path):
        data = self.read(path)["content"]
        records = [json.loads(line) for line in data.splitlines() if line.strip()]
        return {"records": records[:100], "count": len(records), "simulated": True, "evidence_type": "fixture"}

    def capture(self, port, baud=115200, seconds=2):
        if port not in self.config.get("serial_ports", []):
            raise ValueError("串口不在 config/tools.json 的 serial_ports 中")
        if not 1 <= float(seconds) <= 10 or int(baud) not in (9600, 19200, 38400, 57600, 115200, 230400, 460800, 921600):
            raise ValueError("串口参数超出允许范围")
        try:
            import serial
        except ImportError:
            raise ValueError("请安装可选依赖: python3 -m pip install -e '.[serial]'") from None
        chunks = []
        # Opening a serial port may change DTR/RTS and reset a board: approval required.
        with serial.Serial(port, int(baud), timeout=0.2) as device:
            deadline = time.monotonic() + float(seconds)
            while time.monotonic() < deadline and sum(map(len, chunks)) < 16000:
                chunks.append(device.read(min(device.in_waiting or 1, 1024)))
        return {"port": port, "text": b"".join(chunks).decode(errors="replace"), "evidence_type": "serial_capture"}
