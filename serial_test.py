import queue
import serial
import struct
import threading
import tkinter as tk
from collections import deque

import matplotlib
matplotlib.use("TkAgg")
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.figure import Figure


# Configure these to match your system
SERIAL_PORT = "COM3"  # e.g., "COM3" on Windows or "/dev/ttyUSB0" on Linux
BAUD_RATE = 115200
MSG_TYPE_ADC_BURST = 0x01
MAX_PLOT_POINTS = 2000


class SerialPlotter:
    def __init__(self, root):
        self.root = root
        self.root.title("Live Serial Data")
        self.root.geometry("900x600")

        self.messages = queue.Queue()
        self.stop_event = threading.Event()
        self.sample_index = 0
        self.x_data = deque(maxlen=MAX_PLOT_POINTS)
        self.y_data = deque(maxlen=MAX_PLOT_POINTS)

        self.status_label = tk.Label(root, text="Connecting...", anchor="w")
        self.status_label.pack(fill="x", padx=10, pady=5)

        self.figure = Figure(figsize=(8, 5), dpi=100)
        self.axes = self.figure.add_subplot(111)
        self.axes.set_title("Incoming ADC Samples")
        self.axes.set_xlabel("Sample")
        self.axes.set_ylabel("ADC value")
        self.axes.grid(True, alpha=0.3)
        (self.line,) = self.axes.plot([], [], color="tab:blue", linewidth=1)

        self.canvas = FigureCanvasTkAgg(self.figure, master=root)
        self.canvas.get_tk_widget().pack(fill="both", expand=True, padx=10, pady=5)

        self.reader_thread = threading.Thread(target=self._read_serial, daemon=True)
        self.reader_thread.start()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.after(30, self._update_plot)

    def _read_serial(self):
        try:
            with serial.Serial(SERIAL_PORT, BAUD_RATE, timeout=2.0) as ser:
                self.messages.put(("status", f"Listening on {SERIAL_PORT} at {BAUD_RATE} baud"))

                while not self.stop_event.is_set():
                    sync_byte = ser.read(1)
                    if not sync_byte or sync_byte[0] != MSG_TYPE_ADC_BURST:
                        continue

                    header_rest = ser.read(10)
                    if len(header_rest) != 10:
                        self.messages.put(("status", "Warning: Incomplete header received"))
                        continue

                    msg_num, num_samples, timestamp_ms = struct.unpack("<HII", header_rest)
                    expected_payload_bytes = num_samples * 2
                    payload_data = ser.read(expected_payload_bytes)

                    if len(payload_data) != expected_payload_bytes:
                        self.messages.put((
                            "status",
                            f"Warning: Message {msg_num} expected {expected_payload_bytes} "
                            f"payload bytes, got {len(payload_data)}",
                        ))
                        continue

                    samples = struct.unpack(f"<{num_samples}h", payload_data)
                    self.messages.put(("samples", (msg_num, timestamp_ms, samples)))
        except serial.SerialException as exc:
            self.messages.put(("status", f"Serial error: {exc}"))
        except Exception as exc:
            self.messages.put(("status", f"Error reading stream: {exc}"))

    def _update_plot(self):
        updated = False
        while True:
            try:
                message_type, payload = self.messages.get_nowait()
            except queue.Empty:
                break

            if message_type == "status":
                self.status_label.config(text=payload)
                continue

            msg_num, timestamp_ms, samples = payload
            for sample in samples:
                self.x_data.append(self.sample_index)
                self.y_data.append(sample)
                self.sample_index += 1
            self.status_label.config(
                text=f"Message {msg_num} | Device time: {timestamp_ms} ms | "
                f"Samples received: {len(samples)}"
            )
            updated = True

        if updated:
            self.line.set_data(self.x_data, self.y_data)
            if self.x_data:
                self.axes.set_xlim(
                    max(0, self.sample_index - MAX_PLOT_POINTS),
                    max(1, self.sample_index - 1),
                )
                self.axes.relim()
                self.axes.autoscale_view(scalex=False, scaley=True)
            self.canvas.draw_idle()

        if self.root.winfo_exists():
            self.root.after(30, self._update_plot)

    def _on_close(self):
        self.stop_event.set()
        self.root.destroy()


def main():
    root = tk.Tk()
    SerialPlotter(root)
    root.mainloop()


if __name__ == "__main__":
    main()
