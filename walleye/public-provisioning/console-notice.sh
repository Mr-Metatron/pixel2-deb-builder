#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-only
# Stage-two notices must also reach the journal when no console is attached.
set -eu
printf '%s\n' "$1" >&2
for device in /dev/kmsg /dev/tty0 /dev/ttyGS0; do
    if [ -w "$device" ]; then
        # A disconnected ACM host must never hold up enrollment or reboot.
        printf '%s\n' "$1" | dd of="$device" oflag=nonblock conv=nocreat,notrunc status=none 2>/dev/null || :
    fi
done
