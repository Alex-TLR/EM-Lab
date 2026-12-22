"""Shared measurement validation, output, and input-file helpers."""

import argparse
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

RESULTS_DIR = Path("results")
_HALL_EXTRA_COLUMNS = ("probe_current_ma", "heater_current_ma", "temperature_c")


def positive_int(value: str) -> int:
    """Parse an integer greater than zero."""
    parsed = int(value)
    if parsed < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return parsed


def nonnegative_float(value: str) -> float:
    """Parse a number greater than or equal to zero."""
    parsed = float(value)
    if parsed < 0:
        raise argparse.ArgumentTypeError("cannot be negative")
    return parsed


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


def read_voltage_file(path: Path) -> list[float]:
    """Read voltage values from a VISA or Hall measurement file."""
    values: list[float] = []
    expected_fields = 2
    with Path(path).open(encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, 1):
            line = line.strip()
            if line == "# measurement: PM1000+ power":
                raise ValueError("PM1000+ power files cannot be analyzed as voltage")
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
