"""Writes reports/survey.md: how ready the 30 survey accounts are, and how much hand-checking is left.

The time figures are estimates until a person checks an account and records minutes_taken in its override.
The report keeps the two apart, because only measured times can pass the data gate.
"""

from collections import Counter
from pathlib import Path

import yaml

from . import config, overrides
from .diff import percent
from .normalise import BLOCKING_FLAGS
from .store import Store

GATE_ACCOUNTS = 25
GATE_MINUTES = 15

EXPLAIN = {
    "NO_CONDITIONS_PUBLISHED": "the bank published no conditions at all",
    "CONDITIONS_ONLY_IN_TEXT": "conditions only in free text",
    "FREE_TEXT_CONDITION": "one condition only in free text",
    "WITHDRAWAL_RULE_ONLY_IN_TEXT": "withdrawal rule only in text",
    "PURCHASE_RULE_ONLY_IN_TEXT": "purchase rule only in text",
    "GROWTH_RULE_ONLY_IN_TEXT": "balance growth rule only in text",
    "DEPOSIT_RULE_ONLY_IN_TEXT": "deposit rule only in text",
    "CONDITION_VALUE_MISSING": "a condition has no amount",
    "CONDITION_VALUE_UNUSUAL": "a condition has an unlikely number",
    "DEADLINE_IN_TEXT": "deadline may not be month end",
    "DIFFERS_BY_AGE": "rules differ by age",
    "OPTIONAL_LOCK_FEATURE": "optional lock feature",
    "SEVERAL_BONUSES": "more than one bonus",
    "BONUS_PURPOSE_UNCLEAR": "unclear what the bonus is for",
    "PAID_NEXT_MONTH_IN_TEXT": "bonus paid the month after",
    "BALANCE_CAP_ONLY_IN_TEXT": "balance limit only in text",
    "OTHER_ACCOUNT_INVOLVED": "needs a second account",
    "DEPOSIT_SOURCE_IN_TEXT": "deposit must come from another bank",
    "RATE_MAY_BE_A_TOTAL": "rate may already include the base",
    "NO_BASE_RATE_PUBLISHED": "no base rate published",
    "INTRO_LENGTH_DISAGREES_WITH_TEXT": "intro length disagrees with text",
    "INTRO_LENGTH_ONLY_IN_TEXT": "intro length only in text",
    "INTRO_LENGTH_MISSING": "intro length missing",
    "INTRO_RATE_MAY_BE_A_TOTAL": "intro rate may already include the base",
    "WELCOME_OFFER_PUBLISHED_AS_BONUS": "welcome offer published as a bonus",
}

# Extra minutes each complication is likely to add, on top of opening the bank's page.
EXTRA_MINUTES = {
    "NO_CONDITIONS_PUBLISHED": 4,
    "DEADLINE_IN_TEXT": 2,
    "DIFFERS_BY_AGE": 2,
    "SEVERAL_BONUSES": 2,
    "OPTIONAL_LOCK_FEATURE": 2,
    "BONUS_PURPOSE_UNCLEAR": 2,
    "OTHER_ACCOUNT_INVOLVED": 1,
    "DEPOSIT_SOURCE_IN_TEXT": 1,
    "RATE_MAY_BE_A_TOTAL": 1,
    "NO_BASE_RATE_PUBLISHED": 1,
}


def estimate(product: dict) -> int:
    """Minutes to check one account: 3 to open the bank's page and compare, then 2 per condition to confirm or
    write when an override is needed, plus the extras above."""
    if product["checklist_status"] == "structured":
        return 3
    groups = [g for g in product["bonuses"] if g["kind"] in {"monthly", "unclear"}]
    conditions = sum(
        max(
            len(g["suggested_conditions"]), len([c for c in g["conditions"] if c["kind"] != "eligibility"]), 1
        )
        for g in groups
    )
    return 3 + 2 * conditions + sum(EXTRA_MINUTES.get(f, 0) for f in product["review_flags"])


def condition_lines(product: dict) -> list[str]:
    out = []
    for g in product["bonuses"]:
        if g["kind"] not in {"monthly", "unclear"}:
            continue
        for c in g["conditions"]:
            if c["kind"] != "eligibility":
                out.append(
                    c["label"]
                    if c["type"] != "OTHER" or c["source"] == "override"
                    else f'"{c["bank_wording"]}"'
                )
        out += [f'"{w}"' for w in g["wording"]]
    out += [f'"{note}"' for note in product["bonus_notes"]]
    return list(dict.fromkeys(out))


