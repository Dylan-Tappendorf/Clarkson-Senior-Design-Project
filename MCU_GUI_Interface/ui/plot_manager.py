"""Tkinter and Matplotlib view for live phase measurements."""

import queue
import tkinter as tk
from collections import deque

import matplotlib

matplotlib.use("TkAgg")
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.figure import Figure

if __package__ and "." in __package__:
    from ..core.data_models import PhaseMeasurement
else:
    from core.data_models import PhaseMeasurement


MAX_PLOT_POINTS = 2000
PLOT_REFRESH_MS = 30


class PlotManager:
    def __init__(self, root, event_queue, stop_event):
        self.root = root
        self.event_queue = event_queue
        self.stop_event = stop_event
        self.elapsed_data = deque(maxlen=MAX_PLOT_POINTS)
        self.phase_delta_data = deque(maxlen=MAX_PLOT_POINTS)

        self.root.title("Live UART Phase Difference")
        self.root.geometry("950x650")

        self.status_label = tk.Label(root, text="Connecting to UART...", anchor="w")
        self.status_label.pack(fill="x", padx=10, pady=(10, 2))
        self.phase_label = tk.Label(
            root,
            text="First-message phase: -- | Phase change: --",
        )
        self.phase_label.pack(fill="x", padx=10, pady=2)

        self.figure = Figure(figsize=(8, 5), dpi=100)
        self.axes = self.figure.add_subplot(111)
        self.axes.set_title("Signal Phase Change from First UART Message")
        self.axes.set_xlabel("Time since first message (seconds)")
        self.axes.set_ylabel("Phase difference (degrees)")
        self.axes.grid(True, alpha=0.3)
        (self.line,) = self.axes.plot([], [], color="tab:blue", linewidth=1.5)

        self.canvas = FigureCanvasTkAgg(self.figure, master=root)
        self.canvas.get_tk_widget().pack(fill="both", expand=True, padx=10, pady=5)

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.after(PLOT_REFRESH_MS, self._update_plot)

    def _update_plot(self):
        updated = False

        while True:
            try:
                event = self.event_queue.get_nowait()
            except queue.Empty:
                break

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
            updated = True

        if updated:
            self.line.set_data(self.elapsed_data, self.phase_delta_data)
            self.axes.relim()
            self.axes.autoscale_view()
            self.canvas.draw_idle()

        if self.root.winfo_exists():
            self.root.after(PLOT_REFRESH_MS, self._update_plot)

    def _on_close(self):
        self.stop_event.set()
        self.root.destroy()
