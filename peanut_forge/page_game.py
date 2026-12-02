"""Game: add files or whole folders; the app lists the games it finds, what each needs, and what the imported Peanuts
source can build. Pick which to build."""
import os
import threading
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
from gi.repository import Adw, Gdk, GLib, Gtk  # noqa: E402

from . import config, library, paths
from .catalog import SourceCatalog
from .toolchain import Toolchain
from .page_setup import page_header, scrolled_page
from .ui import bg, ui, human_bytes

CHIP = {
    library.READY: ("New", "ready"), library.BUILT: ("Already built", "built"), library.STALE: ("Update available", "stale"),
    library.UNSUPPORTED: ("Not supported", "unsupported"), library.PHONE: ("Phone only", "phone"),
    library.VERSION: ("Version not listed", "version"), library.NOBASE: ("Base missing", "nobase"),
}


class GamePage(Gtk.Box):
    def __init__(self, win):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.win = win
        s = win.settings
        self.entries, self.unidentified = [], []
        self.catalog = None
        self.probed = False
        self.gen = 0
        self.cancel_scan = None
        self.rows, self.src_rows, self.checks = [], [], {}

        # drop zone
        self.zone = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.zone.add_css_class("dropzone")
        t = Gtk.Label(label="Drop game files or your whole Switch folder here")
        t.add_css_class("dz-title")
        sub = Gtk.Label(label="Files (.nsp .nsz .xci .xcz), dump folders, or a folder holding many games. Updates and DLC are matched to their base game.", wrap=True, justify=Gtk.Justification.CENTER)
        sub.add_css_class("page-sub")
        btns = Gtk.Box(spacing=8, halign=Gtk.Align.CENTER, margin_top=6)
        bf = Gtk.Button(label="Add files…")
        bf.connect("clicked", self.add_files)
        bd = Gtk.Button(label="Add folder…")
        bd.add_css_class("suggested-action")
        bd.connect("clicked", self.add_folder)
        btns.append(bf)
        btns.append(bd)
        for w in (t, sub, btns):
            self.zone.append(w)
        dt = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        dt.connect("drop", self.on_drop)
        dt.connect("enter", lambda *_: (self.zone.add_css_class("hot"), Gdk.DragAction.COPY)[1])
        dt.connect("leave", lambda *_: self.zone.remove_css_class("hot"))
        self.zone.add_controller(dt)

        # sources
        self.src_group = Adw.PreferencesGroup(title="Sources")

        # library
        self.lib_head = Gtk.Box(spacing=8, margin_top=4)
        self.lib_title = Gtk.Label(label="Games found", xalign=0, hexpand=True)
        self.lib_title.add_css_class("heading")
        self.scan_note = Gtk.Label(label="", xalign=1, visible=False)
        self.scan_note.add_css_class("page-sub")
        self.spin = Gtk.Spinner(visible=False)
        b_new = Gtk.Button(label="Only new")
        b_new.set_tooltip_text("Select games that are not built yet, or have a newer update")
        b_new.connect("clicked", lambda *_: self.select_where(library.default_selected))
        b_all = Gtk.Button(label="All")
        b_all.connect("clicked", lambda *_: self.select_where(lambda g: g.buildable))
        b_none = Gtk.Button(label="None")
        b_none.connect("clicked", lambda *_: self.select_where(lambda g: False))
        for w in (self.lib_title, self.scan_note, self.spin, b_new, b_all, b_none):
            self.lib_head.append(w)
        self.banner = Adw.Banner(title="", revealed=False)
        self.lib_group = Adw.PreferencesGroup()
        self.unid_group = Adw.PreferencesGroup(title="Unidentified files", visible=False,
                                               description="No [TitleID] in the name, and the importer could not read them yet (needs keys and one earlier build). They are left out of the batch.")
        self.unid_rows = []

        # options
        self.opts = Adw.PreferencesGroup(title="Options")
        self.upd = Adw.EntryRow(title="Update version (single game only; empty for the newest)")
        self.upd.set_text(s.update_version)
        self.upd.connect("changed", lambda e: self._set("update_version", e.get_text().strip()))
        self.nup = Adw.ActionRow(title="Output folder", subtitle=s.nup_dir or "Beside each game's files")
        pick = Gtk.Button(label="Choose…", valign=Gtk.Align.CENTER)
        pick.connect("clicked", self.pick_out)
        clr = Gtk.Button(icon_name="edit-clear-symbolic", valign=Gtk.Align.CENTER, tooltip_text="Use the default")
        clr.add_css_class("flat")
        clr.connect("clicked", lambda *_: self.set_out(""))
        self.nup.add_suffix(clr)
        self.nup.add_suffix(pick)
        self.force = Adw.SwitchRow(title="Make the .nup again", subtitle="Otherwise a .nup newer than its inputs is reused.")
        self.force.set_active(s.force_nup)
        self.force.connect("notify::active", lambda r, _p: self._set("force_nup", r.get_active()))
        self.anyv = Adw.SwitchRow(title="Allow unlisted update versions", subtitle="Pack an update the game's profile has no build row for.")
        self.anyv.set_active(s.any_version)
        self.anyv.connect("notify::active", lambda r, _p: (self._set("any_version", r.get_active()), self.rescan()))
        cores = max(1, os.cpu_count() or 1)
        self.pj = Adw.SpinRow.new_with_range(0, cores, 1)
        self.pj.set_title("Code rewrite jobs")
        self.pj.set_subtitle("0 uses the builder's default (2)")
        self.pj.set_value(s.pack_jobs)
        self.pj.connect("notify::value", lambda r, _p: self._set("pack_jobs", int(r.get_value())))
        self.sj = Adw.SpinRow.new_with_range(0, cores * 2, 1)
        self.sj.set_title("Shader translation jobs")
        self.sj.set_subtitle("0 uses the builder's default (8)")
        self.sj.set_value(s.shader_jobs)
        self.sj.connect("notify::value", lambda r, _p: self._set("shader_jobs", int(r.get_value())))
        for r in (self.upd, self.nup, self.force, self.anyv, self.pj, self.sj):
            self.opts.add(r)

        sw, self.box = scrolled_page(page_header("Game", "Add one game, or point at your whole Switch folder."),
                                     self.zone, self.src_group, self.lib_head, self.banner, self.lib_group,
                                     self.unid_group, self.opts)
        self.append(sw)
        self.reload()

    def _set(self, k, v):
        setattr(self.win.settings, k, v)
        config.save(self.win.settings)

    # ---- sources ----------------------------------------------------------------------------------------------
    def reload(self):
        for r in self.src_rows:
            self.src_group.remove(r)
        self.src_rows = []
        items = self.win.settings.game_inputs()
        self.src_group.set_visible(bool(items))
        for gi_ in items:
            row = Adw.ActionRow(title=GLib.markup_escape_text(Path(gi_.path).name or gi_.path), subtitle=GLib.markup_escape_text(gi_.path))
            row.set_subtitle_lines(1)
            icon = Gtk.Image.new_from_icon_name("folder-symbolic" if Path(gi_.path).is_dir() else "text-x-generic-symbolic")
            row.add_prefix(icon)
            rm = Gtk.Button(icon_name="user-trash-symbolic", valign=Gtk.Align.CENTER, tooltip_text="Remove this source")
            rm.add_css_class("flat")
            rm.connect("clicked", lambda _b, p=gi_.path: self.remove(p))
            row.add_suffix(rm)
            self.src_group.add(row)
            self.src_rows.append(row)
        self.rescan()

    def add_paths(self, ps):
        have = {i.path for i in self.win.settings.game_inputs()}
        exts = self.catalog.exts if self.catalog else (".nsp", ".xci", ".nsz", ".xcz", ".nup")
        added = 0
        for p in ps:
            p = str(Path(p))
            ok = Path(p).is_dir() or Path(p).suffix.lower() in exts + (".nup",)
            if not ok:
                self.win.toast(f"Skipped {Path(p).name}: not a game file or folder")
                continue
            if p not in have:
                self.win.settings.inputs.append({"path": p, "role": "auto"})
                have.add(p)
                added += 1
        if added:
            config.save(self.win.settings)
            self.reload()

    def remove(self, path):
        self.win.settings.inputs = [i for i in self.win.settings.inputs if i["path"] != path]
        config.save(self.win.settings)
        self.reload()

    def on_drop(self, _t, value, _x, _y):
        self.zone.remove_css_class("hot")
        self.add_paths([f.get_path() for f in value.get_files() if f.get_path()])
        return True

    def add_files(self, *_):
        d = Gtk.FileDialog(title="Choose game files")

        def done(dlg, res):
            try:
                files = dlg.open_multiple_finish(res)
            except GLib.Error:
                return
            self.add_paths([files.get_item(i).get_path() for i in range(files.get_n_items())])
        d.open_multiple(self.win, None, done)

    def add_folder(self, *_):
        d = Gtk.FileDialog(title="Choose a game folder (a whole Switch folder works)")

        def done(dlg, res):
            try:
                f = dlg.select_folder_finish(res)
            except GLib.Error:
                return
            self.add_paths([f.get_path()])
        d.select_folder(self.win, None, done)

    def pick_out(self, *_):
        d = Gtk.FileDialog(title="Output folder (needs plenty of space; use a local disk)")

        def done(dlg, res):
            try:
                f = dlg.select_folder_finish(res)
            except GLib.Error:
                return
            self.set_out(f.get_path())
        d.select_folder(self.win, None, done)

    def set_out(self, p):
        self._set("nup_dir", p)
        self.nup.set_subtitle(p or "Beside each game's files")
        self.rescan()

    # ---- scanning ---------------------------------------------------------------------------------------------
    def rescan(self):
        """Look through the sources again (also after the source zip, output folder or version option changes)."""
        s = self.win.settings
        if self.cancel_scan:
            self.cancel_scan.set()
        ev = threading.Event()
        self.cancel_scan = ev
        self.gen += 1
        gen = self.gen
        self.catalog = SourceCatalog(s.source_root) if s.source_root else None
        self.probed = False
        sources = [i.path for i in s.game_inputs()]
        if not sources:
            self.show_results([], [])
            return
        self.spin.set_visible(True)
        self.spin.start()
        self.lib_head.set_visible(True)
        root = s.source_root
        importer = Toolchain.importer_path(root) if root else None
        cat, tc, keys = self.catalog, self.win.tc, (s.keys_path or None)
        cache = paths.data_dir() / "probe-cache.json"

        def note(text):
            ui(lambda: gen == self.gen and (self.scan_note.set_label(text), self.scan_note.set_visible(bool(text))))

        def work():
            exts = cat.exts if cat else (".nsp", ".xci", ".nsz", ".xcz")
            files = library.collect(sources, exts, ev)
            quick = library.evaluate(files, cat, s.nup_dir, s.any_version, False)
            ui(lambda: gen == self.gen and self.show_results(*quick, provisional=True))
            if keys and importer and not importer.is_file() and tc.cmake() and tc.compiler():
                note("Preparing the importer (once)…")
                tc.build_importer(root)
            ran = False
            if keys and importer and importer.is_file():
                note("Reading the files…")
                ran = library.probe_files(files, importer, keys, cache, ev,
                                          lambda d, t: note(f"Reading the files… {d}/{t}"))
            note("")
            return library.evaluate(files, cat, s.nup_dir, s.any_version, ran), ran

        def done(res):
            if gen != self.gen:
                return
            self.spin.stop()
            self.spin.set_visible(False)
            self.scan_note.set_visible(False)
            if isinstance(res, Exception):
                self.win.toast(f"Scan failed: {res}")
                return
            (games, un), ran = res
            self.probed = ran
            self.show_results(games, un)
        bg(work, done)

    def is_selected(self, g):
        if not g.buildable:
            return False
        return self.win.settings.selection.get(g.app, library.default_selected(g))

    def selected_games(self):
        return [g for g in self.entries if self.is_selected(g)]

    def skipped_games(self):
        return [(g, g.message) for g in self.entries if not g.buildable]

    def select_where(self, pred):
        for g in self.entries:
            self.win.settings.selection[g.app] = bool(g.buildable and pred(g))
        config.save(self.win.settings)
        for g in self.entries:
            c = self.checks.get(g.app)
            if c is not None:
                c.set_active(self.is_selected(g))
        self.update_counts()

    def show_results(self, games, unidentified, provisional=False):
        self.entries, self.unidentified = games, unidentified
        for r in self.rows:
            self.lib_group.remove(r)
        self.rows, self.checks = [], {}
        for r in self.unid_rows:
            self.unid_group.remove(r)
        self.unid_rows = []
        for g in games:
            row = Adw.ActionRow(title=GLib.markup_escape_text(g.name))
            sub = g.summary
            if g.status != library.READY and g.message:
                sub += "\n" + g.message
            elif g.note:
                sub += "\n" + g.note
            row.set_subtitle(GLib.markup_escape_text(sub))
            chk = Gtk.CheckButton(valign=Gtk.Align.CENTER)
            chk.set_active(self.is_selected(g))
            chk.set_sensitive(g.buildable)
            chk.connect("toggled", lambda c, a=g.app: self.on_toggle(a, c.get_active()))
            self.checks[g.app] = chk
            row.add_prefix(chk)
            row.set_activatable_widget(chk if g.buildable else None)
            if g.status in (library.UNSUPPORTED, library.PHONE, library.VERSION, library.NOBASE):
                warn = Gtk.Image.new_from_icon_name("dialog-warning-symbolic")
                warn.add_css_class("warn-icon")
                row.add_prefix(warn)
            text, cls = CHIP[g.status]
            chip = Gtk.Label(label=text, valign=Gtk.Align.CENTER)
            chip.add_css_class("chip")
            chip.add_css_class(cls)
            size = Gtk.Label(label=human_bytes(sum(f.size for f in g.files)), valign=Gtk.Align.CENTER)
            size.add_css_class("page-sub")
            row.add_suffix(size)
            row.add_suffix(chip)
            self.lib_group.add(row)
            self.rows.append(row)
        for f in unidentified:
            row = Adw.ActionRow(title=GLib.markup_escape_text(f.path.name), subtitle=GLib.markup_escape_text(str(f.path.parent)))
            row.set_subtitle_lines(1)
            self.unid_group.add(row)
            self.unid_rows.append(row)
        self.unid_group.set_description(
            "The importer couldn't read these (a different file type, damaged, or not matched by your keys). They are left out of the batch."
            if self.probed else
            "No [TitleID] in the name. Add your prod.keys and finish Setup: the app then reads every file itself, whatever it is called.")
        self.unid_group.set_visible(bool(unidentified))
        self.lib_head.set_visible(bool(games or unidentified))
        self.update_counts()

    def on_toggle(self, app, on):
        self.win.settings.selection[app] = on
        config.save(self.win.settings)
        self.update_counts()

    def update_counts(self):
        n, sel = len(self.entries), len(self.selected_games())
        self.lib_title.set_label(f"{n} game{'s' if n != 1 else ''} found · {sel} selected" if n else "Games found")
        bad = [g for g in self.entries if not g.buildable]
        if bad:
            parts = []
            for st, label in ((library.UNSUPPORTED, "not in this Peanuts version's profiles"), (library.PHONE, "can only be built on the phone"),
                              (library.VERSION, "have a version the profile doesn't list"), (library.NOBASE, "have no base game file")):
                c = sum(1 for g in bad if g.status == st)
                if c:
                    parts.append(f"{c} {label}")
            self.banner.set_title(f"{len(bad)} game{'s' if len(bad) != 1 else ''} can't be built and will be skipped: " + "; ".join(parts) + ".")
            self.banner.set_revealed(True)
        else:
            self.banner.set_revealed(False)
        bp = getattr(self.win, "build_page", None)
        if bp:
            bp.refresh_button()
        self.win.refresh_nav()
