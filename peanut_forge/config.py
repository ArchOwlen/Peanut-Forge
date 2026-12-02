"""Persistent settings (JSON). Keys themselves are never stored here: only the path of the private copy."""
import json
import os
from dataclasses import dataclass, field, asdict, fields
from pathlib import Path

from . import paths

DEFAULT_PACKAGE = "dev.nxnative.android.peanuts"
KNOWN_PACKAGES = ["dev.nxnative.android.peanuts", "dev.nxnative.android.peanutsdev"]


@dataclass
class GameInput:
    path: str
    role: str = "auto"          # auto | base | update | dlc  (informational: the builder's probe decides)

    @property
    def name(self):
        return Path(self.path).name


@dataclass
class Settings:
    source_root: str = ""                 # extracted Peanuts source tree
    keys_path: str = ""                   # private copy of prod.keys
    inputs: list = field(default_factory=list)   # list of GameInput dicts
    selection: dict = field(default_factory=dict)   # application ID -> chosen in the batch list
    update_version: str = ""              # empty: highest
    nup_dir: str = ""                     # empty: beside the first input (builder default)
    force_nup: bool = False
    any_version: bool = False
    pack_jobs: int = 0                    # pack_android.py -j (0: builder default)
    shader_jobs: int = 0                  # pack_android.py -J (0: builder default)
    extra_pack_args: str = ""
    # device
    push_after_build: bool = True
    device_serial: str = ""               # adb serial (host:port for wireless)
    device_dest: str = ""                 # empty: builder default (/sdcard/Peanut Roms/<game>)
    peanut_package: str = DEFAULT_PACKAGE
    rescan_after_push: bool = True
    # last finished build (so "Push" works later)
    last_pack_dir: str = ""
    last_game: str = ""
    # toolchain overrides
    python_override: str = ""
    adb_override: str = ""

    def game_inputs(self):
        out = []
        for d in self.inputs:
            if isinstance(d, GameInput):
                out.append(d)
            elif isinstance(d, dict):
                out.append(GameInput(**{k: v for k, v in d.items() if k in ("path", "role")}))
        return out


def _file() -> Path:
    return paths.config_dir() / "settings.json"


def load() -> Settings:
    s = Settings()
    try:
        raw = json.loads(_file().read_text("utf-8"))
    except (OSError, ValueError):
        return s
    known = {f.name for f in fields(Settings)}
    for k, v in raw.items():
        if k in known:
            setattr(s, k, v)
    s.inputs = [asdict(i) if isinstance(i, GameInput) else i for i in s.inputs]
    return s


def save(s: Settings) -> None:
    data = asdict(s)
    tmp = _file().with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2), "utf-8")
    os.replace(tmp, _file())
