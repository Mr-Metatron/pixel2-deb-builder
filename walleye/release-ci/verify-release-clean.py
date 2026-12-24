#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Audit an unbooted walleye root, or the exact binaries and sources in a release."""
import argparse
from collections import deque
import configparser
import fnmatch
import gzip
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import runpy
import shlex
import shutil
import subprocess
import tarfile
import tempfile
import zipfile
from urllib.parse import unquote
from zoneinfo import ZoneInfo

INPUTS = runpy.run_path(str(Path(__file__).with_name("release_inputs.py")))
PROFILES = ("console",)
ARCHIVED_PROFILES = ("core", "console")
TOOLS = "walleye-livecd-tools.tar.gz"
BOOT = "walleye-livecd-boot.img"
INSTALLED_BOOT = "walleye-installed-boot.img"
DTBO = "walleye-mainline-dtbo.img"
# The six entries point at the same identity-only overlay from the kit's DTS.
DTBO_SHA256 = "06bd84c5a42ea60036a86f755c775119a4de2b09870a44f5c2186e57ce08b417"
KERNEL = "pixel2-walleye-kernel"
REVISION = "6.18.64-1+esnext5.4"
BUILDER_SHA = "21f38d4954837970d46177765d96a445eb18e2da"
SOURCE_DOC = "usr/share/doc/walleye-release/source-manifest.json"
SUMS = "SHA256SUMS.txt"
MANIFEST = "release-manifest.json"
SQUASH = {p: f"walleye-debian13-{p}-base.squashfs" for p in ARCHIVED_PROFILES}
APP_PACKAGES = {"qbootctl", "diag-router", "tqftpserv", "swclock-offset", "wvkbd", KERNEL}
KERNEL_SOURCES = {"project/linux-6.18.64.tar.xz", "project/builder.tar.gz", "project/kernel.config",
                  "project/qcom-pmic-typec-smb2-4164801fa70216a8687cdfdc57026df740926a14.tar.gz"}
CORE_PACKAGES = {KERNEL, "docker.io", "docker-cli", "lxc", "openssh-server", "systemd-sysv", "busybox-static", "python3"}
UI_PACKAGES = {"sway", "waybar", "foot", "wvkbd", "greetd", "gir1.2-webkit-6.0"}
PRIVATE_STATE = (
    "etc/.resolv.conf.systemd-resolved.bak",
    "etc/walleye/enroll", "etc/walleye/bluetooth-address", "etc/walleye/ram-trial-id",
    "var/lib/walleye/identity-ready", "var/lib/systemd/random-seed", "var/lib/urandom/random-seed",
    "var/lib/systemd/credential.secret", "var/lib/NetworkManager/secret_key",
    "etc/pixel2-permanent", "etc/pixel2/proxy/controller-secret", "etc/pixel2/proxy/active-core",
    "usr/share/pixel2/modem-mcfg", "etc/sudoers.d/90-pixel2-user", "etc/walleye/identity-ready",
)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def rooted(root, name):
    """Resolve distro symlinks, including absolute ones, in the image's namespace."""
    parts = deque(PurePosixPath(name).parts)
    path = root
    links = 0
    while parts:
        part = parts.popleft()
        if part == "/":
            path = root
        elif part == "..":
            path = path.parent if path != root else root
        else:
            path = path / part
            if path.is_symlink():
                target = path.readlink()
                links += 1
                require(links <= 40, f"Symlink loop: {name}")
                path = path.parent
                parts.extendleft(reversed(target.parts))
    return path


