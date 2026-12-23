#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Build the architecture-independent Pixel 2 console from repository files."""
import argparse
import shutil
import subprocess
import tempfile
from pathlib import Path

SCRIPTS = (
    "browser-launch", "console-status", "control-center-stub", "display-rotate", "exit-trial", "lock-screen",
    "osk-toggle", "screen-toggle", "tmux-session", "workspace-status",
)


def build(output: Path) -> Path:
    src = Path(__file__).resolve().parent
    ui = src.parents[1]
    kit = ui.parents[1]
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="pixel2-ui-") as tmp:
        pkg = Path(tmp) / "package"

        def install(source: Path, destination: str, mode: int = 0o644) -> None:
            path = pkg / destination
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, path)
            path.chmod(mode)

        def link(destination: str, target: str) -> None:
            path = pkg / destination
            path.parent.mkdir(parents=True, exist_ok=True)
            path.symlink_to(target)

        install(kit / "LICENSE", "usr/share/doc/pixel2-embedded-ui/copyright")
        install(kit / "release-ci/board/NOTICES.md", "usr/share/doc/pixel2-embedded-ui/NOTICES.md")
        install(src / "panel.sh", "usr/libexec/pixel2-ui/panel.sh")
        install(src / "control", "DEBIAN/control")
        for name in ("preinst", "postinst"):
            install(src / name, f"DEBIAN/{name}", 0o755)
        for name in SCRIPTS:
            tool = "pixel2-" + name
            install(ui / "scripts" / tool, f"usr/bin/{tool}", 0o755)
        link("usr/bin/pixel2-control-center", "pixel2-control-center-stub")
        install(src / "pixel2-sway-session", "usr/bin/pixel2-console", 0o755)

        install(ui / "browser/pixel2-browser", "usr/local/bin/pixel2-browser", 0o755)
        for name in ("browser.py", "navigation.py", "mocha.css"):
            install(ui / "browser" / name, f"usr/libexec/pixel2-browser/{name}")

        for name in ("sway", "tmux", "waybar", "foot"):
            for item in sorted((ui / name).iterdir()):
                install(item, f"etc/skel/.config/{name}/{item.name}")
        install(src / "90-pixel2-fonts.conf", "etc/fonts/local.conf")

        for item in sorted((ui / "greetd").iterdir()):
            # Debian owns /etc/greetd/config.toml. Use greetd's --config option.
            filename = "pixel2.toml" if item.name == "config.toml" else item.name
            install(item, f"etc/greetd/{filename}")
        for item in sorted((ui / "gtklock").iterdir()):
            install(item, f"etc/xdg/gtklock/{item.name}")

        install(src / "greetd.conf", "usr/lib/systemd/system/greetd.service.d/pixel2.conf")
        install(src / "logind.conf", "usr/lib/systemd/logind.conf.d/80-pixel2-console.conf")
        link("etc/systemd/system/getty@tty1.service", "/dev/null")
        link("usr/lib/systemd/system/multi-user.target.wants/greetd.service", "../greetd.service")
        conffiles = sorted("/" + str(p.relative_to(pkg)) for p in (pkg / "etc").rglob("*")
                           if not p.is_symlink() and p.is_file())
        (pkg / "DEBIAN/conffiles").write_text("\n".join(conffiles) + "\n")
        pkg.chmod(0o755)
        for directory in pkg.rglob("*"):
            if directory.is_dir() and not directory.is_symlink():
                directory.chmod(0o755)
        subprocess.run(["dpkg-deb", "--root-owner-group", "--build", pkg, tmp], check=True)
        artifact, = Path(tmp).glob("*.deb")
        return Path(shutil.move(artifact, output / artifact.name))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    print(build(args.output_dir.resolve()))
