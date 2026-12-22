"""Collect the displayed measurements from a Voltech PM1000+."""

import argparse
import sys
from datetime import datetime
from pathlib import Path

from .measurement_common import RESULTS_DIR, nonnegative_float, positive_int
from .pm1000_power import measure_power
from .scan_instruments import scan_usb


def main() -> int:
    """Run repeated PM1000+ measurements."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("resource", nargs="?", help="USB VISA resource (omit to scan)")
    parser.add_argument("-n", "--count", type=positive_int, default=100)
    parser.add_argument("-i", "--interval", type=nonnegative_float, default=1.0)
    parser.add_argument(
        "--live", action="store_true",
        help="show live power, RMS voltage, and RMS current trends",
    )
    parser.add_argument(
        "-o", "--output", type=Path, default=None,
        help="output text file (default: results/power_YYYYMMDD_HHMMSS.txt)",
    )
    args = parser.parse_args()

    resource = args.resource
    if resource is None:
        instruments = scan_usb(identify=False)
        if not instruments:
            print("No USB VISA instruments found.", file=sys.stderr)
            return 1
        if len(instruments) == 1:
            resource = instruments[0][0]
            print(f"Using {resource}")
        else:
            print("Multiple USB VISA instruments found:")
            for index, (found_resource, _) in enumerate(instruments, 1):
                print(f"[{index}] {found_resource}")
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

    output = args.output or RESULTS_DIR / (
        f"power_{datetime.now().strftime('%Y%m%d_%H%M%S')}.txt"
    )
    if args.live:
        from .live_power_plot import LivePowerPlot

        plot = LivePowerPlot()
        try:
            values = measure_power(
                resource, count=args.count, interval=args.interval, output=output,
                sleep=plot.wait, on_fields=plot.set_fields, on_reading=plot.update,
            )
            print(f"Saved {len(values)} readings to {output}")
            print("Close the live plot window to exit.")
            plot.show()
        finally:
            plot.close()
        return 0

    values = measure_power(resource, count=args.count, interval=args.interval, output=output)
    print(f"Saved {len(values)} readings to {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
