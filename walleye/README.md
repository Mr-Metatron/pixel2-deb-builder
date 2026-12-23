<!-- SPDX-License-Identifier: GPL-3.0-only -->
# Google Pixel 2 Debian 13 image builds

The [ARM64 workflow](../.github/workflows/build-public-release.yml) builds two unpersonalized Debian 13 systems for the 5-inch Pixel 2 (`walleye`). Each build uses one kernel, one USB mode and one signed Debian main snapshot. Both images require local owner enrollment and device firmware for hardware that needs it. This directory contains the build tools. Keep personal overlays outside this repository.

## Build

Open **Actions → Build Pixel 2 Debian images → Run workflow**. Choose `rndis` for Windows or `ncm` for a host using CDC-NCM. A manual run with the default settings produces the `walleye-public-release` artifact. Only an explicit `publish_release` selection or a `walleye-v*` tag creates a **draft** release. Publication is a separate manual step.

The image workflow uses a [pinned ARM64 kernel package](release-ci/kernel-input.json). It downloads the exact file by GitHub release asset ID and checks its digest before starting the image container. Updating the server or console leaves the kernel unchanged. The source volumes include the package under `project/debs/` so rebuilding from the extracted volumes does not require access to the maintainer's draft.

| Output | Purpose |
| --- | --- |
| `walleye-livecd-boot.img` and `walleye-mainline-dtbo.img` | Linux 6.18.64, the USB RAM receiver and its matching board overlay |
| `walleye-debian13-core-base.squashfs` | Headless server with SSH, Docker, LXC, a hardware watchdog and low-battery protection |
| `walleye-debian13-console-base.squashfs` | Server with Sway, Waybar, touch login, an on-screen keyboard and a WebKit browser |
| `release-manifest.json` and `SHA256SUMS.txt` | Package inventories, build inputs, source references, sizes and digests |
| `walleye-sources-*.tar` | Corresponding sources, configuration, build scripts and pinned small package inputs |

RAM boot uses the selected USB mode. Public images leave the optional second-stage reboot timer disabled. A reboot follows the bootloader's selected slot. Changing a slot's DTBO can affect recovery. The files here are build outputs and require a separate, device-specific installation procedure.

## Verify a downloaded build

Extract the entire artifact into an empty `download` directory. From the repository root on Linux, run the following with Python 3.11+, `dpkg-query`, systemd, `dtc`, `fdtget`, `cpio`, `unpack_bootimg` and `unsquashfs`. The second command uses root to preserve file ownership, permissions and device nodes during temporary extraction.

```sh
(cd download && sha256sum --check --strict SHA256SUMS.txt)
sudo python3 -B walleye/release-ci/verify-release-clean.py release ./download
```

The [auditor](release-ci/verify-release-clean.py) checks both compressed images, verifies the boot payload against the installed kernel and BusyBox, checks the serial console, rejects personal identities and firmware, and matches each source member to the package inventory.

After compression, an [isolated first-boot check](release-ci/check-first-boot.sh) enrolls a temporary user in the disposable build tree, starts OpenSSH and logs in over loopback. It checks the console password with PAM. The credentials stay outside the compressed images. Testing USB connectivity, display output and touch input requires a handset.

## Sources and licenses

The [pinned inputs](release-ci/release_inputs.py) identify the kernel recipe, Linux and SMB2 sources, AOSP tools, Debian snapshot and root packages. Extract all source volumes together. The archive `project/kit.tar.gz` contains the image build directory and the workflow from the recorded commit. The container entry point is [build-in-container.sh](release-ci/build-in-container.sh).

### Rebuild from a verified download

Use a native ARM64 Linux host with Bash, Docker and jq. Start with a trusted, verified release in `download/`. The build needs network access to the signed Debian snapshot for distribution packages. It reuses the archived project packages and corresponding sources, including the kernel, without a GitHub token.

```bash
set -euo pipefail
test "$(uname -m)" = aarch64
assets=$(realpath download)
build=$(mktemp -d "$PWD/walleye-build.XXXXXXXX")
mkdir "$build"/{kit,work,release}
for volume in "$assets"/walleye-sources-*.tar; do
    tar -xf "$volume" -C "$build/work"
done
ln "$build/work/project/kit.tar.gz" "$build/work/kit.tar.gz"
tar -xzf "$build/work/kit.tar.gz" -C "$build/kit"
manifest="$assets/release-manifest.json"
KIT_COMMIT=$(jq -er '.upstreams.kit.commit' "$manifest")
KIT_REPOSITORY=$(jq -er '.upstreams.kit.url | sub("^https://github.com/"; "")' "$manifest")
SOURCE_DATE_EPOCH=$(jq -er '.source_date_epoch' "$manifest")
USB_MODE=$(jq -er '.usb_mode' "$manifest")
BUILD_IMAGE=$(jq -er '.build_image' "$manifest")
export KIT_COMMIT KIT_REPOSITORY SOURCE_DATE_EPOCH USB_MODE BUILD_IMAGE
docker run --rm --privileged --platform linux/arm64 \
    --mount "type=bind,source=$build/kit,target=/kit,readonly" \
    --mount "type=bind,source=$build/work,target=/work" \
    --mount "type=bind,source=$build/release,target=/release" \
    --mount type=bind,source=/etc/ssl/certs/ca-certificates.crt,target=/run/bootstrap-ca.crt,readonly \
    -e KIT_COMMIT -e KIT_REPOSITORY -e SOURCE_DATE_EPOCH -e USB_MODE -e BUILD_IMAGE \
    "$BUILD_IMAGE" bash /kit/walleye/release-ci/build-in-container.sh
printf 'Rebuilt files in %s/release\n' "$build"
```

### License notices

Original image build scripts and documentation are [GPL-3.0-only](LICENSE). The [return helper](public-provisioning/return-bootloader.S) retains its MIT notice. The kernel, Debian packages and [third-party assets](release-ci/board/NOTICES.md) retain their respective licenses. Distribute the matching source volumes with any published binaries.
