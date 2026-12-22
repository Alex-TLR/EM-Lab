"""Tests that do not require a connected instrument."""

import io
import math
import random
import subprocess
import sys
import tempfile
import types
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from measurement.analyze import calculate, calculate_grouped, save_histogram
from measurement import measure_hall as hall_cli
from measurement import measure_power as power_cli
from measurement import measure_voltage as measure_cli
from measurement import scan_instruments as scan_cli
from measurement.nvis_hall_probe import measure_nvis_voltage
from measurement.live_power_plot import LivePowerPlot
from measurement.pm1000_power import measure_power
from measurement.rounding import round_measurement
from measurement.visa_voltage import (
    get_34450a_dc_voltage_ranges,
    measure_voltage,
    read_voltage_file,
    scan_usb,
)


class FakeInstrument:
    def __init__(self, values=(), error='0,"No error"'):
        self.values = iter(values)
        self.error = error
        self.timeout = None
        self.writes = []
        self.closed = False

    def query(self, command):
        if command == "*IDN?":
            return "FAKE,DMM,123,1.0"
        if command == "READ?":
            return str(next(self.values))
        if command == "SYST:ERR?":
            return self.error
        raise AssertionError(command)

    def write(self, command):
        self.writes.append(command)

    def close(self):
        self.closed = True


class FakeManager:
    def __init__(self, resources, devices):
        self.resources = resources
        self.devices = devices
        self.closed = False

    def list_resources(self):
        return self.resources

    def open_resource(self, resource):
        return self.devices[resource]

    def close(self):
        self.closed = True


class FakeSerial:
    def __init__(self, replies):
        self.replies = iter(replies)
        self.writes = []
        self.closed = False
        self.dtr = None
        self.rts = None
        self.port = None

    def open(self):
        self.opened = True

    def write(self, data):
        self.writes.append(data)

    def read_until(self, terminator, size):
        return next(self.replies)

    def close(self):
        self.closed = True


