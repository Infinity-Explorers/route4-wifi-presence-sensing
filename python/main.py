"""
Main Integration Application for Route 4: Wi-Fi Presence Sensing.
Coordinated by Mostafa (Member 4 - Integration Lead).

Connects:
- Member 1: ESP32 Firmware Telemetry (`esp32_wifi_scanner.ino`)
- Member 2: Serial Reader & CSV Data Logger (`serial_reader.py`, `data_logger.py`)
- Member 3: Real-Time Signal Analysis & Dark-Themed GUI Visualizer (`visualizer.py`)
"""

from __future__ import annotations

import argparse
import logging
import os
import random
import signal
import sys
import time
from typing import Optional, List, Iterator

# Ensure python directory is in sys.path
sys.path.insert(0, os.path.dirname(__file__))

from serial_reader import (
    DEFAULT_BAUD,
    Reading,
    SerialConnectionError,
    SerialReader,
    available_ports,
)
from data_logger import (
    CSVLogger,
    DataLoggerError,
    make_session_path,
    SUGGESTED_LABELS,
)
from visualizer import BaselineTracker, RSSIVisualizer

log = logging.getLogger("route4.main")


class SimulatedSerialSource:
    """Generates synthetic RSSI readings conforming to the agreed data contract."""

    def __init__(self, target_bssid: str = "AA:BB:CC:DD:EE:FF", target_ssid: str = "LabRouter"):
        self.target_bssid = target_bssid.upper()
        self.target_ssid = target_ssid
        self.base_rssi = -55.0
        self.cycle = 0
        self.start_time = time.monotonic()
        self._last_emit = 0.0
        self.emit_interval_s = 0.3

    def read_available(self) -> List[Reading]:
        """Non-blocking simulated source generating ~1 reading every 300ms."""
        now = time.monotonic()
        if self._last_emit and (now - self._last_emit) < self.emit_interval_s:
            return []
        self._last_emit = now
        return [self._next_reading(now)]

    def _next_reading(self, now: Optional[float] = None) -> Reading:
        t_now = time.monotonic() if now is None else now
        self.cycle += 1
        elapsed_ms = int((t_now - self.start_time) * 1000)

        # Simulate movement disturbance every 15-22 cycles
        is_movement = (self.cycle % 35) in range(15, 23)
        noise = random.gauss(0, 5.0 if is_movement else 0.8)
        rssi = int(round(self.base_rssi + noise))
        rssi = max(-95, min(-20, rssi))

        return Reading(
            esp32_millis=elapsed_ms,
            ssid=self.target_ssid,
            bssid=self.target_bssid,
            channel=6,
            rssi_dbm=rssi,
        )

    def read_reading(self) -> Optional[Reading]:
        time.sleep(self.emit_interval_s)
        return self._next_reading()

    def readings(self) -> Iterator[Reading]:
        while True:
            r = self.read_reading()
            if r is not None:
                yield r

    def close(self) -> None:
        pass


def parse_arguments(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Route 4: Integrated Wi-Fi Presence Sensing System"
    )
    parser.add_argument(
        "--port",
        type=str,
        default=None,
        help="ESP32 serial port (e.g. COM3 or /dev/ttyUSB0). If omitted, scans available ports.",
    )
    parser.add_argument(
        "--baud",
        type=int,
        default=DEFAULT_BAUD,
        help=f"Serial baud rate (default: {DEFAULT_BAUD})",
    )
    parser.add_argument(
        "--label",
        type=str,
        default="EMPTY",
        help="Experimental session label: EMPTY, OCCUPIED_STILL, MOVEMENT, or custom label",
    )
    parser.add_argument(
        "--bssid",
        type=str,
        default=None,
        help="Target router BSSID filter (e.g. AA:BB:CC:DD:EE:FF)",
    )
    parser.add_argument(
        "--calibrate",
        type=int,
        default=15,
        help="Number of initial samples to establish the empty-room baseline (default: 15)",
    )
    parser.add_argument(
        "--simulate",
        "--mock",
        dest="simulate",
        action="store_true",
        help="Run in simulation mode without physical ESP32 hardware",
    )
    parser.add_argument(
        "--no-plot",
        action="store_true",
        help="Disable GUI and run in headless console logging mode",
    )
    parser.add_argument(
        "--out",
        type=str,
        default=None,
        help="Custom CSV destination path (default: data/<label>_<UTC_TIMESTAMP>.csv)",
    )
    parser.add_argument(
        "--duration",
        type=float,
        default=None,
        help="Stop session after N seconds",
    )
    parser.add_argument(
        "--max-records",
        type=int,
        default=None,
        help="Stop session after N valid records",
    )
    return parser.parse_args(argv)


