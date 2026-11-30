"""
UART Hardware Interface (Producer Thread).

Role:
- Opens and manages the PySerial connection to the hardware.
- Runs in an isolated background thread to prevent UI blocking.
- Reads raw bytes from the buffer and pushes them directly into the RawDataQueue.
- Does NOT parse data; only extracts hardware bytes.
"""

import serial
import threading
import numpy as np
import struct
from Config.settings import SERIAL_PORT, BAUD_RATE, BYTES_TO_READ, SYNC_HEADER, MSG_TYPE_ADC_BURST

try:
    ser = serial.Serial(SERIAL_PORT, BAUD_RATE, timeout=2.0)
    print(f"Listening on {SERIAL_PORT} at {BAUD_RATE} baud...")
except serial.SerialException as e:
    print(f"Error opening serial port: {e}")

headers = []
header_dict = {}
while True:
    try:
        # 1. Sync to the message type byte
        sync_byte = ser.read(1)
        if not sync_byte:
            continue # Timeout, try again
                
        if sync_byte[0] != MSG_TYPE_ADC_BURST:
            # If we get out of sync, discard bytes until we find the 0x01 header
            continue

        # 2. Read the rest of the 11-byte header (10 bytes remaining)
        header_rest = ser.read(10)
        if len(header_rest) != 10:
            print("Warning: Incomplete header received")
            continue
        msg_num, num_samples, timestamp_ms = struct.unpack('<HII', header_rest)
        header = {
            "sync_byte": sync_byte,
            "msg_num": msg_num,
            "num_samples": num_samples,
            "timestamp_ms": timestamp_ms
        }
        headers.append(header)
        
        # 3. Read the payload (Number of samples * 2 bytes per 16-bit sample)
        expected_payload_bytes = num_samples * 2
        payload_data = ser.read(expected_payload_bytes)

        if len(payload_data) != expected_payload_bytes:
            print(f"Warning: Expected {expected_payload_bytes} payload bytes, got {len(payload_data)}")
            continue
        # 4. Unpack the payload into a tuple of 16-bit signed integers
        # < = Little Endian
        # h = signed short (16-bit)
        # We dynamically build the format string based on num_samples (e.g., '<512h')
        samples = struct.unpack(f'<{num_samples}h', payload_data)
    except KeyboardInterrupt:
        print("Stopping...")
        break
    except Exception as e:
        print(f"Error reading stream: {e}")
        break
ser.close()







    