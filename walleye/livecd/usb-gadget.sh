#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-only
# Common management network and serial console for both boot paths.
setup_usb() {
    gadget=/sys/kernel/config/usb_gadget/g1
    mkdir "$gadget"
    cd "$gadget" || exit 1
    printf '0x1d6b\n' > idVendor
    printf '0x0104\n' > idProduct
    printf '0x0200\n' > bcdUSB
    printf '0x0100\n' > bcdDevice
    printf '0xef\n' > bDeviceClass
    printf '2\n' > bDeviceSubClass
    printf '1\n' > bDeviceProtocol
    mkdir strings/0x409 configs/c.1 configs/c.1/strings/0x409
    printf '%s\n' "$2" > strings/0x409/serialnumber
    printf 'Walleye Linux\n' > strings/0x409/manufacturer
    printf '%s\n' "$3" > strings/0x409/product
    printf '%s Ethernet and ACM console\n' "$1" > configs/c.1/strings/0x409/configuration
    printf '250\n' > configs/c.1/MaxPower
    net=functions/$1.usb0
    mkdir "$net" functions/acm.usb0
    # Both first octets are locally administered and unicast. Different
    # prefixes keep the two ends distinct even before the random bytes.
    dev_suffix=$(hexdump -n 5 -e '5/1 ":%02x"' /dev/urandom)
    host_suffix=$(hexdump -n 5 -e '5/1 ":%02x"' /dev/urandom)
    printf '02%s\n' "$dev_suffix" > "$net/dev_addr"
    printf '06%s\n' "$host_suffix" > "$net/host_addr"
    if [ "$1" = rndis ]; then
        printf 'RNDIS\n' > "$net/os_desc/interface.rndis/compatible_id"
        printf '5162001\n' > "$net/os_desc/interface.rndis/sub_compatible_id"
        printf '0xcd\n' > os_desc/b_vendor_code
        printf 'MSFT100\n' > os_desc/qw_sign
        printf '1\n' > os_desc/use
    fi
    # The composite interface Windows uses for RNDIS must be first.
    ln -s "$gadget/$net" configs/c.1/
    ln -s "$gadget/functions/acm.usb0" configs/c.1/
    if [ "$1" = rndis ]; then
        ln -s "$gadget/configs/c.1" os_desc/c.1
    fi
    while :; do
        set -- /sys/class/udc/*
        if [ -d "$1" ]; then break; fi
        sleep 1
    done
    [ "$#" -eq 1 ] || { status 'ambiguous USB device controller'; exit 1; }
    printf '%s\n' "${1##*/}" > UDC
    read -r interface < "$net/ifname"
    ip link set dev lo up
    ip link set dev "$interface" up
    ip addr add 169.254.77.2/16 dev "$interface"
    cd / || exit 1
}
