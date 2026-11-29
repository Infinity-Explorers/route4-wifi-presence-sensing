"""
End-to-end integration tests for Route 4 (main.py + visualizer.py + serial_reader.py + data_logger.py).
Run from the repo root:   python -m unittest discover -s tests -p "test_*.py" -v
"""

import csv
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

import matplotlib

matplotlib.use("Agg")  # Headless backend for automated tests

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

import main as app_main  # noqa: E402
from serial_reader import SerialReader  # noqa: E402
from visualizer import BaselineTracker, RSSIVisualizer  # noqa: E402


class FakeHardwareSerial:
    """Simulates pyserial.Serial emitting real ESP32 firmware output."""

    def __init__(self, lines):
        self._lines = [
            line if isinstance(line, bytes) else (line + "\r\n").encode("utf-8")
            for line in lines
        ]
        self.is_open = True

    @property
    def in_waiting(self):
        return len(self._lines)

    def readline(self):
        return self._lines.pop(0) if self._lines else b""

    def reset_input_buffer(self):
        pass

    def close(self):
        self.is_open = False


class VisualizerAndTrackerTests(unittest.TestCase):
    def test_baseline_tracker_calibration_and_change_detection(self):
        tracker = BaselineTracker(calibration_count=4)
        s1, _, cal1 = tracker.evaluate(-55)
        s2, _, cal2 = tracker.evaluate(-56)
        s3, _, cal3 = tracker.evaluate(-54)
        self.assertEqual(s1, "CALIBRATING (1/4)")
        self.assertFalse(cal1 or cal2 or cal3)
        self.assertFalse(tracker.is_calibrated)

        s4, _, cal4 = tracker.evaluate(-55)
        self.assertTrue(cal4)
        self.assertTrue(tracker.is_calibrated)
        self.assertEqual(s4, "STABLE")
        self.assertAlmostEqual(tracker.baseline_mean, -55.0, places=1)

        # Small fluctuation stays STABLE; large body-shadowing drop triggers POSSIBLE_CHANGE
        s_stable, _, _ = tracker.evaluate(-56)
        s_change, _, _ = tracker.evaluate(-66)
        self.assertEqual(s_stable, "STABLE")
        self.assertEqual(s_change, "POSSIBLE_CHANGE")

    def test_visualizer_auto_expands_ylim_for_strong_antenna_signal(self):
        import matplotlib.pyplot as plt

        vis = RSSIVisualizer(calibration_count=2)
        try:
            vis.add_reading(-18.0, elapsed_seconds=1.0)
            vis.add_reading(-10.0, elapsed_seconds=2.0)
            vis.update_plot()
            ymin, ymax = vis.ax.get_ylim()
            self.assertGreaterEqual(ymax, -10.0)
            self.assertLessEqual(ymin, -95.0)
        finally:
            plt.close(vis.fig)


class MainIntegrationTests(unittest.TestCase):
    def test_live_serial_branch_constructs_serial_reader_without_type_error(self):
        """Regression test: ensures main.py passes valid keyword args (baud, not baudrate) to SerialReader."""
        firmware_stream = [
            "ESP32 Started",
            "Target Router Not Found",
            'DATA,1520,"TEData_2.4G","AA:BB:CC:DD:EE:FF",6,-54',
            'DATA,1890,"TEData_2.4G","AA:BB:CC:DD:EE:FF",6,-55',
            'DATA,2260,"TEData_2.4G","AA:BB:CC:DD:EE:FF",6,-55',
            'DATA,2630,"TEData_2.4G","AA:BB:CC:DD:EE:FF",6,-68',
        ]
        fake_ser = FakeHardwareSerial(firmware_stream)

        with tempfile.TemporaryDirectory() as tmp:
            out_csv = os.path.join(tmp, "live_run.csv")
            with patch("serial_reader.serial.Serial", return_value=fake_ser):
                rc = app_main.main(
                    [
                        "--port", "COM5",
                        "--baud", "115200",
                        "--calibrate", "3",
                        "--max-records", "4",
                        "--no-plot",
                        "--label", "MOVEMENT",
                        "--out", out_csv,
                    ]
                )
            self.assertEqual(rc, 0)
            with open(out_csv, newline="", encoding="utf-8-sig") as f:
                rows = list(csv.DictReader(f))

            self.assertEqual(len(rows), 4)
            self.assertEqual(
                list(rows[0].keys()),
                [
                    "timestamp_utc",
                    "esp32_millis",
                    "ssid",
                    "bssid",
                    "channel",
                    "rssi_dbm",
                    "baseline_dbm",
                    "status",
                    "session_label",
                ],
            )
            self.assertEqual(rows[0]["status"], "CALIBRATING (1/3)")
            self.assertEqual(rows[0]["baseline_dbm"], "")
            self.assertEqual(rows[2]["status"], "STABLE")
            self.assertNotEqual(rows[2]["baseline_dbm"], "")
            self.assertEqual(rows[3]["status"], "POSSIBLE_CHANGE")
            self.assertEqual(rows[3]["session_label"], "MOVEMENT")

    def test_simulate_headless_mode_creates_valid_csv(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_csv = os.path.join(tmp, "sim.csv")
            rc = app_main.main(
                [
                    "--simulate",
                    "--no-plot",
                    "--calibrate", "2",
                    "--max-records", "3",
                    "--label", "EMPTY_FEKO_TEST",
                    "--out", out_csv,
                ]
            )
            self.assertEqual(rc, 0)
            with open(out_csv, newline="", encoding="utf-8-sig") as f:
                rows = list(csv.DictReader(f))
            self.assertEqual(len(rows), 3)
            self.assertEqual(rows[0]["session_label"], "EMPTY_FEKO_TEST")


if __name__ == "__main__":
    unittest.main(verbosity=2)
