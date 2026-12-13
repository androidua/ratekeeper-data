"""Reads the bank's free text for rules that the structured fields leave out.

Why this exists: a bank can publish a tidy structured condition and still hide a second rule in a sentence.
Beyond Bank, for example, publishes "deposit $50" as data and mentions "no withdrawals" only in text. If we
trusted the structured part alone, the checklist would be wrong and a user could lose a month of interest.

Nothing here decides what a rule means. It spots hints and raises flags, and a person does the rest.
The one exception is `suggest_conditions`, which pre-fills draft overrides for a person to check.
"""

import re
from decimal import Decimal

NUMBER_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9, "ten": 10, "twelve": 12, "twenty": 20,
}  # fmt: skip
_NUM = r"(?:\d+|" + "|".join(NUMBER_WORDS) + ")"
_MONEY = r"\$\s?([\d,]+(?:\.\d+)?)\s*(k\b|m\b|million)?"

WITHDRAWAL = re.compile(r"withdraw|debit transfer|electronic debit", re.I)
PURCHASE = re.compile(r"purchase|card transaction|eligible transaction|debit card|bpay", re.I)
# "Grow your savings faster" is marketing. "Grow your balance" or "grow your savings by $100" is a rule.
GROWTH = re.compile(
    r"\bgrow(?:s|ing)?\b(?=[^.]{0,60}(?:balance|by at least|by \$|by any|account by))"
    r"|balance[^.]{0,80}(?:higher|greater(?! than \$)|increase)|increase[^.]{0,40}balance"
    r"|exceeds the total amount of withdraw",
    re.I,
)
DEPOSIT = re.compile(r"\bdeposit(?:s|ed|ing)?\b(?! account)|add money", re.I)
DEADLINE = re.compile(r"((?:second|2nd|third|3rd)[- ]last|last)\s+(?:business|banking|working)\s+day", re.I)
NEXT_MONTH = re.compile(r"(?:next|following)\s+(?:calendar\s+)?month|month after", re.I)
FIRST_MONTHS = re.compile(
    rf"first\s+{_NUM}\s+(?:calendar\s+)?(?:months|interest payments)|(?:for|of)\s+(?:a period of\s+)?{_NUM}\s+months"
    rf"|\b{_NUM}[- ]month\b|introductory|welcome bonus",
    re.I,
)
AGE = re.compile(
    r"\b(?:aged?|under|over)\s+(?:the age of\s+)?\d{2}\b(?!,)|\b\d{2}\s*(?:-\s*\d{2})?\s+(?:years|or (?:older|over|younger|under))",
    re.I,
)
LINKED = re.compile(r"\blinked\b|transaction account|everyday (?:edge )?account|go account|choice acco", re.I)
EXTERNAL = re.compile(r"\bexternal|from (?:a |an)?(?:non-|another |other )|another (?:bank|financial)", re.I)
TOTAL = re.compile(r"\btotal (?:interest )?(?:rate )?(?:of |will be )?\d", re.I)
LOCK = re.compile(r"\block\b|notice to (?:unlock|withdraw)", re.I)
CAP = re.compile(rf"(?:up\s?to|below|first|maximum of|under)\s+(?:and including\s+)?{_MONEY}", re.I)

# Which structured condition types answer each kind of rule found in text.
RULE_HINTS = {
    "WITHDRAWAL_RULE_ONLY_IN_TEXT": (WITHDRAWAL, {"MAX_WITHDRAWALS", "MAX_WITHDRAWAL_AMOUNT"}),
    "PURCHASE_RULE_ONLY_IN_TEXT": (PURCHASE, {"MIN_PURCHASES"}),
    "GROWTH_RULE_ONLY_IN_TEXT": (GROWTH, {"DEPOSIT_BALANCE_INCREASED"}),
    "DEPOSIT_RULE_ONLY_IN_TEXT": (
        DEPOSIT,
        {"MIN_DEPOSIT_AMOUNT", "MIN_DEPOSITS", "DEPOSIT_BALANCE_INCREASED"},
    ),
}


