#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-only
# Run on the native ARM64 builder. The image never sees an owner's files.
set -euo pipefail
work=$(realpath -e "${1:?build directory}")
root=$(realpath -m "${2:?fresh root}")
ci=$(dirname "$(realpath "$0")")
kit=$(dirname "$ci")
[[ ! -e "$root" && ! -L "$root" && $(id -u) == 0 && $(uname -m) == aarch64 ]]
[[ $(dpkg --print-architecture) == arm64 ]]
grep -Fxq 'VERSION_ID="13"' /usr/lib/os-release
mapfile -t packages < "$ci/debian-packages.txt"
include=$(IFS=,; echo "${packages[*]}")
# Reuse the build container's authenticated indexes and pin every target version,
# including the selected Mesa backports and WebKit security updates.
mmdebstrap --mode=root --format=directory --architectures=arm64 --variant=minbase --components=main \
    --aptopt='APT::Install-Recommends "false"' --aptopt='Acquire::Check-Valid-Until "false"' \
    --include="$include" --customize-hook="bash '$ci/install-project.sh' \"\$1\" '$work/debs'" \
    trixie "$root" /etc/apt/sources.list

system="$root/etc/systemd/system"
doc="$root/usr/share/doc/walleye-release"
install -d "$doc" "$root/usr/libexec/walleye" "$root/etc/walleye" "$root/etc/pixel2" "$system"
install -m644 "$kit/LICENSE" "$doc/copyright"
install -m644 "$ci/board/NOTICES.md" "$doc/NOTICES.md"
python3 -B "$ci/install-notices.py" "$work/project" "$root"
install -m755 "$kit/public-provisioning/first-boot-identity.sh" "$root/usr/libexec/walleye/"
install -m644 "$kit/public-provisioning/walleye-first-boot.service" "$system/"
bash "$kit/es/board/configure.sh" "$root"
sh "$ci/board/install-stage2-recovery.sh" "$root"
install -Dm755 "$kit/installer/deploy.py" "$root/usr/libexec/walleye/installer/deploy.py"
install -Dm755 "$kit/installed/configure.sh" "$root/usr/libexec/walleye/installed/configure.sh"
printf '%s\n' "${USB_MODE:?select rndis or ncm}" > "$root/etc/pixel2/usb-gadget-mode"
: > "$root/etc/fstab"
install -d "$root/etc/systemd/system-generators"
for generator in systemd-fstab-generator systemd-cryptsetup-generator systemd-gpt-auto-generator; do
    ln -s /dev/null "$root/etc/systemd/system-generators/$generator"
done
for unit in ssh.service ssh@.service greetd.service pixel2-proxy-webui.service pixel2-control-centerd.service; do
    install -d "$system/$unit.d"
    cat > "$system/$unit.d/95-walleye-identity.conf" <<'UNIT'
[Unit]
Requires=walleye-first-boot.service
After=walleye-first-boot.service
UNIT
done
install -d "$system/walleye-first-boot.service.d"
cat > "$system/walleye-first-boot.service.d/90-livecd.conf" <<'UNIT'
[Service]
ExecStartPost=/usr/bin/pixel2-proxy-ctl init
UNIT
export SYSTEMCTL_SKIP_SYSV=1
systemctl --root="$root" enable walleye-first-boot.service greetd.service pixel2-control-centerd.service \
    pixel2-proxy-webui.service
systemctl --root="$root" set-default graphical.target
systemd-analyze --root="$root" --generators=no --man=no --recursive-errors=no verify \
    walleye-first-boot.service walleye-livecd-deadline.service serial-getty@ttyGS0.service \
    ssh.service pixel2-root-check.service pixel2-slot-check.service pixel2-health.service \
    pixel2-usb.service pixel2-usb-net.service pixel2-mss.service pixel2-graphics.service \
    pixel2-control-centerd.service pixel2-proxy-webui.service greetd.service docker.service lxc-net.service

rm -f -- "$root"/etc/ssh/ssh_host_*_key* "$root/etc/machine-id" "$root/var/lib/dbus/machine-id" \
    "$root/var/lib/systemd/random-seed" "$root/var/lib/systemd/credential.secret" \
    "$root/var/lib/urandom/random-seed" "$root/etc/resolv.conf" "$root/etc/.resolv.conf.systemd-resolved.bak" \
    "$root/etc/hostname" \
    "$root/etc/ssl/private/ssl-cert-snakeoil.key" "$root/etc/ssl/certs/ssl-cert-snakeoil.pem" \
    "$root/etc/localtime" "$root/etc/timezone"
ln -s ../run/systemd/resolve/stub-resolv.conf "$root/etc/resolv.conf"
printf 'walleye-server\n' > "$root/etc/hostname"
printf '127.0.0.1 localhost\n127.0.1.1 walleye-server\n::1 localhost\n' > "$root/etc/hosts"
rm -f -- "$root"/etc/{passwd,group,shadow,gshadow}- "$root/var/cache/ldconfig/aux-cache"
epoch_day=$((SOURCE_DATE_EPOCH / 86400))
sed -i -E "s/^([^:]+:[^:]*:)[0-9]+:/\\1$epoch_day:/" "$root/etc/shadow"
find "$root/var/cache/apt" "$root/var/lib/apt/lists" "$root/var/log" -type f -delete
setfacl -bk "$root/var/log/journal"
find "$root/usr" -type f -name '*.pyc' -delete
# First-login clients share Python and GObject bindings on a read-only image.
# Match mksquashfs -all-time so Python accepts the bytecode after packaging.
modules=(/usr/lib/python3.13 /usr/lib/python3/dist-packages/gi)
for path in "${modules[@]}"; do
    find "$root$path" -type f -name '*.py' -exec touch -d "@$SOURCE_DATE_EPOCH" {} +
done
chroot "$root" /usr/bin/python3 -IB -m compileall -q --invalidation-mode timestamp "${modules[@]}"
find "$root/var/cache/fontconfig" -type f -delete
rm "$root/etc/apt/apt.conf.d/99mmdebstrap"
touch -d "@$SOURCE_DATE_EPOCH" "$root/usr/lib/clock-epoch"
cat > "$root/etc/apt/sources.list" <<'APT'
deb https://deb.debian.org/debian trixie main
deb https://deb.debian.org/debian-security trixie-security main
deb https://deb.debian.org/debian trixie-backports main
APT
python3 -B "$ci/release_inputs.py" inventory "$work" --root "$root" --profile console
python3 -B "$ci/verify-release-clean.py" root "$root" --profile console
