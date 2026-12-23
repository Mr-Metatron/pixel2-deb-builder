# SPDX-License-Identifier: GPL-3.0-only
"""Create one private ES console enrollment for a RAM session."""
from pathlib import Path
import secrets
import subprocess
import uuid

FIRSTBOOT = "walleye-first-boot.service"
HELPER = "/usr/libexec/walleye/first-boot-identity.sh"
SYSTEM = Path("etc/systemd/system")


def local_address():
    octets = bytearray(secrets.token_bytes(6))
    octets[0] = (octets[0] & 0xfe) | 0x02
    return octets.hex(":").upper()


def text_file(root, path, value, mode=0o644):
    path = root / path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value, encoding="utf-8")
    path.chmod(mode)


def symlink(root, path, dest):
    path = root / path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.symlink_to(dest)


def public_key(path):
    if not path.is_file():
        raise SystemExit("Check the --authorized-key path. 请检查 --authorized-key 指定的公钥路径。")
    lines = path.read_text(encoding="utf-8").splitlines()
    fields = lines[0].split(maxsplit=2) if len(lines) == 1 else []
    if (len(fields) < 2 or not fields[0].startswith(("ssh-", "ecdsa-", "sk-"))
            or subprocess.run(["ssh-keygen", "-l", "-f", path], stdout=subprocess.DEVNULL).returncode):
        raise SystemExit("Supply one OpenSSH public key (.pub). 请选择只含一条 OpenSSH 公钥的 .pub 文件。")
    return " ".join(fields[:2]) + "\n"


def password_hash(password):
    if not password or any(c in password for c in "\n\r\0"):
        raise ValueError("Supply one nonempty password line.")
    return subprocess.check_output(["openssl", "passwd", "-6", "-stdin"], text=True,
                                   input=password + "\n").strip()


def write_livecd_overlay(root, hashed, key, usb_mode="ncm", timezone="UTC"):
    """Use a time zone checked against the phone image by the wizard, or UTC in CI."""
    if usb_mode not in ("ncm", "rndis") or not hashed or not key:
        raise ValueError("ES requires the release USB mode, a password hash and an SSH public key.")
    trial_id = str(uuid.uuid4())
    text_file(root, "etc/walleye/ram-trial-id", trial_id + "\n")
    text_file(root, "etc/pixel2/usb-gadget-mode", usb_mode + "\n")
    # Each owner gets distinct, locally administered addresses before the radios start.
    wifi = local_address()
    bluetooth = local_address()
    while bluetooth == wifi:
        bluetooth = local_address()
    text_file(root, "etc/walleye/bluetooth-address", bluetooth + "\n")
    text_file(root, "etc/NetworkManager/conf.d/95-walleye-wireless.conf",
              "[connection-walleye]\nmatch-device=type:wifi\nwifi.cloned-mac-address=" + wifi + "\n")
    text_file(root, "etc/systemd/network/05-walleye-wifi.link",
              "[Match]\nOriginalName=wlan*\nType=wlan\n\n[Link]\nMACAddress=" + wifi + "\n")

    enroll = Path("etc/walleye/enroll")
    (root / enroll).mkdir(mode=0o700)
    text_file(root, enroll / "owner", "user\n", 0o600)
    text_file(root, enroll / "password.hash", hashed + "\n", 0o600)
    text_file(root, enroll / "authorized_key", key, 0o600)
    text_file(root, "etc/ssh/sshd_config.d/00-walleye-owner.conf",
              "AllowUsers user\nPermitRootLogin no\nUsePAM yes\nPubkeyAuthentication yes\n"
              "AuthenticationMethods publickey\nPasswordAuthentication no\n"
              "KbdInteractiveAuthentication no\n")
    text_file(root, "etc/sudoers.d/90-pixel2-user", "user ALL=(ALL:ALL) ALL\n", 0o440)
    text_file(root, "etc/timezone", timezone + "\n")
    symlink(root, "etc/localtime", "../usr/share/zoneinfo/" + timezone)
    for path in ("etc/locale.conf", "etc/default/locale"):
        text_file(root, path, "LANG=C.UTF-8\n")
    # An empty file requests a unique ID without applying global unit presets.
    text_file(root, "etc/machine-id", "", 0o444)
    symlink(root, "var/lib/dbus/machine-id", "../../../etc/machine-id")
    text_file(root, "usr/lib/clock-epoch", "")
    requires = f"[Unit]\nRequires={FIRSTBOOT}\nAfter={FIRSTBOOT}\n"
    text_file(root, SYSTEM / "pixel2-bluetooth.service.d/95-walleye-identity.conf",
              requires + f"\n[Service]\nExecStartPost={HELPER} bluetooth\n")
    text_file(root, SYSTEM / "bluetooth.service.d/95-walleye-identity.conf",
              "[Unit]\nRequires=pixel2-bluetooth.service\nAfter=pixel2-bluetooth.service\n\n"
              f"[Service]\nExecStartPost={HELPER} verify-bluetooth\n")
    for name in ("systemd-fstab-generator", "systemd-cryptsetup-generator", "systemd-gpt-auto-generator"):
        symlink(root, "etc/systemd/system-generators/" + name, "/dev/null")
    # Set the block layer read-only on every logical unit of the onboard
    # controller. This lasts for this boot and leaves USB drives alone.
    text_file(root, "etc/udev/rules.d/10-walleye-live-ufs.rules",
              'ACTION=="add", SUBSYSTEM=="block", ENV{DEVTYPE}=="disk", KERNELS=="1da4000.ufshc", '
              'RUN+="/usr/sbin/blockdev --setro $devnode"\n')
    return trial_id
