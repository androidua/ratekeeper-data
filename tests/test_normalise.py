"""Each test is a real oddity found in a real bank's data on 2026-12-13."""

from conftest import codes, normalise, rules


def test_clean_bank_gives_a_complete_checklist():
    p = normalise("commbank")[0]["GoalSaver"]
    assert p["checklist_status"] == "structured"
    assert p["headline"] == {
        "base_rate": "0.001",
        "bonus_rate": "0.054",
        "total_rate": "0.055",
        "total_withheld_reason": None,
    }
    assert len(p["bonuses"]) == 1, "four balance bands with one rule should be one checklist"
    assert len(p["bonuses"][0]["tiers"]) == 4
    assert rules(p["bonuses"][0]) == {("MIN_DEPOSITS", "1"), ("DEPOSIT_BALANCE_INCREASED", "0.01")}


def test_ing_keeps_its_real_deposit_rule():
    """ING's $1,000 deposit rule equals its $1,000 balance band. An early version threw it away."""
    p = normalise("ing-bank-australia-ltd")[0]["Savings Maximiser"]
    bonus = p["bonuses"][0]
    assert rules(bonus) == {
        ("MIN_DEPOSIT_AMOUNT", "1000"),
        ("MIN_PURCHASES", "5"),
        ("DEPOSIT_BALANCE_INCREASED", "0.01"),
    }
    assert bonus["balance_caps_in_text"] == ["100000"]
    assert bonus["bonus_paid"] == "next_month"
    assert not p["listed"], "closed to new customers, but still held by existing ones"


def test_intro_length_that_disagrees_with_the_wording_is_flagged():
    p = normalise("ing-bank-australia-ltd")[0]["Savings Booster"]
    assert p["intro_rates"][0]["duration"] == "P1M"
    assert "INTRO_LENGTH_DISAGREES_WITH_TEXT" in p["review_flags"]


def test_nab_deadline_and_rules_found_in_text():
    p = normalise("national-australia-bank")[0]["NAB Reward Saver"]
    assert p["checklist_status"] == "needs_override"
    assert {"CONDITIONS_ONLY_IN_TEXT", "DEADLINE_IN_TEXT"} <= set(p["review_flags"])
    bonus = p["bonuses"][0]
    assert (bonus["deadline"], bonus["deadline_source"]) == ("second_last_business_day", "bank_wording")
    guesses = {(c["type"], c["value"]) for c in bonus["suggested_conditions"]}
    assert guesses == {("MIN_DEPOSITS", "1"), ("MAX_WITHDRAWALS", "0")}, "marketing text is not a growth rule"


def test_welcome_offer_published_as_a_bonus_is_not_a_monthly_checklist():
    p = normalise("national-australia-bank")[0]["NAB iSaver"]
    assert p["checklist_status"] == "no_monthly_bonus"
    assert "WELCOME_OFFER_PUBLISHED_AS_BONUS" in p["intro_rates"][0]["flags"]


def test_rule_hidden_in_text_blocks_a_half_complete_checklist():
    """Beyond Bank structures the $50 deposit but only mentions "no withdrawals" in a sentence."""
    p = normalise("beyond-bank-australia")[0]["Purple Bonus Saver"]
    assert p["checklist_status"] == "needs_override"
    assert "WITHDRAWAL_RULE_ONLY_IN_TEXT" in p["review_flags"]


def test_object_where_a_list_is_expected():
    products, warnings = normalise("mystate-bank")
    assert "OBJECT_WHERE_LIST_EXPECTED" in codes(warnings)
    assert products["Hello Saver account"]["base_rates"]


def test_duplicate_bonuses_are_never_added_together():
    p = normalise("mystate-bank")[0]["Bonus Saver"]
    assert p["headline"]["total_rate"] is None
    assert p["headline"]["total_withheld_reason"] == "several_bonuses"


def test_stacked_bonuses_wait_for_a_person():
    p = normalise("up")[0]["Up Saver"]
    assert p["headline"]["total_rate"] is None
    assert "SEVERAL_BONUSES" in p["review_flags"]


