#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-only
set -eu
export PATH=/bin:/sbin LC_ALL=C

status() { printf 'walleye installed: %s\n' "$*" >&2; }
fail() { status "$@"; exit 1; }

recover() {
    trap - EXIT HUP INT TERM
    for log in /dev/kmsg /newroot/dev/kmsg; do
        if [ -c "$log" ]; then
            exec 2>"$log"
            break
        fi
    done
    status "early boot failed ($1), returning to Fastboot"
    timeout -s KILL 3 sync || status 'sync did not finish'
    exec /sbin/return-bootloader
}

find_userdata() {
    # devtmpfs is available before udev creates /dev/disk/by-partlabel.
    while :; do
        rootdev=
        for entry in /sys/class/block/sd*/partition; do
            [ -f "$entry" ] || continue
            part=${entry%/partition}
            grep -Fxq PARTNAME=userdata "$part/uevent" || continue
            case "$(readlink -f "$part")" in
                */1da4000.ufshc/*) ;;
                *) continue ;;
            esac
            [ -z "$rootdev" ] || fail 'ambiguous UFS userdata partition'
            rootdev=/dev/${part##*/}
        done
        if [ -n "$rootdev" ] && [ -b "$rootdev" ]; then return; fi
        sleep 1
    done
}

mount_root() {
    mount -t sysfs sysfs /sys
    mount -t devtmpfs devtmpfs /dev
    exec 2>/dev/kmsg
    tr '\000' '\n' < /proc/device-tree/compatible | grep -Fxq google,walleye || fail 'wrong board'
    mount -t tmpfs -o mode=0755,nosuid,nodev tmpfs /run
    find_userdata
    info=$(blkid -p -o export "$rootdev") || fail 'cannot identify userdata'
    printf '%s\n' "$info" | grep -Fxq TYPE=ext4 || fail 'expected ext4'
    printf '%s\n' "$info" | grep -Fxq LABEL=pixel2-es-prod || fail 'unexpected userdata label'

    # A read-only ext4 mount can still replay the journal. Check the installer's
    # completion marker before permitting even that write to userdata.
    mount -t ext4 -o ro,noload "$rootdev" /newroot
    grep -Fxq walleye /newroot/etc/pixel2-server || fail 'wrong system image'
    grep -Exq '[ab]' /newroot/etc/walleye/installed || fail 'incomplete installation'
    umount /newroot
    mount -t ext4 -o rw,noatime,errors=remount-ro "$rootdev" /newroot
    [ "$(readlink -f /newroot/sbin/init)" = /newroot/usr/lib/systemd/systemd ] || fail 'unexpected init'
    [ -x /newroot/usr/lib/systemd/systemd ] || fail 'systemd is missing'
    read -r mode < /newroot/etc/pixel2/usb-gadget-mode
    case "$mode" in ncm|rndis) ;; *) fail 'invalid USB mode' ;; esac
    mount -t configfs configfs /sys/kernel/config
    # shellcheck disable=SC1091
    . /lib/usb-gadget.sh
    setup_usb "$mode" walleye-installed 'Pixel 2 Debian ES'

    for dir in dev sys run proc; do
        [ -d "/newroot/$dir" ] || fail "missing /$dir"
        [ ! -L "/newroot/$dir" ] || fail "redirected /$dir"
        mount --move "/$dir" "/newroot/$dir"
    done
}

if [ "${1:-}" = --mount ]; then
    mount_root
    exit 0
fi
[ "$$" -eq 1 ] || fail '/init requires PID 1'
trap 'recover "$?"' EXIT
trap 'exit 1' HUP INT TERM
mount -t proc proc /proc
# Leave time for the Debian health service to take over the PMIC watchdog.
timeout -s KILL 55 /init --mount
exec 0<>/newroot/dev/console 1>&0 2>&1
exec switch_root /newroot /sbin/init
