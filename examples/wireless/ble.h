#include "esp_random.h"
#include "nimble/nimble_port.h"
#include "nimble/nimble_port_freertos.h"
#include "host/ble_hs.h"
#include "host/util/util.h"
#include "services/gap/ble_svc_gap.h"
#include "services/gatt/ble_svc_gatt.h"

void ble_store_config_init(void);
static uint8_t addr_type;
static uint32_t cursor;
static char cached[WIDTH],request[224];
static size_t used;
static const ble_uuid128_t service=BLE_UUID128_INIT(
    0xbf,0x21,0xdb,0xb8,0xc8,0x85,0x11,0xb1,0x8b,0x4f,0x55,0x7f,0x00,0x18,0x76,0xe1);
static const ble_uuid128_t channel=BLE_UUID128_INIT(
    0xbf,0x21,0xdb,0xb8,0xc8,0x85,0x11,0xb1,0x8b,0x4f,0x55,0x7f,0x01,0x18,0x76,0xe1);

static int transfer(uint16_t conn,uint16_t attr,struct ble_gatt_access_ctxt *ctx,void *arg)
{
    if (ctx->op==BLE_GATT_ACCESS_OP_READ_CHR)
        return os_mbuf_append(ctx->om,cached,strlen(cached))?BLE_ATT_ERR_INSUFFICIENT_RES:0;
    char part[21]; uint16_t n=0;
    if (ble_hs_mbuf_to_flat(ctx->om,part,20,&n) || !n || memchr(part,0,n))
        return BLE_ATT_ERR_INVALID_ATTR_VALUE_LEN;
    if (n==1 && part[0]=='?') {
        if (!next_frame(&cursor,cached)) strcpy(cached,"-");
        return 0;
    }
    if (part[0]=='{' && used==0) memset(request,0,sizeof(request));
    if (used+n>=sizeof(request)) { used=0;return BLE_ATT_ERR_INVALID_ATTR_VALUE_LEN; }
    memcpy(request+used,part,n);used+=n;
    if(request[used-1]=='\n'){
        request[used-1]=0;used=0;
        if (!enqueue(request)) return BLE_ATT_ERR_UNLIKELY;
    }
    return 0;
}

static const struct ble_gatt_chr_def characteristics[]={
    {.uuid=&channel.u,.access_cb=transfer,
     .flags=BLE_GATT_CHR_F_READ|BLE_GATT_CHR_F_WRITE|BLE_GATT_CHR_F_READ_ENC|
            BLE_GATT_CHR_F_WRITE_ENC|BLE_GATT_CHR_F_READ_AUTHEN|BLE_GATT_CHR_F_WRITE_AUTHEN},
    {0}
};
static const struct ble_gatt_svc_def services[]={
    {.type=BLE_GATT_SVC_TYPE_PRIMARY,.uuid=&service.u,.characteristics=characteristics},{0}
};
static void advertise(void);
static int gap_event(struct ble_gap_event *event,void *arg)
{
    if (event->type==BLE_GAP_EVENT_PASSKEY_ACTION && event->passkey.params.action==BLE_SM_IOACT_DISP) {
        struct ble_sm_io io={.action=BLE_SM_IOACT_DISP,.passkey=esp_random()%1000000};
        printf("FORGE BLE PIN %06u\n",(unsigned)io.passkey);
        fflush(stdout);
        return ble_sm_inject_io(event->passkey.conn_handle,&io);
    }
    if (event->type==BLE_GAP_EVENT_DISCONNECT ||
        (event->type==BLE_GAP_EVENT_CONNECT && event->connect.status)) {
        used=0;cached[0]=0;advertise();
    }
    return 0;
}
static void advertise(void)
{
    struct ble_hs_adv_fields fields={0};
    fields.flags=BLE_HS_ADV_F_DISC_GEN|BLE_HS_ADV_F_BREDR_UNSUP;
    fields.uuids128=(ble_uuid128_t*)&service;
    fields.num_uuids128=1;
    fields.uuids128_is_complete=1;
    struct ble_hs_adv_fields response={0};
    response.name=(uint8_t*)ble_svc_gap_device_name();
    response.name_len=strlen((const char*)response.name);
    response.name_is_complete=1;
    struct ble_gap_adv_params params={.conn_mode=BLE_GAP_CONN_MODE_UND,.disc_mode=BLE_GAP_DISC_MODE_GEN};
    if (!ble_gap_adv_set_fields(&fields) && !ble_gap_adv_rsp_set_fields(&response))
        ble_gap_adv_start(addr_type,NULL,BLE_HS_FOREVER,&params,gap_event,NULL);
}
static void synced(void)
{
    if (!ble_hs_util_ensure_addr(0) && !ble_hs_id_infer_auto(0,&addr_type)) advertise();
}
static void ble_task(void *arg)
{
    nimble_port_run();
    nimble_port_freertos_deinit();
}
static void transport_start(void)
{
    if (nimble_port_init()!=ESP_OK) return;
    ble_hs_cfg.sync_cb=synced;
    ble_hs_cfg.sm_io_cap=BLE_HS_IO_DISPLAY_ONLY;
    ble_hs_cfg.sm_mitm=1;ble_hs_cfg.sm_sc=1;ble_hs_cfg.sm_bonding=1;
    ble_hs_cfg.sm_our_key_dist=ble_hs_cfg.sm_their_key_dist=BLE_SM_PAIR_KEY_DIST_ENC|BLE_SM_PAIR_KEY_DIST_ID;
    ble_svc_gap_init();ble_svc_gatt_init();ble_store_config_init();
    if (ble_gatts_count_cfg(services) || ble_gatts_add_svcs(services)) return;
    ble_svc_gap_device_name_set("Forge-" PRODUCT_ID);
    nimble_port_freertos_init(ble_task);
}
static void provision(const char *line) { (void)line; }

static void check_deadline(void) {}
