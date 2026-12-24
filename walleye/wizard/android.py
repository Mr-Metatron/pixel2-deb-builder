# SPDX-License-Identifier: GPL-3.0-only
"""Check one walleye in the bootloader, boot from RAM and locate the USB receiver."""
from ipaddress import IPv4Address
import json
from pathlib import Path
import shutil
import subprocess
import time


POWERSHELL = Path("/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe")
USB_SERIAL = "walleye-livecd"
WINDOWS_LINK = r"""
$ErrorActionPreference = 'Stop'
$deadline = [DateTime]::UtcNow.AddSeconds(120)
do {
    $usb = Get-NetAdapter | Where-Object {
        $_.PnPDeviceID -like 'USB\VID_1D6B&PID_0104&MI_00\*' -and $_.Status -eq 'Up'
    }
    foreach ($nic in $usb) {
        $parent = (Get-PnpDeviceProperty -InstanceId $nic.PnPDeviceID -KeyName DEVPKEY_Device_Parent).Data
        if ($parent -ne 'USB\VID_1D6B&PID_0104\walleye-livecd') { continue }
        $ready = Get-NetIPAddress -AddressFamily IPv4 | Where-Object {
            $_.InterfaceIndex -eq $nic.InterfaceIndex -and $_.AddressState -eq 'Preferred' -and
                $_.IPAddress -like '169.254.*'
        }
        if (-not $ready) { continue }
        $selected = Find-NetRoute -RemoteIPAddress $args[0]
        $route = $selected | Where-Object { $_.NextHop -eq '0.0.0.0' }
        $source = $selected | Where-Object { $_.IPAddress }
        if ($route.InterfaceIndex -eq $nic.InterfaceIndex -and $ready.IPAddress -contains $source.IPAddress) {
            [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()
            exit 0
        }
    }
    Start-Sleep -Seconds 1
} while ([DateTime]::UtcNow -lt $deadline)
exit 1
"""


def check_device_count(count, tr):
    if count == 0:
        raise SystemExit(tr(
            "No Fastboot device found. Power off the Pixel 2, hold Volume Down + Power until Fastboot appears, "
            "then connect it directly with a USB data cable and retry start --check.\n"
            "On Windows, check Device Manager for Android Bootloader Interface. If missing, install the "
            "Google USB Driver. In WSL, point --fastboot to the Windows fastboot.exe.",
            "没有找到 Fastboot 设备。请先关机，按住音量减和电源键，看到 Fastboot 界面后用 USB 数据线直连电脑，"
            "再运行 start --check。\n"
            "在 Windows 设备管理器中查看 Android Bootloader Interface。找不到时请安装 Google USB Driver。"
            "在 WSL 中用 --fastboot 指定 Windows 的 fastboot.exe 路径。"))
    if count > 1:
        raise SystemExit(tr("Multiple Fastboot devices found. Disconnect the others, leave only the intended "
                            "Pixel 2 in Fastboot and retry start --check.",
                            "检测到多台 Fastboot 设备。请断开其他设备，只保留要试用的 Pixel 2，"
                            "让它停留在 Fastboot 界面，再运行 start --check。"))


