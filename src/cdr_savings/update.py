"""The daily run: take what was fetched, fold it into data/, and record what changed.

The golden rule is to fail closed. If a bank is down, keep its last good data. If far too much is missing at
once, stop before writing anything, so yesterday's good data stays published.
"""

import logging
from datetime import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from .diff import diff_brand
from .fetch import BrandResult, utc_now
from .normalise import NORMALISER_VERSION, normalise_brand
from .store import Store

log = logging.getLogger(__name__)


class SafetyStop(Exception):
    """Something looks badly wrong with this run, so nothing was saved or published."""


def check_run(results: list[BrandResult], store: Store, cfg: dict) -> None:
    failed = [r for r in results if r.error]
    share = len(failed) / max(len(results), 1)
    if share > cfg["sanity"]["max_failed_brand_share"]:
        raise SafetyStop(
            f"{len(failed)} of {len(results)} banks failed. That points to a problem on our side."
        )
    if not store.snapshot:
        return
    answered = {store.slug_for(r.brand_id, r.slug): r for r in results if r.list_complete}
    before = sum(
        p["listed"] for s in answered for p in store.snapshot.get(s, {"products": {}})["products"].values()
    )
    missing = sum(
        p["listed"] and pid not in {x["productId"] for x in answered[s].products}
        for s in answered
        for pid, p in store.snapshot.get(s, {"products": {}})["products"].items()
    )
    if before and missing / before > cfg["sanity"]["max_product_drop_share"]:
        raise SafetyStop(f"{missing} of {before} products vanished from bank lists in one run.")


def apply_results(results: list[BrandResult], store: Store, cfg: dict) -> tuple[list[dict], list[dict]]:
    """Updates the store in memory. Returns (warnings, change events). The caller saves."""
    check_run(results, store, cfg)
    limit = Decimal(cfg["sanity"]["max_plausible_rate"])
    max_total = Decimal(cfg["sanity"]["max_plausible_total"])
    now = utc_now()
    day = datetime.now(ZoneInfo(cfg["output"]["deadline_time_zone"])).date().isoformat()
    warnings: list[dict] = []
    events: list[dict] = []

    for r in results:
        slug = store.slug_for(r.brand_id, r.slug)
        status = store.status.setdefault(slug, {"last_success": None, "older_products": {}})
        status |= {"bank_name": r.name, "error": r.error}
        store.status[slug] = status
        known = store.known.setdefault(slug, {"brand_id": r.brand_id, "name": r.name, "products": {}})
        known["name"] = r.name
        if r.error:
            warnings.append({"brand": slug, "product": "", "code": "BANK_DID_NOT_ANSWER", "detail": r.error})
            continue

        old_entry = store.snapshot.get(slug, {"products": {}, "normaliser_version": NORMALISER_VERSION})
        old = old_entry["products"]
        listed = {p["productId"] for p in r.products}
        brand = {"slug": slug, "name": r.name, "base_uri": r.base_uri}
        new, warned = normalise_brand(brand, r.details, listed, limit, max_total)
        warnings += warned

        # Keep the last good copy of anything that went missing or suddenly lost its rates.
        older = {}
        for pid, previous in old.items():
            if pid in new:
                continue
            new[pid] = previous | {"listed": pid in listed}
            older[pid] = status["older_products"].get(pid) or status["last_success"]
            reason = r.detail_errors.get(pid) or "the bank published no rates for it this time"
            warnings.append(
                {"brand": slug, "product": previous["name"], "code": "KEPT_LAST_GOOD_COPY", "detail": reason}
            )

        for pid in sorted(listed | set(r.details)):
            name = (r.details.get(pid) or {}).get("name") or next(
                (p.get("name") for p in r.products if p["productId"] == pid), ""
            )
            entry = known["products"].setdefault(pid, {"first_seen": day})
            entry["name"] = name
            if pid in listed:
                entry["unlisted_since"] = None
            elif not entry.get("unlisted_since"):
                entry["unlisted_since"] = day

        rates_only = old_entry["normaliser_version"] != NORMALISER_VERSION
        events += diff_brand(old, new, now, day, rates_only)
        store.snapshot[slug] = {
            "bank_name": r.name,
            "normaliser_version": NORMALISER_VERSION,
            "products": dict(sorted(new.items())),
        }
        status |= {
            "last_success": r.fetched_at,
            "older_products": older,
            "list_version": r.list_version,
            "detail_versions": r.detail_versions,
        }

    on_register = {store.slug_for(r.brand_id, r.slug) for r in results}
    for slug in set(store.status) - on_register:
        store.status[slug]["error"] = "no longer on the CDR Register"
    log.info("%d changes, %d warnings", len(events), len(warnings))
    return warnings, events
