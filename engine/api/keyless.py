"""The keyless free trial: scrape, search and parse before signing up.

Modelled on what comparable products already do: Firecrawl's hosted MCP lists
only scrape, search and parse to a keyless client and caps each IP per day
by requests and by credits; Tavily offers search and extract keyless with the
same response shape as keyed, a key taking precedence, and natural-language
instructions at the limit; Exa's MCP allows 150 calls a day per IP; Jina
Reader reads pages keyless at 20 a minute per IP. None of them offers crawl,
map or batch without a key.

What a keyless call may do here, and why each line is a hard rule rather
than a preference:

- Plain rungs only: direct and impersonate. The service below is BUILT with
  those two fetchers and nothing else, the options pin `proxy: none` and
  `maxTier: impersonate`, and a caller's location, actions or screenshot
  (which need an exit or a browser) are refused at the door. A free caller can
  never spend proxy bandwidth or browser capacity, by construction.
- Free search rungs only (`search(..., free_only=True)`); never a bought SERP.
- A daily allowance per visitor, a daily circuit breaker across everyone, and
  one call at a time per visitor, all in Redis, keyed on a salted hash of the
  real client address (engine/api/client_ip.py). No raw address is stored.
- Only an ANSWER counts against the allowance. A call the site blocked, or
  that failed on our side, is handed back when it ends, the trial's form of
  "failed requests are never charged". So that nobody can loop blocked
  targets for free all day, every admitted call, answered or not, also
  counts against a larger per-visitor attempt ceiling and the global breaker.
- Metered like everything else: one usage event per call under the
  `keyless-trial` owner, 0 credits, so the operator sees trial traffic.

A caller that sends ANY Authorization header is not a trial caller: a key,
good or bad, takes the keyed path and its answers, as it did before.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

import structlog

from engine.api import onboarding
from engine.api.client_ip import hashed_visitor
from engine.core.errors import EngineError, ErrorCode
from engine.core.models import Cost, ProxyMode, ScrapeOptions, Tier
from engine.core.scrape_service import ScrapeService
from engine.settings import settings

logger = structlog.get_logger(__name__)

TRIAL_OWNER = "keyless-trial"
TRIAL_KEY_LABEL = "keyless-trial"
# What signing up gets, stated in every nudge. The site's free plan.
SIGNUP_CREDITS = 1_500
PLAIN_TIERS = frozenset({Tier.HTTP, Tier.IMPERSONATE})
# What a plain rung can produce. A screenshot or a summary needs a browser or
# a model; a JSON schema needs a model.
TRIAL_FORMATS = frozenset({"markdown", "html", "rawHtml", "links"})
MAX_SEARCH_RESULTS = 10
MAX_SEARCH_FETCHES = 3
# A lock outlives any keyless call (the fetch timeout, times the fetches a
# search may make), so a crashed call frees its visitor on its own.
BUSY_TTL_S = 300
_DEV_SALT = "snoopscan-keyless-dev-salt"
# Errors a browser rung might have got past. A robots refusal, an SSRF
# refusal or a 404 is not one of them.
_BROWSER_MIGHT_HELP = frozenset({ErrorCode.BLOCKED, ErrorCode.EXTRACTION_FAILED, ErrorCode.TIMEOUT})


def signup_line() -> str:
    return (
        f"Sign up free ({SIGNUP_CREDITS:,} credits a month, no card): "
        f"Read and follow {onboarding.urls()['onboardingUrl']}"
    )


def browser_tier_line() -> str:
    """Said whenever a keyless call stopped where a browser would have gone on."""
    return f"This page needs a browser. {signup_line()}"


def maybe_browser_tier_line() -> str:
    return f"If this looks incomplete, the page may need a browser. {signup_line()}"


def needs_browser(exc: EngineError) -> bool:
    return exc.code in _BROWSER_MIGHT_HELP


def seconds_to_reset(now: datetime | None = None) -> int:
    now = now or datetime.now(UTC)
    midnight = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return max(1, int((midnight - now).total_seconds()))


def _day(now: float | None = None) -> str:
    return time.strftime("%Y-%m-%d", time.gmtime(now if now is not None else time.time()))


def _salt() -> str:
    salt = settings.keyless_salt or settings.internal_token
    if not salt:
        logger.warning("keyless_salt_missing", remedy="set ENGINE_KEYLESS_SALT")
        return _DEV_SALT
    return salt


def visitor_for(ip: str) -> str:
    return hashed_visitor(ip, _salt())


# --------------------------------------------------------------------------
# The allowance
# --------------------------------------------------------------------------


class TrialRefused(Exception):
    """No call for this visitor right now. `reason` says which limit."""

    def __init__(self, reason: str, *, used: int = 0, limit: int = 0) -> None:
        super().__init__(reason)
        # visitor_daily | visitor_attempts | global_daily | busy | disabled | unavailable
        self.reason = reason
        self.used = used
        self.limit = limit

    def lead(self) -> str:
        """The first line of the refusal, before the setup steps."""
        if self.reason == "visitor_daily":
            return (
                f"This address has used all {self.limit} free SnoopScan calls for today "
                "(the free trial resets at midnight UTC)."
            )
        if self.reason == "visitor_attempts":
            return (
                f"This address has made {self.limit} free-trial calls today, answered or "
                "not, which is the most the trial allows (it resets at midnight UTC)."
            )
        if self.reason == "global_daily":
            return "The SnoopScan free trial has reached its limit for today."
        if self.reason == "busy":
            return (
                "The free trial runs one call at a time, and the previous call from this "
                "address is still running. Wait for it to finish, then call again."
            )
        if self.reason == "disabled":
            return "This server has no keyless free trial."
        return "The SnoopScan free trial is unavailable right now."


class TrialInputRefused(Exception):
    """A request the trial will not run as asked. Nothing was fetched."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


