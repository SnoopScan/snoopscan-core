"""Route classes against the real schema (migration 0046).

The unit tests in test_routes_are_learned_per_class.py pin the service; these
pin the SQL under it: a class's row never touches the domain's, the breaker
window is filtered per class, the clock-based re-probe is claimed once per
window, and a reset closes every class's breaker. Skipped without Postgres.
"""

from __future__ import annotations

import os
import time
import uuid
from collections.abc import AsyncIterator

import pytest

from engine.core.fetch.escalation import DomainProfile
from engine.core.models import Tier
from engine.core.route_class import API, MAPS, PAGE
from engine.storage import db
from engine.storage import repositories as repo

pytestmark = pytest.mark.integration


@pytest.fixture
async def domain() -> AsyncIterator[str]:
    os.environ.setdefault("ENGINE_DATABASE_URL", "postgresql://localhost:5432/scraping_engine")
    try:
        if not await db.healthy():
            pytest.skip("Postgres is required")
        await db.fetchval("SELECT 1 FROM domain_route_profiles LIMIT 1")
    except Exception:  # noqa: BLE001 - unavailable or unmigrated database skips
        pytest.skip("Postgres at migration 0046 is required")
    name = f"route-class-{uuid.uuid4().hex[:10]}.invalid"
    yield name
    # Only the rows this test made.
    await db.execute("DELETE FROM domain_route_profiles WHERE domain = $1", name)
    await db.execute("DELETE FROM domain_profiles WHERE domain = $1", name)
    await db.execute("DELETE FROM fetch_log WHERE domain = $1", name)


async def test_a_class_row_never_touches_the_domains_row(domain: str) -> None:
    await repo.save_domain_profile(
        DomainProfile(domain, min_working_tier=Tier.STEALTH, success_count=40)
    )
    api = await repo.load_domain_profile(domain, API)
    assert api.route_class == API and api.min_working_tier == Tier.HTTP, "inherited the floor"

    api.requires_proxy = True
    api.required_proxy_type = "residential"
    api.circuit_open_until = time.time() + 600
    api.success_count = 2
    await repo.save_domain_profile(api, last_success=True)

    page = await repo.load_domain_profile(domain)
    assert page.route_class == PAGE
    assert not page.requires_proxy and page.circuit_open_until is None
    assert page.min_working_tier == Tier.STEALTH and page.success_count == 40

    again = await repo.load_domain_profile(domain, API)
    assert again.requires_proxy and again.required_proxy_type == "residential"
    assert again.circuit_open and again.success_count == 2
    assert (await repo.load_domain_profile(domain, MAPS)).requires_proxy is False


async def test_host_facts_are_shared_with_every_class(domain: str) -> None:
    await repo.save_domain_profile(DomainProfile(domain, detected_waf="datadome"))
    await repo.record_working_country(domain, "us")
    maps = await repo.load_domain_profile(domain, MAPS)
    assert maps.working_country == "us" and maps.detected_waf == "datadome"


async def test_the_clock_reprobe_is_claimed_once_a_window(domain: str) -> None:
    flagged = DomainProfile(domain, route_class=API, requires_proxy=True)
    await repo.save_domain_profile(flagged)
    # Flagged just now: proved now, so not due inside the window...
    assert not await repo.claim_direct_reprobe(domain, API, 3600)
    # ...and due once it has passed, to exactly one caller.
    assert await repo.claim_direct_reprobe(domain, API, 0)
    await db.execute(
        "UPDATE domain_route_profiles SET direct_probed_at = now() - interval '2 hours' "
        "WHERE domain = $1",
        domain,
    )
    claims = [await repo.claim_direct_reprobe(domain, API, 3600) for _ in range(3)]
    assert claims == [True, False, False]
    # The page class is a different route with its own clock.
    assert not await repo.claim_direct_reprobe(domain, PAGE, 0), "an unflagged route claimed"


async def test_a_flag_written_before_the_clock_existed_is_due_at_once(domain: str) -> None:
    await repo.save_domain_profile(DomainProfile(domain, requires_proxy=True))
    await db.execute("UPDATE domain_profiles SET direct_probed_at = NULL WHERE domain = $1", domain)
    assert await repo.claim_direct_reprobe(domain, PAGE, 12 * 3600)


async def test_clearing_the_flag_clears_its_clock(domain: str) -> None:
    profile = DomainProfile(domain, requires_proxy=True)
    await repo.save_domain_profile(profile)
    profile.requires_proxy = False
    await repo.save_domain_profile(profile)
    stamp = await db.fetchval(
        "SELECT direct_probed_at FROM domain_profiles WHERE domain = $1", domain
    )
    assert stamp is None


async def test_the_breaker_window_is_per_class(domain: str) -> None:
    for i in range(5):
        await repo.log_fetch_attempt(
            domain=domain,
            url_hash=bytes([i]) * 32,
            tier="browser",
            outcome="blocked",
            route_class=MAPS,
        )
    await repo.log_fetch_attempt(
        domain=domain, url_hash=b"\x09" * 32, tier="http", outcome="success", route_class=PAGE
    )
    maps = await repo.recent_domain_outcomes_by_url(domain, route_class=MAPS)
    page = await repo.recent_domain_outcomes_by_url(domain)
    assert [ok for _, ok in maps] == [False] * 5
    assert [ok for _, ok in page] == [True], "Maps' failures filled the pages' window"


async def test_resetting_the_breaker_closes_every_class(domain: str) -> None:
    await repo.save_domain_profile(
        DomainProfile(domain, route_class=MAPS, circuit_open_until=time.time() + 600)
    )
    assert await repo.reset_domain_circuit(domain)
    assert not (await repo.load_domain_profile(domain, MAPS)).circuit_open
