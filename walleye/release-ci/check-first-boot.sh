#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-only
# Enroll only the disposable tree after mksquashfs has finished.
set -euo pipefail
profile=${1:?core or console}
root=$(realpath -e "${2:?disposable system root}")
kit=$(dirname "$(dirname "$(realpath "$0")")")
[[ "$root" == "/work/root-$profile" && ( "$profile" == core || "$profile" == console ) ]]
test -s "/release/walleye-debian13-$profile-base.squashfs"
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
mkdir -m 700 "$scratch/login"
ssh-keygen -q -t ed25519 -N '' -C '' -f "$scratch/login/key"
cd "$kit/public-provisioning"
python3 -B - "$profile" "$scratch" <<'PY'
from pathlib import Path
import secrets
import sys

from owner_overlay import password_hash, public_key, write_overlay

work = Path(sys.argv[2])
profiles, hashed = ["core-server"], None
if sys.argv[1] == "console":
    profiles.append("+oled-console")
    password = secrets.token_urlsafe(24)
    (work / "login/password").write_text(password)
    hashed = password_hash(password)
key = public_key(work / "login/key.pub")
write_overlay(work / "overlay", "pixeladmin", hashed, key, profiles, "UTC", "en_US.UTF-8")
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
if [[ -s /login/password ]]; then
    printf '%s\0' "$(cat /login/password)" | /usr/sbin/unix_chkpwd pixeladmin nullok
    echo 'Local password verified by PAM'
fi
{ printf '127.0.0.1 '; cat /etc/ssh/ssh_host_ed25519_key.pub; } > /run/known_hosts
/usr/sbin/sshd -o ListenAddress=127.0.0.1
owner=$(ssh -nT -F /dev/null -i /login/key -o BatchMode=yes -o IdentitiesOnly=yes \
    -o ConnectTimeout=5 -o StrictHostKeyChecking=yes -o UserKnownHostsFile=/run/known_hosts \
    pixeladmin@127.0.0.1 id -un)
test "$owner" = pixeladmin
echo 'Isolated first-boot SSH login succeeded'
SH
