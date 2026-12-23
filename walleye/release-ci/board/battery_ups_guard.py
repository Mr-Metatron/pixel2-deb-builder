#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-only
"""Monitor power loss and prepare the local machine for a low-battery shutdown."""
import argparse
import configparser
from dataclasses import asdict, dataclass
import fcntl
import json
import os
from pathlib import Path
import subprocess
import time

CONFIG = Path("/etc/battery-ups-guard.conf")
RUNTIME = Path("/run/battery-ups-guard")
SUPPLIES = Path("/sys/class/power_supply")
PERIOD = 15
DOCKER = ("docker", "--host", "unix:///run/docker.sock")


def device_name(value):
    if not value or value in (".", "..") or "/" in value or value.startswith("-"):
        raise ValueError(f"Invalid device name: {value!r}")
    return value


@dataclass(frozen=True)
class Volume:
    name: str
    mount: str

    @classmethod
    def parse(cls, word):
        name, separator, mount = word.partition(":")
        path = Path(mount)
        if not separator or not path.is_absolute() or path == Path("/") or ".." in path.parts:
            raise ValueError("Specify each LUKS target as a mapper-name:/data/mount")
        return cls(device_name(name), str(path))


@dataclass(frozen=True)
class Policy:
    battery: str
    ac: tuple
    status: str
    typec_port: str
    grace_seconds: int
    low_soc: int
    low_voltage_mv: int
    low_samples: int
    runtimes: tuple
    volumes: tuple
    action: str


def parse_policy(contents):
    parser = configparser.ConfigParser(interpolation=None, delimiters=("=",))
    parser.read_string("[guard]\n" + contents)
    if parser.sections() != ["guard"] or parser.defaults():
        raise ValueError("Use plain KEY=value settings")
    cfg = parser["guard"]
    allowed = {"battery_supply", "ac_supplies", "status_supply", "typec_port", "grace_seconds",
               "low_soc", "low_voltage_mv", "low_samples", "runtimes", "luks_targets", "action"}
    if unknown := set(cfg) - allowed:
        raise ValueError("Unknown configuration keys: " + ", ".join(sorted(unknown)))
    battery = device_name(cfg["battery_supply"])
    ac = tuple(device_name(name) for name in cfg["ac_supplies"].split())
    if not ac:
        raise ValueError("AC_SUPPLIES requires an external power supply")
    port = cfg.get("typec_port", "")
    policy = Policy(
        battery=battery, ac=ac, status=device_name(cfg.get("status_supply", battery)),
        typec_port=device_name(port) if port else "",
        grace_seconds=cfg.getint("grace_seconds", 60), low_soc=cfg.getint("low_soc", 20),
        low_voltage_mv=cfg.getint("low_voltage_mv", 0), low_samples=cfg.getint("low_samples", 2),
        runtimes=tuple(cfg.get("runtimes", "").split()),
        volumes=tuple(Volume.parse(word) for word in cfg.get("luks_targets", "").split()),
        action=cfg.get("action", "dry-run"),
    )
    if policy.action not in ("dry-run", "shutdown") or set(policy.runtimes) - {"docker", "lxc"}:
        raise ValueError("Use ACTION=dry-run or shutdown and RUNTIMES from docker, lxc")
    if (policy.grace_seconds < 0 or not 0 <= policy.low_soc <= 100 or
            policy.low_voltage_mv < 0 or policy.low_samples < 1):
        raise ValueError("Invalid grace period or battery thresholds")
    return policy


def read_sample(policy):
    for name in policy.ac:
        online = int((SUPPLIES / name / "online").read_text())
        if online not in (0, 1):
            raise ValueError(f"Invalid online state for {name}")
        if online:
            return None
    if policy.typec_port:
        port = Path("/sys/class/typec") / policy.typec_port
        if not port.is_dir():
            raise FileNotFoundError(port)
        if port.with_name(port.name + "-partner").exists():
            return None
    if (SUPPLIES / policy.status / "status").read_text().strip() != "Discharging":
        return None
    battery = SUPPLIES / policy.battery
    soc = int((battery / "capacity").read_text())
    voltage_uv = int((battery / "voltage_now").read_text()) if policy.low_voltage_mv else None
    if not 0 <= soc <= 100 or (voltage_uv is not None and voltage_uv <= 0):
        raise ValueError("Invalid battery telemetry")
    return soc, voltage_uv


@dataclass
class Observation:
    first: float
    last: float
    low_count: int = 0
    done: bool = False


def observe(state, sample, policy, now):
    if sample is None:
        return None, []
    if state is None or (not state.done and now - state.last >= 2 * PERIOD):
        state = Observation(now, now - PERIOD)
    if state.done:
        return state, []
    soc, voltage_uv = sample
    low = bool(policy.low_voltage_mv and voltage_uv < policy.low_voltage_mv * 1000)
    if now - state.last >= PERIOD:
        state.last = now
        state.low_count = state.low_count + 1 if low else 0
    elif not low:
        state.low_count = 0
    reasons = []
    if now - state.first >= policy.grace_seconds:
        if soc <= policy.low_soc:
            reasons.append("low_capacity")
        if low and state.low_count >= policy.low_samples:
            reasons.append("low_voltage")
    return state, reasons


def capture(*args):
    return subprocess.check_output(args, text=True, timeout=8).strip()