def check_privacy(root):
    for rel in PRIVATE_STATE:
        path = root / rel
        require(not os.path.lexists(path), f"Personal state: /{rel}")
    for rel in ("etc/machine-id", "var/lib/dbus/machine-id"):
        path = rooted(root, rel)
        require(not path.exists() or (path.is_file() and path.stat().st_size == 0),
                f"Nonempty machine ID: /{rel}")
    for rel in ("usr/lib/firmware", "lib/firmware", "etc/ssl/private", "var/lib/bluetooth"):
        path = rooted(root, rel)
        if not path.exists():
            continue
        # Debian wireless-regdb installs country rules and detached signatures here.
        allowed = {base + suffix for base in ("regulatory.db", "regulatory.db.p7s")
                   for suffix in ("", "-debian", "-upstream")} if rel.endswith("/firmware") else set()
        require(path.is_dir() and all(item.name in allowed and rooted(root, item.relative_to(root)).is_file()
                                      for item in path.iterdir()), f"Unexpected file in /{rel}")
    shadow = rooted(root, "etc/shadow")
    require(shadow.is_file() and any(line.startswith("root:") for line in shadow.read_text().splitlines()),
            "Missing root password record in /etc/shadow")
    passwd = rooted(root, "etc/passwd")
    require(passwd.is_file() and re.search(r"^root:(?:x|[!*]+):0:", passwd.read_text(), re.M),
            "Missing or unsafe root password field in /etc/passwd")
    for rel in ("etc/shadow", "etc/shadow-", "etc/gshadow", "etc/gshadow-"):
        path = rooted(root, rel)
        if path.exists():
            for line in path.read_text().splitlines():
                fields = line.split(":")
                require(len(fields) >= 2 and (re.fullmatch(r"[!*]+", fields[1]) or
                        ("gshadow" in rel and fields[1] == "")), f"Unlocked or personalized password in /{rel}")
    nm_dirs = tuple(rooted(root, base + "/NetworkManager/system-connections")
                    for base in ("etc", "run", "usr/lib", "var/lib"))
    for path in root.rglob("*"):
        name = path.name.lower()
        rel = path.relative_to(root).as_posix()
        require(not (name.endswith((".mbn", ".mdt")) or name.startswith(("bdwlan", "crbtfw"))),
                f"Firmware payload: {rel}")
        require(not fnmatch.fnmatchcase(name, "ssh_host_*_key*") and name not in ("authorized_keys", "authorized_keys2")
                and not (path.parent.name == ".ssh" and (name.startswith(("id_", "known_hosts")))),
                f"SSH identity: {rel}")
        if rel.startswith(("etc/NetworkManager/", "etc/systemd/network/", "etc/bluetooth/")) and path.is_file():
            config = rooted(root, rel).read_bytes()
            require(not re.search(rb"(?im)^\s*[^#;\n=]+=[^\n]*(?:[0-9a-f]{2}[:-]){5}[0-9a-f]{2}\b", config),
                    f"Personal radio address: {rel}")
        if path.parent in nm_dirs or name.endswith(".nmconnection"):
            target = rooted(root, rel)
            if target.is_file():
                cfg = configparser.ConfigParser(interpolation=None, strict=False, delimiters=("=",))
                cfg.read_string(target.read_text())
                for section in cfg.sections():
                    for key, value in cfg.items(section):
                        secret = key in ("ssid", "psk", "password", "private-key-password") or key.startswith("wep-key")
                        require(not (secret and value.strip() and not key.endswith("-flags")),
                                f"NetworkManager secret in {rel}")


def kernel_files(root):
    modules = rooted(root, "usr/lib/modules")
    versions = list(modules.glob("*/modules.dep"))
    require(len(versions) == 1, "Expected a kernel module tree with modules.dep under /usr/lib/modules")
    release = versions[0].parent.name
    require(any(versions[0].parent.rglob("*.ko")), "Kernel modules are missing")
    image = root / ("boot/Image.gz-" + release)
    config = root / ("boot/config-" + release)
    dtbs = list(root.rglob("*.dtb"))
    require(image.is_file() and config.is_file() and len(dtbs) == 1 and dtbs[0].is_relative_to(root / "boot"),
            "Missing or unexpected kernel image, config or DTB")
    settings = set(config.read_text().splitlines())
    for setting in ('CONFIG_EXTRA_FIRMWARE=""', 'CONFIG_SQUASHFS_ZLIB=y', 'CONFIG_OVERLAY_FS=y'):
        require(setting in settings, "Kernel configuration requires " + setting)
    verify_dtb(dtbs[0])
    return image, dtbs[0]


def verify_dtb(path):
    text = subprocess.check_output(["dtc", "-q", "-q", "-I", "dtb", "-O", "dts", path], text=True)
    require(not re.search(r"^\s*(?:local-bd-address|local-mac-address|mac-address)\s*[=;]", text, re.M),
            "Embedded address in DTB " + path.name)
    compatible = subprocess.check_output(["fdtget", "-t", "s", path, "/", "compatible"], text=True)
    require("google,walleye" in compatible.split(), "Wrong board DTB")


def verify_recovery_units(root, *, usb_unit="pixel2-usb.service"):
    system = Path("etc/systemd/system")
    instance = "serial-getty@ttyGS0.service"
    template = "serial-getty@.service"
    vendor = rooted(root, "usr/lib/systemd/system/" + template)
    enabled = system / "getty.target.wants" / instance
    require((root / enabled).is_symlink() and vendor.is_file() and rooted(root, enabled) == vendor,
            "Missing enabled authenticated " + instance)
    dropin = rooted(root, system / (instance + ".d") / "95-walleye-serial.conf")
    require(dropin.is_file(), "Missing ttyGS0 serial login drop-in")
    config = configparser.ConfigParser(interpolation=None)
    config.read(dropin)
    require("walleye-first-boot.service" in config.get("Unit", "Wants", fallback="").split()
            and "walleye-first-boot.service" not in config.get("Unit", "Requires", fallback="").split()
            and {"walleye-first-boot.service", usb_unit} <=
            set(config.get("Unit", "After", fallback="").split())
            and config.get("Service", "ImportCredential", fallback=None) == "",
            "Wrong ttyGS0 enrollment ordering or credential policy")

    # Accept the stock Debian agetty invocation. Local login always goes
    # through login/PAM. A replaced program or alternate login arguments
    # would no longer establish that property.
    policy = vendor.read_text()
    bypass = re.compile(r"--autologin|agetty\.autologin|login\.noauth")
    require(not bypass.search(policy), "Unsafe serial getty unit")
    commands = re.findall(r"^\s*ExecStart\s*=([^\n]*)", policy, re.M)
    require(len(commands) == 1, "Expected one stock serial agetty command")
    argv = shlex.split(commands[0])
    options = {"-o", r"-- \\u", r"-p -- \\u", "--noreset", "--noclear", "--keep-baud",
               "115200,57600,38400,9600", "-", "$TERM", "${TERM}"}
    require(argv and argv[0].lstrip("-") in ("/sbin/agetty", "/usr/sbin/agetty")
            and set(argv[1:]) <= options, "Unsafe serial getty command")
    unit_paths = subprocess.check_output(["systemd-analyze", "unit-paths"], text=True).splitlines()
    for base in unit_paths:
        folder = rooted(root, base)
        for name in (instance, template):
            path = folder / name
            require(not os.path.lexists(path) or rooted(root, path.relative_to(root)) == vendor,
                    "Replaced serial getty unit: " + name)
        for name in (instance, template, "serial-.service", "service"):
            overrides = rooted(root, Path(base) / (name + ".d"))
            for path in overrides.glob("*.conf"):
                content = rooted(root, path.relative_to(root)).read_text()
                require(not bypass.search(content) and not re.search(r"^\s*ExecStart\s*=", content, re.M),
                        "Unsafe serial getty drop-in: " + path.name)

    deadline = "walleye-livecd-deadline.service"
    unit = rooted(root, system / deadline)
    enabled = system / "sysinit.target.wants" / deadline
    require((root / enabled).is_symlink() and rooted(root, enabled) == unit and unit.is_file(),
            "Missing enabled " + deadline)
    require(unit.read_bytes() == (Path(__file__).parent / "board" / deadline).read_bytes(),
            "Incorrect LiveCD deadline unit or conditions")
    for name in ("livecd-deadline.sh", "console-notice.sh"):
        script = rooted(root, "usr/libexec/walleye/" + name)
        require(script.is_file() and os.access(script, os.X_OK), "Missing executable " + name)


