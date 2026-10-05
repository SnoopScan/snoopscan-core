"""The message a caller reads says what happened and what to do, never how we work.

Stripe ("Something went wrong on Stripe's end") and Firecrawl ("This site
restricts automated access to the requested content") name no part of their
own machinery in an error. Neither may this one: no circuit breaker, time
budget, per-host pacing slot or fetch tier. The signal still travels in
`detail` and in the logs.
"""

from __future__ import annotations

import re

import pytest

from engine.core import errors
from engine.core.errors import (
    ENGINE_SIDE_SIGNALS,
    EngineRefused,
    InsufficientCredits,
    JobNotFound,
    ProxyUnavailable,
    RateLimited,
    TargetError,
    Timeout,
)

# Internal terms. A caller has no use for any of them.
MACHINERY = (
    "breaker",
    "circuit",
    "tier",
    "rung",
    "ladder",
    "engine",
    "pacing",
    "budget",
    "backed off",
    "escalat",
    "configuration",
    "provider",
)


def _plain(message: str) -> list[str]:
    # A request parameter the caller sent, in backticks, is theirs to name.
    low = re.sub(r"`[^`]*`", "", message).lower()
    return [word for word in MACHINERY if word in low]


@pytest.mark.parametrize("signal", sorted(ENGINE_SIDE_SIGNALS) + ["some_new_signal"])
def test_an_engine_side_refusal_reads_plainly(signal: str) -> None:
    err = EngineRefused(signal, tiers_attempted=["http"], minutes=5)
    assert _plain(err.message) == [], err.message
    # The cause is still there for whoever debugs it.
    assert err.detail["final_signal"] == signal


def test_every_engine_side_message_is_plain() -> None:
    for signal, template in errors._ENGINE_SIDE_MESSAGE.items():
        assert _plain(template) == [], f"{signal}: {template}"


@pytest.mark.parametrize(
    "err",
    [
        RateLimited(30),
        InsufficientCredits(0),
        ProxyUnavailable("pool_empty", "residential"),
        TargetError(404),
        JobNotFound("job_x"),
        Timeout(),
    ],
)
def test_the_common_errors_say_what_to_do(err: errors.EngineError) -> None:
    assert _plain(err.message) == [], err.message
    assert err.message.endswith("."), err.message


def test_a_planted_leak_is_caught() -> None:
    assert _plain("Our circuit breaker is open") == ["breaker", "circuit"]
