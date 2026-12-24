# SPDX-License-Identifier: GPL-3.0-only
"""Prepare, start and use a walleye ES RAM session."""
import argparse
from functools import partial
from getpass import GetPassWarning, getpass
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tarfile
import tempfile
import warnings

from . import android, connection, release, save

KIT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(KIT / "public-provisioning"), str(KIT / "byof-firmware-extractor")]
from owner_overlay import password_hash, public_key, write_livecd_overlay
from walleye_firmware import required_tools, stage_firmware


def prepare_tools(args, tr):
    firmware = required_tools(args)
    packages = {"openssl": "openssl", "ssh-keygen": "openssh-client", **firmware}
    # Debian installs debugfs in /usr/sbin. Reading a local image needs no sudo.
    path = os.environ["PATH"]
    tools = {name: shutil.which(name, path=path + os.pathsep + "/usr/sbin" if name in firmware else path)
             for name in packages}
    missing = [name for name in packages if not tools[name]]
    if missing:
        commands = ", ".join(missing)
        install = "sudo apt install " + " ".join(packages[name] for name in missing)
        raise SystemExit(tr(f"Please install {commands} before preparing the trial. On Debian or Ubuntu run\n{install}",
                            f"请先安装缺少的工具（{'、'.join(missing)}）。在 Debian 或 Ubuntu 中运行以下命令\n{install}"))
    return tools


def hidden_input(prompt):
    with warnings.catch_warnings():
        # Stop before getpass can read from a terminal with echo enabled.
        warnings.simplefilter("error", GetPassWarning)
        return getpass(prompt)


def read_password(path, tr):
    if path and (not path.is_file() or path.is_symlink() or path.stat().st_mode & 0o077):
        raise SystemExit(tr("Check --password-file and run chmod 600 on the private file.",
                            "请检查 --password-file 指定的文件，并用 chmod 600 限制访问权限。"))

    print(tr("For login and unlock, use English letters, digits, spaces or ASCII punctuation. "
             "Tap #+= on the phone for symbols.",
             "登录和解锁时，屏幕键盘可以输入英文字母、数字、半角空格和半角符号。点按 #+= 切换到符号键盘。"),
          flush=True)
    # Both layers in wvkbd/login-keys.h are shared with the lock screen.
    while True:
        if path:
            password = path.read_text(encoding="utf-8", errors="surrogateescape").removesuffix("\n")
        else:
            password = hidden_input(tr("Set the phone login password  ", "设置手机登录密码  "))
        if not password or not password.isascii() or not password.isprintable():
            message = tr("Choose a nonempty, single-line password the on-screen keyboard can type.",
                         "请使用屏幕键盘能输入的字符设置密码。密码不能为空或包含换行。")
            if path:
                raise SystemExit(message)
            print(message, file=sys.stderr)
        elif path or password == hidden_input(tr("Repeat the password  ", "再次输入密码  ")):
            return password
        else:
            print(tr("Passwords differ. Set the password again.", "两次输入不一致，请重新设置密码。"),
                  file=sys.stderr)


def prepare(args, tr, *, password=None):
    work = args.work_dir
    if work.exists() or work.is_symlink():
        raise SystemExit(tr(f"{work} already exists. Pick a new folder, e.g. --work-dir session2, for every step.",
                            f"{work} 已存在。请在本次命令和后续步骤中指定新目录，例如 --work-dir session2。"))
    tools = prepare_tools(args, tr)
    if args.factory_zip and args.factory_zip.is_dir():
        raise SystemExit(tr("For an extracted Google factory image, use --factory-dir instead of --factory-zip.",
                            "选中的是已解压的原厂目录，请把 --factory-zip 改成 --factory-dir。"))
    if args.factory_zip and not args.factory_zip.is_file():
        raise SystemExit(tr(f"Cannot find the Google factory ZIP at {args.factory_zip.absolute()}. "
                            "Set --factory-zip to the path of the original download.",
                            f"找不到 Google 原厂包 {args.factory_zip.absolute()}。"
                            "请把原厂 ZIP 放到与 download 并列的位置，或把 --factory-zip 改为实际文件路径。"))
    if args.atheros_firmware and not args.atheros_firmware.is_file():
        raise SystemExit(tr(f"Cannot find the Wi-Fi firmware at {args.atheros_firmware.absolute()}.",
                            f"找不到 Wi-Fi 固件 {args.atheros_firmware.absolute()}。"))
    # Validate supplied credentials before unpacking. Prompt only once firmware is ready.
    key = public_key(args.authorized_key) if args.authorized_key else None
    if password is None and not args.password_file and not sys.stdin.isatty():
        raise SystemExit(tr("Use a terminal or supply --password-file.",
                            "请在终端中输入密码或指定 --password-file。"))
    hashed = password_hash(read_password(args.password_file, tr)) if args.password_file else None
    print(tr("Checking release files…", "正在核对发行文件…"), flush=True)
    revision, usb_mode, _ = release.verify(args.release_dir, timezone=args.timezone)
    work.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=work.parent) as folder:
        scratch = Path(folder)
        root = scratch / "root"
        result = scratch / "session"
        result.mkdir(mode=0o700)
        if result.stat().st_mode & 0o077:
            raise SystemExit(tr("Use --work-dir under your Linux home folder to keep SSH keys private.",
                                "这里无法限制 SSH 私钥的访问权限，请使用 Linux 主目录下的新目录，例如 --work-dir ~/pixel2-session。"))
        print(tr("Checking the owner's firmware…", "正在核对机主提供的固件…"), flush=True)
        stage_firmware(args, root, scratch, tools, tr)
        if hashed is None:
            hashed = password_hash(read_password(None, tr) if password is None else password)
        if key is None:
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "walleye-livecd",
                            "-f", result / "es-key"], check=True)
            key = public_key(result / "es-key.pub")
        trial_id = write_livecd_overlay(root, hashed, key, usb_mode, args.timezone)
        release.pack(root, result / release.OVERLAY)
        record = dict(release_sha256=revision, trial_id=trial_id, usb_mode=usb_mode)
        (result / "session.json").write_text(json.dumps(record, indent=2) + "\n", encoding="ascii")
        (result / "known_hosts").touch(mode=0o600)
        result.rename(work)

    print(tr(f"Ready for {usb_mode.upper()}. Keep {work} private.",
             f"已按 {usb_mode.upper()} 准备完成。请将 {work} 留在本机。"))
    if not args.authorized_key:
        print(tr(f"Your new SSH private key stays on this computer in {work / 'es-key'}.",
                 f"新建的 SSH 私钥保存在本机的 {work / 'es-key'}。"))
    print(tr("Check the device requirements in walleye/wizard/README.md before booting.",
             "启动前请先核对 walleye/wizard/README.md 中的机型和版本要求。"))
    print(tr("Charge before entering Fastboot. The desktop needs at least 30% charge and a battery at 0 to under 42 °C.",
             "进入 Fastboot 前请先充好电。桌面启动时，电量需至少 30%，电池温度需在 0 ℃ 至 42 ℃ 之间（不含 42 ℃）。"))


