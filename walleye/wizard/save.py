# SPDX-License-Identifier: GPL-3.0-only
"""Save one item from an already verified ES RAM session."""
import json
import os
from pathlib import Path, PurePosixPath
import re
import shlex
import shutil
import subprocess
import tarfile
import tempfile

from .connection import PHONE, VERIFY_SESSION, add_options, printable_path, session

# Keep the SSH channel open during SCP. Closing its input also releases the
# private RAM directory if the transfer fails. Only positional parameters vary.
STAGE = r"""
set -eu
umask 077
if [ "$1" = file ]; then
    # /tmp is a separate tmpfs. Keep the link on the user's filesystem.
    cd "$HOME"
    dir=$(mktemp -d .walleye-save.XXXXXXXXXX)
else
    dir=$(mktemp -d /tmp/walleye-save.XXXXXXXXXX)
fi
trap 'rm -f -- "$dir/item"; rmdir -- "$dir"' EXIT
trap 'exit 1' HUP INT TERM
if [ "$1" != file ]; then
    free=$(df -B1 --output=avail "$dir" | tail -1)
    memory=$(awk '$1 == "MemAvailable:" {print $2}' /proc/meminfo)
    test "$free" -gt 0
    test "$memory" -gt 0
    # Both the archive and active workloads need RAM while SSH is copying.
    limit=$((memory * 1024 / 2))
    if [ "$free" -lt "$limit" ]; then limit=$free; fi
    printf 'Archive limit / 归档上限 %s MiB\n' "$((limit / 1048576))" >&2
fi
check_size() {
    if [ "$1" -gt "$limit" ]; then
        mib=$((($1 + 1048575) / 1048576))
        printf 'At least %s MiB required. 归档至少需要 %s MiB，请先分批保存。\n' \
            "$mib" "$mib" >&2
        exit 1
    fi
}
local_docker() { prlimit --fsize="$limit" -- docker --host unix:///run/docker.sock "$@"; }
case "$1" in
    file)
        source=$HOME/$2
        if [ ! -f "$source" ] || [ "$(realpath -e -- "$source")" != "$source" ]; then
            echo 'Choose a regular file without links. 请选择不经过链接的普通文件。' >&2
            exit 1
        fi
        ln -- "$source" "$dir/item"
        ;;
    dir)
        source=$HOME/$2
        if [ ! -d "$source" ] || [ "$(realpath -e -- "$source")" != "$source" ]; then
            echo 'Choose a folder without links. 请选择不经过链接的目录。' >&2
            exit 1
        fi
        invalid=$(find "$source" -mindepth 1 \( -name '.*' -o \( ! -type f ! -type d \) \) -printf x -quit)
        if [ -n "$invalid" ]; then
            echo 'Folder contains hidden items, links or special files. 目录包含隐藏内容、链接或特殊文件。' >&2
            exit 1
        fi
        usage=$(du --apparent-size --count-links --block-size=1 --summarize -- "$source")
        check_size "${usage%%[[:space:]]*}"
        prlimit --fsize="$limit" -- tar --hard-dereference -cf "$dir/item" -C "$source" .
        ;;
    image)
        df -h --output=avail,target /tmp /var/lib/docker >&2
        bytes=$(local_docker image inspect --format '{{.Size}}' -- "$2")
        check_size "$bytes"
        local_docker image save -- "$2" > "$dir/item"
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
            echo 'Volume in use. Check before stopping containers. With --rm, stopping can delete anonymous volumes. Back up in the app first.' >&2
            echo '卷正在使用。先别停容器。带 --rm 的容器退出时可能删除匿名卷，请先用应用自身的备份功能导出。' >&2
            exit 1
        fi
        tool=$(local_docker image inspect --format '{{if not .Config.Volumes}}{{.ID}}{{end}}' -- "$3")
        if [ -z "$tool" ]; then
            echo 'Choose a tar image without VOLUME. 请使用未声明 VOLUME 的工具镜像。' >&2
            exit 1
        fi
        # A bind mount fails if the source disappears. A volume mount could recreate it.
        # A trusted tar image may default to an unrelated application user.
        local_docker run --rm --pull=never --network=none --read-only --user 0:0 \
            --cap-drop=ALL --cap-add=DAC_OVERRIDE \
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
    add_options(cmd)
    cmd.add_argument("--output", type=Path, required=True, help="New file on this computer · 本机新文件路径")
    source = cmd.add_mutually_exclusive_group(required=True)
    source.add_argument("--file", help="Regular file relative to the phone user's home · 手机主目录内的普通文件")
    source.add_argument("--dir", help="Archive a folder under the phone user's home as tar · 将手机主目录中的文件夹保存为 tar")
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
    if args.file is not None or args.dir is not None:
        kind, name = ("file", args.file) if args.file is not None else ("dir", args.dir)
        path = PurePosixPath(name)
        if (not path.parts or path.is_absolute() or str(path) != name or not printable_path(name)
                or any(part.startswith(".") for part in path.parts)):
            raise ValueError(tr("Choose a non-hidden path relative to the phone user's home.",
                                "请使用手机主目录下非隐藏文件或目录的相对路径。"))
        return kind, name
    if args.volume is not None:
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", args.volume):
            raise ValueError(tr("Specify one local volume name.", "请指定一个本地卷名。"))
        return "volume", args.volume, args.tar_image
    return "image", args.image


def download(args, item, local, tr):
    trial, options = session(args, tr)
    command = shlex.join(["sh", "-c", VERIFY_SESSION + STAGE, "save", trial, *item])
    with tempfile.TemporaryDirectory(dir="/tmp") as control:
        options += ["-o", f"ControlPath={control}/socket"]
        with subprocess.Popen(["ssh", "-M", "-T", *options, PHONE, command], cwd=args.work_dir,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as ssh:
            base = r"\.walleye-save" if args.file is not None else "/tmp/walleye-save"
            ready = re.fullmatch(r"(\d+) (" + base + r"\.[A-Za-z0-9]{10}/item)\n", ssh.stdout.readline())
            if not ready:
                raise SystemExit(tr("Could not prepare the selected item.", "手机未能准备所选内容。"))
            size, remote = ready.groups()
            if int(size) > shutil.disk_usage(local.parent).free:
                raise SystemExit(tr("Not enough space on the computer. Free space and retry before restarting.",
                                    "电脑空间不足。请先腾出空间再保存，保持手机运行。"))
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
        raise SystemExit(tr("Choose a new file in an existing directory.", "请在已有目录内指定一个新文件名。"))
    print(tr("Keep writes stopped until the copy finishes…", "保存完成前请暂停写入…"), flush=True)
    if args.image:
        print(tr("Docker needs space in its RAM disk for image layers and in /tmp for the archive.",
                 "Docker 内存盘需容纳镜像层，手机的 /tmp 还需容纳完整归档。"), flush=True)
    if args.volume or args.dir:
        print(tr("This file archive excludes extended attributes and access control lists.",
                 "本次只保存文件，归档不含扩展属性和访问控制列表。"), flush=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as folder:
        local = Path(folder).absolute() / "item"
        size = download(args, item, local, tr)
        publish(local, size, args, tr)
    print(tr(f"Saved {output} ({size} bytes).", f"已保存到 {output}（{size} 字节）。"))
