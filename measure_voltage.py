"""Compatibility entry point for voltage measurement."""

from voltage_measurement.measure_voltage import main, nonnegative_float, positive_int
from voltage_measurement.visa_voltage import RESULTS_DIR, measure_voltage, scan_usb


if __name__ == "__main__":
    raise SystemExit(main())
