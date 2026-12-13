"""Turns one bank's raw CDR record into our own simple, documented shape (see schema/products.schema.json).

Ground rules:
- Never crash on odd data. Record a warning, keep what is safe, and drop what is not.
- Never invent. If the numbers or rules are ambiguous, flag them and leave the answer out.
- Rates and dollars stay as decimal text ("0.054"), never floating point, so 5.40% can't become 5.3999%.
"""

import hashlib
import json
import re
from collections.abc import Iterable
from decimal import Decimal, InvalidOperation

from . import wording

# Raise this whenever the output of this file changes shape or meaning. The change detector then knows that
# differences in wording or conditions came from us and not from a bank.
NORMALISER_VERSION = 1

# CDR condition types that a person has to do again each month.
MONTHLY_TYPES = {
    "MIN_DEPOSIT_AMOUNT",
    "MIN_DEPOSITS",
    "DEPOSIT_BALANCE_INCREASED",
    "MIN_PURCHASES",
    "MAX_WITHDRAWALS",
    "MAX_WITHDRAWAL_AMOUNT",
}
# CDR condition types about who you are, not what you do each month.
ELIGIBILITY_TYPES = {"NEW_CUSTOMER", "NEW_CUSTOMER_TO_GROUP", "NEW_ACCOUNTS", "EXISTING_CUST", "ONLINE_ONLY"}
# The types our schema exposes. Anything else becomes OTHER and keeps its CDR name in `cdr_type`.
OUR_TYPES = {
    "MIN_DEPOSIT_AMOUNT",
    "MIN_DEPOSITS",
    "DEPOSIT_BALANCE_INCREASED",
    "MIN_PURCHASES",
    "MAX_WITHDRAWALS",
    "NEW_CUSTOMER",
    "OTHER",
}
DOLLAR_TYPES = {"MIN_DEPOSIT_AMOUNT", "DEPOSIT_BALANCE_INCREASED", "MAX_WITHDRAWAL_AMOUNT"}
BONUS_TYPES = {"BONUS", "BUNDLE_BONUS"}

# Flags that mean the checklist could be wrong until a person has looked.
BLOCKING_FLAGS = {
    "NO_CONDITIONS_PUBLISHED",
    "CONDITIONS_ONLY_IN_TEXT",
    "FREE_TEXT_CONDITION",
    "WITHDRAWAL_RULE_ONLY_IN_TEXT",
    "PURCHASE_RULE_ONLY_IN_TEXT",
    "GROWTH_RULE_ONLY_IN_TEXT",
    "DEPOSIT_RULE_ONLY_IN_TEXT",
    "CONDITION_VALUE_MISSING",
    "DEADLINE_IN_TEXT",
    "DIFFERS_BY_AGE",
    "OPTIONAL_LOCK_FEATURE",
    "SEVERAL_BONUSES",
    "BONUS_PURPOSE_UNCLEAR",
    "CONDITION_VALUE_UNUSUAL",
    # "Deposit $2,000" is misleading if the money has to go into a different account, or come from another bank.
    "OTHER_ACCOUNT_INVOLVED",
    "DEPOSIT_SOURCE_IN_TEXT",
}

# Counts above these are probably a bank typing a dollar amount into a "how many" field.
USUAL_MAXIMUM = {"MIN_DEPOSITS": 4, "MIN_PURCHASES": 30, "MAX_WITHDRAWALS": 5}


class Warnings:
    """Collects data-quality warnings so they can be logged, counted and published."""

    def __init__(self, brand: str):
        self.brand = brand
        self.items: list[dict] = []

    def add(self, code: str, product: str = "", detail: str = "") -> None:
        item = {"brand": self.brand, "product": product, "code": code, "detail": str(detail)[:200]}
        if item not in self.items:
            self.items.append(item)


# ---------------------------------------------------------------- small helpers


