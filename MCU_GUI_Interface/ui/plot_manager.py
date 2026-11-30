"""Tkinter and Matplotlib view for live phase measurements."""

import queue
import tkinter as tk
from collections import deque

import matplotlib

matplotlib.use("TkAgg")
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.figure import Figure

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

        self.root.title("Live UART Phase Difference")
        self.root.geometry("950x800")

        self.status_label = tk.Label(root, text="Ready to collect data", anchor="w")
        self.status_label.pack(fill="x", padx=10, pady=(10, 2))
        self.start_button = tk.Button(
            root,
            text="Start Collecting Data",
            command=self._start_collection,
        )
        self.start_button.pack(pady=5)
        self.phase_label = tk.Label(
            root,
            text="First-message phase: -- | Phase change: --",
        )
        self.phase_label.pack(fill="x", padx=10, pady=2)

        self.figure = Figure(figsize=(8, 7), dpi=100)
        self.axes = self.figure.add_subplot(211)
        self.axes.set_title("Signal Phase Change from First UART Message")
        self.axes.set_xlabel("Time since first message (seconds)")
        self.axes.set_ylabel("Phase difference (degrees)")
        self.axes.grid(True, alpha=0.3)
        (self.line,) = self.axes.plot([], [], color="tab:blue", linewidth=1.5)

        self.waveform_axes = self.figure.add_subplot(212)
        self.waveform_axes.set_title("Sampled Voltage Waveform (Last 10 Seconds)")
        self.waveform_axes.set_xlabel("Time since first message (seconds)")
        self.waveform_axes.set_ylabel("Voltage (V; nominal 3.3 V VDD)")
        self.waveform_axes.grid(True, alpha=0.3)
        (self.waveform_line,) = self.waveform_axes.plot(
            [], [], color="tab:orange", linewidth=1
        )

        self.canvas = FigureCanvasTkAgg(self.figure, master=root)
        self.canvas.get_tk_widget().pack(fill="both", expand=True, padx=10, pady=5)

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.after(PLOT_REFRESH_MS, self._update_plot)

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

            if isinstance(event, UARTMessage):
                waveform_updated = (
                    self._add_waveform_message(event) or waveform_updated
                )
                continue

            if not isinstance(event, PhaseMeasurement):
                self.status_label.config(text=event)
                continue

            self.elapsed_data.append(event.elapsed_seconds)
            self.phase_delta_data.append(event.phase_difference_degrees)
            self.phase_label.config(
                text=f"First-message phase: {event.baseline_phase_degrees:.2f}° | "
                f"Phase change: {event.phase_difference_degrees:.2f}°"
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