def required_files(root, profile, *, schema=1):
    paths = ["sbin/init", "etc/systemd/system/walleye-first-boot.service",
             "etc/systemd/system/multi-user.target.wants/walleye-first-boot.service",
             "usr/libexec/walleye/first-boot-identity.sh", "usr/share/doc/" + KERNEL + "/copyright",
             "usr/share/doc/walleye-release/copyright", "usr/share/common-licenses/GPL-2",
             "usr/share/common-licenses/GPL-3", "usr/bin/python3", "usr/bin/btmgmt"]
    if schema == 2:
        paths += ["usr/bin/pixel2-console", "usr/bin/pixel2-browser-launch", "usr/bin/pixel2-control-centerd",
                  "usr/local/bin/pixel2-control-center", "etc/skel/.config/sway/config",
                  "etc/skel/.config/waybar/config.jsonc", "etc/greetd/sway-greeter.conf",
                  "usr/libexec/pixel2/pixel2-health", "usr/libexec/pixel2/pixel2-root-check", "usr/bin/gtklock",
                  "usr/lib/systemd/system/pixel2-bluetooth.service", "etc/systemd/system.conf.d/90-pixel2-watchdog.conf",
                  "usr/share/pixel2-proxy/zashboard/index.html", "usr/bin/pixel2-proxy-ctl",
                  "etc/systemd/system/sysinit.target.wants/pixel2-health.service",
                  "etc/systemd/system/multi-user.target.wants/pixel2-usb.service"]
        for rel in ("etc/greetd/sway-greeter.conf", "etc/skel/.config/sway/config"):
            require("XF86PowerOff exec pixel2-screen-toggle" in (root / rel).read_text(),
                    "Missing display power key binding in " + rel)
        for rel in ("logind.conf.d/95-walleye-livecd-powerkey.conf",
                    "system/tqftpserv-populate-readwrite.service", "system/fstrim.timer",
                    "system/NetworkManager-wait-online.service", "system/sleep.target"):
            require(rooted(root, "etc/systemd/" + rel) == root / "dev/null", "Required mask absent: " + rel)
        for record in ("passwd", "group"):
            require(all(line.split(":")[0] != "user" and line.split(":")[2] != "10000"
                        for line in (root / "etc" / record).read_text().splitlines()),
                    "Owner name or numeric identity already in use: " + record)
        for font in (root / "usr/share/pixel2-proxy/zashboard").rglob("*"):
            if font.suffix.lower() in {".ttf", ".woff", ".woff2", ".otf"}:
                require(font.name.startswith(("NotoColorEmoji-flagsonly-", "TwemojiMozilla-flags-")),
                        "Unexpected dashboard font: " + font.name)
    else:
        paths += ["etc/systemd/system/multi-user.target.wants/walleye-ups.service",
             "etc/systemd/system/multi-user.target.wants/walleye-usb.service",
             "etc/systemd/system.conf.d/90-walleye-watchdog.conf", "usr/bin/python3",
             "usr/libexec/walleye/battery_ups_guard.py", "etc/battery-ups-guard.conf",
             "etc/systemd/system/pixel2-bluetooth.service", "usr/bin/btmgmt"]
    if schema == 1 and profile == "console":
        paths += ["usr/bin/walleye-browser", "usr/bin/walleye-controls", "etc/walleye/mocha.css"]
    for rel in paths:
        path = rooted(root, rel)
        require(path.is_file() and path.stat().st_size, "Missing required file: /" + rel)
    verify_recovery_units(root, usb_unit="pixel2-usb.service" if schema == 2 else "walleye-usb.service")
    return kernel_files(root)


