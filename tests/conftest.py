"""Shared test helpers. Tests never touch the network: opening a socket fails the test on purpose."""

import json
import socket
from decimal import Decimal
from pathlib import Path

import pytest

from cdr_savings.normalise import normalise_brand

FIXTURES = Path(__file__).parent / "fixtures" / "raw"
LIMIT = Decimal("0.15")
MAX_TOTAL = Decimal("0.07")


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def blocked(*args, **kwargs):
        raise AssertionError("a test tried to use the network")

    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(socket, "getaddrinfo", blocked)


def load_fixture(bank: str) -> dict:
    return json.loads((FIXTURES / f"{bank}.json").read_text())


def normalise(bank: str, change=None) -> tuple[dict[str, dict], list[dict]]:
    """Normalise one fixture bank. `change` can edit the raw record first. Returns ({product name: product}, warnings)."""
    raw = load_fixture(bank)
    if change:
        change(raw)
    products, warnings = normalise_brand(raw["bank"], raw["details"], set(raw["listed"]), LIMIT, MAX_TOTAL)
    return {p["name"]: p for p in products.values()}, warnings


def codes(warnings: list[dict]) -> set[str]:
    return {w["code"] for w in warnings}


def rules(group: dict) -> set[tuple]:
    return {(c["type"], c["value"]) for c in group["conditions"] if c["kind"] == "monthly"}
