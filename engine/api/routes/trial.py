"""The keyless free trial on REST: /v1/scrape, /v1/search and /v1/parse with no key.

A request to one of those three paths with NO Authorization header is routed
here by `TrialRouter` (below); one with any Authorization header, good or bad,
goes to the keyed route exactly as before. Keeping the trial in routes of its
own leaves the keyed routes, their key dependency and their billing untouched:
nothing on the paid path learns a second kind of caller.

The rules are engine/api/keyless.py's: plain rungs, free search rungs, the
daily allowance and breaker, one call at a time, 0-credit usage events. A call
counts against the allowance only once `grant.answered()` says it produced an
answer; a block or a failure is handed back when the request ends.
Responses are the keyed routes' shape plus a `trial` object that says how
many free calls are left and how to get a key.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator, Iterator
from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, Header, Request, UploadFile
from starlette.types import ASGIApp, Receive, Scope, Send

from engine.api import keyless, onboarding
from engine.api.client_ip import client_ip
from engine.api.js_gate import guard_js_execution
from engine.core import search as serp
from engine.core.errors import (
    EngineError,
    ErrorCode,
    InvalidRequest,
    SearchUnavailableError,
    Unauthorized,
)
from engine.core.models import Cost, ScrapeOptions, ScrapeRequest, SearchRequest
from engine.core.parse import UnsupportedDocument, parse_bytes
from engine.core.search import SearchUnavailable
from engine.settings import settings

router = APIRouter(tags=["trial"], include_in_schema=False)

PREFIX = "/trial"
TRIAL_PATHS = frozenset({"/v1/scrape", "/v1/search", "/v1/parse"})


class TrialRouter:
    """Send a keyless POST to one of the trial paths to its trial route.

    Only the path changes. A request carrying an Authorization header, any
    other method or path, or arriving while the trial is switched off, passes
    through untouched and meets the keyed route's own 401.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope["type"] == "http"
            and scope.get("method") == "POST"
            and scope.get("path") in TRIAL_PATHS
            and settings.keyless_enabled
            and not any(name.lower() == b"authorization" for name, _ in scope.get("headers", []))
        ):
            path = PREFIX + scope["path"]
            scope = {**scope, "path": path, "raw_path": path.encode()}
        await self.app(scope, receive, send)


def _refusal(refused: keyless.TrialRefused) -> EngineError:
    if refused.reason in ("disabled", "unavailable"):
        return Unauthorized(
            f"{refused.lead()} {onboarding.missing_key_message()}", onboarding.detail()
        )
    retry_after = 5 if refused.reason == "busy" else keyless.seconds_to_reset()
    return EngineError(
        ErrorCode.RATE_LIMITED,
        f"{refused.lead()} {onboarding.missing_key_message()}",
        {**onboarding.detail(), "retry_after": retry_after, "trial": {"reason": refused.reason}},
    )


class _TrialLimits:
    """The X-RateLimit figures, read when the response headers are written.

    By then the call has answered or not, so a blocked page reports the
    allowance it did not spend."""

    def __init__(self, grant: keyless.Grant, reset: int) -> None:
        self.grant = grant
        self.reset = reset

    def __iter__(self) -> Iterator[int]:
        return iter((self.grant.limit, self.grant.remaining, self.reset))


async def trial_grant(
    request: Request, authorization: Annotated[str | None, Header()] = None
) -> AsyncIterator[keyless.Grant]:
    """One admitted trial call for this visitor, released when the request ends."""
    if authorization:
        raise InvalidRequest("A request with a key goes to the /v1 path, not the trial path.")
    if not settings.keyless_enabled:
        raise Unauthorized(onboarding.missing_key_message(), onboarding.detail())
    endpoint = request.url.path.rsplit("/", 1)[-1]
    try:
        grant = await keyless.allowance.reserve(keyless.visitor_for(client_ip(request)), endpoint)
    except keyless.TrialRefused as refused:
        raise _refusal(refused) from refused
    request.state.rate_limit = _TrialLimits(grant, int(time.time()) + keyless.seconds_to_reset())
    try:
        yield grant
    finally:
        await grant.release()


GrantDep = Annotated[keyless.Grant, Depends(trial_grant)]


