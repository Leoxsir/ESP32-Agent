# 工具接入指南

## 命令工具：从真实构建接入

`config/tools.json` 是可信的本地配置，模型不能修改。为任务定义 argv 数组、项目内 cwd、timeout 与 scope，模型只能通过名字调用。

示例（仅配置示意；需安装 ESP-IDF 并配置 Python 环境）：

```json
"firmware_build": {
  "argv": ["idf.py", "build"],
  "cwd": "firmware",
  "timeout": 300,
  "scope": "本地 ESP-IDF 编译，不含烧录与板级功能验证",
  "env_allow": ["IDF_PATH", "IDF_TOOLS_PATH", "IDF_PYTHON_ENV_PATH"]
}
```

当前命令执行只透传少量基础环境变量，API Key 不会自动传给子进程。按你的工具链显式添加 env_allow。`{python}` 替换为启动引擎的 Python。所有任务均在执行前审核。退出码 0 仅证明该任务自身成功；第三方工具的 `ok: true` 也不能代替其内部 `passed` 判定。

自动化烧录应是独立任务，审核里明确板号、固件路径/hash、端口、目标芯片、是否擦除分区；当前还没有这些结构化约束，不能直接把通用命令工具当成可靠的生产烧录系统。

## 串口与上位机

- 离线：`serial.replay` 读取记录并返回 `simulated=true`；默认示例可用。
- 实物：安装 `python3 -m pip install -e '.[serial]'`，在 serial_ports 中添加准确端口。角色提出 `serial.capture` 后审核再打开设备，限制 1–10 秒、最多约 16KB。打开串口可能触发 DTR/RTS 复位，当前采集工具不写命令。
- 独立上位机：`python3 projects/demo/host/monitor.py` 默认回放；加 `--port /dev/cu.xxx` 后直接读取实物串口。这条手工 CLI 不经过 Agent 审核，应由使用者主动运行。
- 下阶段设备会话管理：一个端口一个 owner、按 LF 分帧、版本握手、命令超时、reply_to 关联、断线重连、原始日志存储、设备身份与固件版本绑定。高频数据采集应在独立服务中进行，模型只消费窗口统计、触发事件和摘要。

## 嘉立创 EDA 专业版工程检查

Forge 可以通过专业版内置 CLI 检查连接，并在隐藏副本中读取板卡名称、原理图与 PCB 是否存在。此入口独立于设计审核，不会批准设计、自动绘图、导出网表或运行 ERC/DRC。

### 工作台

1. 启动本机嘉立创 EDA 专业版。Forge 从 PATH 或用户目录下的 `.local/bin` 查找 `lceda-pro` 和 `easyeda-pro`。也可在启动 Forge 的环境中设置 `FORGE_EDA_CLI` 为客户端可执行文件绝对路径。
2. 在 Forge 选择项目，点击左侧「嘉立创 EDA → 检测连接」。确认版本与当前运行模式。Forge 不会切换客户端模式。
3. 点击「打开工程目录」，将可信工程复制到当前项目的 `hardware/eda/`。单文件使用 .eprj 或 .eprj2。文件夹工程请保留完整目录，例如 `hardware/eda/温控板/温控板.eprj3` 及其同级文档，不使用符号链接。
4. 刷新列表，选择工程，点击「检查工程副本」。在对话中核对工程名称和板卡信息。结果自动随对话归档。没有真实工程时列表为空。

### 命令入口

在 Forge 的对话框中使用 `/eda doctor`、`/eda list`、`/eda inspect 温控板/温控板.eprj3`。路径相对于当前项目的 hardware/eda，带空格的对话参数无需引号。独立命令行默认使用 demo，可加 `--project 项目ID`。

```bash
python3 -m forge eda doctor
python3 -m forge eda list
python3 -m forge eda inspect "样机 A.eprj2"
python3 -m unittest discover -s tests -p test_eda.py
```

用户直接输入命令或点击检查即启动检查。硬件 Agent 可以使用 `eda.doctor` 和 `eda.list`，提出 `eda.inspect` 时先停下等待人工审核。批准后工程名称、板卡摘要可能随工具结果发给所选模型。已存在的工作区保留自定义配置，如需开放给模型，请将上述三个工具加入该工作区的 config/agents.json 中 hardware.tools，再新建运行。手动入口无需模型配置。

### 运行边界和验证

工程检查使用临时副本。Forge 记录打开前的会话，核实新会话的来源、隐藏状态和副本路径，等待工程树就绪，最后仅销毁确认属于本次操作的会话。若客户端超时或无法确认会话归属，请手动检查残留会话。临时输入目录默认不随 Git、Docker 或发行包发布。

macOS arm64 上已使用嘉立创专业版 4.1.128 半离线模式，通过 CLI 和工作台 HTTP 接口检查官方快速入门 .eprj2 副本。返回 1 块「波形变换电路」，原理图、PCB 均存在，检查前后输入文件摘要及活动会话集合一致。.eprj3 文件夹复制已做离线测试，尚未用真实 .eprj3 或其他系统验证。已批准设计的绘图和网表核对见下文。已接入原理图 DRC，PCB 检查与 KiCad 接入仍待开发。

## JTAG / 仪器 / 外部 API / MCP

当前已提供工具注册点，以下均是待实现扩展：

- OpenOCD/JTAG：会话互斥，读寄存器、断点、回溯与复位分权；默认禁止任意地址写入。
- 逻辑分析仪：配置采样率/通道、触发、解码器，归档原始捕获与摘要。
- SCPI/VISA：读取身份、测量、电源设定范围与输出开关分开；设备有上下限与互锁。
- MQTT/HTTP/BLE/CAN：共用 Transport 接口，分别实现订阅、收发、帧关联与断线恢复。
- MCP：未来实现 MCP 客户端桥，服务端工具仍需映射到本地名称、参数校验、角色权限与审核策略。当前骨架不是已完成的 MCP 客户端。
- 供应链/文档 API：只读查询与写操作分开；型号和采购编号必须有官方/供应商证据。

