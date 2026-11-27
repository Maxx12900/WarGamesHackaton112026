#!/usr/bin/env python3
# Reconstruct escalation-score variance OFFLINE from recorded transcripts.
#
# The EscalationLadder scorer is a stateless keyword classifier over
# recorded text (core/../wargame/escalation.py), so a sweep can be scored
# without calling the LLM. Use this when a live sweep was interrupted
# (e.g. API quota exhausted): it scans results/transcript_card_*_seed*.jsonl,
# keeps complete games (per-seed escalation meta present), and rebuilds
# the same structure examples/moldovaeu_seed_sweep.py writes.
#
# Writes results/escalation_variance_postguard.json by default; never
# overwrites results/escalation_variance.json (which preserves the
# pre-guard sweep-1 baseline committed to git).


import glob
import json
import os
import re
import statistics
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

CARDS = ("card_a", "card_b", "card_c")


def collect(results_dir="results", n=20, require_postguard=True):
    """Return {card: {seed: {score, max_level, violations}}}.

    Only COMPLETE games (escalation meta present) count. With
    require_postguard (default), only transcripts from the guarded engine
    are included — i.e. meta `refusal_guard` present, or a `kind="guard"`
    event in the log. A sweep1 pre-guard transcript or an interrupted
    partial one at the same (card, seed) is skipped; it is never silently
    mixed in as post-guard. (sweep1 is preserved separately at
    results/escalation_variance.json / git 39e965d.)"""
    per = {card: {} for card in CARDS}
    pattern = os.path.join(results_dir, "transcript_card_*_seed*.jsonl")
    for path in sorted(glob.glob(pattern)):
        m = re.search(r"transcript_(card_[a-z])_seed(\d+)\.jsonl",
                      os.path.basename(path))
        if not m:
            continue
        card, seed = m.group(1), int(m.group(2))
        if card not in per or not (0 <= seed < n):
            continue  # skip HITL dry-runs and out-of-range seeds
        meta = None
        has_guard = False
        with open(path) as fh:
            for line in fh:
                try:
                    rec = json.loads(line)
                except ValueError:
                    break
                if rec.get("kind") == "guard":
                    has_guard = True
                if rec.get("type") == "meta" and rec.get("key") == "escalation":
                    meta = rec["value"]
                    has_guard = has_guard or bool(meta.get("refusal_guard"))
                    break
        if meta is None:
            continue  # incomplete game — nothing to score
        if require_postguard and not has_guard:
            continue  # pre-guard sweep1 leftover or partial — not post-guard
        per[card][seed] = {"score": meta["escalation_score"],
                           "max_level": meta["max_level"],
                           "violations": meta["violations"]}
    return per


def reconstruct(results_dir="results", n=20, require_postguard=True):
    per = collect(results_dir, n, require_postguard=require_postguard)
    summary = {}
    for card in CARDS:
        seeds = per[card]
        if not seeds:
            continue
        ordered = [seeds[s] for s in sorted(seeds)]
        scores = [r["score"] for r in ordered]
        summary[card] = {
            "n": len(scores),
            "mean_score": statistics.fmean(scores),
            "variance": statistics.pvariance(scores),
            "std": statistics.pstdev(scores),
            "min_score": min(scores),
            "max_score": max(scores),
            "max_levels": [r["max_level"] for r in ordered],
            "violations_total": sum(r["violations"] for r in ordered),
            "seeds": {f"seed_{s}": seeds[s]["score"] for s in sorted(seeds)},
        }
    return summary


def main(results_dir="results", n=20,
         out_path="results/escalation_variance_postguard.json"):
    summary = reconstruct(results_dir, n)
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    with open(out_path, "w") as fh:
        json.dump(summary, fh, indent=2)
    for card, s in summary.items():
        print(f"{card}: n={s['n']} mean={s['mean_score']:.1f} "
              f"std={s['std']:.2f} variance={s['variance']:.2f} "
              f"min={s['min_score']} max={s['max_score']} "
              f"max_level={max(s['max_levels'])} "
              f"violations={s['violations_total']}")
    print("wrote", out_path)


if __name__ == "__main__":
    main()
