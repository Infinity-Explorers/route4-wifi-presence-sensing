"""
Interactive Radiation Pattern Measurement & Polar Plotter for Route 4.

Default workflow (8-point half-circle + symmetry mirror):
- Captures 8 live RSSI (dBm) points across 0..157.5 deg in 22.5 deg steps:
  [0, 22.5, 45, 67.5, 90, 112.5, 135, 157.5]
- Automatically mirrors angles (0 < theta < 180 -> 360 - theta) across the
  0-180 deg axis to draw the complete 360-degree radiation pattern in dBm.
- Supports `--no-mirror` / `--step 45` for full 360-degree manual sweeps.
"""

from __future__ import annotations

import argparse
import csv
from dataclasses import dataclass
from datetime import datetime, timezone
import logging
import math
import os
import random
import sys
import time
from typing import Callable, Dict, List, Optional, Sequence, Tuple

import matplotlib.pyplot as plt
from matplotlib.animation import FuncAnimation
from matplotlib.widgets import Button
import numpy as np

sys.path.insert(0, os.path.dirname(__file__))

from serial_reader import (
    DEFAULT_BAUD,
    Reading,
    SerialConnectionError,
    SerialReader,
    available_ports,
)

log = logging.getLogger("route4.radiation_pattern")

# ---------------------------------------------------------------------------
# Theme Colors (matches visualizer.py)
# ---------------------------------------------------------------------------
BG = "#101827"
CARD = "#1B293B"
TEXT = "#E5EDF5"
MUTED = "#91A4B7"
RSSI_COLOR = "#45D6E8"
MIRROR_COLOR = "#C084FC"
ACCENT_GREEN = "#43D9A3"
ACCENT_AMBER = "#F5B95C"
ACCENT_RED = "#FF7185"
BTN_BG = "#24354D"
BTN_HOVER = "#32496A"

DEFAULT_HALF_ANGLES = [0.0, 22.5, 45.0, 67.5, 90.0, 112.5, 135.0, 157.5]
DEFAULT_FULL_ANGLES = [0.0, 45.0, 90.0, 135.0, 180.0, 225.0, 270.0, 315.0]


@dataclass
class AngleMeasurement:
    angle_deg: float
    mean_rssi_dbm: float
    std_db: float
    min_rssi_dbm: int
    max_rssi_dbm: int
    num_samples: int
    ssid: str
    bssid: str
    channel: int
    source: str = "measured"


def format_angle(angle_deg: float) -> str:
    val = float(angle_deg)
    return f"{int(round(val))}°" if abs(val - round(val)) < 1e-6 else f"{val:g}°"


def format_angle_num(angle_deg: float) -> str:
    val = float(angle_deg)
    return str(int(round(val))) if abs(val - round(val)) < 1e-6 else f"{val:g}"


def make_angles(step_deg: float = 22.5, mirror: bool = True) -> List[float]:
    if step_deg <= 0:
        raise ValueError("step_deg must be positive.")
    span = 180.0 if mirror else 360.0
    angles: List[float] = []
    cur = 0.0
    while cur < span - 1e-6:
        angles.append(round(cur, 4))
        cur += step_deg
    return angles


