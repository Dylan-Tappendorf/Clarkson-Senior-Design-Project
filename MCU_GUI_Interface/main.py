"""Wire the UART reader, phase-processing worker, and live plot together."""

import queue
import threading
import tkinter as tk

if __package__ and __package__.split(".")[0] == "MCU_GUI_Interface":
    from .data_proccessing.data_engine import run_data_engine
    from .hardware.uart_recv import UARTReader
    from .ui.plot_manager import PlotManager
else:
    from data_proccessing.data_engine import run_data_engine
    from hardware.uart_recv import UARTReader
    from ui.plot_manager import PlotManager


def main():
    packet_queue = queue.Queue()
    event_queue = queue.Queue()
    stop_event = threading.Event()

    root = tk.Tk()
    reader = UARTReader(packet_queue, event_queue, stop_event)
    plot_manager = PlotManager(root, event_queue, stop_event, reader.start)
    plot_manager.set_reader(reader)

    processor = threading.Thread(
        target=run_data_engine,
        args=(packet_queue, event_queue, stop_event),
        daemon=True,
    )
    processor.start()
    root.mainloop()


if __name__ == "__main__":
    main()
