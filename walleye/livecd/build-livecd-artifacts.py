#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Build the walleye RAM boot, installed boot, identity DTBO and optional SquashFS."""
import argparse
from contextlib import ExitStack
import gzip
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
BOOT = "walleye-livecd-boot.img"
INSTALLED_BOOT = "walleye-installed-boot.img"
DTBO = "walleye-mainline-dtbo.img"
SQUASH = "walleye-livecd-rootfs.squashfs"
MANIFEST = "livecd-manifest.json"
MIB = 1 << 20
APPLETS = (
    "awk cat chmod chroot cp dd grep hexdump ip ln mkdir mktemp mount nc reboot rm rmdir "
    "sh sleep stat switch_root tar timeout tr"
).split()
INSTALLED_APPLETS = (
    "grep hexdump ip ln mkdir mount readlink sh sleep switch_root sync timeout tr umount"
).split()
# Keep the verifier independent of the unverified USB image. These paths come
# from the same pinned Debian user space that supplies the console.
MULTIARCH = "lib/aarch64-linux-gnu"
LIBC = {
    "lib/ld-linux-aarch64.so.1": f"usr/{MULTIARCH}/ld-linux-aarch64.so.1",
    f"{MULTIARCH}/libc.so.6": f"usr/{MULTIARCH}/libc.so.6",
}
BOOT_FILES = {
    **LIBC,
    "bin/sha256sum": "usr/bin/sha256sum",
    "bin/touch": "usr/bin/touch",
    **{f"{MULTIARCH}/{lib}": f"usr/{MULTIARCH}/{lib}"
       for lib in ("libcrypto.so.3", "libz.so.1", "libzstd.so.1")},
}
INSTALLED_BOOT_FILES = {
    **LIBC,
    "sbin/blkid": "usr/sbin/blkid",
    f"{MULTIARCH}/libblkid.so.1": f"usr/{MULTIARCH}/libblkid.so.1",
}
REVISIONS = (0, 1, 2, 3, 4, 0x80)
BOOTLOADER_RETURN = HERE.parent / "public-provisioning/return-bootloader.S"


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(MIB), b""):
            digest.update(block)
    return digest.hexdigest()


def require_file(path):
    if not path.is_file() or not path.stat().st_size:
        raise ValueError(f"Missing or empty file: {path}")


def prefix(path, size):
    with path.open("rb") as stream:
        return stream.read(size)


def check_arm64_binary(path):
    data = prefix(path, 20)
    if data[:6] != b"\x7fELF\x02\x01" or data[18:20] != struct.pack("<H", 183):
        raise ValueError(f"Expected a little-endian ARM64 ELF file: {path.name}")


def check_kernel(path):
    with gzip.open(path, "rb") as stream:
        if stream.read(64)[56:60] != b"ARM\x64":
            raise ValueError(f"Expected a gzip-compressed ARM64 Linux Image: {path.name}")


def check_dtb(path):
    if prefix(path, 8) != struct.pack(">II", 0xd00dfeed, path.stat().st_size):
        raise ValueError(f"Expected a standalone flattened device tree: {path.name}")


def mkboot_command(override):
    if override is None:
        return ["mkbootimg"]
    path = Path(override)
    if not path.is_file():
        found = shutil.which(override)
        if not found:
            raise ValueError(f"Missing --mkbootimg tool: {override}")
        path = Path(found)
    path = path.resolve()
    if path.suffix == ".py":
        return [sys.executable, "-B", str(path)]
    if not os.access(path, os.X_OK):
        raise ValueError(f"--mkbootimg must be executable: {path}")
    return [str(path)]


def validate(args):
    if bool(args.kernel_image) != bool(args.dtb):
        raise ValueError("Supply --kernel-image and --dtb together")
    if not 1 <= args.timeout <= 2147483647:
        raise ValueError("--timeout must be a positive 32-bit count of seconds")
    if args.stage2_timeout != 0 and not 60 <= args.stage2_timeout <= 86400:
        raise ValueError("--stage2-timeout must be 0 (disabled) or 60..86400 seconds")
    if not 1 <= args.max_squashfs_mib <= 1536:
        raise ValueError("--max-squashfs-mib must be between 1 and 1536")
    for path in (args.kernel_deb, args.kernel_image, args.dtb, args.busybox_deb,
                 args.busybox_bin, args.dtbo_dts, HERE / "livecd-init.sh",
                 HERE / "livecd-transfer.sh", HERE / "usb-gadget.sh", BOOTLOADER_RETURN):
        if path is not None:
            require_file(path)
    for package in (args.kernel_deb, args.busybox_deb):
        if package and prefix(package, 8) != b"!<arch>\n":
            raise ValueError(f"Expected a Debian package: {package.name}")
    if args.kernel_image:
        check_kernel(args.kernel_image)
        check_dtb(args.dtb)
    if args.busybox_bin:
        check_arm64_binary(args.busybox_bin)
    output = args.output_dir.resolve()
    if output.exists() and not output.is_dir():
        raise ValueError("--output-dir must be a directory")
    root = args.rootfs_dir or args.boot_root
    if not root.is_dir() or output.is_relative_to(root.resolve()):
        raise ValueError("Supply a Debian system directory separate from --output-dir")
    for path in BOOT_FILES.values():
        check_arm64_binary(root / path)
    if args.android11:
        require_file(HERE / "installed-init.sh")
        for path in INSTALLED_BOOT_FILES.values():
            check_arm64_binary(root / path)
    mkboot_command(args.mkbootimg)