def select_port(explicit_port: Optional[str]) -> Optional[str]:
    """Resolves COM port or prompts the user with available ports."""
    if explicit_port:
        return explicit_port

    ports = available_ports()
    if not ports:
        return None

    if len(ports) == 1:
        print(f"[INFO] Auto-selected single available port: {ports[0][0]} ({ports[0][1]})")
        return ports[0][0]

    # Prefer well-known ESP32 USB-UART bridges if uniquely identifiable
    usb_keywords = ("cp210", "ch340", "ch341", "ch9102", "ftdi", "usb serial", "usb jtag", "esp32")
    candidates = [
        (dev, desc)
        for dev, desc in ports
        if any(k in (desc or "").lower() for k in usb_keywords)
    ]
    if len(candidates) == 1:
        print(f"[INFO] Auto-selected ESP32 USB port: {candidates[0][0]} ({candidates[0][1]})")
        return candidates[0][0]

    print("\nAvailable COM Ports:")
    for idx, (p, desc) in enumerate(ports, start=1):
        print(f"  [{idx}] {p} - {desc}")
    print("Please specify a port using '--port <PORT>' or run with '--simulate'.\n")
    return None


def print_banner(mode: str, label: str, csv_path: str, baud: int) -> None:
    print("=" * 65)
    print("   ROUTE 4: WI-FI RSSI PRESENCE SENSING SYSTEM")
    print("=" * 65)
    print(f"  Mode           : {mode}")
    print(f"  Session Label  : {label}")
    print(f"  CSV Output     : {csv_path}")
    print(f"  Baud Rate      : {baud}")
    print("  Controls       : Press Ctrl+C or close plot window to stop")
    print("=" * 65 + "\n")


def _print_silence_diagnostic(reader: object, silence_seconds: float) -> None:
    stats = getattr(reader, "stats", None)
    if stats is not None and stats.ignored > 0 and stats.valid == 0:
        print(
            f"[WARN] No DATA records for {silence_seconds:.0f}s, "
            f"but {stats.ignored} non-DATA line(s) arrived from ESP32 "
            "(likely 'Target Router Not Found'). Check targetSSID in esp32_wifi_scanner.ino!",
            file=sys.stderr,
        )
    elif stats is not None and stats.filtered > 0 and stats.valid == 0:
        print(
            f"[WARN] {stats.filtered} record(s) ignored due to --bssid filter. "
            "Check that --bssid matches your router!",
            file=sys.stderr,
        )
    else:
        print(
            f"[WARN] No valid readings for {silence_seconds:.0f}s - "
            "check ESP32 USB cable, baud rate (115200), and router 2.4 GHz broadcast.",
            file=sys.stderr,
        )


