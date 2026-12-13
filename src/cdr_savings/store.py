"""Reads and writes data/, which is the memory of the pipeline and is committed to git every day.

data/snapshot/<bank>.json   the latest normalised products for one bank. Git history = rate history.
data/known_products.json    every product ID ever seen, so closed accounts keep being fetched
data/status.json            when each bank last answered, and what went wrong if it didn't
data/warnings.json          data-quality warnings from the latest run
data/changes/YYYY-MM.jsonl  every change detected, one per line, only ever added to
"""

import json
from datetime import date, timedelta
from pathlib import Path


def read_json(path: Path, default):
    return json.loads(path.read_text()) if path.exists() else default


def write_json(path: Path, value) -> None:
    """Indented and sorted, so git diffs show exactly which fact changed."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=1, sort_keys=True, ensure_ascii=False) + "\n")


class Store:
    def __init__(self, folder: Path):
        self.folder = folder
        self.known: dict[str, dict] = read_json(folder / "known_products.json", {})
        self.status: dict[str, dict] = read_json(folder / "status.json", {})
        self.snapshot: dict[str, dict] = {
            p.stem: json.loads(p.read_text()) for p in sorted((folder / "snapshot").glob("*.json"))
        }

    def slug_for(self, brand_id: str | None, fallback: str) -> str:
        """Keep a bank's first slug forever. Product IDs are built on it and users' phones will store them,
        so a bank renaming itself in the Register must not change them."""
        for slug, entry in self.known.items():
            if brand_id and entry["brand_id"] == brand_id:
                return slug
        return fallback

    def save(self, warnings: list[dict], events: list[dict]) -> None:
        write_json(self.folder / "known_products.json", self.known)
        write_json(self.folder / "status.json", self.status)
        write_json(
            self.folder / "warnings.json",
            sorted(warnings, key=lambda w: (w["brand"], w["product"], w["code"], w["detail"])),
        )
        for slug, entry in self.snapshot.items():
            write_json(self.folder / "snapshot" / f"{slug}.json", entry)
        if events:
            path = self.folder / "changes" / f"{events[0]['detected_on'][:7]}.jsonl"
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a") as f:
                f.writelines(json.dumps(e, sort_keys=True, ensure_ascii=False) + "\n" for e in events)

    def recent_changes(self, today: date, days: int) -> list[dict]:
        start = (today - timedelta(days=days)).isoformat()
        events = [
            json.loads(line)
            for path in sorted((self.folder / "changes").glob("*.jsonl"))
            if path.stem >= start[:7]
            for line in path.read_text().splitlines()
            if line
        ]
        return sorted(
            (e for e in events if e["detected_on"] >= start), key=lambda e: e["detected_at"], reverse=True
        )
