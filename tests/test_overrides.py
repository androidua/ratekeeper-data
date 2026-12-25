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


@pytest.mark.parametrize("missing", ["checked_by", "checked_on"])
def test_cannot_be_marked_checked_without_a_signature(missing):
    data = checked(nab()) | {missing: ""}
    with pytest.raises(overrides.OverrideError):
        overrides.parse(yaml.safe_dump(data), "unsigned.yaml")


def test_a_check_can_be_untimed_or_assisted():
    data = checked(nab()) | {"minutes_taken": "", "check_method": "assisted"}
    result = overrides.apply(nab(), overrides.parse(yaml.safe_dump(data), "assisted.yaml"))
    assert result["checklist_status"] == "override"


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


def test_intro_length_can_be_corrected_once_signed():
    p = normalise("ing-bank-australia-ltd")[0]["Savings Booster"]
    fix = {"intro_rates": [{"key": p["intro_rates"][0]["key"], "duration": "P4M"}]}
    draft = overrides.parse(overrides.draft(p), "draft") | fix
    assert overrides.apply(p, draft)["intro_rates"][0]["duration"] == "P1M", "drafts change nothing"
    result = overrides.apply(p, checked(p, **fix))
    assert result["intro_rates"][0]["duration"] == "P4M"
    assert result["intro_rates"][0]["tiers"] == p["intro_rates"][0]["tiers"], (
        "the rate still comes from the bank"
    )
    assert "INTRO_LENGTH_DISAGREES_WITH_TEXT" not in result["review_flags"]


def test_unknown_intro_rate_asks_for_a_fresh_check():
    p = normalise("ing-bank-australia-ltd")[0]["Savings Booster"]
    result = overrides.apply(p, checked(p, intro_rates=[{"key": "b-00000000", "duration": "P4M"}]))
    assert result["checklist_status"] == "override_needs_recheck"
    assert result["intro_rates"][0]["duration"] == "P1M"


def test_account_can_be_marked_closed_once_signed():
    p = normalise("mystate-bank")[0]["Bonus Saver"]
    closed = {"closed_to_new_customers": "true"}
    draft = overrides.parse(overrides.draft(p), "draft") | closed
    assert overrides.apply(p, draft)["listed"], "drafts change nothing"
    assert not overrides.apply(p, checked(p, **closed))["listed"]


def test_cut_off_time_is_published_only_once_signed():
    p = nab()
    draft = overrides.parse(overrides.draft(p), "draft")
    draft["bonuses"][0]["deadline_time"] = "17:00"
    assert overrides.apply(p, draft)["bonuses"][0]["deadline_time"] is None, "drafts change nothing"
    data = checked(p, bonuses=draft["bonuses"])
    result = overrides.apply(p, overrides.parse(yaml.safe_dump(data), "timed.yaml"))
    assert result["bonuses"][0]["deadline_time"] == "17:00"


def test_no_cut_off_time_is_null():
    assert overrides.apply(nab(), None)["bonuses"][0]["deadline_time"] is None
    assert overrides.apply(nab(), checked(nab()))["bonuses"][0]["deadline_time"] is None


@pytest.mark.parametrize("time", ["5pm", "24:00", "9:59", "17:60", ""])
def test_cut_off_time_must_be_24_hour(time):
    data = checked(nab())
    data["bonuses"][0]["deadline_time"] = time
    with pytest.raises(overrides.OverrideError):
        overrides.parse(yaml.safe_dump(data), "time.yaml")


def test_deadline_can_be_the_day_before_the_last_day():
    data = checked(nab())
    data["bonuses"][0]["deadline"] = "second_last_day"
    result = overrides.apply(nab(), overrides.parse(yaml.safe_dump(data), "day.yaml"))
    assert result["bonuses"][0]["deadline"] == "second_last_day"


def test_deadline_can_count_saturday_as_a_business_day():
    data = checked(nab())
    data["bonuses"][0]["deadline"] = "last_business_day_mon_to_sat"
    result = overrides.apply(nab(), overrides.parse(yaml.safe_dump(data), "saturday.yaml"))
    assert result["bonuses"][0]["deadline"] == "last_business_day_mon_to_sat"


def test_every_override_file_in_the_repo_is_valid():
    overrides.load_all(config.ROOT / "overrides")
