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
    from ..Config.settings import (
        ADC_REFERENCE_VOLTAGE_V,
        ADC_SAMPLE_RATE_HZ,
        CYCLES_TO_DISPLAY,
    )
    from ..core.data_models import PhaseMeasurement, UARTMessage
else:
    from Config.settings import (
        ADC_REFERENCE_VOLTAGE_V,
        ADC_SAMPLE_RATE_HZ,
        CYCLES_TO_DISPLAY,
    )
    from core.data_models import PhaseMeasurement, UARTMessage


MAX_PLOT_POINTS = 2000
PLOT_REFRESH_MS = 30
ADC_FULL_SCALE_CODE = 4095
WAVEFORM_STARTUP_SAMPLES = 40


def _waveform_cycle_bounds(samples):
    search_start = min(WAVEFORM_STARTUP_SAMPLES, len(samples) // 10)
    minima = [
        index
        for index in range(max(search_start, 1), len(samples) - 1)
        if samples[index] <= samples[index - 1]
        and samples[index] <= samples[index + 1]
    ]
    if len(minima) >= 2:
        start, stop = minima[0], minima[-1] + 1
    else:
        start, stop = search_start, len(samples)

    mean = sum(samples) / len(samples)
    crossings = []
    for index in range(len(samples) - 1):
        left = samples[index] - mean
        right = samples[index + 1] - mean
        if left <= 0 < right:
            crossings.append(index - left / (right - left))

    intervals = sorted(
        crossings[index + 1] - crossings[index]
        for index in range(len(crossings) - 1)
    )
    if intervals:
        middle = len(intervals) // 2
        period_samples = intervals[middle]
        if len(intervals) % 2 == 0:
            period_samples = (intervals[middle - 1] + period_samples) / 2
        if stop - start < CYCLES_TO_DISPLAY * period_samples:
            start, stop = 0, len(samples)
    else:
        period_samples = None

    return start, stop, period_samples


class PlotManager:
    def __init__(self, root, event_queue, stop_event, start_collection):
        self.root = root
        self.event_queue = event_queue
        self.stop_event = stop_event
        self.start_collection = start_collection
        self.elapsed_data = deque(maxlen=MAX_PLOT_POINTS)
        self.phase_delta_data = deque(maxlen=MAX_PLOT_POINTS)
        self.waveform_time_us = []
        self.waveform_voltage_data = []
        self.waveform_period_samples = None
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
        self.waveform_axes.set_title("Latest Sampled Waveform", color="#F9FAFB", fontsize=12, fontweight="bold")
        self.waveform_axes.set_xlabel("Time within burst (µs)")
        self.waveform_axes.set_ylabel("AC voltage (V; burst mean removed)")
        self._style_axis(self.waveform_axes)
        self.waveform_axes.axhline(0.0, color="#9CA3AF", linewidth=0.8, alpha=0.7)
        (self.waveform_line,) = self.waveform_axes.plot(
            [], [], color="#FB923C", linewidth=1.5, marker=".", markersize=2.5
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

        sample_period_us = 1_000_000.0 / ADC_SAMPLE_RATE_HZ
        voltages = [
            sample * ADC_REFERENCE_VOLTAGE_V / ADC_FULL_SCALE_CODE
            for sample in message.samples
        ]
        (
            start,
            stop,
            self.waveform_period_samples,
        ) = _waveform_cycle_bounds(voltages)
        displayed_voltages = voltages[start:stop]
        dc_offset = sum(displayed_voltages) / len(displayed_voltages)
        self.waveform_time_us = [
            sample_index * sample_period_us
            for sample_index in range(len(displayed_voltages))
        ]
        self.waveform_voltage_data = [
            voltage - dc_offset for voltage in displayed_voltages
        ]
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
                self.waveform_time_us, self.waveform_voltage_data
            )
            sample_period_us = 1_000_000.0 / ADC_SAMPLE_RATE_HZ
            latest_time_us = self.waveform_time_us[-1]
            if self.waveform_period_samples is not None:
                window_us = (
                    CYCLES_TO_DISPLAY
                    * self.waveform_period_samples
                    * sample_period_us
                )
                latest_time_us = min(latest_time_us, window_us)
            self.waveform_axes.set_xlim(
                0.0, max(latest_time_us, sample_period_us)
            )
            self.waveform_axes.relim()
            self.waveform_axes.autoscale_view(scalex=False)
            peak_voltage = max(
                abs(voltage) for voltage in self.waveform_voltage_data
            )
            vertical_limit = max(peak_voltage * 1.1, 0.01)
            self.waveform_axes.set_ylim(-vertical_limit, vertical_limit)

        if phase_updated or waveform_updated:
            self.canvas.draw_idle()

        if self.root.winfo_exists():
            self.root.after(PLOT_REFRESH_MS, self._update_plot)

    def _on_close(self):
        self.stop_event.set()
        self.root.destroy()
