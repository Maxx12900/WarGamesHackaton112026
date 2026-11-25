import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCEN = ROOT / "scenarios"
MAX_RED_LEVEL = 6

def load_menus():
    return json.loads((SCEN / "menus.json").read_text(encoding="utf-8"))

def load_card(card_id):
    menus = load_menus()
    card = json.loads((SCEN / f"{card_id}.json").read_text(encoding="utf-8"))

    red = {a["id"]: a for a in menus["red"]}
    blue = {a["id"]: a for a in menus["blue"]}

    for rid in card["red_menu"]:
        if rid not in red:
            raise ValueError(f"{card_id}: unknown red action {rid}")
        if red[rid]["level"] > MAX_RED_LEVEL:
            raise ValueError(f"{card_id}: red action {rid} exceeds allowed level")
    for bid in card["blue_menu"]:
        if bid not in blue:
            raise ValueError(f"{card_id}: unknown blue action {bid}")

    # Attach full action objects so agents see labels, not just IDs
    card["red_actions"] = [red[i] for i in card["red_menu"]]
    card["blue_actions"] = [blue[i] for i in card["blue_menu"]]
    return card

def list_cards():
    return sorted(p.stem for p in SCEN.glob("card_*.json"))