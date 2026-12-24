#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-only
set -eu

case "$1" in
    bluetooth)
        # Called after the on-demand board service has registered hci0 and
        # before bluetoothd powers it. The controller expects display order.
        IFS= read -r address < /etc/walleye/bluetooth-address
        exec /usr/bin/btmgmt --index 0 public-addr "$address"
        ;;
    verify-bluetooth)
        IFS= read -r expected < /etc/walleye/bluetooth-address
        actual=$(tr '[:lower:]' '[:upper:]' < /sys/class/bluetooth/hci0/address)
        if [ "$actual" != "$expected" ]; then
            echo "WCN3990 did not adopt the provisioned address" >&2
            exit 1
        fi
        exit 0
        ;;
    enroll) ;;
    *) exit 2 ;;
esac

state=/var/lib/walleye
enroll=/etc/walleye/enroll
[ ! -f "$state/identity-ready" ] || exit 0
temp=
issue=/run/issue.d/95-walleye-first-boot.issue
finish_enrollment() {
    code=$1
    trap - EXIT
    set +e
    if [ "$code" -ne 0 ]; then
        message="walleye-first-boot FAILED (exit $code) during $step. Check journalctl -u walleye-first-boot. Power toggles the display."
        if [ -s /run/walleye-livecd-stage2-timeout ]; then
            message="$message This trial has a reboot timer."
        fi
        /usr/libexec/walleye/console-notice.sh "$message"
        # The serial login prompt can first appear after this failure.
        install -d -m 0755 /run/issue.d
        printf '%s\n' "$message" > "$issue"
    fi
    if [ -n "$temp" ]; then rm -rf -- "$temp"; fi
    exit "$code"
}
step='reading enrollment'
trap 'finish_enrollment "$?"' EXIT
IFS= read -r owner < "$enroll/owner"
test "$owner" = user
step='validating login credentials'
# Both local login and key-only SSH must work on the first boot.
awk 'NF != 1 || $0 !~ /^\$[^:[:space:]]+$/ {exit 1} END {if (NR != 1) exit 1}' "$enroll/password.hash"
ssh-keygen -l -f "$enroll/authorized_key" > /dev/null
step='checking machine identity and time zone'
grep -Eq '^[0-9a-f]{32}$' /etc/machine-id
test -e /etc/localtime
step='checking the built-in UTF-8 locale'
grep -Fxq 'LANG=C.UTF-8' /etc/locale.conf
test "$(LC_ALL=C.UTF-8 locale charmap)" = UTF-8
install -d -m 0700 "$state"
step='creating the owner account'
# Match the desktop seat and polkit rules in the ES board packages.
groups=sudo,netdev,video,render,input,plugdev,docker
# An interrupted first boot can leave the group or the complete account
# on disk. Never install credentials into a different pre-existing account.
if [ -f /etc/walleye/installed ] && getent group "$owner" >/dev/null; then
    test "$(getent group "$owner")" = "$owner:x:10000:"
else
    groupadd --gid 10000 "$owner"
fi
if [ -f /etc/walleye/installed ] && getent passwd "$owner" >/dev/null; then
    test "$(getent passwd "$owner")" = "$owner:x:10000:10000::/home/$owner:/bin/bash"
    expected=$(printf '%s,%s\n' "$owner" "$groups" | tr ',' '\n' | LC_ALL=C sort)
    test "$(id -Gn "$owner" | tr ' ' '\n' | LC_ALL=C sort)" = "$expected"
    test "$(stat -c '%u:%g' "/home/$owner")" = 10000:10000
    test -f "/home/$owner/.config/sway/config"
else
    useradd --uid 10000 --gid "$owner" --groups "$groups" --create-home \
        --shell /bin/bash -K SUB_UID_COUNT=0 -K SUB_GID_COUNT=0 "$owner"
fi
step='installing login credentials'
{ printf '%s:' "$owner"; cat "$enroll/password.hash"; } | chpasswd --encrypted
install -d -m 0700 -o "$owner" -g "$owner" "/home/$owner/.ssh"
install -m 0600 -o "$owner" -g "$owner" "$enroll/authorized_key" "/home/$owner/.ssh/authorized_keys"
# Even if OpenSSH's package installer ran during assembly, each phone gets
# a new host key before the first connection can be accepted.
step='generating the SSH host key'
temp=$(mktemp -d /etc/ssh/.walleye-key.XXXXXXXX)
ssh-keygen -q -t ed25519 -N '' -C '' -f "$temp/key"
rm -f /etc/ssh/ssh_host_*_key /etc/ssh/ssh_host_*_key.pub
install -m 0600 "$temp/key" /etc/ssh/ssh_host_ed25519_key
install -m 0644 "$temp/key.pub" /etc/ssh/ssh_host_ed25519_key.pub
install -d -m 0755 /run/sshd
step='checking the SSH configuration'
/usr/sbin/sshd -t
step='finishing enrollment'
rm -f "$issue"
touch "$state/identity-ready"
rm -f "$enroll/password.hash" "$enroll/authorized_key" "$enroll/owner"
rmdir "$enroll"
