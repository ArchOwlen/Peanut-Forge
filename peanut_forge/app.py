import sys
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, Gtk  # noqa: E402

from . import APP_ID, APP_NAME, __version__
from .window import Window


class App(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
        self.win = None

    def do_startup(self):
        Adw.Application.do_startup(self)
        Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.FORCE_DARK)
        css = Gtk.CssProvider()
        css.load_from_path(str(Path(__file__).with_name("style.css")))
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        about = Gio.SimpleAction.new("about", None)
        about.connect("activate", self.show_about)
        self.add_action(about)

    def do_activate(self):
        if not self.win:
            self.win = Window(self)
        self.win.present()

    def show_about(self, *_):
        a = Adw.AboutDialog(application_name=APP_NAME, application_icon=APP_ID, version=__version__,
                            comments="Build Peanuts Native games on Linux and push them to your handheld.",
                            license_type=Gtk.License.MIT_X11)
        a.present(self.win)


def main(argv):
    return App().run(argv)
