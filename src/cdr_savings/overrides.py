"""Hand-checked conditions for accounts whose CDR data is incomplete.

One YAML file per product in overrides/. A file does nothing until a person sets `status: checked` and signs
it with their name, the date and the bank page they compared it against. Drafts are never published.

A checked override wins over the bank's raw data. If the bank later changes its wording, the override still
wins but is marked for a fresh check, because it was approved against words that no longer exist.
"""

import copy
import json
from decimal import Decimal
from functools import cache
from pathlib import Path

import yaml
from jsonschema import Draft202012Validator

from . import config
from .normalise import label, plain, unique


class OverrideError(Exception):
    """An override file has a mistake. The message names the file and the problem."""


@cache
def _validator() -> Draft202012Validator:
    return Draft202012Validator(json.loads((config.ROOT / "schema" / "override.schema.json").read_text()))


def parse(text: str, name: str) -> dict:
    # BaseLoader keeps every value as text, so a date stays "2026-12-13" and "1000" isn't turned into a number.
    data = yaml.load(text, Loader=yaml.BaseLoader)
    problems = [
        f"{'/'.join(map(str, e.path)) or 'file'}: {e.message}" for e in _validator().iter_errors(data)
    ]
    if problems:
        raise OverrideError(f"{name}: " + "; ".join(problems))
    return data


def load_all(folder: Path) -> dict[str, dict]:
    found: dict[str, dict] = {}
    for path in sorted(folder.glob("*.yaml")):
        data = parse(path.read_text(), path.name) | {"file": path.name}
        if data["product_id"] in found:
            raise OverrideError(
                f"{path.name}: {found[data['product_id']]['file']} already covers this product"
            )
        found[data["product_id"]] = data
    return found


def apply(product: dict, override: dict | None) -> dict:
    """Returns a copy of the product with a checked override applied. Drafts and None change nothing."""
    p = copy.deepcopy(product)
    p["override"] = None
    for g in p["bonuses"]:
        g["deadline_time"] = None  # only a checked override can name a cut-off time
    if not override or override["status"] != "checked":
        return p

    recheck = override["checked_against"] != p["terms_hash"]
    by_key = {g["key"]: g for g in p["bonuses"]}
    monthly = [g for g in p["bonuses"] if g["kind"] in {"monthly", "unclear"}]
    for entry in override["bonuses"]:
        g = by_key.get(entry["key"])
        if g is None:
            # The bank reworded the bonus, so its key changed. If there's only one it could be, use that.
            recheck = True
            if len(monthly) != 1 or len(override["bonuses"]) != 1:
                continue
            g = monthly[0]
        if entry.get("ignore") == "true":
            p["bonuses"].remove(g)
            continue
        g["kind"] = entry.get("kind", "monthly")
        g["conditions"] = [
            {
                "type": c["type"],
                "cdr_type": None,
                "kind": c.get("kind", "monthly"),
                "value": c.get("value") or None,
                "unit": _unit(c),
                "label": c.get("label") or label(c["type"], c.get("value") or None),
                "bank_wording": c.get("bank_wording") or None,
                "source": "override",
            }
            for c in entry["conditions"]
        ]
        g["flags"] = []
        g["deadline"] = entry["deadline"]
        g["deadline_time"] = entry.get("deadline_time")
        g["deadline_source"] = "override"
        g["bonus_paid"] = entry.get("bonus_paid", g["bonus_paid"])
        if cap := entry.get("balance_cap"):
            g["balance_caps_in_text"] = [cap]
        g["suggested_conditions"] = []

    intros = {g["key"]: g for g in p["intro_rates"]}
    for entry in override.get("intro_rates", []):
        g = intros.get(entry["key"])
        if g is None:
            recheck = True
            continue
        g["duration"] = entry["duration"]
        g["flags"] = [f for f in g["flags"] if not f.startswith("INTRO_LENGTH_")]
    # Some banks keep listing an account in their data after closing it to new customers.
    if override.get("closed_to_new_customers") == "true":
        p["listed"] = False

    p["headline"] = _headline(p, override)
    p["review_flags"] = unique(f for g in p["bonuses"] + p["intro_rates"] for f in g["flags"])
    p["checklist_status"] = "override_needs_recheck" if recheck else "override"
    p["override"] = {
        "checked_on": override["checked_on"],
        "bank_page": override["bank_page"],
        "needs_recheck": recheck,
    }
    return p


