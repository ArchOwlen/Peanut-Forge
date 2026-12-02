"""Command assembly and output parsing for peanuts/scripts/peanuts_build.py, plus the push step.

The builder runs WITHOUT --push: pushing is a separate step here so the app can use the wireless adb connection
it manages, show progress, and talk to Peanut's ADB control afterwards."""
import re
import shlex
from dataclasses import dataclass, field
from pathlib import Path

STAGES = ("import", "pack", "push")

RE_IMPORT = re.compile(r"^\s*\[\s*([\d.]+)s\]\s+(.+?)\s+(\d+) / (\d+) MiB\s*$")
RE_SPLIT = re.compile(r"^progress: (\d+)/(\d+)")
RE_LIB = re.compile(r"^progress (\d+) (\d+) ?(.*)$")
RE_MOD = re.compile(r"^\s+(\S+): (rewriting|done|unchanged)")
RE_DONE = re.compile(r"^done: (?:the modules in )?(?P<path>.*?) \((?:[0-9.]+ MiB|--code-only)")
RE_TIME = re.compile(r"^time:\s+(.*)$")
RE_ADB_PUSH = re.compile(r"^\[\s*(\d+)%\]")


def shown(cmd):
    return " ".join(shlex.quote(str(c)) for c in cmd)


@dataclass
class BuildRequest:
    python: str
    source_root: str
    inputs: list                      # paths
    keys: str = ""
    update: str = ""
    nup_dir: str = ""
    force_nup: bool = False
    any_version: bool = False
    pack_jobs: int = 0
    shader_jobs: int = 0
    extra_pack_args: str = ""
    dry_run: bool = False

    def command(self):
        script = Path(self.source_root) / "peanuts" / "scripts" / "peanuts_build.py"
        cmd = [self.python, str(script), *map(str, self.inputs)]
        if self.keys:
            cmd += ["--keys", self.keys]
        if self.update.strip():
            cmd += ["--update", self.update.strip()]
        if self.nup_dir.strip():
            cmd += ["--nup", self.nup_dir.strip()]
        if self.force_nup:
            cmd.append("--force-nup")
        if self.any_version:
            cmd.append("--any-version")
        if self.dry_run:
            cmd.append("--dry-run")
        extra = []
        if self.pack_jobs > 0:
            extra += ["-j", str(self.pack_jobs)]
        if self.shader_jobs > 0:
            extra += ["-J", str(self.shader_jobs)]
        if self.extra_pack_args.strip():
            extra += shlex.split(self.extra_pack_args)
        if extra:
            cmd += ["--", *extra]
        return cmd

    def problems(self):
        out = []
        if not self.python:
            out.append("Python 3.14 environment is not set up (Setup page).")
        if not Path(self.source_root or "/nonexistent", "peanuts/scripts/peanuts_build.py").is_file():
            out.append("Import the Peanuts source zip first (Setup page).")
        if not self.inputs:
            out.append("Add the game files (Game page).")
        if any(Path(i).suffix.lower() != ".nup" and not Path(i).is_dir() for i in self.inputs) and not self.keys:
            out.append("Importing .nsp/.xci files needs your prod.keys (Setup page).")
        for i in self.inputs:
            if not Path(i).exists():
                out.append(f"{Path(i).name} no longer exists.")
        return out


