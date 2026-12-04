"""Finding the BLE HID board's serial port.

Only Espressif ports (USB VID 0x303A: ESP32-S3 / C3 native USB) are probed. They get the
firmware's "i" command, which answers "ID <bluetooth name> connected=<0|1>". Other serial
devices are never written to.
"""

import time

import serial
import serial.tools.list_ports

ESPRESSIF_VID = 0x303A


def probe_port(device, timeout=1.0):
    """Returns the text after "ID " from the board on `device`, or None if it doesn't answer."""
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


def list_ports(skip=None):
    """Yields (device, description, is_espressif, ident) for useful ports, sorted by device.

    `skip` is a device not to probe (e.g. one this program already has open). /dev/ttyS* ports
    without USB info (built-in UARTs, almost always unused) are left out.
    """
    for p in sorted(serial.tools.list_ports.comports(), key=lambda p: p.device):
        if p.vid is None and p.device.startswith("/dev/ttyS"):
            continue
        is_espressif = p.vid == ESPRESSIF_VID
        ident = probe_port(p.device) if is_espressif and p.device != skip else None
        desc = p.description if p.description and p.description != "n/a" else "serial port"
        yield p.device, desc, is_espressif, ident


def find_hid_port():
    """Returns the device of the first board that answers "i", else the first Espressif port."""
    fallback = None
    for device, _desc, is_espressif, ident in list_ports():
        if ident:
            return device
        if is_espressif and fallback is None:
            fallback = device
    return fallback
