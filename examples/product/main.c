// FreeRTOS acquisition loop and serial control for the selected board.
#include <stdio.h>
#include <string.h>
#include <inttypes.h>
#include <unistd.h>
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "freertos/semphr.h"
#include "esp_timer.h"
#include "esp_mac.h"
#include "sdkconfig.h"
#include "inputs.h"
#include "board.h"

static SemaphoreHandle_t guard;
static TaskHandle_t sampler;
static unsigned period = DEFAULT_MS;
static unsigned seq;
static unsigned pending;
static bool busy;

// Serialize each JSONL frame, including its sequence number, across both tasks.
static void emit(const char *type, unsigned reply, const char *fields)
{
    int64_t ms = esp_timer_get_time()/1000;
    printf("{\"version\":1,\"type\":\"%s\",\"seq\":%u,\"timestamp_ms\":%" PRId64
           ",\"payload\":{\"app\":\"forge_product\",\"target\":\"%s\",\"plan\":\"%s\","
           "\"uptime_ms\":%" PRId64 ",\"reply_to\":%u,\"period_ms\":%u,\"channels\":%u%s}}\n",
           type,seq++,ms,CONFIG_IDF_TARGET,PRODUCT_ID,ms,reply,period,(unsigned)CHANNELS,fields);
    fflush(stdout);
}

static void acquire(void *unused)
{
    unsigned failures[CHANNELS] = {0};
    for (;;) {
        xSemaphoreTake(guard,portMAX_DELAY);
        unsigned reply = pending;
        pending = 0;
        busy = true;
        xSemaphoreGive(guard);
        for (int i=0; i<CHANNELS; ++i) {
            const probe_t p = inputs[i];
            int value=0, humidity=0;
            esp_err_t rc = read_input(p,p.c,&value,&humidity);
            char fields[192];
            if (rc != ESP_OK) {
                snprintf(fields,sizeof(fields),",\"slot\":%d,\"rc\":%d,\"failures\":%u",
                         slots[i],(int)rc,++failures[i]);
            } else {
                int n=snprintf(fields,sizeof(fields),",\"slot\":%d,\"mode\":%d,\"recovered\":%s",
                               slots[i],p.mode,failures[i]?"true":"false");
                failures[i]=0;
                if (p.mode==7)
                    snprintf(fields+n,sizeof(fields)-n,",\"temperature_c\":%.2f,\"humidity_pct\":%.2f",
                             -45.0+175.0*value/65535.0,100.0*humidity/65535.0);
                else
                    snprintf(fields+n,sizeof(fields)-n,",\"%s\":%d",p.mode==2?"level":"adc_raw",value);
            }
            xSemaphoreTake(guard,portMAX_DELAY);
            emit(rc==ESP_OK?"telemetry":"error",reply,fields);
            xSemaphoreGive(guard);
        }
        xSemaphoreTake(guard,portMAX_DELAY);
        busy=false;
        unsigned delay=period;
        xSemaphoreGive(guard);
        ulTaskNotifyTake(pdTRUE,pdMS_TO_TICKS(delay));
    }
}

#define FRAME "{\"version\":1,\"type\":\"command\",\"seq\":%u,\"timestamp_ms\":0,\"payload\":{\"plan\":\"" PRODUCT_ID "\",\"op\":\""
static void command(const char *line)
{
    unsigned id=0,ms=0;
    char canonical[224];
    if (sscanf(line,"{\"version\":1,\"type\":\"command\",\"seq\":%9u",&id)!=1 || !id) return;
    snprintf(canonical,sizeof(canonical),FRAME "sample\"}}",id);
    bool sample=strcmp(line,canonical)==0;
    if (!sample) {
        if (sscanf(line,FRAME "set_period\",\"ms\":%5u}}",&id,&ms)!=2) return;
        snprintf(canonical,sizeof(canonical),FRAME "set_period\",\"ms\":%u}}",id,ms);
        if (strcmp(line,canonical)) return;
    }
    xSemaphoreTake(guard,portMAX_DELAY);
    if (!sample && (ms<1000 || ms>60000)) {
        emit("error",id,",\"reason\":\"period_range\"");
    } else if (sample && pending) {
        emit("error",id,",\"reason\":\"busy\"");
    } else {
        if (sample) pending=id;
        else period=ms;
        emit("ack",id,sample?",\"op\":\"sample\"":",\"op\":\"set_period\"");
        if (sample || !busy) xTaskNotifyGive(sampler);
    }
    xSemaphoreGive(guard);
}

void app_main(void)
{
    guard=xSemaphoreCreateMutex();
    if (!guard) return;
    emit("hello",0,"");
    if (xTaskCreate(acquire,"acquire",6144,NULL,4,&sampler)!=pdPASS) {
        emit("error",0,",\"reason\":\"task_create\"");
        return;
    }
    char line[224], chunk[64];
    size_t used=0;
    for (;;) {
        ssize_t n=read(STDIN_FILENO,chunk,sizeof(chunk));
        for (ssize_t i=0; i<n; ++i) {
            char ch=chunk[i];
            if (ch=='\n' || ch=='\r') {
                if (used && used<sizeof(line) && !memchr(line,0,used)) {
                    line[used]=0;
                    // Production identity is available on the wired console only.
                    if (used==25 && !memcmp(line,"!factory ",9) &&
                        strspn(line+9,"0123456789abcdef")==16) {
                        uint8_t mac[6];
                        if (esp_efuse_mac_get_default(mac)==ESP_OK) {
                            xSemaphoreTake(guard,portMAX_DELAY);
                            printf("FACTORY %s %s %s " MACSTR "\n",line+9,CONFIG_IDF_TARGET,PRODUCT_ID,MAC2STR(mac));
                            fflush(stdout);
                            xSemaphoreGive(guard);
                        }
                        continue;
                    }
                    command(line);
                }
                used=0;
            } else if (used<sizeof(line)) line[used++]=ch;
        }
        vTaskDelay(pdMS_TO_TICKS(10)+1);
    }
}