@dataclass
class BuildState:
    """What the UI shows: which stage runs, how far along (0..1) overall and inside the stage, and a one-line
    label. Feed lines in with feed(); read the fields."""
    stage: str = ""                    # '' | import | pack | push | done
    label: str = "Waiting"
    frac: dict = field(default_factory=lambda: {s: 0.0 for s in STAGES})
    finished: dict = field(default_factory=lambda: {s: False for s in STAGES})
    pack_dir: str = ""
    game: str = ""
    timing: str = ""
    errors: list = field(default_factory=list)
    mod_total: int = 0
    mods_done: int = 0
    _phase: str = ""
    _import_files: dict = field(default_factory=dict)

    # weights of the pack's phases inside the pack stage
    _W = {"code": (0.00, 0.10), "split": (0.10, 0.30), "lib": (0.40, 0.58), "tail": (0.98, 0.02)}

    def _pack(self, phase, f):
        lo, w = self._W[phase]
        self.frac["pack"] = max(self.frac["pack"], min(1.0, lo + w * max(0.0, min(1.0, f))))
        self._phase = phase

    def feed(self, line):
        line = line.rstrip()
        if not line:
            return
        if line.startswith("[RED]"):
            self.errors.append(line)
        m = RE_IMPORT.match(line)
        if m:
            self.stage = "import"
            step, done, total = m.group(2), int(m.group(3)), int(m.group(4))
            self._import_files[step] = (done, total)
            tot = sum(t for _, t in self._import_files.values()) or 1
            dn = sum(d for d, _ in self._import_files.values())
            self.frac["import"] = min(0.99, dn / tot)
            self.label = f"Importing: {step}"
            return
        low = line.lower()
        if low.startswith("probing"):
            self.stage, self.label = "import", "Reading game files"
        elif low.startswith("importing into"):
            self.stage, self.label = "import", "Importing into a .nup"
        elif low.startswith("reusing "):
            self.stage, self.label = "import", "Reusing the existing .nup"
            self.frac["import"], self.finished["import"] = 1.0, True
        elif " ok," in line or line.startswith("ok,") or ("verify" in low and "ok" in low and "nup" in low):
            self.frac["import"], self.finished["import"] = 1.0, True
            self.label = "Import verified"
        if "pack_android.py" in line and line.startswith(("+ ", "[dry run] + ")):
            self.finished["import"] = True
            self.frac["import"] = 1.0
            self.stage, self.label = "pack", "Packing"
            return
        m = RE_MOD.match(line)
        if m:
            self.stage = "pack"
            if m.group(2) == "rewriting":
                self.mod_total += 1
                self.label = f"Rewriting {m.group(1)}"
            else:
                self.mods_done += 1
            if self.mod_total:
                self._pack("code", self.mods_done / self.mod_total)
            return
        if line.startswith("progress ") and line.rstrip().endswith(" code"):
            parts = line.split()
            if len(parts) >= 4 and parts[1].isdigit() and parts[2].isdigit() and int(parts[2]):
                self.stage, self.label = "pack", "Rewriting game code"
                self._pack("code", int(parts[1]) / int(parts[2]))
                return
        m = RE_SPLIT.match(line)
        if m and int(m.group(2)):
            self.stage, self.label = "pack", "Finding shaders in game files"
            self._pack("split", int(m.group(1)) / int(m.group(2)))
            return
        m = RE_LIB.match(line)
        if m and m.group(1).isdigit() and m.group(2).isdigit() and int(m.group(2)):
            self.stage = "pack"
            what = m.group(3).strip()
            self.label = "Building the shader library" + (f" ({what})" if what and what != "code" else "")
            self._pack("lib", int(m.group(1)) / int(m.group(2)))
            return
        m = RE_DONE.match(line)
        if m:
            self.pack_dir = m.group("path")
            self.frac["pack"], self.finished["pack"] = 1.0, True
            self.label = "Pack ready"
            return
        if line.startswith("pack:"):
            self.pack_dir = line.split(":", 1)[1].strip()
            self.frac["pack"], self.finished["pack"] = 1.0, True
        elif line.startswith("game:"):
            self.game = line.split(":", 1)[1].split("(dry run")[0].strip()
        else:
            m = RE_TIME.match(line)
            if m:
                self.timing = m.group(1)

    def feed_push(self, line):
        self.stage = "push"
        m = RE_ADB_PUSH.match(line)
        if m:
            self.frac["push"] = max(self.frac["push"], int(m.group(1)) / 100)
        elif line.startswith("pushed:") or line.startswith("pushed the game"):
            self.label = line
        elif line.startswith("+ "):
            self.label = "Copying to the device"
        elif line.startswith("[RED]"):
            self.errors.append(line)

    def push_done(self):
        self.finished["push"], self.frac["push"] = True, 1.0
        self.stage, self.label = "done", "On the device"

    def build_done(self, push_planned):
        if not push_planned:
            self.stage, self.label = "done", "Build finished"


def push_command(python, source_root, pack_dir, game_path, serial, dest=""):
    script = Path(source_root) / "peanuts" / "scripts" / "push-pack.py"
    cmd = [python, str(script), str(pack_dir), "--game", str(game_path)]
    if serial:
        cmd += ["--serial", serial]
    if dest:
        cmd += ["--dest", dest]
    return cmd


TITLE_IN_NAME = re.compile(r"\[([0-9A-Fa-f]{16})\]")


def device_folder(stem):
    """Mirror peanuts_build.device_folder: /sdcard/Peanut Roms/<name without [tags]>."""
    name = re.sub(r"\s*\[[^\]]*\]", "", stem).strip() or stem
    return f"/sdcard/Peanut Roms/{name}"


def find_game_artifact(inputs, build_log_game, nup_dir=""):
    """The thing push-pack.py's --game should get: the .nup the builder printed on its 'game:' line, else an input
    that is a .nup or a dump folder."""
    if build_log_game:
        p = Path(build_log_game)
        if p.exists():
            return p
    for i in inputs:
        p = Path(i)
        if p.suffix.lower() == ".nup" or (p.is_dir() and (p / "base" / "exefs").is_dir()):
            return p
    return None
