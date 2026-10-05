"""The keyless free trial (engine/api/keyless.py).

What it must guarantee, each pinned here:
- the allowance counts per visitor and starts again each UTC day;
- only an answer counts: a blocked or failed call is handed back, and a
  separate attempt ceiling stops a visitor looping failures all day;
- a keyless MCP client is shown only the trial's tools;
- a forged X-Forwarded-For or CF-Connecting-IP cannot reset it;
- only the plain rungs run, with no proxy and no browser, whatever is asked;
- search walks the free rungs only;
- the global breaker stops everyone once the day's cap is reached;
- every answer carries the footer, and a block says the browser tier would help;
- /mcp-oauth is still sign-in only, and a keyed call never touches the trial.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx2
import pytest
from mcp.client import Client
from mcp.client.streamable_http import streamable_http_client
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from engine.api import billing, deps, keyless
from engine.api.app import app
from engine.api.client_ip import client_ip, hashed_visitor, visitor_key
from engine.core import search as serp
from engine.core.fetch.base import FetchRequest, FetchResult
from engine.core.models import Cost, ProxyMode, ScrapeOptions, Tier
from engine.core.scrape_service import ScrapeService
from engine.mcp import http as mcp_http
from engine.settings import settings
from engine.storage.repositories import ApiKey

ARTICLE = (
    "<html><head><title>Kettle guide</title></head><body><article><h1>Kettle guide</h1>"
    + "<p>Steel kettles last longer than plastic ones, and they descale more easily. "
    "A good kettle boils a litre in about three minutes and switches itself off. "
    "Look for a lid that opens wide, a filter you can take out, and a handle that "
    "stays cool. This paragraph goes on so the word count is honest.</p>"
    * 3
    + "</article></body></html>"
)
CHALLENGE = (
    "<html><head><title>Just a moment...</title></head><body>"
    "<div id='challenge-form'>Checking your browser before accessing the site.</div>"
    "<script src='/cdn-cgi/challenge-platform/h/b/orchestrate/jsch/v1'></script>"
    "</body></html>"
)
SIGNUP = "https://snoopscan.com/agent-onboarding/SKILL.md"


# --------------------------------------------------------------------------
# Fakes
# --------------------------------------------------------------------------


class FakeRedis:
    """The handful of commands the allowance uses, in memory."""

    def __init__(self) -> None:
        self.data: dict[str, int] = {}

    async def incr(self, key: str) -> int:
        self.data[key] = self.data.get(key, 0) + 1
        return self.data[key]

    async def decr(self, key: str) -> int:
        self.data[key] = self.data.get(key, 0) - 1
        return self.data[key]

    async def expire(self, key: str, seconds: int) -> bool:
        return True

    async def get(self, key: str) -> int | None:
        return self.data.get(key)

    async def set(self, key: str, value: int, ex: int | None = None) -> bool:
        self.data[key] = int(value)
        return True


class RecordingFetcher:
    """A plain rung that records every request it is handed."""

    def __init__(self, name: str, html: str, seen: list[FetchRequest]) -> None:
        self.name = name
        self.html = html
        self.seen = seen

    async def fetch(self, req: FetchRequest) -> FetchResult:
        self.seen.append(req)
        body = self.html.encode()
        return FetchResult(
            url=req.url,
            status_code=200,
            headers={},
            body=body,
            content_type="text/html; charset=utf-8",
            tier=self.name,
            latency_ms=5,
            bytes_transferred=len(body),
        )

    async def healthcheck(self) -> bool:
        return True


class BrowserSpy(RecordingFetcher):
    """A browser rung that notes every time it is reached.

    It records rather than raising: the ladder turns a rung's exception into
    a failed attempt, so an assert in here would be swallowed."""

    def __init__(self, seen: list[FetchRequest]) -> None:
        super().__init__("browser", CHALLENGE, seen)


def _key() -> ApiKey:
    return ApiKey(
        id="key_paid",
        label="customer",
        scopes=["scrape", "crawl", "map", "search"],
        rate_limit_rpm=1000,
        allow_js_exec=False,
        webhook_secret=None,
        active=True,
        owner_ref="own_1",
        credits_remaining=100,
    )


@pytest.fixture
def trial(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """A fresh allowance, a plain-rung service over stub fetchers, recorded usage."""
    monkeypatch.setattr(settings, "ssrf_guard_enabled", False)
    monkeypatch.setattr(settings, "keyless_enabled", True)
    monkeypatch.setattr(settings, "keyless_daily_per_visitor", 3)
    monkeypatch.setattr(settings, "keyless_daily_attempts_per_visitor", 9)
    monkeypatch.setattr(settings, "keyless_daily_global", 100)
    monkeypatch.setattr(settings, "keyless_salt", "test-salt")
    monkeypatch.setattr(settings, "account_url", "https://snoopscan.com")
    redis = FakeRedis()
    monkeypatch.setattr(keyless, "allowance", keyless.Allowance(redis))

    state: dict[str, Any] = {
        "redis": redis,
        "seen": [],
        "usage": [],
        "charges": [],
        "html": ARTICLE,
    }

    def service() -> ScrapeService:
        return ScrapeService(
            {
                Tier.HTTP: RecordingFetcher("http", state["html"], state["seen"]),
                Tier.IMPERSONATE: RecordingFetcher("impersonate", state["html"], state["seen"]),
            },
            persist=False,
        )

    monkeypatch.setattr(keyless, "get_service", service)

    async def record(grant: keyless.Grant, *, endpoint: str, url: str | None, cost: Cost) -> None:
        state["usage"].append({"endpoint": endpoint, "url": url, "visitor": grant.visitor})

    monkeypatch.setattr(keyless, "record", record)

    async def fake_charge(key: ApiKey, **kw: Any) -> int:
        state["charges"].append({"key": key.id, **kw})
        return 0

    monkeypatch.setattr(billing, "charge", fake_charge)
    return state


def _rest(client_addr: str = "198.51.100.7", wrap: Any = None) -> httpx2.AsyncClient:
    target = wrap(app) if wrap else app
    return httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=target, client=(client_addr, 5555)),
        base_url="http://engine.test",
    )


@asynccontextmanager
async def mcp_client(
    token: str | None = None, path: str = "/mcp", addr: str = "198.51.100.7"
) -> AsyncIterator[Client]:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    async with mcp_http.lifespan():
        http = httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app, client=(addr, 5555)),
            base_url="http://engine.test",
            headers=headers,
        )
        async with Client(
            streamable_http_client(f"http://engine.test{path}", http_client=http)
        ) as client:
            yield client


# --------------------------------------------------------------------------
# Who the visitor is
# --------------------------------------------------------------------------


class _Req:
    def __init__(self, peer: str, headers: dict[str, str] | None = None) -> None:
        self.client = type("C", (), {"host": peer})()
        self.headers = {k.lower(): v for k, v in (headers or {}).items()}


def test_forwarded_headers_from_a_direct_caller_are_ignored() -> None:
    forged = {"X-Forwarded-For": "1.2.3.4", "X-Real-IP": "5.6.7.8", "CF-Connecting-IP": "9.9.9.9"}
    assert client_ip(_Req("203.0.113.9", forged)) == "203.0.113.9"


def test_the_cdn_header_is_believed_only_from_the_cdn() -> None:
    assert client_ip(_Req("104.16.1.1", {"CF-Connecting-IP": "203.0.113.50"})) == "203.0.113.50"
    assert client_ip(_Req("2606:4700::1", {"CF-Connecting-IP": "203.0.113.51"})) == "203.0.113.51"
    # From the CDN but unparseable: keyed on the edge, never on the junk.
    assert client_ip(_Req("104.16.1.1", {"CF-Connecting-IP": "not-an-ip"})) == "104.16.1.1"


def test_ipv6_is_one_visitor_per_64_and_the_hash_hides_the_address() -> None:
    a = visitor_key("2001:db8:1:2::1")
    b = visitor_key("2001:db8:1:2:ffff::9")
    c = visitor_key("2001:db8:1:3::1")
    assert a == b != c
    assert visitor_key("::ffff:203.0.113.9") == "203.0.113.9"
    digest = hashed_visitor("203.0.113.9", "salt")
    assert "203.0.113.9" not in digest and len(digest) == 32
    assert digest != hashed_visitor("203.0.113.9", "another-salt")


# --------------------------------------------------------------------------
# The allowance
# --------------------------------------------------------------------------


@pytest.mark.anyio
async def test_the_allowance_counts_per_visitor_and_resets_each_day(
    trial: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    allowance = keyless.allowance
    for n in (1, 2, 3):
        grant = await allowance.reserve("visitor-a", "scrape")
        grant.answered()
        assert grant.used == n and grant.remaining == 3 - n
        await grant.release()
    with pytest.raises(keyless.TrialRefused) as refused:
        await allowance.reserve("visitor-a", "scrape")
    assert refused.value.reason == "visitor_daily"

    # Another visitor has their own count.
    other = await allowance.reserve("visitor-b", "scrape")
    other.answered()
    assert other.used == 1
    await other.release()

    # A new UTC day starts again.
    monkeypatch.setattr(keyless, "_day", lambda now=None: "2099-01-02")
    fresh = await allowance.reserve("visitor-a", "scrape")
    fresh.answered()
    assert fresh.used == 1
    await fresh.release()


@pytest.mark.anyio
async def test_a_call_that_never_answered_is_handed_back(trial: dict[str, Any]) -> None:
    """A block or a failure is not an answer: it spends an attempt, not the day."""
    allowance = keyless.allowance
    for _ in range(5):
        grant = await allowance.reserve("visitor-a", "scrape")
        # The footer written on a failure already shows the call as not counted.
        assert grant.used == 0 and grant.remaining == 3
        await grant.release()
    assert await allowance.used_today("visitor-a") == 0
    assert await allowance.attempts_today("visitor-a") == 5
    # All three answers are still there.
    for n in (1, 2, 3):
        grant = await allowance.reserve("visitor-a", "scrape")
        grant.answered()
        await grant.release()
        assert await allowance.used_today("visitor-a") == n
    with pytest.raises(keyless.TrialRefused) as refused:
        await allowance.reserve("visitor-a", "scrape")
    assert refused.value.reason == "visitor_daily"


@pytest.mark.anyio
async def test_the_attempt_ceiling_stops_a_loop_of_failures(
    trial: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "keyless_daily_attempts_per_visitor", 4)
    allowance = keyless.allowance
    for _ in range(4):
        await (await allowance.reserve("visitor-a", "scrape")).release()
    with pytest.raises(keyless.TrialRefused) as refused:
        await allowance.reserve("visitor-a", "scrape")
    assert refused.value.reason == "visitor_attempts"
    assert "made 4 free-trial calls today, answered or not" in refused.value.lead()
    # The refusal spent nothing: no answer, no attempt, no global count.
    assert await allowance.used_today("visitor-a") == 0
    assert await allowance.attempts_today("visitor-a") == 4
    assert trial["redis"].data[f"keyless:g:{keyless._day()}"] == 4
    # Another visitor is unaffected.
    await (await allowance.reserve("visitor-b", "scrape")).release()


@pytest.mark.anyio
async def test_a_refund_is_not_even_an_attempt(trial: dict[str, Any]) -> None:
    grant = await keyless.allowance.reserve("visitor-a", "scrape")
    await grant.refund()
    await grant.release()
    assert await keyless.allowance.used_today("visitor-a") == 0
    assert await keyless.allowance.attempts_today("visitor-a") == 0
    assert trial["redis"].data[f"keyless:g:{keyless._day()}"] == 0


@pytest.mark.anyio
async def test_one_call_at_a_time_per_visitor(trial: dict[str, Any]) -> None:
    first = await keyless.allowance.reserve("visitor-a", "scrape")
    with pytest.raises(keyless.TrialRefused) as refused:
        await keyless.allowance.reserve("visitor-a", "search")
    assert refused.value.reason == "busy"
    # A refused call is not counted against the day.
    first.answered()
    assert first.used == 1
    await first.release()
    second = await keyless.allowance.reserve("visitor-a", "search")
    second.answered()
    assert second.used == 2
    await second.release()


@pytest.mark.anyio
async def test_the_global_breaker_stops_everyone(
    trial: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "keyless_daily_global", 2)
    for visitor in ("v1", "v2"):
        await (await keyless.allowance.reserve(visitor, "scrape")).release()
    with pytest.raises(keyless.TrialRefused) as refused:
        await keyless.allowance.reserve("v3", "scrape")
    assert refused.value.reason == "global_daily"
    # v3's own allowance was not spent by the refusal.
    assert await keyless.allowance.used_today("v3") == 0


@pytest.mark.anyio
async def test_no_redis_means_no_free_call(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "keyless_enabled", True)

    class Down:
        async def incr(self, key: str) -> int:
            raise ConnectionError("redis is down")

    with pytest.raises(keyless.TrialRefused) as refused:
        await keyless.Allowance(Down()).reserve("v", "scrape")
    assert refused.value.reason == "unavailable"


# --------------------------------------------------------------------------
# REST
# --------------------------------------------------------------------------


@pytest.mark.anyio
async def test_rest_scrape_without_a_key_runs_on_the_trial(trial: dict[str, Any]) -> None:
    async with _rest() as http:
        r = await http.post("/v1/scrape", json={"url": "https://shop.test/kettles"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert "Kettle guide" in body["data"]["markdown"]
    assert body["trial"]["remaining"] == 2 and body["trial"]["limit"] == 3
    assert body["trial"]["message"] == (
        "Free trial: 2 of 3 free calls left today (resets at midnight UTC). Sign up free "
        f"(1,500 credits a month, no card): Read and follow {SIGNUP}"
    )
    assert r.headers["X-RateLimit-Remaining"] == "2"
    assert trial["usage"] == [
        {
            "endpoint": "scrape",
            "url": "https://shop.test/kettles",
            "visitor": trial["usage"][0]["visitor"],
        }
    ]
    assert trial["charges"] == []
    # The visitor is stored hashed: the address appears nowhere in the counters.
    assert not any("198.51.100.7" in k for k in trial["redis"].data)


@pytest.mark.anyio
async def test_rest_allowance_runs_out_with_the_setup_steps(trial: dict[str, Any]) -> None:
    async with _rest() as http:
        for _ in range(3):
            assert (
                await http.post("/v1/scrape", json={"url": "https://a.test/"})
            ).status_code == 200
        r = await http.post("/v1/scrape", json={"url": "https://a.test/"})
    assert r.status_code == 429
    err = r.json()["error"]
    assert err["code"] == "RATE_LIMITED"
    assert "used all 3 free SnoopScan calls for today" in err["message"]
    assert "snoopscan login" in err["message"]
    assert int(r.headers["Retry-After"]) > 0


@pytest.mark.anyio
async def test_a_forged_forwarded_header_does_not_reset_the_allowance(
    trial: dict[str, Any],
) -> None:
    """Rotating X-Forwarded-For (and the CDN header) per request is still one visitor."""
    async with _rest() as http:
        codes = [
            (
                await http.post(
                    "/v1/scrape",
                    json={"url": "https://a.test/"},
                    headers={"X-Forwarded-For": f"10.0.0.{i}", "CF-Connecting-IP": f"10.1.0.{i}"},
                )
            ).status_code
            for i in range(5)
        ]
    assert codes == [200, 200, 200, 429, 429]


@pytest.mark.anyio
async def test_behind_the_loopback_proxy_the_real_client_is_counted(
    trial: dict[str, Any],
) -> None:
    """The deployed shape: a reverse proxy on loopback appends the address it
    saw to X-Forwarded-For, and uvicorn trusts only loopback. A client-written
    prefix is never chosen; two real clients get two allowances."""

    def behind_proxy(inner: Any) -> Any:
        return ProxyHeadersMiddleware(inner, trusted_hosts="127.0.0.1")

    async with _rest("127.0.0.1", wrap=behind_proxy) as http:
        codes = []
        for i in range(4):
            r = await http.post(
                "/v1/scrape",
                json={"url": "https://a.test/"},
                headers={"X-Forwarded-For": f"10.9.9.{i}, 203.0.113.9"},
            )
            codes.append(r.status_code)
        assert codes == [200, 200, 200, 429]
        other = await http.post(
            "/v1/scrape",
            json={"url": "https://a.test/"},
            headers={"X-Forwarded-For": "203.0.113.10"},
        )
        assert other.status_code == 200


@pytest.mark.anyio
async def test_rest_refuses_what_needs_a_browser_or_an_exit_and_hands_the_call_back(
    trial: dict[str, Any],
) -> None:
    async with _rest() as http:
        for body in (
            {"url": "https://a.test/", "formats": ["screenshot"]},
            {"url": "https://a.test/", "location": {"country": "us"}},
            {"url": "https://a.test/", "proxy": "residential"},
        ):
            r = await http.post("/v1/scrape", json=body)
            assert r.status_code == 400, (body, r.text)
            assert "Sign up free" in r.json()["error"]["message"]
    assert trial["seen"] == []  # nothing was fetched
    assert (
        await keyless.allowance.used_today(keyless.visitor_for("198.51.100.7")) == 0
    )  # and nothing was counted


@pytest.mark.anyio
async def test_a_block_says_the_browser_tier_would_help(trial: dict[str, Any]) -> None:
    # Challenge detection is withheld from the open core; there this page reads as content.
    pytest.importorskip("engine.knowledge.waf_tiers")
    trial["html"] = CHALLENGE
    async with _rest() as http:
        r = await http.post("/v1/scrape", json={"url": "https://guarded.test/"})
    assert r.status_code >= 400
    err = r.json()["error"]
    assert (
        "This page needs a browser. Sign up free (1,500 credits a month, no card): "
        f"Read and follow {SIGNUP}" in err["message"]
    )
    assert err["detail"]["needs"] == "browser"
    # A blocked page is not an answer: it did not count.
    assert err["detail"]["trial"]["remaining"] == 3
    assert r.headers["X-RateLimit-Remaining"] == "3"
    assert await keyless.allowance.used_today(keyless.visitor_for("198.51.100.7")) == 0


@pytest.mark.anyio
async def test_rest_a_failure_on_our_side_does_not_count(
    trial: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Search down is the service's failure, not an answer: every attempt is handed back.
    Negative control: the same calls answered do run out at the limit."""

    async def down(q: serp.SearchQuery, *, free_only: bool = False) -> serp.SearchResponse:
        raise serp.SearchUnavailable("every free rung is down")

    monkeypatch.setattr(serp, "search", down)
    async with _rest() as http:
        codes = [(await http.post("/v1/search", json={"query": "kettles"})).status_code
                 for _ in range(5)]  # fmt: skip
        assert all(c >= 500 for c in codes), codes
        visitor = keyless.visitor_for("198.51.100.7")
        assert await keyless.allowance.used_today(visitor) == 0
        assert await keyless.allowance.attempts_today(visitor) == 5

        async def up(q: serp.SearchQuery, *, free_only: bool = False) -> serp.SearchResponse:
            return serp.SearchResponse(
                results=[serp.SearchResult(url="https://r.test/a", title="A", description="")],
                provider="free",
            )

        monkeypatch.setattr(serp, "search", up)
        codes = [(await http.post("/v1/search", json={"query": "kettles"})).status_code
                 for _ in range(4)]  # fmt: skip
    assert codes == [200, 200, 200, 429]


