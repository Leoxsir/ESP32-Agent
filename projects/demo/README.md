# 示例项目

- `contracts/protocol.json`：跨硬件、固件、上位机的通信基线。
- `hardware/design_spec.json`：需求草稿，无未经核验的引脚和采购料号。
- `firmware/`：ESP-IDF 工程骨架，仅 hello + uptime telemetry。未进行目标板编译与烧录；command/ack、传感器驱动、重连恢复待实现。
- `host/`：独立于界面的协议编解码与串口/回放命令行。未来 PySide6、Web 或 Electron 通过设备模型复用此层。
- `fixtures/serial.jsonl`：明确标注 simulated 的离线记录。
- `artifacts/<run_id>/`：每次运行独立的阶段产物，运行后生成。

```bash
python3 projects/demo/host/check_contract.py
python3 projects/demo/host/monitor.py
# 具备 ESP-IDF 环境且确认目标板后，在 firmware/ 执行 idf.py set-target esp32s3、menuconfig、build。
```
