# SPDX-License-Identifier: GPL-3.0-only
"""Exercise enrollment and tar permissions using disposable OpenSSH credentials."""
from argparse import Namespace
from configparser import ConfigParser
from contextlib import redirect_stdout
from io import StringIO
import os
from pathlib import Path
import secrets
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import unittest
import uuid
from zipfile import ZipFile

KIT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(KIT))

from wizard import android, cli, release
from owner_overlay import password_hash, public_key, write_livecd_overlay
import walleye_firmware
from walleye_firmware import tool


class FactoryTools(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)

    def clean_bin(self, *commands):
        folder = self.work / ("bin-" + ("-".join(commands) if commands else "empty"))
        folder.mkdir(exist_ok=True)
        for name in commands:
            program = shutil.which(name)
            self.assertIsNotNone(program, f"Host test environment requires real {name}")
            link = folder / name
            if not link.exists():
                link.symlink_to(program)
        return folder

    def run_wizard(self, path_dir, *argv):
        env = {"PATH": str(path_dir), "LC_ALL": "C"}
        return subprocess.run([sys.executable, "-B", str(KIT / "pixel2-linux-wizard.py"), *argv],
                              capture_output=True, text=True, env=env)

    def make_factory_dir(self, name, vendor_bytes):
        folder = self.work / name
        folder.mkdir()
        inner = folder / "image-walleye-rp1a.201005.004.a1.zip"
        with ZipFile(inner, "w") as archive:
            archive.writestr("vendor.img", vendor_bytes)
        (folder / "radio-walleye-g8998-00034-2006052136.img").write_bytes(b"BOOTLDR!")
        return folder

    def test_debugfs_with_a_regular_user_path(self):
        self.addCleanup(os.environ.__setitem__, "PATH", os.environ["PATH"])
        os.environ["PATH"] = "/usr/local/bin:/usr/bin:/bin"
        subprocess.run([tool("debugfs", "e2fsprogs"), "-V"], check=True, capture_output=True)

    def test_prepare_factory_zip_prechecks_missing_tools_without_traceback(self):
        path_dir = self.clean_bin("openssl", "ssh-keygen")
        factory_zip = self.work / "factory.zip"
        factory_zip.write_bytes(b"not-extracted")
        for lang, heading, hint in (
            ("en", "Missing required host commands: simg2img, mtype.", "On Debian or Ubuntu, run:"),
            ("zh", "缺少所需的本机命令：simg2img、mtype。", "在 Debian 或 Ubuntu 上运行："),
        ):
            with self.subTest(lang=lang):
                session = self.work / f"session-{lang}"
                result = self.run_wizard(
                    path_dir, "--lang", lang, "prepare",
                    "--release-dir", str(self.work / "missing-release"),
                    "--work-dir", str(session),
                    "--fetch-wifi", "--factory-zip", str(factory_zip),
                )
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout, "")
                self.assertNotIn("Traceback", result.stderr)
                self.assertIn(heading, result.stderr)
                self.assertIn(hint, result.stderr)
                self.assertIn("sudo apt install android-sdk-libsparse-utils mtools", result.stderr)
                self.assertIn("--vendor-dir", result.stderr)
                self.assertIn("--firmware-dir", result.stderr)
                self.assertNotIn("debugfs", result.stderr)
                self.assertNotIn("openssl", result.stderr)
                self.assertNotIn("ssh-keygen", result.stderr)
                self.assertFalse(session.exists())

    def test_prepare_factory_dir_checks_sparse_header_before_extraction(self):
        path_dir = self.clean_bin("openssl", "ssh-keygen")
        sparse_dir = self.make_factory_dir("sparse-dir", bytes.fromhex("3aff26ed") + b"\0" * 64)
        ext4_image = self.work / "raw-vendor.img"
        ext4_image.write_bytes(b"\0" * (256 * 1024))
        mke2fs = walleye_firmware.find_tool("mke2fs")
        self.assertIsNotNone(mke2fs, "Host test environment requires real mke2fs")
        subprocess.run([mke2fs, "-t", "ext4", "-O", "^has_journal", "-q", "-F", str(ext4_image)],
                       check=True, capture_output=True)
        raw_dir = self.make_factory_dir("raw-dir", ext4_image.read_bytes())

        self.assertEqual(
            walleye_firmware.required_tools(Namespace(factory_zip=None, factory_dir=sparse_dir)),
            walleye_firmware.FACTORY_TOOLS,
        )
        self.assertEqual(
            walleye_firmware.required_tools(Namespace(factory_zip=None, factory_dir=raw_dir)),
            walleye_firmware.FACTORY_TOOLS[1:],
        )

        sparse_run = self.run_wizard(
            path_dir, "--lang", "en", "prepare",
            "--release-dir", str(self.work / "missing-release"),
            "--work-dir", str(self.work / "session-sparse"),
            "--fetch-wifi", "--factory-dir", str(sparse_dir),
        )
        self.assertNotEqual(sparse_run.returncode, 0)
        self.assertEqual(sparse_run.stdout, "")
        self.assertNotIn("Traceback", sparse_run.stderr)
        self.assertIn("sudo apt install android-sdk-libsparse-utils mtools", sparse_run.stderr)

        raw_run = self.run_wizard(
            path_dir, "--lang", "en", "prepare",
            "--release-dir", str(self.work / "missing-release"),
            "--work-dir", str(self.work / "session-raw"),
            "--fetch-wifi", "--factory-dir", str(raw_dir),
        )
        self.assertNotEqual(raw_run.returncode, 0)
        self.assertEqual(raw_run.stdout, "")
        self.assertNotIn("Traceback", raw_run.stderr)
        self.assertIn("Missing required host command: mtype.", raw_run.stderr)
        self.assertIn("sudo apt install mtools", raw_run.stderr)
        self.assertNotIn("simg2img", raw_run.stderr)
        self.assertNotIn("android-sdk-libsparse-utils", raw_run.stderr)

    def test_unpacked_and_firmware_dir_skip_factory_tools_but_check_base_tools(self):
        base_bin = self.clean_bin("openssl", "ssh-keygen")
        empty_bin = self.clean_bin()
        vendor = self.work / "vendor"
        modem = self.work / "modem"
        firmware = self.work / "firmware"
        wifi = self.work / "firmware-5.bin"
        for folder in (vendor, modem, firmware):
            folder.mkdir()
        wifi.write_bytes(b"wifi")

        self.assertEqual(
            walleye_firmware.required_tools(Namespace(factory_zip=None, factory_dir=None, vendor_dir=vendor, firmware_dir=None)),
            (),
        )
        self.assertEqual(
            walleye_firmware.required_tools(Namespace(factory_zip=None, factory_dir=None, vendor_dir=None, firmware_dir=firmware)),
            (),
        )

        for label, extra in (
            ("vendor-modem", ("--vendor-dir", str(vendor), "--modem-dir", str(modem), "--atheros-firmware", str(wifi))),
            ("firmware-dir", ("--firmware-dir", str(firmware))),
        ):
            with self.subTest(mode=label):
                passed_precheck = self.run_wizard(
                    base_bin, "--lang", "en", "prepare",
                    "--release-dir", str(self.work / "missing-release"),
                    "--work-dir", str(self.work / f"session-{label}-ok"),
                    *extra,
                )
                self.assertIn("Checking release files…", passed_precheck.stdout)
                self.assertNotIn("simg2img", passed_precheck.stderr)
                self.assertNotIn("mtype", passed_precheck.stderr)
                self.assertNotIn("debugfs", passed_precheck.stderr)

                missing_base = self.run_wizard(
                    empty_bin, "--lang", "zh", "prepare",
                    "--release-dir", str(self.work / "missing-release"),
                    "--work-dir", str(self.work / f"session-{label}-empty"),
                    *extra,
                )
                self.assertNotEqual(missing_base.returncode, 0)
                self.assertEqual(missing_base.stdout, "")
                self.assertNotIn("Traceback", missing_base.stderr)
                self.assertIn("缺少所需的本机命令：openssl、ssh-keygen。", missing_base.stderr)
                self.assertIn("sudo apt install openssl openssh-client", missing_base.stderr)
                self.assertNotIn("simg2img", missing_base.stderr)
                self.assertNotIn("--vendor-dir", missing_base.stderr)

    def test_stage_firmware_stops_before_extracting_when_factory_tools_missing(self):
        self.addCleanup(os.environ.__setitem__, "PATH", os.environ["PATH"])
        os.environ["PATH"] = str(self.clean_bin("openssl", "ssh-keygen"))
        root = self.work / "stage-root"
        scratch = self.work / "stage-scratch"
        root.mkdir()
        scratch.mkdir()
        args = Namespace(
            firmware_dir=None, factory_zip=self.work / "factory.zip", factory_dir=None,
            vendor_dir=None, modem_dir=None, fetch_wifi=True, atheros_firmware=None,
        )
        with self.assertRaises(SystemExit) as error:
            walleye_firmware.stage_firmware(args, root, scratch)
        message = str(error.exception)
        self.assertIn("Missing required host commands: simg2img, mtype.", message)
        self.assertIn("缺少所需的本机命令：simg2img、mtype。", message)
        self.assertIn("sudo apt install android-sdk-libsparse-utils mtools", message)
        self.assertEqual(list(root.iterdir()), [])
        self.assertEqual(list(scratch.iterdir()), [])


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
        with self.assertRaises(ValueError):
            public_key(self.key)
        password_file = self.work / "password"
        password_file.write_text(self.password)
        password_file.chmod(0o644)
        with self.assertRaises(ValueError):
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
