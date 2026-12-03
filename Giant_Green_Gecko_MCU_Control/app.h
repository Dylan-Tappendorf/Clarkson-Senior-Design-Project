#ifndef APP_H
#define APP_H

#include <stdint.h>
#include <stdbool.h>
#include <stddef.h>

#include "em_device.h"
#include "em_chip.h"
#include "em_cmu.h"
#include "em_gpio.h"
#include "em_usart.h"
#include "em_adc.h"

// --- ADC Data Pin (EXP Header Pin 3 -> PA12) ---
#define ADC_PORT_VI         gpioPortA
#define ADC_GPIO_PIN_VI     12
#define ADC_PIN_VI          adcPosSelAPORT1XCH12

// --- Sync Trigger Pin (EXP Header Pin 5 -> PA13) ---
#define SYNC_PORT           gpioPortA
#define SYNC_PIN            13

// --- Message & Buffer Configuration ---
#define NUM_SAMPLES         512
#define MSG_TYPE_ADC_BURST_PHASE 0x02

void app_init(void);
void app_process_action(void);

#endif
