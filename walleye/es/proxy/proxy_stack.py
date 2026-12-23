"""Manage Pixel 2 application-proxy services and their operator configuration."""

import argparse
import contextlib
import fcntl
import json
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

CONFIG_ROOT = Path("/etc/pixel2/proxy")
SYSTEMCTL = "/usr/bin/systemctl"
PYTHON = "/usr/bin/python3"
LIBEXEC = Path("/usr/libexec/pixel2-proxy-stack")
LOOPBACK = "127.0.0.1"
CONTROLLER = f"{LOOPBACK}:9090"
LOCAL_ORIGINS = ["http://127.0.0.1:9091", "http://localhost:9091"]
CONFIG_NAMES = {"mihomo": "config.yaml", "sing-box": "config.json"}
UNITS = {core: f"pixel2-proxy-{core}.service" for core in CONFIG_NAMES}
CHOICES = (*UNITS, "off")
MAX_CONFIG = 8 * 1024 * 1024
SERVICE_USER = "pixel2-proxy"
CHECK_SANDBOX = (
    f"User={SERVICE_USER}", f"Group={SERVICE_USER}", "UMask=0027",
    "CapabilityBoundingSet=", "NoNewPrivileges=yes",
    "PrivateDevices=yes", "ProtectHome=yes", "ProtectSystem=strict",
    "ProtectKernelTunables=yes", "ProtectKernelModules=yes", "ProtectControlGroups=yes",
    "RestrictNamespaces=yes", "RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6 AF_NETLINK",
    "RuntimeDirectory=pixel2-proxy-check", "TimeoutStartSec=60s",
)


class StackError(Exception):
    pass


def run(*command, timeout=100, stdin=None):
    result = subprocess.run(command, stdin=stdin, capture_output=True, text=True, errors="replace", timeout=timeout)
    if result.returncode:
        raise StackError((result.stderr or result.stdout).strip() or f"{command[0]} exited {result.returncode}")
    return result.stdout


@contextlib.contextmanager
def staged_file(directory, contents):
    with tempfile.NamedTemporaryFile(dir=directory, delete=False) as stream:
        path = Path(stream.name)
        try:
            stream.write(contents)
            stream.flush()
            os.fsync(stream.fileno())
            yield path
        finally:
            path.unlink(missing_ok=True)


def atomic_write(path, contents, mode=0o600):
    with staged_file(path.parent, contents) as candidate:
        candidate.chmod(mode)
        candidate.replace(path)


