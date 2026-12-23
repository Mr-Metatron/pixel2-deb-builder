#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-only
# Use upstream's no-fonts build. Only the two openly licensed flag subsets remain.
set -euo pipefail
source_dir=$(realpath -e "${1:?verified source directory}")
out=$(realpath -e "${2:?deb output directory}")
root=$(mktemp -d)
trap 'rm -rf -- "$root"' EXIT
doc="$root/usr/share/doc/zashboard-static"
web="$root/usr/share/pixel2-proxy/zashboard"
install -d "$root/DEBIAN" "$doc" "$(dirname "$web")"
unzip -q "$source_dir/zashboard-3.30.0-no-fonts.zip" -d "$root"
mv "$root/dist" "$web"
test -s "$web/index.html"
test -s "$web/THIRD_PARTY_NOTICES.md"
tar -xOzf "$source_dir/zashboard-3.30.0.tar.gz" --wildcards --no-wildcards-match-slash '*/LICENSE' > "$doc/copyright"
test -s "$doc/copyright"
cat >> "$doc/copyright" <<'NOTICES'

Zashboard v3.30.0, dist-no-fonts (https://github.com/Zephyruso/zashboard).
See THIRD_PARTY_NOTICES.md for bundled artwork, data and application libraries.
Noto Color Emoji Flags, Copyright 2022 Google Inc. (SIL Open Font License 1.1).
Twemoji artwork by Twitter, Inc. and other contributors, licensed under CC BY 4.0
(https://creativecommons.org/licenses/by/4.0/). Flag subset in WOFF2 format
via Mozilla twemoji-colr 0.7.0 (https://github.com/mozilla/twemoji-colr/tree/v0.7.0).
NOTICES
install -m644 "$web/THIRD_PARTY_NOTICES.md" "$source_dir/NotoEmoji-2.047-OFL.txt" \
    "$source_dir/Twemoji-0.7.0-LICENSE.md" "$doc/"
cat > "$root/DEBIAN/control" <<'CONTROL'
Package: zashboard-static
Version: 3.30.0-3
Architecture: all
Section: web
Priority: optional
Maintainer: Pixel 2 Linux project <noreply@localhost>
Description: Zashboard web assets for the Pixel 2 local proxy controller
 Uses system text fonts and includes the upstream flag subsets.
CONTROL
chmod 0755 "$root"
dpkg-deb --root-owner-group --build "$root" "$out"