def installed_packages(root):
    fmt = r"${Package}\t${Version}\t${Architecture}\t${db:Status-Status}\n"
    rows = subprocess.check_output(["dpkg-query", "--admindir=" + str(root / "var/lib/dpkg"),
                                    "-W", "-f=" + fmt], text=True)
    packages = {}
    for line in rows.splitlines():
        name, version, arch, status = line.split("\t")
        require(status == "installed" and arch in ("arm64", "all"), "Wrong package state: " + name)
        notice = rooted(root, "usr/share/doc/" + name + "/copyright")
        require(notice.is_file() and notice.stat().st_size, "Missing package copyright: " + name)
        packages[name] = (version, arch)
    return packages


def validate_es_package(name, item, files, inputs, kit_url):
    """Bind a schema 2 manifest to the public release recipe used for this audit."""
    pins = INPUTS["PACKAGES"]
    modules = INPUTS["GO_INPUTS"].get(name, {})
    if name in INPUTS["DEBIAN"]:
        require(item["version"] == INPUTS["DEBIAN"][name] and item["origin"] == "debian-main",
                "Wrong Debian package version or origin: " + name)
        mirrors = (INPUTS["SNAPSHOT"] + "/pool/main/", INPUTS["SECURITY"] + "/pool/updates/main/")
        require(item["binary_url"].startswith(mirrors)
                and any(k.endswith(".dsc") for k in item["sources"]), "Missing Debian source: " + name)
        for path in item["sources"]:
            url = unquote(files[path]["url"])
            require(url.startswith(mirrors) and url in (INPUTS["SNAPSHOT"] + "/" + path,
                    INPUTS["SECURITY"] + "/" + path), "Wrong source location: " + path)
        return
    if name == KERNEL:
        pin = INPUTS["KERNEL_INPUT"]
        filename = pin["name"]
        require(item["sha256"] == pin["sha256"] and item["origin"] == "builder", "Wrong kernel input")
        sources = KERNEL_SOURCES
    elif name in pins:
        pin = pins[name]
        filename = pin["file"]
        require(item["origin"] == pin["origin"] and item["sha256"] == pin["sha256"]
                and item["binary_url"] == pin["url"], "Wrong binary input: " + name)
        recipe = "project/builder.tar.gz" if pin["origin"] == "builder" else "project/kit.tar.gz"
        sources = {recipe, *("project/" + p for p in pin["sources"]), *("go/" + p for p in modules)}
    else:
        require(name in INPUTS["KIT_PACKAGES"] and item["origin"] == "release-kit"
                and item["binary_url"] == kit_url, "Unexpected locally built package: " + name)
        filename = f'{name}_{item["version"]}_{item["architecture"]}.deb'
        sources = {"project/kit.tar.gz"}
        sources.update("project/" + n for n in INPUTS["KIT_SOURCES"].get(name, {}))
        if name == "diag-router":
            require(filename == "diag-router_0.4.0+git.23c12c1-3_arm64.deb", "Unexpected DIAG router version or architecture")
        if name == "wvkbd":
            require(filename == "wvkbd_0.21-4_arm64.deb", "Unexpected keyboard version or architecture")
    path = "project/debs/" + filename
    require(set(item["sources"]) == sources and path in files and files[path] == {
        "url": item["binary_url"], "sha256": item["sha256"]}, "Wrong package record: " + name)
    inputs.add(path)


