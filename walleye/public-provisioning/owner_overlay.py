# SPDX-License-Identifier: GPL-3.0-only
"""Generate the per-device enrollment overlay used by the LiveCD wizard."""
from pathlib import Path
import secrets
import shutil
import subprocess

HERE = Path(__file__).resolve().parent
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
    lines = path.read_text(encoding="utf-8").splitlines()
    fields = lines[0].split(maxsplit=2) if len(lines) == 1 else []
    if len(fields) < 2 or not fields[0].startswith(("ssh-", "ecdsa-", "sk-")):
        raise ValueError("Supply one OpenSSH public key (.pub).")
    subprocess.run(["ssh-keygen", "-l", "-f", path], check=True, stdout=subprocess.DEVNULL)
    return " ".join(fields[:2]) + "\n"


def password_hash(password):
    if not password or any(c in password for c in "\n\r\0"):
        raise ValueError("Supply one nonempty password line.")
    return subprocess.check_output(["openssl", "passwd", "-6", "-stdin"], text=True,
                                   input=password + "\n").strip()


def write_overlay(root, owner, hashed, key, profiles, timezone, locale):
    # Radio addresses belong to this one private overlay. SSH host keys and
    # the machine ID are made on the phone from its own entropy.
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
    text_file(root, enroll / "owner", owner + "\n", 0o600)
    if hashed:
        text_file(root, enroll / "password.hash", hashed + "\n", 0o600)
    if key:
        text_file(root, enroll / "authorized_key", key, 0o600)
    oled = "+oled-console" in profiles
    groups = ["sudo", "netdev"] + (["video", "render", "input", "plugdev"] if oled else [])
    text_file(root, enroll / "groups", ",".join(groups) + "\n", 0o600)
    auth = "publickey" if key else "password"
    text_file(root, "etc/ssh/sshd_config.d/00-walleye-owner.conf",
              f"AllowUsers {owner}\nPermitRootLogin no\nUsePAM yes\nPubkeyAuthentication yes\n"
              f"AuthenticationMethods {auth}\nPasswordAuthentication {'no' if key else 'yes'}\n"
              "KbdInteractiveAuthentication no\n")
    text_file(root, "etc/ssh/sshd_config.d/09-walleye-host-key.conf",
              "HostKey /etc/ssh/ssh_host_ed25519_key\n")
    # Same paths as the board package, so an older name-based Match block
    # and sudo rule cannot change the chosen owner's login policy.
    text_file(root, "etc/ssh/sshd_config.d/10-pixel2-key-only.conf", "# See 00-walleye-owner.conf\n")
    sudo_rule = "(ALL:ALL) ALL" if hashed else "(ALL:ALL) NOPASSWD: ALL"
    text_file(root, "etc/sudoers.d/90-pixel2-user", f"{owner} ALL={sudo_rule}\n", 0o440)

    text_file(root, "etc/timezone", timezone + "\n")
    symlink(root, "etc/localtime", "../usr/share/zoneinfo/" + timezone)
    for path in ("etc/locale.conf", "etc/default/locale"):
        text_file(root, path, f"LANG={locale}\n")
    text_file(root, "etc/locale.gen", "" if locale == "C.UTF-8" else f"{locale} UTF-8\n")
    # An empty file requests a unique ID without applying global unit presets.
    text_file(root, "etc/machine-id", "", 0o444)
    symlink(root, "var/lib/dbus/machine-id", "../../../etc/machine-id")
    script = root / HELPER.lstrip("/")
    script.parent.mkdir(parents=True)
    shutil.copyfile(HERE / "first-boot-identity.sh", script)
    script.chmod(0o755)
    notice = script.with_name("console-notice.sh")
    shutil.copyfile(HERE / notice.name, notice)
    notice.chmod(0o755)
    (root / SYSTEM).mkdir(parents=True, exist_ok=True)
    shutil.copyfile(HERE / FIRSTBOOT, root / SYSTEM / FIRSTBOOT)
    symlink(root, SYSTEM / "multi-user.target.wants" / FIRSTBOOT, "../" + FIRSTBOOT)
    requires = f"[Unit]\nRequires={FIRSTBOOT}\nAfter={FIRSTBOOT}\n"
    login_units = ["ssh.service", "ssh@.service"]
    if oled:
        login_units.append("greetd.service")
    for unit in login_units:
        text_file(root, SYSTEM / (unit + ".d/95-walleye-identity.conf"), requires)
    text_file(root, SYSTEM / "pixel2-bluetooth.service.d/95-walleye-identity.conf",
              requires + f"\n[Service]\nExecStartPost={HELPER} bluetooth\n")
    text_file(root, SYSTEM / "bluetooth.service.d/95-walleye-identity.conf",
              "[Unit]\nRequires=pixel2-bluetooth.service\nAfter=pixel2-bluetooth.service\n\n"
              f"[Service]\nExecStartPost={HELPER} verify-bluetooth\n")
    target = "graphical.target" if oled else "multi-user.target"
    symlink(root, SYSTEM / "default.target", "/usr/lib/systemd/system/" + target)