def main(argv: Optional[List[str]] = None, injected_reader: Optional[object] = None) -> int:
    args = parse_arguments(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")

    if args.label not in SUGGESTED_LABELS:
        print(
            f"[NOTE] Custom session label '{args.label}' "
            f"(standard labels: {', '.join(SUGGESTED_LABELS)})."
        )

    # 1. Resolve Data Source
    reader = injected_reader
    if reader is not None:
        mode_str = "INJECTED SOURCE"
    elif args.simulate:
        reader = SimulatedSerialSource(target_bssid=args.bssid or "AA:BB:CC:DD:EE:FF")
        mode_str = "SIMULATION (Synthetic Telemetry)"
    else:
        port = select_port(args.port)
        if not port:
            print("[ERROR] No ESP32 serial port specified or found.")
            print("Tip: Connect your ESP32 or pass '--simulate' to test without hardware.")
            return 1
        serial_timeout = 0.5 if args.no_plot else 0.2
        reader = SerialReader(
            port=port,
            baud=args.baud,
            timeout=serial_timeout,
            target_bssid=args.bssid,
        )
        try:
            reader.open()
        except SerialConnectionError as exc:
            print(f"[ERROR] Failed to open serial port: {exc}", file=sys.stderr)
            return 2
        mode_str = f"LIVE ESP32 ({port})"

    # 2. Setup CSV Logger
    csv_path = args.out or make_session_path(args.label)
    try:
        logger = CSVLogger(csv_path, extra_columns=["baseline_dbm", "status", "session_label"])
        logger.open()
    except DataLoggerError as exc:
        print(f"[ERROR] Could not initialize CSV logger: {exc}", file=sys.stderr)
        if reader and hasattr(reader, "close"):
            reader.close()
        return 3

    print_banner(mode_str, args.label, csv_path, args.baud)

    # 3. Setup Metrics Tracking
    session_start = time.monotonic()
    last_valid_time = session_start
    silence_warn_interval = 8.0
    valid_count = 0
    possible_change_count = 0
    rssi_min: Optional[int] = None
    rssi_max: Optional[int] = None
    rssi_sum = 0
    final_baseline: Optional[float] = None
    running = True

    def handle_sigint(signum, frame):
        nonlocal running
        print("\n[INFO] Interrupt caught, completing session...")
        running = False

    signal.signal(signal.SIGINT, handle_sigint)

    # 4. Live Visualization vs Headless Mode
    if not args.no_plot:
        import matplotlib.pyplot as plt
        from matplotlib.animation import FuncAnimation

        vis = RSSIVisualizer(
            calibration_count=args.calibrate,
            title=f"Route 4: Wi-Fi Presence Sensing [{args.label}]",
        )

        def on_anim_frame(_):
            nonlocal valid_count, possible_change_count, rssi_min, rssi_max, rssi_sum
            nonlocal last_valid_time, final_baseline, running

            if not running:
                plt.close(vis.fig)
                return vis.line, vis.rssi_text, vis.status_text

            now = time.monotonic()
            elapsed = now - session_start
            if args.duration and elapsed >= args.duration:
                print("\n[INFO] Target duration reached.")
                running = False
                plt.close(vis.fig)
                return vis.line, vis.rssi_text, vis.status_text

            if args.max_records and valid_count >= args.max_records:
                print("\n[INFO] Target max records reached.")
                running = False
                plt.close(vis.fig)
                return vis.line, vis.rssi_text, vis.status_text

            try:
                incoming = reader.read_available()
            except SerialConnectionError as exc:
                print(f"\n[ERROR] Connection lost: {exc}", file=sys.stderr)
                running = False
                plt.close(vis.fig)
                return vis.line, vis.rssi_text, vis.status_text

            if not incoming:
                if now - last_valid_time >= silence_warn_interval:
                    _print_silence_diagnostic(reader, now - last_valid_time)
                    last_valid_time = now
                return vis.update_plot()

            last_valid_time = now
            for r in incoming:
                status, _ = vis.add_reading(r.rssi_dbm, elapsed_seconds=round(elapsed, 2))
                baseline_val = vis.baseline_mean if vis.is_calibrated else ""
                final_baseline = vis.baseline_mean
                logger.log(
                    r,
                    baseline_dbm=baseline_val,
                    status=status,
                    session_label=args.label,
                )

                valid_count += 1
                if status == "POSSIBLE_CHANGE":
                    possible_change_count += 1
                rssi_sum += r.rssi_dbm
                rssi_min = r.rssi_dbm if rssi_min is None else min(rssi_min, r.rssi_dbm)
                rssi_max = r.rssi_dbm if rssi_max is None else max(rssi_max, r.rssi_dbm)

                indicator = " [!]" if status == "POSSIBLE_CHANGE" else "    "
                print(
                    f"[{valid_count:4d}] {r.rssi_dbm:3d} dBm | ch{r.channel:2d} | Status: {status:<20}{indicator}"
                )

                if args.max_records and valid_count >= args.max_records:
                    break

            return vis.update_plot()

        _ani = FuncAnimation(vis.fig, on_anim_frame, interval=200, cache_frame_data=False)
        try:
            plt.show()
        except KeyboardInterrupt:
            pass

    else:
        # Headless console logging with identical baseline & status detection
        print("[INFO] Running in headless mode (no GUI).")
        tracker = BaselineTracker(calibration_count=args.calibrate)
        try:
            while running:
                now = time.monotonic()
                elapsed = now - session_start
                if args.duration and elapsed >= args.duration:
                    break
                if args.max_records and valid_count >= args.max_records:
                    break

                try:
                    r = reader.read_reading()
                except SerialConnectionError as exc:
                    print(f"\n[ERROR] Connection lost: {exc}", file=sys.stderr)
                    break

                if r is None:
                    if now - last_valid_time >= silence_warn_interval:
                        _print_silence_diagnostic(reader, now - last_valid_time)
                        last_valid_time = now
                    continue

                last_valid_time = time.monotonic()
                status, _, _ = tracker.evaluate(r.rssi_dbm)
                baseline_val = tracker.baseline_mean if tracker.is_calibrated else ""
                final_baseline = tracker.baseline_mean

                logger.log(
                    r,
                    baseline_dbm=baseline_val,
                    status=status,
                    session_label=args.label,
                )

                valid_count += 1
                if status == "POSSIBLE_CHANGE":
                    possible_change_count += 1
                rssi_sum += r.rssi_dbm
                rssi_min = r.rssi_dbm if rssi_min is None else min(rssi_min, r.rssi_dbm)
                rssi_max = r.rssi_dbm if rssi_max is None else max(rssi_max, r.rssi_dbm)

                indicator = " [!]" if status == "POSSIBLE_CHANGE" else "    "
                print(
                    f"[{valid_count:4d}] {r.rssi_dbm:3d} dBm | ch{r.channel:2d} | {r.ssid} | Status: {status:<20}{indicator}"
                )
        except KeyboardInterrupt:
            pass

    # 5. Clean teardown and Summary Report
    duration_total = round(time.monotonic() - session_start, 1)
    logger.close()
    if reader and hasattr(reader, "close"):
        reader.close()

    mean_rssi = round(rssi_sum / valid_count, 2) if valid_count > 0 else 0.0

    print("\n" + "=" * 50)
    print("       ROUTE 4: SESSION SUMMARY REPORT")
    print("=" * 50)
    print(f"  Condition Label : {args.label}")
    print(f"  Records Saved   : {valid_count}")
    print(f"  Duration        : {duration_total} seconds")
    if final_baseline is not None:
        print(f"  Baseline Mean   : {final_baseline} dBm")
    print(f"  Possible Change : {possible_change_count} sample(s)")
    print(f"  RSSI Min        : {rssi_min} dBm")
    print(f"  RSSI Max        : {rssi_max} dBm")
    print(f"  RSSI Mean       : {mean_rssi} dBm")
    print(f"  Saved File      : {csv_path}")
    print("=" * 50 + "\n")

    return 0


if __name__ == "__main__":
    sys.exit(main())
