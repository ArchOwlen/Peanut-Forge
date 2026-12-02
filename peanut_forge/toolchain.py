"""Finds and installs what the Peanuts builder needs on Linux.

BUILDER.md asks for: Python 3.14 with the packer packages (android/environment.yml), cmake + gcc + zlib headers for
the importer, the .NET SDK 10.0.114 for the desktop shader translator, and adb. Each is detected (system first,
then the managed copy under the app's data dir) and can be installed into the managed folder, so nothing needs root
and the Flatpak sandbox stays closed.
"""
import json
import os
import platform
import shutil
import stat
import sys
import tarfile
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path

from . import paths
from .runner import run_capture

DOTNET_SDK_VERSION = "10.0.114"
MICROMAMBA_URL = "https://github.com/mamba-org/micromamba-releases/releases/latest/download/micromamba-{plat}"
PLATFORM_TOOLS_URL = "https://dl.google.com/android/repository/platform-tools-latest-linux.zip"
DOTNET_INSTALL_URL = "https://dot.net/v1/dotnet-install.sh"
PACKER_MODULES = ("capstone", "lz4", "zbic")   # zstd is compression.zstd in the 3.14 standard library


@dataclass
class Tool:
    key: str
    title: str
    ok: bool
    detail: str
    path: str = ""
    installable: bool = True


def _is_exec(p) -> bool:
    return p is not None and os.path.isfile(p) and os.access(p, os.X_OK)


def _plat():
    m = platform.machine().lower()
    return "linux-aarch64" if m in ("aarch64", "arm64") else "linux-64"


