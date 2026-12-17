# Hardware Agent Forge · v0.4

面向个人硬件研发的工作流 + Agent 大骨架：在同一个项目中组织**需求、硬件、固件、上位机、联调和审查**。默认 ESP32 示例，可替换为 STM32、RP2040、Linux 设备或其他平台。

这是能运行的基础工程：本地工作台、模型适配、角色路由、工具执行、审核续跑、记录与产物均已实现。具体 EDA 操作、真实固件构建/烧录和仪器接入留在适配层扩展。示例不代表已完成一块可生产的电路板。

## 白色三栏工作台

左侧项目与历史对话，中间运行过程/对话和底部命令终端，右上功能仿真、右下可编辑固件。每个新对话自动创建按时间命名的目录，分别保存 AI 输出、上传资料、最终输出和日志。通过第二次引脚审核后自动生成 `esp32-pin-functions.md`。

支持真实串口枚举/收发、资料上传与 PDF 文字提取、代码手工编辑/AI 草稿及修改前后归档。右上当前是 GPIO/ADC/按键/串口功能模型，不执行任意 ESP32 固件；详情见 [工作台说明](docs/workbench.md)。

## ESP32 传感器设计 Skill

新增 `esp32-sensor-design`：**对话提取需求/传感器 → 用户确认 → ESP32 裸芯片选型/引脚 → 用户确认 → 详细外围电路/全部元件嘉立创编号/逐脚连接表 → 绘图前最终确认**。

终端输入 `/design 需求`，或工作台选择“ESP32 裸芯片 · 传感器到外围电路（三次审核）”。支持修改意见、回退阶段、下游审核失效和版本存档。资料/引脚/C 编号缺失时阻止确认；当前应用需要导入资料，尚未接联网检索。详见 [Skill 流程说明](docs/esp32-sensor-workflow.md) 与 [Skill 原文](skills/esp32-sensor-design/SKILL.md)。

## 三种发行入口

- **终端 / Docker**：`python3 -m forge chat`；Docker 使用 `docker build -t hardware-agent-forge:local .`，然后 `docker run --rm -it -v forge-data:/data hardware-agent-forge:local`。
- **Windows 桌面**：独立窗口，Inno Setup 安装 EXE + 便携 ZIP，提供 Windows 自动构建任务。
- **macOS 桌面**：独立窗口，App + DMG，支持按 arm64 / Intel 分别构建。

桌面已增加模型与 API 设置、研发对话，密钥可仅保留本次会话或保存到系统凭据库。普通对话用于讨论，`/run` 执行工作流，`/approve` 审核继续。三种形式共享核心和项目格式。

详见 [发行与安装指南](docs/distribution.md)，其中明确记录当前可下载产物、尚未执行的平台构建及镜像发布步骤。镜像尚未发布，不能把示例 GHCR 地址当成现成下载链接。

## 立即运行

需要 Python 3.9+。默认模式只有标准库，无需安装依赖、无需 API Key。

```bash
git clone https://github.com/Leoxsir/ESP32-Agent.git
cd ESP32-Agent
python3 -m forge serve
```

打开 <http://127.0.0.1:8765>，保留 Mock 模型，创建工作流。设计审核后继续，协议检查审核后会执行真实的**离线检查命令**，最终归档八个阶段的结果。默认工作流有两个审核关卡，工具中的命令和串口采集也逐次审核。

CLI 同样可用：

```bash
python3 -m forge run "设计 ESP32-S3 数据采集系统和配套上位机"
python3 -m forge list
python3 -m forge status <run_id>
python3 -m forge events <run_id>
python3 -m forge approve <run_id>  # 审核当前具体动作并继续；只在你确认后使用
python3 -m forge reject <run_id>
python3 -m forge resume <run_id>
```

`waiting_approval` 等待审核；`completed` 表示流程结束。是否真正通过以工具检查、测量和人工评审证据判定。失败运行保留记录且不自动重试；修正后创建新运行。工具执行中崩溃会阻止自动重放，先核对设备和磁盘状态。

## 架构

```mermaid
flowchart TB
  UI[浏览器工作台 / CLI] --> Engine[持久化工作流引擎]
  Engine --> Roles[架构 / 硬件 / 固件 / 上位机 / 联调 / 审查]
  Roles --> Router[按角色路由模型]
  Router --> Responses[OpenAI Responses]
  Router --> Claude[Anthropic Messages]
  Router --> Compatible[OpenAI 兼容协议 / 本地模型]
  Roles --> Tools[受控工具注册表]
  Tools --> Files[项目文件与产物]
  Tools --> Tasks[构建 / 检查 / 烧录适配入口]
  Tools --> Serial[串口采集 / 离线回放]
  Tools -. 扩展 .-> EDA[EDA / JTAG / 示波器 / MCP]
  Engine --> DB[SQLite 状态 / 事件 / 审核记录]
  Contract[共享通信协议] --> Roles
```

六个角色由引擎顺序调度，每个角色具有自己的提示词、模型路由和工具权限。当前调度器为**顺序工作流**，没有并发多 Agent 竞争同一项目。审查角色使用不同职责与上下文，默认并没有强制使用独立模型。

## 接入模型 API

桌面可以在模型设置中直接填写；终端可运行 `python3 -m forge configure deepseek`。也可以编辑 `config/providers.json`，把目标提供方的 `model` 改为你账户实际可用的模型 ID，再在终端设置对应环境变量。从启动服务的终端继承变量，配置修改后新建运行才会使用新配置。不要把密钥写进 JSON。

