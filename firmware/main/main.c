/* SNIFF recorder for the classic ESP32.
 *
 * NEVER RUN ON A REAL BOARD, and never compiled with ESP-IDF. Only sniffrec.c and capture.h
 * were compiled and tested, on a PC. Read firmware/README.md before you connect anything.
 */
#include <stdint.h>
#include "driver/gpio.h"
#include "driver/uart.h"
#include "esp_attr.h"
#include "esp_cpu.h"
#include "esp_heap_caps.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "sdkconfig.h"
#include "soc/gpio_reg.h"

#define CAPTURE_PLACE IRAM_ATTR
#define CAPTURE_NOW() ((uint32_t)esp_cpu_get_cycle_count())
#define CAPTURE_READ() REG_READ(GPIO_IN_REG)
#include "capture.h"

#define PORT UART_NUM_0
#define RATE 2000000u       /* samples a second; an unproven guess at what the loop can keep up with */
#define LONGEST (RATE / 2)  /* half a second */
#define EVENTS 8000

/* Not the strapping pins (0, 2, 5, 12, 15) and not the flash pins (6 to 11, 16, 17). */
static const uint8_t PINS[] = {18, 19, 21, 22, 23, 25, 26, 27};
#define CHANNELS (sizeof PINS)

static void to_port(void *where, const uint8_t *data, size_t size)
{
    (void)where;
    uart_write_bytes(PORT, data, size);
}

static void recorder(void *unused)
{
    (void)unused;
    static portMUX_TYPE lock = portMUX_INITIALIZER_UNLOCKED;
    const uint32_t step = CONFIG_ESP_DEFAULT_CPU_FREQ_MHZ * 1000000u / RATE;
    capture_event *events = heap_caps_malloc(EVENTS * sizeof *events, MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
    uint32_t wanted = 0;
    for (size_t i = 0; i < CHANNELS; i++)
        wanted |= 1u << PINS[i];

    while (events) {
        uint8_t key;
        uart_read_bytes(PORT, &key, 1, portMAX_DELAY); /* the PC asks for a recording */

        /* Wait up to ten seconds for the first change. */
        uint32_t quiet = CAPTURE_READ() & wanted;
        for (TickType_t start = xTaskGetTickCount(); (CAPTURE_READ() & wanted) == quiet && xTaskGetTickCount() - start < pdMS_TO_TICKS(10000);) {
        }

        uint32_t taken = 0;
        taskENTER_CRITICAL(&lock); /* nothing may interrupt the loop; the watchdogs are off in sdkconfig.defaults */
        size_t count = capture_run(events, EVENTS, wanted, step, LONGEST, &taken);
        taskEXIT_CRITICAL(&lock);

        int gaps = 0;
        for (size_t i = 0; i < count; i++)
            gaps |= events[i].lost != 0;
        sniffrec r;
        if (sniffrec_begin(&r, to_port, NULL, RATE, PINS, CHANNELS, gaps) == 0) {
            capture_save(&r, events, count, taken, PINS, CHANNELS);
            sniffrec_end(&r);
        }
        uart_wait_tx_done(PORT, portMAX_DELAY);
    }
    vTaskDelete(NULL);
}

void app_main(void)
{
    gpio_config_t inputs = {.mode = GPIO_MODE_INPUT, .pull_up_en = GPIO_PULLUP_DISABLE, .pull_down_en = GPIO_PULLDOWN_DISABLE, .intr_type = GPIO_INTR_DISABLE};
    for (size_t i = 0; i < CHANNELS; i++)
        inputs.pin_bit_mask |= 1ULL << PINS[i];
    ESP_ERROR_CHECK(gpio_config(&inputs)); /* listens only: no pin that touches a wire is ever an output */

    const uart_config_t port = {.baud_rate = 921600, .data_bits = UART_DATA_8_BITS, .parity = UART_PARITY_DISABLE, .stop_bits = UART_STOP_BITS_1, .flow_ctrl = UART_HW_FLOWCTRL_DISABLE};
    ESP_ERROR_CHECK(uart_driver_install(PORT, 256, 4096, 0, NULL, 0));
    ESP_ERROR_CHECK(uart_param_config(PORT, &port));
    xTaskCreatePinnedToCore(recorder, "recorder", 4096, NULL, 5, NULL, 1);
}
