# SPDX-License-Identifier: GPL-3.0-only
"""Run board scripts with private devices, process IDs and writable test files."""
from pathlib import Path


def isolated_command(root, *command, path="/usr/sbin:/usr/bin"):
    # Only executables and their libraries come from the workstation. In
    # particular /dev, /proc, /etc, /run and /sys are inside the fixture.
    argv = ["bwrap", "--unshare-all", "--die-with-parent", "--uid", "0", "--gid", "0",
            "--clearenv", "--setenv", "PATH", path, "--setenv", "LC_ALL", "C", "--bind", root, "/"]
    for name in ("bin", "sbin", "lib", "lib64"):
        folder = Path("/usr") / name
        if folder.is_dir():
            argv += ["--ro-bind", str(folder), str(folder), "--symlink", "usr/" + name, "/" + name]
    argv += ["--ro-bind", "/etc/alternatives", "/etc/alternatives"]
    return [*argv, "--chdir", "/", *command]
