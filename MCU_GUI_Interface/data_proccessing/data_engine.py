"""Extract signal phase and compare every UART burst with the first burst."""

import queue

import numpy as np
from scipy import signal

if __package__ and "." in __package__:
    from ..core.data_models import PhaseMeasurement, UARTMessage
else:
    from core.data_models import PhaseMeasurement, UARTMessage


UART_TIMESTAMP_MODULUS_MS = 1 << 32


def calculate_message_phase(samples):
    values = np.asarray(samples, dtype=np.float64).copy()
    if values.size < 2:
        raise ValueError("A UART message needs at least two samples to calculate phase")

    values -= np.mean(values)
    if np.ptp(values) <= np.finfo(np.float64).eps:
        raise ValueError("Cannot calculate phase for a constant signal")

    return np.unwrap(np.angle(signal.hilbert(values)))


def calculate_phase_difference_degrees(current_phase, baseline_phase):
    sample_count = min(len(current_phase), len(baseline_phase))
    if sample_count < 2:
        raise ValueError("Messages need at least two matching samples")

    edge = sample_count // 10
    phase_delta = current_phase[edge:sample_count - edge] - baseline_phase[
        edge:sample_count - edge
    ]
    wrapped_delta = np.angle(np.exp(1j * phase_delta))
    mean_delta = np.angle(np.mean(np.exp(1j * wrapped_delta)))
    return float(np.degrees(mean_delta))


class PhaseProcessor:
    def __init__(self):
        self.baseline_phase = None
        self.first_timestamp_ms = None
        self.baseline_phase_degrees = None

    def process(self, message: UARTMessage) -> PhaseMeasurement:
        current_phase = calculate_message_phase(message.samples)

        if self.baseline_phase is None:
            self.baseline_phase = current_phase
            self.first_timestamp_ms = message.timestamp_ms
            center_phase = np.angle(
                np.exp(1j * current_phase[len(current_phase) // 2])
            )
            self.baseline_phase_degrees = float(np.degrees(center_phase))
            return PhaseMeasurement(
                msg_num=message.msg_num,
                elapsed_seconds=0.0,
                baseline_phase_degrees=self.baseline_phase_degrees,
                phase_difference_degrees=0.0,
            )

        phase_delta = calculate_phase_difference_degrees(
            current_phase, self.baseline_phase
        )
        elapsed_ms = (
            message.timestamp_ms - self.first_timestamp_ms
        ) % UART_TIMESTAMP_MODULUS_MS
        return PhaseMeasurement(
            msg_num=message.msg_num,
            elapsed_seconds=elapsed_ms / 1000.0,
            baseline_phase_degrees=self.baseline_phase_degrees,
            phase_difference_degrees=phase_delta,
        )


def run_data_engine(packet_queue, event_queue, stop_event):
    processor = PhaseProcessor()

    while not stop_event.is_set():
        try:
            message = packet_queue.get(timeout=0.1)
        except queue.Empty:
            continue

        event_queue.put(message)
        try:
            measurement = processor.process(message)
        except ValueError as exc:
            event_queue.put(f"Skipping UART message {message.msg_num}: {exc}")
            continue

        event_queue.put(measurement)
