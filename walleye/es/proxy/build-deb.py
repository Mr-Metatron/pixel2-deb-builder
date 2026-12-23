#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Build the architecture-independent Pixel 2 proxy stack package."""

import argparse
import shutil
import subprocess
import tempfile
from pathlib import Path


PACKAGE = "pixel2-proxy-stack"
VERSION = "0.1.0-4+live1"
CONTROL = f"""Package: {PACKAGE}
Version: {VERSION}
Architecture: all
Section: net
Priority: optional
Maintainer: Pixel 2 Linux project <noreply@localhost>
Depends: mihomo, sing-box, zashboard-static, python3, systemd, python3-yaml
Description: Opt-in Pixel 2 application proxy stack
 Mutually exclusive application proxy services, a control tool, and a WebUI
 for managing the cores and serving the packaged Zashboard.
"""
LIBEXEC = f"usr/libexec/{PACKAGE}"
SHARE = f"usr/share/{PACKAGE}"
UNITS = "usr/lib/systemd/system"
CONFIG = "etc/pixel2/proxy"


def install(source, target, mode):
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, target)
    target.chmod(mode)


def build(output_dir):
    ui = Path(__file__).resolve().parent
    output_dir.mkdir(parents=True, exist_ok=True)
    artifact = output_dir / f"{PACKAGE}_{VERSION}_all.deb"
    with tempfile.TemporaryDirectory(prefix=f"{PACKAGE}-") as directory:
        root = Path(directory) / PACKAGE
        control = root / "DEBIAN"
        control.mkdir(parents=True)
        (control / "control").write_text(CONTROL)
        conffiles = ("mihomo/config.yaml", "sing-box/config.json", "webui.env")
        (control / "conffiles").write_text("".join(f"/{CONFIG}/{name}\n" for name in conffiles))
        for name in conffiles:
            install(ui / name, root / CONFIG / name, 0o600)
        for name in ("postinst", "prerm", "postrm"):
            install(ui / name, control / name, 0o755)
        install(ui.parents[1] / "LICENSE", root / "usr/share/doc" / PACKAGE / "copyright", 0o644)
        for name in ("proxy_stack.py", "proxy_config.py", "proxy_webui.py"):
            install(ui / name, root / LIBEXEC / name, 0o644)
        for name in ("settings.html", "settings.js"):
            install(ui / name, root / SHARE / name, 0o644)
        install(ui / "pixel2-proxy-ctl", root / "usr/bin/pixel2-proxy-ctl", 0o755)
        for name in ("mihomo", "sing-box", "webui", "restore"):
            unit = f"pixel2-proxy-{name}.service"
            install(ui / "systemd" / unit, root / UNITS / unit, 0o644)
        wants = root / UNITS / "multi-user.target.wants"
        wants.mkdir()
        (wants / "pixel2-proxy-restore.service").symlink_to("../pixel2-proxy-restore.service")
        root.chmod(0o755)
        for directory in root.rglob("*"):
            if directory.is_dir():
                directory.chmod(0o755)
        subprocess.run(["dpkg-deb", "--root-owner-group", "--build", root, artifact], check=True)
    return artifact


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    print(build(args.output_dir.resolve()))


if __name__ == "__main__":
    main()
