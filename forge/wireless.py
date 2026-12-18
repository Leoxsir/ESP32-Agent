"""Optional ESP-IDF transport profiles. No credentials enter the project tree."""
from .runtime import resource_root

DUAL = {"esp32","esp32s3","esp32s31","esp32c2","esp32c3","esp32c5","esp32c6","esp32c61"}


def profiles(target):
    return ["serial"] + (["wifi"] if target in DUAL or target=="esp32s2" else []) + (
        ["ble"] if target in DUAL or target=="esp32h2" else [])


def source(name):
    return (resource_root()/"examples/wireless"/name).read_bytes()


def integrate(folder, config):
    mode=config["transport"]
    main=folder/"main"
    (main/"radio.h").write_bytes(source("radio.h"))
    (main/"transport.h").write_bytes(source(mode+".h"))
    code=(main/"main.c").read_text(encoding="utf-8")
    changes=[
        ('#include "board.h"', '#include "board.h"\n#include "radio.h"'),
        ('    printf("{', '    char json[WIDTH];\n    int written=snprintf(json,sizeof(json),"{'),
        ('\n    fflush(stdout);','\n    if (written>0 && written<sizeof(json)) { fputs(json,stdout); transmit(json); }\n    fflush(stdout);'),
        ('    emit("hello"', '    radio_start();\n    emit("hello"'),
        ('        ssize_t n=read', '        radio_poll();\n        ssize_t n=read'),
        ('                    command(line);','                    if (line[0]==\'!\') provision(line); else command(line);')]
    for old,new in changes:
        if code.count(old)!=1:
            raise ValueError("业务固件模板接口变化，请核对无线传输入口")
        code=code.replace(old,new)
    (main/"main.c").write_text(code,encoding="utf-8")
    deps="nvs_flash "
    defaults="CONFIG_ESPTOOLPY_FLASHSIZE_4MB=y\n"
    if mode=="wifi":
        deps+="esp_wifi esp_netif esp_event esp_https_server app_update esp_app_format mbedtls lwip"
        defaults+=("CONFIG_MBEDTLS_TLS_SERVER_AND_CLIENT=y\nCONFIG_ESP_HTTPS_SERVER_ENABLE=y\n"
                   "CONFIG_PARTITION_TABLE_TWO_OTA_LARGE=y\nCONFIG_BOOTLOADER_APP_ROLLBACK_ENABLE=y\n")
    else:
        deps+="bt"
        defaults+=("CONFIG_BT_ENABLED=y\nCONFIG_BT_NIMBLE_ENABLED=y\nCONFIG_BT_NIMBLE_MAX_CONNECTIONS=1\n"
                   "CONFIG_BT_NIMBLE_NVS_PERSIST=y\nCONFIG_FREERTOS_TIMER_TASK_STACK_DEPTH=4000\n")
    (folder/"sdkconfig.defaults").write_text(defaults)
    path=main/"CMakeLists.txt"
    path.write_text(path.read_text().replace("PRIV_REQUIRES ","PRIV_REQUIRES "+deps+" "))
    path=folder/"CMakeLists.txt"
    path.write_text(path.read_text().replace("forge_product","forge_"+mode))
