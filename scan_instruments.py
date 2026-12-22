"""Compatibility entry point for instrument discovery."""

from measurement.scan_instruments import main, scan_nvis, scan_usb


if __name__ == "__main__":
    raise SystemExit(main())
