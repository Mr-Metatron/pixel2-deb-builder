"""Power the built-in controller after BlueZ has registered its adapter."""
import subprocess
import time


BUSCTL = ("/usr/bin/busctl", "--system", "--timeout=2")
ADAPTER = "/org/bluez/hci0"

deadline = time.monotonic() + 10
while True:
    objects = subprocess.check_output((*BUSCTL, "tree", "--list", "org.bluez"),
                                      text=True, timeout=3)
    if ADAPTER in objects.splitlines():
        break
    if time.monotonic() >= deadline:
        raise TimeoutError("BlueZ did not register the WCN3990 controller")
    time.sleep(.2)

subprocess.run((*BUSCTL, "set-property", "org.bluez", ADAPTER,
                "org.bluez.Adapter1", "Powered", "b", "true"), check=True, timeout=3)
