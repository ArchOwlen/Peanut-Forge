"""Screenshots of the batch flow using the REAL source's profiles (set PEANUTS_SRC) and a fake builder/phone.
xvfb-run -a python3 tests/shoot_batch.py outdir"""
import os, sys, subprocess, tempfile, shutil
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1])); sys.path.insert(0, str(Path(__file__).resolve().parent))
out = Path(sys.argv[1]); out.mkdir(exist_ok=True, parents=True)
tmp = Path(tempfile.mkdtemp())
os.environ.update(XDG_DATA_HOME=str(tmp/"d"), XDG_CONFIG_HOME=str(tmp/"c"), GSK_RENDERER="cairo", GDK_BACKEND="x11",
                  FAKE_WORK=str(tmp/"work"), FAKE_CALLS=str(tmp/"calls.txt"))
import fakes
from peanut_forge import config, catalog
REAL = Path(os.environ.get("PEANUTS_SRC", "/tmp/src-real/peanuts-native-0.1.8-1"))
rc = catalog.SourceCatalog(REAL)
src = tmp/"peanuts"; (src/"peanuts/scripts").mkdir(parents=True); (src/"dm").symlink_to(REAL/"dm")
(src/"peanuts/VERSION").write_text("0.1.8\n")
tables = "".join(f"{k} = {rc.tables[k]!r}\n" for k in ("GAME_EXTS","PC_DECODE","PC_REFUSE","STEP_MARKERS"))
fakes.make_exec(src/"peanuts/scripts/peanuts_build.py", fakes.FAKE_BATCH_BUILDER + "\n" + tables)
fakes.make_exec(src/"peanuts/scripts/push-pack.py", fakes.FAKE_PUSH)
fa = fakes.fake_adb(tmp/"fa", {"devices": ["192.168.1.50:41235"], "library": []})
lib = tmp/"Switch"
def f(rel, n=40_000_000): p = lib/rel; p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(b"x"*1000); return p
f("Super Mario Odyssey [0100000000010000][v0].nsp"); f("Updates/Super Mario Odyssey [0100000000010800][v393216].nsp")
f("Hollow Knight Silksong FAILME [010013C00E930000][v0].nsp"); f("Hollow Knight Silksong Update [010013C00E930800][v655360].nsp")
f("Metroid Prime Remastered [010012101468C000][v0].nsp")
f("Fire Emblem Three Houses [010055D009F78000][v0].xci"); f("New Pokemon Snap [0100F4300BF2C000][v0].nsp")
f("Some Homebrew Thing [0100DEADBEEF0000][v0].nsp"); f("Pokemon Brilliant Diamond [0100000011D90000][v0].nsp")
f("Pokemon Brilliant Diamond Update [0100000011D90800][v393216].nsp")
f("Digimon Cyber Sleuth DLC only [010014E00DB57001][v0].nsp")
outd = tmp/"out"; (outd/"0100000011D90000-work/android-pack").mkdir(parents=True)
(outd/"0100000011D90000-work/android-pack/pack.tsv").write_text("title_id\t0100000011D90000\n"); (outd/"Pokemon Brilliant Diamond [0100000011D90000][v393216].nup").write_text("x")
s = config.Settings(); s.source_root=str(src); s.adb_override=str(fa); s.device_serial="192.168.1.50:41235"; s.nup_dir=str(outd); s.push_after_build=False
s.inputs=[{"path":str(lib),"role":"auto"}]; config.save(s)
from gi.repository import GLib
from peanut_forge.app import App
app = App()
def shot(n): subprocess.run(["import","-window","root",str(out/f"{n}.png")], check=False)
def seq():
    w = app.win
    w.tc.packer_python = lambda: sys.executable
    kp = tmp/"k"; kp.write_text("x"); w.settings.keys_path = str(kp)
    def step1():
        w.nav.select_row(w.nav.get_row_at_index(1))
        GLib.timeout_add(1500, lambda: (shot("batch-game"), step2(), False)[2]); return False
    def step2():
        w.nav.select_row(w.nav.get_row_at_index(2)); w.build_page.on_go()
        GLib.timeout_add(7000, lambda: (shot("batch-done"), app.quit(), False)[2])
    GLib.timeout_add(2500, step1); return False
app.connect("activate", lambda a: GLib.idle_add(seq)); app.run([])
