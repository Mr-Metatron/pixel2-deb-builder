"""Read-only samples for the Pixel 2 console. Unavailable sensors have no value."""
from dataclasses import dataclass
import errno
import http.client
from ipaddress import ip_address
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import time


BIN = "/usr/bin/"
BMS = "/sys/class/power_supply/bms"
CHARGER = "/sys/class/power_supply/pmi8998-charger"
BACKING = "/run/pixel2-backing"
LIVECD = Path("/run/walleye-livecd").is_file()
DOCKER = "/var/lib/docker"
OBSERVED = "/run/pixel2-control-center/observed.json"
DAEMON_SOCKET = "/run/pixel2-control-center/daemon.sock"
USB_NET_MODE = "/etc/pixel2/usb-net-mode"
USB_NET_STATE = "/run/pixel2/usb-net-state.json"
RADIOS = ("cellular", "hotspot", "bluetooth")
RADIO_STATES = {"active": True, "inactive": False, "failed": False}
NETWORKS = ("wlan0", "usb0", "rmnet_ipa0", "ap0")
CONTAINER_UNITS = ("docker", "lxc", "lxc-net")
CONTAINER_LABELS = ("Docker", "LXC") if LIVECD else ("Docker :8081", "LXC :8082")
SERVICE_LABELS = ("SSH :22", *CONTAINER_LABELS, "WebUI :9091", "Proxy")
OPTIONAL_SENSOR_ERRORS = {errno.ENOENT, errno.ENODEV, errno.ENODATA, errno.EAGAIN,
                          errno.EIO, errno.EOPNOTSUPP, errno.EACCES, errno.EINVAL}


class DaemonClient:
    def __init__(self, socket_path=None):
        self.path = Path(socket_path if socket_path is not None else os.environ.get("PIXEL2_CC_SOCKET", DAEMON_SOCKET))

    def available(self):
        return self.path.is_socket()

    def sample(self, *, network_details=True):
        return self.request({"op": "sample"}, timeout=1.5, network_details=network_details)

    def action(self, name, value=None, *, fast=False):
        payload = {"op": "action", "action": name, "value": value}
        if fast:
            payload["fast"] = True
        return self.request(payload, timeout=15 if name != "brightness" else 1.5)

    def request(self, request, timeout, *, network_details=True):
        deadline = time.monotonic() + timeout
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
            connection.settimeout(timeout)
            connection.connect(str(self.path))
            connection.sendall(json.dumps(request, separators=(",", ":")).encode("utf-8") + b"\n")
            response = bytearray()
            while not response.endswith(b"\n"):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("Control center daemon did not respond in time")
                connection.settimeout(remaining)
                chunk = connection.recv(8192)
                if not chunk:
                    raise RuntimeError("Control center daemon closed without a complete response")
                response.extend(chunk)
        reply = json.loads(response.decode("utf-8"))
        if not reply["ok"]:
            raise RuntimeError(reply["error"])
        sample = reply["sample"]
        if sample is not None:
            net = sample["network"]
            # The daemon probes a fixed port. The proxy service owns the selected address.
            del net["services"]["Proxy :9090"]
            if LIVECD:
                # The trial runs the container services without the installed server's web apps.
                del net["services"]["Docker :8081"], net["services"]["LXC :8082"]
                units = read_units(Sources, CONTAINER_UNITS) if network_details else {}
                net["services"].update(container_status(units))
            active = net["core"] in ("mihomo", "sing-box")
            proxy = Sources.proxy() if network_details and active else None
            set_controller(net, proxy)
        return sample


def execute(*args, timeout=2):
    result = subprocess.run(args, capture_output=True, text=True, timeout=timeout,
                            env={**os.environ, "LC_ALL": "C.UTF-8"}, stdin=subprocess.DEVNULL)
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or result.stdout.strip() or f"{args[0]} exited {result.returncode}")
    return result.stdout.strip()


def optional_command(*args, timeout=2):
    try:
        return execute(*args, timeout=timeout)
    except (RuntimeError, subprocess.TimeoutExpired, FileNotFoundError):
        return None


