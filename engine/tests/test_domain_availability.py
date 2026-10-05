"""Registration availability, built from evidence already gathered.

Every branch of `availability`, the `authoritative` flag it depends on, the
field in /v1/domain, and the internal bulk screen. The same field in the
withheld /v1/domain/report is pinned in test_domain_report.py.
"Available" is never said without "likely".
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from engine import settings as settings_mod
from engine.api import billing, deps
from engine.api.app import app
from engine.core import domain_intel
from engine.core.domain_intel import (
    Dns,
    Evidence,
    Registration,
    RegistrationLookup,
    availability,
    lookup_registration,
    screen_registrations,
)
from engine.core.errors import InvalidRequest
from engine.storage.repositories import ApiKey

BOOTSTRAP = json.loads(
    (Path(__file__).parent / "fixtures" / "rdap" / "rdap_bootstrap_excerpt.json").read_text()
)
TOKEN = "test-internal-token"


@pytest.fixture(autouse=True)
def _fresh_bootstrap(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(domain_intel, "_bootstrap", None)
    monkeypatch.setattr(domain_intel, "_services", None)


def _found(*statuses: str) -> RegistrationLookup:
    return RegistrationLookup(
        Evidence("found", None, "rdap"),
        Registration(createdAt="2011-03-02T10:00:00Z", statuses=list(statuses)),
    )


def _absent(authoritative: bool = True) -> RegistrationLookup:
    return RegistrationLookup(
        Evidence("absent", "The registry has no record of this domain.", "rdap"),
        authoritative=authoritative,
    )


def _dns(status: str) -> Dns:
    return Dns(status=status)  # type: ignore[arg-type]


# -- every branch ----------------------------------------------------------------


def test_registry_404_and_nxdomain_is_likely_available_with_the_caveats() -> None:
    out = availability(_absent(), _dns("absent"))
    assert out["status"] == "likely_available"
    assert "registry has no record" in out["reason"]
    assert "NXDOMAIN" in out["reason"]
    assert "premium or reserved" in out["reason"] and "registrar" in out["reason"]
    assert "costs" in out["reason"]
    assert out["conflict"] is False
    assert out["basis"] == {"registration": "absent", "dns": "absent"}


def test_a_record_is_registered() -> None:
    out = availability(_found("client transfer prohibited"), _dns("found"))
    assert out["status"] == "registered" and out["notes"] == []


@pytest.mark.parametrize("status", ["redemption period", "pending delete", "pendingDelete"])
def test_redemption_or_pending_delete_is_registered_with_the_drop_note(status: str) -> None:
    out = availability(_found("client hold", status), _dns("found"))
    assert out["status"] == "registered"
    assert len(out["notes"]) == 1
    note = out["notes"][0]
    assert "redemption or pending delete" in note and "may drop" in note
    assert "An expiry date is not a drop date" in note


@pytest.mark.parametrize("status", ["unsupported", "timed_out", "blocked", "error", "not_checked"])
def test_no_answer_from_the_registry_is_unknown_with_the_reason(status: str) -> None:
    lookup = RegistrationLookup(Evidence(status, f"because {status}", "rdap"))  # type: ignore[arg-type]
    out = availability(lookup, _dns("absent"))
    assert out["status"] == "unknown"
    assert status in out["reason"] and f"because {status}" in out["reason"]
    assert out["conflict"] is False


def test_no_record_but_the_name_resolves_is_a_conflict() -> None:
    out = availability(_absent(), _dns("found"))
    assert out["status"] == "unknown" and out["conflict"] is True
    assert out["reason"].startswith("Conflict")


def test_a_404_not_known_to_come_from_the_registry_is_unknown() -> None:
    out = availability(_absent(authoritative=False), _dns("absent"))
    assert out["status"] == "unknown"
    assert "not evidence the name is free" in out["reason"]


def test_no_record_with_dns_unanswered_is_unknown() -> None:
    out = availability(_absent(), _dns("timed_out"))
    assert out["status"] == "unknown" and "timed_out" in out["reason"]


def test_no_record_and_no_dns_check_is_a_screen_not_a_finding() -> None:
    for dns in (None, _dns("not_checked")):
        out = availability(_absent(), dns)
        assert out["status"] == "no_registry_record"
        assert "not a finding" in out["reason"]


def test_registration_not_checked_is_unknown() -> None:
    assert availability(None, _dns("absent"))["status"] == "unknown"


def test_available_is_never_said_without_likely() -> None:
    cases = [
        availability(_absent(), _dns("absent")),
        availability(_absent(), _dns("found")),
        availability(_absent(), None),
        availability(_absent(False), _dns("absent")),
        availability(_found(), _dns("found")),
        availability(_found("pending delete"), _dns("found")),
        availability(None, None),
    ]
    for out in cases:
        assert out["status"] in domain_intel.AVAILABILITY_STATUSES
        text = (out["reason"] + " ".join(out["notes"])).lower()
        assert "is available" not in text and "are available" not in text
        if "available" in out["status"]:
            assert out["status"] == "likely_available"


# -- the authoritative flag ------------------------------------------------------


def _client(handler: Any) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def test_a_404_on_a_listed_tld_is_authoritative() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.host == "data.iana.org":
            return httpx.Response(200, json=BOOTSTRAP)
        return httpx.Response(404)

    async with _client(handle) as client:
        out = await lookup_registration("surely-not-registered-xq.info", client)
    assert out.evidence.status == "absent" and out.authoritative is True


async def test_a_404_without_the_bootstrap_list_is_not_authoritative() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.host == "data.iana.org":
            return httpx.Response(503)
        return httpx.Response(404)

    async with _client(handle) as client:
        out = await lookup_registration("surely-not-registered-xq.info", client)
    assert out.evidence.status == "absent" and out.authoritative is False
    assert availability(out, _dns("absent"))["status"] == "unknown"


# -- the routes --------------------------------------------------------------------


def _key() -> ApiKey:
    return ApiKey(
        id="key_cust",
        label="customer",
        scopes=["domain"],
        rate_limit_rpm=60,
        allow_js_exec=False,
        webhook_secret=None,
        active=True,
        owner_ref="cust",
        credits_remaining=1000,
        concurrency=5,
        suspended=False,
    )


@pytest.fixture
def customer(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    async def no_charge(*a: Any, **k: Any) -> int:
        return 0

    monkeypatch.setattr(billing, "charge", no_charge)
    app.dependency_overrides[deps.require_api_key] = _key
    app.dependency_overrides[deps.get_service] = lambda: object()
    yield
    app.dependency_overrides.clear()


def test_v1_domain_carries_availability(customer: None, monkeypatch: pytest.MonkeyPatch) -> None:
    async def lookup(host: str, client: Any = None, **kw: Any) -> RegistrationLookup:
        return _absent()

    async def dns(host: str, *a: Any, **kw: Any) -> Dns:
        return _dns("absent")

    monkeypatch.setattr(domain_intel, "lookup_registration", lookup)
    monkeypatch.setattr(domain_intel, "dns_records", dns)
    with TestClient(app) as client:
        r = client.post("/v1/domain", json={"domain": "free-xq.com", "backlinks": False})
    assert r.status_code == 200, r.text
    assert r.json()["data"]["availability"]["status"] == "likely_available"


# -- bulk screen --------------------------------------------------------------------


def _registry_handler(
    answers: dict[str, list[int]], seen: dict[str, int], peak: dict[str, int]
) -> Any:
    active: dict[str, int] = {}

    async def handle(request: httpx.Request) -> httpx.Response:
        if request.url.host == "data.iana.org":
            return httpx.Response(200, json=BOOTSTRAP)
        host = request.url.host
        active[host] = active.get(host, 0) + 1
        peak[host] = max(peak.get(host, 0), active[host])
        await asyncio.sleep(0.005)
        active[host] -= 1
        name = request.url.path.rsplit("/", 1)[-1]
        seen[name] = seen.get(name, 0) + 1
        codes = answers.get(name, [200])
        code = codes[min(seen[name], len(codes)) - 1]
        if code == 200:
            return httpx.Response(200, json={"events": [], "status": ["active"]})
        return httpx.Response(code)

    return handle


async def test_bulk_screen_asks_each_registry_directly_and_paces_it() -> None:
    seen: dict[str, int] = {}
    peak: dict[str, int] = {}
    names = [f"n{i}.com" for i in range(8)] + [f"m{i}.info" for i in range(4)]
    handler = _registry_handler({"n3.com": [404]}, seen, peak)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        out = await screen_registrations(names, client=client, per_registry=2, pause_s=0)
    assert [r["domain"] for r in out] == names
    assert peak["rdap.verisign.com"] <= 2 and peak["rdap.identitydigital.services"] <= 2
    by = {r["domain"]: r for r in out}
    assert by["n0.com"]["availability"]["status"] == "registered"
    assert by["n0.com"]["registry"] == "https://rdap.verisign.com/com/v1"
    # RDAP only: a missing record is a screen result, not "likely available".
    assert by["n3.com"]["availability"]["status"] == "no_registry_record"


async def test_bulk_screen_backs_off_a_429_and_asks_again() -> None:
    seen: dict[str, int] = {}
    handler = _registry_handler({"slow.com": [429, 200], "wall.com": [429, 429, 429]}, seen, {})
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        out = await screen_registrations(
            ["slow.com", "wall.com"], client=client, pause_s=0, backoff_s=0.01
        )
    by = {r["domain"]: r for r in out}
    assert by["slow.com"]["registration"]["status"] == "found" and seen["slow.com"] == 2
    assert by["wall.com"]["registration"]["status"] == "blocked" and seen["wall.com"] == 3
    assert by["wall.com"]["availability"]["status"] == "unknown"


async def test_bulk_screen_reports_bad_names_and_dedupes() -> None:
    handler = _registry_handler({}, {}, {})
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        out = await screen_registrations(
            ["a.com", "https://www.a.com/x", "not a domain"], client=client, pause_s=0
        )
    assert len(out) == 2
    assert out[0]["domain"] == "a.com"
    assert out[1]["domain"] is None and "not a domain" in out[1]["error"]


async def test_bulk_screen_refuses_more_than_500() -> None:
    with pytest.raises(InvalidRequest):
        await screen_registrations([f"n{i}.com" for i in range(501)])


def test_internal_bulk_route_is_gated_and_capped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings_mod.get_settings(), "internal_token", TOKEN)
    calls: list[tuple[list[str], bool]] = []

    async def fake(names: list[str], *, check_dns: bool = False, **kw: Any) -> list[dict[str, Any]]:
        calls.append((names, check_dns))
        return [{"domain": n, "availability": {"status": "registered"}} for n in names]

    monkeypatch.setattr(domain_intel, "screen_registrations", fake)
    with TestClient(app) as client:
        body = {"domains": ["a.com", "b.com"]}
        assert client.post("/internal/domains/availability", json=body).status_code == 401
        h = {"X-Internal-Token": TOKEN}
        r = client.post("/internal/domains/availability", json={**body, "dns": True}, headers=h)
        assert r.status_code == 200, r.text
        assert r.json()["data"]["counts"] == {"registered": 2}
        assert calls == [(["a.com", "b.com"], True)]
        too_many = {"domains": [f"n{i}.com" for i in range(501)]}
        r = client.post("/internal/domains/availability", json=too_many, headers=h)
        assert r.status_code == 400
