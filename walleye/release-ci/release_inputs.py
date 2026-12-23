#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-only
"""Pin the public build inputs and inventory the matching Debian source files."""
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tarfile
import tempfile

SNAPSHOT = "https://snapshot.debian.org/archive/debian/20261129T000000Z"
IMAGE = "debian:trixie@sha256:3cda3ca472ce45507a5109c6a3907093e24d9ae67d55954c9a07a45665dafba2"
BUILDER = "https://github.com/Mr-Metatron/pixel2-deb-builder"
REVISION = "3e1e5efbc7c4050524f9405fce09788561b2c035"
AOSP = "https://android.googlesource.com/platform/system/tools/mkbootimg"
MKBOOTIMG = "d2bb0af5ba6d3198a3e99529c97eda1be0b5a093"
POOL = "https://mr-metatron.github.io/pixel2-deb-builder/pool/main"
KERNEL = "6.18.64-1+esnext5.1"
KERNEL_DEB = f"pixel2-walleye-kernel_{KERNEL}_arm64.deb"
KERNEL_INPUT = json.loads(Path(__file__).with_name("kernel-input.json").read_text())
# Binary, binary digest, corresponding source archive and digest at the release revision.
PACKAGES = {
    "qbootctl": (
        "qbootctl_0.2.2-1_arm64.deb", "a1cfc5c4bab460ea58c99b5a76a093bf6f9e083ff309caee304acc40b12578d4",
        "https://github.com/linux-msm/qbootctl/archive/39a6e6daaf029fb0a083777679a15ea2c18f72de.tar.gz",
        "9dc68fdc00309dacedaf5077d83c673f531c4abce37a65453830455b8de8b67b"),
    "diag-router": (
        "diag-router_0.4.0+git.23c12c1-2_arm64.deb", "3b5996559282534549eaee0b9cb873d4e2eece5b14d1b853a307d13245a8c789",
        "https://github.com/linux-msm/diag/archive/23c12c167e93215853af4e59c021551767f6fec8.tar.gz",
        "eb2b9cbc692aefe67272ace1ff78d0c448b514f3785248b1a81655aa5f3c9a35"),
    "tqftpserv": (
        "tqftpserv_1.1.1+walleye1-2_arm64.deb", "becd83d821d92001cf5e477325edc01d1c57207ed9c9f9d90a3e456c023ca30a",
        "https://github.com/linux-msm/tqftpserv/archive/0bf5b98c24229b0042554d99bb1509d813219f36.tar.gz",
        "e0f94d7a5a69a86987fc3213ffa4493f09bafb4289195f8a5d5366fc3b3ecb58"),
    "swclock-offset": (
        "swclock-offset_0.3.0-2_all.deb", "3879fd5618e0afe0313d03a723c35b4c94ee93dd3072f56e77aea69359f99250",
        "https://gitlab.postmarketos.org/postmarketOS/swclock-offset/-/archive/0.3.0/swclock-offset-0.3.0.tar.gz",
        "779e7bfe70f75171a7261163812b2fc49fb5b3bb3d0cb2a1666961b19a1e764f"),
    "wvkbd": (
        "wvkbd_0.21-3_arm64.deb", "96705b7d9a2660c67582eef4676d9945d7e6599c2ad9b655c85617ae99c0da7b",
        "https://github.com/jjsullivan5196/wvkbd/archive/f7e9ea3a7565decd0d120861c1cb36a7b6836244.tar.gz",
        "2b8cc2201ca9f334f322a3d675f9290b9b18bed8d7a12bdd5f9766cc9a21ad05"),
}
KERNEL_SOURCES = {
    "linux-6.18.64.tar.xz": ("https://cdn.kernel.org/pub/linux/kernel/v6.x/linux-6.18.64.tar.xz",
                             "020d45510c539972e6f14c5c71566878d3b7ef56fb082b3e09134f2ebaade562"),
    "qcom-pmic-typec-smb2-4164801fa70216a8687cdfdc57026df740926a14.tar.gz": (
        "https://github.com/samcday/qcom-pmic-typec-smb2/archive/4164801fa70216a8687cdfdc57026df740926a14.tar.gz",
        "afb9ebe58599a385c1c1e4cd8063982eb2e7df79aa013672bbcdfc5103c7920d"),
}
MKBOOT_FILES = {
    "mkbootimg.py": "37d84b3d162e0bc62e36c1f4e1c63c85ea0caa9f29be023eb2f8efe006ad948c",
    "gki/generate_gki_certificate.py": "1bb1feec68a13da18d581aa2c631798f86f6bc10b55d587b2dd31446a0f8a203",
}


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def save(path, data):
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def download(url, dest, sha, *, gitiles=False):
    dest.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["curl", "--fail", "--silent", "--show-error", "--location", "--proto", "=https",
                    "--proto-redir", "=https", "--retry", "3", "--output", dest, url], check=True)
    if gitiles:
        dest.write_bytes(base64.b64decode(dest.read_bytes(), validate=True))
    if digest(dest) != sha:
        raise ValueError("Input checksum mismatch: " + dest.name)


