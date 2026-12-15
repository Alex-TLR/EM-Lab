"""Take repeated DC voltage measurements and save them to a text file."""

import argparse
import sys
from datetime import datetime
from pathlib import Path

from .nvis_voltage import measure_nvis_voltage
from .visa_voltage import RESULTS_DIR, measure_voltage, parse_voltage_range, scan_usb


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


def voltage_range_argument(value: str) -> str:
    """Parse a voltage range for the command line."""
    try:
        return parse_voltage_range(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def main() -> int:
    """Run repeated DC voltage measurement."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "resource",
        nargs="?",
        help="USB VISA resource or Nvis serial port (VISA only: omit to scan)",
    )
    parser.add_argument(
        "--instrument", choices=("visa", "nvis622"), default="visa",
        help="instrument protocol (default: visa)",
    )
    parser.add_argument("-n", "--count", type=positive_int, default=100)
    parser.add_argument("-i", "--interval", type=nonnegative_float, default=1.0)
    parser.add_argument(
        "-m", "--mode",
        type=str.upper,
        choices=("S", "M", "F"),
        help="34450A measurement speed: S (slow), M (medium), or F (fast)",
    )
    parser.add_argument(
        "-r", "--range",
        dest="voltage_range",
        type=voltage_range_argument,
        metavar="VOLTS|AUTO",
        help="requested DC voltage range in volts, or AUTO",
    )
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=None,
        help="output text file (default: results/voltage_... or results/hall_...)",
    )
    args = parser.parse_args()

    resource = args.resource
    if args.instrument == "nvis622":
        if resource is None:
            parser.error("Nvis 622 requires a serial port, e.g. /dev/ttyACM0")
        if args.mode is not None or args.voltage_range is not None:
            parser.error("--mode and --range are not supported for Nvis 622")
    if resource is None:
        instruments = scan_usb()
        if not instruments:
            print("No USB VISA instruments found.", file=sys.stderr)
            return 1
        if len(instruments) == 1:
            resource, identity = instruments[0]
            print(f"Using {resource}: {identity}")
        else:
            print("Multiple USB VISA instruments found:")
            for index, (found_resource, identity) in enumerate(instruments, 1):
                print(f"[{index}] {found_resource}")
                print(f"    {identity}")
            while True:
                choice = input(f"Select an instrument [1-{len(instruments)}]: ")
                try:
                    selected = int(choice)
                except ValueError:
                    selected = 0
                if 1 <= selected <= len(instruments):
                    resource = instruments[selected - 1][0]
                    break
                print(f"Enter a number from 1 to {len(instruments)}.")

    prefix = "hall" if args.instrument == "nvis622" else "voltage"
    output = args.output or RESULTS_DIR / (
        f"{prefix}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.txt"
    )
    if args.instrument == "nvis622":
        values = measure_nvis_voltage(
            resource, count=args.count, interval=args.interval, output=output,
        )
    else:
        values = measure_voltage(
            resource,
            count=args.count,
            interval=args.interval,
            output=output,
            mode=args.mode,
            voltage_range=args.voltage_range,
        )
    print(f"Saved {len(values)} readings to {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
