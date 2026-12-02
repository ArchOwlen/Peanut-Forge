"""Where Peanut Forge keeps things. Everything private lives under the XDG data/config dirs
(inside the Flatpak sandbox these are ~/.var/app/<id>/...)."""
import os
from pathlib import Path


def _xdg(var, fallback):
    return Path(os.environ.get(var) or Path.home() / fallback)


APP_DIRNAME = "peanut-forge"


def data_dir() -> Path:
    p = _xdg("XDG_DATA_HOME", ".local/share") / APP_DIRNAME
    p.mkdir(parents=True, exist_ok=True)
    return p


def config_dir() -> Path:
    p = _xdg("XDG_CONFIG_HOME", ".config") / APP_DIRNAME
    p.mkdir(parents=True, exist_ok=True)
    return p


def source_dir() -> Path:
    """Where imported Peanuts source trees are extracted."""
    p = data_dir() / "source"
    p.mkdir(parents=True, exist_ok=True)
    return p


def tools_dir() -> Path:
    """Managed toolchain: micromamba, the packer env, .NET SDK, platform-tools."""
    p = data_dir() / "tools"
    p.mkdir(parents=True, exist_ok=True)
    return p


def keys_store() -> Path:
    p = data_dir() / "keys"
    p.mkdir(parents=True, exist_ok=True)
    os.chmod(p, 0o700)
    return p


def default_workspace() -> Path:
    return Path.home() / "PeanutForge"
