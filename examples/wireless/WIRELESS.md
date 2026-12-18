# 无线采集网关

查看 product.json 的 transport。每个固件只启用一种无线方式，同时保留 USB 控制台。网关运行在电脑上，板卡断开 USB 后仍需独立供电。以下命令从解压后的工程目录执行，使用 Python 3.10 或更高版本。端口、路径和地址均为占位符。

无线配置针对至少 4 MB Flash。请确认具体封装的 Flash、射频电路、天线、供电和 GPIO 兼容性。首次切换版本前备份完整 Flash，使用 USB 烧录整套镜像。Wi-Fi 版使用双 OTA 分区，切换分区方案可能覆盖旧数据。无线代码仍需实板验证。

## Wi-Fi

1. 安装依赖，关闭占用板卡串口的程序。用可信 USB 线配网，密码在本机终端隐藏输入。选择工程外、不会同步或提交的新目录作为 KEYDIR，每块板卡单独使用一个目录。

```sh
python3 -m pip install pyserial cryptography
python3 gateway.py setup --port PORT --identity KEYDIR
python3 gateway.py discover
python3 gateway.py monitor --host BOARD_IP --identity KEYDIR
```

2. 配网支持 WPA2 及以上个人网络，密码 8–63 字节。setup 在本地生成独立 CA 和客户端、设备证书，经 USB 下发设备配置并重启。再次配网会替换旧凭据。电脑保留客户端私钥，请保护 KEYDIR。设备侧使用普通 NVS，未自动开启 Flash 加密。证书有效期两年，到期前需重新配网。请勿公开串口记录、私钥、配网数据或 Flash 备份。
3. discover 只在本地监听 12 秒 UDP 39818 端口的匹配配置广播。广播包含配置标识，无读数或密码。发现结果不能证明设备身份。广播受限时可查看串口的 FORGE address 行。指定实际 IPv4 地址后，网关使用 HTTPS 443 双向证书验证连接。
4. 在自动打开的本机页面点「连接无线网关」。也可手动打开终端显示的本机链接，勿分享该链接。仅一个网关、一个监控页面读取同一设备。连接中断后重新连接，不重放控制命令。设备端最近 24 帧和网关端 256 帧均为易失缓冲，高负载可能丢帧。退出使用 Ctrl+C。

### Wi-Fi OTA

仅支持从已经 USB 烧录 Wi-Fi 双分区固件的设备升级到相同芯片、分区与板卡的新版 Wi-Fi 应用。确认电源稳定并准备 USB 恢复方案。先停止旧网关。使用新固件配套工程的 gateway.py 和原来的 KEYDIR。只接受可信来源的 forge_wifi.bin，禁止选择整包或引导程序。

```sh
python3 gateway.py ota --host BOARD_IP --identity KEYDIR --image build/forge_wifi.bin
python3 gateway.py monitor --host BOARD_IP --identity KEYDIR
```

上传前核对摘要并输入 UPDATE。设备在备用分区写入，核对 SHA-256、镜像和应用名后重启。新程序启动后立即检查多通道数据、无线连接和错误提示。通过后在另一个终端执行以下命令，须在启动后 180 秒内完成。

```sh
python3 gateway.py confirm --host BOARD_IP --identity KEYDIR
```

超时会尝试回滚到上一个有效应用。若应用卡死可重启触发引导程序的回滚检查。无可回滚版本、网络或分区异常时需 USB 恢复。传输校验和双向 TLS 不提供发布者固件签名、Secure Boot 或硬件防降级保证。

## BLE

```sh
python3 -m pip install bleak
python3 gateway.py monitor
```

首次通过串口查看 FORGE BLE PIN，在系统蓝牙配对提示中输入该次动态码。请使用不保存配对码的本地串口终端。允许应用访问蓝牙，设备名称为 Forge- 加配置 ID。只保留一块相同配置的设备在配对范围内。网关只选择匹配服务与名称的设备。系统未弹出配对提示时可先使用系统蓝牙设置进行配对。BLE 模式不提供 Wi-Fi OTA。

## 可选 MQTT 转发

```sh
python3 -m pip install "paho-mqtt>=2,<3"
```

在 monitor 命令末尾追加 `--mqtt BROKER_HOST --mqtt-user USER`，如需私有 CA 再追加 `--mqtt-ca CA_FILE`。使用 TLS 8883，密码交互输入。仅将匹配配置的遥测和错误 JSON 转发到 forge/配置ID/telemetry 与 forge/配置ID/error，QoS 1，不保留消息。未指定 broker 不转发。该功能依赖电脑网关运行，不订阅远程命令。请确保有权向所选服务器发送读数。
