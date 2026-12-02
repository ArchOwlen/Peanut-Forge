"""Fake adb, builder and push script for tests (no phone, no game files)."""
import json
import os
import stat
import textwrap
from pathlib import Path

FAKE_ADB = r'''#!/usr/bin/env python3
import json, os, sys, time
d = os.environ["FAKE_ADB_DIR"]
args = sys.argv[1:]
serial = None
if args[:1] == ["-s"]:
    serial, args = args[1], args[2:]
def state():
    try: return json.load(open(os.path.join(d, "state.json")))
    except Exception: return {"devices": [], "library": []}
def save(s): json.dump(s, open(os.path.join(d, "state.json"), "w"))
cmd = args[0] if args else ""
if cmd == "devices":
    print("List of devices attached")
    for x in state()["devices"]:
        print(f"{x}\tdevice product:x model:AYN_Thor device:y transport_id:1")
elif cmd == "pair":
    code = sys.stdin.readline().strip()
    if code == "123456":
        print("Successfully paired to %s [guid=adb-XYZ]" % args[1]); s = state(); s["paired"] = args[1]; save(s)
    else:
        print("Failed: Wrong password or connection was dropped."); sys.exit(1)
elif cmd == "connect":
    s = state()
    if args[1].startswith("192.168.1.50:"):
        if args[1] not in s["devices"]: s["devices"].append(args[1]); save(s)
        print("connected to " + args[1])
    else:
        print("failed to connect to " + args[1])
elif cmd == "disconnect":
    s = state(); s["devices"] = [x for x in s["devices"] if x != (args[1] if len(args) > 1 else None)]; save(s); print("disconnected")
elif cmd == "mdns":
    print("List of discovered mdns services")
    print("adb-ABC123\t_adb-tls-pairing._tcp.\t192.168.1.50:37123")
    print("adb-ABC123-xyz\t_adb-tls-connect._tcp.\t192.168.1.50:41235")
elif cmd == "start-server":
    pass
elif cmd == "shell":
    sh = args[1]
    s = state()
    if sh.startswith("cat "):
        p = sh[4:].strip().strip("'")
        f = os.path.join(d, "status.json")
        if p.endswith("ctl/status.json") and os.path.exists(f):
            print(open(f).read())
        else:
            print("cat: %s: No such file or directory" % p); sys.exit(1)
    elif sh.startswith("am start"):
        import shlex
        t = shlex.split(sh)
        kv = {t[i+1]: t[i+2] for i in range(len(t)) if t[i] == "-e" and i + 2 < len(t)}
        if "dev.nxnative.android.peanutsdev" in sh and "FAKE_DEV_MISSING" in os.environ:
            print("Error type 3\nError: Activity class {x} does not exist."); sys.exit(0)
        res = {"id": kv.get("id"), "cmd": kv.get("cmd"), "pending": False, "ok": True, "message": "done " + kv.get("cmd", ""), "data": {}}
        if kv.get("cmd") == "game" and kv.get("do") == "stop" and kv.get("confirm") != "true":
            res.update(ok=False, error="needs_confirm", message="confirm")
        out = {"schema": 1, "library": s.get("library", []), "last_result": res,
               "app": {"version": "0.1.8", "keys": True, "firmware": True}}
        if kv.get("cmd") == "scan":
            s["library"] = s.get("library_after_scan", s.get("library", []))
            save(s)
            out["library"] = s["library"]
        json.dump(out, open(os.path.join(d, "status.json"), "w"))
        print("Starting: Intent { cmp=... }")
    elif sh.startswith("getprop"):
        print("AYN Thor")
    elif sh.startswith("pm list packages"):
        print("package:dev.nxnative.android.peanuts")
    else:
        print("")
elif cmd == "push":
    print("[100%] pushed")
else:
    print("unknown " + cmd); sys.exit(1)
'''

FAKE_BUILDER = r'''#!/usr/bin/env python3
import sys, os, time
a = sys.argv[1:]
print("probing 1 file(s)", flush=True)
print("importing into /tmp/Game [0100AAAAAAAAA000][v0].nup", flush=True)
sys.stdout.write("\r  [   1.0s] nup/base                      64 / 128 MiB"); sys.stdout.flush()
sys.stdout.write("\r  [   2.0s] nup/base                     128 / 128 MiB\n"); sys.stdout.flush()
print("ok, 3 files verified", flush=True)
print("+ python /x/scripts/pack_android.py /tmp/Game.nup", flush=True)
print("  main: rewriting", flush=True)
print("  main: done", flush=True)
print("progress: 50/100", flush=True)
print("progress 10 100 shaders", flush=True)
print("progress 100 100 shaders", flush=True)
work = os.environ["FAKE_WORK"]
pack = os.path.join(work, "0100AAAAAAAAA000-work", "android-pack")
os.makedirs(pack, exist_ok=True)
open(os.path.join(pack, "pack.tsv"), "w").write("title_id\t0100AAAAAAAAA000\n")
if os.environ.get("FAKE_FAIL"):
    print("[RED] no profile for 0100AAAAAAAAA000"); sys.exit(1)
print("done: %s (12.0 MiB)" % pack, flush=True)
print()
nup = os.path.join(work, "Game [0100AAAAAAAAA000][v0].nup")
open(nup, "w").write("nup")
print("game:   " + nup)
print("pack:   " + pack)
print("time:   import 2.0s, pack 3.0s; total 5.0s")
'''

