"""UART connection management and ADC burst decoding."""

import struct
import threading

import serial

if __package__ and "." in __package__:
    from ..Config.settings import BAUD_RATE, MSG_TYPE_ADC_BURST, SERIAL_PORT
    from ..core.data_models import UARTMessage
else:
    from Config.settings import BAUD_RATE, MSG_TYPE_ADC_BURST, SERIAL_PORT
    from core.data_models import UARTMessage


def iter_uart_messages(ser, stop_event):
    while not stop_event.is_set():
        sync_byte = ser.read(1)
        if not sync_byte or sync_byte[0] != MSG_TYPE_ADC_BURST:
            continue

        header_rest = ser.read(10)
        if len(header_rest) != 10:
            print("Warning: Incomplete UART header received")
            continue

        msg_num, num_samples, timestamp_ms = struct.unpack("<HII", header_rest)
        expected_payload_bytes = num_samples * 2
        payload_data = ser.read(expected_payload_bytes)
        if len(payload_data) != expected_payload_bytes:
            print(
                f"Warning: Message {msg_num} expected {expected_payload_bytes} "
                f"payload bytes, got {len(payload_data)}"
            )
            continue

        samples = struct.unpack(f"<{num_samples}h", payload_data)
        yield UARTMessage(msg_num, num_samples, timestamp_ms, samples)


class UARTReader:
    def __init__(self, packet_queue, event_queue, stop_event):
        self.packet_queue = packet_queue
        self.event_queue = event_queue
        self.stop_event = stop_event
        self.thread = threading.Thread(target=self._read, daemon=True)

    def start(self):
        self.thread.start()

    def _read(self):
        try:
            with serial.Serial(SERIAL_PORT, BAUD_RATE, timeout=1.0) as ser:
                self.event_queue.put(
                    f"Listening on {SERIAL_PORT} at {BAUD_RATE} baud"
                )
                for message in iter_uart_messages(ser, self.stop_event):
                    self.packet_queue.put(message)
        except serial.SerialException as exc:
            self.event_queue.put(f"Serial error: {exc}")
        except (struct.error, ValueError) as exc:
            self.event_queue.put(f"UART decoding error: {exc}")
