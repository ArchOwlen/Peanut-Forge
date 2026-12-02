"""adb (wireless debugging included) and Peanut's ADB control (peanuts/docs/CONTROL.md)."""
import json
import re
import shlex
import subprocess
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from .runner import run_capture

CTL_ACTIVITY = "dev.peanuts.ctl.Command"
HOSTPORT = re.compile(r"^[\w.\-\[\]:]+:\d{2,5}$")


@dataclass
class Device:
    serial: str
    state: str
    model: str = ""
    transport: str = ""

    @property
    def wireless(self):
        return ":" in self.serial or "_adb-tls" in self.serial

    @property
    def usable(self):
        return self.state == "device"

    @property
    def title(self):
        return self.model.replace("_", " ") or self.serial


@dataclass
class MdnsService:
    name: str
    kind: str        # 'pair' | 'connect'
    hostport: str


@dataclass
class CtlResult:
    ok: object = None            # True / False / None (pending or timeout)
    error: str = ""
    message: str = ""
    data: dict = field(default_factory=dict)
    token: str = ""
    raw: dict = field(default_factory=dict)

    @property
    def summary(self):
        if self.ok:
            return self.message or "ok"
        return self.message or self.error or "no answer"


def valid_hostport(s: str) -> bool:
    return bool(HOSTPORT.match(s.strip()))


def parse_devices(text: str):
    out = []
    for line in text.splitlines()[1:]:
        line = line.strip()
        if not line or line.startswith("*"):
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        info = dict(p.split(":", 1) for p in parts[2:] if ":" in p)
        out.append(Device(parts[0], parts[1], info.get("model", ""), info.get("transport_id", "")))
    return out


def parse_mdns(text: str):
    out = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 3 or "_adb-tls" not in line:
            continue
        kind = "pair" if "_adb-tls-pairing" in parts[1] else "connect" if "_adb-tls-connect" in parts[1] else ""
        if kind and valid_hostport(parts[-1]):
            out.append(MdnsService(parts[0], kind, parts[-1]))
    return out


class Adb:
    def __init__(self, binary, env=None):
        self.binary = str(binary) if binary else ""
        self.env = env

    @property
    def available(self):
        return bool(self.binary)

    def run(self, args, serial=None, timeout=30, stdin=None):
        if not self.binary:
            return 127, "adb is not installed (Setup page)"
        cmd = [self.binary] + (["-s", serial] if serial else []) + [str(a) for a in args]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, env=self.env, timeout=timeout,
                               input=stdin, stdin=None if stdin is not None else subprocess.DEVNULL, errors="replace")
            return r.returncode, ((r.stdout or "") + (r.stderr or "")).strip()
        except subprocess.TimeoutExpired:
            return 124, f"adb {' '.join(map(str, args))}: timed out after {timeout}s"
        except OSError as e:
            return 126, str(e)

    def shell(self, serial, parts, timeout=30):
        """parts: a list (quoted for the device shell) or a ready string."""
        cmd = parts if isinstance(parts, str) else " ".join(shlex.quote(str(p)) for p in parts)
        return self.run(["shell", cmd], serial=serial, timeout=timeout)

    def start_server(self):
        return self.run(["start-server"], timeout=30)

    def devices(self):
        rc, out = self.run(["devices", "-l"], timeout=20)
        return parse_devices(out) if rc == 0 else []

    def pair(self, hostport, code):
        """Wireless debugging pairing. The code goes in on stdin, not argv."""
        if not valid_hostport(hostport):
            return False, "Enter the pairing address as host:port (shown on the phone's pairing dialog)."
        code = code.strip()
        if not re.fullmatch(r"\d{6}", code):
            return False, "The pairing code is 6 digits."
        rc, out = self.run(["pair", hostport.strip()], timeout=40, stdin=code + "\n")
        ok = rc == 0 and "successfully paired" in out.lower()
        return ok, out.replace("Enter pairing code:", "").strip() or ("Paired." if ok else "Pairing failed.")

    def connect(self, hostport):
        if not valid_hostport(hostport):
            return False, "Enter the connect address as host:port (the one on the Wireless debugging screen)."
        rc, out = self.run(["connect", hostport.strip()], timeout=25)
        low = out.lower()
        ok = rc == 0 and ("connected to" in low) and "cannot" not in low and "failed" not in low
        return ok, out

    def disconnect(self, hostport=""):
        return self.run(["disconnect"] + ([hostport] if hostport else []), timeout=15)

    def mdns(self):
        rc, out = self.run(["mdns", "services"], timeout=15)
        return parse_mdns(out) if rc == 0 else []

    def model(self, serial):
        rc, out = self.shell(serial, ["getprop", "ro.product.model"], timeout=10)
        return out.strip() if rc == 0 else ""

    def packages(self, serial, prefix="dev.nxnative.android"):
        rc, out = self.shell(serial, ["pm", "list", "packages", prefix], timeout=15)
        if rc != 0:
            return []
        return [l.split(":", 1)[1].strip() for l in out.splitlines() if l.startswith("package:")]


