#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-only
set -eu

# Give the modem complete RAM copies. Only this helper opens block devices,
# and only as inputs. The daemon gets a private directory of regular files.
dir=/run/walleye-rmtfs
test "$(findmnt -nro FSTYPE -T "$dir")" = tmpfs
for pair in modemst1:modem_fs1 modemst2:modem_fs2 fsg:modem_fsg fsc:modem_fsc; do
    device=/dev/disk/by-partlabel/${pair%:*}
    file=$dir/${pair#*:}
    udevadm wait --timeout=12 "$device"
    size=$(blockdev --getsize64 "$device")
    test "$size" -gt 0
    dd if="$device" of="$file" bs=128K status=none
    test "$(stat -c %s "$file")" = "$size"
done
