"""Game file handling: what a path is, a best guess at its role, and import of prod.keys."""
import os
import re
import shutil
from pathlib import Path

from . import paths

EXTS = {".nsp", ".xci", ".nsz", ".xcz", ".nup"}
TID = re.compile(r"\[([0-9A-Fa-f]{16})\]")
VER = re.compile(r"\[v(\d+)\]")


def kind_of(path) -> str:
    """'file' (an importable container), 'dump' (a dump folder), 'folder' (a folder of containers), or 'unknown'."""
    p = Path(path)
    if p.is_file():
        return "file" if p.suffix.lower() in EXTS else "unknown"
    if p.is_dir():
        if (p / "base").is_dir() or (p / "base" / "exefs").is_dir():
            return "dump"
        try:
            if any(c.suffix.lower() in EXTS for c in p.iterdir() if c.is_file()):
                return "folder"
        except OSError:
            pass
    return "unknown"


def guess_role(path) -> str:
    """base / update / dlc, from the title ID (Switch conventions) and the file name. Only a hint: the builder's
    probe reads the real thing."""
    name = Path(path).name
    low = name.lower()
    m = TID.search(name)
    if m:
        tid = m.group(1).upper()
        tail = int(tid[-3:], 16)
        if tail == 0x800:
            return "update"
        if tail == 0x000:
            # base IDs end in 000 with an even 13th hex digit; an add-on's 13th digit is odd
            return "base" if int(tid[-4], 16) % 2 == 0 else "dlc"
        return "dlc"
    if VER.search(name) and "base" not in low:
        return "update"
    if "update" in low or "upd" in low or re.search(r"\bv\d{4,}\b", low):
        return "update"
    if "dlc" in low or "addon" in low or "add-on" in low:
        return "dlc"
    return "base"


def human_size(n: int) -> str:
    n = float(n)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if n < 1024 or unit == "TiB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024


def size_of(path, limit=20000) -> int:
    p = Path(path)
    if p.is_file():
        return p.stat().st_size
    total = 0
    seen = 0
    for root, _dirs, files in os.walk(p):
        for f in files:
            try:
                total += os.lstat(os.path.join(root, f)).st_size
            except OSError:
                pass
            seen += 1
            if seen >= limit:
                return total
    return total


def looks_like_keys(path) -> bool:
    """prod.keys is plain text lines of 'name = hexdigits'."""
    try:
        with open(path, "rb") as fh:
            head = fh.read(65536).decode("utf-8", "replace")
    except OSError:
        return False
    lines = [l for l in head.splitlines() if l.strip() and not l.lstrip().startswith(("#", ";"))]
    if not lines:
        return False
    good = sum(1 for l in lines if re.fullmatch(r"\s*[a-z0-9_]+\s*=\s*[0-9a-fA-F]+\s*", l))
    return good >= max(1, int(len(lines) * 0.8)) and any(l.strip().startswith(("master_key", "header_key", "aes_kek")) for l in lines)


def store_keys(src) -> Path:
    """Copy prod.keys into the app's private folder (mode 0600) and return the copy's path. The content is never
    read into the UI, logged or placed on a command line (the builder gets the path)."""
    src = Path(src)
    if not looks_like_keys(src):
        raise ValueError("this does not look like a prod.keys file")
    dest = paths.keys_store() / "prod.keys"
    tmp = dest.with_suffix(".tmp")
    shutil.copyfile(src, tmp)
    os.chmod(tmp, 0o600)
    os.replace(tmp, dest)
    return dest


def forget_keys() -> None:
    try:
        (paths.keys_store() / "prod.keys").unlink()
    except FileNotFoundError:
        pass
