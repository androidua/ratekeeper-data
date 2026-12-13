"""Loads config/project.toml, the one place that holds names, URLs and limits."""

import tomllib
from functools import cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


@cache
def load() -> dict:
    with open(ROOT / "config" / "project.toml", "rb") as f:
        return tomllib.load(f)


def disclaimer() -> str:
    cfg = load()
    return cfg["copy"]["disclaimer"].format(display_name=cfg["app"]["display_name"])
