import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk  # noqa: E402

from . import APP_NAME, __version__, config
from .page_build import BuildPage
from .page_device import DevicePage
from .page_game import GamePage
from .page_setup import SetupPage
from .toolchain import Toolchain


class Window(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title=APP_NAME, default_width=1080, default_height=760)
        self.settings = config.load()
        self.tc = Toolchain(self.settings)
        self.busy = False
        self.tool_ok = {"python": False, "build": False}

        self.toasts = Adw.ToastOverlay()
        split = Adw.OverlaySplitView(sidebar_width_fraction=0.22, min_sidebar_width=210, max_sidebar_width=260)
        split.set_sidebar(self.make_sidebar())
        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE, transition_duration=120)
        self.setup_page = SetupPage(self)
        self.game_page = GamePage(self)
        self.build_page = BuildPage(self)
        self.device_page = DevicePage(self)
        for key, page in (("setup", self.setup_page), ("game", self.game_page), ("build", self.build_page),
                          ("device", self.device_page)):
            self.stack.add_named(page, key)
        tv = Adw.ToolbarView()
        hb = Adw.HeaderBar()
        hb.set_show_title(False)
        tv.add_top_bar(hb)
        tv.set_content(self.stack)
        split.set_content(tv)
        self.toasts.set_child(split)
        self.set_content(self.toasts)
        self.nav.select_row(self.nav.get_row_at_index(self.first_page()))
        self.refresh_nav()

    def first_page(self):
        s = self.settings
        if not s.source_root:
            return 0
        return 2 if s.inputs else 1

    def make_sidebar(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.add_css_class("sidebar-pane")
        head = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, margin_top=22, margin_bottom=16, margin_start=18, margin_end=18)
        t = Gtk.Label(label="Peanut Forge", xalign=0)
        t.add_css_class("brand")
        sub = Gtk.Label(label=f"Switch games for your handheld · v{__version__}", xalign=0, wrap=True)
        sub.add_css_class("brand-sub")
        head.append(t)
        head.append(sub)
        box.append(head)
        self.nav = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        self.nav.add_css_class("navigation-sidebar")
        self.nav_items = {}
        for key, title in (("setup", "Setup"), ("game", "Game"), ("build", "Build"), ("device", "Device")):
            row = Gtk.ListBoxRow()
            row.add_css_class("nav-row")
            row.page_key = key
            h = Gtk.Box(spacing=12, margin_top=8, margin_bottom=8, margin_start=10, margin_end=10)
            dot = Gtk.Box(valign=Gtk.Align.CENTER)
            dot.add_css_class("dot")
            v = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            tl = Gtk.Label(label=title, xalign=0)
            tl.add_css_class("nav-title")
            hint = Gtk.Label(label="", xalign=0)
            hint.add_css_class("nav-hint")
            v.append(tl)
            v.append(hint)
            h.append(dot)
            h.append(v)
            row.set_child(h)
            self.nav.append(row)
            self.nav_items[key] = (dot, hint)
        self.nav.connect("row-selected", lambda _l, r: r and self.stack.set_visible_child_name(r.page_key))
        box.append(self.nav)
        return box

    # ---- shared -----------------------------------------------------------------------------------------------
    def toast(self, text):
        self.toasts.add_toast(Adw.Toast(title=text, timeout=4))

    def set_busy(self, busy):
        self.busy = busy
        self.refresh_nav()

    def _mark(self, key, state, hint):
        dot, lab = self.nav_items[key]
        for c in ("ready", "todo", "busy"):
            dot.remove_css_class(c)
        if state:
            dot.add_css_class(state)
        lab.set_label(hint)

    def refresh_nav(self):
        s = self.settings
        from pathlib import Path
        src = bool(s.source_root and Path(s.source_root).is_dir())
        keys = bool(s.keys_path and Path(s.keys_path).is_file())
        self._mark("setup", "ready" if src else "todo", "Source imported" if src else "Import the source zip")
        gp = getattr(self, "game_page", None)
        if gp is not None and gp.entries:
            n = len(gp.selected_games())
            self._mark("game", "ready" if n else "todo", f"{n} of {len(gp.entries)} selected")
        else:
            n = len(s.inputs)
            self._mark("game", "ready" if n else "todo", f"{n} source{'s' if n != 1 else ''}" if n else "Add your game files")
        tools = self.tool_ok.get("python") and self.tool_ok.get("build")
        ready = bool(src and n and tools)
        self._mark("build", "busy" if self.busy else "ready" if ready else "", "Running…" if self.busy else
                   ("Ready to build" if ready else "Finish setup and add files"))
        self._mark("device", "ready" if s.device_serial else "todo", s.device_serial or "Connect a phone")