def fetch(work):
    project = work / "project"
    project.mkdir(exist_ok=True)
    (work / "debs").mkdir()
    files = {}
    def get(name, url, sha, *, gitiles=False):
        path = project / name
        if path.exists():
            if not path.is_file() or path.is_symlink() or digest(path) != sha:
                raise ValueError("Invalid restored release input: " + name)
        else:
            download(url, path, sha, gitiles=gitiles)
        files["project/" + name] = dict(url=url, sha256=sha)
    get("builder.tar.gz", f"{BUILDER}/archive/{REVISION}.tar.gz",
        "b13ceb9eb20ab4aebc6d1cbea6108012bff78d4bfabd37aa49b17777b06b982a")
    for name, (url, sha) in KERNEL_SOURCES.items():
        get(name, url, sha)
    # The runner downloads the package before entering the credential-free container.
    # A rebuild from source volumes already has this exact file in project/debs.
    kernel = project / "debs" / KERNEL_DEB
    if KERNEL_INPUT["name"] != KERNEL_DEB or digest(kernel) != KERNEL_INPUT["sha256"]:
        raise ValueError("Kernel package differs from the pinned image input")
    kernel_url = f"https://api.github.com/repos/Mr-Metatron/pixel2-deb-builder/releases/assets/{KERNEL_INPUT['asset_id']}"
    files["project/debs/" + KERNEL_DEB] = dict(url=kernel_url, sha256=KERNEL_INPUT["sha256"])
    (work / "debs" / KERNEL_DEB).hardlink_to(kernel)
    for name, (filename, sha, url, source_sha) in PACKAGES.items():
        get("debs/" + filename, f"{POOL}/{filename}", sha)
        (work / "debs" / filename).hardlink_to(project / "debs" / filename)
        get(name + ".tar.gz", url, source_sha)
    for name, sha in MKBOOT_FILES.items():
        get("mkbootimg/" + name, f"{AOSP}/+/{MKBOOTIMG}/{name}?format=TEXT", sha, gitiles=True)
    kit_sha = os.environ["KIT_COMMIT"]
    if not re.fullmatch("[0-9a-f]{40}", kit_sha):
        raise ValueError("Expected a full public kit commit")
    kit_url = "https://github.com/" + os.environ["KIT_REPOSITORY"]
    kit = project / "kit.tar.gz"
    if kit.exists():
        if digest(kit) != digest(work / "kit.tar.gz"):
            raise ValueError("Restored kit does not match the selected source revision")
    else:
        kit.hardlink_to(work / "kit.tar.gz")
    files["project/kit.tar.gz"] = dict(url=f"{kit_url}/tree/{kit_sha}", sha256=digest(kit))
    save(work / "project.json", dict(files=files, upstreams={
        "kit": dict(url=kit_url, commit=kit_sha), "builder": dict(url=BUILDER, commit=REVISION),
        "mkbootimg": dict(url=AOSP, commit=MKBOOTIMG)}))


