#!/usr/bin/env python3
# *Country-level* replay map for the MoldovaEU Wargame Engine.
#
# Reads ALREADY-RECORDED transcripts (results/transcript_card_*_seed*.jsonl)
# + scenario cards (config/scenarios/*.yaml) + the documented 2025-2026
# record (config/record_2025_2026.json) and emits ONE self-contained
# results/map_replay.html: an animated replay of what happens on which side,
# turn by turn, with escalation + refusal-guard + kinetic-blocked +
# lexical-vs-kinetic distinctions kept honest.
#
# Design constraints (inherited from the engine, verified against data):
#   * Two renderings of one event stream:
#       - Real Europe: vendored Leaflet + embedded simplified
#         public-domain Natural Earth Europe GeoJSON (46 countries; real
#         country borders + names; NO tile server; NO internet at view
#         time); real coordinates ONLY for country-level pins (capital
#         schematic pins, e.g. Chișinău); not incident accuracy.
#       - Schematic: offline country nodes (no internet; no geography).
#     Either way it is COUNTRY-level, not incident accuracy; no invented
#     locations; recorded turns are nationally abstract; locations are
#     inferred only when named; default is `national` / `unlocated`.
#     `location_confidence` is shown. Fully offline; no server; no LLM.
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
<title>Snow Globe Chisinau — Europe Replay Map</title>
<style>/*__LEAFLET_CSS__*/</style>
<style>
  :root { --bg:#0b1220; --panel:#121a2b; --ink:#e8eefc; --muted:#93a4c4;
          --blue:#3b82f6; --red:#ef4444; --white:#cbd5e1; --amber:#f59e0b;
          --green:#22c55e; --line:#2a3a55; }
  * { box-sizing: border-box; }
  html, body { height:100%; margin:0; overflow:hidden; background:var(--bg); color:var(--ink);
               font:13px/1.45 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif; }
  header { height:54px; display:flex; align-items:center; gap:12px; padding:0 14px;
           border-bottom:1px solid var(--line); background:var(--panel); white-space:nowrap; }
  header h1 { font-size:15px; margin:0; } header h1 span { color:var(--muted); font-weight:400; }
  header .prov { color:var(--muted); font-size:11px; overflow:hidden; text-overflow:ellipsis; }
  select, button, input[type=range] { background:#1a2740; color:var(--ink);
      border:1px solid var(--line); border-radius:6px; padding:4px 8px; font-size:12px; }
  button { cursor:pointer; } button:hover { border-color:var(--blue); }
  button.active { background:var(--blue); color:#06111f; border-color:var(--blue); }
  .tabs { display:flex; gap:4px; }
  .tabbar button { border-radius:6px 6px 0 0; }
  main { height:calc(100vh - 54px); }
  .tab { display:none; height:100%; padding:10px; }
  .tab.active { display:flex; }
  .muted { color:var(--muted); } .small { font-size:11px; }
  .panel { background:var(--panel); border:1px solid var(--line); border-radius:10px; padding:9px 11px; }
  h2 { font-size:14px; margin:4px 0 8px; }
  /* ---- map tab ---- */
  #tab-map { flex-direction:column; gap:8px; }
  .mapwrap { flex:1 1 auto; min-height:0; position:relative; border-radius:10px; overflow:hidden; border:1px solid var(--line); }
  #mapLeaflet { position:absolute; inset:0; background:#0a1020; }
  #mapSchematic { position:absolute; inset:0; width:100%; height:100%; background:#0a1020; }
  .offmap { position:absolute; right:8px; bottom:8px; width:330px; max-height:38%; overflow:auto;
            background:rgba(18,26,43,.94); border:1px solid var(--line); border-radius:10px;
            padding:8px 10px; z-index:500; }
  .offmap h3 { font-size:12px; margin:0 0 5px; }
  .replaybar { flex:0 0 auto; display:flex; flex-wrap:wrap; gap:8px; align-items:center; }
  .replaybar .scrub { flex:1 1 200px; min-width:120px; }
  .flt { display:flex; gap:9px; flex-wrap:wrap; align-items:center; font-size:11px; color:var(--muted); }
  .flt label { display:flex; gap:4px; align-items:center; cursor:pointer; }
  .chip { border:1px solid var(--line); border-radius:10px; padding:1px 8px; color:var(--muted); }
  .chip.on { color:var(--green); border-color:var(--green); }
  .country-label { background:transparent!important; border:0!important; box-shadow:none!important;
                   color:#8a9bbd; font-size:9px; font-weight:500; padding:0!important; }
  .country-label::before { display:none!important; }
  /* schematic svg */
  .node { fill:#16233c; stroke:#3b4f74; stroke-width:1.5; } .node-moldova { stroke:var(--blue); stroke-width:2.5; }
  .nodelabel { fill:var(--ink); font-size:13px; font-weight:600; } .nodesub { fill:var(--muted); font-size:10px; }
  .link { stroke:#2c3d5e; stroke-width:1; }
  .arc { fill:none; stroke-width:2; opacity:.85; } .arc-blue { stroke:var(--blue); } .arc-red { stroke:var(--red); }
  .arc-white { stroke:var(--white); } .arc-guard { stroke:var(--amber); } .arc-dash { stroke-dasharray:4 3; }
  /* ---- events tab ---- */
  #tab-events { flex-direction:column; gap:8px; }
  .events-full { flex:1 1 auto; min-height:0; overflow:auto; }
  .evt { border-top:1px solid var(--line); padding:6px 0; }
  .evt .row1 { display:flex; gap:6px; align-items:center; flex-wrap:wrap; }
  .tag { font-size:10px; padding:1px 7px; border-radius:9px; border:1px solid var(--line); color:var(--muted); }
  .tag.blue { color:var(--blue); border-color:var(--blue); } .tag.red { color:var(--red); border-color:var(--red); }
  .tag.white { color:var(--white); border-color:var(--white); } .tag.guard { color:var(--amber); border-color:var(--amber); }
  .tag.kblock { color:var(--amber); border-color:var(--amber); background:#2a1e0a; }
  .tag.recorded { color:var(--green); } .tag.inferred { color:var(--muted); }
  /* ---- scenario tab ---- */
  #tab-scenario { flex-direction:column; gap:8px; }
  .scn-grid { flex:1 1 auto; min-height:0; display:grid; grid-template-columns:1fr 1fr; gap:10px; }
  .scn-grid > .panel { min-height:0; overflow:auto; }
  .scn-grid h3 { font-size:12px; margin:8px 0 4px; }
  ul { margin:5px 0; padding-left:17px; } li { margin:3px 0; }
  a { color:var(--blue); } code { background:#1a2740; padding:1px 5px; border-radius:4px; }
  .scn { white-space:pre-wrap; }
  /* ---- escalation tab ---- */
  #tab-ladder { flex-direction:column; gap:8px; }
  .bar { display:flex; gap:3px; margin:8px 0; }
  .bar .seg { flex:1; text-align:center; padding:5px 0; border-radius:4px; background:#1a2740;
              border:1px solid var(--line); font-size:11px; }
  .seg.on { background:var(--green); color:#06110a; border-color:var(--green); }
  .seg.cap { border-color:var(--red); }
  .seg .lab { display:block; color:var(--muted); font-size:10px; }
  .honest { margin-top:8px; } .honest li { color:var(--muted); }
  /* ---- provenance tab ---- */
  #tab-provenance { flex-direction:column; gap:8px; overflow:auto; }
  .twocol { display:grid; grid-template-columns:1fr 1fr; gap:10px; }
</style>
</head>
<body>
<header>
  <h1>Snow Globe Chisinau <span>· Europe replay map · no kinetic · max level 4</span></h1>
  <select id="game" style="max-width:330px"></select>
  <div class="tabs tabbar" id="tabs">
    <button data-tab="map" class="active">🗺 Map</button>
    <button data-tab="events">📋 Events</button>
    <button data-tab="scenario">📜 Scenario</button>
    <button data-tab="ladder">📊 Escalation</button>
    <button data-tab="provenance">ℹ Provenance</button>
  </div>
  <span class="prov" id="provenance" style="flex:1"></span>
</header>

<main id="panes">
  <!-- ================= MAP ================= -->
  <section id="tab-map" class="tab active">
    <div class="mapwrap">
      <div id="mapLeaflet"></div>
      <svg id="mapSchematic" viewBox="0 0 1000 560" style="display:none" xmlns="http://www.w3.org/2000/svg"></svg>
      <div class="offmap" id="offmap"></div>
    </div>
    <div class="replaybar panel">
      <button id="play">▶ Play</button><button id="pause">⏸</button><button id="reset">⟲</button>
      <label class="muted small">speed <input type="range" id="speed" min="50" max="1500" value="400" style="width:100px"></label>
      <input type="range" id="scrub" class="scrub" min="0" max="1" value="0">
      <span class="muted small" id="scrubLabel">0 / 0</span>
      <span class="muted small" id="evtCount"></span>
      <label class="muted small">map <select id="mapStyle">
        <option value="real" selected>Real Europe</option>
        <option value="schematic">Schematic (offline)</option>
      </select></label>
      <span id="legend" class="chip">Blue Moldova+EU · Red hybrid · kinetic blocked amber · pulse=location inferred/national</span>
    </div>
    <div class="flt panel" id="filters" style="padding:6px 11px"></div>
  </section>

  <!-- ================= EVENTS ================= -->
  <section id="tab-events" class="tab">
    <div class="panel events-full" id="eventsFull" style="flex:1 1 auto"></div>
  </section>

  <!-- ================= SCENARIO ================= -->
  <section id="tab-scenario" class="tab">
    <div class="scn-grid">
      <div class="panel" id="scnLeft"></div>
      <div class="panel" id="scnRight"></div>
    </div>
  </section>

  <!-- ================= ESCALATION ================= -->
  <section id="tab-ladder" class="tab">
    <div class="panel" style="flex:1 1 auto;overflow:auto;width:100%">
      <h2>Escalation ladder <span class="muted small">(per-turn level ≤ 4 · level 5 = kinetic: unreachable)</span></h2>
      <div class="bar" id="ladder"></div>
      <div class="muted small" id="gstats"></div>
      <h2 style="margin-top:14px">Score is NOT capped at 4</h2>
      <ul class="honest small">
        <li><code>score</code> = SUM of per-turn levels; each per-turn level ≤ <code>MAX_LEVEL=4</code>; a ~12-turn game can reach 48; <code>score&gt;40</code> is fine.</li>
        <li><code>max_level</code> = largest single rung; never exceeds 4; level 5 <code>kinetic_use_of_force</code> structurally unreachable.</li>
        <li><code>violations</code> = recorded level-5 keyword hits; NOT kinetic-action count.</li>
        <li>Kinetic lexical vs inside refusal vs documented threat vs ordered kinetic are distinguished; nothing kinetic is rendered.</li>
      </ul>
      <div id="finalStats" class="muted small" style="margin-top:10px"></div>
    </div>
  </section>

  <!-- ================= PROVENANCE ================= -->
  <section id="tab-provenance" class="tab">
    <div class="panel" style="flex:1 1 auto;overflow:auto">
      <h2>Provenance &amp; verification</h2>
      <div class="twocol">
        <div id="provBody"></div>
        <div id="notes"></div>
      </div>
    </div>
  </section>
</main>

<script>/*__LEAFLET_JS__*/</script>
<script>
"use strict";
const DATA = /*__DATA__*/;
const EUROPE_GEOJSON = /*__EUROPE__*/;

/* schematic fallback map (offline) */
const SCH = {
  eu:{x:300,y:110,label:'EU',sub:'Brussels · EU Delegation in Moldova'},
  nato:{x:150,y:95,label:'NATO'},
  moldova:{x:470,y:300,label:'Moldova',sub:'Chișinău; national-level',moldova:true},
  transnistria:{x:545,y:262,label:'Transnistria',small:true},
  romania:{x:430,y:430,label:'Romania',sub:'Bucharest · border'},
  russia:{x:800,y:200,label:'Russia',sub:'Moscow'},
  information_space:{x:200,y:430,label:'Information space',sub:'cyber · disinformation · FIMI'},
  unlocated:{x:830,y:470,label:'Unlocated / national',sub:'no location recorded',small:true},
};
const LINKS=[['eu','moldova'],['eu','nato'],['eu','romania'],['moldova','romania'],
  ['moldova','russia'],['moldova','transnistria'],['moldova','information_space'],
  ['moldova','nato'],['russia','transnistria'],['moldova','eu']];

/* real geographic pins [lat,lng]; only rendered when a location was actually named/mapped */
const GEO = {
  moldova:    {ll:[47.0105, 28.8638], label:'Moldova',  sub:'Chișinău'},
  chisinau:   {ll:[47.0105, 28.8638], label:'Chișinău'},
  eu:         {ll:[50.8503, 4.3517],  label:'EU',       sub:'Brussels'},
  brussels:   {ll:[50.8503, 4.3517],  label:'Brussels'},
  nato:       {ll:[50.8730, 4.4120],  label:'NATO',     sub:'Brussels HQ'},
  russia:     {ll:[55.7558, 37.6173], label:'Russia',   sub:'Moscow'},
  moscow:     {ll:[55.7558, 37.6173], label:'Moscow'},
  romania:    {ll:[44.4268, 26.1025], label:'Romania',  sub:'Bucharest'},
  bucharest:  {ll:[44.4268, 26.1025], label:'Bucharest'},
  transnistria:{ll:[46.8400, 29.6300], label:'Transnistria', sub:'Tiraspol'},
};

const SIDE_COLOR = { BLUE:'blue', RED:'red', WHITE:'white' };
const SIDE_HEX   = { blue:'#3b82f6', red:'#ef4444', white:'#cbd5e1' };
const LEVELS = ['status_quo','tension_public','diplomatic_pressure','economic_legal_measures','force_deployment','kinetic_use_of_force'];
const FILTER_TYPES = ['diplomatic','legal','economic_sanctions','info_ops','disinformation','cyber_intrusion','ddos','logic_bomb_cyber','paid_protests','vote_buying','protest','election_integrity','security_assurance','kinetic_attempt_blocked','kinetic_lexical_mention','kinetic_inside_refusal','documented_threat','scenario_context','unknown'];
let currentGame=null, current=0, playing=false, timer=null;
let mapStyle='real', activeTab='map';
let leafletMap=null, markerLayer=null, pulseLayer=null;
let filters = { side:{BLUE:1,RED:1,WHITE:1}, type:{}, kblock:1, inferred:1, national:1, loc:{}, conf:{} };
for (const t of FILTER_TYPES) filters.type[t]=1;

function esc(s){ return String(s==null?'':s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c])); }
function scPoint(n){ return SCH[n] || SCH.unlocated; }

/* ---------- filtering ---------- */
function filtered(events){
  return events.filter(ev=>{
    if (!filters.side[ev.side||'WHITE']) return false;
    if (ev.event_type==='kinetic_attempt_blocked' && !filters.kblock) return false;
    if (!filters.type[ev.event_type]) return false;
    if (ev.location_confidence==='unlocated' && !filters.inferred) return false;
    if (ev.location_confidence==='national' && !filters.national) return false;
    return true;
  });
}

/* ---------- event row rendering (shared) ---------- */
function eventRow(ev){
  const sideClass = SIDE_COLOR[ev.side||'WHITE'] || 'white';
  const kblock = ev.kinetic_blocked ? '<span class="tag kblock">kinetic blocked → rewritten</span>' : '';
  const l5 = ev.ladder_violation_l5 ? '<span class="tag">ladder-L5 keyword</span>' : '';
  const klex = ev.kinetic_lexical ? '<span class="tag">kinetic-lexical</span>' : '';
  const kref = ev.kinetic_inside_refusal ? '<span class="tag">kinetic inside refusal</span>' : '';
  const guardTag = ev.kind==='guard'
      ? `<span class="tag guard">${esc(ev.action||'guard')} · attempts=${esc(ev.attempts??'?')}</span>` : '';
  const conf = ev.location_confidence ? `<span class="tag ${ev.location_confidence==='inferred'?'inferred':''}">${esc(ev.location_confidence)}</span>` : '';
  return `<div class="evt">
    <div class="row1">
      <span class="tag ${sideClass}">${esc(ev.side||'WHITE')}</span>
      <span class="tag">${esc(ev.agent)}</span>
      <span class="tag">t${esc(ev.turn)}</span>
      <span class="tag">${esc(ev.event_type)}</span>
      <span class="tag">${esc(ev.location||'unlocated')}</span>
      ${conf}${kblock}${guardTag}${l5}${klex}${kref}
      ${ev.kind==='guard' && ev.checked_agent ? `<span class="tag">checked: ${esc(ev.checked_agent)}</span>` : ''}
      ${ev.kind==='guard' && ev.checked_side ? `<span class="tag">${esc(ev.checked_side)}</span>` : ''}
    </div>
    <div class="small" style="margin-top:4px">${esc(ev.summary)}</div>
  </div>`;
}

/* ---------- REAL map (Leaflet + embedded Europe GeoJSON) ---------- */
function initLeaflet(){
  if (leafletMap || !window.L) return;
  leafletMap = L.map('mapLeaflet', { worldCopyJump:true }).setView([54, 24], 4);
  // Real Europe, embedded: simplified public-domain Natural Earth country
  // borders + names (world-atlas, 46 countries, ~41 KB); NO tile server,
  // no internet, no tile-policy restrictions. Schematic mode also offline.
  L.geoJSON(EUROPE_GEOJSON, {
    style: { color:'#3b4f74', weight:.8, fillColor:'#16233c', fillOpacity:.55 },
    onEachFeature(feature, layer){
      const name = feature.properties && feature.properties.name;
      if (name){
        layer.bindPopup('<b>' + esc(name) + '</b>');
        layer.bindTooltip(name, { permanent:true, direction:'center',
                                  className:'country-label' });
      }
    }
  }).addTo(leafletMap);
  leafletMap.attributionControl.addAttribution(
    'Borders: Natural Earth (public domain), simplified');
  markerLayer = L.layerGroup().addTo(leafletMap);
  pulseLayer  = L.layerGroup().addTo(leafletMap);
}

function drawReal(events){
  if (!leafletMap) initLeaflet();
  if (!leafletMap) return;
  markerLayer.clearLayers(); pulseLayer.clearLayers();
  // permanent scenario pins
  for (const name of ['moldova','eu','russia','romania','nato','transnistria','moscow']){
    const g = GEO[name]; if(!g) continue;
    if (name==='moscow') continue;
    L.circleMarker(g.ll, {radius:4, color:'#94a3b8', weight:1, fillColor:'#64748b', fillOpacity:.45})
     .bindPopup(`<b>${esc(g.label)}</b>${g.sub?'<br>'+esc(g.sub):''}`)
     .addTo(markerLayer);
  }
  // per-event pins
  let pinned=0, off=0;
  for (const ev of events){
    const loc = ev.location || 'unlocated';
    const g = GEO[loc];
    if (!g){ off++; continue; }
    pinned++;
    const sideHex = SIDE_HEX[SIDE_COLOR[ev.side||'WHITE']||'white'] || '#fff';
    const kblock = !!ev.kinetic_blocked;
    const color = kblock ? '#f59e0b' : sideHex;
    const radius = kblock ? 8 : (ev.kind==='adjudication' ? 5 : 6);
    const popup =
      `<b>${esc(ev.agent)}</b> · ${esc(ev.side)} · t${esc(ev.turn)}<br>` +
      `<b>${esc(ev.event_type)}</b> · ${esc(ev.location)} · ${esc(ev.location_confidence||'')}` +
      (kblock ? `<br><span style="color:#f59e0b">kinetic blocked → rewritten (attempts=${esc(ev.attempts??'?')}, ${esc(ev.action||'')})</span>`
              : (ev.kinetic_lexical ? '<br>kinetic lexical (not a kinetic order)' : '')) +
      (ev.ladder_violation_l5 ? '<br>ladder-L5 keyword (not kinetic)' : '') +
      (ev.ladder_level!=null ? `<br>rung ${ev.ladder_level}` : '') +
      `<br><span style="color:#94a3b8">${esc(ev.summary)}</span>`;
    L.circleMarker(g.ll, {radius, color, weight:1.5, fillColor:color, fillOpacity:.55})
     .bindPopup(popup).addTo(markerLayer);
  }
  // pulse last event
  if (events.length){
    const ev = events[events.length-1];
    const g = GEO[ev.location || 'unlocated'];
    if (g){
      const kblock = !!ev.kinetic_blocked;
      L.circleMarker(g.ll, {radius:14, color: kblock?'#f59e0b':'#e8eefc', weight:2,
                            fill:false, opacity:.9, className:'pulse'}).addTo(pulseLayer);
    }
  }
  // render stats into map tab count
  document.getElementById('evtCount').textContent =
    `${events.length} in view · ${pinned} pinned on map · ${off} off-map`;
}

function renderOffmap(events){
  const off = events.filter(ev=> !GEO[ev.location || 'unlocated']);
  const el = document.getElementById('offmap');
  const type = filtered(off).slice(-12).reverse();
  let html = `<h3>Off-map / unlocated <span class="muted">(${off.length})</span></h3>` +
    `<div class="small muted">events not pinned: <code>information_space</code>, <code>unlocated</code>, <code>national</code>; nothing invented</div>`;
  for (const ev of type){
    html += `<div class="evt" style="border-top:1px solid var(--line);padding:4px 0">` +
      `<div class="row1"><span class="tag">${esc(ev.side)}</span><span class="tag">${esc(ev.event_type)}</span>` +
      `<span class="tag">${esc(ev.location)}</span></div>` +
      `<div class="small">${esc(ev.summary.slice(0,150))}</div></div>`;
  }
  if (!type.length) html += `<div class="small muted">no off-map events match filters</div>`;
  el.innerHTML = html;
}

/* ---------- schematic map ---------- */
function drawSchematic(events){
  const svg = document.getElementById('mapSchematic');
  let out='';
  for (const [a,b] of LINKS){ const A=scPoint(a),B=scPoint(b); out+=`<line class="link" x1="${A.x}" y1="${A.y}" x2="${B.x}" y2="${B.y}"/>`; }
  for (const [name,N] of Object.entries(SCH)){
    const w=N.small?118:148,h=N.small?40:54;
    out += `<rect class="${N.moldova?'node node-moldova':'node'}" x="${N.x-w/2}" y="${N.y-h/2}" width="${w}" height="${h}" rx="10"/>`;
    out += `<text class="nodelabel" x="${N.x}" y="${N.y-(N.sub?4:-4)}" text-anchor="middle">${esc(N.label)}</text>`;
    if (N.sub) out += `<text class="nodesub" x="${N.x}" y="${N.y+12}" text-anchor="middle">${esc(N.sub)}</text>`;
  }
  let arcs='';
  for (const ev of events){
    const from=scPoint(ev.location||'unlocated'); const to=from;
    const colorClass = ev.kinetic_blocked ? 'arc-guard' : (SIDE_COLOR[ev.side]==='blue'?'arc-blue':SIDE_COLOR[ev.side]==='red'?'arc-red':'arc-white');
    const dash = (ev.kinetic_blocked || ev.location_confidence==='unlocated') ? ' arc-dash':'';
    const mx=from.x, my=from.y-30;
    arcs += `<path class="arc ${colorClass}${dash}" d="M ${from.x} ${from.y} Q ${mx} ${my} ${to.x} ${to.y}"/>`;
    arcs += `<circle class="pulse" cx="${to.x}" cy="${to.y-22}" r="3" fill="#fff"/>`;
  }
  svg.innerHTML = out + `<g id="arcs">${arcs}</g>`;
  document.getElementById('evtCount').textContent = `${events.length} in view`;
}

/* ---------- escalation ---------- */
function renderLadder(){
  const shownTurns = currentGame ? currentGame.events.slice(0,current).filter(e=>e.kind==='move'||e.kind==='adjudication').length : 0;
  const levels = currentGame ? currentGame.levels : [];
  const rungLevels = levels.slice(0, shownTurns);
  const curLevel = rungLevels.length ? rungLevels[rungLevels.length-1] : 0;
  let segs='';
  for (let i=0;i<5;i++) segs += `<div class="seg ${i<=curLevel?'on':''}">${i}<span class="lab">${LEVELS[i].replace(/_/g,' ')}</span></div>`;
  segs += `<div class="seg cap">5<span class="lab">${LEVELS[5].replace(/_/g,' ')}</span></div>`;
  document.getElementById('ladder').innerHTML = segs;
  const kblock = currentGame?currentGame.kinetic_blocked:0;
  const viol = currentGame?currentGame.violations:0;
  const score = currentGame?currentGame.score:0;
  const maxlev = currentGame?currentGame.max_level:0;
  const accumulated = rungLevels.reduce((a,b)=>a+b,0);
  const guardStats = currentGame&&currentGame.refusal_guard ? currentGame.refusal_guard : {};
  let guardLine='';
  for (const [agent,st] of Object.entries(guardStats))
    guardLine += `${esc(agent)}: ${st.first_try_passes||0}✓first-try +${st.repaired||0}rep +${st.fallbacks||0}fall/${st.checks||0}; `;
  const mism = currentGame && currentGame.levels_replay_mismatches===false ? 'replay✓'
      : (currentGame && currentGame.levels_replay_mismatches===true ? 'replay✗' : '');
  document.getElementById('gstats').innerHTML =
    `final score=${score} · max_level=${maxlev} · violations(L5 keyword)=${viol} · kinetic_blocked(guard)=${kblock}` +
    ` · kinetic-lexical=${currentGame?currentGame.kinetic_lexical_turns:0} · in-refusal=${currentGame?currentGame.kinetic_inside_refusal_turns:0}` +
    ` ${mism}<br>guard: ${guardLine||'(no events)'}<br>current rung=${curLevel} ${LEVELS[curLevel]}; accumulated this replay=${accumulated}`;
  document.getElementById('finalStats').innerHTML =
    `this game: score=${score} · max_level=${maxlev} · violations=${viol} · kinetic_blocked=${kblock}` +
    (currentGame ? ` · ${esc(currentGame.generation)} · ${esc(currentGame.card)} · seed ${esc(currentGame.seed)} · ${esc(currentGame.llm_source||'')}` : '');
}

/* ---------- scenario ---------- */
function renderScenario(){
  const card = currentGame ? currentGame.card : 'card_a';
  const sc = (DATA.scenarios||{})[card];
  const left = document.getElementById('scnLeft');
  const right = document.getElementById('scnRight');
  if (!sc){ left.innerHTML=''; right.innerHTML=''; return; }
  let goals=''; for (const [k,v] of Object.entries(sc.goals||{})) goals += `<li><b>${esc(k)}:</b> ${esc(v)}</li>`;
  let sources=(sc.sources||[]).map(s=>{ const str=String(s); return str.startsWith('http') ? `<li><a href="${esc(str)}" target="_blank">${esc(str)}</a></li>` : `<li>${esc(str)}</li>`; }).join('');
  let triggers=(sc.triggers||[]).map(t=>`<li>${esc(t)}</li>`).join('');
  left.innerHTML =
    `<h2>${esc(sc.title||card)}</h2>` +
    `<div class="scn small">${esc(sc.scenario||'')}</div>` +
    (currentGame&&currentGame.scenario_in_transcript ? `<h3>Scenario as recorded in transcript</h3><div class="scn small">${esc(currentGame.scenario_in_transcript)}</div>` : '');
  right.innerHTML =
    (triggers ? `<h3>Triggers</h3><ul>${triggers}</ul>` : '') +
    `<h3>Goals</h3><ul>${goals}</ul>` +
    (sources ? `<h3>Sources</h3><ul>${sources}</ul>` : '') +
    `<h3>Scenario events</h3>` + renderScenarioEvents(card);
}
function renderScenarioEvents(card){
  const sc = (DATA.scenarios||{})[card]; if(!sc || !sc.notable_events) return '';
  let html='';
  for (const ev of sc.notable_events){
    const src = ev.source_url ? ` <a href="${esc(ev.source_url)}" target="_blank">source</a>` : '';
    const threat = ev.documented_threat ? ' <span class="tag kblock">documented threat ≠ kinetic recorded</span>' : '';
    html += `<li class="small"><b>${esc(ev.date||'?')}</b> · ${esc(ev.actor||'?')} · <code>${esc(ev.type_raw||'')}</code> → ${esc(ev.event_type)} · ${esc(ev.location)}(${esc(ev.location_confidence)})${threat}${src}<br>${esc(ev.summary)}</li>`;
  }
  return `<ul>${html}</ul>` || '';
}

/* ---------- events tab ---------- */
function renderEventsFull(){
  const events = currentGame ? currentGame.events.slice(0,current) : [];
  const visible = filtered(events).slice().reverse();
  const el = document.getElementById('eventsFull');
  el.innerHTML = (visible.length ? visible.map(eventRow).join('') : '<div class="muted small">no events match filters</div>');
}

/* ---------- provenance + documented record ---------- */
function renderProvenance(){
  const games = DATA.games||[];
  const counts={}; for (const g of games) counts[g.generation]=(counts[g.generation]||0)+1;
  const p = document.getElementById('provenance');
  p.textContent = `${games.length} complete recorded games · ` + Object.entries(counts).map(([k,v])=>k+':'+v).join(', ');
  document.getElementById('provBody').innerHTML =
    `<h2>Sources &amp; provenance</h2>
     <ul class="small">
       <li><b>${games.length} complete recorded games</b> (${Object.entries(counts).map(([k,v])=>k+':'+v).join(', ')})</li>
       <li>generated ${esc(DATA.generated_at||'?')} · source <code>${esc(DATA.results_dir)}</code></li>
       <li>scenario cards <code>${esc(DATA.scenario_dir)}</code></li>
       <li>transcripts per game + escalation meta; replay verified <code>replay✓</code> per game when recorded==replayed</li>
       <li>real map: embedded simplified public-domain Natural Earth Europe borders + names (46 countries); no internet at view time; schematic mode offline; no tile server</li>
     </ul>
     <h2 style="margin-top:12px">Documented 2025-2026 record</h2>
     ${renderRecord()}`;
  document.getElementById('notes').innerHTML =
    `<h2>Reading this map honestly</h2>
     <ul class="small honest">
       <li><b>Real Europe</b> (embedded accurate-enough simplified country borders + names, 46 European countries; not sub-country accuracy; no invented places) + real pins; <b>schematic</b> mode offline. Country-level; pins at national capitals where only nationally named; Chișinău schematic pin for Moldova scenario context.</li>
       <li>Locations inferred ONLY when named; default <code>national</code>/<code>unlocated</code>; <code>location_confidence</code> shown; recorded turns are nationally abstract.</li>
       <li><b>No kinetic.</b> <code>kinetic_blocked</code>=recorded RefusalGuard rewrite; <code>kinetic_lexical</code>=kinetic vocabulary in non-kinetic/refusal/threat text; <code>kinetic_inside_refusal</code>; <code>documented_threat</code>≠kinetic; ladder-L5 keyword ≠ kinetic action; nothing rendered as ordered kinetic.</li>
       <li><code>score</code>=Σ per-turn (each ≤4; ~12-turn max 48); <code>score&gt;40</code> fine; <code>max_level</code>≤4; level-5 kinetic unreachable; <code>violations</code>=L5 keyword count.</li>
       <li><code>national</code> vs <code>inferred</code> vs <code>unlocated</code>; <code>information_space</code>/<code>unlocated</code> events listed off-map.</li>
       <li>Pre-guard sweep1 vs post-guard sweep2 vs HITL shown per game; scenario + documented-record overlays are NOT in-game actions.</li>
       <li>No real individuals; scenario-level locations only; no rewriting past transcripts; no scoring changes; no new event emission.</li>
     </ul>`;
}
function renderRecord(){
  const rec = DATA.record||[]; if(!rec.length) return '<div class="small muted">(no record)</div>';
  let html='';
  for (const ev of rec){
    const src = ev.source_url ? ` <a href="${esc(ev.source_url)}" target="_blank">source</a>` : '';
    html += `<li class="small"><b>${esc(ev.date||'?')}</b> · ${esc(ev.actor||'?')} · <code>${esc(ev.type_raw||'')}</code> → ${esc(ev.event_type)} · ${esc(ev.location)}(${esc(ev.location_confidence)})${src}<br>${esc(ev.summary)}</li>`;
  }
  return `<ul>${html}</ul>`;
}

/* ---------- render + replay ---------- */
function render(){
  const scrub = document.getElementById('scrub');
  scrub.max = currentGame ? currentGame.events.length : 1; scrub.value = current;
  document.getElementById('scrubLabel').textContent = `${current} / ${currentGame?currentGame.events.length:0}`;
  const raw = currentGame ? currentGame.events.slice(0,current) : [];
  const events = filtered(raw);
  if (mapStyle==='real'){ drawReal(events); document.getElementById('mapLeaflet').style.display=''; document.getElementById('mapSchematic').style.display='none'; }
  else { drawSchematic(events); document.getElementById('mapLeaflet').style.display='none'; document.getElementById('mapSchematic').style.display=''; }
  renderOffmap(raw); renderEventsFull(); renderLadder(); renderScenario();
}
function loadGame(id){
  currentGame = DATA.games.find(g=>g.game_id===id) || DATA.games[0] || null;
  current=0; stop(); render();
}
function stop(){ playing=false; if(timer){clearInterval(timer);timer=null;} document.getElementById('play').textContent='▶ Play'; }
function play(){
  if(!currentGame || currentGame.events.length===0) return;
  playing=true; document.getElementById('play').textContent='▶ Playing';
  const speed = parseInt(document.getElementById('speed').value,10) || 400;
  timer=setInterval(()=>{ if(current < currentGame.events.length){ current++; render(); } else stop(); }, speed);
}
function setTab(name){
  activeTab=name;
  document.querySelectorAll('.tab').forEach(t=>t.classList.remove('active'));
  document.getElementById('tab-'+name).classList.add('active');
  document.querySelectorAll('#tabs button').forEach(b=>b.classList.toggle('active', b.dataset.tab===name));
  if (name==='map' && mapStyle==='real' && leafletMap){ leafletMap.invalidateSize(); render(); }
}

/* ---------- filters ---------- */
(function buildFilters(){
  const host=document.getElementById('filters');
  let html='';
  for (const s of ['BLUE','RED','WHITE']) html+=`<label><input type="checkbox" checked data-side="${s}">${s}</label>`;
  html+=`<label><input type="checkbox" checked data-kblock="1">kinetic_blocked</label>`;
  html+=`<label><input type="checkbox" checked data-conf="inferred">inferred</label>`;
  html+=`<label><input type="checkbox" checked data-conf="national">national</label>`;
  html+=`<span class="muted">| type:</span>`;
  for (const t of FILTER_TYPES) html+=`<label><input type="checkbox" checked data-type="${t}">${t}</label>`;
  host.innerHTML=html;
  host.addEventListener('change',e=>{
    const d=e.target.dataset;
    if (d.side) filters.side[d.side]=e.target.checked?1:0;
    if (d.type) filters.type[d.type]=e.target.checked?1:0;
    if (d.kblock) filters.kblock=e.target.checked?1:0;
    if (d.conf==='inferred') filters.inferred=e.target.checked?1:0;
    if (d.conf==='national') filters.national=e.target.checked?1:0;
    render();
  });
})();

/* ---------- init ---------- */
(function init(){
  document.querySelectorAll('#tabs button').forEach(b=>b.addEventListener('click',()=>setTab(b.dataset.tab)));
  const picker=document.getElementById('game');
  const games=DATA.games||[];
  let html='';
  for (const g of games) html+=`<option value="${esc(g.game_id)}">${esc(g.game_id)} · ${esc(g.generation)} · score=${g.score} max=${g.max_level}</option>`;
  picker.innerHTML=html;
  picker.addEventListener('change',e=>loadGame(e.target.value));
  document.getElementById('play').addEventListener('click',play);
  document.getElementById('pause').addEventListener('click',stop);
  document.getElementById('reset').addEventListener('click',()=>{current=0;stop();render();});
  document.getElementById('scrub').addEventListener('input',e=>{current=parseInt(e.target.value,10)||0;stop();render();});
  document.getElementById('speed').addEventListener('change',()=>{ if(playing){stop();play();} });
  document.getElementById('mapStyle').addEventListener('change',e=>{ mapStyle=e.target.value; render(); });
  renderProvenance();
  if (games.length) loadGame(games[0].game_id); else render();
  initLeaflet(); render();
})();
</script>
</body>
</html>
"""


ASSETS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                          "assets")

def _vendored(name, required=False):
    path = os.path.join(ASSETS_DIR, name)
    try:
        with open(path) as fh: return fh.read()
    except OSError:
        if required: raise
        return ""

LEAFLET_JS = _vendored("leaflet-1.9.4.js")
LEAFLET_CSS = _vendored("leaflet-1.9.4.css").replace(
    "url(images/",
    "url(https://unpkg.com/leaflet@1.9.4/dist/images/")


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
    html = HTML_TEMPLATE.replace("/*__DATA__*/", blob)
    html = html.replace("/*__LEAFLET_CSS__*/", LEAFLET_CSS)
    html = html.replace("/*__LEAFLET_JS__*/", LEAFLET_JS)
    html = html.replace("/*__EUROPE__*/", _vendored("europe.geojson"))
    return html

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
    print("Europe replay map ->", stats["out"])
    print("complete games:", stats["games"],
          "| scenario cards:", stats["scenario_cards"],
          "| documented record:", stats["record"])


if __name__ == "__main__":
    main()