class Sources:
    def __init__(self, root=Path("/")):
        self.root = root

    def read(self, path):
        try:
            return (self.root / str(path).lstrip("/")).read_text().strip()
        except OSError as error:
            if error.errno not in OPTIONAL_SENSOR_ERRORS:
                raise
            return None

    def number(self, path, scale=1):
        value = self.read(path)
        return int(value) / scale if value is not None else None

    def paths(self, pattern):
        return ["/" + str(p.relative_to(self.root)) for p in sorted(self.root.glob(pattern.lstrip("/")))]

    command = staticmethod(optional_command)

    def disk(self, mount):
        path = self.root / mount.lstrip("/")
        if not path.is_mount():
            return None
        fs = os.statvfs(path)
        used = (fs.f_blocks - fs.f_bfree) * fs.f_frsize
        available = fs.f_bavail * fs.f_frsize
        return Disk(used, available)

    @staticmethod
    def connects(host, port):
        with socket.socket() as conn:
            conn.settimeout(0.45)
            return conn.connect_ex((host, port)) == 0

    @staticmethod
    def proxy():
        connection = http.client.HTTPConnection("127.0.0.1", 9091, timeout=1.5)
        try:
            connection.request("GET", "/api/status")
            response = connection.getresponse()
            if response.status == 200:
                status = json.loads(response.read(65536))
                if isinstance(status, dict) and "active_core" in status:
                    return status
        except (OSError, http.client.HTTPException, ValueError):
            return None
        finally:
            connection.close()
        return None


@dataclass(frozen=True)
class Disk:
    used: int
    available: int

    @property
    def fraction(self):
        total = self.used + self.available
        return self.used / total if total else 0

    @property
    def warning(self):
        return self.fraction >= 0.85


def parse_link(text):
    fields = dict(re.findall(r"^\s*(SSID|signal|freq):\s*(.+)$", text or "", re.M))
    signal = fields.get("signal", "").split()
    return fields.get("SSID"), int(signal[0]) if signal else None


def observe_board(command=optional_command, ap_present=None):
    """Only this bounded set of reads needs configfs, raw-slot or netlink access."""
    if ap_present is None:
        ap_present = Path("/sys/class/net/ap0").exists()
    usb = command(BIN + "pixel2-usb-gadget-mode", "status")
    slot = re.fullmatch(r"Current slot: _([ab])", command(BIN + "qbootctl", "-c") or "")
    ssid, rssi = parse_link(command("/usr/sbin/iw", "dev", "wlan0", "link"))
    stations = command("/usr/sbin/iw", "dev", "ap0", "station", "dump") if ap_present else None
    return {"usb": json.loads(usb) if usb else {}, "slot": slot[1].upper() if slot else None,
            "ssid": ssid, "rssi": rssi,
            "clients": len(re.findall("^Station ", stations, re.M)) if stations is not None else None}


def read_units(io, units):
    names = [unit if "." in unit else unit + ".service" for unit in units]
    result = io.command(BIN + "systemctl", "show", "-p", "Id,ActiveState", *names)
    states = {}
    for block in (result or "").split("\n\n"):
        props = dict(line.split("=", 1) for line in block.splitlines() if "=" in line)
        if "Id" in props:
            states[props["Id"].removesuffix(".service")] = props.get("ActiveState")
    return states


def container_status(units):
    if not units:
        return {"Docker": None, "LXC": None}
    return {"Docker": units["docker"] == "active", "LXC": units["lxc"] == units["lxc-net"] == "active"}


def unit_states(io):
    containers = CONTAINER_UNITS if LIVECD else ("lxc-net", "pixel2-lxc-usb-publish")
    states = read_units(io, ("pixel2-cellular", "pixel2-bluetooth", "pixel2-health",
                             "pixel2-ups-guard", *containers))
    # systemctl show exits nonzero for a transient unit that has not been created.
    hotspot = io.command(BIN + "systemctl", "show", "-p", "Id,ActiveState", "pixel2-hotspot.service")
    props = dict(line.split("=", 1) for line in (hotspot or "").splitlines() if "=" in line)
    states["pixel2-hotspot"] = props.get("ActiveState", "inactive")
    return states


def wifi_ipv6(entries):
    global_addrs = [e for e in entries if e["family"] == "inet6" and e.get("scope", "global") == "global"
                    and not ip_address(e["local"]).is_link_local]
    # Prefer a usable, stable address over deprecated or privacy addresses.
    global_addrs.sort(key=lambda e: (e.get("deprecated", False) or e.get("preferred_life_time") == 0,
                                     e.get("temporary", False)))
    return [entry["local"] for entry in global_addrs]


