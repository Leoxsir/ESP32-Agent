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

macOS arm64 上已使用嘉立创专业版 4.1.128 半离线模式，通过 CLI 和工作台 HTTP 接口检查官方快速入门 .eprj2 副本。返回 1 块「波形变换电路」，原理图、PCB 均存在，检查前后输入文件摘要及活动会话集合一致。.eprj3 文件夹复制已做离线测试，尚未用真实 .eprj3 或其他系统验证。自动绘图、ERC/DRC、网表核对与 KiCad 接入仍待开发。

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