def as_list(value, warn: Warnings, product: str, what: str) -> list[dict]:
    """The standard says list. MyState sends a single object, so accept that and say so."""
    if value is None:
        return []
    if isinstance(value, dict):
        warn.add("OBJECT_WHERE_LIST_EXPECTED", product, what)
        value = [value]
    if not isinstance(value, list):
        warn.add("UNEXPECTED_TYPE", product, f"{what} was {type(value).__name__}")
        return []
    good = [v for v in value if isinstance(v, dict) and v]
    if len(good) != len([v for v in value if v]):
        warn.add("UNEXPECTED_TYPE", product, f"{what} held something that was not an object")
    return good


def to_decimal(value) -> Decimal | None:
    """Accepts "0.054", 0.054, "$1,000" and "00.01". Returns None for anything that is not a number."""
    if value is None or isinstance(value, bool):
        return None
    try:
        number = Decimal(re.sub(r"[$,\s]", "", str(value)))
    except InvalidOperation:
        return None
    return number if number.is_finite() else None


def plain(number: Decimal) -> str:
    """Decimal to tidy text: 0.0580000 becomes 0.058, 1000.00 becomes 1000."""
    text = f"{number:f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def clean(text) -> str:
    """One line, single spaces. The words themselves are never changed."""
    return re.sub(r"\s+", " ", str(text)).strip() if text else ""


def unique(items: Iterable) -> list:
    return list(dict.fromkeys(i for i in items if i))


def digest(value, length: int = 16) -> str:
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()[:length]


def real_date(value) -> str | None:
    """Banks use 9999-12-31 or 2999-12-30 to mean "no end date". Publish those as null."""
    text = str(value or "")
    return text if re.match(r"(19|20)\d\d-", text) else None


# ---------------------------------------------------------------- rates, bands and conditions


def publishes_percentages(details: Iterable[dict], limit: Decimal) -> bool:
    """True when a bank writes 2.25 for 2.25% instead of 0.0225.

    Decided for the whole bank, because "0.25" alone could be either. If most of its non-zero rates are
    impossibly high as decimals, they must be percentages.
    """
    rates = []
    for d in details:
        rows = d.get("depositRates")
        for row in rows if isinstance(rows, list) else []:
            value = to_decimal(row.get("rate")) if isinstance(row, dict) else None
            if value:
                rates.append(value)
    return bool(rates) and sum(r > limit for r in rates) * 2 > len(rates)


def read_rate(value, percent: bool, limit: Decimal, warn: Warnings, product: str) -> str | None:
    number = to_decimal(value)
    if number is None:
        warn.add("RATE_NOT_A_NUMBER", product, value)
        return None
    if percent:
        warn.add("RATES_PUBLISHED_AS_PERCENTAGES", product, value)
        number /= 100
    if number < 0 or number > limit:
        warn.add("RATE_IMPLAUSIBLE_HELD_BACK", product, value)
        return None
    return plain(number)


def read_band(tier: dict) -> dict:
    low, high = to_decimal(tier.get("minimumValue")), to_decimal(tier.get("maximumValue"))
    if high is not None and high >= 99_999_999:  # a stand-in for "no limit"
        high = None
    return {
        "unit": tier.get("unitOfMeasure") or "DOLLAR",
        "min": plain(low) if low is not None else None,
        "max": plain(high) if high is not None else None,
        "method": tier.get("rateApplicationMethod"),
    }


def label(kind: str, value: str | None) -> str:
    """A neutral plain-English line for a condition. The bank's own words are always published beside it."""

    def dollars(v: str) -> str:
        n = Decimal(v)
        return f"${n:,.0f}" if n == n.to_integral_value() else f"${n:,.2f}"

    if value is None:
        return "See the bank's wording"
    if kind == "MIN_DEPOSIT_AMOUNT":
        return f"Deposit at least {dollars(value)} in the month"
    if kind == "MIN_DEPOSITS":
        return f"Make at least {value} deposit{'' if value == '1' else 's'} in the month"
    if kind == "DEPOSIT_BALANCE_INCREASED":
        if Decimal(value) <= 1:
            return "Have a higher balance at the end of the month, not counting interest"
        return f"Grow your balance by at least {dollars(value)} in the month, not counting interest"
    if kind == "MIN_PURCHASES":
        return f"Make at least {value} eligible purchase{'' if value == '1' else 's'} in the month"
    if kind == "MAX_WITHDRAWALS":
        if value == "0":
            return "Make no withdrawals in the month"
        return f"Make no more than {value} withdrawal{'' if value == '1' else 's'} in the month"
    return "See the bank's wording"


