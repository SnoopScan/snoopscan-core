"""POST /v1/products and POST /v1/posts — a site's own data, the way it
publishes it. Synchronous.

A Shopify store lists its whole catalogue at /products.json; WooCommerce's Store
API, WordPress's REST API, Substack's archive, Squarespace's ?format=json and
Discourse's /latest.json all answer without a key. Asking is one request per
page instead of a crawl. The module that knows this is proprietary; its absence
is a 503 with a reason, like Places.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from engine.api import billing
from engine.api.deps import ApiKeyDep, ServiceDep
from engine.core.errors import PlatformsUnavailable
from engine.core.models import Cost
from engine.core.ssrf import resolve_and_validate

router = APIRouter(tags=["platforms"])


class ListingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str = Field(description="The store or blog to read, e.g. `https://shop.example.com`.")
    limit: int = Field(
        default=500, ge=1, le=10_000, description="The most items to return, 1 to 10,000."
    )


def _load(scrape_service: Any) -> Any:
    try:
        from engine.platforms.service import PlatformService
    except ImportError as exc:
        raise PlatformsUnavailable() from exc
    return PlatformService(scrape_service)


def listing_cost(listing: Any) -> Cost:
    """What a listing is billed: `platform_page` per page DELIVERED.

    A listing that delivered nothing carries no cost: a store that refuses
    every route is not charged for an empty answer. An
    exit that carried the pages is reported, not priced: `proxy_bytes` stays
    zero so the rate is the plain one, as the rate card promises.
    """
    if isinstance(listing.fetch_cost, Cost):
        # The listing needed a page through the full ladder: that fetch's own
        # price, plus the plain listing pages tried before it.
        extras = {**listing.fetch_cost.extras, "platform_page": listing.pages_fetched}
        return listing.fetch_cost.model_copy(update={"extras": extras})
    # Nothing delivered, nothing billed: no page, or pages that held no
    # products or posts (an empty store, a probed collection that is not a
    # shop, a JSON endpoint answering an empty list).
    if not listing.pages_fetched or not (listing.products or listing.posts):
        return Cost()
    exit_type = getattr(listing, "exit_type", None)
    return Cost(
        tier="http",
        proxy_used=exit_type is not None,
        proxy_type=exit_type,
        extras={"platform_page": listing.pages_fetched},
    )


async def _run(kind: str, body: ListingRequest, key: Any, service: Any) -> dict[str, Any]:
    await resolve_and_validate(body.url)
    billing.assert_credits(key)
    platforms = _load(service)
    listing = await (platforms.products if kind == "products" else platforms.posts)(
        body.url, limit=body.limit
    )
    cost = listing_cost(listing)
    await billing.charge(key, endpoint=kind, url=body.url, cost=cost)
    data = listing.model_dump(exclude_none=False)
    data["cost"] = cost.model_dump(exclude_none=True)
    return {"success": True, "data": data}


@router.post("/products")
async def products(body: ListingRequest, key: ApiKeyDep, service: ServiceDep) -> dict[str, Any]:
    """List every product a store publishes: title, price, variants, stock and link."""
    return await _run("products", body, key, service)


@router.post("/posts")
async def posts(body: ListingRequest, key: ApiKeyDep, service: ServiceDep) -> dict[str, Any]:
    """List every post a blog or forum publishes, newest first."""
    return await _run("posts", body, key, service)
