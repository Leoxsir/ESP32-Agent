# 交付结构与审核规则

Forge 阶段输出采用 JSON `deliverable`，自动归档到运行产物。可在 `report_markdown` 提供详尽中文说明和表格，JSON 保留可校验数据。不要把字段名示意当成真实器件资料。

## 公共字段

- `phase`：`sensors` / `pins` / `circuit`。
- `report_markdown`：面向用户的完整报告；不得只指向一个不可读的 JSON。
- `blocking_items`：未解决的关键项数组；有内容就不能批准。
- `sources`：数组，每项 `id, kind, url, title, locator, path, sha256, retrieved_at`。kind 为 `manufacturer`（芯片/传感器/基础电路官方资料）或 `lcsc`（当前嘉立创目录）。path 是项目 `sources/` 内已导入文件的相对路径（不接受模型自己写入 artifacts 的内容作为外部证据），sha256 是该文件实际 SHA-256；locator 给出页码/表格/条目或摘录位置。项目文件工具仅支持文本时，应同时准备可读摘录与原始资料的对应关系，不声称模型已看过无法读取的 PDF。
- `simulated`：真实方案为 false；Mock/测试 fixture 为 true，不能获实物设计批准。

来源文件与 URL 是审查线索，hash 只证明文件未变，结构校验无法证明该文件真实或型号对应正确。必须人工/工具核验官方来源与报告陈述的一致性。

## A：`phase=sensors`

- `requirements`：非空数组，`id, description, acceptance`。
- `sensors` 和 `other_peripherals`：数组。每项 `id, function_ids, category, mpn, quantity, interface, voltage, signals, source_ids`。每条记录为独立器件实例，quantity=1；多只相同器件分配独立 ID，避免遗漏专用信号。signals 是对象数组，每项 `name, direction, sharing`，共享线 sharing 使用相同总线信号标识，独占片选/中断为 null；相同型号多个实例使用不同外设 ID。没有传感器时 sensors 可为空，报告解释原因；功能关联指向 requirements ID。
- `allow_module` 默认 false；仅用户明确要求允许模组时设置 true。
- 用户限定具体料号时填 `target_mpn`，只限定系列时填 `target_series`。没有限定则省略，不能把测试示例当作用户指定。外设信号 direction 按外设端填写 in、out、bidirectional。
- 备选、预算、环境与待用户补充条件写在报告与 blocking_items，不强行选定 MCU。

## B：`phase=pins`

- `candidates`：至少两个可比较的候选，或在 `single_candidate_reason` 中解释只剩一个合格候选；每项完整 `mpn, package, decision, reason, source_ids`。
- `mcu`：`ref, mpn, package, bare_chip, package_pin_count, required_blocks, source_ids`；bare_chip 默认 true。若为 false，只有需求中明确记录用户允许模组才能例外。
- mcu.source_ids 必须引用包含完整订购型号的厂商文字。package 使用将写入 BOM footprint 的精确封装。required_blocks 是必需电路块名称数组，至少 power、reset_boot。结合精确料号与需求决定时钟、存储、无线、原生 USB 和调试等，不能套用其他系列。
- 每个物理脚必须填写 `role`，按实际用途选 supply、ground、enable、strap、clock、memory、rf、usb_dp、usb_dm、debug、io、input_only、reserved、nc 或 dedicated。strap、memory、reserved 须填写 constraints。仅实际使用原生差分接口时用 usb_dp 和 usb_dm，外置 USB 转串口归入 debug 和 interfaces_protection。
- `pin_budget`：`required_gpio`、`available_gpio`、`reserved_gpio` 非负整数，`explanation` 说明共享总线/专线与基础电路排除后的计数依据。
- `pins`：所选封装所有物理脚的数组，`package_pin, pin_name, function, net, source_ids`，可附 gpio/限制；NC 用 net=null 且 function 解释。电源/地/EP 等也必须出现，不能只有已用 GPIO。
- `peripheral_links`：`peripheral_id, signal, package_pin, net`；覆盖 A 中每个传感器/外设的每条 signals，指向上述实际物理脚。信号不能共用的情况在报告解释，不能用总线共享掩盖冲突。

## C：`phase=circuit`

