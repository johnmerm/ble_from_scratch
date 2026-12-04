#!/usr/bin/env python3
"""iPad pointer model and USB calibration for the BLE HID board.

A BLE mouse can only send relative moves, and iPadOS accelerates them, so to put the pointer at
a given place we measure once, with the iPad on USB, how far each report size moves it:

  - the board moves the pointer (through `send`, e.g. the controller's serial link);
  - `idevicesyslog` (libimobiledevice) streams the iPad's log, where backboardd writes
    "model point (HID r) U,V" for every mouse report: the pointer position in screen points, in
    the mouse's own frame (U grows with mouse x, V with mouse y, whatever the orientation);
  - homing (big up-left moves) pins the pointer to a known corner, so every measurement starts
    from a known place.

How iPadOS (27) treats BLE mouse reports, measured on an iPad Air 11" M3:

  - A report's movement is applied only when the *next* report arrives (empty reports don't
    count), so a move must end with a 1-count "nudge" report to release its last report.
  - The first report after a pause of IDLE_GAP_S or more travels 1.5x as far as the same report
    in a steady stream ("first" and "steady" gain tables).
  - A report shorter than the one before it moves nothing (iPadOS treats it as the pointer
    stopping), so a precise move is made of identical reports.
  - Travel is set by the report's vector length, not per axis, and is the same along x and y.

The result is saved to ~/.config/ble-hid-controller/calibration.json and used by PointerModel /
plan_move. Reports are sent every CADENCE_S seconds, here and in the controller.

    python3 ipad_pointer.py calibrate [--port /dev/ttyACM0]   # iPad on USB, unlocked
    python3 ipad_pointer.py show
"""

import argparse
import json
import math
import os
import re
import statistics
import subprocess
import threading
import time

CALIBRATION_PATH = os.path.expanduser("~/.config/ble-hid-controller/calibration.json")
CADENCE_S = 0.015          # seconds between mouse reports (controller uses the same)
HOME_REPORTS = 25          # (-127, -127) reports that always reach the corner
MAX_COUNTS = 127           # HID relative range per report and axis
PLAN_MAX_COUNTS = 64       # absolute moves use reports up to this: above it gain flattens out
PLAN_MAX_REPORTS = 12      # ... and at most this many of them
# Measured: a pause of 80 ms resets the next report to "first" travel, 30 ms never does, 50 ms
# sometimes. Precise moves wait IDLE_GAP_S first; streams keep gaps well under 50 ms.
IDLE_GAP_S = 0.1

_POINT_RE = re.compile(r"model point \(HID r\) (-?[0-9.]+),(-?[0-9.]+)")

# Used until a calibration exists: an iPad Air 11" in landscape, gains from its calibration.
DEFAULT_CALIBRATION = {
    "product": "uncalibrated",
    "size": [1180.0, 820.0],         # screen along mouse x and y, in points
    "origin": [5.27, 5.27],          # where homing ends (rounded corner)
    # [counts per report, points per count: first report after a pause, steady stream]
    "gain": [[1, 0.41, 0.28], [8, 0.89, 0.59], [32, 2.57, 1.72], [64, 4.73, 3.15],
             [96, 5.72, 3.81], [127, 5.80, 3.87]],
    "y_ratio": 1.0,
    "calibrated": False,
}


# ── Model ─────────────────────────────────────────────────────────────────────

