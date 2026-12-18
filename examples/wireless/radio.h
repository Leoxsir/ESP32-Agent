// Included by the acquisition application after its channel table.
#include "nvs_flash.h"
#include "esp_system.h"
#include "freertos/queue.h"

#define DEPTH 24
#define WIDTH 384
static QueueHandle_t downlink;
static SemaphoreHandle_t frames_lock;
static char ring[DEPTH][WIDTH];
static uint32_t total;
static void command(const char *line);

static void transmit(const char *frame)
{
    if (!frames_lock || strlen(frame)>=WIDTH) return;
    xSemaphoreTake(frames_lock,portMAX_DELAY);
    strcpy(ring[total++ % DEPTH],frame);
    xSemaphoreGive(frames_lock);
}

static bool next_frame(uint32_t *cursor, char *out)
{
    xSemaphoreTake(frames_lock,portMAX_DELAY);
    if (total-*cursor>DEPTH) *cursor=total-DEPTH;
    bool found=*cursor!=total;
    if (found) strcpy(out,ring[(*cursor)++ % DEPTH]);
    xSemaphoreGive(frames_lock);
    return found;
}

static bool enqueue(const char *line)
{
    if (!downlink || line[0]!='{' || strlen(line)>=224) return false;
    char item[224]={0};
    strcpy(item,line);
    return xQueueSend(downlink,item,0)==pdTRUE;
}

static void check_deadline(void);
static void radio_poll(void)
{
    check_deadline();
    char msg[224];
    if (downlink && xQueueReceive(downlink,msg,0)==pdTRUE) command(msg);
}

#include "transport.h"

static void radio_start(void)
{
    frames_lock=xSemaphoreCreateMutex();
    downlink=xQueueCreate(4,224);
    if (frames_lock && downlink && nvs_flash_init()==ESP_OK) transport_start();
    else puts("RADIO INIT FAILED");
}
