# SPDX-License-Identifier: GPL-3.0-only
"""Exercise the release gate with actual files, dpkg metadata, dtc and GNU checksums."""
import hashlib
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import tarfile
import tempfile
import time
import unittest

import yaml

CI = Path(__file__).resolve().parents[1]
KIT = CI.parent
gate = runpy.run_path(str(CI / "verify-release-clean.py"))
inputs = runpy.run_path(str(CI / "release_inputs.py"))
isolated_command = runpy.run_path(str(KIT / "verification/test_namespace.py"))["isolated_command"]


class DirectoryTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)

    def write(self, name, data=b""):
        path = self.directory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path


class LiveTransferTests(DirectoryTest):
    def test_sender_and_ram_receiver_agree_on_time_and_payloads(self):
        live = KIT / "livecd"
        sender = runpy.run_path(str(live / "send-livecd-over-usb.py"))
        system = self.directory / "system.squashfs"
        subprocess.run(["mksquashfs", KIT / "LICENSE", system, "-comp", "gzip", "-processors", "1",
                        "-noappend", "-no-progress", "-quiet"], check=True)
        overlay = self.directory / "files.tar"
        with tarfile.open(overlay, "w") as archive:
            archive.add(KIT / "LICENSE", arcname="usr/share/doc/walleye/LICENSE")
        receive = r"""
            . "$1"
            read_offer header
            receive_file system "$squashfs_bytes"
            verify_digest system "$squashfs_sha256"
            if [ "$overlay_bytes" -gt 0 ]; then
                receive_file overlay "$overlay_bytes"
                verify_digest overlay "$overlay_sha256"
            fi
            echo "$host_ms"
        """
        with system.open("rb") as image, overlay.open("rb") as files:
            parts = [sender["inspect_payload"]("squashfs", image)]
            for include_overlay in (False, True):
                if include_overlay:
                    parts.append(sender["inspect_payload"]("overlay", files))
                before = int(time.time() * 1000)
                data = sender["offer"](parts) + system.read_bytes()
                if include_overlay:
                    data += overlay.read_bytes()
                stamp = subprocess.check_output(["sh", "-eu", "-c", receive, "receiver",
                                                 live / "livecd-transfer.sh"], input=data, cwd=self.directory)
                self.assertLessEqual(before, int(stamp))
                self.assertLessEqual(int(stamp), int(time.time() * 1000))
                self.assertEqual(system.read_bytes(), (self.directory / "system").read_bytes())
                self.assertEqual((self.directory / "overlay").exists(), include_overlay)
        self.assertEqual(overlay.read_bytes(), (self.directory / "overlay").read_bytes())


