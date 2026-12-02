"""Importing the Peanuts source zip: safe extraction, root detection, version, docs lookup."""
import os
import shutil
import stat
import zipfile
from pathlib import Path

MARKER = Path("peanuts/scripts/peanuts_build.py")


class SourceError(Exception):
    pass


def find_root(base: Path):
    """The folder that holds peanuts/scripts/peanuts_build.py: base itself or one level below it."""
    base = Path(base)
    if (base / MARKER).is_file():
        return base
    try:
        for child in sorted(base.iterdir()):
            if child.is_dir() and (child / MARKER).is_file():
                return child
    except OSError:
        pass
    return None


def read_version(root: Path) -> str:
    try:
        return (Path(root) / "peanuts/VERSION").read_text("utf-8").strip()
    except OSError:
        return "unknown"


def docs(root: Path) -> dict:
    """Doc files the app points at (only those that exist)."""
    root = Path(root)
    want = {
        "Builder guide": "peanuts/docs/BUILDER.md",
        "ADB control": "peanuts/docs/CONTROL.md",
        "Add a new game": "peanuts/docs/NEW-GAME.md",
        "FAQ": "peanuts/docs/FAQ.md",
    }
    return {k: root / v for k, v in want.items() if (root / v).is_file()}


def _check_member(info: zipfile.ZipInfo, dest: Path) -> Path:
    name = info.filename
    if name.startswith(("/", "\\")) or ".." in Path(name.replace("\\", "/")).parts:
        raise SourceError(f"unsafe path in zip: {name!r}")
    target = (dest / name).resolve()
    if dest.resolve() not in target.parents and target != dest.resolve():
        raise SourceError(f"path escapes the target folder: {name!r}")
    return target


def _is_symlink(info):
    return stat.S_ISLNK(info.external_attr >> 16)


def _safe_link(link: Path, target: str, root: Path) -> bool:
    """A symlink is kept only when its target is relative and, resolved from the link's own folder, stays inside
    the extracted tree. (The Peanuts source ships CLAUDE.md -> AGENTS.md style links.)"""
    if not target or target.startswith(("/", "\\")) or "\x00" in target:
        return False
    resolved = (link.parent / target).resolve()
    root = root.resolve()
    return resolved == root or root in resolved.parents


def import_zip(zip_path, dest_parent: Path, progress=None, warnings=None) -> Path:
    """Extract the zip into dest_parent/<zip stem> (replacing a previous import of the same name), return the
    source root. progress(done, total) is called per member; skipped links are described in `warnings`. Raises SourceError."""
    zip_path, dest_parent = Path(zip_path), Path(dest_parent)
    if not zipfile.is_zipfile(zip_path):
        raise SourceError(f"{zip_path.name} is not a zip file")
    stem = zip_path.stem
    final = dest_parent / stem
    tmp = dest_parent / (stem + ".importing")
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    try:
        with zipfile.ZipFile(zip_path) as z:
            members = z.infolist()
            total = len(members)
            for i, info in enumerate(members, 1):
                target = _check_member(info, tmp)
                if _is_symlink(info):
                    link_to = z.read(info).decode("utf-8", "replace")
                    target.parent.mkdir(parents=True, exist_ok=True)
                    if _safe_link(target, link_to, tmp):
                        try:
                            os.symlink(link_to, target)
                        except OSError as e:
                            if warnings is not None:
                                warnings.append(f"{info.filename}: link not created ({e})")
                    elif warnings is not None:
                        warnings.append(f"{info.filename}: link to {link_to!r} points outside the source and was skipped")
                    continue
                if info.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with z.open(info) as src, open(target, "wb") as out:
                        shutil.copyfileobj(src, out, 1024 * 1024)
                    if (info.external_attr >> 16) & 0o111:
                        os.chmod(target, 0o755)
                if progress and (i % 50 == 0 or i == total):
                    progress(i, total)
        root = find_root(tmp)
        if root is None:
            raise SourceError("this zip is not a Peanuts source tree (peanuts/scripts/peanuts_build.py is missing)")
        shutil.rmtree(final, ignore_errors=True)
        os.replace(tmp, final)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    return find_root(final)