def dpkg_rows(root):
    fields = ["Package", "Version", "Architecture", "source:Package", "source:Version", "db:Status-Status"]
    fmt = "\\t".join("${" + f + "}" for f in fields) + "\\n"
    return subprocess.check_output(["dpkg-query", "--admindir=" + str(root / "var/lib/dpkg"), "-W",
                                    "-f=" + fmt], text=True).splitlines()


def inventory(work, root, profile):
    # The container and mmdebstrap share one signed snapshot and architecture.
    import apt
    import apt_pkg
    cache = apt.Cache()
    index = apt_pkg.SourceRecords()
    project = json.loads((work / "project.json").read_text())
    files = project["files"]
    config, = root.glob("boot/config-*")
    config_dest = work / "project/kernel.config"
    config_dest.write_bytes(config.read_bytes())
    recipe = f"{BUILDER}/tree/{REVISION}/kernel"
    files["project/kernel.config"] = dict(url=recipe, sha256=digest(config_dest))
    metadata = json.loads((root / "usr/share/doc/pixel2-walleye-kernel/build-manifest.json").read_text())
    if metadata["files"][str(config.relative_to(root))]["sha256"] != files["project/kernel.config"]["sha256"]:
        raise ValueError("Installed kernel configuration differs from its build record")
    if {item["name"]: item["sha256"] for item in metadata["archives"].values()} != {
            name: sha for name, (_, sha) in KERNEL_SOURCES.items()}:
        raise ValueError("Kernel package and corresponding source revisions differ")
    packages, source_sets = {}, {}
    for line in dpkg_rows(root):
        name, version, arch, src, srcver, status = line.split("\t")
        if status != "installed" or arch not in ("arm64", "all"):
            raise ValueError(f"Unexpected package state: {name} {status} {arch}")
        if name in PACKAGES or name == "pixel2-walleye-kernel":
            if name in PACKAGES:
                filename, sha, _, _ = PACKAGES[name]
                if filename != f"{name}_{version}_{arch}.deb":
                    raise ValueError("Wrong project package version: " + name)
                url = f"{POOL}/{filename}"
                sources = ["project/" + name + ".tar.gz", "project/builder.tar.gz"]
            else:
                if version != KERNEL:
                    raise ValueError("Wrong kernel Debian revision")
                sha = KERNEL_INPUT["sha256"]
                url = files["project/debs/" + KERNEL_DEB]["url"]
                sources = ["project/" + n for n in (*KERNEL_SOURCES, "builder.tar.gz", "kernel.config")]
            origin = "builder"
        else:
            binary = cache[name].versions[version]
            url = binary.uri
            if not url.startswith(SNAPSHOT + "/pool/main/"):
                raise ValueError("Outside Debian main: " + name)
            sha, origin = binary.sha256, "debian-main"
            key = src, srcver
            if key not in source_sets:
                index.restart()
                while index.lookup(src):
                    if index.package == src and index.version == srcver:
                        break
                else:
                    raise ValueError(f"No corresponding source in snapshot: {src}={srcver}")
                paths = []
                for part in index.files:
                    path = part.path
                    if not path.startswith("pool/main/"):
                        raise ValueError("Unexpected Debian source path: " + path)
                    url_src = index.index.archive_uri(path)
                    files[path] = dict(url=url_src, sha256=part.hashes.find("SHA256").hashvalue)
                    paths.append(path)
                if not any(p.endswith(".dsc") for p in paths):
                    raise ValueError("Missing Debian source descriptor: " + src)
                source_sets[key] = sorted(paths)
            sources = source_sets[key]
        packages[name] = dict(version=version, architecture=arch, source_package=src, source_version=srcver,
                              origin=origin, binary_url=url, sha256=sha, sources=sources)
    # Only list project sources used by this profile and the common build tools.
    recipe_sources = ["project/kit.tar.gz", *["project/mkbootimg/" + p for p in MKBOOT_FILES]]
    inputs = [*recipe_sources, "project/debs/" + KERNEL_DEB]
    inputs.extend("project/debs/" + PACKAGES[n][0] for n in sorted(packages.keys() & PACKAGES.keys()))
    used = set(inputs).union(*(p["sources"] for p in packages.values()))
    manifest = dict(schema=1, profile=profile, debian_snapshot=SNAPSHOT, suite="trixie", components=["main"],
                    architecture="arm64", build_image=IMAGE, upstreams=project["upstreams"], packages=packages,
                    source_files={p: files[p] for p in sorted(used)},
                    corresponding_source={"GPL-2.0-only": packages["pixel2-walleye-kernel"]["sources"],
                                          "GPL-3.0-only": recipe_sources[:1],
                                          "BusyBox": packages["busybox-static"]["sources"]},
                    build_inputs=inputs)
    save(root / "usr/share/doc/walleye-release/source-manifest.json", manifest)
    save(work / (profile + ".json"), manifest)


