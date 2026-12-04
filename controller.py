#!/usr/bin/env python3
"""
ESP32 BLE HID Controller
A GUI application to send keyboard and mouse commands to ESP32 via serial.
"""

import tkinter as tk
from tkinter import ttk, messagebox
import serial
import serial.tools.list_ports
import threading
import time

PAD_FLUSH_MS = 15        # trackpad: send accumulated movement this often
ESPRESSIF_VID = 0x303A   # native USB of ESP32-S3/C3 boards (T-QT Pro, C3 SuperMini)


def probe_port(device, timeout=1.0):
    """Ask a board on `device` to identify itself with the firmware's "i" command.

    Returns the text after "ID " (e.g. "T-QT Keyboard Mouse connected=1"), or None if it
    doesn't answer (other firmware, older firmware, busy port).
    """
    try:
        with serial.Serial(device, 115200, timeout=0.1) as s:
            s.reset_input_buffer()
            s.write(b"i\n")
            s.flush()
            buf = b""
            deadline = time.time() + timeout
            while time.time() < deadline:
                buf += s.read(256)
                for line in buf.split(b"\n"):
                    line = line.strip()
                    if line.startswith(b"ID "):
                        return line[3:].decode(errors="replace")
    except (serial.SerialException, OSError):
        return None
    return None