def read_conditions(raw, bands: list[dict], warn: Warnings, product: str, what: str) -> list[dict]:
    out = []
    for c in as_list(raw, warn, product, what):
        cdr_type = c.get("rateApplicabilityType")
        text = clean(c.get("additionalInfo"))
        value = None
        if cdr_type not in MONTHLY_TYPES | ELIGIBILITY_TYPES | {"OTHER"}:
            warn.add("NON_STANDARD_CONDITION_TYPE", product, cdr_type)
        if cdr_type in MONTHLY_TYPES:
            number = to_decimal(c.get("additionalValue"))
            if number is not None:
                value = plain(number)
            # Some banks fill in a deposit condition with zero, or with the bottom of the balance band.
            # Neither is something a person has to do. Only drop it when the bank wrote nothing about it:
            # ING's real $1,000 deposit rule happens to match its $1,000 band, and dropping it would be a
            # costly mistake.
            band_starts = {b["min"] for b in bands}
            if (
                cdr_type == "MIN_DEPOSIT_AMOUNT"
                and not text
                and (number == 0 or (number and value in band_starts))
            ):
                warn.add("DEPOSIT_CONDITION_IGNORED", product, f"value {value}")
                continue

        if cdr_type in MONTHLY_TYPES:
            kind = "monthly"
        elif cdr_type in ELIGIBILITY_TYPES:
            kind = "eligibility"
        elif wording.FIRST_MONTHS.search(text):
            kind = "eligibility"
        else:
            kind = "monthly" if wording.mentions_monthly_rule(text) else "unknown"

        ours = cdr_type if cdr_type in OUR_TYPES else "OTHER"
        unit = None if value is None else ("AUD" if cdr_type in DOLLAR_TYPES else "COUNT")
        if cdr_type in {"NEW_CUSTOMER_TO_GROUP", "NEW_ACCOUNTS"}:
            ours = "NEW_CUSTOMER"
        if cdr_type == "MAX_WITHDRAWAL_AMOUNT" and value == "0":
            ours, unit = "MAX_WITHDRAWALS", "COUNT"  # "withdraw at most $0" means no withdrawals
        out.append(
            {
                "type": ours,
                "cdr_type": cdr_type,
                "kind": kind,
                "value": value,
                "unit": unit,
                "label": label(ours, value),
                "bank_wording": text or None,
                "source": "cdr",
            }
        )
    return out


def merge_conditions(conditions: list[dict]) -> list[dict]:
    """Banks often repeat a condition at rate level and again at band level. Keep one of each."""
    seen: dict[tuple, dict] = {}
    for c in conditions:
        key = (c["type"], c["value"], None if c["value"] else c["bank_wording"])
        if key not in seen:
            seen[key] = c
        elif not seen[key]["bank_wording"]:
            seen[key]["bank_wording"] = c["bank_wording"]
    return sorted(seen.values(), key=lambda c: (c["kind"] != "monthly", c["type"], c["value"] or ""))


# ---------------------------------------------------------------- grouping rate rows into bonuses


def read_rows(detail: dict, percent: bool, limit: Decimal, warn: Warnings) -> list[dict]:
    """Flatten depositRates into rows: one rate, its bands, its conditions and every word attached to it."""
    name = clean(detail.get("name"))
    rows = []
    for raw in as_list(detail.get("depositRates"), warn, name, "depositRates"):
        rate = read_rate(raw.get("rate"), percent, limit, warn, name)
        if rate is None:
            continue
        tiers = as_list(raw.get("tiers"), warn, name, "tiers")
        bands = [read_band(t) for t in tiers]
        conditions = read_conditions(raw.get("applicabilityConditions"), bands, warn, name, "rate conditions")
        for t in tiers:
            conditions += read_conditions(
                t.get("applicabilityConditions"), bands, warn, name, "tier conditions"
            )
        words = [clean(raw.get("additionalValue")), clean(raw.get("additionalInfo"))]
        words += [clean(t.get("additionalInfo")) for t in tiers]
        rows.append(
            {
                "cdr_rate_type": raw.get("depositRateType"),
                "rate": rate,
                "bands": unique_bands(bands),
                "conditions": merge_conditions(conditions),
                "duration": duration(raw.get("additionalValue")),
                # Codes such as P4M or "BONUS" are not sentences, so they are not wording.
                "wording": unique(w for w in words if " " in w),
            }
        )
    return rows


