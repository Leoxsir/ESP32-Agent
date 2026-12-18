#include "esp_wifi.h"
#include "esp_event.h"
#include "esp_https_server.h"
#include "esp_ota_ops.h"
#include "esp_app_desc.h"
#include "esp_netif.h"
#include "lwip/sockets.h"
#include "psa/crypto.h"
#include "nvs.h"

typedef struct {
    char name[33],pass[64],ca[768],cert[768],key[384];
} identity_t;
static identity_t keys,staged;
static size_t received;
static bool provisioning;
static volatile bool net_up;
static bool server_up;
static httpd_handle_t server;
static uint32_t cursor;
static TaskHandle_t network;
static volatile bool verifying;
static int64_t deadline;

static esp_err_t frames(httpd_req_t *req)
{
    char line[WIDTH];
    httpd_resp_set_type(req,"application/x-ndjson");
    httpd_resp_set_hdr(req,"Cache-Control","no-store");
    for (int i=0;i<DEPTH && next_frame(&cursor,line);++i)
        if (httpd_resp_sendstr_chunk(req,line)!=ESP_OK) return ESP_FAIL;
    return httpd_resp_sendstr_chunk(req,NULL);
}

static esp_err_t control(httpd_req_t *req)
{
    char line[224]={0};
    if (!req->content_len || req->content_len>=sizeof(line))
        return httpd_resp_send_err(req,HTTPD_400_BAD_REQUEST,"size");
    size_t n=0;
    while (n<req->content_len) {
        int got=httpd_req_recv(req,line+n,req->content_len-n);
        if (got<=0) return ESP_FAIL;
        n+=got;
    }
    if (memchr(line,0,n) || !enqueue(line)) return httpd_resp_send_err(req,HTTPD_400_BAD_REQUEST,"command");
    return httpd_resp_sendstr(req,"ok");
}

static esp_err_t confirm_image(httpd_req_t *req)
{
    char plan[32];
    if (!verifying || httpd_req_get_hdr_value_str(req,"X-Plan",plan,sizeof(plan))!=ESP_OK ||
        strcmp(plan,PRODUCT_ID) || esp_ota_mark_app_valid_cancel_rollback()!=ESP_OK)
        return httpd_resp_send_err(req,HTTPD_400_BAD_REQUEST,"not pending");
    verifying=false;
    return httpd_resp_sendstr(req,"ok");
}

static esp_err_t update(httpd_req_t *req)
{
    const esp_partition_t *dest=esp_ota_get_next_update_partition(NULL);
    char expected[65],hex[65];
    if (verifying || !dest || req->content_len<1024 || req->content_len>dest->size ||
        httpd_req_get_hdr_value_str(req,"X-SHA256",expected,sizeof(expected))!=ESP_OK || strlen(expected)!=64)
        return httpd_resp_send_err(req,HTTPD_400_BAD_REQUEST,"image");
    esp_ota_handle_t handle;
    if (esp_ota_begin(dest,req->content_len,&handle)!=ESP_OK) return ESP_FAIL;
    psa_hash_operation_t op=PSA_HASH_OPERATION_INIT;
    uint8_t buf[1024],digest[32];
    size_t left=req->content_len,n=0;
    bool ok=psa_hash_setup(&op,PSA_ALG_SHA_256)==PSA_SUCCESS;
    while (ok && left) {
        int got=httpd_req_recv(req,(char *)buf,left>sizeof(buf)?sizeof(buf):left);
        if (got<=0) { ok=false; break; }
        ok=psa_hash_update(&op,buf,got)==PSA_SUCCESS && esp_ota_write(handle,buf,got)==ESP_OK;
        left-=got;
    }
    ok=ok && psa_hash_finish(&op,digest,sizeof(digest),&n)==PSA_SUCCESS && n==32;
    psa_hash_abort(&op);
    if (ok) {
        for (int i=0;i<32;i++) snprintf(hex+2*i,3,"%02x",digest[i]);
        ok=!strcmp(hex,expected);
    }
    if (!ok) {
        esp_ota_abort(handle);
        return httpd_resp_send_err(req,HTTPD_400_BAD_REQUEST,"transfer");
    }
    esp_app_desc_t app;
    if (esp_ota_end(handle)!=ESP_OK || esp_ota_get_partition_description(dest,&app)!=ESP_OK ||
        strncmp(app.project_name,"forge_wifi",sizeof(app.project_name)) ||
        esp_ota_set_boot_partition(dest)!=ESP_OK)
        return httpd_resp_send_err(req,HTTPD_400_BAD_REQUEST,"firmware");
    httpd_resp_sendstr(req,"reboot");
    vTaskDelay(pdMS_TO_TICKS(750));
    esp_restart();
    return ESP_OK;
}

static void serve_wifi(void)
{
    httpd_ssl_config_t cfg=HTTPD_SSL_CONFIG_DEFAULT();
    cfg.httpd.stack_size=12288;
    cfg.httpd.max_open_sockets=2;
    cfg.httpd.lru_purge_enable=true;
    cfg.servercert=(const uint8_t*)keys.cert; cfg.servercert_len=strlen(keys.cert)+1;
    cfg.prvtkey_pem=(const uint8_t*)keys.key; cfg.prvtkey_len=strlen(keys.key)+1;
    cfg.cacert_pem=(const uint8_t*)keys.ca; cfg.cacert_len=strlen(keys.ca)+1;
#ifdef CONFIG_ESP_TLS_SERVER_MIN_AUTH_MODE_OPTIONAL
    cfg.client_cert_authmode_optional=false;
#endif
    if (httpd_ssl_start(&server,&cfg)!=ESP_OK) return;
    const httpd_uri_t handlers[]={
        {.uri="/frames",.method=HTTP_GET,.handler=frames},
        {.uri="/command",.method=HTTP_POST,.handler=control},
        {.uri="/ota",.method=HTTP_POST,.handler=update},
        {.uri="/confirm",.method=HTTP_POST,.handler=confirm_image}
    };
    for(int i=0;i<4;i++) httpd_register_uri_handler(server,&handlers[i]);
    server_up=true;
}

