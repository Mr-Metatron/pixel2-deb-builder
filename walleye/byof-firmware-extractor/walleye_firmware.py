# SPDX-License-Identifier: GPL-3.0-only
"""Prepare an owner's local firmware for the Debian 13 Pixel 2 server."""
import base64
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import posixpath
import shlex
import shutil
import subprocess
from urllib.request import urlopen
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
WIFI_URL = ("https://kernel.googlesource.com/pub/scm/linux/kernel/git/firmware/linux-firmware/"
            "+/refs/tags/20250410/ath10k/WCN3990/hw1.0/firmware-5.bin?format=TEXT")
SPARSE_MAGIC = bytes.fromhex("3aff26ed")
FACTORY_TOOLS = (
    ("simg2img", "android-sdk-libsparse-utils"),
    ("debugfs", "e2fsprogs"),
    ("mtype", "mtools"),
)


def load_catalog():
    return json.loads((HERE / "walleye-files.json").read_text(encoding="utf-8"))


def find_tool(name):
    # Debian installs debugfs in /usr/sbin. Reading an image needs no sudo.
    search = os.pathsep.join(part for part in (os.environ.get("PATH", os.defpath), "/usr/sbin") if part)
    return shutil.which(name, path=search)


def format_missing_tools(missing, tr=None, *, unpacked_hint=False):
    if tr is None:
        tr = lambda en, zh: f"{en}\n{zh}"
    commands_en = ", ".join(name for name, _ in missing)
    commands_zh = "、".join(name for name, _ in missing)
    packages = " ".join(dict.fromkeys(package for _, package in missing))
    noun = "command" if len(missing) == 1 else "commands"
    en = (f"Missing required host {noun}: {commands_en}.\n"
          f"On Debian or Ubuntu, run: sudo apt install {packages}")
    zh = (f"缺少所需的本机命令：{commands_zh}。\n"
          f"在 Debian 或 Ubuntu 上运行：sudo apt install {packages}")
    if unpacked_hint:
        en += ("\nIf you already have unpacked files, use --vendor-dir and --modem-dir, "
               "or --firmware-dir for a complete firmware tree, to skip the factory image tools.")
        zh += ("\n如果已经解包固件，可以改用 --vendor-dir 和 --modem-dir，或用 --firmware-dir "
               "提供完整固件目录，不需要安装原厂镜像提取工具。")
    return tr(en, zh)


def tool(name, package, *, tr=None):
    program = find_tool(name)
    if not program:
        raise SystemExit(format_missing_tools([(name, package)], tr, unpacked_hint=True))
    return program


def run_reader(argv, description):
    p = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env={**os.environ, "LC_ALL": "C"})
    if p.returncode:
        raise ValueError(f"{description}. {p.stderr.decode(errors='replace').strip()}")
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
    with archive.open(member) as source, dest.open("xb") as output:
        shutil.copyfileobj(source, output, 1 << 20)


def raw_image(image, *, simg2img=None, tr=None):
    with image.open("rb") as f:
        sparse = f.read(4) == SPARSE_MAGIC
    if not sparse:
        return image
    raw = image.with_suffix(".raw")
    program = simg2img or tool("simg2img", "android-sdk-libsparse-utils", tr=tr)
    run_reader([program, image, raw],
               "Cannot convert Android sparse image " + image.name)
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


def vendor_is_sparse(images_zip):
    with ZipFile(images_zip) as images, images.open(select_member(images, {"vendor.img"})) as stream:
        return stream.read(4) == SPARSE_MAGIC


def required_tools(args, catalog=None):
    """Return (command, Debian package) pairs needed for the chosen firmware input."""
    if not (args.factory_zip or args.factory_dir):
        return ()
    need_simg2img = True
    if args.factory_dir:
        catalog = catalog or load_catalog()
        images = args.factory_dir / factory_inner_name(catalog)
        if images.is_file():
            need_simg2img = vendor_is_sparse(images)
    return FACTORY_TOOLS if need_simg2img else FACTORY_TOOLS[1:]


def missing_tools(args, catalog=None):
    return [(name, package) for name, package in required_tools(args, catalog) if not find_tool(name)]


def resolve_tools(args, catalog=None, *, tr=None):
    resolved = {}
    missing = []
    for name, package in required_tools(args, catalog):
        program = find_tool(name)
        if program:
            resolved[name] = program
        else:
            missing.append((name, package))
    if missing:
        raise SystemExit(format_missing_tools(missing, tr, unpacked_hint=True))
    return resolved


def factory_images(args, catalog, work):
    """Open the same Android 11 inputs from the original ZIP or its extracted folder."""
    inner_name = factory_inner_name(catalog)
    radio_name = "radio-walleye-g8998-00034-2006052136.img"
    if args.factory_dir:
        images = args.factory_dir / inner_name
        radio = args.factory_dir / radio_name
        if not images.is_file() or not radio.is_file():
            raise ValueError(f"Select the folder containing {inner_name} and {radio_name}. "
                             "请选择包含这两个文件的原厂镜像目录。")
        return images, radio

    with args.factory_zip.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != catalog["factory_sha256"]:
            raise ValueError(f"Use the official walleye {catalog['build']} factory ZIP.")
    images = work / "images.zip"
    radio = work / "radio.img"
    with ZipFile(args.factory_zip) as outer:
        copy_member(outer, select_member(outer, {inner_name}), images)
        copy_member(outer, select_member(outer, {radio_name}), radio)
    return images, radio


def factory_reader(args, catalog, work, *, tools=None, tr=None):
    if tools is None:
        tools = resolve_tools(args, catalog, tr=tr)
    inner, radio = factory_images(args, catalog, work)
    vendor = work / "vendor.img"
    with ZipFile(inner) as images:
        copy_member(images, select_member(images, {"vendor.img"}), vendor)
    if args.factory_zip:
        inner.unlink()
    vendor = raw_image(vendor, simg2img=tools.get("simg2img"), tr=tr)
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
        raise ValueError(f"Firmware content differs from the ES catalog for {entry['target']}")
    path = root / entry["target"]
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as stream:
        stream.write(data)
    path.chmod(0o444 if entry["target"].startswith("usr/share/pixel2/modem-mcfg/") else 0o644)


def stage_firmware(args, root, scratch, *, tr=None):
    """Copy only catalog entries. Preserve the MCFG subtree used by tqftpserv."""
    catalog = load_catalog()
    if args.firmware_dir:
        for item in [*catalog["files"], catalog["atheros"]]:
            path = args.firmware_dir / item["target"]
            if not path.resolve(strict=True).is_relative_to(args.firmware_dir.resolve()):
                raise ValueError(f"Firmware points outside the selected tree. Check {item['target']}")
            stage_file(root, item, path.read_bytes())
        return

    tools = resolve_tools(args, catalog, tr=tr)
    if args.fetch_wifi:
        with urlopen(WIFI_URL, timeout=30) as response:
            wifi = base64.b64decode(response.read(), validate=True)
    else:
        wifi = args.atheros_firmware.read_bytes()
    stage_file(root, catalog["atheros"], wifi)
    if args.factory_zip or args.factory_dir:
        read = factory_reader(args, catalog, scratch, tools=tools, tr=tr)
    else:
        partitions = {"vendor": args.vendor_dir, "modem": args.modem_dir}

        def read(partition, source):
            return directory_file(partitions[partition], source, partition == "modem")

    for item in catalog["files"]:
        stage_file(root, item, read(item["partition"], item["source"]))
