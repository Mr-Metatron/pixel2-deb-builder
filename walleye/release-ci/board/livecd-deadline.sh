#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-only
set -eu

valid_seconds() {
    case "$1" in ''|0*|*[!0-9]*|??????*) return 1 ;; esac
    [ "$1" -ge 60 ] && [ "$1" -le 86400 ]
}

uptime_seconds() {
    read -r uptime _ < /proc/uptime
    printf '%s\n' "${uptime%%.*}"
}

seconds=$(cat /run/walleye-livecd-stage2-timeout)
valid_seconds "$seconds" || { echo 'Invalid initial LiveCD stage-two timeout (expected 60..86400)' >&2; exit 1; }
now=$(uptime_seconds)
deadline=$((now + seconds))
control=/run/walleye-livecd-deadline
invalid=no
while :; do
    if [ -f "$control" ] && value=$(cat "$control"); then
        case "$value" in 0|cancel|disarm) echo 'LiveCD stage-two deadline disarmed' >&2; exit 0 ;; esac
        if valid_seconds "$value"; then
            # An absolute uptime stays fixed while the control file is present.
            deadline=$value
            invalid=no
        elif [ "$invalid" = no ]; then
            echo 'Invalid LiveCD deadline update; keeping the armed deadline' >&2
            invalid=yes
        fi
    fi
    now=$(uptime_seconds)
    [ "$now" -lt "$deadline" ] || break
    sleep 1
done

/usr/libexec/walleye/console-notice.sh 'Walleye LiveCD stage-two deadline reached. Rebooting now.' || :
sync
timeout -k 1 5 systemctl --no-block reboot || :
sleep 5
exec reboot -f
