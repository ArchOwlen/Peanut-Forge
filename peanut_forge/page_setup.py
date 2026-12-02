"""Setup: the Peanuts source zip, prod.keys and the toolchain."""
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk  # noqa: E402

from . import config, inputs, paths, sources
from .runner import Job
from .ui import LogView, bg, ui, status_icon


def page_header(title, sub):
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, margin_bottom=14)
    t = Gtk.Label(label=title, xalign=0)
    t.add_css_class("page-title")
    s = Gtk.Label(label=sub, xalign=0, wrap=True)
    s.add_css_class("page-sub")
    box.append(t)
    box.append(s)
    return box


def scrolled_page(*children):
    sw = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True)
    clamp = Adw.Clamp(maximum_size=860, tightening_threshold=620, margin_top=28, margin_bottom=28,
                      margin_start=20, margin_end=20)
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
    for c in children:
        box.append(c)
    clamp.set_child(box)
    sw.set_child(clamp)
    return sw, box


class SetupPage(Gtk.Box):
    def __init__(self, win):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.win = win
        self.busy = False
        s = win.settings

        # --- source -------------------------------------------------------------------------------------------
        self.src_group = Adw.PreferencesGroup(title="Peanuts source",
                                              description="The Peanuts Native source zip holds the builder this app drives.")
        self.src_row = Adw.ActionRow(title="Source zip", subtitle="Not imported yet")
        b = Gtk.Button(label="Import zip…", valign=Gtk.Align.CENTER)
        b.add_css_class("suggested-action")
        b.connect("clicked", self.pick_zip)
        self.src_row.add_suffix(b)
        self.src_group.add(self.src_row)
        self.docs_row = Adw.ActionRow(title="Documentation", subtitle="Imported with the source")
        self.docs_menu = Gtk.MenuButton(label="Open", valign=Gtk.Align.CENTER, sensitive=False)
        self.docs_row.add_suffix(self.docs_menu)
        self.src_group.add(self.docs_row)
        self.src_progress = Gtk.ProgressBar(visible=False, margin_top=6)
        self.src_progress.add_css_class("thin")
        self.src_group.add(self.src_progress)

        # --- keys ---------------------------------------------------------------------------------------------
        self.key_group = Adw.PreferencesGroup(
            title="Keys", description="Your own prod.keys, needed to import .nsp/.xci/.nsz/.xcz. A private copy is kept "
                                      "in this app's data folder; the file's contents are never shown or logged.")
        self.key_row = Adw.ActionRow(title="prod.keys", subtitle="Not set")
        self.key_forget = Gtk.Button(label="Forget", valign=Gtk.Align.CENTER, visible=False)
        self.key_forget.connect("clicked", self.forget_keys)
        kb = Gtk.Button(label="Choose…", valign=Gtk.Align.CENTER)
        kb.connect("clicked", self.pick_keys)
        self.key_row.add_suffix(self.key_forget)
        self.key_row.add_suffix(kb)
        self.key_group.add(self.key_row)

        # --- toolchain ----------------------------------------------------------------------------------------
        self.tc_group = Adw.PreferencesGroup(
            title="Toolchain", description="Everything installs into this app's own folder. No root needed.")
        self.all_btn = Gtk.Button(label="Set up everything", valign=Gtk.Align.CENTER)
        self.all_btn.add_css_class("suggested-action")
        self.all_btn.connect("clicked", lambda *_: self.run_tasks(["python", "build", "dotnet", "adb"]))
        self.tc_group.set_header_suffix(self.all_btn)
        self.tool_rows = {}
        for key, title in (("python", "Packer environment"), ("build", "Importer build tools"),
                           ("dotnet", "Shader translator (.NET SDK)"), ("adb", "Android platform-tools")):
            row = Adw.ActionRow(title=title, subtitle="Checking…")
            row.set_use_markup(False)
            btn = Gtk.Button(label="Install", valign=Gtk.Align.CENTER)
            btn.connect("clicked", lambda _b, k=key: self.run_tasks([k]))
            row.add_suffix(btn)
            self.tool_rows[key] = (row, btn)
            self.tc_group.add(row)
        self.tc_progress = Gtk.ProgressBar(visible=False, margin_top=6)
        self.tc_progress.add_css_class("thin")
        self.tc_group.add(self.tc_progress)
        self.log = LogView(200)
        self.log_exp = Gtk.Expander(label="Installer log", child=self.log, margin_top=6)

        sw, _ = scrolled_page(page_header("Setup", "Three things, once: the source, your keys, and the tools."),
                              self.src_group, self.key_group, self.tc_group, self.log_exp)
        self.append(sw)
        self.refresh()

    # ------------------------------------------------------------------------------------------------------
    def refresh(self):
        s = self.win.settings
        root = s.source_root
        if root and sources.find_root(root):
            self.src_row.set_title(f"Peanuts Native {sources.read_version(root)}")
            self.src_row.set_subtitle(root)
            menu = Gio.Menu()
            self.docs = sources.docs(root)
            for i, name in enumerate(self.docs):
                menu.append(name, f"win.doc{i}")
            self.docs_menu.set_menu_model(menu)
            self.docs_menu.set_sensitive(bool(self.docs))
            for i, (name, path) in enumerate(self.docs.items()):
                act = Gio.SimpleAction.new(f"doc{i}", None)
                act.connect("activate", lambda _a, _p, p=path: Gtk.FileLauncher.new(Gio.File.new_for_path(str(p))).launch(self.win, None, None))
                self.win.add_action(act)
        else:
            self.src_row.set_title("Source zip")
            self.src_row.set_subtitle("Not imported yet")
        have = bool(s.keys_path) and __import__("os").path.isfile(s.keys_path)
        self.key_row.set_subtitle("Stored privately" if have else "Not set")
        self.key_forget.set_visible(have)
        self.refresh_tools()
        self.win.refresh_nav()

    def refresh_tools(self):
        def work():
            return self.win.tc.status()

        def done(res):
            if isinstance(res, Exception):
                return
            self.win.tool_ok = {t.key: t.ok for t in res}
            for t in res:
                row, btn = self.tool_rows[t.key]
                row.set_subtitle(t.detail)
                btn.set_visible(not t.ok)
                btn.set_sensitive(not self.busy)
                if getattr(row, "_icon", None):
                    row.remove(row._icon)
                row._icon = status_icon(t.ok)
                row.add_prefix(row._icon)
            self.win.refresh_nav()
        bg(work, done)

    # ---- source -----------------------------------------------------------------------------------------
    def pick_zip(self, *_):
        d = Gtk.FileDialog(title="Choose the Peanuts source zip")
        f = Gtk.FileFilter()
        f.set_name("Zip archives")
        f.add_pattern("*.zip")
        d.set_default_filter(f)

        def done(dlg, res):
            try:
                gf = dlg.open_finish(res)
            except GLib.Error:
                return
            self.import_zip(gf.get_path())
        d.open(self.win, None, done)

    def import_zip(self, path):
        self.src_progress.set_visible(True)
        self.src_progress.set_fraction(0)
        self.src_row.set_subtitle("Extracting…")

        def work():
            return sources.import_zip(path, paths.source_dir(), lambda d, t: ui(self.src_progress.set_fraction, d / t))

        def done(res):
            self.src_progress.set_visible(False)
            if isinstance(res, Exception):
                self.win.toast(f"Import failed: {res}")
                self.refresh()
                return
            self.win.settings.source_root = str(res)
            config.save(self.win.settings)
            self.win.toast(f"Imported Peanuts Native {sources.read_version(res)}")
            self.refresh()
            self.win.game_page.rescan()
        bg(work, done)

    # ---- keys -------------------------------------------------------------------------------------------
    def pick_keys(self, *_):
        d = Gtk.FileDialog(title="Choose prod.keys")

        def done(dlg, res):
            try:
                gf = dlg.open_finish(res)
            except GLib.Error:
                return
            try:
                dest = inputs.store_keys(gf.get_path())
            except (ValueError, OSError) as e:
                self.win.toast(str(e))
                return
            self.win.settings.keys_path = str(dest)
            config.save(self.win.settings)
            self.win.toast("Keys stored privately")
            self.refresh()
            self.win.game_page.rescan()
        d.open(self.win, None, done)

    def forget_keys(self, *_):
        inputs.forget_keys()
        self.win.settings.keys_path = ""
        config.save(self.win.settings)
        self.refresh()

    # ---- installers -------------------------------------------------------------------------------------
    def run_tasks(self, keys):
        if self.busy:
            return
        s, tc = self.win.settings, self.win.tc
        if ("python" in keys or "build" in keys) and not sources.find_root(s.source_root or "/none"):
            self.win.toast("Import the Peanuts source zip first: it carries the environment file.")
            return
        self.busy = True
        self.all_btn.set_sensitive(False)
        self.tc_progress.set_visible(True)
        self.log_exp.set_expanded(True)

        def line(l):
            ui(self.log.append, l)

        def jr(cmd, env):
            line("+ " + " ".join(map(str, cmd)))
            rc_box = []
            j = Job(cmd, env=env, on_line=line, on_done=lambda rc: rc_box.append(rc))
            ui(lambda: self.tc_progress.pulse())
            j.start()
            while j.running:
                ui(self.tc_progress.pulse)
                __import__("time").sleep(0.4)
            return j.join()

        def work():
            st = {t.key: t for t in tc.status()}
            todo = [k for k in keys if not st[k].ok]
            if not todo:
                line("Nothing to install: already set up.")
                return True
            if "python" in todo or "build" in todo:
                tc.install_micromamba(line, lambda f: ui(self.tc_progress.set_fraction, f))
            for k in todo:
                line(f"--- {k}")
                if k == "python":
                    if tc.install_packer_env(s.source_root, jr) != 0:
                        raise RuntimeError("Creating the packer environment failed (see the log).")
                elif k == "build":
                    if tc.install_build_tools(jr) != 0:
                        raise RuntimeError("Installing the build tools failed (see the log).")
                elif k == "dotnet":
                    if tc.install_dotnet_sdk(jr, line) != 0:
                        raise RuntimeError("Installing the .NET SDK failed (see the log).")
                elif k == "adb":
                    tc.install_platform_tools(line, lambda f: ui(self.tc_progress.set_fraction, f))
            return True

        def done(res):
            self.busy = False
            self.all_btn.set_sensitive(True)
            self.tc_progress.set_visible(False)
            if isinstance(res, Exception):
                self.log.append(f"[RED] {res}")
                self.win.toast(str(res))
            else:
                self.win.toast("Toolchain ready")
            self.refresh_tools()
            self.win.game_page.rescan()
        bg(work, done)