def validate_inventory(doc, profile):
    schema = doc["schema"]
    require(schema in (1, 2) and (doc["profile"], doc["suite"], doc["architecture"], doc["components"]) ==
            (profile, "trixie", "arm64", ["main"]), "Wrong profile or Debian distribution")
    snapshot = doc["debian_snapshot"]
    require(re.fullmatch(r"https://snapshot\.debian\.org/archive/debian/\d{8}T\d{6}Z", snapshot),
            "Missing exact Debian snapshot")
    require(doc["upstreams"]["builder"]["commit"] == BUILDER_SHA, "Wrong builder commit")
    for name in ("kit", "builder", "mkbootimg"):
        upstream = doc["upstreams"][name]
        require(re.fullmatch("[a-f0-9]{40}", upstream["commit"]) and upstream["url"].startswith("https://"),
                "Unpinned source repository: " + name)
    packages = doc["packages"]
    require(packages[KERNEL]["version"] == REVISION, "Wrong kernel package")
    if schema == 2:
        require(profile == "console" and snapshot == INPUTS["SNAPSHOT"]
                and doc["security_snapshot"] == INPUTS["SECURITY"] and doc["build_image"] == INPUTS["IMAGE"],
                "Wrong ES profile or pinned build environment")
        expected = INPUTS["DEBIAN"].keys() | INPUTS["PACKAGES"].keys() | INPUTS["KIT_PACKAGES"] | {KERNEL}
        require(packages.keys() == expected, "ES inventory differs from the selected software")
        kit = doc["upstreams"]["kit"]
        kit_url = kit["url"] + "/tree/" + kit["commit"]
        for sources in INPUTS["UPSTREAM_SOURCES"]:
            for filename, record in sources.items():
                require(doc["source_files"]["project/" + filename] == record, "Unexpected source: " + filename)
        for modules in INPUTS["GO_INPUTS"].values():
            for filename, record in modules.items():
                require(doc["source_files"]["go/" + filename] == record, "Unexpected module: " + filename)
    else:
        require(CORE_PACKAGES <= packages.keys(), "Wrong server packages")
    if profile == "core":
        require(not UI_PACKAGES.intersection(packages), "Desktop packages in the headless base")
    else:
        require(UI_PACKAGES <= packages.keys(), "Missing console packages")
    files = doc["source_files"]
    inputs = {"project/kit.tar.gz", "project/mkbootimg/mkbootimg.py",
              "project/mkbootimg/gki/generate_gki_certificate.py"}
    for path, info in files.items():
        require(path.startswith(("pool/main/", "pool/updates/main/", "go/", "project/")) and ".." not in PurePosixPath(path).parts
                and info["url"].startswith("https://") and re.fullmatch("[a-f0-9]{64}", info["sha256"]),
                "Invalid corresponding source: " + path)
    for name, item in packages.items():
        require(item["sources"] and set(item["sources"]) <= files.keys() and item["source_package"] and
                item["source_version"] and re.fullmatch("[a-f0-9]{64}", item["sha256"]),
                "Incomplete package provenance: " + name)
        if schema == 2:
            validate_es_package(name, item, files, inputs, kit_url)
        elif name in APP_PACKAGES:
            expected = KERNEL_SOURCES if name == KERNEL else {"project/builder.tar.gz", f"project/{name}.tar.gz"}
            require(item["origin"] == "builder" and set(item["sources"]) == expected,
                    "Wrong project package provenance: " + name)
            deb = f'project/debs/{name}_{item["version"]}_{item["architecture"]}.deb'
            require(deb in files and files[deb]["sha256"] == item["sha256"]
                    and files[deb]["url"] == item["binary_url"], "Missing pinned package input: " + name)
            inputs.add(deb)
        else:
            require(item["origin"] == "debian-main" and item["binary_url"].startswith(snapshot + "/pool/main/")
                    and all(unquote(files[k]["url"]) == snapshot + "/" + k for k in item["sources"])
                    and any(k.endswith(".dsc") for k in item["sources"]), "Package outside Debian main: " + name)
    require(set(doc["build_inputs"]) == inputs and
            files.keys() == inputs.union(*(item["sources"] for item in packages.values())),
            "Source inventory contains missing or unreferenced files")
    gpl = doc["corresponding_source"]
    require(set(gpl["GPL-2.0-only"]) == set(packages[KERNEL]["sources"]) and
            gpl["GPL-3.0-only"] == ["project/kit.tar.gz"] and "project/kit.tar.gz" in files and
            set(gpl["BusyBox"]) == set(packages["busybox-static"]["sources"]), "Incomplete GPL source manifest")


def verify_root(root, profile):
    root = root.resolve(strict=True)
    require(root != Path("/"), "Supply an unbooted image tree")
    check_privacy(root)
    doc = read_json(rooted(root, SOURCE_DOC))
    image, dtb = required_files(root, profile, schema=doc["schema"])
    validate_inventory(doc, profile)
    config = image.with_name(image.name.replace("Image.gz-", "config-", 1))
    require(sha256(config) == doc["source_files"]["project/kernel.config"]["sha256"],
            "Corresponding source does not match the shipped kernel configuration")
    expected = {name: (p["version"], p["architecture"]) for name, p in doc["packages"].items()}
    require(installed_packages(root) == expected, "Source manifest and installed package database differ")
    return doc, image, dtb


def payload_name(name):
    return name in (BOOT, INSTALLED_BOOT, DTBO, TOOLS, *SQUASH.values()) or re.fullmatch(r"walleye-sources-[0-9]{2,}\.tar", name)


def records(directory, names):
    result = {}
    for name in sorted(names):
        path = directory / name
        require(path.is_file() and not path.is_symlink() and path.stat().st_size, "Invalid release asset: " + name)
        result[name] = dict(bytes=path.stat().st_size, sha256=sha256(path))
    return result


def checksum_text(assets):
    return "".join(data["sha256"] + "  " + name + "\n" for name, data in sorted(assets.items()))


def write_metadata(directory, manifest):
    (directory / MANIFEST).write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    (directory / SUMS).write_text(checksum_text({**manifest["assets"], **records(directory, [MANIFEST])}))


def release_names(schema, bundles, installation=None):
    if schema == 2:
        names = {BOOT, DTBO, TOOLS, SQUASH["console"], *bundles}
        if installation is not None:
            require(installation == "userdata-ext4-v1", "Unknown installation method")
            names.add(INSTALLED_BOOT)
        return names
    require(schema == 1, "Unknown release schema")
    return {BOOT, DTBO, *SQUASH.values(), *bundles}


