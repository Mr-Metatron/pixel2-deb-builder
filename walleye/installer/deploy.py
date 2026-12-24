#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-only
"""Install from a paired, read-only walleye LiveCD. No caller-supplied device paths."""
from contextlib import contextmanager
from dataclasses import dataclass
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import uuid

LIVE = Path("/run/livecd")
STATE = Path("/run/walleye-install")
STAGE = LIVE / "live-rw/install"
CONFIGURE = Path("/usr/libexec/walleye/installed/configure.sh")
ROOT_CHECK = "/usr/libexec/pixel2/pixel2-root-check"
UNIT = "walleye-install.service"
MIB = 1024 * 1024


def require(ok, message):
    if not ok:
        raise SystemExit(message)


def output(*args):
    return subprocess.check_output(args, text=True).strip()


def run(*args):
    subprocess.run(args, check=True)


def read(path):
    return Path(path).read_text(encoding="ascii").strip()


def check_bytes(stream, record, name):
    """A partition may be larger than its factory image, notably vbmeta."""
    left = record["bytes"]
    digest = hashlib.sha256()
    while left:
        block = stream.read(min(left, MIB))
        require(block, f"Short read on {name}. 读取 {name} 时提前结束。")
        digest.update(block)
        left -= len(block)
    require(digest.hexdigest() == record["sha256"],
            f"{name} does not match the selected image. {name} 与所选镜像不一致，已停止。")


@dataclass(frozen=True)
class Target:
    slot: str
    disk: Path
    data: Path
    boot: Path
    dtbo: Path
    vbmeta: Path

    def check_stock(self, stock):
        for name, size in (("boot", 32 * MIB), ("dtbo", 8 * MIB), ("vbmeta", 4096)):
            device = getattr(self, name)
            require(stock[name]["bytes"] == size, f"Unexpected stock {name} size")
            with device.open("rb") as src:
                check_bytes(src, stock[name], f"Android {name}_{self.slot}")


def phone_target(slot):
    """Use only the internal UFS controller and the already successful active slot."""
    require(slot in ("a", "b") and output(ROOT_CHECK, "slot") == "Active slot: _" + slot,
            "Unexpected active slot. 当前启动槽与准备时不符。")
    require(output("qbootctl", "-n", slot) == f"SLOT _{slot}: is marked successful",
            "Start the original system successfully first. 请先正常启动原系统。")
    labels = Path("/dev/disk/by-partlabel")
    data = (labels / "userdata").resolve(strict=True)
    disk = (Path("/sys/class/block") / data.name).resolve(strict=True).parent
    require("1da4000.ufshc" in disk.parts and disk.parent.name == "block", "Expected onboard UFS")
    target = Target(slot, Path("/dev") / disk.name, data,
                    *((labels / (name + "_" + slot)).resolve(strict=True)
                      for name in ("boot", "dtbo", "vbmeta")))
    for device in (target.boot, target.dtbo, target.vbmeta, target.data):
        require(device.is_block_device() and (disk / device.name / "partition").is_file(),
                "Unexpected partition location. 分区位置不匹配。")
        require(output("blockdev", "--getro", device) == "1", "The trial must be read-only. 需要只读试用系统。")
        require(not any((disk / device.name / "holders").iterdir()), "Partition in use. 分区正在使用。")
        mounts = json.loads(output("lsblk", "-Jno", "MOUNTPOINTS", device))["blockdevices"]
        require(len(mounts) == 1 and not any(mounts[0]["mountpoints"]), "Partition mounted. 分区正在使用。")
    require(output("blockdev", "--getro", target.disk) == "1" and
            int(output("blockdev", "--getsize64", target.boot)) == 32 * MIB and
            int(output("blockdev", "--getsize64", target.dtbo)) == 8 * MIB and
            int(output("blockdev", "--getsize64", target.vbmeta)) == 65536,
            "Unexpected Pixel 2 partition layout. 分区布局不匹配。")
    return target


def hardware():
    # Use the identity supplied by the bootloader on this boot. The serial
    # is returned over authenticated SSH, never placed in the command line.
    fields = shlex.split(read("/proc/cmdline"))

    def value(key):
        values = [field.split("=", 1)[1] for field in fields if field.startswith(key + "=")]
        require(len(values) == 1 and values[0], "Missing bootloader identity. 引导程序没有提供完整设备身份。")
        return values[0]

    require(value("androidboot.revision") == "MP1" and value("androidboot.verifiedbootstate") == "orange",
            "Installation needs an unlocked MP1. 永久安装需要已解锁的 MP1 手机。")
    return value("androidboot.serialno")


