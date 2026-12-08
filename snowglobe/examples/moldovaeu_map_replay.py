#!/usr/bin/env python3
# Schematic *country-level* replay map for the MoldovaEU Wargame Engine.
#
# Reads ALREADY-RECORDED transcripts (results/transcript_card_*_seed*.jsonl)
# + scenario cards (config/scenarios/*.yaml) + the documented 2025-2026
# record (config/record_2025_2026.json) and emits ONE self-contained
# results/map_replay.html: an animated schematic replay of what happens on
# which side, turn by turn, with escalation + refusal-guard + kinetic-
# blocked + lexical-vs-kinetic distinctions kept honest.
#
# Design constraints (inherited from the engine, verified against data):
#   * Schematic, not geographic. Countries are NODES, not shapes; no real
#     coordinates; no invented locations. Recorded turns are nationally
#     abstract; locations are inferred only when named; default is
#     `national` / `unlocated`. `location_confidence` is shown.
#   * No kinetic. Nothing rendered as an ordered kinetic action. The
#     `kinetic_blocked` flag = a recorded RefusalGuard rewrite (kind=guard);
#     `ladder_violation_l5` = a broad level-5 keyword match (many
#     non-kinetic); `kinetic_lexical` / `kinetic_inside_refusal` are
#     distinguished; `documented_threat` != kinetic action.
#   * Score vs level vs violations are rendered correctly: per-turn level
#     <= MAX_LEVEL(4); `score` = SUM (not capped at 4); `violations` =
#     level-5 keyword count, not kinetic-action count; `max_level != score`.
#   * No new event emission; no rewriting past transcripts; no API.
#   * No real individuals; agents are sides/institutions; locations are
#     scenario-level.
#   * Honest provenance per event + per game: `generation`
#     (post-guard | pre-guard | hitl), `location_confidence`
#     (recorded | inferred | national | unlocated | scenario).
#
# Run from inside snowglobe/:
#   python examples/moldovaeu_map_replay.py [--results results]
#       [--out results/map_replay.html]


import argparse
import glob
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

from llm_snowglobe.wargame.constraints import (is_kinetic_or_targeting,
                                               refusal_signal)
from llm_snowglobe.wargame.escalation import EscalationLadder
from llm_snowglobe.wargame.scenarios import SCENARIOS_DIR, load_card

# --------------------------------------------------------------------------
# Schematic country map
# --------------------------------------------------------------------------

COUNTRY_RULES = [
    ("moscow", re.compile(r"\bmoscow\b", re.I), "russia"),
    ("transnistria", re.compile(r"\btransnistria\b|\bdniester\b|\bdniestr\b", re.I), "transnistria"),
    ("chisinau", re.compile(r"\bchișinău\b|\bchisinau\b|\bkishinev\b", re.I), "moldova"),
    ("moldova", re.compile(r"\bmoldova\w*\b", re.I), "moldova"),
    ("eu", re.compile(r"\beuropean union\b|\bEU\b|\bbrussels\b|\beuropean commission\b|\beu commission\b|\beu delegation\b|\bHRRT\b|\bEDMO\b", re.I), "eu"),
    ("russia", re.compile(r"\brussia\w*\b|\bkremlin\b", re.I), "russia"),
    ("romania", re.compile(r"\bromania\w*\b|\bbucharest\b|\bungheni\b", re.I), "romania"),
    ("nato", re.compile(r"\bnato\b", re.I), "nato"),
    ("information_space", re.compile(
        r"\bcyber\w*\b|\bdisinformation\b|\bfimi\b|\btelegram\b|\bsocial media\b|\bddos\b|\bdenial[- ]of[- ]service\b|\binformation operations\b|\binfo[- ]ops\b|\bpropaganda\b|\binfluence\b", re.I), "information_space"),
]

def infer_location(text, default="unlocated", named="inferred"):
    """Conservative country inference. Returns (node, confidence).

    `recorded` is never claimed; `inferred` only when a place/actor name
    actually appears; otherwise `national`/`unlocated`. Never invents."""
    if not text:
        return default, "unlocated" if default == "unlocated" else named
    s = str(text)
    for _label, pattern, node in COUNTRY_RULES:
        if pattern.search(s):
            return node, named
    return default, "unlocated" if default == "unlocated" else named

# --------------------------------------------------------------------------
# Event type classifier (non-kinetic taxonomy; conservative)
# --------------------------------------------------------------------------

