# Pixel 2 Debian ES · 电脑设置向导

[中文说明](#中文说明)

**Experimental Android 11 trial for the 5-inch Pixel 2 (`walleye`).** Check **Settings → About phone → Build number** for `RP1A.201005.004.A1` and make sure Android starts normally. The bootloader must already be unlocked. A complete start from stock Android and return to Android is still awaiting hardware confirmation. Use a spare phone. Pixel 2 XL is unsupported.

**Stop if the bootloader is locked.** [Unlocking erases phone data](https://source.android.com/docs/core/architecture/bootloader/locking_unlocking). The trial boots from RAM. Restarting discards trial files, containers and volumes. Only the separate [installation](#install-on-the-phone) step writes internal storage.

**Graphical setup.** After installing the tools and extracting the ZIP below, run `/usr/bin/python3 walleye/pixel2-linux-wizard.py --lang en setup` from that folder. Use a Linux desktop or WSLg. Select the original Google ZIP and the Fastboot executable. The assistant checks the computer and prepares a private session. Choose a password that you will also use after installation. It shows the session folder for later use. On another run the folder may be named `session2` or similar. Use that name with `--work-dir` in the commands below.

## Prepare on your computer

Use Linux or WSL 2, Python 3.11 or later and [Android Platform Tools](https://developer.android.com/tools/releases/platform-tools). Keep 1 GiB free for preparation after downloading and unzipping the files. On Ubuntu 24.04 or Debian 13, install the host tools once.

```sh
sudo apt install python3 python3-gi gir1.2-gtk-3.0 unzip openssl openssh-client iproute2 android-sdk-libsparse-utils e2fsprogs mtools curl zstd
```

Work in a **new, empty folder** under your Linux home directory. In WSL 2, keep the extracted files and `session/` under `~/` so SSH key permissions work. From the directory containing the downloaded trial ZIP, run the following. If the destination already exists, choose a new name for it in all three lines.

```sh
mkdir -m 700 ~/pixel2-es &&
unzip -q pixel2-es-v1.0.zip -d ~/pixel2-es &&
cd ~/pixel2-es
```

Place your own [Google factory image](https://developers.google.com/android/images#walleye) alongside `download/` and `walleye/` in this folder. Keep the original factory ZIP intact. Do not run the factory flashing scripts. The only network request made by `--fetch-wifi` retrieves the [WCN3990 firmware](../byof-firmware-extractor/README.md) from linux-firmware.

```sh
(cd download && sha256sum --check --strict SHA256SUMS.txt) &&
python3 walleye/pixel2-linux-wizard.py prepare --fetch-wifi \
  --factory-zip ./walleye-rp1a.201005.004.a1-factory-0c23f6cf.zip
```

Check that all six files report `OK`. The wizard checks your local firmware before downloading the Wi-Fi file and asking you to choose a password. Use English letters, numbers, spaces and ASCII punctuation. Tap `#+=` for symbols. The terminal hides both entries. If they differ, enter your password twice again in the same window.

The wizard generates an SSH key pair in `session/`. Keep this folder private on your computer. Only the public key goes to the phone. For another trial, use a new `--work-dir` throughout.

- Already extracted the Google download? Replace `--factory-zip` and its path with `--factory-dir ./walleye-rp1a.201005.004.a1`. Leave the image ZIP inside intact.
- For offline preparation, use `--atheros-firmware` with a [local `firmware-5.bin` or `firmware-5.bin.zst`](../byof-firmware-extractor/README.md) in place of `--fetch-wifi`. With `--firmware-dir` the complete tree already supplies Wi-Fi firmware.
- Use `--authorized-key ./es-key.pub` to supply your own key, `--timezone Asia/Shanghai` for local time or `--password-file` for a private single-line file with mode 600. The default time zone is UTC. Choose a city name such as `America/Los_Angeles` in place of an older alias like `US/Pacific`. `prepare` and `send --dry-run` work without a phone.

## Start from Android

Keep the wizard and the `download/` directory from the same ZIP together. Check the computer's clock before you start. The phone uses this time for the offline trial and the time zone chosen during preparation.

**Charge first.** The desktop checks for at least 30% battery and a battery temperature of 0 °C to below 42 °C. Allow extra charge for startup. Fastboot's battery check alone cannot confirm these conditions.

**Keep USB connected and [save your work](#save-your-work) early.** After a minute on battery, the phone can stop containers and shut down if charge is at or below 20% or two consecutive readings are below 3.48 V. The minute starts when the phone detects the loss of external power. Shutdown erases trial files and volumes.

Power off the [Pixel 2](https://lineageos.github.io/lineage_wiki/devices/walleye/), then hold **Volume Down + Power** until Fastboot appears. Check for the unlocked device state. Connect just this phone with a trusted data cable. The first transfer is unencrypted. No USB debugging is needed.

To check the hardware revision, run `fastboot getvar hw-revision` or use the path to your Windows `fastboot.exe` in place of `fastboot`. Only MP1 has been tested for Linux touch input. Some early boards power the touchscreen differently.

Run **one** of the commands below. On Linux, put `fastboot` on your PATH. With Windows managing the USB connection, use the second command in WSL 2 and replace the example with your own path to `fastboot.exe`.

```sh
python3 walleye/pixel2-linux-wizard.py start
```

```sh
python3 walleye/pixel2-linux-wizard.py start --fastboot /mnt/c/platform-tools/fastboot.exe
```

Add `--check` for a read-only check in Fastboot. Run without `--check` to start. The wizard checks the release, phone model, unlock state, bootloader, radio, current slot and battery status. It boots from RAM and checks that the direct USB route points to the LiveCD before sending the system and owner files. Keep the cable attached. Do not use `send` while `start` is running.

If Linux Fastboot reports `no permissions`, check the [Android USB rules](https://developer.android.com/studio/run/device). On Ubuntu or Debian install `android-sdk-platform-tools-common`. Check `id -nG` for `plugdev` and sign in again after a group change. Reconnect the phone and repeat `start --check` as your usual user.

If Windows does not detect the phone in Fastboot, check Device Manager for **Android Bootloader Interface**. Install the [Google USB Driver](https://developer.android.com/studio/run/win-usb) if needed. Repeat the check with the same Fastboot program.

After both file counters reach 100%, wait for the phone to verify them and prepare Debian. The wizard reports both steps. Leave the cable connected until the login screen appears.

At `OK SWITCH_ROOT`, wait for the login page. Sign in as `user` with the password you chose. The globe on the top bar opens the browser. Tap the terminal icon to switch back while keeping your page open. To close the browser, tap **×** at the right end of its toolbar.

After [saving your work](#save-your-work), choose **Power → Restart → Restart** in Control Center. Check that your original system starts and you can still open your files. If the first USB stage exceeds 300 seconds, the phone requests Fastboot. If you see that screen, choose **Start**. Leave the slot and partitions unchanged.

**To leave before signing in**, tap **Exit trial → Restart** on the login screen. **Cancel** keeps the trial running. If you forgot the password, start the next trial with a new directory, for example `--work-dir session2` on both `prepare` and `start`. If you have already signed in and the screen is locked, save your work from a paired computer before restarting.

If you see **Could not restart**, finish any transfers and close other sessions before trying again. You can also sign in, save your work and use **Control Center → Power → Restart**.

**If the screen stays dark after handoff**, allow time for the desktop to start. A short press of Power wakes a blanked login screen. If you have already verified this session's SSH identity, inspect `systemctl status pixel2-graphics` and use `sudo systemctl reboot` to exit.

If account setup completed, the cable also provides a USB serial console. In a serial terminal, select the port that appeared for this trial (Windows Device Manager lists it under **Ports**). Use 115200 baud, 8 data bits, no parity, one stop bit and no flow control. Press Enter. At `walleye-server login:` enter `user`, then your trial password. Use `sudo systemctl reboot` to restart, or type `exit` and wait for the login prompt before closing the terminal. Closing the serial window alone can leave you signed in.

If no login or restart control responds, hold Power until the phone restarts. Charge it and let the battery reach the allowed temperature before another attempt.

### Typing on the desktop

- Tap the keyboard at the top left or press **Volume Up** to show or hide the keyboard.
- Tap the globe to open the browser or return to your page. **⌂** opens local settings. If the page stops working and **Reload page** appears, tap it to try again. Unsaved form input may be lost.
- For a local web service, tap the address bar and type the private IP address and port. The browser adds `http://`. To type a colon, tap **#+= → ⇧ → :** and then **ABC** to go back to letters.
- In the terminal, tap **CTRL** then **C** to interrupt a command. The pipe key `|` is next to **ALT**. Tap the terminal icon after `exit` to get a new prompt.
- For long commands or Chinese input, [connect from your computer](#connect-after-login). The on-screen keyboard has no Chinese input method.

### First Wi-Fi connection

Open **Control Center → Network → Wi-Fi**. Tap **Refresh** if your network is missing. Choose the network, check its security type, and enter the Wi-Fi password on the phone. Tap **Connect**. You can tap **Cancel** while waiting for a connection. If you leave the panel, reopen Wi-Fi to check the result. Once connected, check the network name and address on the Network page. Your computer can continue using USB.

Most routers assign an address automatically. If your network requires a fixed address, select **Manual IPv4** before connecting. Enter the address assigned to this phone and the prefix length. Add the gateway and DNS server if your network uses them. Leaving the gateway blank keeps this connection local. Only use an address reserved for this phone.

To leave a network, select the **Connected** row and tap **Disconnect**. This ends Wi-Fi connections, including any remote shell using that link. USB stays available. New personal Wi-Fi connections use a [volatile NetworkManager profile](https://networkmanager.dev/docs/api/latest/gdbus-org.freedesktop.NetworkManager.html). Disconnecting removes that profile, including the password and any manual address. **Open** indicates a network without Wi-Fi encryption. Networks that need enterprise credentials require a profile set up outside this panel.

If you see **No reply from the network**, check that the hotspot or router is still available and tap **Refresh**. A Windows Wi-Fi Direct hotspot can stay visible when it is not responding. If the phone joins but gets no address, check whether the router assigns addresses automatically. Keep USB connected so you can [save files](#save-your-work) even when Wi-Fi is unavailable.

### Local proxy settings

Tap the globe to open the browser. Use **⌂** on the toolbar to return to **Proxy Settings** from another page. Both proxies are initially off.

If your file is on the computer, [pair over USB](#connect-after-login) first. Replace `profile.yaml` with the path to your file. The wizard copies a regular file into **Home** on the phone under its original name. It leaves existing files intact. Choose a new filename if needed.

```sh
python3 walleye/pixel2-linux-wizard.py upload ./profile.yaml
```

1. In **Import Config**, choose the file from **Home**, or paste the text. Use a trusted configuration up to 8 MiB.
2. Check **Target core** before applying. Choose **Mihomo** for YAML or **sing-box** for JSON. Selecting a file sets this using its extension. Pasting text keeps the current selection.
3. Tap **Validate and apply**. Changes to a running profile restart that service. Keep your edits on the computer too. Applying changes in the browser leaves the uploaded file unchanged.
4. Tap **Mihomo** or **sing-box** to enable it. **Configured** shows the application ports. **Control** is for management. With Mihomo you can open **Zashboard**. Tap **⌂** to return, then **Off** to stop the proxy. Profiles last until the trial ends.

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

**Linux** — find the new USB adapter with `ip -br link`. In a second terminal, use `ip -br -4 address show dev NAME` with its actual name. Check `ip -4 route get 169.254.77.2`. It should name that adapter, show a `src` address starting with `169.254.` and have no `via` gateway. The phone can reply only within that subnet. If the adapter has no IPv4 address, set `nic` below to its name. Leave your usual network alone.

When NetworkManager manages this adapter, `nmcli device status` lists it without the state `unmanaged`. Use a [temporary profile](https://networkmanager.dev/docs/api/latest/nmcli.html) so the computer stops waiting for DHCP on this cable. Keep the terminal open for cleanup.

```sh
nic=NAME
link=pixel2-trial-$$
sudo nmcli connection add save no type ethernet ifname "$nic" con-name "$link" \
  connection.autoconnect no ipv4.method manual ipv4.addresses 169.254.77.1/16 \
  ipv4.never-default yes ipv6.method disabled &&
sudo nmcli connection up id "$link" ifname "$nic" &&
ip -4 route get 169.254.77.2
```

After saving your work and leaving the trial, remove this profile from the same terminal with `sudo nmcli connection delete id "$link"`.

For an **unmanaged** adapter, check the flags in `ip link show dev NAME` with its real name. If the flags lack `UP`, run `sudo ip link set dev NAME up`. Add the address with `sudo ip address add 169.254.77.1/16 dev NAME`, then check the route again. If the same adapter is still present after use, remove only the address you added with `sudo ip address del 169.254.77.1/16 dev NAME`. Use `sudo ip link set dev NAME down` only if you brought it up.

**WSL 2** — Windows owns the USB adapter. In Windows PowerShell run `Get-NetAdapter` and [`Find-NetRoute -RemoteIPAddress 169.254.77.2`](https://learn.microsoft.com/en-us/powershell/module/nettcpip/find-netroute). Look for the phone's adapter, an `IPAddress` starting with `169.254.` and a `NextHop` of `0.0.0.0`. WSL with NAT can show its virtual gateway. Leave that virtual adapter unchanged. Run the wizard in WSL.

If `start` is still waiting, fix the address in a second terminal and let it continue. If it stopped with **USB route not verified** before sending anything, confirm the direct route, then use the command below while the phone is still waiting. A manual boot uses the same command. The 300-second window begins at boot. Do not run two senders. If the phone has returned to Fastboot, begin again with `start`.

```sh
python3 walleye/pixel2-linux-wizard.py send --release-dir download --work-dir session
```

`send` checks the USB adapter and the route before transferring your files. `OK SWITCH_ROOT` marks the handoff to Debian. Wait for the phone's login page, then sign in as `user` with your chosen password. Press Power briefly to turn the display off or on. The public image has no automatic desktop reboot timer. If the first stage stops in Fastboot, verify the original slot before restarting it normally. Do not switch slots to retry a transfer.

### Reading Control Center

- **Auto · Hold** means external power is connected and the charging controller has paused battery charging. In automatic mode it normally pauses at 80% and resumes at 70% when the battery temperature permits.
- **Docker** checks the Docker service. **LXC** checks LXC startup and its network bridge service. A green dot means these services are active. Check the application at its own address and port.
- **Temporary storage in RAM** shows free space for the writable system (including LXC) and for Docker. **Archive limit** estimates the room for one save under current load. These areas share the phone's RAM. Press Volume Up to hide the keyboard if you need more screen space.

## Connect after login

Keep USB connected. On the phone, open **Control Center → Network → SSH fingerprint**. On the computer, verify the session with the wizard. It uses key-only SSH to `user@169.254.77.2` on port 22.

```sh
python3 walleye/pixel2-linux-wizard.py connect --check
```

Compare the full `SHA256:` fingerprint on both screens. Only type `yes` if they match. The wizard checks the trial identifier before starting a shell or copying files. If a host key changes unexpectedly, stop. A new boot creates a different host key. For a new trial, use a fresh directory at `prepare` and keep the old record.

- Run `python3 walleye/pixel2-linux-wizard.py connect` to work in the phone's terminal. Run `exit` to return to your computer.
- If you chose `--work-dir session2`, add that option to every command for this trial, including `connect`, `upload` and `save`.
- If you prepared with `--authorized-key`, include `--identity /path/to/private-key` with `connect`, `upload` and `save`. The private key stays on your computer.

**If the cable comes loose** and the same trial is still running, plug it back in. From the original folder, run `connect --check` with the same options. Once verified, use `connect`, `upload` or `save`. If it cannot connect, [check the USB route](#check-the-usb-route). A temporary NetworkManager profile has automatic connection turned off. If the profile still exists, bring it up again in the original terminal with `sudo nmcli connection up id "$link" ifname "$nic"`. Leave the phone running.

## Save your work

**Restarting clears the trial.** After [checking the phone](#connect-after-login), run only the commands you need on your computer. Use your own names and a new output file each time. Stop writes first and keep the USB cable connected until the transfer finishes.

```sh
python3 walleye/pixel2-linux-wizard.py save --file notes.txt --output notes.txt
```

The file path is relative to the phone user's home folder. Use a regular file outside hidden folders. Links and hidden files are excluded. For a regular file in the home filesystem, the wizard uses a temporary hard link so it needs no second copy of the data on the phone.

To save a folder, use `--dir`. The archive contains the **contents** of the folder, including subfolders. Hidden items, symbolic links and special files stop the export. Hard links are saved as separate files. Choose a folder of ordinary files. Inspect the archive before restarting.

```sh
python3 walleye/pixel2-linux-wizard.py save --dir "Trial notes" --output notes.tar
tar -tf notes.tar
mkdir -m 700 restored-notes &&
tar --no-overwrite-dir --same-permissions -xf notes.tar -C restored-notes
```

Open a file in `restored-notes` to check the result. Use another new directory for each archive. Keep the extracted files separate from your trial tools and keys.

The phone stages each archive in `/tmp`. The archive size limit is the smaller of free space there and half the currently available RAM. This leaves memory for active services. If a folder is too large, save smaller folders or individual files.

For a tagged Docker image, check free space in **Power & Hardware → Temporary storage in RAM** first. Docker can need temporary space for uncompressed layers on its own RAM disk as well as space for a complete archive in `/tmp`. [Saving an image](https://docs.docker.com/reference/cli/docker/image/save/) excludes changes to a running container and its mounted volumes.

```sh
python3 walleye/pixel2-linux-wizard.py save --image app:1 --output image.tar
```

**Before stopping any container**, check how its data is stored. Docker can [delete anonymous volumes when a container started with `--rm` exits](https://docs.docker.com/engine/storage/volumes/#remove-anonymous-volumes). For that setup, export from the running application first. For a named volume, stop all containers using it before copying. Choose a trusted local image with `tar` and no declared volumes. The wizard runs `tar` as root inside the tool container with networking disabled and a read-only data mount. This option saves ordinary files and directories. It rejects links and omits ACLs and extended attributes. For databases or software that needs additional metadata, also use the application's own backup tools.

```sh
python3 walleye/pixel2-linux-wizard.py save --volume appdata --tar-image tools:local --output data.tar
```

For a multi-container application, record each image tag, volume name and mount point. Keep the Compose file, `.env` and any credentials separately in private storage. The folder export rejects hidden files.

**Restore on the destination Docker host.** Load saved images with `docker image load -i image.tar`. Use a trusted local `tools:local` image for that host's architecture with `tar --numeric-owner`. Run the following once per data archive. Keep the printed volume name. The archive starts at `./`, so extracting it in full preserves the top directory's permissions and numeric user and group IDs.

```sh
restored=$(docker volume create) &&
printf '%s\n' "$restored" &&
docker run --rm -i --pull=never --network=none --read-only --user 0:0 \
  --mount "type=volume,source=$restored,target=/data,volume-nocopy" \
  --entrypoint tar tools:local --numeric-owner -xpf - -C /data < data.tar
```

Mount the new volume by its printed name at the original application path. Read back an item you recognize before relying on the backup.

Wait for **Saved** and open the file on your computer. For an archive, inspect it with `tar -tf image.tar` or `tar -tf data.tar`. If a step fails, leave the phone running and correct the problem before restarting. When everything you need is safe, choose **Power → Restart → Restart** in Control Center.

## Install on the phone

**Experimental, MP1 only. Installation destroys Android user data.** Both slots use the same data partition. Switching slots cannot bring back files. Back up the phone to a different device. Keep the complete [Google factory ZIP](https://developers.google.com/android/images#walleye) for recovery. This installation uses unencrypted ext4. Keep the bootloader unlocked. Use a trusted USB cable and stable power. The installer requires at least 50% battery at 0 to below 42 °C.

Choose **Install on phone** in setup. First verify that you can sign in to the trial, type, wake the screen and use Control Center. Compare the entire SSH fingerprint with **Network** on the phone. If it differs, cancel. The private session stores the device serial locally. The wizard checks that Fastboot and Debian identify the same MP1, then checks the active slot's stock boot image, device tree overlay and boot metadata against the original factory ZIP. Modified devices are rejected. Review the displayed slot and capacity. Only after backing up, select the confirmation and type the exact phrase shown. Until you choose **Erase and install**, you can cancel without formatting storage.

Prefer the terminal? Start with this package's `prepare`, `start` and `connect --check` commands. Keep the original session and run the read-only check.

```sh
/usr/bin/python3 walleye/pixel2-linux-wizard.py install --check --factory-zip ./walleye-rp1a.201005.004.a1-factory-0c23f6cf.zip
```

To install, change `--check` to `--apply`. Enter the trial password and confirm the displayed phrase in the terminal. An empty response cancels. The phone installs the clean Debian system with your prepared firmware, time zone, login and SSH public key. Export any work you created in the trial separately. The installer verifies the new filesystem before writing and reading back the active boot partition. The other boot slot, DTBO, vbmeta, bootloader and radio partitions stay untouched.

**If interrupted**, keep power connected. The phone handles writing locally after transfer. Reconnect USB and run `/usr/bin/python3 walleye/pixel2-linux-wizard.py install --status` in the original directory. Do not start another installation or reboot during a write. For a failed service, review `sudo journalctl -u walleye-install.service` in the same RAM session. If the transfer failed before a service was created, restart a clean trial. After formatting starts, assume the old data is lost even if the boot image is unchanged.

**After write verification**, choose **Power → Restart** on the phone. Sign in as `user`, create a file and confirm it survives another restart without a computer. Use the new fingerprint shown under **Network** when connecting to the installed system. The trial's saved host key no longer applies. Use `ssh -i session/es-key user@169.254.77.2` over direct USB, comparing the displayed fingerprint before accepting it. Choose **Remember and auto-connect** for Wi-Fi only if you want automatic connections. Use **Forget network** to remove a saved network.

**Restoring Android erases the phone again.** If Debian cannot start or you want to return to Android, use Volume Down + Power to enter Fastboot. Follow [Google's factory restoration instructions](https://developers.google.com/android/images#walleye) with the original complete walleye download and current [Platform Tools](https://developer.android.com/tools/releases/platform-tools). Run the original factory script only for intentional restoration. Never relock the bootloader with Debian installed.

## 中文说明

**原厂 Android 的试用功能还在实测。** 仅适用于小屏 Pixel 2（`walleye`）。在「设置 → 关于手机 → 版本号」确认是 Android 11 的 `RP1A.201005.004.A1`，并确认平时能够正常开机。原厂 Android 启动试用、退出后回到 Android 的全过程仍需真机确认。请使用备用机。

**引导程序必须已经解锁。** 如果 Fastboot 显示 `locked`，请停止。[解锁会清空手机数据](https://source.android.com/docs/core/architecture/bootloader/locking_unlocking)。内存试用保留手机分区。只有另行确认[永久安装](#永久安装与恢复)才会改写手机存储。大屏 Pixel 2 XL 无法使用。

**图形向导。** 按下方说明安装工具、解压发行包后，在解压目录运行 `/usr/bin/python3 walleye/pixel2-linux-wizard.py --lang zh setup`。支持 Linux 图形桌面和 WSLg。Windows 用户请选择 Windows 版 `fastboot.exe`。密码同时用于登录和解锁，永久安装后继续使用。向导会显示电脑上的会话目录。再次准备时会新建 `session2` 等目录，使用下方命令时请用 `--work-dir` 指定对应目录。

### 第一步　准备电脑

使用 Linux 或 WSL 2 和 [Android 平台工具](https://developer.android.com/tools/releases/platform-tools)。下载和解压后，请再预留 1 GiB 空间。在 Ubuntu 24.04 或 Debian 13 中安装依赖，只需要一次。

```sh
sudo apt install python3 python3-gi gir1.2-gtk-3.0 unzip openssl openssh-client iproute2 android-sdk-libsparse-utils e2fsprogs mtools curl zstd
```

在 Linux 主目录新建空文件夹，避免与其他版本混在一起。WSL 2 也请把解压后的文件和 `session/` 放在 `~/` 下，确保 SSH 私钥权限生效。在下载试用 ZIP 的目录里执行以下命令。如果目标目录已经存在，请把三行里的 `pixel2-es` 都改成同一个新目录名，压缩包的文件名保持原样。

```sh
mkdir -m 700 ~/pixel2-es &&
unzip -q pixel2-es-v1.0.zip -d ~/pixel2-es &&
cd ~/pixel2-es
```

把你自己的 [Google 原厂压缩包](https://developers.google.com/android/images#walleye)放到这里，与 `download/` 和 `walleye/` 并列。保留原厂 ZIP 即可，**请勿运行里面的刷机脚本**。

```sh
(cd download && sha256sum --check --strict SHA256SUMS.txt) &&
python3 walleye/pixel2-linux-wizard.py --lang zh prepare --fetch-wifi \
  --factory-zip ./walleye-rp1a.201005.004.a1-factory-0c23f6cf.zip --timezone Asia/Shanghai
```

确认六项校验均通过。向导先检查本地原厂文件，再按需获取 Wi-Fi 固件，最后提示设置密码。示例使用中国标准时间。选择其他时区时，请用手机支持的城市名称，省略 `--timezone Asia/Shanghai` 则使用 UTC。

按提示输入两次自己设置的密码。输入时终端不会显示字符。两次不一致时，在原窗口重新输入即可。手机登录和解锁键盘支持英文字母、数字、半角空格和半角符号，点按 `#+=` 可以切换到符号键盘。

向导会生成本次 SSH 密钥。请将私人目录 `session/` 留在自己的电脑上。只想检查发送文件时，可以运行 `python3 walleye/pixel2-linux-wizard.py send --dry-run`。

原厂包已经解压过时，把 `--factory-zip` 和后面的路径一起替换成 `--factory-dir ./walleye-rp1a.201005.004.a1`，里面的 ZIP 保持原样。再次准备时，为两步指定同一个新目录，例如 `--work-dir session2`。

**Wi-Fi 固件下载失败时**，可提前[准备本地固件](../byof-firmware-extractor/README.md#中文)。把 `--fetch-wifi` 换成 `--atheros-firmware ./firmware-5.bin`。Ubuntu 上已有的 `firmware-5.bin.zst` 也可以直接指定。

### 第二步　从手机内存启动

请使用同一份 ZIP 里的向导和 `download/` 目录。开始前看一下电脑时间是否准确。离线试用时，手机采用电脑发送文件时的时间和准备时选择的时区。

**先充好电，再进入 Fastboot。** 桌面启动时要求电量至少 30%，电池温度不低于 0 ℃ 且低于 42 ℃。请为启动耗电留出余量。Fastboot 的电量检查通过时，桌面的要求仍可能未满足。

**保持 USB 连接，及时[把试用数据保存到电脑](#把试用数据保存到电脑)。** 手机检测到外部供电断开、开始使用电池满一分钟后，如果电量不高于 20%，或连续两次测得电压低于 3.48 V，就可能停止容器并关机。关机后，试用里的文件和数据卷都会消失。请尽早保存，电量降到 20% 时可能已经来不及。

[小屏 Pixel 2](https://lineageos.github.io/lineage_wiki/devices/walleye/) 关机后，同时按住**音量减和电源键**进入 Fastboot。确认显示 `unlocked`。电脑只连接这台手机，使用可信的数据线。首次 USB 传输未经加密。无需开启 Android 的 USB 调试。

用 `fastboot getvar hw-revision` 可以查看硬件版本。Windows 用户请把 `fastboot` 换成自己电脑上的 `fastboot.exe` 路径。Linux 触控目前只在 MP1 上实测过，部分早期主板的触屏供电接法不同。

下面两条命令**只选一条**。Linux 的 `fastboot` 已经加入搜索路径时，运行第一条。

```sh
python3 walleye/pixel2-linux-wizard.py --lang zh start
```

如果由 Windows 管理 USB，在 WSL 2 运行这条命令，将示例路径换成自己电脑上的 `fastboot.exe` 路径。

```sh
python3 walleye/pixel2-linux-wizard.py --lang zh start --fastboot /mnt/c/platform-tools/fastboot.exe
```

加上 `--check` 可以先读取手机状态，手机会停留在 Fastboot。正式试用时去掉这个参数。向导检查机型、解锁状态、引导程序、基带、当前启动槽和电池状态，确认 USB 网络直接通往试用系统后自动发送文件。请保持连接，不要同时运行 `send`。若网络没有准备好，参照 [USB 连接说明](#check-the-usb-route)检查手机对应的网卡。

**原生 Linux 提示 `no permissions` 时**，参考 [Android 的 USB 访问规则](https://developer.android.com/studio/run/device)。Ubuntu 或 Debian 可以安装 `android-sdk-platform-tools-common`，用 `id -nG` 查看当前用户是否属于 `plugdev` 组。调整用户组后需要重新登录。重新连接手机，用原来的普通账号运行 `start --check`。

**USB 网络没有就绪时**，Windows 用户请在 PowerShell 中运行 `Find-NetRoute -RemoteIPAddress 169.254.77.2`。设备应是手机网卡，`IPAddress` 以 `169.254.` 开头，`NextHop` 为 `0.0.0.0`。实测使用 Windows 管理 USB、WSL 2 运行向导。请保持 WSL 虚拟网卡原样。

原生 Linux 联机仍待实测。在第二个终端用 `ip -br link` 找到新出现的手机 USB 网卡，把 `ip -br -4 address show dev NAME` 里的 `NAME` 换成网卡名，查看它的地址。再运行 `ip -4 route get 169.254.77.2`。如果结果指向手机网卡、`src` 以 `169.254.` 开头且没有 `via`，保留原设置。手机只能在这个网段内回复电脑。

若手机网卡没有 IPv4 地址，用 `nmcli device status` 确认它由 NetworkManager 管理，再把[上方命令](#check-the-usb-route)中的 `NAME` 换成该网卡名，创建临时连接。退出试用后在同一终端用 `sudo nmcli connection delete id "$link"` 移除它。标为 `unmanaged` 的网卡请看该段的 `ip` 命令。只撤销这次添加的地址和启用操作。

向导仍在等待时，交给它继续。若 `start` 已因无法确认 USB 直连而停止，且尚未发送文件，请先确认路由直接通往试用手机。在手机启动起算的 300 秒内，可以用 `python3 walleye/pixel2-linux-wizard.py --lang zh send` 接着发送。自定义过 `--work-dir` 时请沿用同一目录。已经回到 Fastboot 时，重新执行 `start`。

如果 Windows 没有检测到手机，请在设备管理器里查找 **Android Bootloader Interface**。缺少驱动时安装 [Google USB 驱动](https://developer.android.com/studio/run/win-usb)，再用同一个 Fastboot 程序检查。手动执行 `send` 时，向导也会核对 USB 设备和直连网络。

### 登录和退出

两项进度都到 100% 后，手机还要核对文件并准备 Debian。向导会提示这两个步骤。请保持数据线连接，等待登录页出现。

看到 `OK SWITCH_ROOT` 后等待登录页，输入 `user` 和刚才设置的密码。短按电源键可以熄屏或亮屏，音量加控制屏幕键盘，音量减旋转屏幕。右上角的控制中心提供亮度、锁屏和重启等操作。桌面闲置三分钟后会锁屏，后台服务继续工作。

**还没登录就想退出，或忘记刚设置的密码**，点登录页右上角 **Exit trial → Restart**。点 **Cancel** 可以继续试用。下次用新目录重新设置密码，例如给 `prepare` 和 `start` 都加上 `--work-dir session2`。如果已经进入过桌面，只是忘了锁屏密码，请先从已配对的电脑取回需要的文件。

如果看到 **Could not restart**，请先等文件传完，退出其他登录会话再试。也可以登录桌面，保存文件后从控制中心选择 **Power → Restart**。

**交接后一直黑屏时**，先给桌面留一点启动时间。如果登录页已经运行并自动熄屏，短按一次电源键就能唤醒。已经核实本次 SSH 身份的电脑可以运行 `systemctl status pixel2-graphics` 检查桌面，再用 `sudo systemctl reboot` 退出。

如果手机已经建好账户，还可以通过同一根 USB 线登录串口。Windows 用户在设备管理器的「端口」下找到本次试用新出现的 COM 端口。在串口终端选择这个端口，设置为 115200 波特、8 位数据、无校验、1 位停止位、无流控。按回车，看到 `walleye-server login:` 后输入 `user`，再输入试用密码。运行 `sudo systemctl reboot` 重启。只想退出串口时，请输入 `exit`，等登录提示再次出现再关闭窗口。直接关闭窗口可能保留登录状态。

如果所有登录和重启操作都没有响应，持续按住电源键直到手机重启。下次试用前确认电量和温度合适。

**桌面输入**

- 点左上角键盘图标或按音量加，可以显示或隐藏键盘。
- 点地球图标打开浏览器。访问内网网页时，在地址栏输入内网 IP 和端口即可，浏览器会补上 `http://`。输入冒号时依次点 **#+= → ⇧ → :**，再点 **ABC** 返回字母键盘。
- 点顶栏终端图标可以切回命令行并保留网页。浏览器右端的 **×** 用于关闭浏览器，加载中的 **■** 用于停止载入网页。
- 再点地球图标可以回到刚才的网页，点 **⌂** 打开本机设置。如果网页停止工作，出现 **Reload page** 时可以点按重新加载。尚未提交的表单内容可能会丢失。
- 想中止命令时，先点 **CTRL**，再点 **C**。管道符 `|` 在 **ALT** 旁边。输入 `exit` 后，再点终端图标就能回到命令提示符。
- 屏幕键盘没有中文输入法。输入中文或较长的命令时，可以[用电脑连接手机](#用电脑连接手机)。

点按顶栏电池可以查看 **Power & Hardware**。**System + LXC** 和 **Docker** 分别显示剩余空间，二者都使用手机内存。**Archive limit** 是此时单份归档可用的容量估计。

在控制中心打开 **Network**。**Docker** 旁的绿点表示 Docker 服务正在运行。**LXC** 旁的绿点表示 LXC 启动服务和网桥服务都已启用。查看应用时，请使用它自己的地址和端口。

### 首次连接 Wi-Fi

点按右上角的控制中心，依次选择 **Network → Wi-Fi**。找不到网络时点按 **Refresh**。确认名称和加密方式，在手机上输入 Wi-Fi 密码，点按 **Connect**。等待时可以点 **Cancel** 取消。中途关闭面板后，重新打开 Wi-Fi 就能查看结果。连接成功后会回到网络详情页，那里可以查看网络名称和分配到的地址。电脑仍可通过 USB 连接手机。

多数路由器会自动分配地址。如果网络需要固定地址，请在连接前勾选 **Manual IPv4**，填写为这台手机分配的地址和前缀长度。按需填写网关和 DNS 服务器。网关留空时，手机只通过这个网络访问局域网。请勿使用其他设备的地址。

点按标有 **Connected** 的网络，再选择 **Disconnect** 即可断开。通过这个网络连接的远程终端也会断开，USB 仍可使用。控制中心为新加入的个人网络创建临时配置，断开后会删除密码和手动填写的地址。标为 **Open** 的网络没有 Wi-Fi 加密。需要企业认证的网络，请先在控制中心以外配置。

看到 **No reply from the network** 时，请先确认热点或路由器仍在工作，再点按 **Refresh**。Windows 临时热点有时仍会出现在列表里，却没有回应。如果已连上 Wi-Fi 但没拿到地址，请检查路由器是否会自动分配地址。建议保持 USB 连接，方便随时[把文件保存到电脑](#把试用数据保存到电脑)。

**重启会清除试用期间的文件、容器和数据卷。** 请先按下方步骤保存需要的内容。退出时，在控制中心选择 **Power → Restart → Restart**。确认原系统正常开机、原有文件可以打开。

如果最初的 USB 传输与校验在 300 秒内未完成，手机会尝试进入 Fastboot。看到该界面时选择 **Start**，保持原来的启动槽。

### 本机代理设置

点顶栏的地球图标打开浏览器。若看到其他页面，点工具栏的 **⌂** 回到 **Proxy Settings**。两种代理默认都关闭。

配置文件在电脑上时，先[通过 USB 核对手机身份](#用电脑连接手机)。把下面的 `profile.yaml` 换成自己的文件路径。向导会把普通文件按原名复制到手机主目录 **Home**。已有同名文件时，请先给电脑上的文件改名。

```sh
python3 walleye/pixel2-linux-wizard.py --lang zh upload ./profile.yaml
```

1. 展开 **Import Config**，从 **Home** 选择文件，或者直接粘贴内容。请选择可信来源的配置，最大 8 MiB。
2. 核对 **Target core**。YAML 选 **Mihomo**，JSON 选 **sing-box**。选择文件时会按扩展名自动切换，粘贴文字时会保留当前选项。
3. 点 **Validate and apply** 保存。正在运行的配置更新后，对应服务会重启。网页里的编辑仅保存在本次试用中，**Home** 里的原文件保持不变。请在电脑上也保留修改后的内容。
4. 点 **Mihomo** 或 **sing-box** 启用。应用使用 **Configured** 显示的端口，**Control** 是管理地址。Mihomo 运行时可以打开 **Zashboard**。点 **⌂** 返回设置页，再点 **Off** 停止代理。

### 用电脑连接手机

保持 USB 连接。在手机上打开 **控制中心 → Network → SSH fingerprint**。在电脑的解压目录中运行下面的命令。向导通过 SSH 连接 `user@169.254.77.2` 的 22 端口，只接受密钥登录。

```sh
python3 walleye/pixel2-linux-wizard.py --lang zh connect --check
```

逐字核对两块屏幕上的 `SHA256:` 指纹。完全相同时才输入 `yes`。向导还会核对这次试用的身份。若指纹意外改变，请停止操作。手机每次启动都会生成新密钥，下一次试用请用新目录重新准备，保留旧记录。

去掉 `--check` 就可以在电脑上使用手机终端。输入 `exit` 返回电脑。自选过 `--work-dir session2` 时，本次试用的每条命令都请加上同样的参数。如果使用自备公钥，执行 `connect`、`upload` 和 `save` 时请加上 `--identity 私钥文件路径`。私钥留在电脑上。

**数据线松脱时**，如果手机还在本次试用中，请插好线，在原来的解压目录用相同参数运行 `connect --check`。确认身份后可继续使用 `connect`、`upload` 或 `save`。如果连不上，请先[核对 USB 网卡和地址](#check-the-usb-route)。原生 Linux 的临时 NetworkManager 连接关闭了自动连接。如果配置仍在，可以在创建它的终端运行 `sudo nmcli connection up id "$link" ifname "$nic"`。请保持手机运行，无需重新准备或发送系统。

### 把试用数据保存到电脑

先核对手机身份，暂停写入，保持 USB 连接。下面四种方式按需选用。请替换成自己的名称，每次指定一个还不存在的输出文件。

**保存普通文件。** 路径从手机用户的主目录开始，支持子目录。隐藏文件、隐藏目录和链接不在范围内。导出主目录所在文件系统中的单个文件时，手机无需再存一份副本。

```sh
python3 walleye/pixel2-linux-wizard.py --lang zh save --file notes.txt --output notes.txt
```

**保存文件夹。** 归档里直接存放所选目录的内容和子目录。目录中有隐藏内容、符号链接或特殊文件时，向导会停止。硬链接会保存为独立文件。保存后查看清单，解压到单独的新目录中，避免覆盖向导和密钥。打开 `restored-notes` 里的文件确认内容。

```sh
python3 walleye/pixel2-linux-wizard.py --lang zh save --dir "试用笔记" --output notes.tar
tar -tf notes.tar
mkdir -m 700 restored-notes &&
tar --no-overwrite-dir --same-permissions -xf notes.tar -C restored-notes
```

手机会在 `/tmp` 暂存归档。向导取该目录剩余容量和当前可用内存的一半中较小的值作为归档上限，给运行中的服务留出内存。目录太大时，请分批保存子目录或单个文件。

**保存 Docker 镜像。** 请先在控制中心的 **Power & Hardware** 页面查看临时存储空间。Docker 内存盘可能需要额外空间存放解压后的镜像层，手机的 `/tmp` 也要能容纳完整归档。镜像不包含容器运行期间写入的文件和挂载卷，请另行保存。

```sh
python3 walleye/pixel2-linux-wizard.py --lang zh save --image app:1 --output image.tar
```

**保存 Docker 数据卷。** 停止容器前，请先确认卷的类型。带 `--rm` 的容器退出时，Docker 可能会[同时删除匿名卷](https://docs.docker.com/engine/storage/volumes/#remove-anonymous-volumes)。这种情况请保持应用运行，先用应用自带的备份功能导出。若使用的是自己命名的卷，请先停止所有使用该卷的容器。把 `tools:local` 换成手机上已有的可信镜像，其中需要有 `tar`，且没有声明挂载卷。向导在工具容器内用 root 身份运行 `tar`，禁用网络，以只读方式访问卷里的文件。

这项操作用于普通文件和目录。遇到链接会停止，归档不包含扩展属性和访问控制列表。数据库或依赖特殊权限的应用，请同时使用应用自身的备份工具。

```sh
python3 walleye/pixel2-linux-wizard.py --lang zh save --volume appdata --tar-image tools:local --output data.tar
```

多个容器一起运行时，先记下每个镜像的标签、卷名和挂载位置。Compose 文件、`.env` 和登录凭据请另外保存在私人目录里。向导会拒绝导出含隐藏文件的文件夹。

**在接收数据的 Docker 主机上恢复。** 用 `docker image load -i image.tar` 逐个载入保存的镜像。将 `tools:local` 换成这台主机能运行的本地可信工具镜像，其中的 `tar` 需要支持 `--numeric-owner`。下面的命令会新建一个空卷，请记下输出的卷名。每份归档单独恢复一次。归档从 `./` 开始，完整解压可以保留最外层目录的权限和数字形式的用户、用户组编号。

```sh
restored=$(docker volume create) &&
printf '%s\n' "$restored" &&
docker run --rm -i --pull=never --network=none --read-only --user 0:0 \
  --mount "type=volume,source=$restored,target=/data,volume-nocopy" \
  --entrypoint tar tools:local --numeric-owner -xpf - -C /data < data.tar
```

按打印出的新卷名，把它挂到应用原来的位置。启动应用，打开一条熟悉的记录确认内容。

看到“已保存到”后，在电脑上打开文件确认内容。归档可用 `tar -tf image.tar` 或 `tar -tf data.tar` 查看。保存失败时请保持手机运行，确认文件已取回再退出试用。


### 永久安装与恢复

**目前仅适用于 MP1 备用机，仍待完整真机验收。永久安装会清除 Android 用户数据。** 两个启动槽共用用户数据区，切换槽位无法找回文件。请先把照片、文件和应用数据备份到其他设备，保留完整的 [Google 原厂 ZIP](https://developers.google.com/android/images#walleye)。Debian 系统盘未加密。请保持引导程序解锁。安装时电量至少为 50%，电池温度为 0 ℃ 至 42 ℃ 之间（不含 42 ℃），并保持 USB 供电。

1. 选择“安装到手机”。先在内存中试用，确认能登录、打字、亮屏和打开控制中心。
2. 在手机控制中心打开 **Network**，逐个字符核对 SSH 指纹。不同就取消。向导将设备序列号保存在电脑上的私有会话目录，核对 Fastboot 和 Debian 识别的是同一台 MP1。还会将当前槽的启动镜像、设备树覆盖层和启动验证资料与完整原厂包核对。已改装的启动分区无法通过检查。
3. 认真核对屏幕上的槽位和容量。完成备份后，才勾选确认框、输入本次确认文字并选择“清除数据并安装”。在这之前取消，手机存储仍保持原样。
4. 系统会安装一份干净的 Debian，沿用准备好的固件、密码、时区和 SSH 公钥。试用期间新增的文件请先另行导出。手机检查新文件系统后，最后写入并读回当前槽的启动镜像。另一槽的启动镜像、DTBO、vbmeta、引导程序和基带分区不变。
5. 显示写入核对完成后，在手机上选择 **Power → Restart**。用 `user` 登录，创建一个文件，不连接电脑再次重启，确认文件仍在。需要自动连接 Wi-Fi 时，勾选 **Remember and auto-connect**。选择 **Forget network** 可移除保存的连接。首次开机会生成新的 SSH 指纹。通过 USB 使用 `ssh -i session/es-key user@169.254.77.2`，先与手机上的新指纹逐项核对。

**命令行。** 用本包依次完成 `prepare`、`start` 和 `connect --check`，再用同一个会话目录运行只读检查。需要安装时，将下面的 `--check` 换成 `--apply`，按提示输入试用密码和本次确认文字。直接回车会取消确认。

```sh
/usr/bin/python3 walleye/pixel2-linux-wizard.py --lang zh install --check --factory-zip ./walleye-rp1a.201005.004.a1-factory-0c23f6cf.zip
```

**中断处理。** 文件传完后由手机独立执行写入。连接中断时请保持供电，重新连接后在原目录运行 `/usr/bin/python3 walleye/pixel2-linux-wizard.py --lang zh install --status`。写入中不要重启或再次发起安装。若服务失败，在同一次内存试用中用 `sudo journalctl -u walleye-install.service` 检查具体阶段。如果只在传输时失败且尚未启动安装服务，可从头准备新的内存试用。只要格式化已经开始，即使启动镜像保持原样，也应按原数据已丢失处理。

**恢复 Android 会再次清除数据。** 如果 Debian 无法启动，或确定要恢复原厂系统，请按住音量减和电源键进入 Fastboot，使用完整的 walleye 原厂包和新版 [Platform Tools](https://developer.android.com/tools/releases/platform-tools)，遵循 [Google 原厂恢复说明](https://developers.google.com/android/images#walleye)。只有明确要恢复原厂时才运行原厂包中的恢复脚本。装有 Debian 时切勿重新锁定引导程序。
