"""/v1/products past a store that refuses the engine's own address.

A store can answer /products.json from a datacenter address with 429 and
`Retry-After: 60`, or with 403, while the same URLs answer 200 from a
residential line. Read with the bare tier-0 fetcher, such a catalogue comes
back empty and is still billed. These pin the route that paces, escalates and
bills only for pages delivered.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

import pytest

from engine.api.routes.platforms import listing_cost
from engine.core import credits
from engine.core.detect.validator import Reason, Verdict
from engine.core.fetch.base import FetchRequest, FetchResult
from engine.core.fetch.escalation import Attempt, DomainProfile, EscalationOutcome
from engine.core.models import ProxyMode, Tier
from engine.platforms import catalog, route
from engine.platforms.models import Listing, Product
from engine.platforms.route import CatalogueRoute, retry_after_seconds

ROOT = "https://shop.test"
PAGE1 = f"{ROOT}/products.json?limit=250&page=1"
PAGE2 = f"{ROOT}/products.json?limit=250&page=2"


def _products(n: int, start: int = 0) -> bytes:
    return json.dumps(
        {
            "products": [
                {"id": i, "title": f"P{i}", "handle": f"p{i}", "variants": [{"price": "1.00"}]}
                for i in range(start, start + n)
            ]
        }
    ).encode()


@dataclass
class _Endpoint:
    scored_as: str
    type: str = "residential"

    def connection_url(self) -> str:
        return f"http://{self.scored_as}@proxy.test:1"


@dataclass
class _Answer:
    status: int
    body: bytes = b""
    retry_after: str | None = None


@dataclass
class _Controller:
    """Answers by (url, exit, tier). A refusal comes back the way the real
    controller returns one: no result, the status on the attempt, Retry-After
    in the verdict."""

    answer: Any
    calls: list[tuple[str, str, str]] = field(default_factory=list)

    async def fetch(
        self, req: FetchRequest, profile: DomainProfile, **kw: Any
    ) -> EscalationOutcome:
        tier: Tier = kw["forced_tier"]
        via = req.proxy_id or "direct"
        self.calls.append((req.url, via, str(tier)))
        a: _Answer = self.answer(req.url, via, tier)
        attempt = Attempt(
            tier=tier,
            verdict=Verdict(ok=a.status == 200, reason=None, signal=None, confidence=1.0),
            latency_ms=5,
            status_code=a.status,
            bytes_transferred=len(a.body),
            proxy_id=req.proxy_id,
        )
        if a.status == 200:
            res = FetchResult(
                url=req.url,
                status_code=200,
                headers={"content-type": "application/json"},
                body=a.body,
                content_type="application/json",
                tier=str(tier),
                latency_ms=5,
                bytes_transferred=len(a.body),
                proxy_id=req.proxy_id,
                proxy_type=req.proxy_type,
            )
            return EscalationOutcome(result=res, verdict=attempt.verdict, attempts=[attempt])
        verdict = Verdict(
            ok=False,
            reason=Reason.BLOCKED,
            signal=f"status_{a.status}",
            confidence=0.95,
            details={"status_code": a.status, "retry_after": a.retry_after},
        )
        attempt.verdict = verdict
        return EscalationOutcome(result=None, verdict=verdict, attempts=[attempt])


class _Service:
    def __init__(self, answer: Any, *, learned: _Endpoint | None = None, exits: int = 5) -> None:
        self._persist = False
        self._controller = _Controller(answer)
        self.learned = learned
        self.minted = 0
        self.exits = exits
        self.selections: list[str] = []
        self.proxy_outcomes: list[tuple[str, bool]] = []

    async def _select_proxy(self, domain: str, options: Any, profile: Any) -> Any:
        self.selections.append(str(options.proxy))
        if options.proxy == ProxyMode.AUTO:
            return self.learned
        if self.minted >= self.exits:
            return None
        self.minted += 1
        return _Endpoint(f"resi-{self.minted}")

    async def _record_proxy_outcome(
        self, endpoint_id: str, ptype: Any, domain: str, outcome: Any, job: Any
    ) -> None:
        self.proxy_outcomes.append((endpoint_id, outcome.verdict.ok))


def _route(service: _Service) -> tuple[CatalogueRoute, list[float]]:
    slept: list[float] = []

    async def sleep(s: float) -> None:
        slept.append(s)

    return CatalogueRoute(service, "shop.test", sleep=sleep), slept


# --------------------------------------------------------------------------
# Retry-After
# --------------------------------------------------------------------------


def test_retry_after_reads_seconds_and_http_dates() -> None:
    assert retry_after_seconds("60") == 60
    assert retry_after_seconds("2.5") == 2.5
    assert retry_after_seconds(None) is None and retry_after_seconds("soon") is None
    assert retry_after_seconds("Thu, 01 Jan 1970 00:01:40 GMT", now=40) == pytest.approx(60)
    assert retry_after_seconds("Thu, 01 Jan 1970 00:00:10 GMT", now=40) == 0


async def test_a_short_retry_after_is_waited_out_on_the_same_route() -> None:
    seen = {"n": 0}

    def answer(url: str, via: str, tier: Tier) -> _Answer:
        seen["n"] += 1
        return _Answer(429, retry_after="2") if seen["n"] == 1 else _Answer(200, _products(3))

    svc = _Service(answer)
    r, slept = _route(svc)
    out = await catalog.shopify_catalog(ROOT, r)
    assert slept == [2.0]
    assert [c[1] for c in svc._controller.calls] == ["direct", "direct"]
    assert out.total == 3 and out.pages_fetched == 1 and r.served_by == "direct"
    assert svc.minted == 0, "no exit bought for a limit that lifted in two seconds"


async def test_a_long_retry_after_moves_to_a_residential_exit_instead_of_waiting() -> None:
    def answer(url: str, via: str, tier: Tier) -> _Answer:
        return _Answer(429, retry_after="60") if via == "direct" else _Answer(200, _products(4))

    svc = _Service(answer)
    r, slept = _route(svc)
    out = await catalog.shopify_catalog(ROOT, r)
    assert slept == [], "the caller is not held for Shopify's minute"
    assert svc._controller.calls == [(PAGE1, "direct", "http"), (PAGE1, "resi-1", "http")]
    assert out.total == 4 and out.pages_fetched == 1
    assert r.served_by == "residential"


# --------------------------------------------------------------------------
# Escalation
# --------------------------------------------------------------------------


async def test_a_403_climbs_to_impersonate_on_the_exit() -> None:
    def answer(url: str, via: str, tier: Tier) -> _Answer:
        if via != "direct" and tier == Tier.IMPERSONATE:
            return _Answer(200, _products(2))
        return _Answer(403)

    svc = _Service(answer)
    r, _ = _route(svc)
    out = await catalog.shopify_catalog(ROOT, r)
    assert svc._controller.calls == [
        (PAGE1, "direct", "http"),
        (PAGE1, "resi-1", "http"),
        (PAGE1, "resi-1", "impersonate"),
    ]
    assert out.total == 2


async def test_a_rate_limited_exit_is_swapped_for_a_fresh_one_not_climbed() -> None:
    def answer(url: str, via: str, tier: Tier) -> _Answer:
        return _Answer(200, _products(1)) if via == "resi-2" else _Answer(429, retry_after="60")

    svc = _Service(answer)
    r, _ = _route(svc)
    out = await catalog.shopify_catalog(ROOT, r)
    assert svc._controller.calls == [
        (PAGE1, "direct", "http"),
        (PAGE1, "resi-1", "http"),
        (PAGE1, "resi-2", "http"),
    ]
    assert out.total == 1


async def test_a_store_that_refuses_every_route_is_reported_and_bounded() -> None:
    svc = _Service(lambda url, via, tier: _Answer(403))
    r, _ = _route(svc)
    out = await catalog.shopify_catalog(ROOT, r)
    assert out.products == [] and out.note == "products.json answered 403"
    assert out.pages_fetched == 0, "nothing delivered, nothing to bill"
    # direct, then two fresh exits each at both plain rungs — and never a browser
    assert len(svc._controller.calls) == 1 + route.MAX_FRESH_EXITS * 2
    assert {c[2] for c in svc._controller.calls} == {"http", "impersonate"}


async def test_with_no_proxy_layer_the_fingerprint_is_the_one_climb_left() -> None:
    def answer(url: str, via: str, tier: Tier) -> _Answer:
        return _Answer(200, _products(1)) if tier == Tier.IMPERSONATE else _Answer(403)

    svc = _Service(answer, exits=0)
    r, _ = _route(svc)
    out = await catalog.shopify_catalog(ROOT, r)
    assert svc._controller.calls == [(PAGE1, "direct", "http"), (PAGE1, "direct", "impersonate")]
    assert out.total == 1


async def test_later_pages_stay_on_the_route_that_worked() -> None:
    def answer(url: str, via: str, tier: Tier) -> _Answer:
        if via == "direct":
            return _Answer(429, retry_after="60")
        return _Answer(200, _products(250) if url == PAGE1 else _products(10, 250))

    svc = _Service(answer)
    r, _ = _route(svc)
    out = await catalog.shopify_catalog(ROOT, r, limit=5000)
    assert svc._controller.calls == [
        (PAGE1, "direct", "http"),
        (PAGE1, "resi-1", "http"),
        (PAGE2, "resi-1", "http"),
    ]
    assert out.total == 260 and out.pages_fetched == 2


async def test_a_learned_exit_is_where_the_listing_starts() -> None:
    svc = _Service(lambda url, via, tier: _Answer(200, _products(5)), learned=_Endpoint("known"))
    r, _ = _route(svc)
    await catalog.shopify_catalog(ROOT, r)
    assert svc._controller.calls == [(PAGE1, "known", "http")]
    assert svc.selections == ["auto"]


async def test_the_html_breaker_and_floor_do_not_gate_the_json_endpoint() -> None:
    profiles: list[DomainProfile] = []
    svc = _Service(lambda url, via, tier: _Answer(200, _products(1)))
    real = svc._controller.fetch

    async def spy(req: FetchRequest, profile: DomainProfile, **kw: Any) -> EscalationOutcome:
        profiles.append(profile)
        assert kw["forced_tier"] == Tier.HTTP and kw["escalate"] is False
        return await real(req, profile, **kw)

    svc._controller.fetch = spy  # type: ignore[method-assign]
    r, _ = _route(svc)
    await r._load()
    r._profile.circuit_open_until = 9e18
    r._profile.min_working_tier = Tier.BROWSER
    await catalog.shopify_catalog(ROOT, r)
    assert profiles and profiles[0].circuit_open_until is None


# --------------------------------------------------------------------------
# Pacing and learning, through the existing gate and profile
# --------------------------------------------------------------------------


async def test_pages_are_paced_through_the_politeness_gate_and_the_route_is_learned(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from engine.storage import repositories as repo

    stored = DomainProfile("shop.test", success_count=7)
    saved: list[DomainProfile] = []

    async def load(domain: str, route_class: str = "page") -> DomainProfile:
        assert route_class == "api", "a catalogue learns its own route, not the pages'"
        return DomainProfile(**{**stored.__dict__, "route_class": route_class})

    async def save(profile: DomainProfile, **kw: Any) -> None:
        saved.append(profile)

    async def politeness(domain: str) -> tuple[None, None]:
        return None, None

    monkeypatch.setattr(repo, "load_domain_profile", load)
    monkeypatch.setattr(repo, "save_domain_profile", save)
    monkeypatch.setattr(repo, "get_politeness", politeness)

    def answer(url: str, via: str, tier: Tier) -> _Answer:
        if via == "direct":
            return _Answer(429, retry_after="60")
        return _Answer(200, _products(250) if url == PAGE1 else _products(1, 250))

    svc = _Service(answer)
    svc._persist = True
    gate: list[int] = []
    released: list[str] = []

    async def acquire(domain: str, delay: Any, conc: Any, budget: Any) -> bool:
        gate.append(budget.delay_ms)
        return True

    class _Gate:
        async def release(self, domain: str) -> None:
            released.append(domain)

    svc._acquire_politeness = acquire  # type: ignore[attr-defined]
    svc._politeness = _Gate()  # type: ignore[attr-defined]

    from engine.platforms.service import PlatformService

    ps = PlatformService.__new__(PlatformService)
    ps._service = svc
    monkeypatch.setattr(ps, "route", lambda url: CatalogueRoute(svc, "shop.test"))
    listing = await ps._routed(ROOT, catalog.shopify_catalog, 5000)

    assert len(gate) == 2 and all(d >= route.PAGE_GAP_MS for d in gate), "one slot per page"
    assert released == ["shop.test", "shop.test"]
    assert len(saved) == 1
    assert saved[0].requires_proxy is True and saved[0].required_proxy_type == "residential"
    assert saved[0].route_class == "api"
    assert saved[0].success_count == 8, "the re-probe cadence advances"
    assert listing.exit_type == "residential"


async def test_a_direct_answer_on_a_flagged_domain_clears_the_flag(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from engine.storage import repositories as repo

    saved: list[DomainProfile] = []

    async def load(domain: str, route_class: str = "page") -> DomainProfile:
        return DomainProfile(
            domain,
            requires_proxy=True,
            required_proxy_type="residential",
            route_class=route_class,
        )

    async def save(profile: DomainProfile, **kw: Any) -> None:
        saved.append(profile)

    monkeypatch.setattr(repo, "load_domain_profile", load)
    monkeypatch.setattr(repo, "save_domain_profile", save)
    svc = _Service(lambda url, via, tier: _Answer(200, _products(1)))
    svc._persist = True
    r = CatalogueRoute(svc, "shop.test")  # no gate on the fake: unpaced
    svc_any: Any = svc
    svc_any._acquire_politeness = None
    await catalog.shopify_catalog(ROOT, r)
    await r.learn()
    assert saved[0].requires_proxy is False and saved[0].required_proxy_type is None


# --------------------------------------------------------------------------
# Price: per page delivered, whichever exit carried it
# --------------------------------------------------------------------------


def test_a_listing_that_delivered_nothing_costs_nothing() -> None:
    cost = listing_cost(
        Listing(platform="shopify", source="api", note="products.json answered 429")
    )
    assert credits.credits_for(cost) == 0


def test_an_exit_is_reported_but_not_priced() -> None:
    items = [Product(platform="shopify", id="1", title="P1")]
    direct = Listing(platform="shopify", source="api", pages_fetched=3, products=items)
    via_exit = Listing(
        platform="shopify",
        source="api",
        pages_fetched=3,
        products=items,
        exit_type="residential",
    )
    a, b = listing_cost(direct), listing_cost(via_exit)
    assert (
        credits.credits_for(a)
        == credits.credits_for(b)
        == 1 + 3 * credits.DEFAULT_COSTS["platform_page"]
    )
    assert b.proxy_used and b.proxy_type == "residential" and b.proxy_bytes == 0
    assert "exit_type" not in via_exit.model_dump()