FAKE_PUSH = r'''#!/usr/bin/env python3
import sys
print("title 0100AAAAAAAAA000, device " + sys.argv[sys.argv.index("--serial")+1])
print("+ adb push")
print("[ 50%] pushing")
print("[100%] pushed")
print("pushed: /sdcard/Peanut Roms/Game/0100AAAAAAAAA000-work/android-pack")
'''


def make_exec(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


def fake_adb(dirpath: Path, state=None):
    dirpath.mkdir(parents=True, exist_ok=True)
    os.environ["FAKE_ADB_DIR"] = str(dirpath)
    (dirpath / "state.json").write_text(json.dumps(state or {"devices": [], "library": []}))
    return make_exec(dirpath / "adb", FAKE_ADB)


def fake_source(root: Path):
    make_exec(root / "peanuts/scripts/peanuts_build.py", FAKE_BUILDER)
    make_exec(root / "peanuts/scripts/push-pack.py", FAKE_PUSH)
    (root / "peanuts/VERSION").write_text("9.9.9\n")
    return root


FAKE_BATCH_BUILDER = r'''#!/usr/bin/env python3
import sys, os, re, time
a = [x for x in sys.argv[1:] if not x.startswith("--")]
names = [os.path.basename(x) for x in a if os.path.exists(x)]
tid = re.search(r"\[([0-9A-F]{16})\]", " ".join(names)).group(1)
app = "%016X" % (int(tid, 16) & ~0xFFF) if int(tid, 16) & 0xFFF == 0x800 else tid
upd = ""
if "--update" in sys.argv:
    upd = sys.argv[sys.argv.index("--update") + 1]
with open(os.environ["FAKE_CALLS"], "a") as f:
    f.write(app + " " + " ".join(names) + " |update=" + upd + "\n")
print("probing %d file(s)" % len(names), flush=True)
if "FAILME" in " ".join(names):
    print("[RED] no profile for " + app); sys.exit(1)
if "SLOW" in " ".join(names):
    time.sleep(60)
work = os.environ["FAKE_WORK"]
pack = os.path.join(work, app + "-work", "android-pack"); os.makedirs(pack, exist_ok=True)
open(os.path.join(pack, "pack.tsv"), "w").write("title_id\t" + app + "\n")
nup = os.path.join(work, "Game [" + app + "][v0].nup"); open(nup, "w").write("x")
print("done: %s (1.0 MiB)" % pack, flush=True)
print("game:   " + nup); print("pack:   " + pack); print("time:   total 1.0s")
'''

FAKE_IMPORTER = r'''#!/usr/bin/env python3
import sys, os, json
files = [a for a in sys.argv[1:] if a.endswith((".nsp", ".xci", ".nsz", ".xcz"))]
mp = json.load(open(os.environ["FAKE_PROBE"])) if os.environ.get("FAKE_PROBE") else {}
if os.environ.get("FAKE_PROBE_COUNT"):
    open(os.environ["FAKE_PROBE_COUNT"], "a").write("run %d\n" % len(files))
for f in files:
    ts = mp.get(os.path.basename(f), [["0100CCCCCCCCC000", "0100CCCCCCCCC000", "base", 0, "Probed Game"]])
    print("%s  (%d titles, 0.1s)" % (f, len(ts)))
    for t in ts:
        print('  title %s  app %s  kind %s  version %d  name "%s"  publisher "P"' % tuple(t))
'''


def profile_tree(root: Path, profiles: dict, tables: str = "", shader_maps: dict | None = None):
    """A source tree with dm/games/<id>/game.tsv profiles (id -> (name, [versions])) and builder tables."""
    for app, (name, versions) in profiles.items():
        d = root / "dm" / "games" / app
        d.mkdir(parents=True, exist_ok=True)
        rows = [f"title_id\t{app}", f"name\t{name}"] + [f"build\tv{v}\t1.{v}\tmain=abc" for v in versions]
        (d / "game.tsv").write_text("\n".join(rows) + "\n")
    for app, text in (shader_maps or {}).items():
        d = root / "dm" / "games" / app
        d.mkdir(parents=True, exist_ok=True)
        (d / "shader_map.tsv").write_text(text)
    script = root / "peanuts" / "scripts" / "peanuts_build.py"
    script.parent.mkdir(parents=True, exist_ok=True)
    if tables:
        script.write_text(tables)
    return root