def unique_file(paths, description):
    matches = [p for p in paths if p.is_file()]
    if len(matches) != 1:
        raise ValueError(f"Expected one {description} in package, found {len(matches)}")
    return matches[0]


def input_files(args, work):
    kernel, dtb, busybox = args.kernel_image, args.dtb, args.busybox_bin
    if args.kernel_deb:
        unpacked = work / "kernel"
        subprocess.run(["dpkg-deb", "-x", args.kernel_deb, unpacked], check=True)
        boot = unpacked / "boot"
        kernel = unique_file([boot / "Image.gz", *boot.glob("Image.gz-*"),
                              *boot.glob("vmlinuz-*")], "gzip kernel")
        dtb = unique_file(boot.rglob("*walleye*.dtb"), "walleye DTB")
    if args.busybox_deb:
        unpacked = work / "busybox-package"
        subprocess.run(["dpkg-deb", "-x", args.busybox_deb, unpacked], check=True)
        busybox = unique_file([unpacked / "usr/bin/busybox", unpacked / "bin/busybox"], "BusyBox executable")
    check_kernel(kernel)
    check_dtb(dtb)
    compatible = subprocess.check_output(["fdtget", "-t", "s", dtb, "/", "compatible"], text=True)
    if "google,walleye" not in compatible.split():
        raise ValueError("The base DTB does not declare google,walleye")
    check_arm64_binary(busybox)
    headers = subprocess.check_output(["readelf", "-lW", busybox], text=True,
                                      env={**os.environ, "LC_ALL": "C"})
    if any(line.lstrip().startswith("INTERP ") for line in headers.splitlines()):
        raise ValueError("Use a statically linked ARM64 BusyBox")
    return kernel, dtb, busybox


def build_ramdisk(work, busybox, debian, *, installed):
    root = work / ("installed-initramfs" if installed else "initramfs")
    for name in ("bin", "sbin", "lib", "dev", "proc", "sys", "run", "newroot"):
        (root / name).mkdir(parents=True, exist_ok=True)
    if not installed:
        for name in ("mnt/live-image", "mnt/live-ro", "mnt/live-rw"):
            (root / name).mkdir(parents=True)
        shutil.copyfile(HERE / "livecd-transfer.sh", root / "lib/livecd-transfer.sh")
    shutil.copyfile(busybox, root / "bin/busybox")
    applets = INSTALLED_APPLETS if installed else APPLETS
    for applet in applets:
        (root / "bin" / applet).symlink_to("busybox")
    binaries = INSTALLED_BOOT_FILES if installed else BOOT_FILES
    for name, source in binaries.items():
        target = root / name
        target.parent.mkdir(exist_ok=True)
        shutil.copyfile(debian / source, target)
    shutil.copyfile(HERE / ("installed-init.sh" if installed else "livecd-init.sh"), root / "init")
    shutil.copyfile(HERE / "usb-gadget.sh", root / "lib/usb-gadget.sh")
    obj = work / "return.o"
    subprocess.run(["aarch64-linux-gnu-as", BOOTLOADER_RETURN, "-o", obj], check=True)
    subprocess.run(["aarch64-linux-gnu-ld", "-s", "--build-id=none", obj, "-o",
                    root / "sbin/return-bootloader"], check=True)
    entries = sorted(root.rglob("*"))
    # Neither the runner's umask nor its clock belongs in the boot archive.
    for path in [root, *entries]:
        if not path.is_symlink():
            executable = (path.is_dir() or path.parent in (root / "bin", root / "sbin") or
                          path in (root / "init", root / "lib/ld-linux-aarch64.so.1"))
            path.chmod(0o755 if executable else 0o644)
        os.utime(path, times=(0, 0), follow_symlinks=False)
    names = [".", *(p.relative_to(root).as_posix() for p in entries)]
    archive = subprocess.check_output(["cpio", "--quiet", "--null", "-o", "-H", "newc",
                                       "--reproducible", "--owner=0:0"], cwd=root,
                                      input=("\0".join(names) + "\0").encode())
    dest = work / (root.name + ".cpio.gz")
    dest.write_bytes(gzip.compress(archive, mtime=0))
    return dest


