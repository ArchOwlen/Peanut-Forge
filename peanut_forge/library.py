"""Scan folders of Switch files, group them into games, and decide what can be built.

Grouping uses the [TitleID] tag in file names (update = base ID with 0x800, DLC = next 0x1000 block). Files without a
tag are identified with the importer's `probe` when it is built; otherwise they are listed as unidentified."""
import os
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

TID = re.compile(r"\[([0-9A-Fa-f]{16})\]")
VER = re.compile(r"\[v(\d+)\]")
PROBE_FILE = re.compile(r"^(?P<path>.+)  \((?P<n>\d+) titles?, [0-9.]+s\)$")
PROBE_TITLE = re.compile(r"^\s+title (?P<title>[0-9A-Fa-f]{16})\s+app (?P<app>[0-9A-Fa-f]{16})\s+kind (?P<kind>\S+)\s+version (?P<version>\d+)\s+name \"(?P<name>.*)\"\s+publisher \".*\"\s*$")

MAX_DEPTH = 4

# statuses
READY, BUILT, STALE, UNSUPPORTED, PHONE, VERSION, NOBASE = "ready", "built", "stale", "unsupported", "phone", "version", "nobase"
BUILDABLE = {READY, STALE, BUILT}      # a built game can be chosen again to rebuild it
DEFAULT_ON = {READY, STALE}


def app_and_role(tid: str):
    """(application ID, role) from a title ID by Switch conventions."""
    n = int(tid, 16)
    low = n & 0xFFF
    if low == 0x800:
        return f"{n & ~0xFFF:016X}", "update"
    if (n >> 12) & 1:
        return f"{((n >> 12) - 1) << 12:016X}", "dlc"
    return f"{n:016X}", "base"


@dataclass
class LibFile:
    path: Path
    kind: str = "file"            # file | dump | nup
    tid: str = ""
    app: str = ""
    role: str = "base"
    version: object = None        # int when known (a [vN] tag is only a hint; the importer's probe is authoritative)
    name: str = ""
    size: int = 0
    probed: bool = False
    titles: list = field(default_factory=list)   # (title id, app id, kind, version, name) read from inside the file


@dataclass
class GameEntry:
    app: str
    name: str = ""
    files: list = field(default_factory=list)
    status: str = READY
    message: str = ""
    built_version: int = -1
    out_dir: str = ""
    profile_name: str = ""
    note: str = ""                    # a hint that does not block the build
    chosen_update: object = None      # update version to pass as --update (None: the builder's default, the newest)
    update_versions: list = field(default_factory=list)

    @property
    def base(self):
        return next((f for f in self.files if f.role == "base"), None)

    @property
    def update_version(self):
        return max(self.update_versions) if self.update_versions else None

    @property
    def dlc_count(self):
        return sum(1 for f in self.files if f.role == "dlc")

    @property
    def buildable(self):
        return self.status in BUILDABLE

    @property
    def summary(self):
        bits = [self.app, "base"]
        uv = self.update_version
        if uv is not None:
            bits.append(f"update v{uv}")
        if self.dlc_count:
            bits.append(f"{self.dlc_count} DLC")
        return " · ".join(bits)

    def paths(self):
        return [str(f.path) for f in self.files]


def _is_dump(d: Path):
    return (d / "base" / "exefs").is_dir() or (d / "exefs").is_dir()


def _clean_name(fname: str):
    n = re.sub(r"\s*\[[^\]]*\]", "", Path(fname).stem).strip()
    return n or Path(fname).stem


def _file_info(p: Path, kind="file"):
    m = TID.search(p.name)
    lf = LibFile(p, kind=kind, name=_clean_name(p.name))
    try:
        lf.size = p.stat().st_size if p.is_file() else 0
    except OSError:
        pass
    if m:
        lf.tid = m.group(1).upper()
        lf.app, lf.role = app_and_role(lf.tid)
        v = VER.search(p.name)
        lf.version = int(v.group(1)) if v else None
    return lf


