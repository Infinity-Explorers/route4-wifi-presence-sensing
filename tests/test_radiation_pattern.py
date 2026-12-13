"""
Unit and integration tests for python/radiation_pattern.py.
Run from repo root:   python -m unittest tests.test_radiation_pattern -v
"""

import csv
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

import matplotlib

matplotlib.use("Agg")  # Headless backend for CI / automated testing
import matplotlib.pyplot as plt  # noqa: E402

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

import radiation_pattern as rp  # noqa: E402
from serial_reader import Reading  # noqa: E402


class FakePatternReader:
    def __init__(self, rssi_map, angles=None):
        self.rssi_map = rssi_map
        self.angle_idx = 0
        self.angles = list(angles or rp.DEFAULT_HALF_ANGLES)
        self.tick = 0

    def _make(self, rssi):
        self.tick += 1
        return Reading(self.tick * 300, "TE-Data", "00:66:4B:85:2D:78", 6, rssi)

    def read_available(self):
        ang = self.angles[min(self.angle_idx, len(self.angles) - 1)]
        return [self._make(self.rssi_map[ang])]

    def read_reading(self):
        ang = self.angles[min(self.angle_idx, len(self.angles) - 1)]
        return self._make(self.rssi_map[ang])

    def close(self):
        pass


class RadiationPatternSessionTests(unittest.TestCase):
    def test_default_half_angles_and_mirror_export(self):
        angles = rp.make_angles(22.5, mirror=True)
        self.assertEqual(angles, [0.0, 22.5, 45.0, 67.5, 90.0, 112.5, 135.0, 157.5])

        session = rp.RadiationPatternSession(angles=angles, samples_per_angle=2, mirror=True)
        test_vals = {0.0: -60, 22.5: -44, 45.0: -34, 67.5: -37, 90.0: -41, 112.5: -46, 135.0: -44, 157.5: -51}
        for ang in angles:
            self.assertEqual(session.start_capture(), ang)
            session.feed_reading(Reading(100, "TE-Data", "00:66:4B:85:2D:78", 6, test_vals[ang]))
            done = session.feed_reading(Reading(200, "TE-Data", "00:66:4B:85:2D:78", 6, test_vals[ang]))
            self.assertIsNotNone(done)

        self.assertTrue(session.is_complete)
        full = session.full_pattern_points()
        # 8 measured (0..157.5) + 7 mirrored (202.5..337.5) = 15 points
        self.assertEqual(len(full), 15)
        by_ang = {p.angle_deg: p for p in full}
        self.assertEqual(by_ang[0.0].source, "measured")
        self.assertEqual(by_ang[315.0].source, "mirrored")
        self.assertEqual(by_ang[315.0].mean_rssi_dbm, -34.0)
        self.assertEqual(by_ang[337.5].mean_rssi_dbm, -44.0)

        with tempfile.TemporaryDirectory() as tmp:
            csv_path = os.path.join(tmp, "mirror.csv")
            png_path = os.path.join(tmp, "mirror.png")
            session.export_csv(csv_path)
            rp.save_final_figure(session, png_path)

            with open(csv_path, newline="", encoding="utf-8-sig") as f:
                rows = list(csv.DictReader(f))
            self.assertEqual(len(rows), 15)
            self.assertEqual(rows[0]["angle_deg"], "0")
            self.assertEqual(rows[-1]["angle_deg"], "337.5")
            self.assertEqual(rows[-1]["source"], "mirrored")
            self.assertTrue(os.path.getsize(png_path) > 1000)

    def test_undo_and_no_mirror_mode(self):
        session = rp.RadiationPatternSession(angles=[0.0, 45.0], samples_per_angle=2, mirror=False)
        session.start_capture()
        session.feed_reading(Reading(100, "TE-Data", "00:66:4B:85:2D:78", 6, -50))
        session.feed_reading(Reading(200, "TE-Data", "00:66:4B:85:2D:78", 6, -52))
        self.assertEqual(session.next_angle, 45.0)
        self.assertEqual(session.undo_last(), 0.0)
        self.assertEqual(session.next_angle, 0.0)


class InteractiveAndHeadlessTests(unittest.TestCase):
    HALF_PROFILE = {
        0.0: -60,
        22.5: -44,
        45.0: -34,
        67.5: -37,
        90.0: -41,
        112.5: -46,
        135.0: -44,
        157.5: -51,
    }

    def test_interactive_gui_captures_8_half_angles_and_mirrors_to_15(self):
        session = rp.RadiationPatternSession(samples_per_angle=2, mirror=True)
        reader = FakePatternReader(self.HALF_PROFILE)

        with tempfile.TemporaryDirectory() as tmp:
            out_base = os.path.join(tmp, "gui_mirror_pattern")
            gui = rp.InteractivePatternGUI(reader, session, out_base)
            try:
                for i in range(8):
                    reader.angle_idx = i
                    gui.trigger_capture()
                    gui.step(i * 2)
                    gui.step(i * 2 + 1)
                self.assertTrue(session.is_complete)
                self.assertEqual(len(session.full_pattern_points()), 15)
                self.assertTrue(os.path.exists(f"{out_base}.csv"))
                self.assertTrue(os.path.exists(f"{out_base}.png"))
            finally:
                plt.close(gui.fig)

    def test_headless_mode_end_to_end(self):
        reader = FakePatternReader(self.HALF_PROFILE)

        with tempfile.TemporaryDirectory() as tmp:
            with patch("builtins.input", return_value=""):
                rc = rp.main(["--no-plot", "--samples", "2", "--out-dir", tmp], injected_reader=reader)
            self.assertEqual(rc, 0)
            files = os.listdir(tmp)
            self.assertTrue(any(f.endswith(".csv") for f in files))
            self.assertTrue(any(f.endswith(".png") for f in files))


if __name__ == "__main__":
    unittest.main(verbosity=2)
