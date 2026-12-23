#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-only
# Entry point for the native Debian build container in build-public-release.yml.
set -euo pipefail
export LC_ALL=C TZ=UTC DEBIAN_FRONTEND=noninteractive PYTHONDONTWRITEBYTECODE=1
umask 022
kit=/kit/walleye
ci=$kit/release-ci
work=/work
release=/release
[[ $(uname -m) == aarch64 && $(dpkg --print-architecture) == arm64 ]]
grep -Fxq 'VERSION_ID="13"' /usr/lib/os-release
[[ $USB_MODE == rndis || $USB_MODE == ncm ]]
[[ $SOURCE_DATE_EPOCH =~ ^[0-9]+$ ]]
# This pinned OCI base contains apt and the Debian archive keyring before Python is installed.
snapshot=https://snapshot.debian.org/archive/debian/20261129T000000Z
rm -f /etc/apt/sources.list.d/debian.sources
printf 'deb %s trixie main\ndeb-src %s trixie main\n' "$snapshot" "$snapshot" > /etc/apt/sources.list
printf 'Acquire::Check-Valid-Until "false";\nAcquire::https::CaInfo "/run/bootstrap-ca.crt";\n' \
    > /etc/apt/apt.conf.d/99-release-snapshot
apt-get update --error-on=any
apt-get install -y --no-install-recommends ca-certificates tzdata curl build-essential dpkg-dev \
    jq git patch bc bison flex libelf-dev libssl-dev libncurses-dev cpio rsync xz-utils zstd \
    python3-apt python3-yaml mmdebstrap squashfs-tools mkbootimg device-tree-compiler kmod shellcheck \
    bubblewrap systemd libpam-modules-bin openssl ccache
[[ $(cd "$ci" && python3 -B -c 'from release_inputs import SNAPSHOT; print(SNAPSHOT)') == "$snapshot" ]]
[[ $(cd "$ci" && python3 -B -c 'from release_inputs import IMAGE; print(IMAGE)') == "$BUILD_IMAGE" ]]
(cd "$kit" && python3 -B verification/check-public-tree.py --root /kit)
(cd "$kit" && python3 -B -m unittest discover -s release-ci/tests -p 'test_*.py')
shellcheck "$ci"/{build-in-container,assemble-open-base}.sh "$ci"/board/*.sh
python3 -B "$ci/release_inputs.py" fetch "$work"
mkdir "$work/builder"
tar -xzf "$work/project/builder.tar.gz" -C "$work/builder" --strip-components=1
(
    cd "$work/builder/kernel"
    export CCACHE_DIR="$work/ccache" CCACHE_MAXSIZE=2G CCACHE_BASEDIR="$work"
    GITHUB_REPOSITORY=Mr-Metatron/pixel2-deb-builder \
    GITHUB_SHA=$(cd "$ci" && python3 -B -c 'from release_inputs import REVISION; print(REVISION)') \
        python3 -B scripts/build-es-kernel.py --native --ccache --sources "$work/project" \
        --output "$work/kernel" --jobs "$(nproc)" --build-deb
    ccache --show-stats
)
kernel=$work/debs/pixel2-walleye-kernel_6.18.64-1+esnext5.1_arm64.deb
mv "$work/kernel/artifacts/${kernel##*/}" "$kernel"
[[ $(dpkg-deb -f "$kernel" Version) == 6.18.64-1+esnext5.1 ]]
rm -rf -- "$work/kernel" "$work/builder"
dpkg-query -W -f='${Package}\t${Version}\t${Architecture}\n' > "$work/build-tools.tsv"

for profile in core console; do
    printf '::group::Assemble Debian 13 %s\n' "$profile"
    root=$work/root-$profile
    bash "$ci/assemble-open-base.sh" "$profile" "$work" "$root"
    if [[ $profile == core ]]; then
        python3 -B "$kit/livecd/build-livecd-artifacts.py" --output-dir "$work/livecd" \
            --kernel-deb "$kernel" --busybox-bin "$root/usr/bin/busybox" \
            --mkbootimg "$work/project/mkbootimg/mkbootimg.py" --usb-mode "$USB_MODE"
        mv "$work/livecd"/walleye-{livecd-boot,mainline-dtbo}.img "$release/"
    fi
    dest="$release/walleye-debian13-$profile-base.squashfs"
    # Explicit inode and superblock timestamps also cover dates earlier than the epoch.
    env -u SOURCE_DATE_EPOCH mksquashfs "$root" "$dest" -comp gzip -noappend -no-progress \
        -all-time "$SOURCE_DATE_EPOCH" -mkfs-time "$SOURCE_DATE_EPOCH"
    [[ $(stat -c %s "$dest") -le 1610612736 ]]
    rm -rf -- "$root"
    echo '::endgroup::'
done
python3 -B "$ci/release_inputs.py" bundle "$work" --release "$release"
python3 -B "$ci/verify-release-clean.py" seal "$release" --work "$work" --usb-mode "$USB_MODE"
python3 -B "$ci/verify-release-clean.py" release "$release"
(cd "$release" && sha256sum --check --strict SHA256SUMS.txt)
