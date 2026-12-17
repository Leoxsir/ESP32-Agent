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

## EDA：嘉立创专业版 / KiCad

当前未自动安装或调用 EDA，也没有生成原理图或 PCB。建议 EDA 插件定义以下接口：

| 接口 | 输入 | 完成证据 |
|---|---|---|
| `eda.doctor` | 客户端与项目位置 | connected、版本、会话 |
| `eda.inspect` | session、文档/器件查询 | 动态 API 签名、实际库条目 |
| `eda.apply_patch` | 备份路径、操作草稿 | 项目副本、变更记录 |
| `eda.check` | session、检查类型 | ERC/DRC 明细、passed |
| `eda.export` | 项目、明确输出目录 | BOM、网表、Gerber、钻孔和 hash |

嘉立创接入遵循已有 `esp32-hardware-design` 技能：先确认 connected=true，通过环境适配器动态查询签名，单写入者，改工程前备份，检查内部 passed，设计结论以文件和真实返回值判定。技能中提及的 `tools/eda.py` 不在本骨架中，必须先移植真实适配器，不能直接复制命令并声称可用。KiCad CLI 接入同理，按实际安装版本查询能力。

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