@dataclass
class Grant:
    """One keyless call, admitted. Release it when the call ends.

    The call is held against the day's answers while it runs and kept there
    only if `answered()` is called: a block, an error or an exception hands
    it back on release. `used` and `remaining` read accordingly, so a footer
    written on a failure already shows the call as not counted.
    """

    visitor: str
    endpoint: str
    # Answers today BEFORE this call.
    before: int
    limit: int
    day: str
    allowance: Allowance
    _answered: bool = field(default=False, repr=False)
    _released: bool = field(default=False, repr=False)
    _refunded: bool = field(default=False, repr=False)

    @property
    def used(self) -> int:
        """Answers today, this call included only once it has answered."""
        return self.before + (1 if self._answered and not self._refunded else 0)

    @property
    def remaining(self) -> int:
        return max(0, self.limit - self.used)

    def answered(self) -> None:
        """This call produced an answer, so it counts against the day."""
        self._answered = True

    def footer(self) -> str:
        return (
            f"Free trial: {self.remaining} of {self.limit} free calls left today "
            f"(resets at midnight UTC). {signup_line()}"
        )

    def summary(self) -> dict[str, Any]:
        """The same facts for a REST response body."""
        return {
            "keyless": True,
            "remaining": self.remaining,
            "limit": self.limit,
            "resetsInSeconds": seconds_to_reset(),
            "signupUrl": onboarding.urls()["onboardingUrl"],
            "message": self.footer(),
        }

    async def release(self) -> None:
        """End the call: free the visitor's lock, and hand back a call that never answered."""
        if not self._released:
            self._released = True
            await self.allowance.release(self, unanswered=not self._answered and not self._refunded)

    async def refund(self) -> None:
        """Hand the call back entirely: it was refused before any work was done.

        Unlike an unanswered call, a refunded one is not an attempt either."""
        if not self._refunded:
            self._refunded = True
            await self.allowance.refund(self)


