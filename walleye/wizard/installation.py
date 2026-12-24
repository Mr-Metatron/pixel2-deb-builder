# SPDX-License-Identifier: GPL-3.0-only
"""Pair a verified stock Pixel 2, review the actual target, then authorize one install."""
import json
from pathlib import Path
import select
import shlex
import shutil
import subprocess
import sys

from . import connection, factory, release

AGENT = "/usr/libexec/walleye/installer/deploy.py"
PHASES = {
    "ready": ("Checking the phone again", "手机正在再次核对安装条件"),
    "format": ("Erasing Android data and preparing storage", "正在清除 Android 数据并准备存储空间"),
    "copy": ("Copying Debian from the verified system image", "正在从已核对的镜像复制 Debian 系统"),
    "configure": ("Setting up your account, firmware and time zone", "正在配置账户、固件和时区"),
    "verify": ("Checking the installed filesystem", "正在检查写入后的文件系统"),
    "boot": ("Writing and reading back the startup image", "正在写入启动镜像并逐字节读回核对"),
    "done": ("Write verified. Restart from Control Center → Power → Restart. "
             "Check login and a second restart before relying on the installation.",
             "写入已核对。请在手机控制中心选择 Power → Restart。登录后再重启一次，确认系统能独立开机。"),
}
STATUS = r"""
set -eu
file=/run/walleye-install/phase
test -r "$file" || exit 3
last=
while :; do
    state=$(systemctl show walleye-install.service -p ActiveState --value)
    phase=$(cat "$file")
    if [ "$phase" != "$last" ]; then echo "$phase"; last=$phase; fi
    case "$state" in
        failed|inactive) exit 1 ;;
        active) [ "$phase" != done ] || exit 0 ;;
    esac
    sleep 2
done
"""


class StockMismatch(SystemExit):
    """The protected slot contains a different system. Only a trial is available."""


class NotStarted(SystemExit):
    """No installation payload was accepted. Returning to the safety check is safe."""


def add_parser(actions, kit):
    cmd = actions.add_parser("install", help="Check installation, write only with explicit confirmation · 永久安装，默认只检查")
    connection.add_options(cmd)
    cmd.add_argument("--release-dir", type=Path, default=kit.parent / "download")
    cmd.add_argument("--factory-zip", type=Path, help="Original Google factory ZIP · Google 原厂 ZIP")
    mode = cmd.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="Read-only preflight (default) · 只读检查（默认）")
    mode.add_argument("--apply", action="store_true", help="Review and confirm data loss · 查看详情并确认清除数据")
    mode.add_argument("--status", action="store_true", help="Follow the current install · 查看安装进度")


def ssh(args, tr, script):
    trial, options = connection.session(args, tr)
    command = shlex.join(["sh", "-c", connection.VERIFY_SESSION + script, "install", trial])
    return ["ssh", "-T", *options, connection.PHONE, command]


def request(args, tr, action, plan):
    command = shlex.join(["sudo", "-k", "-S", "-p", "", "--", "/usr/bin/python3", "-IB",
                          AGENT, action, json.dumps(plan, separators=(",", ":"))])
    return ssh(args, tr, "exec " + command)


def plan_install(args, tr, password):
    device = args.work_dir / "device.json"
    if not device.is_file():
        raise SystemExit(tr("Use start with this ZIP and the same session folder to boot from RAM first.",
                            "请先用本包的 start 从内存启动手机，然后选用同一会话目录。"))
    phone = json.loads(device.read_text(encoding="ascii"))
    if phone["revision"] != "MP1" or phone["slot"] not in ("a", "b"):
        raise SystemExit(tr("Installation is limited to the tested MP1 board. You can keep using the trial.",
                            "永久安装目前仅支持已实测的 MP1 主板。可以继续内存试用。"))
    revision, _, _ = release.verify(args.release_dir, android=True, installing=True)
    session = json.loads((args.work_dir / "session.json").read_text(encoding="ascii"))
    if revision != session["release_sha256"]:
        raise SystemExit(tr("Choose the ZIP used for this trial.", "请选择这次试用使用的同一份发行包。"))
    manifest = json.loads((args.release_dir / release.MANIFEST).read_text(encoding="utf-8"))
    owner = args.work_dir / release.OVERLAY
    plan = dict(trial=session["trial_id"], slot=phone["slot"], stock=factory.verify_factory(args.factory_zip, tr),
                boot=manifest["assets"][release.INSTALLED_BOOT],
                owner=dict(bytes=owner.stat().st_size, sha256=release.digest(owner)))
    result = subprocess.run(request(args, tr, "check", plan), input=password + "\n", text=True,
                            capture_output=True, cwd=args.work_dir, timeout=60)
    if result.returncode:
        # A mismatch is always fatal. Give the owner the relevant action
        # separately from qbootctl's diagnostic output on the terminal.
        for part in plan["stock"]:
            label = f"{part}_{phone['slot']}"
            if f"Android {label} does not match the selected image." in result.stderr:
                print(result.stderr.strip(), file=sys.stderr)
                raise StockMismatch(tr(
                    f"The startup files on this phone ({label}) differ from the Google factory image. "
                    "Installation stopped before erasing any data. You can keep using the trial.",
                    f"这台手机的启动文件（{label}）与 Google 原厂系统不同。已停止安装，没有清除数据。你可以继续试用。"))
        raise SystemExit(tr("Read-only check failed. Verify the trial password, USB and stock system.",
                            "只读检查未通过。请核对试用密码、USB 连接和原厂系统。") + "\n" + result.stderr.strip())
    info = json.loads(result.stdout)
    if info.pop("serial") != phone["serial"] or info["slot"] != phone["slot"]:
        raise SystemExit(tr("The phone or slot changed since Fastboot. Start over with one device.",
                            "当前手机或启动槽与 Fastboot 记录不同，请只连接一台手机重新准备。"))
    # Pin the write to this exact verified boot, even if the cable is moved.
    plan["boot_id"] = info["boot_id"]
    return plan, info


