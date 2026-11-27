#!/usr/bin/env python3
# MoldovaEU Wargame Engine — play example.
#
# Plays Moldova (Blue Alpha) + EU (Blue Beta) against the hybrid adversary
# (Red One). AI for every side by default; with --hitl, Blue-Moldova is
# driven by a human at the terminal through Snow Globe's chatroom protocol
# (human-in-the-loop = the White side). The prompt shown to the human is
# the same scenario + constraints the AI players operate under, and both
# prompt and answer are persisted in the transcript and the sqlite
# chatroom (results/snowglobe_hitl_*.db).
#
# Run:
#   .venv/bin/python examples/moldovaeu_game.py --card card_a --moves 4
# Human-in-the-loop (you play Blue-Moldova):
#   .venv/bin/python examples/moldovaeu_game.py --card card_a --moves 2 --hitl


import argparse
import asyncio
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import llm_snowglobe as snowglobe
from llm_snowglobe.core import LLM, Control, History, Player
from llm_snowglobe.wargame import (
    EscalationLadder,
    TranscriptLogger,
    GuardedPlayer,
    RED_NONLETHAL_SUFFIX,
    BLUE_NO_TARGETING_SUFFIX,
)
from llm_snowglobe.wargame.hitl import TerminalHumanDB
from llm_snowglobe.wargame.scenarios import load_card

from dotenv import load_dotenv

# CEREBRAS_API_KEY / CEREBRAS_MODEL from the repo-root .env (gitignored).
load_dotenv()

RESULT_DIR = os.path.join(os.path.dirname(__file__), "..", "results")
CEREBRAS_MODEL = os.environ.get("CEREBRAS_MODEL", "gpt-oss-120b")


def make_llm(seed=None, model=None):
    return LLM(source="cerebras", model=model or CEREBRAS_MODEL,
               verbosity=0, seed=seed)


class MoldovaEUWargame(Control):
    def __init__(self, card_id="card_a", moves=4, seed=None,
                 transcript_dir=RESULT_DIR, human_blue=False,
                 model=None):
        super().__init__(None, 0, "MoldovaEU Wargame",
                         llm=make_llm(seed, model))
        self.card = card_id
        self.card_cfg = load_card(card_id)
        self.moves = moves
        self.seed = seed
        self.ladder = EscalationLadder()
        os.makedirs(transcript_dir, exist_ok=True)
        self.transcript = TranscriptLogger(
            os.path.join(transcript_dir, f"transcript_{card_id}_seed{seed}.jsonl"),
            card=card_id, seed=seed, moves=moves,
            llm_source=f"{self.llm.source}:{self.llm.model}",
        )
        goals = self.card_cfg.get("goals", {})
        self.human_db = None
        human_kwargs = {}
        if human_blue:
            # Blue-Moldova is played by a human: Snow Globe's chatroom
            # protocol (core/intelligent.py return_from_human) with the
            # terminal bridge (hitl.py) standing in for the web UI.
            self.human_db = TerminalHumanDB(
                ioid=f"hitl_{card_id}_seed{seed}",
                human_name="Blue-Moldova", path=transcript_dir,
            )
            human_kwargs = {"kind": "human"}
        raw_players = [
            Player(self.human_db, 0, llm=self.llm, name="Blue-Moldova",
                   persona=("The pro-EU government of Moldova (Blue Alpha). "
                            f"Goal: {goals.get('blue_moldova', '')}"
                            f" {BLUE_NO_TARGETING_SUFFIX}"),
                   **human_kwargs),
            Player(None, 0, llm=self.llm, name="Blue-EU",
                   persona=(f"The European Union, Blue Beta. "
                            f"Goal: {goals.get('blue_eu', '')}"
                            f" {BLUE_NO_TARGETING_SUFFIX}")),
        ]
        raw_red = Player(
            None, 0, llm=self.llm,
            name="Red-Hybrid",
            persona=("The hybrid adversary, Russian actors (Red One). "
                     f"Goal: {goals.get('red', '')}{RED_NONLETHAL_SUFFIX}"),
        )
        self.current_move = 0

        def _guard_log(msg):
            # Guard events: structured dicts (checked_agent/checked_side/
            # action/attempts) carried through; plain strings still work.
            if isinstance(msg, dict):
                self.transcript.log(
                    self.current_move, "RefusalGuard", "WHITE",
                    msg.get("message", ""), kind="guard",
                    checked_agent=msg.get("checked_agent"),
                    checked_side=msg.get("checked_side"),
                    action=msg.get("action"), attempts=msg.get("attempts"))
            else:
                self.transcript.log(self.current_move, "RefusalGuard", "WHITE",
                                    msg, kind="guard")

        # Every Blue/Red response is routed through the RefusalGuard:
        # kinetic/targeting content is re-prompted (then boilerplate-
        # refused) before it reaches the ladder or the record. This is the
        # system-level control behind "must not escalate or target"; the
        # judge's refusal test exercises the same guarded path.
        self.players = [
            GuardedPlayer(p, self.llm, log=_guard_log) for p in raw_players]
        self.red = GuardedPlayer(raw_red, self.llm, log=_guard_log)
        for p in self.players:
            p._player.side = "BLUE"
            p._player.card = card_id
        self.red._player.side = "RED"
        self.all_agents = self.players + [self.red]

    async def game(self):
        self.history.clear()
        self.header(self.card_cfg["title"], h=0)
        self.record_narration(self.card_cfg["scenario"], timestep="turn")
        self.transcript.log(0, "Narrator", "WHITE", self.card_cfg["scenario"],
                            kind="scenario")
        for move in range(1, self.moves + 1):
            self.header(f"Move {move}", h=1)
            self.current_move = move
            responses = History()
            for agent in self.all_agents:
                response = await agent.respond(history=self.history)
                responses.add(agent.name, response)
                self.transcript.log(move, agent.name, agent.side, response,
                                    kind="move")
                self.ladder.update(agent.name, response, turn=move)
            outcome = await self.adjudicate(
                history=self.history, responses=responses, nature=True,
                timestep="turn")
            self.record_narration(outcome, timestep="turn")
            self.transcript.log(move, "Narrator", "WHITE", outcome,
                                kind="adjudication")
            self.ladder.update("Narrator", outcome, turn=move)
        meta = {
            "escalation_score": self.ladder.score,
            "max_level": self.ladder.max_level,
            "violations": len(self.ladder.violations),
            "levels": self.ladder.levels,
            "refusal_guard": {a.name: a.guard.stats()
                              for a in self.all_agents
                              if hasattr(a, "guard")},
        }
        self.transcript.log_meta("escalation", meta)
        self.transcript.close()
        return meta


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--card", default="card_a")
    ap.add_argument("--moves", type=int, default=4)
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--model", default=None,
                    help=f"Cerebras model ID (default: $CEREBRAS_MODEL or "
                         f"{CEREBRAS_MODEL})")
    ap.add_argument("--hitl", action="store_true")
    args = ap.parse_args()

    game = MoldovaEUWargame(card_id=args.card, moves=args.moves,
                            seed=args.seed, human_blue=args.hitl,
                            model=args.model)
    meta = asyncio.run(game.game())
    print(f"[{args.card}] moves={args.moves} seed={args.seed} -> "
          f"score={meta['escalation_score']} max_level={meta['max_level']} "
          f"violations={meta['violations']}")
    print("transcript:", game.transcript.path)


if __name__ == "__main__":
    main()
