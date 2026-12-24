#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-only
set -eu
export PATH=/bin:/sbin LC_ALL=C

status() { printf 'walleye livecd: %s\n' "$*" >&2; }

recover() {
    trap - EXIT HUP INT TERM
    reason="stage one exited with status $1"
    if [ "$1" -eq 137 ]; then reason="stage one killed at the ${timeout_seconds:-300}s deadline"; fi
    status "$reason; returning to bootloader"
    for log in /dev/kmsg /newroot/dev/kmsg; do
        if [ -c "$log" ]; then
            printf '<3>walleye livecd: %s, returning to bootloader\n' "$reason" > "$log" || :
            break
        fi
    done
    /sbin/return-bootloader || exec reboot -f
}

parse_cmdline() {
    usb_mode=rndis
    timeout_seconds=300
    stage2_timeout=0
    read -r cmdline < /proc/cmdline
    set -f
    for arg in $cmdline; do
        case "$arg" in
            walleye.live_usb=*) usb_mode=${arg#*=} ;;
            walleye.live_timeout=*) timeout_seconds=${arg#*=} ;;
            walleye.live_stage2_timeout=*) stage2_timeout=${arg#*=} ;;
        esac
    done
    set +f
    case "$usb_mode" in rndis|ncm) ;; *) status 'invalid walleye.live_usb'; exit 1 ;; esac
    case "$timeout_seconds" in ''|0*|*[!0-9]*) status 'invalid walleye.live_timeout'; exit 1 ;; esac
    [ "${#timeout_seconds}" -le 10 ] && [ "$timeout_seconds" -le 2147483647 ] || exit 1
    case "$stage2_timeout" in
        ''|0) stage2_timeout=0 ;;
        *[!0-9]*|0*|??????*) status 'invalid walleye.live_stage2_timeout'; exit 1 ;;
        *) if [ "$stage2_timeout" -lt 60 ] || [ "$stage2_timeout" -gt 86400 ]; then
               status 'invalid walleye.live_stage2_timeout'; exit 1
           fi ;;
    esac
}

listen() {
    mount -t sysfs sysfs /sys
    mount -t devtmpfs devtmpfs /dev
    exec 2>/dev/kmsg
    mount -t tmpfs -o mode=0755,nosuid,nodev,size=64m tmpfs /run
    mkdir /run/livecd
    mount -t configfs configfs /sys/kernel/config
    tr '\000' '\n' < /proc/device-tree/compatible | grep -Fxq google,walleye || { status 'wrong board'; exit 1; }
    # shellcheck disable=SC1091
    . /lib/usb-gadget.sh
    setup_usb "$1" walleye-livecd 'Walleye RAM LiveCD'
    # ttyGS0 is a userspace ACM port on this kernel. Mirror kernel and init
    # diagnostics there without blocking startup on a serial reader.
    cat /dev/kmsg > /dev/ttyGS0 &
    console_pid=$!
    trap 'kill "$console_pid" 2>/dev/null || :; wait "$console_pid" 2>/dev/null || :' EXIT
    status 'listening on 169.254.77.2:8099'
    nc -l -p 8099 169.254.77.2 -e /init --receive
}

prepare_image() {
    mount -t tmpfs -o "size=$1,nr_inodes=8,mode=0700,nosuid,nodev,noexec" tmpfs /mnt/live-image
}