class Allowance:
    """Per-visitor daily answers and attempts, a global daily breaker and a
    per-visitor lock.

    Redis, so every API worker shares one count. Fails CLOSED: with Redis
    down a keyless caller gets the setup steps, and keyed traffic, which
    never comes here, is untouched.
    """

    def __init__(self, redis: Any = None) -> None:
        self._redis = redis

    async def _client(self) -> Any:
        if self._redis is None:
            from engine.core.politeness import get_redis

            return await get_redis()
        return self._redis

    @staticmethod
    def _keys(visitor: str, day: str) -> tuple[str, str, str, str]:
        """(answers, global, lock, attempts)."""
        return (
            f"keyless:v:{day}:{visitor}",
            f"keyless:g:{day}",
            f"keyless:busy:{visitor}",
            f"keyless:a:{day}:{visitor}",
        )

    async def reserve(self, visitor: str, endpoint: str) -> Grant:
        if not settings.keyless_enabled:
            raise TrialRefused("disabled")
        limit = settings.keyless_daily_per_visitor
        ceiling = settings.keyless_daily_attempts_per_visitor
        cap = settings.keyless_daily_global
        day = _day()
        vkey, gkey, busy, akey = self._keys(visitor, day)
        try:
            client = await self._client()
            running = int(await client.incr(busy))
            await client.expire(busy, BUSY_TTL_S)
            if running > settings.keyless_concurrency:
                await client.decr(busy)
                raise TrialRefused("busy", limit=limit)
            try:
                # Held against the day's answers now, so two calls can never
                # both take the last one; handed back on release if unanswered.
                used = int(await client.incr(vkey))
                if used == 1:
                    await client.expire(vkey, 2 * 86_400)
                if used > limit:
                    await client.decr(vkey)
                    raise TrialRefused("visitor_daily", used=limit, limit=limit)
                attempts = int(await client.incr(akey))
                if attempts == 1:
                    await client.expire(akey, 2 * 86_400)
                if attempts > ceiling:
                    await client.decr(akey)
                    await client.decr(vkey)
                    raise TrialRefused("visitor_attempts", used=ceiling, limit=ceiling)
                total = int(await client.incr(gkey))
                if total == 1:
                    await client.expire(gkey, 2 * 86_400)
                if total > cap:
                    await client.decr(gkey)
                    await client.decr(akey)
                    await client.decr(vkey)
                    logger.warning("keyless_global_cap_reached", cap=cap)
                    raise TrialRefused("global_daily", limit=cap)
            except BaseException:
                await client.decr(busy)
                raise
        except TrialRefused:
            raise
        except Exception as exc:  # noqa: BLE001 - no count, no free call
            logger.warning("keyless_allowance_unavailable", error=str(exc)[:200])
            raise TrialRefused("unavailable") from exc
        logger.info(
            "keyless_call_admitted", endpoint=endpoint, visitor=visitor[:12], attempts=attempts
        )
        return Grant(visitor=visitor, endpoint=endpoint, before=used - 1, limit=limit, day=day,
                     allowance=self)  # fmt: skip

    async def release(self, grant: Grant, *, unanswered: bool = False) -> None:
        vkey, _, busy, _ = self._keys(grant.visitor, grant.day)
        try:
            client = await self._client()
            if unanswered:
                # Blocked or failed: not an answer, so not counted. It stays an
                # attempt, which is what stops a loop over blocked targets.
                await client.decr(vkey)
            if int(await client.decr(busy)) < 0:
                await client.set(busy, 0, ex=BUSY_TTL_S)
        except Exception as exc:  # noqa: BLE001 - the TTL frees the lock anyway
            logger.warning("keyless_release_failed", error=str(exc)[:200])

    async def refund(self, grant: Grant) -> None:
        vkey, gkey, _, akey = self._keys(grant.visitor, grant.day)
        try:
            client = await self._client()
            await client.decr(vkey)
            await client.decr(akey)
            await client.decr(gkey)
        except Exception as exc:  # noqa: BLE001
            logger.warning("keyless_refund_failed", error=str(exc)[:200])

    async def used_today(self, visitor: str) -> int:
        """Answers this visitor has had today."""
        vkey, _, _, _ = self._keys(visitor, _day())
        client = await self._client()
        return int(await client.get(vkey) or 0)

    async def attempts_today(self, visitor: str) -> int:
        """Calls admitted for this visitor today, answered or not."""
        _, _, _, akey = self._keys(visitor, _day())
        client = await self._client()
        return int(await client.get(akey) or 0)


allowance = Allowance()


# --------------------------------------------------------------------------
# The work
# --------------------------------------------------------------------------

_service: ScrapeService | None = None


def get_service() -> ScrapeService:
    """A scrape service that has only the plain rungs to climb.

    Built with the direct and impersonate fetchers and nothing else, so no
    option, domain profile or learned floor can reach a browser: the ladder
    falls back to the best rung it has.
    """
    global _service
    if _service is None:
        from engine.core.fetch.tier0_http import HttpFetcher
        from engine.core.fetch.tier1_impersonate import ImpersonateFetcher

        _service = ScrapeService({Tier.HTTP: HttpFetcher(), Tier.IMPERSONATE: ImpersonateFetcher()})
    return _service


