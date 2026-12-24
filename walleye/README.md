# Pixel 2 · Debian 13 ES LiveCD

[中文说明](#中文说明) · [First trial](wizard/README.md)

**For the 5-inch Google Pixel 2 (`walleye`) with an already unlocked bootloader.** This Android 11 trial targets build `RP1A.201005.004.A1`. Booting directly from stock Android and returning to it still needs hardware confirmation. Use a spare phone with a known working system. The Pixel 2 XL is unsupported.

**Touchscreen compatibility.** Linux touch input has been tested on an MP1 phone. Some earlier boards use a different touch power supply. In Fastboot, check your board with `fastboot getvar hw-revision`. Other revisions still need a hardware test.

**If your bootloader is locked, stop here. [Unlocking erases your data](https://source.android.com/docs/core/architecture/bootloader/locking_unlocking).** The wizard uses a temporary RAM boot. It leaves the slot selection and partition images in place. Keep the reference DTBO file on the computer.

## Try it

**Download just `pixel2-es-v1.0-android-trial.zip` for the trial.** Use Linux or Windows with WSL 2, Python 3.11 or later, and Fastboot. Allow 1 GiB of temporary space in addition to the downloads and extracted files. Check the five files using `download/SHA256SUMS.txt` inside the ZIP. The separate images, checksums and source volumes are for verification and rebuilding.

**Charge before starting.** The desktop needs at least 30% battery and a battery temperature of 0 °C to below 42 °C. Leave a margin for startup. Fastboot can accept the boot image before these desktop conditions are met. The USB tests used Windows networking with WSL 2.

1. Download **`pixel2-es-v1.0-android-trial.zip`** and extract it into a **new, empty folder under your Linux home directory**. In WSL 2 use `~/`, so SSH key permissions work. Older `pixel2-es-v1.0-livecd.zip` archives require a prepared Linux slot. Keep the two packages separate.
2. Follow `walleye/wizard/README.md` in the ZIP. Prepare your own [Google factory image](https://developers.google.com/android/images#walleye) and choose a password. The wizard can use the original ZIP or its extracted folder. It can fetch the extra Wi-Fi file and generate a new SSH key pair. Keep `session/` private.
3. Enter Fastboot. Connect only the intended phone using a trusted data cable. The initial transfer is unencrypted. The `start` command verifies the phone and boots from RAM. Use `start --check` for a read-only device check.
4. Sign in as `user` with your chosen password. Open Control Center at the top right. Short-press Power to toggle the screen. Volume Up toggles the keyboard and Volume Down rotates the display. Docker CE, LXC and key-only SSH run independently of the desktop.
5. Check the SSH fingerprint under **Network** using `connect --check`. Use [save](wizard/README.md#save-your-work) to copy files, folders, images or volumes before choosing **Power → Restart → Restart**. Restarting clears the trial. If you reach Fastboot, choose **Start** to boot the original slot.

To leave before signing in, choose **Exit trial → Restart**. The startup transfer has a 300-second limit. Once the desktop is up there is no scheduled reboot. The screen locks after three minutes and the server stays awake.

**Keep USB connected and save early.** On battery, the phone may shut down at 20% or if voltage drops too low. Shutdown clears trial data. If the cable comes loose, reconnect it and [check the same session](wizard/README.md#connect-after-login).

**Connections.** Most Wi-Fi networks assign an address automatically. For a fixed address, use [Manual IPv4](wizard/README.md#first-wi-fi-connection). Testing on one MP1 phone covered a local WPA2 network with a fixed address and a temporary Windows Wi-Fi Direct hotspot with automatic addressing. If a hotspot stops replying, USB access still works. Native Linux USB needs separate testing. Earlier trials sometimes saw the modem restart once during startup and recover while the phone stayed up.

## 中文说明

**这是原厂 Android 11 的首次试用候选包。** 适用于已经解锁、能够正常启动的小屏 Pixel 2（`walleye`），版本号为 `RP1A.201005.004.A1`。从原厂 Android 进入试用、退出后返回 Android 仍需真机确认。请使用备用机。大屏 Pixel 2 XL 不适用。

**触屏兼容性。** 目前只在 MP1 上实测过 Linux 触控。部分早期主板的触屏供电接法不同。手机进入 Fastboot 后，可在电脑上用 `fastboot getvar hw-revision` 查看硬件版本。

**引导程序未解锁时请停止。[解锁会清空手机数据](https://source.android.com/docs/core/architecture/bootloader/locking_unlocking)。** 向导从内存启动，不会解锁、刷写分区或切换启动槽。随包的 DTBO 文件留在电脑上即可。

**试用只需下载一个附件 `pixel2-es-v1.0-android-trial.zip`。** 电脑需使用 Linux 或 Windows + WSL 2，准备 Python 3.11 或更高版本及 Fastboot。除了下载和解压的文件，另预留 1 GiB 临时空间。用 ZIP 内的 `download/SHA256SUMS.txt` 核对五个文件。其他附件供复核和重建使用。

**先给手机充好电。** 桌面启动时需至少 30% 电量，电池温度不低于 0 ℃ 且低于 42 ℃。请为开机耗电留出余量。Fastboot 允许启动时，桌面仍可能因电量或温度不合适而无法显示。实测环境是 Windows 管理 USB 网络、WSL 2 运行向导。

1. 下载 **`pixel2-es-v1.0-android-trial.zip`**，在 Linux 主目录里新建一个空文件夹，解压到里面。WSL 2 请使用 `~/` 下的目录，以便保护 SSH 私钥。旧版 `pixel2-es-v1.0-livecd.zip` 仅适用于已经准备好 Linux 启动槽的手机。请分开保存。
2. 打开包里的 `walleye/wizard/README.md`，按[中文步骤](wizard/README.md#中文说明)准备自己的 [Google 原厂包](https://developers.google.com/android/images#walleye)和登录密码。原厂包已经解压也可以使用。向导可自动下载 Wi-Fi 固件并创建 SSH 密钥。请将私人目录 `session/` 留在电脑上。
3. 手机进入 Fastboot 后，用可信的数据线只连接这一台。首次传输未经加密。`start --check` 只读取手机状态。运行 `start` 会检查机型、解锁状态、版本、电量和当前启动槽，再启动并发送文件。
4. 用 `user` 和自选密码登录。右上角可以打开控制中心。短按电源键熄屏或亮屏，音量加控制键盘，音量减旋转屏幕。锁屏后 Docker、LXC 和 SSH 服务继续工作。
5. **重启会清除试用期间的改动。** 保存前在控制中心的 **Network** 页查看 SSH 指纹，电脑向导用 `connect --check` 核对身份。用 `save` 取回文件、文件夹、镜像或数据卷，确认内容后再选择 **Power → Restart → Restart**。若停留在 Fastboot，选择 **Start** 启动原来的系统。

还没登录时，点 **Exit trial → Restart** 就能退出。启动阶段的传输时限为 300 秒。进入桌面后没有定时重启，闲置三分钟会自动锁屏。

**保持 USB 连接，及时保存文件。** 只用电池供电时，电量降到 20% 或电压过低都可能触发关机，试用数据会随之清除。如果数据线松脱，请插好后[重新连接本次试用](wizard/README.md#用电脑连接手机)。

**连接情况。** Wi-Fi 默认自动获取地址。需要固定地址时，请使用 [Manual IPv4](wizard/README.md#首次连接-wi-fi)。已在一台 MP1 手机上试过固定地址的 WPA2 局域网和自动分配地址的 Windows 临时热点。热点没有回应时，仍可通过 USB 连接和保存。原生 Linux 电脑的 USB 连接还需单独实测。早期试用中，部分启动出现过一次基带重启，随后自行恢复，手机保持运行。

## Sources

The four source volumes contain the Debian sources, project recipes, kernel and selected package inputs. The release manifest maps the installed packages to their inputs. Third-party binaries are supplied by their respective projects. See `walleye/BUILD.md` in the kit source archive and the licenses in the image. The Android 11 device tree bindings in `walleye/livecd/walleye-android11.dts` use GPL-2.0-only. The license is included as `walleye/livecd/COPYING`.
