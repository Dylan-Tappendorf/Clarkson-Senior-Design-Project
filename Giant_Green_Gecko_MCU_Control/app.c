#include "app.h"
#include <math.h>

extern volatile uint32_t system_time_ms;
static uint16_t current_msg_number = 0;
static volatile bool sync_triggered = false;
static float hilbert_real[NUM_SAMPLES];
static float hilbert_imag[NUM_SAMPLES];

#define TWO_PI_F 6.28318530718f
#define RAD_TO_DEG_F 57.2957795131f

#if NUM_SAMPLES < 2 || (NUM_SAMPLES & (NUM_SAMPLES - 1)) != 0
#error NUM_SAMPLES must be a power of two for the FFT Hilbert transform
#endif

static void fft(float *real, float *imag, size_t count, bool inverse) {
    size_t j = 0;

    for (size_t i = 1; i < count; i++) {
        size_t bit = count >> 1;
        while (j & bit) {
            j ^= bit;
            bit >>= 1;
        }
        j ^= bit;

        if (i < j) {
            float temp = real[i];
            real[i] = real[j];
            real[j] = temp;
            temp = imag[i];
            imag[i] = imag[j];
            imag[j] = temp;
        }
    }

    for (size_t length = 2; length <= count; length <<= 1) {
        float angle = (inverse ? TWO_PI_F : -TWO_PI_F) / (float)length;
        float step_real = cosf(angle);
        float step_imag = sinf(angle);

        for (size_t start = 0; start < count; start += length) {
            float twiddle_real = 1.0f;
            float twiddle_imag = 0.0f;

            for (size_t offset = 0; offset < length / 2; offset++) {
                size_t even = start + offset;
                size_t odd = even + length / 2;
                float odd_real = real[odd] * twiddle_real - imag[odd] * twiddle_imag;
                float odd_imag = real[odd] * twiddle_imag + imag[odd] * twiddle_real;

                real[odd] = real[even] - odd_real;
                imag[odd] = imag[even] - odd_imag;
                real[even] += odd_real;
                imag[even] += odd_imag;

                float next_twiddle_real = twiddle_real * step_real - twiddle_imag * step_imag;
                twiddle_imag = twiddle_real * step_imag + twiddle_imag * step_real;
                twiddle_real = next_twiddle_real;
            }
        }
    }

    if (inverse) {
        float scale = 1.0f / (float)count;
        for (size_t i = 0; i < count; i++) {
            real[i] *= scale;
            imag[i] *= scale;
        }
    }
}

static void hilbert_phase_centidegrees(
    const int16_t samples[NUM_SAMPLES],
    int16_t phase[NUM_SAMPLES]
) {
    int32_t sample_sum = 0;
    for (size_t i = 0; i < NUM_SAMPLES; i++) {
        sample_sum += samples[i];
    }
    float mean = (float)sample_sum / (float)NUM_SAMPLES;

    for (size_t i = 0; i < NUM_SAMPLES; i++) {
        hilbert_real[i] = (float)samples[i] - mean;
        hilbert_imag[i] = 0.0f;
    }

    fft(hilbert_real, hilbert_imag, NUM_SAMPLES, false);

    for (size_t i = 1; i < NUM_SAMPLES / 2; i++) {
        hilbert_real[i] *= 2.0f;
        hilbert_imag[i] *= 2.0f;
    }
    for (size_t i = NUM_SAMPLES / 2 + 1; i < NUM_SAMPLES; i++) {
        hilbert_real[i] = 0.0f;
        hilbert_imag[i] = 0.0f;
    }

    fft(hilbert_real, hilbert_imag, NUM_SAMPLES, true);

    for (size_t i = 0; i < NUM_SAMPLES; i++) {
        float amplitude_squared =
            hilbert_real[i] * hilbert_real[i] + hilbert_imag[i] * hilbert_imag[i];
        if (amplitude_squared <= 1.0f) {
            phase[i] = 0;
        } else {
            float centidegrees = atan2f(hilbert_imag[i], hilbert_real[i]) *
                                 RAD_TO_DEG_F * 100.0f;
            phase[i] = (int16_t)(centidegrees >= 0.0f
                                     ? centidegrees + 0.5f
                                     : centidegrees - 0.5f);
        }
    }
}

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
    int16_t phase_buffer[NUM_SAMPLES];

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

    // Calculate analytic-signal phase after capture to keep the sampling loop fast.
    hilbert_phase_centidegrees(sample_buffer, phase_buffer);

    // 2. Construct 11-Byte Header
    // [0]    : 8-bit message type
    // [1:2]  : 16-bit message number (Little Endian)
    // [3:6]  : 32-bit number of samples (Little Endian)
    // [7:10] : 32-bit start time since startup (Little Endian)
    uint8_t header[11];
    uint32_t num_samples_u32 = (uint32_t)NUM_SAMPLES;

    header[0] = MSG_TYPE_ADC_BURST_PHASE;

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

    // 3. Payload is NUM_SAMPLES ADC int16 values followed by NUM_SAMPLES
    // signed phase values in centidegrees, each in the range [-18000, 18000].
    uart_write_bytes(header, sizeof(header));
    uart_write_bytes((const uint8_t *)sample_buffer, sizeof(sample_buffer));
    uart_write_bytes((const uint8_t *)phase_buffer, sizeof(phase_buffer));

    current_msg_number++;

    // Clear flag after UART transmission finishes so edges occurring mid-transfer are ignored
    sync_triggered = false;
}
