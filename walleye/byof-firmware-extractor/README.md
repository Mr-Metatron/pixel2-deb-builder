# Walleye firmware inputs · 机主固件

The [LiveCD wizard](../wizard/README.md) reads firmware locally. Supply one of these sets. Choose files you are entitled to use and keep them private. The [catalog](walleye-files.json) contains the expected names, lengths and digests.

1. **Factory ZIP.** Supply the original 5-inch Pixel 2 (`walleye`) Android 11 build `RP1A.201005.004.A1` and the separate WCN3990 file below. Get the ZIP from [Google's factory image page](https://developers.google.com/android/images#walleye). Leave the ZIP intact. The helper reads only the listed files from vendor and modem images. It runs no flashing scripts. Allow several GiB of temporary space.
2. **Extracted partitions.** Supply `--vendor-dir` with a directory containing `firmware/` and `mbn/`, `--modem-dir` with a directory containing `image/`, and the WCN3990 file. Use the same stock build as above.
3. **Complete firmware tree.** Supply `--firmware-dir` with the parent of `usr/`. It must contain all 80 files at the catalog's target paths under `usr/lib/firmware/{ath10k,qca,qcom}/` and `usr/share/pixel2/modem-mcfg/`. All other files stay out of the archive.

The stock inputs provide 50 installed paths, including the board data alias and the Adreno, Bluetooth, IPA and modem firmware. They also provide 29 files for read-only carrier profile lookup. The mainline Wi-Fi driver additionally requires `ath10k/WCN3990/hw1.0/firmware-5.bin`. The [Debian 13 firmware-atheros file list](https://packages.debian.org/trixie/all/firmware-atheros/filelist) identifies this file. Use the exact WCN3990 hw1.0 path. The tool checks its content against the ES version.

On Debian 13 with `non-free-firmware` enabled, open the extracted release folder containing `download/`. These commands put the package in a new directory and extract it next to `download/`.

```sh
mkdir wifi-package
(cd wifi-package && apt download firmware-atheros)
dpkg-deb --extract wifi-package/firmware-atheros_*_all.deb ./atheros
```

Pass `--atheros-firmware ./atheros/usr/lib/firmware/ath10k/WCN3990/hw1.0/firmware-5.bin` alongside the factory ZIP or extracted partition directories. With a complete tree the wizard takes this file from the tree.

## 中文

[试用向导](../wizard/README.md)在电脑上提取机主自己的固件。[文件清单](walleye-files.json)列出匹配的路径、大小和校验值。请选择有权使用的文件，并将原始材料和生成的机主包保留在本地。以下三种输入任选一种。

1. **原厂压缩包。** 在 [Google 原厂镜像页面](https://developers.google.com/android/images#walleye)选择小屏 Pixel 2（`walleye`）的 Android 11 版本 `RP1A.201005.004.A1`。保持 ZIP 完整，另备下面的 Wi-Fi 固件。程序只提取指定文件，不执行原厂刷机脚本。请预留几 GiB 临时空间。
2. **已经解开的分区目录。** 提供同版本的 `--vendor-dir`、`--modem-dir` 和 Wi-Fi 固件。前者需要包含 `firmware/` 与 `mbn/`，后者需要包含 `image/`。
3. **完整固件目录。** 将 `--firmware-dir` 指向包含 `usr/` 的上级目录。需要按清单放齐 `usr/lib/firmware/` 下的固件和 `usr/share/pixel2/modem-mcfg/` 下的运营商配置，共 80 个文件。清单以外的文件不会打包。

原厂镜像提供 50 个固件安装路径和 29 个只读运营商配置文件。剩余的 Wi-Fi 固件可以从 [Debian 13 的 firmware-atheros 包](https://packages.debian.org/trixie/all/firmware-atheros/filelist)获取。在已启用 `non-free-firmware` 的 Debian 13 上，进入解压后能看到 `download/` 的目录，执行上方三条命令。生成的 `atheros/` 与 `download/` 并列。原厂压缩包和分区目录两种方式都需要加上 `--atheros-firmware ./atheros/usr/lib/firmware/ath10k/WCN3990/hw1.0/firmware-5.bin`。完整固件目录自带该文件。
