import tkinter as tk
from tkinter import ttk, messagebox
import serial
import serial.tools.list_ports
import threading
import queue
import struct

import matplotlib
matplotlib.use("TkAgg")
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
import matplotlib.pyplot as plt


MESSAGE_TYPE_ADC_BURST_PHASE = 0x02
HEADER_SIZE = 11
NUM_SAMPLES = 512
PAYLOAD_SIZE = NUM_SAMPLES * 4


def decode_phase_payload(payload, sample_count):
    if sample_count != NUM_SAMPLES or len(payload) != sample_count * 4:
        return None

    phase_offset = sample_count * 2
    phase_centidegrees = struct.unpack_from(
        "<{}h".format(sample_count), payload, phase_offset
    )
    return [value / 100.0 for value in phase_centidegrees]


class LiveLidarGUI:
    def __init__(self, root):
        self.root = root
        self.root.title("MCU Hilbert Phase Viewer")
        self.root.geometry("950x600")
        self.root.configure(bg="#1e1e2e")

        self.serial_port = None
        self.is_connected = False
        self.data_queue = queue.Queue()
        self.phase_data = []

        self._build_ui()
        self._poll_uart_queue()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    def _build_ui(self):
        top_frame = tk.Frame(self.root, bg="#2b2b3b", pady=10, padx=15)
        top_frame.pack(fill="x")

        tk.Label(top_frame, text="Port:", fg="#cdd6f4", bg="#2b2b3b", font=("Segoe UI", 10, "bold")).pack(side="left", padx=5)

        self.port_cb = ttk.Combobox(top_frame, width=10, state="normal")
        self.port_cb.pack(side="left", padx=5)
        self._refresh_com_ports()

        self.btn_connect = tk.Button(
            top_frame,
            text="Connect COM3",
            bg="#a6e3a1",
            fg="#11111b",
            font=("Segoe UI", 10, "bold"),
            command=self.toggle_uart_connection,
        )
        self.btn_connect.pack(side="left", padx=10)

        self.btn_refresh = tk.Button(
            top_frame,
            text="Refresh Ports",
            bg="#89b4fa",
            fg="#11111b",
            font=("Segoe UI", 9, "bold"),
            command=self._refresh_com_ports,
        )
        self.btn_refresh.pack(side="left", padx=5)

        self.status_label = tk.Label(
            top_frame,
            text="UART Disconnected",
            fg="#f38ba8",
            bg="#2b2b3b",
            font=("Segoe UI", 10, "italic"),
        )
        self.status_label.pack(side="right", padx=10)

        plt.style.use("dark_background")
        self.fig, self.ax = plt.subplots(figsize=(8, 4))
        self.fig.patch.set_facecolor("#1e1e2e")
        self.ax.set_facecolor("#181825")

        (self.line_phase,) = self.ax.plot([], [], color="#f9e2af", lw=2)
        self.ax.set_ylabel("Phase (degrees)", color="#cdd6f4")
        self.ax.set_xlabel("Sample index", color="#cdd6f4")
        self.ax.set_xlim(0, NUM_SAMPLES - 1)
        self.ax.set_ylim(-180, 180)
        self.ax.grid(True, color="#313244", linestyle="--", alpha=0.5)

        self.fig.tight_layout()

        plot_container = tk.Frame(self.root, bg="#1e1e2e")
        plot_container.pack(fill="both", expand=True, padx=15, pady=5)

        self.canvas = FigureCanvasTkAgg(self.fig, master=plot_container)
        self.canvas.get_tk_widget().pack(fill="both", expand=True)

    def _refresh_com_ports(self):
        available_ports = [p.device for p in serial.tools.list_ports.comports()]
        if "COM3" not in available_ports:
            available_ports.append("COM3")
        self.port_cb["values"] = available_ports
        self.port_cb.set("COM3")

    def toggle_uart_connection(self):
        if not self.is_connected:
            selected_port = self.port_cb.get().strip()
            if not selected_port:
                messagebox.showerror("Port Error", "No COM port specified.")
                return

            try:
                self.serial_port = serial.Serial(selected_port, 115200, timeout=1)
                self.serial_port.reset_input_buffer()

                self.is_connected = True
                self.btn_connect.config(text="Disconnect", bg="#f38ba8")
                self.status_label.config(
                    text=f"Receiving live stream on {selected_port}", fg="#a6e3a1"
                )

                threading.Thread(target=self._uart_read_thread, daemon=True).start()
            except Exception as err:
                messagebox.showerror(
                    "Serial Connection Failed", f"Could not open {selected_port}:\n{str(err)}"
                )
        else:
            self._disconnect_uart()

    def _disconnect_uart(self):
        self.is_connected = False
        if self.serial_port and self.serial_port.is_open:
            try:
                self.serial_port.close()
            except Exception:
                pass
        self.btn_connect.config(text="Connect COM3", bg="#a6e3a1")
        self.status_label.config(text="UART Disconnected", fg="#f38ba8")

    def _uart_read_thread(self):
        receive_buffer = bytearray()
        message_type = bytes((MESSAGE_TYPE_ADC_BURST_PHASE,))

        while self.is_connected and self.serial_port and self.serial_port.is_open:
            try:
                data = self.serial_port.read(256)
                if not data:
                    continue
                receive_buffer.extend(data)

                while True:
                    sync_index = receive_buffer.find(message_type)
                    if sync_index < 0:
                        del receive_buffer[:-HEADER_SIZE + 1]
                        break
                    if sync_index > 0:
                        del receive_buffer[:sync_index]
                    if len(receive_buffer) < HEADER_SIZE:
                        break

                    sample_count = struct.unpack_from("<I", receive_buffer, 3)[0]
                    if sample_count != NUM_SAMPLES:
                        del receive_buffer[0]
                        continue

                    packet_size = HEADER_SIZE + PAYLOAD_SIZE
                    if len(receive_buffer) < packet_size:
                        break

                    payload = receive_buffer[HEADER_SIZE:packet_size]
                    phase_values = decode_phase_payload(payload, sample_count)
                    del receive_buffer[:packet_size]
                    if phase_values is not None:
                        self.data_queue.put(("phase", phase_values))
            except (serial.SerialException, OSError) as err:
                if self.is_connected:
                    self.data_queue.put(("error", str(err)))
                break

    def _poll_uart_queue(self):
        while True:
            try:
                message_type, payload = self.data_queue.get_nowait()
            except queue.Empty:
                break

            if message_type == "phase":
                self._update_gui_from_phase(payload)
            else:
                self.status_label.config(
                    text="UART Error: {}".format(payload), fg="#f38ba8"
                )

        self.root.after(30, self._poll_uart_queue)

    def _update_gui_from_phase(self, phase_values):
        self.phase_data = phase_values
        self.line_phase.set_data(range(len(self.phase_data)), self.phase_data)
        self.canvas.draw_idle()

    def _on_close(self):
        self._disconnect_uart()
        self.root.destroy()


if __name__ == "__main__":
    root = tk.Tk()
    app = LiveLidarGUI(root)
    root.mainloop()