def active_containers(runtimes):
    active = []
    if "docker" in runtimes:
        state = capture("systemctl", "show", "-p", "ActiveState", "--value", "docker.service")
        if state == "active":
            active.extend(("docker", value) for value in capture(*DOCKER, "ps", "-q", "--no-trunc").splitlines())
        elif state != "inactive":
            raise RuntimeError(f"Docker service state is {state}")
    if "lxc" in runtimes:
        active.extend(("lxc", name) for name in capture("lxc-ls", "-1", "--active").splitlines())
    return active


def stop_command(runtime, name):
    if runtime == "docker":
        return [*DOCKER, "stop", "-t", "15", "--", name]
    if runtime == "lxc":
        return ["lxc-stop", "--nokill", "-t", "15", "-n", name]
    raise ValueError(f"Unknown runtime: {runtime}")


def volume_commands(volume):
    mapper = Path("/dev/mapper") / volume.name
    if not mapper.exists():
        return
    dev = mapper.stat().st_rdev
    number = f"{os.major(dev)}:{os.minor(dev)}"
    uuid = (Path("/sys/dev/block") / number / "dm/uuid").read_text()
    if not uuid.startswith(("CRYPT-LUKS1-", "CRYPT-LUKS2-")):
        raise ValueError(f"{mapper} is not a LUKS mapping")

    entries = json.loads(capture("findmnt", "--json", "--list", "--output", "MAJ:MIN,TARGET"))["filesystems"]
    if mounted_target(volume, number, entries):
        yield ["umount", "--", volume.mount]
    yield ["cryptsetup", "close", "--", volume.name]


def mounted_target(volume, number, entries):
    mounted = False
    for entry in entries:
        if entry["target"] == volume.mount:
            if entry["maj:min"] != number:
                raise ValueError(f"A different device is mounted at {volume.mount}")
            mounted = True
        elif entry["maj:min"] == number:
            raise ValueError(f"{volume.name} also in use at {entry['target']}")
    return mounted


def event(name, **facts):
    print(json.dumps({"event": name, **facts}), flush=True)


def prepare_shutdown(policy, permitted):
    if not permitted():
        return
    for runtime, name in active_containers(policy.runtimes):
        if not permitted():
            return
        subprocess.run(stop_command(runtime, name), check=True, timeout=25)
    if not permitted():
        return
    if active_containers(policy.runtimes):
        raise RuntimeError("Containers still active after stop requests")
    if not permitted():
        return
    subprocess.run(["sync"], check=True, timeout=15)
    for volume in policy.volumes:
        for command in volume_commands(volume):
            if not permitted():
                return
            subprocess.run(command, check=True, timeout=8)


def save_state(path, config_text, state):
    if state is None:
        path.unlink(missing_ok=True)
        return
    pending = path.with_suffix(".tmp")
    pending.write_text(json.dumps({"config": config_text, "episode": asdict(state)}))
    pending.replace(path)


def tick(config, runtime, dry_run):
    contents = config.read_text()
    policy = parse_policy(contents)
    preview = dry_run or policy.action == "dry-run"
    # The CLI override has its own episode. It must never consume a live alarm.
    statefile = runtime / ("preview.json" if dry_run else "monitor.json")
    stored = json.loads(statefile.read_text()) if statefile.exists() else None
    state = Observation(**stored["episode"]) if stored and stored["config"] == contents else None
    sample = read_sample(policy)
    state, reasons = observe(state, sample, policy, time.clock_gettime(time.CLOCK_BOOTTIME))
    save_state(statefile, contents, state)
    if not reasons:
        return
    event("low_battery", action="dry-run" if preview else policy.action, reasons=reasons,
          capacity=sample[0], voltage_uv=sample[1])

    if preview:
        state.done = True
        save_state(statefile, contents, state)
        return

    cancelled = False

    def permitted():
        nonlocal cancelled
        # Once power returns, later steps belong to a new outage.
        if cancelled:
            return False
        # An unreadable sensor must also prevent the final poweroff request.
        cancelled = True
        if config.read_text() == contents and read_sample(policy) is not None:
            cancelled = False
        return not cancelled

    try:
        prepare_shutdown(policy, permitted)
    finally:
        # Even a busy volume or failed container stop must leave systemd a
        # chance to shut down cleanly while the battery still has reserve.
        if permitted():
            subprocess.run(["systemctl", "--no-block", "poweroff"], check=True, timeout=8)
            state.done = True
            save_state(statefile, contents, state)
        else:
            save_state(statefile, contents, None)
            event("cancelled")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=CONFIG)
    parser.add_argument("--check-config", action="store_true", help="validate settings and exit")
    parser.add_argument("--dry-run", action="store_true", help="preview even with ACTION=shutdown")
    parser.add_argument("--once", action="store_true", help="take one sample and exit")
    args = parser.parse_args()
    if args.check_config:
        policy = parse_policy(args.config.read_text())
        print("Valid policy, configured action: " + policy.action)
        return
    RUNTIME.mkdir(mode=0o700, exist_ok=True)
    with (RUNTIME / "lock").open("a") as lock:
        while True:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                tick(args.config, RUNTIME, args.dry_run)
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)
            if args.once:
                return
            time.sleep(PERIOD)


if __name__ == "__main__":
    main()