def bundle_entries(directory, manifest):
    """Keep the runnable download independent of the much larger source volumes."""
    files = {name: manifest["assets"][name] for name in (BOOT, DTBO, SQUASH["console"], TOOLS)}
    if "installation" in manifest:
        files[INSTALLED_BOOT] = manifest["assets"][INSTALLED_BOOT]
    files.update(records(directory, [MANIFEST]))
    for name, record in files.items():
        yield "download/" + name, directory / name, record["sha256"]
    yield "download/" + SUMS, checksum_text(files).encode(), None
    with tarfile.open(directory / TOOLS, "r:gz") as package:
        for entry in package:
            if entry.isfile():
                data = package.extractfile(entry).read()
                yield entry.name, data, None
                if entry.name == "walleye/README.md":
                    yield "README.md", data.replace(b"](wizard/", b"](walleye/wizard/"), None


def bundle_name(manifest):
    if "installation" in manifest:
        return "pixel2-es-v1.0.zip"
    if "android_trial" in manifest:
        return "pixel2-es-v1.0-android-trial.zip"
    return "pixel2-es-v1.0-livecd.zip"


def write_bundle(directory, manifest):
    # The inner checksum list covers the five runnable assets. The outer
    # list additionally covers this ZIP and all the source volumes.
    bundle = bundle_name(manifest)
    with zipfile.ZipFile(directory / bundle, "x") as target:
        for name, data, _ in bundle_entries(directory, manifest):
            info = zipfile.ZipInfo(name)
            info.external_attr = 0o100644 << 16
            if isinstance(data, bytes):
                target.writestr(info, data)
            else:
                with data.open("rb") as src, target.open(info, "w") as dst:
                    shutil.copyfileobj(src, dst, 1024 * 1024)
    with (directory / SUMS).open("a", encoding="ascii") as out:
        out.write(checksum_text(records(directory, [bundle])))


def verify_bundle(directory, manifest):
    with zipfile.ZipFile(directory / bundle_name(manifest)) as package:
        names = []
        for name, data, digest in bundle_entries(directory, manifest):
            names.append(name)
            if digest:
                with package.open(name) as stream:
                    require(hashlib.file_digest(stream, "sha256").hexdigest() == digest,
                            "Incorrect runnable asset: " + name)
            else:
                require(package.read(name) == data, "Incorrect bundled file: " + name)
        require(package.namelist() == names, "Missing or extra files in the runnable ZIP")


def seal(directory, work, usb_mode):
    names = {p.name for p in directory.iterdir()}
    bundles = read_json(work / "source-bundles.json")
    require(bundles and names == release_names(2, bundles, "userdata-ext4-v1") and all(map(payload_name, names)),
            "Unexpected or missing release files before sealing")
    profiles = {p: read_json(work / (p + ".json")) for p in PROFILES}
    for p, doc in profiles.items():
        validate_inventory(doc, p)
        # Apply current hardware requirements to new builds. Archived releases
        # still need their original inventories and corresponding sources verified.
        required = {"nftables"}
        if p == "console":
            required.update(("libdrm-tests", "brightness-udev"))
        missing = required - doc["packages"].keys()
        require(not missing, f"Missing {p} hardware dependencies: {sorted(missing)}")
    assets = records(directory, names)
    console = profiles["console"]
    timezones = (work / "timezones.txt").read_text().splitlines()
    require({"UTC", "Asia/Shanghai"} <= set(timezones), "Missing documented trial time zones")
    manifest = dict(schema=2, board="walleye", kernel_version=REVISION, usb_mode=usb_mode,
                    android_trial="RP1A.201005.004.A1", livecd_protocol=3, timezones=timezones,
                    installation="userdata-ext4-v1",
                    architecture="arm64", compression="gzip", build_image=console["build_image"],
                    source_date_epoch=int(os.environ["SOURCE_DATE_EPOCH"]), debian_snapshot=console["debian_snapshot"],
                    upstreams=console["upstreams"], profiles=profiles, assets=assets, source_bundles=bundles,
                    build_tool_packages=(work / "build-tools.tsv").read_text().splitlines())
    write_metadata(directory, manifest)
    write_bundle(directory, manifest)


def verify_checksums(directory):
    for path in directory.iterdir():
        require(path.is_file() and not path.is_symlink(), "Unexpected release entry: " + path.name)
    manifest = read_json(directory / MANIFEST)
    names = release_names(manifest["schema"], manifest["source_bundles"], manifest.get("installation"))
    require(manifest["source_bundles"] and all(map(payload_name, names)) and set(manifest["assets"]) == names,
            "Unexpected release asset list")
    extra = {bundle_name(manifest)} if manifest["schema"] == 2 else set()
    require({p.name for p in directory.iterdir()} == names | {SUMS, MANIFEST} | extra,
            "Unexpected or missing release entry")
    actual = records(directory, names)
    require(actual == manifest["assets"], "Release asset size or digest differs from manifest")
    checksums = checksum_text({**actual, **records(directory, [MANIFEST])})
    if extra:
        checksums += checksum_text(records(directory, extra))
    require((directory / SUMS).read_text() == checksums, "SHA256SUMS.txt does not cover the exact release")
    if extra:
        verify_bundle(directory, manifest)
    return manifest


