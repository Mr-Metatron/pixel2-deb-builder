#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-only
# Usage inside the build container: assemble-open-base.sh core|console WORK NEW_ROOT
set -euo pipefail
export LC_ALL=C TZ=UTC DEBIAN_FRONTEND=noninteractive PYTHONDONTWRITEBYTECODE=1
profile=${1:?expected core or console}
work=$(realpath -e "${2:?expected prepared inputs directory}")
root=$(realpath -m "${3:?expected new root directory}")
ci=$(dirname "$(realpath "$0")")
kit=$(dirname "$ci")
: "${SOURCE_DATE_EPOCH:?set the build timestamp}"
[[ ! -e "$root" && ! -L "$root" && $(id -u) == 0 && $(uname -m) == aarch64 ]]
[[ $(dpkg --print-architecture) == arm64 ]]
grep -Fxq 'VERSION_ID="13"' /usr/lib/os-release
mirror=$(cd "$ci" && python3 -B -c 'from release_inputs import SNAPSHOT; print(SNAPSHOT)')

packages=(
    systemd-sysv systemd-timesyncd systemd-resolved libpam-systemd udev dbus kmod procps
    locales tzdata sudo openssh-server ca-certificates iproute2 network-manager wpasupplicant
    bluez qrtr-tools rmtfs cryptsetup-bin lxc uidmap docker.io docker-cli iptables nftables
    dnsmasq-base e2fsprogs busybox-static python3
)
local_packages=(qbootctl diag-router tqftpserv swclock-offset pixel2-walleye-kernel)
case "$profile" in
    core) ;;
    console)
        packages+=(sway waybar foot greetd gtkgreet dbus-user-session libgl1-mesa-dri
                   python3-gi gir1.2-gtk-4.0 gir1.2-webkit-6.0 brightnessctl brightness-udev
                   libdrm-tests fonts-dejavu-core)
        local_packages+=(wvkbd)
        ;;
    *) echo 'Expected core or console' >&2; exit 2 ;;
