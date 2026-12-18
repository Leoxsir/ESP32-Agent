"""Compile the bundled bring-up example with the local ESP-IDF. Never flash."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from forge import idf


def verify(source, selected, report):
    info, argv, env = idf.activate(**idf.discover())
    targets = list(dict.fromkeys(selected or info["targets"]))
    if not targets or set(targets) - set(info["targets"]):
        raise ValueError("请使用本机 SDK 列出的目标 " + ", ".join(info["targets"]))
    result = dict(version=info["version"], source_sha256=idf.fingerprint(source), targets={})
    for target in targets:
        print("检查", target, flush=True)
        with tempfile.TemporaryDirectory(prefix="forge-idf-") as tmp:
            work = Path(tmp)/"bringup"
            shutil.copytree(source, work, ignore=shutil.ignore_patterns("build", ".git", "__pycache__"))
            if idf.fingerprint(work) != result["source_sha256"]:
                raise ValueError("示例源码已变化，请重新执行")
            try:
                subprocess.run(argv+["-DIDF_TARGET="+target, "build"], cwd=work, env=env,
                               check=True, stdin=subprocess.DEVNULL, timeout=1800)
                images = idf.images(work/"build", target)
                row = dict(built=True, files=images)
            except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
                print(target, exc, file=sys.stderr)
                row = dict(built=False, error=type(exc).__name__)
            result["targets"][target] = row
    report.parent.mkdir(parents=True, exist_ok=True)
    with report.open("x", encoding="utf-8") as out:
        json.dump(result, out, indent=2)
    return all(row["built"] for row in result["targets"].values())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", action="append", help="可重复指定，默认检查本机 SDK 的全部 ESP32 目标")
    parser.add_argument("--report", type=Path, default=ROOT/"release/idf-matrix.json")
    args = parser.parse_args()
    if args.report.exists():
        parser.error("报告已存在，请用 --report 另选路径")
    sys.exit(0 if verify(ROOT/"examples/bringup", args.target, args.report) else 1)
