# SPDX-License-Identifier: GPL-3.0-only
"""OpenSSH access to one owner-prepared RAM session over USB."""
import json
import os
from pathlib import Path
import shlex
import subprocess
import tempfile
from unicodedata import category
import uuid


PHONE = "user@169.254.77.2"

VERIFY_SESSION = r"""
if [ "$(cat /run/walleye-livecd)" != 1 ] || [ "$(cat /etc/walleye/ram-trial-id)" != "$1" ]; then
    echo 'Wrong LiveCD session. 试用会话不匹配。' >&2
    exit 1
fi
shift
"""

UPLOAD = r"""
set -eu
umask 077
cd "$HOME"
if [ -e "$1" ] || [ -L "$1" ]; then
    echo 'Name in use. Rename the local file first. 手机已有同名文件，请先给电脑上的文件改名。' >&2
    exit 1
fi
if [ "$2" -gt "$(df -B1 --output=avail . | tail -1)" ]; then
    echo 'Not enough space on the phone. 手机剩余空间不足。' >&2
    exit 1
fi
part=$(mktemp .walleye-upload.XXXXXXXXXX)
trap 'rm -f -- "$part"' EXIT
trap 'exit 1' HUP INT TERM
echo READY
cat > "$part"
test "$(stat -c %s "$part")" = "$2"
ln -T -- "$part" "$1"
"""


def add_options(cmd):
    cmd.add_argument("--work-dir", type=Path, default=Path("session"), help="Private session · 私有试用目录")
    cmd.add_argument("--identity", type=Path, help="Private key matching --authorized-key · 自备 SSH 私钥")


def printable_path(name):
    """Accept spacing characters such as ideographic space, but no terminal controls."""
    return all(ch.isprintable() or category(ch) == "Zs" for ch in name)


def session(args, tr, *, pending=None):
    """OpenSSH resolves the known_hosts path relative to the session directory."""
    work = args.work_dir
    if not (work / "session.json").is_file():
        raise SystemExit(tr("Select the directory from prepare with --work-dir.",
                            "请用 --work-dir 选择准备这次试用时的目录。"))
    trial = json.loads((work / "session.json").read_text(encoding="ascii"))["trial_id"]
    if not isinstance(trial, str) or str(uuid.UUID(trial)) != trial:
        raise ValueError(tr("Invalid trial ID.", "试用标识无效。"))
    hosts = work / "known_hosts"
    if hosts.is_symlink() or not hosts.is_file():
        raise SystemExit(tr("Select the original session directory with its own known_hosts file.",
                            "请选择这次试用的原始目录，其中应包含 known_hosts 文件。"))
    checking = "yes"
    if not hosts.stat().st_size:
        if pending is None:
            raise SystemExit(tr("Run connect --check to verify the phone's host key first.",
                                "请先运行 connect --check 核对手机的 SSH 主机指纹。"))
        if not pending.exists() or not pending.stat().st_size:
            print(tr("On the phone, open Control Center → Network → SSH fingerprint. "
                     "Only type yes if the entire SHA256 fingerprint matches.",
                     "请在手机上打开控制中心 → Network → SSH fingerprint。"
                     "核对完整的 SHA256 指纹，一致时才输入 yes。"), flush=True)
            checking = "ask"
        hosts = pending
    key = args.identity or work / "es-key"
    if not key.is_file():
        raise SystemExit(tr("Supply the matching private key with --identity.", "请用 --identity 指定对应私钥。"))
    return trial, ["-F", "/dev/null", "-i", str(key.absolute()), "-o", "IdentitiesOnly=yes",
                   "-o", "PreferredAuthentications=publickey", "-o", f"StrictHostKeyChecking={checking}",
                   "-o", "UpdateHostKeys=no", "-o", "GlobalKnownHostsFile=/dev/null",
                   "-o", f"UserKnownHostsFile={hosts.relative_to(work)}", "-o", "ConnectTimeout=10",
                   "-o", "ServerAliveInterval=15"]


def login(args, tr, *, shell=False, pending=None):
    trial, options = session(args, tr, pending=pending)
    script = VERIFY_SESSION + ('exec "$SHELL" -l' if shell else "exit 0")
    command = shlex.join(["sh", "-c", script, "connect", trial])
    result = subprocess.run(["ssh", "-t" if shell else "-T", *options, PHONE, command], cwd=args.work_dir)
    if result.returncode == 255:
        raise SystemExit(tr("Check USB and the session directory. After reboot, prepare a new directory. "
                            "Keep the previous host key record.",
                            "请检查 USB 和本次试用目录。重启后请用新目录重新准备试用，保留旧的主机密钥记录。"))
    if result.returncode:
        raise SystemExit(result.returncode)


def connect(args, tr):
    hosts = args.work_dir / "known_hosts"
    if hosts.is_file() and not hosts.stat().st_size:
        # OpenSSH stores a new key before authentication. Only pin it once
        # both the owner's authentication and the trial ID check have passed.
        with tempfile.TemporaryDirectory(dir=args.work_dir) as temporary:
            pending = args.work_dir / Path(temporary).name / "known_hosts"
            pending.touch(mode=0o600)
            login(args, tr, pending=pending)
            if not pending.stat().st_size:
                raise SystemExit(tr("Could not save the verified host key.", "未能保存已核对的主机密钥。"))
            pending.replace(hosts)
    elif args.check:
        login(args, tr)
    if args.check:
        print(tr("The phone and this trial match. Use upload or save to copy files.",
                 "手机与本次试用匹配。用 upload 传到手机，用 save 存回电脑。"))
    else:
        login(args, tr, shell=True)


def upload(args, tr):
    """Wait for the paired session to accept the name before sending any data."""
    source = args.file
    if not source.is_file() or source.is_symlink() or source.name.startswith(".") or not printable_path(source.name):
        raise SystemExit(tr("Choose a regular file with a visible name.", "请指定一个非隐藏的普通文件。"))
    trial, options = session(args, tr)
    with source.open("rb") as stream:
        size = os.fstat(stream.fileno()).st_size
        command = shlex.join(["sh", "-c", VERIFY_SESSION + UPLOAD, "upload", trial, source.name, str(size)])
        with subprocess.Popen(["ssh", "-T", *options, PHONE, command], cwd=args.work_dir,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE) as ssh:
            if ssh.stdout.readline() != b"READY\n":
                raise SystemExit(tr("The phone did not accept the file.", "手机未接收文件。"))
            # Let a closed SSH pipe fail the sender with a status code.
            sender = subprocess.run(["cat"], stdin=stream, stdout=ssh.stdin)
            ssh.communicate()
            if sender.returncode or ssh.returncode:
                raise SystemExit(tr("Upload failed. Check USB and available space on the phone.",
                                    "传输失败，请检查 USB 和手机剩余空间。"))
    print(tr(f"Copied {source.name} to Home on the phone ({size} bytes).",
             f"已传到手机主目录 Home，文件名为 {source.name}（{size} 字节）。"))