class PeanutCtl:
    """Peanut's ADB control: one `am start` per command, answers read from ctl/status.json."""

    def __init__(self, adb: Adb, serial: str, package: str):
        self.adb, self.serial, self.package = adb, serial, package

    @property
    def status_path(self):
        return f"/sdcard/Android/data/{self.package}/files/ctl/status.json"

    def read_status(self):
        rc, out = self.adb.shell(self.serial, ["cat", self.status_path], timeout=15)
        if rc != 0 or not out.strip().startswith("{"):
            return None
        try:
            return json.loads(out)
        except ValueError:
            return None

    def build_args(self, cmd, args, token):
        parts = ["am", "start", "-n", f"{self.package}/{CTL_ACTIVITY}", "-e", "cmd", cmd]
        for k, v in args.items():
            if v is None:
                continue
            if isinstance(v, bool):
                v = "true" if v else "false"
            parts += ["-e", str(k), str(v)]
        parts += ["-e", "id", token]
        return parts

    def send(self, cmd, args=None, wait=True, timeout=20.0, poll=0.5):
        token = "pf" + uuid.uuid4().hex[:8]
        parts = self.build_args(cmd, args or {}, token)
        rc, out = self.adb.shell(self.serial, parts, timeout=20)
        low = out.lower()
        if rc != 0 or "error:" in low or "exception" in low or "does not exist" in low:
            msg = out.strip().splitlines()[-1] if out.strip() else "adb shell failed"
            if "securityexception" in low or "permission denial" in low:
                msg = "The phone refused the command (needs adb's shell permission, DUMP). Is this a wireless-debugging connection?"
            elif "does not exist" in low or "unable to resolve" in low:
                msg = f"{self.package} is not installed or is too old to have ADB control."
            return CtlResult(False, "adb", msg, token=token)
        if not wait:
            return CtlResult(None, "", "sent", token=token)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            st = self.read_status()
            if st:
                lr = st.get("last_result") or {}
                if lr.get("id") == token and not lr.get("pending"):
                    return CtlResult(lr.get("ok"), lr.get("error") or "", lr.get("message") or "",
                                     lr.get("data") or {}, token, lr)
            time.sleep(poll)
        return CtlResult(None, "timeout", "The app did not answer in time.", token=token)

    # ---- named commands ------------------------------------------------------------------------------------
    def status(self):
        r = self.send("status", timeout=15)
        return self.read_status() if r.ok else None

    def scan(self):
        return self.send("scan")

    def nav_game(self, title_id, tab="game"):
        return self.send("nav", {"to": "game", "title_id": title_id, "tab": tab})

    def nav_home(self, find=""):
        return self.send("nav", {"to": "home", "find": find or None})

    def build_on_device(self, title_id):
        return self.send("build", {"title_id": title_id})

    def play(self, title_id):
        return self.send("play", {"title_id": title_id})

    def stop_game(self):
        return self.send("game", {"do": "stop", "confirm": True})

    def game_control(self, do, value=None):
        return self.send("game", {"do": do, "value": value})

    def set_setting(self, key, value, title_id=None):
        return self.send("set", {"key": key, "value": value, "title_id": title_id})


def library_row(status, title_id):
    if not status:
        return None
    for row in status.get("library") or []:
        if str(row.get("title_id", "")).upper() == title_id.upper():
            return row
    return None


def pack_title_id(pack_dir):
    """The title ID a pack was made for (pack.tsv's title_id row), or ''."""
    try:
        for line in (Path(pack_dir) / "pack.tsv").read_text("utf-8", "replace").splitlines():
            k, _, v = line.partition("\t")
            if k == "title_id" and re.fullmatch(r"[0-9A-Fa-f]{16}", v.strip()):
                return v.strip().upper()
    except OSError:
        pass
    m = re.search(r"([0-9A-Fa-f]{16})-work", str(pack_dir))
    return m.group(1).upper() if m else ""
