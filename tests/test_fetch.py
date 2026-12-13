"""The network layer, tested against a pretend bank that lives in memory."""

import asyncio
import copy

import httpx
import pytest

from cdr_savings import config, fetch

BRAND = {"brandName": "Test Bank", "dataHolderBrandId": "id-1", "productBaseUri": "https://bank.test/"}
LIST = "/cds-au/v1/banking/products"


def run(handler, known=frozenset()):
    async def go():
        cfg = copy.deepcopy(config.load())
        async with fetch.CdrClient(cfg, transport=httpx.MockTransport(handler), backoff=0) as client:
            return await fetch.fetch_brand(client, BRAND, set(known))

    return asyncio.run(go())


def product(pid):
    return {"productId": pid, "name": pid, "productCategory": "TRANS_AND_SAVINGS_ACCOUNTS"}


def simple_bank(request):
    if request.url.path == LIST:
        return httpx.Response(200, json={"data": {"products": [product("a")]}, "meta": {"totalPages": 1}})
    return httpx.Response(200, json={"data": product(request.url.path.rsplit("/", 1)[1])})


def test_sends_our_name_and_both_version_headers():
    seen = []

    def handler(request):
        seen.append(request.headers)
        return simple_bank(request)

    run(handler)
    assert all(h["User-Agent"] == config.load()["http"]["user_agent"] for h in seen)
    assert (seen[0]["x-v"], seen[0]["x-min-v"]) == ("5", "3")
    assert (seen[1]["x-v"], seen[1]["x-min-v"]) == ("7", "3")


def test_follows_every_page():
    def handler(request):
        if request.url.path != LIST:
            return simple_bank(request)
        page = int(request.url.params["page"])
        return httpx.Response(
            200, json={"data": {"products": [product(f"p{page}")]}, "meta": {"totalPages": 3}}
        )

    r = run(handler)
    assert [p["productId"] for p in r.products] == ["p1", "p2", "p3"]
    assert r.list_complete
    assert set(r.details) == {"p1", "p2", "p3"}


def test_falls_back_to_the_version_a_bank_accepts():
    def handler(request):
        if request.url.path == LIST and ("x-min-v" in request.headers or request.headers["x-v"] != "4"):
            return httpx.Response(406)
        response = simple_bank(request)
        response.headers["x-v"] = request.headers["x-v"]
        return response

    r = run(handler)
    assert r.error is None
    assert r.list_version == "4"


def test_retries_a_busy_bank_then_succeeds():
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(503) if len(calls) < 3 else simple_bank(request)

    assert run(handler).error is None


def test_a_bank_that_stays_down_is_reported_not_raised():
    def handler(request):
        raise httpx.ConnectTimeout("too slow")

    r = run(handler)
    assert r.error == "ConnectTimeout after 4 attempts"
    assert not r.list_complete


def test_keeps_asking_for_a_closed_product_by_id():
    r = run(simple_bank, known={"closed"})
    assert "closed" in r.details
    assert "closed" not in {p["productId"] for p in r.products}


@pytest.mark.parametrize("body", [b"<html>", b"[]", b'{"data": null}'])
def test_nonsense_from_a_bank_is_an_error_not_a_crash(body):
    assert run(lambda request: httpx.Response(200, content=body)).error