def unique_bands(bands: list[dict]) -> list[dict]:
    out = []
    for b in bands:
        if b not in out:
            out.append(b)
    return out


def duration(value) -> str | None:
    text = str(value or "").strip().upper()
    return text if re.fullmatch(r"P(?:\d+[YMWD])+", text) else None


def all_text(row: dict) -> str:
    return " ".join(row["wording"] + [c["bank_wording"] for c in row["conditions"] if c["bank_wording"]])


def classify_bonus(row: dict) -> str:
    """Is this bonus something you earn every month, a welcome offer, or something else?"""
    text = all_text(row)
    kinds = {c["kind"] for c in row["conditions"]}
    long_offer = bool(row["duration"]) and row["duration"] != "P1M"
    if (
        "monthly" in kinds
        and not long_offer
        and any(c["cdr_type"] in MONTHLY_TYPES for c in row["conditions"])
    ):
        return "monthly"
    if long_offer or wording.FIRST_MONTHS.search(text):
        return "introductory"
    if "monthly" in kinds or wording.mentions_monthly_rule(text):
        return "monthly"
    if kinds == {"eligibility"}:
        return "other"
    return "unclear"


def group_rows(rows: list[dict]) -> list[dict]:
    """Join rows that differ only by balance band, so each distinct checklist appears once."""
    groups: dict[str, dict] = {}
    for row in rows:
        # With structured rules, those define the group. Without them, the wording does.
        structured = [(c["type"], c["value"]) for c in row["conditions"] if c["cdr_type"] in MONTHLY_TYPES]
        identity = [row["cdr_rate_type"], row["kind"], row["duration"], structured or row["wording"]]
        key = "b-" + digest(identity, 8)
        g = groups.setdefault(
            key,
            {"key": key, "kind": row["kind"], "cdr_rate_type": row["cdr_rate_type"], "duration": row["duration"],
             "tiers": [], "conditions": [], "wording": []},
        )  # fmt: skip
        for band in row["bands"] or [{"unit": "DOLLAR", "min": None, "max": None, "method": None}]:
            tier = {"rate": row["rate"], **band}
            if tier not in g["tiers"]:
                g["tiers"].append(tier)
        g["conditions"] = merge_conditions(g["conditions"] + row["conditions"])
        g["wording"] = unique(g["wording"] + row["wording"])
    for g in groups.values():
        g["tiers"].sort(key=lambda t: (t["unit"], Decimal(t["min"] or 0), t["rate"]))
    return sorted(groups.values(), key=lambda g: (-max(Decimal(t["rate"]) for t in g["tiers"]), g["key"]))


def bonus_notes(detail: dict, warn: Warnings) -> list[str]:
    """Bank wording outside the rate table that talks about earning the bonus.

    Bankwest's "deposit by the last business day" and BOQ's "into your linked account" only appear here.
    """
    name = clean(detail.get("name"))
    texts = [clean(detail.get("description"))]
    for part in ("features", "eligibility"):
        for item in as_list(detail.get(part), warn, name, part):
            texts += [clean(item.get("additionalInfo"))]
    return unique(t for t in texts if re.search(r"bonus", t, re.I) and wording.mentions_monthly_rule(t))


