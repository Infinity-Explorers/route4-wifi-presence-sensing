"""
Signal Analysis and Visualization Module for Route 4 Wi-Fi Presence Sensing.
Authored by Tasneem (Member 3), refactored for modular integration with Member 2 and Member 4.
"""

from __future__ import annotations

from collections import deque
import random
import time
from typing import Optional, Tuple, List

import matplotlib.pyplot as plt
from matplotlib.animation import FuncAnimation
import numpy as np

# ---------------------------------------------------------------------------
# UI Theme & Colors
# ---------------------------------------------------------------------------
BG = "#101827"
CARD = "#1B293B"
TEXT = "#E5EDF5"
MUTED = "#91A4B7"
RSSI_COLOR = "#45D6E8"
BASELINE_COLOR = "#43D9A3"
THRESHOLD_COLOR = "#F5B95C"
ALERT_COLOR = "#FF7185"

DEFAULT_Y_MIN = -95.0
DEFAULT_Y_MAX = -15.0


class BaselineTracker:
    """Headless baseline calibration and RSSI change-detection state machine.

    Used directly in `--no-plot` mode and embedded inside `RSSIVisualizer`
    so GUI and headless sessions produce identical status and baseline values.
    """

    def __init__(
        self,
        calibration_count: int = 20,
        initial_baseline: Optional[float] = None,
        initial_std: Optional[float] = None,
        multiplier: float = 2.0,
        min_threshold: float = 1.5,
    ):
        self.calibration_count = max(1, int(calibration_count))
        self.multiplier = multiplier
        self.min_threshold = min_threshold

        self.baseline_mean: Optional[float] = None
        self.baseline_std: Optional[float] = None
        self.threshold: Optional[float] = None
        self.upper_threshold: Optional[float] = None
        self.lower_threshold: Optional[float] = None
        self.is_calibrated: bool = False
        self.calibration_samples: List[float] = []

        if initial_baseline is not None and initial_std is not None:
            self.set_baseline(initial_baseline, initial_std, multiplier=multiplier)

    def set_baseline(self, mean: float, std: float, multiplier: Optional[float] = None) -> None:
        mult = self.multiplier if multiplier is None else multiplier
        self.baseline_mean = round(float(mean), 2)
        self.baseline_std = round(float(std), 2)
        self.threshold = round(max(mult * self.baseline_std, self.min_threshold), 2)
        self.upper_threshold = round(self.baseline_mean + self.threshold, 2)
        self.lower_threshold = round(self.baseline_mean - self.threshold, 2)
        self.is_calibrated = True

    def evaluate(self, rssi: float) -> Tuple[str, str, bool]:
        """Process one RSSI reading.

        Returns `(status, status_color, just_calibrated)`.
        """
        just_calibrated = False
        if not self.is_calibrated:
            self.calibration_samples.append(float(rssi))
            if len(self.calibration_samples) >= self.calibration_count:
                mean = float(np.mean(self.calibration_samples))
                std = float(np.std(self.calibration_samples))
                self.set_baseline(mean, std)
                just_calibrated = True
                return "STABLE", BASELINE_COLOR, just_calibrated
            status = f"CALIBRATING ({len(self.calibration_samples)}/{self.calibration_count})"
            return status, THRESHOLD_COLOR, just_calibrated

        assert self.baseline_mean is not None and self.threshold is not None
        diff = abs(float(rssi) - self.baseline_mean)
        if diff > self.threshold:
            return "POSSIBLE_CHANGE", ALERT_COLOR, just_calibrated
        return "STABLE", BASELINE_COLOR, just_calibrated


