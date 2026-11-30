"""Data objects passed between the UART, processing, and UI layers."""

from dataclasses import dataclass


@dataclass(frozen=True)
class UARTMessage:
    msg_num: int
    num_samples: int
    timestamp_ms: int
    samples: tuple[int, ...]


@dataclass(frozen=True)
class PhaseMeasurement:
    msg_num: int
    elapsed_seconds: float
    baseline_phase_degrees: float
    phase_difference_degrees: float