class PointerModel:
    """Predicts pointer travel for reports, in screen points.

    Coordinates are iPadOS's own "model point" frame: the screen in points, u along mouse x, v
    along mouse y, from (0, 0) at the corner up-left moves reach, to size (W, H). Homing ends at
    `origin`, a few points in from (0, 0) because the screen's corners are rounded.
    """

    def __init__(self, calibration=None, max_counts=MAX_COUNTS):
        cal = calibration or DEFAULT_CALIBRATION
        self.calibration = cal
        self.width, self.height = cal["size"]
        self.origin = tuple(cal.get("origin", (0.0, 0.0)))
        self.y_ratio = cal.get("y_ratio", 1.0)
        rows = sorted([float(r[0]), float(r[1]), float(r[-1])] for r in cal["gain"])
        # Only report sizes up to the largest measured one are used.
        self.max_counts = int(min(max_counts, MAX_COUNTS, rows[-1][0]))
        self._steps = [r[0] for r in rows]
        self._first = [r[1] for r in rows]
        self._steady = [r[2] for r in rows]

    @property
    def calibrated(self):
        return bool(self.calibration.get("calibrated"))

    def rotated(self):
        """The same calibration with the screen turned 90 degrees (width and height swapped)."""
        cal = dict(self.calibration)
        cal["size"] = [self.height, self.width]
        cal["origin"] = [self.origin[1], self.origin[0]]
        return PointerModel(cal, self.max_counts)

    def _gain(self, g, counts):
        s = self._steps
        if counts <= s[0]:
            return g[0]
        for i in range(1, len(s)):
            if counts <= s[i]:
                t = (counts - s[i - 1]) / (s[i] - s[i - 1])
                return g[i - 1] + t * (g[i] - g[i - 1])
        return g[-1]

    def travel(self, counts, first=False):
        """Points travelled by one report of vector length `counts` (may be fractional)."""
        counts = min(abs(counts), self.max_counts)
        return counts * self._gain(self._first if first else self._steady, counts)

    def counts_for(self, points):
        """Steady-stream report length (0..max_counts) that travels closest to `points`."""
        best, best_err = 0, abs(points)
        for c in range(1, self.max_counts + 1):
            err = abs(self.travel(c) - points)
            if err < best_err:
                best, best_err = c, err
        return best

    def scale_counts(self, du, dv):
        """Counts (cx, cy) for a steady-stream report travelling about (du, dv) points."""
        dv_x = dv / self.y_ratio
        dist = math.hypot(du, dv_x)
        if dist < 0.01:
            return 0, 0
        c = self.counts_for(min(dist, self.travel(self.max_counts)))
        lim = self.max_counts
        return (max(-lim, min(lim, round(c * du / dist))),
                max(-lim, min(lim, round(c * dv_x / dist))))


def plan_move(model, du, dv, max_counts=PLAN_MAX_COUNTS, max_reports=PLAN_MAX_REPORTS):
    """A precise move by (du, dv) points, to send after the pointer has been still for IDLE_GAP_S.

    Returns (n, cx, cy, (pu, pv)): send n identical reports (cx, cy) CADENCE_S apart, then a
    nudge (see nudge()); (pu, pv) is the predicted travel. n is 0 for moves under a point.
    """
    dv_x = dv / model.y_ratio
    dist = math.hypot(du, dv_x)
    if dist < 1.0:
        return 0, 0, 0, (0.0, 0.0)
    ux, uy = du / dist, dv_x / dist
    lim = min(max_counts, model.max_counts)
    best = None
    for n in range(1, max_reports + 1):
        for c in range(1, lim + 1):
            cx, cy = round(c * ux), round(c * uy)
            length = math.hypot(cx, cy)
            if length == 0 or max(abs(cx), abs(cy)) > lim:
                continue
            t = model.travel(length, first=True) + (n - 1) * model.travel(length)
            pu, pv = t * cx / length, t * cy / length * model.y_ratio
            err = math.hypot(pu - du, pv - dv)
            # Prefer fewer reports unless more of them are clearly more accurate.
            if best is None or err < best[0] - 0.5:
                best = (err, n, cx, cy, (pu, pv))
        if best and best[0] < 1.0:
            break
    _, n, cx, cy, pred = best
    return n, cx, cy, pred


def nudge(cx, cy, flip=False):
    """The 1-count report that releases a move's last report: across the move's direction, so
    it adds nothing along it; being shorter than that report, iPadOS doesn't move it at all.
    Alternate `flip` between moves so tiny moves (where it might) cancel out."""
    s = -1 if flip else 1
    return (0, s) if abs(cx) >= abs(cy) else (s, 0)


def load_calibration(path=CALIBRATION_PATH):
    try:
        with open(path, encoding="utf-8") as f:
            cal = json.load(f)
    except (OSError, ValueError):
        return None
    return cal if "origin" in cal else None     # older formats measured the wrong thing


def save_calibration(cal, path=CALIBRATION_PATH):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cal, f, indent=2)
    os.replace(tmp, path)


# ── iPad over USB ─────────────────────────────────────────────────────────────