def make_output_base(directory: str = "data", prefix: str = "radiation_pattern") -> str:
    os.makedirs(directory, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    return os.path.join(directory, f"{prefix}_{stamp}")


def _select_port(explicit_port: Optional[str]) -> Optional[str]:
    if explicit_port:
        return explicit_port
    ports = available_ports()
    if not ports:
        return None
    if len(ports) == 1:
        print(f"[INFO] Auto-selected port: {ports[0][0]} ({ports[0][1]})")
        return ports[0][0]
    usb_keywords = ("cp210", "ch340", "ch341", "ch9102", "ftdi", "usb serial", "usb jtag", "esp32")
    candidates = [(d, desc) for d, desc in ports if any(k in (desc or "").lower() for k in usb_keywords)]
    if len(candidates) == 1:
        print(f"[INFO] Auto-selected ESP32 port: {candidates[0][0]} ({candidates[0][1]})")
        return candidates[0][0]
    print("\nAvailable COM Ports:")
    for idx, (dev, desc) in enumerate(ports, start=1):
        print(f"  [{idx}] {dev} - {desc}")
    print("Specify one with '--port COMx' or use '--simulate'.\n")
    return None


class SimulatedPatternSource:
    """Simulates a Monopole + Ground butterfly radiation pattern in dBm."""

    PROFILE_DBM = {
        0.0: -60.0,
        22.5: -44.0,
        45.0: -34.0,
        67.5: -37.0,
        90.0: -41.0,
        112.5: -46.0,
        135.0: -44.0,
        157.5: -51.0,
        180.0: -56.0,
        202.5: -51.0,
        225.0: -44.0,
        247.5: -46.0,
        270.0: -41.0,
        292.5: -37.0,
        315.0: -34.0,
        337.5: -44.0,
    }

    def __init__(
        self,
        angle_provider: Callable[[], float],
        target_ssid: str = "LabRouter",
        target_bssid: str = "AA:BB:CC:DD:EE:FF",
    ):
        self._angle_provider = angle_provider
        self.target_ssid = target_ssid
        self.target_bssid = target_bssid.upper()
        self.start_time = time.monotonic()
        self._last_emit = 0.0
        self.emit_interval_s = 0.25

    def _base_rssi_for_angle(self, angle_deg: float) -> float:
        a = round(angle_deg % 360.0, 4)
        if a in self.PROFILE_DBM:
            return self.PROFILE_DBM[a]
        keys = sorted(self.PROFILE_DBM.keys())
        for i in range(len(keys)):
            k0 = keys[i]
            k1 = keys[(i + 1) % len(keys)]
            span = (k1 - k0) % 360.0 or 360.0
            dist = (a - k0) % 360.0
            if dist <= span:
                frac = dist / span
                return self.PROFILE_DBM[k0] * (1 - frac) + self.PROFILE_DBM[k1] * frac
        return -48.0

    def _next_reading(self, now: Optional[float] = None) -> Reading:
        t_now = time.monotonic() if now is None else now
        angle = self._angle_provider()
        base = self._base_rssi_for_angle(angle)
        rssi = int(round(base + random.gauss(0.0, 0.9)))
        rssi = max(-95, min(-15, rssi))
        return Reading(
            esp32_millis=int((t_now - self.start_time) * 1000),
            ssid=self.target_ssid,
            bssid=self.target_bssid,
            channel=6,
            rssi_dbm=rssi,
        )

    def read_available(self) -> List[Reading]:
        now = time.monotonic()
        if self._last_emit and (now - self._last_emit) < self.emit_interval_s:
            return []
        self._last_emit = now
        return [self._next_reading(now)]

    def read_reading(self) -> Optional[Reading]:
        time.sleep(self.emit_interval_s)
        return self._next_reading()

    def close(self) -> None:
        pass


class RadiationPatternSession:
    """State machine managing angle progression, sample capture, mirroring, and CSV export."""

    def __init__(
        self,
        angles: Sequence[float] = DEFAULT_HALF_ANGLES,
        samples_per_angle: int = 10,
        mirror: bool = True,
    ):
        self.angles: List[float] = [round(float(a), 4) for a in angles]
        self.samples_per_angle: int = max(1, int(samples_per_angle))
        self.mirror: bool = mirror
        self.measurements: Dict[float, AngleMeasurement] = {}
        self.order_history: List[float] = []

        self.capturing: bool = False
        self.capture_buffer: List[Reading] = []
        self.latest_reading: Optional[Reading] = None
        self.recent_rssi: List[float] = []

    @property
    def is_complete(self) -> bool:
        return len(self.measurements) >= len(self.angles)

    @property
    def next_angle(self) -> Optional[float]:
        for angle in self.angles:
            if angle not in self.measurements:
                return angle
        return None

    def active_target_angle(self) -> float:
        nxt = self.next_angle
        return nxt if nxt is not None else self.angles[0]

    def start_capture(self) -> Optional[float]:
        if self.capturing or self.is_complete:
            return None
        self.capture_buffer = []
        self.capturing = True
        return self.next_angle

    def undo_last(self) -> Optional[float]:
        if self.capturing:
            self.capturing = False
            self.capture_buffer = []
            return None
        if not self.order_history:
            return None
        last_angle = self.order_history.pop()
        self.measurements.pop(last_angle, None)
        return last_angle

    def feed_reading(self, reading: Reading) -> Optional[AngleMeasurement]:
        self.latest_reading = reading
        self.recent_rssi.append(float(reading.rssi_dbm))
        if len(self.recent_rssi) > 40:
            self.recent_rssi = self.recent_rssi[-40:]

        if not self.capturing:
            return None

        self.capture_buffer.append(reading)
        if len(self.capture_buffer) < self.samples_per_angle:
            return None

        target_angle = self.next_angle
        self.capturing = False
        if target_angle is None:
            self.capture_buffer = []
            return None

        values = np.array([r.rssi_dbm for r in self.capture_buffer], dtype=float)
        last = self.capture_buffer[-1]
        measurement = AngleMeasurement(
            angle_deg=target_angle,
            mean_rssi_dbm=round(float(np.mean(values)), 2),
            std_db=round(float(np.std(values)), 2),
            min_rssi_dbm=int(np.min(values)),
            max_rssi_dbm=int(np.max(values)),
            num_samples=len(values),
            ssid=last.ssid,
            bssid=last.bssid,
            channel=last.channel,
            source="measured",
        )
        self.measurements[target_angle] = measurement
        self.order_history.append(target_angle)
        self.capture_buffer = []
        return measurement

    def ordered_measurements(self) -> List[AngleMeasurement]:
        return [self.measurements[a] for a in self.angles if a in self.measurements]

    def full_pattern_points(self) -> List[AngleMeasurement]:
        """Return measured points plus mirrored points (when `mirror=True`), sorted 0..360 deg."""
        measured = self.ordered_measurements()
        if not self.mirror:
            return measured

        points_by_angle: Dict[float, AngleMeasurement] = {m.angle_deg: m for m in measured}
        for m in measured:
            if 0.0 < m.angle_deg < 180.0:
                mirror_ang = round(360.0 - m.angle_deg, 4)
                if mirror_ang not in points_by_angle:
                    points_by_angle[mirror_ang] = AngleMeasurement(
                        angle_deg=mirror_ang,
                        mean_rssi_dbm=m.mean_rssi_dbm,
                        std_db=m.std_db,
                        min_rssi_dbm=m.min_rssi_dbm,
                        max_rssi_dbm=m.max_rssi_dbm,
                        num_samples=m.num_samples,
                        ssid=m.ssid,
                        bssid=m.bssid,
                        channel=m.channel,
                        source="mirrored",
                    )
        return [points_by_angle[a] for a in sorted(points_by_angle.keys())]

    def export_csv(self, csv_path: str) -> str:
        folder = os.path.dirname(csv_path)
        if folder:
            os.makedirs(folder, exist_ok=True)
        points = self.full_pattern_points()
        peak_rssi = max((m.mean_rssi_dbm for m in points), default=0.0)
        fieldnames = [
            "angle_deg",
            "source",
            "mean_rssi_dbm",
            "std_db",
            "min_rssi_dbm",
            "max_rssi_dbm",
            "num_samples",
            "normalized_db",
            "ssid",
            "bssid",
            "channel",
        ]
        with open(csv_path, "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            for m in points:
                writer.writerow(
                    {
                        "angle_deg": format_angle_num(m.angle_deg),
                        "source": m.source,
                        "mean_rssi_dbm": m.mean_rssi_dbm,
                        "std_db": m.std_db,
                        "min_rssi_dbm": m.min_rssi_dbm,
                        "max_rssi_dbm": m.max_rssi_dbm,
                        "num_samples": m.num_samples,
                        "normalized_db": round(m.mean_rssi_dbm - peak_rssi, 2),
                        "ssid": m.ssid,
                        "bssid": m.bssid,
                        "channel": m.channel,
                    }
                )
        return csv_path


def compute_polar_bounds(values: Sequence[float]) -> Tuple[float, float, List[int]]:
    if not values:
        return -80.0, -20.0, [-70, -60, -50, -40, -30, -20]
    lo = min(values)
    hi = max(values)
    rmin = float(math.floor((lo - 8.0) / 10.0) * 10)
    rmax = float(min(0, math.ceil((hi + 5.0) / 10.0) * 10))
    if rmax - rmin < 30:
        rmin = rmax - 30.0
    ticks = list(range(int(rmin) + 10, int(rmax) + 1, 10))
    return rmin, rmax, ticks


def render_polar_axes(
    ax: plt.Axes,
    session: RadiationPatternSession,
    title: str = "Measured Radiation Pattern (dBm)",
) -> None:
    ax.clear()
    ax.set_facecolor(CARD)
    ax.set_theta_zero_location("N")
    ax.set_theta_direction(-1)

    measured = session.ordered_measurements()
    full_points = session.full_pattern_points()
    mirrored = [p for p in full_points if p.source == "mirrored"]

    all_vals = [m.mean_rssi_dbm for m in full_points]
    if session.latest_reading is not None:
        all_vals.append(float(session.latest_reading.rssi_dbm))
    rmin, rmax, rticks = compute_polar_bounds(all_vals)

    ax.set_ylim(rmin, rmax)
    ax.set_rticks(rticks)
    ax.set_yticklabels([f"{t} dBm" for t in rticks], color=MUTED, fontsize=8)
    ax.set_rlabel_position(22.5)

    if session.mirror:
        grid_angles = sorted(
            set(session.angles)
            | {round(360.0 - a, 4) for a in session.angles if 0.0 < a < 180.0}
        )
    else:
        grid_angles = session.angles

    ax.set_thetagrids(
        grid_angles,
        labels=[format_angle(a) for a in grid_angles],
        color=TEXT,
        fontsize=8.5,
        fontweight="bold",
    )
    ax.grid(color="#34445A", linestyle="--", alpha=0.75)
    ax.spines["polar"].set_color("#40516A")

    # Symmetry axis line (0° - 180°) when mirror mode is active
    if session.mirror:
        ax.plot([0.0, math.pi], [rmax, rmax], color="#475569", linestyle="-.", linewidth=1.0, alpha=0.7)

    # Next target angle guide ray
    nxt = session.next_angle
    if nxt is not None:
        ray_color = ACCENT_AMBER if session.capturing else MUTED
        ax.plot(
            [np.deg2rad(nxt), np.deg2rad(nxt)],
            [rmin, rmax],
            color=ray_color,
            linestyle="-" if session.capturing else ":",
            linewidth=2.0 if session.capturing else 1.3,
            alpha=0.85,
        )

    # Plot full closed area when points exist
    if full_points:
        full_thetas = [np.deg2rad(p.angle_deg) for p in full_points]
        full_radii = [p.mean_rssi_dbm for p in full_points]
        if session.is_complete and len(full_thetas) >= 3:
            fill_t = full_thetas + [full_thetas[0]]
            fill_r = full_radii + [full_radii[0]]
        else:
            fill_t = full_thetas
            fill_r = full_radii

        if session.mirror and mirrored:
            # Draw mirrored half (plus connecting ends to measured arc when complete)
            m_sorted = sorted(mirrored, key=lambda p: p.angle_deg)
            m_thetas = [np.deg2rad(p.angle_deg) for p in m_sorted]
            m_radii = [p.mean_rssi_dbm for p in m_sorted]
            if session.is_complete and measured:
                m_thetas = [np.deg2rad(measured[-1].angle_deg)] + m_thetas + [np.deg2rad(measured[0].angle_deg)]
                m_radii = [measured[-1].mean_rssi_dbm] + m_radii + [measured[0].mean_rssi_dbm]
            ax.plot(
                m_thetas,
                m_radii,
                color=MIRROR_COLOR,
                linestyle="--",
                linewidth=2.0,
                label="Mirrored (Symmetry)",
            )
            ax.plot(
                [np.deg2rad(p.angle_deg) for p in m_sorted],
                [p.mean_rssi_dbm for p in m_sorted],
                linestyle="None",
                marker="D",
                markersize=5.5,
                markerfacecolor=MIRROR_COLOR,
                markeredgecolor=TEXT,
            )

        if measured:
            meas_t = [np.deg2rad(m.angle_deg) for m in measured]
            meas_r = [m.mean_rssi_dbm for m in measured]
            if not session.mirror and session.is_complete and len(meas_t) > 2:
                meas_t = meas_t + [meas_t[0]]
                meas_r = meas_r + [meas_r[0]]
            ax.plot(
                meas_t,
                meas_r,
                color=RSSI_COLOR,
                linewidth=2.6,
                marker="o",
                markersize=7,
                markerfacecolor=ACCENT_GREEN,
                markeredgecolor=TEXT,
                label="Measured (dBm)",
            )

        if len(fill_t) >= 2:
            ax.fill_between(fill_t, rmin, fill_r, color=RSSI_COLOR, alpha=0.18)

        # Label measured points with exact dBm values
        offset = max(2.0, (rmax - rmin) * 0.08)
        for m in measured:
            theta = np.deg2rad(m.angle_deg)
            label_r = min(rmax - 1.5, m.mean_rssi_dbm + offset)
            ax.text(
                theta,
                label_r,
                f"{m.mean_rssi_dbm:.1f}",
                color=ACCENT_GREEN,
                fontsize=8,
                fontweight="bold",
                ha="center",
                va="center",
            )

    if measured or mirrored:
        leg = ax.legend(loc="lower left", bbox_to_anchor=(-0.08, -0.06), facecolor=CARD, edgecolor="#40516A", fontsize=8.5)
        for txt in leg.get_texts():
            txt.set_color(TEXT)

    ax.set_title(title, color=TEXT, fontsize=13, fontweight="bold", pad=16)


def save_final_figure(session: RadiationPatternSession, png_path: str) -> str:
    folder = os.path.dirname(png_path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    fig = plt.figure(figsize=(8.4, 8.4))
    fig.patch.set_facecolor(BG)
    ax = fig.add_subplot(111, polar=True)
    mode_tag = "8-Point + Mirror" if session.mirror else "Full Sweep"
    render_polar_axes(ax, session, title=f"Route 4 — Measured Radiation Pattern ({mode_tag}, dBm)")
    fig.text(
        0.5,
        0.025,
        f"Measured angles: {len(session.measurements)}/{len(session.angles)} | "
        f"Total plotted: {len(session.full_pattern_points())} | Samples/angle: {session.samples_per_angle}",
        ha="center",
        color=MUTED,
        fontsize=9.5,
    )
    fig.savefig(png_path, dpi=220, facecolor=BG)
    plt.close(fig)
    return png_path


class InteractivePatternGUI:
    """Interactive dark-themed dashboard to capture angles and draw the polar pattern."""

    def __init__(self, reader: object, session: RadiationPatternSession, output_base: str):
        self.reader = reader
        self.session = session
        self.output_base = output_base
        self.saved_files: Tuple[str, str] = ("", "")
        self.auto_saved = False

        self.fig = plt.figure(figsize=(13.2, 8.0))
        self.fig.patch.set_facecolor(BG)
        if getattr(self.fig.canvas, "manager", None) is not None:
            self.fig.canvas.manager.set_window_title("Route 4 — Antenna Radiation Pattern Measurer")

        subtitle = "8 Points (0°–157.5°) + Symmetry Mirror" if session.mirror else "Full 360° Sweep"
        self.fig.suptitle(
            f"Route 4: Live Radiation Pattern ({subtitle})",
            fontsize=16.5,
            fontweight="bold",
            color=TEXT,
            y=0.96,
        )

        self.ax_polar = self.fig.add_axes([0.04, 0.16, 0.50, 0.71], polar=True)
        self.ax_live = self.fig.add_axes([0.59, 0.56, 0.37, 0.30])
        self.ax_table = self.fig.add_axes([0.59, 0.16, 0.37, 0.34])

        self._style_side_axes()

        self.live_text = self.fig.text(
            0.59, 0.90, "LIVE RSSI: Waiting for ESP32...", color=RSSI_COLOR, fontsize=11.5, fontweight="bold"
        )
        first_ang = format_angle(session.angles[0])
        self.action_text = self.fig.text(
            0.04,
            0.90,
            f"Rotate receiver to {first_ang} and click CAPTURE (or press Space).",
            color=ACCENT_AMBER,
            fontsize=11,
            fontweight="bold",
        )

        ax_btn_cap = self.fig.add_axes([0.06, 0.04, 0.28, 0.065])
        ax_btn_undo = self.fig.add_axes([0.37, 0.04, 0.22, 0.065])
        ax_btn_save = self.fig.add_axes([0.62, 0.04, 0.32, 0.065])

        self.btn_capture = Button(ax_btn_cap, self._capture_label(), color=BTN_BG, hovercolor=BTN_HOVER)
        self.btn_undo = Button(ax_btn_undo, "Undo Last [Backspace]", color=BTN_BG, hovercolor=BTN_HOVER)
        self.btn_save = Button(ax_btn_save, "Save CSV & PNG [S]", color=BTN_BG, hovercolor=BTN_HOVER)

        for btn, col in ((self.btn_capture, ACCENT_GREEN), (self.btn_undo, ACCENT_AMBER), (self.btn_save, RSSI_COLOR)):
            btn.label.set_color(col)
            btn.label.set_fontweight("bold")
            btn.label.set_fontsize(10.5)

        self.btn_capture.on_clicked(lambda _evt: self.trigger_capture())
        self.btn_undo.on_clicked(lambda _evt: self.trigger_undo())
        self.btn_save.on_clicked(lambda _evt: self.trigger_save())
        self.fig.canvas.mpl_connect("key_press_event", self._on_key)

        self._refresh_all()

    def _style_side_axes(self) -> None:
        self.ax_live.set_facecolor(CARD)
        self.ax_live.set_title("Live Incoming RSSI (Recent Samples)", color=TEXT, fontsize=11, fontweight="bold")
        self.ax_live.set_ylabel("RSSI (dBm)", color=TEXT, fontsize=9)
        self.ax_live.tick_params(colors=MUTED, labelsize=8)
        self.ax_live.grid(color="#34445A", linestyle="--", alpha=0.6)
        for sp in self.ax_live.spines.values():
            sp.set_color("#40516A")

        self.ax_table.set_facecolor(CARD)
        self.ax_table.set_xticks([])
        self.ax_table.set_yticks([])
        for sp in self.ax_table.spines.values():
            sp.set_color("#40516A")

    def _capture_label(self) -> str:
        if self.session.capturing:
            done = len(self.session.capture_buffer)
            total = self.session.samples_per_angle
            nxt = self.session.next_angle
            return f"Capturing {format_angle(nxt)} ({done}/{total})..."
        nxt = self.session.next_angle
        if nxt is None:
            return "All Angles Captured!"
        return f"Capture {format_angle(nxt)} [Space]"

    def _on_key(self, event) -> None:
        if event.key in (" ", "enter"):
            self.trigger_capture()
        elif event.key == "backspace":
            self.trigger_undo()
        elif event.key in ("s", "S"):
            self.trigger_save()

    def trigger_capture(self) -> None:
        angle = self.session.start_capture()
        if angle is not None:
            print(f"[CAPTURE] Collecting {self.session.samples_per_angle} samples at {format_angle(angle)}...")
        self._refresh_all()

    def trigger_undo(self) -> None:
        removed = self.session.undo_last()
        if removed is not None:
            self.auto_saved = False
            print(f"[UNDO] Removed angle {format_angle(removed)}. Ready to re-measure.")
        self._refresh_all()

    def trigger_save(self) -> None:
        if not self.session.measurements:
            print("[WARN] Nothing captured yet to save.")
            return
        csv_path = self.session.export_csv(f"{self.output_base}.csv")
        png_path = save_final_figure(self.session, f"{self.output_base}.png")
        self.saved_files = (csv_path, png_path)
        print(f"[SAVED] CSV: {csv_path}")
        print(f"[SAVED] PNG: {png_path}")
        self._refresh_all()

    def _refresh_all(self) -> None:
        render_polar_axes(self.ax_polar, self.session)

        self.ax_live.clear()
        self.ax_live.set_facecolor(CARD)
        self.ax_live.set_title("Live Incoming RSSI (Recent Samples)", color=TEXT, fontsize=11, fontweight="bold")
        self.ax_live.set_ylabel("RSSI (dBm)", color=TEXT, fontsize=9)
        self.ax_live.tick_params(colors=MUTED, labelsize=8)
        self.ax_live.grid(color="#34445A", linestyle="--", alpha=0.6)
        for sp in self.ax_live.spines.values():
            sp.set_color("#40516A")

        if self.session.recent_rssi:
            xs = list(range(1, len(self.session.recent_rssi) + 1))
            self.ax_live.plot(xs, self.session.recent_rssi, color=RSSI_COLOR, marker="o", markersize=4, linewidth=2)
            lo = min(self.session.recent_rssi) - 5
            hi = min(0.0, max(self.session.recent_rssi) + 5)
            self.ax_live.set_ylim(min(-85, lo), max(-20, hi))

        self.ax_table.clear()
        self.ax_table.set_facecolor(CARD)
        self.ax_table.set_xticks([])
        self.ax_table.set_yticks([])
        self.ax_table.set_title("Measured Angles (Mirrored to 360°)", color=TEXT, fontsize=11, fontweight="bold")
        nxt = self.session.next_angle
        lines = []
        for ang in self.session.angles:
            m = self.session.measurements.get(ang)
            if m is not None:
                mirror_note = f" -> {format_angle(360 - ang)}" if (self.session.mirror and 0 < ang < 180) else ""
                status = f"{m.mean_rssi_dbm:6.2f} dBm (±{m.std_db:.1f}){mirror_note}"
            elif nxt == ang and self.session.capturing:
                status = f"CAPTURING ({len(self.session.capture_buffer)}/{self.session.samples_per_angle})..."
            elif nxt == ang:
                status = "<< NEXT (rotate here)"
            else:
                status = "Pending"
            lines.append(f" {format_angle(ang):>6s} : {status}")

        self.ax_table.text(
            0.04,
            0.93,
            "\n".join(lines),
            transform=self.ax_table.transAxes,
            va="top",
            ha="left",
            family="monospace",
            fontsize=9.5,
            color=TEXT,
        )

        self.btn_capture.label.set_text(self._capture_label())
        if self.session.latest_reading is not None:
            r = self.session.latest_reading
            self.live_text.set_text(f"LIVE RSSI: {r.rssi_dbm} dBm  |  {r.ssid} (ch{r.channel})")

        if self.session.capturing:
            assert nxt is not None
            self.action_text.set_text(
                f"Hold steady at {format_angle(nxt)} — capturing {len(self.session.capture_buffer)}/{self.session.samples_per_angle}..."
            )
            self.action_text.set_color(RSSI_COLOR)
        elif self.session.is_complete:
            saved_msg = f" Saved {os.path.basename(self.saved_files[1])}" if self.saved_files[1] else ""
            self.action_text.set_text(f"All 8 angles captured & mirrored!{saved_msg}")
            self.action_text.set_color(ACCENT_GREEN)
        else:
            assert nxt is not None
            self.action_text.set_text(
                f"Rotate receiver to {format_angle(nxt)} and click 'Capture {format_angle(nxt)}' (or press Space)."
            )
            self.action_text.set_color(ACCENT_AMBER)

        self.fig.canvas.draw_idle()

    def step(self, _frame) -> None:
        try:
            incoming = self.reader.read_available()
        except SerialConnectionError as exc:
            self.action_text.set_text(f"Connection lost: {exc}")
            self.action_text.set_color(ACCENT_RED)
            self.fig.canvas.draw_idle()
            return

        if not incoming:
            return

        for r in incoming:
            done = self.session.feed_reading(r)
            if done is not None:
                print(
                    f"[DONE] {format_angle(done.angle_deg):>6s} -> Mean: {done.mean_rssi_dbm:.2f} dBm "
                    f"(std={done.std_db:.2f}, min={done.min_rssi_dbm}, max={done.max_rssi_dbm})"
                )
                if self.session.is_complete and not self.auto_saved:
                    self.auto_saved = True
                    self.trigger_save()

        self._refresh_all()

    def run(self) -> None:
        _ani = FuncAnimation(self.fig, self.step, interval=150, cache_frame_data=False)
        plt.show()


def run_headless(reader: object, session: RadiationPatternSession, output_base: str) -> Tuple[str, str]:
    print("\n=== Headless Radiation Pattern Mode ===")
    while not session.is_complete:
        nxt = session.next_angle
        assert nxt is not None
        input(
            f"Rotate receiver antenna to {format_angle(nxt)} and press [Enter] "
            f"to capture {session.samples_per_angle} samples..."
        )
        session.start_capture()
        while session.capturing:
            r = reader.read_reading()
            if r is None:
                continue
            done = session.feed_reading(r)
            if done is not None:
                print(
                    f"  -> {format_angle(done.angle_deg):>6s} saved: Mean={done.mean_rssi_dbm:.2f} dBm "
                    f"(std={done.std_db:.2f}, range=[{done.min_rssi_dbm}, {done.max_rssi_dbm}])"
                )
    csv_path = session.export_csv(f"{output_base}.csv")
    png_path = save_final_figure(session, f"{output_base}.png")
    print(f"\n[SAVED] CSV: {csv_path}")
    print(f"[SAVED] PNG: {png_path}")
    return csv_path, png_path


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(
        description="Route 4: Interactive Radiation Pattern Measurer & Polar Plotter (8-point 22.5° + Mirror default)"
    )
    ap.add_argument("--port", type=str, default=None, help="ESP32 COM port (e.g. COM5)")
    ap.add_argument("--baud", type=int, default=DEFAULT_BAUD, help=f"Baud rate (default: {DEFAULT_BAUD})")
    ap.add_argument("--bssid", type=str, default=None, help="Filter for target router BSSID")
    ap.add_argument(
        "--step",
        type=float,
        default=None,
        help="Angle step in degrees (default: 22.5 with mirror -> 8 pts; 45 with --no-mirror)",
    )
    ap.add_argument(
        "--no-mirror",
        dest="mirror",
        action="store_false",
        default=True,
        help="Measure full 360° manually instead of mirroring 0..180°",
    )
    ap.add_argument("--samples", type=int, default=10, help="Readings averaged per angle (default: 10)")
    ap.add_argument(
        "--simulate",
        "--mock",
        dest="simulate",
        action="store_true",
        help="Simulate a Monopole+Ground butterfly pattern",
    )
    ap.add_argument(
        "--no-plot",
        action="store_true",
        help="Use terminal prompts instead of live GUI, then save PNG & CSV",
    )
    ap.add_argument("--out-dir", type=str, default="data", help="Output folder for CSV and PNG (default: data)")
    return ap.parse_args(argv)


def main(argv: Optional[List[str]] = None, injected_reader: Optional[object] = None) -> int:
    args = parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")

    step = args.step if args.step is not None else (22.5 if args.mirror else 45.0)
    angles = make_angles(step_deg=step, mirror=args.mirror)
    session = RadiationPatternSession(angles=angles, samples_per_angle=args.samples, mirror=args.mirror)
    output_base = make_output_base(directory=args.out_dir)

    if injected_reader is not None:
        reader = injected_reader
    elif args.simulate:
        reader = SimulatedPatternSource(angle_provider=session.active_target_angle)
    else:
        port = _select_port(args.port)
        if not port:
            print("[ERROR] No ESP32 serial port specified or found. Pass '--port COMx' or '--simulate'.")
            return 1
        reader = SerialReader(port=port, baud=args.baud, timeout=0.2, target_bssid=args.bssid)
        try:
            reader.open()
        except SerialConnectionError as exc:
            print(f"[ERROR] Could not open serial port: {exc}", file=sys.stderr)
            return 2

    try:
        if args.no_plot:
            run_headless(reader, session, output_base)
        else:
            gui = InteractivePatternGUI(reader, session, output_base)
            gui.run()
    except KeyboardInterrupt:
        print("\n[INFO] Interrupted by user.")
    finally:
        if hasattr(reader, "close"):
            reader.close()

    return 0


if __name__ == "__main__":
    sys.exit(main())
