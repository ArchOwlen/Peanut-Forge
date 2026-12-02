"""Build: the pipeline rail (Import, Pack, Push), progress, verdict and the log."""
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk  # noqa: E402

from .page_setup import page_header, scrolled_page
from . import library
from .batch import Batch
from .pipeline import Pipeline
from .ui import LogView, ui

STATION_TEXT = {
    "import": ("Import", "Game files into one .nup"),
    "pack": ("Pack", "Rewrite code, build shaders"),
    "push": ("Push", "Copy to the phone over adb"),
}


class Station(Gtk.Box):
    def __init__(self, key, n):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8, hexpand=True)
        self.add_css_class("station")
        self.key = key
        self.num = n
        top = Gtk.Box(spacing=10)
        self.badge = Gtk.Label(label=str(n))
        self.badge.add_css_class("badge")
        titles = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.CENTER)
        self.title = Gtk.Label(label=STATION_TEXT[key][0], xalign=0)
        self.title.add_css_class("st-title")
        self.sub = Gtk.Label(label=STATION_TEXT[key][1], xalign=0, wrap=True)
        self.sub.add_css_class("st-sub")
        titles.append(self.title)
        titles.append(self.sub)
        top.append(self.badge)
        top.append(titles)
        self.bar = Gtk.ProgressBar()
        self.bar.add_css_class("thin")
        self.append(top)
        self.append(self.bar)

    def set_mode(self, mode, frac=0.0, sub=None):
        for c in ("active", "done", "failed"):
            self.remove_css_class(c)
        if mode:
            self.add_css_class(mode)
        self.badge.set_label({"done": "✓", "failed": "!"}.get(mode, str(self.num)))
        self.bar.set_fraction(frac)
        self.sub.set_label(sub or STATION_TEXT[self.key][1])


