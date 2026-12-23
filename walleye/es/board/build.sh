#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-only
# Build on the ARM64 runner. Cross-checks may select an ARM64 compiler and binutils.
set -euo pipefail
umask 022
here=$(dirname "$(realpath "$0")")
out=${1:?Usage: build.sh OUTPUT_DIR}
export SOURCE_DATE_EPOCH=${SOURCE_DATE_EPOCH:-1795743000}
mkdir -p "$out"
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
stage=$scratch/package
cp -a "$here/files" "$stage"
install -Dm644 "$here/control" "$stage/DEBIAN/control"
install -d "$stage/usr/sbin" "$stage/usr/bin"
install -Dm644 "$here/copyright" "$stage/usr/share/doc/pixel2-walleye-base/copyright"
printf '%s\n' walleye > "$stage/etc/pixel2-server"
ln -s ../libexec/pixel2/pixel2-charge-mode "$stage/usr/bin/pixel2-charge-mode"
for name in pixel2-cellular pixel2-bluetooth; do
    ln -s ../libexec/pixel2/pixel2-radio "$stage/usr/bin/$name"
done

read -r -a compiler <<< "${CC:-cc}"
"${compiler[@]}" -O2 -s -std=c11 -Wall -Werror "$here/pixel2-kmsg-persist.c" \
    -o "$stage/usr/libexec/pixel2/pixel2-kmsg-persist"
LC_ALL=C readelf -h "$stage/usr/libexec/pixel2/pixel2-kmsg-persist" | grep -Eq 'Machine: +AArch64'
"${AS:-as}" "$here/../../public-provisioning/return-bootloader.S" -o "$scratch/reboot.o"
"${LD:-ld}" -static --build-id=none -s "$scratch/reboot.o" -o "$stage/usr/sbin/reboot-bootloader"

(
    cd "$stage"
    find etc -type f -printf '/%p\n' | LC_ALL=C sort > DEBIAN/conffiles
    find . -type d -exec chmod 0755 {} +
    find . -type f -executable -exec chmod 0755 {} +
    find . -type f ! -executable -exec chmod 0644 {} +
    find . -exec touch -h -d "@$SOURCE_DATE_EPOCH" {} +
)
dpkg-deb --root-owner-group --build "$stage" "$out/"