class PrivacyGateTests(DirectoryTest):
    def setUp(self):
        super().setUp()
        self.write("etc/passwd", b"root:x:0:0::/root:/bin/sh\n")
        self.write("etc/shadow", b"root:!:1:0:99999:7:::\n")
        (self.directory / "usr/lib/firmware").mkdir(parents=True)
        (self.directory / "lib").symlink_to("usr/lib")

    def verify(self):
        gate["check_privacy"](self.directory)

    def test_accepts_unenrolled_merged_usr_root(self):
        self.write("etc/machine-id")
        dbus = self.directory / "var/lib/dbus"
        dbus.mkdir(parents=True)
        (dbus / "machine-id").symlink_to("/etc/machine-id")
        self.verify()

    def test_rejects_vendor_firmware_directories_even_when_empty(self):
        for directory in ("usr/lib/firmware/qcom", "lib/firmware/ath10k"):
            with self.subTest(directory=directory):
                path = self.directory / directory
                path.mkdir()
                with self.assertRaisesRegex(ValueError, "firmware"):
                    self.verify()
                path.rmdir()

    def test_rejects_known_firmware_outside_the_firmware_tree(self):
        for name in ("sensors.mbn", "dsp.mdt", "bdwlan.bin", "crbtfw21.tlv"):
            with self.subTest(name=name):
                path = self.write("opt/staging/" + name)
                with self.assertRaisesRegex(ValueError, "Firmware payload"):
                    self.verify()
                path.unlink()

    def test_rejects_ssh_private_public_and_authorized_keys(self):
        for name in ("etc/ssh/ssh_host_ed25519_key", "etc/ssh/ssh_host_ed25519_key.pub",
                     "root/.ssh/authorized_keys", "root/.ssh/id_ed25519"):
            with self.subTest(name=name):
                path = self.write(name)
                with self.assertRaisesRegex(ValueError, "SSH identity"):
                    self.verify()
                path.unlink()

    def test_rejects_build_and_owner_state(self):
        for name in ("etc/machine-id", "var/lib/dbus/machine-id", "var/lib/systemd/random-seed",
                     "etc/.resolv.conf.systemd-resolved.bak",
                     "var/lib/NetworkManager/secret_key", "etc/walleye/bluetooth-address",
                     "etc/walleye/enroll/password.hash"):
            with self.subTest(name=name):
                path = self.write(name, b"uninitialized\n")
                with self.assertRaisesRegex(ValueError, "machine ID|Personal state"):
                    self.verify()
                path.unlink()

    def test_rejects_blank_unlocked_and_retained_locked_password_hash(self):
        for value in ("", "$6$" + "x" * 20, "!$6$" + "x" * 20):
            with self.subTest(value=bool(value)):
                self.write("etc/shadow", ("root:" + value + ":1:0:99999:7:::\n").encode())
                with self.assertRaisesRegex(ValueError, "password"):
                    self.verify()

    def test_root_login_requires_shadow_lock_and_no_empty_passwd_field(self):
        self.write("etc/passwd", b"root::0:0::/root:/bin/sh\n")
        with self.assertRaisesRegex(ValueError, "root password"):
            self.verify()
        self.write("etc/passwd", b"root:x:0:0::/root:/bin/sh\n")
        self.write("etc/shadow", b"daemon:!:1:0:99999:7:::\n")
        with self.assertRaisesRegex(ValueError, "root password"):
            self.verify()

    def test_rejects_networkmanager_psk_under_each_config_root(self):
        for parent in ("etc", "usr/lib", "run", "var/lib"):
            with self.subTest(parent=parent):
                path = self.write(parent + "/NetworkManager/system-connections/network",
                                  b"[802-11-wireless-security]\n" + b"psk=" + b"x" * 32 + b"\n")
                with self.assertRaisesRegex(ValueError, "NetworkManager secret"):
                    self.verify()
                path.unlink()

    def test_rejects_preassigned_radio_address_in_link_rule(self):
        address = bytes(range(2, 8)).hex(":")
        self.write("etc/systemd/network/05-walleye.link", ("[Link]\nMACAddress=" + address + "\n").encode())
        with self.assertRaisesRegex(ValueError, "radio address"):
            self.verify()


class RequiredContentTests(DirectoryTest):
    def test_missing_first_boot_unit(self):
        self.write("sbin/init", Path("/bin/true").read_bytes())
        with self.assertRaisesRegex(ValueError, "walleye-first-boot.service"):
            gate["required_files"](self.directory, "core")

    def test_missing_kernel_copyright(self):
        self.write("sbin/init", Path("/bin/true").read_bytes())
        unit = "etc/systemd/system/walleye-first-boot.service"
        enable = "etc/systemd/system/multi-user.target.wants/walleye-first-boot.service"
        self.write(unit, (KIT / "public-provisioning/walleye-first-boot.service").read_bytes())
        (self.directory / enable).parent.mkdir()
        (self.directory / enable).symlink_to("../walleye-first-boot.service")
        self.write("usr/libexec/walleye/first-boot-identity.sh",
                   (KIT / "public-provisioning/first-boot-identity.sh").read_bytes())
        with self.assertRaisesRegex(ValueError, "pixel2-walleye-kernel/copyright"):
            gate["required_files"](self.directory, "core")

    def test_missing_or_empty_module_tree(self):
        with self.assertRaisesRegex(ValueError, "module tree"):
            gate["kernel_files"](self.directory)
        self.write("usr/lib/modules/walleye/modules.dep")
        with self.assertRaisesRegex(ValueError, "modules are missing"):
            gate["kernel_files"](self.directory)

    def test_dtc_checks_nested_address_properties_in_compiled_device_trees(self):
        for prop in (None, "local-mac-address", "local-bd-address"):
            with self.subTest(property=prop):
                value = f"{prop} = <0>;" if prop else ""
                dts = '/dts-v1/; / { compatible = "google,walleye"; radio { ' + value + " }; };"
                dtb = self.directory / "walleye.dtb"
                subprocess.run(["dtc", "-I", "dts", "-O", "dtb", "-o", dtb, "-"], input=dts, text=True, check=True)
                if prop:
                    with self.assertRaisesRegex(ValueError, "address in DTB"):
                        gate["verify_dtb"](dtb)
                else:
                    gate["verify_dtb"](dtb)

    def test_all_installed_packages_need_their_debian_copyright(self):
        # tzdata is a real Architecture: all package on both test platforms.
        status = subprocess.check_output(["dpkg-query", "-s", "tzdata"])
        self.write("var/lib/dpkg/status", status)
        with self.assertRaisesRegex(ValueError, "copyright: tzdata"):
            gate["installed_packages"](self.directory)
        self.write("usr/share/doc/tzdata/copyright", Path("/usr/share/doc/tzdata/copyright").read_bytes())
        result = gate["installed_packages"](self.directory)
        self.assertEqual(result["tzdata"][1], "all")

    def test_symlink_to_absolute_debian_doc_path_stays_inside_image(self):
        notice = self.write("usr/share/doc/shared/copyright", b"notice")
        link = self.directory / "usr/share/doc/sibling"
        link.symlink_to("/usr/share/doc/shared")
        self.assertEqual(gate["rooted"](self.directory, "usr/share/doc/sibling/copyright"), notice)


