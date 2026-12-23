# SPDX-License-Identifier: GPL-3.0-only
"""Exercise enrollment and tar permissions using disposable OpenSSH credentials."""
from argparse import Namespace
from configparser import ConfigParser
from contextlib import redirect_stdout
from io import StringIO
import os
from pathlib import Path
import secrets
import stat
import subprocess
import sys
import tarfile
import tempfile
import unittest
import uuid

KIT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(KIT))

from wizard import android, cli, release
from owner_overlay import password_hash, public_key, write_livecd_overlay


class FactoryTools(unittest.TestCase):
    def test_rejects_unusable_credentials_before_opening_the_release(self):
        with tempfile.TemporaryDirectory() as folder:
            private = Path(folder) / "password"
            private.touch()
            private.chmod(0o644)
            for options, hint in (([], "--password-file"), (["--password-file", str(private)], "chmod 600"),
                                  (["--authorized-key", "missing.pub"], "--authorized-key")):
                with self.subTest(options=options):
                    result = subprocess.run([sys.executable, "-B", KIT / "pixel2-linux-wizard.py",
                                             "--lang", "zh", "prepare", "--firmware-dir", folder,
                                             "--release-dir", folder, *options],
                                            cwd=folder, stdin=subprocess.DEVNULL, capture_output=True, text=True)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(hint, result.stderr)
                    self.assertNotIn("Traceback", result.stderr)
                    self.assertNotIn("正在核对", result.stdout)
                    self.assertFalse((Path(folder) / "session").exists())

    def test_preflight_before_password_or_download(self):
        with tempfile.TemporaryDirectory() as folder:
            for mode, factory in ((["--factory-zip", "walleye.zip", "--fetch-wifi"], True),
                                  (["--firmware-dir", folder], False)):
                with self.subTest(mode=mode):
                    result = subprocess.run([sys.executable, "-B", KIT / "pixel2-linux-wizard.py",
                                             "--lang", "zh", "prepare", *mode], cwd=folder,
                                            env={"PATH": folder, "LC_ALL": "C"}, capture_output=True, text=True)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("sudo apt install openssl openssh-client", result.stderr)
                    self.assertNotIn("Traceback", result.stderr)
                    self.assertNotIn("debugfs", result.stderr)
                    self.assertEqual("android-sdk-libsparse-utils" in result.stderr, factory)
                    self.assertEqual("mtools" in result.stderr, factory)
                    self.assertEqual(result.stdout, "")
                    self.assertFalse((Path(folder) / "session").exists())


class TransferChecks(unittest.TestCase):
    def test_fastboot_guidance_for_missing_and_multiple_devices(self):
        for tr, missing, multiple in ((lambda en, zh: en, "No Fastboot device", "Disconnect the others"),
                                      (lambda en, zh: zh, "没有找到", "断开其他设备")):
            android.check_device_count(1, tr)
            with self.assertRaisesRegex(SystemExit, missing) as error:
                android.check_device_count(0, tr)
            self.assertIn("Android Bootloader Interface", str(error.exception))
            self.assertIn("fastboot.exe", str(error.exception))
            with self.assertRaisesRegex(SystemExit, multiple):
                android.check_device_count(2, tr)

    def test_manual_send_skips_usb_only_for_dry_run(self):
        args = Namespace(action="send", dry_run=True)
        self.assertIsNone(cli.transfer_check(args, lambda en, zh: en))
        args.dry_run = False
        self.assertIs(cli.transfer_check(args, lambda en, zh: en).func, android.require_usb)
        self.assertFalse(android.livecd_interface("lo"))


