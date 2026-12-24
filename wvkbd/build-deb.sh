#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-only
# Both native ARM64 workflows use the same source, keymaps and patches.
set -euo pipefail
umask 022
here=$(dirname "$(realpath "$0")")
archive=$(realpath -e "${1:?verified wvkbd source archive}")
out=$(realpath -e "${2:?deb output directory}")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
dir="$work/src"
pkg="$work/pkg"
mkdir "$dir" "$pkg"
tar -xzf "$archive" -C "$dir" --strip-components=1
install -m 0644 "$here"/{config.pixel2.h,layout.pixel2.h,login-keys.h} "$dir/"
cp "$dir/keymap.deskintl.h" "$dir/keymap.pixel2.h"
patch --batch --fuzz=0 -d "$dir" -p1 < "$here/../patches/wvkbd-pixel2.patch"

# Debug info must not embed a different temporary directory on every build.
for layout in mobintl pixel2; do
    make -C "$dir" LAYOUT="$layout" "build-$layout/config.h"
    make -C "$dir" -j"$(nproc)" LAYOUT="$layout" CC="gcc -ffile-prefix-map=$dir=/usr/src/wvkbd" \
        PREFIX=/usr DESTDIR="$pkg" install
done

keyboard="$pkg/usr/bin/wvkbd-pixel2"
[[ $("$keyboard" -l login,login_special --list-layers) == $'login\nlogin_special' ]]
[[ $("$keyboard" -l full,special --list-layers) == $'full\nspecial' ]]
[[ $("$keyboard" -l full,special --layers full,special \
    --landscape-layers full,special -H 250 -L 150 --hidden --no-popup \
    --bg 000000 --fg 222222 --fg-sp 333333 --press 444444 --press-sp 555555 \
    --text ffffff --text-sp eeeeee --list-layers) == $'full\nspecial' ]]
install -Dm 0644 "$dir/COPYING" "$pkg/usr/share/doc/wvkbd/copyright"
install -m 0644 "$dir/LICENSE" "$dir/COPYING_WESTON" "$pkg/usr/share/doc/wvkbd/"
install -d "$pkg/DEBIAN"
cat > "$pkg/DEBIAN/control" <<CONTROL
Package: wvkbd
Version: 0.21-4
Section: utils
Priority: optional
Architecture: $(dpkg --print-architecture)
Installed-Size: $(du --apparent-size -sk "$pkg" | cut -f1)
Maintainer: pixel2-deb-builder <noreply@github.com>
Depends: libc6, libcairo2, libpango-1.0-0, libpangocairo-1.0-0, libwayland-client0, libxkbcommon0
Description: Wayland on-screen keyboard with mobintl, terminal and login layouts
CONTROL
dpkg-deb --root-owner-group --build "$pkg" "$out"