class RecoveryUnitTests(DirectoryTest):
    def setUp(self):
        super().setUp()
        self.system = self.directory / "etc/systemd/system"
        self.instance = "serial-getty@ttyGS0.service"
        self.template = self.write("usr/lib/systemd/system/serial-getty@.service",
                                   Path("/usr/lib/systemd/system/serial-getty@.service").read_bytes())
        subprocess.run(["sh", CI / "board/install-stage2-recovery.sh", self.directory],
                       check=True, capture_output=True)

    def verify(self):
        gate["verify_recovery_units"](self.directory)

    def test_real_systemctl_enables_stock_getty_and_early_conditional_deadline(self):
        self.verify()
        for name in (self.instance, "walleye-livecd-deadline.service"):
            enabled = subprocess.check_output(["systemctl", "--root", self.directory, "is-enabled", name], text=True)
            self.assertEqual(enabled.strip(), "enabled")
        unit = (self.system / "walleye-livecd-deadline.service").read_text().splitlines()
        self.assertIn("DefaultDependencies=no", unit)
        self.assertIn("After=local-fs.target", unit)
        self.assertEqual([v for v in unit if v.startswith("Condition")],
                         ["ConditionPathExists=/run/walleye-livecd", "ConditionPathExists=/run/walleye-livecd-stage2-timeout"])
        self.assertFalse(any("first-boot" in v or "ssh.service" in v or "NetworkManager" in v for v in unit))

    def test_both_enable_links_dropin_and_deadline_script_are_required(self):
        for item in ("getty.target.wants/" + self.instance, self.instance + ".d/95-walleye-serial.conf",
                     "sysinit.target.wants/walleye-livecd-deadline.service",
                     "../../../usr/libexec/walleye/livecd-deadline.sh"):
            with self.subTest(item=item):
                path = self.system / item
                saved = path.rename(path.with_suffix(".saved"))
                with self.assertRaises(ValueError):
                    self.verify()
                saved.rename(path)

    def test_rejects_unsafe_serial_template_and_inherited_dropins(self):
        original = self.template.read_text()
        for option in ("--autologin root", "-a root", "-o '-f root'", "--login-program /bin/sh"):
            with self.subTest(option=option):
                self.template.write_text(original.replace("/agetty ", f"/agetty {option} "))
                with self.assertRaisesRegex(ValueError, "serial getty"):
                    self.verify()
        self.template.write_text(original)
        for base, name in (("etc", self.instance), ("usr/lib", "serial-getty@.service"),
                           ("run", "serial-.service"), ("usr/local/lib", "service")):
            with self.subTest(directory=base, unit=name):
                path = self.write(f"{base}/systemd/system/{name}.d/99-login.conf",
                                  b"[Service]\nExecStart=\nExecStart=-/sbin/agetty --autologin root -\n")
                with self.assertRaisesRegex(ValueError, "serial getty"):
                    self.verify()
                path.unlink()

    def test_deadline_unit_rejects_changed_condition(self):
        unit = self.system / "walleye-livecd-deadline.service"
        unit.write_text(unit.read_text().replace("ConditionPathExists=", "Wants="))
        with self.assertRaisesRegex(ValueError, "deadline unit"):
            self.verify()

    def test_pam_password_check_denies_a_locked_root_even_for_empty_input(self):
        # Exercise the real pam_unix password checker against isolated account files.
        password = os.urandom(20).hex()
        hashed = subprocess.check_output(["openssl", "passwd", "-6", "-stdin"], input=password, text=True).strip()
        self.write("etc/passwd", b"root:x:0:0::/root:/bin/sh\nowner:x:10000:10000::/:/bin/sh\n")
        self.write("etc/shadow", f"root:!:1:0:99999:7:::\nowner:{hashed}:1:0:99999:7:::\n".encode())
        for name, attempt, accepted in (("root", "", False), ("root", password, False),
                                        ("owner", "", False), ("owner", password, True)):
            with self.subTest(name=name, accepted=accepted):
                proc = subprocess.run(isolated_command(self.directory, "/usr/sbin/unix_chkpwd", name, "nullok"),
                                      input=attempt.encode() + b"\0", capture_output=True)
                self.assertEqual(proc.returncode == 0, accepted, proc.stderr)