class BuildPage(Gtk.Box):
    def __init__(self, win):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.win = win
        self.pipeline = None

        self.rail = Gtk.Box(spacing=0)
        self.stations = {}
        self.connectors = []
        for n, key in enumerate(("import", "pack", "push"), 1):
            st = Station(key, n)
            self.stations[key] = st
            self.rail.append(st)
            if key != "push":
                c = Gtk.Box(valign=Gtk.Align.CENTER)
                c.add_css_class("connector")
                self.connectors.append(c)
                self.rail.append(c)

        self.status = Gtk.Label(label="Ready when you are.", xalign=0, wrap=True)
        self.status.add_css_class("page-sub")
        self.go = Gtk.Button(label="Build")
        self.go.add_css_class("suggested-action")
        self.go.add_css_class("big-action")
        self.go.connect("clicked", self.on_go)
        self.cancel = Gtk.Button(label="Cancel", visible=False)
        self.cancel.add_css_class("destructive-action")
        self.cancel.connect("clicked", self.on_cancel)
        self.dry = Gtk.Button(label="Dry run", tooltip_text="Show the commands without importing, packing or pushing")
        self.dry.connect("clicked", lambda *_: self.on_go(dry=True))
        self.push_only = Gtk.Button(label="Push last build", tooltip_text="Send the last finished pack to the selected device")
        self.push_only.connect("clicked", self.on_push_only)
        actions = Gtk.Box(spacing=10, margin_top=4)
        actions.append(self.go)
        actions.append(self.cancel)
        spacer = Gtk.Box(hexpand=True)
        actions.append(spacer)
        actions.append(self.push_only)
        actions.append(self.dry)

        self.current = Gtk.Label(xalign=0, wrap=True, visible=False)
        self.current.add_css_class("heading")
        self.results = Adw.PreferencesGroup(title="Results", visible=False)
        self.result_rows = []
        self.verdict = Gtk.Label(xalign=0, wrap=True, visible=False)
        self.verdict.add_css_class("verdict")
        self.folder_btn = Gtk.Button(label="Open pack folder", visible=False, halign=Gtk.Align.START)
        self.folder_btn.connect("clicked", self.open_pack)
        self.log = LogView(260)
        self.log_exp = Gtk.Expander(label="Build log", child=self.log, expanded=True)

        sw, _ = scrolled_page(page_header("Build", "Import, pack, then push to your device."),
                              self.current, self.rail, self.status, actions, self.verdict, self.results, self.folder_btn, self.log_exp)
        self.append(sw)
        self.pack_dir = ""
        self.batch = None

    def refresh_button(self):
        if self.batch and self.batch.running:
            return
        gp = self.win.game_page
        n = len(gp.selected_games())
        if n > 1:
            self.go.set_label(f"Build {n} games")
        elif n == 1:
            self.go.set_label("Build 1 game")
        else:
            self.go.set_label("Build")

    # ------------------------------------------------------------------------------------------------------
    def set_running(self, running):
        self.go.set_sensitive(not running)
        self.dry.set_sensitive(not running)
        self.push_only.set_sensitive(not running)
        self.cancel.set_visible(running)
        self.win.set_busy(running)

    def on_cancel(self, *_):
        if self.batch and self.batch.running:
            self.batch.cancel()
        elif self.pipeline:
            self.pipeline.cancel()

    def reset_rail(self):
        for st in self.stations.values():
            st.set_mode("", 0.0)
        for c in self.connectors:
            c.remove_css_class("done")

    def on_go(self, *_, dry=False):
        if self.pipeline and self.pipeline.running or (self.batch and self.batch.running):
            return
        gp = self.win.game_page
        games = gp.selected_games()
        if games and not dry:
            return self.run_batch(games, gp.skipped_games())
        if not games and gp.entries and not dry:
            self.win.toast("Nothing selected: tick at least one game on the Game page.")
            return
        self.run_single(dry)

    def run_batch(self, games, skipped):
        self.log.clear()
        self.verdict.set_visible(False)
        self.folder_btn.set_visible(False)
        self.clear_results()
        self.reset_rail()
        for e, why in skipped:
            self.add_result(e, "skipped", why)
        self.batch = Batch(self.win.settings, self.win.tc, games, skipped,
                           lambda l: ui(self.log.append, l), lambda st: ui(self.render, st),
                           lambda i, n, e, out: ui(self.batch_game, i, n, e, out),
                           lambda outs: ui(self.batch_finished, outs))
        self.pipeline = None
        self.set_running(True)
        self.batch.start()

    def batch_game(self, i, n, e, out):
        if out is None:
            self.reset_rail()
            self.current.set_label(f"Game {i + 1} of {n}: {e.name}" if n > 1 else e.name)
            self.current.set_visible(True)
            self.status.set_label("Starting…")
            self.pipeline = self.batch.pipeline
            row = self.add_result(e, "running", "Building…")
            self._running_row = row
        else:
            self.update_result(self._running_row, out.status, out.note)
            st = self.batch.pipeline.state if self.batch.pipeline else None
            if st and st.pack_dir:
                self.pack_dir = st.pack_dir

    def batch_finished(self, outs):
        self.set_running(False)
        self.current.set_visible(False)
        built = sum(1 for o in outs if o.status == "built")
        failed = sum(1 for o in outs if o.status == "failed")
        skipped = sum(1 for o in outs if o.status == "skipped")
        cancelled = sum(1 for o in outs if o.status == "cancelled")
        bits = [f"{built} built"]
        if failed:
            bits.append(f"{failed} failed")
        if skipped:
            bits.append(f"{skipped} skipped")
        if cancelled:
            bits.append(f"{cancelled} cancelled")
        self.verdict.set_label(", ".join(bits) + ".")
        for c in ("good", "bad", "info"):
            self.verdict.remove_css_class(c)
        self.verdict.add_css_class("good" if built and not failed and not cancelled else "bad" if failed or cancelled else "info")
        self.verdict.set_visible(True)
        self.status.set_label("Finished" if not cancelled else "Cancelled")
        self.win.game_page.rescan()          # built games now show as built
        self.win.refresh_nav()
        self.win.device_page.refresh_status_async()
        pd = self.pack_dir or self.win.settings.last_pack_dir
        self.folder_btn.set_visible(bool(pd and Path(pd).is_dir()))

    # ---- results list -----------------------------------------------------------------------------------------
    def clear_results(self):
        for r in self.result_rows:
            self.results.remove(r)
        self.result_rows = []
        self.results.set_visible(False)

    def add_result(self, e, status, note):
        row = Adw.ActionRow(title=GLib.markup_escape_text(e.name), subtitle=GLib.markup_escape_text(note))
        self.results.add(row)
        self.result_rows.append(row)
        self.results.set_visible(True)
        self.update_result(row, status, note)
        return row

    ICONS = {"built": ("emblem-ok-symbolic", "ok-icon"), "failed": ("dialog-error-symbolic", "err-icon"),
             "skipped": ("dialog-warning-symbolic", "warn-icon"), "cancelled": ("process-stop-symbolic", "warn-icon"),
             "running": ("media-playback-start-symbolic", "ok-icon")}

    def update_result(self, row, status, note):
        row.set_subtitle(GLib.markup_escape_text(note))
        old = getattr(row, "_pf_icon", None)
        if old:
            row.remove(old)
        name, cls = self.ICONS[status]
        img = Gtk.Image.new_from_icon_name(name)
        img.add_css_class(cls)
        row.add_prefix(img)
        row._pf_icon = img

    def run_single(self, dry):
        self.batch = None
        self.log.clear()
        self.verdict.set_visible(False)
        self.folder_btn.set_visible(False)
        self.clear_results()
        self.current.set_visible(False)
        self.reset_rail()
        self.pipeline = Pipeline(self.win.settings, self.win.tc, lambda l: ui(self.log.append, l),
                                 lambda st: ui(self.render, st), lambda ok, note: ui(self.finished, ok, note))
        self.set_running(True)
        if not self.pipeline.start(dry_run=dry):
            self.set_running(False)

    def on_push_only(self, *_):
        s = self.win.settings
        if not (s.last_pack_dir and s.last_game and Path(s.last_pack_dir).is_dir()):
            self.win.toast("Nothing to push yet: build a game first.")
            return
        self.log.clear()
        self.verdict.set_visible(False)
        self.pipeline = Pipeline(s, self.win.tc, lambda l: ui(self.log.append, l), lambda st: ui(self.render, st),
                                 lambda ok, note: ui(self.finished, ok, note))
        self.set_running(True)
        self.pipeline.push(s.last_pack_dir, s.last_game)

    def render(self, st):
        order = ("import", "pack", "push")
        for i, key in enumerate(order):
            if st.finished[key]:
                self.stations[key].set_mode("done", 1.0)
            elif st.stage == key:
                self.stations[key].set_mode("active", st.frac[key], st.label)
        self.connectors[0].add_css_class("done") if st.finished["import"] else None
        self.connectors[1].add_css_class("done") if st.finished["pack"] else None
        self.status.set_label(st.label)
        if st.pack_dir:
            self.pack_dir = st.pack_dir

    def finished(self, ok, note):
        self.set_running(False)
        st = self.pipeline.state
        if not ok:
            for key in ("import", "pack", "push"):
                if self.stations[key].has_css_class("active"):
                    self.stations[key].set_mode("failed", st.frac[key], "Stopped here")
        self.verdict.set_label(note + (f"  ({st.timing})" if ok and st.timing else ""))
        for c in ("good", "bad", "info"):
            self.verdict.remove_css_class(c)
        self.verdict.add_css_class("good" if ok else "bad")
        self.verdict.set_visible(True)
        self.status.set_label("Finished" if ok else "Stopped")
        pd = st.pack_dir or self.win.settings.last_pack_dir
        self.pack_dir = pd
        self.folder_btn.set_visible(bool(pd and Path(pd).is_dir()))
        self.win.refresh_nav()
        self.win.device_page.refresh_status_async()

    def open_pack(self, *_):
        if self.pack_dir:
            Gtk.FileLauncher.new(Gio.File.new_for_path(self.pack_dir)).launch(self.win, None, None)
