#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-only
# Prepare the clean, unbooted root. The installer commits the slot marker last.
set -eu
umask 022
root=$(realpath -e "${1:?expected a mounted installation directory}")
[ "$root" != / ]
[ "$(cat "$root/etc/pixel2-server")" = walleye ]
[ -s "$root/etc/walleye/ram-trial-id" ]
[ ! -e "$root/etc/walleye/installed" ]
[ ! -e "$root/var/lib/walleye/identity-ready" ]
[ "$(cat "$root/etc/walleye/enroll/owner")" = user ]
[ -s "$root/etc/walleye/enroll/password.hash" ]
[ -s "$root/etc/walleye/enroll/authorized_key" ]

# The RAM session protects whole UFS disks and userdata separately. The
# installed system needs write access only to the existing userdata partition.
rules=$root/etc/udev/rules.d
rm "$rules/10-walleye-live-ufs.rules"
ln -s /dev/null "$rules/10-walleye-live-storage.rules"
cat > "$rules/10-walleye-installed-ufs.rules" <<'RULES'
ACTION=="add", SUBSYSTEM=="block", ENV{DEVTYPE}=="partition", KERNELS=="1da4000.ufshc", ENV{PARTNAME}!="userdata", RUN+="/usr/sbin/blockdev --setro $devnode"
RULES
chmod 0644 "$rules/10-walleye-installed-ufs.rules"

system=$root/etc/systemd/system
rm "$root/etc/walleye/ram-trial-id" \
   "$system/sysinit.target.wants/walleye-livecd-deadline.service" \
   "$root/etc/systemd/logind.conf.d/95-walleye-livecd-powerkey.conf"

# The first boot has no clock calibration yet. Seed systemd from the install
# time, then save this phone's RTC offset at each normal shutdown.
touch "$root/usr/lib/clock-epoch"
rm "$system/swclock-offset-boot.service" "$system/swclock-offset-shutdown.service"
install -d -m 0755 "$system/swclock-offset-boot.service.d" "$system/shutdown.target.wants"
cat > "$system/swclock-offset-boot.service.d/50-walleye.conf" <<'UNIT'
[Unit]
ConditionPathExists=/var/cache/swclock-offset/offset-storage
Before=time-set.target systemd-timesyncd.service
UNIT
ln -s /usr/lib/systemd/system/swclock-offset-boot.service "$system/sysinit.target.wants/"
ln -s /usr/lib/systemd/system/swclock-offset-shutdown.service "$system/shutdown.target.wants/"
