"""Build -> push -> rescan, as one cancellable pipeline. No GTK: callbacks fire on worker threads."""
import threading
from pathlib import Path

from . import adb as adbmod
from .builder import (BuildRequest, BuildState, push_command, find_game_artifact, device_folder)
from .runner import Job

DEVICE_ROOT = "/sdcard/Peanut Roms"


class Pipeline:
    def __init__(self, settings, toolchain, on_line, on_state, on_finish, inputs=None, update=None):
        self.s, self.tc = settings, toolchain
        self.inputs = inputs            # paths for this run (None: the settings' inputs)
        self.update = update            # None: the settings' update version
        self.on_line, self.on_state, self.on_finish = on_line, on_state, on_finish
        self.state = BuildState()
        self.job = None
        self.cancelled = False
        self.push_planned = False
        self.running = False
        self.result_note = ""

    # ---- build ------------------------------------------------------------------------------------------------
    def request(self, dry_run=False):
        s = self.s
        return BuildRequest(
            python=self.tc.packer_python() or "", source_root=s.source_root,
            inputs=list(self.inputs) if self.inputs is not None else [i.path for i in s.game_inputs()],
            keys=s.keys_path, update=s.update_version if self.update is None else self.update,
            nup_dir=s.nup_dir, force_nup=s.force_nup, any_version=s.any_version, pack_jobs=s.pack_jobs,
            shader_jobs=s.shader_jobs, extra_pack_args=s.extra_pack_args, dry_run=dry_run)

    def start(self, dry_run=False):
        req = self.request(dry_run)
        probs = req.problems()
        if probs:
            for p in probs:
                self.on_line(f"[RED] {p}")
            self.on_finish(False, probs[0])
            return False
        self.state = BuildState()
        self.cancelled = False
        self.running = True
        self.push_planned = bool(self.s.push_after_build and self.s.device_serial and not dry_run)
        cmd = req.command()
        self.on_line("+ " + " ".join(cmd))
        self.job = Job(cmd, env=self.tc.process_env(), on_line=self._build_line, on_done=self._build_done, name="builder")
        self.job.start()
        return True

    def _build_line(self, line):
        self.state.feed(line)
        self.on_line(line)
        self.on_state(self.state)

    def _build_done(self, rc):
        if self.cancelled:
            return self._finish(False, "Cancelled")
        if rc != 0:
            msg = self.state.errors[-1].replace("[RED] ", "") if self.state.errors else f"The builder stopped (exit code {rc})."
            return self._finish(False, msg)
        pack = self.state.pack_dir
        if pack:
            self.s.last_pack_dir = pack
        game = find_game_artifact(self.request().inputs, self.state.game)
        if game:
            self.s.last_game = str(game)
        if self.push_planned:
            if pack and game:
                return self.push(pack, game)
            self.state.build_done(False)
            self.on_state(self.state)
            return self._finish(False, "The build finished, but the pack or the game file could not be located for the push.")
        self.state.build_done(False)
        self.on_state(self.state)
        note = "Build finished."
        if self.s.push_after_build and not self.s.device_serial:
            note += " No device selected: connect one on the Device page and press Push."
        self._finish(True, note)

    # ---- push ---------------------------------------------------------------------------------------------------
    def push(self, pack_dir, game):
        """Copy pack + game to the selected device, then ask the app to rescan. Called after a build or on its own."""
        serial = self.s.device_serial
        if not serial:
            return self._finish(False, "Pick a device on the Device page first.")
        a = adbmod.Adb(self.tc.adb(), self.tc.process_env())
        if not any(d.serial == serial and d.usable for d in a.devices()):
            return self._finish(False, f"{serial} is not connected. Connect it on the Device page, then press Push.")
        game = Path(game)
        dest = self.s.device_dest.strip() or (DEVICE_ROOT if game.is_dir() else device_folder(game.stem))
        self.running = True
        self.state.stage, self.state.label = "push", "Copying to the device"
        self.on_state(self.state)
        cmd = push_command(self.tc.packer_python() or "python3", self.s.source_root, pack_dir, game, serial, dest)
        self.on_line("+ " + " ".join(cmd))
        self.job = Job(cmd, env=self.tc.process_env(), on_line=self._push_line,
                       on_done=lambda rc: self._push_done(rc, pack_dir), name="push")
        self.job.start()

    def _push_line(self, line):
        self.state.feed_push(line)
        self.on_line(line)
        self.on_state(self.state)

    def _push_done(self, rc, pack_dir):
        if self.cancelled:
            return self._finish(False, "Cancelled")
        if rc != 0:
            msg = self.state.errors[-1].replace("[RED] ", "") if self.state.errors else f"The push failed (exit code {rc})."
            return self._finish(False, msg)
        self.state.push_done()
        self.on_state(self.state)
        note = "Copied to the device."
        if self.s.rescan_after_push:
            note = self.rescan_note(pack_dir)
        self._finish(True, note)

    def rescan_note(self, pack_dir):
        a = adbmod.Adb(self.tc.adb(), self.tc.process_env())
        ctl = adbmod.PeanutCtl(a, self.s.device_serial, self.s.peanut_package)
        r = ctl.scan()
        self.on_line(f"[ctl] scan: {r.summary}")
        if not r.ok:
            return f"Copied to the device. Could not ask the app to rescan: {r.summary}"
        tid = adbmod.pack_title_id(pack_dir)
        st = ctl.status()
        row = adbmod.library_row(st, tid) if tid else None
        if row:
            state = row.get("state", "?")
            if state == "ready":
                return f"{row.get('name') or tid} is ready to play on the device."
            return f"{row.get('name') or tid} is in the device library (state: {state})."
        return "Copied and rescanned. The game has not shown up in the library yet: check Settings > Library on the device."

    def _finish(self, ok, note):
        self.running = False
        self.result_note = note
        try:
            from . import config
            config.save(self.s)
        except Exception:
            pass
        self.on_finish(ok, note)

    def cancel(self):
        self.cancelled = True
        if self.job:
            self.job.cancel()