def bonus_flags(g: dict, notes: list[str]) -> list[str]:
    """Reasons a person should look at this bonus before anyone relies on its checklist."""
    text = " ".join([all_text(g), *notes])
    structured = {c["cdr_type"] for c in g["conditions"] if c["cdr_type"] in MONTHLY_TYPES}
    flags = []
    if not structured:
        flags.append("CONDITIONS_ONLY_IN_TEXT" if text else "NO_CONDITIONS_PUBLISHED")
    else:
        flags += wording.rule_flags(text, structured)
        if any(c["type"] == "OTHER" and c["kind"] != "eligibility" for c in g["conditions"]):
            flags.append("FREE_TEXT_CONDITION")
        if any(c["cdr_type"] in MONTHLY_TYPES and c["value"] is None for c in g["conditions"]):
            flags.append("CONDITION_VALUE_MISSING")
        if any(
            c["value"] and Decimal(c["value"]) > USUAL_MAXIMUM.get(c["cdr_type"], 10**9)
            for c in g["conditions"]
        ):
            flags.append("CONDITION_VALUE_UNUSUAL")
    checks = {
        "DEADLINE_IN_TEXT": wording.DEADLINE,
        "PAID_NEXT_MONTH_IN_TEXT": wording.NEXT_MONTH,
        "DIFFERS_BY_AGE": wording.AGE,
        "OTHER_ACCOUNT_INVOLVED": wording.LINKED,
        "DEPOSIT_SOURCE_IN_TEXT": wording.EXTERNAL,
        "OPTIONAL_LOCK_FEATURE": wording.LOCK,
        "RATE_MAY_BE_A_TOTAL": wording.TOTAL,
    }
    flags += [code for code, pattern in checks.items() if pattern.search(text)]
    if "MIN_PURCHASES" in structured:
        flags.append("OTHER_ACCOUNT_INVOLVED")  # nobody can tap a savings account at a shop
    if text_caps(g):
        flags.append("BALANCE_CAP_ONLY_IN_TEXT")
    return unique(flags)


def text_caps(g: dict) -> list[str]:
    """Balance limits the wording mentions that no balance band reflects (within $1)."""
    edges = [Decimal(t[k]) for t in g["tiers"] for k in ("min", "max") if t["unit"] == "DOLLAR" and t[k]]
    caps = wording.balance_caps(all_text(g))
    return [plain(c) for c in caps if not any(abs(c - e) <= 1 for e in edges)]


# ---------------------------------------------------------------- the product


def base_for(base: list[dict], balance: str | None) -> str | None:
    """The base rate that applies at a given balance, falling back to the lowest band."""
    if not base:
        return None
    target = Decimal(balance or 0)
    matches = [b for b in base if b["unit"] == "DOLLAR" and Decimal(b["min"] or 0) <= target]
    return (matches[-1] if matches else base[0])["rate"]


def headline(base: list[dict], monthly: list[dict], flags: list[str], max_total: Decimal) -> dict:
    """Base + bonus for the lowest balance band that earns a bonus, or an honest null with the reason.

    The standard says a bonus rate is added to the base rate. We only do that sum when there is exactly one
    of each to add and the answer is believable. Everything else waits for a person.
    """
    paying = [t for t in monthly[0]["tiers"] if Decimal(t["rate"]) > 0] if len(monthly) == 1 else []
    tier = paying[0] if paying else None
    base_rate = base_for(base, tier["min"] if tier and tier["unit"] == "DOLLAR" else None)
    out = {
        "base_rate": base_rate,
        "bonus_rate": tier["rate"] if tier else None,
        "total_rate": None,
        "total_withheld_reason": None,
    }
    if not monthly:
        out["total_withheld_reason"] = "no_monthly_bonus"
    elif len(monthly) > 1:
        out["total_withheld_reason"] = "several_bonuses"
    elif base_rate is None:
        out["total_withheld_reason"] = "no_base_rate_published"
    elif tier is None or "RATE_MAY_BE_A_TOTAL" in flags:
        out["total_withheld_reason"] = "bonus_may_already_be_a_total"
    elif (total := Decimal(base_rate) + Decimal(tier["rate"])) > max_total:
        out["total_withheld_reason"] = "bonus_may_already_be_a_total"
    else:
        out["total_rate"] = plain(total)
    return out


def is_business(detail: dict, warn: Warnings) -> bool:
    name = clean(detail.get("name"))
    types = {e.get("eligibilityType") for e in as_list(detail.get("eligibility"), warn, name, "eligibility")}
    if "NATURAL_PERSON" in types:
        return False
    words = r"\bbusiness|\bsmsf\b|\btrust\b|superannuation|\bclub\b|not for profit|\bfarm|\bcommunity org"
    return "BUSINESS" in types or bool(re.search(words, name, re.I))


