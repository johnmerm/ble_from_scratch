#!/usr/bin/env python3
"""
ESP32 BLE HID Controller

Drives the BLE HID board (T-QT Pro / C3 SuperMini firmware) over USB serial: one pad, shaped
like the iPad's screen, is both the trackpad and the keyboard. Move the laptop mouse over it to
move the iPad pointer, click / drag / scroll on it, and type while the mouse is over it.

Keys: with "Physical keys" (Linux) the pad sends the key you pressed, not its character, so
the iPad's own layout decides the letter: set the iPad to Greek (Ctrl+Space or "iPad language"
cycles its hardware-keyboard languages) and type Greek whatever the laptop's layout is.

Absolute mode: a spot on the pad is a spot on the iPad screen. iPadOS only takes relative
mouse moves (and accelerates them), so the controller keeps an estimate of where the pointer is
and makes precise moves using the calibration from ipad_pointer.py ("Calibrate" with the iPad
on USB; without it a built-in iPad Air 11" calibration is used). Home re-syncs it; so does any
move to the very edge of the pad. Relative mode: an ordinary trackpad.
"""

import queue
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk

import serial

import ipad_pointer as ip
from hidserial import list_ports

# Physical keys: Linux evdev key code (X11 keycode - 8) -> USB HID usage (keyboard page 0x07).
# The iPad turns usages into characters with *its* layout, so Greek etc. work when the iPad is
# set to them, whatever the laptop's layout is.
EVDEV_TO_HID = {
    1: 0x29, 2: 0x1E, 3: 0x1F, 4: 0x20, 5: 0x21, 6: 0x22, 7: 0x23, 8: 0x24, 9: 0x25, 10: 0x26,
    11: 0x27, 12: 0x2D, 13: 0x2E, 14: 0x2A, 15: 0x2B, 16: 0x14, 17: 0x1A, 18: 0x08, 19: 0x15,
    20: 0x17, 21: 0x1C, 22: 0x18, 23: 0x0C, 24: 0x12, 25: 0x13, 26: 0x2F, 27: 0x30, 28: 0x28,
    30: 0x04, 31: 0x16, 32: 0x07, 33: 0x09, 34: 0x0A, 35: 0x0B, 36: 0x0D, 37: 0x0E, 38: 0x0F,
    39: 0x33, 40: 0x34, 41: 0x35, 43: 0x31, 44: 0x1D, 45: 0x1B, 46: 0x06, 47: 0x19, 48: 0x05,
    49: 0x11, 50: 0x10, 51: 0x36, 52: 0x37, 53: 0x38, 55: 0x55, 57: 0x2C, 58: 0x39,
    59: 0x3A, 60: 0x3B, 61: 0x3C, 62: 0x3D, 63: 0x3E, 64: 0x3F, 65: 0x40, 66: 0x41, 67: 0x42,
    68: 0x43, 69: 0x53, 70: 0x47, 71: 0x5F, 72: 0x60, 73: 0x61, 74: 0x56, 75: 0x5C, 76: 0x5D,
    77: 0x5E, 78: 0x57, 79: 0x59, 80: 0x5A, 81: 0x5B, 82: 0x62, 83: 0x63, 86: 0x64, 87: 0x44,
    88: 0x45, 96: 0x58, 98: 0x54, 99: 0x46, 102: 0x4A, 103: 0x52, 104: 0x4B, 105: 0x50,
    106: 0x4F, 107: 0x4D, 108: 0x51, 109: 0x4E, 110: 0x49, 111: 0x4C, 119: 0x48, 127: 0x65,
}
# Modifier keys -> bit in the HID report's modifier byte (Alt = Option, Super = Command).
EVDEV_MOD_BITS = {29: 0x01, 42: 0x02, 56: 0x04, 125: 0x08, 97: 0x10, 54: 0x20, 100: 0x40, 126: 0x80}
HID_SPACE, MOD_LCTRL = 0x2C, 0x01

TICK_S = 0.005           # worker loop period
PAD_FLUSH_S = ip.CADENCE_S
EDGE_PT = 4              # targets this close to an edge push past it (re-syncs the estimate)
OVERSHOOT_PT = 40