- `mcu_mpn`：必须与 B 已批准型号相同。
- `design_blocks`：非空数组，每项 `name, status, rationale, source_ids`。status 为 `required` 或 `not_applicable`，逐项覆盖 power、reset_boot、clock、memory、rf、debug、usb、sensors、interfaces_protection。每个 required 块列出非空 refs、nets 字符串数组，绑定该块实际器件和网络。power 覆盖所有供电与地网，reset_boot 覆盖所有使能和绑带网络，usb 覆盖原生差分对。MCU 脚名与 B 保持一致。报告给出设计计算与选值。
- `bom`：每一实际位号一行，`ref, mpn, value, ratings, footprint, lcsc, source_ids`。包括每一个 R/C/L、连接器/测试点及实际装配元件。ratings 为用途所需额定值对象。C 编号格式 `C` 加数字，必须匹配来源条目。单商品快照必须包含该 C 编号与完整 MPN。含多个编号时，两者须在同一行且该行只含一个不同的 C 编号。同一 C 编号只能对应一个型号，仍需人工核对定位及数值/封装/额定是否对应。默认只列装配元件，DNP 另列。
- `peripheral_components`：`peripheral_id, ref` 数组，将 A 中每个独立外设实例映射到 BOM 的实际位号，MPN 必须一致；独立外设不得共用位号，也不能占用 MCU 位号。
- `components`：每项 `ref, pin_count, pins, source_ids`；pins 列出该元件所有实际物理脚，`number, name, net`，NC 用 net=null。与 BOM 位号一一对应，包括 U1 每个 pad 和 EP。每条外设信号须对应唯一物理脚，默认按 name 精确匹配。多功能脚保留官方 name，并在对应 pin 对象填写 signal（例如 "name":"SDI/SDA","signal":"SDA"）。该脚的 net 必须与 B 的 peripheral_links 一致。跨网络的串联器件或电平转换暂不支持自动核验，列为阻塞项，保留实际网络。
- `nets`：每项 `name, endpoints`，endpoints 为 `{ref, pin}` 数组；与 components.pins 中每个非 NC 脚严格双向对应。单端网络说明在 `single_endpoint_reason`（如仅保留测试节点）；无说明的悬空网络不能批准。
- `intentional_changes`：如需更改 B 的引脚或芯片，不能在此偷偷改动；回退 B 重做审核，而不是靠此字段获得豁免。

### 分区与电源域

- 将真实位号、网络列入对应 required 块，供分区绘图使用。已联网的 clock、memory、rf、debug 脚要有实际外部端点，并列入相应功能块。不要用大小写差异区分网名。BOM 的 ratings 可用 voltage、tolerance、power、dielectric 字段，含单位，用于图中参数标注。
- 当厂商证据和系统预算齐备时提供顶层 `power_domains` 数组。每条包含 net、min_mv、nominal_mv、max_mv、peak_ma、capacity_ma、bypass_refs、source_ids。电压以 mV 计，电流以 mA 计，均为正整数。逐一覆盖 MCU 的 supply 网络，标称电压在上下限内，峰值电流不超过供电能力。bypass_refs 为跨接该电源和 MCU 地网的两脚去耦电容位号数组（C 前缀）。每个域需引用厂商资料。资料不足时明确列出未验证项，禁止推测数字。

### 按器件组生成最小系统

优先使用 `assembly` 数组代替手写 `bom`、`components`、`nets` 三个字段，不得混写。其余字段仍须完整。每组提供 `mpn, value, ratings, footprint, lcsc, source_ids, instances`。相同料号与额定值只写一次。MCU 独立成组，唯一实例仅含已确认的 ref，省略 pin_names，程序直接复制 B 的全部脚名和网络。严禁重新分配 MCU 脚。

其他组另填 `pin_names`（物理脚号字符串到官方脚名的对象）。每个实例含 `ref`、`connections`（相同脚号到网名的对象，NC 显式填 null），可附 `signals`（物理脚号到已确认外设信号）。单端网络理由放在顶层 `single_endpoint_reasons`，键为网名。引擎在第三次审核前展开为标准 BOM、完整脚表与逐网端点，仍检查证据和所有必需块。明确写出电源输入、调试接口、复位、启动、存储、时钟等具体接法，依据目标器件决定适用性。

所有表必须使用核实后的实际型号、脚号和 C 编号。缺项留 blocking_items，先让用户看到缺口、补资料/改方案，再重新生成。三次审核分别覆盖 A、B、C 的版本；不是一次“一路继续”的总授权。