def _unit(c: dict) -> str | None:
    if not c.get("value"):
        return None
    return "AUD" if c["type"] in {"MIN_DEPOSIT_AMOUNT", "DEPOSIT_BALANCE_INCREASED"} else "COUNT"


def _headline(p: dict, override: dict) -> dict:
    """Override files never contain rates, because rates change. They say how to add up the live ones."""
    rule = override.get("rate_rule")
    out = dict(p["headline"])
    if not rule:
        return out
    by_key = {g["key"]: g for g in p["bonuses"]}
    groups = [by_key[k] for k in rule["bonuses"] if k in by_key]
    if len(groups) != len(rule["bonuses"]):
        return out | {"total_rate": None, "total_withheld_reason": "override_needs_recheck"}
    firsts = [next((t["rate"] for t in g["tiers"] if Decimal(t["rate"]) > 0), "0") for g in groups]
    bonus = sum(Decimal(r) for r in firsts)
    total = bonus + (Decimal(out["base_rate"] or 0) if rule["method"] == "add_to_base" else 0)
    return out | {"bonus_rate": plain(bonus), "total_rate": plain(total), "total_withheld_reason": None}


def draft(product: dict) -> str:
    """A pre-filled override file. The guesses come from the bank's wording and need a person to check them."""

    def quoted(value) -> str:
        return json.dumps(value, ensure_ascii=False)

    lines = [
        '# DRAFT. Nothing here is published until status is "checked".',
        "# 1. Open bank_page and compare every line below with what the bank says.",
        "# 2. Fix anything wrong. Delete conditions that don't apply.",
        "# 3. Fill in checked_by, checked_on and minutes_taken (empty if not timed), then change status to checked.",
        "",
        f"product_id: {quoted(product['id'])}",
        f"product_name: {quoted(product['bank_name'] + ' ' + product['name'])}",
        "status: draft",
        'checked_by: ""',
        'checked_on: ""',
        'minutes_taken: ""',
        f"bank_page: {quoted(product['bank_page'] or '')}",
        f"checked_against: {quoted(product['terms_hash'])}",
        f"# Why it needs checking: {', '.join(product['review_flags']) or 'nothing flagged'}",
    ]
    if product["bonus_notes"]:
        lines += ["# The bank also says, elsewhere in the same record:"]
        lines += [f"#   {note}" for note in product["bonus_notes"]]
    lines.append("bonuses:")
    for g in product["bonuses"]:
        if g["kind"] not in {"monthly", "unclear"}:
            continue
        rates = ", ".join(sorted({f"{Decimal(t['rate']) * 100:.2f}%" for t in g["tiers"]}))
        lines.append(f"  # Bonus rate today: {rates}. The bank's own words:")
        words = unique(g["wording"] + [c["bank_wording"] for c in g["conditions"]])
        lines += [f"  #   {w}" for w in words] or ["  #   (the bank published no wording)"]
        lines += [f"  - key: {g['key']}", "    conditions:"]
        guesses = {c["type"]: {"type": c["type"], "value": c["value"]} for c in g["suggested_conditions"]}
        for c in g["conditions"]:
            if c["kind"] == "monthly" and c["type"] != "OTHER":
                guesses[c["type"]] = {"type": c["type"], "value": c["value"]}
        for c in guesses.values() or [{"type": "OTHER", "value": None}]:
            lines.append(f"      - type: {c['type']}")
            if c["value"]:
                lines.append(f"        value: {quoted(c['value'])}")
            lines.append(f"        label: {quoted(label(c['type'], c['value']))}")
        lines += [
            f"    deadline: {g['deadline']}",
            '    # deadline_time: "17:00"   # only if the bank names a cut-off: 24-hour, Sydney time',
            f"    bonus_paid: {g['bonus_paid']}",
        ]
        if g["balance_caps_in_text"]:
            lines.append(f"    balance_cap: {quoted(g['balance_caps_in_text'][0])}")
    return "\n".join(lines) + "\n"
