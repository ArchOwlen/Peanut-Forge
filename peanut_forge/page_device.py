"""Device: wireless debugging (pair, connect), push settings and Peanut's ADB control."""
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

from . import adb as adbmod
from . import config
from .page_setup import page_header, scrolled_page
from .ui import bg, ui


class DevicePage(Gtk.Box):
    def __init__(self, win):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.win = win
        s = win.settings
        self.devices = []
        self.lib_rows = []
        self.found_rows = []

        # --- phone ---------------------------------------------------------------------------------------------
        self.phone = Adw.PreferencesGroup(title="Phone")
        self.model = Gtk.StringList()
        self.combo = Adw.ComboRow(title="Connected device", subtitle="None connected yet", model=self.model)
        self._combo_handler = self.combo.connect("notify::selected", self.on_pick)
        rf = Gtk.Button(icon_name="view-refresh-symbolic", valign=Gtk.Align.CENTER, tooltip_text="Refresh")
        rf.add_css_class("flat")
        rf.connect("clicked", lambda *_: self.refresh_status_async())
        self.combo.add_suffix(rf)
        self.phone.add(self.combo)

        self.pair_group = Adw.PreferencesGroup(
            title="Wireless debugging",
            description="On the phone: Settings > Developer options > Wireless debugging. Pair once with a code, then connect.")
        self.pair_addr = Adw.EntryRow(title="Pairing address (host:port)")
        self.pair_code = Adw.EntryRow(title="Pairing code (6 digits)")
        self.pair_code.set_input_purpose(Gtk.InputPurpose.DIGITS)
        pb = Gtk.Button(label="Pair", valign=Gtk.Align.CENTER)
        pb.connect("clicked", self.do_pair)
        self.pair_code.add_suffix(pb)
        self.conn_addr = Adw.EntryRow(title="Connect address (host:port)")
        cb = Gtk.Button(label="Connect", valign=Gtk.Align.CENTER)
        cb.add_css_class("suggested-action")
        cb.connect("clicked", self.do_connect)
        self.conn_addr.add_suffix(cb)
        self.find_row = Adw.ActionRow(title="Find phones on this network", subtitle="Uses adb's mDNS discovery")
        fb = Gtk.Button(label="Search", valign=Gtk.Align.CENTER)
        fb.connect("clicked", self.do_find)
        self.find_row.add_suffix(fb)
        for r in (self.pair_addr, self.pair_code, self.conn_addr, self.find_row):
            self.pair_group.add(r)
        self.result = Gtk.Label(xalign=0, wrap=True, visible=False)
        self.result.add_css_class("verdict")

        # --- sending --------------------------------------------------------------------------------------------
        self.send = Adw.PreferencesGroup(title="Sending")
        self.push_sw = Adw.SwitchRow(title="Push after a successful build", subtitle="Copies the pack and the game to the phone.")
        self.push_sw.set_active(s.push_after_build)
        self.push_sw.connect("notify::active", lambda r, _p: self._set("push_after_build", r.get_active()))
        self.dest = Adw.EntryRow(title="Folder on the phone (empty: Peanut Roms, one folder per game)")
        self.dest.set_text(s.device_dest)
        self.dest.connect("changed", lambda e: self._set("device_dest", e.get_text().strip()))
        self.pkg_model = Gtk.StringList.new(config.KNOWN_PACKAGES)
        self.pkg = Adw.ComboRow(title="Peanuts app on the phone", subtitle="Release or dev build", model=self.pkg_model)
        if s.peanut_package in config.KNOWN_PACKAGES:
            self.pkg.set_selected(config.KNOWN_PACKAGES.index(s.peanut_package))
        self.pkg.connect("notify::selected", self.on_pkg)
        self.rescan_sw = Adw.SwitchRow(title="Rescan the library after pushing", subtitle="Uses Peanut's ADB control.")
        self.rescan_sw.set_active(s.rescan_after_push)
        self.rescan_sw.connect("notify::active", lambda r, _p: self._set("rescan_after_push", r.get_active()))
        for r in (self.push_sw, self.dest, self.pkg, self.rescan_sw):
            self.send.add(r)

        # --- peanut control ---------------------------------------------------------------------------------------
        self.ctl = Adw.PreferencesGroup(title="Peanuts on the phone", description="Live state from Peanut's ADB control.")
        self.app_row = Adw.ActionRow(title="App", subtitle="Select a connected device")
        self.ctl.add(self.app_row)
        bar = Gtk.Box(spacing=8, margin_top=8)
        self.btn_scan = Gtk.Button(label="Rescan library")
        self.btn_scan.connect("clicked", lambda *_: self.ctl_do("scan"))
        self.btn_stop = Gtk.Button(label="Stop running game")
        self.btn_stop.add_css_class("destructive-action")
        self.btn_stop.connect("clicked", lambda *_: self.ctl_do("stop"))
        bar.append(self.btn_scan)
        bar.append(self.btn_stop)
        self.lib_group = Adw.PreferencesGroup(title="Library on the phone")

        sw, _ = scrolled_page(page_header("Device", "Connect over Wi-Fi, send builds, and steer Peanuts from here."),
                              self.phone, self.pair_group, self.result, self.send, self.ctl, bar, self.lib_group)
        self.append(sw)
        self.refresh_status_async()

    def _set(self, k, v):
        setattr(self.win.settings, k, v)
        config.save(self.win.settings)
        self.win.refresh_nav()

    def adb(self):
        return adbmod.Adb(self.win.tc.adb(), self.win.tc.process_env())

    def ctl_client(self):
        s = self.win.settings
        return adbmod.PeanutCtl(self.adb(), s.device_serial, s.peanut_package)

    def say(self, text, kind="info"):
        for c in ("good", "bad", "info"):
            self.result.remove_css_class(c)
        self.result.add_css_class(kind)
        self.result.set_label(text)
        self.result.set_visible(True)

    # ---- devices --------------------------------------------------------------------------------------------
    def refresh_status_async(self):
        if not self.win.tc.adb():
            self.combo.set_subtitle("adb is not installed: use the Setup page")
            return

        def work():
            a = self.adb()
            devs = a.devices()
            status = None
            s = self.win.settings
            if s.device_serial and any(d.serial == s.device_serial and d.usable for d in devs):
                status = self.ctl_client().status()
            return devs, status

        def done(res):
            if isinstance(res, Exception):
                return
            self.show_devices(*res)
        bg(work, done)

    def show_devices(self, devs, status):
        self.devices = [d for d in devs if d.usable]
        self.combo.handler_block(self._combo_handler)
        self.model.splice(0, self.model.get_n_items(), [f"{d.title}  ({d.serial})" for d in self.devices])
        s = self.win.settings
        sel = next((i for i, d in enumerate(self.devices) if d.serial == s.device_serial), 0 if self.devices else -1)
        if sel >= 0:
            self.combo.set_selected(sel)
            if s.device_serial != self.devices[sel].serial:
                s.device_serial = self.devices[sel].serial
                config.save(s)
        self.combo.handler_unblock(self._combo_handler)
        self.combo.set_subtitle(f"{len(self.devices)} connected" if self.devices else
                                (f"{s.device_serial} is offline" if s.device_serial else "None connected yet"))
        self.render_ctl(status)
        self.win.refresh_nav()

    def on_pick(self, *_):
        i = self.combo.get_selected()
        if 0 <= i < len(self.devices):
            self._set("device_serial", self.devices[i].serial)
            self.refresh_status_async()

    def on_pkg(self, *_):
        i = self.pkg.get_selected()
        if 0 <= i < len(config.KNOWN_PACKAGES):
            self._set("peanut_package", config.KNOWN_PACKAGES[i])
            self.refresh_status_async()

    def do_pair(self, *_):
        addr, code = self.pair_addr.get_text(), self.pair_code.get_text()
        self.say("Pairing…")

        def done(res):
            if isinstance(res, Exception):
                return self.say(str(res), "bad")
            ok, msg = res
            self.say(msg, "good" if ok else "bad")
            if ok:
                self.pair_code.set_text("")
        bg(lambda: self.adb().pair(addr, code), done)

    def do_connect(self, *_):
        addr = self.conn_addr.get_text().strip()
        self.say("Connecting…")
        s = self.win.settings

        def done(res):
            if isinstance(res, Exception):
                return self.say(str(res), "bad")
            ok, msg = res
            self.say(msg, "good" if ok else "bad")
            if ok:
                s.device_serial = addr
                config.save(s)
                self.refresh_status_async()
        bg(lambda: self.adb().connect(addr), done)

    def do_find(self, *_):
        self.say("Searching…")

        def done(res):
            for r in self.found_rows:
                self.pair_group.remove(r)
            self.found_rows = []
            if isinstance(res, Exception) or not res:
                return self.say("No phones found. Open Wireless debugging on the phone and keep the screen on, or type the addresses by hand.", "bad")
            self.say(f"Found {len(res)} service(s). Pick one to fill in its address.", "info")
            for svc in res:
                row = Adw.ActionRow(title=svc.name, subtitle=f"{'Pairing' if svc.kind == 'pair' else 'Connect'} · {svc.hostport}")
                b = Gtk.Button(label="Use", valign=Gtk.Align.CENTER)
                b.connect("clicked", lambda _b, sv=svc: (self.pair_addr if sv.kind == "pair" else self.conn_addr).set_text(sv.hostport))
                row.add_suffix(b)
                self.pair_group.add(row)
                self.found_rows.append(row)
        bg(lambda: self.adb().mdns(), done)

    # ---- peanut control ---------------------------------------------------------------------------------------
    def render_ctl(self, st):
        for r in self.lib_rows:
            self.lib_group.remove(r)
        self.lib_rows = []
        s = self.win.settings
        have_dev = bool(s.device_serial)
        for b in (self.btn_scan, self.btn_stop):
            b.set_sensitive(have_dev)
        if not st:
            self.app_row.set_subtitle("No answer from Peanuts: is the app installed and the device connected?" if have_dev
                                      else "Select a connected device")
            return
        app = st.get("app") or {}
        game = st.get("game") or {}
        bits = [f"version {app.get('version', '?')}",
                "keys ✓" if app.get("keys") else "no keys",
                "firmware ✓" if app.get("firmware") else "no firmware"]
        if game.get("running"):
            bits.append(f"playing {game.get('name') or game.get('title_id')}")
        b = st.get("build") or {}
        if b.get("running"):
            bits.append(f"building {b.get('name') or b.get('title_id')} {b.get('percent', '')}%")
        self.app_row.set_subtitle(" · ".join(bits))
        lib = st.get("library") or []
        if not lib:
            row = Adw.ActionRow(title="No games in the phone's library yet")
            self.lib_group.add(row)
            self.lib_rows.append(row)
        for g in lib:
            row = Adw.ActionRow(title=GLib.markup_escape_text(g.get("name") or g.get("title_id", "?")),
                                subtitle=f"{g.get('title_id', '')} · {g.get('state', '?')}")
            tid = g.get("title_id", "")
            op = Gtk.Button(label="Open page", valign=Gtk.Align.CENTER)
            op.connect("clicked", lambda _b, t=tid: self.ctl_do("nav", t))
            row.add_suffix(op)
            if g.get("state") == "ready":
                pl = Gtk.Button(label="Play", valign=Gtk.Align.CENTER)
                pl.add_css_class("suggested-action")
                pl.connect("clicked", lambda _b, t=tid: self.ctl_do("play", t))
                row.add_suffix(pl)
            elif g.get("state") == "build":
                bb = Gtk.Button(label="Build on phone", valign=Gtk.Align.CENTER)
                bb.connect("clicked", lambda _b, t=tid: self.ctl_do("build", t))
                row.add_suffix(bb)
            self.lib_group.add(row)
            self.lib_rows.append(row)

    def ctl_do(self, what, tid=""):
        def work():
            c = self.ctl_client()
            return {"scan": c.scan, "stop": c.stop_game, "nav": lambda: c.nav_game(tid), "play": lambda: c.play(tid),
                    "build": lambda: c.build_on_device(tid)}[what]()

        def done(res):
            if isinstance(res, Exception):
                return self.say(str(res), "bad")
            self.say(res.summary, "good" if res.ok else "bad")
            self.refresh_status_async()
        bg(work, done)