def transfer_check(args, tr):
    """Only send --dry-run is entirely local. start --check still checks Fastboot."""
    if args.action == "start":
        return partial(android.start, args.fastboot, args.release_dir / release.BOOT,
                       check_only=args.dry_run, tr=tr, work=args.work_dir)
    if args.dry_run:
        return None
    return partial(android.require_usb, tr=tr)


def send(args, tr, *, progress=None):
    starting = args.action == "start"
    if not (args.work_dir / "session.json").is_file() or not (args.work_dir / "known_hosts").is_file():
        raise SystemExit(tr("Run prepare first and use the same --work-dir.",
                            "请先运行 prepare，并用 --work-dir 选择同一目录。"))
    if not args.dry_run and (args.work_dir / "known_hosts").stat().st_size:
        raise SystemExit(tr("This directory is paired with another boot. Use a fresh --work-dir with prepare.",
                            "这个目录已经和一次启动配对。请用新的 --work-dir 重新运行 prepare。"))
    revision, usb_mode, digest = release.verify(args.release_dir, sending=True, android=starting)
    session = json.loads((args.work_dir / "session.json").read_text(encoding="ascii"))
    if session["release_sha256"] != revision or session["usb_mode"] != usb_mode:
        raise ValueError(tr("Prepare a new session with the selected release.",
                            "请用选定的发行包重新准备试用目录。"))
    overlay = args.work_dir / release.OVERLAY
    with tarfile.open(overlay, "r:") as archive:
        trial_id = archive.extractfile("etc/walleye/ram-trial-id").read().decode("ascii").strip()
        if trial_id != session["trial_id"]:
            raise ValueError(tr("The selected owner archive belongs to another session.",
                                "这个机主包属于另一次试用。"))
    command = ["--squashfs", str(args.release_dir / release.SQUASH), "--squashfs-sha256", digest,
               "--overlay-tar", str(overlay), "--wait-seconds", str(args.wait_seconds)]
    if args.dry_run:
        command.append("--dry-run")

    sender = runpy.run_path(str(KIT / "livecd/send-livecd-over-usb.py"))
    sender["main"](command, before_transfer=transfer_check(args, tr), tr=tr, progress=progress)
    if not args.dry_run:
        print(tr("System handed off. Wait for the login screen and sign in as user.",
                 "系统已交接。请等待登录界面出现，再以 user 身份登录。"))
        print(tr("Keep USB connected. On battery, the phone may shut down at 20% or if voltage drops too low.",
                 "请保持 USB 连接。只用电池供电时，电量降到 20% 或电压过低都可能触发关机。"))
        print(tr("Shutdown and restart clear trial data. Use connect --check and save to copy your work to the computer.",
                 "关机或重启会清除试用数据。请用 connect --check 核对身份，再用 save 把文件保存到电脑。"))