def test_percentages_become_decimals():
    """Traditional Credit Union writes 2.25 for 2.25%."""
    products, warnings = normalise("traditional-credit-union")
    assert "RATES_PUBLISHED_AS_PERCENTAGES" in codes(warnings)
    rates = {b["rate"] for p in products.values() for b in p["base_rates"]}
    assert "0.0225" in rates
    assert all(float(r) < 0.05 for r in rates)


def test_one_impossible_rate_is_held_back_not_rescaled():
    def typo(raw):
        raw["details"][raw["listed"][0]]["depositRates"][0]["rate"] = "5.4"

    _, warnings = normalise("commbank", typo)
    assert "RATE_IMPLAUSIBLE_HELD_BACK" in codes(warnings)
    assert "RATES_PUBLISHED_AS_PERCENTAGES" not in codes(warnings)


def test_intro_rate_that_is_probably_a_total_is_flagged():
    p = normalise("revolut")[0]["Revolut Instant Access Savings"]
    assert "INTRO_RATE_MAY_BE_A_TOTAL" in p["review_flags"]


def test_bonus_published_as_a_total_is_not_added_to_the_base():
    p = normalise("bank-of-queensland-limited")[0]["Kids Savings Account"]
    assert p["headline"]["total_withheld_reason"] == "bonus_may_already_be_a_total"


def test_second_account_is_flagged():
    """HomeME's $2,000 goes into a different account. Saying only "deposit $2,000" would mislead."""
    home = normalise("me-bank-me-go")[0]["HomeME"]
    boq = normalise("bank-of-queensland-limited")[0]["Smart Saver Account"]
    for p in (home, boq):
        assert p["checklist_status"] == "needs_override"
        assert {"OTHER_ACCOUNT_INVOLVED", "DEPOSIT_SOURCE_IN_TEXT"} <= set(p["review_flags"])


def test_age_rules_are_flagged():
    assert "DIFFERS_BY_AGE" in normalise("st-george-bank")[0]["Incentive Saver"]["review_flags"]


def test_zero_dollar_withdrawal_limit_means_no_withdrawals():
    p = normalise("qudos-bank")[0]["Bonus Saver"]
    assert rules(p["bonuses"][0]) == {("MIN_DEPOSIT_AMOUNT", "100"), ("MAX_WITHDRAWALS", "0")}


def test_last_updated_does_not_affect_the_hash():
    def touch(raw):
        for d in raw["details"].values():
            d["lastUpdated"] = "2030-01-01T00:00:00Z"

    before, after = normalise("commbank")[0], normalise("commbank", touch)[0]
    assert before["GoalSaver"]["content_hash"] == after["GoalSaver"]["content_hash"]


def test_rate_change_moves_the_content_hash_but_not_the_terms_hash():
    def cut(raw):
        for d in raw["details"].values():
            for r in d["depositRates"]:
                if r["depositRateType"] == "BONUS":
                    r["rate"] = "0.052"

    before, after = normalise("commbank")[0]["GoalSaver"], normalise("commbank", cut)[0]["GoalSaver"]
    assert before["content_hash"] != after["content_hash"]
    assert before["terms_hash"] == after["terms_hash"], "an override must survive an ordinary rate change"


def test_rubbish_never_crashes_the_run():
    def ruin(raw):
        raw["details"] = {
            "a": {"productId": "a", "name": None, "depositRates": "oops"},
            "b": {
                "productId": "b",
                "name": "B",
                "depositRates": [None, 7, {"depositRateType": "NEW", "rate": "n/a"}],
            },
            "c": {
                "productId": "c",
                "name": "C",
                "eligibility": "x",
                "features": {"additionalInfo": 5},
                "depositRates": {"depositRateType": "MYSTERY", "rate": 0.01, "tiers": [[]]},
            },
        }

    products, warnings = normalise("commbank", ruin)
    assert list(products) == ["C"]
    assert {"UNEXPECTED_TYPE", "RATE_NOT_A_NUMBER", "NON_STANDARD_RATE_TYPE"} <= codes(warnings)
