"""Small GTK helpers shared by the pages."""
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402


def bg(fn, done=None):
    """Run fn() on a thread; call done(result_or_exception) on the main loop."""
    def work():
        try:
            res = fn()
        except Exception as e:  # noqa: BLE001
            res = e
        if done:
            GLib.idle_add(lambda: (done(res), False)[1])
    threading.Thread(target=work, daemon=True).start()


def ui(fn, *a):
    """Marshal a call onto the main loop from any thread."""
    GLib.idle_add(lambda: (fn(*a), False)[1])


class LogView(Gtk.ScrolledWindow):
    """Monospace, append-only log with a line cap and sticky scroll."""
    MAX_LINES = 4000

    def __init__(self, min_height=220):
        super().__init__()
        self.set_min_content_height(min_height)
        self.add_css_class("logview")
        self.tv = Gtk.TextView(editable=False, cursor_visible=False, monospace=True, wrap_mode=Gtk.WrapMode.WORD_CHAR,
                               left_margin=12, right_margin=12, top_margin=10, bottom_margin=10)
        self.buf = self.tv.get_buffer()
        self.buf.create_tag("red", foreground="#f0707a")
        self.buf.create_tag("dim", foreground="#8b96b3")
        self.buf.create_tag("ok", foreground="#5ccfa8")
        self.set_child(self.tv)
        self._lines = 0

    def append(self, line):
        tag = "red" if line.startswith("[RED]") else "dim" if line.startswith(("+ ", "[dry run]")) else \
            "ok" if line.startswith(("done:", "pushed", "ok,")) else None
        end = self.buf.get_end_iter()
        if tag:
            self.buf.insert_with_tags_by_name(end, line + "\n", tag)
        else:
            self.buf.insert(end, line + "\n")
        self._lines += 1
        if self._lines > self.MAX_LINES:
            s, e = self.buf.get_start_iter(), self.buf.get_iter_at_line(self._lines - self.MAX_LINES)
            self.buf.delete(s, e)
            self._lines = self.MAX_LINES
        adj = self.get_vadjustment()
        if adj.get_value() + adj.get_page_size() >= adj.get_upper() - 80:
            GLib.idle_add(lambda: (adj.set_value(adj.get_upper()), False)[1])

    def clear(self):
        self.buf.set_text("")
        self._lines = 0

    def text(self):
        return self.buf.get_text(self.buf.get_start_iter(), self.buf.get_end_iter(), False)


def status_icon(ok, working=False):
    if working:
        sp = Adw.Spinner() if hasattr(Adw, "Spinner") else Gtk.Spinner(spinning=True)
        return sp
    img = Gtk.Image.new_from_icon_name("emblem-ok-symbolic" if ok else "dialog-warning-symbolic")
    img.add_css_class("ok-icon" if ok else "warn-icon")
    return img


def human_bytes(n):
    n = float(n)
    for u in ("B", "KiB", "MiB", "GiB", "TiB"):
        if n < 1024 or u == "TiB":
            return f"{n:.0f} {u}" if u == "B" else f"{n:.1f} {u}"
        n /= 1024