def device_product():
    """The iPad's model identifier (e.g. iPad15,3) from `ideviceinfo`, or None without one."""
    try:
        r = subprocess.run(["ideviceinfo", "-k", "ProductType"], capture_output=True,
                           text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout.strip() if r.returncode == 0 and r.stdout.strip() else None


class PointerLog:
    """Follows the iPad's pointer through `idevicesyslog` (backboardd "model point" lines)."""

    def __init__(self):
        self.points = []           # [(time, u, v)], one per mouse report the iPad received
        self._lock = threading.Lock()
        self._proc = subprocess.Popen(
            ["idevicesyslog", "--no-colors", "-p", "backboardd", "-m", "model point (HID r)"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1)
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for line in self._proc.stdout:
            m = _POINT_RE.search(line)
            if m:
                with self._lock:
                    self.points.append((time.time(), float(m.group(1)), float(m.group(2))))

    def mark(self):
        with self._lock:
            return len(self.points)

    def since(self, mark):
        with self._lock:
            return [(u, v) for _, u, v in self.points[mark:]]

    def settled(self, quiet=0.35, timeout=4.0):
        """Waits until no new position has arrived for `quiet` seconds; returns the last one."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            with self._lock:
                last = self.points[-1] if self.points else None
            if last is not None and time.time() - last[0] >= quiet:
                return last[1], last[2]
            time.sleep(0.05)
        with self._lock:
            return (self.points[-1][1], self.points[-1][2]) if self.points else None

    def close(self):
        self._proc.terminate()


# ── Calibration ───────────────────────────────────────────────────────────────

class CalibrationError(Exception):
    pass


def calibrate(send, log=print, steps=(1, 2, 3, 4, 6, 8, 12, 16, 24, 32, 48, 64, 96, 127)):
    """Measures how far the iPad moves its pointer for each report size. `send(cmd)` sends one
    board command (e.g. "m 10 0"). Needs the iPad on USB, unlocked and paired with the board.
    Returns the calibration dict (also suitable for save_calibration)."""
    product = device_product()
    if not product:
        raise CalibrationError("no iPad found over USB (is it plugged in, unlocked and trusted?)")
    log(f"iPad {product}")

    plog = PointerLog()
    try:
        def burst(cx, cy, n):
            for _ in range(n):
                send(f"m {cx} {cy}")
                time.sleep(CADENCE_S)

        def home(sign=-1):
            burst(sign * MAX_COUNTS, sign * MAX_COUNTS, HOME_REPORTS)
            burst(-sign, 0, 1)      # nudge: releases the last homing report
            pos = plog.settled()
            if pos is None:
                raise CalibrationError("no pointer positions in the iPad log: is the board "
                                       "connected over Bluetooth and the iPad unlocked?")
            return pos

        time.sleep(1.0)              # let idevicesyslog connect
        burst(5, 5, 3)               # wake the pointer
        far = home(+1)
        origin = home(-1)
        # Both homings stop the same distance short of their corner (rounded corners).
        width, height = round(far[0] + origin[0], 1), round(far[1] + origin[1], 1)
        if far[0] - origin[0] < 100 or far[1] - origin[1] < 100:
            raise CalibrationError("the pointer barely moved: check the Bluetooth connection")
        log(f"screen {width:.0f} x {height:.0f} points along mouse x / y "
            f"(homing ends at {origin[0]:.1f},{origin[1]:.1f})")

        def run(s, k, along):
            """Travel of each of k reports of s counts along one axis, from the home corner.
            Returns the list, cut where the pointer reached the far edge."""
            home()
            m = plog.mark()
            v = (s, 0) if along == 0 else (0, s)
            burst(*v, k)
            time.sleep(0.2)
            burst(1 if along else 0, 0 if along else 1, 1)     # nudge
            plog.settled()
            pos = [origin] + plog.since(m)
            limit = far[along] - 1
            moves = []
            # pos[1] is the held last homing report (pinned in the corner); pos[2:] are ours.
            for a, b in zip(pos[1:], pos[2:]):
                if b[along] >= limit:
                    break
                moves.append(b[along] - a[along])
            return moves

        def measure(s, along):
            """(first, steady) points per count for reports of s counts, or None if one report
            already reaches the far edge."""
            limit = far[along] - origin[along]
            guess = (gains[-1][2] if gains else 0.3) * s
            k = max(2, min(8, int(0.7 * limit / max(guess, 1)) + 1))
            moves = run(s, k, along)
            if not moves:
                return None
            if moves[0] <= 0:
                raise CalibrationError(f"the pointer did not move for {s} counts")
            first = moves[0] / s
            steady = statistics.median(moves[1:]) / s if len(moves) > 1 else None
            return round(first, 4), (round(steady, 4) if steady else None)

        gains = []
        for s in steps:
            m = measure(s, 0)
            if m is None:
                log(f"  {s:3d} counts/report: one report already crosses the screen; stopping here")
                break
            first, steady = m
            if steady is None:          # only one report fits: assume the last first/steady ratio
                ratio = gains[-1][1] / gains[-1][2] if gains else 1.5
                steady = round(first / ratio, 4)
            gains.append([s, first, steady])
            log(f"  {s:3d} counts/report: first {first:6.3f}, steady {steady:6.3f} points per count")
        if len(gains) < 3:
            raise CalibrationError("too few report sizes could be measured")

        # iPadOS should treat both axes alike; check once at a mid step.
        s_check = 8 if any(g[0] == 8 for g in gains) else gains[len(gains) // 2][0]
        gx = next(g[2] for g in gains if g[0] == s_check)
        my = measure(s_check, 1)
        y_ratio = round(my[1] / gx, 4) if my and my[1] else 1.0
        log(f"y/x gain ratio: {y_ratio:.3f}")

        return {
            "product": product,
            "size": [width, height],
            "origin": [round(origin[0], 2), round(origin[1], 2)],
            "gain": gains,
            "y_ratio": y_ratio,
            "cadence_ms": CADENCE_S * 1000,
            "calibrated": True,
            "date": time.strftime("%Y-%m-%d %H:%M"),
        }
    finally:
        plog.close()


def check(send, cal, targets, log=print):
    """Homes, then makes planned moves to `targets` (u, v) and logs where the pointer really went
    (no re-syncing, so errors accumulate as they would in the controller)."""
    model = PointerModel(cal)
    plog = PointerLog()
    try:
        def burst(cx, cy, n):
            for _ in range(n):
                send(f"m {cx} {cy}")
                time.sleep(CADENCE_S)
        time.sleep(1.0)
        burst(-MAX_COUNTS, -MAX_COUNTS, HOME_REPORTS)
        burst(1, 0, 1)
        plog.settled()
        pos, flip, errs = model.origin, False, []
        for tu, tv in targets:
            time.sleep(IDLE_GAP_S)
            n, cx, cy, (pu, pv) = plan_move(model, tu - pos[0], tv - pos[1])
            burst(cx, cy, n)
            if n:
                burst(*nudge(cx, cy, flip), 1)
                flip = not flip
            pos = (pos[0] + pu, pos[1] + pv)
            r = plog.settled()
            real = r
            err = math.hypot(real[0] - tu, real[1] - tv)
            errs.append(err)
            log(f"  target ({tu:6.1f},{tv:6.1f})  real ({real[0]:6.1f},{real[1]:6.1f})  "
                f"error {err:5.1f}  [{n} x ({cx},{cy})]")
        return errs
    finally:
        plog.close()


# ── CLI ───────────────────────────────────────────────────────────────────────

def _main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["calibrate", "check", "show"])
    ap.add_argument("--port", help="board serial port (default: auto-detect)")
    args = ap.parse_args()

    if args.command == "show":
        cal = load_calibration()
        print(json.dumps(cal, indent=2) if cal else f"no calibration at {CALIBRATION_PATH}")
        return

    import random
    import serial
    from hidserial import find_hid_port
    port = args.port or find_hid_port()
    if not port:
        raise SystemExit("no board found; pass --port")
    with serial.Serial(port, 115200, timeout=0.1) as ser:
        def send(cmd):
            ser.write(f"{cmd}\n".encode())
            ser.flush()
            ser.reset_input_buffer()   # discard the board's echo so its buffer never fills
        if args.command == "calibrate":
            cal = calibrate(send)
            save_calibration(cal)
            print(f"saved {CALIBRATION_PATH}")
        else:
            cal = load_calibration()
            if not cal:
                raise SystemExit("no calibration yet: run calibrate first")
            w, h = cal["size"]
            rnd = random.Random(1)
            targets = [(rnd.uniform(20, w - 20), rnd.uniform(20, h - 20)) for _ in range(12)]
            errs = check(send, cal, targets + [(15, 15), (w - 15, h - 15)])
            print(f"mean error {sum(errs) / len(errs):.1f} points, worst {max(errs):.1f}")


if __name__ == "__main__":
    _main()
