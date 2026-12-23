"""Builds public/ from data/ and overrides/. No network, so it can be re-run any time.

public/products.json   every account that pays interest, with overrides applied
public/changes.json    recent changes, for rate-change alerts
public/manifest.json   small file the app checks first: versions, counts and file fingerprints

One products file for everyone, on purpose. If there were a file per bank, the hosting logs could show which
banks a person uses. Downloading the whole list tells nobody anything.
"""

import hashlib
import html
import json
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from jsonschema import Draft202012Validator

from . import config, overrides
from .fetch import utc_now
from .store import Store

SCHEMA_VERSION = "1.1.0"
INTERNAL_FIELDS = {"terms_hash"}


class PublishError(Exception):
    """The output failed its own checks, so nothing was written."""


def published_products(store: Store, override_files: dict[str, dict]) -> list[dict]:
    """Every product with its override applied and its "as at" time attached."""
    out = []
    for slug, entry in sorted(store.snapshot.items()):
        status = store.status[slug]
        for pid, product in entry["products"].items():
            p = overrides.apply(product, override_files.get(product["id"]))
            p["fetched_at"] = status["older_products"].get(pid) or status["last_success"]
            for g in p["bonuses"]:
                g.pop("suggested_conditions", None)
            out.append({k: v for k, v in p.items() if k not in INTERNAL_FIELDS})
    return out


def validate(payload: dict, schema_name: str) -> None:
    schema = json.loads((config.ROOT / "schema" / schema_name).read_text())
    problems = sorted(Draft202012Validator(schema).iter_errors(payload), key=lambda e: list(map(str, e.path)))
    if problems:
        shown = "; ".join(f"{'/'.join(map(str, e.absolute_path))}: {e.message[:160]}" for e in problems[:5])
        raise PublishError(f"{len(problems)} schema problems in {schema_name}: {shown}")


def build(store: Store, override_folder: Path, out: Path) -> dict:
    cfg = config.load()
    override_files = overrides.load_all(override_folder)
    products = published_products(store, override_files)
    ids = {p["id"] for p in products}
    if orphans := sorted(set(override_files) - ids):
        raise PublishError(f"overrides for products that don't exist: {', '.join(orphans)}")

    now = utc_now()
    today = datetime.now(ZoneInfo(cfg["output"]["deadline_time_zone"])).date()
    common = {
        "schema_version": SCHEMA_VERSION,
        "generated_at": now,
        "region": cfg["output"]["region"],
        "source": cfg["output"]["source"],
    }
    notices = {"disclaimer": config.disclaimer(), "affiliation": cfg["copy"]["affiliation"]}
    catalogue = (
        common
        | {"currency": cfg["output"]["currency"], "deadline_time_zone": cfg["output"]["deadline_time_zone"]}
        | notices
        | {"products": products}
    )
    window = cfg["output"]["changes_window_days"]
    changes = common | notices | {"window_days": window, "changes": store.recent_changes(today, window)}
    validate(catalogue, "products.schema.json")
    validate(changes, "changes.schema.json")

    files = {"products.json": to_bytes(catalogue), "changes.json": to_bytes(changes)}
    banks = [
        {
            "bank_id": slug,
            "bank_name": s["bank_name"],
            "last_success": s["last_success"],
            "up_to_date": s["error"] is None,
        }
        for slug, s in sorted(store.status.items())
    ]
    manifest = (
        common
        | notices
        | {
            "counts": {
                "banks": len(banks),
                "banks_up_to_date": sum(b["up_to_date"] for b in banks),
                "products": len(products),
                "products_open_to_new_customers": sum(p["listed"] for p in products),
                "checklist_status": dict(sorted(Counter(p["checklist_status"] for p in products).items())),
                "changes": len(changes["changes"]),
            },
            "files": {
                name: {"bytes": len(body), "sha256": hashlib.sha256(body).hexdigest()}
                for name, body in files.items()
            },
            "banks": banks,
        }
    )
    validate(manifest, "manifest.schema.json")
    files["manifest.json"] = json.dumps(manifest, indent=1, ensure_ascii=False).encode()
    files["index.html"] = index_page(manifest).encode()

    (out / "schema").mkdir(parents=True, exist_ok=True)
    for name, body in files.items():
        (out / name).write_bytes(body)
    for schema in (config.ROOT / "schema").glob("*.schema.json"):
        (out / "schema" / schema.name).write_bytes(schema.read_bytes())
    return manifest


def to_bytes(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()


def index_page(manifest: dict) -> str:
    """A plain page so anyone who opens the site address sees what this is."""
    when = datetime.strptime(manifest["generated_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    local = when.astimezone(ZoneInfo("Australia/Sydney")).strftime("%-d %B %Y, %-I:%M %p Sydney time")
    c = manifest["counts"]
    return f"""<!doctype html>
<html lang="en-AU">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Savings account data</title>
<style>body{{font:1rem/1.6 system-ui;max-width:40rem;margin:3rem auto;padding:0 1rem}}</style>
<h1>Savings account data</h1>
<p>Rates and conditions for {c["products"]} Australian accounts from {c["banks"]} bank brands, as published by the
banks through the Consumer Data Right. As at {html.escape(local)}.</p>
<ul>
<li><a href="manifest.json">manifest.json</a></li>
<li><a href="products.json">products.json</a></li>
<li><a href="changes.json">changes.json</a></li>
<li><a href="schema/products.schema.json">products.schema.json</a></li>
</ul>
<p>{html.escape(manifest["disclaimer"])}</p>
<p>{html.escape(manifest["affiliation"])} Not every bank or product is included.</p>
</html>
"""