class Mover(threading.Thread):
    """Owns the serial port: sends queued commands in order and makes the pointer follow.

    Absolute mode: `target` (u, v in screen points, mouse frame) is where the pointer should
    be; after the pointer has been still for IDLE_GAP_S the worker plans and sends a precise move
    there and updates `est`. Commands queued with sync=True (clicks, presses, keys) wait until the
    pointer has arrived. Relative mode: `rel` accumulates points to move, sent every cadence.
    """

    def __init__(self, ser, model):
        super().__init__(daemon=True)
        self.ser = ser
        self.model = model
        self.absolute = True
        self.est = None            # estimated pointer position; None = unknown (home first)
        self.target = None
        self.rel = [0.0, 0.0]
        self.cmds = queue.Queue()
        self.lock = threading.Lock()
        self.last_report = 0.0
        self.flip = False
        self.paused = threading.Event()     # set while calibrating (it sends on its own)
        self.stopped = threading.Event()
        self.error = None

    # -- called from the GUI thread --
    def send(self, cmd, sync=False):
        self.cmds.put((cmd, sync))

    def home(self):
        self.cmds.put(("<home>", False))

    def stop(self):
        self.stopped.set()

    # -- worker --
    def write(self, cmd):
        with self.lock:
            self.ser.write(f"{cmd}\n".encode())
            self.ser.flush()
            self.ser.reset_input_buffer()     # drop the board's echo so its buffer never fills
        if cmd.startswith("m ") and cmd.split()[1:3] != ["0", "0"]:
            self.last_report = time.time()

    def burst(self, cx, cy, n):
        for _ in range(n):
            self.write(f"m {cx} {cy}")
            time.sleep(ip.CADENCE_S)

    def do_home(self):
        self.burst(-ip.MAX_COUNTS, -ip.MAX_COUNTS, ip.HOME_REPORTS)
        self.burst(1, 0, 1)       # releases the last homing report; moves nothing itself
        self.est = self.model.origin

    def run(self):
        try:
            while not self.stopped.is_set():
                if self.paused.is_set():
                    time.sleep(0.05)
                    continue
                self.step()
                time.sleep(TICK_S)
        except (serial.SerialException, OSError) as e:
            self.error = e

    def step(self):
        # A synced command waits until the absolute move in progress has landed.
        try:
            cmd, sync = self.cmds.queue[0]
        except IndexError:
            cmd = None
        if cmd is not None and not (sync and self.absolute and self.needs_move()):
            self.cmds.get()
            if cmd == "<home>":
                self.do_home()
            else:
                self.write(cmd)
            return
        if self.absolute:
            if self.est is None and self.target is not None:
                self.do_home()
            elif self.needs_move() and time.time() - self.last_report >= ip.IDLE_GAP_S:
                self.move_to_target()
        elif time.time() - self.last_report >= PAD_FLUSH_S:
            self.flush_rel()

    def needs_move(self):
        if self.target is None:
            return False
        if self.est is None:
            return True
        return abs(self.target[0] - self.est[0]) >= 1 or abs(self.target[1] - self.est[1]) >= 1

    def move_to_target(self):
        m = self.model
        tu, tv = self.target
        eu, ev = self.est
        # Pushing past an edge pins the pointer there: the estimate becomes exact on that axis.
        aim_u = -OVERSHOOT_PT if tu <= EDGE_PT else m.width + OVERSHOOT_PT if tu >= m.width - EDGE_PT else tu
        aim_v = -OVERSHOOT_PT if tv <= EDGE_PT else m.height + OVERSHOOT_PT if tv >= m.height - EDGE_PT else tv
        n, cx, cy, (pu, pv) = ip.plan_move(m, aim_u - eu, aim_v - ev)
        if n == 0:
            self.est = (tu, tv)
            return
        self.burst(cx, cy, n)
        self.burst(*ip.nudge(cx, cy, self.flip), 1)
        self.flip = not self.flip
        nu = min(max(eu + pu, 0.0), m.width)
        nv = min(max(ev + pv, 0.0), m.height)
        # Within a point of the target counts as arrived (the plan's own resolution).
        if abs(nu - tu) < 1.5 and abs(nv - tv) < 1.5:
            nu, nv = tu, tv
        self.est = (nu, nv)

    def flush_rel(self):
        du, dv = self.rel
        cx, cy = self.model.scale_counts(du, dv)
        if cx == 0 and cy == 0:
            return
        length = (cx * cx + cy * cy) ** 0.5
        t = self.model.travel(length)
        self.rel[0] -= t * cx / length
        self.rel[1] -= t * cy / length * self.model.y_ratio
        self.write(f"m {cx} {cy}")