class OwnerEnrollment(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)
        self.key = self.work / "login"
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-C", "owner-only-comment",
                        "-N", "", "-f", self.key], check=True)
        self.public = public_key(self.key.with_suffix(".pub"))
        self.password = secrets.token_urlsafe(24)
        self.hashed = password_hash(self.password)

    def test_archive_login_and_permissions(self):
        root = self.work / "profile"
        trial = write_livecd_overlay(root, self.hashed, self.public, "ncm", "Asia/Shanghai")
        session = self.work / release.OVERLAY
        release.pack(root, session)
        self.assertEqual(stat.S_IMODE(session.stat().st_mode), 0o600)
        contents = session.read_bytes()
        for private in (self.password.encode(), self.key.read_bytes(), b"owner-only-comment"):
            self.assertNotIn(private, contents)
        with tarfile.open(session) as tar:
            for member in tar:
                self.assertEqual((member.uid, member.gid), (0, 0))
            self.assertEqual(tar.getmember("etc/machine-id").size, 0)
            self.assertEqual(tar.getmember("etc/localtime").linkname, "../usr/share/zoneinfo/Asia/Shanghai")
            self.assertEqual(tar.getmember("etc/walleye/enroll").mode, 0o700)
            self.assertEqual(tar.getmember("etc/walleye/enroll/password.hash").mode, 0o600)
            self.assertEqual(tar.extractfile("etc/walleye/ram-trial-id").read().decode().strip(), trial)
            self.assertEqual(tar.extractfile("etc/walleye/enroll/authorized_key").read(), self.public.encode())
            ssh = tar.extractfile("etc/ssh/sshd_config.d/00-walleye-owner.conf").read()
            self.assertIn(b"AuthenticationMethods publickey\n", ssh)
            self.assertIn(b"PasswordAuthentication no\n", ssh)

    def test_independent_radio_addresses_and_trials(self):
        ids, radios = set(), set()
        for protocol in ("ncm", "rndis"):
            root = self.work / protocol
            ids.add(uuid.UUID(write_livecd_overlay(root, self.hashed, self.public, protocol)))
            self.assertEqual((root / "etc/pixel2/usb-gadget-mode").read_text().strip(), protocol)
            wifi = ConfigParser()
            wifi.read(root / "etc/NetworkManager/conf.d/95-walleye-wireless.conf")
            address = wifi["connection-walleye"]["wifi.cloned-mac-address"]
            link = ConfigParser()
            link.read(root / "etc/systemd/network/05-walleye-wifi.link")
            self.assertEqual(address, link["Link"]["MACAddress"])
            radios.update([address, (root / "etc/walleye/bluetooth-address").read_text().strip()])
        self.assertEqual(len(ids), 2)
        self.assertEqual(len(radios), 4)
        for address in radios:
            self.assertEqual(bytes.fromhex(address.replace(":", ""))[0] & 3, 2)

    def test_rejects_private_key_or_readable_password(self):
        with self.assertRaisesRegex(SystemExit, "OpenSSH public key"):
            public_key(self.key)
        password_file = self.work / "password"
        password_file.write_text(self.password)
        password_file.chmod(0o644)
        with self.assertRaisesRegex(SystemExit, "chmod 600"):
            cli.read_password(password_file, lambda en, zh: en)

    def test_password_file_preserves_every_login_key_and_spaces(self):
        password = " " + self.password + "".join(map(chr, range(32, 127))) + " "
        path = self.work / "password"
        path.touch(mode=0o600)
        path.write_bytes(password.encode() + b"\r\n")
        with redirect_stdout(StringIO()) as output:
            self.assertEqual(cli.read_password(path, lambda en, zh: en), password)
        self.assertIn("#+=", output.getvalue())
        self.assertNotIn(self.password, output.getvalue())

    def test_password_file_rejects_untypable_input_without_echo(self):
        path = self.work / "password"
        path.touch(mode=0o600)
        for invalid in ("中".encode(), "\u3000".encode(), b"\t", b"\x7f", b"\x00", b"\n", b"\xff"):
            path.write_bytes(self.password.encode() + invalid + b"\n")
            with redirect_stdout(StringIO()) as output, self.assertRaisesRegex(SystemExit, "屏幕键盘") as error:
                cli.read_password(path, lambda en, zh: zh)
            self.assertNotIn(self.password, output.getvalue() + str(error.exception))


if __name__ == "__main__":
    unittest.main()
