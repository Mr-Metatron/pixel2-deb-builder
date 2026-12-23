#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Package the embedded server control center using only local files."""
import argparse
from pathlib import Path
import shutil
import subprocess
import tempfile


def build(output: Path) -> Path:
    recipe = Path(__file__).resolve().parent
    ui = recipe.parents[1]
    src = ui / "control-center"
    kit = ui.parents[1]
    lib = "usr/libexec/pixel2-control-center"
    files = {
        "DEBIAN/control": recipe / "control",
        "usr/share/doc/pixel2-control-center-ui/copyright": kit / "LICENSE",
        "usr/share/doc/pixel2-control-center-ui/NOTICES.md": kit / "release-ci/board/NOTICES.md",
        "usr/local/bin/pixel2-control-center": src / "pixel2-control-center",
        "usr/lib/systemd/system/pixel2-control-center@.service": src / "pixel2-control-center@.service",
    }
    for name in ("telemetry.py", "actions.py", "wifi.py", "panel.py", "mocha.css", "pixel2-control-center-helper"):
        files[f"{lib}/{name}"] = src / name
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="pixel2-control-center-") as tmp:
        stage = Path(tmp) / "package"
        for destination, source in files.items():
            path = stage / destination
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, path)
            path.chmod(0o755 if source.name in ("pixel2-control-center", "pixel2-control-center-helper") else 0o644)
        stage.chmod(0o755)
        for directory in stage.rglob("*"):
            if directory.is_dir():
                directory.chmod(0o755)
        subprocess.run(["dpkg-deb", "--root-owner-group", "--build", stage, tmp], check=True)
        artifact, = Path(tmp).glob("*.deb")
        target = Path(shutil.move(artifact, output / artifact.name))
    return target


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    print(build(args.output_dir.resolve()))