def ages(detail: dict, warn: Warnings) -> tuple[int | None, int | None]:
    found: dict[str, list[int]] = {"MIN_AGE": [], "MAX_AGE": []}
    name = clean(detail.get("name"))
    for e in as_list(detail.get("eligibility"), warn, name, "eligibility"):
        if e.get("eligibilityType") in found:
            number = to_decimal(e.get("additionalValue"))
            if number is None:
                warn.add("AGE_NOT_A_NUMBER", name, e.get("additionalValue"))
            else:
                found[e["eligibilityType"]].append(int(number))
    low, high = found["MIN_AGE"], found["MAX_AGE"]
    return (min(low) or None if low else None), (max(high) if high else None)


def normalise_product(
    detail: dict, brand: dict, listed: bool, percent: bool, limit: Decimal, max_total: Decimal, warn: Warnings
) -> dict | None:
    """Returns our product record, or None for accounts that pay no interest."""
    name = clean(detail.get("name"))
    rows = read_rows(detail, percent, limit, warn)
    if not any(Decimal(r["rate"]) > 0 for r in rows):
        return None

    base, bonus_rows, intro_rows, other_rows = [], [], [], []
    for row in rows:
        kind = row["cdr_rate_type"]
        if kind == "VARIABLE":
            for band in row["bands"] or [{"unit": "DOLLAR", "min": None, "max": None, "method": None}]:
                tier = {"rate": row["rate"], **band, "bank_wording": " ".join(row["wording"]) or None}
                if tier not in base:
                    base.append(tier)
        elif kind == "INTRODUCTORY":
            intro_rows.append(row | {"kind": "introductory"})
        elif kind in BONUS_TYPES:
            row["kind"] = classify_bonus(row)
            if Decimal(row["rate"]) == 0 and not row["conditions"]:
                continue  # "0% bonus above $1 million" carries no checklist
            if 0 < Decimal(row["rate"]) < Decimal("0.0005"):
                warn.add("NEGLIGIBLE_BONUS_IGNORED", name, row["rate"])
                continue
            (intro_rows if row["kind"] == "introductory" else bonus_rows).append(row)
        else:
            if kind not in {"FIXED", "FLOATING", "MARKET_LINKED"}:
                warn.add("NON_STANDARD_RATE_TYPE", name, kind)
            other_rows.append(
                {"cdr_rate_type": kind, "rate": row["rate"], "bank_wording": " ".join(row["wording"]) or None}
            )
    base.sort(key=lambda t: (t["unit"], Decimal(t["min"] or 0)))

    bonuses = group_rows(bonus_rows)
    notes = bonus_notes(detail, warn) if bonuses else []
    for g in bonuses:
        g["flags"] = bonus_flags(g, notes) if g["kind"] == "monthly" else []
        if g["kind"] == "unclear":
            g["flags"] = ["NO_CONDITIONS_PUBLISHED" if not all_text(g) else "BONUS_PURPOSE_UNCLEAR"]
        g["balance_caps_in_text"] = text_caps(g)
        text = " ".join([all_text(g), *notes])
        g["deadline"] = wording.deadline(text) or "month_end"
        g["deadline_source"] = "bank_wording" if wording.deadline(text) else "assumed"
        g["bonus_paid"] = "next_month" if wording.NEXT_MONTH.search(text) else "not_stated"
        g["suggested_conditions"] = wording.suggest_conditions(text) if g["flags"] else []

    intros = group_rows(intro_rows)
    for g in intros:
        g["flags"] = []
        text = all_text(g)
        months = re.search(rf"(?:first|for|of|period of)\s+({wording._NUM})\s+months", text, re.I)
        if g["duration"] is None:
            g["flags"].append("INTRO_LENGTH_ONLY_IN_TEXT" if months else "INTRO_LENGTH_MISSING")
        elif months and g["duration"] != f"P{wording.to_int(months.group(1))}M":
            g["flags"].append("INTRO_LENGTH_DISAGREES_WITH_TEXT")
        if g["cdr_rate_type"] != "INTRODUCTORY":
            g["flags"].append("WELCOME_OFFER_PUBLISHED_AS_BONUS")
        # Standard: an introductory rate is added to the base. Revolut publishes the whole rate instead, so
        # treat an unbelievable sum as a sign that the number is already a total.
        first = g["tiers"][0]
        if Decimal(first["rate"]) + Decimal(base_for(base, first["min"]) or 0) > max_total:
            g["flags"].append("INTRO_RATE_MAY_BE_A_TOTAL")
        g["balance_caps_in_text"] = text_caps(g)
        g["offer_effective_to"] = real_date(detail.get("effectiveTo"))

    monthly = [g for g in bonuses if g["kind"] in {"monthly", "unclear"}]
    flags = unique(f for g in bonuses + intros for f in g["flags"])
    if len(monthly) > 1:
        flags.append("SEVERAL_BONUSES")
    if not base:
        flags.append("NO_BASE_RATE_PUBLISHED")

    if not monthly:
        status = "no_monthly_bonus"
    elif BLOCKING_FLAGS & set(flags):
        status = "needs_override"
    else:
        status = "structured"

    extra = detail.get("additionalInformation")
    extra = extra if isinstance(extra, dict) else {}
    low, high = ages(detail, warn)
    product = {
        "id": f"{brand['slug']}/{detail['productId']}",
        "cdr_product_id": detail["productId"],
        "bank_id": brand["slug"],
        "bank_name": brand["name"],
        "brand_label": clean(detail.get("brandName") or detail.get("brand")) or None,
        "name": name,
        "customer_type": "business" if is_business(detail, warn) else "personal",
        "min_age": low,
        "max_age": high,
        "listed": listed,
        "effective_from": real_date(detail.get("effectiveFrom")),
        "effective_to": real_date(detail.get("effectiveTo")),
        "headline": headline(base, monthly, flags, max_total),
        "base_rates": base,
        "bonuses": bonuses,
        "bonus_notes": notes,
        "intro_rates": intros,
        "other_rates": other_rows,
        "checklist_status": status,
        "review_flags": sorted(flags),
        "source_url": f"{brand['base_uri'].rstrip('/')}/cds-au/v1/banking/products/{detail['productId']}",
        "bank_page": web_link(extra.get("overviewUri")),
        "bank_terms_page": web_link(extra.get("termsUri")),
    }
    product["content_hash"] = digest(content(product))
    product["terms_hash"] = digest(terms(product))
    return product


