#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-only
# Use one recipe for the standalone ARM64 test and the image build.
set -euo pipefail
umask 022
here=$(dirname "$(realpath "$0")")
archive=$(realpath -e "${1:?verified diag source archive}")
out=$(realpath -e "${2:?deb output directory}")
test "$(dpkg --print-architecture)" = arm64
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
dir="$work/src"
pkg="$work/pkg"
mkdir "$dir"
tar -xzf "$archive" -C "$dir" --strip-components=1
patch --batch --forward --fuzz=0 -d "$dir" -p1 < "$here/feature-mask.patch"
install -d "$pkg/usr/share/doc/diag-router" "$pkg/DEBIAN"
(
    cd "$dir"
    printf '%s\n\n' 'Upstream source: https://github.com/linux-msm/diag/tree/23c12c167e93215853af4e59c021551767f6fec8'
    licensecheck --copyright --recursive .
    cat LICENSE
) > "$pkg/usr/share/doc/diag-router/copyright"
make -C "$dir" -j"$(nproc)" CC="gcc -ffile-prefix-map=$dir=/usr/src/diag-router" prefix=/usr
make -C "$dir" prefix=/usr DESTDIR="$pkg" install
cat > "$pkg/DEBIAN/control" <<CONTROL
Package: diag-router
Version: 0.4.0+git.23c12c1-3
Section: utils
Priority: optional
Architecture: arm64
Installed-Size: $(du --apparent-size -sk "$pkg" | cut -f1)
Maintainer: pixel2-deb-builder <noreply@github.com>
Depends: libc6, libudev1, libqrtr1
Description: Qualcomm DIAG router daemon and utilities
CONTROL
dpkg-deb --root-owner-group --build "$pkg" "$out"
