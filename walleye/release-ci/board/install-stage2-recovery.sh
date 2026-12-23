#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-only
# Use the existing ES USB gadget for authenticated serial login.
set -eu
root=$(realpath -e "${1:?expected an unbooted root}")
[ "$root" != / ]
board=$(dirname "$(realpath "$0")")
system=$root/etc/systemd/system
helpers=$root/usr/libexec/walleye
dropin=$system/serial-getty@ttyGS0.service.d
install -d "$helpers" "$dropin"
install -m755 "$board/livecd-deadline.sh" "$board/../../public-provisioning/console-notice.sh" "$helpers/"
install -m644 "$board/walleye-livecd-deadline.service" "$system/"
cat > "$dropin/95-walleye-serial.conf" <<'UNIT'
# SPDX-License-Identifier: GPL-3.0-only
[Unit]
Wants=walleye-first-boot.service
After=walleye-first-boot.service pixel2-usb.service

[Service]
ImportCredential=
UNIT
systemctl --root="$root" enable serial-getty@ttyGS0.service walleye-livecd-deadline.service
