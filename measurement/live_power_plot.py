"""Live PM1000+ power, voltage, and current trends."""

from __future__ import annotations

import math
from datetime import datetime


class LivePowerPlot:
    """Display three separately scaled trends while measurements are recorded."""

    def __init__(self) -> None:
        import matplotlib.pyplot as plt

        self.plt = plt
        self.figure, axes = plt.subplots(3, 1, sharex=True, constrained_layout=True)
        if self.figure.canvas.required_interactive_framework is None:
            plt.close(self.figure)
            raise RuntimeError("Live plotting requires an interactive Matplotlib backend")
        self.axes = axes
        self.lines = []
        for axis, label in zip(axes, ("Power (W)", "RMS voltage (V)", "RMS current (A)")):
            line, = axis.plot([], [])
            axis.set_ylabel(label)
            axis.grid(True)
            self.lines.append(line)
        axes[-1].set_xlabel("Elapsed time (s)")
        self.figure.suptitle("PM1000+ live measurements")
        self.indices: list[int] = []
        self.times: list[float] = []
        self.values: list[list[float]] = [[], [], []]
        self.started: datetime | None = None
        plt.show(block=False)

    def _check_open(self) -> None:
        if not self.plt.fignum_exists(self.figure.number):
            raise RuntimeError("Live plot was closed before measurement completed")

    def set_fields(self, fields: list[str]) -> None:
        self._check_open()
        names = [field.casefold() for field in fields]
        self.indices = []
        for name in ("watt", "vrms", "arms"):
            if names.count(name) != 1:
                raise RuntimeError(
                    f"Live plot requires exactly one {name} field; "
                    "select watts, RMS voltage and RMS current on the analyzer"
                )
            self.indices.append(names.index(name))

    def update(self, timestamp: datetime, values: tuple[str, ...]) -> None:
        self._check_open()
        numbers = []
        for index in self.indices:
            try:
                number = float(values[index])
            except ValueError as exc:
                raise RuntimeError(f"Cannot plot PM1000+ value: {values[index]!r}") from exc
            if not math.isfinite(number):
                raise RuntimeError(f"Cannot plot PM1000+ value: {values[index]!r}")
            numbers.append(number)
        if self.started is None:
            self.started = timestamp
        self.times.append((timestamp - self.started).total_seconds())
        for axis, line, history, number in zip(self.axes, self.lines, self.values, numbers):
            history.append(number)
            line.set_data(self.times, history)
            axis.relim()
            axis.autoscale_view()
        self.figure.canvas.draw_idle()
        self.figure.canvas.flush_events()

    def wait(self, seconds: float) -> None:
        self._check_open()
        self.figure.canvas.start_event_loop(max(seconds, 0.001))
        self._check_open()

    def show(self) -> None:
        self._check_open()
        self.plt.show(block=True)

    def close(self) -> None:
        self.plt.close(self.figure)
