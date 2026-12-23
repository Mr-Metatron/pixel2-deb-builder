#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-only
# The GPU needs its translated IOMMU group before the display acquires its
# identity mapping. Keep the display unbound until both SMMUs are ready.
set -eu
driver() {
    test "$(basename "$(readlink "/sys/bus/platform/devices/$1/driver")")" = "$2"
}
group() {
    path=$(readlink -f "/sys/bus/platform/devices/$1/iommu_group")
    test "$(dirname "$path")" = /sys/kernel/iommu_groups
    case "${path##*/}" in ''|*[!0-9]*) return 1 ;; esac
    test -d "$path"
    printf '%s\n' "$path"
}

test "$(cat /sys/class/watchdog/watchdog0/state)" = active
test "$(cat /sys/class/watchdog/watchdog0/timeout)" = 30
temperature=$(cat /sys/class/power_supply/bms/temp)
test "$temperature" -ge 0
test "$temperature" -lt 420
test "$(cat /sys/class/power_supply/bms/capacity)" -ge 30
owner=$(getent passwd 10000 | cut -d: -f1)
test -n "$owner"

test ! -d /sys/module/gpucc_msm8998
test ! -d /sys/module/mmcc_msm8998
# Refuse the known late-probe state; never unbind an already bound GPU.
test ! -L /sys/bus/platform/devices/5000000.gpu/driver
for device in 5040000.iommu cd00000.iommu c900000.display-subsystem; do
    test ! -L /sys/bus/platform/devices/$device/driver
    value=$(cat /sys/bus/platform/devices/$device/driver_override)
    case "$value" in ''|'(null)'|walleye-deferred) ;; *) exit 1 ;; esac
done
for device in 5040000.iommu cd00000.iommu c900000.display-subsystem; do
    echo walleye-deferred >/sys/bus/platform/devices/$device/driver_override
done

modprobe --ignore-install gpucc_msm8998
driver 5065000.clock-controller gpucc-msm8998

printf '\n' >/sys/bus/platform/devices/5040000.iommu/driver_override
echo 5040000.iommu >/sys/bus/platform/drivers_probe
driver 5040000.iommu arm-smmu

if [ ! -L /sys/bus/platform/devices/5000000.gpu/driver ]; then
    echo 5000000.gpu >/sys/bus/platform/drivers_probe
fi
driver 5000000.gpu adreno
group 5000000.gpu

modprobe --ignore-install mmcc_msm8998
driver c8c0000.clock-controller mmcc-msm8998

test ! -L /sys/bus/platform/devices/c900000.display-subsystem/driver
printf '\n' >/sys/bus/platform/devices/cd00000.iommu/driver_override
echo cd00000.iommu >/sys/bus/platform/drivers_probe
driver cd00000.iommu arm-smmu
test "$(cat "$(group c900000.display-subsystem)/type")" = identity

printf '\n' >/sys/bus/platform/devices/c900000.display-subsystem/driver_override
echo c900000.display-subsystem >/sys/bus/platform/drivers_probe
driver c900000.display-subsystem msm-mdss

for subsystem in drm graphics input; do
    udevadm trigger --settle --subsystem-match="$subsystem" --action=add
done

driver 5065000.clock-controller gpucc-msm8998
driver 5040000.iommu arm-smmu
driver 5000000.gpu adreno
group 5000000.gpu
driver c8c0000.clock-controller mmcc-msm8998
driver cd00000.iommu arm-smmu
test "$(cat "$(group c900000.display-subsystem)/type")" = identity
driver c900000.display-subsystem msm-mdss
cards=0
renders=0
for node in /sys/class/drm/card[0-9]* /sys/class/drm/renderD*; do
    name=${node##*/}
    test -c "/dev/dri/$name" || continue
    case "$(readlink -f "$node/device")" in */c901000.display-controller) ;; *) continue ;; esac
    case "$name" in card*) cards=$((cards + 1)); card=$name ;; renderD*) renders=$((renders + 1)) ;; esac
    runuser -u "$owner" -- test -r "/dev/dri/$name"
    runuser -u "$owner" -- test -w "/dev/dri/$name"
    printf 'device=/dev/dri/%s\n' "$name"
done
test "$cards" -eq 1
test "$renders" -eq 1
# With fbdev disabled, the first GETCONNECTOR populates cached status/modes.
# -c only enumerates; no mode, plane or property is set by this invocation.
runuser -u "$owner" -- /usr/bin/modetest -M msm -D "/dev/dri/$card" -c
test "$(cat "/sys/class/drm/$card-DSI-1/status")" = connected
grep -qx 1080x1920 "/sys/class/drm/$card-DSI-1/modes"
