# 多设备运维

解压工作台「归档源码与上位机」生成的 product.zip。在同一台电脑、同一用户下选一个最新工程作为管理目录，使用 Python 3.10+。工具独立运行，桌面程序不必保持打开。每块板只登记一种连接。先停止其他占用串口、BLE 或读取 /frames 的网关。

## 建档和监控

按实际接入方式选用命令，将名称、端口、地址、配对目录和配置路径替换为自己的值。省略 --product 使用当前工程的 product.json。串口安装 pyserial，BLE 安装 bleak。Wi-Fi 和 BLE 先按无线工程内的 WIRELESS.md 完成首次烧录和配对。每块 Wi-Fi 板使用独立证书目录和固定 IPv4 地址。BLE 使用本机系统所见地址或 UUID。串口和 BLE 标识可能变化，重新接线后核对实物。开启串口可能复位。

```sh
python3 fleet.py add bench --port PORT --label v1
python3 fleet.py add room --ble DEVICE_UUID --product BLE_DIR/product.json
python3 fleet.py add north --host BOARD_IP --identity KEYDIR --product WIFI_DIR/product.json --label v1
python3 fleet.py monitor
```

monitor 自动打开仅本机可访问的临时网页。按 Ctrl+C 退出，再登记或升级。不要分享带随机路径的网址。设备名、配置和证书路径存在用户主目录 .forge-fleet/fleet.sqlite，私钥留在原配对目录。勿同步数据库及其附属文件，维护记录不要填写秘密。每次启动重新判断在线状态。设备无有效数据超过 75 秒或采集间隔加 6 秒未续报时提示异常。报警仅写入本机事件，页面列出最近 150 条。按电脑接收时间保留约 30 天读数，启动和每小时清理。趋势仅显示当前配置，可选温湿度、ADC 和电平。长期高频运行请监控磁盘空间。

## Wi-Fi 分批升级

仅用于已装配套双 OTA 分区和回滚支持的 Wi-Fi 板卡。先备份，确认供电、接线、分区、Flash 容量和可信构建来源，备好 USB 救援。使用新工程编译的应用镜像，禁止使用合并镜像。先用单块测试板验证。下面命令默认仅本地预检。

```sh
python3 fleet.py rollout north south --product NEW/product.json --image NEW/build/forge_wifi.bin --label v2 --batch-size 1
```

确认清单和 SHA-256 后在命令末尾加 --apply。每批输入 UPDATE，逐台执行。升级前旧版、重启后新版均须响应随机序号并通过全部通道检查。核对读数后及时输入 CONFIRM，超时或任一步失败都会停止。已确认设备保持新版。标签由操作者指定，配置 ID 用于匹配方案，摘要用于核对上传文件，这些检查无法证明镜像来源或传感器精度。相同 ID、通道表变化、目标不同、待复核或非 Wi-Fi 均拒绝。

上传前持久化待复核状态。程序中断或应答丢失时不会自动重发。未确认的新固件按板端逻辑在启动约 180 秒后尝试回滚。等待窗口结束，现场检查启动日志、实际分区和版本，必要时按备份经 USB 恢复。确认稳定启动后执行下列其一，输入 VERIFIED 后还需对应版本通过全通道采样才能解除待复核。选择 new 还要求板端本次运行至少 200 秒。此命令仅校正本地记录，不执行烧写、确认或回滚。

```sh
python3 fleet.py recover north old
python3 fleet.py recover north new
```

以上流程通过模拟测试，仍需实板验证连接、并发、断电、重启和回滚。
