"""Discover USB VISA instruments and Nvis 622 devices on serial ports."""

import argparse
import sys

from .nvis_hall_probe import _create_nvis_serial, _is_nvis_identity, _read_nvis_identity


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


def scan_nvis(identify: bool = True, timeout: float = 1.0) -> list[tuple[str, str]]:
    """Find Nvis 622 devices, or list unverified serial ports when identify is false.

    Identification opens each serial port and sends the Nvis identification
    command. Port access and communication errors are reported to stderr.
    """
    from serial.tools import list_ports

    found: list[tuple[str, str]] = []
    for info in list_ports.comports():
        if not identify:
            found.append((info.device, "serial port (not identified)"))
            continue
        port = _create_nvis_serial(info.device, timeout)
        try:
            port.open()
            identity = _read_nvis_identity(port)
            if _is_nvis_identity(identity):
                found.append((info.device, "Nvis 622 (matching identification response)"))
        except OSError as exc:
            print(f"Could not scan serial port {info.device}: {exc}", file=sys.stderr)
        finally:
            port.close()
    return found


def main() -> int:
    """Run the VISA and serial instrument scanner."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--no-idn",
        action="store_true",
        help="list VISA resources and serial ports without identification",
    )
    args = parser.parse_args()

    instruments = scan_usb(identify=not args.no_idn)
    serial_instruments = scan_nvis(identify=not args.no_idn)
    if not instruments:
        print("No USB VISA instruments found.")
    for index, (resource, identity) in enumerate(instruments, 1):
        print(f"[{index}] {resource}")
        print(f"    {identity}")
    if not serial_instruments:
        print("No serial ports found." if args.no_idn else "No Nvis 622 instruments found.")
    for index, (resource, identity) in enumerate(serial_instruments, 1):
        print(f"[{index}] {resource}")
        print(f"    {identity}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
