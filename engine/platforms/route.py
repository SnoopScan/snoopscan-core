"""How a catalogue page reaches a store: the route, not the parsing.

The catalogue readers (catalog.py) need more than the bare tier-0 fetcher,
which means the host's own address, no exit, no pacing and no record in
fetch_log. Shopify rate-limits /products.json by client IP, and a
datacenter address is the first it limits: large stores can answer 429 with
`Retry-After: 60` (or 403) to every request from one, while the same URLs answer
200 from a residential line. A listing fetched that way returns nothing.

This is the fetcher they are handed instead. Same `fetch(FetchRequest)`
interface, so the readers do not change. Per page:

1. The route learned for this store's API endpoints — the `api` route class
   (engine/core/route_class.py), NOT the store's HTML pages: direct, or the
   exit type it was learned to need, chosen by the service's own
   `_select_proxy`, which also re-probes direct every Nth success and on a
   clock. What is learned here never changes how the store's pages are
   scraped, and the reverse.
2. A refusal (403, 429, Shopify's 430) with a SHORT Retry-After is waited out
   on the same exit, once. A long one is honoured by not asking that address
   again inside its window: the request moves to another exit instead of
   holding the caller for a minute.
3. A residential exit at tier 0, then tier 1 (a TLS fingerprint is the other
   thing a CDN refuses on). A rate limit on that exit moves to a FRESH exit
   rather than up a rung — a new fingerprint from the same IP is still the
   same IP. No browser rungs: a browser wraps a JSON document in its viewer,
   the same reason feeds stop at tier 1.
4. A PROVIDER that fails — a 407 (credentials), a 402 (out of credit), a
   gateway that does not answer, or a refusal to carry the store — is set
   aside for the rest of the listing and the next provider is asked at once.
   Provider health benches one only after three failures in a row, which is
   too slow inside one request: the next exit came from the same provider.
5. Pages are paced per store through the shared politeness gate.
6. Proxy bytes are capped per listing (`platform_listing_proxy_mb`), so one
   very large catalogue cannot spend the day's shared budget by itself. The
   pages already read are returned; the listing says where it stopped.

The route that served a page is written back to the `api` route profile, so
the next listing starts on it instead of rediscovering the refusal.

Every attempt runs through the service's escalation controller, so it is in
fetch_log and the proxy bandwidth ledger like any other fetch. The PRICE does
not move: catalogue pages are billed per page delivered (`platform_page`),
whichever exit carried them.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from dataclasses import replace
from email.utils import parsedate_to_datetime
from typing import Any

import structlog

from engine.core.fetch.base import FetchRequest, FetchResult
from engine.core.fetch.byte_meter import ALLOWANCE_WORDS, ProxySpend, current_spend, spending
from engine.core.models import Tier
from engine.core.route_class import API
from engine.settings import settings

logger = structlog.get_logger(__name__)

# What a store says when it will not serve this client: forbidden, rate
# limited, and Shopify's own 430 ("security rejection").
REFUSAL_STATUSES = frozenset({403, 429, 430})
# The longest Retry-After worth waiting out on the SAME exit inside a
# synchronous request. Shopify asks for 60s; holding the caller that long to
# re-ask from an address the store has already refused is worse than asking
# from another one now.
RETRY_AFTER_WAIT_MAX_S = 5.0
# Fresh residential exits to try per page before reporting the refusal.
MAX_FRESH_EXITS = 2
# The plain rungs, in order. See the module docstring for why no browser.
CATALOGUE_TIERS = (Tier.HTTP, Tier.IMPERSONATE)
# The gap between two catalogue pages of one store, at least.
PAGE_GAP_MS = 1_000
# Providers to set aside, per page, after a provider-level failure before the
# refusal is reported. Bounded: a registry with every provider drained must not
# spin through them on every page of a forty-page listing.
MAX_PROVIDER_FAILOVERS = 3
MB = 1024 * 1024


def retry_after_seconds(value: str | None, *, now: float | None = None) -> float | None:
    """A Retry-After header in seconds: delta-seconds or an HTTP date."""
    if not value:
        return None
    value = value.strip()
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if when is None:
        return None
    return max(0.0, when.timestamp() - (time.time() if now is None else now))


class CatalogueRoute:
    """A fetcher for one store's catalogue pages. One instance per listing."""

    def __init__(
        self,
        service: Any,
        domain: str,
        *,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._service = service
        self.domain = domain
        self._sleep = sleep
        self._persist = bool(getattr(service, "_persist", False))
        self._profile: Any = None
        self._endpoint: Any = None  # the exit in use; None is direct
        self._loaded = False
        # What the listing learned, for the profile and the response.
        self.served_by: str | None = None  # "direct" or an exit type, last page
        self.refusals = 0
        # Providers that failed at the PROVIDER level during this listing.
        self.avoided: set[str] = set()
        # This listing's proxy allowance (0 = none), and whether it ran out.
        self.spend = ProxySpend(cap_bytes=max(0, settings.platform_listing_proxy_mb) * MB)
        self.allowance_reached = False

    # ------------------------------------------------------------------
    # The interface the catalogue readers call
    # ------------------------------------------------------------------

    async def fetch(self, req: FetchRequest) -> FetchResult:
        await self._load()
        paced = await self._pace()
        # Work that already carries an allowance of its own keeps it.
        spend = current_spend() or self.spend
        try:
            with spending(spend):
                return await self._fetch(req)
        finally:
            if paced:
                await self._service._politeness.release(self.domain)

    # ------------------------------------------------------------------

    async def _load(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        from engine.core.fetch.escalation import DomainProfile

        if self._persist:
            from engine.storage import repositories as repo

            self._profile = await repo.load_domain_profile(self.domain, API)
        else:
            self._profile = DomainProfile(self.domain, route_class=API)
        # The route the profile has learned. AUTO, so a domain that was never
        # flagged goes direct and a flagged one periodically re-probes direct.
        self._endpoint = await self._select(None)

    async def _pace(self) -> bool:
        """Claim this store's next slot. False when there is no gate to hold."""
        acquire = getattr(self._service, "_acquire_politeness", None)
        if acquire is None or not self._persist:
            return False
        from engine.core.politeness import HostBudget, budget_for_plan
        from engine.storage import repositories as repo

        plan = budget_for_plan(None)
        delay, concurrency = await repo.get_politeness(self.domain)
        budget = HostBudget(max(plan.delay_ms, PAGE_GAP_MS), plan.concurrency)
        if not await acquire(self.domain, delay, concurrency, budget):
            # Waited for a slot and gave up: ask anyway rather than fail a
            # listing over our own queue. The gate still spaced the ones before.
            logger.info("catalogue_pacing_gave_up", domain=self.domain)
            return False
        return True

    async def _select(self, mode: Any) -> Any:
        """An exit through the service's own router; None means direct.

        Never a provider that already failed during this listing."""
        from engine.core.errors import ProxyUnavailable
        from engine.core.models import ProxyMode, ScrapeOptions

        options = ScrapeOptions(proxy=mode or ProxyMode.AUTO)
        try:
            with _avoiding(self.avoided):
                return await self._service._select_proxy(self.domain, options, self._profile)
        except ProxyUnavailable as exc:
            logger.info("catalogue_no_exit", domain=self.domain, reason=str(exc))
            return None

    def _provider_failed(self, res: FetchResult, endpoint: Any) -> bool:
        """Did the PROVIDER fail (not the store)? If so, set it aside."""
        if endpoint is None or res.status_code is not None:
            return False
        try:
            from engine.core.proxy import providers as _providers
        except ImportError:  # the open core has no providers
            return False
        if not (
            _providers.looks_like_provider_failure(res.error)
            or _providers.refuses_target(res.error)
        ):
            return False
        provider = _providers.provider_id_from_endpoint(endpoint.scored_as)
        if provider is None:
            return False
        self.avoided.add(provider)
        logger.info(
            "catalogue_provider_failed_over",
            domain=self.domain,
            provider=provider,
            error=(res.error or "")[:120],
        )
        return True

    def _over_allowance(self, res: FetchResult | None = None) -> bool:
        if self.spend.exhausted or (res is not None and ALLOWANCE_WORDS in (res.error or "")):
            if not self.allowance_reached:
                logger.warning(
                    "catalogue_proxy_allowance_reached",
                    domain=self.domain,
                    used_mb=round(self.spend.used_bytes / MB, 1),
                    cap_mb=settings.platform_listing_proxy_mb,
                )
            self.allowance_reached = True
            return True
        return False

    def _stopped(self, req: FetchRequest) -> FetchResult:
        """No request made: this listing's proxy allowance is spent."""
        return FetchResult(
            url=req.url,
            status_code=None,
            headers={},
            body=b"",
            content_type=None,
            tier=str(Tier.HTTP),
            latency_ms=0,
            bytes_transferred=0,
            error=f"no {ALLOWANCE_WORDS}",
        )

    async def _try(self, req: FetchRequest, endpoint: Any, tier: Tier) -> FetchResult:
        """One attempt at one rung through one exit, via the controller."""
        if endpoint is not None and self._over_allowance():
            return self._stopped(req)
        attempt_req = replace(
            req,
            proxy_url=endpoint.connection_url() if endpoint is not None else None,
            proxy_id=endpoint.scored_as if endpoint is not None else None,
            proxy_type=str(endpoint.type) if endpoint is not None else None,
        )
        # The domain's breaker is the HTML pages' verdict; the floor is too
        # (one large store's is `browser`). Neither says anything about its JSON
        # endpoint, and the controller would refuse or skip on either.
        profile = replace(self._profile, circuit_open_until=None)
        outcome = await self._service._controller.fetch(
            attempt_req, profile, forced_tier=tier, escalate=False
        )
        if endpoint is not None and self._persist:
            await self._service._record_proxy_outcome(
                endpoint.scored_as, str(endpoint.type), self.domain, outcome, None
            )
        if outcome.result is not None:
            return outcome.result  # type: ignore[no-any-return]
        # Refused: the controller keeps the verdict, not the response. Rebuild
        # what the reader needs to see — the status, and any Retry-After.
        last = outcome.attempts[-1] if outcome.attempts else None
        details = outcome.verdict.details or {}
        retry_after = details.get("retry_after")
        return FetchResult(
            url=req.url,
            status_code=last.status_code if last else None,
            headers={"retry-after": str(retry_after)} if retry_after else {},
            body=b"",
            content_type=None,
            tier=str(tier),
            latency_ms=last.latency_ms if last else 0,
            bytes_transferred=last.bytes_transferred if last else 0,
            proxy_id=attempt_req.proxy_id,
            proxy_type=attempt_req.proxy_type,
            error=last.error if last else outcome.verdict.signal,
        )

    @staticmethod
    def _refused(res: FetchResult) -> bool:
        return res.status_code in REFUSAL_STATUSES

    async def _fetch(self, req: FetchRequest) -> FetchResult:
        from engine.core.models import ProxyMode

        # 1. The learned route. A provider failing on it is not the store
        #    refusing us: straight to the exits below, without that provider.
        res = await self._try(req, self._endpoint, Tier.HTTP)
        provider_failed = self._provider_failed(res, self._endpoint)
        if not provider_failed and not self._refused(res):
            return await self._served(res, self._endpoint)
        if self._over_allowance(res):
            return res
        if not provider_failed:
            self.refusals += 1

        # 2. A short Retry-After is waited out on the same exit, once.
        wait = retry_after_seconds(res.headers.get("retry-after"))
        if res.status_code == 429 and wait is not None and wait <= RETRY_AFTER_WAIT_MAX_S:
            await self._sleep(wait)
            res = await self._try(req, self._endpoint, Tier.HTTP)
            if not self._refused(res) and not self._provider_failed(res, self._endpoint):
                return await self._served(res, self._endpoint)
        logger.info(
            "catalogue_refused",
            domain=self.domain,
            status=res.status_code,
            retry_after=wait,
            via=str(self._endpoint.type) if self._endpoint is not None else "direct",
        )
        if provider_failed and self._endpoint is not None:
            self._endpoint = None  # its provider is set aside; not the route now

        # 3. Residential exits, climbing the plain rungs on each. A provider
        #    failure does not use up a fresh exit: it sets the provider aside
        #    and asks the next one, a bounded number of times.
        tried_one = False
        fresh = failovers = 0
        while fresh < MAX_FRESH_EXITS and failovers <= MAX_PROVIDER_FAILOVERS:
            endpoint = await self._select(ProxyMode.RESIDENTIAL)
            if endpoint is None:
                break
            tried_one = True
            moved_on = False
            for tier in CATALOGUE_TIERS:
                res = await self._try(req, endpoint, tier)
                if self._provider_failed(res, endpoint):
                    failovers += 1
                    moved_on = True
                    break  # this PROVIDER is down or drained: the next provider
                if self._over_allowance(res):
                    return res
                if not self._refused(res):
                    self._endpoint = endpoint
                    return await self._served(res, endpoint)
                if res.status_code == 429:
                    break  # this ADDRESS is limited: a new exit, not a new rung
            if not moved_on:
                fresh += 1

        # 4. No exit to be had (a self-hosted core): the one climb left is the
        #    fingerprint, from our own address.
        if not tried_one and self._endpoint is None:
            res = await self._try(req, None, Tier.IMPERSONATE)
            if not self._refused(res):
                return await self._served(res, None)
        return res

    async def _served(self, res: FetchResult, endpoint: Any) -> FetchResult:
        """A page came back: remember which route served it."""
        if res.status_code == 200:
            self.served_by = str(endpoint.type) if endpoint is not None else "direct"
        return res

    async def learn(self) -> None:
        """Write the route that served this listing back to the store's `api`
        route profile — never to its HTML pages' (route_class.py).

        The same fields as the scrape path, read fresh so a scrape that saved the profile
        meanwhile is not overwritten: `requires_proxy` and
        `required_proxy_type`, exactly as the scrape path sets them, and one
        success, which also advances the direct re-probe cadence
        (due_direct_reprobe) — without it a domain flagged here with no
        successes would re-probe direct on every request.
        """
        if not self._persist or self.served_by is None:
            return
        from engine.storage import repositories as repo

        try:
            # The `api` route only: the store's HTML pages keep their own.
            profile = await repo.load_domain_profile(self.domain, API)
            if self.served_by == "direct":
                if profile.requires_proxy:
                    logger.info("proxy_need_cleared", domain=self.domain, via="catalogue")
                profile.requires_proxy = False
                profile.required_proxy_type = None
            else:
                if not profile.requires_proxy or profile.required_proxy_type != self.served_by:
                    logger.info(
                        "proxy_type_learned",
                        domain=self.domain,
                        was=profile.required_proxy_type,
                        now=self.served_by,
                        via="catalogue",
                    )
                profile.requires_proxy = True
                profile.required_proxy_type = self.served_by
            profile.success_count += 1
            await repo.save_domain_profile(profile, last_success=True)
        except Exception as exc:  # noqa: BLE001 - learning must never fail a listing
            logger.warning("catalogue_route_not_saved", domain=self.domain, error=str(exc))


@contextmanager
def _avoiding(provider_ids: set[str]) -> Iterator[None]:
    """providers.avoiding, or nothing when the proxy layer is not installed."""
    try:
        from engine.core.proxy import providers as _providers
    except ImportError:
        yield
        return
    with _providers.avoiding(provider_ids):
        yield
