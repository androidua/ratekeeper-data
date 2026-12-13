import pytest

from cdr_savings import wording


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("on or before the second last banking day", "second_last_business_day"),
        ("Grow $100 by last business day of month", "last_business_day"),
        ("in the calendar month", None),
    ],
)
def test_deadline(text, expected):
    assert wording.deadline(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Grow your balance before the end of the month", True),
        ("Grow your savings by $100 or more", True),
        ("Grow your savings faster with bonus interest", False),
        ("No bonus interest is earned on balances greater than $200,000", False),
    ],
)
def test_growth_rules_are_told_apart_from_marketing(text, expected):
    assert bool(wording.GROWTH.search(text)) is expected


def test_caps_ignore_small_deposit_amounts():
    assert wording.balance_caps("balances up to $100,000 when you deposit up to $500") == [100_000]
    assert wording.balance_caps("balances up to $1 million") == [1_000_000]


def test_balance_limit_is_not_mistaken_for_the_deposit():
    text = "Receive bonus interest on balances up to $100,000 when you deposit $2,000 or more and make five or more Visa Debit Card purchases"
    assert wording.suggest_conditions(text) == [
        {"type": "MIN_DEPOSIT_AMOUNT", "value": "2000"},
        {"type": "MIN_PURCHASES", "value": "5"},
    ]
