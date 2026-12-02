"""
Global Configuration and Constants.

Role:
- Acts as the single source of truth for hardcoded settings.
- Contains hardware parameters (BAUD_RATE, PORT).
- Contains software parameters (MAX_PLOT_POINTS, REFRESH_RATE_MS).
- Contains storage paths and UI theme colors.
"""
SERIAL_PORT = "COM3"
BAUD_RATE = 115200  # Match init_usart4() in main.c
ADC_SAMPLE_RATE_HZ = (
    16_000_000.0 / 17 / 200
)  # ADC clock / conversion cycles / decimation
ADC_REFERENCE_VOLTAGE_V = 3.3  # Nominal VDD; set to the measured board supply
NUM_SAMPLES = 5001  # Includes both endpoints of a 1 Hz period
BYTES_TO_READ = 1035
SYNC_HEADER = b"\xaa\x55\xaa\x55"
CYCLES_TO_DISPLAY = 5
TUNING_CURVE_FILE = 'ZOS-150+_Tuning_Data.xlsx'
MSG_TYPE_ADC_BURST = 0x01


