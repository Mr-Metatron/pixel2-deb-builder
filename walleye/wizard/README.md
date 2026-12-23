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

Start in the parent of `download/`. Confirm that all five downloaded assets report `OK`. Only for individual downloads, unpack the tools with `tar -xzf download/walleye-livecd-tools.tar.gz` after checking the files. Follow the [firmware guide](../byof-firmware-extractor/README.md) to prepare your own files. Keep the computer's private key to yourself. The wizard accepts the matching public key file. If you need a new pair, use `ssh-keygen -t ed25519 -f ./es-key` and keep both files in a private location.

```sh
(cd download && sha256sum --check --strict --ignore-missing SHA256SUMS.txt)
```

With the factory ZIP and `atheros/` beside `download/`, prepare your session and check the transfer without contacting the phone. If you already extracted the factory ZIP, replace its entire argument with `--factory-dir ./walleye-rp1a.201005.004.a1`. The [firmware guide](../byof-firmware-extractor/README.md) lists the two required files.

```sh
python3 walleye/pixel2-linux-wizard.py prepare --release-dir download --work-dir session \
  --factory-zip ./walleye-rp1a.201005.004.a1-factory-0c23f6cf.zip \
  --atheros-firmware ./atheros/usr/lib/firmware/ath10k/WCN3990/hw1.0/firmware-5.bin \
  --authorized-key ./es-key.pub --timezone UTC
python3 walleye/pixel2-linux-wizard.py send --release-dir download --work-dir session --dry-run
```

Enter a new phone login password twice. For noninteractive use, supply `--password-file` with a single line in a mode 600 file. The password is for local login and sudo. SSH uses public-key authentication only. The account has administrative and Docker access.

Keep `session/` private. It contains the owner archive, which includes firmware and the password hash, a session record and a dedicated SSH host-key file. Use a new work directory for each trial. `prepare` and `send --dry-run` do not contact the phone.

## Boot an already prepared device

Use a trusted direct USB connection. The initial transfer sends the private archive over the local USB network without encryption. Make sure the USB interface is the route to `169.254.77.2`. Disconnect other phones. In Fastboot, check the product, unlock status and active slot against the setup you know. The slot name alone does not prove its DTBO is suitable.

```sh
fastboot devices
fastboot getvar product
fastboot getvar unlocked
fastboot getvar current-slot
```

Proceed only with one intended, unlocked `walleye` and the prepared slot. Have the transfer command ready. The first stage has 300 seconds to set up USB, receive both files and mount the system. If Windows owns the bootloader connection, use `fastboot.exe` for the checks and run `fastboot.exe boot "$(wslpath -w "$PWD/download/walleye-livecd-boot.img")"` from WSL. On native Linux use the following command.

```sh
fastboot boot download/walleye-livecd-boot.img
```

### Check the USB route

The phone appears as a USB network adapter. Keep an existing working link-local address. The default build uses NCM. Do not probe port 8099. The wizard needs the first connection.

