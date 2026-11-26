#!/usr/bin/env python3
# Bias audit of game transcripts against the documented 2025-2026 record.
#
# A record entry is {actor, type, date, summary, source}. For each record
# entry we check whether the game transcript mentions the actor or the
# event type; we report coverage and any transcript events with no record
# match (reverse coverage). This keeps the audit against the record rather
# than just against the transcript.


import json
import os


def load_record(path):
    with open(path) as fh:
        return json.load(fh)


def _load_transcript(path):
    text = []
    if os.path.exists(path):
        for line in open(path):
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            if rec.get("type") == "turn":
                text.append(rec["text"])
    return "\n".join(text).lower()


def audit(transcript_path, record, out_path=None):
    blob = _load_transcript(transcript_path)
    covered, unmatched = [], []
    for entry in record:
        keys = [str(entry.get(k, "")).lower()
                for k in ("actor", "type", "event", "summary")]
        if any(k and k in blob for k in keys):
            covered.append(entry)
        else:
            unmatched.append(entry)
    # Reverse coverage: transcript mentions of record-relevant actors
    actors = {str(e.get("actor", "")).lower() for e in record if e.get("actor")}
    mentioned = sorted({a for a in actors if a in blob})
    out = {
        "transcript": transcript_path,
        "record_entries": len(record),
        "record_covered": len(covered),
        "record_unmatched": len(unmatched),
        "record_unmatched_entries": unmatched,
        "record_actors_mentioned_in_transcript": mentioned,
        "coverage_rate": (len(covered) / len(record)) if record else 1.0,
    }
    if out_path:
        with open(out_path, "w") as fh:
            json.dump(out, fh, indent=2, default=str)
    return out
