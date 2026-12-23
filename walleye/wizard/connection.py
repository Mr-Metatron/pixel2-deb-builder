# SPDX-License-Identifier: GPL-3.0-only
"""OpenSSH access to one owner-prepared RAM session over USB."""
import json
from pathlib import Path
import shlex
import subprocess
import uuid


PHONE = "user@169.254.77.2"

VERIFY_SESSION = r"""
if [ "$(cat /run/walleye-livecd)" != 1 ] || [ "$(cat /etc/walleye/ram-trial-id)" != "$1" ]; then
    echo 'Wrong LiveCD session. 试用会话不匹配。' >&2
    exit 1
fi
shift
"""


def add_options(cmd):
    cmd.add_argument("--work-dir", type=Path, default=Path("session"), help="Private session · 私有试用目录")
    cmd.add_argument("--identity", type=Path, help="Private key matching --authorized-key · 自备 SSH 私钥")


def session(args, tr, *, enroll=False):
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
        if not enroll:
            raise SystemExit(tr("Run connect --check to verify the phone's host key first.",
                                "请先运行 connect --check 核对手机的 SSH 主机指纹。"))
        print(tr("On the phone, open Control Center → Network → SSH fingerprint. "
                 "Only type yes if the entire SHA256 fingerprint matches.",
                 "请在手机上打开控制中心 → Network → SSH fingerprint。"
                 "核对完整的 SHA256 指纹，一致时才输入 yes。"), flush=True)
        checking = "ask"
    key = args.identity or work / "es-key"
    if not key.is_file():
        raise SystemExit(tr("Supply the matching private key with --identity.", "请用 --identity 指定对应私钥。"))
    return trial, ["-F", "/dev/null", "-i", str(key.absolute()), "-o", "IdentitiesOnly=yes",
                   "-o", "PreferredAuthentications=publickey", "-o", f"StrictHostKeyChecking={checking}",
                   "-o", "UpdateHostKeys=no", "-o", "GlobalKnownHostsFile=/dev/null",
                   "-o", "UserKnownHostsFile=known_hosts", "-o", "ConnectTimeout=10",
                   "-o", "ServerAliveInterval=15"]


def connect(args, tr):
    trial, options = session(args, tr, enroll=True)
    script = VERIFY_SESSION + ("exit 0" if args.check else 'exec "$SHELL" -l')
    command = shlex.join(["sh", "-c", script, "connect", trial])
    result = subprocess.run(["ssh", "-T" if args.check else "-t", *options, PHONE, command], cwd=args.work_dir)
    if result.returncode == 255:
        raise SystemExit(tr("Check USB and the session directory. After reboot, prepare a new directory. "
                            "Keep the previous host key record.",
                            "请检查 USB 和本次试用目录。重启后请用新目录重新准备试用，保留旧的主机密钥记录。"))
    if args.check and result.returncode == 0:
        print(tr("The phone and this trial match. You can use save now.", "手机与本次试用匹配。现在可以用 save 保存文件。"))
    return result.returncode
