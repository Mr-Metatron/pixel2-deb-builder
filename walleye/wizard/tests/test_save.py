# SPDX-License-Identifier: GPL-3.0-only
"""Exercise file selection and both directions of transfer on a local filesystem."""
import argparse
from contextlib import redirect_stderr
import io
import json
import os
from pathlib import Path
import shlex
import stat
import subprocess
import sys
import tarfile
import tempfile
import unittest
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from wizard import connection, save


def english(en, zh):
    return en


class SaveTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)
        self.output = self.work / "saved copy"
        self.local = self.work / "download"
        self.notes = self.work / "notes.txt"
        self.notes.write_text("试用记录\n", encoding="utf-8")
        self.parser = argparse.ArgumentParser()
        save.add_parser(self.parser.add_subparsers(dest="action", required=True))

    def args(self, *options):
        return self.parser.parse_args(["save", "--work-dir", str(self.work), "--output", str(self.output), *options])

    def test_upload_publishes_only_complete_new_files(self):
        target = self.work / "试用　notes.txt"
        self.assertEqual(save.selection(self.args("--file", target.name), english), ("file", target.name))
        data = self.notes.read_bytes()
        command = ["sh", "-c", connection.UPLOAD, "upload", target.name, str(len(data))]
        env = dict(os.environ, HOME=str(self.work))
        partial = subprocess.run(command, env=env, input=data[:-1], capture_output=True)
        self.assertNotEqual(partial.returncode, 0)
        self.assertEqual(list(self.work.iterdir()), [self.notes])

        accepted = subprocess.run(command, env=env, input=data, capture_output=True, check=True)
        self.assertEqual(accepted.stdout, b"READY\n")
        self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)
        duplicate = subprocess.run(command, env=env, input=b"x" * len(data), capture_output=True)
        self.assertNotEqual(duplicate.returncode, 0)
        self.assertEqual(duplicate.stdout, b"")
        self.assertEqual(target.read_bytes(), data)
        self.assertCountEqual(self.work.iterdir(), [self.notes, target])

    def test_select_one_source(self):
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.args("--image", "app:1", "--file", "notes.txt")
        for options in (("--image", "app"), ("--image", "app:1;date"), ("--volume", "data"),
                        ("--volume", "data,ro", "--tar-image", "tools:1"),
                        ("--file", "notes.txt", "--tar-image", "tools:1")):
            with self.subTest(options=options), self.assertRaises(ValueError):
                save.selection(self.args(*options), english)
        args = self.args("--image", "registry.example:5000/app:1")
        self.assertEqual(save.selection(args, english), ("image", args.image))

    def test_home_relative_files_only(self):
        name = "Docs/试用 1.txt"
        self.assertEqual(save.selection(self.args("--file", name), english), ("file", name))
        for name in ("", ".", "/etc/passwd", "../notes", "Docs/../notes", ".ssh/key", "a\nb"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                save.selection(self.args("--file", name), english)

    def test_unverified_session_stops_locally(self):
        (self.work / "session.json").write_text(json.dumps({"trial_id": str(uuid.uuid4())}))
        hosts = self.work / "known_hosts"
        hosts.touch()
        with self.assertRaisesRegex(SystemExit, "host key"):
            connection.session(self.args("--file", "notes.txt"), english)
        self.assertEqual(hosts.read_bytes(), b"")

    def test_openssh_requires_the_pinned_key_after_first_use(self):
        args = self.args("--file", "notes.txt")
        trial = str(uuid.uuid4())
        (self.work / "session.json").write_text(json.dumps({"trial_id": trial}))
        hosts = self.work / "known_hosts"
        hosts.touch(mode=0o600)
        for key in ("es-key", "host"):
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", self.work / key], check=True)
        for policy in ("ask", "yes"):
            actual, options = connection.session(args, english, pending=self.work / "pending")
            self.assertEqual(actual, trial)
            result = subprocess.check_output(["ssh", "-G", "-T", *options, connection.PHONE],
                                             cwd=self.work, text=True)
            self.assertIn("stricthostkeychecking " + ("true" if policy == "yes" else "ask"), result)
            self.assertIn("userknownhostsfile " + ("known_hosts" if policy == "yes" else "pending"), result)
            if policy == "ask":
                # Graphical setup has already shown the complete key to the
                # owner. OpenSSH must require that exact key before pinning it.
                pending = self.work / "pending"
                pending.write_text(connection.PHONE.split("@")[1] + " " + (self.work / "host.pub").read_text())
                _, pinned = connection.session(args, english, pending=pending)
                effective = subprocess.check_output(["ssh", "-G", "-T", *pinned, connection.PHONE],
                                                    cwd=self.work, text=True)
                self.assertIn("stricthostkeychecking true", effective)
                self.assertIn("userknownhostsfile pending", effective)
                pending.replace(hosts)
        self.assertEqual(connection.session(args, english)[1], options)

    def test_stage_regular_file_and_clean_up_on_success_or_disconnect(self):
        name = "notes '1' $(date).txt"
        self.notes.rename(self.work / name)
        command = shlex.join(["sh", "-c", save.STAGE, "save", "file", name])
        for reply in ("done\n", ""):
            with self.subTest(reply=reply), subprocess.Popen(
                ["sh", "-c", command], env=dict(os.environ, HOME=str(self.work)),
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
            ) as stage:
                length, path = stage.stdout.readline().split()
                item = self.work / path
                self.assertEqual(int(length), (self.work / name).stat().st_size)
                self.assertTrue(item.samefile(self.work / name))
                self.assertEqual(item.read_bytes(), (self.work / name).read_bytes())
                stage.communicate(reply)
                self.assertEqual(stage.returncode == 0, bool(reply))
                self.assertFalse(item.parent.exists())
                self.assertEqual((self.work / name).stat().st_nlink, 1)

    def test_stage_directory_and_restore_contents(self):
        folder = self.work / "Trial notes"
        (folder / "empty").mkdir(parents=True)
        (folder / "资料").mkdir()
        file = folder / "资料/随手记 1.txt"
        file.write_bytes(self.notes.read_bytes())
        file.chmod(0o640)
        args = self.args("--dir", folder.name)
        item = save.selection(args, english)
        with subprocess.Popen(["sh", "-c", save.STAGE, "save", *item], env=dict(os.environ, HOME=str(self.work)),
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as stage:
            length, path = stage.stdout.readline().split()
            self.local.write_bytes(Path(path).read_bytes())
            stage.communicate("done\n")
            self.assertEqual(stage.returncode, 0)
        self.assertFalse(Path(path).parent.exists())
        save.publish(self.local, int(length), args, english)
        with tarfile.open(self.output) as archive:
            self.assertTrue(archive.getmember("./empty").isdir())
            member = archive.getmember("./资料/随手记 1.txt")
            self.assertEqual(member.mode, 0o640)
            self.assertEqual(archive.extractfile(member).read(), file.read_bytes())

    def test_reject_hidden_link_and_oversized_directory_before_copy(self):
        folder = self.work / "project"
        folder.mkdir()
        for name, reason in ((".env", "hidden"), ("link", "links"), ("sparse", "MiB required")):
            path = folder / name
            if name == "link":
                path.symlink_to(self.notes)
            else:
                with path.open("xb") as stream:
                    stream.truncate(1 << 40 if name == "sparse" else 0)
            result = subprocess.run(["sh", "-c", save.STAGE, "save", "dir", folder.name],
                                    env=dict(os.environ, HOME=str(self.work)), capture_output=True, input="done\n", text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(reason, result.stderr)
            self.assertFalse(result.stdout)
            path.unlink()

    def test_stage_rejects_a_link_to_another_directory(self):
        folder = self.work / "docs"
        folder.mkdir()
        (folder / "link").symlink_to(self.notes)
        result = subprocess.run(["sh", "-c", save.STAGE, "save", "file", "link"],
                                env=dict(os.environ, HOME=str(folder)), capture_output=True, input=b"done\n")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(result.stdout)

    def test_existing_destination_or_dangling_link_stops_before_login(self):
        args = self.args("--file", "notes.txt")
        self.output.write_text("keep")
        with self.assertRaisesRegex(SystemExit, "new file"):
            save.save(args, english)
        self.assertEqual(self.output.read_text(), "keep")
        self.output.unlink()
        self.output.symlink_to(self.local)
        with self.assertRaisesRegex(SystemExit, "new file"):
            save.save(args, english)
        self.assertTrue(self.output.is_symlink())
        self.assertFalse(self.local.exists())

    def test_only_publish_a_complete_private_copy(self):
        args = self.args("--file", "notes.txt")
        data = self.notes.read_bytes()
        with self.assertRaises(ValueError):
            save.publish(self.local, len(data), args, english)
        self.local.write_bytes(data[:-1])
        with self.assertRaises(ValueError):
            save.publish(self.local, len(data), args, english)
        self.assertFalse(self.output.exists())
        self.local.write_bytes(data)
        save.publish(self.local, len(data), args, english)
        self.local.unlink()
        self.assertEqual(self.output.read_bytes(), data)
        self.assertEqual(stat.S_IMODE(self.output.stat().st_mode), 0o600)
        self.local.write_bytes(b"another file")
        with self.assertRaises(FileExistsError):
            save.publish(self.local, self.local.stat().st_size, args, english)
        self.assertEqual(self.output.read_bytes(), data)

    def test_volume_archive_and_incomplete_trailer(self):
        args = self.args("--volume", "data", "--tar-image", "tools:1")
        with tarfile.open(self.local, "x") as archive:
            archive.add(self.notes, arcname="./notes.txt")
            end = archive.offset
        contents = self.local.read_bytes()
        for broken in (contents[:end], contents[:-1], contents[:end] + b"!" + contents[end + 1:]):
            self.local.write_bytes(broken)
            with self.assertRaises(ValueError):
                save.publish(self.local, len(broken), args, english)
            self.assertFalse(self.output.exists())
        self.local.write_bytes(contents)
        save.publish(self.local, len(contents), args, english)
        with tarfile.open(self.output) as archive:
            self.assertEqual(archive.extractfile("./notes.txt").read(), self.notes.read_bytes())

    def test_reject_unsafe_archive_members(self):
        link = self.work / "link"
        link.symlink_to(self.notes)
        for path, name in ((self.notes, "../notes.txt"), (link, "link")):
            with tarfile.open(self.local, "w") as archive:
                archive.add(path, arcname=name)
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "Unsafe"):
                save.check_archive(self.local, None, english)

    def test_image_requires_manifest_and_all_referenced_files(self):
        args = self.args("--image", "app:1")
        manifest = self.work / "manifest.json"
        manifest.write_text(json.dumps([{"RepoTags": ["app:1"], "Config": "config.json", "Layers": ["layer.tar"]}]))
        with tarfile.open(self.local, "x") as archive:
            archive.add(self.notes, arcname="notes.txt")
        with self.assertRaisesRegex(ValueError, "manifest"):
            save.publish(self.local, self.local.stat().st_size, args, english)
        with tarfile.open(self.local, "a") as archive:
            archive.add(manifest, arcname="manifest.json")
            archive.add(self.notes, arcname="config.json")
        with self.assertRaisesRegex(ValueError, "incomplete image"):
            save.publish(self.local, self.local.stat().st_size, args, english)
        self.assertFalse(self.output.exists())


if __name__ == "__main__":
    unittest.main()