class ProxyStack:
    def __init__(self, config_root=CONFIG_ROOT):
        self.config_root = config_root
        self.selection = config_root / "active-core"
        self.secret = config_root / "controller-secret"

    @contextlib.contextmanager
    def locked(self):
        with (self.config_root / ".lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield

    def initialize(self):
        with self.locked():
            if not self.secret.exists():
                atomic_write(self.secret, f"{secrets.token_hex(32)}\n".encode())

    def selected_core(self):
        if not self.selection.exists():
            return "off"
        core = self.selection.read_text().strip()
        if core not in CHOICES:
            raise StackError(f"Invalid saved core in {self.selection}")
        return core

    def service_states(self):
        data = run(SYSTEMCTL, "show", "--property=Id,ActiveState,SubState", *UNITS.values())
        by_unit = {}
        for block in data.strip().split("\n\n"):
            fields = dict(line.split("=", 1) for line in block.splitlines())
            by_unit[fields["Id"]] = {
                "state": fields["ActiveState"], "substate": fields["SubState"],
            }
        return {core: by_unit[unit] for core, unit in UNITS.items()}

    def running_core(self, services=None):
        if services is None:
            services = self.service_states()
        return next((core for core in services if services[core]["state"] == "active"), "off")

    def controller_info(self, core=None):
        target = core or self.running_core()
        if target in UNITS:
            meta_path = Path(f"/run/pixel2-proxy-{target}/controller.json")
            try:
                meta = json.loads(meta_path.read_text())
                if isinstance(meta, dict) and meta.get("address") and meta.get("port"):
                    return {
                        "address": str(meta["address"]),
                        "port": int(meta["port"]),
                        "secret": str(meta.get("secret", "")),
                        "ports": meta["ports"],
                    }
            except (OSError, ValueError, TypeError):
                pass
        secret = self.secret.read_text().strip() if self.secret.is_file() else ""
        return {"address": CONTROLLER, "port": 9090, "secret": secret, "ports": []}

    def status(self):
        services = self.service_states()
        versions = run("/usr/bin/dpkg-query", "-W", "-f=${Package}\t${Version}\n", *UNITS)
        for line in versions.splitlines():
            core, version = line.split("\t")
            services[core]["version"] = version
        active = self.running_core(services)
        controller = self.controller_info(active)
        with socket.socket() as connection:
            connection.settimeout(0.25)
            listening = connection.connect_ex((LOOPBACK, controller["port"])) == 0
        return {
            "selected_core": self.selected_core(),
            "active_core": active,
            "control": {"address": controller["address"], "listening": listening},
            "ports": controller["ports"],
            "max_config_bytes": MAX_CONFIG,
            "services": services,
        }

    def logs(self, core):
        return run(
            "/usr/bin/journalctl", "--no-pager", "--quiet", "--lines=20",
            "--output=short-iso", f"--unit={UNITS[core]}",
        )[-16000:]

    def activate(self, core):
        if core == "off":
            run(SYSTEMCTL, "stop", *UNITS.values())
        else:
            # Conflicts and ordering in the units make the stop and start one transaction.
            run(SYSTEMCTL, "start", UNITS[core])

    def switch(self, core):
        with self.locked():
            previous = self.running_core()
            try:
                self.activate(core)
                atomic_write(self.selection, f"{core}\n".encode(), mode=0o644)
            except (StackError, OSError, subprocess.TimeoutExpired):
                self.activate(previous)
                raise

    def restore(self):
        with self.locked():
            core = self.selected_core()
            if core != "off":
                self.activate(core)

    def validate(self, core, source):
        state_dir = f"pixel2-proxy-{core}"
        command = ["/usr/bin/systemd-run", "--quiet", "--pipe", "--wait", "--collect"]
        for setting in CHECK_SANDBOX:
            command.extend(("--property", setting))
        command.extend((
            "--property", f"StateDirectory={state_dir}",
            "--property", "StateDirectoryMode=0700",
            "--property", f"LoadCredential=controller-secret:{self.secret}",
            PYTHON, LIBEXEC / "proxy_config.py", core,
            "/run/pixel2-proxy-check", f"/var/lib/{state_dir}",
        ))
        # Match StandardInput=file: in the services. The config can exceed
        # systemd's credential budget, while the controller key stays separate.
        with Path(source).open("rb") as config:
            run(*command, stdin=config)

    def reload(self):
        with self.locked():
            core = self.running_core()
            if core == "off":
                raise StackError("No proxy core is running")
            config = self.config_root / core / CONFIG_NAMES[core]
            self.validate(core, config)
            run(SYSTEMCTL, "restart", UNITS[core])

    def import_config(self, core, contents):
        if not 0 < len(contents) <= MAX_CONFIG:
            raise StackError(f"Configuration must be between 1 byte and {MAX_CONFIG // 2**20} MiB")
        path = self.config_root / core / CONFIG_NAMES[core]
        with self.locked(), staged_file(path.parent, contents) as candidate:
            self.validate(core, candidate)
            previous = path.read_bytes() if path.exists() else None
            running = self.running_core() == core
            candidate.replace(path)
            if running:
                try:
                    run(SYSTEMCTL, "restart", UNITS[core])
                except (StackError, OSError, subprocess.TimeoutExpired):
                    if previous is None:
                        path.unlink()
                    else:
                        atomic_write(path, previous)
                    run(SYSTEMCTL, "restart", UNITS[core])
                    raise


def ready(target_path):
    raw = target_path.read_text().strip()
    address, secret = CONTROLLER, raw
    try:
        meta = json.loads(raw)
        if isinstance(meta, dict) and meta.get("address"):
            address = str(meta["address"])
            secret = str(meta.get("secret", ""))
    except ValueError:
        pass
    headers = {"Authorization": f"Bearer {secret}"} if secret else {}
    request = urllib.request.Request(f"http://{address}/version", headers=headers)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    deadline = time.monotonic() + 12
    while True:
        try:
            with opener.open(request, timeout=0.5) as response:
                if json.load(response).get("version"):
                    return
        except urllib.error.URLError as error:
            if time.monotonic() >= deadline:
                raise StackError(f"Controller at {address} did not become ready") from error
        if time.monotonic() >= deadline:
            raise StackError(f"No version from controller at {address}")
        time.sleep(0.2)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status").add_argument("--json", action="store_true")
    commands.add_parser("switch").add_argument("core", choices=CHOICES)
    validate = commands.add_parser("validate")
    validate.add_argument("core", choices=UNITS)
    validate.add_argument("file", type=Path)
    commands.add_parser("reload")
    commands.add_parser("init")
    commands.add_parser("restore")
    commands.add_parser("ready").add_argument("secret", type=Path)
    args = parser.parse_args()
    stack = ProxyStack()
    try:
        if args.command == "status":
            status = stack.status()
            print(json.dumps(status, ensure_ascii=False, indent=None if args.json else 2))
        elif args.command == "switch":
            stack.switch(args.core)
        elif args.command == "validate":
            with stack.locked():
                stack.validate(args.core, args.file)
        elif args.command == "reload":
            stack.reload()
        elif args.command == "init":
            stack.initialize()
        elif args.command == "restore":
            stack.restore()
        elif args.command == "ready":
            ready(args.secret)
    except (StackError, OSError, subprocess.TimeoutExpired) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