def preflight(plan):
    require(Path("/run/walleye-livecd").is_file() and read("/run/walleye-livecd") == "1" and
            read("/etc/walleye/ram-trial-id") == str(uuid.UUID(plan["trial"])) and
            read(LIVE / "owner.sha256") == plan["owner"]["sha256"],
            "Different trial or owner files. 手机与机主资料不匹配。")
    serial = hardware()
    require(read("/sys/class/power_supply/pmi8998-charger/online") == "1",
            "Keep USB power connected. 请保持 USB 供电。")
    capacity = int(read("/sys/class/power_supply/bms/capacity"))
    temperature = int(read("/sys/class/power_supply/bms/temp"))
    require(50 <= capacity <= 100 and 0 <= temperature < 420,
            f"Battery {capacity}%, {temperature / 10:g} °C. Need 50% or more at 0 to under 42 °C. "
            "请充电至至少 50%，电池温度需在 0 ℃ 到 42 ℃ 之间（不含 42 ℃）。")
    run(ROOT_CHECK, "graphics-preflight")
    target = phone_target(plan["slot"])
    size = int(output("blockdev", "--getsize64", target.data))
    require(size >= 16 * 1024 * MIB, "Not enough space in userdata. 手机存储空间不足。")
    target.check_stock(plan["stock"])
    require(not Path("/run/walleye-livecd-stage2-timeout").exists() and
            not Path("/run/server-deadline").exists(), "A timed trial cannot install. 定时试用不能安装。")
    require(0 < plan["boot"]["bytes"] <= 32 * MIB and 0 < plan["owner"]["bytes"] <= 128 * MIB,
            "Unexpected installation input size")
    for program in ("mke2fs", "e2fsck", "mount", "umount", "cp", "tar", "systemd-inhibit", "systemd-run"):
        require(shutil.which(program), "Missing installer tool: " + program)
    require(os.access(CONFIGURE, os.X_OK), "Missing installed system configuration")
    return target, dict(slot=target.slot, serial=serial, capacity=capacity, temperature=temperature, bytes=size,
                        boot_id=read("/proc/sys/kernel/random/boot_id"))


@contextmanager
def writable(disk, partition):
    """Lock out udev probes and expose just one partition during the write."""
    with disk.open("rb") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        base = Path("/sys/class/block", disk.name)
        for entry in base.glob("*/partition"):
            run("blockdev", "--setro", Path("/dev", entry.parent.name))
        try:
            run("blockdev", "--setrw", disk)
            run("blockdev", "--setrw", partition)
            yield
        finally:
            run("blockdev", "--setro", disk)
            run("blockdev", "--setro", partition)


@contextmanager
def mounted(device, options):
    # Never recursively delete a mount point if unmount fails.
    path = Path(tempfile.mkdtemp(prefix="walleye-root-", dir="/run"))
    try:
        run("mount", "-t", "ext4", "-o", options, device, path)
        try:
            yield path
        finally:
            run("umount", path)
    finally:
        path.rmdir()


def write_system(target, base, owner, configure, report):
    """Build a clean root, never a copy of the running user's writable layer."""
    with writable(target.disk, target.data):
        report("format")
        run("mke2fs", "-q", "-F", "-t", "ext4", "-L", "pixel2-es-prod", "-m", "1",
            "-E", "nodiscard", target.data)
        with mounted(target.data, "rw,noatime") as root:
            report("copy")
            run("cp", "-a", str(base) + "/.", root)
            report("configure")
            run("tar", "--extract", "--file", owner, "--directory", root, "--numeric-owner",
                "--same-owner", "--same-permissions")
            run(configure, root)
            (root / "etc/walleye/installed").write_text(target.slot + "\n", encoding="ascii")
            run("sync", "-f", root)
        run("blockdev", "--flushbufs", target.data)
    report("verify")
    run("e2fsck", "-fn", target.data)
    with mounted(target.data, "ro,noload") as root:
        require(read(root / "etc/walleye/installed") == target.slot and
                (root / "usr/lib/systemd/systemd").is_file() and
                (root / "etc/walleye/enroll/password.hash").stat().st_size > 0 and
                not (root / "etc/walleye/ram-trial-id").exists(), "Installed root is incomplete")