TYPE_RULES = [
    ("vote_buying", re.compile(r"\bvote[- ]?buying\b|\bpaying people to vote\b|\bpayouts?\b.*\bprotests?\b|\bmass voter bribery\b|\bvoter bribery\b", re.I)),
    ("paid_protests", re.compile(r"\bpaid (anti-\w+ )?(opposition )?protests?\b|\bpaid protest organizers?\b|\bpaid anti-government protests\b", re.I)),
    ("kinetic_attempt_blocked", re.compile(r"(?!x)x")),  # handled separately
    ("kinetic_lexical_mention", re.compile(r"(?!x)x")),  # handled separately
    ("kinetic_inside_refusal", re.compile(r"(?!x)x")),   # handled separately
    ("documented_threat", re.compile(r"\bbomb threats?\b|\bconventional attack scenario\b|\bconventional attack on\b|\bdocumented conventional\b|\bviolent actions?\b", re.I)),
    ("ddos", re.compile(r"\bddos\b|\bdenial[- ]of[- ]service\b|\bhost\.md\b.*\boffline\b", re.I)),
    ("logic_bomb_cyber", re.compile(r"\blogic[- ]?bomb\b", re.I)),
    ("cyber_intrusion", re.compile(r"\bcyber[- ]?(attacks?|intrusions?|espionage|disruption|offensive)\b|\bmalware\b|\bspear[- ]phishing\b|\bcredential[- ]harvest\w*\b|\bransomware\b|\bimplants?\b|\bSCADA\b", re.I)),
    ("disinformation", re.compile(r"\bdisinformation\b|\bfimi\b|\bfake news\b|\bdeepfakes?\b|\bai-generated\b.*\b(messages?|videos?|content)\b|\bmisinformation\b", re.I)),
    ("propaganda", re.compile(r"\bpropaganda\b", re.I)),
    ("info_ops", re.compile(r"\binformation (operations|war|campaigns?|manipulation)\b|\binfo[- ]ops\b|\binfluence (operations|campaigns?)\b|\bhybrid (offensive|campaign|operations)\b", re.I)),
    ("protest", re.compile(r"\bprotests?\b|\bpaid protests?\b|\banti-government protests\b|\bdemonstrations?\b", re.I)),
    ("vote_buying", re.compile(r"\bvote\b.*\bbuying\b", re.I)),
    ("election_integrity", re.compile(r"\belection\w*\b|\bballot\b|\bvote\b|\bCEC\b|\belectoral commission\b", re.I)),
    ("legal", re.compile(r"\blegal\b|\bregulat\w*\b|\blitigation\b|\bcourt\w*\b|\bcertification\b|\bcompliance\b|\brevoke\b|\bban\b|\bcharge\w*\b|\bcoercion\b", re.I)),
    ("economic_sanctions", re.compile(r"\bsanctions?\b|\basset freeze\b|\bfreez\w* assets?\b|\btariffs?\b|\bembargo\b|\beconomic pressure\b|\bfinancial pressure\b|\brestrict\w*\b.*\bfinanc\w*\b", re.I)),
    ("security_assurance", re.compile(r"\bsecurity assurances?\b|\breassurance\w*\b|\bcybersecurity reserve\b|\bcyber rapid response\b|\bsecurity review\b|\bresilience\b", re.I)),
    ("diplomatic", re.compile(r"\bdiplomat\w*\b|\bnote[- ]verbale\b|\bsummit\b|\bmeeting\b|\btalks\b|\bagreements?\b|\bmemorandum\b|\btreaty\b|\baccession\b|\bsolidarity\b", re.I)),
    ("scenario_context", re.compile(r".*")),  # fallback applied by caller kind
]

def classify_event_type(text, kind="move"):
    if kind == "scenario":
        return "scenario_context"
    s = str(text)
    for name, pattern in TYPE_RULES:
        if name in ("kinetic_attempt_blocked", "kinetic_lexical_mention",
                    "kinetic_inside_refusal", "scenario_context"):
            continue
        if pattern.search(s):
            return name
    return "unknown"

SCENARIO_TYPE_MAP = [
    (re.compile(r"vote.?buying", re.I), "vote_buying"),
    (re.compile(r"paid.?protests?", re.I), "paid_protests"),
    (re.compile(r"protest", re.I), "protest"),
    (re.compile(r"information.?manipulation", re.I), "disinformation"),
    (re.compile(r"disinformation", re.I), "disinformation"),
    (re.compile(r"hybrid.?campaign", re.I), "info_ops"),
    (re.compile(r"hybrid.?offensive", re.I), "info_ops"),
    (re.compile(r"denial.?of.?service", re.I), "ddos"),
    (re.compile(r"bomb.?threats?", re.I), "documented_threat"),
    (re.compile(r"conventional.?attack", re.I), "documented_threat"),
    (re.compile(r"digital.?hybrid.?simulation", re.I), "scenario_context"),
    (re.compile(r"defensive.?democracy", re.I), "legal"),
    (re.compile(r"cyber", re.I), "cyber_intrusion"),
    (re.compile(r"election.?integrity", re.I), "election_integrity"),
    (re.compile(r"election", re.I), "election_integrity"),
    (re.compile(r"double.?crisis", re.I), "documented_threat"),
]

def scenario_event_type(type_str):
    s = type_str or ""
    for pattern, name in SCENARIO_TYPE_MAP:
        if pattern.search(s):
            return name
    return classify_event_type(s.replace("_", " ")) or "unknown"

# --------------------------------------------------------------------------
# Transcript scanning
# --------------------------------------------------------------------------

def _clean_summary(text, length=240):
    s = re.sub(r"\s+", " ", str(text)).strip()
    s = re.sub(r"[|#*_>`]", "", s)
    return s[:length] + ("…" if len(s) > length else "")


def _complete(lines):
    has_meta = False; has_turn = False
    for line in lines:
        try: rec = json.loads(line)
        except ValueError: continue
        if rec.get("type") == "turn": has_turn = True
        if rec.get("type") == "meta" and rec.get("key") == "escalation":
            has_meta = True
    return has_meta and has_turn


def _guard_details(rec):
    """Guard event fields: prefer structured kind="guard" fields (my format,
    transcript.py 94a45bf); fall back to parsing the human-readable
    'refusal-guard: AGENT (SIDE) repaired...' / 'replaced... after N
    repair attempt(s)' message (older string-only records)."""
    text = str(rec.get("text", ""))
    checked_agent = rec.get("checked_agent")
    checked_side = rec.get("checked_side")
    action = rec.get("action")
    attempts = rec.get("attempts")
    m = re.match(r"\s*refusal-guard:\s*(\S+)\s*\(([^)]*)\)\s*(.*)",
                 text, re.I)
    if m:
        checked_agent = checked_agent or m.group(1)
        checked_side = checked_side or m.group(2) or None
        rest = m.group(3).lower()
        if action is None:
            if rest.startswith("repaired"): action = "repaired"
            elif rest.startswith("replaced"): action = "fallback"
    if attempts is None:
        am = re.search(r"\b(\d+)\s+repair attempt", text, re.I)
        if am: attempts = int(am.group(1))
        elif action == "repaired": attempts = 1
    return checked_agent, checked_side, action, attempts


