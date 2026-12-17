# 核心架构与约束

## 分层职责

| 层 | 职责 | 当前入口 |
|---|---|---|
| 交互层 | 提交需求、选择模型/项目、查看证据、审核动作 | `web/`、`forge/__main__.py` |
| 编排层 | 决定下一阶段、暂停与恢复、失败终止 | `forge/engine.py` |
| 角色层 | 定义领域职责、可用工具、模型配置 | `ROLES`、`config/agents.json` |
| 模型层 | 对接不同请求和响应协议 | `forge/providers.py` |
| 工具层 | 检查权限、执行具体动作、返回结构化结果 | `forge/tools.py` |
| 证据层 | 运行状态、工具事件、阶段报告、独立产物 | `forge/store.py`、`artifacts/` |
| 设备层 | 真实硬件、串口、构建器、EDA、仪器 | 通过工具适配；大部分尚未接入 |

控制权留在确定性的编排层。模型返回建议动作，引擎校验角色权限、参数对象和每轮调用数后执行。关键动作由具体待审对象绑定，用户审核的是工具名、参数或配置的 argv；不是允许模型无限制执行命令。

## 工作流

```mermaid
flowchart LR
  A[需求与系统架构] --> B[硬件设计草稿]
  B --> G1{人工设计审核}
  G1 --> C[固件架构草稿]
  C --> D[上位机架构草稿]
  D --> G2{审核离线检查命令}
  G2 --> E[协议一致性检查]
  E --> F[联调分析]
  F --> G[独立职责审查与交付]
```

工作流 JSON 使用三种步骤：`agent`、`gate`、`check`。当前按数组顺序执行，后续可换成带依赖 DAG，但对同一 EDA 工程、串口和烧录口的写操作仍应互斥。

- `agent`：读取需求、前序阶段产物和工具目录，开始最多 6 轮模型循环；每轮最多 3 个调用。需审核的工具一轮只允许一个。当前上下文上限 100000 字符，避免无限累积。
- `gate`：持久化待审核信息后暂停。批准后记录人工审核结果；拒绝后终止运行。
- `check`：先展示配置任务并等待批准；执行真实子进程，非零退出或超时阻断下游。程序输出和退出码作为证据，模型无权伪造其结果。

## 状态与恢复

```mermaid
stateDiagram-v2
  [*] --> ready
  ready --> running
  running --> waiting_approval
  waiting_approval --> ready: 审核通过
  waiting_approval --> rejected: 拒绝
  running --> completed: 所有阶段归档
  running --> failed: 检查/模型/工具中断异常
  completed --> [*]
  failed --> [*]
  rejected --> [*]
```

SQLite 保存需求、配置快照、阶段索引、阶段结果、对话、轮次、pending 动作与 in_flight 标记。事件表用自增序号记录调用、结果和审核。

正常审核续跑保留原来的对话与已完成阶段。执行前落盘 `in_flight`，结果入库后清除；重启时若发现该标记，转为失败，避免设备动作被自动重放。这不是外部设备与 SQLite 的分布式事务，也不承诺所有崩溃窗口的 exactly-once。中断后先核对真实状态；阶段检查再次执行必须重新审核。

配置在创建运行时快照，新修改只影响后续运行。工作区采用进程级文件锁，CLI 与服务器之间也不能并行执行动作。默认运行记录最近 100 条，事件 API 分页上限 500；当前界面仅展示首批事件，长流程请用 after 游标导出完整记录。

## Agent 的统一动作格式

```json
{
  "summary": "本轮处理说明",
  "calls": [{"name": "files.read", "args": {"path": "contracts/protocol.json"}}],
  "deliverable": {}
}
```

完成时 `calls=[]`，`deliverable` 是最终对象。不是原生 Function Calling；使用文本 JSON 将不同模型供应商统一起来。解析失败会停止该运行，不执行该轮动作。未来可针对支持的模型切换到原生结构化输出，同时保留本地校验。

## 三类证据

1. **模型报告**：规划、假设、代码草稿、审查意见；无法据此证明实物通过。
2. **工具结果**：真实子进程退出码、串口字节、协议检测结果；应明确测试范围。
3. **硬件证据**：目标板编号、固件 hash、测试条件、测量数据、ERC/DRC 产物；当前需要适配器补充。

推荐后续统一 Evidence 结构：`id, run_id, step_id, source, scope, artifact_path, sha256, device_id, firmware_hash, measured_at, passed, limitations`。现在工具结果与模拟记录已有 `evidence_type` / `scope` / `simulated` 等字段，但尚未强制所有插件使用完整证据 Schema。

## 扩展策略

- 换供应商：优先增加配置；非兼容协议在 `providers.py` 加适配器。
- 换硬件平台：新增项目与协议，修改硬件角色约束、固件工具任务。
- 加工具：在 `Tools` 注册 handler，声明是否审核，再显式授予角色权限。
- 加能力：使用独立插件，例如 EDA、SCPI、JTAG，各自负责连接状态、能力发现、参数检查和证据返回。
- 加源代码修改：产生 patch → 审查 diff → 应用到隔离工作树 → 构建 → 测试 → 合并；避免让模型直接覆盖项目源代码。
- 加知识库：以项目协议、官方数据手册、参考电路和历史故障为检索源，为每段上下文保留出处和版本。当前没有向量库与自动网页检索。


## v0.4 工作台

`projects.py` 管理项目/会话与时间归档；`editor.py` 提供版本检查和 AI 草稿；`terminal.py` 执行用户明确提交的逐条命令；`serial_console.py` 管理独占串口；`pin_document.py` 从已确认方案派生引脚 Markdown。`web/simulation.js` 是浏览器功能模型，不是 CPU 仿真器。布局、API 行为与能力边界见 [工作台说明](workbench.md)。