@pytest.mark.anyio
async def test_a_keyed_rest_call_never_touches_the_trial(
    trial: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def no_trial(*a: Any, **kw: Any) -> Any:
        raise AssertionError("a keyed call reached the trial allowance")

    monkeypatch.setattr(keyless.allowance, "reserve", no_trial)
    seen: list[FetchRequest] = []
    app.dependency_overrides[deps.require_api_key] = _key
    app.dependency_overrides[deps.get_service] = lambda: ScrapeService(
        {Tier.HTTP: RecordingFetcher("http", ARTICLE, seen)}, persist=False
    )
    try:
        async with _rest() as http:
            r = await http.post(
                "/v1/scrape",
                json={"url": "https://shop.test/kettles"},
                headers={"Authorization": "Bearer sk_live_x"},
            )
    finally:
        app.dependency_overrides.clear()
    assert r.status_code == 200, r.text
    assert "trial" not in r.json()
    assert [c["key"] for c in trial["charges"]] == ["key_paid"]


@pytest.mark.anyio
async def test_rest_with_the_trial_off_is_the_old_401(
    trial: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "keyless_enabled", False)
    async with _rest() as http:
        r = await http.post("/v1/scrape", json={"url": "https://a.test/"})
    assert r.status_code == 401
    assert "snoopscan login" in r.json()["error"]["message"]


@pytest.mark.anyio
async def test_rest_parse_upload_without_a_key(trial: dict[str, Any]) -> None:
    async with _rest() as http:
        r = await http.post(
            "/v1/parse",
            files={"file": ("note.html", b"<h1>Hello</h1><p>A small document.</p>", "text/html")},
        )
    assert r.status_code == 200, r.text
    assert "Hello" in r.json()["data"]["markdown"]
    assert r.json()["data"]["cost"]["credits"] == 0
    assert trial["usage"][0]["endpoint"] == "parse"


# --------------------------------------------------------------------------
# The plain rungs
# --------------------------------------------------------------------------


def test_the_trial_service_has_only_the_plain_rungs() -> None:
    keyless.reset_for_tests()
    try:
        service = keyless.get_service()
        assert set(service._fetchers) == {Tier.HTTP, Tier.IMPERSONATE}
    finally:
        keyless.reset_for_tests()


def test_options_are_pinned_to_no_proxy_and_the_impersonate_ceiling() -> None:
    pinned = keyless.plain_options(ScrapeOptions(timeout=90_000, waitFor=5_000))
    assert pinned.proxy == ProxyMode.NONE
    assert pinned.maxTier == Tier.IMPERSONATE
    assert pinned.timeout == settings.keyless_timeout_ms
    assert pinned.waitFor == 0
    with pytest.raises(keyless.TrialInputRefused):
        keyless.plain_options(ScrapeOptions(tier="browser"))


@pytest.mark.anyio
async def test_a_keyless_scrape_never_reaches_a_browser_or_a_proxy(
    trial: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Even on a service that HAS a browser rung, the pinned options stop at
    impersonate and no request carries a proxy."""
    # Challenge detection is withheld from the open core; there this page reads as content.
    pytest.importorskip("engine.knowledge.waf_tiers")
    seen: list[FetchRequest] = []
    browser: list[FetchRequest] = []

    def service() -> ScrapeService:
        return ScrapeService(
            {
                Tier.HTTP: RecordingFetcher("http", CHALLENGE, seen),
                Tier.IMPERSONATE: RecordingFetcher("impersonate", CHALLENGE, seen),
                Tier.BROWSER: BrowserSpy(browser),
            },
            persist=False,
        )

    monkeypatch.setattr(keyless, "get_service", service)
    from engine.core.errors import EngineError

    with pytest.raises(EngineError):
        await keyless.scrape("https://guarded.test/", ScrapeOptions())
    assert seen, "nothing was fetched"
    assert browser == []
    assert all(req.proxy_url is None for req in seen)

    # Negative control: the same page and service, keyed options, does climb.
    with pytest.raises(EngineError):
        await service().scrape("https://guarded.test/", ScrapeOptions())
    assert browser, "negative control: an unpinned scrape should reach the browser rung"


@pytest.mark.anyio
async def test_proxy_none_never_retries_from_another_country(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The geo retry buys a residential exit; `proxy: none` must skip it.
    Negative control: under `auto` the same call does ask for an exit."""
    vendor = pytest.importorskip("engine.core.proxy.vendor")
    from engine.core.fetch.escalation import DomainProfile

    asked: list[str] = []

    def residential(**kw: Any) -> None:
        asked.append(kw.get("country", ""))
        return None

    monkeypatch.setattr(vendor, "residential", residential)
    service = ScrapeService({Tier.HTTP: RecordingFetcher("http", ARTICLE, [])}, persist=False)
    profile = DomainProfile("guarded.test")

    none = await service._retry_other_countries(
        "https://guarded.test/", None, ScrapeOptions(proxy="none"), profile, "guarded.test",
        Tier.IMPERSONATE,
    )  # fmt: skip
    assert none is None and asked == []

    await service._retry_other_countries(
        "https://guarded.test/", None, ScrapeOptions(), profile, "guarded.test", Tier.IMPERSONATE
    )
    assert asked, "negative control: auto should have asked for an exit"


@pytest.mark.anyio
async def test_free_only_search_never_tries_a_paid_rung(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    class Rung:
        supports: frozenset[str] = frozenset()

        def __init__(self, name: str, paid: bool, results: bool) -> None:
            self.name, self.paid, self.results = name, paid, results

        async def search(self, q: serp.SearchQuery) -> list[serp.SearchResult]:
            calls.append(self.name)
            if not self.results:
                raise serp.SearchUnavailable("down")
            return [serp.SearchResult(url="https://r.test/", title="R", description="")]

    monkeypatch.setattr(
        serp, "ladder", lambda: [Rung("free", False, False), Rung("bought", True, True)]
    )
    monkeypatch.setattr(serp, "_available", lambda name: True)
    with pytest.raises(serp.SearchUnavailable):
        await serp.search(serp.SearchQuery(query="kettles", limit=5), free_only=True)
    assert calls == ["free"]

    # Negative control: the keyed walk falls through to the bought rung.
    calls.clear()
    answer = await serp.search(serp.SearchQuery(query="kettles", limit=5))
    assert calls == ["free", "bought"] and answer.paid


# --------------------------------------------------------------------------
# MCP
# --------------------------------------------------------------------------


@pytest.mark.anyio
async def test_mcp_scrape_without_a_key_runs_with_the_footer(trial: dict[str, Any]) -> None:
    async with mcp_client() as client:
        result = await client.call_tool("scrape", {"url": "https://shop.test/kettles"})
    text = result.content[0].text  # type: ignore[union-attr]
    assert result.is_error is False
    assert "Kettle guide" in text
    assert text.endswith(
        "Free trial: 2 of 3 free calls left today (resets at midnight UTC). Sign up free "
        f"(1,500 credits a month, no card): Read and follow {SIGNUP}"
    )
    assert trial["charges"] == []
    assert [u["endpoint"] for u in trial["usage"]] == ["scrape"]


@pytest.mark.anyio
async def test_mcp_search_and_parse_are_on_the_trial_too(
    trial: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    free_only: list[bool] = []

    async def fake_search(q: serp.SearchQuery, *, free_only: bool = False) -> serp.SearchResponse:
        free_only_seen.append(free_only)
        return serp.SearchResponse(
            results=[serp.SearchResult(url="https://r.test/a", title="A", description="d")],
            provider="free",
        )

    free_only_seen = free_only
    monkeypatch.setattr(serp, "search", fake_search)
    async with mcp_client() as client:
        found = await client.call_tool("search", {"query": "kettles", "fetchContent": True})
        parsed = await client.call_tool("parse", {"url": "https://shop.test/manual"})
    assert free_only == [True]
    assert "Free trial: 2 of 3" in found.content[0].text  # type: ignore[union-attr]
    assert "Free trial: 1 of 3" in parsed.content[0].text  # type: ignore[union-attr]
    assert [u["endpoint"] for u in trial["usage"]] == ["search", "search", "parse"]


@pytest.mark.anyio
async def test_mcp_allowance_runs_out_with_the_setup_steps(trial: dict[str, Any]) -> None:
    async with mcp_client() as client:
        for _ in range(3):
            ok = await client.call_tool("scrape", {"url": "https://shop.test/kettles"})
            assert ok.is_error is False
        spent = await client.call_tool("scrape", {"url": "https://shop.test/kettles"})
    text = spent.content[0].text  # type: ignore[union-attr]
    assert spent.is_error is True
    assert text.startswith("This address has used all 3 free SnoopScan calls for today")
    assert "claude mcp add --transport http snoopscan" in text
    assert len(trial["usage"]) == 3


@pytest.mark.anyio
async def test_a_keyless_mcp_client_is_shown_only_the_trial_tools(trial: dict[str, Any]) -> None:
    async with mcp_client() as client:
        listed = await client.list_tools()
    assert sorted(t.name for t in listed.tools) == ["parse", "scrape", "search"]
    assert trial["redis"].data == {}  # listing is not a call


@pytest.mark.anyio
async def test_a_keyed_mcp_client_is_shown_every_tool(
    trial: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fake_require(request: Any, authorization: str | None = None) -> ApiKey:
        return _key()

    monkeypatch.setattr(deps, "require_api_key", fake_require)
    async with mcp_client(token="sk_live_x") as client:
        listed = await client.list_tools()
    names = {t.name for t in listed.tools}
    assert {"scrape", "search", "parse", "crawl", "map"} <= names and len(names) > 3


@pytest.mark.anyio
async def test_with_the_trial_off_a_keyless_client_still_sees_every_tool(
    trial: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """No trial means no trial menu: the old listing, every call answered with setup steps."""
    monkeypatch.setattr(settings, "keyless_enabled", False)
    async with mcp_client() as client:
        listed = await client.list_tools()
    assert len(listed.tools) > 3


@pytest.mark.anyio
async def test_mcp_tools_off_the_trial_still_need_a_key(trial: dict[str, Any]) -> None:
    async with mcp_client() as client:
        result = await client.call_tool("crawl", {"url": "https://shop.test/"})
    text = result.content[0].text  # type: ignore[union-attr]
    assert result.is_error is True
    assert "scrape, search and parse tools run on a small free daily trial" in text
    assert trial["seen"] == [] and trial["usage"] == []


@pytest.mark.anyio
async def test_mcp_block_says_the_browser_tier_would_help(trial: dict[str, Any]) -> None:
    # Challenge detection is withheld from the open core; there this page reads as content.
    pytest.importorskip("engine.knowledge.waf_tiers")
    trial["html"] = CHALLENGE
    async with mcp_client() as client:
        result = await client.call_tool("scrape", {"url": "https://guarded.test/"})
    text = result.content[0].text  # type: ignore[union-attr]
    assert (
        "This page needs a browser. Sign up free (1,500 credits a month, no card): "
        f"Read and follow {SIGNUP}" in text
    )
    # Blocked, so not counted.
    assert "Free trial: 3 of 3" in text


@pytest.mark.anyio
async def test_mcp_a_batch_of_calls_is_not_a_trial_call(trial: dict[str, Any]) -> None:
    call = {"jsonrpc": "2.0", "method": "tools/call"}
    batch = [
        {**call, "id": 1, "params": {"name": "scrape", "arguments": {"url": "https://a.test/"}}},
        {**call, "id": 2, "params": {"name": "scrape", "arguments": {"url": "https://b.test/"}}},
    ]
    async with _rest() as http:
        r = await http.post(
            "/mcp", json=batch, headers={"Accept": "application/json, text/event-stream"}
        )
    answers = r.json()
    assert len(answers) == 2 and all(a["result"]["isError"] for a in answers)
    assert trial["seen"] == [] and trial["usage"] == []


@pytest.mark.anyio
async def test_the_sign_in_door_is_unchanged(trial: dict[str, Any]) -> None:
    """/mcp-oauth has no trial: no key is still the 401 that opens a sign-in."""
    call = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": "scrape", "arguments": {"url": "https://a.test/"}},
    }
    async with _rest() as http:
        r = await http.post(
            "/mcp-oauth", json=call, headers={"Accept": "application/json, text/event-stream"}
        )
    assert r.status_code == 401
    assert "resource_metadata=" in r.headers["www-authenticate"]
    assert trial["redis"].data == {} and trial["usage"] == []


@pytest.mark.anyio
async def test_a_keyed_mcp_call_is_metered_and_never_touches_the_trial(
    trial: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def no_trial(*a: Any, **kw: Any) -> Any:
        raise AssertionError("a keyed call reached the trial allowance")

    monkeypatch.setattr(keyless.allowance, "reserve", no_trial)

    async def fake_require(request: Any, authorization: str | None = None) -> ApiKey:
        return _key()

    monkeypatch.setattr(deps, "require_api_key", fake_require)
    monkeypatch.setattr(
        deps,
        "get_service",
        lambda: ScrapeService({Tier.HTTP: RecordingFetcher("http", ARTICLE, [])}, persist=False),
    )
    async with mcp_client(token="sk_live_x") as client:
        result = await client.call_tool("scrape", {"url": "https://shop.test/kettles"})
    text = result.content[0].text  # type: ignore[union-attr]
    assert "Free trial" not in text
    assert [c["key"] for c in trial["charges"]] == ["key_paid"]
    assert trial["usage"] == []


# --------------------------------------------------------------------------
# Metering
# --------------------------------------------------------------------------


@pytest.mark.anyio
async def test_trial_usage_is_recorded_under_its_own_owner_at_zero_credits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from engine.storage import repositories as repo

    rows: list[dict[str, Any]] = []

    async def fake_record_usage(key_id: str, **kw: Any) -> int:
        rows.append({"key_id": key_id, **kw})
        return 0

    async def fake_key_id() -> str:
        return "key_trial"

    monkeypatch.setattr(repo, "record_usage", fake_record_usage)
    monkeypatch.setattr(keyless, "trial_key_id", fake_key_id)
    grant = keyless.Grant(
        visitor=hashed_visitor("203.0.113.9", "s"), endpoint="scrape", before=0, limit=20,
        day="2099-01-01", allowance=keyless.Allowance(FakeRedis()),
    )  # fmt: skip
    await keyless.record(grant, endpoint="scrape", url="https://a.test/p", cost=Cost(tier="http"))
    assert rows[0]["key_id"] == "key_trial"
    assert rows[0]["owner_ref"] == keyless.TRIAL_OWNER == "keyless-trial"
    assert rows[0]["credits"] == 0
    assert rows[0]["host"] == "a.test"
    assert "203.0.113.9" not in str(rows[0])
