#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-only
# Enroll only the disposable tree after mksquashfs has finished.
set -euo pipefail
root=$(realpath -e "${1:?disposable system root}")
kit=$(dirname "$(dirname "$(realpath "$0")")")
[[ "$root" == /work/root-console ]]
test -s "/release/walleye-debian13-console-base.squashfs"
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
# Run the actual verifier before any library from the USB system is available.
unpack_bootimg --boot_img /release/walleye-livecd-boot.img --out "$scratch/boot" >/dev/null
mkdir "$scratch/ramdisk"
(cd "$scratch/ramdisk" && gzip -dc ../boot/ramdisk | cpio --quiet -id --no-absolute-filenames)
chroot "$scratch/ramdisk" /bin/sha256sum --version
chroot "$scratch/ramdisk" /bin/touch --version
mkdir -m 700 "$scratch/login"
ssh-keygen -q -t ed25519 -N '' -C '' -f "$scratch/login/key"
cd "$kit/public-provisioning"
python3 -B - "$scratch" "$USB_MODE" <<'PY'
from pathlib import Path
import secrets
import sys

from owner_overlay import password_hash, public_key, write_livecd_overlay

work = Path(sys.argv[1])
password = secrets.token_urlsafe(24)
(work / "login/password").write_text(password)
write_livecd_overlay(work / "overlay", password_hash(password), public_key(work / "login/key.pub"),
                     usb_mode=sys.argv[2])
PY
cmp first-boot-identity.sh "$root/usr/libexec/walleye/first-boot-identity.sh"
cp -a --remove-destination "$scratch/overlay/." "$root/"
# Missing or "uninitialized" IDs trigger preset-all before enrollment.
[[ -f "$root/etc/machine-id" && ! -s "$root/etc/machine-id" ]]
# The isolated test has no systemd PID 1 to populate the ID.
systemd-firstboot --root="$root" --force --setup-machine-id

# The only interface inside this namespace is loopback. No phone or host
# SSH daemon is involved. The namespace exits along with its temporary sshd.
bwrap --unshare-pid --unshare-net --unshare-ipc --unshare-uts --die-with-parent \
    --clearenv --setenv PATH /usr/sbin:/usr/bin --setenv LC_ALL C \
    --bind "$root" / --proc /proc --dev /dev --tmpfs /run --tmpfs /tmp \
    --ro-bind "$scratch/login" /login --chdir / /bin/bash -se <<'SH'
set -euo pipefail
umask 077
/usr/libexec/walleye/first-boot-identity.sh enroll
test -f /var/lib/walleye/identity-ready
test ! -e /etc/walleye/enroll
/usr/bin/pixel2-proxy-ctl init
test -s /etc/pixel2/proxy/controller-secret
test "$(id -u user)" = 10000
home=$(getent passwd user | cut -d: -f6)
test -f "$home/.config/sway/config"
# Exercise the installed daemon protocol with the same client and account as the desktop.
mkdir -m 0755 /run/pixel2-control-center
/usr/bin/pixel2-control-centerd &
daemon=$!
timeout 5 sh -c 'until test -S /run/pixel2-control-center/daemon.sock; do sleep .05; done'
runuser -u user -- /usr/bin/python3 -IB - <<'PY'
import sys
sys.path.insert(0, "/usr/libexec/pixel2-control-center")
import wifi
from telemetry import DaemonClient, SERVICE_LABELS

assert wifi.NM.Client.add_and_activate_connection2
client = DaemonClient()
for detailed in (False, True):
    network = client.sample(include_controller=detailed)["network"]
    assert "controller" in network
    assert set(network["services"]) == set(SERVICE_LABELS)
print("Control center daemon and desktop agree on both network views")
PY
kill "$daemon"
printf '%s\0' "$(cat /login/password)" | /usr/sbin/unix_chkpwd user nullok
echo 'Local password verified by PAM'
sshd_settings=$(/usr/sbin/sshd -T)
grep -Fxq 'passwordauthentication no' <<< "$sshd_settings"
grep -Fxq 'permitrootlogin no' <<< "$sshd_settings"
{ printf '127.0.0.1 '; cat /etc/ssh/ssh_host_ed25519_key.pub; } > /run/known_hosts
/usr/sbin/sshd -o ListenAddress=127.0.0.1
owner=$(ssh -nT -F /dev/null -i /login/key -o BatchMode=yes -o IdentitiesOnly=yes \
    -o ConnectTimeout=5 -o StrictHostKeyChecking=yes -o UserKnownHostsFile=/run/known_hosts \
    user@127.0.0.1 id -un)
test "$owner" = user
echo 'Isolated first-boot SSH login succeeded'
SH
