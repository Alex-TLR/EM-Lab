"""List USB instruments available through PyVISA."""

import argparse

from .visa_voltage import scan_usb


def main() -> int:
    """Run the USB instrument scanner."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--no-idn",
        action="store_true",
        help="list resources without sending *IDN?",
    )
    args = parser.parse_args()

    instruments = scan_usb(identify=not args.no_idn)
    if not instruments:
        print("No USB VISA instruments found.")
        return 0

    for index, (resource, identity) in enumerate(instruments, 1):
        print(f"[{index}] {resource}")
        print(f"    {identity}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
