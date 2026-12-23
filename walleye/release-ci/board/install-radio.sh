#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-only
set -euo pipefail
root=$(realpath -e "${1:?unbooted root required}")
[[ $root != / ]]
board=$(dirname "$(realpath "$0")")
system="$root/etc/systemd/system"
install -d "$root/usr/libexec/walleye" "$system"
# The kernel owns the QRTR nameservice. Leave persist unmounted and let
# walleye-modem start the radio only after both local QRTR services register.
systemctl --root="$root" mask qrtr-ns.service tqftpserv-populate-readwrite.service
install -m755 "$board/"{modem.py,rmtfs-shadow.sh} "$root/usr/libexec/walleye/"
install -m644 "$board/"walleye-{modem,diag}.service "$system/"
install -d "$system/rmtfs.service.d"
cat > "$system/rmtfs.service.d/50-walleye.conf" <<'UNIT'
# SPDX-License-Identifier: GPL-3.0-only
[Service]
RuntimeDirectory=walleye-rmtfs
RuntimeDirectoryMode=0700
UMask=0077
ExecStartPre=/usr/libexec/walleye/rmtfs-shadow.sh
ExecStart=
ExecStart=/usr/bin/rmtfs -o /run/walleye-rmtfs
UNIT
systemctl --root="$root" enable walleye-modem.service
