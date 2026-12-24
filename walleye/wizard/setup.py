# SPDX-License-Identifier: GPL-3.0-only
"""Desktop setup for Linux and WSLg. All device operations use the CLI back end."""
from argparse import Namespace
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path, PureWindowsPath
import shutil
import subprocess
import tempfile

import gi
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk, Pango

from . import android, cli, connection, installation

STYLE = b"""
window, .page, .page viewport {background: #f8faf9; color: #132e31;}
window {font-size: 15px;}
.rail {background: #123339; color: #ffffff; padding: 32px 22px;}
.brand {font-size: 20px; font-weight: 700;}
.rail .sub {font-size: 13px; color: #b3cfce;}
.rail .step {color: #aac4c5; padding: 10px 12px; border-radius: 9px;}
.rail .active {background: #225259; color: #ffffff; font-weight: 700;}
.rail .passed {color: #8de5cb;}
.eyebrow {font-weight: 700; font-size: 13px; color: #08745e;}
.title {font-size: 27px; font-weight: 700;}
.body {color: #475e61;}
.field {font-size: 14px; font-weight: 600; margin-top: 6px;}
.card {background: white; padding: 16px; border: 1px solid #cedbda; border-radius: 13px;}
.card:checked {background: #e6f6ef; border: 2px solid #08785f; padding: 15px;}
.card radio {margin-right: 12px;}
.card .heading {font-size: 17px; font-weight: bold;}
.note {color: #275755; background: #e7f1f0; padding: 13px; border-radius: 9px;}
.warning {color: #823415; background: #fff0e3; padding: 13px; border-radius: 9px;}
.key {font-family: monospace; color: #0d4944; font-size: 14px;}
entry, combobox button {background: white; color: #122e32; border: 1px solid #bbcece;
    border-radius: 8px; box-shadow: none; padding: 6px 10px; min-height: 26px;}
entry:focus {border-color: #09816a;}
button {background: #ffffff; color: #193f42; padding: 8px 16px; border-radius: 8px;
    border: 1px solid #c3d3d3; box-shadow: none; text-shadow: none; min-height: 23px;}
button:hover {background: #ecf2f1;}
button.primary {background: #08775f; color: #ffffff; border-color: #08775f; font-weight: bold;}
button.primary:hover {background: #075c4e;}
button.erase {background: #af321c; border-color: #af321c; color: white; font-weight: bold;}
button:disabled {background: #e5ebea; border-color: #e5ebea; color: #6d8080;}
progressbar trough {min-height: 7px; border: none; background: #dfeae9; border-radius: 5px;}
progressbar progress {min-height: 7px; background: #08775f; border: none; border-radius: 5px;}
"""

FACTORY_URL = "https://developers.google.com/android/images#walleye"
TOOLS_URL = "https://developer.android.com/tools/releases/platform-tools"


def style(widget, name):
    widget.get_style_context().add_class(name)
    return widget


def box(spacing=12, *, horizontal=False):
    return Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL if horizontal else Gtk.Orientation.VERTICAL,
                   spacing=spacing)


def label(text, kind="body", *, wrap=True):
    item = Gtk.Label(label=text, xalign=0)
    if wrap:
        item.set_line_wrap(True)
        item.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        item.set_max_width_chars(54)
    return style(item, kind)


def button(title, action, kind=None):
    item = Gtk.Button(label=title)
    if kind:
        style(item, kind)
    item.connect("clicked", lambda _: action())
    return item


def selected_path(entry):
    value = entry.get_text().strip().strip('"')
    if android.POWERSHELL.is_file() and PureWindowsPath(value).drive:
        value = subprocess.check_output(["wslpath", "-u", value], text=True).strip()
    return Path(value).expanduser()


def detect_fastboot():
    program = "fastboot.exe" if android.POWERSHELL.is_file() else "fastboot"
    locations = [cli.KIT.parent, Path.home()]
    if android.POWERSHELL.is_file():
        locations.append(Path("/mnt/c"))
    for base in locations:
        tool = base / "platform-tools" / program
        if tool.is_file():
            return str(tool)
    return shutil.which(program) or ""