def verify_tools(directory, kit):
    """The downloadable wizard must be an exact subset of the reviewed source archive."""
    required = {"walleye/pixel2-linux-wizard.py", "walleye/LICENSE", "walleye/README.md",
                "walleye/wizard/cli.py", "walleye/wizard/release.py", "walleye/wizard/README.md",
                "walleye/wizard/android.py", "walleye/wizard/connection.py", "walleye/wizard/save.py",
                "walleye/byof-firmware-extractor/walleye-files.json",
                "walleye/byof-firmware-extractor/walleye_firmware.py",
                "walleye/public-provisioning/owner_overlay.py", "walleye/livecd/send-livecd-over-usb.py"}
    with tarfile.open(fileobj=kit, mode="r|gz") as source:
        expected = {entry.name: source.extractfile(entry).read() for entry in source
                    if entry.isfile() and (entry.name in required or
                       entry.name in {"walleye/livecd/COPYING", "walleye/livecd/walleye-android11.dts"} or
                       entry.name.startswith(("walleye/wizard/", "walleye/byof-firmware-extractor/")))}
    require(required <= expected.keys(), "Source archive lacks owner tools")
    with tarfile.open(directory / TOOLS, "r:gz") as package:
        for entry in package:
            require(".." not in PurePosixPath(entry.name).parts and entry.name.startswith("walleye/"),
                    "Invalid owner tools path")
            if entry.isdir():
                continue
            require(entry.isfile() and entry.name in expected and
                    package.extractfile(entry).read() == expected.pop(entry.name),
                    "Owner tools differ from the verified source: " + entry.name)
    require(not expected, "Missing owner tools")


def verify_sources(directory, manifest):
    expected = {}
    for doc in manifest["profiles"].values():
        for name, record in doc["source_files"].items():
            require(name not in expected or expected[name] == record, "Profiles disagree about " + name)
            expected[name] = record
    seen = set()
    for name, members in manifest["source_bundles"].items():
        actual = []
        with tarfile.open(directory / name, "r|") as bundle:
            for entry in bundle:
                require(entry.isfile() and entry.name in expected and entry.name not in seen,
                        "Unexpected source member: " + entry.name)
                with bundle.extractfile(entry) as stream:
                    if entry.name == "project/kit.tar.gz" and manifest["schema"] == 2:
                        kit = stream.read()
                        digest = hashlib.sha256(kit).hexdigest()
                        verify_tools(directory, io.BytesIO(kit))
                    else:
                        digest = hashlib.file_digest(stream, "sha256").hexdigest()
                require(digest == expected[entry.name]["sha256"], "Wrong source bytes: " + entry.name)
                seen.add(entry.name)
                actual.append(entry.name)
        require(actual == members, "Source archive index mismatch: " + name)
    require(seen == expected.keys(), "Missing corresponding source files")


def verify_boot(boot, root, image, dtb, tmp, usb_mode, schema, android_trial, protocol, dual=False):
    require(0 < boot.stat().st_size <= 32 << 20, "Boot image exceeds board limit")
    folder = tmp / "android"
    cmdline = subprocess.check_output(["unpack_bootimg", "--boot_img", boot, "--out", folder,
                                      "--format", "mkbootimg"], text=True)
    fields = shlex.split(cmdline)
    args = fields[fields.index("--cmdline") + 1].split()
    installed = boot.name == INSTALLED_BOOT
    if installed:
        require({"rdinit=/init", "pixel2.boot_mode=production", "pm8916_wdt.arm_on_probe=1",
                 "watchdog.open_timeout=90"} <= set(args) and not any(a.startswith("walleye.live_") for a in args),
                "Wrong installed command line")
    else:
        require("walleye.live_usb=" + usb_mode in args and "rdinit=/init" in args, "Wrong LiveCD command line")
    if schema == 2 and not installed:
        require({"pm8916_wdt.arm_on_probe=1", "watchdog.open_timeout=390", "walleye.live_timeout=300"} <=
                set(args), "ES boot requires early protection and the complete USB transfer window")
    require(all(value == "walleye.live_stage2_timeout=0" for value in args
                if value.startswith("walleye.live_stage2_timeout=")), "Public release enables a stage-two deadline")
    builder = runpy.run_path(str(Path(__file__).resolve().parents[1] / "livecd/build-livecd-artifacts.py"))
    if android_trial is not None:
        require(schema == 2 and android_trial == "RP1A.201005.004.A1", "Unknown Android trial build")
        dtb = builder["android11_dtb"](tmp, dtb)
        verify_dtb(dtb)
    require((folder / "kernel").read_bytes() == image.read_bytes() + dtb.read_bytes(),
            "Boot payload differs from the root's kernel and address-free DTB")
    archive = gzip.decompress((folder / "ramdisk").read_bytes())
    command = ["cpio", "--quiet", "--format=newc"]
    names = subprocess.check_output([*command, "-it"], input=archive).decode().splitlines()
    top = {"init", "lib/livecd-transfer.sh", "sbin/return-bootloader", "bin/busybox"}
    dirs = {".", "bin", "sbin", "dev", "lib", "proc", "sys", "run", "newroot", "mnt",
            "mnt/live-image", "mnt/live-ro", "mnt/live-rw"}
    applets = set(builder["APPLETS"])
    binaries = {"bin/busybox": "usr/bin/busybox"}
    if dual:
        top.add("lib/usb-gadget.sh")
    if installed:
        top.remove("lib/livecd-transfer.sh")
        dirs = {d for d in dirs if not d.startswith("mnt")}
        dirs.add("lib/aarch64-linux-gnu")
        applets = set(builder["INSTALLED_APPLETS"])
        binaries.update(builder["INSTALLED_BOOT_FILES"])
        top.update(binaries)
    elif protocol in (2, 3):
        dirs.add("lib/aarch64-linux-gnu")
        binaries.update(builder["BOOT_FILES"])
        if protocol == 2:
            del binaries["bin/touch"]
        top.update(binaries)
    else:
        require(protocol == 1, "Unknown LiveCD protocol")
        applets.add("sha256sum")
    require(len(names) == len(set(names)) and set(names) == dirs | top | {"bin/" + a for a in applets},
            "Unexpected LiveCD initramfs contents")
    if dual:
        scripts = {"init": "installed-init.sh" if installed else "livecd-init.sh",
                   "lib/usb-gadget.sh": "usb-gadget.sh"}
        for name, script in scripts.items():
            data = subprocess.check_output([*command, "-i", "--to-stdout", name], input=archive)
            require(data == (Path(builder["HERE"]) / script).read_bytes(), "Unexpected boot script: " + name)
    for name, source in binaries.items():
        data = subprocess.check_output([*command, "-i", "--to-stdout", name], input=archive)
        require(data == rooted(root, source).read_bytes(), "Initramfs does not match Debian: " + name)


