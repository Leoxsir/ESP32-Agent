"""Allowlist source release; never archive user data, environment or build outputs."""
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from forge.runtime import VERSION


def create_archive():
    release = ROOT / "release"
    release.mkdir(exist_ok=True)
    output = release / ("HardwareAgentForge-%s-source.zip" % VERSION)
    directories = ("forge", "config", "workflows", "web", "projects/demo", "packaging", "scripts", "tests", "docs", "skills", ".github/workflows")
    explicit = ("examples/wireless/radio.h","examples/wireless/ble.h","examples/wireless/wifi.h","examples/wireless/gateway.py","examples/wireless/WIRELESS.md","examples/product/dashboard.html","examples/product/fleet.py","examples/product/fleet.html","examples/product/FLEET.md","examples/product/factory.py","examples/product/FACTORY.md","examples/product/main.c","examples/product/inputs.h","examples/bringup/CMakeLists.txt","examples/bringup/main/CMakeLists.txt","examples/bringup/main/main.c","examples/bringup/main/probes.h.in","README.md", "pyproject.toml", "Dockerfile", "compose.yaml", ".dockerignore", ".gitignore", ".env.example")
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for name in explicit:
            archive.write(ROOT / name, "HardwareAgentForge/" + name)
        for directory in directories:
            for item in (ROOT / directory).rglob("*"):
                relative = item.relative_to(ROOT)
                if not item.is_file() or item.is_symlink() or any(part in {"__pycache__", "artifacts"} or (part.startswith(".") and part != ".github") for part in relative.parts):
                    continue
                if directory == "projects/demo" and (relative.parts[2:4] == ("hardware", "eda") or any(part in {"conversations", "outputs", "docs", "sources"} for part in relative.parts[2:])):
                    continue
                source = ROOT / "packaging/defaults" / item.name if directory == "config" else item
                archive.write(source, "HardwareAgentForge/" + relative.as_posix())
        archive.writestr("HardwareAgentForge/projects/demo/sources/index.json", "[]\n")
    print(output)


if __name__ == "__main__":
    create_archive()
