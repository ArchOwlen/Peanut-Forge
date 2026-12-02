"""Run a child process with line streaming and a clean cancel. No GTK in here: callbacks come from a worker
thread and the UI layer marshals them with GLib.idle_add."""
import os
import signal
import subprocess
import threading
import time


class Job:
    def __init__(self, cmd, env=None, cwd=None, on_line=None, on_done=None, name=""):
        self.cmd = [str(c) for c in cmd]
        self.env = env
        self.cwd = cwd
        self.on_line = on_line or (lambda line: None)
        self.on_done = on_done or (lambda rc: None)
        self.name = name or os.path.basename(self.cmd[0])
        self.proc = None
        self.returncode = None
        self.cancelled = False
        self.started = None
        self.finished = None
        self._thread = None

    def start(self):
        self.started = time.monotonic()
        self._thread = threading.Thread(target=self._run, daemon=True, name=f"job-{self.name}")
        self._thread.start()
        return self

    def _run(self):
        try:
            self.proc = subprocess.Popen(
                self.cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                env=self.env, cwd=self.cwd, text=True, encoding="utf-8", errors="replace",
                bufsize=1, start_new_session=True)
        except OSError as e:
            self.on_line(f"[RED] cannot start {self.cmd[0]}: {e}")
            self.returncode = 127
            self.finished = time.monotonic()
            self.on_done(127)
            return
        buf = ""
        # carriage-return progress bars (adb push, curl) arrive without newlines: split on \r too
        for chunk in iter(lambda: self.proc.stdout.read(1), ""):
            if chunk in "\r\n":
                if buf:
                    self.on_line(buf)
                    buf = ""
            else:
                buf += chunk
        if buf:
            self.on_line(buf)
        self.proc.stdout.close()
        self.returncode = self.proc.wait()
        self.finished = time.monotonic()
        self.on_done(self.returncode)

    @property
    def running(self):
        return self._thread is not None and self._thread.is_alive()

    def cancel(self, grace=5.0):
        """SIGTERM the whole process group, SIGKILL after `grace` seconds."""
        self.cancelled = True
        p = self.proc
        if not p or p.poll() is not None:
            return

        def killer():
            try:
                os.killpg(p.pid, signal.SIGTERM)
            except (ProcessLookupError, PermissionError):
                return
            t0 = time.monotonic()
            while p.poll() is None and time.monotonic() - t0 < grace:
                time.sleep(0.1)
            if p.poll() is None:
                try:
                    os.killpg(p.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass

        threading.Thread(target=killer, daemon=True).start()

    def join(self, timeout=None):
        if self._thread:
            self._thread.join(timeout)
        return self.returncode


def run_capture(cmd, env=None, timeout=30):
    """Quick synchronous command: (returncode, combined output). Never raises on a missing program."""
    try:
        r = subprocess.run([str(c) for c in cmd], capture_output=True, text=True, env=env, timeout=timeout,
                           stdin=subprocess.DEVNULL, errors="replace")
        return r.returncode, (r.stdout or "") + (r.stderr or "")
    except FileNotFoundError:
        return 127, f"{cmd[0]}: not found"
    except subprocess.TimeoutExpired:
        return 124, f"{cmd[0]}: timed out after {timeout}s"
    except OSError as e:
        return 126, str(e)
