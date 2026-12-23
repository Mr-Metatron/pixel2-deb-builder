#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-only
"""Walleye touch controls for the current Sway session."""
from pathlib import Path
import os

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, GLib, Gtk


class ControlCenter(Gtk.Application):
    def __init__(self):
        super().__init__(application_id="org.walleye.ControlCenter")

    def do_activate(self):
        if window := self.get_active_window():
            window.present()
            return
        style = Gtk.CssProvider()
        style.load_from_path("/etc/walleye/mocha.css")
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), style,
                                                 Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        window = Gtk.ApplicationWindow(application=self, title="Walleye controls")
        panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        panel.add_css_class("controls")
        window.set_child(panel)
        battery = Gtk.Label()
        panel.append(battery)

        def refresh():
            path = Path("/sys/class/power_supply/bms/capacity")
            battery.set_text("Battery   " + path.read_text().strip() + "%" if path.is_file()
                             else "Battery reading unavailable")
            return GLib.SOURCE_CONTINUE

        refresh()
        timer = GLib.timeout_add_seconds(15, refresh)
        window.connect("destroy", lambda *_: GLib.source_remove(timer))
        for title, command in (
            ("Dim display", ["brightnessctl", "-c", "backlight", "set", "10%-", "--min-value=1"]),
            ("Brighten display", ["brightnessctl", "-c", "backlight", "set", "+10%"]),
            ("Show / hide keyboard", ["pkill", "-RTMIN", "-u", str(os.getuid()), "-x", "wvkbd-pixel2"]),
            ("Terminal", ["foot"]), ("Web browser", ["walleye-browser"]),
        ):
            button = Gtk.Button(label=title)
            button.connect("clicked", lambda _, argv=command: GLib.spawn_async(argv, flags=GLib.SpawnFlags.SEARCH_PATH))
            panel.append(button)
        close = Gtk.Button(label="Close")
        close.connect("clicked", lambda *_: window.close())
        panel.append(close)
        window.present()


if __name__ == "__main__":
    raise SystemExit(ControlCenter().run())
