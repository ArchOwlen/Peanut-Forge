"""What the imported Peanuts source can build. Nothing here is a list of games: everything is read from the source
tree the user imported, so a newer source zip changes the answers.

  dm/games/<TITLE ID>/game.tsv   a profile; its `build vNNN ...` rows are the game versions that can be packed
  peanuts/scripts/peanuts_build.py  the builder's own tables, read with ast (never executed):
        GAME_EXTS, PC_DECODE and PC_REFUSE (games a PC can / cannot decode shaders for) and STEP_MARKERS
        (shader_map.tsv markers that need the phone)
  dm/games/<id>/shader_map.tsv   searched for those markers
"""
import ast
import re
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_EXTS = (".nsp", ".xci", ".nsz", ".xcz")


@dataclass
class Profile:
    app: str
    name: str = ""
    builds: dict = field(default_factory=dict)       # version int -> display version


def _literals(script: Path, wanted):
    out = {}
    try:
        tree = ast.parse(script.read_text("utf-8", "replace"))
    except (OSError, SyntaxError):
        return out
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Name) and t.id in wanted:
                    try:
                        out[t.id] = ast.literal_eval(node.value)
                    except ValueError:
                        pass
    return out


def _file_contains(path: Path, needle: str) -> bool:
    n = needle.encode()
    try:
        with open(path, "rb") as fh:
            tail = b""
            while True:
                chunk = fh.read(1 << 20)
                if not chunk:
                    return False
                if n in tail + chunk:
                    return True
                tail = chunk[-len(n):]
    except OSError:
        return False


class SourceCatalog:
    def __init__(self, root):
        self.root = Path(root) if root else None
        self._profiles = {}
        self._phone = {}
        self.tables = {}
        self.ok = bool(self.root and (self.root / "dm" / "games").is_dir())
        if self.root:
            self.tables = _literals(self.root / "peanuts" / "scripts" / "peanuts_build.py",
                                    {"GAME_EXTS", "PC_DECODE", "PC_REFUSE", "STEP_MARKERS"})

    @property
    def exts(self):
        e = self.tables.get("GAME_EXTS")
        return tuple(e) if isinstance(e, (tuple, list)) and e else DEFAULT_EXTS

    def profile(self, app):
        app = app.upper()
        if app in self._profiles:
            return self._profiles[app]
        prof = None
        tsv = self.root / "dm" / "games" / app / "game.tsv" if self.root else None
        if tsv and tsv.is_file():
            prof = Profile(app)
            for line in tsv.read_text("utf-8", "replace").splitlines():
                f = line.split("\t")
                if len(f) >= 2 and f[0] == "name" and not prof.name:
                    prof.name = f[1].strip()
                if len(f) >= 3 and f[0] == "build" and re.fullmatch(r"v\d+", f[1]):
                    prof.builds[int(f[1][1:])] = f[2]
        self._profiles[app] = prof
        return prof

    def has_profile(self, app):
        return self.profile(app) is not None

    def phone_only_reason(self, app):
        """'' when the PC builder can make this game's pack; else why it must be built on the phone. Mirrors the
        builder's check_device_steps using the builder's own tables from this source. When the tables cannot be read
        it answers '' and leaves the decision to the builder (which stops that one game and the batch goes on)."""
        app = app.upper()
        if app in self._phone:
            return self._phone[app]
        reason = ""
        refuse = self.tables.get("PC_REFUSE") or {}
        decode = self.tables.get("PC_DECODE") or {}
        if app in refuse:
            reason = f"the PC builder cannot decode its archives yet ({refuse[app]})"
        else:
            shader_map = self.root / "dm" / "games" / app / "shader_map.tsv" if self.root else None
            for m in self.tables.get("STEP_MARKERS") or ():
                try:
                    marker, step = m[0], m[1]
                except (IndexError, TypeError):
                    continue
                if not (shader_map and shader_map.is_file() and _file_contains(shader_map, marker)):
                    continue
                if marker == "/ue_shaders/" and app in decode:
                    continue            # this computer decodes that game's Unreal archives itself
                reason = f"it needs a step only the phone runs ({step})"
                break
        self._phone[app] = reason
        return reason
