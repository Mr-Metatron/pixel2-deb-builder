<!-- SPDX-License-Identifier: GPL-3.0-only -->
# Pixel 2 terminal desktop

Run `bash es/desktop/build.sh OUTPUT_DIR` from the [kit root](../../README.md) with Python 3 and `dpkg-deb`. The script accepts absolute or relative output paths. It produces two architecture-independent Debian packages.

| Package | Contents |
| --- | --- |
| `pixel2-embedded-ui` | The greetd login, Sway session, Waybar, foot and tmux configuration, on-screen keyboard controls, gtklock and the WebKit browser |
| `pixel2-control-center-ui` | The GTK 4 panel for network, power, charging and hardware controls |

The login screen and desktop use the power key for the display. Volume Up toggles the on-screen keyboard. Volume Down rotates the display. The desktop locks and blanks after three minutes of inactivity. SSH and background services remain available.

The RAM trial login bar shows the SSH service state, username and **Exit trial**. Its confirmation defaults to **Cancel**. The greeter uses the existing local session's reboot permission without changing system policy.

The trial's Network Details page checks the Docker, LXC and LXC bridge services. Owners choose their own application ports. The main page skips these extra service queries and the proxy controller lookup.

During a RAM session, the LiveCD receiver sets `/run/walleye-livecd`. The panel shows the active USB link and keeps its settings read-only so the host can stay connected. The hardware page shows free space in the writable system (including LXC) and Docker separately. It also shows the archive limit based on half the available RAM and the free space in `/tmp`. Restarting or shutting down discards changes in RAM.

Waybar sends actions to the panel that Sway starts at login. The window stays hidden and collects no periodic readings until opened. The panel uses Cairo for its own widgets to avoid compiling shaders on the first tap. Sway still uses the GPU for composition.

The Wi-Fi page loads libnm on demand. Close the panel to let a connection finish or tap **Cancel** to stop it. A refresh within ten seconds of a scan reports the time of that scan. The phone's password keyboard disables key previews. New connections belong to the logged-in user and NetworkManager removes their volatile profiles on disconnect. The USB card can show the trial's SSH host fingerprint for pairing with the computer.

The globe opens the single-window browser. Launching it again without a URL keeps the current page. **■** stops a load and **×** requests [a normal page close](https://api.pygobject.gnome.org/WebKit-6.0/class-WebView.html#gi.repository.WebKit.WebView.try_close) before returning to the terminal. The native GTK file list opens inside the browser. Its **Cancel** and **Open** buttons stay visible at the normal portrait scale.

The local settings page has a dark background. Plain HTML pages use [WebKit's default white background](https://api.pygobject.gnome.org/WebKit-6.0/class-WebView.html#gi.repository.WebKit.WebView.set_background_color) so unstyled text stays readable. If the web process stops while the window remains open, **Reload page** lets the user decide when to try again.

## Sources and licenses

These scripts and configuration files use the [GNU GPL version 3](../../LICENSE) only. Both packages include the [MIT notice for the Catppuccin palette](../../release-ci/board/NOTICES.md).

The icon characters in Waybar and the control center use the installed Font Awesome face. Terminal glyphs use JetBrainsMono Nerd Font Mono. The font files and their license notices come from the separate `fonts-font-awesome` and `fonts-jetbrains-mono-nerd` packages. See `/usr/share/doc/<package>/copyright` for the notices on the device. The desktop packages include no font binaries or separate icon artwork.
