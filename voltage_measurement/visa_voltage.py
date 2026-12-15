"""Shared USB instrument discovery and voltage measurement functions."""

from __future__ import annotations

import math
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

RESULTS_DIR = Path("results")
_HALL_EXTRA_COLUMNS = ("probe_current_ma", "heater_current_ma", "temperature_c")


def _validate_measurement(count: int, interval: float) -> None:
    if count < 1:
        raise ValueError("count must be at least 1")
    if interval < 0:
        raise ValueError("interval cannot be negative")


def _write_voltage_readings(
    output: Path,
    resource: str,
    identity: str,
    count: int,
    interval: float,
    read: Callable[[], tuple[float, ...]],
    sleep: Callable[[float], None],
    metadata: tuple[str, ...] = (),
    extra_columns: tuple[str, ...] = (),
) -> list[float]:
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    values: list[float] = []
    with output.open("w", encoding="utf-8") as handle:
        handle.write(f"# resource: {resource}\n")
        handle.write(f"# instrument: {identity}\n")
        for line in metadata:
            handle.write(f"# {line}\n")
        handle.write("# unit: V\n")
        handle.write("\t".join(("timestamp_utc", "voltage_v", *extra_columns)) + "\n")
        for index in range(count):
            reading = read()
            if len(reading) != len(extra_columns) + 1:
                raise ValueError("reading does not match output columns")
            value = reading[0]
            values.append(value)
            timestamp = datetime.now(timezone.utc).isoformat()
            handle.write(timestamp + "\t" + "\t".join(f"{v:.12g}" for v in reading) + "\n")
            handle.flush()
            progress = f"{index + 1}/{count}: {value:.12g} V"
            if extra_columns == _HALL_EXTRA_COLUMNS:
                progress += (
                    f", probe current: {reading[1]:.12g} mA"
                    f", heater current: {reading[2]:.12g} mA"
                    f", temperature: {reading[3]:.12g} C"
                )
            print(progress)
            if index < count - 1:
                sleep(interval)
    return values


def parse_voltage_range(value: str | float) -> str:
    """Validate a requested DC voltage range and return its SCPI representation."""
    if isinstance(value, str) and value.strip().upper() == "AUTO":
        return "AUTO"
    try:
        numeric = float(value)
    except ValueError as exc:
        raise ValueError("voltage range must be AUTO or a positive finite number") from exc
    if not math.isfinite(numeric) or numeric <= 0:
        raise ValueError("voltage range must be AUTO or a positive finite number")
    return str(numeric)


def scan_usb(identify: bool = True, backend: str = "@py") -> list[tuple[str, str]]:
    """Return USB VISA resources and their identification or error text."""
    import pyvisa

    manager = pyvisa.ResourceManager(backend)
    found: list[tuple[str, str]] = []
    try:
        if backend == "@py":
            from pyvisa_py.usb import USBInstrSession

            resources = USBInstrSession.list_resources()
        else:
            resources = manager.list_resources()
        for resource in resources:
            if not resource.upper().startswith("USB"):
                continue
            identity = "identification not requested"
            if identify:
                instrument = None
                try:
                    instrument = manager.open_resource(resource)
                    instrument.timeout = 3000
                    identity = instrument.query("*IDN?").strip()
                except Exception as exc:
                    identity = f"{exc.__class__.__name__}: {exc}"
                finally:
                    if instrument is not None:
                        instrument.close()
            found.append((resource, identity))
    finally:
        manager.close()
    return found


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
    """Measure DC voltage repeatedly and write timestamped readings to a text file."""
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


def read_voltage_file(path: Path) -> list[float]:
    """Read voltage values from a file created by measure_voltage."""
    values: list[float] = []
    expected_fields = 2
    with Path(path).open(encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, 1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("timestamp_utc"):
                if line.split() == ["timestamp_utc", "voltage_v", *_HALL_EXTRA_COLUMNS]:
                    expected_fields = 5
                continue
            fields = line.split()
            if len(fields) != expected_fields:
                raise ValueError(f"invalid data on line {line_number}")
            try:
                voltage = float(fields[1])
            except ValueError as exc:
                raise ValueError(f"invalid voltage on line {line_number}") from exc
            if expected_fields == 5:
                try:
                    for field in fields[2:]:
                        float(field)
                except ValueError as exc:
                    raise ValueError(f"invalid Hall data on line {line_number}") from exc
            values.append(voltage)
    if not values:
        raise ValueError("the input file contains no voltage readings")
    return values