def main():
    parser = argparse.ArgumentParser(
        description="Pixel 2 ES · Try Debian from RAM or install on a spare phone. 内存试用或永久安装 Debian。")
    language = os.environ.get("LC_ALL") or os.environ.get("LANG", "")
    parser.add_argument("--lang", choices=["en", "zh"], default="zh" if language.startswith("zh") else "en")
    from . import installation
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("setup", help="Open the graphical setup assistant · 打开图形设置向导")
    installation.add_parser(actions, KIT)
    prepare_cmd = actions.add_parser("prepare", help="Prepare locally without a phone · 在电脑上准备，不连接手机")
    start_cmd = actions.add_parser("start", help="Check an unlocked Pixel 2 and boot from RAM · 检查手机并从内存启动")
    send_cmd = actions.add_parser("send", help="Send to the USB receiver · 发送到已启动的 USB 接收器")
    connect_cmd = actions.add_parser("connect", help="Verify the session and open SSH · 核对试用身份并登录手机终端")
    connection.add_options(connect_cmd)
    connect_cmd.add_argument("--check", action="store_true", help="Verify without opening a shell · 只核对身份")
    upload_cmd = actions.add_parser("upload", help="Copy a file to Home on the paired phone · 把文件传到已配对手机的主目录")
    connection.add_options(upload_cmd)
    upload_cmd.add_argument("file", type=Path, help="File on this computer · 电脑上的文件")
    save.add_parser(actions)
    for cmd in (prepare_cmd, start_cmd, send_cmd):
        cmd.add_argument("--release-dir", default=KIT.parent / "download", type=Path, help="Release files · 发行文件目录")
        cmd.add_argument("--work-dir", default=Path("session"), type=Path, help="Private session · 私有试用目录")
    sources = prepare_cmd.add_mutually_exclusive_group(required=True)
    sources.add_argument("--factory-zip", type=Path, help="Original walleye RP1A.201005.004.A1 ZIP · 原厂压缩包")
    sources.add_argument("--factory-dir", type=Path, help="Folder with the image ZIP and radio image · 原厂解压目录")
    sources.add_argument("--vendor-dir", type=Path, help="Extracted vendor root · 已解包的 vendor 根目录")
    sources.add_argument("--firmware-dir", type=Path, help="Complete ES firmware tree with usr/ · 已备齐的固件树")
    prepare_cmd.add_argument("--modem-dir", type=Path, help="Extracted modem root · 已解包的 modem 根目录")
    wifi = prepare_cmd.add_mutually_exclusive_group()
    wifi.add_argument("--atheros-firmware", type=Path, help="WCN3990 hw1.0 firmware-5.bin or firmware-5.bin.zst")
    wifi.add_argument("--fetch-wifi", action="store_true",
                      help="Fetch firmware-5.bin from linux-firmware · 从上游下载 Wi-Fi 固件")
    prepare_cmd.add_argument("--authorized-key", type=Path, help="Use an existing SSH public key · 使用已有 SSH 公钥")
    prepare_cmd.add_argument("--password-file", type=Path,
                             help="One line of printable ASCII, mode 600 · 单行可打印 ASCII 密码，文件权限 600")
    prepare_cmd.add_argument("--timezone", default="UTC", help="IANA time zone · 时区名称")
    start_cmd.add_argument("--fastboot", default="fastboot", help="Fastboot program · Fastboot 程序路径")
    start_cmd.add_argument("--check", action="store_true", dest="dry_run",
                           help="Read Fastboot variables without booting · 只读取手机状态，不启动")
    for cmd in (send_cmd, start_cmd):
        cmd.add_argument("--wait-seconds", type=int, default=170, help="USB wait time · 等待 USB 的秒数")
    send_cmd.add_argument("--dry-run", action="store_true", help="Check without connecting · 仅检查文件")
    args = parser.parse_args(["setup"] if len(sys.argv) == 1 else None)

    def tr(en, zh):
        return zh if args.lang == "zh" else en

    if args.action == "setup":
        from importlib.util import find_spec
        if not find_spec("gi"):
            raise SystemExit(tr("Install GTK with sudo apt install python3-gi gir1.2-gtk-3.0 and use /usr/bin/python3.",
                                "请运行 sudo apt install python3-gi gir1.2-gtk-3.0 安装图形组件，并用 /usr/bin/python3 打开向导。"))
        from .setup import launch
        return launch(args.lang)
    if args.action == "install":
        return installation.command(args, tr, hidden_input)
    if args.action == "connect":
        return connection.connect(args, tr)
    if args.action == "upload":
        return connection.upload(args, tr)
    if args.action == "save":
        return save.save(args, tr)
    if args.action == "prepare":
        if bool(args.modem_dir) != bool(args.vendor_dir):
            parser.error(tr("Use --modem-dir and --vendor-dir together.",
                            "请同时提供 --modem-dir 和 --vendor-dir。"))
        if args.firmware_dir and (args.atheros_firmware or args.fetch_wifi):
            parser.error(tr("The complete firmware tree already supplies firmware-5.bin.",
                            "完整固件树需自带 firmware-5.bin，无需再传入 --atheros-firmware。"))
        if not args.firmware_dir and not (args.atheros_firmware or args.fetch_wifi):
            parser.error(tr("Use --fetch-wifi or --atheros-firmware with factory or partition inputs.",
                            "使用原厂包或分区目录时，请指定 --fetch-wifi 或 --atheros-firmware。"))
        prepare(args, tr)
    else:
        send(args, tr)