```bash
export DEEPSEEK_API_KEY='你的密钥'
python3 -m forge serve
# 或者
python3 -m forge run "你的需求" --provider deepseek
```

`.env.example` 仅提供变量名，程序不会自动加载 `.env`。浏览器模型选项在模型名为空时禁用；填好配置后刷新。模型调用失败会明确失败，不会偷偷切回 Mock。

| 预设 | 协议实现 | 本地配置 |
|---|---|---|
| OpenAI | Responses | `openai`，`OPENAI_API_KEY` |
| Anthropic | Messages | `anthropic`，`ANTHROPIC_API_KEY` |
| DeepSeek | OpenAI 兼容 Chat Completions | `deepseek`，`DEEPSEEK_API_KEY` |
| Gemini | OpenAI 兼容 Chat Completions | `gemini`，`GEMINI_API_KEY` |
| 通义千问 | OpenAI 兼容 Chat Completions | `qwen`，`DASHSCOPE_API_KEY`，按地域修改地址 |
| Ollama | 本地 OpenAI 兼容 Chat Completions | `ollama`，先拉取模型并启动 Ollama |
| 其他网关 | 增加 `openai-compatible` 配置项 | 自定义 base_url / api_key_env / model |

`base_url` 填协议前缀，如 `https://api.example.com/v1`，程序追加 `/responses`、`/messages` 或 `/chat/completions`。可通过 `parameters` 传入账户/模型特有参数。Chat Completions 某些模型需要 `token_parameter: "max_completion_tokens"`。兼容协议并不保证支持各家的图像、搜索、文件上传、思考流或原生工具调用；当前统一为文本 JSON 动作循环。

示例新增供应商：

```json
"custom": {
  "protocol": "openai-compatible",
  "base_url": "https://your-gateway.example/v1",
  "api_key_env": "CUSTOM_API_KEY",
  "model": "your-model-id",
  "max_tokens": 4000,
  "timeout": 90,
  "parameters": {}
}
```

如需混合模型，修改 `config/agents.json` 中具体角色的 `provider`。`null` 继承本次运行的选择；例如 hardware 使用 `anthropic`、firmware 使用 `openai`、integration 使用 `deepseek`。这些角色调用会把当前需求、上游阶段产物及允许读取的工具结果发送到所选 API。

## 工程导航

```text
forge/                  引擎、模型适配、工具、SQLite、本地 HTTP、CLI
config/providers.json   模型供应商、协议与账户环境变量名
config/agents.json      角色到模型的路由与工具权限
config/tools.json       可执行任务白名单、可用串口
workflows/              可编辑的阶段流程 JSON
web/                    无构建依赖的本地工作台
projects/demo/          硬件草稿、ESP-IDF、上位机、共享协议、模拟记录
.forge/                 本地运行数据库和工作区执行锁（自动生成）
projects/*/artifacts/    按 run_id 分开的产物（自动生成）
docs/architecture.md    核心数据流、状态机和扩展边界
docs/integrations.md    EDA、构建、烧录、串口、仪器、MCP 接入方法
docs/roadmap.md         下一阶段的落地顺序与验收条件
```

新增项目时复制 `projects/demo` 到 `projects/<名称>`，替换需求与协议；工作台自动枚举目录。项目名称只允许字母、数字、下划线和横线。

## 当前实现与边界

- 已实现：本地工作台、六角色调度、三种 API 协议适配、每角色模型路由、JSON 动作循环、工具白名单、审核/拒绝/续跑、SQLite 事件、产物归档、跨平台项目执行互斥、终端对话、原生桌面窗口、离线协议检查、串口采集与回放。
- 示例：ESP-IDF 发送 hello 和 uptime telemetry，上位机命令行具备编解码、异常帧处理和真实串口读取入口。command/ack 状态机、完整 GUI、传感器与引脚选型待实现。
- 待接入：EDA 原理图/PCB 操作、ERC/DRC、真实构建/烧录、JTAG、逻辑分析仪、SCPI、MCP 客户端、知识库检索。
- 当前角色只生成方案/代码草稿并可写入 `artifacts/` 新文件，不能直接覆盖源代码。下一阶段用独立补丁审查流程接入源码修改。
- 当前服务限定回环地址与同源请求，适合单人本机使用。白名单命令仍是本机进程，不是 OS 沙箱；只添加你信任的工具和任务。暂不提供多用户、远程访问、费用预算/定价或强实时采样服务。

## 验证

```bash
python3 -m unittest discover -s tests -v
python3 projects/demo/host/check_contract.py
python3 projects/demo/host/monitor.py
```

测试覆盖完整续跑、审核前不执行命令、拒绝终止、失败阻断下游、崩溃中断、路径与软链接越界、角色权限、互斥执行、模型协议请求/响应。真实 API 尚未使用凭证调用；开发板、EDA、ESP-IDF 工具链尚未连接验证。

## 官方接口依据

协议适配参考 [OpenAI Responses](https://developers.openai.com/api/reference/python/resources/responses/methods/create)、[Anthropic Messages](https://platform.claude.com/docs/en/api/messages/create)、[DeepSeek API](https://api-docs.deepseek.com/)、[Gemini OpenAI compatibility](https://ai.google.dev/gemini-api/docs/openai)、[千问地域地址](https://help.aliyun.com/en/model-studio/base-url)、[Ollama OpenAI compatibility](https://github.com/ollama/ollama/blob/main/docs/api/openai-compatibility.mdx)。模型 ID、地域、额度与专有能力须以账户和官方文档为准，骨架不固定“最新模型”。
