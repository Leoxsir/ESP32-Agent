"""Build on the target OS. Generates a self-contained app and installer artifacts."""
import argparse
import hashlib
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from forge.runtime import VERSION


def run(argv, **kwargs):
    print("+", " ".join(map(str, argv)), flush=True)
    subprocess.run([str(a) for a in argv], check=True, **kwargs)


def stage_assets():
    stage = ROOT / "build/seed"
    if stage.exists():
        shutil.rmtree(stage)
    for directory in ("config", "workflows", "web", "projects/demo", "skills", "examples/bringup"):
        source = ROOT / directory
        for item in source.rglob("*"):
            relative = item.relative_to(ROOT)
            if not item.is_file() or item.is_symlink() or any(part.startswith(".") or part in ("artifacts", "__pycache__") for part in relative.parts):
                continue
            if directory=="examples/bringup" and relative.parts[2:] not in (("CMakeLists.txt",),("main","CMakeLists.txt"),("main","main.c"),("main","probes.h.in")):
                continue
            if directory == "projects/demo" and (relative.parts[2:4] == ("hardware", "eda") or any(part in {"conversations", "outputs", "docs", "sources"} for part in relative.parts[2:])):
                continue
            target = stage / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(item, target)
    for name in ("main.c","inputs.h","client.py","dashboard.html","fleet.py","fleet.html","FLEET.md","factory.py","FACTORY.md"):
        source=ROOT/"forge/product_client.py" if name=="client.py" else ROOT/"examples/product"/name
        target=stage/"examples/product"/name
        target.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(source,target)
    for name in ("wifi.h","ble.h","radio.h","gateway.py","WIRELESS.md"):
        target=stage/"examples/wireless"/name
        target.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(ROOT/"examples/wireless"/name,target)
    index = stage / "projects/demo/sources/index.json"
    index.parent.mkdir(parents=True, exist_ok=True)
    index.write_text("[]\n", encoding="utf-8")
    # Never ship personal model settings, task commands, serial ports, or role overrides.
    # Distribution defaults are versioned separately from the editable dev workspace.
    defaults = ROOT / "packaging/defaults"
    for item in defaults.glob("*.json"):
        shutil.copyfile(item, stage / "config" / item.name)
    return stage


def build(require_installer=False):
    if sys.platform not in ("darwin", "win32"):
        raise SystemExit("桌面安装包必须在 Windows 或 macOS 本机/runner 上构建")
    stage = stage_assets()
    args = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onedir", "--windowed", "--name", "HardwareAgentForge",
            "--distpath", str(ROOT / "dist"), "--workpath", str(ROOT / "build/pyinstaller"), "--specpath", str(ROOT / "build"),
            "--paths", str(ROOT), "--collect-all", "webview", "--collect-submodules", "keyring.backends",
            "--hidden-import", "serial", "--hidden-import", "certifi",
            "--exclude-module", "PyQt5", "--exclude-module", "PyQt6", "--exclude-module", "PySide2", "--exclude-module", "PySide6"]
    for directory in ("config", "workflows", "web", "projects", "skills", "examples"):
        args += ["--add-data", str(stage / directory) + os.pathsep + directory]
    if sys.platform == "darwin":
        args += ["--osx-bundle-identifier", "local.hardwareagent.forge"]
        if os.environ.get("APPLE_SIGNING_IDENTITY"):
            args += ["--codesign-identity", os.environ["APPLE_SIGNING_IDENTITY"]]
    args += [str(ROOT / "packaging/desktop_entry.py")]
    run(args, cwd=ROOT)
    release = ROOT / "release"
    release.mkdir(exist_ok=True)
    arch = platform.machine().lower()
    if sys.platform == "darwin":
        app = ROOT / "dist/HardwareAgentForge.app"
        executable = app / "Contents/MacOS/HardwareAgentForge"
        import plistlib
        plist_path = app / "Contents/Info.plist"
        with plist_path.open("rb") as stream:
            info = plistlib.load(stream)
        info.update(CFBundleDisplayName="Hardware Agent Forge", CFBundleShortVersionString=VERSION, CFBundleVersion=VERSION)
        with plist_path.open("wb") as stream:
            plistlib.dump(info, stream)
        # Updating Info.plist requires re-signing the outer bundle.
        identity = os.environ.get("APPLE_SIGNING_IDENTITY", "-")
        sign_args = ["codesign", "--force", "--sign", identity]
        if identity != "-":
            sign_args += ["--options", "runtime", "--timestamp"]
        run(sign_args + [app])
        run(["codesign", "--verify", "--deep", "--strict", app])
    else:
        executable = ROOT / "dist/HardwareAgentForge/HardwareAgentForge.exe"
    # Self-test also exercises frozen Python subprocesses (no external Python required).
    result_path = ROOT / "build/packaged-selftest.json"
    result_path.unlink(missing_ok=True)
    env = dict(os.environ, FORGE_SELF_TEST_OUTPUT=str(result_path))
    run([executable, "--self-test"], env=env, timeout=120)
    import json
    if not result_path.exists() or not json.loads(result_path.read_text())["passed"]:
        raise SystemExit("打包后二进制自检失败")
    shutil.copyfile(result_path, release / ("selftest-" + sys.platform + "-" + arch + ".json"))
    if sys.platform == "darwin":
        dmg_stage = ROOT / "build/dmg"
        if dmg_stage.exists():
            shutil.rmtree(dmg_stage)
        dmg_stage.mkdir(parents=True)
        run(["ditto", app, dmg_stage / app.name])
        (dmg_stage / "Applications").symlink_to("/Applications", target_is_directory=True)
        (dmg_stage / "安装说明.txt").write_text("将 HardwareAgentForge.app 拖到 Applications。\n本包为开发预览版；公开分发前需 Developer ID 签名及 Apple 公证。\n配置和项目保存到 ~/Library/Application Support/Hardware Agent Forge。\n", encoding="utf-8")
        filename = "HardwareAgentForge-%s-macos-%s.dmg" % (VERSION, arch)
        run(["hdiutil", "create", "-volname", "Hardware Agent Forge", "-srcfolder", dmg_stage, "-ov", "-format", "UDZO", release / filename])
        run(["hdiutil", "verify", release / filename])
    else:
        filename = "HardwareAgentForge-%s-windows-x64-portable" % VERSION
        shutil.make_archive(str(release / filename), "zip", ROOT / "dist", "HardwareAgentForge")
        iscc = shutil.which("ISCC.exe")
        if not iscc:
            candidate = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Inno Setup 6/ISCC.exe"
            if candidate.exists():
                iscc = str(candidate)
        if iscc:
            run([iscc, "/DAppVersion=" + VERSION, "/DSourceDir=" + str(ROOT / "dist/HardwareAgentForge"), "/DOutputDir=" + str(release), ROOT / "packaging/windows-installer.iss"])
        elif require_installer:
            raise SystemExit("已生成便携 ZIP；安装包构建需要 Inno Setup 6 的 ISCC.exe")
        else:
            print("未安装 Inno Setup，只生成便携 ZIP。")
    files = sorted(p for p in release.iterdir() if p.suffix.lower() in (".dmg", ".zip", ".exe"))
    (release / "SHA256SUMS.txt").write_text("".join(hashlib.sha256(p.read_bytes()).hexdigest() + "  " + p.name + "\n" for p in files), encoding="utf-8")
    print("发行产物：", release)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--require-installer", action="store_true")
    build(parser.parse_args().require_installer)