def source_files(work, records):
    # Reuse HTTPS connections while keeping only one small batch on the runner.
    names = sorted(records)
    for start in range(0, len(names), 32):
        batch = names[start:start + 32]
        with tempfile.TemporaryDirectory(dir=work) as tmp:
            paths = {}
            downloads = []
            for name in batch:
                path = work / name
                if not name.startswith("project/") and not path.exists():
                    path = Path(tmp) / str(len(paths))
                    downloads.extend(["--output", path, records[name]["url"]])
                paths[name] = path
            if downloads:
                subprocess.run(["curl", "--fail-early", "--fail", "--silent", "--show-error",
                                "--parallel", "--parallel-max", "4", "--location", "--proto", "=https",
                                "--proto-redir", "=https", "--retry", "3", *downloads], check=True)
            for name, path in paths.items():
                if path.is_symlink() or not path.is_file() or digest(path) != records[name]["sha256"]:
                    raise ValueError("Wrong corresponding source: " + name)
                yield name, path
            print(f"Verified {start + len(batch)}/{len(names)} source files", flush=True)


def bundle(work, release):
    # Keep each release asset below GitHub's size limit.
    records = {}
    for profile in ("core", "console"):
        records.update(json.loads((work / (profile + ".json")).read_text())["source_files"])
    limit = 1024 ** 3
    epoch = int(os.environ["SOURCE_DATE_EPOCH"])
    members = {}
    current = None
    try:
        for name, source in source_files(work, records):
            size = source.stat().st_size
            if size >= 2 * limit - 10240:
                raise ValueError("One source file exceeds a release asset: " + name)
            if current is None or current.offset + size + 10240 > limit:
                if current is not None:
                    current.close()
                filename = f"walleye-sources-{len(members) + 1:02}.tar"
                current = tarfile.open(release / filename, "x")
                members[filename] = []
            entry = tarfile.TarInfo(name)
            entry.size, entry.mtime, entry.mode = size, epoch, 0o644
            with source.open("rb") as stream:
                current.addfile(entry, stream)
            members[filename].append(name)
    finally:
        if current is not None:
            current.close()
    save(work / "source-bundles.json", members)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("fetch", "inventory", "bundle"))
    parser.add_argument("work", type=Path)
    parser.add_argument("--root", type=Path)
    parser.add_argument("--profile", choices=("core", "console"))
    parser.add_argument("--release", type=Path)
    args = parser.parse_args()
    if args.action == "fetch":
        fetch(args.work)
    elif args.action == "inventory":
        inventory(args.work, args.root, args.profile)
    else:
        bundle(args.work, args.release)
