#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-only
# mmdebstrap customize hook. All Debian dependencies are already installed.
set -euo pipefail
root=$(realpath -e "${1:?target root}")
debs=$(realpath -e "${2:?verified packages}")
[[ "$root" != / && -x "$root/usr/bin/dpkg" && -f "$root/usr/sbin/policy-rc.d" ]]
install -d "$root/tmp/walleye"
cp "$debs"/*.deb "$root/tmp/walleye/"
# Unpack the selected local packages explicitly. A Debian package can have
# the same name and version but different build settings.
chroot "$root" /usr/bin/env SYSTEMD_OFFLINE=1 DEBIAN_FRONTEND=noninteractive /bin/sh -se <<'INSTALL'
    dpkg --unpack /tmp/walleye/*.deb
    dpkg --configure -a
    test -z "$(dpkg --audit)"
INSTALL
rm -rf -- "$root/tmp/walleye"