class MetadataTests(DirectoryTest):
    def setUp(self):
        super().setUp()
        # These tests exercise byte inventories, separately from the image format gates.
        payload = (CI / "assemble-open-base.sh").read_bytes()
        self.source = "walleye-sources-01.tar"
        self.member = "project/assemble-open-base.sh"
        with tarfile.open(self.directory / self.source, "x") as bundle:
            bundle.add(CI / "assemble-open-base.sh", arcname=self.member)
        for name in (gate["BOOT"], gate["DTBO"], *gate["SQUASH"].values()):
            self.write(name, payload)
        names = [p.name for p in self.directory.iterdir()]
        self.manifest = dict(schema=1, assets=gate["records"](self.directory, names),
                             source_bundles={self.source: [self.member]},
                             profiles={"core": {"source_files": {
                                 self.member: {"sha256": hashlib.sha256(payload).hexdigest()}}}})
        gate["write_metadata"](self.directory, self.manifest)

    def test_generated_manifest_and_gnu_checksums_agree(self):
        self.assertEqual(gate["verify_checksums"](self.directory), self.manifest)
        subprocess.run(["sha256sum", "--check", "--strict", gate["SUMS"]], cwd=self.directory,
                       check=True, stdout=subprocess.DEVNULL)
        gate["verify_sources"](self.directory, self.manifest)

    def test_rejects_changed_payload(self):
        self.write(gate["SQUASH"]["console"], b"changed")
        with self.assertRaisesRegex(ValueError, "digest"):
            gate["verify_checksums"](self.directory)

    def test_rejects_omitted_manifest_checksum(self):
        sums = self.directory / gate["SUMS"]
        sums.write_text("".join(line for line in sums.read_text().splitlines(keepends=True)
                                if not line.rstrip().endswith(gate["MANIFEST"])))
        with self.assertRaisesRegex(ValueError, "SHA256SUMS"):
            gate["verify_checksums"](self.directory)

    def test_rejects_altered_manifest(self):
        path = self.directory / gate["MANIFEST"]
        data = json.loads(path.read_text())
        data["note"] = "changed"
        path.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, "SHA256SUMS"):
            gate["verify_checksums"](self.directory)

    def test_rejects_an_extra_file_private_overlay_or_symlink(self):
        path = self.write("owner-overlay.tar")
        with self.assertRaisesRegex(ValueError, "Unexpected"):
            gate["verify_checksums"](self.directory)
        path.unlink()
        path.symlink_to(self.source)
        with self.assertRaisesRegex(ValueError, "Unexpected"):
            gate["verify_checksums"](self.directory)

    def test_source_bundles_must_contain_exact_corresponding_bytes(self):
        files = self.manifest["profiles"]["core"]["source_files"]
        files[self.member]["sha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "Wrong source bytes"):
            gate["verify_sources"](self.directory, self.manifest)
        files[self.member]["sha256"] = gate["sha256"](CI / "assemble-open-base.sh")
        files["project/missing"] = files[self.member]
        with self.assertRaisesRegex(ValueError, "Missing corresponding source"):
            gate["verify_sources"](self.directory, self.manifest)


class WorkflowTests(unittest.TestCase):
    def test_workflow_is_native_version_tag_or_opt_in_release(self):
        workflow = yaml.safe_load((KIT.parent / ".github/workflows/build-public-release.yml").read_text())
        events = workflow["on"]
        self.assertEqual(events["push"]["tags"], ["walleye-v*"])
        manual = events["workflow_dispatch"]["inputs"]
        self.assertIs(manual["publish_release"]["default"], False)
        self.assertEqual(workflow["permissions"], {"contents": "read"})
        build, publish = (workflow["jobs"][name] for name in ("build", "publish"))
        self.assertEqual(build["runs-on"], "ubuntu-24.04-arm")
        self.assertEqual(build["env"]["BUILD_IMAGE"], inputs["IMAGE"])
        self.assertEqual(publish["needs"], "build")
        self.assertEqual(publish["permissions"], {"contents": "write"})
        self.assertIn("refs/tags/walleye-v", publish["if"])
        self.assertIn("inputs.publish_release", publish["if"])
        for job in workflow["jobs"].values():
            for step in job["steps"]:
                if "uses" in step:
                    self.assertRegex(step["uses"], r"@([0-9a-f]{40})$")