static void wifi_events(void *arg,esp_event_base_t base,int32_t id,void *data)
{
    if(base==IP_EVENT && id==IP_EVENT_STA_GOT_IP) {
        ip_event_got_ip_t *e=data;
        printf("FORGE address " IPSTR "\n",IP2STR(&e->ip_info.ip));
        net_up=true;
    }
    if(base==WIFI_EVENT && id==WIFI_EVENT_STA_DISCONNECTED) net_up=false;
}

static void wifi_worker(void *arg)
{
    const struct sockaddr_in dst={.sin_family=AF_INET,.sin_port=htons(39818),.sin_addr.s_addr=INADDR_BROADCAST};
    for (;;) {

        if (!net_up) esp_wifi_connect();
        else {
            if (!server_up) serve_wifi();
            int fd=socket(AF_INET,SOCK_DGRAM,IPPROTO_UDP);
            if (fd>=0) {
                int yes=1;
                setsockopt(fd,SOL_SOCKET,SO_BROADCAST,&yes,sizeof(yes));
                const char *msg="FORGE1 " PRODUCT_ID;
                sendto(fd,msg,strlen(msg),0,(const struct sockaddr *)&dst,sizeof(dst));
                close(fd);
            }
        }
        vTaskDelay(pdMS_TO_TICKS(5000));
    }
}

static void check_deadline(void)
{
    if (verifying && esp_timer_get_time()>deadline) esp_ota_mark_app_invalid_rollback_and_reboot();
}

static void transport_start(void)
{
    esp_ota_img_states_t state;
    verifying=esp_ota_get_state_partition(esp_ota_get_running_partition(),&state)==ESP_OK &&
              state==ESP_OTA_IMG_PENDING_VERIFY;
    deadline=esp_timer_get_time()+180000000;
    puts("FORGE_WIFI_IMAGE_" PRODUCT_ID);
    nvs_handle_t h;
    size_t size=sizeof(keys);
    if (nvs_open("forge",NVS_READONLY,&h)!=ESP_OK) return;
    esp_err_t rc=nvs_get_blob(h,"identity",&keys,&size);
    nvs_close(h);
    if (rc!=ESP_OK || size!=sizeof(keys) || esp_netif_init()!=ESP_OK ||
        esp_event_loop_create_default()!=ESP_OK || !esp_netif_create_default_wifi_sta()) return;
    wifi_init_config_t init=WIFI_INIT_CONFIG_DEFAULT();
    wifi_config_t wifi={0};
    memcpy(wifi.sta.ssid,keys.name,32);
    memcpy(wifi.sta.password,keys.pass,64);
    wifi.sta.threshold.authmode=WIFI_AUTH_WPA2_PSK;
    if (esp_wifi_init(&init)!=ESP_OK || esp_wifi_set_storage(WIFI_STORAGE_RAM)!=ESP_OK ||
        esp_event_handler_register(IP_EVENT,IP_EVENT_STA_GOT_IP,wifi_events,NULL)!=ESP_OK ||
        esp_event_handler_register(WIFI_EVENT,WIFI_EVENT_STA_DISCONNECTED,wifi_events,NULL)!=ESP_OK ||
        esp_wifi_set_mode(WIFI_MODE_STA)!=ESP_OK || esp_wifi_set_config(WIFI_IF_STA,&wifi)!=ESP_OK ||
        esp_wifi_start()!=ESP_OK) return;
    xTaskCreate(wifi_worker,"forge_wifi",6144,NULL,3,&network);
}

// USB console only. Never dispatch provisioning over the wireless command queue.
static void provision(const char *line)
{
    if (!strcmp(line,"!BEGIN " PRODUCT_ID)) {
        memset(&staged,0,sizeof(staged));
        received=0; provisioning=true;
        puts("!READY"); fflush(stdout); return;
    }
    if (!provisioning) return;
    if (!strncmp(line,"!DATA ",6)) {
        const char *p=line+6;
        while (*p) {
            unsigned byte;
            if (!p[1] || received>=sizeof(staged) || sscanf(p,"%2x",&byte)!=1) {provisioning=false;return;}
            ((uint8_t*)&staged)[received++]=byte;p+=2;
        }
        printf("!NEXT %u\n",(unsigned)received); fflush(stdout);return;
    }
    if (strncmp(line,"!COMMIT ",8) || received!=sizeof(staged)) return;
    provisioning=false;
    uint8_t digest[32]; size_t n=0; char hex[65];
    if (psa_crypto_init()!=PSA_SUCCESS ||
        psa_hash_compute(PSA_ALG_SHA_256,(const uint8_t*)&staged,sizeof(staged),digest,32,&n)!=PSA_SUCCESS) return;
    for(int i=0;i<32;i++) snprintf(hex+2*i,3,"%02x",digest[i]);
    if (strcmp(hex,line+8) || staged.name[32] || staged.pass[63] ||
        staged.ca[767] || staged.cert[767] || staged.key[383]) return;
    nvs_handle_t h;
    if(nvs_open("forge",NVS_READWRITE,&h)!=ESP_OK) return;
    bool ok=nvs_set_blob(h,"identity",&staged,sizeof(staged))==ESP_OK && nvs_commit(h)==ESP_OK;
    nvs_close(h);
    if (ok) { puts("!SAVED"); fflush(stdout); vTaskDelay(pdMS_TO_TICKS(400));esp_restart(); }
}