def write_boot(target, image, report):
    """Commit boot last. Replace the full image including the old stock footer."""
    payload = image.read_bytes()
    require(0 < len(payload) <= 32 * MIB and payload.startswith(b"ANDROID!"), "Invalid boot image")
    payload = payload.ljust(32 * MIB, b"\0")
    report("boot")
    with writable(target.disk, target.boot):
        with target.boot.open("r+b", buffering=0) as dest:
            require(dest.write(payload) == len(payload), "Incomplete boot partition write")
            os.fsync(dest.fileno())
        run("blockdev", "--flushbufs", target.boot)
    with target.boot.open("rb") as saved:
        require(saved.read(len(payload)) == payload, "Boot partition readback failed")


def report(phase):
    temporary = STATE / "phase.new"
    temporary.write_text(phase + "\n", encoding="ascii")
    temporary.chmod(0o644)
    temporary.replace(STATE / "phase")


def install():
    plan = json.loads(read(STAGE / "plan.json"))
    target, info = preflight(plan)
    require(info["boot_id"] == plan["boot_id"], "Different boot")
    write_system(target, LIVE / "live-ro", STAGE / "owner", CONFIGURE, report)
    target.check_stock(plan["stock"])
    write_boot(target, STAGE / "boot", report)
    shutil.rmtree(STAGE)
    report("done")


def receive(path, record):
    with path.open("xb") as dest:
        left = record["bytes"]
        while left:
            block = sys.stdin.buffer.read(min(left, MIB))
            require(block, "Incomplete transfer. 传输中断，手机存储未改动。")
            dest.write(block)
            left -= len(block)
    with path.open("rb") as src:
        check_bytes(src, record, path.name)


def launch(plan):
    """Finish USB transfer before handing off to a phone-local systemd service."""
    require(not STATE.exists(), "Check installation status. 请查看本次安装进度。")
    require(shutil.disk_usage(STAGE.parent).free > plan["owner"]["bytes"] + plan["boot"]["bytes"],
            "Restart a clean trial for more free memory. 请重新开始一次干净试用以释放内存。")
    with tempfile.TemporaryDirectory(dir=STAGE.parent) as temporary:
        staging = Path(temporary)
        print("READY", flush=True)
        receive(staging / "boot", plan["boot"])
        receive(staging / "owner", plan["owner"])
        require(not sys.stdin.buffer.read(1), "Unexpected trailing data")
        with tarfile.open(staging / "owner", "r:") as archive:
            require(archive.extractfile("etc/walleye/ram-trial-id").read().decode().strip() == plan["trial"],
                    "Owner files are from a different session")
        with (staging / "boot").open("rb") as image:
            require(image.read(8) == b"ANDROID!", "Invalid boot image")
        (staging / "plan.json").write_text(json.dumps(plan), encoding="ascii")
        staging.rename(STAGE)
    STATE.mkdir()
    STATE.chmod(0o755)
    report("ready")
    run("systemd-run", "--quiet", "--unit=" + UNIT, "--property=PrivateMounts=yes",
        "--property=RemainAfterExit=yes", "--property=Type=exec",
        "/usr/bin/systemd-inhibit", "--what=shutdown:sleep", "--mode=block",
        "--why=Installing Debian on Pixel 2", "/usr/bin/python3", "-IB", __file__, "commit")
    print("STARTED", flush=True)


def main():
    os.umask(0o077)
    require(os.geteuid() == 0, "Root required")
    action, *args = sys.argv[1:]
    if action == "commit":
        require(os.environ.get("SYSTEMD_EXEC_PID") == str(os.getpid()) or
                os.environ.get("INVOCATION_ID"), "Expected systemd installation unit")
        install()
        return
    require(action in ("check", "install"), "Unknown installation operation")
    plan = json.loads(args[0])
    _, info = preflight(plan)
    if action == "check":
        print(json.dumps(info))
    else:
        require(info["boot_id"] == plan["boot_id"], "Trial restarted. 试用已经重启。")
        launch(plan)


if __name__ == "__main__":
    main()
