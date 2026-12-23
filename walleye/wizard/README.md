# Pixel 2 ES LiveCD · 电脑端试用向导

[中文说明](#中文说明)

**Use this release only on a 5-inch Google Pixel 2 (`walleye`) with an unlocked bootloader and an active slot already prepared with the matching mainline DTBO.** Stop if you are running stock Android, using a Pixel 2 XL, or unsure about the slot. The included DTBO is a reference for checking the prepared setup. The wizard never unlocks a phone, flashes a partition, switches slots or installs an OS.

The desktop, USB SSH service and containers run in RAM. A reboot discards your changes, including new container images and volumes. Save anything important on the computer first. The phone boots its selected slot on the next normal start. Check that this slot has a working system before trying the release.

## Prepare on your computer

Use Linux or WSL with a Linux filesystem for the private directory. You need Python 3.11 or newer, OpenSSL, OpenSSH and time-zone data. For a factory ZIP on Debian 13 also install `android-sdk-libsparse-utils`, `e2fsprogs` and `mtools`. Use a Fastboot executable on the host that actually sees the phone. Only Fastboot needs access to the bootloader. Preparing the files works with the phone disconnected.

Extract `pixel2-es-v1.0-livecd.zip` in a new directory. It includes the unpacked tools and all six files below. For individual downloads, place the six files from one trusted release in `download/`. The source volumes are optional for running the system.

- `walleye-livecd-tools.tar.gz`
- `walleye-livecd-boot.img`
- `walleye-mainline-dtbo.img`
- `walleye-debian13-console-base.squashfs`
- `release-manifest.json`
- `SHA256SUMS.txt`

Run these commands from the parent of `download/`. Confirm that all five downloaded assets report `OK`. Skip the `tar` command when using the ZIP. Keep the computer's private key to yourself. The wizard accepts the matching public key file. If you need a new pair, use `ssh-keygen -t ed25519 -f ./es-key` and keep both files in a private location.

```sh
(cd download && sha256sum --check --strict --ignore-missing SHA256SUMS.txt)
tar -xzf download/walleye-livecd-tools.tar.gz
python3 walleye/pixel2-linux-wizard.py prepare --release-dir download --work-dir session \
  --factory-zip ./walleye-rp1a.201005.004.a1-factory-0c23f6cf.zip \
  --atheros-firmware ./atheros/usr/lib/firmware/ath10k/WCN3990/hw1.0/firmware-5.bin \
  --authorized-key ./es-key.pub --timezone UTC
python3 walleye/pixel2-linux-wizard.py send --release-dir download --work-dir session --dry-run
```

See the [firmware guide](../byof-firmware-extractor/README.md) for the factory ZIP, Wi-Fi file and alternative inputs. Enter a new phone login password twice. For noninteractive use, supply `--password-file` with a single line in a mode 600 file. The password is for local login and sudo. SSH uses public-key authentication only. The account has administrative and Docker access.

Keep `session/` private. It contains the owner archive, which includes firmware and the password hash, a session record and a dedicated SSH host-key file. Use a new work directory for each trial. `prepare` and `send --dry-run` do not contact the phone.

## Boot an already prepared device

Use a trusted direct USB connection. The initial transfer sends the private archive over the local USB network without encryption. Make sure the USB interface is the route to `169.254.77.2`. Disconnect other phones. In Fastboot, check the product, unlock status and active slot against the setup you know. The slot name alone does not prove its DTBO is suitable.

```sh
fastboot devices
fastboot getvar product
fastboot getvar unlocked
fastboot getvar current-slot
```

Proceed only with one intended, unlocked `walleye` and the prepared slot. Run the transfer promptly after boot. The first stage has 300 seconds to set up USB, receive both files and mount the system.

```sh
fastboot boot download/walleye-livecd-boot.img
python3 walleye/pixel2-linux-wizard.py send --release-dir download --work-dir session
```

`OK SWITCH_ROOT` marks the handoff to Debian. Wait for the phone's login page, then sign in as `user` with your chosen password. Press Power briefly to turn the display off or on. To end the session, choose Power → Reboot in Control Center. The public image has no automatic desktop reboot timer. If the first stage stops in Fastboot, verify the original slot before restarting it normally. Do not switch slots to retry a transfer.

## Connect after login

On the phone, run `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` in the terminal. On the computer, the following Bash commands use the trial's own host-key file. Compare the fingerprint with the phone before accepting it. Stop if the fingerprint or trial identifier differs. The final optional command sets the RAM session's clock from the computer. It prompts for the phone's sudo password.

```bash
link=(-F /dev/null -i ./es-key -o IdentitiesOnly=yes -o UpdateHostKeys=no
      -o GlobalKnownHostsFile=/dev/null -o UserKnownHostsFile="$PWD/session/known_hosts")
phone=user@169.254.77.2
trial=$(python3 -c 'import json; print(json.load(open("session/session.json"))["trial_id"])')
ssh "${link[@]}" -o StrictHostKeyChecking=ask "$phone" 'cat /etc/walleye/ram-trial-id'
link+=(-o StrictHostKeyChecking=yes)
actual=$(ssh "${link[@]}" "$phone" 'test -f /run/walleye-livecd && cat /etc/walleye/ram-trial-id')
test -n "$trial" && test "$actual" = "$trial" && ssh "${link[@]}" -t "$phone" sudo date -u -s "@$(date +%s)"
```

## 中文说明

**仅适用于已经解锁、当前启动槽已配置匹配 Linux 设备树的小屏 Pixel 2（`walleye`）。** 如果手机仍是原厂 Android、型号为 Pixel 2 XL，或不确定当前槽位的设备树能否使用，请在这里停止。向导没有解锁、写入分区、切换槽位或安装系统的操作。附带的 DTBO 可用来核对现有配置。

1. 在电脑端准备 Linux 或 WSL、Python 3.11 及以上版本、OpenSSL、OpenSSH 和时区数据。解压 `pixel2-es-v1.0-livecd.zip` 即可得到 `walleye/` 和 `download/`，按[固件说明](../byof-firmware-extractor/README.md)备齐机主自己的文件。使用原厂 ZIP 时还需要 `android-sdk-libsparse-utils`、`e2fsprogs` 和 `mtools`。
2. 在 `download/` 的上级目录执行第一组命令，确认五个下载文件全部校验通过。使用 ZIP 时跳过 `tar` 命令。参数 `--authorized-key` 指向自己的 SSH 公钥。需要创建密钥时执行 `ssh-keygen -t ed25519 -f ./es-key`。私钥请留在电脑上。可在 `prepare` 或 `send` 前加入 `--lang zh`，将时区设为 `--timezone Asia/Shanghai`。
3. 输入两次自选密码，供手机本地登录和管理员操作使用。也可以用 `--password-file` 指定权限为 600 的单行密码文件。远程登录只用密钥。`session/` 包含密码摘要和固件，请保存在 Linux 私有目录中，每次试用使用新目录。`prepare` 和 `send --dry-run` 都不会连接手机。
4. 只连接目标手机，进入 Fastboot 后执行第二组命令。核对型号、解锁状态和已知可启动的槽位。槽位名称本身无法判断设备树是否匹配。确认后执行第三组命令，从内存启动并立即发送。最初的传输不加密，请使用可信的直连 USB，并确认 `169.254.77.2` 经过手机的 USB 网卡。第一阶段共限时 300 秒。
5. 看到 `OK SWITCH_ROOT` 后等待手机出现登录页。账户名为 `user`，使用刚才设置的密码。短按电源键控制亮屏和熄屏。连接 SSH 时，先在手机终端执行 `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub`，再参照上面的 Bash 命令逐项核对主机指纹和试用标识。核对一致后可通过最后一条命令校时。
6. 需要保留的文件、容器和数据卷要先导出。公开镜像进入桌面后不会定时重启。结束时打开控制中心，选择 Power → Reboot 并确认。重启后试用数据会消失，手机按原选定槽位启动。若传输失败后停在 Fastboot，请确认原槽位后再正常重启。
