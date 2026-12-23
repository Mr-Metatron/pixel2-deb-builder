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
        message="walleye-first-boot FAILED (exit $code) during $step; check 'journalctl -u walleye-first-boot'. Press Power to reboot in LiveCD mode."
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
IFS= read -r groups < "$enroll/groups"
step='validating login credentials'
if [ -f "$enroll/password.hash" ]; then
    # chpasswd takes one account per line. Accept a single, nonempty hash.
    awk 'NF != 1 || $0 !~ /^\$[^:[:space:]]+$/ {exit 1} END {if (NR != 1) exit 1}' "$enroll/password.hash"
else
    test -s "$enroll/authorized_key"
fi
if [ -f "$enroll/authorized_key" ]; then
    ssh-keygen -l -f "$enroll/authorized_key" > /dev/null
fi
step='checking machine identity and time zone'
grep -Eq '^[0-9a-f]{32}$' /etc/machine-id
test -e /etc/localtime
step='configuring locale'
# C.UTF-8 ships with libc and requires no generated locale archive.
if [ -s /etc/locale.gen ]; then locale-gen; fi
requested=$(sed -n 's/^LANG=//p' /etc/locale.conf)
# Reject syntactically valid but unavailable locales before opening login.
locale -a | tr '[:upper:]' '[:lower:]' | grep -Fxq "$(printf '%s' "$requested" | tr '[:upper:]' '[:lower:]' | tr -d '-')"
install -d -m 0700 "$state"
step='creating the owner account'
# The reference board package reserves UID/GID 10000. Adopt its locked
# template account on a clean root; a different occupant is an error.
if [ "$owner" != user ] && getent passwd user >/dev/null; then
    test "$(id -u user):$(id -g user)" = 10000:10000
    getent shadow user | grep -Eq '^user:[!*]'
    template_home=$(getent passwd user | cut -d: -f6)
    test ! -s "$template_home/.ssh/authorized_keys"
    usermod --login "$owner" --home "/home/$owner" --move-home user
fi
if [ "$owner" != user ] && getent group user >/dev/null; then
    test "$(getent group user | cut -d: -f3)" = 10000
    groupmod --new-name "$owner" user
fi
if ! getent group "$owner" >/dev/null; then
    groupadd --gid 10000 "$owner"
fi
test "$(getent group "$owner" | cut -d: -f3)" = 10000
if ! getent passwd "$owner" >/dev/null; then
    useradd --uid 10000 --gid "$owner" --groups "$groups" --create-home \
        --shell /bin/bash -K SUB_UID_COUNT=0 -K SUB_GID_COUNT=0 "$owner"
fi
test "$(getent passwd "$owner" | cut -d: -f3,4,6)" = "10000:10000:/home/$owner"
usermod --append --groups "$groups" "$owner"
step='installing login credentials'
if [ -f "$enroll/password.hash" ]; then
    { printf '%s:' "$owner"; cat "$enroll/password.hash"; } | chpasswd --encrypted
else
    passwd --lock "$owner"
fi
if [ -s "$enroll/authorized_key" ]; then
    install -d -m 0700 -o "$owner" -g "$owner" "/home/$owner/.ssh"
    install -m 0600 -o "$owner" -g "$owner" "$enroll/authorized_key" "/home/$owner/.ssh/authorized_keys"
fi
# Retain the board package's action restrictions for the chosen owner.
step='configuring owner permissions'
rules=/usr/share/polkit-1/rules.d
install -d -m 0755 /etc/polkit-1/rules.d
for rule in 50-pixel2-usb.rules 50-pixel2-display-power.rules 50-pixel2-control-center.rules; do
    if [ -f "$rules/$rule" ]; then
        awk -v owner="$owner" '{gsub(/"user"/, sprintf("%c%s%c", 34, owner, 34)); print}' "$rules/$rule" > "/etc/polkit-1/rules.d/$rule"
        chmod 0644 "/etc/polkit-1/rules.d/$rule"
    fi
done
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
rm -f "$enroll/password.hash" "$enroll/authorized_key" "$enroll/groups" "$enroll/owner"
rmdir "$enroll"
