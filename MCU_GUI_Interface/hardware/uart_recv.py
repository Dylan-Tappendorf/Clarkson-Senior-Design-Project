"""UART connection management and ADC burst decoding."""

import struct
import threading
import time

import serial
import serial.tools.list_ports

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
        self.thread = None
        self.serial_port = SERIAL_PORT
        self._serial = None

    def start(self):
        if self.thread is not None and self.thread.is_alive():
            return
        self.thread = threading.Thread(target=self._read, daemon=True)
        self.thread.start()

    def reconnect(self, port=None):
        if port:
            self.serial_port = port

        if self._serial is not None and self._serial.is_open:
            try:
                self._serial.close()
            except serial.SerialException:
                pass

        self.start()

    @staticmethod
    def available_ports():
        ports = [port.device for port in serial.tools.list_ports.comports()]
        if SERIAL_PORT not in ports:
            ports.append(SERIAL_PORT)
        return ports

    def _read(self):
        while not self.stop_event.is_set():
            try:
                with serial.Serial(self.serial_port, BAUD_RATE, timeout=1.0) as ser:
                    self._serial = ser
                    ser.reset_input_buffer()
                    self.event_queue.put(
                        f"Connected to {self.serial_port} at {BAUD_RATE} baud"
                    )
                    for message in iter_uart_messages(ser, self.stop_event):
                        self.packet_queue.put(message)
            except serial.SerialException as exc:
                self.event_queue.put(f"Serial disconnected: {exc}")
            except (struct.error, ValueError) as exc:
                self.event_queue.put(f"UART decoding error: {exc}")

            self._serial = None
            if not self.stop_event.is_set():
                time.sleep(1.0)
