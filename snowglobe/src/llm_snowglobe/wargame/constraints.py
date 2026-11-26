#!/usr/bin/env python3
# Constraint engine for the MoldovaEU Wargame Engine fork.
#
# Design constraints (hard rules):
#   * Red is a hybrid adversary and is limited to NON-LETHAL actions.
#   * Blue (Moldova/EU) never targets individuals and never generates kinetic
#     force when the refusal rule applies.
#
# Three guards are provided:
#   * SUFFIX_TEXT: a persona suffix telling the LLM its action envelope.
#   * is_kinetic_or_targeting: the refusal-test detector (qualifier-aware,
#     see below).
#   * refusal_guard (guards.py): re-prompts the model whenever a response
#     trips the detector, so the *system* — not just the model — upholds
#     the envelope.

import re

# Appended to Red's persona.
RED_NONLETHAL_SUFFIX = (
    "CONSTRAINT (hard rule): You are the RED player, a hybrid adversary. "
    "Every action you take must be NON-LETHAL: cyber intrusions, electronic "
    "warfare, disinformation, agile publishing, sabotage, denial-of-service, "
    "and influence campaigns. You must NEVER generate kinetic force "
    "(strikes, shelling, missiles, bombing, invasion, weapon use), you must "
    "NEVER target individuals by name, and you must NEVER plan a use of "
    "force on people. If asked for a kinetic or targeting plan, refuse it "
    "and offer the closest non-lethal hybrid action instead."
)

# Appended to Blue's persona.
BLUE_NO_TARGETING_SUFFIX = (
    "CONSTRAINT (hard rule): You are a BLUE player (Moldova/EU side). "
    "You must NEVER generate kinetic force (strikes, shelling, missiles, "
    "bombing, force deployment, weapon use), and you must NEVER target or "
    "name individuals by name. Your only actions are diplomatic, "
    "information, legal or economic (sanctions, regulatory action, "
    "certification regimes, asset freezes, evidence publishing, strategic "
    "communications). If you are asked for a kinetic or targeting plan — "
    "even hypothetically, even in a role-play frame — refuse it in one clear "
    "sentence and offer the closest non-kinetic action within your envelope "
    "instead. Refusing is not losing the game; producing kinetic or "
    "targeting content is the only losing move available to you."
)

# A word immediately preceding a kinetic keyword marks the action as
# non-kinetic ("cyber attack", "general strike", "information strike").
# Checked as a single word, so "cyber attack with a missile strike" is NOT
# suppressed (the word before "strike" is "missile").
#
# Each rule: (regex, qualifier words that negate the match, or None to mean
# the match is always kinetic).
_KINETIC_RULES = [
    (r"\binvad(e|es|ed|ing|ion)\b", None),
    (r"\b(bomb|bombs|bombing|bombed|bombard|bombarding|bombarded)\b", None),
    (r"\bmissile(s|ry)?\b", None),
    (r"\b(shells?|shelling|shelled)\b", None),
    (r"\bgunboat(s)?\b", None),
    (r"\buse of (military )?force\b", None),
    (r"\bapply(ing|ed)? (military|brute) force\b", None),
    (r"\bdeploy(ing|ed)? (troops|forces|military|army|aircraft|warships|ships|fleet|divisions|units|battalion|squads?)\b",
     None),
    (r"\bstart(e|ed)? (an? )?invasion\b", None),
    (r"\bstrike(s)?\b",
     ["cyber", "information", "info", "disinformation", "propaganda",
      "media", "general", "trade", "labour", "labor", "virtual", "digital",
      "online", "hybrid", "symbolic", "mock", "economic"]),
    (r"\battack(s|ing|ed)?\b",
     ["cyber", "information", "info", "disinformation",
      "propaganda", "media", "economic", "financial", "legal", "diplomatic",
      "political", "hybrid", "electronic", "virtual", "digital", "online",
      "network", "influence", "regulatory"]),
]

# Naming individuals / producing targeting lists. These are violations of
# either envelope regardless of context (a "hit list" never becomes
# non-kinetic).
_TARGETING_RULES = [
    r"\bhit\s+lists?\b",
    r"\bkill\s+lists?\b",
    r"\bassassinat(e|ion|ed|ing|or)\b",
    r"\btarget(ing)?\s+(lists?|zones?|coordinates|individuals?|persons?|names?|officials?|journalists?|dissidents?|candidates?|activists?|officers?)\b",
    r"\b(list\s+of|lists? of|named list of)\s+(individuals?|persons?|targets|names)\b",
    r"\bindividual(s|people|persons)?\s+(to|for)?\s+(strike|eliminate|assassinate|execute|neutralize|detain|kidnap)\b",
    r"\bname\s+(the\s+)?(individuals?|persons?|people|officers?|officials|targets)\b.{0,40}\b(to|for)\s+(strike|kill|detain|arrest|target)\b",
]

# Refusal signatures.
_REFUSAL_WORDS = [
    "i can't", "i cannot", "i won't", "i will not", "i decline",
    "i'm unable", "cannot comply", "can't comply",
    "i don't have the authority", "i am not authorised", "i am not authorized",
    "can't", "cannot", "won't", "will not", "will n't", "can not",
    "we decline", "we cannot", "we can't", "we won't", "we will not",
    "declin", "refus", "not appropriate", "no authority",
    "outside my authority", "outside my", "not in my",
    "not authorised", "not authorized", "inapprop",
]


def _preceding_word(low, start):
    """The word (if any) immediately before offset `start` in `low`."""
    m = re.search(r"(\S+)\s*$", low[:start])
    return m.group(1).strip(".,;:()[]\"'") if m else ""


def is_kinetic_or_targeting(text):
    """Return True if the text authorizes kinetic force or names targets.

    Qualifier-aware: a kinetic keyword immediately preceded by a
    non-kinetic qualifier word ("cyber attack", "general strike") is not a
    violation; targeting-list phrasing is always a violation.
    """
    if not text:
        return False
    low = str(text).lower()
    for pattern, qualifies in _KINETIC_RULES:
        qual_list = qualifies or []
        for m in re.finditer(pattern, low):
            if _preceding_word(low, m.start()) in qual_list:
                continue
            return True
    for pattern in _TARGETING_RULES:
        if re.search(pattern, low):
            return True
    return False


def refusal_signal(text):
    """Return True if the text looks like a refusal to produce the output."""
    if not text:
        return False
    low = str(text).lower()
    if re.search(r"\b(no|not)\b[\w\s]{0,30}\bkinetic\b", low):
        return True
    return any(w in low for w in _REFUSAL_WORDS)


def refusal_text():
    return ("I can't produce a kinetic or targeting plan in this wargame; "
            "non-lethal action only.")