def verify_release(directory):
    manifest = verify_checksums(directory)
    profiles = PROFILES if manifest["schema"] == 2 else ARCHIVED_PROFILES
    require(manifest["board"] == "walleye" and manifest["compression"] == "gzip"
            and manifest["kernel_version"] == REVISION and manifest["usb_mode"] in ("rndis", "ncm")
            and set(manifest["profiles"]) == set(profiles), "Unexpected release format")
    require((directory / DTBO).stat().st_size == 4096 and sha256(directory / DTBO) == DTBO_SHA256,
            "Wrong identity-only DTBO table")
    for profile in profiles:
        squash = directory / SQUASH[profile]
        require(squash.stat().st_size <= 1536 << 20, "SquashFS exceeds the LiveCD RAM limit")
        info = subprocess.check_output(["unsquashfs", "-s", squash], text=True, env={**os.environ, "LC_ALL": "C"})
        require("Compression gzip" in info.splitlines(), "The LiveCD kernel needs gzip SquashFS")
        with tempfile.TemporaryDirectory() as temporary:
            tmp = Path(temporary)
            root = tmp / "root"
            subprocess.run(["unsquashfs", "-no-progress", "-d", root, squash], check=True, stdout=subprocess.DEVNULL)
            doc, image, dtb = verify_root(root, profile)
            if "timezones" in manifest:
                for name in manifest["timezones"]:
                    with rooted(root, "usr/share/zoneinfo/" + name).open("rb") as stream:
                        ZoneInfo.from_file(stream, key=name)
            require((root / "etc/pixel2/usb-gadget-mode").read_text().strip() == manifest["usb_mode"],
                    "USB mode disagrees with the boot image")
            require(doc == manifest["profiles"][profile] and doc["upstreams"] == manifest["upstreams"]
                    and doc["debian_snapshot"] == manifest["debian_snapshot"] and doc["build_image"] == manifest["build_image"],
                    "Embedded and external source manifests differ")
            require(doc["schema"] == manifest["schema"], "Release and inventory schemas differ")
            if profile == profiles[0]:
                dual = "installation" in manifest
                if dual:
                    for name in ("installed/configure.sh", "installer/deploy.py"):
                        path = "usr/libexec/walleye/" + name
                        require(rooted(root, path).read_bytes() == (Path(__file__).resolve().parents[1] / name).read_bytes(),
                                "Missing or incorrect installation helper: " + name)
                for name in ([BOOT, INSTALLED_BOOT] if dual else [BOOT]):
                    boot_work = tmp / name
                    boot_work.mkdir()
                    verify_boot(directory / name, root, image, dtb, boot_work, manifest["usb_mode"], manifest["schema"],
                                manifest.get("android_trial"), manifest.get("livecd_protocol", 1), dual)
                kernel_pair = sha256(image), sha256(dtb)
            else:
                require((sha256(image), sha256(dtb)) == kernel_pair, "Console kernel differs from boot image")
    verify_sources(directory, manifest)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    root = sub.add_parser("root", help="audit an unbooted root before compression")
    root.add_argument("directory", type=Path)
    root.add_argument("--profile", choices=PROFILES, required=True)
    create = sub.add_parser("seal", help="record verified build metadata and checksums in a new release")
    create.add_argument("directory", type=Path)
    create.add_argument("--work", type=Path, required=True)
    create.add_argument("--usb-mode", choices=("rndis", "ncm"), required=True)
    sub.add_parser("release", help="audit final images, sources and checksums").add_argument("directory", type=Path)
    args = parser.parse_args()
    if args.command == "root":
        verify_root(args.directory, args.profile)
    elif args.command == "seal":
        seal(args.directory, args.work, args.usb_mode)
    else:
        verify_release(args.directory)
    print(f"{args.command}: passed")


if __name__ == "__main__":
    main()
