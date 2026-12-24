"""Wayland layer-shell control center for the walleye server console."""
import sys

import gi
from gi.repository import Gio, GLib

APP_ID = "org.pixel2.ServerControlCenter"


def add_command_options(app):
    app.add_main_option("toggle", 0, GLib.OptionFlags.NONE, GLib.OptionArg.NONE, "Open or close the panel", None)
    app.add_main_option("hide", 0, GLib.OptionFlags.NONE, GLib.OptionArg.NONE, "Hide the panel", None)
    app.add_main_option("preload", 0, GLib.OptionFlags.NONE, GLib.OptionArg.NONE, "Start hidden in the background", None)
    app.add_main_option("page", 0, GLib.OptionFlags.NONE, GLib.OptionArg.STRING, "Initial page", "main|network|power")


def forward_command_line(argv):
    # Forward a warm launch through GApplication before loading GTK.
    app = Gio.Application(application_id=APP_ID,
                          flags=Gio.ApplicationFlags.IS_LAUNCHER | Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
    add_command_options(app)
    try:
        app.register()
    except GLib.Error as error:
        if error.matches(Gio.dbus_error_quark(), Gio.DBusError.SERVICE_UNKNOWN):
            return None
        raise
    return app.run(argv) if app.get_is_remote() else None


if __name__ == "__main__" and sys.argv[1:] != ["--status"]:
    if (status := forward_command_line(sys.argv)) is not None:
        sys.exit(status)

from concurrent.futures import ThreadPoolExecutor
import ctypes
import json
from pathlib import Path
import signal

# The layer-shell library must interpose Wayland symbols before GTK is loaded.
ctypes.CDLL("libgtk4-layer-shell.so.0", mode=ctypes.RTLD_GLOBAL)
gi.require_version("Gtk4LayerShell", "1.0")
gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, Gtk, Gtk4LayerShell as Layer, Pango

from actions import TILES, command, keyboards, perform, reconnect_keyboard
from telemetry import DOCKER, INSTALLED, LIVECD, SERVICE_LABELS, Collector, Disk, execute

MISSING = "—"
ICONS = {"network": "", "power": "", "cellular": "", "hotspot": "",
         "bluetooth": "", "charging": "", "rotate": "", "lock": "", "power-menu": ""}
TITLES = {"main": "Control Center", "network": "Network Details", "power": "Power & Hardware Details"}


def box(vertical=False, gap=8):
    return Gtk.Box(orientation=Gtk.Orientation.VERTICAL if vertical else Gtk.Orientation.HORIZONTAL, spacing=gap)


def label(text="", style=None, wrap=False):
    item = Gtk.Label(label=text, xalign=0, wrap=wrap)
    if wrap:
        item.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
    if style:
        item.add_css_class(style)
    return item


def button(text, callback):
    item = Gtk.Button(label=text)
    item.connect("clicked", lambda *_: callback())
    return item


def number(value, unit, digits=1):
    return MISSING if value is None else f"{value:.{digits}f}{unit}"


def memory(pair):
    if pair is None:
        return MISSING
    used, total = pair
    return f"{used / 2**30:.2f} / {total / 2**30:.2f} GiB"


def toggle_class(widget, css, enabled):
    if enabled:
        widget.add_css_class(css)
    else:
        widget.remove_css_class(css)


class Panel(Gtk.ApplicationWindow):
    def __init__(self, app, page, collector=None):
        super().__init__(application=app, title="Pixel 2 Control Center")
        self.add_css_class("console")
        Layer.init_for_window(self)
        Layer.set_namespace(self, "pixel2-control-center")
        Layer.set_layer(self, Layer.Layer.OVERLAY)
        Layer.set_keyboard_mode(self, Layer.KeyboardMode.EXCLUSIVE)
        for edge in (Layer.Edge.LEFT, Layer.Edge.RIGHT, Layer.Edge.TOP, Layer.Edge.BOTTOM):
            Layer.set_anchor(self, edge, True)
        self.collector = collector or Collector()
        self.reader = ThreadPoolExecutor(max_workers=1)
        self.writer = ThreadPoolExecutor(max_workers=1)
        # Waiting for Wi-Fi authentication or DHCP must not queue the power or display controls.
        self.wireless = ThreadPoolExecutor(max_workers=1)
        self.closed = self.sampling = self.busy = False
        self.revision = self.timer = self.brightness_timer = 0
        self.brightness_running = False
        self.brightness_target = self.popover = self.data = None
        self.fields, self.sections, self.tiles, self.indicators, self.bars = {}, [], {}, {}, {}
        self.summaries = {}
        self.wifi_list = self.joining = self.network_client = None
        self.wifi_cancel = self.wifi_notice = self.wifi_action = None
        self.private_keyboard = self.scanning_wifi = False
        overlay = Gtk.Overlay()
        self.set_child(overlay)
        shade = button("", self.hide_panel)
        shade.set_focusable(False)
        shade.set_tooltip_text("Close control center")
        shade.add_css_class("shade")
        overlay.set_child(shade)
        self.sheet = box(True, 8)
        self.sheet.add_css_class("panel")
        self.sheet.set_halign(Gtk.Align.CENTER)
        self.sheet.set_margin_top(8)
        overlay.add_overlay(self.sheet)
        header = box()
        self.sheet.append(header)
        self.back = button("‹ Back", self.go_back)
        header.append(self.back)
        self.title_label = label("", "title", True)
        self.title_label.set_hexpand(True)
        header.append(self.title_label)
        close = button("×", self.hide_panel)
        close.set_size_request(44, 44)
        close.set_tooltip_text("Close")
        header.append(close)
        self.message = label("", "error", True)
        self.message.set_visible(False)
        self.sheet.append(self.message)
        self.stack = Gtk.Stack()
        self.stack.set_vexpand(True)
        self.stack.set_vhomogeneous(False)
        self.stack.set_hhomogeneous(False)
        self.sheet.append(self.stack)
        self.make_main()
        self.make_network()
        self.make_power()
        self.make_power_menu()
        self.show_page(page)
        self.monitor = self.get_display().get_monitors().get_item(0)
        Layer.set_monitor(self, self.monitor)
        self.monitor_handler = self.monitor.connect("notify::geometry", lambda *_: self.resize_sheet())
        self.resize_sheet()
        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self.on_key)
        self.add_controller(keys)
        self.connect("close-request", self.on_close)

    def resize_sheet(self):
        rect = self.monitor.get_geometry()
        wide = rect.width > rect.height
        self.sheet.set_size_request(min(rect.width - 88 if wide else rect.width - 24, 704 if wide else 404), -1)
        self.sheet.set_margin_bottom(8 if wide else 48)
        toggle_class(self.sheet, "portrait", not wide)
        for section in self.sections:
            section.set_orientation(Gtk.Orientation.HORIZONTAL if wide else Gtk.Orientation.VERTICAL)
            section.set_homogeneous(wide)

    def on_key(self, controller, key, code, state):
        if key == Gdk.KEY_Escape:
            self.hide_panel()
            return True
        return False

    def on_close(self, *_):
        self.hide_panel()
        return True

    def prepare(self):
        # Resolve fonts and size the initial cards without mapping the layer
        # or taking focus. Live readings start only when the panel is shown.
        self.realize()
        self.sheet.measure(Gtk.Orientation.VERTICAL, self.sheet.get_size_request().width)

    def show_panel(self, page):
        self.show_page(page)
        self.present()
        if not self.timer:
            self.refresh()
            self.timer = GLib.timeout_add_seconds(1, self.refresh)

    def hide_panel(self):
        self.network_client = None
        self.finish_password()
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0
        if self.brightness_timer:
            GLib.source_remove(self.brightness_timer)
            self.brightness_timer = 0
        self.brightness_target = None
        self.dismiss_popover()
        self.set_visible(False)

    def shutdown(self):
        self.closed = True
        self.hide_panel()
        self.monitor.disconnect(self.monitor_handler)
        self.reader.shutdown(wait=False, cancel_futures=True)
        self.writer.shutdown(wait=False, cancel_futures=True)
        self.wireless.shutdown(wait=False, cancel_futures=True)

    def go_back(self):
        current = self.stack.get_visible_child_name()
        if current == "join":
            self.show_page("wifi", title="Wi-Fi")
        else:
            self.show_page("network" if current == "wifi" else "main")

    def show_page(self, name, *, title=None):
        if name != "join":
            self.finish_password()
        self.stack.set_visible_child_name(name)
        self.title_label.set_label(TITLES[name] if title is None else title)
        self.back.set_visible(name != "main")
        if name == "network":
            # The associated SSID is available from the same access point as the Wi-Fi list.
            import wifi

            def ready(source, result):
                client = wifi.NM.Client.new_finish(result)
                if self.get_visible() and self.stack.get_visible_child_name() == "network":
                    self.network_client = client
                    self.refresh()
            wifi.NM.Client.new_async(None, ready)
        else:
            self.network_client = None

    def columns(self, name):
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        section = box(True, 6 if name == "network" else 10)
        section.add_css_class(name + "-page")
        scroll.set_child(section)
        self.stack.add_named(scroll, name)
        self.sections.append(section)
        left, right = box(True, 8), box(True, 8)
        for group in (left, right):
            group.set_hexpand(True)
            section.append(group)
        return left, right

    def field(self, key, style="reading"):
        self.fields[key] = label(MISSING, style, True)
        return self.fields[key]

    def card(self, parent, title):
        frame = box(True, 6)
        frame.add_css_class("card")
        frame.append(label(title, "heading"))
        parent.append(frame)
        return frame

    def row(self, frame, name, key):
        row = box(False, 8)
        row.append(label(name, "caption"))
        value = self.field(key)
        value.set_hexpand(True)
        value.set_xalign(1)
        row.append(value)
        frame.append(row)

    def make_main(self):
        summary, controls = self.columns("main")
        for key, title in (("network", "Network"), ("power", "Power & Hardware")):
            item = button("", lambda k=key: self.show_page(k))
            item.add_css_class("summary")
            row = box(False, 10)
            row.append(label(ICONS[key], "icon"))
            body = box(True, 4)
            body.set_hexpand(True)
            heading = box(False, 6)
            heading.append(label(title, "heading"))
            heading.append(self.field(key + "-badge", "badge"))
            body.append(heading)
            body.append(self.field(key + "-summary", "caption"))
            row.append(body)
            row.append(label("›", "arrow"))
            item.set_child(row)
            summary.append(item)
            self.summaries[key] = item
        grid = Gtk.Grid(column_homogeneous=True, column_spacing=8, row_spacing=8)
        controls.append(grid)
        for index, (key, name) in enumerate(TILES.items()):
            item = button("", lambda k=key: self.switch(k))
            item.add_css_class("tile")
            item.set_sensitive(False)
            body = box(True, 2)
            body.append(label(ICONS[key], "icon"))
            body.append(label(name, "heading"))
            body.append(self.field(key, "caption"))
            item.set_child(body)
            grid.attach(item, index % 2, index // 2, 1, 1)
            self.tiles[key] = item
        hold = Gtk.GestureLongPress()
        hold.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        hold.connect("pressed", self.keyboard_hold)
        self.tiles["bluetooth"].add_controller(hold)
        self.tiles["bluetooth"].set_tooltip_text("Hold to manage paired keyboards")
        light = box()
        light.append(label("Brightness", "caption"))
        self.scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 5, 100, 1)
        self.scale.set_hexpand(True)
        self.scale.set_draw_value(False)
        self.scale.set_sensitive(False)
        self.scale.add_css_class("scale")
        self.brightness_handler = self.scale.connect("value-changed", self.brightness_changed)
        light.append(self.scale)
        controls.append(light)
        footer = box()
        footer.set_homogeneous(True)
        for name, key, handler in (("Rotate", "rotate", lambda: self.action("rotate")),
                                   ("Lock", "lock", self.lock_screen),
                                   ("Power", "power-menu", lambda: self.show_page("session", title="Power"))):
            item = button("", handler)
            group = box(False, 5)
            group.set_halign(Gtk.Align.CENTER)
            group.append(label(ICONS[key], "icon"))
            group.append(label(name))
            item.set_child(group)
            footer.append(item)
        controls.append(footer)

    def make_network(self):
        left, right = self.columns("network")
        self.wifi = button("", self.wifi_menu)
        self.wifi.add_css_class("summary")
        content = box(True, 6)
        content.append(label("Wi-Fi   ·   wlan0    ›", "heading"))
        content.append(self.field("wifi-details"))
        self.wifi.set_child(content)
        left.append(self.wifi)
        usb = self.card(left, "USB Link   ·   usb0")
        usb.append(self.field("usb-details"))
        if LIVECD:
            usb.append(label("USB settings are read-only during a live session.", "caption", True))
        self.fingerprint = button("SSH fingerprint", self.show_fingerprint)
        usb.append(self.fingerprint)
        for key, name in (("cell", "4G Cellular   ·   rmnet_ipa0"), ("ap", "5 GHz Hotspot   ·   ap0")):
            self.card(right, name).append(self.field(key + "-details"))
        services = self.card(right, "Services")
        strip = Gtk.FlowBox(column_spacing=8, row_spacing=4, selection_mode=Gtk.SelectionMode.NONE)
        for name in SERVICE_LABELS:
            group = box(False, 3)
            dot = Gtk.Box()
            dot.set_valign(Gtk.Align.CENTER)
            dot.add_css_class("dot")
            group.append(dot)
            group.append(label(name, "service"))
            strip.append(group)
            self.indicators[name] = dot
        services.append(strip)
        services.append(self.field("proxy", "caption"))

    def show_fingerprint(self):
        self.fingerprint.set_sensitive(False)
        self.fingerprint.set_label("Reading host key…")

        def read():
            return execute("/usr/bin/ssh-keygen", "-E", "sha256", "-lf",
                           "/etc/ssh/ssh_host_ed25519_key.pub").split()[1]

        def show(future):
            if future.exception():
                self.fingerprint.set_label("Retry SSH fingerprint")
                self.show_error("Could not read the SSH host key.")
            else:
                self.show_error()
                # A line break must never add a character to the displayed key.
                key = label(future.result(), "fingerprint", True)
                key.set_wrap_mode(Pango.WrapMode.CHAR)
                attributes = Pango.AttrList()
                attributes.insert(Pango.attr_insert_hyphens_new(False))
                key.set_attributes(attributes)
                self.fingerprint.set_child(key)
            self.fingerprint.set_sensitive(True)

        self.submit(self.reader, read, show)

    def make_power(self):
        left, right = self.columns("power")
        frame = self.card(left, "Power & Charging")
        status = box()
        status.append(self.field("capacity", "title"))
        status.append(self.field("mode", "badge"))
        frame.append(status)
        for name, key in (("Charge Rate", "charge_w"), ("System Power", "system_w"),
                          ("USB Input", "usb"), ("Battery / UPS", "battery")):
            self.row(frame, name, key)
        self.fields["system_w"].set_tooltip_text("Estimate from measured USB input plus signed battery power")
        if LIVECD:
            frame.append(label("Save over USB. On battery, 20% charge or low voltage can trigger "
                               "shutdown and erase trial data.", "caption", True))
        temps = self.card(left, "Temperatures")
        for name, key in (("CPU / TSENS", "cpu_c"), ("Battery", "battery_c"), ("Skin · 0x4f", "skin_c")):
            self.row(temps, name, key)
        frame = self.card(right, "Compute & Storage")
        for name, key in (("CPU", "cpu"), ("Frequency", "freq"), ("RAM used", "ram"), ("zram used", "zram")):
            self.row(frame, name, key)
        if LIVECD:
            frame.append(label("Temporary storage in RAM", "caption"))
            mounts = {"/": "System + LXC", DOCKER: "Docker"}
        else:
            mounts = {"/": "Internal storage"}
        for mount, name in mounts.items():
            self.row(frame, name, mount)
            bar = Gtk.ProgressBar()
            frame.append(bar)
            self.bars[mount] = bar
        if LIVECD:
            self.row(frame, "Archive limit", "archive-limit")
        frame.append(self.field("runtime", "caption"))

    def show_error(self, text=""):
        self.message.set_label(text)
        self.message.set_visible(bool(text))

    def submit(self, pool, task, done):
        future = pool.submit(task)
        def finish():
            if not self.closed:
                done(future)
            return False
        future.add_done_callback(lambda _: GLib.idle_add(finish))

    def refresh(self):
        if self.closed or not self.get_visible():
            return False
        if self.sampling or self.busy or self.brightness_running:
            return True
        self.sampling = True
        revision = self.revision
        def finished(future):
            self.sampling = False
            if not self.get_visible():
                return
            if revision != self.revision:
                return
            if error := future.exception():
                self.data = None
                self.enable_controls()
                self.show_error(str(error))
            else:
                if self.data is None:
                    self.show_error()
                self.update_sample(future.result())
        network_page = self.stack.get_visible_child_name() == "network"
        self.submit(self.reader, lambda: self.collector.sample(network_details=network_page), finished)
        return True

    def update_sample(self, data):
        self.data = data
        net, p, c = (data[key] for key in ("network", "power", "compute"))
        interfaces = net["interfaces"]
        def radio_status(name):
            states = {True: "active", False: "inactive", None: MISSING}
            return data.get("units", {}).get("pixel2-" + name) or states[net["radios"][name]]
        def addresses(name, kind="v4"):
            return ", ".join(interfaces.get(name, {}).get(kind, [])) or MISSING
        ipv6 = net["wifi_ipv6"]
        wifi_address = ipv6[0] if ipv6 else MISSING
        if len(ipv6) > 1:
            wifi_address += f" (+{len(ipv6) - 1})"
        usb = net["usb"]
        active = (usb.get("active_mode") or MISSING).upper() if usb.get("bound_udc") else MISSING
        usb_mode = f"{active}   ·   Direct USB"
        primary = next((name for name, link in interfaces.items()
                        if net["primary"] in link["v4"] or net["primary"] in link["v6"]), None)
        primary_link = {"wlan0": "Wi-Fi", "usb0": f"usb0 · {active}",
                        "rmnet_ipa0": "4G", "ap0": "Hotspot"}.get(primary, MISSING)
        wifi_name = None
        if self.network_client is not None:
            import wifi
            wifi_name = wifi.active_name(self.network_client)
        values = {
            "network-badge": number(net['active'], ' active', 0),
            "network-summary": f"{net['primary'] or MISSING}  ·  {primary_link}",
            "wifi-details": f"{wifi_name or MISSING}   ·   {number(net.get('rssi'), ' dBm', 0)}\n"
                            f"IPv4   {addresses('wlan0')}\nIPv6   {wifi_address}\nGateway   {net['gateway'] or MISSING}",
            "usb-details": f"{addresses('usb0')}   ·   {interfaces.get('usb0', {}).get('state', 'Unavailable')}\n"
                           f"{usb_mode}\n{net['mdns_host'] or MISSING}",
            "cell-details": f"Radio   {radio_status('cellular')}\n"
                            f"Data IP   {addresses('rmnet_ipa0')}",
            "ap-details": f"{radio_status('hotspot')}   ·   {addresses('ap0')}\n"
                          f"Clients   {number(net.get('clients'), '', 0)}",
            "proxy": f"Proxy core   {net.get('core') or MISSING}",
            "capacity": number(p["capacity"], "%", 0), "mode": p["mode"] or MISSING,
            "charge_w": number(p["charge_w"], " W"), "system_w": number(p["system_w"], " W", 2),
            "usb": f"{number(p['usb_v'], ' V', 2)}  ·  {number(p['usb_i'], ' A', 2)}",
            "battery": f"{number(p['battery_v'], ' V', 2)}  ·  {p['ups'] or MISSING}",
            "cpu": number(c["cpu"], "%"), "freq": "%.0f–%.0f MHz" % tuple(c["freq"]) if c["freq"] else MISSING,
            "ram": memory(c["ram"]), "zram": memory(c["zram"]),
        }
        if net["controller"]:
            values["proxy"] += f"   ·   {net['controller']}"
        for key in ("cpu_c", "battery_c", "skin_c"):
            values[key] = number(p[key], " °C")
        values["power-badge"] = values["mode"]
        values["power-summary"] = f"{values['capacity']}  ·  {values['system_w']}  ·  CPU {values['cpu_c']}"
        if p["charge_w"] == 0:
            values["charge_w"] += "  ·  Not Charging"
        uptime = c["uptime"]
        duration = f"{uptime // 86400}d {uptime // 3600 % 24}h {uptime // 60 % 60}m" if uptime is not None else MISSING
        wdt = {True: "OK", False: "Check", None: MISSING}[c["watchdog"]]
        values["runtime"] = f"Uptime {duration}   ·   Slot {net.get('slot') or MISSING}   ·   WDT {wdt}"
        if LIVECD:
            # The owner's save command reserves half of available RAM for running services.
            temp = self.collector.io.disk("/tmp")
            values["archive-limit"] = MISSING
            if temp and c["ram"]:
                used, total = c["ram"]
                limit = min(temp.available, (total - used) // 2)
                values["archive-limit"] = f"{limit // 2**20} MiB"
        for mount, bar in self.bars.items():
            disk = self.collector.io.disk(mount) if LIVECD else c["disks"].get(mount)
            if isinstance(disk, dict):
                warning = disk["warning"]
                disk = Disk(disk["used"], disk["free"])
            else:
                warning = bool(disk and disk.warning)
            if disk is None:
                values[mount] = MISSING
            elif LIVECD:
                total = (disk.used + disk.available) / 2**20
                values[mount] = f"{disk.available / 2**20:.0f} of {total:.0f} MiB free"
            else:
                values[mount] = f"{disk.available / 2**30:.1f} GiB free · {disk.fraction:.0%} used"
            fraction = disk.fraction if disk else 0
            if abs(bar.get_fraction() - fraction) > 1e-4:
                bar.set_fraction(fraction)
            toggle_class(bar, "warning", warning)
        for key, tile in self.tiles.items():
            state = self.tile_state(key)
            values[key] = {True: "On", False: "Off", None: MISSING}[state]
            if key == "charging":
                # The tile switches policy. The power page shows what the charger is doing.
                values[key] = "Bypass" if p["selected"] == "bypass" else p["mode"] or MISSING
            elif key == "bluetooth" and state:
                values[key] += " · Hold for keyboards"
            toggle_class(tile, "selected", state is True)
        for name, online in net["services"].items():
            indicator = self.indicators[name]
            toggle_class(indicator, "online", online is True)
            toggle_class(indicator, "offline", online is False)
            state = {True: "Online", False: "Unavailable", None: "Standby"}[online]
            indicator.get_parent().set_tooltip_text(f"{name} · {state}")
        if self.wifi_action:
            # The previous address can remain assigned during disconnection.
            values["network-badge"] = "Wi-Fi"
            values["network-summary"] = values["wifi-details"] = self.wifi_action
        for key, text in values.items():
            field = self.fields[key]
            if field.get_label() != text:
                field.set_label(text)
        if data["brightness"] is not None and not self.brightness_running and self.brightness_target is None:
            with self.scale.handler_block(self.brightness_handler):
                self.scale.set_value(data["brightness"])
        self.enable_controls()

    def tile_state(self, key):
        if not self.data:
            return None
        if key == "charging":
            mode = self.data["power"]["selected"]
            return mode != "bypass" if mode else None
        return self.data["network"]["radios"][key]

    def enable_controls(self):
        for key, item in self.tiles.items():
            item.set_sensitive(not self.busy and self.tile_state(key) is not None)
        self.scale.set_sensitive(self.data is not None and self.data["brightness"] is not None)

    def switch(self, key):
        state = self.tile_state(key)
        if state is not None:
            self.action(key, not state)

    def action(self, name, value=None):
        if self.busy:
            return
        self.dismiss_popover()
        self.show_error()
        self.busy = True
        self.revision += 1
        self.enable_controls()
        def done(future):
            self.busy = False
            sample = None
            if error := future.exception():
                self.report_action_error(error)
            else:
                sample = future.result()
                if sample is not None and name == "bluetooth" and value and not self.closed:
                    self.submit(self.writer, reconnect_keyboard, lambda result: self.report_action_error(result.exception()))
            if self.get_visible():
                if sample is not None:
                    self.update_sample(sample)
                else:
                    self.enable_controls()
                    self.refresh()
                if not self.brightness_timer:
                    self.send_brightness()
        self.submit(self.writer, lambda: perform(name, value), done)

    def report_action_error(self, error):
        if error is not None and self.get_visible():
            self.show_error(str(error))

    def brightness_changed(self, scale):
        self.brightness_target = round(scale.get_value())
        if not self.brightness_running and not self.brightness_timer:
            self.send_brightness()

    def send_brightness(self):
        self.brightness_timer = 0
        if self.busy or self.brightness_running or self.brightness_target is None or not self.get_visible():
            return False
        self.brightness_running = True
        self.revision += 1
        value, self.brightness_target = self.brightness_target, None
        def finished(future):
            self.brightness_running = False
            if error := future.exception():
                self.report_action_error(error)
            elif self.get_visible() and (sample := future.result()) is not None:
                self.update_sample(sample)
            if self.brightness_target is not None and not self.brightness_timer and self.get_visible():
                self.brightness_timer = GLib.timeout_add(16, self.send_brightness)
        self.submit(self.writer, lambda: perform("brightness", value), finished)
        return False

    def lock_screen(self):
        self.hide_panel()
        # gtklock owns the secure session until unlock and must outlive this panel.
        Gio.Subprocess.new(["/usr/bin/setsid", *command("lock")], Gio.SubprocessFlags.NONE)

    def dismiss_popover(self):
        if self.popover:
            self.popover.popdown()

    def menu(self, anchor, title):
        self.dismiss_popover()
        pop = Gtk.Popover()
        pop.set_parent(anchor)
        content = box(True, 6)
        content.append(label(title, "heading"))
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_propagate_natural_height(True)
        scroll.set_max_content_height(210)
        items = box(True, 4)
        scroll.set_child(items)
        content.append(scroll)
        pop.set_child(content)
        def closed(*_):
            if self.popover == pop:
                self.popover = None
            pop.unparent()
        pop.connect("closed", closed)
        self.popover = pop
        return pop, items

    def select_menu(self, anchor, title, load, add_rows):
        pop, items = self.menu(anchor, title)
        message = label("Loading…", "caption", True)
        items.append(message)
        pop.popup()
        def done(future):
            if pop != self.popover:
                return
            if error := future.exception():
                message.set_label(str(error))
            elif future.result():
                items.remove(message)
                add_rows(items, future.result())
            else:
                message.set_label("None available")
        self.submit(self.writer, load, done)

    def make_wifi(self):
        info, self.wifi_list = self.columns("wifi")
        row = box()
        self.wifi_status = label("", "caption", True)
        self.wifi_status.set_hexpand(True)
        row.append(self.wifi_status)
        self.scan_button = button("Refresh", self.refresh_or_cancel_wifi)
        row.append(self.scan_button)
        info.append(row)

        details, form = self.columns("join")
        self.join_name = label("", "heading", True)
        details.append(self.join_name)
        self.join_hint = label("", "caption", True)
        details.append(self.join_hint)
        self.password = Gtk.PasswordEntry(placeholder_text="Wi-Fi password", show_peek_icon=True)
        self.password.add_css_class("wifi-password")
        self.password.set_size_request(-1, 44)
        self.password.connect("activate", self.password_entered)
        form.append(self.password)
        self.remember_wifi = Gtk.CheckButton(label="Remember and auto-connect")
        self.remember_wifi.set_size_request(-1, 44)
        form.append(self.remember_wifi)
        self.manual_ip = Gtk.CheckButton(label="Manual IPv4")
        self.manual_ip.set_size_request(-1, 44)
        form.append(self.manual_ip)
        settings = box(True)
        settings.set_visible(False)
        self.manual_ip.connect("toggled", lambda check: settings.set_visible(check.get_active()))
        form.append(settings)
        settings.append(label("IP address and prefix", "caption"))
        row = box()
        self.ip_address = Gtk.Entry(placeholder_text="IPv4 address", hexpand=True)
        self.ip_prefix = Gtk.SpinButton.new_with_range(1, 32, 1)
        self.ip_prefix.set_value(24)
        row.append(self.ip_address)
        row.append(label("/"))
        row.append(self.ip_prefix)
        settings.append(row)
        self.ip_gateway = Gtk.Entry(placeholder_text="Gateway · blank for local access")
        self.ip_dns = Gtk.Entry(placeholder_text="DNS server · optional")
        settings.append(self.ip_gateway)
        settings.append(self.ip_dns)
        for entry in (self.ip_address, self.ip_gateway, self.ip_dns):
            entry.add_css_class("wifi-password")
            entry.set_size_request(-1, 44)
            entry.set_width_chars(10)
        self.ip_address.connect("activate", lambda *_: self.ip_gateway.grab_focus())
        self.ip_gateway.connect("activate", lambda *_: self.ip_dns.grab_focus())
        self.ip_dns.connect("activate", lambda *_: self.join_wifi())
        # Let GTK measure the expanded form before scrolling past the keyboard.
        viewport = form.get_ancestor(Gtk.Viewport)
        viewport.get_vadjustment().connect("notify::upper", self.focus_manual_address)
        self.join_button = button("Connect", self.join_wifi)
        form.append(self.join_button)
        self.forget_button = button("Forget network…", self.confirm_forget)
        form.append(self.forget_button)
        self.resize_sheet()

    def focus_manual_address(self, *_):
        if self.manual_ip.get_active() and self.manual_ip.has_focus():
            self.ip_address.grab_focus()

    def password_entered(self, entry):
        if self.manual_ip.get_active():
            self.ip_address.grab_focus()
        else:
            self.join_wifi()

    def wifi_menu(self):
        if self.wifi_list is None:
            self.make_wifi()
        self.show_page("wifi", title="Wi-Fi")
        if not self.scanning_wifi and not self.wifi_action:
            self.load_wifi(False)

    def refresh_or_cancel_wifi(self):
        if self.wifi_cancel is None:
            self.load_wifi(True)
            return
        self.scan_button.set_sensitive(False)
        self.wifi_action = "Cancelling…"
        self.wifi_status.set_label(self.wifi_action)
        self.wifi_cancel.cancel()

    def load_wifi(self, refresh):
        self.scanning_wifi = True
        self.scan_button.set_sensitive(False)
        self.wifi_status.set_label("Looking for networks…")
        while child := self.wifi_list.get_first_child():
            self.wifi_list.remove(child)

        def load():
            import wifi
            return wifi.run(wifi.scan, refresh)

        def show(future):
            self.scanning_wifi = False
            self.scan_button.set_sensitive(True)
            if isinstance(future.exception(), TimeoutError):
                self.wifi_status.set_label("Scan timed out. Tap Refresh.")
                return
            if future.exception():
                self.wifi_status.set_label("Wi-Fi unavailable. Try Refresh in a moment.")
                return
            networks, status = future.result()
            text = (status or "Nearby networks") if networks else "No networks found. Tap Refresh."
            self.wifi_status.set_label(self.wifi_notice or text)
            self.wifi_notice = None
            for network in networks:
                item = button("", lambda n=network: self.choose_wifi(n))
                row = box()
                title = label(network.name, "reading")
                title.set_hexpand(True)
                title.set_ellipsize(Pango.EllipsizeMode.END)
                row.append(title)
                state = "Connected" if network.connected else "Saved" if network.profile else network.security
                if state == "Other":
                    state = "Unsupported"
                detail = f"{state}  ·  {network.strength}%" if network.path else "Saved · Out of range"
                row.append(label(detail, "caption"))
                item.set_sensitive(state != "Unsupported")
                item.set_child(row)
                self.wifi_list.append(item)
        self.submit(self.wireless, load, show)

    def choose_wifi(self, network):
        self.joining = network
        self.forgetting = False
        self.join_name.set_label(network.name)
        needs_password = not network.connected and not network.profile and network.security != "Open"
        if network.connected:
            hint = "Wi-Fi sessions will end. USB stays connected."
        elif network.profile:
            hint = "Use the saved connection."
        elif network.security == "Open":
            hint = "Open network. Traffic is not encrypted by Wi-Fi."
        elif INSTALLED:
            hint = f"{network.security} Personal · Remember to reconnect at startup, even before login."
        else:
            hint = f"{network.security} Personal · Disconnecting forgets this password."
        self.join_hint.set_label(hint)
        self.join_button.set_label("Disconnect" if network.connected else "Connect")
        self.remember_wifi.set_active(False)
        self.remember_wifi.set_visible(INSTALLED and not network.connected and not network.profile)
        self.forget_button.set_visible(INSTALLED and bool(network.profile))
        self.manual_ip.set_visible(not network.connected and not network.profile)
        self.password.set_visible(needs_password)
        self.password.set_sensitive(False)
        self.join_button.set_sensitive(not needs_password)
        self.show_page("join", title="Disconnect?" if network.connected else "Join Wi-Fi")
        if not network.path:
            self.confirm_forget()
        if needs_password:
            self.private_keyboard = True

            def ready(future):
                if self.joining is not network:
                    return
                if future.exception():
                    self.join_hint.set_label("Private keyboard unavailable.")
                    return
                self.password.set_sensitive(True)
                self.password.grab_focus()
                self.join_button.set_sensitive(True)
            self.submit(self.writer, lambda: execute("/usr/bin/pixel2-osk-toggle", "--privacy"), ready)

    def confirm_forget(self):
        self.forgetting = True
        self.forget_button.set_visible(False)
        self.title_label.set_label("Forget network?")
        self.join_hint.set_label("Remove the saved settings and password from this phone. Go back to keep them.")
        self.join_button.set_label("Disconnect and forget" if self.joining.connected else "Forget")

    def finish_password(self):
        if self.joining is not None:
            self.manual_ip.set_active(False)
            self.ip_prefix.set_value(24)
            for entry in (self.ip_address, self.ip_gateway, self.ip_dns):
                entry.set_text("")
        self.joining = None
        if self.private_keyboard:
            self.private_keyboard = False
            self.password.set_text("")
            self.password.get_delegate().set_visibility(False)
            self.submit(self.writer, lambda: execute("/usr/bin/pixel2-osk-toggle", "--daemon"),
                        lambda result: self.report_action_error(result.exception()))

    def join_wifi(self):
        import wifi
        network = self.joining
        if not network or self.scanning_wifi or self.wifi_action:
            return
        secret = self.password.get_text()
        if self.private_keyboard:
            if network.security == "WPA2" and not wifi.NM.utils_wpa_psk_valid(secret):
                self.join_hint.set_label("Use 8–63 characters or a 64-digit hexadecimal key.")
                self.password.grab_focus()
                return
            if not secret:
                self.join_hint.set_label("Enter the Wi-Fi password.")
                self.password.grab_focus()
                return
        manual = None
        if self.manual_ip.get_active():
            manual = wifi.ManualIPv4(self.ip_address.get_text().strip(), self.ip_prefix.get_value_as_int(),
                                     self.ip_gateway.get_text().strip(), self.ip_dns.get_text().strip())
            if message := manual.error():
                self.join_hint.set_label(message)
                self.stack.get_visible_child().get_vadjustment().set_value(0)
                return
        remember = self.remember_wifi.get_active()
        forget = self.forgetting
        self.show_page("wifi", title="Wi-Fi")
        connecting = not (network.connected or forget)
        self.wifi_action = "Forgetting…" if forget else "Connecting…" if connecting else "Disconnecting…"
        self.wifi_list.set_sensitive(False)
        cancel = self.wifi_cancel = Gio.Cancellable() if connecting else None
        self.scan_button.set_label("Cancel" if connecting else "Refresh")
        self.scan_button.set_sensitive(connecting)
        self.wifi_status.set_label(self.wifi_action)
        if self.data:
            self.update_sample(self.data)

        def joined(future):
            self.wifi_action = None
            self.revision += 1
            self.wifi_cancel = None
            self.wifi_list.set_sensitive(True)
            self.scan_button.set_label("Refresh")
            self.scan_button.set_sensitive(True)
            if isinstance(future.exception(), wifi.JoinError):
                self.wifi_notice = str(future.exception())
            elif isinstance(future.exception(), TimeoutError):
                self.wifi_notice = "Wi-Fi timed out. Check the network and try again."
            elif isinstance(future.exception(), LookupError):
                self.wifi_notice = "Network changed. Tap Refresh and choose it again."
            elif future.exception():
                if forget:
                    self.wifi_notice = "Could not remove the saved connection."
                elif network.connected:
                    self.wifi_notice = "Could not disconnect. Check the current network."
                elif remember:
                    self.wifi_notice = "Could not connect or save. Check the network status and password."
                elif network.security in ("WPA2", "WPA3") and not network.profile:
                    self.wifi_notice = "Could not connect. Check the network and password."
                else:
                    self.wifi_notice = "Could not connect. Check that the network is available."
            elif future.result() is False:
                self.wifi_notice = "Connection cancelled."
            elif forget:
                self.wifi_notice = "Network forgotten."
            if not self.get_visible():
                return
            if self.stack.get_visible_child_name() != "wifi":
                self.refresh()
                return
            if network.connected or self.wifi_notice:
                self.load_wifi(False)
            else:
                self.show_page("network")
                self.refresh()
        def change():
            if forget:
                return wifi.run(wifi.forget, network)
            return wifi.run(wifi.set_connection, network, secret, cancel, manual, remember)
        self.submit(self.wireless, change, joined)

    def keyboard_hold(self, gesture, x, y):
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        def rows(items, devices):
            for address, name, connected in devices:
                verb = "disconnect" if connected else "connect"
                items.append(button(f"{verb.title()}  {name}", lambda a=address, v=verb: self.action(v, a)))
        self.select_menu(self.tiles["bluetooth"], "Paired keyboards", keyboards, rows)

    def make_power_menu(self):
        # The keyboard can change the available height while a confirmation
        # is open. Keep both steps inside the panel's scrollable pages.
        options, info = self.columns("session")
        choices = box()
        choices.set_homogeneous(True)
        options.append(choices)
        if LIVECD:
            info.append(label("Save your work before leaving the live session.", "caption", True))
        for action, name in (("reboot", "Restart"), ("poweroff", "Shut down")):
            choices.append(button(name, lambda a=action: self.show_page(a, title="Power")))
            prompt, controls = self.columns(action)
            card = self.card(prompt, f"{name} this server?")
            if LIVECD:
                card.append(label("Files and containers in RAM will be lost.", "caption", True))
            row = box()
            row.set_homogeneous(True)
            row.append(button("Cancel", lambda: self.show_page("main")))
            row.append(button(name, lambda a=action: self.action(a)))
            controls.append(row)


def load_style():
    css = Gtk.CssProvider()
    css.load_from_path(str(Path(__file__).with_name("mocha.css")))
    Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    return css


class Console(Gtk.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
        self.panel = None
        add_command_options(self)

    def do_startup(self):
        Gtk.Application.do_startup(self)
        load_style()
        dismiss = Gio.SimpleAction.new("dismiss", None)
        dismiss.connect("activate", self.dismiss)
        self.add_action(dismiss)
        self.signal_sources = (
            GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGUSR1, self.dismiss),
            GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, self.terminate),
        )

    def dismiss(self, *_):
        if self.panel is not None:
            self.panel.hide_panel()
        return True

    def terminate(self):
        self.quit()
        return True

    def do_shutdown(self):
        for source in self.signal_sources:
            GLib.source_remove(source)
        if self.panel is not None:
            self.panel.shutdown()
            self.panel.destroy()
            self.release()
        Gtk.Application.do_shutdown(self)

    def do_command_line(self, line):
        options = line.get_options_dict()
        option = options.lookup_value("page", GLib.VariantType.new("s"))
        page = option.get_string() if option else None
        if (page is not None and page not in TITLES) or len(line.get_arguments()) != 1:
            line.printerr_literal("Usage: pixel2-control-center [--toggle | --hide | --preload] [--page main|network|power]\n")
            return 2
        if options.contains("hide"):
            self.dismiss()
            return 0
        if self.panel is None:
            if not Layer.is_supported():
                line.printerr_literal("A Wayland compositor with layer-shell support is required\n")
                return 1
            self.panel = Panel(self, page or "main")
            self.hold()
            for name, target in (("toggle", None), ("toggle-power", "power")):
                action = Gio.SimpleAction.new(name, None)
                action.connect("activate", lambda *_, target=target: self.toggle(target))
                self.add_action(action)
            if options.contains("preload"):
                self.panel.prepare()
        if options.contains("preload"):
            return 0
        self.toggle(page)
        return 0

    def toggle(self, page):
        if self.panel.get_visible() and (page is None or page == self.panel.stack.get_visible_child_name()):
            self.dismiss()
        else:
            self.panel.show_panel(page or "main")


if __name__ == "__main__":
    if sys.argv[1:] == ["--status"]:
        from dataclasses import asdict
        print(json.dumps(Collector().sample(), default=asdict))
    else:
        sys.exit(Console().run(sys.argv))
