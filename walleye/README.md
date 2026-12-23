# Pixel 2 · Debian 13 ES LiveCD

**For the 5-inch Google Pixel 2 (`walleye`) with an unlocked bootloader and a working slot already prepared with a matching mainline device tree.** This release cannot prepare a stock Android phone. Do not use it on a Pixel 2 XL (`taimen`). The included DTBO is for comparing an existing setup. Keep the system you normally boot intact.

Start with the original touch terminal, keyboard and status bar. Open the browser in its own workspace or use Control Center to change brightness and orientation. Docker CE, LXC and key-only SSH start independently of the desktop. Short-press Power to toggle the screen. Volume Up toggles the keyboard. Volume Down rotates the screen.

## Try it

**Download `pixel2-es-v1.0-livecd.zip`** and extract it on a Linux filesystem. It contains the ready-to-run wizard in `walleye/` and all six required files in `download/`. The system image runs from RAM. Keep several GiB of disk space available on the host for firmware preparation. From the extracted folder, check that all five assets report `OK`, then open [the guide](https://github.com/Mr-Metatron/pixel2-deb-builder/blob/main/walleye/wizard/README.md).

```sh
(cd download && sha256sum --check --strict SHA256SUMS.txt)
python3 walleye/pixel2-linux-wizard.py --help
```

<details>
<summary>Using separate downloads</summary>

Collect these six files from the same release into `download/`.

- `walleye-livecd-tools.tar.gz`
- `walleye-livecd-boot.img`
- `walleye-mainline-dtbo.img`
- `walleye-debian13-console-base.squashfs`
- `release-manifest.json`
- `SHA256SUMS.txt`

On Linux or WSL, run these commands from the parent directory. Check that all five assets report `OK` before extracting the tools.

```sh
(cd download && sha256sum --check --strict --ignore-missing SHA256SUMS.txt)
tar -xzf download/walleye-livecd-tools.tar.gz
python3 walleye/pixel2-linux-wizard.py --help
```

</details>

Follow `walleye/wizard/README.md` for the English and Chinese instructions. Have your own [factory image](https://developers.google.com/android/images#walleye), Wi-Fi firmware, SSH public key and a trusted USB connection ready. The wizard prepares a local session with your own password, firmware and radio addresses. Keep the private session directory on your computer. The initial USB transfer is unencrypted. Do not send an owner archive to anyone.

The account is `user`. Use the password you chose on the phone. SSH requires your key. The screen locks after three minutes. The server stays awake. The USB protocol is read-only during a session so the management link stays connected.

**Restarting clears the session**, including new files, containers and volumes. Export your work first. Choose **Power → Restart → Restart** in Control Center to return to the existing system on the selected slot. The 300-second startup limit covers the USB transfer. The desktop has no scheduled reboot.

## 中文说明

仅适用于已解锁、当前启动槽具备匹配 Linux 设备树的小屏 Pixel 2。原厂 Android 手机和 Pixel 2 XL 请勿直接使用。工具只准备和发送试用文件，不提供刷写或切槽功能。

建议只下载 `pixel2-es-v1.0-livecd.zip`，在 Linux 或 WSL 的主目录下解压。里面已经有 `walleye/` 和 `download/` 两个目录，无需单独下载其他附件或再次解压工具包。打开 `walleye/wizard/README.md` 查看中文步骤。固件、登录密码和密钥由你在自己的电脑上准备。首次传输未经加密，请使用可信的 USB 直连。登录名为 `user`，密码由你自己设置。

短按电源键亮屏或熄屏，音量加切换屏幕键盘，音量减旋转屏幕。闲置三分钟后自动锁屏，后台服务继续运行。退出前请先[将文件和容器数据保存到电脑](https://github.com/Mr-Metatron/pixel2-deb-builder/blob/main/walleye/wizard/README.md#save-your-work)。打开控制中心，选择 **Power → Restart → Restart**。重启会清除试用期间的所有改动。

## Sources

For auditing or rebuilding, download all `walleye-sources-*.tar` volumes. They include the matching Debian sources, the project recipes, upstream archives, the kernel and selected package inputs. The manifest maps each installed package to its inputs. Third-party binaries are supplied by their respective projects. Rebuilding the system from the archived inputs requires access to the pinned Debian repositories. See the [build guide](https://github.com/Mr-Metatron/pixel2-deb-builder/blob/main/walleye/BUILD.md) and the licenses in the image.
