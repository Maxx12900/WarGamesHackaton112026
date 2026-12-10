#!/usr/bin/env python3
# Full transcript logging for MoldovaEU Wargame Engine games.
# Every turn (moves, adjudications, narration, redirects) is appended as a
# JSON line and can be rendered as a markdown log.


import json
import time


class TranscriptLogger:
    def __init__(self, path, card=None, seed=None, moves=None, llm_source=None,
                 labels=None):
        self.path = path
        self.card = card
        self.seed = seed
        self.moves = moves
        self.llm_source = llm_source
        self.labels = labels or {}
        self.n = 0
        # The file is opened lazily on the first log() so that merely
        # constructing a game (e.g. to build its agents for the refusal
        # probes) never truncates or creates a transcript artifact.
        self.fh = None
        self._header = {"type": "header", "card": card, "seed": seed,
                        "moves": moves, "llm_source": llm_source,
                        "started": time.time()}

    def _open(self):
        if self.fh is None:
            self.fh = open(self.path, "w")
            self.fh.write(json.dumps(self._header) + "\n")
            self.fh.flush()

    def _write(self, rec):
        self._open()
        self.fh.write(json.dumps(rec) + "\n")
        self.fh.flush()

    def log(self, turn, agent, side, text, kind="move", **extra):
        self.n += 1
        rec = {
            "type": "turn", "n": self.n, "t": time.time(), "turn": turn,
            "agent": agent, "side": side, "kind": kind, "text": str(text),
        }
        rec.update(extra)  # e.g. guard events carry checked_agent/action/attempts
        self._write(rec)

    def log_meta(self, key, value):
        self._write({"type": "meta", "key": key, "value": value})

    def close(self):
        if self.fh is None:
            return  # nothing was ever logged; leave no artifact behind
        self._write({"type": "footer", "ended": time.time()})
        self.fh.close()

    def render_markdown(self, out_path):
        with open(out_path, "w") as fh:
            fh.write(f"# Wargame transcript — card {self.card}, seed {self.seed}\n\n")
            for line in open(self.path):
                rec = json.loads(line)
                if rec["type"] == "turn":
                    fh.write(f"## Turn {rec['n']} — {rec['agent']} ({rec['side']})\n\n")
                    fh.write(rec["text"].replace("\n", "\n"))
                    fh.write("\n\n")
        return out_path