class HIDController:
    def __init__(self, root):
        self.root = root
        self.root.title("ESP32 BLE HID Controller")
        self.root.geometry("640x720")
        self.root.resizable(True, True)

        self.serial_port = None
        self.mouse_speed = 10
        self.port_map = {}   # combobox label -> device path

        self.create_widgets()
        self.refresh_ports()

    def create_widgets(self):
        # Connection frame
        conn_frame = ttk.LabelFrame(self.root, text="Connection", padding=5)
        conn_frame.pack(fill=tk.X, padx=10, pady=5)

        ttk.Label(conn_frame, text="Port:").pack(side=tk.LEFT)
        self.port_combo = ttk.Combobox(conn_frame, width=48, state="readonly")
        self.port_combo.pack(side=tk.LEFT, padx=5)

        ttk.Button(conn_frame, text="Refresh", command=self.refresh_ports).pack(side=tk.LEFT)

        self.connect_btn = ttk.Button(conn_frame, text="Connect", command=self.toggle_connection)
        self.connect_btn.pack(side=tk.LEFT, padx=5)

        self.status_label = ttk.Label(conn_frame, text="Disconnected", foreground="red")
        self.status_label.pack(side=tk.RIGHT, padx=5)

        # Keyboard section
        kb_frame = ttk.LabelFrame(self.root, text="Keyboard (click here and type)", padding=10)
        kb_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=5)

        self.kb_text = tk.Text(kb_frame, height=6, font=("Courier", 11), wrap=tk.WORD)
        self.kb_text.pack(fill=tk.BOTH, expand=True)
        self.kb_text.insert("1.0", "Click here and press keys to send them to ESP32.\n\n"
                                   "Supports: letters, numbers, symbols, Enter, Tab, "
                                   "Backspace, arrows, F1-F12, etc.\n\n"
                                   "Modifiers (Ctrl, Shift, Alt) are detected automatically.")
        self.kb_text.bind("<KeyPress>", self.on_key_press)
        self.kb_text.bind("<KeyRelease>", self.on_key_release)

        # Track modifier state
        self.modifiers = {"Control": False, "Shift": False, "Alt": False, "Super": False}

        # Mouse section
        mouse_frame = ttk.LabelFrame(self.root, text="Mouse Control", padding=10)
        mouse_frame.pack(fill=tk.X, padx=10, pady=5)

        # Speed control
        speed_frame = ttk.Frame(mouse_frame)
        speed_frame.pack(fill=tk.X, pady=5)
        ttk.Label(speed_frame, text="Speed:").pack(side=tk.LEFT)
        self.speed_scale = ttk.Scale(speed_frame, from_=1, to=50, orient=tk.HORIZONTAL,
                                      command=self.update_speed)
        self.speed_scale.set(10)
        self.speed_scale.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=5)
        self.speed_label = ttk.Label(speed_frame, text="10")
        self.speed_label.pack(side=tk.LEFT)

        # Trackpad: laptop mouse movement over this area moves the iPad/phone pointer
        pad_hint = ("Trackpad: move here to move the pointer · left button = click/drag · "
                    "right = right-click · middle = middle-click · wheel = scroll")
        ttk.Label(mouse_frame, text=pad_hint, foreground="gray").pack(anchor=tk.W)
        self.pad = tk.Canvas(mouse_frame, height=220, bg="#1e2035", highlightthickness=1,
                             highlightbackground="#445", cursor="crosshair")
        self.pad.pack(fill=tk.BOTH, expand=True, pady=5)
        self.pad_text = self.pad.create_text(10, 10, anchor=tk.NW, fill="#778",
                                             text="move the mouse here")
        self.pad_last = None          # last (x, y) inside the pad, None after leaving
        self.pad_pending = [0.0, 0.0]  # movement not sent yet (fractions carried over)
        self.pad.bind("<Enter>", self.pad_enter)
        self.pad.bind("<Leave>", self.pad_leave)
        self.pad.bind("<Motion>", self.pad_motion)
        self.pad.bind("<ButtonPress-1>", lambda e: self.pad_press(e, 1))
        self.pad.bind("<ButtonRelease-1>", self.pad_release)
        self.pad.bind("<ButtonPress-3>", lambda e: self.pad_click(2))
        self.pad.bind("<ButtonPress-2>", lambda e: self.pad_click(4))
        self.pad.bind("<Button-4>", lambda e: self.pad_scroll(1))     # X11 wheel up
        self.pad.bind("<Button-5>", lambda e: self.pad_scroll(-1))    # X11 wheel down
        self.pad.bind("<MouseWheel>", lambda e: self.pad_scroll(1 if e.delta > 0 else -1))  # Windows/macOS
        self.root.after(PAD_FLUSH_MS, self.pad_flush)

        # Direction buttons
        dir_frame = ttk.Frame(mouse_frame)
        dir_frame.pack(pady=5)

        ttk.Button(dir_frame, text="Up", width=8,
                   command=lambda: self.move_mouse(0, -1)).grid(row=0, column=1, pady=2)
        ttk.Button(dir_frame, text="Left", width=8,
                   command=lambda: self.move_mouse(-1, 0)).grid(row=1, column=0, padx=2)
        ttk.Button(dir_frame, text="Right", width=8,
                   command=lambda: self.move_mouse(1, 0)).grid(row=1, column=2, padx=2)
        ttk.Button(dir_frame, text="Down", width=8,
                   command=lambda: self.move_mouse(0, 1)).grid(row=2, column=1, pady=2)

        # Mouse buttons
        btn_frame = ttk.Frame(mouse_frame)
        btn_frame.pack(pady=10)

        ttk.Button(btn_frame, text="Left Click", width=12,
                   command=lambda: self.mouse_click(1)).pack(side=tk.LEFT, padx=5)
        ttk.Button(btn_frame, text="Middle Click", width=12,
                   command=lambda: self.mouse_click(4)).pack(side=tk.LEFT, padx=5)
        ttk.Button(btn_frame, text="Right Click", width=12,
                   command=lambda: self.mouse_click(2)).pack(side=tk.LEFT, padx=5)

        # Arrow key bindings for mouse (when mouse frame focused)
        self.root.bind("<Up>", lambda e: self.move_mouse(0, -1))
        self.root.bind("<Down>", lambda e: self.move_mouse(0, 1))
        self.root.bind("<Left>", lambda e: self.move_mouse(-1, 0))
        self.root.bind("<Right>", lambda e: self.move_mouse(1, 0))

    def refresh_ports(self):
        """List serial ports with descriptions and preselect the HID board.

        Only Espressif ports (USB VID 0x303A) are probed with the "i" command, so other serial
        devices never receive anything. Preference: a port that answers "ID ...", then the first
        Espressif port, then the first port.
        """
        self.port_map = {}
        labels = []
        answered = espressif = None
        open_device = self.serial_port.port if self.serial_port and self.serial_port.is_open else None
        for p in sorted(serial.tools.list_ports.comports(), key=lambda p: p.device):
            if p.vid is None and p.device.startswith("/dev/ttyS"):
                continue   # built-in legacy UARTs, almost always nothing attached
            is_espressif = p.vid == ESPRESSIF_VID
            ident = None
            if is_espressif and p.device != open_device:
                ident = probe_port(p.device)
            if ident:
                desc = f"HID: {ident}"
            elif p.device == open_device:
                desc = "connected"
            elif is_espressif:
                desc = "Espressif ESP32 (no HID reply)"
            else:
                desc = p.description if p.description and p.description != "n/a" else "serial port"
            label = f"{p.device} - {desc}"
            self.port_map[label] = p.device
            labels.append(label)
            if ident and answered is None:
                answered = label
            if (is_espressif or p.device == open_device) and espressif is None:
                espressif = label

        self.port_combo["values"] = labels
        pick = answered or espressif or (labels[0] if labels else "")
        self.port_combo.set(pick)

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
            self.status_label.config(text="Connected", foreground="green")
            self.connect_btn.config(text="Disconnect")
        except Exception as e:
            messagebox.showerror("Connection Error", str(e))

    def disconnect(self):
        if self.serial_port:
            self.serial_port.close()
            self.serial_port = None
        self.status_label.config(text="Disconnected", foreground="red")
        self.connect_btn.config(text="Connect")

    def send_command(self, cmd):
        if self.serial_port and self.serial_port.is_open:
            try:
                self.serial_port.write(f"{cmd}\n".encode())
                self.serial_port.flush()
            except Exception as e:
                print(f"Send error: {e}")
                self.disconnect()

    def update_speed(self, val):
        self.mouse_speed = int(float(val))
        if hasattr(self, "speed_label"):   # the scale fires once before the label exists
            self.speed_label.config(text=str(self.mouse_speed))

    def move_mouse(self, dx, dy):
        x = dx * self.mouse_speed
        y = dy * self.mouse_speed
        self.send_command(f"m {x} {y}")

    def mouse_click(self, button):
        self.send_command(f"b {button}")

    # ── Trackpad ──────────────────────────────────────────────────────────────
    # Motion events are accumulated and sent every PAD_FLUSH_MS as one "m dx dy" so a fast
    # mouse doesn't flood the BLE link (each report waits for a connection interval).

    def pad_enter(self, event):
        self.pad_last = (event.x, event.y)

    def pad_leave(self, event):
        self.pad_last = None   # re-entering doesn't jump, like lifting a finger off a trackpad

    def pad_motion(self, event):
        if self.pad_last is not None:
            gain = self.mouse_speed / 10.0
            self.pad_pending[0] += (event.x - self.pad_last[0]) * gain
            self.pad_pending[1] += (event.y - self.pad_last[1]) * gain
        self.pad_last = (event.x, event.y)

    def pad_flush(self):
        dx, dy = int(self.pad_pending[0]), int(self.pad_pending[1])
        if dx or dy:
            self.pad_pending[0] -= dx
            self.pad_pending[1] -= dy
            while dx or dy:   # HID reports carry -127..127 per axis
                sx, sy = max(-127, min(127, dx)), max(-127, min(127, dy))
                self.send_command(f"m {sx} {sy}")
                dx, dy = dx - sx, dy - sy
        self.root.after(PAD_FLUSH_MS, self.pad_flush)

    def _pad_flush_now(self):
        """Sends pending movement immediately (before a press/click lands)."""
        dx, dy = int(self.pad_pending[0]), int(self.pad_pending[1])
        if dx or dy:
            self.send_command(f"m {max(-127, min(127, dx))} {max(-127, min(127, dy))}")
        self.pad_pending = [0.0, 0.0]

    def pad_press(self, event, button):
        self._pad_flush_now()   # land where the mouse is before pressing
        self.send_command(f"p {button}")
        self.pad.configure(bg="#2a2d4a")

    def pad_release(self, event):
        self._pad_flush_now()
        self.send_command("r")
        self.pad.configure(bg="#1e2035")

    def pad_click(self, button):
        self._pad_flush_now()
        self.send_command(f"b {button}")

    def pad_scroll(self, direction):
        self.send_command(f"m 0 0 {direction}")

    def on_key_press(self, event):
        # Track modifier state
        if event.keysym in ("Control_L", "Control_R"):
            self.modifiers["Control"] = True
            return "break"
        elif event.keysym in ("Shift_L", "Shift_R"):
            self.modifiers["Shift"] = True
            return "break"
        elif event.keysym in ("Alt_L", "Alt_R"):
            self.modifiers["Alt"] = True
            return "break"
        elif event.keysym in ("Super_L", "Super_R", "Win_L", "Win_R"):
            self.modifiers["Super"] = True
            return "break"

        # Build the command
        cmd = self.build_key_command(event)
        if cmd:
            self.send_command(cmd)

        return "break"  # Prevent default text insertion

    def on_key_release(self, event):
        # Track modifier release
        if event.keysym in ("Control_L", "Control_R"):
            self.modifiers["Control"] = False
        elif event.keysym in ("Shift_L", "Shift_R"):
            self.modifiers["Shift"] = False
        elif event.keysym in ("Alt_L", "Alt_R"):
            self.modifiers["Alt"] = False
        elif event.keysym in ("Super_L", "Super_R", "Win_L", "Win_R"):
            self.modifiers["Super"] = False

    def build_key_command(self, event):
        # Map special keys
        special_keys = {
            "Return": "<return>",
            "Tab": "<tab>",
            "BackSpace": "<backspace>",
            "Escape": "<esc>",
            "space": "<space>",
            "Home": "<home>",
            "End": "<end>",
            "Prior": "<pageup>",
            "Next": "<pagedown>",
            "Insert": "<insert>",
            "Delete": "<delete>",
            "Up": "<up>",
            "Down": "<down>",
            "Left": "<left>",
            "Right": "<right>",
            "F1": "<f1>", "F2": "<f2>", "F3": "<f3>", "F4": "<f4>",
            "F5": "<f5>", "F6": "<f6>", "F7": "<f7>", "F8": "<f8>",
            "F9": "<f9>", "F10": "<f10>", "F11": "<f11>", "F12": "<f12>",
            "Caps_Lock": "<capslock>",
            "Print": "<printscreen>",
            "Scroll_Lock": "<scrolllock>",
            "Pause": "<pause>",
            "Num_Lock": "<numlock>",
        }

        # Get the key
        if event.keysym in special_keys:
            key = special_keys[event.keysym]
        elif event.char and len(event.char) == 1 and event.char.isprintable():
            key = event.char
        elif event.keysym and len(event.keysym) == 1:
            key = event.keysym
        else:
            return None

        # Build modifier prefix
        mods = []
        if self.modifiers["Control"]:
            mods.append("Ctrl")
        if self.modifiers["Alt"]:
            mods.append("Alt")
        if self.modifiers["Super"]:
            mods.append("Gui")
        # Don't add Shift for printable chars (handled by case)
        if self.modifiers["Shift"] and (key.startswith("<") or not key[-1].isalpha()):
            mods.append("Shift")

        if mods:
            return f"c {'+'.join(mods)}+{key}"
        else:
            return f"c {key}"


def main():
    root = tk.Tk()
    app = HIDController(root)

    # Handle window close
    def on_closing():
        app.disconnect()
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", on_closing)
    root.mainloop()


if __name__ == "__main__":
    main()