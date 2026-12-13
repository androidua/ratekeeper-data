import pytest
import yaml

from cdr_savings import config, overrides
from conftest import normalise, rules


def nab():
    return normalise("national-australia-bank")[0]["NAB Reward Saver"]


def checked(product, **extra):
    data = overrides.parse(overrides.draft(product), "draft") | {
        "status": "checked",
        "checked_by": "Test Person",
        "checked_on": "2026-12-14",
        "minutes_taken": "6",
    }
    return data | extra


def test_draft_is_valid_and_changes_nothing():
    p = nab()
    draft = overrides.parse(overrides.draft(p), "draft")
    assert draft["status"] == "draft"
    result = overrides.apply(p, draft)
    assert result["checklist_status"] == "needs_override"
    assert result["override"] is None


def test_checked_override_wins_over_raw_data():
    result = overrides.apply(nab(), checked(nab()))
    assert result["checklist_status"] == "override"
    assert rules(result["bonuses"][0]) == {("MIN_DEPOSITS", "1"), ("MAX_WITHDRAWALS", "0")}
    assert all(c["source"] == "override" for c in result["bonuses"][0]["conditions"])
    assert result["override"]["checked_on"] == "2026-12-14"
    assert result["headline"]["total_rate"] == "0.055", "rates still come from the bank"


def test_bank_changing_its_wording_asks_for_a_fresh_check():
    result = overrides.apply(nab(), checked(nab(), checked_against="something older"))
    assert result["checklist_status"] == "override_needs_recheck"
    assert result["override"]["needs_recheck"]


@pytest.mark.parametrize("missing", ["checked_by", "checked_on", "minutes_taken"])
def test_cannot_be_marked_checked_without_a_signature(missing):
    data = checked(nab()) | {missing: ""}
    with pytest.raises(overrides.OverrideError):
        overrides.parse(yaml.safe_dump(data), "unsigned.yaml")


def test_rates_are_not_allowed_in_overrides():
    data = checked(nab()) | {"bonus_rate": "0.055"}
    with pytest.raises(overrides.OverrideError):
        overrides.parse(yaml.safe_dump(data), "rates.yaml")


def test_rate_rule_adds_stacked_bonuses():
    up = normalise("up")[0]["Up Saver"]
    keys = [g["key"] for g in up["bonuses"]]
    result = overrides.apply(up, checked(up, rate_rule={"method": "add_to_base", "bonuses": keys}))
    assert result["headline"]["total_rate"] == "0.0585"


def test_ignoring_a_duplicate_bonus():
    p = normalise("mystate-bank")[0]["Bonus Saver"]
    data = checked(p)
    data["bonuses"][1] = {"key": data["bonuses"][1]["key"], "ignore": "true"}
    assert len(overrides.apply(p, data)["bonuses"]) == 1


def test_every_override_file_in_the_repo_is_valid():
    overrides.load_all(config.ROOT / "overrides")