def summary(info, tr):
    slot = info["slot"].upper()
    size = info["bytes"] / (1 << 30)
    battery = info["capacity"]
    return tr(f"Pixel 2  ·  MP1  ·  Slot {slot}  ·  {size:.1f} GiB  ·  Battery {battery}%\n"
              "This will erase Android apps, photos and all other user data on the phone. "
              "The other slot shares this storage. Restoring Android also erases data. "
              "Debian storage is unencrypted. Back up first and keep the complete factory ZIP.",
              f"Pixel 2  ·  MP1  ·  {slot} 槽  ·  {size:.1f} GiB  ·  电量 {battery}%\n"
              "安装会清除手机里的照片、应用和全部 Android 用户数据。两个启动槽共用这块存储。"
              "恢复 Android 也会清除数据。Debian 系统盘未加密。请先备份并保留完整原厂 ZIP。")


def challenge(info):
    return "ERASE " + info["boot_id"][:6].upper()


def apply(args, tr, password, plan, info, answer):
    if answer != challenge(info):
        raise SystemExit(tr("Confirmation did not match. Nothing was erased.", "确认内容不匹配，未清除数据。"))
    command = request(args, tr, "install", plan)
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          cwd=args.work_dir) as remote:
        remote.stdin.write((password + "\n").encode())
        remote.stdin.flush()
        if not select.select([remote.stdout], [], [], 60)[0] or remote.stdout.readline() != b"READY\n":
            remote.stdin.close()
            raise NotStarted(tr("The phone did not accept the install. Run the check again.",
                                "手机未接受安装请求，请重新检查。"))
        for path in (args.release_dir / release.INSTALLED_BOOT, args.work_dir / release.OVERLAY):
            with path.open("rb") as src:
                shutil.copyfileobj(src, remote.stdin, length=1024 * 1024)
        remote.stdin.close()
        if remote.stdout.readline() != b"STARTED\n" or remote.wait():
            raise SystemExit(tr("No start confirmation. Keep power connected and use install --status.",
                                "未收到启动确认。请保持供电，用 install --status 查看状态。"))


def follow(args, tr, notify):
    command = ssh(args, tr, STATUS)
    phase = None
    with subprocess.Popen(command, cwd=args.work_dir, stdout=subprocess.PIPE, text=True) as remote:
        for line in remote.stdout:
            phase = line.strip()
            if phase != "done":
                notify(tr(*PHASES[phase]))
        code = remote.wait()
    if code == 3:
        raise NotStarted(tr("This boot has no install record. Check the phone before trying again.",
                            "本次开机没有安装记录。请先核对手机状态，再决定是否重新检查。"))
    if code == 255:
        raise SystemExit(tr("USB connection lost. Do not restart. Reconnect and run install --status.",
                            "USB 连接已中断。请勿重启，重新连接后使用 install --status 查看。"))
    if code or phase != "done":
        raise SystemExit(tr("Installation has not been verified. Keep the phone powered. See the recovery guide.",
                            "安装尚未确认成功。请保持手机供电，查看随包说明中的恢复步骤。"))
    notify(tr(*PHASES["done"]))


def command(args, tr, hidden_input):
    if args.status:
        return follow(args, tr, lambda line: print(line, flush=True))
    if not args.factory_zip or not sys.stdin.isatty():
        raise SystemExit(tr("Use a terminal and select the original --factory-zip.",
                            "请在终端中运行，并用 --factory-zip 指定完整原厂包。"))
    print(tr("Checking only. No phone data will change during the check.", "先进行只读检查，检查期间不会修改手机数据。"))
    password = hidden_input(tr("Trial login password  ", "试用系统登录密码  "))
    plan, info = plan_install(args, tr, password)
    print(summary(info, tr))
    if not args.apply:
        print(tr("Check passed. No writes performed.", "检查通过，手机存储未改动。"))
        return
    phrase = challenge(info)
    answer = input(tr(f"After backing up, type {phrase} to erase and install. Enter cancels.  ",
                      f"已备份后，输入 {phrase} 清除数据并安装。直接回车取消。  "))
    apply(args, tr, password, plan, info, answer)
    follow(args, tr, lambda line: print(line, flush=True))
