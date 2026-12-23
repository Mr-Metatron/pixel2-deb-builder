# SPDX-License-Identifier: GPL-3.0-only
"""Save one item from an already verified ES RAM session."""
import json
import os
from pathlib import Path, PurePosixPath
import re
import shlex
import subprocess
import tarfile
import tempfile
import uuid

PHONE = "user@169.254.77.2"

VERIFY_SESSION = r"""
if [ "$(cat /run/walleye-livecd)" != 1 ] || [ "$(cat /etc/walleye/ram-trial-id)" != "$1" ]; then
    echo 'Wrong LiveCD session. 试用会话不匹配。' >&2
    exit 1
fi
shift
"""

# Keep the SSH channel open during SCP. Closing its input also releases the
# private RAM directory if the transfer fails. Only positional parameters vary.
STAGE = r"""
set -eu
umask 077
dir=$(mktemp -d /tmp/walleye-save.XXXXXXXXXX)
trap 'rm -f -- "$dir/item"; rmdir -- "$dir"' EXIT
trap 'exit 1' HUP INT TERM
local_docker() { docker --host unix:///run/docker.sock "$@"; }
case "$1" in
    file)
        source=$HOME/$2
        if [ ! -f "$source" ] || [ "$(realpath -e -- "$source")" != "$source" ]; then
            echo 'Choose a regular file without links. 请选择不经过链接的普通文件。' >&2
            exit 1
        fi
        cp -- "$source" "$dir/item"
        ;;
    image)
        local_docker image save --output "$dir/item" -- "$2"
        ;;
    volume)
        mount=/var/lib/docker/volumes/$2/_data
        path=$(local_docker volume inspect --format \
            '{{if and (eq .Driver "local") (not .Options)}}{{.Mountpoint}}{{end}}' -- "$2")
        if [ "$path" != "$mount" ]; then
            echo 'Choose a plain local volume. 请使用未设置挂载选项的本地卷。' >&2
            exit 1
        fi
        active=$(local_docker ps --quiet --filter "volume=$2")
        if [ -n "$active" ]; then
            echo 'Stop all containers using the volume. 请先停止使用该卷的所有容器。' >&2
            exit 1
        fi
        tool=$(local_docker image inspect --format '{{if not .Config.Volumes}}{{.ID}}{{end}}' -- "$3")
        if [ -z "$tool" ]; then
            echo 'Choose a tar image without VOLUME. 请使用未声明 VOLUME 的工具镜像。' >&2
            exit 1
        fi
        # A bind mount fails if the source disappears. A volume mount could recreate it.
        local_docker run --rm --pull=never --network=none --read-only \
            --mount "type=bind,src=$mount,dst=/data,readonly,bind-recursive=disabled" \
            --entrypoint tar "$tool" -cf - -C /data . > "$dir/item"
        ;;
esac
stat -c '%s %n' "$dir/item"
read -r reply
[ "$reply" = "done" ]
"""


def add_parser(actions):
    cmd = actions.add_parser("save", help="Copy one item before restarting · 重启前保存一项数据",
                             description="Stop writes until the copy finishes. 保存完成前请暂停写入。")
    cmd.add_argument("--work-dir", type=Path, default=Path("session"), help="Private session · 私有试用目录")
    cmd.add_argument("--identity", type=Path, help="Private key matching --authorized-key · 自备 SSH 私钥")
    cmd.add_argument("--output", type=Path, required=True, help="New file on this computer · 本机新文件路径")
    source = cmd.add_mutually_exclusive_group(required=True)
    source.add_argument("--file", help="Regular file relative to the phone user's home · 手机主目录内的普通文件")
    source.add_argument("--image", metavar="NAME:TAG",
                        help="Local image only, excludes container changes and volumes · 仅镜像，不含容器改动与卷")
    source.add_argument("--volume", help="Unused local volume · 已停止使用的普通本地卷")
    cmd.add_argument("--tar-image", metavar="NAME:TAG",
                     help="Trusted local image with tar, required for --volume · 保存卷时指定本地可信 tar 镜像")
    return cmd


def selection(args, tr):
    if (args.volume is not None) != (args.tar_image is not None):
        raise ValueError(tr("Use --volume and --tar-image together.", "请同时指定 --volume 和 --tar-image。"))
    for image in (args.image, args.tar_image):
        if image is not None and not re.fullmatch(r"[a-z0-9][a-z0-9./_:-]*:\w[\w.-]*", image, re.ASCII):
            raise ValueError(tr("Specify one local image as NAME:TAG.", "请用 名称:标签 指定一个本地镜像。"))
    if args.file is not None:
        path = PurePosixPath(args.file)
        if (not path.parts or path.is_absolute() or str(path) != args.file or not args.file.isprintable()
                or any(part.startswith(".") for part in path.parts)):
            raise ValueError(tr("Choose a non-hidden file relative to the phone user's home.",
                                "请使用手机主目录下非隐藏文件的相对路径。"))
        return "file", args.file
    if args.volume is not None:
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", args.volume):
            raise ValueError(tr("Specify one local volume name.", "请指定一个本地卷名。"))
        return "volume", args.volume, args.tar_image
    return "image", args.image