def money(amount: str, suffix: str | None) -> Decimal:
    value = Decimal(amount.replace(",", "").rstrip("."))
    scale = {"k": 1_000, "m": 1_000_000, "million": 1_000_000}.get((suffix or "").lower(), 1)
    return value * scale


def to_int(word: str) -> int:
    return int(word) if word.isdigit() else NUMBER_WORDS[word.lower()]


def mentions_monthly_rule(text: str) -> bool:
    return any(p.search(text) for p in (WITHDRAWAL, PURCHASE, GROWTH, DEPOSIT))


def rule_flags(text: str, types: set[str]) -> list[str]:
    """Rules the wording mentions that no structured condition covers."""
    # "Unlimited withdrawals" is a feature, not a rule.
    text = re.sub(r"unlimited withdrawals?", "", text, flags=re.I)
    return [
        code for code, (pattern, covers) in RULE_HINTS.items() if pattern.search(text) and not types & covers
    ]


def balance_caps(text: str) -> list[Decimal]:
    """Dollar limits such as "up to $100,000". Small amounts are ignored because they are usually deposits."""
    found = {money(*m.groups()) for m in CAP.finditer(text)}
    return sorted(v for v in found if v >= 5_000)


def deadline(text: str) -> str | None:
    """Which day the bank measures against, if the wording names one."""
    m = DEADLINE.search(text)
    if not m:
        return None
    word = m.group(1).lower()
    if word.startswith(("second", "2nd")):
        return "second_last_business_day"
    if word.startswith(("third", "3rd")):
        return "third_last_business_day"
    return "last_business_day"


def suggest_conditions(text: str) -> list[dict]:
    """A best guess at the checklist hidden in a sentence. Only ever used to pre-fill a draft override."""
    out = []
    # "on balances up to $100,000 when you deposit $2,000": drop the limit so it isn't read as the deposit.
    text = CAP.sub(" ", text)
    if m := re.search(rf"grow[^.$]{{0,80}}{_MONEY}|increase[sd]?[^.$]{{0,60}}{_MONEY}", text, re.I):
        amount = money(m.group(1) or m.group(3), m.group(2) or m.group(4))
        out.append({"type": "DEPOSIT_BALANCE_INCREASED", "value": f"{amount:f}"})
    elif GROWTH.search(text):
        out.append({"type": "DEPOSIT_BALANCE_INCREASED", "value": "0.01"})
    elif m := re.search(rf"deposit[^.$]{{0,60}}{_MONEY}|{_MONEY}[^.$]{{0,30}}deposit", text, re.I):
        amount = money(m.group(1) or m.group(3), m.group(2) or m.group(4))
        out.append({"type": "MIN_DEPOSIT_AMOUNT", "value": f"{amount:f}"})
    elif m := re.search(rf"at least ({_NUM}|a) (?:eligible )?deposit", text, re.I):
        count = 1 if m.group(1).lower() == "a" else to_int(m.group(1))
        out.append({"type": "MIN_DEPOSITS", "value": str(count)})
    if m := re.search(
        rf"\b({_NUM})\s+(?:or more\s+)?(?:\w+\s+){{0,4}}(?:purchases|card transactions|transactions)",
        text,
        re.I,
    ):
        out.append({"type": "MIN_PURCHASES", "value": str(to_int(m.group(1)))})
    if re.search(
        r"\bno (?:\w+ ){0,2}withdrawals?|not make a withdrawal|without (?:any )?withdraw", text, re.I
    ):
        out.append({"type": "MAX_WITHDRAWALS", "value": "0"})
    elif m := re.search(
        rf"no more than ({_NUM}) withdrawal|({_NUM}) or (?:less|fewer) withdrawal", text, re.I
    ):
        out.append({"type": "MAX_WITHDRAWALS", "value": str(to_int(m.group(1) or m.group(2)))})
    return out
