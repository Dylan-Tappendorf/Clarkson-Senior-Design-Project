# MCU ADC burst protocol

The MCU sends one binary burst after each sync edge. All multi-byte fields are
little-endian.

- Header (11 bytes): message type `0x02`, 16-bit message number, 32-bit sample
  count, and 32-bit capture start time in milliseconds.
- Payload: `NUM_SAMPLES` signed 16-bit ADC readings, followed by
  `NUM_SAMPLES` signed 16-bit instantaneous phase values in centidegrees.
- Phase values are derived from the mean-removed samples using the analytic
  signal (FFT Hilbert transform) and are in the range `[-18000, 18000]`,
  representing `[-180, 180]` degrees. A phase of zero is sent for near-zero
  analytic amplitude.
- Each burst is `11 + 4 * NUM_SAMPLES` bytes total; receivers should identify
  the packet by message type before decoding its payload.