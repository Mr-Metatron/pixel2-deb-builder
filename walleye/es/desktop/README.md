<!-- SPDX-License-Identifier: GPL-3.0-only -->
# Pixel 2 terminal desktop

Run `bash es/desktop/build.sh OUTPUT_DIR` from the [kit root](../../README.md) with Python 3 and `dpkg-deb`. The script accepts absolute or relative output paths. It produces two architecture-independent Debian packages.

| Package | Contents |
| --- | --- |
| `pixel2-embedded-ui` | The greetd login, Sway session, Waybar, foot and tmux configuration, on-screen keyboard controls, gtklock and the WebKit browser |
| `pixel2-control-center-ui` | The GTK 4 panel for network, power, charging and hardware controls |

The login screen and desktop use the power key for the display. Volume Up toggles the on-screen keyboard. Volume Down rotates the display. The desktop locks and blanks after three minutes of inactivity. SSH and background services remain available.

During a RAM session, the LiveCD receiver sets `/run/walleye-livecd`. The panel shows the active USB link and keeps its settings read-only so the host can stay connected. The hardware page shows the temporary space available to the system and Docker separately. Restarting or shutting down discards changes in RAM.

## Sources and licenses

These scripts and configuration files use the [GNU GPL version 3](../../LICENSE) only. Both packages include the [MIT notice for the Catppuccin palette](../../release-ci/board/NOTICES.md).

The icon characters in Waybar and the control center use the installed Font Awesome face. Terminal glyphs use JetBrainsMono Nerd Font Mono. The font files and their license notices come from the separate `fonts-font-awesome` and `fonts-jetbrains-mono-nerd` packages. See `/usr/share/doc/<package>/copyright` for the notices on the device. The desktop packages include no font binaries or separate icon artwork.
