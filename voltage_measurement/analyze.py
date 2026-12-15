"""Analyze the text file saved by voltage-measure.

Use the path printed after measuring:
    voltage-analyze results/voltage_20261130_163154.txt
"""

import argparse
import math
import statistics
from pathlib import Path
from typing import Optional, Union

from .visa_voltage import RESULTS_DIR, read_voltage_file


def calculate(values: list[float]) -> tuple[float, float]:
    """Return the mean and sample standard deviation."""
    mean = statistics.mean(values)
    standard_deviation = statistics.stdev(values) if len(values) > 1 else 0.0
    return mean, standard_deviation


def calculate_grouped(
    values: list[float],
) -> tuple[list[float], float, list[int], list[float]]:
    """Return group means, deviation of the means, sizes, and group deviations."""
    if len(values) < 50:
        raise ValueError("grouped analysis requires at least 50 readings")
    size, remainder = divmod(len(values), 5)
    sizes = [size + (index < remainder) for index in range(5)]
    means = []
    deviations = []
    start = 0
    for group_size in sizes:
        group_mean, group_deviation = calculate(values[start : start + group_size])
        means.append(group_mean)
        deviations.append(group_deviation)
        start += group_size
    return means, statistics.stdev(means), sizes, deviations


def save_histogram(
    values: list[float], output: Path, bins: Optional[int] = None
) -> None:
    """Save a voltage histogram as a PNG file."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    histogram_bins: Union[int, list[float]]
    if bins is not None:
        histogram_bins = bins
    else:
        _, standard_deviation = calculate(values)
        if standard_deviation == 0:
            histogram_bins = 1
        else:
            minimum, maximum = min(values), max(values)
            count = max(1, math.ceil((maximum - minimum) / standard_deviation))
            edges = [minimum + index * standard_deviation for index in range(count + 1)]
            if edges[-1] < maximum:
                edges.append(minimum + (count + 1) * standard_deviation)
            if any(left >= right for left, right in zip(edges, edges[1:])):
                raise ValueError("standard deviation is too small to represent bin edges")
            histogram_bins = edges

    figure, axes = plt.subplots(figsize=(8, 5))
    axes.hist(values, bins=histogram_bins, edgecolor="black")
    axes.set_title("DC voltage measurements")
    axes.set_xlabel("Voltage (V)")
    axes.set_ylabel("Count")
    axes.grid(alpha=0.3)
    figure.tight_layout()
    figure.savefig(output, dpi=150)
    plt.close(figure)


def main() -> int:
    """Analyze a voltage text file."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "input",
        type=Path,
        help="text file saved by voltage-measure (use the printed filename)",
    )
    parser.add_argument(
        "-b",
        "--bins",
        type=int,
        default=None,
        help="number of histogram bins (default: bin width is one standard deviation)",
    )
    parser.add_argument(
        "--grouped",
        action="store_true",
        help="analyze five consecutive groups (requires at least 50 readings)",
    )
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=None,
        help="histogram PNG (default: results/INPUT_histogram.png)",
    )
    args = parser.parse_args()
    if args.bins is not None and args.bins < 1:
        parser.error("--bins must be at least 1")

    values = read_voltage_file(args.input)
    if args.grouped and len(values) < 50:
        parser.error("--grouped requires at least 50 readings")
    mean, standard_deviation = calculate(values)
    output = args.output or RESULTS_DIR / f"{args.input.stem}_histogram.png"
    output.parent.mkdir(parents=True, exist_ok=True)
    save_histogram(values, output, args.bins)

    print(f"Measurements      : {len(values)}")
    print(f"Mean voltage      : {mean:.12g} V")
    print(f"Standard deviation: {standard_deviation:.12g} V")
    print(f"Histogram saved   : {output}")
    if args.grouped:
        group_means, group_deviation, group_sizes, group_deviations = calculate_grouped(values)
        print("\nStatistics of five consecutive groups:")
        for index, (group_mean, group_size, group_std) in enumerate(
            zip(group_means, group_sizes, group_deviations), 1
        ):
            print(
                f"  Group {index} ({group_size} readings): "
                f"mean = {group_mean:.12g} V, sample standard deviation = {group_std:.12g} V"
            )
        print(f"Sample standard deviation of group means: {group_deviation:.12g} V")
        within_ss = math.fsum(
            (size - 1) * deviation**2
            for size, deviation in zip(group_sizes, group_deviations)
        )
        between_ss = math.fsum(
            size * (group_mean - mean) ** 2
            for size, group_mean in zip(group_sizes, group_means)
        )
        total_ss = within_ss + between_ss
        pooled_std = math.sqrt(within_ss / (len(values) - len(group_sizes)))
        reconstructed_std = math.sqrt(total_ss / (len(values) - 1))
        average_group_std = statistics.mean(group_deviations)
        print(f"Average within-group standard deviation: {average_group_std:.12g} V")
        print(f"Pooled within-group standard deviation: {pooled_std:.12g} V")
        print(f"Overall standard deviation from groups: {reconstructed_std:.12g} V")
        if total_ss:
            print(f"Within-group variation: {100 * within_ss / total_ss:.6g}% of total")
            print(f"Between-group variation: {100 * between_ss / total_ss:.6g}% of total")
        else:
            print("Within/between-group variation percentages: undefined (no variation)")
        overall_uncertainty = standard_deviation / math.sqrt(len(values))
        print(
            f"Type A standard uncertainty, s/sqrt(N), N = {len(values)} total readings: "
            f"{overall_uncertainty:.12g} V"
        )
        group_mean_uncertainty = math.sqrt(
            between_ss / ((len(group_sizes) - 1) * len(values))
        )
        print(
            "Overall type A standard uncertainty estimate from group means: "
            f"{group_mean_uncertainty:.12g} V"
        )
        group_mean_ratio = (
            f"{group_deviation / overall_uncertainty:.12g}"
            if overall_uncertainty != 0
            else "undefined (overall value is zero)"
        )
        print(f"Group-means STD / overall s/sqrt(N): {group_mean_ratio}")
        if len(set(group_sizes)) == 1:
            print("IID benchmark: group-means STD ~ sqrt(5) * overall type A uncertainty")
        print("Type A uncertainty interpretation depends on independence and process stability.")
        print("Group type A uncertainties compared with the overall estimate:")
        for index, (group_size, group_std) in enumerate(
            zip(group_sizes, group_deviations), 1
        ):
            group_uncertainty = group_std / math.sqrt(group_size)
            ratio = (
                f"{group_uncertainty / overall_uncertainty:.12g}"
                if overall_uncertainty != 0
                else "undefined (overall value is zero)"
            )
            print(
                f"  Group {index}: s/sqrt({group_size}) = {group_uncertainty:.12g} V, "
                f"ratio to overall = {ratio}"
            )
            scale = math.sqrt(len(values) / group_size)
            expected = scale * overall_uncertainty
            if expected:
                relative_difference = f"{100 * (group_uncertainty / expected - 1):+.6g}%"
            else:
                relative_difference = "undefined (expected value is zero)"
            print(
                f"    Expected sqrt({len(values)}/{group_size}) * overall = "
                f"{expected:.12g} V; relative difference = {relative_difference}"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