async def _page(grant: keyless.Grant, url: str, options: ScrapeOptions, endpoint: str) -> Any:
    """A plain-rung fetch, with the browser-tier line on a block it could not pass."""
    try:
        outcome = await keyless.scrape(url, options)
    except keyless.TrialInputRefused as exc:
        await grant.refund()
        raise InvalidRequest(exc.message, {"trial": grant.summary()}) from exc
    except EngineError as exc:
        if keyless.needs_browser(exc):
            exc.message = f"{exc.message}. {keyless.browser_tier_line()}"
            exc.detail = {**exc.detail, "needs": "browser"}
        exc.detail = {**exc.detail, "trial": grant.summary()}
        raise
    grant.answered()
    await keyless.record(grant, endpoint=endpoint, url=url, cost=outcome.data.cost)
    return outcome


def _trial_body(grant: keyless.Grant, note: str | None = None) -> dict[str, Any]:
    body = grant.summary()
    if note:
        body["note"] = note
    return body


@router.post(PREFIX + "/v1/scrape")
async def trial_scrape(body: ScrapeRequest, grant: GrantDep) -> dict[str, Any]:
    guard_js_execution(body, False)
    outcome = await _page(grant, body.url, body, "scrape")
    note = keyless.maybe_browser_tier_line() if keyless.outcome_looks_partial(outcome) else None
    return {
        "success": True,
        "data": outcome.data.model_dump(by_alias=True, exclude_none=False),
        "trial": _trial_body(grant, note),
    }


@router.post(PREFIX + "/v1/search")
async def trial_search(body: SearchRequest, grant: GrantDep) -> dict[str, Any]:
    guard_js_execution(body, False)
    query = serp.SearchQuery(
        query=body.query,
        limit=min(body.limit, keyless.MAX_SEARCH_RESULTS),
        country=body.location.country if body.location else None,
        place=body.place,
        language=body.language,
        device=body.device,
        freshness=body.freshness,
        safe_search=body.safeSearch,
        page=body.page,
        auto_correct=body.autoCorrect,
    )
    try:
        answer = await serp.search(query, free_only=True)
    except SearchUnavailable as exc:
        raise SearchUnavailableError(str(exc)) from exc
    grant.answered()
    await keyless.record(grant, endpoint="search", url=None, cost=Cost(extras={"search": 1}))

    payload: list[dict[str, Any]] = [item.to_payload() for item in answer.results]
    note = None
    if body.scrapeOptions is not None:
        for i, entry in enumerate(payload):
            if i >= keyless.MAX_SEARCH_FETCHES:
                note = (
                    f"On the free trial, page content is fetched for the first "
                    f"{keyless.MAX_SEARCH_FETCHES} results."
                )
                break
            try:
                outcome = await _page(grant, entry["url"], body.scrapeOptions, "search")
            except EngineError as exc:
                entry["error"] = exc.message
                continue
            entry["markdown"] = outcome.data.markdown
            entry["metadata"] = outcome.data.metadata.model_dump()
    return {
        "success": True,
        "data": {
            "results": payload,
            "provider": answer.provider,
            "relatedSearches": answer.related,
        },
        "trial": _trial_body(grant, note),
    }


@router.post(PREFIX + "/v1/parse")
async def trial_parse(grant: GrantDep, file: Annotated[UploadFile, File()]) -> dict[str, Any]:
    limit = min(settings.keyless_parse_max_mb, settings.parse_max_mb) * 1024 * 1024
    data = await file.read(limit + 1)
    if len(data) > limit:
        await grant.refund()
        raise InvalidRequest(
            f"On the free trial a file may be up to {limit // (1024 * 1024)} MB. "
            f"{keyless.signup_line()}"
        )
    if not data:
        await grant.refund()
        raise InvalidRequest("The file is empty.")
    try:
        parsed = await asyncio.to_thread(
            parse_bytes,
            file.filename or "",
            file.content_type or "",
            data,
            max_pages=settings.parse_max_pages,
        )
    except UnsupportedDocument as exc:
        raise InvalidRequest(str(exc)) from exc

    grant.answered()
    await keyless.record(grant, endpoint="parse", url=None, cost=Cost(pdf_pages=parsed.pages))
    return {
        "success": True,
        "data": {
            "markdown": parsed.markdown,
            "pages": parsed.pages,
            "kind": parsed.kind,
            "filename": file.filename,
            "cost": {"pdf_pages": parsed.pages, "credits": 0},
        },
        "trial": _trial_body(grant),
    }
