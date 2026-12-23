#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-only
set -euo pipefail
root=${1:?unbooted console root required}
board=$(dirname "$(realpath "$0")")
browser="$root/usr/libexec/walleye/browser"
install -d "$browser" "$root/etc/walleye" "$root/etc/xdg/waybar"
install -m644 "$board"/{browser,navigation}.py "$browser"
install -m755 "$board/browser-launch.py" "$browser/launch"
ln -s ../libexec/walleye/browser/launch "$root/usr/bin/walleye-browser"
install -m755 "$board/control-center.py" "$root/usr/bin/walleye-controls"
cat > "$root/etc/walleye/mocha.css" <<'CSS'
/* # SPDX-License-Identifier: GPL-3.0-only */
window { background: #1e1e2e; color: #cdd6f4; }
.controls, .navigation { padding: 8px; background: #181825; }
button { background: #313244; color: #cdd6f4; border-radius: 9px; padding: 6px; min-height: 36px; }
button:hover, button:focus { background: #45475a; color: #b4befe; }
entry { background: #242438; color: #cdd6f4; min-height: 36px; }
CSS
ln -s /etc/walleye/mocha.css "$browser/mocha.css"
cat > "$root/etc/greetd/config.toml" <<'TOML'
# SPDX-License-Identifier: GPL-3.0-only
[terminal]
vt = 7
[default_session]
user = "_greetd"
command = "dbus-run-session -- sway -c /etc/walleye/greeter.sway"
TOML
cat > "$root/etc/walleye/greeter.sway" <<'SWAY'
# SPDX-License-Identifier: GPL-3.0-only
output DSI-1 scale 1.5
output * bg #1e1e2e solid_color
input type:touch map_to_output DSI-1
xwayland disable
exec wvkbd-pixel2 -l login,login_special --no-popup
exec "gtkgreet -s /etc/walleye/mocha.css; swaymsg exit"
SWAY
printf 'sway\n' > "$root/etc/greetd/environments"
cat > "$root/etc/sway/config" <<'SWAY'
# SPDX-License-Identifier: GPL-3.0-only
output DSI-1 scale 2
output * bg #1e1e2e solid_color
input type:touch map_to_output DSI-1
xwayland disable
default_border pixel 1
bindsym Mod4+Return exec foot
bindsym Mod4+c exec walleye-controls
bindsym Mod4+b exec walleye-browser
bindsym Mod4+Shift+q kill
exec wvkbd-pixel2 --hidden --no-popup
exec waybar -c /etc/xdg/waybar/walleye.json -s /etc/xdg/waybar/walleye.css
exec walleye-controls
SWAY
cat > "$root/etc/xdg/waybar/walleye.json" <<'JSON'
{
  "layer": "top", "height": 40,
  "modules-left": ["sway/workspaces"], "modules-center": ["clock"],
  "modules-right": ["custom/controls"],
  "custom/controls": {"format": "Controls", "on-click": "walleye-controls"}
}
JSON
cat > "$root/etc/xdg/waybar/walleye.css" <<'CSS'
/* # SPDX-License-Identifier: GPL-3.0-only */
* { font: 16px sans-serif; }
window#waybar { background: #181825; color: #cdd6f4; }
#custom-controls { background: #313244; color: #b4befe; padding: 4px 14px; }
CSS