class VoltageToolTests(unittest.TestCase):
    def test_instrument_modules_import_independently(self):
        cases = (
            ("measurement.nvis_hall_probe", "measurement.visa_voltage"),
            ("measurement.measure_hall", "measurement.visa_voltage"),
            ("measurement.visa_voltage", "measurement.nvis_hall_probe"),
        )
        for module, blocked_module in cases:
            with self.subTest(module=module):
                subprocess.run(
                    [
                        sys.executable,
                        "-c",
                        "import importlib, sys; "
                        f"sys.modules[{blocked_module!r}] = None; "
                        f"importlib.import_module({module!r})",
                    ],
                    cwd=ROOT,
                    check=True,
                    capture_output=True,
                    text=True,
                )

    def install_pyvisa(self, manager):
        module = types.ModuleType("pyvisa")
        module.ResourceManager = lambda _backend: manager
        return patch.dict(sys.modules, {"pyvisa": module})

    def install_serial(self, device):
        module = types.ModuleType("serial")
        module.Serial = lambda **_kwargs: device
        return patch.dict(sys.modules, {"serial": module})

    def test_nvis_reads_hall_voltage_and_converts_millivolts(self):
        device = FakeSerial([b"d\r\n", b"9.04:309.8:267.6:30.8\r\n",
                             b"8:-2.5:0:20\n"])
        sleeps = []
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "readings.txt"
            console = io.StringIO()
            with self.install_serial(device), redirect_stdout(console):
                values = measure_nvis_voltage(
                    "/dev/ttyACM0", 2, 0.25, output, sleep=sleeps.append,
                )
            self.assertEqual(console.getvalue().splitlines(), [
                "1/2: 0.3098 V, probe current: 9.04 mA, heater current: 267.6 mA, temperature: 30.8 C",
                "2/2: -0.0025 V, probe current: 8 mA, heater current: 0 mA, temperature: 20 C",
            ])
            self.assertEqual(read_voltage_file(output), values)
            self.assertIn("# measurement: Hall voltage\n", output.read_text())
            lines = [line for line in output.read_text().splitlines() if not line.startswith("#")]
            self.assertEqual(
                lines[0],
                "timestamp_utc\tvoltage_v\tprobe_current_ma\theater_current_ma\ttemperature_c",
            )
            self.assertEqual(lines[1].split("\t")[1:], ["0.3098", "9.04", "267.6", "30.8"])
            self.assertEqual(lines[2].split("\t")[1:], ["-0.0025", "8", "0", "20"])
            result = subprocess.run(
                [sys.executable, str(ROOT / "analyze.py"), str(output)],
                cwd=directory, check=True, capture_output=True, text=True,
            )
            self.assertIn("Measurements      : 2", result.stdout)
            self.assertTrue((Path(directory) / "results" / "readings_histogram.png").is_file())
        self.assertEqual(values, [0.3098, -0.0025])
        self.assertEqual(device.writes, [b"c", b"a", b"a"])
        self.assertEqual(sleeps, [0.25])
        self.assertEqual(device.port, "/dev/ttyACM0")
        self.assertFalse(device.dtr)
        self.assertFalse(device.rts)
        self.assertTrue(device.closed)

    def test_voltage_reader_rejects_malformed_hall_rows(self):
        header = "timestamp_utc\tvoltage_v\tprobe_current_ma\theater_current_ma\ttemperature_c\n"
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "hall.txt"
            for row in ("time\t0.3\t9\t20\n", "time\t0.3\tbad\t20\t30\n"):
                with self.subTest(row=row):
                    source.write_text(header + row)
                    with self.assertRaises(ValueError):
                        read_voltage_file(source)

    def test_nvis_rejects_bad_handshake_without_overwriting(self):
        for reply in (b"", b"d", b"x\r\n"):
            with self.subTest(reply=reply), tempfile.TemporaryDirectory() as directory:
                device = FakeSerial([reply])
                output = Path(directory) / "readings.txt"
                output.write_text("existing data")
                with self.install_serial(device), self.assertRaisesRegex(
                    RuntimeError, "identification failed"
                ):
                    measure_nvis_voltage("/dev/ttyACM0", 1, 0, output)
                self.assertEqual(device.writes, [b"c"])
                self.assertEqual(output.read_text(), "existing data")
                self.assertTrue(device.closed)

    def test_nvis_rejects_invalid_or_incomplete_readings(self):
        for reply in (b"1:2:3:4", b"1:2:3\n", b"1:nan:3:4\n", b"1:x:3:4\n"):
            with self.subTest(reply=reply), tempfile.TemporaryDirectory() as directory:
                device = FakeSerial([b"d\r\n", reply])
                with self.install_serial(device), self.assertRaisesRegex(
                    RuntimeError, "Nvis 622 reading"
                ):
                    measure_nvis_voltage("/dev/ttyACM0", 1, 0, Path(directory) / "out")
                self.assertTrue(device.closed)

    def test_scan_returns_only_usb_resources(self):
        device = FakeInstrument()
        manager = FakeManager(
            ("USB0::1::2::3::INSTR", "GPIB0::22::INSTR"),
            {"USB0::1::2::3::INSTR": device},
        )
        with self.install_pyvisa(manager):
            result = scan_usb(backend="@other")

        self.assertEqual(result, [("USB0::1::2::3::INSTR", "FAKE,DMM,123,1.0")])
        self.assertTrue(device.closed)
        self.assertTrue(manager.closed)

    def test_scan_nvis_probes_serial_ports_and_reports_access_errors(self):
        serial_module = types.ModuleType("serial")
        tools_module = types.ModuleType("serial.tools")
        ports_module = types.ModuleType("serial.tools.list_ports")
        ports_module.comports = lambda: [
            types.SimpleNamespace(device=name) for name in ("nvis", "other", "busy")
        ]
        tools_module.list_ports = ports_module
        devices = {
            "nvis": FakeSerial([b"d\r\n"]),
            "other": FakeSerial([b"other\n"]),
            "busy": FakeSerial([]),
        }
        errors = io.StringIO()
        with (
            patch.dict(sys.modules, {
                "serial": serial_module,
                "serial.tools": tools_module,
                "serial.tools.list_ports": ports_module,
            }),
            patch.object(scan_cli, "_create_nvis_serial", side_effect=lambda name, _: devices[name]),
            patch.object(devices["busy"], "open", side_effect=OSError("port busy")),
            redirect_stderr(errors),
        ):
            result = scan_cli.scan_nvis()
        self.assertEqual(result, [("nvis", "Nvis 622 (matching identification response)")])
        self.assertEqual(devices["nvis"].writes, [b"c"])
        self.assertEqual(devices["other"].writes, [b"c"])
        self.assertTrue(all(device.closed for device in devices.values()))
        self.assertIn("busy", errors.getvalue())
        self.assertIn("port busy", errors.getvalue())

    def test_scan_nvis_without_identification_does_not_open_ports(self):
        serial_module = types.ModuleType("serial")
        tools_module = types.ModuleType("serial.tools")
        ports_module = types.ModuleType("serial.tools.list_ports")
        ports_module.comports = lambda: [types.SimpleNamespace(device="port1")]
        tools_module.list_ports = ports_module
        with (
            patch.dict(sys.modules, {
                "serial": serial_module,
                "serial.tools": tools_module,
                "serial.tools.list_ports": ports_module,
            }),
            patch.object(scan_cli, "_create_nvis_serial") as create_port,
        ):
            result = scan_cli.scan_nvis(identify=False)
        self.assertEqual(result, [("port1", "serial port (not identified)")])
        create_port.assert_not_called()

    def test_scan_cli_searches_both_types_and_respects_no_idn(self):
        for no_idn in (False, True):
            with (
                self.subTest(no_idn=no_idn),
                patch.object(scan_cli, "scan_usb", return_value=[("usb", "VISA")]) as visa,
                patch.object(scan_cli, "scan_nvis", return_value=[("serial", "Nvis")]) as nvis,
                patch.object(sys, "argv", ["voltage-scan"] + (["--no-idn"] if no_idn else [])),
                redirect_stdout(io.StringIO()) as output,
            ):
                self.assertEqual(scan_cli.main(), 0)
                visa.assert_called_once_with(identify=not no_idn)
                nvis.assert_called_once_with(identify=not no_idn)
                self.assertIn("usb", output.getvalue())
                self.assertIn("serial", output.getvalue())

    def test_34450a_ranges_require_matching_instrument(self):
        cases = (
            ("Agilent Technologies,34450A,123,1.0", True),
            ("Keysight Technologies,34450A,123,1.0", True),
            ("Keysight Technologies,EDU34450A,123,1.0", False),
            ("Other,34450A,123,1.0", False),
            ("34450A", False),
        )
        for identity, supported in cases:
            with self.subTest(identity=identity):
                device = FakeInstrument()
                manager = FakeManager((), {"USB0::TEST": device})
                with self.install_pyvisa(manager), patch.object(
                    device, "query", return_value=identity
                ) as query:
                    if supported:
                        self.assertEqual(
                            get_34450a_dc_voltage_ranges("USB0::TEST", timeout_ms=1234),
                            (0.1, 1.0, 10.0, 100.0, 1000.0),
                        )
                    else:
                        with self.assertRaises(RuntimeError):
                            get_34450a_dc_voltage_ranges("USB0::TEST", timeout_ms=1234)
                query.assert_called_once_with("*IDN?")
                self.assertEqual(device.timeout, 1234)
                self.assertEqual(device.writes, [])
                self.assertTrue(device.closed)
                self.assertTrue(manager.closed)

    def test_34450a_range_check_closes_resources_on_query_failure(self):
        device = FakeInstrument()
        manager = FakeManager((), {"USB0::TEST": device})
        with self.install_pyvisa(manager), patch.object(
            device, "query", side_effect=OSError("communication failed")
        ), self.assertRaisesRegex(OSError, "communication failed"):
            get_34450a_dc_voltage_ranges("USB0::TEST")
        self.assertTrue(device.closed)
        self.assertTrue(manager.closed)

    def test_scan_uses_usb_enumerator_without_scanning_other_interfaces(self):
        resource = "USB0::1::2::3::INSTR"
        device = FakeInstrument()
        manager = FakeManager((), {resource: device})
        pyvisa_py = types.ModuleType("pyvisa_py")
        pyvisa_py.__path__ = []
        usb_module = types.ModuleType("pyvisa_py.usb")
        usb_module.USBInstrSession = types.SimpleNamespace(
            list_resources=lambda: [resource]
        )
        with (
            self.install_pyvisa(manager),
            patch.dict(
                sys.modules,
                {"pyvisa_py": pyvisa_py, "pyvisa_py.usb": usb_module},
            ),
            patch.object(
                manager,
                "list_resources",
                side_effect=AssertionError("generic interface scan should be skipped"),
            ),
        ):
            result = scan_usb()

        self.assertEqual(result, [(resource, "FAKE,DMM,123,1.0")])
        self.assertTrue(device.closed)
        self.assertTrue(manager.closed)

    def test_measure_writes_readable_text_file(self):
        device = FakeInstrument([1.0, 1.2, 1.4])
        manager = FakeManager(("USB0::TEST",), {"USB0::TEST": device})
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "measurements.txt"
            console = io.StringIO()
            with self.install_pyvisa(manager), redirect_stdout(console):
                values = measure_voltage(
                    "USB0::TEST",
                    3,
                    0,
                    output,
                    sleep=lambda _seconds: None,
                )
            loaded = read_voltage_file(output)

        self.assertEqual(console.getvalue().splitlines(), [
            "1/3: 1 V", "2/3: 1.2 V", "3/3: 1.4 V",
        ])
        self.assertEqual(values, [1.0, 1.2, 1.4])
        self.assertEqual(loaded, values)
        self.assertEqual(device.writes, ["*RST", "CONF:VOLT:DC"])
        self.assertTrue(device.closed)

    def test_measure_sets_speed_and_records_mode(self):
        for mode, speed in (("s", "SLOW"), ("M", "MED"), ("F", "FAST")):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as directory:
                device = FakeInstrument([1.2])
                manager = FakeManager((), {"USB0::TEST": device})
                output = Path(directory) / "measurements.txt"
                with self.install_pyvisa(manager):
                    values = measure_voltage(
                        "USB0::TEST", 1, 0, output,
                        mode=mode, sleep=lambda _seconds: None,
                    )
                self.assertEqual(values, [1.2])
                self.assertEqual(read_voltage_file(output), values)
                self.assertIn(f"# measurement mode: {mode.upper()}\n", output.read_text())
                self.assertEqual(
                    device.writes,
                    ["*RST", "*CLS", f"CONF:VOLT:DC AUTO,{speed}"],
                )

    def test_measure_configures_requested_range_with_or_without_mode(self):
        cases = [
            (10, "M", "CONF:VOLT:DC 10.0,MED", "10.0"),
            ("0.1", None, "CONF:VOLT:DC 0.1", "0.1"),
            ("auto", "F", "CONF:VOLT:DC AUTO,FAST", "AUTO"),
        ]
        for voltage_range, mode, command, metadata in cases:
            with self.subTest(voltage_range=voltage_range, mode=mode):
                with tempfile.TemporaryDirectory() as directory:
                    device = FakeInstrument([1.2])
                    manager = FakeManager((), {"USB0::TEST": device})
                    output = Path(directory) / "measurements.txt"
                    with self.install_pyvisa(manager):
                        values = measure_voltage(
                            "USB0::TEST", 1, 0, output,
                            mode=mode, voltage_range=voltage_range,
                            sleep=lambda _seconds: None,
                        )
                    self.assertEqual(device.writes, ["*RST", "*CLS", command])
                    self.assertIn(f"# requested voltage range: {metadata}\n", output.read_text())
                    self.assertEqual(read_voltage_file(output), values)

    def test_measure_rejects_invalid_ranges_before_connecting(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "measurements.txt"
            for value in ("bad", 0, -1, "nan", "inf"):
                with self.subTest(value=value), self.assertRaisesRegex(
                    ValueError, "voltage range must be"
                ):
                    measure_voltage("USB0::TEST", 1, 0, output, voltage_range=value)
            self.assertFalse(output.exists())

    def test_measure_rejects_bad_mode_and_instrument_error(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "measurements.txt"
            with self.assertRaisesRegex(ValueError, "mode must be"):
                measure_voltage("USB0::TEST", 1, 0, output, mode="invalid")
            device = FakeInstrument(error='-113,"Undefined header"')
            manager = FakeManager((), {"USB0::TEST": device})
            with self.install_pyvisa(manager), self.assertRaisesRegex(
                RuntimeError, "Undefined header"
            ):
                measure_voltage(
                    "USB0::TEST", 1, 0, output,
                    mode="S", sleep=lambda _seconds: None,
                )
            self.assertFalse(output.exists())
            self.assertTrue(device.closed)
            self.assertTrue(manager.closed)

    def test_measure_rejects_unsupported_range_without_overwriting_output(self):
        device = FakeInstrument(error='-222,"Data out of range"')
        manager = FakeManager((), {"USB0::TEST": device})
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "measurements.txt"
            output.write_text("existing data")
            with self.install_pyvisa(manager), self.assertRaisesRegex(
                RuntimeError, "possibly unsupported.*Data out of range"
            ):
                measure_voltage(
                    "USB0::TEST", 1, 0, output,
                    voltage_range=1000, sleep=lambda _seconds: None,
                )
            self.assertEqual(output.read_text(), "existing data")
        self.assertTrue(device.closed)
        self.assertTrue(manager.closed)

    def test_calculate_mean_and_sample_standard_deviation(self):
        mean, standard_deviation = calculate([1.0, 2.0, 3.0])
        self.assertEqual(mean, 2.0)
        self.assertEqual(standard_deviation, 1.0)

    def test_measurement_rounding_reports_missing_rules(self):
        with self.assertRaisesRegex(NotImplementedError, "rounding rules have not been defined"):
            round_measurement(1.234, 0.056)

    def test_grouped_statistics_use_consecutive_groups(self):
        means, deviation, sizes, deviations = calculate_grouped(list(range(100)))
        self.assertEqual(means, [9.5, 29.5, 49.5, 69.5, 89.5])
        self.assertEqual(sizes, [20] * 5)
        for group_deviation in deviations:
            self.assertAlmostEqual(group_deviation, math.sqrt(35))
        self.assertAlmostEqual(deviation, 31.622776601683793)
        means, _, sizes, _ = calculate_grouped(list(range(1000)))
        self.assertEqual(means, [99.5, 299.5, 499.5, 699.5, 899.5])
        self.assertEqual(sizes, [200] * 5)
        means, _, sizes, deviations = calculate_grouped(list(range(53)))
        self.assertEqual(sizes, [11, 11, 11, 10, 10])
        self.assertEqual(means, [5, 16, 27, 37.5, 47.5])
        for group_deviation in deviations[:3]:
            self.assertAlmostEqual(group_deviation, math.sqrt(11))
        for group_deviation in deviations[3:]:
            self.assertAlmostEqual(group_deviation, math.sqrt(110 / 12))
        self.assertEqual(
            calculate_grouped([2.0] * 50), ([2.0] * 5, 0.0, [10] * 5, [0.0] * 5)
        )
        with self.assertRaisesRegex(ValueError, "at least 50"):
            calculate_grouped(list(range(49)))

    def test_grouped_cli_reports_comparisons_and_rejects_other_counts(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "reading.txt"
            source.write_text(
                "timestamp_utc\tvoltage_v\n"
                + "".join(f"time\t{value}\n" for value in range(100))
            )
            command = [sys.executable, str(ROOT / "analyze.py"), str(source)]
            normal = subprocess.run(
                command, cwd=root, check=True, capture_output=True, text=True
            )
            self.assertNotIn("Group 1 (", normal.stdout)
            grouped = subprocess.run(
                command + ["--grouped"], cwd=root, check=True, capture_output=True, text=True
            )
            self.assertIn(
                "Group 1 (20 readings): mean = 9.5 V, sample standard deviation = 5.9160797831 V",
                grouped.stdout,
            )
            self.assertIn("Group 5 (20 readings): mean = 89.5 V", grouped.stdout)
            self.assertIn("Sample standard deviation of group means: 31.6227766017 V", grouped.stdout)
            lines = dict(
                line.split(": ", 1) for line in grouped.stdout.splitlines()
                if ": " in line
            )
            pooled = float(
                lines["Pooled within-group standard deviation"].removesuffix(" V")
            )
            reconstructed = float(
                lines["Overall standard deviation from groups"].removesuffix(" V")
            )
            within_percent = float(
                lines["Within-group variation"].removesuffix("% of total")
            )
            between_percent = float(
                lines["Between-group variation"].removesuffix("% of total")
            )
            self.assertAlmostEqual(pooled, math.sqrt(35), places=10)
            self.assertAlmostEqual(reconstructed, math.sqrt(10100 / 12), places=10)
            self.assertAlmostEqual(within_percent, 100 * 3325 / 83325, places=5)
            self.assertAlmostEqual(between_percent, 100 * 80000 / 83325, places=4)
            self.assertNotIn("s/sqrt(10), as specified in the assignment", grouped.stdout)
            comparison = float(
                lines["Type A standard uncertainty, s/sqrt(N), N = 100 total readings"].removesuffix(" V")
            )
            self.assertAlmostEqual(comparison, math.sqrt(10100 / 1200), places=10)
            group_uncertainty = float(
                lines["Overall type A standard uncertainty estimate from group means"].removesuffix(" V")
            )
            self.assertAlmostEqual(group_uncertainty, math.sqrt(1000 / 5), places=10)
            self.assertAlmostEqual(
                float(lines["Group-means STD / overall s/sqrt(N)"]),
                math.sqrt(1000) / comparison,
                places=10,
            )
            self.assertAlmostEqual(
                float(lines["Average within-group standard deviation"].removesuffix(" V")),
                math.sqrt(35),
                places=10,
            )
            comparisons = [
                line for line in grouped.stdout.splitlines()
                if "s/sqrt(20) =" in line
            ]
            self.assertEqual(len(comparisons), 5)
            group_value = float(comparisons[0].split(" = ")[1].split(" V")[0])
            ratio = float(comparisons[0].split("ratio to overall = ")[1])
            self.assertAlmostEqual(group_value, math.sqrt(35 / 20), places=10)
            self.assertAlmostEqual(ratio, math.sqrt(35 / 20) / comparison, places=10)
            expected_lines = [
                line for line in grouped.stdout.splitlines()
                if "Expected sqrt(100/20)" in line
            ]
            self.assertEqual(len(expected_lines), 5)
            expected_value = float(expected_lines[0].split(" = ")[1].split(" V")[0])
            relative_difference = float(expected_lines[0].split("relative difference = ")[1][:-1])
            self.assertAlmostEqual(expected_value, math.sqrt(5) * comparison, places=10)
            self.assertAlmostEqual(
                relative_difference, 100 * (group_value / expected_value - 1), places=4
            )
            self.assertNotIn("SEM", grouped.stdout)
            self.assertNotIn("For independent measurements", grouped.stdout)
            source.write_text("timestamp_utc\tvoltage_v\nnow\t1\n")
            output = root / "results" / "reading_histogram.png"
            original = output.read_bytes()
            invalid = subprocess.run(
                command + ["--grouped"], cwd=root, capture_output=True, text=True
            )
            self.assertNotEqual(invalid.returncode, 0)
            self.assertIn("requires at least 50 readings", invalid.stderr)
            self.assertEqual(output.read_bytes(), original)

    def test_grouped_cli_unequal_sizes_and_type_a_uncertainty(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "reading.txt"
            source.write_text("".join(f"time\t{value}\n" for value in range(53)))
            result = subprocess.run(
                [sys.executable, str(ROOT / "analyze.py"), str(source), "--grouped"],
                cwd=root,
                check=True,
                capture_output=True,
                text=True,
            )
            self.assertIn(
                "Group 1 (11 readings): mean = 5 V, sample standard deviation = 3.31662479036 V",
                result.stdout,
            )
            self.assertIn(
                "Group 5 (10 readings): mean = 47.5 V, sample standard deviation = 3.0276503541 V",
                result.stdout,
            )
            label = "Type A standard uncertainty, s/sqrt(N), N = 53 total readings"
            line = next(line for line in result.stdout.splitlines() if line.startswith(label))
            actual = float(line.split(": ")[1].removesuffix(" V"))
            expected = math.sqrt(54 / 12)
            self.assertAlmostEqual(actual, expected, places=10)
            lines = dict(
                line.split(": ", 1) for line in result.stdout.splitlines()
                if ": " in line
            )
            pooled = float(lines["Pooled within-group standard deviation"].removesuffix(" V"))
            overall = float(lines["Overall standard deviation from groups"].removesuffix(" V"))
            self.assertAlmostEqual(pooled, math.sqrt(495 / 48), places=10)
            self.assertAlmostEqual(overall, math.sqrt(53 * 54 / 12), places=10)
            group_uncertainty = float(
                lines["Overall type A standard uncertainty estimate from group means"].removesuffix(" V")
            )
            self.assertAlmostEqual(group_uncertainty, math.sqrt((12402 - 495) / (4 * 53)), places=10)
            within = float(lines["Within-group variation"].removesuffix("% of total"))
            self.assertAlmostEqual(within, 100 * 495 / 12402, places=5)
            self.assertNotIn("Predicted spread for unequal group sizes", result.stdout)
            comparison_lines = [
                line for line in result.stdout.splitlines()
                if "ratio to overall =" in line
            ]
            self.assertEqual(len(comparison_lines), 5)
            self.assertIn("Group 1: s/sqrt(11) = 1 V", comparison_lines[0])
            group_five = float(comparison_lines[4].split(" = ")[1].split(" V")[0])
            self.assertAlmostEqual(group_five, math.sqrt(11 / 12), places=10)
            expected_lines = [
                line for line in result.stdout.splitlines() if "Expected sqrt(" in line
            ]
            self.assertEqual(len(expected_lines), 5)
            self.assertIn("sqrt(53/11)", expected_lines[0])
            self.assertIn("sqrt(53/10)", expected_lines[4])
            expected_five = float(expected_lines[4].split(" = ")[1].split(" V")[0])
            self.assertAlmostEqual(expected_five, math.sqrt(53 / 10) * actual, places=10)

            source.write_text("".join("time\t2\n" for _ in range(53)))
            constant = subprocess.run(
                [sys.executable, str(ROOT / "analyze.py"), str(source), "--grouped"],
                cwd=root,
                check=True,
                capture_output=True,
                text=True,
            )
            self.assertIn("N = 53 total readings: 0 V", constant.stdout)
            self.assertIn(
                "Overall type A standard uncertainty estimate from group means: 0 V",
                constant.stdout,
            )
            self.assertIn(
                "Group-means STD / overall s/sqrt(N): undefined (overall value is zero)",
                constant.stdout,
            )
            self.assertIn(
                "Within/between-group variation percentages: undefined (no variation)",
                constant.stdout,
            )
            self.assertEqual(
                constant.stdout.count("ratio to overall = undefined (overall value is zero)"),
                5,
            )
            self.assertEqual(
                constant.stdout.count("relative difference = undefined (expected value is zero)"),
                5,
            )

    def test_grouped_type_a_uncertainty_for_1000_readings(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "reading.txt"
            values = [
                offset + (-1 if index % 2 else 1)
                for offset in range(5)
                for index in range(200)
            ]
            source.write_text("".join(f"time\t{value}\n" for value in values))
            result = subprocess.run(
                [sys.executable, str(ROOT / "analyze.py"), str(source), "--grouped"],
                cwd=root,
                check=True,
                capture_output=True,
                text=True,
            )
            lines = dict(
                line.split(": ", 1) for line in result.stdout.splitlines()
                if ": " in line
            )
            group_std = float(
                lines["Sample standard deviation of group means"].removesuffix(" V")
            )
            group_uncertainty = float(
                lines["Overall type A standard uncertainty estimate from group means"].removesuffix(" V")
            )
            self.assertAlmostEqual(group_std, math.sqrt(2.5), places=10)
            self.assertAlmostEqual(group_uncertainty, group_std / math.sqrt(5), places=10)
            self.assertAlmostEqual(
                float(lines["Overall standard deviation from groups"].removesuffix(" V")),
                math.sqrt(3000 / 999),
                places=10,
            )
            self.assertGreater(float(lines["Group-means STD / overall s/sqrt(N)"]), 20)
            expected_lines = [
                line for line in result.stdout.splitlines() if "Expected sqrt(" in line
            ]
            self.assertEqual(len(expected_lines), 5)
            self.assertIn("sqrt(1000/200)", expected_lines[0])
            relative_difference = float(expected_lines[0].split("relative difference = ")[1][:-1])
            self.assertAlmostEqual(
                relative_difference, 100 * (math.sqrt(200 / 199) / math.sqrt(3000 / 999) - 1),
                places=4,
            )

            generator = random.Random(3)
            source.write_text(
                "".join(f"time\t{generator.gauss(0, 1)}\n" for _ in range(1000))
            )
            stable = subprocess.run(
                [sys.executable, str(ROOT / "analyze.py"), str(source), "--grouped"],
                cwd=root,
                check=True,
                capture_output=True,
                text=True,
            )
            stable_lines = dict(
                line.split(": ", 1) for line in stable.stdout.splitlines()
                if ": " in line
            )
            overall_std = float(stable_lines["Standard deviation"].removesuffix(" V"))
            average_std = float(
                stable_lines["Average within-group standard deviation"].removesuffix(" V")
            )
            self.assertAlmostEqual(average_std / overall_std, 1, delta=0.02)
            self.assertAlmostEqual(
                float(stable_lines["Group-means STD / overall s/sqrt(N)"]),
                math.sqrt(5),
                delta=0.5,
            )

    def test_histogram_uses_standard_deviation_bin_width_and_overwrites(self):
        from matplotlib.axes import Axes

        values = [1.0, 2.0, 4.0]
        _, standard_deviation = calculate(values)
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "measurements_histogram.png"
            output.write_bytes(b"old histogram")
            with patch.object(Axes, "hist", autospec=True) as hist:
                save_histogram(values, output)
            edges = hist.call_args.kwargs["bins"]
            self.assertLessEqual(edges[0], min(values))
            self.assertGreaterEqual(edges[-1], max(values))
            for left, right in zip(edges, edges[1:]):
                self.assertAlmostEqual(right - left, standard_deviation)
            self.assertEqual(output.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")

    def test_histogram_handles_zero_variation_and_explicit_bin_count(self):
        from matplotlib.axes import Axes

        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "histogram.png"
            with patch.object(Axes, "hist", autospec=True) as hist:
                save_histogram([2.0, 2.0], output)
                self.assertEqual(hist.call_args.kwargs["bins"], 1)
                save_histogram([1.0, 2.0], output, 20)
                self.assertEqual(hist.call_args.kwargs["bins"], 20)

    def test_measure_cli_scans_and_uses_defaults_for_one_instrument(self):
        with (
            patch.object(
                measure_cli, "scan_usb", return_value=[("USB0::TEST", "FAKE,DMM")]
            ) as scan,
            patch.object(measure_cli, "measure_voltage", return_value=[1.0] * 100) as measure,
            patch.object(sys, "argv", ["measure_voltage.py"]),
        ):
            result = measure_cli.main()

        self.assertEqual(result, 0)
        scan.assert_called_once_with()
        args, kwargs = measure.call_args
        self.assertEqual(args, ("USB0::TEST",))
        self.assertEqual(kwargs["count"], 100)
        self.assertEqual(kwargs["interval"], 1.0)
        self.assertTrue(kwargs["output"].name.startswith("voltage_"))
        self.assertEqual(kwargs["output"].parent, Path("results"))

    def test_measure_cli_preserves_custom_output_path(self):
        with (
            patch.object(measure_cli, "measure_voltage", return_value=[1.0]) as measure,
            patch.object(
                sys, "argv",
                ["measure_voltage.py", "USB0::TEST", "-o", "other/reading.txt"],
            ),
        ):
            self.assertEqual(measure_cli.main(), 0)

        self.assertEqual(measure.call_args.kwargs["output"], Path("other/reading.txt"))

    def test_measure_cli_accepts_mode_case_insensitively(self):
        with (
            patch.object(measure_cli, "measure_voltage", return_value=[1.0]) as measure,
            patch.object(sys, "argv", ["measure_voltage.py", "USB0::TEST", "--mode", "m"]),
        ):
            self.assertEqual(measure_cli.main(), 0)
        self.assertEqual(measure.call_args.kwargs["mode"], "M")

    def test_measure_cli_accepts_range_and_rejects_invalid_range(self):
        with (
            patch.object(measure_cli, "measure_voltage", return_value=[1.0]) as measure,
            patch.object(sys, "argv", ["measure_voltage.py", "USB0::TEST", "-r", "10"]),
        ):
            self.assertEqual(measure_cli.main(), 0)
        self.assertEqual(measure.call_args.kwargs["voltage_range"], "10.0")
        for value in ("-1", "nan", "invalid"):
            with (
                self.subTest(value=value),
                patch.object(measure_cli, "measure_voltage") as measure,
                patch.object(sys, "argv", ["measure_voltage.py", "USB0::TEST", "-r", value]),
                self.assertRaises(SystemExit),
            ):
                measure_cli.main()
            measure.assert_not_called()

    def test_measure_cli_routes_nvis_and_rejects_unsupported_options(self):
        with (
            patch.object(measure_cli, "measure_nvis_voltage", return_value=[0.1]) as measure,
            patch.object(measure_cli, "scan_usb") as scan,
            patch.object(sys, "argv", [
                "measure_voltage.py", "--instrument", "nvis622", "/dev/ttyACM0",
                "-n", "1",
            ]),
        ):
            self.assertEqual(measure_cli.main(), 0)
        self.assertEqual(measure.call_args.args, ("/dev/ttyACM0",))
        self.assertTrue(measure.call_args.kwargs["output"].name.startswith("hall_"))
        self.assertEqual(measure.call_args.kwargs["output"].parent, Path("results"))
        scan.assert_not_called()

        for options in ([], ["/dev/ttyACM0", "--mode", "S"],
                        ["/dev/ttyACM0", "--range", "10"]):
            with (
                self.subTest(options=options),
                patch.object(measure_cli, "measure_nvis_voltage") as measure,
                patch.object(sys, "argv", [
                    "measure_voltage.py", "--instrument", "nvis622", *options,
                ]),
                self.assertRaises(SystemExit),
            ):
                measure_cli.main()
            measure.assert_not_called()

    def test_hall_cli_reads_nvis_and_writes_custom_output(self):
        device = FakeSerial([b"d\r\n", b"9.04:309.8:267.6:30.8\r\n"])
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "hall.txt"
            with (
                self.install_serial(device),
                patch.object(sys, "argv", [
                    "measure_hall.py", "/dev/ttyACM0", "-n", "1",
                    "-i", "0", "-o", str(output),
                ]),
            ):
                self.assertEqual(hall_cli.main(), 0)
            self.assertEqual(read_voltage_file(output), [0.3098])
            self.assertIn("# measurement: Hall voltage\n", output.read_text())
        self.assertEqual(device.writes, [b"c", b"a"])
        self.assertTrue(device.closed)

    def test_hall_cli_defaults_and_invalid_arguments(self):
        with (
            patch.object(hall_cli, "measure_nvis_voltage", return_value=[0.1]) as measure,
            patch.object(sys, "argv", ["measure_hall.py", "/dev/ttyACM0"]),
        ):
            self.assertEqual(hall_cli.main(), 0)
        self.assertEqual(measure.call_args.args, ("/dev/ttyACM0",))
        self.assertEqual(measure.call_args.kwargs["count"], 100)
        self.assertEqual(measure.call_args.kwargs["interval"], 1.0)
        self.assertEqual(measure.call_args.kwargs["output"].parent, Path("results"))
        self.assertTrue(measure.call_args.kwargs["output"].name.startswith("hall_"))

        for options in ([], ["/dev/ttyACM0", "-n", "0"],
                        ["/dev/ttyACM0", "--mode", "S"]):
            with (
                self.subTest(options=options),
                patch.object(hall_cli, "measure_nvis_voltage") as measure,
                patch.object(sys, "argv", ["measure_hall.py", *options]),
                self.assertRaises(SystemExit),
            ):
                hall_cli.main()
            measure.assert_not_called()

    def test_hall_cli_writes_default_filename(self):
        device = FakeSerial([b"d\r\n", b"9.04:309.8:267.6:30.8\r\n"])
        with tempfile.TemporaryDirectory() as directory:
            results = Path(directory) / "results"
            with (
                self.install_serial(device),
                patch.object(hall_cli, "RESULTS_DIR", results),
                patch.object(sys, "argv", ["measure_hall.py", "/dev/ttyACM0", "-n", "1"]),
            ):
                self.assertEqual(hall_cli.main(), 0)
            files = list(results.glob("hall_*.txt"))
            self.assertEqual(len(files), 1)
            self.assertEqual(read_voltage_file(files[0]), [0.3098])

    def test_hall_script_help(self):
        result = subprocess.run(
            [sys.executable, str(ROOT / "measure_hall.py"), "--help"],
            check=True, capture_output=True, text=True,
        )
        self.assertIn("Nvis 622", result.stdout)
        self.assertIn("serial port", result.stdout)

    def test_measure_cli_creates_results_directory(self):
        device = FakeInstrument([1.0, 2.0])
        manager = FakeManager((), {"USB0::TEST": device})
        with tempfile.TemporaryDirectory() as directory:
            results = Path(directory) / "results"
            with (
                self.install_pyvisa(manager),
                patch.object(measure_cli, "RESULTS_DIR", results),
                patch.object(
                    measure_cli,
                    "measure_voltage",
                    side_effect=lambda *args, **kwargs: measure_voltage(
                        *args, **kwargs, sleep=lambda _seconds: None
                    ),
                ),
                patch.object(sys, "argv", ["measure_voltage.py", "USB0::TEST", "-n", "2"]),
            ):
                self.assertEqual(measure_cli.main(), 0)
            files = list(results.glob("voltage_*.txt"))
            self.assertEqual(len(files), 1)
            self.assertEqual(read_voltage_file(files[0]), [1.0, 2.0])

    def test_analyze_cli_writes_results_and_honors_custom_output(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "reading.txt"
            source.write_text("timestamp_utc\tvoltage_v\nnow\t1\nlater\t2\n")
            command = [sys.executable, str(ROOT / "analyze.py"), str(source)]
            subprocess.run(command, cwd=root, check=True, capture_output=True, text=True)
            output = root / "results" / "reading_histogram.png"
            self.assertEqual(output.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")

            source_in_results = root / "results" / "another.txt"
            source_in_results.write_text(source.read_text())
            subprocess.run(
                [sys.executable, str(ROOT / "analyze.py"), "results/another.txt"],
                cwd=root,
                check=True,
                capture_output=True,
                text=True,
            )
            self.assertTrue((root / "results" / "another_histogram.png").is_file())

            custom_output = root / "custom" / "plot.png"
            subprocess.run(
                command + ["-o", str(custom_output)],
                cwd=root,
                check=True,
                capture_output=True,
                text=True,
            )
            self.assertEqual(custom_output.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")

    def test_measure_cli_prompts_when_multiple_instruments_are_found(self):
        with (
            patch.object(
                measure_cli,
                "scan_usb",
                return_value=[
                    ("USB0::FIRST", "FAKE,DMM,1"),
                    ("USB0::SECOND", "FAKE,DMM,2"),
                ],
            ),
            patch.object(measure_cli, "measure_voltage", return_value=[1.0] * 100) as measure,
            patch.object(sys, "argv", ["measure_voltage.py"]),
            patch("builtins.input", side_effect=["2"]),
        ):
            result = measure_cli.main()

        self.assertEqual(result, 0)
        self.assertEqual(measure.call_args.args[0], "USB0::SECOND")

    def test_measure_cli_stops_when_scan_finds_no_instruments(self):
        with (
            patch.object(measure_cli, "scan_usb", return_value=[]),
            patch.object(measure_cli, "measure_voltage") as measure,
            patch.object(sys, "argv", ["measure_voltage.py"]),
        ):
            result = measure_cli.main()

        self.assertEqual(result, 1)
        measure.assert_not_called()


class PowerMeasurementTests(unittest.TestCase):
    install_pyvisa = VoltageToolTests.install_pyvisa

    class Instrument:
        def __init__(self, selections, readings=(), identity="Voltech,PM1000+,123,4.26"):
            self.selections = iter(selections)
            self.readings = iter(readings)
            self.identity = identity
            self.writes = []
            self.closed = False

        def query(self, command):
            if command == "*IDN?":
                return self.identity
            if command == ":FRF?":
                return next(self.selections)
            if command == ":FRD?":
                return next(self.readings)
            raise AssertionError(command)

        def write(self, command):
            self.writes.append(command)

        def close(self):
            self.closed = True

    def test_records_all_selected_fields_and_adds_watts(self):
        device = self.Instrument(
            ["Vrms,Arms", *["Vrms,Arms,Watt"] * 5],
            [" 230.0, 1.5, 345.0", "231,1.4,323.4"],
        )
        manager = FakeManager([], {"USB0::TEST": device})
        sleeps = []
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "power.txt"
            with self.install_pyvisa(manager), redirect_stdout(io.StringIO()):
                values = measure_power("USB0::TEST", 2, 1, output, sleep=sleeps.append)
            lines = output.read_text().splitlines()
        self.assertEqual(lines[3], "timestamp_utc\tVrms\tArms\tWatt")
        self.assertEqual(lines[4].split("\t")[1:], ["230.0", "1.5", "345.0"])
        self.assertEqual(lines[5].split("\t")[1:], ["231", "1.4", "323.4"])
        self.assertEqual(values[0], ("230.0", "1.5", "345.0"))
        self.assertEqual(device.writes, [":SEL:WAT"])
        self.assertEqual(sleeps, [0.5, 1])
        self.assertEqual((device.read_termination, device.write_termination), ("\n", "\n"))
        self.assertTrue(device.closed)
        self.assertTrue(manager.closed)

    def test_existing_watts_and_bad_reading_or_selection_change(self):
        cases = [
            (["Watt,Vrms"] * 2, ["3"], "returned 1 values"),
            (["Watt,Vrms", "Vrms,Watt"], [], "selection changed"),
            (["Watt,Vrms"] * 2 + ["Vrms,Watt"], ["3,230"], "selection changed"),
        ]
        for selections, readings, error in cases:
            with self.subTest(error=error, selections=selections), tempfile.TemporaryDirectory() as directory:
                device = self.Instrument(selections, readings)
                manager = FakeManager([], {"USB0::TEST": device})
                output = Path(directory) / "power.txt"
                with self.install_pyvisa(manager), self.assertRaisesRegex(RuntimeError, error):
                    measure_power("USB0::TEST", 1, 0, output)
                self.assertEqual(device.writes, [])
                self.assertEqual(len(output.read_text().splitlines()), 4)
                self.assertTrue(device.closed)
                self.assertTrue(manager.closed)

    def test_rejects_wrong_instrument_and_failed_selection_before_overwriting(self):
        cases = [
            (self.Instrument([], identity="Other,DMM,1,1"), "Expected a Voltech"),
            (self.Instrument(["Vrms", "Vrms"]), "did not add watts"),
        ]
        for device, error in cases:
            with self.subTest(error=error), tempfile.TemporaryDirectory() as directory:
                output = Path(directory) / "power.txt"
                output.write_text("existing data")
                manager = FakeManager([], {"USB0::TEST": device})
                with self.install_pyvisa(manager), self.assertRaisesRegex(RuntimeError, error):
                    measure_power("USB0::TEST", 1, 0, output, sleep=lambda _: None)
                self.assertEqual(output.read_text(), "existing data")
                self.assertTrue(device.closed)
                self.assertTrue(manager.closed)

    def test_cli_scans_without_identifying_and_passes_options(self):
        with (
            patch.object(power_cli, "scan_usb", return_value=[("USB0::TEST", "")]) as scan,
            patch.object(power_cli, "measure_power", return_value=[("2",)]) as measure,
            patch.object(sys, "argv", ["measure_power.py", "-n", "1", "-i", "0.5", "-o", "power.txt"]),
            redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(power_cli.main(), 0)
        scan.assert_called_once_with(identify=False)
        measure.assert_called_once_with("USB0::TEST", count=1, interval=0.5, output=Path("power.txt"))

    def test_empty_selection_adds_watts_and_power_is_not_voltage(self):
        device = self.Instrument(["", "Watt", "Watt", "Watt"], ["2.5"])
        manager = FakeManager([], {"USB0::TEST": device})
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "power.txt"
            with self.install_pyvisa(manager), redirect_stdout(io.StringIO()):
                measure_power("USB0::TEST", 1, 0, output, sleep=lambda _: None)
            with self.assertRaisesRegex(ValueError, "cannot be analyzed as voltage"):
                read_voltage_file(output)
        self.assertEqual(device.writes, [":SEL:WAT"])

    def test_live_callbacks_use_saved_timestamp_and_values(self):
        device = self.Instrument(["Watt,Vrms,Arms"] * 3, ["2.5,230,0.1"])
        manager = FakeManager([], {"USB0::TEST": device})
        fields_seen = []
        readings_seen = []
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "power.txt"
            with self.install_pyvisa(manager), redirect_stdout(io.StringIO()):
                measure_power(
                    "USB0::TEST", 1, 0, output,
                    on_fields=fields_seen.append,
                    on_reading=lambda timestamp, reading: readings_seen.append((timestamp, reading)),
                )
            row = output.read_text().splitlines()[-1].split("\t")
        self.assertEqual(fields_seen, [["Watt", "Vrms", "Arms"]])
        self.assertEqual(readings_seen[0][0].isoformat(), row[0])
        self.assertEqual(readings_seen[0][1], tuple(row[1:]))

    def test_live_plot_failure_preserves_recorded_row_and_closes_instrument(self):
        device = self.Instrument(["Watt,Vrms,Arms"] * 3, ["overload,230,0.1"])
        manager = FakeManager([], {"USB0::TEST": device})
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "power.txt"
            with self.install_pyvisa(manager), self.assertRaisesRegex(RuntimeError, "Cannot plot"):
                measure_power(
                    "USB0::TEST", 1, 0, output,
                    on_reading=MagicMock(side_effect=RuntimeError("Cannot plot overload")),
                )
            self.assertEqual(output.read_text().splitlines()[-1].split("\t")[1:],
                             ["overload", "230", "0.1"])
        self.assertTrue(device.closed)
        self.assertTrue(manager.closed)

    def test_live_plot_maps_fields_and_rejects_bad_values(self):
        plot = LivePowerPlot.__new__(LivePowerPlot)
        plot.plt = MagicMock()
        plot.plt.fignum_exists.return_value = True
        plot.figure = MagicMock()
        plot.axes = [MagicMock() for _ in range(3)]
        plot.lines = [MagicMock() for _ in range(3)]
        plot.indices = []
        plot.times = []
        plot.values = [[], [], []]
        plot.started = None
        plot.set_fields(["Arms", "Watt", "Vrms"])
        start = datetime(2026, 1, 1, tzinfo=timezone.utc)
        plot.update(start, ("1", "3", "230"))
        plot.update(start + timedelta(seconds=2), ("2", "5", "231"))
        self.assertEqual(plot.times, [0, 2])
        self.assertEqual(plot.values, [[3, 5], [230, 231], [1, 2]])
        with self.assertRaisesRegex(RuntimeError, "Cannot plot"):
            plot.update(start, ("1", "nan", "230"))
        self.assertEqual(plot.times, [0, 2])
        with self.assertRaisesRegex(RuntimeError, "requires exactly one vrms"):
            plot.set_fields(["Watt", "Arms"])
        plot.plt.fignum_exists.return_value = False
        with self.assertRaisesRegex(RuntimeError, "closed before"):
            plot.wait(1)

    def test_live_cli_enables_callbacks_and_closes_plot(self):
        plot = MagicMock()
        with (
            patch("measurement.live_power_plot.LivePowerPlot", return_value=plot),
            patch.object(power_cli, "measure_power", return_value=[("2",)]) as measure,
            patch.object(sys, "argv", ["measure_power.py", "USB0::TEST", "--live", "-n", "1"]),
            redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(power_cli.main(), 0)
        self.assertIs(measure.call_args.kwargs["on_fields"], plot.set_fields)
        self.assertIs(measure.call_args.kwargs["on_reading"], plot.update)
        self.assertIs(measure.call_args.kwargs["sleep"], plot.wait)
        plot.show.assert_called_once_with()
        plot.close.assert_called_once_with()

    def test_live_cli_closes_plot_on_measurement_failure(self):
        plot = MagicMock()
        with (
            patch("measurement.live_power_plot.LivePowerPlot", return_value=plot),
            patch.object(power_cli, "measure_power", side_effect=RuntimeError("measurement failed")),
            patch.object(sys, "argv", ["measure_power.py", "USB0::TEST", "--live"]),
            self.assertRaisesRegex(RuntimeError, "measurement failed"),
        ):
            power_cli.main()
        plot.show.assert_not_called()
        plot.close.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
