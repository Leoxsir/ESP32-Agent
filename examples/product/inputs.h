// Shared with the test firmware. Only input drivers live here.
#include "driver/gpio.h"
#include "driver/i2c_master.h"
#include "esp_adc/adc_oneshot.h"
#include "soc/soc_caps.h"
typedef struct { int mode, a, b, c; } probe_t;

static esp_err_t sample_adc(int pin, int *value)
{
#if SOC_ADC_SUPPORTED
    adc_unit_t unit;
    adc_channel_t ch;
    esp_err_t rc = adc_oneshot_io_to_channel(pin, &unit, &ch);
    if (rc != ESP_OK) return rc;
    adc_oneshot_unit_handle_t handle;
    adc_oneshot_unit_init_cfg_t cfg = {.unit_id = unit};
    rc = adc_oneshot_new_unit(&cfg, &handle);
    if (rc != ESP_OK) return rc;
    adc_oneshot_chan_cfg_t channel = {.atten = ADC_ATTEN_DB_12, .bitwidth = ADC_BITWIDTH_DEFAULT};
    rc = adc_oneshot_config_channel(handle, ch, &channel);
    if (rc == ESP_OK) rc = adc_oneshot_read(handle, ch, value);
    adc_oneshot_del_unit(handle);
    return rc;
#else
    return ESP_ERR_NOT_SUPPORTED;
#endif
}

// SHT3x-DIS datasheet, sections 4.4 and 4.12. CRC(0xBEEF) == 0x92.
static uint8_t sht_crc(const uint8_t *data)
{
    uint8_t crc = 0xff;
    for (int n = 0; n < 2; n++) {
        crc ^= data[n];
        for (int bit = 0; bit < 8; bit++)
            crc = (crc << 1) ^ ((crc & 0x80) ? 0x31 : 0);
    }
    return crc;
}

static esp_err_t sensor_read(i2c_master_bus_handle_t bus, int mode, int addr, int *value, int *humidity)
{
    i2c_device_config_t cfg = {.dev_addr_length=I2C_ADDR_BIT_LEN_7,
        .device_address=addr, .scl_speed_hz=100000};
    i2c_master_dev_handle_t device;
    esp_err_t rc = i2c_master_bus_add_device(bus,&cfg,&device);
    if (rc != ESP_OK) return rc;
    if (mode == 7) {
        const uint8_t cmd[] = {0x24,0x00};
        uint8_t data[6];
        rc = i2c_master_transmit(device,cmd,sizeof(cmd),150);
        if (rc == ESP_OK) {
            vTaskDelay(pdMS_TO_TICKS(25)+1);
            rc = i2c_master_receive(device,data,sizeof(data),150);
        }
        if (rc == ESP_OK) {
            if (sht_crc(data)!=data[2] || sht_crc(data+3)!=data[5]) rc = ESP_ERR_INVALID_CRC;
            else {
                *value = data[0]*256 + data[1];
                *humidity = data[3]*256 + data[4];
            }
        }
    } else {
        const uint8_t reg = 0xd0;
        uint8_t id;
        rc = i2c_master_transmit_receive(device,&reg,1,&id,1,150);
        if (rc == ESP_OK) {
            *value = id;
            if (id != 0x60) rc = ESP_ERR_INVALID_RESPONSE;
        }
    }
    i2c_master_bus_rm_device(device);
    return rc;
}

static esp_err_t read_input(probe_t p, int arg, int *value, int *humidity)
{
    if (p.mode == 0 || !GPIO_IS_VALID_GPIO(p.a)) return ESP_ERR_INVALID_ARG;
    if (p.mode == 1 || p.mode == 7 || p.mode == 8) {
        if (p.mode == 7 && arg != 0x44 && arg != 0x45) return ESP_ERR_INVALID_ARG;
        if (p.mode == 8 && arg != 0x76 && arg != 0x77) return ESP_ERR_INVALID_ARG;
        if (arg < 8 || arg > 119 || !GPIO_IS_VALID_OUTPUT_GPIO(p.a) ||
            !GPIO_IS_VALID_OUTPUT_GPIO(p.b)) return ESP_ERR_INVALID_ARG;
        i2c_master_bus_config_t cfg = {.i2c_port = -1, .sda_io_num = p.a, .scl_io_num = p.b,
            .clk_source = I2C_CLK_SRC_DEFAULT, .glitch_ignore_cnt = 7};
        i2c_master_bus_handle_t bus;
        esp_err_t rc = i2c_new_master_bus(&cfg, &bus);
        if (rc != ESP_OK) return rc;
        rc = i2c_master_probe(bus, arg, 150);
        if (rc == ESP_OK && p.mode != 1) rc = sensor_read(bus, p.mode, arg, value, humidity);
        if (p.mode == 1) *value = arg;
        i2c_del_master_bus(bus);
        return rc;
    }
    if (p.mode == 2) {
        esp_err_t rc = gpio_reset_pin(p.a);
        if (rc == ESP_OK) rc = gpio_set_pull_mode(p.a, GPIO_FLOATING);
        if (rc == ESP_OK) rc = gpio_set_direction(p.a, GPIO_MODE_INPUT);
        if (rc == ESP_OK) {
            vTaskDelay(pdMS_TO_TICKS(20)+1);
            *value = gpio_get_level(p.a);
        }
        return rc;
    }
    if (p.mode == 3) return sample_adc(p.a, value);
    return ESP_ERR_NOT_SUPPORTED;
}
