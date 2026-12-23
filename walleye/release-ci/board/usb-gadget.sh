#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-only
set -eu
# The RAM receiver has already bound the composite gadget and configured its link.
if [ -e /run/walleye-livecd ]; then exit 0; fi
IFS= read -r mode < /etc/pixel2/usb-gadget-mode
case "$mode" in rndis|ncm) ;; *) echo 'Expected rndis or ncm' >&2; exit 1 ;; esac
gadget=/sys/kernel/config/usb_gadget/g1
mkdir "$gadget"
cd "$gadget"
printf '0x1d6b\n' > idVendor
printf '0x0104\n' > idProduct
printf '0x0200\n' > bcdUSB
printf '0x0100\n' > bcdDevice
printf '0xef\n' > bDeviceClass
printf '2\n' > bDeviceSubClass
printf '1\n' > bDeviceProtocol
mkdir strings/0x409 configs/c.1 configs/c.1/strings/0x409
printf 'walleye-linux\n' > strings/0x409/serialnumber
printf 'Walleye Linux\n' > strings/0x409/manufacturer
printf 'Walleye server\n' > strings/0x409/product
printf '%s and ACM console\n' "$mode" > configs/c.1/strings/0x409/configuration
printf '250\n' > configs/c.1/MaxPower
net=functions/$mode.usb0
# ConfigFS allocates the two locally administered addresses when creating the function.
mkdir "$net" functions/acm.usb0
if [ "$mode" = rndis ]; then
    printf 'RNDIS\n' > "$net/os_desc/interface.rndis/compatible_id"
    printf '5162001\n' > "$net/os_desc/interface.rndis/sub_compatible_id"
    printf '0xcd\n' > os_desc/b_vendor_code
    printf 'MSFT100\n' > os_desc/qw_sign
    printf '1\n' > os_desc/use
fi
ln -s "$gadget/$net" configs/c.1/
ln -s "$gadget/functions/acm.usb0" configs/c.1/
if [ "$mode" = rndis ]; then
    ln -s "$gadget/configs/c.1" os_desc/c.1
fi
set -- /sys/class/udc/*
if [ "$#" -ne 1 ] || [ ! -d "$1" ]; then
    echo "Expected the walleye USB device controller" >&2
    exit 1
fi
printf '%s\n' "${1##*/}" > UDC
IFS= read -r interface < "$net/ifname"
ip link set "$interface" up
ip address replace 169.254.77.2/16 dev "$interface"
