"""Generate a standalone, deterministic acquisition application from an approved plan."""
import hashlib
import json
from .runtime import resource_root
from . import wireless

MODES = {2:"按键电平",3:"ADC 原始码",7:"温湿度与 CRC"}


def configure(spec, options):
    if not isinstance(options,dict):
        raise ValueError("请先选择采集通道")
    period, selected = options.get("period"), options.get("channels")
    if type(period) is not int or not 1000 <= period <= 60000:
        raise ValueError("轮间等待须为 1000–60000 毫秒的整数")
    if not isinstance(selected,list) or not 1 <= len(selected) <= 16:
        raise ValueError("请选择 1–16 个可采集通道")
    channels, used, addresses = {}, {}, set()
    for choice in selected:
        slot = choice.get("slot") if isinstance(choice,dict) else None
        if type(slot) is not int or not 0 <= slot < len(spec["rows"]) or slot in channels:
            raise ValueError("通道缺失或重复")
        row = spec["rows"][slot]
        mode, pins, address = row["mode"],row["gpios"],choice.get("address")
        if mode not in MODES:
            raise ValueError("此器件尚无持续采集驱动")
        if mode==7:
            if type(address) is not int or address not in (68,69):
                raise ValueError("请按实际接线指定 SHT3x 的 0x44 或 0x45 地址")
            if (*pins,address) in addresses:
                raise ValueError("同一总线的器件地址重复")
            addresses.add((*pins,address))
        elif address is not None:
            raise ValueError("非 I²C 通道不应配置地址")
        for pin in pins:
            if pin in used and (mode!=7 or used[pin]!=pins):
                raise ValueError("采集通道 GPIO 复用冲突")
            used[pin] = pins
        channels[slot]=dict(slot=slot,mode=mode,gpios=pins,address=address,ref=row["ref"],mpn=row["mpn"])
    config=dict(target=spec["target"],design=spec["token"],revision=spec["revision"],run=spec["run"],
                period=period,channels=[channels[i] for i in sorted(channels)],
                excluded=[r["ref"] for r in spec["rows"] if r["slot"] not in channels])
    transport=options.get("transport","serial")
    if transport not in wireless.profiles(spec["target"]):
        raise ValueError("该芯片不支持所选的内置无线模式")
    if transport!="serial":
        if options.get("flash4") is not True:
            raise ValueError("无线版本需要确认实物 Flash 至少 4 MB，首次下载会改变分区")
        config["transport"]=transport
    digest=hashlib.sha256(json.dumps(config,sort_keys=True).encode())
    for name in ("inputs.h","main.c"):
        digest.update((resource_root()/"examples/product"/name).read_bytes())
    if transport!="serial":
        for name in ("radio.h",transport+".h"):
            digest.update(wireless.source(name))
    config["id"]=digest.hexdigest()[:20]
    return config


def dashboard(config):
    template=(resource_root()/"examples/product/dashboard.html").read_text(encoding="utf-8")
    # Include only display and wire protocol fields. Treat all design labels as data.
    view={key:config[key] for key in ("id","target","period","channels")}
    view["transport"]=config.get("transport","serial")
    payload=json.dumps(view,ensure_ascii=True,separators=(",",":")).replace("<","\\u003c")
    return template.replace("__FORGE_CONFIG__",payload)


def generate(folder,config):
    base=resource_root()
    main=folder/"main"
    main.mkdir(parents=True,exist_ok=True)
    for name in ("inputs.h","main.c"):
        (main/name).write_bytes((base/"examples/product"/name).read_bytes())
    slots=",".join(str(row["slot"]) for row in config["channels"])
    rows=[]
    for row in config["channels"]:
        a,*rest=row["gpios"]
        rows.append("    {%d,%d,%d,%d},"%(row["mode"],a,rest[0] if rest else -1,row["address"] or 0))
    board=('#define PRODUCT_ID "'+config["id"]+'"\n#define DEFAULT_MS '+str(config["period"])+
           '\n#define CHANNELS '+str(len(rows))+'\nstatic const int slots[] = {'+slots+'};\n'
           'static const probe_t inputs[] = {\n'+'\n'.join(rows)+'\n};\n')
    (main/"board.h").write_text(board,encoding="utf-8")
    (main/"CMakeLists.txt").write_text('idf_component_register(SRCS "main.c" INCLUDE_DIRS "." '
        'PRIV_REQUIRES esp_hw_support esp_timer esp_driver_gpio esp_driver_i2c esp_adc)\n')
    (folder/"CMakeLists.txt").write_text('cmake_minimum_required(VERSION 3.22)\n'
        'include($ENV{IDF_PATH}/tools/cmake/project.cmake)\nidf_build_set_property(MINIMAL_BUILD ON)\n'
        'project(forge_product)\n')
    if "transport" in config:
        wireless.integrate(folder,config)
        (folder/"WIRELESS.md").write_bytes(wireless.source("WIRELESS.md"))
    (folder/"gateway.py").write_bytes(wireless.source("gateway.py"))
    for name in ("fleet.py","fleet.html","FLEET.md","factory.py","FACTORY.md"):
        (folder/name).write_bytes((base/"examples/product"/name).read_bytes())
    (folder/"product.json").write_text(json.dumps(config,ensure_ascii=False,indent=2),encoding="utf-8")
    client=base/"examples/product/client.py"
    if not client.exists():
        client=base/"forge/product_client.py"
    (folder/"client.py").write_bytes(client.read_bytes())
    (folder/"dashboard.html").write_text(dashboard(config),encoding="utf-8")
    (folder/"README.md").write_text(
        "# 采集固件\n\n目标芯片 "+config["target"]+"，配置 "+config["id"]+"。通道见 product.json。\n\n"
        "批量烧录与生产测试请阅读 [FACTORY.md](FACTORY.md)。多设备管理请阅读 [FLEET.md](FLEET.md)。无线工程请先阅读 WIRELESS.md。\n\n"
        "在已激活的 ESP-IDF 环境中运行 `idf.py -D IDF_TARGET="+config["target"]+" build`。"
        "核对引脚、电源和实际板卡，备份数据后再烧录。上电自动采集。\n\n"
        "图形上位机可用桌面 Chrome 或 Edge 打开 dashboard.html。请先关闭其他串口监视器。"
        "点击连接串口并选择板卡，可查看实时曲线、设置报警阈值、临时调参和导出 CSV。"
        "模拟演示和导入回放均为只读。请在关闭前导出数据。\n\n"
        "安装 pyserial 并关闭其他串口程序。运行 `python client.py --port PORT` 获取一轮数据。"
        "替换 PORT 为实物端口，打开端口可能触发复位。追加 `--period 3000` 临时设置轮间等待，重启恢复默认值。"
        "控制台使用 115200 JSONL。命令须按 client.py 的紧凑字段顺序编码。\n",encoding="utf-8")