def cell(text: str) -> str:
    return text.replace("|", "\\|")


def write(store: Store, override_folder: Path) -> Path:
    accounts = yaml.safe_load((config.ROOT / "config" / "survey_accounts.yaml").read_text())["accounts"]
    products = {p["id"]: p for entry in store.snapshot.values() for p in entry["products"].values()}
    files = overrides.load_all(override_folder)
    rows = []
    for a in accounts:
        raw = products.get(a["id"])
        if raw is None:
            rows.append(
                a
                | {
                    "group": "missing",
                    "minutes": None,
                    "checked": False,
                    "measured": None,
                    "raw": None,
                    "now": None,
                }
            )
            continue
        o = files.get(a["id"])
        checked = bool(o) and o["status"] == "checked"
        # Judge by the main bonus, so a small optional extra doesn't decide the answer for the whole account.
        main = next((g for g in raw["bonuses"] if g["kind"] in {"monthly", "unclear"}), {"flags": []})
        if raw["checklist_status"] == "structured":
            group = "structured"
        elif set(main["flags"]) & {
            "CONDITIONS_ONLY_IN_TEXT",
            "NO_CONDITIONS_PUBLISHED",
            "BONUS_PURPOSE_UNCLEAR",
        }:
            group = "text"
        else:
            group = "partial"
        rows.append(
            a
            | {
                "group": group,
                "minutes": estimate(raw),
                "checked": checked,
                # Only a person's own timed check says anything about how long checking takes.
                "measured": int(o["minutes_taken"])
                if checked and o.get("minutes_taken") and o.get("check_method", "person") == "person"
                else None,
                "file": o["file"] if o else None,
                "raw": raw,
                "now": overrides.apply(raw, o),
            }
        )

    count = Counter(r["group"] for r in rows)
    quick = [r for r in rows if r["minutes"] is not None and r["minutes"] < GATE_MINUTES]
    measured = [r for r in rows if r["measured"] is not None]
    passed = [
        r for r in measured if r["measured"] < GATE_MINUTES and r["now"]["checklist_status"] == "override"
    ]
    need = [r for r in rows if r["group"] in {"partial", "text"}]
    total = sum(r["minutes"] or 0 for r in rows)
    as_at = max((s["last_success"] for s in store.status.values() if s["last_success"]), default="never")[:10]

    md = [
        "# Survey: 30 bonus savings accounts",
        "",
        "This file is generated. Edit `config/survey_accounts.yaml` or `overrides/`, not this page.",
        "",
        f"Data as at {as_at} (UTC), from banks' public CDR product APIs. {config.disclaimer()}",
        "",
        "## Result",
        "",
        "| Question | Answer |",
        "|---|---|",
        f"| Fully structured, and the bank's wording agrees | **{count['structured']} of {len(rows)}** |",
        f"| Partly structured: the wording adds a rule, deadline or exception | **{count['partial']} of {len(rows)}** |",
        f"| Conditions only in free text | **{count['text']} of {len(rows)}** |",
        f"| Not found in the data | **{count['missing']} of {len(rows)}** |",
        f"| Estimated to need under {GATE_MINUTES} minutes each | **{len(quick)} of {len(rows)}** |",
        f"| Estimated total time to check all of them once | **about {round(total / 60, 1)} hours** |",
        f"| Signed off against the bank's page so far | **{sum(r['checked'] for r in rows)} of {len(rows)}** |",
        f"| Of those, checked and timed by a person | **{len(measured)} of {len(rows)}** |",
        "",
        f"**Data gate:** at least {GATE_ACCOUNTS} of the 30 become accurate checklists with under {GATE_MINUTES} "
        "minutes of checking each.",
        "",
    ]
    if len(passed) >= GATE_ACCOUNTS:
        md.append(
            f"**Status: passed.** {len(passed)} accounts were checked in under {GATE_MINUTES} minutes each."
        )
    elif len(quick) >= GATE_ACCOUNTS:
        md.append(
            f"**Status: on track, not yet proven.** The estimates pass. Accounts checked by a person in under "
            f"{GATE_MINUTES} minutes so far: {len(passed)}. Estimates can't pass the gate."
        )
    else:
        md.append(
            f"**Status: at risk.** Only {len(quick)} are estimated to take under {GATE_MINUTES} minutes."
        )
    md += [
        "",
        '"Fully structured" means the data is complete and agrees with itself. It does not mean a person has '
        "compared it with the bank's website.",
        "",
        "## All accounts",
        "",
        "Order follows APRA household deposits by bank group, not rates. Minutes are estimates unless marked as timed.",
        "",
        "| # | Account | Data | Base + bonus, as published | Minutes | What needs a person |",
        "|---|---|---|---|---|---|",
    ]
    names = {
        "structured": "Structured",
        "partial": "Partly structured",
        "text": "Free text only",
        "missing": "Missing",
    }
    for n, r in enumerate(rows, 1):
        if r["raw"] is None:
            md.append(f"| {n} | {cell(r['name'])} | Missing | | | Not in the data. Check the ID. |")
            continue
        h = r["now"]["headline"]
        rates = f"{percent(h['base_rate'])} + {percent(h['bonus_rate'])}"
        if h["total_withheld_reason"] == "several_bonuses":
            rates = f"{percent(h['base_rate'])} + several"
        time = f"{r['measured']} (timed)" if r["measured"] is not None else str(r["minutes"])
        why = [EXPLAIN.get(f, f) for f in r["raw"]["review_flags"]]
        if not r["now"]["listed"]:
            why.append("closed to new customers")
        status = names[r["group"]]
        if r["now"]["override"]:
            status += ", checked" + (
                " (needs a fresh check)" if r["now"]["override"]["needs_recheck"] else ""
            )
        md.append(
            f"| {n} | {cell(r['name'])} | {status} | {rates} | {time} | {cell('; '.join(why) or 'Quick confirmation only')} |"
        )

    reasons = Counter(f for r in need for f in r["raw"]["review_flags"] if f in BLOCKING_FLAGS)
    md += ["", "## Why accounts need an override", "", "| Reason | Accounts |", "|---|---|"]
    md += [f"| {EXPLAIN[f].capitalize()} | {n} |" for f, n in reasons.most_common()]

    md += ["", "## Details for each account", ""]
    for n, r in enumerate(rows, 1):
        if r["raw"] is None:
            continue
        p = r["raw"]
        md += [f"### {n}. {r['name']}", ""]
        if r.get("note"):
            md += [r["note"], ""]
        md += [f"- {line}" for line in condition_lines(p)] or ["- The bank published no conditions."]
        where = f"[bank page]({p['bank_page']})" if p["bank_page"] else "no bank page published"
        file = f"`overrides/{r['file']}`" if r.get("file") else "none"
        md += ["", f"Product ID `{p['id']}`, {where}. Override: {file}.", ""]

    everyone = [p for p in products.values() if p["checklist_status"] != "no_monthly_bonus"]
    personal = [p for p in everyone if p["customer_type"] == "personal"]
    ready = sum(p["checklist_status"] == "structured" for p in personal)
    md += [
        "## Beyond the 30",
        "",
        f"Across every bank that answered, {len(personal)} personal accounts have a monthly bonus. {ready} are fully "
        f"structured and {len(personal) - ready} need an override before the app could show them a checklist.",
        "",
        "## How the accounts were chosen and timed",
        "",
        "- **Chosen by size, not rate.** CDR data says nothing about popularity, so bank groups are ranked by "
        "household deposits in APRA's Monthly Authorised Deposit-taking Institution Statistics, October 2026. "
        "Working down that list, we took up to two bonus accounts per brand that adults can hold, until there were 30.",
        "- **Skipped:** banks with no monthly bonus conditions in their data (Macquarie, HSBC, AMP), and sister brands "
        "that publish the same terms (BankSA and Bank of Melbourne match St.George; UniBank, Firefighters Mutual and "
        "Health Professionals match Teachers Mutual).",
        "- **Minutes** are 3 to open the bank's page and compare, plus 2 for each condition to confirm or write, plus "
        "1 to 4 for each complication. `minutes_taken` replaces the estimate when a person did the check. Untimed and assisted checks "
        "keep the estimate and don't count towards the data gate.",
        "",
    ]
    path = config.ROOT / "reports" / "survey.md"
    path.write_text("\n".join(md))
    return path
