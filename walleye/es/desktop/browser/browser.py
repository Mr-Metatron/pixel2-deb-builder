"""Single-window Wayland browser for the Pixel 2 server console."""
from pathlib import Path
import subprocess
import sys
from urllib.parse import urlsplit

import gi
gi.require_version("Gdk", "4.0")
gi.require_version("Gtk", "4.0")
gi.require_version("WebKit", "6.0")
from gi.repository import Gdk, Gio, Gtk, WebKit

from navigation import HOME, address_uri, home_uri


def tool(symbol, name, action):
    item = Gtk.Button(label=symbol)
    item.set_tooltip_text(name)
    item.update_property([Gtk.AccessibleProperty.LABEL], [name])
    item.connect("clicked", lambda *_: action())
    item.set_size_request(44, 36)
    return item


class Window(Gtk.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="Pixel 2 Browser", decorated=False)
        self.set_default_size(432, 724)
        self.add_css_class("browser")
        self.home_uri = HOME
        self.file_request = None
        settings = WebKit.Settings(enable_javascript=True, enable_smooth_scrolling=True,
                                   hardware_acceleration_policy=WebKit.HardwareAccelerationPolicy.ALWAYS)
        self.view = WebKit.WebView(settings=settings)
        self.view.set_vexpand(True)

        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.content = Gtk.Stack(hhomogeneous=False, vhomogeneous=False)
        self.content.add_named(page, "web")
        self.set_child(self.content)
        overlay = Gtk.Overlay()
        page.append(overlay)
        self.nav = Gtk.Box()
        self.nav.add_css_class("navigation")
        overlay.set_child(self.nav)
        self.back = tool("‹", "Back", self.view.go_back)
        self.forward = tool("›", "Forward", self.view.go_forward)
        self.reload = tool("↻", "Reload", self.reload_or_stop)
        self.address = Gtk.Entry(hexpand=True, width_chars=1)
        self.address.set_input_purpose(Gtk.InputPurpose.URL)
        self.address.set_tooltip_text("Web address")
        self.address.connect("activate", self.open_address)
        self.address_focus = Gtk.EventControllerFocus()
        self.address_focus.connect("enter", self.edit_uri)
        self.address_focus.connect("leave", lambda *_: self.update_uri(self.view))
        self.address.add_controller(self.address_focus)
        home = tool("⌂", "Home", lambda: self.open(self.home_uri))
        home.add_css_class("home")
        close = tool("×", "Close browser", self.view.try_close)
        for item in (self.back, self.forward, self.reload, self.address, home, close):
            self.nav.append(item)
        self.progress = Gtk.ProgressBar(valign=Gtk.Align.END, can_target=False)
        overlay.add_overlay(self.progress)
        page.append(self.view)
        self.recover = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, vexpand=True,
                               halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER, visible=False)
        self.recover.append(Gtk.Label(label="This page stopped working."))
        reload_page = Gtk.Button(label="Reload page")
        reload_page.add_css_class("reload-page")
        reload_page.connect("clicked", lambda _: self.view.reload())
        self.recover.append(reload_page)
        page.append(self.recover)

        self.view.connect("notify::uri", self.update_uri)
        self.view.connect("notify::title", lambda view, _: self.set_title(view.get_title() or "Pixel 2 Browser"))
        self.view.connect("notify::is-loading", self.update_loading)
        self.view.connect("notify::estimated-load-progress", self.update_loading)
        self.view.connect("web-process-terminated", self.page_stopped)
        self.view.connect("close", self.close_browser)
        self.view.connect("run-file-chooser", self.choose_file)
        self.view.get_back_forward_list().connect("changed", self.update_history)
        self.update_loading()
        self.update_history()

    def finish_selection(self, files=None):
        request, self.file_request = self.file_request, None
        page = self.content.get_visible_child()
        self.content.set_visible_child_name("web")
        self.content.remove(page)
        if files:
            request.select_files(files)
        else:
            request.cancel()
        self.view.grab_focus()

    def choose_file(self, _view, request):
        # The desktop dialog extends past a portrait screen. Keep the actions
        # in the browser and let only the native file list scroll sideways.
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        chooser = Gtk.FileChooserWidget(action=Gtk.FileChooserAction.OPEN,
                                        select_multiple=request.get_select_multiple())
        file_filter = request.get_mime_types_filter()
        if file_filter:
            chooser.set_filter(file_filter)
        selected = request.get_selected_files()
        if selected:
            chooser.set_file(Gio.File.new_for_path(selected[0]))
        else:
            chooser.set_current_folder(Gio.File.new_for_path(str(Path.home())))

        def escape(_keys, key, _code, _state):
            if key != Gdk.KEY_Escape:
                return False
            self.finish_selection()
            return True

        def confirm(_button):
            files = list(chooser.get_files())
            if not files:
                return
            if files[0].query_file_type(Gio.FileQueryInfoFlags.NONE) == Gio.FileType.DIRECTORY:
                chooser.set_current_folder(files[0])
                return
            self.finish_selection([file.get_path() for file in files])

        bar = Gtk.Box()
        bar.add_css_class("file-actions")
        cancel = Gtk.Button(label="Cancel")
        cancel.connect("clicked", lambda _: self.finish_selection())
        bar.append(cancel)
        bar.append(Gtk.Label(label="Select files" if request.get_select_multiple() else "Select file",
                             hexpand=True))
        accept = Gtk.Button(label="Open")
        accept.add_css_class("suggested-action")
        accept.connect("clicked", confirm)
        bar.append(accept)
        page.append(bar)
        scroll = Gtk.ScrolledWindow(vexpand=True)
        scroll.set_child(chooser)
        # Keep the filename in view when focus moves to the wide list.
        scroll.get_child().set_scroll_to_focus(False)
        page.append(scroll)
        keys = Gtk.EventControllerKey()
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", escape)
        page.add_controller(keys)
        self.file_request = request
        self.content.add_child(page)
        self.content.set_visible_child(page)
        cancel.grab_focus()
        return True

    def close_browser(self, view):
        # Let WebKit finish any unsaved-page prompt before leaving the workspace.
        if self.is_active():
            subprocess.run(["swaymsg", "-q", "exec pixel2-tmux-session --show"], check=True)
        self.close()

    def page_stopped(self, view, _reason):
        if self.file_request is not None:
            self.finish_selection()
        view.set_visible(False)
        self.recover.set_visible(True)

    def open(self, uri):
        if self.file_request is not None:
            self.finish_selection()
        self.view.grab_focus()
        self.view.load_uri(uri)

    def open_address(self, entry):
        try:
            uri = address_uri(entry.get_text())
        except ValueError as error:
            entry.set_tooltip_text(str(error))
            entry.add_css_class("error")
            return
        entry.remove_css_class("error")
        entry.set_tooltip_text("Web address")
        self.open(uri)

    def edit_uri(self, *_):
        self.address.set_text(self.view.get_uri() or "")
        self.address.select_region(0, -1)

    def update_uri(self, view, *_):
        uri = view.get_uri() or ""
        # Unstyled HTML assumes dark text on WebKit's white canvas.
        background = Gdk.RGBA()
        background.parse("#1e1e2e" if uri == HOME else "#ffffff")
        view.set_background_color(background)
        if self.address_focus.contains_focus():
            return
        if urlsplit(uri).hostname in ("127.0.0.1", "::1", "localhost"):
            uri = uri.removeprefix("http://")
        self.address.set_text(uri)
        self.address.set_position(0)

    def update_history(self, *_):
        self.back.set_sensitive(self.view.can_go_back())
        self.forward.set_sensitive(self.view.can_go_forward())

    def reload_or_stop(self):
        if self.view.is_loading():
            self.view.stop_loading()
        else:
            self.view.reload()

    def update_loading(self, *_):
        loading = self.view.is_loading()
        if loading and self.recover.get_visible():
            self.recover.set_visible(False)
            self.view.set_visible(True)
        self.reload.set_label("■" if loading else "↻")
        name = "Stop" if loading else "Reload"
        self.reload.set_tooltip_text(name)
        self.reload.update_property([Gtk.AccessibleProperty.LABEL], [name])
        self.progress.set_fraction(self.view.get_estimated_load_progress())
        self.progress.set_visible(loading)


class Browser(Gtk.Application):
    def __init__(self):
        super().__init__(application_id="org.pixel2.Browser",
                         flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE | Gio.ApplicationFlags.SEND_ENVIRONMENT)

    def do_startup(self):
        Gtk.Application.do_startup(self)
        Gtk.Settings.get_default().set_property("gtk-application-prefer-dark-theme", True)
        css = Gtk.CssProvider()
        css.load_from_path(str(Path(__file__).with_name("mocha.css")))
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

    def do_command_line(self, line):
        args = line.get_arguments()[1:]
        if len(args) > 1:
            line.printerr_literal("Usage: pixel2-browser [URL]\n")
            return 2
        window = self.get_active_window()
        if window is not None and not args:
            window.present()
            return 0
        home = home_uri(line.getenv("PIXEL2_BROWSER_URL"))
        try:
            uri = address_uri(args[0]) if args else home
        except ValueError as error:
            line.printerr_literal(str(error) + "\n")
            return 2
        window = window or Window(self)
        window.home_uri = home
        window.present()
        window.open(uri)
        return 0


if __name__ == "__main__":
    sys.exit(Browser().run(sys.argv))
