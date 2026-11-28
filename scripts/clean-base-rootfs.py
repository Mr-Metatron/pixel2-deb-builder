"""Remove local identity and package cache files before exporting the Debian base."""

from pathlib import Path
import shutil
import sys

root = Path(sys.argv[1])
for pattern in (
    "etc/ssh/ssh_host_*_key*",
    "var/lib/systemd/random-seed",
    "var/cache/apt/archives/*.deb",
    "var/lib/apt/lists/*",
):
    for path in root.glob(pattern):
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink()

(root / "etc/machine-id").write_bytes(b"")
