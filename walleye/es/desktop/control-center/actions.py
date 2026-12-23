"""Fixed management commands. Wi-Fi and paired keyboard selection run as user."""
import os
from pathlib import Path
import re
import time
from uuid import UUID

from telemetry import BIN, LIVECD, DaemonClient, execute

SYSTEMCTL = BIN + "systemctl"
CTL = (SYSTEMCTL, "--no-ask-password", "start")
MAC = r"(?:[0-9A-F]{2}:){5}[0-9A-F]{2}"
TILES = {"cellular": "4G Data", "hotspot": "Hotspot", "bluetooth": "Bluetooth", "charging": "Charging"}
USB_NET_MODES = {"auto": "Auto", "direct": "Direct DHCP", "uplink": "Host Uplink"}
DAEMON_ACTIONS = {*TILES, "brightness", "usb", "usb_net", "reboot", "poweroff"}
ROOT_COMMANDS = {
    "hotspot-on": ("/usr/sbin/pixel2-hotspot-ctl", "start", "--require-5ghz"),
    "hotspot-off": ("/usr/sbin/pixel2-hotspot-ctl", "stop"),
    "charging-on": (BIN + "pixel2-charge-mode", "set", "server-guard"),
    "charging-off": (BIN + "pixel2-charge-mode", "set", "on-hold"),
}


def command(action, value=None):
    if LIVECD and action in ("usb", "usb_net"):
        raise ValueError("USB settings are read-only during a live session")
    if action in TILES and type(value) is bool:
        mode = "on" if value else "off"
        if action in ("cellular", "bluetooth"):
            return (BIN + "pixel2-" + action, mode)
        return (*CTL, f"pixel2-control-center@{action}-{mode}.service")
    if action == "usb" and value in ("rndis", "ncm"):
        return (*CTL, f"pixel2-usb-mode@{value}.service")
    if action == "usb_net" and isinstance(value, str) and value in USB_NET_MODES:
        return (BIN + "pixel2-usb-net", "set", value)
    if action == "brightness" and type(value) is int and 1 <= value <= 100:
        return (BIN + "brightnessctl", "--device=c994000.dsi.0", "set", f"{value}%")
    if action == "wifi":
        return (BIN + "nmcli", "--wait", "12", "connection", "up", "uuid", str(UUID(value)), "ifname", "wlan0")
    if action == "access-point" and re.fullmatch(MAC, value):
        return (BIN + "nmcli", "--wait", "12", "device", "wifi", "connect", value, "ifname", "wlan0")
    if action in ("connect", "disconnect") and re.fullmatch(MAC, value):
        return (BIN + "bluetoothctl", "--timeout", "8", action, value)
    if action in ("reboot", "poweroff") and value is None:
        method = "Reboot" if action == "reboot" else "PowerOff"
        return (BIN + "busctl", "--system", "--allow-interactive-authorization=no", "--timeout=5", "call",
                "org.freedesktop.login1", "/org/freedesktop/login1", "org.freedesktop.login1.Manager", method, "b", "false")
    if action in ("rotate", "lock") and value is None:
        return (BIN + ("pixel2-display-rotate" if action == "rotate" else "pixel2-lock-screen"),)
    raise ValueError(f"Invalid control center action: {action}")


def wifi_choices(run=execute):
    rows = run(BIN + "nmcli", "-t", "--escape", "no", "-f", "UUID,TYPE,NAME", "connection", "show")
    profiles = []
    for line in rows.splitlines():
        uuid, kind, name = line.split(":", 2)
        if kind == "802-11-wireless":
            profiles.append(("wifi", str(UUID(uuid)), name))
    aps = run(BIN + "nmcli", "-t", "--escape", "no", "-f", "BSSID,SSID,SIGNAL", "device", "wifi",
              "list", "ifname", "wlan0", "--rescan", "auto", timeout=6)
    strongest = {}
    for row in aps.splitlines():
        ap = re.fullmatch(f"({MAC}):(.+):(\\d+)", row)
        if ap and (ap[2] not in strongest or int(ap[3]) > strongest[ap[2]][0]):
            strongest[ap[2]] = (int(ap[3]), ap[1])
    for name, (signal, address) in sorted(strongest.items(), key=lambda item: -item[1][0]):
        profiles.append(("access-point", address, f"{name}  ·  {signal}%"))
    return profiles


def keyboards(run=execute):
    devices = run(BIN + "bluetoothctl", "devices", "Paired")
    result = []
    for line in devices.splitlines():
        device = re.fullmatch(f"Device ({MAC}) (.+)", line)
        if device:
            info = run(BIN + "bluetoothctl", "info", device[1])
            if re.search(r"^\s*Icon: input-keyboard$", info, re.M):
                connected = bool(re.search(r"^\s*Connected: yes$", info, re.M))
                result.append((device[1], device[2], connected))
    return result


def keyboard_preference():
    return Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) / "pixel2-control-center/keyboard"


def reconnect_keyboard(run=execute, preference=None):
    pref = preference or keyboard_preference()
    # The radio preparation unit finishes before bluetooth.service powers the adapter.
    deadline = time.monotonic() + 8
    while run(SYSTEMCTL, "show", "-p", "ActiveState", "--value", "bluetooth.service") != "active":
        if time.monotonic() >= deadline:
            raise RuntimeError("Bluetooth adapter did not finish powering on")
        time.sleep(.25)
    devices = keyboards(run)
    address = pref.read_text().strip() if pref.exists() else None
    if address is None and len(devices) == 1:
        address = devices[0][0]
    if any(mac == address and not connected for mac, _, connected in devices):
        run(*command("connect", address), timeout=10)


def perform(action, value=None, run=None, preference=None):
    argv = command(action, value)
    if run is None:
        if action in DAEMON_ACTIONS:
            client = DaemonClient()
            if client.available():
                if action == "brightness" and value < 5:
                    raise ValueError("Brightness must be between 5 and 100 percent")
                return client.action(action, value, fast=action == "brightness")
            if action == "usb_net":
                raise RuntimeError("USB network mode requires the control center daemon")
        run = execute
    pref = preference or keyboard_preference()
    if action in ("connect", "disconnect"):
        if value not in {address for address, _, _ in keyboards(run)}:
            raise ValueError("Select a paired keyboard")
    run(*argv, timeout=20)
    if action == "connect":
        pref.parent.mkdir(parents=True, exist_ok=True)
        pref.write_text(value + "\n")
    elif action == "disconnect" and pref.exists() and pref.read_text().strip() == value:
        pref.unlink()
    elif action == "bluetooth" and value:
        reconnect_keyboard(run, pref)