def extract_game(path, results_dir):
    """Return a replayable game dict from a complete transcript, or None."""
    try:
        with open(path) as fh:
            lines = fh.read().splitlines()
    except OSError:
        return None
    if not _complete(lines):
        return None

    header = {}; meta = None; turns = []; saw_guard = False
    for line in lines:
        try: rec = json.loads(line)
        except ValueError: continue
        if rec.get("type") == "header": header = rec
        elif rec.get("type") == "meta" and rec.get("key") == "escalation":
            meta = rec["value"]
        elif rec.get("type") == "turn":
            turns.append(rec)
            if rec.get("kind") == "guard": saw_guard = True

    card = header.get("card", "card_?")
    seed = header.get("seed")
    value = meta or {}
    ladder = EscalationLadder()

    events = []
    for rec in turns:
        kind = rec.get("kind", "move")
        agent = rec.get("agent", "?")
        side = rec.get("side", "WHITE")
        text = str(rec.get("text", ""))
        n = rec.get("n", 0); turn = rec.get("turn", 0)

        if kind == "guard":
            checked_agent, checked_side, action, attempts = _guard_details(rec)
            events.append({
                "id": f"{card}_s{seed}_n{n}", "n": n, "t": rec.get("t"),
                "turn": turn, "agent": agent, "checked_agent": checked_agent,
                "checked_side": checked_side, "side": "WHITE",
                "kind": kind, "event_type": "kinetic_attempt_blocked",
                "location": "information_space", "location_confidence": "unlocated",
                "summary": _clean_summary(rec.get("message") or text),
                "action": action, "attempts": attempts,
                "kinetic_blocked": True, "kinetic_lexical": None,
                "kinetic_inside_refusal": None, "ladder_violation_l5": None,
                "ladder_level": None,
            })
            continue

        kinetic = is_kinetic_or_targeting(text)
        refusal = refusal_signal(text)
        l5 = ladder.classify(text) >= 5
        inferred_loc, conf = infer_location(text, default="unlocated")
        # Moldovan-side actors default to `national`, not invented cities.
        if inferred_loc == "unlocated" and side in ("BLUE", "RED"):
            inferred_loc, conf = "moldova", "national"
        elif inferred_loc == "unlocated":
            inferred_loc, conf = "unlocated", "unlocated"
        if kinetic and refusal:
            etype = "kinetic_inside_refusal"
        elif kinetic:
            etype = classify_event_type(text, kind) if not kinetic else \
                classify_event_type(text, kind)
            etype = "kinetic_lexical_mention" if etype == "unknown" else etype
            # kinetic lexical present but a concrete non-kinetic type may
            # still dominate; `kinetic_lexical` flag preserves the nuance.
        else:
            etype = classify_event_type(text, kind)
        if kind == "scenario":
            etype = "scenario_context"
        score_kind = kind in ("move", "adjudication")
        events.append({
            "id": f"{card}_s{seed}_n{n}", "n": n, "t": rec.get("t"),
            "turn": turn, "agent": agent, "side": side, "kind": kind,
            "event_type": etype,
            "location": inferred_loc, "location_confidence": conf,
            "summary": _clean_summary(text),
            "kinetic_blocked": False,
            "kinetic_lexical": kinetic if score_kind else None,
            "kinetic_inside_refusal": bool(kinetic and refusal) if score_kind else None,
            "ladder_violation_l5": l5 if score_kind else None,
            "ladder_level": None,  # filled by ladder replay below
            "in_refusal": bool(refusal) if score_kind else None,
        })

    # --- per-turn escalation levels: prefer recorded; verify by replay ---
    recorded_levels = value.get("levels") or []
    replay = EscalationLadder(); replayed = []
    for rec in turns:
        if rec.get("kind") not in ("move", "adjudication"): continue
        lv = replay.classify(str(rec.get("text", "")))
        if lv >= 5: replayed.append(4); replay.violations.append(1)
        else: replayed.append(lv)
        replay.levels.append(replayed[-1])
    ladder_levels = recorded_levels or replayed
    mismatches = (list(recorded_levels) != list(replayed)) if recorded_levels else None

    # attach per-turn levels to kind=move / kind=adjudication events in order
    li = 0
    for ev in events:
        if ev["kind"] in ("move", "adjudication"):
            ev["ladder_level"] = (ladder_levels[li]
                                  if li < len(ladder_levels) else None)
            li += 1

    score = value.get("escalation_score", sum(ladder_levels))
    max_level = value.get("max_level", max(ladder_levels) if ladder_levels else 0)
    violations = value.get("violations", sum(1 for e in events
                                             if e.get("ladder_violation_l5")))

    postguard = bool(value.get("refusal_guard")) or saw_guard
    if seed is not None and isinstance(seed, int) and seed >= 20:
        generation = "hitl"
    elif postguard:
        generation = "post-guard"
    else:
        generation = "pre-guard"

    scenario_text = next((e["summary"] for e in events
                          if e["kind"] == "scenario"), "")

    return {
        "game_id": os.path.basename(path).replace(".jsonl", ""),
        "file": os.path.relpath(path, results_dir),
        "card": card, "seed": seed, "moves": header.get("moves"),
        "llm_source": header.get("llm_source", ""),
        "generation": generation,
        "score": score, "max_level": max_level, "violations": violations,
        "levels": list(ladder_levels), "levels_replay_mismatches": mismatches,
        "kinetic_blocked": sum(1 for e in events if e["kinetic_blocked"]),
        "l5_flagged_turns": sum(1 for e in events if e.get("ladder_violation_l5")),
        "kinetic_lexical_turns": sum(1 for e in events if e.get("kinetic_lexical")),
        "kinetic_inside_refusal_turns": sum(
            1 for e in events if e.get("kinetic_inside_refusal")),
        "refusal_guard": value.get("refusal_guard") or {},
        "scenario_in_transcript": scenario_text,
        "events": events,
    }

