import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from peanut_forge import catalog, library, config
from peanut_forge.batch import Batch
from peanut_forge.toolchain import Toolchain
import fakes

REAL = Path(os.environ.get("PEANUTS_SRC", "/tmp/src-real/peanuts-native-0.1.8-1"))
TABLES = '''GAME_EXTS = ('.nsp', '.xci', '.nsz', '.xcz')
STEP_MARKERS = (('/glslc_capture/', 'GLSLC capture', 'X', 'f', 'p', 'why'), ('/ue_shaders/', 'Unreal archives', 'Y', 'f', 'p', 'why'))
PC_DECODE = {'0100000000030000': True}
PC_REFUSE = {'0100000000040000': 'DRPF archives'}
'''


def touch(p: Path, n=10):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"x" * n)
    return p


class T(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        os.environ["XDG_DATA_HOME"] = str(self.tmp / "data")
        os.environ["XDG_CONFIG_HOME"] = str(self.tmp / "cfg")
        self.src = self.tmp / "src"


class CatalogTests(T):
    def make(self, profiles, shader_maps=None):
        fakes.profile_tree(self.src, profiles, TABLES, shader_maps)
        return catalog.SourceCatalog(self.src)

    def test_support_comes_from_the_source_not_the_app(self):
        c = self.make({"0100000000010000": ("Alpha", [0, 65536])})
        self.assertTrue(c.has_profile("0100000000010000"))
        self.assertFalse(c.has_profile("0100000000020000"))
        # a newer source zip with one more profile changes the answer with no change to the app
        c2 = self.make({"0100000000010000": ("Alpha", [0]), "0100000000020000": ("Beta", [0])})
        self.assertTrue(c2.has_profile("0100000000020000"))
        self.assertEqual(c.profile("0100000000010000").builds, {0: "1.0", 65536: "1.65536"})

    def test_pc_tables_read_from_builder_source(self):
        c = self.make({"0100000000030000": ("Gamma", [0]), "0100000000040000": ("Delta", [0]), "0100000000050000": ("Eps", [0]),
                       "0100000000060000": ("Zeta", [0])},
                      {"0100000000030000": "/ue_shaders/x\n", "0100000000050000": "/glslc_capture/y\n", "0100000000060000": "/ue_shaders/z\n"})
        self.assertEqual(c.phone_only_reason("0100000000030000"), "")          # PC_DECODE game: PC does the Unreal step
        self.assertIn("DRPF", c.phone_only_reason("0100000000040000"))          # PC_REFUSE
        self.assertIn("GLSLC", c.phone_only_reason("0100000000050000"))         # marker needs the phone
        self.assertIn("Unreal", c.phone_only_reason("0100000000060000"))        # Unreal marker, not in PC_DECODE

    def test_unreadable_tables_leave_it_to_the_builder(self):
        fakes.profile_tree(self.src, {"0100000000010000": ("Alpha", [0])}, "this is ( not python")
        c = catalog.SourceCatalog(self.src)
        self.assertEqual(c.phone_only_reason("0100000000010000"), "")
        self.assertEqual(c.exts, catalog.DEFAULT_EXTS)


class LibraryTests(T):
    def setUp(self):
        super().setUp()
        fakes.profile_tree(self.src, {
            "0100000000010000": ("Alpha", [0, 65536]), "0100000000020000": ("Beta", [0]),
            "0100000000050000": ("Eps", [0]), "0100000000070000": ("Eta", [0, 65536]),
        }, TABLES, {"0100000000050000": "/glslc_capture/x\n"})
        self.cat = catalog.SourceCatalog(self.src)
        self.lib = self.tmp / "Switch"

    def games(self, **kw):
        g, un = library.scan([self.lib], self.cat, **kw)
        return {x.app: x for x in g}, un

    def test_whole_folder(self):
        L = self.lib
        touch(L / "Alpha [0100000000010000][v0].nsp")
        touch(L / "sub" / "deeper" / "Alpha Update [0100000000010800][v65536].nsp")
        touch(L / "Alpha DLC [0100000000011001][v0].nsp")
        touch(L / "Beta [0100000000020000][v0].nsz")
        touch(L / "Mystery [0100000009990000][v0].nsp")                       # no profile
        touch(L / "Eps [0100000000050000][v0].xci")                           # phone only
        touch(L / "OnlyUpdate [0100000000070800][v65536].nsp")                # no base
        touch(L / "no tag here.nsp")                                          # unidentified
        touch(L / "._Alpha [0100000000010000][v0].nsp")                       # macOS junk
        touch(L / "Beta-work" / "stuff.nsp")                                  # a work folder is not a source
        touch(L / "readme.txt")
        (L / "DumpGame [0100000000080000]" / "base" / "exefs").mkdir(parents=True)
        g, un = self.games()
        self.assertEqual(g["0100000000010000"].status, library.READY)
        a = g["0100000000010000"]
        self.assertEqual((a.update_version, a.dlc_count, len(a.files)), (65536, 1, 3))
        self.assertEqual(a.name, "Alpha")                                       # the profile's name
        self.assertEqual(g["0100000009990000"].status, library.UNSUPPORTED)
        self.assertFalse(g["0100000009990000"].buildable)
        self.assertEqual(g["0100000000050000"].status, library.PHONE)
        self.assertEqual(g["0100000000070000"].status, library.NOBASE)
        self.assertEqual(g["0100000000080000"].files[0].kind, "dump")
        self.assertEqual([f.path.name for f in un], ["no tag here.nsp"])
        self.assertNotIn("._", " ".join(str(f.path) for x in g.values() for f in x.files))
        self.assertEqual(g["0100000000020000"].files[0].path.name, "Beta [0100000000020000][v0].nsz")

    def test_already_built_and_stale(self):
        touch(self.lib / "Alpha [0100000000010000][v0].nsp")
        touch(self.lib / "Alpha Update [0100000000010800][v65536].nsp")
        touch(self.lib / "Beta [0100000000020000][v0].nsp")
        out = self.tmp / "out"
        for app, ver in (("0100000000010000", 0), ("0100000000020000", 0)):
            touch(out / f"{app}-work" / "android-pack" / "pack.tsv")
            touch(out / f"Game [{app}][v{ver}].nup")
        g, _ = self.games(nup_dir=str(out))
        self.assertEqual(g["0100000000020000"].status, library.BUILT)
        self.assertTrue(g["0100000000020000"].buildable)                         # can still be picked to rebuild
        self.assertFalse(library.default_selected(g["0100000000020000"]))
        self.assertEqual(g["0100000000010000"].status, library.STALE)            # built at v0, v65536 available
        self.assertTrue(library.default_selected(g["0100000000010000"]))
        g2, _ = self.games()                                                     # default output: beside the files
        self.assertEqual(g2["0100000000020000"].status, library.READY)

    def test_unlisted_version(self):
        touch(self.lib / "Beta [0100000000020000][v0].nsp")
        touch(self.lib / "Beta Update [0100000000020800][v131072].nsp")
        # the tag alone never blocks a build: it is a hint, the builder checks the real version
        g, _ = self.games()
        self.assertEqual(g["0100000000020000"].status, library.READY)
        self.assertIn("v131072", g["0100000000020000"].note)
        # a version READ from the file is verified: only then is the game skipped
        mp = self.tmp / "probe.json"
        mp.write_text(json.dumps({"Beta Update [0100000000020800][v131072].nsp": [["0100000000020800", "0100000000020000", "update", 131072, "Beta"]],
                                  "Beta [0100000000020000][v0].nsp": [["0100000000020000", "0100000000020000", "base", 0, "Beta"]]}))
        os.environ["FAKE_PROBE"] = str(mp)
        imp = fakes.make_exec(self.tmp / "imp", fakes.FAKE_IMPORTER)
        g, _ = self.games(importer=imp, keys="k")
        self.assertEqual(g["0100000000020000"].status, library.VERSION)
        self.assertIn("v131072", g["0100000000020000"].message)
        g, _ = self.games(importer=imp, keys="k", any_version=True)
        self.assertEqual(g["0100000000020000"].status, library.READY)

    def test_probe_identifies_untagged(self):
        touch(self.lib / "plain name.nsp")
        imp = fakes.make_exec(self.tmp / "imp", fakes.FAKE_IMPORTER)
        g, un = self.games(importer=imp, keys="k")
        self.assertEqual(un, [])
        self.assertIn("0100CCCCCCCCC000", g)
        self.assertEqual(g["0100CCCCCCCCC000"].name, "Probed Game")
        self.assertEqual(g["0100CCCCCCCCC000"].status, library.UNSUPPORTED)

    def test_roles(self):
        self.assertEqual(library.app_and_role("0100000000010800"), ("0100000000010000", "update"))
        self.assertEqual(library.app_and_role("0100000000011005"), ("0100000000010000", "dlc"))
        self.assertEqual(library.app_and_role("0100000000010000"), ("0100000000010000", "base"))

    @unittest.skipUnless(REAL.is_dir(), "real source tree not present")
    def test_against_the_real_source(self):
        real = catalog.SourceCatalog(REAL)
        L = self.lib
        touch(L / "Wonder [010015100B514000][v0].nsp")                           # a profiled game
        touch(L / "Wonder Upd [010015100B514800][v65536].nsp")
        touch(L / "Three Houses [010055D009F78000][v327680].nsp")                # GLSLC capture: phone only
        touch(L / "Snap [0100F4300BF2C000][v0].nsp")                             # PC_REFUSE
        touch(L / "Not Supported [0100DEADBEEF0000][v0].nsp")
        g, _ = library.scan([L], real)
        g = {x.app: x for x in g}
        self.assertEqual(g["010015100B514000"].status, library.READY)
        self.assertEqual(g["010015100B514000"].name, "Super Mario Bros. Wonder")
        self.assertEqual(g["010055D009F78000"].status, library.PHONE)
        self.assertEqual(g["0100F4300BF2C000"].status, library.PHONE)
        self.assertEqual(g["0100DEADBEEF0000"].status, library.UNSUPPORTED)


class VersionDetectionTests(T):
    """The reported bug: correct update files rejected for games whose profile lists only an updated build."""
    def setUp(self):
        super().setUp()
        os.environ.pop("FAKE_PROBE_COUNT", None)
        fakes.profile_tree(self.src, {"010085500130A000": ("LEGO CITY Undercover", [196608]),
                                      "0100755017EE0000": ("Fantasy Life i", [524288, 917504])}, TABLES)
        self.cat = catalog.SourceCatalog(self.src)
        self.lib = self.tmp / "Switch"
        self.imp = fakes.make_exec(self.tmp / "imp", fakes.FAKE_IMPORTER)

    def probe(self, mapping):
        mp = self.tmp / "probe.json"
        mp.write_text(json.dumps(mapping))
        os.environ["FAKE_PROBE"] = str(mp)

    def scan(self, probe=True, **kw):
        g, un = library.scan([self.lib], self.cat, importer=self.imp if probe else None, keys="k" if probe else None,
                             cache_path=self.tmp / "cache.json", **kw)
        return {x.app: x for x in g}, un

    def test_update_without_any_tags_is_found_by_reading_it(self):
        touch(self.lib / "LEGO City Undercover [010085500130A000][v0].nsp")
        touch(self.lib / "LEGO City Undercover Update.nsp")                       # no [TitleID], no [vN]
        self.probe({"LEGO City Undercover Update.nsp": [["010085500130A800", "010085500130A000", "update", 196608, "LEGO CITY Undercover"]],
                    "LEGO City Undercover [010085500130A000][v0].nsp": [["010085500130A000", "010085500130A000", "base", 0, "LEGO CITY Undercover"]]})
        g, un = self.scan()
        e = g["010085500130A000"]
        self.assertEqual((e.status, e.update_versions, un), (library.READY, [196608], []))
        self.assertEqual(len(e.files), 2)

    def test_untagged_update_without_importer_does_not_block(self):
        touch(self.lib / "LEGO City Undercover [010085500130A000][v0].nsp")
        touch(self.lib / "LEGO City Undercover Update.nsp")
        g, un = self.scan(probe=False)
        e = g["010085500130A000"]
        self.assertEqual(e.status, library.READY)                                 # the profile lists only v196608, but we cannot tell yet
        self.assertIn("builder will check", e.note)
        self.assertEqual([f.path.name for f in un], ["LEGO City Undercover Update.nsp"])

    def test_wrong_file_name_version_is_overruled_by_the_file(self):
        touch(self.lib / "LEGO City Undercover [010085500130A000][v0].nsp")
        touch(self.lib / "LEGO City Undercover [010085500130A800][v0].nsp")       # tagged v0, really 196608
        self.probe({"LEGO City Undercover [010085500130A800][v0].nsp": [["010085500130A800", "010085500130A000", "update", 196608, "L"]],
                    "LEGO City Undercover [010085500130A000][v0].nsp": [["010085500130A000", "010085500130A000", "base", 0, "L"]]})
        e = self.scan()[0]["010085500130A000"]
        self.assertEqual((e.status, e.update_versions), (library.READY, [196608]))

    def test_newest_update_not_in_profile_selects_the_listed_one(self):
        t = "0100755017EE"
        for n in ("base.nsp", "upd1.nsp", "upd2.nsp"):
            touch(self.lib / n)
        self.probe({"base.nsp": [[t + "0000", t + "0000", "base", 0, "Fantasy Life i"]],
                    "upd1.nsp": [[t + "0800", t + "0000", "update", 524288, "Fantasy Life i"]],
                    "upd2.nsp": [[t + "0800", t + "0000", "update", 1048576, "Fantasy Life i"]]})   # newer than the profile
        e = self.scan()[0][t + "0000"]
        self.assertEqual((e.status, e.chosen_update), (library.READY, 524288))
        self.assertIn("v524288", e.note)

    def test_batch_passes_the_chosen_update_to_the_builder(self):
        t = "0100755017EE"
        e = library.GameEntry(app=t + "0000", name="Fantasy Life i", chosen_update=524288,
                              files=[library._file_info(touch(self.lib / ("F [" + t + "0000][v0].nsp"))),
                                     library._file_info(touch(self.lib / ("F [" + t + "0800][v1048576].nsp")))])
        os.environ["FAKE_WORK"] = str(self.tmp / "work")
        os.environ["FAKE_CALLS"] = str(self.tmp / "calls.txt")
        src = fakes.fake_source(self.tmp / "peanuts")
        fakes.make_exec(src / "peanuts/scripts/peanuts_build.py", fakes.FAKE_BATCH_BUILDER)
        s = config.Settings()
        s.source_root, s.keys_path = str(src), str(self.tmp / "k")
        tc = Toolchain(s)
        tc.packer_python = lambda: sys.executable
        done = threading.Event()
        Batch(s, tc, [e], [], lambda l: None, lambda st: None, lambda *a: None, lambda o: done.set()).start()
        self.assertTrue(done.wait(30))
        self.assertIn("|update=524288", (self.tmp / "calls.txt").read_text())

    def test_xci_base_is_never_blocked_without_a_probe(self):
        touch(self.lib / "LEGO City Undercover [010085500130A000][v0].xci")      # a cartridge dump can carry its update
        e = self.scan(probe=False)[0]["010085500130A000"]
        self.assertEqual(e.status, library.READY)

    def test_verified_base_only_is_skipped_with_a_clear_reason(self):
        touch(self.lib / "LEGO City Undercover [010085500130A000][v0].nsp")
        self.probe({"LEGO City Undercover [010085500130A000][v0].nsp": [["010085500130A000", "010085500130A000", "base", 0, "L"]]})
        e = self.scan()[0]["010085500130A000"]
        self.assertEqual(e.status, library.VERSION)
        self.assertIn("no update was found", e.message)

    def test_xci_with_its_update_inside(self):
        touch(self.lib / "Cart.xci")
        self.probe({"Cart.xci": [["010085500130A000", "010085500130A000", "base", 0, "L"],
                                 ["010085500130A800", "010085500130A000", "update", 196608, "L"]]})
        e = self.scan()[0]["010085500130A000"]
        self.assertEqual((e.status, e.update_versions), (library.READY, [196608]))

    def test_probe_results_are_cached(self):
        touch(self.lib / "a.nsp")
        os.environ["FAKE_PROBE_COUNT"] = str(self.tmp / "count.txt")
        self.scan()
        self.scan()
        self.assertEqual((self.tmp / "count.txt").read_text().count("run"), 1)

    @unittest.skipUnless(Path("/tmp/src19/peanuts-native-0.1.9-1/dm").is_dir(), "0.1.9 source not present")
    def test_real_0_1_9_profiles(self):
        real = catalog.SourceCatalog("/tmp/src19/peanuts-native-0.1.9-1")
        lc, fl = real.profile("010085500130A000"), real.profile("0100755017EE0000")
        self.assertEqual(sorted(lc.builds), [196608])
        self.assertEqual(sorted(fl.builds), [524288, 917504])
        touch(self.lib / "Lego.nsp")
        touch(self.lib / "LegoUpd.nsp")
        touch(self.lib / "FL.nsp")
        touch(self.lib / "FLupd.nsp")
        self.probe({"Lego.nsp": [["010085500130A000", "010085500130A000", "base", 0, "LEGO"]],
                    "LegoUpd.nsp": [["010085500130A800", "010085500130A000", "update", 196608, "LEGO"]],
                    "FL.nsp": [["0100755017EE0000", "0100755017EE0000", "base", 0, "FL"]],
                    "FLupd.nsp": [["0100755017EE0800", "0100755017EE0000", "update", 917504, "FL"]]})
        g, un = library.scan([self.lib], real, importer=self.imp, keys="k", cache_path=self.tmp / "c.json")
        g = {x.app: x for x in g}
        self.assertEqual(g["010085500130A000"].status, library.READY)
        self.assertEqual(g["0100755017EE0000"].status, library.READY)
        self.assertEqual(un, [])


class BatchTests(T):
    def make(self, names):
        os.environ["FAKE_WORK"] = str(self.tmp / "work")
        os.environ["FAKE_CALLS"] = str(self.tmp / "calls.txt")
        src = fakes.fake_source(self.tmp / "peanuts")
        fakes.make_exec(src / "peanuts/scripts/peanuts_build.py", fakes.FAKE_BATCH_BUILDER)
        lib = self.tmp / "lib"
        fa = fakes.fake_adb(self.tmp / "fa")
        files = [touch(lib / n) for n in names]
        s = config.Settings()
        s.source_root, s.keys_path, s.adb_override, s.push_after_build = str(src), str(self.tmp / "k"), str(fa), False
        tc = Toolchain(s)
        tc.packer_python = lambda: sys.executable
        entries = []
        for f in files:
            g, _ = library.evaluate([library._file_info(f)], None)
            entries.extend(g)
        self.events, self.done, self.outs = [], threading.Event(), []
        return s, tc, entries

    def run_batch(self, s, tc, games, skipped=()):
        b = Batch(s, tc, games, list(skipped), lambda l: None, lambda st: None,
                  lambda i, n, e, o: self.events.append((i, n, e.app, o.status if o else "start")),
                  lambda outs: (self.outs.extend(outs), self.done.set()))
        b.start()
        return b

    def test_one_failure_does_not_stop_the_rest(self):
        s, tc, games = self.make(["A [0100000000010000][v0].nsp", "B FAILME [0100000000020000][v0].nsp", "C [0100000000030000][v0].nsp"])
        skipped = [(library.GameEntry(app="0100000009990000", name="Nope"), "Not in this Peanuts version's game profiles")]
        self.run_batch(s, tc, games, skipped)
        self.assertTrue(self.done.wait(40))
        by = {o.entry.app: o for o in self.outs}
        self.assertEqual(by["0100000009990000"].status, "skipped")
        self.assertEqual(by["0100000000010000"].status, "built")
        self.assertEqual(by["0100000000020000"].status, "failed")
        self.assertIn("no profile", by["0100000000020000"].note)
        self.assertEqual(by["0100000000030000"].status, "built")
        calls = (self.tmp / "calls.txt").read_text().splitlines()
        self.assertEqual(len(calls), 3)                                          # one builder run per game, in order
        self.assertTrue(calls[0].startswith("0100000000010000") and calls[2].startswith("0100000000030000"))
        self.assertEqual([e[3] for e in self.events if e[2] == "0100000000030000"], ["start", "built"])

    def test_each_run_gets_only_its_own_files(self):
        s, tc, games = self.make(["A [0100000000010000][v0].nsp", "A Upd [0100000000010800][v65536].nsp", "B [0100000000020000][v0].nsp"])
        games = library.evaluate([library._file_info(self.tmp / "lib" / n) for n in
                                  ["A [0100000000010000][v0].nsp", "A Upd [0100000000010800][v65536].nsp", "B [0100000000020000][v0].nsp"]], None)[0]
        self.run_batch(s, tc, games)
        self.assertTrue(self.done.wait(40))
        calls = (self.tmp / "calls.txt").read_text().splitlines()
        self.assertIn("A [0100000000010000][v0].nsp", calls[0])
        self.assertIn("A Upd [0100000000010800][v65536].nsp", calls[0])
        self.assertNotIn("B [", calls[0])

    def test_cancel_stops_the_queue(self):
        s, tc, games = self.make(["A SLOW [0100000000010000][v0].nsp", "B [0100000000020000][v0].nsp"])
        b = self.run_batch(s, tc, games)
        time.sleep(1.0)
        b.cancel()
        self.assertTrue(self.done.wait(20))
        st = {o.entry.app: o.status for o in self.outs}
        self.assertEqual(st, {"0100000000010000": "cancelled", "0100000000020000": "cancelled"})
        self.assertEqual(len((self.tmp / "calls.txt").read_text().splitlines()), 1)

    def test_update_flag_only_for_a_single_game(self):
        s, tc, games = self.make(["A [0100000000010000][v0].nsp", "B [0100000000020000][v0].nsp"])
        s.update_version = "65536"
        seen = []
        orig = __import__("peanut_forge.pipeline", fromlist=["Pipeline"]).Pipeline.request
        import peanut_forge.pipeline as pl

        def spy(self_, dry_run=False):
            r = orig(self_, dry_run)
            seen.append(r.update)
            return r
        pl.Pipeline.request = spy
        try:
            self.run_batch(s, tc, games)
            self.assertTrue(self.done.wait(40))
        finally:
            pl.Pipeline.request = orig
        self.assertTrue(all(u == "" for u in seen), seen)


if __name__ == "__main__":
    unittest.main(verbosity=1)
