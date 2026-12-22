"""Discover USB VISA instruments and record repeated DC voltage readings.

Use ``scan_usb`` to find instruments and ``measure_voltage`` to record data.
"""

from __future__ import annotations

import math
import time
from pathlib import Path
from typing import Callable

from .measurement_common import (
    RESULTS_DIR as RESULTS_DIR,
    _validate_measurement,
    _write_voltage_readings,
    read_voltage_file as read_voltage_file,
)


def parse_voltage_range(value: str | float) -> str:
    """Validate a DC voltage range and return its SCPI representation.

    Args:
        value: ``"AUTO"`` or a positive, finite voltage range in volts.

    Returns:
        ``"AUTO"`` or the range converted to a numeric string.

    Raises:
        ValueError: If the range is not ``"AUTO"`` or a positive finite number.

    Examples:
        >>> parse_voltage_range("auto")
        'AUTO'
        >>> parse_voltage_range(10)
        '10.0'
    """
    if isinstance(value, str) and value.strip().upper() == "AUTO":
        return "AUTO"
    try:
        numeric = float(value)
    except ValueError as exc:
        raise ValueError("voltage range must be AUTO or a positive finite number") from exc
    if not math.isfinite(numeric) or numeric <= 0:
        raise ValueError("voltage range must be AUTO or a positive finite number")
    return str(numeric)


def get_34450a_dc_voltage_ranges(
    resource: str, *, backend: str = "@py", timeout_ms: int = 5000
) -> tuple[float, ...]:
    """Identify a 34450A and return its documented DC voltage ranges in volts.

    The instrument is queried only for identification; the range list is
    model-specific reference data, not a list returned by the instrument.
    No measurement settings are changed.

    Args:
        resource: VISA resource name for the instrument.
        backend: PyVISA backend passed to the resource manager.
        timeout_ms: Instrument timeout in milliseconds.

    Returns:
        The nominal DC voltage ranges, in ascending order.

    Raises:
        RuntimeError: If the identification response is malformed or is not
            from an Agilent or Keysight 34450A.

    Example:
        Replace the resource with that of a connected 34450A:

            from measurement.visa_voltage import get_34450a_dc_voltage_ranges

            ranges = get_34450a_dc_voltage_ranges("USB0::2391::45848::SERIAL::0::INSTR")
            print(ranges)
    """
    import pyvisa

    manager = pyvisa.ResourceManager(backend)
    instrument = None
    try:
        instrument = manager.open_resource(resource)
        instrument.timeout = timeout_ms
        identity = instrument.query("*IDN?").strip()
        fields = [field.strip() for field in identity.split(",")]
        if len(fields) != 4 or not fields[0] or not fields[1]:
            raise RuntimeError(f"Invalid instrument identification: {identity!r}")
        if fields[0].upper() not in {
            "AGILENT", "AGILENT TECHNOLOGIES", "KEYSIGHT", "KEYSIGHT TECHNOLOGIES",
        } or fields[1].upper() != "34450A":
            raise RuntimeError(f"Expected an Agilent or Keysight 34450A: {identity!r}")
        return (0.1, 1.0, 10.0, 100.0, 1000.0)
    finally:
        if instrument is not None:
            instrument.close()
        manager.close()


def scan_usb(identify: bool = True, backend: str = "@py") -> list[tuple[str, str]]:
    """Find USB VISA resources, optionally querying each instrument's identity.

    Args:
        identify: Whether to query each instrument with ``*IDN?``.
        backend: PyVISA backend passed to the resource manager.

    Returns:
        Pairs of resource name and identification string. If identification
        fails, the second item contains the error text; if it is disabled,
        the second item says ``"identification not requested"``.

    Example:
        With USB VISA instruments connected:

            from measurement.visa_voltage import scan_usb

            for resource, identity in scan_usb():
                print(resource, identity)
    """
    from .scan_instruments import scan_usb as scan_usb_instruments

    return scan_usb_instruments(identify=identify, backend=backend)


def measure_voltage(
    resource: str,
    count: int,
    interval: float,
    output: Path,
    *,
    backend: str = "@py",
    timeout_ms: int = 5000,
    sleep: Callable[[float], None] = time.sleep,
    mode: str | None = None,
    voltage_range: str | float | None = None,
) -> list[float]:
    """Measure DC voltage repeatedly through VISA and save timestamped readings.

    The instrument is reset and configured for DC voltage before readings are
    taken. An existing output file is overwritten.

    Args:
        resource: VISA resource name for the instrument.
        count: Number of readings; must be at least one.
        interval: Delay in seconds between readings; must be nonnegative.
        output: Destination text file; parent directories are created.
        backend: PyVISA backend passed to the resource manager.
        timeout_ms: Instrument timeout in milliseconds.
        sleep: Function used for setup delays and pauses between readings.
        mode: Optional measurement speed: ``"S"``, ``"M"``, or ``"F"``.
        voltage_range: Optional positive range in volts, or ``"AUTO"``.
            Mode and range support depends on the instrument.

    Returns:
        Voltage readings in volts, in measurement order.

    Raises:
        ValueError: If count, interval, mode, or voltage range is invalid.
        RuntimeError: If the instrument rejects the requested configuration
            or returns an invalid error response.

    Example:
        Replace the resource with that of a connected VISA instrument:

            from pathlib import Path
            from measurement.visa_voltage import measure_voltage

            voltages = measure_voltage(
                "USB0::2391::45848::SERIAL::0::INSTR",
                count=20, interval=0.5, output=Path("results/voltage.txt"),
            )
    """
    _validate_measurement(count, interval)
    speeds = {"S": "SLOW", "M": "MED", "F": "FAST"}
    if mode is not None:
        mode = mode.upper()
        if mode not in speeds:
            raise ValueError("mode must be S, M, or F")
    requested_range = (
        parse_voltage_range(voltage_range) if voltage_range is not None else None
    )

    import pyvisa

    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    manager = pyvisa.ResourceManager(backend)
    instrument = None
    try:
        instrument = manager.open_resource(resource)
        instrument.timeout = timeout_ms
        identity = instrument.query("*IDN?").strip()
        instrument.write("*RST")
        sleep(1.0)
        if mode is None and requested_range is None:
            instrument.write("CONF:VOLT:DC")
        else:
            instrument.write("*CLS")
            configuration = f"CONF:VOLT:DC {requested_range or 'AUTO'}"
            if mode is not None:
                configuration += f",{speeds[mode]}"
            instrument.write(configuration)
            error = instrument.query("SYST:ERR?").strip()
            try:
                error_code = int(error.split(",", 1)[0])
            except ValueError as exc:
                raise RuntimeError(f"Invalid instrument error response: {error}") from exc
            if error_code != 0:
                raise RuntimeError(
                    "Instrument rejected the requested mode or voltage range "
                    f"(possibly unsupported): {error}"
                )
        sleep(0.5)

        metadata = []
        if mode is not None:
            metadata.append(f"measurement mode: {mode}")
        if requested_range is not None:
            metadata.append(f"requested voltage range: {requested_range}")
        return _write_voltage_readings(
            output, resource, identity, count, interval,
            lambda: (float(instrument.query("READ?")),), sleep, tuple(metadata),
        )
    finally:
        if instrument is not None:
            instrument.close()
        manager.close()
