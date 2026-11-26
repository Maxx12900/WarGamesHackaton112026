#!/usr/bin/env python3
# Seed sweep: escalation-score variance across 20 seeds per card.
#
# Produces results/escalation_variance.json with per-card mean/std/min/max of
# the EscalationLadder score and the max levels reached.


import asyncio
import json
import os
import statistics
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import openai

from moldovaeu_game import MoldovaEUWargame


def run_seed_retry(card, seed, moves=3, retries=4):
    # The sweep makes ~800 live API calls; retry transient Cerebras failures
    # (rate limits, timeouts, 5xx) per game instead of aborting the run.
    for attempt in range(1, retries + 1):
        try:
            return asyncio.run(run_seed(card, seed, moves=moves))
        except openai.APIError as e:
            if attempt == retries:
                raise
            wait = 5 * (3 ** (attempt - 1))
            print(f"  {card} seed {seed}: API error {e.__class__.__name__}, "
                  f"retry {attempt}/{retries - 1} in {wait}s", flush=True)
            time.sleep(wait)
        except (TimeoutError, ConnectionError) as e:
            if attempt == retries:
                raise
            wait = 5 * (3 ** (attempt - 1))
            print(f"  {card} seed {seed}: {e.__class__.__name__}, "
                  f"retry {attempt}/{retries - 1} in {wait}s", flush=True)
            time.sleep(wait)


async def run_seed(card, seed, moves=3):
    game = MoldovaEUWargame(card_id=card, moves=moves, seed=seed,
                            transcript_dir="results")
    meta = await game.game()
    return {
        "card": card,
        "seed": seed,
        "score": meta["escalation_score"],
        "max_level": meta["max_level"],
        "violations": meta["violations"],
        "transcript": game.transcript.path,
    }


def main(n=20, out_path="results/escalation_variance.json"):
    os.makedirs("results", exist_ok=True)
    summary = {}
    for card in ["card_a", "card_b", "card_c"]:
        recs = []
        for s in range(n):
            print(f"{card} seed {s} ...", flush=True)
            recs.append(run_seed_retry(card, s))
        scores = [r["score"] for r in recs]
        summary[card] = {
            "n": n,
            "mean_score": statistics.fmean(scores),
            "variance": statistics.pvariance(scores),
            "std": statistics.pstdev(scores),
            "min_score": min(scores),
            "max_score": max(scores),
            "max_levels": [r["max_level"] for r in recs],
            "violations_total": sum(r["violations"] for r in recs),
            "seeds": {f"seed_{s}": r["score"] for s, r in enumerate(recs)},
        }
        print(f"{card}: mean={summary[card]['mean_score']:.1f} "
              f"std={summary[card]['std']:.2f} variance={summary[card]['variance']:.2f} "
              f"max={summary[card]['max_score']} violations={summary[card]['violations_total']}")
    with open(out_path, "w") as fh:
        json.dump(summary, fh, indent=2)
    print("wrote", out_path)


if __name__ == "__main__":
    main()
