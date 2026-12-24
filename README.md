# pixel2-deb-builder

Native ARM64 (`ubuntu-24.04-arm`) GitHub Actions builder for open-source Debian 13 (`Trixie`) `.deb` packages and clean base rootfs tarballs targeting Google Pixel 2 (`walleye` / MSM8998) embedded Linux server setups.

## Scope & Public Boundary

- Contains **open-source build recipes and public Debian package lists only**.
- Never stores device firmware blobs, private keys, Wi-Fi credentials, SSH keys, hardware serial numbers, or personal configs.
- Local workstations download artifacts, verify `SHA256SUMS.txt`, persist them into local caches, and assemble device-specific images offline.

## Workflows

1. **Build ARM64 DEBs (`.github/workflows/build-debs.yml`)**
   Builds selected or all open-source `.deb` packages natively inside `debian:trixie` (`linux/arm64`) and outputs `*.deb`, `Packages`, `SHA256SUMS.txt`, and `build-manifest.json`.
   - `qbootctl`: Qualcomm A/B slot control CLI
   - `diag-router`: Qualcomm DIAG router (`linux-msm/diag`)
   - `tqftpserv`: Qualcomm TFTP firmware helper with read-only `/readonly/mbn/mcfg/configs/` mapping patch
   - `swclock-offset`: RTC software offset boot/shutdown service for read-only PMIC RTCs
   - `badwolf`: Minimalist WebKitGTK browser (`1.4.0`)
   - `wvkbd`: Wayland on-screen virtual keyboard (`0.21-4`), with `wvkbd-mobintl` and `wvkbd-pixel2`. The Pixel 2 layout defaults to `full,special` in both orientations. Use `--no-popup` to hide magnified key previews.
   - `gtklock-virtkb-module`: In-process password keyboard for Debian 13's `gtklock` 4.0. Load it with `gtklock --modules virtkb-module.so`.
   - `mihomo`: Native ARM64 `mihomo` binary packaged without auto-enabled systemd unit
   - `sing-box`: Native ARM64 `sing-box` glibc binary packaged without auto-enabled systemd unit
   - `zashboard`: Static WebUI assets installed under `/usr/share/pixel2-proxy/zashboard`

2. **Build Debian 13 Base Rootfs (`.github/workflows/build-base-rootfs.yml`)**
   Runs native ARM64 `mmdebstrap --arch=arm64 trixie` from `rootfs/debian13-trixie-base.json` and emits `debian13-trixie-arm64-base.tar.zst`, `dpkg-query.tsv`, `manifest.json`, and `SHA256SUMS.txt`.

3. **[Build Pixel 2 ES LiveCD](.github/workflows/build-public-release.yml)**
   Builds the original ES touch desktop, the RAM and installed boot images, reference DTBO, the owner setup tools and the source volumes. [Try or install Debian ES](walleye/README.md) · [Build and verify](walleye/BUILD.md).

The [image build kit](walleye/) and its workflow use [GPL-3.0-only](walleye/LICENSE), subject to the notices in that directory. The existing kernel and package recipes retain their own licenses.