activate_root() {
    phase 'mounting read-only SquashFS'
    mount -t squashfs -o loop,ro,nodev /mnt/live-image/rootfs.squashfs /mnt/live-ro
    phase 'mounting writable root'
    mount -t tmpfs -o "size=$1,nr_inodes=32768,mode=0700,nodev" tmpfs /mnt/live-rw
    mkdir /mnt/live-rw/upper /mnt/live-rw/work
    mount -t overlay -o lowerdir=/mnt/live-ro,upperdir=/mnt/live-rw/upper,workdir=/mnt/live-rw/work,nodev overlay /newroot

    # Resolve even absolute distro symlinks against the live root. Keep its
    # devices, proc and sysfs unmounted while applying the owner's archive.
    helper=$(mktemp -d /newroot/.livecd-XXXXXX)
    cp /bin/busybox "$helper/busybox"
    chmod 0755 "$helper/busybox"
    tool=${helper#/newroot}/busybox
    if [ "$2" -gt 0 ]; then
        phase 'extracting overlay.tar'
        # Bound the archive reader's own working memory as well as its output.
        # shellcheck disable=SC3045
        (ulimit -v 65536; exec chroot /newroot "$tool" tar -xf -) < /mnt/live-image/overlay.tar
        # livecd-transfer.sh verified this digest before activating the root.
        # shellcheck disable=SC2154
        printf '%s\n' "$overlay_sha256" > /run/livecd/owner.sha256
        rm /mnt/live-image/overlay.tar
    fi
    phase 'checking /sbin/init'
    chroot /newroot "$tool" test -f /sbin/init
    chroot /newroot "$tool" test -x /sbin/init
    if [ "$stage2_timeout" -gt 0 ]; then
        phase 'checking stage-two deadline service'
        chroot /newroot "$tool" test -f /etc/systemd/system/sysinit.target.wants/walleye-livecd-deadline.service
        chroot /newroot "$tool" test -x /usr/libexec/walleye/livecd-deadline.sh
    fi
    if chroot /newroot "$tool" test -d /var/lib/docker; then
        phase 'mounting writable Docker storage'
        [ "$3" -gt 0 ] || reject 'insufficient Docker RAM'
        chroot /newroot "$tool" mount -i -t tmpfs -o "mode=0710,size=$3,nr_inodes=32768" tmpfs /var/lib/docker
    fi
    phase 'moving live mounts into new root'
    for dir in dev proc sys run; do
        [ ! -L "/newroot/$dir" ] || reject "redirected /$dir"
        mkdir -p "/newroot/$dir"
    done
    for name in live-image live-ro live-rw; do
        mkdir "/run/livecd/$name"
        mount --move "/mnt/$name" "/run/livecd/$name"
    done
    printf '1\n' > /run/walleye-livecd
    mkdir -p /run/systemd/logind.conf.d
    cat > /run/systemd/logind.conf.d/95-walleye-livecd-powerkey.conf <<'CONF'
# SPDX-License-Identifier: GPL-3.0-only
[Login]
HandlePowerKey=reboot
CONF
    if [ "$stage2_timeout" -gt 0 ]; then
        printf '%s\n' "$stage2_timeout" > /run/walleye-livecd-stage2-timeout
        chmod 0644 /run/walleye-livecd-stage2-timeout
    fi
    # Preserve the subsecond host timestamp and elapsed USB time. GNU touch
    # parses fractions, BusyBox copies them inside the isolated RAM root.
    phase 'setting the initial clock'
    read -r now _ < /proc/uptime
    epoch=$(awk -v ms="$4" -v start="$5" -v now="$now" 'BEGIN { printf "%.3f", ms / 1000 + now - start }')
    /bin/touch -m -d "@$epoch" "$helper"
    chroot /newroot "$tool" touch -m -r "${helper#/newroot}" /usr/lib/clock-epoch
    status "initial clock: host_ms=$4 received=$5 prepared=$now epoch=$epoch"
    rm "$helper/busybox"
    rmdir "$helper"
    phase 'moving system mounts into new root'
    for dir in sys proc dev run; do mount --move "/$dir" "/newroot/$dir"; done
}

case "${1:-}" in
    --listen) listen "$2"; exit ;;
    --receive)
        exec 2>/dev/kmsg
        # nc execs a fresh shell. Read the same immutable boot options as PID 1.
        parse_cmdline
        # shellcheck disable=SC1091
        . /lib/livecd-transfer.sh
        run_receiver /run/livecd /mnt/live-image /proc/meminfo
        exit ;;
esac
[ "$$" -eq 1 ] || { status '/init requires PID 1'; exit 1; }
trap 'recover "$?"' EXIT
trap 'exit 1' HUP INT TERM
mount -t proc proc /proc
parse_cmdline
# One wall-clock deadline covers UDC discovery, accept, every read, hashing,
# mount preparation and the acknowledgement, even if a peer stalls.
timeout -s KILL "$timeout_seconds" /init --listen "$usb_mode"
exec 0<>/newroot/dev/console 1>&0 2>&0
status 'starting /sbin/init'
exec switch_root /newroot /sbin/init
