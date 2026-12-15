"""Nvis 622 serial Hall-voltage measurements."""

import math
import time
from pathlib import Path
from typing import Callable

from .visa_voltage import _HALL_EXTRA_COLUMNS, _validate_measurement, _write_voltage_readings


def measure_nvis_voltage(
    resource: str,
    count: int,
    interval: float,
    output: Path,
    *,
    timeout: float = 5.0,
    sleep: Callable[[float], None] = time.sleep,
) -> list[float]:
    """Measure Nvis 622 Hall voltage in volts using its serial interface."""
    _validate_measurement(count, interval)
    import serial

    port = serial.Serial(port=None, baudrate=9600, timeout=timeout, write_timeout=timeout)
    port.dtr = False
    port.rts = False
    port.port = resource
    try:
        port.open()
        port.write(b"c")
        identity = port.read_until(b"\n", 256)
        if identity.strip() != b"d" or not identity.endswith(b"\n"):
            raise RuntimeError(f"Nvis 622 identification failed: {identity!r}")

        def read_voltage() -> tuple[float, ...]:
            port.write(b"a")
            response = port.read_until(b"\n", 256)
            if not response.endswith(b"\n"):
                raise RuntimeError(f"Incomplete Nvis 622 reading: {response!r}")
            fields = response.strip().split(b":")
            try:
                values = [float(field) for field in fields]
            except ValueError as exc:
                raise RuntimeError(f"Invalid Nvis 622 reading: {response!r}") from exc
            if len(values) != 4 or not all(math.isfinite(value) for value in values):
                raise RuntimeError(f"Invalid Nvis 622 reading: {response!r}")
            return values[1] / 1000.0, values[0], values[2], values[3]

        return _write_voltage_readings(
            output, resource, "Nvis 622", count, interval, read_voltage, sleep,
            ("measurement: Hall voltage",),
            _HALL_EXTRA_COLUMNS,
        )
    finally:
        port.close()
