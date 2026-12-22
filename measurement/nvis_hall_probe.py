"""Read Hall voltage, currents, and temperature from the Nvis 622 over serial.

Use ``measure_nvis_voltage`` to record repeated readings from a connected unit.
"""

from __future__ import annotations

import math
import time
from pathlib import Path
from typing import TYPE_CHECKING, Callable

from .measurement_common import _HALL_EXTRA_COLUMNS, _validate_measurement, _write_voltage_readings

if TYPE_CHECKING:
    import serial


def _create_nvis_serial(resource: str, timeout: float) -> serial.Serial:
    import serial

    port = serial.Serial(port=None, baudrate=9600, timeout=timeout, write_timeout=timeout)
    port.dtr = False
    port.rts = False
    port.port = resource
    return port


def _read_nvis_identity(port: serial.Serial) -> bytes:
    port.write(b"c")
    return port.read_until(b"\n", 256)


def _is_nvis_identity(identity: bytes) -> bool:
    return identity.strip() == b"d" and identity.endswith(b"\n")


def measure_nvis_voltage(
    resource: str,
    count: int,
    interval: float,
    output: Path,
    *,
    timeout: float = 5.0,
    sleep: Callable[[float], None] = time.sleep,
) -> list[float]:
    """Record repeated readings from an Nvis 622 Hall measurement unit.

    Hall voltage is converted from millivolts to volts. Each timestamped file
    row also contains probe current and heater current in milliamperes, and
    temperature in degrees Celsius. An existing output file is overwritten.

    Args:
        resource: Serial port, such as ``/dev/ttyACM0`` or ``COM3``.
        count: Number of readings; must be at least one.
        interval: Delay in seconds between readings; must be nonnegative.
        output: Destination text file; parent directories are created.
        timeout: Serial read and write timeout in seconds.
        sleep: Function used to wait between readings.

    Returns:
        Hall voltage readings in volts, in measurement order.

    Raises:
        ValueError: If count or interval is invalid.
        RuntimeError: If identification or a reading is invalid or incomplete.

    Example:
        With an Nvis 622 connected to the specified port:

            from pathlib import Path
            from measurement.nvis_hall_probe import measure_nvis_voltage

            voltages = measure_nvis_voltage(
                "/dev/ttyACM0", count=20, interval=0.5,
                output=Path("results/hall.txt"),
            )
    """
    _validate_measurement(count, interval)
    port = _create_nvis_serial(resource, timeout)
    try:
        port.open()
        identity = _read_nvis_identity(port)
        if not _is_nvis_identity(identity):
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
