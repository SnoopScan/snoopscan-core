"""The breaker's own refusal is not a geo-gate, and a probe tests the IP only.

Once a domain's breaker trips, every later request is refused by it. If each
refusal is then "retried from another country", which holds the breaker open
for the probe, and the probe runs at impersonate although the caller asked for
`browser`, a page only a browser can render comes back as a shell, fails
extraction, and each failure reopens the breaker for twice as long — from
fifteen minutes to the full day within minutes — while the browser rung that
was working is never tried again.
"""

from __future__ import annotations

import time

import pytest

from engine.core.detect.validator import Reason, Verdict
from engine.core.fetch.base import FetchRequest
from engine.core.fetch.escalation import DomainProfile, EscalationController
from engine.core.models import Tier
from engine.core.scrape_service import _geo_probe_tier, _is_geo_retryable

FETCHERS = {tier: object() for tier in (Tier.HTTP, Tier.IMPERSONATE, Tier.BROWSER, Tier.STEALTH)}


@pytest.mark.anyio
@pytest.mark.parametrize("url_only", [False, True])
async def test_the_breakers_refusal_is_not_retried_from_another_country(url_only: bool) -> None:
    """Read off the controller's real refusal, domain-wide and per-url."""
    tripped = DomainProfile(
        "google.com", circuit_open_until=time.time() + 600, circuit_is_url_only=url_only
    )
    outcome = await EscalationController({}).fetch(
        FetchRequest(url="https://www.google.com/maps/search/plumbers", timeout_ms=1000),
        tripped,
    )

    assert outcome.result is None and outcome.verdict.reason == Reason.BLOCKED
    assert not _is_geo_retryable(outcome.verdict), "the target was never contacted"


def test_a_real_block_is_still_retried_from_another_country() -> None:
    """Negative control: the geo retry itself is kept for what it is for."""
    for signal in ("status_403", "datadome", "google_unusual_traffic"):
        assert _is_geo_retryable(
            Verdict(ok=False, reason=Reason.BLOCKED, signal=signal, confidence=1.0)
        )
    assert _is_geo_retryable(
        Verdict(ok=False, reason=Reason.SOFT_BLOCK, signal="near_empty", confidence=0.8)
    )


def test_a_named_rung_is_the_rung_the_country_probe_uses() -> None:
    assert _geo_probe_tier(FETCHERS, Tier.BROWSER) == Tier.BROWSER
    assert _geo_probe_tier(FETCHERS, Tier.STEALTH) == Tier.STEALTH


def test_auto_still_probes_at_the_cheapest_good_fingerprint() -> None:
    assert _geo_probe_tier(FETCHERS) == Tier.IMPERSONATE
    assert _geo_probe_tier(FETCHERS, None) == Tier.IMPERSONATE
    assert _geo_probe_tier({Tier.HTTP: object()}) == Tier.HTTP


def test_a_named_rung_that_is_not_wired_falls_back_to_the_cheap_probe() -> None:
    assert _geo_probe_tier({Tier.HTTP: object(), Tier.IMPERSONATE: object()}, Tier.BROWSER) == (
        Tier.IMPERSONATE
    )