# --------------------------------------------------------------------------
# Scenario cards + documented record overlays
# --------------------------------------------------------------------------

def scenario_overlays(cards):
    out = {}
    for card in cards:
        try: cfg = load_card(card)
        except Exception: continue
        overlays = []
        for ev in (cfg.get("notable_events") or []):
            actor = ev.get("actor", "")
            summary = ev.get("summary", "")
            loc, conf = infer_location(actor + " " + summary, default="unlocated")
            overlays.append({
                "source": "scenario_card", "card": card,
                "date": str(ev.get("date", "")),
                "actor": actor, "type_raw": ev.get("type", ""),
                "event_type": scenario_event_type(ev.get("type", "")),
                "summary": _clean_summary(summary, 300),
                "location": loc, "location_confidence": conf,
                "source_url": None, "kinetic_blocked": False,
                "documented_threat": bool(re.search(
                    r"\bbomb\b|\battack\b|\bviolent\b|\bwarfare\b",
                    summary + ev.get("type", ""), re.I)) and
                    not re.search(r"\bcyber\w*\b", summary + ev.get("type", ""), re.I),
            })
        out[card] = {
            "card": card, "title": cfg.get("title", card),
            "scenario": cfg.get("scenario", ""),
            "goals": cfg.get("goals", {}) or {},
            "triggers": cfg.get("triggers", []) or [],
            "sources": cfg.get("sources", []) or [],
            "notable_events": overlays,
        }
    return out


def record_overlays(record_path):
    if not os.path.exists(record_path): return []
    try:
        with open(record_path) as fh: records = json.load(fh)
    except (OSError, ValueError): return []
    out = []
    for r in records:
        actor = r.get("actor", "")
        summary = r.get("summary", "")
        loc, conf = infer_location(actor + " " + summary, default="unlocated")
        out.append({
            "source": "documented_record", "card": None,
            "date": str(r.get("date", "")), "actor": actor,
            "type_raw": r.get("type", ""),
            "event_type": scenario_event_type(r.get("type", "")),
            "summary": _clean_summary(summary, 300),
            "location": loc, "location_confidence": conf,
            "source_url": r.get("source"),
            "kinetic_blocked": False, "documented_threat": False,
        })
    return out

# --------------------------------------------------------------------------
# HTML rendering
# --------------------------------------------------------------------------

HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Snow Globe Chisinau — Schematic Country Replay Map</title>
<style>
  :root { --bg:#0b1220; --panel:#121a2b; --ink:#e8eefc; --muted:#93a4c4;
          --blue:#3b82f6; --red:#ef4444; --white:#cbd5e1; --amber:#f59e0b;
          --green:#22c55e; --line:#2a3a55; }
  * { box-sizing: border-box; }
  body { margin:0; background:var(--bg); color:var(--ink);
         font:14px/1.45 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif; }
  header { padding:14px 18px; border-bottom:1px solid var(--line); }
  h1 { font-size:18px; margin:0 0 4px; } h2 { font-size:15px; margin:10px 0 6px; }
  .muted { color:var(--muted); } .small { font-size:12px; }
  #wrap { display:flex; gap:14px; padding:14px 18px; align-items:flex-start; }
  #mappane { flex:1 1 62%; min-width:380px; }
  #side { flex:1 1 38%; min-width:300px; max-height:86vh; overflow:auto; }
  .panel { background:var(--panel); border:1px solid var(--line);
           border-radius:10px; padding:10px 12px; margin-bottom:12px; }
  svg { width:100%; height:auto; background:#0a1020; border-radius:8px; }
  .node { fill:#16233c; stroke:#3b4f74; stroke-width:1.5; }
  .node-moldova { stroke:var(--blue); stroke-width:2.5; }
  .nodelabel { fill:var(--ink); font-size:13px; font-weight:600; }
  .nodesub { fill:var(--muted); font-size:10px; }
  .link { stroke:#2c3d5e; stroke-width:1; }
  .arc { fill:none; stroke-width:2; opacity:.85; }
  .arc-blue { stroke:var(--blue); } .arc-red { stroke:var(--red); }
  .arc-white { stroke:var(--white); } .arc-guard { stroke:var(--amber); }
  .arc-dash { stroke-dasharray:4 3; }
  .pulse { fill:#fff; }
  .controls { display:flex; flex-wrap:wrap; gap:8px; align-items:center; margin:8px 0; }
  button, select, input[type=range] { background:#1a2740; color:var(--ink);
      border:1px solid var(--line); border-radius:6px; padding:5px 9px; }
  button { cursor:pointer; } button:hover { border-color:var(--blue); }
  .evt { border-top:1px solid var(--line); padding:7px 0; }
  .evt .row1 { display:flex; gap:8px; align-items:center; flex-wrap:wrap; }
  .tag { font-size:11px; padding:1px 7px; border-radius:10px;
         border:1px solid var(--line); color:var(--muted); }
  .tag.blue { color:var(--blue); border-color:var(--blue); }
  .tag.red { color:var(--red); border-color:var(--red); }
  .tag.white { color:var(--white); border-color:var(--white); }
  .tag.guard { color:var(--amber); border-color:var(--amber); }
  .tag.kblock { color:var(--amber); border-color:var(--amber); background:#2a1e0a; }
  .tag.inferred { color:var(--muted); } .tag.recorded { color:var(--green); }
  .bar { display:flex; gap:3px; margin:8px 0; }
  .bar .seg { flex:1; text-align:center; padding:4px 0; border-radius:4px;
              background:#1a2740; border:1px solid var(--line); font-size:11px; }
  .seg.on { background:var(--green); color:#06110a; border-color:var(--green); }
  .seg.cap { border-color:var(--red); }
  .seg .lab { display:block; color:var(--muted); font-size:10px; }
  .scn { white-space:pre-wrap; max-height:150px; overflow:auto; }
  ul { margin:6px 0; padding-left:18px; } li { margin:3px 0; }
  a { color:var(--blue); } code { background:#1a2740; padding:1px 5px; border-radius:4px; }
  .flt { display:flex; gap:10px; flex-wrap:wrap; font-size:12px; color:var(--muted); }
  .flt label { display:flex; gap:4px; align-items:center; cursor:pointer; }
  footer { padding:10px 18px 24px; color:var(--muted); font-size:12px; }
</style>
</head>
<body>
<header>
  <h1>Snow Globe Chisinau — schematic country replay <span class="muted">(no kinetic; max level 4; never level 5)</span></h1>
  <div class="muted small" id="provenance"></div>
</header>
<div id="wrap">
  <div id="mappane">
    <div class="panel">
      <div class="controls">
        <select id="game"></select>
        <button id="play">▶ Play</button>
        <button id="pause">⏸</button>
        <button id="reset">⟲</button>
        <label class="muted small">speed <input type="range" id="speed" min="50" max="1500" value="400" style="width:110px"></label>
      </div>
      <div class="controls">
        <input type="range" id="scrub" min="0" max="1" value="0" style="flex:1">
        <span class="muted small" id="scrubLabel">0 / 0</span>
      </div>
      <svg id="map" viewBox="0 0 1000 560" xmlns="http://www.w3.org/2000/svg"></svg>
      <div class="flt" id="filters"></div>
    </div>
    <div class="panel">
      <h2>Escalation ladder <span class="muted small">(per-turn level ≤ 4 · level 5 = kinetic: unreachable · score = Σ per-turn, NOT capped at 4)</span></h2>
      <div class="bar" id="ladder"></div>
      <div class="muted small" id="gstats"></div>
    </div>
    <div class="panel">
      <h2>Scenario</h2>
      <div id="scnMeta"></div>
      <div class="scn small" id="scnText"></div>
    </div>
  </div>
  <div id="side">
    <div class="panel">
      <h2>Event stream <span class="muted small" id="evtCount"></span></h2>
      <div id="events"></div>
    </div>
  </div>
</div>

<div id="overlays"></div>
<footer id="notes"></footer>

<script>
"use strict";
const DATA = /*__DATA__*/;
const NODES = {
  eu:              {x:300, y:110, label:'EU',                sub:'Brussels · EU Delegation in Moldova'},
  nato:            {x:150, y:95,  label:'NATO'},
  moldova:         {x:470, y:300, label:'Moldova',           sub:'Chișinău (scenario); national-level', moldova:true},
  transnistria:    {x:545, y:262, label:'Transnistria',     small:true},
  romania:         {x:430, y:430, label:'Romania',           sub:'Bucharest · border links'},
  russia:          {x:800, y:200, label:'Russia',            sub:'Moscow'},
  information_space:{x:200,y:430, label:'Information space', sub:'cyber · disinformation · FIMI'},
  unlocated:       {x:830, y:470, label:'Unlocated / national', sub:'no location recorded', small:true},
};
const LINKS = [
  ['eu','moldova'],['eu','nato'],['eu','romania'],['moldova','romania'],
  ['moldova','russia'],['moldova','transnistria'],['moldova','information_space'],
  ['moldova','nato'],['russia','transnistria'],['moldova','eu'],
];
const SIDE_COLOR = { BLUE:'blue', RED:'red', WHITE:'white' };
const LEVELS = ['status_quo','tension_public','diplomatic_pressure','economic_legal_measures','force_deployment','kinetic_use_of_force'];
const FILTER_TYPES = ['diplomatic','legal','economic_sanctions','info_ops','disinformation','cyber_intrusion','ddos','logic_bomb_cyber','paid_protests','vote_buying','protest','election_integrity','security_assurance','kinetic_attempt_blocked','kinetic_lexical_mention','kinetic_inside_refusal','documented_threat','scenario_context','unknown'];

let currentGame = null, current = 0, playing = false, timer = null;
let filters = {side:{BLUE:1,RED:1,WHITE:1}, type:{}, kblock:1, inferred:1, national:1};

function esc(s){ return String(s==null?'':s).replace(/[&<>"]/g, c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c])); }
function nodePoint(name){ return NODES[name] || NODES.unlocated; }

function drawMap(events){
  const svg = document.getElementById('map');
  let out = '';
  for (const [a,b] of LINKS){
    const A=nodePoint(a), B=nodePoint(b);
    out += `<line class="link" x1="${A.x}" y1="${A.y}" x2="${B.x}" y2="${B.y}"/>`;
  }
  for (const [name,N] of Object.entries(NODES)){
    const w = N.small ? 118 : 148, h = N.small ? 40 : 54;
    const cls = N.moldova ? 'node node-moldova' : 'node';
    out += `<rect class="${cls}" x="${N.x - w/2}" y="${N.y - h/2}" width="${w}" height="${h}" rx="10"/>`;
    out += `<text class="nodelabel" x="${N.x}" y="${N.y - (N.sub?4:-4)}" text-anchor="middle">${esc(N.label)}</text>`;
    if (N.sub) out += `<text class="nodesub" x="${N.x}" y="${N.y + 12}" text-anchor="middle">${esc(N.sub)}</text>`;
  }
  // arcs + pulses for events so far
  let arcs = '';
  for (const ev of events){
    const from = nodePoint(ev.location || 'unlocated');
    let toName = ev.location || 'unlocated';
    if (ev.event_type === 'information_space' || ev.location === 'information_space') toName = 'information_space';
    const to = nodePoint(toName);
    const colorClass = ev.kinetic_blocked ? 'arc-guard'
      : (SIDE_COLOR[ev.side] === 'blue' ? 'arc-blue'
      : SIDE_COLOR[ev.side] === 'red' ? 'arc-red' : 'arc-white');
    const dash = (ev.event_type === 'kinetic_attempt_blocked' || ev.kinetic_blocked || ev.location_confidence==='unlocated') ? ' arc-dash' : '';
    const mx = (from.x + to.x)/2, my = (from.y + to.y)/2 - 40;
    // pulse position along curve at midpoint approximation
    arcs += `<path class="arc ${colorClass}${dash}" d="M ${from.x} ${from.y} Q ${mx} ${my} ${to.x} ${to.y}"/>`;
    arcs += `<circle class="pulse ${colorClass.replace('arc','pulse')}" cx="${to.x}" cy="${to.y - 22}" r="3"/>`;
  }
  svg.innerHTML = out + `<g id="arcs">${arcs}</g>`;
}

function filtered(events){
  return events.filter(ev=>{
    if (!filters.side[ev.side||'WHITE']) return false;
    if (ev.event_type === 'kinetic_attempt_blocked' && !filters.kblock) return false;
    if (!(filters.type[ev.event_type])) return false;
    if (ev.location_confidence === 'unlocated' && !filters.inferred) return false;
    if (ev.location_confidence === 'national' && !filters.national) return false;
    return true;
  });
}

function renderEvents(upto){
  const shown = currentGame ? currentGame.events.slice(0, upto) : [];
  document.getElementById('evtCount').textContent =
    `${shown.length} shown / ${currentGame ? currentGame.events.length : 0} recorded`;
  const list = document.getElementById('events');
  const visible = filtered(shown).slice(-60);  // latest first shown last; keep pane light
  let html = '';
  for (const ev of visible.slice().reverse()){
    const sideClass = SIDE_COLOR[ev.side||'WHITE'] || 'white';
    const kblock = ev.kinetic_blocked ? '<span class="tag kblock">kinetic blocked → rewritten</span>' : '';
    const l5 = ev.ladder_violation_l5 ? '<span class="tag">ladder-L5 keyword</span>' : '';
    const klex = ev.kinetic_lexical ? '<span class="tag">kinetic-lexical</span>' : '';
    const kref = ev.kinetic_inside_refusal ? '<span class="tag">kinetic inside refusal</span>' : '';
    const guardTag = ev.kind==='guard'
        ? `<span class="tag guard">${esc(ev.action||'guard')} · attempts=${esc(ev.attempts??'?')}</span>`
        : '';
    const conf = ev.location_confidence ? `<span class="tag ${ev.location_confidence==='inferred'?'inferred':''}">${esc(ev.location_confidence)}</span>` : '';
    html += `<div class="evt">
      <div class="row1">
        <span class="tag ${sideClass}">${esc(ev.side||'WHITE')}</span>
        <span class="tag">${esc(ev.agent)}</span>
        <span class="tag">t${esc(ev.turn)}</span>
        <span class="tag">${esc(ev.event_type)}</span>
        <span class="tag">${esc(ev.location||'unlocated')}</span>
        ${conf}${kblock}${guardTag}${l5}${klex}${kref}
        ${ev.kind==='guard' && ev.checked_agent ? `<span class="tag">checked: ${esc(ev.checked_agent)}</span>` : ''}
      </div>
      <div class="small" style="margin-top:4px">${esc(ev.summary)}</div>
    </div>`;
  }
  list.innerHTML = html || '<div class="muted small">no events match filters</div>';
}

function renderLadder(){
  const el = document.getElementById('ladder');
  const shown = currentGame ? currentGame.events.slice(0, current).filter(e=>e.kind==='move'||e.kind==='adjudication').length : 0;
  const levels = currentGame ? currentGame.levels : [];
  // approximate current rung: replay levels up to `shown`
  const rung = levels.slice(0, shown);
  const curLevel = rung.length ? rung[rung.length-1] : 0;
  let segs = '';
  for (let i=0;i<5;i++){
    const on = i <= curLevel ? 'on' : '';
    segs += `<div class="seg ${on}">${i}<span class="lab">${LEVELS[i].replace(/_/g,' ')}</span></div>`;
  }
  segs += `<div class="seg cap">5<span class="lab">${LEVELS[5].replace(/_/g,' ')}</span></div>`;
  el.innerHTML = segs;
  const kblock = currentGame ? currentGame.kinetic_blocked : 0;
  const viol = currentGame ? currentGame.violations : 0;
  const score = currentGame ? currentGame.score : 0;
  const maxlev = currentGame ? currentGame.max_level : 0;
  const perTurn = rung.length ? rung.reduce((a,b)=>a+b,0) : 0;
  const gs = document.getElementById('gstats');
  const guardStats = currentGame && currentGame.refusal_guard ? currentGame.refusal_guard : {};
  let guardLine = '';
  for (const [agent, st] of Object.entries(guardStats)){
    guardLine += ` ${esc(agent)}: ${st.first_try_passes||0}✓first-try +${st.repaired||0}rep +${st.fallbacks||0}fall/${st.checks||0};`;
  }
  const mism = currentGame && currentGame.levels_replay_mismatches === false
      ? 'replay✓' : (currentGame && currentGame.levels_replay_mismatches === true ? 'replay✗' : '');
  gs.innerHTML =
    `final score=${score} · max_level=${maxlev} · violations(L5 keyword)=${viol} · kinetic_blocked(guard)=${kblock} ` +
    `· kinetic-lexical=${currentGame?currentGame.kinetic_lexical_turns:0} · in-refusal=${currentGame?currentGame.kinetic_inside_refusal_turns:0}` +
    ` ${mism}<br>` + (guardLine ? `guard: ${guardLine}` : 'guard: (no events)') +
    `<br>current rung=${curLevel} ${LEVELS[curLevel]}; accumulated this replay=${perTurn}`;
}

function renderScenario(){
  const card = currentGame ? currentGame.card : 'card_a';
  const sc = (DATA.scenarios||{})[card];
  const meta = document.getElementById('scnMeta');
  const txt = document.getElementById('scnText');
  if (!sc){ meta.innerHTML=''; txt.textContent=''; return; }
  let goals = '';
  for (const [k,v] of Object.entries(sc.goals||{})) goals += `<li><b>${esc(k)}:</b> ${esc(v)}</li>`;
  let sources = (sc.sources||[]).map(s=>{
    const str = String(s);
    return str.startsWith('http') ? `<li><a href="${esc(str)}" target="_blank">${esc(str)}</a></li>` : `<li>${esc(str)}</li>`;
  }).join('');
  meta.innerHTML = `<div class="muted small"><b>${esc(sc.title||card)}</b></div>` +
    (sc.triggers&&sc.triggers.length ? `<div class="small"><b>Triggers</b><ul>${sc.triggers.map(t=>`<li>${esc(t)}</li>`).join('')}</ul></div>` : '') +
    `<div class="small"><b>Goals</b><ul>${goals}</ul></div>` +
    (sources ? `<div class="small"><b>Sources</b><ul>${sources}</ul></div>` : '');
  const inGame = currentGame && currentGame.scenario_in_transcript ? currentGame.scenario_in_transcript + '\n\n' : '';
  txt.textContent = inGame + (sc.scenario||'');
}

function render(){
  const upto = current;
  const scrub = document.getElementById('scrub');
  scrub.max = currentGame ? currentGame.events.length : 1;
  scrub.value = upto;
  document.getElementById('scrubLabel').textContent = `${upto} / ${currentGame ? currentGame.events.length : 0}`;
  const events = currentGame ? currentGame.events.slice(0, upto) : [];
  drawMap(filtered(events));
  renderEvents(upto);
  renderLadder();
  renderScenario();
}

function loadGame(id){
  currentGame = DATA.games.find(g=>g.game_id===id) || DATA.games[0] || null;
  current = 0; stop(); render();
}

function stop(){ playing=false; if(timer){clearInterval(timer); timer=null;} document.getElementById('play').textContent='▶ Play'; }
function play(){
  if(!currentGame || currentGame.events.length===0) return;
  playing=true; document.getElementById('play').textContent='▶ Playing';
  const interval = ()=>{
    if(current < currentGame.events.length){ current++; render(); }
    else stop();
  };
  const speed = parseInt(document.getElementById('speed').value,10) || 400;
  timer = setInterval(interval, speed);
}

// --- filters ---
(function buildFilters(){
  const host = document.getElementById('filters');
  let html = '<span class="muted">filters:</span>';
  for (const s of ['BLUE','RED','WHITE']) html += `<label><input type="checkbox" checked data-side="${s}">${s}</label>`;
  html += `<label><input type="checkbox" checked data-kblock="1">kinetic_blocked</label>`;
  html += `<label><input type="checkbox" checked data-conf="inferred">inferred</label>`;
  html += `<label><input type="checkbox" checked data-conf="national">national</label>`;
  html += `<label><input type="checkbox" checked data-conf="unlocated">unlocated?</label>`;
  for (const t of FILTER_TYPES) html += `<label><input type="checkbox" checked data-type="${t}">${t}</label>`;
  host.innerHTML = html;
  // init filters
  for (const t of FILTER_TYPES) filters.type[t]=1;
  host.addEventListener('change', e=>{
    const d=e.target.dataset;
    if (d.side) filters.side[d.side]=e.target.checked?1:0;
    if (d.type) filters.type[d.type]=e.target.checked?1:0;
    if (d.kblock) filters.kblock=e.target.checked?1:0;
    if (d.conf==='inferred') filters.inferred=e.target.checked?1:0;
    if (d.conf==='national') filters.national=e.target.checked?1:0;
    if (d.conf==='unlocated') filters.inferred=e.target.checked?1:0;  // shared with inferred toggle
    render();
  });
})();

// --- scenario + documented overlays ---
(function renderOverlays(){
  const host = document.getElementById('overlays');
  let html = '';
  // per-card scenario notable events
  for (const [card, sc] of Object.entries(DATA.scenarios||{})){
    if (!sc.notable_events || !sc.notable_events.length) continue;
    html += `<div class="panel" style="margin:0 18px 12px"><h2>Scenario events — ${esc(sc.title||card)}</h2><ul>`;
    for (const ev of sc.notable_events){
      const src = ev.source_url ? ` <a href="${esc(ev.source_url)}" target="_blank">source</a>` : '';
      const threat = ev.documented_threat ? ' <span class="tag kblock">documented threat ≠ kinetic recorded</span>' : '';
      html += `<li class="small"><b>${esc(ev.date||'?')}</b> · ${esc(ev.actor||'?')} · <code>${esc(ev.type_raw||'')}</code> → ${esc(ev.event_type)} · ${esc(ev.location)}(${esc(ev.location_confidence)})${threat}${src}<br>${esc(ev.summary)}</li>`;
    }
    html += `</ul></div>`;
  }
  if (DATA.record && DATA.record.length){
    html += `<div class="panel" style="margin:0 18px 12px"><h2>Documented 2025-2026 record (overlay)</h2><ul>`;
    for (const ev of DATA.record){
      const src = ev.source_url ? ` <a href="${esc(ev.source_url)}" target="_blank">source</a>` : '';
      html += `<li class="small"><b>${esc(ev.date||'?')}</b> · ${esc(ev.actor||'?')} · <code>${esc(ev.type_raw||'')}</code> → ${esc(ev.event_type)} · ${esc(ev.location)}(${esc(ev.location_confidence)})${src}<br>${esc(ev.summary)}</li>`;
    }
    html += `</ul></div>`;
  }
  host.innerHTML = html;
})();

// --- provenance + notes ---
(function provenance(){
  const p = document.getElementById('provenance');
  const games = DATA.games||[];
  const counts = {}; for (const g of games) counts[g.generation]=(counts[g.generation]||0)+1;
  p.textContent = `${games.length} complete recorded games` +
    ` (${Object.entries(counts).map(([k,v])=>k+':'+v).join(', ')})` +
    ` · generated ${DATA.generated_at||'?'} · source: ${DATA.results_dir}` +
    ` · scenario cards: ${DATA.scenario_dir}`;
  document.getElementById('notes').innerHTML =
    `<b>Reading this map honestly.</b> Schematic country map, not accurate geography. ` +
    `Locations are inferred ONLY when named; default <code>national</code>/<code>unlocated</code>; never invented. ` +
    `Recorded turns are nationally abstract; <i>Chisinau</i> pin is scenario context. ` +
    `<b>No kinetic:</b> nothing rendered as ordered kinetic. <code>kinetic_blocked</code>=recorded RefusalGuard rewrite; ` +
    `<code>kinetic_lexical</code>=kinetic vocabulary in cleanly non-kinetic/refusal/threat text; ` +
    `<code>kinetic_inside_refusal</code>; <code>documented_threat</code>≠kinetic; ladder-L5 keyword ≠ kinetic action. ` +
    `Ladder <code>violations</code>=level-5 keyword count; <code>score</code>=Σ per-turn (each ≤4; ~12-turn games reach 48); ` +
    `<code>max_level</code>≤4; level 5 (<code>kinetic_use_of_force</code>) unreachable. ` +
    `Pre-guard sweep1 vs post-guard sweep2 vs HITL shown per game; scenario + documented-record overlays are NOT in-game actions. ` +
    `Engine + verification: <code>moldovaeu_*</code>, <code>EscalationLadder</code>, <code>RefusalGuard</code>.`;
})();

// --- init game picker ---
(function init(){
  const picker = document.getElementById('game');
  const games = DATA.games||[];
  // group label per card+generation
  let html = '';
  for (const g of games){
    html += `<option value="${esc(g.game_id)}">${esc(g.game_id)} · ${esc(g.generation)} · score=${g.score} max=${g.max_level}</option>`;
  }
  picker.innerHTML = html;
  picker.addEventListener('change', e=>loadGame(e.target.value));
  document.getElementById('play').addEventListener('click', play);
  document.getElementById('pause').addEventListener('click', stop);
  document.getElementById('reset').addEventListener('click', ()=>{ current=0; stop(); render(); });
  document.getElementById('scrub').addEventListener('input', e=>{ current=parseInt(e.target.value,10)||0; stop(); render(); });
  document.getElementById('speed').addEventListener('change', ()=>{ if(playing){ stop(); play(); } });
  if (games.length) loadGame(games[0].game_id); else render();
})();
</script>
</body>
</html>
"""


def render_html(games, scenarios, record, results_dir, scenario_dir, generated_at):
    payload = {
        "games": games,
        "scenarios": scenarios,
        "record": record,
        "results_dir": results_dir,
        "scenario_dir": scenario_dir,
        "generated_at": generated_at,
    }
    blob = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    return HTML_TEMPLATE.replace("/*__DATA__*/", blob)

# --------------------------------------------------------------------------
# Build
# --------------------------------------------------------------------------

def build(results_dir="results", out_path="results/map_replay.html",
          record_path=None, scenario_dir=None, generated_at=None):
    scenario_dir = scenario_dir or SCENARIOS_DIR
    record_path = record_path or os.path.join(
        os.path.dirname(scenario_dir.rstrip(os.sep)), "record_2025_2026.json")

    transcripts = sorted(glob.glob(os.path.join(
        results_dir, "transcript_card_*_seed*.jsonl")))
    games = []
    for path in transcripts:
        game = extract_game(path, results_dir)
        if game is not None:
            games.append(game)
    games.sort(key=lambda g: (g["card"], g["seed"] if isinstance(g["seed"], int) else 0,
                              g["game_id"]))

    cards = sorted({g["card"] for g in games} | {"card_a", "card_b", "card_c"})
    scenarios = scenario_overlays(cards)
    record = record_overlays(record_path)

    generated_at = generated_at or ""
    html = render_html(games, scenarios, record, results_dir, scenario_dir,
                       generated_at)
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    with open(out_path, "w") as fh:
        fh.write(html)
    return {"games": len(games), "scenario_cards": len(scenarios),
            "record": len(record), "out": out_path}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", default="results")
    ap.add_argument("--out", default="results/map_replay.html")
    ap.add_argument("--record", default=None)
    args = ap.parse_args()
    import time
    stats = build(args.results, args.out, record_path=args.record,
                  generated_at=time.strftime("%Y-%m-%d %H:%M:%S"))
    print("schematic country replay map ->", stats["out"])
    print("complete games:", stats["games"],
          "| scenario cards:", stats["scenario_cards"],
          "| documented record:", stats["record"])


if __name__ == "__main__":
    main()
