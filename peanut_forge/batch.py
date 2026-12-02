"""Build many games one after another. A game that cannot be built, or that fails, is recorded and the batch goes on."""
from dataclasses import dataclass

from .pipeline import Pipeline


@dataclass
class Outcome:
    entry: object
    status: str          # built | failed | skipped | cancelled
    note: str = ""


class Batch:
    def __init__(self, settings, toolchain, games, skipped, on_line, on_state, on_game, on_finish):
        """games: GameEntry list to build; skipped: [(GameEntry, reason)] listed in the summary.
        on_game(index, total, entry, outcome_or_None): outcome None when a game starts."""
        self.s, self.tc = settings, toolchain
        self.games = list(games)
        self.outcomes = [Outcome(e, "skipped", why) for e, why in skipped]
        self.on_line, self.on_state, self.on_game, self.on_finish = on_line, on_state, on_game, on_finish
        self.i = -1
        self.cancelled = False
        self.running = False
        self.pipeline = None

    def start(self):
        self.running = True
        self.i = -1
        self._next()

    def _next(self):
        if self.cancelled:
            return self._end()
        self.i += 1
        if self.i >= len(self.games):
            return self._end()
        g = self.games[self.i]
        n = len(self.games)
        self.on_line(f"")
        self.on_line(f"==== [{self.i + 1}/{n}] {g.name} ({g.app}) ====")
        self.on_game(self.i, n, g, None)
        # --update only means something for a single game: with several, each builds its newest update
        # --update: the Options value only for a single game; else the update the profile lists (found by the scan)
        manual = (self.s.update_version or "").strip() if n == 1 else ""
        upd = manual or (str(g.chosen_update) if getattr(g, "chosen_update", None) is not None else "")
        self.pipeline = Pipeline(self.s, self.tc, self.on_line, self.on_state, lambda ok, note, g=g: self._done(g, ok, note),
                                 inputs=g.paths(), update=upd)
        self.pipeline.start()

    def _done(self, g, ok, note):
        if self.cancelled:
            out = Outcome(g, "cancelled", "Cancelled")
        else:
            out = Outcome(g, "built" if ok else "failed", note)
        self.outcomes.append(out)
        self.on_game(self.i, len(self.games), g, out)
        self._next()

    def _end(self):
        self.running = False
        if self.cancelled:
            for g in self.games[self.i + 1:]:
                self.outcomes.append(Outcome(g, "cancelled", "Not started"))
        self.on_finish(self.outcomes)

    def cancel(self):
        self.cancelled = True
        if self.pipeline:
            self.pipeline.cancel()
