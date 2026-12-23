#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Install Docker's component licenses from the exact checked build inputs."""
from pathlib import Path
import sys
import tarfile

from release_inputs import PACKAGES


def install(project, root):
    for name, item in PACKAGES.items():
        if item["origin"] != "docker":
            continue
        doc = root / "usr/share/doc" / name
        doc.mkdir(parents=True, exist_ok=True)
        summary = [f"Upstream binary: {item['url']}\n"]
        for filename, source in item["sources"].items():
            component = filename.removesuffix(".tar.gz")
            summary.append(f"\n{component}: {source['url']}\n")
            with tarfile.open(project / filename, "r:gz") as bundle:
                notices = {Path(entry.name).name: entry for entry in bundle.getmembers()
                           if entry.isfile() and len(Path(entry.name).parts) == 2
                           and Path(entry.name).name in ("LICENSE", "NOTICE")}
                if "LICENSE" not in notices:
                    raise ValueError("Upstream license absent: " + filename)
                for label, entry in notices.items():
                    target = doc / (component + "-" + label)
                    with bundle.extractfile(entry) as stream:
                        target.write_bytes(stream.read())
                    summary.append("See " + target.name + "\n")
        copyright_file = doc / "copyright"
        # Preserve any notice installed by the upstream package.
        with copyright_file.open("a", encoding="utf-8") as output:
            output.write("\n" + "".join(summary))


if __name__ == "__main__":
    install(Path(sys.argv[1]), Path(sys.argv[2]))
