# 环境温湿度采集器 · USB-C 方案与第二次审核 B1

## A2 功能基线

沿用 [A1 的 R1–R4 和测量目标](environment-review.md)，采集器采用一颗 Bosch BME280，I²C 地址 0x76，每 500 ms 上报一次温湿度。根据对推荐方案的肯定答复，采用 USB-C 单线供电和通信。A1 中的外接 3.3 V 电源和外置串口适配器方案到此结束。室内 10–40 °C、20–80 %RH 和整机 ±1 °C、±5 %RH 仍为设计目标，未实测。成本、外形没有指定上限。

USB-C 接口作为 USB 2.0 设备端使用。VBUS 经保护和稳压后给 MCU 和 BME280 提供 3.3 V，数据线连接片上 USB Serial/JTAG。保留 JSONL v1、hello 和 telemetry。上位机可以保留 115200 设置，USB 虚拟串口的传输速度由 USB 链路决定。UART0 只留作恢复测试点。首版不开无线，无外部 32 kHz 晶体、显示或存储卡。

## B1 候选与引脚

| 候选 | 资源与封装 | 取舍 |
| --- | --- | --- |
| ESP32-C3FH4X | QFN32 5 × 5 mm，封装内 4 MB Flash，无 PSRAM，单核 RISC-V，最高 160 MHz，400 KB SRAM 含缓存占用 | 推荐。单个 I²C 传感器和 USB 控制台仅需四条信号，现有联调程序能编译。正式驱动加入后复测 RAM 和栈余量 |
| ESP32-S3FN8 | QFN56 7 × 7 mm，封装内 8 MB Flash，无 PSRAM，双核 LX7 | 备选。若增加复杂处理或需要更多接口可重新评估，当前不需要额外面积和管脚 |

[全封装引脚表](environment-pins.csv)包括 32 个外围焊盘和 33 号接地裸露焊盘。表中 C 加数字表示 ESP32-C3 数据手册的 PDF 页码。物理脚号与 GPIO 编号分列，EDA 库引脚仍需按实际符号核对。

| 信号 | 物理脚 | GPIO | 约束 |
| --- | --- | --- | --- |
| BME280 SDA / SCL | 4 / 5 | 0 / 1 | 使用 GPIO 矩阵，两个信号分别上拉至 3.3 V。CSB 接 VDDIO，SDO 接地 |
| USB D− / D+ | 25 / 26 | 18 / 19 | 默认极性，保留芯片侧串阻位置，固件不得复用 |
| UART0 RX / TX | 27 / 28 | 20 / 21 | 仅作恢复测试点，需公共地 |
| 启动绑带 | 6 / 14 / 15 | 2 / 8 / 9 | GPIO2 建议上拉。正常启动 GPIO9 高，联合下载时 GPIO8 高且 GPIO9 低，再复位 |

GPIO 预算从订购型号的 16 个 GPIO 开始，扣除 Flash 供电 GPIO11 和三个绑带脚，剩 12 个。其中 I²C 与 USB 共 4 个，UART0 留 2 个，JTAG 复用脚留 4 个，GPIO3 和 GPIO10 留 2 个。封装第 19–24 脚未键合，全部 NC。禁止套用通用 C3 的 SPI 引脚表。

### 下一次电路审查的输入

- 3.3 V 稳压级按乐鑫建议至少具备 500 mA 输出能力。USB 端实际取电额度、插入浪涌、压降、稳压器温升和纹波需另算。核对 CC1、CC2 各自的受电端下拉、ESD 和插头翻转。供电能力不能由连接器外形推定。
- 40 MHz 主晶体、CHIP_EN 延时与按键、VDD_SPI 独立去耦、模拟电源滤波、RF 端处理及传感器热隔离待定。深睡和轻睡期间原生 USB 控制器不可用，首轮联调保持唤醒。
- C3FH4X 按手册 v1.1 芯片修订检查，采购时核实实物。参考 CPU-863 避免未对齐访问，当前采集不使用 ADC DMA 或 RMT。S3 备选需按实物修订另核 USBOTG-4289，区分 USB OTG 和 USB Serial/JTAG。
- [C3 目录](https://www.lcsc.com/product-detail/C39731285.html)与 [S3 目录](https://www.lcsc.com/product-detail/C2913196.html)仅供询价，未确认库存、符号及封装。B1 不授权绘图、下单或烧录。

### 核验来源

- [ESP32-C3 v2.5](https://documentation.espressif.com/esp32-c3_datasheet_en.pdf) 第 3–4、12、15–17、24–26、31 页，[原理图指南](https://docs.espressif.com/projects/esp-hardware-design-guidelines/en/latest/esp32c3/schematic-checklist.html)，[芯片勘误](https://docs.espressif.com/projects/esp-chip-errata/en/latest/esp32c3/02-errata-summary/index.html)，[USB 控制台](https://docs.espressif.com/projects/esp-idf/en/stable/esp32c3/api-guides/usb-serial-jtag-console.html)。
- [ESP32-S3 v2.2](https://documentation.espressif.com/esp32-s3_datasheet_en.pdf) 第 1、13 页，[原理图指南](https://docs.espressif.com/projects/esp-hardware-design-guidelines/en/latest/esp32s3/schematic-checklist.html)，[芯片勘误](https://docs.espressif.com/projects/esp-chip-errata/en/latest/esp32s3/02-errata-summary/index.html)。
- [Bosch BME280](https://www.bosch-sensortec.com/media/boschsensortec/downloads/datasheets/bst-bme280-ds002.pdf) 第 2、9、12、32–33 页。
