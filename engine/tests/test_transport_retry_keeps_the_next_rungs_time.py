"""A same-tier transport retry must not spend the next rung's time.

Without this, a request could end on a stealth-rung timeout and never reach
stealth_hard: the stealth attempt timed out at its 15s minimum, was retried
for another 15s, and the Camoufox rung was left under its 20s minimum — the
ladder stopped one rung short of the next one. No network; a fake clock
stands in for the wait.
"""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from engine.core.fetch.base import FetchRequest, FetchResult
from engine.core.fetch.escalation import DomainProfile, EscalationController
from engine.core.models import Tier


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def monotonic(self) -> float:
        return self.now


@dataclass
class TimedFetcher:
    """Takes `seconds` of (fake) time, then times out or serves content."""

    name: str
    clock: Clock
    seconds: float
    fails: bool = True
    calls: int = 0

    async def fetch(self, req: FetchRequest) -> FetchResult:
        self.calls += 1
        self.clock.now += self.seconds
        ok = not self.fails
        return FetchResult(
            url=req.url,
            status_code=200 if ok else None,
            headers={},
            body=(b"<html><body>" + b"real content " * 200 + b"</body></html>") if ok else b"",
            content_type="text/html" if ok else None,
            tier=self.name,
            latency_ms=int(self.seconds * 1000),
            bytes_transferred=0,
            error=None if ok else "timeout: Page.goto: Timeout 15000ms exceeded",
        )

    async def healthcheck(self) -> bool:
        return True


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    c = Clock()
    monkeypatch.setattr("engine.core.fetch.escalation.time.monotonic", c.monotonic)
    return c


def _req(timeout_ms: int) -> FetchRequest:
    return FetchRequest(
        url="https://example.com/page",
        timeout_ms=timeout_ms,
        proxy_url="http://u:p@proxy.invalid:8000",
    )


async def test_a_stealth_timeout_goes_up_a_rung_instead_of_starving_it(clock: Clock) -> None:
    stealth = TimedFetcher("stealth", clock, seconds=15.0)
    hard = TimedFetcher("stealth_hard", clock, seconds=10.0, fails=False)
    controller = EscalationController({Tier.STEALTH: stealth, Tier.STEALTH_HARD: hard})

    # 40s: after one 15s stealth timeout, 25s remain. A retry would leave 10s,
    # under stealth_hard's 20s minimum, and the request would end BLOCKED.
    outcome = await controller.fetch(
        _req(40_000), DomainProfile("example.com"), forced_tier=Tier.STEALTH
    )

    assert stealth.calls == 1
    assert hard.calls == 1
    assert outcome.succeeded
    assert outcome.tiers_attempted == ["stealth", "stealth_hard"]


async def test_the_retry_still_happens_when_both_fit(clock: Clock) -> None:
    stealth = TimedFetcher("stealth", clock, seconds=15.0)
    hard = TimedFetcher("stealth_hard", clock, seconds=10.0, fails=False)
    controller = EscalationController({Tier.STEALTH: stealth, Tier.STEALTH_HARD: hard})

    # 120s: 105s left after the first timeout covers another stealth attempt
    # AND the next rung's minimum, so the flaky-connection retry is kept.
    outcome = await controller.fetch(
        _req(120_000), DomainProfile("example.com"), forced_tier=Tier.STEALTH
    )

    assert stealth.calls == 2
    assert outcome.tiers_attempted == ["stealth", "stealth", "stealth_hard"]
    assert outcome.succeeded


async def test_the_top_rung_keeps_its_retry(clock: Clock) -> None:
    """Nothing above it to protect: the retry needs only its own minimum."""
    hard = TimedFetcher("stealth_hard", clock, seconds=21.0)
    controller = EscalationController({Tier.STEALTH_HARD: hard})

    await controller.fetch(
        _req(45_000), DomainProfile("example.com"), forced_tier=Tier.STEALTH_HARD
    )

    assert hard.calls == 2


async def test_a_cheap_rung_keeps_its_retry(clock: Clock) -> None:
    """The case the retry was written for: a flaky connection at tier 0 is
    retried there, not escalated, when the next rung's minimum still fits."""
    http = TimedFetcher("http", clock, seconds=0.5)
    imp = TimedFetcher("impersonate", clock, seconds=0.5, fails=False)
    controller = EscalationController({Tier.HTTP: http, Tier.IMPERSONATE: imp})

    outcome = await controller.fetch(_req(60_000), DomainProfile("example.com"))

    assert outcome.tiers_attempted == ["http", "http", "impersonate"]