def set_controller(net, proxy):
    control = proxy["control"] if proxy and proxy["active_core"] in ("mihomo", "sing-box") else None
    net["controller"] = control["address"] if control else None
    net["services"]["Proxy"] = control["listening"] if control else None


def network(io, board, units):
    addr = io.command(BIN + "ip", "-j", "address")
    routes = {}
    for family, option in (("v4", "-4"), ("v6", "-6")):
        raw = io.command(BIN + "ip", "-j", option, "route", "show", "default")
        routes[family] = sorted(json.loads(raw or "[]"), key=lambda route: route.get("metric", 0))
    interfaces = {}
    wlan_ipv6 = []
    for link in json.loads(addr or "[]"):
        name = link["ifname"]
        if name not in NETWORKS:
            continue
        def addresses(family):
            return [entry["local"] for entry in link["addr_info"] if entry["family"] == family]
        if name == "wlan0":
            wlan_ipv6 = wifi_ipv6(link["addr_info"])
        interfaces[name] = {"up": "LOWER_UP" in link["flags"], "v4": addresses("inet"),
                            "v6": addresses("inet6"),
                            "state": link.get("operstate", "UNKNOWN")}
    active = [name for name in NETWORKS if interfaces.get(name, {}).get("up")]
    routed = [ip for family, defaults in routes.items() for route in defaults
              if route.get("dev") in active for ip in interfaces[route["dev"]][family]]
    local = [ip for family in routes for name in active for ip in interfaces[name][family]]
    primary = next(iter(routed or local), None)
    gateways = [r["gateway"] for defaults in routes.values() for r in defaults
                if r.get("dev") == "wlan0" and "gateway" in r and not ip_address(r["gateway"]).is_link_local]
    proxy = io.proxy()
    core = proxy.get("active_core") if proxy else None
    services = {"SSH :22": io.connects("127.0.0.1", 22), "WebUI :9091": proxy is not None}
    if LIVECD:
        services.update(container_status(units))
    else:
        # Only the daemon can check the destination of the current LXC forwarding rule.
        forwarding = units.get("lxc-net") == units.get("pixel2-lxc-usb-publish") == "active"
        services["Docker :8081"] = io.connects("127.0.0.1", 8081)
        services["LXC :8082"] = None if forwarding else False
    usb_state = json.loads(io.read(USB_NET_STATE) or "{}")
    usb = {**board.get("usb", {}), "net_mode": io.read(USB_NET_MODE) or "auto",
           **{key: usb_state.get(key) for key in ("effective_role", "lease_ip", "peer_ip")}}
    net = {**board, "interfaces": interfaces, "wifi_ipv6": wlan_ipv6, "active": len(active) if addr is not None else None,
           "primary": primary, "gateway": ", ".join(gateways) or None,
           "services": services, "core": core, "usb": usb, "mdns_host": usb_state.get("mdns_host"),
           "radios": {radio: RADIO_STATES.get(units.get("pixel2-" + radio)) for radio in RADIOS}}
    set_controller(net, proxy)
    return net


def product(a, b):
    return None if a is None or b is None else a * b


