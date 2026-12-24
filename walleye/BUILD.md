# Build the Debian ES trial and installer

The manual **Build Pixel 2 ES LiveCD** workflow runs on a native ARM64 runner. Its default output is a workflow artifact. Selecting `publish_release` or pushing a `walleye-v*` tag also creates a draft. A maintainer publishes separately.

The kernel input job retrieves the pinned package and verifies it before handing it to a read-only build job. This package and its build recipe also travel in the source volumes. Changing the desktop does not require rebuilding the kernel.

The image builder compiles the on-screen keyboard on ARM64 from the pinned wvkbd 0.21 source in `project/wvkbd.tar.gz`. The corresponding `project/kit.tar.gz` contains `wvkbd/build-deb.sh`, the Pixel 2 layouts and `patches/wvkbd-pixel2.patch`. The standalone package workflow uses the same recipe. Both builds release Shift when a shifted symbol key is lifted. The independent lock-screen keyboard uses the shared layout and inserts characters directly.

The [Debian software list](release-ci/debian-packages.txt) pins the base, security updates and Mesa backports. The container and target use the same signed snapshot. [Package inputs](release-ci/package-inputs.json) record the third-party artifacts. [Go inputs](release-ci/go-inputs.json) identify the module archives for sing-box and Compose. Two of these archives omit upstream Windows executables. Their entries record both the original digest and the filtered contents. The Cronet module includes ARM64 libraries and is accompanied by the matching upstream source revision. The project keeps prebuilt upstream inputs such as Docker CE and its plugins. The archive supports image assembly from those inputs, without claiming a byte-identical from-source build of each third-party binary.

Before enrollment, the native builder asks the image's [Python time zone library](https://docs.python.org/3/library/zoneinfo.html#zoneinfo.available_timezones) for its installed zone names. The release manifest excludes `localtime`, which points back to the owner setting. The release audit reads every listed zone from the extracted phone image. The wizard checks this list before prompting for a password or unpacking firmware. The computer may have a different version of tzdata.

The first-login test creates a fresh owner and SSH keys in a disposable tree after compression. It checks PAM and signs in over loopback in an isolated namespace. A separate audit extracts the final system, checks the kernel, USB mode, privacy and package inventory, and compares the owner tools with the archived source.

To compare two builds, use the same commit, kernel input and USB mode. The ARM64 build step prints the verified `SHA256SUMS.txt` before uploading. Compare the filenames and digests in the two logs. The workflow run numbers and the outer GitHub artifact archives are outside this comparison.

## Android 11 board overlay

The original ES v1.0 archive requires a slot prepared for mainline Linux. Builds with `android_trial` set to `RP1A.201005.004.A1` in the release manifest also include a binding tree for the factory Android 11 bootloader. This is an experimental RAM boot path. A successful build cannot confirm the phone will enter Linux and return to Android.

The [binding source](livecd/walleye-android11.dts) uses the paths from the [MSM8998 v2.1 base](https://android.googlesource.com/kernel/msm/+/52750b8f2138c6e15cdd6c54ac8d2929ee696b95/arch/arm/boot/dts/qcom/msm8998-v2.1-soc.dts) named by the two [walleye board overlays](https://android.googlesource.com/kernel/msm/+/52750b8f2138c6e15cdd6c54ac8d2929ee696b95/arch/arm64/boot/dts/htc/) in the [Android board table](https://android.googlesource.com/kernel/msm/+/52750b8f2138c6e15cdd6c54ac8d2929ee696b95/arch/arm64/boot/dts/dtboimg.cfg). The 138 labels form the union of the external references for board ID 444, revisions 0, 1, 2, 3, 4 and 0x80. The DTS is covered by [GPL-2.0-only](livecd/COPYING).

`build-livecd-artifacts.py --android11` applies these bindings under the disabled `/android-bootloader` node of the RAM image. The bootloader can apply its normal overlay there, leaving the mainline nodes, memory reservations and device references in place. The release audit repeats this step from the kernel package's DTB and compares the complete kernel payload. The on-device DTBO partitions stay intact. No Google factory images are needed for this build.

## Installed system

A manifest with `installation` set to `userdata-ext4-v1` includes a separate `walleye-installed-boot.img`. Both boot images carry the same kernel and Android 11-compatible DTB. The installed initramfs selects the internal UFS userdata partition, checks its label and installed marker read-only and then mounts ext4. The host wizard and phone-local writer use the same verified SquashFS as the trial. No owner archive, Google image or private key belongs in a public build.

The build verifies both ramdisks and their packaged ARM64 binaries. This does not exercise a physical first install or restore. See the [owner guide](wizard/README.md#install-on-the-phone) for the hardware boundary.

## USB transfer and offline clock

Use one release for both the RAM boot image and the sender. Protocol `WALLEYE-LIVE/3` includes the computer's UTC time in milliseconds in the fixed-length header. The phone reports receipt, verification and startup separately. Just before handoff, it adds the elapsed time from `/proc/uptime` and updates systemd's clock epoch in the RAM overlay. Debian's `touch` preserves the fractional seconds. This sets an initial offline time. Network time synchronization remains independent.

When Windows owns the USB adapter, the wizard reads Windows UTC at the end of the route check and adds the raw elapsed time until the socket connects. This avoids clock adjustments inside WSL. With native Linux USB it reads Linux UTC at the time of sending.

The boot image contains Debian's ARM64 GNU `sha256sum` and its runtime libraries, taken from the same pinned packages as the console. The receiver checks both files before mounting the USB payload. The release audit compares the embedded binaries with the corresponding files from Debian, and the native build starts the verifier with only the unpacked initial filesystem available.

## Verify an entire release

Use the source checkout for the same build revision on Linux with Python 3.11+, dpkg, systemd, device-tree-compiler, cpio, unpack_bootimg and squashfs-tools installed. Only verify trusted artifacts as root. The auditor needs to preserve package file ownership and device nodes.

```sh
(cd download && sha256sum --check --strict SHA256SUMS.txt)
sudo unshare --net -- python3 -B walleye/release-ci/verify-release-clean.py release ./download
```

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