自定义工具的最小接入方式（写在受信任的 Python 插件代码里）：

```python
def identify_device():
    return {"connected": False, "status": "adapter_not_configured"}

tools.register("device.identify", "读取设备身份，args: {}", identify_device)
# 再把 device.identify 加入 config/agents.json 的相应角色 tools。
# 新工具注册后即可被权限校验及 catalog 发现。
```

当前没有自动插件扫描/热加载；实例化 Tools 时注册，或扩展为显式模块清单。对有副作用的工具设 `gated=True`。

## 从已批准的连接表创建原理图

这是检查工程之外的独立写入入口。它只创建全新本地工程，不向已打开的用户工程写入。运行前确认客户端为半离线模式，允许读取本地工程位置，且系统器件库可用。接入版本为 macOS arm64 嘉立创专业版 4.1.128。查询器件时会把 BOM 中的 C 编号提供给嘉立创器件库。

1. 使用 `esp32-sensor-design` 完成三个审核阶段。Mock 设计无法批准。审核完成本身不会启动绘图。
2. 在工作台运行卡片点击「生成 / 查看原理图」，核对版本后确认。也可以直接调用命令行，在仓库根目录运行 `python3 -m forge eda draw 运行ID --project 项目ID --revision 0`。将示例参数替换为实际值，修订过的运行请填写对应版本。
3. Forge 复核审批快照与来源摘要，用 C 编号查询器件并核对完整型号、封装和符号脚号。封装按目录名称核对，支持 R0603、C0603 与 0603 这类写法。多部件、隐藏脚、EP 或封装不匹配时需要人工处理，不自动猜测。
4. 新工程位于客户端本地工程目录。布局按符号和导线边界填充空位，按引脚锚点对齐网格，按真实引脚方向引出带网络名的短线，同名网络相连，NC 走独立标记。布局目前限一个图页，超出范围会在创建前停止。它不会布 PCB 或生成生产文件。
5. 落盘和画布同步后，程序按位号、料号和每个物理脚核对导出网表。查看预览及差异，手动核对引脚功能、封装、器件额定参数、网络名称和排版。仅内部连接一致不能证明实物可用。

每个版本的材料位于 `projects/<项目>/artifacts/<运行ID>/drawing-<版本>/`。其中 layout.json 保存布局与器件映射，created.json 保存建项记录，netlist.json 为客户端实际网表，format.json 是格式校验，comparison.json 是逐端点比对结论，preview.png 为客户端渲染，report.json 记录本地工程路径和比对结果。工作台可下载预览、网表与检查结果。CLI 在网表不一致、原理图 DRC 有报错或警告、缺少规则检查结果时返回非零退出码。

### 自动纠错的范围

每次绘图最多读取三次网表以等待画布更新。连续三次差异完全相同，且位号、订购编号、型号和物理脚集合全部匹配时，才考虑修正网名。所有差异都必须对应本次新建工程、当前会话中创建且返回唯一 ID 的带名导线，实际网名须与写入回执一致。仅允许一次修复，最多八根，保持原坐标，按已审核的网名重新生成。引脚缺失、悬空、NC、器件替换、歧义或超出上限时停止自动修复。不自动修改 BOM、批准表、既有工程或设计意图。

修复后等待落盘，重新导出整张网表。verification.json 记录各轮比较与修复回执，发生修复时 before-repair.json 保存原网表。随后运行嘉立创原理图规则检查，drc.json 保留每条规则、严重度和相关图元。clean 表示本次规则检查没有返回违规项，review 表示存在问题，unavailable 表示未能完成检查。源文件格式校验单列。即使网表匹配，也需检查规则明细和电气设计，不能据此投板。

同一版本重复查看使用首次生成时的报告，不重新核对在 EDA 中手工编辑后的内容。中断且已有建项记录时会拦截重复创建，请按 created.json 中的名称先核对客户端项目，保留工程以供检查。修订设计并重新审核后，可以为新版本创建独立工程。

### 离线测试和实测范围

执行 `python3 -m unittest discover -s tests -p test_drawing.py` 可检查审核、修订、重复调用、引脚、封装和网表差异。测试均不启动客户端。实机联调用独立 RC 示例验证绘图后端，使用两个 C25804 和两个 C14663，网络为 VIN、OUT、GND，关闭再打开仍匹配全部 8 个端点。完整 ESP32 设计仍需具备实际批准的 BOM 与源资料后另行验证。

### ESP32-S3 有线最小系统测试

在嘉立创专业版 4.1.128 半离线模式中，使用独立的 S3 测试输入展开 29 个器件，含外部 3.3 V 输入、UART 下载接口、复位和启动绑带、40 MHz 晶振、外部 Flash 和去耦。依据[乐鑫参考设计](https://docs.espressif.com/projects/esp-hardware-design-guidelines/en/latest/esp32s3/schematic-checklist.html)选择测试拓扑。测试脚本在写入时将 R5.2 的 UART_TX 改为 TEST_ONLY，应用代码没有故障注入开关。三次回读一致后，仅修复这一根线。关闭并重新打开后，125 脚、25 个网络一致，原理图 DRC 无报错或警告，29 个器件无包围盒重叠。源文件格式校验另有一条缺少 CANVAS 的警告，客户端使用默认画布。

该样例用于验证装配展开与绘图后端。对话和三次审核采用合成数据离线测试。未进行真实模型调用、RF 匹配、PCB 验证或实物上电。自动纠错的离线测试可运行 `python3 -B -m unittest discover -s tests -p test_assembly.py`。
