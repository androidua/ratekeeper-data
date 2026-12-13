"""Compares today's products with the last snapshot and describes what changed, neutrally.

We compare the content itself, never the bank's lastUpdated date. Some banks refresh that date daily without
changing anything.
"""

from collections import defaultdict
from decimal import Decimal

from .normalise import digest

# A move this big in one day is more likely to be a data mistake than a real change. It is still recorded,
# but marked so the app can hold the alert until a person has looked.
UNUSUAL_MOVE = Decimal("0.02")


def percent(rate: str | None) -> str:
    """0.054 becomes 5.40%. Keeps extra decimals only when the bank publishes them."""
    if rate is None:
        return "not published"
    text = f"{Decimal(rate) * 100:f}"
    whole, _, part = text.partition(".")
    return f"{whole}.{part.rstrip('0').ljust(2, '0')}%"


def rate_rows(product: dict) -> dict[str, dict[tuple, str]]:
    """Every published rate, keyed by where it applies, so the same slot can be compared across days."""
    out: dict[str, dict[tuple, str]] = {"base": {}, "bonus": {}, "intro": {}}

    def add(component: str, group: tuple, tier: dict) -> None:
        slot = (*group, tier["unit"], tier["min"], tier["max"])
        n = 0
        while (*slot, n) in out[component]:  # Revolut lists one band once per plan
            n += 1
        out[component][(*slot, n)] = tier["rate"]

    for tier in product["base_rates"]:
        add("base", (), tier)
    for g in product["bonuses"]:
        for tier in g["tiers"]:
            add("bonus", (g["cdr_rate_type"],), tier)
    for g in product["intro_rates"]:
        for tier in g["tiers"]:
            add("intro", (g["cdr_rate_type"], g["duration"]), tier)
    return out


def rules(product: dict) -> list:
    """The checklist rules only, without rates or wording."""
    return sorted(
        sorted(
            [c["type"], c["value"] or "", "" if c["value"] else c["bank_wording"] or ""]
            for c in g["conditions"]
        )
        for g in product["bonuses"]
    )


def words(product: dict) -> list:
    return product["bonus_notes"] + sorted(
        w for g in product["bonuses"] + product["intro_rates"] for w in g["wording"]
    )


def labels(product: dict) -> list[str]:
    return [c["label"] for g in product["bonuses"] for c in g["conditions"] if c["kind"] != "eligibility"]


NAMES = {"base": "Base rate", "bonus": "Bonus rate", "intro": "Introductory rate"}


def compare(old: dict, new: dict, rates_only: bool = False) -> list[dict]:
    """Events for one product. `rates_only` is used when our own code changed, so only facts we are sure came
    from the bank are reported."""
    events = []
    before, after = rate_rows(old), rate_rows(new)
    for part, name in NAMES.items():
        moves = defaultdict(list)
        for slot in before[part].keys() & after[part].keys():
            if before[part][slot] != after[part][slot]:
                moves[(before[part][slot], after[part][slot])].append({"min": slot[-3], "max": slot[-2]})
        for (was, now), bands in sorted(moves.items()):
            bands.sort(key=lambda b: Decimal(b["min"] or 0))
            events.append(
                {
                    "type": "rate_changed",
                    "component": part,
                    "old": was,
                    "new": now,
                    "bands": bands,
                    "unusual": abs(Decimal(now) - Decimal(was)) >= UNUSUAL_MOVE,
                    "summary": f"{name} changed from {percent(was)} to {percent(now)}.",
                }
            )
        if not rates_only and before[part].keys() != after[part].keys():
            events.append(
                {
                    "type": "rate_structure_changed",
                    "component": part,
                    "old": sorted(set(before[part].values())),
                    "new": sorted(set(after[part].values())),
                    "summary": f"{name}: the balance bands or offers it applies to have changed.",
                }
            )
    if old["listed"] and not new["listed"]:
        events.append(
            {
                "type": "closed_to_new_customers",
                "summary": "No longer in the bank's list of products open to new customers.",
            }
        )
    if new["listed"] and not old["listed"]:
        events.append(
            {
                "type": "open_to_new_customers",
                "summary": "Back in the bank's list of products open to new customers.",
            }
        )
    if rates_only:
        return events
    if rules(old) != rules(new):
        events.append(
            {
                "type": "conditions_changed",
                "old": labels(old),
                "new": labels(new),
                "summary": "The published bonus conditions have changed.",
            }
        )
    elif words(old) != words(new):
        events.append(
            {"type": "wording_changed", "summary": "The bank updated the wording of its rates or conditions."}
        )
    if old["effective_to"] != new["effective_to"]:
        events.append(
            {
                "type": "end_date_changed",
                "old": old["effective_to"],
                "new": new["effective_to"],
                "summary": "The end date on the bank's published terms has changed.",
            }
        )
    if old["name"] != new["name"]:
        events.append(
            {
                "type": "name_changed",
                "old": old["name"],
                "new": new["name"],
                "summary": "The bank renamed this product.",
            }
        )
    return events


def diff_brand(
    old: dict[str, dict], new: dict[str, dict], when: str, day: str, rates_only: bool = False
) -> list[dict]:
    """All events for one bank. An empty `old` means we are seeing this bank for the first time: no events."""
    if not old:
        return []
    out = []
    newly_closed = {
        p["name"].lower(): p
        for pid, p in new.items()
        if pid in old and old[pid]["listed"] and not p["listed"]
    }
    for pid, p in sorted(new.items()):
        if pid in old:
            found = compare(old[pid], p, rates_only)
        elif twin := newly_closed.get(p["name"].lower()):
            # Same name, new ID: the bank re-issued the product. The app needs this to keep following it.
            found = [
                {"type": "product_id_changed", "old": twin["id"], "new": p["id"],
                 "summary": "The bank gave this product a new ID."}
            ]  # fmt: skip
        else:
            found = [{"type": "product_added", "summary": "New in the bank's published product data."}]
        for e in found:
            e = {"product_id": p["id"], "bank_name": p["bank_name"], "product_name": p["name"], **e}
            out.append({"id": digest([day, e], 12), "detected_at": when, "detected_on": day, **e})
    return out