- **Linux** — find the new adapter with `ip -br link`. Check `ip -4 route get 169.254.77.2`. The route should use that adapter directly. If the phone's adapter has no IPv4 address, replace `NAME` in the next commands with its actual name. Run `sudo ip link set dev NAME up` and `sudo ip address add 169.254.77.1/16 dev NAME`. Check the route again. Only if you added that address yourself, remove it after use with `sudo ip address del 169.254.77.1/16 dev NAME`.
- **WSL 2** — Windows owns the USB adapter. In Windows PowerShell run `Get-NetAdapter` and [`Find-NetRoute -RemoteIPAddress 169.254.77.2`](https://learn.microsoft.com/en-us/powershell/module/nettcpip/find-netroute). The selected interface must be the phone's adapter with next hop `0.0.0.0`. WSL with NAT can show its virtual gateway. Leave that virtual adapter unchanged. Run the wizard in WSL.

Send as soon as the route is ready.

```sh
python3 walleye/pixel2-linux-wizard.py send --release-dir download --work-dir session
```

`OK SWITCH_ROOT` marks the handoff to Debian. Wait for the phone's login page, then sign in as `user` with your chosen password. Press Power briefly to turn the display off or on. The public image has no automatic desktop reboot timer. If the first stage stops in Fastboot, verify the original slot before restarting it normally. Do not switch slots to retry a transfer.

### Reading Control Center

- **Auto · Hold** means external power is connected and the charging controller has paused battery charging. In automatic mode it normally pauses at 80% and resumes at 70% when the battery temperature permits.
- **Docker :8081** and **LXC :8082** track application endpoints. Pink is expected before you start applications on these ports.
- **Temporary storage in RAM** shows separate space for the writable system and Docker. Press Volume Up to hide the keyboard if you need more room.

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

## Save your work

After verifying the trial identifier, keep the same Bash window open. Run only the examples you need. Replace the sample names with your own. The phone needs enough free space in RAM to hold each archive. Stop writes to a volume before saving it. Choose an existing local image with `tar` for `tools:local`.

```bash
out=$(mktemp -d "$HOME/pixel2.XXXXXXXX")
scp "${link[@]}" "$phone:notes.txt" "$out/"
ssh "${link[@]}" "$phone" 'umask 077 && mkdir -m 700 ~/export'
ssh "${link[@]}" "$phone" 'docker image save -o ~/export/image.tar app:1'
ssh "${link[@]}" "$phone" 'docker volume inspect appdata >/dev/null &&
  docker run --rm --pull=never --network=none \
    --mount type=volume,src=appdata,dst=/data,readonly,volume-nocopy \
    --entrypoint tar tools:local -cf - -C /data . > ~/export/data.tar'
scp "${link[@]}" -r "$phone:export" "$out/"
tar -tf "$out/export/image.tar" >/dev/null
tar -tf "$out/export/data.tar"
echo "$out"
```

Open the files on your computer and check the archive listings before restarting. [Saving an image](https://docs.docker.com/reference/cli/docker/image/save/) excludes a running container's writable layer and [mounted volumes](https://docs.docker.com/engine/storage/volumes/). Copy any important container files separately. To return to your usual system, open Control Center and select **Power → Restart → Restart**.

## 中文说明

**仅适用于已经解锁、当前启动槽已配置匹配 Linux 设备树的小屏 Pixel 2（`walleye`）。** 如果手机仍是原厂 Android、型号为 Pixel 2 XL，或不确定当前槽位的设备树能否使用，请在这里停止。向导没有解锁、写入分区、切换槽位或安装系统的操作。附带的 DTBO 可用来核对现有配置。

1. 在电脑端准备 Linux 或 WSL、Python 3.11 及以上版本、OpenSSL、OpenSSH 和时区数据。解压 `pixel2-es-v1.0-livecd.zip` 即可得到 `walleye/` 和 `download/`，按[固件说明](../byof-firmware-extractor/README.md)备齐机主自己的文件。使用原厂 ZIP 时还需要 `android-sdk-libsparse-utils`、`e2fsprogs` 和 `mtools`。
2. 在 `download/` 的上级目录执行[第一条校验命令](#prepare-on-your-computer)，确认五个文件都显示 `OK`。将原厂 ZIP 和 `atheros/` 放在与 `download/` 并列的位置，再运行 `prepare` 和 `send --dry-run`。已经解压原厂包时，将 `--factory-zip` 及其路径一起换成 `--factory-dir ./walleye-rp1a.201005.004.a1`。参数 `--authorized-key` 指向自己的 SSH 公钥。需要创建密钥时执行 `ssh-keygen -t ed25519 -f ./es-key`。私钥请留在电脑上。可在 `prepare` 或 `send` 前加入 `--lang zh`，将时区设为 `--timezone Asia/Shanghai`。
3. 输入两次自选密码，供手机本地登录和管理员操作使用。也可以用 `--password-file` 指定权限为 600 的单行密码文件。远程登录只用密钥。`session/` 包含密码摘要和固件，请保存在 Linux 私有目录中，每次试用使用新目录。`prepare` 和 `send --dry-run` 都不会连接手机。
4. 只连接目标手机。按[内存启动步骤](#boot-an-already-prepared-device)查验型号、解锁状态和原有启动槽。槽位名称本身无法判断设备树是否匹配。确认后执行一次内存启动。由 Windows 管理手机连接时，使用上面的 `fastboot.exe` 命令和 `wslpath` 转换后的路径。最初的传输不加密，请使用可信的 USB 直连。
5. 第一阶段共限时 300 秒。按[USB 连接说明](#check-the-usb-route)检查 `169.254.77.2` 的去向。Linux 用 `ip -4 route get 169.254.77.2` 查看手机对应的网卡。使用 WSL 时在 Windows PowerShell 执行 `Get-NetAdapter` 和 `Find-NetRoute -RemoteIPAddress 169.254.77.2`，核对选中的是手机 USB 网卡。回到 Linux 或 WSL 立即运行 `send`。请把端口 8099 的第一次连接留给向导。
6. 看到 `OK SWITCH_ROOT` 后等待手机出现登录页。账户名为 `user`，使用刚才设置的密码。短按电源键控制亮屏和熄屏。连接 SSH 时，先在手机终端执行 `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub`，再按[连接步骤](#connect-after-login)核对主机指纹和试用标识。核对一致后可以校时。
7. [保存文件和容器数据](#save-your-work)时按需选用命令，将示例名称换成自己的。导出前确认手机内存空间足够，并停止向数据卷写入。使用手机已有、包含 `tar` 的镜像代替 `tools:local`。镜像导出不包含容器内新增的文件和挂载卷，请单独保存，在电脑上打开文件并检查归档内容。
8. 公开镜像进入桌面后不会定时重启。结束时打开控制中心，选择 **Power → Restart → Restart**。重启后试用数据会消失，手机按原选定槽位启动。若传输失败后停在 Fastboot，请确认原槽位后再正常重启。

**控制中心小提示。** 按音量加可以收起键盘。`Auto · Hold` 表示已接电，暂时停止充电。自动模式通常在 80% 暂停，降到 70% 且电池温度合适时恢复。`Docker :8081` 和 `LXC :8082` 显示应用能否访问。在相应端口启动应用前，圆点显示粉色是正常的。临时容量分别列出系统和 Docker 的可用空间。