def web_link(value) -> str | None:
    text = clean(value)
    return text if re.match(r"https?://", text) else None


def content(p: dict) -> dict:
    """What counts as "the product changed". Leaves out lastUpdated, which banks touch without changes."""
    keep = ("name", "listed", "effective_to", "base_rates", "other_rates", "min_age", "max_age")
    groups = [
        {k: g[k] for k in ("cdr_rate_type", "duration", "tiers", "conditions", "wording")}
        for g in p["bonuses"] + p["intro_rates"]
    ]
    return {k: p[k] for k in keep} | {"groups": groups, "notes": p["bonus_notes"]}


def terms(p: dict) -> list:
    """The rules without the rates. If this changes, a hand-checked override needs checking again."""
    return [p["bonus_notes"]] + sorted(
        [
            g["cdr_rate_type"],
            [(c["cdr_type"], c["value"], c["bank_wording"]) for c in g["conditions"]],
            g["wording"],
        ]
        for g in p["bonuses"]
    )


def normalise_brand(
    brand: dict, details: dict[str, dict], listed_ids: set[str], limit: Decimal, max_total: Decimal
) -> tuple[dict[str, dict], list[dict]]:
    """Normalise every product a bank returned. One broken product never takes down the rest."""
    warn = Warnings(brand["slug"])
    percent = publishes_percentages(details.values(), limit)
    products = {}
    for pid, detail in sorted(details.items()):
        try:
            p = normalise_product(detail, brand, pid in listed_ids, percent, limit, max_total, warn)
        except Exception as exc:  # noqa: BLE001  a surprise in one record must not stop the run
            warn.add("COULD_NOT_NORMALISE", clean(detail.get("name")), repr(exc))
            continue
        if p:
            products[pid] = p
    return products, warn.items