def collect(sources, exts, cancel=None):
    """Walk the given files/folders -> list of LibFile (not yet grouped)."""
    out, seen = [], set()
    for s in sources:
        s = Path(s)
        if s.is_file():
            kind = "nup" if s.suffix.lower() == ".nup" else "file"
            if kind == "file" and s.suffix.lower() not in exts:
                continue
            if s not in seen:
                seen.add(s)
                out.append(_file_info(s, kind))
            continue
        if not s.is_dir():
            continue
        if _is_dump(s):
            out.append(_file_info(s, "dump"))
            continue
        base_depth = len(s.parts)
        for root, dirs, files in os.walk(s):
            if cancel and cancel.is_set():
                return out
            rp = Path(root)
            depth = len(rp.parts) - base_depth
            keep = []
            for d in sorted(dirs):
                dp = rp / d
                if d.startswith(".") or d.endswith("-work") or d.endswith("_build") or d.endswith(".tmp"):
                    continue
                if _is_dump(dp):
                    if dp not in seen:
                        seen.add(dp)
                        out.append(_file_info(dp, "dump"))
                    continue
                if depth < MAX_DEPTH:
                    keep.append(d)
            dirs[:] = keep
            for f in sorted(files):
                fp = rp / f
                if f.startswith("._") or fp.suffix.lower() not in exts or fp in seen:
                    continue
                seen.add(fp)
                out.append(_file_info(fp))
    return out


def _cache_key(f):
    try:
        st = f.path.stat()
        return f"{f.path}|{st.st_size}|{st.st_mtime_ns}"
    except OSError:
        return str(f.path)


def _parse_probe(stdout):
    cur, titles = None, {}
    for line in stdout.splitlines():
        m = PROBE_FILE.match(line)
        if m:
            cur = m.group("path")
            continue
        m = PROBE_TITLE.match(line)
        if m and cur:
            kind = m.group("kind").lower()
            titles.setdefault(cur, []).append([m.group("title").upper(), m.group("app").upper(),
                                               kind if kind in ("base", "update", "dlc") else "base",
                                               int(m.group("version")), m.group("name")])
    return titles


def probe_files(files, importer, keys, cache_path=None, cancel=None, progress=None):
    """Read the real title ID, kind and version of every file with the importer's `probe` (what the builder itself
    trusts), so a wrong or missing [vN] / [TitleID] in a file name changes nothing. Results are cached by path, size
    and mtime. Returns True when probing was possible."""
    import json
    if not importer or not keys or not Path(importer).is_file():
        return False
    cache = {}
    if cache_path:
        try:
            cache = json.loads(Path(cache_path).read_text("utf-8"))
        except (OSError, ValueError):
            cache = {}
    targets = [f for f in files if f.kind == "file"]
    todo = [f for f in targets if _cache_key(f) not in cache]
    done = len(targets) - len(todo)
    for i in range(0, len(todo), 12):
        if cancel and cancel.is_set():
            return False
        batch = todo[i:i + 12]
        try:
            r = subprocess.run([str(importer), "--keys", str(keys), "probe", *[str(f.path) for f in batch]],
                               capture_output=True, text=True, timeout=900, errors="replace", stdin=subprocess.DEVNULL)
            found = _parse_probe(r.stdout)
        except (OSError, subprocess.TimeoutExpired):
            found = {}
        for f in batch:
            cache[_cache_key(f)] = found.get(str(f.path), [])
        done += len(batch)
        if progress:
            progress(done, len(targets))
    if cache_path and todo:
        try:
            tmp = Path(str(cache_path) + ".tmp")
            tmp.write_text(json.dumps(cache), "utf-8")
            os.replace(tmp, cache_path)
        except OSError:
            pass
    for f in targets:
        ts = cache.get(_cache_key(f)) or []
        if not ts:
            continue
        f.probed, f.titles = True, [tuple(t) for t in ts]
        t = ts[0]                          # the file's first title decides which game it is filed under
        f.tid, f.app, f.role, f.version = t[0], t[1], t[2], t[3]
        if t[2] == "base" and t[4]:
            f.name = t[4]
    return True


def _built_info(app, out_dir: Path):
    """(pack exists, highest version in a .nup name for this game) in out_dir."""
    pack = (out_dir / f"{app}-work" / "android-pack" / "pack.tsv").is_file()
    ver = -1
    try:
        for f in out_dir.iterdir():
            if f.suffix.lower() == ".nup" and f"[{app}]" in f.name.upper():
                m = VER.search(f.name)
                ver = max(ver, int(m.group(1)) if m else 0)
    except OSError:
        pass
    return pack, ver


