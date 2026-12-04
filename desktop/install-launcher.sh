#!/usr/bin/env bash
# Installs a desktop launcher for controller.py (the BLE HID controller GUI).
#
# Fills esp32-hid-controller.desktop.in with this checkout's absolute path and a Python that has
# pyserial + tkinter, then installs it to the application menu and (with --desktop) the Desktop.
#
#   ./install-launcher.sh [--desktop] [--python /path/to/python3]
#
# Default Python: the first of /usr/bin/python3 then `python3` on PATH that imports serial+tkinter.
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
project="$(cd "$here/.." && pwd)"           # the ble_from_scratch dir, holding controller.py
template="$here/esp32-hid-controller.desktop.in"

python=""
want_desktop=0
while [ $# -gt 0 ]; do
  case "$1" in
    --desktop) want_desktop=1 ;;
    --python) python="${2:-}"; shift ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
  shift
done

has_deps() { "$1" -c "import serial, tkinter" >/dev/null 2>&1; }
if [ -z "$python" ]; then
  for c in /usr/bin/python3 python3; do
    if command -v "$c" >/dev/null 2>&1 && has_deps "$c"; then python="$c"; break; fi
  done
fi
[ -n "$python" ] || { echo "no python3 with pyserial + tkinter found; pass --python" >&2; exit 1; }
has_deps "$python" || { echo "$python lacks pyserial or tkinter" >&2; exit 1; }
echo "python: $python"

render() { sed -e "s#@PYTHON@#$python#g" -e "s#@DIR@#$project#g" "$template" > "$1"; }

apps="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
mkdir -p "$apps"
render "$apps/esp32-hid-controller.desktop"
chmod +x "$apps/esp32-hid-controller.desktop"
command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "$apps" || true
echo "installed: $apps/esp32-hid-controller.desktop"

if [ "$want_desktop" = 1 ]; then
  desk="$(xdg-user-dir DESKTOP 2>/dev/null || echo "$HOME/Desktop")"
  mkdir -p "$desk"
  render "$desk/esp32-hid-controller.desktop"
  chmod +x "$desk/esp32-hid-controller.desktop"
  # KDE Plasma may ask once to trust a new desktop file; accept it to launch on double-click.
  echo "installed: $desk/esp32-hid-controller.desktop"
fi
