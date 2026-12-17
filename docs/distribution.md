# 三种发行方式

三个入口共用 `forge/` 核心、项目格式、模型配置、阶段工作流和证据记录。

| 发行形式 | 使用体验 | 构建产物 | 构建方式 |
|---|---|---|---|
| Docker 终端对话 | Windows/macOS 安装 Docker 后，终端输入需求与命令 | Linux amd64/arm64 镜像 | Dockerfile + container workflow |
| Windows 桌面 | 安装后点击图标，在独立窗口对话、运行和审核 | x64 安装 EXE + 便携 ZIP | Windows runner / Windows 本机 |
| macOS 桌面 | 打开 DMG，把 App 拖到 Applications | arm64 / Intel 分别构建 DMG | 对应架构 Mac runner / 本机 |

桌面包会包含 Python、应用和依赖，使用者不需要另外安装 Python；ESP-IDF、EDA、JTAG 等外部工具链仍需按实际项目安装。Windows 桌面使用 WebView2，Mac 使用系统 WebKit。Windows 安装器目前不捆绑 WebView2 离线安装器，缺少运行时的系统需先安装 [Microsoft WebView2 Runtime](https://developer.microsoft.com/en-us/microsoft-edge/webview2/)。

## Docker：当前可用的是本地构建

在工程根目录执行，以下命令兼容 macOS 终端与 Windows PowerShell：

```bash
docker build -t hardware-agent-forge:local .
docker run --rm -it -v forge-data:/data hardware-agent-forge:local
```

也可用 Compose：

```bash
docker compose build
docker compose run --rm forge
```

进入对话后：

```text
你 > 我想做一块 ESP32-S3 采集板，串口连接上位机
你 > /run
你 > /approve
你 > /approve
你 > /status
你 > /exit
```

Mock 可无 Key 演示。真实模型可交互配置：

```bash
docker run --rm -it -v forge-data:/data hardware-agent-forge:local configure deepseek
```

输入模型 ID、可选 API 地址和隐藏输入的 Key。Docker 默认不提供系统钥匙串，选择不保存密钥，随后在同一个进程直接进入真实模型对话。下一次运行重新输入 Key，或从宿主机环境传入：

```bash
docker run --rm -it -v forge-data:/data -e DEEPSEEK_API_KEY hardware-agent-forge:local chat --provider deepseek
```

`forge-data` 保存模型名、项目、产物、对话和 SQLite。删除临时容器不会删除数据卷。不要把 API Key 写进镜像、Dockerfile 或命令行参数；`-e 名称` 读取宿主机已设置的环境变量。

### 发布后才能直接 pull

本工程没有预设真实仓库账号，没有声称现成镜像已经发布。`.github/workflows/docker.yml` 会在仓库中构建测试；手动勾选 publish 或推送 `v*` tag 时发布到当前仓库所有者的 GHCR。首次发布后应按你的分发策略设置包的可见性。公开镜像可供普通用户直接下载：

```bash
# OWNER 必须换为实际发布账号；这是发布后的模板地址。
docker pull ghcr.io/OWNER/hardware-agent-forge:latest
docker run --rm -it -v forge-data:/data ghcr.io/OWNER/hardware-agent-forge:latest
```

发布流程同时构建 `linux/amd64` 和 `linux/arm64`，由 Docker 选择匹配镜像。当前本机未安装 Docker，因此镜像构建、容器实测和推送还需在 Docker 环境或上述 CI 中执行。

### 实物连接

终端版与原生版的协议和工程一致，但 Docker Desktop 中的进程运行在 Linux VM 中。COM/USB 串口、EDA 桌面和宿主机工具链不会自动映射进容器。初期容器模式用于模型对话、方案、代码与日志回放；板级联调优先用原生桌面版。后续可接宿主机设备代理，或按 [Docker USB/IP 指南](https://docs.docker.com/desktop/features/usbip/) 配置经过验证的设备映射。当前没有内置宿主机设备代理。

Docker 入口不开放 HTTP 端口，默认直接进入终端对话。容器内 Ollama 地址需要改为宿主机可达的服务地址，并正确配置其 HTTPS/访问策略；默认 127.0.0.1 指向容器自身。

## 当前交付状态

- 已在当前 Apple Silicon Mac 生成 arm64 DMG；打包后二进制自检通过 8 阶段、2 次审核及离线协议检查，磁盘映像校验通过，实际打包后的原生窗口也已打开验证。
- Windows EXE / 便携 ZIP 和 Intel DMG 已配置构建流程，尚未在对应 runner 实际生成或验证。
- Dockerfile、Compose、多架构构建与 GHCR 发布流程已就绪；当前未构建或发布真实镜像。
- 尚未配置 Developer ID / Apple 公证 / Windows Authenticode，Mac 包属于开发预览。

新增三次审核 Skill 的用法见 [ESP32 传感器流程](esp32-sensor-workflow.md)。更新前退出旧版应用，再打开新版，避免两个版本同时服务同一工作区。

白色布局、对话目录、上传、串口、终端和代码编辑见 [工作台说明](workbench.md)。

## 桌面使用

启动后首先在“模型与 API 设置”选择供应商，填写账户可用模型名和 Key。未配置前可用 Mock。

- Key 默认只保留到应用退出；勾选后交给系统凭据库（macOS Keychain / Windows Credential Manager）。凭据库失败会明确报错，不降级写明文配置。
- 模型设置和工程分别存到用户数据目录，升级应用不会覆盖已有配置或项目。
- Windows：`%LOCALAPPDATA%\HardwareAgentForge`。
- macOS：`~/Library/Application Support/Hardware Agent Forge`。
- 环境变量 `FORGE_HOME` 可覆盖默认工作区。开发模式默认仍使用源码目录；`python -m forge desktop` 可在当前工程打开桌面窗口。
- 当前桌面对话保存在项目 conversations 下的独立时间目录，左侧可以恢复历史对话；`.forge/chats/` 保留索引。页面刷新恢复同一对话，不重复创建目录。
- 对话里的 `/run` 执行工作流；普通文字是方案讨论。不会把普通讨论自动当成烧录或设备操作授权。

应用绑定随机回环端口，并给本次会话生成令牌；API 同时检查回环 Host、同源与令牌。退出原生窗口会停止本地服务。任务正在运行时会提示等待完成/审核暂停后再关闭。

## 本机打包

建议使用干净的 Python 3.12 环境。依赖放在项目虚拟环境中，不修改系统 Python：

```bash
python -m venv .venv-build
# 激活环境（Windows PowerShell）
.venv-build\Scripts\Activate.ps1
# 或 macOS
source .venv-build/bin/activate

python -m pip install -e ".[desktop,build]"
python scripts/build_desktop.py
```

当前这台 Mac 的 Xcode Python 为 3.9，额外使用 `packaging/macos-py39-constraints.txt` 固定兼容的 PyObjC 11 系列；正常 Python 3.12 runner 无需这个兼容约束。

- Mac 生成 `release/HardwareAgentForge-0.4.0-macos-arm64.dmg`（Intel 主机对应 x86_64）。
- Windows 生成 `release/HardwareAgentForge-0.4.0-windows-x64-portable.zip`；安装 Inno Setup 6 后另生成 `...-setup.exe`。CI 使用 `--require-installer` 确保缺少安装器编译器时明确失败。
- 每次构建运行打包后的 `--self-test`：自动走过 Mock 流程及两次审核，真正执行内置 Python 协议检查，再核验结果。
- `release/SHA256SUMS.txt` 给出安装包校验值。
- `packaging/defaults/` 是发行默认配置，与开发者正在使用的 config 隔离，避免把个人模型配置、命令白名单或串口设置打进发行版。
- `scripts/create_source_archive.py` 生成干净的源码发行 ZIP，不含密钥、数据库、会话、虚拟环境及历史产物。

[PyInstaller 按目标平台构建](https://pyinstaller.org/en/stable/)，所以 Mac 本机不会伪造一个 Windows EXE。`.github/workflows/desktop.yml` 分别提供 Windows x64、Mac arm64 和 Mac Intel 构建，产物存入 GitHub Actions Artifacts；当前目录尚未连接远端仓库，CI 尚未执行。

## 签名与公开下载

本地 Mac 包是开发预览，PyInstaller 生成本机所需的 ad-hoc 签名，不等于 Developer ID 分发签名，也没有完成 Apple 公证。公开分发需提供 Developer ID，配置签名、公证、staple，再上传正式下载位置。可通过 `APPLE_SIGNING_IDENTITY` 传给打包脚本；公证尚未自动化。Windows 安装包也尚未接 Authenticode 签名。

仓库当前未配置发布账号或公开下载地址。准备好的 CI 负责生成产物，容器发布到 GHCR；桌面包的公开 Release 发布和签名证书需要后续配置。