def android11_dtb(work, base):
    """Give the stock ABL a home for its DTBO without changing the mainline devices."""
    symbols = work / "walleye-android11.dtbo"
    output = work / "walleye-android11.dtb"
    # Android's binding paths include the original leading zeroes and unit
    # addresses. They name overlay targets, not a second set of MMIO devices.
    subprocess.run(["dtc", "-@", "-Wno-unit_address_vs_reg", "-Wno-unit_address_format",
                    "-I", "dts", "-O", "dtb", "-o", symbols, HERE / "walleye-android11.dts"], check=True)
    subprocess.run(["fdtoverlay", "-i", base, "-o", output, symbols], check=True)
    for node in ("/android-bootloader", "/android-bootloader/ramoops"):
        status = subprocess.check_output(["fdtget", output, node, "status"], text=True)
        if status.strip() != "disabled":
            raise ValueError(f"Android overlay target {node} must stay disabled")
    labels = subprocess.check_output(["fdtget", "-p", output, "/__symbols__"], text=True)
    if len(labels.splitlines()) != 138:
        raise ValueError("Expected all 138 walleye Android 11 bindings")
    return output


def build_dtbo(work, dts, base, dest):
    payload = work / "identity.dtbo"
    subprocess.run(["dtc", "-@", "-I", "dts", "-O", "dtb", "-o", payload, dts], check=True)
    subprocess.run(["fdtoverlay", "-i", base, "-o", work / "effective.dtb", payload], check=True)
    blob = payload.read_bytes()
    # ABL indexes the stock walleye revisions in this order and uses one
    # common payload. The reference Android DT table has 2048-byte pages.
    offset = 32 + 32 * len(REVISIONS)
    logical_size = offset + len(blob)
    if logical_size > 4096:
        raise ValueError("Identity DTBO table exceeds one 4 KiB image")
    header = struct.pack(">8I", 0xd7b7ab1e, logical_size, 32, 32, len(REVISIONS), 32, 2048, 0)
    entries = b"".join(struct.pack(">8I", len(blob), offset, 0x1bc, rev, 0, 0, 0, 0)
                       for rev in REVISIONS)
    dest.write_bytes((header + entries + blob).ljust(4096, b"\0"))


def build_squashfs(root, dest, budget_mib):
    subprocess.run(["mksquashfs", root, dest, "-comp", "gzip", "-no-xattrs", "-noappend", "-no-progress",
                    "-one-file-system", "-exit-on-error", "-processors", "2"], check=True, stdout=sys.stderr)
    if dest.stat().st_size > budget_mib * MIB:
        raise ValueError(f"SquashFS is {dest.stat().st_size} bytes, exceeds {budget_mib} MiB RAM budget")


def artifact_names(with_root, android11):
    names = [BOOT, DTBO]
    if android11:
        names.append(INSTALLED_BOOT)
    if with_root:
        names.append(SQUASH)
    return [*names, MANIFEST]