esac
for name in "${local_packages[@]}"; do
    matches=("$work/debs/${name}_"*.deb)
    [[ ${#matches[@]} -eq 1 && -f ${matches[0]} ]]
    packages+=("${matches[0]}")
done
include=$(IFS=,; echo "${packages[*]}")
# Local .debs must also be visible to dpkg at their original paths inside the chroot.
mmdebstrap --mode=root --format=directory --architectures=arm64 --variant=minbase --components=main \
    --hook-dir=/usr/share/mmdebstrap/hooks/file-mirror-automount \
    --aptopt='APT::Install-Recommends "false"' --aptopt='Acquire::Check-Valid-Until "false"' \
    --include="$include" trixie "$root" "deb [signed-by=/usr/share/keyrings/debian-archive-keyring.pgp] $mirror trixie main"
# The local-file hook unmounts its input files and leaves empty mount points.
for name in "${local_packages[@]}"; do
    rm -- "$root$work/debs/${name}_"*.deb
done
rmdir --parents --ignore-fail-on-non-empty "$root$work/debs"

system="$root/etc/systemd/system"
doc="$root/usr/share/doc/walleye-release"
install -d "$doc" "$root/usr/libexec/walleye" "$root/etc/walleye" "$root/etc/pixel2" \
    "$system" "$root/etc/systemd/system.conf.d" "$root/etc/systemd/network" "$root/etc/NetworkManager/conf.d" \
    "$root/etc/systemd/system-generators" "$root/usr/lib/firmware"
install -m644 "$kit/LICENSE" "$doc/copyright"
install -m644 "$ci/board/NOTICES.md" "$doc/NOTICES.md"
install -m755 "$kit/public-provisioning/first-boot-identity.sh" "$root/usr/libexec/walleye/"
install -m644 "$kit/public-provisioning/walleye-first-boot.service" "$system/"
# The owner's overlay assigns a unique controller address in ExecStartPost, before BlueZ starts.
install -m644 "$ci/board/pixel2-bluetooth.service" "$system/"
bash "$ci/board/install-radio.sh" "$root"
install -d "$root/etc/modprobe.d"
printf 'blacklist hci_uart\n' > "$root/etc/modprobe.d/90-walleye-bluetooth.conf"
sh "$ci/board/install-stage2-recovery.sh" "$root"
install -m755 "$ci/board/usb-gadget.sh" "$root/usr/libexec/walleye/"
install -m755 "$ci/board/battery_ups_guard.py" "$root/usr/libexec/walleye/"
printf '%s\n' "${USB_MODE:?select rndis or ncm}" > "$root/etc/pixel2/usb-gadget-mode"
cat > "$system/walleye-usb.service" <<'UNIT'
# SPDX-License-Identifier: GPL-3.0-only
[Unit]
Description=Set up walleye USB networking
Requires=sys-kernel-config.mount sys-class-udc-a800000.usb.device
After=sys-kernel-config.mount sys-class-udc-a800000.usb.device
Before=network.target
[Service]
Type=oneshot
ExecStart=/usr/libexec/walleye/usb-gadget.sh
RemainAfterExit=yes
[Install]
WantedBy=multi-user.target
UNIT
install -d "$root/etc/udev/rules.d"
cat > "$root/etc/udev/rules.d/80-walleye-usb.rules" <<'RULES'
# SPDX-License-Identifier: GPL-3.0-only
SUBSYSTEM=="udc", KERNEL=="a800000.usb", TAG+="systemd", ENV{SYSTEMD_ALIAS}+="/sys/class/udc/%k"
RULES
cat > "$root/etc/systemd/network/10-walleye-usb.link" <<'CONF'
# SPDX-License-Identifier: GPL-3.0-only
[Match]
OriginalName=usb0
[Link]
NamePolicy=keep
MACAddressPolicy=none
CONF
cat > "$root/etc/NetworkManager/conf.d/90-walleye-usb.conf" <<'CONF'
# SPDX-License-Identifier: GPL-3.0-only
[device-walleye-usb]
match-device=interface-name:usb0
managed=0
CONF
cat > "$root/etc/battery-ups-guard.conf" <<'CONF'
# SPDX-License-Identifier: GPL-3.0-only
BATTERY_SUPPLY=bms
AC_SUPPLIES=pmi8998-charger
STATUS_SUPPLY=pmi8998-charger
TYPEC_PORT=port0
ACTION=shutdown
GRACE_SECONDS=60
LOW_SOC=20
LOW_VOLTAGE_MV=3480
LOW_SAMPLES=2
RUNTIMES=docker lxc
LUKS_TARGETS=
CONF
cat > "$system/walleye-ups.service" <<'UNIT'
# SPDX-License-Identifier: GPL-3.0-only
[Unit]
Description=Shut down on sustained loss of power and low battery
After=local-fs.target
[Service]
Type=exec
ExecStart=/usr/libexec/walleye/battery_ups_guard.py
RuntimeDirectory=battery-ups-guard
RuntimeDirectoryMode=0700
RuntimeDirectoryPreserve=restart
UMask=0077
Restart=on-failure
RestartSec=15
[Install]
WantedBy=multi-user.target
UNIT
chroot "$root" /usr/libexec/walleye/battery_ups_guard.py --check-config
cat > "$root/etc/systemd/system.conf.d/90-walleye-watchdog.conf" <<'CONF'
# SPDX-License-Identifier: GPL-3.0-only
[Manager]
WatchdogDevice=/dev/watchdog0
RuntimeWatchdogSec=30s
RebootWatchdogSec=30s
CONF

# The RAM receiver moves its existing USB and Docker mounts across switch_root.
# PID 1 can supervise either an OverlayFS root or a separately installed ext4 root.
: > "$root/etc/fstab"
ln -s /dev/null "$root/etc/systemd/system-generators/systemd-gpt-auto-generator"
install -d -m710 "$root/var/lib/docker"
install -d "$root/etc/systemd/logind.conf.d"
cat > "$root/etc/systemd/logind.conf.d/90-walleye-server.conf" <<'CONF'
# SPDX-License-Identifier: GPL-3.0-only
[Login]
HandlePowerKey=ignore
IdleAction=ignore
CONF
systemctl --root="$root" mask sleep.target suspend.target hibernate.target hybrid-sleep.target
login_units=(ssh.service ssh@.service)
display_units=()
target=multi-user.target
if [[ $profile == console ]]; then
    bash "$ci/board/install-console.sh" "$root"
    systemctl --root="$root" enable greetd.service
    login_units+=(greetd.service)
    display_units=(greetd.service walleye-graphics.service)
    target=graphical.target
fi
for unit in "${login_units[@]}"; do
    install -d "$system/$unit.d"
    cat > "$system/$unit.d/95-walleye-identity.conf" <<'UNIT'
# SPDX-License-Identifier: GPL-3.0-only
[Unit]
Requires=walleye-first-boot.service
After=walleye-first-boot.service
UNIT
done
systemctl --root="$root" enable walleye-first-boot.service walleye-usb.service walleye-ups.service \
    NetworkManager.service systemd-resolved.service ssh.service docker.service
systemctl --root="$root" set-default "$target"
systemd-analyze --root="$root" --generators=no --man=no --recursive-errors=no verify \
    walleye-first-boot.service walleye-usb.service walleye-ups.service walleye-livecd-deadline.service \
    pixel2-bluetooth.service bluetooth.service ssh.service docker.service walleye-modem.service "${display_units[@]}"

# Fresh installations create these only from the individual owner's overlay and entropy.
rm -f -- "$root"/etc/ssh/ssh_host_*_key* "$root/etc/machine-id" "$root/var/lib/dbus/machine-id" \
    "$root/var/lib/systemd/random-seed" "$root/var/lib/systemd/credential.secret" \
    "$root/var/lib/urandom/random-seed" "$root/etc/resolv.conf" "$root/etc/hostname" \
    "$root/etc/ssl/private/ssl-cert-snakeoil.key" "$root/etc/ssl/certs/ssl-cert-snakeoil.pem"
ln -s ../run/systemd/resolve/stub-resolv.conf "$root/etc/resolv.conf"
printf 'walleye\n' > "$root/etc/hostname"
printf '127.0.0.1 localhost\n127.0.1.1 walleye\n::1 localhost\n' > "$root/etc/hosts"
rm -f -- "$root"/etc/{passwd,group,shadow,gshadow}- "$root/var/cache/ldconfig/aux-cache"
# Account creation dates depend on the builder clock. All release accounts are locked.
epoch_day=$((SOURCE_DATE_EPOCH / 86400))
sed -i -E "s/^([^:]+:[^:]*:)[0-9]+:/\\1$epoch_day:/" "$root/etc/shadow"
find "$root/var/cache/apt" "$root/var/lib/apt/lists" "$root/var/log" -type f -delete
# SquashFS cannot store POSIX ACLs. Debian's systemd.conf reinstates these
# journal permissions on the writable layer during boot.
setfacl -bk "$root/var/log/journal"
find "$root/usr" -type f -name '*.pyc' -delete
if [[ -d "$root/var/cache/fontconfig" ]]; then find "$root/var/cache/fontconfig" -type f -delete; fi
# The frozen snapshot identifies this build. Installed owners receive current Debian main updates.
rm "$root/etc/apt/apt.conf.d/99mmdebstrap"
# The image timestamp is a lower bound for machines without a network or a set RTC.
touch -d "@$SOURCE_DATE_EPOCH" "$root/usr/lib/clock-epoch"
cat > "$root/etc/apt/sources.list" <<'APT'
deb https://deb.debian.org/debian trixie main
deb https://deb.debian.org/debian-security trixie-security main
APT
python3 -B "$ci/release_inputs.py" inventory "$work" --root "$root" --profile "$profile"
python3 -B "$ci/verify-release-clean.py" root "$root" --profile "$profile"
