"""Compatibility entry point for voltage measurement."""

from measurement.measure_voltage import main, nonnegative_float, positive_int
from measurement.visa_voltage import RESULTS_DIR, measure_voltage, scan_usb


if __name__ == "__main__":
    raise SystemExit(main())
