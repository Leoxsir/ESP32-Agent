"""Import a user-supplied source and produce verifiable references. Does NOT fetch/verify web content."""
import argparse
import hashlib
import json
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse


def import_source(project, file, source_id, kind, url, title, locator):
    project = Path(project).resolve()
    file = Path(file).resolve()
    if not project.is_dir() or not file.is_file():
        raise ValueError("项目目录或资料文件不存在")
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", source_id):
        raise ValueError("资料 ID 格式无效")
    if kind not in ("manufacturer", "lcsc", "library") or urlparse(url).scheme != "https":
        raise ValueError("资料类型或 HTTPS URL 无效")
    directory = project / "sources"
    directory.mkdir(exist_ok=True)
    index_path = directory / "index.json"
    existing = json.loads(index_path.read_text(encoding="utf-8")) if index_path.exists() else []
    if any(item["id"] == source_id for item in existing):
        raise ValueError("来源 ID 已存在；用新 ID 导入新版本以保留审查记录")
    sha = hashlib.sha256(file.read_bytes()).hexdigest()
    destination = directory / (source_id + "-" + sha[:12] + file.suffix)
    if destination.exists():
        raise ValueError("资料文件已存在")
    shutil.copyfile(file, destination)
    record = {"id": source_id, "kind": kind, "url": url, "title": title, "locator": locator,
              "path": destination.relative_to(project).as_posix(), "sha256": sha,
              "retrieved_at": datetime.now(timezone.utc).isoformat(),
              "provenance": "user_imported_not_independently_verified"}
    existing.append(record)
    index_path.write_text(json.dumps(existing, ensure_ascii=False, indent=2), encoding="utf-8")
    return record


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, required=True)
    parser.add_argument("--file", type=Path, required=True)
    parser.add_argument("--id", required=True)
    parser.add_argument("--kind", choices=("manufacturer", "lcsc", "library"), required=True)
    parser.add_argument("--url", required=True)
    parser.add_argument("--title", required=True)
    parser.add_argument("--locator", required=True)
    args = parser.parse_args()
    print(json.dumps(import_source(args.project, args.file, args.id, args.kind, args.url, args.title, args.locator), ensure_ascii=False, indent=2))
