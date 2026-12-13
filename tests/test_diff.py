import copy

from cdr_savings.diff import compare, diff_brand, percent
from conftest import normalise


def goal_saver():
    return normalise("commbank")[0]["GoalSaver"]


def with_bonus(rate):
    p = copy.deepcopy(goal_saver())
    for t in p["bonuses"][0]["tiers"]:
        t["rate"] = rate
    return p


def test_nothing_changed_means_no_events():
    assert compare(goal_saver(), goal_saver()) == []


def test_rate_change_is_one_neutral_event_across_all_bands():
    events = compare(goal_saver(), with_bonus("0.0515"))
    assert [e["type"] for e in events] == ["rate_changed"]
    assert events[0]["summary"] == "Bonus rate changed from 5.40% to 5.15%."
    assert len(events[0]["bands"]) == 4
    assert not events[0]["unusual"]


def test_huge_move_is_marked_unusual():
    assert compare(goal_saver(), with_bonus("0.005"))[0]["unusual"]


def test_condition_change_is_reported():
    new = copy.deepcopy(goal_saver())
    new["bonuses"][0]["conditions"][0]["value"] = "200"
    assert "conditions_changed" in [e["type"] for e in compare(goal_saver(), new)]


def test_closing_to_new_customers_is_reported():
    assert [e["type"] for e in compare(goal_saver(), goal_saver() | {"listed": False})] == [
        "closed_to_new_customers"
    ]


def test_when_our_code_changes_only_rates_are_trusted():
    new = with_bonus("0.05")
    new["bonuses"][0]["wording"] = ["reworded by us"]
    new["name"] = "Renamed by us"
    assert [e["type"] for e in compare(goal_saver(), new, rates_only=True)] == ["rate_changed"]


def test_first_sight_of_a_bank_is_silent_and_new_products_are_not():
    p = goal_saver()
    assert diff_brand({}, {"x": p}, "t", "2026-12-14") == []
    events = diff_brand({"x": p}, {"x": p, "y": p | {"name": "Other"}}, "t", "2026-12-14")
    assert [e["type"] for e in events] == ["product_added"]


def test_reissued_product_id_is_linked_to_the_old_one():
    old = goal_saver()
    new = {"x": old | {"listed": False}, "y": old | {"id": "commbank/y"}}
    events = diff_brand({"x": old}, new, "t", "2026-12-14")
    moved = next(e for e in events if e["type"] == "product_id_changed")
    assert (moved["old"], moved["new"]) == (old["id"], "commbank/y")


def test_percent_keeps_real_precision():
    assert [percent(r) for r in ("0.054", "0", "0.05125", None)] == [
        "5.40%",
        "0.00%",
        "5.125%",
        "not published",
    ]
