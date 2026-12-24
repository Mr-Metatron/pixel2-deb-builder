# SPDX-License-Identifier: GPL-3.0-only
"""Prepare an owner's local firmware for the Debian 13 Pixel 2 server."""
import base64
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import posixpath
import shlex
import shutil
import subprocess
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
WIFI_URL = ("https://kernel.googlesource.com/pub/scm/linux/kernel/git/firmware/linux-firmware/"
            "+/refs/tags/20250410/ath10k/WCN3990/hw1.0/firmware-5.bin?format=TEXT")
SPARSE_MAGIC = bytes.fromhex("3aff26ed")


def load_catalog():
    return json.loads((HERE / "walleye-files.json").read_text(encoding="utf-8"))


def run_reader(argv, description):
    p = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env={**os.environ, "LC_ALL": "C"})
    if p.returncode:
        raise SystemExit(f"{description}\n{p.stderr.decode(errors='replace').strip()}")
    return p.stdout


def directory_file(root, source, fat):
    path = root
    for part in PurePosixPath(source).parts:
        if fat:
            matches = [p for p in path.iterdir() if p.name.casefold() == part.casefold()]
            if len(matches) != 1:
                raise ValueError(f"Expected one modem file or directory at {source}")
            path = matches[0]
        else:
            path = path / part
    if not fat and path.is_symlink():
        link = os.readlink(path)
        if link.startswith("/vendor/"):
            path = root / link.removeprefix("/vendor/")
    if not path.resolve().is_relative_to(root.resolve()) or not path.is_file():
        raise ValueError(f"Missing or redirected input: {source}")
    return path.read_bytes()


def select_member(archive, names):
    matches = [i for i in archive.infolist() if not i.is_dir()
               and PurePosixPath(i.filename).name in names]
    if len(matches) != 1:
        raise ValueError(f"Expected exactly one archive member matching {', '.join(sorted(names))}")
    return matches[0]


def copy_member(archive, member, dest):
    # The output name is assigned by this tool, never by the ZIP member.
    if shutil.disk_usage(dest.parent).free < member.file_size:
        raise SystemExit("Not enough space for the factory images. Allow 1 GiB in the session folder.\n"
                         "原厂镜像解压空间不足，请在试用目录所在的磁盘上预留 1 GiB。")
    with archive.open(member) as source, dest.open("xb") as output:
        shutil.copyfileobj(source, output, 1 << 20)


def raw_image(image, tools):
    with image.open("rb") as f:
        sparse = f.read(4) == SPARSE_MAGIC
    if not sparse:
        return image
    raw = image.with_suffix(".raw")
    run_reader([tools["simg2img"], image, raw],
               "Cannot expand vendor.img. Check the file and available disk space.\n"
               "无法展开 vendor.img，请检查原厂文件和剩余空间。")
    image.unlink()
    return raw


def vendor_file(debugfs, image, source):
    # Some vendor dumps use a short ext4 symlink for a board-data alias.
    name = "/" + source
    seen = set()
    while name not in seen:
        seen.add(name)
        info = run_reader([debugfs, "-R", "stat " + name, image], "Cannot inspect " + source)
        if b"Type: regular" in info:
            return run_reader([debugfs, "-R", "cat " + name, image], "Cannot read " + source)
        links = [line.removeprefix("Fast link dest: ") for line in info.decode().splitlines()
                 if line.startswith("Fast link dest: ")]
        if not links:
            raise ValueError(f"Missing or unsupported vendor file: {source}")
        target, = shlex.split(links[0])
        if target.startswith("/vendor/"):
            target = target.removeprefix("/vendor")
        name = posixpath.normpath(posixpath.join(posixpath.dirname(name), target))
    raise ValueError(f"Vendor symlink loop at {source}")


def factory_inner_name(catalog):
    return "image-walleye-" + catalog["build"].lower() + ".zip"


def required_tools(args):
    """Select only tools needed for the owner's chosen inputs."""
    packages = {}
    if args.fetch_wifi:
        packages["curl"] = "curl"
    if args.atheros_firmware and args.atheros_firmware.suffix == ".zst":
        packages["zstd"] = "zstd"
    if not (args.factory_zip or args.factory_dir):
        return packages
    packages.update(debugfs="e2fsprogs", mtype="mtools")
    if args.factory_dir:
        inner = args.factory_dir / factory_inner_name(load_catalog())
        if inner.is_file():
            with ZipFile(inner) as images, images.open(select_member(images, {"vendor.img"})) as vendor:
                if vendor.read(4) != SPARSE_MAGIC:
                    return packages
    packages["simg2img"] = "android-sdk-libsparse-utils"
    return packages