def build_boot(args, work, combined, busybox, *, installed):
    output = work / (INSTALLED_BOOT if installed else BOOT)
    ramdisk = build_ramdisk(work, busybox, args.rootfs_dir or args.boot_root, installed=installed)
    cmdline = ("rdinit=/init console=tty0 panic=10 reboot=w systemd.mask=sleep.target "
               "drm_kms_helper.fbdev_emulation=0 msm.dpu_use_virtual_planes=1 "
               "ath10k_core.force_vht80=1 ath10k_core.ps_inactivity_ms=500 ")
    if installed:
        cmdline += "pixel2.boot_mode=production pm8916_wdt.arm_on_probe=1 watchdog.open_timeout=90"
    else:
        # Allow the USB transfer plus 90 seconds for the ES health service to take over.
        cmdline += (f"walleye.live_usb={args.usb_mode} walleye.live_timeout={args.timeout} "
                    f"pm8916_wdt.arm_on_probe=1 watchdog.open_timeout={args.timeout + 90}")
        if args.stage2_timeout:
            cmdline += f" walleye.live_stage2_timeout={args.stage2_timeout}"
    subprocess.run([*mkboot_command(args.mkbootimg), "--header_version", "0", "--base", "0",
                    "--pagesize", "4096", "--kernel_offset", "0x8000", "--ramdisk_offset",
                    "0x01000000", "--tags_offset", "0x100", "--kernel", combined, "--ramdisk",
                    ramdisk, "--cmdline", cmdline, "--output", output], check=True,
                   env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    if output.stat().st_size > 32 * MIB:
        raise ValueError(f"{output.name} exceeds the walleye 32 MiB limit")


def build(args):
    dest = args.output_dir.resolve()
    dest.mkdir(parents=True, exist_ok=True)
    names = artifact_names(args.rootfs_dir, args.android11)
    for name in artifact_names(True, True):
        if os.path.lexists(dest / name):
            raise FileExistsError(f"Choose a fresh output directory; found {name}")
    with tempfile.TemporaryDirectory(dir=dest) as temp:
        work = Path(temp)
        kernel, dtb, busybox = input_files(args, work)
        if args.android11:
            dtb = android11_dtb(work, dtb)
        combined = work / "Image.gz-dtb"
        # Reading through gzip to EOF verifies integrity and rejects an
        # already-appended DTB before creating the one-DTB boot payload.
        with gzip.open(kernel, "rb") as stream:
            while stream.read(MIB):
                pass
        with combined.open("wb") as output:
            for path in (kernel, dtb):
                with path.open("rb") as stream:
                    shutil.copyfileobj(stream, output)
        build_boot(args, work, combined, busybox, installed=False)
        build_dtbo(work, args.dtbo_dts, dtb, work / DTBO)
        manifest = dict(bootimg_sha256=sha256(work / BOOT), dtbo_sha256=sha256(work / DTBO),
                        squashfs_sha256=None, squashfs_bytes=0, usb_mode=args.usb_mode, compression="gzip",
                        stage2_timeout_seconds=args.stage2_timeout)
        if args.android11:
            build_boot(args, work, combined, busybox, installed=True)
            manifest["installed_bootimg_sha256"] = sha256(work / INSTALLED_BOOT)
        if args.rootfs_dir:
            build_squashfs(args.rootfs_dir, work / SQUASH, args.max_squashfs_mib)
            manifest.update(squashfs_sha256=sha256(work / SQUASH), squashfs_bytes=(work / SQUASH).stat().st_size)
        (work / MANIFEST).write_text(json.dumps(manifest, indent=2) + "\n", encoding="ascii")
        # Publish only complete files. Preserve existing files on collisions
        # and remove this run's links if publication fails partway.
        with ExitStack() as pending:
            for name in names:
                os.link(work / name, dest / name)
                pending.callback((dest / name).unlink)
            pending.pop_all()
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    kernel = parser.add_mutually_exclusive_group(required=True)
    kernel.add_argument("--kernel-deb", type=Path)
    kernel.add_argument("--kernel-image", type=Path)
    parser.add_argument("--dtb", type=Path)
    box = parser.add_mutually_exclusive_group(required=True)
    box.add_argument("--busybox-deb", type=Path)
    box.add_argument("--busybox-bin", type=Path)
    root = parser.add_mutually_exclusive_group(required=True)
    root.add_argument("--rootfs-dir", type=Path, help="Debian root for the boot image and SquashFS")
    root.add_argument("--boot-root", type=Path, help="Debian root for the boot image only")
    parser.add_argument("--max-squashfs-mib", type=int, default=1024)
    parser.add_argument("--dtbo-dts", type=Path, default=HERE / "walleye-mainline-overlay.dts")
    parser.add_argument("--android11", action="store_true",
                        help="include the Android 11 DTBO bindings and build a separate installed boot image")
    parser.add_argument("--usb-mode", choices=("rndis", "ncm"), default="rndis")
    parser.add_argument("--timeout", type=int, default=300)
    parser.add_argument("--stage2-timeout", type=int, default=0,
                        help="reboot after this many seconds in stage two (60..86400, default 0 disables)")
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--mkbootimg")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    try:
        validate(args)
        if args.dry_run:
            print(json.dumps(dict(dry_run=True, artifacts=artifact_names(args.rootfs_dir, args.android11),
                                  usb_mode=args.usb_mode, timeout=args.timeout, compression="gzip",
                                  stage2_timeout_seconds=args.stage2_timeout,
                                  max_squashfs_mib=args.max_squashfs_mib), indent=2))
        else:
            print(json.dumps(build(args), indent=2))
    except (ValueError, OSError, EOFError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"livecd build: {error}\n")


if __name__ == "__main__":
    main()