def session(args, tr):
    """Return the trial ID and OpenSSH options for commands run in the session directory."""
    work = args.work_dir
    trial = json.loads((work / "session.json").read_text(encoding="ascii"))["trial_id"]
    if not isinstance(trial, str) or str(uuid.UUID(trial)) != trial:
        raise ValueError(tr("Invalid trial ID.", "试用标识无效。"))
    hosts = work / "known_hosts"
    if hosts.is_symlink() or not hosts.is_file() or not hosts.stat().st_size:
        raise ValueError(tr("Verify the phone's host key in this session first.",
                            "请先核对手机的 SSH 主机指纹，保存到本次试用目录。"))
    key = args.identity or work / "es-key"
    if not key.is_file():
        raise ValueError(tr("Supply the matching private key with --identity.", "请用 --identity 指定对应私钥。"))
    return trial, ["-F", "/dev/null", "-i", str(key.absolute()), "-o", "IdentitiesOnly=yes",
                   "-o", "PreferredAuthentications=publickey", "-o", "StrictHostKeyChecking=yes",
                   "-o", "UpdateHostKeys=no", "-o", "GlobalKnownHostsFile=/dev/null",
                   "-o", "UserKnownHostsFile=known_hosts", "-o", "ConnectTimeout=10",
                   "-o", "ServerAliveInterval=15"]


def download(args, item, local, tr):
    trial, options = session(args, tr)
    command = shlex.join(["sh", "-c", VERIFY_SESSION + STAGE, "save", trial, *item])
    with tempfile.TemporaryDirectory(dir="/tmp") as control:
        options += ["-o", f"ControlPath={control}/socket"]
        with subprocess.Popen(["ssh", "-M", "-T", *options, PHONE, command], cwd=args.work_dir,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as ssh:
            ready = re.fullmatch(r"(\d+) (/tmp/walleye-save\.[A-Za-z0-9]{10}/item)\n", ssh.stdout.readline())
            if not ready:
                raise SystemExit(tr("Could not prepare the selected item.", "手机未能准备所选内容。"))
            size, remote = ready.groups()
            # Use this same connection only. A lost master must not start another login.
            subprocess.run(["scp", *options, "-o", "ProxyCommand=false", f"{PHONE}:{remote}", local],
                           cwd=args.work_dir, check=True)
            ssh.communicate("done\n")
            if ssh.returncode:
                raise SystemExit(tr("The phone did not finish cleanup.", "手机未能完成临时文件清理。"))
    return int(size)


def check_archive(path, image, tr):
    with tarfile.open(path, "r:") as archive:
        members = archive.getmembers()
        for member in members:
            name = PurePosixPath(member.name)
            if name.is_absolute() or ".." in name.parts or not (member.isfile() or member.isdir()):
                raise ValueError(tr("Unsafe archive path or link.", "归档包含不安全的路径或链接。"))
        # tarfile accepts an early EOF, even when the two end blocks are missing.
        archive.fileobj.seek(archive.offset)
        trailer = archive.fileobj.read()
        if not members or len(trailer) < 1024 or len(trailer) % tarfile.BLOCKSIZE or trailer.strip(b"\0"):
            raise ValueError(tr("Empty or incomplete archive.", "归档为空或不完整。"))
        if image:
            files = {member.name for member in members if member.isfile() and member.size}
            if "manifest.json" not in files:
                raise ValueError(tr("Missing image manifest.", "缺少镜像清单。"))
            manifest, = json.load(archive.extractfile("manifest.json"))
            tag = image.removeprefix("docker.io/").removeprefix("library/")
            layers = manifest["Layers"]
            if (manifest["RepoTags"] != [tag] or not isinstance(layers, list) or not layers
                    or manifest["Config"] not in files or not files.issuperset(layers)):
                raise ValueError(tr("Wrong or incomplete image.", "镜像不匹配或不完整。"))
            config = json.load(archive.extractfile(manifest["Config"]))
            if len(config["rootfs"]["diff_ids"]) != len(layers):
                raise ValueError(tr("Image layer count mismatch.", "镜像层数与配置不一致。"))
            for name in layers:
                with tarfile.open(fileobj=archive.extractfile(name)) as layer:
                    layer.getmembers()


def publish(local, size, args, tr):
    if local.is_symlink() or not local.is_file() or local.stat().st_size != size:
        raise ValueError(tr("Incomplete transfer.", "传输不完整。"))
    if args.file is None:
        check_archive(local, args.image, tr)
    local.chmod(0o600)
    # An existing destination wins, even if created during the download.
    os.link(local, args.output)


def save(args, tr):
    item = selection(args, tr)
    output = args.output
    if output.exists() or output.is_symlink() or not output.parent.is_dir():
        raise ValueError(tr("Choose a new file in an existing directory.", "请在已有目录内指定一个新文件名。"))
    print(tr("Keep writes stopped until the copy finishes…", "保存完成前请暂停写入…"), flush=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as folder:
        local = Path(folder).absolute() / "item"
        size = download(args, item, local, tr)
        publish(local, size, args, tr)
    print(tr(f"Saved {output} ({size} bytes).", f"已保存到 {output}（{size} 字节）。"))
