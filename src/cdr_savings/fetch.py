"""Talks to the CDR Register and the banks. Nothing in here interprets the data.

Every response is saved as-is under .cache/raw so the normaliser can be re-run without calling banks again.

Rules this module follows:
- Only official CDR endpoints. The Register tells us each bank's address; we never guess or scrape.
- Polite: a cap on total requests, a lower cap per host, timeouts, and retries that back off.
- One bank failing never stops the others. The failure is recorded and the last good data is kept.
"""

import asyncio
import json
import logging
import random
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote, urlsplit

import httpx

log = logging.getLogger(__name__)

# Worth trying again: the server was busy or briefly broken.
RETRY_STATUSES = {408, 425, 429, 500, 502, 503, 504, 520, 522, 524}
MAX_PAGES = 50


class FetchError(Exception):
    """A request that did not give us usable JSON, with a short reason for the status report."""


@dataclass
class BrandResult:
    """Everything one fetch run learned about one brand."""

    slug: str
    name: str
    brand_id: str | None
    base_uri: str | None
    products: list[dict] = field(default_factory=list)
    details: dict[str, dict] = field(default_factory=dict)
    # productId -> reason. "gone" means the bank answered 404 for an ID it used to publish.
    detail_errors: dict[str, str] = field(default_factory=dict)
    list_version: str | None = None
    detail_versions: list[str] = field(default_factory=list)
    list_complete: bool = False
    error: str | None = None
    fetched_at: str | None = None


def utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def slugify(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


class CdrClient:
    """A small wrapper around httpx that adds politeness, retries and CDR version negotiation."""

    def __init__(self, cfg: dict, transport: httpx.AsyncBaseTransport | None = None, backoff: float = 1.0):
        http = cfg["http"]
        self.cfg = cfg
        self.backoff = backoff
        self.max_attempts = http["max_attempts"]
        self._total = asyncio.Semaphore(http["max_concurrent_requests"])
        self._per_host_limit = http["max_concurrent_per_host"]
        self._hosts: dict[str, asyncio.Semaphore] = {}
        self._client = httpx.AsyncClient(
            headers={"User-Agent": http["user_agent"], "Accept": "application/json"},
            timeout=httpx.Timeout(http["timeout_seconds"]),
            follow_redirects=True,
            transport=transport,
        )

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        await self._client.aclose()

    def _host(self, url: str) -> asyncio.Semaphore:
        host = urlsplit(url).netloc
        return self._hosts.setdefault(host, asyncio.Semaphore(self._per_host_limit))

    async def _get(self, url: str, params: dict | None, headers: dict) -> httpx.Response:
        """One GET with retries. The wait doubles each time, plus a little randomness."""
        reason = "no attempt made"
        for attempt in range(1, self.max_attempts + 1):
            wait = self.backoff * 2 ** (attempt - 1) + random.uniform(0, self.backoff / 2)
            try:
                async with self._host(url), self._total:
                    response = await self._client.get(url, params=params, headers=headers)
                if response.status_code not in RETRY_STATUSES:
                    return response
                reason = f"HTTP {response.status_code}"
                retry_after = response.headers.get("Retry-After", "")
                if retry_after.isdigit():
                    wait = min(max(wait, float(retry_after)), 60)
            except httpx.HTTPError as exc:
                reason = type(exc).__name__
            if attempt < self.max_attempts:
                await asyncio.sleep(wait)
        raise FetchError(f"{reason} after {self.max_attempts} attempts")

    async def get_json(self, url: str, versions: list[int], params: dict | None = None) -> tuple[dict, str]:
        """GET with CDR version negotiation. Returns the JSON body and the version the bank used.

        First we ask for the newest version and say the oldest we accept (x-v and x-min-v). Banks are meant
        to pick the best match. Some answer 406 instead, so we then ask for each version by name.
        """
        attempts = [{"x-v": str(versions[0]), "x-min-v": str(versions[-1])}]
        attempts += [{"x-v": str(v)} for v in versions]
        response = None
        for headers in attempts:
            response = await self._get(url, params, headers)
            if response.status_code != 406:
                break
            log.info("406 from %s with %s, trying the next version", urlsplit(url).netloc, headers)
        if response.status_code != 200:
            raise FetchError(f"HTTP {response.status_code}")
        try:
            body = response.json()
        except ValueError as exc:
            raise FetchError("response was not JSON") from exc
        if not isinstance(body, dict):
            raise FetchError("JSON body was not an object")
        return body, response.headers.get("x-v") or f"asked for {headers['x-v']}"


async def fetch_register(client: CdrClient) -> list[dict]:
    cdr = client.cfg["cdr"]
    body, _ = await client.get_json(cdr["register_url"], [cdr["register_version"]])
    brands = body.get("data")
    if not isinstance(brands, list) or not brands:
        raise FetchError("the CDR Register returned no brands")
    return brands


async def fetch_brand(client: CdrClient, brand: dict, known_ids: set[str]) -> BrandResult:
    """Fetch one bank's product list, then the detail record for every product.

    known_ids are products we have seen before. Banks only have to list products that are open to new
    customers, so an account can leave the list while thousands of people still hold it. We keep asking for
    those by ID for as long as the bank answers.
    """
    cdr = client.cfg["cdr"]
    name = brand.get("brandName") or "unknown"
    result = BrandResult(
        slug=slugify(name),
        name=name,
        brand_id=brand.get("dataHolderBrandId") or brand.get("interimId"),
        base_uri=brand.get("productBaseUri") or brand.get("publicBaseUri"),
        fetched_at=utc_now(),
    )
    if not result.base_uri:
        result.error = "no product address in the Register"
        return result

    url = f"{result.base_uri.rstrip('/')}/cds-au/v1/banking/products"
    params = {"product-category": cdr["product_category"], "page-size": client.cfg["http"]["page_size"]}
    try:
        page = 1
        while page <= MAX_PAGES:
            body, result.list_version = await client.get_json(
                url, cdr["list_versions"], params | {"page": page}
            )
            data = body.get("data")
            rows = (data or {}).get("products") if isinstance(data, dict) else None
            if not isinstance(rows, list):
                raise FetchError("product list was missing from the response")
            result.products += [r for r in rows if isinstance(r, dict) and r.get("productId")]
            total_pages = (body.get("meta") or {}).get("totalPages") or 1
            if page >= int(total_pages) or not rows:
                result.list_complete = True
                break
            page += 1
    except FetchError as exc:
        result.error = str(exc)
        log.warning("%s: product list failed: %s", name, exc)
        return result

    # Some banks ignore the category filter, so apply it again here.
    result.products = [
        p
        for p in result.products
        if p.get("productCategory", cdr["product_category"]) == cdr["product_category"]
    ]
    listed = {p["productId"] for p in result.products}

    async def detail(product_id: str) -> None:
        try:
            body, version = await client.get_json(
                f"{url}/{quote(product_id, safe='')}", cdr["detail_versions"]
            )
            data = body.get("data")
            if not isinstance(data, dict) or not data.get("productId"):
                raise FetchError("product detail was missing from the response")
            result.details[product_id] = data
            result.detail_versions.append(version)
        except FetchError as exc:
            gone = str(exc) in {"HTTP 404", "HTTP 410", "HTTP 422"} and product_id not in listed
            result.detail_errors[product_id] = "gone" if gone else str(exc)
            log.warning("%s: detail for %s failed: %s", name, product_id, exc)

    await asyncio.gather(*(detail(pid) for pid in sorted(listed | known_ids)))
    result.detail_versions = sorted(set(result.detail_versions))
    return result


async def fetch_all(
    client: CdrClient, known: dict[str, set[str]], slug_for: Callable[[str | None, str], str]
) -> list[BrandResult]:
    """Fetch every brand on the Register. `known` maps a bank's slug to product IDs seen on earlier runs."""
    brands = await fetch_register(client)
    log.info("The CDR Register lists %d banking brands", len(brands))
    tasks = []
    for b in brands:
        brand_id = b.get("dataHolderBrandId") or b.get("interimId")
        slug = slug_for(brand_id, slugify(b.get("brandName") or "unknown"))
        tasks.append(fetch_brand(client, b, known.get(slug, set())))
    return sorted(await asyncio.gather(*tasks), key=lambda r: r.slug)


def save_raw(results: list[BrandResult], folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for old in folder.glob("*.json"):
        old.unlink()
    for r in results:
        (folder / f"{r.slug}.json").write_text(json.dumps(r.__dict__, indent=1, ensure_ascii=False))


def load_raw(folder: Path) -> list[BrandResult]:
    return [BrandResult(**json.loads(p.read_text())) for p in sorted(folder.glob("*.json"))]
