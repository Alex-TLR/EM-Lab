# Electrical measurements

An installable tool for USB instrument discovery, repeated DC voltage
measurements, text-file storage, statistics, and a PNG histogram.

This folder does not import or modify D4Temp.

## Requirements

- Python 3.9 or newer
- A USBTMC-compatible instrument or an Nvis 622 Hall measurement unit

Install:

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install .
```

The Python import package is named `measurement` (formerly
`voltage_measurement`). After updating an existing installation, reinstall the
package to update its command entry points and change any old Python imports.

Linux users may need a udev rule that gives their user access to the USB
instrument.

## Commands

Find USB VISA instruments and Nvis 622 units on serial ports:

```bash
voltage-scan
```

The scanner opens every detected serial port at 9600 baud and sends the Nvis
identification command, so other serial equipment may be affected. A
nonresponding port can take up to one second; access errors are printed.
To list VISA resources and serial ports without sending identification commands,
use `voltage-scan --no-idn`. Serial ports listed this way are not identified as
Nvis devices. Discovery does not change how `hall-measure` connects: provide
its serial port explicitly.

Scan for a connected USB instrument and take 100 measurements (the default):

```bash
voltage-measure
```

If multiple instruments are found, the script prompts you to select one. You
can also provide a resource directly and override the count:

```bash
voltage-measure "USB0::2391::45848::SERIAL::0::INSTR" -n 20
```

By default, VISA measurements are saved in `results/` under the current working
directory, which is created if needed. Use `-i 0.5` for a 0.5 second interval
and `-o my_measurements.txt` to choose a different output path.

For an Agilent/Keysight 34450A, select the measurement speed with `--mode S`
(slow), `--mode M` (medium), or `--mode F` (fast):

```bash
voltage-measure --mode M
```

To also request a fixed DC voltage range, provide its value in volts:

```bash
voltage-measure --mode M --range 10
```

Use `--range AUTO` for automatic ranging. The instrument may choose a supported
range above the requested value. The requested mode and range are recorded in
the output file. When neither option is supplied, the existing instrument
configuration behavior is unchanged. If the instrument reports that a
configuration is unsupported, measurement stops with its error message.
These settings are intended for the 34450A; other instruments may not support
them. The interval is an additional pause between readings, not the
instrument's measurement speed.

For a connected 34450A, Python callers can use
`measurement.visa_voltage.get_34450a_dc_voltage_ranges(resource)` to
identify the instrument and obtain its nominal DC voltage ranges. The ranges
are model-specific reference data, not a list queried from the instrument;
see the [PyMeasure 34450A driver](https://pymeasure.readthedocs.io/en/latest/api/instruments/agilent/agilent34450A.html)
for the range values. This check does not change the instrument settings.

For the Nvis 622 Hall measurement unit, use the separate `hall-measure`
command and specify its serial port:

```bash
hall-measure /dev/ttyACM0 -n 20
```

On Windows, use its COM port instead. The Nvis 622 sends Hall voltage in mV;
the tool converts it to volts. Each output row also includes probe current (mA),
heater current (mA), and temperature (degrees C), with column names indicating
the units. These values are also printed for each reading. Voltage analysis
reads the voltage column from both Hall and VISA files.
The automatic VISA scan in `voltage-measure` does not find serial ports.
`--mode` and `--range` are not
available for the Nvis 622. Hall readings default to
`results/hall_YYYYMMDD_HHMMSS.txt`; `-i` and
`-o` work as with `voltage-measure`.
The earlier `voltage-measure --instrument nvis622` form remains available.
The VISA and Nvis instrument modules are independent; shared measurement file
handling is provided by `measurement.measurement_common`.

For a Voltech PM1000+ connected through its USB peripheral port, record the
results currently selected on the analyzer:

```bash
power-measure -n 20 -i 1
```

The command finds USB VISA resources or accepts one as its first argument.
It checks the instrument identity and adds watts to the display selection if
necessary, without clearing the other selected results. It saves the analyzer's
field labels and raw values as timestamped, tab-separated rows in
`results/power_YYYYMMDD_HHMMSS.txt`; use `-o` to choose another file. If the
selection changes during a run, recording stops rather than mislabeling data.
Previously recorded rows remain in the file. The analyzer updates its results
approximately every 0.5 seconds, so faster polling can repeat values.
These power files are not input to `voltage-analyze`.

### Live PM1000+ trends

Connect the analyzer to its USB peripheral port and select RMS voltage
(`Vrms`) and RMS current (`Arms`) on the analyzer. From this directory, run:

```bash
python measure_power.py --live -n 100 -i 1
```

Or, after installing or reinstalling the package, use:

```bash
power-measure --live -n 100 -i 1
```

- `--live` opens a window with separately scaled plots for power (W), RMS
  voltage (V), and RMS current (A), against elapsed time in seconds.
- `-n 100` records 100 readings (the default). Measurement then stops, and the
  plot remains open until you close it.
- `-i 1` waits one second between readings (the default). Communication and
  plotting add time, so this is not an exact sampling period.
- `-o path/to/file.txt` optionally chooses the output file. Existing files at
  that path are overwritten. Without it, readings go to the `results/` file
  described above.

The command scans for USB VISA instruments unless a resource is supplied as
the first argument. It adds watts to the analyzer's selection if necessary and
saves **all** selected values, not just the three plotted values. A graphical
Matplotlib backend is required. Closing the window before the requested count,
changing the analyzer's selection, or encountering an invalid plotted value
stops the run with an error; already saved readings remain in the file.

These are measurement trends, not instantaneous signal waveforms. The analyzer
updates results approximately every 0.5 seconds, so faster polling can repeat
values. Run `python measure_power.py --help` for the available options.

On Linux, USB access permissions may be needed for the PM1000+ (USB vendor
`abcd`, product `03e8`). Temporary device permission changes are lost on
disconnect. The PM1000+ uses line-feed termination, which the power command
sets automatically.

Use the filename printed by a voltage or Hall measurement command to calculate the mean and
sample standard deviation and save a histogram. For example:

```bash
voltage-analyze results/voltage_20261130_163154.txt
```

Replace the example filename with the one printed after your measurement.
By default, the histogram bin width is one sample standard deviation; for
identical readings (or a single reading), it uses one bin instead. Use `-b 20`
to select 20 histogram bins. Histograms are saved in `results/` by default;
use `-o` to choose a different path. Re-running the command overwrites the
corresponding histogram PNG. Existing files are not moved automatically.

For at least 50 readings, add `--grouped` to calculate the mean and sample
standard deviation of each of five consecutive groups, and the sample
standard deviation of the five means:

```bash
voltage-analyze results/voltage_20261130_163154.txt --grouped
```

All readings are used: if the total is not divisible by five, the first groups
contain one extra reading. The within-group standard deviations describe the
spread of individual readings; their average and the pooled within-group
standard deviation are reported separately from the sample standard deviation
of the five group means. For independent readings from a stable distribution,
the within-group standard deviations are approximately the overall standard
deviation.

The report reconstructs the overall sample variance exactly (apart from
rounding) as
`[sum((n_i - 1) * s_i**2) + sum(n_i * (mean_i - mean)**2)] / (N - 1)`.
It also reports the within-group and between-group shares of the total sum of
squares. These shares are descriptive and do not establish the cause of
differences between groups; they are undefined when there is no variation.

The direct type A standard uncertainty of the overall mean is `s/sqrt(N)`,
where `s` is the sample standard deviation of all readings. For each group,
the report compares its type A standard uncertainty, `s_i/sqrt(n_i)`, with
`sqrt(N/n_i) * s/sqrt(N)`, and reports their signed relative difference as a
percentage of the latter. For 1,000 readings in five groups of 200 this is
`s_i/sqrt(200)` compared with `sqrt(5) * s/sqrt(1000)`. These are equal only
when `s_i = s`; they are approximately equal when the group and overall
standard deviations are similar. The displayed difference is not a statistical
test or a prescribed acceptance criterion. It is undefined when the comparison
value is zero.

The sample standard deviation of the five group means is a different quantity:
for five equal groups of size `n`, it estimates the spread of a mean of `n`
readings, not that of the overall mean. Under independent, identically
distributed readings, it is approximately `sqrt(5)` times the overall type A
uncertainty; dividing it by `sqrt(5)` gives another estimate of the overall
uncertainty. This relationship is approximate, not an identity: five groups
provide a noisy estimate.

The report also gives the group-means-based overall uncertainty estimate. For
possibly unequal group sizes it is
`sqrt(sum(n_i * (mean_i - mean)**2) / ((5 - 1) * N))`, which reduces to the
group-means sample standard deviation divided by `sqrt(5)` for equal groups.
The displayed ratio of group-means standard deviation to direct overall
uncertainty is the observed ratio, not a fixed `sqrt(5)`. Ratios are undefined
if the direct overall uncertainty is zero.

Type A uncertainty interpretations depend on independence and stability.
The groups are consecutive, not randomly shuffled: drift or correlated
readings can make these estimates differ substantially or unreliable, and
within-group standard deviations can be smaller than the overall spread.

## Measurement rounding

The measurement-independent `measurement.rounding.round_measurement`
function accepts a mean and its uncertainty and is intended to return the
rounded pair. Rounding rules have not yet been defined, so it currently raises
`NotImplementedError`; existing measurement and analysis output is unchanged.

## Run without installing the package

From the source directory, install the dependencies if needed:

```bash
python -m pip install -r requirements.txt
```

Then run the scripts directly:

```bash
python scan_instruments.py
python measure_voltage.py
python measure_hall.py /dev/ttyACM0
python measure_power.py
python analyze.py results/your_file.txt --grouped
```

## Sharing

Build a wheel and source distribution:

```bash
python -m pip install build
python -m build
```

Share the wheel in `dist/`; the recipient can install it with:

```bash
python -m pip install voltage_measurement-0.2.0-py3-none-any.whl
```

The distributions do not include files in `results/`. Installable dependencies
are specified in `pyproject.toml`; a compatible USB instrument and Linux USB
permissions are still needed for measurements.
