"""Compatibility entry point for USB instrument discovery."""

from voltage_measurement.scan_instruments import main
from voltage_measurement.visa_voltage import scan_usb


if __name__ == "__main__":
    raise SystemExit(main())