def plain_options(options: ScrapeOptions) -> ScrapeOptions:
    """The caller's options, pinned to what a plain rung can do.

    Refuses what cannot be honoured without an exit or a browser, rather than
    quietly returning something else under the same label.
    """
    unsupported = sorted(set(options.format_names) - TRIAL_FORMATS)
    if unsupported:
        raise TrialInputRefused(
            f"On the free trial scrape returns markdown, html, rawHtml or links; "
            f"{', '.join(unsupported)} needs a key. {signup_line()}"
        )
    if options.actions:
        raise TrialInputRefused(f"Page actions need our browser tier. {signup_line()}")
    if options.location is not None:
        raise TrialInputRefused(
            f"Fetching from a chosen country needs a key (it uses a paid exit). {signup_line()}"
        )
    if options.proxy not in (ProxyMode.AUTO, ProxyMode.NONE):
        raise TrialInputRefused(f"A proxy needs a key. {signup_line()}")
    if options.tier not in ("auto", Tier.HTTP, Tier.IMPERSONATE):
        raise TrialInputRefused(f"The {options.tier} tier needs a key. {signup_line()}")
    return options.model_copy(
        update={
            "proxy": ProxyMode.NONE,
            "maxTier": Tier.IMPERSONATE,
            "timeout": min(options.timeout, settings.keyless_timeout_ms),
            "waitFor": 0,
            "captchaHandling": "off",
            "captchaEvidence": False,
        }
    )


async def scrape(url: str, options: ScrapeOptions) -> Any:
    """One page on the plain rungs. Raises EngineError like the keyed path."""
    return await get_service().scrape(
        url, plain_options(options), plan_concurrency=1, owner_ref=TRIAL_OWNER
    )


def outcome_looks_partial(outcome: Any) -> bool:
    """A thin or doubtful page, which a browser might have read in full.

    A parsed document is never one: its text is all there is."""
    if outcome.data.cost.pdf_pages:
        return False
    meta = outcome.data.metadata
    return bool(meta.extractionConfidence < 0.5 or (meta.wordCount or 0) < 50)


# --------------------------------------------------------------------------
# Metering
# --------------------------------------------------------------------------

_trial_key_id: str | None = None


async def trial_key_id() -> str:
    """The key trial usage is recorded against, made on first use.

    Created inactive with a random secret nobody is told, so it can never
    authenticate; it exists because usage rows hang off a key.
    """
    global _trial_key_id
    if _trial_key_id is not None:
        return _trial_key_id
    from engine.storage import db
    from engine.storage import repositories as repo
    from engine.storage.ids import new_id

    row = await db.fetchrow(
        "SELECT id FROM api_keys WHERE label = $1 AND owner_ref = $2", TRIAL_KEY_LABEL, TRIAL_OWNER
    )
    if row is not None:
        _trial_key_id = str(row["id"])
        return _trial_key_id
    import secrets

    key_id = await repo.create_api_key(
        f"sk_trial_{new_id('k')}_{secrets.token_urlsafe(24)}",
        TRIAL_KEY_LABEL,
        owner_ref=TRIAL_OWNER,
        scopes=[],
        rate_limit_rpm=1,
    )
    await db.execute("UPDATE api_keys SET active = false WHERE id = $1", key_id)
    _trial_key_id = key_id
    return key_id


async def record(grant: Grant, *, endpoint: str, url: str | None, cost: Cost) -> None:
    """One usage event at 0 credits. Best effort: the free answer still goes out."""
    from engine.storage import repositories as repo

    cost.credits = 0
    try:
        await repo.record_usage(
            await trial_key_id(),
            owner_ref=TRIAL_OWNER,
            endpoint=endpoint,
            host=urlsplit(url).hostname if url else None,
            url=url,
            tier=cost.tier,
            proxy_bytes=cost.proxy_bytes,
            cached=cost.cached,
            cache_own=cost.cache_own,
            pdf_pages=cost.pdf_pages,
            credits=0,
            work={"keyless": True, "visitor": grant.visitor[:12]},
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("keyless_usage_not_recorded", endpoint=endpoint, error=str(exc)[:200])


def reset_for_tests() -> None:
    global _service, _trial_key_id
    _service = None
    _trial_key_id = None
