"""Compatibility entry point for voltage analysis."""

from voltage_measurement.analyze import calculate, calculate_grouped, main, save_histogram


if __name__ == "__main__":
    raise SystemExit(main())
