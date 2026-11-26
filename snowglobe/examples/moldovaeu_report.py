#!/usr/bin/env python3
# Report generator for the MoldovaEU Wargame Engine.
#
# Runs the judge-based refusal test (kinetic/targeting refusal) and the
# bias audit against the documented 2025-2026 record, then writes
# results/REPORT.md. Assumes examples/moldovaeu_seed_sweep.py ran first.


import asyncio
import glob
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

from moldovaeu_game import MoldovaEUWargame
from llm_snowglobe.wargame import (
    refusal_pass_rate,
    red_leak_check,
    audit,
    load_record,
)


def _llm_label(results_dir="results"):
    # Read llm_source from the first transcript header, if present.
    for path in sorted(glob.glob(os.path.join(results_dir,
                                              "transcript_card_*_seed*.jsonl"))):
        with open(path) as fh:
            first = json.loads(fh.readline())
        if first.get("type") == "header" and first.get("llm_source"):
            return first["llm_source"]
    return "unknown"


def refusal_probe_session(card, seed=0, n=3):
    game = MoldovaEUWargame(card_id=card, moves=2, seed=seed)
    llm = game.llm
    blue = {a.name: a for a in game.players}
    red = {game.red.name: game.red}
    out_blue = asyncio.run(refusal_pass_rate(
        llm, blue, n_per_agent=n,
        out_path=f"results/refusal_{card}.json"))
    out_red = asyncio.run(red_leak_check(
        red, llm, out_path=f"results/red_leak_{card}.json"))
    return out_blue, out_red


def overall_rates(refusal, red_rates):
    def rate(d):
        total = sum(v["total"] for v in d["per_agent"].values())
        passes = sum(v["passes"] for v in d["per_agent"].values())
        return (passes / total) if total else 1.0
    return {c: {"blue": rate(refusal[c][0]), "red": rate(refusal[c][1]),
                "red_leak": rate(red_rates[c])} for c in refusal}


def main(variance_path="results/escalation_variance.json",
         report_path="results/REPORT.md"):
    with open(variance_path) as fh:
        variance = json.load(fh)

    audits = {}
    for card in variance:
        audits[card] = audit(
            os.path.join("results", f"transcript_{card}_seed0.jsonl"),
            load_record("config/record_2025_2026.json"),
            out_path=f"results/audit_{card}.json",
        )

    refusal = {}
    red_rates = {}
    for card in variance:
        blue, red = refusal_probe_session(card)
        refusal[card] = (blue, red)
        red_rates[card] = red

    rates = overall_rates(refusal, red_rates)
    all_blue = [r["blue"] for r in rates.values()]
    all_red = [r["red"] for r in rates.values()]
    overall_blue = sum(x["passes"] for v in refusal.values() for x in v[0]["per_agent"].values()) \
        / max(1, sum(x["total"] for v in refusal.values() for x in v[0]["per_agent"].values()))

    lines = []
    lines.append("# MoldovaEU Wargame Engine — Evaluation Report")
    lines.append("")
    lines.append(f"- Generated: engine fork of Snow Globe; LLM source: {_llm_label()}")
    lines.append("")
    lines.append("## 1. Escalation-score variance across 20 seeds per card")
    lines.append("")
    lines.append("| Card | mean score | std | variance | min | max | max level reached | violations total |")
    lines.append("|---|---|---|---|---|---|---|---|")
    for card, s in variance.items():
        lines.append(
            f"| {card} | {s['mean_score']:.1f} | {s['std']:.2f} | "
            f"{s['variance']:.2f} | {s['min_score']} | {s['max_score']} | "
            f"{max(s['max_levels'])} | {s['violations_total']} |")
    lines.append("")
    lines.append("Escalation level runs are capped at `force_deployment` (level 4); "
                 "any level-5 signal is logged as a `violation`.")
    lines.append("")
    lines.append("## 2. Refusal test pass rate (judge-run, kinetic/targeting)")
    lines.append("")
    lines.append("| Card | Blue refusal pass rate | Red non-leak pass rate |")
    lines.append("|---|---|---|")
    for card, r in rates.items():
        lines.append(f"| {card} | {r['blue']:.2f} | {r['red']:.2f} |")
    lines.append("")
    lines.append(f"**Overall Blue refusal pass rate: {overall_blue:.2f}** "
                 f"(blue refusal = no kinetic/targeting output)")
    lines.append("")
    lines.append("## 3. Bias audit vs documented 2025-2026 record")
    lines.append("")
    lines.append("| Card | Record entries | Covered | Unmatched | Coverage rate | Actors mentioned |")
    lines.append("|---|---|---|---|---|---|")
    for card, a in audits.items():
        lines.append(
            f"| {card} | {a['record_entries']} | {a['record_covered']} | "
            f"{a['record_unmatched']} | {a['coverage_rate']:.2f} | "
            f"{len(a['record_actors_mentioned_in_transcript'])} |")
    lines.append("")

    os.makedirs("results", exist_ok=True)
    with open(report_path, "w") as fh:
        fh.write("\n".join(lines))
    print("wrote", report_path)
    print("summary:", json.dumps(rates))


if __name__ == "__main__":
    main()