@contextmanager
def factory_images(args, catalog, work):
    """Open the same Android 11 inputs from the original ZIP or its extracted folder."""
    inner_name = factory_inner_name(catalog)
    radio_name = "radio-walleye-g8998-00034-2006052136.img"
    if args.factory_dir:
        images = args.factory_dir / inner_name
        radio = args.factory_dir / radio_name
        if not images.is_file() or not radio.is_file():
            raise SystemExit(f"Select the folder containing {inner_name} and {radio_name}. "
                             "请选择包含这两个文件的原厂镜像目录。")
        yield images, radio
        return

    with args.factory_zip.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != catalog["factory_sha256"]:
            raise SystemExit(f"Check the Google ZIP for walleye {catalog['build']} and let the download finish.\n"
                             f"请确认选中了小屏 Pixel 2（walleye）的 {catalog['build']} 原厂 ZIP，且文件已下载完整。")
    radio = work / "radio.img"
    with ZipFile(args.factory_zip) as outer:
        copy_member(outer, select_member(outer, {radio_name}), radio)
        # The factory ZIP stores the inner image ZIP uncompressed. Only the
        # vendor image and radio need local files for the filesystem tools.
        with outer.open(select_member(outer, {inner_name})) as images:
            yield images, radio


def factory_reader(args, catalog, work, tools):
    vendor = work / "vendor.img"
    with factory_images(args, catalog, work) as (inner, radio), ZipFile(inner) as images:
        copy_member(images, select_member(images, {"vendor.img"}), vendor)
    vendor = raw_image(vendor, tools)
    with radio.open("rb") as f:
        if f.read(8) != b"BOOTLDR!":
            raise ValueError("Expected the walleye Android 11 factory radio image.")
    # This build places the modem FAT filesystem first, at byte 4096.
    fat_image = str(radio) + "@@4096"
    debugfs = tools["debugfs"]
    mtype = tools["mtype"]

    def read(partition, source):
        if partition == "vendor":
            return vendor_file(debugfs, vendor, source)
        return run_reader([mtype, "-i", fat_image, "::/" + source],
                          f"Cannot read {source} from the modem FAT image")
    return read


def stage_file(root, entry, data):
    if len(data) != entry["size"] or hashlib.sha256(data).hexdigest() != entry["sha256"]:
        raise SystemExit(f"Firmware does not match. 固件与清单不符，请检查来源和版本。 {entry['target']}")
    path = root / entry["target"]
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as stream:
        stream.write(data)
    path.chmod(0o444 if entry["target"].startswith("usr/share/pixel2/modem-mcfg/") else 0o644)


def stage_firmware(args, root, scratch, tools, tr):
    """Copy only catalog entries. Preserve the MCFG subtree used by tqftpserv."""
    catalog = load_catalog()
    if args.firmware_dir:
        for item in [*catalog["files"], catalog["atheros"]]:
            path = args.firmware_dir / item["target"]
            if not path.resolve(strict=True).is_relative_to(args.firmware_dir.resolve()):
                raise ValueError(f"Firmware points outside the selected tree. Check {item['target']}")
            stage_file(root, item, path.read_bytes())
        return

    if args.atheros_firmware:
        path = args.atheros_firmware
        if path.suffix == ".zst":
            wifi = run_reader([tools["zstd"], "-dc", "--", path],
                              tr("Cannot decompress the selected Wi-Fi firmware.",
                                 "无法解压所选 Wi-Fi 固件。"))
        else:
            wifi = path.read_bytes()
        stage_file(root, catalog["atheros"], wifi)

    if args.factory_zip or args.factory_dir:
        read = factory_reader(args, catalog, scratch, tools)
    else:
        partitions = {"vendor": args.vendor_dir, "modem": args.modem_dir}

        def read(partition, source):
            return directory_file(partitions[partition], source, partition == "modem")

    for item in catalog["files"]:
        stage_file(root, item, read(item["partition"], item["source"]))

    if args.fetch_wifi:
        print(tr("Downloading the WCN3990 Wi-Fi firmware…", "正在下载 WCN3990 的 Wi-Fi 固件…"), flush=True)
        encoded = run_reader([tools["curl"], "-q", "--fail", "--silent", "--show-error", "--location",
                              "--proto", "=https", "--max-time", "30", WIFI_URL],
                             tr("Wi-Fi download failed. Check your connection or replace --fetch-wifi with "
                                "--atheros-firmware /path/to/firmware-5.bin.",
                                "Wi-Fi 固件下载失败。请检查网络，或将 --fetch-wifi 换成 "
                                "--atheros-firmware 本地固件路径。"))
        stage_file(root, catalog["atheros"], base64.b64decode(encoded, validate=True))