def scan_key():
    """Read, but don't trust, the host key. The owner compares it on the phone."""
    scan = subprocess.run(["ssh-keyscan", "-T", "8", "-t", "ed25519", connection.PHONE.split("@")[1]],
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    if scan.returncode or len(scan.stdout.splitlines()) != 1:
        raise SystemExit("Wait for the phone desktop and check USB.\n请等待手机桌面出现，再检查 USB 连接。")
    fingerprint = subprocess.check_output(["ssh-keygen", "-lf", "-"], input=scan.stdout).decode().split()[1]
    return scan.stdout, fingerprint


class Assistant:
    def __init__(self, language):
        self.language = language
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.busy = False
        self.installing = False
        self.password = None
        self.timezone = None
        self.window = Gtk.Window()
        self.window.set_default_size(900, 626)
        self.window.set_size_request(748, 550)
        self.window.set_position(Gtk.WindowPosition.CENTER)
        self.window.set_icon_name("phone")
        self.window.connect("delete-event", lambda *_: self.busy)
        self.window.connect("destroy", self.close)
        self.layout = box(0, horizontal=True)
        self.window.add(self.layout)
        self.rail = style(box(6), "rail")
        self.layout.pack_start(self.rail, False, False, 0)
        page = style(box(14), "page")
        page.set_border_width(30)
        self.layout.pack_start(page, True, True, 0)
        self.scroll = Gtk.ScrolledWindow()
        self.scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.content = box(12)
        self.scroll.add(self.content)
        page.pack_start(self.scroll, True, True, 0)
        self.actions = box(10, horizontal=True)
        page.pack_end(self.actions, False, False, 0)
        self.release_dir = cli.KIT.parent / "download"
        self.factory = next(cli.KIT.parent.glob("walleye-rp1a.201005.004.a1-factory-*.zip"), None)
        self.program = detect_fastboot()
        self.wifi = None
        self.welcome()

    def tr(self, en, zh):
        return zh if self.language == "zh" else en

    def close(self, *_):
        self.password = None
        self.pool.shutdown(wait=False)
        Gtk.main_quit()

    def page(self, index, title, description):
        tr = self.tr
        self.window.set_title(tr("Pixel 2 · Debian setup", "Pixel 2 · Debian 设置向导"))
        for container in (self.content, self.actions, self.rail):
            for child in container.get_children():
                container.remove(child)
        self.index = index
        self.rail.add(label("Debian ES", "brand", wrap=False))
        self.rail.add(label("Pixel 2   /   walleye", "sub", wrap=False))
        self.rail.add(Gtk.Box(height_request=32))
        steps = [tr("Choose mode", "选择使用方式"), tr("Files & tools", "准备文件"),
                 tr("Your account", "个人设置"), tr("Start phone", "启动手机")]
        if self.installing:
            steps.extend([tr("Verify phone", "核对手机"), tr("Install", "确认安装")])
        for i, text in enumerate(steps):
            mark = "✓ " if i < index else f"{i+1:02d}"
            row = label(f"{mark}    {text}", "step", wrap=False)
            if i <= index:
                style(row, "active" if i == index else "passed")
            self.rail.add(row)
        self.rail.pack_end(label(tr("5-inch Pixel 2 only", "仅限小屏 Pixel 2"), "sub", wrap=False), False, False, 0)
        self.rail.set_size_request(213, -1)
        self.content.add(label(tr("STEP", "步骤") + f"   {index + 1} / {len(steps)}", "eyebrow"))
        self.content.add(label(title, "title"))
        self.content.add(label(description))
        self.scroll.get_vadjustment().set_value(0)

    def navigation(self, title, action, back=None, *, danger=False):
        if back:
            self.actions.pack_start(button(self.tr("Back", "上一步"), back), False, False, 0)
        self.next = button(title, action, "erase" if danger else "primary")
        self.actions.pack_end(self.next, False, False, 0)
        self.window.show_all()

    def work(self, title, task, on_success, retry, *, review_status=False):
        """Make one blocking call off the GTK thread. A failure stops this step."""
        tr = self.tr
        self.busy = True
        self.page(self.index, title, tr("You can leave this window open while the step runs.",
                                      "请保持窗口打开，完成后会自动进入下一步。"))
        self.bar = Gtk.ProgressBar()
        self.content.add(self.bar)
        self.detail = label("")
        self.content.add(self.detail)
        self.window.show_all()
        self.determinate = False

        def pulse():
            if self.determinate:
                return False
            self.bar.pulse()
            return True

        timer = GLib.timeout_add(95, pulse)

        def completed(future):
            if not self.determinate:
                GLib.source_remove(timer)
            self.busy = False
            error = future.exception()
            if error is None:
                on_success(future.result())
                return
            detail = str(error)
            if isinstance(error, json.JSONDecodeError):
                detail = tr("The release manifest is unreadable. Extract the complete ZIP in a new folder.",
                            "无法读取发行清单。请新建文件夹，重新解压完整发行包。")
            heading = (tr("This phone can stay in trial mode", "已保留手机原有系统")
                       if isinstance(error, installation.StockMismatch) else tr("Check this step", "这一步需要处理"))
            self.page(self.index, heading, detail)
            if isinstance(error, installation.StockMismatch):
                self.content.add(label(tr("Save your trial files before choosing Power → Restart on the phone.",
                                          "退出前请先保存试用文件，再在手机控制中心选择 Power → Restart。"), "note"))
                self.navigation(tr("Keep using the trial", "继续试用"), self.window.destroy)
            elif isinstance(error, installation.NotStarted):
                self.navigation(tr("Return to phone check", "返回核对手机"), self.desktop)
            elif review_status:
                self.content.add(label(tr("Keep power connected. Check progress before doing anything else.",
                                          "请保持供电，先确认手机上的安装进度。"), "warning"))
                self.navigation(tr("Check progress", "查看进度"), retry)
            else:
                self.navigation(tr("Go back", "返回检查"), retry)

        self.pool.submit(task).add_done_callback(lambda result: GLib.idle_add(completed, result))

    def progress(self, part, sent, total):
        def update():
            self.determinate = True
            self.bar.set_fraction(sent / total)
            name = self.tr("Debian", "Debian 系统") if part == "squashfs" else self.tr("Your files", "机主文件")
            self.detail.set_text(f"{name}    {sent / 2**20:.0f} / {total / 2**20:.0f} MiB    {sent * 100 // total}%")
            if part == "overlay" and sent == total:
                self.detail.set_text(self.tr("Files sent. The phone is verifying them.",
                                             "文件已发送，手机正在核对内容。"))
        GLib.idle_add(update)

    def welcome(self):
        tr = self.tr
        self.page(0, tr("How would you like to start?", "想怎样使用这台 Pixel 2？"),
                  tr("Both options start in memory. Try the desktop before making a permanent change.",
                     "两种方式都会先从内存启动。可以先体验桌面，再决定是否安装。"))

        def choose(group, title, body):
            item = style(Gtk.RadioButton.new_from_widget(group), "card")
            text = box(5)
            text.add(label(title, "heading"))
            text.add(label(body))
            item.add(text)
            self.content.add(item)
            return item

        trial = choose(None, tr("Try Debian", "从内存试用"),
                       tr("Keep Android and its files. Restart to leave the trial. Save your work first.",
                          "保留 Android 和原有文件。重启即可退出，试用中新增的文件需要先导出。"))
        install = choose(trial, tr("Install on phone  ·  Experimental", "安装到手机  ·  实验功能"),
                         tr("Replaces Android and erases all personal data. Only for a spare MP1 with a backup.",
                            "替换 Android，清除全部个人数据。仅适用于已备份的 MP1 备用机。"))
        install.set_active(self.installing)

        def update_steps(item):
            self.installing = item.get_active()
            self.welcome()

        install.connect("toggled", update_steps)
        self.content.add(label(tr("Already unlocked bootloader required. Unlocking erases data. "
                                  "Stock Android 11 round trip and permanent installation still need a spare-phone test.",
                                  "仅支持引导程序已解锁的手机。解锁会清除数据。原厂 Android 11 往返和永久安装仍待备用机实测。"),
                               "note"))

        def change_language():
            self.installing = install.get_active()
            self.language = tr("zh", "en")
            self.welcome()

        def proceed():
            self.installing = install.get_active()
            self.files()

        self.actions.add(button(tr("中文", "English"), change_language))
        self.navigation(tr("Continue", "下一步"), proceed)

    def file_row(self, title, initial, hint):
        self.content.add(label(title, "field"))
        row = box(8, horizontal=True)
        entry = Gtk.Entry(placeholder_text=hint)
        if initial:
            entry.set_text(str(initial))
            entry.set_position(-1)
        row.pack_start(entry, True, True, 0)

        def choose():
            dialog = Gtk.FileChooserNative.new(title, self.window, Gtk.FileChooserAction.OPEN,
                                               self.tr("Select", "选择"), self.tr("Cancel", "取消"))
            if dialog.run() == Gtk.ResponseType.ACCEPT:
                entry.set_text(dialog.get_filename())
                entry.set_position(-1)
            dialog.destroy()

        row.add(button(self.tr("Browse", "浏览"), choose))
        self.content.add(row)
        return entry

    def files(self):
        tr = self.tr
        self.page(1, tr("Get the original files ready", "准备原厂文件和启动工具"),
                  tr("Use the complete Android 11 RP1A.201005.004.A1 ZIP for walleye. Do not run flash-all.",
                     "请选择小屏 Pixel 2 的 Android 11 RP1A.201005.004.A1 原厂压缩包，无需解压或运行刷机脚本。"))
        factory = self.file_row(tr("Google factory ZIP", "Google 原厂 ZIP"), self.factory, "walleye-…-factory-….zip")
        program = self.file_row(tr("Fastboot program", "Fastboot 启动工具"), self.program,
                                "platform-tools/fastboot.exe" if android.POWERSHELL.is_file() else "fastboot")
        wifi = self.file_row(tr("Wi-Fi firmware · optional", "Wi-Fi 固件  ·  可选"), self.wifi,
                             tr("Leave blank to download from linux-firmware", "留空时从 linux-firmware 下载"))
        links = box(8, horizontal=True)
        links.add(Gtk.LinkButton.new_with_label(FACTORY_URL, tr("Get Google ZIP", "获取原厂包")))
        links.add(Gtk.LinkButton.new_with_label(TOOLS_URL, tr("Get Platform Tools", "获取启动工具")))
        self.content.add(links)

        def proceed():
            self.factory = selected_path(factory)
            self.program = str(selected_path(program))
            self.wifi = selected_path(wifi) if wifi.get_text().strip() else None
            folder = cli.KIT.parent / "session"
            index = 1
            while folder.exists() or folder.is_symlink():
                index += 1
                folder = cli.KIT.parent / f"session{index}"
            self.args = Namespace(action="start", release_dir=self.release_dir, work_dir=folder,
                                  timezone=self.timezone or tr("UTC", "Asia/Shanghai"), password_file=None,
                                  factory_zip=self.factory, factory_dir=None, modem_dir=None, vendor_dir=None,
                                  firmware_dir=None, atheros_firmware=self.wifi, fetch_wifi=not self.wifi,
                                  authorized_key=None, identity=None, check=True, fastboot=self.program,
                                  dry_run=False, wait_seconds=170)
            self.work(tr("Checking the computer", "检查电脑环境"), self.check_files, self.account, self.files)

        self.navigation(tr("Check files", "检查文件"), proceed, self.welcome)

    def check_files(self):
        tr = self.tr
        if not self.factory.is_file():
            raise SystemExit(tr("Choose the complete factory ZIP.", "请选择完整的原厂 ZIP 文件。"))
        if self.wifi and not self.wifi.is_file():
            raise SystemExit(tr("Check the Wi-Fi file or leave it blank.", "请检查 Wi-Fi 固件路径，或清空这一项自动下载。"))
        if android.POWERSHELL.is_file() and not self.program.lower().endswith(".exe"):
            raise SystemExit(tr("In WSL, select the Windows fastboot.exe in Platform Tools.",
                                "在 WSL 中，请选择 Windows 平台工具里的 fastboot.exe。可以直接粘贴 Windows 路径。"))
        if not shutil.which(self.program):
            raise SystemExit(tr("Select the Fastboot executable inside Platform Tools. In WSL use fastboot.exe.",
                                "请选择 Platform Tools 目录里的 Fastboot 程序。在 WSL 中请选择 Windows 版 fastboot.exe。"))
        data, _, _ = cli.release.manifest_data(self.release_dir, android=True, installing=self.installing)
        cli.prepare_tools(self.args, tr)
        if shutil.disk_usage(self.args.work_dir.parent).free < 1024 ** 3:
            raise SystemExit(tr("Allow 1 GiB of free space for preparation.", "请为准备工作预留至少 1 GiB 空间。"))

        return data["timezones"]

    def account(self, timezones):
        tr = self.tr
        self.page(2, tr("Set up your account", "设置登录密码和时区"),
                  tr("Sign in as user on the phone. Use letters, digits, spaces or ASCII symbols on its keyboard.",
                     "手机登录名为 user。请使用屏幕键盘能输入的英文字母、数字、空格或半角符号。"))
        self.content.add(label(tr("Password for login and unlock", "登录和解锁密码"), "field"))
        password = Gtk.Entry(visibility=False, input_purpose=Gtk.InputPurpose.PASSWORD)
        repeat = Gtk.Entry(visibility=False, input_purpose=Gtk.InputPurpose.PASSWORD,
                           placeholder_text=tr("Repeat password", "再输入一次密码"))
        self.content.add(password)
        self.content.add(repeat)
        self.content.add(label(tr("Time zone", "时区"), "field"))
        timezone = Gtk.Entry(text=self.args.timezone)
        completion = Gtk.EntryCompletion()
        model = Gtk.ListStore(str)
        for zone in timezones:
            model.append([zone])
        completion.set_model(model)
        completion.set_text_column(0)
        timezone.set_completion(completion)
        self.content.add(timezone)
        self.content.add(label(tr("Your SSH private key stays in the session folder on this computer. Keep it private.",
                                  "SSH 私钥只保存在电脑的会话目录里。请妥善保管这个目录。"), "note"))
        warning = label("")
        self.content.add(warning)

        def proceed():
            value = password.get_text()
            if not value or not value.isascii() or not value.isprintable():
                warning.set_text(tr("Enter a password the keyboard can type.", "请使用上面列出的字符输入密码。"))
                password.grab_focus()
                return
            if value != repeat.get_text():
                warning.set_text(tr("Passwords differ. Please type them again.", "两次输入的密码不同，请重新输入。"))
                repeat.grab_focus()
                return
            self.timezone = timezone.get_text().strip()
            if self.timezone not in timezones:
                warning.set_text(tr("Choose a time zone from the list.", "请从输入提示中选择有效时区。"))
                timezone.grab_focus()
                return
            self.args.timezone = self.timezone
            self.password = value if self.installing else None
            password.set_text("")
            repeat.set_text("")
            self.work(tr("Preparing your private files", "正在准备机主文件"),
                      lambda: cli.prepare(self.args, tr, password=value), self.start_page, self.files)

        self.navigation(tr("Prepare files", "准备文件"), proceed, self.files)
        password.grab_focus()

    def start_page(self, _=None):
        tr = self.tr
        self.page(3, tr("Start from memory", "从内存启动手机"),
                  tr("The phone's storage will stay read-only. Only connect one unlocked 5-inch Pixel 2.",
                     "本次启动保持手机存储只读。请只连接一台引导程序已解锁的小屏 Pixel 2。"))
        self.content.add(label(tr("1   Charge to at least 50%. Power off the phone.\n\n"
                                  "2   Hold Volume Down and Power until Fastboot appears.\n\n"
                                  "3   Connect the phone directly to the computer with a USB data cable.",
                                  "1   建议先充电至 50% 以上，然后将手机关机。\n\n"
                                  "2   同时按住音量减和电源键，直到出现 Fastboot 界面。\n\n"
                                  "3   使用 USB 数据线将手机直接连接到电脑。"), "note"))
        self.session_note()
        if (self.args.work_dir / "device.json").is_file():
            self.content.add(label(tr("If the phone is still waiting for files, fix USB and resume within 300 seconds "
                                      "of startup. Use Start again only after the phone returns to Fastboot.",
                                      "手机还在等待文件时，请修复 USB 连接，在启动后 300 秒内继续发送。"
                                      "如果手机已返回 Fastboot，再选择重新启动试用。"), "warning"))
            self.actions.add(button(tr("Start again", "重新启动试用"), lambda: self.transfer("start")))
            self.navigation(tr("Resume USB transfer", "继续发送"), lambda: self.transfer("send"))
        else:
            self.navigation(tr("Start trial", "启动试用"), lambda: self.transfer("start"))

    def transfer(self, action):
        self.args.action = action
        self.work(self.tr("Starting the phone · keep USB connected", "正在启动，请保持 USB 连接"),
                  lambda: cli.send(self.args, self.tr, progress=self.progress), self.desktop, self.start_page)

    def session_note(self):
        self.content.add(label(self.tr("Private session on this computer", "本次会话保存在电脑上"), "field"))
        path = label(str(self.args.work_dir), "key")
        path.set_selectable(True)
        self.content.add(path)

    def desktop(self, _=None):
        tr = self.tr
        self.page(3, tr("Sign in on the phone", "在手机上登录"),
                  tr("Wait for the login screen. Type user, press Enter and use the password you just chose.",
                     "请等待登录界面出现。先输入 user，按回车，再输入刚才设置的密码。"))
        self.content.add(label(tr("Open Control Center at the top right. Try the keyboard and Wi-Fi. "
                                  "Everything is still in memory. Save any new files before restarting.",
                                  "点按右上角打开控制中心，试试键盘和 Wi-Fi。现在仍在内存中运行，重启前请导出要保留的文件。"), "note"))
        self.session_note()
        if self.installing:
            self.content.add(label(tr("Continue only after touch input works. The next check is read-only.",
                                      "请先确认触屏和桌面能正常使用。下一步只核对手机，暂不写入。")))
            self.actions.pack_start(button(tr("Stay in trial", "继续试用"), self.window.destroy), False, False, 0)
            self.navigation(tr("Verify phone", "核对手机"), self.pair)
        else:
            self.content.add(label(tr("To leave, choose Power → Restart in Control Center.",
                                      "退出试用时，在控制中心选择 Power → Restart。")))
            self.navigation(tr("Finish", "完成"), self.window.destroy)

    def pair(self):
        self.index = 4
        self.work(self.tr("Reading the phone fingerprint", "正在读取手机指纹"), scan_key,
                  self.show_key, self.desktop)

    def show_key(self, pair):
        tr = self.tr
        key, fingerprint = pair
        self.page(4, tr("Match this fingerprint", "确认连接的是这台手机"),
                  tr("On the phone open Control Center → Network → SSH fingerprint. Compare every character.",
                     "请在手机控制中心打开 Network，找到 SSH fingerprint，逐个字符核对下面的内容。"))
        text = label(fingerprint, "key")
        text.set_selectable(True)
        self.content.add(text)
        self.content.add(label(tr("If anything differs, stop here. No phone data has been erased.",
                                  "如果有任何不同，请停止操作。目前没有清除手机数据。"), "note"))
        agree = Gtk.CheckButton(label=tr("The full fingerprint matches the phone", "我已核对手机，完整指纹一致"))
        self.content.add(agree)

        def check():
            trial_hosts = self.args.work_dir / "known_hosts"
            if trial_hosts.stat().st_size:
                connection.login(self.args, tr)
            else:
                with tempfile.TemporaryDirectory(dir=self.args.work_dir) as folder:
                    pending = Path(folder) / "known_hosts"
                    pending.write_bytes(key)
                    connection.login(self.args, tr, pending=pending)
                    pending.replace(trial_hosts)
            return installation.plan_install(self.args, tr, self.password)

        self.navigation(tr("Check installation", "检查安装条件"),
                        lambda: self.work(tr("Checking stock Android and battery", "检查原厂系统和电池状态"),
                                          check, self.review, self.desktop), self.desktop)
        self.next.set_sensitive(False)
        agree.connect("toggled", lambda item: self.next.set_sensitive(item.get_active()))

    def review(self, result):
        plan, info = result
        tr = self.tr
        self.page(5, tr("Erase the phone and install Debian?", "清除手机数据并安装 Debian？"),
                  tr("This is the last step before writing. You can still cancel.", "这是写入前的最后一步，现在仍可取消。"))
        self.content.add(label(installation.summary(info, tr), "warning"))
        backup = Gtk.CheckButton(label=tr("I have a backup and the Google factory ZIP", "我已备份个人数据并保留 Google 原厂包"))
        self.content.add(backup)
        phrase = installation.challenge(info)
        self.content.add(label(tr(f"Type {phrase} to confirm", f"输入 {phrase} 确认清除"), "field"))
        typed = Gtk.Entry()
        self.content.add(typed)

        def proceed():
            answer = typed.get_text()

            def transfer():
                installation.apply(self.args, tr, self.password, plan, info, answer)
                self.password = None

            self.work(tr("Sending the installation files", "正在发送安装文件"),
                      transfer, self.follow, self.follow, review_status=True)

        self.actions.pack_start(button(tr("Cancel installation", "取消安装"), self.window.destroy), False, False, 0)
        self.navigation(tr("Erase and install", "清除数据并安装"), proceed, danger=True)
        self.next.set_sensitive(False)

        def changed(_):
            self.next.set_sensitive(backup.get_active() and typed.get_text() == phrase)

        backup.connect("toggled", changed)
        typed.connect("changed", changed)

    def follow(self, _=None):
        def task():
            installation.follow(self.args, self.tr, lambda message: GLib.idle_add(self.detail.set_text, message))

        self.work(self.tr("Installing · keep power connected", "正在安装，请保持供电"),
                  task, self.finished, self.follow, review_status=True)

    def finished(self, _):
        self.page(5, self.tr("Ready for the first boot", "可以首次启动了"), self.tr(*installation.PHASES["done"]))
        self.content.add(label(self.tr("The login is user with your chosen password. Keep the bootloader unlocked. "
                                       "The installed system will generate a new SSH fingerprint.",
                                       "登录名仍为 user，密码沿用刚才的设置。请保持引导程序解锁。首次开机会生成新的 SSH 指纹。"),
                               "note"))
        self.session_note()
        self.navigation(self.tr("Finish", "完成"), self.window.destroy)


def launch(language):
    if not Gtk.init_check()[0]:
        raise SystemExit("Open setup in Linux desktop or WSLg.\n请在 Linux 图形桌面或 WSLg 中打开向导。")
    provider = Gtk.CssProvider()
    provider.load_from_data(STYLE)
    Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), provider,
                                             Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    assistant = Assistant(language)
    assistant.window.present()
    Gtk.main()
