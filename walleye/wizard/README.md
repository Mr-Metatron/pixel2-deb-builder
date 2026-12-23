# Pixel 2 ES LiveCD · 电脑端试用向导

[中文说明](#中文说明)

**Experimental Android 11 trial for the 5-inch Pixel 2 (`walleye`).** Check **Settings → About phone → Build number** for `RP1A.201005.004.A1` and make sure Android starts normally. The bootloader must already be unlocked. A complete start from stock Android and return to Android is still awaiting hardware confirmation. Use a spare phone. Pixel 2 XL is unsupported.

**Stop if the bootloader is locked.** [Unlocking erases phone data](https://source.android.com/docs/core/architecture/bootloader/locking_unlocking). The wizard never unlocks the phone, writes a partition image or changes slots. It boots the system from RAM. Restarting discards new files, containers and volumes.

## Prepare on your computer

Use Linux or WSL 2, Python 3.11 or later and [Android Platform Tools](https://developer.android.com/tools/releases/platform-tools). On Ubuntu 24.04 or Debian 13, install the host tools once.

```sh
sudo apt install python3 openssl openssh-client tzdata iproute2 android-sdk-libsparse-utils e2fsprogs mtools
```

Extract `pixel2-es-v1.0-android-trial.zip` on the Linux filesystem. In the folder containing `walleye/` and `download/`, place your own [Google factory image](https://developers.google.com/android/images#walleye) next to them. Keep the original ZIP intact. Do not run the factory flashing scripts. The only network request made by `--fetch-wifi` retrieves the [WCN3990 firmware](../byof-firmware-extractor/README.md) from linux-firmware.

```sh
(cd download && sha256sum --check --strict SHA256SUMS.txt)
python3 walleye/pixel2-linux-wizard.py prepare --fetch-wifi \
  --factory-zip ./walleye-rp1a.201005.004.a1-factory-0c23f6cf.zip
```

Check that all five files report `OK`. Set the password for local login and sudo. The wizard generates an SSH key pair in `session/`. Keep this folder private on your computer. Only its public key goes to the phone. If you need another session, choose a new `--work-dir` for both commands.

- Already extracted the Google download? Replace `--factory-zip` and its path with `--factory-dir ./walleye-rp1a.201005.004.a1`. Leave the image ZIP inside intact.
- For offline preparation, use `--atheros-firmware` with the [local file](../byof-firmware-extractor/README.md) in place of `--fetch-wifi`. With `--firmware-dir` the complete tree already supplies Wi-Fi firmware.
- Use `--authorized-key ./es-key.pub` to supply your own key, `--timezone Asia/Shanghai` for local time or `--password-file` for a private single-line file with mode 600. `prepare` and `send --dry-run` work without a phone.

## Start from Android

**Charge first.** The desktop checks for at least 30% battery and a battery temperature of 0 °C to below 42 °C. Allow extra charge for startup. Fastboot's battery check alone cannot confirm these conditions.

Power off the [Pixel 2](https://lineageos.github.io/lineage_wiki/devices/walleye/), then hold **Volume Down + Power** until Fastboot appears. Check for the unlocked device state. Connect just this phone with a trusted data cable. The first transfer is unencrypted. No USB debugging is needed.

Run **one** of the commands below. On Linux, put `fastboot` on your PATH. With Windows managing the USB connection, use the second command in WSL 2 and replace the example with your own path to `fastboot.exe`.

```sh
python3 walleye/pixel2-linux-wizard.py start
```

```sh
python3 walleye/pixel2-linux-wizard.py start --fastboot /mnt/c/platform-tools/fastboot.exe
```

Add `--check` for a read-only check in Fastboot. Run without `--check` to start. The wizard checks the release, phone model, unlock state, bootloader, radio, current slot and battery status. It boots from RAM and checks that the direct USB route points to the LiveCD before sending the system and owner files. Keep the cable attached. Do not use `send` while `start` is running.

At `OK SWITCH_ROOT`, wait for the login page. Sign in as `user` with the password you chose. Use **Power → Restart → Restart** in Control Center after [saving your work](#save-your-work). The bootloader will start the original slot. If the USB stage times out after 300 seconds, the phone returns to Fastboot. Select **Start** to boot the original system. Leave the slot and partitions unchanged.

If the screen stays dark after the handoff, short-press Power once. The USB SSH service starts before the display check. If you have already verified this session's SSH identity, inspect `systemctl status pixel2-graphics` and use `sudo systemctl reboot` to exit. If you cannot log in and the phone is unresponsive, hold Power until the phone restarts. Charge it and let the battery reach the allowed temperature before another attempt.

### First Wi-Fi connection

The USB link lets the computer reach the phone. For Internet access, open the phone terminal. Replace the example with your Wi-Fi name. Use the [NetworkManager password prompt](https://networkmanager.pages.freedesktop.org/NetworkManager/NetworkManager/nmcli-examples.html) to keep the password out of command history. Control Center can select saved profiles and open networks. It has no prompt for a new Wi-Fi password.

```sh
nmcli device wifi list ifname wlan0
sudo nmcli --ask device wifi connect "Your Wi-Fi" ifname wlan0
```

Enter the phone login password if sudo asks, then the Wi-Fi password when NetworkManager asks. The saved profile disappears on reboot.

## Manual transfer for an existing setup

For a previously prepared Linux slot, the manual procedure also works. Confirm the original slot and matching mainline DTBO first. Keep a single unlocked walleye connected. Use `fastboot.exe` and a path converted with `wslpath -w` if Windows owns the phone.

```sh
fastboot devices
fastboot getvar product
fastboot getvar unlocked
fastboot getvar current-slot
fastboot boot download/walleye-livecd-boot.img
```

### Check the USB route

The phone appears as a USB network adapter. The default build uses NCM. The device tests used Windows with WSL 2. Native Linux USB networking still needs a hardware test. Keep an existing working link-local address. Do not probe port 8099. The wizard needs the first connection.

- **Linux** — find the new adapter with `ip -br link`. Check `ip -4 route get 169.254.77.2`. The route should use that adapter directly. If the phone's adapter has no IPv4 address, replace `NAME` in the next commands with its actual name. Run `sudo ip link set dev NAME up` and `sudo ip address add 169.254.77.1/16 dev NAME`. Check the route again. Only if you added that address yourself, remove it after use with `sudo ip address del 169.254.77.1/16 dev NAME`.
- **WSL 2** — Windows owns the USB adapter. In Windows PowerShell run `Get-NetAdapter` and [`Find-NetRoute -RemoteIPAddress 169.254.77.2`](https://learn.microsoft.com/en-us/powershell/module/nettcpip/find-netroute). The selected interface must be the phone's adapter with next hop `0.0.0.0`. WSL with NAT can show its virtual gateway. Leave that virtual adapter unchanged. Run the wizard in WSL.

If `start` is still waiting, fix the address in a second terminal and let it continue. If it stopped with **USB route not verified** before sending anything, confirm the direct route, then use the command below while the phone is still waiting. A manual boot uses the same command. The 300-second window begins at boot. Do not run two senders. If the phone has returned to Fastboot, begin again with `start`.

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
link=(-F /dev/null -i ./session/es-key -o IdentitiesOnly=yes -o UpdateHostKeys=no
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

**原厂 Android 的试用功能还在实测。** 仅适用于小屏 Pixel 2（`walleye`）。在「设置 → 关于手机 → 版本号」确认是 Android 11 的 `RP1A.201005.004.A1`，并确认平时能够正常开机。原厂 Android 启动试用、退出后回到 Android 的全过程仍需真机确认。请使用备用机。

**引导程序必须已经解锁。** 如果 Fastboot 显示 `locked`，请停止。[解锁会清空手机数据](https://source.android.com/docs/core/architecture/bootloader/locking_unlocking)。向导不会解锁、刷写分区或切换启动槽。大屏 Pixel 2 XL 无法使用。

### 第一步　准备电脑

使用 Linux 或 WSL 2 和 [Android 平台工具](https://developer.android.com/tools/releases/platform-tools)。在 Ubuntu 24.04 或 Debian 13 中安装依赖，只需要一次。

```sh
sudo apt install python3 openssl openssh-client tzdata iproute2 android-sdk-libsparse-utils e2fsprogs mtools
```

在 Linux 主目录下解压 `pixel2-es-v1.0-android-trial.zip`，进入能看到 `download/` 和 `walleye/` 的目录。把你自己的 [Google 原厂压缩包](https://developers.google.com/android/images#walleye)放在旁边。保留原厂 ZIP 即可，**请勿运行里面的刷机脚本**。

```sh
(cd download && sha256sum --check --strict SHA256SUMS.txt)
python3 walleye/pixel2-linux-wizard.py --lang zh prepare --fetch-wifi \
  --factory-zip ./walleye-rp1a.201005.004.a1-factory-0c23f6cf.zip --timezone Asia/Shanghai
```

确认五项校验均通过。按提示输入两次自己设置的密码。向导会从上游获取 Wi-Fi 固件，生成本次 SSH 密钥，并将私人文件保存在 `session/`。电脑上的私钥请妥善保管。只想检查发送文件时，可以运行 `python3 walleye/pixel2-linux-wizard.py send --dry-run`。

原厂包已经解压过时，把 `--factory-zip` 和后面的路径一起替换成 `--factory-dir ./walleye-rp1a.201005.004.a1`，里面的 ZIP 保持原样。没有网络时，可用 `--atheros-firmware` 指定[已经备好的 Wi-Fi 固件](../byof-firmware-extractor/README.md)代替 `--fetch-wifi`。再次准备时，为两步指定同一个新目录，例如 `--work-dir session2`。

### 第二步　从手机内存启动

**先充好电，再进入 Fastboot。** 桌面启动时要求电量至少 30%，电池温度不低于 0 ℃ 且低于 42 ℃。请为启动耗电留出余量。Fastboot 的电量检查通过时，桌面的要求仍可能未满足。

[小屏 Pixel 2](https://lineageos.github.io/lineage_wiki/devices/walleye/) 关机后，同时按住**音量减和电源键**进入 Fastboot。确认显示 `unlocked`。电脑只连接这台手机，使用可信的数据线。首次 USB 传输未经加密。无需开启 Android 的 USB 调试。

下面两条命令**只选一条**。Linux 的 `fastboot` 已经加入搜索路径时，运行第一条。

```sh
python3 walleye/pixel2-linux-wizard.py --lang zh start
```

如果由 Windows 管理 USB，在 WSL 2 运行这条命令，将示例路径换成自己电脑上的 `fastboot.exe` 路径。

```sh
python3 walleye/pixel2-linux-wizard.py --lang zh start --fastboot /mnt/c/platform-tools/fastboot.exe
```

加上 `--check` 可以先读取手机状态，手机会停留在 Fastboot。正式试用时去掉这个参数。向导检查机型、解锁状态、引导程序、基带、当前启动槽和电池状态，确认 USB 网络直接通往试用系统后自动发送文件。请保持连接，不要同时运行 `send`。若网络没有准备好，参照 [USB 连接说明](#check-the-usb-route)检查手机对应的网卡。

**USB 网络没有就绪时。** 实测使用 Windows 管理 USB、WSL 2 运行向导，原生 Linux 联机仍待实测。若 Linux 没有给手机网卡分配 IPv4 地址，在另一个终端按[USB 步骤](#check-the-usb-route)给对应网卡临时配置地址。向导仍在等待时，交给它继续。若 `start` 已因无法确认 USB 直连而停止，且尚未发送文件，请先确认路由直接通往试用手机。在手机启动起算的 300 秒内，可以用 `python3 walleye/pixel2-linux-wizard.py --lang zh send` 接着发送。自定义过 `--work-dir` 时请沿用同一目录。已经回到 Fastboot 时，重新执行 `start`。

### 登录和退出

看到 `OK SWITCH_ROOT` 后等待登录页，输入 `user` 和刚才设置的密码。短按电源键可以熄屏或亮屏，音量加控制屏幕键盘，音量减旋转屏幕。右上角的控制中心提供亮度、锁屏和重启等操作。桌面闲置三分钟后会锁屏，后台服务继续工作。

如果交接后一直黑屏，先短按一次电源键。SSH 比桌面更早启动。若已核实本次试用的 SSH 身份，可运行 `systemctl status pixel2-graphics` 检查桌面，再用 `sudo systemctl reboot` 退出。若无法登录且手机一直没有响应，持续按住电源键直到重启。下一次试用前确认电量和温度合适。

**首次连接有密码的 Wi-Fi。** USB 直连用于电脑访问手机。需要上网时，在手机终端运行以下命令，把示例改为自己的网络名称。若 sudo 提示输入密码，先输入手机登录密码，再按网络管理器的提示输入 Wi-Fi 密码。控制中心可以选择已保存的网络或开放网络，没有首次输入 Wi-Fi 密码的窗口。重启后试用期间保存的网络配置会消失。

```sh
nmcli device wifi list ifname wlan0
sudo nmcli --ask device wifi connect "你的 Wi-Fi 名称" ifname wlan0
```

**重启会清除试用期间的文件、容器和数据卷。** 请先[导出需要的内容](#save-your-work)。退出时，在控制中心选择 **Power → Restart → Restart**，手机会按原来的启动槽开机。如果最初的 USB 传输在 300 秒内未完成，手机会回到 Fastboot，选择 **Start** 返回原系统。

需要远程连接时，按[SSH 步骤](#connect-after-login)核对主机指纹和本次试用标识。使用自己的 `--authorized-key` 时，请把 SSH 示例中 `session/es-key` 换成对应私钥路径。默认时区为 UTC，可在准备时指定 `--timezone Asia/Shanghai`。
