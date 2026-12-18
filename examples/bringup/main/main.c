// Read-only board bring-up over the ESP-IDF default console, without GPIO assumptions.
#include <inttypes.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>
#include "sdkconfig.h"
#include "esp_chip_info.h"
#include "esp_flash.h"
#include "esp_system.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

#ifdef FORGE_PLAN
#include "probes.h"
#define PLAN_FIELD ",\"plan\":\"" FORGE_PLAN "\""
#else
#define PLAN_FIELD ""
#endif

static uint32_t seq;

static void emit(const char *type, uint32_t reply)
{
    esp_chip_info_t chip;
    esp_chip_info(&chip);
    uint32_t bytes = 0;
    esp_err_t rc = esp_flash_get_size(NULL, &bytes);
    int64_t ms = esp_timer_get_time() / 1000;
    printf("{\"version\":1,\"type\":\"%s\",\"seq\":%" PRIu32 ",\"timestamp_ms\":%" PRId64
           ",\"payload\":{\"app\":\"forge_bringup\"" PLAN_FIELD ",\"target\":\"%s\",\"reply_to\":%" PRIu32
           ",\"uptime_ms\":%" PRId64 ",\"cores\":%u,\"heap_bytes\":%" PRIu32
           ",\"flash_bytes\":%" PRIu32 ",\"reset\":%d}}\n",
           type, seq++, ms, CONFIG_IDF_TARGET, reply, ms, (unsigned)chip.cores,
           esp_get_free_heap_size(), rc == ESP_OK ? bytes : 0, (int)esp_reset_reason());
    fflush(stdout);
}

void app_main(void)
{
    // Exact compact command written by the workbench. Reject overlong lines.
    static const char prefix[] = "{\"version\":1,\"type\":\"command\",\"seq\":";
    static const char suffix[] = ",\"timestamp_ms\":0,\"payload\":{\"op\":\"selftest\"}}";
    char line[160], buf[64];
    size_t used = 0;
    int64_t next = 0;
    emit("hello", 0);
    for (;;) {
        ssize_t count = read(STDIN_FILENO, buf, sizeof(buf));
        for (ssize_t i = 0; i < count; i++) {
            char ch = buf[i];
            if (ch != '\n' && ch != '\r') {
                if (used < sizeof(line)) line[used++] = ch;
                continue;
            }
            if (used < sizeof(line) && used > sizeof(prefix) - 1 &&
                    !memcmp(line, prefix, sizeof(prefix) - 1)) {
                line[used] = 0;
                const char *p = line + sizeof(prefix) - 1;
                uint32_t id = 0;
                while (*p >= '0' && *p <= '9' && id < 100000000)
                    id = id * 10 + (*p++ - '0');
                if (id && !strcmp(p, suffix)) emit("ack", id);
            }
#ifdef FORGE_PLAN
            if (used < sizeof(line) && !memchr(line, 0, used)) {
                line[used] = 0;
                probe_command(line);
            }
#endif
            used = 0;
        }
        int64_t now = esp_timer_get_time();
        if (now >= next) {
            emit("telemetry", 0);
            next = now + 1000000;
        }
        vTaskDelay(pdMS_TO_TICKS(10) + 1);
    }
}
