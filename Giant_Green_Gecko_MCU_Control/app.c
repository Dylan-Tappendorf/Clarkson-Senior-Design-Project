#include "app.h"

extern volatile uint32_t system_time_ms;
static uint16_t current_msg_number = 0;
static volatile bool sync_triggered = false;

static void uart_write_bytes(const uint8_t *data, size_t len) {
    for (size_t i = 0; i < len; i++) {
        USART_Tx(USART4, data[i]);
    }
}

// PA13 is an odd-numbered pin, so it fires GPIO_ODD_IRQHandler
void GPIO_ODD_IRQHandler(void) {
    uint32_t flags = GPIO_IntGet();
    GPIO_IntClear(flags);

    if (flags & (1U << SYNC_PIN)) {
        sync_triggered = true;
    }
}

void app_init(void) {
    // Disable digital buffer on EXP Pin 3 (PA12) for clean analog input
    GPIO_PinModeSet(ADC_PORT_VI, ADC_GPIO_PIN_VI, gpioModeDisabled, 0);

    // Configure EXP Pin 5 (PA13) as rising-edge sync trigger input
    GPIO_PinModeSet(SYNC_PORT, SYNC_PIN, gpioModeInput, 0);
    GPIO_ExtIntConfig(SYNC_PORT, SYNC_PIN, SYNC_PIN, true, false, true);

    NVIC_ClearPendingIRQ(GPIO_ODD_IRQn);
    NVIC_EnableIRQ(GPIO_ODD_IRQn);
}

void app_process_action(void) {
    // Wait until a rising edge arrives on EXP Pin 5 (PA13)
    if (!sync_triggered) {
        return;
    }

    int16_t sample_buffer[NUM_SAMPLES];

    // Capture the start timestamp immediately after sync edge
    uint32_t start_time_ms = system_time_ms;

    ADC0->SINGLEFIFOCLEAR = ADC_SINGLEFIFOCLEAR_SINGLEFIFOCLEAR;

    // 1. High-speed single-channel sampling loop (~941 kHz)
    for (int i = 0; i < NUM_SAMPLES; i++) {
        ADC_Start(ADC0, adcStartSingle);
        while (!(ADC0->STATUS & ADC_STATUS_SINGLEDV));

        uint32_t raw_adc = ADC_DataSingleGet(ADC0);
        sample_buffer[i] = (int16_t)(raw_adc & 0x0FFFU);
    }

    // 2. Construct 11-Byte Header
    // [0]    : 8-bit message type
    // [1:2]  : 16-bit message number (Little Endian)
    // [3:6]  : 32-bit number of samples (Little Endian)
    // [7:10] : 32-bit start time since startup (Little Endian)
    uint8_t header[11];
    uint32_t num_samples_u32 = (uint32_t)NUM_SAMPLES;

    header[0] = MSG_TYPE_ADC_BURST;

    header[1] = (uint8_t)(current_msg_number & 0xFF);
    header[2] = (uint8_t)((current_msg_number >> 8) & 0xFF);

    header[3] = (uint8_t)(num_samples_u32 & 0xFF);
    header[4] = (uint8_t)((num_samples_u32 >> 8) & 0xFF);
    header[5] = (uint8_t)((num_samples_u32 >> 16) & 0xFF);
    header[6] = (uint8_t)((num_samples_u32 >> 24) & 0xFF);

    header[7] = (uint8_t)(start_time_ms & 0xFF);
    header[8] = (uint8_t)((start_time_ms >> 8) & 0xFF);
    header[9] = (uint8_t)((start_time_ms >> 16) & 0xFF);
    header[10] = (uint8_t)((start_time_ms >> 24) & 0xFF);

    // 3. Transmit header then binary payload
    uart_write_bytes(header, sizeof(header));
    uart_write_bytes((const uint8_t *)sample_buffer, sizeof(sample_buffer));

    current_msg_number++;

    // Clear flag after UART transmission finishes so edges occurring mid-transfer are ignored
    sync_triggered = false;
}