class RSSIVisualizer:
    """Real-time Matplotlib visualizer and baseline comparator for RSSI signals."""

    def __init__(
        self,
        calibration_count: int = 20,
        initial_baseline: Optional[float] = None,
        initial_std: Optional[float] = None,
        window_seconds: int = 20,
        max_points: int = 300,
        title: str = "Wi-Fi Signal Monitoring System",
        subtitle: str = "Real-Time RSSI Analysis",
    ):
        self.window_seconds = window_seconds
        self.max_points = max_points
        self.tracker = BaselineTracker(
            calibration_count=calibration_count,
            initial_baseline=initial_baseline,
            initial_std=initial_std,
        )

        # Ring buffers for time-series display
        self.time_data: deque = deque(maxlen=max_points)
        self.rssi_data: deque = deque(maxlen=max_points)
        self.start_time: float = time.time()
        self.last_status: str = "WAITING"
        self.last_status_color: str = MUTED

        self._y_min = DEFAULT_Y_MIN
        self._y_max = DEFAULT_Y_MAX

        # Build figure and styling
        self._build_figure(title, subtitle)

    # Expose tracker attributes for compatibility
    @property
    def calibration_count(self) -> int:
        return self.tracker.calibration_count

    @property
    def baseline_mean(self) -> Optional[float]:
        return self.tracker.baseline_mean

    @property
    def baseline_std(self) -> Optional[float]:
        return self.tracker.baseline_std

    @property
    def threshold(self) -> Optional[float]:
        return self.tracker.threshold

    @property
    def upper_threshold(self) -> Optional[float]:
        return self.tracker.upper_threshold

    @property
    def lower_threshold(self) -> Optional[float]:
        return self.tracker.lower_threshold

    @property
    def is_calibrated(self) -> bool:
        return self.tracker.is_calibrated

    def _build_figure(self, title: str, subtitle: str) -> None:
        self.fig, self.ax = plt.subplots(figsize=(11, 7))
        self.fig.patch.set_facecolor(BG)
        self.ax.set_facecolor(CARD)

        self.fig.suptitle(title, fontsize=19, fontweight="bold", color=TEXT, y=0.96)
        self.ax.set_title(subtitle, color=MUTED, pad=15)

        (self.line,) = self.ax.plot(
            [], [], color=RSSI_COLOR, linewidth=2.5, marker="o", markersize=5, label="Live RSSI"
        )

        # Baseline & threshold indicator lines
        self.line_baseline = self.ax.axhline(
            self.baseline_mean if self.baseline_mean is not None else -50,
            color=BASELINE_COLOR,
            linestyle="--",
            linewidth=2,
            label="Baseline",
            visible=self.is_calibrated,
        )
        self.line_upper = self.ax.axhline(
            self.upper_threshold if self.upper_threshold is not None else -40,
            color=THRESHOLD_COLOR,
            linestyle=":",
            linewidth=1.8,
            label="Upper Threshold",
            visible=self.is_calibrated,
        )
        self.line_lower = self.ax.axhline(
            self.lower_threshold if self.lower_threshold is not None else -60,
            color=THRESHOLD_COLOR,
            linestyle=":",
            linewidth=1.8,
            label="Lower Threshold",
            visible=self.is_calibrated,
        )

        # Graph appearance (expanded range -95..-15 dBm for external/directional antennas)
        self.ax.set_xlabel("Time (seconds)", color=TEXT)
        self.ax.set_ylabel("RSSI (dBm)", color=TEXT)
        self.ax.set_ylim(self._y_min, self._y_max)
        self.ax.set_xlim(0, self.window_seconds)
        self.ax.tick_params(colors=MUTED)
        self.ax.grid(color="#34445A", linestyle="--", alpha=0.6)

        for spine in self.ax.spines.values():
            spine.set_color("#40516A")

        legend = self.ax.legend(loc="lower right", facecolor=CARD, edgecolor="#40516A", fontsize=9)
        for label in legend.get_texts():
            label.set_color(TEXT)

        # Live telemetry information text
        self.rssi_text = self.fig.text(
            0.13, 0.84, "CURRENT RSSI: -- dBm", color=RSSI_COLOR, fontsize=12, fontweight="bold"
        )
        self.status_text = self.fig.text(
            0.62, 0.84, "STATUS: WAITING", color=MUTED, fontsize=12, fontweight="bold"
        )

        b_txt = f"BASELINE: {self.baseline_mean:.2f} dBm" if self.is_calibrated else "BASELINE: CALIBRATING..."
        t_txt = f"THRESHOLD: +/- {self.threshold:.2f} dB" if self.is_calibrated else "THRESHOLD: --"

        self.baseline_text = self.fig.text(0.13, 0.08, b_txt, color=BASELINE_COLOR, fontsize=10)
        self.threshold_text = self.fig.text(0.62, 0.08, t_txt, color=THRESHOLD_COLOR, fontsize=10)

        plt.subplots_adjust(top=0.78, bottom=0.17, left=0.12, right=0.95)

    def _sync_baseline_lines(self) -> None:
        if not self.is_calibrated:
            return
        assert (
            self.baseline_mean is not None
            and self.threshold is not None
            and self.upper_threshold is not None
            and self.lower_threshold is not None
        )
        self.line_baseline.set_ydata([self.baseline_mean, self.baseline_mean])
        self.line_baseline.set_visible(True)

        self.line_upper.set_ydata([self.upper_threshold, self.upper_threshold])
        self.line_upper.set_visible(True)

        self.line_lower.set_ydata([self.lower_threshold, self.lower_threshold])
        self.line_lower.set_visible(True)

        self.baseline_text.set_text(f"BASELINE: {self.baseline_mean:.2f} dBm")
        self.threshold_text.set_text(f"THRESHOLD: +/- {self.threshold:.2f} dB")

    def set_baseline(self, mean: float, std: float, multiplier: float = 2.0) -> None:
        """Sets the baseline and threshold levels and updates plot lines."""
        self.tracker.set_baseline(mean, std, multiplier=multiplier)
        self._sync_baseline_lines()

    def add_reading(self, rssi: float, elapsed_seconds: Optional[float] = None) -> Tuple[str, str]:
        """
        Ingests a new RSSI sample, manages calibration, and evaluates state.
        Returns: (status, status_color)
        """
        if elapsed_seconds is None:
            elapsed_seconds = round(time.time() - self.start_time, 2)

        self.time_data.append(elapsed_seconds)
        self.rssi_data.append(float(rssi))

        status, status_color, just_calibrated = self.tracker.evaluate(rssi)
        if just_calibrated:
            self._sync_baseline_lines()

        self.last_status = status
        self.last_status_color = status_color
        return status, status_color

    def update_plot(self) -> Tuple[any, ...]:
        """Refreshes the Matplotlib elements with buffered data."""
        if not self.rssi_data:
            return self.line, self.rssi_text, self.status_text

        current_t = self.time_data[-1]
        current_rssi = self.rssi_data[-1]

        self.line.set_data(list(self.time_data), list(self.rssi_data))
        self.rssi_text.set_text(f"CURRENT RSSI: {current_rssi:.2f} dBm")
        self.status_text.set_text(f"STATUS: {self.last_status}")
        self.status_text.set_color(self.last_status_color)

        # Auto-expand Y-axis if strong close-range antenna signal or deep fade exceeds bounds
        min_seen = min(self.rssi_data)
        max_seen = max(self.rssi_data)
        new_ymin = min(self._y_min, min_seen - 5.0)
        new_ymax = max(self._y_max, min(0.0, max_seen + 5.0))
        if new_ymin != self._y_min or new_ymax != self._y_max:
            self._y_min, self._y_max = new_ymin, new_ymax
            self.ax.set_ylim(self._y_min, self._y_max)

        # Dynamic scrolling x-axis window
        left_bound = max(0.0, current_t - (self.window_seconds - 1))
        right_bound = max(float(self.window_seconds), current_t + 1)
        self.ax.set_xlim(left_bound, right_bound)

        return self.line, self.rssi_text, self.status_text


