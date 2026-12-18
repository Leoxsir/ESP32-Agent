# ESP32-Agent · Hardware Agent Forge

**面向个人硬件开发者的本地研发工作台。** 从一段需求开始，逐步确认传感器、ESP32 裸芯片和引脚，再整理外围电路、BOM、固件草稿与上位机协议。每一步保留可回看的输入、输出和人工审核记录。

[快速开始](#立即运行) · [可复现案例](#可复现案例) · [工作台指南](docs/workbench.md) · [图形化上位机](docs/workbench.md#graphical-host) · [无线采集](docs/workbench.md#wireless) · [多设备运维](docs/workbench.md#fleet) · [故障修正与回归](docs/workbench.md#repair) · [批量生产测试](docs/workbench.md#factory) · [生产管理](docs/workbench.md#production) · [设计知识库](docs/workbench.md#knowledge) · [传感器设计](docs/esp32-sensor-workflow.md) · [架构说明](docs/architecture.md) · [集成计划](docs/integrations.md) · [提交历史](https://github.com/Leoxsir/ESP32-Agent/commits/main/)

![白色三栏工作台，左侧为项目，中间为对话和终端，右侧为功能仿真和固件编辑器](docs/workbench-white-preview.jpg)

## 从哪里开始

| 使用场景 | 入口 | 可以检查的结果 |
| --- | --- | --- |
| 第一次体验 | 选择 Mock 与 `full-stack`，在对话中输入 `/run 设计环境采集节点` | 两次人工确认后查看八个阶段和离线协议结果 |
| 已有数据手册 | 配置模型，登记资料来源，输入 `/design 设计一个温湿度采集节点，使用 I²C 并预留调试接口` | 分三次确认外设、引脚和完整连接表。缺少证据时先补资料并修订 |
| 对比固件节拍 | 打开 [默认工程](projects/demo/firmware/main/main.c) 和 [环境采集工程](https://github.com/Leoxsir/ESP32-Agent/blob/main/projects/p_20261102_164521_328f11/firmware/main/main.c) | 示例循环延时分别为 1000 ms 和 500 ms，遥测内容为运行时间 |
| 排查板卡异常 | 串口监视器 → 功能验证 → 诊断 → [查看修改与复测流程](docs/workbench.md#repair) | 对照已审核网络、预览差异、备份和保存，按实际下载记录核对回归条件 |
| 温湿度电路第三次审核 | [C1 电路说明](docs/environment-c1/review.md) · [逐位号 BOM](docs/environment-c1/parts.csv) · [引脚与网络](docs/environment-c1/nets.csv) | 38 个装配位号、21 种嘉立创物料、24 条网络。核对原厂资料与电源条件后再进入绘图 |
| 温湿度 USB-C 方案 | [B1 选型与引脚审核](docs/environment-usb.md) · [33 个焊盘](docs/environment-pins.csv) | 推荐 ESP32-C3FH4X，USB 单线供电与通信，另留 UART0 恢复测试点，待第二次确认 |
| 温湿度采集首审 | [查看 A1 草案](docs/environment-review.md)，用下方命令生成本地记录 | 复核传感器、电源、串口及待确认条件，原有工作流保持待审 |
| 审查设计与实验 | 运行卡 → [设计审查与实验记录](docs/workbench.md#assurance) | 核对百分制证据评分、整改清单、模型预算、实测超限点和固件摘要，导出带校验清单的审查包 |
| 查找设计经验 | 左侧「设计知识库」或 `/knowledge ESP32-C3`，详见[检索与引用](docs/workbench.md#knowledge) | 查看审核方案、器件连接、串口故障、复测和生产异常，选择摘要加入新需求 |
| 图形化生产管理 | 在「业务固件」配置并编译后进入「生产管理」，侧栏可查[本机批次](docs/workbench.md#production) | 多工位进度、通过率趋势、异常分类、Excel 明细和合格品二维码标签 |
| 小批量烧录与验收 | 解压业务固件 product.zip，按 [生产指南](examples/product/FACTORY.md) 编译、生成批次清单并离线预检 | 核对芯片和 MAC，确认后分组并行写入，导出 HTML 与 JSON 报告 |
| 管理多块板卡 | 解压采集应用的 product.zip，按 [操作指南](examples/product/FLEET.md) 登记设备并运行 `python3 fleet.py monitor` | 查看状态、历史曲线及维护记录，另可在终端预检 Wi-Fi 分批升级 |
| 验证上位机 | 运行 [协议检查](projects/demo/host/check_contract.py) 与 [离线回放](projects/demo/host/monitor.py) | 查看帧类型、序号、时间戳和异常输入处理 |

**当前设计边界**　三次审核后可手动触发嘉立创单页原理图生成、网表回读、有限网名纠错和原理图 DRC。另行授权后可生成[独立 PCB 顶层初排](docs/integrations.md#pcb-placement)，重开核对板框、器件和焊盘。可选[双层自动布线与铺地](docs/integrations.md#pcb-routing)，生成[生产前预审报告](docs/integrations.md#pcb-preflight)，也可[自动比较多组布局与布线](docs/integrations.md#pcb-optimize)。源文件格式与时钟回流检查仍有未通过项。可用[ESP-IDF 编译、下载与串口验证](docs/workbench.md#idf-debug)调试已有板卡，通过[板卡诊断与复测](docs/workbench.md#board-diagnostics)对照串口异常、已审核网络和固件引脚。可在三次审核后[生成外设测试固件和验收报告](docs/workbench.md#peripheral-tests)，再为已适配的输入[生成周期采集应用和上位机](docs/workbench.md#product-firmware)。尚未完成实板烧录。示例工程中的 [硬件规格](projects/demo/hardware/design_spec.json) 保留待定字段，不能据此投板。

## 目标与验收

| 目标 | 验收方法 | 当前证据 |
| --- | --- | --- |
| 审核后继续执行 | 未确认时保持暂停，拒绝后停止 | [工作流测试](tests/test_workflow.py) |
| 设计修订可追踪 | 回退引脚阶段后，旧引脚文档标记失效，历史产物保留 | [工作区测试](tests/test_workspace.py) |
| 设计资料有依据 | 检查文件摘要、C 编号、引脚表与网络端点 | [结构校验](forge/design_validation.py)，仍需人工复核 |
| 多模型适配 | 检查三类协议的请求与响应 | [模拟响应测试](tests/test_providers.py)，真实供应商待验证 |
| 从设计到 EDA 工程 | 将批准的连接表与 EDA 导出网表逐端点比对 | 已实测绘图后端 |

审核时要特别核对外设信号是否接到实际器件、多个相同器件是否各有独立位号，以及完整 MPN 与 C 编号是否对应同一商品条目。当前结构校验可能漏掉这些错误。大型资料的来源索引超过 64 KB 时，文件工具也可能无法直接读取。使用聊天命令切换运行前请核对项目与运行 ID。

## 可复现案例

在仓库根目录运行下面的命令。仅需 Python 3.9+，无需模型密钥、开发板或 EDA 客户端。前三项各应运行一个测试并显示 `OK`，测试使用临时工作区和合成数据。

| 案例 | 命令 | 预期行为 |
| --- | --- | --- |
| 三次设计确认 | `python3 -m unittest discover -s tests -p test_sensor_design.py -k three_gates` | 逐次暂停，最终状态为 completed，未写入原理图 |
| 上游修订 | `python3 -m unittest discover -s tests -p test_workspace.py -k second_pin` | 第二次确认生成引脚说明，回退后旧说明失效 |
| 协议异常 | `python3 -m unittest discover -s tests -p test_workflow.py -k failed_protocol` | 故意损坏的协议样例被拒绝，下游阶段停止 |
| 离线帧检查 | `python3 projects/demo/host/check_contract.py` | 处理 3 帧和 5 个反例，输出 passed=true、hardware_verified=false |

## 白色三栏工作台

在 C1 工程验证对话中点击“电气审查”可检查本机草案与归档网表。补充资料后或名称修订验证通过后也会自动检查。详见[电气审查、计算假设与样板复核清单](docs/environment-c1/electrical.md)。

在已有 C1 验证对话中选择“核对原厂资料”或“修订名称 / 复核报告”。Agent 可核对三星电容规格，并在确认后恢复独立测试工程中的库名称模板，保存后重新核对完整网表和 DRC。详见[名称修订与厂商资料复核](docs/environment-c1/refinement.md)。

已有环境监测快照的项目可点击“导入 C1”，核对资料后选择“个人云端测试 / 查看结果”。首次绘图需确认，程序保存后用独立会话重新核对网表。详见[输入文件、操作步骤和复读结果](docs/environment-c1/cloud-test.md)。正式审核及半离线绘图入口保持原有条件。

左侧项目与历史对话，中间运行过程/对话和底部命令终端，右上功能仿真、右下可编辑固件。每个新对话自动创建按时间命名的目录，分别保存 AI 输出、上传资料、最终输出和日志。通过第二次引脚审核后自动生成 `esp32-pin-functions.md`。

支持真实串口枚举/收发、资料上传与 PDF 文字提取、代码手工编辑/AI 草稿及修改前后归档。右上当前是 GPIO/ADC/按键/串口功能模型，不执行任意 ESP32 固件；详情见 [工作台说明](docs/workbench.md)。

## ESP32 传感器设计 Skill

新增 `esp32-sensor-design`：**对话提取需求/传感器 → 用户确认 → ESP32 裸芯片选型/引脚 → 用户确认 → 详细外围电路/全部元件嘉立创编号/逐脚连接表 → 绘图前最终确认**。

终端输入 `/design 需求`，或工作台选择“ESP32 裸芯片 · 传感器到外围电路（三次审核）”后发送 `/run 需求`。支持修改意见、回退阶段、下游审核失效和版本存档。资料/引脚/C 编号缺失时阻止确认；工作台的嘉立创 EDA 面板可查询器件、下载指定厂商手册。详见 [Skill 流程说明](docs/esp32-sensor-workflow.md) 与 [Skill 原文](skills/esp32-sensor-design/SKILL.md)。

### ESP32 全系列选型与原理图审核

用 `/chips` 浏览[乐鑫 SoC 目录](https://www.espressif.com/products/socs)的 53 个订购型号，或用 `/chips ESP32-C6` 比较系列内的封装、GPIO 总量和封装内存储。芯片没有默认型号。指定系列或完整料号后，在首次审核中确认约束，后续切换须回退审核。未收录的型号可导入资料核验。

精确 C 编号查询可读取库符号脚表。审核检查电源与地短接、启动和存储器占脚、原生 USB 差分对、引脚角色、封装和必需电路块的实际连接。完整规则见[设计流程](docs/esp32-sensor-workflow.md)。

### 从型号到原理图

1. 在已连接嘉立创专业版的工作台中输入 `/parts BME280`，用 `/parts C92489` 回查候选型号、封装和库绑定。查询不提供库存或报价。
2. 用 `/datasheet ESP32-C6FH4` 获取系列手册，再用 `/search ESP32-C6FH4` 查订购表。支持 14 份乐鑫 PDF 和 BME280 手册，其余资料可手动导入。
3. 核对手册版本、引脚和封装后完成三次审核。在半离线模式生成独立原理图，查看预览和网表差异。单页排版优先让共享信号的器件相邻，超出图幅会停止。生成结果仍需电气审查。

### 分区原理图与电源检查

工作台根据审核通过的 MCU 脚位和电路块生成中文分区，显示器件参数，在同一区内为符合条件的两脚器件连接电源母线或同网直线。打开「生成 / 查看原理图」后可放大预览，分别查看网表、原理图 DRC、器件重叠及格式报告。单页容不下分区时回退到紧凑排版。

可在第三阶段提供 `power_domains`，检查声明的电压范围、峰值电流与去耦端点。没有数据时不推断供电能力。详见[分区绘图和验证范围](docs/integrations.md#分区绘图和验证范围)。

### 最小系统生成与纠错

可按相同器件分组填写装配表，系统复用已审核的 MCU 物理脚分配，生成逐位号 BOM、连接表和 NC 清单后提交第三次审核。批准后在工作台点击「生成 / 查看原理图」。只允许在本次新建工程内修正能精确定位的错误网名，最多一轮。网表、原理图 DRC 和源文件格式分别报告。详见[装配表字段](skills/esp32-sensor-design/references/deliverables.md)及[纠错范围与检查记录](docs/integrations.md#自动纠错的范围)。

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
- 示例：ESP-IDF 发送 hello 和 uptime telemetry，上位机命令行具备编解码、异常帧处理和真实串口读取入口。独立[板卡自检固件](examples/bringup/main/main.c)支持带序号的应答和心跳，传感器命令需项目自行实现。
- 待接入：射频与差分布线、生产验证、实板烧录验证、JTAG、逻辑分析仪、SCPI、MCP 客户端、知识库检索。
- 当前角色只生成方案/代码草稿并可写入 `artifacts/` 新文件，不能直接覆盖源代码。固件编辑器支持预览差异、采纳草稿和手动保存。
- 当前服务限定回环地址与同源请求，适合单人本机使用。白名单命令仍是本机进程，不是 OS 沙箱；只添加你信任的工具和任务。暂不提供多用户、远程访问、费用预算/定价或强实时采样服务。

## 验证

```bash
python3 -m unittest discover -s tests -v
python3 projects/demo/host/check_contract.py
python3 projects/demo/host/monitor.py
```

测试覆盖完整续跑、审核前不执行命令、拒绝终止、失败阻断下游、崩溃中断、路径与软链接越界、角色权限、互斥执行、模型协议请求/响应。真实 API 尚未使用凭证调用；已验证 ESP-IDF 原生编译，未对实物板卡执行烧录。

## 官方接口依据

协议适配参考 [OpenAI Responses](https://developers.openai.com/api/reference/python/resources/responses/methods/create)、[Anthropic Messages](https://platform.claude.com/docs/en/api/messages/create)、[DeepSeek API](https://api-docs.deepseek.com/)、[Gemini OpenAI compatibility](https://ai.google.dev/gemini-api/docs/openai)、[千问地域地址](https://help.aliyun.com/en/model-studio/base-url)、[Ollama OpenAI compatibility](https://github.com/ollama/ollama/blob/main/docs/api/openai-compatibility.mdx)。模型 ID、地域、额度与专有能力须以账户和官方文档为准，骨架不固定“最新模型”。

## 开发记录与同步

本仓库从现有 0.4.0 工程首次纳入 Git 时开始记录，早期本地开发没有可追溯的 Git 历史。每项完成的变更按实际内容提交，首页记录用户可观察的变化。完整差异见 [main 提交历史](https://github.com/Leoxsir/ESP32-Agent/commits/main/)。

同步约定见 [AGENTS.md](https://github.com/Leoxsir/ESP32-Agent/blob/main/AGENTS.md)。本机 Codex 通过 GitHub 连接器同步，提交说明中的 `Local-Commit` 对应原始本地提交，发布前逐一比对文件树摘要，克隆仓库不会自动启用后台同步。运行数据、导入资料与打包结果留在本机。遇到远端分叉、验证失败或凭据不可用时暂停推送，保留本地改动。

### 近期更新

- **2026-12-18**　第 33 阶段新增 [C1 电气审查](docs/environment-c1/electrical.md)。运行 `python3 -B scripts/environment_circuit.py release/C1-electrical` 在新目录生成离线报告。现有 C1 归档网表一致，16 项符合草案、4 项待复核。国巨资料新增覆盖 7 个位号，尚缺 23 个。临时副本 237 项测试通过，未实测或批准投产。

- **2026-12-18**　第 32 阶段[复核 C1 测试工程](docs/environment-c1/refinement.md)。用 `python3 -B -m forge --root "$PWD" serve` 打开已有验证对话。8 个名称模板修订后，独立复读确认其余网表字段一致，原理图 DRC 为 0 错误、0 警告。新增 5 个位号的厂商引用，尚缺 30 个。临时副本 230 项测试通过，未批准投产。

- **2026-12-18**　第 31 阶段接入 [C1 云端原理图验证](docs/environment-c1/cloud-test.md)。用带 pypdf 的 Python 执行 `python3 -B -m forge --root "$PWD" serve`。首次重开丢失导线，改用画布补写后，38 个位号、145 个引脚和 24 个网络复读一致。原理图 DRC 有 1 条警告，35 个位号缺少原厂资料，未通过生产审核。临时副本 223 项测试通过。

- **2026-12-18**　第 30 阶段提供 [C1 电路草案](docs/environment-c1/review.md)、[系统库快照](docs/environment-c1/library.csv)和[连接定义](docs/environment-c1/wiring.csv)。在源码根目录执行 `python3 -B scripts/environment_circuit.py release/C1`，使用新目录导出电路 JSON、BOM、物料汇总、接线表和逐网报告。加 `--review 项目/artifacts/environment-B1/文件名.json` 可重新核对本地 B1 及其资料。临时副本运行 `python3 -B -m unittest discover -s tests` 通过 217 项测试，已比对符号与焊盘编号。引脚电气复核、板厂层叠和峰值供电仍待验证，未执行原理图 ERC、PCB DRC 或实测。

- **2026-12-18**　第 29 阶段新增 [USB-C 温湿度采集方案](docs/environment-usb.md)。安装 pypdf 后在源码根目录执行 `python3 -B scripts/environment_pins.py demo --fetch`，读取厂商手册并生成独立的 B1 待审 JSON。已备齐同版资料可去掉 `--fetch`。不会批准工作台运行。环境采集项目在 ESP-IDF v6.1.1 的全新 C3 构建中已核对 USB Serial/JTAG 主控制台和 4 MB Flash。临时副本中运行 `python3 -B -m unittest discover -s tests` 通过 211 项测试，并从空资料目录重新生成 B1。固件仍为运行时间示例，未进行实板下载、枚举或传感器测试。

- **2026-12-18**　第 28 阶段新增[温湿度采集 A1 草案](docs/environment-review.md)。在源码根目录运行 `python3 -B scripts/environment_review.py demo --fetch` 获取 Bosch 手册并生成独立待审记录。已有手册可用 `--pdf 文件路径` 替换 `--fetch`。脚本在项目 sources 保存原件，在 artifacts/environment-A1 保存 JSON，校验指定版本的文件摘要和协议版本、波特率。不会修改设计运行或代替人工确认。临时副本运行 `python3 -B -m unittest discover -s tests` 通过 207 项测试，包括手册变化、协议不符及上位机示例帧解析。未进行实物测量。

- **2026-12-17**　[跨目标编译检查](docs/workbench.md#idf-matrix)使用本机 ESP-IDF v6.1.1，联调示例在 SDK 枚举的 11 个 ESP32 目标上均编译成功并核对了镜像清单。未连接或烧录实板。

- **2026-12-17**　[第 24 至 27 阶段](docs/roadmap.md)加入[设计审查、实验记录和交付检查](docs/workbench.md#assurance)。支持当前修订版的证据复算、同系列故障提示、人工测量与构建镜像匹配。工作流新增依赖排序、工具禁用、模型调用上限及串口占用记录。离线检查不能替代实板验证。

- **2026-12-17**　第二十三阶段加入[本地设计知识库](docs/workbench.md#knowledge)。可检索芯片目录、项目资料、已审核电路、维修和批次异常。设计时自动提示历史线索，发送所选引用前重查来源。193 项测试通过，已用临时样例验证检索、引用与审核流程，未验证真实模型建议或实物效果。

- **2026-12-17**　第二十二阶段加入[桌面生产管理](docs/workbench.md#production)。工作台与命令行共享本机台账，可配置工位和验收范围、核对 MAC 后启动批次、按批次导出 Excel 和合格品标签。186 项测试通过，已验证模拟双工位、工作簿读回与二维码解码，未实板烧录或实物打印。

- **2026-12-17**　第二十一阶段加入[多串口生产测试](docs/workbench.md#factory)。按批次记录镜像摘要、序列号和出厂 MAC，写入后核对设备身份并验证所选输入。181 项测试通过，S3、C3、H2 三套固件完成 ESP-IDF 编译和离线预检。并行流程使用虚拟串口和模拟烧录，尚未实板验证。

- **2026-12-17**　第二十阶段加入[GPIO 修正与固件回归](docs/workbench.md#repair)。串口错误可关联采集配置与器件，AI 草稿先展示差异。针对已审核网络的明确 GPIO 宏冲突，可确认保存并在下载后生成命令复测报告。174 项测试通过，使用虚拟串口和模拟下载记录，尚未实板验证。

- **2026-12-17**　第十九阶段加入[多设备运维](docs/workbench.md#fleet)。串口、Wi-Fi、BLE 板卡可统一监测，按设备保存读数和报警。Wi-Fi 分批升级默认仅预检，遇到失败暂停。168 项测试通过，已用模拟数据和虚拟串口验证，尚未实板升级。

- **2026-12-17**　第十八阶段加入[无线采集和 Wi-Fi OTA](docs/workbench.md#wireless)。按芯片能力提供 Wi-Fi 或 BLE 固件，保留 USB 串口。电脑网关提供局域网发现、无线仪表盘和可选 MQTT 转发。160 项测试通过，18 组无线配置编译成功。尚未实板验证，首次下载前请确认至少 4 MB Flash 并备份分区。

- **2026-12-17**　第十七阶段新增[图形化上位机](docs/workbench.md#graphical-host)。在「业务固件」中单独下载 dashboard.html 或随 product.zip 获取，支持实时多通道曲线、阈值报警、串口重连、临时调参、CSV 导出与只读回放。151 项测试通过，Edge 使用模拟串口联调，未验证实物热插拔。

- **2026-12-17**　第十六阶段加入[周期采集业务固件](docs/workbench.md#product-firmware)。支持 SHT3x、按键、ADC 通道配置、FreeRTOS 采集任务、串口调参、错误恢复提示和独立 Python 上位机。149 项测试通过，11 个 ESP32 目标完成合成配置编译，串口交互使用伪串口，尚未实板验证。

- **2026-12-17**　第十五阶段加入[外设验收](docs/workbench.md#peripheral-tests)。由审核方案生成独立 ESP-IDF 工程和逐项清单，支持 SHT3x 温湿度及 CRC、BME280 身份、I²C 地址、按键、LED、ADC、UART 和 SPI 回环。探测结果和人工判定分别归档。142 项测试通过，11 个目标完成合成测试表编译，未实板验证。

- **2026-12-17**　第十四阶段加入[串口诊断、AI 排查建议与复测对比](docs/workbench.md#board-diagnostics)。本地识别六类异常，支持对照已审核 GPIO 和原理图位号，确认后可调用模型分析、生成修改草稿。135 项测试通过，浏览器联调用伪串口和模型替身，尚未实板验证。

- **2026-12-17**　第十三阶段加入原生 ESP-IDF 编译与串口下载入口、板卡自检固件和实时回包验证。v6.1.1 列出的 11 个 ESP32 目标均已完成自检固件编译和 esptool 镜像检查。工作台用系统伪串口验证应答、遥测、命令匹配和下载失败处理，尚未实板烧录。见[板卡调试指南](docs/workbench.md#idf-debug)。

- **2026-12-17**　第十二阶段增加多方案自动评选。启用「PCB 初排 / 布线」中的自动比较后，最多尝试四组独立工程，保留每组布局、布线、预审和评分。S3 实测四组均为 0 飞线、0 条 PCB DRC 违规。上一阶段基准组得分最高，仍有时钟地铜缺口和格式错误，未放行。120 项离线测试通过。[评选规则与复核方法](docs/integrations.md#pcb-optimize)。

- **2026-12-17**　第十一阶段新增 PCB 几何初筛、时钟下方地铜覆盖示意和离线存档复核。S3 样板 Flash 时钟改为顶层零过孔，电源线最小宽度由 6 增至 8 mil。解压重开后 0 飞线、DRC 0 违规。CLK 下方有 26 / 368 个未覆盖采样点，源文件仍报 14 条错误，未放行。112 项离线测试通过。[复现步骤与限制](docs/integrations.md#pcb-preflight)。

- **2026-12-17**　第十阶段在「PCB 初排 / 布线」新增独立授权的实验布线。ESP32-S3 样板调整晶振区后，三条时钟相关网络总线长由 35.309 mm 降至 17.124 mm。解压重开后双层铺地、0 飞线、PCB DRC 0 违规。格式检查仍有 14 条错误，不能投板。106 项离线测试通过。[操作、复现命令和待核查项](docs/integrations.md#pcb-routing)。

- **2026-12-17**　第九阶段增加 PCB 初排。完成审核后点击「PCB 初排」，填写板宽、板高和布局约束。S3 测试板重开核对 29 个器件和 125 个焊盘。仍有 65 条飞线，PCB DRC 报 91 条未连接，源文件校验报 14 条错误，不可投板。[复现命令与限制](docs/integrations.md#pcb-placement)。本次离线测试通过 100 项。

- **2026-12-17**　ESP32 全系列流程新增分区排版和电源域检查。独立 S3 样例重开后 29 个器件、125 脚和 25 条网络匹配，原理图 DRC 无违规，器件边界无重叠。源文件默认画布仍有格式警告。离线回归命令为 `python3 -B -m unittest discover -s tests`。

- **2026-12-17**　导入工作流、桌面工作台、ESP32 设计技能、默认工程和环境采集示例。补充验收表及四个离线案例。从 Git 快照运行 42 项测试，全部通过。尚未进行真实模型或硬件验证。
