"""Tkinter and Matplotlib view for live phase measurements."""

import queue
import tkinter as tk
from datetime import datetime
from collections import deque
from pathlib import Path
from tkinter import ttk

import matplotlib

matplotlib.use("TkAgg")
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.figure import Figure
try:
    from PIL import ImageGrab
except ImportError:
    ImageGrab = None

import serial.tools.list_ports

if __package__ and "." in __package__:
    from ..Config.settings import ADC_REFERENCE_VOLTAGE_V, ADC_SAMPLE_RATE_HZ
    from ..core.data_models import PhaseMeasurement, UARTMessage
else:
    from Config.settings import ADC_REFERENCE_VOLTAGE_V, ADC_SAMPLE_RATE_HZ
    from core.data_models import PhaseMeasurement, UARTMessage


MAX_PLOT_POINTS = 2000
PLOT_REFRESH_MS = 30
VOLTAGE_WINDOW_SECONDS = 10.0
ADC_CENTER_CODE = 2048
ADC_FULL_SCALE_CODE = 4095
UART_TIMESTAMP_MODULUS_MS = 1 << 32


class PlotManager:
    def __init__(self, root, event_queue, stop_event, start_collection):
        self.root = root
        self.event_queue = event_queue
        self.stop_event = stop_event
        self.start_collection = start_collection
        self.elapsed_data = deque(maxlen=MAX_PLOT_POINTS)
        self.phase_delta_data = deque(maxlen=MAX_PLOT_POINTS)
        self.waveform_elapsed_data = deque()
        self.waveform_voltage_data = deque()
        self.first_sample_timestamp_ms = None
        self.paused = False
        self.reader = None

        self.root.title("MCU RF Phase Monitor")
        self.root.geometry("1180x820")
        self.root.minsize(900, 650)
        self.root.configure(bg="#111827")

        self._configure_styles()
        self._build_controls(root)
        self._build_cards(root)

        self.figure = Figure(figsize=(10, 7), dpi=100, facecolor="#111827")
        self.figure.subplots_adjust(hspace=0.32, left=0.08, right=0.98, top=0.94, bottom=0.08)
        self.axes = self.figure.add_subplot(211)
        self.axes.set_title("Phase Shift from Baseline", color="#F9FAFB", fontsize=12, fontweight="bold")
        self.axes.set_xlabel("Time since first message (seconds)")
        self.axes.set_ylabel("Phase difference (degrees)")
        self._style_axis(self.axes)
        (self.line,) = self.axes.plot([], [], color="#38BDF8", linewidth=2)

        self.waveform_axes = self.figure.add_subplot(212)
        self.waveform_axes.set_title("Sampled Voltage Waveform (Last 10 Seconds)", color="#F9FAFB", fontsize=12, fontweight="bold")
        self.waveform_axes.set_xlabel("Time since first message (seconds)")
        self.waveform_axes.set_ylabel("Voltage (V; nominal 3.3 V VDD)")
        self._style_axis(self.waveform_axes)
        (self.waveform_line,) = self.waveform_axes.plot(
            [], [], color="#FB923C", linewidth=1
        )

        plot_frame = tk.Frame(root, bg="#111827", padx=12, pady=4)
        plot_frame.pack(fill="both", expand=True)
        self.canvas = FigureCanvasTkAgg(self.figure, master=plot_frame)
        self.canvas.get_tk_widget().configure(highlightthickness=0, bg="#111827")
        self.canvas.get_tk_widget().pack(fill="both", expand=True)

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.after(PLOT_REFRESH_MS, self._update_plot)

    def set_reader(self, reader):
        self.reader = reader
        self.port_combo.set(reader.serial_port)

    def _configure_styles(self):
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure("Dark.TCombobox", fieldbackground="#1F2937", background="#374151",
                        foreground="#F9FAFB", bordercolor="#4B5563", lightcolor="#4B5563")
        style.configure("Dark.TButton", font=("Segoe UI", 10, "bold"),
                        foreground="#F9FAFB", background="#2563EB", borderwidth=0)
        style.map("Dark.TButton", background=[("active", "#1D4ED8")])

    def _build_controls(self, root):
        toolbar = tk.Frame(root, bg="#1F2937", padx=14, pady=10)
        toolbar.pack(fill="x")

        tk.Label(toolbar, text="COM Port", bg="#1F2937", fg="#9CA3AF",
                 font=("Segoe UI", 9, "bold")).pack(side="left", padx=(0, 6))
        self.port_combo = ttk.Combobox(toolbar, width=12, state="readonly",
                                       style="Dark.TCombobox")
        self.port_combo.pack(side="left")
        self._refresh_ports()

        ttk.Button(toolbar, text="Reconnect COM", command=self._reconnect,
                   style="Dark.TButton").pack(side="left", padx=(8, 4))
        self.start_button = ttk.Button(toolbar, text="Start Collection",
                                       command=self._start_collection,
                                       style="Dark.TButton")
        self.start_button.pack(side="left", padx=4)
        self.pause_button = ttk.Button(toolbar, text="Pause",
                                       command=self._toggle_pause,
                                       style="Dark.TButton")
        self.pause_button.pack(side="left", padx=4)
        ttk.Button(toolbar, text="Screenshot", command=self._take_screenshot,
                   style="Dark.TButton").pack(side="left", padx=4)

        self.status_dot = tk.Label(toolbar, text="●", bg="#1F2937", fg="#F87171",
                                   font=("Segoe UI", 12))
        self.status_dot.pack(side="right", padx=(8, 2))
        self.status_label = tk.Label(toolbar, text="Disconnected",
                                     bg="#1F2937", fg="#F9FAFB",
                                     font=("Segoe UI", 9))
        self.status_label.pack(side="right")

    def _build_cards(self, root):
        cards = tk.Frame(root, bg="#111827", padx=12, pady=10)
        cards.pack(fill="x")
        for column in range(2):
            cards.grid_columnconfigure(column, weight=1)

        self.baseline_card = self._create_card(cards, "BASELINE PHASE", "-- °", "#38BDF8", 0)
        self.phase_card = self._create_card(cards, "CURRENT PHASE SHIFT", "-- °", "#A78BFA", 1)

    def _create_card(self, parent, title, initial, color, column):
        frame = tk.Frame(parent, bg="#1F2937", padx=16, pady=10,
                         highlightbackground="#374151", highlightthickness=1)
        frame.grid(row=0, column=column, sticky="nsew", padx=(0, 8 if column == 0 else 0))
        tk.Label(frame, text=title, bg="#1F2937", fg="#9CA3AF",
                 font=("Segoe UI", 9, "bold")).pack(anchor="w")
        label = tk.Label(frame, text=initial, bg="#1F2937", fg=color,
                         font=("Segoe UI", 22, "bold"))
        label.pack(anchor="w", pady=(2, 0))
        return label

    def _style_axis(self, axis):
        axis.set_facecolor("#1F2937")
        axis.grid(True, color="#4B5563", linestyle="--", alpha=0.45)
        axis.tick_params(colors="#D1D5DB")
        axis.xaxis.label.set_color("#D1D5DB")
        axis.yaxis.label.set_color("#D1D5DB")
        axis.title.set_color("#F9FAFB")
        for spine in axis.spines.values():
            spine.set_color("#4B5563")

    def _refresh_ports(self):
        ports = [port.device for port in serial.tools.list_ports.comports()]
        if "COM3" not in ports:
            ports.append("COM3")
        self.port_combo["values"] = ports

    def _reconnect(self):
        self._refresh_ports()
        port = self.port_combo.get().strip()
        if not port:
            self.status_label.config(text="Select a COM port")
            return
        self.status_dot.config(fg="#FBBF24")
        self.status_label.config(text=f"Connecting to {port}")
        if self.reader is not None:
            self.reader.reconnect(port)

    def _toggle_pause(self):
        self.paused = not self.paused
        self.pause_button.config(text="Resume" if self.paused else "Pause")
        self.status_label.config(text="Paused" if self.paused else "Live data resumed")

    def _take_screenshot(self):
        folder = Path(__file__).resolve().parents[1] / "screenshots"
        folder.mkdir(exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        destination = folder / f"gui_screenshot_{timestamp}.png"
        try:
            if ImageGrab is not None:
                self.root.update_idletasks()
                x = self.root.winfo_rootx()
                y = self.root.winfo_rooty()
                width = self.root.winfo_width()
                height = self.root.winfo_height()
                ImageGrab.grab(bbox=(x, y, x + width, y + height)).save(destination)
            else:
                self.canvas.print_png(destination)
            self.status_label.config(text=f"Screenshot saved: {destination.name}")
        except Exception as exc:
            self.status_label.config(text=f"Screenshot failed: {exc}")

    def _start_collection(self):
        self.start_button.config(state="disabled")
        self.status_label.config(text="Starting data collection...")
        self.start_collection()

    def _add_waveform_message(self, message):
        if not message.samples:
            return False

        if self.first_sample_timestamp_ms is None:
            self.first_sample_timestamp_ms = message.timestamp_ms

        message_elapsed_seconds = (
            (message.timestamp_ms - self.first_sample_timestamp_ms)
            % UART_TIMESTAMP_MODULUS_MS
        ) / 1000.0
        if self.waveform_elapsed_data:
            self.waveform_elapsed_data.append(message_elapsed_seconds)
            self.waveform_voltage_data.append(float("nan"))

        for sample_index, sample in enumerate(message.samples):
            elapsed_seconds = (
                message_elapsed_seconds + sample_index / ADC_SAMPLE_RATE_HZ
            )
            voltage = (
                (sample + ADC_CENTER_CODE)
                * ADC_REFERENCE_VOLTAGE_V
                / ADC_FULL_SCALE_CODE
            )
            self.waveform_elapsed_data.append(elapsed_seconds)
            self.waveform_voltage_data.append(voltage)

        cutoff = self.waveform_elapsed_data[-1] - VOLTAGE_WINDOW_SECONDS
        while self.waveform_elapsed_data[0] < cutoff:
            self.waveform_elapsed_data.popleft()
            self.waveform_voltage_data.popleft()
        return True

    def _update_plot(self):
        phase_updated = False
        waveform_updated = False

        while True:
            try:
                event = self.event_queue.get_nowait()
            except queue.Empty:
                break

            if self.paused:
                continue

            if isinstance(event, UARTMessage):
                waveform_updated = (
                    self._add_waveform_message(event) or waveform_updated
                )
                continue

            if not isinstance(event, PhaseMeasurement):
                status_text = str(event)
                self.status_label.config(text=status_text)
                if "Connected" in status_text:
                    self.status_dot.config(fg="#34D399")
                elif "Serial" in status_text or "error" in status_text.lower():
                    self.status_dot.config(fg="#F87171")
                continue

            self.elapsed_data.append(event.elapsed_seconds)
            self.phase_delta_data.append(event.phase_difference_degrees)
            self.baseline_card.config(
                text=f"{event.baseline_phase_degrees:.2f}°"
            )
            self.phase_card.config(
                text=f"{event.phase_difference_degrees:+.2f}°"
            )
            self.status_label.config(
                text=f"Processed UART message {event.msg_num}"
            )
            phase_updated = True

        if phase_updated:
            self.line.set_data(self.elapsed_data, self.phase_delta_data)
            self.axes.relim()
            self.axes.autoscale_view()

        if waveform_updated:
            self.waveform_line.set_data(
                self.waveform_elapsed_data, self.waveform_voltage_data
            )
            latest_time = self.waveform_elapsed_data[-1]
            earliest_time = max(0.0, latest_time - VOLTAGE_WINDOW_SECONDS)
            latest_time = max(
                latest_time,
                earliest_time + 1.0 / ADC_SAMPLE_RATE_HZ,
            )
            self.waveform_axes.set_xlim(earliest_time, latest_time)
            self.waveform_axes.relim()
            self.waveform_axes.autoscale_view(scalex=False)

        if phase_updated or waveform_updated:
            self.canvas.draw_idle()

        if self.root.winfo_exists():
            self.root.after(PLOT_REFRESH_MS, self._update_plot)

    def _on_close(self):
        self.stop_event.set()
        self.root.destroy()
