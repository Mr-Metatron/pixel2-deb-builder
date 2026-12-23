#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-only
"""Control the WCN3990 modem after its QRTR services are available."""
from pathlib import Path
import subprocess
import sys
import time


def wait_for_services():
    # RMTFS (14) and TFTP (4096) register asynchronously after exec.
    deadline = time.monotonic() + 12
    while time.monotonic() < deadline:
        rows = subprocess.check_output(["qrtr-lookup"], text=True, timeout=4).splitlines()
        if {"14", "4096"} <= {line.split()[0] for line in rows if line.split()}:
            return
        time.sleep(0.2)
    raise SystemExit("Missing QRTR storage or firmware service (14/4096)")


def main(action):
    modem, = (path.parent for path in Path("/sys/class/remoteproc").glob("remoteproc*/firmware")
              if path.read_text().strip() == "qcom/walleye/mba.mbn")
    state = modem / "state"
    if action == "start":
        wait_for_services()
        state.write_text("start\n")
        if state.read_text().strip() != "running":
            raise SystemExit("The modem did not start")
    elif action == "stop":
        if state.read_text().strip() == "running":
            state.write_text("stop\n")
    else:
        raise SystemExit("Expected start or stop")


if __name__ == "__main__":
    main(sys.argv[1])