def check_phone(program, tr, *, record=None):
    """Bind all subsequent commands to the one device seen at entry."""
    devices = subprocess.check_output([program, "devices"], text=True, timeout=10).splitlines()
    phones = [line.split() for line in devices if line.strip()]
    check_device_count(len(phones), tr)
    if len(phones[0]) != 2 or phones[0][1] != "fastboot":
        raise SystemExit(tr("Cannot access the Fastboot device. Check USB permissions and retry start --check.",
                            "无法访问 Fastboot 设备。请检查 USB 访问权限，再运行 start --check。"))
    target = [program, "-s", phones[0][0]]

    def query(name):
        result = subprocess.run([*target, "getvar", name], text=True, timeout=10,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        prefix = name + ":"
        values = [s.removeprefix(prefix).strip() for s in result.stdout.splitlines() if s.startswith(prefix)]
        if result.returncode or len(values) != 1:
            raise SystemExit(tr(f"Cannot check {name} in Fastboot. Stopping.",
                                f"Fastboot 无法读取 {name}，已停止。"))
        return values[0]

    if query("product") != "walleye":
        raise SystemExit(tr("Use only the 5-inch Pixel 2 (walleye).", "仅支持小屏 Pixel 2（walleye）。"))
    if query("unlocked") != "yes":
        raise SystemExit(tr("The bootloader is locked. Unlocking erases phone data. The wizard has stopped.",
                            "引导程序未解锁。解锁会清空手机数据，向导已停止。"))
    if query("version-bootloader") != "mw8998-003.0085.00" or query("version-baseband") != "g8998-00034-2006052136":
        raise SystemExit(tr("This trial requires the Android 11 RP1A.201005.004.A1 bootloader and radio.",
                            "引导程序或基带版本与 Android 11 RP1A.201005.004.A1 不符，已停止。"))
    slot = query("current-slot")
    if slot not in ("a", "b") or query("slot-successful:" + slot) != "yes" or query("slot-unbootable:" + slot) != "no":
        raise SystemExit(tr("The current slot is not confirmed bootable. Start Android normally first.",
                            "当前启动槽未确认能正常启动，请先正常进入 Android。"))
    if query("battery-soc-ok") != "yes":
        raise SystemExit(tr("Charge the phone before starting.", "请先给手机充电。"))
    print(tr(f"Unlocked Pixel 2. The original slot {slot.upper()} is bootable.",
             f"小屏 Pixel 2 已解锁，原来的 {slot.upper()} 槽可启动。"), flush=True)
    if record is not None:
        record.update(slot=slot, revision=query("hw-revision"), serial=phones[0][0])
    return target


def livecd_interface(name):
    """The network interface's USB parent must be the LiveCD composite device."""
    usb = Path("/sys/class/net", name, "device").resolve().parent
    serial = usb / "serial"
    return (serial.is_file() and serial.read_text().strip() == USB_SERIAL
            and (usb / "idVendor").read_text().strip() == "1d6b"
            and (usb / "idProduct").read_text().strip() == "0104")


def linux_link(host):
    """Match the kernel's chosen direct route to the live gadget in sysfs."""
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        result = subprocess.run(["ip", "-j", "-4", "route", "get", host], capture_output=True, text=True, timeout=5)
        if result.returncode == 0:
            route, = json.loads(result.stdout)
            # The RAM receiver has only a directly attached 169.254.0.0/16 route.
            source = route.get("prefsrc")
            if ("gateway" not in route and source and IPv4Address(source).is_link_local
                    and livecd_interface(route["dev"])):
                return True
        time.sleep(1)
    return False


def require_ip(tr):
    if not shutil.which("ip"):
        raise SystemExit(tr("Install iproute2 on the Linux host.", "请在 Linux 上安装 iproute2。"))


def require_usb(host, tr, *, windows=None):
    """Return the USB host's clock only after verifying the direct route."""
    if windows is None:
        windows = POWERSHELL.is_file()
        if not windows:
            require_ip(tr)
    print(tr("Checking the LiveCD USB adapter and direct connection…",
             "正在核对 LiveCD 的 USB 网卡和直连网络…"), flush=True)
    if windows:
        script = "& { " + WINDOWS_LINK + " } '" + host + "'"
        result = subprocess.run([POWERSHELL, "-NoProfile", "-NonInteractive", "-Command", script],
                                timeout=140, stdout=subprocess.PIPE)
        if result.returncode == 0:
            # WSL can adjust both wall time and CLOCK_MONOTONIC while USB is coming up.
            utc = int(result.stdout) / 1000
            start = time.clock_gettime(time.CLOCK_MONOTONIC_RAW)
            return lambda: utc + (time.clock_gettime(time.CLOCK_MONOTONIC_RAW) - start)
    elif linux_link(host):
        return time.time
    raise SystemExit(tr("USB route not verified. No private files sent. Check the USB guide in wizard/README.md. "
                        "Once the direct link is ready, use send within the 300-second startup window.",
                        "未确认 USB 直连，未发送私人文件。请按 wizard/README.md 检查 USB 网卡。"
                        "确认直连后，在启动起算的 300 秒内用 send 继续。"))


def start(program, image, host, check_only, tr, *, work=None):
    if not shutil.which(program):
        raise SystemExit(tr("Fastboot program not found. Use --fastboot with the path to fastboot in Platform Tools. "
                            "In WSL, use the path to Windows fastboot.exe.",
                            "找不到 Fastboot 程序。请用 --fastboot 指定平台工具中的 fastboot 路径。"
                            "在 WSL 中请指定 Windows 的 fastboot.exe 路径。"))
    windows = program.lower().endswith(".exe")
    if windows:
        if not POWERSHELL.is_file() or not shutil.which("wslpath"):
            raise SystemExit(tr("Use Windows Fastboot from WSL.", "请在 WSL 中使用 Windows 版 Fastboot。"))
        image = subprocess.check_output(["wslpath", "-w", image.resolve()], text=True).strip()
    else:
        require_ip(tr)
    record = {}
    target = check_phone(program, tr, record=record if work and not check_only else None)
    if check_only:
        print(tr("Checks passed. The phone is still in Fastboot.", "检查通过，手机仍停留在 Fastboot。"))
        return
    print(tr("Booting from RAM. Keep the USB cable connected.",
             "正在从内存启动，请保持 USB 连接。"), flush=True)
    subprocess.run([*target, "boot", image], check=True, timeout=45)
    if work:
        device = work / "device.json"
        device.write_text(json.dumps(record) + "\n", encoding="ascii")
        device.chmod(0o600)
    return require_usb(host, tr, windows=windows)
