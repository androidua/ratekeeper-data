"""Command line entry point. Run `uv run cdr-savings --help` to see the commands."""

import argparse
import asyncio
import logging
import sys

import yaml

from . import config, fetch, overrides, publish, survey
from .store import Store
from .update import SafetyStop, apply_results

ROOT = config.ROOT
DATA = ROOT / "data"
OVERRIDES = ROOT / "overrides"
PUBLIC = ROOT / "public"
RAW = ROOT / ".cache" / "raw"


def known_ids(store: Store) -> dict[str, set[str]]:
    ids = {slug: set(entry["products"]) for slug, entry in store.known.items()}
    for slug, seeds in yaml.safe_load((ROOT / "config" / "seed_products.yaml").read_text()).items():
        ids.setdefault(slug, set()).update(seeds)
    return ids


async def download(store: Store) -> list[fetch.BrandResult]:
    async with fetch.CdrClient(config.load()) as client:
        results = await fetch.fetch_all(client, known_ids(store), store.slug_for)
    fetch.save_raw(results, RAW)
    return results


def cmd_update(args) -> None:
    store = Store(DATA)
    results = fetch.load_raw(RAW) if args.from_cache else asyncio.run(download(store))
    if not results:
        raise SafetyStop("no bank data to work with. Run without --from-cache first.")
    warnings, events = apply_results(results, store, config.load())
    store.save(warnings, events)
    failed = sorted(r.name for r in results if r.error)
    print(f"{len(results) - len(failed)} of {len(results)} banks answered. {len(events)} changes found.")
    if failed:
        print("Using the last good copy where there is one: " + ", ".join(failed))


def cmd_build(args) -> None:
    manifest = publish.build(Store(DATA), OVERRIDES, PUBLIC)
    c = manifest["counts"]
    print(f"Built public/ with {c['products']} products and {c['changes']} recent changes.")


def cmd_survey(args) -> None:
    path = survey.write(Store(DATA), OVERRIDES)
    print(f"Wrote {path.relative_to(ROOT)}")


def cmd_run(args) -> None:
    args.from_cache = False
    cmd_update(args)
    cmd_build(args)
    cmd_survey(args)


def find(store: Store, text: str) -> list[dict]:
    products = [p for entry in store.snapshot.values() for p in entry["products"].values()]
    if exact := [p for p in products if p["id"] == text]:
        return exact
    words = text.lower().split()
    return [p for p in products if all(w in f"{p['id']} {p['bank_name']} {p['name']}".lower() for w in words)]


def cmd_draft(args) -> None:
    matches = find(Store(DATA), args.product)
    if len(matches) != 1:
        for p in matches[:20]:
            print(f"{p['id']}   {p['bank_name']} {p['name']}")
        sys.exit(f"{len(matches)} products match. Be more specific, or paste a full ID.")
    product = matches[0]
    path = OVERRIDES / f"{product['bank_id']}--{fetch.slugify(product['name'])}.yaml"
    if path.exists():
        sys.exit(f"{path.relative_to(ROOT)} already exists, so it was left alone.")
    path.write_text(overrides.draft(product))
    print(f"Wrote {path.relative_to(ROOT)}. Nothing is published until you check it.")


def main() -> None:
    parser = argparse.ArgumentParser(prog="cdr-savings", description=__doc__)
    parser.add_argument("-v", "--verbose", action="store_true", help="show every retry and version fallback")
    sub = parser.add_subparsers(required=True)

    p = sub.add_parser("run", help="everything the daily job does: update, build and survey")
    p.set_defaults(func=cmd_run)
    p = sub.add_parser("update", help="fetch from every bank and record changes in data/")
    p.add_argument(
        "--from-cache", action="store_true", help="reuse the last download instead of calling banks"
    )
    p.set_defaults(func=cmd_update)
    p = sub.add_parser("build", help="rebuild public/ from data/ and overrides/ (no network)")
    p.set_defaults(func=cmd_build)
    p = sub.add_parser("survey", help="rewrite reports/survey.md (no network)")
    p.set_defaults(func=cmd_survey)
    p = sub.add_parser("draft-override", help="create a pre-filled override file for one product")
    p.add_argument("product", help="a product ID, or words such as 'nab reward saver'")
    p.set_defaults(func=cmd_draft)

    args = parser.parse_args()
    logging.basicConfig(
        level=logging.INFO if args.verbose else logging.WARNING, format="%(levelname)s %(message)s"
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    try:
        args.func(args)
    except (SafetyStop, fetch.FetchError, publish.PublishError, overrides.OverrideError) as exc:
        sys.exit(f"STOPPED: {exc}")