class Toolchain:
    def __init__(self, settings):
        self.s = settings
        self.root = paths.tools_dir()

    # ---- locations ----------------------------------------------------------------------------------------
    @property
    def mamba_bin(self) -> Path:
        return self.root / "bin" / "micromamba"

    @property
    def env_dir(self) -> Path:
        return self.root / "packer-env"

    @property
    def platform_tools(self) -> Path:
        return self.root / "platform-tools"

    @property
    def dotnet_dir(self) -> Path:
        return self.root / "dotnet"

    # ---- python -------------------------------------------------------------------------------------------
    def packer_python(self):
        cands = []
        if self.s.python_override:
            cands.append(self.s.python_override)
        cands.append(str(self.env_dir / "bin" / "python"))
        if os.environ.get("PEANUTS_PYTHON"):
            cands.append(os.environ["PEANUTS_PYTHON"])
        for name in ("python3.14", "python3"):
            w = shutil.which(name)
            if w:
                cands.append(w)
        for c in cands:
            if _is_exec(c):
                ver = self.python_version(c)
                if ver and ver >= (3, 14):
                    return c
        return None

    @staticmethod
    def python_version(py):
        rc, out = run_capture([py, "-c", "import sys;print('%d.%d'%sys.version_info[:2])"], timeout=15)
        if rc != 0:
            return None
        try:
            a, b = out.strip().split(".")
            return int(a), int(b)
        except ValueError:
            return None

    def missing_modules(self, py):
        code = ("import importlib.util as u\n"
                "miss=[m for m in %r if u.find_spec(m) is None]\n"
                "try:\n import compression.zstd\nexcept Exception:\n miss.append('zstd (Python 3.14 compression.zstd)')\n"
                "print(' '.join(miss))" % (PACKER_MODULES,))
        rc, out = run_capture([py, "-c", code], timeout=30)
        if rc != 0:
            return list(PACKER_MODULES)
        return out.split()

    # ---- other tools --------------------------------------------------------------------------------------
    def adb(self):
        for c in (self.s.adb_override, str(self.platform_tools / "adb"), shutil.which("adb")):
            if c and _is_exec(c):
                return c
        return None

    def dotnet_sdk(self):
        for c in (os.environ.get("PEANUTS_DOTNET_SDK"), str(self.dotnet_dir / "dotnet")):
            if c and _is_exec(c):
                rc, out = run_capture([c, "--list-sdks"], timeout=20)
                if rc == 0 and any(l.startswith("10.") for l in out.splitlines()):
                    return c
        w = shutil.which("dotnet")
        if w:
            rc, out = run_capture([w, "--list-sdks"], timeout=20)
            if rc == 0 and any(l.startswith("10.") for l in out.splitlines()):
                return w
        return None

    def compiler(self):
        for name in ("x86_64-conda-linux-gnu-cc", "aarch64-conda-linux-gnu-cc"):
            p = self.env_dir / "bin" / name
            if _is_exec(p):
                return str(p)
        return shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")

    def cmake(self):
        p = self.env_dir / "bin" / "cmake"
        return str(p) if _is_exec(p) else shutil.which("cmake")

    def zlib_headers(self) -> bool:
        return (self.env_dir / "include" / "zlib.h").is_file() or Path("/usr/include/zlib.h").is_file() or \
            Path("/usr/include/x86_64-linux-gnu/zlib.h").is_file()

    # ---- status -------------------------------------------------------------------------------------------
    def status(self):
        out = []
        py = self.packer_python()
        if py:
            miss = self.missing_modules(py)
            if miss:
                out.append(Tool("python", "Packer environment", False,
                                f"Python found, packages missing: {', '.join(miss)}", py))
            else:
                v = self.python_version(py)
                out.append(Tool("python", "Packer environment", True, f"Python {v[0]}.{v[1]} with the packer packages", py))
        else:
            out.append(Tool("python", "Packer environment", False, "Python 3.14 with capstone, lz4, zbic is needed"))
        cc, cm, zh = self.compiler(), self.cmake(), self.zlib_headers()
        if cc and cm and zh:
            out.append(Tool("build", "Importer build tools", True, "cmake, a C/C++ compiler and zlib headers", cm))
        else:
            need = [n for n, ok in (("cmake", cm), ("a compiler", cc), ("zlib headers", zh)) if not ok]
            out.append(Tool("build", "Importer build tools", False, "Missing: " + ", ".join(need)))
        dn = self.dotnet_sdk()
        out.append(Tool("dotnet", "Shader translator (.NET SDK)", bool(dn),
                        f".NET SDK 10 at {dn}" if dn else f"The .NET SDK {DOTNET_SDK_VERSION} builds the shader translator once", dn or ""))
        ad = self.adb()
        out.append(Tool("adb", "Android platform-tools", bool(ad),
                        f"adb at {ad}" if ad else "adb is needed for wireless debugging and pushing", ad or ""))
        return out

    def ready_to_build(self):
        st = {t.key: t for t in self.status()}
        return st["python"].ok and st["build"].ok

    # ---- the importer (probe reads real versions; the builder uses the same binary) -----------------------------
    @staticmethod
    def importer_path(root):
        return Path(root) / "peanuts" / ".build" / "nximport" / "nximport_cli"

    def build_importer(self, root, timeout=1800):
        """Build nximport_cli the way peanuts_build.py does. Returns (ok, output)."""
        src, out = Path(root) / "dm" / "peanuts" / "import", Path(root) / "peanuts" / ".build" / "nximport"
        cmake = self.cmake()
        if not cmake or not src.is_dir():
            return False, "cmake or the importer sources are missing"
        env = self.process_env()
        log = ""
        for cmd in ([cmake, "-S", str(src), "-B", str(out), "-DCMAKE_BUILD_TYPE=Release"],
                    [cmake, "--build", str(out), "--target", "nximport_cli", "--config", "Release"]):
            rc, txt = run_capture(cmd, env=env, timeout=timeout)
            log += txt
            if rc != 0:
                return False, log[-2000:]
        return self.importer_path(root).is_file(), log[-500:]

    # ---- environment for child processes ------------------------------------------------------------------
    def process_env(self):
        env = dict(os.environ)
        env.update(PYTHONUTF8="1", PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
        parts = []
        eb = self.env_dir / "bin"
        if eb.is_dir():
            parts.append(str(eb))
        if self.platform_tools.is_dir():
            parts.append(str(self.platform_tools))
        if self.s.adb_override:
            parts.append(str(Path(self.s.adb_override).parent))
        if self.dotnet_dir.is_dir():
            parts.append(str(self.dotnet_dir))
        env["PATH"] = os.pathsep.join(parts + [env.get("PATH", "")])
        if self.s.keys_path:
            env["NX_KEYS"] = self.s.keys_path
        sdk = self.dotnet_sdk()
        if sdk:
            env["PEANUTS_DOTNET_SDK"] = sdk
        py = self.packer_python()
        if py:
            env["PEANUTS_PYTHON"] = py
        inc, lib = self.env_dir / "include", self.env_dir / "lib"
        if (inc / "zlib.h").is_file():
            env["CPATH"] = str(inc) + (os.pathsep + env["CPATH"] if env.get("CPATH") else "")
            env["LIBRARY_PATH"] = str(lib) + (os.pathsep + env["LIBRARY_PATH"] if env.get("LIBRARY_PATH") else "")
            env["CMAKE_PREFIX_PATH"] = str(self.env_dir)
        cc = self.compiler()
        if cc and cc.startswith(str(self.env_dir)):
            env["CC"] = cc
            env["CXX"] = cc.replace("-cc", "-c++")
        return env

    # ---- installers (called on a worker thread; `log` takes a line, `progress` a 0..1 fraction) -----------------
    def _download(self, url, dest: Path, log, progress=None):
        log(f"downloading {url}")
        req = urllib.request.Request(url, headers={"User-Agent": "peanut-forge"})
        with urllib.request.urlopen(req, timeout=60) as r, open(dest, "wb") as out:
            total = int(r.headers.get("Content-Length") or 0)
            done = 0
            while True:
                chunk = r.read(256 * 1024)
                if not chunk:
                    break
                out.write(chunk)
                done += len(chunk)
                if progress and total:
                    progress(done / total)
        return dest

    def install_micromamba(self, log, progress=None):
        if _is_exec(self.mamba_bin):
            return self.mamba_bin
        self.mamba_bin.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.mamba_bin.with_suffix(".part")
        self._download(MICROMAMBA_URL.format(plat=_plat()), tmp, log, progress)
        tmp.chmod(tmp.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        os.replace(tmp, self.mamba_bin)
        return self.mamba_bin

    def _mamba_env(self):
        env = dict(os.environ)
        env["MAMBA_ROOT_PREFIX"] = str(self.root / "mamba")
        env.pop("CONDA_PREFIX", None)
        return env

    def install_packer_env(self, source_root, job_runner):
        """Create the packer environment from android/environment.yml. job_runner(cmd, env) runs a command and
        returns its exit code (streaming its output to the UI)."""
        yml = Path(source_root) / "android" / "environment.yml"
        if not yml.is_file():
            raise FileNotFoundError(f"{yml} not found: import the Peanuts source first")
        if self.env_dir.exists() and not (self.env_dir / "bin" / "python").exists():
            shutil.rmtree(self.env_dir, ignore_errors=True)
        verb = ["install", "-y", "-p", str(self.env_dir), "-f", str(yml)] if (self.env_dir / "bin" / "python").exists() \
            else ["create", "-y", "-p", str(self.env_dir), "-f", str(yml)]
        return job_runner([str(self.mamba_bin), *verb], self._mamba_env())

    def install_build_tools(self, job_runner):
        """cmake, make, compilers and zlib into the managed env; plain cc/gcc/c++ names point at the prefixed ones."""
        rc = job_runner([str(self.mamba_bin), "install", "-y", "-p", str(self.env_dir), "-c", "conda-forge",
                         "cmake", "make", "c-compiler", "cxx-compiler", "zlib"], self._mamba_env())
        if rc == 0:
            self.link_compilers()
        return rc

    def link_compilers(self):
        b = self.env_dir / "bin"
        for pre in ("x86_64-conda-linux-gnu", "aarch64-conda-linux-gnu"):
            for short, long in (("cc", "cc"), ("gcc", "gcc"), ("c++", "c++"), ("g++", "g++")):
                src, dst = b / f"{pre}-{long}", b / short
                if src.exists() and not dst.exists():
                    try:
                        dst.symlink_to(src.name)
                    except OSError:
                        pass

    def install_platform_tools(self, log, progress=None):
        if platform.machine().lower() not in ("x86_64", "amd64"):
            raise RuntimeError("Google ships Linux platform-tools for x86-64 only: install adb with your package "
                               "manager, or pick it in Advanced settings")
        tmp = self.root / "platform-tools.zip"
        self._download(PLATFORM_TOOLS_URL, tmp, log, progress)
        dest_tmp = self.root / "platform-tools.new"
        shutil.rmtree(dest_tmp, ignore_errors=True)
        with zipfile.ZipFile(tmp) as z:
            z.extractall(dest_tmp)
        inner = dest_tmp / "platform-tools"
        for exe in ("adb", "fastboot"):
            p = inner / exe
            if p.exists():
                p.chmod(0o755)
        shutil.rmtree(self.platform_tools, ignore_errors=True)
        os.replace(inner, self.platform_tools)
        shutil.rmtree(dest_tmp, ignore_errors=True)
        tmp.unlink(missing_ok=True)
        log(f"adb installed at {self.platform_tools / 'adb'}")

    def install_dotnet_sdk(self, job_runner, log):
        script = self.root / "dotnet-install.sh"
        self._download(DOTNET_INSTALL_URL, script, log)
        script.chmod(0o755)
        return job_runner(["bash", str(script), "--version", DOTNET_SDK_VERSION, "--install-dir", str(self.dotnet_dir),
                           "--no-path"], dict(os.environ))
