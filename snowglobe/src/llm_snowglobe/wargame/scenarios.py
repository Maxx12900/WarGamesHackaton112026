#!/usr/bin/env python3
# Loader for MoldovaEU scenario cards (YAML) from config/scenarios/.


import os
import yaml

SCENARIOS_DIR = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "..", "..", "config", "scenarios")
)


def load_card(card_id, path=SCENARIOS_DIR):
    """Return the scenario card dict for `card_id` (e.g. 'card_a')."""
    with open(os.path.join(path, f"{card_id}.yaml")) as fh:
        return yaml.safe_load(fh)


def list_cards(path=SCENARIOS_DIR):
    out = []
    for name in sorted(os.listdir(path)):
        if name.endswith(".yaml"):
            out.append(load_card(name[:-5], path)[ "card"])
    return out