def power(io, units):
    voltage = io.number(BMS + "/voltage_now", 1e6)
    current = io.number(BMS + "/current_now", 1e6)  # positive on discharge on walleye
    usb_v = io.number(CHARGER + "/voltage_now", 1e6)
    usb_i = io.number(CHARGER + "/current_now", 1e6)
    online = io.read(CHARGER + "/online")
    status = io.read(CHARGER + "/status")
    behaviour = io.read(CHARGER + "/charge_behaviour") or ""
    inhibited = "[inhibit-charge]" in behaviour or behaviour == "inhibit-charge"
    mode = io.command(BIN + "pixel2-charge-mode", "status", "--json")
    selected = json.loads(mode)["selected_charge_mode"] if mode else None
    battery_w = product(voltage, current)
    input_w = product(usb_v, usb_i) if online == "1" else 0 if online == "0" else None
    system_w = input_w + battery_w if input_w is not None and battery_w is not None else None
    if online == "0":
        label = "Discharging"
    elif online == "1" and inhibited:
        label = "Bypass" if selected == "bypass" else "Auto · Hold" if selected else status
    else:
        label = status
    cpus = [io.number(zone + "/temp", 1000) for zone in io.paths("/sys/class/thermal/thermal_zone*")
            if re.fullmatch(r"cpu[0-7]-thermal", io.read(zone + "/type") or "")]
    skin = io.paths("/sys/bus/iio/devices/iio:device*/in_temp*back_therm_input")
    ups = None
    if online == "0":
        ups = "On battery"
    elif online == "1" and voltage is not None:
        ups = "Guard armed" if units.get("pixel2-ups-guard") == "active" else "Guard inactive"
    charge_w = max(0, -battery_w) if battery_w is not None else None
    if online == "0" or inhibited:
        charge_w = 0
    return {"capacity": io.number(BMS + "/capacity"), "mode": label, "selected": selected, "charge_w": charge_w,
            "system_w": system_w if system_w is not None and system_w >= 0 else None,
            "usb_v": usb_v, "usb_i": usb_i, "battery_v": voltage, "ups": ups,
            "cpu_c": max((t for t in cpus if t is not None), default=None),
            "battery_c": io.number(BMS + "/temp", 10), "skin_c": io.number(skin[0], 1000) if skin else None}


class Collector:
    def __init__(self, sources=None):
        self.io = Sources() if sources is None else sources
        self.daemon = DaemonClient() if sources is None else None
        self.previous_cpu = None

    def cpu_ticks(self):
        stat = self.io.read("/proc/stat")
        if stat:
            ticks = list(map(int, stat.splitlines()[0].split()[1:9]))
            return sum(ticks), sum(ticks[3:5])
        return None

    def compute(self, units):
        io = self.io
        ticks = self.cpu_ticks()
        usage = None
        if ticks:
            total, idle = ticks
            if self.previous_cpu and total > self.previous_cpu[0]:
                usage = 100 * (1 - (idle - self.previous_cpu[1]) / (total - self.previous_cpu[0]))
            self.previous_cpu = (total, idle)
        frequencies = [io.number(p, 1000) for p in io.paths("/sys/devices/system/cpu/cpufreq/policy*/scaling_cur_freq")]
        freqs = [f for f in frequencies if f is not None]
        mem = dict(re.findall(r"^(MemAvailable|MemTotal):\s*(\d+) kB", io.read("/proc/meminfo") or "", re.M))
        ram = None
        if "MemAvailable" in mem and "MemTotal" in mem:
            total = int(mem["MemTotal"]) * 1024
            ram = (total - int(mem["MemAvailable"]) * 1024, total)
        zram = io.read("/sys/block/zram0/mm_stat")
        size = io.number("/sys/block/zram0/disksize")
        uptime = io.read("/proc/uptime")
        heartbeat = io.read("/run/pixel2/watchdog-heartbeat")
        wdt = io.read("/sys/class/watchdog/watchdog0/state")
        fresh = uptime and heartbeat and 0 <= float(uptime.split()[0]) - float(heartbeat.split()[0]) <= 90
        ok = None if not wdt else (wdt == "active" and io.read("/sys/class/watchdog/watchdog0/timeout") == "30"
                                   and units.get("pixel2-health") == "active" and bool(fresh))
        return {"cpu": usage, "freq": (min(freqs), max(freqs)) if freqs else None, "ram": ram,
                "zram": (int(zram.split()[0]), size) if zram and size else None,
                "disks": {p: io.disk(p) for p in (BACKING, "/")},
                "uptime": int(float(uptime.split()[0])) if uptime else None, "watchdog": ok}

    def sample(self, *, network_details=True):
        if self.daemon is not None and self.daemon.available():
            return self.daemon.sample(network_details=network_details)
        io = self.io
        if self.previous_cpu is None:
            self.previous_cpu = self.cpu_ticks()
        observed = io.command(BIN + "systemctl", "--no-ask-password", "start", "pixel2-control-center@observe.service",
                              timeout=9)
        board = json.loads(io.read(OBSERVED)) if observed is not None else {}
        units = unit_states(io)
        panel = "/sys/class/backlight/c994000.dsi.0/"
        brightness, maximum = io.number(panel + "brightness"), io.number(panel + "max_brightness")
        return {"network": network(io, board, units), "power": power(io, units), "compute": self.compute(units),
                "units": units, "brightness": 100 * brightness / maximum if brightness is not None and maximum else None}
