import json
import os
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from peanut_forge import sources, inputs, adb as adbmod, builder, config
from peanut_forge.runner import Job
from peanut_forge.pipeline import Pipeline
from peanut_forge.toolchain import Toolchain
import fakes

REAL_ZIP = os.environ.get("PEANUTS_ZIP", "/mnt/user-data/uploads/peanuts-native-0_1_8-1.zip")
NEW_ZIP = "/mnt/user-data/uploads/peanuts-native-0_1_10-1.zip"


class T(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        os.environ["XDG_DATA_HOME"] = str(self.tmp / "data")
        os.environ["XDG_CONFIG_HOME"] = str(self.tmp / "cfg")


class SourceTests(T):
    @unittest.skipUnless(os.path.exists(REAL_ZIP), "real source zip not present")
    def test_real_zip_imports(self):
        seen = []
        root = sources.import_zip(REAL_ZIP, self.tmp / "src", lambda d, t: seen.append((d, t)))
        self.assertTrue((root / "peanuts/scripts/peanuts_build.py").is_file())
        self.assertEqual(sources.read_version(root), "0.1.8")
        self.assertIn("Builder guide", sources.docs(root))
        self.assertTrue(seen and seen[-1][0] == seen[-1][1])
        mode = (root / "peanuts/scripts/peanuts_build.py").stat().st_mode
        self.assertTrue(mode & 0o111, "executable bit kept")
        # re-import replaces cleanly
        sources.import_zip(REAL_ZIP, self.tmp / "src")

    @unittest.skipUnless(os.path.exists(NEW_ZIP), "0.1.10 zip not present")
    def test_0_1_10_zip_imports(self):
        warns = []
        root = sources.import_zip(NEW_ZIP, self.tmp / "src", warnings=warns)
        self.assertEqual(sources.read_version(root), "0.1.10")
        self.assertTrue((root / "CLAUDE.md").is_symlink())
        self.assertEqual(warns, [])

    def test_zip_slip_refused(self):
        z = self.tmp / "evil.zip"
        with zipfile.ZipFile(z, "w") as zf:
            zf.writestr("../escape.txt", "x")
        with self.assertRaises(sources.SourceError):
            sources.import_zip(z, self.tmp / "src")
        self.assertFalse((self.tmp / "escape.txt").exists())
        self.assertEqual(list((self.tmp / "src").glob("*.importing")), [])

    def _zip_with_link(self, name, target):
        z = self.tmp / "links.zip"
        with zipfile.ZipFile(z, "w") as zf:
            zf.writestr("proj/peanuts/scripts/peanuts_build.py", "x")
            zf.writestr("proj/peanuts/docs/AGENTS.md", "agents")
            info = zipfile.ZipInfo(name)
            info.create_system = 3
            info.external_attr = (0o120777 << 16)
            zf.writestr(info, target)
        return z

    def test_safe_relative_symlinks_are_kept(self):
        for name, target in (("proj/CLAUDE.md", "peanuts/docs/AGENTS.md"), ("proj/peanuts/docs/CLAUDE.md", "AGENTS.md")):
            warns = []
            root = sources.import_zip(self._zip_with_link(name, target), self.tmp / "src", warnings=warns)
            link = root / name.split("/", 1)[1]
            self.assertTrue(link.is_symlink(), name)
            self.assertEqual(link.read_text(), "agents")
            self.assertEqual(warns, [])

    def test_unsafe_symlinks_are_skipped_not_fatal(self):
        for target in ("/etc/passwd", "../../outside.txt", "../../../../etc/passwd"):
            warns = []
            root = sources.import_zip(self._zip_with_link("proj/evil.md", target), self.tmp / "src", warnings=warns)
            self.assertFalse((root / "evil.md").exists() or (root / "evil.md").is_symlink(), target)
            self.assertEqual(len(warns), 1, target)

    def test_not_a_peanuts_zip(self):
        z = self.tmp / "other.zip"
        with zipfile.ZipFile(z, "w") as zf:
            zf.writestr("hello/readme.txt", "x")
        with self.assertRaises(sources.SourceError):
            sources.import_zip(z, self.tmp / "src")

    def test_not_a_zip(self):
        f = self.tmp / "x.zip"
        f.write_text("no")
        with self.assertRaises(sources.SourceError):
            sources.import_zip(f, self.tmp / "src")


class InputTests(T):
    def test_roles(self):
        g = inputs.guess_role
        self.assertEqual(g("Game [0100F2C0115B6000][v0].nsp"), "base")
        self.assertEqual(g("Game [0100F2C0115B6800][v458752].nsp"), "update")
        self.assertEqual(g("Game DLC [0100F2C0115B7001].nsp"), "dlc")
        self.assertEqual(g("Game [0100F2C0115B7000].nsp"), "dlc")
        self.assertEqual(g("Some Game.nsp"), "base")

    def test_keys_roundtrip_private(self):
        k = self.tmp / "prod.keys"
        k.write_text("master_key_00 = 0123456789abcdef0123456789abcdef\nheader_key = " + "ab" * 32 + "\n")
        dest = inputs.store_keys(k)
        self.assertEqual(oct(dest.stat().st_mode & 0o777), "0o600")
        bad = self.tmp / "bad.txt"
        bad.write_text("hello world\n")
        with self.assertRaises(ValueError):
            inputs.store_keys(bad)

    def test_kind(self):
        d = self.tmp / "dump" / "base" / "exefs"
        d.mkdir(parents=True)
        self.assertEqual(inputs.kind_of(self.tmp / "dump"), "dump")
        f = self.tmp / "a.nsz"
        f.write_text("x")
        self.assertEqual(inputs.kind_of(f), "file")
        self.assertEqual(inputs.human_size(1536), "1.5 KiB")


class BuilderTests(T):
    def test_command(self):
        r = builder.BuildRequest(python="py", source_root="/s", inputs=["/g/a.nsp", "/g/b.nsp"], keys="/k", update="458752",
                                 force_nup=True, pack_jobs=4, shader_jobs=6, extra_pack_args="--shader-cache '/a b'")
        c = r.command()
        self.assertEqual(c[:3], ["py", "/s/peanuts/scripts/peanuts_build.py", "/g/a.nsp"])
        self.assertIn("--force-nup", c)
        self.assertEqual(c[c.index("--"):], ["--", "-j", "4", "-J", "6", "--shader-cache", "/a b"])
        self.assertNotIn("--push", c)

    def test_state_machine(self):
        st = builder.BuildState()
        for l in ["probing 1 file(s)", "importing into x.nup", "  [   1.0s] nup/base   64 / 128 MiB",
                  "  [   2.0s] nup/base   128 / 128 MiB", "ok, 3 files verified",
                  "+ python /x/scripts/pack_android.py x.nup", "  main: rewriting", "  main: done",
                  "progress: 50/100", "progress 100 100 shaders",
                  "done: /w/0100AAAAAAAAA000-work/android-pack (12.0 MiB)", "game:   /g/x.nup",
                  "time:   import 2.0s; total 5.0s"]:
            st.feed(l)
        self.assertTrue(st.finished["import"] and st.finished["pack"])
        self.assertEqual(st.pack_dir, "/w/0100AAAAAAAAA000-work/android-pack")
        self.assertEqual(st.game, "/g/x.nup")
        self.assertIn("total", st.timing)

    def test_pack_progress_monotonic(self):
        st = builder.BuildState()
        st.feed("+ python /x/scripts/pack_android.py x.nup")
        last = 0
        for l in ["progress: 10/100", "progress: 90/100", "progress 5 100 x", "progress 100 100 x"]:
            st.feed(l)
            self.assertGreaterEqual(st.frac["pack"], last)
            last = st.frac["pack"]

    def test_problems(self):
        r = builder.BuildRequest(python="", source_root="/nope", inputs=["/g/a.nsp"], keys="")
        self.assertGreaterEqual(len(r.problems()), 3)


class AdbTests(T):
    def setUp(self):
        super().setUp()
        self.fa = fakes.fake_adb(self.tmp / "fa", {"devices": [], "library": [], "library_after_scan": [
            {"title_id": "0100AAAAAAAAA000", "name": "Game", "state": "ready"}]})
        self.adb = adbmod.Adb(self.fa)

    def test_parse(self):
        self.assertEqual(adbmod.parse_devices("List of devices attached\nabc\tdevice usb:1 model:Pixel_7 transport_id:2\n\n")[0].model, "Pixel_7")
        m = adbmod.parse_mdns("List\nadb-1\t_adb-tls-pairing._tcp.\t10.0.0.2:3000\nadb-1\t_adb-tls-connect._tcp.\t10.0.0.2:4000\n")
        self.assertEqual([x.kind for x in m], ["pair", "connect"])

    def test_pair_connect_flow(self):
        ok, _ = self.adb.pair("192.168.1.50:37123", "000000")
        self.assertFalse(ok)
        ok, msg = self.adb.pair("192.168.1.50:37123", "123456")
        self.assertTrue(ok, msg)
        self.assertFalse(self.adb.pair("garbage", "123456")[0])
        self.assertFalse(self.adb.pair("1.2.3.4:5", "12")[0])
        ok, _ = self.adb.connect("192.168.1.50:41235")
        self.assertTrue(ok)
        self.assertFalse(self.adb.connect("192.168.1.99:1234")[0])
        devs = self.adb.devices()
        self.assertEqual(devs[0].serial, "192.168.1.50:41235")
        self.assertTrue(devs[0].wireless and devs[0].usable)
        self.assertEqual(len(self.adb.mdns()), 2)

    def test_ctl_roundtrip(self):
        ctl = adbmod.PeanutCtl(self.adb, "S", "dev.nxnative.android.peanuts")
        r = ctl.scan()
        self.assertTrue(r.ok, r.summary)
        self.assertEqual(r.message, "done scan")
        self.assertIsNone(ctl.send("nav", {"to": "home"}, wait=False).ok)
        r = ctl.stop_game()
        self.assertTrue(r.ok)
        st = ctl.status()
        self.assertEqual(adbmod.library_row(st, "0100aaaaaaaaa000")["state"], "ready")

    def test_ctl_missing_app(self):
        os.environ["FAKE_DEV_MISSING"] = "1"
        try:
            r = adbmod.PeanutCtl(self.adb, "S", "dev.nxnative.android.peanutsdev").scan()
        finally:
            del os.environ["FAKE_DEV_MISSING"]
        self.assertFalse(r.ok)
        self.assertIn("not installed", r.summary)

    def test_ctl_args_quoting(self):
        ctl = adbmod.PeanutCtl(self.adb, "S", "p")
        parts = ctl.build_args("companion", {"do": "install", "path": "/sdcard/My Files/x.zip", "confirm": True, "none": None}, "T")
        self.assertIn("/sdcard/My Files/x.zip", parts)
        self.assertEqual(parts[parts.index("confirm") + 1], "true")
        self.assertNotIn("none", parts)


class RunnerTests(T):
    def test_lines_and_cr_split(self):
        got = []
        j = Job([sys.executable, "-c", "import sys;sys.stdout.write('a\\rb\\rc\\nd\\n')"], on_line=got.append).start()
        j.join(10)
        self.assertEqual(got, ["a", "b", "c", "d"])

    def test_cancel_kills_group(self):
        j = Job([sys.executable, "-c", "import time;print('x',flush=True);time.sleep(60)"], on_line=lambda l: None).start()
        time.sleep(0.5)
        j.cancel(grace=1)
        self.assertIsNotNone(j.join(10))
        self.assertTrue(j.cancelled)

    def test_missing_program(self):
        got = []
        j = Job(["/no/such/program"], on_line=got.append).start()
        self.assertEqual(j.join(5), 127)
        self.assertTrue(got[0].startswith("[RED]"))


class PipelineTests(T):
    def make(self, fail=False, device=True):
        os.environ["FAKE_WORK"] = str(self.tmp / "work")
        if fail:
            os.environ["FAKE_FAIL"] = "1"
        else:
            os.environ.pop("FAKE_FAIL", None)
        self.src = fakes.fake_source(self.tmp / "peanuts")
        fa = fakes.fake_adb(self.tmp / "fa", {"devices": ["192.168.1.50:41235"], "library": [], "library_after_scan": [
            {"title_id": "0100AAAAAAAAA000", "name": "Game", "state": "ready"}]})
        s = config.Settings()
        s.source_root = str(self.src)
        s.keys_path = str(self.tmp / "keys")
        s.inputs = [{"path": str(self.tmp / "Game.nsp"), "role": "base"}]
        (self.tmp / "Game.nsp").write_text("x")
        s.device_serial = "192.168.1.50:41235" if device else ""
        s.adb_override = str(fa)
        s.python_override = sys.executable
        tc = Toolchain(s)
        tc.packer_python = lambda: sys.executable
        self.lines, self.done = [], threading.Event()
        self.result = {}

        def fin(ok, note):
            self.result.update(ok=ok, note=note)
            self.done.set()
        p = Pipeline(s, tc, self.lines.append, lambda st: None, fin)
        return p

    def test_full_pipeline_with_push_and_rescan(self):
        p = self.make()
        self.assertTrue(p.start())
        self.assertTrue(self.done.wait(30), self.lines)
        self.assertTrue(self.result["ok"], self.result)
        self.assertIn("ready to play", self.result["note"])
        self.assertTrue(p.state.finished["import"] and p.state.finished["pack"] and p.state.finished["push"])
        self.assertTrue(any("[ctl] scan" in l for l in self.lines))
        self.assertTrue(p.s.last_pack_dir.endswith("android-pack"))

    def test_build_failure_reported(self):
        p = self.make(fail=True)
        p.start()
        self.assertTrue(self.done.wait(30))
        self.assertFalse(self.result["ok"])
        self.assertIn("no profile", self.result["note"])

    def test_no_device_builds_only(self):
        p = self.make(device=False)
        p.start()
        self.assertTrue(self.done.wait(30))
        self.assertTrue(self.result["ok"])
        self.assertIn("No device selected", self.result["note"])
        self.assertFalse(p.state.finished["push"])

    def test_disconnected_device_message(self):
        p = self.make()
        p.s.device_serial = "192.168.1.77:1"
        p.start()
        self.assertTrue(self.done.wait(30))
        self.assertFalse(self.result["ok"])
        self.assertIn("not connected", self.result["note"])

    def test_cancel(self):
        p = self.make()
        slow = self.src / "peanuts/scripts/peanuts_build.py"
        slow.write_text("import time,sys\nprint('probing',flush=True)\ntime.sleep(60)\n")
        p.start()
        time.sleep(0.6)
        p.cancel()
        self.assertTrue(self.done.wait(15))
        self.assertEqual(self.result["note"], "Cancelled")

    def test_blocked_without_inputs(self):
        p = self.make()
        p.s.inputs = []
        self.assertFalse(p.start())
        self.assertTrue(self.done.wait(5))
        self.assertIn("game files", self.result["note"])


class ToolchainTests(T):
    def test_status_and_env(self):
        s = config.Settings()
        s.keys_path = "/k/prod.keys"
        tc = Toolchain(s)
        st = {t.key: t for t in tc.status()}
        self.assertEqual(set(st), {"python", "build", "dotnet", "adb"})
        env = tc.process_env()
        self.assertEqual(env["NX_KEYS"], "/k/prod.keys")
        self.assertEqual(env["PYTHONUNBUFFERED"], "1")

    def test_settings_roundtrip(self):
        s = config.Settings()
        s.inputs = [{"path": "/a.nsp", "role": "base"}]
        s.device_serial = "1.2.3.4:5"
        config.save(s)
        s2 = config.load()
        self.assertEqual(s2.device_serial, "1.2.3.4:5")
        self.assertEqual(s2.game_inputs()[0].name, "a.nsp")


if __name__ == "__main__":
    unittest.main(verbosity=1)