class HIDController:
    def __init__(self, root):
        self.root = root
        self.root.title("ESP32 BLE HID Controller")
        self.root.geometry("820x700")
        self.root.minsize(520, 420)

        self.serial_port = None
        self.mover = None
        self.port_map = {}             # combobox label -> device path
        cal = ip.load_calibration()
        self.base_model = ip.PointerModel(cal)
        self.rotated = False
        self.modifiers = {"Control": False, "Shift": False, "Alt": False, "Super": False}
        self.mod_bits = 0              # physical-key mode: modifiers held, as HID bits
        # Physical keys need X11 key codes (Linux); elsewhere characters are sent.
        self.physical = tk.BooleanVar(value=root.tk.call("tk", "windowingsystem") == "x11")

        self.create_widgets()
        self.refresh_ports()
        self.root.after(50, self.redraw)

    @property
    def model(self):
        return self.base_model.rotated() if self.rotated else self.base_model

    # ── Widgets ───────────────────────────────────────────────────────────────

    def create_widgets(self):
        conn = ttk.LabelFrame(self.root, text="Connection", padding=5)
        conn.pack(fill=tk.X, padx=10, pady=5)
        ttk.Label(conn, text="Port:").pack(side=tk.LEFT)
        self.port_combo = ttk.Combobox(conn, width=48, state="readonly")
        self.port_combo.pack(side=tk.LEFT, padx=5)
        ttk.Button(conn, text="Refresh", command=self.refresh_ports).pack(side=tk.LEFT)
        self.connect_btn = ttk.Button(conn, text="Connect", command=self.toggle_connection)
        self.connect_btn.pack(side=tk.LEFT, padx=5)
        self.status_label = ttk.Label(conn, text="Disconnected", foreground="red")
        self.status_label.pack(side=tk.RIGHT, padx=5)

        bar = ttk.Frame(self.root, padding=(10, 0))
        bar.pack(fill=tk.X)
        self.mode = tk.StringVar(value="absolute")
        ttk.Radiobutton(bar, text="Absolute", value="absolute", variable=self.mode,
                        command=self.mode_changed).pack(side=tk.LEFT)
        ttk.Radiobutton(bar, text="Relative", value="relative", variable=self.mode,
                        command=self.mode_changed).pack(side=tk.LEFT, padx=(0, 10))
        ttk.Label(bar, text="Speed:").pack(side=tk.LEFT)
        self.speed = tk.DoubleVar(value=1.0)
        self.speed_scale = ttk.Scale(bar, from_=0.3, to=3.0, variable=self.speed, length=110,
                                     command=lambda v: self.speed_label.config(text=f"{float(v):.1f}x"))
        self.speed_scale.pack(side=tk.LEFT)
        self.speed_label = ttk.Label(bar, text="1.0x", width=5)
        self.speed_label.pack(side=tk.LEFT)
        ttk.Button(bar, text="Calibrate (iPad on USB)", command=self.calibrate).pack(side=tk.RIGHT)
        ttk.Button(bar, text="iPad language", command=self.switch_language).pack(side=tk.RIGHT, padx=5)
        ttk.Checkbutton(bar, text="Physical keys", variable=self.physical,
                        command=self.reset_modifiers).pack(side=tk.RIGHT, padx=5)
        ttk.Button(bar, text="Rotate", command=self.rotate).pack(side=tk.RIGHT, padx=5)
        ttk.Button(bar, text="Home", command=self.home).pack(side=tk.RIGHT)

        self.info = ttk.Label(self.root, foreground="gray", padding=(10, 2))
        self.info.pack(fill=tk.X)
        self.show_info()

        # The pad keeps the iPad's aspect ratio inside this area.
        self.pad_area = tk.Frame(self.root, bg="#14151f")
        self.pad_area.pack(fill=tk.BOTH, expand=True, padx=10, pady=(0, 10))
        self.pad = tk.Canvas(self.pad_area, bg="#1e2035", highlightthickness=2,
                             highlightbackground="#445", highlightcolor="#7a8cff",
                             cursor="crosshair", takefocus=1)
        self.pad_area.bind("<Configure>", lambda e: self.layout_pad())

        p = self.pad
        p.bind("<Enter>", self.pad_enter)
        p.bind("<Leave>", self.pad_leave)
        p.bind("<Motion>", self.pad_motion)
        p.bind("<ButtonPress-1>", lambda e: self.pad_press(e, 1))
        p.bind("<ButtonRelease-1>", self.pad_release)
        p.bind("<ButtonPress-3>", lambda e: self.pad_click(e, 2))
        p.bind("<ButtonPress-2>", lambda e: self.pad_click(e, 4))
        p.bind("<Button-4>", lambda e: self.pad_scroll(1))      # X11 wheel up
        p.bind("<Button-5>", lambda e: self.pad_scroll(-1))     # X11 wheel down
        p.bind("<MouseWheel>", lambda e: self.pad_scroll(1 if e.delta > 0 else -1))
        p.bind("<KeyPress>", self.on_key_press)
        p.bind("<KeyRelease>", self.on_key_release)
        p.bind("<FocusOut>", lambda e: self.reset_modifiers())
        self.pad_last = None

    def show_info(self):
        m = self.model
        cal = m.calibration
        src = (f"calibrated {cal.get('date', '')} on {cal.get('product', '?')}" if m.calibrated
               else "not calibrated: using iPad Air 11\" defaults")
        self.info.config(text=f"iPad screen {m.width:.0f} x {m.height:.0f} pt ({src})  ·  "
                              "mouse over the pad: move / click / drag / scroll, and type (iPad language: Ctrl+Space)")

    def layout_pad(self):
        aw, ah = self.pad_area.winfo_width(), self.pad_area.winfo_height()
        m = self.model
        scale = min(aw / m.width, ah / m.height)
        w, h = max(int(m.width * scale) - 4, 10), max(int(m.height * scale) - 4, 10)
        self.pad.place(relx=0.5, rely=0.5, anchor=tk.CENTER, width=w, height=h)

    def redraw(self):
        """Pad overlay: hints, the estimated iPad pointer (absolute mode)."""
        p = self.pad
        p.delete("all")
        w, h = p.winfo_width(), p.winfo_height()
        focus = self.root.focus_get() is p
        p.create_text(10, 10, anchor=tk.NW, fill="#778", text=(
            "typing goes to the iPad" if focus else "move the mouse here (also to type)"))
        mv = self.mover
        if mv and mv.error:
            self.disconnect()
            messagebox.showerror("Serial error", str(mv.error))
        elif mv and self.mode.get() == "absolute" and mv.est is not None and w > 1:
            m = self.model
            x, y = mv.est[0] / m.width * w, mv.est[1] / m.height * h
            p.create_oval(x - 5, y - 5, x + 5, y + 5, outline="#ff6b6b", width=2)
        self.root.after(50, self.redraw)

    # ── Ports / connection ────────────────────────────────────────────────────

    def refresh_ports(self):
        """Lists serial ports and preselects the HID board (only Espressif ports are probed)."""
        self.port_map = {}
        labels = []
        answered = espressif = None
        open_device = self.serial_port.port if self.serial_port and self.serial_port.is_open else None
        for device, desc, is_espressif, ident in list_ports(skip=open_device):
            if ident:
                desc = f"HID: {ident}"
            elif device == open_device:
                desc = "connected"
            elif is_espressif:
                desc = "Espressif ESP32 (no HID reply)"
            label = f"{device} - {desc}"
            self.port_map[label] = device
            labels.append(label)
            if ident and answered is None:
                answered = label
            if (is_espressif or device == open_device) and espressif is None:
                espressif = label
        self.port_combo["values"] = labels
        self.port_combo.set(answered or espressif or (labels[0] if labels else ""))

    def toggle_connection(self):
        if self.serial_port and self.serial_port.is_open:
            self.disconnect()
        else:
            self.connect()

    def connect(self):
        label = self.port_combo.get()
        port = self.port_map.get(label, label)
        if not port:
            messagebox.showerror("Error", "No port selected")
            return
        try:
            self.serial_port = serial.Serial(port, 115200, timeout=0.1)
        except (serial.SerialException, OSError) as e:
            messagebox.showerror("Connection Error", str(e))
            return
        self.mover = Mover(self.serial_port, self.model)
        self.mover.absolute = self.mode.get() == "absolute"
        self.mover.start()
        self.status_label.config(text="Connected", foreground="green")
        self.connect_btn.config(text="Disconnect")

    def disconnect(self):
        if self.mover:
            self.mover.stop()
            self.mover.join(timeout=1)
            self.mover = None
        if self.serial_port:
            try:
                self.serial_port.close()
            except (serial.SerialException, OSError):
                pass
            self.serial_port = None
        self.status_label.config(text="Disconnected", foreground="red")
        self.connect_btn.config(text="Connect")

    def send(self, cmd, sync=False):
        if self.mover:
            self.mover.send(cmd, sync)

    # ── Toolbar ───────────────────────────────────────────────────────────────

    def mode_changed(self):
        if self.mover:
            self.mover.absolute = self.mode.get() == "absolute"
            self.mover.rel = [0.0, 0.0]
            self.mover.target = None
            self.mover.est = None        # relative moves lose track: home on the next move

    def home(self):
        if self.mover:
            self.mover.target = None
            self.mover.home()

    def rotate(self):
        """For when the iPad is turned (portrait <-> landscape): the pad swaps width and height."""
        self.rotated = not self.rotated
        if self.mover:
            self.mover.model = self.model
            self.mover.target = None
            self.mover.est = None
        self.layout_pad()
        self.show_info()

    def calibrate(self):
        if not self.mover:
            messagebox.showinfo("Calibrate", "Connect to the board first.")
            return
        if not messagebox.askokcancel(
                "Calibrate",
                "Plug the iPad into this laptop by USB, unlock it and keep it on a screen with "
                "nothing to tap in the top-left corner (e.g. an empty Notes page).\n\n"
                "The pointer will move by itself for 1-2 minutes. Don't use the mouse meanwhile."):
            return
        mv = self.mover
        mv.paused.set()
        time.sleep(0.1)

        def log(text):
            self.root.after(0, lambda: self.info.config(text=text.strip()))

        def work():
            try:
                cal = ip.calibrate(mv.write, log=log)
                ip.save_calibration(cal)
                result = None
            except (ip.CalibrationError, serial.SerialException, OSError) as e:
                result = e
            self.root.after(0, lambda: self.calibration_done(result))

        threading.Thread(target=work, daemon=True).start()

    def calibration_done(self, error):
        if self.mover:
            if error is None:
                self.base_model = ip.PointerModel(ip.load_calibration())
                self.mover.model = self.model
            self.mover.est = None
            self.mover.target = None
            self.mover.paused.clear()
        self.layout_pad()
        self.show_info()
        if error is not None:
            messagebox.showerror("Calibration failed", str(error))

    # ── Pad: pointer ──────────────────────────────────────────────────────────

    def to_screen(self, event):
        w, h = max(self.pad.winfo_width(), 1), max(self.pad.winfo_height(), 1)
        m = self.model
        u = min(max(event.x / w * m.width, 0.0), m.width)
        v = min(max(event.y / h * m.height, 0.0), m.height)
        return u, v

    def pad_enter(self, event):
        self.pad.focus_set()          # typing goes to the iPad while the mouse is on the pad
        self.pad_last = (event.x, event.y)
        if self.mover and self.mode.get() == "absolute":
            self.mover.target = self.to_screen(event)

    def pad_leave(self, event):
        self.pad_last = None          # relative: re-entering doesn't jump

    def pad_motion(self, event):
        mv = self.mover
        if not mv:
            return
        if self.mode.get() == "absolute":
            mv.target = self.to_screen(event)
        elif self.pad_last is not None:
            # Crossing the pad at 1.0x crosses the screen.
            k = self.model.width / max(self.pad.winfo_width(), 1) * self.speed.get()
            mv.rel[0] += (event.x - self.pad_last[0]) * k
            mv.rel[1] += (event.y - self.pad_last[1]) * k
        self.pad_last = (event.x, event.y)

    def pad_press(self, event, button):
        self.pad.focus_set()
        if self.mover and self.mode.get() == "absolute":
            self.mover.target = self.to_screen(event)
        self.send(f"p {button}", sync=True)   # lands where the mouse is before pressing
        self.pad.configure(bg="#2a2d4a")

    def pad_release(self, event):
        if self.mover and self.mode.get() == "absolute":
            self.mover.target = self.to_screen(event)
        self.send("r", sync=True)
        self.pad.configure(bg="#1e2035")

    def pad_click(self, event, button):
        if self.mover and self.mode.get() == "absolute":
            self.mover.target = self.to_screen(event)
        self.send(f"b {button}", sync=True)

    def pad_scroll(self, direction):
        self.send(f"m 0 0 {direction}", sync=True)

    # ── Pad: keyboard ─────────────────────────────────────────────────────────

    def reset_modifiers(self):
        self.mod_bits = 0
        for k in self.modifiers:
            self.modifiers[k] = False

    def switch_language(self):
        """Ctrl+Space: the iPad's shortcut for the next hardware-keyboard language."""
        self.send(f"k {HID_SPACE} {MOD_LCTRL}")
        self.pad.focus_set()

    def on_key_press(self, event):
        if self.physical.get():
            code = event.keycode - 8
            if code in EVDEV_MOD_BITS:
                self.mod_bits |= EVDEV_MOD_BITS[code]
                return "break"
            usage = EVDEV_TO_HID.get(code)
            if usage is not None:
                self.send(f"k {usage} {self.mod_bits}", sync=True)
                return "break"
            # an unknown key: fall through to character mode
        if event.keysym in ("Control_L", "Control_R"):
            self.modifiers["Control"] = True
        elif event.keysym in ("Shift_L", "Shift_R"):
            self.modifiers["Shift"] = True
        elif event.keysym in ("Alt_L", "Alt_R"):
            self.modifiers["Alt"] = True
        elif event.keysym in ("Super_L", "Super_R", "Win_L", "Win_R"):
            self.modifiers["Super"] = True
        else:
            cmd = self.build_key_command(event)
            if cmd:
                self.send(cmd, sync=True)
        return "break"

    def on_key_release(self, event):
        code = event.keycode - 8
        if code in EVDEV_MOD_BITS:
            self.mod_bits &= ~EVDEV_MOD_BITS[code]
        if event.keysym in ("Control_L", "Control_R"):
            self.modifiers["Control"] = False
        elif event.keysym in ("Shift_L", "Shift_R"):
            self.modifiers["Shift"] = False
        elif event.keysym in ("Alt_L", "Alt_R"):
            self.modifiers["Alt"] = False
        elif event.keysym in ("Super_L", "Super_R", "Win_L", "Win_R"):
            self.modifiers["Super"] = False
        return "break"

    def build_key_command(self, event):
        special_keys = {
            "Return": "<return>", "KP_Enter": "<return>", "Tab": "<tab>",
            "BackSpace": "<backspace>", "Escape": "<esc>", "space": "<space>",
            "Home": "<home>", "End": "<end>", "Prior": "<pageup>", "Next": "<pagedown>",
            "Insert": "<insert>", "Delete": "<delete>",
            "Up": "<up>", "Down": "<down>", "Left": "<left>", "Right": "<right>",
            "F1": "<f1>", "F2": "<f2>", "F3": "<f3>", "F4": "<f4>",
            "F5": "<f5>", "F6": "<f6>", "F7": "<f7>", "F8": "<f8>",
            "F9": "<f9>", "F10": "<f10>", "F11": "<f11>", "F12": "<f12>",
            "Caps_Lock": "<capslock>", "Print": "<printscreen>", "Scroll_Lock": "<scrolllock>",
            "Pause": "<pause>", "Num_Lock": "<numlock>",
        }
        if event.keysym in special_keys:
            key = special_keys[event.keysym]
        elif event.char and len(event.char) == 1 and event.char.isprintable():
            key = event.char
        elif event.keysym and len(event.keysym) == 1:
            key = event.keysym
        else:
            return None

        mods = []
        if self.modifiers["Control"]:
            mods.append("Ctrl")
        if self.modifiers["Alt"]:
            mods.append("Alt")
        if self.modifiers["Super"]:
            mods.append("Gui")
        # Shift is already in the character for printable keys.
        if self.modifiers["Shift"] and (key.startswith("<") or not key[-1].isalpha()):
            mods.append("Shift")
        return f"c {'+'.join(mods)}+{key}" if mods else f"c {key}"


def main():
    root = tk.Tk()
    app = HIDController(root)

    def on_closing():
        app.disconnect()
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", on_closing)
    root.mainloop()


if __name__ == "__main__":
    main()