def _update_versions(g):
    """(versions, authoritative): update versions inside the group's files. Probed files report what is really in
    them (an .xci can carry its update); an unprobed file contributes only its [vN] tag, which is a hint."""
    vers, hint = set(), set()
    for f in g.files:
        if f.titles:
            vers.update(t[3] for t in f.titles if t[2] == "update" and t[1] == g.app)
        elif f.role == "update" and f.version is not None:
            hint.add(f.version)
    return vers, hint


def evaluate(files, catalog, nup_dir="", any_version=False, probe_ran=False):
    """Group LibFiles into GameEntry objects with a status. Returns (games, unidentified_files).

    A game is only skipped for its update version when the versions were READ from the files (probe_ran). A file-name
    tag alone never blocks a build: the builder checks the real version and a failure there stops only that game."""
    groups, unidentified = {}, []
    for f in files:
        if not f.app:
            unidentified.append(f)
            continue
        groups.setdefault(f.app, []).append(f)
    games = []
    for app, fs in sorted(groups.items(), key=lambda kv: (kv[1][0].name.lower(), kv[0])):
        g = GameEntry(app=app, files=fs)
        base = g.base
        prof = catalog.profile(app) if catalog else None
        g.profile_name = prof.name if prof else ""
        g.name = g.profile_name or (base.name if base else fs[0].name)
        first = Path((base or fs[0]).path)
        g.out_dir = nup_dir or str(first.parent)
        read, hinted = _update_versions(g)
        g.update_versions = sorted(read | hinted)
        verified = probe_ran and all(f.probed for f in fs if f.kind == "file")
        if base is None:
            g.status, g.message = NOBASE, "Only an update or DLC was found: the base game's file is needed too."
        elif catalog and catalog.ok and prof is None:
            g.status, g.message = UNSUPPORTED, "Not in this Peanuts version's game profiles: it can't be built."
        elif (why := catalog.phone_only_reason(app) if catalog else ""):
            g.status, g.message = PHONE, f"Can't be built on this PC: {why}. Build it in the Peanuts app on the phone."
        else:
            listed = set(prof.builds) if prof else set()
            g.status = READY
            if listed and not any_version:
                have = ", ".join(f"v{v}" for v in sorted(listed))
                ups = g.update_versions
                if ups:
                    ok = [v for v in ups if v in listed]
                    if ok:
                        if max(ok) != max(ups):
                            g.chosen_update = max(ok)       # the builder defaults to the newest update: tell it which one
                            g.note = f"Using update v{max(ok)}: the newer v{max(ups)} isn't a build this profile lists."
                    elif verified and read:
                        g.status = VERSION
                        g.message = (f"The update in the files is v{max(read)}, but this profile builds {have}. "
                                     "Turn on “Allow unlisted update versions” to try anyway.")
                    else:
                        g.note = f"The file name says v{max(ups)}; the profile builds {have}. The builder will check the real version."
                elif 0 not in listed:
                    if verified:
                        g.status = VERSION
                        g.message = f"This profile builds {have} only, and no update was found in the files you added."
                    else:
                        g.note = f"This profile builds {have}: the update must be among the files. The builder will check."
            if g.status == READY:
                pack, ver = _built_info(app, Path(g.out_dir))
                g.built_version = ver
                if pack and ver >= 0:
                    newest = g.chosen_update if g.chosen_update is not None else g.update_version
                    if newest is not None and ver < newest:
                        g.status, g.message = STALE, f"Built at v{ver}; v{newest} is available."
                    else:
                        g.status, g.message = BUILT, f"Already built (v{ver}) in {g.out_dir}"
        games.append(g)
    return games, unidentified


def default_selected(g: GameEntry):
    return g.status in DEFAULT_ON


def scan(sources, catalog, nup_dir="", any_version=False, importer=None, keys=None, cancel=None, cache_path=None):
    exts = catalog.exts if catalog else (".nsp", ".xci", ".nsz", ".xcz")
    files = collect(sources, exts, cancel)
    ran = probe_files(files, importer, keys, cache_path, cancel)
    return evaluate(files, catalog, nup_dir, any_version, ran)
