# SPDX-License-Identifier: GPL-3.0-only
"""Verify the selected ES release and pack one private RAM session."""
import hashlib
import json
import tarfile

BOOT = "walleye-livecd-boot.img"
INSTALLED_BOOT = "walleye-installed-boot.img"
DTBO = "walleye-mainline-dtbo.img"
SQUASH = "walleye-debian13-console-base.squashfs"
OVERLAY = "owner-overlay.tar"
MANIFEST = "release-manifest.json"


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def manifest_data(directory, *, android=False, installing=False):
    """Check the release before asking the owner for settings."""
    manifest = directory / MANIFEST
    if not manifest.is_file() or not (directory / "SHA256SUMS.txt").is_file():
        raise SystemExit(f"Release files missing in {directory}. Keep download/ and walleye/ from the same ZIP together.\n"
                         "缺少发行文件。请完整解压同一份试用 ZIP，保持 download/ 与 walleye/ 并列。")
    data = json.loads(manifest.read_text(encoding="utf-8"))
    if (data["schema"] != 2 or data["board"] != "walleye" or data["architecture"] != "arm64"
            or data["usb_mode"] not in ("ncm", "rndis") or set(data["profiles"]) != {"console"}):
        raise ValueError("Select the full ES LiveCD release for walleye. 请选择小屏 Pixel 2 的完整 ES 发行包。")
    if android and data.get("android_trial") != "RP1A.201005.004.A1":
        raise SystemExit("This release lacks Android 11 trial support. 此发行包缺少原厂 Android 11 试用支持。")
    if data.get("livecd_protocol") != 3 or "timezones" not in data:
        raise SystemExit("Use the wizard and download folder from the same ZIP. 请使用同一份 ZIP 中的向导和 download 目录。")

    sums = (directory / "SHA256SUMS.txt").read_text(encoding="ascii").splitlines()
    revision = digest(manifest)
    if f"{revision}  {MANIFEST}" not in sums:
        raise ValueError("Release manifest checksum mismatch. 发行清单与校验文件不匹配。")
    if installing and data.get("installation") != "userdata-ext4-v1":
        raise SystemExit("This ZIP supports trials only. 请下载包含永久安装功能的完整 ZIP。")
    return data, sums, revision


def verify(directory, *, sending=False, android=False, timezone=None, installing=False):
    data, sums, revision = manifest_data(directory, android=android, installing=installing)
    if timezone is not None and timezone not in data["timezones"]:
        raise SystemExit(
            f"Time zone {timezone!r} is unavailable in this image. Use a city such as Asia/Shanghai "
            "or America/Los_Angeles, or omit --timezone for UTC.\n"
            f"手机系统不支持时区 {timezone!r}。中国大陆可用 --timezone Asia/Shanghai，"
            "省略 --timezone 则使用 UTC。")
    files = [BOOT, DTBO, SQUASH]
    if installing:
        files.append(INSTALLED_BOOT)
    for name in files:
        path = directory / name
        record = data["assets"][name]
        if (not path.is_file() or not record["bytes"] or path.stat().st_size != record["bytes"]
                or f"{record['sha256']}  {name}" not in sums):
            raise ValueError(f"Missing or mismatched release file. 文件缺失或与清单不一致。 {name}")
        # The sender checks the system image as it computes its wire digest.
        if not (sending and name == SQUASH) and digest(path) != record["sha256"]:
            raise ValueError(f"Release checksum mismatch. 校验失败。 {name}")
    return revision, data["usb_mode"], data["assets"][SQUASH]["sha256"]


def pack(root, archive_path):
    """Normalize permissions independently of the owner's host umask."""
    with tarfile.open(archive_path, "x", format=tarfile.GNU_FORMAT) as archive:
        archive_path.chmod(0o600)
        for path in sorted(root.rglob("*")):
            name = path.relative_to(root).as_posix()
            info = archive.gettarinfo(str(path), arcname=name)
            info.uid = info.gid = 0
            info.uname = info.gname = "root"
            if info.isdir():
                info.mode = 0o700 if name == "etc/walleye/enroll" else 0o755
            if info.isfile():
                with path.open("rb") as stream:
                    archive.addfile(info, stream)
            else:
                archive.addfile(info)