def run_simulation(calibration_count: int = 10, interval_ms: int = 1000):
    """
    Standalone simulation matching Member 3's initial deliverable.
    Runs simulated RSSI perturbations and animates the live chart.
    """
    initial_samples = [-55, -57, -56, -54, -58, -56, -55, -57, -54, -56]
    mean_val = float(np.mean(initial_samples))
    std_val = float(np.std(initial_samples))

    visualizer = RSSIVisualizer(
        calibration_count=calibration_count,
        initial_baseline=mean_val,
        initial_std=std_val,
    )

    frame = 0

    def sim_update(_):
        nonlocal frame
        frame += 1
        # Periodic movement spikes every 8 samples
        assert visualizer.baseline_mean is not None
        if frame > 0 and frame % 8 == 0:
            new_rssi = visualizer.baseline_mean + random.choice([-7, 7])
        else:
            new_rssi = visualizer.baseline_mean + random.randint(-2, 2)

        visualizer.add_reading(float(new_rssi), elapsed_seconds=float(frame))
        return visualizer.update_plot()

    _ani = FuncAnimation(visualizer.fig, sim_update, interval=interval_ms, cache_frame_data=False)
    plt.show()


if __name__ == "__main__":
    print("[INFO] Launching Route 4 Visualizer in simulation mode...")
    run_simulation()
