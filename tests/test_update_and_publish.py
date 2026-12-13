"""The whole pipeline after fetching: save, notice changes, fail closed and publish."""

import copy
import json
import re

import pytest

from cdr_savings import config, publish
from cdr_savings.fetch import BrandResult
from cdr_savings.store import Store
from cdr_savings.update import SafetyStop, apply_results
from conftest import FIXTURES, load_fixture

BANKS = sorted(p.stem for p in FIXTURES.glob("*.json"))


def results(change=None):
    out = []
    for bank in BANKS:
        raw = load_fixture(bank)
        out.append(
            BrandResult(
                slug=bank,
                name=raw["bank"]["name"],
                brand_id=f"id-{bank}",
                base_uri=raw["bank"]["base_uri"],
                products=[{"productId": pid, "name": raw["details"][pid]["name"]} for pid in raw["listed"]],
                details=raw["details"],
                list_complete=True,
                fetched_at="2026-12-13T18:30:00Z",
            )
        )
    if change:
        change({r.slug: r for r in out})
    return out


def run(folder, change=None):
    store = Store(folder)
    warnings, events = apply_results(results(change), store, config.load())
    store.save(warnings, events)
    return warnings, events


def break_bank(r):
    r.error, r.products, r.details, r.list_complete = "HTTP 503 after 4 attempts", [], {}, False


def test_second_identical_run_changes_nothing(tmp_path):
    run(tmp_path)
    before = {p.name: p.read_text() for p in (tmp_path / "snapshot").glob("*")}
    _, events = run(tmp_path)
    assert events == []
    assert before == {p.name: p.read_text() for p in (tmp_path / "snapshot").glob("*")}


def test_bank_outage_keeps_the_last_good_data(tmp_path):
    run(tmp_path)
    warnings, events = run(tmp_path, lambda r: break_bank(r["commbank"]))
    store = Store(tmp_path)
    assert events == []
    assert store.snapshot["commbank"]["products"]
    assert store.status["commbank"]["error"]
    assert store.status["commbank"]["last_success"] == "2026-12-13T18:30:00Z"
    assert "BANK_DID_NOT_ANSWER" in {w["code"] for w in warnings}


def test_rates_that_vanish_are_kept_and_dated(tmp_path):
    run(tmp_path)

    def strip(r):
        r["commbank"].fetched_at = "2026-12-14T18:30:00Z"
        for d in r["commbank"].details.values():
            d["depositRates"] = []

    warnings, events = run(tmp_path, strip)
    assert events == []
    assert "KEPT_LAST_GOOD_COPY" in {w["code"] for w in warnings}
    [product] = [p for p in publish.published_products(Store(tmp_path), {}) if p["bank_id"] == "commbank"]
    assert product["fetched_at"] == "2026-12-13T18:30:00Z", "the as-at time must be the old one"


def test_too_many_failures_stop_the_run(tmp_path):
    run(tmp_path)
    with pytest.raises(SafetyStop):
        run(tmp_path, lambda r: [break_bank(x) for x in r.values()])


def test_products_vanishing_in_bulk_stop_the_run(tmp_path):
    run(tmp_path)

    def empty(r):
        for x in r.values():
            x.products = []

    with pytest.raises(SafetyStop):
        run(tmp_path, empty)


def test_bank_rename_keeps_product_ids(tmp_path):
    run(tmp_path)

    def rename(r):
        r["commbank"].slug, r["commbank"].name = "new-name", "New Name"

    run(tmp_path, rename)
    store = Store(tmp_path)
    assert "new-name" not in store.snapshot
    assert all(p["id"].startswith("commbank/") for p in store.snapshot["commbank"]["products"].values())


@pytest.fixture
def built(tmp_path):
    def cut(r):
        for d in r["commbank"].details.values():
            for row in d["depositRates"]:
                if row["depositRateType"] == "BONUS":
                    row["rate"] = "0.052"

    run(tmp_path / "data")
    run(tmp_path / "data", cut)
    (tmp_path / "overrides").mkdir()
    publish.build(Store(tmp_path / "data"), tmp_path / "overrides", tmp_path / "public")
    return {
        name: json.loads((tmp_path / "public" / f"{name}.json").read_text())
        for name in ("products", "changes", "manifest")
    }


def test_published_files_match_their_schemas_and_each_other(built):
    # build() validates against the JSON Schemas and raises if anything is off, so reaching here is the test.
    assert built["manifest"]["counts"]["products"] == len(built["products"]["products"])
    assert [c["summary"] for c in built["changes"]["changes"]] == ["Bonus rate changed from 5.40% to 5.20%."]


def test_every_product_has_an_as_at_time_and_a_source(built):
    for p in built["products"]["products"]:
        assert p["fetched_at"]
        assert p["source_url"].startswith("https://")


def test_disclaimer_and_affiliation_notice_are_published(built):
    for payload in built.values():
        assert "not financial advice" in payload["disclaimer"]
        assert "Not affiliated" in payload["affiliation"]


BANNED = re.compile(
    r"\bbest\b|top pick|recommend|should switch|earn \$|never miss|guarantee|real-time|popular", re.I
)


def test_our_own_words_stay_factual(built):
    """Product rule 1. Bank wording is quoted unchanged, so only text we write is checked."""
    ours = [c["summary"] for c in built["changes"]["changes"]]
    ours += [c["label"] for p in built["products"]["products"] for b in p["bonuses"] for c in b["conditions"]]
    ours += [built["products"]["disclaimer"], built["products"]["affiliation"]]
    assert ours
    assert not [t for t in ours if BANNED.search(t)]


def test_bad_output_is_never_written(tmp_path):
    run(tmp_path / "data")
    store = Store(tmp_path / "data")
    broken = copy.deepcopy(store.snapshot["commbank"])
    next(iter(broken["products"].values()))["headline"]["base_rate"] = "five percent"
    store.snapshot["commbank"] = broken
    (tmp_path / "overrides").mkdir()
    with pytest.raises(publish.PublishError):
        publish.build(store, tmp_path / "overrides", tmp_path / "public")
    assert not (tmp_path / "public").exists()
