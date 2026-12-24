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
security=${snapshot/\/archive\/debian\//\/archive\/debian-security\/}
for type in deb deb-src; do
    for suite in trixie trixie-backports trixie-security; do
        archive=$snapshot
        if [[ $suite == trixie-security ]]; then archive=$security; fi
        printf '%s [signed-by=/usr/share/keyrings/debian-archive-keyring.pgp] %s %s main\n' "$type" "$archive" "$suite"
    done
done > /etc/apt/sources.list
printf 'Acquire::Check-Valid-Until "false";\nAcquire::https::CaInfo "/run/bootstrap-ca.crt";\n' \
    > /etc/apt/apt.conf.d/99-release-snapshot
apt-get update --error-on=any
apt-get install -y --no-install-recommends ca-certificates tzdata curl binutils cpio gpg acl \
    python3-apt python3-yaml mmdebstrap squashfs-tools mkbootimg device-tree-compiler shellcheck e2fsprogs \
    bubblewrap systemd libpam-modules-bin openssl openssh-client gcc libc6-dev unzip kmod \
    make patch pkg-config libudev-dev libqrtr-dev licensecheck libwayland-bin libwayland-dev libxkbcommon-dev libpango1.0-dev scdoc
[[ $(cd "$ci" && python3 -B -c 'from release_inputs import SNAPSHOT; print(SNAPSHOT)') == "$snapshot" ]]
[[ $(cd "$ci" && python3 -B -c 'from release_inputs import IMAGE; print(IMAGE)') == "$BUILD_IMAGE" ]]
(cd "$kit" && python3 -B verification/check-public-tree.py --root /kit)
(cd "$kit" && python3 -B -m unittest discover -s release-ci/tests -p 'test_*.py')
(cd "$kit" && python3 -B -m unittest discover -s wizard/tests -p 'test_*.py')
shellcheck /kit/wvkbd/build-deb.sh "$ci"/*.sh "$ci"/board/*.sh "$ci"/diag-router/*.sh "$kit"/es/*/*.sh "$kit"/installed/*.sh
python3 -B "$ci/release_inputs.py" fetch "$work"
kernel="$work/debs/$(cd "$ci" && python3 -B -c 'from release_inputs import KERNEL_DEB; print(KERNEL_DEB)')"
dpkg-query -W -f='${Package}\t${Version}\t${Architecture}\n' > "$work/build-tools.tsv"

bash "$kit/es/board/build.sh" "$work/debs"
bash "$kit/es/desktop/build.sh" "$work/debs"
bash "$ci/diag-router/build-deb.sh" "$work/project/diag-router.tar.gz" "$work/debs"
bash /kit/wvkbd/build-deb.sh "$work/project/wvkbd.tar.gz" "$work/debs"
python3 -B "$kit/es/proxy/build-deb.py" --output-dir "$work/debs"
bash "$kit/es/proxy/build-zashboard.sh" "$work/project" "$work/debs"

root=$work/root-console
bash "$ci/assemble-open-base.sh" "$work" "$root"
python3 -B "$kit/livecd/build-livecd-artifacts.py" --output-dir "$work/livecd" \
    --kernel-deb "$kernel" --busybox-bin "$root/usr/bin/busybox" --boot-root "$root" \
    --mkbootimg "$work/project/mkbootimg/mkbootimg.py" --usb-mode "$USB_MODE" --android11
mv "$work/livecd"/walleye-{livecd-boot,installed-boot,mainline-dtbo}.img "$release/"
dest="$release/walleye-debian13-console-base.squashfs"
# The ES kernel mounts SquashFS without CONFIG_SQUASHFS_XATTR.
env -u SOURCE_DATE_EPOCH mksquashfs "$root" "$dest" -comp gzip -no-xattrs -noappend -no-progress \
    -all-time "$SOURCE_DATE_EPOCH" -mkfs-time "$SOURCE_DATE_EPOCH"
[[ $(stat -c %s "$dest") -le 1610612736 ]]
# The host can have aliases from tzdata-legacy that are missing on the phone.
chroot "$root" /usr/bin/python3 -IB -c \
    'import zoneinfo; print(*sorted(zoneinfo.available_timezones() - {"localtime"}), sep="\n")' \
    > "$work/timezones.txt"
bash "$ci/check-first-boot.sh" "$root"
rm -rf -- "$root"

tar --sort=name --mtime="@$SOURCE_DATE_EPOCH" --owner=0 --group=0 --numeric-owner \
    -C /kit -cf - walleye/{LICENSE,README.md,pixel2-linux-wizard.py,wizard,byof-firmware-extractor} \
    walleye/livecd/{COPYING,walleye-android11.dts} \
    walleye/public-provisioning/owner_overlay.py walleye/livecd/send-livecd-over-usb.py \
    | gzip -n > "$release/walleye-livecd-tools.tar.gz"
python3 -B "$ci/release_inputs.py" bundle "$work" --release "$release"
python3 -B "$ci/verify-release-clean.py" seal "$release" --work "$work" --usb-mode "$USB_MODE"
python3 -B "$ci/verify-release-clean.py" release "$release"
# Show the existing checksums so maintainers can compare two runs without
# downloading a second copy of the images and all four source volumes.
(cd "$release" && sha256sum --check --strict SHA256SUMS.txt && cat SHA256SUMS.txt)
