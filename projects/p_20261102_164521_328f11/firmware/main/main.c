/* MOCK 需求注释（未实现代码逻辑）：保留现有协议，增加一条注释说明当前采样节拍为 500ms。 */
/* ESP-IDF scaffold: console transport; no sensor/pin assignment is assumed.
 * Select UART/USB console for your actual board in menuconfig before building.
 * Boot logs can appear on the same channel; host rejects non-protocol lines.
 * This sample implements hello + telemetry, not command/ack processing.
 */
#include <inttypes.h>
#include <stdio.h>
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

void app_main(void) {
    uint32_t seq = 0;
    int64_t started = esp_timer_get_time();
    printf("{\"version\":1,\"type\":\"hello\",\"seq\":%" PRIu32 ",\"timestamp_ms\":0,\"payload\":{\"device\":\"esp32-demo\",\"sample_firmware\":true}}\n", seq++);
    for (;;) {
        vTaskDelay(pdMS_TO_TICKS(500));
        int64_t ms = (esp_timer_get_time() - started) / 1000;
        printf("{\"version\":1,\"type\":\"telemetry\",\"seq\":%" PRIu32 ",\"timestamp_ms\":%" PRId64 ",\"payload\":{\"uptime_ms\":%" PRId64 "}}\n", seq++, ms, ms);
        fflush(stdout);
    }
}
