"""Open the window under Xvfb, visit every page, save screenshots. Usage: xvfb-run -a python3 tests/shoot.py outdir"""
import os, sys, subprocess, tempfile, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1])); sys.path.insert(0, str(Path(__file__).resolve().parent))
out = Path(sys.argv[1]); out.mkdir(exist_ok=True, parents=True)
tmp = Path(tempfile.mkdtemp())
os.environ.update(XDG_DATA_HOME=str(tmp/"d"), XDG_CONFIG_HOME=str(tmp/"c"), GSK_RENDERER="cairo", GDK_BACKEND="x11")
import fakes
from peanut_forge import config
fa = fakes.fake_adb(tmp/"fa", {"devices": ["192.168.1.50:41235"], "library": [
    {"title_id":"0100AAAAAAAAA000","name":"Fake Adventure","state":"ready"},{"title_id":"0100BBBBBBBBB000","name":"Another Game","state":"build"}]})
(tmp/"fa"/"status.json").write_text('{"app":{"version":"0.1.8","keys":true,"firmware":true},"library":[{"title_id":"0100AAAAAAAAA000","name":"Fake Adventure","state":"ready"},{"title_id":"0100BBBBBBBBB000","name":"Another Game","state":"build"}],"last_result":{}}')
src = fakes.fake_source(tmp/"peanuts")
s = config.Settings(); s.source_root=str(src); s.adb_override=str(fa); s.device_serial="192.168.1.50:41235"
g = tmp/"Fake Adventure [0100AAAAAAAAA000][v0].nsp"; g.write_bytes(b"x"*3000000)
u = tmp/"Fake Adventure [0100AAAAAAAAA800][v65536].nsp"; u.write_bytes(b"x"*500000)
s.inputs=[{"path":str(g),"role":"base"},{"path":str(u),"role":"update"}]
config.save(s)
from gi.repository import GLib
from peanut_forge.app import App
app = App()
def shot(name):
    subprocess.run(["import","-window","root",str(out/f"{name}.png")], check=False)
def seq():
    w = app.win
    if len(sys.argv) > 2:
        w.tc.packer_python = lambda: sys.executable
        kp = tmp/"k"; kp.write_text("x"); w.settings.keys_path = str(kp)
        os.environ["FAKE_WORK"] = str(tmp/"work")
    steps = [("setup",0),("game",1),("build",2),("device",3)]
    state = {"i":0}
    def nxt():
        i = state["i"]
        if i >= len(steps):
            if len(sys.argv) > 2:
                w.nav.select_row(w.nav.get_row_at_index(2))
                w.build_page.on_go()
                GLib.timeout_add(4500, lambda: (shot("build-run"), app.quit(), False)[2])
            else:
                app.quit()
            return False
        name, idx = steps[i]
        w.nav.select_row(w.nav.get_row_at_index(idx))
        GLib.timeout_add(900, lambda: (shot(name), state.__setitem__("i", i+1), nxt(), False)[3])
        return False
    GLib.timeout_add(1500, nxt)
    return False
app.connect("activate", lambda a: GLib.idle_add(seq))
app.run([])
