# Pixel 2 · Debian 13 ES LiveCD

[中文说明](#中文说明) · [First trial](https://github.com/Mr-Metatron/pixel2-deb-builder/blob/main/walleye/wizard/README.md)

**For the 5-inch Google Pixel 2 (`walleye`) with an already unlocked bootloader.** This Android 11 trial targets build `RP1A.201005.004.A1`. Booting directly from stock Android and returning to it still needs hardware confirmation. Use a spare phone with a known working system. The Pixel 2 XL is unsupported.

**If your bootloader is locked, stop here. [Unlocking erases your data](https://source.android.com/docs/core/architecture/bootloader/locking_unlocking).** The wizard uses a temporary RAM boot. It leaves the slot selection and partition images in place. Keep the reference DTBO file on the computer.

## Try it

**Charge before starting.** The desktop needs at least 30% battery and a battery temperature of 0 °C to below 42 °C. Leave a margin for startup. Fastboot can accept the boot image before these desktop conditions are met. The USB tests used Windows networking with WSL 2.

1. Download **`pixel2-es-v1.0-android-trial.zip`** and extract it on Linux or WSL 2. Older `pixel2-es-v1.0-livecd.zip` archives require a prepared Linux slot. Keep the two packages separate.
2. Follow `walleye/wizard/README.md` in the ZIP. Prepare your own [Google factory image](https://developers.google.com/android/images#walleye) and choose a password. The wizard can use the original ZIP or its extracted folder. It can fetch the extra Wi-Fi file and generate a new SSH key pair. Keep `session/` private.
3. Enter Fastboot. Connect only the intended phone using a trusted data cable. The initial transfer is unencrypted. The `start` command verifies the phone and boots from RAM. Use `start --check` for a read-only device check.
4. Sign in as `user` with your chosen password. Open Control Center at the top right. Short-press Power to toggle the screen. Volume Up toggles the keyboard and Volume Down rotates the display. Docker CE, LXC and key-only SSH run independently of the desktop.
5. Check the SSH fingerprint under **Network** using `connect --check`. Use [save](https://github.com/Mr-Metatron/pixel2-deb-builder/blob/main/walleye/wizard/README.md#save-your-work) to copy files, images or volumes before choosing **Power → Restart → Restart**. Restarting clears the trial. If you reach Fastboot, choose **Start** to boot the original slot.

The startup transfer has a 300-second limit. The desktop has no scheduled reboot. The screen locks after three minutes and the server stays awake.

## 中文说明

**这是原厂 Android 11 的首次试用候选包。** 适用于已经解锁、能够正常启动的小屏 Pixel 2（`walleye`），版本号为 `RP1A.201005.004.A1`。从原厂 Android 进入试用、退出后返回 Android 仍需真机确认。请使用备用机。大屏 Pixel 2 XL 不适用。

**引导程序未解锁时请停止。[解锁会清空手机数据](https://source.android.com/docs/core/architecture/bootloader/locking_unlocking)。** 向导从内存启动，不会解锁、刷写分区或切换启动槽。随包的 DTBO 文件留在电脑上即可。

**先给手机充好电。** 桌面启动时需至少 30% 电量，电池温度不低于 0 ℃ 且低于 42 ℃。请为开机耗电留出余量。Fastboot 允许启动时，桌面仍可能因电量或温度不合适而无法显示。实测环境是 Windows 管理 USB 网络、WSL 2 运行向导。

1. 下载 **`pixel2-es-v1.0-android-trial.zip`**，在 Linux 或 WSL 2 的主目录下解压。旧版 `pixel2-es-v1.0-livecd.zip` 仅适用于已经准备好 Linux 启动槽的手机。请分开保存。
2. 打开包里的 `walleye/wizard/README.md`，按[中文步骤](https://github.com/Mr-Metatron/pixel2-deb-builder/blob/main/walleye/wizard/README.md#中文说明)准备自己的 [Google 原厂包](https://developers.google.com/android/images#walleye)和登录密码。原厂包已经解压也可以使用。向导可自动下载 Wi-Fi 固件并创建 SSH 密钥。请将私人目录 `session/` 留在电脑上。
3. 手机进入 Fastboot 后，用可信的数据线只连接这一台。首次传输未经加密。`start --check` 只读取手机状态。运行 `start` 会检查机型、解锁状态、版本、电量和当前启动槽，再启动并发送文件。
4. 用 `user` 和自选密码登录。右上角可以打开控制中心。短按电源键熄屏或亮屏，音量加控制键盘，音量减旋转屏幕。锁屏后 Docker、LXC 和 SSH 服务继续工作。
5. **重启会清除试用期间的改动。** 保存前在控制中心的 **Network** 页查看 SSH 指纹，电脑向导用 `connect --check` 核对身份。用 `save` 取回文件、镜像或数据卷，确认内容后再选择 **Power → Restart → Restart**。若停留在 Fastboot，选择 **Start** 启动原来的系统。

## Sources

The four source volumes contain the Debian sources, project recipes, kernel and selected package inputs. The release manifest maps the installed packages to their inputs. Third-party binaries are supplied by their respective projects. See the [build guide](https://github.com/Mr-Metatron/pixel2-deb-builder/blob/main/walleye/BUILD.md) and the licenses in the image. The Android 11 device tree bindings in `walleye/livecd/walleye-android11.dts` use GPL-2.0-only. The license is included as `walleye/livecd/COPYING`.
