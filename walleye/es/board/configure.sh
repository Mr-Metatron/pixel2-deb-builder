#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-only
# Configure the unpacked ARM64 LiveCD after package installation.
set -euo pipefail
root=$(realpath -e "${1:?Usage: configure.sh ROOT}")
[[ "$root" != / && -x "$root/usr/libexec/pixel2/pixel2-root-check" ]]
system=$root/etc/systemd/system
export SYSTEMCTL_SKIP_SYSV=1

# The mainline kernel verifies the upstream signature. Keep the device's
# own regulatory domain instead of selecting a region during image assembly.
update-alternatives --root "$root" --set regulatory.db /lib/firmware/regulatory.db-upstream

# The RAM receiver creates a dedicated tmpfs mount only when this directory exists.
install -d -m 0710 "$root/var/lib/docker"
install -d "$root/etc/systemd/logind.conf.d" "$system"
# Keep Sway's display toggle on short presses while the separate trial timer runs.
ln -s /dev/null "$root/etc/systemd/logind.conf.d/95-walleye-livecd-powerkey.conf"
# Reserve the original unprivileged LXC guest mapping in this clean image.
for file in "$root/etc/subuid" "$root/etc/subgid"; do
    if ! grep -qx 'root:100000:65536' "$file"; then
        awk -F: '$2 < 165536 && ($2 + $3) > 100000 {exit 1}' "$file"
        printf '%s\n' 'root:100000:65536' >> "$file"
    fi
done

# Never access persistent modem files, trim storage or suspend the server.
systemctl --root="$root" mask sleep.target suspend.target hibernate.target hybrid-sleep.target \
    suspend-then-hibernate.target qrtr-ns.service tqftpserv-populate-readwrite.service \
    swclock-offset-boot.service swclock-offset-shutdown.service fstrim.timer fstrim.service \
    NetworkManager-wait-online.service systemd-networkd-wait-online.service ssh.socket
systemctl --root="$root" disable ModemManager.service bluetooth.service
systemctl --root="$root" enable NetworkManager.service systemd-resolved.service ssh.service \
    docker.service lxc.service lxc-net.service rmtfs.service tqftpserv.service \
    pixel2-health.service pixel2-charge-shutdown.service pixel2-slot-check.service \
    pixel2-kmsg-persist.service pixel2-diag.service pixel2-mss.service pixel2-regdom.service \
    pixel2-graphics.service pixel2-cpufreq.service pixel2-usb.service pixel2-usb-net.service \
    pixel2-usb-typec.service pixel2-ups-guard.timer
