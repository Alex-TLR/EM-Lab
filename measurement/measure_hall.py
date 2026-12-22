"""Collect repeated Nvis 622 readings for Hall probe experiments.

The command saves Hall voltage, probe current, heater current, and temperature
to a text file for subsequent analysis.
"""

import argparse
from datetime import datetime
from pathlib import Path

from .measurement_common import RESULTS_DIR, nonnegative_float, positive_int
from .nvis_hall_probe import measure_nvis_voltage


def main() -> int:
    """Run repeated Nvis 622 Hall-voltage measurement."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("resource", help="Nvis 622 serial port, e.g. /dev/ttyACM0")
    parser.add_argument("-n", "--count", type=positive_int, default=100)
    parser.add_argument("-i", "--interval", type=nonnegative_float, default=1.0)
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=None,
        help="output text file (default: results/hall_YYYYMMDD_HHMMSS.txt)",
    )
    args = parser.parse_args()
    output = args.output or RESULTS_DIR / (
        f"hall_{datetime.now().strftime('%Y%m%d_%H%M%S')}.txt"
    )
    values = measure_nvis_voltage(
        args.resource, count=args.count, interval=args.interval, output=output,
    )
    print(f"Saved {len(values)} readings to {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
