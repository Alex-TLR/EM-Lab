"""Record the displayed measurements from a Voltech PM1000+ power analyzer."""

from __future__ import annotations

import csv
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from .measurement_common import _validate_measurement


def _parse_fields(response: str, description: str, *, allow_empty: bool = False) -> list[str]:
    try:
        rows = list(csv.reader([response], strict=True))
    except csv.Error as exc:
        raise RuntimeError(f"Invalid PM1000+ {description}: {response!r}") from exc
    fields = [field.strip() for field in rows[0]]
    if (not fields and not allow_empty) or any(not field for field in fields):
        raise RuntimeError(f"Invalid PM1000+ {description}: {response!r}")
    return fields


def measure_power(
    resource: str,
    count: int,
    interval: float,
    output: Path,
    *,
    backend: str = "@py",
    timeout_ms: int = 5000,
    sleep: Callable[[float], None] = time.sleep,
    on_fields: Callable[[list[str]], None] | None = None,
    on_reading: Callable[[datetime, tuple[str, ...]], None] | None = None,
) -> list[tuple[str, ...]]:
    """Save all selected PM1000+ results, adding watts if not already selected."""
    _validate_measurement(count, interval)

    import pyvisa

    manager = pyvisa.ResourceManager(backend)
    instrument = None
    try:
        instrument = manager.open_resource(resource)
        instrument.timeout = timeout_ms
        instrument.write_termination = "\n"
        instrument.read_termination = "\n"
        identity = instrument.query("*IDN?").strip()
        identity_fields = [field.strip().casefold() for field in identity.split(",")]
        if len(identity_fields) < 2 or identity_fields[:2] != ["voltech", "pm1000+"]:
            raise RuntimeError(f"Expected a Voltech PM1000+: {identity!r}")

        fields = _parse_fields(instrument.query(":FRF?"), "selection", allow_empty=True)
        if not any(field.casefold() == "watt" for field in fields):
            instrument.write(":SEL:WAT")
            sleep(0.5)
            fields = _parse_fields(instrument.query(":FRF?"), "selection")
            if not any(field.casefold() == "watt" for field in fields):
                raise RuntimeError("PM1000+ did not add watts to the selection")

        if on_fields is not None:
            on_fields(fields)

        output = Path(output)
        output.parent.mkdir(parents=True, exist_ok=True)
        readings: list[tuple[str, ...]] = []
        with output.open("w", encoding="utf-8", newline="") as handle:
            handle.write(
                f"# resource: {resource}\n# instrument: {identity}\n"
                "# measurement: PM1000+ power\n"
            )
            writer = csv.writer(handle, delimiter="\t", lineterminator="\n")
            writer.writerow(["timestamp_utc", *fields])
            for index in range(count):
                current_fields = _parse_fields(instrument.query(":FRF?"), "selection")
                if current_fields != fields:
                    raise RuntimeError("PM1000+ selection changed during measurement")
                values = _parse_fields(instrument.query(":FRD?"), "reading")
                if len(values) != len(fields):
                    raise RuntimeError(
                        f"PM1000+ returned {len(values)} values for {len(fields)} fields"
                    )
                if _parse_fields(instrument.query(":FRF?"), "selection") != fields:
                    raise RuntimeError("PM1000+ selection changed during measurement")
                timestamp = datetime.now(timezone.utc)
                writer.writerow([timestamp.isoformat(), *values])
                handle.flush()
                reading = tuple(values)
                readings.append(reading)
                if on_reading is not None:
                    on_reading(timestamp, reading)
                print(f"{index + 1}/{count}: " + ", ".join(
                    f"{field}={value}" for field, value in zip(fields, values)
                ))
                if index < count - 1:
                    sleep(interval)
        return readings
    finally:
        if instrument is not None:
            instrument.close()
        manager.close()
