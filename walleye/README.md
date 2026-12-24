# Pixel 2 · Debian 13 ES

[中文说明](#中文说明) · [Step-by-step guide](wizard/README.md) · [Installation and recovery](wizard/README.md#install-on-the-phone)

**Experimental for the 5-inch Pixel 2 (`walleye`) with an already unlocked bootloader.** Start with a spare phone running stock Android 11 `RP1A.201005.004.A1`. Pixel 2 XL is unsupported. If locked, stop. [Unlocking erases data](https://source.android.com/docs/core/architecture/bootloader/locking_unlocking).

**Choose one download, `pixel2-es-v1.0.zip`.** Extract it under your Linux home folder. Keep your original [Google factory ZIP](https://developers.google.com/android/images#walleye) on the computer. Install the [host tools](wizard/README.md#prepare-on-your-computer). On a Linux desktop or Windows with WSLg, open a terminal in the extracted folder and run

```sh
/usr/bin/python3 walleye/pixel2-linux-wizard.py --lang en setup
```

- **Try Debian** starts from memory. Keep USB connected. Sign in as `user` with your chosen password. Open Control Center at the top right. Short-press Power to toggle the screen. Volume Up toggles the keyboard and Volume Down rotates the display. [Save files](wizard/README.md#save-your-work) before choosing **Power → Restart**. Restarting clears the trial.
- **Install on phone** starts with the same trial. On an MP1, check touch input and match the SSH fingerprint. After a separate confirmation, it **erases Android user data** and writes Debian to internal storage. Copy everything you need elsewhere first. Keep the original factory ZIP for recovery. The installed filesystem is unencrypted. Leave the bootloader unlocked.

The initial USB transfer is unencrypted. Use a trusted direct cable. Keep the private session folder on this computer. The image contains no owner credentials or Google firmware. Startup from stock Android, return to Android and permanent installation still need full hardware testing. Testing on the project's MP1 used Windows USB networking with WSL 2. Native Linux USB and other board revisions still need testing.

## 中文说明

[分步操作说明](wizard/README.md#中文说明) · [永久安装与恢复](wizard/README.md#永久安装与恢复)

仅支持引导程序已解锁的 5 英寸 Pixel 2（`walleye`）。请用能正常启动原厂 Android 11 `RP1A.201005.004.A1` 的备用机。大屏 Pixel 2 XL 不适用。如果引导程序仍为锁定状态，请停止。[解锁会清除数据](https://source.android.com/docs/core/architecture/bootloader/locking_unlocking)。

**只需下载 `pixel2-es-v1.0.zip`。** 将它解压到 Linux 主目录下，另外准备 [Google 原厂 ZIP](https://developers.google.com/android/images#walleye)，原厂包无需解压。按[电脑准备说明](wizard/README.md#中文说明)安装工具。在 Linux 桌面或 Windows 的 WSLg 中打开解压目录，运行以下命令。

```sh
/usr/bin/python3 walleye/pixel2-linux-wizard.py --lang zh setup
```

- **从内存试用**是默认选项。用 `user` 和自选密码登录，点按右上角打开控制中心。短按电源键控制亮屏，音量加切换键盘，音量减旋转屏幕。退出前先[保存文件](wizard/README.md#把试用数据保存到电脑)，再选择 **Power → Restart**。重启会清除试用中的改动。
- **安装到手机**也会先从内存启动。仅限 MP1 主板。请先体验触控和桌面，核对手机上的 SSH 指纹。最后确认后将**清除 Android 用户数据**，并将 Debian 安装到手机。提前备份照片和文件，保留完整原厂 ZIP。系统盘未加密，安装后请保持引导程序解锁。

请使用可信的数据线直连电脑，并保持 USB 供电。首次传输未加密。请勿分享电脑上的会话目录。原厂 Android 往返和永久安装仍待备用机完整实测。项目现有 MP1 采用 Windows USB 网络与 WSL 2。原生 Linux 电脑的 USB 连接及其他硬件版本仍待实测。

## Sources

The four source volumes contain Debian sources, project recipes, kernel and selected package inputs. The release manifest maps packages to their inputs. See `walleye/BUILD.md` in the kit source archive and the licenses in the image. The Android 11 bindings in `walleye/livecd/walleye-android11.dts` use GPL-2.0-only. The license is included as `walleye/livecd/COPYING`.
